"""``inspect_block`` (docs/monde-construire.md, B7) : règles du moteur, refus sans entrée, trois issues, lecture
illisible, exécution de la simulation. Simulation seulement."""

import sys
import time
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from runtime.screen_inspect import InspectRefused

from minecraftia.engine import INTERNAL_RULES, RULES, Engine, Observation, inspect_outcome, plan_observed
from minecraftia.simulation import make_simulation
from minecraftia.state import Config, Uncertain

CONFIG = Config.load(ROOT / "config.example.json")
STONE = "minecraft:stone"


def world(*blocks):
    backend = make_simulation(CONFIG)
    backend.blocks.update({cell: STONE for cell in blocks})
    return backend, Engine(CONFIG, backend)


def inspect(engine, target, *, internal=True):
    return engine.propose("inspect_block", {"target": list(target)}, engine.observe(), internal=internal)


class RulesTests(unittest.TestCase):
    def test_internal_only_and_absent_from_the_catalogue(self):
        _, engine = world()
        self.assertIn("inspect_block", INTERNAL_RULES)
        self.assertNotIn("inspect_block", RULES)
        self.assertNotIn("inspect_block", [entry["name"] for entry in engine.capabilities()])
        self.assertIn("inspect_block", [entry["name"] for entry in engine.internal_capabilities()])
        refused = inspect(engine, (103, 66, 100), internal=False)
        self.assertEqual(refused["status"], "refused", refused)

    def test_invalid_parameters_are_refused(self):
        _, engine = world()
        for args in ({}, {"target": [1, 2]}, {"target": [1, 2, 3], "x": 1}, {"target": [1.5, 2, 3]}):
            with self.subTest(args=args):
                result = engine.propose("inspect_block", args, engine.observe(), internal=True)
                self.assertEqual(result["status"], "refused", result)


class OutcomeTests(unittest.TestCase):
    def test_solid_reads_the_identifier(self):
        backend, engine = world((103, 66, 100))
        result = inspect(engine, (103, 66, 100))
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(result["inspect"], {"status": "solid", "target": [103, 66, 100], "block": STONE,
                                             "seen": [103, 66, 100], "seen_block": STONE})
        self.assertEqual(backend.blocks, {**backend.blocks})  # le monde n'a pas changé
        self.assertIsNone(engine.pending)

    def test_empty_when_the_ray_goes_farther(self):
        _, engine = world((108, 66, 100))
        result = inspect(engine, (103, 66, 100))
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(result["inspect"], {"status": "empty", "target": [103, 66, 100], "block": None,
                                             "seen": [108, 66, 100], "seen_block": STONE})

    def test_empty_when_nothing_is_in_range(self):
        _, engine = world()
        result = inspect(engine, (103, 66, 100))
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(result["inspect"]["status"], "empty")
        self.assertIsNone(result["inspect"]["seen"])

    def test_occluded_when_a_block_is_before_the_cell(self):
        _, engine = world((102, 66, 100))
        result = inspect(engine, (104, 66, 100))
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(result["inspect"], {"status": "occluded", "target": [104, 66, 100], "block": None,
                                             "seen": [102, 66, 100], "seen_block": STONE})

    def test_other_actions_carry_no_inspect_field(self):
        _, engine = world()
        result = engine.propose("target", {"target": list(CONFIG.chests[0])}, engine.observe())
        self.assertEqual(result["status"], "confirmed", result)
        self.assertNotIn("inspect", result)

    def test_inspect_outcome_unusable_readings(self):
        with self.assertRaises(Uncertain):  # identifiant illisible sur la case visée
            inspect_outcome((3, 66, 0), (0.5, 65.0, 0.5), -90.0, 0.0, (3, 66, 0), None)
        with self.assertRaises(Uncertain):  # le bloc visé n'est pas sur le rayon
            inspect_outcome((3, 66, 0), (0.5, 65.0, 0.5), -90.0, 0.0, (0, 70, 9), STONE)


class RefusalTests(unittest.TestCase):
    def refused(self, backend, engine, target):
        before = backend.reading
        result = inspect(engine, target)
        self.assertEqual(result["status"], "refused", result)
        self.assertEqual(backend.reading, before)  # aucune rotation : refus avant toute entrée
        self.assertIsNone(engine.pending)
        self.assertNotIn("inspect", result)
        return result

    def test_cell_outside_the_zone(self):
        backend, engine = world()
        self.refused(backend, engine, (100, 90, 100))

    def test_cell_beyond_the_range_of_f3(self):
        backend, engine = world()
        config = replace(CONFIG, zone=replace(CONFIG.zone, radius=200, high=(300, 300, 300)))
        engine = Engine(config, backend)
        result = self.refused(backend, engine, (125, 66, 100))
        self.assertIn("20", result["reason"])

    def test_feet_and_head_cells(self):
        backend, engine = world()
        for target in ((100, 65, 100), (100, 66, 100)):
            with self.subTest(target=target):
                self.refused(backend, engine, target)

    def test_menu_is_not_a_game_view(self):
        backend, engine = world()
        backend.reading = replace(backend.reading, screen="coffre")
        backend.open_chest = CONFIG.chests[0]
        result = engine.propose("inspect_block", {"target": [103, 66, 100]}, engine.observe(), internal=True)
        self.assertEqual(result["status"], "refused", result)

    def test_unreadable_position_or_angles(self):
        for field in ("position", "yaw", "pitch"):
            with self.subTest(field=field):
                backend, engine = world()
                backend.reading = replace(backend.reading, **{field: None})
                state = Observation("sim", 1, backend.reading, time.monotonic())
                with self.assertRaises(Uncertain):
                    plan_observed(CONFIG, state, "inspect_block", {"target": [103, 66, 100]})

    def test_stopped(self):
        backend = make_simulation(CONFIG, "normal", stop_requested=lambda: True)
        engine = Engine(CONFIG, backend)
        result = engine.propose("inspect_block", {"target": [103, 66, 100]}, Observation(
            "x", 1, backend.reading, time.monotonic()), internal=True)
        self.assertEqual(result["status"], "refused", result)

    def test_unusable_reading_is_a_refusal_with_nothing_pending(self):
        class Unreadable(type(make_simulation(CONFIG))):
            def _inspect(self, target):
                raise InspectRefused("unreadable", "Lecture réduite impossible.")

        backend = Unreadable(CONFIG, "normal", lambda: False)
        engine = Engine(CONFIG, backend)
        result = inspect(engine, (103, 66, 100))
        self.assertEqual(result["status"], "refused", result)
        self.assertIsNone(engine.pending)
        self.assertNotIn("inspect", result)


if __name__ == "__main__":
    unittest.main()
