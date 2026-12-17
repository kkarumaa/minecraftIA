import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from runtime.client_files import decode_png
from runtime.win_capture import Frame

from minecraftia.interactions import plan, verify
from minecraftia.observation import Observer
from minecraftia.session import session
from minecraftia.state import Config, Reading, Uncertain

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "100.500 65.000 100.500 0 0 minecraft:overworld jour jeu immobile vides"


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.config = Config.load(ROOT / "config.example.json")
        self.before = Reading.parse(ORIGIN)
        self.size = (360, 240)

    def test_radius_and_base_must_both_allow_the_move(self):
        wall = replace(self.before, position=(93.5, 65, 100.5))
        with self.assertRaises(Uncertain):
            plan(self.config, wall, "walk 80", self.size)
        spherical = replace(self.config, zone=replace(self.config.zone, radius=4))
        edge = replace(self.before, position=(103, 65, 100.5))
        with self.assertRaises(Uncertain):
            plan(spherical, edge, "walk 80", self.size)

    def test_walk_accepts_expected_result_and_rejects_stalled_or_wrong_direction(self):
        step = plan(self.config, self.before, "walk 80", self.size)
        verify(self.config, self.before, replace(self.before, position=(100.5, 65, 100.9)), step)
        for position in (self.before.position, (101, 65, 100.5), (100.5, 65, 99.9), (100.5, 65, 103.5)):
            with self.subTest(position=position), self.assertRaises(Uncertain):
                verify(self.config, self.before, replace(self.before, position=position), step)

    def test_look_verifies_direction_and_wraparound(self):
        before = replace(self.before, yaw=179.5)
        action = plan(self.config, before, "look 5 -4", self.size)
        verify(self.config, before, replace(before, yaw=-179.2, pitch=-1.2), action)
        with self.assertRaises(Uncertain):
            verify(self.config, before, replace(before, yaw=177, pitch=-1.2), action)

    def test_wrong_dimension_unknown_and_non_finite_are_rejected(self):
        for line in (ORIGIN.replace("jour", "?"), ORIGIN.replace("100.500", "nan"),
                     ORIGIN.replace("jour", "jour@24000"),
                     ORIGIN.replace("immobile", "mobile"), ORIGIN.replace("jeu", "pause")):
            with self.subTest(line=line), self.assertRaises(Uncertain):
                Reading.parse(line)
        self.assertEqual(Reading.parse(ORIGIN.replace("jour", "jour@5000")).day_tick, 5000)
        with self.assertRaises(Uncertain):
            plan(self.config, replace(self.before, dimension="minecraft:the_nether"), "walk 80", self.size)

    def test_night_closes_chest_and_prioritizes_bed(self):
        night = replace(self.before, phase="nuit", target=self.config.chests[0])
        with self.assertRaises(Uncertain):
            plan(self.config, night, "open", self.size)
        with self.assertRaises(Uncertain):
            plan(self.config, night, "walk 80", self.size)
        self.assertEqual(plan(self.config, replace(night, yaw=-53), "walk 80", self.size).keys, ("w",))
        self.assertEqual(plan(self.config, replace(night, screen="coffre"), "close", self.size).keys, ("esc",))
        at_bed = replace(night, position=(103.5, 65, 103.5), target=self.config.bed)
        sleep = plan(self.config, at_bed, "sleep", self.size)
        verify(self.config, at_bed, replace(at_bed, screen="lit", position=(104.5, 65.5, 103.5)), sleep)

    def test_chest_scope_and_transfer_confirmation(self):
        chest = replace(self.before, target=self.config.chests[0])
        action = plan(self.config, chest, "open", self.size)
        with self.assertRaises(Uncertain):
            verify(self.config, chest, chest, action)
        for reading, command in ((replace(chest, empty_hands=False), "open"), (self.before, "take 100 100"),
                                 (replace(chest, screen="coffre"), "take 2 5"), (self.before, "act left")):
            with self.subTest(command=command), self.assertRaises(Uncertain):
                plan(self.config, reading, command, self.size)
        menu = replace(chest, screen="coffre")
        verify(self.config, chest, menu, action)
        take = plan(self.config, menu, "take 100 100", self.size)
        self.assertEqual((take.keys, take.buttons), (("shift",), ("left",)))
        with self.assertRaises(Uncertain):
            verify(self.config, menu, menu, take)

    def test_uncertain_after_action_latches_and_sends_only_one_input(self):
        box = (0, 0, *self.size)
        shot = type("Shot", (), {"box": box, "size": self.size, "captured_at": 1.0, "path": "test.png"})()
        with patch("minecraftia.session.Observer") as observer, patch("minecraftia.session.read") as read, \
                patch("builtins.input", return_value="walk 80"), redirect_stdout(io.StringIO()):
            observer.return_value.snapshot.return_value = shot
            read.side_effect = [self.before, Uncertain("lecture perdue")]
            desktop = Mock()
            execute = Mock(return_value={"keys": ["w"]})
            stop = Mock()
            log = io.StringIO()
            with self.assertRaises(Uncertain):
                session(desktop, {}, self.config, Path("."), log, execute, stop)
            execute.assert_called_once()
            stop.assert_called_once()
            self.assertIn('"event": "stopped"', log.getvalue())
            self.assertNotIn('"event": "verified"', log.getvalue())


class ObservationTests(unittest.TestCase):
    def test_requires_fresh_f9_press_and_release(self):
        desktop = Mock()
        desktop.down.side_effect = [True, False, False, True, False]
        with patch("minecraftia.observation.time.sleep"):
            Observer(desktop, {}, Path(".")).confirm_foreground()
        self.assertEqual(desktop.down.call_count, 5)

    def test_aborts_if_focus_is_lost_after_f9_pressed(self):
        desktop = Mock()
        desktop.down.side_effect = [False, True, False]
        desktop.guard_window.side_effect = [None, None, RuntimeError("lost focus")]
        with patch("minecraftia.observation.time.sleep"), self.assertRaisesRegex(RuntimeError, "lost focus"):
            Observer(desktop, {}, Path(".")).confirm_foreground()


class FrameTests(unittest.TestCase):
    def test_patch_and_resize_preserve_rgb(self):
        frame = Frame(8, 8, bytes(range(192)))
        patch_rgb = frame.patch(3, 3)
        self.assertEqual(len(patch_rgb), 147)
        self.assertEqual(patch_rgb[:21], bytes(range(21)))
        self.assertEqual(frame.resize_to_width(4).size, (4, 4))
        self.assertEqual(frame.resize_to_width(4).rgb[:6], bytes([0, 1, 2, 6, 7, 8]))

    def test_png_is_lossless(self):
        frame = Frame(2, 1, bytes([255, 0, 0, 0, 42, 255]))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.png"
            frame.save(path)
            png = path.read_bytes()
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        sheet = decode_png(png)
        self.assertEqual((sheet.width, sheet.height, sheet.channels, sheet.data), (2, 1, 3, frame.rgb))
