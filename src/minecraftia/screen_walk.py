"""Tronçon de marche continue surveillée (lot N2 du déplacement, docs/deplacement.md DP3 à DP6).

Un tronçon est une ligne droite horizontale, du point de départ lu à un point d'arrivée ``(x, z)`` à la même
hauteur. Le module est pur : il choisit le mode de marche sur la carte du terrain (``choose_mode``), décide à chaque
lecture réduite s'il faut continuer ou relâcher (``WalkMonitor``), détecte l'arrêt du joueur (``StopWatch``) et juge
la preuve finale (``prove_segment``). Les entrées, la capture et le temps réel sont injectés par ``runtime``.

Aucun pas n'est supposé : une lecture inutilisable, trop vieille ou incohérente arrête la marche.
"""

import math
from dataclasses import dataclass

from .state import Uncertain
from .terrain import (
    EDGE,
    FLOOR_TOLERANCE,
    MAX_DROP,
    PLAYER_HALF_WIDTH,
    SOLID,
    floor_level,
    partial_height,
    same_floor,
)

STANDING, SNEAKING = "standing", "sneaking"
SNEAK_EYE = 1.27


@dataclass(frozen=True)
class WalkCalibration:
    """Vitesses (blocs/s) et glissades (blocs parcourus entre la dernière lecture avant le relâchement et l'arrêt).
    ``measured`` nomme les valeurs mesurées en jeu ; les autres sont des estimations (principe 4)."""

    speed: float = 4.31  # N0, 10.85
    sneak_speed: float = 1.30  # N0, 10.85
    glide: float = 0.26  # N2, 10.87 : dernière lecture avant le relâchement -> arrêt constaté (0,255, 3 essais)
    sneak_glide: float = 0.08  # N2, 10.87 (0,074)
    start_delay: float = 0.40  # s avant la première avance lue (N0 : 0,15 à 0,36 s)
    measured: tuple = ("speed", "sneak_speed", "glide", "sneak_glide", "start_delay")

    def __post_init__(self):
        values = (self.speed, self.sneak_speed, self.glide, self.sneak_glide, self.start_delay)
        if not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in values):
            raise Uncertain("Calibration de marche invalide.")

    def for_mode(self, mode):
        if mode == STANDING:
            return self.speed, self.glide
        if mode == SNEAKING:
            return self.sneak_speed, self.sneak_glide
        raise Uncertain("Mode de marche inconnu.")


@dataclass(frozen=True)
class WalkLimits:
    move_max_seconds: float = 12.0  # borne dédiée de la marche (DP4), distincte de ``max_hold`` des clics
    corridor: float = 0.35  # écart latéral maximal à la ligne du tronçon
    y_tolerance: float = 0.05
    heading_tolerance: float = 3.0  # degrés de lacet
    max_age: float = 0.25  # s, âge maximal d'une lecture pendant la marche
    block_window: float = 0.30  # s, fenêtre de mesure de l'avance
    block_ratio: float = 0.40  # avance minimale, en part de la vitesse attendue, sur la fenêtre
    end_tolerance: float = 0.30  # écart horizontal admis à l'arrivée (preuve DP6)
    still: float = 0.003  # écart maximal des positions sur ``still_window`` : joueur immobile
    still_window: float = 0.15  # s (la fin de la glissade est lente : deux lectures voisines ne suffisent pas)
    stop_timeout: float = 2.0  # s pour constater l'arrêt après le relâchement
    # Accroupi : Maj reste tenu au moins ce délai après le relâchement de l'avance. Contre un bord, la position est
    # retenue alors que l'élan persiste : relâcher Maj dès l'immobilité lue fait tomber (essai N2, 10.88) ; 0,6 s est
    # la valeur sûre mesurée en N0 (10.85).
    sneak_settle: float = 0.6
    blind_max: float = 0.20  # s sans lecture utilisable tolérées pendant la marche (lecture isolée illisible)
    min_extra: float = 0.10  # longueur minimale au-delà de la glissade


DEFAULT_WALK_LIMITS = WalkLimits()
DEFAULT_CALIBRATION = WalkCalibration()


def heading(start, end):
    """Lacet (degrés, convention du jeu) pour aller de ``start`` à ``end`` (``(x, z)``)."""
    dx, dz = end[0] - start[0], end[1] - start[1]
    return math.degrees(math.atan2(-dx, dz))


def angle_gap(a, b):
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _cells_under(x, z):
    return {(math.floor(cx), math.floor(cz))
            for cx in (x - PLAYER_HALF_WIDTH + 1e-6, x + PLAYER_HALF_WIDTH - 1e-6)
            for cz in (z - PLAYER_HALF_WIDTH + 1e-6, z + PLAYER_HALF_WIDTH - 1e-6)}


def _sweep(x0, z0, ux, uz, a, b):
    out = set()
    steps = max(1, math.ceil((b - a) / 0.1))
    for i in range(steps + 1):
        t = a + (b - a) * i / steps
        out |= _cells_under(x0 + ux * t, z0 + uz * t)
    return out


def swept_columns(start, end):
    """Colonnes ``(x, z)`` que le corps couvre de ``start`` (``(x, y, z)``) à ``end`` (``(x, z)``). Une case que le
    corps chevauche déjà au départ et dont le tronçon s'éloigne n'est pas franchie (joueur collé à un coffre ou à un
    mur) : elle n'y figure pas."""
    x0, _, z0 = start
    length = math.dist((x0, z0), end)
    ux, uz = (end[0] - x0) / length, (end[1] - z0) / length
    behind = {(cx, cz) for cx, cz in _cells_under(x0, z0) if (cx + 0.5 - x0) * ux + (cz + 0.5 - z0) * uz < 0}
    return _sweep(x0, z0, ux, uz, 0.0, length) - behind


def beyond_columns(start, end, distance):
    """Colonnes que le corps couvrirait en dépassant ``end`` de ``distance`` blocs dans la direction du tronçon."""
    x0, _, z0 = start
    length = math.dist((x0, z0), end)
    ux, uz = (end[0] - x0) / length, (end[1] - z0) / length
    return _sweep(x0, z0, ux, uz, length, length + distance)


def body_columns(position):
    """Colonnes que le corps du joueur touche."""
    x, z = position[0], position[-1]
    half = PLAYER_HALF_WIDTH - 1e-6
    return {(math.floor(cx), math.floor(cz)) for cx in (x - half, x + half) for cz in (z - half, z + half)}


def bearing_columns(position):
    """Colonnes qui peuvent porter le joueur : celles que le corps touche, à l'arrondi de F3 près. Retenu tout au bord,
    il ne touche plus que d'un cheveu le bloc qui le porte."""
    x, z = position[0], position[-1]
    half = PLAYER_HALF_WIDTH + EDGE
    return {(math.floor(cx), math.floor(cz)) for cx in (x - half, x + half) for cz in (z - half, z + half)}


def _leaves_edge(states, start, end):
    """Colonnes vides ou de lave que le corps surplombe déjà, retenu au bord, si le tronçon s'en éloigne vers le bloc
    praticable qui le porte (arrivée voisine) : revenir n'y fait pas tomber. Vide sinon."""
    here, there = (math.floor(start[0]), math.floor(start[2])), (math.floor(end[0]), math.floor(end[1]))
    if (states.get(here) not in ("hole", "hazard") or states.get(there) != "walkable"
            or max(abs(here[0] - there[0]), abs(here[1] - there[1])) != 1):
        return frozenset()
    if there not in bearing_columns(start):
        return frozenset()
    return frozenset(column for column in body_columns(start) if states.get(column) in ("hole", "hazard"))


def choose_mode(terrain, start, end, calibration=DEFAULT_CALIBRATION, *, margin=0.5):
    """Mode de marche du tronçon (DP3) d'après la carte : chaque case que le corps couvre le long de la ligne doit être
    praticable (sinon ``Uncertain`` : ``hazard_on_path``, ``hole_on_path``, ``blocked_on_path`` ou ``unknown_ground``).
    Debout seulement si les cases au-delà de l'arrivée, jusqu'à la glissade debout plus ``margin``, sont praticables ;
    accroupi sinon.

    Départ sur un bloc partiel (pieds au-dessus du plancher, au plus ``PARTIAL_STEP``) : admis seulement si la case
    du corps au départ est un bloc partiel connu de hauteur connue (lit, tapis) ; sinon (dalle de hauteur inconnue,
    saut en cours, case inconnue) ``unknown_ground`` : l'appelant marche accroupi."""
    x0, y, z0 = start
    feet = floor_level(y)
    if not same_floor(y, feet):
        raise Uncertain("unknown_ground: départ hors d'un plancher (saut, chute).")
    if y - feet > 1e-3:
        cell = terrain.get((math.floor(x0), feet, math.floor(z0)))
        heights = None if cell is None or cell.state != SOLID or cell.contradictions else partial_height(cell.block)
        if heights is None or heights[0] != heights[1] or abs(heights[1] - (y - feet)) > FLOOR_TOLERANCE:
            raise Uncertain("unknown_ground: départ sur un bloc partiel de hauteur inconnue (dalle) ou hors d'une "
                            "hauteur entière.")
    length = math.dist((x0, z0), end)
    ux, uz = (end[0] - x0) / length, (end[1] - z0) / length
    states = {(cx, cz): terrain.classify((cx, feet, cz)) for cx, cz in sorted(swept_columns(start, end))}
    held = _leaves_edge(states, start, end)
    states = {column: state for column, state in states.items() if column not in held}
    for wanted, reason in (("hazard", "hazard_on_path"), ("hole", "hole_on_path"), ("blocked", "blocked_on_path"),
                           ("unknown", "unknown_ground")):
        for (cx, cz), state in states.items():  # un danger, puis un trou connu, l'emportent sur une case inconnue
            if state == wanted:
                raise Uncertain(f"{reason}: case ({cx}, {feet}, {cz}) non praticable sur le tronçon.")
    beyond = _sweep(x0, z0, ux, uz, length, length + calibration.glide + margin)
    # au-delà de l'arrivée, un mur connu arrête la glissade aussi sûrement qu'un sol praticable la porte
    # Retenu tout au bord, au-dessus du vide ou de la lave : jamais debout tant que le bloc qui porte n'est pas rejoint.
    held = held or terrain.classify((math.floor(x0), feet, math.floor(z0))) in ("hole", "hazard")
    if not held and all(terrain.classify((cx, feet, cz)) in ("walkable", "blocked") for cx, cz in beyond):
        return STANDING
    return SNEAKING


@dataclass(frozen=True)
class Segment:
    start: tuple  # (x, y, z) lu
    end: tuple  # (x, z)
    mode: str

    @property
    def length(self):
        return math.dist((self.start[0], self.start[2]), self.end)

    @property
    def yaw(self):
        return heading((self.start[0], self.start[2]), self.end)

    def along(self, position):
        """``(avance, écart latéral)`` de ``position`` par rapport à la ligne du tronçon."""
        length = self.length
        ux, uz = (self.end[0] - self.start[0]) / length, (self.end[1] - self.start[2]) / length
        dx, dz = position[0] - self.start[0], position[2] - self.start[2]
        return dx * ux + dz * uz, abs(dx * uz - dz * ux)


def make_segment(reading, end, mode, calibration=DEFAULT_CALIBRATION, limits=DEFAULT_WALK_LIMITS):
    """Tronçon depuis une lecture utilisable, orientée vers ``end`` (le regard n'est pas tourné ici)."""
    if not reading.usable:
        raise Uncertain("unreadable: lecture de départ inutilisable.")
    segment = Segment(tuple(reading.position.value), tuple(end), mode)
    _, glide = calibration.for_mode(mode)
    if segment.length < glide + limits.min_extra:
        raise Uncertain("segment_too_short: tronçon plus court que la glissade.")
    if angle_gap(reading.yaw.value, segment.yaw) > limits.heading_tolerance:
        raise Uncertain("heading_mismatch: regard non aligné sur le tronçon.")
    return segment


def longest(mode, calibration=DEFAULT_CALIBRATION, limits=DEFAULT_WALK_LIMITS):
    """Longueur (blocs) au-delà de laquelle ``max_seconds`` refuse un tronçon dans ce mode."""
    speed, _ = calibration.for_mode(mode)
    return (limits.move_max_seconds - calibration.start_delay - 0.5) * speed / 1.5


def max_seconds(segment, calibration=DEFAULT_CALIBRATION, limits=DEFAULT_WALK_LIMITS):
    speed, _ = calibration.for_mode(segment.mode)
    budget = calibration.start_delay + 1.5 * segment.length / speed + 0.5
    if budget > limits.move_max_seconds:
        raise Uncertain("segment_too_long: tronçon plus long que la borne de marche.")
    return budget


class WalkMonitor:
    """Décision à chaque lecture pendant le maintien (DP4, DP5) : ``None`` pour continuer, sinon le motif du
    relâchement (``arrived`` ou une condition d'arrêt)."""

    def __init__(self, segment, started_at, *, calibration=DEFAULT_CALIBRATION, limits=DEFAULT_WALK_LIMITS,
                 zone_ok=None):
        self.segment, self.started_at, self.limits = segment, started_at, limits
        self.speed, self.glide = calibration.for_mode(segment.mode)
        self.start_delay = calibration.start_delay
        self.budget = max_seconds(segment, calibration, limits)
        self.zone_ok = zone_ok
        self.history = []  # (heure, avance)
        self.last = None
        self.last_seen = None  # heure de capture de la dernière lecture utilisable
        self.unusable = 0

    def step(self, reading, now):
        limits, segment = self.limits, self.segment
        if now - self.started_at > self.budget:
            return "timeout"
        if not reading.usable:
            self.unusable += 1
            seen = self.last_seen if self.last_seen is not None else self.started_at
            return "unreadable" if now - seen > limits.blind_max else None
        if reading.captured_at is None or now - reading.captured_at > limits.max_age:
            return "stale"
        self.last_seen = reading.captured_at
        position = reading.position.value
        self.last = reading
        if not same_floor(position[1], floor_level(segment.start[1]), tolerance=limits.y_tolerance):
            return "y_changed"  # chute ou montée d'un bloc ; un demi-bloc (lit, dalle) franchi reste permis
        progress, lateral = segment.along(position)
        if lateral > limits.corridor:
            return "off_corridor"
        if angle_gap(reading.yaw.value, segment.yaw) > limits.heading_tolerance:
            return "heading_lost"
        if self.zone_ok is not None and not self.zone_ok(position):
            return "out_of_zone"
        if progress >= segment.length - self.glide:
            return "arrived"
        at = reading.captured_at
        self.history.append((at, progress))
        if at - self.started_at > self.start_delay + limits.block_window:
            window = [p for t, p in self.history if t >= at - limits.block_window]
            earliest = next(p for t, p in self.history if t >= at - limits.block_window)
            if len(window) >= 2 and progress - earliest < limits.block_ratio * self.speed * limits.block_window:
                return "path_blocked"
        return None


class StopWatch:
    """Constate l'arrêt après le relâchement : toutes les lectures des ``still_window`` dernières secondes (au moins
    deux, couvrant la fenêtre) à moins de ``still`` les unes des autres, et au moins ``settle`` secondes après le
    relâchement (``sneak_settle`` accroupi)."""

    def __init__(self, released_at, limits=DEFAULT_WALK_LIMITS, settle=0.0):
        self.released_at, self.limits, self.history, self.settle = released_at, limits, [], settle

    def step(self, reading, now):
        """``True`` : immobile ; ``False`` : pas encore ; ``Uncertain`` au-delà du délai ou sur lecture inutilisable."""
        if not reading.usable:
            raise Uncertain("unreadable: lecture inutilisable pendant l'arrêt.")
        if now - self.released_at > self.limits.stop_timeout:
            raise Uncertain("not_stopped: le joueur n'est pas immobile après le relâchement.")
        position, at = reading.position.value, reading.captured_at
        self.history.append((at, position))
        window = [p for t, p in self.history if t >= at - self.limits.still_window]
        covered = self.history[0][0] <= at - self.limits.still_window
        settled = now - self.released_at >= self.settle
        return settled and covered and len(window) >= 2 and all(
            math.dist(p, position) < self.limits.still for p in window)


@dataclass(frozen=True)
class SegmentResult:
    status: str  # proven | stopped | uncertain
    reason: str
    start: tuple
    end: tuple
    final: tuple | None
    mode: str
    readings: int = 0
    duration: float = 0.0
    released: str = ""  # motif du relâchement
    unusable: int = 0  # lectures inutilisables tolérées pendant la marche
    glide: float | None = None  # avance mesurée entre la dernière lecture avant le relâchement et la position finale

    def to_dict(self):
        return {"status": self.status, "reason": self.reason, "mode": self.mode, "readings": self.readings,
                "duration": round(self.duration, 3), "released": self.released,
                "glide": None if self.glide is None else round(self.glide, 3), "unusable": self.unusable,
                "distance": None if self.final is None else round(math.dist(
                    (self.start[0], self.start[2]), (self.final[0], self.final[2])), 3)}


def prove_segment(segment, released, final, *, limits=DEFAULT_WALK_LIMITS, zone_ok=None, **extra):
    """Preuve DP6 sur la position finale d'une lecture **distincte** (complète) prise après l'arrêt constaté.

    - arrivée (``released == "arrived"``) : ``proven`` si la position est à ``end_tolerance`` de l'arrivée, à la même
      hauteur et dans la zone ; ``uncertain`` sinon ;
    - arrêt sur condition (``path_blocked``, ``off_corridor``…) : ``stopped`` si la hauteur est inchangée et la position
      dans la zone (effet connu, motif rendu à l'appelant), ``uncertain`` sinon (chute, sortie de zone)."""
    start = segment.start
    if final is None:
        return SegmentResult("uncertain", "unreadable", start, segment.end, None, segment.mode, released=released,
                             **extra)
    level = same_floor(final[1], floor_level(start[1]), tolerance=limits.y_tolerance)
    inside = zone_ok is None or zone_ok(final)
    if released == "arrived":
        near = math.dist((final[0], final[2]), segment.end) <= limits.end_tolerance
        if level and inside and near:
            return SegmentResult("proven", "arrived", start, segment.end, final, segment.mode, released=released,
                                 **extra)
        reason = "y_changed" if not level else "out_of_zone" if not inside else "end_missed"
        return SegmentResult("uncertain", reason, start, segment.end, final, segment.mode, released=released,
                             **extra)
    if level and inside:
        return SegmentResult("stopped", released, start, segment.end, final, segment.mode, released=released, **extra)
    return SegmentResult("uncertain", "y_changed" if not level else "out_of_zone", start, segment.end, final,
                         segment.mode, released=released, **extra)


# -- marche d'un bloc (montée par saut, descente) : mesures 10.92 ------------------------------------------------------

UP, DOWN = 1, -1


def check_rise(rise):
    """Dénivelé d'une marche : ``UP`` (montée d'un bloc, jamais plus) ou une descente de 1 à ``MAX_DROP`` blocs.
    ``Uncertain`` (``drop_too_high`` au-delà de la chute bornée) sinon."""
    if type(rise) is not int or rise == 0 or rise > UP:
        raise Uncertain("Marche : montée d'un bloc ou descente attendue.")
    if rise < -MAX_DROP:
        raise Uncertain(f"drop_too_high: descente de {-rise} blocs au-delà de la chute bornée ({MAX_DROP}).")
    return rise


@dataclass(frozen=True)
class StepLimits:
    max_seconds: float = 2.5  # montée mesurée : 0,4 s jusqu'à l'atterrissage ; descente : 0,25 s jusqu'au relâchement
    corridor: float = 0.35
    heading_tolerance: float = 3.0
    max_age: float = 0.25
    blind_max: float = 0.20
    landed: float = 0.05  # écart de hauteur admis pour dire les pieds posés à la hauteur d'arrivée
    apex: float = 1.35  # hauteur maximale au-dessus du départ pendant un saut (1,25 mesuré)
    jump_release: float = 0.5  # hauteur au-dessus du départ où la touche de saut est relâchée (un seul saut)
    jump_timeout: float = 0.6  # s : saut toujours relâché au-delà
    climb_blocked: float = 1.0  # s sans avoir dépassé la moitié du bloc : montée empêchée (plafond, bloc trop haut)
    # Descente : l'avance est relâchée ``drop_lead`` avant le point de chute (corps entièrement hors de la colonne de
    # départ) ; la glissade au sol l'y emmène lentement, l'élan en l'air reste court. Relâcher après la chute emporte
    # le joueur une colonne trop loin (mesure 10.92 : 1,93 bloc au lieu de 1).
    drop_lead: float = 0.2


DEFAULT_STEP_LIMITS = StepLimits()


def edge_distance(start, end):
    """Distance, le long de la marche, du départ au bord de la colonne de départ (marche de côté)."""
    x0, _, z0 = start
    dx, dz = end[0] - x0, end[1] - z0
    if abs(dx) >= abs(dz):
        return (math.floor(x0) + 1 - x0) if dx > 0 else (x0 - math.floor(x0))
    return (math.floor(z0) + 1 - z0) if dz > 0 else (z0 - math.floor(z0))


class StepMonitor:
    """Décision à chaque lecture pendant une marche (montée d'un bloc ou descente bornée par ``MAX_DROP`` : la
    hauteur lue doit rester entre l'arrivée prévue et le départ) : ensemble ``{"forward", "jump"}`` des touches à
    garder, ou un motif de relâchement (``arrived`` ou une condition d'arrêt) dans ``self.reason``."""

    def __init__(self, segment, rise, started_at, *, limits=DEFAULT_STEP_LIMITS, zone_ok=None):
        check_rise(rise)
        self.segment, self.rise, self.started_at, self.limits, self.zone_ok = segment, rise, started_at, limits, zone_ok
        self.y0 = segment.start[1]
        self.release_at = edge_distance(segment.start, segment.end) + PLAYER_HALF_WIDTH - limits.drop_lead
        self.jumping = rise == UP
        self.reason, self.last, self.last_seen, self.unusable = None, None, None, 0

    def step(self, reading, now):
        limits = self.limits
        keys = {"forward", "jump"} if self.jumping else {"forward"}
        if now - self.started_at > limits.max_seconds:
            return self._stop("timeout")
        if not reading.usable:
            self.unusable += 1
            seen = self.last_seen if self.last_seen is not None else self.started_at
            return self._stop("unreadable") if now - seen > limits.blind_max else keys
        if reading.captured_at is None or now - reading.captured_at > limits.max_age:
            return self._stop("stale")
        self.last_seen, self.last = reading.captured_at, reading
        position = reading.position.value
        dy = position[1] - self.y0
        low, high = (-limits.landed, limits.apex) if self.rise == UP else (self.rise - limits.landed, limits.landed)
        if not low <= dy <= high:
            return self._stop("y_changed")
        progress, lateral = self.segment.along(position)
        if lateral > limits.corridor:
            return self._stop("off_corridor")
        if angle_gap(reading.yaw.value, self.segment.yaw) > limits.heading_tolerance:
            return self._stop("heading_lost")
        if self.zone_ok is not None and not self.zone_ok(position):
            return self._stop("out_of_zone")
        if self.rise == UP:
            if self.jumping and (dy >= limits.jump_release or now - self.started_at > limits.jump_timeout):
                self.jumping = False
            if abs(dy - 1) <= limits.landed and progress > edge_distance(self.segment.start, self.segment.end):
                return self._stop("arrived")
            if dy < 0.5 and now - self.started_at > limits.climb_blocked:
                return self._stop("path_blocked")
        elif progress >= self.release_at:
            return self._stop("arrived")
        return {"forward", "jump"} if self.jumping else {"forward"}

    def _stop(self, reason):
        self.reason = reason
        return set()


def prove_step(segment, rise, released, final, *, limits=DEFAULT_WALK_LIMITS, zone_ok=None, **extra):
    """Preuve d'une marche (montée d'un bloc, descente de 1 à ``MAX_DROP``) sur la position finale d'une lecture
    distincte après l'arrêt constaté : ``proven`` si les pieds sont à la hauteur d'arrivée prévue (``rise``) dans la
    colonne visée ; ``stopped`` s'ils sont à la hauteur de départ sans avoir quitté la colonne de départ (effet
    connu) ; ``uncertain`` sinon (dont une chute plus haute que prévue)."""
    check_rise(rise)
    start = segment.start
    if final is None:
        return SegmentResult("uncertain", "unreadable", start, segment.end, None, STANDING, released=released, **extra)
    inside = zone_ok is None or zone_ok(final)
    column = (math.floor(final[0]), math.floor(final[2]))
    if (inside and abs(final[1] - (start[1] + rise)) <= limits.y_tolerance
            and column == (math.floor(segment.end[0]), math.floor(segment.end[1]))):
        return SegmentResult("proven", "arrived", start, segment.end, final, STANDING, released=released, **extra)
    if inside and abs(final[1] - start[1]) <= limits.y_tolerance and column == (math.floor(start[0]),
                                                                                  math.floor(start[2])):
        return SegmentResult("stopped", released if released != "arrived" else "not_moved", start, segment.end, final,
                             STANDING, released=released, **extra)
    return SegmentResult("uncertain", "position_unexpected", start, segment.end, final, STANDING, released=released,
                         **extra)
