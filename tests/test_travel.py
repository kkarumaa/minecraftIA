"""Choix du trajet (``minecraftia.travel``, BUT-02 à BUT-04) : durées comparées, cases douteuses, berges, recherche.
Module pur, cartes de ``travel_sim`` ; aucune fenêtre, aucune entrée réelle."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from minecraftia.route import next_move
from minecraftia.state import Uncertain
from minecraftia.travel import Pace, plan_trip, sight
from minecraftia.water_map import DRY, WATER
from travel_sim import START, STONE, WATER_ID, ZONE, RiverEnv, river

RIVER = river(104, 108)
BANK = (103.5, 65.0, 100.5)


def plan(env, at=(112, 65, 100), position=START, **options):
    column = (at[0] + 0.5, float(at[1]), at[2] + 0.5)
    return plan_trip(env.terrain, env.fluids, position, at, reach=0.0, arrive=lambda point: point == column,
                     contains=lambda point: ZONE.contains(point, 0.5), **options)


class DurationTests(unittest.TestCase):
    def test_the_estimated_time_decides_and_is_deterministic(self):
        env = RiverEnv(river(104, 108, range(90, 111)))
        slow, quick = plan(env), plan(env, pace=Pace(enter=0.1, leave=0.1, leg=0.1))
        self.assertEqual((slow.modes, quick.modes), (("walk",), ("walk", "swim", "walk")))
        self.assertGreater(slow.seconds, quick.seconds)
        self.assertEqual((slow, quick), (plan(env), plan(env, pace=Pace(enter=0.1, leave=0.1, leg=0.1))))

    def test_without_any_seen_water_the_step_is_the_one_of_next_move(self):
        env = RiverEnv(set())
        for z in range(98, 104):
            env.terrain.placed((105, 65, z), STONE, 2.0)
        for at in ((112, 65, 100), (95, 65, 107), (101, 65, 90)):
            with self.subTest(at):
                column = (at[0] + 0.5, 65.0, at[2] + 0.5)
                expected = next_move(env.terrain, START, at, reach=0.0, arrive=lambda point, c=column: point == c,
                                     contains=lambda point: ZONE.contains(point, 0.5))
                self.assertEqual(plan(env, at).action, expected)


class DoubtTests(unittest.TestCase):
    def test_a_look_chosen_by_sight_proves_the_water_and_its_surface(self):
        for z in range(97, 104):
            for x in range(104, 109):
                env = RiverEnv(RIVER, position=BANK, fluids=False)
                target = sight(BANK, (x, 64, z), 64.94)
                if z == 100:
                    self.assertIsNotNone(target, x)
                if target is not None:
                    with self.subTest(x=x, z=z, target=target):
                        env._look(target)
                        self.assertEqual((env.fluids.state((x, 64, z)), env.fluids.state((x, 65, z))), (WATER, DRY))

    def test_a_column_the_seen_water_may_flood_is_aimed_at_then_avoided(self):
        env = RiverEnv(set())
        for z in range(80, 122):  # rigole d'un bloc de profondeur, dont une seule case d'eau a été lue
            env.terrain.cleared((103, 64, z), 2.0)
        env.fluids.observe((103, 64, 99), WATER_ID, 2.0)
        here = (102.5, 65.0, 100.5)
        first = plan(env, (106, 65, 100), here)
        self.assertEqual((first.action[0], first.aims), ("scan_area", ((103, 63, 100),)))
        for options in ({"closed": {(103, 63, 100)}}, {"guess": False}):
            with self.subTest(options):
                self.assertEqual(plan(env, (106, 65, 100), here, **options).action[0], "walk_segment")

    def test_a_doubtful_far_bank_is_never_a_landing(self):
        env = RiverEnv(RIVER, position=BANK, unreadable={(109, z) for z in range(80, 122)})
        trip = plan(env, position=BANK)
        self.assertEqual((trip.action[0], trip.aims), ("scan_area", ((109, 64, 100),)))
        with self.assertRaises(Uncertain):
            plan(env, position=BANK, guess=False)

    def test_a_higher_far_bank_is_refused_when_the_exit_would_go_back(self):
        env = RiverEnv(RIVER)
        for z in range(80, 122):
            env.terrain.placed((109, 65, z), STONE, 2.0)
        with self.assertRaises(Uncertain):  # ``leave_water`` préfère la berge au ras de l'eau : celle du départ
            plan(env)


class SearchTests(unittest.TestCase):
    def test_a_search_goes_through_the_water_only_to_a_bank_with_a_return(self):
        far = {(x, z) for x in range(113, 122) for z in range(80, 122)}
        env = RiverEnv(river(104, 106) | river(110, 112), unreadable=far)
        with self.assertRaises(Uncertain):
            plan(env, (116, 65, 100), guess=False)
        trip = plan(env, (116, 65, 100), guess=False, search=True)
        self.assertTrue(trip.search)
        self.assertEqual((trip.modes, trip.action), (("walk", "swim", "walk"), ("walk_segment", [103, 100])))


if __name__ == "__main__":
    unittest.main()
