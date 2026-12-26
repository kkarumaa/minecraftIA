"""Rapides et chutes d'eau : décisions pures (DIF-01, docs/eau-et-bateaux.md, tâche B1). Aucune capture, aucune entrée.

- Courant fort : la carte ne le montre pas. ``plan_crossing`` exige donc, avant toute entrée, que tout ce qu'il peut
  atteindre autour de la ligne soit vu, et que l'autre rive ait une sortie connue. Une fois la dérive **mesurée**,
  ``choose_arrival`` vise en biais l'arrivée la plus rapide que la nage compense.
- Chute : ``plan_fall`` n'admet qu'une colonne d'eau entièrement vue, de hauteur bornée, ouverte à l'air sur un côté
  (secours à toute hauteur), avec une berge connue à l'arrivée. ``FallMonitor`` surveille le passage.
"""

import math
from collections import deque
from dataclasses import dataclass, replace

from .bubbles import PULLS, column_kind
from .dive import ascent_refusal
from .state import Uncertain
from .swim import (
    SURFACE,
    SwimRefused,
    center,
    column_of,
    compensate,
    flat,
    head_out,
    known_banks,
    line_refusal,
    swimmable,
    water_path,
)
from .terrain import EMPTY, SOLID
from .water_map import DRY, SIDES, UNKNOWN, USABLE, WATER, in_lava_margin, near_lava, surface

REACHED = "reached"


@dataclass(frozen=True)
class RapidsLimits:
    """Bornes supposées, toutes **à qualifier** en jeu."""

    belt: int = 3  # cases d'eau autour de la ligne où le courant peut porter le joueur pendant une mesure
    shift: float = 8.0  # blocs entre l'arrivée demandée et une arrivée en biais, le long de la rive
    exit_path: int = 4  # cases entre une arrivée et l'eau d'une berge connue
    tries: int = 6  # mesures et tronçons au plus par traversée
    max_fall: int = 4  # blocs de dénivelé d'une chute
    climb_speed: float = 1.2  # blocs/s, saut tenu dans une eau qui tombe
    sink_speed: float = 2.0  # blocs/s, ``key.sneak`` tenue
    out_seconds: float = 1.5  # sortie de la chute par son côté ouvert
    splash: float = 1.2  # s : retombée dans le bassin avant de prouver la tête sortie
    enter_seconds: float = 2.0  # s pour entrer dans la colonne depuis le bassin
    block_window: float = 0.8  # s
    block_ratio: float = 0.35  # part de l'avance attendue

    def __post_init__(self):
        if not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in vars(self).values()):
            raise Uncertain("Bornes des rapides invalides.")


DEFAULT_RAPIDS_LIMITS = RapidsLimits()


# -- courant ----------------------------------------------------------------------------------------------------------

def belt_refusal(terrain, fluids, position, column, level, belt):
    """Motif si, à ``belt`` cases d'eau de la ligne, le courant peut mener à une case non vue (``belt_unknown``), au
    bord d'une chute (``fall_on_belt``), à de la lave ou à un fond qui aspire ; ``None`` sinon. Un bloc plein connu
    arrête le joueur sans danger."""
    return next((code for code, _cell in _belt(terrain, fluids, position, column, level, belt)), None)


def belt_doubts(terrain, fluids, position, column, level, belt=DEFAULT_RAPIDS_LIMITS.belt):
    """Cases à regarder pour que ``belt_refusal`` se prononce ; ``None`` si un danger connu interdit la traversée."""
    found = tuple(_belt(terrain, fluids, position, column, level, belt))
    return None if any(code != "belt_unknown" for code, _ in found) else tuple(cell for _, cell in found)


def _belt(terrain, fluids, position, column, level, belt):
    """``(motif, case)`` de chaque case de la bande qui interdit la traversée, les plus proches de la ligne d'abord."""
    start, end = flat(position), center(column)
    steps = max(1, math.ceil(math.dist(start, end) / 0.1))
    seeds = {(math.floor(start[0] + (end[0] - start[0]) * i / steps),
              math.floor(start[1] + (end[1] - start[1]) * i / steps)) for i in range(steps + 1)}
    depth, queue = dict.fromkeys(seeds, 0), deque(sorted(seeds))
    while queue:
        x, z = here = queue.popleft()
        cell = (x, level, z)
        known = terrain.get(cell)
        if in_lava_margin(terrain, fluids, (cell, (x, level + 1, z))):
            yield "hazard_on_path", cell
            continue
        if not swimmable(terrain, fluids, here, level):
            if known is None or known.state != SOLID or known.contradictions:
                yield "fall_on_belt" if fluids.state(cell) == DRY else "belt_unknown", surface(
                    terrain, fluids, cell)[1] or cell  # souvent la case du dessus : l'eau, elle, est déjà lue
            continue
        if column_kind(terrain, fluids, here, level) == PULLS:
            yield "pull_on_path", cell
            continue
        if depth[here] == belt:
            continue
        for dx, dz in SIDES:
            other = x + dx, z + dz
            if other not in depth:
                depth[other] = depth[here] + 1
                queue.append(other)


def plan_crossing(terrain, fluids, position, goal, level, entries=(), limits=DEFAULT_RAPIDS_LIMITS):
    """Colonnes d'arrivée admises (``goal`` et ses voisines le long de la même rive, chacune près d'une berge connue).
    ``SwimRefused`` avant toute entrée sinon."""
    code = line_refusal(terrain, fluids, position, goal, level) or belt_refusal(
        terrain, fluids, position, goal, level, limits.belt)
    if code is not None:
        raise SwimRefused(code, "la ligne ou l'eau où le courant peut porter n'est pas sûre et entièrement vue.")
    end = center(goal)
    banks = [shore.water_column for shore in known_banks(terrain, fluids, (end[0], level, end[1]), level, entries)]
    start = flat(position)
    length = math.dist(start, end) or 1.0
    unit = (end[0] - start[0]) / length, (end[1] - start[1]) / length
    reach, found = math.ceil(limits.shift), []
    for dx in range(-reach, reach + 1):
        for dz in range(-reach, reach + 1):
            column = goal[0] + dx, goal[1] + dz
            if (math.hypot(dx, dz) <= limits.shift and abs(dx * unit[0] + dz * unit[1]) <= 1.01
                    and any(abs(column[0] - x) + abs(column[1] - z) <= limits.exit_path for x, z in banks)
                    and swimmable(terrain, fluids, column, level)):
                found.append(column)
    if goal not in found:
        raise SwimRefused("no_known_exit", "aucune berge connue près de l'arrivée.")
    return tuple(found)


def choose_arrival(terrain, fluids, position, columns, level, drift, avoid=(), keep=None):
    """Arrivée la plus rapide que la nage atteint droit malgré la dérive mesurée, ou ``None`` : courant trop fort.
    ``keep`` : arrivée déjà visée, gardée à durée voisine."""
    start, best = flat(position), None
    for column in columns:
        course = compensate(start, center(column), drift)
        if course is None:
            continue
        cost = math.dist(start, center(column)) / course[1] - (0.3 if column == keep else 0.0), column
        if (best is None or cost < best) and line_refusal(
                terrain, fluids, position, column, level, avoid=avoid, started=True) is None:
            best = cost
    return None if best is None else best[1]


# -- chute ------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class FallPlan:
    """Chute ``column`` de ``low`` à ``high`` (cases d'eau de surface), ouverte vers la colonne ``side`` du bassin."""

    column: tuple
    side: tuple
    low: int
    high: int
    up: bool
    seconds: float


def _open_side(terrain, fluids, column, low, high):
    """Colonne voisine du bassin dont tout l'air, jusqu'au-dessus de la chute, est prouvé libre ; ``None`` sinon. Sa
    case du bas est prouvée sèche ; les autres, rarement traversées jusqu'en bas par un regard, peuvent n'être que
    lues vides : un fluide y tomberait jusqu'à celle du bas."""

    def free(cell):
        known = terrain.get(cell)
        return fluids.state(cell) == DRY or (
            cell[1] > low + 1 and fluids.state(cell) == UNKNOWN and known is not None and known.state == EMPTY
            and not known.contradictions and not near_lava(fluids, cell))

    for dx, dz in SIDES:
        x, z = side = column[0] + dx, column[1] + dz
        cells = [(x, y, z) for y in range(low + 1, high + 3)]
        if (swimmable(terrain, fluids, side, low) and all(free(cell) for cell in cells)
                and not any((known := terrain.get(cell)) is not None and known.state == SOLID for cell in cells)):
            return side
    return None


def _foot(terrain, fluids, cell):
    """Pied de la chute, dans le bassin : cerné d'eau, aucun regard ne le nomme jamais (vu en jeu). Une case lue vide
    sous une eau vue est pourtant de l'eau, puisque celle du dessus y tombe. La lave et sa marge l'excluent."""
    x, y, z = cell
    known = terrain.get(cell)
    return (known is not None and known.state == EMPTY and not known.contradictions
            and fluids.state(cell) == UNKNOWN and fluids.state((x, y + 1, z)) == WATER
            and not near_lava(fluids, cell) and not in_lava_margin(terrain, fluids, (cell,)))


def plan_fall(terrain, fluids, position, to, level, max_seconds, entries=(), limits=DEFAULT_RAPIDS_LIMITS):
    """``FallPlan`` de la surface ``level`` du joueur à la case d'eau ``to`` de la chute, ou ``SwimRefused``."""
    x, y, z = to
    column, up, low, high = (x, z), y > level, min(y, level), max(y, level)

    def refuse(code, message):
        raise SwimRefused(code, message)

    if low == high:
        refuse("not_a_fall", "la case visée est à la hauteur du joueur.")
    if high - low > limits.max_fall:
        refuse("fall_too_high", f"dénivelé de {high - low} blocs pour {limits.max_fall} admis.")
    if surface(terrain, fluids, (x, high, z))[0] != USABLE:
        refuse("ascent_unknown", "le haut de la chute n'est pas une surface vue et découverte.")
    code = ascent_refusal(terrain, fluids, {column}, low + 1 if _foot(terrain, fluids, (x, low, z)) else low, high)
    if code is not None:
        refuse(code, "la chute n'est pas une colonne d'eau vue, libre et sans danger.")
    if column_kind(terrain, fluids, column, high) == PULLS:
        refuse("pull_on_path", "le fond de la chute aspire.")
    side = _open_side(terrain, fluids, column, low, high)
    if side is None:
        refuse("no_side_exit", "aucun côté de la chute n'est prouvé ouvert à l'air au-dessus du bassin.")
    first, last = (side, column) if up else (column, side)
    here = column_of(position)
    if water_path(terrain, fluids, here, first, level) is None:
        refuse("unseen_on_path", "aucun chemin d'eau vue jusqu'à la chute.")
    end = center(last)
    if not known_banks(terrain, fluids, (end[0], y, end[1]), y, entries):
        refuse("no_known_exit", "aucune berge connue à l'arrivée de la chute.")
    speed = limits.climb_speed if up else limits.sink_speed
    seconds = (high - low + 1) / speed + limits.out_seconds
    if seconds > max_seconds:
        refuse("dive_too_long", f"passage estimé à {seconds:.1f} s pour {max_seconds:g} s admises.")
    return FallPlan(column, side, low, high, up, seconds)


class FallMonitor:
    """Passage dans la chute : ``None``, ``reached`` ou le motif d'une sortie par le côté ouvert. Sous l'eau, rien n'est
    toléré : une lecture sans position ou sans air suffit. ``deadline`` : heure absolue ; ``out_seconds`` est gardé."""

    def __init__(self, plan, started_at, deadline, safety, air, limits=DEFAULT_RAPIDS_LIMITS):
        self.plan, self.started_at, self.deadline, self.limits = plan, started_at, deadline, limits
        self.safety, self.air, self.entered_at, self.history = safety, air, None, []

    def step(self, reading, now):
        plan, limits = self.plan, self.limits
        if not reading.usable:
            return "unreadable"
        y, inside = reading.position[1], column_of(reading.position) == plan.column
        self.air.step(reading.at, head_out(reading.position, plan.high if inside or y >= plan.high else plan.low))
        air = self.air.judge(reading.air, now)
        why = self.safety.step(replace(reading, air=air), now)
        if why is not None:
            return why
        if air is None:
            return "air_unknown"
        if now + limits.out_seconds > self.deadline:
            return "dive_timeout"
        if head_out(reading.position, plan.high, 0.1) if plan.up else inside and y < plan.low + 1:
            return REACHED
        if not inside:
            if not plan.up and column_of(reading.position) == plan.side:
                return REACHED  # poussé par la chute au-dessus du bassin : l'appelant y prouve la tête sortie
            late = now - self.started_at > limits.enter_seconds
            return "left_column" if self.entered_at is not None or not plan.up else "path_blocked" if late else None
        self.entered_at = reading.at if self.entered_at is None else self.entered_at
        self.history.append((reading.at, y))
        if reading.at - self.entered_at > 2 * limits.block_window:
            first = next(entry for entry in self.history if entry[0] >= reading.at - limits.block_window)
            speed = limits.climb_speed if plan.up else limits.sink_speed
            if abs(y - first[1]) < limits.block_ratio * speed * limits.block_window:
                return "path_blocked"
        return None


__all__ = ["DEFAULT_RAPIDS_LIMITS", "REACHED", "SURFACE", "FallMonitor", "FallPlan", "RapidsLimits", "belt_refusal",
           "belt_doubts", "choose_arrival", "plan_crossing", "plan_fall"]
