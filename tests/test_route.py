"""DP2 du déplacement : itinéraire sur la carte du terrain (A*, prochain tronçon), **en simulation**."""

import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from minecraftia.goals import Outcome, run_goal
from minecraftia.interactions import near
from minecraftia.route import next_column, next_move, visible
from minecraftia.screen_walk import swept_columns
from minecraftia.state import Uncertain
from minecraftia.terrain import EMPTY, SOLID, TerrainMap
from test_approach import GOAL, WalkingEnv
from test_goals import CHEST, IRON

FEET = 65


def flat(x_range, z_range, *, walls=(), holes=()):
    terrain = TerrainMap()
    for x in x_range:
        for z in z_range:
            wall, hole = (x, z) in walls, (x, z) in holes
            terrain.observe((x, FEET - 1, z), EMPTY if hole else SOLID, None, 0.0, "probe")
            terrain.observe((x, FEET, z), SOLID if wall else EMPTY, None, 0.0, "probe")
            terrain.observe((x, FEET + 1, z), EMPTY, None, 0.0, "probe")
    return terrain


def clear(terrain, start, column):
    end = (column[0] + 0.5, column[1] + 0.5)
    return all(terrain.classify((cx, FEET, cz)) in ("walkable", "unknown") for cx, cz in swept_columns(start, end))


class RouteTests(unittest.TestCase):
    BLOCK = (110, FEET, 100)

    def test_open_ground_goes_straight_within_reach(self):
        start = (100.5, FEET, 100.5)
        column = next_column(flat(range(95, 116), range(95, 106)), start, self.BLOCK)
        self.assertTrue(near(SimpleNamespace(position=(column[0] + 0.5, FEET, column[1] + 0.5)), self.BLOCK))
        self.assertEqual(column[1], 100)

    def test_a_known_wall_is_walked_around(self):
        walls = {(105, z) for z in range(96, 104)}
        terrain = flat(range(95, 116), range(93, 108), walls=walls)
        start = (100.5, FEET, 100.5)
        column = next_column(terrain, start, self.BLOCK)
        self.assertTrue(clear(terrain, start, column))
        self.assertTrue(column[1] <= 95 or column[1] >= 104, column)  # vers un bout du mur

    def test_a_known_hole_is_walked_around(self):
        holes = {(x, z) for x in range(103, 107) for z in range(98, 103)}
        terrain = flat(range(95, 116), range(93, 108), holes=holes)
        start = (100.5, FEET, 100.5)
        column = next_column(terrain, start, self.BLOCK)
        self.assertTrue(clear(terrain, start, column))
        self.assertNotIn(column, holes)

    def test_unknown_ground_is_allowed(self):
        column = next_column(TerrainMap(), (100.5, FEET, 100.5), self.BLOCK)
        self.assertEqual(column[1], 100)

    def test_an_enclosed_station_has_no_route(self):
        ring = {(x, z) for x in range(106, 115) for z in range(95, 106)} - {(110, 100)}
        terrain = flat(range(95, 116), range(93, 108), walls=ring)
        with self.assertRaises(Uncertain) as raised:
            next_column(terrain, (100.5, FEET, 100.5), self.BLOCK, radius=12)
        self.assertIn("no_route", str(raised.exception))

    def test_the_zone_limits_the_route(self):
        walls = {(105, z) for z in range(96, 104)}
        terrain = flat(range(95, 116), range(93, 108), walls=walls)
        with self.assertRaises(Uncertain):
            next_column(terrain, (100.5, FEET, 100.5), self.BLOCK,
                        contains=lambda point: 97 <= point[2] <= 103)

    def test_corners_are_not_cut(self):
        walls = {(101, 101), (102, 100)}
        terrain = flat(range(95, 116), range(93, 108), walls=walls)
        start = (101.5, FEET, 100.5)
        column = next_column(terrain, start, self.BLOCK)
        self.assertTrue(clear(terrain, start, column))

    def test_a_height_off_any_floor_is_refused(self):
        with self.assertRaises(Uncertain):
            next_column(TerrainMap(), (100.5, FEET + 0.8, 100.5), self.BLOCK)  # saut en cours

    def test_a_start_on_a_bed_walks_without_steps(self):
        terrain = flat(range(95, 112), range(95, 106))
        move = next_move(terrain, (100.5, FEET + 0.5625, 100.5), self.BLOCK)
        self.assertEqual(move[0], "walk_segment")


class VisibilityTests(unittest.TestCase):
    BLOCK = (110, FEET, 100)

    def test_a_known_wall_hides_the_station(self):
        terrain = flat(range(100, 116), range(95, 106), walls={(108, 100), (108, 99), (108, 101)})
        self.assertFalse(visible(terrain, (106.5, FEET, 100.5), self.BLOCK))
        self.assertTrue(visible(terrain, (110.5, FEET, 103.5), self.BLOCK))
        self.assertTrue(visible(TerrainMap(), (106.5, FEET, 100.5), self.BLOCK))  # inconnu : ne cache rien

    def test_the_route_ends_where_the_station_is_visible(self):
        walls = {(108, z) for z in range(97, 104)}
        terrain = flat(range(100, 116), range(92, 109), walls=walls)
        position = (106.5, FEET, 100.5)  # à portée, mais derrière le mur
        for _ in range(6):
            if near(SimpleNamespace(position=position), self.BLOCK) and visible(terrain, position, self.BLOCK):
                break
            column = next_column(terrain, position, self.BLOCK)
            self.assertTrue(clear(terrain, position, column))
            position = (column[0] + 0.5, FEET, column[1] + 0.5)
        self.assertTrue(visible(terrain, position, self.BLOCK), position)
        self.assertTrue(near(SimpleNamespace(position=position), self.BLOCK))


class MapEnv(WalkingEnv):
    """``WalkingEnv`` avec une carte : un mur réel arrête le tronçon et s'inscrit dans la carte."""

    def __init__(self, *args, walls=(), **kw):
        super().__init__(*args, **kw)
        self.terrain, self.walls = TerrainMap(), set(walls)

    def do_walk_segment(self, args):
        if self.stop_after is not None:
            return super().do_walk_segment(args)
        x, y, z = self.position
        ex, ez = args["to"][0] + 0.5, args["to"][1] + 0.5
        length = math.hypot(ex - x, ez - z)
        steps = max(1, int(length / 0.05))
        for i in range(1, steps + 1):
            px, pz = x + (ex - x) * i / steps, z + (ez - z) * i / steps
            cell = (math.floor(px + 0.3 * (ex - x) / length), math.floor(pz + 0.3 * (ez - z) / length))
            if cell in self.walls:
                self.terrain.observe((cell[0], round(y), cell[1]), SOLID, None, 0.0, "probe")
                return self.done()
            self.position = (px, y, pz)
        return self.done()


class GoalRouteTests(unittest.TestCase):
    def test_an_unknown_wall_is_learnt_then_walked_around(self):
        cx, cy, cz = CHEST
        walls = {(cx - 5, z) for z in range(cz - 3, cz + 4)}
        env = MapEnv(chest=[(IRON, 5)], start=(cx - 9.5, float(cy), cz + 0.5), walls=walls)
        report = run_goal(env, GOAL)
        names = [name for name, _ in env.log]
        self.assertIn("open", names, report)
        self.assertGreaterEqual(names.count("walk_segment"), 2)
        self.assertTrue(near(SimpleNamespace(position=env.position), CHEST))

    def test_a_station_in_reach_but_hidden_by_a_known_wall_is_approached(self):
        cx, cy, cz = CHEST
        env = MapEnv(chest=[(IRON, 5)], start=(cx - 2.5, float(cy), cz + 0.5))
        for z in range(cz - 3, cz + 4):
            for y in (cy, cy + 1):
                env.terrain.observe((cx - 1, y, z), SOLID, None, 0.0, "probe")
        run_goal(env, GOAL)
        self.assertEqual(env.log[0][0], "walk_segment")

    def test_an_obstructed_aim_teaches_the_wall_then_the_station_is_approached(self):
        cx, cy, cz = CHEST
        env = MapEnv(chest=[(IRON, 5)], start=(cx - 2.5, float(cy), cz + 0.5))
        hidden = {(cx - 1, cz)}

        def do_target(args):  # mur inconnu : la visée bute sur lui, le backend l'inscrit sur la carte
            x, _, z = env.position
            if math.floor(z) == cz and math.floor(x) < cx - 1:
                for wx, wz in hidden:
                    env.terrain.observe((wx, cy + 1, wz), SOLID, None, 0.0, "probe")
                return Outcome("refused", "Un autre bloc est visé.", "target_obstructed")
            return WalkingEnv.do_target(env, args)
        env.do_target = do_target
        report = run_goal(env, GOAL)
        names = [name for name, _ in env.log]
        self.assertEqual(names[:3], ["target", "walk_segment", "target"], report)
        self.assertIn("open", names)

    def test_two_segments_without_progress_stop_the_goal(self):
        cx, cy, cz = CHEST
        env = MapEnv(chest=[(IRON, 5)], start=(cx - 9.5, float(cy), cz + 0.5), stop_after=0.05)
        report = run_goal(env, GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "path_blocked"))
        self.assertEqual(env.counts["walk_segment"], 2)


if __name__ == "__main__":
    unittest.main()
