"""Monument sous-marin, décisions pures (``minecraftia.monument``) et format du but : SUB-06. Aucune entrée."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from minecraftia.breath_trip import TOO_OLD, Effect, time_refusal
from minecraftia.effects import DIVE_MARGIN
from minecraftia.goals import GOAL_KINDS, parse_goal
from minecraftia.mcp import GOAL
from minecraftia.monument import (
    ADMIT_SECONDS,
    ENTER_SECONDS,
    FIGHT_SECONDS,
    PRESS_SECONDS,
    break_stay,
    entry_water,
    guard_stay,
    ordered,
    plan_raid,
    recognize,
    site_refusal,
    stays,
    sweep,
)
from minecraftia.monument_run import parse_monument_goal
from minecraftia.state import Uncertain
from minecraftia.swim import SwimRefused
from monument_sim import BRICKS, ENTRY, LOW, PRISMARINE, STAND, TOP, MonumentWorld, chart
from test_screen_swim import CONFIG
from water_sim import STONE

WATER = (100, 64, 100)
BLOCKS = ((TOP, PRISMARINE), (LOW, PRISMARINE))
MONUMENT = {"kind": "monument", "entry": list(ENTRY), "stand": list(STAND),
            "blocks": [{"at": list(TOP), "block": PRISMARINE}, {"at": list(LOW), "block": PRISMARINE}]}


class SiteCase(unittest.TestCase):
    def setUp(self):
        self.terrain, self.fluids = chart(MonumentWorld(lambda: 0.0, (99.5, 65.0, 100.5), codes={}, attack=1))


class SiteTests(SiteCase):
    def test_a_monument_is_recognised_by_enough_blocks_of_two_kinds(self):
        self.assertEqual(recognize(self.terrain, STAND), {"ok": True, "count": 6, "kinds": [PRISMARINE, BRICKS]})
        self.assertFalse(recognize(self.terrain, (STAND[0] + 40, 63, 100))["ok"])
        self.terrain.placed(LOW, STONE, 2.0)  # un bloc de moins
        self.assertFalse(recognize(self.terrain, STAND)["ok"])

    def test_one_kind_or_a_doubtful_block_does_not_count(self):
        for cell in ((103, 65, 100), (102, 65, 100)):
            self.terrain.placed(cell, PRISMARINE, 2.0)
        self.assertFalse(recognize(self.terrain, STAND)["ok"])
        self.setUp()
        self.terrain.observe(TOP, "empty", None, 2.0, "probe")  # vu vide depuis : douteux
        self.assertEqual(recognize(self.terrain, STAND)["count"], 5)

    def test_the_floor_and_the_blocks_must_have_been_read(self):
        self.assertIsNone(site_refusal(self.terrain, STAND, BLOCKS))
        self.assertEqual(site_refusal(self.terrain, STAND, ((TOP, BRICKS),)), "block_mismatch")
        del self.terrain.cells[TOP]
        self.assertEqual(site_refusal(self.terrain, STAND, BLOCKS), "block_unseen")
        self.terrain.cleared((103, 62, 100), 2.0)
        self.assertEqual(site_refusal(self.terrain, STAND, ()), "no_floor")

    def test_the_water_of_the_entry_is_deep_enough(self):
        self.assertEqual(entry_water(self.terrain, self.fluids, ENTRY, STAND), WATER)
        self.terrain.placed((100, 63, 100), STONE, 2.0)
        self.assertIsNone(entry_water(self.terrain, self.fluids, ENTRY, STAND))

    def test_the_upper_block_comes_first_and_the_sweep_goes_all_round(self):
        self.assertEqual(ordered(BLOCKS[::-1]), BLOCKS)
        found = sweep(170.0)
        self.assertEqual((found[0], len(found), len(set(found))), ((170.0, 0.0), 36, 36))
        self.assertTrue(all(-180 <= yaw < 180 for yaw, _ in found))


class TimeTests(SiteCase):
    def plan(self, count=2, guarded=True, **options):
        return plan_raid(self.terrain, self.fluids, WATER, STAND, count, guarded, **options)

    def test_every_press_and_every_fight_is_inside_its_announced_stay(self):
        self.assertGreater(break_stay().blind, PRESS_SECONDS)
        self.assertGreater(guard_stay().blind, ADMIT_SECONDS + FIGHT_SECONDS)
        self.assertEqual([stay.name for stay in stays(2, True)], ["guardians", "break", "break"])
        self.assertEqual([stay.name for stay in stays(1, False)], ["break"])

    def test_the_effect_asked_for_covers_the_whole_trip(self):
        found = self.plan()
        left = found.seconds - ENTER_SECONDS  # ce qui reste, marge de 10 s déjà retirée, au début du trajet

        def refusal(seconds):
            return time_refusal(Effect(seconds, 1000.0, 0.0), 0.0, 6.0 + found.trip.out, stays(2, True),
                                found.trip.back)
        self.assertEqual(found.count, 2)
        self.assertIsNone(refusal(left))
        self.assertIsNotNone(refusal(left - 1.5))
        self.assertGreater(found.seconds, DIVE_MARGIN)

    def test_a_trip_takes_only_the_blocks_that_fit(self):
        self.assertEqual((self.plan(8).count, self.plan(8, guarded=False).count), (3, 5))

    def test_a_trip_that_cannot_hold_one_block_or_has_no_way_is_refused(self):
        self.fluids.cells.pop((102, 64, 100))
        with self.assertRaises(SwimRefused) as caught:
            self.plan()
        self.assertEqual(caught.exception.code, "no_known_way")
        self.setUp()
        with self.assertRaises(SwimRefused) as caught:
            self.plan(allowed=lambda cell: cell != STAND)
        self.assertEqual(caught.exception.code, "out_of_zone")

    def test_the_age_of_the_duration_read_is_what_bounds_the_blocks(self):
        found = self.plan(3)
        effect = Effect(10_000.0, 120.0 - ENTER_SECONDS, 0.0)
        self.assertEqual(time_refusal(effect, 0.0, 6.0 + found.trip.out, stays(4, True), found.trip.back), TOO_OLD)


class FormatTests(unittest.TestCase):
    def test_a_whole_request(self):
        goal = parse_monument_goal({**MONUMENT, "guardians": False, "tool": "diamond_pickaxe", "seconds": 300}, CONFIG)
        self.assertEqual((goal.entry, goal.stand, goal.guardians, goal.tool, goal.seconds),
                         (ENTRY, STAND, False, "minecraft:diamond_pickaxe", 300))
        self.assertEqual(goal.blocks, ((TOP, PRISMARINE, PRISMARINE), (LOW, PRISMARINE, PRISMARINE)))
        self.assertTrue(parse_monument_goal(MONUMENT, CONFIG).guardians)

    def test_everything_else_is_refused_with_its_reason(self):
        def one(**block):
            return [{"at": list(TOP), "block": PRISMARINE, **block}]
        for changes, words in (({"entry": [1, 2]}, "entry"), ({"stand": [103.0, 63, 100]}, "stand"),
                               ({"stand": [300, 63, 100], "blocks": one(at=[301, 63, 100])}, "zone"),
                               ({"blocks": []}, "blocks"), ({"blocks": one() * 9}, "blocks"),
                               ({"blocks": one() * 2}, "deux fois"), ({"blocks": one(at=[105, 64, 100])}, "voisine"),
                               ({"blocks": one(at=[104, 62, 100])}, "voisine"),
                               ({"blocks": one(at=[103, 64, 100])}, "voisine"),
                               ({"blocks": one(count=2)}, "chaque bloc"), ({"guardians": 1}, "guardians"),
                               ({"seconds": 10}, "seconds"), ({"boat": True}, "inconnues")):
            with self.subTest(changes), self.assertRaisesRegex(Uncertain, words):
                parse_monument_goal({**MONUMENT, **changes}, CONFIG)

    def test_the_manager_can_neither_see_nor_ask_for_it(self):
        self.assertNotIn("monument", GOAL_KINDS)
        self.assertNotIn("monument", GOAL["properties"]["kind"]["enum"])
        with self.assertRaisesRegex(Uncertain, "kind"):
            parse_goal(MONUMENT, CONFIG)


if __name__ == "__main__":
    unittest.main()
