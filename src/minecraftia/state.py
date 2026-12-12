"""Configuration and manually verified readings from native client captures."""

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from .window_selection import WindowConfigError, WindowCriteria, parse_window_criteria


class Uncertain(ValueError):
    """The evidence is insufficient to authorize another input."""


def vector(values, size):
    if isinstance(values, (list, tuple)) and len(values) == size:
        try:
            if all(type(value) in (int, float) and math.isfinite(value) for value in values):
                return tuple(values)
        except OverflowError:
            pass
    raise Uncertain(f"Il faut {size} nombres finis.")


@dataclass(frozen=True)
class Zone:
    origin: tuple
    low: tuple
    high: tuple
    radius: float
    travel: float

    def contains(self, point, margin=0.0):
        # strict=False : comportement historique conservé, longueurs non garanties égales.
        return (math.dist(point, self.origin) <= self.radius - margin
                and all(low + margin <= value <= high - margin
                        for value, low, high in zip(point, self.low, self.high, strict=False)))


SCREEN_KEYS = ("instance_dir", "plugin_titles", "version", "loader", "font_path", "font_member", "lang_path",
               "lang_member", "assets_dir", "assets_index")


@dataclass(frozen=True)
class ScreenConfig:
    """Clé facultative ``screen`` de la configuration : ressources du client lues en lecture seule par le backend
    d'observation par écran (jamais écrites) et réglages propres à la session. Tout est facultatif ; ce qui manque
    est signalé à la manageuse (motif ``unknown_keys``, ``unknown_format``…), jamais supposé.

    ``instance_dir`` : dossier d'instance (``options.txt``). ``plugin_titles`` : liste blanche de titres de menus de
    plugin (Q10). ``version``, ``loader`` : déclarés, car ``options.txt`` ne les contient pas. ``font_path`` (+
    ``font_member`` si c'est une archive) : feuille de glyphes ``ascii.png``. ``lang_path`` (+ ``lang_member``) :
    fichier de langue, ou ``assets_dir`` (+ ``assets_index``) : dossier d'actifs du lanceur, d'où la langue de
    ``options.txt`` est lue. Les chemins relatifs s'entendent depuis le dossier de lancement."""

    instance_dir: str | None = None
    plugin_titles: tuple = ()
    version: str | None = None
    loader: str | None = None
    font_path: str | None = None
    font_member: str | None = None
    lang_path: str | None = None
    lang_member: str | None = None
    assets_dir: str | None = None
    assets_index: str | None = None


def _screen_text(data, key, limit):
    value = data.get(key)
    if value is None:
        return None
    if (not isinstance(value, str) or not value.strip() or value != value.strip() or len(value) > limit
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise Uncertain(f"screen.{key} doit être un texte non vide, sans espace de bord ni caractère de contrôle.")
    return value


def parse_screen_config(data):
    """Valide la clé facultative ``screen`` ; ``None`` (clé absente) donne ``None`` : le backend écran n'est pas
    configuré. Les clés inconnues, les types invalides et les combinaisons incohérentes sont refusés."""
    if data is None:
        return None
    if not isinstance(data, dict) or set(data) - set(SCREEN_KEYS):
        raise Uncertain("screen : clés admises " + ", ".join(SCREEN_KEYS) + ".")
    titles = data.get("plugin_titles", [])
    if (not isinstance(titles, list) or len(titles) > 64
            or any(not isinstance(title, str) or not title.strip() or len(title) > 256 for title in titles)):
        raise Uncertain("screen.plugin_titles doit être une liste d'au plus 64 titres (textes non vides).")
    values = {key: _screen_text(data, key, 1024 if key.endswith(("_dir", "_path")) else 128)
              for key in SCREEN_KEYS if key != "plugin_titles"}
    for member, path in (("font_member", "font_path"), ("lang_member", "lang_path"), ("assets_index", "assets_dir")):
        if values[member] is not None and values[path] is None:
            raise Uncertain(f"screen.{member} exige screen.{path}.")
    if values["lang_path"] is not None and values["assets_dir"] is not None:
        raise Uncertain("screen : indiquer lang_path ou assets_dir, pas les deux.")
    return ScreenConfig(plugin_titles=tuple(dict.fromkeys(titles)), **values)


def load_screen_config(path):
    """Lit uniquement la clé ``screen`` d'un fichier de configuration (sans valider la zone), comme
    ``load_window_criteria`` ; ``None`` si le fichier ou la clé est absent."""
    if path is None:
        return None
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise Uncertain("Configuration JSON invalide.")
    return parse_screen_config(data.get("screen"))


def parse_require_day(data):
    """Valide la clé facultative ``require_day`` (booléen) ; absente, elle vaut ``True`` : un coffre exige le jour
    confirmé (comportement historique, mission de la ferme à fer). ``False`` retire cette contrainte de mission."""
    value = data.get("require_day", True)
    if type(value) is not bool:
        raise Uncertain("require_day doit être un booléen (true : un coffre exige le jour confirmé).")
    return value


def load_require_day(path):
    """Lit uniquement la clé ``require_day`` d'un fichier de configuration (``True`` si le fichier ou la clé manque)."""
    if path is None or not Path(path).is_file():
        return True
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise Uncertain("Configuration JSON invalide.")
    return parse_require_day(data)


@dataclass(frozen=True)
class Config:
    zone: Zone
    dimension: str
    bed: tuple | None
    chests: tuple
    window: WindowCriteria = WindowCriteria()
    require_day: bool = True  # contrainte de session : un coffre (ouverture, transfert) exige le jour confirmé

    @classmethod
    def load(cls, path):
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise Uncertain("Configuration JSON invalide.")
        try:
            origin = vector(data["origin"], 3)
            low = vector(data["base_min"], 3)
            high = vector(data["base_max"], 3)
            radius, travel = vector([data["radius"], data["max_travel"]], 2)
            bed = None if data.get("bed") is None else vector(data["bed"], 3)
            supplied_chests = data.get("chests", [])
            if not isinstance(supplied_chests, list):
                raise Uncertain("La liste des coffres doit être un tableau.")
            chests = tuple(vector(chest, 3) for chest in supplied_chests)
            dimension = data["dimension"]
        except (KeyError, TypeError) as exc:
            raise Uncertain("Configuration incomplète ou invalide.") from exc
        if not (0 < radius <= 20 and 1 <= travel <= 3 and radius > travel):
            raise Uncertain("Rayon ≤ 20 et marge de déplacement entre 1 et 3 blocs.")
        zone = Zone(origin, low, high, radius, travel)
        if not zone.contains(origin, travel + 0.02):
            raise Uncertain("Le départ doit être dans le volume avec sa marge de déplacement.")
        if not isinstance(dimension, str) or not re.fullmatch(r"[a-z0-9_.-]+:[a-z0-9_./-]+", dimension):
            raise Uncertain("Identifiant de dimension invalide.")
        if bed is not None and dimension != "minecraft:overworld":
            raise Uncertain("Le sommeil est pris en charge uniquement dans l’Overworld.")
        if (len(set(chests)) != len(chests) or bed in chests
                or any(any(type(value) is not int for value in block)
                       or not zone.contains(tuple(value + 0.5 for value in block))
                       for block in (bed, *chests) if block is not None)):
            raise Uncertain("Lit et coffres distincts, en coordonnées entières dans la zone.")
        try:
            window = parse_window_criteria(data.get("window"))
        except WindowConfigError as exc:
            raise Uncertain(str(exc)) from exc
        # La clé ``screen`` est validée ici mais n'entre pas dans ``Config`` : ``asdict(config)`` figure dans le
        # contexte de la manageuse et dans les reçus de qualification, qui ne doivent ni changer ni exposer de chemins.
        parse_screen_config(data.get("screen"))
        return cls(zone, dimension, bed, chests, window, parse_require_day(data))


@dataclass(frozen=True)
class Reading:
    position: tuple
    yaw: float
    pitch: float
    dimension: str
    phase: str | None  # Une observation écran peut laisser la phase inconnue.
    screen: str
    stationary: bool
    empty_hands: bool
    target: tuple | None
    day_tick: int | None = None

    @classmethod
    def parse(cls, line):
        fields = line.split()
        if len(fields) not in (10, 13):
            raise Uncertain("Lecture incomplète. Utiliser les champs indiqués.")
        try:
            x, y, z, yaw, pitch = vector([float(value) for value in fields[:5]], 5)
            target = tuple(int(value) for value in fields[10:]) or None
        except ValueError as exc:
            raise Uncertain("Coordonnées ou angles illisibles.") from exc
        dimension, phase, screen, movement, hands = fields[5:10]
        phase, separator, tick = phase.partition("@")
        if separator and (not tick.isascii() or not tick.isdecimal() or len(tick) > 5 or int(tick) >= 24000):
            raise Uncertain("Heure du monde invalide. Indiquer un tick du cycle de 0 à 23999.")
        if (not -180 <= yaw <= 180 or not -90 <= pitch <= 90
                or phase not in {"jour", "nuit"}
                or screen not in {"jeu", "coffre", "lit"}
                or movement != "immobile" or hands not in {"vides", "occupees"}):
            raise Uncertain("Angles, phase, écran, immobilité ou mains incertains.")
        return cls((x, y, z), yaw, pitch, dimension, phase, screen, True,
                   hands == "vides", target, int(tick) if separator else None)
