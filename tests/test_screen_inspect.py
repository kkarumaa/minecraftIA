"""``runtime/screen_inspect`` (B7) : rotation puis lecture réduite, avec ``look_to`` et ``track`` injectés. Simulation
seulement : aucune entrée réelle."""

import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from runtime.screen_control import INTERNAL_QUALIFIED, INVENTORY_NEUTRAL, SESSION_QUALIFICATION
from runtime.screen_inspect import InspectRefused, check_inspect, inspect_block

from minecraftia.engine import Observation
from minecraftia.screen_observation import Field, Quality, Source
from minecraftia.screen_target import aim_angles
from minecraftia.state import Reading, Uncertain

STONE = "minecraft:stone"
POSITION = (100.5, 65.0, 100.5)
TARGET = (103, 66, 100)
YAW, PITCH = aim_angles(POSITION, TARGET, 0.0)


def valid(value):
    return Field.valid(value, Source.SCREEN, 1.0, 0.0, "test")


def unknown():
    return Field.unknown(Quality.UNREADABLE, 0.0, "test")


def reading(*, position=POSITION, yaw=YAW, pitch=PITCH, hit=TARGET, block=STONE):
    return SimpleNamespace(position=valid(position) if position else unknown(), yaw=valid(yaw), pitch=valid(pitch),
                           target_block=valid(hit) if hit else unknown(),
                           target_id=valid(block) if block else unknown())


BEFORE = Observation("s", 1, Reading(POSITION, 0.0, 0.0, "minecraft:overworld", "jour", "jeu", True, True, None, 6000),
                     time.monotonic())


class Run:
    def __init__(self, read=None, status="aligned", fail=None):
        self.read, self.status, self.fail, self.looks, self.log = read or reading(), status, fail, [], []

    def look(self, yaw, pitch):
        self.looks.append((yaw, pitch))
        if self.fail:
            raise self.fail
        return SimpleNamespace(status=self.status, reason="test", impulses=1)

    def track(self):
        if isinstance(self.read, Exception):
            raise self.read
        return self.read

    def __call__(self, **extra):
        return inspect_block(TARGET, BEFORE, look_to=self.look, track=self.track,
                             journal=lambda code, detail: self.log.append(code), **extra)


class OutcomeTests(unittest.TestCase):
    def test_one_rotation_toward_the_center_then_a_read(self):
        run = Run()
        found = run()
        self.assertEqual(run.looks, [(YAW, PITCH)])
        self.assertEqual(found, {"status": "solid", "target": list(TARGET), "block": STONE, "seen": list(TARGET),
                                 "seen_block": STONE})

    def test_farther_block_is_empty_and_nearer_block_is_occluded(self):
        far = Run(reading(hit=(109, 66, 100)))()
        self.assertEqual((far["status"], far["seen"], far["block"]), ("empty", [109, 66, 100], None))
        near = Run(reading(hit=(101, 66, 100)))()
        self.assertEqual((near["status"], near["seen"], near["seen_block"]), ("occluded", [101, 66, 100], STONE))


class RefusalTests(unittest.TestCase):
    def refused(self, run, code):
        with self.assertRaises(InspectRefused) as caught:
            run()
        self.assertEqual(caught.exception.code, code)

    def test_reduced_debug_info_and_unreadable_start(self):
        with self.assertRaises(InspectRefused) as caught:
            check_inspect(BEFORE, reduced_debug=True)
        self.assertEqual(caught.exception.code, "reduced_debug_info")
        blind = Observation("s", 1, Reading(None, None, None, "minecraft:overworld", "jour", "jeu", True, True, None,
                                            6000), time.monotonic())
        with self.assertRaises(InspectRefused):
            check_inspect(blind)

    def test_rotation_not_proven(self):
        self.refused(Run(status="unverified"), "look_unverified")
        self.refused(Run(status="unaligned"), "look_unaligned")
        self.refused(Run(status="refused"), "look_test")

    def test_unusable_reads(self):
        self.refused(Run(reading(position=None)), "unreadable")
        self.refused(Run(Uncertain("illisible")), "unreadable")
        self.refused(Run(reading(hit=None, block=None)), "target_unreadable")
        self.refused(Run(reading(block=None)), "inconclusive")  # case visée sans identifiant lu

    def test_moved_or_misaligned(self):
        self.refused(Run(reading(position=(101.5, 65.0, 100.5))), "moved")
        self.refused(Run(reading(yaw=YAW + 3.0)), "look_unaligned")
        self.refused(Run(reading(pitch=PITCH - 3.0)), "look_unaligned")

    def test_ray_missing_the_cell_is_inconclusive(self):
        self.refused(Run(reading(hit=(103, 90, 100))), "inconclusive")

    def test_interrupted_input_is_not_swallowed(self):
        run = Run(fail=KeyboardInterrupt())
        with self.assertRaises(KeyboardInterrupt):
            run()


class HookTests(unittest.TestCase):
    def test_screen_control_registration(self):
        self.assertIn("inspect_block", INTERNAL_QUALIFIED)
        self.assertIn("inspect_block", INVENTORY_NEUTRAL)
        self.assertTrue(SESSION_QUALIFICATION["inspect_block"].startswith("simulation seulement"))


class TerrainRecordTests(unittest.TestCase):
    """Le bloc prouvé par ``inspect_block`` entre dans la carte du terrain (10.103 étape 8 : appui de forme partielle
    connu de la pose suivante) ; une issue non prouvée n'y écrit rien."""

    def run_inspect(self, found):
        from unittest import mock

        import runtime.screen_control as module

        from minecraftia.terrain import TerrainMap
        stub = SimpleNamespace(terrain=TerrainMap(), last_inspect_report=None, _inspect_request=lambda *a: None,
                               _journal=lambda *a, **k: None, look_by=None, _place_track=None)
        action = SimpleNamespace(target=TARGET)
        with mock.patch.object(module, "inspect_block", lambda *a, **k: found):
            module.ScreenControl._inspect_block(stub, action, BEFORE)
        return stub.terrain

    def test_a_solid_cell_with_its_id_is_recorded(self):
        found = {"target": list(TARGET), "block": "minecraft:oak_trapdoor", "seen": list(TARGET),
                 "seen_block": "minecraft:oak_trapdoor", "status": "solid"}
        cell = self.run_inspect(found).get(TARGET)
        self.assertEqual((cell.state, cell.block, cell.source), ("solid", "minecraft:oak_trapdoor", "probe"))

    def test_occluded_or_empty_outcomes_record_nothing(self):
        for found in ({"target": list(TARGET), "block": None, "seen": [103, 66, 99], "seen_block": STONE,
                       "status": "occluded"},
                      {"target": list(TARGET), "block": None, "seen": None, "seen_block": None, "status": "empty"}):
            self.assertIsNone(self.run_inspect(found).get(TARGET))


if __name__ == "__main__":
    unittest.main()
