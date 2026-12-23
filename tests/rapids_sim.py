"""Eaux difficiles simulées (tâche B1) : ``DiveWorld`` plus courants par colonne, chutes, bulles et glace. Les constantes
suivent le code vanilla **de mémoire**, toutes **À QUALIFIER** : ce simulateur éprouve les règles, il ne mesure rien."""

import math

from dive_sim import DiveWorld
from minecraftia.terrain import TerrainMap
from minecraftia.water_map import EMPTY_FLUID, FluidMap
from water_sim import DIMENSION, STONE, WATER_ID

MAGMA, SOUL, ICE = "minecraft:magma_block", "minecraft:soul_sand", "minecraft:ice"
FALL_PUSH = 0.014  # blocs par pas, vers le bas, dans une eau qui tombe
PULL_PUSH, LIFT_PUSH = 0.03, 0.06  # blocs par pas dans une colonne de bulles
BREAK_TICKS = 40  # pas d'appui pour casser la glace


class RapidsWorld(DiveWorld):
    """``pools`` : colonne -> (surface, fond plein) qui remplace l'eau ordinaire ; ``falls`` : colonnes où l'eau tombe ;
    ``currents`` : colonne -> dérive (blocs/s) ; ``floors`` : colonne -> bloc du fond ; ``unseen_floors`` : fonds
    absents des cartes ; ``ice`` : colonnes dont la case de surface est de la glace ; ``ground`` : hauteur du sol des
    colonnes sèches."""

    def __init__(self, clock, water, position, *, pools=None, falls=(), currents=None, floors=None, unseen_floors=(),
                 ice=(), ground=None, **options):
        self.pools, self.falls, self.floors = dict(pools or {}), set(falls), dict(floors or {})
        self.unseen_floors, self.ice, self.ground = set(unseen_floors), set(ice), dict(ground or {})
        self.currents, self.pitch, self.broken, self.break_ticks = currents, 0.0, 0, BREAK_TICKS
        super().__init__(clock, set(water) | set(self.pools), position, **options)

    def top(self, column):
        return self.pools.get(column, (self.level,))[0]

    def bottom(self, column):
        return self.pools[column][1] if column in self.pools else self.level - self.depth

    @property
    def surface(self):
        return self.top(self.column()) + 8 / 9

    def solid(self, x, y, z):
        column = x, z
        if (x, y, z) in self.blocks or (x, y, z) in self.hidden or column in self.ice and y == self.top(column):
            return True
        return y <= (self.bottom(column) if column in self.water else self.ground.get(column, self.level))

    def _tick(self):
        column, v = self.column(), self.velocity
        if self.currents is not None:
            self.current = self.currents.get(column, (0.0, 0.0))
        if self.in_water:
            if column in self.falls and self.position[1] > self.level + 1:
                v[1] -= FALL_PUSH
            floor = self.floors.get(column)
            if floor == MAGMA:
                v[1] -= PULL_PUSH
            elif floor == SOUL:
                v[1] += LIFT_PUSH
            if "back" in self.keys:
                angle = math.radians(self.yaw)
                v[0] += math.sin(angle) * 0.0196
                v[2] -= math.cos(angle) * 0.0196
        if "attack" in self.keys and self.pitch < -80 and column in self.ice:
            self.broken += 1
            if self.broken >= self.break_ticks:
                self.ice.discard(column)
        super()._tick()

    def on_input(self, event):
        if event[0] == "button" and event[1] in self.codes:
            event = ("key", *event[1:])
        super().on_input(event)
        if event[0] == "move":
            self.pitch = max(-90.0, min(90.0, self.pitch + event[2] * self.gain))

    def aimed(self):
        """``(bloc visé, identifiant)`` : la glace au-dessus du joueur s'il regarde à la verticale."""
        x, z = self.column()
        return ((x, self.top((x, z)), z), ICE) if self.pitch < -80 and (x, z) in self.ice else None

    def maps(self, *, margin=3):
        terrain, fluids = TerrainMap(), FluidMap(DIMENSION)
        xs, zs = [x for x, _ in self.water], [z for _, z in self.water]
        high = max(self.top(column) for column in self.water)
        for x in range(min(xs) - margin, max(xs) + margin + 1):
            for z in range(min(zs) - margin, max(zs) + margin + 1):
                column = x, z
                wet = column in self.water
                low = self.bottom(column) if wet else self.level - 1
                for y in range(low, high + 5):
                    cell = x, y, z
                    if cell in self.hidden:
                        block = None
                    elif column in self.ice and y == self.top(column):
                        block = ICE
                    elif self.solid(*cell):
                        block = self.floors.get(column, STONE) if wet and y == low else STONE
                    else:
                        block = None
                    if block is not None:
                        if not (wet and y == low and column in self.unseen_floors):
                            terrain.placed(cell, block, 1.0)
                        continue
                    terrain.cleared(cell, 1.0)
                    fluids.observe(cell, WATER_ID if wet and y <= self.top(column) else EMPTY_FLUID, 1.0)
        return terrain, fluids
