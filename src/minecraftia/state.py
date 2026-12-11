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


@dataclass(frozen=True)
class Config:
    zone: Zone
    dimension: str
    bed: tuple | None
    chests: tuple
    window: WindowCriteria = WindowCriteria()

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
        return cls(zone, dimension, bed, chests, window)


@dataclass(frozen=True)
class Reading:
    position: tuple
    yaw: float
    pitch: float
    dimension: str
    phase: str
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
