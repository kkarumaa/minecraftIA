"""Géométrie des interfaces à cases (lot L4, section 6.A2 de docs/observation-ecran.md).

Reconnaît l'interface ouverte par sa **structure** et non par sa langue : réseau de cases au pas de
``18 x échelle`` (motif de biseau), puis disposition propre à chaque type (coffre simple ou double, inventaire
du joueur, établi, four). Implémente ``LayoutModel`` (``screen_reading``) avec des régions **mesurées sur la
trame**, jamais codées en dur pour une résolution : seuls des décalages en pixels d'interface (« px GUI »)
relatifs à une ancre mesurée sont définis, puis multipliés par l'échelle du profil.

Tout est hypothèse à qualifier sur 1.20.6 (couleurs du biseau, décalages, écarts entre blocs) : ``SlotStyle`` et
``MenuTemplate`` sont remplaçables. En cas de doute le résultat est « aucune interface reconnue » : une case dont
le cadre n'est pas retrouvé (infobulle, objet porté) reste **non vérifiée** et sa lecture est inconnue, jamais
vide.

numpy sert aux masques de couleur et aux sommes intégrales ; le module ne lit aucun fichier.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

import numpy as np

from .screen_contracts import Rect, frame_ok
from .screen_observation import Interface
from .screen_pixels import color_mask as _color_mask
from .screen_policy import CONTAINER_GAP
from .state import Uncertain

GUI_PITCH = 18  # pas des cases, en px GUI
SLOT_SIZE = 18
PLAYER_COLUMNS = 9
HOTBAR_DY = 58  # de la première ligne de l'inventaire à la barre rapide (3 x 18 + 4)
MIN_LATTICE_FRAMES = 9  # cadres au pas de 18 pour parler d'un menu à cases (une rangée au moins)
PANEL_PROBE_COLUMNS = (2, 4, 6)  # colonnes (px GUI du bord gauche du fond) qui servent à mesurer le haut du fond
PARK_OFFSET = (156, 9)  # point neutre dans le bandeau supérieur du fond, px GUI du coin du fond (hypothèse)
PANEL_BORDER = 3  # px GUI : liseré du fond (noir, blanc, gris foncé), jamais de la couleur du fond (mesuré en 1.20.6)
PANEL_ORIGIN = (7, 83)  # px GUI : ancre (cadre de la première case du joueur) depuis le coin du fond des types vanilla


def _color_ok(value):
    return (isinstance(value, tuple) and len(value) == 3 and all(type(v) is int and 0 <= v <= 255 for v in value))


@dataclass(frozen=True)
class SlotStyle:
    """Couleurs du biseau d'une case et du fond (hypothèse vanilla, à qualifier ; remplaçables par client).

    ``hover`` : remplissage d'une case vide survolée (surbrillance), ``None`` si inconnu. ``overdraw`` : couleurs
    qui peuvent recouvrir les bords clairs (ombre du texte de la quantité, dessinée sur le bas et la droite de la
    case) : ces bords sont acceptés s'ils ne contiennent que du clair et ces couleurs. ``tolerance`` : écart
    maximal par canal (0 = couleur exacte)."""

    dark: tuple = (55, 55, 55)
    light: tuple = (255, 255, 255)
    fill: tuple = (139, 139, 139)
    hover: tuple | None = (197, 197, 197)
    panel: tuple = (198, 198, 198)
    overdraw: tuple = ((62, 62, 62), (63, 63, 63), (252, 252, 252))
    tolerance: int = 0

    def __post_init__(self):
        if (not all(_color_ok(c) for c in (self.dark, self.light, self.fill, self.panel))
                or (self.hover is not None and not _color_ok(self.hover))
                or not isinstance(self.overdraw, tuple) or not all(_color_ok(c) for c in self.overdraw)
                or type(self.tolerance) is not int or not 0 <= self.tolerance <= 32):
            raise Uncertain("Style de case invalide.")


DEFAULT_SLOT_STYLE = SlotStyle()


def pixels_of(frame):
    """Vue (hauteur, largeur, 3) sur les octets de la trame, sans copie ; ``Uncertain`` si la trame est invalide."""
    if not frame_ok(frame):
        raise Uncertain("Trame invalide.")
    return np.frombuffer(frame.rgb, dtype=np.uint8, count=frame.width * frame.height * 3).reshape(
        frame.height, frame.width, 3)


def color_mask(pixels, color, tolerance=0):
    """Masque booléen des pixels de couleur ``color`` (à ``tolerance`` près par canal)."""
    return _color_mask(pixels, color, tolerance)


def _prefix(mask):
    """Somme intégrale (hauteur+1, largeur+1) d'un masque."""
    total = np.zeros((mask.shape[0] + 1, mask.shape[1] + 1), dtype=np.int32)
    np.cumsum(np.cumsum(mask, axis=0, dtype=np.int32), axis=1, out=total[1:, 1:])
    return total


def _box(prefix, ys, xs, y_off, x_off, box_h, box_w):
    """Somme du masque sur le rectangle de coin (ys + y_off, xs + x_off), pour des tableaux de coins."""
    y0, x0 = ys + y_off, xs + x_off
    y1, x1 = y0 + box_h, x0 + box_w
    return prefix[y1, x1] - prefix[y0, x1] - prefix[y1, x0] + prefix[y0, x0]


def _box_all(prefix, rows, cols, y_off, x_off, box_h, box_w):
    """Comme ``_box`` pour tous les coins d'une grille ``rows x cols`` (découpes, sans indexation avancée)."""
    y1, x1 = y_off + box_h, x_off + box_w
    return (prefix[y1:y1 + rows, x1:x1 + cols] - prefix[y_off:y_off + rows, x1:x1 + cols]
            - prefix[y1:y1 + rows, x_off:x_off + cols] + prefix[y_off:y_off + rows, x_off:x_off + cols])


def _candidate_window(pixels, scale, style):
    """Fenêtre ``(y0, x0, y1, x1)`` de la trame qui contient tous les cadres de case possibles, ou ``None`` si aucun
    n'est possible : la plus grande part des trames (vue de jeu) est écartée sans parcourir tous les pixels.

    Le bord haut d'un cadre est un bloc de ``scale`` lignes sur ``16 x scale`` colonnes de la couleur sombre ; il
    contient une ligne multiple de ``scale`` et 16 colonnes multiples de ``scale`` consécutives. Un cadre impose donc
    16 échantillons sombres consécutifs sur une ligne de la grille d'échantillonnage ``[::scale, ::scale]``, et les
    rangées et colonnes de ces échantillons bornent la position de son coin. Condition nécessaire seulement : le
    test complet reste celui de ``slot_frames``, sur la fenêtre."""
    height, width = pixels.shape[:2]
    need = (SLOT_SIZE - 2)  # colonnes d'échantillons (pas = scale) couvertes par le bord haut
    sample = color_mask(pixels[::scale, ::scale], style.dark, style.tolerance)
    if sample.shape[1] < need:
        return None
    counts = np.zeros((sample.shape[0], sample.shape[1] + 1), dtype=np.int16)
    np.cumsum(sample, axis=1, dtype=np.int16, out=counts[:, 1:])
    hits = (counts[:, need:] - counts[:, :-need]) == need  # hits[r, k] : échantillons k .. k + need - 1 sombres
    rows, columns = np.nonzero(hits)
    if rows.size == 0:
        return None
    y0 = max(0, int(rows.min()) * scale - scale + 1)
    x0 = max(0, int(columns.min()) * scale - 2 * scale + 1)
    y1 = min(height, int(rows.max()) * scale + SLOT_SIZE * scale)
    x1 = min(width, int(columns.max()) * scale - scale + SLOT_SIZE * scale)
    return y0, x0, y1, x1


def slot_frames(frame, scale, style=DEFAULT_SLOT_STYLE):
    """Origines (x, y) des cadres de case détectés par leur biseau, triées par ligne puis colonne.

    Un cadre de ``18 x échelle`` pixels a un bord haut et gauche sombres et un bord bas et droit clairs, de
    l'épaisseur d'un pixel d'interface. Seul le **cœur** de chaque bord (sans les coins) est exigé, car les
    coins varient selon les packs ; les bords clairs peuvent porter l'ombre du texte de la quantité
    (``SlotStyle.overdraw``). Le contenu de la case n'est pas examiné."""
    if type(scale) is not int or scale < 1:
        raise Uncertain("Échelle invalide.")
    pixels = pixels_of(frame)
    height, width = pixels.shape[:2]
    size, core = SLOT_SIZE * scale, (SLOT_SIZE - 2) * scale
    if width < size or height < size:
        return ()
    window = _candidate_window(pixels, scale, style)
    if window is None:
        return ()
    top_y, top_x, bottom_y, right_x = window
    pixels = pixels[top_y:bottom_y, top_x:right_x]
    rows, cols = pixels.shape[0] - size + 1, pixels.shape[1] - size + 1
    if rows < 1 or cols < 1:
        return ()
    dark = _prefix(color_mask(pixels, style.dark, style.tolerance))
    # Bord haut : filtre bon marché sur tous les coins possibles, les autres bords ne sont testés que sur les restes.
    top = _box_all(dark, rows, cols, 0, scale, scale, core) == scale * core
    ys, xs = np.nonzero(top)
    if ys.size == 0:
        return ()
    keep = _box(dark, ys, xs, scale, 0, core, scale) == core * scale
    ys, xs = ys[keep], xs[keep]
    if ys.size == 0:
        return ()
    edge = color_mask(pixels, style.light, style.tolerance)
    for color in style.overdraw:
        edge |= color_mask(pixels, color, style.tolerance)
    light = _prefix(edge)
    keep = ((_box(light, ys, xs, (SLOT_SIZE - 1) * scale, scale, scale, core) == scale * core)
            & (_box(light, ys, xs, scale, (SLOT_SIZE - 1) * scale, core, scale) == core * scale))
    ys, xs = ys[keep] + top_y, xs[keep] + top_x
    found = sorted(zip(ys.tolist(), xs.tolist(), strict=True))
    return tuple((x, y) for y, x in found)


def lattice_frames(frames, scale):
    """Cadres qui ont au moins un voisin exactement au pas de 18 x échelle (colonne ou rangée)."""
    pitch, known = GUI_PITCH * scale, set(frames)
    return tuple(f for f in frames if any((f[0] + dx, f[1] + dy) in known
                                          for dx, dy in ((pitch, 0), (-pitch, 0), (0, pitch), (0, -pitch))))


# ---------------------------------------------------------------------------------------------------
# Dispositions par type d'interface (px GUI relatifs à l'ancre)
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class SlotSpec:
    """Un cadre de case : coin haut-gauche relatif à l'ancre, en px GUI.

    ``framed`` : le cadre suit le biseau standard et doit être retrouvé pour vérifier la case. ``False`` pour les
    cases de résultat, dont le cadre peut être d'un autre dessin : leur position vient de l'ancre seulement."""

    dx: int
    dy: int
    framed: bool = True
    role: str = ""


@dataclass(frozen=True)
class MenuTemplate:
    """Disposition d'un type d'interface. ``slots`` suit l'ordre des indices : conteneur d'abord, puis les 36
    cases du joueur (27 de l'inventaire en rangées, puis la barre rapide). L'ancre est le cadre haut-gauche de
    l'inventaire principal du joueur, présent dans toutes les interfaces prises en charge."""

    name: str
    kind: Interface
    slots: tuple[SlotSpec, ...]
    gui: tuple[int, int, int, int]  # dx, dy, largeur, hauteur du fond
    title: tuple[int, int, int]  # dx, dy, largeur de la bande du titre
    arrow: tuple[int, int, int, int] | None = None  # four : flèche de progression (dx, dy, largeur, hauteur)
    flame: tuple[int, int, int, int] | None = None  # four : flamme du combustible (dx, dy, largeur, hauteur)
    # Décor dessiné **par le jeu** sur le fond (silhouette du joueur, bouton du livre de recettes, flamme) : rectangles
    # (dx, dy, largeur, hauteur) en px GUI relatifs à l'ancre, hypothèses vanilla 1.20.6 à qualifier. Leurs pixels ne
    # prouvent jamais un objet porté (``screen_menus._read_cursor``).
    decor: tuple[tuple[int, int, int, int], ...] = ()

    def __post_init__(self):
        if len(self.slots) < 36 + 1 or any(not isinstance(s, SlotSpec) for s in self.slots):
            raise Uncertain("Disposition d'interface invalide.")
        if (not isinstance(self.decor, tuple)
                or any(not (isinstance(r, tuple) and len(r) == 4 and all(type(v) is int for v in r)
                            and r[2] > 0 and r[3] > 0) for r in self.decor)):
            raise Uncertain("Disposition d'interface : décor invalide.")

    @property
    def container_size(self):
        return len(self.slots) - 36

    @property
    def parking(self):
        """Point neutre (relatif à l'ancre) où garer le curseur : bandeau supérieur du fond, à droite du titre."""
        return self.gui[0] + PARK_OFFSET[0], self.gui[1] + PARK_OFFSET[1]


def _player_slots():
    main = [SlotSpec(GUI_PITCH * (i % 9), GUI_PITCH * (i // 9), True, "main") for i in range(27)]
    hotbar = [SlotSpec(GUI_PITCH * i, HOTBAR_DY, True, "hotbar") for i in range(9)]
    return tuple(main + hotbar)


def chest_template(rows, gap=CONTAINER_GAP):
    """Coffre à ``rows`` rangées de 9 et écart ``gap`` entre les deux blocs de cases (13 px GUI en vanilla 1.20.6)."""
    top = -(GUI_PITCH * rows + gap)
    container = tuple(SlotSpec(GUI_PITCH * (i % 9), top + GUI_PITCH * (i // 9), True, "container")
                      for i in range(rows * 9))
    gui_dy = top - 17  # premier biseau à (7, 17) du coin du panneau en vanilla 1.20.6
    return MenuTemplate(name=f"chest{rows * 9}", kind=Interface.CHEST, slots=container + _player_slots(),
                        gui=(-7, gui_dy, 176, 101 + GUI_PITCH * rows + gap), title=(1, gui_dy + 6, 160))


def _panel_rect(x, y, width, height):
    """Rectangle donné en px GUI depuis le coin du fond, converti en px GUI relatifs à l'ancre."""
    return x - PANEL_ORIGIN[0], y - PANEL_ORIGIN[1], width, height


# Décor vanilla 1.20.6 (coordonnées du fond) : silhouette du joueur (26, 8, 49 x 70) et bouton du livre de recettes
# (104, 61, 20 x 18) dans l'inventaire ; bouton du livre dans l'établi (5, 35) et le four (20, 49), flamme du four
# (56, 36, 14 x 14). Le fond baké du jeu y est noir ou un sprite : jamais un objet.
INVENTORY_DECOR = (_panel_rect(26, 8, 49, 70), _panel_rect(104, 61, 20, 18))
CRAFTING_DECOR = (_panel_rect(5, 35, 20, 18),)
FURNACE_DECOR = (_panel_rect(20, 49, 20, 18), _panel_rect(56, 36, 14, 14))


def _inventory_template():
    container = ((SlotSpec(146, -56, False, "result"),)
                 + tuple(SlotSpec(90 + 18 * (i % 2), -66 + 18 * (i // 2), True, "craft") for i in range(4))
                 + tuple(SlotSpec(0, -76 + 18 * i, True, "armor") for i in range(4))
                 + (SlotSpec(69, -22, True, "offhand"),))
    return MenuTemplate("inventory", Interface.INVENTORY, container + _player_slots(), (-7, -83, 176, 166),
                        (90, -77, 72), decor=INVENTORY_DECOR)


def _crafting_template():
    container = (SlotSpec(116, -49, False, "result"),) + tuple(
        SlotSpec(22 + 18 * (i % 3), -67 + 18 * (i // 3), True, "craft") for i in range(9))
    return MenuTemplate("crafting", Interface.CRAFTING, container + _player_slots(), (-7, -83, 176, 166),
                        (21, -77, 100), decor=CRAFTING_DECOR)


def _furnace_template():
    container = (SlotSpec(48, -67, True, "input"), SlotSpec(48, -31, True, "fuel"),
                 SlotSpec(108, -49, False, "output"))
    return MenuTemplate("furnace", Interface.FURNACE, container + _player_slots(), (-7, -83, 176, 166),
                        (1, -77, 160), arrow=(72, -49, 24, 17), flame=_panel_rect(56, 36, 14, 14),
                        decor=FURNACE_DECOR)


DEFAULT_TEMPLATES = (chest_template(3), chest_template(6), _inventory_template(), _crafting_template(),
                     _furnace_template())


# ---------------------------------------------------------------------------------------------------
# Mesure
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class MeasuredLayout:
    """``LayoutModel`` mesuré sur une trame : type reconnu, cases et régions en pixels client.

    ``verified[i]`` : le cadre de la case ``i`` a été retrouvé (ou la case n'a pas de cadre standard). Une case non
    vérifiée (infobulle, objet porté, pack inconnu) ne doit jamais être lue comme vide."""

    kind: Interface
    template: MenuTemplate
    scale: int
    size: tuple[int, int]
    anchor: tuple[int, int]
    slots: tuple[Rect, ...]
    verified: tuple[bool, ...]
    regions: Mapping[str, Rect] = field(default_factory=dict)
    matched: int = 0  # cadres standard retrouvés
    expected: int = 0  # cadres standard attendus
    decor: tuple[Rect, ...] = ()  # décor du jeu sur le fond (``MenuTemplate.decor``), en pixels client

    @property
    def border(self):
        """Liseré du fond (``PANEL_BORDER`` px GUI) : bande extérieure de la région ``gui``, ou ``None``."""
        gui = self.regions.get("gui")
        return (gui, PANEL_BORDER * self.scale) if gui is not None else None

    def __post_init__(self):
        object.__setattr__(self, "regions", MappingProxyType(dict(self.regions)))

    def region(self, name):
        return self.regions.get(name)

    def slot_rects(self, kind):
        return self.slots if kind is self.kind else ()

    @property
    def container_size(self):
        return self.template.container_size

    @property
    def unverified(self):
        return tuple(i for i, ok in enumerate(self.verified) if not ok)


@dataclass(frozen=True)
class LayoutResult:
    """Résultat de ``measure_layout`` : ``layout`` ou ``None`` avec la raison.

    ``reason`` : ``ok``, ``no_slot_frames`` (aucun réseau de cases : écran sans menu à cases), ``no_template``
    (réseau de cases mais disposition inconnue : géométrie non standard), ``ambiguous`` (plusieurs types
    possibles), ``panel_mismatch`` (le fond ne correspond pas à la disposition), ``outside_window``."""

    layout: MeasuredLayout | None
    frames: int
    lattice: int
    reason: str


def measure_layout(frame, scale, *, style=DEFAULT_SLOT_STYLE, templates=DEFAULT_TEMPLATES, min_match=0.5):
    """Reconnaît l'interface à cases ouverte sur ``frame`` ; ne devine jamais (ambigu ou inconnu ⇒ ``None``).

    Un type est retenu si au moins ``min_match`` de ses cadres standard sont retrouvés, dont ``min_match`` de ceux
    qui le distinguent des autres (hors inventaire principal et barre rapide), si aucun cadre inexpliqué ne se
    trouve dans son fond et si le haut du fond mesuré (couleur du fond, colonnes de la marge gauche) est à la
    hauteur prévue. Pour les coffres, les deux marges latérales doivent aussi être à la position prévue.
    Plusieurs types ou ancres également bons ⇒ ``ambiguous``."""
    pixels = pixels_of(frame)
    height, width = pixels.shape[:2]
    frames = slot_frames(frame, scale, style)
    lattice = lattice_frames(frames, scale)
    if len(lattice) < MIN_LATTICE_FRAMES:
        return LayoutResult(None, len(frames), len(lattice), "no_slot_frames")
    found = set(frames)
    pitch = GUI_PITCH * scale
    keys = ((0, 0), (8 * pitch, 0), (0, HOTBAR_DY * scale), (8 * pitch, HOTBAR_DY * scale))
    anchors = {(fx - kx, fy - ky) for fx, fy in lattice for kx, ky in keys}
    players = _player_slots()
    good_anchors = [a for a in sorted(anchors)
                    if sum((a[0] + p.dx * scale, a[1] + p.dy * scale) in found for p in players) >= 18]
    best, best_score, tie, reason = None, 0, False, "no_template"
    for anchor in good_anchors:
        for template in templates:
            verdict = _score(template, anchor, scale, found, pixels, style, min_match)
            if verdict is None:
                continue
            if isinstance(verdict, str):
                if reason == "no_template":
                    reason = verdict
                continue
            if verdict > best_score:
                best, best_score, tie = (template, anchor), verdict, False
            elif verdict == best_score and best is not None and (template.name, anchor) != (best[0].name, best[1]):
                tie = True
    if best is None:
        return LayoutResult(None, len(frames), len(lattice), reason)
    if tie:
        return LayoutResult(None, len(frames), len(lattice), "ambiguous")
    layout = _build(best[0], best[1], scale, (width, height), found, best_score)
    if layout is None:
        return LayoutResult(None, len(frames), len(lattice), "outside_window")
    return LayoutResult(layout, len(frames), len(lattice), "ok")


def _score(template, anchor, scale, found, pixels, style, min_match):
    """Nombre de cadres retrouvés, ``None`` si le type est écarté, ou un motif (``str``) si écarté pour fond."""
    framed = [s for s in template.slots if s.framed]
    positions = {(anchor[0] + s.dx * scale, anchor[1] + s.dy * scale) for s in template.slots}
    matched = sum((anchor[0] + s.dx * scale, anchor[1] + s.dy * scale) in found for s in framed)
    if matched < min_match * len(framed):
        return None
    distinct = [s for s in template.slots[:template.container_size] if s.framed]
    if distinct and sum((anchor[0] + s.dx * scale, anchor[1] + s.dy * scale) in found for s in distinct) \
            < min_match * len(distinct):
        return None
    gx, gy, gw, gh = template.gui
    left, top = anchor[0] + gx * scale, anchor[1] + gy * scale
    right, bottom = left + gw * scale, top + gh * scale
    if any(left <= x < right and top <= y < bottom and (x, y) not in positions for x, y in found):
        return None  # cadre inexpliqué dans le fond : disposition différente
    if not _panel_top_ok(pixels, template, anchor, scale, style):
        return "panel_mismatch"
    if template.kind is Interface.CHEST and not _chest_panel_sides_ok(pixels, left, top, right, scale, style):
        return "panel_mismatch"
    return matched


def _chest_panel_sides_ok(pixels, left, top, right, scale, style):
    """Confirme les deux bords du panneau, même si une partie du bandeau est couverte.

    Chaque marge doit montrer le fond du panneau côté intérieur et une autre couleur juste à l'extérieur.
    Si le bandeau est masqué, une bande continue dans la marge des premières cases fournit un autre témoin.
    Le motif répété des cases ne suffit pas à exclure une ancre décalée d'une colonne.
    """
    header = slice(5 * scale, 10 * scale)
    lower = slice(28 * scale, 36 * scale)
    stop = top + lower.stop
    height, width = pixels.shape[:2]
    if not (0 < left < right < width and 0 <= top < stop <= height):
        return False
    outside_left, outside_right = pixels[top:stop, left - 1:left], pixels[top:stop, right:right + 1]
    inside_left = pixels[top:stop, left + 5 * scale:left + 7 * scale]
    inside_right = pixels[top:stop, right - 7 * scale:right - 5 * scale]
    for inside, outside in ((inside_left, outside_left), (inside_right, outside_right)):
        internal = color_mask(inside, style.panel, style.tolerance).all(axis=1)
        external = color_mask(outside, style.panel, style.tolerance)[:, 0]
        edge = internal & ~external
        if np.count_nonzero(edge[header]) >= 2 * scale:
            continue
        # Un fond continu de part et d'autre du bord prévu contredit l'ancre ; le repli suppose un bandeau illisible.
        if np.count_nonzero(internal[header] & external[header]) >= 2 * scale or not edge[lower].all():
            return False
    return True


def _panel_top_ok(pixels, template, anchor, scale, style):
    """Le haut du fond, mesuré dans la marge gauche, est à la hauteur prévue (au moins 2 colonnes sur 3).

    Part d'un point sûrement dans le fond (8 px GUI sous le haut prévu) et remonte tant que le pixel est de la
    couleur du fond ; l'arrêt doit tomber à moins de 4 px GUI du haut prévu. Un type dont le haut prévu est dans le
    décor, ou un fond interrompu par une infobulle sur la plupart des colonnes, est refusé."""
    height, width = pixels.shape[:2]
    gx, gy = template.gui[0], template.gui[1]
    left, top = anchor[0] + gx * scale, anchor[1] + gy * scale
    start = top + 8 * scale
    agree = 0
    for column in PANEL_PROBE_COLUMNS:
        x = left + column * scale
        if not (0 <= x < width and 0 <= start < height):
            continue
        column_pixels = pixels[:start + 1, x]
        mask = color_mask(column_pixels[:, None, :], style.panel, style.tolerance)[:, 0]
        if not mask[start]:
            continue
        stops = np.flatnonzero(~mask)
        measured = int(stops[-1]) + 1 if stops.size else 0
        if abs(measured - top) <= 4 * scale:
            agree += 1
    return agree >= 2


def _build(template, anchor, scale, size, found, matched):
    rects, verified = [], []
    for spec in template.slots:
        x, y = anchor[0] + spec.dx * scale, anchor[1] + spec.dy * scale
        rect = Rect(x, y, SLOT_SIZE * scale, SLOT_SIZE * scale)
        if not rect.within(*size):
            return None
        rects.append(rect)
        verified.append(True if not spec.framed else (x, y) in found)
    gx, gy, gw, gh = template.gui
    gui = Rect(anchor[0] + gx * scale, anchor[1] + gy * scale, gw * scale, gh * scale)
    tx, ty, tw = template.title
    title = Rect(anchor[0] + tx * scale, anchor[1] + ty * scale, tw * scale, 8 * scale)
    px, py = template.parking
    park_x, park_y = anchor[0] + px * scale, anchor[1] + py * scale
    # Zone de 16 x 16 px GUI qu'un objet porté occuperait si le curseur est au point de stationnement.
    park = Rect((park_x // scale - 8) * scale, (park_y // scale - 8) * scale, 16 * scale, 16 * scale)
    regions = {"gui": gui, "title": title, "park": park}
    if template.arrow is not None:
        ax, ay, aw, ah = template.arrow
        regions["arrow"] = Rect(anchor[0] + ax * scale, anchor[1] + ay * scale, aw * scale, ah * scale)
    if template.flame is not None:
        lx, ly, lw, lh = template.flame
        regions["flame"] = Rect(anchor[0] + lx * scale, anchor[1] + ly * scale, lw * scale, lh * scale)
    if not all(r.within(*size) for r in regions.values()):
        return None
    framed = sum(1 for s in template.slots if s.framed)
    decor = tuple(Rect(anchor[0] + dx * scale, anchor[1] + dy * scale, w * scale, h * scale)
                  for dx, dy, w, h in template.decor)
    return MeasuredLayout(template.kind, template, scale, size, anchor, tuple(rects), tuple(verified), regions,
                          matched, framed, decor)
