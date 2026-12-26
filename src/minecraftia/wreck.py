"""Épaves et ruines sous-marines : décisions pures (SUB-05, docs/eau-et-bateaux.md, tâche D4). Aucune capture, aucune
entrée : ``wreck_run`` mène le but, ``runtime.screen_wreck`` lit et presse.

- ``recognise`` : une structure n'est reconnue que par des blocs **lus** ; ses critères sont ``WreckLimits`` ;
- ``chest_refusal`` : seul un coffre déclaré par la configuration s'ouvre, règle inchangée ;
- ``ashore``, ``pocket_ways``, ``breath_ways`` : d'où ouvrir un coffre, tête à l'air ou sous respiration aquatique ;
- ``chest_stay`` et ``MenuClock`` : durée maximale annoncée du coffre ouvert sous l'eau, puis temps réel décompté ;
- ``AimAt`` : regard mené vers le coffre, joueur posé au fond, chaque lecture étant jugée par l'appelant.
"""

import math
from dataclasses import dataclass, replace
from functools import partial

from .breath_trip import (
    DEFAULT_TRIP_LIMITS,
    MAX_SIGHTS,
    STAYED,
    Hover,
    Stay,
    far_back,
    find_way,
    hoped_refusal,
    way_doubts,
)
from .cave import DEFAULT_CAVE_LIMITS, cell_refusal, plan_cave, pocket_refusal, travel_time, under
from .effects import DIVE_MARGIN
from .engine import plan_rapids
from .explore import in_radius
from .goals import pick_stacks
from .screen_target import aim_angles, eye_position
from .state import Uncertain
from .swim import DEFAULT_SWIM_LIMITS, SwimRefused, water_path
from .terrain import EMPTY, PROBE_RANGE, SOLID, is_hazard, partial_height, traversed
from .water_map import DRY, WATER, find_banks, in_lava_margin, is_ground

SHIPWRECK, OCEAN_RUIN, ANY = "shipwreck", "ocean_ruin", "any"
STRUCTURES = (ANY, SHIPWRECK, OCEAN_RUIN)
CHEST = "minecraft:chest"
ASHORE, POCKET, BREATH = "ashore", "pocket", "breath"
AIMED, AIM_TIMEOUT = "aimed", "aim_timeout"

# -- Blocs du jeu vanilla qui composent ces structures, écrits **de mémoire** : à qualifier ------
WOODS = ("dark_oak", "oak", "spruce", "birch", "jungle", "acacia", "mangrove", "cherry")
SHIP_PARTS = frozenset({"planks", "stairs", "slab", "trapdoor", "fence", "log", "wood", "door"})
RUIN_IDS = frozenset(f"minecraft:{name}" for name in (
    "stone_bricks", "mossy_stone_bricks", "cracked_stone_bricks", "chiseled_stone_bricks", "stone_brick_stairs",
    "mossy_stone_brick_stairs", "polished_granite", "polished_diorite", "cut_sandstone", "chiseled_sandstone",
    "smooth_sandstone", "sandstone_stairs", "suspicious_sand", "suspicious_gravel"))
MONUMENT_IDS = frozenset(f"minecraft:{name}" for name in (
    "prismarine", "prismarine_bricks", "dark_prismarine", "sea_lantern"))
MARKER_IDS = RUIN_IDS | {f"minecraft:{prefix}{wood}_{part}" for wood in WOODS for part in SHIP_PARTS
                         for prefix in ("", "stripped_")}


@dataclass(frozen=True)
class WreckLimits:
    """Critères de reconnaissance et bornes, toutes **à qualifier** en jeu : aucune n'a été mesurée."""

    min_blocks: int = 6  # blocs lus de la même structure
    min_parts: int = 2  # sortes de blocs différentes (planches et escaliers ; briques et briques fissurées…)
    min_wet: int = 3  # de ces blocs, ceux qui sont près et au-dessous d'une eau vue
    link: int = 4  # blocs : deux blocs plus écartés n'appartiennent pas au même groupe
    wet_side: int = 2  # colonnes autour d'un bloc où chercher cette eau
    wet_height: int = 8  # cases au-dessus de lui où la chercher
    chest_margin: int = 3  # blocs autour de la structure où un coffre lui est attribué
    closer: int = 3  # blocs autour d'un bloc lu où regarder de plus près
    reach: float = 4.2  # blocs, des pieds et de l'œil au centre du coffre (moins que ``interactions.near``)
    max_stands: int = 4  # places examinées près du coffre
    max_homes: int = 6  # surfaces de départ examinées par place
    exit_radius: float = 6.0  # blocs autour de la surface de départ où ressortir d'une poche
    max_nodes: int = 6000  # états par recherche de chemin immergé
    way_seconds: float = 60.0  # s d'aller au plus
    rest: float = 0.02  # blocs : écart au fond d'un joueur posé


DEFAULT_WRECK_LIMITS = WreckLimits()


# -- reconnaissance -----------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Structure:
    """Groupe de blocs lus. ``low`` et ``high`` : coins de sa boîte ; ``parts`` : sortes de blocs ; ``wet`` : blocs
    sous une eau vue."""

    kind: str
    cells: tuple
    parts: tuple
    wet: int

    @property
    def low(self):
        return tuple(min(cell[axis] for cell in self.cells) for axis in range(3))

    @property
    def high(self):
        return tuple(max(cell[axis] for cell in self.cells) for axis in range(3))

    def public(self):
        return {"kind": self.kind, "blocks": len(self.cells), "parts": list(self.parts), "under_water": self.wet,
                "from": list(self.low), "to": list(self.high)}


def part_of(block):
    """``(structure, sorte de bloc)`` d'un identifiant, ou ``None`` : bloc qui n'annonce rien."""
    if block in RUIN_IDS:
        return OCEAN_RUIN, block.partition(":")[2]
    space, _, path = (block or "").partition(":")
    path = path.removeprefix("stripped_")
    if space != "minecraft":
        return None
    for wood in WOODS:
        if path.startswith(wood + "_") and path[len(wood) + 1:] in SHIP_PARTS:
            return SHIPWRECK, path[len(wood) + 1:]
    return None


def _block(terrain, cell):
    """Identifiant du bloc plein **lu** à ``cell``, sans contradiction, ou ``None``."""
    found = terrain.get(cell)
    return found.block if found is not None and found.state == SOLID and not found.contradictions else None


def _under_water(fluids, cell, limits):
    x, y, z = cell
    side = range(-limits.wet_side, limits.wet_side + 1)
    return any(fluids.state((x + dx, y + dy, z + dz)) == WATER
               for dx in side for dz in side for dy in range(limits.wet_height + 1))


def _close(a, b, distance):
    return all(abs(p - q) <= distance for p, q in zip(a, b, strict=True))


def recognise(terrain, fluids, keys, wanted=ANY, limits=DEFAULT_WRECK_LIMITS, *, center=None, radius=None, zone=None):
    """Structures reconnues parmi les cases ``keys`` (lues pendant la recherche), la plus fournie d'abord. ``()`` :
    rien n'est reconnu, et rien n'est supposé. Un groupe près d'un bloc de monument n'est pas une ruine."""
    groups = {}
    for cell in keys:
        found = part_of(_block(terrain, cell))
        if found is None or wanted not in (ANY, found[0]):
            continue
        if center is not None and not in_radius((cell[0], cell[2]), center, radius):
            continue
        if zone is not None and not zone.contains(tuple(value + 0.5 for value in cell)):
            continue
        groups.setdefault(found[0], {})[tuple(cell)] = found[1]
    monument = [cell for cell in keys if _block(terrain, cell) in MONUMENT_IDS]
    out = []
    for kind, parts in sorted(groups.items()):
        left = set(parts)
        while left:
            queue, group = [min(left)], []
            left.discard(queue[0])
            while queue:
                here = queue.pop()
                group.append(here)
                near = {cell for cell in left if _close(cell, here, limits.link)}
                left -= near
                queue.extend(sorted(near))
            names = tuple(sorted({parts[cell] for cell in group}))
            if len(group) < limits.min_blocks or len(names) < limits.min_parts:
                continue
            wet = sum(_under_water(fluids, cell, limits) for cell in group)
            if wet < limits.min_wet or any(_close(cell, other, limits.link) for cell in monument for other in group):
                continue
            out.append(Structure(kind, tuple(sorted(group)), names, wet))
    return tuple(sorted(out, key=lambda structure: (-len(structure.cells), structure.cells)))


def in_reach_of(structure, cell, limits=DEFAULT_WRECK_LIMITS):
    """``cell`` est-elle dans la boîte de la structure, élargie de ``chest_margin`` ?"""
    return all(low - limits.chest_margin <= value <= high + limits.chest_margin
               for value, low, high in zip(cell, structure.low, structure.high, strict=True))


def chests_in(terrain, keys, structure, limits=DEFAULT_WRECK_LIMITS):
    """Coffres **lus** pendant la recherche, dans la structure ou contre elle."""
    return tuple(sorted(tuple(cell) for cell in keys
                        if _block(terrain, cell) == CHEST and in_reach_of(structure, cell, limits)))


def closer_looks(terrain, fluids, keys, position, declared=(), aimed=(), limits=DEFAULT_WRECK_LIMITS, *,
                 most=MAX_SIGHTS):
    """Cases à regarder de ``position`` pour mieux voir une structure à peine entrevue : un balayage ne touche que
    quelques-uns de ses blocs. Les coffres ``declared`` que la recherche n'a pas lus d'abord, puis des cases
    inconnues, écartées entre elles, autour des blocs lus sous l'eau. Rien au-delà de la portée
    de F3, ni derrière un bloc connu."""
    eye = eye_position(position)

    def seen(cell):
        end = tuple(value + 0.5 for value in cell)
        length = math.dist(eye, end)
        if cell in aimed or not 0 < length <= PROBE_RANGE:
            return False
        ray = tuple((b - a) / length for a, b in zip(eye, end, strict=True))
        return not any(other != cell and (known := terrain.get(other)) is not None and known.state == SOLID
                       for other, part in traversed(eye, ray, length) if part >= 0.05)
    out = [chest for chest in sorted(declared) if chest not in keys and seen(chest)][:most]
    marks = [cell for cell in keys if part_of(_block(terrain, cell)) and _under_water(fluids, cell, limits)]
    side = range(-limits.closer, limits.closer + 1)
    rings = {}
    for x, y, z in marks:
        for dx in side:
            for dy in side:
                for dz in side:
                    ring, cell = max(abs(dx), abs(dy), abs(dz)), (x + dx, y + dy, z + dz)
                    rings[cell] = min(ring, rings.get(cell, ring))
    for cell in sorted(rings, key=lambda cell: (rings[cell], cell)):
        if len(out) >= most:
            break
        if terrain.get(cell) is None and seen(cell) and not any(_close(cell, other, 1) for other in out):
            out.append(cell)
    return tuple(out)


def chest_refusal(terrain, chest, declared):
    """Motif qui interdit d'ouvrir ``chest``, ou ``None``. ``declared`` : coffres de la configuration, seule source de
    permission. Un second coffre lu contre lui, non déclaré, est peut-être l'autre moitié d'un coffre double."""
    chest = tuple(chest)
    if chest not in declared:
        return "chest_not_authorized"
    x, y, z = chest
    sides = ((x + 1, y, z), (x - 1, y, z), (x, y, z + 1), (x, y, z - 1))
    if any(_block(terrain, side) == CHEST and side not in declared for side in sides):
        return "chest_partner_not_authorized"
    return None


# -- accès au coffre ----------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Access:
    """D'où ouvrir le coffre. ``stand`` : case des pieds devant lui ; ``home`` : case d'eau de surface du départ et du
    retour ; ``exit`` : surface de la même nappe que ``home`` où ressortir d'une poche ; ``bank`` : berge
    de ``home`` ; ``pocket`` : case d'eau de surface de la poche ; ``need`` : durée d'effet à lire dans l'inventaire
    (mode ``breath``)."""

    mode: str
    stand: tuple
    home: tuple | None = None
    bank: tuple | None = None
    pocket: tuple | None = None
    need: float = 0.0
    exit: tuple | None = None


def clear_view(terrain, fluids, feet, chest):
    """La ligne de l'œil (joueur debout au centre de ``feet``) au centre du coffre ne passe que par des cases connues
    libres. Une case inconnue la ferme : ce qui n'a pas été vu n'est pas supposé ouvert."""
    return view_doubts(terrain, fluids, feet, chest) == ()


def view_doubts(terrain, fluids, feet, chest):
    """Cases inconnues de cette ligne, ou ``None`` si un bloc connu ou douteux la ferme."""
    doubts, eye = [], eye_position((feet[0] + 0.5, float(feet[1]), feet[2] + 0.5))
    end = tuple(value + 0.5 for value in chest)
    length = math.dist(eye, end)
    ray = tuple((b - a) / length for a, b in zip(eye, end, strict=True))
    for cell, part in traversed(eye, ray, length):
        if cell == tuple(chest):
            break
        if part < 0.05:
            continue
        known = terrain.get(cell)
        if known is not None and (known.state != EMPTY or known.contradictions):
            return None
        if known is None and fluids.state(cell) not in (WATER, DRY):
            doubts.append(cell)
    return tuple(doubts)


def stands(chest, limits=DEFAULT_WRECK_LIMITS):
    """Cases des pieds à portée du coffre, les plus proches d'abord."""
    middle, out = tuple(value + 0.5 for value in chest), []
    for dx in range(-4, 5):
        for dz in range(-4, 5):
            for dy in range(-3, 3):
                feet = chest[0] + dx, chest[1] + dy, chest[2] + dz
                place = feet[0] + 0.5, float(feet[1]), feet[2] + 0.5
                far = max(math.dist(place, middle), math.dist(eye_position(place), middle))
                if (dx or dz) and far <= limits.reach:
                    out.append((far, feet))
    return tuple(feet for _, feet in sorted(out))


def dry_stand(terrain, fluids, feet):
    """Le joueur y est-il posé, corps et tête dans des cases prouvées sans fluide, hors de la marge de la lave ?"""
    head = feet[0], feet[1] + 1, feet[2]
    return (terrain.classify(feet) == "walkable" and fluids.state(feet) == DRY and fluids.state(head) == DRY
            and not in_lava_margin(terrain, fluids, (feet, head)))


def ashore(terrain, fluids, chest, limits=DEFAULT_WRECK_LIMITS):
    """Accès tête à l'air, à pied ou après une traversée, ou ``None``. Le trajet lui-même se juge en marchant."""
    for feet in stands(chest, limits):
        if dry_stand(terrain, fluids, feet) and clear_view(terrain, fluids, feet, chest):
            return Access(ASHORE, feet)
    return None


def _banks(terrain, fluids, refusal=None):
    """Berges sans aucun doute dont l'eau permet de plonger debout, une par case d'eau. ``refusal`` : jugement de la
    case des pieds sous leur surface, qui est toujours vue ; par défaut, eau vue ou déduite (D10)."""
    refusal, found = refusal or partial(cell_refusal, terrain, fluids, deduced=True), {}
    for bank in find_banks(terrain, fluids):
        if bank.confirmed and bank.water not in found and refusal(under(bank.water)) is None:
            found[bank.water] = bank
    return tuple(found.values())


def same_sheet(terrain, fluids, water, other):
    """Les deux surfaces se rejoignent-elles à l'air libre, sans plonger ?"""
    return tuple(water) == tuple(other) or not _apart(terrain, fluids, water, other)


def _exit(terrain, fluids, pocket, home, max_seconds, limits, allowed):
    """``(durée, surface)`` du retour le plus court de la poche à la nappe de ``home``, ou ``None``. Ressortir au plus
    près de la poche suffit : le reste se nage à l'air libre."""
    around = [cell for cell in fluids.cells if cell[1] == home[1] and math.dist(cell, home) <= limits.exit_radius
              and pocket_refusal(terrain, fluids, cell, deduced=True) is None]
    best = None
    for water in sorted({*around, home}, key=lambda cell: (math.dist(cell, pocket), cell))[:limits.max_homes]:
        try:
            back = plan_cave(terrain, fluids, pocket, water, max_seconds, allowed=allowed)
        except SwimRefused:
            continue
        found = sum(passage.seconds for passage in back), water
        if (best is None or found < best) and same_sheet(terrain, fluids, water, home):
            best = found
    return best


def _apart(terrain, fluids, water, pocket):
    """Faux sur la même nappe à l'air libre que ``pocket`` : aucun passage immergé à faire."""
    return water[1] != pocket[1] or water_path(
        terrain, fluids, (pocket[0], pocket[2]), (water[0], water[2]), pocket[1]) is None


def _near(banks, place, count):
    return sorted(banks, key=lambda bank: (math.dist(bank.water, place), bank.water))[:count]


def pocket_ways(terrain, fluids, chest, max_seconds, limits=DEFAULT_WRECK_LIMITS, *, allowed=lambda cell: True):
    """Accès par une poche d'air (D3) : une berge **dans** la poche, d'où le coffre se voit, et une surface de départ
    d'où ``plan_cave`` admet l'aller **et** le retour. ``()`` sinon."""
    every, out = _banks(terrain, fluids), []
    for inside in _near(_inner(terrain, fluids, chest, limits), chest, limits.max_stands):
        pocket = inside.water
        for home in _near([bank for bank in every if _apart(terrain, fluids, bank.water, pocket)], pocket,
                          limits.max_homes):
            try:
                there = plan_cave(terrain, fluids, home.water, pocket, max_seconds, allowed=allowed)
            except SwimRefused:
                continue
            back = _exit(terrain, fluids, pocket, home.water, max_seconds, limits, allowed)
            if back is None:
                continue
            seconds = sum(passage.seconds for passage in there) + back[0]
            out.append((seconds, Access(POCKET, inside.feet, home.water, home.feet, pocket, exit=back[1])))
    return tuple(access for _, access in sorted(out, key=lambda entry: (entry[0], entry[1].stand, entry[1].home)))


def from_a_pocket(terrain, fluids, access, chest, limits=DEFAULT_WRECK_LIMITS):
    """La place à pied ``access`` est-elle la berge d'une eau d'où le coffre se voit ? Peut-être celle d'une poche."""
    return any(bank.feet == access.stand for bank in _inner(terrain, fluids, chest, limits))


def _inner(terrain, fluids, chest, limits, refusal=None):
    """Berges de poche d'où le coffre se voit et s'atteint. ``refusal`` : comme ``_banks``."""
    refusal, good = refusal or partial(cell_refusal, terrain, fluids, deduced=True), set(stands(chest, limits))
    return [bank for bank in find_banks(terrain, fluids)
            if bank.confirmed and bank.feet in good and refusal(under(bank.water)) is None
            and dry_stand(terrain, fluids, bank.feet) and clear_view(terrain, fluids, bank.feet, chest)]


def water_doubts(terrain, fluids, chest, tried=(), limits=DEFAULT_WRECK_LIMITS, *, breath=True, pocket=True,
                 allowed=lambda cell: True):
    """Cases à regarder, de la terre ferme, pour connaître un chemin immergé jusqu'au coffre (D10), ``()`` si aucun
    regard n'y peut plus rien. ``tried`` : cases déjà visées ; ``breath``, ``pocket`` : accès que la session offre."""
    refusal, goals = partial(hoped_refusal, terrain, fluids, tried=tried), []
    for feet in stands(chest, limits) if breath else ():
        floor, view = (feet[0], feet[1] - 1, feet[2]), view_doubts(terrain, fluids, feet, chest)
        unseen = terrain.get(floor) is None
        if view is None or refusal(feet) is not None or not (unseen or firm(terrain, floor)):
            continue
        more = (*view, floor) if unseen else view
        if not set(more) & set(tried):
            goals.append((feet, more, None))
        if len(goals) == limits.max_stands:
            break
    if pocket:
        goals += [(under(bank.water), (), bank.water)
                  for bank in _near(_inner(terrain, fluids, chest, limits, refusal), chest, limits.max_stands)]
    homes = _banks(terrain, fluids, refusal) if goals else ()
    for to, more, inside in goals:
        good = [bank for bank in homes if inside is None or _apart(terrain, fluids, bank.water, inside)]
        for home in _near(good, to, limits.max_homes):
            cells = way_doubts(terrain, fluids, home.water, to, tried, limits.way_seconds, limits.max_nodes,
                               allowed=allowed)
            if cells is not None and (cells or more):
                return tuple(dict.fromkeys((*cells, *more)))
    return ()


def firm(terrain, cell):
    """Fond plein, entier et sans danger : le joueur s'y pose et y reste immobile, touches relâchées."""
    block = _block(terrain, cell)
    return bool(block) and is_ground(block) and partial_height(block) is None and not is_hazard(block)


def breath_ways(terrain, fluids, chest, limits=DEFAULT_WRECK_LIMITS, *, allowed=lambda cell: True):
    """Accès immergés (D7) : une case d'eau vue ou déduite (D10) sur un fond ferme, d'où le coffre se voit, et un chemin
    de cette eau depuis une surface vue. ``need`` compte tout ce que D7 comptera. ``()`` sinon."""
    trip, cave, out = DEFAULT_TRIP_LIMITS, DEFAULT_CAVE_LIMITS, []
    immersed = partial(cell_refusal, terrain, fluids, deduced=True)
    feet = [cell for cell in stands(chest, limits)
            if firm(terrain, (cell[0], cell[1] - 1, cell[2])) and immersed(cell) is None
            and allowed(cell) and clear_view(terrain, fluids, cell, chest)][:limits.max_stands]
    homes = _banks(terrain, fluids) if feet else ()
    for to in feet:
        for home in _near(homes, to, limits.max_homes):
            if under(home.water) == to:
                continue
            cells, _ = find_way(terrain, fluids, under(home.water), to, limits.way_seconds, limits.max_nodes,
                                allowed=allowed, refusal=immersed)
            if cells is None:
                continue
            need = (DIVE_MARGIN + trip.ready_seconds + cave.dip / cave.climb + travel_time(cells, worst=True)
                    + CHEST_SECONDS + far_back(cells) + trip.margin_seconds)
            out.append(Access(BREATH, to, home.water, home.feet, need=need))
    return tuple(sorted(out, key=lambda access: (access.need, access.stand, access.home)))


# -- coffre ouvert sous l'eau -------------------------------------------------------------------------------

# Durées maximales de chaque geste, relectures comprises, toutes **à qualifier** : lots mesurés entre 1 et 2,4 s.
AIM, OPEN, READ, TRANSFER, CLOSE = "aim", "open", "read", "transfer", "close"
COSTS = {AIM: 6.0, OPEN: 4.0, READ: 3.0, TRANSFER: 4.0, CLOSE: 3.0}
READS = {AIM: 1, OPEN: 2, READ: 1, TRANSFER: 3, CLOSE: 2}  # lectures complètes que demande chaque geste
MAX_TRANSFERS = 3  # piles au plus par ouverture immergée
CHEST_SECONDS = COSTS[AIM] + COSTS[OPEN] + COSTS[READ] + MAX_TRANSFERS * COSTS[TRANSFER] + COSTS[CLOSE]


def chest_stay():
    """Étape de ``run_breath_trip`` : durée maximale annoncée, dont toute la partie menu ouvert sans relire l'effet."""
    return Stay("chest", CHEST_SECONDS, blind=CHEST_SECONDS - COSTS[AIM])


class MenuClock:
    """Temps réel d'une ouverture. Un geste ne commence que si sa durée maximale, celle des suivants exigés et la
    fermeture tiennent avant la limite annoncée. Un geste ou une lecture plus lents que prévu allongent aussitôt ce
    qu'il faut garder : chaque geste à venir compte alors ses lectures à cette durée."""

    def __init__(self, began, seconds=CHEST_SECONDS):
        self.began, self.limit, self.worst = began, began + seconds, {}

    def note(self, name, seconds):
        self.worst[name] = max(seconds, self.worst.get(name, 0.0))

    def cost(self, name):
        return max(COSTS[name], self.worst.get(name, 0.0), READS[name] * self.worst.get(READ, 0.0))

    def fits(self, now, *names):
        """``names`` puis la fermeture tiennent-ils encore ?"""
        return now + sum(self.cost(name) for name in (*names, CLOSE)) <= self.limit


def plan_loot(config, state, args):
    """Préconditions de ``loot_submerged`` visibles du moteur : celles d'une nage vers la case des pieds ``to``, puis
    celles d'un coffre. ``point`` porte le coffre. L'effet, le chemin et la durée relèvent du backend."""
    reading, chest, to = state.reading, tuple(args["chest"]), tuple(args["to"])
    if chest not in config.chests:
        raise Uncertain("chest_not_authorized : ce coffre n'est pas déclaré dans la configuration de la session.")
    if config.require_day and reading.phase != "jour":
        raise Uncertain("Un coffre ne s'ouvre que de jour dans cette session.")
    if reading.empty_hands is not True:
        raise Uncertain("hands_not_empty : ouvrir un coffre exige les mains vides.")
    if to not in stands(chest):
        raise Uncertain("chest_out_of_reach : le coffre n'est pas à portée de la case des pieds.")
    return replace(plan_rapids(config, reading, "loot_submerged", to), point=chest, item=args["item"],
                   quantity=args["quantity"])


def choose(stacks, need):
    """Piles entières à prendre pour ``need`` objets ; toutes si le coffre n'en a pas assez."""
    picked = pick_stacks(stacks, need)
    return tuple(sorted(stacks, reverse=True)) if picked is None else tuple(picked)


class AimAt(Hover):
    """Mène le regard au centre de ``target``, joueur posé dans sa case. ``turn(lacet, tangage)`` tourne la vue de ces
    degrés et rend l'heure de la fin du mouvement. ``done`` : ``aimed`` seulement sur une lecture postérieure au dernier
    mouvement, joueur au fond ; sinon ``aim_timeout`` après ``seconds``."""

    def __init__(self, cell, air, terrain, now, seconds, target, turn, limits=DEFAULT_CAVE_LIMITS,
                 swim=DEFAULT_SWIM_LIMITS, *, drift=DEFAULT_TRIP_LIMITS.drift, rest=DEFAULT_WRECK_LIMITS.rest):
        super().__init__(cell, air, terrain, now, now + seconds, limits, swim, drift=drift)
        if target is None or not callable(turn):
            raise Uncertain("Visée immergée sans cible ou sans regard.")
        self.target, self.look, self.rest, self.looked = tuple(target), turn, rest, -math.inf

    def _height(self, y, speed, wanted, floor):
        """Aucune touche : le joueur doit **se poser** sur le fond, jugé ferme avant de partir. ``Guide`` tient au
        contraire une hauteur : il prend l'élan d'un joueur qui coule pour une chute sous sa case, et le fait remonter
        sans fin juste au-dessus du fond."""
        return set()

    def step(self, reading, now):
        keys = super().step(reading, now)
        if self.done == STAYED:
            self.done = AIM_TIMEOUT
        if (keys is None or not reading.usable or reading.pitch is None or self.turn is not None or keys
                or reading.at < max(self.looked, self.turned) + self.swim.look_settle):
            return keys
        yaw, pitch = aim_angles(reading.position, self.target, reading.yaw)
        gaps = (yaw - reading.yaw + 180.0) % 360.0 - 180.0, pitch - reading.pitch
        if max(map(abs, gaps)) > self.swim.look_tolerance:
            most = self.swim.max_turn
            self.looked = self.look(*(max(-most, min(most, gap)) for gap in gaps))
        elif abs(reading.position[1] - self.cells[0][1]) <= self.rest:
            return self._end(AIMED)
        return keys


__all__ = ["AIM", "AIMED", "AIM_TIMEOUT", "ANY", "ASHORE", "BREATH", "CHEST", "CHEST_SECONDS", "CLOSE", "COSTS",
           "DEFAULT_WRECK_LIMITS", "MARKER_IDS", "MAX_TRANSFERS", "OCEAN_RUIN", "OPEN", "POCKET", "READ", "SHIPWRECK",
           "STRUCTURES", "TRANSFER", "Access", "AimAt", "MenuClock", "Structure", "WreckLimits", "ashore",
           "breath_ways", "chest_refusal", "chest_stay", "chests_in", "choose", "clear_view", "dry_stand", "firm",
           "in_reach_of", "part_of", "pocket_ways", "recognise", "stands", "water_doubts"]
