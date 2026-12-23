"""Plongée (EAU-05) : décisions pures de ``minecraftia.dive``, sur les cartes d'une eau simulée."""

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from dive_sim import DiveWorld
from minecraftia.air_watch import AirWatch
from minecraftia.dive import (
    REACHED,
    DiveLimits,
    DiveMonitor,
    ascent_refusal,
    body_columns,
    plan_dive,
    swept_refusal,
)
from minecraftia.state import Uncertain
from minecraftia.swim import SafetyWatch, SwimReading, SwimRefused
from screen_fixtures import FakeClock
from water_sim import STONE

LEVEL = 64
POND = {(x, z) for x in range(9) for z in range(3)}
OVER = (4.5, 64.2, 1.5)
LAVA, MAGMA = "minecraft:lava", "minecraft:magma_block"


class MapCase(unittest.TestCase):
    def setUp(self):
        self.terrain, self.fluids = DiveWorld(FakeClock(), POND, OVER, depth=10).maps()


class PlanTests(MapCase):
    def code(self, to, seconds=8, **options):
        with self.assertRaises(SwimRefused) as caught:
            plan_dive(self.terrain, self.fluids, to, LEVEL, seconds, **options)
        return caught.exception.code

    def test_a_seen_open_column_is_planned_within_the_budget(self):
        plan = plan_dive(self.terrain, self.fluids, (4, 58, 1), LEVEL, 8)
        self.assertEqual((plan.to, plan.level, plan.column), ((4, 58, 1), LEVEL, (4, 1)))
        self.assertAlmostEqual(plan.seconds, 7.63, delta=0.02)  # 3,44 s d'aller, 2,68 s de remontée, 1,5 s de réserve

    def test_the_way_down_and_up_must_fit(self):
        self.assertEqual(self.code((4, 57, 1)), "dive_too_long")
        self.assertEqual(self.code((4, 58, 1), 7), "dive_too_long")
        self.assertEqual(self.code((4, 63, 1), 1), "dive_too_long")
        self.assertLessEqual(plan_dive(self.terrain, self.fluids, (4, 57, 1), LEVEL, 10).seconds, 10)

    def test_a_rise_longer_than_the_bounded_one_is_refused(self):
        self.assertEqual(self.code((4, 57, 1), 60, limits=DiveLimits(rise_speed=1.0)), "dive_too_long")

    def test_the_cell_must_be_seen_water_under_the_surface(self):
        self.assertEqual(self.code((4, 64, 1)), "target_at_surface")
        self.assertEqual(self.code((4, 65, 1)), "unseen_water")
        self.assertEqual(self.code((4, 54, 1)), "unseen_water")

    def test_an_unknown_covered_or_dangerous_way_up_is_refused(self):
        cases = (("ascent_unknown", lambda: self.fluids.cells.pop((4, 61, 1))),
                 ("ascent_unknown", lambda: self.fluids.cells.pop((4, 65, 1))),
                 ("ascent_covered", lambda: self.terrain.placed((4, 61, 1), STONE, 2.0)),
                 ("ascent_covered", lambda: self.terrain.placed((4, 65, 1), STONE, 2.0)),
                 ("ascent_covered", lambda: self.terrain.placed((4, 66, 1), STONE, 2.0)),
                 ("hazard_on_path", lambda: self.fluids.observe((5, 60, 1), LAVA, 2.0)),
                 ("hazard_on_path", lambda: self.terrain.placed((4, 58, 1), MAGMA, 2.0)))
        for number, (code, change) in enumerate(cases):
            with self.subTest(number=number, code=code):
                self.setUp()
                change()
                self.assertEqual(self.code((4, 59, 1)), code)

    def test_a_bound_must_be_a_positive_finite_number(self):
        for value in (0, -1.0, math.inf, True, None):
            with self.subTest(value), self.assertRaises(Uncertain):
                DiveLimits(reserve=value)


class AscentTests(MapCase):
    def test_every_column_the_body_touches_counts(self):
        self.assertEqual(body_columns((4.5, 60.0, 1.5)), {(4, 1)})
        self.assertEqual(body_columns((4.8, 60.0, 1.5)), {(4, 1), (5, 1)})
        del self.fluids.cells[(5, 61, 1)]
        for x, expected in ((4.5, None), (4.8, "ascent_unknown")):
            self.assertEqual(ascent_refusal(self.terrain, self.fluids, body_columns((x, 60.0, 1.5)), 60, LEVEL),
                             expected)

    def test_a_drift_is_followed_for_the_whole_dive(self):
        del self.fluids.cells[(6, 61, 1)]
        for drift, expected in (((0.0, 0.0), None), ((0.1, 0.0), None), ((0.3, 0.0), "ascent_unknown"),
                                ((-0.3, 0.0), None)):
            with self.subTest(drift):
                self.assertEqual(swept_refusal(self.terrain, self.fluids, OVER, drift, 6.0, 60, LEVEL), expected)


class MonitorTests(MapCase):
    """Descente vers ``(4, 58, 1)`` : une seule lecture suffit à chaque motif."""

    def monitor(self, out_at=0.0, clear=lambda position, low: None):
        plan = plan_dive(self.terrain, self.fluids, (4, 58, 1), LEVEL, 8)
        safety = SafetyWatch(0.0, zone_ok=lambda position: True, min_health=12)
        safety.health = 20
        return DiveMonitor(plan, safety, AirWatch(out_at), clear)

    def step(self, y=61.0, at=1.0, *, x=4.5, health=20, air=18, monitor=None):
        reading = SwimReading(at, (x, y, 1.5), 0.0, health, air)
        return (monitor or self.monitor()).step(reading, at)

    def test_a_healthy_descent_continues_then_reaches_the_cell(self):
        self.assertIsNone(self.step())
        self.assertEqual(self.step(58.9), REACHED)

    def test_the_first_unread_position_or_air_ends_it(self):
        self.assertEqual(self.monitor().step(SwimReading(0.1), 0.1), "unreadable")
        self.assertEqual(self.step(air=None), "air_unknown")

    def test_full_air_is_not_believed_after_two_seconds_under(self):
        self.assertIsNone(self.step(at=1.9, air=20))
        self.assertEqual(self.step(at=2.1, air=20), "air_unknown")

    def test_low_air_damage_and_low_health(self):
        self.assertIsNone(self.step(air=11))
        self.assertEqual(self.step(air=10), "low_air")
        self.assertEqual(self.step(health=19), "damage")

    def test_the_time_left_must_always_allow_the_rise(self):
        # Depuis 61 : 1,18 s de remontée et 1,5 s de réserve.
        self.assertIsNone(self.step(at=5.2))
        self.assertEqual(self.step(at=5.4), "dive_timeout")
        self.assertEqual(self.step(at=5.2, monitor=self.monitor(out_at=-1.0)), "dive_timeout")

    def test_passing_below_or_beside_the_cell_is_not_reaching_it(self):
        self.assertEqual(self.step(57.9), "target_missed")
        self.assertEqual(self.step(58.5, x=5.5), "target_missed")

    def test_a_way_up_that_closes_ends_it(self):
        self.assertEqual(self.step(monitor=self.monitor(clear=lambda position, low: "ascent_covered")),
                         "ascent_covered")

    def test_a_descent_that_does_not_progress_ends_it(self):
        monitor, seen = self.monitor(), []
        for i in range(1, 30):
            seen.append(self.step(61.0 - i * 0.01, i / 10, monitor=monitor))
            if seen[-1] is not None:
                break
        self.assertEqual(seen[-1], "path_blocked")
        self.assertLess(len(seen), 18)


if __name__ == "__main__":
    unittest.main()
