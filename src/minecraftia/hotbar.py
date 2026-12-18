"""Lecture de la barre rapide en vue de jeu (lot B de docs/monde-barre-rapide.md, section « Interface » §2).

``read_hotbar`` est pure : une trame de vue de jeu et l'échelle d'interface donnent, pour chacune des neuf cases,
l'objet (identifié par le lecteur d'icônes injecté) et la quantité, ainsi que la case choisie et l'objet tenu en main
principale. Elle réutilise la géométrie et le repère de sélection de ``read_hud`` (``HudStyle``), la preuve de case
vide de la main principale (bande de couleurs du fond translucide, contours alignés, recouvrement par F3) et la lecture
des chiffres de quantité des menus (``screen_menus``). Aucune entrée n'est envoyée.

Règles :

- **jamais deviné** : une case dont l'objet n'est pas établi est inconnue (qualité non OK), jamais vide ni supposée ;
  une case vide n'est telle que si la même preuve que pour la main principale l'établit ;
- **fond translucide** : l'empreinte d'icône (``FingerprintIconReader``) est un hachage exact des pixels de l'icône :
  les texels transparents d'un objet laissent voir le monde derrière la case, donc une icône apprise dans un menu
  (fond uni) ne correspond pas à la même icône vue dans la barre. L'identification échoue alors (« icône jamais
  apprise ») et la case reste inconnue : aucune confusion possible, mais l'identification n'est opérante que pour une
  calibration apprise sur la barre elle-même ou pour des icônes opaques (à qualifier en jeu) ;
- **lecture entière inconnue** (``Problem`` explicite) : trame ou échelle invalide, barre hors trame, repère de
  sélection absent (HUD masqué par F1, menu) ou multiple. Un texte de F3 (``ink``) qui recouvre une case la rend
  inconnue (masquée).
"""

from dataclasses import dataclass

from .screen_contracts import Rect, frame_ok
from .screen_layout import pixels_of
from .screen_menus import DEFAULT_STYLE as DEFAULT_MENU_STYLE
from .screen_menus import DIGITS, _read_count
from .screen_observation import Field, Problem, Quality, Source
from .screen_reader import DERIVED_CONFIDENCE, HudStyle, _main_hand, _selected_slots
from .screen_text import TemplateGlyphReader

SLOTS = 9


@dataclass(frozen=True)
class HotbarSlot:
    index: int  # 0..8, de gauche à droite
    item: Field  # "ns:objet" ; valeur None valide = case vide ; qualité non OK = inconnu
    count: Field  # None valide = case vide ; 1 pour une pile sans chiffre


@dataclass(frozen=True)
class HotbarReading:
    selected: Field  # case choisie (repère de sélection), 0..8
    slots: tuple  # toujours 9 HotbarSlot
    main_hand: Field  # objet de la case choisie ; None valide = main vide
    problems: tuple = ()

    def find(self, item):
        """Cases dont l'objet est identifié à ``item``."""
        return tuple(slot.index for slot in self.slots if slot.item.ok and slot.item.value == item)

    def empty_slots(self):
        """Cases prouvées vides."""
        return tuple(slot.index for slot in self.slots if slot.item.ok and slot.item.value is None)


def _unknown(captured_at, why, quality=Quality.UNREADABLE):
    gone = Field.unknown(quality, captured_at, why)
    slots = tuple(HotbarSlot(i, gone, gone) for i in range(SLOTS))
    return HotbarReading(gone, slots, gone, (Problem(quality.value, "hotbar", why),))


def read_hotbar(frame, scale, *, captured_at, style: HudStyle = HudStyle(), icons=None,  # noqa: B008 (immuable, comme read_hud)
                ink=(), font=None, menu_style=DEFAULT_MENU_STYLE) -> HotbarReading:
    """Neuf cases, case choisie et objet tenu, lus sur une trame de vue de jeu.

    ``icons`` : ``IconReader`` (``identify(frame, rect, captured_at=)``) ; ``None`` = aucun objet identifié (case
    occupée => objet inconnu). ``ink`` : couleurs du texte de F3. ``font`` et ``menu_style`` (ajouts facultatifs à la
    signature de la documentation) : police des chiffres et leur style ; sans police, la quantité d'une case occupée
    reste inconnue."""
    if not frame_ok(frame) or type(scale) is not int or scale < 1:
        return _unknown(captured_at, "trame ou échelle invalide")
    pixels = pixels_of(frame)
    gui_width, gui_height = -(-frame.width // scale), -(-frame.height // scale)
    left = (gui_width // 2 - style.width // 2) * scale
    top = (gui_height - style.height) * scale
    reach = style.interior + style.interior_size
    margin = style.overlay_margin * scale
    first = left + min(style.offhand_dx, style.selection_dx) * scale - margin
    last_slot = style.pitch * (style.slots - 1) + max(reach, style.selection_width + style.selection_dx)
    last = left + max(last_slot, style.offhand_dx + 22) * scale
    if (first < 0 or last > frame.width or top + style.selection_dy * scale < 0 or top + reach * scale > frame.height
            or style.slots != SLOTS):
        return _unknown(captured_at, "barre d'objets hors de la trame")
    found = _selected_slots(pixels, left, top, scale, style)
    if len(found) != 1:
        return _unknown(captured_at, f"{len(found)} repères de sélection retrouvés : case choisie non établie")
    selected = found[0]
    selected_field = Field.valid(selected, Source.SCREEN, 0.9, captured_at, "repère de sélection de la barre d'objets")
    ink = tuple(ink)
    reader = (TemplateGlyphReader(font, scale, style=menu_style.count, alphabet=DIGITS) if font is not None else None)
    slots = tuple(_read_slot(frame, pixels, index, left, top, scale, style, ink, icons, reader, menu_style,
                             captured_at) for index in range(SLOTS))
    return HotbarReading(selected_field, slots, slots[selected].item)


def _read_slot(frame, pixels, index, left, top, scale, style, ink, icons, reader, menu_style, captured_at):
    state = _main_hand(pixels, left, top, scale, style, index, ink)
    if state is None:
        gone = Field.unknown(Quality.MASKED, captured_at, "case recouverte ou indécidable : jamais prise pour vide")
        return HotbarSlot(index, gone, gone)
    if state == "empty":
        return HotbarSlot(index,
                          Field.valid(None, Source.DERIVED, DERIVED_CONFIDENCE, captured_at,
                                      "fond de case dans la bande attendue, sans contour : case vide"),
                          Field.valid(None, Source.DERIVED, DERIVED_CONFIDENCE, captured_at, "case vide"))
    x = left + (style.pitch * index + style.interior) * scale
    y = top + style.interior * scale
    item = _identify(frame, Rect(x, y, style.interior_size * scale, style.interior_size * scale), icons, captured_at)
    if reader is None:
        count = Field.unknown(Quality.UNREADABLE, captured_at, "aucune police de chiffres : quantité non lue")
    else:
        cell = Rect(x - scale, y - scale, 18 * scale, 18 * scale)  # le cadre de 18 px des menus : même disposition
        count = _read_count(pixels, cell, scale, reader, menu_style, captured_at, bevel=True)
    return HotbarSlot(index, item, count)


def _identify(frame, rect, icons, captured_at):
    """Objet de la case occupée : seule une identification valide d'un objet est retenue."""
    if icons is None:
        return Field.unknown(Quality.UNREADABLE, captured_at, "aucun lecteur d'icônes")
    item = icons.identify(frame, rect, captured_at=captured_at)
    if item.ok and item.value is None:
        # Case occupée selon le fond, vide selon l'icône : conflit, jamais tranché au profit du vide.
        return Field.unknown(Quality.UNREADABLE, captured_at, "case occupée selon le fond, vide selon l'icône")
    return item
