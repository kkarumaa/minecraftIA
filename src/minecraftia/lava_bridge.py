"""Franchir la lave par un passage de blocs (LAV-02, docs/eau-et-bateaux.md, tâche B3). Pur : aucune lecture, aucune
entrée ; ``travel.plan_bridge`` cherche le trajet, ``travel_run.Crossing`` mène le passage pas à pas.

Un passage est une ligne droite de colonnes voisines, à la hauteur des pieds, d'un sol hors de la marge à un autre. Il
est la **seule** exception à la marge de LAV-01 : il ne traverse que des colonnes prouvées, accroupi, et n'est cherché
que si aucun détour n'existe.

- Colonne de sol : bloc plein identifié. Colonne de lave : lave **lue** sous la hauteur des pieds, à remplacer par un
  bloc de la session, posé par ``place_block`` et prouvé avant qu'on y marche.
- Corps et tête de chaque colonne : vides et prouvés secs. Aucune lave, ni case douteuse, à côté du corps.
"""

import math
from dataclasses import dataclass

from .block_place import is_gravity_block, item_block_refusal
from .ice import is_ice
from .lava import settled
from .terrain import EMPTY, SOLID, floor_level, is_hazard, partial_height, same_floor
from .water_map import DRY, LAVA, SIDES, WATER, is_ground

GROUND, GAP = "ground", "gap"
# Bornes supposées, **à qualifier** en jeu.
MAX_GAPS = 6  # blocs posés au plus par passage
MAX_COLUMNS = 12  # colonnes au plus, sols de la marge compris
ROW_TOLERANCE = 0.35  # blocs entre le joueur et l'axe du passage
OVERHANG = 0.1  # blocs au-delà du bord : de là, l'œil voit la face du bloc d'appui
WALK_SECONDS, PLACE_SECONDS, HOLD_SECONDS = 1.5, 1.5, 0.5  # par colonne accroupie, par pose, objet en main (mesurés)
FLAMMABLE = frozenset({"planks", "log", "wood", "wool", "leaves", "hay", "bookshelf", "bamboo", "tnt", "coal",
                       "carpet", "kelp", "target", "scaffolding", "beehive", "nest", "composter", "lectern"})


def item_refusal(item):
    """Motif qui écarte ``item`` d'un passage sur la lave, ou ``None``. La permission ``placing`` reste jugée par
    l'appelant, puis par chaque pose."""
    if not isinstance(item, str) or item_block_refusal(item) is not None:
        return "not_a_block"
    if is_gravity_block(item) or is_ice(item) or is_hazard(item) or partial_height(item) is not None:
        return "unsafe_block"
    return "flammable" if set(item.rpartition(":")[2].split("_")) & FLAMMABLE else None


def carries(terrain, fluids, cell):
    """Bloc plein **identifié**, sans doute ni fluide connu à sa place : la seule preuve admise d'un sol au-dessus de la
    lave. Un sol seulement déduit de la marche (sans identifiant) ne suffit pas : au bord, le corps déborde."""
    found = terrain.get(cell)
    return (found is not None and found.state == SOLID and not found.contradictions and is_ground(found.block)
            and partial_height(found.block) is None and not is_hazard(found.block) and not is_ice(found.block)
            and fluids.state(cell) not in (LAVA, WATER))


def _solid(terrain, cell):
    found = terrain.get(cell)
    return found is not None and found.state == SOLID and not found.contradictions


def dry(terrain, fluids, cell):
    return fluids.state(cell) == DRY or settled(terrain, fluids, cell)


def column_kind(terrain, fluids, column, feet):
    """``ground``, ``gap`` (lave à couvrir) ou ``None`` : colonne interdite, même à un passage."""
    x, z = column
    for y in (feet, feet + 1):
        cell = terrain.get((x, y, z))
        if cell is None or cell.state != EMPTY or cell.contradictions or not dry(terrain, fluids, (x, y, z)):
            return None
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                beside = (x + dx, y, z + dz)
                if (fluids.state(beside) != WATER and not dry(terrain, fluids, beside)
                        and not _solid(terrain, beside)):
                    return None  # lave, ou case qui pourrait en être, à hauteur du corps
    if any(fluids.state((x + dx, feet + 2, z + dz)) == LAVA for dx in (-1, 0, 1) for dz in (-1, 0, 1)):
        return None
    floor = (x, feet - 1, z)
    if fluids.state(floor) == LAVA:
        return GAP
    return GROUND if carries(terrain, fluids, floor) else None


@dataclass(frozen=True)
class Passage:
    """``start`` et ``end`` : cases des pieds, hors de la marge ; ``columns`` : colonnes à parcourir dans l'ordre,
    ``end`` comprise ; ``gaps`` : cases de lave à couvrir."""

    start: tuple
    end: tuple
    columns: tuple
    gaps: tuple
    item: str | None = None

    @property
    def feet(self):
        return self.start[1]

    @property
    def seconds(self):
        return HOLD_SECONDS + WALK_SECONDS * len(self.columns) + PLACE_SECONDS * len(self.gaps)


@dataclass(frozen=True)
class Bridge:
    """Ce que la session permet : ``item`` et ``count`` (une même pile), ``allows(case)`` : motif de refus de la
    permission ``placing``, ou ``None``."""

    item: str | None
    count: int
    allows: object

    def passages(self, terrain, fluids, node, safe):
        """Passages qui partent de la case des pieds ``node``, un par côté au plus. ``safe(case)`` : hors de la marge,
        où la marche ordinaire reprend."""
        if column_kind(terrain, fluids, (node[0], node[2]), node[1]) != GROUND:
            return
        for side in SIDES:
            found = self._along(terrain, fluids, node, side, safe)
            if found is not None:
                yield found

    def _along(self, terrain, fluids, node, side, safe):
        columns, gaps = [], []
        for step in range(1, MAX_COLUMNS + 1):
            column = node[0] + side[0] * step, node[2] + side[1] * step
            kind = column_kind(terrain, fluids, column, node[1])
            if kind is None:
                return None
            columns.append(column)
            if kind == GAP:
                gaps.append((column[0], node[1] - 1, column[1]))
                if len(gaps) > min(MAX_GAPS, self.count) or self.allows(gaps[-1]) is not None:
                    return None
            elif safe((column[0], node[1], column[1])):
                if not gaps:  # rien à couvrir : la marge ordinaire reste entière, ce n'est pas un passage
                    return None
                return Passage(node, (column[0], node[1], column[1]), tuple(columns), tuple(gaps), self.item)
        return None


def edge_refusal(terrain, fluids, position, end):
    """Motif qui interdit la marche accroupie d'un passage de ``position`` au centre ``end`` ``(x, z)``, ou ``None`` :
    même rangée, colonnes prouvées, et seule la dernière peut être de la lave, devant laquelle le jeu retient le
    joueur. Jugé de nouveau par le backend, juste avant les touches."""
    x, y, z = position
    feet = floor_level(y)
    if not same_floor(y, feet) or y - feet > 1e-3:
        return "unknown_ground"
    here, last = (math.floor(x), math.floor(z)), (math.floor(end[0]), math.floor(end[1]))
    axis = 0 if here[1] == last[1] else 1
    if here[1 - axis] != last[1 - axis] or here == last:
        return "not_aligned"
    if abs((z, x)[axis] - (last[1 - axis] + 0.5)) > ROW_TOLERANCE:
        return "not_aligned"
    way = 1 if last[axis] > here[axis] else -1
    columns = [(value, last[1]) if axis == 0 else (last[0], value)
               for value in range(here[axis], last[axis] + way, way)]
    kinds = [column_kind(terrain, fluids, column, feet) for column in columns]
    if kinds[0] == GAP and kinds[1] == GROUND:  # retenu au bord, le corps sur la lave : il revient vers son appui
        kinds[0] = GROUND
    if None in kinds:
        return "passage_unproven"
    return "lava_on_path" if GAP in kinds[:-1] else None


def overhangs(position, gap):
    """Le joueur, retenu au bord, déborde-t-il assez sur la case ``gap`` pour voir la face qui la touche ?"""
    x, z = position[0] - gap[0], position[2] - gap[2]
    inside = 0.0 <= x <= 1.0 and 0.0 <= z <= 1.0
    return inside and min(x, 1.0 - x, z, 1.0 - z) >= OVERHANG


__all__ = ["GAP", "GROUND", "MAX_GAPS", "Bridge", "Passage", "carries", "column_kind", "edge_refusal", "item_refusal",
           "overhangs"]
