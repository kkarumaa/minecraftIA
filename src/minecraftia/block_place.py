"""Poser un bloc (``place_block``, chantier « agir sur le monde » lot 4, simulation seulement).

Logique pure, sans Windows ni entrée réelle (le module n'importe jamais ``runtime/``). Spécification :
``docs/monde-poser.md`` (décisions P1 à P10). La face visée n'est pas donnée par F3 : elle est **calculée** par le
rayon du regard (position et angles lus) contre la boîte du bloc d'appui (``ray_entry``) : le cube unité pour un bloc
plein, les boîtes de sélection réelles (``block_shapes``, d'après les propriétés d'état lues dans F3) pour un appui de
forme partielle connue (QP2b : ``ray_hit``, boîte touchée la plus proche).

Déroulé de ``place_block`` : contrôles statiques (``check_place``), choix des appuis (``support_candidates``), visée du
centre de la face voulue avec une preuve géométrique de la face, nouvelle vérification de l'objet tenu, **une seule**
impulsion d'utilisation (``press_use``), puis preuve par des lectures distinctes (bloc visé = cible, identifiant, baisse
de la quantité tenue). Une pose dont l'effet n'est pas prouvé lève ``PlaceUncertain`` : aucune seconde pose.

Conventions : lacet 0 vers +Z, 90 vers -X ; tangage positif vers le bas ; direction du regard
``(-sin(lacet) cos(tangage), -sin(tangage), cos(lacet) cos(tangage))`` (comme ``screen_target``).

Carte du terrain injectée (``terrain``) : tout objet dont ``get((x, y, z))`` rend ``None`` (case inconnue) ou un objet à
``state`` (``"solid"`` ou ``"empty"``) et ``block`` (identifiant ou ``None``), comme ``terrain.TerrainMap``. Un objet
qui fournit en plus ``is_fluid((x, y, z))`` permet de déclarer une case fluide (la carte vanilla traite l'eau
comme vide :
le bloc visé de F3 la traverse) ; sinon une case dont ``block`` est un fluide connu est fluide.
"""

import json
import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import block_shapes
from .block_shapes import CUBE
from .navigation import POSITION_ERROR
from .screen_input import InputRefused
from .screen_target import EYE_HEIGHT, PITCH_LIMIT
from .screen_walk import SNEAK_EYE
from .state import Uncertain, vector

# --------------------------------------------------------------------------------------------------------------------
# Géométrie
# --------------------------------------------------------------------------------------------------------------------

FACES = {"down": (0, -1, 0), "up": (0, 1, 0), "north": (0, 0, -1), "south": (0, 0, 1), "west": (-1, 0, 0),
         "east": (1, 0, 0)}
OPPOSITE = {"down": "up", "up": "down", "north": "south", "south": "north", "west": "east", "east": "west"}
SIDES = ("north", "south", "west", "east")
PLAYER_HALF_WIDTH = 0.3
PLAYER_HEIGHT = 1.8
FLUIDS = frozenset({"minecraft:water", "minecraft:lava"})


def neighbor(block, face):
    """Case voisine de ``block`` par la face ``face``."""
    dx, dy, dz = FACES[face]
    return block[0] + dx, block[1] + dy, block[2] + dz


def face_toward(support, target):
    """Face de ``support`` tournée vers ``target`` (``None`` si les deux cases ne sont pas voisines par une face)."""
    delta = tuple(t - s for t, s in zip(target, support, strict=True))
    for name, vec in FACES.items():
        if delta == vec:
            return name
    return None


def face_aim_point(support, face, inset=0.0, box=None):
    """Centre de la face ``face`` de ``support``, déplacé de ``inset`` vers l'intérieur du bloc. ``box`` : boîte de
    sélection ``(x0, y0, z0, x1, y1, z1)`` relative à la case (``block_shapes``), dont on vise la face ; ``None`` :
    cube unité."""
    if box is None:
        return tuple(c + 0.5 + n * (0.5 - inset) for c, n in zip(support, FACES[face], strict=True))
    out = []
    for axis, (c, n) in enumerate(zip(support, FACES[face], strict=True)):
        low, high = box[axis], box[axis + 3]
        out.append(c + (high if n > 0 else low) - n * inset if n else c + (low + high) / 2)
    return tuple(out)


def direction(yaw, pitch):
    """Vecteur unitaire du regard."""
    y, p = math.radians(yaw), math.radians(pitch)
    return -math.sin(y) * math.cos(p), -math.sin(p), math.cos(y) * math.cos(p)


def _slab(eye, d, low, high):
    """``(t, axe)`` d'entrée du rayon dans la boîte ``[low, high]`` (méthode des dalles), ou ``None`` (pas de
    traversée, ou œil dans la boîte)."""
    t_near, t_far, axis_in = -math.inf, math.inf, None
    for axis in range(3):
        if abs(d[axis]) < 1e-12:
            if not low[axis] <= eye[axis] <= high[axis]:
                return None
            continue
        t1, t2 = (low[axis] - eye[axis]) / d[axis], (high[axis] - eye[axis]) / d[axis]
        near, far = min(t1, t2), max(t1, t2)
        if near > t_near:
            t_near, axis_in = near, axis
        t_far = min(t_far, far)
    if axis_in is None or t_near > t_far or t_near < 0.0:
        return None
    return t_near, axis_in


def ray_hit(eye, yaw, pitch, block, boxes=None):
    """Première boîte de ``boxes`` (boîtes de sélection relatives à la case ``block``, ``block_shapes`` ; ``None`` :
    cube unité) touchée par le rayon du regard : ``(face, point, edge_distance, index)``, ou ``None``. ``face`` est la
    face **de cette boîte** par laquelle le rayon entre (sa normale est la direction du ``BlockHitResult`` du jeu, et la
    case posée est ``block`` + cette normale) ; ``edge_distance`` : distance du point d'entrée à la plus proche arête de
    cette face ; ``index`` : rang de la boîte. L'œil dans une boîte ne donne rien pour elle."""
    d = direction(yaw, pitch)
    best = None
    for index, shape in enumerate(boxes or CUBE):
        low = tuple(c + shape[a] for a, c in enumerate(block))
        high = tuple(c + shape[a + 3] for a, c in enumerate(block))
        found = _slab(eye, d, low, high)
        if found is not None and (best is None or found[0] < best[0]):
            best = (found[0], found[1], low, high, index)
    if best is None:
        return None
    t_near, axis_in, low, high, index = best
    point = tuple(e + c * t_near for e, c in zip(eye, d, strict=True))
    face = (("west", "east"), ("down", "up"), ("north", "south"))[axis_in][0 if d[axis_in] > 0 else 1]
    edge = min(min(point[a] - low[a], high[a] - point[a]) for a in range(3) if a != axis_in)
    return face, point, max(edge, 0.0), index


def ray_entry(eye, yaw, pitch, block, boxes=None):
    """Entrée du rayon du regard dans le cube unité ``block`` (méthode des dalles) : ``(face, point, edge_distance)``,
    ou ``None`` si le rayon (demi-droite) ne le traverse pas ou si l'œil est dans le bloc. ``face`` est la face du
    bloc par laquelle le rayon entre ; ``edge_distance`` : distance du point d'entrée à la plus proche arête de cette
    face. ``boxes`` : boîtes de sélection d'une forme partielle (``ray_hit``) au lieu du cube unité."""
    hit = ray_hit(eye, yaw, pitch, block, boxes)
    return None if hit is None else hit[:3]


def aim_box(boxes, face):
    """Rang de la boîte de ``boxes`` (``None`` : cube unité) dont on vise la face ``face`` : la plus avancée dans la
    direction de la normale (face extérieure de la forme), à égalité celle dont la face est la plus grande."""
    normal = FACES[face]
    axis = next(a for a in range(3) if normal[a])
    others = [a for a in range(3) if a != axis]

    def key(item):
        shape = item[1]
        reach = shape[axis + 3] if normal[axis] > 0 else -shape[axis]
        area = (shape[others[0] + 3] - shape[others[0]]) * (shape[others[1] + 3] - shape[others[1]])
        return reach, area
    return max(enumerate(boxes or CUBE), key=key)[0]


def cells_on_segment(start, end, limit=64):
    """Cases traversées par le segment ``start`` -> ``end`` (parcours de grille, dans l'ordre), au plus ``limit``."""
    cell = [math.floor(c) for c in start]
    last = [math.floor(c) for c in end]
    delta = [b - a for a, b in zip(start, end, strict=True)]
    step, t_max, t_delta = [0, 0, 0], [math.inf] * 3, [math.inf] * 3
    for axis in range(3):
        if delta[axis] > 0:
            step[axis], t_max[axis], t_delta[axis] = 1, (cell[axis] + 1 - start[axis]) / delta[axis], 1 / delta[axis]
        elif delta[axis] < 0:
            step[axis], t_max[axis], t_delta[axis] = -1, (start[axis] - cell[axis]) / -delta[axis], -1 / delta[axis]
    out = [tuple(cell)]
    while cell != last and len(out) < limit:
        axis = min(range(3), key=lambda a: t_max[a])
        if t_max[axis] > 1.0:
            break
        cell[axis] += step[axis]
        t_max[axis] += t_delta[axis]
        out.append(tuple(cell))
    return out


def angles_to(eye, point, yaw=None):
    """``(lacet, tangage)`` en degrés de ``eye`` à ``point``. Le lacet est indéterminé à la verticale : ``yaw`` (le
    lacet actuel) est alors conservé."""
    dx, dy, dz = point[0] - eye[0], point[1] - eye[1], point[2] - eye[2]
    horizontal = math.hypot(dx, dz)
    aimed = yaw if horizontal < 1e-3 and yaw is not None else math.degrees(math.atan2(-dx, dz))
    return (aimed + 180.0) % 360.0 - 180.0, -math.degrees(math.atan2(dy, horizontal))


def _angle_difference(a, b):
    return (a - b + 180.0) % 360.0 - 180.0


# --------------------------------------------------------------------------------------------------------------------
# Blocs : familles non pleines ou interactives, gravité, objets dont le bloc posé a un autre identifiant
# --------------------------------------------------------------------------------------------------------------------

# Motifs sur le chemin de l'identifiant (``minecraft:oak_stairs`` -> ``oak_stairs``). Un « jeton » est un segment du
# chemin entre deux ``_`` ; un suffixe est la fin du chemin. Choix prudent : en cas de doute, pas d'appui.
NON_SUPPORT_SUFFIXES = (
    "_slab", "_stairs", "_fence", "_fence_gate", "_wall", "_pane", "_door", "_trapdoor", "_carpet", "_button",
    "_pressure_plate", "_sign", "_hanging_sign", "_banner", "_bed", "_head", "_skull", "_table", "_coral", "_bud",
    "_sapling", "_mushroom", "_roots", "_vine", "_vines", "_cluster", "_fan", "_torch",
    "_lantern", "_candle", "_candle_cake", "_cauldron", "_campfire", "_rail", "_chest", "_box", "_shulker_box",
    "_furnace", "_bars", "_plant", "_flower", "_tulip", "_orchid", "_bush", "_grass", "_fern", "_pot", "_egg",
    "_sprouts", "_berries")
NON_SUPPORT_TOKENS = frozenset({
    "torch", "rail", "chest", "barrel", "crafting", "furnace", "smoker", "anvil", "table", "lever", "flower", "sapling",
    "grass", "fern", "snow", "ladder", "vine", "vines", "lantern", "candle", "head", "skull", "hopper", "dispenser",
    "dropper", "beacon", "brewing", "cauldron", "lectern", "loom", "grindstone", "stonecutter", "bell", "jukebox",
    "note", "repeater", "comparator", "daylight", "farmland", "path", "cake", "scaffolding", "campfire", "bars",
    "chain", "rod", "water", "lava", "air", "piston", "sign", "banner", "bed", "door", "trapdoor", "fence", "wall",
    "pane", "carpet", "button", "pressure", "slab", "stairs", "potted", "pot", "kelp", "seagrass", "cactus", "bamboo",
    "composter", "spawner", "portal", "command", "structure", "jigsaw", "barrier", "tripwire",
    "redstone", "dripleaf", "lichen", "lily", "sprouts", "mushroom", "wart", "crops", "wheat", "carrots", "potatoes",
    "beetroots", "cocoa", "berry", "berries", "pickle", "conduit", "frogspawn", "spore", "blossom", "azalea", "bush",
    "sunflower", "lilac", "peony", "rose", "dandelion", "poppy", "tulip", "orchid", "allium", "cornflower",
    "torchflower", "pitcher", "crafter", "decorated", "respawn", "vault", "trial", "enchanting", "smithing",
    "fletching", "cartography", "shulker", "coral", "fan", "dragon", "gateway", "frame", "egg"})
# Cubes pleins dont le chemin contient pourtant un jeton ou un suffixe de famille non pleine : appuis valables.
SUPPORT_EXCEPTIONS = frozenset({
    "minecraft:snow_block", "minecraft:mud", "minecraft:moss_block", "minecraft:grass_block", "minecraft:sculk",
    "minecraft:mushroom_stem", "minecraft:red_mushroom_block", "minecraft:brown_mushroom_block",
    "minecraft:crimson_stem", "minecraft:warped_stem", "minecraft:stripped_crimson_stem",
    "minecraft:stripped_warped_stem", "minecraft:crimson_hyphae", "minecraft:warped_hyphae",
    "minecraft:azalea_leaves", "minecraft:flowering_azalea_leaves", "minecraft:redstone_block",
    "minecraft:redstone_lamp", "minecraft:redstone_ore", "minecraft:deepslate_redstone_ore",
    "minecraft:dried_kelp_block", "minecraft:bamboo_block", "minecraft:stripped_bamboo_block",
    "minecraft:bamboo_planks", "minecraft:bamboo_mosaic", "minecraft:jack_o_lantern", "minecraft:sea_lantern",
    "minecraft:nether_wart_block", "minecraft:warped_wart_block", "minecraft:bookshelf", "minecraft:lodestone",
    "minecraft:target", "minecraft:crying_obsidian"})
# Identifiants entiers non pleins ou interactifs, sans jeton commode.
NON_SUPPORT_EXACT = frozenset({
    "minecraft:chiseled_bookshelf", "minecraft:end_portal_frame", "minecraft:ender_chest", "minecraft:dragon_egg",
    "minecraft:sea_pickle", "minecraft:sweet_berry_bush", "minecraft:dead_bush", "minecraft:nether_sprouts",
    "minecraft:pointed_dripstone", "minecraft:amethyst_cluster", "minecraft:sculk_vein", "minecraft:glow_lichen",
    "minecraft:hanging_roots", "minecraft:spore_blossom", "minecraft:big_dripleaf", "minecraft:small_dripleaf",
    "minecraft:chorus_plant", "minecraft:chorus_flower", "minecraft:bubble_column", "minecraft:sculk_sensor",
    "minecraft:sculk_shrieker", "minecraft:sculk_catalyst", "minecraft:lightning_rod", "minecraft:end_rod",
    "minecraft:dirt_path", "minecraft:grass_path", "minecraft:short_grass", "minecraft:tall_grass",
    "minecraft:large_fern", "minecraft:fern", "minecraft:seagrass", "minecraft:tall_seagrass", "minecraft:kelp",
    "minecraft:kelp_plant", "minecraft:sugar_cane", "minecraft:lily_pad", "minecraft:cave_air", "minecraft:void_air",
    "minecraft:moving_piston", "minecraft:red_mushroom", "minecraft:brown_mushroom", "minecraft:nether_wart",
    "minecraft:fire", "minecraft:soul_fire", "minecraft:cobweb", "minecraft:structure_void", "minecraft:iron_bars",
    "minecraft:chain", "minecraft:glow_berries", "minecraft:cave_vines", "minecraft:twisting_vines",
    "minecraft:weeping_vines", "minecraft:snow", "minecraft:bell", "minecraft:conduit", "minecraft:turtle_egg",
    "minecraft:sniffer_egg", "minecraft:frogspawn", "minecraft:decorated_pot", "minecraft:light",
    "minecraft:pumpkin_stem", "minecraft:melon_stem",
    "minecraft:attached_pumpkin_stem", "minecraft:attached_melon_stem"})
DOUBLE_BLOCK_TOKENS = frozenset({"door", "bed", "tall", "sunflower", "lilac", "peony", "pitcher", "large"})

GRAVITY_SUFFIXES = ("_concrete_powder", "anvil")
GRAVITY_EXACT = frozenset({"minecraft:sand", "minecraft:red_sand", "minecraft:gravel", "minecraft:dragon_egg",
                           "minecraft:pointed_dripstone", "minecraft:scaffolding", "minecraft:suspicious_sand",
                           "minecraft:suspicious_gravel"})

# Objets dont le bloc posé n'a pas le même identifiant (ou qui ne posent aucun bloc plein) : refus
# ``item_block_mismatch``. Liste non exhaustive : un objet absent de la liste dont le bloc posé diffère est repéré
# par la preuve (identifiant lu différent de l'objet : ``place_unproven``).
ITEM_BLOCK_MISMATCH = frozenset({
    "minecraft:wheat_seeds", "minecraft:beetroot_seeds", "minecraft:melon_seeds", "minecraft:pumpkin_seeds",
    "minecraft:torchflower_seeds", "minecraft:pitcher_pod", "minecraft:redstone", "minecraft:string",
    "minecraft:carrot", "minecraft:potato", "minecraft:beetroot", "minecraft:glow_berries", "minecraft:sweet_berries",
    "minecraft:cocoa_beans", "minecraft:flint_and_steel", "minecraft:fire_charge", "minecraft:lead",
    "minecraft:ender_eye", "minecraft:water_bucket", "minecraft:lava_bucket", "minecraft:powder_snow_bucket",
    "minecraft:bucket", "minecraft:glass_bottle", "minecraft:armor_stand", "minecraft:item_frame",
    "minecraft:glow_item_frame", "minecraft:painting", "minecraft:oak_boat", "minecraft:minecart",
    "minecraft:bone_meal", "minecraft:apple", "minecraft:stick", "minecraft:air"})
ITEM_MISMATCH_SUFFIXES = ("_bucket", "_seeds", "_spawn_egg", "_boat", "_minecart", "_banner_pattern", "_sign",
                          "_hanging_sign", "_banner", "_bed", "_door")


def _path(block_id):
    return block_id.split(":", 1)[-1]


def _non_support_family(block_id):
    if block_id in SUPPORT_EXCEPTIONS:
        return False
    if block_id in NON_SUPPORT_EXACT:
        return True
    path = _path(block_id)
    if path.endswith("_coral_block"):
        return False
    if path.endswith(NON_SUPPORT_SUFFIXES):
        return True
    return any(token in NON_SUPPORT_TOKENS for token in path.split("_"))


def support_admissible(block_id, permission=None):
    """Un bloc est un appui admissible s'il est dans ``permission.supports`` ou s'il est ``minecraft:*`` hors des
    familles non pleines et interactives. Un bloc de mod non listé n'est jamais un appui."""
    if not isinstance(block_id, str) or ":" not in block_id:
        return False
    if permission is not None and block_id in permission.supports:
        return True
    return block_id.startswith("minecraft:") and not _non_support_family(block_id)


# Appuis **interactifs** (QP2, décision du joueur du 2026-12-18) : un clic droit sur eux ouvre une interface ou agit au
# lieu de poser ; ils ne servent d'appui qu'accroupi (touche ``key.sneak`` effective maintenue pendant l'impulsion
# « utiliser »). Seuls les blocs dont la forme est (presque) le cube plein y figurent : la face est calculée contre le
# cube unité ; coffres (14/16) admis, marge ``face_margin``. Les familles de forme partielle couvertes par
# ``block_shapes`` (portes, trappes, portillons, boutons, leviers, enclumes, table d'enchantement, tailleur de pierre,
# lits) sont admises accroupi quand leur forme est connue (QP2b, ``support_use``) ; les autres (panneaux, meule…)
# restent refusées.
INTERACTIVE_SUPPORT_EXACT = frozenset({
    "minecraft:chest", "minecraft:trapped_chest", "minecraft:ender_chest", "minecraft:barrel",
    "minecraft:crafting_table", "minecraft:furnace", "minecraft:blast_furnace", "minecraft:smoker",
    "minecraft:dispenser", "minecraft:dropper", "minecraft:note_block", "minecraft:jukebox", "minecraft:loom",
    "minecraft:fletching_table", "minecraft:smithing_table", "minecraft:cartography_table", "minecraft:crafter",
    "minecraft:beacon", "minecraft:respawn_anchor", "minecraft:chiseled_bookshelf", "minecraft:shulker_box"})
INTERACTIVE_SUPPORT_SUFFIXES = ("_shulker_box",)


def interactive_support(block_id):
    """Vrai pour un appui interactif admis accroupi (``INTERACTIVE_SUPPORT_EXACT`` et boîtes de Shulker colorées)."""
    return isinstance(block_id, str) and (
        block_id in INTERACTIVE_SUPPORT_EXACT
        or block_id.startswith("minecraft:") and _path(block_id).endswith(INTERACTIVE_SUPPORT_SUFFIXES))


def support_use(block_id, permission=None, state=None):
    """Comment s'appuyer sur ``block_id`` : ``"plain"`` (appui plein non interactif), ``"sneak"`` (appui interactif :
    accroupi) ou ``None`` (inadmissible). Un bloc d'une famille de forme partielle couverte par ``block_shapes``
    (porte, trappe, portillon, bouton, levier, enclume, table d'enchantement, tailleur de pierre, lit : QP2b) est
    ``"sneak"`` seulement si sa forme est connue avec certitude d'après ``state`` (propriétés lues dans F3), sinon
    ``None`` (motif ``support_shape_unknown``) ; ``permission.supports`` ne change rien pour ces familles."""
    if block_shapes.family(block_id) is not None:
        return "sneak" if block_shapes.outline(block_id, state) is not None else None
    if interactive_support(block_id):
        return "sneak"
    return "plain" if support_admissible(block_id, permission) else None


def support_outline(block_id, state=None):
    """Boîtes de sélection de l'appui : forme partielle connue (``block_shapes.outline``), ``None`` si elle est
    inconnue, cube unité (``CUBE``) pour tout autre bloc."""
    if block_shapes.family(block_id) is not None:
        return block_shapes.outline(block_id, state)
    return CUBE


def is_gravity_block(block_id):
    """Vrai pour un bloc qui tombe (sable, gravier, poudre de béton, enclumes, œuf de dragon, stalactite…)."""
    return isinstance(block_id, str) and (block_id in GRAVITY_EXACT or _path(block_id).endswith(GRAVITY_SUFFIXES))


def item_block_refusal(item):
    """Motif (texte) pour lequel ``item`` ne peut pas être posé par ce lot, ou ``None``. Choix documenté : l'objet
    doit poser **le bloc du même identifiant** (liste ``ITEM_BLOCK_MISMATCH`` et suffixes ``_bucket``…), et ce bloc doit
    être plein et simple : portes, lits, grandes plantes, dalles, escaliers, torches… sont refusés (la face visée et
    la preuve par l'identifiant ne vaudraient pas pour eux). Un objet ``minecraft:*`` qui tombe dans une famille non
    pleine ou interactive est refusé ; un objet de mod déclaré dans ``blocks`` est accepté tel quel (identifiant
    prouvé ensuite par la lecture)."""
    if item in ITEM_BLOCK_MISMATCH or _path(item).endswith(("_bucket",) + ITEM_MISMATCH_SUFFIXES):
        return "l'objet ne pose pas un bloc de même identifiant"
    if item.startswith("minecraft:"):
        path = _path(item)
        if _non_support_family(item) or any(token in DOUBLE_BLOCK_TOKENS for token in path.split("_")):
            return "le bloc posé n'est pas un bloc plein simple"
    return None


# --------------------------------------------------------------------------------------------------------------------
# Autorisation de session (clé ``placing``)
# --------------------------------------------------------------------------------------------------------------------

ID_PATTERN = re.compile(r"^#?[a-z0-9_.-]+:[a-z0-9_./-]+$")  # identifiant de bloc ou tag « #espace:chemin » (QP4)
PLACING_KEYS = ("blocks", "area", "radius", "supports")
MAX_BLOCKS = 256


def _cell(target):
    if (not isinstance(target, (tuple, list)) or len(target) != 3
            or not all(type(c) is int for c in target)):
        raise Uncertain("La case doit être trois entiers.")
    return tuple(target)


def _center(cell):
    return cell[0] + 0.5, cell[1] + 0.5, cell[2] + 0.5


@dataclass(frozen=True)
class PlacePermission:
    """Autorisation de poser des blocs pour la session (clé ``placing``). ``blocks`` : identifiants posables ;
    ``area`` : ``(min, max)`` de cases entières ou ``None`` ; ``radius`` : rayon autour de l'origine de la zone ou
    ``None`` (toute la zone) ; ``supports`` : appuis admis en plus des blocs vanilla pleins ; ``stations`` : cases de
    coffres, établis, fours et lit déclarés, jamais posables ; ``zone`` : zone de la session."""

    blocks: frozenset
    area: tuple | None
    radius: float | None
    supports: frozenset
    stations: tuple = ()
    zone: object = None

    def refusal(self, target):
        """Code de refus pour la case ``target`` (``target_station`` ou ``target_not_permitted``), ou ``None``."""
        target = _cell(target)
        if target in {tuple(station) for station in self.stations}:
            return "target_station"
        center = _center(target)
        if self.zone is not None and not self.zone.contains(center):
            return "target_not_permitted"
        if self.area is not None and not all(low <= c <= high for c, low, high
                                             in zip(target, self.area[0], self.area[1], strict=True)):
            return "target_not_permitted"
        if self.radius is not None and self.zone is not None and math.dist(center, self.zone.origin) > self.radius:
            return "target_not_permitted"
        return None

    def allows(self, target):
        """Vrai si la case est dans ``area`` ou ``radius`` et dans la zone, et n'est pas une station."""
        return self.refusal(target) is None

    def permits_item(self, item, block_tags=None):
        """``item`` (identifiant du bloc posé) est dans ``blocks`` : identifiant exact, ou membre d'un tag listé
        (``#espace:chemin``). ``block_tags(bloc, tag) -> bool | None`` (``tag`` sans ``#``, comme pour ``breaking``) :
        une appartenance inconnue (tags illisibles, tag absent des jars) n'autorise pas."""
        if item in self.blocks:
            return True
        return block_tags is not None and any(
            entry.startswith("#") and block_tags(item, entry[1:]) is True for entry in self.blocks)


def _identifier_list(data, key, required, tags=False):
    supplied = data.get(key, None if required else [])
    if (not isinstance(supplied, list) or required and not supplied or len(supplied) > MAX_BLOCKS
            or any(not isinstance(item, str) or not ID_PATTERN.match(item) or item.startswith("#") and not tags
                   for item in supplied)):
        raise Uncertain(f"placing.{key} doit être une liste "
                        f"{'non vide ' if required else ''}d'au plus {MAX_BLOCKS} identifiants `espace:chemin` "
                        "(ou tags « #espace:chemin », résolus par les tags des jars, pour blocks seulement).")
    return frozenset(supplied)


def _integer_vector(values, name):
    values = vector(values, 3)
    if not all(type(v) is int for v in values):
        raise Uncertain(f"placing.area.{name} doit contenir trois entiers.")
    return values


def parse_placing(data, zone, stations=()):
    """Valide la clé facultative ``placing`` du dictionnaire de configuration ``data`` ; absente : ``None`` (la capacité
    n'est pas offerte). Invalide : ``Uncertain`` au message clair. ``area`` doit tenir dans ``zone`` ; ``radius``
    ne dépasse pas le rayon de la zone ; ``area`` et ``radius`` s'excluent. ``stations`` : cases déclarées (jamais
    posables)."""
    if not isinstance(data, dict):
        raise Uncertain("Configuration JSON invalide.")
    if "placing" not in data or data["placing"] is None:
        return None
    placing = data["placing"]
    if not isinstance(placing, dict) or set(placing) - set(PLACING_KEYS):
        raise Uncertain("placing : objet aux clés admises " + ", ".join(PLACING_KEYS) + ".")
    blocks = _identifier_list(placing, "blocks", True, tags=True)
    supports = _identifier_list(placing, "supports", False)
    if "area" in placing and "radius" in placing:
        raise Uncertain("placing : indiquer area ou radius, pas les deux.")
    area = radius = None
    if "area" in placing:
        raw = placing["area"]
        if not isinstance(raw, dict) or set(raw) != {"min", "max"}:
            raise Uncertain("placing.area doit être un objet {min: [x, y, z], max: [x, y, z]}.")
        low, high = _integer_vector(raw["min"], "min"), _integer_vector(raw["max"], "max")
        if any(a > b for a, b in zip(low, high, strict=True)):
            raise Uncertain("placing.area : min doit être inférieur ou égal à max sur chaque axe.")
        for corner in ((x, y, z) for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])):
            if not zone.contains(_center(corner)):
                raise Uncertain("placing.area doit tenir entièrement dans la zone de la session.")
        area = (low, high)
    if "radius" in placing:
        value = placing["radius"]
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise Uncertain("placing.radius doit être un nombre fini strictement positif.")
        if value > zone.radius:
            raise Uncertain("placing.radius dépasse le rayon de la zone de la session.")
        radius = float(value)
    cells = tuple(_cell(station) for station in stations)
    return PlacePermission(blocks, area, radius, supports, cells, zone)


def load_placing(path, zone, stations=()):
    """Lit uniquement la clé ``placing`` d'un fichier de configuration (``None`` si le fichier ou la clé manque).
    ``zone`` est nécessaire à la validation (écart à l'interface annoncée ``load_placing(path)``)."""
    if path is None or not Path(path).is_file():
        return None
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise Uncertain("Configuration JSON invalide.")
    return parse_placing(data, zone, stations)


# --------------------------------------------------------------------------------------------------------------------
# Réglages, objet tenu, erreurs, résultat
# --------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class PlaceSettings:
    """Constantes de la pose. Toutes **à qualifier en jeu** (docs/monde-poser.md, mesures à faire)."""

    reach: float = 4.5  # portée de pose (m), à qualifier
    reach_margin: float = 0.25  # marge sous la portée pour la distance réelle œil -> point d'entrée, à qualifier
    face_margin: float = 0.1  # distance minimale du point d'entrée à toute arête de la face (bloc), à qualifier
    # Décision : le point visé est le **centre de la face** (pas en retrait). Un point en retrait ferait entrer le
    # rayon par un point décalé de la face, plus près d'une arête ; au centre, la marge à l'arête est maximale (0,5).
    aim_inset: float = 0.0  # à qualifier
    aim_tolerance: float = 0.5  # degrés par axe : regard « sur la visée » ; à qualifier avec la précision des angles
    adjustments: int = 2  # corrections au plus après la première visée
    settle: float = 0.15  # s entre l'impulsion et la première lecture de preuve ; à qualifier (plus long sur serveur)
    proof_reads: int = 3  # lectures de preuve distinctes au plus
    proof_interval: float = 0.1  # s entre deux lectures de preuve ; à qualifier
    max_candidates: int = 4  # appuis essayés au plus
    eye_height: float = EYE_HEIGHT  # m, à mesurer en jeu
    sneak_eye_height: float = SNEAK_EYE  # m, hauteur des yeux accroupi (appui interactif) ; à mesurer en jeu


@dataclass(frozen=True)
class Held:
    """Objet tenu : ``item`` (``None`` : main vide), ``count`` (``None`` : illisible), ``slot`` de la barre rapide."""

    item: str | None
    count: int | None
    slot: int | None = None


def held_from_hotbar(hotbar):
    """``Held`` de la main principale d'après une ``hotbar.HotbarReading`` (docs/monde-barre-rapide.md, interface §2),
    ou ``None`` (inconnu) : barre absente, case choisie ou objet illisibles. Main vide prouvée :
    ``Held(None, 0, case)``. Objet lu sans quantité lue : ``count`` ``None`` (la pose le refuse)."""
    if hotbar is None or not hotbar.selected.ok:
        return None
    index = hotbar.selected.value
    if type(index) is not int or not 0 <= index < len(hotbar.slots):
        return None
    slot = hotbar.slots[index]
    if not slot.item.ok:
        return None
    if slot.item.value is None:
        return Held(None, 0, index)
    count = slot.count.value if slot.count.ok and type(slot.count.value) is int else None
    return Held(slot.item.value, count, index)


class PlaceRefused(InputRefused):
    """Pose refusée avant l'impulsion d'utilisation (rien n'a été émis pour poser ; la vue a pu tourner). ``code`` :
    voir ``docs/monde-poser.md`` (plus ``unreadable`` : lecture réduite inutilisable avant la pose, et
    ``support_shape_unknown`` : appui de forme partielle dont la forme n'est pas connue avec certitude, QP2b)."""


class PlaceUncertain(Uncertain):
    """Effet non prouvé. ``code`` : ``place_absent`` (impulsion émise, bloc non apparu, quantité inchangée),
    ``place_unproven`` (impulsion émise, résultat incertain) ou ``look_unverified`` (rotation non prouvée, aucune
    impulsion d'utilisation). ``support`` et ``face`` : appui visé quand il est connu."""

    def __init__(self, code, message, support=None, face=None):
        super().__init__(message)
        self.code = code
        self.support = support
        self.face = face


class PlaceAbsent(PlaceUncertain):
    """Pose **prouvée sans effet** (QP3) : bloc cible toujours vide **et** quantité tenue inchangée, sur une lecture
    distincte. Ce n'est plus une incertitude : le moteur rend l'échec à l'agent local (code ``place_absent``), sans rien
    laisser en attente, pour qu'il puisse réessayer (nouvelle proposition, nouvelle lecture). ``effect_absent`` le
    dit au moteur ; un effet incertain (``PlaceUncertain`` seul) reste en attente d'observation, aucune seconde pose."""

    effect_absent = True


@dataclass(frozen=True)
class PlaceResult:
    placed: bool
    support: tuple
    face: str
    candidates_tried: int
    impulses: int
    reads: int
    held_before: Held | None
    held_after: Held | None
    use_impulses: int = 1
    sneaked: bool = False  # l'appui était interactif : la pose s'est faite accroupi
    elapsed: float = 0.0
    attempts: tuple = field(default=(), compare=False)

    def to_dict(self):
        def held(value):
            return None if value is None else {"item": value.item, "count": value.count, "slot": value.slot}
        return {"placed": self.placed, "support": list(self.support), "face": self.face,
                "candidates_tried": self.candidates_tried, "impulses": self.impulses,
                "use_impulses": self.use_impulses, "sneaked": self.sneaked, "reads": self.reads,
                "held_before": held(self.held_before),
                "held_after": held(self.held_after), "elapsed": round(self.elapsed, 3),
                "attempts": [list(a) for a in self.attempts]}


def _refuse(code, message, journal=None):
    if journal is not None:
        journal(code, message)
    return PlaceRefused(code, message)


# --------------------------------------------------------------------------------------------------------------------
# Terrain, appuis, contrôles statiques
# --------------------------------------------------------------------------------------------------------------------

def _known(terrain, cell):
    if terrain is None:
        return None
    return terrain.get(cell)


def _is_known_empty(terrain, cell):
    known = _known(terrain, cell)
    return known is not None and known.state == "empty"


def _is_known_fluid(terrain, cell):
    if terrain is None:
        return False
    probe = getattr(terrain, "is_fluid", None)
    if probe is not None and probe(cell):
        return True
    known = _known(terrain, cell)
    return known is not None and getattr(known, "block", None) in FLUIDS


def _face_visible(eye, support, face, box=None):
    """Vrai si ``eye`` est du côté extérieur du plan de la face ``face`` de ``support`` (de sa boîte ``box`` pour une
    forme partielle ; ``None`` : cube unité) : sinon le regard traverse le bloc avant d'atteindre la face (celle d'un
    appui situé du même côté que le joueur regarde dans le mauvais sens)."""
    center = face_aim_point(support, face, 0.0, box)
    return sum(n * (e - c) for n, e, c in zip(FACES[face], eye, center, strict=True)) > 1e-6


def support_candidates(target, eye, terrain=None, gravity=False, shape=None):
    """Appuis possibles pour poser en ``target`` : liste de ``(support, face)`` (``face`` : face de l'appui tournée
    vers la cible). Ordre P4 : le dessous (face ``up``), les côtés du plus proche de l'œil au plus loin, le dessus
    (face ``down``). Un voisin connu vide sur la carte est écarté, de même qu'un appui dont la face est tournée à
    l'opposé de l'œil (le regard traverserait le bloc : par exemple le voisin du côté du joueur, dont la face tournée
    vers la cible est cachée). Un bloc à gravité (``gravity``) n'a que le dessous. ``shape(case)`` : boîtes de
    sélection connues de la case (``None`` : cube unité) ; la visibilité se juge alors sur la face de la boîte visée
    (``aim_box``). Le plan d'une face de boîte n'est jamais plus loin que celui du cube : le cube est un filtre plus
    strict, celui des contrôles statiques (``check_place``), avant que la forme réelle ne soit lue."""
    def visible(cell, face):
        boxes = shape(cell) if shape is not None else None
        if boxes is None:
            return _face_visible(eye, cell, face)
        return _face_visible(eye, cell, face, boxes[aim_box(boxes, face)])

    target = _cell(target)
    below = neighbor(target, "down")
    out = [(below, "up")]
    if not gravity:
        sides = sorted((neighbor(target, side) for side in SIDES), key=lambda cell: math.dist(eye, _center(cell)))
        out += [(cell, face_toward(cell, target)) for cell in sides]
        above = neighbor(target, "up")
        out.append((above, "down"))
    return [(cell, face) for cell, face in out
            if not _is_known_empty(terrain, cell) and visible(cell, face)]


def _player_in_cell(position, cell):
    eps = 1e-6
    x, y, z = position
    return (x - PLAYER_HALF_WIDTH < cell[0] + 1 - eps and x + PLAYER_HALF_WIDTH > cell[0] + eps
            and y < cell[1] + 1 - eps and y + PLAYER_HEIGHT > cell[1] + eps
            and z - PLAYER_HALF_WIDTH < cell[2] + 1 - eps and z + PLAYER_HALF_WIDTH > cell[2] + eps)


def check_place(target, item, before, permission, *, held, terrain=None, settings=PlaceSettings(),
                reduced_debug_info=None, journal=None, block_tags=None):
    """Contrôles statiques P3 : lève ``PlaceRefused`` (aucune entrée) ou rend la liste des candidats
    ``[(support, face)]`` (au plus ``max_candidates``, déjà filtrés sur la portée approchée).

    Ordre : vue de jeu, ``reducedDebugInfo`` (``True`` si connu), permission, cible (zone, station), objet autorisé,
    objet/bloc, objet tenu (``held`` : ``Held`` ou ``None`` = inconnu), joueur dans la case, fluide connu, appuis
    (gravité), portée approchée (œil -> centre de la face, au plus ``reach``)."""
    reading = before.reading
    if reading.screen != "jeu":
        raise _refuse("not_in_world", "La vue de jeu n'est pas lue : aucune pose.", journal)
    if reduced_debug_info:
        raise _refuse("reduced_debug_info", "reducedDebugInfo : F3 ne donne pas le bloc visé, pose refusée.", journal)
    if permission is None:
        raise _refuse("placing_not_permitted", "La session n'autorise pas la pose de blocs (clé placing).", journal)
    try:
        target = _cell(target)
    except Uncertain as exc:
        raise _refuse("target_not_permitted", str(exc), journal) from exc
    code = permission.refusal(target)
    if code is not None:
        raise _refuse(code, "La case cible est une station déclarée." if code == "target_station"
                      else "La case cible est hors de la zone de pose autorisée.", journal)
    if not isinstance(item, str) or not permission.permits_item(item, block_tags):
        raise _refuse("item_not_permitted", "Cet objet n'est ni dans placing.blocks ni membre d'un de ses tags.",
                      journal)
    why = item_block_refusal(item)
    if why is not None:
        raise _refuse("item_block_mismatch", f"Objet refusé : {why}.", journal)
    if held is None or held.count is None:
        raise _refuse("held_unknown", "L'objet tenu ou sa quantité n'est pas lu.", journal)
    if held.item != item or held.count < 1:
        raise _refuse("held_mismatch", f"L'objet tenu est {held.item} (x{held.count}), pas {item}.", journal)
    if _player_in_cell(tuple(reading.position), target):
        raise _refuse("player_in_target", "Le joueur occupe la case cible.", journal)
    if _is_known_fluid(terrain, target):
        raise _refuse("fluid_target", "La case cible est connue comme fluide : une pose la remplacerait.", journal)
    eye = _eye(reading.position, settings)
    gravity = is_gravity_block(item)
    candidates = support_candidates(target, eye, terrain, gravity)
    if not candidates:
        raise _refuse("gravity_unsupported" if gravity else "no_support",
                      "Un bloc qui tombe ne se pose que sur le dessus de son appui, et cet appui est vide."
                      if gravity else "Aucun appui voisin de la cible n'est possible.", journal)
    in_reach = [(s, f) for s, f in candidates
                if math.dist(eye, face_aim_point(s, f, 0.0)) <= settings.reach]
    if not in_reach:
        raise _refuse("out_of_reach", f"Aucun appui à moins de {settings.reach} blocs de l'œil.", journal)
    return in_reach[:settings.max_candidates]


def _eye(position, settings, sneaking=False, between=False):
    """Position de l'œil. ``sneaking`` : accroupi ; ``between`` : à mi-hauteur entre debout et accroupi (visée d'un
    appui interactif : le même regard sert debout, pour la preuve de la face, et accroupi, pour la pose)."""
    x, y, z = position
    height = ((settings.eye_height + settings.sneak_eye_height) / 2 if between
              else settings.sneak_eye_height if sneaking else settings.eye_height)
    return x, y + height, z


# --------------------------------------------------------------------------------------------------------------------
# Lecture réduite
# --------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class _Track:
    position: tuple
    yaw: float
    pitch: float
    block: tuple | None
    block_id: str | None
    state: dict | None = None  # propriétés d'état du bloc visé (``target_state``), ``None`` : non lues


def _read_track(track, journal=None):
    """Convertit une ``TrackReading`` en ``_Track`` ; position et angles illisibles : refus ``unreadable``. Un bloc visé
    illisible donne ``block=None``. Les propriétés du bloc visé (``target_state``, champ facultatif de la lecture
    réduite) ne sont gardées que validées."""
    reading = track()
    if not (reading.position.ok and reading.yaw.ok and reading.pitch.ok):
        raise _refuse("unreadable", "Lecture réduite : position ou orientation illisible.", journal)
    block = tuple(reading.target_block.value) if reading.target_block.ok and reading.target_block.value else None
    block_id = reading.target_id.value if reading.target_id.ok else None
    found = getattr(reading, "target_state", None)
    state = (dict(found.value) if block_id is not None and found is not None and found.ok
             and isinstance(found.value, dict) else None)
    return _Track(tuple(reading.position.value), float(reading.yaw.value), float(reading.pitch.value),
                  block if block_id is not None else None, block_id, state)


def _soft_track(track):
    """Comme ``_read_track`` mais sans refus : ``None`` si la lecture est inutilisable (preuve : incertain)."""
    try:
        return _read_track(track)
    except PlaceRefused:
        return None


# --------------------------------------------------------------------------------------------------------------------
# Pose
# --------------------------------------------------------------------------------------------------------------------

def _low_ray_blocked(eye, point, support, terrain):
    """Case connue pleine sur la carte que le rayon **accroupi** (calculé, jamais montré par F3) traverse entre l'œil
    et le point touché, hors de l'appui et de la case de l'œil ; ``None`` sinon. Pour une boîte qui n'atteint pas la
    frontière de sa case (bouton, face intérieure d'une porte, dessus d'un lit…), le rayon traverse la case cible ou
    une case voisine, puis la partie vide de la case d'appui : F3 prouve que rien n'arrête le rayon debout (le bloc
    visé est l'appui), et la boîte touchée est la plus proche des boîtes de l'appui ; ce contrôle couvre le rayon
    accroupi sur ce que la carte connaît (une case inconnue reste le risque résiduel de QP2)."""
    d = [b - a for a, b in zip(eye, point, strict=True)]
    length = math.hypot(*d)
    if length <= 1e-9:
        return None
    end = tuple(p - c / length * 1e-6 for p, c in zip(point, d, strict=True))
    first = tuple(math.floor(c) for c in eye)
    for cell in cells_on_segment(eye, end):
        if cell in (first, tuple(support)):
            continue
        known = _known(terrain, cell)
        if known is not None and known.state == "solid":
            return cell
    return None


def _classify(read, target, item, support, support_id, held_before, held_now, start, support_state=None):
    """``placed``, ``absent`` ou ``unproven`` pour une lecture de preuve. Appui de forme partielle (``support_state``
    : ses propriétés lues avant l'impulsion) : l'absence exige aussi les **mêmes** propriétés (une porte ouverte ou un
    bouton enfoncé par l'impulsion est un effet, pas une absence)."""
    if support_state is not None and read is not None and read.block == support and read.state != support_state:
        return "unproven"
    if read is None or math.dist(read.position, start) > POSITION_ERROR or held_now is None:
        return "unproven"
    if read.block == target and read.block_id == item:
        count = held_before.count
        if count > 1:
            consumed = held_now.item == item and held_now.count == count - 1
        else:
            consumed = held_now.item is None or held_now.count == 0
        return "placed" if consumed else "unproven"
    if (read.block == support and read.block_id == support_id and held_now.item == item
            and held_now.count == held_before.count):
        return "absent"
    return "unproven"


def place_block(request, before, *, observe, track, look_to, press_use, held, terrain=None, settings=PlaceSettings(),
                journal=None, sleep=time.sleep, clock=time.monotonic, permission=None, reduced_debug_info=None,
                block_tags=None, sneak_available=True, sneaking=False):
    """Pose ``item`` en ``target`` (``request = (target, item)``) depuis l'observation ``before`` ; rend ``PlaceResult``
    si la pose est prouvée, sinon lève ``PlaceRefused`` (rien n'a été émis pour poser) ou ``PlaceUncertain``.

    Rappels : ``observe()`` rend une ``Observation`` neuve ; ``track()`` une ``TrackReading`` neuve (lecture réduite
    avec ``target_id``) ; ``look_to(lacet, tangage)`` un résultat à ``status`` (``aligned``, ``unaligned``,
    ``refused``, ``unverified``), ``reason`` et ``impulses`` ; ``press_use()`` émet **l'unique** impulsion
    d'utilisation (toute erreur remonte telle quelle, ``InputAborted`` comprise) ; ``held(observation)`` rend ``Held``
    ou ``None`` (inconnu). ``permission`` : ``PlacePermission`` de la session (``None`` : refus
    ``placing_not_permitted``). Une exception de ``look_to`` remonte telle quelle. ``block_tags(bloc, tag)`` : tags des
    jars pour ``placing.blocks`` (QP4). Appui interactif (coffre, établi…) : ``press_use(sneak=True)`` (accroupi, la
    touche Sneak effective tenue pendant l'impulsion, relâchée même après échec par la garde des entrées) ; sans
    ``sneak_available`` (touche non liée), un tel appui est écarté (``sneak_unavailable``). ``press_use()`` sans
    argument pour un appui plein. ``sneaking`` : ce même chemin accroupi pour tout appui, plein compris (passage au bord
    de la lave, docs/eau-et-bateaux.md, B3).

    Appui de forme partielle (QP2b, ``block_shapes``) : la première visée vise le cube unité ; dès que la lecture
    réduite donne l'identifiant et les propriétés (``target_state``) de l'appui, la visée reprend vers le centre de la
    face de la boîte réelle (``aim_box``), et la face est calculée contre les boîtes de sélection (``ray_hit``). Forme
    inconnue (propriétés non lues, incomplètes, inattendues) : ``support_shape_unknown``, aucune impulsion. Un tel
    appui est interactif : accroupi, avec la même face de la même boîte pour le rayon debout (prouvé par F3) et le rayon
    accroupi (calculé), qui ne doit traverser aucune case connue pleine avant l'appui. La preuve d'absence exige les
    mêmes propriétés de l'appui qu'avant l'impulsion."""
    started = clock()
    target, item = request
    held_before = held(before)
    candidates = check_place(target, item, before, permission, held=held_before, terrain=terrain, settings=settings,
                             reduced_debug_info=reduced_debug_info, journal=journal, block_tags=block_tags)
    target = _cell(target)
    start = tuple(before.reading.position)
    impulses, tried, last_code, chosen, attempts = 0, 0, "no_support", None, []
    last_obs, last_read = before, None
    cur_yaw = before.reading.yaw
    for support, face in candidates[:settings.max_candidates]:
        tried += 1
        code = "support_obstructed"
        aimed = None
        known = _known(terrain, support)  # identifiant parfois connu de la carte : viser accroupi d'emblée
        known_id = getattr(known, "block", None)
        partial_known = block_shapes.family(known_id) is not None
        sneak_aim = sneaking or support_use(known_id, permission) == "sneak" or partial_known
        boxes = CUBE  # forme visée : cube unité tant que l'appui n'est pas lu (QP2b : forme réelle ensuite)
        provisional = fallback = False  # visée provisoire du cœur de la case (forme partielle connue de la carte)
        for attempt in range(settings.adjustments + 1):
            position = last_read.position if last_read is not None else start
            eye = _eye(position, settings, between=sneak_aim)
            if provisional:
                # Visée provisoire (QP2b), une fois, si la carte dit l'appui de forme partielle et que la visée du
                # centre de la face du cube l'a manqué (trappe fermée, lit, porte au fond de sa case) : le rayon vers
                # le centre de la case le rencontre souvent. Elle ne sert qu'à lire l'identifiant et l'état ; la pose
                # vise ensuite la face réelle.
                wanted = _center(support)
            else:
                wanted = face_aim_point(support, face, settings.aim_inset,
                                        None if boxes is CUBE else boxes[aim_box(boxes, face)])
            yaw, pitch = angles_to(eye, wanted, cur_yaw)
            if abs(pitch) > PITCH_LIMIT:
                code = "face_ambiguous"
                if journal is not None:
                    journal(code, f"appui {support} {face} : tangage {pitch:.1f} hors limite")
                break
            result = look_to(yaw, pitch)
            impulses += result.impulses
            if journal is not None:
                journal("look", f"appui {support} {face}, visée {attempt} : lacet {yaw:.2f}, tangage {pitch:.2f} -> "
                                f"{result.status} ({result.reason}, {result.impulses} impulsions)")
            if result.status == "unverified":
                raise PlaceUncertain("look_unverified", f"Rotation non prouvée ({result.reason}) : relire, aucune "
                                     "pose émise.", support, face)
            if result.status == "refused":
                raise _refuse(f"look_{result.reason}", f"Regard refusé ({result.reason}) : aucune pose.", journal)
            last_read = _read_track(track, journal)
            last_obs = observe()
            if last_obs.reading.screen != "jeu":
                raise _refuse("not_in_world", "La vue de jeu n'est plus lue après la rotation.", journal)
            if (math.dist(last_read.position, start) > POSITION_ERROR
                    or math.dist(tuple(last_obs.reading.position), start) > POSITION_ERROR):
                raise _refuse("moved", "La position a changé pendant la visée.", journal)
            cur_yaw = last_read.yaw
            aligned = (abs(_angle_difference(yaw, last_read.yaw)) <= settings.aim_tolerance
                       and abs(pitch - last_read.pitch) <= settings.aim_tolerance)
            more = attempt < settings.adjustments
            if last_read.block == target:
                raise _refuse("target_occupied", "Un bloc est déjà visible dans la case cible.", journal)
            if last_read.block != support:
                if not aligned and more:
                    continue
                if partial_known and not fallback and more:
                    provisional = fallback = True
                    continue
                code = "support_obstructed"
                if journal is not None:
                    journal(code, f"appui {support} : bloc visé {last_read.block}")
                break
            was_provisional, provisional = provisional, False
            use = support_use(last_read.block_id, permission, last_read.state)
            if use is None:
                partial = block_shapes.family(last_read.block_id) is not None
                code = "support_shape_unknown" if partial else "support_unsupported"
                if journal is not None:
                    journal(code, f"appui {support} : {last_read.block_id} "
                                  + ("de forme partielle, propriétés d'état non lues ou inattendues"
                                     if partial else "n'est pas un appui admissible"))
                break
            if sneaking:
                use = "sneak"
            if use == "sneak" and not sneak_available:
                code = "sneak_unavailable"
                if journal is not None:
                    journal(code, f"appui {support} : {last_read.block_id} est interactif et la touche Sneak n'est pas "
                                  "liée dans le profil")
                break
            real = support_outline(last_read.block_id, last_read.state)
            if use == "sneak" and not sneak_aim and more:
                sneak_aim = True  # appui interactif découvert à la lecture : viser de nouveau, entre les deux hauteurs
                boxes = real
                continue
            if real != boxes or was_provisional:
                boxes = real  # forme réelle lue (QP2b) : viser le centre de la face de sa boîte
                if more:
                    continue
            high_eye = _eye(last_read.position, settings)
            if not _face_visible(high_eye, support, face, None if boxes is CUBE else boxes[aim_box(boxes, face)]):
                code = "face_ambiguous"
                if journal is not None:
                    journal(code, f"appui {support} : la face {face} de sa forme est tournée à l'opposé de l'œil")
                break
            entry = ray_hit(high_eye, last_read.yaw, last_read.pitch, support, boxes)
            # Case posée par le jeu : appui + normale de la face touchée (``BlockHitResult``) ; elle doit être la cible.
            if (entry is None or entry[0] != face or entry[2] < settings.face_margin
                    or neighbor(support, entry[0]) != target):
                if more:
                    continue
                code = "face_ambiguous"
                if journal is not None:
                    journal(code, f"appui {support} : entrée {None if entry is None else entry[0]} marge "
                                  f"{None if entry is None else round(entry[2], 3)}")
                break
            reach = math.dist(high_eye, entry[1])
            if reach > settings.reach - settings.reach_margin:
                raise _refuse("out_of_reach", f"Point visé à {reach:.2f} blocs (portée {settings.reach}).", journal)
            if use == "sneak":
                # Accroupi, les yeux descendent : le même regard doit toujours entrer par la même face de la même
                # boîte de l'appui.
                low_eye = _eye(last_read.position, settings, sneaking=True)
                low = ray_hit(low_eye, last_read.yaw, last_read.pitch, support, boxes)
                if low is None or low[0] != face or low[3] != entry[3] or low[2] < settings.face_margin:
                    code = "face_ambiguous"
                    if journal is not None:
                        journal(code, f"appui {support} : accroupi, l'entrée "
                                      f"{None if low is None else low[0]} diffère ou passe trop près d'une arête")
                    break
                blocked = None if boxes is CUBE else _low_ray_blocked(low_eye, low[1], support, terrain)
                if blocked is not None:
                    code = "support_obstructed"
                    if journal is not None:
                        journal(code, f"appui {support} : accroupi, le rayon traverse la case {blocked}, connue "
                                      "pleine, avant l'appui")
                    break
            aimed = (support, face, last_read.block_id, use == "sneak",
                     None if boxes is CUBE else last_read.state)
            break
        attempts.append((support, face, "aimed" if aimed else code))
        if aimed is not None:
            chosen = aimed
            break
        last_code = code
    if chosen is None:
        raise _refuse(last_code, f"Aucun appui utilisable ({tried} essayés, dernier motif {last_code}).", journal)
    support, face, support_id, sneak, support_state = chosen
    # Revérification de l'objet tenu sur l'observation lue après la rotation, juste avant l'impulsion.
    now = held(last_obs)
    if now is None or now.count is None:
        raise _refuse("held_unknown", "L'objet tenu n'est plus lu avant la pose.", journal)
    if now.item != item or now.count != held_before.count:
        raise _refuse("held_mismatch", "L'objet tenu a changé avant la pose.", journal)
    if journal is not None:
        journal("use", f"impulsion d'utilisation : appui {support}, face {face}" + (", accroupi" if sneak else ""))
    if sneak:
        press_use(sneak=True)
    else:
        press_use()
    sleep(settings.settle)
    state, reads, latest_held = "unproven", 0, now
    for index in range(max(1, settings.proof_reads)):
        if index:
            sleep(settings.proof_interval)
        read = _soft_track(track)
        observation = observe()
        latest_held = held(observation) if observation.reading.screen == "jeu" else None
        reads += 1
        state = _classify(read, target, item, support, support_id, held_before, latest_held, start, support_state)
        if journal is not None:
            journal("proof", f"lecture {reads} : {state}")
        if state == "placed":
            return PlaceResult(True, support, face, tried, impulses, reads, held_before, latest_held, 1, sneak,
                               clock() - started, tuple(attempts))
    if state == "absent":
        raise PlaceAbsent("place_absent", "Impulsion émise, mais le bloc n'est pas apparu et la quantité est "
                          "inchangée (entité, protection ou refus du jeu) : échec prouvé, rien n'est en attente ; "
                          "relire puis réessayer.", support, face)
    raise PlaceUncertain("place_unproven", "Impulsion émise, effet non prouvé : relire sans reposer.", support, face)


__all__ = ["FACES", "FLUIDS", "ITEM_BLOCK_MISMATCH", "OPPOSITE", "Held", "PlacePermission", "PlaceRefused",
           "PlaceResult", "PlaceSettings", "PlaceUncertain", "PlaceAbsent", "angles_to", "check_place", "direction",
           "face_aim_point", "face_toward", "held_from_hotbar", "interactive_support", "is_gravity_block",
           "item_block_refusal", "support_use", "support_outline", "ray_hit", "aim_box", "cells_on_segment",
           "load_placing", "neighbor",
           "parse_placing", "place_block", "ray_entry", "support_admissible", "support_candidates"]
