"""Approche d'une station hors de portée (lot N3 du déplacement, docs/deplacement.md) : choix de la colonne d'arrivée
du prochain tronçon ``walk_segment``. Pur : aucune lecture, aucune entrée.

Le joueur va en ligne droite vers la station et s'arrête à ``reach`` blocs (horizontaux) de son centre, en tronçons
d'au plus ``max_length`` blocs. Un obstacle sur la ligne arrête le tronçon (``path_blocked``) : aucun contournement
n'est tenté ici, sans carte du terrain ; avec la carte, l'itinéraire de ``route.next_move`` (DP2) contourne les
obstacles et enchaîne marches et chutes bornées.
"""

import math

from .engine import WALK_SEGMENT_MAX, WALK_SEGMENT_MIN
from .interactions import near
from .state import Uncertain

APPROACH_REACH = 3.0  # blocs horizontaux entre l'arrivée et le centre de la station (portée de visée : 4,5 en 3D)
SEGMENT_MAX, SEGMENT_MIN = WALK_SEGMENT_MAX, WALK_SEGMENT_MIN


def approach_column(position, block, *, reach=APPROACH_REACH, max_length=SEGMENT_MAX):
    """Colonne ``(x, z)`` d'arrivée du prochain tronçon vers ``block`` depuis ``position`` (pieds, ``(x, y, z)``).

    Le centre de la colonne est à portée de la station (``near``, à la hauteur des pieds) quand la station est à moins
    de ``max_length + reach`` blocs ; sinon c'est une étape sur la ligne. ``Uncertain`` si aucun tronçon utile n'existe
    (station déjà à portée, colonne d'arrivée confondue avec la station)."""
    px, y, pz = position
    bx, bz = block[0] + 0.5, block[2] + 0.5
    distance = math.hypot(bx - px, bz - pz)
    if distance <= reach:
        raise Uncertain("La station est déjà à portée horizontale : aucun tronçon.")
    ux, uz = (bx - px) / distance, (bz - pz) / distance
    walk = min(distance - reach, max_length - 1.0)  # marge d'arrondi à la colonne
    candidates = []
    for back in (0.0, 0.5, 1.0, 1.5):  # en reculant sur la ligne si la colonne visée ne convient pas
        t = max(0.0, walk - back)
        column = (math.floor(px + ux * t), math.floor(pz + uz * t))
        centre = (column[0] + 0.5, y, column[1] + 0.5)
        length = math.hypot(centre[0] - px, centre[2] - pz)
        if column == (block[0], block[2]) or not SEGMENT_MIN <= length <= max_length:
            continue
        final = walk == distance - reach
        if final and not near(_Reading(centre), block):
            continue
        candidates.append(column)
        break
    if not candidates:
        raise Uncertain("Aucune colonne d'approche utile sur la ligne vers la station.")
    return candidates[0]


class _Reading:
    def __init__(self, position):
        self.position = position
