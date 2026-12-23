"""Trajet à pied et à la nage par durée estimée (BUT-02 à BUT-04, docs/eau-et-bateaux.md, tâche A4). Pur : aucune
lecture, aucune entrée, aucun modèle ; mêmes cartes, même réponse.

``plan_trip`` cherche le trajet le plus rapide sur un graphe commun : cases des pieds de ``route.Ground`` et cases d'eau
de surface **vues**. Il rend le seul prochain pas (``Trip.action``) : l'appelant relit et replanifie après chacun.

- L'eau vue n'est jamais marchée : pour la marche elle reste un trou (``DryTerrain``).
- Une traversée n'est retenue que si ``leave_water`` finirait sur la berge voulue : même préférence que
  ``swim.known_banks``, berge sans aucun doute ou case d'entrée.
- Une case douteuse (eau peut-être, berge non prouvée) n'est jamais empruntée : si elle raccourcit assez le trajet, le
  prochain pas est de la **viser** (``scan_area`` avec ``water``). ``closed`` : cases déjà visées sans réponse.
- Sans trajet complet, ``search`` mène à la place connue la plus proche du but, pour regarder de là. Par l'eau,
  seulement si ``water_map.exit_search`` trouve une berge de retour.

Un autre moyen (bateau, A6) s'ajoute par ses arêtes dans ``_Graph.neighbours`` et sa vitesse dans ``Pace``.
"""

import heapq
import math
from collections import deque
from dataclasses import dataclass, replace

from .approach import APPROACH_REACH
from .explore import LOOK_SECONDS
from .route import NEIGHBOURS, ROUTE_MAX_NODES, ROUTE_RADIUS, Ground, next_move, standing_origin
from .screen_target import aim_angles
from .screen_walk import swept_columns
from .state import Uncertain
from .swim import (
    DEFAULT_SWIM_LIMITS,
    Shore,
    center,
    entry_open,
    flat,
    known_banks,
    line_refusal,
    nearest_water,
    surface_level,
    swimmable,
)
from .terrain import EMPTY, SOLID, STANDING_EYE
from .water_map import (
    LAVA,
    REFUSED,
    SIDES,
    UNKNOWN,
    USABLE,
    WATER,
    column_state,
    crossed_down,
    exit_search,
    find_banks,
    is_ground,
    judge_bank,
    near_lava,
    surface,
)

WALK, SWIM = "walk", "swim"
MODES = (WALK, SWIM)
NO_ROUTE = "no_route: aucun itinéraire connu, à pied ni à la nage."


@dataclass(frozen=True)
class Pace:
    """Durées servant au choix, en secondes. Toutes **à qualifier** en jeu, sauf la marche (``screen_walk``, mesurée)
    ; les autres sont supposées d'après les bornes de la nage."""

    walk: float = 1 / 4.31  # par bloc, sol connu
    crouch: float = 1 / 1.30  # par bloc, sol inconnu
    step: float = 1.5  # montée ou descente d'un bloc
    drop: float = 0.3  # par bloc de chute en plus
    enter: float = 6.0  # entrée, remontée comprise
    leave: float = 6.0  # sortie, joueur posé
    swim: float = 1 / 1.9  # par bloc
    leg: float = 3.0  # par tronçon de nage : tête sortie, dérive mesurée, arrêt


DEFAULT_PACE = Pace()
SIGHT = 15.0  # blocs entre l'œil et une case visée (à qualifier : arrondi des angles de F3)
MAX_AIMS = 16  # cases visées au plus par balayage
SEARCH_GAIN = 3.0  # blocs gagnés au moins pour aller chercher de plus près
EDGE = 0.06  # bloc : marge aux bords d'une colonne visée (``water_map.RAY_EDGE`` et un peu plus)


@dataclass(frozen=True)
class Trip:
    """``action`` : ``(capacité, argument)`` du prochain pas (``[x, z]``, ``[x, y, z]``, cases à viser, ou ``None`` pour
    ``leave_water``). ``modes`` : moyens du trajet entier, dans l'ordre ; ``seconds`` : durée estimée ; ``exit`` : case
    des pieds de la prochaine berge ; ``aims`` : cases douteuses visées ; ``search`` : trajet de recherche."""

    action: tuple
    seconds: float
    modes: tuple
    exit: tuple | None = None
    aims: tuple = ()
    search: bool = False


class DryTerrain:
    """Carte du terrain vue par un marcheur : une eau vue est un trou, une lave vue un danger. ``brave`` ignore les
    dangers : sert seulement à dire si c'est un danger qui ferme le trajet. Une colonne où l'eau monte peut-être
    jusqu'au corps (``_wades``) est fermée si elle a déjà été visée en vain (``closed``) ou si plus rien ne peut être
    visé (``strict``) ; sinon ``plan_trip`` la fait viser avant de l'emprunter."""

    def __init__(self, terrain, fluids, brave=False, closed=frozenset(), strict=False):
        self.terrain, self.fluids, self.brave, self.closed, self.strict = terrain, fluids, brave, closed, strict

    def get(self, cell):
        return self.terrain.get(cell)

    def classify(self, feet):
        state = column_state(self.terrain, self.fluids, feet)
        state = "hole" if state == WATER else "hazard" if state == LAVA else state
        if self.brave:
            return "walkable" if state == "hazard" else state
        if state in ("walkable", "unknown") and (self.strict or (feet[0], feet[1] - 1, feet[2]) in self.closed) \
                and _wades(self.fluids, feet):
            return "hole"
        return state


def _wades(fluids, feet):
    """L'eau vue d'une colonne voisine monte-t-elle peut-être jusqu'au corps d'un joueur en ``feet`` ?"""
    x, y, z = feet
    return fluids.state(feet) == UNKNOWN and any(
        fluids.state((x + dx, level, z + dz)) == WATER for dx, dz in NEIGHBOURS for level in (y, y + 1))


def _state(terrain, cell):
    found = terrain.get(cell)
    return None if found is None or found.contradictions else found.state


def _blocks(terrain, cell):
    return _state(terrain, cell) == SOLID and is_ground(terrain.get(cell).block)


class _Water:
    """Cases d'eau et sorties. ``guess`` : une eau ou une berge douteuse est admise, sauf dans ``closed``."""

    def __init__(self, terrain, fluids, entries, *, guess, closed, avoid, brave):
        self.terrain, self.fluids = terrain, fluids
        self.guess, self.closed, self.avoid, self.brave = guess, closed, avoid, brave
        self.known, self.landings, self.lowest = {}, {}, {}
        for bank in find_banks(terrain, fluids):
            if bank.confirmed:
                self.landings.setdefault(bank.water, []).append(bank.feet)
        for shore in entries:
            if entry_open(terrain, fluids, shore):
                self.landings.setdefault(shore.water, []).append(shore.feet)

    def kind(self, cell):
        """``sure`` (nageable), ``guess`` (à viser) ou ``None``."""
        if cell not in self.known:
            self.known[cell] = self._kind(cell)
        return self.known[cell]

    def _kind(self, cell):
        x, y, z = cell
        if (x, z) in self.avoid:
            return None
        if self.brave:
            if surface(self.terrain, self.fluids, cell)[0] == USABLE:
                return "sure"
        elif swimmable(self.terrain, self.fluids, (x, z), y):
            return "sure"
        above = (x, y + 1, z)
        if (not self.guess or cell in self.closed or near_lava(self.fluids, cell)
                or self.fluids.state(cell) not in (UNKNOWN, WATER) or self.fluids.state(above) in (WATER, LAVA)
                or _blocks(self.terrain, cell) or _state(self.terrain, above) == SOLID):
            return None
        return "guess"

    def _level(self, cell):
        """Plus petite montée (``|rise|``) des berges utilisables de toute l'eau vue reliée à ``cell``."""
        if cell not in self.lowest:
            seen, queue = {cell}, deque([cell])
            while queue:
                x, y, z = queue.popleft()
                for dx, dz in SIDES:
                    other = (x + dx, y, z + dz)
                    if other not in seen and swimmable(self.terrain, self.fluids, (other[0], other[2]), y):
                        seen.add(other)
                        queue.append(other)
            rises = [abs(feet[1] - water[1] - 1) for water in seen for feet in self.landings.get(water, ())]
            low = min(rises, default=math.inf)
            self.lowest.update(dict.fromkeys(seen, low))
        return self.lowest[cell]

    def landing(self, cell, entry_rise):
        """Case des pieds où ``leave_water`` finirait depuis ``cell``, si elle touche cette case ; sinon ``None``."""
        low = min(self._level(cell), entry_rise)
        here = [feet for feet in self.landings.get(cell, ()) if abs(feet[1] - cell[1] - 1) == low]
        return min(here, default=None)

    def exits(self, cell, entry_rise):
        """``[(case des pieds, sûre)]`` depuis la case d'eau ``cell``."""
        found = []
        sure = self.kind(cell) == "sure"
        if sure:
            feet = self.landing(cell, entry_rise)
            if feet is not None:
                found.append((feet, True))
        if self.guess:
            x, y, z = cell
            for side in SIDES:
                ground, feet = (x + side[0], y, z + side[1]), (x + side[0], y + 1, z + side[1])
                if (ground in self.closed or (feet, True) in found or _state(self.terrain, ground) == EMPTY
                        or self.fluids.state(ground) in (WATER, LAVA) or self.fluids.state(feet) in (WATER, LAVA)
                        or near_lava(self.fluids, feet) or self.terrain.classify(feet) not in ("walkable", "unknown")):
                    continue
                if sure and judge_bank(self.terrain, self.fluids, cell, side).status == REFUSED:
                    continue
                found.append((feet, False))
        return found


class _Graph:
    """Nœuds : case des pieds ``(x, y, z)``, ou ``(x, y, z, montée de la berge d'entrée)`` dans l'eau."""

    def __init__(self, ground, water, pace, modes, limits):
        self.ground, self.water, self.pace, self.modes, self.limits = ground, water, pace, modes, limits
        self.doubts = {}  # ``(nœud, suivant)`` -> case à viser

    def neighbours(self, node):
        if len(node) == 4:
            yield from self._swim(node)
            return
        pace, terrain = self.pace, self.ground.terrain
        for other, _cost in self.ground.neighbours(node):
            fall = node[1] - other[1]
            if fall:
                yield other, pace.step + pace.drop * max(0, fall - 1)
            else:
                unknown = self.ground.state(other) == "unknown"
                yield other, math.dist(node[::2], other[::2]) * (pace.crouch if unknown else pace.walk)
        if SWIM not in self.modes:
            return
        x, y, z = node
        for dx, dz in SIDES:
            for level in (y - 1, y - 2):
                cell, over = (x + dx, level, z + dz), (x + dx, level + 1, z + dz)
                kind = self.water.kind(cell)
                if any(_state(terrain, (cell[0], w, cell[2])) == SOLID for w in range(level + 1, y + 2)):
                    break
                seen = self.water.fluids.state(cell) == WATER or _state(terrain, cell) == EMPTY
                if kind is not None and seen and self.ground.inside(cell) and (
                        kind == "guess" or entry_open(terrain.terrain, self.water.fluids, Shore(cell, node))):
                    wet = (*cell, y - level - 1)
                    self._note(node, wet, cell if kind == "guess" else None)
                    yield wet, pace.enter + pace.leg
                    break
                if level == y - 1 and _state(terrain, cell) != EMPTY or self.water.fluids.state(over) == WATER:
                    break

    def _swim(self, node):
        pace, (x, y, z, rise) = self.pace, node
        for feet, sure in self.water.exits((x, y, z), rise):
            if self.ground.allowed(feet) and (not sure or self.ground.passable(feet)
                                              or self.ground.state(feet) == "unknown"):
                self._note(node, feet, None if sure else (feet[0], feet[1] - 1, feet[2]))
                yield feet, pace.leave
        for dx, dz in NEIGHBOURS:
            cell = (x + dx, y, z + dz)
            kind = self.water.kind(cell)
            if kind is None or not self.ground.inside(cell):
                continue
            if dx and dz and not (self.water.kind((x + dx, y, z)) and self.water.kind((x, y, z + dz))):
                continue
            self._note(node, (*cell, rise), cell if kind == "guess" else None)
            yield (*cell, rise), math.hypot(dx, dz) * (pace.swim + pace.leg / self.limits.max_distance)

    def _note(self, node, other, doubt):
        self.doubts[(node, other)] = doubt

    def aims(self, path):
        return tuple(dict.fromkeys(cell for pair in zip(path, path[1:], strict=False)
                                   if (cell := self.doubts.get(pair)) is not None))

    def search(self, origin, max_nodes):
        """``(chemin, durée, meilleure place)`` : chemin complet ou ``None``, et case à terre atteinte la plus proche
        du but ``(estimation en blocs, durée, chemin)``."""
        ground, fastest = self.ground, min(self.pace.walk, self.pace.swim)
        best, parent, closest, seen = {origin: 0.0}, {}, None, 0
        queue = [(ground.estimate(origin) * fastest, 0.0, origin)]

        def path_to(node):
            path = [node]
            while path[-1] in parent:
                path.append(parent[path[-1]])
            return path[::-1]

        while queue and seen <= max_nodes:
            _, spent, node = heapq.heappop(queue)
            if spent > best[node]:
                continue
            dry = len(node) == 3
            if dry and ground.goal(node):
                return path_to(node), spent, None
            if dry and node != origin and (closest is None or ground.estimate(node) < closest[0] - 1e-9):
                closest = ground.estimate(node), spent, node
            seen += 1
            for other, seconds in self.neighbours(node):
                total = spent + seconds
                if total < best.get(other, math.inf) - 1e-12:
                    best[other], parent[other] = total, node
                    heapq.heappush(queue, (total + ground.estimate(other) * fastest, total, other))
        return None, math.inf, None if closest is None else (closest[0], closest[1], path_to(closest[2]))


# -- viser une case ---------------------------------------------------------------------------------------------------

def sight(position, cell, height):
    """Case dont le centre se vise pour que le regard perce le plan ``height`` dans la colonne de ``cell`` : viser
    ``cell`` elle-même toucherait, de loin, la surface d'une eau plus proche. ``None`` hors de portée ou impossible."""
    eye = (position[0], position[1] + STANDING_EYE, position[2])
    point = (cell[0] + 0.5, height, cell[2] + 0.5)
    if eye[1] - height < 0.5 or math.dist(eye, point) > SIGHT:
        return None
    for level in range(math.floor(height), math.floor(height) - 6, -1):
        depth = eye[1] - (level + 0.5)
        if depth <= eye[1] - height:
            continue
        scale = depth / (eye[1] - height)
        far = eye[0] + (point[0] - eye[0]) * scale, eye[2] + (point[2] - eye[2]) * scale
        x, z = math.floor(far[0]), math.floor(far[1])
        options = sorted(((math.dist((x + dx + 0.5, z + dz + 0.5), far), (x + dx, level, z + dz))
                          for dx in (-1, 0, 1) for dz in (-1, 0, 1)))
        for _, target in options:
            end = target[0] + 0.5, target[2] + 0.5
            if math.dist(eye, (end[0], level + 0.5, end[1])) >= 19.5:
                continue
            if (all(EDGE <= eye[axis] + (end[side] - eye[axis]) * (eye[1] - plane) / depth - cell[axis] <= 1 - EDGE
                    for plane in (height + 0.06, height - 0.06) for side, axis in ((0, 0), (1, 2)))
                    and (cell[0], cell[1] + 1, cell[2]) in crossed_down(eye, *aim_angles(position, target), cell)):
                return target  # le même regard prouve aussi la case du dessus sans fluide
    return None


def aim_cells(terrain, position, doubts):
    """``(cases à viser, douteuses couvertes)`` pour les cases d'eau ou de sol ``doubts``, les plus proches d'abord."""
    targets, covered = [], []
    for cell in sorted(doubts, key=lambda cell: (math.dist(center(cell[::2]), flat(position)), cell)):
        target = sight(position, cell, cell[1] + (1.0 if _blocks(terrain, cell) else 0.94))
        if target is None:
            continue
        covered.append(cell)
        if target not in targets:
            targets.append(target)
        if len(targets) >= MAX_AIMS:
            break
    return tuple(targets), tuple(covered)


# -- prochain pas -----------------------------------------------------------------------------------------------------

def _modes(path):
    out = []
    for node, other in zip(path, path[1:], strict=False):
        mode = SWIM if len(node) == 4 or len(other) == 4 else WALK
        if not out or out[-1] != mode:
            out.append(mode)
    return tuple(out)


def _first_swim(terrain, fluids, position, level, path, entries, avoid, limits):
    """Prochain pas dans l'eau : sortir si ``leave_water`` finit sur la berge du trajet, sinon nager droit le plus loin
    possible le long du trajet."""
    run = []
    for node in path:
        if len(node) != 4:
            break
        run.append((node[0], node[2]))
    leaving = path[len(run)] if len(path) > len(run) else None
    if leaving is not None:
        shores = known_banks(terrain, fluids, position, level, entries)
        if shores and shores[0].feet == leaving and (
                len(run) == 1 or math.dist(flat(position), center(run[-1])) <= limits.end_tolerance):
            return ("leave_water", None), leaving
    for column in reversed(run):
        if math.dist(flat(position), center(column)) > 0.5 and line_refusal(
                terrain, fluids, position, column, level, avoid=avoid, limits=limits) is None:
            return ("swim_segment", list(column)), leaving
    return ("leave_water", None), leaving


def plan_trip(terrain, fluids, position, block, *, contains=None, reach=APPROACH_REACH, steps=True, arrive=None,
              entries=(), closed=(), avoid=(), wet=False, modes=MODES, search=False, brave=False, guess=True,
              pace=DEFAULT_PACE, limits=DEFAULT_SWIM_LIMITS, radius=ROUTE_RADIUS, max_nodes=ROUTE_MAX_NODES):
    """``Trip`` vers ``block`` (critères d'arrivée de ``route.next_move``). ``wet`` : joueur dans une eau vue, qui ne
    peut plus rien viser (un balayage exige l'immobilité). ``avoid`` : colonnes d'eau où l'avance a manqué.
    ``Uncertain`` ``no_route`` sans trajet. Sans eau vue ni case douteuse utile, le pas est exactement celui de
    ``next_move``."""
    closed, avoid = frozenset(closed), frozenset(avoid)
    dry = DryTerrain(terrain, fluids, brave, closed, strict=not guess)
    if wet:
        level = surface_level(terrain, fluids, position)
        column = None if level is None else nearest_water(terrain, fluids, position, level)
        if column is None:
            raise Uncertain("no_route: le joueur n'est pas dans une eau vue nageable.")
        rises = [abs(s.feet[1] - s.water[1] - 1) for s in entries if s.water[1] == level]
        origin, base = (column[0], level, column[1], min(rises, default=math.inf)), (column[0], level + 1, column[1])
    else:
        origin, steps = standing_origin(position, steps)
        base = origin

    def solve(guess, blocked):
        ground = Ground(dry, base, block, contains=contains, reach=reach, radius=radius, steps=steps, arrive=arrive,
                        stand=not wet)
        water = _Water(terrain, fluids, entries, guess=guess, closed=blocked, avoid=avoid - {column} if wet else avoid,
                       brave=brave)
        graph = _Graph(ground, water, pace, modes, limits)
        return graph, *graph.search(origin, max_nodes)

    graph, path, seconds, closest = solve(False, closed)
    if guess and not wet and SWIM in modes and seconds > pace.enter + pace.leave + pace.leg:
        shut = closed
        for _ in range(3):  # une case douteuse invisible d'ici est écartée, puis le trajet est recalculé
            other, found, quick, _place = solve(True, shut)
            doubts = () if found is None else other.aims(found)
            if not doubts:
                break
            targets, covered = aim_cells(terrain, position, doubts)
            if targets and quick + len(targets) * LOOK_SECONDS < seconds:
                return Trip(("scan_area", [list(cell) for cell in targets]), quick, _modes(found), aims=covered)
            lead = [node for node in found[:next(i for i, node in enumerate(found) if len(node) == 4)]]
            if not targets and quick < seconds and len(lead) > 1:  # trop loin pour viser : s'approcher d'abord
                return Trip(other.ground.first_move(position, lead), quick, _modes(found))
            if targets:
                break  # le trajet sûr est plus rapide
            shut = shut | set(doubts)
    searching = False
    if path is None and search and closest is not None:
        gain = graph.ground.estimate(base) - closest[0]
        landing = next((node for node, other in zip(closest[2], closest[2][1:], strict=False)
                        if len(node) == 4 and len(other) == 3), None)
        if gain >= SEARCH_GAIN and (landing is None or exit_search(terrain, fluids, landing[:3]).allowed):
            path, seconds, searching = closest[2], closest[1], True
    if path is None:
        raise Uncertain(NO_ROUTE)
    trip = Trip(("", None), seconds, _modes(path), search=searching)
    if wet:
        action, leaving = _first_swim(terrain, fluids, position, level, path, entries, avoid, limits)
        return replace(trip, action=action, exit=leaving)
    lead = path[:next((i for i, node in enumerate(path) if len(node) == 4), len(path))]
    if len(lead) == 1 and len(path) > 1:
        leaving = next((node for node in path[1:] if len(node) == 3), None)
        return replace(trip, action=("enter_water", [path[1][0], path[1][2]]), exit=leaving)
    water_seen = any(cell.kind in (WATER, LAVA) for cell in fluids.cells.values())
    if not water_seen and not searching and SWIM not in trip.modes and not brave:
        action = next_move(terrain, position, block, contains=contains, reach=reach, radius=radius,
                           max_nodes=max_nodes, steps=steps, arrive=arrive)
    else:
        action = graph.ground.first_move(position, lead)
    name, to = action
    columns, feet = ({(to[0], to[2])}, to[1]) if name == "step_segment" else (
        swept_columns(position, center(to)) - {(base[0], base[2])}, base[1])
    # Sans regard possible (``guess`` faux), ces colonnes sont déjà fermées par ``DryTerrain``.
    wading = [(x, feet - 1, z) for x, z in sorted(columns) if guess and not brave and _wades(fluids, (x, feet, z))]
    if not wading:
        return replace(trip, action=action)
    targets, covered = aim_cells(terrain, position, wading)
    if targets:
        return replace(trip, action=("scan_area", [list(cell) for cell in targets]), aims=covered)
    return plan_trip(  # invisibles d'ici : évitées
        terrain, fluids, position, block, contains=contains, reach=reach, steps=steps, arrive=arrive, entries=entries,
        closed=closed | set(wading), avoid=avoid, modes=modes, search=search, pace=pace, limits=limits, radius=radius,
        max_nodes=max_nodes)


def blocked_by_hazard(terrain, fluids, position, block, **options):
    """Le trajet n'est-il fermé que par une lave ou un autre danger connu ? Faux s'il existe sans rien ignorer : il a
    alors été refusé pour une autre raison (nuit, par exemple)."""
    found = []
    for brave in (False, True):
        try:
            plan_trip(terrain, fluids, position, block, brave=brave, guess=False, **options)
            found.append(True)
        except Uncertain:
            found.append(False)
    return found == [False, True]


__all__ = ["DEFAULT_PACE", "MODES", "SWIM", "WALK", "DryTerrain", "Pace", "Trip", "aim_cells", "blocked_by_hazard",
           "plan_trip", "sight"]
