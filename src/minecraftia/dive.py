"""Plongée : décisions pures (EAU-05, docs/eau-et-bateaux.md, tâche A3). Aucune capture, aucune entrée :
``runtime.screen_dive`` lit et tient les touches.

Une plongée est **verticale** : le joueur nage d'abord en surface jusqu'au-dessus de la case visée, descend, puis
remonte par la même colonne. Le chemin de remontée est donc cette colonne d'eau, découverte, sous une surface **vue** ;
sous elle, l'eau peut n'être que **déduite** (D10 ; décision du joueur, 2026-12-24) : F3 ne nomme jamais l'eau profonde.

- ``plan_dive`` refuse avant toute entrée : case non vue, remontée inconnue ou couverte, lave, budget trop court ;
- ``return_time`` est le **seul** calcul du temps à garder pour ressortir la tête : le plan et la surveillance s'en
  servent tous deux ;
- ``ascent_refusal`` et ``swept_refusal`` jugent la remontée depuis les colonnes que le corps touche réellement ;
- ``DiveMonitor`` dit, à chaque lecture de la descente, s'il faut remonter.
"""

import math
from dataclasses import dataclass, replace

from .screen_walk import body_columns
from .state import Uncertain
from .swim import DEFAULT_SWIM_LIMITS, HEAD_PROOF, SURFACE, SwimRefused, column_of, flat, head_out
from .terrain import SOLID, STANDING_EYE, is_hazard
from .water_map import REFUSED, USABLE, in_lava_margin, is_ground, near_lava, surface, water_known

REACHED = "reached"
REFUSALS = {
    "unseen_water": "la case visée n'est pas une eau vue ou déduite.",
    "target_at_surface": "la case visée est à la surface : la nage suffit.",
    "ascent_unknown": "le chemin de remontée n'est pas entièrement connu.",
    "ascent_covered": "le chemin de remontée est couvert.",
    "hazard_on_path": "danger connu au contact de la colonne.",
}


@dataclass(frozen=True)
class DiveLimits:
    """Bornes de la plongée, toutes **à qualifier** en jeu : aucune n'a été mesurée. Les vitesses sont supposées plus
    lentes que celles attendues, pour surestimer les durées. Le temps gardé pour la remontée n'est pas un réglage : il
    se calcule (``return_time``)."""

    sink_speed: float = 2.0  # blocs/s, ``key.sneak`` tenue
    rise_speed: float = 2.0  # blocs/s, ``key.jump`` tenue
    release_seconds: float = 0.5  # pire délai prévu entre le relâchement de ``key.sneak`` et la remontée acceptée
    release_wait: float = 0.05  # s entre deux essais, comprises dans ce délai
    turn_depth: float = 1.1  # blocs perdus à inverser l'élan : descente sans touche, puis mise en vitesse
    center_tolerance: float = 0.4  # blocs entre le joueur et le centre de la colonne avant de descendre
    swim_tries: int = 3  # nages au plus pour se placer au-dessus de la case
    start_delay: float = 0.6  # s avant de juger l'avance
    block_window: float = 0.8  # s
    block_ratio: float = 0.35  # part de la descente attendue
    miss_margin: float = 0.05  # blocs sous le bas de la case visée

    def __post_init__(self):
        if not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in vars(self).values()):
            raise Uncertain("Bornes de plongée invalides.")
        if self.release_wait >= self.release_seconds:
            raise Uncertain("Plongée : l'attente entre deux essais dépasse le délai de relâchement prévu.")


DEFAULT_DIVE_LIMITS = DiveLimits()


def ascent_refusal(terrain, fluids, columns, low, level, deduced=()):
    """Motif qui interdit de remonter droit de la case ``low`` à la surface ``level`` par ``columns``, ou ``None`` :
    ``hazard_on_path``, ``ascent_covered`` ou ``ascent_unknown``. Chaque case doit être de l'eau **vue** ;
    ``deduced`` : comme ``water_map.water_known``, sous la surface seulement."""
    found = set()
    for x, z in columns:
        state = surface(terrain, fluids, (x, level, z))[0]
        if state != USABLE:
            found.add("ascent_covered" if state == REFUSED else "ascent_unknown")
        for y in range(low, level + 3):  # au-dessus de l'eau : place du corps, tête sortie
            cell = (x, y, z)
            known = terrain.get(cell)
            if known is not None and known.state == SOLID and (known.block is None or is_ground(known.block)):
                found.add("ascent_unknown" if known.contradictions else "ascent_covered")
            if y > level:
                continue
            if near_lava(fluids, cell) or in_lava_margin(terrain, fluids, (cell,)):
                found.add("hazard_on_path")
            if not water_known(fluids, cell, deduced):
                found.add("ascent_unknown")
    return next((code for code in ("hazard_on_path", "ascent_covered", "ascent_unknown") if code in found), None)


def swept_refusal(terrain, fluids, position, drift, seconds, low, level, deduced=()):
    """``ascent_refusal`` de toutes les colonnes où ``drift`` (blocs/s) peut porter le joueur en ``seconds``."""
    x, z = flat(position)
    steps = max(1, math.ceil(math.hypot(*drift) * seconds / 0.1))
    columns = set()
    for i in range(steps + 1):
        share = seconds * i / steps
        columns |= body_columns((x + drift[0] * share, z + drift[1] * share))
    return ascent_refusal(terrain, fluids, columns, low, level, deduced)


@dataclass(frozen=True)
class DivePlan:
    """Plongée admise vers la case ``to`` sous la surface ``level`` ; ``seconds`` : durée prévue au pire."""

    to: tuple
    level: int
    seconds: float
    max_seconds: float

    @property
    def column(self):
        return self.to[0], self.to[2]


def climb_time(y, level, limits=DEFAULT_DIVE_LIMITS, swim=DEFAULT_SWIM_LIMITS):
    """Pire durée, ``key.jump`` tenue, jusqu'à la **preuve** de tête sortie, remontée décidée à la hauteur ``y`` :

    - d'abord regagner ce que la descente a encore pris : ``sink_speed`` pendant une lecture, puis ``turn_depth`` ;
    - puis monter, être lu (une lecture) et le rester ``HEAD_PROOF`` s, au moins une lecture de plus ;
    - jamais avant ``settle`` s, que la remontée impose à sa preuve."""
    lost = limits.sink_speed * swim.max_age + limits.turn_depth
    rise = max(0.0, level + SURFACE + swim.head_margin - STANDING_EYE - (y - lost)) / limits.rise_speed
    return max(swim.settle, rise + swim.max_age) + max(HEAD_PROOF, swim.max_age)


def return_time(y, level, limits=DEFAULT_DIVE_LIMITS, swim=DEFAULT_SWIM_LIMITS):
    """Temps à garder pour ressortir depuis la hauteur ``y`` : une lecture avant que la décision suivante ne tombe, le
    pire relâchement prévu de ``key.sneak``, puis ``climb_time``."""
    return swim.max_age + limits.release_seconds + climb_time(y, level, limits, swim)


def plan_dive(terrain, fluids, to, level, max_seconds, limits=DEFAULT_DIVE_LIMITS, swim=DEFAULT_SWIM_LIMITS):
    """``DivePlan``, ou ``SwimRefused`` avec son motif : rien n'a été pressé. Eau déduite acceptée sous la surface."""
    from .bubbles import PULLS, column_kind  # import tardif : ``bubbles`` passe par ce module

    x, y, z = to
    if y > level or not water_known(fluids, to, deduced=True):
        code = "unseen_water"
    elif y == level:
        code = "target_at_surface"
    else:
        code = ascent_refusal(terrain, fluids, {(x, z)}, y, level, deduced=True)
        below = terrain.get((x, y - 1, z))
        if below is not None and is_hazard(below.block):  # un bloc de magma aspire vers le fond
            code = "hazard_on_path"
        if code is None and column_kind(terrain, fluids, (x, z), level, deduced=True) == PULLS:
            code = "hazard_on_path"  # id. d'un fond plus bas : toute la colonne aspire
    if code is not None:
        raise SwimRefused(code, REFUSALS[code])
    climb = climb_time(y, level, limits, swim)
    if climb > swim.rise_seconds:
        raise SwimRefused("dive_too_long", f"remontée estimée à {climb:.1f} s, au-delà de sa borne "
                                           f"({swim.rise_seconds:g} s).")
    seconds = (level + SURFACE - y) / limits.sink_speed + return_time(y, level, limits, swim)
    if seconds > max_seconds:
        raise SwimRefused("dive_too_long", f"aller et remontée estimés à {seconds:.1f} s pour {max_seconds:g} s "
                                           "admises (water.max_dive_seconds).")
    return DivePlan((x, y, z), level, seconds, max_seconds)


class DiveMonitor:
    """Descente : ``None`` pour continuer, ``reached`` ou le premier motif de remontée. ``deadline`` : heure absolue où
    la tête doit être prouvée sortie ; ``safety`` : ``SafetyWatch`` (âge, zone, santé, air bas) ; ``air`` :
    ``AirWatch`` ; ``clear(position, case basse)`` : ``ascent_refusal`` là où le joueur est réellement. Sous l'eau rien
    n'est toléré : une lecture sans position ou sans air fait remonter.

    ``breath(heure)`` (D1) : heure jusqu'à laquelle la respiration aquatique est prouvée, ou ``None``. Demandée à
    **chaque** lecture : dès qu'elle manque, ``deadline``, l'échéance ordinaire, et le doute sur l'air reprennent."""

    def __init__(self, plan, deadline, safety, air, clear, limits=DEFAULT_DIVE_LIMITS, swim=DEFAULT_SWIM_LIMITS,
                 breath=None):
        self.plan, self.deadline, self.safety, self.air, self.clear = plan, deadline, safety, air, clear
        self.limits, self.swim, self.breath = limits, swim, breath or (lambda now: None)
        self.started_at, self.history = None, []

    def step(self, reading, now):
        limits, plan = self.limits, self.plan
        self.started_at = now if self.started_at is None else self.started_at
        if not reading.usable:
            return "unreadable"
        y, bottom = reading.position[1], plan.to[1]
        self.air.step(reading.at, head_out(reading.position, plan.level))
        breathing = self.breath(now)
        air = self.air.judge(reading.air, now, breathing=breathing is not None)
        why = self.safety.step(replace(reading, air=air), now)
        if why is not None:
            return why
        if air is None:
            return "air_unknown"
        deadline = self.deadline if breathing is None else max(self.deadline, breathing)
        if now + return_time(y, plan.level, limits, self.swim) > deadline:
            return "dive_timeout"
        code = self.clear(reading.position, max(bottom, min(math.floor(y), plan.level)))
        if code is not None:
            return code
        if y < bottom + 1:
            inside = y >= bottom - limits.miss_margin and column_of(reading.position) == plan.column
            return REACHED if inside else "target_missed"
        self.history.append((reading.at, y))
        if reading.at - self.started_at > limits.start_delay + limits.block_window:
            first = next(entry for entry in self.history if entry[0] >= reading.at - limits.block_window)
            if first[1] - y < limits.block_ratio * limits.sink_speed * limits.block_window:
                return "path_blocked"
        return None


__all__ = ["DEFAULT_DIVE_LIMITS", "REACHED", "DiveLimits", "DiveMonitor", "DivePlan", "ascent_refusal", "body_columns",
           "climb_time", "plan_dive", "return_time", "swept_refusal"]
