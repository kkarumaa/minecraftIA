"""Exécuteur du but ``harvest`` (docs/monde-recolter.md) : machine à états déterministe, en simulation seulement.

Une série bornée de cassages **vérifiés un par un** : pour chaque candidat, contrôles sans entrée (carte, sûreté,
permission, portée), puis une visée ``target`` et un cassage ``break_block``, chacun proposé au moteur
(``env.propose``, même circuit que la manageuse et l'agent local) et prouvé par sa propre observation avant d'enchaîner.
Aucun déplacement pendant la série ; le seul déplacement est celui du ramassage final (but ``collect_drops`` réutilisé,
``CollectRun``), qui prouve le gain de **toute** la série par une seule lecture d'inventaire comparée à la référence
prise avant le premier appui (``break_block`` avec ``collect`` : référence lue avant l'appui et conservée).

Garanties :

- jamais de second appui sur un bloc dans une même action, jamais de renvoi : un refus sans entrée clôt le candidat (ou
  la série, si le refus vaut pour tous : même bloc, même objet tenu) ; un effet incertain arrête le but ``uncertain`` ;
- le joueur ne casse jamais le bloc qui le porte ni un bloc de ses colonnes à hauteur du corps ou au-dessus ;
- arrêt d'urgence (F8, fichier d'arrêt) et perte du focus vérifiés à chaque pas, comme les autres buts ;
- budgets : ``max_blocks`` cassages, ``3 × max_blocks`` sondes (visées tentées), ``MAX_HOLDS`` prises d'outil.
"""

from __future__ import annotations

from .block_place import ray_hit
from .collect_drops import CollectDropsGoal, CollectSettings
from .collect_run import CollectRun, announce_collect
from .goals import ACTION_SECONDS, ANNOUNCE_OVERHEAD, DEFAULT_MAX_ACTIONS, GoalRun, _Stop
from .harvest import (
    CANDIDATE_REFUSALS,
    DEFAULT_REACH,
    MAX_HOLDS,
    HarvestPlan,
    refusal_code,
    screen_candidate,
    series_learning,
)
from .navigation import angle_difference
from .screen_target import aim_angles, eye_position
from .state import Uncertain

BREAK_SECONDS = 12.0  # s : borne prudente d'un cassage (délai prudent de 6 s, référence, stabilisation) ; à qualifier
AIM_TOLERANCE = 2.0  # degrés : regard sur le centre du candidat (obstacle reconnu après une visée refusée)
BEHIND_MARGIN = 1e-3  # bloc : écart d'entrée du rayon au-delà duquel le bloc touché est derrière le candidat


def ray_crossed(reading, candidate, hit):
    """Le regard de ``reading`` (sur le centre de ``candidate``) entre dans la case du candidat **avant** d'atteindre
    le bloc touché ``hit`` : il a traversé la case, qui n'arrête pas le regard (vide pour la visée). Un bloc plein du
    candidat aurait été touché le premier. ``False`` si l'un des deux n'est pas sur le rayon."""
    eye = eye_position(reading.position)
    enters = ray_hit(eye, reading.yaw, reading.pitch, candidate)
    reaches = ray_hit(eye, reading.yaw, reading.pitch, hit)
    if enters is None or reaches is None:
        return False

    def distance(point):
        return sum((a - b) ** 2 for a, b in zip(point, eye, strict=True)) ** 0.5
    return distance(reaches[1]) > distance(enters[1]) + BEHIND_MARGIN


def announce_harvest(goal, settings=None):
    """Délai annoncé à la manageuse pour un but ``harvest`` (calculé par le code, **sans lecture du jeu**) : bornes
    des visées et des prises d'outil (``ACTION_SECONDS``), des cassages (``BREAK_SECONDS``), plus le ramassage final
    (``announce_collect``) si ``collect``. Même forme que ``goals.announce_goal``."""
    probes = goal.max_probes
    holds = MAX_HOLDS if goal.tool else 0
    actions = 2 * probes + holds
    seconds = ACTION_SECONDS * (probes + holds) + BREAK_SECONDS * probes
    if goal.collect:
        collect = announce_collect(CollectDropsGoal(goal.at), settings or CollectSettings())
        actions += collect["actions_bound"]
        seconds += collect["deadline_seconds"] - ANNOUNCE_OVERHEAD
    deadline = round(ANNOUNCE_OVERHEAD + seconds, 1)
    return {"deadline_seconds": deadline, "next_poll_seconds": round(min(30.0, max(2.0, deadline / 8)), 1),
            "actions_bound": actions, "cook_seconds": 0.0}


class _SeriesEnv:
    """Environnement du ramassage final : celui du but, sauf ``learn_drop``, retenu pour que la série décide seule ce
    qui s'apprend (gain divisé par le nombre de blocs, jamais « rien » d'une série)."""

    def __init__(self, env, sink):
        self._env, self._sink = env, sink

    def __getattr__(self, name):
        return getattr(self._env, name)

    def learn_drop(self, at, gain, *, nothing=False):
        self._sink.append({"at": list(at), "gain": dict(gain), "nothing": bool(nothing)})


class HarvestRun(GoalRun):
    """Machine à états d'un but ``harvest``. Phases : ``start``, ``hold`` (meilleur outil), ``probe`` (contrôles et
    visée d'un candidat), ``break`` (cassage du candidat visé), ``collect`` (ramassage final, pas à pas). Chaque
    ``advance()`` fait **un seul pas borné**."""

    def __init__(self, goal, env, *, settings=None, max_actions=None, max_seconds=1800.0, poll=1.0, **_ignored):
        if max_actions is None:
            max_actions = max(DEFAULT_MAX_ACTIONS, announce_harvest(goal, settings)["actions_bound"])
        super().__init__(goal, env, max_actions=max_actions, max_seconds=max_seconds, poll=poll)
        self.settings = settings or CollectSettings()
        self.series = HarvestPlan(goal)
        self.holds = []  # issues des ``hold_item`` : {"status", "reason"?}
        self.tool_broken = 0
        self.candidate = None  # candidat visé, à casser
        self.after_hold = "probe"
        self.collector = None  # ``CollectRun`` du ramassage final
        self.series_actions = 0
        self.learned = []  # appels ``learn_drop`` retenus du ramassage final
        self.learning = None
        self.collect_report = None
        self.breaks = []  # champs ``break`` des cassages (résumés)

    # -- compte rendu -----------------------------------------------------------------------------------------

    def _evidence(self):
        series = self.series
        evidence = {"shape": self.goal.shape, "block": self.goal.block, "max_blocks": self.goal.max_blocks,
                    "broken": [list(block) for block in series.broken], "broken_count": len(series.broken),
                    "closed": [dict(entry) for entry in series.closed], "remaining": series.remaining(),
                    "probes": series.probes, "max_probes": self.goal.max_probes, "series_ended": series.ended,
                    "tool": {"requested": self.goal.tool, "holds": list(self.holds),
                             "tool_broken": self.tool_broken},
                    "breaks": list(self.breaks)}
        if self.collect_report is not None:
            evidence["collect"] = self.collect_report.to_dict()
        if self.learning is not None:
            evidence["learning"] = dict(self.learning)
        return evidence

    def _finish(self, stop):
        for name, value in self._evidence().items():
            stop.evidence.setdefault(name, value)
        return super()._finish(stop)

    def _close_on_block(self, stop, key="close_on_block", cancelled=False):
        """Le but n'ouvre lui-même aucun menu (``hold_item`` referme le sien dans son action) : rien à fermer."""
        return stop

    def abort(self, reason, status="blocked", *, close_menu=False, **evidence):
        if self.collector is not None and self.collector.report is None:
            inner = self.collector.abort(reason, status)
            self.collect_report = inner
            self.actions = self.series_actions + self.collector.actions
        return super().abort(reason, status, close_menu=False, **evidence)

    # -- pas proposés -----------------------------------------------------------------------------------------

    def _try(self, name, args):
        """Un pas proposé au moteur, **jamais renvoyé**, dont l'issue est rendue (au lieu d'arrêter le but) :
        ``confirmed``, ``failed`` (effet absent prouvé) ou ``refused`` (aucune entrée) reviennent à l'appelant ;
        ``uncertain`` arrête le but (effet à réconcilier) ; un arrêt ou une perte du focus aussi."""
        self.actions += 1
        self.series_actions += 1
        outcome = self.env.propose(name, args)
        self.steps.append({"n": self.actions, "name": name, "args": args, "status": outcome.status,
                           **({"reason": outcome.reason} if outcome.status != "confirmed" else {})})
        if outcome.status == "uncertain":
            raise _Stop("uncertain", "effect_unverified", step=name, engine_reason=outcome.reason, code=outcome.code,
                        **({"break": outcome.data["break"]} if outcome.data.get("break") else {}))
        if outcome.code in ("stopped", "focus_lost"):
            raise _Stop("blocked", outcome.code, step=name, engine_reason=outcome.reason, code=outcome.code)
        return outcome

    def _feet(self):
        observation = self.read(self.env.observe)
        reading = observation.reading
        if reading.screen != "jeu":
            raise _Stop("blocked", "unexpected_screen", screen=reading.screen,
                        menu=getattr(observation, "menu_kind", None))
        if reading.position is None:
            raise _Stop("blocked", "observation_unavailable", detail="Position illisible.")
        return reading

    # -- phases -----------------------------------------------------------------------------------------------

    def _start(self):
        goal, env = self.goal, self.env
        self.steps.append({"n": 0, "name": "goal", "kind": type(goal).__name__})
        permissions = getattr(env, "breaking", None)
        if permissions is None:
            raise _Stop("blocked", "breaking_not_permitted",
                        detail="La session n'autorise aucun cassage (clé breaking absente) : aucune entrée.")
        from .block_break import permits

        allowed, code = permits(permissions, goal.at, goal.block, getattr(env, "block_tags", None))
        if not allowed:
            raise _Stop("blocked", "not_permitted", code=code, at=list(goal.at))
        if goal.collect and not callable(getattr(env, "read_player", None)):
            raise _Stop("blocked", "inventory_reader_unavailable",
                        detail="Ce backend ne lit pas l'inventaire du joueur : la récolte avec collect est refusée.")
        self._feet()
        self.phase = "hold" if goal.tool else "probe"

    def _hold(self):
        """Meilleur outil pour le bloc (``hold_item {for_block}``). Un refus (aucun outil adapté, barre pleine…)
        n'arrête pas le but : on casse avec l'objet tenu si ``break_block`` l'accepte."""
        self._check_stop()
        outcome = self._try("hold_item", {"for_block": self.goal.block})
        entry = {"status": outcome.status}
        if outcome.status != "confirmed":
            entry["reason"] = outcome.reason
        self.holds.append(entry)
        self.phase = self.after_hold

    def _probe(self):
        self._check_stop()
        reading = self._feet()
        feet, series = reading.position, self.series
        candidate = series.next(feet)
        if candidate is None:
            self.phase = "collect"
            return
        why = screen_candidate(candidate, feet, permissions=self.env.breaking,
                               block_tags=getattr(self.env, "block_tags", None), block_id=self.goal.block,
                               terrain=getattr(self.env, "terrain", None),
                               reach=getattr(self.env, "break_reach", None) or DEFAULT_REACH)
        if why is not None:
            reason, extra = why
            series.close(candidate, reason, **extra)
            if self.goal.shape == "column":
                series.end(reason)
            return
        series.probes += 1
        if reading.target is not None and tuple(reading.target) == candidate:
            self.candidate, self.phase = candidate, "break"  # déjà visé : aucune rotation
            return
        outcome = self._try("target", {"target": list(candidate)})
        if outcome.status == "confirmed":
            self.candidate, self.phase = candidate, "break"
            return
        self._aim_refused(candidate, outcome)

    def _aim_refused(self, candidate, outcome):
        """Visée refusée (aucun clic) : un bloc qui arrête le regard sur le centre du candidat est un obstacle
        (``obstructed``, bloc gênant rendu) ; sinon le motif du refus. Le candidat est clos ; en colonne, la série
        aussi. En ``connected``, un bloc gênant voisin d'une face du candidat devient d'abord candidat lui-même et le
        candidat attend son cassage (``HarvestPlan.defer``). Un bloc touché **derrière** le candidat (rayon entré dans
        sa case d'abord), ou aucun bloc visé avec le regard sur son centre, clôt le candidat ``seen_empty`` : ni bloc
        restant, ni nouveau candidat."""
        code = refusal_code(outcome.reason)
        reading = self.read(self.env.observe).reading
        hit = None if reading.target is None else tuple(reading.target)
        on_centre = False
        if reading.position is not None and reading.yaw is not None and reading.pitch is not None:
            yaw, pitch = aim_angles(reading.position, candidate, reading.yaw)
            on_centre = (abs(angle_difference(yaw, reading.yaw)) <= AIM_TOLERANCE
                         and abs(pitch - reading.pitch) <= AIM_TOLERANCE)
        if code == "target_obstructed" or (hit is not None and hit != candidate and on_centre):
            if on_centre and hit is None:
                # regard sur le centre du candidat (à portée) et aucun bloc visé, lu valide : la case est traversée
                self.series.close(candidate, "seen_empty", by=None)
            elif hit is not None and hit != candidate and on_centre and ray_crossed(reading, candidate, hit):
                # bloc touché derrière le candidat (le sol sous une case vide…) : la case n'arrête pas le regard
                self.series.close(candidate, "seen_empty", by=list(hit))
            elif hit is None or not self.series.defer(candidate, hit, by=list(hit)):
                self.series.close(candidate, "obstructed", by=None if hit is None else list(hit))
        elif code == "out_of_reach":
            self.series.close(candidate, "out_of_reach")
        elif code == "not_permitted":
            self.series.close(candidate, "not_permitted", engine_reason=outcome.reason)
        else:
            self.series.close(candidate, "aim_refused", code=code or None, engine_reason=outcome.reason)
        if self.goal.shape == "column":
            self.series.end(self.series.closed[-1]["reason"])

    def _break(self):
        self._check_stop()
        candidate, goal, series = self.candidate, self.goal, self.series
        self.candidate = None
        args = {"target": list(candidate), "block": goal.block}
        if goal.collect:
            # Référence d'inventaire lue avant le premier appui et conservée à travers la série ; aucun ramassage
            # enchaîné par la session (le pas interne n'appelle pas ``chain_collect``) : un seul, à la fin.
            args["collect"] = True
        outcome = self._try("break_block", args)
        found = outcome.data.get("break") if isinstance(outcome.data, dict) else None
        if isinstance(found, dict):
            self.breaks.append({key: found.get(key) for key in ("position", "status", "reason", "released",
                                                                 "timing_source", "drop", "tool_broken",
                                                                 "held_after") if key in found})
        self.phase = "probe"
        if outcome.status == "confirmed" and (found is None or found.get("status") == "broken"):
            series.record_broken(candidate)
            if goal.tool and isinstance(found, dict) and found.get("tool_broken") is True:
                self.tool_broken += 1
                if len(self.holds) < MAX_HOLDS:
                    self.after_hold, self.phase = "probe", "hold"
            return
        if outcome.status == "failed":
            series.close(candidate, "not_broken", released=(found or {}).get("released"))
        else:
            code = refusal_code(outcome.reason) or outcome.code or "refused"
            local = CANDIDATE_REFUSALS.get(code)
            series.close(candidate, local or code, code=code, engine_reason=outcome.reason)
            if local is None:  # même bloc, même objet tenu : la suite serait refusée de même
                series.end(code)
        if goal.shape == "column":
            series.end(series.closed[-1]["reason"])

    def _collect(self):
        """Fin de la série : rien de cassé, ou pas de ramassage, conclut ; sinon le ramassage final, un pas par
        ``advance`` (``CollectRun`` au bloc cassé le plus bas, recherche bornée comprise)."""
        series, goal = self.series, self.goal
        if not series.broken:
            first = series.closed[0] if series.closed else {}
            raise _Stop("blocked", "nothing_broken", first_refusal=first.get("reason"),
                        detail="Aucun bloc de la série n'a été cassé.")
        if not goal.collect:
            raise _Stop("succeeded", "harvested")
        if self.collector is None:
            left = max(1, self.max_actions - self.actions)
            seconds = max(1.0, self.max_seconds - (self.env.now() - self.started))
            self.collector = CollectRun(CollectDropsGoal(series.lowest()), _SeriesEnv(self.env, self.learned),
                                        settings=self.settings, max_actions=left, max_seconds=seconds,
                                        poll=self.poll)
        report = self.collector.step()
        self.actions = self.series_actions + self.collector.actions
        if report is None:
            return
        self.collect_report = report
        self._learn(report)
        if report.status == "succeeded":
            raise _Stop("succeeded", "harvested", produced=report.produced, collect_reason=report.reason)
        raise _Stop(report.status, report.reason, produced=report.produced, missing=report.missing)

    def _learn(self, report):
        """Apprentissage de l'objet obtenu d'une série (docs/monde-recolter.md) : seulement si tous les blocs cassés ont
        la même clé (version, bloc, objet tenu) et si le gain se divise exactement par leur nombre ; jamais « rien »
        d'une série. Un bloc seul : la règle du ramassage seul. Le motif est toujours rendu (``learning``)."""
        series = self.series
        learn = getattr(self.env, "learn_drop", None)
        if not self.learned:
            self.learning = {"learned": False, "reason": "no_proof"}
            return
        call = self.learned[-1]
        key_of = getattr(self.env, "break_key", None)
        keys = [key_of(block) if callable(key_of) else None for block in series.broken]
        gain, why = series_learning(len(series.broken), keys, call["gain"], call["nothing"])
        self.learning = {"learned": False, "reason": why, "blocks": len(series.broken), "gain": call["gain"]}
        if gain is None or not callable(learn):
            return
        try:
            if gain:
                learn(series.lowest(), gain)
            else:
                learn(series.lowest(), {}, nothing=True)
        except Uncertain as error:
            self.learning.update(reason="memory_error", detail=str(error))
            return
        self.learning.update(learned=True, per_block=gain)


__all__ = ["BREAK_SECONDS", "HarvestRun", "announce_harvest"]
