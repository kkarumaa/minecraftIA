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
    push_speed: float = 8.0  # blocs parcourus au total par seconde d'avance tenue, élan compris (mesuré)
    coast: float = 0.45  # s : blocs parcourus sur l'élan, par bloc/s
    turn_rate: float = 200.0  # degrés tournés au total par seconde de ``key.left`` ou ``key.right``
    min_tap: float = 0.05  # s, plus courte impulsion utile (un pas du jeu)
    probe: float = 0.1  # s, impulsion qui révèle le cap
    pulse: float = 1.0  # s, plus longue impulsion d'avance
    tolerance: float = 8.0  # degrés d'écart de cap admis ; la plus courte impulsion en tourne 10 : pas de va-et-vient
    sway: float = 0.35  # bloc d'écart de côté admis par impulsion : un couloir de trois colonnes en laisse 0,76
    lead: float = 3.0  # blocs : point de la ligne visé devant le bateau, pour revenir tôt d'un écart de côté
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
    hit_wait: float = 0.01  # s entre un coup et la lecture suivante ; un bateau se répare entre deux coups
    max_hits: int = 20
    float_margin: float = 0.05  # bloc : tête assez haute pour viser sans remonter d'abord
    aim_tolerance: float = 3.0  # degrés
    aim_slack: float = 0.2  # bloc d'écart admis sur la coque, haute de 0,56
    survey_slack: float = 0.1  # id. à l'examen de la place du passager, dont les points sont à 0,3 l'un de l'autre
    damage: float = 10.0  # par coup, main nue ; le bateau cède au-delà de ``strength`` et se répare de 1 par pas du jeu
    strength: float = 40.0
    lean: float = 1.2  # s au plus d'avance accroupie vers le bord de la berge, avant le premier coup
    lean_near: float = 0.45  # bloc à plat du centre du bateau : inutile d'avancer davantage
    overhang: float = 0.12  # bloc : centre du joueur au-delà du bord, élan non compris ; 0,3 ferait tomber
    just_left: float = 30.0  # s après la descente où la ligne d'entité masquée n'interdit plus les coups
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


def beside(shores, shore):
    """Berges qui prolongent ``shore`` d'une colonne, face au même côté de l'eau : y débarquer revient au même."""
    side = shore.column[0] - shore.water[0], shore.column[1] - shore.water[2]
    return tuple(other for other in shores if other.feet[1] == shore.feet[1] and other.column != shore.column
                 and (other.column[0] - other.water[0], other.column[1] - other.water[2]) == side
                 and math.dist(other.column, shore.column) <= 1.0)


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


STRAIGHT_SPEED = 4.0  # blocs/s : assez vite pour que le déplacement donne le cap
STRAIGHT_ERROR = 15.0  # degrés d'écart entre ce sens et le cap suivi au-delà desquels il est recalé
RECENT = 0.16  # s


def _turned(degrees):
    return (degrees + 180.0) % 360.0 - 180.0


class Helm:
    """Positions lues d'un tronçon vers ``end``. ``shore`` : accostage.

    ``bow`` : cap du bateau à la première lecture. Le jeu fait tourner le regard du passager avec son bateau : tant que
    la souris ne bouge pas, le lacet lu donne donc le cap, même à l'arrêt. Sans ``bow``, le cap n'est connu qu'après un
    déplacement (``forget`` l'efface après une rotation) ; une ligne droite rapide suffit ensuite à l'étalonner.

    ``banks`` : berges voisines de ``shore`` (``beside``), où l'arrêt vaut autant."""

    def __init__(self, end, level, *, shore=None, banks=(), bow=None, limits=DEFAULT_SAIL_LIMITS,
                 boat_limits=DEFAULT_BOAT_LIMITS):
        self.bow, self.offset, self.spins = bow, None, []  # ``spins`` : ``(instant, degrés)`` : élan de chaque rotation
        # ``boat_limits`` : portée de la descente, réduite avec un passager (C5).
        self.end, self.level, self.shore, self.limits, self.boat_limits = end, level, shore, limits, boat_limits
        self.banks = tuple(banks)
        self.seen, self.heading, self.position, self.start = [], None, None, None
        self.best, self.best_at = math.inf, None
        self.yaws = []  # lacets lus dans la fenêtre : stables, ils prouvent que le bateau ne tourne plus

    def add(self, at, position, yaw=None):
        limits, self.position = self.limits, position
        self.seen = [entry for entry in self.seen if entry[0] >= at - limits.window - 1e-9]
        self.seen.append((at, flat(position)))
        self.start = self.start or flat(position)
        start, last = self.seen[0][1], self.seen[-1][1]
        if math.dist(start, last) >= limits.min_move:
            self._follow(at, yaw, heading(start, last))
        else:
            self._follow(at, yaw, None)
        if self.remaining < self.best - 0.1:
            self.best, self.best_at = self.remaining, at
        elif self.best_at is None:
            self.best_at = at

    def _follow(self, at, yaw, course):
        """Cap suivi par le lacet du passager, recalé sur ``course`` (sens du déplacement) en ligne droite rapide."""
        if yaw is None:
            self.heading = self.heading if course is None else course
            return
        if self.offset is None and self.bow is not None:
            self.offset = self.bow - yaw
        if course is not None and self.speed >= STRAIGHT_SPEED and abs(self.pending(at)) < 2.0:
            if self.offset is None or abs(_turned(course - yaw - self.offset)) > STRAIGHT_ERROR:
                self.offset = course - yaw
        self.yaws = [entry for entry in self.yaws if entry[0] >= at - self.limits.window - 1e-9] + [(at, yaw)]
        if (self.offset is None and course is not None and abs(self.pending(at)) < 2.0
                and at - self.yaws[0][0] >= self.limits.window / 2
                and all(abs(_turned(yaw - other)) < 0.5 for _, other in self.yaws)):
            # Cap inconnu (reprise après une coupure) : une impulsion droite le donne déjà. Vu en jeu : pris pour le
            # cap, le sens de la glissade d'un virage envoyait le bateau d'un bord à l'autre (``heading_lost``). La
            # ligne droite rapide, ci-dessus, corrige ensuite l'écart.
            self.offset = course - yaw
        if self.offset is not None:
            self.heading = _turned(yaw + self.offset)
        elif course is not None:
            self.heading = course

    @property
    def tracked(self):
        return self.offset is not None

    def spin(self, at, seconds):
        """Touche de rotation tenue ``seconds`` (positives vers la droite) et relâchée à ``at``. À chaque pas du jeu, la
        vitesse gagne un vingtième de l'effet total puis perd un dixième : après un long appui, plus de la moitié de la
        rotation est déjà faite."""
        ahead = self.limits.turn_rate * 0.45 * (1.0 - 0.9 ** (20.0 * abs(seconds)))
        self.spins = [*self.spins[-4:], (at, math.copysign(ahead, seconds))]

    def pending(self, now):
        """Degrés que le bateau tournera encore sur son élan : il en perd un dixième par pas du jeu."""
        return sum(degrees * 0.9 ** (20.0 * max(0.0, now - at)) for at, degrees in self.spins)

    def forget(self):
        self.seen = self.seen[-1:]
        if not self.tracked:
            self.heading = None

    @property
    def remaining(self):
        return math.dist(flat(self.position), self.end)

    @property
    def speed(self):
        (began, start), (at, last) = self.seen[0], self.seen[-1]
        return math.dist(start, last) / (at - began) if at > began else 0.0

    @property
    def reached(self):
        """Près du point visé ; devant une berge, là d'où ``leave_boat`` y mène, d'ici **et** du point où l'élan
        s'arrêtera : vu en jeu, un bateau dit arrivé glissait encore d'un bloc le long de la berge. Contre une berge
        voisine, il y est aussi : se recaler d'une demi-case coûtait des demi-tours sur place (15 s, vu en jeu)."""
        if self.shore is not None:
            return all(dock((self.shore, *self.banks), (x, self.position[1], z), self.level, self.boat_limits)
                       is not None for x, z in (flat(self.position), self.rest))
        # En pleine eau, un bateau qui a dépassé le point d'un bloc de plus y est : revenir coûtait un demi-tour (4 s).
        (x, z), (ex, ez), (sx, sz) = flat(self.position), self.end, self.start
        past = (x - ex) * (ex - sx) + (z - ez) * (ez - sz) > 0
        return self.remaining <= self.limits.arrive * (2 if past else 1)

    def lost(self, now):
        """Vrai si le bateau ne se rapproche plus du but depuis trop longtemps."""
        return self.best_at is not None and now - self.best_at > self.limits.progress_seconds

    def gap(self):
        """Degrés à tourner vers le but, positifs vers la droite, ou ``None`` : cap inconnu."""
        if self.heading is None:
            return None
        coming = self.pending(self.seen[-1][0]) if self.tracked else 0.0
        return _turned(self.course - self.heading - coming)

    @property
    def course(self):
        """Cap à prendre : vers un point de la ligne du tronçon, ``lead`` blocs plus loin, vu d'où la dérive de côté
        s'arrêtera. Viser la fin seule laissait un demi-tour décalé d'un demi-bloc jusqu'à la berge ; sans la dérive, le
        bateau dépassait la ligne à chaque correction. Au bout de la ligne : la fin elle-même."""
        here, span = flat(self.position), math.dist(self.start, self.end)
        if span < self.limits.lead:
            return heading(here, self.end)
        way = tuple((b - a) / span for a, b in zip(self.start, self.end, strict=True))

        def split(point):
            dx, dz = point[0] - self.start[0], point[1] - self.start[1]
            return dx * way[0] + dz * way[1], dz * way[0] - dx * way[1]  # le long de la ligne, à sa droite

        if split(here)[0] > span - self.limits.arrive / 2:
            return heading(here, self.end)
        return _turned(heading(self.start, self.end) - math.degrees(math.atan2(split(self.rest)[1], self.limits.lead)))

    @property
    def rest(self):
        """Où l'élan mène le bateau, toutes touches relâchées."""
        recent = [entry for entry in self.seen if entry[0] >= self.seen[-1][0] - RECENT]
        (began, start), (at, last) = recent[0], recent[-1]
        ratio = self.limits.coast / (at - began) if at > began else 0.0
        return tuple(b + (b - a) * ratio for a, b in zip(start, last, strict=True))

    @property
    def pace(self):
        """Vitesse sur les dernières lectures : une poussée qui accélère encore est sous-estimée par ``speed``."""
        recent = [entry for entry in self.seen if entry[0] >= self.seen[-1][0] - RECENT] if self.seen else []
        if len(recent) < 2:
            return self.speed
        (began, start), (at, last) = recent[0], recent[-1]
        return max(self.speed, math.dist(start, last) / (at - began)) if at > began else self.speed

    def order(self):
        limits = self.limits
        push = (self.remaining - limits.coast * self.pace) / limits.push_speed
        if push < limits.min_tap / 2:
            return Order()  # l'élan suffit
        forward = max(limits.min_tap, min(limits.pulse, push))
        gap = self.gap()
        if gap is None:
            return Order(min(forward, limits.probe))
        side = abs(math.sin(math.radians(gap))) * limits.push_speed
        if side * forward > limits.sway:  # vu en jeu : 12° sur 15 blocs sortaient le bateau de son couloir
            forward = max(2 * limits.min_tap, limits.sway / side)
        if abs(gap) <= limits.tolerance:
            return Order(forward)
        turn = math.copysign(max(limits.min_tap, abs(gap) / limits.turn_rate), gap)
        return Order(0.0, turn, True) if abs(gap) > limits.wide else Order(forward, turn)


# -- inventaire (BAT-06) ----------------------------------------------------------------------------------------------

def worn(hits, limits=DEFAULT_SAIL_LIMITS):
    """Usure du bateau juste après le dernier des coups portés aux instants ``hits``, main nue. Une arme use plus."""
    total, last = 0.0, None
    for at in hits:
        total = limits.damage + (0.0 if last is None else max(0.0, total - 20.0 * (at - last)))
        last = at
    return total


def gained(before, after, item):
    """Un ``item`` de plus entre deux lectures de la barre rapide : cases ``(objet, quantité)``, ``None`` non lue.
    Seules les cases lues les deux fois comptent : une case illisible devenue lisible ne prouve aucun gain."""
    if len(before) != len(after):
        return False
    pairs = [(old, new) for old, new in zip(before, after, strict=True) if old is not None and new is not None]
    return sum((new[1] if new[0] == item else 0) - (old[1] if old[0] == item else 0) for old, new in pairs) == 1


__all__ = ["DEFAULT_SAIL_LIMITS", "Helm", "Order", "SailLimits", "beside", "dock_point", "dock_shore", "gained",
           "lane_refusal", "worn"]
