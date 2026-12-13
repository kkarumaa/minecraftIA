"""Refus de stationnement après une pose au titre masqué (E6.4) : un contrôle nommé par motif, le code publié
``park_context_changed`` inchangé, preuves scalaires au journal et traces PNG facultatives.

Résultats **en simulation** : aucune fenêtre Minecraft, aucune entrée envoyée au système."""

import dataclasses
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import runtime.screen_control as screen_control
from runtime.screen_control import ARM_WORD, screen_session

from minecraftia.screen_actions import ParkRefused, masked_place_parking
from minecraftia.screen_contracts import CursorState
from minecraftia.screen_input import LEFT_BUTTON, InputRefused
from minecraftia.screen_menus import NullIconReader
from minecraftia.screen_observation import Problem
from test_engine_screen import ExecutionCase


class ParkCase(ExecutionCase):
    """Rejoue une pose au titre masqué et garde les arguments réels de la décision et sa confirmation."""

    def setUp(self):
        super().setUp()
        self.calls = []
        self.tmp = Path(tempfile.mkdtemp(prefix="mc-park-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        real = masked_place_parking

        def spy(attempt, before, read, **options):
            plan, confirm = real(attempt, before, read, **options)
            call = SimpleNamespace(attempt=attempt, before=before, read=read, options=options, frames=[])

            def recording_confirm(frame):
                call.frames.append(frame)
                return confirm(frame)

            self.calls.append(call)
            return plan, recording_confirm

        patcher = mock.patch.object(screen_control, "masked_place_parking", spy)
        patcher.start()
        self.addCleanup(patcher.stop)

    def open_chest_with_anonymous_carried_stack(self):
        self.control.observer.config = dataclasses.replace(self.control.observer.config, icons=NullIconReader())
        self.source.matching_stack_sprites = True
        self.engine.observe()
        self.assertEqual(self.propose("open")["status"], "confirmed")
        self.source.carried = ("minecraft:coal", 16)
        self.source.cursor = CursorState(True, self.source.park)

    def display_tooltip(self, event):
        self.game(event)
        if event == ("button", LEFT_BUTTON, True):
            self.source.tooltip = True

    def nominal(self):
        self.open_chest_with_anonymous_carried_stack()
        self.desktop.on_input = self.display_tooltip
        result = self.control.place_slot(0)
        self.assertEqual(len(self.calls), 1)
        return result, self.calls[0]

    def decide(self, call, *, attempt=None, before=None, read=None, clock=None):
        return masked_place_parking(attempt or call.attempt, before or call.before, read or call.read,
                                    clock=clock or call.options["clock"], limits=call.options["limits"])

    def refusal(self, check_call, *args, **kwargs):
        with self.assertRaises(ParkRefused) as caught:
            check_call(*args, **kwargs)
        self.assertIsInstance(caught.exception, InputRefused)
        self.assertEqual(caught.exception.code, "park_context_changed")  # motif publié, inchangé
        return caught.exception


class TestNominalCase(ParkCase):
    def test_the_nominal_masked_placement_is_still_accepted_and_the_executor_check_passes(self):
        result, call = self.nominal()
        self.assertEqual((result.status, result.reason), ("done", "place_done"), result)
        self.assertEqual(len(call.frames), 1)
        self.assertEqual(self.control.stack_pending, None)
        self.assertFalse([e for e in self.control.journal if e.kind == "aborted"])
        self.assertEqual(self.decide(call)[0].label, self.control.last_input.label)  # même plan, mêmes conditions


class TestDecisionRefusals(ParkCase):
    def setUp(self):
        super().setUp()
        _, self.call = self.nominal()
        self.now = self.call.read.observation

    def read_with(self, **changes):
        return dataclasses.replace(self.call.read, observation=dataclasses.replace(self.now, **changes))

    def check(self, expected, **kwargs):
        error = self.refusal(self.decide, self.call, **kwargs)
        self.assertEqual(error.check, expected)
        self.assertEqual(error.evidence["stage"], "decision")
        return error

    def test_each_decision_condition_has_its_own_check(self):
        window = self.now.window
        position = self.call.before.world.position
        before_world = dataclasses.replace(self.call.before.world, position=dataclasses.replace(
            position, value=tuple(v + 1 for v in position.value)))
        cases = {
            "park_interface_state": dict(read=self.read_with(menu=self.call.before.menu)),
            "park_window_changed": dict(read=self.read_with(window=dataclasses.replace(window, hwnd=window.hwnd + 1))),
            "park_window_state": dict(read=self.read_with(window=dataclasses.replace(window, foreground=False))),
            "park_session_changed": dict(read=self.read_with(session_id="autre-session")),
            "park_world_changed": dict(before=dataclasses.replace(self.call.before, world=before_world)),
            "park_read_order": dict(attempt=dataclasses.replace(self.call.attempt, after_seq=self.now.seq)),
            "park_read_stale": dict(clock=lambda: self.now.captured_at + 10),
            "park_problems": dict(read=self.read_with(problems=(Problem("stale", "world"),))),
            "park_menu_identity": dict(attempt=dataclasses.replace(self.call.attempt, fingerprint="autre")),
            "park_geometry": dict(read=dataclasses.replace(self.call.read, parking_point=None)),
        }
        for expected, kwargs in cases.items():
            with self.subTest(expected):
                error = self.check(expected, **kwargs)
                self.assertIn("decision", error.frames)

    def test_a_refusal_before_any_move_keeps_the_same_acceptance_for_the_other_inputs(self):
        self.assertIsNotNone(self.decide(self.call))  # chaque cas ci-dessus échoue seul : le cas nominal reste accepté


class TestConfirmRefusals(ParkCase):
    def setUp(self):
        super().setUp()
        _, self.call = self.nominal()
        self.now = self.call.read.observation
        self.frame = self.call.frames[0]
        _, self.confirm = self.decide(self.call)  # confirmation neuve, appelable sur des trames modifiées

    def frame_with(self, **changes):
        return dataclasses.replace(self.frame, **changes)

    def check(self, expected, frame):
        error = self.refusal(self.confirm, frame)
        self.assertEqual(error.check, expected)
        evidence = error.evidence
        self.assertEqual((evidence["stage"], evidence["decision_seq"], evidence["frame_seq"]),
                         ("confirm", self.now.seq, frame.seq))
        return error

    def test_the_nominal_frame_is_accepted(self):
        self.assertIsNone(self.confirm(self.frame))

    def test_a_different_window_has_its_own_check(self):
        window = self.frame.window
        self.check("park_window_changed", self.frame_with(window=dataclasses.replace(window, hwnd=window.hwnd + 1)))

    def test_foreground_minimized_and_dpi_share_the_window_state_check(self):
        window = self.frame.window
        for name, changes in {"avant-plan": {"foreground": False}, "minimisée": {"minimized": True},
                              "dpi": {"dpi": (window.dpi or 96) + 24}}.items():
            with self.subTest(name):
                error = self.check("park_window_state", self.frame_with(window=dataclasses.replace(window, **changes)))
                self.assertEqual(error.evidence["dpi_before"], self.now.window.dpi)

    def test_a_moved_cursor_lists_the_differing_fields(self):
        x, y = self.call.read.cursor.client_xy
        error = self.check("park_cursor_changed", self.frame_with(cursor=CursorState(True, (x + 5, y))))
        self.assertEqual(error.evidence["cursor_differences"], {"client_xy": [f"{x},{y}", f"{x + 5},{y}"]})
        error = self.check("park_cursor_changed", self.frame_with(cursor=CursorState(False, (x, y))))
        self.assertEqual(error.evidence["cursor_differences"], {"showing": [True, False]})

    def test_frame_order_covers_the_sequence_and_the_capture_time(self):
        self.check("park_frame_order", self.frame_with(seq=self.now.seq))
        self.check("park_frame_order", self.frame_with(captured_at=self.now.captured_at))

    def test_a_stale_decision_read_has_its_own_check(self):
        times = iter([self.now.captured_at, self.now.captured_at + 10, self.now.captured_at + 10])
        _, confirm = masked_place_parking(self.call.attempt, self.call.before, self.call.read,
                                          clock=lambda: next(times), limits=self.call.options["limits"])
        with self.assertRaises(ParkRefused) as caught:
            confirm(self.frame)
        self.assertEqual(caught.exception.check, "park_read_stale")
        self.assertGreaterEqual(caught.exception.evidence["decision_age_ms"], 10000)

    def test_a_changed_panel_reports_the_difference_and_both_frames(self):
        panel = self.call.read.interface.layout.region("gui")
        rgb = bytearray(self.frame.frame.rgb)
        width = self.frame.frame.width
        for x, y, delta in ((panel.x + 3, panel.y + 4, 7), (panel.x + 10, panel.y + 6, 90)):
            offset = (y * width + x) * 3
            rgb[offset] = rgb[offset] + delta if rgb[offset] + delta < 256 else rgb[offset] - delta
        changed = SimpleNamespace(width=width, height=self.frame.frame.height, rgb=bytes(rgb))
        error = self.check("park_panel_changed", self.frame_with(frame=changed))
        evidence = error.evidence
        self.assertEqual(evidence["panel_diff_pixels"], 2)
        self.assertEqual(evidence["panel_diff_bbox"], "3,4,11,7")
        self.assertEqual(evidence["panel_diff_max_channel"], 90)
        self.assertEqual(set(error.frames), {"decision", "refused"})

    def test_every_evidence_value_is_scalar(self):
        x, y = self.call.read.cursor.client_xy
        error = self.check("park_cursor_changed", self.frame_with(cursor=CursorState(True, (x + 1, y))))
        self.assertTrue(_scalars_only(error.evidence), error.evidence)


def _scalars_only(value, top=True):
    if isinstance(value, dict):
        return all(isinstance(k, str) and _scalars_only(v, False) for k, v in value.items())
    if isinstance(value, list):
        return not top and all(isinstance(v, (bool, int, float, str, type(None))) for v in value)
    return isinstance(value, (bool, int, float, str, type(None)))


class TestJournalAndTraces(ParkCase):
    def refuse_on_the_executor_frame(self):
        self.open_chest_with_anonymous_carried_stack()

        def move_the_cursor_after_the_burst(event):
            self.game(event)
            if event == ("button", LEFT_BUTTON, True):
                self.source.tooltip = True
                close_on = self.source.grabs + 3  # rafale de continuité suivie de la trame d'exécution

                def move(source, grab):
                    if grab == close_on:
                        source.cursor = CursorState(True, source.centers[1])

                self.source.on_grab = move

        self.desktop.on_input = move_the_cursor_after_the_burst

    def test_the_aborted_entry_explains_the_refusal_with_scalar_values_only(self):
        self.refuse_on_the_executor_frame()
        result = self.control.place_slot(0)
        self.assertEqual((result.status, result.reason), ("unresolved", "park_context_changed"), result)
        entries = [e for e in self.control.journal_dicts() if e["kind"] == "aborted"]
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual((entry["reason"], entry["data"]["check"]), ("park_context_changed", "park_cursor_changed"))
        data = entry["data"]
        self.assertEqual(set(data) - {"cursor_differences"}, {"check", "stage", "decision_seq", "frame_seq",
                                                              "decision_age_ms", "frame_age_ms"})
        self.assertEqual(list(data["cursor_differences"]), ["client_xy"])
        self.assertTrue(data["frame_seq"] > data["decision_seq"])
        self.assertTrue(_scalars_only(data), data)
        json.dumps(entry, allow_nan=False)
        self.assertEqual(self.post_moves(), [])

    def post_moves(self):
        click = self.presses(LEFT_BUTTON)[0]
        return [event for event in self.log[self.log.index(click) + 1:] if event[0] == "point"]

    def test_no_trace_file_is_written_by_default(self):
        self.refuse_on_the_executor_frame()
        self.control.place_slot(0)
        entry = [e for e in self.control.journal_dicts() if e["kind"] == "aborted"][0]
        self.assertNotIn("trace_files", entry["data"])
        self.assertIsNone(self.control.trace_dir)
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_a_configured_trace_directory_receives_the_decision_and_refused_frames_as_png(self):
        self.refuse_on_the_executor_frame()
        self.control.trace_dir = self.tmp / "traces"
        self.control.place_slot(0)
        entry = [e for e in self.control.journal_dicts() if e["kind"] == "aborted"][0]
        files = sorted(path.name for path in (self.tmp / "traces").iterdir())
        self.assertEqual(len(files), 2, files)
        self.assertTrue(files[0].endswith("-decision.png") and files[1].endswith("-refused.png"), files)
        for path in (self.tmp / "traces").iterdir():
            self.assertEqual(path.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        self.assertIn("trace_files", entry["data"])

    def test_the_session_journal_carries_the_refusal_evidence(self):
        self.refuse_on_the_executor_frame()
        self.control.trace_dir = None
        lines = iter([ARM_WORD, "place 0", "quit"])
        screen_session(self.control, self.config, reports=self.tmp, hwnd=1001, read_line=lambda _: next(lines),
                       write=lambda *_: None)
        journal = [json.loads(line) for line in next(self.tmp.glob("screen-session-*.jsonl")).read_text(
            encoding="utf-8").splitlines()]
        aborted = [e for c in journal if c["event"] == "command" for e in c["journal"] if e["kind"] == "aborted"]
        self.assertEqual([e["data"]["check"] for e in aborted], ["park_cursor_changed"])


if __name__ == "__main__":
    unittest.main()
