"""Cassage ralenti par la fatigue de minage ou par l'eau (SUB-06, docs/eau-et-bateaux.md, tâche D8). Module pur.

La durée prévue d'un cassage est recalculée d'après ce qui est appris (``break_timing``) ; la **borne** de l'appui ne
l'est jamais. Durée prévue au-delà de la borne : refus avant l'appui, ou arrêt si le ralentissement apparaît pendant.

- **Fatigue** : l'icône ne donne pas le niveau. Le pire connu est supposé, celui d'un grand gardien.
- **Immersion** (yeux dans une eau vue) : cinq fois plus lent, vingt-cinq fois sans appui au sol, sauf durée déjà
  mesurée sous l'eau dans cette session, qui la contient.
- **Fatigue inconnue** : sous l'eau, refus ou arrêt, car l'air y est compté et les grands gardiens y vivent. Hors de
  l'eau, l'appui garde sa borne ordinaire : refuser retirerait tout cassage aux clients dont les icônes ne se lisent
  pas, pour n'éviter qu'un appui déjà borné.

Les deux facteurs sont écrits **de mémoire** : à qualifier.
"""

from dataclasses import dataclass

from .ice import underwater_break_time

FATIGUE_SLOWDOWN = 1 / 0.0027  # fatigue de minage III et plus : vitesse multipliée par 0,0027 au mieux
OFF_GROUND = 5.0  # part de ``ice.UNDERWATER_SLOWDOWN`` due à l'absence d'appui au sol
TIRED, TOO_LONG, UNKNOWN = "mining_fatigue", "break_too_long", "fatigue_unknown"
MESSAGES = {
    TIRED: "fatigue de minage : le cassage dépasserait la durée admise de l'appui.",
    TOO_LONG: "sous l'eau, le cassage dépasserait la durée admise de l'appui.",
    UNKNOWN: "sous l'eau, fatigue de minage non lisible : la durée du cassage est inconnue.",
}


@dataclass(frozen=True)
class Slowness:
    """``fatigue`` : ``True`` (icône vue), ``False`` (absence lue) ou ``None`` (inconnue) ; ``grounded`` : posé."""

    fatigue: bool | None = None
    immersed: bool = False
    grounded: bool = True


def expected_seconds(dry, wet, default, slow):
    """Durée prévue du cassage. ``dry`` et ``wet`` : durées apprises hors de l'eau et sous l'eau, ou ``None`` ;
    ``default`` : délai prudent quand rien n'est appris."""
    if slow.immersed and wet is None and dry is not None:
        seconds = (underwater_break_time(dry) or 0.0) / (OFF_GROUND if slow.grounded else 1.0)
    else:
        learned = wet if slow.immersed else dry
        seconds = default if learned is None else learned
    return seconds * FATIGUE_SLOWDOWN if slow.fatigue is True else seconds


def slow_refusal(slow, expected, bound):
    """Motif qui interdit de commencer ou de continuer l'appui, ou ``None``. ``bound`` : sa borne, jamais changée."""
    if slow.immersed and slow.fatigue is None:
        return UNKNOWN
    if (slow.immersed or slow.fatigue is True) and expected > bound:
        return TIRED if slow.fatigue is True else TOO_LONG
    return None


__all__ = ["FATIGUE_SLOWDOWN", "MESSAGES", "TIRED", "TOO_LONG", "UNKNOWN", "Slowness", "expected_seconds",
           "slow_refusal"]
