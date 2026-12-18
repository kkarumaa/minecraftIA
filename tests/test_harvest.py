"""But ``harvest`` (docs/monde-recolter.md) : décisions pures de ``minecraftia.harvest`` (analyse du but, ordre et
sûreté des candidats, permission spatiale, apprentissage d'une série). Aucune lecture, aucune entrée."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.block_break import parse_breaking, permits
from minecraftia.harvest import (
    MAX_BLOCKS,
    HarvestGoal,
    HarvestPlan,
    eye_distance,
    neighbours,
    parse_harvest_goal,
    place_permitted,
    player_columns,
    refusal_code,
    screen_candidate,
    series_learning,
    unsafe,
)
from minecraftia.state import Uncertain, Zone
from minecraftia.terrain import TerrainMap

LOG = "minecraft:oak_log"
ZONE = Zone((100.5, 65.0, 100.5), (93, 62, 93), (112, 76, 112), 20, 2)
CONFIG = SimpleNamespace(zone=ZONE)
AT = (104, 65, 100)


def perms(**breaking):
    breaking.setdefault("blocks", [LOG])
    return parse_breaking({"breaking": breaking}, ZONE, ((102, 65, 100),))


class ParseTests(unittest.TestCase):
    def test_defaults_and_normalisation(self):
        goal = parse_harvest_goal({"kind": "harvest", "at": list(AT), "block": "oak_log"}, CONFIG)
        self.assertEqual(goal, HarvestGoal(AT, LOG, "column", 8, True, True))
        self.assertEqual(goal.max_probes, 24)

    def test_invalid_goals_are_refused_with_a_reason(self):
        base = {"kind": "harvest", "at": list(AT), "block": LOG}
        for change in ({"at": [1, 2]}, {"at": [1.5, 2, 3]}, {"block": ""}, {"block": "Oak Log"},
                       {"shape": "sphere"}, {"max_blocks": 0}, {"max_blocks": MAX_BLOCKS + 1},
                       {"max_blocks": True}, {"collect": "yes"}, {"tool": 1}, {"extra": 1},
                       {"at": [200, 65, 100]}, {"kind": "collect_drops"}):
            with self.subTest(change=change), self.assertRaises(Uncertain):
                parse_harvest_goal({**base, **change}, CONFIG)
        self.assertEqual(parse_harvest_goal({**base, "max_blocks": MAX_BLOCKS}, CONFIG).max_blocks, 32)


class CandidateTests(unittest.TestCase):
    def test_neighbours_of_a_column_and_of_connected_blocks(self):
        self.assertEqual(neighbours(AT, "column"), [(104, 66, 100)])
        self.assertEqual(len(set(neighbours(AT, "connected"))), 6)
        self.assertIn((104, 64, 100), neighbours(AT, "connected"))

    def test_support_and_overhead_blocks_are_unsafe(self):
        feet = (100.5, 65.0, 100.5)
        self.assertEqual(unsafe((100, 64, 100), feet), "unsafe_support")
        self.assertEqual(unsafe((100, 67, 100), feet), "unsafe_overhead")
        self.assertEqual(unsafe((100, 70, 100), feet), "unsafe_overhead")  # sable ou gravier qui tomberait
        self.assertIsNone(unsafe((101, 64, 100), feet))
        self.assertIsNone(unsafe((100, 63, 100), feet))  # deux blocs plus bas : pas un appui
        # À cheval sur deux colonnes : les deux appuis sont protégés.
        edge = (100.9, 65.0, 100.5)
        self.assertEqual(player_columns(edge), {(100, 100), (101, 100)})
        self.assertEqual(unsafe((101, 64, 100), edge), "unsafe_support")
        # Demi-dalle : pieds à 65,5, le bloc 65 porte le joueur.
        self.assertEqual(unsafe((100, 65, 100), (100.5, 65.5, 100.5)), "unsafe_support")

    def test_the_spatial_permission_agrees_with_permits_for_an_allowed_id(self):
        permissions = perms(area={"min": [95, 62, 95], "max": [108, 72, 108]})
        for block in ((104, 65, 100), (102, 65, 100), (110, 65, 100), (94, 65, 94), (104, 75, 100)):
            with self.subTest(block=block):
                self.assertEqual(place_permitted(permissions, block)[0], permits(permissions, block, LOG)[0])
        self.assertEqual(place_permitted(permissions, (102, 65, 100)), (False, "station_protected"))
        self.assertEqual(place_permitted(None, AT), (False, "breaking_not_permitted"))
        radius = perms(radius=3)
        self.assertEqual(place_permitted(radius, (104, 65, 100))[1], "outside_area")

    def test_screen_candidate_uses_the_map_then_safety_permission_and_reach(self):
        terrain = TerrainMap()
        terrain.observe((103, 65, 100), "empty", None, 0.0, "probe")
        terrain.observe((105, 65, 100), "solid", "minecraft:oak_leaves", 0.0, "probe")
        options = {"permissions": perms(), "block_id": LOG, "terrain": terrain}
        feet = (102.5, 65.0, 100.5)
        self.assertEqual(screen_candidate((103, 65, 100), feet, **options)[0], "known_empty")
        self.assertEqual(screen_candidate((105, 65, 100), feet, **options),
                         ("not_same_block", {"source": "terrain", "seen": "minecraft:oak_leaves"}))
        self.assertEqual(screen_candidate((102, 64, 100), feet, **options)[0], "unsafe_support")
        self.assertEqual(screen_candidate((102, 65, 100), (100.5, 65.0, 100.5), **options),
                         ("not_permitted", {"code": "station_protected"}))
        self.assertEqual(screen_candidate((104, 71, 100), feet, **options)[0], "out_of_reach")
        self.assertIsNone(screen_candidate(AT, feet, **options))
        self.assertEqual(screen_candidate(AT, feet, permissions=perms(deny=[LOG]), block_id=LOG),
                         ("not_permitted", {"code": "block_denied"}))


class PlanTests(unittest.TestCase):
    def test_nearest_to_the_eye_first_then_lowest(self):
        plan = HarvestPlan(HarvestGoal(AT, LOG, "connected"))
        feet = (102.5, 65.0, 100.5)
        self.assertEqual(plan.next(feet), AT)
        plan.probes += 1
        plan.record_broken(AT)
        order = []
        while (candidate := plan.next(feet)) is not None:
            order.append(candidate)
        distances = [eye_distance(feet, block) for block in order]
        self.assertEqual(distances, sorted(distances))
        self.assertEqual(plan.ended, "no_candidate")
        self.assertEqual(len(order), 6)

    def test_bounds_on_blocks_and_probes(self):
        plan = HarvestPlan(HarvestGoal(AT, LOG, "column", max_blocks=1))
        plan.next((102.5, 65.0, 100.5))
        plan.record_broken(AT)
        self.assertIsNone(plan.next((102.5, 65.0, 100.5)))
        self.assertEqual(plan.ended, "max_blocks")
        self.assertEqual(plan.remaining(), [[104, 66, 100]])
        probes = HarvestPlan(HarvestGoal(AT, LOG, "column", max_blocks=1))
        probes.probes = 3
        self.assertIsNone(probes.next((102.5, 65.0, 100.5)))
        self.assertEqual(probes.ended, "probes_exhausted")

    def test_a_candidate_is_never_queued_twice_and_lowest_is_where_items_fall(self):
        plan = HarvestPlan(HarvestGoal(AT, LOG, "connected"))
        plan.next((102.5, 65.0, 100.5))
        plan.record_broken(AT)
        plan.record_broken((104, 64, 100))
        self.assertEqual(len(plan.frontier), len(set(plan.frontier)))
        self.assertNotIn(AT, plan.frontier)
        self.assertEqual(plan.lowest(), (104, 64, 100))

    def test_remaining_lists_unverified_closures_only(self):
        plan = HarvestPlan(HarvestGoal(AT, LOG))
        plan.next((102.5, 65.0, 100.5))
        plan.close((104, 66, 100), "obstructed", by=[103, 66, 100])
        plan.close((104, 67, 100), "not_same_block")
        self.assertEqual(plan.remaining(), [[104, 66, 100]])


class LearningTests(unittest.TestCase):
    KEY = ("1.20.6", LOG, "minecraft:wooden_axe")

    def test_a_single_block_follows_the_rule_of_a_lone_collect(self):
        self.assertEqual(series_learning(1, [self.KEY], {LOG: 1}), ({LOG: 1}, "single"))
        self.assertEqual(series_learning(1, [self.KEY], {}, nothing=True), ({}, "single_nothing"))

    def test_a_series_divides_its_gain_only_with_a_common_key(self):
        self.assertEqual(series_learning(4, [self.KEY] * 4, {LOG: 4}), ({LOG: 1}, "divided"))
        self.assertEqual(series_learning(4, [self.KEY] * 4, {LOG: 5})[1], "gain_not_divisible")
        other = ("1.20.6", LOG, "empty")
        self.assertEqual(series_learning(2, [self.KEY, other], {LOG: 2})[1], "keys_differ")
        self.assertEqual(series_learning(2, [self.KEY, None], {LOG: 2})[1], "keys_unknown")

    def test_a_series_never_learns_nothing(self):
        self.assertEqual(series_learning(3, [self.KEY] * 3, {}, nothing=True), (None, "series_nothing"))
        self.assertEqual(series_learning(0, [], {LOG: 1}), (None, "nothing_broken"))


class RefusalCodeTests(unittest.TestCase):
    def test_the_leading_code_is_read(self):
        self.assertEqual(refusal_code("block_mismatch : L'identifiant diffère."), "block_mismatch")
        self.assertEqual(refusal_code("target_obstructed : Un autre bloc."), "target_obstructed")
        self.assertEqual(refusal_code("Capacité indisponible dans cette session."), "")
        self.assertEqual(refusal_code(None), "")


if __name__ == "__main__":
    unittest.main()
