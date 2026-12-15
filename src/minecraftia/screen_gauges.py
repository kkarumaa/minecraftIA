"""Jauges du four lues par **masque de forme** (lot E8.3, docs/fabrication-cuisson.md).

La flèche de progression et la flamme du four ne sont pas des aplats : ce sont des formes posées sur le fond du
menu, que le client dessine à partir de deux sprites de ses ressources (1.20.6 :
``textures/gui/sprites/container/furnace/burn_progress.png``, 24 x 16 texels, et ``lit_progress.png``, 14 x 14). Une
lecture colonne par colonne de la zone entière (``screen_menus._read_progress``) mêle donc fond et forme. Ce module
lit **seulement les pixels de la forme**, à l'échelle de l'interface :

- **flèche** : les texels du sprite de la couleur « pleine » (blanc en vanilla) forment le masque. Chacun est soit
  de la couleur pleine (déjà rempli), soit de la couleur vide (``progress_empty``, gris 139 en vanilla) ou du fond du
  menu (le fond baké porte la flèche vide une rangée plus bas que le sprite, donc pointe et haut de tige y sont
  nus). Le sprite est dessiné de gauche à droite : colonnes pleines, puis colonnes vides, jamais l'inverse. Fraction
  = colonnes pleines sur colonnes du masque. Le décalage vertical du sprite dans la zone (0 ou 1 texel : le fond
  vanilla porte la flèche vide une rangée plus bas que la zone) est celui pour lequel le masque est cohérent ;
- **flamme** : les texels du sprite qui ne sont ni de la couleur du fond ni de la couleur vide forment le masque.
  Chacun est soit de sa couleur de sprite (allumé), soit de la couleur du fond ou du gris vide (éteint). Le sprite est
  dessiné de bas en haut : rangées allumées en bas, éteintes en haut. Fraction = rangées allumées sur rangées du
  masque.

Tout pixel du masque d'une autre couleur (survol, infobulle, objet porté), tout texel non uniforme à l'échelle, tout
ordre incohérent : **illisible**, jamais un nombre. Sans les sprites (ressources indisponibles, pack qui les
redessine, version qui les range ailleurs), ``GaugeSet`` est vide et le comportement est celui d'avant.

Aucun chemin de version n'est lu ici en dur hors des constantes ``ARROW_TEXTURE`` et ``FLAME_TEXTURE``, comme
``screen_templates.SILHOUETTE_TEXTURES`` ; un chemin absent des ressources configurées ne donne aucune jauge.
"""

from __future__ import annotations

import numpy as np

from .state import Uncertain

ARROW_TEXTURE = "assets/minecraft/textures/gui/sprites/container/furnace/burn_progress.png"
FLAME_TEXTURE = "assets/minecraft/textures/gui/sprites/container/furnace/lit_progress.png"
ARROW_SIZE = (24, 16)  # largeur, hauteur du sprite (texels)
FLAME_SIZE = (14, 14)
ARROW_OFFSETS = (0, 1)  # décalages verticaux candidats du sprite dans la zone de la flèche (texels)
MIN_MASK_TEXELS = 8  # texels du masque au moins : un sprite presque vide ne prouve rien
MAX_TEXTURE_BYTES = 1 << 20


def _near(block, color, tolerance):
    """Masque des pixels de ``block`` (..., 3) dont chaque canal est à ``tolerance`` de ``color``."""
    return (np.abs(block.astype(np.int16) - np.array(color, dtype=np.int16)) <= tolerance).all(axis=-1)


def _rgb(sheet, size):
    """Tableau (hauteur, largeur, 3) d'un ``PixelSheet`` de la taille ``size`` sans transparence, sinon ``None``."""
    width, height = size
    if getattr(sheet, "width", None) != width or getattr(sheet, "height", None) != height:
        return None
    channels = getattr(sheet, "channels", None)
    if channels not in (1, 3, 4):
        return None
    raw = np.frombuffer(sheet.data, dtype=np.uint8)
    if raw.size != width * height * channels:
        return None
    raw = raw.reshape(height, width, channels)
    if channels == 4:
        if (raw[:, :, 3] != 255).any():
            return None  # sprite à transparence : la lecture par masque de couleurs ne s'y applique pas
        return raw[:, :, :3].copy()
    return raw.copy() if channels == 3 else np.repeat(raw, 3, axis=2)


class GaugeSet:
    """Sprites de la flèche (``arrow``, 16 x 24 x 3) et de la flamme (``flame``, 14 x 14 x 3), ``None`` si absents."""

    def __init__(self, arrow=None, flame=None):
        self.arrow = self._checked(arrow, ARROW_SIZE)
        self.flame = self._checked(flame, FLAME_SIZE)

    @staticmethod
    def _checked(value, size):
        if value is None:
            return None
        array = np.array(value, dtype=np.uint8)
        if array.shape != (size[1], size[0], 3):
            raise Uncertain("Jauge : sprite de taille inattendue.")
        array.setflags(write=False)
        return array

    def __len__(self):
        return sum(sprite is not None for sprite in (self.arrow, self.flame))


def build_gauges(read, decode):
    """``GaugeSet`` des ressources (``read(chemin) -> octets ou None``, ``decode(octets) -> PixelSheet``). Une texture
    absente, illisible, de taille inattendue ou à transparence est ignorée (aucune exception)."""
    found = {}
    for key, path, size in (("arrow", ARROW_TEXTURE, ARROW_SIZE), ("flame", FLAME_TEXTURE, FLAME_SIZE)):
        raw = read(path) if callable(read) else read.get(path)
        if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_TEXTURE_BYTES:
            continue
        try:
            sheet = decode(bytes(raw))
        except (Uncertain, ValueError):
            continue
        array = _rgb(sheet, size)
        if array is not None:
            found[key] = array
    return GaugeSet(**found)


def _texels(block, scale, columns, rows):
    """Texels d'un bloc de pixels ``rows x scale`` sur ``columns x scale`` : ``(couleurs (rows, columns, 3), uniforme
    (rows, columns))`` ; un texel est uniforme si tous ses pixels sont identiques."""
    cells = block.reshape(rows, scale, columns, scale, 3)
    first = cells[:, 0, :, 0, :]
    uniform = (cells == first[:, None, :, None, :]).all(axis=(1, 3, 4))
    return first, uniform


def _read_arrow_at(pixels, region, scale, sprite, offset, empty, full, tolerance, panel=None):
    width, height = ARROW_SIZE
    x0, y0 = region.x, region.y + offset * scale
    if y0 + height * scale > region.bottom or x0 + width * scale > region.right:
        return None, "sprite hors de la zone"
    block = pixels[y0:y0 + height * scale, x0:x0 + width * scale]
    mask = _near(sprite, full, tolerance)
    if int(mask.sum()) < MIN_MASK_TEXELS:
        return None, "masque de la flèche vide"
    colors, uniform = _texels(block, scale, width, height)
    if not uniform[mask].all():
        return None, "flèche : texel non uniforme (recouverte ?)"
    is_full, is_empty = _near(colors, full, tolerance), _near(colors, empty, tolerance)
    if panel is not None:
        # Le fond du menu porte la flèche vide une rangée plus bas que le sprite : les texels du haut de la forme
        # (pointe, haut de la tige) y voient le fond nu, pas le gris de la flèche vide (E8.3, 10.72).
        is_empty |= _near(colors, panel, tolerance)
    if not (is_full | is_empty)[mask].all():
        return None, "flèche : pixel de la forme ni vide ni plein (survol, infobulle ?)"
    states = []
    for column in range(width):
        cells = mask[:, column]
        if not cells.any():
            continue
        if is_full[cells, column].all():
            states.append(True)
        elif is_empty[cells, column].all():
            states.append(False)
        else:
            return None, "flèche : colonne mêlant vide et plein"
    if any(not earlier and later for earlier, later in zip(states, states[1:], strict=False)):
        return None, "flèche : colonnes pleines non contiguës depuis la gauche"
    return sum(states) / len(states), f"flèche du four : {sum(states)}/{len(states)} colonnes de la forme"


def read_arrow(pixels, region, scale, gauges, *, empty, full, tolerance=0, panel=None):
    """``(fraction 0..1, détail)`` de la flèche, ou ``(None, motif)`` si illisible. ``pixels`` : (hauteur, largeur, 3)
    de la trame ; ``region`` : ``Rect`` de la flèche (px client) ; ``empty`` et ``full`` : couleurs RVB ; ``panel`` :
    couleur du fond du menu, qu'un texel non encore rempli montre là où la flèche vide du fond ne le couvre pas."""
    sprite = getattr(gauges, "arrow", None)
    if sprite is None:
        return None, "sprite de la flèche indisponible"
    outcomes = [_read_arrow_at(pixels, region, scale, sprite, offset, empty, full, tolerance, panel)
                for offset in ARROW_OFFSETS]
    valid = [(value, detail) for value, detail in outcomes if value is not None]
    if not valid:
        return None, "flèche : aucune position du sprite n'est cohérente (" + "; ".join(
            detail for _, detail in outcomes) + ")"
    if len({value for value, _ in valid}) != 1:
        return None, "flèche : deux positions cohérentes, lectures différentes"
    return valid[0]


def read_flame(pixels, region, scale, gauges, *, panel, empty, tolerance=0):
    """``(fraction 0..1, détail)`` de la flamme (rangées allumées depuis le bas), ou ``(None, motif)``. ``panel`` :
    couleur du fond du menu ; ``empty`` : gris de la flamme éteinte."""
    sprite = getattr(gauges, "flame", None)
    if sprite is None:
        return None, "sprite de la flamme indisponible"
    width, height = FLAME_SIZE
    if region.width < width * scale or region.height < height * scale:
        return None, "zone de la flamme trop petite"
    block = pixels[region.y:region.y + height * scale, region.x:region.x + width * scale]
    mask = ~(_near(sprite, panel, tolerance) | _near(sprite, empty, tolerance))
    if int(mask.sum()) < MIN_MASK_TEXELS:
        return None, "masque de la flamme vide"
    colors, uniform = _texels(block, scale, width, height)
    if not uniform[mask].all():
        return None, "flamme : texel non uniforme (recouverte ?)"
    lit = (np.abs(colors.astype(np.int16) - sprite.astype(np.int16)) <= tolerance).all(axis=-1)
    unlit = _near(colors, panel, tolerance) | _near(colors, empty, tolerance)
    if not (lit | unlit)[mask].all():
        return None, "flamme : pixel de la forme ni allumé ni éteint (survol, infobulle ?)"
    states = []
    for row in range(height - 1, -1, -1):
        cells = mask[row]
        if not cells.any():
            continue
        if lit[row, cells].all():
            states.append(True)
        elif unlit[row, cells].all():
            states.append(False)
        else:
            return None, "flamme : rangée mêlant allumé et éteint"
    if any(not earlier and later for earlier, later in zip(states, states[1:], strict=False)):
        return None, "flamme : rangées allumées non contiguës depuis le bas"
    return sum(states) / len(states), f"flamme du four : {sum(states)}/{len(states)} rangées de la forme"


__all__ = ["ARROW_OFFSETS", "ARROW_SIZE", "ARROW_TEXTURE", "FLAME_SIZE", "FLAME_TEXTURE", "GaugeSet", "build_gauges",
           "read_arrow", "read_flame"]
