"""Lot E8.3 : cuisson au four (``smelt``, ``smelt_status``, ``collect``) de ``ScreenControl``.

Résultats **en simulation** : four simulé qui suit l'horloge simulée (``FurnaceGame``), flèche et flamme dessinées
comme le client 1.20.6 et lues par masque de forme par le vrai lecteur, bureau et entrées simulés. Aucune fenêtre
Minecraft, aucune entrée envoyée au système."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import ARM_WORD, InputAborted, InputStopped, screen_session

import crafting_fixtures as cf
import furnace_fixtures as ff
from furnace_fixtures import CHARCOAL, COAL, IRON_INGOT, RAW_IRON
from minecraftia import crafting_actions as ca
from minecraftia import smelting as sm
from minecraftia.screen_input import LEFT_BUTTON, RIGHT_BUTTON, InputRefused, StepKind
from minecraftia.screen_observation import Interface
from minecraftia.state import Config

SHIFT = cf.SHIFT
PLANKS = "minecraft:oak_planks"
LOG = "minecraft:oak_log"
STICK = "minecraft:stick"
GOLD = "minecraft:gold_ingot"  # absent de la calibration des icônes : pile non identifiée
BOOK = ff.smelting_book()
VERSION = "1.20.6"


def view(stacks=None, cursor_empty=True, version=VERSION):
    contents = [None] * 39
    for index, stack in (stacks or {}).items():
        contents[index] = stack
    return ca.MenuView(Interface.FURNACE, tuple(contents), cursor_empty, version)


def refusal(*args, **kwargs):
    with unittest.TestCase().assertRaises(InputRefused) as caught:
        sm.plan_smelt(*args, **kwargs)
    return caught.exception.code


# ---------------------------------------------------------------------------------------------------
# Logique pure
# ---------------------------------------------------------------------------------------------------

class TestPlanSmelt(unittest.TestCase):
    def test_eight_raw_iron_and_one_coal(self):
        plan = sm.plan_smelt(view({3: (RAW_IRON, 8), 4: (COAL, 5)}), RAW_IRON, 8, book=BOOK)
        self.assertEqual((plan.item, plan.product, plan.count, plan.requested), (RAW_IRON, IRON_INGOT, 8, 8))
        self.assertEqual((plan.fuel, plan.fuel_added, plan.fuel_slot_total), (COAL, 1, 1))
        self.assertEqual((plan.duration, plan.cooking_ticks, plan.expected_output), (80.0, 200, 8))
        self.assertEqual(plan.expected[0], (RAW_IRON, 8))
        self.assertEqual(plan.expected[1], (COAL, 1))
        self.assertEqual(plan.expected[4], (COAL, 4))
        self.assertIsNone(plan.expected[3])
        self.assertEqual([step.destinations for step in plan.steps], [(1,), (0,)])  # combustible puis entrée
        self.assertEqual(plan.version, VERSION)

    def test_the_fuel_is_the_one_that_covers_the_need_with_the_least_waste(self):
        stock = {3: (RAW_IRON, 8), 4: (COAL, 3), 5: (PLANKS, 30), 6: (CHARCOAL, 2)}
        plan = sm.plan_smelt(view(stock), RAW_IRON, 8, book=BOOK)
        self.assertEqual((plan.fuel, plan.fuel_added), (CHARCOAL, 1))  # 1 600 ticks sans perte (charbon de bois)
        short = sm.plan_smelt(view({3: (RAW_IRON, 3), 5: (PLANKS, 30), 4: (COAL, 3)}), RAW_IRON, 3, book=BOOK)
        self.assertEqual((short.fuel, short.fuel_added), (PLANKS, 2))  # 600 ticks : 2 planches, perte nulle

    def test_a_fuel_can_be_imposed_and_must_be_in_the_table(self):
        stock = {3: (RAW_IRON, 8), 4: (COAL, 5), 5: (PLANKS, 30)}
        plan = sm.plan_smelt(view(stock), RAW_IRON, 8, book=BOOK, fuel=PLANKS)
        self.assertEqual((plan.fuel, plan.fuel_added), (PLANKS, 6))
        self.assertEqual(refusal(view(stock), RAW_IRON, 8, book=BOOK, fuel=STICK), "fuel_not_supported")
        self.assertEqual(refusal(view(stock), RAW_IRON, 8, book=BOOK, fuel="minecraft:lava_bucket"),
                         "fuel_not_supported")

    def test_the_product_can_be_asked_for_instead_of_the_item_to_cook(self):
        plan = sm.plan_smelt(view({3: (RAW_IRON, 8), 4: (COAL, 5)}), IRON_INGOT, 5, book=BOOK)
        self.assertEqual((plan.item, plan.requested, plan.product), (RAW_IRON, 5, IRON_INGOT))
        self.assertEqual(plan.duration, 50.0)

    def test_an_input_already_there_is_topped_up_and_counted_in_the_duration(self):
        plan = sm.plan_smelt(view({0: (RAW_IRON, 3), 3: (RAW_IRON, 8), 4: (COAL, 5)}), RAW_IRON, 5, book=BOOK)
        self.assertEqual((plan.count, plan.requested, plan.input_before, plan.duration), (8, 5, 3, 80.0))
        self.assertEqual(plan.expected[0], (RAW_IRON, 8))

    def test_a_fuel_already_in_the_furnace_is_used_and_completed(self):
        enough = sm.plan_smelt(view({1: (COAL, 2), 3: (RAW_IRON, 8)}), RAW_IRON, 8, book=BOOK)
        self.assertEqual((enough.fuel, enough.fuel_added, [s.destinations for s in enough.steps]), (COAL, 0, [(0,)]))
        short = sm.plan_smelt(view({1: (CHARCOAL, 1), 3: (RAW_IRON, 16), 4: (CHARCOAL, 5)}), RAW_IRON, 16, book=BOOK)
        self.assertEqual((short.fuel, short.fuel_added, short.fuel_slot_total), (CHARCOAL, 1, 2))

    def test_refusals_before_any_click(self):
        ok = {3: (RAW_IRON, 8), 4: (COAL, 5)}
        cases = {
            "interface_not_furnace": (ca.MenuView(Interface.CRAFTING, (None,) * 46, True), RAW_IRON, 8),
            "cursor_not_empty": (view(ok, cursor_empty=False), RAW_IRON, 8),
            "invalid_quantity": (view(ok), RAW_IRON, 0),
            "batch_too_large": (view({3: (RAW_IRON, 64), 4: (COAL, 5)}), RAW_IRON, 65),
            "recipe_unknown": (view(ok), "minecraft:dirt", 1),
            "furnace_input_other_item": (view({**ok, 0: (LOG, 2)}), RAW_IRON, 8),
            "furnace_output_other_item": (view({**ok, 2: (CHARCOAL, 2)}), RAW_IRON, 8),
            "furnace_unreadable": (view({**ok, 2: False}), RAW_IRON, 8),
            "ingredients_insufficient": (view({3: (RAW_IRON, 7), 4: (COAL, 5)}), RAW_IRON, 8),
            "ingredient_unidentified": (view({3: (RAW_IRON, 7), 4: (COAL, 5), 5: False}), RAW_IRON, 8),
            "fuel_insufficient": (view({3: (RAW_IRON, 8)}), RAW_IRON, 8),
            "fuel_unidentified": (view({3: (RAW_IRON, 8), 5: False}), RAW_IRON, 8),
            "fuel_not_known": (view({**ok, 1: (STICK, 2)}), RAW_IRON, 8),
            "fuel_incompatible": (view({**ok, 1: (CHARCOAL, 1)}), RAW_IRON, 8),
        }
        for code, (menu, item, count) in cases.items():
            with self.subTest(code=code):
                kwargs = {"fuel": COAL} if code == "fuel_incompatible" else {}
                self.assertEqual(refusal(menu, item, count, book=BOOK, **kwargs), code)

    def test_a_fuel_slot_with_too_little_and_no_stock_to_complete_it_is_refused(self):
        self.assertEqual(refusal(view({1: (COAL, 1), 3: (RAW_IRON, 16)}), RAW_IRON, 16, book=BOOK),
                         "fuel_insufficient")

    def test_no_room_for_the_products_is_refused(self):
        crowded = {i: (STICK, 3) for i in range(5, 39)}
        crowded[3], crowded[4] = (RAW_IRON, 9), (COAL, 5)  # la case de fer garde un reste : aucune case ne se libère
        self.assertEqual(refusal(view(crowded), RAW_IRON, 8, book=BOOK), "room_insufficient")
        # sortie déjà occupée par le même produit : les 60 lingots d'avant comptent aussi
        crowded[2] = (IRON_INGOT, 60)
        self.assertEqual(refusal(view(crowded), RAW_IRON, 8, book=BOOK), "room_insufficient")

    def test_a_cell_freed_by_the_load_counts_as_room(self):
        crowded = {i: (STICK, 3) for i in range(5, 39)}
        crowded[3], crowded[4] = (RAW_IRON, 8), (COAL, 5)
        self.assertEqual(sm.plan_smelt(view(crowded), RAW_IRON, 8, book=BOOK).expected_output, 8)


class TestAssess(unittest.TestCase):
    def job(self, **changes):
        fields = dict(item=RAW_IRON, product=IRON_INGOT, recipe_id="r", count=8, requested=8, result_count=1,
                      cooking_ticks=200, fuel=COAL, fuel_loaded=1, base=0, started=0.0, duration=80.0, deadline=80.0)
        fields.update(changes)
        return sm.SmeltJob(**fields)

    def state(self, stacks, now, job=None, flame=None, progress=None):
        menu = view(stacks)
        menu = ca.MenuView(menu.kind, menu.contents, True, VERSION, progress=progress, flame=flame)
        return sm.assess_smelt(job or self.job(), menu, now)

    def test_phases(self):
        cooking = self.state({0: (RAW_IRON, 6), 2: (IRON_INGOT, 2)}, 20.0, flame=1.0)
        self.assertEqual((cooking.phase, cooking.take, cooking.remaining), ("cooking", 0, 60.0))
        early = self.state({2: (IRON_INGOT, 8)}, 50.0)  # plus tôt que prévu
        self.assertEqual((early.phase, early.take), ("complete", 8))
        grace = self.state({0: (RAW_IRON, 1), 2: (IRON_INGOT, 7)}, 81.0, flame=1.0)
        self.assertEqual(grace.phase, "cooking")  # l'échéance est à peine passée
        slow = self.state({0: (RAW_IRON, 4), 2: (IRON_INGOT, 4)}, 90.0, flame=1.0)
        self.assertEqual((slow.phase, slow.reason, slow.take), ("late", "slower", 4))
        out = self.state({0: (RAW_IRON, 4), 2: (IRON_INGOT, 4)}, 90.0, flame=0.0, progress=0.0)
        self.assertEqual((out.phase, out.reason), ("late", "fuel_exhausted"))
        done = self.state({}, 90.0, job=self.job(collected=8))
        self.assertEqual(done.phase, "finished")

    def test_the_output_item_is_the_proof(self):
        wrong = self.state({2: (CHARCOAL, 8)}, 85.0)
        self.assertEqual((wrong.phase, wrong.reason), ("modified", "output_other_item"))
        self.assertEqual(self.state({0: (LOG, 8)}, 5.0).reason, "input_other_item")
        self.assertEqual(self.state({0: (RAW_IRON, 8), 1: (STICK, 1)}, 5.0).reason, "fuel_other_item")

    def test_conservation_detects_a_furnace_emptied_or_changed_from_outside(self):
        self.assertEqual(self.state({}, 30.0).reason, "furnace_emptied")
        self.assertEqual(self.state({0: (RAW_IRON, 8), 2: (IRON_INGOT, 3)}, 30.0).reason, "furnace_modified")
        self.assertEqual(self.state({0: (RAW_IRON, 5), 2: (IRON_INGOT, 2)}, 30.0).reason, "furnace_modified")
        # sortie d'avant : trois lingots déjà là, rien de cuit
        self.assertEqual(self.state({0: (RAW_IRON, 8), 2: (IRON_INGOT, 3)}, 30.0, job=self.job(base=3)).phase,
                         "cooking")

    def test_an_unreadable_cell_is_unreadable_never_a_number(self):
        state = self.state({0: False}, 10.0)
        self.assertEqual((state.phase, state.reason), ("unreadable", "furnace_unreadable"))


class TestFurnaceTolerance(unittest.TestCase):
    """Ce que le jeu change seul n'est pas une erreur de chargement ; tout le reste l'est."""

    def check(self, target, actual):
        return sm._furnace_matches(view(target).contents, view(actual).contents)

    def test_ignition_and_cooking_are_tolerated(self):
        loaded = {0: (RAW_IRON, 8), 1: (COAL, 1)}
        self.assertTrue(self.check(loaded, loaded))
        self.assertTrue(self.check(loaded, {0: (RAW_IRON, 8)}))  # le dernier charbon consommé
        self.assertTrue(self.check(loaded, {0: (RAW_IRON, 7), 2: (IRON_INGOT, 1)}))
        self.assertTrue(self.check({0: (RAW_IRON, 8), 1: (COAL, 3)}, {0: (RAW_IRON, 8), 1: (COAL, 2)}))

    def test_anything_else_is_not(self):
        loaded = {0: (RAW_IRON, 8), 1: (COAL, 1)}
        for name, actual in {"more fuel": {0: (RAW_IRON, 8), 1: (COAL, 2)},
                             "input lost without product": {0: (RAW_IRON, 7), 1: (COAL, 1)},
                             "other input": {0: (LOG, 8), 1: (COAL, 1)},
                             "output without input": {0: (RAW_IRON, 8), 1: (COAL, 1), 2: (IRON_INGOT, 1)},
                             "other fuel": {0: (RAW_IRON, 8), 1: (CHARCOAL, 1)},
                             "unread": {0: False, 1: (COAL, 1)},
                             "player changed": {0: (RAW_IRON, 8), 1: (COAL, 1), 5: (STICK, 1)}}.items():
            with self.subTest(name=name):
                self.assertFalse(self.check(loaded, actual))
        self.assertFalse(self.check({1: (COAL, 1)}, {}))  # un combustible ne brûle pas sans entrée


# ---------------------------------------------------------------------------------------------------
# Banc de simulation
# ---------------------------------------------------------------------------------------------------

def inventory(**changes):
    stock = {3: (RAW_IRON, 8), 4: (COAL, 5)}
    stock.update(changes)
    return stock


class FurnaceCase(unittest.TestCase):
    def build(self, stock=None, **options):
        options.setdefault("game_class", ff.FurnaceGame)
        options.setdefault("gauges", True)
        (self.control, self.source, self.game, self.desktop, self.log) = cf.build_bench(
            "furnace", inventory=inventory() if stock is None else stock, items=ff.FURNACE_ITEMS, **options)
        self.clock = self.source.clock
        return self.control

    def presses(self, code=None):
        return [e for e in self.log if e[0] == "button" and e[2] is True and (code is None or e[1] == code)]

    def shift_presses(self):
        return [e for e in self.log if e[0] == "key" and e[1] == SHIFT and e[2] is True]

    def slots(self, *indices):
        return [self.source.slots[i] for i in indices]

    def total(self, item, start=3):
        return sum(c[1] for c in self.source.slots[start:] if c and c[0] == item)

    def assertReleased(self):
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.control.inputs.holds.owned(), ())

    def assertNoClick(self):
        self.assertEqual([e for e in self.log if e[0] in ("button", "key")], [])

    def smelt(self, item=RAW_IRON, count=8, **options):
        return self.control.smelt_items(item, count, book=BOOK, **options)

    def wait(self, seconds):
        self.clock.advance(seconds)

    def started(self, stock=None, **options):
        self.build(stock, **options)
        result = self.smelt()
        self.assertEqual(result.status, "in_progress", result)
        return result


class TestStart(FurnaceCase):
    def test_eight_raw_iron_and_a_coal_start_and_answer_at_once(self):
        self.build()
        before = self.clock()
        result = self.smelt()
        self.assertEqual((result.status, result.reason, result.effect), ("in_progress", "smelt_started", "expected"))
        self.assertEqual(result.data["duration_seconds"], 80.0)
        self.assertLess(result.data["deadline_in_seconds"], 80.0)
        self.assertGreater(result.data["deadline_in_seconds"], 78.0)
        self.assertEqual(result.data["loaded"], {"input": {"item": RAW_IRON, "added": 8, "total": 8},
                                                 "fuel": {"item": COAL, "added": 1, "total": 1}})
        self.assertEqual(result.data["expected_output"], {"item": IRON_INGOT, "quantity": 8})
        self.assertTrue(result.data["activity"]["flame"])
        self.assertLess(self.clock() - before, 2.0)  # aucune attente de la cuisson
        job = self.control.smelt_job
        self.assertTrue(job.confirmed)
        self.assertEqual((job.count, job.fuel, job.deadline - job.started), (8, COAL, 80.0))
        # le four porte l'entrée entière, le charbon est consommé à l'allumage, quatre charbons restent
        self.assertEqual(self.slots(0, 1, 4), [(RAW_IRON, 8), None, (COAL, 4)])
        self.assertEqual((len(self.presses(LEFT_BUTTON)), len(self.presses(RIGHT_BUTTON))), (4, 1))
        self.assertReleased()
        self.assertIsNone(self.control.batch_pending)

    def test_clicks_reads_and_input_duration_are_measured_in_simulation(self):
        self.build()
        plans = []
        real = self.control.inputs.run

        def spy(plan, **options):
            plans.append(plan)
            return real(plan, **options)
        with mock.patch.object(self.control.inputs, "run", spy):
            result = self.smelt()
        self.assertEqual((result.clicks, result.plans, result.reads), (5, 5, 6))
        self.assertEqual(len(plans), 6)  # cinq clics et un stationnement du pointeur avant la relecture
        seconds = sum(s.seconds or 0.05 for p in plans for s in p.steps if s.kind in (StepKind.WAIT, StepKind.MOVE_TO))
        self.assertGreater(seconds, 0.0)
        self.assertLess(seconds, 1.0)  # la durée d'entrées d'un démarrage reste sous la seconde

    def test_nothing_is_sent_while_waiting_except_reads(self):
        self.started()
        clicks = len(self.presses()), len(self.shift_presses())
        for seconds in (10, 25, 40):
            self.wait(seconds)
            status = self.control.smelt_status()
            self.assertEqual(status.status, "cooking", status)
            self.assertEqual((status.clicks, status.plans), (0, 0))
        self.assertEqual((len(self.presses()), len(self.shift_presses())), clicks)

    def test_a_start_that_cannot_be_proven_suspends_and_remembers_an_unconfirmed_job(self):
        self.build(burn={})  # un four dont la table ne connaît pas ce combustible : rien ne s'allume
        result = self.smelt()
        self.assertEqual((result.status, result.reason), ("suspended", "start_unconfirmed"))
        self.assertIsNotNone(self.control.suspended)
        self.assertFalse(self.control.smelt_job.confirmed)
        self.assertEqual(result.data["activity"], {"flame": False, "arrow": False})
        before = len(self.presses())
        self.assertEqual(self.control.smelt_status().status, "cooking")  # lecture seule, même suspendue
        self.assertEqual(len(self.presses()), before)

    def test_another_smelt_is_refused_while_one_is_remembered(self):
        self.started()
        presses = len(self.presses())
        result = self.smelt()
        self.assertEqual((result.status, result.reason), ("refused", "job_active"))
        self.assertEqual(len(self.presses()), presses)
        self.assertEqual(self.control.forget_smelt()["reason"], "job_forgotten")
        self.assertIsNone(self.control.smelt_job)

    def test_a_pending_effect_or_a_suspension_blocks_the_start(self):
        self.build()
        self.control.suspended = "split:other_state"
        self.assertEqual(self.smelt().status, "suspended")
        self.control.suspended, self.control.batch_pending = None, object()
        self.assertEqual(self.smelt().reason, "pending")
        self.assertNoClick()


class TestStartRefusals(FurnaceCase):
    def assertRefused(self, code, **options):
        result = self.smelt(**options)
        self.assertEqual((result.status, result.reason), ("refused", code), result)
        self.assertNoClick()
        self.assertIsNone(self.control.smelt_job)
        self.assertIsNone(self.control.batch_pending)

    def test_each_reason_refuses_without_any_click(self):
        cases = {
            "furnace_input_other_item": ({**inventory(), 0: (LOG, 2)}, {}),
            "furnace_output_other_item": ({**inventory(), 2: (CHARCOAL, 1)}, {}),
            "ingredients_insufficient": ({3: (RAW_IRON, 7), 4: (COAL, 5)}, {}),
            "ingredient_unidentified": ({3: (RAW_IRON, 7), 4: (COAL, 5), 5: (GOLD, 4)}, {}),
            "fuel_insufficient": ({3: (RAW_IRON, 8)}, {}),
            "fuel_not_known": ({**inventory(), 1: (STICK, 3)}, {}),
            "fuel_incompatible": ({**inventory(), 1: (CHARCOAL, 1)}, {"fuel": COAL}),
            "batch_too_large": ({3: (RAW_IRON, 64), 4: (RAW_IRON, 64), 5: (COAL, 9)}, {"count": 65}),
            "recipe_unknown": (inventory(), {"item": "minecraft:dirt"}),
            "room_insufficient": ({3: (RAW_IRON, 9), 4: (COAL, 5), **{i: (STICK, 5) for i in range(5, 39)}}, {}),
        }
        for code, (stock, options) in cases.items():
            with self.subTest(code=code):
                self.build(stock)
                self.assertRefused(code, **options)

    def test_a_carried_stack_a_closed_menu_and_another_interface_refuse(self):
        self.build()
        self.source.carried = (RAW_IRON, 3)
        self.assertRefused("cursor_not_empty")
        self.build()
        self.source.world = True
        result = self.smelt()
        self.assertEqual(result.status, "refused")
        self.assertNoClick()
        (self.control, self.source, self.game, self.desktop, self.log) = cf.build_bench(
            "crafting", inventory=inventory(), items=ff.FURNACE_ITEMS)
        result = self.smelt()
        self.assertEqual((result.status, result.reason), ("refused", "interface_not_furnace"))
        self.assertNoClick()

    def test_a_furnace_that_cannot_be_read_refuses_without_any_click(self):
        self.build({**inventory(), 0: (GOLD, 3)})  # pile non identifiée dans l'entrée
        self.assertRefused("furnace_unreadable")


class TestStartFailures(FurnaceCase):
    def test_a_lost_click_in_the_fuel_fill_is_reported_and_the_input_is_never_loaded(self):
        self.build(lost={1})
        result = self.smelt()
        self.assertNotEqual(result.status, "in_progress")
        self.assertEqual(result.data["step"], 0)
        self.assertIsNone(self.control.smelt_job)
        self.assertReleased()
        self.assertEqual(self.slots(0), [None])
        self.assertLessEqual(len(self.presses()), 4)  # trois clics prévus au plus, plus un nettoyage

    def test_a_lost_click_in_the_input_fill_is_reported_without_a_second_click(self):
        self.build(lost={4})
        result = self.smelt()
        self.assertIsNone(self.control.smelt_job)
        self.assertNotEqual(result.status, "in_progress")
        self.assertEqual(result.data["step"], 1)
        self.assertLessEqual(len(self.presses()), 6)  # jamais un clic de plus que prévu, plus au plus un nettoyage
        self.assertReleased()

    def test_f8_during_the_fill_releases_everything_and_leaves_the_batch_pending(self):
        def stop(game, press, event):
            if press == 4:
                self.desktop.stop_file = True
        self.build(on_press=stop)
        with self.assertRaises(InputStopped) as caught:
            self.smelt()
        self.assertTrue(caught.exception.emitted)
        self.assertReleased()
        self.assertEqual(len(self.presses()), 4)
        self.assertIsNone(self.control.smelt_job)
        self.assertEqual(self.control.batch_pending.action, "split")
        self.desktop.stop_file = False
        report = self.control.reconcile_batch()
        self.assertEqual(len(self.presses()), 4)  # la réconciliation ne clique jamais
        self.assertIn(report.status, ("done", "suspended"))

    def test_loss_of_focus_during_the_fill_stops_the_clicks(self):
        def lose(game, press, event):
            if press == 2:
                self.desktop.lost_focus_at = 0.0
        self.build(on_press=lose)
        with self.assertRaises(InputAborted) as caught:
            self.smelt()
        self.assertEqual((caught.exception.code, caught.exception.emitted), ("focus_lost", True))
        self.assertReleased()
        self.assertEqual(len(self.presses()), 2)
        self.assertIsNone(self.control.smelt_job)
        self.desktop.lost_focus_at = None
        self.control.reconcile_batch()
        self.assertEqual(len(self.presses()), 2)


class TestStatus(FurnaceCase):
    def test_the_status_is_a_read_that_follows_the_cooking(self):
        self.started()
        self.wait(40)
        status = self.control.smelt_status()
        self.assertEqual((status.status, status.reason), ("cooking", "in_progress"))
        state = status.data["state"]
        self.assertEqual((state["input"], state["output"]), (4, 4))
        self.assertGreater(state["flame"], 0.0)  # la flamme se vide avec le combustible
        self.assertIsNotNone(state["progress"])
        self.assertAlmostEqual(state["elapsed_seconds"], 40.0, delta=1.0)
        self.assertAlmostEqual(state["remaining_seconds"], 40.0, delta=1.0)
        self.assertEqual((status.clicks, len(self.shift_presses())), (0, 0))

    def test_the_arrow_is_read_in_the_middle_of_an_item(self):
        self.started()
        self.wait(5)  # 100 ticks : la moitié du premier lingot
        status = self.control.smelt_status()
        self.assertAlmostEqual(status.data["state"]["progress"], 0.5, delta=0.1)

    def test_a_cooking_with_no_job_is_refused(self):
        self.build()
        self.assertEqual(self.control.smelt_status().reason, "no_job")

    def test_a_status_without_the_furnace_open_is_unresolved_and_sends_nothing(self):
        self.started()
        self.source.world = True
        status = self.control.smelt_status()
        self.assertEqual(status.status, "unresolved")
        self.assertEqual(status.data["job"]["count"], 8)

    def test_everything_cooked_is_complete_before_the_deadline_when_the_furnace_is_faster(self):
        self.started(speed=2.0)
        self.wait(45)
        status = self.control.smelt_status()
        self.assertEqual(status.status, "complete", status)
        self.assertEqual(status.data["state"]["output"], 8)

    def test_a_late_cooking_is_reported_with_its_reason(self):
        self.started(speed=0.5, burn={COAL: 3200})  # assez de combustible : seule la cuisson est plus lente
        self.wait(81)
        status = self.control.smelt_status()
        self.assertEqual((status.status, status.reason), ("cooking", "in_progress"))  # dans la marge
        self.wait(10)
        status = self.control.smelt_status()
        self.assertEqual((status.status, status.reason), ("late", "slower"), status)

    def test_a_table_that_overestimates_the_fuel_reports_fuel_exhausted(self):
        self.started(burn={COAL: 800})  # le charbon ne cuit que 4 objets : la table du moteur dit 8
        self.wait(100)
        status = self.control.smelt_status()
        self.assertEqual((status.status, status.reason), ("late", "fuel_exhausted"), status)
        self.assertEqual(status.data["state"]["input"], 4)

    def test_a_furnace_emptied_from_outside_is_reported_modified(self):
        self.started()
        self.wait(30)
        self.game.external_take()
        status = self.control.smelt_status()
        self.assertEqual((status.status, status.reason), ("modified", "furnace_emptied"))


class TestCollect(FurnaceCase):
    def test_a_nominal_collect_takes_the_output_with_one_shift_click_and_proves_it(self):
        self.started()
        self.wait(81)
        result = self.control.collect_smelt()
        self.assertEqual((result.status, result.reason, result.effect), ("done", "collect_done", "expected"), result)
        self.assertEqual((result.data["collected"], result.data["item"]), (8, IRON_INGOT))
        self.assertEqual(self.total(IRON_INGOT), 8)
        self.assertEqual(self.slots(0, 2), [None, None])
        self.assertIsNone(self.control.smelt_job)
        self.assertEqual((len(self.shift_presses()), result.clicks, result.reads), (1, 1, 2))
        self.assertIsNone(self.control.batch_pending)
        self.assertReleased()

    def test_a_collect_before_the_deadline_is_refused_without_any_click_even_with_a_part_ready(self):
        self.started()
        self.wait(40)
        before = len(self.presses())
        result = self.control.collect_smelt()
        self.assertEqual((result.status, result.reason), ("refused", "not_ready"), result)
        self.assertEqual(len(self.presses()), before)
        self.assertEqual(result.data["state"]["output"], 4)
        self.assertIsNotNone(self.control.smelt_job)

    def test_a_collect_is_allowed_as_soon_as_everything_is_cooked(self):
        self.started(speed=2.0)
        self.wait(45)
        result = self.control.collect_smelt()
        self.assertEqual((result.status, result.data["collected"]), ("done", 8))

    def test_a_slower_cooking_is_collected_partially_and_the_rest_stays_remembered(self):
        self.started(speed=0.5, burn={COAL: 3200})
        self.wait(90)
        result = self.control.collect_smelt()
        self.assertEqual((result.status, result.reason), ("partial", "slower"), result)
        self.assertEqual(result.data["collected"], 4)
        self.assertEqual(result.data["anomaly"], "slower")
        self.assertEqual(self.total(IRON_INGOT), 4)
        job = self.control.smelt_job
        self.assertEqual((job.collected, job.base), (4, 0))
        self.wait(100)
        status = self.control.smelt_status()
        self.assertEqual(status.status, "complete", status)
        again = self.control.collect_smelt()
        self.assertEqual((again.status, again.data["collected"]), ("done", 4))
        self.assertEqual(self.total(IRON_INGOT), 8)
        self.assertIsNone(self.control.smelt_job)

    def test_fuel_exhausted_before_the_end_is_signalled_and_what_is_ready_is_taken(self):
        self.started(burn={COAL: 800})
        self.wait(100)
        result = self.control.collect_smelt()
        self.assertEqual((result.status, result.reason), ("partial", "fuel_exhausted"), result)
        self.assertEqual(self.total(IRON_INGOT), 4)
        self.assertEqual(self.slots(0), [(RAW_IRON, 4)])
        self.assertIsNotNone(self.control.smelt_job)

    def test_the_output_that_was_already_there_is_taken_too_and_counted_apart(self):
        self.build({**inventory(), 2: (IRON_INGOT, 3)})
        self.assertEqual(self.smelt().status, "in_progress")
        self.assertEqual(self.control.smelt_job.base, 3)
        self.wait(81)
        result = self.control.collect_smelt()
        self.assertEqual((result.status, result.data["collected"]), ("done", 11), result)
        self.assertEqual(self.total(IRON_INGOT), 11)

    def test_a_furnace_emptied_or_modified_from_outside_is_never_collected_blindly(self):
        self.started()
        self.wait(90)
        self.game.external_take()
        presses = len(self.presses())
        result = self.control.collect_smelt()
        self.assertEqual((result.status, result.reason), ("refused", "furnace_emptied"), result)
        self.assertEqual(len(self.presses()), presses)
        self.assertIsNotNone(self.control.smelt_job)  # l'opérateur tranche (smelt_forget)

    def test_another_product_in_the_output_is_never_collected(self):
        self.started()
        self.wait(90)
        self.source.slots[2] = (CHARCOAL, 8)
        presses = len(self.presses())
        result = self.control.collect_smelt()
        self.assertEqual((result.status, result.reason), ("refused", "output_other_item"))
        self.assertEqual(len(self.presses()), presses)

    def test_a_partial_removal_from_outside_breaks_the_conservation(self):
        self.started()
        self.wait(90)
        self.source.slots[2] = (IRON_INGOT, 5)
        result = self.control.collect_smelt()
        self.assertEqual((result.status, result.reason), ("refused", "furnace_modified"))
        self.assertEqual(self.total(IRON_INGOT), 0)

    def test_no_room_in_the_inventory_refuses_without_any_click(self):
        self.started(stock={3: (RAW_IRON, 8), 4: (COAL, 1)})
        self.wait(90)
        for index in range(3, 39):
            if self.source.slots[index] is None:
                self.source.slots[index] = (STICK, 5)
        presses = len(self.presses())
        result = self.control.collect_smelt()
        self.assertEqual((result.status, result.reason), ("refused", "room_insufficient"), result)
        self.assertEqual(len(self.presses()), presses)

    def test_collect_without_a_job_sends_nothing(self):
        self.build()
        self.assertEqual(self.control.collect_smelt().reason, "no_job")
        self.assertNoClick()

    def test_collect_with_the_furnace_closed_sends_nothing(self):
        self.started()
        self.wait(90)
        self.source.world = True
        presses = len(self.presses())
        result = self.control.collect_smelt()
        self.assertEqual(result.status, "refused")
        self.assertEqual(len(self.presses()), presses)

    def test_a_pending_or_suspended_session_refuses_collect(self):
        self.started()
        self.wait(90)
        self.control.suspended = "split:other_state"
        self.assertEqual(self.control.collect_smelt().status, "suspended")
        self.control.suspended, self.control.batch_pending = None, object()
        self.assertEqual(self.control.collect_smelt().reason, "pending")

    def test_a_lost_take_click_is_absent_after_the_proof_and_never_resent(self):
        self.started()
        self.wait(90)
        self.game.lost.add(self.game.presses + 1)
        result = self.control.collect_smelt()
        self.assertEqual((result.status, result.reason), ("absent", "collect_absent"), result)
        self.assertEqual(len(self.shift_presses()), 1)
        self.assertEqual(self.slots(2), [(IRON_INGOT, 8)])
        self.assertIsNotNone(self.control.suspended)

    def test_f8_during_the_take_releases_and_reconcile_proves_the_effect_without_a_click(self):
        self.started()
        self.wait(90)

        def stop(game, press, event):
            if game.shift:
                self.desktop.stop_file = True
        self.game.on_press = stop
        with self.assertRaises(InputStopped):
            self.control.collect_smelt()
        self.assertReleased()
        self.assertEqual(len(self.shift_presses()), 1)
        self.assertEqual(self.control.batch_pending.action, "collect")
        self.desktop.stop_file = False
        report = self.control.reconcile_batch()
        self.assertEqual((report.status, report.reason), ("done", "collect_done"), report)
        self.assertEqual(len(self.shift_presses()), 1)
        self.assertEqual(self.total(IRON_INGOT), 8)
        self.assertIsNone(self.control.smelt_job)
        self.assertIsNone(self.control.batch_pending)

    def test_loss_of_focus_during_the_take_stops_and_resends_nothing(self):
        self.started()
        self.wait(90)

        def lose(game, press, event):
            if game.shift:
                self.desktop.lost_focus_at = 0.0
        self.game.on_press = lose
        with self.assertRaises(InputAborted) as caught:
            self.control.collect_smelt()
        self.assertEqual(caught.exception.code, "focus_lost")
        self.assertReleased()
        self.desktop.lost_focus_at = None
        report = self.control.reconcile_batch()
        self.assertEqual(report.status, "done")
        self.assertEqual(len(self.shift_presses()), 1)

    def test_an_item_finished_during_the_take_keeps_the_accounting_exact(self):
        self.started(speed=0.5)
        self.wait(90)  # quatre lingots lus ; un cinquième sort pendant la prise
        self.game.cook = 199.0
        result = self.control.collect_smelt()
        self.assertIn(result.status, ("partial", "suspended"), result)
        taken = self.total(IRON_INGOT)
        output = self.source.slots[2][1] if self.source.slots[2] else 0
        entry = self.source.slots[0][1] if self.source.slots[0] else 0
        self.assertEqual(taken + output + entry, 8)  # rien ne se perd, rien ne se crée
        if result.status == "partial":
            job = self.control.smelt_job
            self.assertEqual(job.collected, taken)


# ---------------------------------------------------------------------------------------------------
# Session d'opérateur
# ---------------------------------------------------------------------------------------------------

class TestSession(FurnaceCase):
    def run_session(self, *commands, recipes=lambda: BOOK, between=None):
        lines = iter([ARM_WORD, *commands, "quit"])
        reports = Path(tempfile.mkdtemp(prefix="mc-furnace-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(reports, ignore_errors=True))
        config = Config.load(ROOT / "config.example.json")

        def read_line(prompt):
            line = next(lines)
            if between is not None and prompt.startswith("Commande"):
                between(line)
            return line
        result = screen_session(self.control, config, reports=reports, hwnd=1001, read_line=read_line,
                                write=lambda text: None, recipes=recipes)
        files = sorted(reports.glob("screen-session-*.jsonl"))
        events = [json.loads(line) for line in files[0].read_text(encoding="utf-8").splitlines()]
        return result, [e["result"] for e in events if e.get("event") == "command"]

    def test_smelt_status_and_collect_are_commands_of_the_session(self):
        self.build()

        def later(line):
            if line == "smelt_status":
                self.wait(85)
        result, results = self.run_session("smelt raw_iron 8", "status", "smelt_status", "collect", "status",
                                           between=later)
        smelt, status, follow, collect, after = results
        self.assertEqual((smelt["status"], smelt["reason"]), ("in_progress", "smelt_started"))
        self.assertEqual(status["smelting"]["count"], 8)
        self.assertEqual(follow["status"], "complete")
        self.assertEqual((collect["status"], collect["reason"]), ("done", "collect_done"))
        self.assertIsNone(after["smelting"])
        self.assertEqual(self.total(IRON_INGOT), 8)

    def test_malformed_commands_and_a_missing_book_are_refused_without_input(self):
        self.build()
        result, results = self.run_session("smelt", "smelt raw_iron", "smelt raw_iron 0", "smelt raw_iron x",
                                           "collect now", "smelt raw_iron 8", recipes=None)
        self.assertTrue(all(r["status"] == "refused" for r in results), results)
        self.assertNoClick()

    def test_smelt_forget_and_a_fuel_argument(self):
        self.build({**inventory(), 5: (PLANKS, 20)})
        result, results = self.run_session("smelt raw_iron 8 oak_planks", "smelt_forget", "smelt_forget")
        smelt, forgot, none = results
        self.assertEqual(smelt["data"]["loaded"]["fuel"]["item"], PLANKS)
        self.assertEqual(forgot["reason"], "job_forgotten")
        self.assertEqual((none["status"], none["reason"]), ("refused", "no_job"))

    def test_a_pending_batch_blocks_smelt_and_collect_but_not_the_status(self):
        self.build()
        self.control.batch_pending = object()
        result, results = self.run_session("smelt raw_iron 8", "collect", "smelt_status")
        self.assertEqual([r["status"] for r in results], ["refused", "refused", "refused"])
        self.assertEqual(results[2]["reason"], "no_job")
        self.assertNoClick()

    def test_help_lists_the_new_commands(self):
        from runtime.screen_control import SESSION_HELP
        names = {line.split()[0] for line in SESSION_HELP}
        self.assertTrue({"smelt", "smelt_status", "collect", "smelt_forget"} <= names)


if __name__ == "__main__":
    unittest.main()
