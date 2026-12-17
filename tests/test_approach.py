"""N3 du déplacement : approche d'une station hors de portée par tronçons ``walk_segment``, **en simulation**."""

import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from minecraftia.approach import approach_column
from minecraftia.goals import Outcome, run_goal
from minecraftia.interactions import near
from minecraftia.state import Uncertain
from test_goals import CHEST, COAL, HOPPER, IRON, RAW, SimEnv


class ColumnTests(unittest.TestCase):
    def test_the_final_column_is_within_reach_and_not_the_station(self):
        block = (110, 65, 100)
        for start in ((100.5, 65.0, 100.5), (100.5, 65.0, 108.5), (104.2, 65.0, 97.7), (116.5, 65.0, 103.5)):
            with self.subTest(start=start):
                column = approach_column(start, block)
                centre = (column[0] + 0.5, start[1], column[1] + 0.5)
                self.assertTrue(near(SimpleNamespace(position=centre), block))
                self.assertNotEqual(column, (block[0], block[2]))
                self.assertGreater(math.dist(start, centre), 0.4)

    def test_far_stations_get_an_intermediate_column(self):
        column = approach_column((100.5, 65.0, 100.5), (130, 65, 100))
        self.assertLessEqual(math.hypot(column[0] + 0.5 - 100.5, column[1] + 0.5 - 100.5), 12.0)
        self.assertGreater(column[0], 108)

    def test_already_within_reach(self):
        with self.assertRaises(Uncertain):
            approach_column((104.5, 65.0, 100.5), (106, 65, 100))


class WalkingEnv(SimEnv):
    """``SimEnv`` avec position mobile et ``walk_segment`` : arrivée, ou arrêt après ``stop_after`` blocs."""

    def __init__(self, *args, start=(90.5, 65.0, 100.5), stop_after=None, offered=True, **kw):
        super().__init__(*args, **kw)
        self.position, self.stop_after, self.offered = start, stop_after, offered

    def walk_offered(self):
        return self.offered

    def observe(self):
        observation = super().observe()
        observation.reading.position = self.position
        return observation

    def do_walk_segment(self, args):
        x, y, z = self.position
        ex, ez = args["to"][0] + 0.5, args["to"][1] + 0.5
        length = math.hypot(ex - x, ez - z)
        travel = length if self.stop_after is None else min(length, self.stop_after)
        self.position = (x + (ex - x) / length * travel, y, z + (ez - z) / length * travel)
        return self.done()

    def do_target(self, args):
        if not near(SimpleNamespace(position=self.position), tuple(args["target"])):
            return self.refuse("Bloc hors de portée.")
        return super().do_target(args)


GOAL = {"kind": "craft", "item": HOPPER, "quantity": 1, "source": list(CHEST)}


class ApproachTests(unittest.TestCase):
    def test_walks_to_the_source_chest_then_targets_and_opens(self):
        env = WalkingEnv(chest=[(IRON, 5)])
        report = run_goal(env, GOAL)
        names = [name for name, _ in env.log]
        self.assertEqual(names[:3], ["walk_segment", "target", "open"], report)
        self.assertTrue(near(SimpleNamespace(position=env.position), CHEST))

    def test_far_stations_take_several_segments(self):
        env = WalkingEnv(start=(80.5, 65.0, 100.5), chest=[(IRON, 5)])
        run_goal(env, GOAL)
        names = [name for name, _ in env.log]
        self.assertEqual(names[:3], ["walk_segment", "walk_segment", "target"])

    def test_an_obstacle_without_progress_blocks_the_goal(self):
        env = WalkingEnv(chest=[(IRON, 5)], stop_after=0.1)
        report = run_goal(env, GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "path_blocked"))
        self.assertNotIn("target", [name for name, _ in env.log])

    def test_partial_progress_retries_from_the_new_position(self):
        env = WalkingEnv(chest=[(IRON, 5)], stop_after=4.0)
        run_goal(env, GOAL)
        names = [name for name, _ in env.log]
        self.assertEqual(names[:3], ["walk_segment", "walk_segment", "target"])

    def test_a_refused_segment_is_not_in_position(self):
        refusal = Outcome("refused", "hole_on_path: trou connu", "precondition")
        env = WalkingEnv(chest=[(IRON, 5)], fail={("walk_segment", 1): refusal})
        report = run_goal(env, GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "not_in_position"))
        self.assertEqual(report.evidence.get("needed"), "walk_segment")

    def test_an_uncertain_segment_stops_without_retry(self):
        env = WalkingEnv(chest=[(IRON, 5)], fail={("walk_segment", 1): Outcome("uncertain", "chute", "")})
        report = run_goal(env, GOAL)
        self.assertEqual((report.status, report.reason), ("uncertain", "effect_unverified"))
        self.assertEqual(env.counts["walk_segment"], 1)

    def test_without_walk_segment_the_old_navigate_step_is_kept(self):
        env = WalkingEnv(chest=[(IRON, 5)], offered=False)
        run_goal(env, GOAL)
        self.assertEqual(env.log[0][0], "navigate")

    def test_a_smelt_goal_also_approaches_the_furnace(self):
        env = WalkingEnv(chest=[(RAW, 8), (COAL, 5)], start=(92.5, 65.0, 100.5))
        run_goal(env, {"kind": "smelt", "item": RAW, "quantity": 8, "source": list(CHEST), "destination": "player"})
        self.assertEqual(env.log[0][0], "walk_segment")
        self.assertIn("open", [name for name, _ in env.log])
        self.assertNotIn("navigate", [name for name, _ in env.log])


if __name__ == "__main__":
    unittest.main()
