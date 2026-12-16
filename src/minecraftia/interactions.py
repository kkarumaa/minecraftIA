"""Allow-listed chest and bed operations with explicit screen transitions."""

import math

from .navigation import Action, check_state, plan_move, verify_motion
from .state import Uncertain


def near(reading, block):
    return math.dist(reading.position, tuple(value + 0.5 for value in block)) < 4.5


def sleep_blocker(config, state, *, check_phase=True):
    """``(code, motif lisible)`` du premier obstacle au sommeil observé dans ``state`` (``Observation``), ou ``None`` si
    rien ne s'y oppose. Lecture seule : sert à expliquer un refus avant toute entrée, sans remplacer ``plan``. Ce que
    l'écran ne montre pas (monstres proches, lit occupé) n'y figure pas : ce serait deviner. ``check_phase=False`` :
    ignore la seule phase (``phase_unknown``), pour les autres préconditions avant de lever le regard lire le ciel
    (E8.4) ; une phase « jour » lue reste refusée ``not_night``."""
    reading = state.reading
    if config.bed is None:
        return "no_bed", "Aucun lit autorisé dans la configuration de la session."
    if reading.screen != "jeu":
        return "wrong_screen", f"La vue de jeu est exigée pour dormir (vue lue : {reading.screen})."
    if reading.phase is None and check_phase:
        return "phase_unknown", "Phase du jour illisible ou non recoupée : la nuit n'est pas établie."
    if reading.phase is not None and reading.phase != "nuit":
        return "not_night", ("Il ne fait pas nuit selon l'observation : le jeu refuserait (« You can only sleep at "
                             "night »).")
    if reading.empty_hands is not True:
        return "hands_not_empty", "Les mains vides ne sont pas prouvées."
    if state.target_type != "bed" or reading.target is None:
        return "bed_not_targeted", "Aucun lit n'est visé (type du bloc visé non confirmé)."
    if reading.target != config.bed:
        return "bed_not_authorized", "Le lit visé n'est pas le lit autorisé de la session."
    if not near(reading, reading.target):
        return "bed_too_far", "Le lit est hors de portée."
    if not config.zone.contains(tuple(v + 0.5 for v in config.bed), 2.5):
        return "bed_margin", "Marge insuffisante autour du lit pour le coucher et le réveil."
    return None


def plan(config, reading, line, size):
    check_state(config, reading)
    command, *args = line.split() or [""]
    if command in {"walk", "look"}:
        return plan_move(config, reading, command, args)
    if command == "close" and not args and reading.screen == "coffre":
        return Action(command, keys=("esc",))
    if command in {"open", "sleep"} and not args and reading.screen == "jeu" and reading.empty_hands is True:
        targets = ((*config.chests, *config.crafting_tables, *config.furnaces) if command == "open"
                   else ((config.bed,) if config.bed is not None else ()))
        phase = "jour" if command == "open" else "nuit"
        # Seul un coffre exige le jour (``require_day``) : l'établi et le four déclarés s'ouvrent à toute heure.
        phase_ok = reading.phase == phase or command == "open" and (
            not config.require_day or reading.target not in config.chests)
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


def verify(config, before, after, action, result="", screen=None):
    """``screen`` : écran attendu après l'action quand il diffère du tableau par défaut (``open`` d'un établi ou d'un
    four : « autre », le type du menu étant prouvé par l'appelant)."""
    check_state(config, after)
    if action.label == "sleep":
        # Écran du lit sans position lue (F3 recouvert par le chat) : l'écran du lit est la preuve, la position d'avant
        # le clic (lit visé à portée) et celle du réveil bornent le reste.
        unread = after.screen == "lit" and after.position is None
        if config.bed is None or (not unread and math.dist(after.position, tuple(v + 0.5 for v in config.bed)) > 2.5):
            raise Uncertain("Le coucher ou le réveil a produit une position inattendue.")
    else:
        verify_motion(config, before, after, action)
    expected = {"open": "coffre", "close": "jeu", "sleep": "lit",
                "take": "coffre", "deposit": "coffre"}
    if action.label == "sleep" and after.screen == "jeu" and after.phase == "jour" and result == "reveil":
        return
    if after.screen != (screen or expected.get(action.label, "jeu")):
        raise Uncertain("L’écran attendu n’a pas été confirmé.")
    if action.point is not None and not result.strip():
        raise Uncertain("Le transfert doit être confirmé dans les deux inventaires.")
