"""Images fictives des effets (tâche D1) : icônes tirées du nom, rangée d'icônes de la vue de jeu, panneau de
l'inventaire. Rien ne provient de Minecraft ; les positions suivent celles que suppose ``minecraftia.effects``."""

import random

import numpy as np

import screen_fixtures as fx
from minecraftia.effects import EFFECTS, EffectSprites

DURATION_INK, DURATION_SHADOW = (127, 127, 127), (31, 31, 31)
PANEL_COLOR = (60, 60, 60)
VEIL = 0x90 / 255


def icon(name):
    """Icône 18 x 18 RVBA : un tour transparent d'un texel, des couleurs franches à l'intérieur."""
    rng = random.Random(f"effect:{name}")
    palette = [tuple(rng.randrange(0, 256) for _ in range(3)) for _ in range(5)]
    texels = np.zeros((18, 18, 4), dtype=np.uint8)
    for row in range(1, 17):
        for column in range(1, 17):
            texels[row, column] = (*rng.choice(palette), 255)
    return texels


def sprites(names=EFFECTS):
    return EffectSprites({name: icon(name) for name in names})


def draw_icon(canvas, name, x, y, scale, alpha=1.0):
    """``x, y`` en px client ; ``alpha`` : icône qui clignote, mêlée au fond uni du canevas."""
    for row, line in enumerate(icon(name)):
        for column, texel in enumerate(line):
            if texel[3]:
                color = tuple(round(int(c) * alpha + b * (1 - alpha))
                              for c, b in zip(texel[:3], fx.BACKGROUND, strict=True))
                canvas.rect(x + column * scale, y + row * scale, scale, scale, color)


def hud_place(canvas, slot, scale):
    """Coin de l'icône de la case ``slot`` (1 : la plus à droite) en vue de jeu, en px client."""
    return (canvas.width // scale - 25 * slot + 3) * scale, 4 * scale


def draw_hud(canvas, names, scale=2, alpha=1.0):
    for slot, name in enumerate(names, start=1):
        draw_icon(canvas, name, *hud_place(canvas, slot, scale), scale, alpha)


def veil(canvas, x, y, width, height):
    """Fond translucide d'une ligne de F3 sur la zone donnée."""
    for row in range(y, y + height):
        start, end = (row * canvas.width + x) * 3, (row * canvas.width + x + width) * 3
        canvas.pixels[start:end] = bytes(round(v * (1 - VEIL) + 80 * VEIL) for v in canvas.pixels[start:end])


def clock_text(seconds):
    hours, rest = divmod(int(seconds), 3600)
    text = f"{rest // 60:02d}:{rest % 60:02d}"
    return f"{hours:02d}:{text}" if hours else text


def draw_panel(canvas, gui, effects, scale=2, step=33):
    """Panneaux à droite du fond ``gui`` : ``effects`` : suite de ``(nom, texte de la durée)``."""
    left = gui.right + 2 * scale
    for rank, (name, text) in enumerate(effects):
        top = gui.y + rank * step * scale
        canvas.rect(left, top, 120 * scale, 32 * scale, PANEL_COLOR)
        draw_icon(canvas, name, left + 6 * scale, top + 7 * scale, scale)
        for at, char in enumerate(text):
            x, y = left + (28 + at * fx.ADVANCE) * scale, top + 16 * scale
            canvas.glyph(x + scale, y + scale, char, scale, DURATION_SHADOW)
            canvas.glyph(x, y, char, scale, DURATION_INK)
