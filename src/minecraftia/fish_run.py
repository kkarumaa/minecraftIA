"""But ``fish`` (PEC-01, docs/eau-et-bateaux.md « C3 : pêche »), simulation seulement.

``{"kind": "fish", "quantity": n, "item"?: "minecraft:cod", "seconds"?: s}`` : tenir la canne, puis des lancers
(``fish_once``) jusqu'à ``quantity`` prises **relues en inventaire** après un ferrage. Sans ``item``, seuls les quatre
poissons vanilla comptent. Si le joueur ne vise pas déjà l'eau, le but tourne lui-même le regard (``scan_area``) vers
une case d'eau vue à portée de lancer, ``MAX_AIMS`` cases au plus, après un seul balayage si aucune n'est connue. Il
ne se déplace pas : le joueur doit déjà être placé près de l'eau.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from .fishing import DEFAULT_WAIT, FISHING_ROD, MIN_WAIT
from .goals import ANNOUNCE_OVERHEAD, GoalRun, _item, _items, _Stop
from .state import Uncertain

GOAL_KEYS = {"kind", "item", "quantity", "seconds"}
MAX_QUANTITY = 64
DEFAULT_SECONDS = 300
MIN_SECONDS, MAX_SECONDS = 60, 600  # mêmes bornes que ``find`` (schéma commun de ``seconds``)
MAX_FISH_ACTIONS = 100
MAX_EMPTY_CASTS = 3  # lancers sans touche consécutifs avant l'arrêt, à qualifier
MAX_NO_GAIN = 2  # ferrages consécutifs sans gain relu avant l'arrêt, à qualifier
PICKUP_SECONDS = 1.5  # s entre le ferrage et la lecture de l'inventaire (vol de la prise), à qualifier
MAX_AIMS = 3  # cases d'eau essayées pour un lancer avant l'arrêt, à qualifier
SEARCH_SCAN = {"band": "ground"}  # un seul balayage par but quand aucune eau à portée n'est connue
FISHES = frozenset({"minecraft:cod", "minecraft:salmon", "minecraft:tropical_fish", "minecraft:pufferfish"})
REASONS = ("fishing_unavailable", "inventory_full", "rod_not_held", "rod_worn", "rod_wear_unreadable", "low_health",
           "health_unknown", "damage_taken", "water_not_targeted", "water_lost", "aim_unreadable",
           "line_already_out", "line_not_reeled", "bobber_unreadable", "bobber_ambiguous", "bobber_lost", "too_dark",
           "frames_too_sparse", "view_moved", "not_game_view", "observation_unavailable", "no_bite", "no_gain",
           "budget_exhausted", "stopped", "focus_lost", "look_failed", "no_water_in_range")


@dataclass(frozen=True)
class FishGoal:
    quantity: int
    item: str | None = None
    seconds: int = DEFAULT_SECONDS


def parse_fish_goal(goal, config):
    if not isinstance(goal, dict) or goal.get("kind") != "fish":
        raise Uncertain("But : « kind » vaut fish.")
    if set(goal) - GOAL_KEYS:
        raise Uncertain("But : clés inconnues " + ", ".join(sorted(set(goal) - GOAL_KEYS)) + ".")
    quantity = goal.get("quantity")
    if type(quantity) is not int or not 1 <= quantity <= MAX_QUANTITY:
        raise Uncertain(f"quantity : entier de 1 à {MAX_QUANTITY} attendu.")
    item = None if goal.get("item") is None else _item(goal["item"], "item")
    seconds = goal.get("seconds", DEFAULT_SECONDS)
    if type(seconds) is not int or not MIN_SECONDS <= seconds <= MAX_SECONDS:
        raise Uncertain(f"seconds : entier de {MIN_SECONDS} à {MAX_SECONDS} attendu.")
    return FishGoal(quantity, item, seconds)


def announce_fish(goal):
    deadline = round(ANNOUNCE_OVERHEAD + goal.seconds, 1)
    return {"deadline_seconds": deadline, "next_poll_seconds": round(min(30.0, max(2.0, deadline / 8)), 1),
            "actions_bound": MAX_FISH_ACTIONS, "cook_seconds": 0.0}


def catch_gains(before, after):
    """Objets gagnés entre deux lectures de 36 cases. Une case illisible d'un côté ne compte pas : une pile
    reconnue plus tard n'est jamais prise pour une prise."""
    total = Counter()
    for old, new in zip(before, after, strict=True):
        if old is False or new is False:
            continue
        if old:
            total[old[0]] -= old[1]
        if new:
            total[new[0]] += new[1]
    return +total


class FishRun(GoalRun):
    """Phases : ``start``, ``hold``, ``inventory``, ``aim``, ``cast``, ``collect``. Aucun déplacement."""

    def __init__(self, goal, env, *, max_actions=MAX_FISH_ACTIONS, max_seconds=1800.0, poll=1.0, **_ignored):
        super().__init__(goal, env, max_actions=max_actions, max_seconds=max_seconds, poll=poll)
        self.slots = None
        self.caught, self.other = Counter(), Counter()
        self.casts = self.empty_casts = self.no_gain = 0
        self.aimed, self.searched = [], False  # cases d'eau essayées pour ce lancer ; balayage déjà fait
        self.line_in_water = False

    def time_left(self):
        return min(super().time_left(), self.goal.seconds - (self.env.now() - self.started))

    def _close_on_block(self, stop, key="close_on_block", cancelled=False):
        return stop  # aucun menu n'est ouvert par ce but

    def abort(self, reason, status="blocked", *, close_menu=False, **evidence):
        return super().abort(reason, status, close_menu=False, **evidence)

    def _finish(self, stop):
        stop.produced = _items(self.caught)
        stop.evidence.update({"casts": self.casts, "line_in_water": self.line_in_water, "item": self.goal.item,
                              "quantity": self.goal.quantity, "other": [dict(entry) for entry in _items(self.other)],
                              "seconds_budget": self.goal.seconds})
        return super()._finish(stop)

    def _start(self):
        self.steps.append({"n": 0, "name": "goal", "kind": type(self.goal).__name__})
        offered = getattr(self.env, "fish_offered", None)
        if not (callable(offered) and offered()):
            raise _Stop("blocked", "fishing_unavailable",
                        detail="La pêche n'est pas offerte : lecture du bouchon ou de la santé indisponible.")
        self.phase = "hold"

    def _hold(self):
        self.act("hold_item", {"item": FISHING_ROD})
        self.phase = "inventory"

    def _read_slots(self):
        return tuple(self.read(lambda: self.env.read_player("full")).slots)

    def _require_room(self):
        if not any(slot is None for slot in self.slots):
            raise _Stop("blocked", "inventory_full")

    def _inventory(self):
        self.slots = self._read_slots()
        self.phase = "aim"

    def _aim(self):
        """Eau visée avant de lancer : sinon une case d'eau vue à portée (un balayage au plus pour en découvrir),
        regardée par ``scan_area``, puis relue au tour suivant."""
        self._require_room()
        if self.read(self.env.fish_water_aimed):
            self.aimed = []
            self.phase = "cast"
            return
        cells = self.env.fish_water_cells()
        if not cells and not self.searched:
            self.searched = True
            self._look(dict(SEARCH_SCAN))
            return
        left = [cell for cell in cells if cell not in self.aimed]
        if not left or len(self.aimed) >= MAX_AIMS:
            raise _Stop("blocked", "water_not_targeted" if self.aimed else "no_water_in_range")
        self.aimed.append(left[0])
        self._look({"targets": [list(left[0])], "water": True})

    def _look(self, args):
        try:
            self.act("scan_area", args)
        except _Stop as stop:
            if stop.status == "blocked" and stop.reason not in ("stopped", "focus_lost"):
                stop.evidence["engine_reason_code"] = stop.reason
                stop.reason = "water_not_targeted"
            raise

    def _cast(self):
        self._require_room()
        wait = int(min(DEFAULT_WAIT, self.time_left() - PICKUP_SECONDS - 5))
        if wait < MIN_WAIT:
            raise _Stop("blocked", "budget_exhausted")
        previous = self.env.fish_report()
        try:
            self.act("fish_once", {"seconds": wait})
        except _Stop as stop:
            report = self.env.fish_report()
            if report is not None and report is not previous:
                self.line_in_water = report.get("line_in_water")
                if report.get("reason") in REASONS:
                    stop.evidence.setdefault("engine_status", stop.status)
                    stop.reason = report["reason"]
            raise
        report = self.env.fish_report()
        if report is None or report is previous:
            raise _Stop("uncertain", "effect_unverified", detail="Aucun compte rendu du lancer.")
        self.casts += 1
        self.line_in_water = report.get("line_in_water")
        if report["outcome"] == "struck":
            self.empty_casts = 0
            self.phase = "collect"
        elif report["outcome"] == "no_bite":
            self.empty_casts += 1
            if self.empty_casts >= MAX_EMPTY_CASTS:
                raise _Stop("blocked", "no_bite")
            self.phase = "aim"
        else:
            raise _Stop("blocked", report["reason"])

    def _collect(self):
        self.env.wait(PICKUP_SECONDS)
        self.waits += 1
        after = self._read_slots()
        gains = catch_gains(self.slots, after)
        self.slots = after
        wanted = FISHES if self.goal.item is None else {self.goal.item}
        counted = 0
        for item, count in gains.items():
            if item in wanted:
                self.caught[item] += count
                counted += count
            else:
                self.other[item] += count
        if sum(self.caught.values()) >= self.goal.quantity:
            raise _Stop("succeeded", "quantity_reached")
        self.no_gain = 0 if gains else self.no_gain + 1
        if self.no_gain >= MAX_NO_GAIN:
            raise _Stop("blocked", "no_gain")
        self.phase = "aim"


__all__ = ["FishGoal", "FishRun", "REASONS", "announce_fish", "catch_gains", "parse_fish_goal"]
