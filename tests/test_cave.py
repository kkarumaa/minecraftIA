"""Grottes noyées, décisions pures (``minecraftia.cave``) : SUB-04. Cartes de ``cave_sim``, aucune entrée."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from cave_sim import CaveWorld
from minecraftia.bubbles import CALM, column_kind
from minecraftia.cave import (
    FALSE_POCKET,
    PROVEN,
    AirProof,
    CaveLimits,
    Guide,
    back_time,
    body_refusal,
    make_passage,
    plan_cave,
    way_back,
    way_refusal,
)
from minecraftia.state import Uncertain
from minecraftia.swim import SwimReading, SwimRefused, surface_level
from minecraftia.water_map import EMPTY_FLUID
from water_sim import STONE, WATER_ID

LEVEL = 64
HOME = (100, LEVEL, 100)
LAVA = "minecraft:lava"


def cave(*pockets, width=(100,), depth=2):
    """``(eau, air)`` : bassin de départ en x = 100, galerie de deux blocs de haut, poches d'un bloc d'air."""
    end = max(pockets)
    wet = {(x, y, z) for x in range(100, end + 1) for z in width for y in range(LEVEL + 1 - depth, LEVEL + 1)}
    air = {(100, y, 100) for y in range(LEVEL + 1, LEVEL + 5)} | {(x, LEVEL + 1, 100) for x in pockets}
    return wet, air


def line(start, end):
    step = 1 if end >= start else -1
    return tuple((x, LEVEL - 1, 100) for x in range(start, end + step, step))


class CaveCase(unittest.TestCase):
    def maps(self, *pockets, **options):
        wet, air = cave(*pockets, **options)
        self.terrain, self.fluids = CaveWorld(lambda: 0.0, wet, air, (100.5, 64.2, 100.5)).maps()

    def plan(self, to, seconds=8, **options):
        return plan_cave(self.terrain, self.fluids, HOME, (to, LEVEL, 100), seconds, **options)

    def refused(self, code, to, seconds=8, **options):
        with self.assertRaises(SwimRefused) as caught:
            self.plan(to, seconds, **options)
        self.assertEqual(caught.exception.code, code)


class PlanTests(CaveCase):
    def test_a_far_pocket_is_reached_by_the_ones_between(self):
        self.maps(102, 105)
        route = self.plan(105)
        self.assertEqual([leg.goal[0] for leg in route], [102, 105])
        self.assertEqual(route[1].home, route[0].goal)
        self.assertEqual(route[0].cells, line(100, 102))

    def test_the_surface_next_to_the_start_is_not_a_stop_on_the_way(self):
        """Vu en jeu : un bloc de trajet ne fait pas baisser l'air, donc rien n'y prouverait l'air."""
        self.maps(101, 105)
        self.refused("dive_too_long", 105)
        self.assertEqual([leg.goal[0] for leg in self.plan(105, 10)], [105])
        self.refused("pocket_too_close", 101)

    def test_out_check_and_back_fit_in_the_time_admitted(self):
        for pocket, seconds, fits in ((104, 8, True), (105, 8, False), (105, 10, True), (106, 10, False)):
            with self.subTest(pocket=pocket, seconds=seconds):
                self.maps(pocket)
                if fits:
                    self.assertLessEqual(self.plan(pocket, seconds)[0].seconds, seconds)
                else:
                    self.refused("dive_too_long", pocket, seconds)

    def test_every_term_counts_in_the_time_of_a_passage(self):
        passage = make_passage(HOME, (103, LEVEL, 100), line(100, 103))
        self.assertAlmostEqual(passage.seconds, passage.out + back_time(line(103, 100)))

    def test_every_cell_must_be_seen_open_and_safe(self):
        cases = (("no_known_way", lambda: self.fluids.cells.pop((101, LEVEL, 100))),
                 ("no_known_way", lambda: self.terrain.placed((101, LEVEL - 1, 100), STONE, 2.0)),
                 ("hazard_on_path", lambda: self.fluids.observe((103, LEVEL, 101), LAVA, 2.0)),
                 ("pocket_unknown", lambda: self.fluids.cells.pop((102, LEVEL + 1, 100))),
                 ("no_pocket", lambda: self.terrain.placed((102, LEVEL + 1, 100), STONE, 2.0)),
                 ("no_air_here", lambda: self.fluids.cells.pop((100, LEVEL + 1, 100))))
        for number, (code, change) in enumerate(cases):
            with self.subTest(number=number, code=code):
                self.maps(102)
                self.assertEqual(len(self.plan(102)), 1)
                change()
                self.refused(code, 102)

    def test_a_column_that_pulls_is_avoided(self):
        self.maps(102)
        self.assertEqual(column_kind(self.terrain, self.fluids, (101, 100), LEVEL), CALM)
        self.terrain.placed((101, LEVEL - 2, 100), "minecraft:magma_block", 2.0)
        self.refused("no_known_way", 102)

    def test_the_zone_and_the_place_itself(self):
        self.maps(102)
        self.refused("out_of_zone", 102, allowed=lambda cell: cell[0] < 102)
        self.refused("no_known_way", 102, allowed=lambda cell: cell[0] != 101)
        self.refused("already_there", 100)

    def test_invalid_limits(self):
        with self.assertRaises(Uncertain):
            CaveLimits(margin_seconds=0)


class WayTests(CaveCase):
    def test_the_time_to_keep_grows_with_the_way_travelled(self):
        self.maps(103)
        guide = Guide(line(100, 103), (103, LEVEL, 100), self.terrain, 0.0)
        near, far = guide.back((101.5, 63.1, 100.5)), guide.back((103.5, 63.1, 100.5))
        self.assertAlmostEqual(near, back_time(line(101, 100)))
        self.assertAlmostEqual(far - near, 2 / CaveLimits().speed)

    def test_every_term_of_the_way_back_is_counted(self):
        base = back_time(line(103, 100))
        for name in ("turn_seconds", "reverse_seconds", "margin_seconds", "rise"):
            with self.subTest(name):
                limits = CaveLimits(**{name: getattr(CaveLimits(), name) + 1.0})
                self.assertGreater(back_time(line(103, 100), limits), base + 0.4)
        down = ((100, 63, 100), (100, 62, 100))
        self.assertGreater(back_time(down, CaveLimits(release_seconds=1.5)), back_time(down) + 0.9)

    def test_a_cell_closed_or_forgotten_is_told(self):
        self.maps(102)
        self.assertIsNone(way_refusal(self.terrain, self.fluids, line(100, 102)))
        self.terrain.placed((101, LEVEL, 100), STONE, 2.0)
        self.assertEqual(way_refusal(self.terrain, self.fluids, line(100, 102)), "path_closed")

    def test_the_body_never_enters_an_unknown_cell(self):
        self.maps(102)
        self.assertIsNone(body_refusal(self.terrain, self.fluids, (101.5, 63.1, 100.5)))
        for y in (LEVEL - 1, LEVEL):
            del self.terrain.cells[(101, y, 101)]
        self.assertIsNone(body_refusal(self.terrain, self.fluids, (101.5, 63.1, 100.7)))
        self.assertEqual(body_refusal(self.terrain, self.fluids, (101.5, 63.1, 100.9)), "unseen_cell")

    def test_the_head_may_touch_an_unknown_cell_above_while_the_height_is_held(self):
        self.maps(102)
        for store in (self.terrain, self.fluids):
            store.cells.pop((101, LEVEL + 1, 100), None)
        self.assertIsNone(body_refusal(self.terrain, self.fluids, (101.5, LEVEL - 0.6, 100.5)))
        self.assertEqual(body_refusal(self.terrain, self.fluids, (101.5, LEVEL - 0.4, 100.5)), "unseen_cell")

    def test_the_way_back_is_the_way_travelled_then_a_detour_then_another_air(self):
        self.maps(103, width=(100, 101))
        leg = make_passage(HOME, (103, LEVEL, 100), line(100, 103))
        here = (102.5, 63.1, 100.5)
        self.assertEqual(way_back(self.terrain, self.fluids, leg, here), (line(102, 100), HOME))
        cells, air = way_back(self.terrain, self.fluids, leg, here, barred={(101, LEVEL - 1, 100)})
        self.assertEqual(air, HOME)
        self.assertNotIn((101, LEVEL - 1, 100), cells)
        for z in (100, 101):
            self.terrain.placed((101, LEVEL, z), STONE, 2.0)
        self.assertEqual(way_back(self.terrain, self.fluids, leg, here), (line(102, 103), leg.goal))
        self.terrain.placed((103, LEVEL, 100), STONE, 2.0)
        self.assertIsNone(way_back(self.terrain, self.fluids, leg, here))


class AirProofTests(unittest.TestCase):
    def feed(self, *readings, **options):
        """À la surface de départ, sauf ``pocket`` vrai."""
        proof = AirProof(0.0, **{"pocket": False, **options})
        return proof, [proof.step(SwimReading(at, (0, 0, 0), 0.0, 20, air)) for at, air in readings]

    def test_a_pocket_is_never_proven_by_air_that_stays_full(self):
        steady = [(step / 10, 20) for step in range(1, 601)]
        for before, dropped in ((20, False), (20, True), (None, False), (None, True), (16, True)):
            with self.subTest(before=before, dropped=dropped):
                proof, seen = self.feed(*steady, pocket=True, before=before, dropped=dropped)
                self.assertEqual((set(seen), proof.breathed), ({None}, False))
        self.assertIn(PROVEN, self.feed(*steady)[1])  # la surface de départ, elle, se prouve ainsi

    def test_a_pocket_is_proven_by_a_drop_then_a_rise(self):
        readings = (0.1, 17), (0.3, 18), (0.5, 20), (0.7, 20)
        self.assertEqual(self.feed(*readings, pocket=True, before=17, dropped=True)[1][-1], PROVEN)
        self.assertNotIn(PROVEN, self.feed(*readings, (9.0, 20), pocket=True, before=17)[1])

    def test_air_that_rises_to_full_is_proven(self):
        proof, seen = self.feed((0.1, 16), (0.3, 17), (0.9, 20), (1.1, 20))
        self.assertEqual(seen, [None, None, None, PROVEN])
        self.assertTrue(proof.breathed)

    def test_rising_air_that_is_not_full_is_not_enough(self):
        self.assertEqual(self.feed((0.1, 16), (0.3, 17), (5.0, 19))[1], [None] * 3)

    def test_air_that_falls_denies_the_pocket(self):
        proof, seen = self.feed((0.1, 17), (0.8, 16))
        self.assertEqual(seen[-1], FALSE_POCKET)
        self.assertFalse(proof.breathed)

    def test_a_single_step_back_while_the_air_rises_is_not_a_false_pocket(self):
        """Vu en jeu : 19, 20, 19, 20 en 0,1 s dans une vraie poche. Un recul qui dure ou grandit la dément."""
        rise = (0.1, 16), (0.4, 18), (0.7, 19), (0.74, 20), (0.78, 19)
        seen = self.feed(*rise, (0.82, 20), (0.95, 20), pocket=True, before=16, dropped=True)[1]
        self.assertEqual(seen, [None] * 6 + [PROVEN])
        for after in ((0.9, 18),), ((0.9, 19), (1.05, 19)):
            with self.subTest(after=after):
                proof, seen = self.feed(*rise, *after, pocket=True, before=16, dropped=True)
                self.assertEqual((seen[-1], proof.breathed), (FALSE_POCKET, False))

    def test_full_air_must_last_longer_than_a_dive_without_bubbles(self):
        self.assertEqual(self.feed((0.1, 20), (2.0, 20))[1], [None, None])
        self.assertEqual(self.feed((0.1, 20), (2.4, 20))[1][-1], PROVEN)
        self.assertEqual(self.feed((0.1, 20), (1.5, None), (2.4, 20))[1], [None] * 3)

    def test_the_rise_is_judged_from_the_last_air_read_under_water(self):
        for before, breathed in ((19, True), (18, True), (20, False), (16, False), (None, False)):
            with self.subTest(before=before):
                proof = AirProof(0.0, pocket=True, before=before, dropped=True)
                self.assertIsNone(proof.step(SwimReading(0.1, (0, 0, 0), 0.0, 20, 20)))
                self.assertEqual(proof.breathed, breathed)
                self.assertEqual(proof.step(SwimReading(0.3, (0, 0, 0), 0.0, 20, 20)), PROVEN if breathed else None)

    def test_a_rise_without_a_drop_read_under_water_proves_nothing(self):
        for dropped in (True, False):
            with self.subTest(dropped=dropped):
                proof = AirProof(0.0, pocket=True, before=18, dropped=dropped)
                seen = [proof.step(SwimReading(at, (0, 0, 0), 0.0, 20, air)) for at, air in ((0.1, 19), (0.3, 20),
                                                                                             (0.5, 20))]
                self.assertEqual((seen[-1], proof.breathed), (PROVEN if dropped else None, dropped))

    def test_the_bubbles_gone_at_zero_air_are_not_a_rise(self):
        proof, seen = self.feed((0.1, 1), (0.8, 20), (1.0, 20))
        self.assertEqual((seen, proof.breathed), ([None] * 3, False))


class StackedSurfaceTests(unittest.TestCase):
    def test_the_surface_of_the_pocket_is_not_the_one_of_the_lake_above(self):
        wet = {(100, y, 100) for y in (60, 61, 64)}
        air = {(100, 62, 100), (100, 65, 100)}
        terrain, fluids = CaveWorld(lambda: 0.0, wet, air, (100.5, 60.4, 100.5)).maps()
        self.assertEqual(surface_level(terrain, fluids, (100.5, 60.4, 100.5)), 61)
        self.assertEqual(surface_level(terrain, fluids, (100.5, 64.2, 100.5)), 64)
        fluids.observe((100, 63, 100), WATER_ID, 2.0)
        fluids.observe((100, 62, 100), EMPTY_FLUID, 2.0)
        self.assertEqual(surface_level(terrain, fluids, (100.5, 60.4, 100.5)), 61)


if __name__ == "__main__":
    unittest.main()
