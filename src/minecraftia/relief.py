"""Relief autour d'une récolte (docs/monde-recolter.md, « Terrain en pente »). Pur : aucune lecture, aucune entrée.

La carte du terrain ne connaît que ce qui a été vu ou parcouru. ``standing_place`` rend la hauteur où se tenir dans une
colonne ; ``GroundLooks`` choisit, quand un trajet est refusé, les cases de sol à regarder (``scan_area``) pour que
``route.next_move`` trouve les marches. Rien n'est regardé tant que la marche aboutit."""

from __future__ import annotations

import math

from .terrain import EMPTY, MAX_DROP, SOLID

RISE = 3  # blocs au-dessus ou au-dessous des pieds où une place est cherchée
MAX_GROUND_LOOKS = 12  # balayages du sol au plus par but ; à qualifier
CORRIDOR = 1.6  # blocs de part et d'autre du trajet, et autour de la place
DETOUR = 4.0  # blocs : un trajet ne s'éloigne pas plus de la place qu'au départ, détour compris
CELLS = 24  # cases au plus par balayage


def close_by(feet, place, inside):
    """``inside`` restreint aux environs du trajet : aucun grand détour par un sol inconnu."""
    x, z = place[0] + 0.5, place[2] + 0.5
    limit = math.hypot(feet[0] - x, feet[2] - z) + DETOUR
    return lambda point: math.hypot(point[0] - x, point[2] - z) <= limit and (inside is None or inside(point))


def _state(terrain, cell):
    found = terrain.get(cell)
    return None if found is None or found.contradictions else found.state


def standing_place(terrain, x, z, level, *, avoid=lambda block: False, rise=RISE):
    """Case des pieds ``(x, y, z)`` la plus proche de ``level`` dont le sol est connu plein et le corps libre, sinon
    ``level`` si rien n'y est connu, sinon ``None``. ``avoid(identifiant)`` : sol où ne pas monter (feuille, bûche)."""
    unknown = None
    for y in sorted(range(level - rise, level + rise + 1), key=lambda y: (abs(y - level), -y)):
        state = terrain.classify((x, y, z))
        if state not in ("walkable", "unknown") or _state(terrain, (x, y - 1, z)) != SOLID:
            continue
        if y != level and avoid(terrain.get((x, y - 1, z)).block):
            continue
        if state == "walkable":
            return x, y, z
        unknown = unknown or (x, y, z)
    if unknown is None and terrain.classify((x, level, z)) in ("walkable", "unknown"):
        unknown = x, level, z
    return unknown


def ground_cell(terrain, x, z, level):
    """Prochaine case à regarder pour connaître le sol de la colonne près de ``level``, ou ``None`` si c'est fait."""
    y = level - 1
    while _state(terrain, (x, y, z)) == EMPTY:
        y -= 1
        if y < level - 1 - MAX_DROP:
            return None  # trou plus profond qu'une descente permise
    if _state(terrain, (x, y, z)) is None:
        return x, y, z
    while y <= level + 1:
        for above in (y + 1, y + 2):
            state = _state(terrain, (x, above, z))
            if state is None:
                return x, above, z
            if state == SOLID:
                y = above
                break
        else:
            return None  # sol plein, deux cases vides
    return None


class GroundLooks:
    """Balayages du sol d'un but : jamais deux fois la même case depuis la même place, ``limit`` balayages au plus."""

    def __init__(self, limit=MAX_GROUND_LOOKS):
        self.limit, self.left, self.seen = limit, limit, set()

    def cells(self, terrain, feet, place):
        """Cases à regarder autour du trajet des pieds vers ``place`` (les plus proches d'abord) ; vide : rien à
        apprendre de plus."""
        if self.left <= 0 or terrain is None:
            return []
        (x, _, z), level = feet, round(feet[1])
        end, here = (place[0] + 0.5, place[2] + 0.5), (math.floor(x), level, math.floor(z))
        length2 = (end[0] - x) ** 2 + (end[1] - z) ** 2
        found = []
        low, high = min(x, end[0]) - CORRIDOR, max(x, end[0]) + CORRIDOR
        for cx in range(math.floor(low), math.floor(high) + 1):
            for cz in range(math.floor(min(z, end[1]) - CORRIDOR), math.floor(max(z, end[1]) + CORRIDOR) + 1):
                if (cx, cz) == (here[0], here[2]):
                    continue
                px, pz = cx + 0.5, cz + 0.5
                along = 0.0 if not length2 else ((px - x) * (end[0] - x) + (pz - z) * (end[1] - z)) / length2
                along = min(1.0, max(0.0, along))
                if math.hypot(px - x - along * (end[0] - x), pz - z - along * (end[1] - z)) > CORRIDOR:
                    continue
                # hauteur attendue : entre celle des pieds et celle de la place
                cell = ground_cell(terrain, cx, cz, round(level + along * (place[1] - level)))
                if cell is not None and (cell, here) not in self.seen:
                    found.append((math.hypot(px - x, pz - z), cell))
        chosen = [cell for _, cell in sorted(found)[:CELLS]]
        if chosen:
            self.left -= 1
            self.seen.update((cell, here) for cell in chosen)
        return chosen

    def uneven(self, terrain, columns, level):
        """Vrai si un trajet a déjà été refusé, ou si un sol connu de ces colonnes n'est pas à ``level``."""
        return self.left < self.limit or any(
            _state(terrain, (x, level, z)) == SOLID or _state(terrain, (x, level - 1, z)) == EMPTY for x, z in columns)

    def around(self, terrain, feet, columns):
        """Cases de sol à regarder pour connaître toutes ces colonnes d'un coup, les plus proches d'abord : après un
        trajet refusé, mieux vaut un balayage de l'endroit que découvrir la pente colonne par colonne."""
        here, found = (math.floor(feet[0]), round(feet[1]), math.floor(feet[2])), []
        for x, z in columns:
            if (x, z) == (here[0], here[2]):
                continue
            place = standing_place(terrain, x, z, here[1])
            cell = ground_cell(terrain, x, z, here[1] if place is None else place[1])
            if cell is not None and (cell, here) not in self.seen:
                found.append((math.hypot(x + 0.5 - feet[0], z + 0.5 - feet[2]), cell))
        chosen = [cell for _, cell in sorted(found)[:CELLS]]
        self.seen.update((cell, here) for cell in chosen)
        return chosen


__all__ = ["GroundLooks", "close_by", "ground_cell", "standing_place"]
