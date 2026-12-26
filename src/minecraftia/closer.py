"""Regards rapprochés autour de blocs déjà lus (épave D4, monument D5) : décision pure, aucune entrée."""

import math

from .screen_target import eye_position
from .terrain import PROBE_RANGE, SOLID, traversed


def in_sight(terrain, position, cell):
    """``cell`` est-elle à portée de F3, sans bloc connu devant elle ?"""
    eye, end = eye_position(position), tuple(value + 0.5 for value in cell)
    length = math.dist(eye, end)
    if not 0 < length <= PROBE_RANGE:
        return False
    ray = tuple((b - a) / length for a, b in zip(eye, end, strict=True))
    return not any(other != cell and (known := terrain.get(other)) is not None and known.state == SOLID
                   for other, part in traversed(eye, ray, length) if part >= 0.05)


def around(terrain, position, marks, reach, *, first=(), aimed=(), most=12):
    """``first``, puis des cases inconnues à ``reach`` blocs au plus des blocs ``marks``, des plus proches aux plus
    éloignées, jamais deux voisines : ``most`` cases visibles de ``position``, jamais celles de ``aimed``."""
    out = [cell for cell in first if cell not in aimed and in_sight(terrain, position, cell)][:most]
    side, rings = range(-reach, reach + 1), {}
    for x, y, z in marks:
        for dx in side:
            for dy in side:
                for dz in side:
                    ring, cell = max(abs(dx), abs(dy), abs(dz)), (x + dx, y + dy, z + dz)
                    rings[cell] = min(ring, rings.get(cell, ring))
    for cell in sorted(rings, key=lambda cell: (rings[cell], cell)):
        if len(out) >= most:
            break
        if (terrain.get(cell) is None and cell not in aimed
                and all(max(abs(a - b) for a, b in zip(cell, other, strict=True)) > 1 for other in out)
                and in_sight(terrain, position, cell)):
            out.append(cell)
    return tuple(out)


__all__ = ["around", "in_sight"]
