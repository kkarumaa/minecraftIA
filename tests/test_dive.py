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
    return_time,
    swept_refusal,
)
from minecraftia.state import Uncertain
from minecraftia.swim import SafetyWatch, SwimLimits, SwimReading, SwimRefused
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
        plan = plan_dive(self.terrain, self.fluids, (4, 59, 1), LEVEL, 8)
        self.assertEqual((plan.to, plan.level, plan.column), ((4, 59, 1), LEVEL, (4, 1)))
        self.assertAlmostEqual(plan.seconds, 7.18, delta=0.01)  # 2,94 s d'aller, 4,23 s gardées pour le retour

    def test_the_way_down_and_up_must_fit(self):
        self.assertEqual(self.code((4, 58, 1)), "dive_too_long")
        self.assertEqual(self.code((4, 59, 1), 7), "dive_too_long")
        self.assertEqual(self.code((4, 63, 1), 1), "dive_too_long")
        self.assertLessEqual(plan_dive(self.terrain, self.fluids, (4, 58, 1), LEVEL, 10).seconds, 10)

    def test_a_rise_longer_than_the_bounded_one_is_refused(self):
        self.assertEqual(self.code((4, 57, 1), 60), "dive_too_long")  # 4,48 s pour une remontée bornée à 4 s
        self.assertEqual(self.code((4, 59, 1), 60, limits=DiveLimits(rise_speed=1.0)), "dive_too_long")

    def test_the_cell_must_be_seen_water_under_the_surface(self):
        self.assertEqual(self.code((4, 64, 1)), "target_at_surface")
        self.assertEqual(self.code((4, 65, 1)), "unseen_water")
        self.assertEqual(self.code((4, 54, 1)), "unseen_water")

    def deduce(self, *cells):
        for cell in cells:
            self.fluids.cells.pop(cell, None)
            self.assertTrue(self.fluids._deduce(cell, 2.0))

    def test_the_water_under_a_seen_surface_may_be_only_deduced(self):
        cells = [(4, y, 1) for y in range(59, 64)]
        self.deduce(*cells)
        self.assertEqual(plan_dive(self.terrain, self.fluids, (4, 59, 1), LEVEL, 8).to, (4, 59, 1))
        self.assertEqual(ascent_refusal(self.terrain, self.fluids, {(4, 1)}, 59, LEVEL), "ascent_unknown")  # autres
        self.terrain.placed((4, 61, 1), STONE, 2.0)
        self.assertEqual(self.code((4, 59, 1)), "ascent_covered")

    def test_the_surface_itself_must_be_seen(self):
        self.deduce((4, LEVEL, 1))
        self.assertEqual(self.code((4, 59, 1)), "ascent_unknown")

    def test_a_deep_bottom_that_pulls_is_refused(self):
        self.deduce(*[(4, y, 1) for y in range(57, 64)])
        self.terrain.placed((4, 56, 1), MAGMA, 2.0)
        self.assertEqual(self.code((4, 60, 1)), "hazard_on_path")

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
        # Toutes les bornes de la plongée, puis celles de la nage qui entrent dans le temps de retour.
        bounds = [(DiveLimits, name) for name in vars(DiveLimits())]
        bounds += [(SwimLimits, name) for name in ("max_age", "settle", "head_margin", "rise_seconds")]
        terms = {"sink_speed", "rise_speed", "release_seconds", "release_wait", "turn_depth"}
        self.assertLessEqual(terms, {name for _, name in bounds})
        for limits, name in bounds:
            for value in (0, -1.0, math.inf, True, None):
                with self.subTest(name=name, value=value), self.assertRaises(Uncertain):
                    limits(**{name: value})


class ReserveTests(MapCase):
    """Temps gardé pour ressortir la tête : un seul calcul, dont chaque terme compte."""

    def test_the_time_kept_is_the_sum_of_its_worst_terms(self):
        lost = 2.0 * 0.25 + 1.1  # descendu pendant une lecture, puis perdu à inverser l'élan
        climb = (LEVEL + 8 / 9 + 0.1 - 1.62 - 61.0 + lost) / 2.0
        self.assertAlmostEqual(return_time(61.0, LEVEL), 0.25 + 0.5 + climb + 0.25 + 0.25)

    def test_every_delay_lengthens_it(self):
        known = return_time(61.0, LEVEL)
        for limits, swim, more in ((DiveLimits(release_seconds=1.0), SwimLimits(), 0.5),
                                   (DiveLimits(turn_depth=2.1), SwimLimits(), 0.5),
                                   (DiveLimits(), SwimLimits(max_age=0.35), 0.4),
                                   (DiveLimits(), SwimLimits(head_margin=0.3), 0.1)):
            with self.subTest(more=more):
                self.assertAlmostEqual(return_time(61.0, LEVEL, limits, swim), known + more)
        self.assertAlmostEqual(return_time(61.0, LEVEL, DiveLimits(), SwimLimits(settle=9.0)), 0.75 + 9.0 + 0.25)
        # Lectures plus rapprochées que la preuve : c'est ``HEAD_PROOF`` (0,1 s) qui compte.
        climb = (LEVEL + 8 / 9 + 0.1 - 1.62 - 61.0 + 2.0 * 0.05 + 1.1) / 2.0
        self.assertAlmostEqual(return_time(61.0, LEVEL, DiveLimits(), SwimLimits(max_age=0.05)),
                               0.05 + 0.5 + climb + 0.05 + 0.1)

    def test_the_plan_keeps_exactly_the_time_the_monitor_asks_for(self):
        plan = plan_dive(self.terrain, self.fluids, (4, 59, 1), LEVEL, 8)
        self.assertAlmostEqual(plan.seconds - (LEVEL + 8 / 9 - 59) / 2.0, return_time(59, LEVEL))
        with self.assertRaises(SwimRefused):
            plan_dive(self.terrain, self.fluids, (4, 59, 1), LEVEL, 8, DiveLimits(release_seconds=2.0))

    def test_a_retry_longer_than_the_planned_release_is_refused(self):
        with self.assertRaises(Uncertain):
            DiveLimits(release_seconds=0.05, release_wait=0.05)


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
    """Descente vers ``(4, 59, 1)``, échéance à 8 s : une seule lecture suffit à chaque motif."""

    def monitor(self, deadline=8.0, clear=lambda position, low: None):
        plan = plan_dive(self.terrain, self.fluids, (4, 59, 1), LEVEL, 8)
        safety = SafetyWatch(0.0, zone_ok=lambda position: True, min_health=12)
        safety.health = 20
        return DiveMonitor(plan, deadline, safety, AirWatch(0.0), clear)

    def step(self, y=61.0, at=1.0, *, x=4.5, health=20, air=18, monitor=None):
        reading = SwimReading(at, (x, y, 1.5), 0.0, health, air)
        return (monitor or self.monitor()).step(reading, at)

    def test_a_healthy_descent_continues_then_reaches_the_cell(self):
        self.assertIsNone(self.step())
        self.assertEqual(self.step(59.9), REACHED)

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
        self.assertIsNone(self.step(at=4.7))  # depuis 61 : 3,23 s à garder
        self.assertEqual(self.step(at=4.8), "dive_timeout")
        self.assertEqual(self.step(at=4.7, monitor=self.monitor(deadline=7.0)), "dive_timeout")

    def test_the_deadline_does_not_move_while_the_head_is_still_out(self):
        monitor = self.monitor(deadline=4.0)
        self.assertIsNone(self.step(64.5, 0.5, monitor=monitor))  # tête encore sortie : l'air repart, pas l'échéance
        self.assertEqual(monitor.air.out_at, 0.5)
        self.assertEqual(self.step(61.0, 0.8, monitor=monitor), "dive_timeout")

    def test_passing_below_or_beside_the_cell_is_not_reaching_it(self):
        self.assertEqual(self.step(58.9), "target_missed")
        self.assertEqual(self.step(59.5, x=5.5), "target_missed")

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
