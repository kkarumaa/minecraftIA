"""Lecture de l'écran F3, recoupements et ouverture de F3 (lot L3, sections 1.5, 2.2, 4.1 et 1.8 de
docs/observation-ecran.md).

À partir d'une trame (``FrameLike``) et du ``ClientProfile``, ``read_f3`` lit les lignes de F3 par gabarits
(``screen_text``), en extrait position, orientation, dimension, bloc visé et type, et produit des ``Field``
validés ou inconnus : **une valeur non validée n'est jamais devinée**. Le module distingue explicitement
``f3_closed`` (aucun texte F3, certain) et ``reduced_debug_info`` (F3 ouvert sans les lignes de position et de bloc
visé) par des ``Problem`` ; une zone recouverte ou un glyphe ambigu donne ``UNREADABLE``, jamais ``MASKED``.

Les formats des lignes sont un jeu de motifs **par défaut, à titre d'hypothèse** : établis de mémoire pour 1.20.x,
non vérifiés dans ce dépôt. Ils sont remplaçables (``F3Format``) et à qualifier sur l'instance vanilla 1.20.6
avant tout usage réel, de même que la géométrie (``F3Geometry``) et les couleurs (``TextStyle``).

``decide_f3_open`` et ``verify_f3_opened`` sont des fonctions pures : elles décident s'il faut appuyer sur F3 et
quelle observation distincte prouve l'effet ; aucune entrée n'est envoyée ici (l'exécution relève de E6).
"""

import math
import re
from dataclasses import dataclass, field
from enum import StrEnum

from .engine import MAX_AGE
from .screen_contracts import Rect, frame_ok
from .screen_observation import DIMENSION, NOT_READ, Field, Interface, Problem, Quality, Source, WorldReading
from .screen_profile import ClientProfile, physical_key_code
from .screen_text import DEFAULT_STYLE, GlyphFont, TemplateGlyphReader, TextStyle
from .state import Uncertain

MAX_XZ = 30_000_000.0  # limite du monde (bordure maximale), au-delà la lecture est refusée
MAX_Y = 32768.0
FULL_CONFIDENCE = 1.0  # champ recoupé par une autre ligne
LINE_CONFIDENCE = 0.95  # une ligne lue par gabarits exacts, non recoupée
ABSENCE_CONFIDENCE = 0.8  # absence de ligne de bloc visé : « rien n'est visé »
POSITION_NOT_CROSSED = 0.9  # position lue sans la ligne « Block » pour la recouper
F3_KEY = "key.keyboard.f3"  # touche physique fixe en vanilla (pas un raccourci d'options.txt) ; surchargeable
DIRECTIONS = {"north": 180.0, "east": -90.0, "south": 0.0, "west": 90.0}  # lacet central de chaque direction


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
    - ``target`` : ``x``, ``y``, ``z`` ; ``target_id`` (ligne suivante) : ``id``.

    Les valeurs par défaut sont une hypothèse (1.20.x de mémoire), à qualifier ; ``position_side`` et ``target_side``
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
    position_side: str = "left"
    target_side: str = "right"
    # Identifiant de bloc -> type du moteur (comme l'adaptateur Forge) ; tout autre bloc : type None (valide).
    target_types: tuple = (("minecraft:chest", "chest"), ("minecraft:crafting_table", "crafting_table"),
                           ("minecraft:furnace", "furnace"))
    bed_pattern: re.Pattern = re.compile(r"minecraft:[a-z_]+_bed")

    def __post_init__(self):
        for name in ("version", "xyz", "block", "facing", "target", "target_id", "bed_pattern"):
            object.__setattr__(self, name, _compile(getattr(self, name)))
        object.__setattr__(self, "dimension", tuple(_compile(p) for p in self.dimension))
        if (self.position_side not in ("left", "right", "any") or self.target_side not in ("left", "right", "any")
                or not self.dimension):
            raise Uncertain("Format F3 invalide.")

    def classify(self, text):
        """``(clé, correspondance)`` de la ligne, ou ``None`` ; la ligne du type de bloc se rattache à la précédente."""
        for key in ("version", "xyz", "block", "facing", "target"):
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
    """Lignes de F3, en pixels d'interface (multipliés par l'échelle) : hypothèse vanilla, à qualifier."""

    first_line_y: int = 2
    pitch: int = 9
    max_lines: int = 40
    split: float = 0.5  # fraction de la largeur qui sépare colonne gauche et colonne droite ; une ligne qui la
    # franchit est coupée donc illisible (échec sûr)

    def __post_init__(self):
        if (any(type(v) is not int or v < 1 for v in (self.first_line_y, self.pitch, self.max_lines))
                or type(self.split) not in (int, float) or not 0.2 <= self.split <= 0.8):
            raise Uncertain("Géométrie F3 invalide.")


DEFAULT_GEOMETRY = F3Geometry()


@dataclass(frozen=True)
class F3Checks:
    """Recoupement entre bloc visé, position et orientation, activé par défaut (échec fermé).

    ``target_max_distance`` : portée maximale (œil -> bloc), 6,0 par défaut (portée d'interaction 4,5 de la 1.20.6
    plus une marge, à qualifier ; un client moddé peut l'augmenter, ``None`` la supprime) ; ``target_ray`` : le rayon
    du regard doit traverser le bloc (marge ``ray_margin``). Les hauteurs d'œil essayées couvrent debout, accroupi
    et nageant.
    """

    target_max_distance: float | None = 6.0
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

    def unreadable_on(self, side):
        return sum(self.unreadable.values()) if side == "any" else self.unreadable[side]


def read_f3(frame, profile: ClientProfile, *, captured_at, font: GlyphFont, format: F3Format = DEFAULT_FORMAT,
            geometry: F3Geometry = DEFAULT_GEOMETRY, checks: F3Checks = DEFAULT_CHECKS,
            style: TextStyle = DEFAULT_STYLE, alphabet=None, seq=None) -> F3Reading:
    """Lit F3 sur une trame. Ne lève pas pour un contenu illisible : les champs sont inconnus et ``problems``
    l'explique. ``Uncertain`` seulement pour des paramètres invalides (horodatage, police)."""
    if not frame_ok(frame):
        return _blind(captured_at, seq, Quality.UNREADABLE, "trame invalide")
    if not profile.gui_scale.ok or type(profile.gui_scale.value) is not int or profile.gui_scale.value < 1:
        return _blind(captured_at, seq, Quality.UNREADABLE, "échelle d'interface non validée", "profile.gui_scale")
    scale = profile.gui_scale.value
    reader = TemplateGlyphReader(font, scale, style=style, alphabet=alphabet)
    scan = scan_f3(frame, reader, geometry, captured_at)
    state = F3State.CLOSED if scan.lines == 0 else None  # sinon fixé après la reconnaissance des lignes
    return assemble_f3(scan, state, profile, captured_at, seq, format, checks)


def scan_f3(frame, reader, geometry, captured_at):
    scale, height = reader.scale, reader.line_height
    mid = (int(frame.width * geometry.split) // scale) * scale
    bands = (("left", 0, mid), ("right", mid, ((frame.width - mid) // scale) * scale))
    scan = _Scan()
    for slot in range(geometry.max_lines):
        top = (geometry.first_line_y + slot * geometry.pitch) * scale
        if top + height > frame.height:
            break
        for side, x, width in bands:
            if width < scale:
                continue
            result = reader.read_aligned(frame, Rect(x, top, width, height), captured_at=captured_at)
            if result.ok:
                scan.texts[(side, slot)] = result.value
                scan.lines += 1
            elif result.quality is Quality.UNREADABLE:
                scan.unreadable[side] += 1
                scan.lines += 1
    return scan


def _blind(captured_at, seq, quality, evidence, field_name="f3"):
    unknown = Field.unknown(quality, captured_at, evidence)
    return F3Reading(F3State.UNKNOWN, unknown, unknown, unknown, unknown, unknown, unknown,
                     problems=(Problem(quality.value, field_name, evidence),), captured_at=captured_at, seq=seq)


def assemble_f3(scan, state, profile, captured_at, seq, fmt, checks):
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
        return F3Reading(state, gone, gone, gone, gone, gone, gone, gone, gone, tuple(problems), captured_at, seq, 0)
    if not found:
        evidence = "du texte à l'écran mais aucune ligne F3 reconnue (format inconnu ou zone recouverte)"
        state = F3State.UNKNOWN
        unknown = fail("f3", Quality.UNREADABLE, evidence)
        return F3Reading(state, unknown, unknown, unknown, unknown, unknown, unknown, unknown, unknown,
                         tuple(problems), captured_at, seq, scan.lines)
    reduced = "xyz" not in found and "block" not in found and scan.unreadable_on(fmt.position_side) == 0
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
    position = _position(one, absent, fail, captured_at)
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
    target_block, target_type = _target(one, absent, fail, scan, captured_at, fmt, state, position, yaw, pitch, checks)
    return F3Reading(state, position, yaw, pitch, dimension, target_block, target_type, version, loader,
                     tuple(problems), captured_at, seq, scan.lines)


def _position(one, absent, fail, captured_at):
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
        return Field.valid(values, Source.SCREEN, POSITION_NOT_CROSSED, captured_at,
                           "ligne XYZ de F3, sans ligne Block pour la recouper")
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


def _target(one, absent, fail, scan, captured_at, fmt, state, position, yaw, pitch, checks):
    status, entry = one("target")
    if status == "dup":
        bad = fail("target_block", Quality.UNREADABLE, "ligne de bloc visé en double")
        return bad, bad
    if status == "absent":
        if state is F3State.REDUCED:
            gone = Field.unknown(Quality.MASKED, captured_at, "reduced_debug_info : bloc visé absent de F3")
            return gone, gone
        if scan.unreadable_on(fmt.target_side):
            bad = fail("target_block", Quality.UNREADABLE, "ligne absente, une ligne illisible pourrait être celle-ci")
            return bad, bad
        return (Field.valid(None, Source.SCREEN, ABSENCE_CONFIDENCE, captured_at, "aucune ligne de bloc visé"),
                Field.valid(None, Source.SCREEN, ABSENCE_CONFIDENCE, captured_at, "aucune ligne de bloc visé"))
    side, slot, match = entry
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
        reason = "ligne du type de bloc visé absente ou illisible"
        return target_block, fail("target_type", Quality.UNREADABLE, reason)
    return target_block, Field.valid(fmt.block_type(id_match["id"]), Source.SCREEN, LINE_CONFIDENCE, captured_at,
                                     "identifiant du bloc visé")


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
    "DEFAULT_CHECKS", "DEFAULT_FORMAT", "DEFAULT_GEOMETRY", "F3_KEY", "F3Check", "F3Checks", "F3Expectation",
    "F3Format", "F3Geometry", "F3OpenDecision", "F3Reading", "F3State", "F3Verdict", "OpenReason",
    "decide_f3_open", "read_f3", "verify_f3_opened",
]
