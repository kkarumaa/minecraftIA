"""Lot E8.1 : outils de calcul de l'agent local (nomenclature, combustible, durée de cuisson, place libre)."""

import json
import sys
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import recipe_fixtures as rf
from minecraftia import crafting_plan as cp
from minecraftia import stack_sizes
from minecraftia.recipes import RecipeBook
from minecraftia.state import Uncertain

HOPPER, CHEST, IRON = "minecraft:hopper", "minecraft:chest", "minecraft:iron_ingot"


def book(files=None):
    result = RecipeBook()
    for name, document in (files or rf.vanilla_files()).items():
        result.add_member(name, json.dumps(document).encode())
    return result


def steps(bill):
    return [(s.recipe_id, s.times, s.produced) for s in bill.steps]


class BillOfMaterialsTests(unittest.TestCase):
    def setUp(self):
        self.book = book()

    def test_hopper_from_nothing_goes_down_to_raw_items(self):
        bill = cp.bill_of_materials(self.book, HOPPER, 1)
        self.assertEqual(steps(bill), [("minecraft:birch_planks", 2, 8), (CHEST, 1, 1), (HOPPER, 1, 1)])
        self.assertEqual(bill.raw_counts(), {IRON: 5, "minecraft:birch_log": 2})
        self.assertEqual(bill.from_stock, ())
        self.assertFalse(bill.complete)

    def test_hopper_with_a_chest_in_stock_does_not_descend(self):
        bill = cp.bill_of_materials(self.book, HOPPER, 1, {CHEST: 1, IRON: 5})
        self.assertEqual(steps(bill), [(HOPPER, 1, 1)])
        self.assertTrue(bill.complete)
        self.assertEqual(dict(bill.from_stock), {CHEST: 1, IRON: 5})

    def test_stock_of_chests_in_two_containers_is_summed_by_the_caller_and_partial_stock_is_used(self):
        bill = cp.bill_of_materials(self.book, HOPPER, 3, {CHEST: 1, IRON: 15})
        self.assertEqual(bill.raw_counts(), {"minecraft:birch_log": 4})
        self.assertEqual(steps(bill), [("minecraft:birch_planks", 4, 16), (CHEST, 2, 2), (HOPPER, 3, 3)])
        self.assertEqual(dict(bill.from_stock), {CHEST: 1, IRON: 15})

    def test_planks_variants_prefer_what_is_in_stock_across_several_woods(self):
        stock = {"minecraft:oak_planks": 3, "minecraft:spruce_planks": 5, IRON: 5}
        bill = cp.bill_of_materials(self.book, HOPPER, 1, stock)
        self.assertTrue(bill.complete)
        chest = next(s for s in bill.steps if s.recipe_id == CHEST)
        self.assertEqual(dict(chest.inputs), {"minecraft:oak_planks": 3, "minecraft:spruce_planks": 5})

    def test_missing_planks_come_from_the_wood_in_stock_then_prefer_then_the_smallest_id(self):
        logs = {"minecraft:spruce_log": 2, IRON: 5}
        bill = cp.bill_of_materials(self.book, HOPPER, 1, logs)
        self.assertEqual(bill.raw, ())
        self.assertEqual(steps(bill)[0], ("minecraft:spruce_planks", 2, 8))
        by_prefer = cp.bill_of_materials(self.book, HOPPER, 1, {IRON: 5}, prefer=["minecraft:oak_planks"])
        self.assertEqual(by_prefer.raw_counts(), {"minecraft:oak_log": 2})
        again = cp.bill_of_materials(self.book, HOPPER, 1, {IRON: 5}, prefer=["minecraft:oak_planks"])
        self.assertEqual(by_prefer, again)

    def test_partial_stock_of_a_variant_is_used_before_crafting_more(self):
        bill = cp.bill_of_materials(self.book, CHEST, 1, {"minecraft:oak_planks": 6, "minecraft:oak_log": 1})
        self.assertTrue(bill.complete)
        self.assertEqual(steps(bill), [("minecraft:oak_planks", 1, 4), (CHEST, 1, 1)])
        self.assertEqual(dict(bill.surplus), {"minecraft:oak_planks": 2})

    def test_surplus_of_one_craft_pays_the_next_need(self):
        bill = cp.bill_of_materials(self.book, "minecraft:stick", 6, {"minecraft:oak_planks": 4})
        self.assertTrue(bill.complete)
        self.assertEqual(steps(bill), [("minecraft:stick", 2, 8)])
        self.assertEqual(dict(bill.surplus), {"minecraft:stick": 2})
        self.assertEqual(dict(bill.from_stock), {"minecraft:oak_planks": 4})

    def test_target_already_in_stock_needs_nothing(self):
        bill = cp.bill_of_materials(self.book, HOPPER, 2, {HOPPER: 2})
        self.assertEqual((bill.steps, bill.raw), ((), ()))
        self.assertTrue(bill.complete)

    def test_item_without_recipe_is_raw_and_smeltable_is_reported(self):
        bill = cp.bill_of_materials(self.book, IRON, 3)
        self.assertEqual(bill.raw_counts(), {IRON: 3})
        self.assertEqual(bill.cycles, (IRON,))
        self.assertEqual(dict(bill.smeltable), {IRON: ("minecraft:iron_ingot_from_smelting_raw_iron",)})
        self.assertEqual(bill.steps, ())

    def test_cycles_are_detected_and_terminate(self):
        files = {"data/minecraft/recipes/a.json": rf.shapeless("a", [rf.item("b")]),
                 "data/minecraft/recipes/b.json": rf.shapeless("b", [rf.item("a")])}
        bill = cp.bill_of_materials(book(files), "minecraft:a", 1)
        self.assertEqual(bill.raw_counts(), {"minecraft:a": 1})
        self.assertEqual(bill.cycles, ("minecraft:a",))

    def test_iron_block_cycle_does_not_hide_the_stock(self):
        bill = cp.bill_of_materials(self.book, "minecraft:iron_block", 1, {IRON: 9})
        self.assertEqual(steps(bill), [("minecraft:iron_block", 1, 1)])
        self.assertTrue(bill.complete)

    def test_recipe_with_an_unknown_tag_is_not_planned(self):
        files = {"data/minecraft/recipes/a.json": rf.shapeless("a", [rf.tag("nothing")])}
        bill = cp.bill_of_materials(book(files), "minecraft:a", 2)
        self.assertEqual(bill.raw_counts(), {"minecraft:a": 2})
        self.assertEqual(bill.cycles, ())

    def test_cheapest_recipe_wins_then_the_smallest_id(self):
        files = {"data/minecraft/recipes/z.json": rf.shapeless("t", [rf.item("p")]),
                 "data/minecraft/recipes/a.json": rf.shapeless("t", [rf.item("q"), rf.item("q")])}
        bill = cp.bill_of_materials(book(files), "minecraft:t", 1)
        self.assertEqual(bill.raw_counts(), {"minecraft:p": 1})
        bill = cp.bill_of_materials(book(files), "minecraft:t", 1, {"minecraft:q": 2})
        self.assertEqual(steps(bill), [("minecraft:a", 1, 1)])

    def test_input_is_not_modified_and_result_is_deterministic(self):
        stock = {IRON: 2}
        first = cp.bill_of_materials(self.book, HOPPER, 2, stock)
        self.assertEqual(stock, {IRON: 2})
        self.assertEqual(first, cp.bill_of_materials(self.book, HOPPER, 2, dict(stock)))
        json.dumps(first.public())

    def test_invalid_parameters_and_bounds(self):
        for target, quantity, stock in ((3, 1, None), (HOPPER, 0, None), (HOPPER, True, None),
                                        (HOPPER, 1, {IRON: -1}), (HOPPER, 1, {IRON: 1.5}), (HOPPER, 1, [1])):
            with self.subTest(target=target, quantity=quantity, stock=stock), self.assertRaises(Uncertain):
                cp.bill_of_materials(self.book, target, quantity, stock)
        with unittest.mock.patch.object(cp, "MAX_PLAN_NODES", 5), self.assertRaises(cp.PlanTooLarge):
            cp.bill_of_materials(self.book, HOPPER, 1)


class FuelTests(unittest.TestCase):
    def test_table_values(self):
        for item, count in (("minecraft:coal", 8), ("minecraft:charcoal", 8), ("minecraft:coal_block", 80),
                            ("minecraft:lava_bucket", 100)):
            self.assertEqual(cp.fuel_burn_ticks(item) // 200, count)
            self.assertEqual(cp.fuel_needed(count, item), 1)
        self.assertEqual(cp.fuel_burn_ticks("minecraft:oak_planks"), 300)
        self.assertEqual(cp.fuel_burn_ticks("minecraft:birch_log"), 300)
        self.assertIsNone(cp.fuel_burn_ticks("minecraft:crimson_planks"))
        self.assertIsNone(cp.fuel_burn_ticks("minecraft:stone"))

    def test_fuel_needed_rounds_up(self):
        self.assertEqual(cp.fuel_needed(8, "minecraft:coal"), 1)
        self.assertEqual(cp.fuel_needed(9, "minecraft:coal"), 2)
        self.assertEqual(cp.fuel_needed(64, "minecraft:coal"), 8)
        self.assertEqual(cp.fuel_needed(3, "minecraft:oak_planks"), 2)  # 1,5 objet par planche
        self.assertEqual(cp.fuel_needed(10, "minecraft:coal", 100), 1)
        self.assertEqual(cp.fuel_needed(0, "minecraft:coal"), 0)
        self.assertIsNone(cp.fuel_needed(5, "minecraft:stone"))

    def test_options_prefer_what_the_stock_covers_then_the_least_waste(self):
        options = cp.fuel_options(10, {"minecraft:oak_planks": 20, "minecraft:coal": 1})
        self.assertEqual(options[0].item, "minecraft:oak_planks")
        self.assertEqual((options[0].count, options[0].covered), (7, True))
        self.assertTrue(all(not o.covered for o in options[1:]))
        self.assertLessEqual(options[1].wasted_ticks, options[2].wasted_ticks)
        only = cp.fuel_options(16, {"minecraft:coal": 2}, candidates=("minecraft:coal", "minecraft:stone"))
        self.assertEqual([(o.item, o.count, o.wasted_ticks, o.covered) for o in only],
                         [("minecraft:coal", 2, 0, True)])

    def test_invalid_counts(self):
        for bad in (-1, 1.5, True):
            with self.assertRaises(Uncertain):
                cp.fuel_needed(bad, "minecraft:coal")
        with self.assertRaises(Uncertain):
            cp.fuel_needed(1, "minecraft:coal", 0)


class CookDurationTests(unittest.TestCase):
    def test_single_furnace(self):
        duration = cp.cook_duration(64)
        self.assertEqual((duration.ticks, duration.seconds), (12800, 640.0))
        self.assertEqual(duration.per_furnace, ((64, 12800),))

    def test_split_over_furnaces(self):
        self.assertEqual(cp.split_over_furnaces(10, 3), (4, 3, 3))
        self.assertEqual(cp.split_over_furnaces(2, 4), (1, 1, 0, 0))
        duration = cp.cook_duration(10, 3, 100)
        self.assertEqual(duration.ticks, 400)
        self.assertEqual(sum(count for count, _ in duration.per_furnace), 10)
        self.assertEqual(cp.cook_duration(0, 2).ticks, 0)

    def test_invalid(self):
        for args in ((-1, 1), (1, 0), (1, 2000), (1.5, 1)):
            with self.assertRaises(Uncertain):
                cp.cook_duration(*args)


class RoomTests(unittest.TestCase):
    VERSION = "1.20.6"

    def test_slots_needed_with_qualified_sizes(self):
        self.assertEqual(cp.slots_needed({IRON: 64, "minecraft:ender_pearl": 17}, self.VERSION), 3)
        self.assertEqual(cp.slots_needed({IRON: 0}, self.VERSION), 0)
        self.assertEqual(cp.slots_needed({"minecraft:water_bucket": 3}, self.VERSION), 3)

    def test_partial_stacks_are_filled_first(self):
        self.assertEqual(cp.slots_needed({IRON: 40}, self.VERSION, partial={IRON: [60, 50]}), 1)
        self.assertEqual(cp.slots_needed({IRON: 14}, self.VERSION, partial={IRON: [60, 50]}), 0)

    def test_unknown_or_unqualified_size_is_a_refusal(self):
        self.assertIsNone(stack_sizes.stack_limit("minecraft:hopper", self.VERSION))  # connu mais non qualifié
        with self.assertRaises(cp.StackSizeUnknown) as raised:
            cp.slots_needed({IRON: 1, "minecraft:hopper": 1, "mod:thing": 1}, self.VERSION)
        self.assertEqual(raised.exception.items, ("minecraft:hopper", "mod:thing"))
        check = cp.room_for({"mod:thing": 1}, self.VERSION, 36)
        self.assertEqual((check.fits, check.slots_needed), (False, None))
        self.assertIn("mod:thing", check.reason)
        self.assertFalse(cp.room_for({IRON: 1}, "9.9", 36).fits)

    def test_with_session_knowledge_an_unknown_size_is_a_cautious_hypothesis_not_a_refusal(self):
        stacks = stack_sizes.StackKnowledge()
        self.assertEqual(cp.slots_needed({"mod:thing": 5}, self.VERSION, stacks=stacks), 5)  # sans observation : 1
        stacks.observe(self.VERSION, [("mod:thing", 3)])
        self.assertEqual(cp.slots_needed({"mod:thing": 5}, self.VERSION, stacks=stacks), 2)  # borne basse 3
        self.assertEqual(cp.slots_needed({"mod:thing": 5}, self.VERSION, partial={"mod:thing": [3]}, stacks=stacks), 2)
        check = cp.room_for({"mod:thing": 5, IRON: 64}, self.VERSION, 2, stacks=stacks)
        self.assertEqual((check.fits, check.slots_needed, check.assumed), (False, 3, ("mod:thing",)))
        self.assertEqual(cp.room_for({IRON: 64}, self.VERSION, 1, stacks=stacks).assumed, ())  # qualifié : sûr

    def test_a_proven_maximum_and_the_qualified_value_come_before_the_lower_bound(self):
        stacks = stack_sizes.StackKnowledge()
        stacks.observe(self.VERSION, [("mod:thing", 3), (IRON, 10)])
        stacks.observe_change(self.VERSION, [None] * 3, [("mod:thing", 16), ("mod:thing", 2), None])
        self.assertEqual(cp.slots_needed({"mod:thing": 33, IRON: 65}, self.VERSION, stacks=stacks), 3 + 2)
        self.assertEqual(cp.room_for({"mod:thing": 33}, self.VERSION, 3, stacks=stacks).assumed, ())

    def test_room_for(self):
        self.assertTrue(cp.room_for({IRON: 128}, self.VERSION, 2).fits)
        short = cp.room_for({IRON: 129}, self.VERSION, 2)
        self.assertEqual((short.fits, short.slots_needed), (False, 3))
        self.assertIn("3 cases", short.reason)
        for bad in ({IRON: -1}, {IRON: 1.0}):
            with self.assertRaises(Uncertain):
                cp.slots_needed(bad, self.VERSION)
        with self.assertRaises(Uncertain):
            cp.room_for({IRON: 1}, self.VERSION, -1)


if __name__ == "__main__":
    unittest.main()
