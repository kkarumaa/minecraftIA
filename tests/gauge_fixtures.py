"""Jauges du four : sprites de la flèche et de la flamme du client vanilla 1.20.6 (E8.3), recopiés ici pour des tests
sans le jar, et leur dessin à l'échelle de l'interface.

Les motifs reproduisent ``textures/gui/sprites/container/furnace/burn_progress.png`` (24 x 16) et ``lit_progress.png``
(14 x 14), plus le fond baké de ``textures/gui/container/furnace.png`` (flèche vide et flamme éteinte), lus en lecture
seule dans le jar 1.20.6 le 2026-12-15. Un test compare ces motifs au jar quand il est présent."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import numpy as np

PALETTE = {".": (198, 198, 198), "s": (139, 139, 139), "d": (104, 104, 104), "w": (255, 255, 255),
           "r": (216, 76, 69), "o": (255, 182, 0), "y": (255, 255, 31)}
ARROW_ART = (
    "...............w........",
    "...............ww.......",
    "...............www......",
    "...............wwww.....",
    "...............wwwww....",
    "...............wwwwww...",
    ".wwwwwwwwwwwwwwwwwwwww..",
    ".wwwwwwwwwwwwwwwwwwwwww.",
    ".wwwwwwwwwwwwwwwwwwwwwd.",
    ".ddddddddddddddwwwwwwd..",
    "...............wwwwwd...",
    "...............wwwwd....",
    "...............wwwd.....",
    "...............wwd......",
    "...............wd.......",
    "...............d........",
)
FLAME_ART = (
    ".r.........r..",
    ".or...r...ros.",
    "..o...o...o.s.",
    ".rys..yr..yr..",
    ".oys...o..yo..",
    ".yws..ros.wys.",
    "ryos..yos.oyr.",
    "owrs.rwys.ryos",
    "yws..oyrs..wys",
    "wwo..owss.owys",
    "rwys.yws..ywrs",
    ".wws.ywy..wws.",
    "owos.owws.owo.",
    ".sss..sss..sss",
)
FLAME_BG = (  # flamme éteinte baked dans le fond du menu : gris 139 sur le fond 198
    "..............",
    "..s.........s.",
    "..s.........s.",
    "...s...s...s..",
    "...s...s...s..",
    "..ss....s..ss.",
    "..ss....s..ss.",
    ".sss...ss..sss",
    ".ss....ss...ss",
    ".ss...sss...ss",
    ".sss..ss...sss",
    "..ss..ss...ss.",
    "..ss..sss..ss.",
    ".sss..sss..sss",
)
FLAME_ORIGIN = (56, 36)
ARROW_COLUMNS = 22  # colonnes du masque (texels blancs) du sprite de la flèche


def art_array(art):
    return np.array([[PALETTE[char] for char in row] for row in art], dtype=np.uint8)


def gauge_set():
    """``GaugeSet`` des sprites vanilla 1.20.6 recopiés."""
    from minecraftia.screen_gauges import GaugeSet
    return GaugeSet(arrow=art_array(ARROW_ART), flame=art_array(FLAME_ART))


def _texel(canvas, left, top, scale, x, y, color):
    canvas.rect(left + x * scale, top + y * scale, scale, scale, color)


def flame_rows():
    """Rangées du sprite de la flamme qui portent un texel du masque (ni fond ni gris), de bas en haut."""
    return [row for row in range(13, -1, -1) if any(char in "royw" for char in FLAME_ART[row])]


def draw_gauges(canvas, left, top, scale, arrow=0.0, flame=0.0, arrow_dy=0, bg_dy=1):
    """Flèche et flamme du four dessinées comme le client : le sprite est à y = 34 + ``arrow_dy`` et la forme vide
    baké dans le fond (gris 139) ``bg_dy`` rangées plus bas (1 : mesuré sur les captures réelles de 1.20.6, 10.72 ;
    0 : même place), puis le sprite opaque par-dessus : la flèche sur ses ``n`` premières colonnes de masque (plus la
    colonne de pointe qui les précède), la flamme sur ses rangées du bas. ``arrow`` et ``flame`` : fractions de 0 à 1
    des colonnes et des rangées du masque."""
    for row, text in enumerate(ARROW_ART):
        for column, char in enumerate(text):
            if char == "w":
                _texel(canvas, left, top, scale, 79 + column, 34 + arrow_dy + bg_dy + row, PALETTE["s"])
    for row, text in enumerate(FLAME_BG):
        for column, char in enumerate(text):
            if char == "s":
                _texel(canvas, left, top, scale, FLAME_ORIGIN[0] + column, FLAME_ORIGIN[1] + row, PALETTE["s"])
    full_columns = round(arrow * ARROW_COLUMNS)
    if full_columns:
        for row, text in enumerate(ARROW_ART):
            for column in range(full_columns + 1):  # la colonne 0 du sprite n'a aucun texel du masque
                _texel(canvas, left, top, scale, 79 + column, 34 + arrow_dy + row, PALETTE[text[column]])
    rows = flame_rows()
    lit = round(flame * len(rows))
    if lit:
        first = rows[lit - 1]  # rangée du sprite la plus haute dessinée
        for row in range(first, 14):
            for column, char in enumerate(FLAME_ART[row]):
                _texel(canvas, left, top, scale, FLAME_ORIGIN[0] + column, FLAME_ORIGIN[1] + row, PALETTE[char])
