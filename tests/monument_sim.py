"""Monument simulé (tâche D5) : une berge, un puits de deux blocs, une galerie noyée sous un plafond, et des blocs de
monument au bout. Physique de ``cave_sim``, écrite **de mémoire** : ce simulateur éprouve les règles, il ne mesure
rien."""

from collections import Counter
from dataclasses import replace
from types import SimpleNamespace

from minecraftia.screen_observation import Field, Quality, Source
from minecraftia.screen_track import TrackReading
from minecraftia.terrain import direction, traversed
from test_screen_breath_trip import BreathWorld
from water_fight_sim import AIM, FightObserver
from water_sim import EYE, STONE, TICK

PRISMARINE, BRICKS = "minecraft:prismarine", "minecraft:prismarine_bricks"
PICKAXE = "minecraft:diamond_pickaxe"
ENTRY, STAND = (99, 65, 100), (103, 63, 100)
TOP, LOW = (104, 64, 100), (104, 63, 100)  # contre la place, à la hauteur de la tête et des pieds
RUIN = {TOP: PRISMARINE, LOW: PRISMARINE, (103, 62, 100): PRISMARINE, (102, 62, 100): PRISMARINE,
        (103, 65, 100): BRICKS, (102, 65, 100): BRICKS}


def site():
    """``(eau, air)`` : galerie de x = 100 à 103 ; l'air est au-dessus de la berge et du puits seulement."""
    wet = {(x, y, 100) for x in range(100, 104) for y in (63, 64)}
    return wet, {(x, y, 100) for x in range(97, 101) for y in range(65, 69)}


def chart(world):
    """Cartes d'un site entièrement vu, blocs du monument nommés."""
    terrain, fluids = world.maps()
    for cell, name in RUIN.items():
        terrain.placed(cell, name, 1.0)
    return terrain, fluids


class MonumentWorld(BreathWorld):
    """``break_after`` : s d'appui pour casser un bloc de ``ruin`` ; ``picked`` faux : l'objet n'est jamais ramassé ;
    ``on_press`` et ``on_strike`` : effets d'un appui sur « Attaquer »."""

    def __init__(self, clock, position, *, codes, attack, creatures=(), break_after=1.0, **options):
        self.attack, self.creatures, self.break_after = attack, list(creatures), break_after
        self.ruin, self.gained, self.picked = dict(RUIN), Counter(), True
        self.slots, self.selected, self.full_at = [PICKAXE] + [None] * 8, 0, None
        self.pitch, self.attacking, self.digging, self.progress = 0.0, False, None, 0.0
        self.strikes, self.on_strike, self.on_press = [], None, None
        super().__init__(clock, *site(), position, codes=codes, **options)

    def seen(self):
        for creature in self.creatures:
            gap = (creature.yaw - self.yaw + 180.0) % 360.0 - 180.0
            if creature.hp > 0 and creature.reach and abs(gap) < AIM and abs(creature.pitch - self.pitch) < AIM:
                return creature
        return None

    def aimed(self):
        x, y, z = self.position
        return next((cell for cell, _ in traversed((x, y + EYE, z), direction(self.yaw, self.pitch), 6.0)
                     if self.solid(*cell)), None)

    def on_input(self, event):
        if event[0] == "move":
            self.steer(event[1])
            self.pitch = max(-90.0, min(90.0, self.pitch + event[2] * self.gain))
        elif event[1] == self.attack:
            self.run()
            self.attacking = event[2]
            if event[2]:
                self._press()
        else:
            super().on_input(event)

    def _press(self):
        target, self.progress = self.seen(), 0.0
        if target is not None:
            self.strikes.append(SimpleNamespace(at=self.clock(), entity=target.entity, head_under=self.head_under))
            target.hp -= 1
            if self.on_strike is not None:
                self.on_strike(self)
        elif self.on_press is not None:
            self.on_press(self)

    def _tick(self):
        super()._tick()
        cell = self.aimed() if self.attacking and self.seen() is None else None
        if cell not in self.ruin:
            return
        self.progress = self.progress + TICK if cell == self.digging else TICK
        self.digging = cell
        if self.progress >= self.break_after:
            name = self.ruin.pop(cell)
            self.wet.add(cell)
            self.gained[name] += self.picked

    def read(self):
        reading = super().read()
        return replace(reading, pitch=self.pitch) if reading.usable else reading


class SiteObserver(FightObserver):
    """Lectures complètes, bloc visé et angles compris."""

    def sleep(self, seconds):
        self.clock.advance(seconds)
        self.world.run()

    def _fill(self):
        vitals, world, f3 = super()._fill(), self.world, self.last_read.f3
        f3.position, f3.yaw = self._field(tuple(world.position)), self._field(world.yaw)
        f3.pitch, f3.target_block = self._field(world.pitch), self._field(world.aimed())
        return vitals


class SiteTracker:
    """Lecture réduite de F3 : bloc visé et son identifiant."""

    def __init__(self, world):
        self.world, self.layout, self.seq = world, None, 0

    def read(self):
        world = self.world
        world.clock.advance(0.02)
        world.run()
        self.seq += 1
        at, cell = world.clock(), world.aimed()

        def ok(value):
            return Field.valid(value, Source.SCREEN, 1.0, at)
        unknown = Field.unknown(Quality.UNREADABLE, at)
        return TrackReading(ok(tuple(world.position)), ok(world.yaw), ok(world.pitch), ok(cell), unknown,
                            unknown if cell is None else ok(world.ruin.get(cell, STONE)), at, self.seq)
