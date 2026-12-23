"""Bateau, décisions pures (``minecraftia.boat``) et simulateur (``boat_sim``) : BAT-01, BAT-02, BAT-03, BAT-05. **En
simulation** : lectures construites à la main, aucune fenêtre, aucune entrée."""

import sys
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import screen_fixtures as fx
from boat_sim import FLOAT, BoatWorld, SimBoat
from minecraftia.block_place import Held
from minecraftia.boat import (
    ABSENT,
    DEFAULT_BOAT_LIMITS,
    IN_WATER,
    LANDED,
    ON_BOAT,
    PARTIAL,
    PLACED,
    SEATED,
    BoatLimits,
    BoatSight,
    LeaveWatch,
    SeatWatch,
    boat_entities,
    boat_kind,
    dock,
    place_effect,
    place_refusal,
)
from minecraftia.engine import parameters
from minecraftia.hotbar import HoldIntent, plan_hold
from minecraftia.state import Uncertain
from minecraftia.swim import Shore, SwimReading
from test_hold_plan import hotbar

LEVEL = 64
AT = (102, LEVEL, 100)
ASHORE, SEAT = (100.5, 65.0, 100.5), (102.5, 64.111, 100.5)
POND = {(x, z) for x in range(101, 110) for z in range(99, 102)}
OAK = "minecraft:oak_boat"
BOATS = (OAK, "minecraft:cherry_boat", "minecraft:oak_chest_boat", "minecraft:bamboo_raft",
         "minecraft:bamboo_chest_raft", "biomes:palm_boat", "biomes:palm_chest_boat")


class ItemTests(unittest.TestCase):
    """BAT-01."""

    def test_boats_and_rafts_of_any_namespace(self):
        self.assertEqual([boat_kind(item) for item in BOATS],
                         ["boat", "boat", "boat", "raft", "raft", "boat", "boat"])

    def test_neighbours_are_not_boats(self):
        for item in ("minecraft:boat", "minecraft:_boat", "minecraft:oak_boats", "minecraft:raft", "oak_boat",
                     "minecraft:minecart", "minecraft:oak_boat_frame", "minecraft:Oak_boat", "", None, 3):
            with self.subTest(item=item):
                self.assertIsNone(boat_kind(item))
                self.assertEqual(boat_entities(item), frozenset())

    def test_an_item_places_the_common_entity_or_its_own(self):
        self.assertEqual(boat_entities(OAK), {"minecraft:boat", OAK})
        self.assertEqual(boat_entities("minecraft:oak_chest_boat"),
                         {"minecraft:chest_boat", "minecraft:oak_chest_boat"})
        self.assertLessEqual({"minecraft:boat", "minecraft:bamboo_raft"}, boat_entities("minecraft:bamboo_raft"))
        self.assertLessEqual({"minecraft:boat", "biomes:boat", "biomes:palm_boat"}, boat_entities("biomes:palm_boat"))
        self.assertNotIn("minecraft:chest_boat", boat_entities(OAK))

    def test_hold_item_takes_each_of_them_in_hand(self):
        for item in BOATS:
            with self.subTest(item):
                self.assertEqual(parameters("hold_item", {"item": item}), {"item": item})
                plan = plan_hold(HoldIntent(item=item), hotbar([None] * 4 + [item] + [None] * 4, selected=0))
                self.assertEqual((plan.status, plan.slot), ("select", 4))


class PlaceTests(unittest.TestCase):
    """BAT-02."""

    def test_the_player_must_not_stand_where_the_boat_goes(self):
        terrain, fluids = BoatWorld(fx.FakeClock(), POND, ASHORE).maps()
        self.assertIsNone(place_refusal(terrain, fluids, ASHORE, AT))
        self.assertEqual(place_refusal(terrain, fluids, (101.6, 65.0, 100.5), AT), "player_in_the_way")

    def test_only_the_boat_and_the_quantity_together_prove_a_placement(self):
        seen = BoatSight(1.0, True, ASHORE, True, "minecraft:boat", None, False, Held(None, 0, 0))
        same = Held(OAK, 1, 0)
        cases = ((PLACED, {}), (PARTIAL, {"held": same}), (PARTIAL, {"entity": None}),
                 (PARTIAL, {"entity": "minecraft:chest_boat"}), (PARTIAL, {"entity_known": False}),
                 (PARTIAL, {"held": None}), (PARTIAL, {"held": Held(None, 0, 3)}), (PARTIAL, {"world": False}),
                 (ABSENT, {"entity": None, "held": same, "water": AT}),
                 (PARTIAL, {"entity": None, "held": same, "water": None}),  # regard peut-être ailleurs
                 (PARTIAL, {"entity": "minecraft:pig", "held": same, "water": AT}))
        for number, (expected, changes) in enumerate(cases):
            with self.subTest(number=number):
                self.assertEqual(place_effect(same, replace(seen, **changes), AT), expected)

    def test_a_stack_loses_exactly_one(self):
        for count, expected in ((2, PLACED), (3, PARTIAL), (1, PARTIAL)):
            with self.subTest(count):
                sight = BoatSight(1.0, True, ASHORE, True, "minecraft:boat", AT, False, Held(OAK, count, 0))
                self.assertEqual(place_effect(Held(OAK, 3, 0), sight, AT), expected)


class SeatTests(unittest.TestCase):
    """BAT-03 : chaque garde de ``SeatWatch``, seule en cause."""

    def watch(self, positions, *, reference=ASHORE, since=0.0, kind="boat", step=0.1):
        self.seen = SeatWatch(reference, (102.5, 100.5), LEVEL, kind, since)
        return any([self.seen.step(SwimReading(step * (i + 1), position, None if position is None else 0.0))
                    for i, position in enumerate(positions)])

    def test_two_spaced_readings_in_the_seat_prove_it(self):
        self.assertTrue(self.watch([SEAT] * 8))
        self.assertTrue(self.watch([(102.5, 64.423, 100.5)] * 8, kind="raft"))

    def test_a_single_reading_or_readings_too_close_do_not(self):
        self.assertFalse(self.watch([SEAT]))
        self.assertFalse(self.watch([SEAT] * 3))

    def test_a_player_on_the_bank_is_not_aboard(self):
        self.assertFalse(self.watch([ASHORE] * 8))
        self.assertTrue(self.seen.unmoved)
        self.assertFalse(self.watch([(101.5, 65.0, 100.5)] * 8))
        self.assertFalse(self.seen.unmoved)

    def test_a_player_already_at_that_place_and_height_proves_nothing(self):
        self.assertFalse(self.watch([SEAT] * 8, reference=(102.6, 64.13, 100.5)))

    def test_the_seat_must_be_where_the_boat_was_aimed(self):
        self.assertFalse(self.watch([(104.0, 64.111, 100.5)] * 8))

    def test_a_swimmer_next_to_the_boat_is_not_aboard(self):
        sinking = [(101.6, 64.25 - 0.025 * i, 100.5) for i in range(30)]
        self.assertFalse(self.watch(sinking, step=0.05))
        self.assertFalse(self.watch([(101.6, 64.0, 100.5)] * 8))  # pieds au fond d'une eau d'un bloc

    def test_readings_before_the_end_of_the_press_or_lost_do_not_count(self):
        self.assertFalse(self.watch([SEAT] * 8, since=5.0))
        self.assertFalse(self.watch([SEAT] * 3 + [None] + [SEAT] * 3))


class LeaveTests(unittest.TestCase):
    """BAT-05."""

    SEAT = (101.7, 64.111, 100.5)
    SHORE = Shore((101, LEVEL, 100), (100, 65, 100))

    def watch(self, positions, *, since=0.0):
        watch = LeaveWatch(self.SEAT, LEVEL, "boat", (self.SHORE,), lambda column: column in POND, since)
        found = [watch.step(SwimReading(0.1 * (i + 1), position, 0.0)) for i, position in enumerate(positions)]
        return next((state for state in found if state is not None), None), watch.last()

    def test_each_place_is_told_apart(self):
        cases = ((LANDED, (100.43, 65.0, 100.5)), (ON_BOAT, (101.7, 65.086, 100.5)), (IN_WATER, (101.7, 63.4, 101.6)))
        for state, position in cases:
            with self.subTest(state):
                self.assertEqual(self.watch([position] * 8)[0], state)
                self.assertIsNone(self.watch([position] * 3)[0])
                self.assertIsNone(self.watch([position] * 8, since=5.0)[0])

    def test_a_player_still_seated_is_never_out_even_when_the_boat_drifts(self):
        drifting = [(101.7 + 0.2 * i, 64.111, 100.5) for i in range(8)]
        for positions in ([self.SEAT] * 8, drifting):
            self.assertEqual(self.watch(positions), (None, SEATED))

    def test_a_player_sinking_through_the_seat_height_is_not_seated(self):
        self.assertEqual(self.watch([(101.7, 64.2 - 0.02 * i, 101.6) for i in range(8)]), (None, None))

    def test_a_player_passing_by_or_at_another_height_has_not_landed(self):
        self.assertIsNone(self.watch([(100.9 - 0.1 * i, 65.0, 100.5) for i in range(8)])[0])
        self.assertIsNone(self.watch([(100.43, 65.5, 100.5)] * 8)[0])
        self.assertIsNone(self.watch([(100.43, 65.0, 103.5)] * 8)[0])  # colonne qui n'est pas une berge connue

    def test_the_way_out_must_lead_onto_a_bank_level_with_the_water(self):
        shore, yaw = dock((self.SHORE,), self.SEAT, LEVEL)
        self.assertEqual((shore, yaw), (self.SHORE, 90.0))
        self.assertIsNone(dock((self.SHORE,), SEAT, LEVEL))  # trop loin
        self.assertIsNone(dock((replace(self.SHORE, feet=(100, 66, 100)),), self.SEAT, LEVEL))
        self.assertIsNone(dock((), self.SEAT, LEVEL))

    def test_bounds_are_checked(self):
        for value in (0.0, -1.0, float("nan"), True):
            with self.subTest(value), self.assertRaises(Uncertain):
                BoatLimits(board_radius=value)
        self.assertEqual(DEFAULT_BOAT_LIMITS, BoatLimits())


class SimulatorTests(unittest.TestCase):
    """Le simulateur a bien un bateau : élan, dérive, cap distinct du regard."""

    def sail(self, x=102.5, *, yaw=0.0, **options):
        self.clock, self.boat = fx.FakeClock(), SimBoat(x, LEVEL + FLOAT, 100.5, yaw=yaw)
        self.world = BoatWorld(self.clock, POND, (x, self.boat.seat, 100.5), boats=[self.boat], **options)
        self.world.riding = self.boat

    def wait(self, seconds):
        self.clock.advance(seconds)
        self.world.run()

    def test_it_floats_with_its_passenger_at_the_supposed_heights(self):
        self.sail()
        self.wait(2.0)
        self.assertAlmostEqual(self.boat.position[1] - LEVEL, DEFAULT_BOAT_LIMITS.float_height, delta=0.01)
        self.assertAlmostEqual(self.world.position[1] - LEVEL, DEFAULT_BOAT_LIMITS.seat_boat, delta=0.01)
        self.boat.raft = True
        self.wait(0.1)
        self.assertAlmostEqual(self.world.position[1] - LEVEL, DEFAULT_BOAT_LIMITS.seat_raft, delta=0.01)

    def test_it_moves_along_its_heading_not_the_gaze_and_keeps_its_momentum(self):
        self.sail(yaw=-90.0)
        self.world.yaw = 0.0
        self.world.press("forward")
        self.wait(0.5)
        self.world.release("forward")
        released = self.boat.position[0]
        self.assertGreater(released, 103.0)
        self.assertAlmostEqual(self.boat.position[2], 100.5, delta=0.01)
        self.wait(0.5)
        self.assertGreater(self.boat.position[0], released + 0.5)
        self.assertAlmostEqual(self.world.position[0], self.boat.position[0])

    def test_a_current_carries_it_without_any_key(self):
        self.sail(current=(0.0, 0.3))
        self.wait(2.0)
        self.assertGreater(self.boat.position[2], 100.7)
        self.assertAlmostEqual(self.world.position[2], self.boat.position[2])


if __name__ == "__main__":
    unittest.main()
