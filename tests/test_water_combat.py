"""Décisions pures du combat dans l'eau (``minecraftia.water_combat``, tâche D2) : ni capture, ni entrée."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.survival import NEVER_ATTACK
from minecraftia.swim import SwimReading
from minecraftia.water_combat import HOSTILE, FightWatch, FleeWatch, entity_refusal, escape_goal

LEVEL, OUT, UNDER = 64, 64.2, 62.0


def reading(at, y=OUT, health=20, air=20):
    return SwimReading(at, (0.5, y, 0.5), 0.0, health, air)


class EntityTests(unittest.TestCase):
    def test_only_known_hostile_creatures(self):
        for entity in ("minecraft:drowned", "minecraft:guardian", "minecraft:elder_guardian"):
            self.assertIsNone(entity_refusal(entity))
        for entity in ("minecraft:dolphin", "minecraft:enderman", "mod:shark", None):
            self.assertEqual(entity_refusal(entity), "not_hostile")
        self.assertFalse(HOSTILE & NEVER_ATTACK)


class WatchTests(unittest.TestCase):
    def watch(self, zone_ok=lambda position: True):
        return FightWatch(0.0, LEVEL, zone_ok=zone_ok, min_health=12)

    def test_air_must_be_proven_and_the_head_out_before_fighting_again(self):
        watch = self.watch()
        self.assertEqual(watch.step(reading(0.1), 0.1), "fight")
        steps = ((0.2, UNDER, 10, "breathe"), (0.3, UNDER, 18, "breathe"), (0.4, OUT, 12, "breathe"),
                 (0.5, OUT, None, "breathe"), (0.6, OUT, 16, "fight"))
        for at, y, air, expected in steps:
            with self.subTest(at):
                self.assertEqual(watch.step(reading(at, y, air=air), at), expected)
        self.assertEqual(watch.breaths, 1)

    def test_a_full_air_is_doubted_after_two_seconds_under_water(self):
        watch = self.watch()
        watch.step(reading(0.1), 0.1)
        self.assertEqual(watch.step(reading(2.0, UNDER), 2.0), "fight")
        self.assertEqual(watch.step(reading(2.2, UNDER), 2.2), "breathe")

    def test_health_low_unknown_or_lost_to_a_target_that_is_not_shown(self):
        self.assertEqual(self.watch().step(reading(0.1, health=11), 0.1), "low_health")
        watch = self.watch()
        self.assertEqual(watch.step(reading(0.1, health=None), 0.1), "hold")
        self.assertEqual(watch.step(reading(1.2, health=None), 1.2), "health_unknown")
        for aimed, expected in ((True, "fight"), (False, "hurt_unseen")):
            watch = self.watch()
            watch.step(reading(0.1), 0.1)
            watch.aimed = aimed
            self.assertEqual(watch.step(reading(0.2, health=17), 0.2), expected)

    def test_readings_lost_old_or_out_of_the_zone(self):
        watch = self.watch()
        self.assertEqual(watch.step(SwimReading(0.1), 0.1), "hold")
        self.assertEqual(watch.step(SwimReading(0.5), 0.5), "unreadable")
        self.assertEqual(self.watch().step(reading(0.1), 0.5), "stale")
        self.assertEqual(self.watch(lambda position: False).step(reading(0.1), 0.1), "out_of_zone")


class FlightTests(unittest.TestCase):
    def test_wounds_do_not_stop_a_flight_but_air_and_time_do(self):
        watch = FleeWatch(0.0, zone_ok=lambda position: True, until=5.0)
        for at, health in ((0.1, 10), (0.2, 6), (0.3, None), (2.0, None)):
            self.assertIsNone(watch.step(reading(at, health=health), at))
        self.assertEqual(watch.step(reading(2.1, air=10), 2.1), "low_air")
        self.assertEqual(watch.step(reading(5.1), 5.1), "time_spent")

    def test_the_way_out_depends_on_the_danger(self):
        banks = ("berge",)
        self.assertEqual([escape_goal(status, banks) for status in ("low_health", "hurt_unseen", "low_air", "gone")],
                         ["bank", "bank", "surface", None])
        self.assertEqual(escape_goal("low_health", ()), "surface")


if __name__ == "__main__":
    unittest.main()
