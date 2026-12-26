"""Lave et feu : décisions pures (LAV-01, LAV-03 ; docs/eau-et-bateaux.md, tâche B2). Aucune capture, aucune entrée :
``runtime.screen_fire`` lit et tient les touches.

- **Marge** (``lava_refusal``, ``margin_refusal``) : une seule règle pour la marche, la nage et le bateau.
  ``water_map.near_lava`` l'applique case par case, sans carte du terrain.
- **Preuve** (``burning_contact``) : le corps du joueur, à la position lue, touche une case où de la lave ou du feu
  a été **lu**. Ni la santé qui baisse ni les flammes à l'écran ne sont interprétées. ``FireMemory`` retient ce
  contact le temps que le jeu laisse brûler.
- **Trajets** (``FireMap``) : sol sûr connu le plus proche, puis eau connue la plus proche, sur les seules cases vues.
- **Surveillance** (``FireWatch``, ``RunMonitor``) : chaque lecture, puis chaque tronçon borné.
"""

import heapq
import math
from dataclasses import dataclass
from itertools import product

from .screen_walk import angle_gap, heading, swept_columns
from .state import Uncertain
from .swim import center, column_of, flat
from .terrain import EMPTY, PLAYER_HALF_WIDTH, PLAYER_HEIGHT, SOLID, floor_level, partial_height
from .water_map import DRY, LAVA, OTHER, SIDES, USABLE, WATER, is_ground, surface

FIRE, GROUND, START = "fire", "ground", "start"
LAVA_NEAR, LAVA_DOUBT = "lava_near", "lava_doubt"

# -- Constantes supposées, toutes « À QUALIFIER » en jeu ------------------------------------------------------------
LAVA_MARGIN = 1  # cases, diagonales comprises, entre une case sûre et une lave connue
DOUBT_MARGIN = 2  # cases : à cette distance d'une lave connue, une case dont le fluide n'est pas connu est refusée
SOURCE_HEIGHT, FLOWING_HEIGHT = 8 / 9, 1 / 9  # hauteur d'une source ; hauteur la plus basse d'un fluide qui coule
FIRE_BLOCKS = frozenset({"minecraft:fire", "minecraft:soul_fire"})
BURN_SECONDS = {LAVA: 15.0, FIRE: 8.0}  # s pendant lesquelles le jeu laisse brûler après le dernier contact
# -------------------------------------------------------------------------------------------------------------------

_SOURCES = frozenset({"minecraft:lava", "minecraft:water"})
_NEAR = tuple(product(range(-LAVA_MARGIN, LAVA_MARGIN + 1), repeat=3))
_WIDE = tuple(product(range(-DOUBT_MARGIN, DOUBT_MARGIN + 1), repeat=3))


# -- marge (LAV-01) ---------------------------------------------------------------------------------------------------

def _solid(terrain, cell):
    found = terrain.get(cell)
    return found is not None and found.state == SOLID and not found.contradictions


def settled(terrain, fluids, cell):
    """Case jamais lue, mais sans fluide : vue vide au-dessus d'une case vide lue sèche. Un fluide tombe dans la case
    vide sous lui, il ne tient pas là ; de loin, F3 ne prouve jamais mieux la case de la tête."""
    x, y, z = cell
    return cell not in fluids.cells and fluids.state((x, y - 1, z)) == DRY and all(
        (found := terrain.get((x, level, z))) is not None and found.state == EMPTY and not found.contradictions
        for level in (y - 1, y))


def lava_refusal(fluids, cell, terrain=None):
    """Motif qui interdit ``cell``, ou ``None``. ``lava_near`` : lave connue à ``LAVA_MARGIN`` case au plus.
    ``lava_doubt`` : case qui peut être de la lave (fluide inconnu) à ``DOUBT_MARGIN`` cases au plus d'une lave connue,
    ou voisine d'une telle case elle-même au contact de la lave.

    Un bloc plein connu de ``terrain`` n'est pas douteux, ni une case ``settled``.
    Sans ``terrain``, la case demandée est douteuse dès que son
    fluide est inconnu, une voisine seulement si un fluide y a été vu puis contredit ou non reconnu."""
    fluids.get(cell)  # coordonnées validées
    x, y, z = cell
    cells = fluids.cells
    lavas = {(dx, dy, dz) for dx, dy, dz in _WIDE
             if (seen := cells.get((x + dx, y + dy, z + dz))) is not None and seen.kind == LAVA}
    if not lavas:
        return None
    if any(offset in lavas for offset in _NEAR):
        return LAVA_NEAR
    for dx, dy, dz in _NEAR:
        here = dx == dy == dz == 0
        other = (x + dx, y + dy, z + dz)
        seen = cells.get(other)
        if seen is None:
            doubtful = here or terrain is not None
        else:
            doubtful = seen.doubtful or seen.kind == OTHER
        if not doubtful or terrain is not None and (_solid(terrain, other) or settled(terrain, fluids, other)):
            continue
        if here or any((dx + a, dy + b, dz + c) in lavas for a, b, c in _NEAR):
            return LAVA_DOUBT
    return None


def margin_refusal(terrain, fluids, cells):
    """Premier motif de ``lava_refusal`` parmi ``cells`` : pieds et tête pour la marche, case d'eau et case au-dessus
    pour la nage et le bateau."""
    return next((code for cell in cells if (code := lava_refusal(fluids, cell, terrain)) is not None), None)


def lava_reach(fluids):
    """Cases assez proches d'une lave connue pour que ``lava_refusal`` puisse les refuser : hors d'elles, rien n'est à
    juger. Vide sans lave connue."""
    return {(x + dx, y + dy, z + dz) for (x, y, z), seen in fluids.cells.items() if seen.kind == LAVA
            for dx, dy, dz in _WIDE}


# -- preuve du feu (LAV-03) -------------------------------------------------------------------------------------------

def body_cells(position):
    """Cases que le corps du joueur occupe, bords exclus."""
    x, y, z = position
    half, edge = PLAYER_HALF_WIDTH - 1e-3, 1e-3
    return tuple((cx, cy, cz) for cx in sorted({math.floor(x - half), math.floor(x + half)})
                 for cy in range(math.floor(y + edge), math.floor(y + PLAYER_HEIGHT - edge) + 1)
                 for cz in sorted({math.floor(z - half), math.floor(z + half)}))


def fluid_top(fluids, cell, kind):
    """Hauteur jusqu'où ``kind`` est **prouvé** dans ``cell``, ou ``None``. La hauteur d'un fluide qui coule n'est pas
    lue : seule la plus basse possible est retenue."""
    x, y, z = cell
    if fluids.state(cell) != kind:
        return None
    if fluids.state((x, y + 1, z)) == kind:
        return y + 1.0
    return y + (SOURCE_HEIGHT if fluids.get(cell).identifier in _SOURCES else FLOWING_HEIGHT)


def touching(fluids, position, kind):
    """Cases de ``kind`` que le corps touche."""
    return tuple(cell for cell in body_cells(position)
                 if (top := fluid_top(fluids, cell, kind)) is not None and position[1] < top)


def top_cell(fluids, cells, kind):
    """Hauteur ``y`` de la case la plus haute de ``kind`` au-dessus de ``cells``, ou ``None`` si ``cells`` est vide."""
    if not cells:
        return None
    x, y, z = max(cells, key=lambda cell: cell[1])
    while fluids.state((x, y + 1, z)) == kind:
        y += 1
    return y


def burning_contact(terrain, fluids, position):
    """``lava`` ou ``fire`` si le corps touche une case où l'un des deux a été lu, sinon ``None``."""
    if touching(fluids, position, LAVA):
        return LAVA
    for cell in body_cells(position):
        found = terrain.get(cell)
        if found is not None and found.block in FIRE_BLOCKS and not found.contradictions:
            return FIRE
    return None


class FireMemory:
    """Dernier contact prouvé : le joueur est tenu pour en feu pendant ``BURN_SECONDS``, dans la même dimension, tant
    qu'il n'a pas été lu dans l'eau."""

    def __init__(self):
        self.clear()

    def clear(self):
        self.source, self.until, self.dimension = None, -math.inf, None

    def note(self, cause, at, dimension=None):
        until = at + BURN_SECONDS[cause]
        if dimension != self.dimension or until >= self.until:
            self.source, self.until, self.dimension = cause, until, dimension

    def cause(self, now, dimension=None):
        return self.source if self.source is not None and now < self.until and dimension == self.dimension else None


# -- trajets ----------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class FireLimits:
    """Bornes de la réaction d'urgence, toutes **à qualifier** en jeu : aucune n'a été mesurée."""

    reach: int = 24  # colonnes au plus d'un trajet
    max_legs: int = 12  # tronçons au plus par demande
    lava_speed: float = 0.7  # blocs/s dans la lave
    ground_speed: float = 4.3  # blocs/s
    glide: float = 0.3  # blocs parcourus au sol après le relâchement
    lava_glide: float = 0.1
    lava_window: float = 1.5  # s sans avancer ni monter de ``lava_move`` blocs dans la lave : passage empêché
    lava_move: float = 0.2
    corridor: float = 0.35  # écart latéral à la ligne, au sol
    near: float = 0.15  # blocs : point déjà atteint
    aim_tolerance: float = 2.0  # degrés
    heading_tolerance: float = 5.0  # degrés
    steer_until: float = 0.7  # blocs : plus près du but, le cap n'est plus corrigé dans la lave
    max_turns: int = 4  # mouvements de souris au plus avant un tronçon au sol
    start_delay: float = 0.4  # s avant de juger l'avance au sol
    block_window: float = 0.3  # s
    block_ratio: float = 0.4  # part de l'avance attendue
    fall: float = 0.6  # blocs sous le sol suivi : chute
    max_age: float = 0.25  # âge d'une lecture
    blind_max: float = 0.4  # s sans lecture utilisable
    pause: float = 0.02  # s entre deux lectures sans touche
    still: float = 0.15  # s de lectures concordantes, joueur posé
    rest_max: float = 1.0  # s d'attente de cette pose
    wet_seconds: float = 0.1  # s de lectures concordantes dans l'eau vue qui valent extinction
    full_air: int = 20  # points : en dessous, des bulles sont affichées, le joueur est ou était sous l'eau

    def __post_init__(self):
        if not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in vars(self).values()):
            raise Uncertain("Bornes de la réaction au feu invalides.")


DEFAULT_FIRE_LIMITS = FireLimits()


@dataclass(frozen=True)
class Spot:
    """Colonne d'un trajet. ``feet`` : hauteur des pieds sur un sol, case du fluide pour ``lava`` et ``water``."""

    column: tuple
    feet: int | None
    kind: str


class FireMap:
    """Ce que les cartes permettent depuis ``position``. Dans la lave, le sol visé est à la hauteur de sa case de
    surface ou juste au-dessus ; ailleurs, au plancher du joueur : ni montée ni descente de bloc.
    ``avoid`` : colonnes prises par un bateau, ou où l'avance a manqué, écartées des trajets."""

    def __init__(self, terrain, fluids, position, zone_ok, limits=DEFAULT_FIRE_LIMITS, avoid=()):
        self.terrain, self.fluids, self.position = terrain, fluids, tuple(position)
        self.zone_ok, self.limits, self.avoid = zone_ok, limits, avoid
        self.lava = top_cell(fluids, touching(fluids, position, LAVA), LAVA)
        self.levels = (floor_level(position[1]),) if self.lava is None else (self.lava + 1, self.lava)
        self.start = column_of(position)

    def _inside(self, column, y):
        x, z = center(column)
        return self.zone_ok((x, float(y), z))

    def ground(self, column):
        """Sol connu où se tenir : plein, dessus vide, sans danger ni fluide vu. La marge n'est pas jugée ici. Une case
        de la tête jamais vue ne l'écarte pas : au-dessus d'un sol regardé de près, elle ne l'est presque jamais, et un
        joueur qui brûle restait sur place (vu en jeu). Au pire un bloc arrête l'avance, ce que la garde constate."""
        x, z = column
        for feet in self.levels:
            floor, body = self.terrain.get((x, feet - 1, z)), self.terrain.get((x, feet, z))
            state = self.terrain.classify((x, feet, z))
            unseen = (state == "unknown" and self.terrain.get((x, feet + 1, z)) is None
                      and all(cell is not None and not cell.contradictions for cell in (floor, body))
                      and floor.state == SOLID and partial_height(floor.block) is None)
            if ((state == "walkable" or unseen) and body.state == EMPTY
                    and (floor.block is None or is_ground(floor.block))
                    and not any(self.fluids.state((x, y, z)) in (LAVA, WATER) for y in (feet - 1, feet, feet + 1))
                    and self._inside(column, feet)):
                return Spot(column, feet, GROUND)
        return None

    def safe(self, spot):
        """Sol hors de la marge de toute lave connue."""
        if spot is None or spot.kind != GROUND:
            return False
        x, z = spot.column
        return margin_refusal(self.terrain, self.fluids, ((x, spot.feet, z), (x, spot.feet + 1, z))) is None

    def standing_safe(self):
        """Le joueur est-il posé sur un sol sûr, sans contact avec la lave ni le feu ?"""
        spot = self.ground(self.start)
        return (self.safe(spot) and abs(self.position[1] - spot.feet) <= 0.05
                and burning_contact(self.terrain, self.fluids, self.position) is None)

    def escape_spot(self, column):
        """Colonne franchissable vers le sol sûr : sol connu, même près de la lave, ou lave **vue** quand le joueur y
        est déjà, sans bloc connu à la place du corps."""
        x, z = column
        level = self.lava
        if level is not None and self.fluids.state((x, level, z)) == LAVA:
            covered = self.fluids.state((x, level + 1, z)) == LAVA or any(
                _solid(self.terrain, (x, y, z)) for y in (level + 1, level + 2))
            return None if covered or not self._inside(column, level) else Spot(column, level, LAVA)
        return self.ground(column)

    def water_spot(self, column):
        """Colonne franchissable vers l'eau : eau de surface vue, au niveau du sol ou un bloc plus bas, hors de la
        marge, ou sol sûr."""
        (x, z), feet = column, self.levels[0]
        for y in (feet - 1, feet):
            if (surface(self.terrain, self.fluids, (x, y, z))[0] == USABLE
                    and margin_refusal(self.terrain, self.fluids, ((x, y, z), (x, y + 1, z))) is None
                    and not any(_solid(self.terrain, (x, level, z)) for level in range(y + 1, feet + 2))
                    and self._inside(column, y)):
                return Spot(column, y, WATER)
        spot = self.ground(column)
        return spot if self.safe(spot) else None

    def margin_water_spot(self, column):
        """``water_spot``, sols de la marge compris : seulement pour un joueur sorti de la lave sur un tel sol.
        L'eau, elle, reste hors de la marge."""
        return self.water_spot(column) or self.ground(column)

    def posed(self):
        """Hors de la lave et du feu, le joueur est-il posé sur un sol connu, même dans la marge ?"""
        columns = {(x, z) for x, _, z in body_cells(self.position)}
        return (burning_contact(self.terrain, self.fluids, self.position) is None
                and abs(self.position[1] - self.levels[0]) <= 0.05
                and any(self.ground(column) is not None for column in columns))

    def to_ground(self):
        """Trajet vers le sol sûr connu le plus proche, en colonnes, ou ``None``."""
        return self._search(self.escape_spot, self.safe)

    def to_margin(self):
        """Trajet vers le sol connu hors de la lave le plus proche, même dans la marge : dernier recours d'un joueur
        **dans la lave**, quand aucun sol sûr n'est connu."""
        return self._search(self.escape_spot, lambda spot: spot.kind == GROUND)

    def to_water(self):
        """Trajet vers l'eau connue la plus proche par des sols sûrs, ou ``None``."""
        return self._search(self.water_spot, lambda spot: spot.kind == WATER)

    def to_water_by_margin(self):
        """Comme ``to_water``, par des sols de la marge au besoin (``margin_water_spot``)."""
        return self._search(self.margin_water_spot, lambda spot: spot.kind == WATER)

    def _search(self, spot_of, goal):
        """Plus court trajet par les côtés ; à longueur égale, le moins de lave. Une fois au sol, jamais de retour dans
        la lave ni de changement de hauteur."""
        start = self.start
        first = Spot(start, self.levels[0] if self.lava is None else self.lava, START)
        spots, best, parent = {start: first}, {start: (0, 0)}, {start: None}
        queue = [(0, 0, start)]
        while queue:
            steps, lavas, column = heapq.heappop(queue)
            here = spots[column]
            if (steps, lavas) != best[column]:
                continue
            if column != start and goal(here):
                path = [column]
                while parent[path[-1]] is not None:
                    path.append(parent[path[-1]])
                return tuple(spots[step] for step in reversed(path))
            if steps >= self.limits.reach:
                continue
            for dx, dz in SIDES:
                other = (column[0] + dx, column[1] + dz)
                spot = None if other in self.avoid else spot_of(other)
                if spot is None or here.kind == GROUND and (
                        spot.kind == LAVA or spot.kind == GROUND and spot.feet != here.feet):
                    continue
                cost = steps + 1, lavas + (spot.kind == LAVA)
                if other not in best or cost < best[other]:
                    spots[other], best[other], parent[other] = spot, cost, column
                    heapq.heappush(queue, (*cost, other))
        return None

    def next_end(self, route, spot_of):
        """Colonne de ``route`` la plus lointaine que le joueur atteint en ligne droite, dans l'axe d'un côté, sans que
        son corps touche une colonne refusée ; ``None`` sinon. Hors de la lave, une colonne de lave est refusée."""
        here = flat(self.position)
        for index in range(len(route) - 1, -1, -1):
            end, columns = center(route[index].column), [spot.column for spot in route[:index + 1]]
            if len({x for x, _ in columns}) > 1 and len({z for _, z in columns}) > 1:
                continue
            if math.dist(here, end) < self.limits.near:
                continue
            if all(column not in self.avoid and self._passable(spot_of(column))
                   for column in swept_columns(self.position, end) if column != self.start):
                return route[index]
        return None

    def _passable(self, spot):
        return spot is not None and (spot.kind != LAVA or self.lava is not None)


# -- surveillance -----------------------------------------------------------------------------------------------------

class FireWatch:
    """Arrêts de la réaction : ``None``, ``unreadable``, ``stale``, ``out_of_zone`` ou ``dead``. Une santé qui baisse
    n'arrête rien : c'est le feu qu'on fuit."""

    def __init__(self, now, *, zone_ok, limits=DEFAULT_FIRE_LIMITS):
        self.seen_at, self.zone_ok, self.limits = now, zone_ok, limits

    def surfaced(self, level):
        """Crochet de la remontée commune à la nage : rien à surveiller ici."""

    def step(self, reading, now):
        if not reading.usable:
            return "unreadable" if now - self.seen_at > self.limits.blind_max else None
        if now - reading.at > self.limits.max_age:
            return "stale"
        self.seen_at = reading.at
        if reading.health == 0:
            return "dead"
        return None if self.zone_ok(reading.position) else "out_of_zone"


class RunMonitor:
    """Un tronçon vers ``spot`` : ``None``, ``arrived`` ou le motif de sa fin. ``lava`` : départ dans la lave, où le cap
    est corrigé en route : seules l'arrivée, la durée et l'absence de tout mouvement sont jugées."""

    def __init__(self, position, spot, lava, started_at, limits=DEFAULT_FIRE_LIMITS):
        self.start, self.end, self.y = flat(position), center(spot.column), position[1]
        self.spot, self.lava, self.started_at, self.limits = spot, lava, started_at, limits
        self.length = max(math.dist(self.start, self.end), 1e-6)
        self.yaw = heading(self.start, self.end)
        self.budget = self.bound(position, spot, lava, limits)
        self.history = []

    @staticmethod
    def bound(position, spot, lava, limits=DEFAULT_FIRE_LIMITS):
        length = math.dist(flat(position), center(spot.column))
        if lava:
            seconds = 1.5 + 1.6 * (length + max(0.0, spot.feet - position[1])) / limits.lava_speed
            return min(seconds, 50.0)  # sous la borne d'un maintien surveillé (60 s)
        return 1.0 + limits.start_delay + 1.6 * length / limits.ground_speed

    def step(self, reading, now):
        limits = self.limits
        if now - self.started_at > self.budget:
            return "timeout"
        if not reading.usable:
            return None  # ``FireWatch`` borne les lectures inutilisables
        ux, uz = (self.end[0] - self.start[0]) / self.length, (self.end[1] - self.start[1]) / self.length
        x, z = flat(reading.position)
        dx, dz = x - self.start[0], z - self.start[1]
        progress, lateral = dx * ux + dz * uz, abs(dx * uz - dz * ux)
        # Vers l'eau, l'avance est tenue jusqu'au centre : relâchée plus tôt, le joueur resterait posé sur le bord.
        glide = (0.0 if self.spot.kind == WATER
                 else limits.lava_glide if self.lava and self.spot.kind != GROUND else limits.glide)
        if progress >= self.length - glide:
            return "arrived"
        if self.lava:
            y = reading.position[1]
            self.history.append((reading.at, progress, y))
            first = next(entry for entry in self.history if entry[0] >= reading.at - limits.lava_window)
            stuck = progress - first[1] < limits.lava_move and y - first[2] < limits.lava_move
            return "path_blocked" if stuck and reading.at - self.started_at > limits.lava_window else None
        if reading.position[1] < self.y - limits.fall:
            return "fell"
        if lateral > limits.corridor:
            return "off_course"
        if angle_gap(reading.yaw, self.yaw) > limits.heading_tolerance:
            return "heading_lost"
        self.history.append((reading.at, progress))
        if reading.at - self.started_at > limits.start_delay + limits.block_window:
            first = next(entry for entry in self.history if entry[0] >= reading.at - limits.block_window)
            if progress - first[1] < limits.block_ratio * limits.ground_speed * limits.block_window:
                return "path_blocked"
        return None


__all__ = ["BURN_SECONDS", "DEFAULT_FIRE_LIMITS", "DOUBT_MARGIN", "FIRE", "FIRE_BLOCKS", "GROUND", "LAVA_DOUBT",
           "LAVA_MARGIN", "LAVA_NEAR", "FireLimits", "FireMap", "FireMemory", "FireWatch", "RunMonitor", "Spot",
           "body_cells", "burning_contact", "fluid_top", "lava_refusal", "margin_refusal", "top_cell", "touching"]
