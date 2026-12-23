"""Navigation et reprise du bateau : décisions pures (BAT-04, BAT-06 ; docs/eau-et-bateaux.md, tâche A6).

Aucune capture, aucune entrée : ``runtime.screen_sail`` lit et presse les touches. Le module dit :

- si une ligne droite est navigable, eau vue de chaque côté du bateau (``lane_refusal``) ;
- quel est le cap du bateau, **déduit de son déplacement** (``Helm.heading``) : F3 ne donne que le regard du joueur ;
- combien de temps tenir ``key.forward``, ``key.left`` ou ``key.right`` (``Helm.order``) ;
- où s'arrêter contre une berge pour que ``leave_boat`` y mène (``dock_shore``, ``dock_point``) ;
- si un bateau de plus est dans la barre rapide (``gained``).
"""

import math
from dataclasses import dataclass

from .boat import DEFAULT_BOAT_LIMITS, dock
from .screen_walk import heading
from .state import Uncertain
from .swim import center, flat, swimmable
from .terrain import SOLID
from .water_map import in_lava_margin


@dataclass(frozen=True)
class SailLimits:
    """Bornes de la navigation, écrites **de mémoire** d'après le jeu vanilla : toutes **à qualifier**."""

    max_distance: float = 16.0  # longueur d'un tronçon droit
    half_width: float = 1.375 / 2
    margin: float = 0.35  # eau vue exigée de chaque côté du bateau, au départ
    kept: float = 0.05  # id., en route
    push_speed: float = 7.2  # blocs parcourus au total par seconde d'avance tenue, élan compris
    coast: float = 0.45  # s : blocs parcourus sur l'élan, par bloc/s
    turn_rate: float = 200.0  # degrés tournés au total par seconde de ``key.left`` ou ``key.right``
    min_tap: float = 0.05  # s, plus courte impulsion utile (un pas du jeu)
    probe: float = 0.1  # s, impulsion qui révèle le cap
    pulse: float = 1.0  # s, plus longue impulsion d'avance
    tolerance: float = 12.0  # degrés d'écart de cap admis
    wide: float = 35.0  # degrés : au-delà, le bateau s'arrête avant de tourner
    window: float = 0.3  # s de déplacement qui donnent le cap et la vitesse
    min_move: float = 0.1  # bloc : en dessous, le cap n'est pas connu
    settle: float = 0.6  # s entre une correction en route et la mesure du nouveau cap
    damp: float = 1.0  # s : fin de la rotation après un grand virage
    slow: float = 0.6  # blocs/s : bateau dit arrêté
    glide_seconds: float = 3.0  # attente au plus de cet arrêt
    arrive: float = 1.0  # bloc autour du point visé, en pleine eau
    edge: float = 0.95  # bloc entre le bord de la berge et le centre du bateau à l'arrêt
    stall_move: float = 0.12  # bloc : impulsion restée sans avance
    max_stalls: int = 3
    progress_seconds: float = 18.0  # s sans se rapprocher du but
    max_turns: int = 5  # corrections de suite sans retrouver le cap
    max_strokes: int = 60
    seconds: float = 45.0  # durée d'un tronçon
    blind_max: float = 0.4  # s sans lecture utilisable
    poll: float = 0.05
    # Reprise du bateau (BAT-06).
    hit_reach: float = 3.0  # portée d'un coup, de l'œil au point visé
    hit_wait: float = 0.05  # s entre un coup et la lecture suivante ; un bateau se répare entre deux coups
    max_hits: int = 20
    aim_tolerance: float = 3.0  # degrés
    collect_seconds: float = 2.0  # s pour que l'objet rejoigne l'inventaire

    def __post_init__(self):
        if not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in vars(self).values()):
            raise Uncertain("Bornes de navigation invalides.")


DEFAULT_SAIL_LIMITS = SailLimits()


# -- eau navigable ----------------------------------------------------------------------------------------------------

def _touched(point, reach):
    return {(x, z) for x in range(math.floor(point[0] - reach), math.floor(point[0] + reach) + 1)
            for z in range(math.floor(point[1] - reach), math.floor(point[1] + reach) + 1)}


def lane_refusal(terrain, fluids, position, end, level, *, shore=None, started=False, avoid=(),
                 limits=DEFAULT_SAIL_LIMITS):
    """Motif qui interdit de naviguer droit de ``position`` à ``end`` ``(x, z)``, ou ``None``. Toute colonne à moins
    d'un demi-bateau et d'une marge de la ligne doit être de l'eau de surface vue, sans lave au contact. ``shore`` :
    berge d'accostage, dont le côté terre n'est pas jugé. Les colonnes déjà sous le bateau au départ ne le sont pas
    non plus, sauf pour la lave."""
    start = flat(position)
    length = math.dist(start, end)
    if length > limits.max_distance:
        return "too_far"
    reach = limits.half_width + (limits.kept if started else limits.margin)
    ux, uz = ((end[0] - start[0]) / length, (end[1] - start[1]) / length) if length > 1e-6 else (0.0, 0.0)
    far = length + (0.0 if shore is not None else reach)
    steps = max(1, math.ceil(far / 0.25))
    columns = {(math.floor(start[0] + ux * far * i / steps - uz * across),
                math.floor(start[1] + uz * far * i / steps + ux * across))
               for i in range(steps + 1) for across in (-reach, -reach / 2, 0.0, reach / 2, reach)}
    under = _touched(start, reach)
    for x, z in sorted(columns):
        cells = [(x, y, z) for y in (level, level + 1, level + 2)]
        if in_lava_margin(terrain, fluids, cells[:2]):
            return "hazard_on_path"
        if (x, z) in under or shore is not None and _landward(shore, (x, z)):
            continue
        known = [terrain.get(cell) for cell in cells]
        if (x, z) in avoid or any(cell is not None and cell.state == SOLID and not cell.contradictions
                                  for cell in known):
            return "path_blocked"
        if not swimmable(terrain, fluids, (x, z), level):
            return "unseen_on_path"
    return None


def _landward(shore, column):
    """``column`` est-elle du côté de la terre, au-delà du bord de ``shore`` ?"""
    side = shore.column[0] - shore.water[0], shore.column[1] - shore.water[2]
    return (column[0] - shore.water[0]) * side[0] + (column[1] - shore.water[2]) * side[1] >= 1


def dock_shore(shores, column, level, position):
    """Berge au ras de l'eau qui touche la case d'eau ``column``, la plus en face du bateau, ou ``None``."""
    here, middle = flat(position), center(column)
    found = [shore for shore in shores if shore.water_column == tuple(column) and shore.feet[1] == level + 1]

    def facing(shore):
        side = shore.column[0] - shore.water[0], shore.column[1] - shore.water[2]
        return -((middle[0] - here[0]) * side[0] + (middle[1] - here[1]) * side[1]), shore.feet
    return min(found, key=facing, default=None)


def dock_point(shore, limits=DEFAULT_SAIL_LIMITS):
    """Centre du bateau à l'arrêt devant ``shore`` : presque au contact, d'où la descente mène sur la berge."""
    side = shore.column[0] - shore.water[0], shore.column[1] - shore.water[2]
    x, z = center(shore.water_column)
    return x + side[0] * (0.5 - limits.edge), z + side[1] * (0.5 - limits.edge)


# -- barre ------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Order:
    """``forward`` : secondes d'avance ; ``turn`` : secondes de rotation, positives vers la droite ; ``wide`` : grand
    virage, bateau arrêté d'abord. Les deux nuls : laisser courir sur l'élan."""

    forward: float = 0.0
    turn: float = 0.0
    wide: bool = False


class Helm:
    """Positions lues d'un tronçon vers ``end``. ``shore`` : accostage. Le cap n'est connu qu'après un déplacement ;
    ``forget`` l'efface après une rotation."""

    def __init__(self, end, level, *, shore=None, limits=DEFAULT_SAIL_LIMITS, boat_limits=DEFAULT_BOAT_LIMITS):
        # ``boat_limits`` : portée de la descente, réduite avec un passager (C5).
        self.end, self.level, self.shore, self.limits, self.boat_limits = end, level, shore, limits, boat_limits
        self.seen, self.heading, self.position = [], None, None
        self.best, self.best_at = math.inf, None

    def add(self, at, position):
        limits, self.position = self.limits, position
        self.seen = [entry for entry in self.seen if entry[0] >= at - limits.window - 1e-9]
        self.seen.append((at, flat(position)))
        start, last = self.seen[0][1], self.seen[-1][1]
        if math.dist(start, last) >= limits.min_move:
            self.heading = heading(start, last)
        if self.remaining < self.best - 0.1:
            self.best, self.best_at = self.remaining, at
        elif self.best_at is None:
            self.best_at = at

    def forget(self):
        self.seen, self.heading = self.seen[-1:], None

    @property
    def remaining(self):
        return math.dist(flat(self.position), self.end)

    @property
    def speed(self):
        (began, start), (at, last) = self.seen[0], self.seen[-1]
        return math.dist(start, last) / (at - began) if at > began else 0.0

    @property
    def reached(self):
        """Près du point visé ; devant une berge, là d'où ``leave_boat`` y mène."""
        if self.shore is not None:
            return dock((self.shore,), self.position, self.level, self.boat_limits) is not None
        return self.remaining <= self.limits.arrive

    def lost(self, now):
        """Vrai si le bateau ne se rapproche plus du but depuis trop longtemps."""
        return self.best_at is not None and now - self.best_at > self.limits.progress_seconds

    def gap(self):
        """Degrés à tourner vers le but, positifs vers la droite, ou ``None`` : cap inconnu."""
        if self.heading is None:
            return None
        return (heading(flat(self.position), self.end) - self.heading + 180.0) % 360.0 - 180.0

    def order(self):
        limits = self.limits
        push = (self.remaining - limits.coast * self.speed) / limits.push_speed
        if push < limits.min_tap / 2:
            return Order()  # l'élan suffit
        forward = max(limits.min_tap, min(limits.pulse, push))
        gap = self.gap()
        if gap is None:
            return Order(min(forward, limits.probe))
        if abs(gap) <= limits.tolerance:
            return Order(forward)
        turn = math.copysign(max(limits.min_tap, abs(gap) / limits.turn_rate), gap)
        return Order(0.0, turn, True) if abs(gap) > limits.wide else Order(forward, turn)


# -- inventaire (BAT-06) ----------------------------------------------------------------------------------------------

def gained(before, after, item):
    """Un ``item`` de plus entre deux lectures de la barre rapide : cases ``(objet, quantité)``, ``None`` non lue.
    Seules les cases lues les deux fois comptent : une case illisible devenue lisible ne prouve aucun gain."""
    if len(before) != len(after):
        return False
    pairs = [(old, new) for old, new in zip(before, after, strict=True) if old is not None and new is not None]
    return sum((new[1] if new[0] == item else 0) - (old[1] if old[0] == item else 0) for old, new in pairs) == 1


__all__ = ["DEFAULT_SAIL_LIMITS", "Helm", "Order", "SailLimits", "dock_point", "dock_shore", "gained", "lane_refusal"]
