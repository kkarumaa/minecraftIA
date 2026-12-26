"""``move_to`` au-dessus du vrai ``Engine``, de ``ScreenGoalEnv`` et de la nage de ``runtime.screen_swim`` (tâche A4),
**en simulation** : eau de ``water_sim``, bureau et horloge simulés. La marche n'est pas simulée ici : le joueur part de
l'eau. Lecture de l'eau par ``scan_area`` avec ``water``."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import ScreenControl
from runtime.screen_goals import ScreenGoalEnv

import test_screen_swim as swim
from minecraftia.engine import plan_scan_area
from minecraftia.move_run import MoveGoal, MoveRun
from minecraftia.navigation import Action
from minecraftia.screen_aim import AimLimits
from minecraftia.screen_target import aim_angles
from minecraftia.state import Uncertain


class RealSwimTests(swim.SwimCase):
    start = swim.EngineTests.start

    def move(self, seconds):
        self.began = self.clock()
        return MoveRun(MoveGoal((100, 65, 100), seconds), ScreenGoalEnv(self.engine, self.control)).run()

    def test_a_player_in_the_water_is_brought_to_the_bank_asked_for(self):
        self.start(swim.AFLOAT)
        found = self.move(180)
        self.assertEqual((found.status, found.reason), ("succeeded", "arrived"), found.evidence)
        self.assertEqual((found.evidence["in_water"], found.evidence["modes"]), (False, ["swim"]))
        self.assertTrue(self.world.on_ground)
        self.released()

    def test_without_a_bank_the_head_stays_out_for_all_the_time_left(self):
        self.start(swim.AFLOAT)
        self.only_banks()
        found = self.move(60)
        self.assertEqual((found.status, found.reason, found.evidence["in_water"]), ("blocked", "exit_failed", True),
                         found.evidence)
        self.assertGreater(self.clock() - self.began, 110.0)  # 60 s du but, puis ``MIN_RESCUE``
        self.assertEqual((self.world.health, self.pressed("forward")), (20, []))
        self.released()


class WaterScanTests(unittest.TestCase):
    CELLS = ((101, 64, 100), (104, 64, 101))

    def test_the_engine_accepts_chosen_cells_only(self):
        reading = SimpleNamespace(screen="jeu", position=swim.ASHORE, yaw=0.0, pitch=0.0)
        action = plan_scan_area(swim.CONFIG, reading, {"targets": [list(cell) for cell in self.CELLS], "water": True})
        self.assertEqual((action.kind, action.target), ("water", self.CELLS))
        self.assertEqual(plan_scan_area(swim.CONFIG, reading, {"targets": [[101, 64, 100]]}).kind, "cells")
        with self.assertRaises(Uncertain):
            plan_scan_area(swim.CONFIG, reading, {"water": True})

    def test_each_cell_gets_a_complete_reading_of_the_fluid_line(self):
        looks, fluids = [], []

        def unreadable():
            raise Uncertain("sonde")

        def look_by(*, to, limits):
            looks.append(to)
            self.assertLessEqual(limits.tolerance, 0.2)  # un regard lointain sortirait par le côté de la case
            return SimpleNamespace(status="aligned")
        control = SimpleNamespace(
            scans=0, last_scan=None, aim_limits=AimLimits(),
            _tracker=SimpleNamespace(read=unreadable, layout=None), look_by=look_by,
            _internal_request=lambda action: None, _journal=lambda *entry: None,
            _scan_fluid=lambda state, number: fluids.append(number))
        before = SimpleNamespace(reading=SimpleNamespace(position=swim.ASHORE, yaw=0.0))
        ScreenControl._scan_area(control, Action("scan_area", target=self.CELLS, kind="water"), before)
        self.assertEqual(looks, [aim_angles(swim.ASHORE, cell, 0.0) for cell in self.CELLS])
        self.assertEqual((fluids, control.last_scan["status"]), ([1, 1], "done"))


if __name__ == "__main__":
    unittest.main()
