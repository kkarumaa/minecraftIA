"""Opérations de pixels communes aux lecteurs d'écran, écrites pour la vitesse (sur des tableaux numpy).

Les masques de couleur portent sur toute la trame : ``(pixels == couleur).all(axis=2)`` réduit un axe de longueur 3 et
coûte plusieurs fois plus cher que la comparaison canal par canal ci-dessous (mesuré : ~44 ms contre ~8 ms sur une
trame de 2752 x 1104). Les résultats sont identiques bit à bit à ceux des formulations d'origine.
"""

import threading

import numpy as np


def color_mask(pixels, color, tolerance=0):
    """Masque booléen des pixels de ``pixels`` (``(..., 3)``, uint8) dont chaque canal est à ``tolerance`` près de
    ``color`` (0 : couleur exacte)."""
    channels = []
    for index, value in enumerate(color):
        channel = pixels[..., index]
        if tolerance == 0:
            channels.append(channel == value)
        else:
            channels.append((channel >= max(value - tolerance, 0)) & (channel <= min(value + tolerance, 255)))
    mask = channels[0]
    for other in channels[1:]:
        mask &= other  # ``channels[0]`` est un tableau neuf : pas d'effet sur ``pixels``
    return mask


def spread_exceeds(pixels, spread, *, sample=16):
    """Vrai si, sur au moins un canal, l'écart entre le plus sombre et le plus clair des pixels dépasse ``spread``.

    Un échantillon sert de sortie rapide (son écart minorant celui de la trame) ; sinon la trame entière est
    parcourue canal par canal."""
    for view in (pixels[::sample, ::sample], pixels):
        for index in range(pixels.shape[-1]):
            channel = view[..., index]
            if int(channel.max()) - int(channel.min()) > spread:
                return True
    return False


# ---------------------------------------------------------------------------------------------------
# Clés de couleur empaquetées : un entier de 24 bits par pixel (R | V << 8 | B << 16)
# ---------------------------------------------------------------------------------------------------
#
# Un masque de couleur exacte sur la trame RVB coûte trois comparaisons de canaux à pas de 3 octets et deux ET
# (~4,3 ms par couleur sur 2752 x 1104). Empaquetée une fois, la trame se lit par une seule comparaison d'entiers par
# couleur (~0,4 ms) ; ``keys == pack(couleur)`` est égal bit à bit à ``color_mask(pixels, couleur, 0)``, et l'égalité
# de deux clés à celle des trois canaux. Les rangées ne sont empaquetées qu'à la demande (une lecture de quelques
# rangées n'empaquette pas toute la trame) et la mémoire tient les deux dernières trames, celles d'une rafale.

_PACKED_FRAMES = 2
PACKED_BANDS = 64  # bandes mémorisées par trame (F3 en lit une trentaine)
NARROW = 4  # une région plus étroite que largeur / NARROW est empaquetée seule


def pack_color(color):
    """Clé empaquetée d'une couleur ``(r, v, b)``."""
    return int(color[0]) | int(color[1]) << 8 | int(color[2]) << 16


class PackedRows:
    """Clés empaquetées d'une trame aux octets immuables (``bytes``), calculées par bande de rangées à la demande.

    Les lectures de F3 reprennent toujours les mêmes bandes (repérage de l'encre, puis lignes) : chacune n'est
    empaquetée qu'une fois. Une région étroite (quantité d'une case) est empaquetée seule, sans mémoire. Aucun tampon
    de la taille de la trame n'est alloué : son premier accès coûterait plus que le calcul lui-même."""

    __slots__ = ("rgb", "width", "height", "_bands")

    def __init__(self, rgb, width, height):
        self.rgb, self.width, self.height = rgb, width, height
        self._bands = {}  # (haut, bas) -> clés de la bande sur toute la largeur

    def region(self, left, top, right, bottom):
        """Clés (lecture seule) du rectangle ``[left, right) x [top, bottom)``, supposé dans la trame."""
        band = self._bands.get((top, bottom))
        if band is None:
            if (right - left) * NARROW < self.width:
                return self._pack(left, top, right, bottom)
            band = self._pack(0, top, self.width, bottom)
            if len(self._bands) >= PACKED_BANDS:
                self._bands.clear()
            self._bands[top, bottom] = band
        return band[:, left:right]

    def _pack(self, left, top, right, bottom):
        # Lecture de quatre octets au pas de trois : le quatrième (premier octet du pixel suivant) est effacé par le
        # masque. Le dernier pixel de la trame n'a pas de quatrième octet : la dernière rangée est alors complétée.
        stride = 3 * self.width
        shape = (bottom - top, right - left)
        offset = top * stride + 3 * left
        if bottom == self.height and right == self.width:
            data = self.rgb[top * stride:] + b"\0"
            offset = 3 * left
        else:
            data = self.rgb
        keys = np.ndarray(shape, dtype="<u4", buffer=data, offset=offset, strides=(stride, 3)) & np.uint32(0xFFFFFF)
        keys.flags.writeable = False
        return keys


_packed_lock = threading.Lock()
_packed_recent = []  # [PackedRows], la plus récente en tête


def packed_rows(frame):
    """``PackedRows`` de ``frame`` (``rgb`` de type ``bytes``, longueur exacte), ou ``None`` : octets modifiables
    (``bytearray``, qu'on ne peut pas mémoriser) ou trame incohérente. Les deux dernières trames sont mémorisées par
    identité de leurs octets."""
    rgb, width, height = frame.rgb, frame.width, frame.height
    if (type(rgb) is not bytes or type(width) is not int or type(height) is not int or width < 1 or height < 1
            or len(rgb) != width * height * 3):
        return None
    with _packed_lock:
        for index, packed in enumerate(_packed_recent):
            if packed.rgb is rgb and packed.width == width and packed.height == height:
                if index:
                    _packed_recent.insert(0, _packed_recent.pop(index))
                return packed
        packed = PackedRows(rgb, width, height)
        _packed_recent.insert(0, packed)
        del _packed_recent[_PACKED_FRAMES:]
        return packed
