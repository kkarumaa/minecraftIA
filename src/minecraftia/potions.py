"""Potions possédées et équipement aquatique (SUB-02, docs/eau-et-bateaux.md, tâche D1) : décisions pures, sans capture
ni entrée. ``runtime.screen_potion`` ouvre l'inventaire, survole les cases et tient « utiliser ».

Le type d'une potion et les enchantements d'une pièce ne se lisent que dans l'**infobulle**, dans la langue du client :
nom exact du fichier de langue, jamais un nom approché. Aucune potion n'est préparée. Les durées sont **à qualifier**.
"""

import math
import re

from .effects import DIVE_MARGIN, FIRE_RESISTANCE, NIGHT_VISION, WATER_BREATHING
from .screen_contracts import Rect
from .screen_icons import (
    _BLENDED_BACKGROUND,
    TOOLTIP_COLORS,
    _rgb_band,
    _rgb_in_any,
    _tooltip_frame_rows,
    locate_tooltip,
    normalize_name,
    read_hover_tooltip,
)
from .screen_layout import pixels_of

POTION_CAPABILITIES = ("drink_potion", "read_effects")
POTION_SUCCESS = frozenset({"drunk", "read"})
SKY_AIM = 5, 8  # cases en avant et au-dessus : regard levé, loin de la butée
DRINKABLE = (WATER_BREATHING, NIGHT_VISION, FIRE_RESISTANCE)  # les deux autres effets n'ont pas de potion
DRINK_SECONDS = 2.0  # s : maintien au plus de ``key.use`` ; le jeu boit en 1,6 s
DRINK_SETTLE = 0.25  # s entre le relâchement et la relecture
MIN_GAIN = 1.0  # s : gain de durée qui prouve la prise
EMPTY = ""  # titre d'une case prouvée vide
HELMET_SLOT, BOOTS_SLOT = 5, 8  # cases d'armure du menu ``inventory`` (``menu_roles``)
GEAR = {HELMET_SLOT: ("helmet", ("respiration", "aqua_affinity")), BOOTS_SLOT: ("boots", ("depth_strider",))}
MAX_LEVEL = {"respiration": 3, "aqua_affinity": 1, "depth_strider": 3}
_BACKGROUNDS = (((18, 3, 18), (30, 23, 47)), _BLENDED_BACKGROUND)  # fonds mesurés d'une infobulle (``screen_icons``)
_POTION_KEY = re.compile(r"item\.minecraft\.(?:(?:splash_|lingering_)?potion|tipped_arrow)\.effect\.[a-z_]+")
REFUSALS = {
    "effect_unknown": "aucune potion connue pour cet effet.",
    "effects_unread": "effets non lisibles dans l'inventaire : la prise ne pourrait pas être prouvée.",
    "potion_not_needed": "l'effet présent dure déjà assez longtemps.",
    "potion_unread": "infobulle de l'objet tenu illisible.",
    "not_a_potion": "l'objet tenu n'est pas une potion à boire connue.",
    "potion_mismatch": "la potion tenue donne un autre effet.",
}


# -- infobulle ---------------------------------------------------------------------------------------------------------

def _line(pixels, area, scale, reader, captured_at):
    """Texte d'une ligne d'infobulle d'une seule couleur, ombre exacte ; ``""`` : ligne vide ; ``None`` : illisible."""
    rows, columns = area.height // scale, area.width // scale
    block = pixels[area.y:area.bottom, area.x:area.right].reshape(rows, scale, columns, scale, 3)
    background = _rgb_in_any(block, *_BACKGROUNDS)
    if background.all():
        return ""
    for _, ink_band, shadow_band in TOOLTIP_COLORS:
        ink_pixels, shadow_pixels = _rgb_band(block, *ink_band), _rgb_band(block, *shadow_band)
        if not ink_pixels.any():
            continue
        ink, shadow = ink_pixels.all(axis=(1, 3)), shadow_pixels.all(axis=(1, 3))
        expected = ink * False
        expected[1:, 1:] = ink[:-1, :-1]
        if (not (ink_pixels | shadow_pixels | background).all() or ink[-1].any()
                or (ink != ink_pixels.any(axis=(1, 3))).any() or (shadow != (expected & ~ink)).any()):
            return None
        text = reader.read_mask(ink[:-1], captured_at=captured_at)
        return normalize_name(text.value) if text.ok else None
    return None


def read_tooltip_lines(frame, cursor_xy, reader, *, captured_at):
    """Lignes de l'infobulle près du curseur : le titre, puis les suivantes (``None`` : ligne illisible). ``None`` si
    le cadre ou le titre n'est pas lu sans doute (``screen_icons.read_hover_tooltip``)."""
    title = read_hover_tooltip(frame, cursor_xy, [reader], captured_at=captured_at)
    if not title.ok:
        return None
    first, _ = locate_tooltip(frame, cursor_xy, reader.scale, reader.line_height)
    pixels, scale = pixels_of(frame), reader.scale
    rows = _tooltip_frame_rows(pixels, first, scale)
    pitch = first.height // scale + 1
    count = 1 if rows[0] == first.height // scale else (rows[0] - 1) // pitch
    return (title.value, *(_line(pixels, Rect(first.x, first.y + (pitch * number + 2) * scale, first.width,
                                              first.height), scale, reader, captured_at)
                           for number in range(1, count)))


# -- noms du fichier de langue -----------------------------------------------------------------------------------------

def potion_kinds(lang):
    """``{nom affiché: effet}`` des potions à boire. Un nom que porte aussi une potion à lancer, une flèche ou un autre
    effet est ambigu : absent."""
    names = {}
    for key, value in lang.items():
        if isinstance(key, str) and _POTION_KEY.fullmatch(key) and isinstance(value, str) and normalize_name(value):
            names.setdefault(normalize_name(value), set()).add(key)
    wanted = {f"item.minecraft.potion.effect.{effect}": effect for effect in DRINKABLE}
    return {name: wanted[next(iter(keys))] for name, keys in names.items()
            if len(keys) == 1 and next(iter(keys)) in wanted}


def enchantments(lines, slot, lang):
    """``{enchantement: niveau}`` lus dans l'infobulle ``lines`` de la case ``slot``. Seuls comptent ceux de ``GEAR``
    pour cette pièce ; ligne illisible, nom ambigu ou deux niveaux pour un même enchantement : rien n'est retenu."""
    if not lines or slot not in GEAR:
        return {}
    table = {}
    for name, top in MAX_LEVEL.items():
        label = normalize_name(lang.get(f"enchantment.minecraft.{name}", ""))
        for level in range(1, top + 1):
            suffix = "" if top == 1 else normalize_name(lang.get(f"enchantment.level.{level}", ""))
            if label and (suffix or top == 1):
                table.setdefault(f"{label} {suffix}".strip(), []).append((name, level))
    found, wanted = {}, GEAR[slot][1]
    for line in lines[1:]:
        known = table.get(line) if line else None
        if known is not None and len(known) == 1 and known[0][0] in wanted:
            found.setdefault(known[0][0], set()).add(known[0][1])
    return {name: levels.pop() for name, levels in found.items() if len(levels) == 1}


# -- décisions ---------------------------------------------------------------------------------------------------------

def drink_refusal(effect, seconds, *, effects, title, kinds):
    """Motif qui interdit de boire, ou ``None``. ``seconds`` : durée dont la sous-mission a besoin, marge non comprise ;
    ``effects`` : effets lus dans l'inventaire (``None`` : illisibles) ; ``title`` : titre d'infobulle de l'objet tenu ;
    ``kinds`` : ``potion_kinds``."""
    if effect not in DRINKABLE:
        return "effect_unknown"
    if effects is None:
        return "effects_unread"
    if effects.get(effect, 0) - DIVE_MARGIN >= seconds:
        return "potion_not_needed"
    if title is None:
        return "potion_unread"
    if title not in kinds:
        return "not_a_potion"
    return None if kinds[title] == effect else "potion_mismatch"


def sky_cell(position):
    """Case d'air au-dessus du joueur, à viser avant de boire : près d'une pierre, ses étiquettes chassent de l'écran
    la ligne de l'entité visée, et la demande est refusée ``target_unread`` (vu en jeu)."""
    x, y, z = (math.floor(value) for value in position)
    return [x + SKY_AIM[0], y + SKY_AIM[1], z]


def prove_drink(effect, *, before, after, elapsed, title_before, title_after):
    """``(issue, motif)`` : ``drunk`` si la durée relue a augmenté **et** si l'objet tenu a changé ; ``failed`` si ni
    l'un ni l'autre ; ``uncertain`` sinon. ``before`` et ``after`` : effets lus dans l'inventaire, à ``elapsed`` s
    d'écart."""
    if after is None or title_after is None:
        return "uncertain", "effects_unread" if after is None else "held_unread"
    left = max(0.0, before.get(effect, 0) - elapsed)
    gained, used = after.get(effect, 0) > left + MIN_GAIN, title_after != title_before
    if gained and used:
        return "drunk", "effect_and_held_changed"
    if not gained and not used:
        return "failed", "effect_absent"
    return "uncertain", "held_unchanged" if gained else "effect_not_read"


__all__ = ["BOOTS_SLOT", "DRINKABLE", "DRINK_SECONDS", "DRINK_SETTLE", "EMPTY", "GEAR", "HELMET_SLOT",
           "POTION_CAPABILITIES", "POTION_SUCCESS", "REFUSALS", "drink_refusal", "enchantments", "potion_kinds",
           "prove_drink", "read_tooltip_lines", "sky_cell"]
