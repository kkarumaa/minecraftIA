"""Icônes fictives pour le lot L5 : motif 16 x 16 tiré de l'identifiant, quantité, barre de durabilité, reflet.

Rien ne provient de Minecraft. Le motif a des pixels transparents (fond de case visible), quatre couleurs
dérivées de l'identifiant et une zone basse droite distincte de la quantité, pour que la neutralisation de la
quantité et de la durabilité soit réellement testée.
"""

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import screen_fixtures as fx
from minecraftia.screen_contracts import Rect
from minecraftia.screen_icons import FingerprintIconReader, IconCalibration, IconGeometry
from minecraftia.screen_observation import NOT_READ, Field, Source
from minecraftia.screen_profile import ClientProfile

CELLS = 16
SLOT_ORIGIN = (40, 30)


def pattern(item):
    """16 x 16 cellules : ``None`` (transparent) ou une couleur, déterministe par identifiant."""
    rng = random.Random(f"icon:{item}")
    palette = [tuple(rng.randrange(20, 235) for _ in range(3)) for _ in range(4)]
    return [[None if rng.random() < 0.2 else rng.choice(palette) for _ in range(CELLS)] for _ in range(CELLS)]


def tint(color, phase):
    """Reflet fictif : mélange violet qui dépend de la phase (animation)."""
    glint = (110 + phase * 9 % 90, 40, 200 - phase * 7 % 80)
    return tuple((c * 3 + g) // 4 for c, g in zip(color, glint, strict=True))


def icon_frame(item, count=1, scale=2, durability=None, glint=None, width=400, height=240, overlay=None):
    """Trame avec une case (fond uni, icône, quantité, barre) ; retourne ``(frame, icon_rect)``.

    ``item=None`` : case vide. ``durability`` : fraction 0..1 ou ``None``. ``glint`` : phase entière ou ``None``.
    ``overlay`` : ``(x, y, w, h, couleur)`` en pixels d'interface, dessiné par-dessus l'icône.
    """
    canvas = fx.Canvas(width, height)
    x0, y0 = SLOT_ORIGIN
    canvas.rect(x0, y0, 18 * scale, 18 * scale, fx.SLOT_FILL)
    ix, iy = x0 + scale, y0 + scale
    if item is not None:
        for row, line in enumerate(pattern(item)):
            for col, color in enumerate(line):
                if color is not None:
                    canvas.rect(ix + col * scale, iy + row * scale, scale, scale,
                                tint(color, glint) if glint is not None else color)
        if durability is not None:
            canvas.rect(ix + 2 * scale, iy + 13 * scale, 13 * scale, 2 * scale, (0, 0, 0))
            canvas.rect(ix + 2 * scale, iy + 13 * scale, max(1, round(13 * durability)) * scale, scale, (0, 255, 0))
        if count > 1:
            label = str(count)
            canvas.text(ix + 16 * scale - fx.text_width(label, scale), iy + 9 * scale, label, scale)
    if overlay is not None:
        ox, oy, ow, oh, color = overlay
        canvas.rect(ix + ox * scale, iy + oy * scale, ow * scale, oh * scale, color)
    return canvas.freeze(), Rect(ix, iy, CELLS * scale, CELLS * scale)


def tooltip_frame(name, scale=2, color=fx.TEXT, width=400, height=120):
    """Trame avec la première ligne d'une infobulle ; retourne ``(frame, rect)`` pour ``TemplateGlyphReader``."""
    canvas = fx.Canvas(width, height)
    canvas.text(10 * scale, 4 * scale, name, scale, color=color)
    width_px = fx.text_width(name, scale) + 2 * scale
    return canvas.freeze(), Rect(10 * scale, 4 * scale, width_px, (fx.GLYPH_H + 1) * scale)


def bordered_tooltip(name, scale=4, *, tinted=False, color=(252, 252, 252), border=True, second_line=False):
    """Infobulle fictive avec liseré et teintes aux bornes des enveloppes mesurées."""
    canvas = fx.Canvas(400, 120)
    x, y = 10 * scale, 4 * scale
    rect = Rect(x, y, (len(name) * fx.ADVANCE + 2) * scale, (fx.GLYPH_H + 1) * scale)
    if border:
        canvas.rect(x - 3 * scale, y - 3 * scale, rect.width + 4 * scale, rect.height + 5 * scale, (27, 12, 27))
        canvas.rect(x, y - 3 * scale, rect.width, scale, (44, 8, 99))
        canvas.rect(x - 3 * scale, y, scale, rect.height, (39, 20, 92))
        canvas.rect(rect.right, y, scale, rect.height, (38, 6, 82))
        if not second_line:
            canvas.rect(x, rect.bottom + scale, rect.width, scale, (29, 6, 62))
    for advance, char in enumerate(name):
        canvas.glyph(x + (advance * fx.ADVANCE + 1) * scale, y + scale, char, scale, (62, 62, 62))
    for advance, char in enumerate(name):
        canvas.glyph(x + advance * fx.ADVANCE * scale, y, char, scale, color)
    if tinted:
        tones = {(252, 252, 252): (239, 245, 252), (62, 62, 62): (61, 67, 73), (27, 12, 27): (30, 23, 47)}
        for row in range(y, rect.bottom):
            for col in range(x, x + 2 * fx.ADVANCE * scale):
                at = (row * canvas.width + col) * 3
                rgb = tuple(canvas.pixels[at:at + 3])
                if (row + col) % 3 and rgb in tones:
                    canvas.pixels[at:at + 3] = bytes(tones[rgb])
    return canvas, rect


def client_profile(scale=2, packs=("vanilla",), language="en_us", version="1.20.6"):
    def config(value):
        return Field.valid(value, Source.CONFIG, 0.9, None, "test")
    return ClientProfile(
        resolution=(1280, 720), version=config(version), language=config(language),
        gui_scale=Field.valid(scale, Source.DERIVED, 1.0, None, "test"),
        resource_packs=config(tuple(packs)) if packs is not None else NOT_READ)


def learned_reader(item, frame, rect, scale=2):
    """Lecteur d'empreintes qui ne connaît que l'icône de ``rect`` (dans ``frame``), apprise comme ``item``."""
    profile = client_profile(scale)
    geometry = IconGeometry(scale)
    calibration = IconCalibration.empty(profile, geometry)
    probe = FingerprintIconReader(geometry, calibration)
    calibration = calibration.with_item(probe.fingerprint(frame, rect).exact, item)
    return FingerprintIconReader(geometry, calibration, profile=profile)
