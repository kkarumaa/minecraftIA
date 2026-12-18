"""Carte des blocs prouvés (E12, docs/monde-construire.md B1–B5) : faits, fusion, ingestion, mémoire."""

import sqlite3
import sys
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia import memory as memory_module
from minecraftia.block_map import (
    BlockFact,
    BlockMap,
    facts_from_observation,
    facts_from_result,
    is_proven,
)
from minecraftia.memory import WorldMemory
from minecraftia.state import Uncertain
from minecraftia.terrain import Cell

PLANKS = "minecraft:oak_planks"
STONE = "minecraft:stone"


def record(known, cell, state, block, proof="placed", source="place_block", session="s1", at=100.0):
    return known.record(cell, state, block, proof=proof, source=source, session_id=session, at=at)


class BlockMapTests(unittest.TestCase):
    def test_record_new_confirmed_replaced(self):
        known = BlockMap()
        self.assertEqual(record(known, (0, 64, 0), "solid", PLANKS), "new")
        self.assertEqual(record(known, (0, 64, 0), "solid", PLANKS, at=110.0), "confirmed")
        fact = known.get((0, 64, 0))
        self.assertEqual((fact.confirmations, fact.contradictions, fact.observed_unix), (2, 0, 110.0))
        self.assertEqual(record(known, (0, 64, 0), "empty", None, "broken", "break_block", at=120.0), "replaced")
        fact = known.get((0, 64, 0))
        self.assertEqual((fact.state, fact.block, fact.proof, fact.contradictions), ("empty", None, "broken", 1))
        self.assertEqual(set(known.take_changes()), {(0, 64, 0)})
        self.assertEqual(known.take_changes(), {})

    def test_unknown_identifier_does_not_refresh_known_identity(self):
        known = BlockMap()
        record(known, (1, 64, 0), "solid", PLANKS, session="old", at=10.0)
        self.assertEqual(record(known, (1, 64, 0), "solid", None, "targeted", "observation", session="s1",
                                at=200.0), "confirmed")
        fact = known.get((1, 64, 0))
        self.assertEqual((fact.block, fact.session_id, fact.observed_unix, fact.confirmations),
                         (PLANKS, "old", 10.0, 2))
        # Un identifiant lu ensuite complète un fait plein sans identifiant.
        record(known, (2, 64, 0), "solid", None, "targeted", "observation")
        self.assertEqual(record(known, (2, 64, 0), "solid", STONE, "inspected", "inspect_block"), "confirmed")
        self.assertEqual(known.get((2, 64, 0)).block, STONE)
        # Un autre identifiant prouvé remplace et compte la contradiction.
        self.assertEqual(record(known, (2, 64, 0), "solid", PLANKS, "inspected", "inspect_block"), "replaced")
        self.assertEqual(known.get((2, 64, 0)).contradictions, 1)

    def test_targeted_does_not_downgrade_stronger_proof(self):
        known = BlockMap()
        record(known, (3, 64, 0), "solid", "minecraft:chest", "inspected", "inspect_block", at=10.0)
        self.assertEqual(record(known, (3, 64, 0), "solid", "minecraft:chest", "targeted", "observation", at=20.0),
                         "confirmed")
        fact = known.get((3, 64, 0))
        self.assertEqual((fact.proof, fact.observed_unix, fact.confirmations), ("inspected", 10.0, 2))
        record(known, (4, 64, 0), "empty", None, "broken", "break_block")
        self.assertEqual(record(known, (4, 64, 0), "solid", None, "targeted", "observation"), "replaced")

    def test_invalid_facts_refused(self):
        with self.assertRaises(Uncertain):
            BlockFact("empty", PLANKS, "broken", "break_block", "s1", 1.0)
        with self.assertRaises(Uncertain):
            BlockFact("solid", None, "guessed", "observation", "s1", 1.0)
        with self.assertRaises(Uncertain):
            BlockMap().record((0.5, 1, 2), "solid", None, proof="placed", source="place_block", session_id="s",
                              at=1.0)

    def test_freshness(self):
        fact = BlockFact("solid", PLANKS, "placed", "place_block", "s1", 100.0)
        # QV1 : toute la session ; une borne d'âge ne s'applique que si elle est donnée.
        self.assertTrue(is_proven(fact, session_id="s1", now=100_000.0))
        self.assertTrue(is_proven(fact, session_id="s1", now=700.0, max_age=600))
        self.assertFalse(is_proven(fact, session_id="s1", now=700.5, max_age=600))
        self.assertFalse(is_proven(fact, session_id="s2", now=101.0))
        self.assertFalse(is_proven(fact, session_id=None, now=101.0))

    def test_summary_and_box(self):
        known = BlockMap()
        record(known, (0, 64, 0), "solid", PLANKS)
        record(known, (5, 70, 5), "empty", None, "broken", "break_block")
        summary = known.summary()
        self.assertEqual((summary["cells"], summary["solid"], summary["empty"]), (2, 1, 1))
        self.assertEqual(summary["bounds"], [[0, 64, 0], [5, 70, 5]])
        self.assertEqual(list(known.facts_in({"min": [0, 64, 0], "max": [1, 65, 1]})), [(0, 64, 0)])
        with self.assertRaises(Uncertain):
            known.facts_in({"min": [2, 64, 0], "max": [1, 65, 1]})


class IngestionTests(unittest.TestCase):
    def test_facts_from_confirmed_results(self):
        placed = {"status": "confirmed", "place": {"status": "placed", "target": [1, 64, 2], "item": PLANKS}}
        self.assertEqual(facts_from_result(placed), [((1, 64, 2), "solid", PLANKS, "placed", "place_block")])
        broken = {"status": "confirmed", "break": {"status": "broken", "position": [1, 64, 2], "block": STONE}}
        self.assertEqual(facts_from_result(broken), [((1, 64, 2), "empty", None, "broken", "break_block")])
        solid = {"status": "confirmed", "inspect": {"status": "solid", "target": [3, 64, 3], "block": STONE,
                                                    "seen": [3, 64, 3], "seen_block": STONE}}
        self.assertEqual(facts_from_result(solid), [((3, 64, 3), "solid", STONE, "inspected", "inspect_block")])
        empty = {"status": "confirmed", "inspect": {"status": "empty", "target": [3, 64, 3], "block": None,
                                                    "seen": [3, 64, 5], "seen_block": STONE}}
        self.assertEqual(facts_from_result(empty), [((3, 64, 3), "empty", None, "inspected", "inspect_block"),
                                                    ((3, 64, 5), "solid", STONE, "inspected", "inspect_block")])
        occluded = {"status": "confirmed", "inspect": {"status": "occluded", "target": [3, 64, 3], "block": None,
                                                       "seen": [3, 64, 2], "seen_block": PLANKS}}
        self.assertEqual(facts_from_result(occluded),
                         [((3, 64, 2), "solid", PLANKS, "inspected", "inspect_block")])

    def test_unconfirmed_results_learn_nothing(self):
        for status in ("uncertain", "failed", "refused"):
            result = {"status": status, "place": {"status": "placed", "target": [1, 64, 2], "item": PLANKS}}
            self.assertEqual(facts_from_result(result), [])
        failed_place = {"status": "confirmed", "place": {"status": "failed", "target": [1, 64, 2], "item": PLANKS}}
        self.assertEqual(facts_from_result(failed_place), [])

    def test_facts_from_observation(self):
        def observation(screen="jeu", target=(1, 64, 2), kind=None):
            return SimpleNamespace(reading=SimpleNamespace(screen=screen, target=target), target_type=kind)

        self.assertEqual(facts_from_observation(observation()),
                         [((1, 64, 2), "solid", None, "targeted", "observation")])
        self.assertEqual(facts_from_observation(observation(kind="chest"))[0][2], "minecraft:chest")
        self.assertIsNone(facts_from_observation(observation(kind="bed"))[0][2])
        self.assertEqual(facts_from_observation(observation(screen="coffre")), [])
        self.assertEqual(facts_from_observation(observation(target=None)), [])
        public = {"reading": {"screen": "jeu", "target": [4, 5, 6]}, "target_type": "furnace"}
        self.assertEqual(facts_from_observation(public), [((4, 5, 6), "solid", "minecraft:furnace", "targeted",
                                                           "observation")])


class BlockMemoryTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "worlds.sqlite3"

    def version(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("PRAGMA user_version").fetchone()[0]

    def has_table(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT 1 FROM sqlite_master WHERE name = 'block_facts'").fetchone() is not None

    def test_save_load_replace_summary_clear(self):
        memory = WorldMemory(self.path)
        self.assertEqual(memory.load_block_map("w", "minecraft:overworld").facts, {})
        known = BlockMap()
        record(known, (0, 64, 0), "solid", PLANKS)
        record(known, (9, 64, 9), "empty", None, "broken", "break_block")
        self.assertEqual(memory.save_block_facts("w", "minecraft:overworld", known.take_changes()), 2)
        loaded = memory.load_block_map("w", "minecraft:overworld")
        self.assertEqual(loaded.get((0, 64, 0)), known.get((0, 64, 0)))
        record(loaded, (0, 64, 0), "empty", None, "broken", "break_block", at=200.0)
        memory.save_block_facts("w", "minecraft:overworld", loaded.take_changes())
        again = memory.load_block_map("w", "minecraft:overworld", box={"min": [0, 64, 0], "max": [0, 64, 0]})
        self.assertEqual((len(again), again.get((0, 64, 0)).state, again.get((0, 64, 0)).contradictions),
                         (1, "empty", 1))
        self.assertEqual(memory.load_block_map("w", "minecraft:the_nether").facts, {})
        self.assertEqual(memory.block_map_summary("w", "minecraft:overworld")["cells"], 2)
        self.assertEqual(memory.clear_block_map("w", "minecraft:overworld"), 2)
        self.assertEqual(memory.block_map_summary("w", "minecraft:overworld")["cells"], 0)

    def test_old_memory_version_4_opened_and_written_without_migration(self):
        memory = WorldMemory(self.path)
        memory.save_terrain("w", "minecraft:overworld", {(0, 63, 0): Cell("solid", None, 1.0, "walk")})
        self.assertEqual(self.version(), 4)
        self.assertFalse(self.has_table())
        reopened = WorldMemory(self.path)
        self.assertEqual(reopened.clear_block_map("w", "minecraft:overworld"), 0)
        self.assertEqual(reopened.block_map_summary("w", "minecraft:overworld")["cells"], 0)
        self.assertFalse(self.has_table())
        known = BlockMap()
        record(known, (0, 64, 0), "solid", PLANKS)
        reopened.save_block_facts("w", "minecraft:overworld", known.take_changes())
        self.assertTrue(self.has_table())
        self.assertEqual(self.version(), 4)
        self.assertEqual(len(WorldMemory(self.path).load_terrain("w", "minecraft:overworld")), 1)

    def test_bound_per_world_and_dimension(self):
        memory = WorldMemory(self.path)
        known = BlockMap()
        for x in range(3):
            record(known, (x, 64, 0), "solid", PLANKS)
        with patch.object(memory_module, "MAX_BLOCK_FACTS", 3):
            memory.save_block_facts("w", "minecraft:overworld", known.take_changes())
            record(known, (0, 64, 0), "empty", None, "broken", "break_block")  # remplacement : pas de case de plus
            memory.save_block_facts("w", "minecraft:overworld", known.take_changes())
            record(known, (9, 64, 0), "solid", PLANKS)
            with self.assertRaises(Uncertain):
                memory.save_block_facts("w", "minecraft:overworld", known.take_changes())
            other = BlockMap()
            record(other, (9, 64, 0), "solid", PLANKS)
            memory.save_block_facts("w", "minecraft:the_nether", other.take_changes())


if __name__ == "__main__":
    unittest.main()
