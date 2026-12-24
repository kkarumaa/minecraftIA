"""Trajet immergé sous respiration aquatique prouvée : décisions pures (SUB-01, SUB-04, docs/eau-et-bateaux.md, tâche
D7). Aucune capture, aucune entrée : ``runtime.screen_breath_trip`` lit et tient les touches.

Le temps se compte sur **l'effet** : durée lue dans l'inventaire, moins 10 s (``EffectBook.deadline``). L'air du joueur
n'est que le secours : si l'effet se perd au point le plus loin, il doit suffire à revenir.

- ``judge_effect`` : effet prouvé à cet instant, ou le motif précis de son absence ;
- ``time_refusal`` : **seule** règle de temps, commune au plan, au départ, à chaque lecture et à chaque étape ;
- ``plan_trip`` : chemin d'eau entièrement vu, aller, étapes, retour et marge admis ensemble, sinon refus ;
- ``Stay`` : étape sur place, avec sa durée maximale et sa plus longue durée sans relecture de l'effet ;
- ``PlaceGuide`` et ``Hover`` : conduite jusqu'à la case visée, puis maintien sur place.

La recherche du chemin, le calcul du retour et la conduite sont ceux de ``minecraftia.cave``.
"""

import math
from dataclasses import dataclass, replace

from .cave import (
    DEFAULT_CAVE_LIMITS,
    SHAFT,
    Guide,
    back_time,
    cell_refusal,
    pocket_refusal,
    search,
    travel_time,
    under,
)
from .effects import DURATION_MAX_AGE, ICON_MAX_AGE, WATER_BREATHING
from .state import Uncertain
from .swim import ARRIVED, DEFAULT_SWIM_LIMITS, SwimRefused, center, column_of, flat

STAYED, VISITED = "stayed", "visited"
ABSENT, UNSEEN, TOO_OLD, ENDING = "effect_absent", "effect_unseen", "duration_too_old", "effect_ending"
TOO_SHORT, TOO_FAR = "effect_too_short", "too_far"
STAY_TOO_LONG, STAY_TOO_BLIND, STAY_OVERRUN = "stay_too_long", "stay_too_blind", "stay_overrun"
DETAILS = {
    ABSENT: "respiration aquatique non prouvée : icône non vue ou non lisible, ou durée jamais lue dans l'inventaire.",
    UNSEEN: "icône de respiration aquatique non relue depuis trop longtemps.",
    TOO_OLD: "durée de l'effet lue depuis trop longtemps, ou qui le serait avant la fin des étapes : relire "
             "l'inventaire (read_effects).",
    ENDING: "l'effet finit : il en reste 10 s ou moins.",
    TOO_SHORT: "la durée restante moins 10 s ne couvre pas le trajet, le retour et la marge.",
    TOO_FAR: "si l'effet se perdait au point le plus loin, l'air ordinaire (water.max_dive_seconds) ne suffirait pas "
             "au retour.",
    STAY_TOO_LONG: "la durée maximale de l'étape sur place ne tient pas avec le retour et la marge.",
    STAY_TOO_BLIND: "l'étape sur place reste trop longtemps sans relire l'effet : perdu à son début, l'air ordinaire "
                    "ne suffirait pas au retour.",
    STAY_OVERRUN: "l'étape sur place a dépassé la durée annoncée.",
}


@dataclass(frozen=True)
class TripLimits:
    """Bornes propres à ce trajet, toutes **à qualifier** en jeu ; vitesses et délais sont ceux de ``CaveLimits``."""

    margin_seconds: float = 2.0  # s d'effet gardées en plus du retour
    ready_seconds: float = 6.0  # s : mise à la surface, dérive, regard et air relu plein avant de descendre
    gap: float = 1.0  # blocs : écart du joueur à la case la plus proche que compte ``Guide.back``
    drift: float = 0.25  # blocs du centre de la case avant de s'y ramener, pendant une étape
    slice_seconds: float = 20.0  # s : durée d'un maintien sur place, renouvelé
    max_nodes: int = 24000  # états examinés au plus : une eau ouverte en a bien plus qu'une galerie

    def __post_init__(self):
        if not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in vars(self).values()):
            raise Uncertain("Bornes de trajet immergé invalides.")


DEFAULT_TRIP_LIMITS = TripLimits()


# -- effet ------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Effect:
    """Respiration aquatique prouvée. ``end`` : heure jusqu'à laquelle elle compte (fin prévue moins 10 s) ;
    ``fresh_until`` : heure où la durée lue sera trop ancienne ; ``seen_at`` : dernière vue de l'icône."""

    end: float
    fresh_until: float
    seen_at: float


def judge_effect(book, now):
    """``(Effect, None)``, ou ``(None, motif)``. ``EffectBook.deadline`` décide seul ; le reste nomme la cause."""
    end = book.deadline(WATER_BREATHING, now)
    if WATER_BREATHING not in book.durations:
        return None, ABSENT
    at, seen = book.durations[WATER_BREATHING][1], book.seen[WATER_BREATHING]
    if end is not None:
        return Effect(end, at + DURATION_MAX_AGE, seen), None
    if not 0 <= now - at <= DURATION_MAX_AGE:
        return None, TOO_OLD
    return None, ENDING if 0 <= now - seen <= ICON_MAX_AGE else UNSEEN


# -- étapes et temps --------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Stay:
    """Étape sur place : ``seconds``, durée **maximale** annoncée ; ``blind``, plus longue durée sans relire l'effet
    (toute l'étape par défaut : menu ouvert, lecture longue)."""

    name: str
    seconds: float
    blind: float | None = None

    def __post_init__(self):
        if self.blind is None:
            object.__setattr__(self, "blind", self.seconds)
        numbers = self.seconds, self.blind
        if (not isinstance(self.name, str) or not self.name
                or not all(type(v) in (int, float) and math.isfinite(v) for v in numbers)
                or self.seconds <= 0 or not 0 <= self.blind <= self.seconds):
            raise Uncertain("Étape sur place invalide : nom, durée maximale et durée sans relecture exigés.")


def far_back(cells, cave=DEFAULT_CAVE_LIMITS, swim=DEFAULT_SWIM_LIMITS, limits=DEFAULT_TRIP_LIMITS):
    """Temps à garder pour revenir du bout de ``cells``, au pire de ce que ``Guide.back`` peut rendre en route :
    ``back_time``, descente à relâcher et joueur à un bloc de sa case. La surveillance ne refuse donc jamais pour la
    distance un trajet que le plan a admis."""
    return back_time(cells[::-1], cave, swim) + cave.release_seconds + limits.gap / cave.speed


def time_refusal(effect, now, ahead, stays, back, ordinary, limits=DEFAULT_TRIP_LIMITS):
    """Motif qui interdit de continuer, ou ``None``. ``ahead`` : trajet restant avant les étapes ``stays`` ; ``back`` :
    temps du retour ; ``ordinary`` : durée admise sans respirer. D'abord sans aucune étape, puis avec toutes :

    - l'effet perdu juste après sa dernière relecture laisse encore l'air de revenir ;
    - trajet, étapes, retour et marge tiennent dans la durée restante moins 10 s ;
    - la durée lue reste assez récente jusqu'à la fin des étapes."""
    for some in ((), tuple(stays)):
        seconds = ahead + sum(stay.seconds for stay in some)
        if back + max((stay.blind for stay in some), default=0.0) > ordinary:
            return STAY_TOO_BLIND if some else TOO_FAR
        if now + seconds + back + limits.margin_seconds > effect.end:
            return STAY_TOO_LONG if some else TOO_SHORT
        if now + seconds > effect.fresh_until:
            return TOO_OLD
    return None


@dataclass(frozen=True)
class TripPlan:
    """De l'air ``home`` (case d'eau de surface) à la case des pieds ``to`` par ``cells``. ``out``, ``back`` : durées
    prévues ; ``stays`` : étapes sur place."""

    home: tuple
    to: tuple
    cells: tuple
    out: float
    back: float
    stays: tuple

    @property
    def airless(self):
        """Pire temps sans air (s) : effet perdu au point le plus loin, juste après sa dernière relecture."""
        return self.back + max((stay.blind for stay in self.stays), default=0.0)


def plan_trip(terrain, fluids, home, to, effect, now, stays, ordinary, limits=DEFAULT_TRIP_LIMITS,
              cave=DEFAULT_CAVE_LIMITS, swim=DEFAULT_SWIM_LIMITS, *, allowed=lambda cell: True):
    """``TripPlan``, ou ``SwimRefused`` avant toute entrée."""
    home, to, stays, start = tuple(home), tuple(to), tuple(stays), under(home)
    code = pocket_refusal(terrain, fluids, home)
    if code is not None:
        raise SwimRefused("no_air_here", f"l'air de départ n'est pas une surface vue et praticable ({code}).")
    if to == start:
        raise SwimRefused("already_there", "le joueur est déjà à cette case.")
    if not allowed(to):
        raise SwimRefused("out_of_zone", "la case visée sort de la zone autorisée.")
    code = cell_refusal(terrain, fluids, to)
    if code is not None:
        raise SwimRefused(code, "la case visée et celle du dessus ne sont pas une eau vue, libre et sans danger.")
    wide = replace(cave, max_nodes=limits.max_nodes)
    cells = search(terrain, fluids, start, ordinary, wide, allowed=allowed).get(to)
    if cells is None:
        if to in search(terrain, fluids, start, math.inf, wide, allowed=allowed):
            raise SwimRefused(TOO_FAR, DETAILS[TOO_FAR])
        raise SwimRefused("no_known_way", "aucun chemin d'eau entièrement vu et praticable ne mène à la case.")
    out = cave.dip / cave.climb + travel_time(cells, cave, worst=True)
    plan = TripPlan(home, to, cells, out, far_back(cells, cave, swim, limits), stays)
    code = time_refusal(effect, now, limits.ready_seconds + out, stays, plan.back, ordinary, limits)
    if code is not None:
        raise SwimRefused(code, DETAILS[code])
    return plan


# -- conduite ---------------------------------------------------------------------------------------------------------

class PlaceGuide(Guide):
    """``Guide`` qui s'arrête dans la dernière case au lieu d'y sortir la tête : ``done`` vaut alors ``arrived``."""

    def _arrived(self, position, speed):
        kind, a, b = self.stages[self.index]
        if kind == SHAFT and b[1] > a[1]:  # rien à percer au bout : s'arrêter dans la case, pas la traverser
            return -0.1 <= position[1] - b[1] <= 0.3 and abs(speed[1]) <= 2.0
        return super()._arrived(position, speed)

    def _surfacing(self, reading, now, speed):
        return self._end(ARRIVED)


class Hover(Guide):
    """Maintien dans la case ``cell`` jusqu'à l'heure ``until`` : hauteur tenue par brefs appuis, joueur ramené vers le
    centre s'il dérive. ``done`` vaut ``stayed`` ; ``until`` déjà atteinte : une seule lecture."""

    def __init__(self, cell, air, terrain, now, until, limits=DEFAULT_CAVE_LIMITS, swim=DEFAULT_SWIM_LIMITS, *,
                 drift=DEFAULT_TRIP_LIMITS.drift):
        super().__init__((tuple(cell),), air, terrain, now, limits, swim)
        self.until, self.drift = until, drift

    def step(self, reading, now):
        self.turn = None
        if now >= self.until:
            return self._end(STAYED)
        if not reading.usable:
            return self.keys
        x, y, z = self.cells[0]
        speed, end = self._speed(reading), center((x, z))
        keys = self._height(reading.position[1], speed[1], y, (x, y - 1, z))
        if math.dist(flat(reading.position), end) > self.drift:
            keys = keys | self._toward(reading, speed, end)
        self.keys = frozenset(keys)
        return self.keys


def strayed(cell, position, limits=DEFAULT_TRIP_LIMITS):
    """Le joueur est-il, pendant une étape, plus loin de sa case que ne le compte le temps du retour ?"""
    x, y, z = position
    return column_of(position) != (cell[0], cell[2]) or abs(y - 0.1 - cell[1]) > limits.gap


__all__ = ["ABSENT", "DEFAULT_TRIP_LIMITS", "DETAILS", "ENDING", "STAYED", "STAY_OVERRUN", "STAY_TOO_BLIND",
           "STAY_TOO_LONG", "TOO_FAR", "TOO_OLD", "TOO_SHORT", "UNSEEN", "VISITED", "Effect", "Hover", "PlaceGuide",
           "Stay", "TripLimits", "TripPlan", "far_back", "judge_effect", "plan_trip", "strayed", "time_refusal"]
