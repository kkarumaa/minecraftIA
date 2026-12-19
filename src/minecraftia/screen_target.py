"""Visée d'un bloc déclaré par le regard (E8.5 lot 3, simulation seulement).

Logique pure, sans Windows ni entrée réelle. Pour un bloc déclaré (coffre, établi, four, lit) à portée, ``aim_angles``
calcule le lacet et le tangage qui mènent le regard de l'œil du joueur au centre du bloc ; ``aim_at_block`` tourne la
vue par le mouvement de regard déjà qualifié (``look_by`` : un mouvement continu borné, prouvé par F3,
relâchement après échec) puis relit l'observation : le bloc visé par F3 doit être le bloc demandé (coordonnées **et**
type). L'effet n'est jamais supposé : la preuve finale est l'observation distincte du moteur (``verify_observed``).

Aucun déplacement : la position lue par F3 doit rester la même (``POSITION_ERROR``). Une vue tournée n'a aucun effet sur
le monde ; une visée qui n'aboutit pas est donc un **refus** (``TargetRefused``, aucun clic ensuite), sauf une
impulsion non prouvée (``Uncertain`` : effet possible, relire).

Le module n'importe jamais ``runtime/``.
"""

import math
from dataclasses import dataclass

from .navigation import POSITION_ERROR, angle_difference
from .screen_input import InputRefused
from .state import Uncertain

EYE_HEIGHT = 1.62  # m : hauteur des yeux d'un joueur debout au-dessus de la position F3 (pieds) ; à mesurer en jeu
TARGET_ADJUSTMENTS = 2  # ajustements au plus, après la première visée
STEEP_LIMIT = 88.0  # degrés : visée d'un bloc cassable de sa propre colonne
PITCH_LIMIT = 89.0  # degrés : butée verticale du regard (``AimLimits.pitch_limit``)


class TargetRefused(InputRefused):
    """Visée refusée : la vue a pu tourner (rotation prouvée par F3), rien d'autre n'a été émis. ``code`` :
    ``pitch_limit``, ``target_obstructed`` (un autre bloc est visé alors que le regard est sur le centre du bloc
    demandé),
    ``target_type_mismatch``, ``target_not_reached``, ``moved``, ``not_in_world`` ou ``look_<motif>``."""


@dataclass(frozen=True)
class Aimed:
    """Visée aboutie : ``adjustments`` corrections après la première, ``impulses`` émises, ``angles`` visés."""

    adjustments: int
    impulses: int
    angles: tuple


def eye_position(position):
    x, y, z = position
    return x, y + EYE_HEIGHT, z


def aim_angles(position, block, yaw=None):
    """``(lacet, tangage)`` en degrés de l'œil du joueur (``position`` F3 + hauteur des yeux) au centre de ``block``.
    Convention du jeu : lacet 0 vers +Z, 90 vers -X, de -180 à 180 ; tangage positif vers le bas. Le lacet est
    indéterminé à la verticale du centre (distance horizontale quasi nulle) : ``yaw`` (le lacet actuel) est alors
    conservé."""
    ex, ey, ez = eye_position(position)
    dx, dy, dz = block[0] + 0.5 - ex, block[1] + 0.5 - ey, block[2] + 0.5 - ez
    horizontal = math.hypot(dx, dz)
    aimed = yaw if horizontal < 1e-3 and yaw is not None else math.degrees(math.atan2(-dx, dz))
    aimed = (aimed + 180.0) % 360.0 - 180.0
    return aimed, -math.degrees(math.atan2(dy, horizontal))


def reachable_angles(position, block, yaw=None):
    """``aim_angles`` ramené à ``STEEP_LIMIT`` pour un bloc de la colonne même du joueur (au-dessus de la tête ou
    sous les pieds) : à cet écart de la verticale, le regard reste dans la case. Les autres blocs
    gardent leurs angles."""
    aimed, pitch = aim_angles(position, block, yaw)
    if (math.floor(position[0]), math.floor(position[2])) == (block[0], block[2]) and abs(pitch) > STEEP_LIMIT:
        pitch = math.copysign(STEEP_LIMIT, pitch)
        if yaw is not None:
            aimed = yaw
    return aimed, pitch


def _refuse(code, detail, journal):
    if journal is not None:
        journal(code, detail)
    return TargetRefused(code, detail)


def aim_at_block(block, kind, before, *, observe, look_to, tolerance, adjustments=TARGET_ADJUSTMENTS, journal=None):
    """Vise ``block`` (de type ``kind`` : ``chest``, ``crafting_table``, ``furnace`` ou ``bed``) depuis l'observation
    ``before`` ; rend ``Aimed`` quand l'observation qui suit la rotation donne le bloc et le type demandés.

    ``observe()`` rend une ``Observation`` neuve du moteur ; ``look_to(lacet, tangage)`` tourne la vue vers cette
    orientation absolue et rend un résultat à ``status`` (``aligned``, ``unaligned``, ``refused``, ``unverified``),
    ``reason`` et ``impulses`` (``ScreenControl.look_by``) ; une entrée interrompue (F8, focus) lève ``InputAborted``
    après relâchement et remonte telle quelle. ``tolerance`` : degrés admis par axe.

    - rotation qui ne place pas le regard dans la tolérance du centre (position légèrement changée, borne
      d'impulsions) : jusqu'à ``adjustments`` corrections depuis l'observation neuve, puis ``target_not_reached`` ;
    - regard dans la tolérance du centre mais autre bloc visé : ``target_obstructed``, aucune correction (un obstacle
      se trouve entre l'œil et la cible) ;
    - bloc visé conforme mais type différent : ``target_type_mismatch`` ;
    - position changée de plus de ``POSITION_ERROR`` ou vue de jeu quittée : ``moved`` / ``not_in_world``."""
    block, start = tuple(block), tuple(before.reading.position)
    angles = reachable_angles if kind == "breakable" else aim_angles
    impulses, observation = 0, before
    for attempt in range(adjustments + 1):
        reading = observation.reading
        yaw, pitch = angles(reading.position, block, reading.yaw)
        if abs(pitch) > PITCH_LIMIT:
            raise _refuse("pitch_limit", f"Le bloc est trop près de la verticale du regard ({pitch:.1f} degrés).",
                          journal)
        result = look_to(yaw, pitch)
        impulses += result.impulses
        if journal is not None:
            journal("look", f"visée {attempt} : lacet {yaw:.2f}, tangage {pitch:.2f} -> {result.status} "
                            f"({result.reason}, {result.impulses} impulsions)")
        if result.status == "unverified":
            raise Uncertain(f"Rotation non prouvée ({result.reason}) : relire sans renvoyer.")
        if result.status == "refused":
            raise _refuse(f"look_{result.reason}", f"Regard refusé ({result.reason}) : aucune visée possible.", journal)
        observation = observe()
        reading = observation.reading
        if reading.screen != "jeu":
            raise _refuse("not_in_world", "La vue de jeu n'est plus lue après la rotation.", journal)
        if math.dist(reading.position, start) > POSITION_ERROR:
            raise _refuse("moved", "La position a changé pendant la visée.", journal)
        if reading.target == block:
            if observation.target_type != kind:
                raise _refuse("target_type_mismatch",
                              f"Le bloc visé est de type {observation.target_type}, pas {kind}.", journal)
            return Aimed(attempt, impulses, (yaw, pitch))
        yaw, pitch = angles(reading.position, block, reading.yaw)
        if (abs(angle_difference(yaw, reading.yaw)) <= tolerance and abs(pitch - reading.pitch) <= tolerance):
            raise _refuse("target_obstructed",
                          "Un autre bloc est visé alors que le regard est sur le centre du bloc demandé : "
                          "aucune ouverture sans bloc vérifié.", journal)
    raise _refuse("target_not_reached", f"Visée non aboutie après {adjustments} ajustements.", journal)


__all__ = ["EYE_HEIGHT", "PITCH_LIMIT", "TARGET_ADJUSTMENTS", "Aimed", "TargetRefused", "aim_angles", "aim_at_block",
           "eye_position", "reachable_angles"]
