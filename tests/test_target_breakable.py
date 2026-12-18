"""Capacité ``target`` étendue aux blocs cassables (docs/monde-recolter.md) : avec la clé de session ``breaking``, un
bloc non déclaré, permis par la zone et la permission de cassage, à portée de l'œil, devient visable ; son type n'est
pas vérifié (``break_block`` vérifie l'identifiant ensuite). Sans la clé, rien ne change.

Résultats **en simulation** : vrai ``Engine`` et vrai ``ScreenControl``, trames fictives et caméra simulée
(``test_screen_target.TargetCase``). Aucune fenêtre Minecraft, aucune entrée envoyée au système."""

import dataclasses
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from minecraftia.block_break import parse_breaking
from minecraftia.engine import Engine, plan_observed
from minecraftia.state import Uncertain
from test_screen_target import CHEST, PLAIN, TargetCase

LOG_BLOCK = (98, 66, 100)  # à 2 blocs de l'œil, rien entre les deux
FAR_BLOCK = (95, 66, 100)  # dans la zone, à plus de 4,5 blocs de l'œil
GATE = (99, 66, 100)  # entre l'œil et LOG_BLOCK


class BreakableCase(TargetCase):
    def arm(self, **breaking):
        breaking.setdefault("blocks", ["minecraft:stone"])
        stations = (*self.config.chests, *self.config.crafting_tables, *self.config.furnaces, self.config.bed)
        self.control.breaking = parse_breaking({"breaking": breaking}, self.config.zone, stations)


class TestBreakableTarget(BreakableCase):
    def test_without_the_breaking_key_an_undeclared_block_stays_unaimable(self):
        self.build(blocks={**PLAIN, LOG_BLOCK: "stone"})
        outcome = self.propose(LOG_BLOCK)
        self.assertEqual(outcome["status"], "refused", outcome)
        self.assertEqual(self.camera.moves, [])

    def test_a_breakable_block_is_aimed_and_proven_by_its_coordinates(self):
        self.build(yaw=0.0, blocks={**PLAIN, LOG_BLOCK: "stone"})
        self.arm()
        outcome = self.propose(LOG_BLOCK)
        self.assertEqual(outcome["status"], "confirmed", outcome)
        observed = self.engine.observe()
        self.assertEqual(observed.reading.target, LOG_BLOCK)
        self.assertIsNone(observed.target_type)  # aucun type de station : il n'est pas exigé
        self.assertGreater(len(self.camera.moves), 0)
        self.assertEqual(self.clicks(), [])  # visée seule
        self.assertEqual(self.desktop.down, set())

    def test_a_declared_station_keeps_its_typed_proof(self):
        self.build(yaw=30.0)
        self.arm()
        self.assertAimed(CHEST, "chest", self.propose(CHEST))

    def test_out_of_the_permission_or_out_of_reach_is_refused_before_any_input(self):
        self.build(blocks={**PLAIN, LOG_BLOCK: "stone", FAR_BLOCK: "stone"})
        self.arm(area={"min": [100, 62, 95], "max": [110, 69, 105]})
        outcome = self.propose(LOG_BLOCK)
        self.assertEqual(outcome["status"], "refused", outcome)
        self.assertTrue(outcome["reason"].startswith("not_permitted :"), outcome)
        self.arm()
        outcome = self.propose(FAR_BLOCK)
        self.assertEqual(outcome["status"], "refused", outcome)
        self.assertTrue(outcome["reason"].startswith("out_of_reach :"), outcome)
        self.assertEqual(self.camera.moves, [])

    def test_an_obstacle_is_refused_with_its_code_and_no_click(self):
        self.build(yaw=0.0, blocks={**PLAIN, LOG_BLOCK: "stone", GATE: "stone"})
        self.arm()
        outcome = self.propose(LOG_BLOCK)
        self.assertEqual(outcome["status"], "refused", outcome)
        self.assertTrue(outcome["reason"].startswith("target_obstructed :"), outcome)
        self.assertEqual(self.engine.observe().reading.target, GATE)
        self.assertEqual(self.clicks(), [])
        self.assertIsNone(self.engine.pending)

    def test_without_any_station_target_is_offered_only_with_the_breaking_key(self):
        self.build(blocks={LOG_BLOCK: "stone"})
        bare = dataclasses.replace(self.config, chests=(), bed=None, crafting_tables=(), furnaces=())
        self.engine = Engine(bare, self.control)
        self.engine.observe()
        self.assertNotIn("target", {item["name"] for item in self.engine.capabilities()})
        self.arm()
        entry = {item["name"]: item for item in self.engine.capabilities()}.get("target")
        self.assertIsNotNone(entry)
        self.assertIn("breaking", entry["description"])
        self.assertIn("break_block", entry["evidence"])
        self.assertEqual(self.propose(LOG_BLOCK)["status"], "confirmed")


class TestPlanBreakableTarget(BreakableCase):
    def test_plan_observed_gives_a_breakable_action_only_with_the_permission(self):
        state = self.build(blocks={**PLAIN, LOG_BLOCK: "stone"})
        with self.assertRaises(Uncertain):
            plan_observed(self.config, state, "target", {"target": list(LOG_BLOCK)})
        self.arm()
        action = plan_observed(self.config, state, "target", {"target": list(LOG_BLOCK)},
                               breaking=self.control.breaking)
        self.assertEqual((action.label, action.target, action.kind), ("target", LOG_BLOCK, "breakable"))
        with self.assertRaises(Uncertain):
            plan_observed(self.config, state, "target", {"target": list(LOG_BLOCK)},
                          breaking=self.control.breaking, reach=1.0)


if __name__ == "__main__":
    unittest.main()
