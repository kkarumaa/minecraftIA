"""Lot A du cassage : temps de cassage (formule, appris, délai) et mémorisation (docs/monde-casser.md C6).

Résultats **en simulation** : aucune entrée, aucune fenêtre ; mémoire dans un fichier temporaire."""

import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from minecraftia.break_timing import (
    HARDNESS,
    TIER_SPEED,
    TIERS,
    BreakTimes,
    BreakTimingLimits,
    formula_seconds,
    vanilla_ticks,
)
from minecraftia.memory import WorldMemory
from minecraftia.state import Uncertain

KEY = ("1.20.6", "minecraft:stone", "minecraft:wooden_pickaxe")


class FormulaTests(unittest.TestCase):
    def test_known_vanilla_values(self):
        # terre à main nue : 0,5 s... 0,5 * 1,5 / 1 = 0,75 s = 15 ticks
        self.assertEqual(vanilla_ticks(0.5, correct_tool_speed=1, can_harvest=True), 15)
        # pierre, pioche en bois : 1,5 * 1,5 / 2 = 1,125 s -> 23 ticks (arrondi supérieur)
        self.assertEqual(vanilla_ticks(1.5, correct_tool_speed=2, can_harvest=True), 23)
        # pierre à main nue : 1,5 * 5 = 7,5 s = 150 ticks
        self.assertEqual(vanilla_ticks(1.5, correct_tool_speed=1, can_harvest=False), 150)
        self.assertEqual(vanilla_ticks(0, correct_tool_speed=1, can_harvest=True), 0)
        self.assertEqual(vanilla_ticks(0.2, correct_tool_speed=12, can_harvest=True), 0)  # instantané
        self.assertIsNone(vanilla_ticks(-1, correct_tool_speed=1, can_harvest=True))

    def test_invalid_values(self):
        for hardness, speed in ((float("nan"), 1), (float("inf"), 1), ("1", 1), (1, 0), (1, -2), (True, 1), (1, None)):
            with self.assertRaises(Uncertain):
                vanilla_ticks(hardness, correct_tool_speed=speed, can_harvest=True)

    def test_tables(self):
        self.assertEqual(HARDNESS["minecraft:bedrock"], -1.0)
        self.assertEqual(HARDNESS["minecraft:torch"], 0.0)
        self.assertEqual(HARDNESS["minecraft:oak_log"], 2.0)
        self.assertEqual(HARDNESS["minecraft:white_wool"], 0.8)
        self.assertGreaterEqual(len(HARDNESS), 40)
        self.assertEqual(TIER_SPEED["golden"], 12.0)

    def test_formula_seconds(self):
        self.assertAlmostEqual(formula_seconds("minecraft:stone", correct_tool_speed=TIER_SPEED["wooden"]), 23 / 20)
        self.assertAlmostEqual(formula_seconds("minecraft:stone", can_harvest=False), 7.5)
        self.assertIsNone(formula_seconds("minecraft:bedrock"))
        self.assertIsNone(formula_seconds("minecraft:unknown_block"))
        self.assertAlmostEqual(formula_seconds("minecraft:dirt"), 0.75)
        self.assertEqual(set(TIER_SPEED), {*TIERS, "golden"})


class BreakTimesTests(unittest.TestCase):
    def test_median_and_sources(self):
        times = BreakTimes()
        self.assertEqual(times.estimate(*KEY), (6.0, "default"))
        self.assertEqual(times.estimate(*KEY, formula=1.2), (1.2, "formula"))
        for seconds in (1.0, 3.0, 2.0):
            times.record(KEY, seconds)
        self.assertEqual(times.learned(KEY), 2.0)
        times.record(KEY, 10.0)
        self.assertEqual(times.learned(KEY), 2.5)
        self.assertEqual(times.estimate(*KEY, formula=1.2), (2.5, "learned"))
        self.assertIsNone(times.learned(("1.20.6", "minecraft:stone", None)))

    def test_empty_hand_key_is_normalized(self):
        times = BreakTimes()
        times.record(("1.20.6", "minecraft:dirt", None), 0.8)
        self.assertEqual(times.learned(("1.20.6", "minecraft:dirt", "empty")), 0.8)

    def test_samples_are_bounded(self):
        times = BreakTimes()
        for index in range(50):
            times.record(KEY, float(index))
        self.assertEqual(times.count(KEY), 20)
        self.assertEqual(times.learned(KEY), 39.5)

    def test_invalid_record(self):
        times = BreakTimes()
        for bad in (-1, float("nan"), float("inf"), "1", None, True):
            with self.assertRaises(Uncertain):
                times.record(KEY, bad)
        with self.assertRaises(Uncertain):
            times.record(("", "minecraft:stone", None), 1.0)

    def test_hold_budget(self):
        times = BreakTimes()
        self.assertEqual(times.hold_budget(*KEY), 6.0)
        self.assertEqual(times.hold_budget(*KEY, formula=1.0), 2.5)  # 1 x 2 + 0,5
        times.record(KEY, 2.0)
        self.assertEqual(times.hold_budget(*KEY, formula=1.0), 3.5)  # max(3, 2) + 0,5
        self.assertEqual(times.hold_budget(*KEY, formula=100.0), 20.0)  # plafond
        custom = BreakTimes(BreakTimingLimits(default_seconds=30.0))
        self.assertEqual(custom.hold_budget(*KEY), 20.0)

    def test_no_progress(self):
        times = BreakTimes()
        self.assertFalse(times.known_unbreakable(KEY, 5.0))
        times.record_no_progress(KEY, 6.0)
        times.record_no_progress(KEY, 3.0)  # on garde le plus long
        self.assertTrue(times.known_unbreakable(KEY, 6.0))
        self.assertTrue(times.known_unbreakable(KEY, 2.0))
        self.assertFalse(times.known_unbreakable(KEY, 6.5))
        self.assertFalse(times.known_unbreakable(("1.20.6", "minecraft:stone", None), 1.0))
        times.record(KEY, 4.0)  # un cassage réussi lève le refus
        self.assertFalse(times.known_unbreakable(KEY, 2.0))
        for bad in (0, -1, float("nan"), "1"):
            with self.assertRaises(Uncertain):
                times.record_no_progress(KEY, bad)

    def test_limits_validated(self):
        for kwargs in ({"default_seconds": 0}, {"max_hold": float("nan")}, {"latency_margin": -1}):
            with self.assertRaises(Uncertain):
                BreakTimingLimits(**kwargs)


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "memory.sqlite"

    def test_roundtrip_and_user_version_unchanged(self):
        memory = WorldMemory(self.path)
        with closing(sqlite3.connect(self.path)) as db, db:
            before = db.execute("PRAGMA user_version").fetchone()[0]
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name = 'break_times'").fetchone())
        self.assertEqual(memory.load_break_times("w"), [])
        times = BreakTimes()
        times.attach(memory.break_time_store("w"))
        times.record(KEY, 1.0)
        times.record(KEY, 2.0)
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], before)
            self.assertIsNotNone(db.execute("SELECT 1 FROM sqlite_master WHERE name = 'break_times'").fetchone())
        again = BreakTimes()
        again.attach(WorldMemory(self.path).break_time_store("w"))
        self.assertEqual(again.learned(KEY), 1.5)
        other = BreakTimes()
        other.attach(memory.break_time_store("autre"))
        self.assertIsNone(other.learned(KEY))
        row = memory.load_break_times("w")[0]
        self.assertEqual((row["version"], row["block_id"], row["held_item_id"]), KEY)
        self.assertEqual(row["median"], 1.5)

    def test_no_progress_persisted(self):
        memory = WorldMemory(self.path)
        times = BreakTimes()
        times.attach(memory.break_time_store("w"))
        times.record_no_progress(KEY, 8.0)
        again = BreakTimes()
        again.attach(WorldMemory(self.path).break_time_store("w"))
        self.assertTrue(again.known_unbreakable(KEY, 8.0))
        self.assertFalse(again.known_unbreakable(KEY, 9.0))
        self.assertIsNone(again.learned(KEY))
        again.record(KEY, 2.0)
        third = BreakTimes()
        third.attach(WorldMemory(self.path).break_time_store("w"))
        self.assertFalse(third.known_unbreakable(KEY, 1.0))
        self.assertEqual(third.learned(KEY), 2.0)

    def test_bounded_and_invalid(self):
        memory = WorldMemory(self.path)
        memory.save_break_time("w", "1.20.6", "minecraft:dirt", "empty", [float(i) for i in range(30)])
        self.assertEqual(len(memory.load_break_times("w")[0]["samples"]), 20)
        for bad in ([], [float("nan")], [-1.0], ["1"], "1"):
            with self.assertRaises(Uncertain):
                memory.save_break_time("w", "1.20.6", "minecraft:dirt", "empty", bad)
        with self.assertRaises(Uncertain):
            memory.save_break_time("", "1.20.6", "minecraft:dirt", "empty", [1.0])

    def test_unreadable_row_and_store_failure_do_not_break(self):
        memory = WorldMemory(self.path)
        memory.save_break_time("w", "1.20.6", "minecraft:dirt", "empty", [1.0])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE break_times SET samples = 'oops'")
        self.assertEqual(memory.load_break_times("w"), [])

        class Broken:
            def load(self):
                raise Uncertain("x")

            def save(self, key, samples, no_progress=None):
                raise Uncertain("x")

        times = BreakTimes()
        times.attach(Broken())
        times.record(KEY, 1.0)
        self.assertEqual(times.learned(KEY), 1.0)


if __name__ == "__main__":
    unittest.main()
