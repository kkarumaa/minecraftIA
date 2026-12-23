"""Seau dans le monde simulé (tâche C1) : ``BoatWorld`` sans plan d'eau, avec des cases creuses et des fluides case par
case. Le clic, la prise et la pose suivent le jeu vanilla **de mémoire** : ce simulateur éprouve les règles et les
gardes, il ne mesure rien.
"""

import math

from boat_sim import REACH, BoatWorld
from minecraftia.block_place import Held, neighbor, ray_entry
from minecraftia.bucket import BUCKET, FILLED, SOURCES, BucketSight, interactive
from minecraftia.terrain import TerrainMap, direction, traversed
from minecraftia.water_map import EMPTY_FLUID, FluidMap
from water_sim import DIMENSION, STONE

FLOWING = {SOURCES[kind]: SOURCES[kind].replace(":", ":flowing_") for kind in SOURCES}
FULL = {SOURCES[kind]: item for kind, item in FILLED.items()}  # source -> seau plein
SOURCE_TOP, FLOW_TOP = 8 / 9, 7 / 9


class BucketWorld(BoatWorld):
    """Sol de pierre jusqu'à ``level``. ``fluids`` : ``{case: identifiant}`` ; ``holes`` : cases creuses ; ``ids`` :
    blocs autres que la pierre. ``slots`` : barre rapide, case 0 tenue, ``None`` : non lue.

    Une eau prise entre deux sources voisines revient aussitôt, au pire cas pour la preuve.

    ``anomaly`` : ``nothing`` (le clic ne fait rien), ``held_only`` (source restée là, ou fluide versé disparu),
    ``fluid_only`` (créatif : l'objet tenu ne change pas), ``dropped`` (seau plein tombé au sol). ``spread`` : l'eau
    versée coule aussitôt autour d'elle."""

    def __init__(self, clock, position, *, fluids=None, holes=(), ids=None, slots=((BUCKET, 1),), anomaly="",
                 spread=False, **options):
        self.slots = [*slots, *((None, 0),) * (9 - len(slots))]
        super().__init__(clock, set(), position, held=self.slots[0], **options)
        self.fluids, self.ids = dict(fluids or {}), dict(ids or {})
        self.holes = set(holes) | set(self.fluids)
        self.anomaly, self.spread, self.opened, self.block_read = anomaly, spread, 0, True

    @property
    def held(self):
        return self.slots[0]

    @held.setter
    def held(self, value):
        self.slots[0] = value

    def solid(self, x, y, z):
        cell = x, y, z
        return cell in self.ids or cell not in self.holes and y <= self.level

    def block(self, cell):
        return self.ids.get(cell, STONE)

    # -- regard --

    def _ray(self):
        """``(case, hauteur la plus basse du regard dedans)``, dans l'ordre."""
        eye, ray, gone = self.eye(), direction(self.yaw, self.pitch), 0.0
        for cell, length in traversed(eye, ray, 20.0):
            gone += length
            yield cell, eye[1] + ray[1] * (gone if ray[1] < 0 else gone - length)

    def fluid_hit(self):
        for cell, low in self._ray():
            found = self.fluids.get(cell)
            if found is not None and low < cell[1] + (SOURCE_TOP if found in FULL else FLOW_TOP):
                return cell, found
            if self.solid(*cell):
                return cell, EMPTY_FLUID
        return None

    def block_hit(self):
        return next((cell for cell, _ in self._ray() if self.solid(*cell)), None)

    # -- clic --

    def _use(self):
        self.uses += 1
        if self.anomaly == "nothing":
            return
        item, count = self.slots[0]
        eye, hit, fluid = self.eye(), self.block_hit(), self.fluid_hit()
        entry = None if hit is None else ray_entry(eye, self.yaw, self.pitch, hit)
        near = entry is not None and math.dist(eye, entry[1]) <= REACH
        if near and interactive(self.block(hit)):
            self.opened += 1
        elif item == BUCKET:
            if fluid is not None and fluid[1] in FULL:
                self._fill(fluid[0], count)
        elif near and item in FULL.values():
            self._empty(neighbor(hit, entry[0]), item)

    def _fill(self, cell, count):
        full = FULL[self.fluids[cell]]
        x, y, z = cell
        beside = [self.fluids.get(other) for other in ((x + 1, y, z), (x - 1, y, z), (x, y, z + 1), (x, y, z - 1))]
        renewed = self.fluids[cell] == SOURCES["water"] and beside.count(SOURCES["water"]) >= 2
        if self.anomaly == "fluid_only" or self.anomaly != "held_only" and not renewed:
            del self.fluids[cell]
        if self.anomaly == "fluid_only":
            return
        if count == 1:
            self.slots[0] = (full, 1)
            return
        self.slots[0] = (BUCKET, count - 1)
        if self.anomaly != "dropped":
            self.slots[self.slots.index((None, 0))] = (full, 1)

    def _empty(self, cell, item):
        if self.solid(*cell) or cell in self.fluids:
            return
        source = next(source for source, full in FULL.items() if full == item)
        if self.anomaly != "held_only":
            self.fluids[cell] = source
            x, y, z = cell
            for other in ((x + 1, y, z), (x - 1, y, z), (x, y, z + 1), (x, y, z - 1)) if self.spread else ():
                if not self.solid(*other):
                    self.fluids[other] = FLOWING[source]
        if self.anomaly != "fluid_only":
            self.slots[0] = (BUCKET, 1)

    # -- lectures --

    def sight(self):
        at = self.clock()
        if self.blind(at):
            return BucketSight(at)
        block, entity = self.block_hit(), self.aimed()
        return BucketSight(at, True, tuple(self.position), self.yaw, self.pitch,
                           self.fluid_hit() if self.fluid_read else None, self.block_read, block,
                           None if block is None else self.block(block), self.entity_read,
                           entity.entity if entity is not None and self.entity_read else None,
                           None if self.slots[0] is None else Held(*self.slots[0], 0), tuple(self.slots))

    def maps(self):
        """``(TerrainMap, FluidMap)`` d'un monde entièrement vu."""
        terrain, fluids = TerrainMap(), FluidMap(DIMENSION)
        for x in range(90, 115):
            for z in range(86, 115):
                for y in range(self.level - 3, self.level + 5):
                    cell = x, y, z
                    if self.solid(*cell):
                        terrain.placed(cell, self.block(cell), 1.0)
                        continue
                    terrain.cleared(cell, 1.0)
                    fluids.observe(cell, self.fluids.get(cell, EMPTY_FLUID), 1.0)
        return terrain, fluids
