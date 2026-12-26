"""Nage de surface : décisions pures (EAU-03, EAU-04, EAU-07, EAU-08 ; docs/eau-et-bateaux.md, tâche A2).

Aucune capture, aucune entrée : ``runtime.screen_swim`` fournit les lectures (``SwimReading``) et tient les touches. Le
module dit :

- si une ligne droite entre deux cases d'eau **vues** est nageable (``line_refusal``) et quel autre trajet reste
  (``water_route``) ;
- quel cap tenir pour qu'une dérive constante **mesurée** (``DriftMeter``) laisse le joueur sur la ligne
  (``compensate``) ;
- à chaque lecture, s'il faut continuer : ``SafetyWatch`` (lisibilité, zone, santé, air, tête), ``SwimMonitor``
  (avance, écart, cap), ``RiseMonitor`` (remontée bornée), ``ExitMonitor`` (sortie, joueur posé) ;
- quelles berges sont connues (``known_banks``), dont celle d'où le joueur est entré.

Toutes les hauteurs viennent de la case d'eau de surface ``level`` : le haut de l'eau est à ``level + 8/9``. Aucune
preuve n'exige une hauteur entière ni l'immobilité dans l'eau, où le joueur monte, descend et dérive sans cesse.
"""

import math
from collections import deque
from dataclasses import dataclass

from .screen_walk import angle_gap, bearing_columns, heading, swept_columns
from .state import Uncertain
from .terrain import PLAYER_HALF_WIDTH, SOLID, STANDING_EYE
from .water_map import (
    DRY,
    LAVA,
    REFUSED,
    SIDES,
    USABLE,
    WATER,
    column_state,
    find_banks,
    in_lava_margin,
    is_ground,
    judge_bank,
    near_lava,
    surface,
)

ARRIVED, HEAD_OUT, NOT_SURFACED = "arrived", "head_out", "not_surfaced"
SURFACE = 8 / 9  # hauteur d'eau d'une source dans sa case (vanilla), à qualifier
HEAD_PROOF = 0.1  # s de lectures concordantes, tête sortie, qui prouvent une remontée (à qualifier)

# Arrêts de sûreté : jamais suivis d'un nouvel essai, seulement de la remontée.
SAFETY = frozenset({"unreadable", "stale", "out_of_zone", "damage", "low_health", "health_unknown", "low_air",
                    "air_unknown", "head_under", NOT_SURFACED})
RETRY = frozenset({"off_course", "heading_lost", "end_missed", "look_unaligned"})  # même but, dérive remesurée
REROUTE = frozenset({"path_blocked", "drift", "timeout"})  # avance insuffisante : autre trajet, puis berge


class SwimRefused(Uncertain):
    """Refus avant toute entrée ; ``code`` : motif stable."""

    def __init__(self, code, message):
        super().__init__(f"{code} : {message}")
        self.code = code


@dataclass(frozen=True)
class SwimLimits:
    """Bornes de la nage, toutes **à qualifier** en jeu : aucune n'a été mesurée."""

    speed: float = 2.3  # blocs/s dans une eau immobile : 2,34 mesurés (1.20.6, solo)
    max_distance: float = 12.0  # longueur d'un tronçon droit
    corridor: float = 0.6  # écart latéral à la ligne
    end_tolerance: float = 0.9  # écart horizontal à l'arrivée, après l'arrêt des touches de déplacement
    glide_seconds: float = 0.2  # avance restante après le relâchement, en secondes de nage
    max_age: float = 0.25  # âge d'une lecture
    blind_max: float = 0.4  # s sans lecture utilisable
    vitals_blind: float = 1.0  # s sans santé ou sans air lus
    low_air: int = 10  # points : seuil du cahier (EAU-06)
    head_under: float = 1.0  # s, tête sous l'eau tolérée une fois la surface atteinte
    head_margin: float = 0.1  # blocs, yeux au-dessus de la surface pour dire la tête sortie
    drift_seconds: float = 1.0  # s de mesure de la dérive, sans touche de déplacement
    drift_window: float = 0.4  # s : fin de cette mesure, une fois l'élan précédent perdu
    min_ground_speed: float = 0.5  # blocs/s le long de la ligne, dérive comprise
    lateral_share: float = 0.9  # part de la vitesse de nage utilisable contre une dérive latérale
    start_delay: float = 0.6  # s avant de juger l'avance
    block_window: float = 0.8  # s
    block_ratio: float = 0.35  # part de l'avance attendue
    aim_tolerance: float = 2.0  # degrés
    heading_tolerance: float = 5.0  # degrés
    max_turns: int = 8  # mouvements de souris pour s'orienter dans l'eau
    max_turn: float = 60.0  # degrés par mouvement
    look_settle: float = 0.05  # s entre un mouvement et la lecture qui le juge
    look_tolerance: float = 1.5  # degrés : observation depuis la surface, où les yeux montent et descendent
    look_turns: int = 4  # mouvements au plus par case regardée
    look_seconds: float = 40.0  # durée d'une observation
    settle: float = 0.4  # s entre l'arrêt des touches de déplacement et la lecture de preuve
    rise_seconds: float = 4.0  # borne de la remontée
    afloat_seconds: float = 20.0  # maintien après une sortie manquée si l'appelant n'a pas dit le temps qui reste
    hold_seconds: float = 30.0  # durée d'un maintien à la surface, renouvelé jusqu'au temps accordé
    max_legs: int = 6  # tronçons au plus par demande
    enter_seconds: float = 3.0
    enter_depth: float = 0.25  # blocs descendus pour dire le joueur entré
    exit_seconds: float = 3.0  # poussée d'un essai de sortie
    land_seconds: float = 1.5
    land_still: float = 0.15  # s de lectures concordantes, joueur posé
    land_inside: float = 0.3  # blocs dans la colonne de la berge avant de relâcher
    exit_tries: int = 3  # essais par berge (cahier)
    max_banks: int = 3
    zone_margin: float = 0.3

    def __post_init__(self):
        if not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in vars(self).values()):
            raise Uncertain("Bornes de nage invalides.")


DEFAULT_SWIM_LIMITS = SwimLimits()


@dataclass(frozen=True)
class SwimReading:
    """Une lecture : position et lacet de F3, santé et air en points (``None`` : non lus)."""

    at: float
    position: tuple | None = None
    yaw: float | None = None
    health: int | None = None
    air: int | None = None
    pitch: float | None = None  # utile à la seule observation depuis la surface

    @property
    def usable(self):
        return self.position is not None and self.yaw is not None


def center(column):
    return column[0] + 0.5, column[1] + 0.5


def column_of(position):
    return math.floor(position[0]), math.floor(position[-1])


def flat(position):
    return position[0], position[-1]


def head_out(position, level, margin=0.0):
    return position[1] + STANDING_EYE >= level + SURFACE + margin


# -- trajets sur l'eau vue --------------------------------------------------------------------------------------------

def surface_level(terrain, fluids, position):
    """Hauteur ``y`` de la case d'eau de surface **vue** dans la colonne du joueur (il a pu couler de quelques blocs),
    ou ``None``. Plusieurs surfaces superposées (D3, poche d'air sous un lac) : la plus haute qu'aucun bloc connu ni
    aucune case sans eau ne sépare du joueur ; à défaut, la plus haute."""
    x, z = column_of(position)
    feet = math.floor(position[1])
    levels = [y for y in range(feet + 5, feet - 3, -1) if surface(terrain, fluids, (x, y, z))[0] == USABLE]

    def parted(level):
        cells = [(x, y, z) for y in range(feet, level + 1)]
        known = [terrain.get(cell) for cell in cells]
        return (any(fluids.state(cell) == DRY for cell in cells)
                or any(cell is not None and cell.state == SOLID and is_ground(cell.block) for cell in known))

    return next((y for y in levels if not parted(y)), levels[0] if levels else None)


def swimmable(terrain, fluids, column, level, hot=None):
    """``hot`` : cases proches d'une lave connue (``lava.lava_reach``), si l'appelant les a déjà : ailleurs, la marge
    n'a rien à refuser et n'est pas recalculée. Elle prenait l'essentiel du choix d'un trajet sur un grand lac
    (mesuré)."""
    cell, above = (column[0], level, column[1]), (column[0], level + 1, column[1])
    return (surface(terrain, fluids, cell)[0] == USABLE
            and (hot is not None and cell not in hot and above not in hot
                 or not in_lava_margin(terrain, fluids, (cell, above))))


def nearest_water(terrain, fluids, position, level, reach=2):
    """Colonne nageable la plus proche du joueur, à moins de ``reach`` cases, ou ``None``."""
    x, z = column_of(position)
    found = [(math.dist(center((x + dx, z + dz)), flat(position)), (x + dx, z + dz))
             for dx in range(-reach, reach + 1) for dz in range(-reach, reach + 1)
             if swimmable(terrain, fluids, (x + dx, z + dz), level)]
    return min(found)[1] if found else None


def line_refusal(terrain, fluids, position, column, level, *, avoid=(), started=False, limits=DEFAULT_SWIM_LIMITS):
    """Motif qui interdit de nager droit de ``position`` au centre de ``column``, ou ``None``. Chaque case de la ligne
    doit être de l'eau de surface vue ; le corps ne doit toucher ni bloc connu, ni lave. ``started`` : joueur déjà en
    route, dont la case peut ne pas avoir été vue."""
    start, end = flat(position), center(column)
    length = math.dist(start, end)
    if length > limits.max_distance:
        return "too_far"
    if length < 1e-6:
        return None
    steps = max(1, math.ceil(length / 0.1))
    line = {(math.floor(start[0] + (end[0] - start[0]) * i / steps),
             math.floor(start[1] + (end[1] - start[1]) * i / steps)) for i in range(steps + 1)}
    here = column_of(position)
    for x, z in sorted(line | swept_columns((start[0], position[1], start[1]), end)):
        cells = [(x, y, z) for y in (level, level + 1, level + 2)]
        if in_lava_margin(terrain, fluids, cells[:2]):
            return "hazard_on_path"
        if (x, z) in avoid and (x, z) != here:
            return "path_blocked"
        known = [terrain.get(cell) for cell in cells]
        if any(cell is not None and cell.state == SOLID and not cell.contradictions for cell in known):
            return "path_blocked"
        if (x, z) in line and not swimmable(terrain, fluids, (x, z), level) and not (started and (x, z) == here):
            return "unseen_on_path"
    return None


def water_path(terrain, fluids, start, goal, level, avoid=()):
    """Plus court chemin de cases d'eau vues, voisines par un côté, de ``start`` à ``goal`` compris, ou ``None``."""
    parent, queue = {start: None}, deque([start])
    while queue:
        here = queue.popleft()
        if here == goal:
            path = [here]
            while parent[path[-1]] is not None:
                path.append(parent[path[-1]])
            return path[::-1]
        for dx, dz in SIDES:
            other = (here[0] + dx, here[1] + dz)
            if other not in parent and other not in avoid and swimmable(terrain, fluids, other, level):
                parent[other] = here
                queue.append(other)
    return None


def water_route(terrain, fluids, position, goal, level, avoid=(), limits=DEFAULT_SWIM_LIMITS):
    """Points de passage (colonnes) d'un trajet par l'eau vue, chaque tronçon étant droit ; ``None`` sans trajet."""
    start = nearest_water(terrain, fluids, position, level)
    path = None if start is None or goal in avoid else water_path(terrain, fluids, start, goal, level, avoid)
    if path is None:
        return None
    route, here, index = [], position, 0
    while True:
        reach = [i for i in range(index, len(path)) if line_refusal(
            terrain, fluids, here, path[i], level, avoid=avoid, started=True, limits=limits) is None]
        if not reach or route and reach[-1] <= index:
            return None
        index = reach[-1]
        route.append(path[index])
        if index == len(path) - 1:
            return route
        x, z = center(path[index])
        here = (x, position[1], z)


def column_ahead(position, end):
    """Première colonne devant le joueur vers ``end`` : celle qu'un arrêt sans avance rend douteuse."""
    here, start = column_of(position), flat(position)
    length = math.dist(start, end) or 1.0
    unit = (end[0] - start[0]) / length, (end[1] - start[1]) / length
    for ahead in (0.55, 0.8, 1.05, 1.5):
        found = column_of((start[0] + unit[0] * ahead, start[1] + unit[1] * ahead))
        if found != here:
            return found
    return here


# -- berges connues ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Shore:
    """Berge utilisable : case d'eau voisine, case des pieds, et ``source`` (``seen`` ou ``entry``)."""

    water: tuple
    feet: tuple
    source: str = "seen"

    @property
    def column(self):
        return self.feet[0], self.feet[2]

    @property
    def water_column(self):
        return self.water[0], self.water[2]


def entry_open(terrain, fluids, shore):
    """La case d'entrée est-elle encore accessible ? Le joueur y était posé, position lue : son sol n'a pas à être
    relu. Tout ce qui la **refuse** depuis (bloc posé, danger, lave, eau couverte) l'écarte."""
    side = shore.column[0] - shore.water[0], shore.column[1] - shore.water[2]
    return (surface(terrain, fluids, shore.water)[0] == USABLE
            and judge_bank(terrain, fluids, shore.water, side).status != REFUSED)


def known_banks(terrain, fluids, position, level, entries=(), avoid=()):
    """Berges **sans aucun doute** et cases d'entrée encore ouvertes, atteignables par l'eau vue : celles au ras de
    l'eau d'abord, puis celles un bloc plus hautes (hauteur franchissable à qualifier), les plus proches en tête."""
    shores = [Shore(bank.water, bank.feet) for bank in find_banks(terrain, fluids)
              if bank.confirmed and bank.water[1] == level]
    shores += [shore for shore in entries if shore.water[1] == level and entry_open(terrain, fluids, shore)]
    return _reachable(terrain, fluids, position, level, shores, avoid)


def exit_banks(terrain, fluids, position, level, entries=(), first=None):
    """Berges à essayer pour sortir. À hauteur égale, après celles de ``known_banks``, viennent celles dont le **seul**
    doute est la case des pieds (herbe dont les étiquettes repoussent la ligne de fluide hors de l'écran) : à essayer
    seulement, la sortie se prouve par le joueur posé. Aucune sans une berge sûre ou une case d'entrée encore
    accessible, qui reste la seule berge de retour. ``first`` : colonne à essayer avant les autres."""
    sure = known_banks(terrain, fluids, position, level, entries)
    if not sure:
        return ()
    doubtful = [Shore(bank.water, bank.feet, "doubtful") for bank in find_banks(terrain, fluids)
                if not bank.confirmed and bank.water[1] == level]
    taken = {shore.column for shore in sure}
    shores = [*sure, *(shore for shore in _reachable(terrain, fluids, position, level, doubtful, ())
                       if shore.column not in taken)]
    return tuple(sorted(shores, key=lambda shore: (  # tri stable : l'ordre de ``known_banks`` est gardé
        shore.column != first, abs(shore.feet[1] - level - 1), shore.source == "doubtful")))


def water_lengths(terrain, fluids, start, goals, level, avoid=()):
    """``{colonne: cases}`` du plus court chemin (``water_path``) vers chacune des ``goals`` atteintes, en **un seul**
    parcours de l'eau vue : un par berge coûtait plus d'une seconde à chaque tronçon d'un grand lac (mesuré)."""
    from .lava import lava_reach  # import tardif : ``lava`` importe ce module

    hot, lengths, queue = lava_reach(fluids), {start: 1}, deque([start])
    left = set(goals) - {start}
    while queue and left:
        here = queue.popleft()
        for dx, dz in SIDES:
            other = (here[0] + dx, here[1] + dz)
            if other not in lengths and other not in avoid and swimmable(terrain, fluids, other, level, hot):
                lengths[other] = lengths[here] + 1
                left.discard(other)
                queue.append(other)
    return {goal: lengths[goal] for goal in goals if goal in lengths}


def _reachable(terrain, fluids, position, level, shores, avoid):
    start = nearest_water(terrain, fluids, position, level)
    lengths = {} if start is None else water_lengths(
        terrain, fluids, start, [shore.water_column for shore in shores], level, avoid)
    found = {}
    for shore in shores:
        if shore.water_column not in lengths:
            continue
        cost = abs(shore.feet[1] - level - 1), lengths[shore.water_column]
        known = found.get(shore.column)
        if known is None or (cost, shore.water) < known[:2]:
            found[shore.column] = (cost, shore.water, shore)
    return tuple(entry[2] for entry in sorted(found.values(), key=lambda entry: (entry[0], entry[1], entry[2].feet)))


def locate(terrain, fluids, position, still, entries=()):
    """``(in_water, berge)`` d'un joueur dont seule la position est relue. ``in_water`` : ``True`` si l'eau est vue
    là où il est ; ``False`` seulement sur une terre ferme prouvée (joueur immobile, posé sur une berge confirmée, une
    case d'entrée encore ouverte, ou un bloc plein connu dont le dessus est prouvé sec) ; ``None`` sinon : une eau non
    vue n'est pas une absence d'eau. ``berge`` : ``Shore`` dont il occupe la colonne à la hauteur des pieds."""
    x, z = column_of(position)
    y, feet = position[1], round(position[1])
    posed = still is True and abs(y - feet) <= 0.05
    if posed:
        shores = [Shore(bank.water, bank.feet) for bank in find_banks(terrain, fluids) if bank.confirmed]
        shores += [shore for shore in entries if entry_open(terrain, fluids, shore)]
        for shore in shores:
            if shore.feet == (x, feet, z):
                return False, shore
    level = surface_level(terrain, fluids, position)
    if posed and ledge(terrain, fluids, position) is not None and (level is None or feet == level + 1):
        return False, None  # au-dessus d'une eau vue, mais porté par le bloc voisin : la nage n'est jamais immobile
    body = {fluids.state((x, math.floor(height), z)) for height in (y, y + STANDING_EYE)}
    if WATER in body or level is not None and y <= level + SURFACE + 0.6:
        return True, None
    ground = terrain.get((x, feet - 1, z))
    if (posed and ground is not None and ground.state == SOLID and not ground.contradictions
            and is_ground(ground.block) and fluids.state((x, feet, z)) == DRY):
        return False, None
    return None, None


def ledge(terrain, fluids, position):
    """Colonne ``(x, z)`` du bloc qui porte un joueur retenu au bord (accroupi, le centre du corps passe au-dessus du
    vide, d'eau ou de lave), ou ``None`` : son propre sol le porte, est inconnu, ou aucun bloc plein connu n'est sous
    lui."""
    x, z = column_of(position)
    feet = round(position[1])
    if abs(position[1] - feet) > 0.002 or column_state(terrain, fluids, (x, feet, z)) not in ("hole", WATER, LAVA):
        return None

    def solid(column):
        ground = terrain.get((column[0], feet - 1, column[1]))
        return (ground is not None and ground.state == SOLID and not ground.contradictions
                and (ground.block is None or is_ground(ground.block))  # sans identifiant : prouvé en marchant dessus
                and column_state(terrain, fluids, (column[0], feet, column[1])) == "walkable")
    return min((column for column in bearing_columns(position) if solid(column)),
               key=lambda column: math.dist(center(column), flat(position)), default=None)


def off_water(fluids, level, position):
    """La lecture montre-t-elle le joueur hors de l'eau, dans une colonne qui n'est pas de l'eau vue ? Au-dessus de la
    surface, ou dans une case prouvée sèche. Ce n'est pas une preuve de terre ferme : ``locate`` la donne."""
    x, z = column_of(position)
    return fluids.state((x, level, z)) != WATER and (
        position[1] > level + SURFACE or fluids.state((x, math.floor(position[1]), z)) == DRY)


def ground_hazard(terrain, fluids, position):
    """Danger connu là où le joueur est posé : ``lava_near``, ``bank_hazard`` ou ``None``. Mêmes règles que les berges
    (``water_map.judge_bank``)."""
    x, z = column_of(position)
    feet = math.floor(position[1] + 0.05)
    if near_lava(fluids, (x, feet, z)) or near_lava(fluids, (x, feet - 1, z)):
        return "lava_near"
    return "bank_hazard" if terrain.classify((x, feet, z)) == "hazard" else None


def rests(seen, reading, limits=DEFAULT_SWIM_LIMITS):
    """Ajoute une lecture à ``seen`` (vidée dès que le joueur bouge) ; vrai après ``land_still`` s au même endroit."""
    seen[:] = [entry for entry in seen if math.dist(entry[1], reading.position) <= 0.02]
    seen.append((reading.at, reading.position))
    return reading.at - seen[0][0] >= limits.land_still


# -- dérive -----------------------------------------------------------------------------------------------------------

class DriftMeter:
    """Dérive ``(x, z)`` en blocs/s : déplacement sur la fin de la mesure, sans touche de déplacement."""

    def __init__(self, limits=DEFAULT_SWIM_LIMITS):
        self.limits, self.seen = limits, []

    def add(self, reading):
        self.seen.append((reading.at, flat(reading.position)))

    def value(self):
        last = self.seen[-1] if self.seen else (0.0, (0.0, 0.0))
        window = [entry for entry in self.seen if entry[0] >= last[0] - self.limits.drift_window]
        seconds = last[0] - window[0][0] if window else 0.0
        if seconds < self.limits.drift_window / 2:
            return None
        return tuple((last[1][axis] - window[0][1][axis]) / seconds for axis in (0, 1))


def compensate(start, end, drift, limits=DEFAULT_SWIM_LIMITS):
    """``(lacet, vitesse au fond)`` pour rester sur la ligne malgré ``drift`` ; ``None`` si la nage ne peut pas la
    compenser ou n'avancerait pas assez."""
    length = math.dist(start, end)
    if length < 1e-6:
        return None
    ux, uz = (end[0] - start[0]) / length, (end[1] - start[1]) / length
    along = drift[0] * ux + drift[1] * uz
    side = drift[0] - along * ux, drift[1] - along * uz
    lateral = math.hypot(*side)
    if lateral > limits.lateral_share * limits.speed:
        return None
    own = math.sqrt(limits.speed ** 2 - lateral ** 2)
    if own + along < limits.min_ground_speed:
        return None
    return heading((0.0, 0.0), (own * ux - side[0], own * uz - side[1])), own + along


# -- surveillance -----------------------------------------------------------------------------------------------------

class SafetyWatch:
    """Contrôles communs à toute la demande : ``None`` ou un motif de ``SAFETY``."""

    def __init__(self, now, *, zone_ok, min_health, limits=DEFAULT_SWIM_LIMITS, hurt_ok=False):
        self.zone_ok, self.min_health, self.limits = zone_ok, min_health, limits
        self.hurt_ok = hurt_ok  # coups admis (gardiens d'un monument) : seul le seuil de santé arrête
        self.seen_at = self.health_at = self.air_at = now
        self.health = self.level = self.under_since = None

    def surfaced(self, level):
        """La tête est sortie : désormais elle doit le rester."""
        self.level, self.under_since = level, None

    def step(self, reading, now):
        limits = self.limits
        if not reading.usable:
            return "unreadable" if now - self.seen_at > limits.blind_max else None
        if now - reading.at > limits.max_age:
            return "stale"
        self.seen_at = reading.at
        if not self.zone_ok(reading.position):
            return "out_of_zone"
        if reading.health is not None:
            hurt = self.health is not None and reading.health < self.health
            self.health, self.health_at = reading.health, reading.at
            if hurt and not self.hurt_ok:
                return "damage"
            if reading.health < self.min_health:
                return "low_health"
        elif now - self.health_at > limits.vitals_blind:
            return "health_unknown"
        if reading.air is not None:
            self.air_at = reading.at
            if reading.air <= limits.low_air:
                return "low_air"
        elif now - self.air_at > limits.vitals_blind:
            return "air_unknown"
        if self.level is not None:
            if head_out(reading.position, self.level):
                self.under_since = None
            elif self.under_since is None:
                self.under_since = reading.at
            elif reading.at - self.under_since > limits.head_under:
                return "head_under"
        return None


class RiseMonitor:
    """Remontée bornée (saut tenu, aucune touche de déplacement) : ``None``, ``head_out``, ``unreadable`` ou
    ``not_surfaced``. ``final`` : lecture postérieure à ``settle`` s qui montre la tête sortie. Des lectures
    inutilisables ne l'interrompent pas : seule sa durée la borne."""

    def __init__(self, started_at, level, limits=DEFAULT_SWIM_LIMITS, settle=0.0):
        self.started_at, self.level, self.limits, self.settle = started_at, level, limits, settle
        self.out_since = self.final = None

    def step(self, reading, now):
        limits = self.limits
        if reading.usable and now - reading.at <= limits.max_age:
            if not head_out(reading.position, self.level, limits.head_margin):
                self.out_since = None
            elif self.out_since is None:
                self.out_since = reading.at
            elif reading.at - self.out_since >= HEAD_PROOF and reading.at - self.started_at >= self.settle:
                self.final = reading
                return HEAD_OUT
        if now - self.started_at > limits.rise_seconds:
            return NOT_SURFACED if reading.usable else "unreadable"
        return None


class SwimMonitor:
    """Avance, écart latéral et cap d'un tronçon : ``None``, ``arrived`` ou un motif de relance."""

    def __init__(self, start, end, yaw, ground, started_at, limits=DEFAULT_SWIM_LIMITS):
        self.start, self.end, self.yaw, self.ground = start, end, yaw, ground
        self.started_at, self.limits = started_at, limits
        self.length = math.dist(start, end)
        self.budget = 1.0 + limits.start_delay + 1.6 * self.length / ground
        self.history = []

    def along(self, position):
        ux, uz = (self.end[0] - self.start[0]) / self.length, (self.end[1] - self.start[1]) / self.length
        dx, dz = position[0] - self.start[0], position[-1] - self.start[1]
        return dx * ux + dz * uz, abs(dx * uz - dz * ux)

    def step(self, reading, now):
        limits = self.limits
        if now - self.started_at > self.budget:
            return "timeout"
        if not reading.usable:
            return None  # ``SafetyWatch`` borne les lectures inutilisables
        progress, lateral = self.along(reading.position)
        if progress >= self.length - limits.glide_seconds * self.ground:
            return ARRIVED
        if lateral > limits.corridor:
            return "off_course"
        if angle_gap(reading.yaw, self.yaw) > limits.heading_tolerance:
            return "heading_lost"
        self.history.append((reading.at, progress))
        if reading.at - self.started_at > limits.start_delay + limits.block_window:
            first = next(entry for entry in self.history if entry[0] >= reading.at - limits.block_window)
            if progress - first[1] < limits.block_ratio * self.ground * limits.block_window:
                return "path_blocked"
        return None


class ExitMonitor:
    """Sortie vers ``shore`` : poussée (``push``) jusqu'à la hauteur et dans la colonne attendues, puis, toutes touches
    relâchées, joueur **posé** (``land``). ``stray`` : joueur lu hors de l'eau sur une **autre** colonne ; ``land`` rend
    alors ``aside`` une fois le joueur immobile, et l'appelant juge où il est. ``fluids`` : carte des fluides, sans
    laquelle aucune autre colonne n'est reconnue."""

    def __init__(self, shore, started_at, limits=DEFAULT_SWIM_LIMITS, fluids=None):
        self.shore, self.started_at, self.limits, self.fluids = shore, started_at, limits, fluids
        self.released_at, self.landed, self.over, self.aside = None, [], False, False

    def stray(self, reading, now):
        """Vrai une seule fois, à la première lecture hors de l'eau sur une autre colonne : tout relâcher aussitôt."""
        if (self.aside or self.fluids is None or not reading.usable or column_of(reading.position) == self.shore.column
                or not off_water(self.fluids, self.shore.water[1], reading.position)):
            return False
        self.aside, self.released_at, self.landed = True, now, []
        return True

    def push(self, reading, now):
        limits, (x, z) = self.limits, self.shore.column
        if reading.usable:
            px, py, pz = reading.position
            side = x - self.shore.water[0], z - self.shore.water[2]
            edge = max(x, self.shore.water[0]), max(z, self.shore.water[2])
            inside = (px - edge[0]) * side[0] + (pz - edge[1]) * side[1]
            across = pz - z if side[0] else px - x
            if py >= self.shore.feet[1] and inside > 0.02 - PLAYER_HALF_WIDTH:
                self.over = True  # au-dessus du bord : garder le saut ferait rebondir au-delà de la berge
            if py >= self.shore.feet[1] - 0.05 and inside >= limits.land_inside and -0.3 <= across <= 1.3:
                self.released_at = now
                return "up"
        return "exit_missed" if now - self.started_at > limits.exit_seconds else None

    def land(self, reading, now):
        limits, feet = self.limits, self.shore.feet
        if reading.usable and self.aside:
            if not off_water(self.fluids, self.shore.water[1], reading.position):
                return "exit_missed"  # retombé dans l'eau
            if rests(self.landed, reading, limits):
                return "aside"
        elif reading.usable:
            near = math.dist(flat(reading.position), center(self.shore.column)) <= 1.5
            if near and abs(reading.position[1] - feet[1]) <= 0.05:
                if rests(self.landed, reading, limits):
                    return "landed"
            else:
                self.landed = []
                if reading.position[1] < feet[1] - 0.6:
                    return "exit_missed"
        return "exit_missed" if now - self.released_at > limits.land_seconds else None


__all__ = ["ARRIVED", "DEFAULT_SWIM_LIMITS", "HEAD_OUT", "NOT_SURFACED", "REROUTE", "RETRY", "SAFETY", "SURFACE",
           "DriftMeter", "ExitMonitor", "RiseMonitor", "SafetyWatch", "Shore", "SwimLimits", "SwimMonitor",
           "SwimReading", "SwimRefused", "center", "column_ahead", "column_of", "compensate", "entry_open",
           "exit_banks", "ground_hazard", "head_out", "off_water", "rests",
           "known_banks", "line_refusal", "nearest_water", "surface_level", "swimmable", "water_path", "water_route"]
