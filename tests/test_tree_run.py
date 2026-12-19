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
from minecraftia.foliage import LookPlan, rules_out
from minecraftia.goals import Outcome
from minecraftia.harvest import HarvestGoal, block_reach, parse_harvest_goal, unsafe
from minecraftia.harvest_run import announce_harvest, runner
from minecraftia.screen_target import aim_angles, eye_position, reachable_angles
from minecraftia.state import Uncertain, Zone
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
    def __init__(self, blocks, *, leaves=True, scan=True, **options):
        super().__init__(blocks=blocks, terrain_blocks={}, **options)
        for block in blocks:  # l'arbre n'est pas connu d'avance
            self.terrain.cells.pop(block, None)
        allowed = [LOG, LEAVES] if leaves else [LOG]
        self.breaking = parse_breaking({"breaking": {"blocks": allowed, "require_drop": False}}, ZONE, ())
        self.unsafe_breaks, self.next_aim, self.turned = [], None, False
        self.scans, self.looks, self.leaves_read = 0 if scan else None, [], {}

    def propose(self, name, args):
        if name == "scan_area":
            return self.scan(args)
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
        if block_reach(self.position, block) > REACH:
            return Outcome("refused", "out_of_reach : bloc hors de portée.", "precondition")
        self.yaw, self.pitch = aim_angles(self.position, block, self.yaw)
        self.target = self.look()
        if self.target == block:
            return Outcome("confirmed")
        return Outcome("refused", "target_obstructed : Un autre bloc est visé.", "precondition")

    def target_identity(self):
        if self.target is None:
            self.terrain.clear_ray(eye_position(self.position), self.yaw, self.pitch, self.clock)
            return None
        name = self.blocks.get(self.target, STONE)
        self.terrain.probe(eye_position(self.position), self.yaw, self.pitch, self.target, name, self.clock)
        return self.target, name

    # -- balayage de cases, comme ``runtime.screen_survey`` ----------------------------------------------------
    def scan_offered(self):
        return self.scans is not None

    def true_distance(self, leaf):
        """Propriété ``distance`` du jeu : pas jusqu'à la bûche la plus proche par des feuilles, 7 au plus."""
        seen, ring = {leaf}, [leaf]
        for distance in range(1, 7):
            following = []
            for x, y, z in ring:
                for near in ((x + 1, y, z), (x - 1, y, z), (x, y + 1, z), (x, y - 1, z), (x, y, z + 1), (x, y, z - 1)):
                    if self.blocks.get(near) == LOG:
                        return distance
                    if near not in seen and self.blocks.get(near) == LEAVES:
                        seen.add(near)
                        following.append(near)
            ring = following
        return 7

    def leaf_distance(self, block):
        return self.leaves_read.get(tuple(block))

    def scan(self, args):
        self.log.append(("scan_area", args))
        self.scans += 1
        learned = set()
        eye = eye_position(self.position)

        def blocked(cell):
            known = self.terrain.get(cell)
            return known is not None and known.state == "solid"

        def no_leaf(cell):
            known = self.terrain.get(cell)
            return known is None or known.state != "solid" or known.block != LEAVES
        read = {}
        plan = LookPlan(self.position, eye, [tuple(cell) for cell in args["targets"]], blocked)
        while True:
            chosen = plan.next(self.yaw, self.pitch, lambda cell: cell in learned or any(
                rules_out(d, leaf, cell, no_leaf) for leaf, d in read.items()))
            if chosen is None:
                return Outcome("confirmed")
            _, (self.yaw, self.pitch), turn = chosen
            self.looks.append(turn)
            self.target = self.look()
            if self.target is None:
                learned.update(self.terrain.clear_ray(eye, self.yaw, self.pitch, self.clock))
                continue
            name = self.blocks.get(self.target, STONE)
            learned.update(self.terrain.probe(eye, self.yaw, self.pitch, self.target, name, self.clock))
            if name == LEAVES:
                read[self.target] = self.true_distance(self.target)
                self.leaves_read[self.target] = (read[self.target], self.clock)

    def break_block(self, block, args):
        if unsafe(block, self.position) is not None:
            self.unsafe_breaks.append(block)
        outcome = super().break_block(block, args)
        if outcome.status == "confirmed":
            if args["block"] == LEAVES:
                self.drops.pop()
            if self.next_aim is not None:
                self.yaw, self.pitch = reachable_angles(self.position, self.next_aim, self.yaw)
                self.turned = True
            self.target = self.look()
        return outcome

    def prepare_next(self, block, held=False):
        self.next_aim = block


class PillarEnv(TreeEnv):
    """``TreeEnv`` où le pilier est offert : saut et pose sous soi, chute d'un bloc quand le sien est cassé."""

    def __init__(self, blocks, *, top=110, slips=(), break_up=None, **options):
        super().__init__(blocks, tools=1, **options)
        self.config.zone = Zone((100.5, 65.0, 100.5), (93, 62, 93), (112, top, 112), 60, 2)
        self.breaking = parse_breaking({"breaking": {"blocks": [LOG, LEAVES], "require_drop": False}},
                                       self.config.zone, ())
        self.pillar, self.slips, self.break_up, self.ups, self.highest = [], list(slips), break_up, 0, 0

    def pillar_offered(self, item):
        return item == LOG

    def stock(self):
        return sum(cell[1] for cell in self.player if cell is not None and cell[0] == LOG)

    def feet(self):
        return int(self.position[0]), int(self.position[1]), int(self.position[2])

    def propose(self, name, args):
        x, y, z = self.feet()
        if name == "hold_item" and "item" in args:
            self.check_stop()
            self.log.append((name, args))
            if not self.stock():
                return Outcome("refused", "not_available : Objet non tenable.", "precondition")
            self.held = args["item"]
            return Outcome("confirmed")
        if name == "inspect_block":
            self.log.append((name, args))
            self.yaw, self.pitch = reachable_angles(self.position, tuple(args["target"]), self.yaw)
            self.target = self.look()
            return Outcome("confirmed")
        if name == "pillar_up":
            return self.up(x, y, z, args)
        if name == "pillar_down":
            self.check_stop()
            self.log.append((name, args))
            assert self.pillar and self.pillar[-1] == (x, y - 1, z), "bloc étranger sous le joueur"
            block = self.pillar.pop()
            del self.blocks[block]
            self.terrain.cleared(block, self.clock)
            self.position = (self.position[0], y - 1.0, self.position[2])
            self.drops.append({"at": (x, y - 1, z), "item": LOG, "count": 1, "ready": self.clock, "taken": False})
            self.fall()
            return Outcome("confirmed")
        return super().propose(name, args)

    def up(self, x, y, z, args):
        self.check_stop()
        self.log.append(("pillar_up", args))
        self.ups += 1
        if self.held != args["item"] or not self.stock():
            return Outcome("refused", "item_not_held : l'objet du pilier n'est pas tenu.", "precondition")
        if self.ups == self.break_up:
            return Outcome("uncertain", "Pilier : montée d'un bloc non prouvée.", "effect_unverified")
        if self.ups in self.slips or (x, y + 2, z) in self.blocks:
            return Outcome("failed", "place_absent : aucun bloc posé sous le joueur.", "action_failed")
        slot = next(i for i, cell in enumerate(self.player) if cell is not None and cell[0] == LOG)
        left = self.player[slot][1] - 1
        self.player[slot] = (LOG, left) if left else None
        self.blocks[(x, y, z)] = LOG
        self.terrain.placed((x, y, z), LOG, self.clock)
        self.pillar.append((x, y, z))
        self.highest = max(self.highest, len(self.pillar))
        self.position = (self.position[0], y + 1.0, self.position[2])
        return Outcome("confirmed")

    def aim(self, block, args):
        outcome = super().aim(block, args)
        if outcome.status == "confirmed" or block[0] != self.feet()[0] or block[2] != self.feet()[2]:
            return outcome
        self.yaw, self.pitch = reachable_angles(self.position, block, self.yaw)
        self.target = self.look()
        return Outcome("confirmed") if self.target == block else outcome

    def break_block(self, block, args):
        assert block not in self.pillar, "un bloc du pilier ne se casse que par pillar_down"
        support = unsafe(block, self.position) == "unsafe_support"
        before, self.unsafe_breaks = self.unsafe_breaks, []
        outcome = super().break_block(block, args)
        self.unsafe_breaks = before + [block] * support
        self.fall()
        return outcome

    def fall(self):
        for drop in self.drops:
            drop["at"] = self.landing(drop["at"])
        self.pickups()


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


class TrunkEntryTests(unittest.TestCase):
    """Entrée dans la colonne du tronc dès les deux bûches du bas coupées, puis une seule montée."""

    harvest, left = TreeTests.harvest, TreeTests.left

    def names(self):
        return [(name, args.get("target") or args.get("to") or args.get("item")) for name, args in self.env.log]

    def test_the_player_stands_in_the_trunk_before_the_third_log_and_climbs_once(self):
        tree = trunk(10)
        report = self.harvest(tree, PillarEnv(tree))
        self.assertEqual((report.status, self.left()), ("succeeded", []), report.evidence)
        names, x, y, z = self.names(), *BASE
        walk = next(i for i, (name, _) in enumerate(names) if name == "walk_segment")
        self.assertEqual([to for name, to in names[:walk] if name == "break_block"], [[x, y, z], [x, y + 1, z]])
        self.assertEqual(names[walk][1], [x, z])
        self.assertEqual([entry["height"] for entry in report.evidence["tree"]["pillars"]], [3])
        self.assertEqual(names.count(("hold_item", LOG)), 1)  # une seule montée : un seul aller-retour d'outil

    def test_without_a_pillar_the_trunk_is_cut_from_the_side_as_before(self):
        tree = trunk(5)
        report = self.harvest(tree)
        self.assertEqual((report.status, self.left()), ("succeeded", []), report.evidence)
        names = [name for name, _ in self.names()]
        self.assertGreater(names[:names.index("walk_segment")].count("break_block"), 2)


class PillarTests(unittest.TestCase):
    left, harvest = TreeTests.left, TreeTests.harvest

    def climb(self, blocks, max_blocks=160, **options):
        return self.harvest(blocks, PillarEnv(blocks, **options), max_blocks=max_blocks)

    def check(self, report):
        self.assertEqual((report.status, self.left()), ("succeeded", []), report.evidence)
        self.assertEqual(report.evidence["tree"]["pillar_left"], [])
        self.assertEqual(self.env.position[1], 65.0)

    def test_tall_trees_are_cut_to_the_top_and_nothing_is_left(self):
        x, y, z = BASE
        jungle = {**trunk(18), **logs((x + 1, y + 13, z), (x + 2, y + 14, z), (x, y + 10, z - 1), (x, y + 11, z - 2))}
        for name, blocks in (("bouleau", trunk(10)), ("sapin", crown(trunk(12), low=68)),
                             ("jungle", crown(jungle, low=79)), ("sapin 2 x 2", trunk(20, 2))):
            with self.subTest(name):
                self.check(self.climb(blocks))
                self.assertGreater(self.env.highest, 0)

    def test_a_low_tree_needs_no_pillar(self):
        for blocks in (trunk(5), trunk(6), crown(trunk(5), low=68)):
            self.check(self.climb(blocks))
            self.assertEqual(self.env.ups, 0)

    def test_the_pillar_stops_at_the_zone_and_comes_down(self):
        report = self.climb(trunk(20), top=72)
        self.assertEqual((report.status, self.env.pillar, self.env.position[1]), ("succeeded", [], 65.0))
        self.assertIn([104, 72, 100], report.evidence["remaining"])

    def test_the_block_limit_still_comes_down(self):
        report = self.climb(trunk(20), max_blocks=9)
        self.assertEqual((report.status, len(report.evidence["broken"]), self.env.pillar), ("succeeded", 9, []))

    def test_a_jump_without_effect_is_tried_once_more_then_given_up(self):
        self.check(self.climb(trunk(10), slips=(1,)))
        report = self.climb(trunk(10), slips=range(1, 99))
        self.assertEqual((report.status, self.env.pillar), ("succeeded", []))
        self.assertEqual(report.evidence["tree"]["pillars"][0]["stopped_by"], "place_absent")

    def test_an_uncertain_jump_stops_everything_and_reports_the_pillar(self):
        report = self.climb(trunk(12), break_up=3)
        self.assertEqual((report.status, self.env.ups), ("uncertain", 3))
        self.assertEqual(self.env.inputs()[-1], "pillar_up")
        self.assertEqual(len(report.evidence["tree"]["pillar_left"]), 2)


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

    def test_a_detached_layer_never_rules_out_the_rest_of_the_trunk(self):
        """Feuillage troué (étages d'un sapin) : une feuille à distance 7, trois pas plus loin, n'écarte pas la case
        au-dessus d'une bûche coupée ; elle écarte encore une case de côté, et une feuille en contact prouve tout."""
        x, y, z = BASE
        top, side, far = (x, y + 3, z), (x + 1, y + 3, z), (x, y + 2, z + 2)
        read, seen = {far: (7, 0.0)}, {(x, y + 2, z + 1): LEAVES, (x, y + 3, z + 2): LEAVES}
        run = SimpleNamespace(env=SimpleNamespace(leaf_distance=read.get), _no_leaf=lambda cell: cell not in seen,
                              series=SimpleNamespace(broken=[(x, y + 2, z)]))
        self.assertFalse(TreeRun._ruled_out(run, top))
        self.assertTrue(TreeRun._ruled_out(run, side))
        read[(x, y + 3, z + 1)] = (7, 0.0)
        self.assertTrue(TreeRun._ruled_out(run, top))

    def test_only_leaves_and_vines_are_soft(self):
        self.assertTrue(is_soft("mod:maple_leaves") and is_soft("minecraft:vine"))
        self.assertFalse(is_soft(STONE) or is_soft(None) or is_soft("minecraft:bee_nest"))
        self.assertTrue(is_soft("mod:canopy", lambda block, tag: tag == "minecraft:leaves"))
        self.assertFalse(is_soft("mod:fake_leaves", lambda block, tag: False))


if __name__ == "__main__":
    unittest.main()
