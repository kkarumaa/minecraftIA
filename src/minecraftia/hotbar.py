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

import dataclasses
import re
from dataclasses import dataclass

from .block_tools import empty_hand_drops, rank_tools, tool_for_block
from .menu_roles import _slots, slot_indices
from .screen_contracts import Rect, frame_ok
from .screen_layout import pixels_of
from .screen_menus import DEFAULT_STYLE as DEFAULT_MENU_STYLE
from .screen_menus import DIGITS, _read_count
from .screen_observation import ANIMATED_PREFIX, Field, Interface, Problem, Quality, Source
from .screen_reader import DERIVED_CONFIDENCE, HudStyle, _main_hand, _selected_slots
from .screen_text import TemplateGlyphReader
from .state import Uncertain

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
    drawn = getattr(icons, "identify_drawing", None)
    if (not item.ok and drawn is not None
            and not item.evidence.startswith((ANIMATED_PREFIX, "identity_conflict"))):
        # Fond translucide : l'empreinte du menu ne correspond pas ; le dessin appris de l'objet seul (fond ignoré).
        item = _by_drawing(item, drawn(frame, rect, captured_at=captured_at))
    if item.ok and item.value is None:
        # Case occupée selon le fond, vide selon l'icône : conflit, jamais tranché au profit du vide.
        return Field.unknown(Quality.UNREADABLE, captured_at, "case occupée selon le fond, vide selon l'icône")
    return item


def _by_drawing(item, drawn):
    """Identification par dessin si elle est valide ; sinon la lecture d'origine, motif du dessin ajouté."""
    if drawn.ok and drawn.value is not None:
        return drawn
    return dataclasses.replace(item, evidence=f"{item.evidence} ; dessin : {drawn.evidence}".strip(" ;"))


# ---------------------------------------------------------------------------------------------------
# Tenir un objet (lot D de docs/monde-barre-rapide.md, section « Interface » §4) : planificateur pur
# ---------------------------------------------------------------------------------------------------

HOTBAR_MENU_OFFSET = 37  # indice, dans le menu d'inventaire, de la case 0 de la barre (``menu_roles`` : player_hotbar)


@dataclass(frozen=True)
class HoldIntent:
    item: str | None = None  # tenir cet objet
    for_block: str | None = None  # ou le meilleur outil pour ce bloc (block_tools)
    # pour for_block : main vide acceptable si aucun outil ne convient **et** que le bloc donne son objet à main nue
    # d'après les tags des jars, sans être incassable (``block_tools.empty_hand_drops``) ; actif par défaut (QB3).
    allow_empty_hand: bool = True
    # Barre pleine (QB2) : case (0..8) que l'agent local désigne pour être libérée ; son objet est rangé dans une case
    # vide de l'inventaire principal. ``None`` : barre pleine = refus ``hotbar_full``.
    free_slot: int | None = None


@dataclass(frozen=True)
class HoldPlan:
    status: str  # "held", "select", "from_inventory", "make_room", "empty_hand", "unavailable", "unknown"
    item: str | None
    slot: int | None  # case de la barre à choisir (select / from_inventory) ; case choisie pour held / empty_hand
    source: int | None = None  # from_inventory : indice de la case dans le menu d'inventaire (rôle player_main)
    reason: str = ""
    # from_inventory / make_room : indice (menu d'inventaire, rôle player_main) de la case vide où ranger d'abord la
    # pile de la case ``slot`` de la barre (``HoldIntent.free_slot``) ; ``None`` : la case ``slot`` est déjà vide.
    evict_to: int | None = None


_EMPTY, _UNKNOWN = "empty", "unknown"


def _hotbar_cells(hotbar, inventory):
    """Contenu de chaque case de la barre : objet (``str``), ``_EMPTY`` ou ``_UNKNOWN``. La lecture en vue de jeu
    d'abord, complétée par la barre du menu d'inventaire (fond opaque) là où elle est inconnue ; deux lectures
    connues et divergentes rendent la case inconnue (jamais tranché au hasard)."""
    cells = []
    for slot in hotbar.slots:
        if slot.item.ok:
            cells.append(_EMPTY if slot.item.value is None else slot.item.value)
        else:
            cells.append(_UNKNOWN)
    if inventory is not None:
        _, states = inventory
        for index in range(SLOTS):
            state = states[slot_indices(Interface.INVENTORY, "player_hotbar")[index]]
            seen = _UNKNOWN if not state.known else _EMPTY if state.state == "empty" else state.item
            if cells[index] == _UNKNOWN:
                cells[index] = seen
            elif seen != _UNKNOWN and seen != cells[index]:
                cells[index] = _UNKNOWN
    return cells


def _evict(intent, cells, main, menu_read, status, candidate, source):
    """Barre pleine et case à libérer désignée (``intent.free_slot``, QB2) : plan qui range d'abord la pile de cette
    case dans une case **vide** de l'inventaire principal (``evict_to``). Jamais deviné : case désignée non lue,
    inventaire
    non lu ou à demi illisible ; aucune place dans l'inventaire : ``inventory_full``."""
    free = intent.free_slot
    if type(free) is not int or not 0 <= free < SLOTS:
        raise Uncertain("free_slot : une case de la barre, de 0 à 8.")
    if cells[free] == _UNKNOWN:
        return HoldPlan("unknown", candidate, None, source, "hotbar_unreadable")
    if cells[free] == _EMPTY:  # déjà libre : rien à ranger
        return HoldPlan(status, candidate, free, source)
    if not menu_read:
        return HoldPlan("unknown", candidate, None, source, "inventory_needed")
    room = [index for index, state in main.items() if state.known and state.state == "empty"]
    if room:
        return HoldPlan(status, candidate, free, source, evict_to=room[0])
    if any(not state.known for state in main.values()):
        return HoldPlan("unknown", candidate, None, source, "inventory_unreadable")
    return HoldPlan("unavailable", candidate, None, source, "inventory_full")


def hotbar_summary(hotbar: HotbarReading, inventory=None) -> str:
    """Contenu des neuf cases, en texte court, pour l'agent local qui doit choisir la case à libérer quand la barre est
    pleine (``hotbar_full``) : « 0 minecraft:iron_sword ; 1 (vide) ; 2 (inconnue) ». Pure ; ``inventory`` complète la
    lecture comme dans ``plan_hold``."""
    menu = None if inventory is None else _slots(inventory, Interface.INVENTORY)
    labels = {_EMPTY: "(vide)", _UNKNOWN: "(inconnue)"}
    return " ; ".join(f"{index} {labels.get(cell, cell)}" for index, cell in enumerate(_hotbar_cells(hotbar, menu)))


def hotbar_cells(hotbar: HotbarReading, inventory=None) -> list:
    """Contenu des neuf cases pour un refus structuré : objet, ``None`` si la case est vide, ``"unknown"`` si elle est
    illisible (même lecture que ``hotbar_summary``). Pure."""
    menu = None if inventory is None else _slots(inventory, Interface.INVENTORY)
    return [None if cell == _EMPTY else cell for cell in _hotbar_cells(hotbar, menu)]


def plan_hold(intent: HoldIntent, hotbar: HotbarReading, tags=None, inventory=None) -> HoldPlan:
    """Suite d'actions qui met en main principale l'objet voulu (``intent.item``) ou le meilleur outil pour un bloc
    (``intent.for_block``, classé par ``block_tools.rank_tools``). Pure : aucune entrée, aucune lecture.

    ``inventory`` : ``MenuReading`` d'inventaire du joueur (``Interface.INVENTORY``, rôles de ``menu_roles``) lu curseur
    garé, ou ``None``. Ordre : déjà en main (``held``) ; dans la barre (``select``) ; dans l'inventaire principal
    (``from_inventory`` : ``source`` = indice du menu, ``slot`` = case choisie si elle est vide, sinon première case
    vide de la barre ; barre pleine : ``unavailable``/``hotbar_full``, ou, si ``intent.free_slot`` désigne la case à
    libérer, ``from_inventory`` avec ``evict_to`` (la pile de cette case est d'abord rangée dans une case vide de
    l'inventaire principal) ; ``unavailable``/``inventory_full`` sans place). Main vide (``for_block``) : seulement si
    ``block_tools.empty_hand_drops`` (bloc qui donne son objet à main nue d'après les tags, jamais incassable) ; barre
    pleine : ``make_room`` si ``free_slot``. Jamais deviné : une case inconnue n'est ni vide ni
    l'objet. ``Uncertain`` si exactement un de ``item`` et ``for_block`` n'est pas donné ou si ``inventory`` n'est
    pas un inventaire du joueur."""
    if (intent.item is None) == (intent.for_block is None) or not (
            isinstance(intent.item, str) or isinstance(intent.for_block, str)):
        raise Uncertain("Tenir un objet : exactement un de item et for_block.")
    menu = None if inventory is None else _slots(inventory, Interface.INVENTORY)
    cells = _hotbar_cells(hotbar, menu)
    selected = hotbar.selected.value if hotbar.selected.ok and type(hotbar.selected.value) is int else None
    main = {} if menu is None else {index: menu[1][index] for index in slot_indices(Interface.INVENTORY, "player_main")}
    barre_unknown = any(cell == _UNKNOWN for cell in cells)
    main_unknown = menu is not None and any(not state.known for state in main.values())
    unreadable = ("hotbar_unreadable" if barre_unknown else "inventory_unreadable" if main_unknown else None)
    wanted_item = intent.item

    requirement = None
    if intent.for_block is not None:
        if tags is None:
            return HoldPlan("unknown", None, None, reason="tool_unknown")
        requirement = tool_for_block(intent.for_block, tags)
        if not requirement.known:
            return HoldPlan("unknown", None, None, reason="tool_unknown")  # le bloc n'apparaît dans aucun tag lu
        available = [cell for cell in cells if cell not in (_EMPTY, _UNKNOWN)]
        available += [state.item for state in main.values() if state.state == "stack"]
        candidates = rank_tools(requirement, available, tags)
    else:
        candidates = (intent.item,)

    for candidate in candidates:
        if selected is not None and cells[selected] == candidate:
            return HoldPlan("held", candidate, selected)
        if candidate in cells:
            return HoldPlan("select", candidate, cells.index(candidate))
        source = next((index for index, state in main.items() if state.state == "stack" and state.item == candidate),
                      None)
        if source is None:
            continue
        empties = [index for index, cell in enumerate(cells) if cell == _EMPTY]
        if selected is not None and selected in empties:
            return HoldPlan("from_inventory", candidate, selected, source)
        if empties:
            return HoldPlan("from_inventory", candidate, empties[0], source)
        if barre_unknown:  # une case non lue peut être vide : « barre pleine » ne se conclut pas
            return HoldPlan("unknown", candidate, None, source, "hotbar_unreadable")
        if intent.free_slot is None:
            return HoldPlan("unavailable", candidate, None, source, "hotbar_full")
        return _evict(intent, cells, main, True, "from_inventory", candidate, source)

    if unreadable is not None:  # l'objet (ou un meilleur outil) peut se trouver dans une case non lue
        return HoldPlan("unknown", wanted_item, None, reason=unreadable)
    if menu is None and (requirement is None or requirement.tool_kinds):
        # Barre lue sans l'objet (ou sans outil adapté) : l'inventaire principal n'est pas lu, l'objet peut s'y trouver.
        # Déroulé documenté (docs/monde-barre-rapide.md) : ouvrir le menu d'inventaire et replanifier avec sa lecture ;
        # le refus définitif (``item_not_found``, ``no_suitable_tool``) ne se conclut qu'inventaire lu.
        return HoldPlan("unknown", wanted_item, None, reason="inventory_needed")
    if requirement is None:
        return HoldPlan("unavailable", wanted_item, None, reason="item_not_found")
    if not intent.allow_empty_hand or not empty_hand_drops(requirement, tags):
        # Main vide seulement si le bloc donne son objet à main nue d'après les données ET n'est pas incassable : un
        # bloc incassable (bedrock : ``requires_tool`` faux faute de tag d'outil) ou inconnu : jamais cassable ainsi.
        return HoldPlan("unavailable", None, None, reason="no_suitable_tool")
    if selected is not None and cells[selected] == _EMPTY:
        return HoldPlan("empty_hand", None, selected)
    empties = [index for index, cell in enumerate(cells) if cell == _EMPTY]
    if empties:
        return HoldPlan("select", None, empties[0], reason="empty_hand")
    if intent.free_slot is None:
        return HoldPlan("unavailable", None, None, reason="hotbar_full")
    return _evict(intent, cells, main, menu is not None, "make_room", None, None)


# Refus ``hotbar_full`` (QB2) rendu à l'agent local : lecture du texte de ``hotbar_summary`` et choix de la case à
# libérer. Pures ; le texte du refus reste la seule source (aucun champ ajouté au protocole).
_REFUSAL = re.compile(r"non tenable après lecture de l'inventaire : (hotbar_full|inventory_full)\.\s+"
                      r"Cases de la barre : (?P<cells>.+?)\. (?:L'inventaire|Choisir)")
_UTILITY = re.compile(r"(_pickaxe|_axe|_shovel|_hoe|_sword)$|^minecraft:(shears|bow|crossbow|trident|shield|"
                      r"fishing_rod|flint_and_steel|bucket|water_bucket|lava_bucket|torch|elytra|"
                      r"totem_of_undying|ender_pearl|compass|clock|spyglass)$")


def parse_hotbar_refusal(reason):
    """``(motif, cases)`` d'un refus ``hotbar_full`` / ``inventory_full`` rendu par ``hold_item`` : ``cases`` compte
    neuf entrées (objet, ``None`` si la case est vide, ``"unknown"`` si elle est illisible). ``None`` si le texte n'est
    pas un tel refus ou si le contenu des cases n'est pas lisible en entier (jamais deviné)."""
    found = _REFUSAL.search(reason) if isinstance(reason, str) else None
    if found is None:
        return None
    cells = []
    for index, part in enumerate(found["cells"].split(" ; ")):
        number, _, label = part.partition(" ")
        if number != str(index) or not label:
            return None
        cells.append(None if label == "(vide)" else _UNKNOWN if label == "(inconnue)" else label)
    return (found[1], cells) if len(cells) == SLOTS else None


def is_utility_item(item):
    """Outil, arme, bouclier, seau, torche… : libéré en dernier (règle simple, sans tags)."""
    return isinstance(item, str) and _UTILITY.search(item) is not None


def free_slot_candidates(cells, *, item=None, for_block=None, tried=()):
    """Cases que l'agent local peut libérer : objet identifié (jamais vide ni illisible), différent de l'objet voulu,
    jamais un outil ou objet utilitaire quand l'étape vise un bloc (``for_block`` : l'outil requis n'est pas connu
    ici), et pas déjà essayée."""
    return [index for index, cell in enumerate(cells)
            if cell not in (None, _UNKNOWN) and cell != item and index not in tried
            and not (for_block is not None and is_utility_item(cell))]


def default_free_slot(cells, candidates):
    """Choix déterministe sans modèle : un objet non utilitaire d'abord, puis la case de plus grand numéro (la plus
    éloignée des premières cases, où l'on range d'ordinaire les outils). ``None`` sans candidate."""
    ordered = sorted(candidates, key=lambda index: (is_utility_item(cells[index]), -index))
    return ordered[0] if ordered else None


__all__ = ["HOTBAR_MENU_OFFSET", "SLOTS", "HoldIntent", "HoldPlan", "HotbarReading", "HotbarSlot",
           "default_free_slot", "free_slot_candidates", "hotbar_cells", "hotbar_summary", "is_utility_item",
           "parse_hotbar_refusal", "plan_hold", "read_hotbar"]
