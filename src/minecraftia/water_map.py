"""Carte des fluides et berges d'une session (EAU-01, EAU-02, docs/eau-et-bateaux.md). Module pur : aucune capture,
aucune entrée, aucune base de données ; rien n'est enregistré au-delà de la session.

La carte du terrain (``terrain.TerrainMap``) ne voit pas l'eau : le bloc visé de F3 la traverse et la case devient
``empty``. ``FluidMap`` la complète avec la ligne « Targeted Fluid » (``F3Reading.target_fluid``), datée :

- ``water``, ``lava`` : fluide **lu** dans la case ;
- ``dry`` (non-fluide prouvé) : identifiant ``minecraft:empty`` **lu** pour la case, ou case dont le rayon du regard
  est sorti par le bas avant le point que cette ligne désigne (un fluide y occupe le bas de la case : le rayon
  l'aurait touché) ;
- ``unknown`` : tout le reste. Une ligne absente ou illisible n'apprend **rien** et ne prouve jamais l'absence d'eau.

L'eau **déduite** (``deduced_water``, D10) est tenue à part, datée : ``FluidMap.state`` la rend ``unknown``. Seul
``water_known`` la montre, à l'appelant qui la demande : les trajets immergés de D3 et D7.

Une case ``empty`` du terrain qui n'est pas reconnue comme eau reste un trou (QD7) : ``column_state`` le garde et
``doubtful_cells`` désigne les cases à viser avant un trajet (``travel``).

La carte sert à **planifier** : elle ne remplace jamais la surveillance d'une action.
"""

import math
from collections import deque
from dataclasses import dataclass, replace

from .explore import FLUID_IDS
from .state import Uncertain
from .terrain import EMPTY, PROBE_RANGE, SOLID, STANDING_EYE, TerrainMap, _box_entry, _key, direction, traversed

WATER, LAVA, DRY, UNKNOWN = "water", "lava", "dry", "unknown"
OTHER = "other"  # fluide lu mais non reconnu (mod) : la case se rend ``unknown``, jamais eau ni sèche
DEDUCED = "deduced"  # eau déduite (D10) : jamais rendue par ``FluidMap.state``
WATER_SOURCE = "minecraft:water"  # source ; l'eau qui coule a un autre identifiant

# -- Constantes supposées, toutes « À QUALIFIER » en jeu ------------------------------------------------------------
# Identifiant que F3 afficherait quand le regard s'arrête sur une case sans fluide : d'après le code de 1.20.6, jamais
# vu à l'écran. S'il ne s'affiche pas, aucune case n'est prouvée sèche (échec fermé).
EMPTY_FLUID = "minecraft:empty"
# Blocs : écart d'un rayon aux bords d'une case en dessous duquel l'arrondi de F3 (0,1° d'angle, soit 0,02 bloc à
# 20 blocs) ne permet pas de dire par quelle face il passe.
SKIM_HEIGHT = 0.5  # bloc : hauteur au plus d'un regard rasant qui écarte un fluide (``skimmed``)
RAY_EDGE = 0.05
SOURCE_TOP = 8 / 9  # hauteur de l'eau d'une source dans sa case, sous une case sans eau
# Hauteur maximale d'une berge, en blocs au-dessus du haut de la case d'eau de surface (0 : sol au ras de l'eau).
# Mesuré (1.20.6 vanilla) : sauter et avancer 10 s contre un bloc plus haut plafonne 0,07 bloc sous son dessus.
MAX_BANK_RISE = 0
# Blocs visés par F3 qui ne portent pas le joueur : plantes aquatiques (leur case est de l'eau) et herbes. Liste
# minimale, extensible ; noms sans espace de noms, ou suffixes s'ils commencent par « _ ».
NOT_GROUND = ("seagrass", "tall_seagrass", "kelp", "kelp_plant", "lily_pad", "sea_pickle", "sugar_cane",
              "_coral", "_coral_fan", "_coral_wall_fan", "grass", "short_grass", "tall_grass", "fern", "large_fern")
# -------------------------------------------------------------------------------------------------------------------

SIDES = ((1, 0), (-1, 0), (0, 1), (0, -1))
USABLE, REFUSED = "usable", "refused"


@dataclass(frozen=True)
class FluidCell:
    kind: str  # water, lava, dry, other
    identifier: str | None  # identifiant lu ; ``None`` pour une case déduite du rayon
    first_at: float  # première observation de cet état (heure de l'appelant, s)
    seen_at: float  # dernière observation
    confirmations: int = 1
    doubtful: bool = False  # eau lue puis rayon qui la contredit : ``unknown`` jusqu'à une nouvelle lecture


def fluid_kind(identifier):
    """Nature d'un identifiant lu sur la ligne de fluide : ``water``, ``lava``, ``dry`` ou ``other``."""
    if not isinstance(identifier, str) or not identifier:
        raise Uncertain("Fluide visé sans identifiant.")
    if identifier == EMPTY_FLUID:
        return DRY
    for kind in (WATER, LAVA):
        if identifier in FLUID_IDS[kind]:
            return kind
    return OTHER


def _time(at):
    if type(at) not in (int, float) or not math.isfinite(at):
        raise Uncertain("Date d'observation de fluide invalide.")
    return at


def _path_to(eye, ray, hit):
    """``[(case, entrée, sortie)]`` du rayon avant ``hit`` ; ``None`` si ``hit`` n'est pas sur le rayon calculé."""
    path, enter = [], 0.0
    for cell, length in traversed(eye, ray, PROBE_RANGE + 1):
        if cell == hit:
            return path
        path.append((cell, enter, enter + length))
        enter += length
    return None


def _clearly(eye, ray, cell):
    """Le rayon traverse-t-il ``cell`` à plus de ``RAY_EDGE`` de ses six faces ?"""
    return _box_entry(eye, ray, cell, -RAY_EDGE) is not None


def deduced_water(eye, yaw, pitch, fluid, block):
    """Cases d'eau **déduites** d'une seule lecture (D10, hypothèse à qualifier) : ``fluid``, ``(case, identifiant)``
    de la ligne de fluide, et ``block``, bloc visé plus loin par le même regard. Ce sont les cases franchement
    traversées entre les deux, **plus basses** que la case d'eau vue. ``()`` au moindre doute :

    - fluide autre qu'une source d'eau : derrière une chute, il y a de l'air ;
    - eau ou bloc hors du rayon calculé, ou bloc avant l'eau ;
    - eau touchée par le côté et non par sa surface : l'air peut reprendre derrière.

    Œil dans l'eau : le jeu nomme la case de l'œil, qui tient lieu de surface vue ; seules les cases sous elle sont
    déduites. Une poche d'air, une lave ou un courant cachés entre les deux ne se voient pas."""
    water, ray = _key(fluid[0]), direction(yaw, pitch)
    path = _path_to(eye, ray, _key(block))
    if fluid[1] != WATER_SOURCE or path is None:
        return ()
    index = next((number for number, entry in enumerate(path) if entry[0] == water), None)
    if index is None or index and eye[1] + ray[1] * path[index][1] < water[1] + SOURCE_TOP - RAY_EDGE:
        return ()
    return tuple(cell for cell, _, _ in path[index + 1:] if cell[1] < water[1] and _clearly(eye, ray, cell))


def crossed_down(eye, yaw, pitch, hit):
    """Cases que le regard traverse **jusqu'à leur face du bas** avant d'atteindre ``hit`` : sans fluide si la ligne
    « Targeted Fluid » désigne ``hit``. Une case seulement effleurée, ou traversée au-dessus de son fond, n'en fait
    pas partie (le rayon peut passer au-dessus de la surface). ``()`` si ``hit`` n'est pas sur le rayon calculé."""
    ray = direction(yaw, pitch)
    path = _path_to(eye, ray, hit)
    if path is None:
        return ()
    out = []
    for index, (cell, start, end) in enumerate(path):
        following = path[index + 1][0] if index + 1 < len(path) else hit
        if following != (cell[0], cell[1] - 1, cell[2]):
            continue
        leaves = [eye[axis] + ray[axis] * end - cell[axis] for axis in (0, 2)]
        height = eye[1] + ray[1] * start - cell[1]
        if height >= RAY_EDGE and all(RAY_EDGE <= value <= 1 - RAY_EDGE for value in leaves):
            out.append(cell)
    return tuple(out)


def crossed_to(eye, yaw, pitch, hit):
    """Cases franchement traversées jusqu'à ``hit`` compris : ce qu'un regard visant ``hit`` peut faire connaître."""
    ray = direction(yaw, pitch)
    return (*(cell for cell, _, _ in _path_to(eye, ray, hit) or () if _clearly(eye, ray, cell)), hit)


def skimmed(eye, yaw, pitch, hit):
    """Cases franchement traversées avant ``hit`` à mi-hauteur ou plus bas (``SKIM_HEIGHT``) : un fluide qui atteindrait
    cette hauteur aurait été désigné. Une nappe plus mince reste possible : ne vaut donc qu'au-dessus d'une eau vue
    (``FluidMap.state``), jamais pour une berge."""
    ray = direction(yaw, pitch)
    return tuple(cell for cell, start, end in _path_to(eye, ray, hit) or ()
                 if min(eye[1] + ray[1] * start, eye[1] + ray[1] * end) - cell[1] <= SKIM_HEIGHT
                 and _clearly(eye, ray, cell))


class FluidMap:
    """Fluides vus pendant une session, dans **une** dimension (par défaut celle de la première lecture)."""

    def __init__(self, dimension=None):
        self.dimension = dimension
        self.cells = {}
        # Eau **déduite** (``deduced_water``, D10), hors de ``cells`` : ni ``state`` ni ``get`` ne la montrent. Seul
        # ``water_known`` la lit, pour l'appelant qui la demande. ``rejected`` : cases où l'avance a manqué.
        self.deduced, self.rejected = {}, set()
        self.skims = {}  # case traversée bas par un regard (``skimmed``) -> date

    def __len__(self):
        return len(self.cells)

    def get(self, cell):
        """``FluidCell`` (état et dates) ou ``None``."""
        return self.cells.get(_key(cell))

    def state(self, cell):
        """``water``, ``lava``, ``dry`` ou ``unknown`` (jamais vue, douteuse ou fluide non reconnu). Au-dessus d'une eau
        vue, un regard rasant (``skimmed``) suffit à dire la case sèche : vu en jeu, une seule case jamais traversée de
        haut en bas faisait rebrousser chemin devant la berge."""
        cell = _key(cell)
        found = self.cells.get(cell)
        if found is None and cell in self.skims:
            below = self.cells.get((cell[0], cell[1] - 1, cell[2]))
            return DRY if below is not None and below.kind == WATER and not below.doubtful else UNKNOWN
        return UNKNOWN if found is None or found.doubtful or found.kind == OTHER else found.kind

    def observe(self, cell, identifier, at):
        """Fluide **lu** pour ``cell`` ; rend ``new``, ``confirmed``, ``replaced`` ou ``stale`` (plus ancienne que ce
        qui est connu : ignorée)."""
        cell, kind, at = _key(cell), fluid_kind(identifier), _time(at)
        old = self.cells.get(cell)
        if old is not None and at < old.seen_at:
            return "stale"
        self.deduced.pop(cell, None)  # une lecture directe confirme ou dément : elle l'emporte
        if kind == LAVA:
            self._leave_lava(cell)
        if old is not None and old.kind == kind and not old.doubtful:
            self.cells[cell] = replace(old, identifier=identifier, seen_at=at, confirmations=old.confirmations + 1)
            return "confirmed"
        self.cells[cell] = FluidCell(kind, identifier, at, at)
        return "new" if old is None else "replaced"

    def crossed(self, cell, at):
        """Case traversée jusqu'en bas par un regard qui désigne plus loin (``crossed_down``). Une déduction n'efface
        jamais un fluide lu : l'eau devient douteuse (``doubtful``), la lave reste de la lave (``kept``)."""
        cell, at = _key(cell), _time(at)
        old = self.cells.get(cell)
        self.deduced.pop(cell, None)
        if old is None:
            self.cells[cell] = FluidCell(DRY, None, at, at)
            return "new"
        if at < old.seen_at:
            return "stale"
        if old.kind == LAVA:
            return "kept"
        if old.kind == DRY:
            self.cells[cell] = replace(old, seen_at=at, confirmations=old.confirmations + 1)
            return "confirmed"
        self.cells[cell] = replace(old, doubtful=True)
        return "doubtful"

    def record(self, reading, at, *, eye_height=STANDING_EYE):
        """Intègre une lecture complète (``F3Reading`` ou tout objet aux mêmes champs) ; ``{case: issue}``. Rien n'est
        appris (``{}``) si la ligne de fluide ou la dimension n'est pas validée. ``Uncertain`` pour une autre
        dimension : l'appelant ouvre une autre carte. ``eye_height`` : hauteur réelle des yeux, 1,62 debout."""
        fluid, dimension = reading.target_fluid, reading.dimension
        if not fluid.ok or fluid.value is None or not dimension.ok or not dimension.value:
            return {}
        if self.dimension is not None and self.dimension != dimension.value:
            raise Uncertain("other_dimension: la carte des fluides appartient à une autre dimension.")
        hit, identifier = _key(fluid.value[0]), fluid.value[1]
        outcomes = {hit: self.observe(hit, identifier, at)}
        self.dimension = dimension.value
        block = getattr(reading, "target_block", None)
        block = _key(block.value) if block is not None and block.ok and block.value is not None else None
        self.drop_deduced((block,))
        if reading.position.ok and reading.yaw.ok and reading.pitch.ok:
            x, y, z = reading.position.value
            eye, yaw, pitch = (x, y + eye_height, z), reading.yaw.value, reading.pitch.value
            for cell in crossed_down(eye, yaw, pitch, hit):
                outcomes[cell] = self.crossed(cell, at)
            self.skims.update(dict.fromkeys(skimmed(eye, yaw, pitch, hit), at))
            ray = direction(yaw, pitch)  # la ligne de fluide aurait nommé une eau franchement traversée avant ``hit``
            self.drop_deduced(cell for cell, _, _ in _path_to(eye, ray, hit) or () if _clearly(eye, ray, cell))
            if block is not None:
                for cell in deduced_water(eye, yaw, pitch, (hit, identifier), block):
                    if self._deduce(cell, at):
                        outcomes[cell] = DEDUCED
        return outcomes

    # -- eau déduite (D10) -------------------------------------------------------------------------------------

    def _deduce(self, cell, at):
        """Note ``cell`` déduite. Faux si une lecture directe en dit déjà quelque chose, si l'avance y a manqué, ou si
        elle est dans la marge d'une lave connue (LAV-01)."""
        from .lava import lava_refusal  # import tardif : ``lava`` importe ce module

        if cell in self.cells or cell in self.rejected or lava_refusal(self, cell) is not None:
            return False
        old = self.deduced.get(cell)
        self.deduced[cell] = FluidCell(DEDUCED, None, at, at) if old is None else replace(
            old, seen_at=max(old.seen_at, at), confirmations=old.confirmations + 1)
        return True

    def _leave_lava(self, lava):
        """Lave vue en ``lava`` : plus aucune case déduite dans sa marge, doutes de ``lava_refusal`` compris."""
        from .lava import DOUBT_MARGIN  # import tardif : ``lava`` importe ce module

        self.drop_deduced([cell for cell in self.deduced
                           if max(abs(a - b) for a, b in zip(cell, lava, strict=True)) <= DOUBT_MARGIN])

    def drop_deduced(self, cells):
        for cell in cells:
            self.deduced.pop(cell, None)

    def drop_blocks(self, terrain):
        """Efface les cases déduites où ``terrain`` connaît un bloc, même douteux : ce bloc a été visé, pas elles."""
        self.drop_deduced([cell for cell in self.deduced
                           if (known := terrain.get(cell)) is not None and known.state == SOLID])

    def reject(self, cells):
        """Avance manquée : celles de ces cases qui n'étaient que déduites ne le seront plus. Seule une lecture directe
        peut y montrer de l'eau."""
        failed = [cell for cell in cells if cell in self.deduced]
        self.rejected.update(failed)
        self.drop_deduced(failed)

    def recent(self, now, max_age):
        """Copie sans les cases vues il y a plus de ``max_age`` s (elles redeviennent inconnues) ; la lave reste."""
        copy = FluidMap(self.dimension)
        copy.cells = {cell: seen for cell, seen in self.cells.items()
                      if seen.kind == LAVA or now - seen.seen_at <= max_age}
        copy.deduced = {cell: seen for cell, seen in self.deduced.items() if now - seen.seen_at <= max_age}
        copy.rejected = set(self.rejected)
        copy.skims = {cell: at for cell, at in self.skims.items() if now - at <= max_age}
        return copy


def water_known(fluids, cell, deduced=()):
    """La case est-elle de l'eau **vue** ? ``deduced`` : eau déduite acceptée en plus (D10), ``True`` pour toutes, ou
    les seules cases de cet ensemble. Réservé aux trajets immergés de D3 et D7, à leurs préparatifs (D4, D5) et à la
    plongée (``dive_to``) ; sans cet argument, une case déduite est refusée."""
    if fluids.state(cell) == WATER:
        return True
    return cell in fluids.deduced and (deduced is True or deduced is not False and cell in deduced)


# -- lecture croisée du terrain et des fluides ----------------------------------------------------------------------

def is_ground(block_id):
    """Faux pour un bloc sans identifiant ou une plante connue pour ne pas porter le joueur (``NOT_GROUND``)."""
    if not block_id:
        return False
    path = block_id.rpartition(":")[2]
    return not any(path.endswith(name) if name.startswith("_") else path == name for name in NOT_GROUND)


def _terrain_state(terrain: TerrainMap, cell):
    """``solid`` ou ``empty`` sans contradiction ; sinon ``None`` (absente ou douteuse)."""
    found = terrain.get(cell)
    return None if found is None or found.contradictions else found.state


def _around(cell):
    x, y, z = cell
    return (cell, (x, y + 1, z), (x, y - 1, z), *((x + dx, y, z + dz) for dx, dz in SIDES))


def flows(fluids, cell):
    """Eau qui coule **lue** dans ``cell`` : elle pousse le joueur et sa surface est plus basse qu'une source."""
    found = fluids.cells.get(cell)
    return found is not None and found.identifier == "minecraft:flowing_water"


def near_lava(fluids, cell):
    """La case est-elle dans la marge d'une lave connue ? Oui si de la lave est vue dans la case ou contre l'une de ses
    six faces, ou si la règle commune ``lava.lava_refusal`` (LAV-01) la refuse : diagonales, case douteuse."""
    from .lava import lava_refusal  # import tardif : ``lava`` importe ce module

    return any(fluids.state(other) == LAVA for other in _around(cell)) or lava_refusal(fluids, cell) is not None


def in_lava_margin(terrain, fluids, cells):
    """L'une des ``cells`` est-elle refusée par la marge complète de LAV-01 (``lava.margin_refusal``) ? Avec la carte du
    terrain, une voisine **jamais vue** qui touche la lave compte aussi ; un bloc plein connu n'est pas un doute."""
    from .lava import margin_refusal  # import tardif : ``lava`` importe ce module

    return margin_refusal(terrain, fluids, cells) is not None


def column_state(terrain, fluids, feet):
    """``TerrainMap.classify`` complété par les fluides vus au sol, au corps ou à la tête : ``lava``, puis ``water`` ;
    sinon l'état du terrain **inchangé** (une case vide non reconnue comme eau reste ``hole``)."""
    x, y, z = _key(feet)
    seen = {fluids.state((x, level, z)) for level in (y - 1, y, y + 1)}
    return LAVA if LAVA in seen else WATER if WATER in seen else terrain.classify((x, y, z))


def doubtful_cells(terrain, fluids, cells):
    """Parmi ``cells`` (dans l'ordre, sans doublon), celles à **viser** avant un trajet : fluide inconnu, et terrain
    vide, inconnu, douteux ou occupé par une plante. Un bloc plein connu n'est pas douteux : c'est un obstacle."""
    out = []
    for cell in dict.fromkeys(_key(cell) for cell in cells):
        if fluids.state(cell) != UNKNOWN:
            continue
        if _terrain_state(terrain, cell) != SOLID or not is_ground(terrain.get(cell).block):
            out.append(cell)
    return tuple(out)


def surface(terrain, fluids, water):
    """``(état, case en doute)`` d'une case d'eau : ``usable`` si l'eau y est vue et que la case du dessus est prouvée
    sans fluide ni bloc, ``refused`` si elle est couverte, ``unknown`` sinon."""
    water = _key(water)
    above = (water[0], water[1] + 1, water[2])
    if fluids.state(water) != WATER:
        return UNKNOWN, water
    if fluids.state(above) in (WATER, LAVA) or _terrain_state(terrain, above) == SOLID:
        return REFUSED, None
    if fluids.state(above) != DRY or terrain.get(above) is not None and _terrain_state(terrain, above) is None:
        return UNKNOWN, above
    return USABLE, None


# -- berges (EAU-02) ------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Bank:
    """Jugement d'une colonne voisine d'une case d'eau. ``status`` : ``usable``, ``refused`` ou ``unknown`` ;
    ``reason`` : motif ; ``feet`` : case des pieds sur la berge ; ``rise`` : hauteur du sol au-dessus du haut de la
    case d'eau (blocs) ; ``doubts`` : cases à viser."""

    status: str
    reason: str
    water: tuple
    column: tuple
    feet: tuple | None = None
    rise: int | None = None
    doubts: tuple = ()

    @property
    def confirmed(self):
        """Berge praticable sans aucun doute : la seule qui vaut berge de retour (``exit_search``)."""
        return self.status == USABLE and not self.doubts


def judge_bank(terrain, fluids, water, side):
    """``Bank`` de la colonne voisine de la case d'eau ``water`` dans la direction ``side`` (``SIDES``).

    Praticable : eau de surface, sol identifié et connu, corps et tête libres, hauteur d'au plus ``MAX_BANK_RISE``,
    aucun fluide vu sur la berge, aucune lave au contact, passage libre au-dessus de l'eau. Une case des pieds dont
    l'absence d'eau n'est pas prouvée reste dans ``doubts`` ; plus bas que l'eau (fond immergé possible), elle suffit
    à rendre la berge ``unknown``."""
    x, w, z = water = _key(water)
    if tuple(side) not in SIDES:
        raise Uncertain("Berge : direction de côté attendue.")
    bx, bz = column = (x + side[0], z + side[1])

    def bank(status, reason, **found):
        return Bank(status, reason, water, column, **found)

    state, doubt = surface(terrain, fluids, water)
    if state == REFUSED:
        return bank(REFUSED, "not_surface")
    if state == UNKNOWN:
        return bank(UNKNOWN, "surface_unproven", doubts=(doubt,))
    high = w + 1 + MAX_BANK_RISE  # un bloc connu ici met le sol au-delà de la hauteur admise
    unclear, ground = [], None
    for level in range(high, w - 2, -1):
        cell = (bx, level, bz)
        known = _terrain_state(terrain, cell)
        if known == SOLID and (is_ground(terrain.get(cell).block) or level == high):
            ground = cell
            break
        if known != EMPTY:
            unclear.append(cell)
    if ground is not None and ground[1] == high:
        return bank(REFUSED, "bank_too_high")
    if unclear:
        return bank(UNKNOWN, "unknown_ground", doubts=tuple(unclear))
    if ground is None:
        return bank(REFUSED, "no_ground")
    feet, head = (bx, ground[1] + 1, bz), (bx, ground[1] + 2, bz)
    found = {"feet": feet, "rise": ground[1] - w}
    seen = {fluids.state(cell) for cell in (ground, feet, head)}
    if (LAVA in seen or near_lava(fluids, feet) or near_lava(fluids, ground) or near_lava(fluids, water)
            or in_lava_margin(terrain, fluids, (feet, head))):
        return bank(REFUSED, "lava_near", **found)
    if WATER in seen:
        return bank(REFUSED, "bank_submerged", **found)
    walkable = terrain.classify(feet)
    if walkable in ("hazard", "blocked"):
        return bank(REFUSED, f"bank_{walkable}", **found)
    if walkable != "walkable":
        doubts = tuple(cell for cell in (feet, head) if _terrain_state(terrain, cell) is None) or (ground,)
        return bank(UNKNOWN, "unknown_ground", doubts=doubts, **found)
    passage = [(x, level, z) for level in range(w + 1, max(w + 2, head[1]) + 1)]
    if any(_terrain_state(terrain, cell) == SOLID or fluids.state(cell) in (WATER, LAVA) for cell in passage):
        return bank(REFUSED, "exit_blocked", **found)
    unclear = tuple(cell for cell in passage if _terrain_state(terrain, cell) is None)
    if unclear:
        return bank(UNKNOWN, "exit_unproven", doubts=unclear, **found)
    doubts = () if fluids.state(feet) == DRY else (feet,)
    if doubts and feet[1] <= w:
        return bank(UNKNOWN, "maybe_submerged", doubts=doubts, **found)
    return bank(USABLE, "ok", doubts=doubts, **found)


def _preference(bank):
    return not bank.confirmed, abs(bank.rise), bank.water, bank.column


def find_banks(terrain, fluids):
    """Berges praticables au contact de l'eau vue, sans doute d'abord, puis les plus proches de la surface."""
    waters = [cell for cell, seen in fluids.cells.items() if seen.kind == WATER and not seen.doubtful]
    found = (judge_bank(terrain, fluids, water, side) for water in waters for side in SIDES)
    return tuple(sorted((bank for bank in found if bank.status == USABLE), key=_preference))


@dataclass(frozen=True)
class ExitSearch:
    """Peut-on chercher une sortie inconnue ? ``reason`` : ``ok``, ``start_not_surface``, ``lava_near``,
    ``return_bank_unconfirmed`` ou ``no_return_bank`` ; ``path`` : cases d'eau vues de ``start`` à la berge ``bank``."""

    allowed: bool
    reason: str
    bank: Bank | None = None
    path: tuple = ()
    doubts: tuple = ()


def exit_search(terrain, fluids, start):
    """Une sortie inconnue ne se cherche depuis la case d'eau ``start`` que si une berge de retour **confirmée** est
    accessible : reliée par des cases d'eau de surface vues, voisines par un côté, sans lave au contact. Rend la plus
    proche en nombre de cases ; sinon le refus et les cases à viser."""
    start = _key(start)
    state, doubt = surface(terrain, fluids, start)
    if state != USABLE:
        return ExitSearch(False, "start_not_surface", doubts=() if doubt is None else (doubt,))
    if near_lava(fluids, start):
        return ExitSearch(False, "lava_near")
    parent, queue, candidate = {start: None}, deque([start]), None
    while queue:
        water = queue.popleft()
        banks = sorted((bank for bank in (judge_bank(terrain, fluids, water, side) for side in SIDES)
                        if bank.status == USABLE), key=_preference)
        if banks and banks[0].confirmed:
            path = [water]
            while parent[path[-1]] is not None:
                path.append(parent[path[-1]])
            return ExitSearch(True, "ok", banks[0], tuple(reversed(path)))
        if banks and candidate is None:
            candidate = banks[0]
        for dx, dz in SIDES:
            other = (water[0] + dx, water[1], water[2] + dz)
            if other not in parent and surface(terrain, fluids, other)[0] == USABLE and not near_lava(fluids, other):
                parent[other] = water
                queue.append(other)
    if candidate is not None:
        return ExitSearch(False, "return_bank_unconfirmed", candidate, doubts=candidate.doubts)
    return ExitSearch(False, "no_return_bank")


__all__ = ["DEDUCED", "DRY", "EMPTY_FLUID", "LAVA", "MAX_BANK_RISE", "NOT_GROUND", "OTHER", "RAY_EDGE", "REFUSED",
           "SIDES", "UNKNOWN", "USABLE", "WATER", "Bank", "ExitSearch", "FluidCell", "FluidMap", "column_state",
           "crossed_down", "deduced_water", "doubtful_cells", "exit_search", "find_banks", "fluid_kind",
           "in_lava_margin", "is_ground", "judge_bank", "near_lava", "surface", "water_known"]
