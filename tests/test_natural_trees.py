"""Arbres naturels et relief (docs/monde-recolter.md, « Arbres naturels et pentes ») **en simulation** : formes de
``natural_trees``, terrain inconnu au départ. Aucune fenêtre."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from minecraftia.harvest import HarvestGoal
from minecraftia.harvest_run import runner
from minecraftia.loot import LootPlan
from minecraftia.relief import GroundLooks, close_by, ground_cell, standing_place
from minecraftia.terrain import TerrainMap
from natural_trees import GROUNDS, SPECIES, NaturalEnv, grow, played_cherry
from test_harvest_run import LEAVES, LOG
from test_tree_run import BASE


def cut(species, seed, ground, **options):
    env = NaturalEnv(grow(species, seed), ground=GROUNDS[ground], **options)
    goal = HarvestGoal(BASE, LOG, "tree", 160)
    return env, runner(goal)(goal, env).run()


def column(terrain, x, z, floor, *, clear=2):
    terrain.observe((x, floor, z), "solid", "minecraft:grass_block", 0.0, "probe")
    for up in range(1, clear + 1):
        terrain.observe((x, floor + up, z), "empty", None, 0.0, "probe")


class NaturalTreeTests(unittest.TestCase):
    def check(self, ground, *, seeds=(0, 3)):
        for species in SPECIES:
            for seed in seeds:
                with self.subTest(species=species, seed=seed, ground=ground):
                    env, report = cut(species, seed, ground)
                    self.assertEqual((report.status, report.reason), ("succeeded", "harvested"), report.evidence)
                    self.assertEqual(env.logs_left(), [])
                    self.assertEqual((env.unsafe_breaks, env.pillar), ([], []))

    def test_every_species_on_flat_ground(self):
        self.check("flat")

    def test_every_species_on_a_slope_rising_away_from_the_player(self):
        self.check("slope")

    def test_every_species_across_a_steep_slope(self):
        self.check("steep")

    def test_every_species_on_bumpy_ground(self):
        self.check("bumps")

    def test_the_player_may_start_from_any_side_of_a_slope(self):
        for start in ((3, 0), (0, 3), (0, -3)):
            with self.subTest(start=start):
                env, report = cut("oak", 3, "slope", start=start)
                self.assertEqual((report.status, env.logs_left()), ("succeeded", []), report.evidence)

    def test_flat_ground_costs_no_look_at_the_ground(self):
        env, _ = cut("birch", 0, "flat")
        soil = [cell for name, args in env.log if name == "scan_area" for cell in args["targets"] if cell[1] < 64]
        self.assertEqual(soil, [])


class FirstEncounterTests(unittest.TestCase):
    """Essai du 2026-12-19 : la première bûche d'une espèce est illisible dans la barre, son dessin n'étant appris
    que dans l'inventaire ouvert ; le moteur marchait 10 à 24 s à la recherche de bûches déjà ramassées."""

    def walks(self, env):
        last = max(i for i, (name, _) in enumerate(env.log) if name == "break_block")
        return [args for name, args in env.log[last:] if name in ("walk_segment", "step_segment")]

    def searched(self, report):
        return report.evidence["collect"]["evidence"].get("searched_columns") or []

    def test_an_unreadable_new_slot_opens_the_inventory_before_any_walk(self):
        known, plain = cut("spruce", 3, "flat")
        env, report = cut("spruce", 3, "flat", known_items=set())
        self.assertEqual((report.status, env.logs_left()), ("succeeded", []), report.evidence)
        self.assertEqual(report.produced, plain.produced)
        self.assertEqual(self.walks(env), self.walks(known))
        self.assertEqual(env.reads.count("full"), known.reads.count("full") + 1)

    def test_missing_logs_are_still_searched_with_the_true_count(self):
        searches = 0
        for seed in range(12):
            _, plain = cut("cherry", seed, "bumps")
            _, report = cut("cherry", seed, "bumps", known_items=set())
            with self.subTest(seed=seed):
                self.assertEqual(report.status, "succeeded", report.evidence)
                self.assertEqual(self.searched(report), self.searched(plain))
                self.assertEqual(report.produced, plain.produced)
                searches += bool(self.searched(plain))
        self.assertGreater(searches, 0)


class ReliefTests(unittest.TestCase):
    def test_the_standing_place_follows_the_known_ground(self):
        terrain = TerrainMap()
        self.assertEqual(standing_place(terrain, 0, 0, 65), (0, 65, 0))  # rien de connu : la hauteur des pieds
        column(terrain, 0, 0, 65)
        self.assertEqual(standing_place(terrain, 0, 0, 65), (0, 66, 0))
        column(terrain, 1, 0, 62, clear=3)
        self.assertEqual(standing_place(terrain, 1, 0, 65), (1, 63, 0))

    def test_nothing_to_stand_on_in_a_deep_hole_or_on_leaves(self):
        terrain = TerrainMap()
        for y in range(58, 67):
            terrain.observe((0, y, 0), "empty", None, 0.0, "probe")
        self.assertIsNone(standing_place(terrain, 0, 0, 65))
        terrain.observe((1, 65, 0), "solid", LEAVES, 0.0, "probe")
        self.assertIsNone(standing_place(terrain, 1, 0, 65, avoid=lambda name: name == LEAVES))

    def test_the_next_cell_to_look_at_goes_down_then_up_then_ends(self):
        terrain = TerrainMap()
        self.assertEqual(ground_cell(terrain, 0, 0, 65), (0, 64, 0))
        terrain.observe((0, 64, 0), "empty", None, 0.0, "probe")
        self.assertEqual(ground_cell(terrain, 0, 0, 65), (0, 63, 0))
        terrain.observe((0, 64, 0), "solid", "minecraft:dirt", 1.0, "probe")
        column(terrain, 1, 0, 64)
        self.assertIsNone(ground_cell(terrain, 1, 0, 65))

    def test_ground_looks_are_bounded_and_never_repeated(self):
        looks, terrain = GroundLooks(limit=2), TerrainMap()
        feet, place = (0.5, 65.0, 0.5), (3, 65, 0)
        first = looks.cells(terrain, feet, place)
        self.assertTrue(first)
        self.assertNotIn((0, 64, 0), first)  # sous les pieds
        self.assertFalse(set(first) & set(looks.cells(terrain, feet, place)))
        looks.cells(terrain, feet, (0, 65, 5))
        self.assertEqual(looks.cells(terrain, feet, (0, 65, -5)), [])

    def test_a_route_stays_close_and_inside_the_zone(self):
        near = close_by((0.5, 65, 0.5), (3, 65, 0), lambda point: point[2] < 2)
        self.assertTrue(near((1.5, 65, 0.5)))
        self.assertFalse(near((-9.5, 65, 0.5)))
        self.assertFalse(near((1.5, 65, 2.5)))


class BranchTests(unittest.TestCase):
    """Cerisiers : le tronc s'arrête à la branche, longue et tombante (forme de l'arbre joué le 2026-12-19)."""

    def test_a_log_hidden_behind_a_leaf_is_taken_back_once_read(self):
        for seed in (21, 42):  # bûches d'abord écartées par la distance d'une feuille, puis lues
            with self.subTest(seed=seed):
                env, report = cut("cherry", seed, "flat")
                self.assertEqual((report.status, env.logs_left()), ("succeeded", []), report.evidence)

    def test_the_end_of_a_branch_above_a_cut_log_calls_for_a_pillar(self):
        for seed in (35, 52):  # case du dessus regardée avant la coupe, restée cachée
            with self.subTest(seed=seed):
                env, report = cut("cherry", seed, "flat")
                self.assertEqual((report.status, env.logs_left()), ("succeeded", []), report.evidence)

    def test_the_player_does_not_go_back_where_it_has_already_been(self):
        moves = 0
        for seed in range(20):
            env, report = cut("cherry", seed, "flat")
            self.assertEqual(report.status, "succeeded", report.evidence)
            last = max(i for i, (name, args) in enumerate(env.log) if name == "break_block" and args["block"] == LOG)
            moves += sum(name in ("walk_segment", "step_segment") for name, _ in env.log[last:])
        self.assertLessEqual(moves, 60)  # 73 avant


    def test_the_played_cherry_needs_few_moves(self):
        for seed, most in ((0, 2), (35, 10)):  # 35 : 20 déplacements et deux bûches laissées avant
            env = NaturalEnv(played_cherry(seed), start=(0, 4))
            goal = HarvestGoal(BASE, LOG, "tree", 160)
            report = runner(goal)(goal, env).run()
            self.assertEqual((report.status, env.logs_left()), ("succeeded", []), report.evidence)
            self.assertLessEqual(sum(name in ("walk_segment", "step_segment") for name, _ in env.log), most)


class LootTests(unittest.TestCase):
    def test_an_item_dropped_where_the_player_passed_later_is_already_taken(self):
        blocks, trail = [(0, 64, 0), (6, 64, 0)], [(0.0, (6.5, 0.5), 64.0), (5.0, (0.5, 0.5), 64.0)]
        plan = LootPlan(blocks, 64, trail=trail, times=[1.0, 2.0])
        self.assertEqual({x for x, _ in plan.places()} & {-1, 0, 1}, set())
        early = LootPlan(blocks, 64, trail=trail, times=[4.5, 4.5])  # pas encore ramassable au passage
        self.assertTrue({x for x, _ in early.places()} >= {0, 6})

    def test_an_item_kept_up_by_a_leaf_is_not_searched_on_the_ground(self):
        plan = LootPlan([(0, 70, 0)], 64, perched=lambda column, y: True)
        self.assertEqual(plan.places(), [])
        self.assertIsNone(plan.next((5.5, 64.0, 0.5), 1, lambda c: True))

    def test_uneven_ground_is_known_before_it_is_walked(self):
        looks, terrain = GroundLooks(), TerrainMap()
        columns = [(1, 0), (2, 0)]
        self.assertFalse(looks.uneven(terrain, columns, 65))  # rien de connu : aucun regard
        column(terrain, 1, 0, 64)
        self.assertFalse(looks.uneven(terrain, columns, 65))
        self.assertEqual(looks.around(terrain, (0.5, 65.0, 0.5), columns), [(2, 64, 0)])
        column(terrain, 2, 0, 63)
        self.assertTrue(looks.uneven(terrain, columns, 65))

    def test_an_item_one_block_lower_is_not_taken_from_above(self):
        levels = {(0, 0): 64}
        plan = LootPlan([(0, 64, 0)], 64, lambda c: levels.get(tuple(c), 65))
        plan.visit((1.5, 0.5), 65.0)
        self.assertEqual(plan.next((1.5, 65.0, 0.5), 1, lambda c: True), [0, 0])
        plan.visit((0.5, 0.5), 64.0)
        self.assertIsNone(plan.next((0.5, 64.0, 0.5), 1, lambda c: True))


if __name__ == "__main__":
    unittest.main()
