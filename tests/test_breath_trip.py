"""Trajet sous respiration aquatique, décisions pures (``minecraftia.breath_trip``) : SUB-01, SUB-04. Cartes de
``cave_sim``, aucune entrée."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from minecraftia.breath_trip import (
    ABSENT,
    ENDING,
    NO_WAY,
    SEARCH_BOUNDED,
    STAY_TOO_LONG,
    TOO_OLD,
    TOO_SHORT,
    UNSEEN,
    Effect,
    PlaceGuide,
    Stay,
    TripLimits,
    far_back,
    find_way,
    judge_effect,
    plan_trip,
    strayed,
    time_refusal,
)
from minecraftia.cave import search, travel_time
from minecraftia.effects import NIGHT_VISION, WATER_BREATHING, EffectBook
from minecraftia.state import Uncertain
from minecraftia.swim import SwimRefused
from minecraftia.water_config import DEFAULT_WATER
from test_cave import HOME, LEVEL, CaveCase, line

FEET = LEVEL - 1
LONG = Effect(1000.0, 1000.0, 0.0)


class EffectTests(unittest.TestCase):
    def book(self, seconds, at=0.0, name=WATER_BREATHING):
        book = EffectBook()
        book.note_panel({name: seconds}, at)
        return book

    def test_a_proven_effect_counts_until_ten_seconds_before_its_end(self):
        book = self.book(90.0)
        book.note_icons({WATER_BREATHING}, 20.0)
        effect, why = judge_effect(book, 20.1)
        self.assertIsNone(why)
        self.assertAlmostEqual(effect.end, 80.0)
        self.assertEqual((effect.fresh_until, effect.seen_at), (120.0, 20.0))

    def test_each_missing_proof_has_its_own_reason(self):
        self.assertEqual(judge_effect(EffectBook(), 0.0), (None, ABSENT))
        self.assertEqual(judge_effect(self.book(90.0, name=NIGHT_VISION), 0.1), (None, ABSENT))
        self.assertEqual(judge_effect(self.book(90.0), 0.6), (None, UNSEEN))
        self.assertEqual(judge_effect(self.book(10.0), 0.1), (None, ENDING))
        book = self.book(400.0)
        book.note_icons({WATER_BREATHING}, 121.0)
        self.assertEqual(judge_effect(book, 121.0), (None, TOO_OLD))

    def test_an_icon_that_comes_back_does_not_give_the_duration_back(self):
        book = self.book(90.0)
        book.note_icons((), 1.0)
        book.note_icons({WATER_BREATHING}, 1.1)
        self.assertEqual(judge_effect(book, 1.1), (None, ABSENT))


class TimeTests(unittest.TestCase):
    def refusal(self, now, *stays, ahead=0.0, back=5.0, fresh=1000.0):
        limits = TripLimits(margin_seconds=2.0)
        return time_refusal(Effect(100.0, fresh, 0.0), now, ahead, stays, back, limits)

    def test_only_the_return_and_its_margin_are_left(self):
        self.assertIsNone(self.refusal(92.9))
        self.assertEqual(self.refusal(93.1), TOO_SHORT)
        self.assertEqual(self.refusal(90.9, ahead=3.0), TOO_SHORT)

    def test_every_stay_counts_with_the_return_and_the_margin(self):
        watched = Stay("a", 10.0, blind=0.0)
        self.assertIsNone(self.refusal(72.9, watched, watched))
        self.assertEqual(self.refusal(73.1, watched, watched), STAY_TOO_LONG)

    def test_a_far_return_and_a_stay_without_a_look_are_bounded_by_the_effect_alone(self):
        self.assertIsNone(self.refusal(77.9, back=20.0))
        self.assertEqual(self.refusal(78.1, back=20.0), TOO_SHORT)
        self.assertIsNone(self.refusal(47.9, Stay("a", 30.0), back=20.0))
        self.assertEqual(self.refusal(48.1, Stay("a", 30.0), back=20.0), STAY_TOO_LONG)

    def test_the_duration_stays_recent_until_the_end_of_the_stays(self):
        self.assertIsNone(self.refusal(0.0, Stay("a", 10.0, blind=0.0), fresh=10.1))
        self.assertEqual(self.refusal(0.0, Stay("a", 10.0, blind=0.0), fresh=9.9), TOO_OLD)

    def test_a_stay_must_announce_a_valid_duration(self):
        self.assertEqual(Stay("a", 3.0).blind, 3.0)  # sans précision, l'effet n'est jamais relu pendant l'étape
        for arguments in (("a", 0), ("a", -1), ("a", float("inf")), ("a", None), ("", 1), ("a", 1, 2), ("a", 1, -1)):
            with self.subTest(arguments), self.assertRaises(Uncertain):
                Stay(*arguments)

    def test_invalid_limits(self):
        with self.assertRaises(Uncertain):
            TripLimits(margin_seconds=0)


class PlanTests(CaveCase):
    def plan(self, to, effect=LONG, stays=(), **options):
        return plan_trip(self.terrain, self.fluids, HOME, (to, FEET, 100), effect, 0.0, stays, **options)

    def refused(self, code, to, **options):
        with self.assertRaises(SwimRefused) as caught:
            self.plan(to, **options)
        self.assertEqual(caught.exception.code, code)

    def test_the_distance_is_bounded_by_the_effect_and_not_by_the_ordinary_air(self):
        for to in (110, 111, 125):
            with self.subTest(to=to):
                self.maps(to)
                plan, limits = self.plan(to), TripLimits()
                self.assertEqual(plan.cells, line(100, to))
                self.assertGreater(plan.airless, DEFAULT_WATER.max_dive_seconds)
                needed = limits.ready_seconds + plan.out + plan.back + limits.margin_seconds
                self.plan(to, effect=Effect(needed + 0.01, 1000.0, 0.0))
                self.refused(TOO_SHORT, to, effect=Effect(needed - 0.01, 1000.0, 0.0))
                recent = limits.ready_seconds + plan.out
                self.plan(to, effect=Effect(1000.0, recent + 0.01, 0.0))
                self.refused(TOO_OLD, to, effect=Effect(1000.0, recent - 0.01, 0.0))

    def lake(self, to=115):
        """Eau ouverte, sous un plafond : bien plus de cases que le chemin n'en demande."""
        self.maps(to, width=range(95, 106), depth=4)
        self.judged = []

    def zone(self, cell):
        self.judged.append(cell)
        return True

    def test_the_search_goes_straight_to_the_place_in_open_water(self):
        self.lake()
        self.assertEqual(self.plan(115, allowed=self.zone).cells, line(100, 115))
        self.assertLess(len(self.judged), 100)

    def test_a_search_stopped_by_its_bound_never_says_there_is_no_way(self):
        self.lake()

        def sealed(cell):
            return self.zone(cell) and cell[0] != 114
        self.refused(NO_WAY, 115, allowed=sealed)
        self.judged.clear()
        self.refused(SEARCH_BOUNDED, 115, allowed=sealed, limits=TripLimits(max_nodes=200))
        self.assertLessEqual(len(self.judged), 200 * 6 + 1)

    def test_the_search_is_bounded_by_the_duration_of_the_effect(self):
        self.lake()
        self.refused(TOO_SHORT, 115, allowed=self.zone, effect=Effect(20.0, 1000.0, 0.0))
        self.assertLess(len(self.judged), 100)

    def test_the_way_found_is_as_short_as_the_one_of_the_caves(self):
        self.maps(106, width=range(97, 104), depth=4)
        for y in range(LEVEL - 3, LEVEL + 1):
            for z in range(97, 103):
                self.terrain.placed((103, y, z), "minecraft:stone", 2.0)
        start = HOME[0], FEET, HOME[2]
        known = search(self.terrain, self.fluids, start, 1000.0)
        for to in ((105, LEVEL - 3, 100), (104, FEET, 98), (106, LEVEL - 2, 103), (102, LEVEL - 3, 97)):
            with self.subTest(to=to):
                cells, why = find_way(self.terrain, self.fluids, start, to, 1000.0, 24000)
                self.assertIsNone(why)
                self.assertEqual((cells[0], cells[-1]), (start, to))
                self.assertAlmostEqual(travel_time(cells), travel_time(known[to]))

    def test_out_stay_return_margin_and_preparation_fit_in_the_effect(self):
        self.maps(103)
        stay = Stay("a", 10.0, blind=0.0)
        plan, limits = self.plan(103, stays=[stay]), TripLimits()
        needed = limits.ready_seconds + plan.out + 10.0 + plan.back + limits.margin_seconds
        self.plan(103, stays=[stay], effect=Effect(needed + 0.01, 1000.0, 0.0))
        self.refused(STAY_TOO_LONG, 103, stays=[stay], effect=Effect(needed - 0.01, 1000.0, 0.0))
        self.refused(TOO_SHORT, 103, effect=Effect(needed - 10.01, 1000.0, 0.0))

    def test_every_cell_must_be_seen_open_and_known(self):
        cases = (("no_known_way", lambda: self.fluids.cells.pop((101, LEVEL, 100))),
                 ("unseen_on_path", lambda: self.fluids.cells.pop((103, LEVEL, 100))),
                 ("path_closed", lambda: self.terrain.placed((103, FEET, 100), "minecraft:stone", 2.0)),
                 ("hazard_on_path", lambda: self.fluids.observe((104, LEVEL, 100), "minecraft:lava", 2.0)),
                 ("no_air_here", lambda: self.fluids.cells.pop((100, LEVEL + 1, 100))))
        for code, change in cases:
            with self.subTest(code):
                self.maps(103)
                self.plan(103)
                change()
                self.refused(code, 103)

    def test_the_zone_and_the_place_itself(self):
        self.maps(103)
        self.refused("already_there", 100)
        self.refused("out_of_zone", 103, allowed=lambda cell: cell[0] < 103)
        self.refused("no_known_way", 103, allowed=lambda cell: cell[0] != 102)

    def test_the_return_planned_is_never_shorter_than_the_one_watched(self):
        self.maps(107)
        cells = line(100, 107)
        guide, worst = PlaceGuide(cells, HOME, self.terrain, 0.0), far_back(cells)
        for keys in ({"jump"}, {"sneak"}, set()):
            guide.keys = frozenset(keys)
            for step in range(71):
                for y in (62.9, 63.4, 64.2):
                    self.assertLessEqual(guide.back((100.5 + step / 10, y, 100.5)), worst + 1e-9)

    def test_on_a_far_winding_way_the_plan_is_never_more_optimistic_than_the_watch(self):
        """Joueur parti juste à temps, arrivé dans la durée prévue : la garde en route n'a rien à redire."""
        self.maps(103)
        cells = (*line(100, 110), (110, 62, 100), (110, 61, 100), *((110, 61, z) for z in range(101, 106)),
                 (110, 62, 105), *((x, 62, 105) for x in range(111, 121)))
        guide, worst, limits = PlaceGuide(cells, HOME, self.terrain, 0.0), far_back(cells), TripLimits()
        effect = Effect(worst + limits.margin_seconds, 1000.0, 0.0)
        for keys in ({"jump"}, {"sneak"}, set()):
            guide.keys = frozenset(keys)
            for x, y, z in cells:
                for dx, dy, dz in ((0, 0, 0), (0.9, 0, 0), (0, 0.9, 0), (0, 0, -0.9), (2, 2, 2)):
                    back = guide.back((x + 0.5 + dx, y + 0.1 + dy, z + 0.5 + dz))
                    self.assertLessEqual(back, worst + 1e-9)
                    self.assertIsNone(time_refusal(effect, -1e-6, 0.0, (), back))

    def test_a_player_away_from_the_place_is_told(self):
        place = (103, FEET, 100)
        self.assertFalse(strayed(place, (103.7, 63.0, 100.4)))
        self.assertTrue(strayed(place, (102.9, 63.0, 100.4)))
        self.assertTrue(strayed(place, (103.5, 61.9, 100.5)))


if __name__ == "__main__":
    unittest.main()
