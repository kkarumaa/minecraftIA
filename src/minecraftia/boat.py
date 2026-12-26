"""Bateau : décisions pures (BAT-01, BAT-02, BAT-03, BAT-05 ; docs/eau-et-bateaux.md, tâche A5).

Aucune capture, aucune entrée : ``runtime.screen_boat`` fournit les lectures et presse les touches. Le module dit :

- quels objets sont des bateaux et quelles entités leur correspondent (``boat_kind``, ``boat_entities``) ;
- si une case d'eau peut recevoir un bateau (``place_refusal``) et ce que prouve une lecture après la pose
  (``place_effect``) ;
- si le joueur s'est assis (``SeatWatch``) ou a quitté le siège (``LeaveWatch``) ;
- où le jeu dépose un joueur qui descend (``landing``, ``dock``).

F3 ne dit jamais « à bord ». Une position seule ne le prouve pas non plus : un joueur sur la berge ou qui nage à côté
est proche du bateau. Il faut un changement depuis une lecture de référence, le bon endroit, la hauteur assise, et deux
lectures concordantes espacées.
"""

import math
import re
from dataclasses import dataclass

from .block_place import Held
from .screen_walk import heading
from .state import Uncertain
from .swim import SURFACE, column_of, flat, swimmable
from .terrain import PLAYER_HALF_WIDTH, STANDING_EYE
from .water_map import REFUSED, USABLE, in_lava_margin
from .water_map import surface as water_surface

BOAT, RAFT = "boat", "raft"
HULL_EDGE, HULL_REACH_MARGIN = 0.1, 0.03  # blocs : retrait du bord visé ; marge sous la portée des entités
PLACED, ABSENT, PARTIAL = "placed", "absent", "partial"
SEATED, LANDED, ON_BOAT, IN_WATER = "seated", "landed", "on_boat", "in_water"
_ITEM = re.compile(r"(?P<space>[a-z0-9_.-]+):(?P<stem>[a-z0-9_./-]*[a-z0-9])_(?P<kind>boat|raft)")


@dataclass(frozen=True)
class BoatLimits:
    """Bornes et dimensions du bateau, écrites **de mémoire** d'après le jeu vanilla : toutes **à qualifier**. Hauteurs
    en blocs au-dessus du bas de la case d'eau de surface."""

    reach: float = 4.5  # portée de « utiliser »
    entity_reach: float = 3.0  # au-delà, F3 ne nomme aucune entité (mesuré en jeu, survie)
    reach_margin: float = 0.25
    width: float = 1.375  # côté de l'entité
    height: float = 0.5625
    float_height: float = 0.523  # bas du bateau qui flotte
    seat_boat: float = 0.111  # pieds lus par F3, joueur assis dans un bateau
    seat_raft: float = 0.423  # id., sur un radeau
    seat_tolerance: float = 0.1  # exclut des pieds posés au fond d'une eau d'un bloc (hauteur 0)
    top_tolerance: float = 0.06  # debout sur le bateau ; exclut des pieds posés sur une berge (hauteur 1)
    board_radius: float = 1.25  # entre le point visé et le joueur assis
    min_shift: float = 0.5  # déplacement minimal qui distingue assis d'avant, et descendu d'assis
    still_error: float = 0.05  # position dite inchangée
    spacing: float = 0.4  # s entre les deux lectures concordantes
    steady_height: float = 0.06  # écart de hauteur admis entre elles, bateau qui balance
    steady_flat: float = 0.6  # écart horizontal admis entre elles, bateau qui dérive
    settle: float = 0.3  # s entre l'appui et la première lecture
    read_interval: float = 0.2  # s entre deux lectures de la pose
    poll: float = 0.05  # s entre deux lectures de position
    place_reads: int = 3
    board_seconds: float = 2.0
    leave_hold: float = 0.8  # s, maintien maximal de ``key.sneak``
    leave_seconds: float = 2.0
    blind_max: float = 0.4  # s sans lecture utilisable pendant ce maintien
    dismount: float = 1.272  # distance du centre du bateau à la place de descente, dans le sens du regard
    search: float = 1.0  # écart des visées qui cherchent un bateau qui a dérivé
    aim_tolerance: float = 2.0  # degrés, regard vers la berge
    max_turns: int = 8
    max_turn: float = 60.0  # degrés par mouvement
    swing_rate: float = 200.0  # degrés tournés au total par seconde de ``key.left`` ou ``key.right``
    swing_margin: float = 30.0  # degrés de plus que l'écart, pour sortir de la butée du regard
    swing_wait: float = 1.0  # s : fin de la rotation

    def __post_init__(self):
        if not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in vars(self).values()):
            raise Uncertain("Bornes du bateau invalides.")


DEFAULT_BOAT_LIMITS = BoatLimits()


class BoatRefused(Uncertain):
    """Précondition non remplie ; ``code`` : motif stable."""

    def __init__(self, code, message):
        super().__init__(f"{code} : {message}")
        self.code = code


@dataclass(frozen=True)
class BoatSight:
    """Une lecture complète : ``entity_known`` faux : ligne de l'entité visée illisible, jamais prise pour « rien ».
    ``water`` : case d'eau que désigne la ligne de fluide de cette même lecture. ``interactive`` : le bloc visé
    interdit un clic (il s'ouvrirait, son effet est inconnu, ou il n'est pas lu) ; ``aim`` : motif précis, si connu.
    ``held`` : objet tenu (``None`` : non lu)."""

    at: float
    world: bool = False
    position: tuple | None = None
    entity_known: bool = False
    entity: str | None = None
    water: tuple | None = None
    interactive: bool = True
    held: Held | None = None
    slots: tuple = ()  # barre rapide (A6) : ``(objet, quantité)`` par case, ``None`` si elle n'est pas lue
    entity_hidden: bool = False  # ligne d'entité masquée ou sortie de l'écran : ni lue, ni prouvée absente
    entity_unnamed: bool = False  # id., mais une entité est visée : seul son identifiant manque
    aim: str | None = None  # C9 : ``target_unread``, ``interactive_target`` ou ``target_doubtful``

    @property
    def usable(self):
        return self.world and self.position is not None


@dataclass(frozen=True)
class SessionBoat:
    """Bateau posé **et prouvé** par la session. ``at`` : case d'eau de la pose ; ``near`` : dernière place connue.
    ``broken`` : cassé par la session, objet pas encore en inventaire ; ``slots`` : barre rapide lue avant le coup ;
    ``chest`` : dernière lecture de son coffre (``boat_chest.ChestSeen``, C4), ``None`` : contenu inconnu."""

    item: str
    entity: str | None  # ``None`` : ligne masquée à la pose
    at: tuple
    near: tuple
    dimension: str | None = None
    aboard: bool = False
    broken: bool = False
    slots: tuple = ()
    chest: object = None
    rider: object = None  # animal que la session y a fait monter (``boat_rider.RiderSeen``, C5)
    bow: float | None = None  # cap du bateau (lacet) : celui du joueur à la pose, puis suivi en navigant
    left_at: float | None = None  # instant de la dernière descente prouvée (reprise sans ligne d'entité)

    @property
    def kind(self):
        return boat_kind(self.item)

    def public(self):
        return {"item": self.item, "entity": self.entity, "at": list(self.at), "aboard": self.aboard}


# -- objets (BAT-01) --------------------------------------------------------------------------------------------------

def boat_kind(item):
    """``boat``, ``raft`` ou ``None`` : objets ``*_boat`` et ``*_raft``, avec ou sans coffre, tout espace de noms."""
    found = _ITEM.fullmatch(item) if isinstance(item, str) else None
    return None if found is None else found["kind"]


def boat_entities(item):
    """Entités que ``item`` peut poser : la commune à toutes les essences (jusqu'à 1.21.1) ou la sienne (ensuite)."""
    found = _ITEM.fullmatch(item) if isinstance(item, str) else None
    if found is None:
        return frozenset()
    chest = "chest_" if found["stem"] == "chest" or found["stem"].endswith("_chest") else ""
    space = found["space"]
    return frozenset({item, f"minecraft:{chest}boat", f"{space}:{chest}boat", f"{space}:{chest}{found['kind']}"})


# -- pose (BAT-02) ----------------------------------------------------------------------------------------------------

def place_point(at):
    return at[0] + 0.5, at[1] + SURFACE, at[2] + 0.5


def eye_of(position):
    return position[0], position[1] + STANDING_EYE, position[2]


def in_reach(position, point, limits=DEFAULT_BOAT_LIMITS):
    return math.dist(eye_of(position), point) <= limits.reach - limits.reach_margin


def hull_entry(eye, point, center, level, limits=DEFAULT_BOAT_LIMITS):
    """Distance, sur le regard de ``eye`` vers ``point``, où il entre dans la coque centrée en ``center`` ``(x, z)`` ;
    ``None`` s'il passe à côté."""
    half, low = limits.width / 2, level + limits.float_height
    box = ((center[0] - half, center[0] + half), (low, low + limits.height), (center[1] - half, center[1] + half))
    length, first, last = math.dist(eye, point), 0.0, math.inf
    for start, end, (near, far) in zip(eye, point, box, strict=True):
        step = (end - start) / length
        if abs(step) < 1e-9:
            if not near <= start <= far:
                return None
            continue
        near, far = sorted(((near - start) / step, (far - start) / step))
        first, last = max(first, near), min(last, far)
    return first if first <= last else None


def hull_aim(eye, center, level, limits=DEFAULT_BOAT_LIMITS):
    """Point de la coque dont le regard y entre à portée du jeu (``entity_reach``) : son milieu si possible, sinon de
    plus en plus près du bord proche ; ``None`` hors de portée. Vu en jeu : à trois cases, le regard vers le milieu
    entrait à 3,08 blocs et l'appui ne touchait rien, le bord étant à 2,8."""
    middle = level + limits.float_height + limits.height / 2
    half = limits.width / 2 - HULL_EDGE
    top = level + limits.float_height + limits.height - HULL_EDGE
    near = [min(max(at, mid - half), mid + half) for at, mid in zip((eye[0], eye[2]), center, strict=True)]
    goal = near[0], top, near[1]
    for part in range(11):
        point = tuple(a + (b - a) * part / 10 for a, b in zip((center[0], middle, center[1]), goal, strict=True))
        found = hull_entry(eye, point, center, level, limits)
        if found is not None and found <= limits.entity_reach - HULL_REACH_MARGIN:
            return point
    return None


def place_refusal(terrain, fluids, position, at, limits=DEFAULT_BOAT_LIMITS):
    """Motif qui interdit de poser un bateau au centre de ``at``, ou ``None``. Le bateau déborde sur les huit colonnes
    voisines : toutes doivent être de l'eau de surface vue."""
    state, _ = water_surface(terrain, fluids, at)
    if state != USABLE:
        return "not_surface" if state == REFUSED else "unseen_water"
    around = [(at[0] + dx, at[2] + dz) for dx in (-1, 0, 1) for dz in (-1, 0, 1)]
    if in_lava_margin(terrain, fluids, [(x, y, z) for x, z in around for y in (at[1], at[1] + 1)]):
        return "hazard_near"
    if not all(swimmable(terrain, fluids, column, at[1]) for column in around):
        return "no_room"
    point, apart = place_point(at), limits.width / 2 + PLAYER_HALF_WIDTH
    if (abs(position[0] - point[0]) < apart and abs(position[2] - point[2]) < apart
            and position[1] < point[1] + limits.height):
        return "player_in_the_way"
    return None if in_reach(position, point, limits) else "out_of_reach"


def one_used(before, after):
    """Quantité réduite de un (vrai), inchangée (faux), ou non établie (``None``)."""
    if after is None or after.count is None or after.slot != before.slot:
        return None
    if after.item is None:
        return True if before.count == 1 else None
    if after.item != before.item:
        return None
    return {before.count - 1: True, before.count: False}.get(after.count)


def place_effect(before, sight, at):
    """Ce que prouve une lecture après l'appui. ``placed`` : quantité réduite de un **et** bateau visé, ou ligne
    d'entité masquée (le jeu ne retire l'objet qu'en posant le bateau, sur l'eau visée avant l'appui). ``absent`` :
    aucune entité, quantité inchangée, regard encore sur l'eau de ``at``. Toute preuve seule est ``partial``."""
    if not sight.usable:
        return PARTIAL
    used = one_used(before, sight.held)
    if used is True and (sight.entity_hidden or sight.entity_known and sight.entity in boat_entities(before.item)):
        return PLACED
    if used is False and sight.entity_known and sight.entity is None and sight.water == tuple(at):
        return ABSENT
    return PARTIAL


# -- embarquement (BAT-03) --------------------------------------------------------------------------------------------

def seat_height(y, level, kind, limits=DEFAULT_BOAT_LIMITS):
    seat = limits.seat_raft if kind == RAFT else limits.seat_boat
    return abs(y - level - seat) <= limits.seat_tolerance


class SeatWatch:
    """Le joueur s'est-il assis ? ``reference`` : position lue avant l'appui ; ``aimed`` : point visé ``(x, z)`` ;
    ``since`` : fin de l'appui, une lecture antérieure ne prouve rien."""

    def __init__(self, reference, aimed, level, kind, since, limits=DEFAULT_BOAT_LIMITS):
        self.reference, self.aimed, self.level, self.kind = reference, aimed, level, kind
        self.since, self.limits = since, limits
        self.kept, self.still, self.moved = [], [], False

    def step(self, reading):
        """Vrai une fois l'embarquement prouvé."""
        limits = self.limits
        if not reading.usable:
            self.kept = []
            return False
        if reading.at <= self.since:
            return False
        position = reading.position
        if math.dist(position, self.reference) <= limits.still_error:
            self.still.append(reading.at)
        else:
            self.moved = True
        if not (seat_height(position[1], self.level, self.kind, limits)
                and math.dist(flat(position), self.aimed) <= limits.board_radius
                and math.dist(position, self.reference) >= limits.min_shift):
            self.kept = []
            return False
        self.kept = [(at, seen) for at, seen in self.kept if abs(seen[1] - position[1]) <= limits.steady_height
                     and math.dist(flat(seen), flat(position)) <= limits.steady_flat]
        self.kept.append((reading.at, position))
        return reading.at - self.kept[0][0] >= limits.spacing

    @property
    def unmoved(self):
        """Prouvé resté à sa place : aucune lecture ne le montre ailleurs, deux lectures espacées l'y montrent."""
        return not self.moved and len(self.still) > 1 and self.still[-1] - self.still[0] >= self.limits.spacing


# -- débarquement (BAT-05) --------------------------------------------------------------------------------------------

def landing(position, side, limits=DEFAULT_BOAT_LIMITS):
    """Place ``(x, z)`` où le jeu dépose un joueur assis qui regarde vers ``side``."""
    return position[0] + side[0] * limits.dismount, position[2] + side[1] * limits.dismount


def dock(shores, position, level, limits=DEFAULT_BOAT_LIMITS):
    """``(berge, lacet)`` de la première berge au ras de l'eau où une descente mène, ou ``None``. Plus haute, le jeu n'y
    dépose pas le joueur ; plus loin, il le laisse debout sur le bateau."""
    for shore in shores:
        side = shore.column[0] - shore.water[0], shore.column[1] - shore.water[2]
        if shore.feet[1] == level + 1 and column_of(landing(position, side, limits)) == shore.column:
            return shore, heading((0.0, 0.0), side)
    return None


def lands_on(shore, position, yaw, limits=DEFAULT_BOAT_LIMITS):
    """Une descente avec ce lacet mène-t-elle sur ``shore`` ? Le jeu écarte le joueur du centre du bateau le long du
    regard, jusqu'au bord d'un carré : un regard oblique garde la distance et glisse seulement de côté."""
    x, z = -math.sin(math.radians(yaw)), math.cos(math.radians(yaw))
    longest = max(abs(x), abs(z))
    return column_of(landing(position, (x / longest, z / longest), limits)) == shore.column


class LeaveWatch:
    """Où est le joueur après ``key.sneak`` ? ``seat`` : position assise lue avant l'appui ; ``shores`` : berges
    connues ; ``wet(colonne)`` : eau de surface vue ; ``since`` : relâchement de la touche. ``seated`` n'est pas une
    issue tant que le temps accordé court : ``last`` la rend à la fin."""

    def __init__(self, seat, level, kind, shores, wet, since, limits=DEFAULT_BOAT_LIMITS):
        self.seat, self.level, self.kind, self.wet = seat, level, kind, wet
        self.feet = {shore.column: shore.feet[1] for shore in shores}
        self.since, self.limits, self.run = since, limits, []

    def where(self, position):
        limits, column, y = self.limits, column_of(position), position[1]
        if seat_height(y, self.level, self.kind, limits) or abs(y - self.seat[1]) <= limits.seat_tolerance:
            return SEATED  # même déplacé : un bateau dérive avec son passager
        if math.dist(position, self.seat) < limits.min_shift:
            return None
        if column in self.feet and abs(y - self.feet[column]) <= limits.still_error:
            return LANDED
        if self.wet(column):
            if abs(y - self.level - limits.float_height - limits.height) <= limits.top_tolerance:
                return ON_BOAT
            if y < self.level + SURFACE:
                return IN_WATER
        return None

    def step(self, reading):
        """``landed``, ``on_boat`` ou ``in_water`` après deux lectures concordantes espacées, sinon ``None``."""
        if not reading.usable or reading.at <= self.since:
            return None
        state = self.where(reading.position)
        if self.run and self.run[-1][1] != state:
            self.run = []
        if state == LANDED:  # posé : immobile, pas seulement de passage à cette hauteur
            self.run = [entry for entry in self.run if math.dist(entry[2], reading.position) <= 0.02]
        elif state == SEATED:  # assis : hauteur stable, un joueur qui coule ne fait que la traverser
            self.run = [entry for entry in self.run
                        if abs(entry[2][1] - reading.position[1]) <= self.limits.steady_height]
        self.run.append((reading.at, state, reading.position))
        return None if state == SEATED else self.last()

    def last(self):
        """État des dernières lectures si elles concordent assez longtemps, sinon ``None``."""
        if not self.run or self.run[-1][0] - self.run[0][0] < self.limits.spacing:
            return None
        return self.run[-1][1]


__all__ = ["ABSENT", "BOAT", "DEFAULT_BOAT_LIMITS", "IN_WATER", "LANDED", "ON_BOAT", "PARTIAL", "PLACED", "RAFT",
           "SEATED", "BoatLimits", "BoatRefused", "BoatSight", "LeaveWatch", "SeatWatch", "SessionBoat",
           "boat_entities", "boat_kind", "dock", "eye_of", "hull_aim", "hull_entry", "in_reach", "landing",
           "lands_on", "one_used", "place_effect", "place_point", "place_refusal", "seat_height"]
