"""Revérification d'une case (``inspect_block``, docs/monde-construire.md, B7) : une rotation du regard vers le centre
de la case, puis une lecture réduite de F3 distincte. Aucune entrée autre que le regard, aucune modification du monde.

Logique d'exécution testable : ``look_to(lacet, tangage)`` (``ScreenControl.look_by(to=...)``, gardé : focus, F8,
fichier d'arrêt, relâchement) et ``track()`` (lecture réduite neuve) sont injectés. Une rotation non prouvée, non
alignée, ou une lecture inutilisable est un **refus** (``InspectRefused``) : rien n'a changé dans le monde, rien
n'est en attente.
Une lecture réduite ne distingue pas « rien visé » d'une ligne illisible : un bloc visé absent est un refus
(``target_unreadable``), jamais un vide. Une entrée interrompue (F8, focus) remonte telle quelle.
"""

import math

from minecraftia.engine import INSPECT_RANGE, inspect_outcome
from minecraftia.navigation import POSITION_ERROR, angle_difference
from minecraftia.screen_input import InputRefused
from minecraftia.screen_target import PITCH_LIMIT, reachable_angles
from minecraftia.state import Uncertain

AIM_TOLERANCE = 0.5  # degrés par axe : regard « sur le centre » ; à qualifier avec la précision des angles de F3


class InspectRefused(InputRefused):
    """Revérification refusée : la vue a pu tourner, rien d'autre n'a été émis. ``code`` : ``reduced_debug_info``,
    ``pitch_limit``, ``look_<motif>``, ``look_unverified``, ``look_unaligned``, ``unreadable``, ``target_unreadable``,
    ``moved``, ``out_of_range``, ``inconclusive``."""


def check_inspect(before, *, reduced_debug=False):
    """Refus avant toute entrée : lecture de départ sans position ni angles, ``reducedDebugInfo`` (F3 ne rend alors
    aucune preuve de bloc)."""
    reading = before.reading
    if reduced_debug:
        raise InspectRefused("reduced_debug_info", "reducedDebugInfo : F3 ne rend pas le bloc visé, aucune preuve.")
    if reading.position is None or reading.yaw is None or reading.pitch is None:
        raise InspectRefused("unreadable", "Position ou angles illisibles : aucune revérification.")


def inspect_block(target, before, *, look_to, track, journal=None, tolerance=AIM_TOLERANCE):
    """Rotation vers le centre de ``target`` puis lecture réduite ; rend le champ ``inspect`` (``inspect_outcome``).
    ``before`` : ``Observation`` de départ (position et angles lus)."""
    target = tuple(target)
    reading = before.reading
    start = tuple(reading.position)
    yaw, pitch = reachable_angles(start, target, reading.yaw)
    if abs(pitch) > PITCH_LIMIT:
        raise InspectRefused("pitch_limit", f"La case est trop près de la verticale du regard ({pitch:.1f} degrés).")
    result = look_to(yaw, pitch)
    if journal is not None:
        journal("look", f"revérification : lacet {yaw:.2f}, tangage {pitch:.2f} -> {result.status} ({result.reason})")
    if result.status == "unverified":
        raise InspectRefused("look_unverified", f"Rotation non prouvée ({result.reason}) : rien n'est modifié.")
    if result.status == "refused":
        raise InspectRefused(f"look_{result.reason}", f"Regard refusé ({result.reason}) : aucune lecture.")
    if result.status != "aligned":
        raise InspectRefused("look_unaligned", f"Regard non aligné sur la case ({result.status}).")
    try:
        read = track()
    except InputRefused:
        raise
    except Uncertain as error:
        raise InspectRefused("unreadable", f"Lecture réduite impossible : {error}") from error
    if not (read.position.ok and read.yaw.ok and read.pitch.ok):
        raise InspectRefused("unreadable", "Lecture réduite : position ou orientation illisible.")
    position, read_yaw, read_pitch = tuple(read.position.value), float(read.yaw.value), float(read.pitch.value)
    if math.dist(position, start) > POSITION_ERROR:
        raise InspectRefused("moved", "La position a changé pendant la revérification.")
    if abs(angle_difference(yaw, read_yaw)) > tolerance or abs(pitch - read_pitch) > tolerance:
        raise InspectRefused("look_unaligned", "Le regard lu n'est pas sur le centre de la case.")
    if not read.target_block.ok or read.target_block.value is None:
        raise InspectRefused("target_unreadable", "Bloc visé illisible (ou aucun bloc visé) : rien n'est prouvé.")
    block_id = read.target_id.value if read.target_id.ok else None
    try:
        found = inspect_outcome(target, position, read_yaw, read_pitch, tuple(read.target_block.value), block_id)
    except Uncertain as error:
        raise InspectRefused("inconclusive", str(error)) from error
    if journal is not None:
        journal("verification", f"revérification : {found['status']}")
    return found


__all__ = ["AIM_TOLERANCE", "INSPECT_RANGE", "InspectRefused", "check_inspect", "inspect_block"]
