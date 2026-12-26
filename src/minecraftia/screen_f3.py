"""Lecture de l'écran F3, recoupements et ouverture de F3 (lot L3, sections 1.5, 2.2, 4.1 et 1.8 de
docs/observation-ecran.md).

À partir d'une trame (``FrameLike``) et du ``ClientProfile``, ``read_f3`` lit les lignes de F3 par gabarits
(``screen_text``), en extrait position, orientation, dimension, bloc visé et type, et produit des ``Field``
validés ou inconnus : **une valeur non validée n'est jamais devinée**. Le module distingue explicitement
``f3_closed`` (aucun texte F3, certain) et ``reduced_debug_info`` (F3 ouvert sans les lignes de position et de bloc
visé) par des ``Problem`` ; une zone recouverte ou un glyphe ambigu donne ``UNREADABLE``, jamais ``MASKED``.

Les formats des lignes, la géométrie (``F3Geometry``) et le style du texte (``F3_STYLE``) par défaut sont **mesurés
sur une capture réelle de Minecraft 1.20.6 vanilla (solo, échelle d'interface 4), le 2026-12-12** ; ils restent
remplaçables (``F3Format``) et à qualifier pour chaque autre version, chargeur, pack de ressources ou serveur.

``decide_f3_open`` et ``verify_f3_opened`` sont des fonctions pures : elles décident s'il faut appuyer sur F3 et
quelle observation distincte prouve l'effet ; aucune entrée n'est envoyée ici (l'exécution relève de E6).
"""

import math
import re
from dataclasses import dataclass, field
from enum import StrEnum

import numpy as np

from .engine import MAX_AGE
from .screen_contracts import Rect, frame_ok
from .screen_observation import DIMENSION, NOT_READ, Field, Interface, Problem, Quality, Source, WorldReading
from .screen_profile import ClientProfile, physical_key_code
from .screen_text import GlyphFont, TemplateGlyphReader, TextStyle
from .state import Uncertain

MAX_XZ = 30_000_000.0  # limite du monde (bordure maximale), au-delà la lecture est refusée
MAX_Y = 32768.0
FULL_CONFIDENCE = 1.0  # champ recoupé par une autre ligne
LINE_CONFIDENCE = 0.95  # une ligne lue par gabarits exacts, non recoupée
ABSENCE_CONFIDENCE = 0.8  # absence de ligne de bloc visé : « rien n'est visé » (seulement si la zone est libre)
ABSENCE_ZONE_ROWS = 3  # rangées après la dernière ligne lue de la colonne : où la ligne absente serait au plus bas
ABSENCE_ZONE_WIDTH = 260  # largeur (px d'interface) de la zone : « Targeted Block: -30000000, -64, -30000000 » tient
TOAST_WIDTH, TOAST_HEIGHT, TOAST_SLOTS = 160, 32, 5  # bulles (toasts) en haut à droite, les unes sous les autres
TOAST_MIN_RUN = 4  # largeur minimale (px d'interface) d'une bulle qui glisse encore hors de l'écran
POSITION_NOT_CROSSED = 0.9  # position lue sans la ligne « Block » pour la recouper
F3_KEY = "key.keyboard.f3"  # touche physique fixe en vanilla (pas un raccourci d'options.txt) ; surchargeable
DIRECTIONS = {"north": 180.0, "east": -90.0, "south": 0.0, "west": 90.0}  # lacet central de chaque direction
MAX_STATE_ROWS = 8  # lignes de propriétés d'état du bloc visé lues au plus (un bloc vanilla en a au plus 7)
# F3 formate ``Mem: %2d%%`` et ``Allocated: %2d%%`` : sous 10 %, deux espaces se suivent (« Mem:  6% … »). Une ligne
# lue avec une seule espace au plus était illisible et empêchait d'établir « rien n'est visé » dans sa colonne
# (essai 10.102 du 2026-12-18, mémoire de Java sous 10 %). Trois espaces de suite restent refusées.
F3_MAX_BLANK_RUN = 2

# Style du texte de F3 : mesuré sur 1.20.6 vanilla, 2026-12-12 : texte gris clair (221, 221, 221) SANS ombre, sur un
# fond translucide par ligne ; les valeurs booléennes des propriétés du bloc visé sont colorées : ``false`` mesuré
# (252, 84, 84), ``true`` vert (84, 252, 84) ESTIMÉ (même quantification, non mesuré). Les couleurs sont celles de la
# capture (les couleurs du jeu, 0xE0E0E0 et 0xFF5555, y apparaissent quantifiées).
F3_STYLE = TextStyle(color=(221, 221, 221), shadow=None, accents=((252, 84, 84), (84, 252, 84)))


class F3State(StrEnum):
    CLOSED = "closed"  # aucun texte dans les zones de F3 : fermé de façon certaine
    OPEN = "open"
    REDUCED = "reduced"  # ouvert, lignes de position et de bloc visé absentes
    UNKNOWN = "unknown"  # du texte sans ligne reconnue (format inconnu, zone recouverte, autre écran)


def _compile(pattern):
    return pattern if isinstance(pattern, re.Pattern) else re.compile(pattern)


@dataclass(frozen=True)
class F3Format:
    """Motifs des lignes de F3 (``fullmatch``). Groupes nommés attendus :

    - ``version`` : ``version`` et ``loader`` ;
    - ``xyz`` : ``x``, ``y``, ``z`` ; ``block`` : ``x``, ``y``, ``z`` (+ ``rx``, ``ry``, ``rz`` facultatifs) ;
    - ``facing`` : ``dir``, ``yaw``, ``pitch`` ; ``dimension`` (liste) : ``value`` ;
    - ``target`` : ``x``, ``y``, ``z`` ; ``target_id`` (ligne suivante) : ``id`` ;
    - ``target_property`` (lignes suivantes, propriétés d'état du bloc visé) : ``name``, ``value`` ; ``target_tag`` :
      ligne de tag (``#espace:chemin``) qui suit les propriétés en 1.20.6.

    Les valeurs par défaut sont mesurées sur 1.20.6 vanilla, 2026-12-12 (version ``Minecraft 1.20.6 (1.20.6/vanilla)``,
    dimension ``minecraft:overworld FC: 0``, ``Facing: south (Towards positive Z) (1.2 / 45.3)``, ``Targeted Block:
    -5, -61, 11`` puis ``minecraft:grass_block``) ; les autres lignes de F3 sont ignorées. ``position_side`` et
    ``target_side``
    (``left``/``right``/``any``) disent où une ligne absente est attendue : une ligne illisible de ce côté rend
    son absence non établie.
    """

    version: re.Pattern = re.compile(
        r"(?P<name>[A-Za-z][A-Za-z0-9_ ]*?) (?P<version>[0-9][0-9A-Za-z.+_-]*) "
        r"\((?P<launched>[^/()]+)/(?P<loader>[A-Za-z0-9_.-]+)\)")
    xyz: re.Pattern = re.compile(
        r"XYZ: (?P<x>-?[0-9]+\.[0-9]{3}) / (?P<y>-?[0-9]+\.[0-9]{5}) / (?P<z>-?[0-9]+\.[0-9]{3})")
    block: re.Pattern = re.compile(
        r"Block: (?P<x>-?[0-9]+) (?P<y>-?[0-9]+) (?P<z>-?[0-9]+)(?: \[(?P<rx>[0-9]+) (?P<ry>[0-9]+) (?P<rz>[0-9]+)\])?")
    facing: re.Pattern = re.compile(
        r"Facing: (?P<dir>[a-z]+)(?: \([^()]*\))? \((?P<yaw>-?[0-9]+\.[0-9]) / (?P<pitch>-?[0-9]+\.[0-9])\)")
    dimension: tuple = (re.compile(r"Dimension: (?P<value>[a-z0-9_.:/-]+)"),
                        re.compile(r"(?P<value>[a-z0-9_.-]+:[a-z0-9_./-]+) FC: [0-9]+"))
    target: re.Pattern = re.compile(r"Targeted Block: (?P<x>-?[0-9]+), (?P<y>-?[0-9]+), (?P<z>-?[0-9]+)")
    target_id: re.Pattern = re.compile(r"(?P<id>[a-z0-9_.-]+:[a-z0-9_./-]+)")
    # Propriétés d'état (1.20.6 : ``nom: valeur`` sous l'identifiant, puis les tags ``#espace:chemin``). Les valeurs
    # booléennes sont colorées (``false`` rouge mesuré, ``true`` vert estimé) : la valeur se lit par son **texte**, la
    # couleur sert seulement d'encre (``F3_STYLE.accents``) ; une couleur non reconnue laisse ``nom:`` sans valeur,
    # ligne qui ne correspond pas au motif : propriétés inconnues, jamais devinées.
    target_property: re.Pattern = re.compile(r"(?P<name>[a-z0-9_]+): (?P<value>[a-z0-9_]+)")
    target_tag: re.Pattern = re.compile(r"#[a-z0-9_.-]+:[a-z0-9_./-]+")
    # Fluide visé (ajout, lot B du déplacement) : ligne « Targeted Fluid » puis l'identifiant du fluide. Format de
    # 1.20.6 vanilla (même forme que « Targeted Block », code du jeu) ; ligne jamais vue à l'écran en N0 (repoussée sous
    # le bas de l'écran par les étiquettes du bloc visé) : à qualifier en jeu.
    fluid: re.Pattern = re.compile(r"Targeted Fluid: (?P<x>-?[0-9]+), (?P<y>-?[0-9]+), (?P<z>-?[0-9]+)")
    position_side: str = "left"
    target_side: str = "right"
    # Identifiant de bloc -> type du moteur (comme l'adaptateur Forge) ; tout autre bloc : type None (valide).
    target_types: tuple = (("minecraft:chest", "chest"), ("minecraft:crafting_table", "crafting_table"),
                           ("minecraft:furnace", "furnace"))
    bed_pattern: re.Pattern = re.compile(r"minecraft:[a-z_]+_bed")
    # Entité visée (docs/monde-survie.md S8, ajout additif) : en-tête « Targeted Entity » (souligné, sans deux-points ni
    # coordonnées) suivi d'une ligne avec l'identifiant du type d'entité (``target_id``), colonne ``target_side``.
    # HYPOTHÈSE d'après le code de 1.20.6 (``DebugScreenOverlay.getSystemInformation``), à qualifier en jeu.
    target_entity: re.Pattern = re.compile(r"Targeted Entity")

    def __post_init__(self):
        for name in ("version", "xyz", "block", "facing", "target", "target_id", "bed_pattern", "fluid",
                     "target_property", "target_tag", "target_entity"):
            object.__setattr__(self, name, _compile(getattr(self, name)))
        object.__setattr__(self, "dimension", tuple(_compile(p) for p in self.dimension))
        if (self.position_side not in ("left", "right", "any") or self.target_side not in ("left", "right", "any")
                or not self.dimension):
            raise Uncertain("Format F3 invalide.")

    def classify(self, text):
        """``(clé, correspondance)`` de la ligne, ou ``None`` ; la ligne du type de bloc se rattache à la précédente."""
        for key in ("version", "xyz", "block", "facing", "target", "fluid"):
            match = getattr(self, key).fullmatch(text)
            if match:
                return key, match
        for pattern in self.dimension:
            match = pattern.fullmatch(text)
            if match:
                return "dimension", match
        return None

    def block_type(self, block_id):
        mapping = dict(self.target_types)
        if block_id in mapping:
            return mapping[block_id]
        return "bed" if self.bed_pattern.fullmatch(block_id) else None


DEFAULT_FORMAT = F3Format()


@dataclass(frozen=True)
class F3Geometry:
    """Lignes de F3, en pixels d'interface (multipliés par l'échelle). Mesuré sur 1.20.6 vanilla, 2026-12-12 : texte à
    ``x = 2`` (colonne gauche) et fini à ``largeur - 2`` (colonne droite, alignée à droite), première ligne à ``y = 2``,
    pas de 9 ; une ligne vide garde sa place (pas de fond) ; la ligne soulignée (``Targeted Block``) a son trait à la
    rangée 8 de sa cellule, sous la région lue (rangées 0 à 7) : il ne gêne pas la lecture. Le fond de chaque ligne est
    translucide (gris 80 à l'opacité 0x90, ~0,56 mesuré) et déborde d'un pixel d'interface autour du texte : il n'est
    jamais de la couleur du texte, donc ignoré.

    Chaque rangée est lue en deux colonnes. Avec ``gap`` non nul (``None`` par défaut : déduit de la police, 6 en
    vanilla où une espace entre deux mots laisse 5 colonnes vides), la coupure se place dans le vide qui sépare l'amas
    de texte de gauche de celui de droite : une ligne de gauche longue (``Facing: north`` à ``-179.5`` dépasse la
    moitié d'une fenêtre à l'échelle 4) reste lisible ; deux lignes qui se chevauchent ou se touchent sont toutes
    deux illisibles (échec sûr), sans gêner les autres rangées. ``gap=0`` (ou un amas inclassable) revient à la
    coupure fixe ``split`` (fraction de la largeur) : une ligne qui la franchit est coupée donc illisible."""

    first_line_y: int = 2
    pitch: int = 9
    max_lines: int = 40
    split: float = 0.5
    gap: int | None = None  # colonnes vides qui séparent deux amas ; None : déduit de la police ; 0 : coupure fixe

    def __post_init__(self):
        if (any(type(v) is not int or v < 1 for v in (self.first_line_y, self.pitch, self.max_lines))
                or (self.gap is not None and (type(self.gap) is not int or self.gap < 0))
                or type(self.split) not in (int, float) or not 0.2 <= self.split <= 0.8):
            raise Uncertain("Géométrie F3 invalide.")


DEFAULT_GEOMETRY = F3Geometry()


F3_TARGET_RANGE = 20.0  # blocs : portée du bloc visé affiché par F3 (constatée en jeu, voir F3Checks)


@dataclass(frozen=True)
class F3Checks:
    """Recoupement entre bloc visé, position et orientation, activé par défaut (échec fermé).

    ``target_max_distance`` : portée maximale (œil -> bloc), ``F3_TARGET_RANGE`` (20,0) par défaut. F3 n'affiche pas
    la portée d'interaction (4,5, vérifiée à part avant toute action, ``interactions.near``) mais son propre lancer de
    rayon : bloc visé lu à ~17,6 blocs de l'œil sur Forge 1.20.1 le 2026-12-14 (l'ancienne valeur de 6,0 rendait
    alors la lecture incohérente) ; sur 1.20.6 vanilla, seul un bloc à ~2,2 blocs a été lu. Un client moddé peut
    l'augmenter, ``None`` la supprime ;
    ``target_ray`` : le rayon du regard doit traverser le bloc (marge ``ray_margin``). Les hauteurs d'œil essayées
    couvrent debout, accroupi
    et nageant.
    """

    target_max_distance: float | None = F3_TARGET_RANGE
    target_ray: bool = True
    eye_heights: tuple = (1.62, 1.27, 0.4)
    ray_margin: float = 0.1

    def __post_init__(self):
        if ((self.target_max_distance is not None
             and (type(self.target_max_distance) not in (int, float) or self.target_max_distance <= 0))
                or not self.eye_heights or self.ray_margin < 0):
            raise Uncertain("Recoupements F3 invalides.")

    @property
    def enabled(self):
        return self.target_ray or self.target_max_distance is not None


DEFAULT_CHECKS = F3Checks()


@dataclass(frozen=True)
class F3Reading:
    state: F3State
    position: Field[tuple[float, float, float]]
    yaw: Field[float]
    pitch: Field[float]
    dimension: Field[str]
    target_block: Field[tuple[int, int, int] | None]
    target_type: Field[str | None]
    client_version: Field[str] = NOT_READ
    loader: Field[str] = NOT_READ
    problems: tuple[Problem, ...] = ()
    captured_at: float | None = None
    seq: int | None = None
    lines_read: int = 0  # lignes décodées (pas leur texte : il contient des coordonnées réelles)
    # Identifiant de l'entité visée (« Targeted Entity », ajout additif S8) : ``None`` valide = aucune entité visée
    # (absence établie comme pour le bloc visé) ; inconnu si la ligne est illisible, masquée ou F3 réduit.
    target_entity: Field[str | None] = NOT_READ
    # Fluide visé (ajout facultatif, lot B du déplacement) : ``((x, y, z), identifiant)`` validé seulement quand la
    # ligne « Targeted Fluid » et l'identifiant qui la suit sont lus et que la case est sur le rayon du regard ; sinon
    # inconnu. Son **absence n'est jamais prouvée** (la ligne peut sortir de l'écran sous les étiquettes du bloc visé,
    # mesure N0) : jamais « aucun fluide ».
    target_fluid: Field = NOT_READ
    # Propriétés d'état du bloc visé (QP2b, interne : ni ``WorldReading`` ni protocole v1) : ``{nom: valeur}`` lues sur
    # les lignes qui suivent l'identifiant, validées seulement si leur fin est établie (``target_state_lines``).
    target_state: Field = NOT_READ

    def to_world_reading(self, *, stationary=NOT_READ, empty_hands=NOT_READ, phase=NOT_READ,
                         day_tick=NOT_READ, target_chest_partner=NOT_READ):
        """``WorldReading`` partiel : champs de F3 ; les autres restent à ``NOT_READ`` (autres lots)."""
        return WorldReading(position=self.position, yaw=self.yaw, pitch=self.pitch, dimension=self.dimension,
                            target_block=self.target_block, target_type=self.target_type,
                            stationary=stationary, empty_hands=empty_hands, phase=phase, day_tick=day_tick,
                            target_chest_partner=target_chest_partner)


@dataclass
class _Scan:
    texts: dict = field(default_factory=dict)  # (côté, ligne) -> texte
    unreadable: dict = field(default_factory=lambda: {"left": 0, "right": 0})
    lines: int = 0
    toasts: tuple = ()  # rectangles des bulles (toasts) reconnues sur la trame
    layout: tuple | None = None  # (largeur, hauteur, échelle, première ligne, pas) : où une ligne absente serait
    dimmed: bool = False  # derrière un coffre : les lignes manquantes ne prouvent jamais une absence
    # (côté, ligne) coupées par le panneau du menu : texte collé au bord du panneau, qui peut se poursuivre dessous ;
    # seule cette cause explique l'échec (ni bulle, ni pixel partiel, ni ancrage au bord de l'écran).
    clipped: set = field(default_factory=set)
    unreadable_slots: set = field(default_factory=set)  # (côté, ligne) des lignes illisibles de ``scan_f3``

    def unreadable_on(self, side):
        return sum(self.unreadable.values()) if side == "any" else self.unreadable[side]

    def clipped_on(self, side):
        return any(column == side or side == "any" for column, _ in self.clipped)

    def absence_zone(self, side):
        """Rectangle (px) de la colonne ``side`` où une bulle pourrait cacher la ligne absente : depuis le haut de
        l'écran jusqu'aux rangées qui suivent sa dernière ligne lue (depuis la dernière ligne de n'importe quelle
        colonne si celle-ci n'en montre aucune). La ligne attendue serait dans les dernières rangées, mais la position
        exacte n'est pas connue (autant de lignes que le client en affiche) : tout ce qui est au-dessus compte.
        ``None`` : trame inconnue."""
        if self.layout is None:
            return None
        width, height, scale, first, pitch = self.layout
        slots = [slot for (column, slot) in self.texts if column == side] or [slot for (_, slot) in self.texts]
        last = max(slots) if slots else -1
        y1 = min(height, (first + (last + 1 + ABSENCE_ZONE_ROWS) * pitch) * scale)
        span = min(width, ABSENCE_ZONE_WIDTH * scale)
        x0, x1 = (width - span, width) if side == "right" else (0, span)
        return (x0, 0, x1, y1)

    def may_hide_header(self, side):
        """Une ligne illisible de cette colonne peut-elle être l'en-tête d'une section de cible ? Non entre une ligne
        lue et une étiquette lue (``#…``) : un en-tête suit une rangée vide et précède un identifiant. Vu en jeu
        (1.20.6, échelle 4) : la longue ligne « NoiseRouter » touche une étiquette du bloc visé."""
        slots = [(column, slot) for column, slot in self.unreadable_slots if side in (column, "any")]
        return (len(slots) != self.unreadable_on(side)
                or any((column, slot - 1) not in self.texts
                       or not self.texts.get((column, slot + 1), "").startswith("#") for column, slot in slots))

    def overflows(self, side):
        """La colonne descend-elle jusqu'au bas de l'écran ? Une section de cible commence par une ligne vide : deux
        rangées libres en bas sont nécessaires pour dire que rien n'est sorti de l'écran. Trame inconnue : faux."""
        if self.layout is None:
            return False
        _, height, scale, first, pitch = self.layout
        last = (height // scale - first) // pitch - 1
        return any(slot >= last - 1 for (column, slot) in self.texts if side in (column, "any"))


def read_f3(frame, profile: ClientProfile, *, captured_at, font: GlyphFont, format: F3Format = DEFAULT_FORMAT,
            geometry: F3Geometry = DEFAULT_GEOMETRY, checks: F3Checks = DEFAULT_CHECKS,
            style: TextStyle = F3_STYLE, alphabet=None, seq=None) -> F3Reading:
    """Lit F3 sur une trame. Ne lève pas pour un contenu illisible : les champs sont inconnus et ``problems``
    l'explique. ``Uncertain`` seulement pour des paramètres invalides (horodatage, police)."""
    if not frame_ok(frame):
        return _blind(captured_at, seq, Quality.UNREADABLE, "trame invalide")
    if not profile.gui_scale.ok or type(profile.gui_scale.value) is not int or profile.gui_scale.value < 1:
        return _blind(captured_at, seq, Quality.UNREADABLE, "échelle d'interface non validée", "profile.gui_scale")
    scale = profile.gui_scale.value
    reader = f3_reader(font, scale, style=style, alphabet=alphabet)
    scan = scan_f3(frame, reader, geometry, captured_at)
    state = F3State.CLOSED if scan.lines == 0 else None  # sinon fixé après la reconnaissance des lignes
    return assemble_f3(scan, state, profile, captured_at, seq, format, checks)


def f3_reader(font, scale, *, style=F3_STYLE, alphabet=None):
    """Lecteur de glyphes des lignes de F3 (deux espaces de suite admises, voir ``F3_MAX_BLANK_RUN``)."""
    return TemplateGlyphReader(font, scale, style=style, alphabet=alphabet, max_blank_run=F3_MAX_BLANK_RUN)


def scan_f3(frame, reader, geometry, captured_at):
    scale, height = reader.scale, reader.line_height
    cols = frame.width // scale
    mid = int(frame.width * geometry.split) // scale
    gap = reader.word_gap if geometry.gap is None else geometry.gap
    scan = _Scan(toasts=find_toasts(frame, scale),
                 layout=(frame.width, frame.height, scale, geometry.first_line_y, geometry.pitch))
    for slot in range(geometry.max_lines):
        top = (geometry.first_line_y + slot * geometry.pitch) * scale
        if top + height > frame.height:
            break
        covered = any(y0 < top + height and top < y1 for _, y0, _, y1 in scan.toasts)
        for side, result in read_row(frame, reader, top, cols, mid, gap, captured_at, clear=not covered).items():
            if result.ok:
                scan.texts[(side, slot)] = result.value
                scan.lines += 1
            elif result.quality is Quality.UNREADABLE:
                scan.unreadable[side] += 1
                scan.unreadable_slots.add((side, slot))
                scan.lines += 1
    return scan


def read_row(frame, reader, top, cols, mid, gap, captured_at, *, clear=True):
    """``{côté: texte lu ou motif}`` de la rangée ``top`` (px) ; un côté sans texte est absent. Deux lignes qui se
    chevauchent sont illisibles toutes deux.

    Le monde peut avoir la couleur exacte du texte (neige, vue en jeu). Si un côté est illisible, la rangée est relue
    en ne gardant que ce que le fond sombre des lignes couvre, depuis chaque bord (``TemplateGlyphReader.ground``) ; un
    côté dont le bord même ne montre que le monde n'a pas de ligne. ``clear`` : aucune bulle ne recouvre la rangée."""
    scale, height = reader.scale, reader.line_height
    row = Rect(0, top, cols * scale, height)
    ink = reader.ink_columns(frame, row) if gap > 0 else None
    found = _read_bands(frame, reader, top, *_plan_row(ink, cols, mid, gap), captured_at)
    lost = [side for side, result in found.items() if result.quality is Quality.UNREADABLE]
    if ink is None or not clear or not lost:
        return found
    ground, world = reader.ground(frame, row)
    bare = np.flatnonzero(~ground[1:cols - 1]) + 1
    if not bare.size:
        return found
    kept = ink.copy()
    kept[bare[0]:bare[-1] + 1] = False
    first, last = int(bare[0]), int(bare[-1]) + 1
    bands, overlap = _plan_row(kept, cols, mid, gap)
    bands = [(side, x0, min(x1, first)) if side == "left" else (side, max(x0, last), x1) for side, x0, x1 in bands]
    again = _read_bands(frame, reader, top, bands, overlap, captured_at)
    for side in lost:
        if side in again and again[side].ok:
            found[side] = again[side]
        elif side not in again and (world[1:3] if side == "left" else world[cols - 3:cols - 1]).all():
            del found[side]
    return found


def _read_bands(frame, reader, top, bands, overlap, captured_at):
    if overlap:
        gone = Field.unknown(Quality.UNREADABLE, captured_at, "deux lignes qui se chevauchent")
        return {"left": gone, "right": gone}
    scale = reader.scale
    return {side: reader.read_aligned(frame, Rect(x0 * scale, top, (x1 - x0) * scale, reader.line_height),
                                      captured_at=captured_at) for side, x0, x1 in bands if x1 > x0}


@dataclass(frozen=True)
class TargetRow:
    """Rangée où la ligne du bloc visé a été **lue** (``side``, ``slot``), et la ligne lue juste au-dessus dans la même
    colonne (``anchor_slot``, ``anchor_text``). Tant que cette ancre est relue identique au même rang, la colonne n'a
    pas glissé : la ligne du bloc visé ne peut être qu'à cette rangée, et sa rangée vide et non recouverte prouve que
    rien n'est visé, même si une bulle recouvre le haut de la colonne."""

    size: tuple
    scale: int
    side: str
    slot: int
    anchor_slot: int
    anchor_text: str


def find_target_row(texts, size, scale, fmt):
    """``TargetRow`` des lignes lues d'une trame, ou ``None`` (ligne absente, en double, ou sans ancre lue)."""
    rows = [(side, slot) for (side, slot), text in texts.items() if fmt.target.fullmatch(text)]
    if len(rows) != 1 or fmt.target_side != "any" and rows[0][0] != fmt.target_side:
        return None
    side, slot = rows[0]
    above = [s for (column, s) in texts if column == side and s < slot]
    if not above:
        return None
    return TargetRow(tuple(size), scale, side, slot, max(above), texts[side, max(above)])


def _row_proves_nothing(scan, row):
    """Vrai si ``row`` (rangée connue de la ligne du bloc visé) prouve que rien n'est visé sur cette trame : même
    fenêtre et même échelle, ancre relue identique à son rang, rangée de la ligne et rangée suivante vides, ni
    illisibles, ni recouvertes par une bulle. Jamais derrière un panneau."""
    if row is None or scan.layout is None or scan.dimmed or scan.clipped:
        return False
    width, height, scale, first, pitch = scan.layout
    if row.size != (width, height) or row.scale != scale or scan.texts.get((row.side, row.anchor_slot)) \
            != row.anchor_text:
        return False
    if any((row.side, slot) in scan.texts or (row.side, slot) in scan.unreadable_slots
           for slot in (row.slot, row.slot + 1)):
        return False
    y0, y1 = (first + row.slot * pitch) * scale, (first + (row.slot + 2) * pitch) * scale
    return y1 <= height and not any(by0 < y1 and y0 < by1 for _, by0, _, by1 in scan.toasts)


def scan_dimmed_f3(frame, reader, geometry, captured_at, panel, fmt, profile):
    """Scan de la palette assombrie mesurée derrière un panneau de coffre vérifié.

    Chaque glyphe doit être entier et aligné. Le bord du panneau, s'il coupe la
    rangée, borne le champ lisible sans autoriser une ligne appuyée sur cette coupure.
    Une version lue à l'ancre F3 doit correspondre au profil courant.
    """
    scale, height = reader.scale, reader.line_height
    cols = frame.width // scale
    gui_cols = -(-frame.width // scale)
    gap = reader.word_gap
    scan = _Scan(dimmed=True, toasts=find_toasts(frame, scale))
    pixels = np.frombuffer(frame.rgb, dtype=np.uint8).reshape(frame.height, frame.width, 3)
    # Voile à gradient vertical mesuré en vanilla : gris neutre 67 en haut,
    # décroissance d'environ 14 niveaux sur la hauteur. ±1 couvre la quantification.
    shades = np.rint(67 - 14 * np.arange(frame.height) / frame.height).astype(np.int16)
    darkest = np.clip(shades - 1, 0, 255).astype(np.uint8)
    lightest = np.clip(shades + 1, 0, 255).astype(np.uint8)
    for slot in range(geometry.max_lines):
        top = (geometry.first_line_y + slot * geometry.pitch) * scale
        if top + height > frame.height:
            break
        row = pixels[top:top + height, :cols * scale]
        gray = row[:, :, 0]
        ink = gray == row[:, :, 1]
        ink &= gray == row[:, :, 2]
        ink &= gray >= darkest[top:top + height, None]
        ink &= gray <= lightest[top:top + height, None]
        blocks = ink.reshape(reader.line_cells, scale, cols, scale)
        full = any_ = None  # réduction sur les deux axes d'échelle par ET et OU de coupes (bien plus rapide)
        for dy in range(scale):
            for dx in range(scale):
                cell = blocks[:, dy, :, dx]
                full = cell.copy() if full is None else full & cell
                any_ = cell.copy() if any_ is None else any_ | cell
        partial = any_ & ~full
        mid = int(cols * geometry.split)
        left_end = right_start = mid
        if panel.y < top + height and top < panel.bottom:
            left_end = min(left_end, panel.x // scale)
            right_start = max(right_start, (panel.right + scale - 1) // scale)
        cut = {"left": left_end < mid, "right": right_start > mid}  # bord de lecture imposé par le panneau
        for side, start, end in (("left", 0, left_end), ("right", right_start, cols)):
            found = np.flatnonzero(full[:, start:end].any(axis=0))
            if not found.size:
                continue
            x0, x1 = start + int(found[0]), start + int(found[-1]) + 1
            # La marge et l'avance finale varient d'un pixel suivant le glyphe. Le texte de droite est aligné sur la
            # largeur d'interface du jeu, arrondie au-dessus (``ceil(largeur / échelle)``), qui dépasse ``cols`` d'une
            # colonne quand l'échelle ne divise pas la largeur de la fenêtre.
            if side == "left":
                edge = x0 == 2
                free = end - x1 >= gap
            else:
                edge = gui_cols - x1 in (3, 4)
                free = x0 - start >= gap
            scan.lines += 1
            covered = any(bx0 < x1 * scale and x0 * scale < bx1 and by0 < top + height and top < by1
                          for bx0, by0, bx1, by1 in scan.toasts)
            if edge and not free and cut[side] and not covered \
                    and not partial[:, max(start, x0 - 1):min(end, x1 + 1)].any():
                # Le texte se poursuit peut-être sous le panneau du menu ; pas la ligne du regard, que sa dernière
                # parenthèse termine (vu en jeu : elle s'arrêtait à un pixel d'interface du panneau d'un coffre).
                result = reader.read_mask(full[:, x0:x1], captured_at=captured_at)
                if result.ok and x1 < end and fmt.facing.fullmatch(result.value):
                    scan.texts[side, slot] = result.value
                else:
                    scan.clipped.add((side, slot))
                continue
            if not (edge and free) or covered or partial[:, max(start, x0 - 1):min(end, x1 + 1)].any():
                scan.unreadable[side] += 1
                continue
            result = reader.read_mask(full[:, x0:x1], captured_at=captured_at)
            if result.ok:
                scan.texts[side, slot] = result.value
            else:
                scan.unreadable[side] += 1
        if slot == 0:
            header = fmt.version.fullmatch(scan.texts.get(("left", 0), ""))
            if (header is None or not profile.version.ok or header["version"] != profile.version.value
                    or (profile.loader.ok and header["loader"] != profile.loader.value)):
                scan.texts.clear()
                break
    return scan


def find_toasts(frame, scale):
    """Rectangles ``(x, y, x1, y1)`` des bulles (toasts : tutoriel, recette, succès, système) posées en haut à droite.

    **Mesuré sur 1.20.6 vanilla, 2026-12-12** (capture réelle de la bulle de tutoriel ; ``tutorial.png``,
    ``recipe.png``, ``system.png`` et ``advancement.png`` du client) : une bulle fait 160 x 32 px d'interface, collée
    au bord droit, la ``k``-ième à ``y = 32 k`` ; son pourtour est une ligne de noir pur (0, 0, 0) d'un pixel
    d'interface sur les quatre côtés, avec un intérieur coloré. Une bulle qui glisse encore (visible en partie) montre
    ses rangées noires du haut et du bas collées au bord droit sur sa largeur visible : elle est reconnue de même. Un
    monde noir ne montre pas l'intérieur coloré : il n'est pas pris pour une bulle. Seule la bulle de tutoriel a été
    vue en jeu ; les trois autres reposent sur les sprites du client."""
    if not frame_ok(frame) or type(scale) is not int or scale < 1:
        return ()
    pixels = np.frombuffer(frame.rgb, dtype=np.uint8, count=frame.width * frame.height * 3).reshape(
        frame.height, frame.width, 3)
    found, band = [], scale
    for slot in range(TOAST_SLOTS):
        y = slot * TOAST_HEIGHT * scale
        if y + TOAST_HEIGHT * scale > frame.height:
            break
        runs = []
        for row in (y, y + (TOAST_HEIGHT - 1) * scale):
            # colonne noire : OU nul de tous ses octets (rangées puis canaux)
            lit = np.bitwise_or.reduce(pixels[row:row + band].reshape(band, frame.width * 3), axis=0)
            black = (lit[0::3] | lit[1::3] | lit[2::3]) == 0
            # longueur de la série de colonnes noires collée au bord droit
            runs.append(int(black.size - np.flatnonzero(~black)[-1] - 1) if not black.all() else black.size)
        run = min(runs)
        if run < TOAST_MIN_RUN * scale:
            continue
        inner = pixels[y + scale:y + 2 * scale, frame.width - run + 2 * scale:frame.width - 2 * scale]
        if inner.size and bool((inner != 0).any()):
            found.append((frame.width - run, y, frame.width, y + TOAST_HEIGHT * scale))
    return tuple(found)


def _plan_row(ink, cols, mid, gap):
    """Colonnes (en pixels d'interface) lues pour une rangée : ``([(côté, début, fin)], recouvrement)``.

    ``ink`` : colonnes portant du texte (``None`` : repli sur la coupure fixe ``mid``). Les amas séparés par ``gap``
    colonnes vides au moins sont distincts ; la colonne gauche commence au bord gauche (marge de F3), la droite finit
    au bord droit. Un amas unique qui touche les deux bords est un chevauchement ; un amas hors des bords ou une
    disposition inattendue retombe sur la coupure fixe (la lecture échoue alors d'elle-même si une ligne est coupée)."""
    fixed = ([("left", 0, mid), ("right", mid, cols)], False)
    if ink is None:
        return fixed
    # F3 n'écrit jamais dans la première ni la dernière colonne, que son fond ne couvre pas : le monde y transparaît, et
    # le halo du soleil a exactement la couleur du texte (essais du 2026-12-19). Ces pixels ne sont pas du texte abîmé.
    cols -= 1
    index = np.flatnonzero(ink[1:cols]) + 1
    if index.size == 0:
        return [], False
    breaks = np.flatnonzero(np.diff(index) > gap)
    starts = [int(index[0])] + [int(index[k + 1]) for k in breaks]
    ends = [int(index[k]) + 1 for k in breaks] + [int(index[-1]) + 1]
    edge = max(6, cols // 20)
    left, right = starts[0] <= edge, ends[-1] >= cols - edge
    if len(starts) == 1:
        if left and right:
            return [], True
        if left:
            return [("left", 1, min(cols, ends[0] + 2))], False
        if right:
            return [("right", max(0, starts[0] - 2), cols)], False
        return fixed
    if left and right:
        widest = max(range(len(breaks)), key=lambda k: starts[k + 1] - ends[k])
        cut = (ends[widest] + starts[widest + 1]) // 2
        return [("left", 1, cut), ("right", cut, cols)], False
    return fixed


def _blind(captured_at, seq, quality, evidence, field_name="f3"):
    unknown = Field.unknown(quality, captured_at, evidence)
    return F3Reading(F3State.UNKNOWN, unknown, unknown, unknown, unknown, unknown, unknown,
                     problems=(Problem(quality.value, field_name, evidence),), captured_at=captured_at, seq=seq)


def assemble_f3(scan, state, profile, captured_at, seq, fmt, checks, target_row=None):
    """``target_row`` : ``TargetRow`` d'une lecture antérieure, seconde preuve possible que rien n'est visé."""
    found = {}  # clé -> [(côté, ligne, correspondance)]
    for (side, slot), text in sorted(scan.texts.items(), key=lambda item: (item[0][1], item[0][0])):
        classified = fmt.classify(text)
        if classified:
            found.setdefault(classified[0], []).append((side, slot, classified[1]))
    problems = []

    def fail(name, quality, evidence):
        if quality in (Quality.UNREADABLE, Quality.INCONSISTENT):
            problems.append(Problem(quality.value, name, evidence))
        return Field.unknown(quality, captured_at, evidence)

    if state is F3State.CLOSED:
        gone = Field.unknown(Quality.MASKED, captured_at, "F3 fermé : aucune ligne à l'écran")
        problems.append(Problem("f3_closed", "f3", "aucun texte F3 à l'écran"))
        return F3Reading(state, gone, gone, gone, gone, gone, gone, gone, gone, tuple(problems), captured_at, seq, 0,
                         target_entity=gone)
    if not found:
        evidence = "du texte à l'écran mais aucune ligne F3 reconnue (format inconnu ou zone recouverte)"
        state = F3State.UNKNOWN
        unknown = fail("f3", Quality.UNREADABLE, evidence)
        return F3Reading(state, unknown, unknown, unknown, unknown, unknown, unknown, unknown, unknown,
                         tuple(problems), captured_at, seq, scan.lines)
    reduced = "xyz" not in found and "block" not in found and scan.unreadable_on(fmt.position_side) == 0
    if scan.dimmed:
        # Le panneau peut masquer entièrement les lignes sans laisser de trace.
        reduced = reduced and profile.reduced_debug_info.ok and profile.reduced_debug_info.value
    state = F3State.REDUCED if reduced else F3State.OPEN
    if reduced:
        problems.append(Problem("reduced_debug_info", "f3", "lignes de position et de bloc visé absentes de F3"))

    def one(key):
        entries = found.get(key, [])
        if len(entries) > 1:
            return "dup", None
        return ("one", entries[0]) if entries else ("absent", None)

    def absent(name, side):
        if state is F3State.REDUCED:
            return Field.unknown(Quality.MASKED, captured_at, "reduced_debug_info : ligne absente de F3")
        if scan.unreadable_on(side):
            return fail(name, Quality.UNREADABLE, "ligne absente, une ligne illisible pourrait être celle-ci")
        return fail(name, Quality.UNREADABLE, "ligne absente alors que F3 est ouvert")

    # -- version et chargeur (à recouper avec le profil, sans bloquer) ---------------------------------
    version = loader = NOT_READ
    status, entry = one("version")
    if status == "one":
        match = entry[2]
        version = Field.valid(match["version"], Source.SCREEN, LINE_CONFIDENCE, captured_at, "ligne de version de F3")
        loader = Field.valid(match["loader"], Source.SCREEN, LINE_CONFIDENCE, captured_at, "ligne de version de F3")
        if profile.version.ok and profile.version.value != match["version"]:
            problems.append(Problem("version_mismatch", "version", "la version de F3 diffère de celle du profil"))
    elif status == "dup":
        version = loader = fail("version", Quality.UNREADABLE, "ligne de version en double")

    # -- position (XYZ recoupé par Block) -------------------------------------------------------------
    position = _position(one, absent, fail, captured_at, require_block=scan.dimmed)
    # -- orientation (Facing recoupé avec le lacet) ----------------------------------------------------
    yaw, pitch = _orientation(one, absent, fail, captured_at, fmt)
    # -- dimension -----------------------------------------------------------------------------------
    status, entry = one("dimension")
    if status == "one":
        value = entry[2]["value"]
        if DIMENSION.fullmatch(value):
            dimension = Field.valid(value, Source.SCREEN, LINE_CONFIDENCE, captured_at, "ligne de dimension de F3")
        else:
            dimension = fail("dimension", Quality.UNREADABLE, "identifiant de dimension hors format")
    elif status == "dup":
        dimension = fail("dimension", Quality.UNREADABLE, "ligne de dimension en double")
    else:
        dimension = absent("dimension", fmt.position_side)
    # -- bloc visé et type ---------------------------------------------------------------------------
    target_block, target_type = _target(one, absent, fail, scan, captured_at, fmt, state, position, yaw, pitch, checks,
                                        target_row)
    target_fluid = _fluid(one, scan, captured_at, fmt, state, position, yaw, pitch, checks)
    target_state = _full_target_state(scan, fmt, one, target_block, target_type, captured_at)
    target_entity = _target_entity(scan, captured_at, fmt, state)
    return F3Reading(state, position, yaw, pitch, dimension, target_block, target_type, version, loader,
                     tuple(problems), captured_at, seq, scan.lines,
                     target_entity=target_entity, target_fluid=target_fluid, target_state=target_state)


def target_state_lines(texts, fmt, side, id_slot, *, rows=None, end_blank_ok=False):
    """Propriétés d'état du bloc visé lues sur les lignes de ``texts`` (``{(côté, rang): texte}``) qui suivent
    l'identifiant (rang ``id_slot``, colonne ``side``) : ``(dictionnaire, None)`` ou ``(None, motif)``.

    ``rows`` ``None`` (lecture complète) : les lignes ``nom: valeur`` consécutives, au plus ``MAX_STATE_ROWS`` ;
    ``rows`` entier (lecture réduite) : exactement ``rows`` lignes de propriétés, toutes lues. Dans les deux cas, la
    ligne qui suit la dernière propriété doit **établir la fin** de la liste : une ligne de tag (``target_tag``), ou une
    rangée vide quand ``end_blank_ok`` (l'appelant sait qu'aucune ligne de cette colonne n'est illisible ni masquée)
    et que la rangée d'après n'est ni une propriété ni un tag (sinon c'est un trou dans la liste). Une ligne
    tronquée (``open:`` sans sa valeur colorée), illisible ou en double rend les propriétés inconnues."""
    found, slot = {}, id_slot + 1
    while rows is None or slot <= id_slot + rows:
        text = texts.get((side, slot))
        match = fmt.target_property.fullmatch(text) if text else None
        if match is None:
            if rows is not None:
                return None, "ligne de propriété du bloc visé absente ou illisible"
            break
        if match["name"] in found:
            return None, "propriété du bloc visé en double"
        found[match["name"]] = match["value"]
        slot += 1
        if len(found) > MAX_STATE_ROWS:
            return None, "trop de lignes de propriétés"
    end = texts.get((side, slot))
    if end is None:
        after = texts.get((side, slot + 1)) or ""
        # Une rangée vide suivie d'une autre propriété ou d'un tag est un trou dans la liste, pas sa fin.
        if not end_blank_ok or fmt.target_property.fullmatch(after) or fmt.target_tag.fullmatch(after):
            return None, "fin des propriétés du bloc visé non établie"
    elif not fmt.target_tag.fullmatch(end):
        return None, "fin des propriétés du bloc visé non établie"
    return found, None


def _full_target_state(scan, fmt, one, target_block, target_type, captured_at):
    """Propriétés du bloc visé d'une lecture **complète** (``scan.layout`` connu). Une rangée vide après les
    propriétés n'établit leur fin que sans ligne illisible, coupée ou masquée de ce côté, ni bulle, ni panneau."""
    if scan.layout is None:
        return NOT_READ
    if not (target_block.ok and target_block.value is not None and target_type.ok):
        return Field.unknown(Quality.UNREADABLE, captured_at, "bloc visé ou identifiant non lu")
    status, entry = one("target")
    if status != "one":
        return Field.unknown(Quality.UNREADABLE, captured_at, "ligne de bloc visé non établie")
    side, slot = entry[0], entry[1]
    blank_ok = (scan.unreadable_on(side) == 0 and not scan.clipped and not scan.dimmed and not scan.toasts)
    found, why = target_state_lines(scan.texts, fmt, side, slot + 1, end_blank_ok=blank_ok)
    if found is None:
        return Field.unknown(Quality.UNREADABLE, captured_at, why)
    return Field.valid(found, Source.SCREEN, LINE_CONFIDENCE, captured_at, "propriétés du bloc visé (F3)")


def _position(one, absent, fail, captured_at, *, require_block=False):
    side = "left"
    status, xyz = one("xyz")
    block_status, block = one("block")
    if status == "dup" or block_status == "dup":
        return fail("position", Quality.UNREADABLE, "ligne de position en double")
    if status == "absent":
        return absent("position", side)
    match = xyz[2]
    values = tuple(float(match[axis]) for axis in "xyz")
    if (not all(math.isfinite(v) for v in values) or abs(values[0]) > MAX_XZ or abs(values[2]) > MAX_XZ
            or abs(values[1]) > MAX_Y):
        return fail("position", Quality.UNREADABLE, "coordonnées hors des limites du monde")
    if block_status == "absent":
        if require_block:
            return absent("position", side)
        return Field.valid(values, Source.SCREEN, POSITION_NOT_CROSSED, captured_at,
                           "ligne XYZ de F3, sans ligne Block pour la recouper")
    if require_block and (xyz[0] != side or block[:2] != (side, xyz[1] + 1)):
        return fail("position", Quality.UNREADABLE, "XYZ et Block ne sont pas alignés dans la colonne de position")
    cells = tuple(int(block[2][axis]) for axis in "xyz")
    if cells != tuple(math.floor(v) for v in values):
        return fail("position", Quality.INCONSISTENT, "le bloc de F3 ne correspond pas à la partie entière de XYZ")
    relative = [block[2].groupdict().get(axis) for axis in ("rx", "ry", "rz")]
    if None not in relative and tuple(int(v) for v in relative) != tuple(c & 15 for c in cells):
        return fail("position", Quality.INCONSISTENT, "les coordonnées relatives de F3 contredisent le bloc")
    return Field.valid(values, Source.SCREEN, FULL_CONFIDENCE, captured_at, "XYZ recoupé par la ligne Block")


def _facing_matches(direction, yaw):
    """La direction affichée est celle du lacet (``floor(yaw / 90 + 0.5) & 3``), à la précision d'affichage près."""
    centre = DIRECTIONS[direction]
    delta = (yaw - centre + 180.0) % 360.0 - 180.0
    return abs(delta) <= 45.0 + 0.051


def _orientation(one, absent, fail, captured_at, fmt):
    status, entry = one("facing")
    if status == "dup":
        bad = fail("yaw", Quality.UNREADABLE, "ligne d'orientation en double")
        return bad, bad
    if status == "absent":
        return absent("yaw", "left"), absent("pitch", "left")
    match = entry[2]
    direction, yaw, pitch = match["dir"], float(match["yaw"]), float(match["pitch"])
    if direction not in DIRECTIONS or not (-180.0 <= yaw <= 180.0 and -90.0 <= pitch <= 90.0):
        bad = fail("yaw", Quality.UNREADABLE, "orientation hors format")
        return bad, bad
    if not _facing_matches(direction, yaw):
        why = "la direction affichée contredit le lacet"
        return fail("yaw", Quality.INCONSISTENT, why), fail("pitch", Quality.INCONSISTENT, why)
    evidence = "lacet recoupé par la direction affichée"
    return (Field.valid(yaw, Source.SCREEN, FULL_CONFIDENCE, captured_at, evidence),
            Field.valid(pitch, Source.SCREEN, LINE_CONFIDENCE, captured_at, "tangage de la ligne d'orientation"))


def _absence_hidden(scan, fmt):
    """Motif pour lequel l'absence de la ligne du bloc visé n'est pas établie, ou ``None`` si la zone où elle serait
    est vérifiablement libre : aucune bulle (toast) reconnue ne recouvre la colonne, du haut de l'écran aux rangées
    qui suivent sa dernière ligne lue (la place exacte de la ligne dépend du nombre de lignes du client). Une ligne
    entièrement recouverte ne laisse aucun pixel de texte : sans cette preuve, son absence se confondrait avec « rien
    n'est visé ». Seules les bulles sont reconnues (à étendre : barre latérale, sous-titres) ; trame inconnue ⇒ non
    établie."""
    sides = ("left", "right") if fmt.target_side == "any" else (fmt.target_side,)
    for side in sides:
        zone = scan.absence_zone(side)
        if scan.layout is None:
            return "ligne absente, zone attendue non vérifiable : « rien n'est visé » non établi"
        if zone is None:
            continue
        x0, y0, x1, y1 = zone
        for bx0, by0, bx1, by1 in scan.toasts:
            if bx0 < x1 and x0 < bx1 and by0 < y1 and y0 < by1:
                return "ligne absente, mais une bulle recouvre la zone où elle serait : « rien n'est visé » non établi"
    return None


def _covered(captured_at):
    """Ligne dont la lecture est coupée par le panneau d'un menu : inconnue (masquée), jamais « rien n'est visé »."""
    return Field.unknown(Quality.MASKED, captured_at, "ligne de F3 coupée par le panneau du menu")


def _target(one, absent, fail, scan, captured_at, fmt, state, position, yaw, pitch, checks, target_row=None):
    status, entry = one("target")
    if status == "dup":
        bad = fail("target_block", Quality.UNREADABLE, "ligne de bloc visé en double")
        return bad, bad
    if status == "absent":
        if state is F3State.REDUCED:
            gone = Field.unknown(Quality.MASKED, captured_at, "reduced_debug_info : bloc visé absent de F3")
            return gone, gone
        if _row_proves_nothing(scan, target_row):
            nothing = Field.valid(None, Source.SCREEN, ABSENCE_CONFIDENCE, captured_at,
                                  "rangée connue du bloc visé vide, ancre relue")
            return nothing, nothing
        if scan.unreadable_on(fmt.target_side):
            bad = fail("target_block", Quality.UNREADABLE, "ligne absente, une ligne illisible pourrait être celle-ci")
            return bad, bad
        if scan.clipped_on(fmt.target_side):
            return _covered(captured_at), _covered(captured_at)
        if scan.dimmed:
            bad = fail("target_block", Quality.UNREADABLE, "cible absente ou masquée par l'interface")
            return bad, bad
        hidden = _absence_hidden(scan, fmt)
        if hidden is not None:
            bad = fail("target_block", Quality.UNREADABLE, hidden)
            return bad, bad
        return (Field.valid(None, Source.SCREEN, ABSENCE_CONFIDENCE, captured_at, "aucune ligne de bloc visé"),
                Field.valid(None, Source.SCREEN, ABSENCE_CONFIDENCE, captured_at, "aucune ligne de bloc visé"))
    side, slot, match = entry
    if scan.dimmed and not (side == fmt.target_side and checks.target_ray and checks.target_max_distance is not None
                           and position.ok and yaw.ok and pitch.ok):
        bad = fail("target_block", Quality.UNREADABLE, "recoupements de visée indisponibles derrière le panneau")
        return bad, bad
    block = tuple(int(match[axis]) for axis in "xyz")
    if any(abs(c) > MAX_XZ for c in block):
        bad = fail("target_block", Quality.UNREADABLE, "bloc visé hors des limites du monde")
        return bad, bad
    if checks.enabled and position.ok and yaw.ok and pitch.ok \
            and not _target_reachable(position.value, yaw.value, pitch.value, block, checks):
        bad = fail("target_block", Quality.INCONSISTENT, "le bloc visé est incompatible avec la position et le regard")
        return bad, bad
    confidence = FULL_CONFIDENCE if checks.enabled and position.ok and yaw.ok and pitch.ok else LINE_CONFIDENCE
    target_block = Field.valid(block, Source.SCREEN, confidence, captured_at, "ligne de bloc visé de F3")
    following = scan.texts.get((side, slot + 1))
    id_match = fmt.target_id.fullmatch(following) if following else None
    if not id_match:
        if (side, slot + 1) in scan.clipped:  # la ligne du type est coupée par le panneau, pas illisible
            return _covered(captured_at), _covered(captured_at)
        reason = "ligne du type de bloc visé absente ou illisible"
        target_type = fail("target_type", Quality.UNREADABLE, reason)
        if scan.dimmed:
            target_block = fail("target_block", Quality.UNREADABLE, reason)
        return target_block, target_type
    return target_block, Field.valid(fmt.block_type(id_match["id"]), Source.SCREEN, LINE_CONFIDENCE, captured_at,
                                     "identifiant du bloc visé")


def _fluid(one, scan, captured_at, fmt, state, position, yaw, pitch, checks):
    """Fluide visé (ajout facultatif) : jamais de ``Problem`` ajouté (les lectures existantes sont inchangées), jamais
    « aucun fluide ». Valide seulement si la ligne est lue une seule fois, du côté du bloc visé, suivie d'un
    identifiant lisible, et si la case est sur le rayon du regard dans la portée de F3 (mêmes recoupements que le bloc
    visé, position et angles lus sur la même trame)."""
    def unknown(quality, evidence):
        return Field.unknown(quality, captured_at, evidence)

    if state is F3State.REDUCED:
        return unknown(Quality.MASKED, "reduced_debug_info : fluide visé absent de F3")
    if scan.dimmed:
        return unknown(Quality.UNREADABLE, "F3 assombri derrière un menu : fluide visé non lu")
    status, entry = one("fluid")
    if status == "dup":
        return unknown(Quality.UNREADABLE, "ligne de fluide visé en double")
    if status == "absent":
        return unknown(Quality.UNREADABLE, "ligne de fluide visé absente : aucune absence n'est prouvée (elle peut "
                                           "sortir de l'écran sous les étiquettes du bloc visé)")
    side, slot, match = entry
    if fmt.target_side != "any" and side != fmt.target_side:
        return unknown(Quality.UNREADABLE, "ligne de fluide visé hors de la colonne attendue")
    block = tuple(int(match[axis]) for axis in "xyz")
    if any(abs(c) > MAX_XZ for c in block):
        return unknown(Quality.UNREADABLE, "fluide visé hors des limites du monde")
    if not (position.ok and yaw.ok and pitch.ok and checks.target_ray and checks.target_max_distance is not None):
        return unknown(Quality.UNREADABLE, "recoupement du fluide visé impossible sans position et regard lus")
    if not _target_reachable(position.value, yaw.value, pitch.value, block, checks):
        return unknown(Quality.INCONSISTENT, "le fluide visé est incompatible avec la position et le regard")
    following = scan.texts.get((side, slot + 1))
    id_match = fmt.target_id.fullmatch(following) if following else None
    if not id_match:
        return unknown(Quality.UNREADABLE, "identifiant du fluide visé absent ou illisible")
    return Field.valid((block, id_match["id"]), Source.SCREEN, FULL_CONFIDENCE, captured_at,
                       "ligne de fluide visé de F3, recoupée par le rayon du regard")


ENTITY_CUT = "entité visée présente, son identifiant est sous le bas de l'écran"


def _target_entity(scan, captured_at, fmt, state):
    """Entité visée (S8) : identifiant de la ligne qui suit « Targeted Entity » dans la colonne ``target_side``.
    Jamais devinée : F3 réduit, ligne en double, identifiant illisible, menu par-dessus ou zone recouverte donnent un
    champ inconnu ; l'absence de l'en-tête vaut « aucune entité visée » aux mêmes conditions que le bloc visé. Ne
    modifie ni les problèmes de la lecture ni les autres champs."""
    def unknown(quality, evidence):
        return Field.unknown(quality, captured_at, evidence)

    if state is F3State.REDUCED:
        return unknown(Quality.MASKED, "reduced_debug_info : entité visée absente de F3")
    sides = ("left", "right") if fmt.target_side == "any" else (fmt.target_side,)
    headers = [(side, slot) for (side, slot), text in scan.texts.items()
               if side in sides and fmt.target_entity.fullmatch(text)]
    if len(headers) > 1:
        return unknown(Quality.UNREADABLE, "ligne d'entité visée en double")
    if headers:
        side, slot = headers[0]
        following = scan.texts.get((side, slot + 1))
        match = fmt.target_id.fullmatch(following) if following else None
        if match:
            return Field.valid(match["id"], Source.SCREEN, LINE_CONFIDENCE, captured_at,
                               "identifiant de l'entité visée")
        if (side, slot + 1) in scan.clipped:
            return _covered(captured_at)
        if following is None and scan.overflows(side) and (side, slot + 1) not in scan.unreadable_slots:
            return unknown(Quality.MASKED, ENTITY_CUT)
        return unknown(Quality.UNREADABLE, "identifiant de l'entité visée absent ou illisible")
    if scan.may_hide_header(fmt.target_side):
        return unknown(Quality.UNREADABLE, "ligne absente, une ligne illisible pourrait être celle-ci")
    if scan.clipped_on(fmt.target_side):
        return _covered(captured_at)
    if scan.dimmed:
        return unknown(Quality.UNREADABLE, "entité visée absente ou masquée par l'interface")
    hidden = _absence_hidden(scan, fmt)
    if hidden is not None:
        return unknown(Quality.UNREADABLE, hidden.replace("« rien n'est visé »", "« aucune entité visée »"))
    if scan.overflows(fmt.target_side):  # vu en jeu (1.20.6) : pierre visée sous l'eau
        return unknown(Quality.MASKED, "colonne pleine : la ligne d'entité visée a pu sortir de l'écran")
    return Field.valid(None, Source.SCREEN, ABSENCE_CONFIDENCE, captured_at, "aucune ligne d'entité visée")


def _target_reachable(position, yaw, pitch, block, checks):
    px, py, pz = position
    lo = [c - checks.ray_margin for c in block]
    hi = [c + 1 + checks.ray_margin for c in block]
    yaw_r, pitch_r = math.radians(yaw), math.radians(pitch)
    direction = (-math.sin(yaw_r) * math.cos(pitch_r), -math.sin(pitch_r), math.cos(yaw_r) * math.cos(pitch_r))
    for height in checks.eye_heights:
        eye = (px, py + height, pz)
        if checks.target_max_distance is not None:
            near = math.sqrt(sum(max(c - e, 0.0, e - (c + 1)) ** 2 for c, e in zip(block, eye, strict=True)))
            if near > checks.target_max_distance:
                continue
        if not checks.target_ray:
            return True
        t_min, t_max = 0.0, checks.target_max_distance if checks.target_max_distance is not None else math.inf
        for axis in range(3):
            if abs(direction[axis]) < 1e-9:
                if not lo[axis] <= eye[axis] <= hi[axis]:
                    t_min, t_max = 1.0, 0.0
                    break
                continue
            t1, t2 = (lo[axis] - eye[axis]) / direction[axis], (hi[axis] - eye[axis]) / direction[axis]
            t_min, t_max = max(t_min, min(t1, t2)), min(t_max, max(t1, t2))
        if t_min <= t_max:
            return True
    return False


# ---------------------------------------------------------------------------------------------------
# Ouverture de F3 (décision Q3, précisée en 1.8) : décision et preuve attendue, sans aucune entrée
# ---------------------------------------------------------------------------------------------------

class OpenReason(StrEnum):
    F3_CLOSED = "f3_closed"  # F3 fermé de façon certaine : appuyer
    ALREADY_OPEN = "already_open"
    REDUCED_DEBUG_INFO = "reduced_debug_info"  # F3 ouvert ne montrerait rien de plus (Q6)
    PROFILE_BLOCKING = "profile_blocking"
    STATE_UNCERTAIN = "state_uncertain"
    INTERFACE_NOT_WORLD = "interface_not_world"
    UNKNOWN_KEY = "unknown_key"
    STALE = "stale"
    INVALID = "invalid"


@dataclass(frozen=True)
class F3Expectation:
    """Observation distincte qui prouve l'effet : trame strictement postérieure (``seq`` et ``captured_at``)
    montrant F3 ouvert, avec ou sans lignes de position (``REDUCED`` prouve aussi que F3 est ouvert)."""

    after_seq: int
    not_before: float
    states: tuple = (F3State.OPEN, F3State.REDUCED)


@dataclass(frozen=True)
class F3OpenDecision:
    press: bool
    reason: OpenReason
    detail: str
    key: str | None = None  # nom de la touche chez le client
    key_code: int | None = None  # code physique (``screen_profile``)
    expectation: F3Expectation | None = None
    problems: tuple[Problem, ...] = ()


def decide_f3_open(reading: F3Reading, profile: ClientProfile, *, seq, captured_at, now=None, max_age=MAX_AGE,
                   interface: Field | None = None, key=F3_KEY, key_code=None,
                   resolver=physical_key_code) -> F3OpenDecision:
    """Faut-il appuyer sur F3 ? Seulement si la trame montre F3 fermé de façon certaine, sans
    ``reducedDebugInfo`` (réglage du profil), avec un profil non bloquant, une lecture récente et, si
    ``interface`` est fournie, la vue de jeu. ``seq``/``captured_at`` : identité de la trame décidée.

    F3 est une touche physique fixe en vanilla : ``key`` (nom du client, résolu par ``resolver``) ou ``key_code``
    la surchargent par configuration. Le motif ``unknown_format`` (version
    inconnue, que la lecture de F3 sert justement à lever) n'empêche pas l'ouverture ; tout autre motif du profil
    (``unknown_keys``, ``unreadable_scale``) la bloque.
    """
    if (type(seq) is not int or seq < 0 or type(captured_at) not in (int, float) or not math.isfinite(captured_at)
            or not isinstance(reading, F3Reading)):
        return _refuse(OpenReason.INVALID, "décision F3 : identité de trame ou lecture invalide")
    if now is not None and now - captured_at > max_age:
        return _refuse(OpenReason.STALE, "observation périmée : aucune touche")
    reasons = [r for r in profile.reasons if r.value != "unknown_format"]
    if reasons:
        return _refuse(OpenReason.PROFILE_BLOCKING, "profil bloquant : " + ", ".join(r.value for r in reasons))
    if profile.reduced_debug_info.ok and profile.reduced_debug_info.value is True:
        return _refuse(OpenReason.REDUCED_DEBUG_INFO, "reducedDebugInfo actif (profil) : F3 ne montrerait rien de plus")
    if interface is not None and not (interface.ok and interface.value is Interface.WORLD):
        return _refuse(OpenReason.INTERFACE_NOT_WORLD, "la vue de jeu n'est pas établie : aucune touche")
    if reading.state is F3State.REDUCED:
        return _refuse(OpenReason.REDUCED_DEBUG_INFO, "F3 ouvert en information réduite (serveur ou réglage)")
    if reading.state is F3State.OPEN:
        return _refuse(OpenReason.ALREADY_OPEN, "F3 est déjà ouvert : une touche le fermerait")
    if reading.state is not F3State.CLOSED:
        return _refuse(OpenReason.STATE_UNCERTAIN, "l'état de F3 n'est pas établi : une touche pourrait le fermer")
    code = key_code if key_code is not None else resolver(key)
    if type(code) is not int or code <= 0:
        return _refuse(OpenReason.UNKNOWN_KEY, f"touche de F3 inconnue ({key})")
    return F3OpenDecision(True, OpenReason.F3_CLOSED, "F3 fermé de façon certaine", key if key_code is None else None,
                          code, F3Expectation(seq, captured_at),
                          (Problem("f3_closed", "f3", "F3 fermé : ouverture demandée"),))


def _refuse(reason, detail):
    return F3OpenDecision(False, reason, detail)


class F3Verdict(StrEnum):
    CONFIRMED = "confirmed"
    NOT_DISTINCT = "not_distinct"  # trame non postérieure : aucune preuve
    NOT_VISIBLE = "not_visible"  # F3 toujours fermé : effet absent ou en retard, ne pas réappuyer sans observation
    UNCERTAIN = "uncertain"


@dataclass(frozen=True)
class F3Check:
    verdict: F3Verdict
    detail: str

    @property
    def confirmed(self):
        return self.verdict is F3Verdict.CONFIRMED


def verify_f3_opened(expectation: F3Expectation, reading: F3Reading, *, seq, captured_at) -> F3Check:
    """Vérifie l'effet de la touche sur une observation distincte de celle qui a motivé la décision."""
    if type(seq) is not int or type(captured_at) not in (int, float) or not math.isfinite(captured_at):
        return F3Check(F3Verdict.UNCERTAIN, "identité de la trame de preuve invalide")
    if seq <= expectation.after_seq or captured_at <= expectation.not_before:
        return F3Check(F3Verdict.NOT_DISTINCT, "aucune observation distincte de celle qui a motivé la touche")
    if reading.state in expectation.states:
        return F3Check(F3Verdict.CONFIRMED, "F3 est ouvert sur une trame postérieure")
    if reading.state is F3State.CLOSED:
        return F3Check(F3Verdict.NOT_VISIBLE, "F3 toujours fermé : effet absent ou en retard")
    return F3Check(F3Verdict.UNCERTAIN, "état de F3 non établi après la touche")


__all__ = [
    "DEFAULT_CHECKS", "DEFAULT_FORMAT", "DEFAULT_GEOMETRY", "F3_KEY", "F3_STYLE", "F3_TARGET_RANGE", "F3Check",
    "F3Checks",
    "F3Expectation",
    "F3Format", "F3Geometry", "F3OpenDecision", "F3Reading", "F3State", "F3Verdict", "OpenReason",
    "MAX_STATE_ROWS", "decide_f3_open", "read_f3", "target_state_lines", "verify_f3_opened",
]
