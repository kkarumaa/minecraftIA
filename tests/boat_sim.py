"""Bateau dans l'eau simulée (tâche A5) : ``WaterWorld`` plus des bateaux qui flottent, glissent et dérivent, avec leur
propre cap (``SimBoat.yaw``), distinct du regard du joueur (``world.yaw``). Le bateau est une entité à part : le joueur
peut être à terre, dans l'eau, assis ou debout dessus.

Constantes écrites **de mémoire** d'après le jeu vanilla, toutes **À QUALIFIER** : ce simulateur éprouve les règles et
les gardes, il ne mesure rien.
"""

import math
from dataclasses import replace

from minecraftia.block_place import Held, ray_hit
from minecraftia.boat import RAFT, BoatSight, boat_kind
from minecraftia.terrain import direction, traversed
from water_sim import EYE, TICK, WaterWorld

HALF_WIDTH, HEIGHT = 1.375 / 2, 0.5625
FLOAT = 8 / 9 - 0.65 * HEIGHT  # hauteur d'équilibre au-dessus du bas de la case d'eau
SEATS = {False: HEIGHT / 3 - 0.6, True: HEIGHT * 8 / 9 - 0.6}  # pieds du joueur au-dessus du bas du bateau ; radeau
REACH = 4.5
DISMOUNT = 1.272
MAX_TURN = 105.0  # degrés entre le regard d'un passager et le cap du bateau
PICKUP = 1.4  # blocs, à plat, entre le joueur et un objet ramassé
SNEAK_DROP = 0.35  # blocs perdus par les yeux d'un joueur accroupi


class SimBoat:
    def __init__(self, x, y, z, entity="minecraft:boat", *, raft=False, yaw=0.0, item="minecraft:oak_boat",
                 chest=None):
        # C4 : ``item`` : objet rendu quand il casse ; ``chest`` : ses 27 cases, ``None`` sans coffre.
        self.item, self.chest = item, None if chest is None else [*chest, *(None,) * (27 - len(chest))]
        self.position, self.velocity = [x, y, z], [0.0, 0.0, 0.0]
        self.entity, self.raft, self.yaw, self.turn = entity, raft, yaw, 0.0
        self.damage = 0.0  # A6 : un coup de poing ajoute 10, le bateau en perd 1 par pas, il casse au-delà de 40

    @property
    def top(self):
        return self.position[1] + HEIGHT

    @property
    def seat(self):
        return self.position[1] + SEATS[self.raft]

    def box(self, x=None, z=None):
        x, z = self.position[0] if x is None else x, self.position[2] if z is None else z
        return x - HALF_WIDTH, self.position[1], z - HALF_WIDTH, x + HALF_WIDTH, self.top, z + HALF_WIDTH

    def tick(self, world, keys):
        """Un pas de 1/20 s : poussée selon le **cap**, flottaison, frottement de l'eau (élan gardé), courant."""
        v = self.velocity
        self.turn += ("right" in keys) - ("left" in keys)
        self.yaw += self.turn
        self.turn *= 0.9
        push, angle = 0.04 if "forward" in keys else 0.0, math.radians(self.yaw)
        v[0] = (v[0] - math.sin(angle) * push) * 0.9 + world.current[0] * TICK * 0.1
        v[2] = (v[2] + math.cos(angle) * push) * 0.9 + world.current[1] * TICK * 0.1
        depth = max(0.0, world.surface - self.position[1]) / HEIGHT
        v[1] = (v[1] - 0.04 + depth * 0.04 / 0.65) * 0.75
        self.position[1] += v[1]
        for axis in (0, 2):
            there = list(self.position)
            there[axis] += v[axis]
            if world.blocks_box(self.box(there[0], there[2])):
                v[axis] = 0.0  # échoué contre une berge
            else:
                self.position[axis] = there[axis]


class BoatWorld(WaterWorld):
    """``boats`` : entités présentes ; ``held`` : objet tenu et quantité ; ``entity`` : entité que pose l'objet.

    Anomalies : ``place`` (``nothing``, ``entity_only`` : quantité inchangée, ``count_only`` : aucune entité) ;
    ``boards`` faux : monter ne fait rien ; ``dismount`` : ``vanilla``, ``water`` (à l'eau, à côté) ou ``none``."""

    def __init__(self, *args, boats=(), held=("minecraft:oak_boat", 1), entity="minecraft:boat", place="normal",
                 boards=True, dismount="vanilla", **options):
        super().__init__(*args, **options)
        self.boats, self.held, self.entity = list(boats), held, entity
        self.place, self.boards, self.dismount = place, boards, dismount
        self.pitch, self.riding, self.stood, self.uses = 0.0, None, None, 0
        self.entity_read = self.fluid_read = True
        self.interactive = False
        self.drops, self.strikes, self.unbreakable = [], [], False  # A6 : objets tombés, entités frappées
        # C4 : bateau dont le coffre est ouvert ; ``opens`` faux : le clic accroupi ne fait rien ; contenus répandus.
        self.menu, self.opens, self.spilled = None, True, []

    # -- physique ------------------------------------------------------------------------------------------------------

    def blocks_box(self, box):
        return any(self.solid(x, y, z) for x in range(math.floor(box[0]), math.floor(box[3]) + 1)
                   for y in range(math.floor(box[1]), math.floor(box[4]) + 1)
                   for z in range(math.floor(box[2]), math.floor(box[5]) + 1))

    def _tick(self):
        for boat in self.boats:
            boat.tick(self, self.keys if boat is self.riding else ())
            boat.damage = max(0.0, boat.damage - 1.0)
        for drop in list(self.drops):  # objet ramassé à un bloc du joueur, dans la case tenue si elle est vide
            if (math.dist(drop[0][::2], self.position[::2]) <= PICKUP and abs(drop[0][1] - self.position[1]) <= 1.5
                    and self.held[0] is None):
                self.drops.remove(drop)
                self.held = (drop[1], 1)
        if self.riding is not None and "sneak" in self.keys and self.dismount != "none":
            self._leave_seat()
        carrier = self.riding or self.stood
        if carrier is None:
            super()._tick()
            return
        x, _, z = carrier.position
        self.position = [x, carrier.seat if self.riding is not None else carrier.top, z]
        self.velocity, self.on_ground = [0.0, 0.0, 0.0], self.riding is None

    def _leave_seat(self):
        """Descente vanilla : dans le sens du **regard**, sur un bloc plein, sinon debout sur le bateau."""
        boat, self.riding, self.velocity = self.riding, None, [0.0, 0.0, 0.0]
        x, _, z = boat.position
        if self.dismount == "water":
            self.position = [x, self.surface - 0.6, z + 1.1]
            return
        angle = math.radians(self.yaw)
        dx, dz = -math.sin(angle), math.cos(angle)
        scale = DISMOUNT / max(abs(dx), abs(dz))
        x, z, y = x + dx * scale, z + dz * scale, math.floor(boat.top)
        if self.solid(math.floor(x), y - 1, math.floor(z)) and not self.collides(x, float(y), z):
            self.position = [x, float(y), z]
        else:
            self.stood = boat

    # -- regard --------------------------------------------------------------------------------------------------------

    def eye(self):
        lowered = SNEAK_DROP if "sneak" in self.keys and self.riding is None else 0.0
        return self.position[0], self.position[1] + EYE - lowered, self.position[2]

    def press(self, *names):
        if "escape" in names:
            self.menu = None
        super().press(*names)

    def aimed(self):
        """Bateau visé, à portée, ou ``None`` ; jamais celui où le joueur est assis."""
        found = []
        for boat in self.boats:
            hit = None if boat is self.riding else ray_hit(self.eye(), self.yaw, self.pitch, (0, 0, 0), (boat.box(),))
            if hit is not None and math.dist(self.eye(), hit[1]) <= REACH:
                found.append((math.dist(self.eye(), hit[1]), boat))
        return min(found, key=lambda entry: entry[0])[1] if found else None

    def fluid_hit(self):
        """``(case, point)`` de l'eau que le regard rencontre avant tout bloc, ou ``None``."""
        eye, ray = self.eye(), direction(self.yaw, self.pitch)
        if ray[1] >= 0 or eye[1] <= self.surface:
            return None
        length = (eye[1] - self.surface) / -ray[1]
        if any(self.solid(*cell) for cell, _ in traversed(eye, ray, length)):
            return None
        point = tuple(e + d * length for e, d in zip(eye, ray, strict=True))
        cell = tuple(math.floor(c) for c in point)
        return (cell, point) if (cell[0], cell[2]) in self.water else None

    # -- entrées -------------------------------------------------------------------------------------------------------

    def on_input(self, event):
        if event[0] == "button" and event[1] in self.codes:
            name = self.codes[event[1]]
            if not event[2]:
                self.release(name)
                return
            self.press(name)
            if name == "use":
                self._use()
            elif name == "attack":
                self._strike()
            return
        super().on_input(event)
        if event[0] == "move":
            self.pitch += event[2] * self.gain

    def steer(self, counts):
        super().steer(counts)
        if self.riding is not None:
            gap = (self.yaw - self.riding.yaw + 180.0) % 360.0 - 180.0
            wanted = self.riding.yaw + max(-MAX_TURN, min(MAX_TURN, gap))
            self.yaw = (wanted + 180.0) % 360.0 - 180.0

    def _use(self):
        self.uses += 1
        boat = self.aimed()
        if boat is not None and boat.chest is not None and "sneak" in self.keys:  # C4 : accroupi, il s'ouvre
            self.menu = boat if self.opens else None
            return
        if boat is not None:
            if self.boards and self.riding is None:
                self.riding, self.stood = boat, None
            return
        (item, count), hit = self.held, self.fluid_hit()
        if boat_kind(item) is None or hit is None or self.place == "nothing":
            return
        new = SimBoat(*hit[1], self.entity, raft=boat_kind(item) == RAFT, yaw=self.yaw, item=item,
                      chest=() if "chest" in item else None)
        if self.blocks_box(new.box()):
            return
        if self.place != "count_only":
            self.boats.append(new)
        if self.place != "entity_only":
            self.held = (item, count - 1) if count > 1 else (None, 0)

    def _strike(self):
        boat = self.aimed()
        self.strikes.append(boat)
        if boat is None or self.unbreakable:
            return
        boat.damage += 10.0
        if boat.damage > 40.0:
            self.boats.remove(boat)
            self.spilled += [stack for stack in boat.chest or () if stack is not None]
            self.drops.append((tuple(boat.position), boat.item))

    # -- lectures ------------------------------------------------------------------------------------------------------

    def read(self):
        found = super().read()
        return replace(found, pitch=self.pitch) if found.usable else found

    def sight(self):
        """Lecture complète à cet instant, sans avancer l'horloge."""
        at = self.clock()
        if self.blind(at):
            return BoatSight(at)
        boat, hit = self.aimed(), self.fluid_hit()
        return BoatSight(at, True, tuple(self.position), self.entity_read,
                         boat.entity if boat is not None and self.entity_read else None,
                         hit[0] if hit is not None and self.fluid_read else None, self.interactive,
                         Held(*self.held, 0), (tuple(self.held), *((None, 0),) * 8))

    def scan(self, since=0.0):
        self.clock.advance(2 * self.read_seconds)
        self.run()
        return self.sight()
