"""Lot B du déplacement : but ``find`` (``goals.FindRun``) **en simulation** : monde en voxels (relief, arbres, pierre,
eau), caméra simulée par lancer de rayon, carte du terrain réelle (``TerrainMap``), horloge simulée, derrière
l'interface ``GoalEnv``. Aucune entrée réelle, aucune fenêtre Minecraft."""

import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from explore_fixtures import OAK, STONE, TAGS, VoxelWorld, scan_duration, scan_into, tags_of
from goal_sim import FindSimulation, find_config
from minecraftia.engine import Stopped
from minecraftia.explore import DEFAULT_YAW_STEP, MAX_FIND_MOVES, parse_find_goal
from minecraftia.goals import FindRun, Outcome, parse_goal, run_goal
from minecraftia.state import Uncertain, Zone
from minecraftia.terrain import TerrainMap
from test_sub_missions import Fixture, delegate, statuses

ZONE = Zone((100.5, 65.0, 100.5), (80, 60, 80), (121, 80, 121), 20, 2)
START = (100.5, 65.0, 100.5)
CONFIG = SimpleNamespace(zone=ZONE)


def world():
    return VoxelWorld().ground()


class FindEnv:
    """``GoalEnv`` simulé d'une recherche : ``world`` (voxels), joueur (position, lacet), carte du terrain réelle,
    fluides visés lus, tags du client, horloge. ``log`` : pas proposés ; ``refuse`` : ``{nom: Outcome}`` rendus à la
    place de l'exécution ; ``stop_after_looks`` : arrêt d'urgence pendant un balayage (après ce nombre de regards)."""

    def __init__(self, world, *, position=START, tags=TAGS, fluids=True, refuse=None, scan=True, walk=True,
                 stop_after_looks=None, screen="jeu", terrain=None):
        self.world, self.position, self.yaw = world, position, 0.0
        self.config = CONFIG
        self.terrain = TerrainMap() if terrain is None else terrain
        self.fluid_hits = {} if fluids else None
        self.block_tags = None if tags is None else tags_of(tags)
        self.clock = 1000.0
        self.log, self.refuse = [], dict(refuse or {})
        self.scan, self.walk = scan, walk
        self.stop_after_looks, self.stop_flag = stop_after_looks, False
        self.screen = screen
        self.last_scan = None
        self.scans = 0

    def now(self):
        return self.clock

    def check_stop(self):
        if self.stop_flag:
            raise Stopped("Arrêt (simulation).")

    def observe(self):
        reading = SimpleNamespace(screen=self.screen, position=self.position, target=None)
        return SimpleNamespace(reading=reading, menu_kind=None if self.screen == "jeu" else "chest",
                               cursor_empty=True)

    def walk_offered(self):
        return self.walk

    def step_offered(self):
        return self.walk

    def scan_offered(self):
        return self.scan

    def propose(self, name, args):
        self.log.append((name, args))
        if self.stop_flag:  # le moteur relit l'arrêt avant toute entrée
            return Outcome("refused", "Arrêt d'urgence demandé.", "stopped")
        if name in self.refuse:
            return self.refuse[name]
        if name == "scan_area":
            self.scans += 1
            looks, self.yaw, _, stopped = scan_into(
                self.world, self.terrain, self.fluid_hits if self.fluid_hits is not None else {}, self.position,
                self.yaw, step=args.get("step", DEFAULT_YAW_STEP), band=args.get("band", "all"), at=self.clock,
                number=self.scans, stop_after=self.stop_after_looks)
            self.clock += scan_duration(looks)
            self.last_scan = {"looks": looks, "status": "interrupted" if stopped else "done"}
            if stopped:
                self.stop_flag = True
                return Outcome("uncertain", "Arrêt d'urgence pendant le balayage.", "stopped")
            return Outcome("confirmed")
        if name in ("walk_segment", "step_segment"):
            column = (args["to"][0], args["to"][-1])
            near = round(self.position[1]) if name == "walk_segment" else args["to"][1]
            feet = self.world.feet_level(column, near)
            self.clock += 2.0
            if feet is None or name == "walk_segment" and feet != round(self.position[1]):
                return Outcome("confirmed")  # arrêt contre l'obstacle : effet connu, aucune avance
            self.position = (column[0] + 0.5, float(feet), column[1] + 0.5)
            self.terrain.walked(self.position, self.clock)
            return Outcome("confirmed")
        raise AssertionError(name)

    def names(self):
        return [name for name, _ in self.log]


def find(env, resource, **goal):
    return FindRun(parse_find_goal({"kind": "find", "resource": resource, **goal}, CONFIG), env)


class ParseTests(unittest.TestCase):
    def test_find_is_accepted_by_parse_goal_and_others_are_unchanged(self):
        parsed = parse_goal({"kind": "find", "resource": "arbre", "radius": 50, "seconds": 120}, CONFIG)
        self.assertEqual((parsed.resource.name, parsed.radius, parsed.seconds),
                         ("tree", min(50, int(CONFIG.zone.radius)), 120))
        self.assertTrue(parsed.radius_clamped)
        self.assertEqual(parsed.resource.tags, ("minecraft:logs",))
        with self.assertRaises(Uncertain):
            parse_goal({"kind": "explore"}, CONFIG)

    def test_unknown_or_malformed_resources_and_fields_are_refused(self):
        for goal in ({"kind": "find"}, {"kind": "find", "resource": "Diamants brillants"},
                     {"kind": "find", "resource": "tree", "radius": 0},
                     {"kind": "find", "resource": "tree", "seconds": 5},
                     {"kind": "find", "resource": "tree", "seconds": 5000},
                     {"kind": "find", "resource": "tree", "at": [1, 2, 3]},
                     {"kind": "find", "resource": "#"}):
            with self.subTest(goal=goal), self.assertRaises(Uncertain):
                parse_goal(goal, CONFIG)

    def test_invalid_goal_gives_a_blocked_report_without_any_input(self):
        env = FindEnv(world())
        report = run_goal(env, {"kind": "find", "resource": "unobtainium dust"})
        self.assertEqual((report.status, report.reason), ("blocked", "invalid_goal"))
        self.assertEqual(env.log, [])


class FoundTests(unittest.TestCase):
    def test_a_tree_in_sight_is_found_by_one_scan_without_moving(self):
        env = FindEnv(world().tree(96, 107))
        report = find(env, "tree").run()
        self.assertEqual((report.status, report.reason), ("succeeded", "found"), report.evidence)
        found = report.evidence["found"]
        self.assertEqual(found["id"], OAK)
        self.assertEqual(found["block"][0::2], [96, 107])
        self.assertAlmostEqual(found["distance"], math.dist(START, [v + 0.5 for v in found["block"]]), places=1)
        self.assertEqual(env.names(), ["scan_area"])
        self.assertEqual(env.log[0][1], {"step": DEFAULT_YAW_STEP, "band": "level"})
        self.assertEqual(report.evidence["matched_by"], ["tags"])
        self.assertEqual(report.evidence["scans"], 1)
        self.assertGreater(report.evidence["coverage"]["columns_seen"], 0)

    def test_stone_by_its_tag_and_a_modded_log_only_through_the_tags(self):
        env = FindEnv(world().wall([108], [100], [65, 66], STONE))
        report = find(env, "stone").run()
        self.assertEqual(report.evidence["found"]["id"], STONE, report.evidence)
        env = FindEnv(world().tree(96, 107, log="modded:ash_log"))
        self.assertEqual(find(env, "#minecraft:logs").run().evidence["found"]["id"], "modded:ash_log")

    def test_without_tags_named_resources_fall_back_to_vanilla_ids_and_tags_are_refused(self):
        env = FindEnv(world().tree(96, 107), tags=None)
        report = find(env, "tree").run()
        self.assertEqual((report.reason, report.evidence["matched_by"]), ("found", ["fallback_ids"]))
        env = FindEnv(world().tree(96, 107, log="modded:ash_log"), tags=None)
        self.assertEqual(find(env, "tree").run().evidence["not_found"]["stop"] in (
            "radius_exhausted", "budget_exhausted", "no_route"), True)
        env = FindEnv(world().tree(96, 107), tags=None)
        report = find(env, "#minecraft:logs").run()
        self.assertEqual((report.status, report.reason), ("blocked", "tag_unavailable"))
        self.assertEqual(env.log, [])

    def test_a_block_id_is_matched_exactly(self):
        env = FindEnv(world().tree(96, 107))
        self.assertEqual(find(env, "oak_log").run().evidence["found"]["id"], OAK)

    def test_water_is_found_only_by_the_targeted_fluid(self):
        env = FindEnv(world().pond(range(97, 100), range(102, 105)))
        report = find(env, "water").run()
        self.assertEqual((report.status, report.reason), ("succeeded", "found"), report.evidence)
        self.assertTrue(report.evidence["found"]["fluid"])
        self.assertEqual(report.evidence["found"]["id"], "minecraft:water")
        self.assertFalse(report.evidence["fluid_absence_proven"])

    def test_water_without_a_fluid_reader_is_refused_explicitly(self):
        env = FindEnv(world().pond(range(97, 100), range(102, 105)), fluids=False)
        report = find(env, "water").run()
        self.assertEqual((report.status, report.reason), ("blocked", "fluid_unreadable"))
        self.assertEqual(env.log, [])

    def test_a_tree_hidden_behind_a_wall_is_found_after_exploring(self):
        # Mur de planches haut de quatre blocs entre le joueur et l'arbre : aucun rayon ne le passe depuis le départ.
        base = world().wall([97], range(94, 108), range(65, 69)).tree(92, 100)
        hidden = FindEnv(base)
        hidden.propose("scan_area", {"band": "level"})
        self.assertFalse(any(cell.block == OAK for cell in hidden.terrain.cells.values()))
        env = FindEnv(base)
        report = find(env, "tree", seconds=600).run()
        self.assertEqual((report.status, report.reason), ("succeeded", "found"), report.evidence)
        self.assertGreaterEqual(report.evidence["moves"], 1)
        self.assertIn("walk_segment", env.names())
        self.assertEqual(report.evidence["found"]["block"][0::2], [92, 100])

    def test_a_candidate_from_the_map_before_the_search_is_not_a_proof(self):
        terrain = TerrainMap()
        terrain.observe((96, 66, 107), "solid", OAK, 1.0, "probe")  # mémoire : un tronc qui n'est plus là
        env = FindEnv(world(), terrain=terrain)
        report = find(env, "tree", radius=4, seconds=60).run()
        self.assertEqual(report.reason, "not_found", report.evidence)


class NotFoundTests(unittest.TestCase):
    def test_nothing_in_a_small_radius_exhausts_the_radius(self):
        env = FindEnv(world())
        report = find(env, "minecraft:diamond_ore", radius=3, seconds=600).run()
        self.assertEqual((report.status, report.reason), ("blocked", "not_found"), report.evidence)
        self.assertIn(report.evidence["not_found"]["stop"], ("radius_exhausted", "no_route"))
        coverage = report.evidence["coverage"]
        self.assertGreater(coverage["columns_seen"], 0)
        self.assertLessEqual(coverage["radius_covered"], 3)

    def test_the_time_budget_ends_the_search(self):
        env = FindEnv(world())
        report = find(env, "tree", seconds=60).run()
        self.assertEqual((report.status, report.reason), ("blocked", "not_found"), report.evidence)
        self.assertEqual(report.evidence["not_found"]["stop"], "budget_exhausted")
        self.assertLessEqual(env.clock - 1000.0, 60 + 30)
        self.assertGreaterEqual(report.evidence["scans"], 1)

    def test_moves_are_bounded(self):
        env = FindEnv(world())
        report = find(env, "tree", seconds=600).run()
        self.assertEqual(report.reason, "not_found")
        self.assertLessEqual(report.evidence["moves"], MAX_FIND_MOVES)
        self.assertLessEqual(env.names().count("walk_segment") + env.names().count("step_segment"), MAX_FIND_MOVES)

    def test_without_walking_the_search_ends_after_the_first_scan(self):
        env = FindEnv(world(), walk=False)
        report = find(env, "tree").run()
        self.assertEqual(report.evidence["not_found"]["stop"], "no_route")
        self.assertEqual(env.names(), ["scan_area"])

    def test_a_step_that_gains_no_ground_is_never_repeated_from_the_same_place(self):
        env = FindEnv(VoxelWorld().ground())
        whole = env.propose

        def propose(name, args):  # chaque pas est « confirmé », mais le joueur reste contre un obstacle non vu
            place = env.position
            outcome = whole(name, args)
            if name != "scan_area":
                env.position = place
            return outcome
        env.propose = propose
        find(env, "tree").run()
        moves = [(name, tuple(args["to"])) for name, args in env.log if name != "scan_area"]
        self.assertTrue(moves)
        self.assertEqual(len(moves), len(set(moves)))

    def test_refused_moves_end_with_no_route(self):
        refused = Outcome("refused", "De nuit, seul un trajet qui rapproche du lit est permis.", "precondition")
        env = FindEnv(world(), refuse={"walk_segment": refused, "step_segment": refused})
        report = find(env, "tree", seconds=600).run()
        self.assertEqual(report.evidence["not_found"]["stop"], "no_route", report.evidence)
        self.assertEqual(len(report.evidence["move_refusals"]), 3)


class SafetyTests(unittest.TestCase):
    def test_an_emergency_stop_during_the_scan_ends_the_goal_unverified(self):
        env = FindEnv(world().tree(96, 107), stop_after_looks=3)
        report = find(env, "tree").run()
        self.assertEqual((report.status, report.reason), ("uncertain", "effect_unverified"))
        self.assertEqual(report.evidence["code"], "stopped")
        self.assertEqual(env.names(), ["scan_area"])

    def test_a_stop_before_a_step_sends_nothing(self):
        env = FindEnv(world())
        env.stop_flag = True
        report = find(env, "tree").run()
        self.assertEqual((report.status, report.reason), ("blocked", "stopped"))
        self.assertEqual((env.names(), env.scans), (["scan_area"], 0))  # refusé par le moteur, rien exécuté

    def test_a_menu_or_no_scan_capability_refuses_before_any_input(self):
        for env, reason in ((FindEnv(world(), screen="coffre"), "unexpected_screen"),
                            (FindEnv(world(), scan=False), "scan_unavailable")):
            with self.subTest(reason):
                report = find(env, "tree").run()
                self.assertEqual((report.status, report.reason), ("blocked", reason))
                self.assertEqual(env.log, [])

    def test_a_refused_scan_is_blocked_and_never_resent(self):
        env = FindEnv(world(), refuse={"scan_area": Outcome("refused", "Capacité indisponible.", "precondition")})
        report = find(env, "tree").run()
        self.assertEqual(report.status, "blocked")
        self.assertEqual(env.names(), ["scan_area"])

    def test_cancel_at_a_step_boundary_keeps_the_coverage(self):
        env = FindEnv(world())
        run = find(env, "tree")
        run.step()
        run.step()
        report = run.abort("cancelled", close_menu=True)
        self.assertEqual(report.reason, "cancelled")
        self.assertIn("coverage", report.evidence)
        self.assertEqual(env.names(), ["scan_area"])


class DelegateFindTests(Fixture, unittest.TestCase):
    """``delegate`` avec ``criteria.goal`` ``find`` de bout en bout (vrai ``Engine``, vraie ``ManagedSession``, vrai
    ``ScreenGoalEnv``, serveurs ``json`` et ``mcp``) ; les autres buts restent inchangés (``test_sub_missions``)."""

    KIND = "json"

    def rig_with(self, voxels):
        config = find_config()
        return self.rig(sim=FindSimulation(config, self.clock, voxels=voxels, tags=TAGS), config=config)

    def test_a_find_goal_is_accepted_and_reports_the_block_found(self):
        for kind in ("json", "mcp"):
            with self.subTest(kind):
                self.database = self.database.with_name(f"{kind}.sqlite3")
                rig = self.rig_with(world().tree(96, 107))
                replies = self.serve(rig, [delegate(goal={"kind": "find", "resource": "tree", "seconds": 120}),
                                           *statuses(20)], kind)
                first = replies[0].value
                self.assertEqual(first["status"], "in_progress", replies[0].error)
                self.assertEqual(first["deadline_seconds"], 150)
                final = replies[-1].value
                self.assertEqual(final["status"], "succeeded", final)
                report = final["result"]["report"]
                self.assertEqual((report["status"], report["reason"]), ("succeeded", "found"))
                self.assertEqual(report["evidence"]["found"]["id"], OAK)
                self.assertEqual(rig.sim.scans, 1)
                self.assertEqual([name for name, _ in rig.sim.executed], ["scan_area"])

    def test_an_unknown_resource_is_refused_before_any_input(self):
        rig = self.rig_with(world())
        replies = self.serve(rig, [delegate(goal={"kind": "find", "resource": "unobtainium dust"})])
        self.assertIsNone(replies[0].value)
        self.assertEqual(rig.sim.executed, [])


if __name__ == "__main__":
    unittest.main()
