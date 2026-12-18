"""Cassage d'un bloc : décisions pures de ``break_block`` (docs/monde-casser.md, C1 à C9).

Le module décide sans capture ni entrée : autorisations de session (``parse_breaking``, ``permits``), préconditions sur
une lecture complète (``check_break``), surveillance de l'appui maintenu (``BreakMonitor``), preuve finale sur une
lecture complète distincte (``prove_break``) et résultat (``BreakResult``). Les entrées, la capture et le temps réel
sont injectés par ``runtime``.

Rien n'est supposé : un champ inconnu n'est jamais pris pour « le bloc a disparu » ; seule une lecture connue qui
montre autre chose que le bloc visé le prouve.
"""

import math
import re
from dataclasses import dataclass

from .screen_f3 import F3_TARGET_RANGE
from .screen_target import eye_position
from .state import Uncertain

GAME_VIEW = "jeu"
BREAKING_KEYS = ("blocks", "deny", "area", "radius", "require_drop")
_BLOCK_ID = re.compile(r"#?[a-z0-9_.-]+:[a-z0-9_./-]+")


class BreakRefused(Uncertain):
    """Précondition non remplie : aucune entrée n'a été envoyée. ``code`` nomme le refus."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


# -- autorisations de session (C1) -------------------------------------------------------------------------------------

@dataclass(frozen=True)
class BreakPermissions:
    """Autorisations de cassage de la session. ``area`` : ``((x, y, z), (x, y, z))`` (bornes incluses) ou ``None`` ;
    ``radius`` : rayon autour de l'origine de la zone ou ``None`` ; ni l'un ni l'autre : toute la zone."""

    blocks: tuple
    deny: tuple
    area: tuple | None
    radius: float | None
    require_drop: bool
    zone: object
    stations: frozenset = frozenset()

    def to_dict(self):
        """Forme rendue à la manageuse (catalogue) : pas de coordonnées de stations."""
        return {"blocks": list(self.blocks), "deny": list(self.deny),
                "area": None if self.area is None else {"min": list(self.area[0]), "max": list(self.area[1])},
                "radius": self.radius, "require_drop": self.require_drop}


def _id_list(value, name, required):
    if value is None and not required:
        return ()
    if (not isinstance(value, list) or (required and not value)
            or not all(isinstance(v, str) and _BLOCK_ID.fullmatch(v) for v in value)):
        raise Uncertain(f"breaking.{name} doit être une liste{' non vide' if required else ''} d'identifiants "
                        "« espace:chemin » ou de tags « #espace:chemin ».")
    return tuple(dict.fromkeys(value))


def _corner(value, name):
    if (not isinstance(value, list) or len(value) != 3
            or not all(type(v) is int for v in value)):
        raise Uncertain(f"breaking.area.{name} doit être une liste de trois entiers.")
    return tuple(value)


def _station_set(stations):
    out = set()
    for pos in stations or ():
        try:
            if len(pos) != 3 or not all(isinstance(v, int | float) and math.isfinite(v) for v in pos):
                raise TypeError
        except TypeError:
            raise Uncertain("Station déclarée invalide (trois coordonnées attendues).") from None
        out.add(tuple(math.floor(v) for v in pos))
    return frozenset(out)


def _cell_centers(low, high):
    return [(x + 0.5, y + 0.5, z + 0.5) for x in (low[0], high[0]) for y in (low[1], high[1])
            for z in (low[2], high[2])]


def parse_breaking(data, zone, stations=()):
    """Valide la clé facultative ``breaking`` d'une configuration JSON : ``None`` si absente (``break_block`` n'est pas
    offert), sinon ``BreakPermissions``. ``Uncertain`` sur toute valeur invalide. ``stations`` : blocs déclarés
    (coffres, lit, établis, fours), jamais cassables."""
    value = data.get("breaking")
    if value is None:
        return None
    if not isinstance(value, dict):
        raise Uncertain("breaking doit être un objet JSON.")
    unknown = sorted(set(value) - set(BREAKING_KEYS))
    if unknown:
        raise Uncertain(f"breaking : clé inconnue {unknown[0]!r}.")
    blocks = _id_list(value.get("blocks"), "blocks", True)
    deny = _id_list(value.get("deny"), "deny", False)
    if "area" in value and "radius" in value:
        raise Uncertain("breaking : area et radius s'excluent (au plus l'un des deux).")
    area = radius = None
    if "area" in value:
        raw = value["area"]
        if not isinstance(raw, dict) or set(raw) != {"min", "max"}:
            raise Uncertain("breaking.area doit contenir exactement min et max.")
        low, high = _corner(raw["min"], "min"), _corner(raw["max"], "max")
        if any(a > b for a, b in zip(low, high, strict=True)):
            raise Uncertain("breaking.area : min doit être inférieur ou égal à max sur chaque axe.")
        if not all(zone.contains(c) for c in _cell_centers(low, high)):
            raise Uncertain("breaking.area doit être incluse dans la zone.")
        area = (low, high)
    if "radius" in value:
        radius = value["radius"]
        if type(radius) not in (int, float) or not math.isfinite(radius) or radius <= 0 or radius > zone.radius:
            raise Uncertain("breaking.radius doit être un nombre > 0 et au plus le rayon de la zone.")
    require_drop = value.get("require_drop", True)
    if type(require_drop) is not bool:
        raise Uncertain("breaking.require_drop doit être un booléen.")
    return BreakPermissions(blocks, deny, area, radius, require_drop, zone, _station_set(stations))


def _matches(entries, block_id, block_tags, unknown_matches):
    """Une entrée exacte correspond ; une entrée ``#tag`` correspond si ``block_tags`` le dit, ou si l'appartenance est
    inconnue et ``unknown_matches`` (interdiction prudente)."""
    for entry in entries:
        if not entry.startswith("#"):
            if entry == block_id:
                return True
            continue
        answer = block_tags(block_id, entry[1:]) if block_tags is not None else None
        if answer is True or (answer is None and unknown_matches):
            return True
    return False


def permits(permissions, block_pos, block_id, block_tags=None):
    """``(True, "allowed")`` ou ``(False, code)``. ``block_tags(block_id, tag) -> bool | None`` (``tag`` sans ``#``) ;
    appartenance inconnue : n'autorise pas, interdit."""
    if permissions is None:
        return False, "breaking_not_permitted"
    pos = tuple(block_pos)
    if pos in permissions.stations:
        return False, "station_protected"
    center = (pos[0] + 0.5, pos[1] + 0.5, pos[2] + 0.5)
    inside = permissions.zone.contains(center)
    if inside and permissions.area is not None:
        low, high = permissions.area
        inside = all(a <= p <= b for a, p, b in zip(low, pos, high, strict=True))
    if inside and permissions.radius is not None:
        inside = math.dist(center, permissions.zone.origin) <= permissions.radius
    if not inside:
        return False, "outside_area"
    if _matches(permissions.deny, block_id, block_tags, True):
        return False, "block_denied"
    if not _matches(permissions.blocks, block_id, block_tags, False):
        return False, "block_not_allowed"
    return True, "allowed"


# -- limites et préconditions (C3) -------------------------------------------------------------------------------------

@dataclass(frozen=True)
class BreakLimits:
    """Constantes de cassage ; toutes « à qualifier » en jeu (docs/monde-casser.md, mesures à faire)."""

    reach: float = 4.5  # blocs, œil -> centre du bloc ; à qualifier (portée d'interaction réelle)
    aim_tolerance: float = 2.0  # degrés de lacet et de tangage tolérés pendant l'appui ; à qualifier
    position_tolerance: float = 0.05  # blocs de déplacement toléré depuis le départ ; à qualifier
    max_age: float = 0.25  # s, âge maximal d'une lecture pendant l'appui
    blind_max: float = 0.30  # s sans lecture utilisable (ou sans bloc visé connu) tolérées pendant l'appui
    settle: float = 0.15  # s (3 ticks) avant la lecture de preuve, solo : le serveur intégré répond en un tick
    server_settle: float = 0.6  # s avant la lecture de preuve sur serveur (latence) ; à qualifier
    max_observation_age: float = 0.5  # s, âge maximal de la lecture complète précédant l'appui

    def __post_init__(self):
        values = (self.reach, self.aim_tolerance, self.position_tolerance, self.max_age, self.blind_max, self.settle,
                  self.server_settle, self.max_observation_age)
        valid = all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in values)
        if not valid or self.reach > F3_TARGET_RANGE:
            raise Uncertain("Limites de cassage invalides.")

    def settle_for(self, server):
        return self.server_settle if server else self.settle


DEFAULT_BREAK_LIMITS = BreakLimits()


def angle_gap(a, b):
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _block(value):
    return None if value is None else tuple(value)


def check_break(*, screen, reduced_debug, position, yaw, pitch, target_block, target_id, age, target, block,
                permissions, stations=frozenset(), drop=None, limits=DEFAULT_BREAK_LIMITS,
                block_tags=None, held_known=False, drop_learned=False):
    """Préconditions du cassage sur une lecture complète. Rend la portée (œil -> centre du bloc, en blocs) ou lève
    ``BreakRefused``. Aucune table de duretés (décision du joueur, 2026-12-18) : un bloc incassable se reconnaît à
    l'absence de progrès (``BreakTimes.record_no_progress``). ``drop`` : ``True``/``False``/``None`` (résultat de
    ``drops_with``, puis objet obtenu appris ; inconnu si l'objet tenu l'est). ``held_known`` : l'objet tenu a été lu
    (main vide comprise) : ``drop`` inconnu est alors accepté (fluidité, ci-dessous), sinon refusé par
    ``held_item_unknown`` (objet tenu réellement non lu ; ``drop_unknown`` n'est plus émis). ``yaw`` et
    ``pitch`` sont lus par l'appelant pour la visée ; ici ils doivent seulement être connus.

    Fluidité du cassage (décision du joueur du 2026-12-18) : avec ``require_drop``, un objet obtenu **inconnu** (objet
    tenu lu, tags muets, rien d'appris) n'est plus refusé : le premier cassage sert d'apprentissage. Une conclusion
    négative **apprise** (``drop`` faux et ``drop_learned`` vrai : « rien » observé) ne bloque jamais un cassage. Seul
    ``drop`` faux **par les données du jeu** (tags : outil d'un palier trop bas, par exemple le fer à la pioche en bois)
    refuse ``no_drop`` ; un objet tenu réellement non lu refuse toujours ``held_item_unknown``."""
    if screen != GAME_VIEW:
        raise BreakRefused("not_game_view", "Aucune vue de jeu prouvée : un menu ou un autre écran est ouvert.")
    if reduced_debug:
        raise BreakRefused("reduced_debug_info", "reducedDebugInfo : F3 ne montre ni position ni bloc visé.")
    if age is None or age > limits.max_observation_age or position is None or yaw is None or pitch is None:
        raise BreakRefused("observation_stale", "Lecture trop vieille ou incomplète : nouvelle observation requise.")
    target = _block(target)
    if _block(target_block) != target:
        raise BreakRefused("target_mismatch", "Le bloc visé n'est pas celui demandé.")
    if target_id != block:
        raise BreakRefused("block_mismatch", "L'identifiant du bloc visé diffère de celui attendu.")
    if permissions is not None and target in _station_set(stations):
        raise BreakRefused("station_protected", "Bloc déclaré (coffre, lit, établi, four) : jamais cassable.")
    allowed, code = permits(permissions, target, block, block_tags)
    if not allowed:
        raise BreakRefused(code, f"Cassage refusé ({code}).")
    center = (target[0] + 0.5, target[1] + 0.5, target[2] + 0.5)
    reach = math.dist(eye_position(position), center)
    if reach > limits.reach:
        raise BreakRefused("out_of_reach", f"Bloc hors de portée ({reach:.2f} > {limits.reach}).")
    if permissions.require_drop:
        if drop is None and not held_known:
            raise BreakRefused("held_item_unknown", "Objet tenu inconnu : l'objet obtenu ne peut pas être garanti.")
        if drop is False and not drop_learned:
            raise BreakRefused("no_drop", "Avec l'objet tenu, le cassage ne donnerait rien (données du jeu).")
    return reach


# -- surveillance de l'appui (C4) --------------------------------------------------------------------------------------

class BreakMonitor:
    """Décision à chaque lecture réduite pendant l'appui maintenu : ``None`` pour continuer, sinon le motif du
    relâchement (``broken`` ou une condition d'arrêt). Garde ``first_seen`` (capture de la première lecture qui montre
    le bloc visé) et ``broken_at`` (capture de la lecture qui montre le changement)."""

    def __init__(self, target, block, start_reading, started_at, *, budget, limits=DEFAULT_BREAK_LIMITS):
        if not start_reading.usable:
            raise Uncertain("unreadable: lecture de départ inutilisable.")
        if type(budget) not in (int, float) or not math.isfinite(budget) or budget <= 0:
            raise Uncertain("Délai de cassage invalide.")
        self.target, self.block, self.started_at, self.budget, self.limits = _block(target), block, started_at, \
            budget, limits
        self.start_position = tuple(start_reading.position.value)
        self.start_yaw, self.start_pitch = start_reading.yaw.value, start_reading.pitch.value
        self.reason = None
        self.first_seen = self.broken_at = self.last_seen = self.last_target_seen = None
        self.readings = self.unusable = 0

    def step(self, reading, now):
        limits = self.limits
        if now - self.started_at > self.budget:
            return self._stop("timeout")
        self.readings += 1
        if not reading.usable:
            self.unusable += 1
            seen = self.last_seen if self.last_seen is not None else self.started_at
            return self._stop("unreadable") if now - seen > limits.blind_max else None
        if reading.captured_at is None or now - reading.captured_at > limits.max_age:
            return self._stop("stale")
        self.last_seen = reading.captured_at
        if math.dist(reading.position.value, self.start_position) > limits.position_tolerance:
            return self._stop("moved")
        if (angle_gap(reading.yaw.value, self.start_yaw) > limits.aim_tolerance
                or abs(reading.pitch.value - self.start_pitch) > limits.aim_tolerance):
            return self._stop("aim_drift")
        if not reading.target_block.ok and getattr(reading, "nothing_targeted", False):
            self.last_target_seen = self.broken_at = reading.captured_at  # plus rien de visé, prouvé (face au ciel)
            return self._stop("broken")
        if not reading.target_block.ok:  # champ inconnu : jamais « cassé »
            seen = self.last_target_seen if self.last_target_seen is not None else self.started_at
            self.unusable += 1
            return self._stop("unreadable") if now - seen > limits.blind_max else None
        self.last_target_seen = reading.captured_at
        seen_block = _block(reading.target_block.value)
        if seen_block != self.target or (reading.target_id.ok and reading.target_id.value != self.block):
            self.broken_at = reading.captured_at
            return self._stop("broken")
        if self.first_seen is None and reading.target_id.ok:
            self.first_seen = reading.captured_at
        return None

    def _stop(self, reason):
        self.reason = reason
        return reason


# -- preuve et résultat (C7, C8, C9) -----------------------------------------------------------------------------------

@dataclass(frozen=True)
class FinalReading:
    """Valeurs simples d'une lecture complète distincte prise après ``settle``. ``target_known`` faux : bloc visé
    illisible (``target_block`` ``None`` signifie alors « inconnu » et non « rien visé »)."""

    screen: str
    position: tuple | None
    yaw: float | None
    pitch: float | None
    target_block: tuple | None
    target_id: str | None
    target_known: bool = True

    @classmethod
    def from_reading(cls, screen, reading):
        """Depuis un objet à champs ``Field`` (``TrackReading`` ou observation complète)."""
        known = reading.target_block.ok
        return cls(screen, reading.position.value if reading.position.ok else None,
                   reading.yaw.value if reading.yaw.ok else None, reading.pitch.value if reading.pitch.ok else None,
                   _block(reading.target_block.value) if known else None,
                   reading.target_id.value if reading.target_id.ok else None, known)


@dataclass(frozen=True)
class BreakResult:
    status: str  # broken | not_broken | uncertain
    reason: str
    released: str  # motif du relâchement
    position: tuple  # bloc cible
    block: str
    expected_drop: str | None = None  # identifiant « probable » de l'objet tombé (non qualifié : tables non lues)
    duration: float = 0.0
    measured_seconds: float | None = None  # du premier appui à la lecture qui montre le changement
    timing_source: str = "default"
    readings: int = 0
    unusable: int = 0
    server: bool = False
    drop: str = "unknown"  # expected (objet attendu) | none (connu comme « rien ») | unknown (ni tags ni appris)
    held: str = "unknown"  # objet tenu avant l'appui : identifiant, ``empty`` ou ``unknown`` (lot A, champs additifs)
    held_after: str = "unknown"  # objet tenu lu par la lecture complète finale, même vocabulaire
    tool_broken: bool | None = None  # main devenue vide pendant l'appui (outil usé) ; ``None`` : inconnu

    def to_dict(self):
        return {"status": self.status, "reason": self.reason, "released": self.released,
                "position": list(self.position), "block": self.block, "expected_drop": self.expected_drop,
                "duration": round(self.duration, 3),
                "measured_seconds": None if self.measured_seconds is None else round(self.measured_seconds, 3),
                "timing_source": self.timing_source, "readings": self.readings, "unusable": self.unusable,
                "server": self.server, "drop": self.drop, "held": self.held, "held_after": self.held_after,
                "tool_broken": self.tool_broken}


def held_name(known, value):
    """Nom d'un objet tenu pour le résultat : l'identifiant, ``empty`` (main vide lue) ou ``unknown`` (non lu)."""
    if not known:
        return "unknown"
    return "empty" if value in (None, "") else value


def tool_change(held, held_after):
    """Outil cassé pendant l'appui ? ``held`` et ``held_after`` : noms rendus par ``held_name``.

    En vanilla, un outil perd sa dernière durabilité au moment où le bloc casse : la main principale devient **vide**.
    Rend ``True`` si un objet tenu avant l'appui a laissé la main vide ; ``False`` si l'objet tenu est le même, ou s'il
    a changé autrement (autre objet en main : glissement de case, ramassage dans une case vide choisie : aucune
    conclusion) ; ``None`` si l'une des deux lectures manque. L'usure elle-même (barre de durabilité) n'est pas lue."""
    if held == "unknown" or held_after == "unknown":
        return None
    return held != "empty" and held_after == "empty"


def prove_break(target, block, released, final, *, start=None, monitor=None, server=False, reverted=False,
                duration=0.0, timing_source="default", drop=True, refill=False, limits=DEFAULT_BREAK_LIMITS):
    """Preuve sur ``final`` (``FinalReading`` ou ``None`` si illisible) après le relâchement. ``start`` : ``(position,
    yaw, pitch)`` de départ (pris du moniteur s'il est donné). ``released == "broken"`` : le moniteur a vu le
    changement. ``drop`` : ``True`` (objet attendu : ``expected_drop`` rend ``block``), ``False`` (connu comme
    « rien ») ou ``None`` (inconnu : ``expected_drop`` ``None``, mais le ramassage reste possible,
    preuve par tout gain).

    - ``broken`` : lecture finale valide, immobile, qui montre autre chose que (``target``, ``block``) ;
    - ``not_broken`` : le bloc est toujours visé avec le même identifiant et le moniteur n'a pas vu ``broken`` ;
    - ``uncertain`` : ``unreadable``, ``view_lost``, ``moved``, ou ``reverted`` (changement vu puis bloc revu : zone
      protégée ou latence serveur).

    ``refill`` (monde solo **prouvé**, lot A) : un changement vu par le moniteur puis le même identifiant revu à la
    même position est la chute du bloc du dessus (sable, gravier…) : ``broken`` motif ``refilled``. Sans ``refill``
    (serveur ou mode inconnu), la règle prudente reste ``reverted``. Aucune liste de blocs qui tombent n'est lue ni
    écrite : seul le mode du monde décide."""
    target = _block(target)
    seen_broken = released == "broken"
    readings = unusable = 0
    measured = None
    if monitor is not None:
        start = (monitor.start_position, monitor.start_yaw, monitor.start_pitch)
        readings, unusable = monitor.readings, monitor.unusable
        if monitor.broken_at is not None:
            measured = monitor.broken_at - monitor.started_at
    extra = {"expected_drop": block if drop else None,
             "drop": "expected" if drop else "none" if drop is False else "unknown", "duration": duration,
             "measured_seconds": measured, "timing_source": timing_source, "readings": readings,
             "unusable": unusable, "server": server}

    def result(status, reason):
        return BreakResult(status, reason, released, target, block, **extra)

    if final is None or final.position is None or final.yaw is None or final.pitch is None:
        return result("uncertain", "unreadable")
    if final.screen != GAME_VIEW:
        return result("uncertain", "view_lost")
    if start is not None:
        position, yaw, pitch = start
        if (math.dist(final.position, position) > limits.position_tolerance
                or angle_gap(final.yaw, yaw) > limits.aim_tolerance
                or abs(final.pitch - pitch) > limits.aim_tolerance):
            return result("uncertain", "moved")
    if not final.target_known:
        return result("uncertain", "unreadable")
    still_there = _block(final.target_block) == target and (final.target_id is None or final.target_id == block)
    if _block(final.target_block) == target and final.target_id is None:
        return result("uncertain", "unreadable")  # coordonnées lues sans identifiant : le même bloc n'est pas prouvé
    if still_there:
        if seen_broken and refill and not reverted:
            return result("broken", "refilled")  # solo : le bloc du dessus est tombé dans la case cassée
        return result("uncertain", "reverted") if seen_broken or reverted else result("not_broken", "still_there")
    if reverted:
        return result("uncertain", "reverted")
    return result("broken", "target_changed")
