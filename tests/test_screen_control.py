"""Lot E6.1 : ``runtime/screen_control.py`` avec un bureau et une source de trames simulés.

Aucun test n'envoie d'entrée au système : ``FakeDesktop`` remplace ``Windows`` et le moniteur n'est jamais lancé hors
du test de démarrage, qui ne tient aucune entrée."""

import ast
import dataclasses
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.minecraft_control import ControlError, Windows
from runtime.screen_control import (
    Holds,
    InputAborted,
    InputStopped,
    ScreenControl,
    ScreenInputs,
    SessionMonitor,
    build_screen_control,
    load_aim,
    monitor_loop,
    release_codes,
    save_aim,
)
from runtime.screen_observer import ScreenObserver

import screen_fixtures as fx
from minecraftia.engine import Stopped
from minecraftia.screen_actions import Effect, Next, decide_pause_exit
from minecraftia.screen_aim import GainSource
from minecraftia.screen_contracts import CursorState
from minecraftia.screen_input import (
    LEFT_BUTTON,
    InputLimits,
    InputPlan,
    InputRefused,
    key_down,
    key_up,
    plan_fixed_keytap,
    plan_move_to,
    plan_pulse_look,
    plan_shift_click,
    wait,
)
from minecraftia.screen_menus import NullIconReader
from minecraftia.screen_policy import ClickMotif
from minecraftia.screen_profile import EXTENDED_FLAG, MOUSE_CODE_BASE
from minecraftia.state import Uncertain

SPEC = fx.F3Spec(position=(100.5, 65.0, 100.5), yaw=-90.0, pitch=30.0, target=(102, 65, 100),
                 target_props=("facing: east", "type: single"))
QWERTY = fx.options_profile("options_default_qwerty.txt")
PAUSE = fx.menu_scene(fx.pause_frame(), SPEC)
WORLD = fx.world_scene(SPEC)
NO_F3 = fx.world_scene(SPEC, f3=False)
CHEST = fx.menu_scene(fx.menu_frame("chest27"), SPEC)
SHOP = fx.menu_scene(fx.menu_frame("chest27", title="Shop"), SPEC)
HIDDEN = CursorState(False, None)
OVER_SLOT = CursorState(True, CHEST.truth["centers"][1])
F3_KEY = 0x3D
ALLOWED = (True, ClickMotif.ALLOWED)
ESCAPE, SHIFT, W_KEY = 0x01, 0x2A, 0x11
TARGET = fx.TARGET
FRAME = fx.black_frame()
TAP = plan_fixed_keytap(ESCAPE)


class FakeMonitor:
    """Moniteur simulé : mêmes entrées tenues partagées, aucun processus."""

    def __init__(self, healthy=True):
        self.holds, self.alive, self.log = Holds(), healthy, []

    def healthy(self):
        return self.alive

    def start(self):
        self.log.append("start")

    def close(self):
        self.log.append("close")


class InputCase(unittest.TestCase):
    def build(self, *, age=0.0, monitor=None, **options):
        self.clock = fx.FakeClock(100.0)
        self.log, self.tripped = [], []
        self.desktop = fx.FakeDesktop(self.clock, log=self.log)
        self.source = fx.FakeFrameSource(self.clock, FRAME, age=age, log=self.log)
        self.inputs = fx.screen_inputs(self.desktop, self.source, clock=self.clock, tripped=self.tripped,
                                       monitor=monitor, **options)
        return self.inputs

    def sent(self):
        return [event for event in self.log if event[0] != "grab"]

    def assertAllReleased(self):
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.inputs.holds.owned(), ())


class TestOrderAndFreshness(InputCase):
    def test_a_tap_is_confirmed_then_pressed_held_and_released_in_order(self):
        report = self.build().run(TAP)
        self.assertEqual(self.log, [("grab", 1), ("key", ESCAPE, True), ("key", ESCAPE, False)])
        self.assertEqual((report.label, report.completed, report.frame_seq, report.frame_age), ("", 3, 1, 0.0))
        self.assertGreaterEqual(report.ended_at - report.started_at, 0.05 - 1e-9)
        self.assertGreaterEqual(self.desktop.guards, 4)  # avant chaque étape et pendant l'attente
        self.assertAllReleased()
        self.assertEqual(self.inputs.holds.deadline.value, 0.0)  # échéance désarmée
        self.assertEqual(self.tripped, [])

    def test_the_deadline_is_armed_while_the_plan_runs(self):
        self.build()
        seen = []
        original = self.desktop.key_code

        def spy(code, pressed):
            seen.append((self.inputs.holds.owned(), self.inputs.holds.deadline.value))
            original(code, pressed)
        self.desktop.key_code = spy
        self.inputs.run(TAP)
        self.assertEqual(seen[0][0], (ESCAPE,))  # inscrit avant l'envoi
        self.assertGreater(seen[0][1], 100.0 + TAP.max_seconds)

    def test_look_is_a_series_of_relative_moves_with_exact_sums(self):
        plan = plan_pulse_look(5, -3)
        report = self.build().run(plan)
        moves = [event[1:] for event in self.sent() if event[0] == "move"]
        self.assertEqual(tuple(map(sum, zip(*moves, strict=True))), (5, -3))
        self.assertGreaterEqual(report.ended_at - report.started_at, 0.05 - 1e-9)
        self.assertAllReleased()

    def test_park_is_one_absolute_pointer_move(self):
        self.build().run(plan_move_to((300, 200), (1280, 720)))
        self.assertEqual(self.sent(), [("point", 300, 200)])

    def test_shift_click_order_and_release_order(self):
        self.build().run(plan_shift_click(ALLOWED), frames=2)
        self.assertEqual(self.sent(), [("key", SHIFT, True), ("button", LEFT_BUTTON, True),
                                       ("button", LEFT_BUTTON, False), ("key", SHIFT, False)])
        self.assertAllReleased()

    def test_a_stale_confirmation_frame_means_no_input_at_all(self):
        self.build(age=0.6)
        with self.assertRaises(InputAborted) as caught:
            self.inputs.run(TAP)
        self.assertEqual((caught.exception.code, caught.exception.emitted), ("stale_input", False))
        self.assertEqual(self.log, [("grab", 1)])
        self.assertAllReleased()
        self.assertEqual(self.inputs.holds.deadline.value, 0.0)

    def test_a_fresh_enough_frame_is_accepted_and_menu_clicks_are_stricter(self):
        self.build(age=0.4)
        self.inputs.run(TAP)  # monde : 500 ms
        self.log.clear()
        self.source.age = 0.3
        with self.assertRaises(InputAborted) as caught:
            self.inputs.run(plan_shift_click(ALLOWED), frames=2)  # menu : 250 ms
        self.assertEqual(caught.exception.code, "stale_input")
        self.assertEqual(self.sent(), [])

    def test_a_menu_click_needs_concordant_frames(self):
        self.build()
        with self.assertRaises(InputAborted) as caught:
            self.inputs.run(plan_shift_click(ALLOWED))
        self.assertEqual((caught.exception.code, caught.exception.emitted), ("frames_insufficient", False))
        self.assertEqual(self.sent(), [])

    def test_age_is_measured_at_the_first_input_not_at_the_capture(self):
        self.build()
        original = self.desktop.guard
        slow = []

        def slow_guard(target):  # la première garde est lente : la trame vieillit avant l'entrée
            if not slow:
                slow.append(True)
                self.clock.advance(0.6)
            original(target)
        self.desktop.guard = slow_guard
        with self.assertRaises(InputAborted) as caught:
            self.inputs.run(TAP)
        self.assertEqual(caught.exception.code, "stale_input")
        self.assertEqual(self.sent(), [])

    def test_an_unbalanced_or_oversized_plan_never_starts(self):
        self.build()
        long_hold = InputPlan((key_down(W_KEY), wait(0.2), key_up(W_KEY)), 0.3)
        with self.assertRaises(InputRefused) as caught:
            self.inputs.run(long_hold)
        self.assertEqual(caught.exception.code, "hold_too_long")
        self.assertEqual(self.log, [])  # pas même de capture


class TestConfirmHook(InputCase):
    def test_the_hook_sees_the_executors_own_frame_before_any_input(self):
        seen = []
        self.build().run(TAP, confirm=lambda frame: seen.append((frame.seq, len(self.sent()))))
        self.assertEqual(seen, [(1, 0)])  # trame n° 1, aucune entrée encore émise

    def test_a_refusing_hook_means_no_input_and_nothing_to_release(self):
        def refuse(frame):
            raise InputRefused("interface_closed", "fermée")
        with self.assertRaises(InputAborted) as caught:
            self.build().run(TAP, confirm=refuse)
        self.assertEqual((caught.exception.code, caught.exception.emitted, caught.exception.completed),
                         ("interface_closed", False, 0))
        self.assertEqual(self.sent(), [])
        self.assertAllReleased()
        self.assertEqual(self.inputs.holds.deadline.value, 0.0)

    def test_a_hook_that_is_not_callable_is_refused(self):
        with self.assertRaises(InputRefused):
            self.build().run(TAP, confirm="oui")


class TestReleaseAfterFailure(InputCase):
    def test_release_after_a_failure_at_every_step_of_a_shift_click(self):
        expected = {0: {SHIFT}, 1: {SHIFT, LEFT_BUTTON}, 2: {SHIFT, LEFT_BUTTON}, 3: {SHIFT}}
        for mode in ("before", "after"):  # "before" : SendInput rend 0 ; "after" : appliqué puis incertain
            for index in range(4):
                with self.subTest(mode=mode, step=index):
                    self.build()
                    self.desktop.fail_on, self.desktop.fail_mode = index, mode
                    with self.assertRaises(InputAborted) as caught:
                        self.inputs.run(plan_shift_click(ALLOWED), frames=2)
                    error = caught.exception
                    self.assertEqual((error.code, error.emitted, error.release_errors), ("send_failed", True, ()))
                    self.assertEqual(set(error.released), expected[index])
                    self.assertAllReleased()
                    self.assertEqual(self.tripped, [])
                    self.assertEqual(self.inputs.holds.deadline.value, 0.0)
                    self.assertGreaterEqual(error.ended_at, 100.0)

    def test_a_press_whose_send_is_uncertain_is_still_released(self):
        self.build()
        self.desktop.fail_on, self.desktop.fail_mode = 0, "after"
        with self.assertRaises(InputAborted):
            self.inputs.run(TAP)
        self.assertEqual(self.sent(), [("key", ESCAPE, True), ("key", ESCAPE, False)])
        self.assertAllReleased()

    def test_a_refused_release_trips_the_stop_and_keeps_the_monitor_armed(self):
        self.build()
        self.desktop.fail_on, self.desktop.release_fail = 1, {LEFT_BUTTON}
        with self.assertRaises(InputAborted) as caught:
            self.inputs.run(plan_shift_click(ALLOWED), frames=2)
        error = caught.exception
        self.assertEqual(set(error.released), {SHIFT})  # l'autre relâchement continue malgré l'échec
        self.assertEqual(len(error.release_errors), 1)
        self.assertIn("release", str(error))
        self.assertEqual(self.tripped, [True])
        self.assertEqual(self.inputs.holds.owned(), (LEFT_BUTTON,))  # reste au moniteur
        self.assertGreater(self.inputs.holds.deadline.value, 0.0)

    def test_release_codes_continues_after_an_error_and_orders_buttons_first(self):
        desktop = fx.FakeDesktop(fx.FakeClock())
        desktop.failed, desktop.release_fail = True, {SHIFT}
        released, errors = release_codes(desktop, {SHIFT, LEFT_BUTTON, W_KEY})
        self.assertEqual(released, (LEFT_BUTTON, W_KEY))
        self.assertEqual(len(errors), 1)
        self.assertEqual([event[0] for event in desktop.events], ["button", "key", "key"])

    def test_an_exception_in_the_middle_is_wrapped_after_releasing(self):
        def boom(_):
            raise RuntimeError("boom")
        self.build(sleep=boom)
        with self.assertRaises(InputAborted) as caught:
            self.inputs.run(TAP)
        self.assertEqual((caught.exception.code, caught.exception.emitted), ("error", True))
        self.assertIsInstance(caught.exception.__cause__, RuntimeError)
        self.assertAllReleased()
        self.assertEqual(self.sent()[-1], ("key", ESCAPE, False))

    def test_a_keyboard_interrupt_is_released_then_propagated(self):
        def interrupt(_):
            raise KeyboardInterrupt
        self.build(sleep=interrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.inputs.run(TAP)
        self.assertAllReleased()

    def test_a_plan_over_its_time_budget_is_abandoned_and_released(self):
        self.build(sleep=lambda seconds: self.clock.advance(1.0))
        with self.assertRaises(InputAborted) as caught:
            self.inputs.run(TAP)
        self.assertEqual((caught.exception.code, caught.exception.emitted), ("plan_timeout", True))
        self.assertAllReleased()

    def test_a_second_plan_cannot_start_while_one_runs(self):
        caught = []

        def reenter(seconds):
            try:
                self.inputs.run(TAP)
            except InputRefused as error:
                caught.append(error.code)
            self.clock.advance(seconds)
        self.build(sleep=reenter)
        self.inputs.run(TAP)
        self.assertEqual(set(caught), {"busy"})
        self.assertAllReleased()


class TestStopFocusAndPreflight(InputCase):
    def test_f8_during_a_wait_stops_and_releases(self):
        self.build()
        self.desktop.stop_at = 100.03
        with self.assertRaises(InputStopped) as caught:
            self.inputs.run(TAP)
        error = caught.exception
        self.assertIsInstance(error, Stopped)
        self.assertEqual((error.code, error.emitted, error.completed), ("stopped", True, 1))
        self.assertEqual(set(error.released), {ESCAPE})
        self.assertAllReleased()
        self.assertTrue(self.desktop.stop_file)

    def test_an_existing_stop_file_prevents_any_input_even_the_capture(self):
        self.build()
        self.desktop.stop_file = True
        with self.assertRaises(InputStopped) as caught:
            self.inputs.run(TAP)
        self.assertFalse(caught.exception.emitted)
        self.assertEqual(self.log, [])

    def test_loss_of_focus_mid_plan_aborts_without_refocusing(self):
        self.build()
        self.desktop.lost_focus_at = 100.02
        with self.assertRaises(InputAborted) as caught:
            self.inputs.run(TAP, focus_first=True)
        error = caught.exception
        self.assertNotIsInstance(error, InputStopped)
        self.assertEqual((error.code, error.emitted), ("focus_lost", True))
        self.assertEqual(self.log.count(("focus",)), 1)  # N10 : jamais pendant un plan
        self.assertAllReleased()

    def test_focus_is_given_once_before_the_capture_and_the_first_press(self):
        self.build()
        self.inputs.run(TAP, focus_first=True)
        self.assertEqual(self.log[:3], [("focus",), ("grab", 1), ("key", ESCAPE, True)])
        self.log.clear()
        self.inputs.run(TAP)
        self.assertNotIn(("focus",), self.log)

    def test_a_refused_focus_sends_nothing(self):
        self.build()
        self.desktop.focus_error = "Windows did not grant focus to Minecraft."
        with self.assertRaises(InputAborted) as caught:
            self.inputs.run(TAP, focus_first=True)
        self.assertEqual((caught.exception.code, caught.exception.emitted), ("focus_failed", False))
        self.assertEqual(self.log, [("focus",)])

    def test_a_window_that_is_not_in_front_sends_nothing(self):
        self.build()
        self.desktop.lost_focus_at = 0.0
        with self.assertRaises(InputAborted) as caught:
            self.inputs.run(TAP)
        self.assertEqual((caught.exception.code, caught.exception.emitted), ("focus_lost", False))
        self.assertEqual(self.sent(), [])

    def test_physical_modifiers_refuse_the_plan(self):
        self.build()
        self.desktop.modifiers = [0x11]
        with self.assertRaises(InputAborted) as caught:
            self.inputs.run(TAP)
        self.assertEqual((caught.exception.code, caught.exception.emitted), ("modifiers_held", False))
        self.assertEqual(self.log, [])

    def test_an_unhealthy_monitor_refuses_every_input(self):
        monitor = FakeMonitor(healthy=False)
        self.build(monitor=monitor)
        with self.assertRaises(InputAborted) as caught:
            self.inputs.run(TAP)
        self.assertEqual((caught.exception.code, caught.exception.emitted), ("monitor_down", False))
        self.assertEqual(self.log, [])

    def test_the_session_monitor_holds_are_the_shared_ones(self):
        monitor = FakeMonitor()
        self.build(monitor=monitor)
        self.inputs.run(TAP)
        self.assertEqual(monitor.holds.owned(), ())
        self.assertIs(self.inputs.holds, monitor.holds)

    def test_a_monitor_that_is_not_started_refuses(self):
        self.build(monitor=SessionMonitor())
        with self.assertRaises(InputAborted) as caught:
            self.inputs.run(TAP)
        self.assertEqual((caught.exception.code, caught.exception.emitted), ("monitor_down", False))

    def test_invalid_construction_is_refused(self):
        clock = fx.FakeClock()
        with self.assertRaises(Uncertain):
            ScreenInputs(fx.FakeDesktop(clock), TARGET, object())
        with self.assertRaises(Uncertain):
            ScreenInputs(fx.FakeDesktop(clock), {}, fx.FakeFrameSource(clock))


class TestHolds(unittest.TestCase):
    def test_claim_clear_and_capacity(self):
        holds = Holds()
        holds.claim(3)
        holds.claim(3)
        holds.claim(LEFT_BUTTON)
        self.assertEqual(holds.owned(), (3, LEFT_BUTTON))
        holds.clear(3)
        self.assertEqual(holds.owned(), (LEFT_BUTTON,))
        full = Holds()
        for code in range(1, 17):
            full.claim(code)
        with self.assertRaises(ControlError):
            full.claim(99)

    def test_deadline(self):
        holds = Holds()
        self.assertFalse(holds.expired(10.0))
        holds.arm(5.0)
        self.assertTrue(holds.expired(5.1))
        self.assertFalse(holds.expired(4.9))
        holds.disarm()
        self.assertFalse(holds.expired(10.0))


class FakeChannel:
    def __init__(self):
        self.messages, self.eof = [], False

    def poll(self, timeout=0):
        if self.eof:
            raise EOFError
        return bool(self.messages)

    def recv(self):
        return self.messages.pop(0)


class TestMonitorLoop(unittest.TestCase):
    def setUp(self):
        self.holds, self.channel = Holds(), FakeChannel()
        self.released, self.tripped, self.now = [], [], [100.0]
        self.ready = SimpleNamespace(set=lambda: self.released.append("ready"))

    def release(self, codes):
        self.released.append(tuple(codes))
        return tuple(codes), ()

    def run_loop(self, f8=lambda: False, on_sleep=None):
        steps = []

        def sleep(_):
            steps.append(True)
            if on_sleep is not None:
                on_sleep(len(steps))
        return monitor_loop(self.holds, self.channel, f8_down=f8, release=self.release,
                            trip_stop=lambda: self.tripped.append(True), clock=lambda: self.now[0], sleep=sleep,
                            ready=self.ready)

    def test_the_main_process_disappearing_releases_everything(self):
        self.holds.claim(W_KEY)
        self.holds.claim(LEFT_BUTTON)
        self.channel.eof = True
        self.assertEqual(self.run_loop(), "main_exited")
        self.assertEqual(self.released, ["ready", (W_KEY, LEFT_BUTTON)])
        self.assertEqual(self.tripped, [True])
        self.assertEqual(self.holds.owned(), ())

    def test_nothing_held_means_nothing_released_but_the_stop_is_still_tripped(self):
        self.channel.eof = True
        self.assertEqual(self.run_loop(), "main_exited")
        self.assertEqual(self.released, ["ready"])
        self.assertEqual(self.tripped, [True])

    def test_f8_releases_once_per_press_and_keeps_watching(self):
        self.holds.claim(W_KEY)
        presses = [True, True, False]

        def on_sleep(count):
            if count == 3:
                self.channel.messages.append("close")
        reason = self.run_loop(f8=lambda: presses.pop(0) if presses else False, on_sleep=on_sleep)
        self.assertEqual(reason, "closed")
        self.assertEqual(self.released, ["ready", (W_KEY,)])
        self.assertEqual(self.tripped, [True])  # une seule fois malgré F8 maintenu

    def test_an_input_acquired_while_f8_is_still_down_is_released_too(self):
        def on_sleep(count):
            if count == 1:
                self.holds.claim(SHIFT)
            if count == 2:
                self.channel.messages.append("close")
        reason = self.run_loop(f8=lambda: True, on_sleep=on_sleep)
        self.assertEqual(reason, "closed")
        self.assertIn((SHIFT,), self.released)

    def test_an_expired_plan_deadline_releases_and_disarms(self):
        self.holds.claim(W_KEY)
        self.holds.arm(110.0)
        self.now[0] = 120.0

        def on_sleep(count):
            if count == 2:
                self.channel.messages.append("close")
        self.assertEqual(self.run_loop(on_sleep=on_sleep), "closed")
        self.assertEqual(self.released, ["ready", (W_KEY,)])
        self.assertEqual(self.tripped, [True])
        self.assertEqual(self.holds.deadline.value, 0.0)

    def test_an_unexpired_deadline_does_nothing(self):
        self.holds.claim(W_KEY)
        self.holds.arm(200.0)
        self.channel.messages.append("close")
        self.assertEqual(self.run_loop(), "closed")
        self.assertEqual(self.tripped, [])
        self.assertEqual(self.released, ["ready", (W_KEY,)])  # le message de fermeture relâche ce qui reste

    def test_a_clean_close_with_nothing_held_trips_nothing(self):
        self.channel.messages.append("close")
        self.assertEqual(self.run_loop(), "closed")
        self.assertEqual((self.released, self.tripped), (["ready"], []))


@unittest.skipUnless(os.name == "nt", "moniteur de relâchement : Windows seulement")
class TestSessionMonitorProcess(unittest.TestCase):
    def test_start_share_and_close_without_any_held_input(self):
        monitor = SessionMonitor(start_timeout=60.0)
        with self.assertRaises(ControlError):
            _ = monitor.holds
        self.assertFalse(monitor.healthy())
        monitor.start()
        try:
            self.assertTrue(monitor.healthy())
            monitor.start()  # idempotent
            # Échéance lointaine : une échéance passée ferait déclencher au moniteur réel l'arrêt d'urgence, qui pose
            # le vrai fichier d'arrêt (runtime/.minecraft-control-stop) et bloque ensuite toute action.
            until = time.time() + 3600.0
            monitor.holds.arm(until)
            self.assertEqual(monitor.holds.deadline.value, until)
            monitor.holds.disarm()
        finally:
            monitor.close()
        self.assertFalse(monitor.healthy())


class ControlCase(unittest.TestCase):
    def build(self, fixture=WORLD, *, cursor=None, profile=QWERTY, win=None, age=0.0, qualified=(), planner=None,
              monitor=None, **options):
        self.bench = fx.ReportBench(fixture, profile, cursor or CursorState(False, None), win=win)
        self.clock = self.bench.clock
        self.log, self.tripped = [], []
        self.desktop = fx.FakeDesktop(self.clock, log=self.log)
        self.source = fx.FakeFrameSource(self.clock, FRAME, age=age, log=self.log)
        inputs = fx.screen_inputs(self.desktop, self.source, clock=self.clock, tripped=self.tripped, monitor=monitor)
        self.control = ScreenControl(self.bench.adapter, inputs, qualified=qualified, planner=planner, **options)
        return self.control

    def sent(self):
        return [event for event in self.log if event[0] not in ("grab", "focus")]


class TestScreenControl(ControlCase):
    def pause(self, **kwargs):
        self.build(PAUSE, cursor=CursorState(True, (640, 360)), **kwargs)
        report = self.bench.read()
        return report, decide_pause_exit(report, QWERTY, now=self.clock())

    def test_maintain_runs_the_plan_and_consumes_the_attempt_with_the_real_end(self):
        report, decision = self.pause()
        self.assertTrue(decision.act)
        result = self.control.maintain(decision)
        self.assertEqual((result.status, result.label), ("done", "pause_exit"))
        self.assertEqual(self.sent(), [("key", ESCAPE, True), ("key", ESCAPE, False)])
        attempt = self.control.maintenance.pause
        self.assertIsNotNone(attempt)
        self.assertGreaterEqual(attempt.not_before, result.ended_at)
        self.assertGreater(result.ended_at, decision.expectation.not_before)
        self.assertEqual(self.control.last_input.completed, 3)
        # Une deuxième lecture de la pause n'ouvre pas de deuxième Échap.
        again = decide_pause_exit(self.bench.read(), QWERTY, self.control.maintenance, now=self.clock())
        self.assertFalse(again.act)
        self.assertEqual(again.reason, "already_attempted")

    def test_settle_delays_the_proof_barrier(self):
        report, decision = self.pause(settle=0.2)
        result = self.control.maintain(decision)
        self.assertGreaterEqual(self.control.maintenance.pause.not_before, result.ended_at + 0.2)

    def test_a_partial_input_still_consumes_the_attempt(self):
        report, decision = self.pause()
        self.desktop.fail_on = 1  # le relâchement d'Échap échoue
        with self.assertRaises(InputAborted) as caught:
            self.control.maintain(decision)
        self.assertTrue(caught.exception.emitted)
        attempt = self.control.maintenance.pause
        self.assertIsNotNone(attempt)
        self.assertGreaterEqual(attempt.not_before, caught.exception.ended_at)
        self.assertEqual(self.desktop.down, set())

    def test_f8_during_maintenance_is_a_stop_and_consumes_the_attempt(self):
        report, decision = self.pause()
        self.desktop.stop_at = self.clock() + 0.03
        with self.assertRaises(Stopped):
            self.control.maintain(decision)
        self.assertIsNotNone(self.control.maintenance.pause)
        self.assertEqual(self.desktop.down, set())

    def test_nothing_emitted_means_the_attempt_is_not_consumed(self):
        report, decision = self.pause(age=0.6)
        with self.assertRaises(InputAborted) as caught:
            self.control.maintain(decision)
        self.assertFalse(caught.exception.emitted)
        self.assertIsNone(self.control.maintenance.pause)
        self.assertEqual(self.sent(), [])

    def test_a_background_window_is_focused_before_the_first_press_only(self):
        report, decision = self.pause(win=fx.window(foreground=False))
        self.assertTrue(decision.focus_first)
        self.control.maintain(decision)
        self.assertEqual(self.log[:3], [("focus",), ("grab", 1), ("key", ESCAPE, True)])
        self.assertEqual(self.log.count(("focus",)), 1)

    def test_a_decision_not_to_act_sends_nothing(self):
        self.build(WORLD)
        decision = decide_pause_exit(self.bench.read(), QWERTY, now=self.clock())
        self.assertFalse(decision.act)
        result = self.control.maintain(decision)
        self.assertEqual((result.status, result.reason), ("none", "interface_not_pause"))
        self.assertEqual(self.log, [])
        with self.assertRaises(Uncertain):
            self.control.maintain("pause")

    def test_execute_and_validate_refuse_what_is_not_qualified(self):
        self.build(WORLD)
        action = SimpleNamespace(label="open")
        for call in (self.control.validate, self.control.execute):
            with self.assertRaises(Uncertain):
                call(action, None)
        self.assertEqual(self.log, [])
        self.build(WORLD, qualified={"open"}, planner=lambda action, before: "plan")
        with self.assertRaises(Uncertain):  # le planificateur doit rendre un InputPlan
            self.control.validate(action, None)
        self.build(WORLD, qualified={"open"}, planner=lambda action, before: TAP)
        with self.assertRaises(Uncertain):
            self.control.validate(SimpleNamespace(label="close"), None)

    def test_validate_applies_the_session_bounds(self):
        long_hold = InputPlan((key_down(W_KEY), wait(0.2), key_up(W_KEY)), 0.3)
        self.build(WORLD, qualified={"open"}, planner=lambda action, before: long_hold)
        with self.assertRaises(InputRefused) as caught:
            self.control.validate(SimpleNamespace(label="open"), None)
        self.assertEqual(caught.exception.code, "hold_too_long")

    def test_execute_runs_a_provided_plan(self):
        self.build(WORLD, qualified={"open"}, planner=lambda action, before: TAP)
        action = SimpleNamespace(label="open")
        self.control.validate(action, None)
        self.assertEqual(self.log, [])
        self.control.execute(action, None)
        self.assertEqual(self.sent(), [("key", ESCAPE, True), ("key", ESCAPE, False)])
        self.assertEqual(self.control.last_input.completed, 3)

    def test_an_interrupted_execute_raises_for_the_engine_to_latch(self):
        self.build(WORLD, qualified={"open"}, planner=lambda action, before: TAP)
        self.desktop.stop_at = self.clock() + 0.03
        with self.assertRaises(Stopped):
            self.control.execute(SimpleNamespace(label="open"), None)
        self.assertEqual(self.desktop.down, set())

    def test_capabilities_are_the_observed_ones_that_are_qualified(self):
        self.build(WORLD)
        self.bench.read()
        observed = set(self.bench.adapter.capabilities)
        self.assertIn("open", observed)
        self.assertEqual(self.control.capabilities, ())
        self.build(WORLD, qualified={"open", "inconnue"})
        self.bench.read()
        self.assertEqual(self.control.capabilities, ("open",))
        limits = self.control.capability_limits("open")
        self.assertEqual((limits["backend"], limits["executable"]), ("screen", True))
        self.assertFalse(self.control.capability_limits("look")["executable"])
        self.assertIn("stack", self.control.capability_limits("transfer_exact"))
        self.assertEqual(self.control.qualification, "screen_operator_trial")

    def test_reading_is_delegated_to_the_observer(self):
        self.build(WORLD)
        state = self.control.observe()
        self.assertEqual(state.reading.screen, "jeu")
        self.assertEqual(self.control.context()["mode"], "actions")
        self.assertIs(self.control.profile, self.bench.adapter.profile)  # attribut quelconque délégué
        self.control.guard()
        self.assertEqual(self.control.observe_report().observation.seq, self.bench.seq)
        self.assertEqual(self.log, [])  # observer n'émet jamais d'entrée

    def test_the_observation_backend_still_refuses_to_execute(self):
        self.build(WORLD)
        observer = ScreenObserver(self.bench, QWERTY, fx.reader_config(QWERTY))
        with self.assertRaises(Uncertain):
            observer.execute(None, None)
        with self.assertRaises(Uncertain):
            self.bench.adapter.execute(None, None)
        self.assertEqual(self.log, [])

    def test_lifecycle_takes_the_session_mutex_and_starts_the_monitor(self):
        monitor = FakeMonitor()
        self.build(WORLD, monitor=monitor)
        with self.control as control:
            self.assertIs(control, self.control)
            self.assertEqual(self.desktop.locks, ["lock"])
            self.assertEqual(monitor.log, ["start"])
        self.assertEqual(self.desktop.locks, ["lock", ("unlock", "mutex")])
        self.assertEqual(monitor.log, ["start", "close"])

    def test_a_monitor_that_fails_to_start_releases_the_mutex(self):
        monitor = FakeMonitor()

        def broken():
            raise ControlError("no monitor")
        monitor.start = broken
        self.build(WORLD, monitor=monitor)
        with self.assertRaises(ControlError):
            self.control.start()
        self.assertEqual(self.desktop.locks, ["lock", ("unlock", "mutex")])

    def test_invalid_construction_is_refused(self):
        self.build(WORLD)
        with self.assertRaises(Uncertain):
            ScreenControl(self.bench.adapter, "entrées")
        with self.assertRaises(Uncertain):
            ScreenControl(object(), self.control.inputs)
        with self.assertRaises(Uncertain):
            ScreenControl(self.bench.adapter, self.control.inputs, settle=-1)


class MaintenanceCase(ControlCase):
    """Boucle d'entretien : la scène simulée réagit (ou non) aux entrées reçues par ``FakeDesktop``."""

    def react(self, key=None, *, to=None, cursor=HIDDEN, point=False):
        def on_input(event):
            if key is not None and event == ("key", key, True):
                self.bench.fixture, self.bench.cursor = to, cursor
            if point and event[0] == "point":
                self.bench.cursor = CursorState(True, (event[1], event[2]))
        self.desktop.on_input = on_input

    def kinds(self):
        return [(entry.kind, entry.action) for entry in self.control.journal]


class TestMaintenanceLoop(MaintenanceCase):
    def test_blank_frames_never_trigger_maintenance_input(self):
        for fixture in (fx.black_frame(), fx.uniform_frame(), fx.no_hud_frame()):
            self.build(fixture)
            cycle = self.control.maintain_once()
            self.assertNotEqual(cycle.status, "resolved")
            self.assertEqual(self.sent(), [])

    def test_pause_read_then_one_escape_then_world_view_is_the_expected_effect(self):
        self.build(PAUSE, cursor=CursorState(True, (640, 360)))
        self.react(ESCAPE, to=WORLD)
        cycle = self.control.maintain_once()
        self.assertEqual((cycle.status, cycle.action, cycle.effect, cycle.reason),
                         ("resolved", "pause_exit", "expected", "world_view"))
        self.assertEqual(self.sent(), [("key", ESCAPE, True), ("key", ESCAPE, False)])
        self.assertEqual(self.desktop.down, set())
        self.assertIsNone(self.control.maintenance.pause)  # but atteint : l'apparition est close
        # Rien d'autre à faire ensuite : F3 est déjà ouvert, aucune entrée.
        self.assertEqual(self.control.maintain_once().status, "none")
        self.assertEqual(len(self.sent()), 2)

    def test_a_second_pause_frame_never_opens_a_second_escape(self):
        self.build(PAUSE, cursor=CursorState(True, (640, 360)), max_rereads=1)
        first = self.control.maintain_once()
        self.assertEqual((first.status, first.reason), ("unresolved", "pause_persists"))
        second = self.control.maintain_once()  # nouvelle lecture de la pause : deuxième absence, aucune entrée
        self.assertEqual((second.status, second.reason), ("suspended", "pause_exit:pause_persists"))
        self.assertEqual(self.sent(), [("key", ESCAPE, True), ("key", ESCAPE, False)])
        self.assertEqual(self.control.maintain_once().status, "suspended")
        self.assertEqual(len(self.sent()), 2)

    def test_a_persistent_pause_suspends_after_two_absent_readings(self):
        self.build(PAUSE, cursor=CursorState(True, (640, 360)))
        cycle = self.control.maintain_once()
        self.assertEqual((cycle.status, cycle.rereads), ("suspended", 2))
        self.assertEqual(self.control.suspended, "pause_exit:pause_persists")
        self.assertEqual(len(self.sent()), 2)
        reads = self.bench.seq
        self.assertEqual(self.control.maintain_once().status, "suspended")
        self.assertEqual(self.bench.seq, reads)  # suspendu : ni lecture ni entrée
        self.control.resume_maintenance()
        self.assertEqual(self.control.maintain_once(only="pause_exit").status, "waiting")  # tentative déjà consommée
        self.assertEqual(len(self.sent()), 2)

    def test_f3_closed_gives_one_f3_then_confirmation_and_it_is_never_closed(self):
        self.build(NO_F3)
        self.react(F3_KEY, to=WORLD)
        cycle = self.control.maintain_once()
        self.assertEqual((cycle.status, cycle.action, cycle.effect), ("resolved", "f3_open", "expected"))
        self.assertEqual(self.sent(), [("key", F3_KEY, True), ("key", F3_KEY, False)])
        self.assertEqual(self.control.maintain_once().status, "none")  # ouvert : jamais de touche de fermeture
        self.assertEqual(len(self.sent()), 2)

    def test_unconfirmed_f3_is_never_toggled_a_second_time(self):
        self.build(NO_F3, max_rereads=1)
        first = self.control.maintain_once()
        self.assertEqual((first.status, first.reason), ("unresolved", "f3_still_closed"))
        for _ in range(3):
            self.control.maintain_once()
        self.assertEqual(self.sent(), [("key", F3_KEY, True), ("key", F3_KEY, False)])
        self.assertEqual(self.control.suspended, "f3_open:f3_still_closed")

    def test_cursor_over_chest_cells_is_parked_without_click_or_key(self):
        self.build(CHEST, cursor=OVER_SLOT)
        self.react(point=True)
        cycle = self.control.maintain_once()
        self.assertEqual((cycle.status, cycle.action, cycle.reason), ("resolved", "park", "parked"))
        events = self.sent()
        self.assertEqual([event[0] for event in events], ["point"])
        self.assertFalse([event for event in self.log if event[0] in ("key", "button")])
        self.assertEqual(self.control.maintain_once().status, "none")  # curseur garé : rien de plus

    def test_an_unknown_menu_gets_no_input_at_all(self):
        self.build(SHOP, cursor=OVER_SLOT)
        cycle = self.control.maintain_once()
        self.assertEqual(cycle.status, "none")
        self.assertEqual(self.log, [])
        self.assertTrue(all(not act for _, act, _ in cycle.decisions))

    def test_unreadable_shortcuts_send_nothing_not_even_escape(self):
        for scene, cursor in ((PAUSE, CursorState(True, (640, 360))), (NO_F3, HIDDEN), (CHEST, OVER_SLOT)):
            self.build(scene, cursor=cursor, profile=fx.options_profile("options_truncated.txt"))
            cycle = self.control.maintain_once()
            self.assertEqual(cycle.status, "none")
            self.assertEqual({reason for _, _, reason in cycle.decisions}, {"profile_blocking"})
            self.assertEqual(self.log, [])

    def test_f8_in_the_middle_releases_and_stops(self):
        self.build(PAUSE, cursor=CursorState(True, (640, 360)))
        def f8_after_press(event):
            if event == ("key", ESCAPE, True):
                self.desktop.stop_file = True
        self.desktop.on_input = f8_after_press
        with self.assertRaises(Stopped):
            self.control.maintain_once()
        self.assertEqual(self.desktop.down, set())  # Échap relâché malgré l'arrêt
        self.assertIsNotNone(self.control.maintenance.pause)  # tentative consommée : aucun renvoi
        self.assertTrue(self.control.suspended.startswith("pause_exit:stopped"))
        reads = self.bench.seq
        self.assertEqual(self.control.maintain_once().status, "suspended")
        self.assertEqual(self.bench.seq, reads)
        self.assertIn(("aborted", "pause_exit"), self.kinds())
        self.assertIn(("key", ESCAPE, False), self.sent())

    def test_a_refusal_before_any_input_does_not_consume_or_suspend(self):
        self.build(PAUSE, cursor=CursorState(True, (640, 360)), age=0.6)  # trame de confirmation trop ancienne
        cycle = self.control.maintain_once()
        self.assertEqual((cycle.status, cycle.reason), ("refused", "stale_input"))
        self.assertIsNone(self.control.suspended)
        self.assertIsNone(self.control.maintenance.pause)
        self.assertEqual(self.sent(), [])

    def test_a_background_window_is_focused_once_before_the_escape(self):
        self.build(PAUSE, cursor=CursorState(True, (640, 360)), win=fx.window(foreground=False))
        self.react(ESCAPE, to=WORLD)
        self.assertEqual(self.control.maintain_once().status, "resolved")
        self.assertEqual(self.log.count(("focus",)), 1)
        self.assertLess(self.log.index(("focus",)), self.log.index(("key", ESCAPE, True)))

    def test_at_most_one_maintenance_action_per_call(self):
        self.build(PAUSE, cursor=CursorState(True, (640, 360)))
        self.react(ESCAPE, to=NO_F3)  # après la pause, F3 est fermé : une autre action devient possible
        cycle = self.control.maintain_once()
        self.assertEqual((cycle.status, cycle.action), ("resolved", "pause_exit"))
        self.assertEqual(self.sent(), [("key", ESCAPE, True), ("key", ESCAPE, False)])  # pas de F3 dans ce cycle
        self.react(F3_KEY, to=WORLD)
        self.assertEqual(self.control.maintain_once().action, "f3_open")  # F3 seulement à l'appel suivant
        self.assertEqual(len(self.sent()), 4)

    def test_a_minimized_window_or_a_failed_read_gives_no_input(self):
        self.build(NO_F3, win=fx.window(minimized=True))
        cycle = self.control.maintain_once()
        self.assertEqual(cycle.status, "none")
        self.assertEqual({reason for _, _, reason in cycle.decisions}, {"window_minimized"})
        self.assertEqual(self.log, [])

        def unreadable(park=None):
            raise Uncertain("illisible")
        self.build(NO_F3)
        self.control.observer.observe_report = unreadable
        cycle = self.control.maintain_once()
        self.assertEqual((cycle.status, cycle.reason), ("none", "read_failed"))
        self.assertEqual(self.log, [])
        self.assertIn(("read_failed", ""), self.kinds())

    def test_a_bad_restriction_is_refused(self):
        self.build(WORLD)
        with self.assertRaises(Uncertain):
            self.control.maintain_once(only="walk")

    def test_the_journal_records_every_decision_input_and_verification(self):
        self.build(PAUSE, cursor=CursorState(True, (640, 360)))
        self.react(ESCAPE, to=WORLD)
        self.control.maintain_once()
        entries = self.control.journal_dicts()
        self.assertEqual([(e["kind"], e["action"]) for e in entries],
                         [("decision", "pause_exit"), ("input", "pause_exit"), ("verification", "pause_exit")])
        decision, sent, proof = entries
        self.assertTrue(decision["act"])
        self.assertEqual(decision["reason"], "pause_visible")
        self.assertEqual((proof["effect"], proof["next"], proof["reason"]), ("expected", "continue", "world_view"))
        self.assertGreater(proof["read_seq"], decision["read_seq"])
        self.assertEqual([e["index"] for e in entries], [1, 2, 3])
        self.assertGreater(sent["at"], decision["at"])
        import json
        json.dumps(entries, allow_nan=False)
        # Un cycle sans action journalise les refus des trois décisions, dans l'ordre pause, F3, stationnement.
        self.control.maintain_once()
        later = [e for e in self.control.journal_dicts() if e["index"] > 3]
        self.assertEqual([(e["action"], e["act"]) for e in later],
                         [("pause_exit", False), ("f3_open", False), ("park", False)])

    def test_the_journal_is_bounded(self):
        self.build(WORLD)
        for _ in range(400):
            self.control.maintain_once()
        self.assertLessEqual(len(self.control.journal), 1000)


class TestFocusBeforeRead(MaintenanceCase):
    """Premier plan donné avant la lecture d'entretien : jamais d'entrée de jeu, un seul focus par cycle."""

    def background(self, fixture=PAUSE, **options):
        self.build(fixture, cursor=CursorState(True, (640, 360)), **options)
        self.react(ESCAPE, to=WORLD)
        desktop, bench = self.desktop, self.bench
        desktop.foreground, bench.window = False, fx.window(foreground=False)

        def guard():  # comme l'observateur réel : une fenêtre au second plan n'est pas lisible
            if desktop.foreground is False:
                raise Uncertain("La fenêtre du client n'est plus au premier plan.")
        bench.guard = guard
        real_focus = desktop.focus

        def focus(target):
            real_focus(target)
            if not desktop.focus_error:
                bench.window = fx.window()
        desktop.focus = focus

    def test_without_the_option_a_background_window_is_not_read(self):
        self.background()
        cycle = self.control.maintain_once()
        self.assertEqual((cycle.status, cycle.reason), ("none", "read_failed"))
        self.assertNotIn(("focus",), self.log)
        self.assertEqual(self.sent(), [])

    def test_a_background_window_is_focused_then_read_then_decided_then_input(self):
        self.background()
        cycle = self.control.maintain_once(focus=True)
        self.assertEqual((cycle.status, cycle.action), ("resolved", "pause_exit"))
        self.assertEqual(self.log.count(("focus",)), 1)  # un seul focus : celui de la lecture
        first_grab = next(i for i, event in enumerate(self.log) if event[0] == "grab")
        self.assertLess(self.log.index(("focus",)), first_grab)
        self.assertLess(first_grab, self.log.index(("key", ESCAPE, True)))
        self.assertEqual(self.sent(), [("key", ESCAPE, True), ("key", ESCAPE, False)])
        self.assertIn(("focus", ""), self.kinds())

    def test_a_refused_focus_is_refused_without_input_or_consumed_attempt(self):
        self.background()
        self.desktop.focus_error = "Windows did not grant focus to Minecraft."
        cycle = self.control.maintain_once(focus=True)
        self.assertEqual((cycle.status, cycle.reason), ("refused", "focus_failed"))
        self.assertEqual(self.sent(), [])
        self.assertEqual([e for e in self.log if e[0] == "grab"], [])
        self.assertIsNone(self.control.maintenance.pause)
        self.assertIn(("focus_failed", ""), self.kinds())
        self.desktop.focus_error = None  # tentative non consommée : le cycle suivant peut aboutir
        self.assertEqual(self.control.maintain_once(focus=True).status, "resolved")

    def test_an_already_foreground_window_is_not_focused(self):
        self.build(PAUSE, cursor=CursorState(True, (640, 360)))
        self.react(ESCAPE, to=WORLD)
        self.assertEqual(self.control.maintain_once(focus=True).status, "resolved")
        self.assertNotIn(("focus",), self.log)

    def test_the_stop_flag_prevents_focus_and_input(self):
        self.background()
        self.desktop.stop_file = True
        with self.assertRaises(Stopped):
            self.control.maintain_once(focus=True)
        self.assertEqual(self.log, [])

    def test_a_minimized_window_is_neither_focused_nor_read(self):
        self.background()
        self.desktop.minimized = True
        cycle = self.control.maintain_once(focus=True)
        self.assertEqual((cycle.status, cycle.reason), ("none", "window_minimized"))
        self.assertEqual(self.log, [])

    def test_a_changed_window_identity_is_refused(self):
        self.background()
        self.desktop.pid = 1
        cycle = self.control.maintain_once(focus=True)
        self.assertEqual((cycle.status, cycle.reason), ("refused", "window_changed"))
        self.assertEqual(self.log, [])

    def test_foreground_lost_after_the_focus_is_refused_not_refocused(self):
        self.background()
        # Le focus aboutit, mais la lecture montre déjà une fenêtre redevenue au second plan (lecture permissive).
        self.bench.guard = lambda: None

        def focus(target):
            self.log.append(("focus",))
            self.bench.window = fx.window(foreground=False)
        self.desktop.focus = focus
        cycle = self.control.maintain_once(focus=True)
        self.assertEqual((cycle.status, cycle.reason), ("refused", "focus_lost"))
        self.assertEqual(self.log.count(("focus",)), 1)
        self.assertEqual(self.sent(), [])

    def test_no_focus_during_the_plan_and_one_per_cycle(self):
        self.background()
        self.control.maintain_once(focus=True)
        self.assertEqual(self.log.count(("focus",)), 1)
        first = self.log.index(("key", ESCAPE, True))
        self.assertNotIn(("focus",), self.log[first:])
        self.desktop.foreground, self.bench.window = False, fx.window(foreground=False)
        self.control.maintain_once(focus=True)
        self.assertEqual(self.log.count(("focus",)), 2)  # un focus par cycle, pas plus


LOOK_SPEC = fx.F3Spec(position=(100.5, 65.0, 100.5), yaw=-90.0, pitch=30.0, target=None)
CLICK_SLOT = 1
OTHER_SLOTS = [None, ("minecraft:coal", 9)] + [None] * 61


class ClickCase(unittest.TestCase):
    """Clic de menu gardé de bout en bout : ``ScreenControl.click_slot`` sur un coffre qui suit le curseur simulé.
    Grabs de la source : 1 (plan de déplacement), 2 et 3 (trames survolées), 4 (trame de l'appui)."""

    def build(self, *, slots=None, title=None, **source_options):
        scene = fx.menu_scene(fx.menu_frame("chest27", slots=slots, title=title), SPEC)
        self.bench = fx.ReportBench(scene, QWERTY, CursorState(True, scene.truth["park"]))
        self.clock, self.log, self.tripped = self.bench.clock, [], []
        self.desktop = fx.FakeDesktop(self.clock, log=self.log)
        self.source = fx.HoverSource(self.clock, SPEC, slots=slots, title=title, log=self.log, **source_options)
        self.desktop.on_input = self.follow
        inputs = fx.screen_inputs(self.desktop, self.source, clock=self.clock, tripped=self.tripped)
        self.control = ScreenControl(self.bench.adapter, inputs)
        self.read = self.bench.read()
        self.source.seq = self.bench.seq
        return self.control

    def follow(self, event):
        if event[0] == "point":
            self.source.cursor = CursorState(True, (event[1], event[2]))

    def buttons(self):
        return [event for event in self.log if event[0] == "button"]

    def after_the_last_move(self):
        last = max(index for index, event in enumerate(self.log) if event[0] == "point")
        return self.log[last + 1:]

    def refused(self, code, *, emitted=False):
        """Refus de la garde (``InputRefused``) ou échec de l'exécuteur (``InputAborted``, avec ``emitted``)."""
        with self.assertRaises(InputRefused) as caught:
            self.control.click_slot(self.read, CLICK_SLOT)
        self.assertEqual((caught.exception.code, getattr(caught.exception, "emitted", False)), (code, emitted))
        return caught.exception


class TestClickSlot(ClickCase):
    def test_the_guarded_click_moves_once_then_presses_once_without_moving_the_cursor_after_the_guard(self):
        self.build()
        center = self.read.interface.layout.slots[CLICK_SLOT].center
        outcome = self.control.click_slot(self.read, CLICK_SLOT)
        self.assertEqual([e[1:] for e in self.log if e[0] == "point"], [center])  # un seul passage du pointeur
        self.assertEqual(self.buttons(), [("button", LEFT_BUTTON, True), ("button", LEFT_BUTTON, False)])
        self.assertEqual({event[0] for event in self.after_the_last_move()}, {"grab", "button"})
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.control.inputs.holds.owned(), ())
        record = self.control.last_click
        self.assertTrue(record.completed)
        self.assertEqual((record.attempt.slot, record.attempt.frames), (CLICK_SLOT, 3))
        self.assertIs(self.control.last_input, outcome.report)
        # Le séquenceur ne conclut pas : la preuve exige une lecture postérieure à l'appui (``Expectation``).
        self.assertGreater(record.attempt.expectation().not_before, outcome.report.started_at)

    def test_interface_closed_between_the_reading_and_the_click_sends_no_button(self):
        self.build()
        self.source.on_grab = lambda source, n: setattr(source, "world", n >= 3)
        self.refused("interface_closed")
        self.assertEqual(self.buttons(), [])
        self.assertIsNone(self.control.last_click)

    def test_interface_closed_on_the_executors_own_frame_sends_no_button(self):
        self.build()
        self.source.on_grab = lambda source, n: setattr(source, "world", n >= 4)
        self.refused("interface_closed")
        self.assertEqual(self.buttons(), [])
        self.assertEqual(self.desktop.down, set())
        self.assertIsNone(self.control.last_click)

    def test_a_confirmation_frame_that_is_too_old_sends_no_button(self):
        for late in ({3: 0.3}, {4: 0.3}):
            with self.subTest(late=late):
                self.build()
                self.source.late = late
                self.refused("stale_capture")
                self.assertEqual(self.buttons(), [])

    def test_a_modified_thumbnail_sends_no_button(self):
        self.build()
        self.source.on_grab = lambda source, n: setattr(source, "slots", OTHER_SLOTS if n >= 2 else None)
        self.refused("frames_discordant")  # intérieur différent de la référence garée sous le voile
        self.build()
        self.source.on_grab = lambda source, n: setattr(source, "slots", OTHER_SLOTS if n >= 4 else None)
        self.refused("frames_discordant")
        self.assertEqual(self.buttons(), [])

    def test_release_after_a_failed_button_up_and_no_second_click(self):
        self.build()
        self.desktop.fail_on, self.desktop.fail_mode = 2, "before"  # 1 déplacement, puis appui (1) et relâchement (2)
        error = self.refused("send_failed", emitted=True)
        self.assertEqual(error.release_errors, ())
        self.assertEqual(self.desktop.down, set())
        self.assertEqual([e[2] for e in self.buttons()], [True, False, False])  # relâchement relancé une fois
        self.assertFalse(self.control.last_click.completed)  # tentative consommée, jamais rejouée
        self.assertEqual(self.after_the_last_move()[-1], ("button", LEFT_BUTTON, False))

    def test_f8_during_the_click_releases_the_button(self):
        self.build()

        def stop_on_press(event):
            self.follow(event)
            if event == ("button", LEFT_BUTTON, True):
                self.desktop.stop_file = True
        self.desktop.on_input = stop_on_press
        with self.assertRaises(InputStopped) as caught:
            self.control.click_slot(self.read, CLICK_SLOT)
        self.assertTrue(caught.exception.emitted)
        self.assertIsNotNone(caught.exception.attempt)
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.control.inputs.holds.owned(), ())
        self.assertEqual(self.buttons()[-1], ("button", LEFT_BUTTON, False))
        self.assertFalse(self.control.last_click.completed)

    def test_focus_lost_after_the_guard_sends_no_second_input_and_releases(self):
        self.build()
        self.desktop.on_input = lambda event: (self.follow(event),
                                               setattr(self.desktop, "lost_focus_at", 0.0)
                                               if event == ("button", LEFT_BUTTON, True) else None)
        with self.assertRaises(InputAborted) as caught:
            self.control.click_slot(self.read, CLICK_SLOT)
        self.assertEqual(caught.exception.code, "focus_lost")
        self.assertEqual(self.desktop.down, set())

    def test_shift_click_keeps_shift_around_the_click(self):
        self.build()
        self.control.click_slot(self.read, CLICK_SLOT, shift=True)
        tail = [event for event in self.after_the_last_move() if event[0] != "grab"]
        self.assertEqual(tail, [("key", SHIFT, True), ("button", LEFT_BUTTON, True), ("button", LEFT_BUTTON, False),
                                ("key", SHIFT, False)])
        self.assertEqual(self.desktop.down, set())

    def test_the_policy_and_the_style_come_from_the_observer_and_a_lax_policy_is_refused(self):
        from minecraftia.screen_policy import ScreenPolicy
        self.build()
        self.control.policy = ScreenPolicy(require_parked_recheck=False)
        with self.assertRaises(InputRefused) as caught:
            self.control.click_slot(self.read, CLICK_SLOT)
        self.assertEqual(caught.exception.code, "policy_not_strict")
        self.assertEqual(self.log, [])

    def test_click_is_not_a_published_capability_yet(self):
        self.build()
        self.assertNotIn("click_slot", self.control.capabilities)
        self.assertEqual(self.control.capabilities, ())


class StackCase(unittest.TestCase):
    """Prise et pose avec ``ScreenControl`` sur un coffre simulé (``ChestGame``), horloge simulée : mêmes entrées que la
    garde du clic, plus le stationnement et la preuve par lecture distincte."""

    def build(self, *, mode="normal", **options):
        from minecraftia.screen_adapter import ScreenAdapter

        self.clock, self.log, self.tripped = fx.FakeClock(100.0), [], []
        self.source = fx.HoverSource(self.clock, SPEC, log=self.log)
        self.game = fx.ChestGame(self.source, mode=mode, world=False)
        self.source.cursor = CursorState(True, self.source.centers[13])
        adapter = ScreenAdapter(self.source, QWERTY, fx.reader_config(QWERTY), clock=self.clock,
                                sleep=self.clock.advance, burst_gap=0.002, session_prefix="scr-stack")
        self.desktop = fx.FakeDesktop(self.clock, log=self.log)
        self.desktop.on_input = self.game
        inputs = fx.screen_inputs(self.desktop, self.source, clock=self.clock, tripped=self.tripped)
        self.control = ScreenControl(adapter, inputs, **options)
        return self.control

    def left_presses(self):
        return [e for e in self.log if e == ("button", LEFT_BUTTON, True)]


class TestStack(StackCase):
    def test_pickup_then_place_are_proven_by_distinct_readings_after_parking(self):
        self.build()
        taken = self.control.pickup_slot(1)
        self.assertEqual((taken.status, taken.reason, taken.effect), ("done", "pickup_done", "expected"))
        self.assertEqual(self.control.carried, ("minecraft:cobblestone", 64))
        self.assertIsNone(self.control.stack_pending)
        placed = self.control.place_slot(5)
        self.assertEqual((placed.status, placed.reason), ("done", "place_done"))
        self.assertIsNone(self.control.carried)
        self.assertEqual(self.game.effects, [("pickup", 1, ("minecraft:cobblestone", 64)),
                                             ("place", 5, ("minecraft:cobblestone", 64))])
        self.assertEqual(len(self.left_presses()), 2)
        self.assertEqual(self.desktop.down, set())
        self.assertIs(self.control.last_stack, placed)
        # La preuve vient d'une lecture postérieure au clic : jamais du clic lui-même.
        proof = [e for e in self.control.journal if e.kind == "verification" and e.action == "pickup_stack"]
        self.assertEqual([e.effect for e in proof], ["expected"])

    def test_the_carried_stack_given_by_the_caller_is_checked_not_assumed(self):
        self.build()
        self.source.carried = ("minecraft:cobblestone", 64)  # pile déjà portée avant la session, objet non lisible
        self.source.slots[1] = None
        self.source.cursor = CursorState(True, self.source.park)
        refused = self.control.place_slot(5, carried=("minecraft:cobblestone", 0))
        self.assertEqual((refused.status, refused.reason), ("refused", "stack_precondition"))
        self.assertEqual(self.left_presses(), [])
        done = self.control.place_slot(5, carried=("minecraft:cobblestone", 64))
        self.assertEqual((done.status, done.reason), ("done", "place_done"))

    def test_a_precondition_failure_sends_nothing(self):
        self.build()
        for call in (lambda: self.control.pickup_slot(2), lambda: self.control.place_slot(5)):
            result = call()
            self.assertEqual((result.status, result.reason), ("refused", "stack_precondition"))
        self.assertEqual([e for e in self.log if e[0] in ("button", "key", "move")], [])

    def test_a_click_without_effect_is_absent_after_two_readings_and_never_repeated(self):
        self.build(mode="ignore")
        result = self.control.pickup_slot(1)
        self.assertEqual((result.status, result.reason, result.effect), ("absent", "pickup_absent", "absent"))
        self.assertEqual(len(self.left_presses()), 1)
        self.assertIsNotNone(self.control.suspended)
        self.assertEqual(self.control.pickup_slot(1).status, "suspended")
        self.assertEqual(len(self.left_presses()), 1)
        self.control.resume_maintenance()  # l'opérateur tranche : la tentative reste consommée, sans preuve attendue
        self.assertIsNone(self.control.stack_pending)

    def test_another_state_suspends_without_a_second_click(self):
        self.build(mode="swap")
        result = self.control.pickup_slot(1)
        self.assertEqual((result.status, result.reason), ("suspended", "other_state"))
        self.assertEqual(len(self.left_presses()), 1)
        self.assertEqual(self.control.carried, None)

    def test_a_proof_that_never_settles_stays_pending_and_reconcile_only_reads(self):
        self.build(max_rereads=1)
        self.source.on_grab = None
        real = self.control._read_for_maintenance
        self.control._read_for_maintenance = lambda: None  # lecture impossible après le clic
        result = self.control.pickup_slot(1)
        self.assertEqual(result.status, "refused")  # avant le clic : aucune lecture, donc aucune entrée
        self.assertEqual(self.left_presses(), [])
        self.control._read_for_maintenance = real
        calls = []

        def unreadable_after_the_click():
            if self.left_presses():
                calls.append(True)
                return None
            return real()
        self.control._read_for_maintenance = unreadable_after_the_click
        result = self.control.pickup_slot(1)
        self.assertEqual(result.status, "unresolved")
        self.assertIsNotNone(self.control.stack_pending)
        self.assertEqual(self.control.pickup_slot(1).reason, "pending")
        self.control._read_for_maintenance = real
        clicks = len(self.left_presses())
        done = self.control.reconcile_stack()
        self.assertEqual((done.status, done.reason), ("done", "pickup_done"))
        self.assertEqual(len(self.left_presses()), clicks)  # relu seulement, jamais recliqué
        self.assertEqual(self.control.reconcile_stack().status, "none")

    def test_f8_during_the_click_leaves_the_proof_pending(self):
        self.build()

        def stop_on_press(event):
            self.game(event)
            if event == ("button", LEFT_BUTTON, True):
                self.desktop.stop_file = True
        self.desktop.on_input = stop_on_press
        with self.assertRaises(InputStopped) as caught:
            self.control.pickup_slot(1)
        self.assertTrue(caught.exception.emitted)
        self.assertEqual(self.desktop.down, set())
        self.assertIsNotNone(self.control.stack_pending)
        self.assertEqual(self.control.stack_pending.expectation.action, "pickup_stack")

    def test_the_default_planner_runs_only_the_qualified_actions(self):
        self.build(qualified={"close"})
        escape = SimpleNamespace(label="close")
        self.control.validate(escape, None)
        with self.assertRaises(InputRefused) as caught:
            self.control.validate(SimpleNamespace(label="open"), None)
        self.assertEqual(caught.exception.code, "not_qualified")
        with self.assertRaises(InputRefused):
            self.control.execute(SimpleNamespace(label="open"), None)
        self.assertEqual([e for e in self.log if e[0] in ("button", "key")], [])
        self.control.execute(escape, None)
        self.assertEqual([e for e in self.log if e[0] == "key"], [("key", ESCAPE, True), ("key", ESCAPE, False)])


class TestTransfer(StackCase):
    """Maj + clic gardé d'une pile entière (E6.5) avec ``ScreenControl.transfer_slot`` sur un coffre simulé
    (``ChestGame`` : fusion dans les piles identiques puis première case vide, ordre inversé vers le joueur)."""

    def inputs(self):
        return [e for e in self.log if e[0] in ("button", "key")]

    def anonymous(self):
        self.control.observer.config = dataclasses.replace(self.control.observer.config, icons=NullIconReader())
        self.source.matching_stack_sprites = True

    def test_a_whole_stack_goes_to_the_other_inventory_and_is_proven_by_a_distinct_parked_reading(self):
        self.build()
        done = self.control.transfer_slot(1)
        self.assertEqual((done.status, done.reason, done.effect, done.action), ("done", "transfer_done", "expected",
                                                                                "transfer_exact"))
        self.assertEqual(self.game.effects, [("shift", 1, ("minecraft:cobblestone", 64), 64)])
        self.assertIsNone(self.source.slots[1])
        self.assertEqual(self.source.slots[62], ("minecraft:cobblestone", 64))  # case de la barre, ordre inversé
        self.assertEqual(self.inputs(), [("key", SHIFT, True), ("button", LEFT_BUTTON, True),
                                         ("button", LEFT_BUTTON, False), ("key", SHIFT, False)])
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.control.inputs.holds.owned(), ())
        self.assertIsNone(self.control.stack_pending)
        self.assertIsNone(self.control.carried)
        self.assertIs(self.control.last_stack, done)
        proof = [e for e in self.control.journal if e.kind == "verification" and e.action == "transfer_exact"]
        self.assertEqual([e.effect for e in proof], ["expected"])  # une lecture postérieure au clic, jamais le clic

    def test_a_deposit_and_a_merge_into_identical_stacks_are_exact(self):
        self.build()
        done = self.control.transfer_slot(27)
        self.assertEqual((done.status, done.reason), ("done", "transfer_done"))
        self.assertEqual(self.source.slots[0], ("minecraft:iron_ingot", 12))
        self.build()
        self.source.slots[40], self.source.slots[41] = ("minecraft:cobblestone", 50), ("minecraft:cobblestone", 20)
        done = self.control.transfer_slot(1)  # taille maximale de pile inconnue : la répartition n'est pas prouvable
        self.assertEqual((done.status, done.reason), ("refused", "stack_precondition"), done)
        self.assertEqual(self.left_presses(), [])
        self.source.slots[40], self.source.slots[41] = ("minecraft:cobblestone", 20), None
        self.source.slots[1] = ("minecraft:cobblestone", 10)  # 20 + 10 tient avec certitude (pile de 64 vue ailleurs)
        self.source.slots[5] = ("minecraft:cobblestone", 64)
        done = self.control.transfer_slot(1)
        self.assertEqual((done.status, done.reason), ("done", "transfer_done"), done)
        self.assertEqual(self.source.slots[40], ("minecraft:cobblestone", 30))
        self.assertEqual(len(self.left_presses()), 1)

    def test_an_anonymous_stack_is_proven_by_quantity_and_matching_picture(self):
        self.build()
        self.anonymous()
        done = self.control.transfer_slot(1)
        self.assertEqual((done.status, done.reason), ("done", "transfer_done"), done)
        self.assertEqual(len(self.left_presses()), 1)

    def test_a_carried_stack_or_a_full_destination_is_refused_without_any_input(self):
        self.build()
        self.source.carried = ("minecraft:coal", 3)
        self.source.cursor = CursorState(True, self.source.park)
        refused = self.control.transfer_slot(1)
        self.assertEqual((refused.status, refused.reason), ("refused", "stack_precondition"))
        self.assertEqual(self.inputs(), [])
        self.build()
        for index in range(27, 63):
            self.source.slots[index] = ("minecraft:stick", 7)
        full = self.control.transfer_slot(1)
        self.assertEqual((full.status, full.reason), ("refused", "destination_full"))
        self.assertEqual(self.inputs(), [])
        self.assertIsNone(self.control.stack_pending)
        self.assertIsNone(self.control.suspended)

    def test_a_predicted_remainder_refuses_the_exact_transfer_without_any_input(self):
        # Constat en jeu (10.53) : taille de pile qualifiée, destination sans case vide, une seule pile identique
        # à compléter : la prévision laisse un reste dans la source, le transfert exact est refusé avant toute entrée.
        self.build()
        for index in range(27, 63):
            self.source.slots[index] = ("minecraft:stick", 7)
        self.source.slots[40] = ("minecraft:cobblestone", 56)
        self.source.slots[1] = ("minecraft:cobblestone", 16)
        with mock.patch("minecraftia.screen_actions.qualified_stack_limit", return_value=64), \
                mock.patch.object(self.control, "_client_version", return_value="1.20.6"):
            refused = self.control.transfer_slot(1)
        self.assertEqual((refused.status, refused.reason), ("refused", "destination_full"), refused)
        self.assertIn("Seuls 8 sur 16", self.control.last_refusal_detail)
        self.assertEqual(self.inputs(), [])
        self.assertIsNone(self.control.stack_pending)
        self.assertIsNone(self.control.suspended)

    def test_the_guard_refuses_without_input_when_the_menu_closes_between_the_reading_and_the_click(self):
        self.build()
        self.source.hide_in_world = False
        self.source.on_grab = lambda source, n: setattr(
            source, "world", len([e for e in self.log if e[0] == "point"]) >= 1)
        result = self.control.transfer_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "interface_closed"))
        self.assertEqual(self.inputs(), [])  # ni Maj ni bouton
        self.assertIsNone(self.control.stack_pending)

    def test_a_stale_capture_sends_neither_shift_nor_button(self):
        self.build()
        real = self.source.grab

        def slow(*, not_before=0.0):
            frame = real(not_before=not_before)
            if len([e for e in self.log if e[0] == "point"]) >= 1:
                self.clock.advance(0.3)
            return frame
        self.source.grab = slow
        result = self.control.transfer_slot(1)
        self.assertEqual((result.status, result.reason), ("refused", "stale_capture"))
        self.assertEqual(self.inputs(), [])

    def test_a_partial_transfer_suspends_and_nothing_is_resent(self):
        self.build(mode="partial")
        result = self.control.transfer_slot(1)
        self.assertEqual((result.status, result.reason), ("suspended", "transfer_partial"), result)
        self.assertEqual(self.source.slots[1], ("minecraft:cobblestone", 32))
        self.assertEqual(len(self.left_presses()), 1)
        self.assertIsNotNone(self.control.suspended)
        self.assertEqual(self.control.transfer_slot(1).status, "suspended")
        self.assertEqual(len(self.left_presses()), 1)

    def test_a_click_without_effect_is_absent_after_two_readings_and_never_repeated(self):
        self.build(mode="ignore")
        result = self.control.transfer_slot(1)
        self.assertEqual((result.status, result.reason, result.effect), ("absent", "transfer_absent", "absent"))
        self.assertEqual(len(self.left_presses()), 1)
        self.assertEqual(self.control.transfer_slot(1).status, "suspended")
        self.assertEqual(len(self.left_presses()), 1)

    def test_a_failed_release_keeps_the_proof_pending_and_reconcile_only_reads(self):
        self.build()

        def drop_the_button_release(event):
            self.game(event)
            if event == ("key", SHIFT, True):
                self.desktop.fail_on, self.desktop.failed = self.desktop.calls + 1, False

        self.desktop.on_input = drop_the_button_release
        with self.assertRaises(InputRefused) as caught:
            self.control.transfer_slot(1)
        self.assertTrue(caught.exception.emitted)
        self.assertEqual(self.desktop.down, set())  # Maj et bouton relâchés malgré l'échec
        self.assertEqual(self.inputs()[-1], ("key", SHIFT, False))
        self.assertEqual(len(self.left_presses()), 1)
        self.assertIsNotNone(self.control.stack_pending)
        self.assertEqual(self.control.transfer_slot(1).reason, "pending")
        done = self.control.reconcile_stack()
        self.assertEqual((done.status, done.reason), ("done", "transfer_done"), done)
        self.assertEqual(len(self.left_presses()), 1)  # relu seulement, jamais recliqué
        self.assertEqual(self.control.reconcile_stack().status, "none")

    def test_f8_during_the_click_releases_shift_and_the_button_and_leaves_the_proof_pending(self):
        self.build()

        def stop_on_press(event):
            self.game(event)
            if event == ("button", LEFT_BUTTON, True):
                self.desktop.stop_file = True
        self.desktop.on_input = stop_on_press
        with self.assertRaises(InputStopped) as caught:
            self.control.transfer_slot(1)
        self.assertTrue(caught.exception.emitted)
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.control.inputs.holds.owned(), ())
        self.assertEqual(self.control.stack_pending.expectation.action, "transfer_exact")
        self.assertEqual(len(self.left_presses()), 1)

    def test_the_catalogue_action_is_executed_only_when_qualified_and_resolved_to_a_whole_stack(self):
        from minecraftia.navigation import Action
        self.build()
        chest, player = tuple(self.source.slots[:27]), tuple(self.source.slots[27:])
        state = SimpleNamespace(chest_slots=chest, player_slots=player)
        take = Action("transfer_exact", direction="take", item="minecraft:cobblestone", quantity=64)
        with self.assertRaises(InputRefused) as caught:  # non qualifiée
            self.control.validate(take, state)
        self.assertEqual(caught.exception.code, "not_qualified")
        self.build(qualified={"transfer_exact"})
        self.control.validate(take, state)
        with self.assertRaises(InputRefused) as caught:  # pile partielle : refus avant toute entrée
            self.control.validate(Action("transfer_exact", direction="take", item="minecraft:cobblestone",
                                         quantity=10), state)
        self.assertEqual(caught.exception.code, "transfer_not_whole_stack")
        self.assertEqual(self.inputs(), [])
        self.control.execute(take, state)
        self.assertEqual(self.game.effects, [("shift", 1, ("minecraft:cobblestone", 64), 64)])
        self.assertIsNone(self.control.stack_pending)

    def test_an_unproven_catalogue_transfer_is_uncertain_and_a_refused_one_is_a_precondition(self):
        from minecraftia.navigation import Action
        self.build(qualified={"transfer_exact"}, mode="ignore")
        state = SimpleNamespace(chest_slots=tuple(self.source.slots[:27]), player_slots=tuple(self.source.slots[27:]))
        take = Action("transfer_exact", direction="take", item="minecraft:cobblestone", quantity=64)
        with self.assertRaises(Uncertain) as caught:
            self.control.execute(take, state)
        self.assertNotIsInstance(caught.exception, InputRefused)
        self.assertEqual(len(self.left_presses()), 1)
        with self.assertRaises(InputRefused) as caught:  # suspendu : aucune nouvelle entrée
            self.control.validate(take, state)
        self.assertEqual(caught.exception.code, "pending")
        self.build(qualified={"transfer_exact"})
        for index in range(27, 63):
            self.source.slots[index] = ("minecraft:stick", 7)
        state = SimpleNamespace(chest_slots=tuple(self.source.slots[:27]), player_slots=tuple(self.source.slots[27:]))
        with self.assertRaises(InputRefused) as caught:
            self.control.execute(take, state)
        self.assertEqual(caught.exception.code, "destination_full")
        self.assertEqual(self.inputs(), [])


class LookCase(unittest.TestCase):
    """Regard par impulsions vérifiées : la caméra simulée tourne avec le gain réel ``gain`` (degrés par count)."""

    def build(self, *, gain=(0.135, 0.135), deliver=True, profile=QWERTY, **options):
        scene = fx.world_scene(LOOK_SPEC)
        self.bench = fx.ReportBench(scene, profile, CursorState(False, None))
        self.clock, self.log, self.tripped = self.bench.clock, [], []
        self.desktop = fx.FakeDesktop(self.clock, log=self.log)
        self.source = fx.FakeFrameSource(self.clock, FRAME, log=self.log)
        self.camera = fx.SimCamera(self.bench, LOOK_SPEC, gain=gain, deliver=deliver)
        self.desktop.on_input = self.camera
        inputs = fx.screen_inputs(self.desktop, self.source, clock=self.clock, tripped=self.tripped)
        self.control = ScreenControl(self.bench.adapter, inputs, **options)
        return self.control

    def impulses(self):
        """Counts émis par impulsion (somme des pas relatifs entre deux lectures)."""
        return [entry.detail for entry in self.control.journal if entry.kind == "input"]

    def moves(self):
        return [event for event in self.log if event[0] == "move"]


class TestLook(LookCase):
    def test_estimated_gain_drives_the_one_movement_and_the_proof_measures_it(self):
        self.build()
        self.assertEqual(self.control.calibration().yaw.source, GainSource.ESTIMATED)
        result = self.control.look_by(3.0, -2.0)
        self.assertEqual((result.status, result.reason), ("aligned", "within_tolerance"))
        # Gain estimé : 3 degrés / 0,15 = 20 counts, 2 degrés / 0,15 = 13 counts : un seul mouvement les émet.
        self.assertEqual(result.impulses, 1)
        self.assertEqual(self.impulses()[0], "20 et -13 counts")
        aim = self.control.aim
        self.assertEqual((aim.yaw.source, aim.pitch.source), (GainSource.MEASURED, GainSource.MEASURED))
        self.assertAlmostEqual(aim.yaw.degrees_per_count, 0.135, delta=0.004)  # mesuré par F3, pas l'estimé 0,15
        self.assertEqual(result.gain, "measured")
        # Chaque impulsion est suivie d'une lecture distincte qui la prouve.
        kinds = [(e.kind, e.action) for e in self.control.journal]
        self.assertEqual(kinds.count(("verification", "look")), result.impulses)
        self.assertAlmostEqual(self.camera.yaw, -87.0, delta=0.5)
        self.assertAlmostEqual(self.camera.pitch, 28.0, delta=0.5)
        self.assertEqual(self.desktop.down, set())

    def test_a_given_start_saves_the_first_full_reading_but_not_the_proof(self):
        counts = []
        for given in (False, True):
            self.build()
            adapter = self.control.observer
            full = adapter.observe_report()
            self.clock.advance(2.0)  # comme après un appui : la lecture complète d'avant est trop vieille
            world, at = full.observation.world, self.clock()
            reduced = SimpleNamespace(position=world.position, yaw=world.yaw, pitch=world.pitch, captured_at=at)
            start = self.control._turn_start(reduced) if given else None
            if given:
                self.assertEqual((start.observation.captured_at, start.observation.seq), (at, full.observation.seq))
            reads, read = [], adapter.observe_report
            adapter.observe_report = lambda *a, read=read, reads=reads, **k: reads.append(1) or read(*a, **k)
            result = self.control.look_by(3.0, -2.0, start=start)
            self.assertEqual(result.status, "aligned")
            self.assertGreater(adapter.last_read.observation.seq, full.observation.seq)
            counts.append(len(reads))
        self.assertEqual(counts[1], counts[0] - 1)
        self.assertGreaterEqual(counts[1], 1)

    def test_no_start_is_built_without_a_full_reading_of_the_game_view(self):
        self.build()
        self.assertIsNone(self.control._turn_start(SimpleNamespace()))

    def test_a_large_turn_with_an_estimated_gain_measures_first_then_moves_once_on_the_measured_gain(self):
        self.build()
        result = self.control.look_by(30.0, 0.0)
        self.assertEqual((result.status, result.reason, result.impulses), ("aligned", "within_tolerance", 2))
        first, second = (int(text.split()[0]) for text in self.impulses()[:2])
        self.assertEqual(first, round(10.0 / 0.15))  # mouvement de mesure borné à 10 degrés, gain estimé
        measured = round(21.0 / 0.135)  # le reste (~21 degrés) se règle sur le gain mesuré, pas sur l'estimé (140)
        self.assertIn(second, (measured - 1, measured, measured + 1))
        self.assertEqual(self.control.aim.yaw.source, GainSource.MEASURED)

    def test_a_non_distinct_read_is_reread_without_a_second_impulse(self):
        import runtime.screen_control as module

        from minecraftia.screen_aim import verify_look
        calls = []

        def first_not_distinct(expectation, report, *args, **kwargs):
            calls.append(report.observation.seq)
            if len(calls) == 1:
                check = verify_look(expectation, report, *args, **kwargs)
                return type(check)(Effect.AMBIGUOUS, "not_distinct", "simulé", Next.REREAD, check.calibration)
            return verify_look(expectation, report, *args, **kwargs)
        self.build()
        with mock.patch.object(module, "verify_look", first_not_distinct):
            result = self.control.look_by(1.0, 0.0)
        self.assertEqual((result.status, result.reason), ("aligned", "within_tolerance"))
        self.assertEqual(result.impulses, 1)
        self.assertEqual(len(calls), 2)
        self.assertLess(calls[0], calls[1])

    def test_the_proof_read_waits_until_the_instant_required_by_the_proof(self):
        self.build(look_settle=0.0)
        result = self.control.look_by(1.0, 0.0)
        self.assertEqual((result.status, result.reason), ("aligned", "within_tolerance"))
        codes = [e.reason for e in self.control.journal if e.kind == "verification"]
        self.assertNotIn("not_distinct", codes)

    def test_a_null_rotation_sends_no_input_at_all(self):
        self.build()
        for dyaw, dpitch in ((0.0, 0.0), (0.3, -0.2)):
            result = self.control.look_by(dyaw, dpitch)
            self.assertEqual((result.status, result.reason, result.impulses), ("aligned", "within_tolerance", 0))
        self.assertEqual(self.moves(), [])

    def test_no_observed_rotation_is_absent_never_retried_and_withdraws_the_look(self):
        self.build(deliver=False)
        first = self.control.look_by(3.0, 0.0)
        self.assertEqual((first.status, first.reason, first.impulses), ("unverified", "raw_input_not_delivered", 1))
        self.assertEqual(len(self.moves()), 1)  # un seul mouvement (20 counts, un sous-pas), aucune répétition
        self.assertEqual(self.control.aim.undelivered, 1)
        second = self.control.look_by(3.0, 0.0)
        self.assertEqual((second.status, second.reason), ("unverified", "raw_input_not_delivered"))
        self.assertEqual(len(self.moves()), 2)
        third = self.control.look_by(3.0, 0.0)  # regard retiré pour ce profil : plus aucune entrée
        self.assertEqual((third.status, third.reason, third.impulses), ("refused", "raw_input_not_delivered", 0))
        self.assertEqual(len(self.moves()), 2)

    def drop_first_move(self):
        """Client qui ignore le premier mouvement relatif reçu (après la fermeture d'un écran, constaté en 10.103)."""
        dropped = []

        def game(event):
            if event[0] == "move" and not dropped:
                dropped.append(event)
                return
            self.camera(event)
        self.desktop.on_input = game
        return dropped

    def test_without_priming_a_dropped_first_move_leaves_the_look_unverified(self):
        self.build()
        self.drop_first_move()
        result = self.control.look_by(3.0, 0.0)
        self.assertEqual((result.status, result.reason), ("unverified", "raw_input_not_delivered"))

    def test_priming_absorbs_the_dropped_first_move_then_the_look_is_proven(self):
        self.build(prime_mouse=True)
        dropped = self.drop_first_move()
        result = self.control.look_by(3.0, 0.0)
        self.assertEqual((result.status, result.reason), ("aligned", "within_tolerance"), result)
        self.assertEqual(dropped, [("move", 1, 0)])  # l'amorce d'un count, perdue sans dommage
        self.assertEqual(result.impulses, 1)  # l'amorce ne compte pas comme une impulsion de regard
        self.assertEqual([e.reason for e in self.control.journal if e.kind == "prime"], ["mouse_prime"])
        self.assertAlmostEqual(self.camera.yaw, -87.0, delta=0.5)
        self.assertEqual(self.control.aim.undelivered, 0)
        self.assertEqual(self.desktop.down, set())

    def test_a_delivered_prime_is_harmless_the_target_stays_the_one_of_the_call(self):
        self.build(prime_mouse=True)
        result = self.control.look_by(3.0, 0.0)
        self.assertEqual((result.status, result.reason), ("aligned", "within_tolerance"), result)
        self.assertEqual(self.camera.moves[0], (1, 0))
        self.assertAlmostEqual(self.camera.yaw, -87.0, delta=0.5)  # cible relative à l'orientation d'avant l'amorce

    def test_priming_happens_once_then_again_only_after_a_screen_was_read(self):
        self.build(prime_mouse=True)
        self.control.look_by(3.0, 0.0)
        self.control.look_by(-3.0, 0.0)
        primes = [e for e in self.control.journal if e.kind == "prime"]
        self.assertEqual(len(primes), 1)
        self.control.observer.last_menu_seq = self.control.observer.last_read.observation.seq  # un menu a été lu
        self.control.inputs.last_input_end = None  # la vue de jeu est relue après le menu
        self.control.look_by(3.0, 0.0)
        self.assertEqual(len([e for e in self.control.journal if e.kind == "prime"]), 2)

    def test_a_menu_read_by_the_adapter_records_its_sequence(self):
        self.build()
        self.assertIsNone(self.bench.adapter.last_menu_seq)
        self.control.look_by(3.0, 0.0)
        self.assertIsNone(self.bench.adapter.last_menu_seq)  # vue de jeu seulement

    def test_a_prime_interrupted_by_f8_raises_and_releases_everything(self):
        self.build(prime_mouse=True)

        def stop_on_first_move(event):
            if event[0] == "move":
                self.desktop.stop_file = True
            self.camera(event)
        self.desktop.on_input = stop_on_first_move
        with self.assertRaises(InputStopped):
            self.control.look_by(3.0, 0.0)
        self.assertEqual(self.desktop.down, set())
        self.assertEqual([e.reason for e in self.control.journal if e.kind == "aborted"][:1], ["stopped"])

    def test_unreadable_f3_refuses_the_look_without_any_input(self):
        self.build()
        self.bench.fixture = fx.world_scene(LOOK_SPEC, f3=False)
        result = self.control.look_by(3.0, 0.0)
        self.assertEqual((result.status, result.reason, result.impulses), ("refused", "f3_closed", 0))
        self.assertEqual(self.moves(), [])

    def test_f3_lost_after_the_impulse_means_the_rotation_is_not_proven_and_nothing_follows(self):
        self.build()
        original = self.camera.publish

        def lose_f3():
            original()
            if self.camera.moves:
                self.bench.fixture = fx.world_scene(LOOK_SPEC, f3=False)
        self.camera.publish = lose_f3
        result = self.control.look_by(3.0, 0.0)
        self.assertEqual((result.status, result.reason, result.impulses), ("unverified", "f3_closed", 1))
        self.assertEqual(len(self.moves()), 1)

    def test_unknown_mouse_settings_remove_the_look(self):
        self.build(profile=fx.fictive_profile())
        result = self.control.look_by(3.0, 0.0)
        self.assertEqual((result.status, result.reason), ("refused", "unknown_mouse_settings"))
        self.assertEqual(self.moves(), [])

    def test_f8_during_a_look_releases_and_stops(self):
        self.build()

        def stop_after_move(event):
            self.camera(event)
            if event[0] == "move":
                self.desktop.stop_file = True
        self.desktop.on_input = stop_after_move
        with self.assertRaises(InputStopped) as caught:
            self.control.look_by(3.0, 0.0)
        self.assertTrue(caught.exception.emitted)
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.control.inputs.holds.owned(), ())
        self.assertEqual((self.control.last_look.status, self.control.last_look.reason),
                         ("interrupted", "stopped"))

    def test_the_movement_budget_is_bounded(self):
        from minecraftia.screen_aim import AimLimits
        self.build(gain=(0.135 * 1.2, 0.135))  # gain réel 20 % au-dessus de l'estimé
        result = self.control.look_by(15.0, 0.0, limits=AimLimits(max_corrections=0))
        self.assertEqual((result.status, result.reason, result.impulses), ("unaligned", "max_impulses", 1))
        self.build(gain=(0.135 * 1.2, 0.135))
        result = self.control.look_by(15.0, 0.0, limits=AimLimits(max_impulses=1))
        self.assertEqual((result.status, result.reason, result.impulses), ("unaligned", "max_impulses", 1))

    def test_pitch_beyond_the_stop_is_refused(self):
        self.build()
        result = self.control.look_by(0.0, 70.0)  # 30 + 70 > 89
        self.assertEqual((result.status, result.reason, result.impulses), ("refused", "pitch_limit", 0))
        self.assertEqual(self.moves(), [])

    def test_invalid_degrees_are_refused(self):
        self.build()
        for bad in (float("nan"), float("inf"), 1000.0, "3"):
            with self.assertRaises(Uncertain):
                self.control.look_by(bad, 0.0)

    def test_the_calibration_is_saved_as_measured_and_reloaded_only_for_the_same_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "reports" / "aim.json"
            self.build(aim_path=path)
            self.control.look_by(3.0, 0.0)
            saved = load_aim(path)
            self.assertEqual(saved.yaw.source, GainSource.MEASURED)
            self.assertEqual(saved.pitch.source, GainSource.ESTIMATED)  # l'axe vertical n'a pas été mesuré
            self.assertEqual(saved.source, GainSource.ESTIMATED)
            self.assertFalse(path.with_name("aim.json.tmp").exists())
            # Même réglage : la mesure est reprise ; autre sensibilité : retour à l'estimation.
            self.build(aim_path=path)
            self.assertEqual(self.control.calibration().yaw.source, GainSource.MEASURED)
            text = (ROOT / "tests" / "data" / "options_default_qwerty.txt").read_text(encoding="utf-8")
            other = fx.options_profile("", text=text.replace("mouseSensitivity:0.5", "mouseSensitivity:0.8"))
            self.build(aim_path=path, profile=other)
            self.assertEqual(self.control.calibration().yaw.source, GainSource.ESTIMATED)

    def test_corrupt_or_missing_calibration_files_fall_back_to_the_estimate(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "aim.json"
            self.assertIsNone(load_aim(path))
            self.assertIsNone(load_aim(None))
            path.write_text("{pas du json", encoding="utf-8")
            self.assertIsNone(load_aim(path))
            path.write_text('{"format": 9}', encoding="utf-8")
            self.assertIsNone(load_aim(path))
            save_aim(None, None)  # sans chemin, rien n'est écrit
            self.build(aim_path=path)
            self.assertEqual(self.control.calibration().yaw.source, GainSource.ESTIMATED)


def measured_calibration(profile=QWERTY, yaw=0.135, pitch=0.135):
    from minecraftia.screen_aim import AimCalibration, AxisGain, calibration_key
    return AimCalibration(calibration_key(profile), AxisGain(yaw, GainSource.MEASURED, (yaw,)),
                          AxisGain(pitch, GainSource.MEASURED, (pitch,)))


class TestSingleMovement(LookCase):
    """« Regard en un mouvement » : un seul mouvement continu calculé par le gain, une lecture, au plus deux
    corrections. Mesures en simulation (horloge simulée) : lectures F3 et durée."""

    def build(self, *, calibrated=True, **kwargs):
        control = super().build(**kwargs)
        if calibrated:
            control.aim = measured_calibration(kwargs.get("profile", QWERTY))
        self.reads = 0
        original = control._read_for_maintenance

        def counted(*args, **options):
            self.reads += 1
            return original(*args, **options)
        control._read_for_maintenance = counted
        return control

    def turn(self, dyaw, dpitch=0.0, **options):
        started = self.clock()
        result = self.control.look_by(dyaw, dpitch, **options)
        return result, self.clock() - started

    def test_a_right_gain_turns_90_degrees_in_one_movement_and_one_proof_read(self):
        self.build()
        result, _ = self.turn(90.0)
        self.assertEqual((result.status, result.reason, result.impulses), ("aligned", "within_tolerance", 1))
        self.assertEqual(self.reads, 2)  # lecture initiale + une seule lecture après le mouvement
        self.assertEqual(self.impulses(), ["667 et 0 counts"])
        self.assertEqual(len(self.moves()), 7)  # 667 counts en sous-pas de 96 (entrée brute), sans lecture entre eux
        grabs_between = [e[0] for e in self.log]
        self.assertEqual(grabs_between.count("grab"), 1)  # une seule capture de confirmation, avant le premier sous-pas
        self.assertAlmostEqual(self.camera.yaw, 0.0, delta=0.5)
        self.assertEqual(self.desktop.down, set())

    def test_a_half_turn_stays_one_bounded_movement_by_the_short_path(self):
        self.build()
        result, _ = self.turn(180.0)
        self.assertEqual((result.status, result.impulses), ("aligned", 1))
        self.assertEqual(self.reads, 2)
        self.assertAlmostEqual(self.camera.yaw, 90.0, delta=0.5)  # -90 + 180, borné à un seul mouvement

    def test_the_yaw_around_180_takes_the_short_way(self):
        self.build()
        self.camera.yaw = 170.0
        self.camera.publish()
        result, _ = self.turn(40.0)  # 170 -> -150 : par +180, pas par -320
        self.assertEqual((result.status, result.impulses), ("aligned", 1))
        self.assertTrue(all(move[0] >= 0 for move in self.camera.moves))
        self.assertAlmostEqual(self.camera.yaw, -150.0, delta=0.5)
        self.build()
        self.camera.yaw = -170.0
        self.camera.publish()
        result, _ = self.turn(-40.0)
        self.assertEqual((result.status, result.impulses), ("aligned", 1))
        self.assertTrue(all(move[0] <= 0 for move in self.camera.moves))
        self.assertAlmostEqual(self.camera.yaw, 150.0, delta=0.5)

    def test_a_wrong_gain_by_10_to_20_percent_takes_one_or_two_corrections(self):
        for factor, most in ((1.1, 2), (0.9, 2), (1.2, 3), (0.8, 3)):
            with self.subTest(factor=factor):
                self.build(gain=(0.135 * factor, 0.135))
                result, _ = self.turn(90.0)
                self.assertEqual((result.status, result.reason), ("aligned", "within_tolerance"))
                self.assertGreaterEqual(result.impulses, 2)
                self.assertLessEqual(result.impulses, most)  # le mouvement puis 1 à 2 corrections
                self.assertEqual(self.reads, 1 + result.impulses)  # une lecture après chaque mouvement
                self.assertAlmostEqual(self.camera.yaw, 0.0, delta=0.5)

    def test_the_corrections_are_short(self):
        self.build(gain=(0.135 * 1.1, 0.135))
        self.turn(90.0)
        counts = [int(text.split()[0]) for text in self.impulses()]
        self.assertGreater(counts[0], 600)
        self.assertTrue(all(abs(count) < 150 for count in counts[1:]))

    def test_it_fails_after_two_corrections_without_a_fourth_movement(self):
        multipliers = iter((1.25, 0.9, 1.15, 1.0, 1.0))  # une caméra dont le gain change à chaque mouvement
        self.build()
        started, real_call = [], self.camera.__call__

        def changing(event):
            if event[0] == "move":
                key = len([e for e in self.control.journal if e.kind == "decision"])
                if key not in started:  # premier sous-pas d'un nouveau mouvement
                    started.append(key)
                    self.camera.gain = (0.135 * next(multipliers), 0.135)
            real_call(event)
        self.desktop.on_input = changing
        result, _ = self.turn(90.0)
        self.assertEqual((result.status, result.reason), ("unaligned", "max_impulses"))
        self.assertEqual(result.impulses, 3)  # le mouvement et deux corrections, jamais un quatrième
        self.assertEqual(self.desktop.down, set())

    def quick_tracker(self, frozen=None):
        """Lecteur réduit de la caméra simulée : chaque lecture est une image distincte."""
        from dataclasses import replace

        def read():
            self.clock.advance(0.01)
            yaw, pitch = frozen or (self.camera.yaw, self.camera.pitch)
            world = self.control.observer.last_read.observation.world
            return SimpleNamespace(usable=True, position=world.position, yaw=replace(world.yaw, value=yaw),
                                   pitch=replace(world.pitch, value=pitch), captured_at=self.clock())
        return SimpleNamespace(read=read)

    def test_quick_readings_prove_the_turn_without_any_full_reading(self):
        self.build()
        tracker = self.quick_tracker()
        self.control.observer.observe_report()
        start = self.control._turn_start(tracker.read())
        before = self.reads
        result, _ = self.turn(90.0, start=start, quick=tracker)
        self.assertEqual((result.status, result.impulses), ("aligned", 1))
        self.assertEqual(self.reads, before)

    def test_quick_readings_that_never_turn_leave_the_look_unproven(self):
        self.build(deliver=False)
        tracker = self.quick_tracker()
        self.control.observer.observe_report()
        result, _ = self.turn(90.0, start=self.control._turn_start(tracker.read()), quick=tracker)
        self.assertEqual((result.status, result.impulses), ("unverified", 1))

    def test_an_unproven_movement_is_uncertain_and_never_resent(self):
        self.build(deliver=False)
        result, _ = self.turn(90.0)
        self.assertEqual((result.status, result.impulses), ("unverified", 1))
        self.assertEqual(len(self.moves()), 7)

    def test_focus_lost_between_two_sub_steps_stops_and_releases(self):
        self.build()
        self.desktop.lost_focus_at = self.clock() + 0.1  # pendant le mouvement (7 sous-pas de 10 ms)
        with self.assertRaises(InputAborted) as caught:
            self.turn(90.0)
        self.assertEqual(caught.exception.code, "focus_lost")
        self.assertTrue(caught.exception.emitted)
        self.assertTrue(0 < len(self.moves()) < 7, len(self.moves()))
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.control.inputs.holds.owned(), ())
        self.assertEqual(self.control.last_look.status, "interrupted")

    def test_the_stop_file_between_two_sub_steps_stops_and_releases(self):
        self.build()
        sent = []

        def stop_after_five(event):
            self.camera(event)
            if event[0] == "move":
                sent.append(event)
                self.desktop.stop_file = len(sent) >= 5
        self.desktop.on_input = stop_after_five
        with self.assertRaises(InputStopped):
            self.turn(90.0)
        self.assertEqual(len(self.moves()), 5)
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.control.last_look.reason, "stopped")

    def test_an_amplitude_beyond_the_bound_is_refused_before_any_input(self):
        from minecraftia.screen_aim import AimLimits
        self.build()
        result, _ = self.turn(90.0, limits=AimLimits(max_move_degrees=60.0))
        self.assertEqual((result.status, result.reason, result.impulses), ("refused", "move_too_large", 0))
        self.assertEqual(self.moves(), [])
        result, _ = self.turn(90.0, input_limits=InputLimits(move_max_counts=240))
        self.assertEqual((result.status, result.reason, result.impulses), ("refused", "move_too_large", 0))
        self.assertEqual(self.moves(), [])
        self.assertEqual(self.reads, 2)

    def test_the_movement_bounds_are_validated(self):
        for bad in ({"move_step_counts": 0}, {"move_max_counts": 10}, {"move_max_counts": 100000}):
            with self.assertRaises(InputRefused):
                InputLimits(**bad)

    def test_the_tolerance_is_not_widened_and_a_small_residual_is_corrected(self):
        self.build(gain=(0.135 * 1.02, 0.135))  # 2 % : 1,8 degré d'écart sur 90 degrés
        result, _ = self.turn(90.0)
        self.assertEqual(result.status, "aligned")
        self.assertLessEqual(abs(self.camera.yaw), 0.5)
        self.assertEqual(result.impulses, 2)

    def test_pitch_and_yaw_move_together_in_one_movement(self):
        self.build()
        result, _ = self.turn(60.0, -40.0)
        self.assertEqual((result.status, result.impulses), ("aligned", 1))
        self.assertAlmostEqual(self.camera.pitch, -10.0, delta=0.5)


class TestFactory(unittest.TestCase):
    def test_build_from_injected_parts_without_windows(self):
        clock = fx.FakeClock(100.0)
        source = fx.FakeFrameSource(clock, FRAME, hwnd=1001)
        desktop, monitor = fx.FakeDesktop(clock), FakeMonitor()
        profile = fx.fictive_profile()
        control = build_screen_control(1001, desktop=desktop, target=TARGET, monitor=monitor, source=source,
                                       profile=profile, font=fx.fictive_font(), start=False,
                                       qualified={"open"}, clock=clock, sleep=clock.advance)
        self.assertIsInstance(control, ScreenControl)
        self.assertIsInstance(control.observer, ScreenObserver)
        self.assertIs(control.inputs.source, source)
        self.assertIs(control.inputs.monitor, monitor)
        self.assertEqual(monitor.log, [])
        self.assertEqual(control.capabilities, ())  # rien d'observé : aucune capacité
        started = build_screen_control(1001, observer=control.observer, desktop=desktop, target=TARGET,
                                       monitor=monitor)
        self.assertEqual(monitor.log, ["start"])
        started.close()

    def test_the_input_window_must_be_the_one_of_the_frame_source(self):
        clock = fx.FakeClock(100.0)
        source = fx.FakeFrameSource(clock, FRAME, hwnd=777)
        with self.assertRaises(Uncertain):
            build_screen_control(1001, desktop=fx.FakeDesktop(clock), target=TARGET, monitor=FakeMonitor(),
                                 source=source, profile=fx.fictive_profile(), font=fx.fictive_font(), start=False)

    def test_a_window_handle_is_required(self):
        clock = fx.FakeClock(100.0)
        source = fx.FakeFrameSource(clock, FRAME)  # sans HWND
        with self.assertRaises(Uncertain):
            build_screen_control(None, desktop=fx.FakeDesktop(clock), target=TARGET, monitor=FakeMonitor(),
                                 source=source, profile=fx.fictive_profile(), font=fx.fictive_font(), start=False)


class TestArchitecture(unittest.TestCase):
    def test_src_never_imports_runtime(self):
        offenders = []
        for path in sorted((ROOT / "src" / "minecraftia").glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                         else [node.module or ""] if isinstance(node, ast.ImportFrom) and node.level == 0 else [])
                if any(name == "runtime" or name.startswith("runtime.") for name in names):
                    offenders.append(path.name)
        self.assertEqual(offenders, [])

    def test_the_public_commands_expose_execution_only_behind_screen_and_memory_never(self):
        """E6.6 (décision du joueur du 2026-12-13) : ``json`` et ``mcp`` n'ouvrent ``ScreenControl`` que derrière
        ``--screen`` ; ``memory`` (N11) n'y accède jamais. Le chemin sans ``--screen`` n'y touche pas."""
        text = (ROOT / "scripts" / "mc.py").read_text(encoding="utf-8")
        tree = ast.parse(text)
        functions = {node.name: node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
        users = {name for name, node in functions.items()
                 if any(word in ast.get_source_segment(text, node) for word in ("screen_control", "ScreenControl"))}
        self.assertEqual(users, {"prepare_screen_control", "screen_session_command", "serve_screen"})
        for name in ("serve_backend", "memory_query", "observe_screen", "benchmark"):
            self.assertNotIn(name, users)
        # ``structured`` n'atteint le backend écran que par une condition sur ``screen`` ; ``memory`` n'a pas l'option.
        guards = [node for node in ast.walk(functions["structured"]) if isinstance(node, ast.If)
                  and "serve_screen" in ast.get_source_segment(text, node)]
        self.assertEqual(len(guards), 1)
        self.assertIn("screen", ast.get_source_segment(text, guards[0].test))
        self.assertEqual(text.count('"--screen"'), 1)
        self.assertNotIn("screen", ast.get_source_segment(text, functions["memory_query"]))

    def test_the_runtime_module_holds_no_decision_rule(self):
        tree = ast.parse((ROOT / "runtime" / "screen_control.py").read_text(encoding="utf-8"))
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                    and (node.module or "").startswith("minecraftia.screen_") for alias in node.names}
        self.assertFalse({name for name in imported if name.startswith("plan_")})  # E6.2 : les plans restent dans src
        # La boucle d'entretien (E6.2) appelle les décisions et vérifications de ``screen_actions`` sans les redéfinir.
        defined = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
        self.assertFalse({name for name in defined if name.startswith(("decide_", "verify_", "plan_"))})


class FakeUser32:
    """``user32`` simulé : ``SendInput`` note l'événement et rend le nombre configuré."""

    def __init__(self, result=1):
        self.result, self.sent, self.pressed = result, [], set()

    def SendInput(self, count, pointer, size):
        item = pointer._obj
        self.sent.append((item.type, item.ki.wScan, item.ki.dwFlags) if item.type == 1
                         else (item.type, item.mi.mouseData, item.mi.dwFlags))
        return self.result

    def GetAsyncKeyState(self, vk):
        return 0x8000 if vk in self.pressed else 0


def windows(user):
    adapter = Windows.__new__(Windows)
    adapter.u = user
    return adapter


@unittest.skipUnless(os.name == "nt", "ctypes Win32")
class TestWindowsAdditions(unittest.TestCase):
    def test_key_code_sends_a_raw_scancode_with_the_extended_flag(self):
        user = FakeUser32()
        desktop = windows(user)
        desktop.key_code(W_KEY, True)
        desktop.key_code(W_KEY, False)
        desktop.key_code(0x48 | EXTENDED_FLAG, True)
        desktop.key_code(0x48 | EXTENDED_FLAG, False)
        self.assertEqual(user.sent, [(1, 0x11, 0x0008), (1, 0x11, 0x000A), (1, 0x48, 0x0009), (1, 0x48, 0x000B)])

    def test_key_code_refuses_mouse_and_invalid_codes(self):
        desktop = windows(FakeUser32())
        for code in (LEFT_BUTTON, -1, "w", None):
            with self.assertRaises(ValueError):
                desktop.key_code(code, True)

    def test_button_code_maps_the_profile_codes(self):
        user = FakeUser32()
        desktop = windows(user)
        for index in range(5):
            desktop.button_code(MOUSE_CODE_BASE + index, True)
            desktop.button_code(MOUSE_CODE_BASE + index, False)
        self.assertEqual(user.sent, [(0, 0, 0x0002), (0, 0, 0x0004), (0, 0, 0x0008), (0, 0, 0x0010),
                                     (0, 0, 0x0020), (0, 0, 0x0040), (0, 1, 0x0080), (0, 1, 0x0100),
                                     (0, 2, 0x0080), (0, 2, 0x0100)])
        for code in (MOUSE_CODE_BASE + 5, W_KEY, None):
            with self.assertRaises(ControlError):
                desktop.button_code(code, True)

    def test_a_refused_sendinput_is_an_error(self):
        desktop = windows(FakeUser32(result=0))
        with self.assertRaises(ControlError):
            desktop.key_code(W_KEY, True)
        with self.assertRaises(ControlError):
            desktop.button_code(LEFT_BUTTON, True)

    def test_held_modifiers_lists_the_physical_ones(self):
        user = FakeUser32()
        desktop = windows(user)
        self.assertEqual(desktop.held_modifiers(), [])
        user.pressed = {0x11, 0x5B}
        self.assertEqual(desktop.held_modifiers(), [0x11, 0x5B])


if __name__ == "__main__":
    unittest.main()
