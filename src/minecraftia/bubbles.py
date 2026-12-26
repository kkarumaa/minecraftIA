"""Colonnes de bulles : décisions pures (DIF-02, docs/eau-et-bateaux.md, tâche B1). Aucune capture, aucune entrée.

F3 ne montre pas les bulles : seul le bloc du fond, s'il a été vu sous une eau entièrement vue, les annonce
(``column_kind``). Cet indice suffit à **éviter** une colonne qui aspire, jamais à **se servir** de celle qui remonte :
il faut aussi que ``PushMeter`` mesure la poussée sur les lectures de position.
"""

import math

from .dive import body_columns
from .screen_walk import swept_columns
from .swim import center, flat, swimmable
from .terrain import SOLID, STANDING_EYE
from .water_map import in_lava_margin, water_known

PULLS, LIFTS, CALM, UNKNOWN = "pulls", "lifts", "calm", "unknown"
PULL, LIFT = "pulled_down", "lifted_up"
FLOORS = {"minecraft:magma_block": PULLS, "minecraft:soul_sand": LIFTS}
MAX_DEPTH = 64  # cases d'eau examinées sous la surface

# Constantes supposées, toutes **à qualifier** en jeu.
SETTLE = 0.5  # s après un changement de touches, ou après l'immersion des yeux, avant de juger
WINDOW = 0.25  # s de lectures sous l'eau, mêmes touches
# Vitesses verticales (blocs/s) attendues selon la touche tenue ; au-delà, la poussée vient d'ailleurs. ``jump`` : bien
# plus lent que les 2 blocs/s supposés par ``DiveLimits``.
EXPECTED = {"jump": (0.7, 5.0), "rest": (-1.5, 1.0), "sneak": (-6.0, 0.3)}


def column_kind(terrain, fluids, column, level, deduced=()):
    """Nature de la colonne d'eau sous la surface ``level``, d'après le bloc du fond : ``pulls``, ``lifts``, ``calm``
    (autre bloc identifié) ou ``unknown`` (eau ou fond non vus). ``deduced`` : comme ``water_map.water_known``.

    F3 ne nomme que la première case d'eau du regard : au-delà d'un bloc de fond, le reste n'est jamais que déduit.
    Une aspiration est donc annoncée sous une eau déduite même sans ``deduced`` : l'éviter ne demande pas de preuve."""
    (x, z), guessed = column, False
    for y in range(level, level - MAX_DEPTH, -1):
        cell = terrain.get((x, y, z))
        if cell is not None and cell.state == SOLID:
            if cell.contradictions or not cell.block:
                return UNKNOWN
            kind = FLOORS.get(cell.block, CALM)
            return UNKNOWN if guessed and kind != PULLS else kind
        if not water_known(fluids, (x, y, z), deduced):
            if not water_known(fluids, (x, y, z), True):
                return UNKNOWN
            guessed = True
    return UNKNOWN


def pulling_columns(terrain, fluids, columns, level):
    """Parmi ``columns``, celles dont le fond connu aspire."""
    return {column for column in columns if column_kind(terrain, fluids, column, level) == PULLS}


def known_pulls(terrain, fluids):
    """Colonnes de toute la carte dont le fond connu aspire, sous une eau vue ou déduite : un trajet les évite."""
    return frozenset((x, z) for (x, y, z), cell in terrain.cells.items()
                     if cell.state == SOLID and FLOORS.get(cell.block) == PULLS
                     and water_known(fluids, (x, y + 1, z), True))


def calm_column(terrain, fluids, position, level, zone_ok, reach=2):
    """Colonne nageable la plus proche où fuir une aspiration : hors des colonnes que le corps touche si elles
    aspirent, eau vue ou déduite de la surface à la hauteur des pieds, aucun fond connu qui aspire. ``None`` sinon."""
    here = body_columns(position)
    bad = pulling_columns(terrain, fluids, here, level)
    if not bad:  # aspiration mesurée mais fond non vu : toute la place actuelle est suspecte
        bad = here
    x, z = math.floor(position[0]), math.floor(position[2])
    low = min(math.floor(position[1]), level)
    found = []
    for dx in range(-reach, reach + 1):
        for dz in range(-reach, reach + 1):
            column = x + dx, z + dz
            end = center(column)
            if (column in bad or not swimmable(terrain, fluids, column, level)
                    or column_kind(terrain, fluids, column, level) == PULLS
                    or not all(water_known(fluids, (column[0], y, column[1]), True) for y in range(low, level + 1))
                    or not zone_ok((end[0], position[1], end[1]))
                    or _lava_on_way(terrain, fluids, position, end, here, low, level)):
                continue
            found.append((math.dist(flat(position), end), column))
    return min(found)[1] if found else None


def _lava_on_way(terrain, fluids, position, end, here, low, level):
    """Fuir une aspiration ne mène jamais dans la marge d'une lave connue (LAV-01) : toutes les colonnes que le corps
    couvre jusqu'à ``end``, de ses pieds au-dessus de la surface, hors de celles qu'il occupe déjà."""
    return any(in_lava_margin(terrain, fluids, [(x, y, z) for y in range(low, level + 2)])
               for x, z in swept_columns(position, end) - here)


class PushMeter:
    """Reconnaît une poussée verticale inattendue. ``step`` rend ``pulled_down``, ``lifted_up`` ou ``None``. ``under`` :
    les yeux sont dans une eau vue ; hors de l'eau, rien n'est jugé (chute, sautillement à la surface)."""

    def __init__(self):
        self.mode, self.since, self.seen = None, None, []

    def step(self, reading, keys, under):
        mode = "sneak" if "sneak" in keys else "jump" if "jump" in keys else "rest"
        if not reading.usable:
            return None
        if not under or mode != self.mode or self.since is None:
            self.mode, self.since, self.seen = mode, reading.at if under else None, []
            return None
        if reading.at - self.since < SETTLE:
            return None
        self.seen = [entry for entry in self.seen if entry[0] >= reading.at - 2 * WINDOW]
        self.seen.append((reading.at, reading.position[1]))
        first = next((entry for entry in reversed(self.seen) if entry[0] <= reading.at - WINDOW + 1e-9), None)
        if first is None:
            return None
        speed = (reading.position[1] - first[1]) / (reading.at - first[0])
        low, high = EXPECTED[mode]
        return PULL if speed < low else LIFT if speed > high else None


def eyes_under(fluids, position):
    x, y, z = position
    return water_known(fluids, (math.floor(x), math.floor(y + STANDING_EYE), math.floor(z)), True)


__all__ = ["CALM", "LIFT", "LIFTS", "PULL", "PULLS", "UNKNOWN", "PushMeter", "calm_column", "column_kind",
           "eyes_under", "known_pulls", "pulling_columns"]
