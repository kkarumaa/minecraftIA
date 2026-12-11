import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.engine import Engine
from minecraftia.simulation import ITEM, item_count, make_simulation, move_items, run_mission
from minecraftia.state import Config


class MissionTests(unittest.TestCase):
    def setUp(self):
        self.config = Config.load(ROOT / "config.example.json")
        self.mission = json.loads((ROOT / "missions" / "transfer.example.json").read_text(encoding="utf-8"))

    def run_scenario(self, scenario):
        backend = make_simulation(self.config, scenario)
        engine = Engine(self.config, backend)
        return backend, engine, run_mission(engine, self.mission)

    def test_exact_quantity_added_to_the_correct_chest(self):
        backend, _, result = self.run_scenario("normal")
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual((result["taken_confirmed"], result["deposited_confirmed"]), (5, 5))
        self.assertEqual(result["chest_stock"], {"source": {"before": 12, "after": 7},
                                                  "destination": {"before": 1, "after": 6}})
        source, destination = self.config.chests
        self.assertEqual(item_count(backend.chests[source], ITEM), 7)
        self.assertEqual(item_count(backend.chests[destination], ITEM), 6)
        self.assertEqual(item_count(backend.player, ITEM), 2)
        self.assertIsNone(backend.open_chest)
        self.assertIn("navigate", [step["action"] for step in result["steps"]])
        self.assertTrue(all(step["result"]["status"] == "confirmed" for step in result["steps"]))

    def test_short_stock_does_not_transfer(self):
        backend, _, result = self.run_scenario("insufficient")
        self.assertEqual(result["status"], "insufficient_stock", result)
        self.assertEqual((result["available"], result["required"]), (2, 5))
        self.assertEqual(item_count(backend.player, ITEM), 2)
        self.assertNotIn("transfer_exact", [step["action"] for step in result["steps"]])

    def test_night_closes_source_chest_and_sleeps_with_progress_reported(self):
        backend, engine, result = self.run_scenario("night")
        self.assertEqual(result["status"], "paused", result)
        self.assertEqual((result["taken_confirmed"], result["deposited_confirmed"]), (5, 0))
        actions = [step["action"] for step in result["steps"]]
        self.assertEqual(actions.count("transfer_exact"), 1)
        self.assertIn("close", actions)
        self.assertEqual(actions[-1], "sleep")
        self.assertEqual(backend.reading.screen, "lit")
        self.assertEqual(item_count(backend.player, ITEM), 7)
        retry = run_mission(engine, self.mission)
        self.assertEqual(retry["status"], "refused", retry)
        self.assertEqual(retry["steps"], [])
        self.assertEqual(retry["checkpoint"]["taken_confirmed"], 5)

    def test_emergency_stop_refuses_before_input(self):
        backend, _, result = self.run_scenario("stopped")
        self.assertEqual(result["status"], "stopped", result)
        self.assertEqual(result["steps"][-1]["result"]["status"], "refused")
        self.assertIsNone(backend.reading.target)
        self.assertEqual(item_count(backend.player, ITEM), 2)

    def test_partial_transfer_suspends_followup_and_retry(self):
        backend, engine, result = self.run_scenario("uncertain")
        self.assertEqual(result["status"], "uncertain", result)
        self.assertEqual(result["steps"][-1]["action"], "transfer_exact")
        self.assertEqual(result["taken_confirmed"], 0)
        self.assertEqual(item_count(backend.player, ITEM), 6)
        retry = run_mission(engine, self.mission)
        self.assertEqual(retry["status"], "refused", retry)
        self.assertEqual(retry["checkpoint"]["status"], "uncertain")
        self.assertEqual(item_count(backend.player, ITEM), 6)
        # A late inventory update may confirm the original take without a new action.
        move_items(backend.chests[self.config.chests[0]], backend.player, ITEM, 1)
        self.assertEqual(engine.reconcile()["status"], "confirmed")
        self.assertEqual(run_mission(engine, self.mission)["status"], "refused")
        self.assertEqual(item_count(backend.player, ITEM), 7)

    def test_full_inventory_refuses_before_mutation(self):
        backend = make_simulation(self.config)
        backend.player[:] = [(ITEM, 64)] * len(backend.player)
        engine = Engine(self.config, backend)
        result = run_mission(engine, self.mission)
        self.assertEqual(result["status"], "refused", result)
        self.assertEqual(result["steps"][-1]["action"], "transfer_exact")
        self.assertEqual(item_count(backend.chests[self.config.chests[0]], ITEM), 12)
        self.assertFalse(engine.state()["suspended"])

    def test_missing_capability_is_named_before_observation(self):
        backend = make_simulation(self.config)
        backend.capabilities = tuple(name for name in backend.capabilities if name != "transfer_exact")
        result = run_mission(Engine(self.config, backend), self.mission)
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["missing_capabilities"], ["transfer_exact"])

    def test_invalid_mission_is_refused_without_action(self):
        backend = make_simulation(self.config)
        engine = Engine(self.config, backend)
        result = run_mission(engine, dict(self.mission, quantity=True))
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["steps"], [])
