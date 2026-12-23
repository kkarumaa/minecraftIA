"""Plan de poses ordonnées (but ``place_blocks``, docs/monde-poser.md, section « Plan de poses ») : machine à états
déterministe, en simulation seulement.

Un but ``{"kind": "place_blocks", "placements": [{"target": [x, y, z], "item": "minecraft:..."}, ...]}`` (et
``resume`` facultatif) exécute les poses **dans l'ordre fourni par la manageuse** (aucun réordonnancement), une par une,
par la capacité ``place_block`` proposée au moteur (``env.propose``, même circuit de validation que tout le reste).
Quand l'objet tenu n'est pas l'objet de la pose, ou qu'il est inconnu, la capacité interne ``hold_item {"item"}`` le
met d'abord en main (elle aussi validée et prouvée par le moteur). Même interface publique que ``GoalRun`` (``step``,
``run``, ``abort``, ``progress``, ``journal``, ``phase``, ``actions``, ``report``) : la sous-mission asynchrone ne
distingue pas les buts.

Garanties :

- chaque pose est vérifiée (``confirmed`` du moteur) avant la suivante ; **arrêt au premier effet absent, incertain ou
  refusé**, jamais de renvoi d'une pose ;
- un effet incertain arrête le but **sans aucune nouvelle entrée** (l'attente du moteur reste posée, à réconcilier) ;
- la permission ``placing`` et tous les contrôles de la pose restent ceux du moteur : rien n'est dupliqué ici ;
- compte rendu chiffré : ``placed`` (cibles posées, dans l'ordre), ``failed_at`` (pose en échec et son code),
  ``remaining`` (poses non faites) ;
- une reprise (``resume``) saute les poses déjà prouvées posées par la sous-mission reprise : jamais de double pose.
"""

from __future__ import annotations

from dataclasses import dataclass

from .engine import WALK_ZONE_MARGIN
from .goals import ACTION_SECONDS, ANNOUNCE_OVERHEAD, GoalReport, GoalRun, _item, _Stop
from .harvest import DEFAULT_REACH, block_reach
from .state import Uncertain
from .travel_run import OnFire, fire_first

MAX_PLACEMENTS = 64  # poses au plus par but
MAX_PLACE_MOVES = 40  # pas d'approche au plus par but (backend qui lit les fluides) ; à qualifier
GOAL_KEYS = {"kind", "placements", "resume"}
PLACEMENT_KEYS = {"target", "item"}
MAX_RESUME_ID = 118  # comme ``smelt`` / ``resume`` (identifiant de sous-mission)
INTERRUPTIONS = ("stopped", "focus_lost")
UNKNOWN = object()  # objet tenu non lu


# ---------------------------------------------------------------------------------------------------
# But
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class PlaceBlocksGoal:
    """But ``place_blocks`` : ``placements`` (tuple de ``(cible, objet)``, cible ``(x, y, z)`` entière, dans l'ordre de
    la manageuse) et ``resume`` (identifiant d'une sous-mission ``place_blocks`` terminée, annulée ou interrompue dont
    les poses prouvées sont sautées ; ``None`` : aucune reprise)."""

    placements: tuple
    resume: str | None = None


def parse_place_goal(goal, config=None):
    """``PlaceBlocksGoal`` d'après un dictionnaire de but ; ``Uncertain`` (motif lisible) si une clé est inconnue, la
    liste vide ou trop longue, une cible invalide ou répétée, un identifiant d'objet invalide. Aucune lecture, aucune
    entrée. La permission ``placing`` (cibles, objets, zone) est vérifiée par le moteur à chaque pose, pas ici."""
    if not isinstance(goal, dict) or goal.get("kind") != "place_blocks":
        raise Uncertain("But : « kind » vaut place_blocks.")
    if set(goal) - GOAL_KEYS:
        raise Uncertain("But : clés inconnues " + ", ".join(sorted(set(goal) - GOAL_KEYS)) + ".")
    placements = goal.get("placements")
    if not isinstance(placements, list) or not 1 <= len(placements) <= MAX_PLACEMENTS:
        raise Uncertain(f"placements : liste de 1 à {MAX_PLACEMENTS} poses attendue.")
    parsed, seen = [], set()
    for index, entry in enumerate(placements):
        if not isinstance(entry, dict):
            raise Uncertain(f"placements[{index}] : objet {{target, item}} attendu.")
        if set(entry) != PLACEMENT_KEYS:
            unknown = sorted(set(entry) - PLACEMENT_KEYS)
            raise Uncertain(f"placements[{index}] : " + (f"clés inconnues {', '.join(unknown)}." if unknown
                                                         else "target et item sont exigés."))
        target = entry["target"]
        if (not isinstance(target, (list, tuple)) or len(target) != 3
                or any(type(part) is not int for part in target)):
            raise Uncertain(f"placements[{index}].target : bloc [x, y, z] entier attendu.")
        target = tuple(target)
        if target in seen:
            raise Uncertain(f"placements[{index}].target : cible déjà présente plus tôt dans le plan.")
        seen.add(target)
        parsed.append((target, _item(entry["item"], f"placements[{index}].item")))
    resume = goal.get("resume")
    if resume is not None and (not isinstance(resume, str) or not 1 <= len(resume) <= MAX_RESUME_ID):
        raise Uncertain("resume : identifiant de sous-mission attendu.")
    return PlaceBlocksGoal(tuple(parsed), resume)


def placed_from_record(record):
    """Poses **prouvées** d'une sous-mission ``place_blocks`` enregistrée (``memory.get``) : liste de ``(cible,
    objet)``, lues dans ``result.placed`` (avancement enregistré après chaque pas, y compris d'une sous-mission
    interrompue par un redémarrage) et ``result.report.evidence.placed`` (compte rendu final). ``Uncertain`` si
    l'enregistrement n'est pas celui d'un but ``place_blocks``."""
    request = (record or {}).get("request") or {}
    goal = (request.get("criteria") or {}).get("goal") or {}
    if not isinstance(goal, dict) or goal.get("kind") != "place_blocks":
        raise Uncertain("resume : cette sous-mission n'est pas un plan de poses (place_blocks).")
    result = record.get("result") or {}
    entries = list(result.get("placed") or [])
    entries += list(((result.get("report") or {}).get("evidence") or {}).get("placed") or [])
    done = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        target, item = entry.get("target"), entry.get("item")
        if (isinstance(target, list) and len(target) == 3 and all(type(part) is int for part in target)
                and isinstance(item, str) and (tuple(target), item) not in done):
            done.append((tuple(target), item))
    return done


def announce_place(goal, done=()):
    """Délai annoncé à la manageuse pour un but ``place_blocks`` (calculé par le code, **sans lecture du jeu**) : une
    pose par cible restante et un ``hold_item`` par suite de poses du même objet, ``ACTION_SECONDS`` chacun, plus
    ``ANNOUNCE_OVERHEAD``. ``actions_bound`` (le budget ``max_actions``) compte en plus, pour chaque pose qui suit une
    pose du même objet, un ``hold_item`` et une seconde proposition de la pose (objet tenu changé ou inconnu, pile
    épuisée). Même forme que ``goals.announce_goal``."""
    done = set(done)
    todo = [entry for entry in goal.placements if entry not in done]
    runs = sum(1 for index, entry in enumerate(todo) if index == 0 or entry[1] != todo[index - 1][1])
    expected = len(todo) + runs
    bound = max(1, expected + 2 * (len(todo) - runs))
    deadline = round(ANNOUNCE_OVERHEAD + ACTION_SECONDS * expected, 1)
    return {"deadline_seconds": deadline, "next_poll_seconds": round(min(30.0, max(2.0, deadline / 8)), 1),
            "actions_bound": bound, "cook_seconds": 0.0}


def _held(value):
    """``(objet, quantité)`` d'un objet tenu lu (``block_place.Held`` ou dictionnaire ``item``/``count``), ou
    ``UNKNOWN`` (non lu, ou quantité non lue). Main vide prouvée : ``(None, 0)``."""
    if value is None:
        return UNKNOWN
    if isinstance(value, dict):
        item, count = value.get("item"), value.get("count")
    else:
        item, count = getattr(value, "item", UNKNOWN), getattr(value, "count", None)
    if item is UNKNOWN or (item is not None and type(count) is not int):
        return UNKNOWN
    return (item, 0 if item is None else count)


# ---------------------------------------------------------------------------------------------------
# Exécution
# ---------------------------------------------------------------------------------------------------

class PlacePlanRun(GoalRun):
    """Machine à états d'un but ``place_blocks``. Phases : ``start`` (lecture, vue de jeu exigée), ``check`` (lecture
    de l'objet tenu, sans entrée), ``hold`` (``hold_item``), ``verify_hold`` (relecture de l'objet tenu après
    ``hold_item``), ``place`` (``place_block``). Chaque ``advance()`` fait **un seul pas borné**.

    ``env`` : ``GoalEnv`` (``observe``, ``propose(nom, args) -> Outcome``, ``now``, ``check_stop`` facultatif).
    Lecteur de l'objet tenu : ``env.held_item(observation)`` s'il existe, sinon ``held`` (facultatif, par exemple
    ``ScreenControl.held_item``) ; il rend ``block_place.Held``, un dictionnaire ``item``/``count`` ou ``None``
    (inconnu).
    ``details`` (facultatif) : appelable sans argument qui rend **puis oublie** le dernier résultat complet du moteur
    (champs additifs ``place`` et ``hotbar``), ou ``None`` ; sans lui, ``support``/``face``/``sneaked`` ne sont pas
    rapportés. ``done`` : ``(cible, objet)`` déjà posés par une sous-mission reprise (sautés, jamais reposés).

    Objet tenu, avec lecteur : avant chaque pose, une lecture neuve ; objet différent, main vide ou objet **inconnu**
    (dessin jamais appris dans un menu) : ``hold_item`` (il ouvre l'inventaire si la barre est illisible, où le dessin
    s'apprend), puis relecture : toujours inconnu, arrêt ``held_unknown`` ; autre objet, arrêt ``held_mismatch``.
    Sans lecteur : ``hold_item`` avant la première pose et à chaque changement d'objet ; une pose refusée (avant
    toute entrée) qui suit une pose du même objet sans ``hold_item`` intercalé (pile épuisée) est proposée **une seule
    fois** de plus après un ``hold_item``."""

    def __init__(self, goal, env, *, held=None, details=None, done=(), max_actions=80, max_seconds=1800.0, poll=1.0,
                 **_ignored):
        super().__init__(goal, env, max_actions=max_actions, max_seconds=max_seconds, poll=poll)
        own = getattr(env, "held_item", None)  # lecteur de l'environnement d'abord, sinon celui donné (backend)
        self.held_reader = own if callable(own) else held if callable(held) else None
        self.details = details
        self.done = {(tuple(target), item) for target, item in done}
        self.index = 0
        self.placed = []  # {"index", "target", "item", "support"?, "face"?, "sneaked"?}
        self.skipped = []  # {"index", "target", "item"} déjà posés par la sous-mission reprise
        self.failed_at = None
        self.held = None  # sans lecteur : objet mis en main par le dernier ``hold_item`` confirmé de ce but
        self.fresh_hold = False  # vrai entre un ``hold_item`` confirmé et la pose suivante
        self.retried = set()  # index des poses déjà proposées une seconde fois
        self.moves = 0  # pas d'approche (``_approach_place``)

    # -- compte rendu -----------------------------------------------------------------------------------

    def _remaining(self):
        return len(self.goal.placements) - len(self.placed) - len(self.skipped)

    def progress(self):
        progress = super().progress()
        progress.update({"placed": [dict(entry) for entry in self.placed], "remaining": self._remaining(),
                         "total": len(self.goal.placements)})
        if self.skipped:
            progress["skipped"] = [dict(entry) for entry in self.skipped]
        return progress

    def _close_on_block(self, stop, key="close_on_block", cancelled=False):
        """Aucune fermeture de menu ici : ``hold_item`` ferme lui-même l'inventaire qu'il ouvre."""
        return stop

    def abort(self, reason, status="blocked", *, close_menu=False, **evidence):
        return super().abort(reason, status, close_menu=False, **evidence)

    def _finish(self, stop):
        if stop.status != "succeeded" and self.failed_at is None and self.index < len(self.goal.placements):
            target, item = self.goal.placements[self.index]
            self.failed_at = {"index": self.index, "target": list(target), "item": item, "step": None,
                              "code": stop.reason, "reason": str(stop.evidence.get("detail", ""))}
        stop.evidence.setdefault("placed", [dict(entry) for entry in self.placed])
        stop.evidence.setdefault("failed_at", None if self.failed_at is None else dict(self.failed_at))
        stop.evidence.setdefault("remaining", self._remaining())
        stop.evidence.setdefault("total", len(self.goal.placements))
        if self.skipped:
            stop.evidence.setdefault("skipped", [dict(entry) for entry in self.skipped])
        return super()._finish(stop)

    # -- outils ---------------------------------------------------------------------------------------

    def _drain(self):
        found = self.details() if callable(self.details) else None
        return found if isinstance(found, dict) else {}

    def _propose(self, name, args):
        """Un pas proposé au moteur (une entrée possible), **jamais renvoyé** : ``(Outcome, détail)``."""
        self._check_stop()
        self._drain()  # aucun détail d'un pas précédent n'est attribué à celui-ci
        self.actions += 1
        outcome = self.env.propose(name, args)
        extra = self._drain()
        step = {"n": self.actions, "name": name, "args": args, "status": outcome.status, "index": self.index}
        if outcome.status != "confirmed":
            step.update({"reason": outcome.reason, "code": outcome.code})
        self.steps.append(step)
        if fire_first(outcome):  # rien n'est parti : la réaction au feu d'abord, puis la même pose
            raise OnFire
        return outcome, extra

    def _stop_at(self, status, code, step, reason="", engine_code="", **evidence):
        target, item = self.goal.placements[self.index]
        self.failed_at = {"index": self.index, "target": list(target), "item": item, "step": step, "code": code,
                          "reason": reason, "engine_code": engine_code}
        raise _Stop(status, code, step=step, engine_reason=reason, code=engine_code, **evidence)

    def _refused(self, step, outcome, extra):
        """Refus du moteur : code ``stopped``/``focus_lost``, motif structuré de la barre rapide (``hotbar_full``,
        ``inventory_full``… du champ additif ``hotbar``), sinon ``engine_refused`` (motif lisible dans ``reason``)."""
        hotbar = extra.get("hotbar") if isinstance(extra.get("hotbar"), dict) else None
        if outcome.code in INTERRUPTIONS:
            code = outcome.code
        elif hotbar is not None and isinstance(hotbar.get("reason"), str) and hotbar["reason"]:
            code = hotbar["reason"]
        elif isinstance(extra.get("detail_code"), str) and extra["detail_code"]:
            code = extra["detail_code"]  # motif précis du moteur (``no_support``, ``target_occupied``…)
        else:
            code = "engine_refused"
        self._stop_at("blocked", code, step, outcome.reason, outcome.code,
                      **({"hotbar": hotbar} if hotbar is not None else {}))

    def _read_held(self):
        """Lecture neuve et objet tenu : ``(objet, quantité)`` ou ``UNKNOWN``. Aucune entrée."""
        observation = self.read(self.env.observe)
        reading = observation.reading
        if reading.screen != "jeu":
            raise _Stop("blocked", "unexpected_screen", screen=reading.screen,
                        menu=getattr(observation, "menu_kind", None))
        try:
            return _held(self.held_reader(observation))
        except Uncertain:
            return UNKNOWN

    def _next(self):
        """Pose suivante non sautée ; fin ``succeeded`` quand il n'en reste aucune."""
        placements = self.goal.placements
        while self.index < len(placements) and placements[self.index] in self.done:
            target, item = placements[self.index]
            self.skipped.append({"index": self.index, "target": list(target), "item": item})
            self.index += 1
        if self.index >= len(placements):
            raise _Stop("succeeded", "blocks_placed", placed_count=len(self.placed))
        if self.held_reader is not None:
            self.phase = "check"
        else:
            self.phase = "place" if self.held == placements[self.index][1] else "hold"

    # -- phases ---------------------------------------------------------------------------------------

    def _start(self):
        self.steps.append({"n": 0, "name": "goal", "kind": type(self.goal).__name__,
                           "placements": len(self.goal.placements)})
        observation = self.read(self.env.observe)
        reading = observation.reading
        if reading.screen != "jeu":
            raise _Stop("blocked", "unexpected_screen", screen=reading.screen,
                        menu=getattr(observation, "menu_kind", None))
        self._next()

    def _check(self):
        item = self.goal.placements[self.index][1]
        held = self._read_held()
        self.steps.append({"n": self.actions, "name": "held", "index": self.index,
                           "held": "unknown" if held is UNKNOWN else {"item": held[0], "count": held[1]}})
        self.phase = "place" if held is not UNKNOWN and held[0] == item and held[1] >= 1 else "hold"

    def _hold(self):
        item = self.goal.placements[self.index][1]
        self.held, self.fresh_hold = None, False
        outcome, extra = self._propose("hold_item", {"item": item})
        if outcome.status == "confirmed":
            self.held, self.fresh_hold = item, True
            self.phase = "verify_hold" if self.held_reader is not None else "place"
            return
        if outcome.status == "uncertain":  # l'attente du moteur reste posée : aucune nouvelle entrée
            self._stop_at("uncertain", "hold_unverified", "hold_item", outcome.reason, outcome.code)
        self._refused("hold_item", outcome, extra)

    def _verify_hold(self):
        item = self.goal.placements[self.index][1]
        held = self._read_held()
        self.steps.append({"n": self.actions, "name": "held", "index": self.index, "after": "hold_item",
                           "held": "unknown" if held is UNKNOWN else {"item": held[0], "count": held[1]}})
        if held is UNKNOWN:
            self._stop_at("blocked", "held_unknown", "hold_item",
                          "Objet tenu toujours illisible après hold_item : aucune pose.")
        if held[0] != item or held[1] < 1:
            self._stop_at("blocked", "held_mismatch", "hold_item",
                          f"Objet tenu après hold_item : {held[0]} (x{held[1]}), pas {item}.",
                          held={"item": held[0], "count": held[1]})
        self.phase = "place"

    def _approach_place(self):
        """Cible hors de portée, backend qui lit les fluides : un pas vers elle, à pied ou à la nage, puis la pose est
        reprise (docs/eau-et-bateaux.md, A4). Sans lecture des fluides : aucun déplacement, comme avant. Vrai si ce
        tour a servi à l'approche."""
        if not self.trip.offered():
            return False
        target = self.goal.placements[self.index][0]
        position = self.read(self.env.observe).reading.position
        if position is None or block_reach(position, target) <= DEFAULT_REACH:
            return False
        if self.moves >= MAX_PLACE_MOVES:
            self._stop_at("blocked", "path_blocked", "approach", "Trop de pas d'approche.")
        if not self.moves:
            self.max_actions += 2 * MAX_PLACE_MOVES  # l'approche ne prend rien au budget des poses
        self.moves += 1
        zone, steps = getattr(self.env.config, "zone", None), getattr(self.env, "step_offered", None)
        try:
            move = self.trip.next(
                position, target, steps=bool(callable(steps) and steps()),
                contains=None if zone is None else (lambda point: zone.contains(point, WALK_ZONE_MARGIN)))
        except Uncertain as error:
            self._stop_at("blocked", "no_route", "approach", str(error))
        if move is not None:
            self.act(move[0], {"to": move[1]})
        return True

    def _place(self):
        if self._approach_place():
            return
        target, item = self.goal.placements[self.index]
        outcome, extra = self._propose("place_block", {"target": list(target), "item": item})
        place = extra.get("place") if isinstance(extra.get("place"), dict) else None
        detail = {"place": place} if place is not None else {}
        if outcome.status == "confirmed":
            entry = {"index": self.index, "target": list(target), "item": item}
            if place is not None:
                entry.update({key: place[key] for key in ("support", "face", "sneaked") if key in place})
            self.placed.append(entry)
            self.fresh_hold = False
            self.index += 1
            self._next()
            return
        if outcome.status == "uncertain":  # effet non prouvé : arrêt immédiat, l'attente reste au moteur
            self._stop_at("uncertain", "place_unverified", "place_block", outcome.reason, outcome.code, **detail)
        if outcome.status == "failed" and (outcome.code == "action_failed"
                                           or (place or {}).get("status") == "not_placed"):
            self._stop_at("blocked", "place_absent", "place_block", outcome.reason, outcome.code, **detail)
        if (outcome.status == "refused" and self.held_reader is None and outcome.code not in INTERRUPTIONS
                and not self.fresh_hold and self.index not in self.retried):
            # Sans lecteur de l'objet tenu : refus avant toute entrée après une pose du même objet, la main a pu
            # changer (pile épuisée). Un seul ``hold_item``, puis une seule nouvelle proposition de cette pose.
            self.retried.add(self.index)
            self.steps.append({"n": self.actions, "name": "rehold", "index": self.index, "reason": outcome.reason})
            self.held, self.phase = None, "hold"
            return
        self._refused("place_block", outcome, extra)


def run_place_plan(env, goal, *, held=None, details=None, done=(), max_actions=None, max_seconds=1800.0):
    """Déroule un but ``place_blocks`` (dictionnaire) dans ``env`` et rend un ``GoalReport`` ; but invalide : compte
    rendu ``blocked`` ``invalid_goal`` sans aucune lecture. ``max_actions`` par défaut : ``actions_bound`` annoncé."""
    try:
        parsed = parse_place_goal(goal, getattr(env, "config", None))
        bound = max_actions or announce_place(parsed, done)["actions_bound"]
        run = PlacePlanRun(parsed, env, held=held, details=details, done=done, max_actions=bound,
                           max_seconds=max_seconds)
    except Uncertain as error:
        return GoalReport("blocked", "invalid_goal", evidence={"detail": str(error)})
    return run.run()


__all__ = ["MAX_PLACEMENTS", "PlaceBlocksGoal", "PlacePlanRun", "announce_place", "parse_place_goal",
           "placed_from_record", "run_place_plan"]
