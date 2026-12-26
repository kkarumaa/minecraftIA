"""Trames fictives du backend d'observation par écran (lot 0, section 7 de docs/observation-ecran.md).

Tout est produit par du code, de façon déterministe : police fictive (motifs 5x7 tirés d'une graine par
caractère), thème fictif, icônes fictives dérivées de l'identifiant. Aucun actif Minecraft, aucun fichier
binaire, bibliothèque standard seulement. Les formats de lignes F3 ci-dessous sont FICTIFS : ils ne
documentent pas ceux du jeu (à qualifier).
"""

import hashlib
import random
from dataclasses import dataclass, field, replace

from minecraftia.screen_contracts import CapturedFrame, CursorState, Rect, WindowIdentity

GLYPH_W, GLYPH_H, ADVANCE = 5, 7, 6
ALPHABET = ("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 .,:;/()-+_@#xX"
            "|[]=<>")  # tout ce que les fixtures dessinent
TEXT = (235, 235, 235)
SHADOW = (56, 56, 56)
BACKGROUND = (34, 46, 40)
PANEL = (198, 198, 198)
SLOT_DARK, SLOT_LIGHT, SLOT_FILL = (55, 55, 55), (255, 255, 255), (139, 139, 139)


def _build_font():
    glyphs = {}
    for char in ALPHABET:
        if char == " ":
            glyphs[char] = (0,) * (GLYPH_W * GLYPH_H)
            continue
        seed = 0
        while True:
            rng = random.Random(f"fictive-font:{ord(char)}:{seed}")
            pattern = tuple(1 if rng.random() < 0.5 else 0 for _ in range(GLYPH_W * GLYPH_H))
            if all(sum(a != b for a, b in zip(pattern, other, strict=True)) >= 8 for other in glyphs.values()) \
                    and 10 <= sum(pattern) <= 25:
                glyphs[char] = pattern
                break
            seed += 1
    return glyphs


FONT = _build_font()  # chaque paire de glyphes diffère d'au moins 8 pixels sur 35


def _runs(pattern):
    """Segments horizontaux allumés d'un glyphe : (rangée, colonne de départ, longueur). Même dessin que pixel par
    pixel, en un rectangle par segment (les fixtures dessinent des centaines de milliers de glyphes)."""
    runs = []
    for row in range(GLYPH_H):
        column = 0
        while column < GLYPH_W:
            if pattern[row * GLYPH_W + column]:
                start = column
                while column < GLYPH_W and pattern[row * GLYPH_W + column]:
                    column += 1
                runs.append((row, start, column - start))
            else:
                column += 1
    return tuple(runs)


FONT_RUNS = {char: _runs(pattern) for char, pattern in FONT.items()}


class Canvas:
    def __init__(self, width, height, color=BACKGROUND):
        self.width, self.height = width, height
        self.pixels = bytearray(bytes(color) * (width * height))

    def rect(self, x, y, w, h, color):
        x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, self.width), min(y + h, self.height)
        if x1 > x0:
            row = bytes(color) * (x1 - x0)
            for yy in range(y0, y1):
                start = (yy * self.width + x0) * 3
                self.pixels[start:start + len(row)] = row

    def glyph(self, x, y, char, scale, color):
        for row, column, length in FONT_RUNS[char]:
            self.rect(x + column * scale, y + row * scale, length * scale, scale, color)

    def text(self, x, y, text, scale, color=TEXT, shadow=True):
        for position, char in enumerate(text):
            if shadow:
                self.glyph(x + position * ADVANCE * scale + scale, y + scale, char, scale, SHADOW)
            self.glyph(x + position * ADVANCE * scale, y, char, scale, color)

    def freeze(self):
        return FakeFrame(self.width, self.height, bytes(self.pixels))


@dataclass(frozen=True)
class FakeFrame:
    """Satisfait ``FrameLike`` sans dépendre de ``runtime/``."""

    width: int
    height: int
    rgb: bytes


def text_width(text, scale):
    return (len(text) * ADVANCE - 1) * scale


# ---------------------------------------------------------------------------------------------------
# F3 fictif
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class F3Spec:
    position: tuple = (12.345, 64.0, -7.25)
    block: tuple | None = None  # None : plancher de la position ; sinon valeur forcée (incohérence)
    yaw: float = 180.0
    pitch: float = 12.5
    facing: str | None = None  # None : déduit du lacet ; sinon valeur forcée (incohérence)
    dimension: str = "minecraft:overworld"
    target: tuple | None = (12, 65, -10)  # dans la portée et sur le rayon du regard par défaut
    target_type: str | None = "minecraft:chest"
    layout: str = "a"  # "a" ou "b" : deux dispositions de lignes fictives (profils par version)
    omit: tuple = ()  # clés de lignes absentes (reduced_debug_info)
    closed: bool = False  # aucune surcouche F3
    cover: tuple = ()  # clés de lignes recouvertes par un rectangle d'une autre fenêtre
    alter: str | None = None  # clé d'une ligne dont un glyphe est altéré (ambigu)
    version: str = "FictiveCraft 0.0 (fictive/none)"
    target_props: tuple = ()  # lignes de propriétés du bloc visé, sous son identifiant (ex. "facing: east")


def facing_for(yaw):
    yaw = (yaw + 180) % 360 - 180
    for limit, name in ((-135, "north"), (-45, "east"), (45, "south"), (135, "west")):
        if yaw < limit:
            return name
    return "north"


def f3_lines(spec):
    """Lignes (clé, texte) du F3 fictif selon la disposition."""
    x, y, z = spec.position
    block = spec.block or tuple(int(v // 1) for v in spec.position)
    facing = spec.facing or facing_for(spec.yaw)
    lines = {
        "version": spec.version,
        "xyz": f"XYZ: {x:.3f} / {y:.5f} / {z:.3f}",
        "block": f"Block: {block[0]} {block[1]} {block[2]}",
        "facing": f"Facing: {facing} ({spec.yaw:.1f} / {spec.pitch:.1f})",
        "dimension": f"Dimension: {spec.dimension}",
    }
    if spec.target is not None:
        lines["target"] = f"Targeted Block: {spec.target[0]}, {spec.target[1]}, {spec.target[2]}"
        lines["target_type"] = spec.target_type or "minecraft:air"
    order = {"a": ("version", "xyz", "block", "facing", "dimension", "target", "target_type"),
             "b": ("version", "dimension", "facing", "xyz", "block", "target", "target_type")}[spec.layout]
    rows = [(key, lines[key]) for key in order if key in lines and key not in spec.omit]
    if spec.target is not None and "target_type" not in spec.omit:
        rows += [(f"target_prop_{index}", text) for index, text in enumerate(spec.target_props)]
    return rows


@dataclass(frozen=True)
class Fixture:
    """Trame fictive et sa vérité terrain, pour comparer ce que les lecteurs doivent produire."""

    name: str
    frame: FakeFrame
    scale: int
    truth: dict = field(default_factory=dict)
    rects: dict = field(default_factory=dict)  # nom -> Rect (lignes, cases…)


def gui_scale(width, height, maximum=0):
    scale = 1
    while width // (scale + 1) >= 320 and height // (scale + 1) >= 240 and (maximum == 0 or scale < maximum):
        scale += 1
    return scale


def f3_frame(width=1280, height=720, scale=None, spec=None, name="f3", shadow=True, translucent=False):
    """``shadow=False`` : texte sans ombre ; ``translucent`` : fond assombri par transparence (50 %)."""
    spec = spec or F3Spec()
    scale = scale or gui_scale(width, height)
    canvas = Canvas(width, height)
    rects, truth = {}, {"spec": spec, "scale": scale}
    if not spec.closed:
        y = 2 * scale
        for key, text in f3_lines(spec):
            if translucent:
                _dim(canvas, scale, y - scale, text_width(text, scale) + 2 * scale, (GLYPH_H + 2) * scale)
            else:
                canvas.rect(scale, y - scale, text_width(text, scale) + 2 * scale, (GLYPH_H + 2) * scale, (20, 20, 20))
            canvas.text(2 * scale, y, text, scale, shadow=shadow)
            rects[key] = Rect(2 * scale, y, text_width(text, scale) + scale, GLYPH_H * scale + scale)
            truth[key] = text
            y += (GLYPH_H + 2) * scale
        if spec.alter in rects:
            rect = rects[spec.alter]  # inverse les 12 premiers pixels du premier glyphe de la ligne
            for index in range(12):
                gx, gy = rect.x + (index % GLYPH_W) * scale, rect.y + (index // GLYPH_W) * scale
                for dy in range(scale):
                    for dx in range(scale):
                        offset = ((gy + dy) * width + gx + dx) * 3
                        canvas.pixels[offset:offset + 3] = bytes(255 - v for v in canvas.pixels[offset:offset + 3])
        for key in spec.cover:
            if key in rects:
                rect = rects[key]
                canvas.rect(rect.x + 4 * scale, rect.y - scale, rect.width // 2, rect.height + 2 * scale, (90, 20, 120))
    return Fixture(name, canvas.freeze(), scale, truth, rects)


def f3_variants(width=1280, height=720):
    """Les cas de F3 de la section 7, par nom."""
    base = F3Spec()
    return {
        "f3_nominal_s2": f3_frame(1280, 720, 2, base, "f3_nominal_s2"),
        "f3_nominal_s3_1080p": f3_frame(1920, 1080, 3, base, "f3_nominal_s3_1080p"),
        "f3_nominal_s1_small": f3_frame(854, 480, 1, base, "f3_nominal_s1_small"),
        "f3_negative_sign": f3_frame(width, height, None,
                                     replace(base, position=(-12.5, 64.0, -7.25), target=(-13, 65, -10)),
                                     "f3_negative_sign"),
        "f3_ambiguous_glyph": f3_frame(width, height, None, replace(base, alter="xyz"), "f3_ambiguous_glyph"),
        "f3_reduced_debug": f3_frame(width, height, None, replace(base, omit=("xyz", "block", "target", "target_type")),
                                     "f3_reduced_debug"),
        "f3_closed": f3_frame(width, height, None, replace(base, closed=True), "f3_closed"),
        "f3_partially_covered": f3_frame(width, height, None, replace(base, cover=("xyz",)), "f3_partially_covered"),
        "f3_block_mismatch": f3_frame(width, height, None, replace(base, block=(99, 64, -8)), "f3_block_mismatch"),
        "f3_facing_mismatch": f3_frame(width, height, None, replace(base, facing="north", yaw=0.0),
                                       "f3_facing_mismatch"),
        "f3_target_out_of_range": f3_frame(width, height, None, replace(base, target=(12, 58, -40)),
                                           "f3_target_out_of_range"),
        "f3_layout_b": f3_frame(width, height, None, replace(base, layout="b"), "f3_layout_b"),
    }


# ---------------------------------------------------------------------------------------------------
# Coffre fictif
# ---------------------------------------------------------------------------------------------------

def icon_color(item):
    digest = hashlib.sha256(item.encode()).digest()
    return tuple(60 + digest[i] % 160 for i in range(3)), tuple(60 + digest[3 + i] % 160 for i in range(3))


def draw_slot(canvas, x, y, scale):
    size = 18 * scale
    canvas.rect(x, y, size, size, SLOT_FILL)
    canvas.rect(x, y, size, scale, SLOT_DARK)
    canvas.rect(x, y, scale, size, SLOT_DARK)
    canvas.rect(x + scale, y + size - scale, size - scale, scale, SLOT_LIGHT)
    canvas.rect(x + size - scale, y + scale, scale, size - scale, SLOT_LIGHT)


def draw_stack(canvas, x, y, scale, item, count):
    """Icône fictive 16x16 (deux couleurs dérivées de l'identifiant) et quantité en bas à droite."""
    main, edge = icon_color(item)
    canvas.rect(x + scale, y + scale, 16 * scale, 16 * scale, main)
    canvas.rect(x + scale, y + scale, 16 * scale, 3 * scale, edge)
    if count > 1:
        label = str(count)
        canvas.text(x + 17 * scale - text_width(label, scale), y + 17 * scale - GLYPH_H * scale, label, scale)


def draw_carried(canvas, x, y, scale, item, count):
    """Pile **portée** fictive, comme le client la dessine au pointeur : vignette de 16 x 16 px GUI dont les coins sont
    transparents (losange opaque, comme une icône qui ne remplit pas sa case), puis la quantité en bas à droite.
    ``(x, y)`` : coin haut-gauche de la vignette (``(curseur // échelle - 8) * échelle``)."""
    main, edge = icon_color(item)
    for row in range(16):
        for column in range(16):
            if abs(column - 7.5) + abs(row - 7.5) <= 9:
                canvas.rect(x + column * scale, y + row * scale, scale, scale, edge if row < 4 else main)
    if count > 1:
        label = str(count)
        canvas.text(x + 16 * scale - text_width(label, scale), y + 16 * scale - GLYPH_H * scale, label, scale)


def chest_frame(rows=3, scale=2, width=1280, height=720, slots=None, title="Chest", cover_slot=None,
                cursor_item=None, name=None):
    """Interface de coffre fictive. ``slots`` : liste de (item, count) ou None (vide) de longueur
    rows*9 + 36 ; par défaut quelques piles. ``cover_slot`` : indice recouvert par une infobulle."""
    total = rows * 9 + 36
    if slots is None:
        slots = [None] * total
        slots[0], slots[1], slots[rows * 9] = ("minecraft:cobblestone", 64), ("minecraft:iron_ingot", 12), \
            ("minecraft:torch", 1)
    if len(slots) != total:
        raise ValueError("nombre de cases incorrect")
    canvas = Canvas(width, height)
    gui_w, gui_h = 176 * scale, (114 + rows * 18) * scale
    left, top = (width - gui_w) // 2, (height - gui_h) // 2
    canvas.rect(left, top, gui_w, gui_h, PANEL)
    canvas.text(left + 8 * scale, top + 6 * scale, title, scale, (64, 64, 64), shadow=False)
    origins = [(left + (7 + 18 * (i % 9)) * scale, top + (17 + 18 * (i // 9)) * scale) for i in range(rows * 9)]
    inv_top = 17 + rows * 18 + 13
    origins += [(left + (7 + 18 * (i % 9)) * scale, top + (inv_top + 18 * (i // 9)) * scale) for i in range(27)]
    origins += [(left + (7 + 18 * i) * scale, top + (inv_top + 58) * scale) for i in range(9)]
    centers = []
    for (x, y), stack in zip(origins, slots, strict=True):
        draw_slot(canvas, x, y, scale)
        if stack is not None:
            draw_stack(canvas, x, y, scale, *stack)
        centers.append((x + 9 * scale, y + 9 * scale))
    if cover_slot is not None:
        x, y = origins[cover_slot]
        canvas.rect(x - 2 * scale, y - 2 * scale, 90 * scale, 24 * scale, (16, 0, 16))
    if cursor_item is not None:
        draw_stack(canvas, width // 2 + 40 * scale, top + gui_h + 4 * scale, scale, *cursor_item)
    rects = {"container": Rect(left, top, gui_w, gui_h), "title": Rect(left + 8 * scale, top + 6 * scale,
                                                                       text_width(title, scale), GLYPH_H * scale)}
    rects.update({f"slot_{i}": Rect(x, y, 18 * scale, 18 * scale) for i, (x, y) in enumerate(origins)})
    truth = {"rows": rows, "title": title, "slots": tuple(slots), "centers": tuple(centers), "scale": scale,
             "cursor_item": cursor_item, "cover_slot": cover_slot}
    return Fixture(name or f"chest_{rows * 9}_s{scale}", canvas.freeze(), scale, truth, rects)


def chest_variants():
    return {
        "chest_27_s2": chest_frame(3, 2),
        "chest_54_s3": chest_frame(6, 3, 1920, 1080),
        "chest_slot_unreadable": chest_frame(3, 2, cover_slot=1, name="chest_slot_unreadable"),
        "chest_title_unknown": chest_frame(3, 2, title="Shop", name="chest_title_unknown"),
        "chest_cursor_holding": chest_frame(3, 2, cursor_item=("minecraft:iron_ingot", 5),
                                            name="chest_cursor_holding"),
    }


# ---------------------------------------------------------------------------------------------------
# Barre rapide, menu de pause, trames dégradées
# ---------------------------------------------------------------------------------------------------

def hud_frame(scale=2, width=1280, height=720, hotbar=None, selected=0, offhand=None, name="hud"):
    """Barre rapide fictive de 9 cases au bas de l'écran ; ``hotbar`` : 9 entrées (item, count) ou None."""
    hotbar = hotbar or [None] * 9
    canvas = Canvas(width, height)
    left, top = (width - 182 * scale) // 2, height - 23 * scale
    rects = {}
    for i in range(9):
        x, y = left + (1 + 20 * i) * scale, top + scale
        draw_slot(canvas, x, y, scale)
        if hotbar[i] is not None:
            draw_stack(canvas, x, y, scale, *hotbar[i])
        rects[f"hotbar_{i}"] = Rect(x, y, 18 * scale, 18 * scale)
    sx = left + (20 * selected) * scale
    canvas.rect(sx, top - scale, 22 * scale, scale, (255, 255, 255))
    canvas.rect(sx, top + 21 * scale, 22 * scale, scale, (255, 255, 255))
    ox = left - 29 * scale
    draw_slot(canvas, ox, top + scale, scale)
    if offhand is not None:
        draw_stack(canvas, ox, top + scale, scale, *offhand)
    rects["offhand"] = Rect(ox, top + scale, 18 * scale, 18 * scale)
    truth = {"hotbar": tuple(hotbar), "selected": selected, "offhand": offhand,
             "empty_hands": hotbar[selected] is None and offhand is None}
    return Fixture(name, canvas.freeze(), scale, truth, rects)


# Rendu de la barre d'objets de 1.20.6 vanilla MESURÉ le 2026-12-12 (captures réelles, échelle 4, 1888 x 1104 ;
# sprites ``hotbar``, ``hotbar_selection`` et ``hotbar_offhand_left`` du client). Les nombres sont écrits ici
# indépendamment de ceux de ``HudStyle`` : un test compare les deux. Dessin simplifié mais fidèle sur ce que la
# lecture exploite : barre de 182 x 22 px à ``largeur_interface // 2 - 91`` et ``hauteur_interface - 22``, fond d'une
# case = noir teinté d'olive (39, 37, 5) à l'opacité 186/255 posé sur le monde, repère de sélection de 24 x 23 px à
# (-1, -1) (rangée 0 noire, rangées claires), cadre de la main secondaire (29 x 24 px, à -29) dessiné seulement si elle
# porte un objet.
HOTBAR_ALPHA = 186
HOTBAR_TINT = (39, 37, 5)
HOTBAR_FRAME = (110, 110, 110)
SELECTION_LIGHT = (213, 232, 208)


_BLEND_TABLES = tuple(bytes((tint * HOTBAR_ALPHA + v * (255 - HOTBAR_ALPHA)) // 255 for v in range(256))
                      for tint in HOTBAR_TINT)  # une table par canal : valeur sous-jacente -> valeur mélangée


def _blend_interior(canvas, x, y, scale):
    """Fond d'une case : 16 x 16 px d'interface de ``HOTBAR_TINT`` à l'opacité 186/255 sur ce que la trame montre."""
    for yy in range(y, y + 16 * scale):
        start, end = (yy * canvas.width + x) * 3, (yy * canvas.width + x + 16 * scale) * 3
        row = canvas.pixels[start:end]
        for channel, table in enumerate(_BLEND_TABLES):
            row[channel::3] = row[channel::3].translate(table)
        canvas.pixels[start:end] = row


def measured_hud_frame(scale=2, width=1280, height=720, hotbar=None, selected=0, offhand=None, name="hud",
                       world=BACKGROUND):
    """Barre d'objets au rendu mesuré de 1.20.6 vanilla ; ``hotbar`` : 9 entrées (item, quantité) ou None ;
    ``offhand`` : (item, quantité) ou None (alors aucun cadre de main secondaire)."""
    hotbar = hotbar or [None] * 9
    canvas = Canvas(width, height, world)
    gui_w, gui_h = -(-width // scale), -(-height // scale)
    left, top = (gui_w // 2 - 91) * scale, (gui_h - 22) * scale
    canvas.rect(left, top, 182 * scale, 22 * scale, HOTBAR_FRAME)
    canvas.rect(left, top, 182 * scale, scale, (0, 0, 0))
    canvas.rect(left, top + 21 * scale, 182 * scale, scale, (0, 0, 0))
    canvas.rect(left, top, scale, 22 * scale, (0, 0, 0))
    canvas.rect(left + 181 * scale, top, scale, 22 * scale, (0, 0, 0))
    rects = {}
    for i in range(9):
        x, y = left + (20 * i + 3) * scale, top + 3 * scale
        _blend_interior(canvas, x, y, scale)
        if hotbar[i] is not None:
            draw_stack(canvas, x - scale, y - scale, scale, *hotbar[i])
        rects[f"hotbar_{i}"] = Rect(x, y, 16 * scale, 16 * scale)
    sx, sy = left + (20 * selected - 1) * scale, top - scale
    for dx, dy, w, h in ((1, 1, 22, 3), (1, 20, 22, 3), (1, 1, 3, 22), (20, 1, 3, 22)):
        canvas.rect(sx + dx * scale, sy + dy * scale, w * scale, h * scale, SELECTION_LIGHT)
    canvas.rect(sx, sy, 24 * scale, scale, (0, 0, 0))
    ox = left - 29 * scale
    if offhand is not None:
        canvas.rect(ox, top, 22 * scale, 22 * scale, HOTBAR_FRAME)
        canvas.rect(ox, top, 22 * scale, scale, (0, 0, 0))
        canvas.rect(ox, top + 21 * scale, 22 * scale, scale, (0, 0, 0))
        canvas.rect(ox, top, scale, 22 * scale, (0, 0, 0))
        canvas.rect(ox + 21 * scale, top, scale, 22 * scale, (0, 0, 0))
        canvas.rect(ox + scale, top + scale, scale, 20 * scale, (147, 147, 147))
        canvas.rect(ox + 20 * scale, top + scale, scale, 20 * scale, (92, 92, 92))
        _blend_interior(canvas, ox + 3 * scale, top + 3 * scale, scale)
        draw_stack(canvas, ox + 2 * scale, top + 2 * scale, scale, *offhand)
    rects["offhand"] = Rect(ox + 3 * scale, top + 3 * scale, 16 * scale, 16 * scale)
    truth = {"hotbar": tuple(hotbar), "selected": selected, "offhand": offhand,
             "empty_hands": hotbar[selected] is None and offhand is None}
    return Fixture(name, canvas.freeze(), scale, truth, rects)


def measured_toast(fixture, slot=0, *, visible=160):
    """Copie de ``fixture`` avec une bulle (toast) au rendu mesuré : 160 x 32 px d'interface collée au bord droit, la
    ``slot``-ième sous le haut ; pourtour de noir pur d'un pixel, bande de (170, 170, 170), intérieur (222, 222, 222).
    ``visible`` : largeur visible en px d'interface (une bulle qui glisse encore hors de l'écran)."""
    scale = fixture.scale
    canvas = Canvas(fixture.frame.width, fixture.frame.height)
    canvas.pixels = bytearray(fixture.frame.rgb)
    x, y = fixture.frame.width - visible * scale, slot * 32 * scale
    canvas.rect(x, y, visible * scale, 32 * scale, (0, 0, 0))
    canvas.rect(x + scale, y + scale, (visible - 2) * scale, 30 * scale, (170, 170, 170))
    canvas.rect(x + 3 * scale, y + 3 * scale, (visible - 6) * scale, 26 * scale, (222, 222, 222))
    return replace(fixture, frame=canvas.freeze())


def pause_frame(scale=2, width=1280, height=720):
    """Écran avec curseur et boutons dangereux : ne doit jamais être pris pour un inventaire."""
    canvas = Canvas(width, height, (20, 26, 22))
    rects = {}
    for i, label in enumerate(("Back", "Options", "Quit")):
        rect = Rect((width - 200 * scale) // 2, (height // 2) + (i * 24 - 30) * scale, 200 * scale, 20 * scale)
        canvas.rect(rect.x, rect.y, rect.width, rect.height, (110, 110, 110))
        canvas.text(rect.x + 8 * scale, rect.y + 6 * scale, label, scale)
        rects[f"button_{label.lower()}"] = rect
    return Fixture("pause_menu", canvas.freeze(), scale, {}, rects)


def black_frame(width=1280, height=720):
    return Fixture("window_black", Canvas(width, height, (0, 0, 0)).freeze(), gui_scale(width, height))


def uniform_frame(color=(96, 96, 96), width=1280, height=720):
    """Trame uniforme (fondu, chargement, fenêtre non rendue) d'une couleur donnée."""
    return Fixture("window_uniform", Canvas(width, height, color).freeze(), gui_scale(width, height))


def no_hud_frame(width=1280, height=720):
    """Vue de monde non uniforme sans barre d'objets ni F3 (HUD masqué par F1, ou barre recouverte)."""
    canvas = _world_canvas(width, height)
    return Fixture("world_no_hud", canvas.freeze(), gui_scale(width, height))


# ---------------------------------------------------------------------------------------------------
# Trames capturées (fenêtre, curseur, horloge simulée)
# ---------------------------------------------------------------------------------------------------

def window(width=1280, height=720, *, hwnd=1001, pid=4242, title="Fictive client", foreground=True,
           minimized=False, origin=(100, 80), dpi=96):
    return WindowIdentity(hwnd, pid, title, (origin[0], origin[1], origin[0] + width, origin[1] + height),
                          dpi, foreground, minimized)


def captured(fixture, seq=1, at=100.0, *, win=None, cursor=None):
    """Enveloppe une trame fictive en ``CapturedFrame`` à l'instant simulé ``at`` (monotonic fictif)."""
    frame = fixture.frame if isinstance(fixture, Fixture) else fixture
    return CapturedFrame(seq=seq, frame=frame, window=win or window(frame.width, frame.height),
                         cursor=cursor or CursorState(False, None), captured_at=at, captured_wall=1_800_000_000.0 + at)


def frozen_pair(fixture, first=100.0, second=100.2):
    """Deux captures de la même image à des instants distincts (fenêtre figée)."""
    return captured(fixture, 1, first), captured(fixture, 2, second)


def moved_window_pair(fixture):
    """Même image, rectangle client déplacé entre les deux captures."""
    first = captured(fixture, 1, 100.0)
    second = captured(fixture, 2, 100.2, win=window(fixture.frame.width, fixture.frame.height, origin=(300, 200)))
    return first, second


class FakeClock:
    """Horloge monotone simulée : aucun appel au temps réel."""

    def __init__(self, start=100.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds
        return self.now


class RealClock:
    """Horloge réelle au contrat de ``FakeClock`` (``advance`` attend réellement) : pour les essais de bout en bout avec
    ``Engine``, qui compare l'âge des trames à ``time.monotonic``."""

    def __call__(self):
        import time
        return time.monotonic()

    def advance(self, seconds):
        import time
        time.sleep(seconds)
        return self()


class ScriptedFrameSource:
    """``FrameSource`` scriptée pour les tests : rejoue des ``CapturedFrame`` et applique la barrière."""

    def __init__(self, frames):
        self.frames, self.guards = list(frames), 0

    def grab(self, *, not_before=0.0):
        from minecraftia.state import Uncertain
        while self.frames:
            frame = self.frames.pop(0)
            if frame.captured_at >= not_before:
                return frame
        raise Uncertain("Aucune trame postérieure à la barrière.")

    def guard(self):
        self.guards += 1


# ---------------------------------------------------------------------------------------------------
# Gabarits de la police fictive (lot L3)
# ---------------------------------------------------------------------------------------------------

def fictive_font():
    """``GlyphFont`` des gabarits de la police fictive 5x7 (avance 6), pour les lecteurs de texte."""
    from minecraftia.screen_text import Glyph, GlyphFont

    glyphs = {}
    for char, pattern in FONT.items():
        rows = [pattern[row * GLYPH_W:(row + 1) * GLYPH_W] for row in range(GLYPH_H)]
        glyphs[char] = Glyph.from_rows(rows, ADVANCE)
    return GlyphFont(glyphs, GLYPH_H)


# ---------------------------------------------------------------------------------------------------
# Autres interfaces à cases, écrans de mort, de chat et du lit (lot L4)
#
# Dispositions FICTIVES (pas de fichier du jeu) inspirées de la structure d'un client vanilla, en pixels
# d'interface (« px GUI ») depuis le coin haut-gauche du fond. Les nombres sont écrits ici indépendamment de
# ceux de ``screen_layout`` : un test compare les deux, pour qu'une erreur de transcription se voie.
# ---------------------------------------------------------------------------------------------------

BUTTON = (110, 110, 110)
TITLE_COLOR = (64, 64, 64)
HOVER_FILL = (197, 197, 197)  # remplissage d'une case survolée : (139 + 255) // 2
ARROW_EMPTY, ARROW_FULL = (120, 120, 120), (240, 240, 240)
DEATH_TINT = (96, 18, 20)
TOOLTIP = (16, 0, 16)


def _grid(x, y, columns, rows):
    return [(x + 18 * c, y + 18 * r) for r in range(rows) for c in range(columns)]


def _menu_layout(kind):
    """``dict`` : container (cadres), player (36 cadres), size, title (texte, x ou None si centré), output, arrow."""
    if kind in ("chest27", "chest54"):
        rows = 3 if kind == "chest27" else 6
        return {"container": _grid(7, 17, 9, rows),
                "player": _grid(7, 30 + 18 * rows, 9, 3) + _grid(7, 88 + 18 * rows, 9, 1),
                "size": (176, 114 + 18 * rows), "title": ("Chest" if rows == 3 else "Large Chest", 8),
                "output": None, "arrow": None}
    player = _grid(7, 83, 9, 3) + _grid(7, 141, 9, 1)
    if kind == "inventory":
        container = [(153, 27), *_grid(97, 17, 2, 2), *[(7, 7 + 18 * i) for i in range(4)], (76, 61)]
        return {"container": container, "player": player, "size": (176, 166), "title": ("Crafting", 97),
                "output": 0, "arrow": None}
    if kind == "crafting":
        return {"container": [(123, 34), *_grid(29, 16, 3, 3)], "player": player, "size": (176, 166),
                "title": ("Crafting", 28), "output": 0, "arrow": None}
    if kind == "furnace":
        return {"container": [(55, 16), (55, 52), (115, 34)], "player": player, "size": (176, 166),
                "title": ("Furnace", None), "output": 2, "arrow": (79, 34, 24, 17)}
    raise ValueError(kind)


def _tint(canvas, x, y, w, h):
    """Surbrillance d'une case survolée : voile blanc d'opacité 128/255, formule mesurée sur 1.20.6 vanilla
    (``(c x 127 + 255 x 128 + 127) // 255``, écart nul sur une case occupée ; voir ``veil_pixels``)."""
    for yy in range(max(y, 0), min(y + h, canvas.height)):
        start = (yy * canvas.width + max(x, 0)) * 3
        end = (yy * canvas.width + min(x + w, canvas.width)) * 3
        canvas.pixels[start:end] = bytes((v * 127 + 255 * 128 + 127) // 255 for v in canvas.pixels[start:end])


SILHOUETTE_GRAY = (85, 85, 85)  # couleur des silhouettes des cases vides d'armure du client (1.20.6)


def fictive_silhouettes():
    """Silhouettes FICTIVES (16 x 16 RVBA, alpha 0 ou 255) des cases d'armure et de seconde main d'un client, une
    forme distincte par case : ``{(rôle, rang): texels}``. Les formes ne copient pas les textures du jeu."""
    import numpy as np

    shapes = {("armor", 0): (3, 3, 13, 9), ("armor", 1): (3, 3, 13, 14), ("armor", 2): (5, 2, 11, 14),
              ("armor", 3): (2, 8, 14, 13), ("offhand", 0): (4, 2, 12, 14)}
    found = {}
    for key, (x0, y0, x1, y1) in shapes.items():
        texels = np.zeros((16, 16, 4), dtype=np.uint8)
        texels[y0:y1, x0:x1] = (*SILHOUETTE_GRAY, 255)
        texels[y0 + 1:y1 - 1, x0 + 1:x1 - 1:2] = (0, 0, 0, 0)  # un motif intérieur : pas un aplat
        found[key] = texels
    return found


def silhouette_slots(kind="inventory"):
    """Cases de ``kind`` qui portent une silhouette quand elles sont vides, avec leur clé ``(rôle, rang)``."""
    if kind != "inventory":
        return {}
    return {5: ("armor", 0), 6: ("armor", 1), 7: ("armor", 2), 8: ("armor", 3), 9: ("offhand", 0)}


# Décor que le client vanilla 1.20.6 dessine sur le fond (coordonnées du fond, px GUI ; mesuré sur les textures du
# jar et les sprites du livre de recettes) : silhouette noire du joueur et bouton vert du livre de recettes.
PANEL_DECOR = {"inventory": (((26, 8, 49, 70), (0, 0, 0)), ((104, 61, 20, 18), (86, 173, 86)),
                             ((105, 62, 18, 2), (42, 89, 42))),
               "crafting": (((5, 35, 20, 18), (86, 173, 86)),),
               "furnace": (((20, 49, 20, 18), (86, 173, 86)), ((56, 36, 14, 14), (255, 140, 0)))}


def draw_panel_decor(canvas, kind, left, top, gui_w, gui_h, scale):
    """Décor du jeu et liseré du fond (noir, puis gris 85 en bas et à droite) comme le client vanilla 1.20.6 les
    dessine : aucune de ces couleurs n'est dans la palette de lecture du fond."""
    for (x, y, w, h), color in PANEL_DECOR.get(kind, ()):
        canvas.rect(left + x * scale, top + y * scale, w * scale, h * scale, color)
    right, bottom = left + gui_w * scale, top + gui_h * scale
    for x, y, w, h, color in ((left, top, gui_w * scale, scale, (0, 0, 0)),
                              (left, top, scale, gui_h * scale, (0, 0, 0)),
                              (left, bottom - 3 * scale, gui_w * scale, 2 * scale, (85, 85, 85)),
                              (right - 3 * scale, top, 2 * scale, gui_h * scale, (85, 85, 85)),
                              (left, bottom - scale, gui_w * scale, scale, (0, 0, 0)),
                              (right - scale, top, scale, gui_h * scale, (0, 0, 0))):
        canvas.rect(x, y, w, h, color)


def menu_frame(kind, scale=2, width=1280, height=720, slots=None, title=None, cover_slot=None, cursor=None,
               held=None, hover_slot=None, progress=None, plain_output=False, name=None, tooltip=None, carried=None,
               matching_stack_sprites=False, silhouettes=None, decor=False, gauges=None):
    """Interface fictive à cases : ``kind`` ∈ chest27, chest54, inventory, crafting, furnace.

    ``slots`` : (item, count) ou None par indice (conteneur d'abord, puis 36 cases du joueur ; inventaire :
    résultat, grille 2x2, armure, main secondaire ; four : entrée, combustible, résultat). ``cursor`` : point
    client du curseur ; ``held`` : pile portée, dessinée à l'emplacement du curseur (en dernier). ``hover_slot`` :
    case survolée (surbrillance). ``cover_slot`` : indice recouvert par une infobulle. ``progress`` : flèche du
    four (0..1). ``plain_output`` : case de résultat sans biseau (cadre non standard). ``tooltip`` : info-bulle
    de la case survolée ; ``True`` la pose comme le client (bord gauche contre le bord droit de l'intérieur de la
    case, au-dessus du curseur, donc sur le biseau droit seulement) ; ``(dx, dy)`` en px GUI décale cette position.
    ``carried`` : pile portée au curseur (``draw_carried``, coins transparents, dessinée au-dessus du voile).
    ``silhouettes`` : ``{(rôle, rang): texels}`` (``fictive_silhouettes``) dessinées dans les cases d'armure et de
    seconde main **vides** de l'inventaire du joueur, comme le client. ``decor`` : dessine le décor et le liseré du
    fond du client vanilla (``draw_panel_decor``), absents des fixtures d'origine. ``gauges`` : ``(flèche, flamme)``
    en fractions de 0 à 1 : dessine la flèche et la flamme du four comme le client 1.20.6 (formes sur le fond,
    ``gauge_fixtures.draw_gauges``) à la place du rectangle synthétique ; avec ``decor`` aucune flamme orange.
    """
    layout = _menu_layout(kind)
    container, player = layout["container"], layout["player"]
    total = len(container) + 36
    if slots is None:
        slots = [None] * total
        slots[1] = ("minecraft:cobblestone", 64)
        slots[len(container)] = ("minecraft:iron_ingot", 12)
        slots[len(container) + 27] = ("minecraft:torch", 1)
    if len(slots) != total:
        raise ValueError("nombre de cases incorrect")
    gui_w, gui_h = layout["size"]
    left = ((width // scale - gui_w) // 2) * scale
    top = ((height // scale - gui_h) // 2) * scale
    canvas = Canvas(width, height)
    canvas.rect(left, top, gui_w * scale, gui_h * scale, PANEL)
    if decor:
        draw_panel_decor(canvas, kind, left, top, gui_w, gui_h, scale)
    text, text_x = title or layout["title"][0], layout["title"][1]
    if text_x is None:
        text_x = (gui_w - (len(text) * ADVANCE - 1)) // 2
    canvas.text(left + text_x * scale, top + 6 * scale, text, scale, TITLE_COLOR, shadow=False)
    origins = [(left + x * scale, top + y * scale) for x, y in container + player]
    centers = []
    for index, ((x, y), stack) in enumerate(zip(origins, slots, strict=True)):
        if plain_output and index == layout["output"]:
            canvas.rect(x, y, 18 * scale, 18 * scale, SLOT_FILL)
        else:
            draw_slot(canvas, x, y, scale)
        if stack is not None:
            if matching_stack_sprites:
                draw_carried(canvas, x + scale, y + scale, scale, *stack)
            else:
                draw_stack(canvas, x, y, scale, *stack)
        if silhouettes is not None and stack is None and index in silhouette_slots(kind):
            texels = silhouettes[silhouette_slots(kind)[index]]
            for row in range(16):
                for column in range(16):
                    if texels[row, column, 3]:
                        canvas.rect(x + (1 + column) * scale, y + (1 + row) * scale, scale, scale,
                                    tuple(int(v) for v in texels[row, column, :3]))
        centers.append((x + 9 * scale, y + 9 * scale))
    rects = {"gui": Rect(left, top, gui_w * scale, gui_h * scale),
             "title": Rect(left + text_x * scale, top + 6 * scale, text_width(text, scale), GLYPH_H * scale)}
    rects.update({f"slot_{i}": Rect(x, y, 18 * scale, 18 * scale) for i, (x, y) in enumerate(origins)})
    if layout["arrow"] is not None:
        ax, ay, aw, ah = layout["arrow"]
        if gauges is not None:
            from gauge_fixtures import draw_gauges
            draw_gauges(canvas, left, top, scale, *gauges)
        else:
            full = 0 if progress is None else round(aw * progress)
            canvas.rect(left + ax * scale, top + ay * scale, aw * scale, ah * scale, ARROW_EMPTY)
            canvas.rect(left + ax * scale, top + ay * scale, full * scale, ah * scale, ARROW_FULL)
        rects["arrow"] = Rect(left + ax * scale, top + ay * scale, aw * scale, ah * scale)
    if hover_slot is not None:
        x, y = origins[hover_slot]
        _tint(canvas, x + scale, y + scale, 16 * scale, 16 * scale)
    if cover_slot is not None:
        x, y = origins[cover_slot]
        canvas.rect(x - 2 * scale, y - 2 * scale, 90 * scale, 24 * scale, TOOLTIP)
    if tooltip is not None and tooltip is not False:
        x, y = origins[hover_slot]
        dx, dy = (0, 0) if tooltip is True else tooltip
        # Mesuré (1.20.6, échelle 4) : bord gauche à 8 px GUI à droite du centre de la case, bas à 1 px au-dessus.
        canvas.rect(x + (9 + 8 + dx) * scale, y + (9 - 16 + dy) * scale - 1, 29 * scale, 16 * scale, TOOLTIP)
    if held is not None and cursor is not None:
        fx, fy = (cursor[0] // scale - 8) * scale, (cursor[1] // scale - 8) * scale
        draw_stack(canvas, fx - scale, fy - scale, scale, *held)
    if carried is not None and cursor is not None:
        draw_carried(canvas, (cursor[0] // scale - 8) * scale, (cursor[1] // scale - 8) * scale, scale, *carried)
    park = (left + 156 * scale, top + 9 * scale)  # point neutre : fond du bandeau supérieur, à droite du titre
    truth = {"kind": kind, "slots": tuple(slots), "centers": tuple(centers), "scale": scale, "title": text,
             "container": len(container), "held": held, "carried": carried, "cursor": cursor, "progress": progress,
             "output": layout["output"], "park": park}
    return Fixture(name or f"{kind}_s{scale}", canvas.freeze(), scale, truth, rects)


def inventory_frame(scale=2, **options):
    return menu_frame("inventory", scale, name=options.pop("name", "inventory_2x2"), **options)


def crafting_frame(scale=2, **options):
    return menu_frame("crafting", scale, name=options.pop("name", "crafting_3x3"), **options)


def furnace_frame(progress=0.5, scale=2, **options):
    return menu_frame("furnace", scale, progress=progress,
                      name=options.pop("name", f"furnace_progress_{round(progress * 100)}"), **options)


def _world_canvas(width, height):
    """Fond de « monde » fictif : dégradé vertical lisse (pour les écrans translucides)."""
    canvas = Canvas(width, height)
    for y in range(height):
        canvas.rect(0, y, width, 1, (24 + 60 * y // height, 60 + 80 * y // height, 50 + 40 * y // height))
    return canvas


def _dim(canvas, x, y, w, h, numerator=1, denominator=2):
    """Assombrit une zone comme un fond translucide : chaque canal est multiplié par la fraction donnée."""
    for yy in range(y, y + h):
        start, end = (yy * canvas.width + x) * 3, (yy * canvas.width + x + w) * 3
        canvas.pixels[start:end] = bytes(v * numerator // denominator for v in canvas.pixels[start:end])


def _chat_bar(canvas, scale, text="/home"):
    """Barre de saisie du chat : translucide, de 2 px GUI du bord gauche et droit, 12 px GUI de haut."""
    x, y = 2 * scale, canvas.height - 14 * scale
    w, h = canvas.width - 4 * scale, 12 * scale
    _dim(canvas, x, y, w, h)
    canvas.text(x + 2 * scale, y + 2 * scale, text, scale)
    return Rect(x, y, w, h)


def chat_frame(scale=2, width=1280, height=720, name="chat_open"):
    canvas = _world_canvas(width, height)
    bar = _chat_bar(canvas, scale)
    return Fixture(name, canvas.freeze(), scale, {}, {"bar": bar})


def bed_frame(scale=2, width=1280, height=720, name="bed_screen"):
    """Écran du lit : barre de chat et un seul bouton centré en bas (« Leave Bed »)."""
    canvas = _world_canvas(width, height)
    rect = Rect((width - 200 * scale) // 2, height - 40 * scale, 200 * scale, 20 * scale)
    canvas.rect(rect.x, rect.y, rect.width, rect.height, BUTTON)
    canvas.text(rect.x + 8 * scale, rect.y + 6 * scale, "Leave Bed", scale)
    bar = _chat_bar(canvas, scale, "")
    return Fixture(name, canvas.freeze(), scale, {}, {"button": rect, "bar": bar})


def death_frame(scale=2, width=1280, height=720, name="death_screen"):
    """Écran de mort : teinte rouge sur tout l'écran, grand titre, deux boutons centrés."""
    canvas = Canvas(width, height, DEATH_TINT)
    canvas.text((width - text_width("You Died", 2 * scale)) // 2, height // 4, "You Died", 2 * scale)
    rects = {}
    for i, label in enumerate(("Respawn", "Title Screen")):
        rect = Rect((width - 200 * scale) // 2, height // 2 + i * 24 * scale, 200 * scale, 20 * scale)
        canvas.rect(rect.x, rect.y, rect.width, rect.height, BUTTON)
        canvas.text(rect.x + 8 * scale, rect.y + 6 * scale, label, scale)
        rects[f"button_{i}"] = rect
    return Fixture(name, canvas.freeze(), scale, {}, rects)


def menu_variants():
    """Les cas de la section 7 ajoutés par L4, par nom."""
    cases = {
        "inventory_2x2": inventory_frame(),
        "crafting_3x3": crafting_frame(),
        "bed_screen": bed_frame(),
        "death_screen": death_frame(),
        "chat_open": chat_frame(),
    }
    for percent in (0, 50, 100):
        cases[f"furnace_progress_{percent}"] = furnace_frame(percent / 100)
    return cases


# ---------------------------------------------------------------------------------------------------
# Scènes composées (lot L7) : F3 par-dessus une vue de jeu avec barre rapide, ou par-dessus une interface
# ---------------------------------------------------------------------------------------------------

def overlay(base, top, boxes):
    """Copie sur ``base`` (``Fixture``) les rectangles ``boxes`` (``Rect``) de ``top`` ; retourne une ``Fixture``.

    Sert à poser les lignes de F3 (leurs rectangles élargis) sur une autre trame, sans dessiner deux fois."""
    if (base.frame.width, base.frame.height) != (top.frame.width, top.frame.height):
        raise ValueError("trames de tailles différentes")
    width = base.frame.width
    pixels = bytearray(base.frame.rgb)
    for box in boxes:
        for row in range(box.y, box.bottom):
            start, end = (row * width + box.x) * 3, (row * width + box.right) * 3
            pixels[start:end] = top.frame.rgb[start:end]
    return replace(base, frame=FakeFrame(base.frame.width, base.frame.height, bytes(pixels)))


def f3_boxes(f3):
    """Rectangles de F3 (ligne, marge et fond sombre) à copier avec ``overlay``."""
    scale = f3.scale
    return [Rect(r.x - scale, r.y - scale, r.width + 2 * scale, r.height + 2 * scale) for r in f3.rects.values()]


def world_scene(spec=None, scale=2, width=1280, height=720, hotbar=None, selected=0, offhand=None, f3=True,
                name="world_scene"):
    """Vue de jeu fictive : barre rapide au bas et F3 en haut à gauche (``spec`` : ``F3Spec``)."""
    hud = measured_hud_frame(scale, width, height, hotbar, selected, offhand, name)
    if not f3:
        return hud
    overlay_f3 = f3_frame(width, height, scale, spec or F3Spec(), name)
    scene = overlay(hud, overlay_f3, f3_boxes(overlay_f3))
    return replace(scene, truth={**hud.truth, **overlay_f3.truth}, rects={**hud.rects, **overlay_f3.rects})


def menu_scene(fixture, spec=None, name=None):
    """Interface à cases (``menu_frame``/``chest_frame``) avec F3 par-dessus, sans recouvrir le fond de l'interface."""
    overlay_f3 = f3_frame(fixture.frame.width, fixture.frame.height, fixture.scale, spec or F3Spec(),
                          name or fixture.name)
    scene = overlay(fixture, overlay_f3, f3_boxes(overlay_f3))
    return replace(scene, name=name or fixture.name, truth={**overlay_f3.truth, **fixture.truth},
                   rects={**overlay_f3.rects, **fixture.rects})


def with_sky(fixture, phase=None, *, render_id=0):
    """Ciel et variation de rendu fictifs pour les suites chronologiques de L9."""
    width, height = fixture.frame.width, fixture.frame.height
    canvas = Canvas(width, height)
    canvas.pixels = bytearray(fixture.frame.rgb)
    left, right = width * 36 // 100, width * 64 // 100
    if phase == "jour":
        for y in range(height * 6 // 100, height * 27 // 100):
            step = 60 * y // height
            canvas.rect(left, y, right - left, 1, (95 + step, 145 + step, 225))
    if phase == "nuit":
        canvas.rect(left, height * 6 // 100, right - left, height * 27 // 100 - height * 6 // 100, (8, 12, 27))
        for y in range(height * 7 // 100, height * 26 // 100, 8):
            for x in range(left + (y % 7), right - 1, 13):
                canvas.rect(x, y, 1, 1, (170, 172, 181))
    canvas.rect(width - 1, height - 1, 1, 1, (23, render_id % 256, 21))
    return replace(fixture, frame=canvas.freeze())


# ---------------------------------------------------------------------------------------------------
# Lot L7 : source de trames à horloge réelle, profil, lecteur d'icônes et configuration de lecture fictifs
# ---------------------------------------------------------------------------------------------------

class LiveSource:
    """``FrameSource`` de test à horloge **réelle** (``time.monotonic``) : chaque ``grab`` photographie la scène
    courante, que le test change entre deux appels. ``age`` vieillit les trames (trame périmée) ; ``stop`` fait
    lever ``Stopped`` à ``guard``. ``on_grab`` : rappel appelé avant chaque capture (scénarios où la scène change
    pendant la rafale)."""

    def __init__(self, fixture, cursor=None, *, age=0.0):
        self.fixture, self.cursor, self.age = fixture, cursor or CursorState(False, None), age
        self.seq, self.guards, self.grabs, self.stop = 0, 0, 0, None
        self.on_grab, self.window_override = None, None

    def show(self, fixture=None, cursor=None):
        if fixture is not None:
            self.fixture = fixture
        if cursor is not None:
            self.cursor = cursor

    def guard(self):
        from minecraftia.engine import Stopped
        self.guards += 1
        if self.stop is not None:
            raise Stopped(self.stop)

    def grab(self, *, not_before=0.0):
        import time
        while time.monotonic() - self.age < not_before:
            time.sleep(0.0005)
        self.grabs += 1
        if self.on_grab is not None:
            self.on_grab(self)
        self.seq += 1
        frame = self.fixture.frame
        now = time.monotonic() - self.age
        win = self.window_override or window(frame.width, frame.height)
        return CapturedFrame(self.seq, frame, win, self.cursor, now, 1_800_000_000.0 + now)


def fictive_profile(scale=2, size=(1280, 720), *, version="0.0", keys=True, reduced=False, packs=("vanilla",)):
    """``ClientProfile`` fictif complet (version, échelle, raccourcis, packs) ; ``None`` retire une valeur."""
    from minecraftia.screen_observation import NOT_READ, Field, Source
    from minecraftia.screen_profile import ClientProfile

    def config(value):
        return Field.valid(value, Source.CONFIG, 0.9, None, "test")
    return ClientProfile(
        resolution=size, version=config(version) if version else NOT_READ, language=config("en_us"),
        gui_scale=Field.valid(scale, Source.DERIVED, 1.0, None, "test"),
        resource_packs=config(tuple(packs)) if packs is not None else NOT_READ,
        key_codes=config((("key.forward", 0x11),)) if keys else NOT_READ,
        reduced_debug_info=config(reduced) if reduced is not None else NOT_READ)


FICTIVE_ITEMS = ("minecraft:cobblestone", "minecraft:iron_ingot", "minecraft:torch", "minecraft:coal",
                 "minecraft:stick")


def fictive_icon_reader(profile, items=FICTIVE_ITEMS):
    """``FingerprintIconReader`` dont la calibration connaît les icônes fictives de ``draw_stack``."""
    from minecraftia.screen_icons import FingerprintIconReader, IconCalibration, IconGeometry, fingerprint_icon

    scale = profile.gui_scale.value
    geometry = IconGeometry(scale)
    calibration = IconCalibration.empty(profile, geometry)
    for item in items:
        canvas = Canvas(40 * scale, 30 * scale)
        draw_slot(canvas, 4 * scale, 4 * scale, scale)
        draw_stack(canvas, 4 * scale, 4 * scale, scale, item, 1)
        frame = canvas.freeze()
        icon = fingerprint_icon(frame, Rect(5 * scale, 5 * scale, 16 * scale, 16 * scale), geometry)
        calibration = calibration.with_item(icon.exact, item)
    return FingerprintIconReader(geometry, calibration, profile=profile)


def with_silhouettes(reader, silhouettes=None):
    """``CompositeIconReader`` de ``reader`` (``FingerprintIconReader``) avec les silhouettes fictives des cases vides
    d'armure et de seconde main."""
    from minecraftia.screen_identity import CompositeIconReader
    from minecraftia.screen_templates import SilhouetteSet

    return CompositeIconReader(reader.geometry, learned=reader,
                               silhouettes=SilhouetteSet(silhouettes or fictive_silhouettes()))


def day_phase(first, last):
    """Source de phase recoupée fictive pour tester les autres composants."""
    from minecraftia.screen_observation import Field, Source
    return (Field.valid("jour", Source.DERIVED, 0.9, last.captured_at, "phase fictive"),
            Field.valid(3000, Source.DERIVED, 0.9, last.captured_at, "compteur fictif"))


def reader_config(profile, **changes):
    """``ReaderConfig`` des fixtures : police fictive, couleurs fictives, icônes calibrées, phase « jour »."""
    from minecraftia.screen_layout import SlotStyle
    from minecraftia.screen_menus import MenuStyle
    from minecraftia.screen_reader import ReaderConfig
    from minecraftia.screen_text import TextStyle

    options = {
        "font": fictive_font(), "icons": fictive_icon_reader(profile), "phase": day_phase,
        "f3_style": TextStyle(color=TEXT, shadow=SHADOW),
        "menu_style": MenuStyle(slot=SlotStyle(overdraw=(SHADOW,)), count=TextStyle(color=TEXT, shadow=SHADOW),
                                progress_empty=ARROW_EMPTY, progress_full=ARROW_FULL)}
    options.update(changes)
    return ReaderConfig(**options)


# ---------------------------------------------------------------------------------------------------
# Lot E6.0 : profils tirés des fichiers d'options de test et lectures complètes déterministes
# ---------------------------------------------------------------------------------------------------

def options_profile(name, resolution=(1280, 720), *, text=None, version="1.20.6", **kwargs):
    """``ClientProfile`` construit depuis ``tests/data/<name>`` (ou depuis ``text``)."""
    from pathlib import Path

    from minecraftia.screen_profile import build_client_profile, parse_options

    if text is None:
        text = (Path(__file__).resolve().parent / "data" / name).read_bytes().decode("utf-8")
    return build_client_profile(parse_options(text), resolution, version=version, **kwargs)


class ReportBench:
    """Banc de lecture déterministe : ``ScreenAdapter`` sur horloge simulée, sans entrée ni Windows. Chaque ``read``
    rend une vraie ``ScreenRead`` (rafale de deux trames) de la scène courante ; ``seq`` et ``captured_at`` croissent.
    """

    def __init__(self, fixture, profile=None, cursor=None, *, win=None):
        from minecraftia.screen_adapter import ScreenAdapter

        self.clock, self.fixture, self.cursor, self.window, self.seq = FakeClock(100.0), fixture, cursor, win, 0
        self.profile = profile or fictive_profile()
        self.adapter = ScreenAdapter(self, self.profile, reader_config(self.profile), clock=self.clock,
                                     sleep=self.clock.advance, session_prefix="scr-test")

    def guard(self):
        return None

    def grab(self, *, not_before=0.0):
        self.clock.advance(0.01)
        self.clock.now = max(self.clock.now, not_before)
        self.seq += 1
        frame = self.fixture.frame
        win = self.window or window(frame.width, frame.height)
        return captured(self.fixture, self.seq, self.clock.now, win=win, cursor=self.cursor)

    def read(self, fixture=None, cursor=None, *, advance=0.2, win=None):
        if fixture is not None:
            self.fixture = fixture
        if cursor is not None:
            self.cursor = cursor
        if win is not None:
            self.window = win
        self.clock.advance(advance)
        return self.adapter.observe_report()


# ---------------------------------------------------------------------------------------------------
# Lot E6.1 : bureau et source de trames simulés pour ``runtime/screen_control.py`` (aucune entrée réelle)
# ---------------------------------------------------------------------------------------------------

class FakeDesktop:
    """Adaptateur Windows simulé : même interface que ``runtime.minecraft_control.Windows`` pour ``ScreenInputs``, sans
    ``SendInput``. ``events`` note chaque appel dans l'ordre ; ``down`` donne ce qui reste enfoncé.

    Scénarios : ``fail_on`` (rang de l'appel d'entrée qui échoue, ``fail_mode`` ``"before"`` : non appliqué comme un
    ``SendInput`` qui rend 0, ``"after"`` : appliqué puis erreur) ; ``release_fail`` (codes dont le relâchement
    échoue après un premier échec) ; ``stop_at`` et ``lost_focus_at`` (instants de ``clock``) ; ``modifiers`` ;
    ``focus_error``. Les appels de relâchement suivent l'échec : seul le premier appel visé échoue."""

    def __init__(self, clock, *, log=None):
        self.clock = clock
        self.events = [] if log is None else log
        self.down, self.calls, self.guards, self.failed = set(), 0, 0, False
        self.fail_on, self.fail_mode, self.release_fail = None, "before", set()
        self.stop_at, self.stop_file, self.lost_focus_at = None, False, None
        self.settles = []  # stabilisation demandée à chaque déplacement absolu (None : défaut du contrôleur)
        self.modifiers, self.focus_error, self.locks = [], None, []
        self.box = (0, 0, 1280, 720)
        self.on_input = None  # rappel(événement) après chaque entrée appliquée : fait réagir la scène simulée
        # état lu par ``describe`` ; ``focus`` rend ``foreground`` vrai
        self.foreground, self.minimized, self.pid = True, False, 4242

    @staticmethod
    def error(message):
        from runtime.minecraft_control import ControlError
        return ControlError(message)

    def _stopped(self):
        if self.stop_file or (self.stop_at is not None and self.clock() >= self.stop_at):
            self.stop_file = True
            raise self.error("Stopped: F8 or stop file.")

    def check_stop(self):
        self._stopped()

    def guard(self, target):
        self.guards += 1
        self._stopped()
        if self.lost_focus_at is not None and self.clock() >= self.lost_focus_at:
            raise self.error("Minecraft lost focus or its window identity changed.")

    def describe(self, hwnd):
        return {"hwnd": hwnd, "pid": self.pid, "foreground": self.foreground, "minimized": self.minimized}

    def focus(self, target):
        self.events.append(("focus",))
        if self.focus_error:
            raise self.error(self.focus_error)
        self.foreground = True

    def client_box(self, target):
        return self.box

    def held_modifiers(self):
        return list(self.modifiers)

    def _input(self, event, code=None, pressed=None):
        index = self.calls
        self.calls += 1
        self.events.append(event)
        applying = pressed is not False or code not in self.release_fail or not self.failed
        failing = (self.fail_on is not None and index == self.fail_on and not self.failed)
        if failing and self.fail_mode == "before":
            self.failed = True
            raise self.error("SendInput failed (Win32 error 0)")
        if code is not None and applying:
            (self.down.add if pressed else self.down.discard)(code)
        if self.on_input is not None and not failing:
            self.on_input(event)
        if failing:
            self.failed = True
            raise self.error("SendInput result is uncertain")
        if pressed is False and code in self.release_fail and self.failed:
            raise self.error("release refused")

    def key_code(self, code, pressed):
        self._input(("key", code, pressed), code, pressed)

    def button_code(self, code, pressed):
        self._input(("button", code, pressed), code, pressed)

    def move(self, dx, dy):
        self._input(("move", dx, dy))

    def point(self, target, x, y, settle=None, *, guard_before=True, guard_after=True):
        """Comme ``Windows.point`` : ``settle`` None = stabilisation par défaut du contrôleur (50 ms, non simulée)."""
        if guard_before:
            self.guard(target)
        self.settles.append(settle)
        self._input(("point", x, y))
        if guard_after:
            self.guard(target)
        return x, y

    def lock(self):
        self.locks.append("lock")
        return "mutex"

    def unlock(self, handle):
        self.locks.append(("unlock", handle))


class FakeFrameSource:
    """``FrameSource`` pour ``ScreenInputs`` : trames de ``fixture`` vieillies de ``age`` à l'instant de ``clock``."""

    def __init__(self, clock, fixture=None, *, age=0.0, log=None, hwnd=None):
        self.clock, self.fixture, self.age, self.seq = clock, fixture or black_frame(), age, 0
        self.log = [] if log is None else log
        if hwnd is not None:
            self.hwnd = hwnd

    def guard(self):
        return None

    def grab(self, *, not_before=0.0):
        self.seq += 1
        self.log.append(("grab", self.seq))
        return captured(self.fixture, self.seq, self.clock() - self.age)


# ---------------------------------------------------------------------------------------------------
# Lot E6.3 : scène de coffre qui suit le curseur (clic gardé) et caméra simulée (regard)
# ---------------------------------------------------------------------------------------------------

class HoverSource:
    """``FrameSource`` du clic de menu : un coffre simulé dont la case sous le curseur est surlignée (survol).

    ``cursor`` est mis à jour par le test (par exemple depuis ``FakeDesktop.on_input``). ``slots`` : contenu (voir
    ``menu_frame``) ; ``title`` : titre ; ``world`` : vrai montre la vue de jeu (l'interface s'est fermée).
    ``on_grab(source, n)`` est appelé avant la ``n``-ième capture : le scénario change alors la scène. ``tick``
    fait avancer l'horloge simulée à chaque capture ; ``age`` vieillit les trames."""

    def __init__(self, clock, spec, *, slots=None, title=None, age=0.0, tick=0.01, log=None, hwnd=None, tooltip=None,
                 veil=True, carried=None, hide_in_world=False, kind="chest27"):
        self.clock, self.spec, self.age, self.tick = clock, spec, age, tick
        self.kind = kind  # interface simulée (``menu_frame``) : coffre par défaut, ou crafting, inventory, furnace
        self.hide_in_world = hide_in_world  # vue de jeu : curseur système capturé par le jeu (non visible)
        self.carried = carried  # pile portée au pointeur (``draw_carried``) ; ``None`` : curseur vide
        self.matching_stack_sprites = False
        self.silhouettes = None  # silhouettes des cases vides d'armure et de seconde main (``fictive_silhouettes``)
        self.decor = False  # décor et liseré du fond du client vanilla (``draw_panel_decor``)
        self.gauges = None  # ``(flèche, flamme)`` du four dessinées comme le client (``menu_frame(gauges=...)``)
        self.progress = None  # flèche synthétique du four (fractions 0..1), sans jauges de client
        self.tooltip, self.veil = tooltip, veil  # info-bulle sous le curseur ; ``veil=False`` : survol non surligné
        self.slots, self.title, self.world, self.on_grab = slots, title, False, None
        self.late = {}  # n -> secondes écoulées juste après la ``n``-ième capture (trame qui vieillit avant l'appui)
        self.log = [] if log is None else log
        self.seq, self.grabs, self._cache = 0, 0, {}
        base = menu_frame(kind, slots=slots, title=title)
        self.centers, self.scale, self.park = base.truth["centers"], base.scale, base.truth["park"]
        self.cursor = CursorState(True, self.park)
        if hwnd is not None:
            self.hwnd = hwnd

    def guard(self):
        return None

    def hovered(self):
        """Indice de la case sous le curseur, ou ``None``."""
        xy = self.cursor.client_xy
        if xy is None:
            return None
        half = 9 * self.scale
        for index, (cx, cy) in enumerate(self.centers):
            if abs(xy[0] - cx) < half and abs(xy[1] - cy) < half:
                return index
        return None

    def fixture(self):
        key = (tuple(self.slots) if self.slots is not None else None, self.title, self.hovered(), self.world,
               self.tooltip, self.veil, self.carried, self.cursor.client_xy if self.carried else None,
               self.matching_stack_sprites, id(self.silhouettes), self.decor, self.gauges, self.progress)
        if key not in self._cache:
            if self.world:
                self._cache[key] = world_scene(self.spec)
            else:
                hovered = self.hovered()
                if hovered is None or not self.veil:
                    options = {"hover_slot": hovered if self.veil else None}
                else:
                    options = {"hover_slot": hovered, "tooltip": self.tooltip}
                if self.carried is not None:
                    options.update(carried=self.carried, cursor=self.cursor.client_xy)
                fixture = menu_frame(self.kind, slots=self.slots, title=self.title,
                                     matching_stack_sprites=self.matching_stack_sprites,
                                     silhouettes=self.silhouettes, decor=self.decor, gauges=self.gauges,
                                     **({"progress": self.progress} if self.progress is not None else {}),
                                     **options)
                self._cache[key] = menu_scene(fixture, self.spec)
        return self._cache[key]

    def grab(self, *, not_before=0.0):
        self.grabs += 1
        if self.on_grab is not None:
            self.on_grab(self, self.grabs)
        self.clock.advance(self.tick)
        self.seq += 1
        self.log.append(("grab", self.seq))
        cursor = CursorState(False, None) if self.world and self.hide_in_world else self.cursor
        frame = captured(self.fixture(), self.seq, self.clock() - self.age, cursor=cursor)
        if self.late.get(self.grabs):
            self.clock.advance(self.late[self.grabs])
        return frame


class LiveHoverSource(HoverSource):
    """``HoverSource`` à horloge réelle : la capture attend l'instant demandé (``not_before``), comme une vraie source,
    car l'horloge monotone de Windows avance par pas de 15,6 ms et deux trames d'une rafale doivent être distinctes."""

    def grab(self, *, not_before=0.0):
        import time
        while time.monotonic() - self.age < not_before:
            time.sleep(0.0005)
        return super().grab(not_before=not_before)


class ChestGame:
    """Jeu simulé minimal derrière un ``HoverSource`` : les entrées de ``FakeDesktop.on_input`` changent la scène.

    - ``point`` : le curseur système suit (menu ouvert) ;
    - clic droit en vue de jeu : ouvre le coffre, curseur au centre du coffre ;
    - Échap dans le menu : ferme (vue de jeu, curseur capturé) ;
    - clic gauche dans le menu, sur la case survolée : prend la pile (curseur vide) ou la pose (case vide) ;
    - Maj maintenue + clic gauche sur une case occupée : déplacement rapide de la pile vers l'autre inventaire
      (fusion dans les piles identiques de capacité ``stack_limit`` puis première case vide ; ordre inversé du coffre
      vers le joueur, comme ``ChestMenu.quickMoveStack``) ;
    ``mode`` : ``"normal"``, ``"ignore"`` (le clic n'a aucun effet), ``"swap"`` (le clic remplace la pile prise par
    une autre) ou ``"partial"`` (le déplacement rapide ne déplace que la moitié de la pile). ``log`` note les effets
    réels sur le jeu."""

    def __init__(self, source, *, mode="normal", use_button=None, escape=0x01, left=None, world=True, shift=0x2A,
                 stack_limit=64):
        from minecraftia.screen_input import LEFT_BUTTON, RIGHT_BUTTON
        self.source, self.mode, self.escape = source, mode, escape
        self.shift_code, self.shift, self.stack_limit = shift, False, stack_limit
        self.use_button = RIGHT_BUTTON if use_button is None else use_button
        self.left = LEFT_BUTTON if left is None else left
        self.effects = []
        total = len(menu_frame("chest27").truth["centers"])
        source.slots = [None] * total
        source.slots[1], source.slots[27], source.slots[54] = (
            ("minecraft:cobblestone", 64), ("minecraft:iron_ingot", 12), ("minecraft:torch", 1))
        source.world, source.hide_in_world = world, True

    def __call__(self, event):
        source = self.source
        kind = event[0]
        if kind == "point" and not source.world:
            source.cursor = CursorState(True, (event[1], event[2]))
        elif kind == "button" and event[2] is True and source.world and event[1] == self.use_button:
            source.world = False
            source.cursor = CursorState(True, source.centers[13])
            self.effects.append("open")
        elif kind == "key" and event[1] == self.shift_code:
            self.shift = event[2] is True
        elif kind == "key" and event[2] is True and event[1] == self.escape and not source.world:
            source.world, source.carried = True, None
            self.effects.append("close")
        elif kind == "button" and event[2] is True and event[1] == self.left and not source.world:
            self.click()

    def click(self):
        source = self.source
        index = source.hovered()
        if index is None or self.mode == "ignore":
            return
        slot = source.slots[index]
        if self.shift and source.carried is None and slot is not None:
            return self.quick_move(index, slot)
        if source.carried is None and slot is not None:
            source.carried = slot
            source.slots[index] = ("minecraft:coal", 3) if self.mode == "swap" else None
            self.effects.append(("pickup", index, slot))
        elif source.carried is not None and slot is None:
            source.slots[index], source.carried = source.carried, None
            self.effects.append(("place", index, source.slots[index]))

    def quick_move(self, index, stack):
        """Maj + clic : fusion dans les piles identiques, puis première case vide, de l'autre inventaire."""
        slots, item, count = self.source.slots, *stack
        size = len(menu_frame("chest27").truth["centers"]) - 36
        order = list(range(size, len(slots)))[::-1] if index < size else list(range(size))
        moving = count // 2 if self.mode == "partial" else count
        left = moving
        for target in order:
            other = slots[target]
            if left and other is not None and other[0] == item and other[1] < self.stack_limit:
                added = min(self.stack_limit - other[1], left)
                slots[target], left = (item, other[1] + added), left - added
        for target in order:
            if left and slots[target] is None:
                added = min(self.stack_limit, left)
                slots[target], left = (item, added), left - added
        remaining = count - moving + left
        slots[index] = (item, remaining) if remaining else None
        self.effects.append(("shift", index, stack, count - remaining))


class SimCamera:
    """Caméra simulée : applique à (lacet, tangage) les mouvements relatifs reçus par ``FakeDesktop`` avec le gain
    réel ``gain`` (degrés par count, par axe) et publie la vue de jeu à F3 mis à jour dans le banc de lecture.
    ``deliver=False`` : l'entrée est perdue (entrée brute non reçue) ; ``moves`` garde les entrées reçues."""

    def __init__(self, bench, spec, *, gain=(0.135, 0.135), deliver=True):
        self.bench, self.spec, self.gain, self.deliver = bench, spec, gain, deliver
        self.yaw, self.pitch, self.moves, self._cache = spec.yaw, spec.pitch, [], {}
        self.publish()

    def __call__(self, event):
        if event[0] != "move":
            return
        self.moves.append(event[1:])
        if self.deliver:
            self.yaw = (self.yaw + event[1] * self.gain[0] + 180.0) % 360.0 - 180.0
            self.pitch = max(-90.0, min(90.0, self.pitch + event[2] * self.gain[1]))
            self.publish()

    def publish(self):
        key = (round(self.yaw, 1), round(self.pitch, 1))
        if key not in self._cache:
            self._cache[key] = world_scene(replace(self.spec, yaw=key[0], pitch=key[1]))
        self.bench.fixture = self._cache[key]


# --- ScreenInputs de test -------------------------------------------------------------------------------------------

TARGET = {"hwnd": 1001, "pid": 4242, "minimized": False}


def screen_inputs(desktop, source, *, clock=None, tripped=None, target=None, **options):
    """``ScreenInputs`` de test : ``clock`` donné, il sert d'horloge, d'horloge murale et de sommeil (``clock.advance``,
    sauf ``sleep`` explicite) ; ``tripped`` reçoit ``True`` à chaque arrêt d'urgence déclenché, sinon l'arrêt ne fait
    rien ; ``target`` vaut ``TARGET`` par défaut. Les autres options vont telles quelles à ``ScreenInputs``."""
    from runtime.screen_control import ScreenInputs
    if clock is not None:
        options.setdefault("clock", clock)
        options.setdefault("wall", clock)
        options.setdefault("sleep", clock.advance)
    options.setdefault("trip_stop", (lambda: None) if tripped is None else (lambda: tripped.append(True)))
    return ScreenInputs(desktop, TARGET if target is None else target, source, **options)


# ---------------------------------------------------------------------------------------------------
# Lot B (lecture de la barre rapide) : objet à texels transparents
# ---------------------------------------------------------------------------------------------------

def with_transparent_corner(fixture, slot, *, world=BACKGROUND, cells=4):
    """Copie de ``fixture`` (``measured_hud_frame``) dont l'icône de la case ``slot`` a un coin supérieur gauche de
    ``cells`` x ``cells`` px d'interface TRANSPARENT : on y voit le fond translucide de la case sur ``world``, comme
    pour un objet réel dont certains texels sont transparents. L'empreinte exacte de l'icône dépend alors du monde."""
    scale = fixture.scale
    origin = fixture.rects[f"hotbar_{slot}"]
    canvas = Canvas(fixture.frame.width, fixture.frame.height)
    canvas.pixels = bytearray(fixture.frame.rgb)
    blended = bytes(table[world[channel]] for channel, table in enumerate(_BLEND_TABLES))
    canvas.rect(origin.x, origin.y, cells * scale, cells * scale, blended)
    return replace(fixture, frame=canvas.freeze())


def hotbar_frame(scale=2, width=1280, height=720, hotbar=None, selected=0, offhand=None, name="hotbar",
                 world=BACKGROUND):
    """Comme ``measured_hud_frame``, mais les objets sont redessinés APRÈS le repère de sélection, dans l'ordre du jeu
    (fond, repère, puis objets et quantités par-dessus) : la quantité de la case choisie reste entière."""
    fixture = measured_hud_frame(scale, width, height, hotbar, selected, offhand, name, world)
    canvas = Canvas(width, height)
    canvas.pixels = bytearray(fixture.frame.rgb)
    for index, stack in enumerate(hotbar or []):
        if stack is not None:
            rect = fixture.rects[f"hotbar_{index}"]
            draw_stack(canvas, rect.x - scale, rect.y - scale, scale, *stack)
    return replace(fixture, frame=canvas.freeze())
