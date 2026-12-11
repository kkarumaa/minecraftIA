import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from runtime.forge_observation import ForgeObserver

from minecraftia.state import Uncertain

SESSION = "ec06f21d-3908-41cd-a412-f3bacf50cbef"
NEXT_SESSION = "b14fcb57-5c41-42a0-b202-56777e19c32d"


class ForgeObservationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "observation.json"
        self.wall = 1_000.0
        self.monotonic = 10.0
        self.frame = {
            "version": 1, "connected": True, "session_id": SESSION, "tick": 2,
            "captured_unix_ms": 999_750, "game_tick": 40_123, "day_tick": 16_123,
            "dimension": "minecraft:overworld", "position": [100.5, 65.0, 100.5],
            "angles": [-90.0, 2.5], "phase": "nuit", "screen": "coffre",
            "size": [1280, 720], "window": "512", "focused": True, "integrated": True,
            "stationary": True, "empty_hands": True, "cursor_empty": True,
            "open_chest": [102, 65, 100], "menu_id": 1, "menu_revision": 8,
            "chest_slots": [["minecraft:iron_ingot", 7]] + [None] * 26,
            "player_slots": [None] * 36,
        }
        self.reader = ForgeObserver(self.path, wall_clock=lambda: self.wall,
                                    monotonic=lambda: self.monotonic)

    def write(self, **fields):
        self.path.write_text(json.dumps({**self.frame, **fields}), encoding="utf-8")

    def test_reads_slots_time_and_chest_identity_and_exposes_no_action(self):
        self.write()
        observation = self.reader.observe()
        self.assertEqual(self.reader.capabilities, ())
        self.assertEqual(observation.captured_at, 9.75)
        self.assertEqual(observation.reading.day_tick, 16_123)
        self.assertEqual((observation.session_id, observation.tick), (SESSION, 2))
        self.assertEqual(observation.chest_slots[0], ("minecraft:iron_ingot", 7))
        self.assertEqual(observation.open_chest, (102, 65, 100))
        self.assertEqual(observation.metadata["menu_revision"], 8)
        self.assertEqual(observation.metadata["game_tick"], 40_123)
        self.assertEqual(len(observation.player_slots), 36)
        self.assertIs(self.reader.observe(), observation)
        self.reader.guard()
        with self.assertRaises(Uncertain):
            self.reader.execute(None, observation)

    def test_chest_slots_can_exist_without_identity_and_can_be_pending(self):
        self.write(integrated=False, open_chest=None)
        observation = self.reader.observe()
        self.assertIsNone(observation.open_chest)
        self.assertIsNotNone(observation.chest_slots)
        self.write(tick=3, integrated=False, open_chest=None, chest_slots=None, menu_revision=0)
        self.assertIsNone(self.reader.observe().chest_slots)

    def test_unfocused_and_moving_frames_are_visible_but_guard_refuses(self):
        self.write(tick=3, focused=False, stationary=False)
        observation = self.reader.observe()
        self.assertFalse(observation.reading.stationary)
        self.assertFalse(observation.metadata["focused"])
        with self.assertRaisesRegex(Uncertain, "premier plan"):
            self.reader.guard()

    def test_stale_future_and_reuse_are_rejected(self):
        self.write(captured_unix_ms=998_000)
        with self.assertRaises(Uncertain):
            self.reader.observe()
        self.write(captured_unix_ms=1_000_001)
        with self.assertRaises(Uncertain):
            self.reader.observe()
        self.write()
        self.reader.observe()
        self.monotonic += 2
        with self.assertRaises(Uncertain):
            self.reader.observe()

    def test_session_change_disconnection_and_tick_regression_are_rejected(self):
        self.write()
        self.reader.observe()
        for fields in ({"tick": 1}, {"focused": False}, {"connected": False},
                       {"tick": 3, "window": "513"},
                       {"session_id": NEXT_SESSION, "tick": 3}):
            with self.subTest(fields=fields), self.assertRaises(Uncertain):
                self.write(**fields)
                self.reader.observe()
        self.write(tick=3)
        self.assertEqual(self.reader.observe().tick, 3)

    def test_requires_consistent_complete_fields(self):
        for fields in ({"integrated": False}, {"screen": "jeu"}, {"player_slots": []},
                       {"angles": [0, float("nan")]}, {"menu_revision": True},
                       {"target_type": "bed"}, {"open_chest": [102.0, 65, 100]}):
            with self.subTest(fields=fields), self.assertRaises(Uncertain):
                self.write(**fields)
                self.reader.observe()
        self.path.write_text('{"truncated": ', encoding="utf-8")
        with self.assertRaises(Uncertain):
            self.reader.observe()
        self.path.write_text('{"version":1,"version":1}', encoding="utf-8")
        with self.assertRaises(Uncertain):
            self.reader.observe()
        self.assertIsNone(self.reader.session_id)

    def test_explicit_session_prevents_attaching_to_wrong_publisher(self):
        reader = ForgeObserver(self.path, session_id=NEXT_SESSION, wall_clock=lambda: self.wall,
                               monotonic=lambda: self.monotonic)
        self.write()
        with self.assertRaises(Uncertain):
            reader.observe()

    def test_double_chest_and_process_binding(self):
        centers = [[10 + n % 9 * 20, 10 + n // 9 * 20] for n in range(90)]
        self.write(hwnd="128", pid=42, open_chest_partner=[103, 65, 100],
                   chest_slots=[None] * 54, menu_slot_centers=centers, server_inventory_tick=123)
        observation = self.reader.observe()
        self.assertEqual(observation.metadata["hwnd"], 128)
        self.assertEqual(observation.metadata["open_chest_partner"], (103, 65, 100))
        self.assertEqual(observation.metadata["menu_slot_centers"][89], tuple(centers[89]))
        self.assertEqual(observation.metadata["server_inventory_tick"], 123)
        for fields in ({"hwnd": "129", "pid": 42}, {"hwnd": "128", "pid": 43},
                       {"dimension": "minecraft:the_nether"}):
            with self.subTest(fields=fields), self.assertRaises(Uncertain):
                self.write(tick=3, **fields)
                self.reader.observe()

    def test_rejects_inconsistent_double_chests_or_slot_geometry(self):
        for fields in ({"open_chest_partner": [103, 65, 100]},
                       {"open_chest_partner": [102, 66, 100], "chest_slots": [None] * 54},
                       {"open_chest_partner": [103, 65, 101], "chest_slots": [None] * 54},
                       {"chest_slots": [None] * 54}, {"menu_slot_centers": [[9, 8]] * 63},
                       {"hwnd": "0", "pid": 123}, {"hwnd": "5"}, {"server_inventory_tick": False}):
            with self.subTest(fields=fields), self.assertRaises(Uncertain):
                self.write(**fields)
                self.reader.observe()


if __name__ == "__main__":
    unittest.main()
