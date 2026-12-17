"""Itinéraire vers une station sur la carte du terrain (DP2 du déplacement, docs/deplacement.md). Pur : aucune lecture,
aucune entrée.

A* sur les colonnes ``(x, z)`` à la hauteur des pieds : une colonne connue comme trou ou obstacle est évitée, une
colonne inconnue est permise (le tronçon y passera accroupi) mais coûte plus. Seul le **prochain tronçon** est rendu :
le but relit la position et la carte après chaque tronçon et replanifie. Pas de montée ni de descente (même hauteur).
"""

import heapq
import math

from .approach import APPROACH_REACH, SEGMENT_MAX, SEGMENT_MIN
from .interactions import near
from .screen_walk import swept_columns
from .state import Uncertain

UNKNOWN_COST = 1.5  # une colonne inconnue coûte plus qu'une colonne connue praticable (marche accroupie, découverte)
ROUTE_RADIUS = 32  # colonnes : rayon de recherche autour du départ
ROUTE_MAX_NODES = 6000
NEIGHBOURS = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))


class _At:
    def __init__(self, position):
        self.position = position


def _centre(column, y):
    return (column[0] + 0.5, y, column[1] + 0.5)


def next_column(terrain, position, block, *, contains=None, reach=APPROACH_REACH, max_length=SEGMENT_MAX,
                radius=ROUTE_RADIUS, max_nodes=ROUTE_MAX_NODES):
    """Colonne ``(x, z)`` d'arrivée du prochain tronçon en ligne droite vers une colonne d'où ``block`` est à portée.

    ``terrain`` : ``TerrainMap`` (ou objet offrant ``classify``) ; ``contains`` : ``(x, y, z) -> bool``, arrivées
    permises (zone de la session). ``Uncertain`` : départ hors d'une hauteur entière, aucun itinéraire sur la carte
    (``no_route``), ou aucun tronçon dégagé vers le premier point."""
    x, y, z = position
    feet = round(y)
    if abs(y - feet) > 1e-3:
        raise Uncertain("unknown_ground: départ hors d'une hauteur entière (dalle, saut).")
    station = (block[0], block[2])
    origin = (math.floor(x), math.floor(z))
    states = {}

    def state(column):
        if column not in states:
            states[column] = terrain.classify((column[0], feet, column[1]))
        return states[column]

    def passable(column):
        if column == origin:
            return True
        if column == station or state(column) in ("hole", "blocked"):
            return False
        if abs(column[0] - origin[0]) > radius or abs(column[1] - origin[1]) > radius:
            return False
        return contains is None or contains(_centre(column, feet))

    def goal(column):
        centre = _centre(column, feet)
        horizontal = math.dist((centre[0], centre[2]), (block[0] + 0.5, block[2] + 0.5))
        return column != station and horizontal <= reach and near(_At(centre), block)

    def cost(column):
        return UNKNOWN_COST if state(column) == "unknown" else 1.0

    def estimate(column):
        return max(0.0, math.hypot(column[0] - station[0], column[1] - station[1]) - reach)

    path = _astar(origin, passable, goal, cost, estimate, max_nodes)
    if path is None:
        raise Uncertain("no_route: aucun itinéraire praticable connu vers la station.")
    for column in reversed(path[1:]):  # le point le plus lointain qu'un tronçon en ligne droite atteint sans obstacle
        end = (column[0] + 0.5, column[1] + 0.5)
        length = math.dist((x, z), end)
        if not SEGMENT_MIN <= length <= max_length:
            continue
        if all(passable(cell) for cell in swept_columns(position, end)):
            return column
    raise Uncertain("no_clear_segment: aucun tronçon dégagé vers le premier point de l'itinéraire.")


def _astar(origin, passable, goal, cost, estimate, max_nodes):
    if goal(origin):
        return [origin]
    best = {origin: 0.0}
    parent = {}
    queue = [(estimate(origin), 0.0, origin)]
    seen = 0
    while queue:
        _, spent, column = heapq.heappop(queue)
        if spent > best.get(column, math.inf):
            continue
        if goal(column):
            path = [column]
            while path[-1] in parent:
                path.append(parent[path[-1]])
            return path[::-1]
        seen += 1
        if seen > max_nodes:
            return None
        for dx, dz in NEIGHBOURS:
            other = (column[0] + dx, column[1] + dz)
            if not passable(other):
                continue
            if dx and dz and not (passable((column[0] + dx, column[1])) and passable((column[0], column[1] + dz))):
                continue  # pas de coin coupé entre deux obstacles
            total = spent + cost(other) * math.hypot(dx, dz)
            if total < best.get(other, math.inf):
                best[other], parent[other] = total, column
                heapq.heappush(queue, (total + estimate(other), total, other))
    return None


__all__ = ["next_column"]
