"""Effets utiles lus à l'écran et leur durée (SUB-01, docs/eau-et-bateaux.md, tâche D1). Module pur : aucune capture,
aucune entrée.

Deux lectures se complètent :

- **inventaire ouvert** (``read_panel``) : le client dessine, à droite du fond, un panneau par effet : son icône et sa
  durée. C'est la seule source d'une durée ;
- **vue de jeu** (``read_icons``) : une rangée d'icônes en haut à droite, sans durée. Elle dit seulement que l'effet est
  encore là. F3 est dessiné par-dessus : un texel peut donc être vu à travers le fond translucide d'une ligne, ou caché
  par un glyphe.

``EffectBook`` les réunit : une durée lue vieillit avec l'horloge et ne vaut que tant que l'icône est revue. Icône
disparue, lecture ancienne, douteuse ou absente : l'effet est **absent**, sans mémoire, jusqu'à une nouvelle lecture de
l'inventaire. Le client fait clignoter l'icône pendant les dix dernières secondes : elle n'est alors plus reconnue.

Géométrie, couleurs et délais viennent du client 1.20.6 **de mémoire** : tout est **à qualifier** en jeu.
"""

import math
import re
from collections import Counter

import numpy as np

from .screen_contracts import Rect, frame_ok
from .screen_f3 import find_toasts
from .screen_layout import pixels_of
from .screen_text import TextStyle
from .state import Uncertain

WATER_BREATHING, NIGHT_VISION, DOLPHINS_GRACE = "water_breathing", "night_vision", "dolphins_grace"
CONDUIT_POWER, FIRE_RESISTANCE = "conduit_power", "fire_resistance"
EFFECTS = (WATER_BREATHING, NIGHT_VISION, DOLPHINS_GRACE, CONDUIT_POWER, FIRE_RESISTANCE)
MINING_FATIGUE = "mining_fatigue"  # effet néfaste (D8) : lu à part par ``read_fatigue``, jamais parmi ``EFFECTS``
HARMFUL = (MINING_FATIGUE,)

DIVE_MARGIN = 10.0  # s retirées à la durée restante (cahier) ; l'icône clignote sous cette durée
ICON_MAX_AGE = 0.5  # s : au-delà, l'icône vue ne prouve plus rien (à qualifier avec la cadence des lectures)
DURATION_MAX_AGE = 120.0  # s : au-delà, la durée doit être relue dans l'inventaire (à qualifier)

ICON = 18  # côté d'une icône d'effet (texels)
MIN_OPAQUE = 40  # texels opaques au moins : une icône presque vide ne prouverait rien
TOLERANCE = 4  # écart maximal par canal (à qualifier)
# Vue de jeu, px d'interface : cases de 25 depuis le bord droit, première rangée (effets bénéfiques) à y = 1.
HUD_PITCH, HUD_ROW, HUD_INSET, HUD_SLOTS = 25, 1, 3, 8
HUD_BAND = HUD_ROW + HUD_INSET + ICON + 2  # hauteur utile de la bande du haut
# Effets néfastes (D8) : seconde rangée, 26 plus bas. Les deux rangées sont cherchées : une icône vue n'importe où
# compte. La bande couvre deux bulles (toasts) entières, qui cacheraient les icônes sans laisser de trace.
HUD_ROWS, HARMFUL_BAND = (HUD_ROW, HUD_ROW + 26), 64
FIT_TEXELS, FIT_CONTRAST, FIT_ALPHA, FIT_ROWS = 6, 16, 0.08, 4  # icône peut-être là, mêlée au fond (``_maybe``)
VEIL_COLOR, VEIL_ALPHA = 80, 0x90 / 255  # fond d'une ligne de F3 (0x90505050)
MIN_VISIBLE = 0.5  # part des texels opaques qu'aucun glyphe de F3 ne cache
# Inventaire, px d'interface depuis le coin haut-droit du fond : grand panneau de 120 de large.
PANEL_GAP, PANEL_WIDTH, PANEL_ICON = 2, 120, (6, 7)
PANEL_TEXT = (28, 16, 88)  # x, y et largeur de la durée
PANEL_SPAN = 140  # hauteurs essayées sous le haut du fond : le pas des panneaux dépend de leur nombre
DURATION_STYLE = TextStyle(color=(126, 126, 126), shadow=(31, 31, 31), tolerance=2)
DURATION_ALPHABET = "0123456789:"
DURATION = re.compile(r"(?:(\d{1,2}):)?([0-5]?\d):([0-5]\d)")
SPRITES = "assets/minecraft/textures/mob_effect/"
MAX_TEXTURE_BYTES = 1 << 16


def sprite_path(name):
    return f"{SPRITES}{name}.png"


class EffectSprites:
    """Icônes des effets utiles : ``{nom: tableau (18, 18, 4) RVBA}``. Une icône d'une autre taille ou presque
    transparente est ignorée : l'effet reste alors toujours absent. ``harmful`` : celles de ``HARMFUL``, à part ; sans
    elles, un effet néfaste est inconnu, jamais absent."""

    def __init__(self, sprites=None):
        self.icons, self.harmful = {}, {}
        for name, value in (sprites or {}).items():
            array = np.array(value, dtype=np.uint8)
            kept = self.icons if name in EFFECTS else self.harmful if name in HARMFUL else None
            if (kept is not None and array.shape == (ICON, ICON, 4)
                    and (array[:, :, 3] == 255).sum() >= MIN_OPAQUE):
                kept[name] = array[:, :, :3].astype(np.int16), array[:, :, 3] == 255

    def __len__(self):
        return len(self.icons)


def build_effects(read, decode):
    """``EffectSprites`` des ressources du client (``read(chemin)`` rend des octets ou ``None``, ``decode`` une
    ``PixelSheet``). Une icône absente ou illisible est ignorée."""
    found = {}
    for name in EFFECTS + HARMFUL:
        try:
            raw = read(sprite_path(name))
            if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_TEXTURE_BYTES:
                continue
            sheet = decode(bytes(raw))
        except (Uncertain, OSError, ValueError):
            continue
        if (sheet.width, sheet.height, sheet.channels) == (ICON, ICON, 4):
            found[name] = np.frombuffer(sheet.data, dtype=np.uint8).reshape(ICON, ICON, 4)
    return EffectSprites(found)


def _icon_at(pixels, x, y, scale, icons, ink=None):
    """Nom de l'unique icône de ``icons`` reconnue au point ``(x, y)`` (px client), ou ``None``. ``ink`` : couleur du
    texte de F3 ; donnée, un texel peut être vu sous le fond de F3 ou caché par un glyphe."""
    size = ICON * scale
    if x < 0 or y < 0 or y + size > pixels.shape[0] or x + size > pixels.shape[1]:
        return None
    block = pixels[y:y + size, x:x + size].astype(np.int16).reshape(ICON, scale, ICON, scale, 3)
    seen = block[:, 0, :, 0, :]
    uniform = (block == seen[:, None, :, None, :]).all(axis=(1, 3, 4))
    names = []
    for name, (rgb, opaque) in icons.items():
        shown = (np.abs(seen - rgb) <= TOLERANCE).all(axis=-1)
        if ink is None:
            matched = (uniform & shown)[opaque].all()
        else:
            veiled = rgb * (1 - VEIL_ALPHA) + VEIL_COLOR * VEIL_ALPHA
            hidden = (seen == np.array(ink, dtype=np.int16)).all(axis=-1)
            shown = (shown | (np.abs(seen - veiled) <= TOLERANCE).all(axis=-1)) & ~hidden
            matched = ((uniform & (shown | hidden))[opaque].all()
                       and shown[opaque].sum() >= MIN_VISIBLE * opaque.sum())
        if matched:
            names.append(name)
    return names[0] if len(names) == 1 else None


def read_icons(frame, scale, sprites, ink):
    """Effets dont l'icône est reconnue en vue de jeu. ``frame`` : bande du haut de la fenêtre, sur toute sa largeur.
    Une icône vue deux fois est contradictoire : absente."""
    if not frame_ok(frame) or type(scale) is not int or scale < 1:
        return frozenset()
    pixels, width = pixels_of(frame), -(-frame.width // scale)
    seen = Counter(_icon_at(pixels, (width - HUD_PITCH * slot + HUD_INSET) * scale, (HUD_ROW + HUD_INSET) * scale,
                            scale, sprites.icons, ink) for slot in range(1, HUD_SLOTS + 1))
    return frozenset(name for name, count in seen.items() if name is not None and count == 1)


def read_fatigue(frame, scale, sprites, ink):
    """Fatigue de minage en vue de jeu : ``True`` si son icône est reconnue une seule fois, ``False`` si aucune place
    ne peut la porter, ``None`` sinon. ``frame`` : bande du haut de la fenêtre, haute d'au moins ``HARMFUL_BAND``.
    Icône à demi cachée, altérée ou qui clignote, bulle par-dessus : **inconnue**, jamais absente."""
    icon = sprites.harmful.get(MINING_FATIGUE)
    if (icon is None or not frame_ok(frame) or type(scale) is not int or scale < 1
            or frame.height < HARMFUL_BAND * scale):
        return None
    pixels, width = pixels_of(frame), -(-frame.width // scale)
    places = [((width - HUD_PITCH * slot + HUD_INSET) * scale, (row + HUD_INSET) * scale)
              for row in HUD_ROWS for slot in range(1, HUD_SLOTS + 1) if width - HUD_PITCH * slot + HUD_INSET >= 0]
    found = sum(_icon_at(pixels, x, y, scale, {MINING_FATIGUE: icon}, ink) is not None for x, y in places)
    if found == 1:
        return True
    if found or find_toasts(frame, scale) or any(_maybe(pixels, x, y, scale, *icon, ink) for x, y in places):
        return None
    return False


def _maybe(pixels, x, y, scale, rgb, opaque, ink):
    """L'icône est-elle **peut-être** à cette place ? Oui si trop peu de texels se voient pour le nier, si la moitié
    des texels vus sont les siens, ou si la moitié des rangées sont un mélange d'elle et d'un fond uni : une icône qui
    clignote, ou vue sous le voile de F3, reste une fonction affine de ses couleurs."""
    size = ICON * scale
    seen = pixels[y:y + size:scale, x:x + size:scale].astype(np.int16)
    visible = opaque & ~(seen == np.array(ink, dtype=np.int16)).all(axis=-1)
    veiled = rgb * (1 - VEIL_ALPHA) + VEIL_COLOR * VEIL_ALPHA
    same = (np.abs(seen - rgb) <= TOLERANCE).all(axis=-1) | (np.abs(seen - veiled) <= TOLERANCE).all(axis=-1)
    if 2 * same[visible].sum() >= visible.sum():
        return True
    judged = fitting = 0
    for row in range(ICON):
        known = visible[row]
        if known.sum() < FIT_TEXELS:
            continue
        drawn, shown = rgb[row][known].astype(float), seen[row][known].astype(float)
        drawn, shown = drawn - drawn.mean(axis=0), shown - shown.mean(axis=0)
        if np.abs(drawn).max() < FIT_CONTRAST:
            continue  # rangée unie : elle ressemblerait à n'importe quel fond uni
        judged += 1
        alpha = (drawn * shown).sum() / (drawn * drawn).sum()
        fitting += bool(alpha >= FIT_ALPHA and np.abs(shown - alpha * drawn).max() <= TOLERANCE)
    return judged < FIT_ROWS or 2 * fitting >= judged


def parse_duration(text):
    """Secondes d'une durée ``mm:ss`` ou ``hh:mm:ss``, ou ``None``."""
    match = DURATION.fullmatch(text)
    if match is None:
        return None
    hours, minutes, seconds = (int(value or 0) for value in match.groups())
    return hours * 3600 + minutes * 60 + seconds


def read_panel(frame, gui, scale, sprites, reader, *, captured_at):
    """``{effet: secondes}`` lus à droite du fond ``gui`` de l'inventaire. Un effet n'y figure que si son icône est
    entière et sa durée lue sans aucun doute. ``reader`` : ``TemplateGlyphReader`` au style ``DURATION_STYLE``. Sans la
    place d'un grand panneau, le client n'écrit aucune durée : ``None``, rien ne peut être lu."""
    left = gui.right + PANEL_GAP * scale
    if not frame_ok(frame) or not len(sprites) or left + PANEL_WIDTH * scale > frame.width:
        return None
    pixels, found, twice = pixels_of(frame), {}, set()
    dx, dy, width = PANEL_TEXT
    for row in range(PANEL_SPAN):
        top = gui.y + row * scale
        name = _icon_at(pixels, left + PANEL_ICON[0] * scale, top + PANEL_ICON[1] * scale, scale, sprites.icons)
        if name is None:
            continue
        if name in found:
            twice.add(name)
        area = Rect(left + dx * scale, top + dy * scale, width * scale, reader.line_height)
        text = reader.read_text(frame, area, captured_at=captured_at, alphabet=DURATION_ALPHABET)
        found[name] = parse_duration(text.value) if text.ok else None
    return {name: seconds for name, seconds in found.items() if seconds is not None and name not in twice}


class EffectBook:
    """Effets prouvés de la session. Sans ``note_icons`` récent, aucun effet n'est présent."""

    def __init__(self):
        self.forget()

    def forget(self):
        self.durations, self.seen, self.session = {}, {}, None

    def note_panel(self, found, at, session=None):
        """Durées lues dans l'inventaire à l'heure ``at`` ; elles remplacent tout. ``None`` : lecture manquée."""
        self.forget()
        if found is not None:
            self.durations = {name: (seconds, at) for name, seconds in found.items()}
            self.seen, self.session = dict.fromkeys(found, at), session

    def note_icons(self, names, at):
        """Icônes vues en jeu. Un effet dont l'icône manque est oublié : la revoir ne rend pas sa durée."""
        for name in list(self.durations):
            if name in names:
                self.seen[name] = at
            else:
                del self.durations[name], self.seen[name]

    def remaining(self, name, now):
        """Secondes restantes de l'effet, ou ``None`` : absent, plus vu, ou durée trop ancienne."""
        if name not in self.durations:
            return None
        seconds, at = self.durations[name]
        if not 0 <= now - at <= DURATION_MAX_AGE or not 0 <= now - self.seen[name] <= ICON_MAX_AGE:
            return None
        left = seconds - (now - at)
        return left if math.isfinite(left) and left > 0 else None

    def deadline(self, name, now):
        """Heure jusqu'à laquelle l'effet compte : fin prévue moins ``DIVE_MARGIN`` ; ``None`` s'il ne compte plus."""
        left = self.remaining(name, now)
        return None if left is None or left <= DIVE_MARGIN else now + left - DIVE_MARGIN


__all__ = ["CONDUIT_POWER", "DIVE_MARGIN", "DOLPHINS_GRACE", "DURATION_MAX_AGE", "DURATION_STYLE", "EFFECTS",
           "FIRE_RESISTANCE", "HARMFUL", "HARMFUL_BAND", "HUD_BAND", "ICON_MAX_AGE", "MINING_FATIGUE", "NIGHT_VISION",
           "WATER_BREATHING", "EffectBook", "EffectSprites", "build_effects", "parse_duration", "read_fatigue",
           "read_icons", "read_panel", "sprite_path"]
