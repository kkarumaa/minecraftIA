"""Créatures dans l'eau simulée (tâche D2) : ``WaterWorld`` plus un regard à deux axes, des coups et la barre rapide.
Une créature est placée par sa direction depuis le joueur et sa portée : F3 ne montre qu'une entité à portée de coup.
Ce simulateur éprouve les règles et les gardes ; il ne mesure rien et ne vaut jamais un essai dans Minecraft."""

import math
from dataclasses import dataclass, replace
from types import SimpleNamespace

from minecraftia.hotbar import HotbarReading, HotbarSlot
from minecraftia.screen_observation import Field, Interface, Quality, Source
from test_screen_swim import WaterObserver
from water_sim import WaterWorld

AIM = 5.0  # degrés : écart de regard où la créature est visée
TALL = 20.0  # degrés : même écart en hauteur, créature de 1,5 à 2 blocs de haut à deux blocs


@dataclass
class Creature:
    entity: str
    yaw: float = 0.0
    pitch: float = 0.0
    hp: int = 2  # coups avant de disparaître
    reach: bool = True


class FightWorld(WaterWorld):
    """``strikes`` : un relevé par appui de ``key.attack``. ``on_strike(monde)`` : effet d'un coup."""

    def __init__(self, *args, attack, hotbar, creatures=(), slots=None, **options):
        super().__init__(*args, **options)
        self.attack, self.hotbar, self.creatures = attack, hotbar, list(creatures)
        self.slots, self.selected, self.hotbar_works = list(slots or [None] * 9), 0, True
        self.pitch, self.strikes, self.on_strike, self.full_at = 0.0, [], None, None
        self.struck_from = None  # hauteur du joueur à son dernier coup porté

    def seen(self):
        """Entité visée. Une créature frappée reste à sa hauteur : un nageur qui monte la voit plus bas."""
        height = self.position[1] if self.struck_from is None else self.struck_from
        lower = math.degrees(math.atan2(self.position[1] - height, 2.0))
        for creature in self.creatures:
            gap = (creature.yaw - self.yaw + 180.0) % 360.0 - 180.0
            near = abs(gap) < AIM and abs(creature.pitch + lower - self.pitch) < TALL
            if creature.hp > 0 and creature.reach and near:
                return creature
        return None

    def on_input(self, event):
        if event[0] == "move":
            self.steer(event[1])
            self.pitch = max(-90.0, min(90.0, self.pitch + event[2] * self.gain))
        elif event[1] == self.attack:
            if event[2]:
                self._strike()
        elif event[1] in self.hotbar:
            if event[2] and self.hotbar_works:
                self.selected = self.hotbar[event[1]]
        else:
            super().on_input(event)

    def _strike(self):
        self.run()
        target = self.seen()
        self.strikes.append(SimpleNamespace(
            at=self.clock(), entity=None if target is None else target.entity, head_under=self.head_under, air=self.air,
            held=self.slots[self.selected], sight_age=self.clock() - self.full_at))
        if target is not None:
            target.hp, self.struck_from = target.hp - 1, self.position[1]
        if self.on_strike is not None:
            self.on_strike(self)

    def read(self):
        reading = super().read()
        return replace(reading, pitch=self.pitch) if reading.usable else reading


class FightObserver(WaterObserver):
    """Lectures complètes : entité visée, barre rapide, santé et air. ``broken`` : erreur levée par la prochaine lecture
    du combat ; ``entity_known`` faux : ligne d'entité illisible."""

    full_seconds = 0.16

    def __init__(self, world, profile, clock):
        super().__init__(world, profile, clock)
        self.entity_known, self.broken = True, None

    def _field(self, value):
        return Field.valid(value, Source.SCREEN, 1.0, self.clock())

    def _fill(self):
        at, world = self.clock(), self.world
        world.full_at = at
        vitals = {"health": world.health, "food": 20, "air": world.shown_air(world.air)}
        target = world.seen()
        entity = (self._field(None if target is None else target.entity) if self.entity_known
                  else Field.unknown(Quality.UNREADABLE, at))
        slots = tuple(HotbarSlot(index, self._field(item), self._field(None if item is None else 1))
                      for index, item in enumerate(world.slots))
        hotbar = HotbarReading(self._field(world.selected), slots, self._field(world.slots[world.selected]))
        self.last_read = SimpleNamespace(
            f3=SimpleNamespace(target_entity=entity, problems=()), hotbar=hotbar, hud=hotbar, problems=(),
            observation=SimpleNamespace(
                interface=SimpleNamespace(ok=True, value=Interface.WORLD), seq=self.tick, captured_at=at,
                to_engine=lambda now=None, max_age=None: SimpleNamespace(metadata={"vitals": vitals})))
        return vitals

    def observe(self):
        state = super().observe()
        return replace(state, metadata={**state.metadata, "vitals": self._fill()})

    def observe_report(self, park=None, *, not_before=0.0):
        if self.broken is not None:
            raise self.broken
        self.clock.advance(self.full_seconds)
        self.world.run()
        self.tick += 1
        self._fill()
        return self.last_read
