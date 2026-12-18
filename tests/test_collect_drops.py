"""Lot R1 de « ramasser » : fonctions pures de ``minecraftia.collect_drops`` (validation du but, rangement prévu, place,
boîte de ramassage, jugement du gain, adaptation de ``break_block``, configuration). Aucune entrée, aucune lecture."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.collect_drops import (
    CollectDropsGoal,
    CollectSettings,
    PlayerReading,
    in_pickup_box,
    judge,
    load_collect_drops,
    parse_collect_drops,
    parse_collect_goal,
    pickup_column,
    predict_slots,
    request_from_break,
    room_for,
)
from minecraftia.state import Config, Uncertain, Zone

COBBLE, DIRT, SWORD = "minecraft:cobblestone", "minecraft:dirt", "minecraft:iron_sword"
CONFIG = SimpleNamespace(zone=Zone((100.5, 65.0, 100.5), (93, 62, 93), (112, 70, 112), 20, 2))


def reading(*stacks, source="full", selected=0, offhand=None, fill=None):
    """``PlayerReading`` : ``stacks`` : ``{index: cellule}`` ; ``fill`` : cellule des autres cases."""
    slots = [fill] * 36
    for index, cell in dict(stacks[0] if stacks else {}).items():
        slots[index] = cell
    if source == "hotbar":
        slots[9:] = [False] * 27
    return PlayerReading(source, tuple(slots), selected, offhand)


class GoalParsingTests(unittest.TestCase):
    def test_a_full_goal_is_normalised(self):
        goal = parse_collect_goal({"kind": "collect_drops", "at": [101, 65, 100], "item": "cobblestone",
                                   "quantity": 3}, CONFIG)
        self.assertEqual(goal, CollectDropsGoal((101, 65, 100), COBBLE, 3))

    def test_item_and_quantity_are_optional(self):
        goal = parse_collect_goal({"kind": "collect_drops", "at": [101, 65, 100]}, CONFIG)
        self.assertEqual((goal.item, goal.quantity), (None, None))

    def test_invalid_goals_are_refused(self):
        base = {"kind": "collect_drops", "at": [101, 65, 100]}
        for bad in ({**base, "extra": 1}, {**base, "at": [1.5, 65, 100]}, {**base, "at": [1, 2]}, {**base, "at": None},
                    {**base, "item": "Bad Item"}, {**base, "item": 3}, {**base, "quantity": 0},
                    {**base, "quantity": 65}, {**base, "quantity": True}, {**base, "quantity": "2"},
                    {**base, "kind": "mine"}, "collect_drops"):
            with self.assertRaises(Uncertain, msg=bad):
                parse_collect_goal(bad, CONFIG)

    def test_a_centre_outside_the_zone_is_refused(self):
        with self.assertRaises(Uncertain) as caught:
            parse_collect_goal({"kind": "collect_drops", "at": [140, 65, 100]}, CONFIG)
        self.assertIn("zone", str(caught.exception))
        # le centre doit tenir avec la marge de la marche (0,5) : le bord du volume est refusé
        parse_collect_goal({"kind": "collect_drops", "at": [93, 65, 100]}, CONFIG)  # 93,5 : exactement la marge
        with self.assertRaises(Uncertain):
            parse_collect_goal({"kind": "collect_drops", "at": [92, 65, 100]}, CONFIG)

    def test_goals_parse_accepts_the_kind_and_keeps_craft_and_smelt(self):
        from minecraftia.goals import parse_goal
        self.assertIsInstance(parse_goal({"kind": "collect_drops", "at": [101, 65, 100]}, CONFIG), CollectDropsGoal)
        with self.assertRaises(Uncertain) as caught:
            parse_goal({"kind": "mine"}, CONFIG)
        self.assertIn("collect_drops", str(caught.exception))


class BreakAdapterTests(unittest.TestCase):
    """``request_from_break`` suit la vraie forme du champ ``break`` (``BreakResult.to_dict()``)."""

    BROKEN = {"status": "broken", "reason": "target_changed", "released": "broken", "position": [101, 65, 100],
              "block": "minecraft:stone", "expected_drop": "minecraft:stone", "duration": 1.2,
              "measured_seconds": 1.1, "timing_source": "default", "readings": 9, "unusable": 0, "server": False}

    def test_a_proven_break_becomes_a_goal_without_an_imposed_item(self):
        goal = request_from_break(self.BROKEN)
        # l'objet réellement obtenu dépend des tables de butin (la pierre donne du pavé) : tout gain confirme
        self.assertEqual(goal, {"kind": "collect_drops", "at": [101, 65, 100]})
        parse_collect_goal(goal, CONFIG)

    def test_only_a_proven_break_gives_a_goal(self):
        for status in ("not_broken", "uncertain"):
            with self.assertRaises(Uncertain, msg=status):
                request_from_break({**self.BROKEN, "status": status})

    def test_no_expected_drop_means_nothing_to_collect(self):
        with self.assertRaises(Uncertain):
            request_from_break({**self.BROKEN, "expected_drop": None})

    def test_a_malformed_result_is_refused(self):
        for bad in (None, {}, {"block": [1, 2, 3]}, "block", {**BreakAdapterTests.BROKEN, "position": [1, 2]},
                    {**BreakAdapterTests.BROKEN, "position": [1.5, 2, 3]}, {**BreakAdapterTests.BROKEN, "position": 7}):
            with self.assertRaises(Uncertain, msg=bad):
                request_from_break(bad)

    def test_the_final_flag_is_a_boolean_defaulting_to_true(self):
        self.assertTrue(parse_collect_goal({"kind": "collect_drops", "at": [101, 65, 100]}, CONFIG).final)
        goal = {"kind": "collect_drops", "at": [101, 65, 100], "final": False}
        self.assertFalse(parse_collect_goal(goal, CONFIG).final)
        with self.assertRaises(Uncertain):
            parse_collect_goal({"kind": "collect_drops", "at": [101, 65, 100], "final": 1}, CONFIG)


class PredictSlotsTests(unittest.TestCase):
    def test_the_selected_partial_stack_comes_first(self):
        read = reading({3: (COBBLE, 5), 1: (COBBLE, 5)}, selected=3)
        self.assertEqual(predict_slots(read, COBBLE, 1, 64), [3])

    def test_an_empty_selected_slot_is_not_preferred_the_first_empty_cell_is(self):
        self.assertEqual(predict_slots(reading(selected=3), COBBLE, 1, 64), [0])

    def test_the_selected_partial_stack_then_the_next_partial_then_the_first_empty(self):
        read = reading({3: (COBBLE, 60), 12: (COBBLE, 62)}, selected=3)
        # 3 reçoit 4 (pile pleine), 12 reçoit 2, la première case vide (0) reçoit 4
        self.assertEqual(predict_slots(read, COBBLE, 10, 64), [3, 12, 0])

    def test_the_offhand_comes_before_the_partial_stacks(self):
        read = reading({5: (COBBLE, 10)}, selected=0, offhand=(COBBLE, 63))
        self.assertEqual(predict_slots(read, COBBLE, 3, 64), [OFFHAND_INDEX, 5])

    def test_partial_stacks_are_searched_from_0_to_35_before_empty_cells(self):
        read = reading({20: (COBBLE, 5), 2: (DIRT, 1)}, selected=1)
        self.assertEqual(predict_slots(read, COBBLE, 1, 64), [20])

    def test_a_different_item_blocks_a_cell(self):
        read = reading({i: (DIRT, 1) for i in range(9)}, selected=0)
        self.assertEqual(predict_slots(read, COBBLE, 1, 64), [9])

    def test_an_unknown_cell_before_the_end_makes_the_prediction_impossible(self):
        read = reading({4: False}, selected=0)
        self.assertIsNone(predict_slots(read, COBBLE, 1, 64))

    def test_an_unknown_selected_cell_or_offhand_makes_it_impossible(self):
        self.assertIsNone(predict_slots(reading({0: False}), COBBLE, 1, 64))
        self.assertIsNone(predict_slots(reading(offhand=False), COBBLE, 1, 64))

    def test_an_unknown_selected_cell_matters_only_with_a_hotbar_stack_of_the_item(self):
        self.assertIsNone(predict_slots(reading({4: (COBBLE, 5)}, selected=None), COBBLE, 1, 64))
        self.assertIsNone(predict_slots(reading({4: False}, selected=None), COBBLE, 1, 64))
        self.assertEqual(predict_slots(reading({0: (SWORD, 1)}, selected=None), COBBLE, 2, None), [1, 2])
        self.assertEqual(predict_slots(reading({20: (COBBLE, 5)}, selected=None), COBBLE, 1, 64), [20])

    def test_a_hotbar_reading_leaves_the_main_inventory_unknown(self):
        # une case 9 à 35 non lue pourrait porter une pile partielle de l'objet, rangée avant toute case vide
        self.assertIsNone(predict_slots(reading(source="hotbar"), COBBLE, 1, 64))
        # sauf si la pile de la case choisie absorbe tout avant d'y arriver
        read = reading({2: (COBBLE, 10)}, source="hotbar", selected=2)
        self.assertEqual(predict_slots(read, COBBLE, 1, 64), [2])

    def test_an_unknown_stack_size_with_a_stack_of_the_item_is_impossible(self):
        self.assertIsNone(predict_slots(reading({2: (COBBLE, 5)}), COBBLE, 1, None))

    def test_an_unknown_stack_size_without_the_item_gives_the_first_empty_cells(self):
        self.assertEqual(predict_slots(reading(), COBBLE, 2, None), [0, 1])

    def test_a_count_larger_than_the_free_room_lists_what_fits(self):
        read = reading({i: (DIRT, 1) for i in range(34)})
        self.assertEqual(predict_slots(read, COBBLE, 200, 64), [34, 35])


OFFHAND_INDEX = -1


class RoomTests(unittest.TestCase):
    def test_an_empty_inventory_has_room(self):
        self.assertTrue(room_for(reading(), COBBLE, 5, 64))

    def test_a_full_inventory_has_no_room(self):
        full = reading(fill=(DIRT, 1))
        self.assertFalse(room_for(full, COBBLE, 1, 64))
        self.assertFalse(room_for(full, None, None, 64))

    def test_a_partial_stack_gives_room_for_what_it_holds(self):
        read = reading({7: (COBBLE, 60)}, fill=(DIRT, 1))
        self.assertTrue(room_for(read, COBBLE, 4, 64))
        self.assertFalse(room_for(read, COBBLE, 5, 64))

    def test_an_unknown_stack_size_needs_one_empty_cell_per_object(self):
        read = reading({i: (DIRT, 1) for i in range(34)})  # deux cases vides
        self.assertTrue(room_for(read, COBBLE, 2, None))
        self.assertFalse(room_for(read, COBBLE, 3, None))
        self.assertTrue(room_for(read, COBBLE, 3, 64))  # taille connue : une case suffit

    def test_an_unknown_expected_item_needs_one_empty_cell(self):
        read = reading({i: (DIRT, 1) for i in range(35)})
        self.assertTrue(room_for(read, None, None, None))

    def test_unread_cells_are_never_counted_as_room(self):
        read = reading({i: False for i in range(36)})
        self.assertFalse(room_for(read, COBBLE, 1, 64))


class PickupBoxTests(unittest.TestCase):
    AT = (10, 64, -3)

    def test_standing_in_the_column_or_next_to_it(self):
        self.assertTrue(in_pickup_box((10.5, 64.0, -2.5), self.AT))
        self.assertTrue(in_pickup_box((11.5, 64.0, -2.5), self.AT))  # colonne voisine : 1,0 du centre
        self.assertTrue(in_pickup_box((11.8, 64.0, -1.5), self.AT))  # 1,3 exactement (coin)

    def test_two_columns_away_is_out_of_the_box(self):
        self.assertFalse(in_pickup_box((12.5, 64.0, -2.5), self.AT))
        self.assertFalse(in_pickup_box((10.5, 64.0, -0.5), self.AT))

    def test_the_vertical_window(self):
        self.assertTrue(in_pickup_box((10.5, 62.0, -2.5), self.AT))  # deux blocs plus bas : tête à portée
        self.assertFalse(in_pickup_box((10.5, 65.0, -2.5), self.AT))  # un bloc au-dessus : l'objet est sous les pieds
        self.assertFalse(in_pickup_box((10.5, 61.0, -2.5), self.AT))

    def test_the_column_is_the_floor_of_the_position(self):
        self.assertEqual(pickup_column((10.5, 64.0, -2.5)), [10, -3])
        self.assertEqual(pickup_column((-0.2, 64.0, 0.9)), [-1, 0])


class JudgeTests(unittest.TestCase):
    GOAL = CollectDropsGoal((10, 64, 10), COBBLE, 3)

    def after(self, **cells):
        return reading({int(k[1:]): v for k, v in cells.items()})

    def test_the_expected_gain_confirms(self):
        verdict = judge(reading(), self.after(s0=(COBBLE, 3)), self.GOAL)
        self.assertEqual((verdict.status, verdict.reason, verdict.gain), ("succeeded", "drops_collected",
                                                                         {COBBLE: 3}))
        self.assertEqual(verdict.produced(self.GOAL), ({"item": COBBLE, "count": 3},))
        self.assertEqual(verdict.notes, ())

    def test_a_larger_gain_confirms_with_a_note(self):
        verdict = judge(reading(), self.after(s0=(COBBLE, 5)), self.GOAL)
        self.assertEqual((verdict.reason, verdict.notes), ("drops_collected", ("more_than_expected",)))

    def test_a_partial_gain_succeeds_with_the_shortfall_and_a_zero_gain_is_blocked(self):
        partial = judge(reading(), self.after(s0=(COBBLE, 2)), self.GOAL)
        self.assertEqual((partial.status, partial.reason, partial.missing), ("succeeded", "drops_partial", 1))
        missing = judge(reading(), reading(), self.GOAL)
        self.assertEqual((missing.status, missing.reason, missing.missing), ("blocked", "drops_missing", 3))

    def test_the_gain_is_net_of_what_was_already_held(self):
        before = reading({4: (COBBLE, 10)})
        verdict = judge(before, reading({4: (COBBLE, 13)}), self.GOAL)
        self.assertEqual(verdict.gain, {COBBLE: 3})

    def test_an_unread_cell_on_either_side_is_never_compared(self):
        before = reading({20: (COBBLE, 10)})
        after = reading({20: False, 21: (COBBLE, 3)})
        verdict = judge(before, after, self.GOAL)
        self.assertEqual(verdict.gain, {COBBLE: 3})
        self.assertEqual(verdict.unread_cells, 1)
        # un côté en barre seulement : les cases 9 à 35 ne comptent pas
        hotbar = reading({0: (COBBLE, 3), 20: (COBBLE, 9)}, source="hotbar")
        verdict = judge(reading(), hotbar, self.GOAL)
        self.assertEqual((verdict.gain, verdict.unread_cells), ({COBBLE: 3}, 27))
        hidden = judge(reading(), reading({20: False}, source="full"), self.GOAL)
        self.assertEqual((hidden.reason, hidden.unread_cells), ("drops_missing", 1))

    def test_no_item_means_any_gain_confirms_with_a_note(self):
        goal = CollectDropsGoal((10, 64, 10))
        verdict = judge(reading(), self.after(s0=(DIRT, 2), s1=(COBBLE, 1)), goal)
        self.assertEqual((verdict.status, verdict.notes), ("succeeded", ("item_uncertain",)))
        self.assertEqual(verdict.gain, {COBBLE: 1, DIRT: 2})
        self.assertEqual(judge(reading(), reading(), goal).reason, "drops_missing")

    def test_other_gains_are_reported_but_never_count(self):
        verdict = judge(reading(), self.after(s0=(COBBLE, 3), s1=(DIRT, 4)), self.GOAL)
        self.assertEqual((verdict.status, verdict.other_gains, verdict.notes), ("succeeded", {DIRT: 4},
                                                                              ("other_gains",)))
        only_other = judge(reading(), self.after(s1=(DIRT, 4)), self.GOAL)
        self.assertEqual((only_other.reason, only_other.other_gains), ("drops_missing", {DIRT: 4}))
        self.assertEqual(only_other.produced(self.GOAL), ())

    def test_the_offhand_counts_only_when_read_on_both_sides(self):
        goal = CollectDropsGoal((10, 64, 10), COBBLE, 1)
        both = judge(reading(offhand=None), reading(offhand=(COBBLE, 1)), goal)
        self.assertEqual(both.status, "succeeded")
        one_side = judge(reading(offhand=False), reading(offhand=(COBBLE, 1)), goal)
        self.assertEqual(one_side.status, "blocked")

    def test_a_quantity_absent_means_one(self):
        goal = CollectDropsGoal((10, 64, 10), COBBLE)
        verdict = judge(reading(), self.after(s0=(COBBLE, 7)), goal)
        self.assertEqual((verdict.status, verdict.notes), ("succeeded", ()))


class ConfigurationTests(unittest.TestCase):
    def test_absent_means_the_defaults(self):
        self.assertEqual(parse_collect_drops({}), CollectSettings(1.0, 2.5, 12.0, 240.0, 8, 20.0))

    def test_values_are_validated_and_bounded(self):
        settings = parse_collect_drops({"collect_drops": {"pickup_delay": 0.5, "max_distance": 8}})
        self.assertEqual((settings.pickup_delay, settings.max_distance, settings.pickup_timeout), (0.5, 8.0, 2.5))
        for bad in ({"pickup_delay": 0}, {"pickup_delay": -1}, {"max_distance": 99}, {"pickup_timeout": "2"},
                    {"max_drop_age": True}, {"pickup_delay": float("nan")}, {"unknown": 1}, [1],
                    {"pickup_delay": 3, "pickup_timeout": 2}):
            with self.assertRaises(Uncertain, msg=bad):
                parse_collect_drops({"collect_drops": bad})

    def test_config_load_validates_the_key_without_adding_a_field(self):
        from dataclasses import asdict
        base = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text(json.dumps({**base, "collect_drops": {"pickup_delay": 0.7}}), encoding="utf-8")
            config = Config.load(path)
            self.assertEqual(asdict(config), asdict(Config.load(ROOT / "config.example.json")))
            self.assertEqual(load_collect_drops(path).pickup_delay, 0.7)
            path.write_text(json.dumps({**base, "collect_drops": {"pickup_delay": -2}}), encoding="utf-8")
            with self.assertRaises(Uncertain):
                Config.load(path)
        self.assertEqual(load_collect_drops(None), CollectSettings())
        self.assertEqual(load_collect_drops(ROOT / "config.example.json"), CollectSettings())


class SearchSettingsTests(unittest.TestCase):
    def test_search_bounds_are_validated(self):
        settings = parse_collect_drops({"collect_drops": {"search_moves": 0, "search_seconds": 5}})
        self.assertEqual((settings.search_moves, settings.search_seconds), (0, 5.0))
        for bad in ({"search_moves": -1}, {"search_moves": 17}, {"search_moves": 2.0}, {"search_moves": True},
                    {"search_seconds": 0}, {"search_seconds": 500}):
            with self.subTest(bad), self.assertRaises(Uncertain):
                parse_collect_drops({"collect_drops": bad})

    def test_the_ring_of_neighbour_columns_is_fixed(self):
        from minecraftia.collect_drops import in_column, search_columns
        ring = search_columns((10, 65, 20))
        self.assertEqual(len(ring), 8)
        self.assertEqual(len({tuple(c) for c in ring}), 8)
        self.assertNotIn([10, 20], ring)
        self.assertTrue(in_column((10.5, 65.0, 20.5), (10, 65, 20)))
        self.assertFalse(in_column((11.2, 65.0, 20.5), (10, 65, 20)))


if __name__ == "__main__":
    unittest.main()
