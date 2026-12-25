"""Choix nage ou bateau et trajets en bateau (BUT-02, BUT-03, BUT-05, BAT-06, BAT-07) **en simulation** : monde et
durées de ``travel_sim``, issues du bateau au niveau du moteur. La physique est éprouvée par ``test_screen_sail``."""

import math
import sys
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from minecraftia.boat import SessionBoat, dock, place_refusal
from minecraftia.boat_rider import GRID
from minecraftia.engine import BOAT_ACTIONS
from minecraftia.goals import Outcome
from minecraftia.move_run import MoveRun, parse_move_goal
from minecraftia.sail import dock_point, dock_shore, lane_refusal
from minecraftia.state import Uncertain
from minecraftia.swim import center, flat, known_banks
from minecraftia.travel import BOAT, MODES, NAMED_BLOCK_SECONDS, SURVEY_LOOK_SECONDS, BoatPlan, Pace
from minecraftia.travel_run import MAX_RECOVERIES
from test_move_to_goal import CONFIG
from test_travel import plan
from travel_sim import LEVEL, STONE, RiverEnv, river

OAK, SEAT = "minecraft:oak_boat", LEVEL + 0.111
# C6 : le lac passe de 28 à 34 cases de large. ``Pace`` compte désormais les dix-huit regards de C5 (4,5 s) :
# à 28 cases, la nage est devenue la plus rapide. Seules les places changent ici, jamais les issues attendues.
WEST, EAST = (82.5, 65.0, 100.5), (119, 65, 100)
LAKE, BROOK = river(84, 117), river(104, 108)
ALL = (*MODES, BOAT)


def told(status, reason, in_boat, in_water=False, outcome="failed", code="action_failed"):
    return Outcome(outcome, f"{status} : {reason}", code,
                   {"boat": {"status": status, "reason": reason, "in_boat": in_boat, "in_water": in_water}})


class FerryEnv(RiverEnv):
    """``script`` accepte aussi des fonctions ``(env) -> Outcome``."""

    def __init__(self, water, *, carried=True, **options):
        super().__init__(water, **options)
        self.boat, self.carried, self.found = None, OAK if carried else None, None

    def boat_offered(self):
        return True

    def boat_carried(self):
        return self.carried

    def propose(self, name, args):
        if name not in BOAT_ACTIONS:
            return super().propose(name, args)
        self.log.append((name, args))
        self.clock += 4.0
        if self.script.get(name):
            found = self.script[name].pop(0)
            return found(self) if callable(found) else found
        return getattr(self, f"_{name}")(args)

    def done(self, status, in_boat):
        return told(status, status, in_boat, outcome="confirmed", code="")

    def _place_boat(self, args):
        at = tuple(args["at"])
        assert self.log[-2] == ("hold_item", {"item": OAK}) and self.boat is None
        assert place_refusal(self.terrain, self.fluids, self.position, at) is None
        self.boat, self.carried = SessionBoat(OAK, "minecraft:boat", at, center((at[0], at[2]))), None
        return self.done("placed", False)

    def _board_boat(self, args):
        self.boat = replace(self.boat, aboard=True)
        self.position = (self.boat.near[0], SEAT, self.boat.near[1])
        return self.done("boarded", True)

    def _sail_segment(self, args):
        column = tuple(args["to"])
        shore = dock_shore(known_banks(self.terrain, self.fluids, self.position, LEVEL), column, LEVEL, self.position)
        end = center(column) if shore is None else dock_point(shore)
        assert lane_refusal(self.terrain, self.fluids, self.position, end, LEVEL, shore=shore) is None
        self.position = (end[0], SEAT, end[1])
        self.boat = replace(self.boat, near=end)
        return self.done("arrived", True)

    def _leave_boat(self, args):
        shore, _ = dock(known_banks(self.terrain, self.fluids, self.position, LEVEL), self.position, LEVEL)
        self.position = (shore.feet[0] + 0.5, 65.0, shore.feet[2] + 0.5)
        self.boat = replace(self.boat, aboard=False)
        return self.done("landed", False)

    def _recover_boat(self, args):
        assert not self.boat.aboard
        self.boat, self.carried = None, OAK
        return self.done("recovered", False)

    def reconcile(self):
        self.log.append(("reconcile", {}))
        return self.found(self)

    def seat(self, x):
        """Joueur déjà assis dans le bateau de la session."""
        self.boat = SessionBoat(OAK, "minecraft:boat", (math.floor(x), LEVEL, 100), (x, 100.5), aboard=True)
        self.carried, self.position = None, (x, SEAT, 100.5)

    def throw(self):
        """Joueur tombé à l'eau : le bateau reste sur place."""
        self.boat = replace(self.boat, aboard=False, near=flat(self.position))
        self.position, self.afloat = (self.position[0], 64.3, self.position[2]), True


def move(env, at=EAST, seconds=400):
    return MoveRun(parse_move_goal({"kind": "move_to", "at": list(at), "seconds": seconds}, CONFIG), env).run()


class ChoiceTests(unittest.TestCase):
    def choose(self, water, position, at, boat=True):
        env = FerryEnv(water, position=position)
        options = {"boat": BoatPlan(), "modes": ALL} if boat else {}
        found = plan(env, at, position, **options)
        self.assertEqual(found, plan(env, at, position, **options))  # déterministe
        return found

    def test_a_long_crossing_takes_the_boat_a_short_one_swims(self):
        self.assertEqual(self.choose(LAKE, WEST, EAST).modes, ("walk", "boat", "walk"))
        self.assertEqual(self.choose(BROOK, (100.5, 65.0, 100.5), (112, 65, 100)).modes, ("walk", "swim", "walk"))

    def test_without_a_boat_the_long_crossing_swims(self):
        found = self.choose(LAKE, WEST, EAST, boat=False)
        self.assertEqual(found.modes, ("walk", "swim", "walk"))
        self.assertGreater(found.seconds, self.choose(LAKE, WEST, EAST).seconds)

    def test_a_faster_way_round_wins_over_both(self):
        pond = river(88, 115, range(98, 103))
        self.assertEqual(self.choose(pond, WEST, EAST).modes, ("walk",))

    def test_placing_boarding_leaving_and_recovering_are_counted(self):
        env = FerryEnv(LAKE, position=WEST)
        boat = plan(env, EAST, WEST, boat=BoatPlan(), modes=ALL)
        berth = plan(env, EAST, WEST, boat=BoatPlan((86, LEVEL, 100)), modes=ALL)
        self.assertAlmostEqual(boat.seconds - berth.seconds, Pace().launch, delta=0.5)  # déjà posé
        pace = Pace()
        fixed = pace.launch + pace.board + pace.unboard + pace.recover + 2 * pace.survey
        self.assertGreater(boat.seconds, fixed + 20 * pace.sail)

    def test_the_looks_at_the_seat_are_counted_when_boarding_and_when_recovering(self):
        """C5 examine neuf points de la coque à l'embarquement, puis à la reprise ; le seuil nage/bateau en dépend."""
        env = FerryEnv(LAKE, position=WEST)
        counted, before = (plan(env, EAST, WEST, boat=BoatPlan(), modes=ALL, pace=pace) for pace in (
            Pace(), Pace(survey=0.0)))
        self.assertEqual(Pace().survey, len(GRID) * SURVEY_LOOK_SECONDS)
        self.assertAlmostEqual(counted.seconds - before.seconds, 2 * 9 * SURVEY_LOOK_SECONDS)
        narrow = FerryEnv(river(88, 102), position=(85.5, 65.0, 100.5))
        for pace, moyen in ((Pace(survey=0.0), "boat"), (Pace(), "swim")):
            with self.subTest(moyen):
                found = plan(narrow, (118, 65, 100), (85.5, 65.0, 100.5), boat=BoatPlan(), modes=ALL, pace=pace)
                self.assertEqual(found.modes, ("walk", moyen, "walk"))

    def test_naming_the_block_before_a_click_is_counted(self):
        """C9 : une lecture réduite à la pose, à l'embarquement (et une lecture complète de plus) et au coffre."""
        env = FerryEnv(LAKE, position=WEST)
        counted, before = (plan(env, EAST, WEST, boat=BoatPlan(), modes=ALL, pace=pace) for pace in (
            Pace(), Pace(launch=1.4, board=1.4)))
        self.assertEqual(counted.modes, before.modes)
        self.assertAlmostEqual(counted.seconds - before.seconds, 3 * NAMED_BLOCK_SECONDS)
        self.assertAlmostEqual(Pace().chest - 8.0, NAMED_BLOCK_SECONDS)

    def test_the_reading_of_the_chest_is_counted(self):
        env = FerryEnv(LAKE, position=WEST)
        pace = Pace(swim=5.0)  # nage écartée : seul le coût du coffre change
        plain, chest = (plan(env, EAST, WEST, boat=BoatPlan(chest=chest), modes=ALL, pace=pace)
                        for chest in (False, True))
        self.assertAlmostEqual(chest.seconds - plain.seconds, pace.chest)

    def test_a_boat_needs_seen_water_on_every_side(self):
        env = FerryEnv(LAKE, position=WEST)
        for z in range(80, 122):
            env.fluids.cells.pop((100, LEVEL, z))
        with self.assertRaises(Uncertain):
            plan(env, EAST, WEST, boat=BoatPlan(), modes=(BOAT, "walk"), guess=False)


class FerryCase(unittest.TestCase):
    """Commun à ``test_travel_refused_boat`` ; aucun test ici."""

    def ends(self, found, status, reason, **expected):
        evidence = found.evidence
        self.assertEqual((found.status, found.reason), (status, reason), evidence)
        for name, value in {"in_water": False, "in_boat": False, "boat_left": None, **expected}.items():
            self.assertEqual(evidence[name], value, (name, evidence))
        return evidence


class FerryTests(FerryCase):
    def test_a_long_crossing_places_boards_sails_leaves_and_recovers(self):
        env = FerryEnv(LAKE, position=WEST)
        evidence = self.ends(move(env), "succeeded", "arrived")
        names = [name for name in env.names() if name not in ("walk_segment", "sail_segment")]
        self.assertEqual(names, ["hold_item", "place_boat", "board_boat", "leave_boat", "recover_boat"])
        self.assertGreaterEqual(env.names().count("sail_segment"), 2)
        self.assertEqual((evidence["modes"], env.carried), (["walk", "boat"], OAK))

    def test_an_obstacle_seen_on_the_way_is_passed_by(self):
        env = FerryEnv(LAKE, position=WEST)
        env.terrain.placed((100, 65, 100), STONE, 2.0)  # pilier au milieu du lac
        self.ends(move(env), "succeeded", "arrived")
        self.assertIn("sail_segment", env.names())

    def test_a_short_crossing_and_a_session_without_boat_swim(self):
        for water, position, at, carried in ((BROOK, (100.5, 65.0, 100.5), (112, 65, 100), True),
                                             (LAKE, WEST, EAST, False)):
            with self.subTest(carried=carried):
                env = FerryEnv(water, position=position, carried=carried)
                self.ends(move(env, at), "succeeded", "arrived", modes=["walk", "swim"])
                self.assertFalse(set(env.names()) & BOAT_ACTIONS)

    def test_a_goal_that_starts_aboard_goes_on_from_the_boat(self):
        env = FerryEnv(LAKE, position=WEST)
        env.seat(100.5)
        self.ends(move(env), "succeeded", "arrived")
        self.assertEqual(env.names()[0], "sail_segment")

    def test_a_boat_lost_on_the_way_makes_the_trip_chosen_again(self):
        def lose(env):
            env.throw()
            return told("stopped", "fell_in_water", False, True)
        env = FerryEnv(LAKE, position=WEST)
        env.script = {"sail_segment": [lose], "recover_boat": [
            told("stopped", "boat_not_found", False, True) for _ in range(MAX_RECOVERIES)]}
        evidence = self.ends(move(env), "succeeded", "arrived", boat_left={"item": OAK, "at": [86, LEVEL, 100]})
        self.assertEqual(evidence["modes"], ["walk", "boat", "swim"])
        self.assertLessEqual(env.names().count("recover_boat"), MAX_RECOVERIES)
        self.assertEqual(env.names().count("place_boat"), 1)

    def test_a_failed_recovery_leaves_the_boat_and_the_trip_succeeds(self):
        env = FerryEnv(LAKE, position=WEST)
        env.script = {"recover_boat": [told("stopped", "not_broken", False)]}
        evidence = self.ends(move(env), "succeeded", "arrived", boat_left={"item": OAK, "at": [117, LEVEL, 100]})
        self.assertEqual((env.names().count("recover_boat"), evidence["modes"]), (1, ["walk", "boat"]))

    def test_a_drifting_boat_is_followed_by_swimming(self):
        env = FerryEnv(LAKE, position=WEST)

        def away(env):
            env.boat = replace(env.boat, near=(114.5, 100.5))
            return told("refused", "out_of_reach", False, outcome="refused", code="precondition")
        env.script = {"recover_boat": [away, away]}
        self.ends(move(env), "succeeded", "arrived", modes=["walk", "boat", "swim"])
        names = env.names()
        first = names.index("recover_boat")
        self.assertEqual(names[first:first + 5],
                         ["recover_boat", "enter_water", "recover_boat", "swim_segment", "recover_boat"])
        self.assertEqual(env.carried, OAK)

    def test_a_boat_that_cannot_be_boarded_is_taken_back_then_the_player_swims(self):
        env = FerryEnv(LAKE, position=WEST)
        env.script = {"board_boat": [told("stopped", "not_boarded", False)] * 2}
        self.ends(move(env), "succeeded", "arrived", modes=["walk", "swim"])
        names = env.names()
        self.assertEqual((names.count("board_boat"), names.count("recover_boat")), (2, 1))
        self.assertLess(names.index("recover_boat"), names.index("enter_water"))

    def test_an_unproven_exit_is_reconciled_at_once_then_the_player_leaves_the_water(self):
        def unproven(env):
            env.throw()
            return told("uncertain", "leave_unproven", None, None, "uncertain", "effect_unverified")
        env = FerryEnv(LAKE, position=WEST)
        env.found = lambda env: told("stopped", "in_water", False, True)
        env.script = {"leave_boat": [unproven]}
        self.ends(move(env), "succeeded", "arrived")
        names = env.names()
        self.assertEqual(names[names.index("leave_boat") + 1], "reconcile")
        self.assertIn("leave_water", names)

    def test_an_exit_never_settled_still_leads_ashore(self):
        def unproven(env):
            env.throw()
            return told("uncertain", "leave_unproven", None, None, "uncertain", "effect_unverified")
        env, tries = FerryEnv(LAKE, position=WEST), []

        def later(env):
            tries.append(1)
            return told("uncertain", "leave_unproven", None, None, "uncertain") if len(tries) == 1 else \
                told("stopped", "in_water", False, True)
        env.found, env.script = later, {"leave_boat": [unproven]}
        found = move(env)
        self.assertNotEqual(found.status, "succeeded")
        self.assertIs(found.evidence["in_water"], False)
        self.assertEqual(env.names()[-1], "leave_water")

    def test_an_emergency_stop_or_a_lost_focus_aboard_sends_nothing_more(self):
        for code in ("stopped", "focus_lost"):
            with self.subTest(code):
                env = FerryEnv(LAKE, position=WEST)
                env.script = {"sail_segment": [told("interrupted", code, None, None, "uncertain", code)]}
                found = move(env)
                self.assertEqual((found.status, env.names()[-1]), ("uncertain", "sail_segment"), found.evidence)
                self.assertEqual((found.evidence["in_boat"], found.evidence["in_water"]), (None, None))

    def test_a_boat_that_never_advances_ends_the_trip_with_the_player_seated(self):
        env = FerryEnv(LAKE, position=WEST)
        env.script = {"sail_segment": [told("stopped", "heading_lost", True) for _ in range(9)]}
        self.ends(move(env), "blocked", "drift", in_boat=True)
        self.assertEqual(env.names().count("sail_segment"), 3)

    def test_a_leg_cut_after_a_real_advance_is_not_a_failure(self):
        def cut(env):
            env.position = (env.position[0] + 3.0, SEAT, env.position[2])
            env.boat = replace(env.boat, near=flat(env.position))
            return told("stopped", "off_lane", True)
        env = FerryEnv(LAKE, position=WEST)
        env.script = {"sail_segment": [cut] * 4}
        self.ends(move(env), "succeeded", "arrived", modes=["walk", "boat"])

    def test_a_boat_that_drifted_from_the_bank_docks_there_again(self):
        def slide(env):
            env.position = (env.position[0] - 2.0, SEAT, env.position[2])
            env.boat = replace(env.boat, near=flat(env.position))
            return told("refused", "bank_too_far", True, outcome="refused", code="precondition")
        env = FerryEnv(LAKE, position=WEST)
        env.script = {"leave_boat": [slide]}
        self.ends(move(env), "succeeded", "arrived", modes=["walk", "boat"])
        names = env.names()
        first = names.index("leave_boat")
        self.assertEqual(names[first:first + 3], ["leave_boat", "sail_segment", "leave_boat"])
        self.assertEqual(env.carried, OAK)


if __name__ == "__main__":
    unittest.main()
