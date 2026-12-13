"""Allow-listed chest and bed operations with explicit screen transitions."""

import math

from .navigation import Action, check_state, plan_move, verify_motion
from .state import Uncertain


def near(reading, block):
    return math.dist(reading.position, tuple(value + 0.5 for value in block)) < 4.5


def plan(config, reading, line, size):
    check_state(config, reading)
    command, *args = line.split() or [""]
    if command in {"walk", "look"}:
        return plan_move(config, reading, command, args)
    if command == "close" and not args and reading.screen == "coffre":
        return Action(command, keys=("esc",))
    if command in {"open", "sleep"} and not args and reading.screen == "jeu" and reading.empty_hands is True:
        targets = config.chests if command == "open" else ((config.bed,) if config.bed is not None else ())
        phase = "jour" if command == "open" else "nuit"
        phase_ok = reading.phase == phase or command == "open" and not config.require_day
        if phase_ok and reading.target in targets and near(reading, reading.target):
            if command == "sleep" and not config.zone.contains(tuple(v + 0.5 for v in config.bed), 2.5):
                raise Uncertain("Marge insuffisante autour du lit pour le coucher et le réveil.")
            return Action(command, buttons=("right",))
    if (command in {"take", "deposit"} and len(args) == 2 and reading.screen == "coffre"
            and (reading.phase == "jour" or not config.require_day)):
        x, y = map(int, args)
        if 3 <= x < size[0] - 3 and 3 <= y < size[1] - 3:
            return Action(command, keys=("shift",), buttons=("left",), point=(x, y))
    raise Uncertain("Action incompatible avec la vue, la phase, les mains ou la cible observées.")


def verify(config, before, after, action, result=""):
    check_state(config, after)
    if action.label == "sleep":
        if config.bed is None or math.dist(after.position, tuple(v + 0.5 for v in config.bed)) > 2.5:
            raise Uncertain("Le coucher ou le réveil a produit une position inattendue.")
    else:
        verify_motion(config, before, after, action)
    expected = {"open": "coffre", "close": "jeu", "sleep": "lit",
                "take": "coffre", "deposit": "coffre"}
    if action.label == "sleep" and after.screen == "jeu" and after.phase == "jour" and result == "reveil":
        return
    if after.screen != expected.get(action.label, "jeu"):
        raise Uncertain("L’écran attendu n’a pas été confirmé.")
    if action.point is not None and not result.strip():
        raise Uncertain("Le transfert doit être confirmé dans les deux inventaires.")
