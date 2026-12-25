"""Décisions pures des eaux difficiles (``rapids``, ``bubbles``, ``ice``) : DIF-01, DIF-02, DIF-03."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import screen_fixtures as fx
from minecraftia.bubbles import CALM, LIFT, LIFTS, PULL, PULLS, UNKNOWN, PushMeter, column_kind
from minecraftia.ice import IceLimits, is_ice, stopping_distance, under_time
from minecraftia.rapids import RapidsLimits, choose_arrival, plan_crossing
from minecraftia.state import Uncertain
from minecraftia.swim import SwimReading, center, compensate
from rapids_sim import ICE, MAGMA, SOUL, RapidsWorld
from water_sim import STONE

RIVER = {(x, z) for x in range(101, 110) for z in range(88, 113)}


class ArrivalTests(unittest.TestCase):
    def setUp(self):
        self.position = (102.5, 64.2, 95.5)
        self.terrain, self.fluids = RapidsWorld(fx.FakeClock(), RIVER, self.position).maps()
        self.goal = (107, 95)
        self.columns = plan_crossing(self.terrain, self.fluids, self.position, self.goal, 64)

    def choose(self, drift, avoid=()):
        return choose_arrival(self.terrain, self.fluids, self.position, self.columns, 64, drift, avoid)

    def test_a_current_that_forbids_the_straight_line_is_crossed_downstream(self):
        drift = (0.0, 2.2)
        self.assertIsNone(compensate((102.5, 95.5), center(self.goal), drift))
        self.assertGreater(self.choose(drift)[1], self.goal[1])
        self.assertLess(self.choose((0.0, -2.2))[1], self.goal[1])

    def test_no_arrival_is_invented_against_a_stronger_current(self):
        self.assertIsNone(self.choose((0.0, 6.0)))
        self.assertIsNone(self.choose((-3.0, 0.0)))
        self.assertIsNone(self.choose((0.0, 0.0), avoid={(104, z) for z in range(80, 120)}))


class BubbleTests(unittest.TestCase):
    def test_the_floor_seen_under_seen_water_names_the_column(self):
        for floor, kind in ((MAGMA, PULLS), (SOUL, LIFTS), (STONE, CALM)):
            terrain, fluids = RapidsWorld(fx.FakeClock(), RIVER, (102.5, 64.2, 95.5),
                                          floors={(105, 100): floor}).maps()
            self.assertEqual(column_kind(terrain, fluids, (105, 100), 64), kind)
            del fluids.cells[(105, 62, 100)]
            self.assertEqual(column_kind(terrain, fluids, (105, 100), 64), UNKNOWN)

    def push(self, speed, keys, *, under=True, seconds=2.0):
        meter, found = PushMeter(), set()
        for tick in range(round(seconds / 0.05)):
            at = tick * 0.05
            found.add(meter.step(SwimReading(at, (0.5, 50 + speed * at, 0.5), 0.0, 20, 20), keys, under))
        return found - {None}

    def test_only_a_speed_the_keys_do_not_explain_is_a_push(self):
        for speed, keys, expected in ((3.5, {"jump"}, set()), (0.3, {"jump"}, {PULL}), (9.0, {"jump"}, {LIFT}),
                                      (-0.5, set(), set()), (-3.5, set(), {PULL}), (5.0, set(), {LIFT}),
                                      (-4.5, {"sneak"}, set()), (1.0, {"sneak"}, {LIFT})):
            with self.subTest(speed=speed, keys=keys):
                self.assertEqual(self.push(speed, keys), expected)

    def test_nothing_is_judged_out_of_the_water_or_too_early(self):
        self.assertEqual(self.push(-10.0, set(), under=False), set())
        self.assertEqual(self.push(-3.5, set(), seconds=0.4), set())


class StoppingTests(unittest.TestCase):
    def test_ice_needs_more_room_than_ground_and_an_unknown_block_the_most(self):
        ground, ice, blue = (stopping_distance(4.31, name) for name in (STONE, ICE, "minecraft:blue_ice"))
        self.assertLess(ground, ice)
        self.assertLess(ice, blue)
        self.assertEqual(stopping_distance(4.31, None), blue)
        self.assertAlmostEqual(ice, 4.31 * (0.25 + 0.05 / (1 - 0.98 * 0.91)) + 0.1)
        self.assertEqual(stopping_distance(0, ICE), 0.0)
        self.assertTrue(is_ice(ICE) and not is_ice(STONE) and not is_ice(None))

    def test_the_distance_covers_a_simulated_slide(self):
        speed, slid = 4.31 * 0.05, 0.0
        while speed > 1e-6:
            slid, speed = slid + speed, speed * 0.98 * 0.91
        self.assertGreater(stopping_distance(4.31, ICE), slid)

    def test_invalid_values_are_refused(self):
        for speed in (-1, float("nan"), float("inf"), None, True):
            with self.subTest(speed), self.assertRaises(Uncertain):
                stopping_distance(speed, ICE)
        for limits in (IceLimits, RapidsLimits):
            with self.assertRaises(Uncertain):
                limits(**{next(iter(vars(limits()))): 0})

    def test_the_way_back_is_counted(self):
        self.assertAlmostEqual(under_time(3.0) - under_time(0.0), 2 * 3.0 / IceLimits().speed)


if __name__ == "__main__":
    unittest.main()
