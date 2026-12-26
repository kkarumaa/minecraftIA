"""Santé, faim, air et armure lus en vue de jeu par **gabarits des sprites du client** (lot A du chantier survie,
décisions S1 à S4 de docs/monde-survie.md).

Le client dessine ces barres avec des sprites de 9 x 9 texels à transparence (1.20.6 :
``textures/gui/sprites/hud/heart/*.png``, ``hud/food_*.png``, ``hud/armor_*.png``, ``hud/air*.png``). Ce module
recompose, depuis les sprites lus dans les ressources du client (``build_vitals``), chaque icône que le jeu peut
produire (cœur = contenant, puis éventuellement remplissage clignotant, puis remplissage courant ; cuisse = vide puis
remplissage ; plastron et bulle : un seul sprite) et la compare **sur ses seuls texels opaques** aux pixels de la
trame (le monde visible sous les texels transparents est ignoré). Repères en px d'interface (``Gui.renderPlayerHealth``,
à qualifier en jeu) : ``gauche = largeur // 2 - 91``, ``droite = largeur // 2 + 91``, ``haut = hauteur - 39`` ; pas
de 8 ; cœurs à ``gauche + 8 i`` et faim à ``droite - 9 - 8 i`` sur la rangée ``haut`` ; armure et air sur
``haut - 10``.

Règles (toute icône douteuse rend sa barre **illisible**, jamais un nombre) :

- les colonnes de bord d'une icône (0 et 8), partagées avec sa voisine que le jeu dessine par-dessus, ne sont pas
  comparées ;
- chaque icône est essayée aux décalages verticaux ``OFFSETS`` (tremblement, saut de régénération) ; elle doit être
  uniforme par bloc d'échelle et correspondre à des gabarits de même valeur, sinon la barre est illisible ;
- ordre imposé : pleins, au plus une moitié, puis vides (cœurs et armure de gauche à droite, faim et air de droite à
  gauche) ;
- cœurs : les dix cases lues (santé maximale 20) ; variantes clignotantes, empoisonnées, flétries, gelées et
  hardcore donnent la même valeur et un état publié à part ; un cœur d'absorption, une deuxième rangée de cœurs ou
  moins de dix cœurs reconnus rendent la santé illisible (étape ultérieure) ;
- faim : dix cuisses lues ; variante de l'effet Faim reconnue (état ``hunger_effect``) ; absente avec les cœurs lus
  ou santé de monture reconnue : état ``mounted``, faim inconnue ;
- armure absente = 0 et air absent = 20 **seulement** si les cœurs et la faim sont lus sur la même trame et qu'aucune
  encre de F3 (``ink``) n'approche la zone ; sinon inconnus. Sous l'eau, les bulles sont contiguës depuis la droite ;
  une bulle qui éclate vaut 1. **Limite** : le jeu ne dessine aucune bulle à 0 d'air (noyade) comme à l'air plein ;
  l'air absent n'est pas conclu pendant que les cœurs clignotent (dégât en cours), mais une trame hors clignotement
  pendant la noyade lit 20 ;
- cœurs gelés : leurs sprites clignotants sont ceux des cœurs ordinaires en 1.20.6, donc un cœur perdu gelé est
  indiscernable d'un cœur courant pendant le clignotement : santé illisible (gabarits ambigus).

Valeurs en **points** comme le jeu : icône entière 2, moitié 1. Sans sprites (ressources absentes, pack qui les range
ailleurs), ``VitalsSprites`` est vide : aucune lecture, comportement antérieur. Module pur (numpy), aucune entrée.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .screen_contracts import frame_ok
from .screen_layout import pixels_of
from .screen_observation import Field, Problem, Quality, Source
from .state import Uncertain

HUD_SPRITES = "assets/minecraft/textures/gui/sprites/hud/"
ICON = 9  # côté d'une icône (texels)
PITCH = 8  # pas entre deux icônes (px d'interface)
ICONS_PER_ROW = 10
BAR_HALF_WIDTH = 91  # demi-largeur de la barre d'objets : bords gauche et droit des barres de survie
TOP_FROM_BOTTOM = 39  # rangée des cœurs et de la faim : hauteur d'interface - 39
UPPER_ROW = 10  # armure et air : 10 px d'interface au-dessus
OFFSETS = (-2, -1, 0, 1)  # décalages verticaux candidats d'une icône (px d'interface), à qualifier
SECOND_ROW_OFFSETS = (-3, -2, -1, 0, 1, 2)  # recherche d'une 2e rangée de cœurs autour de haut - 10
COLOR_TOLERANCE = 4  # écart maximal par canal entre un texel lu et le gabarit, à qualifier
INK_MARGIN = 8  # px d'interface de part et d'autre d'une icône où l'encre de F3 interdit de conclure à son absence
# Le fond d'une ligne de F3 dépasse son encre d'un px vers le bas et de trois au plus vers le haut (minuscules) : une
# ligne plus éloignée ne cache rien. Mesuré en 1.20.6 : la dernière ligne d'aide passe 2 px au-dessus des bulles.
INK_ABOVE, INK_BELOW = 1, 3
CONFIDENCE = 0.9
DERIVED_CONFIDENCE = 0.85
MAX_TEXTURE_BYTES = 1 << 16

HEART_TYPES = (("", None), ("poisoned_", "poisoned"), ("withered_", "withered"), ("frozen_", "frozen"))
TYPE_STATES = frozenset(state for _, state in HEART_TYPES if state)
FILLS = {None: 0, "half": 1, "full": 2}


def _heart_names():
    names = []
    for hardcore in ("", "_hardcore"):
        for blinking in ("", "_blinking"):
            names.append(f"heart/container{hardcore}{blinking}")
    for prefix in (*(p for p, _ in HEART_TYPES), "absorbing_"):
        for hardcore in ("", "hardcore_"):
            for fill in ("full", "half"):
                for blinking in ("", "_blinking"):
                    names.append(f"heart/{prefix}{hardcore}{fill}{blinking}")
    names += ["heart/vehicle_container", "heart/vehicle_full", "heart/vehicle_half"]
    return tuple(names)


SPRITE_NAMES = (*_heart_names(),
                *(f"food_{fill}{hunger}" for hunger in ("", "_hunger") for fill in ("empty", "half", "full")),
                "armor_empty", "armor_half", "armor_full", "air", "air_bursting")
"""Sprites lus sous ``HUD_SPRITES`` (sans l'extension ``.png``) ; un sprite absent retire seulement ses gabarits."""


def sprite_path(name):
    return f"{HUD_SPRITES}{name}.png"


# ---------------------------------------------------------------------------------------------------
# Gabarits
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class _Composite:
    rgb: np.ndarray  # (9, 9, 3)
    mask: np.ndarray  # (9, 9) texels opaques comparés
    value: int | None  # None : deux icônes de valeurs différentes ont le même rendu (ambiguë)
    kind: str  # heart, absorbing, vehicle, food, armor, air
    states: frozenset


def _rgba(value):
    array = np.array(value, dtype=np.uint8)
    if array.shape == (ICON, ICON, 3):
        array = np.concatenate([array, np.full((ICON, ICON, 1), 255, dtype=np.uint8)], axis=2)
    if array.shape != (ICON, ICON, 4):
        raise Uncertain("Survie : sprite de taille inattendue.")
    array.setflags(write=False)
    return array


def _compose(layers):
    """Rendu des calques superposés (le dernier par-dessus) : couleurs et masque des texels opaques. Un texel à
    transparence partielle n'est pas comparé (le monde s'y mêle) sauf si un calque opaque le recouvre ensuite."""
    rgb = np.zeros((ICON, ICON, 3), dtype=np.uint8)
    opaque = np.zeros((ICON, ICON), dtype=bool)
    partial = np.zeros((ICON, ICON), dtype=bool)
    for layer in layers:
        alpha = layer[:, :, 3]
        solid = alpha == 255
        rgb[solid] = layer[:, :, :3][solid]
        opaque |= solid
        partial = (partial | ((alpha > 0) & ~solid)) & ~solid
    mask = opaque & ~partial
    # Pas de 8 pour des icônes de 9 : la colonne de bord est partagée avec l'icône voisine, que le jeu dessine
    # ensuite par-dessus (bulle qui éclate sur le contour de la bulle pleine, par exemple) : jamais comparée.
    mask[:, 0] = mask[:, ICON - 1] = False
    return rgb, mask


def _merge(composites):
    """Fusionne les gabarits au rendu identique : même valeur et même type, états communs ; sinon ambigu."""
    merged = {}
    for item in composites:
        key = (item.mask.tobytes(), np.where(item.mask[:, :, None], item.rgb, 0).tobytes())
        known = merged.get(key)
        if known is None:
            merged[key] = item
            continue
        same = known.value == item.value and known.kind == item.kind
        merged[key] = _Composite(known.rgb, known.mask, known.value if same else None,
                                 known.kind if same else "ambiguous", known.states & item.states)
    return tuple(merged.values())


class _Bank:
    """Gabarits d'une barre empilés pour une comparaison vectorisée."""

    def __init__(self, composites):
        self.items = _merge(composites)
        if self.items:
            self.rgb = np.stack([c.rgb for c in self.items]).astype(np.int16)
            self.mask = np.stack([c.mask for c in self.items])
            # Texel d'ancrage de chaque gabarit (premier texel de son masque) : un gabarit n'est retenu que si ce texel
            # concorde, ce qui écarte presque tous les couples (position, gabarit) avant la comparaison complète.
            self.usable = self.mask.any(axis=(1, 2))
            flat = self.mask.reshape(len(self.items), -1).argmax(axis=1)
            self.anchor_rows, self.anchor_cols = flat // ICON, flat % ICON
            self.anchor_rgb = self.rgb[np.arange(len(self.items)), self.anchor_rows, self.anchor_cols]
        else:
            self.rgb = self.mask = None

    def __len__(self):
        return len(self.items)

    def matches(self, colors, uniform, tolerance):
        """Indices des gabarits qui correspondent aux texels ``colors`` (9, 9, 3) uniformes ``uniform`` (9, 9)."""
        if not self.items:
            return ()
        close = (np.abs(colors.astype(np.int16)[None] - self.rgb) <= tolerance).all(axis=-1)
        good = ((close & uniform[None]) | ~self.mask).all(axis=(1, 2)) & self.mask.any(axis=(1, 2))
        return tuple(int(i) for i in np.flatnonzero(good))


class VitalsSprites:
    """Sprites des barres de survie (``{nom: tableau (9, 9, 4) RVBA}``, noms de ``SPRITE_NAMES``) et gabarits
    composés. Une barre dont les sprites de base manquent n'a aucun gabarit : elle reste inconnue."""

    def __init__(self, sprites=None):
        self.sprites = {name: _rgba(value) for name, value in (sprites or {}).items() if name in SPRITE_NAMES}
        self.hearts = _Bank(self._hearts())
        self.vehicle = _Bank(self._layered("heart/vehicle_container", "heart/vehicle_{}", "vehicle", ()))
        self.food = _Bank(self._food())
        self.armor = _Bank(self._single({"armor_empty": 0, "armor_half": 1, "armor_full": 2}, "armor"))
        self.air = _Bank(self._single({"air": 2, "air_bursting": 1}, "air")
                         if {"air", "air_bursting"} <= set(self.sprites) else ())

    def __len__(self):
        return len(self.sprites)

    def _get(self, *names):
        return [self.sprites.get(name) for name in names]

    def _hearts(self):
        found = []
        if not {"heart/container", "heart/full", "heart/half"} <= set(self.sprites):
            return found
        for hardcore in (False, True):
            for blinking in (False, True):
                container = self.sprites.get(f"heart/container{'_hardcore' if hardcore else ''}"
                                             f"{'_blinking' if blinking else ''}")
                if container is None:
                    continue
                base = {"hardcore"} if hardcore else set()
                if blinking:
                    base.add("blinking")
                for prefix, state in HEART_TYPES:
                    for lost in ((None, "full", "half") if blinking else (None,)):
                        for fill in (None, "full", "half"):
                            layers = [container]
                            if lost is not None:
                                layers.append(self.sprites.get(self._heart(prefix, hardcore, lost, True)))
                            if fill is not None:
                                layers.append(self.sprites.get(self._heart(prefix, hardcore, fill, False)))
                            if any(layer is None for layer in layers):
                                continue
                            states = set(base)
                            if state and (lost or fill):
                                states.add(state)
                            rgb, mask = _compose(layers)
                            found.append(_Composite(rgb, mask, FILLS[fill], "heart", frozenset(states)))
                for fill in ("full", "half"):  # absorption : reconnue pour rendre la santé illisible
                    layer = self.sprites.get(self._heart("absorbing_", hardcore, fill, False))
                    if layer is not None:
                        rgb, mask = _compose([container, layer])
                        found.append(_Composite(rgb, mask, FILLS[fill], "absorbing", frozenset(base)))
        return found

    @staticmethod
    def _heart(prefix, hardcore, fill, blinking):
        return f"heart/{prefix}{'hardcore_' if hardcore else ''}{fill}{'_blinking' if blinking else ''}"

    def _layered(self, empty, filled, kind, states):
        base = self.sprites.get(empty)
        if base is None:
            return []
        found = []
        for fill in (None, "half", "full"):
            layers = [base] if fill is None else [base, self.sprites.get(filled.format(fill))]
            if any(layer is None for layer in layers):
                if fill is not None:
                    return []
                continue
            rgb, mask = _compose(layers)
            found.append(_Composite(rgb, mask, FILLS[fill], kind, frozenset(states)))
        return found

    def _food(self):
        found = self._layered("food_empty", "food_{}", "food", ())
        if found:
            found += self._layered("food_empty_hunger", "food_{}_hunger", "food", ("hunger_effect",))
        return found

    def _single(self, values, kind):
        if not set(values) <= set(self.sprites):
            return []
        found = []
        for name, value in values.items():
            rgb, mask = _compose([self.sprites[name]])
            found.append(_Composite(rgb, mask, value, kind, frozenset()))
        return found


def _sheet_rgba(sheet):
    if getattr(sheet, "width", None) != ICON or getattr(sheet, "height", None) != ICON:
        return None
    channels = getattr(sheet, "channels", None)
    if channels not in (1, 3, 4):
        return None
    raw = np.frombuffer(sheet.data, dtype=np.uint8)
    if raw.size != ICON * ICON * channels:
        return None
    raw = raw.reshape(ICON, ICON, channels)
    if channels == 1:
        raw = np.repeat(raw, 3, axis=2)
    return _rgba(raw)


def build_vitals(read, decode):
    """``VitalsSprites`` des ressources (``read(chemin) -> octets ou None`` ou mapping, ``decode(octets) ->
    PixelSheet``). Un sprite absent, illisible ou de taille inattendue est ignoré (aucune exception)."""
    found = {}
    for name in SPRITE_NAMES:
        path = sprite_path(name)
        try:
            raw = read(path) if callable(read) else read.get(path)
        except (Uncertain, OSError, ValueError):
            continue
        if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_TEXTURE_BYTES:
            continue
        try:
            array = _sheet_rgba(decode(bytes(raw)))
        except (Uncertain, ValueError):
            continue
        if array is not None:
            found[name] = array
    return VitalsSprites(found)


def hotbar_texture(read, decode):
    """``hotbar.png`` en RGBA (lignes, colonnes, 4), ou ``None`` si elle manque, ne se lit pas ou n'est pas RGBA."""
    try:
        raw = read(sprite_path("hotbar"))
        if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_TEXTURE_BYTES:
            return None
        sheet = decode(bytes(raw))
        if sheet.channels != 4:
            return None
        return np.frombuffer(sheet.data, dtype=np.uint8).reshape(sheet.height, sheet.width, 4)
    except (Uncertain, OSError, ValueError):
        return None


# ---------------------------------------------------------------------------------------------------
# Lecture
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class VitalsReading:
    """Barres de survie lues sur une trame, en points (``Field`` d'entiers) ; ``states`` : états publiés à part
    (``blinking``, ``poisoned``, ``withered``, ``frozen``, ``hardcore``, ``hunger_effect``, ``mounted``)."""

    health: Field
    food: Field
    air: Field
    armor: Field
    max_health: int | None = None
    states: tuple = ()
    problems: tuple = ()
    captured_at: float | None = None

    @property
    def any_read(self):
        return any(item.ok for item in (self.health, self.food, self.air, self.armor))


@dataclass(frozen=True)
class _Icon:
    value: int | None  # None : ambiguë
    kind: str
    states: frozenset


def _texels(pixels, x, y, scale, tolerance):
    size = ICON * scale
    if x < 0 or y < 0 or y + size > pixels.shape[0] or x + size > pixels.shape[1]:
        return None
    block = pixels[y:y + size, x:x + size].astype(np.int16).reshape(ICON, scale, ICON, scale, 3)
    first = block[:, 0, :, 0, :]
    uniform = (np.abs(block - first[:, None, :, None, :]) <= tolerance).all(axis=(1, 3, 4))
    return first, uniform


def _icon(pixels, gx, gy, scale, banks, offsets, tolerance):
    """Icône à ``(gx, gy)`` (px d'interface) : ``None`` si aucun gabarit ne correspond à aucun décalage, sinon
    ``_Icon`` (valeur ``None`` si les correspondances se contredisent). ``banks`` : gabarits candidats."""
    seen = []
    for dy in offsets:
        texels = _texels(pixels, gx * scale, (gy + dy) * scale, scale, tolerance)
        if texels is None:
            continue
        for bank in banks:
            seen.extend(bank.items[i] for i in bank.matches(*texels, tolerance))
    return _judge(seen)


def _judge(seen):
    """``_Icon`` des gabarits reconnus ``seen`` (dans l'ordre des décalages puis des barres), ``None`` s'il n'y en a
    aucun."""
    if not seen:
        return None
    meanings = {(item.value, item.kind) for item in seen}
    states = frozenset().union(*(item.states for item in seen))
    if len(meanings) != 1 or seen[0].value is None:
        return _Icon(None, "ambiguous", states)
    return _Icon(seen[0].value, seen[0].kind, states)


def _ordered(values):
    """Vrai si ``values`` suit l'ordre du jeu : pleins (2), au plus une moitié (1), puis vides (0)."""
    return all(a >= b for a, b in zip(values, values[1:], strict=False)) and values.count(1) <= 1


def _inked(pixels, x0, x1, y0, y1, scale, ink):
    """Vrai si une couleur d'``ink`` peut recouvrir la zone (px d'interface) : ``INK_MARGIN`` px de part et d'autre,
    ``INK_ABOVE`` au-dessus, ``INK_BELOW`` au-dessous."""
    if not ink:
        return False
    ys = slice(max((y0 - INK_ABOVE) * scale, 0), max((y1 + INK_BELOW) * scale, 0))
    xs = slice(max((x0 - INK_MARGIN) * scale, 0), max((x1 + INK_MARGIN) * scale, 0))
    window = pixels[ys, xs]
    if window.size == 0:
        return False
    for color in ink:
        if (window == np.array(color, dtype=np.uint8)).all(axis=-1).any():
            return True
    return False


class _Bar:
    """Résultat intermédiaire d'une barre : valeur, champ, états et problème."""

    def __init__(self, name, captured_at):
        self.name, self.captured_at = name, captured_at
        self.field = Field.unknown(Quality.UNREADABLE, captured_at, "non lue")
        self.states, self.problem = set(), None

    def read(self, value, evidence):
        self.field = Field.valid(value, Source.SCREEN, CONFIDENCE, self.captured_at, evidence)

    def derive(self, value, evidence):
        self.field = Field.valid(value, Source.DERIVED, DERIVED_CONFIDENCE, self.captured_at, evidence)

    def fail(self, why, quality=Quality.UNREADABLE):
        self.field = Field.unknown(quality, self.captured_at, why)
        self.problem = Problem(quality.value, f"vitals.{self.name}", why)


def _row(pixels, scale, xs, gy, banks, offsets, tolerance):
    """``[_icon(pixels, gx, gy, …) for gx in xs]``, calculé d'un bloc : les texels de toutes les positions
    ``(gx, décalage)`` de la rangée sont comparés ensemble aux gabarits de chaque barre (mêmes opérations, même ordre
    des correspondances que ``_icon`` ; mesuré ~4 fois plus rapide, ``read_vitals`` comptant ~60 icônes par trame)."""
    size = ICON * scale
    places, blocks = {}, []
    for index, gx in enumerate(xs):
        x = gx * scale
        for dy in offsets:
            y = (gy + dy) * scale
            if x < 0 or y < 0 or y + size > pixels.shape[0] or x + size > pixels.shape[1]:
                continue
            places[index, dy] = len(blocks)
            blocks.append(pixels[y:y + size, x:x + size])
    if not blocks:
        return [None] * len(xs)
    block = np.stack(blocks).astype(np.int16).reshape(len(blocks), ICON, scale, ICON, scale, 3)
    first = block[:, :, 0, :, 0, :]
    uniform = (np.abs(block - first[:, :, None, :, None, :]) <= tolerance).all(axis=(2, 4, 5))
    found = []  # par barre : indices des gabarits reconnus à chaque position
    for bank in banks:
        if not bank.items:
            found.append(None)
            continue
        # Préfiltre exact : la condition complète exige le texel d'ancrage proche et uniforme.
        anchored = first[:, bank.anchor_rows, bank.anchor_cols]  # (positions, gabarits, 3)
        maybe = ((np.abs(anchored - bank.anchor_rgb[None]) <= tolerance).all(axis=-1)
                 & uniform[:, bank.anchor_rows, bank.anchor_cols] & bank.usable[None])
        good = np.zeros(maybe.shape, dtype=bool)
        at, which = np.nonzero(maybe)
        if at.size:
            close = (np.abs(first[at] - bank.rgb[which]) <= tolerance).all(axis=-1)
            good[at, which] = ((close & uniform[at]) | ~bank.mask[which]).all(axis=(1, 2))
        found.append(good)
    icons = []
    for index in range(len(xs)):
        seen = []
        for dy in offsets:
            place = places.get((index, dy))
            if place is None:
                continue
            for bank, good in zip(banks, found, strict=True):
                if good is not None:
                    seen.extend(bank.items[int(i)] for i in np.flatnonzero(good[place]))
        icons.append(_judge(seen))
    return icons


def _read_hearts(bar, icons, second_row):
    if any(icon is not None and icon.value is None for icon in icons):
        return bar.fail("cœur ambigu (plusieurs lectures possibles)")
    if any(icon is not None and icon.kind == "absorbing" for icon in icons) or second_row:
        return bar.fail("cœurs d'absorption ou deuxième rangée de cœurs : santé illisible (étape ultérieure)")
    matched = [icon for icon in icons if icon is not None]
    if not matched:
        return bar.fail("cœurs absents (HUD masqué, mode créatif ou spectateur, recouvrement)", Quality.MASKED)
    if len(matched) != len(icons):
        return bar.fail(f"{len(matched)} cœurs reconnus sur {len(icons)} : santé maximale autre que 20 ou cœur "
                        "recouvert")
    states = set().union(*(icon.states for icon in matched))
    if len(states & TYPE_STATES) > 1:
        return bar.fail("cœurs de types différents")
    values = [icon.value for icon in matched]
    if not _ordered(values):
        return bar.fail("cœurs dans un ordre incohérent (pleins, une moitié, puis vides)")
    bar.states = states
    bar.read(sum(values), f"{len(values)} cœurs reconnus par gabarits")


def _read_food(bar, icons, vehicle, hearts_ok):
    if any(icon is not None and icon.value is None for icon in (*icons, *vehicle)):
        return bar.fail("icône de faim ambiguë")
    matched = [icon for icon in icons if icon is not None]
    mounted = [icon for icon in vehicle if icon is not None]
    if mounted and matched:
        return bar.fail("faim et santé de monture mêlées")
    if not matched:
        if mounted or hearts_ok:
            bar.states.add("mounted")
            return bar.fail("faim remplacée par la santé de la monture", Quality.MASKED)
        return bar.fail("faim absente (HUD masqué, recouvrement)", Quality.MASKED)
    if len(matched) != len(icons):
        return bar.fail(f"{len(matched)} cuisses reconnues sur {len(icons)}")
    values = [icon.value for icon in matched]
    if not _ordered(values):
        return bar.fail("faim dans un ordre incohérent (pleines, une moitié, puis vides)")
    bar.states = set().union(*(icon.states for icon in matched))
    bar.read(sum(values), f"{len(values)} cuisses reconnues par gabarits")


def _read_armor(bar, icons, base_ok, inked):
    if any(icon is not None and icon.value is None for icon in icons):
        return bar.fail("plastron ambigu")
    matched = [icon for icon in icons if icon is not None]
    if not matched:
        if base_ok and not inked:
            return bar.derive(0, "armure absente avec les cœurs et la faim lus sur la même trame")
        return bar.fail("armure absente non concluante (HUD non prouvé ou zone recouverte par F3)", Quality.MASKED)
    if len(matched) != len(icons):
        return bar.fail(f"{len(matched)} plastrons reconnus sur {len(icons)}")
    values = [icon.value for icon in matched]
    if not _ordered(values):
        return bar.fail("armure dans un ordre incohérent")
    bar.read(sum(values), f"{len(values)} plastrons reconnus par gabarits")


def _read_air(bar, icons, base_ok, inked, hurt):
    if any(icon is not None and icon.value is None for icon in icons):
        return bar.fail("bulle ambiguë")
    count = next((i for i, icon in enumerate(icons) if icon is None), len(icons))
    if any(icon is not None for icon in icons[count:]):
        return bar.fail("bulles non contiguës depuis la droite")
    # Les bulles se suivent depuis la droite : la première place vide suffit à conclure, si F3 ne la recouvre pas.
    if count < len(icons) and (not base_ok or inked(count)):
        return bar.fail("air non concluant (HUD non prouvé ou zone recouverte par F3)", Quality.MASKED)
    if count == 0:
        if hurt:
            # Le jeu ne dessine aucune bulle à 0 d'air (noyade) comme à l'air plein : un dégât en cours (cœurs qui
            # clignotent) interdit de conclure.
            return bar.fail("air absent pendant un dégât (noyade possible) : non concluant", Quality.MASKED)
        return bar.derive(20, "air absent (plein) avec les cœurs et la faim lus sur la même trame")
    values = [icon.value for icon in icons[:count]]
    if not _ordered(values):
        return bar.fail("bulles dans un ordre incohérent (pleines, une qui éclate)")
    bar.read(sum(values), f"{count} bulles reconnues par gabarits")


def _unknown_reading(captured_at, why):
    gone = Field.unknown(Quality.UNREADABLE, captured_at, why)
    return VitalsReading(gone, gone, gone, gone, problems=(Problem("unreadable", "vitals", why),),
                         captured_at=captured_at)


def read_vitals(frame, scale, *, captured_at, sprites, ink=(), tolerance=COLOR_TOLERANCE) -> VitalsReading:
    """``VitalsReading`` d'une trame en vue de jeu à l'échelle d'interface ``scale`` ; ``ink`` : couleurs du texte de
    F3, qui interdisent de conclure à l'absence d'une barre près de laquelle elles apparaissent. Ne lève jamais pour une
    trame illisible : tout devient inconnu avec un ``Problem``."""
    if not isinstance(sprites, VitalsSprites) or not len(sprites):
        return _unknown_reading(captured_at, "sprites des barres de survie indisponibles")
    if not frame_ok(frame) or type(scale) is not int or scale < 1:
        return _unknown_reading(captured_at, "trame ou échelle invalide")
    pixels = pixels_of(frame)
    gui_width, gui_height = -(-frame.width // scale), -(-frame.height // scale)
    left, right = gui_width // 2 - BAR_HALF_WIDTH, gui_width // 2 + BAR_HALF_WIDTH
    top, upper = gui_height - TOP_FROM_BOTTOM, gui_height - TOP_FROM_BOTTOM - UPPER_ROW
    lefts = [left + PITCH * i for i in range(ICONS_PER_ROW)]
    rights = [right - ICON - PITCH * i for i in range(ICONS_PER_ROW)]
    ink = tuple(ink)

    health, food, air, armor = (_Bar(name, captured_at) for name in ("health", "food", "air", "armor"))
    if len(sprites.hearts):
        hearts = _row(pixels, scale, lefts, top, (sprites.hearts,), OFFSETS, tolerance)
        second = _row(pixels, scale, lefts, upper, (sprites.hearts,), SECOND_ROW_OFFSETS, tolerance)
        _read_hearts(health, hearts, any(icon is not None for icon in second))
    else:
        health.fail("sprites des cœurs indisponibles", Quality.MASKED)
    if len(sprites.food):
        vehicle = (_row(pixels, scale, rights, top, (sprites.vehicle,), OFFSETS, tolerance)
                   if len(sprites.vehicle) else [])
        _read_food(food, _row(pixels, scale, rights, top, (sprites.food,), OFFSETS, tolerance), vehicle,
                   health.field.ok)
    else:
        food.fail("sprites de la faim indisponibles", Quality.MASKED)
    base_ok = health.field.ok and food.field.ok
    if len(sprites.armor):
        # Le jeu dessine les dix plastrons dès le premier point : une seule place vide non recouverte suffit.
        inked = all(_inked(pixels, x, x + ICON, upper, upper + ICON, scale, ink) for x in lefts)
        _read_armor(armor, _row(pixels, scale, lefts, upper, (sprites.armor,), OFFSETS, tolerance), base_ok, inked)
    else:
        armor.fail("sprites de l'armure indisponibles", Quality.MASKED)
    if len(sprites.air):
        _read_air(air, _row(pixels, scale, rights, upper, (sprites.air,), OFFSETS, tolerance), base_ok,
                  lambda i: _inked(pixels, rights[i], rights[i] + ICON, upper, upper + ICON, scale, ink),
                  "blinking" in health.states)
    else:
        air.fail("sprites de l'air indisponibles", Quality.MASKED)

    bars = (health, food, air, armor)
    states = tuple(sorted(set().union(*(bar.states for bar in bars))))
    problems = tuple(bar.problem for bar in bars if bar.problem is not None)
    return VitalsReading(health.field, food.field, air.field, armor.field,
                         max_health=20 if health.field.ok else None, states=states, problems=problems,
                         captured_at=captured_at)


def vitals_dict(reading):
    """Forme publique (``metadata.vitals``) : points ou ``None``, santé maximale, états, horodatage ; ``None`` si
    aucune barre n'est lue."""
    if not isinstance(reading, VitalsReading) or not reading.any_read:
        return None
    values = {name: getattr(reading, name).value if getattr(reading, name).ok else None
              for name in ("health", "food", "air", "armor")}
    return {**values, "max_health": reading.max_health, "states": list(reading.states),
            "captured_at": reading.captured_at}


__all__ = ["COLOR_TOLERANCE", "HUD_SPRITES", "OFFSETS", "SPRITE_NAMES", "VitalsReading", "VitalsSprites",
           "build_vitals", "hotbar_texture", "read_vitals", "sprite_path", "vitals_dict"]
