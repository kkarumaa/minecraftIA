"""Passagers du bateau (``minecraftia.boat_rider``, ``runtime.screen_boat_rider``, gardes de ``ScreenSailer.recover`` et
de ``ScreenBoater.board``) : BAT-09. **En simulation** : ``ScreenInputs`` réel, bureau simulé, créatures de
``boat_sim``, horloge simulée ; aucune fenêtre, aucune entrée réelle."""

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_boat_rider import RIDER_CAPABILITIES, ScreenRider
from runtime.screen_control import INTERNAL_QUALIFIED, InputAborted
from runtime.screen_sail import ScreenSailer

import test_screen_boat as boats
import test_screen_sail as sails
import test_travel_boat as ferries
from boat_sim import FLOAT, HEIGHT, SimCreature
from minecraftia.boat import BoatRefused, BoatSight, SessionBoat
from minecraftia.boat_rider import (
    ABOARD,
    CLEAR_SECONDS,
    LEAD,
    UNVERIFIED,
    RiderSeen,
    clear_refusal,
    find_place,
    hull_before,
    rider_refusal,
)
from minecraftia.engine import RULES
from minecraftia.screen_input import DEFAULT_LIMITS
from test_screen_boat import AT, DOCKED, ENTITY, OAK, boat_at
from test_screen_swim import LEVEL
from water_sim import DIMENSION

PIG, COW, CHICKEN = "minecraft:pig", "minecraft:cow", "minecraft:chicken"
NOTHING = (None, 0)
PLACE = (DOCKED, 100.5)
LEFT = {"item": OAK, "at": [101, LEVEL, 100]}
SMALL = {"width": 0.4, "height": 0.7}
NEVER = 10 ** 6  # pas : la créature ne monte pas d'elle-même


def seen(state=ABOARD, entity=PIG):
    return RiderSeen(entity, state, 0.0, PLACE)


class RuleTests(unittest.TestCase):
    def test_an_unread_point_of_the_rim_does_not_end_the_search(self):
        boat, looks = SessionBoat(OAK, ENTITY, AT, PLACE, DIMENSION), []

        def show(point, code="entity_unreadable"):
            looks.append(point)
            if len(looks) == 1:
                raise BoatRefused(code, "")
            return BoatSight(0.0, entity=ENTITY)
        eye = PLACE[0] - 1.5, 66.6, PLACE[1]
        top = PLACE[0], 65.0, PLACE[1]
        self.assertEqual((hull_before(show, eye, boat, top), len(looks)), (looks[1], 2))
        looks.clear()
        with self.assertRaises(BoatRefused):
            hull_before(lambda point: show(point, "moved"), eye, boat, top)

    BOAT = SessionBoat(OAK, ENTITY, AT, (102.5, 100.5))

    def place(self, hull):
        return find_place(lambda point: SimpleNamespace(entity=ENTITY if hull(*point) else None), self.BOAT,
                          (102.5, 100.5))

    def test_a_boat_a_little_aside_is_centred_again(self):
        found = self.place(lambda x, y, z: abs(x - 102.9) < 0.6875 and abs(z - 100.5) < 0.6875)
        self.assertTrue(found.whole)
        self.assertAlmostEqual(found.center[0], 102.8)

    def test_a_place_not_read_whole_is_never_free(self):
        for code, hull in (("boat_not_found", lambda x, y, z: False),
                           ("boat_ambiguous", lambda x, y, z: abs(z - 100.5) < 0.1)):
            with self.subTest(code), self.assertRaises(BoatRefused) as caught:
                self.place(hull)
            self.assertEqual(caught.exception.code, code)

    def test_the_proof_of_a_free_place_ages_and_belongs_to_one_place(self):
        self.assertIsNone(clear_refusal((10.0, PLACE), 11.0, PLACE))
        for code, clear in (("seat_unread", None), ("seat_stale", (10.0 - CLEAR_SECONDS, PLACE)),
                            ("seat_stale", (12.0, PLACE)), ("seat_moved", (10.0, (102.0, 100.5)))):
            with self.subTest(code=code, clear=clear):
                self.assertEqual(clear_refusal(clear, 11.0, PLACE), code)

    def test_a_known_rider_forbids_every_strike(self):
        self.assertIsNone(rider_refusal(self.BOAT))
        self.assertEqual(rider_refusal(replace(self.BOAT, rider=seen())), "rider_aboard")
        self.assertEqual(rider_refusal(replace(self.BOAT, rider=seen(UNVERIFIED))), "rider_unverified")


class RiderCase(sails.SailCase):
    def ready(self, *aboard, rider=None, **options):
        """Joueur à terre, bateau de la session contre la berge ; ``aboard`` : créatures déjà dedans."""
        self.beside(**options)
        for creature in aboard:
            self.enter(creature)
        self.current.boat = replace(self.current.boat, rider=rider)

    def enter(self, creature):
        creature.boat, boat = self.world.boats[0], self.world.boats[0]
        creature.position = [boat.position[0], LEVEL + FLOAT + HEIGHT / 3, boat.position[2]]
        if creature not in self.world.creatures:
            self.world.creatures.append(creature)

    def pair(self):
        """Deux petites créatures, à l'avant et à l'arrière : le centre du bateau montre la coque."""
        found = [SimCreature(DOCKED, 100.5, CHICKEN, **SMALL) for _ in range(2)]
        for creature, z in zip(found, (100.9, 100.1), strict=True):
            self.enter(creature)
            creature.position[2] = z
        return found

    @staticmethod
    def animal(entity=PIG, **size):
        return SimCreature(DOCKED, 100.5, entity, **size)

    @staticmethod
    def gone(creature):
        creature.boat, creature.cooldown, creature.position = None, NEVER, [120.0, 65.0, 120.0]

    @staticmethod
    def in_front(creature, player=0.0):
        """Debout entre le joueur, qui a pu avancer jusqu'au bord (``player`` : son x), et le bateau."""
        creature.boat, creature.cooldown = None, NEVER
        creature.position = [max(100.95, player + 0.3), 65.0, 100.5]

    def rider(self, request):
        self.current = ScreenRider(
            self.inputs, self.world, self.world.scan, self.turn, self.profile, self.terrain, self.fluids,
            zone_ok=lambda position: self.zone_ok(position), gain=lambda: self.world.gain, look_limits=DEFAULT_LIMITS,
            boat=self.current.boat, dimension=DIMENSION)
        return self.current.perform(request)

    def load(self, entity=PIG, seconds=20):
        return self.rider(lambda rider: rider.load(entity, seconds))

    def check(self):
        return self.rider(ScreenRider.check)

    def unload(self):
        return self.rider(ScreenRider.unload)

    def state(self):
        rider = self.current.boat.rider
        return None if rider is None else rider.state

    def unhurt(self, strikes=0):
        self.assertEqual(([creature.hurt for creature in self.world.creatures], len(self.world.strikes)),
                         ([0] * len(self.world.creatures), strikes))
        self.assertEqual(len(self.world.boats), 1)


class StrikeTests(RiderCase):
    """Un bateau occupé, ambigu ou non lu n'est jamais frappé ; un passager, jamais non plus."""

    def test_a_free_boat_is_recovered(self):
        self.ready()
        self.recover()
        self.assertIsNone(self.ended("recovered", "recovered", in_boat=False)["left"])
        self.assertEqual((self.world.held, self.world.boats), ((OAK, 1), []))

    def test_any_creature_aboard_leaves_the_boat_and_tells_where(self):
        for creature in (self.animal(), self.animal(COW, height=1.4), self.animal(CHICKEN, **SMALL),
                         self.animal("minecraft:zombie", width=0.6, height=1.95)):
            with self.subTest(creature.entity):
                self.ready(creature)
                self.refused("boat_occupied", self.recover)
                self.assertEqual(self.current.report()["left"], LEFT)
                self.unhurt()

    def test_small_creatures_away_from_the_middle_are_found_before_the_first_strike(self):
        self.ready()
        self.pair()
        self.refused("boat_occupied", self.recover)
        self.assertEqual(self.current.report()["left"], LEFT)
        self.unhurt()

    def test_a_creature_that_boards_between_two_strikes_stops_them(self):
        self.ready()
        self.when(lambda world: world.strikes, lambda world: self.enter(self.animal()))
        self.recover()
        self.assertEqual(self.ended("stopped", "other_entity", in_boat=False)["left"], LEFT)
        self.unhurt(strikes=1)

    def test_an_animal_before_the_boat_at_the_moment_of_the_strike_is_not_struck(self):
        self.ready()
        creature = self.animal()

        def step_in(world):
            self.in_front(creature, world.position[0])
            world.creatures.append(creature)
        self.when(lambda world: world.strikes, step_in)
        self.recover()
        self.ended("stopped", "other_entity", in_boat=False)
        self.unhurt(strikes=1)

    def test_an_old_proof_is_made_again_before_the_next_strike(self):
        self.ready()

        def later(world):
            self.pair()  # invisibles au centre, là où le coup est visé
            self.clock.advance(CLEAR_SECONDS + 1)
        self.when(lambda world: world.strikes, later)
        self.recover()
        self.ended("stopped", "boat_occupied", in_boat=False)
        self.unhurt(strikes=1)

    def test_an_entity_not_read_after_a_strike_stops_them(self):
        self.ready()
        self.when(lambda world: world.strikes, lambda world: setattr(world, "entity_read", False))
        self.recover()
        self.ended("stopped", "entity_unreadable", in_boat=False)
        self.unhurt(strikes=1)

    def test_a_rider_the_session_knows_is_guarded_before_the_gaze(self):
        for state, code in ((ABOARD, "rider_aboard"), (UNVERIFIED, "rider_unverified")):
            with self.subTest(state):
                self.ready(rider=seen(state))  # l'écran montrerait un bateau vide : la session, elle, ne sait pas
                self.refused(code, self.recover)
                self.assertEqual((self.world.yaw, self.world.pitch), (0.0, 0.0))
                self.assertEqual(self.current.report()["left"], LEFT)
                self.unhurt()


class BoardTests(RiderCase):
    def test_a_boat_with_an_unexpected_creature_is_not_used(self):
        for code, creature in (("other_entity", self.animal()), ("boat_occupied", self.animal(CHICKEN, **SMALL))):
            with self.subTest(code):
                self.ready(creature)
                self.refused(code, self.board)
        self.ready()
        self.pair()
        self.refused("boat_occupied", self.board)
        self.unhurt()

    def test_the_player_boards_beside_the_rider_by_pressing_on_the_hull(self):
        self.ready(self.animal(), rider=seen())
        self.board()
        report = self.ended("boarded", "boarded", in_boat=True)
        self.assertEqual(report["rider"], {"entity": PIG, "state": UNVERIFIED})  # plus lisible une fois assis
        self.assertIs(self.world.riding, self.world.boats[0])
        self.assertEqual(self.world.uses, 1)

    def test_a_rider_absent_or_replaced_is_told_before_any_press(self):
        for code, creatures in (("rider_lost", ()), ("boat_occupied", (self.animal(COW, height=1.4),))):
            with self.subTest(code):
                self.ready(*creatures, rider=seen())
                self.refused(code, self.board)


class LoadTests(RiderCase):
    def coming(self, entity=PIG, **size):
        """Animal qui longe la berge jusqu'à toucher le bateau."""
        return SimCreature(100.6, 106.5, entity, velocity=(0.0, -1.0), **size)

    def test_an_animal_that_boards_is_proven_aboard_without_any_key(self):
        for entity, size in ((PIG, {}), (CHICKEN, {"width": 0.6, "height": 0.7})):
            with self.subTest(entity):
                self.ready(creatures=[self.coming(entity, **size)])
                self.load(entity)
                report = self.ended("loaded", "loaded", in_boat=False)
                self.assertEqual(report["rider"], {"entity": entity, "state": ABOARD})
                self.assertIs(self.world.creatures[0].boat, self.world.boats[0])
                self.assertEqual(self.keys, [])

    def test_another_creature_makes_the_boat_unusable(self):
        self.ready(creatures=[self.coming(COW, height=1.4)])
        self.load()
        self.ended("stopped", "boat_occupied", in_boat=False)
        self.assertIsNone(self.state())

    def test_the_wait_is_bounded(self):
        self.ready()
        began = self.clock()
        self.load(seconds=6)
        self.ended("stopped", "not_loaded", in_boat=False)
        self.assertLess(self.clock() - began, 12.0)

    def test_an_animal_standing_before_the_boat_is_not_aboard(self):
        creature = self.animal()
        self.gone(creature)
        self.ready(creatures=[creature])
        began = self.clock()
        self.when(lambda world: self.clock() > began + 3.0, lambda world: self.in_front(creature))
        self.load(seconds=10)
        self.ended("stopped", "not_loaded", in_boat=False)
        self.assertIsNone(self.state())

    def test_an_animal_standing_on_the_hull_is_not_aboard(self):
        for entity, size in ((PIG, {}), (CHICKEN, SMALL), (COW, {"height": 1.4})):
            with self.subTest(entity):
                self.ready()
                creature = self.animal(entity, y=AT[1] + 1.086, **size)  # dessus de la coque, mesuré en jeu
                creature.cooldown = NEVER
                began = self.clock()
                self.when(lambda world, began=began: self.clock() > began + 3.0,
                          lambda world, creature=creature: world.creatures.append(creature))
                self.load(entity, seconds=10)
                self.ended("stopped", "not_loaded", in_boat=False)
                self.assertIsNone(self.state())

    def test_refusals_press_nothing(self):
        record = SessionBoat(OAK, ENTITY, AT, PLACE, DIMENSION)
        cases = (("no_session_boat", {"session": None}, PIG), ("animal_not_supported", {}, "minecraft:horse"),
                 ("one_seat", {"session": replace(record, item="minecraft:oak_chest_boat")}, PIG),
                 ("raft_unproven", {"session": replace(record, item="minecraft:bamboo_raft")}, PIG),
                 ("still_aboard", {"session": replace(record, aboard=True)}, PIG),
                 ("boat_broken", {"session": replace(record, broken=True)}, PIG),
                 ("other_dimension", {"session": replace(record, dimension="minecraft:the_nether")}, PIG),
                 ("already_loaded", {"session": replace(record, rider=seen())}, PIG),
                 ("out_of_reach", {"session": replace(record, near=(108.5, 100.5))}, PIG),
                 ("out_of_zone", {"zone_ok": lambda position: position[0] < 101}, PIG),
                 ("boat_not_found", {"boats": []}, PIG))
        for code, options, entity in cases:
            with self.subTest(code):
                self.beside(**options)
                self.refused(code, lambda entity=entity: self.load(entity))
        self.ready(self.animal())  # même espèce, mais la session ne l'y a pas fait monter
        self.refused("boat_occupied", self.load)

    def test_an_emergency_stop_or_a_lost_focus_ends_the_wait(self):
        for code, name, value in (("stopped", "stop_file", lambda: True), ("focus_lost", "lost_focus_at", self.now)):
            with self.subTest(code):
                self.ready()
                began = self.clock()
                self.when(lambda world, began=began: self.clock() > began + 4.0,
                          lambda world, name=name, value=value: setattr(self.desktop, name, value()))
                with self.assertRaises(InputAborted):
                    self.load(seconds=30)
                self.ended("interrupted", code, in_boat=False)
                self.assertEqual((self.keys, self.state()), ([], None))
                self.assertLess(self.clock() - began, 8.0)

    def now(self):
        return self.clock()


class CheckTests(RiderCase):
    def test_the_rider_read_again_from_the_ground_is_aboard(self):
        self.ready(self.animal(), rider=seen(UNVERIFIED))
        self.check()
        self.assertEqual(self.ended("rider_aboard", "rider_aboard", in_boat=False)["rider"]["state"], ABOARD)
        self.assertEqual(self.keys, [])

    def test_a_rider_lost_on_the_way_is_told_with_its_last_place(self):
        self.ready(rider=seen(UNVERIFIED))
        self.check()
        report = self.ended("stopped", "rider_lost", in_boat=False)
        self.assertEqual(report["lost"], {"entity": PIG, "last_seen": [101, LEVEL, 100]})
        self.assertIsNone(self.state())

    def test_what_is_not_read_stays_unverified(self):
        creature = self.animal()
        self.ready(creature, rider=seen(UNVERIFIED))
        self.in_front(creature)
        self.check()
        self.ended("stopped", "rider_hidden", in_boat=False)
        self.assertEqual(self.state(), UNVERIFIED)
        self.ready(self.animal(COW, height=1.4), rider=seen(UNVERIFIED))
        self.check()
        self.ended("stopped", "boat_occupied", in_boat=False)
        self.assertEqual(self.state(), UNVERIFIED)
        self.ready(rider=seen(UNVERIFIED))
        self.world.entity_read = False
        self.refused("entity_unreadable", self.check)
        self.assertEqual(self.state(), UNVERIFIED)


class UnloadTests(RiderCase):
    def led(self, held=(LEAD, 2), **options):
        creature = self.animal()
        self.ready(creature, rider=seen(), **options)
        self.world.held = held
        return creature

    def test_one_press_with_a_lead_brings_the_animal_down(self):
        creature = self.led()
        self.unload()
        report = self.ended("unloaded", "unloaded", in_boat=False)
        self.assertEqual((report["count"], self.world.uses, len(self.pressed("use"))), ([2, 1], 1, 1))
        self.assertEqual((creature.boat, creature.leashed, self.state()), (None, True, None))
        self.assertEqual(self.pressed("attack"), [])
        self.unhurt()

    def test_a_lead_without_effect_is_a_known_failure(self):
        self.led()
        self.world.leads = False
        self.unload()
        self.ended("stopped", "not_unloaded", in_boat=False)
        self.assertEqual((self.state(), self.world.uses), (ABOARD, 1))

    def test_an_animal_still_aboard_is_never_said_down(self):
        creature = self.led()
        self.when(lambda world: creature.leashed, lambda world: self.enter(creature))
        self.unload()
        self.ended("stopped", "still_aboard", in_boat=False)
        self.assertEqual(self.state(), ABOARD)

    def test_an_empty_boat_without_the_lead_used_is_a_lost_rider(self):
        creature = self.led()
        self.world.leads = False
        self.when(lambda world: world.uses, lambda world: self.gone(creature))
        self.unload()
        self.ended("stopped", "rider_lost", in_boat=False)

    def test_an_animal_that_hides_the_boat_proves_nothing(self):
        creature = self.led()
        self.when(lambda world: creature.leashed, lambda world: self.in_front(creature))
        self.unload()
        self.ended("stopped", "unload_unproven", in_boat=False)
        self.assertEqual(self.state(), UNVERIFIED)

    def test_the_animal_must_be_read_just_before_the_press(self):
        creature, looks = self.led(), []
        turn = self.turn

        def watched(yaw, pitch):
            looks.append(1)
            if len(looks) == 13:  # place (neuf), coque, au-dessus du dos, animal relu, puis appui
                self.gone(creature)
            turn(yaw, pitch)
        self.turn = watched
        try:
            self.refused("other_entity", self.unload)
        finally:
            del self.turn

    def test_refusals_press_nothing(self):
        for code, held in (("lead_not_held", (OAK, 1)), ("lead_not_held", NOTHING), ("held_unknown", (LEAD, None))):
            with self.subTest(code=code, held=held):
                self.led(held)
                self.refused(code, self.unload)
        self.ready()
        self.refused("no_rider", self.unload)

    def test_a_cut_press_sends_nothing_more_and_the_rider_stays_unverified(self):
        for code, name, value in (("stopped", "stop_file", lambda: True), ("focus_lost", "lost_focus_at", self.now)):
            with self.subTest(code):
                self.led()
                cut = []

                def effect(world, name=name, value=value, cut=cut):
                    cut.append(self.clock())
                    setattr(self.desktop, name, value())
                self.when(lambda world: "use" in world.keys, effect)
                with self.assertRaises(InputAborted):
                    self.unload()
                self.ended("interrupted", code, in_boat=None)
                self.no_press_after(cut[0])
                self.desktop.stop_file, self.desktop.lost_focus_at, count = False, None, len(self.keys)
                gaze = self.world.yaw, self.world.pitch
                self.current.perform(ScreenRider.reconcile)
                self.ended("stopped", "unload_unproven", in_boat=False)
                self.assertEqual((len(self.keys), self.state()), (count, UNVERIFIED))
                self.assertEqual((self.world.yaw, self.world.pitch), gaze)

    def seated_instead(self):
        """La laisse n'agit pas et l'appui fait monter le joueur."""
        self.led()
        self.world.leads = False
        self.when(lambda world: world.uses, lambda world: setattr(world, "riding", world.boats[0]))

    def test_a_player_seated_instead_is_reported_aboard(self):
        self.seated_instead()
        self.unload()
        report = self.ended("stopped", "boarded_instead", in_boat=True)
        self.assertEqual((report["session"]["aboard"], self.state(), self.world.uses), (True, UNVERIFIED, 1))

    def test_a_player_seated_during_a_cut_is_found_aboard_by_readings_alone(self):
        self.seated_instead()
        effect = self.world.on_tick

        def cut(world):
            effect(world)
            self.desktop.stop_file = self.desktop.stop_file or bool(world.uses)
        self.world.on_tick = cut
        with self.assertRaises(InputAborted):
            self.unload()
        self.ended("interrupted", "stopped", in_boat=None)
        self.world.on_tick = effect
        self.desktop.stop_file, count, gaze = False, len(self.keys), (self.world.yaw, self.world.pitch)
        self.current.perform(ScreenRider.reconcile)
        self.ended("stopped", "boarded_instead", in_boat=True)
        self.assertEqual((len(self.keys), (self.world.yaw, self.world.pitch)), (count, gaze))

    def test_the_place_of_the_player_comes_from_readings_made_after_the_press(self):
        self.led()
        self.when(lambda world: world.uses, lambda world: setattr(world, "blind", lambda now: True))
        self.unload()
        self.ended("uncertain", "place_unproven", in_boat=None)
        self.world.blind = lambda now: False
        self.current.perform(ScreenRider.reconcile)
        self.ended("stopped", "unload_unproven", in_boat=False)
        self.assertEqual((self.state(), self.world.uses), (UNVERIFIED, 1))

    def now(self):
        return self.clock()


class EngineTests(RiderCase):
    settle, propose = boats.EngineTests.settle, boats.EngineTests.propose

    def start(self, **options):
        creature = SimCreature(100.6, 107.5, velocity=(0.0, -1.0))
        boats.EngineTests.start(self, lambda case: case.beside(
            boats=[boat_at(DOCKED, yaw=sails.EAST)], creatures=[creature], **options))
        self.control.internal = frozenset(INTERNAL_QUALIFIED)
        self.world.leash_spot = (111.5, 65.0, 104.5)
        return creature

    def confirmed(self, name, status, **args):
        result = self.propose(name, **args)
        self.assertEqual((result["status"], result["boat"]["status"]), ("confirmed", status), result)
        self.assertIsNone(self.engine.pending)
        self.released()
        return result["boat"]

    def carry(self):
        self.confirmed("load_rider", "loaded", entity=PIG, seconds=20)
        self.confirmed("board_boat", "boarded")
        self.confirmed("sail_segment", "arrived", to=[109, 100])
        self.confirmed("leave_boat", "landed", seconds=30)

    def test_an_animal_is_loaded_carried_and_unloaded_then_the_boat_is_taken_back(self):
        creature = self.start()
        self.carry()
        self.assertEqual(self.control.boat.rider.state, UNVERIFIED)
        result = self.propose("recover_boat")  # encore occupé : jamais cassé
        self.assertEqual((result["status"], result["detail_code"]), ("refused", "rider_unverified"), result)
        self.confirmed("check_rider", "rider_aboard")
        self.assertGreater(creature.position[0], 107.0)
        self.assertEqual(self.propose("recover_boat")["detail_code"], "rider_aboard")
        self.assertEqual(self.world.strikes, [])
        self.world.held = (LEAD, 1)
        self.confirmed("unload_rider", "unloaded")
        self.assertIsNone(creature.boat)
        self.confirmed("recover_boat", "recovered")
        self.assertEqual((creature.hurt, self.world.held, self.control.boat), (0, (OAK, 1), None))

    def test_a_rider_lost_on_the_way_is_a_failure_then_the_boat_is_free_again(self):
        creature = self.start()
        self.when(lambda world: world.position[0] > 104, lambda world: self.gone(creature))
        self.carry()
        result = self.propose("check_rider")
        self.assertEqual((result["status"], result["boat"]["reason"]), ("failed", "rider_lost"), result)
        self.assertEqual(result["boat"]["lost"]["entity"], PIG)
        self.assertIsNone(self.engine.pending)
        self.confirmed("recover_boat", "recovered")

    def test_a_block_behind_the_animal_that_forbids_a_click_presses_nothing(self):
        def prepare():
            boats.EngineTests.start(self, lambda case: case.ready(case.animal(), rider=seen()))
            self.control.internal, self.control.boat = frozenset(INTERNAL_QUALIFIED), self.current.boat
            self.world.held = (LEAD, 1)
        self.held_back(prepare, "unload_rider")
        prepare()
        self.confirmed("unload_rider", "unloaded")  # mêmes conditions, bloc ordinaire
        self.assertEqual(self.aims, [0])

    def test_a_cut_press_is_closed_without_any_input(self):
        self.start()
        self.confirmed("load_rider", "loaded", entity=PIG)
        self.world.held = (LEAD, 1)
        self.when(lambda world: "use" in world.keys, lambda world: setattr(self.desktop, "stop_file", True))
        result = self.propose("unload_rider")
        self.assertEqual((result["status"], result["code"]), ("uncertain", "stopped"), result)
        self.desktop.stop_file, count = False, len(self.keys)
        result = self.engine.reconcile()
        self.assertEqual((result["status"], result["boat"]["reason"]), ("failed", "unload_unproven"), result)
        self.assertEqual((len(self.keys), self.engine.pending), (count, None))
        self.assertEqual(self.propose("recover_boat")["detail_code"], "rider_unverified")

    def test_internal_only_and_bounded(self):
        self.start()
        self.assertFalse(set(RIDER_CAPABILITIES) & set(RULES))
        self.assertLessEqual(set(RIDER_CAPABILITIES), set(INTERNAL_QUALIFIED))
        self.assertEqual(self.propose("load_rider", internal=False, entity=PIG)["status"], "refused")
        self.assertEqual(self.propose("load_rider", entity=PIG, seconds=600)["status"], "refused")
        self.assertEqual(self.keys, [])


class RiderEnv(ferries.FerryEnv):
    """Bateau de la session déjà posé, un animal dedans."""

    def __init__(self, gone=False):
        super().__init__(ferries.LAKE, position=ferries.WEST, carried=False)
        self.gone = gone
        # C6 : lac élargi (``test_travel_boat.LAKE``), le bateau est toujours à trois cases de la berge.
        self.boat = SessionBoat(OAK, ENTITY, (86, LEVEL, 100), (86.5, 100.5), rider=seen())

    def rider_offered(self):
        return True

    def _check_rider(self, args):
        if not self.gone:
            return self.done("rider_aboard", False)
        self.boat = replace(self.boat, rider=None)
        found = ferries.told("stopped", "rider_lost", False)
        found.data["boat"]["lost"] = {"entity": PIG, "last_seen": [86, LEVEL, 100]}
        return found


class TripTests(unittest.TestCase):
    def test_a_trip_leaves_the_boat_with_its_rider(self):
        env = RiderEnv()
        found = ferries.move(env)
        self.assertEqual(found.status, "succeeded", found.evidence)
        self.assertEqual((env.names().count("check_rider"), env.names().count("recover_boat")), (1, 0))
        self.assertEqual(found.evidence["boat_left"], {"item": OAK, "at": [117, LEVEL, 100]})
        self.assertEqual(found.evidence["rider"], {"entity": PIG, "state": "aboard"})

    def test_a_rider_lost_on_the_way_is_told_and_the_trip_goes_on(self):
        env = RiderEnv(gone=True)
        found = ferries.move(env)
        self.assertEqual(found.status, "succeeded", found.evidence)
        names = env.names()
        self.assertEqual(names[names.index("check_rider") + 1], "recover_boat")
        self.assertIsNone(found.evidence["boat_left"])
        self.assertEqual(found.evidence["rider"],
                         {"entity": PIG, "state": "lost", "last_seen": [86, LEVEL, 100]})


assert issubclass(ScreenSailer, boats.ScreenBoater)  # ``board`` et ``recover`` : mêmes gardes pour les deux

if __name__ == "__main__":
    unittest.main()
