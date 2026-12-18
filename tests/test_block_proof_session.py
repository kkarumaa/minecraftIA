"""Décisions du joueur QV1 et QV2 du 2026-12-18 (docs/monde-construire.md) : preuve valable toute la session sauf
action contraire, cases vues pendant la marche en preuve faible. Simulation seulement."""

import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.block_map import (
    BlockMap,
    cells_to_invalidate,
    evaluate_block_criterion,
    facts_from_terrain,
    is_proven,
)
from minecraftia.memory import WorldMemory
from minecraftia.terrain import TerrainMap

PLANKS = "minecraft:oak_planks"
SAND = "minecraft:sand"
CELL = (0, 64, 0)
CRITERION = {"id": "c", "kind": "block_at", "at": list(CELL), "block": PLANKS}


def placed(known, cell=CELL, block=PLANKS, at=10.0, session="s1"):
    known.record(cell, "solid", block, proof="placed", source="place_block", session_id=session, at=at)


class InvalidationTests(unittest.TestCase):
    def test_invalidated_fact_no_longer_proves(self):
        known = BlockMap()
        placed(known)
        self.assertTrue(known.invalidate(CELL))
        self.assertFalse(known.invalidate(CELL))  # déjà invalidé
        fact = known.get(CELL)
        self.assertTrue(fact.invalidated)
        self.assertFalse(is_proven(fact, session_id="s1", now=11.0))
        row = evaluate_block_criterion(CRITERION, known, session_id="s1", now=11.0)
        self.assertEqual((row["status"], row["evidence"]["invalidated"]), ("unavailable", 1))
        self.assertFalse(known.invalidate((9, 9, 9)))  # case inconnue : rien

    def test_new_observation_restores_proof(self):
        known = BlockMap()
        placed(known)
        known.invalidate(CELL)
        known.record(CELL, "solid", PLANKS, proof="inspected", source="inspect_block", session_id="s1", at=20.0)
        self.assertTrue(is_proven(known.get(CELL), session_id="s1", now=21.0))

    def test_cells_to_invalidate(self):
        place = {"name": "place_block", "args": {"target": list(CELL), "item": PLANKS}}
        self.assertEqual(cells_to_invalidate(place, {"status": "uncertain"}), [CELL])
        for status in ("confirmed", "refused", "failed"):
            self.assertEqual(cells_to_invalidate(place, {"status": status}), [])
        broken = {"name": "break_block", "args": {"target": list(CELL), "block": PLANKS}}
        self.assertEqual(cells_to_invalidate(broken, {"status": "uncertain"}), [CELL])
        known = BlockMap()
        placed(known, (0, 65, 0), SAND)
        self.assertEqual(cells_to_invalidate(broken, {"status": "confirmed"}, known.get), [(0, 65, 0)])
        other = BlockMap()
        placed(other, (0, 65, 0), PLANKS)
        self.assertEqual(cells_to_invalidate(broken, {"status": "confirmed"}, other.get), [])
        self.assertEqual(cells_to_invalidate({"name": "look", "args": {}}, {"status": "uncertain"}), [])


class WeakProofTests(unittest.TestCase):
    def test_walked_never_proves(self):
        known = BlockMap()
        known.record(CELL, "solid", PLANKS, proof="walked", source="terrain", session_id="s1", at=10.0)
        row = evaluate_block_criterion(CRITERION, known, session_id="s1", now=11.0)
        self.assertEqual((row["status"], row["evidence"]["weak"]), ("unavailable", 1))

    def test_walked_does_not_override_stronger(self):
        known = BlockMap()
        placed(known)
        self.assertEqual(known.record(CELL, "solid", None, proof="walked", source="terrain", session_id="s1",
                                      at=20.0), "confirmed")
        fact = known.get(CELL)
        self.assertEqual((fact.proof, fact.observed_unix, fact.invalidated), ("placed", 10.0, False))
        # Vide traversé contre un bloc plein plus fort : invalidé, pas remplacé.
        self.assertEqual(known.record(CELL, "empty", None, proof="walked", source="terrain", session_id="s1",
                                      at=30.0), "invalidated")
        fact = known.get(CELL)
        self.assertEqual((fact.state, fact.proof, fact.invalidated), ("solid", "placed", True))

    def test_walked_solid_replaces_empty(self):
        known = BlockMap()
        known.record(CELL, "empty", None, proof="broken", source="break_block", session_id="s1", at=10.0)
        self.assertEqual(known.record(CELL, "solid", "minecraft:stone", proof="walked", source="terrain",
                                      session_id="s1", at=20.0), "replaced")
        self.assertEqual(known.get(CELL).proof, "walked")

    def test_facts_from_terrain(self):
        terrain = TerrainMap()
        terrain.observe((1, 63, 1), "solid", "minecraft:grass_block", 5.0, "probe")
        terrain.observe((1, 64, 1), "empty", None, 6.0, "walk")
        terrain.observe((2, 64, 2), "solid", "minecraft:stone", 7.0, "probe")
        terrain.observe((2, 64, 2), "empty", None, 8.0, "probe")  # vide contre bloc : douteux, ignoré
        entries = facts_from_terrain(terrain.cells)
        self.assertEqual(entries, [((1, 64, 1), "empty", None, 6.0), ((1, 63, 1), "solid", "minecraft:grass_block",
                                                                       5.0)])
        self.assertEqual(facts_from_terrain(terrain.cells, 5.0), [((1, 64, 1), "empty", None, 6.0)])
        self.assertEqual(len(facts_from_terrain(terrain.cells, limit=1)), 1)


class MemoryColumnTests(unittest.TestCase):
    def test_table_without_invalidated_column_upgraded_additively(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "worlds.sqlite3"
            memory = WorldMemory(path)
            with closing(sqlite3.connect(path)) as db, db:  # table d'avant QV1 (sans colonne ``invalidated``)
                db.execute("""CREATE TABLE block_facts (
                    world_id TEXT NOT NULL, dimension TEXT NOT NULL, x INTEGER NOT NULL, y INTEGER NOT NULL,
                    z INTEGER NOT NULL, state TEXT NOT NULL, block TEXT, proof TEXT NOT NULL, source TEXT NOT NULL,
                    session_id TEXT NOT NULL, request_id TEXT, observed_unix REAL NOT NULL,
                    confirmations INTEGER NOT NULL, contradictions INTEGER NOT NULL,
                    PRIMARY KEY (world_id, dimension, x, y, z))""")
                db.execute("INSERT INTO block_facts VALUES ('w', 'minecraft:overworld', 0, 64, 0, 'solid', ?, "
                           "'placed', 'place_block', 's1', NULL, 10.0, 1, 0)", (PLANKS,))
                version = db.execute("PRAGMA user_version").fetchone()[0]
            old = memory.load_block_map("w", "minecraft:overworld")
            self.assertFalse(old.get(CELL).invalidated)  # ligne d'avant : non invalidée
            old.invalidate(CELL)
            memory.save_block_facts("w", "minecraft:overworld", old.take_changes())
            self.assertTrue(memory.load_block_map("w", "minecraft:overworld").get(CELL).invalidated)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], version)


if __name__ == "__main__":
    unittest.main()
