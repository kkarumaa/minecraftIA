"""Navigation et reprise du bateau (``runtime.screen_sail``, ``minecraftia.sail``) et moteur : BAT-04, BAT-06, BAT-07.
**En simulation** : ``ScreenInputs`` réel, bureau simulé, bateau de ``boat_sim``, horloge simulée."""

import sys
import unittest
import unittest.mock
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import INTERNAL_QUALIFIED, InputAborted
from runtime.screen_sail import SAIL_CAPABILITIES, ScreenSailer
from runtime.screen_swim import ScreenSwimmer

import test_screen_boat as boats
from boat_sim import SimBoat, StiffBoat
from minecraftia.boat import dock
from minecraftia.boat_rider import ABOARD, RiderSeen
from minecraftia.engine import RULES
from minecraftia.sail import DEFAULT_SAIL_LIMITS, Helm, Order, beside, dock_point, dock_shore, gained, lane_refusal
from minecraftia.screen_input import DEFAULT_LIMITS
from minecraftia.swim import Shore, known_banks
from test_screen_boat import AT, DOCKED, OAK, boat_at
from test_screen_swim import LAVA, LEVEL
from water_sim import DIMENSION, STONE

EMPTY = (None, 0)
EAST = -90.0  # lacet


class SailCase(boats.BoatCase):
    def boater(self):
        self.current = ScreenSailer(
            self.inputs, self.world, self.world.scan, self.turn, self.profile, self.terrain, self.fluids,
            zone_ok=lambda position: self.zone_ok(position), gain=lambda: self.world.gain, look_limits=DEFAULT_LIMITS,
            boat=self.session, dimension=DIMENSION)
        return self.current

    def afloat(self, x=102.5, yaw=EAST, make=SimBoat, **options):
        """Joueur assis dans le bateau de la session, au large."""
        boat = make(x, LEVEL + boats.FLOAT, 100.5, boats.ENTITY, yaw=yaw)
        return self.docked(x, boats=[boat], **options)

    def sail(self, column=(109, 100)):
        return self.current.perform(lambda sailer: sailer.sail(column))

    def beside(self, x=DOCKED, near=None, **options):
        """Joueur à terre, bateau de la session retenu à ``near``, en réalité à ``x`` ; main vide."""
        return self.moored(x, near=x if near is None else near, held=EMPTY, **options)

    def recover(self):
        return self.current.perform(ScreenSailer.recover)

    def again(self):
        """Demande suivante de la même session."""
        self.session = self.current.boat
        return self.boater()

    def no_press_after(self, instant):
        self.assertEqual([entry for entry in self.keys if entry[0] > instant and entry[2]], [])


class LaneTests(SailCase):
    def lane(self, end=(107.5, 100.5), **options):
        return lane_refusal(self.terrain, self.fluids, (102.5, 64.1, 100.5), end, LEVEL, **options)

    def test_the_water_must_be_seen_on_each_side(self):
        self.build()
        self.assertIsNone(self.lane())
        for z in (99, 101):
            with self.subTest(z):
                self.build()
                self.fluids.cells.pop((105, LEVEL, z))
                self.assertEqual(self.lane(), "unseen_on_path")

    def test_blocks_lava_length_and_avoided_columns(self):
        self.build()
        self.terrain.placed((105, LEVEL + 1, 101), STONE, 2.0)
        self.assertEqual(self.lane(), "path_blocked")
        self.build()
        self.fluids.observe((105, LEVEL, 99), LAVA, 2.0)
        self.assertEqual(self.lane(), "hazard_on_path")
        self.build()
        self.assertEqual(self.lane((130.5, 100.5)), "too_far")
        self.assertEqual(self.lane(avoid={(105, 101)}), "path_blocked")

    def test_the_stop_before_a_bank_leads_onto_it(self):
        self.build()
        here = (102.5, 64.1, 100.5)
        shore = dock_shore(known_banks(self.terrain, self.fluids, here, LEVEL), (109, 100), LEVEL, here)
        self.assertEqual(shore.feet, (110, 65, 100))
        x, z = dock_point(shore)
        self.assertLess(x + DEFAULT_SAIL_LIMITS.half_width, 110)  # avant la berge
        self.assertIsNotNone(dock((shore,), (x, 64.1, z), LEVEL))
        self.assertIsNone(self.lane((x, z), shore=shore))
        self.assertEqual(self.lane((x, z)), "path_blocked")  # sans accostage, la berge ferme la marge


class HelmTests(unittest.TestCase):
    def helm(self, *points, end=(10.0, 0.0), **options):
        helm = Helm(end, LEVEL, **options)
        for index, (x, z) in enumerate(points):
            helm.add(0.1 * index, (x, 64.1, z))
        return helm

    def test_the_heading_comes_from_the_move_only(self):
        self.assertIsNone(self.helm((0.0, 0.0)).heading)
        self.assertEqual(self.helm((0.0, 0.0)).order(), Order(DEFAULT_SAIL_LIMITS.probe))
        self.assertAlmostEqual(self.helm((0.0, 0.0), (0.2, 0.0)).heading, -90.0)
        self.assertIsNone(self.helm((0.0, 0.0), (0.02, 0.0)).heading)

    def test_corrections_turn_towards_the_goal(self):
        right = self.helm((0.0, 0.0), (0.2, -0.08)).order()  # cap trop au nord : à droite vers l'est
        left = self.helm((0.0, 0.0), (0.2, 0.08)).order()
        self.assertGreater(right.turn, 0.0)
        self.assertLess(left.turn, 0.0)
        self.assertFalse(right.wide or left.wide)
        back = self.helm((0.0, 0.0), (-0.2, 0.0)).order()
        self.assertEqual((back.forward, back.wide), (0.0, True))

    def test_the_glide_is_kept_for_the_stop(self):
        fast = self.helm((7.0, 0.0), (7.6, 0.0))  # 6 blocs/s : l'élan couvre les 2,4 blocs qui restent
        self.assertEqual(fast.order(), Order())

    def test_no_progress_is_noticed(self):
        helm = self.helm((0.0, 0.0), (0.2, 0.0))
        self.assertFalse(helm.lost(5.0))
        self.assertTrue(helm.lost(DEFAULT_SAIL_LIMITS.progress_seconds + 0.2))

    def test_the_nearest_bank_in_front_is_chosen(self):
        corner = Shore((5, 64, 5), (6, 65, 5)), Shore((5, 64, 5), (5, 65, 6)), Shore((5, 64, 5), (4, 66, 5))
        self.assertEqual(dock_shore(corner, (5, 5), 64, (1.5, 64.1, 5.5)).feet, (6, 65, 5))
        self.assertEqual(dock_shore(corner, (5, 5), 64, (5.5, 64.1, 1.5)).feet, (5, 65, 6))
        self.assertIsNone(dock_shore(corner[2:], (5, 5), 64, (1.5, 64.1, 5.5)))

    def test_a_boat_against_the_next_column_of_the_bank_has_arrived(self):
        """Vu en jeu : arrêté une demi-case à côté de la berge visée, le bateau tournait sur place pour s'y recaler."""
        shores = [Shore((9, LEVEL, z), (10, LEVEL + 1, z)) for z in (-2, -1, 0, 1)]
        shores.append(Shore((9, LEVEL, 1), (9, LEVEL + 1, 2)))  # autre côté : pas la même berge
        banks = beside(shores, shores[2])
        self.assertEqual([shore.feet[2] for shore in banks], [-1, 1])
        stopped = (9.3, -0.1), (9.3, -0.1), (9.3, -0.1)
        self.assertFalse(self.helm(*stopped, shore=shores[2]).reached)
        self.assertTrue(self.helm(*stopped, shore=shores[2], banks=banks).reached)
        between = (9.3, 0.06), (9.3, 0.03), (9.3, 0.01)  # l'élan finit sur la colonne d'à côté
        self.assertTrue(self.helm(*between, shore=shores[2], banks=banks).reached)
        far = (9.3, -1.6), (9.3, -1.6), (9.3, -1.6)
        self.assertFalse(self.helm(*far, shore=shores[2], banks=banks).reached)

    def test_one_more_boat_in_slots_read_twice(self):
        self.assertTrue(gained((EMPTY, None), ((OAK, 1), None), OAK))
        self.assertFalse(gained((EMPTY, None), (EMPTY, (OAK, 1)), OAK))  # case illisible devenue lisible
        self.assertFalse(gained(((OAK, 1),), ((OAK, 1),), OAK))
        self.assertFalse(gained((EMPTY,), (("minecraft:spruce_boat", 1),), OAK))
        self.assertFalse(gained((), ((OAK, 1),), OAK))


class SailTests(SailCase):
    def test_a_boat_stops_against_the_far_bank_and_the_player_lands(self):
        self.afloat()
        self.sail()
        report = self.ended("arrived", "arrived", in_boat=True)
        self.assertFalse(report["in_water"])
        self.assertAlmostEqual(self.current.boat.near[0], self.world.position[0], delta=0.2)
        self.again()
        self.leave()
        self.assertEqual(self.ended("landed", "landed", in_boat=False)["bank"], [110, 65, 100])

    def test_the_gaze_does_not_steer(self):
        self.afloat()
        self.world.yaw = 10.0  # regard au sud, bateau vers l'est
        self.sail()
        self.ended("arrived", "arrived", in_boat=True)

    def test_a_boat_turned_the_wrong_way_comes_about(self):
        self.afloat(105.5, yaw=90.0)
        self.sail()
        self.ended("arrived", "arrived", in_boat=True)
        self.assertTrue(self.pressed("left") or self.pressed("right"))

    def test_an_open_water_stop(self):
        self.afloat()
        self.sail((107, 100))
        self.ended("arrived", "arrived", in_boat=True)
        self.assertLess(abs(self.world.position[0] - 107.5), 1.6)

    def test_refusals_press_nothing(self):
        def lost(cell):
            return lambda: self.fluids.cells.pop(cell)
        cases = (("unseen_on_path", {}, lost((105, LEVEL, 99))),
                 ("hazard_on_path", {}, lambda: self.fluids.observe((105, LEVEL, 101), LAVA, 2.0)),
                 ("path_blocked", {}, lambda: self.terrain.placed((105, LEVEL + 1, 101), STONE, 2.0)),
                 ("out_of_zone", {"zone_ok": lambda position: position[0] < 107}, None),
                 ("not_aboard", {"session": None}, None),
                 ("other_dimension", {"session": self.record(aboard=True, dimension="minecraft:the_nether")}, None),
                 ("seat_unproven", {"aboard": False}, None))
        for code, options, change in cases:
            with self.subTest(code):
                self.afloat(**options)
                if change is not None:
                    change()
                self.refused(code, self.sail)

    def stops(self, reason, **options):
        self.afloat(**options)
        self.sail()
        self.ended("stopped", reason, in_boat=True)

    def test_a_hidden_obstacle_stops_the_boat(self):
        self.stops("no_progress", hidden={(106, LEVEL, z) for z in (99, 100, 101)})
        self.assertLess(self.world.position[0], 106)

    def test_a_boat_that_does_not_answer_the_helm_is_stopped(self):
        self.afloat(106.5, yaw=90.0, make=StiffBoat)
        self.current.sail_limits = replace(DEFAULT_SAIL_LIMITS, max_turns=2)
        self.sail()
        self.ended("stopped", "heading_lost", in_boat=True)

    def test_leaving_the_zone_a_damage_or_a_blind_reader_stop_everything(self):
        effects = (("out_of_zone", lambda world: setattr(self, "zone_ok", lambda position: position[0] > 109)),
                   ("damage", lambda world: setattr(world, "health", 17)))
        for reason, effect in effects:
            with self.subTest(reason):
                self.afloat()
                cut = []
                self.when(lambda world: world.position[0] > 104,
                          lambda world, effect=effect, cut=cut: (cut.append(self.clock()), effect(world)))
                self.sail()
                self.ended("stopped", reason, in_boat=True)
                self.no_press_after(cut[0] + 0.1)
        self.afloat()
        self.lose_sight(1.0, lambda world: world.position[0] > 104)
        self.sail()
        self.ended("stopped", "unreadable", in_boat=True)

    def test_a_player_thrown_out_is_read_again_in_the_water(self):
        self.afloat()
        cut = []

        def throw(world):
            cut.append(self.clock())
            world.riding, world.position[1] = None, 63.7
        self.when(lambda world: world.position[0] > 104, throw)
        self.sail()
        report = self.ended("stopped", "fell_in_water", in_boat=False)
        self.assertTrue(report["in_water"])
        self.assertFalse(self.current.boat.aboard)
        self.no_press_after(cut[0] + 0.1)

    def test_an_emergency_stop_or_a_lost_focus_sends_nothing_more_then_the_seat_is_read(self):
        for code, name, value in (("stopped", "stop_file", lambda: True), ("focus_lost", "lost_focus_at", self.now)):
            with self.subTest(code):
                self.afloat()
                cut = []

                def effect(world, name=name, value=value, cut=cut):
                    cut.append(self.clock())
                    setattr(self.desktop, name, value())
                self.when(lambda world: world.position[0] > 103.5, effect)
                with self.assertRaises(InputAborted):
                    self.sail()
                self.ended("interrupted", code, in_boat=None)
                self.no_press_after(cut[0])
                self.desktop.stop_file, self.desktop.lost_focus_at = False, None
                count = len(self.keys)
                self.current.perform(ScreenSailer.reconcile)
                self.ended("stopped", "interrupted", in_boat=True)
                self.assertEqual(len(self.keys), count)

    def now(self):
        return self.clock()


class RecoverTests(SailCase):
    def test_the_boat_of_the_session_is_back_in_the_hotbar(self):
        self.beside()
        self.recover()
        report = self.ended("recovered", "recovered", in_boat=False)
        self.assertEqual((self.current.boat, self.world.held, self.world.boats), (None, (OAK, 1), []))
        self.assertLessEqual(report["hits"], DEFAULT_SAIL_LIMITS.max_hits)
        self.assertNotIn(None, self.world.strikes)  # chaque coup a touché le bateau

    def test_refusals_strike_nothing(self):
        pig = boat_at(DOCKED, entity="minecraft:pig")
        cases = (("no_session_boat", {"session": None}, None),  # même bateau, posé par un processus précédent
                 ("other_dimension", {"session": self.record(DOCKED, dimension="minecraft:the_nether")}, None),
                 ("boat_not_found", {"boats": [pig]}, None),
                 ("boat_not_found", {"boats": [boat_at(105.5)]}, None),
                 ("out_of_reach", {"near": 105.5}, None),
                 ("out_of_zone", {"zone_ok": lambda position: position[0] < 101}, None),
                 ("entity_unreadable", {}, lambda: setattr(self.world, "entity_read", False)),
                 ("unreadable", {}, lambda: setattr(self.world, "blind", lambda now: True)))
        for code, options, change in cases:
            with self.subTest(code=code, options=options):
                self.beside(**options)
                if change is not None:
                    change()
                self.refused(code, self.recover)
                self.assertEqual(self.world.strikes, [])

    def test_a_player_standing_on_the_hull_does_not_jump_between_strikes(self):
        self.beside(105.9, near=106.2)
        self.world.stood, self.world.yaw, self.world.pitch = self.world.boats[0], EAST, 60.0
        self.world.position = [105.9, self.world.boats[0].top, 100.5]
        broken = []
        self.when(lambda world: not world.boats,
                  lambda world: (broken.append(self.clock()), setattr(world, "stood", None)))
        self.recover()
        self.assertEqual(self.world.boats, [])
        self.assertEqual([entry for entry in self.keys if entry[1] == "jump" and entry[0] < broken[0]], [])
        self.assertTrue(self.current.boat is None or self.current.in_water)  # tombé à l'eau : signalé

    def hidden(self, age=1.0, **changes):
        """Bateau quitté il y a ``age`` s, ligne d'entité sortie de l'écran."""
        self.beside()
        self.world.entity_hidden = True
        self.current.boat = replace(self.current.boat, left_at=self.clock() - age, **changes)

    def test_the_boat_just_left_is_taken_back_with_its_line_hidden(self):
        self.hidden()
        self.recover()
        report = self.ended("recovered", "recovered", in_boat=False)
        self.assertEqual((self.current.boat, self.world.held, self.world.boats), (None, (OAK, 1), []))
        self.assertLessEqual(report["hits"], DEFAULT_SAIL_LIMITS.max_hits)

    def test_a_hidden_line_allows_no_strike_on_another_boat(self):
        limit = DEFAULT_SAIL_LIMITS.just_left
        rider = RiderSeen("minecraft:pig", ABOARD, 0.0, (0.0, 0.0))
        for name, options in (("late", {"age": limit + 1}), ("never_left", {"left_at": None}),
                              ("rider_aboard", {"rider": rider})):
            with self.subTest(name):
                if "left_at" in options:
                    self.hidden()
                    self.current.boat = replace(self.current.boat, left_at=None)
                else:
                    self.hidden(**options)
                self.refused(name if name == "rider_aboard" else "entity_unreadable", self.recover)
                self.assertEqual(self.world.strikes, [])

    def test_a_creature_read_after_a_hit_stops_the_strikes(self):
        self.hidden()

        def show(world):
            world.boats[0].entity = "minecraft:pig"
            world.entity_hidden = False
        self.when(lambda world: len(world.strikes) == 1, show)
        self.recover()
        self.ended("stopped", "boat_occupied", in_boat=False)
        self.assertEqual(len(self.world.strikes), 1)

    def test_a_hotbar_not_read_allows_no_strike(self):
        self.beside()
        self.current.scan = lambda since: replace(self.world.scan(since), slots=(None,) * 9)
        self.refused("hotbar_unreadable", self.recover)

    def test_a_player_still_aboard_strikes_nothing(self):
        self.docked()
        self.refused("still_aboard", self.recover)

    def test_two_boats_beside_the_known_place_are_not_told_apart(self):
        first, second = boat_at(102.5, 99.3), boat_at(102.5, 101.7)
        self.beside(near=102.5, boats=[first, second])
        self.refused("ambiguous_boat", self.recover)

    def test_every_strike_follows_a_reading_that_still_shows_it(self):
        self.beside()
        self.when(lambda world: world.strikes, lambda world: setattr(world.boats[0], "entity", "minecraft:pig"))
        self.recover()
        self.ended("stopped", "other_entity", in_boat=False)
        self.assertEqual(len(self.world.strikes), 1)

    def test_strikes_are_bounded(self):
        self.beside()
        self.world.unbreakable = True
        self.recover()
        self.ended("stopped", "not_broken", in_boat=False)
        self.assertEqual(len(self.world.strikes), DEFAULT_SAIL_LIMITS.max_hits)
        self.assertIsNotNone(self.current.boat)

    def test_a_swimmer_breaks_it_then_the_item_is_proven_without_another_strike(self):
        self.beside(105.9, position=(103.7, 64.2, 100.5))
        self.recover()
        report = self.ended("stopped", "item_missing", in_boat=False)
        self.assertEqual((report["in_water"], self.current.boat.broken), (True, True))
        strikes = len(self.world.strikes)
        self.world.position[0] = 105.5
        self.again()
        self.recover()
        self.ended("recovered", "recovered", in_boat=False)
        self.assertEqual(len(self.world.strikes), strikes)

    def test_a_swimmer_whose_head_is_out_strikes_without_rising_first(self):
        self.beside(105.0, position=(103.7, 64.2, 100.5))
        rises, float_up = [], ScreenSwimmer.float_up
        with unittest.mock.patch.object(ScreenSwimmer, "float_up", lambda one: rises.append(1) or float_up(one)):
            self.recover()
        self.assertGreater(len(self.world.strikes), len(rises))  # un saut avant chaque coup laissait réparer la coque

    def test_an_emergency_stop_after_a_strike(self):
        self.beside()
        cut = []
        self.when(lambda world: world.strikes,
                  lambda world: (cut.append(self.clock()), setattr(self.desktop, "stop_file", True)))
        with self.assertRaises(InputAborted):
            self.recover()
        self.ended("interrupted", "stopped", in_boat=False)
        self.no_press_after(cut[0])
        self.desktop.stop_file, count = False, len(self.keys)
        self.current.perform(ScreenSailer.reconcile)
        self.ended("stopped", "interrupted", in_boat=False)
        self.assertEqual((len(self.keys), self.current.boat.broken), (count, False))


class EngineTests(SailCase):
    start, settle, propose = boats.EngineTests.start, boats.EngineTests.settle, boats.EngineTests.propose

    def test_sail_leave_and_recover_are_confirmed_by_the_engine(self):
        self.start(lambda case: case.afloat(held=EMPTY))
        self.control.internal = frozenset(INTERNAL_QUALIFIED)
        for name, args, status, in_boat in (("sail_segment", {"to": [109, 100]}, "arrived", True),
                                            ("leave_boat", {"seconds": 30}, "landed", False),
                                            ("recover_boat", {}, "recovered", False)):
            with self.subTest(name):
                result = self.propose(name, **args)
                self.assertEqual(result["status"], "confirmed", result)
                self.assertEqual((result["boat"]["status"], result["boat"]["in_boat"]), (status, in_boat))
                self.released()
        self.assertIsNone(self.control.boat)
        self.assertEqual(self.world.held, (OAK, 1))
        self.assertEqual(self.aims, [])  # C9 : aucun clic « utiliser », le bloc visé n'est pas nommé

    def test_internal_only_and_bounded(self):
        self.start(lambda case: case.afloat())
        self.control.internal = frozenset(SAIL_CAPABILITIES)
        self.assertFalse(set(SAIL_CAPABILITIES) & set(RULES))
        self.assertEqual(self.propose("sail_segment", internal=False, to=[109, 100])["status"], "refused")
        self.assertEqual(self.propose("sail_segment", to=[130, 100])["status"], "refused")
        self.assertEqual(self.propose("recover_boat")["detail_code"], "still_aboard")
        self.assertEqual(self.keys, [])

    def test_a_boat_of_a_previous_process_is_never_struck(self):
        self.start(lambda case: case.beside(session=None))
        self.control.internal = frozenset(SAIL_CAPABILITIES)
        self.assertEqual(self.propose("recover_boat")["detail_code"], "no_session_boat")
        self.assertEqual((self.keys, self.world.strikes, len(self.world.boats)), ([], [], 1))


assert AT == (102, LEVEL, 100)  # case d'où partent les traversées de ces tests

if __name__ == "__main__":
    unittest.main()
