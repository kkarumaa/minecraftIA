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
  et que le joueur n'a pas bougé. Dans un coffre, la main principale est recoupée avec la case choisie de la barre
  du panneau. La main secondaire, masquée, dépend toujours de la dernière preuve en vue de jeu.
  ``target_chest_partner`` se déduit des propriétés du bloc visé affichées par F3
  (``ChestStateFormat``, hypothèse à qualifier) ;
- **continuité** : saut de position impossible, changement de dimension, de profil ou de fenêtre ouvrent une nouvelle
  époque (``Memory.epoch``) donc un nouvel identifiant de session : le moteur impose alors une reconnexion ;
- **phase** : le ciel est comparé à l'estimation issue d'un réveil mis en évidence dans la même session.
  Les actions indépendantes de la phase restent admissibles quand le recoupement est impossible.

Tout ce qui touche la barre rapide (``HudStyle``) et les propriétés du bloc visé est une hypothèse à qualifier sur
1.20.6, remplaçable par configuration.
"""

import dataclasses
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from .screen_contracts import CapturedFrame, CursorState, FrameLike, Rect, frame_ok
from .screen_f3 import (
    DEFAULT_CHECKS,
    DEFAULT_FORMAT,
    DEFAULT_GEOMETRY,
    F3_MAX_BLANK_RUN,
    F3_STYLE,
    F3Checks,
    F3Format,
    F3Geometry,
    F3Reading,
    F3State,
    TargetRow,
    assemble_f3,
    find_target_row,
    read_f3,
    scan_dimmed_f3,
    scan_f3,
)
from .screen_icons import draw_icon
from .screen_layout import DEFAULT_TEMPLATES, color_mask, pixels_of
from .screen_menus import (
    DEFAULT_STYLE as DEFAULT_MENU_STYLE,
)
from .screen_menus import (
    InterfaceReading,
    MenuStyle,
    click_target,
    hotbar_slot_state,
    make_confirmation,
    read_interface,
    slot_touches_cursor,
)
from .screen_observation import (
    BLOCKING_PROBLEMS,
    NOT_READ,
    Field,
    Interface,
    Problem,
    Quality,
    ScreenObservation,
    Source,
    WorldReading,
)
from .screen_phase import PhaseMemory, PhaseSample, read_phase
from .screen_pixels import spread_exceeds
from .screen_policy import ClickConfirmation, ClickTarget, ScreenPolicy, menu_acceptance
from .screen_profile import ClientProfile
from .screen_text import F3_GROUND, GlyphFont, TemplateGlyphReader, TextStyle
from .screen_vitals import VitalsSprites, read_vitals
from .state import Uncertain

if TYPE_CHECKING:
    from .hotbar import HotbarReading

DERIVED_CONFIDENCE = 0.85  # valeur dérivée de deux trames ou d'une mémoire : jamais 1.0 (réservé au recoupement)
CARRIED_CONFIDENCE = 0.7  # valeur conservée d'une observation précédente (menu ouvert)
FACING_STEPS = ("north", "east", "south", "west")  # sens horaire, vu de dessus (comme Direction.getClockWise)
FACING_VECTORS = {"north": (0, -1), "east": (1, 0), "south": (0, 1), "west": (-1, 0)}  # (dx, dz)


# ---------------------------------------------------------------------------------------------------
# Styles et injection pour la simulation
# ---------------------------------------------------------------------------------------------------

PhaseSource = Callable[[CapturedFrame, CapturedFrame], "tuple[Field, Field]"]
"""Source de valeurs simulées : ``(first, last) -> (phase, day_tick)``."""


@dataclass(frozen=True)
class HudStyle:
    """Barre d'objets et main secondaire, en px d'interface. **Mesuré sur 1.20.6 vanilla, 2026-12-12** (captures
    réelles, échelle 4, zone cliente 1888 x 1104, recoupé avec ``hotbar.png``, ``hotbar_selection.png`` et
    ``hotbar_offhand_left.png`` du client) ; remplaçable, à qualifier pour chaque autre version ou pack de ressources.

    Géométrie vanilla : largeur d'interface ``ceil(largeur / échelle)``, barre de ``width x height`` (182 x 22) à
    ``x = largeur_interface // 2 - 91`` et ``y = hauteur_interface - 22``, case ``n`` à ``pitch * n`` (pas de 20) du
    bord gauche. Rendu mesuré :

    - **repère de la case choisie** (``hotbar_selection.png``, 24 x 23 px, posé à ``(-1, -1)`` de la case) : opaque sur
      son pourtour, sa rangée 0 est du noir pur (``selection_edge``, 24 px) et sa rangée 1 est claire (canaux de
      195 à 255, ``selection_light``) de la colonne 1 à la colonne 21 ; sur une case non choisie, la rangée juste
      au-dessus de la barre est le monde et la première rangée de la barre est noire : ce couple n'existe que sous le
      repère ;
    - **fond d'une case** : translucide (teinte olive ``c`` à l'opacité 186/255, intérieur de 16 x 16 px à
      ``(interior, interior)`` de la case) : le monde y reste visible, assombri. Un canal d'un pixel de case VIDE vaut
      ``(186 x c + 69 x monde) / 255`` : au plus ``empty_max`` (107, 104, 82) quel que soit le monde et, hors du
      pourtour d'un pixel de la case, au moins ``empty_min`` (12, 12, 1). Tout pixel hors de cette bande est un objet
      ou une surcouche. Dans la bande, des contours nets alignés sur les pixels GUI rendent la case ambiguë.
      **Limite** : un objet assez peu contrasté pour se confondre avec le fond peut échapper aux deux contrôles ;
    - **main secondaire** (``hotbar_offhand_left.png``, 29 x 24 px, posé à ``offhand_dx`` de la barre) : dessinée
      SEULEMENT si la main secondaire porte un objet. Colonne 0 du cadre sombre (canaux <= ``offhand_dark``),
      colonne 1 d'un gris neutre (``offhand_gray``), colonne 21 sombre, sur les rangées de l'intérieur ;
    - **texte de F3** : une couleur d'encre de F3 (argument ``ink`` de ``read_hud``) posée à moins de
      ``overlay_margin`` px d'interface d'une case la dit recouverte."""

    width: int = 182
    height: int = 22
    pitch: int = 20
    slots: int = 9
    selection_dx: int = -1
    selection_dy: int = -1
    selection_width: int = 24
    selection_edge: tuple = (0, 0, 0)
    selection_light: int = 195
    interior: int = 3
    interior_size: int = 16
    empty_max: tuple = (107, 104, 82)
    empty_min: tuple = (12, 12, 1)
    offhand_dx: int = -29
    offhand_dark: int = 8
    offhand_gray: tuple = (138, 172)
    offhand_inner: tuple = (86, 100)  # colonne 20 du même sprite, relevée dans le jar 1.20.6
    overlay_margin: int = 8
    texture: object = field(default=None, compare=False, repr=False)  # ``hotbar.png`` du client (22, 182, 4), ou rien

    def __post_init__(self):
        ints = (self.width, self.height, self.pitch, self.slots, self.selection_dx, self.selection_dy,
                self.selection_width, self.selection_light, self.interior, self.interior_size, self.offhand_dx,
                self.offhand_dark, self.overlay_margin)
        if (any(type(v) is not int for v in ints) or self.width < 18 or self.height < 18 or self.pitch < 18
                or self.slots < 1 or self.selection_width < 4 or self.interior < 0 or self.interior_size < 4
                or self.interior + self.interior_size > self.height or self.overlay_margin < 0
                or not (isinstance(self.selection_edge, tuple) and len(self.selection_edge) == 3)
                or not all(isinstance(c, tuple) and len(c) == 3 and all(type(v) is int and 0 <= v <= 255 for v in c)
                           for c in (self.empty_max, self.empty_min))
                or not (isinstance(self.offhand_gray, tuple) and len(self.offhand_gray) == 2
                        and 0 <= self.offhand_gray[0] <= self.offhand_gray[1] <= 255)):
            raise Uncertain("Style de barre rapide invalide.")


@dataclass(frozen=True)
class ChestStateFormat:
    """Propriétés du coffre visé, lignes qui suivent son identifiant dans F3.

    En 1.20.6 vanilla, la moitié ``right`` orientée nord a son partenaire à l'ouest (rotation antihoraire vue de
    dessus). La moitié ``left`` utilise la rotation opposée. ``right_turns_clockwise`` permet d'inverser cette règle
    pour un autre format."""

    facing: re.Pattern = re.compile(r"facing: (?P<value>north|south|east|west)")
    kind: re.Pattern = re.compile(r"type: (?P<value>single|left|right)")
    chest_id: str = "minecraft:chest"
    max_lines: int = 8
    right_turns_clockwise: bool = False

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
    f3_style: TextStyle = F3_STYLE
    menu_style: MenuStyle = DEFAULT_MENU_STYLE
    templates: tuple = DEFAULT_TEMPLATES
    hud: HudStyle = HudStyle()
    chest_state: ChestStateFormat = ChestStateFormat()
    policy: ScreenPolicy = field(default_factory=ScreenPolicy.strict)
    phase: PhaseSource | None = None  # cas simulés ; par défaut le ciel et le compteur sont recoupés
    max_open_gap: float = 5.0  # s entre le dernier regard sur le coffre et l'ouverture de son menu
    max_speed: float = 100.0  # blocs/s : au-delà, saut de position (téléportation) et nouvelle époque
    # Sprites des barres de survie (lot A, docs/monde-survie.md) ; None : santé, faim, air et armure non lus.
    vitals: VitalsSprites | None = None

    def __post_init__(self):
        if (not isinstance(self.font, GlyphFont) or not isinstance(self.policy, ScreenPolicy)
                or self.vitals is not None and not isinstance(self.vitals, VitalsSprites)
                or self.phase is not None and not callable(self.phase)
                or type(self.max_open_gap) not in (int, float) or self.max_open_gap <= 0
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
    confirmed_at: float | None = None  # dernière lecture confirmant ce menu ; expirée au-delà de max_open_gap
    selected: int | None = None  # case choisie de la barre (0..8) lue en vue de jeu ; interne, jamais persistée
    offhand_empty: bool | None = None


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
    hands: tuple | None = None  # (empty_hands, captured_at, case choisie, offhand_empty) de la dernière vue de jeu
    last: LastSeen | None = None
    phase: PhaseMemory = PhaseMemory()
    target_row: TargetRow | None = None  # rangée de la ligne du bloc visé, de la dernière lecture qui la montrait


# ---------------------------------------------------------------------------------------------------
# Barre rapide
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class HudReading:
    empty_hands: Field
    selected: Field  # indice de la case choisie (0..8)
    problems: tuple = ()
    offhand_empty: bool | None = None


def _hud_unknown(captured_at, why, quality=Quality.UNREADABLE):
    gone = Field.unknown(quality, captured_at, why)
    return HudReading(gone, gone, (Problem(quality.value, "empty_hands", why),))


INK_REACH = 32  # px autour de la fenêtre


def _ink_near(pixels, x0, x1, y0, y1, ink, hole=None):
    """Vrai si une couleur d'``ink`` apparaît dans la fenêtre (px, bornes hautes exclues), sauf dans ``hole``
    ``(x0, x1, y0, y1)`` : le texte de F3 posé sur ou contre une case la recouvre.

    Le monde peut avoir la même couleur (la neige, vue en jeu) : F3 dessine chaque ligne sur un fond assombri, donc
    une tache d'encre qui touche un pixel plus clair que ce fond (``F3_GROUND``) n'est pas du texte."""
    if not ink:
        return False
    x0, y0 = max(x0, 0), max(y0, 0)
    window = pixels[y0:y1, x0:x1]
    mask = np.zeros(window.shape[:2], dtype=bool)
    for color in ink:
        mask |= color_mask(window, color)
    if hole is not None:
        hx0, hx1, hy0, hy1 = hole
        mask[max(hy0 - y0, 0):max(hy1 - y0, 0), max(hx0 - x0, 0):max(hx1 - x0, 0)] = False
    if not mask.any():
        return False
    # Fenêtre élargie : la tache peut continuer, et montrer son fond, hors de la première.
    left, top = min(x0, INK_REACH), min(y0, INK_REACH)
    around = pixels[y0 - top:y1 + INK_REACH, x0 - left:x1 + INK_REACH]
    drawn = np.zeros(around.shape[:2], dtype=bool)
    for color in ink:
        drawn |= color_mask(around, color)
    world = ~drawn & (around.max(axis=2) > F3_GROUND)
    while True:
        grown = world.copy()
        grown[1:] |= world[:-1]
        grown[:-1] |= world[1:]
        grown[:, 1:] |= world[:, :-1]
        grown[:, :-1] |= world[:, 1:]
        grown = world | (grown & drawn)
        if (grown == world).all():
            break
        world = grown
    height, width = mask.shape
    return bool((mask & ~world[top:top + height, left:left + width]).any())


def _selected_slots(pixels, left, top, scale, style):
    """Indices des cases dont le repère de sélection est retrouvé (rangée 0 noire, rangée 1 claire)."""
    found = []
    for index in range(style.slots):
        x = left + (style.pitch * index + style.selection_dx) * scale
        edge = pixels[top + style.selection_dy * scale:top + (style.selection_dy + 1) * scale,
                      x:x + style.selection_width * scale]
        light = pixels[top:top + scale, x + scale:x + (style.selection_width - 2) * scale]
        if bool(color_mask(edge, style.selection_edge).all()) and bool((light >= style.selection_light).all()):
            found.append(index)
    return found


def _has_aligned_edges(core, scale):
    """Repère des contours contrastés entre pixels GUI opaques, également possibles dans le fond du monde."""
    rows, columns = core.shape[0] // scale, core.shape[1] // scale
    blocks = core.reshape(rows, scale, columns, scale, 3)
    colors = blocks[:, 0, :, 0, :]
    flat = (blocks == colors[:, None, :, None, :]).all(axis=(1, 3, 4))
    colors = colors.astype(np.int16)
    # Sur cinq vues 1.20.6 à l'échelle 4 (trois vides, deux avec l'objet sombre), un écart de 16
    # séparait ces échantillons. On exige au moins deux transitions par axe pour ignorer un bord isolé. Le grain du fond
    # (``hotbar.png``) atteint 19 : une neige unie peut rendre une case vide ambiguë. ``_against_texture`` l'évite.
    contrast = 16
    across_columns = np.abs(np.diff(colors, axis=1)).max(axis=2)
    across_rows = np.abs(np.diff(colors, axis=0)).max(axis=2)
    horizontal = (across_columns >= contrast) & flat[:, 1:] & flat[:, :-1]
    vertical = (across_rows >= contrast) & flat[1:, :] & flat[:-1, :]
    return bool(horizontal.sum() >= 2 and vertical.sum() >= 2)


def _against_texture(core, scale, texture, column, row):
    """``(texels impossibles, contours)`` d'une case comparée à la texture de la barre, ou ``None`` sans texture
    utilisable. Une case vide vaut ``opacité x texture + reste x monde`` : au-delà de l'apport du monde, un texel
    est un objet. Le grain de la texture, retiré, ne compte plus comme un contour.

    Mesuré (1.20.6, échelle 4, neige et ciel) : 0 texel et 0 contour sur 9 vues vides, 7 à 180 texels sur 22 objets
    sombres. **Limite** : un bloc de verre teinté peut encore passer pour une case vide."""
    rows, columns = core.shape[0] // scale, core.shape[1] // scale
    if getattr(texture, "shape", None) != (22, 182, 4):
        return None
    sprite = texture[row:row + rows, column:column + columns].astype(np.float64)
    alpha = sprite[..., 3:]
    blocks = core.reshape(rows, scale, columns, scale, 3).astype(np.float64)
    ground = alpha * sprite[..., :3] / 255
    low, high = blocks.min(axis=(1, 3)) - ground, blocks.max(axis=(1, 3)) - ground
    outside = ((low < -2) | (high > 255 - alpha + 2)).any(axis=2)
    flat = (blocks == blocks[:, :1, :, :1]).all(axis=(1, 3, 4))
    across = (np.abs(np.diff(low, axis=1)).max(axis=2) >= 12) & flat[:, 1:] & flat[:, :-1]
    down = (np.abs(np.diff(low, axis=0)).max(axis=2) >= 12) & flat[1:] & flat[:-1]
    return int(outside.sum()), bool(across.sum() >= 2 and down.sum() >= 2)


def _main_hand(pixels, left, top, scale, style, index, ink):
    """``'empty'``, ``'occupied'`` ou ``None`` (case recouverte ou ambiguë) pour la case choisie."""
    x0 = left + style.pitch * index * scale
    a, b = style.interior * scale, (style.interior + style.interior_size) * scale
    inner = pixels[top + a:top + b, x0 + a:x0 + b]
    core = pixels[top + a + scale:top + b - scale, x0 + a + scale:x0 + b - scale]  # sans le pourtour d'un pixel
    off_band = (bool((inner > np.array(style.empty_max, dtype=np.uint8)).any())
                or bool((core < np.array(style.empty_min, dtype=np.uint8)).any()))
    margin = style.overlay_margin * scale
    covered = _ink_near(pixels, x0 - margin, x0 + style.pitch * scale + margin, top - scale, top + style.height * scale,
                        ink, hole=(x0 + a, x0 + b, top + a, top + b))
    if covered:
        return None
    if off_band:
        return "occupied"
    compared = _against_texture(core, scale, style.texture, style.pitch * index + style.interior + 1,
                                style.interior + 1)
    if compared is not None and compared[0] >= 3:
        return "occupied"
    if scale == 1 or (_has_aligned_edges(core, scale) if compared is None else compared[1]):
        return None  # à 1×, aucun agrandissement du sprite à distinguer du fond
    return "empty"


def _off_hand(pixels, left, top, scale, style, ink):
    """``'occupied'`` (cadre de la main secondaire retrouvé), ``'empty'`` (aucun cadre et fenêtre libre) ou ``None``.

    Le jeu ne dessine le cadre que si la main secondaire porte un objet : son absence ne prouve une main vide que si
    rien ne peut le cacher (aucun texte de F3 à proximité) et si aucun pixel sombre ne pourrait être un bord."""
    x = left + style.offhand_dx * scale
    a, b = style.interior * scale, (style.interior + style.interior_size) * scale
    columns = {c: pixels[top + a:top + b, x + c * scale:x + (c + 1) * scale] for c in (0, 1, 21)}
    dark = (style.offhand_dark,) * 3
    lo, hi = style.offhand_gray
    frame = (bool((columns[0] <= dark).all()) and bool((columns[21] <= dark).all())
             and bool(((columns[1] >= lo) & (columns[1] <= hi)).all())
             and bool((np.ptp(columns[1].astype(np.int16), axis=2) <= 1).all()))
    if frame:
        return "occupied"
    # Un cadre, opaque, montrerait sur chaque rangée un bord noir contre sa colonne grise, à gauche (0 et 1) ou à droite
    # (21 et 20). Une seule rangée ainsi faite : cadre peut-être à demi caché, indécidable. Aucune : pas de cadre, même
    # dans un monde très sombre ou devant de la neige grise (vus en jeu).
    columns[20] = pixels[top + a:top + b, x + 20 * scale:x + 21 * scale]
    for edge, inner, (low, high) in ((0, 1, (lo, hi)), (21, 20, style.offhand_inner)):
        gray = ((columns[inner] >= low) & (columns[inner] <= high)).all(axis=2)
        gray &= np.ptp(columns[inner].astype(np.int16), axis=2) <= 1
        if (gray.all(axis=1) & (columns[edge] <= dark).all(axis=(1, 2))).any():
            return None
    margin = style.overlay_margin * scale
    if _ink_near(pixels, x - margin, x + 22 * scale + margin, top - scale, top + style.height * scale, ink):
        return None
    return "empty"


def read_hud(frame, scale, *, captured_at, style: HudStyle = HudStyle(), ink=()) -> HudReading:
    """Mains vides : case choisie de la barre d'objets et main secondaire, lues sur une vue de jeu (rendu mesuré :
    ``HudStyle``). ``ink`` : couleurs du texte de F3, qui recouvre la barre quand il descend jusqu'à elle.

    La case choisie est celle dont le repère de sélection est retrouvé (une seule, sinon illisible). Teste la bande
    de couleurs du fond assombri, puis les contours alignés sur la grille GUI quand la couleur seule ne tranche pas.
    La main secondaire est vide si son cadre, que le jeu ne dessine que pour un objet, est absent. Un recouvrement
    (texte de F3 à proximité), des contours ambigus ou l'absence de grille exploitable empêchent de conclure au vide."""
    if not frame_ok(frame) or type(scale) is not int or scale < 1:
        return _hud_unknown(captured_at, "trame ou échelle invalide")
    pixels = pixels_of(frame)
    gui_width, gui_height = -(-frame.width // scale), -(-frame.height // scale)  # arrondis en haut comme le jeu
    left = (gui_width // 2 - style.width // 2) * scale
    top = (gui_height - style.height) * scale
    reach = style.interior + style.interior_size
    margin = style.overlay_margin * scale
    first = left + min(style.offhand_dx, style.selection_dx) * scale - margin
    last_slot = style.pitch * (style.slots - 1) + max(reach, style.selection_width + style.selection_dx)
    last = left + max(last_slot, style.offhand_dx + 22) * scale
    if (first < 0 or last > frame.width or top + style.selection_dy * scale < 0 or top + reach * scale > frame.height):
        return _hud_unknown(captured_at, "barre d'objets hors de la trame")
    found = _selected_slots(pixels, left, top, scale, style)
    if len(found) != 1:
        return _hud_unknown(captured_at, f"{len(found)} repères de sélection retrouvés : case choisie non établie")
    index = found[0]
    selected_field = Field.valid(index, Source.SCREEN, 0.9, captured_at, "repère de sélection de la barre d'objets")
    ink = tuple(ink)
    main = _main_hand(pixels, left, top, scale, style, index, ink)
    off = _off_hand(pixels, left, top, scale, style, ink)
    offhand_empty = None if off is None else off == "empty"
    if main == "occupied":
        why = "case choisie occupée"
    elif off == "occupied":
        why = "main secondaire occupée"
    elif main == "empty" and off == "empty":
        empty = Field.valid(True, Source.DERIVED, DERIVED_CONFIDENCE, captured_at,
                            "case choisie et main secondaire vides (aucun cadre de main secondaire)")
        return HudReading(empty, selected_field, offhand_empty=offhand_empty)
    else:
        what = "case choisie" if main is None else "main secondaire"
        unknown = _hud_unknown(captured_at, f"{what} recouverte ou indécidable : jamais prise pour vide")
        return dataclasses.replace(unknown, selected=selected_field, offhand_empty=offhand_empty)
    empty = Field.valid(False, Source.DERIVED, DERIVED_CONFIDENCE, captured_at, why)
    return HudReading(empty, selected_field, offhand_empty=offhand_empty)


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
    return any(slot_touches_cursor(rect, reach, scale) for rect in layout.slots)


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
    # Preuve visuelle interne : coffre et menu du joueur.
    reference: FrameLike | None = field(default=None, repr=False, compare=False)
    hotbar: "HotbarReading | None" = None  # lecture des neuf cases en vue de jeu ; None ailleurs (lot B)
    # Dessins d'objet (``(objet, IconDrawing)``) des cases d'un menu identifiées valablement dans cette lecture, que
    # l'observateur enregistre dans la calibration (lecture de la barre en vue de jeu) ; vide hors menu.
    drawings: tuple = field(default_factory=tuple, repr=False, compare=False)


class _LineCache(TemplateGlyphReader):
    """Lecteur de gabarits qui mémorise les lignes déjà décodées (clé : région + empreinte des pixels).

    Les deux trames d'une rafale et le balayage des propriétés du coffre relisent presque les mêmes lignes de F3 : sans
    cette mémoire, trois balayages complets coûtent ~200 ms à 1920x1080. Une ligne de même empreinte donne exactement
    la même lecture, seul l'horodatage change ; la mémoire ne vit que le temps d'une ``read_screen``. L'empreinte est
    ``TemplateGlyphReader.signature`` (couleurs de glyphe seules : le fond translucide de F3 change avec le monde
    derrière lui sans changer la lecture), sinon les octets des pixels de la région."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._lines = {}

    def read_aligned(self, frame, rect, *, captured_at, alphabet=None):
        if not frame_ok(frame) or not isinstance(rect, Rect) or not rect.within(frame.width, frame.height):
            return super().read_aligned(frame, rect, captured_at=captured_at, alphabet=alphabet)
        signature = self.signature(frame, rect)
        if signature is not None:
            key = ("signature", alphabet, signature)
            cached = self._lines.get(key)
            if cached is not None:
                return dataclasses.replace(cached, captured_at=captured_at)
            result = super().read_aligned(frame, rect, captured_at=captured_at, alphabet=alphabet)
            self._lines[key] = result
            return result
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


def read_f3_cached(config, profile, captured, reader, panel=None, target_row=None):
    """Lecture avec le cache de la rafale, éventuellement derrière un panneau de coffre vérifié."""
    frame = captured.frame
    if reader is None or not frame_ok(frame):
        return _plain_f3(config, profile, captured), {}, False
    scan = scan_f3(frame, reader, config.f3_geometry, captured.captured_at)
    normal_header = config.f3_format.version.fullmatch(scan.texts.get(("left", 0), ""))
    if panel is not None and config.f3_style == F3_STYLE and normal_header is None:
        dim = scan_dimmed_f3(frame, reader, config.f3_geometry, captured.captured_at, panel, config.f3_format, profile)
        if dim.lines:
            scan = dim
    state = F3State.CLOSED if scan.lines == 0 else None
    return (assemble_f3(scan, state, profile, captured.captured_at, captured.seq, config.f3_format, config.f3_checks,
                        target_row), scan.texts, scan.dimmed)


def _chest_panel(reading):
    if reading.layout is not None and reading.layout.kind is Interface.CHEST:
        return reading.layout.region("gui")
    return None


def _plain_f3(config, profile, captured):
    return read_f3(captured.frame, profile, captured_at=captured.captured_at, font=config.font,
                   format=config.f3_format, geometry=config.f3_geometry, checks=config.f3_checks,
                   style=config.f3_style, seq=captured.seq)


def is_blank_frame(frame, spread=6):
    """Vrai si la trame est noire ou quasi uniforme (écart max par canal <= ``spread``) : aucun contenu à lire."""
    return not spread_exceeds(pixels_of(frame), spread)


def read_screen(config: ReaderConfig, profile: ClientProfile, first: CapturedFrame, last: CapturedFrame, *,
                session_prefix: str, memory: Memory | None = None, post_place_slot: int | None = None) -> ScreenRead:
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
    cache = (_LineCache(config.font, scale, style=config.f3_style, max_blank_run=F3_MAX_BLANK_RUN)
             if scale is not None else None)
    shallow = read_interface(first.frame, profile, captured_at=first.captured_at, cursor=first.cursor,
                             style=config.menu_style, templates=config.templates, contents=False)
    deep = read_interface(last.frame, profile, captured_at=last.captured_at, cursor=last.cursor, font=config.font,
                          style=config.menu_style, icons=config.icons, templates=config.templates)
    f3_first, first_texts, first_dimmed = read_f3_cached(config, profile, first, cache, _chest_panel(shallow),
                                                         memory.target_row)
    f3_last, last_texts, last_dimmed = read_f3_cached(config, profile, last, cache, _chest_panel(deep),
                                                      memory.target_row)
    target_row = None if last_dimmed or scale is None else find_target_row(last_texts, last.window.size, scale,
                                                                        config.f3_format)
    target_row = target_row or memory.target_row
    problems.extend(f3_last.problems)
    problems.extend(deep.problems)

    interface_field, menu = deep.interface, deep.menu
    kind = interface_field.value if interface_field.ok else None
    first_kind = shallow.interface.value if shallow.interface.ok else None
    same_interface = (first_kind == kind
                      and (shallow.menu and shallow.menu.fingerprint) == (menu and menu.fingerprint))
    if not same_interface:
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

    # -- trame vide (chargement, fondu, fenêtre non rendue) : jamais une vue de jeu -----------------------
    blank = is_blank_frame(last.frame)
    if blank and f3_last.state is F3State.CLOSED:
        f3_last = dataclasses.replace(f3_last, state=F3State.UNKNOWN)  # rien à l'écran : « fermé » non concluant
    if blank and kind is not Interface.UNKNOWN:
        problems.append(Problem("blank_frame", "interface",
                                "trame noire ou uniforme (chargement, transition, fenêtre non rendue) : "
                                "interface non établie"))
        interface_field = Field.valid(Interface.UNKNOWN, Source.SCREEN, 0.5, last.captured_at,
                                      "trame noire ou uniforme : interface non établie")
        kind, menu = Interface.UNKNOWN, None

    # -- monde : F3, immobilité, barre rapide, phase ---------------------------------------------------
    stationary = stationary_field(f3_first, f3_last, first, last)
    hud = hotbar = vitals = None
    if kind is Interface.WORLD and scale is not None:
        if config.vitals is not None and len(config.vitals):
            # Barres de survie (lot A) : lecture additive, ses problèmes restent dans ``vitals`` (jamais bloquants,
            # aucun autre champ modifié) ; une erreur inattendue la rend simplement absente.
            try:
                vitals = read_vitals(last.frame, scale, captured_at=last.captured_at, sprites=config.vitals,
                                     ink=(config.f3_style.color,))
            except (Uncertain, ValueError):
                vitals = None
        hud = read_hud(last.frame, scale, captured_at=last.captured_at, style=config.hud,
                       ink=(config.f3_style.color,))
        problems.extend(hud.problems)
        from .hotbar import read_hotbar  # import local : hotbar réutilise les aides de ce module
        hotbar = read_hotbar(last.frame, scale, captured_at=last.captured_at, style=config.hud, icons=config.icons,
                             ink=(config.f3_style.color,), font=config.font, menu_style=config.menu_style)
        if f3_last.state is F3State.CLOSED and not hud.selected.ok:
            # « Fermé » n'est concluant qu'avec un indice positif de la vue de jeu (barre d'objets retrouvée) :
            # sinon (HUD masqué par F1, trame sombre, barre recouverte) l'absence de texte ne prouve rien.
            problems.append(Problem("masked", "f3", "F3 fermé non concluant : barre d'objets non retrouvée"))
            f3_last = dataclasses.replace(f3_last, state=F3State.UNKNOWN)
    partner = _f3_partner(config, f3_last, last_texts)
    position = f3_last.position.value if f3_last.position.ok else None
    dimension = f3_last.dimension.value if f3_last.dimension.ok else None
    current = LastSeen(last.seq, last.captured_at, position, dimension, profile.fingerprint,
                       (last.window.pid, last.window.hwnd))
    reason = _epoch_break(memory, current, config.max_speed)
    if reason is not None:
        memory = Memory(epoch=memory.epoch + 1)
        problems.append(Problem("session_epoch", "session", reason))

    # -- état dérivé : mains vides et identité du coffre en menu ----------------------------------------
    masked_chest = (post_place_slot is not None and kind is Interface.UNKNOWN and burst_ok and same_interface
                    and not blank and reason is None and profile.resolution == last.window.size
                    and _masked_chest_continues(config, memory.menu, post_place_slot, first, last, deep,
                                                f3_first, f3_last, stationary, problems))
    if not burst_ok or not same_interface or profile.resolution != last.window.size or kind is Interface.UNKNOWN:
        hands = Field.unknown(Quality.MASKED, last.captured_at, "contexte de lecture non confirmé")
        if not masked_chest:
            memory = dataclasses.replace(memory, world=None, menu=None, hands=None)
    else:
        dim_chest = None
        if kind is Interface.CHEST and (first_dimmed or last_dimmed):
            dim_chest = _dim_chest_evidence(config, first, last, deep, f3_first, f3_last, first_texts, partner,
                                            stationary) if first_dimmed and last_dimmed else False
            if not dim_chest:
                memory = dataclasses.replace(memory, world=None, menu=None, hands=None)
        hands, memory_out = _hands_and_chest(config, memory, kind, menu, hud, f3_last, stationary, partner, position,
                                             dimension, first, last, problems, dim_chest=dim_chest)
        menu, memory = memory_out["menu"], memory_out["memory"]
    memory = dataclasses.replace(memory, last=current, target_row=target_row)

    session_id = f"{session_prefix}-{memory.epoch}"
    if config.phase is None:
        phase, day_tick, phase_memory = read_phase(
            memory.phase, _phase_sample(first, first_kind, f3_first, shallow.interface.evidence),
            _phase_sample(last, kind, f3_last, interface_field.evidence),
            context=(session_id, profile.fingerprint, dimension),
            valid=not any(problem.code in BLOCKING_PROBLEMS for problem in problems))
        memory = dataclasses.replace(memory, phase=phase_memory)
    else:
        phase, day_tick = config.phase(first, last)

    world = WorldReading(position=f3_last.position, yaw=f3_last.yaw, pitch=f3_last.pitch,
                         dimension=f3_last.dimension, target_block=f3_last.target_block,
                         target_type=f3_last.target_type, stationary=stationary, empty_hands=hands, phase=phase,
                         day_tick=day_tick, target_chest_partner=partner, hotbar=hotbar, vitals=vitals)
    observation = ScreenObservation(
        session_id=session_id, seq=last.seq, captured_at=first.captured_at,
        window=last.window, profile_fingerprint=profile.fingerprint, world=world, menu=menu,
        problems=_unique(problems), interface=interface_field)

    parking = deep.parking_point
    want_parking = scale is not None and kind is Interface.CHEST and needs_parking(deep, last.cursor, scale)
    if want_parking:
        observation = dataclasses.replace(observation, problems=_unique(
            [*observation.problems, Problem("cursor_not_parked", "menu.slots",
                                            "cases inconnues sous le curseur : garer le curseur et relire")]))
    drawings = (_menu_drawings(config, deep, last.frame) if burst_ok and same_interface and not blank
                and profile.resolution == last.window.size and reason is None else ())
    return ScreenRead(observation, deep, f3_last, hud, memory, last.cursor, want_parking, parking, reason,
                      observation.problems,
                      last.frame if kind in (Interface.CHEST, Interface.INVENTORY) or masked_chest else None,
                      hotbar, drawings)


def _menu_drawings(config, deep, frame):
    """``(objet, IconDrawing)`` de chaque case d'un menu lue avec un objet identifié, curseur vide (aucun objet porté
    ni recouvrement), cadre de la case vérifié. Pure : l'enregistrement est fait par l'observateur. Aucun dessin sans
    lecteur d'icônes à calibration."""
    geometry = getattr(config.icons, "geometry", None)
    menu, layout = deep.menu, deep.layout
    if (geometry is None or menu is None or layout is None or not hasattr(config.icons, "with_calibration")
            or not menu.cursor_empty.ok or menu.cursor_empty.value is not True or layout.scale != geometry.scale):
        return ()
    found = []
    for slot in menu.slots:
        if (not slot.item.ok or slot.item.value is None or not 0 <= slot.index < len(layout.slots)
                or not layout.verified[slot.index]):
            continue
        cell = layout.slots[slot.index]
        size = geometry.icon_px
        drawing = draw_icon(frame, Rect(cell.x + layout.scale, cell.y + layout.scale, size, size), geometry)
        if drawing is not None:
            found.append((slot.item.value, drawing))
    return tuple(found)


def _masked_chest_continues(config, known, slot, first, last, deep, f3_first, f3_last, stationary, problems):
    """Conserve une ancre récente le temps de garer après une pose. Le coffre reste publié UNKNOWN."""
    if (known is None or known.open_chest is None or known.confirmed_at is None
            or not 0 <= first.captured_at - known.confirmed_at <= config.max_open_gap
            or first.window.minimized or not first.window.foreground or not last.window.foreground
            or first.window.dpi != last.window.dpi
            or any(p.code in BLOCKING_PROBLEMS for p in problems)
            or not stationary.ok or stationary.value is not True
            or tuple(f3_last.position.value) != known.position
            or not all(f3.dimension.ok and f3.dimension.value == known.dimension for f3 in (f3_first, f3_last))
            or not deep.title_obscured or deep.layout is None or deep.menu is None
            or deep.menu.fingerprint != known.fingerprint or not 0 <= slot < len(deep.layout.slots)):
        return False
    cursor = last.cursor
    return (cursor == first.cursor and cursor.showing and cursor.client_xy is not None
            and deep.layout.slots[slot].contains(cursor.client_xy) and _same_chest_title(config, first, last, deep))


def _phase_sample(capture, kind, f3, note=None):
    bed = f3.target_block.value if f3.target_type.ok and f3.target_type.value == "bed" and f3.target_block.ok else None
    return PhaseSample(capture, kind, f3.dimension.value, f3.position.value, bed, note)


def _f3_partner(config, f3, texts):
    if f3.target_type.ok and f3.target_type.value == "chest" and f3.target_block.ok and f3.target_block.value:
        return chest_partner(texts, config.f3_format, config.chest_state, f3.target_block.value, f3.captured_at)
    return NOT_READ


def _dim_chest_evidence(config, first, last, deep, f3_first, f3_last, first_texts, partner, stationary):
    """Recoupe les deux rendus et renvoie la cible courante, ou False si le lien est incertain."""
    if not stationary.ok or stationary.value is not True:
        return False
    fields = ("dimension", "target_block", "target_type")
    for key in fields:
        a, b = getattr(f3_first, key), getattr(f3_last, key)
        if not (a.ok and b.ok and a.value == b.value):
            return False
    earlier_partner = _f3_partner(config, f3_first, first_texts)
    if not (partner.ok and earlier_partner.ok and partner.value == earlier_partner.value
            and deep.layout.container_size == (27 if partner.value is None else 54)):
        return False
    # La première trame est lue sans contenu. Les pixels de sa bande de titre
    # doivent donc être ceux du titre accepté sur la dernière trame.
    if not _same_chest_title(config, first, last, deep):
        return False
    return (f3_last.target_block.value, partner.value)


def _same_chest_title(config, first, last, deep):
    region = deep.layout.region("title")
    height = TemplateGlyphReader(config.font, deep.layout.scale, style=config.menu_style.title).line_height
    area = np.s_[region.y:region.y + height, region.x:region.right]
    return np.array_equal(pixels_of(first.frame)[area], pixels_of(last.frame)[area])


def _unique(problems):
    seen, result = set(), []
    for problem in problems:
        if problem not in seen:
            seen.add(problem)
            result.append(problem)
    return tuple(result)


def _carried_hands(kept, menu, at):
    """Recoupe la case choisie en vue de jeu avec la barre du coffre et garde la preuve de main secondaire à part."""
    if menu is None:
        if kept.empty_hands is None:
            return Field.unknown(Quality.MASKED, at, "mains non connues en vue de jeu avant l'ouverture")
        return Field.valid(kept.empty_hands, Source.DERIVED, CARRIED_CONFIDENCE, at,
                           "dernier état lu en vue de jeu, conservé pendant l'ouverture du menu")
    state = hotbar_slot_state(menu, kept.selected)
    if state == "occupied" or kept.offhand_empty is False:
        why = ("case choisie de la barre occupée, relue dans le panneau du menu" if state == "occupied" else
               "main secondaire occupée, établie en vue de jeu avant l'ouverture")
        return Field.valid(False, Source.DERIVED, CARRIED_CONFIDENCE, at, why)
    if kept.empty_hands is False:
        return Field.valid(False, Source.DERIVED, CARRIED_CONFIDENCE, at,
                           "dernier état lu en vue de jeu (mains non vides), conservé par prudence")
    if state == "empty" and (kept.offhand_empty is True or kept.empty_hands is True):
        return Field.valid(True, Source.DERIVED, CARRIED_CONFIDENCE, at,
                           "case choisie relue vide dans le panneau ; main secondaire : dernier état lu en vue de jeu")
    if kept.selected is None:
        return Field.unknown(Quality.MASKED, at, "case choisie inconnue : mains vides non confirmées sous le menu")
    if state == "empty":
        return Field.unknown(Quality.MASKED, at, "main secondaire non établie avant l'ouverture du menu")
    return Field.unknown(Quality.UNREADABLE, at, "case choisie de la barre illisible dans le menu "
                                                 "(pile flottante, infobulle ou case non vérifiée) : jamais prise "
                                                 "pour vide")


def _hands_and_chest(config, memory, kind, menu, hud, f3, stationary, partner, position, dimension, first, last,
                     problems, *, dim_chest=None):
    """Mains vides, identité du coffre ouvert et mémoire mise à jour (fonction interne de ``read_screen``)."""
    at = last.captured_at
    still = stationary.ok and stationary.value is True
    # Vue de jeu : la lecture directe fait foi et renouvelle la mémoire ; le menu précédent est clos.
    if kind is Interface.WORLD:
        hands = hud.empty_hands if hud is not None else Field.unknown(Quality.UNREADABLE, at, "barre rapide non lue")
        world = None
        if (still and position is not None and dimension is not None and f3.target_type.ok
                and f3.target_type.value == "chest" and f3.target_block.ok and f3.target_block.value is not None
                and partner.ok and not any(p.code in BLOCKING_PROBLEMS for p in problems)):
            world = WorldMemory(first.captured_at, tuple(position), dimension, tuple(f3.target_block.value),
                                None if partner.value is None else tuple(partner.value))
        selected = hud.selected.value if hud is not None and hud.selected.ok else None
        offhand_empty = hud.offhand_empty if hud is not None else None
        carried = ((hands.value, at, selected, offhand_empty)
                   if hands.ok or selected is not None or offhand_empty is not None else None)
        return hands, {"menu": None, "memory": dataclasses.replace(memory, world=world, menu=None, hands=carried)}
    if kind is None or kind is Interface.UNKNOWN or menu is None:
        # Interface inconnue ou sans menu : rien n'est dérivé et le menu précédent est considéré comme quitté :
        # une réouverture ne reprend ni les mains ni l'identité sans nouvelle visée cohérente.
        gone = Field.unknown(Quality.MASKED, at, "mains non lisibles hors de la vue de jeu")
        return gone, {"menu": menu, "memory": dataclasses.replace(memory, menu=None)}
    # Menu : identité conservée tant que l'empreinte, la position et la dimension sont celles de l'ouverture.
    kept = memory.menu
    problem = None
    if kept is not None and kept.fingerprint == menu.fingerprint:
        gap = None if kept.confirmed_at is None else first.captured_at - kept.confirmed_at
        if gap is None or not 0 <= gap <= config.max_open_gap:
            kept = None  # trou d'observation (ou horloge incohérente) : la mémoire du menu est expirée
        elif position is None or dimension is None:
            kept = None  # F3 illisible : rien ne prouve que rien n'a bougé ; les champs mondes refuseront déjà
        elif kept.position != tuple(position) or kept.dimension != dimension:
            problem = Problem("inconsistent", "menu.open_chest",
                              "position ou dimension modifiée pendant l'ouverture du menu")
            kept = None
        elif not still or dim_chest is not None and dim_chest != (kept.open_chest, kept.partner):
            kept = None
        world = memory.world
    else:
        kept, world = None, memory.world
    if kept is None and problem is None and position is not None and dimension is not None:
        recent = memory.hands is not None and 0 <= first.captured_at - memory.hands[1] <= config.max_open_gap
        opened = None
        if kind is Interface.CHEST and world is not None and still and world.position == tuple(position) \
                and world.dimension == dimension and 0 <= first.captured_at - world.captured_at <= config.max_open_gap \
                and (dim_chest is None or dim_chest == (world.block, world.partner)):
            opened = (world.block, world.partner)
        kept = MenuMemory(menu.fingerprint, tuple(position), dimension, opened[0] if opened else None,
                          opened[1] if opened else None, memory.hands[0] if recent else None, at,
                          memory.hands[2] if recent and len(memory.hands) > 2 else None,
                          memory.hands[3] if recent and len(memory.hands) > 3 else None)
        world = None  # consommée : elle ne peut servir qu'à un seul menu
    if problem is not None:
        problems.append(problem)
    if kept is None:
        gone = Field.unknown(Quality.MASKED, at, "mains non connues : aucune vue de jeu avant l'ouverture")
        return gone, {"menu": menu, "memory": dataclasses.replace(memory, menu=None, world=None)}
    hands = _carried_hands(kept, menu if kind is Interface.CHEST else None, at)
    if kind is Interface.CHEST:
        if kept.open_chest is None:
            chest = partner_field = Field.unknown(Quality.MASKED, at, "coffre ouvert non identifié")
        else:
            chest = Field.valid(kept.open_chest, Source.DERIVED, CARRIED_CONFIDENCE, at,
                                "bloc visé en vue de jeu avant l'ouverture, joueur immobile")
            partner_field = Field.valid(kept.partner, Source.DERIVED, CARRIED_CONFIDENCE, at,
                                        "moitié du double coffre visé avant l'ouverture")
        menu = dataclasses.replace(menu, open_chest=chest, open_chest_partner=partner_field)
    kept = dataclasses.replace(kept, confirmed_at=at)  # lecture confirmée : l'écart repart de zéro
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


def reference_confirmation(read, index) -> ClickConfirmation:
    """Confirmation de la **trame de référence** d'une garde en un passage (10.77) : la trame de la lecture complète
    curseur garé elle-même (``seq`` et ``captured_at`` de l'observation), sans nouvelle capture ni nouvelle lecture.
    Interface, empreinte et centres viennent de l'observation, la vignette de ``read.interface`` ; le curseur est celui
    de la lecture. ``Uncertain`` si la lecture ne porte pas ces éléments."""
    observation, menu = read.observation, read.observation.menu
    thumbnail = read.interface.thumbnails.get(index) if type(index) is int else None
    cursor = read.cursor
    if (menu is None or not observation.interface.ok or not menu.fingerprint or thumbnail is None
            or not cursor.showing or cursor.client_xy is None):
        raise Uncertain("Référence garée : menu, vignette ou curseur de la lecture indisponibles.")
    return ClickConfirmation(seq=observation.seq, captured_at=observation.captured_at, window=observation.window,
                             interface=observation.interface.value, menu_fingerprint=menu.fingerprint,
                             slot_centers=tuple(tuple(slot.center) for slot in menu.slots), thumbnail=thumbnail,
                             parked=True, cursor_xy=tuple(cursor.client_xy), reference=True)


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
    "read_hud", "read_screen", "reference_confirmation", "stationary_field",
]
