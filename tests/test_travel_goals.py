"""Les buts existants traversent l'eau par le même calcul (BUT-04, BUT-07) **en simulation** : ``find``, ``harvest``,
``collect_drops``, ``place_blocks`` et l'approche d'une station (``craft``, ``smelt``). Sans lecture des fluides, aucun
pas de nage."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from minecraftia.collect_drops import CollectDropsGoal, CollectSettings
from minecraftia.collect_run import CollectRun
from minecraftia.explore import column_of, parse_find_goal
from minecraftia.goals import FindRun, GoalRun
from minecraftia.harvest import HarvestGoal
from minecraftia.interactions import near
from minecraftia.place_plan import PlaceBlocksGoal, PlacePlanRun
from minecraftia.tree_run import TreeRun
from test_harvest_run import LOG, HarvestEnv
from travel_sim import STONE, ZONE, RiverEnv, WaterActs, river

COBBLE = "minecraft:cobblestone"
RIVER = river(103, 105)
WET = {"enter_water", "swim_segment", "leave_water", "stay_afloat"}
TRUNK = [(108, y, 100) for y in range(65, 69)]


class RiverHarvest(WaterActs, HarvestEnv):
    def __init__(self):
        super().__init__(blocks={block: LOG for block in TRUNK})
        self.flood(RIVER, box=(90, 114, 90, 114))


class CrossingGoalTests(unittest.TestCase):
    def crossed(self, env):
        self.assertEqual((env.names().count("enter_water"), env.names().count("leave_water")), (1, 1), env.log)
        self.assertGreater(env.position[0], 106.0)

    def test_collect_drops(self):
        at = (108, 65, 100)
        env = RiverEnv(RIVER, drops=[(at, COBBLE, 1, 0.0)])
        report = CollectRun(CollectDropsGoal(at, COBBLE, 1), env, settings=CollectSettings(search_moves=0)).run()
        self.assertEqual((report.status, report.reason), ("succeeded", "drops_collected"), report.evidence)
        self.assertEqual(report.evidence["travel"], {"in_water": False, "in_boat": False, "modes": ["walk", "swim"],
                                                     "boat_left": None})
        self.crossed(env)

    def test_an_ordinary_harvest_reaches_a_tree_across_a_river(self):
        env = RiverHarvest()
        goal = HarvestGoal(at=TRUNK[0], block=LOG, shape="tree", collect=False, tool=False)
        report = TreeRun(goal, env, settings=CollectSettings(search_moves=0)).run()
        self.assertEqual((report.status, report.reason), ("succeeded", "harvested"), report.evidence)
        self.assertEqual({tuple(block) for block in report.evidence["broken"]}, set(TRUNK))
        self.crossed(env)

    def test_the_approach_of_a_station(self):
        block = (110, 65, 100)
        env = RiverEnv(RIVER)
        env.terrain.placed(block, STONE, 2.0)
        run = GoalRun(SimpleNamespace(), env)
        for _ in range(20):
            reading = env.observe().reading
            if not run.trip.step():
                if near(reading, block):
                    break
                run._approach(reading, block, "chest")
        self.assertTrue(near(env.observe().reading, block), env.log)
        self.crossed(env)

    def test_place_blocks(self):
        goal = PlaceBlocksGoal((((110, 65, 100), COBBLE),))
        env = RiverEnv(RIVER)
        report = PlacePlanRun(goal, env).run()
        self.assertEqual(report.status, "succeeded", report.evidence)
        self.assertEqual(env.names()[-1], "place_block")
        self.crossed(env)

    def test_find_explores_across_the_water(self):
        env = RiverEnv(RIVER)
        run = FindRun(parse_find_goal({"kind": "find", "resource": "tree"}, SimpleNamespace(zone=ZONE)), env)
        run._start()
        run.phase, run.target = "explore", ((110, 100), 65)
        for _ in range(20):
            if column_of(env.position) == (110, 100):
                break
            if not run.trip.step():
                run._explore()
        self.assertEqual(column_of(env.position), (110, 100), env.log)
        self.crossed(env)


class NoFluidGoalTests(unittest.TestCase):
    """BUT-07 : backend sans lecture des fluides, comportement d'avant : l'eau reste un trou, rien n'est ajouté."""

    def test_a_tree_across_the_water_stays_out_of_reach(self):
        env = RiverHarvest()
        env.fluids = None
        goal = HarvestGoal(at=TRUNK[0], block=LOG, shape="tree", collect=False, tool=False)
        report = TreeRun(goal, env, settings=CollectSettings(search_moves=0)).run()
        self.assertEqual((report.status, report.reason), ("blocked", "nothing_broken"), report.evidence)
        self.assertFalse(WET & set(env.names()))
        self.assertNotIn("travel", report.evidence)

    def test_place_blocks_never_moves(self):
        env = RiverEnv(RIVER)
        env.fluids = None
        PlacePlanRun(PlaceBlocksGoal((((110, 65, 100), COBBLE),)), env).run()
        self.assertEqual(env.names(), ["hold_item", "place_block"])


if __name__ == "__main__":
    unittest.main()
