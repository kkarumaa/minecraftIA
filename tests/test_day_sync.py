"""``ScreenControl.sync_day_from_save`` : heure exacte lue dans ``level.dat`` pendant une pause, en simulation (bureau
et scènes simulés, fichiers fabriqués). Aucune entrée réelle, aucun monde réel."""

import dataclasses
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import ScreenControl, ScreenInputs

import screen_fixtures as fx
from minecraftia.engine import Stopped
from minecraftia.screen_contracts import CursorState
from minecraftia.screen_observation import Field
from minecraftia.state import Uncertain
from test_level_time import level_bytes, write_level
from test_screen_control import ESCAPE, FRAME, PAUSE, QWERTY, TARGET, WORLD


def no_counter(first, last):
    """Aucun réveil observé : ni phase ni compteur (le cas où l'heure du jeu est inconnue)."""
    return Field.unknown(captured_at=last.captured_at, evidence="aucun réveil observé"), Field.unknown(
        captured_at=last.captured_at, evidence="aucun réveil observé")


SHOWN = CursorState(True, (640, 360))
HIDDEN = CursorState(False, None)


class DaySyncCase(unittest.TestCase):
    def build(self, *, solo=True, scene=WORLD, cursor=HIDDEN, win=None, saves=True, **options):
        self.bench = fx.ReportBench(scene, QWERTY, cursor, win=win)
        self.clock = self.bench.clock
        self.log, self.paused = [], scene is PAUSE
        self.desktop = fx.FakeDesktop(self.clock, log=self.log)
        source = fx.FakeFrameSource(self.clock, FRAME, log=self.log)
        inputs = ScreenInputs(self.desktop, TARGET, source, clock=self.clock, sleep=self.clock.advance,
                              wall=self.clock, trip_stop=lambda: None)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.control = ScreenControl(self.bench.adapter, inputs, instance_dir=self.root, **options)
        adapter = self.bench.adapter
        adapter.config = dataclasses.replace(adapter.config, phase=no_counter)
        adapter.day_clock.pause_stops_time = solo
        if saves:
            (self.root / "saves").mkdir()
        # Scène simulée : le premier Échap met en pause (et écrit les mondes ``writes``), les suivants ferment.
        self.writes, self.reacts = [("A", level_bytes(5079))], True
        self.desktop.on_input = self.on_input
        return self.control

    def on_input(self, event):
        if event != ("key", ESCAPE, True) or not self.reacts:
            return
        if self.paused:
            self.bench.fixture, self.bench.cursor, self.paused = WORLD, HIDDEN, False
            return
        self.bench.fixture, self.bench.cursor, self.paused = PAUSE, SHOWN, True
        for world, raw in self.writes:
            write_level(self.root, world, raw, mtime=self.clock())

    def keys(self):
        return [event for event in self.log if event[0] == "key"]

    def escapes(self):
        return [event for event in self.keys() if event[2]]

    def sync(self, **options):
        return self.control.sync_day_from_save(**options)


class TestSync(DaySyncCase):
    def test_a_solo_pause_gives_the_exact_time_and_leaves_the_pause(self):
        self.build()
        result = self.sync()
        self.assertEqual((result.status, result.code, result.day_time, result.paused),
                         ("synced", "level_dat", 5079, False))
        # Échap (pause), Échap (sortie) : deux impulsions, tout relâché, vue de jeu rendue.
        self.assertEqual(self.keys(), [("key", ESCAPE, True), ("key", ESCAPE, False)] * 2)
        self.assertEqual(self.desktop.down, set())
        self.assertFalse(self.paused)
        estimate = result.estimate
        self.assertTrue(estimate.known)
        self.assertEqual(estimate.origin, "level_dat")
        self.assertLessEqual(abs(estimate.tick - 5079), 20)
        self.assertLess(estimate.low, 5079 + 1)
        self.assertGreater(estimate.high, 5079 - 1)
        self.assertLess(estimate.high - estimate.low, 60)  # marge serrée : quelques ticks, pas des minutes
        self.assertFalse(estimate.night())
        self.assertEqual(result.to_dict()["day"]["origin"], "level_dat")

    def test_the_base_survives_the_next_reads_and_is_not_overwritten_by_an_origin_label(self):
        self.build()
        self.sync()
        self.bench.read(WORLD, HIDDEN)
        again = self.bench.adapter.day_estimate()
        self.assertTrue(again.known)
        self.assertEqual(again.origin, "level_dat")
        self.assertIn("level.dat", again.reason)

    def test_the_margin_follows_the_delay_between_the_key_and_the_pause_proof(self):
        self.build(reread_delay=0.2)
        quick = self.sync().estimate
        self.build(reread_delay=1.0)
        slow = self.sync().estimate
        self.assertGreater(slow.high - slow.low, quick.high - quick.low)

    def test_a_world_written_a_night_value_is_night(self):
        self.build()
        self.writes = [("A", level_bytes(24000 * 7 + 14000))]
        self.assertTrue(self.sync().estimate.night())

    def test_the_journal_records_decision_input_and_result(self):
        self.build()
        self.sync()
        kinds = [(entry.kind, entry.action) for entry in self.control.journal if entry.action == "day_sync"]
        self.assertEqual(kinds, [("input", "day_sync"), ("verification", "day_sync")])


class TestRefusals(DaySyncCase):
    def assertNothingSent(self):
        self.assertEqual(self.keys(), [])

    def test_unproven_solo_is_refused_without_input(self):
        for solo in (None, False):
            self.build(solo=solo)
            result = self.sync()
            self.assertEqual((result.status, result.code), ("refused", "not_solo"))
            self.assertNothingSent()
            self.assertFalse(result.estimate.known)

    def test_without_saves_folder_or_instance_dir(self):
        self.build(saves=False)
        self.assertEqual(self.sync().code, "no_saves")
        self.control.instance_dir = None
        self.assertEqual(self.sync().code, "no_saves")
        self.assertNothingSent()

    def test_a_view_other_than_the_game_is_refused(self):
        self.build(scene=PAUSE, cursor=SHOWN)
        result = self.sync()
        self.assertEqual((result.status, result.code), ("refused", "interface_not_world"))
        self.assertNothingSent()

    def test_a_minimized_window_or_a_failed_read_gives_no_input(self):
        self.build(win=fx.window(minimized=True))
        self.assertEqual(self.sync().code, "window_minimized")
        self.build()
        self.control.observer.observe_report = lambda park=None: (_ for _ in ()).throw(Uncertain("illisible"))
        self.assertEqual(self.sync().code, "read_failed")
        self.assertNothingSent()

    def test_a_suspended_maintenance_or_a_pending_effect_is_refused(self):
        self.build()
        self.control.suspended = "pause_exit:pause_persists"
        self.assertEqual(self.sync().code, "suspended")
        self.control.suspended, self.control.stack_pending = None, object()
        self.assertEqual(self.sync().code, "pending")
        self.assertNothingSent()

    def test_a_refusal_before_any_input_does_not_suspend(self):
        self.build(solo=None)
        self.sync()
        self.assertIsNone(self.control.suspended)


class TestFailures(DaySyncCase):
    def test_an_escape_without_effect_is_never_repeated(self):
        self.build()
        self.reacts = False  # le jeu ne réagit pas
        result = self.sync()
        self.assertEqual((result.status, result.code, result.paused), ("failed", "pause_not_proven", False))
        self.assertEqual(len(self.escapes()), 1)
        self.assertFalse(result.estimate.known)

    def test_no_write_means_unknown_time_and_the_pause_is_left(self):
        self.build()
        self.writes = []
        result = self.sync()
        self.assertEqual((result.status, result.code, result.paused), ("failed", "no_write", False))
        self.assertFalse(result.estimate.known)
        self.assertEqual(len(self.escapes()), 2)  # entrée en pause, puis sortie
        self.assertFalse(self.paused)
        self.assertEqual(self.desktop.down, set())

    def test_a_file_older_than_the_pause_is_not_a_candidate(self):
        self.build()
        self.writes = []
        write_level(self.root, "A", level_bytes(5079), mtime=self.clock() - 30.0)
        result = self.sync()
        self.assertEqual(result.code, "no_write")
        self.assertFalse(result.estimate.known)

    def test_several_written_worlds_are_ambiguous(self):
        self.build()
        self.writes = [("A", level_bytes(1000)), ("B", level_bytes(2000))]
        result = self.sync()
        self.assertEqual((result.status, result.code), ("failed", "ambiguous_world"))
        self.assertFalse(result.estimate.known)
        self.assertFalse(self.paused)

    def test_an_unreadable_file_means_unknown_time(self):
        self.build()
        self.writes = [("A", b"not a level")]
        result = self.sync()
        self.assertEqual((result.status, result.code, result.paused), ("failed", "unreadable", False))
        self.assertFalse(result.estimate.known)

    def test_a_truncated_file_means_unknown_time(self):
        self.build()
        self.writes = [("A", level_bytes(5079)[:-6])]
        self.assertEqual(self.sync().code, "unreadable")

    def test_a_pause_that_does_not_close_is_reported_never_hidden(self):
        self.build()
        original = self.on_input
        count = []

        def only_the_first_escape(event):
            if event == ("key", ESCAPE, True):
                count.append(1)
                if len(count) > 1:
                    return
            original(event)
        self.desktop.on_input = only_the_first_escape
        result = self.sync()
        self.assertEqual(result.status, "synced")  # la base est valide
        self.assertIs(result.paused, True)
        self.assertIn("pause", result.reason)
        self.assertEqual(len(self.escapes()), 2)  # une seule tentative de sortie

    def test_the_focus_is_lost_while_waiting_for_the_file(self):
        self.build()
        self.writes = []

        def lost():
            raise Uncertain("fenêtre perdue")
        original = self.on_input

        def lose_focus_after_press(event):
            original(event)
            if event == ("key", ESCAPE, False):
                self.control.guard = lost  # la garde de la boucle d'attente ; les lectures restent possibles
        self.desktop.on_input = lose_focus_after_press
        result = self.sync()
        self.assertEqual((result.status, result.code), ("failed", "focus_lost"))
        self.assertFalse(result.estimate.known)
        self.assertEqual(self.desktop.down, set())

    def test_a_failed_key_press_is_reported_and_released(self):
        self.build()
        self.desktop.fail_on = 1  # le relâchement d'Échap échoue
        result = self.sync()
        self.assertEqual((result.status, result.escapes), ("failed", 1))
        self.assertEqual(self.desktop.down, set())
        self.assertFalse(result.estimate.known)

    def test_a_press_refused_before_any_input_is_a_refusal(self):
        self.build(win=fx.window(foreground=False))
        self.desktop.focus_error = "focus impossible"
        result = self.sync()
        self.assertEqual(result.status, "refused")
        self.assertEqual(self.keys(), [])


class TestEmergencyStop(DaySyncCase):
    def test_f8_after_the_escape_stops_releases_and_suspends(self):
        self.build()

        def stop_after_press(event):
            self.on_input(event)
            if event == ("key", ESCAPE, True):
                self.desktop.stop_file = True
        self.desktop.on_input = stop_after_press
        with self.assertRaises(Stopped):
            self.sync()
        self.assertEqual(self.desktop.down, set())
        self.assertTrue(self.control.suspended.startswith("day_sync:stopped"))
        self.assertEqual(len(self.escapes()), 1)  # rien n'est renvoyé après l'arrêt

    def test_f8_while_waiting_for_the_file_stops_without_more_input(self):
        self.build()
        self.writes = []
        original = self.on_input

        def stop_later(event):
            original(event)
            if event == ("key", ESCAPE, False):
                self.desktop.stop_at = self.clock() + 0.4
        self.desktop.on_input = stop_later
        with self.assertRaises(Stopped):
            self.sync()
        self.assertEqual(len(self.escapes()), 1)
        self.assertEqual(self.desktop.down, set())
        self.assertIn("stopped", self.control.suspended)


class TestSessionCommand(unittest.TestCase):
    def test_the_command_is_listed_and_dispatched(self):
        from runtime import screen_control

        self.assertIn("day-sync", screen_control._ACTIONS)
        self.assertTrue(any(line.startswith("day-sync") for line in screen_control.SESSION_HELP))


if __name__ == "__main__":
    unittest.main()
