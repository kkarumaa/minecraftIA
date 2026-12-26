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
from .boat import dock
from .bubbles import known_pulls
from .lava import lava_reach, margin_refusal
from .rapids import DEFAULT_RAPIDS_LIMITS, plan_fall
from .route import NEIGHBOURS, ROUTE_MAX_NODES, ROUTE_RADIUS, Ground, next_move, standing_origin
from .sail import dock_point, dock_shore, lane_refusal
from .screen_target import aim_angles
from .screen_walk import bearing_columns, swept_columns
from .state import Uncertain
from .swim import (
    DEFAULT_SWIM_LIMITS,
    Shore,
    SwimRefused,
    center,
    entry_open,
    flat,
    known_banks,
    line_refusal,
    nearest_water,
    surface_level,
    swimmable,
    water_path,
)
from .terrain import EMPTY, SOLID, STANDING_EYE
from .water_map import (
    DRY,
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
    flows,
    is_ground,
    judge_bank,
    near_lava,
    surface,
)

WALK, SWIM, BOAT = "walk", "swim", "boat"
MODES = (WALK, SWIM)  # le bateau s'y ajoute seulement si la session en a un (``BoatPlan``)
BOAT_REACH = 3.2  # blocs, à plat, entre le centre de la case du joueur et celui de la case de pose (à qualifier)
SAIL_LEG = 16.0  # blocs d'un tronçon de navigation (``sail.SailLimits.max_distance``)
# s par lecture qui nomme le bloc visé avant un clic du bateau (C9) : 0,053 s mesurée, 0,058 s au pire (1.20.6).
NAMED_BLOCK_SECONDS = 0.06
# s par case visée (``scan_area`` de cases voisines, ``look_afloat``) : 0,18 s mesurée, 15 cases en 2,7 s (1.20.6).
AIM_SECONDS = 0.2
# Une colonne jamais vue, à la hauteur d'une eau vue à ``LAKE_REACH`` colonnes au plus, est sans doute encore de l'eau.
# Sans ce surcoût, le trajet longeait la rive case par case, un regard et un pas à la fois, au lieu de nager (mesuré).
LAKE_REACH, LAKE_DOUBT = 3, 1.0  # colonnes ; s par bloc
BANK_DOUBT = 1.0  # s par case : eau jamais vue près d'une berge vue, plus chère que la marche en sol inconnu
NO_ROUTE = "no_route: aucun itinéraire connu, à pied ni à la nage."


@dataclass(frozen=True)
class Pace:
    """Durées servant au choix, en secondes. Mesurées en jeu : la marche (``screen_walk``) et la nage en eau calme
    (1.20.6, solo) ; les autres sont supposées, **à qualifier**."""

    walk: float = 1 / 4.31  # par bloc, sol connu
    crouch: float = 1 / 1.30  # par bloc, sol inconnu
    step: float = 1.5  # montée ou descente d'un bloc
    drop: float = 0.3  # par bloc de chute en plus
    enter: float = 1.3  # entrée, remontée comprise (1,1 à 1,3 s mesurées depuis une berge au ras de l'eau)
    leave: float = 3.5  # sortie, joueur posé (2,1 à 4,0 s mesurées)
    swim: float = 1 / 2.34  # par bloc, mesurée
    leg: float = 1.5  # par tronçon de nage : départ, dérive mesurée, arrêt
    doubt: float = 10.0  # en plus pour une berge à essayer : une sortie manquée coûte des essais et un retour
    unseen: float = 1.0  # en plus pour une berge jamais vue : toute case inconnue pourrait en être une
    launch: float = 1.6  # tenir le bateau (0,3 s) et le poser (1,23 à 1,31 s), mesurées ; bateau déjà en barre
    board: float = 1.8  # 1,75 à 1,79 s mesurées, bloc visé nommé et relu (C9)
    sail: float = 0.235  # par bloc ; 0,17 s mesurée, mais jamais sous ``walk``, qui borne l'estimation
    sail_leg: float = 1.5  # par tronçon de navigation : cap trouvé, arrêt (15 blocs en 4,7 s, 4 en 2,8 s mesurés)
    unboard: float = 2.0  # accostage et descente (1,2 à 3,1 s mesurées)
    recover: float = 5.5  # casser le bateau et le reprendre, place du passager examinée (C5) : 4,9 à 5,5 s mesurées
    chest: float = 8.0 + NAMED_BLOCK_SECONDS  # ouvrir, lire et refermer le coffre avant la reprise (C6, C9)
    bench: float = 1.5  # viser, ouvrir, lire et refermer l'établi (C6) : 0,3 + 0,4 + 0,3 + 0,2 s mesurées
    craft: float = 1.5  # par recette fabriquée (C6) ; 0,85 s mesurée pour un bateau, lots de 1 à 2,4 s


@dataclass(frozen=True)
class BoatPlan:
    """Bateau dont dispose le trajet. ``berth`` : case d'eau où flotte celui de la session, ``None`` s'il est encore
    porté ; ``aboard`` : le joueur y est assis, le trajet part de là ; ``chest`` : son coffre se lit avant la
    reprise ; ``closed`` : colonnes d'où l'embarquement a été refusé pour le bloc visé (C10). S'il y en a, seule une
    autre place **connue** praticable, hors danger, convient."""

    berth: tuple | None = None
    aboard: bool = False
    chest: bool = False
    closed: frozenset = frozenset()


class OutOfTime(Uncertain):
    """Le temps restant ne couvre plus que le retour à la berge connue et sa marge."""


DEFAULT_PACE = Pace()
SIGHT = 15.0  # blocs entre l'œil et une case visée ; eau lue avec la bonne case à 14 blocs (1.20.6)
# Un nageur a l'œil à 1,0-1,9 bloc de la surface et oscille : plus loin, le regard tombe à côté (vu en jeu). La suite
# se voit en nageant (``screen_swim._Scout``).
WET_SIGHT = 7.0
FLOW_HEIGHTS = (0.72, 0.42, 0.15)  # hauteurs visées dans une case déjà survolée, près d'une eau qui coule
SHUT_MAX = 2000  # cases connues parcourues autour du joueur
MAX_AIMS = 16  # cases visées au plus par balayage (``engine.MAX_AFLOAT_CELLS`` en admet autant)
RETURN_MARGIN = 15.0  # s gardées en plus du retour estimé pendant une recherche à la nage
DOUBT_COST = 0.02  # s par case douteuse : à durée égale, le trajet reste dans l'eau vue (0,3 essayé en jeu : plus lent)
# Blocs : pieds d'un nageur, saut tenu, au-dessus du bas de la case d'eau de surface. Milieu du balancement simulé
# (0,7 à 1,25) ; à mesurer en jeu.
FLOAT_HEIGHT = 1.0
NEAR_EDGE = 2  # cases d'eau vue devant le nageur au-delà desquelles il avance avant de regarder
FAR_DOUBT = 5.0  # blocs : depuis la berge, un doute plus lointain se lève mieux en avançant dans l'eau vue
SEARCH_GAIN = 3.0  # blocs gagnés au moins pour aller chercher de plus près
GRAZING_EDGE = 0.08  # bloc : même marge pour un regard rasant, où l'arrondi des angles se voit davantage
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
    visé (``strict``) ; sinon ``plan_trip`` la fait viser avant de l'emprunter.

    Marge de LAV-01 : une colonne dont les pieds ou la tête sont dans la marge d'une lave connue, case douteuse
    comprise (``lava.margin_refusal``), est un danger. ``free`` : colonnes qui en sont dispensées, celles que le corps
    occupe déjà ; on sort de la marge, on n'y entre pas."""

    def __init__(self, terrain, fluids, brave=False, closed=frozenset(), strict=False, free=frozenset()):
        self.terrain, self.fluids, self.brave, self.closed, self.strict = terrain, fluids, brave, closed, strict
        self.free, self.hot = free, lava_reach(fluids)

    def _margin(self, feet):
        body = tuple(feet), (feet[0], feet[1] + 1, feet[2])
        return ((feet[0], feet[2]) not in self.free and any(cell in self.hot for cell in body)
                and margin_refusal(self.terrain, self.fluids, body) is not None)

    def get(self, cell):
        return self.terrain.get(cell)

    def classify(self, feet):
        state = column_state(self.terrain, self.fluids, feet)
        state = "hole" if state == WATER or state in ("walkable", "unknown") and _drowned(
            self.terrain, self.fluids, feet) else "hazard" if state == LAVA else state
        if self.brave:
            return "walkable" if state == "hazard" else state
        if state in ("walkable", "unknown") and self._margin(feet):
            return "hazard"
        tried = (feet[0], feet[1] - 1, feet[2]) in self.closed
        if state in ("walkable", "unknown") and (self.strict or tried) and _wades(self.fluids, feet):
            return "hole"
        if state == "unknown" and tried and _shore_unseen(self.terrain, self.fluids, feet):
            return "hole"
        return state


def _drowned(terrain, fluids, feet):
    """Une eau **vue** couvre-t-elle ces pieds, sans bloc entre les deux ? Y descendre serait tomber dans l'eau, même si
    la case des pieds, elle, n'a été lue que par la ligne de bloc, qui traverse l'eau sans la dire."""
    x, y, z = feet
    for level in range(y + 1, y + 4):
        if fluids.state((x, level, z)) == WATER:
            return True
        if _state(terrain, (x, level, z)) == SOLID:
            return False
    return False


def _wades(fluids, feet):
    """L'eau vue d'une colonne voisine monte-t-elle peut-être jusqu'au corps d'un joueur en ``feet`` ?"""
    x, y, z = feet
    return fluids.state(feet) == UNKNOWN and any(
        fluids.state((x + dx, level, z + dz)) == WATER for dx, dz in NEIGHBOURS for level in (y, y + 1))


def _shore_unseen(terrain, fluids, feet):
    """Le sol jamais vu d'une colonne touche-t-il une eau vue à la même hauteur ? C'est sans doute encore de l'eau : la
    viser coûte un regard, la longer accroupi, retenu au bord, des dizaines de secondes."""
    x, y, z = feet[0], feet[1] - 1, feet[2]
    return (fluids.state((x, y, z)) == UNKNOWN and _state(terrain, (x, y, z)) is None
            and any(fluids.state((x + dx, y, z + dz)) == WATER for dx, dz in NEIGHBOURS))


def _state(terrain, cell):
    found = terrain.get(cell)
    return None if found is None or found.contradictions else found.state


def _blocks(terrain, cell):
    return _state(terrain, cell) == SOLID and is_ground(terrain.get(cell).block)


class _Water:
    """Cases d'eau et sorties. ``guess`` : une eau ou une berge douteuse est admise, sauf dans ``closed``."""

    def __init__(self, terrain, fluids, entries, *, guess, closed, avoid, barred, brave):
        self.terrain, self.fluids = terrain, fluids
        self.guess, self.closed, self.avoid, self.brave = guess, closed, avoid, brave
        self.known, self.landings, self.tries, self.lowest = {}, {}, {}, {}
        self.hot = lava_reach(fluids)  # hors de là, ``near_lava`` et la marge n'ont rien à refuser
        for bank in find_banks(terrain, fluids):
            if bank.feet not in barred:  # sans aucun doute, ou au seul doute de la case des pieds : à essayer
                (self.landings if bank.confirmed else self.tries).setdefault(bank.water, []).append(bank.feet)
        for shore in entries:
            if entry_open(terrain, fluids, shore):
                self.landings.setdefault(shore.water, []).append(shore.feet)

    def _near_lava(self, cell):
        return cell in self.hot and near_lava(self.fluids, cell)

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
        elif swimmable(self.terrain, self.fluids, (x, z), y, self.hot):
            return "sure"
        above = (x, y + 1, z)
        if (not self.guess or cell in self.closed or self._near_lava(cell)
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
                    if other not in seen and swimmable(self.terrain, self.fluids, (other[0], other[2]), y, self.hot):
                        seen.add(other)
                        queue.append(other)
            rises = [abs(feet[1] - water[1] - 1) for water in seen for feet in self.landings.get(water, ())]
            low = min(rises, default=math.inf)
            self.lowest.update(dict.fromkeys(seen, low))
        return self.lowest[cell]

    def exits(self, cell, entry_rise):
        """``[(case des pieds, nature)]`` depuis la case d'eau ``cell`` : ``sure``, ``try`` (seul doute : la case des
        pieds ; seulement si une berge de retour existe) ou ``guess`` (à viser). Une berge plus haute que la plus
        basse accessible n'est pas retenue : la franchir est à qualifier."""
        found = []
        sure = self.kind(cell) == "sure"
        if sure:
            low = min(self._level(cell), entry_rise)
            found += [(feet, "sure") for feet in sorted(self.landings.get(cell, ()))
                      if abs(feet[1] - cell[1] - 1) == low]
            if low < math.inf:
                found += [(feet, "try") for feet in sorted(self.tries.get(cell, ()))
                          if abs(feet[1] - cell[1] - 1) <= low and (feet, "sure") not in found]
        if self.guess:
            x, y, z = cell
            for side in SIDES:
                ground, feet = (x + side[0], y, z + side[1]), (x + side[0], y + 1, z + side[1])
                if (ground in self.closed or (feet, "sure") in found or _state(self.terrain, ground) == EMPTY
                        or self.fluids.state(ground) in (WATER, LAVA) or self.fluids.state(feet) in (WATER, LAVA)
                        or self._near_lava(feet) or self.terrain.classify(feet) not in ("walkable", "unknown")):
                    continue
                if sure and judge_bank(self.terrain, self.fluids, cell, side).status == REFUSED:
                    continue
                found.append((feet, "guess"))
        return found


class _Graph:
    """Nœuds : case des pieds ``(x, y, z)``, ``(x, y, z, montée de la berge d'entrée)`` dans l'eau, ou
    ``(x, y, z, 0, 1)`` dans le bateau."""

    def __init__(self, ground, water, pace, modes, limits, boat=None, *, falls=None, entries=(), bridge=None):
        self.ground, self.water, self.pace, self.modes, self.limits = ground, water, pace, modes, limits
        self.boat, self.rooms = boat if BOAT in modes else None, {}
        self.max_fall_seconds, self.entries = falls, entries  # ``falls`` : durée admise dans une chute, ou ``None``
        self.falls = {}  # ``(nœud, suivant)`` -> case de la chute (``follow_fall``)
        self.bridge, self.passages = bridge, {}  # ``(nœud, suivant)`` -> passage de blocs sur la lave
        self.doubts, self.shoreline = {}, {}  # ``(nœud, suivant)`` -> case à viser ; case d'eau -> près d'une berge
        self.wet = False  # trajet qui part de l'eau
        self.attempts = set()  # ``(nœud, suivant)`` : sortie à essayer, au seul doute de la case des pieds
        self.banks = set()  # cases à viser qui sont le sol d'une berge
        near = range(-LAKE_REACH, LAKE_REACH + 1)
        self.lake = frozenset() if water is None else frozenset(
            (x + dx, y + 1, z + dz) for (x, y, z), seen in water.fluids.cells.items() if seen.kind == WATER
            for dx in near for dz in near)  # cases des pieds

    def neighbours(self, node):
        if len(node) == 4:
            yield from self._swim(node)
            return
        if len(node) == 5:
            yield from self._sail(node)
            return
        if self.boat is not None:
            yield from self._launch(node)
        if self.bridge is not None:
            yield from self._bridge(node)
        pace, terrain = self.pace, self.ground.terrain
        for other, _cost in self.ground.neighbours(node) if WALK in self.modes else ():
            fall = node[1] - other[1]
            if fall:
                yield other, pace.step + pace.drop * max(0, fall - 1)
            else:
                unknown = self.ground.state(other) == "unknown"
                # Derrière une berge vue, c'est la terre qui continue : un nageur l'aborde au lieu de la contourner.
                lake = other in self.lake and not (self.wet and self._near_bank((other[0], other[1] - 1, other[2])))
                rate = pace.crouch + (LAKE_DOUBT if lake else 0.0) if unknown else pace.walk
                yield other, math.dist(node[::2], other[::2]) * rate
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
        for feet, nature in self.water.exits((x, y, z), rise):
            if not self.ground.allowed(feet) or nature != "guess" and not self.ground.passable(feet):
                continue
            ground = (feet[0], feet[1] - 1, feet[2])
            self._note(node, feet, ground if nature == "guess" else None)
            (self.attempts.add if nature == "try" else self.attempts.discard)((node, feet))
            if nature == "guess":
                self.banks.add(ground)
            yield feet, pace.leave + {"sure": 0.0, "try": pace.doubt, "guess": pace.unseen}[nature]
        for dx, dz in NEIGHBOURS:
            cell = (x + dx, y, z + dz)
            kind = self.water.kind(cell)
            if kind is None or not self.ground.inside(cell):
                continue
            corners = ((x + dx, y, z), (x, y, z + dz)) if dx and dz else ()
            if not all(map(self.water.kind, corners)):
                continue
            # Une diagonale frôle les deux cases de son angle : leur doute est aussi celui du pas. Vu en jeu : tu, il
            # laissait un trajet sans rien à regarder, et le nageur repartait à un bloc de la berge.
            doubts = [other for other in (cell, *corners) if self.water.kind(other) == "guess"]
            self._note(node, (*cell, rise), doubts[0] if doubts else None)
            # À distance égale, l'eau vue passe devant l'eau peut-être : sinon le trajet la quitterait sans fin.
            seconds = math.hypot(dx, dz) * (pace.swim + pace.leg / self.limits.max_distance)
            # Près d'une berge vue, l'eau s'arrête sans doute à la même rangée. Sans surcoût, le trajet se cherchait une
            # eau à côté de la berge d'en face, deux regards de 4 à 5 s pour rien (mesuré).
            if doubts and self._near_bank(cell):
                seconds += BANK_DOUBT
            yield (*cell, rise), seconds + DOUBT_COST * len(doubts)
        if self.max_fall_seconds is not None:
            yield from self._fall_edges(node)

    def _near_bank(self, cell):
        """Un bloc de sol est-il connu à la hauteur de cette eau, à ``LAKE_REACH`` cases au plus ?"""
        if cell not in self.shoreline:
            (x, y, z), near = cell, range(-LAKE_REACH, LAKE_REACH + 1)
            self.shoreline[cell] = any(_blocks(self.water.terrain, (x + dx, y, z + dz)) for dx in near for dz in near)
        return self.shoreline[cell]

    def _fall_edges(self, node):
        """Chutes d'eau vues contre la case ``node``, à remonter ou à descendre, seulement si ``rapids.plan_fall`` les
        admet ; sinon aucun trajet ne les emprunte."""
        x, y, z, _rise = node
        fluids, terrain, highest = self.water.fluids, self.water.terrain, DEFAULT_RAPIDS_LIMITS.max_fall
        for dx, dz in SIDES:
            nx, nz = x + dx, z + dz
            if fluids.state((nx, y, nz)) == WATER and fluids.state((nx, y + 1, nz)) == WATER:
                high = y + 1
                while high - y <= highest and fluids.state((nx, high + 1, nz)) == WATER:
                    high += 1
                yield from self._fall(node, (nx, high, nz))
        if fluids.state((x, y - 1, z)) == WATER and any(fluids.state((x + dx, y, z + dz)) == DRY for dx, dz in SIDES):
            for low in range(y - 1, y - highest - 1, -1):
                if fluids.state((x, low, z)) != WATER:
                    break
                if any(surface(terrain, fluids, (x + dx, low, z + dz))[0] == USABLE for dx, dz in SIDES):
                    yield from self._fall(node, (x, low, z))
                    break

    def _fall(self, node, to):
        x, y, z, _rise = node
        if (to[0], to[2]) in self.water.avoid:
            return
        try:
            plan = plan_fall(self.water.terrain, self.water.fluids, (x + 0.5, y + 0.2, z + 0.5), to, y,
                             self.max_fall_seconds, self.entries)
        except SwimRefused:
            return
        column, level = (plan.column, plan.high) if plan.up else (plan.side, plan.low)
        other = (column[0], level, column[1], math.inf)
        if self.ground.inside(other[:3]) and self.water.kind(other[:3]) == "sure":
            self.falls[(node, other)] = to
            yield other, plan.seconds + self.pace.leg

    def _bridge(self, node):
        """Passages de blocs sur la lave qui partent de ``node`` (``lava_bridge.Bridge``)."""
        dry = self.ground.terrain

        def safe(cell):
            return dry.classify(cell) == "walkable" and self.ground.allowed(cell)

        for passage in self.bridge.passages(dry.terrain, dry.fluids, node, safe):
            self.passages[(node, passage.end)] = passage
            yield passage.end, passage.seconds

    def _room(self, cell):
        """Place du bateau : ``cell`` et ses huit voisines sont de l'eau de surface vue, sans doute."""
        if cell not in self.rooms:
            x, y, z = cell
            self.rooms[cell] = self.ground.inside(cell) and all(
                self.water.kind((x + dx, y, z + dz)) == "sure" for dx in (-1, 0, 1) for dz in (-1, 0, 1))
        return self.rooms[cell]

    def _launch(self, node):
        """Poser le bateau porté, puis y monter ; ou monter dans celui de la session, resté à portée."""
        pace, (x, y, z) = self.pace, node
        if self.boat.closed and ((x, z) in self.boat.closed or self.ground.state(node) != "walkable"):
            return
        if self.boat.berth is not None:
            cell = self.boat.berth
            if cell[1] == y - 1 and math.dist((x, z), cell[::2]) <= BOAT_REACH:
                yield (*cell, 0, 1), pace.board
            return
        if self.water.kind((x, y - 1, z)) is not None or not any(
                self.water.kind((x + dx, y - 1, z + dz)) == "sure" for dx, dz in SIDES):
            return  # pas au bord de l'eau
        for dx in range(-3, 4):
            for dz in range(-3, 4):
                cell = (x + dx, y - 1, z + dz)
                if math.hypot(dx, dz) <= BOAT_REACH and self._room(cell):
                    yield (*cell, 0, 1), pace.launch + pace.board

    def berths(self, cell):
        """``[(case d'eau du bord, case des pieds)]`` des berges au ras de l'eau où descendre depuis ``cell``."""
        x, y, z = cell
        found = []
        for dx, dz in SIDES:
            for water in ((x, y, z), (x + dx, y, z + dz)):
                feet = (water[0] + dx, y + 1, water[2] + dz)
                sides = [(water[0] + side * dz, y, water[2] + side * dx) for side in (-1, 0, 1)]
                if feet in self.water.landings.get(water, ()) and all(self.water.kind(c) == "sure" for c in sides):
                    found.append((water, feet))
        return found

    def _sail(self, node):
        pace, cell = self.pace, node[:3]
        ashore = pace.unboard + pace.recover
        if self.boat is not None and self.boat.chest:
            ashore += pace.chest
        for _water, feet in self.berths(cell):
            if self.ground.allowed(feet) and self.ground.passable(feet):
                yield feet, ashore
        for dx, dz in NEIGHBOURS:
            other = (cell[0] + dx, cell[1], cell[2] + dz)
            if self._room(other):
                yield (*other, 0, 1), math.hypot(dx, dz) * (pace.sail + pace.sail_leg / SAIL_LEG)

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
    """Cible de ``_sight`` qui prouve aussi la case du dessus sans fluide ; à défaut, de loin, une cible qui perce la
    surface dans la colonne : le regard rasant entre alors par le côté de la case, et c'est le regard vers la case
    suivante qui prouve celle du dessus. Sans ce second choix, la vue s'arrêtait à 8 blocs, contre 15 lus en jeu."""
    return _sight(position, cell, height) or _sight(position, cell, height, grazing=True)


def _sight(position, cell, height, grazing=False):
    """Case dont le centre se vise pour que le regard perce le plan ``height`` dans la colonne de ``cell`` : viser
    ``cell`` elle-même toucherait, de loin, la surface d'une eau plus proche. ``None`` hors de portée ou impossible."""
    planes = (height - 0.05,) if grazing else (height + 0.06, height - 0.06)
    margin = GRAZING_EDGE if grazing else EDGE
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
        options = sorted((math.dist((x + dx + 0.5, z + dz + 0.5), far), (x + dx, level, z + dz))
                         for dx in (-1, 0, 1) for dz in (-1, 0, 1))
        for _, target in options:
            end = target[0] + 0.5, target[2] + 0.5
            if (math.dist(eye, (end[0], level + 0.5, end[1])) >= 19.5
                    or math.dist((eye[0], eye[2]), end) < 0.05 * depth):  # trop loin, ou à la butée du regard
                continue
            if (all(margin <= eye[axis] + (end[side] - eye[axis]) * (eye[1] - plane) / depth - cell[axis] <= 1 - margin
                    for plane in planes for side, axis in ((0, 0), (1, 2)))
                    and (grazing or (cell[0], cell[1] + 1, cell[2])
                         in crossed_down(eye, *aim_angles(position, target), cell))):
                return target
    return None


def _beside_flow(fluids, cell):
    """La case touche-t-elle une eau qui coule, lue ? Elle est alors plus basse qu'une source."""
    x, y, z = cell
    return fluids is not None and any(flows(fluids, (x + dx, y, z + dz)) for dx, dz in SIDES)


def aim_cells(terrain, position, doubts, fluids=None):
    """``(cases à viser, douteuses couvertes)`` pour les cases d'eau ou de sol ``doubts``, les plus proches d'abord."""
    targets, covered = [], []
    for cell in sorted(doubts, key=lambda cell: (math.dist(center(cell[::2]), flat(position)), cell)):
        heights = (1.0 if _blocks(terrain, cell) else 0.94,)
        if _state(terrain, cell) == EMPTY and _beside_flow(fluids, cell):
            # Un regard l'a déjà traversée sans y lire de fluide : l'eau qui coule est plus basse qu'une source, et le
            # regard passait au-dessus à chaque reprise (vu en jeu : colonnes d'un canal jamais lues). Sa hauteur,
            # de 0,1 à 0,8, n'est pas connue : trois regards la couvrent.
            heights = FLOW_HEIGHTS
        found = [target for height in heights if (target := sight(position, cell, cell[1] + height)) is not None]
        if not found:
            continue
        covered.append(cell)
        targets.extend(target for target in dict.fromkeys(found) if target not in targets)
        if len(targets) >= MAX_AIMS:
            break
    return tuple(targets[:MAX_AIMS]), tuple(covered)


# -- prochain pas -----------------------------------------------------------------------------------------------------

def _modes(path):
    out = []
    for node, other in zip(path, path[1:], strict=False):
        mode = {3: WALK, 4: SWIM, 5: BOAT}[max(len(node), len(other))]
        if not out or out[-1] != mode:
            out.append(mode)
    return tuple(out)


def _first_sail(graph, position, level, path, avoid):
    """Prochain pas à bord : descendre si la berge du trajet est contre le bateau, sinon le plus loin possible en ligne
    droite sur de l'eau vue avec sa marge, accostage compris."""
    terrain, fluids = graph.ground.terrain.terrain, graph.water.fluids
    run = [node for node in path if len(node) == 5]
    leaving = path[len(run)] if len(path) > len(run) else None
    goals = [((node[0], node[2]), None) for node in run]
    if leaving is not None:
        water = next(water for water, feet in graph.berths(run[-1][:3]) if feet == leaving)
        shores = [Shore(water, feet) for feet in sorted(graph.water.landings[water])]
        if dock(shores, position, level) is not None:
            return ("leave_boat", None), leaving
        goals.append(((water[0], water[2]), dock_shore(shores, (water[0], water[2]), level, position)))
    for column, shore in reversed(goals):
        end = center(column) if shore is None else dock_point(shore)
        if (shore is not None or math.dist(flat(position), end) > 1.0) and lane_refusal(
                terrain, fluids, position, end, level, shore=shore, avoid=avoid) is None:
            return ("sail_segment", list(column)), leaving
    raise Uncertain("no_route: aucune ligne navigable depuis le bateau.")


def _first_swim(terrain, fluids, position, level, path, avoid, limits, falls=None):
    """Prochain pas dans l'eau : sortir par la berge du trajet, nommée, ou suivre sa chute (``falls`` du graphe), une
    fois la dernière case d'eau de ce niveau atteinte ; sinon nager droit le plus loin possible le long du trajet."""
    run = []
    for node in path:
        if len(node) != 4 or node[1] != path[0][1]:
            break
        run.append((node[0], node[2]))
    leaving = path[len(run)] if len(path) > len(run) else None
    if leaving is not None and len(leaving) == 4:  # changement de niveau : la chute, admise par ``plan_fall``
        fall, leaving = (falls or {}).get((path[len(run) - 1], leaving)), None
        out = "follow_fall", list(fall)
        if len(run) == 1 or math.dist(flat(position), center(run[-1])) <= limits.end_tolerance:
            return out, None
    else:
        out = "leave_water", None if leaving is None else [leaving[0], leaving[2]]
    if leaving is not None and (len(run) == 1 or math.dist(flat(position), center(run[-1])) <= limits.end_tolerance):
        return out, leaving
    for column in reversed(run):
        if math.dist(flat(position), center(column)) > 0.5 and line_refusal(
                terrain, fluids, position, column, level, avoid=avoid, limits=limits) is None:
            return ("swim_segment", list(column)), leaving
    return out, leaving


def return_seconds(terrain, fluids, position, entries=(), pace=DEFAULT_PACE, limits=DEFAULT_SWIM_LIMITS):
    """Durée estimée du retour à la berge que ``leave_water`` prendrait : sans aucun doute, ou case d'entrée. ``None``
    si aucune n'est accessible par l'eau vue."""
    level = surface_level(terrain, fluids, position)
    shores = () if level is None else known_banks(terrain, fluids, position, level, entries)
    if not shores:
        return None
    path = water_path(terrain, fluids, nearest_water(terrain, fluids, position, level), shores[0].water_column, level)
    return _swim_seconds(len(path) - 1, pace, limits) + pace.leave


def _swim_seconds(blocks, pace, limits):
    return blocks * pace.swim + pace.leg * max(1, math.ceil(blocks / limits.max_distance))


def _ahead(graph, path):
    """Début de ``path`` sans aucune case douteuse."""
    known = [path[0]]
    for node, other in zip(path, path[1:], strict=False):
        if graph.doubts.get((node, other)) is not None:
            break
        known.append(other)
    return known


def _footing(fluids, position, feet):
    """Regard à ajouter à un balayage pour prouver sec le sol sous le joueur, s'il ne l'est pas encore."""
    target = None if fluids.state(feet) == DRY else sight(position, (feet[0], feet[1] - 1, feet[2]), float(feet[1]))
    return [] if target is None else [target]


def _head_cells(terrain, graph, covered):
    """Case de la tête des berges visées, si elle est inconnue : aucun regard vers le sol ne la traverse, et une berge
    ne se juge pas sans elle ni sans le passage au-dessus de l'eau, que ce regard horizontal vide aussi."""
    heads = [(x, y + 2, z) for x, y, z in covered if (x, y, z) in graph.banks]
    return [cell for cell in heads if _state(terrain, cell) is None]


def plan_trip(terrain, fluids, position, block, *, contains=None, reach=APPROACH_REACH, steps=True, arrive=None,
              entries=(), closed=(), avoid=(), barred=(), wet=False, modes=MODES, search=False, brave=False,
              guess=True, explore=None, pace=DEFAULT_PACE, limits=DEFAULT_SWIM_LIMITS, radius=ROUTE_RADIUS,
              max_nodes=ROUTE_MAX_NODES, boat=None, falls=None):
    """``Trip`` vers ``block`` (critères d'arrivée de ``route.next_move``). ``wet`` : joueur dans une eau vue.
    ``avoid`` : colonnes d'eau où l'avance a manqué ; ``barred`` : berges où la sortie a manqué. ``Uncertain``
    ``no_route`` sans trajet. Sans eau vue ni case douteuse utile, le pas est exactement celui de ``next_move``.

    ``explore`` : secondes qui restent pour chercher une berge à la nage (``None`` : jamais). Le nageur avance dans
    l'eau vue vers les cases douteuses, les regarde depuis la surface (``look_afloat``), et le trajet est recalculé.
    ``OutOfTime`` dès que ce temps ne couvre plus le pas suivant, le retour à la berge connue et ``RETURN_MARGIN``.

    ``boat`` : ``BoatPlan``, employé seulement si ``modes`` contient ``BOAT``, et seulement sur de l'eau vue : aucune
    case douteuse n'est jamais jugée pour lui. À bord, le trajet part du bateau, sans recherche.

    ``falls`` : durée admise dans une chute d'eau (``water.max_dive_seconds``) ; ``None`` : aucune n'est empruntée. Les
    colonnes connues pour aspirer sont toujours évitées, à la nage comme en bateau."""
    closed, avoid = frozenset(closed), frozenset(avoid) | known_pulls(terrain, fluids)
    dry = DryTerrain(terrain, fluids, brave, closed, strict=not guess)
    aboard = boat is not None and boat.aboard
    if aboard:
        level, column = surface_level(terrain, fluids, position), (math.floor(position[0]), math.floor(position[2]))
        if level is None:
            raise Uncertain("no_route: le bateau n'est pas sur une eau vue.")
        origin, base, guess = (column[0], level, column[1], 0, 1), (column[0], level + 1, column[1]), False
    elif wet:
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
                        stand=not (wet or aboard))
        water = _Water(terrain, fluids, entries, guess=guess, closed=blocked,
                       avoid=avoid - {column} if wet or aboard else avoid, barred=frozenset(barred), brave=brave)
        graph = _Graph(ground, water, pace, tuple(mode for mode in modes if mode != BOAT) if guess else modes, limits,
                       boat, falls=None if brave else falls, entries=entries)
        graph.wet = wet
        return graph, *graph.search(origin, max_nodes)

    graph, path, seconds, closest = solve(False, closed)
    if aboard:
        if path is None:
            raise Uncertain(NO_ROUTE)
        action, leaving = _first_sail(graph, position, level, path, avoid - {column})
        return Trip(action, seconds, _modes(path), exit=leaving)
    back = return_seconds(terrain, fluids, position, entries, pace, limits) if wet and explore is not None else None
    # Trajet qui traverse lui-même des colonnes jamais vues : regarder n'est pas un temps de plus, et la nage vers l'eau
    # vue vaut autant que lui. Sans cela, un nageur ressortait aussitôt pour contourner le lac à l'aveugle (mesuré).
    blind = path is not None and any(len(node) == 3 and graph.ground.state(node) == "unknown" for node in path[1:])
    if wet:  # chercher à la nage : seulement avec une berge de retour, et si le trajet connu ne suffit pas
        looking = back is not None and (path is None or blind or any(
            pair in graph.attempts for pair in zip(path, path[1:], strict=False)))
        place = position[0], level + FLOAT_HEIGHT, position[2]
    else:
        looking, place = seconds > pace.enter + pace.leave + pace.leg, position

    def late(cost, home):
        return explore is None or cost + home + RETURN_MARGIN > explore

    def advance(other, found, quick, ahead, lead):
        """Pas sur ce qui est vu de ``found``, avant de regarder de plus près."""
        blocks = max(0, sum(len(node) == 4 for node in ahead) - 1)
        there = blocks * pace.swim + pace.leg + (0.0 if wet else pace.enter)
        if late(there, back + blocks * pace.swim if wet else _swim_seconds(blocks, pace, limits) + pace.leave):
            raise OutOfTime("budget: le temps restant ne permet pas de chercher une berge et de revenir.")
        if not wet and len(lead) > 1:  # la rive d'abord
            return Trip(other.ground.first_move(position, lead[:len(ahead)]), quick, _modes(found))
        trip = Trip(("enter_water", None), quick, _modes(found), search=True)
        if not wet:
            return replace(trip, action=("enter_water", [ahead[1][0], ahead[1][2]]))
        action, leaving = _first_swim(terrain, fluids, position, level, ahead, avoid, limits, other.falls)
        return replace(trip, action=action, exit=leaving)

    def shore(found):
        return [] if wet else found[:next(i for i, node in enumerate(found) if len(node) == 4)]

    if guess and looking and SWIM in modes and closed and not wet and explore is not None:
        # Une case lointaine regardée en vain n'est pas fermée : elle est trop loin. Sans ceci, chaque rangée voisine
        # était balayée à son tour depuis la rive (mesuré : cinq balayages) au lieu d'avancer sur l'eau vue.
        other, found, quick, _place = solve(True, frozenset())
        doubts = () if found is None else other.aims(found)
        ahead = _ahead(other, found) if doubts else []
        if (doubts and (path is None or blind) and quick < seconds and doubts[0] in closed
                and sum(len(node) == 4 for node in ahead) > NEAR_EDGE
                and math.dist(center(doubts[0][::2]), flat(position)) > FAR_DOUBT):
            return advance(other, found, quick, ahead, shore(found))
    if guess and looking and SWIM in modes:
        shut = closed
        for _ in range(3):  # une case douteuse invisible d'ici est écartée, puis le trajet est recalculé
            other, found, quick, _place = solve(True, shut)
            doubts = () if found is None else other.aims(found)
            if not doubts:
                break
            ahead = _ahead(other, found) if (path is None or blind) and explore is not None else []
            close = [cell for cell in doubts if math.dist(center(cell[::2]), flat(place)) <= WET_SIGHT] if wet else ()
            targets, covered = aim_cells(terrain, place, close or doubts, fluids)
            targets = [*targets, *_head_cells(terrain, other, covered)][:MAX_AIMS]
            cost = len(targets) * AIM_SECONDS
            far = wet or math.dist(center(doubts[0][::2]), flat(position)) > FAR_DOUBT
            if targets and quick + (0.0 if blind else cost) < seconds and not (far and len(ahead) > NEAR_EDGE):
                if wet and late(cost, back):
                    if path is not None:
                        break  # le trajet connu reste, sans regarder
                    raise OutOfTime("budget: le temps restant ne couvre plus que le retour à la berge connue.")
                cells = targets if wet else [*_footing(fluids, position, origin), *targets]
                return Trip(("look_afloat" if wet else "scan_area", [list(cell) for cell in cells]), quick,
                            _modes(found), aims=covered)
            lead = shore(found)
            first = center(doubts[0][::2])
            if (not targets and quick < seconds and len(lead) > 1  # trop loin pour viser : s'approcher d'abord
                    and math.dist(center(lead[-1][::2]), first) <= math.dist(flat(position), first) - 1.0):
                return Trip(other.ground.first_move(position, lead), quick, _modes(found))
            if len(ahead) > 1 and quick < seconds:  # avancer sur l'eau vue, puis regarder de plus près
                return advance(other, found, quick, ahead, lead)
            if targets:
                break  # le trajet sûr est plus rapide
            shut = shut | set(doubts)
    searching = False
    if path is None and search and closest is not None:
        gain = graph.ground.estimate(base) - closest[0]
        landing = next((node for node, other in zip(closest[2], closest[2][1:], strict=False)
                        if len(node) == 4 and len(other) == 3), None)
        # Dans l'eau, il faut sortir : une berge devant soi, même proche, vaut mieux que le retour à celle d'entrée (vu
        # en jeu : le lac traversé cinq fois de suite).
        if gain >= (1.0 if wet else SEARCH_GAIN) and (
                landing is None or exit_search(terrain, fluids, landing[:3]).allowed):
            path, seconds, searching = closest[2], closest[1], True
    if path is None:
        raise Uncertain(NO_ROUTE)
    trip = Trip(("", None), seconds, _modes(path), search=searching)
    if wet:
        action, leaving = _first_swim(terrain, fluids, position, level, path, avoid, limits, graph.falls)
        return replace(trip, action=action, exit=leaving)
    lead = path[:next((i for i, node in enumerate(path) if len(node) != 3), len(path))]
    if len(lead) == 1 and len(path) > 1:
        leaving = next((node for node in path[1:] if len(node) == 3), None)
        if len(path[1]) == 5:
            step = ("place_boat", list(path[1][:3])) if boat.berth is None else ("board_boat", None)
            return replace(trip, action=step, exit=leaving)
        return replace(trip, action=("enter_water", [path[1][0], path[1][2]]), exit=leaving)
    water_seen = any(cell.kind in (WATER, LAVA) for cell in fluids.cells.values())
    if not water_seen and not searching and trip.modes in ((), (WALK,)) and not brave:
        action = next_move(terrain, position, block, contains=contains, reach=reach, radius=radius,
                           max_nodes=max_nodes, steps=steps, arrive=arrive)
    else:
        action = graph.ground.first_move(position, lead)
    name, to = action
    columns, feet = ({(to[0], to[2])}, to[1]) if name == "step_segment" else (
        swept_columns(position, center(to)) - {(base[0], base[2])}, base[1])
    # Sans regard possible (``guess`` faux), ces colonnes sont déjà fermées par ``DryTerrain``.
    wading = [(x, feet - 1, z) for x, z in sorted(columns) if guess and not brave and (
        _wades(fluids, (x, feet, z)) or _shore_unseen(terrain, fluids, (x, feet, z)))]
    if not wading:
        return replace(trip, action=action)
    targets, covered = aim_cells(terrain, position, wading, fluids)
    if targets:
        return replace(trip, action=("scan_area", [list(cell) for cell in targets]), aims=covered)
    return plan_trip(  # invisibles d'ici : évitées
        terrain, fluids, position, block, contains=contains, reach=reach, steps=steps, arrive=arrive, entries=entries,
        closed=closed | set(wading), avoid=avoid, barred=barred, modes=modes, search=search, explore=explore, pace=pace,
        limits=limits, radius=radius, max_nodes=max_nodes, boat=boat, falls=falls)


def walker_view(terrain, fluids, position=None):
    """Carte que la marche doit suivre : ``terrain`` tel quel tant qu'aucune lave n'est connue, sinon ``DryTerrain``,
    qui applique la marge de LAV-01. ``position`` : les colonnes que le corps y occupe et celles qui le portent sont
    dispensées de la marge, pour pouvoir en sortir ; la lave elle-même y reste un danger."""
    if terrain is None or fluids is None or not any(seen.kind == LAVA for seen in fluids.cells.values()):
        return terrain
    return DryTerrain(terrain, fluids, free=frozenset() if position is None else frozenset(bearing_columns(position)))


class _Shut(DryTerrain):
    """Terrain où l'inconnu qui touche le sol connu du joueur est fermé : de ce côté-ci de la lave, il a été essayé en
    vain. Au-delà du passage, l'inconnu reste ouvert."""

    def __init__(self, terrain, fluids, origin):
        super().__init__(terrain, fluids, strict=True)
        self.shut = set()
        known, queue = {origin}, [origin]
        while queue and len(known) < SHUT_MAX:
            x, y, z = queue.pop()
            for dx, dz in NEIGHBOURS:
                cell = x + dx, y, z + dz
                state = None if cell in known else super().classify(cell)
                if state == "walkable":
                    known.add(cell)
                    queue.append(cell)
                elif state == "unknown":
                    self.shut.add(cell)

    def classify(self, feet):
        return "hole" if tuple(feet) in self.shut else super().classify(feet)


def plan_bridge(terrain, fluids, position, block, bridge, *, known=False, contains=None, reach=APPROACH_REACH,
                steps=True, arrive=None, pace=DEFAULT_PACE, limits=DEFAULT_SWIM_LIMITS, radius=ROUTE_RADIUS,
                max_nodes=ROUTE_MAX_NODES):
    """Trajet à pied qui franchit la lave par un passage de blocs (LAV-02) : à demander seulement quand ``plan_trip`` ne
    trouve aucun détour. ``("lava_passage", Passage)`` si le passage part d'ici, sinon le pas de marche qui y mène ;
    ``Uncertain`` ``no_route`` sans passage prouvé et permis. ``known`` : plus aucun détour à l'aveugle avant le
    passage (``_Shut``), donc ni marche à monter dont le dessus n'est pas vu."""
    origin, steps = standing_origin(position, steps and not known)
    dry = _Shut(terrain, fluids, origin) if known else DryTerrain(terrain, fluids, strict=True)
    ground = Ground(dry, origin, block, contains=contains, reach=reach,
                    radius=radius, steps=steps, arrive=arrive)
    graph = _Graph(ground, None, pace, (WALK,), limits, bridge=bridge)
    path, _seconds, _closest = graph.search(origin, max_nodes)
    if path is None:
        raise Uncertain("no_route: aucun passage de blocs prouvé et permis sur la lave.")
    for index, pair in enumerate(zip(path, path[1:], strict=False)):
        if pair in graph.passages:
            return ("lava_passage", graph.passages[pair]) if index == 0 else ground.first_move(
                position, path[:index + 1])
    return ground.first_move(position, path)


def walk_to(terrain, fluids, position, block, *, contains=None, steps=True, pace=DEFAULT_PACE,
            limits=DEFAULT_SWIM_LIMITS, radius=ROUTE_RADIUS, max_nodes=ROUTE_MAX_NODES):
    """``(durée, case des pieds)`` de la marche jusqu'à une place d'où ``block`` est à portée et visible, ou ``None``.
    Colonnes **connues** praticables seulement : ni eau, ni colonne inconnue, ni marge d'une lave."""
    try:
        origin, steps = standing_origin(position, steps)
    except Uncertain:
        return None
    ground = Ground(DryTerrain(terrain, fluids, strict=True), origin, block, contains=contains, radius=radius,
                    steps=steps)
    path, seconds, _closest = _Graph(ground, None, pace, (WALK,), limits).search(origin, max_nodes)
    if path is None or any(ground.state(node) != "walkable" for node in path[1:]):
        return None
    return seconds, path[-1]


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


__all__ = ["BOAT", "DEFAULT_PACE", "MODES", "RETURN_MARGIN", "SWIM", "WALK", "BoatPlan", "DryTerrain", "OutOfTime",
           "Pace", "Trip", "aim_cells", "blocked_by_hazard", "plan_bridge", "plan_trip",
           "return_seconds", "sight", "walk_to", "walker_view"]
