"""Lot A du cassage : temps de cassage (appris, délai prudent fixe) et mémorisation (docs/monde-casser.md C6).

Décision du joueur (2026-12-18) : aucune table de duretés ni formule vanilla écrite à la main.

Résultats **en simulation** : aucune entrée, aucune fenêtre ; mémoire dans un fichier temporaire."""

import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from minecraftia import break_timing
from minecraftia.break_timing import BreakTimes, BreakTimingLimits
from minecraftia.memory import WorldMemory
from minecraftia.state import Uncertain

KEY = ("1.20.6", "minecraft:stone", "minecraft:wooden_pickaxe")


class NoHandWrittenTableTests(unittest.TestCase):
    def test_the_hardness_table_and_the_vanilla_formula_are_gone(self):
        for name in ("HARDNESS", "TIER_SPEED", "vanilla_ticks", "formula_seconds", "TICKS_PER_SECOND"):
            self.assertFalse(hasattr(break_timing, name), name)
        self.assertNotIn("formula_factor", BreakTimingLimits.__dataclass_fields__)

    def test_estimate_and_budget_take_no_formula(self):
        times = BreakTimes()
        with self.assertRaises(TypeError):
            times.estimate(*KEY, formula=1.2)
        with self.assertRaises(TypeError):
            times.hold_budget(*KEY, formula=1.2)


class BreakTimesTests(unittest.TestCase):
    def test_median_and_sources(self):
        times = BreakTimes()
        self.assertEqual(times.estimate(*KEY), (6.0, "default"))
        for seconds in (1.0, 3.0, 2.0):
            times.record(KEY, seconds)
        self.assertEqual(times.learned(KEY), 2.0)
        times.record(KEY, 10.0)
        self.assertEqual(times.learned(KEY), 2.5)
        self.assertEqual(times.estimate(*KEY), (2.5, "learned"))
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
        self.assertEqual(times.hold_budget(*KEY), 6.0)  # rien d'appris : délai prudent fixe
        times.record(KEY, 2.0)
        self.assertEqual(times.hold_budget(*KEY), 3.5)  # appris 2 x 1,5 + 0,5
        times.record(KEY, 100.0)
        times.record(KEY, 100.0)
        self.assertEqual(times.hold_budget(*KEY), 20.0)  # plafond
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
