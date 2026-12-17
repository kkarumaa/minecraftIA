"""Mise en pause pour lire l'heure exacte du jeu (lot E8.4, logique pure, simulation seulement).

Décision et plan d'entrées de l'Échap qui ouvre le menu de pause avant la lecture de ``level.dat``
(``level_time``) : Échap seulement depuis la vue de jeu lue avec certitude, mêmes gardes que les autres actions
d'entretien (``screen_actions``). L'exécution, l'attente du fichier et la sortie de pause sont dans
``runtime.screen_control.ScreenControl.sync_day_from_save``.
"""

from dataclasses import replace

from .engine import MAX_AGE
from .screen_actions import (
    Decision,
    Expectation,
    MaintenanceState,
    _gate,
    _interface,
    _refuse,
    plan_pause_exit,
)
from .screen_input import DEFAULT_FIXED_KEYS, DEFAULT_LIMITS, InputRefused
from .screen_observation import Interface


def plan_pause_enter(fixed=DEFAULT_FIXED_KEYS, *, limits=DEFAULT_LIMITS):
    """Échap, une seule impulsion (touche fixe), étiquetée ``pause_enter`` : même plan que la sortie de pause."""
    return replace(plan_pause_exit(fixed, limits=limits), label="pause_enter")


def decide_pause_enter(report, profile, state=None, *, now, fixed=DEFAULT_FIXED_KEYS,
                       limits=DEFAULT_LIMITS, max_age=MAX_AGE):
    """Échap seulement si la vue de jeu est lue avec certitude (curseur capturé), profil non bloquant, fenêtre non
    réduite et lecture récente. Une fenêtre qui n'est pas au premier plan demande ``focus_first`` (N10)."""
    state, refusal = _gate(report, profile, now, max_age, MaintenanceState() if state is None else state)
    if refusal is not None:
        return refusal
    observation = report.observation
    if _interface(observation) is not Interface.WORLD or report.cursor.showing:
        return _refuse("interface_not_world", "La vue de jeu n'est pas lue avec certitude : Échap ne serait pas une "
                                              "mise en pause.", state)
    try:
        plan = plan_pause_enter(fixed, limits=limits)
    except InputRefused as error:
        return _refuse(error.code, str(error), state)
    return Decision(True, "world_view", "Vue de jeu lue : une impulsion d'Échap pour mettre en pause.", plan,
                    Expectation("pause_enter", observation.seq, now), focus_first=not observation.window.foreground,
                    state=state)


__all__ = ["decide_pause_enter", "plan_pause_enter"]
