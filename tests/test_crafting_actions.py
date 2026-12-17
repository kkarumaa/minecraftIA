"""Lot E8.2 : logique pure de la prise partielle et de la fabrication rapide (aucune entrée, aucune lecture d'écran)."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import crafting_fixtures as cf
from crafting_fixtures import CHEST, CHEST_RECIPE, HOPPER, HOPPER_RECIPE, IRON, LOG, PLANKS, PLANKS_RECIPE
from minecraftia import crafting_actions as ca
from minecraftia import stack_sizes
from minecraftia.recipes import Ingredient, Recipe, RecipeBook
from minecraftia.screen_actions import Effect, Next
from minecraftia.screen_input import LEFT_BUTTON, RIGHT_BUTTON, InputRefused, StepKind
from minecraftia.screen_observation import Interface

LEFT, RIGHT = ca.LEFT, ca.RIGHT
VERSION = "1.20.6"


def view(kind=Interface.CRAFTING, stacks=None, cursor_empty=True, version=VERSION):
    size = {Interface.CRAFTING: 46, Interface.INVENTORY: 46, Interface.FURNACE: 39, Interface.CHEST: 63}[kind]
    contents = [None] * size
    for index, stack in (stacks or {}).items():
        contents[index] = stack
    return ca.MenuView(kind, tuple(contents), cursor_empty, version)


def refusal(function, *args, **kwargs):
    with unittest.TestCase().assertRaises(InputRefused) as caught:
        function(*args, **kwargs)
    return caught.exception.code


class TestSplitPlan(unittest.TestCase):
    def test_click_sequence_for_k_of_a_pile(self):
        plan = ca.plan_split(view(stacks={10: (IRON, 12)}), 10, 3, (1,))
        self.assertEqual(plan.clicks, (ca.Click(10), *[ca.Click(1, RIGHT)] * 3, ca.Click(10)))
        self.assertEqual((plan.expected[10], plan.expected[1]), ((IRON, 9), (IRON, 3)))

    def test_the_whole_pile_is_a_simple_move(self):
        plan = ca.plan_split(view(stacks={10: (IRON, 12)}), 10, 12, (4,))
        self.assertEqual(plan.clicks, (ca.Click(10), ca.Click(4)))
        self.assertIsNone(plan.expected[10])

    def test_a_distribution_ends_with_one_left_click_when_the_pile_is_used_up(self):
        plan = ca.plan_split(view(stacks={10: (IRON, 6)}), 10, 2, (1, 2, 3))
        self.assertEqual(plan.clicks, (ca.Click(10), *[ca.Click(1, RIGHT)] * 2, *[ca.Click(2, RIGHT)] * 2,
                                       ca.Click(3)))

    def test_every_plan_matches_the_model_of_the_game_rules(self):
        for count in (1, 5, 12, 64):
            for quantity in (1, 2, 5, 64):
                for cells in ((1,), (1, 2), (1, 2, 3)):
                    if quantity * len(cells) > count:
                        continue
                    plan = ca.plan_split(view(stacks={10: (IRON, count)}), 10, quantity, cells)
                    contents, carried = ca.apply_clicks(plan.before, plan.clicks, lambda item: 64)
                    self.assertEqual((contents, carried), (plan.expected, None), (count, quantity, cells))

    def test_a_merge_into_the_same_item_needs_a_known_room(self):
        plan = ca.plan_split(view(stacks={10: (IRON, 12), 1: (IRON, 3)}), 10, 2, (1,))
        self.assertEqual(plan.expected[1], (IRON, 5))
        # taille inconnue (objet non qualifié) : la plus grande pile vue prouve la place
        full = view(stacks={10: ("minecraft:chest", 4), 1: ("minecraft:chest", 3)})
        self.assertEqual(ca.plan_split(full, 10, 1, (1,)).expected[1], ("minecraft:chest", 4))
        self.assertEqual(refusal(ca.plan_split, full, 10, 2, (1,)), "destination_full")
        qualified = view(stacks={10: (IRON, 12), 1: (IRON, 63)})
        self.assertEqual(refusal(ca.plan_split, qualified, 10, 2, (1,)), "destination_full")

    def test_refusals(self):
        base = view(stacks={10: (IRON, 12), 11: (CHEST, 3)})
        self.assertEqual(refusal(ca.plan_split, view(stacks={10: (IRON, 12)}, cursor_empty=False), 10, 1, (1,)),
                         "cursor_not_empty")
        self.assertEqual(refusal(ca.plan_split, view(stacks={10: (IRON, 12)}, cursor_empty=None), 10, 1, (1,)),
                         "cursor_not_empty")
        for args, code in (((10, 13, (1,)), "quantity_too_large"), ((10, 5, (1, 2, 3)), "quantity_too_large"),
                           ((9, 1, (1,)), "source_empty"), ((10, True, (1,)), "invalid_quantity"),
                           ((10, 1, (11,)), "destination_other_item"), ((10, 1, (0,)), "slot_not_allowed"),
                           ((0, 1, (1,)), "slot_not_allowed"), ((10, 1, (10,)), "invalid_slots"),
                           ((10, 1, (1, 1)), "invalid_slots"), ((10, 1, ()), "invalid_slots"),
                           ((10, 1, (46,)), "slot_not_allowed")):
            with self.subTest(args=args):
                self.assertEqual(refusal(ca.plan_split, base, *args), code)

    def test_armor_and_the_furnace_output_are_not_cells_to_split_into(self):
        inventory = view(Interface.INVENTORY, {10: (IRON, 12)})
        self.assertEqual(refusal(ca.plan_split, inventory, 10, 1, (5,)), "slot_not_allowed")
        furnace = view(Interface.FURNACE, {3: (IRON, 12)})
        self.assertEqual(refusal(ca.plan_split, furnace, 3, 1, (2,)), "slot_not_allowed")
        self.assertEqual(ca.plan_split(furnace, 3, 1, (0,)).clicks[1], ca.Click(0, RIGHT))

    def test_unreadable_cells_refuse(self):
        unreadable = ca.MenuView(Interface.CRAFTING, (None, False, *([None] * 8), (IRON, 5), *([None] * 35)), True)
        self.assertEqual(refusal(ca.plan_split, unreadable, 10, 1, (1,)), "destination_unreadable")
        self.assertEqual(refusal(ca.plan_split, unreadable, 1, 1, (2,)), "source_unreadable")

    def test_the_model_rejects_what_it_cannot_prove(self):
        with self.assertRaises(InputRefused):
            ca.apply_clicks((None,) * 3, (ca.Click(0, LEFT, True),), lambda item: 64)


class TestVerifySplit(unittest.TestCase):
    def setUp(self):
        self.plan = ca.plan_split(view(stacks={10: (IRON, 12)}), 10, 2, (1, 2))

    def test_expected_absent_and_other(self):
        done = ca.verify_split(self.plan, self.plan.expected, True)
        self.assertEqual((done.effect, done.code), (Effect.EXPECTED, "split_done"))
        absent = ca.verify_split(self.plan, self.plan.before, True)
        self.assertEqual((absent.effect, absent.code, absent.next), (Effect.ABSENT, "split_absent", Next.REREAD))
        other = list(self.plan.expected)
        other[1] = (IRON, 1)
        other[10] = (IRON, 9)
        verdict = ca.verify_split(self.plan, tuple(other), True)
        self.assertEqual((verdict.effect, verdict.code, verdict.next), (Effect.AMBIGUOUS, "other_state", Next.SUSPEND))

    def test_a_carried_stack_or_unreadable_cursor_or_cells_are_not_proofs(self):
        self.assertEqual(ca.verify_split(self.plan, self.plan.expected, False).code, "cursor_not_empty")
        self.assertEqual(ca.verify_split(self.plan, self.plan.expected, None).next, Next.REREAD)
        many = tuple(False if i < 6 else c for i, c in enumerate(self.plan.expected))
        self.assertEqual(ca.verify_split(self.plan, many, True).code, "unreadable_slot")
        one = tuple(False if i == 30 else c for i, c in enumerate(self.plan.expected))
        self.assertEqual(ca.verify_split(self.plan, one, True).effect, Effect.EXPECTED)  # une case non lue : tolérée


class TestSplitToACraftingGrid(unittest.TestCase):
    """E8.2 (10.69) : la case résultat change avec le contenu de la grille ; elle seule est ignorée."""

    def setUp(self):
        self.plan = ca.plan_split(view(stacks={10: (LOG, 5)}), 10, 1, (1,))

    def after(self, **changes):
        actual = list(self.plan.expected)
        for index, value in changes.items():
            actual[int(index.removeprefix("c"))] = value
        return tuple(actual)

    def test_only_the_result_cell_is_ignored_and_never_clicked(self):
        self.assertEqual(self.plan.ignored, (0,))
        self.assertNotIn(0, [click.slot for click in self.plan.clicks])
        self.assertEqual(ca.plan_split(view(stacks={10: (LOG, 5)}), 10, 1, (11,)).ignored, ())  # case du joueur
        self.assertEqual(ca.plan_split(view(stacks={1: (LOG, 5)}), 1, 1, (10,)).ignored, (0,))  # source de la grille
        self.assertEqual(ca.plan_split(view(Interface.INVENTORY, {10: (LOG, 5)}), 10, 1, (3,)).ignored, (0,))
        self.assertEqual(ca.plan_split(view(Interface.FURNACE, {3: (LOG, 5)}), 3, 1, (0,)).ignored, ())

    def test_a_changed_result_cell_is_expected_and_the_other_cells_stay_exact(self):
        done = ca.verify_split(self.plan, self.after(c0=(PLANKS, 4)), True)
        self.assertEqual((done.effect, done.code), (Effect.EXPECTED, "split_done"))
        for name, value in (("c1", None), ("c1", (LOG, 2)), ("c10", (LOG, 5)), ("c11", (IRON, 1)), ("c9", (LOG, 1))):
            with self.subTest(cell=name, value=value):
                verdict = ca.verify_split(self.plan, self.after(c0=(PLANKS, 4), **{name: value}), True)
                self.assertNotEqual(verdict.effect, Effect.EXPECTED)

    def test_the_cursor_must_still_be_empty_and_the_before_state_is_absent_whatever_the_result(self):
        self.assertEqual(ca.verify_split(self.plan, self.after(c0=(PLANKS, 4)), False).code, "cursor_not_empty")
        self.assertEqual(ca.verify_split(self.plan, self.after(c0=(PLANKS, 4)), None).next, Next.REREAD)
        before = list(self.plan.before)
        before[0] = (PLANKS, 4)  # une recette que le jeu fabrique déjà : le résultat n'est pas comparé non plus
        absent = ca.verify_split(self.plan, tuple(before), True)
        self.assertEqual((absent.effect, absent.code), (Effect.ABSENT, "split_absent"))

    def test_an_unreadable_result_cell_does_not_count_among_the_tolerated_unread_cells(self):
        many = list(self.plan.expected)
        for index in (0, 20, 21, 22, 23):
            many[index] = False
        self.assertEqual(ca.verify_split(self.plan, tuple(many), True).effect, Effect.EXPECTED)
        many[24] = False
        self.assertEqual(ca.verify_split(self.plan, tuple(many), True).code, "unreadable_slot")

    def test_compare_ignores_the_listed_cells_in_both_lists(self):
        self.assertEqual(ca.compare((None, (IRON, 1)), (False, (IRON, 2)), (0,)), ([1], []))
        self.assertEqual(ca.compare((None, (IRON, 1)), (False, (IRON, 2))), ([1], [0]))


class TestRecipePlacement(unittest.TestCase):
    def test_a_shaped_recipe_is_placed_top_left_in_row_order(self):
        cells = ca.placement(HOPPER_RECIPE, Interface.CRAFTING)
        self.assertEqual([slot for slot, _ in cells], [1, 3, 4, 5, 6, 8])
        small = ca.placement(cf.STICK_RECIPE, Interface.INVENTORY)  # 1 x 2 dans la grille 2 x 2
        self.assertEqual([slot for slot, _ in small], [1, 3])
        self.assertEqual([slot for slot, _ in ca.placement(cf.STICK_RECIPE, Interface.CRAFTING)], [1, 4])

    def test_a_shapeless_recipe_fills_the_first_cells(self):
        recipe = Recipe("x", "shapeless", (cf.ingredient(IRON), cf.ingredient(LOG)), CHEST, 1)
        self.assertEqual([slot for slot, _ in ca.placement(recipe, Interface.INVENTORY)], [1, 2])

    def test_refusals(self):
        self.assertEqual(refusal(ca.placement, HOPPER_RECIPE, Interface.INVENTORY), "recipe_too_large")
        self.assertEqual(refusal(ca.placement, HOPPER_RECIPE, Interface.CHEST), "interface_not_crafting")
        smelting = Recipe("s", "smelting", (cf.ingredient(IRON),), IRON, 1, cooking_time=200)
        self.assertEqual(refusal(ca.placement, smelting, Interface.CRAFTING), "recipe_kind_unsupported")


class TestAssignment(unittest.TestCase):
    def book(self):
        book = RecipeBook()
        book.tags["minecraft:planks"] = ("minecraft:oak_planks", "minecraft:birch_planks", "minecraft:acacia_planks")
        return book

    def tag_recipe(self):
        return Recipe("t", "shaped", (Ingredient(tags=("minecraft:planks",)),) * 2, cf.STICK, 4, 1, 2)

    def test_the_best_stocked_alternative_is_chosen_then_prefer_then_id(self):
        items = {10: ("minecraft:birch_planks", 8), 11: ("minecraft:oak_planks", 20)}
        chosen = ca.resolve_assignment(self.tag_recipe(), Interface.CRAFTING, view(stacks=items).contents, 2,
                                       book=self.book())
        self.assertEqual(set(chosen.values()), {"minecraft:oak_planks"})
        chosen = ca.resolve_assignment(self.tag_recipe(), Interface.CRAFTING, view(stacks=items).contents, 2,
                                       book=self.book(), prefer=("minecraft:birch_planks",))
        self.assertEqual(set(chosen.values()), {"minecraft:birch_planks"})

    def test_one_variant_is_used_for_every_cell_and_the_stock_must_cover_it(self):
        items = {10: ("minecraft:birch_planks", 3), 11: ("minecraft:oak_planks", 3)}
        code = refusal(ca.resolve_assignment, self.tag_recipe(), Interface.CRAFTING, view(stacks=items).contents, 2,
                       book=self.book())
        self.assertEqual(code, "ingredients_insufficient")

    def test_a_tag_needs_a_book(self):
        self.assertEqual(refusal(ca.resolve_assignment, self.tag_recipe(), Interface.CRAFTING,
                                 view(stacks={10: (PLANKS, 9)}).contents, 1), "recipes_unavailable")

    def test_unreadable_player_cells_make_the_shortfall_an_identification_problem(self):
        contents = list(view(stacks={10: (IRON, 2)}).contents)
        contents[11] = False
        self.assertEqual(refusal(ca.resolve_assignment, HOPPER_RECIPE, Interface.CRAFTING, tuple(contents), 1),
                         "ingredient_unidentified")


class TestCraftPlan(unittest.TestCase):
    def test_hopper_n_equals_two(self):
        plan = ca.plan_craft(view(stacks={10: (IRON, 12), 11: (CHEST, 3)}), HOPPER_RECIPE, 2)
        self.assertEqual(plan.consumed, {IRON: 10, CHEST: 2})
        self.assertEqual(plan.produced, (HOPPER, 2))
        self.assertEqual(plan.take, ca.Click(0, LEFT, True))
        after = plan.after_fill
        self.assertEqual([after[i] for i in plan.grid], [(IRON, 2), (IRON, 2), (IRON, 2), (CHEST, 2), (IRON, 2),
                                                         (IRON, 2)])
        self.assertEqual((after[10], after[11], after[0]), ((IRON, 2), (CHEST, 1), (HOPPER, 1)))
        # un seul remplissage par objet : une prise partielle répartie sur toutes les cases du même objet
        self.assertEqual([(f.source, f.quantity, len(f.destinations)) for f in plan.fills], [(11, 2, 1), (10, 2, 5)])

    def test_every_fill_matches_the_game_model(self):
        plan = ca.plan_craft(view(stacks={10: (IRON, 30), 11: (CHEST, 3)}), HOPPER_RECIPE, 3)
        contents, carried = ca.apply_clicks(plan.before, plan.clicks, lambda item: 64)
        self.assertIsNone(carried)
        self.assertEqual([contents[i] for i in plan.grid], [plan.after_fill[i] for i in plan.grid])

    def test_a_cell_can_be_filled_from_several_piles(self):
        plan = ca.plan_craft(view(stacks={10: (PLANKS, 5), 11: (PLANKS, 5), 12: (PLANKS, 6)}), CHEST_RECIPE, 2)
        contents, _ = ca.apply_clicks(plan.before, plan.clicks, lambda item: 64)
        self.assertEqual([contents[i] for i in plan.grid], [(PLANKS, 2)] * 8)
        self.assertEqual(sum(c[1] for c in contents[10:] if c), 0)  # 16 planches consommées sur les 16 lues

    def test_refusals(self):
        stock = {10: (IRON, 12), 11: (CHEST, 3)}
        cases = [(view(stacks=stock, cursor_empty=False), 1, "cursor_not_empty"),
                 (view(stacks={**stock, 5: (IRON, 1)}), 1, "grid_not_empty"),
                 (view(stacks={**stock, 0: (CHEST, 1)}), 1, "result_not_empty"),
                 (view(stacks={10: (IRON, 4), 11: (CHEST, 3)}), 1, "ingredients_insufficient"),
                 (view(stacks=stock), 3, "ingredients_insufficient"),  # 15 lingots pour 12
                 (view(Interface.CHEST, {1: (IRON, 12)}), 1, "interface_not_crafting"),
                 (view(stacks=stock), 0, "invalid_quantity")]
        for menu, quantity, code in cases:
            with self.subTest(code=code, quantity=quantity):
                self.assertEqual(refusal(ca.plan_craft, menu, HOPPER_RECIPE, quantity), code)

    def test_a_grid_or_result_that_cannot_be_read_refuses(self):
        for slot, code in ((3, "grid_unreadable"), (0, "result_unreadable")):
            contents = list(view(stacks={10: (IRON, 12), 11: (CHEST, 3)}).contents)
            contents[slot] = False
            self.assertEqual(refusal(ca.plan_craft, ca.MenuView(Interface.CRAFTING, tuple(contents), True),
                                     HOPPER_RECIPE, 1), code)

    def test_a_quantity_above_the_pile_size_of_an_ingredient_is_refused_with_the_bound(self):
        menu = view(stacks={10 + i: (PLANKS, 4) for i in range(10)})
        with self.assertRaises(InputRefused) as caught:
            ca.plan_craft(menu, CHEST_RECIPE, 5)  # 40 planches lues, mais 5 par case dépasse la pile connue (4)
        self.assertEqual((caught.exception.code, caught.exception.cap), ("batch_too_large", 4))
        self.assertEqual(ca.plan_craft(menu, CHEST_RECIPE, 4).consumed, {PLANKS: 32})

    def test_room_for_the_products_is_checked_on_the_state_after_the_fill(self):
        full = {i: ("minecraft:cobblestone", 64) for i in range(12, 46)}
        # une case libre (celle de la bûche, libérée) : une case par planche tant que la taille de pile est inconnue
        menu = view(stacks={10: (LOG, 1), 11: ("minecraft:torch", 5), **full})
        self.assertEqual(refusal(ca.plan_craft, menu, PLANKS_RECIPE, 1), "room_insufficient")
        roomy = view(stacks={10: (LOG, 1), **{i: ("minecraft:cobblestone", 64) for i in range(14, 46)}})
        self.assertEqual(ca.plan_craft(roomy, PLANKS_RECIPE, 1).produced, (PLANKS, 4))
        # taille de pile qualifiée : la place restante des piles partielles compte, la case manquante refuse
        smelt = Recipe("m", "shapeless", (cf.ingredient(LOG),), IRON, 9)
        full = {i: ("minecraft:coal", 64) for i in range(12, 46)}
        tight = view(stacks={10: (LOG, 5), 11: (IRON, 60), **full})
        self.assertEqual(refusal(ca.plan_craft, tight, smelt, 1), "room_insufficient")
        free = view(stacks={10: (LOG, 5), 11: (IRON, 60), **{i: c for i, c in full.items() if i != 20}})
        self.assertEqual(ca.plan_craft(free, smelt, 1).produced, (IRON, 9))


class TestLearnedSizes(unittest.TestCase):
    """Place des produits avec les tailles de pile apprises (décision du 2026-12-17)."""

    @staticmethod
    def forty_planks_menu(free=35):
        # 10 bûches dans une case, le reste des cases rempli de cobblestone pour ne laisser que ``free`` cases libres
        # une fois les bûches posées dans la grille
        filler = {i: ("minecraft:cobblestone", 64) for i in range(11, 46 - free + 1)}
        return view(stacks={10: (LOG, 10), **filler})

    def test_40_planks_for_35_free_cells_are_refused_without_knowledge_with_the_largest_lot_that_fits(self):
        menu = self.forty_planks_menu()
        self.assertEqual(refusal(ca.plan_craft, menu, PLANKS_RECIPE, 10), "room_insufficient")  # sans connaissance
        stacks = stack_sizes.StackKnowledge()
        with self.assertRaises(InputRefused) as caught:
            ca.plan_craft(menu, PLANKS_RECIPE, 10, stacks=stacks)
        self.assertEqual((caught.exception.code, caught.exception.room_cap), ("room_insufficient", 8))
        plan = ca.plan_craft(menu, PLANKS_RECIPE, 8, stacks=stacks)
        self.assertEqual(plan.produced, (PLANKS, 32))  # 32 planches, 34 cases libres : tient même à une par case

    def test_after_a_lot_the_lower_bound_lets_the_rest_fit_in_one_cell(self):
        stacks = stack_sizes.StackKnowledge()
        stacks.observe(VERSION, [(PLANKS, 32)])
        filler = {i: ("minecraft:cobblestone", 64) for i in range(12, 45)}
        menu = view(stacks={10: (LOG, 2), 11: (PLANKS, 32), **filler})
        self.assertEqual(ca.plan_craft(menu, PLANKS_RECIPE, 2, stacks=stacks).produced, (PLANKS, 8))

    def test_a_known_size_makes_the_whole_batch_fit(self):
        stacks = stack_sizes.StackKnowledge()
        stacks.observe_change(VERSION, [None] * 3, [(PLANKS, 64), (PLANKS, 5), None])
        self.assertEqual(ca.plan_craft(self.forty_planks_menu(), PLANKS_RECIPE, 10, stacks=stacks).produced,
                         (PLANKS, 40))

    def test_a_cap_of_zero_is_reported_when_even_one_craft_is_too_much(self):
        full = {i: ("minecraft:cobblestone", 64) for i in range(12, 46)}
        menu = view(stacks={10: (LOG, 3), 11: ("minecraft:torch", 5), **full})  # une case libre pour 4 planches
        with self.assertRaises(InputRefused) as caught:
            ca.plan_craft(menu, PLANKS_RECIPE, 3, stacks=stack_sizes.StackKnowledge())
        self.assertEqual(caught.exception.room_cap, 0)

    def test_a_proven_small_size_takes_the_batch_out_of_the_hypothesis_cap(self):
        stacks = stack_sizes.StackKnowledge()
        stacks.observe_change(VERSION, [None] * 3, [(PLANKS, 1), (PLANKS, 1), None])  # maximum 1 prouvé
        menu = self.forty_planks_menu()
        with self.assertRaises(InputRefused) as caught:
            ca.plan_craft(menu, PLANKS_RECIPE, 10, stacks=stacks)
        self.assertEqual(caught.exception.room_cap, 8)  # 8 crafts = 32 planches ; 34 cases


class TestCraftProofs(unittest.TestCase):
    def setUp(self):
        self.plan = ca.plan_craft(view(stacks={10: (IRON, 12), 11: (CHEST, 3)}), HOPPER_RECIPE, 2)

    def final(self, **changes):
        contents = list(self.plan.before)
        contents[10], contents[11] = (IRON, 2), (CHEST, 1)
        contents[12] = (HOPPER, 2)
        for index, value in changes.items():
            contents[int(index[1:])] = value
        return tuple(contents)

    def test_fill_expected_unexpected_result_absent_and_mismatch(self):
        ok = ca.verify_fill(self.plan, self.plan.after_fill, True)
        self.assertEqual((ok.effect, ok.code), (Effect.EXPECTED, "fill_done"))
        wrong = list(self.plan.after_fill)
        wrong[0] = (PLANKS, 1)
        self.assertEqual(ca.verify_fill(self.plan, tuple(wrong), True).code, "result_unexpected")
        wrong[0] = None
        self.assertEqual(ca.verify_fill(self.plan, tuple(wrong), True).code, "result_unexpected")
        wrong[0] = (HOPPER, 2)  # la quantité lue est celle d'une fabrication : une autre est un refus
        self.assertEqual(ca.verify_fill(self.plan, tuple(wrong), True).code, "result_unexpected")
        wrong[0] = False
        self.assertEqual(ca.verify_fill(self.plan, tuple(wrong), True).code, "result_unreadable")
        self.assertEqual(ca.verify_fill(self.plan, self.plan.before, True).effect, Effect.ABSENT)
        short = list(self.plan.after_fill)
        short[3] = None
        self.assertEqual(ca.verify_fill(self.plan, tuple(short), True).code, "fill_mismatch")
        self.assertEqual(ca.verify_fill(self.plan, self.plan.after_fill, False).code, "cursor_not_empty")

    def test_done_requires_exact_consumption_and_products(self):
        done = ca.verify_done(self.plan, self.final(), True)
        self.assertEqual((done.effect, done.code), (Effect.EXPECTED, "craft_done"))
        self.assertEqual(ca.crafted_count(self.plan, self.final()), 2)
        # un lingot de trop consommé, un produit de moins : jamais une preuve
        self.assertEqual(ca.verify_done(self.plan, self.final(c10=(IRON, 1)), True).code, "other_state")
        self.assertEqual(ca.verify_done(self.plan, self.final(c12=(HOPPER, 1)), True).code, "other_state")
        self.assertEqual(ca.verify_done(self.plan, self.final(c12=(HOPPER, 3)), True).code, "other_state")

    def test_partial_absent_and_grid_not_empty(self):
        one = list(self.plan.before)
        one[10], one[11], one[12] = (IRON, 7), (CHEST, 2), (HOPPER, 1)
        partial = ca.verify_done(self.plan, tuple(one), True)
        self.assertEqual((partial.effect, partial.code), (Effect.AMBIGUOUS, "craft_partial"))
        self.assertEqual(ca.crafted_count(self.plan, tuple(one)), 1)
        absent = ca.verify_done(self.plan, self.plan.before, True)
        self.assertEqual((absent.effect, absent.code), (Effect.ABSENT, "craft_absent"))
        filled = ca.verify_done(self.plan, self.plan.after_fill, True)
        self.assertEqual(filled.code, "grid_not_empty")

    def test_foreign_cells_unreadable_cells_and_cursor(self):
        self.assertEqual(ca.verify_done(self.plan, self.final(c20=("minecraft:coal", 1)), True).code, "other_state")
        self.assertEqual(ca.verify_done(self.plan, self.final(), False).code, "cursor_not_empty")
        self.assertEqual(ca.verify_done(self.plan, self.final(c3=False), True).next, Next.REREAD)
        self.assertEqual(ca.verify_done(self.plan, self.final(c0=(HOPPER, 1)), True).code, "result_not_empty")

    def test_products_may_land_anywhere_in_the_player_inventory(self):
        moved = self.final(c12=None, c40=(HOPPER, 2))
        self.assertEqual(ca.verify_done(self.plan, moved, True).effect, Effect.EXPECTED)


class TestVisitPlans(unittest.TestCase):
    def test_a_right_click_visit_moves_waits_then_clicks_with_the_named_delays(self):
        plan = ca.plan_visit((100, 120), (1280, 720), RIGHT, 3)
        kinds = [step.kind for step in plan.steps]
        # la stabilisation du pointeur est portée par le déplacement, sans étape d'attente séparée
        self.assertEqual(kinds[:2], [StepKind.MOVE_TO, StepKind.BUTTON_DOWN])
        self.assertEqual(plan.steps[0].seconds, ca.BATCH_MOVE_SETTLE)
        self.assertEqual(kinds.count(StepKind.BUTTON_DOWN), 3)
        waits = [s.seconds for s in plan.steps if s.kind is StepKind.WAIT]
        self.assertEqual(waits, [ca.BATCH_HOLD, ca.BATCH_CLICK_GAP, ca.BATCH_HOLD, ca.BATCH_CLICK_GAP, ca.BATCH_HOLD])
        self.assertEqual({s.code for s in plan.steps if s.code is not None}, {RIGHT_BUTTON})

    def test_the_last_move_of_a_visit_can_park_the_pointer_after_every_release(self):
        plain = ca.plan_visit((100, 120), (1280, 720), RIGHT, 2)
        parked = ca.plan_visit((100, 120), (1280, 720), RIGHT, 2, park=(900, 60))
        self.assertEqual(parked.steps[:-1], plain.steps)
        last = parked.steps[-1]
        self.assertEqual((last.kind, last.point), (StepKind.MOVE_TO, (900, 60)))
        shifted = ca.plan_visit((10, 10), (1280, 720), LEFT, 1, shift_code=0x2A, park=(900, 60))
        kinds = [step.kind for step in shifted.steps]
        self.assertEqual((kinds[-1], kinds[-2]), (StepKind.MOVE_TO, StepKind.KEY_UP))  # Maj relâchée avant
        self.assertEqual(shifted.held_after(len(shifted.steps) - 1), frozenset())
        for park in ((2000, 10), (10,), (1.5, 2), "ab"):
            with self.subTest(park=park), self.assertRaises(InputRefused):
                ca.plan_visit((10, 10), (1280, 720), LEFT, 1, park=park)

    def test_shift_encloses_the_clicks(self):
        plan = ca.plan_visit((10, 10), (1280, 720), LEFT, 2, shift_code=0x2A)
        kinds = [step.kind for step in plan.steps]
        self.assertEqual(kinds.index(StepKind.KEY_DOWN) < kinds.index(StepKind.BUTTON_DOWN), True)
        self.assertEqual(max(i for i, k in enumerate(kinds) if k is StepKind.BUTTON_UP) < kinds.index(StepKind.KEY_UP),
                         True)
        self.assertEqual(plan.modifiers, frozenset({0x2A}))
        self.assertEqual(plan.analysis.acquired, frozenset({0x2A, LEFT_BUTTON}))

    def test_bounds_and_invalid_visits(self):
        for args in (((2000, 10), (1280, 720), LEFT, 1), ((10, 10), (1280, 720), "middle", 1),
                     ((10, 10), (1280, 720), LEFT, 0), ((10, 10), (1280, 720), LEFT, ca.CLICKS_PER_PLAN + 1)):
            with self.subTest(args=args), self.assertRaises(InputRefused):
                ca.plan_visit(*args)

    def test_the_longest_visits_stay_within_the_hold_bounds(self):
        ca.plan_visit((10, 10), (1280, 720), LEFT, ca.CLICKS_PER_PLAN, shift_code=0x2A)
        ca.plan_visit((10, 10), (1280, 720), RIGHT, ca.CLICKS_PER_PLAN)

    def test_visits_group_clicks_on_the_same_cell_and_button(self):
        clicks = (ca.Click(10), *[ca.Click(1, RIGHT)] * 10, ca.Click(2, RIGHT), ca.Click(0, LEFT, True))
        self.assertEqual(ca.visits(clicks), ((10, LEFT, False, 1), (1, RIGHT, False, 8), (1, RIGHT, False, 2),
                                             (2, RIGHT, False, 1), (0, LEFT, True, 1)))


class TestMenuView(unittest.TestCase):
    def test_a_window_that_is_not_in_front_is_never_a_basis_for_a_batch(self):
        import screen_fixtures as fx
        from minecraftia.screen_contracts import CursorState
        from test_screen_control import QWERTY, SPEC
        scene = fx.menu_scene(fx.menu_frame("crafting", slots=[None] * 46), SPEC)
        bench = fx.ReportBench(scene, QWERTY, CursorState(True, scene.truth["park"]),
                               win=fx.window(1280, 720, foreground=False))
        self.assertEqual(refusal(ca.menu_view, bench.read()), "observation_blocked")
        front = fx.ReportBench(scene, QWERTY, CursorState(True, scene.truth["park"]))
        self.assertEqual(ca.menu_view(front.read()).kind, Interface.CRAFTING)

    def test_roles_follow_the_interface(self):
        self.assertEqual(ca.slot_role(Interface.CHEST, 63, 3), "container")
        self.assertEqual(ca.slot_role(Interface.CHEST, 63, 30), "player_main")
        self.assertEqual(ca.slot_role(Interface.CHEST, 63, 62), "player_hotbar")
        self.assertEqual(ca.slot_role(Interface.CRAFTING, 46, 5), "craft")
        self.assertEqual(ca.slot_role(Interface.INVENTORY, 46, 4), "craft")
        self.assertIsNone(ca.slot_role(Interface.CRAFTING, 46, 46))
        self.assertIsNone(ca.slot_role(Interface.CRAFTING, 46, True))


if __name__ == "__main__":
    unittest.main()
