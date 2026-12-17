"""Lecture des interfaces ouvertes : type, cases, quantités, curseur (lot L4, sections 2.2 et 6.A2 de
docs/observation-ecran.md).

``read_interface`` part d'une trame et du ``ClientProfile`` (échelle) et produit une ``InterfaceReading`` :

- l'**interface** par sa géométrie d'abord (``screen_layout`` : réseau de cases au pas de 18 x échelle, motif de
  biseau, disposition par type), le **titre** ensuite (gabarits de ``screen_text``), lu mais pas nécessaire à
  l'identification ; titre inconnu ⇒ la décision revient à ``screen_policy.menu_acceptance`` (Q10) ;
- les écrans **sans cases** (pause, mort, chat, lit) par leurs boutons et la barre de saisie, pour que la politique
  les refuse : jamais pris pour un inventaire ;
- un ``MenuReading`` : centres des cases, quantités (chiffres en bas à droite, avec ombre), case vide ou occupée,
  objet porté par le curseur, progression de la flèche du four ;
- les vignettes de case de la garde du clic (``slot_thumbnail``, ``click_target``, ``make_confirmation``).

L'**identification des objets n'est pas ici** (L5) : un ``IconReader`` est injecté, par défaut un lecteur nul qui
rend tout inconnu. Une case occupée dont l'objet est inconnu rend le groupe entier inconnu pour le moteur.

Règles de sûreté (fail-closed) :

- une case dont le cadre n'est pas retrouvé (infobulle, objet porté) est **non vérifiée** : lecture inconnue, jamais
  vide ;
- une case sous le curseur (ou touchée par la zone de l'objet porté) n'est lue que si elle est **vide** : occupée, on
  ne distingue pas son contenu de l'objet porté ni du survol ⇒ inconnue. La lecture complète exige donc un **curseur
  garé** (``InterfaceReading.parking_point``) ; sans curseur lisible, toutes les cases sont inconnues ;
- ``cursor_empty`` exige une zone entièrement lisible de 16 x 16 px GUI. Des pixels étrangers hors case ne prouvent
  une pile portée que si une icône ou une quantité la corrobore ;
- une pile non annotée vaut 1 seulement si aucune quantité n'est visible **et** que la zone ne contient pas les pixels
  d'ombre d'un texte (``MenuStyle.shadow_guard``) ; un pixel d'icône de la couleur du texte sans ombre rend la case
  illisible ;
- géométrie à cases non standard ⇒ ``Interface.UNKNOWN`` ; aucun écran reconnu et curseur visible ou inconnu ⇒
  ``UNKNOWN`` ; ``WORLD`` exige un curseur système masqué (à qualifier).

Toutes les couleurs, tailles et seuils sont des hypothèses à qualifier sur 1.20.6, regroupées dans ``MenuStyle``.
"""

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

import numpy as np

from .screen_contracts import CapturedFrame, CursorState, Rect, WindowIdentity, frame_ok
from .screen_gauges import read_arrow, read_flame
from .screen_layout import (
    DEFAULT_SLOT_STYLE,
    DEFAULT_TEMPLATES,
    MeasuredLayout,
    SlotStyle,
    color_mask,
    measure_layout,
    pixels_of,
)
from .screen_observation import (
    NOT_READ,
    Field,
    Interface,
    MenuReading,
    Problem,
    Quality,
    SlotReading,
    Source,
)
from .screen_policy import ClickConfirmation, ClickTarget
from .screen_profile import ClientProfile
from .screen_text import GlyphFont, TemplateGlyphReader, TextStyle
from .state import Uncertain

GEOMETRY_CONFIDENCE = 0.95  # géométrie et gabarits exacts, non recoupés
SCREEN_CONFIDENCE = 0.9  # écrans sans cases : boutons, barre de saisie
DIGITS = "0123456789"
NEUTRALS = ((0, 0, 0), (1, 1, 1), (2, 2, 2))


# ---------------------------------------------------------------------------------------------------
# Style
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class ButtonStyle:
    """Boutons des écrans sans cases : plage centrale de fond gris, légèrement texturée en vanilla (valeurs 101 à
    123, mode 111). Défauts mesurés sur 1.20.6 vanilla, 2026-12-12 (échelle 4) ; un autre pack n'est pas reconnu
    ⇒ échec sûr.

    Tailles en px GUI : un bouton fait ``min_width`` au moins et entre ``min_height`` et ``max_height`` de haut ;
    ``max_gap`` : hauteur maximale d'un texte qui interrompt la ligne de couleur du bouton ; ``margin`` : bandes
    latérales qui doivent rester unies sur ces lignes."""

    fill: tuple = (111, 111, 111)  # mesuré sur 1.20.6 vanilla, 2026-12-12
    tolerance: int = 16  # mesuré : texture de 101 à 123 autour de 111
    min_width: int = 90  # mesuré : plage unie d'un bouton demi-largeur = 94 px GUI
    min_height: int = 12  # mesuré : plage unie = 15 px GUI (bouton complet 20 avec bordures)
    max_height: int = 22
    max_gap: int = 12
    margin: int = 2

    def __post_init__(self):
        if (not isinstance(self.fill, tuple) or len(self.fill) != 3 or type(self.tolerance) is not int
                or not 0 <= self.tolerance <= 32
                or any(type(v) is not int or v < 1 for v in (self.min_width, self.min_height, self.max_height,
                                                              self.max_gap, self.margin))):
            raise Uncertain("Style de bouton invalide.")


@dataclass(frozen=True)
class ChatStyle:
    """Barre de saisie du chat : fond translucide à ``left`` px GUI des bords gauche et droit, de ``top`` à
    ``bottom`` px GUI du bas. Reconnue par le **rapport d'assombrissement** de l'intérieur sur l'extérieur,
    constant le long des quatre bords (le monde derrière varie : aucune couleur n'est supposée)."""

    left: int = 2
    top: int = 14
    bottom: int = 2
    min_ratio: float = 0.15
    max_ratio: float = 0.85
    spread: float = 0.08
    agree: float = 0.8
    min_samples: int = 40
    min_brightness: int = 90  # somme des canaux à l'extérieur, pour que le rapport soit significatif
    night_brightness: int = 6  # lit de nuit : somme moyenne des canaux extérieurs par pixel (mesuré : 60 à 90)

    def __post_init__(self):
        if (any(type(v) is not int or v < 1 for v in (self.left, self.top, self.bottom, self.min_samples,
                                                      self.min_brightness, self.night_brightness))
                or self.night_brightness > self.min_brightness or self.top <= self.bottom
                or not 0 < self.min_ratio < self.max_ratio < 1 or not 0 < self.spread < 0.5
                or not 0.5 < self.agree <= 1):
            raise Uncertain("Style de barre de chat invalide.")


@dataclass(frozen=True)
class MenuStyle:
    """Couleurs et seuils de lecture, hypothèses à qualifier sur 1.20.6 (jamais figés pour un pack).

    ``count_top`` : haut des chiffres de la quantité depuis le haut du cadre de la case (px GUI), les chiffres étant
    alignés à droite. ``progress_empty``/``progress_full`` : couleurs de la flèche du four vide et remplie.
    ``red_ratio`` : rapport rouge / (vert + bleu)/2 minimal de l'écran de mort. ``clean_colors`` : couleurs
    supplémentaires du fond qui ne sont pas un objet porté."""

    slot: SlotStyle = DEFAULT_SLOT_STYLE
    count: TextStyle = TextStyle(color=(252, 252, 252), shadow=(62, 62, 62))  # mesuré sur 1.20.6 vanilla, 2026-12-12
    title: TextStyle = TextStyle(color=(63, 63, 63), shadow=None, accents=((64, 64, 64),))
    screen_title: TextStyle = TextStyle(color=(252, 252, 252), shadow=(62, 62, 62))  # mesuré, 2026-12-12
    button_text: TextStyle = TextStyle(color=(252, 252, 252), shadow=(62, 62, 62))  # mesuré, 2026-12-12
    buttons: ButtonStyle = ButtonStyle()
    chat: ChatStyle = ChatStyle()
    progress_empty: tuple = (139, 139, 139)
    progress_full: tuple = (255, 255, 255)
    red_ratio: float = 1.5
    count_top: int = 10
    max_digits: int = 3
    shadow_guard: int = 4  # pixels d'ombre sans texte qui rendent « pile non annotée » douteuse ; 0 = désactivé
    clean_colors: tuple = ()
    hover_alpha: int = 128  # voile blanc du survol (opacité /255) : mesuré sur 1.20.6 vanilla, 2026-12-12 (0x80FFFFFF)
    hover_min_changed: float = 0.5  # part minimale de pixels que le voile doit changer pour être décelable

    def __post_init__(self):
        if (not isinstance(self.slot, SlotStyle) or not isinstance(self.count, TextStyle)
                or not isinstance(self.title, TextStyle)
                or not isinstance(self.screen_title, TextStyle) or not isinstance(self.button_text, TextStyle)
                or type(self.count_top) is not int
                or not 0 <= self.count_top <= 17 or type(self.max_digits) is not int
                or not 1 <= self.max_digits <= 4 or type(self.shadow_guard) is not int or self.shadow_guard < 0
                or type(self.red_ratio) not in (int, float) or self.red_ratio <= 1
                or not isinstance(self.clean_colors, tuple)
                or not all(isinstance(c, tuple) and len(c) == 3 for c in self.clean_colors)
                or type(self.hover_alpha) is not int or not 1 <= self.hover_alpha <= 254
                or type(self.hover_min_changed) not in (int, float) or not 0 < self.hover_min_changed <= 1):
            raise Uncertain("Style de menu invalide.")

    @property
    def palette(self):
        """Couleurs de la partie « propre » de l'interface (aucun objet porté n'y figure)."""
        slot = self.slot
        colors = [slot.panel, slot.dark, slot.light, slot.fill, self.title.color, *self.title.accents,
                  self.progress_empty, self.progress_full, *self.clean_colors]
        if slot.hover is not None:
            colors.append(slot.hover)
        return tuple(dict.fromkeys(colors))


DEFAULT_STYLE = MenuStyle()


class NullIconReader:
    """``IconReader`` par défaut : aucune icône n'est identifiée (L5 fournit le vrai lecteur)."""

    def identify(self, frame, rect, *, captured_at):
        return Field.unknown(Quality.UNREADABLE, captured_at, "aucun lecteur d'icônes")


# ---------------------------------------------------------------------------------------------------
# Résultat
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class HeldReading:
    """Objet porté par le curseur (meilleur effort ; ``MenuReading`` n'a que ``cursor_empty``)."""

    item: Field
    count: Field


@dataclass(frozen=True)
class InterfaceReading:
    """Ce que ``read_interface`` rend : l'interface, son menu éventuel et ce qui sert à la garde du clic.

    ``label`` précise l'écran sans cases (``world``, ``pause``, ``death``, ``chat``, ``bed``, ``buttons``,
    ``slots_unknown``…) : ``Interface`` n'a pas de valeur « mort ». ``thumbnails`` : vignettes des cases dont le
    cadre est vérifié. ``parking_point`` : point neutre (pixels client) où garer le curseur avant une lecture
    complète ; ``None`` sans menu reconnu."""

    interface: Field
    menu: MenuReading | None
    layout: MeasuredLayout | None
    label: str
    problems: tuple[Problem, ...] = ()
    thumbnails: Mapping[int, str] = field(default_factory=dict)
    parking_point: tuple[int, int] | None = None
    held: HeldReading | None = None
    title_obscured: bool = False

    def __post_init__(self):
        object.__setattr__(self, "thumbnails", MappingProxyType(dict(self.thumbnails)))


@dataclass(frozen=True)
class _Pixels:
    """Sous-trame (satisfait ``FrameLike``) passée aux lecteurs de texte."""

    width: int
    height: int
    rgb: bytes


# ---------------------------------------------------------------------------------------------------
# Point d'entrée
# ---------------------------------------------------------------------------------------------------

def read_interface(frame, profile: ClientProfile, *, captured_at, cursor: CursorState | None,
                   font: GlyphFont | None = None, style: MenuStyle = DEFAULT_STYLE, icons=None,
                   templates=DEFAULT_TEMPLATES, contents=True, title_hints: Mapping | None = None) -> InterfaceReading:
    """Lit l'interface ouverte sur ``frame``. Ne lève pas pour un contenu illisible : tout est inconnu et
    ``problems`` l'explique. ``Uncertain`` seulement pour des paramètres invalides.

    ``contents=False`` : géométrie, type et vignettes seulement (confirmations de clic : pas de police ni de
    lecture de quantités). ``title_hints`` : titres attendus par ``Interface`` pour recouper la géométrie (écart ⇒
    ``Problem`` ``title_unexpected``, jamais un refus par ce module)."""
    if not isinstance(profile, ClientProfile) or not isinstance(style, MenuStyle) or (
            cursor is not None and not isinstance(cursor, CursorState)):
        raise Uncertain("Lecture d'interface : profil, style ou curseur invalide.")
    if contents and not isinstance(font, GlyphFont):
        raise Uncertain("Lecture d'interface : une police (GlyphFont) est nécessaire pour lire titre et quantités.")
    if type(captured_at) not in (int, float):
        raise Uncertain("Lecture d'interface : horodatage invalide.")
    if not frame_ok(frame):
        return _failed(captured_at, "trame invalide", "frame")
    scale = profile.gui_scale.value if profile.gui_scale.ok else None
    if type(scale) is not int or scale < 1:
        return _failed(captured_at, "échelle d'interface non validée", "profile.gui_scale")
    pixels = pixels_of(frame)
    icons = icons or NullIconReader()
    measured = measure_layout(frame, scale, style=style.slot, templates=templates)
    if measured.layout is not None:
        return _read_menu(frame, pixels, measured.layout, scale, style, cursor, font, icons, captured_at, contents,
                          title_hints)
    if measured.reason != "no_slot_frames":
        detail = f"réseau de cases sans disposition reconnue ({measured.reason}, {measured.lattice} cadres)"
        return InterfaceReading(
            Field.valid(Interface.UNKNOWN, Source.SCREEN, 0.5, captured_at, detail), None, None, "slots_unknown",
            (Problem("geometry_not_standard", "interface", detail),))
    return _read_without_slots(pixels, scale, style, cursor, captured_at)


def _failed(captured_at, detail, name):
    return InterfaceReading(Field.unknown(Quality.UNREADABLE, captured_at, detail), None, None, "unreadable",
                            (Problem("unreadable", name, detail),))


# ---------------------------------------------------------------------------------------------------
# Écrans sans cases : pause, mort, chat, lit, monde
# ---------------------------------------------------------------------------------------------------

def find_buttons(pixels, scale, style=DEFAULT_STYLE.buttons):
    """Rectangles de boutons (couleur unie de ``style.fill``), triés par ligne puis colonne.

    Un bouton est un bloc de lignes de couleur unie de même étendue, dont le texte n'interrompt pas les bandes
    latérales ; les boutons empilés (écart d'une ou deux lignes de fond) restent distincts."""
    height, width = pixels.shape[:2]
    reach = style.min_width * scale
    # Un bouton porte, sur chacune de ses lignes de fond, une plage de ``reach`` colonnes au moins : elle contient une
    # colonne multiple de ``reach``. Seules les lignes dont une de ces colonnes de sonde est de la couleur du fond
    # (rares hors d'un menu) sont analysées ; les lignes de l'interruption d'un texte sont relues à la demande.
    probed = np.flatnonzero(color_mask(pixels[:, ::reach], style.fill, style.tolerance).any(axis=1))
    if probed.size == 0:
        return ()
    mask = color_mask(pixels[probed], style.fill, style.tolerance)
    padded = np.zeros((probed.size, width + 2), dtype=np.int8)
    padded[:, 1:-1] = mask
    delta = np.diff(padded, axis=1)
    start_rows, start_cols = np.nonzero(delta == 1)
    _, end_cols = np.nonzero(delta == -1)
    keep = (end_cols - start_cols) >= reach
    groups = {}
    for y, x0, x1 in zip(probed[start_rows[keep]].tolist(), start_cols[keep].tolist(), end_cols[keep].tolist(),
                         strict=True):
        groups.setdefault((x0, x1), []).append(y)

    def solid(gap, x_from, x_to):
        return bool(color_mask(pixels[gap, x_from:x_to], style.fill, style.tolerance).all())

    margin, buttons = style.margin * scale, []
    for (x0, x1), rows in groups.items():
        blocks = []
        for y in rows:
            if blocks and y == blocks[-1][1] + 1:
                blocks[-1][1] = y
            else:
                blocks.append([y, y])
        merged = [blocks[0]]
        for block in blocks[1:]:
            previous = merged[-1]
            gap = slice(previous[1] + 1, block[0])
            if (block[0] - previous[1] - 1 <= style.max_gap * scale and solid(gap, x0, x0 + margin)
                    and solid(gap, x1 - margin, x1)):
                previous[1] = block[1]
            else:
                merged.append(block)
        for top, bottom in merged:
            if style.min_height * scale <= bottom - top + 1 <= style.max_height * scale:
                buttons.append(Rect(x0, top, x1 - x0, bottom - top + 1))
    return tuple(sorted(buttons, key=lambda r: (r.y, r.x)))


def _button_rows(buttons, scale):
    """Boutons regroupés par ligne : ``[(y, x_min, x_max, nombre)]``."""
    rows = []
    for rect in buttons:
        if rows and abs(rows[-1][0] - rect.y) <= scale:
            y, left, right, count = rows[-1]
            rows[-1] = (y, min(left, rect.x), max(right, rect.right), count + 1)
        else:
            rows.append((rect.y, rect.x, rect.right, 1))
    return rows


def chat_bar(pixels, scale, style=DEFAULT_STYLE.chat, *, dark=False):
    """Rectangle de la barre de saisie du chat, ou ``None``.

    Le fond de la barre est translucide : à chaque bord, le rapport entre le pixel intérieur et le pixel extérieur
    voisin vaut l'assombrissement (indépendant du monde). Il doit être dans ``[min_ratio, max_ratio]`` et le même
    (à ``spread`` près) sur au moins 3 bords sur 4 ; trop peu d'échantillons lumineux ⇒ pas de reconnaissance.

    ``dark`` (écran du lit de nuit) mesure le même assombrissement sans seuil de luminosité par pixel : le fondu du
    sommeil rend l'extérieur très sombre (somme des canaux de quelques unités), où l'arrondi à l'entier fausse un
    rapport pixel par pixel. Chaque bord est découpé en ``DARK_BLOCKS`` blocs dont les sommes sont comparées ;
    un bloc exige une somme extérieure moyenne d'au moins ``night_brightness`` par pixel. Le rapport médian, l'accord
    (``spread``) d'au moins 60 % des blocs sur 3 bords sur 4 restent exigés ; la barre d'objets, qui recouvre le bas
    de la barre, n'en fausse qu'une partie. Seul l'écran du lit l'emploie."""
    height, width = pixels.shape[:2]
    x0, x1 = style.left * scale, width - style.left * scale
    y0, y1 = height - style.top * scale, height - style.bottom * scale
    if x0 < 1 or y0 < 1 or x1 + 1 > width or y1 + 1 > height or x1 - x0 < 10 * scale:
        return None
    def wide(*index):  # seuls les pixels des quatre bords sont élargis, pas toute la trame
        return pixels[index].astype(np.int32)

    pairs = ((wide(slice(y0, y1), x0), wide(slice(y0, y1), x0 - 1)),
             (wide(slice(y0, y1), x1 - 1), wide(slice(y0, y1), x1)),
             (wide(y0, slice(x0, x1)), wide(y0 - 1, slice(x0, x1))),
             (wide(y1 - 1, slice(x0, x1)), wide(y1, slice(x0, x1))))
    if dark:
        return _dark_bar(pairs, Rect(x0, y0, x1 - x0, y1 - y0), style)
    ratios = []
    for inside, outside in pairs:
        inside_sum, outside_sum = inside.sum(axis=1), outside.sum(axis=1)
        valid = outside_sum >= style.min_brightness
        ratios.append(inside_sum[valid] / outside_sum[valid])
    everything = np.concatenate(ratios)
    if everything.size < style.min_samples:
        return None
    median = float(np.median(everything))
    if not style.min_ratio <= median <= style.max_ratio:
        return None
    agreeing = sum(1 for r in ratios if r.size >= 5 and float((np.abs(r - median) <= style.spread).mean())
                   >= style.agree)
    return Rect(x0, y0, x1 - x0, y1 - y0) if agreeing >= 3 else None


DARK_BLOCKS = 6


def _dark_bar(pairs, rect, style):
    """Mesure de ``chat_bar(dark=True)`` : rapports de sommes par blocs le long de chaque bord."""
    ratios = []
    for inside, outside in pairs:
        blocks = []
        for block_in, block_out in zip(np.array_split(inside.sum(axis=1), DARK_BLOCKS),
                                       np.array_split(outside.sum(axis=1), DARK_BLOCKS), strict=True):
            total = float(block_out.sum())
            if total >= style.night_brightness * block_out.size:
                blocks.append(float(block_in.sum()) / total)
        ratios.append(np.array(blocks))
    everything = np.concatenate(ratios)
    if everything.size < 3 * DARK_BLOCKS // 2 + 1:
        return None
    median = float(np.median(everything))
    if not style.min_ratio <= median <= style.max_ratio:
        return None
    agreeing = sum(1 for r in ratios if r.size >= DARK_BLOCKS - 2 and float((np.abs(r - median) <= style.spread).mean())
                   >= 0.6)
    return rect if agreeing >= 3 else None


def _red_ratio(pixels):
    sample = pixels[::8, ::8].reshape(-1, 3).astype(np.float64).mean(axis=0)
    return float(sample[0] / ((sample[1] + sample[2]) / 2 + 1))


def _read_without_slots(pixels, scale, style, cursor, captured_at):
    height, width = pixels.shape[:2]
    buttons = find_buttons(pixels, scale, style.buttons)
    bar = chat_bar(pixels, scale, style.chat)
    rows = _button_rows(buttons, scale)
    centered = bool(rows) and all(abs((left + right) / 2 - width / 2) <= 2 * scale for _, left, right, _ in rows)

    def screen(interface, label, detail):
        return InterfaceReading(Field.valid(interface, Source.SCREEN, SCREEN_CONFIDENCE, captured_at, detail),
                                _bare_menu(interface, label, captured_at, scale, (width, height)), None, label)

    # Les notifications (toasts) s'empilent en haut à droite et peuvent avoir un fond gris de la couleur d'un bouton :
    # ignorées pour l'écran du lit, dont l'unique bouton est en bas au centre (jamais dans le quart supérieur).
    low = [rect for rect in buttons if rect.y + rect.height > height // 4]
    low_rows = _button_rows(low, scale)
    low_centered = bool(low_rows) and all(abs((left + right) / 2 - width / 2) <= 2 * scale
                                          for _, left, right, _ in low_rows)
    lone_button = (len(low_rows) == 1 and low_rows[0][3] == 1 and low_centered
                   and low_rows[0][0] >= height - 48 * scale)
    if lone_button and (bar is not None or chat_bar(pixels, scale, style.chat, dark=True) is not None):
        return screen(Interface.BED, "bed", "bouton unique en bas et barre de saisie : écran du lit")
    if bar is not None and not buttons:
        return screen(Interface.CHAT, "chat", "barre de saisie du chat (assombrissement constant des bords)")
    if bar is None and len(rows) == 2 and centered and _red_ratio(pixels) >= style.red_ratio:
        return screen(Interface.OTHER_SCREEN, "death", "deux boutons centrés sur fond rouge : écran de mort")
    if bar is None and len(rows) >= 3 and centered:
        return screen(Interface.PAUSE, "pause", "pile de boutons centrés : menu de pause")
    if buttons and bar is None and cursor is not None and not cursor.showing:
        # Tout écran du jeu libère la souris (curseur système visible). Des « boutons » non classés avec la souris
        # capturée sont une texture du monde (paroi de pierre qui remplit la vue, 10.89), pas un menu.
        return InterfaceReading(Field.valid(Interface.WORLD, Source.SCREEN, 0.7, captured_at,
                                            f"aucun menu reconnu ({len(buttons)} motif(s) de bouton non classé(s) "
                                            "pris dans le décor), curseur système masqué"), None, None, "world")
    if buttons or bar is not None:
        why = (f"boutons {len(buttons)}, lignes {len(rows)}, centrées {centered}, barre {bar is not None}, "
               f"barre sombre {bar is None and chat_bar(pixels, scale, style.chat, dark=True) is not None}")
        return screen(Interface.OTHER_SCREEN, "buttons",
                      f"boutons ou barre de saisie non classés : écran inconnu ({why})")
    if cursor is not None and not cursor.showing:
        return InterfaceReading(Field.valid(Interface.WORLD, Source.SCREEN, 0.8, captured_at,
                                            "aucun menu, curseur système masqué"), None, None, "world")
    detail = "aucun écran reconnu et curseur système " + ("visible" if cursor is not None else "inconnu")
    return InterfaceReading(Field.valid(Interface.UNKNOWN, Source.SCREEN, 0.5, captured_at, detail), None, None,
                            "unknown", (Problem("unreadable", "interface", detail),))


def _bare_menu(interface, label, captured_at, scale, size):
    """``MenuReading`` d'un écran sans cases : le lit en a besoin (``to_engine``) ; les autres n'en ont pas."""
    if interface is not Interface.BED:
        return None
    kind = Field.valid(interface, Source.SCREEN, SCREEN_CONFIDENCE, captured_at, "écran du lit")
    unknown = Field.unknown(Quality.MASKED, captured_at, "écran sans inventaire")
    return MenuReading(kind=kind, title=unknown, slots=(), cursor_empty=unknown,
                       fingerprint=_fingerprint(label, "", scale, (0, 0), size))


# ---------------------------------------------------------------------------------------------------
# Menus à cases
# ---------------------------------------------------------------------------------------------------

def _fingerprint(kind, template, scale, anchor, size):
    text = f"{kind}|{template}|{scale}|{anchor[0]},{anchor[1]}|{size[0]}x{size[1]}"
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def slot_thumbnail(frame, rect, scale):
    """Vignette d'une case : empreinte de son intérieur (16 x 16 px GUI). Identique d'une trame à l'autre tant que
    la case et le survol ne changent pas ; à comparer entre trames où le curseur n'a pas bougé."""
    inner = Rect(rect.x + scale, rect.y + scale, 16 * scale, 16 * scale)
    return region_thumbnail(frame, inner)


def region_thumbnail(frame, rect):
    if not rect.within(frame.width, frame.height):
        raise Uncertain("Vignette hors de la trame.")
    block = pixels_of(frame)[rect.y:rect.bottom, rect.x:rect.right]
    return hashlib.sha256(block.tobytes()).hexdigest()[:16]


def menu_slot_centers(menu):
    """Centres des cases d'un ``MenuReading``, comme la clé ``menu_slot_centers`` de ``Observation.metadata``."""
    return tuple(tuple(slot.center) for slot in menu.slots)


def _read_menu(frame, pixels, layout, scale, style, cursor, font, icons, captured_at, contents, title_hints):
    problems = []
    kind = layout.kind
    template = layout.template
    detail = (f"réseau de cases au pas de 18 x {scale} : {template.name}, "
              f"{layout.matched}/{layout.expected} cadres retrouvés")
    kind_field = Field.valid(kind, Source.SCREEN, GEOMETRY_CONFIDENCE, captured_at, detail)
    fingerprint = _fingerprint(kind.value, template.name, scale, layout.anchor, layout.size)
    park = layout.region("park")
    parking = park.center if park is not None else None

    cursor_ok = (cursor is not None and cursor.showing and cursor.client_xy is not None
                 and all(type(v) is int for v in cursor.client_xy))
    if cursor_ok:
        float_rect = Rect((cursor.client_xy[0] // scale - 8) * scale, (cursor.client_xy[1] // scale - 8) * scale,
                          16 * scale, 16 * scale)
        # L'objet porté s'étend d'un px GUI au-delà de ses 16 px (ombre de la quantité) : zone d'influence 18 x 18.
        reach = Rect(float_rect.x - scale, float_rect.y - scale, 18 * scale, 18 * scale)
        hot = {i for i, rect in enumerate(layout.slots) if slot_touches_cursor(rect, reach, scale)}
    else:
        float_rect, hot, reach = None, set(), None
        problems.append(Problem("cursor_unknown", "menu.cursor_empty",
                                "curseur système absent ou illisible : un objet porté ne peut pas être exclu"))

    if not contents:
        unknown = Field.unknown(Quality.UNREADABLE, captured_at, "lecture du contenu non demandée")
        slots = tuple(SlotReading(i, rect.center, unknown, unknown) for i, rect in enumerate(layout.slots))
        menu = MenuReading(kind=kind_field, title=NOT_READ, slots=slots, cursor_empty=NOT_READ,
                           fingerprint=fingerprint)
        thumbs = _thumbnails(frame, layout, scale)
        return InterfaceReading(Field.valid(kind, Source.SCREEN, GEOMETRY_CONFIDENCE, captured_at, detail), menu,
                                layout, kind.value, tuple(problems), thumbs, parking)

    title, title_obscured = _read_title(frame, pixels, layout, scale, style, font, captured_at,
                                       reach if cursor_ok else None)
    if title_hints is not None and title.ok and kind in title_hints and title.value not in title_hints[kind]:
        problems.append(Problem("title_unexpected", "menu.title", f"titre inattendu pour {kind.value}"))
    reader = TemplateGlyphReader(font, scale, style=style.count, alphabet=DIGITS)
    slots, unverified = [], []
    for index, rect in enumerate(layout.slots):
        if not layout.verified[index]:
            unverified.append(index)
            slots.append(_unreadable_slot(index, rect, captured_at,
                                          "cadre non retrouvé (infobulle, objet porté, pack inconnu ?)"))
        elif not cursor_ok:
            slots.append(_unreadable_slot(index, rect, captured_at, "curseur absent : objet porté non exclu"))
        else:
            slots.append(_read_slot(frame, pixels, index, rect, scale, style, reader, icons, captured_at,
                                    index in hot, _silhouette_key(template, index)))
    if unverified:
        problems.append(Problem("unreadable", "menu.slots", f"{len(unverified)} case(s) non vérifiée(s)"))
    cursor_empty, held = _read_cursor(frame, pixels, layout, scale, style, reader, icons, captured_at, cursor_ok,
                                      float_rect)
    gauges = getattr(icons, "gauges", None)
    progress = (_read_progress(pixels, layout, scale, style, captured_at, gauges) if layout.region("arrow")
                else NOT_READ)
    flame = _read_flame(pixels, layout, scale, style, captured_at, gauges) if layout.region("flame") else NOT_READ
    menu = MenuReading(kind=kind_field, title=title, slots=tuple(slots), cursor_empty=cursor_empty,
                       progress=progress, fingerprint=fingerprint, flame=flame)
    return InterfaceReading(Field.valid(kind, Source.SCREEN, GEOMETRY_CONFIDENCE, captured_at, detail), menu,
                            layout, kind.value, tuple(problems), _thumbnails(frame, layout, scale), parking, held,
                            title_obscured)


def _intersects(a, b):
    return a.x < b.right and b.x < a.right and a.y < b.bottom and b.y < a.bottom


def slot_touches_cursor(rect, reach, scale):
    """L'icône et les bords bas et droit (quantité) sont exposés à la zone d'influence du curseur.

    Les bords haut et gauche restent contrôlés séparément par la vérification du cadre.
    """
    return _intersects(Rect(rect.x + scale, rect.y + scale, 17 * scale, 17 * scale), reach)


def _thumbnails(frame, layout, scale):
    return {i: slot_thumbnail(frame, rect, scale) for i, rect in enumerate(layout.slots) if layout.verified[i]}


def _unreadable_slot(index, rect, captured_at, why):
    unknown = Field.unknown(Quality.UNREADABLE, captured_at, why)
    return SlotReading(index, rect.center, unknown, unknown)


def _read_title(frame, pixels, layout, scale, style, font, captured_at, stack_zone=None):
    reader = TemplateGlyphReader(font, scale, style=style.title)
    region = layout.region("title")
    rect = Rect(region.x, region.y, region.width, reader.line_height)
    if not rect.within(frame.width, frame.height):
        return Field.unknown(Quality.UNREADABLE, captured_at, "titre hors de la trame"), False
    if layout.kind is Interface.CHEST and _title_obscured(pixels, rect, scale, style, stack_zone):
        return Field.unknown(Quality.MASKED, captured_at, "bande sombre devant le titre (infobulle ?)"), True
    return reader.read_aligned(frame, rect, captured_at=captured_at), False


def _title_obscured(pixels, rect, scale, style, stack_zone=None):
    """Un aplat sombre peut masquer une partie du titre et laisser un préfixe parfaitement lisible.

    ``stack_zone`` (zone d'influence de la pile flottante sous le curseur) n'est pas un recouvrement en soi : une
    pile sombre stationnée à droite du texte ne masque rien. Les cellules sombres de cette zone ne comptent que si
    elles touchent l'étendue du texte lu (encre du titre) à un px GUI près ; ailleurs, tout aplat reste un recouvrement.
    """
    block = pixels[rect.y:rect.bottom, rect.x:rect.right]
    dark = block.max(axis=2) < max(style.slot.panel) // 2
    ink = [style.title.color, *style.title.accents]
    if style.title.shadow is not None:
        ink.append(style.title.shadow)
    ink_mask = np.zeros(dark.shape, dtype=bool)
    for color in ink:
        text = color_mask(block, color, style.title.tolerance)
        dark &= ~text
        ink_mask |= text
    cells = dark.reshape(rect.height // scale, scale, rect.width // scale, scale).all(axis=(1, 3))
    if stack_zone is not None and _intersects(rect, stack_zone):
        columns = np.flatnonzero(ink_mask.any(axis=0)) // scale
        near_text = np.zeros(cells.shape[1], dtype=bool)
        if columns.size:
            near_text[max(int(columns.min()) - 1, 0):int(columns.max()) + 2] = True
        zone = np.zeros(cells.shape, dtype=bool)
        x0, x1 = max(stack_zone.x - rect.x, 0) // scale, -(-(min(stack_zone.right, rect.right) - rect.x) // scale)
        zone[:, x0:x1] = True
        cells = cells & ~(zone & ~near_text[None, :])
    # Une petite pointe de curseur ou une teinte diffuse ne forme pas une plage de 3 × 2 px GUI.
    rows = cells[:, :-2] & cells[:, 1:-1] & cells[:, 2:]
    return bool((rows[:-1] & rows[1:]).any())


def _all_in(block, colors, tolerance=0):
    """Vrai si tous les pixels de ``block`` ont l'une de ``colors``."""
    covered = np.zeros(block.shape[:2], dtype=bool)
    for color in colors:
        covered |= color_mask(block, color, tolerance)
    return bool(covered.all())


def _silhouette_key(template, index):
    """``(rôle, rang)`` d'une case d'armure ou de seconde main du gabarit (le rang compte les cases de même rôle qui
    précèdent), ``None`` pour toute autre case : seule la case du bon rôle peut être lue vide par sa silhouette."""
    role = template.slots[index].role
    if role not in ("armor", "offhand"):
        return None
    return role, sum(1 for spec in template.slots[:index] if spec.role == role)


def _read_slot(frame, pixels, index, rect, scale, style, reader, icons, captured_at, hot, silhouette=None):
    """Case dont le cadre est vérifié et que le curseur ne touche pas (ou qui est vide)."""
    inner = Rect(rect.x + scale, rect.y + scale, 16 * scale, 16 * scale)
    block = pixels[inner.y:inner.bottom, inner.x:inner.right]
    slot = style.slot
    empty_colors = [slot.fill] + ([slot.hover] if slot.hover is not None else [])
    if any(_all_in(block, [color], slot.tolerance) for color in empty_colors):
        return SlotReading(index, rect.center,
                           Field.valid(None, Source.SCREEN, GEOMETRY_CONFIDENCE, captured_at,
                                       "intérieur uniforme : case vide"),
                           Field.valid(None, Source.SCREEN, GEOMETRY_CONFIDENCE, captured_at, "case vide"))
    matcher = getattr(icons, "empty_silhouette", None) if silhouette is not None else None
    if matcher is not None:  # silhouette d'une case d'armure ou de seconde main vide (texture du client, exacte)
        empty = matcher(frame, inner, silhouette, captured_at=captured_at)
        if empty is not None:
            return SlotReading(index, rect.center, empty, Field.valid(None, Source.SCREEN, empty.confidence,
                                                                      captured_at, "case vide (silhouette)"))
    if hot:
        return _unreadable_slot(index, rect, captured_at,
                                "case sous le curseur : contenu, survol et objet porté non distinguables")
    item = icons.identify(frame, inner, captured_at=captured_at)
    if item.ok and item.value is None:  # le lecteur d'icônes reconnaît une case vide (icône fantôme d'armure…)
        return SlotReading(index, rect.center, item, Field.valid(None, Source.SCREEN, item.confidence, captured_at,
                                                                 "case vide selon le lecteur d'icônes"))
    count = _read_count(pixels, rect, scale, reader, style, captured_at, bevel=True)
    return SlotReading(index, rect.center, item, count)


def _read_count(pixels, rect, scale, reader, style, captured_at, *, bevel):
    """Quantité d'une case occupée : chiffres alignés à droite en bas ; aucune quantité ⇒ 1 (pile non annotée).

    ``bevel`` (case d'un menu) : la quantité est lue sur l'icône (``read_over_artwork``) ; sinon (pile portée) la
    lecture reste stricte, tout pixel clair sans ombre la rend illisible."""
    top = rect.y + style.count_top * scale
    line = reader.line_height
    height, width = pixels.shape[:2]
    left, right = rect.x, rect.x + 18 * scale
    if top < 0 or top + line > height or left < 0 or right > width:
        return Field.unknown(Quality.UNREADABLE, captured_at, "zone de la quantité hors de la trame")
    sub = pixels[top:top + line, left:right].copy()
    count_style = style.count
    if bevel:
        # Le texte clair de la quantité a la couleur du biseau clair : les bords bas et droit de la case, jamais du
        # texte, sont neutralisés pour ne pas passer pour des pixels de texte sans ombre.
        neutral = next(c for c in NEUTRALS if c != count_style.color and c != count_style.shadow)
        strip = sub[:, 17 * scale:18 * scale]
        strip[color_mask(strip, count_style.color, count_style.tolerance)] = neutral
        first = (17 * scale) - style.count_top * scale
        if first < line:
            strip = sub[max(first, 0):max((18 * scale) - style.count_top * scale, 0), :]
            if strip.size:
                strip[color_mask(strip, count_style.color, count_style.tolerance)] = neutral
    region = _Pixels(right - left, line, sub.tobytes())
    if bevel:
        # Case de menu : la quantité est dessinée sur l'icône, dont les texels clairs peuvent avoir la couleur du texte.
        # Le texte finit à la colonne 18 (cadre de la case) ; un pixel clair sans ombre appartient à l'icône.
        result = reader.read_over_artwork(region, Rect(0, 0, right - left, line), captured_at=captured_at,
                                          end_cell=(right - left) // scale, max_chars=style.max_digits,
                                          alphabet=DIGITS)
    else:
        result = reader.read_aligned(region, Rect(0, 0, right - left, line), captured_at=captured_at,
                                     alphabet=DIGITS)
    if result.ok:
        text = result.value
        if re.fullmatch(f"[1-9][0-9]{{0,{style.max_digits - 1}}}", text) and int(text) >= 2:
            return Field.valid(int(text), Source.SCREEN, result.confidence, captured_at, "quantité lue (gabarits)")
        return Field.unknown(Quality.UNREADABLE, captured_at, f"quantité hors format : {text!r}")
    if result.quality is Quality.MASKED:
        if (style.shadow_guard and count_style.shadow is not None
                and int(color_mask(sub, count_style.shadow, count_style.tolerance).sum()) >= style.shadow_guard):
            return Field.unknown(Quality.UNREADABLE, captured_at,
                                 "pixels d'ombre de texte sans chiffres : pile non annotée douteuse")
        return Field.valid(1, Source.DERIVED, 0.9, captured_at, "aucune quantité affichée : pile non annotée")
    return Field.unknown(result.quality, captured_at, result.evidence)


def _off_gui_grid(block, rect, anchor, scale):
    """Repère les transitions qui ne suivent ni la grille de la pile, ni celle du panneau.

    Un pointeur ou son halo capturé peut traverser les cellules GUI. Un rendu qui varie à l'intérieur d'une
    cellule reste ambigu : le contrôle ne présume ni la forme, ni la couleur, ni la provenance du recouvrement.
    """
    columns = np.arange(rect.x + 1, rect.right)
    rows = np.arange(rect.y + 1, rect.bottom)
    between_columns = (columns % scale != 0) & ((columns - anchor[0]) % scale != 0)
    between_rows = (rows % scale != 0) & ((rows - anchor[1]) % scale != 0)
    return bool((block[:, 1:][:, between_columns] != block[:, :-1][:, between_columns]).any()
                or (block[1:][between_rows] != block[:-1][between_rows]).any())


def _decor_mask(layout, float_rect):
    """Pixels de ``float_rect`` qui appartiennent au décor du fond : rectangles du gabarit (``MenuTemplate.decor``) et
    liseré du fond (``PANEL_BORDER`` px GUI)."""
    mask = np.zeros((float_rect.height, float_rect.width), dtype=bool)
    rects = list(layout.decor)
    border = layout.border
    if border is not None:
        gui, width = border
        rects += [Rect(gui.x, gui.y, gui.width, width), Rect(gui.x, gui.bottom - width, gui.width, width),
                  Rect(gui.x, gui.y, width, gui.height), Rect(gui.right - width, gui.y, width, gui.height)]
    for rect in rects:
        if _intersects(rect, float_rect):
            x0, y0 = max(rect.x, float_rect.x) - float_rect.x, max(rect.y, float_rect.y) - float_rect.y
            x1 = min(rect.right, float_rect.right) - float_rect.x
            y1 = min(rect.bottom, float_rect.bottom) - float_rect.y
            mask[y0:y1, x0:x1] = True
    return mask


def _read_cursor(frame, pixels, layout, scale, style, reader, icons, captured_at, cursor_ok, float_rect):
    """``cursor_empty`` et, si un objet est porté, ce qu'on en lit (meilleur effort)."""
    if not cursor_ok:
        return Field.unknown(Quality.UNREADABLE, captured_at, "curseur système absent ou illisible"), None
    gui = layout.region("gui")
    if not (float_rect.within(frame.width, frame.height) and gui.contains((float_rect.x, float_rect.y))
            and gui.contains((float_rect.right - 1, float_rect.bottom - 1))):
        return Field.unknown(Quality.UNREADABLE, captured_at,
                             "curseur hors du fond de l'interface : objet porté non distinguable du décor"), None
    block = pixels[float_rect.y:float_rect.bottom, float_rect.x:float_rect.right]
    if _off_gui_grid(block, float_rect, layout.anchor, scale):
        return Field.unknown(Quality.UNREADABLE, captured_at,
                             "motif hors grille GUI dans la zone de l'objet porté : recouvrement possible"), None
    clean = np.zeros(block.shape[:2], dtype=bool)
    for color in style.palette:
        clean |= color_mask(block, color, style.slot.tolerance)
    if clean.all():
        return Field.valid(True, Source.SCREEN, 0.9, captured_at,
                           "zone de l'objet porté faite du fond et des cases"), None
    inside_slot = np.zeros(block.shape[:2], dtype=bool)
    for rect in layout.slots:
        inner = Rect(rect.x + scale, rect.y + scale, 16 * scale, 16 * scale)
        if _intersects(inner, float_rect):
            x0, y0 = max(inner.x, float_rect.x) - float_rect.x, max(inner.y, float_rect.y) - float_rect.y
            x1 = min(inner.right, float_rect.right) - float_rect.x
            y1 = min(inner.bottom, float_rect.bottom) - float_rect.y
            inside_slot[y0:y1, x0:x1] = True
    foreign_mask = ~clean & ~inside_slot
    if foreign_mask.any():
        held_item = icons.identify(frame, float_rect, captured_at=captured_at)
        frame_rect = Rect(float_rect.x - scale, float_rect.y - scale, 18 * scale, 18 * scale)
        held_count = _read_count(pixels, frame_rect, scale, reader, style, captured_at, bevel=False)
        count_area = Rect(frame_rect.x, frame_rect.y + style.count_top * scale, frame_rect.width, reader.line_height)
        # Une quantité n'est imputable à une case que si elle tombe dans la zone de quantité de cette case (bas du
        # cadre) ; toucher le haut ou le bord d'une case voisine ne l'exclut pas.
        count_of_slot = any(_intersects(count_area, Rect(slot.x, slot.y + style.count_top * scale, 18 * scale,
                                                         reader.line_height)) for slot in layout.slots)
        # Le décor que le jeu dessine sur le fond (silhouette du joueur, bouton du livre, liseré) n'est pas un objet :
        # ses pixels n'entrent pas dans la masse qui tient lieu de preuve (E8.2, 10.69).
        foreign = int((foreign_mask & ~_decor_mask(layout, float_rect)).sum())
        icon_proves_stack = held_item.ok and held_item.value is not None
        count_proves_stack = held_count.ok and held_count.source is Source.SCREEN and not count_of_slot
        # Sans quantité lisible (pile d'un seul objet, icône inconnue) : une masse de pixels étrangers alignés sur la
        # grille GUI, hors des cases et sans quantité imputable à une case, tient lieu de preuve.
        mass_proves_stack = foreign >= 12 * scale * scale and not (held_count.ok and count_of_slot)
        if icon_proves_stack or count_proves_stack or mass_proves_stack:
            why = "pixels étrangers au fond hors des cases et objet ou quantité reconnu"
            if not (icon_proves_stack or count_proves_stack):
                why = "masse de pixels étrangers au fond hors des cases, alignés sur la grille GUI, sans infobulle"
            return Field.valid(False, Source.SCREEN, 0.8, captured_at, why), HeldReading(held_item, held_count)
        return Field.unknown(Quality.UNREADABLE, captured_at,
                             "pixels étrangers au fond : pile portée non confirmée"), None
    return Field.unknown(Quality.UNREADABLE, captured_at,
                         "zone de l'objet porté sur une case occupée : objet porté ou contenu de la case ?"), None


def _read_progress(pixels, layout, scale, style, captured_at, gauges=None):
    """Progression de la flèche du four. Avec le sprite de la flèche (``gauges``, ressources du client) : par **masque
    de la forme** (``screen_gauges.read_arrow``), la seule lecture possible sur un vrai écran où la flèche est une forme
    posée sur le fond. Sans lui : colonnes remplies de gauche à droite, chacune unie (sinon illisible), comportement
    d'avant (captures synthétiques)."""
    arrow = layout.region("arrow")
    if gauges is not None and getattr(gauges, "arrow", None) is not None:
        value, detail = read_arrow(pixels, arrow, scale, gauges, empty=style.progress_empty, full=style.progress_full,
                                   tolerance=style.slot.tolerance, panel=style.slot.panel)
        if value is None:
            return Field.unknown(Quality.UNREADABLE, captured_at, detail)
        return Field.valid(value, Source.SCREEN, GEOMETRY_CONFIDENCE, captured_at, detail)
    block = pixels[arrow.y:arrow.bottom, arrow.x:arrow.right]
    columns = arrow.width // scale
    full = 0
    seen_empty = False
    for column in range(columns):
        cell = block[:, column * scale:(column + 1) * scale]
        if _all_in(cell, [style.progress_full], style.slot.tolerance):
            if seen_empty:
                return Field.unknown(Quality.UNREADABLE, captured_at, "flèche : colonnes remplies non contiguës")
            full += 1
        elif _all_in(cell, [style.progress_empty], style.slot.tolerance):
            seen_empty = True
        else:
            return Field.unknown(Quality.UNREADABLE, captured_at, "flèche : colonne ni vide ni remplie (recouverte ?)")
    return Field.valid(full / columns, Source.SCREEN, GEOMETRY_CONFIDENCE, captured_at,
                       f"flèche du four : {full}/{columns} colonnes")


def _read_flame(pixels, layout, scale, style, captured_at, gauges):
    """Flamme du four (rangées allumées depuis le bas) par masque de forme ; ``NOT_READ`` sans le sprite de la flamme
    (la lecture est alors celle d'avant : aucun indicateur de combustion)."""
    if gauges is None or getattr(gauges, "flame", None) is None:
        return NOT_READ
    value, detail = read_flame(pixels, layout.region("flame"), scale, gauges, panel=style.slot.panel,
                               empty=style.progress_empty, tolerance=style.slot.tolerance)
    if value is None:
        return Field.unknown(Quality.UNREADABLE, captured_at, detail)
    return Field.valid(value, Source.SCREEN, GEOMETRY_CONFIDENCE, captured_at, detail)


def hotbar_slot_state(menu, index):
    """``'empty'``, ``'occupied'`` ou ``None`` pour la case ``index`` (0..8) de la barre d'objets du joueur, telle
    que le panneau d'un conteneur l'affiche (les 9 dernières des 36 cases du joueur).

    ``'empty'`` exige un cadre vérifié et un intérieur lu vide ; ``'occupied'`` un objet identifié ou une quantité
    lue. Une case illisible (pile flottante ou curseur dessus, infobulle, cadre non retrouvé, icône inconnue)
    rend ``None`` : jamais « vide »."""
    if menu is None or type(index) is not int or not 0 <= index < 9 or len(menu.slots) < 36:
        return None
    slot = menu.slots[len(menu.slots) - 9 + index]
    if slot.item.ok and slot.item.value is not None:
        return "occupied"
    if slot.count.ok and type(slot.count.value) is int and slot.count.value > 0:
        return "occupied"  # quantité lue alors que l'icône est inconnue : une pile s'y trouve
    if slot.item.ok and slot.item.value is None and slot.count.ok and slot.count.value in (None, 0):
        return "empty"
    return None


# ---------------------------------------------------------------------------------------------------
# Garde du clic
# ---------------------------------------------------------------------------------------------------

def click_target(reading: InterfaceReading, index) -> ClickTarget:
    """``ClickTarget`` de la case ``index`` pour ``screen_policy.click_permission``.

    ``Uncertain`` si la case n'a pas de cadre vérifié ou de vignette : aucun clic ne se prépare sur une case non lue."""
    layout = reading.layout
    if layout is None or reading.menu is None or type(index) is not int or not 0 <= index < len(layout.slots):
        raise Uncertain("Aucune case à viser dans cette lecture.")
    thumbnail = reading.thumbnails.get(index)
    if not layout.verified[index] or thumbnail is None:
        raise Uncertain("Case non vérifiée : aucun clic ne peut la viser.")
    rect = layout.slots[index]
    return ClickTarget(slot=index, cell=rect, point=rect.center, thumbnail=thumbnail)


def veil_pixels(block, alpha):
    """Pixels de ``block`` (uint8, hauteur x largeur x 3) sous un voile blanc d'opacité ``alpha``/255.

    Formule mesurée sur 1.20.6 vanilla (surbrillance d'une case, 2026-12-12, écart nul sur 4096 pixels d'une case
    occupée) : ``(c x (255 - alpha) + 255 x alpha + 127) // 255``, voile appliqué à tout l'intérieur de 16 x 16 px GUI,
    objet et quantité compris."""
    wide = block.astype(np.int32)
    return ((wide * (255 - alpha) + 255 * alpha + 127) // 255).astype(np.uint8)


def hovered_slot_thumbnail(hovered, parked, rect, scale, *, style: MenuStyle = DEFAULT_STYLE, carried=None):
    """Vignette **vérifiée** de la case ``rect`` sur la trame survolée ``hovered``, comparée à la trame de référence
    ``parked`` (curseur hors de la case) : lecture stricte de la seule case survolée.

    ``carried`` : ``None`` (aucune pile portée, chemin de la prise) ou ``(curseur garé, curseur survolé)`` en pixels
    client quand une pile est portée : voir ``carried_slot_thumbnail``.

    L'intérieur de la case, sur ``hovered``, doit être **exactement** celui de ``parked`` sous le voile mesuré
    (``veil_pixels``). Cela prouve à la fois que la case est survolée (voile présent), que son contenu (vide, ou même
    objet et même quantité) est celui de la référence, et qu'aucune info-bulle ni aucun objet ne la recouvre. Un
    intérieur que le voile ne change presque pas (quasi blanc) ne prouve rien. ``Uncertain`` au moindre écart ; le
    cadre de la case, que l'info-bulle peut chevaucher, n'est pas lu. Rend ``slot_thumbnail(hovered, rect, scale)``."""
    if not frame_ok(hovered) or not frame_ok(parked) or (hovered.width, hovered.height) != (parked.width,
                                                                                            parked.height):
        raise Uncertain("Case survolée : trames invalides ou de tailles différentes.")
    if carried is not None:
        return carried_slot_thumbnail(hovered, parked, rect, scale, carried[0], carried[1], style=style)
    inner = Rect(rect.x + scale, rect.y + scale, 16 * scale, 16 * scale)
    if not inner.within(hovered.width, hovered.height):
        raise Uncertain("Case survolée hors de la trame.")
    before = pixels_of(parked)[inner.y:inner.bottom, inner.x:inner.right]
    after = pixels_of(hovered)[inner.y:inner.bottom, inner.x:inner.right]
    expected = veil_pixels(before, style.hover_alpha)
    changed = (expected != before).any(axis=2)
    if float(changed.mean()) < style.hover_min_changed:
        raise Uncertain("Case survolée : le voile ne change pas assez la référence pour être décelé.")
    if not np.array_equal(expected, after):
        raise Uncertain("Case survolée : intérieur différent de la référence sous le voile (pas de voile, contenu "
                        "modifié ou recouvrement).")
    return slot_thumbnail(hovered, rect, scale)


CARRIED_MIN_CELLS = 12  # px GUI au moins que la pile portée doit couvrir (comme la lecture du curseur)
CARRIED_MIN_VEIL_CELLS = 16  # px GUI au moins de la case, hors pile portée, qui doivent montrer le voile
CARRIED_TOLERANCE = 1  # px GUI : écart toléré entre la pile dessinée et celle que le pointeur lu impose (à qualifier)


def carried_zone(xy, scale):
    """Zone dessinée par une pile portée quand le pointeur est en ``xy`` (pixels client) : la vignette de 16 x 16 px
    GUI est posée en (x // échelle - 8, y // échelle - 8), plus un px GUI autour pour l'ombre de la quantité (mesuré
    sur 1.20.6 : pile portée au pointeur, case survolée centrée = vignette exactement sur son intérieur). Rend un
    ``Rect`` de 18 x 18 px GUI."""
    if (type(scale) is not int or scale <= 0 or not isinstance(xy, (tuple, list)) or len(xy) != 2
            or any(type(v) is not int for v in xy)):
        raise Uncertain("Pile portée : position du pointeur ou échelle invalide.")
    return Rect((xy[0] // scale - 9) * scale, (xy[1] // scale - 9) * scale, 18 * scale, 18 * scale)


def same_stack_rendering(first, second, scale):
    """Compare deux rendus de pile ``(trame occupée, trame du fond, rectangle)`` sous un même gabarit.

    Une couleur n'est comparée que là où la pile modifie le fond. Le masque entier et toutes ses couleurs doivent
    coïncider, à la translation près déjà admise pour une pile portée. Le rectangle de 18 px GUI inclut le nombre.
    """
    samples = []
    for frame, background, rect in (first, second):
        if any(not rect.within(image.width, image.height) for image in (frame, background)):
            return False
        area = np.s_[rect.y:rect.bottom, rect.x:rect.right]
        crop = pixels_of(frame)[area]
        rows, columns = np.nonzero((crop != pixels_of(background)[area]).any(axis=2))
        if len(rows) < CARRIED_MIN_CELLS * scale * scale:
            return False
        samples.append((rows, columns, crop[rows, columns]))
    (y0, x0, rgb0), (y1, x1, rgb1) = samples
    if not np.array_equal(rgb0, rgb1):
        return False
    return (any(np.array_equal(x0, x1 + step * scale) for step in range(-CARRIED_TOLERANCE, CARRIED_TOLERANCE + 1))
            and any(np.array_equal(y0, y1 + step * scale)
                    for step in range(-CARRIED_TOLERANCE, CARRIED_TOLERANCE + 1)))


def _carried_overlay(sprite, opaque, zone, inner):
    """Recouvrement de la pile (``sprite``, ``opaque`` : pixels de sa ``zone``) sur ``inner`` : indices des pixels de
    l'intérieur recouverts et leurs couleurs, ou ``None`` si la zone ne touche pas l'intérieur."""
    x0, y0 = max(inner.x, zone.x), max(inner.y, zone.y)
    x1, y1 = min(inner.right, zone.right), min(inner.bottom, zone.bottom)
    if x1 <= x0 or y1 <= y0:
        return None
    mask = opaque[y0 - zone.y:y1 - zone.y, x0 - zone.x:x1 - zone.x]
    colors = sprite[y0 - zone.y:y1 - zone.y, x0 - zone.x:x1 - zone.x]
    return (y0 - inner.y, x0 - inner.x), mask, colors


def carried_slot_thumbnail(hovered, parked, rect, scale, parked_xy, hovered_xy, *, style: MenuStyle = DEFAULT_STYLE,
                           tolerance=CARRIED_TOLERANCE):
    """Vignette **vérifiée** de la case ``rect`` survolée alors qu'une pile est **portée** (pose).

    Minecraft dessine la case, le voile de survol sur son intérieur, puis la pile portée par-dessus, au pointeur
    (``carried_zone``). La preuve est un modèle exact à partir de la seule trame de référence ``parked`` (pointeur garé
    en ``parked_xy`` : la pile y est dessinée) :

    - la pile portée est lue sur la référence : ses pixels sont ceux de sa zone qui diffèrent de la **même zone sur la
      trame survolée** (où la pile n'y est plus) ; au moins ``CARRIED_MIN_CELLS`` px GUI, et les zones de la
      référence et de la trame survolée ne se recouvrent pas ;
    - la case est **vide** sur la référence (remplissage uni ; fusion et échange ne sont pas prouvés : refusés) et la
      zone de la pile garée ne la touche pas ;
    - l'intérieur de la case sur la trame survolée égale **exactement** le voile appliqué à la référence, recouvert des
      pixels de la pile portée placée là où ``hovered_xy`` l'impose, à ``tolerance`` px GUI près (le reste de la pile,
      hors de la case, n'est pas contrôlé) ;
    - au moins ``CARRIED_MIN_VEIL_CELLS`` px GUI de la case, non recouverts par la pile, montrent le voile : sans voile
      visible, le survol n'est pas prouvé.

    ``Uncertain`` au moindre écart (autre pile, autre nombre, case non vide, pointeur loin de la case, absence de
    voile, info-bulle ou autre recouvrement). Rend ``slot_thumbnail(hovered, rect, scale)``."""
    if type(tolerance) is not int or not 0 <= tolerance <= 2:
        raise Uncertain("Pile portée : tolérance invalide.")
    inner = Rect(rect.x + scale, rect.y + scale, 16 * scale, 16 * scale)
    parked_zone, hovered_zone = carried_zone(parked_xy, scale), carried_zone(hovered_xy, scale)
    for zone in (inner, parked_zone, hovered_zone):
        if not zone.within(hovered.width, hovered.height):
            raise Uncertain("Pile portée : zone hors de la trame.")
    reach = Rect(hovered_zone.x - tolerance * scale, hovered_zone.y - tolerance * scale,
                 hovered_zone.width + 2 * tolerance * scale, hovered_zone.height + 2 * tolerance * scale)
    if _intersects(parked_zone, reach) or _intersects(parked_zone, inner):
        raise Uncertain("Pile portée : la pile garée recouvre la case survolée ou la pile survolée.")
    before_pixels, after_pixels = pixels_of(parked), pixels_of(hovered)
    sprite = before_pixels[parked_zone.y:parked_zone.bottom, parked_zone.x:parked_zone.right]
    background = after_pixels[parked_zone.y:parked_zone.bottom, parked_zone.x:parked_zone.right]
    opaque = (sprite != background).any(axis=2)
    if int(opaque.sum()) < CARRIED_MIN_CELLS * scale * scale:
        raise Uncertain("Pile portée : aucune pile lisible à l'emplacement du pointeur garé.")
    before = before_pixels[inner.y:inner.bottom, inner.x:inner.right]
    if not _all_in(before, [style.slot.fill], style.slot.tolerance):
        raise Uncertain("Pile portée : la case visée n'est pas vide sur la référence (fusion et échange non prouvés).")
    veiled = veil_pixels(before, style.hover_alpha)
    veil_seen = (veiled != before).any(axis=2)
    after = after_pixels[inner.y:inner.bottom, inner.x:inner.right]
    minimum = CARRIED_MIN_VEIL_CELLS * scale * scale
    shifts = sorted(((dx, dy) for dx in range(-tolerance, tolerance + 1) for dy in range(-tolerance, tolerance + 1)),
                    key=lambda shift: abs(shift[0]) + abs(shift[1]))
    for dx, dy in shifts:
        zone = Rect(hovered_zone.x + dx * scale, hovered_zone.y + dy * scale, hovered_zone.width, hovered_zone.height)
        overlay = _carried_overlay(sprite, opaque, zone, inner)
        if overlay is None:
            continue
        (iy, ix), mask, colors = overlay
        expected = veiled.copy()
        window = expected[iy:iy + mask.shape[0], ix:ix + mask.shape[1]]
        window[mask] = colors[mask]
        covered = np.zeros(before.shape[:2], dtype=bool)
        covered[iy:iy + mask.shape[0], ix:ix + mask.shape[1]] = mask
        if int((veil_seen & ~covered).sum()) >= minimum and np.array_equal(expected, after):
            return slot_thumbnail(hovered, rect, scale)
    raise Uncertain("Pile portée : intérieur de la case différent de la référence sous le voile et la pile portée "
                    "(autre pile, autre nombre, voile absent ou trop caché, case occupée ou recouverte).")


def hovered_target(reading: InterfaceReading, index, thumbnail) -> ClickTarget:
    """``ClickTarget`` de la case ``index`` sur une lecture de trame survolée, avec la vignette ``thumbnail`` établie
    par ``hovered_slot_thumbnail`` (``None`` si elle ne l'a pas été : la garde refusera). Le cadre de la case n'a pas à
    être vérifié sur cette trame (l'info-bulle peut en couvrir le bord) : la position vient du réseau de cases."""
    layout = reading.layout
    if layout is None or reading.menu is None or type(index) is not int or not 0 <= index < len(layout.slots):
        raise Uncertain("Aucune case à viser dans cette lecture.")
    rect = layout.slots[index]
    return ClickTarget(slot=index, cell=rect, point=rect.center, thumbnail=thumbnail)


def make_confirmation(captured: CapturedFrame, profile: ClientProfile, index, *, style: MenuStyle = DEFAULT_STYLE,
                      templates=DEFAULT_TEMPLATES) -> ClickConfirmation:
    """``ClickConfirmation`` d'une trame de confirmation : interface et empreinte du menu, centres des cases et
    vignette de la case ``index`` relus sur cette trame (géométrie seule, sans lecture du contenu)."""
    confirmation, _ = read_confirmation(captured, profile, index, style=style, templates=templates)
    return confirmation


def read_confirmation(captured: CapturedFrame, profile: ClientProfile, index, *, style: MenuStyle = DEFAULT_STYLE,
                      templates=DEFAULT_TEMPLATES) -> tuple[ClickConfirmation, InterfaceReading]:
    """Confirmation et lecture géométrique de la même trame, pour construire la cible sans seconde lecture."""
    if not isinstance(captured, CapturedFrame) or not isinstance(captured.window, WindowIdentity):
        raise Uncertain("Confirmation : trame capturée invalide.")
    reading = read_interface(captured.frame, profile, captured_at=captured.captured_at, cursor=captured.cursor,
                             style=style, templates=templates, contents=False)
    interface = reading.interface.value if reading.interface.ok else Interface.UNKNOWN
    menu = reading.menu
    centers = menu_slot_centers(menu) if menu is not None else ()
    thumbnail = reading.thumbnails.get(index) if type(index) is int else None
    confirmation = ClickConfirmation(seq=captured.seq, captured_at=captured.captured_at, window=captured.window,
                                     interface=interface, menu_fingerprint=menu.fingerprint if menu is not None else "",
                                     slot_centers=centers, thumbnail=thumbnail)
    return confirmation, reading

