"""Short constrained moves and checks against the observed postcondition."""

import math
from dataclasses import dataclass

from .state import Uncertain, vector

POSITION_ERROR = 0.04
ANGLE_ERROR = 0.2
ORIGIN_ERROR = 0.02


@dataclass(frozen=True)
class Action:
    label: str
    seconds: float = 0.06
    keys: tuple = ()
    buttons: tuple = ()
    delta: tuple = (0, 0)
    point: tuple | None = None
    target: tuple | None = None
    item: str | None = None
    quantity: int | None = None
    direction: str | None = None
    # Capacités internes de sous-mission (E8.5 lot 1) : combustible imposé, recette retenue, variantes préférées.
    fuel: str | None = None
    recipe: str | None = None
    prefer: tuple = ()
    # Type du bloc déclaré visé par ``target`` (``chest``, ``crafting_table``, ``furnace``, ``bed``), E8.5 lot 3.
    kind: str | None = None
    # ``break_block`` avec ``collect`` : le cassage doit disposer d'une référence d'inventaire antérieure à l'appui
    # (essai 10.96) ; le ramassage lui-même est une étape distincte (``ManagedSession.chain_collect``).
    collect: bool = False


def check_state(config, reading):
    """Position, angles, dimension, phase et immobilité dans les limites. À l'écran du lit seulement, un champ inconnu
    (``None``, F3 recouvert par le chat ou sans ligne de visée) est ignoré ; un champ lu reste validé, **sauf**
    l'immobilité : à l'entrée au lit le jeu déplace le joueur et fait pivoter sa vue (F3 passe à l'angle imposé, ici
    lacet et tangage 0), si bien que deux trames d'une même rafale peuvent différer ; l'écran du lit (le joueur ne peut
    plus bouger) est lui-même la preuve. Le message nomme les contrôles en échec."""
    lit = reading.screen == "lit"
    # Sous un menu (``screen`` autre que la vue de jeu et le coffre), ``ScreenObservation.to_engine`` transmet inconnu
    # (``None``) seulement les champs de F3 recouverts par le panneau de l'établi ou du four, jamais devinés. En
    # vue de jeu et au coffre, ils sont toujours exigés.
    menu = reading.screen == "autre"
    unknown_ok = lit or menu
    position = None if unknown_ok and reading.position is None else vector(reading.position, 3)
    yaw = None if unknown_ok and reading.yaw is None else vector((reading.yaw,), 1)[0]
    pitch = None if unknown_ok and reading.pitch is None else vector((reading.pitch,), 1)[0]
    failed = []
    if reading.dimension != config.dimension and not (unknown_ok and reading.dimension is None):
        failed.append("dimension")
    if reading.phase not in (None, "jour", "nuit"):
        failed.append("phase")
    if reading.stationary is not True and not lit and not (menu and reading.stationary is None):
        failed.append("immobilité")
    if not (yaw is None or -180 <= yaw <= 180) or not (pitch is None or -90 <= pitch <= 90):
        failed.append("angles")
    if position is not None and not config.zone.contains(position, ORIGIN_ERROR + POSITION_ERROR):
        failed.append("position")
    if failed:
        raise Uncertain("Position, angles, dimension, phase ou immobilité hors des limites configurées "
                        f"({', '.join(failed)}).")


def toward(yaw):
    angle = math.radians(yaw)
    return -math.sin(angle), math.cos(angle)


def bed_distance(config, position):
    if config.bed is None:
        raise Uncertain("Aucun lit autorisé pour le trajet de nuit.")
    return math.hypot(config.bed[0] + 0.5 - position[0], config.bed[2] + 0.5 - position[2])


def plan_move(config, reading, command, args):
    if reading.screen != "jeu":
        raise Uncertain("La navigation exige la vue de jeu.")
    if command == "look" and len(args) == 2:
        dx, dy = map(int, args)
        if not (0 < max(abs(dx), abs(dy)) <= 12):
            raise Uncertain("Deltas entiers entre -12 et 12, avec au moins un delta non nul.")
        if (dy > 0 and reading.pitch >= 89) or (dy < 0 and reading.pitch <= -89):
            raise Uncertain("Caméra déjà proche de sa butée verticale.")
        return Action(command, delta=(dx, dy))
    if command != "walk" or len(args) != 1:
        raise Uncertain("Utiliser walk MILLISECONDES ou look DX DY.")
    if reading.phase is None and config.require_day:
        raise Uncertain("La marche exige de connaître la phase pour vérifier la priorité du lit.")
    duration = int(args[0])
    if not 50 <= duration <= 120:
        raise Uncertain("La marche dure entre 50 et 120 ms.")
    zone = config.zone
    if not zone.contains(reading.position, zone.travel + ORIGIN_ERROR + POSITION_ERROR):
        raise Uncertain("Marge de sécurité insuffisante pour un pas.")
    if reading.phase == "nuit":
        if config.bed is None:
            raise Uncertain("Le déplacement de nuit exige un lit autorisé.")
        vx, vz = toward(reading.yaw)
        x, _, z = reading.position
        distance = bed_distance(config, reading.position)
        projection = vx * (config.bed[0] + 0.5 - x) + vz * (config.bed[2] + 0.5 - z)
        if distance <= 2 or projection < 0.95 * distance:
            raise Uncertain("La nuit, orienter la marche vers le lit, puis viser le lit à portée.")
    return Action(command, seconds=duration / 1000, keys=("w",))


def angle_difference(end, start):
    return (end - start + 180) % 360 - 180


def verify_motion(config, before, after, action):
    if any(value is None for reading in (before, after) for value in (reading.position, reading.yaw, reading.pitch)):
        # Un menu d'établi ou de four (ou l'écran du lit) recouvre F3 : position et angles inconnus d'un côté. Aucune
        # comparaison n'est possible ni devinée ; l'écran attendu et le type de menu prouvent l'action (``verify``).
        if action.label in ("walk", "look"):
            raise Uncertain("Le mouvement exige la position et les angles lus avant et après.")
        return
    travel = math.dist(before.position, after.position)
    yaw = angle_difference(after.yaw, before.yaw)
    pitch = after.pitch - before.pitch
    if action.label == "walk":
        vx, vz = toward(before.yaw)
        dx, dy, dz = (end - start for start, end in zip(before.position, after.position, strict=True))
        forward, sideways = dx * vx + dz * vz, dx * vz - dz * vx
        if (travel > config.zone.travel or forward <= POSITION_ERROR
                or abs(dy) > POSITION_ERROR or abs(sideways) > max(POSITION_ERROR, forward * 0.2)
                or max(abs(yaw), abs(pitch)) > ANGLE_ERROR):
            raise Uncertain("Le pas observé ne correspond pas au mouvement prévu.")
        if before.phase == "nuit" and bed_distance(config, after.position) >= bed_distance(config, before.position):
            raise Uncertain("Le pas n’a pas rapproché du lit.")
        return
    if travel > POSITION_ERROR:
        raise Uncertain("La position a changé pendant une action sur place.")
    if action.label == "look":
        for delta, actual in zip(action.delta, (yaw, pitch), strict=True):
            if (delta and (delta * actual <= 0 or abs(actual) <= ANGLE_ERROR or abs(actual) > 35)
                    or not delta and abs(actual) > ANGLE_ERROR):
                raise Uncertain("La rotation observée ne correspond pas au mouvement prévu.")
    elif max(abs(yaw), abs(pitch)) > ANGLE_ERROR:
        raise Uncertain("La caméra a changé pendant une action sur place.")
