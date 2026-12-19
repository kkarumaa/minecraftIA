"""Récolte ``tree`` (docs/monde-recolter.md, « Arbres ») **en simulation** : le regard est un vrai rayon lancé dans un
monde de blocs (feuilles, troncs 2 × 2, branches), la portée et la sûreté sont celles du moteur. Aucune fenêtre."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from minecraftia.block_break import parse_breaking
from minecraftia.block_place import ray_hit
from minecraftia.collect_drops import CollectSettings
from minecraftia.goals import Outcome
from minecraftia.harvest import HarvestGoal, eye_distance, parse_harvest_goal, unsafe
from minecraftia.harvest_run import announce_harvest, runner
from minecraftia.screen_target import aim_angles, eye_position
from minecraftia.state import Uncertain
from minecraftia.tree_run import TreeRun, is_soft
from test_harvest_run import LEAVES, LOG, REACH, ZONE, HarvestEnv

BASE = (104, 65, 100)
STONE = "minecraft:stone"


def logs(*blocks):
    return {block: LOG for block in blocks}


def trunk(height, width=1):
    x, y, z = BASE
    return logs(*((x + dx, y + dy, z + dz) for dy in range(height) for dx in range(width) for dz in range(width)))


def crown(tree, *, low, radius=2):
    """Feuilles à ``radius`` au plus (côté) autour des bûches, à partir de la hauteur ``low``."""
    leaves = {}
    for x, y, z in tree:
        for dx in range(-radius, radius + 1):
            for dz in range(-radius, radius + 1):
                for dy in (0, 1):
                    if y + dy >= low:
                        leaves[(x + dx, y + dy, z + dz)] = LEAVES
    return {**leaves, **tree}


class TreeEnv(HarvestEnv):
    def __init__(self, blocks, *, leaves=True, **options):
        super().__init__(blocks=blocks, terrain_blocks={}, **options)
        for block in blocks:  # l'arbre n'est pas connu d'avance
            self.terrain.cells.pop(block, None)
        allowed = [LOG, LEAVES] if leaves else [LOG]
        self.breaking = parse_breaking({"breaking": {"blocks": allowed, "require_drop": False}}, ZONE, ())
        self.unsafe_breaks = []

    def propose(self, name, args):
        if name == "walk_segment":  # une marche n'entre jamais dans un bloc
            x, z = args["to"]
            if any((x, y, z) in self.blocks for y in (65, 66)):
                self.log.append((name, args))
                return Outcome("refused", "path_blocked : obstacle.", "precondition")
        return super().propose(name, args)

    def look(self):
        eye, best = eye_position(self.position), None
        for block in (*self.blocks, *((x, 64, z) for x in range(95, 111) for z in range(95, 107))):
            found = ray_hit(eye, self.yaw, self.pitch, block)
            if found is not None:
                distance = sum((a - b) ** 2 for a, b in zip(found[1], eye, strict=True))
                if best is None or distance < best[0]:
                    best = (distance, block)
        return None if best is None or best[0] > 400 else best[1]

    def aim(self, block, args):
        self.log.append(("target", args))
        if eye_distance(self.position, block) > REACH:
            return Outcome("refused", "out_of_reach : bloc hors de portée.", "precondition")
        self.yaw, self.pitch = aim_angles(self.position, block, self.yaw)
        self.target = self.look()
        if self.target == block:
            return Outcome("confirmed")
        return Outcome("refused", "target_obstructed : Un autre bloc est visé.", "precondition")

    def target_identity(self):
        if self.target is None:
            return None
        name = self.blocks.get(self.target, STONE)
        self.terrain.observe(self.target, "solid", name, self.clock, "probe")
        return self.target, name

    def break_block(self, block, args):
        if unsafe(block, self.position) is not None:
            self.unsafe_breaks.append(block)
        outcome = super().break_block(block, args)
        if outcome.status == "confirmed":
            if args["block"] == LEAVES:
                self.drops.pop()
            self.target = self.look()
        return outcome


class TreeTests(unittest.TestCase):
    def harvest(self, blocks, env=None, **goal):
        self.env = env or TreeEnv(blocks, tools=1)
        goal = HarvestGoal(BASE, LOG, "tree", goal.pop("max_blocks", 64), **goal)
        run = runner(goal)(goal, self.env, settings=CollectSettings(search_moves=0))
        self.assertIsInstance(run, TreeRun)
        report = run.run()
        self.assertEqual(self.env.unsafe_breaks, [])
        return report

    def left(self):
        return sorted(block for block, name in self.env.blocks.items() if name == LOG)

    def test_a_straight_tree_under_its_leaves(self):
        report = self.harvest(crown(trunk(5), low=68))
        self.assertEqual(report.status, "succeeded", report.evidence)
        self.assertEqual(self.left(), [])

    def test_an_acacia_whose_logs_touch_by_edges_and_corners(self):
        x, y, z = BASE
        tree = logs(BASE, (x, y + 1, z), (x - 1, y + 2, z), (x - 2, y + 3, z), (x + 1, y + 2, z + 1),
                    (x + 2, y + 3, z + 2))
        report = self.harvest(tree)
        self.assertEqual((report.status, self.left()), ("succeeded", []), report.evidence)

    def test_a_two_by_two_trunk_is_cut_by_walking_around_it(self):
        report = self.harvest(trunk(5, 2))
        self.assertEqual((report.status, self.left()), ("succeeded", []), report.evidence)
        self.assertTrue(any(stand["reached"] for stand in report.evidence["tree"]["stands"]))

    def test_a_branched_oak_under_leaves(self):
        x, y, z = BASE
        tree = {**trunk(5), **logs((x + 1, y + 3, z), (x + 2, y + 4, z), (x, y + 3, z - 1), (x, y + 4, z - 2))}
        report = self.harvest(crown(tree, low=68, radius=1))
        self.assertEqual((report.status, self.left()), ("succeeded", []), report.evidence)
        self.assertTrue(report.evidence["tree"]["obstacles_cut"])
        self.assertEqual(report.evidence["learning"]["reason"], "obstacles_cut")

    def test_leaves_stay_intact_without_the_permission(self):
        blocks = crown(trunk(5), low=68)
        report = self.harvest(blocks, TreeEnv(blocks, leaves=False, tools=1))
        self.assertEqual(report.evidence["tree"]["obstacles_cut"], [])
        self.assertFalse([b for b in self.env.broken if blocks.get(b) == LEAVES])

    def test_logs_too_high_stay_and_are_reported(self):
        report = self.harvest(trunk(10))
        self.assertEqual(report.status, "succeeded", report.evidence)
        self.assertEqual(len(report.evidence["broken"]), 6)
        self.assertIn([104, 71, 100], report.evidence["tree"]["too_high"])

    def test_the_limits_of_blocks_and_stop_hold(self):
        report = self.harvest(trunk(5, 2), max_blocks=3)
        self.assertEqual((len(self.env.broken), report.evidence["series_ended"]), (3, "max_blocks"))
        blocks = trunk(5, 2)
        report = self.harvest(blocks, TreeEnv(blocks, tools=1, stop_after_breaks=2))
        self.assertEqual((report.status, report.reason, len(self.env.broken)), ("blocked", "stopped", 2))

    def test_an_uncertain_break_stops_without_another_press(self):
        blocks = trunk(5)
        report = self.harvest(blocks, TreeEnv(blocks, tools=1, uncertain_at=[(104, 66, 100)]))
        self.assertEqual(report.status, "uncertain")
        self.assertEqual(len([name for name in self.env.inputs() if name == "break_block"]), 2)


class RulesTests(unittest.TestCase):
    def test_goal_bounds_and_announce(self):
        config = SimpleNamespace(zone=ZONE)
        goal = {"kind": "harvest", "at": list(BASE), "block": LOG, "shape": "tree"}
        self.assertEqual(parse_harvest_goal(goal, config).max_blocks, 64)
        self.assertEqual(parse_harvest_goal({**goal, "max_blocks": 160}, config).max_blocks, 160)
        for wrong in ({**goal, "max_blocks": 161}, {**goal, "shape": "connected", "max_blocks": 33}):
            with self.assertRaises(Uncertain):
                parse_harvest_goal(wrong, config)
        self.assertGreater(announce_harvest(parse_harvest_goal(goal, config))["deadline_seconds"], 0)

    def test_only_leaves_and_vines_are_soft(self):
        self.assertTrue(is_soft("mod:maple_leaves") and is_soft("minecraft:vine"))
        self.assertFalse(is_soft(STONE) or is_soft(None) or is_soft("minecraft:bee_nest"))
        self.assertTrue(is_soft("mod:canopy", lambda block, tag: tag == "minecraft:leaves"))
        self.assertFalse(is_soft("mod:fake_leaves", lambda block, tag: False))


if __name__ == "__main__":
    unittest.main()
