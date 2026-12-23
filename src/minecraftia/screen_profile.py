"""Profil du client et sortie du parseur d'options (lot 0, section 3 de docs/observation-ecran.md).

Types du lot 0, puis logique pure du lot L2 : parseur d'``options.txt``, échelle d'interface effective,
table des raccourcis vers des codes physiques et construction du ``ClientProfile``. Ce module ne touche ni le
disque ni Windows (``runtime/client_files.py``). ``options.txt`` n'est jamais écrit.
"""

import hashlib
import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import StrEnum

from .screen_observation import NOT_READ, Field, Problem, Quality, Source, jsonable


class ProfileReason(StrEnum):
    """Motifs transmis à la manageuse quand une capacité est retirée à cause du profil."""

    UNKNOWN_KEYS = "unknown_keys"  # options.txt absent ou illisible : aucune entrée de jeu (Q5)
    UNREADABLE_SCALE = "unreadable_scale"  # échelle calculée et mesurée en désaccord
    UNKNOWN_FORMAT = "unknown_format"  # version de F3 inconnue : pas de lecture F3


@dataclass(frozen=True)
class OptionsReading:
    """Sortie brute du parseur d'options (immuable ; paires ordonnées plutôt que dictionnaires)."""

    found: bool  # fichier localisé et lu
    options: tuple[tuple[str, str], ...] = ()  # ("guiScale", "2"), ("key_key.forward", "key.keyboard.w")…
    duplicates: tuple[str, ...] = ()  # clés présentes plusieurs fois (la dernière l'emporte, à qualifier)
    truncated: bool = False  # fin de fichier anormale
    problems: tuple[Problem, ...] = ()

    def get(self, key, default=None):
        for name, value in reversed(self.options):
            if name == key:
                return value
        return default


@dataclass(frozen=True)
class ClientProfile:
    """Profil calculé au début de session et à chaque changement de fichier ou de fenêtre."""

    resolution: tuple[int, int]
    version: Field[str] = NOT_READ
    loader: Field[str] = NOT_READ
    language: Field[str] = NOT_READ
    gui_scale_option: Field[int | None] = NOT_READ  # réglage guiScale (0 = auto)
    gui_scale: Field[int] = NOT_READ  # échelle effective, vérifiée par mesure
    resource_packs: Field[tuple[str, ...]] = NOT_READ
    key_codes: Field[tuple[tuple[str, int], ...]] = NOT_READ  # (action, code physique) ; défauts jamais supposés
    raw_mouse_input: Field[bool] = NOT_READ
    pause_on_lost_focus: Field[bool] = NOT_READ
    mouse_sensitivity: Field[float] = NOT_READ
    invert_y: Field[bool] = NOT_READ
    fov: Field[float] = NOT_READ
    reduced_debug_info: Field[bool] = NOT_READ  # réglage joueur ; l'indicateur serveur n'est visible que par F3
    sneak_toggle: Field[bool] = NOT_READ  # « S'accroupir » : vrai si la touche bascule, faux si elle se maintient

    @property
    def reasons(self):
        """Motifs de profil bloquant les actions ; vide si le profil n'en impose aucun."""
        reasons = []
        if not self.key_codes.ok:
            reasons.append(ProfileReason.UNKNOWN_KEYS)
        if not self.gui_scale.ok:
            reasons.append(ProfileReason.UNREADABLE_SCALE)
        if not self.version.ok:
            reasons.append(ProfileReason.UNKNOWN_FORMAT)
        return tuple(reasons)

    @property
    def fingerprint(self):
        """Hash(version, chargeur, langue, échelle effective, résolution, packs), clé des calibrations.

        Une valeur inconnue entre dans l'empreinte comme telle : inconnu et valeur ne se confondent jamais.
        """
        parts = [self.version, self.loader, self.language, self.gui_scale, self.resource_packs]
        payload = {"resolution": list(self.resolution),
                   "parts": [[p.quality.value, jsonable(p.value)] for p in parts]}
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------------------------------------
# Lot L2 : parseur d'options.txt, échelle effective, raccourcis, construction du profil.
# --------------------------------------------------------------------------------------------------

CONFIG_CONFIDENCE = 0.9  # valeur lue dans un fichier de configuration : jamais 1.0 (réservé au recoupement)
MOUSE_CODE_BASE = 0x10000  # code d'un bouton de souris : MOUSE_CODE_BASE + indice (gauche 0, droit 1, milieu 2, 3…)
EXTENDED_FLAG = 0xE000  # code clavier : scancode | EXTENDED_FLAG pour les touches étendues (comme MapVirtualKeyExW)

# Actions sans lesquelles aucune entrée de jeu n'est permise (Q5) ; un raccourci requis absent, non lié,
# ambigu ou non reconnu rend ``key_codes`` inconnu. Les autres raccourcis lus sont ajoutés quand ils se résolvent.
REQUIRED_ACTIONS = (
    "key.forward", "key.left", "key.back", "key.right", "key.jump", "key.sneak", "key.inventory",
    "key.attack", "key.use", *(f"key.hotbar.{n}" for n in range(1, 10)),
)

# Touches clavier de Minecraft Java (noms GLFW ``key.keyboard.*``) -> (scancode PC, étendue).
# GLFW/Windows identifie la touche par sa position physique (table indexée par scancode, noms de la disposition
# US) : ``key.keyboard.w`` est la touche située à la place du W américain, même si l'étiquette est Z sur AZERTY.
# La disposition active ne change donc pas le scancode à envoyer (SendInput KEYEVENTF_SCANCODE). À qualifier
# sur 1.20.6 : un raccourci rebindé sur AZERTY doit produire le même scancode que dans le fichier.
_KEYBOARD = {
    **{c: (s, False) for c, s in zip("qwertyuiop", range(0x10, 0x1A), strict=True)},
    **{c: (s, False) for c, s in zip("asdfghjkl", range(0x1E, 0x27), strict=True)},
    **{c: (s, False) for c, s in zip("zxcvbnm", range(0x2C, 0x33), strict=True)},
    **{str(n): (n + 1, False) for n in range(1, 10)}, "0": (0x0B, False),
    **{f"f{n}": (0x3A + n, False) for n in range(1, 11)}, "f11": (0x57, False), "f12": (0x58, False),
    "f13": (0x64, False), "f14": (0x65, False), "f15": (0x66, False),
    **{f"keypad.{n}": (s, False) for n, s in enumerate((0x52, 0x4F, 0x50, 0x51, 0x4B, 0x4C, 0x4D, 0x47, 0x48, 0x49))},
    "keypad.decimal": (0x53, False), "keypad.add": (0x4E, False), "keypad.subtract": (0x4A, False),
    "keypad.multiply": (0x37, False), "keypad.divide": (0x35, True), "keypad.enter": (0x1C, True),
    "space": (0x39, False), "enter": (0x1C, False), "tab": (0x0F, False), "backspace": (0x0E, False),
    "escape": (0x01, False), "left.shift": (0x2A, False), "right.shift": (0x36, False),
    "left.control": (0x1D, False), "right.control": (0x1D, True), "left.alt": (0x38, False),
    "right.alt": (0x38, True), "left.win": (0x5B, True), "right.win": (0x5C, True), "menu": (0x5D, True),
    "caps.lock": (0x3A, False), "num.lock": (0x45, False), "scroll.lock": (0x46, False),
    "print.screen": (0x37, True), "insert": (0x52, True), "delete": (0x53, True), "home": (0x47, True),
    "end": (0x4F, True), "page.up": (0x49, True), "page.down": (0x51, True), "up": (0x48, True),
    "down": (0x50, True), "left": (0x4B, True), "right": (0x4D, True), "grave.accent": (0x29, False),
    "minus": (0x0C, False), "equal": (0x0D, False), "left.bracket": (0x1A, False),
    "right.bracket": (0x1B, False), "backslash": (0x2B, False), "semicolon": (0x27, False),
    "apostrophe": (0x28, False), "comma": (0x33, False), "period": (0x34, False), "slash": (0x35, False),
}
# Boutons de souris : left, right, middle, puis key.mouse.4, key.mouse.5…
_MOUSE = {"left": 0, "right": 1, "middle": 2}
_MOUSE_EXTRA = re.compile(r"key\.mouse\.([4-9]|[12][0-9]|3[01])$")  # indice GLFW 4..32 -> 3..31

KeyResolver = Callable[[str], "int | None"]


def physical_key_code(name):
    """Nom de touche Minecraft (``key.keyboard.w``, ``key.mouse.left``) -> code physique, ou None.

    Aucune disposition clavier n'intervient (voir la note de ``_KEYBOARD``). ``key.keyboard.unknown`` (touche
    non liée) et tout nom non reconnu donnent None : jamais de valeur devinée.
    """
    if not isinstance(name, str):
        return None
    if name.startswith("key.keyboard."):
        entry = _KEYBOARD.get(name[len("key.keyboard."):])
        if entry is None:
            return None
        scan, extended = entry
        return scan | (EXTENDED_FLAG if extended else 0)
    if name.startswith("key.mouse."):
        short = name[len("key.mouse."):]
        if short in _MOUSE:
            return MOUSE_CODE_BASE + _MOUSE[short]
        match = _MOUSE_EXTRA.fullmatch(name)
        if match:
            return MOUSE_CODE_BASE + int(match.group(1)) - 1
    return None


def is_mouse_code(code):
    return isinstance(code, int) and code >= MOUSE_CODE_BASE


def split_key_code(code):
    """Code clavier -> (scancode, étendue). Refuse un code de souris."""
    if not isinstance(code, int) or code < 0 or is_mouse_code(code):
        raise ValueError("Code de touche clavier invalide.")
    return code & 0xFF, bool(code & EXTENDED_FLAG)


def parse_options(text):
    """Texte d'``options.txt`` -> ``OptionsReading`` (jamais d'exception sur un contenu mal formé).

    Format ``clé:valeur`` par ligne ; la dernière occurrence d'une clé l'emporte à la lecture
    (``OptionsReading.get``) mais les doublons sont signalés. Un fichier vide ou sans saut de ligne final est
    tenu pour tronqué : sa dernière ligne, possiblement coupée, est écartée et signalée. Une ligne sans
    séparateur est un problème, pas une option. Les valeurs ne sont ni interprétées ni complétées ici.
    """
    if text is None:
        return OptionsReading(found=False)
    if text.startswith("\ufeff"):
        text = text[1:]
    truncated = not text.endswith("\n")
    lines = text.split("\n")
    problems = []
    if truncated:
        last = lines.pop()
        if last.strip():
            problems.append(Problem("unreadable", "options.txt", "dernière ligne incomplète écartée"))
    elif lines and lines[-1] == "":
        lines.pop()
    options, seen, duplicates = [], set(), []
    for number, raw in enumerate(lines, 1):
        line = raw.rstrip("\r")
        if not line.strip():
            continue
        name, separator, value = line.partition(":")
        if not separator or not name.strip():
            problems.append(Problem("unreadable", "options.txt", f"ligne {number} sans clé:valeur"))
            continue
        if name in seen and name not in duplicates:
            duplicates.append(name)
        seen.add(name)
        options.append((name, value))
    return OptionsReading(True, tuple(options), tuple(duplicates), truncated, tuple(problems))


def effective_gui_scale(option, width, height, force_unicode):
    """Échelle d'interface effective, d'après ``Window.calculateScale`` du client (à qualifier sur 1.20.6).

    Avec ``option`` 0 (auto), la plus grande échelle telle que largeur/échelle >= 320 et hauteur/échelle >= 240 ;
    avec ``option`` n > 0, la même boucle plafonnée à n. Police unicode forcée : une échelle impaire passe
    à la suivante. ``width``/``height`` : zone cliente en pixels. None si une entrée est invalide.
    """
    if any(type(v) is not int for v in (option, width, height)) or option < 0 or width < 1 or height < 1:
        return None
    if not isinstance(force_unicode, bool):
        return None
    scale = 1
    while (scale != option and scale < width and scale < height
           and width // (scale + 1) >= 320 and height // (scale + 1) >= 240):
        scale += 1
    if force_unicode and scale % 2 == 1:
        scale += 1
    return scale


def _unknown(raw, evidence):
    quality = Quality.MASKED if raw is None else Quality.UNREADABLE
    return Field.unknown(quality, evidence=evidence, source=Source.CONFIG)


def _config(value, evidence):
    return Field.valid(value, Source.CONFIG, CONFIG_CONFIDENCE, None, evidence)


def _read(reading, key, convert):
    """Champ lu dans les options : absent -> MASKED, non reconnu -> UNREADABLE, jamais deviné."""
    raw = reading.get(key)
    if raw is None:
        return _unknown(None, f"{key} absent")
    try:
        value = convert(raw)
    except (ValueError, TypeError):
        value = None
    if value is None:
        return _unknown(raw, f"{key} non reconnu")
    return _config(value, f"options.txt:{key}")


def _to_bool(raw):
    return {"true": True, "false": False}.get(raw)


def _to_int(raw):
    return int(raw) if re.fullmatch(r"\d{1,6}", raw) else None


def _to_float(raw):
    value = float(raw)
    return value if math.isfinite(value) else None


def _to_language(raw):
    return raw if re.fullmatch(r"[a-z]{2,3}_[a-z0-9]{2,3}", raw) else None


def _to_packs(raw):
    packs = json.loads(raw)
    if isinstance(packs, list) and all(isinstance(p, str) for p in packs):
        return tuple(packs)
    return None


def _to_fov(raw):
    """``fov`` est stocké normalisé (-1..1) ; degrés = 70 + 40 * valeur (à qualifier sur 1.20.6)."""
    value = _to_float(raw)
    return None if value is None or not -1.0 <= value <= 1.0 else 70.0 + 40.0 * value


def _to_sensitivity(raw):
    value = _to_float(raw)
    return value if value is not None and 0.0 <= value <= 1.0 else None  # valeur normalisée du fichier


def resolve_key_codes(reading, resolver=physical_key_code, required=REQUIRED_ACTIONS):
    """Table (action, code physique) des raccourcis effectifs, ou champ inconnu (motif ``unknown_keys``).

    Inconnu si le fichier est absent, tronqué, comporte des lignes illisibles, ou si une action requise est
    absente, liée à une touche non reconnue, ou définie plusieurs fois avec des valeurs différentes. Les
    raccourcis des défauts de Minecraft ne sont jamais supposés.
    """
    if not reading.found:
        return Field.unknown(Quality.MASKED, evidence="options.txt introuvable", source=Source.CONFIG)
    if reading.truncated or reading.problems:
        return Field.unknown(Quality.UNREADABLE, evidence="options.txt tronqué ou illisible", source=Source.CONFIG)
    values = {}
    for name, value in reading.options:
        if name.startswith("key_"):
            values.setdefault(name[4:], set()).add(value)
    table, missing, ambiguous = {}, [], []
    for action in sorted(set(values) | set(required)):
        candidates = values.get(action, set())
        code = resolver(next(iter(candidates))) if len(candidates) == 1 else None
        if len(candidates) > 1:
            ambiguous.append(action)
        elif code is None:
            if action in required:
                missing.append(action)
        else:
            table[action] = code
    if ambiguous:
        return Field.unknown(Quality.INCONSISTENT, evidence="raccourcis ambigus : " + ", ".join(ambiguous),
                             source=Source.CONFIG)
    if missing:
        return Field.unknown(Quality.UNREADABLE, evidence="raccourcis requis inconnus : " + ", ".join(missing),
                             source=Source.CONFIG)
    return _config(tuple(table.items()), "options.txt:key_*")


def build_client_profile(reading, resolution, *, version=None, loader=None, key_resolver=physical_key_code,
                         required_actions=REQUIRED_ACTIONS):
    """``OptionsReading`` + taille de la zone cliente -> ``ClientProfile`` (lecture seule, valeurs jamais devinées).

    ``version`` et ``loader`` ne se lisent pas dans options.txt : fournis par la configuration ou la détection
    de l'appelant, sinon inconnus. L'échelle effective est calculée, pas encore mesurée : voir
    ``confirm_gui_scale``.
    """
    width, height = resolution
    if not reading.found:
        gone = Field.unknown(Quality.MASKED, evidence="options.txt introuvable", source=Source.CONFIG)
        return ClientProfile(resolution=resolution, version=_given(version, "version"),
                             loader=_given(loader, "chargeur"), language=gone, gui_scale_option=gone,
                             gui_scale=gone, resource_packs=gone, key_codes=gone, raw_mouse_input=gone,
                             pause_on_lost_focus=gone, mouse_sensitivity=gone, invert_y=gone, fov=gone,
                             reduced_debug_info=gone)
    option = _read(reading, "guiScale", _to_int)
    unicode_font = _read(reading, "forceUnicodeFont", _to_bool)
    scale = None
    if option.ok and unicode_font.ok:
        scale = effective_gui_scale(option.value, width, height, unicode_font.value)
    if scale is None:
        gui_scale = Field.unknown(Quality.UNREADABLE, evidence="échelle non calculable", source=Source.DERIVED)
    else:
        gui_scale = Field.valid(scale, Source.DERIVED, 0.8, None,
                                "calculée depuis guiScale et la taille cliente, non mesurée")
    return ClientProfile(
        resolution=resolution, version=_given(version, "version"), loader=_given(loader, "chargeur"),
        language=_read(reading, "lang", _to_language), gui_scale_option=option, gui_scale=gui_scale,
        resource_packs=_read(reading, "resourcePacks", _to_packs),
        key_codes=resolve_key_codes(reading, key_resolver, required_actions),
        raw_mouse_input=_read(reading, "rawMouseInput", _to_bool),
        pause_on_lost_focus=_read(reading, "pauseOnLostFocus", _to_bool),
        mouse_sensitivity=_read(reading, "mouseSensitivity", _to_sensitivity),
        invert_y=_read(reading, "invertYMouse", _to_bool), fov=_read(reading, "fov", _to_fov),
        reduced_debug_info=_read(reading, "reducedDebugInfo", _to_bool),
        sneak_toggle=_read(reading, "toggleCrouch", _to_bool))


def _given(value, name):
    if isinstance(value, str) and value.strip():
        return _config(value.strip(), f"{name} fourni par la configuration")
    return NOT_READ


def confirm_gui_scale(profile, measured):
    """Recoupe l'échelle calculée avec la mesure (ex. largeur de la barre rapide / 182) ; renvoie un profil.

    Accord : échelle confirmée (source DERIVED, confiance 1.0). Désaccord ou mesure absente (None) : échelle
    inconnue, ce qui produit le motif ``unreadable_scale``. Un désaccord n'est jamais résolu en faveur du calcul.
    """
    computed = profile.gui_scale
    if not computed.ok:
        return profile
    if measured is None or measured != computed.value:
        return replace(profile, gui_scale=Field.unknown(
            Quality.INCONSISTENT, evidence=f"échelle calculée {computed.value}, mesurée {measured}",
            source=Source.DERIVED))
    return replace(profile, gui_scale=Field.valid(
        computed.value, Source.DERIVED, 1.0, None, "calculée et mesurée en accord"))
