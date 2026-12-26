"""Simulateur d'eau à horloge simulée (tâche A2, docs/eau-et-bateaux.md) : flottaison, coulée, courant, collisions, air
et noyade, par pas de 1/20 s. Les constantes suivent le code vanilla **de mémoire** : ce simulateur éprouve les règles
et les gardes, il ne mesure rien et ne vaut jamais un essai dans Minecraft.

``WaterWorld`` reçoit les touches par leur nom (``press``, ``release``, ``steer``) ou, avec ``codes``, les événements
d'un ``screen_fixtures.FakeDesktop`` (``on_input``). ``read()`` avance l'horloge et rend un ``SwimReading``.

Un bateau s'ajoute en remplaçant ``body`` : le cap (``heading``) et la poussée (``thrust``) lui appartiennent, distincts
du regard (``world.yaw``) que lit F3.
"""

import math

from minecraftia.swim import SwimReading
from minecraftia.terrain import TerrainMap
from minecraftia.water_map import EMPTY_FLUID, FluidMap

# Constantes physiques, ici et dans ``_tick`` (poussées, frottements, gravité, hissage), ``_breathe`` (air, noyade) :
# écrites de mémoire d'après le jeu vanilla, toutes **À QUALIFIER**. ``CARRY`` est une simplification propre au
# simulateur, pas une constante du jeu.
CARRY = 0.35  # blocs au-dessus de la surface où l'eau porte encore le nageur
TICK = 0.05
STONE, WATER_ID = "minecraft:stone", "minecraft:water"
HALF, HEIGHT, EYE = 0.3, 1.8, 1.62
EPS = 1e-6
FULL_AIR = 300  # ticks
DIMENSION = "minecraft:overworld"


class SwimBody:
    """Nageur : le cap est le regard, tourné par les touches de côté et de recul."""

    def heading(self, world):
        ahead = ("forward" in world.keys) - ("back" in world.keys)
        side = ("right" in world.keys) - ("left" in world.keys)
        return world.yaw + (math.degrees(math.atan2(side, ahead)) if ahead or side else 0.0)

    def thrust(self, world):
        """Accélération par pas selon le milieu ; nulle sans touche de direction."""
        if not {"forward", "back", "left", "right"} & set(world.keys):
            return 0.0
        return 0.0234 if world.in_water else 0.098 if world.on_ground else 0.0196  # nage : 2,34 blocs/s mesurés


class WaterWorld:
    """Eau de surface à ``level`` dans les colonnes ``water``, profonde de ``depth`` ; pierre ailleurs jusqu'à
    ``level``. ``blocks`` : blocs ajoutés, connus des cartes ; ``hidden`` : ajoutés mais **absents** des cartes ;
    ``current`` : dérive ``(x, z)`` en blocs/s d'un corps qui flotte."""

    def __init__(self, clock, water, position, *, level=64, depth=4, blocks=(), hidden=(), current=(0.0, 0.0), yaw=0.0,
                 gain=0.15, codes=None, body=None, read_seconds=0.02):
        self.clock, self.water, self.level, self.depth = clock, set(water), level, depth
        self.blocks, self.hidden, self.current = set(blocks), set(hidden), current
        self.position, self.velocity, self.yaw = list(position), [0.0, 0.0, 0.0], yaw
        self.gain, self.codes, self.body = gain, codes or {}, body or SwimBody()
        self.keys, self.on_ground, self.blocked = set(), False, False
        self.air_ticks, self.health = FULL_AIR, 20
        self.read_seconds, self.ticked, self.reads = read_seconds, clock(), 0
        self.blind = lambda now: False  # lecture illisible à cet instant ?
        self.shown_air = lambda value: value  # air lu à l'écran
        self.on_tick = None  # rappel(monde) à chaque pas : courant qui change, obstacle qui apparaît…

    # -- milieu --------------------------------------------------------------------------------------------------------

    @property
    def surface(self):
        return self.level + 8 / 9

    @property
    def heading(self):
        return self.body.heading(self)

    def solid(self, x, y, z):
        if (x, y, z) in self.blocks or (x, y, z) in self.hidden:
            return True
        return y <= self.level - (self.depth if (x, z) in self.water else 0)

    def column(self):
        return math.floor(self.position[0]), math.floor(self.position[2])

    @property
    def in_water(self):
        return self.column() in self.water and self.position[1] < self.surface

    @property
    def head_under(self):
        return self.column() in self.water and self.position[1] + EYE < self.surface

    def _cells(self, x, y, z):
        for cx in range(math.floor(x - HALF + EPS), math.floor(x + HALF - EPS) + 1):
            for cy in range(math.floor(y + EPS), math.floor(y + HEIGHT - EPS) + 1):
                for cz in range(math.floor(z - HALF + EPS), math.floor(z + HALF - EPS) + 1):
                    yield cx, cy, cz

    def collides(self, x, y, z):
        return any(self.solid(*cell) for cell in self._cells(x, y, z))

    def _free(self, x, y, z):
        """Ni bloc ni eau dans le corps : condition vanilla pour se hisser hors de l'eau."""
        return not any(self.solid(cx, cy, cz) or (cx, cz) in self.water and y < self.surface
                       for cx, cy, cz in self._cells(x, y, z))

    # -- physique ------------------------------------------------------------------------------------------------------

    def run(self):
        while self.clock() - self.ticked >= TICK - EPS:
            self.ticked += TICK
            if self.on_tick is not None:
                self.on_tick(self)
            self._tick()

    def _tick(self):
        wet, v = self.in_water, self.velocity
        # Simplification : un nageur sautille autour de la surface. L'eau et son courant le portent jusqu'à ``CARRY``
        # au-dessus, sinon sa vitesse et sa dérive dépendraient de ce sautillement.
        carried = wet or (self.column() in self.water and self.position[1] < self.surface + CARRY
                          and not self.on_ground)
        if "jump" in self.keys:
            if wet:
                v[1] += 0.04
            elif self.on_ground:
                v[1] = 0.42
        push, angle = self.body.thrust(self), math.radians(self.heading)
        v[0] -= math.sin(angle) * push
        v[2] += math.cos(angle) * push
        if carried:  # un corps qui flotte finit par suivre le courant (frottement 0,8 par pas)
            v[0] += self.current[0] * TICK * 0.2
            v[2] += self.current[1] * TICK * 0.2
        self._move()
        drag = 0.8 if carried else 0.546 if self.on_ground else 0.91
        fall = v[1] * 0.8 - 0.005 if wet else (v[1] - 0.08) * 0.98
        self.velocity = [v[0] * drag, fall, v[2] * drag]
        x, y, z = self.position
        if wet and self.blocked and self._free(x + v[0], y + 0.6 + v[1], z + v[2]):
            self.velocity[1] = 0.3
        self._breathe()

    def _move(self):
        p, v = self.position, self.velocity
        self.on_ground = self.blocked = False
        if self.collides(p[0], p[1] + v[1], p[2]):
            if v[1] <= 0:
                p[1], self.on_ground = float(math.floor(p[1] + v[1] + EPS) + 1), True
            else:
                p[1] = math.floor(p[1] + HEIGHT + v[1]) - HEIGHT
            v[1] = 0.0
        else:
            p[1] += v[1]
        for axis in (0, 2):
            there = list(p)
            there[axis] += v[axis]
            if not self.collides(*there):
                p[axis] = there[axis]
            elif v[axis]:
                p[axis] = (math.floor(there[axis] + HALF) - HALF if v[axis] > 0
                           else math.floor(there[axis] - HALF) + 1 + HALF)
                v[axis], self.blocked = 0.0, True

    def _breathe(self):
        if not self.head_under:
            self.air_ticks = min(FULL_AIR, self.air_ticks + 4)
            return
        self.air_ticks -= 1
        if self.air_ticks <= -20:
            self.air_ticks, self.health = 0, max(0, self.health - 2)

    # -- entrées -------------------------------------------------------------------------------------------------------

    def press(self, *names):
        self.run()
        self.keys |= set(names)

    def release(self, *names):
        self.run()
        self.keys -= set(names) if names else set(self.keys)

    def steer(self, counts):
        self.run()
        self.yaw = (self.yaw + counts * self.gain + 180.0) % 360.0 - 180.0

    def on_input(self, event):
        """Événement d'un bureau simulé : touche (code du profil) ou mouvement relatif de la souris."""
        if event[0] == "key" and event[1] in self.codes:
            (self.press if event[2] else self.release)(self.codes[event[1]])
        elif event[0] == "move":
            self.steer(event[1])

    # -- lectures ------------------------------------------------------------------------------------------------------

    @property
    def air(self):
        """Points d'air affichés. À 0 le jeu ne dessine aucune bulle, comme à l'air plein : l'écran se lit 20."""
        points = math.ceil(self.air_ticks / 15)
        return points if points > 0 else 20

    def read(self):
        self.clock.advance(self.read_seconds)
        self.run()
        self.reads += 1
        at = self.clock()
        if self.blind(at):
            return SwimReading(at)
        return SwimReading(at, tuple(self.position), self.yaw, self.health, self.shown_air(self.air))

    def maps(self, *, margin=3):
        """``(TerrainMap, FluidMap)`` d'un monde entièrement vu, ``hidden`` excepté."""
        terrain, fluids = TerrainMap(), FluidMap(DIMENSION)
        xs, zs = [x for x, _ in self.water], [z for _, z in self.water]
        for x in range(min(xs) - margin, max(xs) + margin + 1):
            for z in range(min(zs) - margin, max(zs) + margin + 1):
                for y in range(self.level - 1, self.level + 5):
                    cell, wet = (x, y, z), (x, z) in self.water and y <= self.level
                    if cell in self.blocks or not wet and y <= self.level:
                        terrain.placed(cell, STONE, 1.0)
                        continue
                    terrain.cleared(cell, 1.0)
                    fluids.observe(cell, WATER_ID if wet else EMPTY_FLUID, 1.0)
        return terrain, fluids
