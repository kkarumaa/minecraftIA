import os
import sys
import tkinter
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from runtime.minecraft_control import STOP_FILE, ControlError
from runtime.screen_source import DesktopApi, Win32FrameSource
from runtime.win_capture import Frame

import screen_fixtures as fx
from minecraftia.engine import Stopped
from minecraftia.screen_contracts import CapturedFrame
from minecraftia.state import Uncertain

BOX = (100, 80, 108, 84)  # 8 x 4


def solid(width=8, height=4, color=(10, 20, 30)):
    return Frame(width, height, bytes(color) * (width * height))


class FakeApi:
    """Fonctions Win32 simulées : état de fenêtre, curseur, capture et arrêt pilotables par le test."""

    def __init__(self, clock):
        self.clock = clock
        self.state = {"exists": True, "pid": 4242, "title": "Fictive", "foreground": True, "minimized": False}
        self.box, self.dpi_value = BOX, 96
        self.cursor_value = (True, (103, 82))
        self.frame, self.capture_error, self.stop_message = solid(), None, None
        self.on_capture = None
        self.captures = 0

    def window(self, hwnd):
        return dict(self.state)

    def client_box(self, hwnd):
        if self.state["minimized"]:
            raise ControlError("The game client rectangle is empty.")
        return self.box

    def dpi(self, hwnd):
        return self.dpi_value

    def cursor(self):
        return self.cursor_value

    def capture(self, box):
        self.captures += 1
        if self.on_capture:
            self.on_capture()
        if self.capture_error:
            raise self.capture_error
        return self.frame

    def check_stop(self):
        if self.stop_message:
            raise ControlError(self.stop_message)


class SourceCase(unittest.TestCase):
    def setUp(self):
        self.clock = fx.FakeClock(100.0)
        self.api = FakeApi(self.clock)
        self.source = self.make()

    def make(self, **kw):
        return Win32FrameSource(self.api, 1001, clock=self.clock, wall=lambda: 1_800_000_000.0 + self.clock.now,
                                sleep=self.clock.advance, **kw)


class BandCaptureTests(SourceCase):
    """Bande de la lecture réduite (docs/deplacement.md, N1) : mêmes gardes que ``grab``, rectangle de la bande."""

    def setUp(self):
        super().setUp()
        self.boxes = []
        capture = self.api.capture

        def recording(box):
            self.boxes.append(box)
            return capture(box)
        self.api.capture = recording
        self.api.frame = solid(8, 2)

    def test_band_box_is_relative_to_the_client_area(self):
        shot = self.source.grab_band(1, 2)
        self.assertEqual(self.boxes, [(100, 81, 108, 83)])
        self.assertEqual((shot.frame.width, shot.frame.height), (8, 2))
        self.assertFalse(shot.cursor.showing)
        self.assertEqual(shot.captured_at, 100.0)

    def test_band_outside_the_client_area_is_refused_before_capture(self):
        for top, height in ((3, 2), (-1, 2), (0, 0), (0.5, 2)):
            with self.subTest(top=top, height=height), self.assertRaises(Uncertain):
                self.source.grab_band(top, height)
        self.assertEqual(self.boxes, [])

    def test_band_of_unexpected_size_is_rejected(self):
        self.api.frame = solid(8, 4)
        with self.assertRaises(Uncertain):
            self.source.grab_band(1, 2)

    def test_band_keeps_focus_stop_and_window_guards(self):
        from minecraftia.state import FocusLost
        self.api.state["foreground"] = False
        with self.assertRaises(FocusLost):
            self.source.grab_band(1, 2)
        self.api.state["foreground"] = True
        self.api.stop_message = "Arrêt demandé."
        with self.assertRaises(Stopped):
            self.source.grab_band(1, 2)
        self.api.stop_message = None
        self.api.on_capture = lambda: self.api.state.update(title="Autre")
        with self.assertRaises(Uncertain):
            self.source.grab_band(1, 2)


class FrameProductionTests(SourceCase):
    def test_produces_valid_captured_frame(self):
        shot = self.source.grab()
        self.assertTrue(callable(self.source.grab) and callable(self.source.guard))
        self.assertIsInstance(shot, CapturedFrame)
        self.assertEqual((shot.window.hwnd, shot.window.pid, shot.window.title), (1001, 4242, "Fictive"))
        self.assertEqual(shot.window.client_box, BOX)
        self.assertEqual(shot.window.size, (8, 4))
        self.assertTrue(shot.window.foreground)
        self.assertFalse(shot.window.minimized)
        self.assertEqual((shot.frame.width, shot.frame.height), (8, 4))
        self.assertEqual(shot.captured_at, 100.0)
        self.assertEqual(shot.captured_wall, 1_800_000_100.0)

    def test_sequence_and_timestamps_increase(self):
        first = self.source.grab()
        self.clock.advance(0.2)
        second = self.source.grab()
        self.assertGreater(second.seq, first.seq)
        self.assertGreater(second.captured_at, first.captured_at)
        self.assertGreater(second.captured_wall, first.captured_wall)

    def test_dpi_reported_and_unknown(self):
        self.api.dpi_value = 144
        self.assertEqual(self.source.grab().window.dpi, 144)
        self.api.dpi_value = None
        self.assertIsNone(self.source.grab().window.dpi)

    def test_cursor_inside_client_in_client_coordinates(self):
        cursor = self.source.grab().cursor
        self.assertTrue(cursor.showing)
        self.assertEqual(cursor.client_xy, (3, 2))

    def test_cursor_outside_client_has_no_position(self):
        self.api.cursor_value = (True, (500, 500))
        cursor = self.source.grab().cursor
        self.assertTrue(cursor.showing)
        self.assertIsNone(cursor.client_xy)

    def test_hidden_cursor_reports_no_position(self):
        self.api.cursor_value = (False, (103, 82))
        cursor = self.source.grab().cursor
        self.assertFalse(cursor.showing)
        self.assertIsNone(cursor.client_xy)

    def test_cursor_read_failure_is_uncertain(self):
        def broken():
            raise OSError("GetCursorInfo a échoué.")

        self.api.cursor = broken
        with self.assertRaises(Uncertain):
            self.source.grab()
        self.assertEqual(self.source.seq, 0)


class BarrierTests(SourceCase):
    def test_barrier_in_the_past_is_accepted(self):
        self.assertEqual(self.source.grab(not_before=99.0).captured_at, 100.0)

    def test_short_barrier_waits_then_captures_after_it(self):
        shot = self.source.grab(not_before=100.3)
        self.assertGreaterEqual(shot.captured_at, 100.3)

    def test_distant_barrier_is_refused_without_capture(self):
        with self.assertRaises(Uncertain):
            self.source.grab(not_before=500.0)
        self.assertEqual(self.api.captures, 0)

    def test_stop_during_wait_interrupts(self):
        original = self.clock.advance

        def advance(seconds):
            self.api.stop_message = "Stopped: F8 or stop file."
            return original(seconds)

        self.source.sleep = advance
        with self.assertRaises(Stopped):
            self.source.grab(not_before=100.3)
        self.assertEqual(self.api.captures, 0)

    def test_frozen_clock_never_returns_frame_before_barrier(self):
        self.source.max_wait = 0.0  # l'horloge reste à 100.0 : la barrière 100.5 est inatteignable
        with self.assertRaises(Uncertain):
            self.source.grab(not_before=100.5)
        self.assertEqual(self.api.captures, 0)


class StopTests(SourceCase):
    def test_stop_before_capture(self):
        self.api.stop_message = "Stopped: F8 or stop file."
        with self.assertRaises(Stopped):
            self.source.grab()
        self.assertEqual(self.api.captures, 0)
        with self.assertRaises(Stopped):
            self.source.guard()

    def test_stop_during_capture_discards_frame(self):
        def press():
            self.api.stop_message = "Stopped: F8 or stop file."

        self.api.on_capture = press
        with self.assertRaises(Stopped):
            self.source.grab()
        self.assertEqual(self.source.seq, 0)

    def test_stopped_is_uncertain(self):
        self.assertTrue(issubclass(Stopped, Uncertain))


class WindowChangeTests(SourceCase):
    def test_minimized_window(self):
        self.api.state["minimized"] = True
        with self.assertRaises(Uncertain):
            self.source.guard()
        with self.assertRaises(Uncertain):
            self.source.grab()
        self.assertEqual(self.api.captures, 0)

    def test_window_destroyed(self):
        self.api.state["exists"] = False
        with self.assertRaises(Uncertain):
            self.source.grab()

    def test_lost_focus(self):
        self.api.state["foreground"] = False
        with self.assertRaises(Uncertain):
            self.source.guard()
        with self.assertRaises(Uncertain):
            self.source.grab()

    def test_pid_change(self):
        self.api.state["pid"] = 9999
        with self.assertRaises(Uncertain):
            self.source.guard()

    def test_rectangle_change_before_capture(self):
        self.api.box = (300, 200, 308, 204)
        with self.assertRaises(Uncertain):
            self.source.grab()
        self.assertEqual(self.api.captures, 0)

    def test_rectangle_change_during_capture_rejects_frame(self):
        def move():
            self.api.box = (300, 200, 308, 204)

        self.api.on_capture = move
        with self.assertRaises(Uncertain):
            self.source.grab()
        self.assertEqual(self.source.seq, 0)

    def test_focus_lost_during_capture_rejects_frame(self):
        def blur():
            self.api.state["foreground"] = False

        self.api.on_capture = blur
        with self.assertRaises(Uncertain):
            self.source.grab()

    def test_unreadable_rectangle_is_uncertain(self):
        def broken(hwnd):
            raise ControlError("The game client rectangle extends outside the desktop.")

        self.api.client_box = broken
        with self.assertRaises(Uncertain):
            self.source.guard()

    def test_accept_current_window_rebases_reference(self):
        self.api.box, self.api.frame = (300, 200, 312, 206), solid(12, 6)
        with self.assertRaises(Uncertain):
            self.source.guard()
        self.source.accept_current_window()
        self.source.guard()
        self.assertEqual(self.source.grab().window.client_box, (300, 200, 312, 206))

    def test_construction_refuses_unavailable_window(self):
        self.api.state["minimized"] = True
        with self.assertRaises(Uncertain):
            self.make()


class CaptureFailureTests(SourceCase):
    def test_capture_error_gives_no_partial_frame(self):
        for error in (OSError("La copie des pixels du bureau a échoué."), ControlError("rectangle")):
            self.api.capture_error = error
            with self.assertRaises(Uncertain):
                self.source.grab()
        self.assertEqual(self.source.seq, 0)

    def test_truncated_buffer_is_rejected(self):
        self.api.frame = Frame(8, 4, b"\x00" * 10)
        with self.assertRaises(Uncertain):
            self.source.grab()
        self.assertEqual(self.source.seq, 0)

    def test_size_mismatch_with_client_box_is_rejected(self):
        self.api.frame = solid(9, 4)
        with self.assertRaises(Uncertain):
            self.source.grab()

    def test_recovers_after_failure(self):
        self.api.capture_error = OSError("échec")
        with self.assertRaises(Uncertain):
            self.source.grab()
        self.api.capture_error = None
        self.assertEqual(self.source.grab().seq, 1)


@unittest.skipUnless(os.name == "nt", "Windows requis")
@unittest.skipUnless(os.environ.get("MINECRAFTIA_WINDOW_TESTS") == "1",
                     "Fenêtre témoin (prend le premier plan) : définir MINECRAFTIA_WINDOW_TESTS=1 pour l'exécuter.")
class WitnessWindowTests(unittest.TestCase):
    """Fenêtre témoin Tkinter (jamais Minecraft) ; sautée sans bureau interactif ou sans premier plan."""

    def setUp(self):
        if STOP_FILE.exists():
            self.skipTest("Fichier d'arrêt présent.")
        try:
            from runtime.minecraft_control import Windows
            self.desktop = Windows()  # active la prise en compte du DPI avant la création de la fenêtre
            self.root = tkinter.Tk()
        except Exception as exc:  # pas de bureau interactif
            self.skipTest(f"Bureau interactif indisponible : {exc}")
        self.addCleanup(self.root.destroy)
        self.root.geometry("320x200+60+60")
        self.root.attributes("-topmost", True)
        canvas = tkinter.Canvas(self.root, width=320, height=200, bg="#c81e32", highlightthickness=0)
        canvas.pack(fill="both", expand=True)
        for _ in range(10):
            self.root.update()
        self.root.focus_force()
        self.root.update()
        self.hwnd = int(self.desktop.u.GetAncestor(self.root.winfo_id(), 2) or self.root.winfo_id())
        if self.desktop.u.GetForegroundWindow() != self.hwnd:
            self.skipTest("La fenêtre témoin n'a pas obtenu le premier plan.")

    def test_captures_witness_window(self):
        api = DesktopApi(self.desktop)
        try:
            source = Win32FrameSource(api, self.hwnd)
            shot = source.grab()
        except Uncertain as exc:
            self.skipTest(f"Capture témoin impossible dans cette session : {exc}")
        self.assertEqual(shot.window.hwnd, self.hwnd)
        self.assertEqual(shot.window.size, (shot.frame.width, shot.frame.height))
        self.assertTrue(shot.window.foreground)
        self.assertIsInstance(shot.cursor.showing, bool)
        cx, cy = shot.frame.width // 2, shot.frame.height // 2
        offset = (cy * shot.frame.width + cx) * 3
        red, green, blue = shot.frame.rgb[offset:offset + 3]
        # Teinte rouge du fond : tolérante à un voile d'affichage (assombrissement) éventuel du bureau.
        self.assertGreater(red, 2 * max(green, blue))
        again = source.grab(not_before=shot.captured_at)
        self.assertGreater(again.seq, shot.seq)
        source.guard()


if __name__ == "__main__":
    unittest.main()
