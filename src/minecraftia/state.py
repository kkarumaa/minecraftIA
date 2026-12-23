"""Configuration and manually verified readings from native client captures."""

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from .window_selection import WindowConfigError, WindowCriteria, parse_window_criteria


class Uncertain(ValueError):
    """The evidence is insufficient to authorize another input."""


class FocusLost(Uncertain):
    """La fenêtre du client n'est plus au premier plan (ou a perdu le focus) : refus avant toute entrée. ``code`` est
    le motif stable ``focus_lost`` publié par le protocole (ajout additif v1, 2026-12-15)."""

    code = "focus_lost"


class MissionIdConflict(Uncertain):
    """Identifiant de mission déjà pris par une mission au contenu différent : ``code`` est le motif stable
    ``mission_id_conflict`` (ajout additif v1, 2026-12-15)."""

    code = "mission_id_conflict"


class SubMissionActive(Uncertain):
    """Refus sans effet : une sous-mission asynchrone tourne (E8.5 lot 2). ``code`` vaut ``sub_mission_active`` ;
    ``details`` (``request_id``, ``phase``, ``remaining_seconds``, ``overdue``, ``next_poll_seconds``) est publié à plat
    dans le corps d'erreur du protocole (ajout additif v1)."""

    code = "sub_mission_active"

    def __init__(self, message, details=None):
        super().__init__(message)
        self.details = dict(details or {})


class GoalRefused(Uncertain):
    """Refus d'un but de sous-mission avant toute entrée ; ``code`` : ``invalid_goal``, ``goal_unavailable``,
    ``no_recipe_book``…"""

    def __init__(self, message, code="invalid_goal"):
        super().__init__(message)
        self.code = code


def vector(values, size):
    if isinstance(values, (list, tuple)) and len(values) == size:
        try:
            if all(type(value) in (int, float) and math.isfinite(value) for value in values):
                return tuple(values)
        except OverflowError:
            pass
    raise Uncertain(f"Il faut {size} nombres finis.")


# Rayon maximal de la zone d'une session (blocs) : 20 jusqu'au 2026-12-18, relevé à 64 par décision du joueur
# (déplacement sur terrain naturel, itinéraires et recherche de ressources jusqu'à ``route.ROUTE_RADIUS``). Toute
# configuration valide auparavant le reste.
MAX_ZONE_RADIUS = 64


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
               "lang_member", "assets_dir", "assets_index", "client_jar", "resource_sources", "identity")
SCREEN_TEXT_KEYS = tuple(key for key in SCREEN_KEYS if key not in ("plugin_titles", "resource_sources", "identity"))
IDENTITY_KEYS = ("mode", "tolerance", "confirm_by_tooltip", "max_hover_per_read", "max_hover_per_mission")
IDENTITY_MODES = ("auto", "templates", "hover", "off")
CONFIRM_MODES = ("never", "ambiguous", "mutating")
MAX_RESOURCE_SOURCES = 16


@dataclass(frozen=True)
class IdentityConfig:
    """Sous-clé facultative ``screen.identity`` (identification des objets à l'écran, docs/identification-objets.md
    6.2). ``mode`` : ``auto`` et ``templates`` activent les gabarits calculés depuis les ressources du client dès que
    ``client_jar`` ou ``resource_sources`` est configuré ; ``hover`` et ``off`` les désactivent (le lecteur d'icônes
    reste celui de la calibration locale). ``tolerance`` : écart maximal par canal et par pixel (3 par défaut, comme
    ``screen_templates.DEFAULT_TOLERANCE``). ``confirm_by_tooltip`` et ``max_hover_per_read`` sont validés ici mais
    n'ont d'effet qu'avec le survol (lot ID4). ``max_hover_per_mission`` (clé additive, 12 par défaut) : survols
    d'apprentissage au plus par mission ; 0 désactive l'apprentissage automatique en mission."""

    mode: str = "auto"
    tolerance: int = 3
    confirm_by_tooltip: str = "mutating"
    max_hover_per_read: int = 4
    max_hover_per_mission: int = 12

    @property
    def templates_enabled(self):
        return self.mode in ("auto", "templates")


@dataclass(frozen=True)
class ScreenConfig:
    """Clé facultative ``screen`` de la configuration : ressources du client lues en lecture seule par le backend
    d'observation par écran (jamais écrites) et réglages propres à la session. Tout est facultatif ; ce qui manque
    est signalé à la manageuse (motif ``unknown_keys``, ``unknown_format``…), jamais supposé.

    ``instance_dir`` : dossier d'instance (``options.txt``). ``plugin_titles`` : liste blanche de titres de menus de
    plugin (Q10). ``version``, ``loader`` : déclarés, car ``options.txt`` ne les contient pas. ``font_path`` (+
    ``font_member`` si c'est une archive) : feuille de glyphes ``ascii.png``. ``lang_path`` (+ ``lang_member``) :
    fichier de langue, ou ``assets_dir`` (+ ``assets_index``) : dossier d'actifs du lanceur, d'où la langue de
    ``options.txt`` est lue. Les chemins relatifs s'entendent depuis le dossier de lancement.

    Identification des objets (lot ID2) : ``client_jar`` (jar du client, textures et modèles d'objets) et
    ``resource_sources`` (jars, zips ou dossiers de packs ou de mods, par priorité décroissante : le premier qui
    fournit un fichier l'emporte, le jar vient en dernier) sont lus en lecture seule ; ``identity`` règle le
    mode et la tolérance. Sans ``client_jar`` ni ``resource_sources``, rien ne change."""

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
    client_jar: str | None = None
    resource_sources: tuple = ()
    identity: IdentityConfig = IdentityConfig()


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
    values = {key: _screen_text(data, key, 1024 if key.endswith(("_dir", "_path", "_jar")) else 128)
              for key in SCREEN_TEXT_KEYS}
    for member, path in (("font_member", "font_path"), ("lang_member", "lang_path"), ("assets_index", "assets_dir")):
        if values[member] is not None and values[path] is None:
            raise Uncertain(f"screen.{member} exige screen.{path}.")
    if values["lang_path"] is not None and values["assets_dir"] is not None:
        raise Uncertain("screen : indiquer lang_path ou assets_dir, pas les deux.")
    sources = data.get("resource_sources", [])
    if (not isinstance(sources, list) or len(sources) > MAX_RESOURCE_SOURCES
            or any(not isinstance(item, str) or not item.strip() or item != item.strip() or len(item) > 1024
                   or any(ord(char) < 32 or ord(char) == 127 for char in item) for item in sources)):
        raise Uncertain(f"screen.resource_sources doit être une liste d'au plus {MAX_RESOURCE_SOURCES} chemins "
                        "(textes non vides, sans espace de bord ni caractère de contrôle).")
    return ScreenConfig(plugin_titles=tuple(dict.fromkeys(titles)), resource_sources=tuple(dict.fromkeys(sources)),
                        identity=parse_identity_config(data.get("identity")), **values)


def parse_identity_config(data):
    """Valide la sous-clé facultative ``screen.identity`` ; absente ou ``None`` : valeurs par défaut."""
    if data is None:
        return IdentityConfig()
    if not isinstance(data, dict) or set(data) - set(IDENTITY_KEYS):
        raise Uncertain("screen.identity : clés admises " + ", ".join(IDENTITY_KEYS) + ".")
    defaults = IdentityConfig()
    mode = data.get("mode", defaults.mode)
    confirm = data.get("confirm_by_tooltip", defaults.confirm_by_tooltip)
    if mode not in IDENTITY_MODES:
        raise Uncertain("screen.identity.mode : " + ", ".join(IDENTITY_MODES) + ".")
    if confirm not in CONFIRM_MODES:
        raise Uncertain("screen.identity.confirm_by_tooltip : " + ", ".join(CONFIRM_MODES) + ".")
    for key, low, high in (("tolerance", 0, 32), ("max_hover_per_read", 0, 16), ("max_hover_per_mission", 0, 64)):
        value = data.get(key, getattr(defaults, key))
        if type(value) is not int or not low <= value <= high:
            raise Uncertain(f"screen.identity.{key} doit être un entier de {low} à {high}.")
    return IdentityConfig(mode, data.get("tolerance", defaults.tolerance), confirm,
                          data.get("max_hover_per_read", defaults.max_hover_per_read),
                          data.get("max_hover_per_mission", defaults.max_hover_per_mission))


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


def parse_pause_stops_time(data):
    """Valide la clé facultative ``pause_stops_time`` (booléen ou absente) : ``true`` monde solo (le jeu s'arrête sous
    le menu de pause), ``false`` serveur (le temps continue). Absente (``None``) : inconnu, la pause élargit seulement
    l'intervalle de l'heure estimée (``DayClock``). Valeur sans effet sur les capacités ni sur ``asdict(Config)``."""
    value = data.get("pause_stops_time")
    if value is not None and type(value) is not bool:
        raise Uncertain("pause_stops_time doit être un booléen (true : solo, le temps s'arrête en pause ; "
                        "false : serveur, il continue) ou absent.")
    return value


def load_pause_stops_time(path):
    """Lit uniquement la clé ``pause_stops_time`` d'un fichier de configuration (``None`` si le fichier ou la clé
    manque)."""
    if path is None or not Path(path).is_file():
        return None
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise Uncertain("Configuration JSON invalide.")
    return parse_pause_stops_time(data)


def parse_start_anywhere(data):
    """Valide la clé facultative ``start_anywhere`` (DP7 du déplacement, docs/deplacement.md) : ``true`` permet de
    démarrer en vue de jeu à toute position lue dans la zone (avec la marge de déplacement), l'origine restant le
    centre du rayon ; absente ou ``false`` : le démarrage exige l'origine (comportement historique)."""
    value = data.get("start_anywhere", False)
    if type(value) is not bool:
        raise Uncertain("start_anywhere doit être un booléen (true : démarrage à toute position lue dans la zone).")
    return value


def start_anywhere(config):
    """Vrai si la configuration permet de démarrer hors de l'origine (DP7). Attribut hors des champs de ``Config`` :
    ``asdict(config)`` (contexte de la manageuse, réconciliation des requêtes en attente) ne change pas. Une copie
    par ``dataclasses.replace`` ne le garde pas (retour au comportement historique, plus strict)."""
    return getattr(config, "_start_anywhere", False) is True


def allow_start_anywhere(config, value=True):
    """Pose l'option DP7 sur ``config`` (chargement, tests) et rend ``config``."""
    if type(value) is not bool:
        raise Uncertain("start_anywhere doit être un booléen.")
    object.__setattr__(config, "_start_anywhere", value)
    return config


def _parse_breaking(data, zone, crafting_tables, furnaces, chests, bed):
    """``BreakPermissions`` de la clé facultative ``breaking`` (``None`` si absente). Import tardif : ``block_break``
    importe ce module. Les stations (coffres, lit, établis, fours) ne sont jamais cassables."""
    from .block_break import parse_breaking

    stations = (*chests, *crafting_tables, *furnaces, *([bed] if bed is not None else []))
    return parse_breaking(data, zone, stations)


def load_breaking(path, config):
    """Lit uniquement la clé ``breaking`` d'un fichier de configuration : ``BreakPermissions`` ou ``None`` (fichier ou
    clé absents). ``config`` : ``Config`` déjà chargée (zone et stations). Rien n'entre dans ``Config``."""
    if path is None or not Path(path).is_file():
        return None
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise Uncertain("Configuration JSON invalide.")
    return _parse_breaking(data, config.zone, config.crafting_tables, config.furnaces, config.chests, config.bed)


def _read_config_data(path):
    """Dictionnaire JSON d'un fichier de configuration, ou ``None`` si le chemin manque ou n'est pas un fichier."""
    if path is None or not Path(path).is_file():
        return None
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise Uncertain("Configuration JSON invalide.")
    return data


def load_survival(path):
    """Lit uniquement la clé facultative ``survival`` (garde-fous de santé et de faim, docs/monde-survie.md S5) :
    ``SurvivalLimits`` (valeurs par défaut si le fichier ou la clé manque). Rien n'entre dans ``Config``."""
    from .survival import DEFAULT_SURVIVAL, parse_survival

    data = _read_config_data(path)
    return DEFAULT_SURVIVAL if data is None else parse_survival(data)


def load_fighting(path):
    """Lit uniquement la clé facultative ``fighting`` (combat minimal, docs/monde-survie.md S8) : ``FightPermissions``
    ou ``None`` (fichier ou clé absents : ``attack_entity`` n'est pas offert). Rien n'entre dans ``Config``."""
    from .survival import parse_fighting

    data = _read_config_data(path)
    return None if data is None else parse_fighting(data)


def load_water(path):
    """Lit uniquement la clé facultative ``water`` (réglages de l'eau, docs/eau-et-bateaux.md BUT-06) :
    ``WaterSettings`` (valeurs par défaut si le fichier ou la clé manque). Rien n'entre dans ``Config``."""
    from .water_config import DEFAULT_WATER, parse_water

    data = _read_config_data(path)
    return DEFAULT_WATER if data is None else parse_water(data)


def _block_list(data, key):
    """Liste facultative de blocs ``[x, y, z]`` d'une clé de configuration (absente : vide)."""
    supplied = data.get(key, [])
    if not isinstance(supplied, list):
        raise Uncertain(f"La clé {key} doit être un tableau de coordonnées.")
    return tuple(vector(block, 3) for block in supplied)


@dataclass(frozen=True)
class Config:
    zone: Zone
    dimension: str
    bed: tuple | None
    chests: tuple
    window: WindowCriteria = WindowCriteria()
    require_day: bool = True  # contrainte de session : un coffre (ouverture, transfert) exige le jour confirmé
    # Clés facultatives (lot E8.1, docs/fabrication-cuisson.md D4) : établis et fours autorisés de la session, même
    # forme et mêmes validations que ``chests``. Absentes : listes vides. Pas encore utilisées par le moteur.
    crafting_tables: tuple = ()
    furnaces: tuple = ()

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
            crafting_tables = _block_list(data, "crafting_tables")
            furnaces = _block_list(data, "furnaces")
            dimension = data["dimension"]
        except (KeyError, TypeError) as exc:
            raise Uncertain("Configuration incomplète ou invalide.") from exc
        if not (0 < radius <= MAX_ZONE_RADIUS and 1 <= travel <= 3 and radius > travel):
            raise Uncertain(f"Rayon ≤ {MAX_ZONE_RADIUS} et marge de déplacement entre 1 et 3 blocs.")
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
        blocks = [*chests, *([bed] if bed is not None else []), *crafting_tables, *furnaces]
        if (len(set(blocks)) != len(blocks)
                or any(any(type(value) is not int for value in block)
                       or not zone.contains(tuple(value + 0.5 for value in block))
                       for block in (*crafting_tables, *furnaces))):
            raise Uncertain("Coffres, lit, établis et fours distincts, en coordonnées entières dans la zone.")
        try:
            window = parse_window_criteria(data.get("window"))
        except WindowConfigError as exc:
            raise Uncertain(str(exc)) from exc
        # La clé ``screen`` est validée ici mais n'entre pas dans ``Config`` : ``asdict(config)`` figure dans le
        # contexte de la manageuse et dans les reçus de qualification, qui ne doivent ni changer ni exposer de chemins.
        parse_screen_config(data.get("screen"))
        # Même principe pour ``pause_stops_time`` (heure estimée, E8.4) : validée ici, lue à part.
        parse_pause_stops_time(data)
        # Idem pour ``breaking`` (cassage d'un bloc, docs/monde-casser.md C1) : validée ici, lue à part.
        _parse_breaking(data, zone, crafting_tables, furnaces, chests, bed)
        # Et pour ``placing`` (poser un bloc, docs/monde-poser.md) : validée ici, lue à part par
        # ``block_place.load_placing(path, config.zone, stations)`` (``stations`` : coffres, lit, établis, fours, jamais
        # posables). Import local : ``block_place`` importe ce module.
        from .block_place import parse_placing

        parse_placing(data, zone, (*chests, *([bed] if bed is not None else []), *crafting_tables, *furnaces))
        # Et ``collect_drops`` (ramassage des objets tombés) : validée ici, lue à part (import tardif : le module
        # importe ``state``).
        from .collect_drops import parse_collect_drops

        parse_collect_drops(data)
        # Et ``survival`` et ``fighting`` (docs/monde-survie.md S5, S8) : validées ici, lues à part par
        # ``load_survival`` et ``load_fighting`` (import tardif : ``survival`` importe ce module).
        from .survival import parse_fighting, parse_survival

        parse_survival(data)
        parse_fighting(data)
        # Et ``water`` (docs/eau-et-bateaux.md BUT-06) : validée ici, lue à part par ``load_water`` (import tardif :
        # ``water_config`` importe ce module).
        from .water_config import parse_water

        parse_water(data)
        # Et ``start_anywhere`` (DP7) : validée ici, portée hors des champs (``asdict(config)`` inchangé, dette E8.1).
        anywhere = parse_start_anywhere(data)
        config = cls(zone, dimension, bed, chests, window, parse_require_day(data), crafting_tables, furnaces)
        return allow_start_anywhere(config, anywhere) if anywhere else config


@dataclass(frozen=True)
class Reading:
    position: tuple
    yaw: float
    pitch: float
    dimension: str
    phase: str | None  # Une observation écran peut laisser la phase inconnue.
    screen: str
    stationary: bool
    empty_hands: bool | None  # inconnu (None) seulement sous un menu où les mains ne sont pas établies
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
