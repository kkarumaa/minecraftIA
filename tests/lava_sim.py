"""Lave et feu simulés (tâche B2) : ``WaterWorld`` plus des colonnes de lave et des blocs de feu. Poussées, frottements,
dégâts et durées de combustion suivent le code vanilla **de mémoire** : **À QUALIFIER**, comme toutes les constantes de
``water_sim``. Ce simulateur éprouve les règles et les gardes, il ne mesure rien."""

import math

from minecraftia.terrain import TerrainMap
from minecraftia.water_map import EMPTY_FLUID, FluidMap
from water_sim import DIMENSION, STONE, WATER_ID, WaterWorld

LAVA_ID, FIRE_ID = "minecraft:lava", "minecraft:fire"
LAVA_BURN, FIRE_BURN = 300, 160  # ticks de combustion après un contact
HURT = 10  # ticks sans nouveau dégât de contact


class LavaWorld(WaterWorld):
    """``lava`` : colonnes de lave de même surface que l'eau, profondes de ``lava_depth`` ; ``fire`` : cases de feu."""

    def __init__(self, clock, water, lava, position, *, lava_depth=2, fire=(), **options):
        self.lava, self.lava_depth, self.fire = set(lava), lava_depth, set(fire)
        self.fire_ticks, self.hurt = 0, 0
        super().__init__(clock, water, position, **options)

    def solid(self, x, y, z):
        if (x, z) in self.lava and (x, y, z) not in self.blocks and (x, y, z) not in self.hidden:
            return y <= self.level - self.lava_depth
        return super().solid(x, y, z)

    def _touched(self):
        return tuple(self._cells(*self.position))

    @property
    def in_lava(self):
        return self.position[1] < self.surface and any((x, z) in self.lava for x, _, z in self._touched())

    @property
    def in_fire(self):
        return any(cell in self.fire for cell in self._touched())

    @property
    def burning(self):
        return self.fire_ticks > 0

    def _free(self, x, y, z):
        return super()._free(x, y, z) and not any(
            (cx, cz) in self.lava and y < self.surface for cx, _, cz in self._cells(x, y, z))

    def _tick(self):
        if self.in_lava:
            self._wade()
        else:
            super()._tick()
        self._burn()

    def _wade(self):
        """Lave : poussée de la nage, frottement 0,5, chute lente ; même hissage contre un bord que dans l'eau."""
        v = self.velocity
        if "jump" in self.keys:
            v[1] += 0.04
        push, angle = 0.0196 if "forward" in self.keys else 0.0, math.radians(self.heading)
        v[0] -= math.sin(angle) * push
        v[2] += math.cos(angle) * push
        self._move()
        self.velocity = [v[0] * 0.5, v[1] * 0.5 - 0.02, v[2] * 0.5]
        x, y, z = self.position
        if self.blocked and self._free(x + v[0], y + 0.6 + v[1], z + v[2]):
            self.velocity[1] = 0.3
        self._breathe()

    def _burn(self):
        self.hurt = max(0, self.hurt - 1)
        lava, fire = self.in_lava, self.in_fire
        if lava or fire:
            self.fire_ticks = max(self.fire_ticks, LAVA_BURN if lava else FIRE_BURN)
            if not self.hurt:
                self.health, self.hurt = max(0, self.health - (4 if lava else 1)), HURT
        if self.in_water:
            self.fire_ticks = 0
        if self.fire_ticks > 0:
            self.fire_ticks -= 1
            if self.fire_ticks % 20 == 0 and not lava:
                self.health = max(0, self.health - 1)

    def maps(self, *, margin=3):
        """Cartes d'un monde entièrement vu, ``hidden`` et ``unseen`` exceptés."""
        terrain, fluids = TerrainMap(), FluidMap(DIMENSION)
        columns = self.water | self.lava
        xs, zs = [x for x, _ in columns], [z for _, z in columns]
        for x in range(min(xs) - margin, max(xs) + margin + 1):
            for z in range(min(zs) - margin, max(zs) + margin + 1):
                for y in range(self.level - 1, self.level + 5):
                    cell = (x, y, z)
                    if cell in self.hidden:
                        terrain.cleared(cell, 1.0)
                    elif cell in self.fire:
                        terrain.placed(cell, FIRE_ID, 1.0)
                    elif self.solid(x, y, z):
                        terrain.placed(cell, STONE, 1.0)
                    else:
                        terrain.cleared(cell, 1.0)
                        wet = y <= self.level
                        fluids.observe(cell, EMPTY_FLUID if not wet else LAVA_ID if (x, z) in self.lava else WATER_ID,
                                       1.0)
        return terrain, fluids
