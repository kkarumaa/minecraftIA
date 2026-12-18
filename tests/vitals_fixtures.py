"""Barres de survie (lot A du chantier survie) : sprites **synthétiques** plausibles de 9 x 9 texels à transparence,
à la manière de ceux du client (``textures/gui/sprites/hud/...``), et trames composées comme ``Gui.renderPlayerHealth``
de 1.20.6 (repères en px d'interface : gauche = largeur // 2 - 91, droite = largeur // 2 + 91, haut = hauteur - 39,
pas de 8). Rien n'est recopié du jar : les formes imitent les vraies, les couleurs sont fictives mais distinctes."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import numpy as np

CONTAINER = (
    "..aa.aa..",
    ".abbabba.",
    "abbbbbbba",
    "abbbbbbba",
    "abbbbbbba",
    ".abbbbba.",
    "..abbba..",
    "...aba...",
    "....a....",
)
HEART_FULL = (
    ".........",
    "..aa.aa..",
    ".abaaaaa.",
    ".aaaaaaa.",
    ".caaaaac.",
    "..caaac..",
    "...cac...",
    "....c....",
    ".........",
)
HEART_HALF = (
    ".........",
    "..aa.....",
    ".abaa....",
    ".aaaa....",
    ".caaa....",
    "..caa....",
    "...ca....",
    "....c....",
    ".........",
)
FOOD_EMPTY = (
    "..aa.....",
    ".abba....",
    "abbbba...",
    "abbbbba..",
    ".abbbba..",
    "..abbba..",
    "...aaabaa",
    "......aba",
    "......aa.",
)
FOOD_FULL = (
    ".........",
    "..ab.....",
    ".acad....",
    ".baded...",
    "..fgee...",
    "...fgg...",
    "......h..",
    ".......i.",
    ".........",
)
FOOD_HALF = (
    ".........",
    "...a.....",
    "..bca....",
    "...dce...",
    "...aaf...",
    "....gh...",
    "......i..",
    ".......j.",
    ".........",
)
ARMOR_EMPTY = (
    ".aa...aa.",
    "abba.abba",
    "abbbabbba",
    "abbbbbbba",
    ".abbbbba.",
    ".abbbbba.",
    ".abbbbba.",
    ".abbbbba.",
    "..aaaaa..",
)
ARMOR_HALF = (
    ".aa...aa.",
    "abca.adda",
    "acccaddda",
    "aeccaddda",
    ".accadda.",
    ".accadda.",
    ".accadda.",
    ".aeeadda.",
    "..aaaaa..",
)
ARMOR_FULL = (
    ".aa...aa.",
    "abca.abca",
    "acccaccca",
    "adcccccda",
    ".accccca.",
    ".accccca.",
    ".accccca.",
    ".addddda.",
    "..aaaaa..",
)
AIR = (
    "...aaa...",
    "..abbba..",
    ".ab...ba.",
    "ab.cc..da",
    "ab.c...da",
    "ab.....da",
    ".ab...da.",
    "..addda..",
    "...aaa...",
)
AIR_BURSTING = (
    "....a....",
    "a...a..a.",
    "ba..b.ab.",
    ".b....b..",
    ".........",
    "a......aa",
    "b.a....bb",
    ".ab...a..",
    ".b....b..",
)

BLACK, DARK = (0, 0, 0), (40, 40, 40)
HEART_COLORS = {  # préfixe de type -> (corps, reflet, ombre)
    "": ((255, 19, 19), (255, 200, 200), (187, 19, 19)),
    "poisoned_": ((147, 135, 30), (200, 210, 120), (100, 92, 20)),
    "withered_": ((52, 44, 44), (110, 100, 100), (30, 26, 26)),
    "frozen_": ((120, 190, 240), (220, 240, 255), (70, 130, 190)),
    "absorbing_": ((212, 175, 55), (212, 192, 126), (212, 162, 0)),
    "vehicle_": ((230, 110, 60), (250, 200, 170), (170, 70, 30)),
}
HARDCORE_SHINE = (250, 250, 250)  # reflet des cœurs hardcore


def _lighter(color):
    return tuple(min(255, v + (255 - v) // 2) for v in color)


def art(rows, palette):
    """Tableau (9, 9, 4) RVBA : ``.`` transparent, les autres lettres opaques de ``palette``."""
    array = np.zeros((len(rows), len(rows[0]), 4), dtype=np.uint8)
    for y, row in enumerate(rows):
        for x, char in enumerate(row):
            if char != ".":
                array[y, x] = (*palette[char], 255)
    return array


def _heart(prefix, fill, hardcore=False, blinking=False):
    body, shine, shadow = HEART_COLORS[prefix]
    if hardcore:
        shine = HARDCORE_SHINE
    if blinking:
        body, shine, shadow = _lighter(body), _lighter(shine), _lighter(shadow)
    return art(HEART_FULL if fill == "full" else HEART_HALF, {"a": body, "b": shine, "c": shadow})


def _food(rows, palette, tint):
    """Cuisse ; ``tint`` : variante de l'effet Faim (canaux rouge et vert échangés, teinte verdâtre)."""
    return art(rows, {k: ((v[1], v[0], v[2]) if tint else v) for k, v in palette.items()})


def sprites(*, omit=()):
    """``{nom: RVBA}`` des sprites synthétiques, noms de ``screen_vitals.SPRITE_NAMES`` ; ``omit`` : noms retirés."""
    found = {}
    for hardcore in ("", "_hardcore"):
        # le contenant hardcore est dessiné comme l'ordinaire (rendus identiques, fusionnés par le lecteur)
        found[f"heart/container{hardcore}"] = art(CONTAINER, {"a": BLACK, "b": DARK})
        found[f"heart/container{hardcore}_blinking"] = art(CONTAINER, {"a": (255, 255, 255), "b": DARK})
    for prefix in ("", "poisoned_", "withered_", "frozen_", "absorbing_"):
        for hardcore in (False, True):
            for fill in ("full", "half"):
                for blinking in (False, True):
                    name = f"heart/{prefix}{'hardcore_' if hardcore else ''}{fill}{'_blinking' if blinking else ''}"
                    found[name] = _heart(prefix, fill, hardcore, blinking)
    found["heart/vehicle_container"] = art(CONTAINER, {"a": (60, 30, 10), "b": DARK})
    found["heart/vehicle_full"] = _heart("vehicle_", "full")
    found["heart/vehicle_half"] = _heart("vehicle_", "half")
    full = {"a": (212, 42, 42), "b": (178, 24, 24), "c": (223, 177, 143), "d": (184, 132, 88),
            "e": (157, 109, 67), "f": (97, 60, 27), "g": (123, 81, 45), "h": (226, 213, 170), "i": (255, 247, 220)}
    half = {"a": (178, 24, 24), "b": (232, 196, 164), "c": (212, 42, 42), "d": (215, 151, 122),
            "e": (184, 132, 88), "f": (157, 109, 67), "g": (97, 60, 27), "h": (123, 81, 45),
            "i": (226, 213, 170), "j": (255, 247, 220)}
    for suffix, tint in (("", False), ("_hunger", True)):
        found[f"food_empty{suffix}"] = _food(FOOD_EMPTY, {"a": BLACK, "b": (40, 70 if tint else 40, 40)}, tint)
        found[f"food_full{suffix}"] = _food(FOOD_FULL, full, tint)
        found[f"food_half{suffix}"] = _food(FOOD_HALF, half, tint)
    plate = {"a": BLACK, "b": (230, 231, 242), "c": (184, 185, 196), "d": (61, 61, 61), "e": (105, 106, 112)}
    found["armor_empty"] = art(ARMOR_EMPTY, {"a": BLACK, "b": (61, 61, 61)})
    found["armor_half"] = art(ARMOR_HALF, plate)
    found["armor_full"] = art(ARMOR_FULL, {**plate, "d": (105, 106, 112)})
    found["air"] = art(AIR, {"a": BLACK, "b": (0, 148, 255), "c": (209, 235, 255), "d": (86, 184, 255)})
    found["air_bursting"] = art(AIR_BURSTING, {"a": (0, 148, 255), "b": BLACK})
    return {name: value for name, value in found.items() if name not in omit}


def vitals_sprites(**options):
    from minecraftia.screen_vitals import VitalsSprites
    return VitalsSprites(sprites(**options))


# ---------------------------------------------------------------------------------------------------
# Trames
# ---------------------------------------------------------------------------------------------------

def background(width, height, kind="plain"):
    """Fond du monde : ``plain`` (gris-vert), ``noise`` (bruit déterministe), ``bright`` (ciel clair), ``stripes``."""
    if kind == "plain":
        return np.full((height, width, 3), (34, 46, 40), dtype=np.uint8)
    if kind == "bright":
        return np.full((height, width, 3), (150, 190, 240), dtype=np.uint8)
    if kind == "stripes":
        pixels = np.zeros((height, width, 3), dtype=np.uint8)
        pixels[:, :] = (90, 70, 50)
        pixels[::3, :] = (200, 30, 30)  # rayures rouges : couleurs proches des cœurs
        return pixels
    rng = np.random.default_rng(7)
    return rng.integers(0, 256, size=(height, width, 3), dtype=np.uint8)


def blit(pixels, sprite, gx, gy, scale):
    """Pose ``sprite`` (RVBA) à ``(gx, gy)`` px d'interface : texels opaques recopiés, transparents ignorés."""
    for y in range(sprite.shape[0]):
        for x in range(sprite.shape[1]):
            if sprite[y, x, 3] == 255:
                y0, x0 = (gy + y) * scale, (gx + x) * scale
                if 0 <= y0 and 0 <= x0 and y0 + scale <= pixels.shape[0] and x0 + scale <= pixels.shape[1]:
                    pixels[y0:y0 + scale, x0:x0 + scale] = sprite[y, x, :3]


def geometry(width, height, scale):
    gui_w, gui_h = -(-width // scale), -(-height // scale)
    return gui_w // 2 - 91, gui_w // 2 + 91, gui_h - 39


def draw_vitals(pixels, scale, *, health=20, food=20, armor=0, air=None, heart_type="", hardcore=False,
                blinking=False, display=None, hunger=False, mounted=False, absorption=0, heart_dy=None,
                food_dy=None, table=None):
    """Dessine les barres comme le client. ``air`` : points (``None`` ou 20 : barre absente) ; ``display`` : santé
    affichée pendant le clignotement (cœurs perdus clignotants) ; ``heart_dy``/``food_dy`` : ``{indice: décalage}``
    vertical en px d'interface ; ``absorption`` : points d'absorption dessinés sur une deuxième rangée ;
    ``mounted`` : santé de monture à la place de la faim. Retourne ``pixels``."""
    table = table or sprites()
    height, width = pixels.shape[:2]
    left, right, top = geometry(width, height, scale)
    heart_dy, food_dy = heart_dy or {}, food_dy or {}
    hc = "_hardcore" if hardcore else ""
    container = table[f"heart/container{hc}{'_blinking' if blinking else ''}"]
    prefix = f"heart/{heart_type}{'hardcore_' if hardcore else ''}"
    for index in reversed(range(10)):  # le jeu dessine les cœurs de droite à gauche
        x, y, q = left + 8 * index, top + heart_dy.get(index, 0), 2 * index
        blit(pixels, container, x, y, scale)
        if blinking and display is not None and q < display:
            blit(pixels, table[f"{prefix}{'half' if q + 1 == display else 'full'}_blinking"], x, y, scale)
        if q < health:
            blit(pixels, table[f"{prefix}{'half' if q + 1 == health else 'full'}"], x, y, scale)
    for index in range((absorption + 1) // 2):
        x, y, q = left + 8 * index, top - 10, 2 * index
        blit(pixels, container, x, y, scale)
        blit(pixels, table[f"heart/absorbing_{'half' if q + 1 == absorption else 'full'}"], x, y, scale)
    hunger_suffix = "_hunger" if hunger else ""
    for index in range(10):
        x, y, q = right - 9 - 8 * index, top + food_dy.get(index, 0), 2 * index
        if mounted:
            blit(pixels, table["heart/vehicle_container"], x, y, scale)
            if q < 20:
                blit(pixels, table["heart/vehicle_full"], x, y, scale)
            continue
        blit(pixels, table[f"food_empty{hunger_suffix}"], x, y, scale)
        if q + 1 < food:
            blit(pixels, table[f"food_full{hunger_suffix}"], x, y, scale)
        elif q + 1 == food:
            blit(pixels, table[f"food_half{hunger_suffix}"], x, y, scale)
    if armor > 0:
        for index in range(10):
            q = 2 * index
            name = "armor_full" if q + 1 < armor else "armor_half" if q + 1 == armor else "armor_empty"
            blit(pixels, table[name], left + 8 * index, top - 10, scale)
    if air is not None and air < 20:
        full, bursting = air // 2, air % 2
        for index in range(full + bursting):
            name = "air" if index < full else "air_bursting"
            blit(pixels, table[name], right - 9 - 8 * index, top - 10, scale)
    return pixels


def frame(pixels):
    """``FakeFrame`` (``FrameLike``) des pixels."""
    from screen_fixtures import FakeFrame
    height, width = pixels.shape[:2]
    return FakeFrame(width, height, np.ascontiguousarray(pixels).tobytes())


def vitals_frame(scale=2, width=None, height=None, kind="plain", **options):
    """Trame de vue de jeu avec les barres dessinées ; taille par défaut 320 x 240 px d'interface."""
    width = width or 320 * scale + scale // 2
    height = height or 240 * scale + 1
    return frame(draw_vitals(background(width, height, kind), scale, **options))
