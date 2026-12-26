"""Identification des icônes de cases par empreintes exactes (lot L5, section 6.A3 de docs/observation-ecran.md).

Implémente ``IconReader`` (``screen_reading``) sans dépendance autre que numpy :

- **Empreinte** : hachage des pixels exacts de l'icône à l'échelle connue, après neutralisation de la zone de
  quantité (en bas à droite) et de la barre de durabilité (``IconGeometry``). Une case est **vide** si sa région est
  d'une seule couleur de fond déclarée. Les valeurs par défaut de la géométrie sont des hypothèses à qualifier sur
  le client (icône 16 x 16 pixels d'interface, texte de quantité à partir de x = 4 et y = 8, barre sur les lignes
  13 et 14) : elles sont remplaçables.
- **Calibration** (``IconCalibration``, immuable) : empreinte -> identifiant, propre à un profil client
  (``ClientProfile.fingerprint``), une échelle et une géométrie ; un autre profil, une autre échelle ou une autre
  géométrie la rend inutilisable (``CalibrationMismatch``). La persistance est dans ``runtime/icon_store.py``.
- **Jamais de devinette** : empreinte jamais apprise => inconnue ; empreinte associée à deux objets différents =>
  collision, inconnue pour toujours dans cette calibration.
- **Apprentissage par survol (Q2, A3)** : fonctions pures. L'envoi du survol n'est pas ici : ce module décide quelles
  cases survoler (``plan_hovers``) et traite l'observation obtenue (``learn_from_hover``) : nom lu dans l'infobulle
  par ``TemplateGlyphReader`` (``read_tooltip_name``), puis identifiant par le fichier de langue du client
  (``item_names_from_lang``), lu en lecture seule par ``runtime/client_files.py``. L'option F3+H est exclue.

Reflet d'enchantement : c'est une texture violette animée mélangée à l'icône ; sans cette texture il ne peut pas
être retiré pixel par pixel, et une comparaison approchée ferait confondre des objets (jamais acceptable ici).
Comportement retenu, sûr : l'empreinte d'une icône avec reflet change d'une trame à l'autre, donc elle ne
correspond à rien (inconnue) et l'apprentissage la refuse, car l'empreinte avant et après le survol diffère
(``UNSTABLE``). Un objet enchanté reste ainsi inconnu et ne bloque que les transferts de cet objet. À qualifier :
l'animation du reflet sur 1.20.6, et les icônes 3D dont le rendu serait identique d'une trame à l'autre.

Le survol lui-même change l'icône (surbrillance de la case) : l'empreinte de référence est prise **hors survol**,
avant et après (même case, curseur ailleurs), jamais sur la trame de l'infobulle.
"""

import base64
import dataclasses
import hashlib
import re
import zlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from functools import lru_cache
from types import MappingProxyType

import numpy as np

from .screen_contracts import FrameLike, Rect, frame_ok
from .screen_observation import Field, Quality, Source
from .screen_text import TemplateGlyphReader, TextStyle
from .state import Uncertain

ALGORITHM = "icon-exact-1"
CALIBRATION_FORMAT = 1
# Dessins d'objet (lecture de la barre en vue de jeu, docs/observation-ecran.md « Dessin de l'objet »).
DRAWING_MIN_FRACTION = 0.25  # part minimale des pixels conservés de l'icône qui doivent être des pixels d'objet
DRAWING_MIN_COLORS = 3  # couleurs distinctes minimales parmi les pixels d'objet (un cube rendu en a au moins trois)
NO_DRAWING, UNKNOWN_DRAWING = "aucun dessin d'objet appris", "dessin jamais appris"  # motifs d'``identify_drawing``
DRAWINGS_PER_ITEM = 4  # dessins distincts gardés pour un même objet (au-delà : les suivants sont refusés)
MAX_DRAWINGS = 20_000
MAX_DRAWING_BLOB = 64 << 10  # octets du dessin compressé, avant décodage
ICON_CONFIDENCE = 0.95  # correspondance exacte non recoupée ; 1.0 est réservé au recoupement (Field)
EMPTY_CONFIDENCE = 0.9
MAX_ENTRIES = 200_000
PRINT = re.compile(r"[0-9a-f]{32}")
ITEM_ID = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")
LANG_KEY = re.compile(r"(item|block)\.([a-z0-9_-]+)\.([a-z0-9_/-]+)")  # sans point dans le chemin : ni .desc ni .effect
TOOLTIP_STYLE = TextStyle(color=(252, 252, 252), shadow=(62, 62, 62))

# Couleurs de formatage vanilla du nom d'une infobulle (rareté, mise en forme), noir excepté : encre et ombre y sont
# identiques. L'encre vanilla est ``0x00/0x55/0xAA/0xFF`` par canal et l'ombre ``encre >> 2``
# (``0x00/0x15/0x2A/0x3F``) ; la trame les rend ``0/84/168/252`` et ``0/21/41/62`` (mesuré en 1.20.6 : blanc, aqua,
# bleu, violet foncé). Toutes les couleurs de la palette n'emploient que ces quatre valeurs par canal. Le blanc garde
# ses plages mesurées d'origine.
_INK_RENDERED = {0x00: 0, 0x55: 84, 0xAA: 168, 0xFF: 252}
_SHADOW_RENDERED = {0x00: 0, 0x55 >> 2: 21, 0xAA >> 2: 41, 0xFF >> 2: 62}
_FORMAT_COLORS = {
    "dark_blue": (0x00, 0x00, 0xAA), "dark_green": (0x00, 0xAA, 0x00), "dark_aqua": (0x00, 0xAA, 0xAA),
    "dark_red": (0xAA, 0x00, 0x00), "dark_purple": (0xAA, 0x00, 0xAA), "gold": (0xFF, 0xAA, 0x00),
    "gray": (0xAA, 0xAA, 0xAA), "dark_gray": (0x55, 0x55, 0x55), "blue": (0x55, 0x55, 0xFF),
    "green": (0x55, 0xFF, 0x55), "aqua": (0x55, 0xFF, 0xFF), "red": (0xFF, 0x55, 0x55),
    "light_purple": (0xFF, 0x55, 0xFF), "yellow": (0xFF, 0xFF, 0x55),
}


def _exact_band(rgb):
    return rgb, rgb


# (nom, plage d'encre, plage d'ombre) : le blanc d'abord, avec ses plages mesurées.
TOOLTIP_COLORS = (
    ("white", ((239, 245, 252), TOOLTIP_STYLE.color), ((61, 62, 62), (62, 67, 73))),
    *((name, _exact_band(tuple(_INK_RENDERED[c] for c in rgb)),
       _exact_band(tuple(_SHADOW_RENDERED[c >> 2] for c in rgb))) for name, rgb in _FORMAT_COLORS.items()),
)


class CalibrationMismatch(Uncertain):
    """Calibration d'un autre profil client, d'une autre échelle ou d'une autre géométrie : inutilisable."""


# ---------------------------------------------------------------------------------------------------
# Géométrie et empreinte
# ---------------------------------------------------------------------------------------------------

Zone = tuple[int, int, int, int]  # x0, y0, x1, y1 en pixels d'interface depuis le coin de l'icône (x1, y1 exclus)


@dataclass(frozen=True)
class IconGeometry:
    """Disposition de l'icône d'une case à une échelle entière connue. Hypothèses à qualifier (voir le module)."""

    scale: int
    icon_cells: int = 16
    count_zone: Zone = (4, 8, 16, 16)  # deux chiffres de quantité, ombre comprise ; trois chiffres débordent
    durability_zone: Zone = (2, 13, 15, 15)  # fond noir et remplissage de la barre
    empty_colors: tuple[tuple[int, int, int], ...] = ((139, 139, 139),)  # fond uni d'une case vide
    min_colors: int = 2  # moins de couleurs visibles : région non informative, jamais apprise

    def __post_init__(self):
        def zone_ok(zone):
            return (isinstance(zone, tuple) and len(zone) == 4 and all(type(v) is int for v in zone)
                    and 0 <= zone[0] < zone[2] <= self.icon_cells and 0 <= zone[1] < zone[3] <= self.icon_cells)
        if (type(self.scale) is not int or not 1 <= self.scale <= 16
                or type(self.icon_cells) is not int or not 1 <= self.icon_cells <= 64
                or not zone_ok(self.count_zone) or not zone_ok(self.durability_zone)
                or not isinstance(self.empty_colors, tuple)
                or any(not (isinstance(c, tuple) and len(c) == 3 and all(type(v) is int and 0 <= v <= 255 for v in c))
                       for c in self.empty_colors)
                or type(self.min_colors) is not int or self.min_colors < 1):
            raise Uncertain("Géométrie d'icône invalide.")

    @property
    def icon_px(self):
        return self.icon_cells * self.scale

    @property
    def key(self):
        """Identifie ce qui change la valeur d'une empreinte (algorithme, tailles, zones neutralisées)."""
        text = f"{ALGORITHM}|{self.icon_cells}|{self.count_zone}|{self.durability_zone}"
        return hashlib.sha256(text.encode("ascii")).hexdigest()[:12]


@lru_cache(maxsize=32)
def _mask(geometry):
    """Pixels conservés (vrai) : toute l'icône sauf les zones neutralisées."""
    cells = np.ones((geometry.icon_cells, geometry.icon_cells), dtype=bool)
    for x0, y0, x1, y1 in (geometry.count_zone, geometry.durability_zone):
        cells[y0:y1, x0:x1] = False
    mask = np.repeat(np.repeat(cells, geometry.scale, axis=0), geometry.scale, axis=1)
    mask.setflags(write=False)
    return mask


@dataclass(frozen=True)
class IconPrint:
    """Empreinte d'une icône. ``exact`` : 128 bits hexadécimaux ; ``empty`` : région d'une couleur de fond ;
    ``informative`` : assez de couleurs visibles pour être apprise."""

    exact: str
    empty: bool
    informative: bool

    def __post_init__(self):
        if not isinstance(self.exact, str) or not PRINT.fullmatch(self.exact):
            raise Uncertain("Empreinte invalide.")


def fingerprint_icon(frame: FrameLike, rect: Rect, geometry: IconGeometry) -> IconPrint:
    """Empreinte exacte de la région ``rect`` (l'icône seule, ``icon_px`` de côté). ``Uncertain`` si la trame ou
    la région est invalide. Pure et déterministe."""
    if not frame_ok(frame) or not isinstance(rect, Rect) or not rect.within(frame.width, frame.height):
        raise Uncertain("Empreinte d'icône : trame invalide ou région hors de la trame.")
    size = geometry.icon_px
    if rect.width != size or rect.height != size:
        raise Uncertain("Empreinte d'icône : la région n'a pas la taille de l'icône à cette échelle.")
    pixels = np.frombuffer(frame.rgb, dtype=np.uint8, count=frame.width * frame.height * 3)
    region = pixels.reshape(frame.height, frame.width, 3)[rect.y:rect.bottom, rect.x:rect.right]
    first = region[0, 0]
    empty = bool((region == first).all()) and tuple(int(v) for v in first) in geometry.empty_colors
    mask = _mask(geometry)
    kept = region[mask]
    packed = (kept[:, 0].astype(np.uint32) << 16) | (kept[:, 1].astype(np.uint32) << 8) | kept[:, 2]
    informative = int(np.unique(packed).size) >= geometry.min_colors
    digest = hashlib.sha256()
    digest.update(f"{geometry.key}|{geometry.scale}|".encode("ascii"))
    digest.update(np.where(mask[:, :, None], region, 0).astype(np.uint8).tobytes())
    return IconPrint(digest.hexdigest()[:32], empty, informative)


# ---------------------------------------------------------------------------------------------------
# Dessin de l'objet (lecture sur un fond inconnu : barre rapide en vue de jeu)
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True, eq=False)
class IconDrawing:
    """Pixels de l'objet d'une icône : ceux de la région qui diffèrent du fond uni connu du menu, hors zones
    neutralisées (quantité, durabilité). ``index`` : positions (ligne par ligne, ``size`` x ``size``), ``rgb`` : leurs
    couleurs exactes. ``digest`` identifie le dessin ; ``encoded`` est sa forme persistée (zlib puis base64)."""

    size: int
    index: np.ndarray
    rgb: np.ndarray
    digest: str
    encoded: str

    def __eq__(self, other):
        return isinstance(other, IconDrawing) and self.digest == other.digest

    def __hash__(self):
        return hash(self.digest)


def _make_drawing(size, index, rgb):
    mask = np.zeros(size * size, dtype=bool)
    mask[index] = True
    digest = hashlib.sha256(size.to_bytes(2, "big") + index.astype("<i4").tobytes() + rgb.tobytes()).hexdigest()[:32]
    raw = size.to_bytes(2, "big") + np.packbits(mask).tobytes() + rgb.tobytes()
    return IconDrawing(size, index, rgb, digest, base64.b64encode(zlib.compress(raw, 9)).decode("ascii"))


def draw_icon(frame: FrameLike, rect: Rect, geometry: IconGeometry) -> IconDrawing | None:
    """Dessin de l'objet de la région ``rect`` d'une icône lue **dans un menu** (fond uni ``empty_colors``), ou
    ``None`` s'il est inutilisable : trame ou région invalide, moins de ``DRAWING_MIN_FRACTION`` des pixels conservés
    en pixels d'objet, ou moins de ``DRAWING_MIN_COLORS`` couleurs (une case de fond seul n'est jamais un objet).
    Pure et déterministe ; le contrôle que la case est bien identifiée (et stable) appartient à l'appelant."""
    if not frame_ok(frame) or not isinstance(rect, Rect) or not rect.within(frame.width, frame.height):
        return None
    size = geometry.icon_px
    if rect.width != size or rect.height != size:
        return None
    pixels = np.frombuffer(frame.rgb, dtype=np.uint8, count=frame.width * frame.height * 3)
    region = pixels.reshape(frame.height, frame.width, 3)[rect.y:rect.bottom, rect.x:rect.right].reshape(-1, 3)
    keep = _mask(geometry).reshape(-1)
    background = np.zeros(region.shape[0], dtype=bool)
    for color in geometry.empty_colors:
        background |= (region == np.array(color, dtype=np.uint8)).all(axis=1)
    index = np.flatnonzero(keep & ~background)
    if index.size < DRAWING_MIN_FRACTION * int(keep.sum()):
        return None
    rgb = np.ascontiguousarray(region[index])
    packed = (rgb[:, 0].astype(np.uint32) << 16) | (rgb[:, 1].astype(np.uint32) << 8) | rgb[:, 2]
    if np.unique(packed).size < DRAWING_MIN_COLORS:
        return None
    return _make_drawing(size, index, rgb)


@lru_cache(maxsize=4096)
def _decode_cached(blob):
    if not isinstance(blob, str) or len(blob) > MAX_DRAWING_BLOB * 2:
        raise Uncertain("Dessin d'icône illisible.")
    try:
        raw = zlib.decompress(base64.b64decode(blob.encode("ascii"), validate=True), bufsize=1 << 16)
    except (ValueError, zlib.error) as error:
        raise Uncertain("Dessin d'icône illisible.") from error
    if len(raw) < 2 or len(raw) > 2 + (1 << 21):
        raise Uncertain("Dessin d'icône illisible.")
    size = int.from_bytes(raw[:2], "big")
    if not 1 <= size <= 1024:
        raise Uncertain("Dessin d'icône illisible.")
    nbytes = -(-size * size // 8)
    mask = np.unpackbits(np.frombuffer(raw, dtype=np.uint8, count=nbytes, offset=2))[:size * size].astype(bool)
    index = np.flatnonzero(mask)
    if len(raw) != 2 + nbytes + 3 * index.size or not index.size:
        raise Uncertain("Dessin d'icône illisible.")
    rgb = np.frombuffer(raw, dtype=np.uint8, offset=2 + nbytes).reshape(-1, 3).copy()
    drawing = _make_drawing(size, index, rgb)
    return drawing


def _decode(blob):
    return _decode_cached(blob)


def _blob_ok(blob):
    try:
        _decode_cached(blob)
    except Uncertain:
        return False
    return True


def _drawing_matches(drawing, region):
    """Vrai si tous les pixels d'objet du dessin sont égaux à ceux de ``region`` (``size*size`` x 3)."""
    if region.shape[0] != drawing.size * drawing.size:
        return False
    head = drawing.index[::max(1, drawing.index.size // 16)]  # rejet rapide sur un échantillon
    if not (region[head] == drawing.rgb[::max(1, drawing.index.size // 16)]).all():
        return False
    return bool((region[drawing.index] == drawing.rgb).all())


def _nested(first, second):
    """Vrai si les pixels d'objet de l'un des deux dessins sont inclus dans ceux de l'autre avec les mêmes couleurs
    (le plus petit se retrouverait dans tout rendu du plus grand : il ne distingue plus l'objet)."""
    if first.size != second.size:
        return False
    small, big = (first, second) if first.index.size <= second.index.size else (second, first)
    position = np.searchsorted(big.index, small.index)
    position[position >= big.index.size] = big.index.size - 1
    return bool((big.index[position] == small.index).all() and (big.rgb[position] == small.rgb).all())


# ---------------------------------------------------------------------------------------------------
# Calibration
# ---------------------------------------------------------------------------------------------------

class LearnStatus(StrEnum):
    LEARNED = "learned"
    ALREADY_KNOWN = "already_known"
    COLLISION = "collision"  # la même empreinte désigne deux objets : inconnue désormais
    UNSTABLE = "unstable"  # empreinte différente avant et après le survol (reflet, animation, pile déplacée)
    NOT_INFORMATIVE = "not_informative"  # case vide ou région uniforme
    TOOLTIP_UNREADABLE = "tooltip_unreadable"
    NAME_UNKNOWN = "name_unknown"  # absent du fichier de langue (objet renommé, potion, mod sans langue)
    NAME_AMBIGUOUS = "name_ambiguous"  # le nom désigne plusieurs identifiants
    KNOWN_COLLISION = "known_collision"


@dataclass(frozen=True)
class LearnResult:
    status: LearnStatus
    item: str | None = None
    detail: str = ""

    @property
    def learned(self):
        return self.status in (LearnStatus.LEARNED, LearnStatus.ALREADY_KNOWN)


@dataclass(frozen=True)
class IconCalibration:
    """Empreinte -> identifiant, pour un profil client, une échelle et une géométrie donnés (immuable)."""

    profile: str  # ClientProfile.fingerprint
    scale: int
    geometry_key: str
    items: Mapping[str, str]
    collisions: frozenset[str] = frozenset()
    # Ajout additif : dessins appris dans un menu (``empreinte du dessin -> (objet, dessin encodé)``) et dessins en
    # collision (même dessin pour deux objets, ou dessin contenu dans celui d'un autre objet) : jamais utilisables.
    drawings: Mapping[str, tuple[str, str]] = field(default_factory=dict)
    drawing_collisions: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self):
        if (not isinstance(self.profile, str) or not re.fullmatch(r"[0-9a-f]{16}", self.profile)
                or type(self.scale) is not int or self.scale < 1 or not isinstance(self.geometry_key, str)
                or not re.fullmatch(r"[0-9a-f]{12}", self.geometry_key)):
            raise Uncertain("Calibration d'icônes invalide : profil, échelle ou géométrie.")
        items, collisions = dict(self.items), frozenset(self.collisions)
        if (len(items) + len(collisions) > MAX_ENTRIES
                or any(not isinstance(k, str) or not PRINT.fullmatch(k) or not isinstance(v, str)
                       or not ITEM_ID.fullmatch(v) for k, v in items.items())
                or any(not isinstance(k, str) or not PRINT.fullmatch(k) for k in collisions)
                or collisions & items.keys()):
            raise Uncertain("Calibration d'icônes invalide : entrées.")
        drawings = {k: (v[0], v[1]) for k, v in dict(self.drawings).items()}
        poisoned = dict(self.drawing_collisions)
        if (len(drawings) + len(poisoned) > MAX_DRAWINGS
                or any(not isinstance(k, str) or not PRINT.fullmatch(k) or not isinstance(v, tuple) or len(v) != 2
                       or not isinstance(v[0], str) or not ITEM_ID.fullmatch(v[0]) or not _blob_ok(v[1])
                       for k, v in drawings.items())
                or any(not isinstance(k, str) or not PRINT.fullmatch(k) or not _blob_ok(v) for k, v in poisoned.items())
                or drawings.keys() & poisoned.keys()):
            raise Uncertain("Calibration d'icônes invalide : dessins.")
        object.__setattr__(self, "items", MappingProxyType(items))
        object.__setattr__(self, "collisions", collisions)
        object.__setattr__(self, "drawings", MappingProxyType(drawings))
        object.__setattr__(self, "drawing_collisions", MappingProxyType(poisoned))

    @classmethod
    def empty(cls, profile, geometry):
        """Calibration vide pour un ``ClientProfile`` (échelle effective et packs connus exigés)."""
        if not profile.gui_scale.ok or not profile.resource_packs.ok:
            raise Uncertain("Calibration d'icônes impossible : échelle d'interface ou packs de ressources inconnus.")
        if profile.gui_scale.value != geometry.scale:
            raise CalibrationMismatch("Géométrie d'une autre échelle que celle du profil client.")
        return cls(profile.fingerprint, geometry.scale, geometry.key, {})

    def require_compatible(self, profile, geometry):
        """Lève ``CalibrationMismatch`` si la calibration n'est pas celle de ce profil, échelle et géométrie."""
        if self.profile != profile.fingerprint:
            raise CalibrationMismatch("Calibration d'un autre profil client (version, langue, échelle, packs…).")
        if self.scale != geometry.scale or self.geometry_key != geometry.key:
            raise CalibrationMismatch("Calibration d'une autre échelle ou d'une autre géométrie d'icône.")

    def lookup(self, exact):
        """``(item, None)``, ``(None, 'collision')`` ou ``(None, None)`` si jamais apprise."""
        if exact in self.collisions:
            return None, "collision"
        return self.items.get(exact), None

    def with_item(self, exact, item):
        """Nouvelle calibration avec ``exact -> item`` ; une empreinte déjà liée à un autre objet devient collision."""
        known = self.items.get(exact)
        if exact in self.collisions or known == item:
            return self
        if known is not None:
            items = {k: v for k, v in self.items.items() if k != exact}
            return dataclasses.replace(self, items=items, collisions=self.collisions | {exact})
        return dataclasses.replace(self, items={**self.items, exact: item})

    def with_drawing(self, item, drawing):
        """Nouvelle calibration qui mémorise le dessin ``drawing`` (``IconDrawing``) de ``item`` ; ``self`` s'il est
        déjà connu, refusé (``item`` hors format, dessin trop pauvre) ou si l'objet a déjà ``DRAWINGS_PER_ITEM``
        dessins distincts. Deux dessins différents d'un même objet sont gardés tous les deux (chacun se compare
        exactement). Un même dessin pour deux objets, ou un dessin dont les pixels d'objet sont inclus, à couleurs
        égales, dans ceux d'un autre objet (ou l'inverse), est une collision : les deux dessins deviennent
        inutilisables pour toujours."""
        if not isinstance(drawing, IconDrawing) or not isinstance(item, str) or not ITEM_ID.fullmatch(item):
            return self
        digest = drawing.digest
        if digest in self.drawing_collisions:
            return self
        known = self.drawings.get(digest)
        if known is not None:
            if known[0] == item:
                return self
            return self._poison({digest: known[1]})
        if sum(1 for owner, _ in self.drawings.values() if owner == item) >= DRAWINGS_PER_ITEM:
            return self
        nested = {key: blob for key, (owner, blob) in self.drawings.items()
                  if owner != item and _nested(drawing, _decode(blob))}
        calibration = dataclasses.replace(self, drawings={**self.drawings, digest: (item, drawing.encoded)})
        if nested:
            calibration = calibration._poison({digest: drawing.encoded, **nested})
        return calibration

    def _poison(self, entries):
        drawings = {k: v for k, v in self.drawings.items() if k not in entries}
        return dataclasses.replace(self, drawings=drawings, drawing_collisions={**self.drawing_collisions, **entries})

    def identify_drawing(self, frame, rect, geometry):
        """``(objet, motif)`` d'une case lue **sans connaître son fond** : seuls les pixels d'objet des dessins appris
        sont comparés (exactement), le reste de la case est ignoré. ``(None, motif)`` sauf si exactement un objet
        a un dessin appris dont tous les pixels sont égaux à ceux de la case, hors zones neutralisées. Jamais deviné :
        aucun dessin, plusieurs objets, ou un dessin en collision qui correspond aussi => ``None``."""
        if not frame_ok(frame) or not isinstance(rect, Rect) or not rect.within(frame.width, frame.height):
            return None, "trame ou région invalide"
        if rect.width != geometry.icon_px or rect.height != geometry.icon_px:
            return None, "la région n'a pas la taille de l'icône à cette échelle"
        if not self.drawings and not self.drawing_collisions:
            return None, NO_DRAWING
        pixels = np.frombuffer(frame.rgb, dtype=np.uint8, count=frame.width * frame.height * 3)
        region = pixels.reshape(frame.height, frame.width, 3)[rect.y:rect.bottom, rect.x:rect.right].reshape(-1, 3)
        items = set()
        for item, blob in self.drawings.values():
            if _drawing_matches(_decode(blob), region):
                items.add(item)
        if any(_drawing_matches(_decode(blob), region) for blob in self.drawing_collisions.values()):
            return None, "dessin en collision : objet indécidable"
        if not items:
            return None, UNKNOWN_DRAWING
        if len(items) > 1:
            return None, "dessins de plusieurs objets compatibles : objet indécidable"
        return next(iter(items)), "dessin exact de l'objet (calibration)"

    def to_dict(self):
        data = {"format": CALIBRATION_FORMAT, "algorithm": ALGORITHM, "profile": self.profile, "scale": self.scale,
                "geometry": self.geometry_key, "items": dict(sorted(self.items.items())),
                "collisions": sorted(self.collisions)}
        if self.drawings or self.drawing_collisions:  # clés additives : absentes d'une calibration sans dessins
            data["drawings"] = {k: [v[0], v[1]] for k, v in sorted(self.drawings.items())}
            data["drawing_collisions"] = dict(sorted(self.drawing_collisions.items()))
        return data

    @classmethod
    def from_dict(cls, data):
        """Lecture stricte : format, algorithme, clés et valeurs exacts, sinon ``Uncertain`` (jamais réparé)."""
        keys = {"format", "algorithm", "profile", "scale", "geometry", "items", "collisions"}
        extra = {"drawings", "drawing_collisions"}
        if not isinstance(data, dict) or not keys <= set(data) <= keys | extra:
            raise Uncertain("Calibration d'icônes : structure inattendue.")
        if type(data["format"]) is not int or data["format"] != CALIBRATION_FORMAT or data["algorithm"] != ALGORITHM:
            raise Uncertain("Calibration d'icônes : format ou algorithme non pris en charge.")
        if not isinstance(data["items"], dict) or not isinstance(data["collisions"], list):
            raise Uncertain("Calibration d'icônes : entrées de type inattendu.")
        drawings, poisoned = data.get("drawings", {}), data.get("drawing_collisions", {})
        if (not isinstance(drawings, dict) or not isinstance(poisoned, dict)
                or any(not isinstance(v, list) or len(v) != 2 for v in drawings.values())):
            raise Uncertain("Calibration d'icônes : dessins de type inattendu.")
        return cls(data["profile"], data["scale"], data["geometry"], data["items"], frozenset(data["collisions"]),
                   {k: (v[0], v[1]) for k, v in drawings.items()}, poisoned)


# ---------------------------------------------------------------------------------------------------
# Lecteur
# ---------------------------------------------------------------------------------------------------

class FingerprintIconReader:
    """``IconReader`` par empreintes exactes. ``rect`` : l'icône (``geometry.icon_px`` de côté), pas la case entière.

    Si ``profile`` est fourni, la calibration doit être celle de ce profil (sinon ``CalibrationMismatch``).
    """

    def __init__(self, geometry, calibration, *, profile=None):
        if not isinstance(geometry, IconGeometry) or not isinstance(calibration, IconCalibration):
            raise Uncertain("Lecteur d'icônes : géométrie ou calibration invalide.")
        if profile is not None:
            calibration.require_compatible(profile, geometry)
        elif calibration.scale != geometry.scale or calibration.geometry_key != geometry.key:
            raise CalibrationMismatch("Calibration d'une autre échelle ou d'une autre géométrie d'icône.")
        self.geometry, self.calibration, self._profile = geometry, calibration, profile

    def with_calibration(self, calibration):
        """Lecteur de même géométrie avec une calibration enrichie (même vérification)."""
        return FingerprintIconReader(self.geometry, calibration, profile=self._profile)

    def fingerprint(self, frame, rect):
        return fingerprint_icon(frame, rect, self.geometry)

    def identify(self, frame: FrameLike, rect: Rect, *, captured_at: float) -> Field[str | None]:
        try:
            icon = fingerprint_icon(frame, rect, self.geometry)
        except Uncertain as error:
            return Field.unknown(Quality.UNREADABLE, captured_at, str(error))
        return self.identify_print(icon, captured_at)

    def identify_drawing(self, frame: FrameLike, rect: Rect, *, captured_at: float) -> Field[str | None]:
        """Objet d'une case lue sur un fond **inconnu** (barre rapide en vue de jeu) par son seul dessin appris
        dans un menu (``IconCalibration.identify_drawing``). Jamais vide : une case de fond seul n'est pas décidée
        ici. Inconnu (``UNREADABLE``, motif explicite) sauf si exactement un objet correspond."""
        item, why = self.calibration.identify_drawing(frame, rect, self.geometry)
        if item is None:
            return Field.unknown(Quality.UNREADABLE, captured_at, why)
        return Field.valid(item, Source.SCREEN, ICON_CONFIDENCE, captured_at, why)

    def with_drawings(self, drawings):
        """Calibration enrichie des dessins ``(objet, IconDrawing)`` lus dans un menu, ``None`` si rien ne change :
        l'appelant l'adopte (``with_calibration``) et la persiste."""
        enriched = self.calibration
        for item, drawing in drawings:
            enriched = enriched.with_drawing(item, drawing)
        return None if enriched is self.calibration else enriched

    def identify_print(self, icon, captured_at):
        if icon.empty:
            return Field.valid(None, Source.SCREEN, EMPTY_CONFIDENCE, captured_at, "case vide : fond uni")
        item, problem = self.calibration.lookup(icon.exact)
        if problem:
            return Field.unknown(Quality.UNREADABLE, captured_at, "collision d'empreintes : objet indécidable")
        if item is None:
            return Field.unknown(Quality.UNREADABLE, captured_at, "icône jamais apprise")
        return Field.valid(item, Source.SCREEN, ICON_CONFIDENCE, captured_at, "empreinte exacte (calibration)")


# ---------------------------------------------------------------------------------------------------
# Apprentissage par survol : décision et traitement (aucune entrée envoyée ici)
# ---------------------------------------------------------------------------------------------------

def normalize_name(name):
    """Nom d'objet comparable : espaces de bord retirés ; la casse et les accents sont conservés (exact)."""
    return name.strip() if isinstance(name, str) else ""


@dataclass(frozen=True)
class ItemNames:
    """Nom affiché -> identifiants possibles, dans la langue du fichier de langue lu."""

    by_name: Mapping[str, tuple[str, ...]]

    def __post_init__(self):
        object.__setattr__(self, "by_name", MappingProxyType({k: tuple(v) for k, v in dict(self.by_name).items()}))

    def ids(self, name):
        return self.by_name.get(normalize_name(name), ())


def item_names_from_lang(lang: Mapping[str, str], *, ignore: Callable[[str], bool] | Sequence[str] = ()) -> ItemNames:
    """Table nom -> identifiants depuis un fichier de langue (clés ``item.<espace>.<chemin>`` et
    ``block.<espace>.<chemin>`` ; les clés à sous-chemin, comme ``.desc`` ou ``.effect``, et les valeurs à
    paramètres ``%`` sont ignorées). ``ignore`` retire des identifiants non obtenables (liste ou prédicat),
    par exemple une variante murale qui porte le même nom qu'un objet. Un nom partagé par plusieurs
    identifiants reste ambigu : ``learn_from_hover`` le refuse."""
    skip = ignore if callable(ignore) else frozenset(ignore).__contains__
    names: dict[str, set[str]] = {}
    for key, value in lang.items():
        match = LANG_KEY.fullmatch(key) if isinstance(key, str) and isinstance(value, str) else None
        if not match or "%" in value or not normalize_name(value):
            continue
        item = f"{match.group(2)}:{match.group(3)}"
        if not skip(item):
            names.setdefault(normalize_name(value), set()).add(item)
    return ItemNames({name: tuple(sorted(ids)) for name, ids in names.items()})


TOOLTIP_TOP_BORDER = ((37, 2, 92), (46, 10, 101))
TOOLTIP_REACH = 40  # px GUI : fenêtre de recherche verticale autour du curseur
TOOLTIP_DEFAULT_DX = 12  # px GUI : décalage horizontal du positionneur vanilla par défaut


def _rgb_band(rgb, low, high):
    """Pixels dans la plage ; ``low`` et ``high`` peuvent aussi être des tableaux diffusables par ligne."""
    red, green, blue = np.moveaxis(rgb, -1, 0)
    low, high = np.asarray(low), np.asarray(high)
    return ((red >= low[..., 0]) & (red <= high[..., 0]) & (green >= low[..., 1]) & (green <= high[..., 1])
            & (blue >= low[..., 2]) & (blue <= high[..., 2]))


# Le fond de l'infobulle vanilla (0xF0100010) puis son liseré (alpha 0x50) sont dessinés par-dessus ce que la
# trame montrait déjà : chaque canal du liseré vaut donc ``a*liseré + (1-a)*(0.941*fond + 0.059*dessous)`` avec un
# dessous inconnu mais compris entre 0 et 255. Cette enveloppe explique la couleur d'un liseré posé sur des icônes
# voisines et sert de tolérance : aucune couleur hors d'elle n'est acceptée.
_TOOLTIP_BACKGROUND = (16, 0, 16)
_TOOLTIP_BACKGROUND_ALPHA = 0xF0 / 255
_TOOLTIP_BORDER_ALPHA = 0x50 / 255
_BLEND_MARGIN = 1.5  # arrondis de deux mélanges successifs sur 8 bits


def _blend_envelope(border_colors, *, background=False):
    """Plage ``(bas, haut)`` par canal d'un pixel du fond (ou d'un liseré de couleurs données) sur un dessous
    quelconque."""
    low, high = [], []
    for channel in range(3):
        values = []
        for border in border_colors or [None]:
            for under in (0, 255):
                value = (_TOOLTIP_BACKGROUND[channel] * _TOOLTIP_BACKGROUND_ALPHA
                         + under * (1 - _TOOLTIP_BACKGROUND_ALPHA))
                if not background:
                    value = (border[channel] * _TOOLTIP_BORDER_ALPHA + value * (1 - _TOOLTIP_BORDER_ALPHA))
                values.append(value)
        low.append(max(0, int(np.floor(min(values) - _BLEND_MARGIN))))
        high.append(min(255, int(np.ceil(max(values) + _BLEND_MARGIN))))
    return tuple(low), tuple(high)


# Liserés vanilla : haut 0x505000FF, bas 0x5028007F, montants dégradés entre les deux.
_BORDER_TOP, _BORDER_BOTTOM = (80, 0, 255), (40, 0, 127)
_BLENDED_TOP = _blend_envelope([_BORDER_TOP])
_BLENDED_BOTTOM = _blend_envelope([_BORDER_BOTTOM])
_BLENDED_BACKGROUND = _blend_envelope([], background=True)


def _side_envelope(rows, scale, height, *, multiline=False):
    """Plages ``(bas, haut)`` par ligne de pixels d'un montant : le dégradé du liseré suit la hauteur, avec une
    marge d'une ligne GUI de part et d'autre pour la position exacte de ses extrémités.

    ``multiline`` : infobulle à plusieurs lignes. Le dégradé vanilla va d'une ligne GUI et demie au-dessus du texte
    à autant sous sa dernière ligne, sur toute la hauteur du cadre (``rows + 3`` lignes) : la position de chaque
    ligne se calcule sur cette hauteur, avec une marge d'une ligne et demie (extrémités du dégradé incertaines)."""
    # Une ligne non couverte par une ligne GUI entière reste hors plage : refusée plutôt qu'indéterminée.
    low, high = np.full((height, 3), 256, int), np.full((height, 3), -1, int)
    for row in range(rows):
        if multiline:
            start, end = max(0, (row + 2 - 1.5) / (rows + 3)), min(1, (row + 2 + 1.5) / (rows + 2))
        else:
            start, end = max(0, (row - 1) / (rows + 1)), min(1, (row + 2) / (rows + 1))
        colors = [tuple(a + (b - a) * at for a, b in zip(_BORDER_TOP, _BORDER_BOTTOM, strict=True))
                  for at in (start, end)]
        band = _blend_envelope(colors)
        low[row * scale:(row + 1) * scale], high[row * scale:(row + 1) * scale] = band
    return low[:, None, :], high[:, None, :]


def _rgb_in_any(rgb, *bands):
    result = _rgb_band(rgb, *bands[0])
    for band in bands[1:]:
        result = result | _rgb_band(rgb, *band)
    return result


_LEFT_SIDE_BANDS = (((26, 2, 56), (41, 8, 91)), ((30, 7, 83), (41, 35, 98)))
_RIGHT_SIDE_BAND = ((28, 2, 59), (41, 8, 91))
_BLENDED_SIDE = _blend_envelope([_BORDER_TOP, _BORDER_BOTTOM])  # toute la hauteur du dégradé, sur un dessous quelconque


def _tooltip_borders_match(pixels, rect, scale, *, full_width=False, multiline=False):
    """Les quatre liserés entourent la zone de texte ``rect`` (toutes ses lignes). ``multiline`` : dégradé des
    montants d'une infobulle de plusieurs lignes."""
    x, y, right, bottom = rect.x, rect.y, rect.right, rect.bottom
    if (x < 3 * scale or y < 3 * scale or right + scale > pixels.shape[1]
            or bottom + 2 * scale > pixels.shape[0]):
        return False
    # Le liseré horizontal peut joindre les montants ou s'arrêter à la largeur du texte.
    start, end = (x - 3 * scale, right + scale) if full_width else (x, right)
    lower = pixels[bottom + scale:bottom + 2 * scale, start:end]
    if not _rgb_in_any(lower, ((25, 2, 52), (33, 23, 81)), _BLENDED_BOTTOM).all():
        return False
    upper = pixels[y - 3 * scale:y - 2 * scale, start:end]
    if not _rgb_in_any(upper, TOOLTIP_TOP_BORDER, _BLENDED_TOP).all():
        return False
    left = pixels[y:bottom, x - 3 * scale:x - 2 * scale]
    right_edge = pixels[y:bottom, right:right + scale]
    side = _side_envelope((bottom - y) // scale, scale, bottom - y, multiline=multiline)
    # Chaque côté accepte les plages mesurées d'origine ou l'enveloppe du mélange avec ce qui est dessous.
    # Les deux plages mesurées du montant gauche couvrent les teintes sans étendre les autres liserés.
    return bool((_rgb_in_any(left, *_LEFT_SIDE_BANDS) | _rgb_in_any(left, side)).all()
                and (_rgb_band(right_edge, *_RIGHT_SIDE_BAND) | _rgb_in_any(right_edge, side)).all())


def _tooltip_frame_rows(pixels, rect, scale, *, full_width=False):
    """Hauteurs de la zone de texte (en lignes GUI) pour lesquelles le cadre est complet : ``rect`` donne la
    première ligne, de ``L`` lignes GUI (glyphe et ombre : 9 en vanilla). Une ligne : celle de ``rect`` (liseré bas
    juste dessous). Plusieurs lignes : ``(L + 1) * n + 1`` lignes pour ``n`` lignes de texte, soit 10 par ligne en
    vanilla (le titre ajoute 2 et la dernière ligne n'ajoute pas son interligne), au moins deux lignes. Une
    infobulle plus haute que la trame ou dont aucun liseré bas ne tombe sur ces hauteurs n'a aucune hauteur."""
    found = []
    if _tooltip_borders_match(pixels, rect, scale, full_width=full_width):
        found.append(rect.height // scale)
    pitch = rect.height // scale + 1
    rows = 2 * pitch + 1
    while rect.y + (rows + 2) * scale <= pixels.shape[0]:
        area = Rect(rect.x, rect.y, rect.width, rows * scale)
        if _tooltip_borders_match(pixels, area, scale, full_width=full_width, multiline=True):
            found.append(rows)
        rows += pitch
    return found


def _read_common_tooltip(frame, rect, reader, captured_at):
    """Nom de la première ligne d'une infobulle vanilla mesurée (une ou plusieurs lignes), d'une couleur de la
    palette de formatage, avec son ombre exacte. ``rect`` couvre cette première ligne."""
    scale = reader.scale

    def unreadable(detail):
        return Field.unknown(Quality.UNREADABLE, captured_at, detail)

    if not frame_ok(frame) or not isinstance(rect, Rect):
        return unreadable("trame ou région d'infobulle invalide")
    height, width = rect.height // scale, rect.width // scale
    x, y, right, bottom = rect.x, rect.y, rect.right, rect.bottom
    if (rect.height != reader.line_height or rect.width % scale or width < 3
            or x < 3 * scale or y < 3 * scale
            or right + scale > frame.width or bottom + 2 * scale > frame.height):
        return unreadable("cadre complet de l'infobulle absent de la trame")

    pixels = np.frombuffer(frame.rgb, dtype=np.uint8, count=frame.width * frame.height * 3)
    pixels = pixels.reshape(frame.height, frame.width, 3)
    # Le liseré du bas confirme que d'autres lignes ne sont pas cachées par le recadrage ; une infobulle de plusieurs
    # lignes est reconnue entière (cadre unique), jamais sur sa seule première ligne.
    rows = _tooltip_frame_rows(pixels, rect, scale)
    if not rows:
        return unreadable("liserés de l'infobulle à une ligne non vérifiés")
    if len(rows) > 1:
        return unreadable("plusieurs hauteurs de cadre compatibles : ambigu")
    multiline = rows[0] != height

    line = pixels[y:bottom, x:right].reshape(height, scale, width, scale, 3)
    background = _rgb_in_any(line, ((18, 3, 18), (30, 23, 47)), _BLENDED_BACKGROUND)
    if multiline:
        # L'interligne du titre est vide : rien ne prolonge la première ligne vers les suivantes.
        gap = pixels[bottom:bottom + 3 * scale, x:right]
        if not _rgb_in_any(gap, ((18, 3, 18), (30, 23, 47)), _BLENDED_BACKGROUND).all():
            return unreadable("interligne de l'infobulle non vide sous la première ligne")
    # La teinte locale mesurée varie au sein d'une cellule. Chacun de ses sous-pixels doit
    # rester dans la même classe, sans vote ni correction de la forme des lettres.
    inked = [(name, ink, shadow) for name, ink, shadow in TOOLTIP_COLORS if _rgb_band(line, *ink).any()]
    readings, failures = [], []
    for _name, ink_band, shadow_band in inked or TOOLTIP_COLORS[:1]:
        ink_pixels = _rgb_band(line, *ink_band)
        shadow_pixels = _rgb_band(line, *shadow_band)
        if not (ink_pixels | shadow_pixels | background).all():
            failures.append(unreadable("couleur non reconnue dans l'infobulle"))
            continue
        ink = ink_pixels.all(axis=(1, 3))
        shadow = shadow_pixels.all(axis=(1, 3))
        if (not np.array_equal(ink, ink_pixels.any(axis=(1, 3)))
                or not np.array_equal(shadow, shadow_pixels.any(axis=(1, 3)))):
            failures.append(unreadable("cellule d'encre ou d'ombre partiellement masquée"))
            continue
        expected_shadow = np.zeros_like(ink)
        expected_shadow[1:, 1:] = ink[:-1, :-1]
        if ink[-1].any() or not np.array_equal(shadow, expected_shadow & ~ink):
            failures.append(unreadable("l'ombre ne correspond pas à l'encre de l'infobulle"))
            continue
        text = reader.read_mask(ink[:-1], captured_at=captured_at)
        if text.ok:
            advance = sum(reader.font.glyphs[ch].advance for ch in text.value) + 2
            if advance > width or (advance != width and not multiline):
                failures.append(unreadable("avance des glyphes incompatible avec les liserés de l'infobulle"))
                continue
        (readings if text.ok else failures).append(text)
    if len(readings) == 1:
        return readings[0]
    if readings:
        return unreadable("plusieurs couleurs d'encre lisent un nom : ambigu")
    return failures[0]


def read_tooltip_name(frame, rect, readers, *, captured_at) -> Field[str]:
    """Nom de la première ligne d'une infobulle, lu par un ou plusieurs ``TemplateGlyphReader`` (un par couleur
    de rareté). Au moins un doit lire ; toutes les lectures réussies doivent concorder, sinon illisible. Un nom
    personnalisé (italique) ne correspond pas aux gabarits droits : illisible, donc jamais pris pour un objet.

    Pour ``TOOLTIP_STYLE``, ``rect`` couvre la première ligne à partir de l'origine du texte jusqu'au liseré droit
    exclu. Ce style exige que le cadre complet de l'infobulle soit visible, d'une ou plusieurs lignes à la hauteur
    vanilla (cadre unique), et que la première ligne soit entièrement lue dans une seule couleur de formatage
    (``TOOLTIP_COLORS``) avec son ombre exacte ; les lignes suivantes ne sont pas lues.
    """
    results = [_read_common_tooltip(frame, rect, reader, captured_at)
               if isinstance(reader, TemplateGlyphReader) and reader.style == TOOLTIP_STYLE
               else reader.read_text(frame, rect, captured_at=captured_at)
               for reader in readers]
    texts = {normalize_name(r.value) for r in results if r.ok}
    if len(texts) == 1 and next(iter(texts)):
        return Field.valid(texts.pop(), Source.SCREEN, ICON_CONFIDENCE, captured_at, "nom d'infobulle")
    if len(texts) > 1:
        return Field.unknown(Quality.UNREADABLE, captured_at, "lectures de l'infobulle discordantes")
    unreadable = next((r for r in results if r.quality is Quality.UNREADABLE), None)
    return unreadable or Field.unknown(Quality.MASKED, captured_at, "nom d'infobulle illisible")


def _top_border_candidates(pixels, cursor_xy, scale):
    """Segments de liseré haut dont un bord est à la distance attendue du curseur : ``(y, x, droite, pleine
    largeur)`` de la première ligne de texte. Le texte débute normalement à 12 px GUI à droite du curseur ;
    l'infobulle peut passer à gauche ou remonter si elle déborde."""
    cx, cy = cursor_xy
    height, width = pixels.shape[:2]
    top, bottom = max(0, cy - TOOLTIP_REACH * scale), min(height, cy + TOOLTIP_REACH * scale)
    mask = _rgb_in_any(pixels[top:bottom], TOOLTIP_TOP_BORDER, _BLENDED_TOP)
    minimum, slack = 3 * scale, 2 * scale
    for row in np.flatnonzero(mask.sum(axis=1) >= minimum):
        y = top + int(row) + 3 * scale
        edges = np.flatnonzero(np.diff(np.r_[False, mask[row], False]))
        for start, end in zip(edges[::2], edges[1::2], strict=True):
            start, end = int(start), int(end)
            if (end - start) % scale:
                continue
            for x, right in ((start + 3 * scale, end - scale), (start, end)):
                if right - x < minimum:
                    continue
                on_right = abs(x - (cx + TOOLTIP_DEFAULT_DX * scale)) <= slack
                on_left = abs(right - (cx - TOOLTIP_DEFAULT_DX * scale)) <= slack + 3 * scale
                if on_right or on_left:
                    yield y, x, right, x != start


def locate_tooltip(frame, cursor_xy, scale, line_height) -> tuple[Rect | None, str]:
    """Repère un cadre violet complet, d'une ou plusieurs lignes, dont l'un des bords est à la distance attendue du
    curseur, et rend sa **première ligne** de texte.

    Le texte débute normalement à 12 px GUI à droite du curseur. L'infobulle peut passer à gauche ou remonter
    si elle déborde. Deux cadres à la distance attendue sont ambigus, même s'ils ont la même largeur ; un même
    cadre compatible avec deux hauteurs l'est aussi. Une infobulle à plusieurs lignes n'est reconnue que si son
    liseré bas tombe sur la hauteur vanilla de ses lignes (``_tooltip_frame_rows``).
    """
    if (not frame_ok(frame) or type(scale) is not int or scale < 1 or type(line_height) is not int
            or line_height < scale or line_height % scale or not isinstance(cursor_xy, tuple)
            or len(cursor_xy) != 2 or any(type(coord) is not int for coord in cursor_xy)):
        return None, "trame, échelle ou curseur invalide"
    cx, cy = cursor_xy
    if not (0 <= cx < frame.width and 0 <= cy < frame.height):
        return None, "curseur hors de la trame"
    pixels = np.frombuffer(frame.rgb, dtype=np.uint8, count=frame.width * frame.height * 3)
    pixels = pixels.reshape(frame.height, frame.width, 3)
    found = None
    for y, x, right, full_width in _top_border_candidates(pixels, cursor_xy, scale):
        rect = Rect(x, y, right - x, line_height)
        rows = _tooltip_frame_rows(pixels, rect, scale, full_width=full_width)
        if len(rows) > 1 or (rows and found is not None):
            return None, "plusieurs cadres d'infobulle candidats : ambigu"
        if rows:
            found = rect
    if found is None:
        return None, "aucun cadre d'infobulle complet près du curseur"
    return found, "cadre d'infobulle repéré"


def has_tooltip_frame(frame, cursor_xy, scale) -> bool:
    """Vrai si un cadre d'infobulle (liseré haut près du curseur et montants à gauche et à droite sous lui) est
    visible, **quelle que soit sa hauteur et la lisibilité de son texte**. Ne lit aucun nom : sert seulement à
    expliquer qu'une infobulle recouvre le menu, par exemple pour autoriser le retour du pointeur."""
    if (not frame_ok(frame) or type(scale) is not int or scale < 1 or not isinstance(cursor_xy, tuple)
            or len(cursor_xy) != 2 or any(type(coord) is not int for coord in cursor_xy)
            or not (0 <= cursor_xy[0] < frame.width and 0 <= cursor_xy[1] < frame.height)):
        return False
    pixels = np.frombuffer(frame.rgb, dtype=np.uint8, count=frame.width * frame.height * 3)
    pixels = pixels.reshape(frame.height, frame.width, 3)
    for y, x, right, _full_width in _top_border_candidates(pixels, cursor_xy, scale):
        stop = y + 8 * scale
        if x < 3 * scale or y < 3 * scale or right + scale > frame.width or stop > frame.height:
            continue
        left, right_edge = pixels[y:stop, x - 3 * scale:x - 2 * scale], pixels[y:stop, right:right + scale]
        if (_rgb_in_any(left, *_LEFT_SIDE_BANDS, _BLENDED_SIDE).all()
                and _rgb_in_any(right_edge, _RIGHT_SIDE_BAND, _BLENDED_SIDE).all()):
            return True
    return False


def read_hover_tooltip(frame, cursor_xy, readers, *, captured_at) -> Field[str]:
    """Nom d'une infobulle ordinaire d'une trame de survol, avec vérification du cadre et de la ligne."""
    readers = [r for r in readers if isinstance(r, TemplateGlyphReader) and r.style == TOOLTIP_STYLE]
    if not readers or len({(r.scale, r.line_height) for r in readers}) != 1:
        return Field.unknown(Quality.UNREADABLE, captured_at, "aucun lecteur de texte cohérent pour l'infobulle")
    rect, detail = locate_tooltip(frame, cursor_xy, readers[0].scale, readers[0].line_height)
    if rect is None:
        return Field.unknown(Quality.MASKED, captured_at, detail)
    return read_tooltip_name(frame, rect, readers, captured_at=captured_at)


class ConfirmStatus(StrEnum):
    CONFIRMED = "confirmed"
    MISMATCH = "mismatch"  # l'infobulle nomme un autre objet
    TOOLTIP_UNREADABLE = "tooltip_unreadable"
    NAME_UNKNOWN = "name_unknown"  # nom absent du fichier de langue : renommé, enchanté, potion, mod sans langue
    NAME_AMBIGUOUS = "name_ambiguous"  # le nom désigne plusieurs identifiants


@dataclass(frozen=True)
class ConfirmResult:
    status: ConfirmStatus
    detail: str = ""

    @property
    def confirmed(self):
        return self.status is ConfirmStatus.CONFIRMED


def confirm_item_name(item: str, tooltip: Field[str], names: ItemNames) -> ConfirmResult:
    """Confirme l'identifiant ``item`` (lot ID4, I4) par le nom d'infobulle : accord seulement si le nom lu désigne
    **exactement** cet identifiant dans le fichier de langue. Illisible, inconnu, ambigu ou différent : refus (jamais
    de devinette, jamais un « presque »)."""
    if not tooltip.ok or not tooltip.value:
        return ConfirmResult(ConfirmStatus.TOOLTIP_UNREADABLE, tooltip.evidence or "nom d'infobulle illisible")
    ids = names.ids(tooltip.value)
    if not ids:
        return ConfirmResult(ConfirmStatus.NAME_UNKNOWN, "nom d'infobulle absent du fichier de langue")
    if len(ids) > 1:
        return ConfirmResult(ConfirmStatus.NAME_AMBIGUOUS, f"le nom d'infobulle désigne {len(ids)} identifiants")
    if ids[0] != item:
        return ConfirmResult(ConfirmStatus.MISMATCH, f"l'infobulle nomme {ids[0]}, la lecture donnait {item}")
    return ConfirmResult(ConfirmStatus.CONFIRMED, f"l'infobulle nomme {item}")


def plan_hovers(slots: Sequence[tuple[int, IconPrint]], calibration: IconCalibration, *,
                attempted: frozenset[str] = frozenset(), limit: int = 4) -> tuple[int, ...]:
    """Indices de cases à survoler : une seule case par empreinte inconnue (ni vide, ni apprise, ni en collision,
    ni déjà tentée), informative, dans l'ordre des cases, au plus ``limit``. Décision pure, aucun envoi."""
    chosen, seen = [], set()
    for index, icon in slots:
        if (icon.empty or not icon.informative or icon.exact in seen or icon.exact in attempted
                or icon.exact in calibration.collisions or icon.exact in calibration.items):
            continue
        seen.add(icon.exact)
        chosen.append(index)
        if len(chosen) >= limit:
            break
    return tuple(chosen)


def select_hovers(*args, **kwargs):
    """Alias de ``plan_hovers`` pour ``runtime/`` (qui n'importe aucun ``plan_*`` : les décisions restent dans src)."""
    return plan_hovers(*args, **kwargs)


def learn_from_hover(calibration: IconCalibration, before: IconPrint, after: IconPrint, tooltip: Field[str],
                     names: ItemNames) -> tuple[IconCalibration, LearnResult]:
    """Associe l'empreinte d'une case au nom lu dans l'infobulle de son survol, puis à un identifiant.

    ``before`` et ``after`` : empreintes de la même case hors survol, avant puis après (trames distinctes du
    survol, curseur ailleurs) ; elles doivent être identiques. Retourne la calibration (inchangée si l'on ne
    peut rien conclure) et le résultat. Ne devine jamais : nom illisible, absent, ambigu ou empreinte en
    collision => rien n'est appris.
    """
    if before.empty or after.empty or not before.informative or not after.informative:
        return calibration, LearnResult(LearnStatus.NOT_INFORMATIVE, detail="case vide ou région uniforme")
    if before.exact != after.exact:
        return calibration, LearnResult(LearnStatus.UNSTABLE, detail="empreinte changée entre avant et après")
    if before.exact in calibration.collisions:
        return calibration, LearnResult(LearnStatus.KNOWN_COLLISION, detail="empreinte déjà en collision")
    if not tooltip.ok or not tooltip.value:
        return calibration, LearnResult(LearnStatus.TOOLTIP_UNREADABLE, detail=tooltip.evidence)
    ids = names.ids(tooltip.value)
    if not ids:
        return calibration, LearnResult(LearnStatus.NAME_UNKNOWN, detail="nom absent du fichier de langue")
    if len(ids) > 1:
        return calibration, LearnResult(LearnStatus.NAME_AMBIGUOUS, detail=f"{len(ids)} identifiants possibles")
    item = ids[0]
    known = calibration.items.get(before.exact)
    if known == item:
        return calibration, LearnResult(LearnStatus.ALREADY_KNOWN, item)
    updated = calibration.with_item(before.exact, item)
    if known is not None:
        return updated, LearnResult(LearnStatus.COLLISION, None, f"{known} et {item} partagent une empreinte")
    return updated, LearnResult(LearnStatus.LEARNED, item)
