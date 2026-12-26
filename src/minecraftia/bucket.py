"""Seau : décisions pures (SEA-01, docs/eau-et-bateaux.md, tâche C1). Aucune capture, aucune entrée :
``runtime.screen_bucket`` fournit les lectures et presse la touche, ``bucket_run`` mène le but.

- ``site_refusal`` : ce qui interdit la case visée, où que soit le joueur ; ``stand_refusal`` : ce qui interdit d'agir
  depuis sa place. ``unknown_cells`` : cases à regarder avant de juger.
- ``sight_refusal`` : dernière lecture avant l'appui ; ``effect`` : ce que prouve une lecture après lui.

**Preuve.** L'objet tenu a changé **et** la source visée a disparu (remplir) ou est apparue (vider). Une seule des deux
ne prouve rien. F3 nomme une source ``minecraft:water`` et une eau qui coule ``minecraft:flowing_water`` : c'est la
source qui est jugée. Seule exception (décision du joueur, 2026-12-23) : une eau que deux sources voisines renouvellent
revient aussitôt, le seau relu plein suffit alors (``renewal``, ``judge``).
Une pile de seaux garde ses seaux vides en main ; le seau plein va dans une autre case.

**Lave.** Versée seulement sur demande explicite. ``pour_zone`` calcule jusqu'où elle peut couler, au pire ; toute case
de ce trajet et tout ce qui le borde doivent être connus.
"""

import math
from collections import deque
from dataclasses import dataclass
from itertools import product

from . import block_shapes
from .block_place import Held, face_aim_point, interactive_support, ray_entry, support_candidates, support_use
from .boat import BoatRefused, eye_of
from .lava import SOURCE_HEIGHT, body_cells, margin_refusal
from .state import Uncertain
from .terrain import EMPTY, PROBE_RANGE, SOLID, direction, traversed
from .water_map import LAVA, SIDES, UNKNOWN, WATER, column_state, fluid_kind, is_ground

FILL, POUR = "fill", "empty"
ACTIONS, FLUIDS = (FILL, POUR), (WATER, LAVA)
BUCKET = "minecraft:bucket"
FILLED = {WATER: "minecraft:water_bucket", LAVA: "minecraft:lava_bucket"}
SOURCES = {WATER: "minecraft:water", LAVA: "minecraft:lava"}
CAPABILITY = {FILL: "fill_bucket", POUR: "empty_bucket"}
SUCCESS = {FILL: "filled", POUR: "emptied"}
DONE, ABSENT, PARTIAL = "done", "absent", "partial"
RENEWED, HELD_ONLY, FLUID_ONLY = "renewed", "held_only", "fluid_only"
PROOFS = {DONE: "held_and_fluid", RENEWED: "held_renewing"}  # réussites et nom de leur preuve
RENEWING, DOUBTFUL, STILL = "renewing", "doubtful", "still"  # réponses de ``renewal``
STATIONS = frozenset({"chest", "bed", "crafting_table", "furnace"})  # types que F3 rend pour un bloc visé

# -- Constantes supposées, écrites de mémoire d'après le jeu vanilla, toutes « À QUALIFIER » en jeu ------------------
EVAPORATES = frozenset({"minecraft:the_nether"})  # dimensions où l'eau versée disparaît
LAVA_SPREAD, NETHER_SPREAD = 4, 8  # cases, à plat, qu'une source de lave peut atteindre (un de plus que de mémoire)
MAX_FALL = 12  # cases : une chute de lave plus longue n'est pas suivie, donc refusée
POUR_MARGIN = 2  # cases, diagonales comprises, entre le corps du joueur et toute case que la lave peut atteindre
RETREAT_CLEAR = 5  # cases : distance à la lave possible où finit le chemin de retrait
RETREAT_SEARCH = 16  # cases explorées de chaque côté du joueur pour ce chemin
FIRE_REACH = 3  # cases autour de la lave où elle peut mettre le feu
AIM_HEIGHT = 0.8  # blocs au-dessus du bas de la case : point visé dans une source, sous sa surface
MIN_CHORD = 0.1  # blocs : longueur du regard sous la surface d'une source qui prouve son absence (arrondi de F3)
GRAZE = 0.05  # blocs : case seulement effleurée par le regard
# Blocs qui reçoivent eux-mêmes l'eau au lieu de la laisser contre leur face (suffixes ou noms).
WATERLOGGED = ("_leaves", "_grate", "heavy_core")
# Blocs qui brûlent ou que la lave allume : morceaux du nom, entre deux « _ ». Liste large, prudente : une porte de fer
# ou des planches du Nether sont refusées à tort plutôt qu'un bloc inflammable admis.
FLAMMABLE_TOKENS = frozenset(
    "planks log logs wood stripped leaves wool carpet bookshelf tnt hay vine vines bamboo scaffolding lectern "
    "composter litter beehive nest azalea grass fern bush roots flower chest barrel crafting bed banner sign door "
    "trapdoor fence gate note jukebox loom kelp target daylight cartography fletching smithing campfire propagule "
    "sapling oak spruce birch jungle acacia cherry mangrove dandelion poppy tulip orchid allium bluet daisy "
    "cornflower lily rose peony lilac sunflower torchflower pitcher dripleaf lichen blossom berry berries sprouts "
    "petals moss eyeblossom".split())
FLAMMABLE_EXACT = frozenset({"minecraft:coal_block"})
NOT_FLAMMABLE = frozenset({"minecraft:grass_block", "minecraft:moss_block"})
# -------------------------------------------------------------------------------------------------------------------

MESSAGES = {
    "evaporates": "l'eau versée s'évapore dans le Nether.",
    "lava_not_requested": "verser de la lave exige une demande explicite de la manageuse (pour_lava).",
    "unseen_source": "aucune source de ce fluide n'est vue à la case demandée.",
    "not_a_source": "le fluide de cette case coule : seul une source remplit un seau.",
    "renewal_unproven": "le seau est relu plein, mais l'eau est toujours là sans deux sources voisines vues.",
    "fluid_unchanged": "l'objet tenu a changé, mais pas le fluide de la case.",
    "held_unchanged": "le fluide de la case a changé, mais pas l'objet tenu.",
    "effect_unknown": "l'une des deux preuves reste illisible.",
    "no_effect": "ni l'objet tenu ni la case n'ont changé.",
    "target_unknown": "la case où verser n'est pas connue.",
    "target_occupied": "un bloc occupe la case où verser.",
    "fluid_target": "la case où verser contient déjà un fluide.",
    "surroundings_unknown": "une case que la lave peut atteindre ou toucher est inconnue, ou son bloc n'est pas plein.",
    "flammable_near": "un bloc inflammable est à portée du feu de cette lave.",
    "player_in_target": "le joueur occupe la case visée.",
    "player_too_close": "la lave versée pourrait couler jusqu'au joueur.",
    "no_retreat": "aucun chemin de retrait connu n'éloigne le joueur de la lave versée.",
    "lava_near": "le joueur est dans la marge d'une lave connue.",
    "lava_doubt": "une case proche du joueur et d'une lave connue peut être de la lave.",
    "out_of_reach": "la case est hors de portée.",
    "target_hidden": "un bloc connu cache la case visée.",
    "no_stand": "aucune place connue et accessible ne permet d'atteindre cette case.",
    "no_support": "aucun bloc plein connu, visible et à portée ne permet de verser ici.",
    "result_unnamed": "le fluide a changé comme prévu, mais le dessin du nouveau seau n'a jamais été appris.",
    "entity_unreadable": "ligne de l'entité visée non lue.",
    "entity_in_the_way": "une entité est visée : le clic agirait sur elle.",
    "target_unread": "bloc visé non lu.",
    "interactive_target": "le bloc visé s'ouvrirait ou réagirait au clic.",
    "support_refused": "le bloc visé n'est pas un bloc plein ordinaire connu.",
    "fluid_unread": "ligne du fluide visé non lue : l'effet ne serait pas prouvable.",
    "source_unconfirmed": "la lecture ne montre plus la source à la case demandée.",
    "support_unconfirmed": "la lecture ne montre pas la face d'appui attendue.",
    "target_not_empty": "la lecture ne prouve pas que la case où verser est sans fluide.",
    "held_changed": "l'objet tenu a changé pendant le regard.",
}


@dataclass(frozen=True)
class BucketLimits:
    """Bornes d'une demande, toutes **à qualifier** en jeu."""

    reach: float = 4.5  # portée de « utiliser »
    reach_margin: float = 0.25
    edge: float = 0.1  # distance minimale du point visé à une arête de la face d'appui
    settle: float = 0.15  # s entre l'appui et la première lecture
    read_interval: float = 0.15  # s entre deux lectures
    reads: int = 4

    def __post_init__(self):
        if not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in vars(self).values()):
            raise Uncertain("Bornes du seau invalides.")


DEFAULT_BUCKET_LIMITS = BucketLimits()


class BucketRefused(BoatRefused):
    """Précondition non remplie, avant l'appui ; ``code`` : clé de ``MESSAGES`` ou motif du circuit commun."""

    def __init__(self, code, message=None):
        super().__init__(code, message or MESSAGES[code])


@dataclass(frozen=True)
class BucketRequest:
    """``explicit`` : la manageuse a demandé elle-même de verser de la lave. ``underfoot`` : eau versée ou reprise dans
    la case même du joueur, pour l'éteindre (C2) ; sans effet pour la lave."""

    action: str
    fluid: str
    at: tuple
    explicit: bool = False
    dimension: str | None = None
    underfoot: bool = False

    @property
    def capability(self):
        return CAPABILITY[self.action]

    @property
    def item(self):
        """Seau à tenir."""
        return BUCKET if self.action == FILL else FILLED[self.fluid]

    @property
    def result(self):
        """Seau obtenu."""
        return FILLED[self.fluid] if self.action == FILL else BUCKET


@dataclass(frozen=True)
class BucketSight:
    """Une lecture complète. ``fluid`` : ``(case, identifiant)`` de la ligne de fluide, ``None`` si elle n'est pas lue.
    ``block_known`` faux : bloc visé non lu, jamais pris pour « aucun ». ``slots`` : barre rapide, ``None`` par case non
    lue."""

    at: float
    world: bool = False
    position: tuple | None = None
    yaw: float | None = None
    pitch: float | None = None
    fluid: tuple | None = None
    block_known: bool = False
    block: tuple | None = None
    block_id: str | None = None
    entity_known: bool = False
    entity: str | None = None
    held: Held | None = None
    slots: tuple = ()
    entity_hidden: bool = False  # ligne de l'entité hors de l'écran
    entity_unnamed: bool = False  # titre lu, nom coupé : une entité est visée
    held_unnamed: bool = False  # un seul objet tenu, lu, dont le dessin n'est pas reconnu

    @property
    def usable(self):
        return self.world and None not in (self.position, self.yaw, self.pitch)


# -- blocs ----------------------------------------------------------------------------------------

def flammable(block_id):
    """Bloc inflammable connu, par son nom, quel que soit l'espace de noms."""
    if not block_id or block_id in NOT_FLAMMABLE:
        return False
    return block_id in FLAMMABLE_EXACT or not FLAMMABLE_TOKENS.isdisjoint(block_id.rpartition(":")[2].split("_"))


def interactive(block_id):
    """Bloc qu'un clic ouvre ou actionne : station, conteneur, porte, levier…"""
    return block_id in STATIONS or interactive_support(block_id) or block_shapes.family(block_id) is not None


def plain(block_id):
    """Bloc plein ordinaire connu : ni interactif, ni partiel, ni d'un mod."""
    return block_id is not None and block_id not in STATIONS and support_use(block_id) == "plain"


def _pours_against(block_id):
    return plain(block_id) and not block_id.endswith(WATERLOGGED)


def _state(terrain, cell):
    found = terrain.get(cell)
    return None if found is None or found.contradictions else found.state


def _beside(cell):
    x, y, z = cell
    return tuple((x + dx, y, z + dz) for dx, dz in SIDES)


def _around(cell):
    x, y, z = cell
    return ((x, y - 1, z), *_beside(cell), (x, y + 1, z))


def _apart(cell, other):
    return max(abs(a - b) for a, b in zip(cell, other, strict=True))


# -- la case visée -----------------------------------------------------------------------------

def springs_beside(terrain, fluids, request, fresh=None):
    """``(sources d'eau voisines vues, voisines inconnues)`` à l'horizontale. ``fresh`` : ``{case: source ou non}`` relu
    depuis l'appui, qui l'emporte sur la carte."""
    springs, unknown, fresh = [], [], fresh or {}
    for cell in _beside(request.at):
        if cell in fresh:
            if fresh[cell]:
                springs.append(cell)
        elif fluids.state(cell) == WATER:
            if fluids.get(cell).identifier == SOURCES[WATER]:
                springs.append(cell)
        elif fluids.state(cell) == UNKNOWN and not (
                _state(terrain, cell) == SOLID and (terrain.get(cell).block is None
                                                    or is_ground(terrain.get(cell).block))):
            unknown.append(cell)
    return springs, unknown


def renewal(terrain, fluids, request, fresh=None):
    """L'eau à prendre se renouvelle-t-elle ? ``renewing`` : au moins deux sources voisines vues ; ``doubtful`` : des
    voisines inconnues pourraient en être ; sinon ``still``. Jamais pour la lave, ni pour un seau à vider."""
    if request.action != FILL or request.fluid != WATER:
        return STILL
    springs, unknown = springs_beside(terrain, fluids, request, fresh)
    if len(springs) >= 2:
        return RENEWING
    return DOUBTFUL if len(springs) + len(unknown) >= 2 else STILL


def doubtful_sides(terrain, fluids, request):
    """Voisines à regarder pour lever ce doute ; vide sans doute."""
    return tuple(springs_beside(terrain, fluids, request)[1]) if renewal(terrain, fluids, request) == DOUBTFUL else ()


def pour_zone(terrain, request):
    """``(cases que la lave versée peut atteindre, cases à connaître)``. Au pire : elle tombe tant que le dessous est
    vide, puis s'étale de ``LAVA_SPREAD`` cases (``NETHER_SPREAD`` dans le Nether). La seconde liste n'est vide que si
    chaque case bordant ce trajet est connue, vide ou pleine d'un bloc ordinaire identifié : une herbe ou une torche ne
    retient pas la lave."""
    spread = NETHER_SPREAD if request.dimension in EVAPORATES else LAVA_SPREAD
    start = request.at
    if _state(terrain, start) != EMPTY:  # inconnue : à regarder ; occupée : ``site_refusal`` la refuse
        return (), () if _state(terrain, start) == SOLID else (start,)
    best, unknown, queue = {start: spread}, {}, deque([start])
    while queue:
        cell = queue.popleft()
        states = {}
        for other in _around(cell):
            states[other] = _state(terrain, other)
            if states[other] is None or states[other] == SOLID and not plain(terrain.get(other).block):
                states[other] = None
                unknown[other] = True
        below = (cell[0], cell[1] - 1, cell[2])
        if states[below] == EMPTY:
            if start[1] - below[1] > MAX_FALL:
                unknown[below] = True
                continue
            following = [(below, spread)]
        else:
            following = [(other, best[cell] - 1) for other in _beside(cell) if states[other] == EMPTY]
        for other, left in following:
            if left >= 0 and left > best.get(other, -1):
                best[other] = left
                queue.append(other)
    return tuple(best), tuple(unknown)


def _fire_near(terrain, zone):
    offsets = tuple(product(range(-FIRE_REACH, FIRE_REACH + 1), repeat=3))
    cells = {(x + dx, y + dy, z + dz) for x, y, z in zone for dx, dy, dz in offsets}
    return any((found := terrain.get(cell)) is not None and found.state == SOLID and flammable(found.block)
               for cell in cells)


def site_refusal(terrain, fluids, request):
    """Motif qui interdit la case demandée depuis n'importe quelle place, ou ``None``."""
    at = request.at
    if request.action == FILL:
        if fluids.state(at) != request.fluid:
            return "unseen_source"
        if fluids.get(at).identifier != SOURCES[request.fluid]:
            return "not_a_source"
        return None
    if request.fluid == WATER and request.dimension in EVAPORATES:
        return "evaporates"
    if request.fluid == LAVA and not request.explicit:
        return "lava_not_requested"
    state = _state(terrain, at)
    if state != EMPTY:
        return "target_unknown" if state is None else "target_occupied"
    if fluids.state(at) in FLUIDS:
        return "fluid_target"
    if request.fluid == LAVA:
        zone, unknown = pour_zone(terrain, request)
        if _fire_near(terrain, zone):
            return "flammable_near"
        if unknown:
            return "surroundings_unknown"
    return None


def unknown_cells(terrain, fluids, request):
    """Cases à regarder avant que ``site_refusal`` et ``stand_refusal`` puissent juger."""
    at = request.at
    if request.action == FILL:
        return (at,) if fluids.state(at) == UNKNOWN else ()
    if _state(terrain, at) is None:
        return (at,)
    if request.fluid == LAVA:
        return pour_zone(terrain, request)[1]
    around = _around(at)[:5]  # le dessus ne sert presque jamais d'appui
    if any(_state(terrain, cell) == SOLID and _pours_against(terrain.get(cell).block) for cell in around):
        return ()
    return tuple(cell for cell in around if _state(terrain, cell) is None)


# -- la place du joueur -----------------------------------------------------------------------------

def _clear(terrain, eye, point):
    """Aucun bloc connu entre l'œil et ``point``."""
    length = math.dist(eye, point)
    ray = tuple((p - e) / length for e, p in zip(eye, point, strict=True))
    return all(inside < GRAZE or _state(terrain, cell) != SOLID for cell, inside in traversed(eye, ray, length - 1e-3))


def aims(terrain, position, request, limits=DEFAULT_BUCKET_LIMITS):
    """``[(appui, face, point visé)]`` depuis ``position`` : la source elle-même (appui ``None``), ou chaque face pleine
    connue, visible et à portée contre laquelle verser."""
    eye, reach = eye_of(position), limits.reach - limits.reach_margin
    if request.action == FILL:
        x, y, z = request.at
        found = [(None, None, (x + 0.5, y + AIM_HEIGHT, z + 0.5))]
    else:
        found = [(support, face, face_aim_point(support, face))
                 for support, face in support_candidates(request.at, eye, terrain)
                 if _state(terrain, support) == SOLID and _pours_against(terrain.get(support).block)]
    return [entry for entry in found if math.dist(eye, entry[2]) <= reach and _clear(terrain, eye, entry[2])]


def retreat(terrain, fluids, position, zone):
    """Existe-t-il un chemin connu, à plat, qui mène le joueur à ``RETREAT_CLEAR`` cases de toute lave possible sans
    jamais s'en approcher à ``POUR_MARGIN`` ?"""
    start = math.floor(position[0]), math.floor(position[1] + GRAZE), math.floor(position[2])

    def far(cell, distance):
        x, y, z = cell
        return all(_apart(body, lava) > distance for body in (cell, (x, y + 1, z)) for lava in zone)

    seen, queue = {start}, deque([start])
    while queue:
        cell = queue.popleft()
        if far(cell, RETREAT_CLEAR - 1):
            return True
        for other in _beside(cell):
            x, y, z = other
            if (other not in seen and _apart(other, start) <= RETREAT_SEARCH and far(other, POUR_MARGIN)
                    and column_state(terrain, fluids, other) == "walkable"
                    and margin_refusal(terrain, fluids, (other, (x, y + 1, z))) is None):
                seen.add(other)
                queue.append(other)
    return False


def stand_refusal(terrain, fluids, position, request, limits=DEFAULT_BUCKET_LIMITS):
    """Motif qui interdit d'agir depuis ``position`` (pieds), ou ``None``. ``site_refusal`` est jugé à part."""
    at, body = request.at, body_cells(position)
    middle = at[0] + 0.5, at[1] + 0.5, at[2] + 0.5
    if math.dist(eye_of(position), middle) > limits.reach + 1.0:
        return "out_of_reach"
    if at in body and not (request.underfoot and request.fluid == WATER):
        return "player_in_target"
    code = margin_refusal(terrain, fluids, body)
    if code is not None:
        return code
    found = aims(terrain, position, request, limits)
    if request.action == POUR and request.fluid == LAVA:
        zone, _ = pour_zone(terrain, request)
        if any(_apart(cell, lava) <= POUR_MARGIN for cell in body for lava in zone):
            return "player_too_close"
        if found and not retreat(terrain, fluids, position, zone):
            return "no_retreat"
    if found:
        return None
    if math.dist(eye_of(position), middle) > limits.reach - limits.reach_margin:
        return "out_of_reach"
    return "target_hidden" if request.action == FILL else "no_support"


# -- lectures --

def source_absent(sight, request):
    """La lecture prouve-t-elle qu'aucune **source** du fluide n'est à la case ? Vrai, faux (elle y est lue) ou
    ``None``. Vrai aussi si le regard traverse la case sous la hauteur d'une source, puis désigne plus loin : elle
    l'aurait arrêté."""
    if not sight.usable or sight.fluid is None:
        return None
    (hit, identifier), at = sight.fluid, request.at
    if tuple(hit) == at:
        return identifier != SOURCES[request.fluid]
    eye, ray = eye_of(sight.position), direction(sight.yaw, sight.pitch)
    if ray[1] >= 0:
        return None
    entered, crossed = 0.0, False
    for cell, length in traversed(eye, ray, PROBE_RANGE + 1):
        if cell == tuple(hit):
            return True if crossed else None
        if cell == at:
            high, low = eye[1] + ray[1] * entered, eye[1] + ray[1] * (entered + length)
            crossed = (min(high, at[1] + SOURCE_HEIGHT) - low) / -ray[1] >= MIN_CHORD
        entered += length
    return None


def held_refusal(request, sight):
    """Seau tenu et quantité lus. Une pile de seaux vides exige une barre rapide entièrement lue avec une case libre :
    c'est là que le seau plein doit apparaître."""
    held = sight.held
    if held is None or held.count is None:
        return "held_unknown", "objet tenu ou quantité non lus."
    if held.item != request.item or held.count < 1:
        return "bucket_not_held", f"l'objet tenu n'est pas {request.item} : hold_item d'abord."
    if held.count > 1:
        if request.action == POUR:
            return "stacked_buckets", "des seaux pleins empilés : l'effet sur la pile n'est pas connu."
        if len(sight.slots) != 9 or None in sight.slots:
            return "hotbar_unread", "barre rapide incomplète : le seau rempli ne serait pas retrouvé."
        if (None, 0) not in sight.slots:
            return "no_free_slot", "aucune case libre dans la barre rapide pour le seau rempli."
    return None


def sight_refusal(request, sight, aim, held, limits=DEFAULT_BUCKET_LIMITS):
    """Motif qui interdit l'appui d'après la lecture qui le précède, regard posé sur ``aim``, ou ``None``."""
    support, face, _ = aim
    # Ligne sortie de l'écran (longue liste d'étiquettes du bloc visé, échelle 4) : le cas ordinaire en jeu devant de la
    # pierre. Le clic reste permis, comme pour un bateau ; l'objet tenu et le fluide relus en prouvent l'effet.
    if not sight.entity_known and not sight.entity_hidden:
        return "entity_unreadable"
    if sight.entity is not None or sight.entity_unnamed:
        return "entity_in_the_way"
    if not sight.block_known:
        return "target_unread"
    if sight.block_id is not None:
        if interactive(sight.block_id):
            return "interactive_target"
        if not plain(sight.block_id):
            return "support_refused"
    if sight.held != held:
        return "held_changed"
    if sight.fluid is None:
        return "fluid_unread"
    absent = source_absent(sight, request)
    if request.action == FILL:
        return None if absent is False else "source_unconfirmed"
    entry = ray_entry(eye_of(sight.position), sight.yaw, sight.pitch, support)
    if (sight.block is None or tuple(sight.block) != support or not _pours_against(sight.block_id) or entry is None
            or entry[0] != face or entry[2] < limits.edge):
        return "support_unconfirmed"
    # Aucun fluide, pas seulement aucune source : le regard va jusqu'à l'appui sans en rencontrer.
    return None if absent and tuple(sight.fluid[0]) == support else "target_not_empty"


def held_effect(request, before, slots, sight):
    """L'objet tenu a-t-il changé comme prévu ? Vrai, faux (inchangé) ou ``None``."""
    after = sight.held
    if after is None or after.count is None or after.slot != before.slot:
        return None
    if (after.item, after.count) == (before.item, before.count):
        return False
    if before.count == 1:
        return True if (after.item, after.count) == (request.result, 1) else None
    if (after.item, after.count) != (before.item, before.count - 1) or len(sight.slots) != 9 or None in sight.slots:
        return None

    def gained(item):  # dans n'importe quelle case de la barre rapide
        old, now = (sum(slot[1] for slot in bar if slot[0] == item) for bar in (slots, sight.slots))
        return now - old
    return True if (gained(before.item), gained(request.result)) == (-1, 1) else None


def fluid_present(sight, request):
    """Le fluide demandé, source ou non, est-il lu à la case ? Faux si aucune source n'y est ; ``None`` : non lu."""
    absent = source_absent(sight, request)
    if absent and tuple(sight.fluid[0]) == request.at:
        return fluid_kind(sight.fluid[1]) == request.fluid
    return None if absent is None else not absent


def judge(held, fluid, renewing=False):
    """**La** règle de preuve, et la seule : ``held`` et ``fluid`` disent si l'objet tenu et la source visée ont changé
    comme prévu (vrai, faux, ``None`` : non établi). ``done`` exige les deux. ``renewed`` : l'eau prise se renouvelle,
    le seau relu plein suffit (décision du joueur, 2026-12-23). ``absent`` : ni l'un ni l'autre. ``held_only`` et
    ``fluid_only`` : un seul, l'autre étant prouvé inchangé ; jamais une réussite. Sinon, ``partial``."""
    if held and fluid:
        return DONE
    if held and renewing:
        return RENEWED
    if held is None or fluid is None:
        return PARTIAL
    return HELD_ONLY if held else FLUID_ONLY if fluid else ABSENT


def effect(request, before, slots, sight, water=STILL):
    """Ce que prouve une lecture après l'appui (``judge``) ; ``water`` : réponse de ``renewal``."""
    if not sight.usable:
        return PARTIAL
    absent = source_absent(sight, request)
    return judge(held_effect(request, before, slots, sight),
                 absent if request.action == FILL or absent is None else not absent, water == RENEWING)


__all__ = ["ABSENT", "ACTIONS", "BUCKET", "CAPABILITY", "DEFAULT_BUCKET_LIMITS", "DONE", "DOUBTFUL", "EVAPORATES",
           "FILL", "FILLED", "FLUIDS", "FLUID_ONLY", "HELD_ONLY", "MESSAGES", "PARTIAL", "POUR", "PROOFS", "RENEWED",
           "RENEWING", "SOURCES", "STILL", "SUCCESS", "BucketLimits", "BucketRefused", "BucketRequest", "BucketSight",
           "aims", "doubtful_sides", "effect", "flammable", "fluid_present", "held_effect", "held_refusal",
           "interactive", "judge", "plain", "pour_zone", "renewal", "retreat", "sight_refusal", "site_refusal",
           "source_absent", "springs_beside", "stand_refusal", "unknown_cells"]
