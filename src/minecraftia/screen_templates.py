"""Gabarits d'objets plats calculés depuis les ressources du client (lot ID1, sections 4.1 et 5.1 à 5.5 de
docs/identification-objets.md).

Module pur (numpy seulement, aucun import de ``runtime/``) : l'accès aux fichiers du client et le décodeur PNG
sont **injectés** par l'appelant.

- ``read(chemin) -> bytes | None`` (ou un mapping chemin -> octets) : lecture seule de ``assets/<espace>/...``
  (jar du client, pack, mod, dossier). ``None`` = fichier absent.
- ``decode(octets) -> PixelSheet`` : tout objet ayant ``width``, ``height``, ``channels`` (1, 3 ou 4) et ``data``
  (``runtime.client_files.decode_png`` convient).

Étapes :

1. ``resolve_item_model`` suit la chaîne ``parent`` d'un modèle ``models/item/<objet>.json`` jusqu'à
   ``builtin/generated`` et en tire l'unique couche de texture. Tout ce qui n'est pas un objet plat à une couche est
   **non couvert**, avec un motif (``ModelStatus``) : bloc 3D (éléments), rendu spécial (``builtin/entity``),
   multicouche, objet dynamique (``overrides``, sauf les gestes de ``USE_STATES``),
   texture animée ou non 16 x 16, teinte fixée dans le code.
2. ``build_templates`` décode les textures et construit un ``TemplateSet`` : un gabarit 16 x 16 RVBA par objet.
3. ``TemplateIconReader`` (``IconReader``) compare une case capturée aux gabarits : chaque texel est un bloc
   ``s x s`` **uniforme** (``s`` entier), écart par canal <= ``tolerance`` sur les texels opaques, silhouette
   **exacte** (un texel transparent montre exactement le fond), zones de quantité et de durabilité de
   ``IconGeometry`` neutralisées. Un objet n'est rendu que s'il est le **seul** candidat ; plusieurs candidats =
   ambiguïté, aucun = inconnu. Jamais de score global ni de « plus proche ».

Pile portée par le curseur (fond inconnu) : ``TemplateIconReader.held()`` ne compare que les texels
**entièrement opaques** ; les texels semi-transparents sont ignorés et comptés, et un candidat unique qui s'appuie sur
trop peu de texels opaques ou en ignore trop reste inconnu. Un gabarit qui enclôt des texels non opaques (contour
fermé : bouteille, cadre, porte) n'est jamais rendu pour une pile portée non plus : une couche ajoutée dans le
contour (liquide d'une potion) ne s'y verrait pas (``TemplateSet.hollow``).

Désaccord avec une empreinte apprise (S4, ``learned``) : inconnu, jamais l'un des deux. Accord : confiance 1,0
(recoupement). Empreinte apprise seule (S1 sans avis) : sa propre lecture.

Pile à reflet d'enchantement animé (``MatchStatus.ANIMATED``, lot ID3) : le reflet est un calque **additif** limité
aux texels opaques de l'objet, donc ses texels ne sont plus uniformes mais la silhouette sur le fond de case est
conservée et chaque texel opaque ne peut qu'être plus clair que sa texture. Quand l'icône porte ce motif (assez de
texels non uniformes, du fond net exact), ``explain`` ne l'identifie **jamais** : il écarte seulement les gabarits dont
la silhouette est incompatible (texel observé hors du gabarit, ou texel opaque du gabarit nettement plus sombre que
l'observation) et rend les autres comme candidats. L'absence de tout gabarit compatible (recouvrement, rendu inconnu)
laisse la case illisible, sans candidats.

Hypothèses à qualifier en jeu : fond de case ``(139, 139, 139)``, rendu des texels semi-transparents par mélange
alpha à ± 3 près, aucun fond au survol ou à la sélection (leurs cases restent inconnues, jamais fausses).
"""

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

import numpy as np

from .screen_contracts import FrameLike, Rect, frame_ok
from .screen_icons import EMPTY_CONFIDENCE, IconGeometry
from .screen_observation import ANIMATED_PREFIX, Field, Quality, Source
from .state import Uncertain

TEXELS = 16
TEMPLATE_CONFIDENCE = 0.9  # correspondance unique non recoupée ; 1.0 est réservé au recoupement
CROSS_CHECKED_CONFIDENCE = 1.0
DEFAULT_TOLERANCE = 3
# Pile à reflet animé : mesuré sur 1.20.6 (pomme dorée enchantée, échelles 2, 3 et 4) : 47 à 52 texels non uniformes,
# écart observé jamais plus sombre que la texture de plus de 3 niveaux, silhouette identique à toutes les phases.
GLINT_MIN_TEXELS = 8  # texels non uniformes (hors zones neutralisées) pour parler de reflet
GLINT_MIN_CLEAN = 8  # texels de fond exact exigés : prouvent que le fond de case est bien celui attendu
GLINT_DARKER_MARGIN = 12  # écart de plus sombre toléré (le rendu en donne 3 au plus) ; ``tolerance`` si plus grand
GLINT_EVIDENCE = 4  # texels incompatibles à partir desquels un gabarit est écarté (en dessous : candidat conservé)
MAX_MODEL_DEPTH = 32
MAX_JSON_BYTES = 1 << 20
MAX_TEXTURE_BYTES = 1 << 20
MAX_CANDIDATES_LISTED = 6
# Teinte fixée dans le code du client, pas dans les fichiers : jamais prédite par les gabarits.
CODE_TINTED_ITEMS = frozenset({"minecraft:leather_horse_armor"})
# Objets à deux couches, liquide teinté par le client (``layer0``) sous une bouteille fixe (``layer1``). La teinte
# dépend de l'effet et de la version : elle n'est pas supposée, seulement exigée **unique** sur tout le liquide.
TINTED_ITEMS = ("minecraft:potion",)
MIN_LIQUID = 16  # texels de liquide visibles au moins
LOCATION = re.compile(r"(?:([a-z0-9_.-]+):)?([a-z0-9_./-]+)")
ITEM_ID = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")
LAYER_KEY = re.compile(r"layer(\d+)")
GENERATED = "builtin/generated"
USE_STATES = frozenset({"cast", "pull", "pulling", "charged", "firework", "tooting", "brushing"})  # variantes en main
_UNSET = object()

ResourceReader = Callable[[str], bytes | None]


# ---------------------------------------------------------------------------------------------------
# Accès aux ressources et résolution des modèles
# ---------------------------------------------------------------------------------------------------

def _accessor(source):
    if isinstance(source, Mapping):
        return source.get
    if callable(source):
        return source
    raise Uncertain("Accès aux ressources : une fonction ou un mapping chemin -> octets est exigé.")


def _split_location(text, default="minecraft"):
    """``(espace, chemin)`` d'un emplacement ``espace:chemin`` ou ``chemin``, ``None`` s'il est invalide
    (caractères hors liste, segment ``.`` ou ``..``, chemin vide)."""
    match = LOCATION.fullmatch(text) if isinstance(text, str) else None
    if not match:
        return None
    namespace, path = match.group(1) or default, match.group(2)
    if any(part in ("", ".", "..") for part in path.split("/")) or namespace in (".", ".."):
        return None
    return namespace, path


def items_from_model_paths(paths: Iterable[str]) -> tuple[str, ...]:
    """Identifiants d'objets (``espace:nom``) pour les chemins ``assets/<espace>/models/item/<nom>.json`` ; les
    autres chemins sont ignorés. Sert à énumérer les objets d'un jar listé par l'appelant."""
    found = set()
    for path in paths:
        match = re.fullmatch(r"assets/([a-z0-9_.-]+)/models/item/([a-z0-9_./-]+)\.json", path)
        if match and _split_location(f"{match.group(1)}:{match.group(2)}"):
            found.add(f"{match.group(1)}:{match.group(2)}")
    return tuple(sorted(found))


class ModelStatus(StrEnum):
    FLAT = "flat"  # objet plat à une couche : couvert
    MODEL_MISSING = "model_missing"
    PARENT_MISSING = "parent_missing"
    PARENT_LOOP = "parent_loop"
    TOO_DEEP = "too_deep"
    INVALID = "invalid"  # JSON ou emplacement invalide
    THREE_D = "three_d"  # le modèle porte des éléments (bloc 3D)
    SPECIAL = "special"  # builtin/entity ou racine sans rendu plat
    DYNAMIC = "dynamic"  # ``overrides`` : le rendu dépend de l'état
    MULTILAYER = "multilayer"
    NO_TEXTURE = "no_texture"
    CODE_TINTED = "code_tinted"
    TEXTURE_MISSING = "texture_missing"
    TEXTURE_INVALID = "texture_invalid"
    TEXTURE_SIZE = "texture_size"  # pas 16 x 16 (pack haute résolution, texture animée en bande)
    ANIMATED = "animated"
    BLANK = "blank"  # texture entièrement transparente


@dataclass(frozen=True)
class ItemModel:
    item: str
    status: ModelStatus
    texture: str | None = None  # chemin ``assets/<espace>/textures/<chemin>.png`` si FLAT
    detail: str = ""

    @property
    def covered(self):
        return self.status is ModelStatus.FLAT


def _dynamic(overrides):
    """Le dessin au repos peut-il être autre que celui du modèle ? Non si chaque variante ne dépend que d'un geste en
    cours (``USE_STATES``) : l'objet rangé garde son dessin, et une variante affichée ne correspond à aucun gabarit."""
    if not overrides:
        return False
    return not (isinstance(overrides, list) and all(
        isinstance(entry, dict) and isinstance(entry.get("predicate"), dict) and entry["predicate"]
        and {str(name).removeprefix("minecraft:") for name in entry["predicate"]} <= USE_STATES for entry in overrides))


def resolve_item_model(read, item, *, excluded=CODE_TINTED_ITEMS) -> ItemModel:
    """Résout le modèle de ``item`` (``espace:nom``) par la chaîne ``parent`` ; jamais d'exception pour un fichier
    absent ou illisible (motif dans ``status``). ``Uncertain`` seulement si ``item`` ou ``read`` est invalide."""
    read = _accessor(read)
    if not isinstance(item, str) or not ITEM_ID.fullmatch(item) or _split_location(item) is None:
        raise Uncertain("Identifiant d'objet invalide.")

    def result(status, texture=None, detail=""):
        return ItemModel(item, status, texture, detail)

    if item in excluded:
        return result(ModelStatus.CODE_TINTED, detail="teinte appliquée par le code du client")
    namespace, name = _split_location(item)
    location = (namespace, f"item/{name}")
    chain, seen = [], set()
    while True:
        if location in seen:
            return result(ModelStatus.PARENT_LOOP, detail="boucle de parents")
        if len(chain) >= MAX_MODEL_DEPTH:
            return result(ModelStatus.TOO_DEEP, detail="chaîne de parents trop longue")
        seen.add(location)
        raw = read(f"assets/{location[0]}/models/{location[1]}.json")
        if raw is None:
            return result(ModelStatus.MODEL_MISSING if not chain else ModelStatus.PARENT_MISSING,
                          detail=f"{location[0]}:{location[1]}")
        try:
            if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_JSON_BYTES:
                raise ValueError("taille")
            model = json.loads(bytes(raw))
        except (ValueError, RecursionError):  # JSON hostile très imbriqué : refusé, jamais propagé
            return result(ModelStatus.INVALID, detail="modèle illisible")
        if not isinstance(model, dict):
            return result(ModelStatus.INVALID, detail="modèle illisible")
        chain.append(model)
        parent = model.get("parent")
        if parent is None:
            if any("elements" in m for m in chain):
                return result(ModelStatus.THREE_D, detail="modèle à éléments")
            return result(ModelStatus.SPECIAL, detail="racine sans parent ni rendu plat")
        parts = _split_location(parent) if isinstance(parent, str) else None
        if parts is None:
            return result(ModelStatus.INVALID, detail="emplacement de parent invalide")
        if parts[0] == "minecraft" and parts[1] == GENERATED:
            break
        if parts[0] == "minecraft" and parts[1].startswith("builtin/"):
            return result(ModelStatus.SPECIAL, detail=parts[1])
        location = parts
    if any("elements" in model for model in chain):
        return result(ModelStatus.THREE_D, detail="modèle à éléments")
    # Un modèle qui hérite de surcharges est une variante (``fishing_rod_cast``), jamais un objet : non couvert.
    if _dynamic(chain[0].get("overrides")) or any(model.get("overrides") for model in chain[1:]):
        return result(ModelStatus.DYNAMIC, detail="modèle à surcharges")
    textures = {}
    for model in reversed(chain):  # de la racine à l'objet : l'enfant l'emporte
        declared = model.get("textures", {})
        if not isinstance(declared, dict) or any(
                not isinstance(k, str) or not isinstance(v, str) for k, v in declared.items()):
            return result(ModelStatus.INVALID, detail="textures invalides")
        textures.update(declared)
    layers = sorted(key for key in textures if LAYER_KEY.fullmatch(key))
    if layers != ["layer0"] and "layer0" in layers:
        return result(ModelStatus.MULTILAYER, detail=f"{len(layers)} couches")
    if layers != ["layer0"]:
        return result(ModelStatus.NO_TEXTURE, detail="aucune couche layer0")
    value, hops = textures["layer0"], 0
    while value.startswith("#"):
        hops += 1
        value = textures.get(value[1:])
        if value is None or hops > MAX_MODEL_DEPTH:
            return result(ModelStatus.NO_TEXTURE, detail="variable de texture non résolue")
    parts = _split_location(value)
    if parts is None:
        return result(ModelStatus.INVALID, detail="emplacement de texture invalide")
    return result(ModelStatus.FLAT, f"assets/{parts[0]}/textures/{parts[1]}.png")


# ---------------------------------------------------------------------------------------------------
# Gabarits
# ---------------------------------------------------------------------------------------------------

def _texels_from_sheet(sheet):
    """Gabarit (16, 16, 4) uint8 RVBA d'une feuille de pixels, ``Uncertain`` si elle n'est pas 16 x 16."""
    if (getattr(sheet, "width", None) != TEXELS or getattr(sheet, "height", None) != TEXELS
            or getattr(sheet, "channels", None) not in (1, 3, 4)):
        raise Uncertain("texture non 16 x 16")
    channels = sheet.channels
    raw = np.frombuffer(sheet.data, dtype=np.uint8)
    if raw.size != TEXELS * TEXELS * channels:
        raise Uncertain("texture incohérente")
    raw = raw.reshape(TEXELS, TEXELS, channels)
    out = np.empty((TEXELS, TEXELS, 4), dtype=np.uint8)
    out[:, :, :3] = raw[:, :, :3] if channels >= 3 else raw[:, :, :1]
    out[:, :, 3] = raw[:, :, 3] if channels == 4 else 255
    return out


class TemplateSet:
    """Gabarits 16 x 16 RVBA d'objets plats (ordre = ``items``) et motif de non-couverture des autres objets.
    ``tinted`` : ``{objet: (liquide, bouteille)}``, deux gabarits 16 x 16 RVBA (``TINTED_ITEMS``) ; ces objets restent
    aussi dans ``skipped``, car aucun gabarit entier ne les décrit."""

    def __init__(self, items, texels, skipped, tinted=None):
        items = tuple(items)
        texels = np.array(texels, dtype=np.uint8).reshape(len(items), TEXELS, TEXELS, 4)
        if len(set(items)) != len(items):
            raise Uncertain("Gabarits : identifiants en double.")
        texels.setflags(write=False)
        self.items, self.texels = items, texels
        self._hollow = None
        self.skipped: Mapping[str, ItemModel] = MappingProxyType(dict(skipped))
        self.tinted = MappingProxyType({item: tuple(np.array(layer, dtype=np.uint8).reshape(TEXELS, TEXELS, 4)
                                                    for layer in layers) for item, layers in (tinted or {}).items()})

    def __len__(self):
        return len(self.items)

    def hollow(self):
        """Nombre, pour chaque gabarit, de texels **non opaques enclos** : transparents ou semi-transparents, sans
        chemin (voisins par un côté) de texels non opaques jusqu'au bord de l'icône. C'est l'intérieur d'un contour
        fermé (panse d'une bouteille, cadre, porte) où une couche ajoutée (liquide) peut se loger sans toucher un
        texel opaque du gabarit. Calculé une fois (cache sur l'instance)."""
        if self._hollow is None:
            free = self.texels[..., 3] != 255
            reach = np.zeros_like(free)
            reach[:, [0, -1], :] = free[:, [0, -1], :]
            reach[:, :, [0, -1]] |= free[:, :, [0, -1]]
            while True:
                grown = reach.copy()
                grown[:, 1:, :] |= reach[:, :-1, :]
                grown[:, :-1, :] |= reach[:, 1:, :]
                grown[:, :, 1:] |= reach[:, :, :-1]
                grown[:, :, :-1] |= reach[:, :, 1:]
                grown &= free
                if (grown == reach).all():
                    break
                reach = grown
            self._hollow = (free & ~reach).sum(axis=(1, 2))
        return self._hollow

    def template(self, item):
        """Gabarit (16, 16, 4) de ``item`` ou ``None`` s'il n'est pas couvert."""
        try:
            return self.texels[self.items.index(item)]
        except ValueError:
            return None


def build_templates(read, items: Iterable[str], decode, *, excluded=CODE_TINTED_ITEMS) -> TemplateSet:
    """Construit les gabarits des ``items`` plats d'après les ressources. Un objet non couvert est consigné dans
    ``skipped`` avec son motif ; aucune exception pour un fichier manquant ou invalide."""
    read = _accessor(read)
    kept, arrays, skipped, cache = [], [], {}, {}

    def load(path):
        if path in cache:
            return cache[path]
        raw = read(path)
        if raw is None:
            outcome = (ModelStatus.TEXTURE_MISSING, "texture absente")
        elif not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_TEXTURE_BYTES:
            outcome = (ModelStatus.TEXTURE_INVALID, "texture volumineuse ou illisible")
        else:
            try:
                sheet = decode(bytes(raw))
            except (Uncertain, ValueError):
                outcome = (ModelStatus.TEXTURE_INVALID, "texture illisible")
            else:
                try:
                    texels = _texels_from_sheet(sheet)
                except Uncertain as error:
                    size = f"{getattr(sheet, 'width', '?')}x{getattr(sheet, 'height', '?')}"
                    outcome = (ModelStatus.TEXTURE_SIZE, f"{error} ({size})")
                else:
                    outcome = (None, texels)
                    meta = read(path + ".mcmeta")
                    if meta is not None:
                        try:
                            animated = "animation" in json.loads(bytes(meta))
                        except (ValueError, TypeError, RecursionError):
                            animated = True  # métadonnées illisibles : prudence
                        if animated:
                            outcome = (ModelStatus.ANIMATED, "texture animée")
                    if outcome[0] is None and not (texels[:, :, 3] > 0).any():
                        outcome = (ModelStatus.BLANK, "texture entièrement transparente")
        cache[path] = outcome
        return outcome

    for item in sorted(set(items)):
        model = resolve_item_model(read, item, excluded=excluded)
        if not model.covered:
            skipped[item] = model
            continue
        status, payload = load(model.texture)
        if status is not None:
            skipped[item] = ItemModel(item, status, model.texture, payload)
            continue
        kept.append(item)
        arrays.append(payload)
    texels = np.stack(arrays) if arrays else np.zeros((0, TEXELS, TEXELS, 4), dtype=np.uint8)
    tinted = {}
    for item in TINTED_ITEMS:
        if item in skipped and skipped[item].status is ModelStatus.MULTILAYER:
            layers = [load(path) if path else (ModelStatus.NO_TEXTURE, "") for path in _two_layers(read, item)]
            if len(layers) == 2 and all(status is None and np.isin(found[..., 3], (0, 255)).all()
                                        for status, found in layers):
                tinted[item] = tuple(found for _, found in layers)
    return TemplateSet(kept, texels, skipped, tinted)


def _two_layers(read, item):
    """Chemins des textures ``layer0`` et ``layer1`` que le modèle de ``item`` déclare lui-même ; ``()`` sinon."""
    namespace, name = _split_location(item)
    try:
        textures = json.loads(bytes(read(f"assets/{namespace}/models/item/{name}.json") or b"")).get("textures")
    except (ValueError, TypeError, RecursionError, AttributeError):
        return ()
    if not isinstance(textures, dict) or {key for key in textures if LAYER_KEY.fullmatch(key)} != {"layer0", "layer1"}:
        return ()
    parts = [_split_location(textures[key]) if isinstance(textures[key], str) else None for key in ("layer0", "layer1")]
    return () if None in parts else tuple(f"assets/{space}/textures/{path}.png" for space, path in parts)


def one_tint(liquid, shell, observed, background, tolerance):
    """Vrai si ``observed`` (16, 16, 3) est la bouteille ``shell`` sur le fond exact, et tout son liquide visible la
    texture ``liquid`` multipliée par **une même** teinte : par canal, un seul facteur convient à tous les texels."""
    seen = observed.astype(np.float64)
    solid = shell[..., 3] == 255
    wet = (liquid[..., 3] == 255) & ~solid
    bare = ~solid & ~wet
    if (int(wet.sum()) < MIN_LIQUID or (np.abs(seen - shell[..., :3])[solid] > tolerance).any()
            or (seen[bare] != np.array(background)).any()):
        return False
    grey, colour = liquid[..., :3][wet].astype(np.float64), seen[wet]
    lit = grey > 0
    if (colour[~lit] > tolerance).any():
        return False
    grey = np.where(lit, grey, 1.0)
    low = np.where(lit, (colour - tolerance) / grey, 0.0).max(axis=0)
    high = np.where(lit, (colour + tolerance) / grey, np.inf).min(axis=0)
    return bool((low <= np.minimum(high, 1.0)).all())


# ---------------------------------------------------------------------------------------------------
# Silhouettes des cases vides d'armure et de seconde main (E8.2, 10.69)
# ---------------------------------------------------------------------------------------------------

# ``(rôle de la case, rang parmi les cases de ce rôle, chemin de la texture)`` : l'inventaire du joueur affiche une
# silhouette (texture du client, dessinée sur le fond de case) dans chaque case d'armure et de seconde main vide. Le
# rang suit l'ordre du gabarit (casque, plastron, jambières, bottes ; la main secondaire n'a qu'un rang). Ces chemins
# sont ceux de 1.20.6 ; un autre client peut les changer : un chemin absent des ressources configurées ne rend aucune
# silhouette (comportement d'avant, la case reste illisible), jamais une devinette.
SILHOUETTE_TEXTURES = (
    ("armor", 0, "assets/minecraft/textures/item/empty_armor_slot_helmet.png"),
    ("armor", 1, "assets/minecraft/textures/item/empty_armor_slot_chestplate.png"),
    ("armor", 2, "assets/minecraft/textures/item/empty_armor_slot_leggings.png"),
    ("armor", 3, "assets/minecraft/textures/item/empty_armor_slot_boots.png"),
    ("offhand", 0, "assets/minecraft/textures/item/empty_armor_slot_shield.png"),
)
MIN_SILHOUETTE_TEXELS = 8  # texels non transparents au moins : une texture presque vide ne prouve rien


class SilhouetteSet:
    """Silhouettes de cases vides : ``(rôle, rang) -> gabarit (16, 16, 4)`` RVBA."""

    def __init__(self, texels):
        self._texels = {key: np.array(value, dtype=np.uint8).reshape(TEXELS, TEXELS, 4)
                        for key, value in dict(texels).items()}
        for value in self._texels.values():
            value.setflags(write=False)

    def __len__(self):
        return len(self._texels)

    def keys(self):
        return tuple(sorted(self._texels))

    def texels(self, key):
        return self._texels.get(key)


def build_silhouettes(read, decode, textures=SILHOUETTE_TEXTURES) -> SilhouetteSet:
    """Silhouettes des ressources (même accès et même décodeur que ``build_templates``). Une texture absente,
    illisible, de taille inattendue, animée ou presque transparente est ignorée (aucune exception)."""
    read, found = _accessor(read), {}
    for role, rank, path in textures:
        raw = read(path)
        if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_TEXTURE_BYTES:
            continue
        try:
            texels = _texels_from_sheet(decode(bytes(raw)))
        except (Uncertain, ValueError):
            continue
        meta = read(path + ".mcmeta")
        if meta is not None:
            try:
                if "animation" in json.loads(bytes(meta)):
                    continue
            except (ValueError, TypeError, RecursionError):
                continue
        if int((texels[:, :, 3] > 0).sum()) >= MIN_SILHOUETTE_TEXELS:
            found[(role, rank)] = texels
    return SilhouetteSet(found)


def matches_silhouette(silhouettes, key, frame, rect, geometry, *, tolerance=DEFAULT_TOLERANCE, background=None):
    """Vrai si l'icône ``rect`` de ``frame`` est **exactement** la silhouette ``key`` sur le fond de case : chaque
    texel est un bloc uniforme de la couleur attendue (mélange alpha sur ``background``, ``tolerance`` par canal ;
    texel transparent : le fond exact). Une seule différence (objet, survol, recouvrement) : faux."""
    texels = silhouettes.texels(key) if silhouettes is not None else None
    if (texels is None or not frame_ok(frame) or not isinstance(rect, Rect)
            or not rect.within(frame.width, frame.height)):
        return False
    size, scale = geometry.icon_px, geometry.scale
    if geometry.icon_cells != TEXELS or rect.width != size or rect.height != size:
        return False
    if background is None:
        background = geometry.empty_colors[0] if geometry.empty_colors else None
    if background is None:
        return False
    pixels = np.frombuffer(frame.rgb, dtype=np.uint8, count=frame.width * frame.height * 3)
    region = pixels.reshape(frame.height, frame.width, 3)[rect.y:rect.bottom, rect.x:rect.right]
    blocks = region.reshape(TEXELS, scale, TEXELS, scale, 3)
    if not (blocks == blocks[:, :1, :, :1, :]).all():
        return False
    expected = _blend(texels[None], _background(background))[0]
    limit = np.where(texels[..., 3] == 0, 0, tolerance)
    return bool((np.abs(expected - blocks[:, 0, :, 0, :].astype(np.int16)).max(axis=2) <= limit).all())


def render_template(texels, scale, background):
    """Rendu RVB (16 s, 16 s, 3) uint8 d'un gabarit à l'échelle entière ``scale`` sur ``background`` (RVB) : plus
    proche voisin, mélange alpha arrondi. Sert aux tests et aux contrôles ; la comparaison travaille par texel."""
    if type(scale) is not int or not 1 <= scale <= 16:
        raise Uncertain("Rendu de gabarit : l'échelle doit être un entier de 1 à 16.")
    blended = _blend(np.asarray(texels, dtype=np.uint8)[None], _background(background))[0]
    return np.repeat(np.repeat(blended, scale, axis=0), scale, axis=1).astype(np.uint8)


def _background(color):
    if (not isinstance(color, tuple) or len(color) != 3
            or any(type(v) is not int or not 0 <= v <= 255 for v in color)):
        raise Uncertain("Fond de case invalide.")
    return np.array(color, dtype=np.int16)


def _blend(texels, background):
    """Couleur attendue sur le fond, (n, 16, 16, 3) int16."""
    alpha = texels[..., 3:4].astype(np.int32)
    return ((alpha * texels[..., :3].astype(np.int32) + (255 - alpha) * background.astype(np.int32) + 127)
            // 255).astype(np.int16)


# ---------------------------------------------------------------------------------------------------
# Lecteur
# ---------------------------------------------------------------------------------------------------

class MatchStatus(StrEnum):
    IDENTIFIED = "identified"
    EMPTY = "empty"
    AMBIGUOUS = "ambiguous"  # plusieurs identifiants candidats
    UNKNOWN = "unknown"  # aucun gabarit ne correspond
    UNREADABLE = "unreadable"  # région invalide, texel non uniforme
    INSUFFICIENT = "insufficient"  # pile portée : trop peu de texels opaques, trop de texels ignorés ou contour fermé
    CONFLICT = "conflict"  # désaccord avec l'empreinte apprise
    ANIMATED = "animated"  # reflet probable : jamais identifiée ; ``candidates`` = gabarits de silhouette compatible


@dataclass(frozen=True)
class TemplateMatch:
    status: MatchStatus
    item: str | None = None
    candidates: tuple[str, ...] = ()
    detail: str = ""


def _zone_mask(zone):
    mask = np.zeros((TEXELS, TEXELS), dtype=bool)
    x0, y0, x1, y1 = zone
    mask[y0:y1, x0:x1] = True
    return mask


def _neutral_texels(geometry):
    return _zone_mask(geometry.count_zone) | _zone_mask(geometry.durability_zone)


class TemplateIconReader:
    """``IconReader`` par gabarits. ``rect`` : l'icône (``geometry.icon_px`` de côté), comme ``FingerprintIconReader``.

    ``background`` : couleur de fond de case (défaut : ``geometry.empty_colors[0]``) ; ``None`` = pile portée sans
    fond connu (voir ``held``). ``learned`` : ``IconReader`` d'empreintes apprises (S4) facultatif.
    """

    def __init__(self, templates, geometry, *, background=_UNSET, tolerance=DEFAULT_TOLERANCE, learned=None,
                 min_opaque=16, max_semi=8):
        if not isinstance(templates, TemplateSet) or not isinstance(geometry, IconGeometry):
            raise Uncertain("Lecteur de gabarits : gabarits ou géométrie invalide.")
        if geometry.icon_cells != TEXELS:
            raise Uncertain("Lecteur de gabarits : seules les icônes de 16 texels sont prises en charge.")
        if background is _UNSET:
            background = geometry.empty_colors[0] if geometry.empty_colors else None
        if background is not None:
            _background(background)
        if type(tolerance) is not int or not 0 <= tolerance <= 32:
            raise Uncertain("Lecteur de gabarits : tolérance invalide.")
        if type(min_opaque) is not int or min_opaque < 1 or type(max_semi) is not int or max_semi < 0:
            raise Uncertain("Lecteur de gabarits : seuils invalides.")
        if learned is not None and not hasattr(learned, "identify"):
            raise Uncertain("Lecteur de gabarits : lecteur d'empreintes invalide.")
        self.templates, self.geometry, self.background = templates, geometry, background
        self.tolerance, self.learned = tolerance, learned
        self.min_opaque, self.max_semi = min_opaque, max_semi
        self._neutral = _neutral_texels(geometry)
        self._count_zone, self._durability_zone = _zone_mask(geometry.count_zone), _zone_mask(geometry.durability_zone)
        texels = templates.texels
        alpha = texels[..., 3]
        self._opaque = alpha == 255
        self._transparent = alpha == 0
        self._semi = ~(self._opaque | self._transparent)
        self._expected = _blend(texels, _background(background)) if background is not None else None
        self._indistinguishable = None

    def held(self):
        """Lecteur de la pile portée par le curseur : fond inconnu, seuls les texels opaques comptent."""
        return TemplateIconReader(self.templates, self.geometry, background=None, tolerance=self.tolerance,
                                  learned=self.learned, min_opaque=self.min_opaque, max_semi=self.max_semi)

    # -- appariement --------------------------------------------------------------------------------

    def _overlay(self, colors, in_count, in_durability):
        """Texels (ou pixels) de ``colors`` (..., 3) que l'interface peut avoir dessinés **par-dessus** l'objet dans
        les zones de quantité et de durabilité : chiffre blanc et son ombre (63, 63, 63) dans la zone de quantité ;
        fond noir ou remplissage de couleur pleine (bleu nul, rouge ou vert maximal) dans la zone de durabilité."""
        c = colors.astype(np.int16)
        tol = self.tolerance
        digit = (c >= 255 - tol).all(axis=-1) | (np.abs(c - 63) <= tol).all(axis=-1)
        bar = (c <= tol).all(axis=-1) | ((c[..., 2] <= tol) & (c[..., :2].max(axis=-1) >= 255 - tol))
        return (in_count & digit) | (in_durability & bar)

    def _candidates(self, observed, uniform, blocks=None):
        """Indices des gabarits compatibles avec ``observed`` (16, 16, 3) et ``uniform`` (16, 16).

        **Tous** les texels sont expliqués : dans les zones de quantité et de durabilité, un texel qui s'écarte du
        gabarit n'est admis que s'il a la couleur d'un chiffre ou d'une barre (``_overlay``) ; sinon la case n'est
        pas cet objet (une potion n'est pas une bouteille dont on ignorerait le liquide). Les texels non uniformes de
        ces zones sont jugés pixel par pixel avec ``blocks`` (16, s, 16, s, 3) quand il est fourni."""
        overlay = self._overlay(observed, self._count_zone, self._durability_zone)
        if self._expected is not None:
            diff = np.abs(self._expected - observed.astype(np.int16)[None]).max(axis=3)
            limit = np.where(self._transparent, 0, self.tolerance)
            bad = (diff > limit) & ~overlay[None]
            bad |= ~uniform & ~self._neutral  # hors zones neutralisées, tous les texels doivent être uniformes
        else:
            diff = np.abs(self.templates.texels[..., :3].astype(np.int16) - observed.astype(np.int16)[None]).max(axis=3)
            bad = self._opaque & (((diff > self.tolerance) & ~overlay[None]) | (~uniform & ~self._neutral)[None])
        soft = self._neutral & ~uniform
        if soft.any():
            ys, xs = np.nonzero(soft)
            if blocks is None:
                bad[:, ys, xs] = True
            else:
                pixels = blocks[ys, :, xs].reshape(len(ys), -1, 3)
                overlay_px = self._overlay(pixels, self._count_zone[ys, xs][:, None],
                                           self._durability_zone[ys, xs][:, None])
                if self._expected is not None:
                    reference = self._expected[:, ys, xs]
                    limit = np.where(self._transparent[:, ys, xs], 0, self.tolerance)[:, :, None]
                else:
                    reference = self.templates.texels[:, ys, xs, :3].astype(np.int16)
                    limit = self.tolerance
                gap = np.abs(reference[:, :, None, :] - pixels.astype(np.int16)[None]).max(axis=3)
                texel_bad = ~((gap <= limit) | overlay_px[None]).all(axis=2)
                bad[:, ys, xs] = texel_bad if self._expected is not None else texel_bad & self._opaque[:, ys, xs]
        return np.flatnonzero(~bad.any(axis=(1, 2)))

    def _observe(self, frame, rect):
        if not frame_ok(frame) or not isinstance(rect, Rect) or not rect.within(frame.width, frame.height):
            return None, "trame ou région invalide"
        size = self.geometry.icon_px
        if rect.width != size or rect.height != size:
            return None, "la région n'a pas la taille de l'icône à une échelle entière"
        scale = self.geometry.scale
        pixels = np.frombuffer(frame.rgb, dtype=np.uint8, count=frame.width * frame.height * 3)
        region = pixels.reshape(frame.height, frame.width, 3)[rect.y:rect.bottom, rect.x:rect.right]
        return region.reshape(TEXELS, scale, TEXELS, scale, 3), ""

    def _glint_candidates(self, blocks, uniform):
        """``(gabarits compatibles, signature de silhouette)`` d'une icône à reflet animé, ou ``None`` sans preuve que
        c'en est une. La signature (hachage des texels qui s'écartent du fond) permet de comparer deux lectures d'une
        même pile malgré la variation du reflet.

        Le reflet vanilla s'ajoute (calque additif) sur les seuls texels opaques de l'objet. Un gabarit est donc
        **incompatible** de l'observation pour chaque texel (hors zones neutralisées) où : le gabarit est
        transparent mais l'observation s'écarte du fond ; ou le gabarit est opaque mais un pixel de l'observation
        est plus sombre que sa texture de plus de ``GLINT_DARKER_MARGIN``. Les texels semi-transparents du gabarit
        ne comptent pas. Un gabarit n'est écarté qu'à ``GLINT_EVIDENCE`` texels incompatibles ; ``None`` (aucun avis)
        sauf si l'icône a assez de texels non uniformes (au moins la moitié de ceux qui s'écartent du fond), assez de
        texels de fond exact, et au moins un gabarit **témoin** : même silhouette exactement (texels non nuls hors
        zones neutralisées) et aucune incompatibilité. Sans témoin (recouvrement, cube 3D, rendu inconnu), rien n'est
        prouvé."""
        keep = ~self._neutral
        at_background = (blocks == np.array(self.background, dtype=np.uint8)).all(axis=(1, 3, 4))
        visible = int((~at_background & keep).sum())
        irregular = int((~uniform & keep).sum())
        clean = int((at_background & keep).sum())
        if irregular < GLINT_MIN_TEXELS or 2 * irregular < visible or clean < GLINT_MIN_CLEAN:
            return None
        floor = blocks.min(axis=(1, 3)).astype(np.int16)  # plus faible valeur de chaque canal dans le texel
        base = self.templates.texels[..., :3].astype(np.int16)
        margin = max(self.tolerance, GLINT_DARKER_MARGIN)
        outside = self._transparent & (~at_background & keep)[None]
        darker = self._opaque & keep[None] & (floor[None] < base - margin).any(axis=3)
        score = outside.sum(axis=(1, 2)) + darker.sum(axis=(1, 2))
        same_shape = ((self.templates.texels[..., 3] > 0) == ~at_background[None]) | ~keep[None]
        if not ((score == 0) & same_shape.all(axis=(1, 2))).any():
            return None
        signature = hashlib.sha256(np.packbits(~at_background & keep).tobytes()).hexdigest()[:12]
        return tuple(self.templates.items[i] for i in np.flatnonzero(score < GLINT_EVIDENCE)), signature

    def explain(self, frame: FrameLike, rect: Rect) -> TemplateMatch:
        """Résultat détaillé de S1 seule (sans l'empreinte apprise)."""
        blocks, problem = self._observe(frame, rect)
        if blocks is None:
            return TemplateMatch(MatchStatus.UNREADABLE, detail=problem)
        first = blocks[:, :1, :, :1, :]
        if self.background is not None:
            whole = blocks.reshape(-1, 3)
            if (whole == whole[0]).all() and tuple(int(v) for v in whole[0]) in self.geometry.empty_colors:
                return TemplateMatch(MatchStatus.EMPTY, detail="case vide : fond uni")
        uniform = (blocks == first).all(axis=(1, 3, 4))
        observed = blocks[:, 0, :, 0, :]
        if self.background is not None and not uniform[~self._neutral].all():
            found = self._glint_candidates(blocks, uniform)
            if found is not None:
                compatible, signature = found
                return TemplateMatch(MatchStatus.ANIMATED, candidates=compatible,
                                     detail=f"{ANIMATED_PREFIX}{signature} reflet probable : {len(compatible)} "
                                            "gabarit(s) de silhouette compatible")
            return TemplateMatch(MatchStatus.UNREADABLE, detail="texel non uniforme hors zones neutralisées")
        found = self._candidates(observed, uniform, blocks)
        if found.size == 0:
            if self.background is not None and uniform.all():  # empilable par un : aucun chiffre à admettre
                for item, (liquid, shell) in self.templates.tinted.items():
                    if one_tint(liquid, shell, observed, self.background, self.tolerance):
                        return TemplateMatch(MatchStatus.IDENTIFIED, item, (item,), "bouteille et liquide d'une teinte")
            return TemplateMatch(MatchStatus.UNKNOWN, detail="aucun gabarit ne correspond")
        if self.background is None and found.size > 1:
            # Fond inconnu : un gabarit sans aucun texel opaque (vitre teintée) n'est comparé à rien et « correspond »
            # à tout ; il ne rend pas ambigu un objet dont les texels opaques, eux, sont tous retrouvés.
            compared = found[self._opaque[found].any(axis=(1, 2))]
            found = compared if compared.size else found
        names = tuple(self.templates.items[i] for i in found)
        if len(names) > 1:
            return TemplateMatch(MatchStatus.AMBIGUOUS, candidates=names, detail=_listing(names))
        if self.background is None:
            index = int(found[0])
            keep = ~self._neutral
            opaque = int((self._opaque[index] & keep).sum())
            semi = int((self._semi[index] & keep).sum())
            if opaque < self.min_opaque or semi > self.max_semi:
                return TemplateMatch(MatchStatus.INSUFFICIENT, candidates=names,
                                     detail=f"pile portée : {opaque} texels opaques, {semi} semi-transparents ignorés")
            hollow = int(self.templates.hollow()[index])
            if hollow:  # le fond est inconnu : une couche ajoutée dans le contour fermé serait invisible
                return TemplateMatch(MatchStatus.INSUFFICIENT, candidates=names,
                                     detail=f"pile portée : {hollow} texels enclos par le contour, une couche "
                                            "ajoutée (liquide, teinte) y resterait invisible")
        return TemplateMatch(MatchStatus.IDENTIFIED, names[0], names, "gabarit unique")

    def identify(self, frame: FrameLike, rect: Rect, *, captured_at: float) -> Field[str | None]:
        """Identifie une case. ``Field.candidates`` (lot ID3) porte l'ensemble complet des gabarits qui correspondent
        (``()`` : la case a été lue et aucun ne correspond) ; ``None`` quand les gabarits n'ont pas d'avis (case
        illisible, pile portée insuffisante). Une case inconnue reste donc distinguable d'une case non lue, et le
        moteur peut écarter une pile dont les candidats excluent l'objet demandé."""
        match = self.explain(frame, rect)
        learned = self._learned(frame, rect, captured_at)
        seen = (match.candidates if match.status in (MatchStatus.IDENTIFIED, MatchStatus.AMBIGUOUS)
                else () if match.status is MatchStatus.UNKNOWN else None)
        if match.status is MatchStatus.EMPTY:
            return Field.valid(None, Source.SCREEN, EMPTY_CONFIDENCE, captured_at, match.detail)
        if match.status is MatchStatus.ANIMATED:  # jamais identifiée, même d'accord avec une empreinte : seuls les
            return _unknown(Quality.UNREADABLE, captured_at, match.detail, match.candidates)  # candidats changent
        if learned is not None and learned.ok and learned.value is not None:
            item = learned.value
            if match.status is MatchStatus.IDENTIFIED and match.item != item:
                return _unknown(Quality.UNREADABLE, captured_at, f"identity_conflict : gabarit {match.item}, "
                                f"empreinte apprise {item}", _union(match.candidates, item))
            if match.status is MatchStatus.AMBIGUOUS and item not in match.candidates:
                return _unknown(Quality.UNREADABLE, captured_at, f"identity_conflict : gabarits "
                                f"{_listing(match.candidates)}, empreinte apprise {item}",
                                _union(match.candidates, item))
            if match.status is MatchStatus.IDENTIFIED:
                return Field.valid(item, Source.SCREEN, CROSS_CHECKED_CONFIDENCE, captured_at,
                                   "gabarit et empreinte apprise concordent", seen)
            return Field.valid(item, Source.SCREEN, learned.confidence, captured_at, learned.evidence, seen)
        if match.status is MatchStatus.IDENTIFIED:
            return Field.valid(match.item, Source.SCREEN, TEMPLATE_CONFIDENCE, captured_at,
                               f"gabarit unique ({'pile portée' if self.background is None else 'case'})", seen)
        reason = {MatchStatus.AMBIGUOUS: "identity_ambiguous : ", MatchStatus.INSUFFICIENT: "identity_insufficient : "
                  }.get(match.status, "")
        return _unknown(Quality.UNREADABLE, captured_at, reason + match.detail, seen)

    def _learned(self, frame, rect, captured_at):
        if self.learned is None:
            return None
        try:
            return self.learned.identify(frame, rect, captured_at=captured_at)
        except Uncertain:
            return None

    # -- objets indiscernables ----------------------------------------------------------------------

    def indistinguishable(self) -> Mapping[str, tuple[str, ...]]:
        """Pour chaque objet dont le rendu (sur le fond de case, zones neutralisées, tolérance courante) est
        compatible avec le gabarit d'au moins un autre : les autres objets. Calculée, jamais devinée ; vide
        pour la pile portée sans fond (``background=None`` : table de la case, utiliser le lecteur de case)."""
        if self.background is None:
            raise Uncertain("Table des objets indiscernables : un fond de case connu est exigé.")
        if self._indistinguishable is None:
            table = {}
            uniform = np.ones((TEXELS, TEXELS), dtype=bool)
            for i, item in enumerate(self.templates.items):
                others = tuple(self.templates.items[j] for j in self._candidates(self._expected[i], uniform)
                               if j != i)
                if others:
                    table[item] = others
            self._indistinguishable = MappingProxyType(table)
        return self._indistinguishable

    def identifiable_items(self):
        """Objets couverts par S1 et distinguables : gabarits moins la table des indiscernables."""
        table = self.indistinguishable()
        return tuple(item for item in self.templates.items if item not in table)


def _listing(names):
    shown = ", ".join(names[:MAX_CANDIDATES_LISTED])
    return shown + (f" (+{len(names) - MAX_CANDIDATES_LISTED})" if len(names) > MAX_CANDIDATES_LISTED else "")


def _unknown(quality, captured_at, detail, candidates=None):
    return Field.unknown(quality, captured_at, detail, candidates=candidates)


def _union(candidates, item):
    return tuple(dict.fromkeys((*candidates, item)))

