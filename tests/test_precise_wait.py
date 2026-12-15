"""Rythme des lots E8.2 : attente précise, stabilisation du pointeur paramétrable, gardes sans doublon.

Résultats **en simulation** (horloge simulée, bureau simulé, ``user32`` simulé) : aucune fenêtre Minecraft, aucune
entrée envoyée au système, aucun ``SetCursorPos`` réel."""

import math
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime import minecraft_control
from runtime.minecraft_control import POINTER_SETTLE, ControlError, Windows
from runtime.screen_control import InputAborted, InputStopped, ScreenInputs

import screen_fixtures as fx
from minecraftia import crafting_actions as ca
from minecraftia.precise_wait import MAX_SPIN, SHORT_WAIT, SPIN_MARGIN, PreciseWait
from minecraftia.screen_input import (
    LEFT_BUTTON,
    MIN_HOLD,
    InputPlan,
    InputRefused,
    InputStep,
    PlanScope,
    StepKind,
    button_down,
    button_up,
    plan_move_to,
    wait,
)
from test_screen_control import TARGET


class Timeline:
    """Horloge fine simulée. ``tick`` : pas de la minuterie de ``sleep`` (0 : exacte) ; la lecture de l'horloge coûte
    ``read_cost`` s (la boucle d'attente active avance donc et se termine)."""

    def __init__(self, tick=0.0, read_cost=0.0001):
        self.now, self.tick, self.read_cost, self.sleeps = 0.0, tick, read_cost, []

    def __call__(self):
        self.now += self.read_cost
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += math.ceil(seconds / self.tick) * self.tick if self.tick else seconds


class TestPreciseWait(unittest.TestCase):
    def test_a_short_wait_ends_on_time_with_a_bounded_busy_wait(self):
        line = Timeline()
        wait = PreciseWait(line, line.sleep)
        start = line.now
        over = wait(0.010)
        self.assertGreaterEqual(line.now - start, 0.010)
        self.assertLess(over, 0.001)
        self.assertLessEqual(wait.spun, SPIN_MARGIN + 0.0005)  # l'attente active reste dans la marge
        self.assertEqual(len(line.sleeps), 1)  # un seul sommeil grossier, jusqu'à la marge
        self.assertAlmostEqual(line.sleeps[0], 0.010 - SPIN_MARGIN, places=3)

    def test_a_wait_not_longer_than_the_margin_is_only_active(self):
        line = Timeline()
        wait = PreciseWait(line, line.sleep, margin=0.005)
        wait(0.003)
        self.assertEqual(line.sleeps, [])
        self.assertGreaterEqual(line.now, 0.003)

    def test_a_coarse_timer_is_learned_and_the_busy_wait_stays_bounded(self):
        line = Timeline(tick=0.0156)  # sleep arrondi au pas de 15,6 ms
        wait = PreciseWait(line, line.sleep)
        wait(0.030)  # sommeil de 28 ms arrondi à 31,2 ms : dépasse l'échéance
        self.assertEqual(wait.margin, MAX_SPIN)  # marge d'un pas de minuterie, jamais au-delà
        wait.spun = 0.0
        for seconds in (0.040, 0.027, 0.010):
            before = line.now
            over = wait(seconds)
            self.assertGreaterEqual(line.now - before, seconds)
            self.assertLess(over, 0.0005)  # plus de dépassement d'un pas entier
        self.assertLessEqual(wait.spun, 3 * MAX_SPIN + 0.001)

    def test_nothing_waits_for_a_null_negative_or_non_finite_duration(self):
        line = Timeline()
        wait = PreciseWait(line, line.sleep)
        for seconds in (0, -1, math.inf, math.nan, "1", None):
            with self.subTest(seconds=seconds):
                self.assertEqual(wait(seconds), 0.0)
        self.assertEqual((line.sleeps, line.now), ([], 0.0))

    def test_without_busy_wait_the_clock_only_moves_by_sleep(self):
        clock = fx.FakeClock(5.0)
        wait = PreciseWait(clock, clock.advance, active=False)
        wait(0.01)
        self.assertAlmostEqual(clock.now, 5.01)

    def test_invalid_margins_are_refused(self):
        for margin, maximum in ((-1, 0.016), (0.02, 0.016), ("a", 0.016), (0.002, math.inf)):
            with self.subTest(margin=margin), self.assertRaises(ValueError):
                PreciseWait(margin=margin, max_spin=maximum)

    def test_the_real_clock_and_sleep_wait_at_least_the_asked_time(self):
        wait = PreciseWait()
        import time
        start = time.perf_counter()
        wait(0.010)
        self.assertGreaterEqual(time.perf_counter() - start, 0.010)


class FakeUser32:
    """``user32`` simulé de ``Windows.point`` : aucune entrée n'est envoyée ; ``SetCursorPos`` note le point."""

    def __init__(self, log):
        self.log = log

    def GetAsyncKeyState(self, vk):
        return 0

    def IsWindow(self, hwnd):
        return 1

    def GetWindowThreadProcessId(self, hwnd, pointer=None):
        if pointer is not None:
            pointer._obj.value = 4242
        return 1

    def GetForegroundWindow(self):
        self.log.append("guard")  # une garde complète lit le premier plan une fois
        return 1001

    def IsIconic(self, hwnd):
        return 0

    def GetClientRect(self, hwnd, pointer):
        pointer._obj.right, pointer._obj.bottom = 1280, 720
        return 1

    def ClientToScreen(self, hwnd, pointer):
        return 1

    def SetCursorPos(self, x, y):
        self.log.append(("cursor", x, y))
        return 1


@unittest.skipUnless(os.name == "nt", "ctypes Win32")
class TestWindowsPoint(unittest.TestCase):
    def setUp(self):
        self.log, self.waits = [], []
        self.desktop = Windows.__new__(Windows)
        self.desktop.u = FakeUser32(self.log)
        self.target = {"hwnd": 1001, "pid": 4242}
        patch = mock.patch.object(minecraft_control, "STOP_FILE", SimpleNamespace(exists=lambda: False))
        patch.start()
        self.addCleanup(patch.stop)

    def point(self, *args, **options):
        def wait(seconds):
            self.log.append(("wait", seconds))
        return self.desktop.point(self.target, 100, 200, *args, wait=wait, **options)

    def test_the_default_settle_is_fifty_milliseconds_for_every_existing_action(self):
        self.assertEqual(POINTER_SETTLE, 0.05)
        self.assertEqual(self.point(), (100, 200))
        self.assertEqual([e for e in self.log if e != "guard"], [("cursor", 100, 200), ("wait", 0.05)])

    def test_a_batch_value_is_passed_through(self):
        self.point(ca.BATCH_MOVE_SETTLE)
        self.assertEqual([e for e in self.log if e != "guard"], [("cursor", 100, 200), ("wait", ca.BATCH_MOVE_SETTLE)])

    def test_the_default_form_guards_before_and_after_the_move_without_a_third_guard(self):
        self.point()
        self.assertEqual(self.log, ["guard", ("cursor", 100, 200), ("wait", 0.05), "guard"])

    def test_a_caller_that_guards_around_the_move_drops_the_duplicates(self):
        self.point(guard_before=False, guard_after=False)
        self.assertEqual(self.log, [("cursor", 100, 200), ("wait", 0.05)])

    def test_the_guard_after_the_wait_still_detects_a_lost_focus(self):
        self.desktop.u.GetForegroundWindow = lambda: 7  # une autre fenêtre est passée au premier plan
        with self.assertRaises(ControlError):
            self.point()

    def test_a_point_outside_the_client_is_refused_before_any_move(self):
        with self.assertRaises(ValueError):
            self.desktop.point(self.target, 5000, 10, wait=lambda s: None)
        self.assertNotIn(("cursor", 5000, 10), self.log)


class StepCase(unittest.TestCase):
    def build(self, **options):
        self.clock = fx.FakeClock(100.0)
        self.log, self.tripped = [], []
        self.desktop = fx.FakeDesktop(self.clock, log=self.log)
        self.source = fx.FakeFrameSource(self.clock, fx.black_frame(), log=self.log)
        options.setdefault("sleep", self.clock.advance)
        self.inputs = ScreenInputs(self.desktop, TARGET, self.source, clock=self.clock, wall=self.clock,
                                   trip_stop=lambda: self.tripped.append(True), **options)
        return self.inputs

    def visit(self, count=1, **options):
        return ca.plan_visit((100, 120), (1280, 720), ca.RIGHT, count, **options)


class TestVisitRhythm(StepCase):
    def test_a_visit_carries_its_own_settle_on_the_move_and_no_separate_wait(self):
        plan = self.visit(3)
        self.assertEqual((plan.steps[0].kind, plan.steps[0].seconds), (StepKind.MOVE_TO, ca.BATCH_MOVE_SETTLE))
        self.assertEqual(plan.steps[1].kind, StepKind.BUTTON_DOWN)
        self.assertEqual(ca.BATCH_MOVE_SETTLE, 0.010)
        self.assertAlmostEqual(plan.duration, ca.BATCH_MOVE_SETTLE + 3 * ca.BATCH_HOLD + 2 * ca.BATCH_CLICK_GAP)

    def test_the_batch_hold_is_its_own_constant_and_the_global_minimum_is_unchanged(self):
        self.assertEqual(ca.BATCH_HOLD, 0.010)
        self.assertEqual(MIN_HOLD, 0.02)
        self.assertLess(ca.BATCH_HOLD, MIN_HOLD)

    def test_the_executor_passes_the_batch_settle_to_the_pointer_move(self):
        self.build().run(self.visit(2), capture=False)
        self.assertEqual(self.desktop.settles, [ca.BATCH_MOVE_SETTLE])

    def test_every_other_move_keeps_the_default_settle(self):
        self.build().run(plan_move_to((100, 120), (1280, 720)))
        self.assertEqual(self.desktop.settles, [None])  # le contrôleur applique alors ses 50 ms
        park = self.visit(1, park=(900, 60))
        self.desktop.settles.clear()
        self.inputs.run(park, capture=False)
        self.assertEqual(self.desktop.settles, [ca.BATCH_MOVE_SETTLE, None])  # le stationnement garde 50 ms

    def test_a_visit_guards_exactly_once_per_step_without_a_duplicate(self):
        self.build()
        for count in (1, 3):
            with self.subTest(count=count):
                plan = self.visit(count)
                before = self.desktop.guards
                self.inputs.run(plan, capture=False)
                self.assertEqual(self.desktop.guards - before, len(plan.steps))

    def test_the_last_move_is_still_guarded_after_the_wait(self):
        self.build()
        plan = self.visit(1, park=(900, 60))
        before = self.desktop.guards
        self.inputs.run(plan, capture=False)
        self.assertEqual(self.desktop.guards - before, len(plan.steps) + 1)  # + la garde du dernier déplacement

    def test_short_waits_use_the_precise_wait_and_long_ones_keep_the_stepped_guard(self):
        waits = []
        self.build(precise=waits.append)
        plan = self.visit(2, shift_code=0x2A)
        self.inputs.run(plan, capture=False)
        self.assertTrue(all(seconds <= SHORT_WAIT for seconds in waits))
        self.assertIn(ca.BATCH_HOLD, waits)
        self.assertIn(ca.BATCH_CLICK_GAP, waits)
        waits.clear()
        long_plan = InputPlan((button_down(LEFT_BUTTON), wait(0.05), button_up(LEFT_BUTTON)), 0.2, "long",
                              PlanScope.MENU)
        before = self.desktop.guards
        self.inputs.run(long_plan, capture=False)
        self.assertEqual(waits, [])  # plus longue que SHORT_WAIT : attente gardée par pas
        self.assertGreater(self.desktop.guards - before, 3)

    def test_a_visit_takes_about_its_plan_on_the_simulated_clock(self):
        self.build()
        plan = self.visit(3)
        start = self.clock()
        self.inputs.run(plan, capture=False)
        # le bureau simulé n'attend pas la stabilisation du pointeur (déjà comptée dans ``plan.duration``)
        self.assertAlmostEqual(self.clock() - start, plan.duration - ca.BATCH_MOVE_SETTLE, delta=0.0015)


class TestStopAndFocusBetweenVisits(StepCase):
    def test_f8_between_two_visits_stops_the_next_one_before_any_input(self):
        self.build()
        self.inputs.run(self.visit(1), capture=False)
        self.desktop.stop_file = True
        self.log.clear()
        with self.assertRaises(InputStopped) as caught:
            self.inputs.run(self.visit(1), capture=False)
        self.assertFalse(caught.exception.emitted)
        self.assertEqual([e for e in self.log if e[0] in ("point", "button")], [])
        self.assertEqual(self.desktop.down, set())

    def test_f8_during_a_short_wait_is_seen_at_the_next_guard_and_everything_is_released(self):
        self.build()
        self.desktop.stop_at = self.clock() + 0.012  # pendant l'appui de la première visite
        with self.assertRaises(InputStopped) as caught:
            self.inputs.run(self.visit(2), capture=False)
        self.assertTrue(caught.exception.emitted)
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.inputs.holds.owned(), ())
        self.assertTrue(self.desktop.stop_file)

    def test_a_lost_focus_between_two_visits_aborts_the_next_visit_without_input(self):
        self.build()
        self.inputs.run(self.visit(1), capture=False)
        self.desktop.lost_focus_at = self.clock()
        self.log.clear()
        with self.assertRaises(InputAborted) as caught:
            self.inputs.run(self.visit(1), capture=False)
        self.assertEqual((caught.exception.code, caught.exception.emitted), ("focus_lost", False))
        self.assertEqual([e for e in self.log if e[0] in ("point", "button")], [])

    def test_a_lost_focus_in_the_middle_of_a_visit_releases_the_button(self):
        self.build()
        self.desktop.lost_focus_at = self.clock() + 0.012
        with self.assertRaises(InputAborted) as caught:
            self.inputs.run(self.visit(3), capture=False)
        self.assertEqual(caught.exception.code, "focus_lost")
        self.assertEqual(self.desktop.down, set())


class TestStepValidation(unittest.TestCase):
    def test_a_move_may_carry_a_positive_settle_only(self):
        step = InputStep(StepKind.MOVE_TO, point=(10, 20), seconds=0.01)
        self.assertEqual((step.seconds, step.duration), (0.01, 0.01))
        self.assertEqual(InputStep(StepKind.MOVE_TO, point=(10, 20)).duration, 0.0)
        for seconds in (-0.01, math.inf, math.nan):
            with self.subTest(seconds=seconds), self.assertRaises(InputRefused):
                InputStep(StepKind.MOVE_TO, point=(10, 20), seconds=seconds)
        with self.assertRaises(InputRefused):
            InputStep(StepKind.BUTTON_DOWN, code=LEFT_BUTTON, seconds=0.01)


if __name__ == "__main__":
    unittest.main()
