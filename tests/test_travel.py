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
from minecraftia.swim import Shore, exit_banks
from minecraftia.travel import (
    RETURN_MARGIN,
    DryTerrain,
    OutOfTime,
    Pace,
    _drowned,
    aim_cells,
    plan_trip,
    return_seconds,
    sight,
)
from minecraftia.water_map import DRY, EMPTY_FLUID, UNKNOWN, WATER
from travel_sim import START, STONE, WATER_ID, ZONE, RiverEnv, river

RIVER = river(104, 108)
BANK = (103.5, 65.0, 100.5)


def wall(env, x):
    for z in range(80, 122):
        for y in (65, 66):
            env.terrain.placed((x, y, z), STONE, 2.0)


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

    def test_a_cell_beside_a_flowing_water_already_looked_over_is_aimed_at_lower(self):
        """Vu en jeu : l'eau qui coule est plus basse qu'une source ; le regard passait au-dessus, sans fin."""
        env = RiverEnv(river(104, 108))
        cell, position = (104, 64, 100), (100.5, 65.0, 100.5)
        usual = aim_cells(env.terrain, position, [cell], env.fluids)
        env.fluids.observe((104, 64, 101), "minecraft:flowing_water", 2.0)
        lower = aim_cells(env.terrain, position, [cell], env.fluids)
        self.assertEqual((usual[1], lower[1]), ((cell,), (cell,)))
        self.assertEqual((len(usual[0]), len(set(lower[0]) - set(usual[0]))), (1, 3))
        self.assertEqual(aim_cells(env.terrain, position, [cell]), usual)

    def test_the_seen_floor_of_a_seen_water_is_never_a_step_down(self):
        """Le fond, vu à travers l'eau, se lit « vide au-dessus d'un bloc » : y descendre serait tomber dans l'eau."""
        env = RiverEnv(river(104, 108))
        feet = 104, 63, 100
        self.assertEqual((env.fluids.state(feet), env.terrain.classify(feet)), (UNKNOWN, "hole"))
        env.terrain.placed((104, 62, 100), STONE, 2.0)
        self.assertEqual((env.terrain.classify(feet), DryTerrain(env.terrain, env.fluids).classify(feet)),
                         ("walkable", "hole"))
        env.terrain.placed((104, 64, 100), STONE, 3.0)
        self.assertEqual(_drowned(env.terrain, env.fluids, feet), True)  # eau lue dans ce bloc même : en désaccord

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

    def test_a_doubtful_far_bank_is_aimed_at_first_then_only_tried(self):
        """Changé : « si le seul doute porte sur la case des pieds, accepte-la comme sortie à essayer »."""
        env = RiverEnv(RIVER, position=BANK, unreadable={(109, z) for z in range(80, 122)})
        trip = plan(env, position=BANK)
        self.assertEqual((trip.action[0], trip.aims), ("scan_area", ((109, 64, 100),)))
        trip = plan(env, position=BANK, guess=False)
        self.assertEqual((trip.action, trip.exit), (("enter_water", [104, 100]), (109, 65, 100)))
        proven = plan(RiverEnv(RIVER, position=BANK), position=BANK, guess=False)
        self.assertAlmostEqual(trip.seconds - proven.seconds, Pace().doubt)  # une berge sûre passe devant

    def test_a_doubtful_bank_needs_a_return_bank(self):
        env = RiverEnv(RIVER, unreadable=river(80, 103) | river(109, 121))
        afloat = (106.5, 64.2, 100.5)
        with self.assertRaises(Uncertain):
            plan(env, position=afloat, wet=True)
        entry = Shore((104, 64, 100), (103, 65, 100), "entry")
        for entries, columns in (((), []), ((entry,), [(103, 100), (109, 100)])):
            shores = exit_banks(env.terrain, env.fluids, afloat, 64, entries)
            self.assertEqual([shore.column for shore in shores if shore.column[1] == 100], columns)
            self.assertEqual(return_seconds(env.terrain, env.fluids, afloat, entries) is None, not entries)
        trip = plan(env, position=(108.5, 64.2, 100.5), wet=True, entries=(entry,))
        self.assertEqual((trip.action, trip.exit), (("leave_water", [109, 100]), (109, 65, 100)))

    def test_a_missed_bank_is_not_tried_again(self):
        env = RiverEnv(RIVER, position=BANK)
        trip = plan(env, position=BANK, barred={(109, 65, 100)})
        self.assertNotEqual(trip.exit, (109, 65, 100))

    def test_confirmed_banks_come_before_doubtful_ones_of_the_same_height(self):
        env = RiverEnv(RIVER, unreadable={(109, z) for z in range(80, 122)})
        here = (108.5, 64.2, 100.5)
        shores = exit_banks(env.terrain, env.fluids, here, 64)
        self.assertEqual((shores[0].column[0], shores[-1].source), (103, "doubtful"))
        self.assertEqual(exit_banks(env.terrain, env.fluids, here, 64, first=(109, 100))[0].column, (109, 100))

    def test_water_is_not_guessed_along_a_seen_bank(self):
        """Vu en jeu : la berge d'en face vue sur une rangée, le trajet cherchait de l'eau dans la rangée voisine, deux
        regards de 4 à 5 s, au lieu d'aborder droit devant."""
        env = RiverEnv(RIVER, position=(106.5, 64.0, 100.5))
        for x in range(107, 116):
            for z in range(80, 122):
                for y in (64, 65, 66):
                    if (x, y, z) != (109, 64, 100):  # le bloc de la berge est la seule case vue
                        env.terrain.cells.pop((x, y, z), None)
                        env.fluids.cells.pop((x, y, z), None)
        trip = plan(env, position=(106.5, 64.0, 100.5), wet=True, explore=300.0,
                    entries=[Shore((104, 64, 100), (103, 65, 100))])
        self.assertEqual(trip.action[0], "look_afloat")
        self.assertEqual({cell[2] for cell in trip.aims}, {100}, trip)

    def test_a_higher_far_bank_is_refused_when_the_exit_would_go_back(self):
        env = RiverEnv(RIVER)
        for z in range(80, 122):
            env.terrain.placed((109, 65, z), STONE, 2.0)
        with self.assertRaises(Uncertain):  # ``leave_water`` préfère la berge au ras de l'eau : celle du départ
            plan(env)


class SearchTests(unittest.TestCase):
    def test_a_search_goes_through_the_water_only_to_a_bank_with_a_return(self):
        env = RiverEnv(river(104, 106) | river(110, 112))
        wall(env, 113)  # seconde rive fermée : une berge au seul doute des pieds serait essayée depuis A4
        with self.assertRaises(Uncertain):
            plan(env, (116, 65, 100), guess=False)
        trip = plan(env, (116, 65, 100), guess=False, search=True)
        self.assertTrue(trip.search)
        self.assertEqual((trip.modes, trip.action), (("walk", "swim", "walk"), ("walk_segment", [103, 100])))


class ExploreTests(unittest.TestCase):
    """Lac plus large que le regard : avancer dans l'eau vue, regarder, garder le temps du retour."""

    def lake(self, position, *, seen):
        env = RiverEnv(river(90, 108), position=position, fluids=False)
        for x in range(80, seen + 1):
            for z in range(80, 122):
                wet = (x, z) in env.water
                env.fluids.observe((x, 64 if wet else 65, z), WATER_ID if wet else EMPTY_FLUID, 1.0)
                env.fluids.observe((x, 65, z), EMPTY_FLUID, 1.0)
        return env

    def test_the_water_is_entered_only_with_an_observation_and_the_time_to_return(self):
        shore = (89.5, 65.0, 100.5)
        env = self.lake(shore, seen=104)  # 105 est à plus de quinze blocs : aucun regard d'ici ne prouve une eau
        self.assertIsNone(sight(shore, (105, 64, 100), 64.94))
        trip = plan(env, position=shore, explore=100.0)
        self.assertEqual((trip.action, trip.search), (("enter_water", [90, 100]), True))
        with self.assertRaises(OutOfTime):
            plan(env, position=shore, explore=30.0)
        with self.assertRaises(Uncertain) as caught:  # observation depuis la surface non offerte
            plan(env, position=shore)
        self.assertNotIsInstance(caught.exception, OutOfTime)

    def test_seen_water_is_never_left_for_water_as_near_but_unseen(self):
        """Défaut de ``b33d8b6`` : une case douteuse coûtait moins qu'une case vue, les regards passaient d'une rangée
        à l'autre et le joueur ne quittait jamais la rive."""
        shore = (87.5, 65.0, 100.5)
        env = self.lake(shore, seen=89)
        for x in range(90, 96):  # une seule rangée d'eau vue
            env.fluids.observe((x, 64, 100), WATER_ID, 1.0)
            env.fluids.observe((x, 65, 100), EMPTY_FLUID, 1.0)
        self.assertEqual(plan(env, position=shore, explore=100.0).action, ("walk_segment", [89, 100]))

    def test_a_scan_also_proves_the_ground_under_the_player(self):
        env = RiverEnv(RIVER, position=BANK, fluids=False)
        name, targets = plan(env, position=BANK).action
        self.assertEqual(name, "scan_area")
        env.propose(name, {"targets": targets, "water": True})
        self.assertEqual(env.fluids.state((103, 65, 100)), DRY)

    def test_without_walking_no_trip_counts_on_a_side_bank(self):
        env = RiverEnv(river(101, 109, range(99, 102)))
        afloat = (107.5, 64.2, 100.5)
        self.assertEqual(plan(env, (107, 65, 98), afloat, wet=True).exit, (107, 65, 98))
        with self.assertRaises(Uncertain):
            plan(env, (107, 65, 95), afloat, wet=True, modes=("swim",))
        self.assertEqual(plan(env, (107, 65, 95), afloat, wet=True).exit, (107, 65, 98))

    def test_a_swimmer_advances_then_looks_then_turns_back_in_time(self):
        env = self.lake((91.5, 64.2, 100.5), seen=97)
        for position, explore, action in (((91.5, 64.2, 100.5), 100.0, "swim_segment"),
                                          ((97.5, 64.2, 100.5), 100.0, "look_afloat")):
            with self.subTest(action):
                self.assertEqual(plan(env, position=position, wet=True, explore=explore).action[0], action)
                home = return_seconds(env.terrain, env.fluids, position)
                with self.assertRaises(OutOfTime):  # le retour et sa marge, sans le pas suivant
                    plan(env, position=position, wet=True, explore=home + RETURN_MARGIN)
        self.assertEqual(plan(env, position=(91.5, 64.2, 100.5), wet=True, explore=100.0).action[1], [97, 100])

    def test_a_diagonal_past_a_doubtful_cell_is_looked_at_instead_of_turning_back(self):
        """Vu en jeu : la berge d'en face prouvée à une diagonale, le nageur repartait vers celle d'entrée."""
        afloat = (107.5, 64.2, 100.5)
        env = RiverEnv(river(90, 108), position=afloat, fluids=False)
        for x, z in [*((x, 100) for x in range(85, 108)), (108, 101), (109, 101), (110, 101)]:
            wet = (x, z) in env.water
            env.fluids.observe((x, 64, z), WATER_ID if wet else EMPTY_FLUID, 1.0)
            env.fluids.observe((x, 65, z), EMPTY_FLUID, 1.0)
        action, targets = plan(env, (112, 65, 101), afloat, wet=True, explore=100.0).action
        self.assertEqual(action, "look_afloat")
        self.assertTrue({(107, 101), (108, 100)} & {(x, z) for x, _, z in targets}, targets)

    def test_without_a_return_bank_nothing_is_searched_from_the_water(self):
        env = self.lake((97.5, 64.2, 100.5), seen=97)
        for z in range(80, 122):
            env.terrain.placed((89, 66, z), STONE, 2.0)
        with self.assertRaises(Uncertain) as caught:
            plan(env, position=(97.5, 64.2, 100.5), wet=True, explore=600.0)
        self.assertNotIsInstance(caught.exception, OutOfTime)


if __name__ == "__main__":
    unittest.main()
