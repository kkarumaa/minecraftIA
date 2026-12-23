"""Grotte noyée simulée (tâche D3) : ``DiveWorld`` dont l'eau et l'air sont donnés case par case, le reste étant de la
pierre. Mêmes constantes que ``water_sim`` et ``dive_sim``, écrites **de mémoire** : **À QUALIFIER**. Ce simulateur
éprouve les règles, il ne mesure rien."""

import math
from dataclasses import replace

from dive_sim import DiveWorld
from minecraftia.terrain import TerrainMap
from minecraftia.water_map import EMPTY_FLUID, FluidMap
from water_sim import DIMENSION, EYE, STONE, WATER_ID


class CaveWorld(DiveWorld):
    """``wet`` et ``air`` : cases d'eau et d'air ; ``lies`` : ``{case: fluide}`` que la carte croit à tort ;
    ``hidden`` : blocs réels absents des cartes ; ``blocks`` : blocs ajoutés en route."""

    def __init__(self, clock, wet, air, position, *, lies=None, **options):
        self.wet, self.air_cells, self.lies, self.pitch = set(wet), set(air), dict(lies or {}), 0.0
        super().__init__(clock, {(x, z) for x, _, z in wet}, position, **options)

    def solid(self, x, y, z):
        cell = x, y, z
        return cell in self.blocks or cell in self.hidden or cell not in self.wet and cell not in self.air_cells

    def _top(self, x, y, z):
        """Hauteur de l'eau de la case ``(x, y, z)``, ou ``-inf`` si elle est sèche."""
        if (x, y, z) not in self.wet:
            return -math.inf
        while (x, y + 1, z) in self.wet:
            y += 1
        return y + 8 / 9

    def _feet(self):
        return tuple(math.floor(value) for value in self.position)

    @property
    def surface(self):
        x, y, z = self._feet()
        return max(self._top(x, y, z), self._top(x, y - 1, z))

    @property
    def in_water(self):
        return self.position[1] < self._top(*self._feet())

    @property
    def head_under(self):
        eye = self.position[1] + EYE
        return eye < self._top(math.floor(self.position[0]), math.floor(eye), math.floor(self.position[2]))

    def _free(self, x, y, z):
        return not any(self.solid(*cell) or cell in self.wet for cell in self._cells(x, y, z))

    def on_input(self, event):
        super().on_input(event)
        if event[0] == "move":
            self.pitch = max(-90.0, min(90.0, self.pitch + event[2] * self.gain))

    def read(self):
        reading = super().read()
        return replace(reading, pitch=self.pitch) if reading.usable else reading

    def look_down(self, fluids):
        """Lecture complète du regard baissé : l'eau de la colonne est vue par le dessus, ou les yeux sont dedans."""
        x, _, z = self._feet()
        y = math.floor(self.position[1] + EYE)
        if not self.head_under:
            while (x, y, z) not in self.wet or self.position[1] + EYE < y + 1:
                fluids.crossed((x, y, z), self.clock())
                y -= 1
        fluids.observe((x, y, z), WATER_ID, self.clock())
        return True

    def maps(self, *, margin=1):
        terrain, fluids = TerrainMap(), FluidMap(DIMENSION)
        seen = self.wet | self.air_cells
        for cell in seen:
            terrain.cleared(cell, 1.0)
            fluids.observe(cell, self.lies.get(cell, WATER_ID if cell in self.wet else EMPTY_FLUID), 1.0)
        around = {(x + dx, y + dy, z + dz) for x, y, z in seen for dx in range(-margin, margin + 1)
                  for dy in range(-margin, margin + 1) for dz in range(-margin, margin + 1)}
        for cell in around - seen:
            terrain.placed(cell, STONE, 1.0)
        return terrain, fluids
