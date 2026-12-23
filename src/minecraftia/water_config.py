"""Clé facultative ``water`` de la configuration (BUT-06, docs/eau-et-bateaux.md). Pur : aucune lecture de fichier,
aucune entrée. ``state.Config.load`` la valide, ``state.load_water`` la lit à part : rien n'entre dans ``Config``."""

from dataclasses import dataclass

from .state import Uncertain

WATER_KEYS = ("max_dive_seconds",)
MIN_DIVE_SECONDS, MAX_DIVE_SECONDS = 1, 10
DEFAULT_DIVE_SECONDS = 8


@dataclass(frozen=True)
class WaterSettings:
    """``max_dive_seconds`` : durée maximale d'une plongée, aller et remontée compris (EAU-05), en secondes."""

    max_dive_seconds: float = DEFAULT_DIVE_SECONDS

    def __post_init__(self):
        value = self.max_dive_seconds
        # ``type`` et non ``isinstance`` : un booléen est refusé ; NaN et l'infini échouent à la comparaison.
        if type(value) not in (int, float) or not MIN_DIVE_SECONDS <= value <= MAX_DIVE_SECONDS:
            raise Uncertain(f"water.max_dive_seconds doit être un nombre de secondes de {MIN_DIVE_SECONDS} à "
                            f"{MAX_DIVE_SECONDS}.")


DEFAULT_WATER = WaterSettings()


def parse_water(data):
    """``WaterSettings`` de la clé facultative ``water`` d'une configuration JSON ; clé absente : ``DEFAULT_WATER``.
    ``Uncertain`` (message lisible) si elle n'est pas un objet, porte une clé inconnue ou une valeur invalide."""
    if "water" not in data:
        return DEFAULT_WATER
    value = data["water"]
    if not isinstance(value, dict):
        raise Uncertain("water doit être un objet JSON.")
    unknown = sorted(set(value) - set(WATER_KEYS))
    if unknown:
        raise Uncertain(f"water : clé inconnue {unknown[0]!r} (admises : {', '.join(WATER_KEYS)}).")
    return WaterSettings(**value)


__all__ = ["DEFAULT_DIVE_SECONDS", "DEFAULT_WATER", "MAX_DIVE_SECONDS", "MIN_DIVE_SECONDS", "WATER_KEYS",
           "WaterSettings", "parse_water"]
