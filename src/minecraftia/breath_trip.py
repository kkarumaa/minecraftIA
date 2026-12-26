"""Trajet immergé sous respiration aquatique prouvée : décisions pures (SUB-01, SUB-04, docs/eau-et-bateaux.md, tâche
D7 et D9). Aucune capture, aucune entrée : ``runtime.screen_breath_trip`` lit et tient les touches.

Le temps se compte sur **l'effet** seul : durée lue dans l'inventaire, moins 10 s (``EffectBook.deadline``). L'air
ordinaire ne borne rien (décision de l'opérateur, D9). **Risque accepté** : un effet perdu d'un coup au loin peut
noyer le joueur avant la fin du retour ; ``TripPlan.airless`` dit ce pire temps.

- ``judge_effect`` : effet prouvé à cet instant, ou le motif précis de son absence ;
- ``time_refusal`` : **seule** règle de temps, commune au plan, au départ, à chaque lecture et à chaque étape ;
- ``find_way`` : chemin le plus rapide vers une case, borné par la durée, la zone et le nombre d'états ;
- ``plan_trip`` : chemin d'eau entièrement vu, aller, étapes, retour et marge admis ensemble, sinon refus ;
- ``Stay`` : étape sur place, avec sa durée maximale et sa plus longue durée sans relecture de l'effet ;
- ``PlaceGuide`` et ``Hover`` : conduite jusqu'à la case visée, puis maintien sur place.

Les règles d'une case, les durées et la conduite sont celles de ``minecraftia.cave``.
"""

import heapq
import math
from dataclasses import dataclass
from functools import partial
from itertools import product

from .cave import (
    DEFAULT_CAVE_LIMITS,
    MOVES,
    SHAFT,
    Guide,
    back_time,
    body_of,
    cell_refusal,
    pocket_refusal,
    travel_time,
    under,
)
from .effects import DURATION_MAX_AGE, ICON_MAX_AGE, WATER_BREATHING
from .screen_target import aim_angles, eye_position
from .state import Uncertain
from .swim import ARRIVED, DEFAULT_SWIM_LIMITS, SwimRefused, center, column_of, flat
from .terrain import PROBE_RANGE, SOLID, STANDING_EYE, direction
from .water_map import (
    REFUSED,
    SOURCE_TOP,
    UNKNOWN,
    WATER,
    crossed_down,
    in_lava_margin,
    surface,
    water_known,
)

# Regards d'un but depuis la terre ferme avant de conclure qu'aucun chemin n'est connu (D10), **à qualifier**.
MAX_WATER_LOOKS = 4  # balayages par but
MAX_SIGHTS = 16  # cases visées au plus par balayage
STAYED, VISITED = "stayed", "visited"
ABSENT, UNSEEN, TOO_OLD, ENDING = "effect_absent", "effect_unseen", "duration_too_old", "effect_ending"
TOO_SHORT, STAY_TOO_LONG, STAY_OVERRUN = "effect_too_short", "stay_too_long", "stay_overrun"
NO_WAY, SEARCH_BOUNDED = "no_known_way", "search_bounded"
DETAILS = {
    ABSENT: "respiration aquatique non prouvée : icône non vue ou non lisible, ou durée jamais lue dans l'inventaire.",
    UNSEEN: "icône de respiration aquatique non relue depuis trop longtemps.",
    TOO_OLD: "durée de l'effet lue depuis trop longtemps, ou qui le serait avant la fin des étapes : relire "
             "l'inventaire (read_effects).",
    ENDING: "l'effet finit : il en reste 10 s ou moins.",
    TOO_SHORT: "la durée restante moins 10 s ne couvre pas le trajet, le retour et la marge.",
    STAY_TOO_LONG: "la durée maximale de l'étape sur place ne tient pas avec le retour et la marge.",
    STAY_OVERRUN: "l'étape sur place a dépassé la durée annoncée.",
    NO_WAY: "aucun chemin d'eau entièrement vu et praticable ne mène à la case.",
    SEARCH_BOUNDED: "recherche du chemin arrêtée à son nombre maximal d'états, sans conclure : un chemin existe "
                    "peut-être ; viser une case plus proche.",
}


@dataclass(frozen=True)
class TripLimits:
    """Bornes propres à ce trajet, toutes **à qualifier** en jeu ; vitesses et délais sont ceux de ``CaveLimits``."""

    margin_seconds: float = 2.0  # s d'effet gardées en plus du retour
    ready_seconds: float = 6.0  # s : mise à la surface, dérive, regard et air relu plein avant de descendre
    gap: float = 1.0  # blocs : écart du joueur à la case la plus proche que compte ``Guide.back``
    drift: float = 0.25  # blocs du centre de la case avant de s'y ramener, pendant une étape
    slice_seconds: float = 20.0  # s : durée d'un maintien, sur place ou en route, renouvelé
    max_nodes: int = 24000  # états examinés au plus par recherche : une eau ouverte en a bien plus qu'une galerie
    detour_seconds: float = 120.0  # s d'un autre chemin de retour, cherché seulement si la borne de D3 n'en donne pas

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


def time_refusal(effect, now, ahead, stays, back, limits=DEFAULT_TRIP_LIMITS):
    """Motif qui interdit de continuer, ou ``None``. ``ahead`` : trajet restant avant les étapes ``stays`` ; ``back`` :
    temps du retour. D'abord sans aucune étape, puis avec toutes, qu'elles relisent l'effet ou non :

    - trajet, étapes, retour et marge tiennent dans la durée restante moins 10 s ;
    - la durée lue reste assez récente jusqu'à la fin des étapes."""
    for some in ((), tuple(stays)):
        seconds = ahead + sum(stay.seconds for stay in some)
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


def find_way(terrain, fluids, start, to, seconds, max_nodes, cave=DEFAULT_CAVE_LIMITS, *, allowed=lambda cell: True,
             refusal=None):
    """Chemin le plus rapide de ``start`` à ``to`` par des cases d'eau vues : ``(cases, None)``. Mêmes cases et mêmes
    durées que ``cave.search``, mais dirigé vers ``to`` : une eau ouverte ne se parcourt pas en entier. ``refusal`` :
    autre jugement d'une case que ``cave.cell_refusal``, eau vue seule. Sans chemin, ``(None, motif)`` :

    - ``no_known_way`` : tout ce qui s'atteint a été examiné, sans qu'aucune borne n'arrête la recherche ;
    - ``effect_too_short`` : des chemins sont abandonnés car ils prendraient plus de ``seconds`` ;
    - ``search_bounded`` : ``max_nodes`` états examinés sans conclure.

    Pire coût : ``max_nodes`` états, six voisines chacun, chaque case jugée une seule fois."""
    judged = {start: True}
    refusal = refusal or partial(cell_refusal, terrain, fluids)

    def free(cell):
        if cell not in judged:
            judged[cell] = allowed(cell) and refusal(cell) is None
        return judged[cell]

    def step_time(move, came):
        """Durée d'une case dans la direction ``move``, virage compris, en arrivant par ``came``."""
        total = 1 / cave.climb if move[1] else 1 / cave.speed
        if move != came:
            total += (0.0 if came is None else cave.corner_seconds) + (0.0 if move[1] else cave.turn_seconds)
        return total

    def left(cell, came):
        """Durée qu'il reste **au moins** : ligne droite sur chaque axe, un virage par direction encore à prendre."""
        total, first = 0.0, came is None
        for axis in range(3):
            gap = to[axis] - cell[axis]
            if not gap:
                continue
            total += abs(gap) / (cave.climb if axis == 1 else cave.speed)
            if came is None or came[axis] * gap <= 0:
                total += (0.0 if first else cave.corner_seconds) + (0.0 if axis == 1 else cave.turn_seconds)
                first = False
        return total

    origin = start, None
    best, parent, done, late, pushed = {origin: 0.0}, {origin: None}, set(), False, 0
    queue = [(left(*origin), 0, origin)]
    while queue:
        state = heapq.heappop(queue)[2]
        if state in done:
            continue
        cell, came = state
        if cell == to:
            path = []
            while state is not None:
                path.append(state[0])
                state = parent[state]
            return tuple(reversed(path)), None
        if len(done) >= max_nodes:
            return None, SEARCH_BOUNDED
        done.add(state)
        for move in reversed(MOVES):  # à durée égale, descendre d'abord
            other = cell[0] + move[0], cell[1] + move[1], cell[2] + move[2]
            node, total = (other, move), best[state] + step_time(move, came)
            if total >= best.get(node, math.inf) or not free(other):
                continue
            expected = total + left(other, move)
            if expected > seconds:
                late = True
                continue
            best[node], parent[node] = total, state
            pushed += 1
            heapq.heappush(queue, (round(expected, 9), pushed, node))  # arrondi : l'ordre des ex æquo est le leur
    return None, TOO_SHORT if late else NO_WAY


def way_seconds(effect, now, start, cave=DEFAULT_CAVE_LIMITS, swim=DEFAULT_SWIM_LIMITS, limits=DEFAULT_TRIP_LIMITS):
    """``(durée, motif)`` : plus long trajet d'aller que ``time_refusal`` pourrait encore admettre, sans étape, et le
    motif de la borne qui le fixe. Le retour prend au moins le temps de l'aller. Aucun trajet admis n'est écarté."""
    ready = limits.ready_seconds + cave.dip / cave.climb
    by_effect = (effect.end - now - ready - far_back((start,), cave, swim, limits) - limits.margin_seconds) / 2
    by_age = effect.fresh_until - now - ready
    return (by_effect, TOO_SHORT) if by_effect <= by_age else (by_age, TOO_OLD)


def plan_trip(terrain, fluids, home, to, effect, now, stays, limits=DEFAULT_TRIP_LIMITS, cave=DEFAULT_CAVE_LIMITS,
              swim=DEFAULT_SWIM_LIMITS, *, allowed=lambda cell: True):
    """``TripPlan``, ou ``SwimRefused`` avant toute entrée. Le chemin emprunte aussi l'eau déduite (D10) ; la surface de
    départ, elle, est vue."""
    home, to, stays, start = tuple(home), tuple(to), tuple(stays), under(home)
    immersed = partial(cell_refusal, terrain, fluids, deduced=True)
    code = pocket_refusal(terrain, fluids, home, deduced=True)
    if code is not None:
        raise SwimRefused("no_air_here", f"l'air de départ n'est pas une surface vue et praticable ({code}).")
    if to == start:
        raise SwimRefused("already_there", "le joueur est déjà à cette case.")
    if not allowed(to):
        raise SwimRefused("out_of_zone", "la case visée sort de la zone autorisée.")
    code = immersed(to)
    if code is not None:
        raise SwimRefused(code, "la case visée et celle du dessus ne sont pas une eau connue, libre et sans danger.")
    seconds, bound = way_seconds(effect, now, start, cave, swim, limits)
    cells, code = find_way(terrain, fluids, start, to, seconds, limits.max_nodes, cave, allowed=allowed,
                           refusal=immersed)
    if cells is None:
        code = bound if code == TOO_SHORT else code
        raise SwimRefused(code, DETAILS[code])
    out = cave.dip / cave.climb + travel_time(cells, cave, worst=True)
    plan = TripPlan(home, to, cells, out, far_back(cells, cave, swim, limits), stays)
    code = time_refusal(effect, now, limits.ready_seconds + out, stays, plan.back, limits)
    if code is not None:
        raise SwimRefused(code, DETAILS[code])
    return plan


# -- regards vers l'eau du trajet, depuis la terre ferme (D10) --------------------------------------------------

def hoped_refusal(terrain, fluids, cell, tried=()):
    """``cell_refusal`` d'une case qu'un regard pourrait encore montrer : ``None`` aussi si le fluide de ce qui manque
    est inconnu et n'a pas déjà été visé en vain (``tried``). Sert à **choisir les regards**, jamais à nager."""
    code = cell_refusal(terrain, fluids, cell, deduced=True)
    if code != "unseen_on_path":
        return code
    if any(fluids.state(part) != UNKNOWN or part in tried or part in fluids.rejected
           for part in unknown_water(fluids, (cell,))):
        return code
    return "hazard_on_path" if in_lava_margin(terrain, fluids, body_of((cell,))) else None


def unknown_water(fluids, cells):
    """Parmi les cases que le joueur occuperait le long de ``cells``, celles qui ne sont ni eau vue ni eau déduite."""
    return tuple(part for part in body_of(cells) if not water_known(fluids, part, deduced=True))


def way_doubts(terrain, fluids, home, to, tried, seconds, max_nodes, *, allowed=lambda cell: True):
    """Cases d'eau à regarder pour connaître un chemin de la surface ``home`` à ``to``, dans l'ordre du trajet.
    ``None`` : même en les supposant toutes d'eau, aucun chemin ne passe."""
    start, refusal = under(home), partial(hoped_refusal, terrain, fluids, tried=tried)
    if surface(terrain, fluids, home)[0] == REFUSED or start == to or not allowed(to) or refusal(start) or refusal(to):
        return None
    cells, _ = find_way(terrain, fluids, start, to, seconds, max_nodes, allowed=allowed, refusal=refusal)
    return None if cells is None else unknown_water(fluids, cells)


def sights(position, cells):
    """Parmi ``cells``, celles qu'un joueur debout à ``position`` peut viser : à portée de F3, ``MAX_SIGHTS`` au
    plus."""
    eye = position[0], position[1] + STANDING_EYE, position[2]
    near = [cell for cell in dict.fromkeys(cells) if math.dist(eye, [value + 0.5 for value in cell]) <= PROBE_RANGE]
    return tuple(near[:MAX_SIGHTS])


def landing_doubt(terrain, fluids, bank, water):
    """L'élan de l'entrée peut porter le joueur une colonne plus loin que ``water``, tout droit depuis la berge
    ``bank``. Ce qu'il faut encore voir pour en connaître la surface, ou ``None`` : surface connue, mur, ou pas
    d'eau."""
    cell = 2 * water[0] - bank[0], water[1], 2 * water[2] - bank[2]
    known = terrain.get(cell)
    if known is not None and known.state == SOLID or fluids.state(cell) not in (UNKNOWN, WATER):
        return None
    return surface(terrain, fluids, cell)[1]


SIGHT_MARGIN = 0.3  # blocs du bord de la colonne : visée assez sûre pour ne pas en chercher d'autre


def surface_sight(position, doubt, level):
    """Case à viser de ``position`` pour que le regard sorte par le bas de la case d'air au-dessus de l'eau de la
    colonne de ``doubt``, à la hauteur ``level``, puis touche cette eau : une seule lecture prouve alors la surface.
    Viser son centre passe souvent trop près d'un bord. La case d'eau elle-même si aucun regard ne convient."""
    x, y, z = water = doubt[0], level, doubt[2]
    eye = eye_position(position)
    around, best = product(range(x - 8, x + 9), range(y - 8, y + 1), range(z - 8, z + 9)), (0.0, water)
    for cell in sorted(around, key=lambda cell: (math.dist(cell, water), cell)):
        yaw, pitch = aim_angles(position, cell, 0.0)
        ray = direction(yaw, pitch)
        if ray[1] >= 0:
            continue
        # Où le regard entre dans la case d'eau, puis touche sa surface : la marge aux bords absorbe l'écart de visée
        # (vu en jeu : la première case venue, au ras d'un bord, ratait la colonne une fois sur trois à 6 cases).
        lengths = [(eye[1] - y - height) / -ray[1] for height in (1.0, SOURCE_TOP)]
        margin = min(0.5 - abs(eye[axis] + ray[axis] * far - at - 0.5)
                     for far in lengths for axis, at in ((0, x), (2, z)))
        if margin > best[0] and (x, y + 1, z) in crossed_down(eye, yaw, pitch, water):
            best = margin, cell
            if margin >= SIGHT_MARGIN:
                break
    return best[1]


def must_recentre(terrain, fluids, water, to, position):
    """Après l'entrée en ``water``, le joueur flotte-t-il dans une autre colonne d'où le trajet vers ``to`` ne peut pas
    partir : surface ou dessous non connus, ou case ``to`` juste sous lui ? Il doit alors revenir en ``water``."""
    x, z = column_of(position)
    here = x, water[1], z
    return here != tuple(water) and (under(here) == tuple(to)
                                     or pocket_refusal(terrain, fluids, here, deduced=True) is not None)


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


__all__ = ["MAX_SIGHTS", "MAX_WATER_LOOKS", "hoped_refusal", "landing_doubt", "must_recentre", "sights",
           "surface_sight", "unknown_water", "way_doubts",
           "ABSENT", "DEFAULT_TRIP_LIMITS", "DETAILS", "ENDING", "NO_WAY", "SEARCH_BOUNDED", "STAYED", "STAY_OVERRUN",
           "STAY_TOO_LONG", "TOO_OLD", "TOO_SHORT", "UNSEEN", "VISITED", "Effect", "Hover", "PlaceGuide", "Stay",
           "TripLimits", "TripPlan", "far_back", "find_way", "judge_effect", "plan_trip", "strayed", "time_refusal",
           "way_seconds"]
