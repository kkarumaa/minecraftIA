"""Embarquement refusé pendant un trajet, et bateau posé quand plus aucun trajet n'existe (BAT-08, BUT-02, tâche C10)
**en simulation** : monde de ``test_travel_boat``. Les refus eux-mêmes sont éprouvés par ``test_screen_boat``."""

import math
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from minecraftia.boat import SessionBoat
from minecraftia.boat_chest import EMPTY, OCCUPIED
from minecraftia.goals import Outcome, _Stop
from minecraftia.move_run import MoveRun, parse_move_goal
from minecraftia.state import Uncertain
from minecraftia.swim import column_of
from minecraftia.travel import BOAT_REACH
from minecraftia.travel_run import MAX_BOARD_MOVES, RECOVER_MARGIN
from test_move_to_goal import CONFIG
from test_travel_boat import EAST, LAKE, OAK, WEST, FerryCase, FerryEnv, move, told
from travel_sim import HIGH, LEVEL, LOW, STONE

SAME_AIM = ("interactive_target", "target_doubtful")
REFUSALS = (*SAME_AIM, "target_unread")
CODES = ("stopped", "focus_lost")
SECONDS = 400
QUAY, BERTH = (83, 100), (86, LEVEL, 100)  # place d'où le bateau est posé, et sa case
LEFT = {"item": OAK, "at": list(BERTH)}
CHEST = "minecraft:oak_chest_boat"


def refused(reason):
    return told("refused", reason, False, outcome="refused", code="precondition")


def wall(env):
    """Mur découvert au milieu du lac : plus aucun trajet, ni en bateau, ni à la nage."""
    for z in range(LOW, HIGH + 1):
        for y in range(LEVEL + 1, LEVEL + 4):
            env.terrain.placed((100, y, z), STONE, 3.0)


def start(env):
    return MoveRun(parse_move_goal({"kind": "move_to", "at": list(EAST), "seconds": SECONDS}, CONFIG), env)


class RefusedCase(FerryCase):
    def boards(self, env, *answers):
        """Réponses successives de ``board_boat`` (``None`` : le joueur monte) ; rend les colonnes d'où il essaie."""
        stands = []

        def scripted(answer):
            def act(env):
                stands.append(column_of(env.position))
                return env._board_boat({}) if answer is None else answer(env) if callable(answer) else answer
            return act
        env.script["board_boat"] = [scripted(answer) for answer in answers]
        return stands

    def swims(self, env, stands, count):
        """Bateau abandonné après ``count`` essais, repris, puis traversée à la nage."""
        self.ends(move(env), "succeeded", "arrived", modes=["walk", "swim"])
        names = env.names()
        self.assertEqual((len(stands), names.count("board_boat"), names.count("recover_boat")), (count, count, 1))
        self.assertEqual((names.count("place_boat"), env.carried), (1, OAK))
        self.assertLess(names.index("recover_boat"), names.index("enter_water"))


class RefusedBoardingTests(RefusedCase):
    def test_the_second_try_is_made_from_another_known_place(self):
        for reason in SAME_AIM:
            with self.subTest(reason):
                env = FerryEnv(LAKE, position=WEST)
                stands = self.boards(env, refused(reason), None)
                self.ends(move(env), "succeeded", "arrived", modes=["walk", "boat"])
                self.assertEqual((len(stands), stands[0]), (2, QUAY))
                self.assertNotEqual(stands[1], QUAY)
                self.assertLessEqual(math.dist(stands[1], (BERTH[0], BERTH[2])), BOAT_REACH)
                self.assertEqual((env.names().count("recover_boat"), env.carried), (1, OAK))

    def test_a_second_refusal_gives_the_boat_up(self):
        for reason in SAME_AIM:
            with self.subTest(reason):
                env = FerryEnv(LAKE, position=WEST)
                stands = self.boards(env, *[refused(reason)] * 3)
                self.swims(env, stands, 2)
                self.assertNotEqual(*stands)

    def test_without_another_proven_place_the_boat_is_given_up_at_once(self):
        def blocked(env, cell):
            env.terrain.placed((cell[0], LEVEL + 1, cell[1]), STONE, 2.0)

        def unknown(env, cell):
            env.terrain.cells.pop((cell[0], LEVEL, cell[1]))
        for reason in SAME_AIM:
            for spoil in (blocked, unknown):
                with self.subTest(reason=reason, places=spoil.__name__):
                    env = FerryEnv(LAKE, position=WEST)
                    for z in (99, 101):  # seules autres colonnes à portée du bateau
                        spoil(env, (QUAY[0], z))
                    self.swims(env, self.boards(env, *[refused(reason)] * 3), 1)

    def test_an_unread_aim_is_tried_once_more_from_the_same_place(self):
        env = FerryEnv(LAKE, position=WEST)
        stands = self.boards(env, refused("target_unread"), None)
        self.ends(move(env), "succeeded", "arrived", modes=["walk", "boat"])
        self.assertEqual(stands, [QUAY, QUAY])
        env = FerryEnv(LAKE, position=WEST)
        stands = self.boards(env, *[refused("target_unread")] * 3)
        self.swims(env, stands, 2)

    def test_the_way_to_another_place_is_bounded(self):
        """Marche refusée par le moteur : le bateau est abandonné avant que le but ne s'arrête sur ces refus."""
        def held(env):
            env.script["walk_segment"] = [Outcome("refused", "obstacle appris", "precondition")] * MAX_BOARD_MOVES
            return refused("interactive_target")
        env = FerryEnv(LAKE, position=WEST)
        self.swims(env, self.boards(env, held, None), 1)
        names = env.names()
        between = names[names.index("board_boat") + 1:names.index("recover_boat")]
        self.assertEqual(between, ["walk_segment"] * MAX_BOARD_MOVES)

    def test_no_clear_way_to_another_place_gives_the_boat_up(self):
        def lean(env):
            env.position = (83.8, 65.0, 100.5)  # corps au-dessus de l'eau : aucun tronçon ne longe le bord
            return refused("interactive_target")
        env = FerryEnv(LAKE, position=WEST)
        self.swims(env, self.boards(env, lean, None), 1)


class NoOtherTripTests(RefusedCase):
    """Le but s'arrête faute de trajet : le bateau posé est d'abord repris, ou signalé."""

    def shut(self, reason="interactive_target", also=None, **options):
        """Embarquement refusé ; au même moment, plus aucun trajet n'existe. ``also(env)`` : autre changement."""
        env = FerryEnv(LAKE, position=WEST, **options)

        def answer(env):
            wall(env)
            if also is not None:
                also(env)
            return refused(reason)
        self.boards(env, answer)
        return env

    def left(self, env, found=None, reason="no_route", **expected):
        """Motif d'origine rendu, bateau laissé et signalé."""
        return self.ends(found or move(env), "blocked", reason, **{"boat_left": LEFT, **expected})

    def test_the_boat_is_taken_back_before_the_goal_stops(self):
        for reason in (*REFUSALS, "not_boarded"):
            with self.subTest(reason):
                env = self.shut(reason)
                evidence = self.ends(move(env), "blocked", "no_route")
                names = env.names()
                self.assertEqual(names[-2:], ["board_boat", "recover_boat"])
                self.assertEqual((names.count("place_boat"), env.carried), (1, OAK))
                self.assertIn("no_route", evidence["detail"])
                self.assertNotIn("no_trip", evidence)

    def test_a_night_that_closes_the_crossing_does_not_leave_the_boat(self):
        def dusk(env):
            env.phase = "nuit"
            return told("stopped", "not_boarded", False)
        env = FerryEnv(LAKE, position=WEST, bed=(81, 65, 100))
        self.boards(env, dusk)
        self.ends(move(env), "blocked", "no_route")
        self.assertEqual((env.names()[-2:], env.carried), (["board_boat", "recover_boat"], OAK))

    def test_a_boat_out_of_reach_is_told_and_never_followed(self):
        env = self.shut()
        env.script["recover_boat"] = [refused("out_of_reach")] * 3
        self.left(env)
        self.assertEqual((env.names().count("recover_boat"), env.names()[-1]), (1, "recover_boat"))

    def test_the_first_reason_is_kept_however_long_the_recovery_takes(self):
        def late(env):
            env.clock = 1000.0 + SECONDS - RECOVER_MARGIN - 10.0

        def slow(env):
            env.clock += 60.0
            return env._recover_boat({})
        env = self.shut(also=late)
        env.script["recover_boat"] = [slow]
        self.ends(move(env), "blocked", "no_route")
        self.assertEqual(env.carried, OAK)

    def test_too_little_time_left_leaves_the_boat(self):
        def late(env):
            env.clock = 1000.0 + SECONDS - RECOVER_MARGIN + 10.0
        env = self.shut(also=late)
        self.left(env)
        self.assertNotIn("recover_boat", env.names())

    def chest_boat(self, state):
        """Le bateau posé porte un coffre. ``state`` : ce que l'ouverture y lit, ``None`` si elle n'est pas offerte."""
        def carries(env):
            env.boat = replace(env.boat, item=CHEST, entity="minecraft:chest_boat")

        def opened(env):
            found = env.done("opened", False)
            found.data["boat"]["chest"] = {"state": state, "used": None}
            return found
        env = self.shut(also=carries)
        env.boat_chest_offered = lambda: state is not None
        env.script["open_boat_chest"] = [opened]
        return env

    def test_a_chest_not_proven_empty_is_never_struck(self):
        for state, reason in ((OCCUPIED, "chest_not_empty"), (None, "chest_not_offered")):
            with self.subTest(reason):
                env = self.chest_boat(state)
                self.left(env, boat_left={**LEFT, "item": CHEST}, boat_chest={"state": state, "reason": reason})
                self.assertNotIn("recover_boat", env.names())

    def test_an_empty_chest_is_read_before_the_boat_is_taken_back(self):
        env = self.chest_boat(EMPTY)
        self.ends(move(env), "blocked", "no_route")
        self.assertEqual(env.names()[-2:], ["open_boat_chest", "recover_boat"])

    def test_a_boat_with_a_rider_is_never_struck(self):
        def ridden(env):
            env.boat = replace(env.boat, rider=SimpleNamespace(entity="minecraft:pig"))
        env = self.shut(also=ridden)
        self.left(env, rider={"entity": "minecraft:pig", "state": "unverified"})
        self.assertNotIn("recover_boat", env.names())

    def test_a_burning_player_is_made_safe_first(self):
        env = self.shut()
        env.on_fire = lambda: "board_boat" in env.names()
        env.script["escape_fire"] = [Outcome("confirmed", data={"fire": {
            "status": "extinguished", "reason": "extinguished", "on_safe_ground": True, "in_lava": False,
            "in_water": False}})]
        self.left(env)
        names = env.names()
        self.assertEqual((names[-1], names.count("recover_boat")), ("escape_fire", 0))

    def test_a_low_health_leaves_the_boat_and_keeps_the_reason(self):
        env = self.shut()
        run = start(env)

        def guard(name):
            if name == "recover_boat":
                raise _Stop("blocked", "low_health", step=name, vitals={})
        run._survival_guard = guard
        self.left(env, run.run())
        self.assertNotIn("recover_boat", env.names())

    def test_a_player_fallen_in_the_water_is_led_ashore(self):
        def fall(env):
            env.position, env.afloat = (84.5, 64.3, 100.5), True
            return told("stopped", "not_broken", False, True)
        env = self.shut()
        env.script["recover_boat"] = [fall]
        self.left(env)
        self.assertEqual((env.names().count("recover_boat"), env.names()[-1]), (1, "leave_water"))

    def test_nothing_is_tried_for_a_player_not_proven_safe_or_after_a_stop(self):
        cases = ({"wet": True}, {"wet": None}, {"pending": True}, {"cut": "stopped"}, {"launches": 0}, {})
        for changes in cases:
            with self.subTest(changes):
                env = FerryEnv(LAKE, position=WEST, carried=False)
                env.boat = SessionBoat(OAK, "minecraft:boat", BERTH, (86.5, 100.5))
                trip = start(env).trip
                trip.launches = 1
                for name, value in changes.items():
                    setattr(trip, name, value)
                self.assertFalse(trip._salvage(Uncertain("no_route")))
                self.assertEqual(env.names(), [] if changes else ["recover_boat"])

    def test_an_emergency_stop_or_a_lost_focus_sends_nothing_more(self):
        for code in CODES:
            cut = Outcome("refused", "interrompu", code)
            with self.subTest(code=code, during="reprise"):
                env = self.shut()
                env.script["recover_boat"] = [cut]
                evidence = self.left(env, reason=code, in_water=None)
                self.assertEqual(env.names()[-1], "recover_boat")
                self.assertIn("no_route", evidence["no_trip"])
            with self.subTest(code=code, during="embarquement"):
                env = FerryEnv(LAKE, position=WEST)
                self.boards(env, cut)
                self.left(env, reason=code, in_water=None)
                self.assertEqual(env.names()[-1], "board_boat")
            with self.subTest(code=code, during="choix du trajet"):
                env = self.shut()
                run = start(env)

                def interrupted(*_args, _run=run, _env=env, _code=code, **_options):
                    error = Uncertain("interrompu")
                    error.code = _code
                    raise error
                while "board_boat" not in env.names():
                    self.assertIsNone(run.step())
                run.trip._plan = interrupted
                self.left(env, run.run(), reason=code, in_water=None)
                self.assertEqual(env.names()[-1], "board_boat")

    def test_an_uncertain_recovery_is_never_asked_again(self):
        unproven = told("uncertain", "recover_unproven", False, False, "uncertain", "effect_unverified")
        env = self.shut()
        env.script["recover_boat"], env.found = [unproven], lambda env: told("stopped", None, False)
        self.left(env)
        self.assertEqual(env.names()[-2:], ["recover_boat", "reconcile"])
        env = self.shut()
        env.script["recover_boat"], env.found = [unproven], lambda env: unproven
        evidence = self.ends(move(env), "uncertain", "effect_unverified", boat_left=LEFT)
        self.assertEqual(env.names()[-2:], ["recover_boat", "reconcile"])
        self.assertIn("no_route", evidence["no_trip"])

    def test_a_cancelled_goal_sends_nothing_for_the_boat(self):
        env = self.shut()
        run = start(env)
        while "board_boat" not in env.names():
            self.assertIsNone(run.step())
        count = len(env.log)
        run.reach_shore()
        self.left(env, run.abort("cancelled", close_menu=True), reason="cancelled")
        self.assertEqual(len(env.log), count)


if __name__ == "__main__":
    unittest.main()
