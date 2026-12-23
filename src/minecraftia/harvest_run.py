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

import copy
import math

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
from .loot import LootPlan
from .navigation import angle_difference
from .screen_target import aim_angles, eye_position
from .state import Uncertain
from .travel_run import OnFire, fire_first

# Colonnes de chute visitées au plus par le ramassage d'une série, finale comprise (essai 10.102 : un tas étalé
# laissait les objets des colonnes autres que celle du bloc cassé le plus bas).
MAX_DROP_COLUMNS = 4
BREAK_SECONDS = 12.0  # s : borne prudente d'un cassage (délai prudent de 6 s, référence, stabilisation) ; à qualifier
PILLAR_SECONDS = 3.0  # s : borne prudente d'un pas de pilier ou d'un changement d'objet ; à qualifier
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


def runner(goal):
    """Exécuteur de ``goal`` : ``TreeRun`` pour ``shape`` ``tree`` (import tardif, sans cycle), sinon ``HarvestRun``."""
    if goal.shape != "tree":
        return HarvestRun
    from .tree_run import TreeRun

    return TreeRun


def announce_harvest(goal, settings=None):
    """Délai annoncé à la manageuse pour un but ``harvest`` (calculé par le code, **sans lecture du jeu**) : bornes
    des visées et des prises d'outil (``ACTION_SECONDS``), des cassages (``BREAK_SECONDS``), plus le ramassage final
    (``announce_collect``) si ``collect``. Même forme que ``goals.announce_goal``."""
    probes = goal.max_probes
    holds = MAX_HOLDS if goal.tool else 0
    actions = 2 * probes + holds
    seconds = ACTION_SECONDS * (probes + holds) + BREAK_SECONDS * (
        2 * goal.max_blocks if goal.shape == "tree" else probes)  # ``tree`` : bûches et feuilles gênantes
    if goal.collect:
        settings = settings or CollectSettings()
        collect = announce_collect(CollectDropsGoal(goal.at), settings)
        actions += collect["actions_bound"]
        seconds += collect["deadline_seconds"] - ANNOUNCE_OVERHEAD
        if goal.shape != "column":  # colonnes de chute en plus, sans preuve (ramassages non finaux)
            visits = min(runner(goal).max_drop_columns or MAX_DROP_COLUMNS, goal.max_blocks) - 1
            extra = announce_collect(CollectDropsGoal(goal.at, final=False), settings)
            actions += visits * extra["actions_bound"]
            seconds += visits * (extra["deadline_seconds"] - ANNOUNCE_OVERHEAD)
    if goal.shape == "tree":  # pilier : montée, descente et changements d'objet, au plus par bûche
        actions += 4 * goal.max_blocks
        seconds += 4 * goal.max_blocks * PILLAR_SECONDS
    deadline = round(ANNOUNCE_OVERHEAD + seconds, 1)
    return {"deadline_seconds": deadline, "next_poll_seconds": round(min(30.0, max(2.0, deadline / 8)), 1),
            "actions_bound": actions, "cook_seconds": 0.0}


class _SeriesEnv:
    """Environnement du ramassage final : celui du but, sauf ``learn_drop``, retenu pour que la série décide seule ce
    qui s'apprend (gain divisé par le nombre de blocs, jamais « rien » d'une série)."""

    def __init__(self, env, sink, reference=None):
        self._env, self._sink, self._reference = env, sink, reference

    def __getattr__(self, name):
        return getattr(self._env, name)

    def known_inventory(self):
        """Référence du gain : l'inventaire d'**avant le premier cassage**. Une lecture faite depuis (``hold_item``
        ouvre le menu) compte déjà des objets de la série ; elle prouve seulement que la suite n'est pas rompue."""
        known = getattr(self._env, "known_inventory", None)
        current = known() if callable(known) else None
        return current if current is None or self._reference is None else self._reference

    def learn_drop(self, at, gain, *, nothing=False):
        self._sink.append({"at": list(at), "gain": dict(gain), "nothing": bool(nothing)})


class HarvestRun(GoalRun):
    """Machine à états d'un but ``harvest``. Phases : ``start``, ``hold`` (meilleur outil), ``probe`` (contrôles et
    visée d'un candidat), ``break`` (cassage du candidat visé), ``collect`` (ramassage final, pas à pas). Chaque
    ``advance()`` fait **un seul pas borné**."""

    turn_held = False  # le regard vers la bûche suivante peut partir « Attaquer » encore tenu
    max_drop_columns = None  # ``None`` : ``MAX_DROP_COLUMNS``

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
        self.collector = None  # ``CollectRun`` en cours (colonne de chute non finale, puis ramassage final)
        self.drop_visits = None  # blocs d'origine des ramassages non finaux restants, dans l'ordre de visite
        self.visits = []  # issues des ramassages non finaux : {"column", "status", "reason", "hint_gain"?}
        self.skipped_columns = []  # colonnes de chute au-delà de ``MAX_DROP_COLUMNS``
        self.series_actions = 0
        self.learned = []  # appels ``learn_drop`` retenus du ramassage final
        self.learning = None
        self.collect_report = None
        self.reference = None  # inventaire d'avant le premier cassage (``_SeriesEnv.known_inventory``)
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
        if self.visits or self.skipped_columns:
            evidence["drop_columns"] = {"visited": [dict(entry) for entry in self.visits],
                                        "skipped": [list(column) for column in self.skipped_columns]}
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

    def _crossing(self):
        """Le ramassage en cours mène son propre trajet : c'est lui qui peut avoir le joueur dans l'eau."""
        inner = self.collector
        return inner.trip if inner is not None and inner.trip.wet is not False else self.trip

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
        if fire_first(outcome):  # rien n'est parti : la réaction au feu d'abord, puis la même phase
            raise OnFire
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
        prepare = getattr(self.env, "prepare_next", None)
        if callable(prepare):  # le regard part vers le candidat suivant dès ce cassage prouvé
            following = self._following(candidate)
            prepare(following, held=True) if self.turn_held and following is not None else prepare(following)
        try:
            outcome = self._try("break_block", args)
        finally:
            if callable(prepare):
                prepare(None)
        found = outcome.data.get("break") if isinstance(outcome.data, dict) else None
        if isinstance(found, dict):
            self.breaks.append({key: found.get(key) for key in ("position", "status", "reason", "released",
                                                                 "timing_source", "drop", "tool_broken",
                                                                 "held_after") if key in found})
        self.phase = "probe"
        if outcome.status == "confirmed" and (found is None or found.get("status") == "broken"):
            if not series.broken:
                known = getattr(self.env, "known_inventory", None)
                self.reference = known() if callable(known) else None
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

    def _following(self, candidate):
        """Candidat qui suivra ``candidate`` une fois cassé, après les mêmes contrôles que ``_probe`` (copie de la
        série, rien n'est changé) ; ``None`` si la série s'arrêterait là."""
        feet, series = self._feet().position, copy.deepcopy(self.series)
        series.record_broken(candidate)
        while (block := series.next(feet)) is not None:
            if screen_candidate(block, feet, permissions=self.env.breaking,
                                block_tags=getattr(self.env, "block_tags", None), block_id=self.goal.block,
                                terrain=getattr(self.env, "terrain", None),
                                reach=getattr(self.env, "break_reach", None) or DEFAULT_REACH) is None:
                return block
            if self.goal.shape == "column":
                return None
        return None

    def _drop_columns(self, feet):
        """Blocs d'origine des ramassages **non finaux** : le bloc cassé le plus bas de chaque colonne (x, z) autre
        que celle du bloc cassé le plus bas de la série (ramassage final, la preuve), dans l'ordre d'une tournée du
        plus proche en plus proche depuis ``feet`` ; au plus ``MAX_DROP_COLUMNS - 1``, les autres sont rendues
        (``skipped``). Une colonne seule (tronc) : aucune visite en plus."""
        final = self.series.lowest()
        lowest = {}
        for block in self.series.broken:
            key = (block[0], block[2])
            if key not in lowest or block[1] < lowest[key][1]:
                lowest[key] = block
        others = [block for key, block in lowest.items() if key != (final[0], final[2])]
        route, x, z = [], feet[0], feet[2]
        while others:
            block = min(others, key=lambda b: (round(math.hypot(x - (b[0] + 0.5), z - (b[2] + 0.5)), 6), b))
            others.remove(block)
            route.append(block)
            x, z = block[0] + 0.5, block[2] + 0.5
        keep = (self.max_drop_columns or MAX_DROP_COLUMNS) - 1
        return route[:keep], [[block[0], block[2]] for block in route[keep:]]

    def _hint_complete(self, gain):
        """Indice de la barre rapide d'un ramassage non final : au moins un objet gagné par bloc cassé, chaque cassage
        devant en rendre un (``drop`` ``expected``). Sert seulement à écourter la tournée ; la preuve reste finale."""
        proven = [entry for entry in self.breaks if entry.get("status") == "broken"]
        if not gain or len(proven) != len(self.series.broken) or any(e.get("drop") != "expected" for e in proven):
            return False
        return sum(gain.values()) >= len(self.series.broken)

    def _last_drop(self):
        """Heure de la dernière chute d'objet, si elle est connue."""
        return None

    def _expected(self):
        """``(objet, nombre)`` attendu du ramassage final : le bloc lui-même, une fois par cassage, si chaque cassage
        devait rendre son butin ; sinon ``None``. Un bloc qui rend autre chose n'est pas compté (``_short``)."""
        sure = len(self.breaks) >= len(self.series.broken) and all(
            entry.get("drop") == "expected" for entry in self.breaks if entry.get("status") == "broken")
        return (self.goal.block, len(self.series.broken)) if sure else None

    def _perched(self, column, height):
        """Un bloc plein connu, posé sur du vide ou de l'inconnu, est resté entre le sol et ``height`` (feuille)."""
        terrain, level = getattr(self.env, "terrain", None), round(self._feet().position[1])
        for y in range(level + 3, height) if terrain is not None else ():
            cell = terrain.get((column[0], y, column[1]))
            if cell is not None and cell.state == "solid" and cell.contradictions == 0:
                return True
        return False

    def _collect(self):
        """Fin de la série : rien de cassé, ou pas de ramassage, conclut ; sinon le ramassage, un pas par ``advance``.
        D'abord un ramassage **non final** (approche, attente, indice par la barre, aucun menu, aucune preuve) par
        colonne de chute autre que celle du bloc cassé le plus bas (``_drop_columns``) ; puis le ramassage final à ce
        bloc (``CollectRun``, recherche bornée comprise), qui prouve le gain de toute la série par l'inventaire."""
        series, goal = self.series, self.goal
        if not series.broken:
            first = series.closed[0] if series.closed else {}
            raise _Stop("blocked", "nothing_broken", first_refusal=first.get("reason"),
                        detail="Aucun bloc de la série n'a été cassé.")
        if not goal.collect:
            raise _Stop("succeeded", "harvested")
        if self.drop_visits is None:
            self.drop_visits, self.skipped_columns = self._drop_columns(self._feet().position)
        if self.collector is None:
            left = max(1, self.max_actions - self.actions)
            seconds = max(1.0, self.max_seconds - (self.env.now() - self.started))
            at, final = (self.drop_visits[0], False) if self.drop_visits else (series.lowest(), True)
            self.collector = CollectRun(CollectDropsGoal(at, final=final),
                                        _SeriesEnv(self.env, self.learned, self.reference),
                                        settings=self.settings, max_actions=left, max_seconds=seconds,
                                        poll=self.poll)
            self.collector.ground = getattr(self, "ground", None)
            if final:
                self.collector.expected = self._expected()
                self.collector.hotbar_proof = self.goal.shape == "tree"
                if self.collector.hotbar_proof and self.collector.expected is not None:
                    self.collector.loot = LootPlan(series.broken, at[1], lambda c: self.collector._block_of(c)[1],
                                                   self._perched, trail=getattr(self, "trail", ()),
                                                   times=getattr(self, "broken_at", ()))
                    self.collector.since = self._last_drop()
        report = self.collector.step()
        self.actions = self.series_actions + self.collector.actions
        if report is None:
            return
        if not self.collector.goal.final:
            at = self.drop_visits.pop(0)
            entry = {"column": [at[0], at[2]], "status": report.status, "reason": report.reason}
            if "hint_gain" in report.evidence:
                entry["hint_gain"] = dict(report.evidence["hint_gain"])
            self.visits.append(entry)
            self.collector, self.series_actions = None, self.actions
            if report.status == "uncertain" or report.reason in ("stopped", "focus_lost"):
                raise _Stop(report.status, report.reason, step="collect_drops", column=entry["column"])
            if self.drop_visits and self._hint_complete(entry.get("hint_gain")):
                # indice (jamais preuve) : au moins un objet par bloc cassé déjà dans la barre : la finale tranche
                self.skipped_columns += [[block[0], block[2]] for block in self.drop_visits]
                self.drop_visits = []
            return  # une colonne non atteinte (refus, trop loin…) n'arrête pas la série : la suivante, puis la finale
        self.collect_report = report
        self._learn(report)
        if report.status == "succeeded":
            lost = {k: v for k, v in report.evidence.items() if k == "missing_count" and v}
            raise _Stop("succeeded", "harvested", produced=report.produced, collect_reason=report.reason, **lost)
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


__all__ = ["BREAK_SECONDS", "HarvestRun", "announce_harvest", "runner"]
