"""Assemblage de l'observation par écran (lot L7, sections 1.5, 2.2 et 2.3 de docs/observation-ecran.md).

``read_screen`` est une fonction pure : deux trames d'une même rafale (``first`` puis ``last``), le
``ClientProfile``, les lecteurs (police, icônes) et la mémoire de continuité qu'elle a rendue la fois précédente
donnent une ``ScreenRead`` : la ``ScreenObservation`` complète, les lectures détaillées (F3, interface, barre
rapide), la mémoire mise à jour et ce dont le flux a besoin (curseur à garer, rupture de session). Aucune entrée
n'est envoyée, aucun fichier lu, aucun import de ``runtime/``.

Règles de cohérence :

- **une seule trame de référence** : tous les champs de monde et d'interface viennent de ``last`` ; la première
  trame de la rafale ne sert qu'à l'immobilité (``stationary`` : position et regard de F3 identiques sur les deux
  trames) et à la continuité de l'interface. ``captured_at`` de l'observation est celui de ``first`` (la trame la plus
  ancienne dont dépend un champ de sécurité), ``seq`` celui de ``last``. Chaque champ garde l'horodatage de sa trame ;
- les ``Problem`` des lectures sont propagés ; une rafale incohérente (fenêtre, interface ou taille qui change)
  ajoute un ``Problem`` ``inconsistent`` qui bloque ``to_engine`` ;
- **menus** : ``menu_acceptance`` (Q10) est appelée avant d'exposer les cases d'un coffre ; refusé ⇒ interface
  ``UNKNOWN``, menu retiré, ``Problem`` explicite. Les cases ne sont lues complètes que curseur garé
  (``ScreenRead.needs_parking`` demande le stationnement, que le flux d'observation exécute) ;
- **état dérivé** : ``open_chest`` (DERIVED) est le bloc visé en vue de jeu, conservé tant que le même menu reste ouvert
  et que le joueur n'a pas bougé ; ``empty_hands`` en menu est le dernier état lu en vue de jeu avant l'ouverture
  (la barre rapide n'est pas lisible sous le menu : à qualifier) ; ``target_chest_partner`` se déduit des propriétés
  du bloc visé affichées par F3 (``ChestStateFormat``, hypothèse à qualifier) ;
- **continuité** : saut de position impossible, changement de dimension, de profil ou de fenêtre ouvrent une nouvelle
  époque (``Memory.epoch``) donc un nouvel identifiant de session : le moteur impose alors une reconnexion ;
- **phase** : fournie par une ``PhaseSource`` injectée (lot L9) ; sans elle la phase est inconnue (``masked``) et
  ``to_engine`` refuse, comme le prévoit la section 1.7.

Tout ce qui touche la barre rapide (``HudStyle``) et les propriétés du bloc visé est une hypothèse à qualifier sur
1.20.6, remplaçable par configuration.
"""

import dataclasses
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from .screen_contracts import CapturedFrame, CursorState, Rect, frame_ok, region
from .screen_f3 import (
    DEFAULT_CHECKS,
    DEFAULT_FORMAT,
    DEFAULT_GEOMETRY,
    F3Checks,
    F3Format,
    F3Geometry,
    F3Reading,
    F3State,
    assemble_f3,
    read_f3,
    scan_f3,
)
from .screen_layout import DEFAULT_SLOT_STYLE, DEFAULT_TEMPLATES, SlotStyle, color_mask, pixels_of, slot_frames
from .screen_menus import (
    DEFAULT_STYLE as DEFAULT_MENU_STYLE,
)
from .screen_menus import (
    InterfaceReading,
    MenuStyle,
    click_target,
    make_confirmation,
    read_interface,
)
from .screen_observation import (
    NOT_READ,
    Field,
    Interface,
    Problem,
    Quality,
    ScreenObservation,
    Source,
    WorldReading,
)
from .screen_policy import ClickConfirmation, ClickTarget, ScreenPolicy, menu_acceptance
from .screen_profile import ClientProfile
from .screen_text import DEFAULT_STYLE as DEFAULT_TEXT_STYLE
from .screen_text import GlyphFont, TemplateGlyphReader, TextStyle
from .state import Uncertain

DERIVED_CONFIDENCE = 0.85  # valeur dérivée de deux trames ou d'une mémoire : jamais 1.0 (réservé au recoupement)
CARRIED_CONFIDENCE = 0.7  # valeur conservée d'une observation précédente (menu ouvert)
FACING_STEPS = ("north", "east", "south", "west")  # sens horaire, vu de dessus (comme Direction.getClockWise)
FACING_VECTORS = {"north": (0, -1), "east": (1, 0), "south": (0, 1), "west": (-1, 0)}  # (dx, dz)


# ---------------------------------------------------------------------------------------------------
# Phase (lot L9) et styles
# ---------------------------------------------------------------------------------------------------

PhaseSource = Callable[[CapturedFrame, CapturedFrame], "tuple[Field, Field]"]
"""``(first, last) -> (phase, day_tick)`` : champs ``WorldReading`` ; fournie par L9 (``screen_phase``)."""


def unknown_phase(first, last):
    """Source de phase par défaut : la phase n'est pas encore lue (lot L9), donc inconnue (``masked``)."""
    gone = Field.unknown(Quality.MASKED, last.captured_at, "phase jour/nuit non lue (lot L9)")
    return gone, Field.unknown(Quality.MASKED, last.captured_at, "compteur de jour non lu (lot L9)")


@dataclass(frozen=True)
class HudStyle:
    """Barre rapide et main secondaire, en px d'interface (hypothèse à qualifier ; remplaçable).

    La barre fait ``width`` de large, centrée, ``bottom`` px au-dessus du bas de l'écran ; la case ``i`` est à
    ``first_dx + pitch * i`` du bord gauche de la barre et ``slot_dy`` sous son haut ; le repère de la case choisie
    est une bande de ``selection`` (couleur) de ``selection_width`` px au-dessus (``-1``) et en dessous (``21``) de la
    barre, devant la case. La main secondaire est à ``offhand_dx`` du bord gauche de la barre."""

    width: int = 182
    bottom: int = 23
    first_dx: int = 1
    pitch: int = 20
    slot_dy: int = 1
    selection_color: tuple = (255, 255, 255)
    selection_width: int = 22
    selection_rows: tuple = (-1, 21)
    offhand_dx: int = -29
    slot: SlotStyle = DEFAULT_SLOT_STYLE

    def __post_init__(self):
        ints = (self.width, self.bottom, self.first_dx, self.pitch, self.slot_dy, self.selection_width,
                self.offhand_dx, *self.selection_rows)
        if (any(type(v) is not int for v in ints) or self.width < 18 or self.bottom < 1 or self.pitch < 18
                or self.selection_width < 1 or len(self.selection_rows) != 2
                or not (isinstance(self.selection_color, tuple) and len(self.selection_color) == 3)
                or not isinstance(self.slot, SlotStyle)):
            raise Uncertain("Style de barre rapide invalide.")


@dataclass(frozen=True)
class ChestStateFormat:
    """Propriétés du coffre visé, lignes qui suivent son identifiant dans F3 (hypothèse à qualifier).

    ``right_turns_clockwise`` : la moitié « droite » d'un double coffre a son partenaire dans le sens horaire de sa
    direction (``ChestBlock`` de 1.20 : à qualifier) ; la moitié « gauche » dans le sens antihoraire."""

    facing: re.Pattern = re.compile(r"facing: (?P<value>north|south|east|west)")
    kind: re.Pattern = re.compile(r"type: (?P<value>single|left|right)")
    chest_id: str = "minecraft:chest"
    max_lines: int = 8
    right_turns_clockwise: bool = True

    def __post_init__(self):
        for name in ("facing", "kind"):
            value = getattr(self, name)
            object.__setattr__(self, name, value if isinstance(value, re.Pattern) else re.compile(value))
        if type(self.max_lines) is not int or not 1 <= self.max_lines <= 40 or not isinstance(self.chest_id, str):
            raise Uncertain("Format de l'état du coffre invalide.")


@dataclass(frozen=True)
class ReaderConfig:
    """Tout ce que ``read_screen`` reçoit d'injectable : polices, lecteurs, formats, politique."""

    font: GlyphFont
    icons: object | None = None  # IconReader ; None = aucun objet identifié
    f3_format: F3Format = DEFAULT_FORMAT
    f3_geometry: F3Geometry = DEFAULT_GEOMETRY
    f3_checks: F3Checks = DEFAULT_CHECKS
    f3_style: TextStyle = DEFAULT_TEXT_STYLE
    menu_style: MenuStyle = DEFAULT_MENU_STYLE
    templates: tuple = DEFAULT_TEMPLATES
    hud: HudStyle = HudStyle()
    chest_state: ChestStateFormat = ChestStateFormat()
    policy: ScreenPolicy = field(default_factory=ScreenPolicy.strict)
    phase: PhaseSource = unknown_phase
    max_open_gap: float = 5.0  # s entre le dernier regard sur le coffre et l'ouverture de son menu
    max_speed: float = 100.0  # blocs/s : au-delà, saut de position (téléportation) et nouvelle époque

    def __post_init__(self):
        if (not isinstance(self.font, GlyphFont) or not isinstance(self.policy, ScreenPolicy)
                or not callable(self.phase) or type(self.max_open_gap) not in (int, float) or self.max_open_gap <= 0
                or type(self.max_speed) not in (int, float) or self.max_speed <= 0):
            raise Uncertain("Configuration du lecteur d'écran invalide.")


# ---------------------------------------------------------------------------------------------------
# Mémoire de continuité (immuable : ``read_screen`` en rend une nouvelle)
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class WorldMemory:
    """Coffre visé en vue de jeu, immobile : de quoi dériver ``open_chest`` à l'ouverture du menu."""

    captured_at: float
    position: tuple
    dimension: str
    block: tuple
    partner: tuple | None


@dataclass(frozen=True)
class MenuMemory:
    """Menu ouvert : identité conservée tant que l'empreinte, la position et la dimension ne changent pas."""

    fingerprint: str
    position: tuple
    dimension: str
    open_chest: tuple | None
    partner: tuple | None
    empty_hands: bool | None


@dataclass(frozen=True)
class LastSeen:
    seq: int
    captured_at: float
    position: tuple | None
    dimension: str | None
    profile: str
    window: tuple  # (pid, hwnd)


@dataclass(frozen=True)
class Memory:
    epoch: int = 0
    world: WorldMemory | None = None
    menu: MenuMemory | None = None
    hands: tuple | None = None  # (empty_hands, captured_at) du dernier regard en vue de jeu
    last: LastSeen | None = None


# ---------------------------------------------------------------------------------------------------
# Barre rapide
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class _Crop:
    width: int
    height: int
    rgb: bytes


@dataclass(frozen=True)
class HudReading:
    empty_hands: Field
    selected: Field  # indice de la case choisie (0..8)
    problems: tuple = ()


def _hud_unknown(captured_at, why, quality=Quality.UNREADABLE):
    gone = Field.unknown(quality, captured_at, why)
    return HudReading(gone, gone, (Problem(quality.value, "empty_hands", why),))


def _slot_state(frame, pixels, rect, scale, style):
    """``'empty'``, ``'occupied'`` ou ``None`` (cadre non retrouvé) pour une case de la barre rapide."""
    if not rect.within(frame.width, frame.height):
        return None
    if (0, 0) not in slot_frames(_Crop(rect.width, rect.height, region(frame, rect)), scale, style):
        return None
    inner = pixels[rect.y + scale:rect.y + 17 * scale, rect.x + scale:rect.x + 17 * scale]
    uniform = bool(color_mask(inner, style.fill, style.tolerance).all())
    return "empty" if uniform else "occupied"


def read_hud(frame, scale, *, captured_at, style: HudStyle = HudStyle()) -> HudReading:
    """Mains vides : case choisie de la barre rapide et main secondaire, lues sur une vue de jeu.

    La case choisie est celle dont les deux bandes de repère sont entièrement de la couleur de sélection (une
    seule, sinon illisible) ; une case est « vide » si son cadre est retrouvé et son intérieur d'une seule
    couleur de fond. Cadre introuvable (infobulle, pack, main secondaire absente) ⇒ illisible, jamais vide."""
    if not frame_ok(frame) or type(scale) is not int or scale < 1:
        return _hud_unknown(captured_at, "trame ou échelle invalide")
    pixels = pixels_of(frame)
    left = (frame.width - style.width * scale) // 2
    top = frame.height - style.bottom * scale
    up, down = (top + row * scale for row in style.selection_rows)
    selected = []
    for index in range(9):
        x = left + style.pitch * index * scale
        width = style.selection_width * scale
        if not (0 <= x and x + width <= frame.width and 0 <= up and down + scale <= frame.height):
            return _hud_unknown(captured_at, "barre rapide hors de la trame")
        bands = (pixels[up:up + scale, x:x + width], pixels[down:down + scale, x:x + width])
        if all(bool(color_mask(band, style.selection_color).all()) for band in bands):
            selected.append(index)
    if len(selected) != 1:
        return _hud_unknown(captured_at, f"{len(selected)} repères de sélection retrouvés : case choisie non établie")
    index = selected[0]
    cell = Rect(left + (style.first_dx + style.pitch * index) * scale, top + style.slot_dy * scale,
                18 * scale, 18 * scale)
    hand = _slot_state(frame, pixels, cell, scale, style.slot)
    selected_field = Field.valid(index, Source.SCREEN, 0.9, captured_at, "repère de sélection de la barre rapide")
    if hand is None:
        return _hud_unknown(captured_at, "cadre de la case choisie introuvable")
    if hand == "occupied":
        empty = Field.valid(False, Source.DERIVED, DERIVED_CONFIDENCE, captured_at, "case choisie occupée")
        return HudReading(empty, selected_field)
    off = Rect(left + style.offhand_dx * scale, top + style.slot_dy * scale, 18 * scale, 18 * scale)
    second = _slot_state(frame, pixels, off, scale, style.slot)
    if second is None:
        return _hud_unknown(captured_at, "main secondaire non retrouvée : vide ou masquée, indécidable")
    empty = Field.valid(second == "empty", Source.DERIVED, DERIVED_CONFIDENCE, captured_at,
                        "case choisie vide ; main secondaire " + ("vide" if second == "empty" else "occupée"))
    return HudReading(empty, selected_field)


# ---------------------------------------------------------------------------------------------------
# Moitié du double coffre visé (propriétés du bloc affichées par F3)
# ---------------------------------------------------------------------------------------------------

def _turn(facing, clockwise):
    step = 1 if clockwise else -1
    return FACING_STEPS[(FACING_STEPS.index(facing) + step) % 4]


def chest_partner(texts, f3_format, spec, block, captured_at):
    """``Field`` du partenaire du coffre visé : ``None`` valide = coffre simple, bloc = autre moitié, sinon inconnu.

    ``texts`` : lignes décodées de F3 ``{(côté, ligne): texte}`` ; la ligne du bloc visé doit être unique, suivie de
    l'identifiant d'un coffre puis de ses propriétés ``facing`` et ``type`` (chacune une seule fois)."""
    def unknown(why):
        return Field.unknown(Quality.UNREADABLE, captured_at, why)

    found = [(key, match) for key, text in texts.items()
             if (match := f3_format.target.fullmatch(text)) is not None]
    if len(found) != 1:
        return unknown("ligne du bloc visé absente ou en double : propriétés du coffre illisibles")
    (side, slot), match = found[0]
    if tuple(int(match[axis]) for axis in "xyz") != tuple(block):
        return unknown("le bloc visé de la ligne ne correspond pas au bloc lu")
    if texts.get((side, slot + 1)) != spec.chest_id:
        return unknown("l'identifiant du bloc visé n'est pas celui d'un coffre")
    values = {"facing": [], "kind": []}
    for offset in range(2, 2 + spec.max_lines):
        text = texts.get((side, slot + offset))
        if text is None:
            continue
        for name in values:
            found_value = getattr(spec, name).fullmatch(text)
            if found_value:
                values[name].append(found_value["value"])
    if len(values["facing"]) != 1 or len(values["kind"]) != 1:
        return unknown("propriétés facing et type du coffre absentes, illisibles ou en double")
    facing, kind = values["facing"][0], values["kind"][0]
    if kind == "single":
        return Field.valid(None, Source.DERIVED, DERIVED_CONFIDENCE, captured_at, "propriété type: single")
    direction = _turn(facing, (kind == "right") == spec.right_turns_clockwise)
    dx, dz = FACING_VECTORS[direction]
    partner = (int(block[0]) + dx, int(block[1]), int(block[2]) + dz)
    return Field.valid(partner, Source.DERIVED, DERIVED_CONFIDENCE, captured_at,
                       f"moitié {kind} de direction {facing} : partenaire vers {direction}")


# ---------------------------------------------------------------------------------------------------
# Rafale, stationnement du curseur, continuité
# ---------------------------------------------------------------------------------------------------

def stationary_field(first_f3, last_f3, first, last):
    """``stationary`` (DERIVED) : position et regard de F3 identiques sur les deux trames de la rafale."""
    fields = (first_f3.position, first_f3.yaw, first_f3.pitch, last_f3.position, last_f3.yaw, last_f3.pitch)
    bad = [f for f in fields if not f.ok]
    if bad:
        worst = min((f.quality for f in bad), key=_QUALITY_ORDER.index)
        return Field.unknown(worst, first.captured_at, "rafale : position ou regard non lisibles sur une trame",
                             source=Source.DERIVED)
    same = (first_f3.position.value == last_f3.position.value and first_f3.yaw.value == last_f3.yaw.value
            and first_f3.pitch.value == last_f3.pitch.value)
    return Field.valid(same, Source.DERIVED, DERIVED_CONFIDENCE, first.captured_at,
                       f"F3 comparé sur deux trames espacées de {last.captured_at - first.captured_at:.3f} s")


_QUALITY_ORDER = (Quality.INCONSISTENT, Quality.STALE, Quality.UNREADABLE, Quality.MASKED)


def cursor_reach(cursor, scale):
    """Zone (18 x 18 px GUI) que l'objet porté ou le survol d'un curseur système touche, comme ``screen_menus``."""
    x, y = cursor.client_xy
    return Rect((x // scale - 8 - 1) * scale, (y // scale - 8 - 1) * scale, 18 * scale, 18 * scale)


def needs_parking(reading: InterfaceReading, cursor: CursorState | None, scale):
    """Vrai si des cases sont inconnues à cause du curseur (absent ou sur une case) et qu'un point de
    stationnement existe : le flux d'observation doit alors garer le curseur et relire."""
    menu, layout = reading.menu, reading.layout
    if menu is None or layout is None or reading.parking_point is None or not menu.slots:
        return False
    if all(slot.item.ok and slot.count.ok for slot in menu.slots):
        return False
    if cursor is None or not cursor.showing or cursor.client_xy is None:
        return True
    reach = cursor_reach(cursor, scale)
    return any(rect.x < reach.right and reach.x < rect.right and rect.y < reach.bottom and reach.y < rect.bottom
               for rect in layout.slots)


def _epoch_break(memory, current, max_speed):
    """Motif de rupture de session entre deux observations consécutives, ou ``None``."""
    previous = memory.last
    if previous is None:
        return None
    if previous.profile != current.profile:
        return "profil client modifié"
    if previous.window != current.window:
        return "fenêtre ou processus modifié"
    if previous.dimension and current.dimension and previous.dimension != current.dimension:
        return "dimension modifiée"
    if previous.position and current.position:
        elapsed = current.captured_at - previous.captured_at
        if elapsed > 0 and math.dist(previous.position, current.position) > max_speed * elapsed + 1.0:
            return "saut de position supérieur à la vitesse maximale"
    return None


# ---------------------------------------------------------------------------------------------------
# Résultat
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class ScreenRead:
    """Une lecture complète : l'observation et tout ce que le flux d'observation en tire."""

    observation: ScreenObservation
    interface: InterfaceReading  # lecture complète de la trame de référence (cases, vignettes, point de stationnement)
    f3: F3Reading
    hud: HudReading | None
    memory: Memory
    cursor: CursorState
    needs_parking: bool
    parking_point: tuple | None
    epoch_break: str | None = None
    problems: tuple = field(default_factory=tuple)  # copie de observation.problems, pour le diagnostic


class _LineCache(TemplateGlyphReader):
    """Lecteur de gabarits qui mémorise les lignes déjà décodées (clé : région + octets des pixels).

    Les deux trames d'une rafale et le balayage des propriétés du coffre relisent presque les mêmes lignes de F3 : sans
    cette mémoire, trois balayages complets coûtent ~200 ms à 1920x1080. Une ligne identique au pixel près donne
    exactement la même lecture, seul l'horodatage change ; la mémoire ne vit que le temps d'une ``read_screen``."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._lines = {}

    def read_aligned(self, frame, rect, *, captured_at, alphabet=None):
        if not frame_ok(frame) or not isinstance(rect, Rect) or not rect.within(frame.width, frame.height):
            return super().read_aligned(frame, rect, captured_at=captured_at, alphabet=alphabet)
        rows = memoryview(frame.rgb)
        stride = frame.width * 3
        crop = b"".join(rows[(rect.y + dy) * stride + rect.x * 3:(rect.y + dy) * stride + rect.right * 3]
                        for dy in range(rect.height))
        key = (rect.width, rect.height, alphabet, hash(crop), len(crop))
        cached = self._lines.get(key)
        if cached is not None and cached[0] == crop:
            return dataclasses.replace(cached[1], captured_at=captured_at)
        result = super().read_aligned(frame, rect, captured_at=captured_at, alphabet=alphabet)
        self._lines[key] = (crop, result)
        return result


def read_f3_cached(config, profile, captured, reader):
    """``(F3Reading, lignes décodées)`` comme ``read_f3``, mais en réutilisant ``reader`` (``_LineCache``) ; sans trame
    ou échelle valide, retombe sur ``read_f3`` (champs inconnus et problème expliqué, aucune ligne)."""
    frame = captured.frame
    if reader is None or not frame_ok(frame):
        return _plain_f3(config, profile, captured), {}
    scan = scan_f3(frame, reader, config.f3_geometry, captured.captured_at)
    state = F3State.CLOSED if scan.lines == 0 else None
    return (assemble_f3(scan, state, profile, captured.captured_at, captured.seq, config.f3_format, config.f3_checks),
            scan.texts)


def _plain_f3(config, profile, captured):
    return read_f3(captured.frame, profile, captured_at=captured.captured_at, font=config.font,
                   format=config.f3_format, geometry=config.f3_geometry, checks=config.f3_checks,
                   style=config.f3_style, seq=captured.seq)


def read_screen(config: ReaderConfig, profile: ClientProfile, first: CapturedFrame, last: CapturedFrame, *,
                session_prefix: str, memory: Memory | None = None) -> ScreenRead:
    """Assemble une ``ScreenRead`` depuis une rafale de deux trames. Ne lève que pour des paramètres invalides ;
    toute lecture douteuse devient un champ inconnu et un ``Problem``."""
    if (not isinstance(config, ReaderConfig) or not isinstance(profile, ClientProfile)
            or not isinstance(first, CapturedFrame) or not isinstance(last, CapturedFrame)
            or not isinstance(session_prefix, str) or not session_prefix):
        raise Uncertain("Lecture d'écran : paramètres invalides.")
    memory = memory or Memory()
    problems = []

    # -- rafale : deux trames distinctes, de la même fenêtre -------------------------------------------
    burst_ok = (first.seq < last.seq and first.captured_at < last.captured_at
                and first.window.same_window(last.window) and not last.window.minimized
                and (last.frame.width, last.frame.height) == last.window.size
                and (first.frame.width, first.frame.height) == (last.frame.width, last.frame.height))
    if not burst_ok:
        problems.append(Problem("inconsistent", "frames", "rafale : trames non distinctes, fenêtre ou taille modifiée"))
    if profile.resolution != last.window.size:
        problems.append(Problem("inconsistent", "profile.resolution",
                                "le profil client a été calculé pour une autre taille de fenêtre"))
    scale = profile.gui_scale.value if profile.gui_scale.ok else None

    # -- lectures --------------------------------------------------------------------------------------
    cache = (_LineCache(config.font, scale, style=config.f3_style) if scale is not None else None)
    f3_first, _ = read_f3_cached(config, profile, first, cache)
    f3_last, last_texts = read_f3_cached(config, profile, last, cache)
    shallow = read_interface(first.frame, profile, captured_at=first.captured_at, cursor=first.cursor,
                             style=config.menu_style, templates=config.templates, contents=False)
    deep = read_interface(last.frame, profile, captured_at=last.captured_at, cursor=last.cursor, font=config.font,
                          style=config.menu_style, icons=config.icons, templates=config.templates)
    problems.extend(f3_last.problems)
    problems.extend(deep.problems)

    interface_field, menu = deep.interface, deep.menu
    kind = interface_field.value if interface_field.ok else None
    first_kind = shallow.interface.value if shallow.interface.ok else None
    if first_kind != kind or (shallow.menu and shallow.menu.fingerprint) != (menu.fingerprint if menu else None):
        problems.append(Problem("inconsistent", "interface", "l'interface a changé pendant la rafale"))

    # -- menu de conteneur accepté ? (Q10, avant d'exposer les cases) -----------------------------------
    if kind is Interface.CHEST and menu is not None:
        accepted, motif = menu_acceptance(menu, profile, config.policy)
        if not accepted:
            problems.append(Problem(str(motif), "menu.title",
                                    "géométrie de conteneur sans titre standard ni liste blanche : aucune action"))
            interface_field = Field.valid(Interface.UNKNOWN, Source.SCREEN, 0.5, last.captured_at,
                                          f"menu de conteneur non accepté ({motif})")
            kind, menu = Interface.UNKNOWN, None

    # -- monde : F3, immobilité, barre rapide, phase ---------------------------------------------------
    stationary = stationary_field(f3_first, f3_last, first, last)
    hud = None
    if kind is Interface.WORLD and scale is not None:
        hud = read_hud(last.frame, scale, captured_at=last.captured_at, style=config.hud)
        problems.extend(hud.problems)
    partner = NOT_READ
    if f3_last.target_type.ok and f3_last.target_type.value == "chest" and f3_last.target_block.ok \
            and f3_last.target_block.value is not None and scale is not None:
        partner = chest_partner(last_texts, config.f3_format, config.chest_state, f3_last.target_block.value,
                                last.captured_at)
    phase, day_tick = config.phase(first, last)

    position = f3_last.position.value if f3_last.position.ok else None
    dimension = f3_last.dimension.value if f3_last.dimension.ok else None
    current = LastSeen(last.seq, last.captured_at, position, dimension, profile.fingerprint,
                       (last.window.pid, last.window.hwnd))
    reason = _epoch_break(memory, current, config.max_speed)
    if reason is not None:
        memory = Memory(epoch=memory.epoch + 1)
        problems.append(Problem("session_epoch", "session", reason))

    # -- état dérivé : mains vides et identité du coffre en menu ----------------------------------------
    hands, memory_out = _hands_and_chest(config, memory, kind, menu, hud, f3_last, stationary, partner, position,
                                         dimension, first, last, problems)
    menu = memory_out["menu"]
    memory = dataclasses.replace(memory_out["memory"], last=current)

    world = WorldReading(position=f3_last.position, yaw=f3_last.yaw, pitch=f3_last.pitch,
                         dimension=f3_last.dimension, target_block=f3_last.target_block,
                         target_type=f3_last.target_type, stationary=stationary, empty_hands=hands, phase=phase,
                         day_tick=day_tick, target_chest_partner=partner)
    observation = ScreenObservation(
        session_id=f"{session_prefix}-{memory.epoch}", seq=last.seq, captured_at=first.captured_at,
        window=last.window, profile_fingerprint=profile.fingerprint, world=world, menu=menu,
        problems=_unique(problems), interface=interface_field)

    parking = deep.parking_point
    want_parking = scale is not None and kind is Interface.CHEST and needs_parking(deep, last.cursor, scale)
    if want_parking:
        observation = dataclasses.replace(observation, problems=_unique(
            [*observation.problems, Problem("cursor_not_parked", "menu.slots",
                                            "cases inconnues sous le curseur : garer le curseur et relire")]))
    return ScreenRead(observation, deep, f3_last, hud, memory, last.cursor, want_parking, parking, reason,
                      observation.problems)


def _unique(problems):
    seen, result = set(), []
    for problem in problems:
        if problem not in seen:
            seen.add(problem)
            result.append(problem)
    return tuple(result)


def _hands_and_chest(config, memory, kind, menu, hud, f3, stationary, partner, position, dimension, first, last,
                     problems):
    """Mains vides, identité du coffre ouvert et mémoire mise à jour (fonction interne de ``read_screen``)."""
    at = last.captured_at
    still = stationary.ok and stationary.value is True
    # Vue de jeu : la lecture directe fait foi et renouvelle la mémoire ; le menu précédent est clos.
    if kind is Interface.WORLD:
        hands = hud.empty_hands if hud is not None else Field.unknown(Quality.UNREADABLE, at, "barre rapide non lue")
        world = None
        if (still and position is not None and dimension is not None and f3.target_type.ok
                and f3.target_type.value == "chest" and f3.target_block.ok and f3.target_block.value is not None
                and partner.ok):
            world = WorldMemory(first.captured_at, tuple(position), dimension, tuple(f3.target_block.value),
                                None if partner.value is None else tuple(partner.value))
        carried = (hands.value, at) if hands.ok else None
        return hands, {"menu": None, "memory": dataclasses.replace(memory, world=world, menu=None, hands=carried)}
    if kind is None or kind is Interface.UNKNOWN or menu is None:
        # Interface inconnue ou sans menu : rien n'est dérivé, la mémoire du menu est conservée telle quelle.
        gone = Field.unknown(Quality.MASKED, at, "mains non lisibles hors de la vue de jeu")
        return gone, {"menu": menu, "memory": memory}
    # Menu : identité conservée tant que l'empreinte, la position et la dimension sont celles de l'ouverture.
    kept = memory.menu
    problem = None
    if kept is not None and kept.fingerprint == menu.fingerprint:
        if position is None or dimension is None:
            kept = None  # F3 illisible : rien ne prouve que rien n'a bougé ; les champs mondes refuseront déjà
        elif kept.position != tuple(position) or kept.dimension != dimension:
            problem = Problem("inconsistent", "menu.open_chest",
                              "position ou dimension modifiée pendant l'ouverture du menu")
            kept = None
        world = memory.world
    else:
        kept, world = None, memory.world
    if kept is None and problem is None and position is not None and dimension is not None:
        recent = memory.hands is not None and 0 <= first.captured_at - memory.hands[1] <= config.max_open_gap
        opened = None
        if kind is Interface.CHEST and world is not None and still and world.position == tuple(position) \
                and world.dimension == dimension and 0 <= first.captured_at - world.captured_at <= config.max_open_gap:
            opened = (world.block, world.partner)
        kept = MenuMemory(menu.fingerprint, tuple(position), dimension, opened[0] if opened else None,
                          opened[1] if opened else None, memory.hands[0] if recent else None)
        world = None  # consommée : elle ne peut servir qu'à un seul menu
    if problem is not None:
        problems.append(problem)
    if kept is None:
        gone = Field.unknown(Quality.MASKED, at, "mains non connues : aucune vue de jeu avant l'ouverture")
        return gone, {"menu": menu, "memory": dataclasses.replace(memory, menu=None, world=world)}
    if kept.empty_hands is None:
        hands = Field.unknown(Quality.MASKED, at, "mains non connues : aucune vue de jeu récente avant l'ouverture")
    else:
        hands = Field.valid(kept.empty_hands, Source.DERIVED, CARRIED_CONFIDENCE, at,
                            "dernier état lu en vue de jeu, conservé pendant l'ouverture du menu")
    if kind is Interface.CHEST:
        if kept.open_chest is None:
            chest = partner_field = Field.unknown(Quality.MASKED, at, "coffre ouvert non identifié")
        else:
            chest = Field.valid(kept.open_chest, Source.DERIVED, CARRIED_CONFIDENCE, at,
                                "bloc visé en vue de jeu avant l'ouverture, joueur immobile")
            partner_field = Field.valid(kept.partner, Source.DERIVED, CARRIED_CONFIDENCE, at,
                                        "moitié du double coffre visé avant l'ouverture")
        menu = dataclasses.replace(menu, open_chest=chest, open_chest_partner=partner_field)
    return hands, {"menu": menu, "memory": dataclasses.replace(memory, menu=kept, world=world)}


# ---------------------------------------------------------------------------------------------------
# Éléments de la garde du clic (relecture curseur garé)
# ---------------------------------------------------------------------------------------------------

def hovered_confirmation(captured, profile, index, *, style=DEFAULT_MENU_STYLE,
                         templates=DEFAULT_TEMPLATES) -> ClickConfirmation:
    """Confirmation d'une trame **survolée** : celle de ``make_confirmation`` plus la position du curseur."""
    item = make_confirmation(captured, profile, index, style=style, templates=templates)
    return dataclasses.replace(item, cursor_xy=captured.cursor.client_xy)


def parked_confirmation(captured, profile, index, *, style=DEFAULT_MENU_STYLE,
                        templates=DEFAULT_TEMPLATES) -> ClickConfirmation:
    """Confirmation d'une trame de **relecture garée** (curseur hors de la case visée), à intercaler entre deux
    trames survolées : voir ``screen_policy._content_motif``."""
    item = make_confirmation(captured, profile, index, style=style, templates=templates)
    return dataclasses.replace(item, parked=True, cursor_xy=captured.cursor.client_xy)


def click_target_with_parked(hovered: InterfaceReading, parked: InterfaceReading, parked_cursor: CursorState,
                             index) -> ClickTarget:
    """``ClickTarget`` de la case ``index`` : vignette survolée (trame survolée) et vignette de la même case sur
    la **lecture complète curseur garé** dont l'observation est issue (``ScreenRead.interface``).

    ``Uncertain`` si le menu ou la géométrie diffèrent entre les deux lectures, ou si le curseur de la lecture
    garée touchait la case visée (la vignette serait alors une vignette survolée, preuve vide)."""
    target = click_target(hovered, index)
    if (parked.menu is None or hovered.menu is None or parked.layout is None
            or parked.menu.fingerprint != hovered.menu.fingerprint
            or tuple(slot.center for slot in parked.menu.slots) != tuple(slot.center for slot in hovered.menu.slots)):
        raise Uncertain("La lecture garée et la lecture survolée ne décrivent pas le même menu.")
    thumbnail = parked.thumbnails.get(index)
    if thumbnail is None or not parked.layout.verified[index]:
        raise Uncertain("Case non vérifiée sur la lecture garée : aucun clic ne peut la viser.")
    if not isinstance(parked_cursor, CursorState) or not parked_cursor.showing or parked_cursor.client_xy is None \
            or target.cell.contains(parked_cursor.client_xy):
        raise Uncertain("Le curseur de la lecture garée n'était pas hors de la case visée.")
    return dataclasses.replace(target, parked_thumbnail=thumbnail)


__all__ = [
    "ChestStateFormat", "HudReading", "HudStyle", "Memory", "PhaseSource", "ReaderConfig", "ScreenRead",
    "chest_partner", "click_target_with_parked", "hovered_confirmation", "needs_parking", "parked_confirmation",
    "read_hud", "read_screen", "stationary_field", "unknown_phase",
]
