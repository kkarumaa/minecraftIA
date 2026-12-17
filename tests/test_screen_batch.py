"""Lot E8.2 : prise partielle (``split_slots``) et fabrication rapide (``craft_items``) de ``ScreenControl``.

Résultats **en simulation** : menu synthétique lu par le vrai lecteur, bureau et jeu simulés (``MenuGame``,
``FakeDesktop``), horloge simulée. Aucune fenêtre Minecraft, aucune entrée envoyée au système."""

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

from runtime.screen_batch import Batch
from runtime.screen_control import ARM_WORD, InputAborted, InputStopped, screen_session

import crafting_fixtures as cf
from crafting_fixtures import CHEST, CHEST_RECIPE, HOPPER, HOPPER_RECIPE, IRON, LOG, PLANKS, PLANKS_RECIPE
from minecraftia.crafting_actions import plan_craft
from minecraftia.recipes import Recipe
from minecraftia.screen_contracts import CursorState
from minecraftia.screen_input import LEFT_BUTTON, RIGHT_BUTTON, InputRefused
from minecraftia.stack_sizes import stack_limit
from minecraftia.state import Config

SHIFT = cf.SHIFT
GOLD = "minecraft:gold_ingot"  # absent de la calibration des icônes : pile non identifiée


class BatchCase(unittest.TestCase):
    def build(self, kind="crafting", inventory=None, **options):
        (self.control, self.source, self.game, self.desktop, self.log) = cf.build_bench(
            kind, inventory=inventory, **options)
        return self.control

    def presses(self, code=None):
        return [e for e in self.log if e[0] == "button" and e[2] is True and (code is None or e[1] == code)]

    def shift_presses(self):
        return [e for e in self.log if e[0] == "key" and e[1] == SHIFT and e[2] is True]

    def slots(self, *indices):
        return [self.source.slots[i] for i in indices]

    def total(self, item):
        return sum(c[1] for c in self.source.slots[1:] if c and c[0] == item)

    def assertReleased(self):
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.control.inputs.holds.owned(), ())

    def assertNoClick(self):
        self.assertEqual([e for e in self.log if e[0] in ("button", "key")], [])


# ---------------------------------------------------------------------------------------------------
# Prise partielle
# ---------------------------------------------------------------------------------------------------

class TestSplit(BatchCase):
    def test_k_objects_go_to_an_empty_cell_and_the_rest_returns_to_the_source(self):
        self.build(inventory={10: (IRON, 12)})
        result = self.control.split_slots(10, 5, (1,))
        self.assertEqual((result.status, result.reason, result.effect), ("done", "split_done", "expected"))
        self.assertEqual(self.slots(10, 1), [(IRON, 7), (IRON, 5)])
        self.assertIsNone(self.source.carried)
        # saisie, cinq clics droits, pose du reste : 7 appuis, jamais un de plus
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 2)
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 5)
        self.assertEqual((result.clicks, result.reads), (7, 2))
        self.assertReleased()
        self.assertIsNone(self.control.batch_pending)
        self.assertIs(self.control.last_batch, result)

    def test_the_whole_stack_is_a_simple_move(self):
        self.build(inventory={10: (IRON, 12)})
        result = self.control.split_slots(10, 12, (4,))
        self.assertEqual(result.status, "done")
        self.assertEqual(self.slots(10, 4), [None, (IRON, 12)])
        self.assertEqual((len(self.presses(LEFT_BUTTON)), len(self.presses(RIGHT_BUTTON))), (2, 0))

    def test_a_list_of_cells_gets_the_same_number_of_objects_each(self):
        self.build(inventory={10: (IRON, 12)})
        result = self.control.split_slots(10, 2, (1, 2, 3))
        self.assertEqual(result.status, "done")
        self.assertEqual(self.slots(1, 2, 3, 10), [(IRON, 2)] * 3 + [(IRON, 6)])
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 6)

    def test_the_last_cell_takes_the_remaining_pile_with_one_left_click(self):
        self.build(inventory={10: (IRON, 6)})
        result = self.control.split_slots(10, 2, (1, 2, 3))
        self.assertEqual(result.status, "done")
        self.assertEqual(self.slots(10, 1, 2, 3), [None, (IRON, 2), (IRON, 2), (IRON, 2)])
        self.assertEqual((len(self.presses(LEFT_BUTTON)), len(self.presses(RIGHT_BUTTON))), (2, 4))

    def test_a_destination_with_the_same_item_and_room_is_completed(self):
        self.build(inventory={10: (IRON, 12), 1: (IRON, 3)})
        result = self.control.split_slots(10, 2, (1,))
        self.assertEqual((result.status, self.slots(1, 10)), ("done", [(IRON, 5), (IRON, 10)]))

    def test_the_furnace_input_and_fuel_cells_are_destinations(self):
        self.build("furnace", inventory={3: ("minecraft:coal", 10), 4: (IRON, 9)})
        self.assertEqual(self.control.split_slots(4, 4, (0,)).status, "done")
        self.assertEqual(self.control.split_slots(3, 3, (1,)).status, "done")
        self.assertEqual(self.slots(0, 1, 3, 4), [(IRON, 4), ("minecraft:coal", 3), ("minecraft:coal", 7),
                                                  (IRON, 5)])

    def test_a_chest_slot_can_be_split_toward_the_player(self):
        self.build("chest27", inventory={1: (IRON, 20)})
        result = self.control.split_slots(1, 6, (30,))
        self.assertEqual((result.status, self.slots(1, 30)), ("done", [(IRON, 14), (IRON, 6)]))

    def test_the_crafting_result_cell_cannot_be_a_source_or_a_destination(self):
        self.build(inventory={10: (IRON, 12)})
        for source, dests in ((10, (0,)), (0, (1,))):
            result = self.control.split_slots(source, 1, dests)
            self.assertEqual((result.status, result.reason), ("refused", "slot_not_allowed"))
        self.assertNoClick()

    def test_the_furnace_output_cannot_be_a_destination(self):
        self.build("furnace", inventory={3: (IRON, 12)})
        result = self.control.split_slots(3, 1, (2,))
        self.assertEqual((result.status, result.reason), ("refused", "slot_not_allowed"))
        self.assertNoClick()

    def test_refusals_send_no_click(self):
        self.build(inventory={10: (IRON, 12), 11: (CHEST, 3), 12: (GOLD, 4)})
        cases = [((9, 1, (1,)), "source_empty"), ((10, 13, (1,)), "quantity_too_large"),
                 ((10, 7, (1, 2)), "quantity_too_large"), ((10, 0, (1,)), "invalid_quantity"),
                 ((10, 1, ()), "invalid_slots"), ((10, 1, (10,)), "invalid_slots"),
                 ((10, 1, (1, 1)), "invalid_slots"), ((10, 1, (11,)), "destination_other_item"),
                 ((12, 1, (1,)), "source_unreadable"), ((10, 1, (12,)), "destination_unreadable"),
                 ((10, 1, (99,)), "slot_not_allowed")]
        for args, code in cases:
            with self.subTest(args=args):
                result = self.control.split_slots(*args)
                self.assertEqual((result.status, result.reason), ("refused", code))
        self.assertNoClick()
        self.assertIsNone(self.control.batch_pending)

    def test_a_carried_stack_refuses_the_batch(self):
        self.build(inventory={10: (IRON, 12)})
        self.source.carried = (IRON, 3)
        self.source.cursor = CursorState(True, self.source.park)
        result = self.control.split_slots(10, 2, (1,))
        self.assertEqual((result.status, result.reason), ("refused", "cursor_not_empty"))
        self.assertNoClick()

    def test_a_full_destination_is_refused(self):
        self.build(inventory={10: (IRON, 12), 1: (IRON, 63)})
        result = self.control.split_slots(10, 2, (1,))
        self.assertEqual((result.status, result.reason), ("refused", "destination_full"))
        self.assertNoClick()

    def test_a_menu_that_is_not_confirmed_is_refused(self):
        self.build(inventory={10: (IRON, 12)})
        self.source.world = True
        result = self.control.split_slots(10, 2, (1,))
        self.assertEqual(result.status, "refused")
        self.assertNoClick()


class TestSplitFailures(BatchCase):
    def test_a_lost_pickup_is_detected_and_the_stack_is_put_back_without_resending(self):
        self.build(inventory={10: (IRON, 12)}, lost={1})
        result = self.control.split_slots(10, 2, (1, 2))
        # la saisie perdue : les clics droits ne font rien, le dernier clic gauche saisit la pile ; un seul clic de
        # nettoyage la repose. Aucun clic perdu n'est renvoyé.
        self.assertEqual((result.status, result.reason), ("restored", "restored"))
        self.assertEqual(self.slots(10, 1, 2), [(IRON, 12), None, None])
        self.assertIsNone(self.source.carried)
        self.assertEqual(len(self.presses()), 6 + 1)  # les six clics prévus (dont le perdu), plus un nettoyage
        self.assertReleased()
        self.assertIsNone(self.control.batch_pending)

    def test_a_lost_right_click_leaves_a_proven_other_state_and_suspends_without_a_second_click(self):
        self.build(inventory={10: (IRON, 12)}, lost={3})
        result = self.control.split_slots(10, 2, (1, 2))
        self.assertEqual((result.status, result.reason), ("suspended", "other_state"))
        self.assertEqual(len(self.presses()), 6)  # les clics prévus, jamais un de plus
        self.assertEqual(self.slots(1, 2, 10), [(IRON, 1), (IRON, 2), (IRON, 9)])
        self.assertIsNotNone(self.control.suspended)
        self.assertIsNotNone(self.control.batch_pending)
        again = self.control.split_slots(10, 2, (1,))
        self.assertEqual((again.status, again.reason), ("suspended", self.control.suspended))

    def test_a_lost_last_click_leaves_the_rest_on_the_cursor_which_is_put_back(self):
        self.build(inventory={10: (IRON, 12)}, lost={6})
        result = self.control.split_slots(10, 2, (1, 2))
        self.assertEqual((result.status, result.reason), ("done", "done_after_cleanup"))
        self.assertEqual(self.slots(10, 1, 2), [(IRON, 8), (IRON, 2), (IRON, 2)])
        self.assertEqual(len(self.presses()), 6 + 1)

    def test_no_effect_at_all_is_absent_after_two_readings_and_never_repeated(self):
        self.build(inventory={10: (IRON, 12)}, lost=set(range(1, 100)))
        result = self.control.split_slots(10, 2, (1, 2))
        self.assertEqual((result.status, result.reason, result.effect), ("absent", "split_absent", "absent"))
        self.assertEqual(len(self.presses()), 6)
        self.assertIsNotNone(self.control.suspended)

    def test_a_menu_closed_in_the_middle_stops_the_clicks_and_leaves_the_proof_pending(self):
        def close(game, press, event):
            if press == 3:
                game.source.world = True
        self.build(inventory={10: (IRON, 12)}, on_press=close)
        result = self.control.split_slots(10, 2, (1, 2))
        self.assertEqual(result.status, "unresolved")
        # E8.2 (10.69) : entre deux confirmations d'écran, aucune capture : la visite de la case 2 (deux clics) part
        # encore ; la confirmation avant la dernière visite refuse, aucun clic de plus dans le monde
        self.assertEqual(len(self.presses()), 5)
        self.assertIsNotNone(self.control.batch_pending)
        self.assertReleased()

    def test_a_menu_closed_in_the_middle_is_seen_by_the_next_visit_when_every_visit_confirms(self):
        def close(game, press, event):
            if press == 3:
                game.source.world = True
        self.build(inventory={10: (IRON, 12)}, on_press=close)
        with mock.patch("runtime.screen_batch.BATCH_MAX_BLIND", 0.0):  # l'ancienne garde : une confirmation par visite
            result = self.control.split_slots(10, 2, (1, 2))
        self.assertEqual(result.status, "unresolved")
        self.assertEqual(len(self.presses()), 3)
        self.assertReleased()

    def test_f8_in_the_middle_releases_everything_and_leaves_the_batch_pending(self):
        def stop(game, press, event):
            if press == 3:
                self.desktop.stop_file = True
        self.build(inventory={10: (IRON, 12)}, on_press=stop)
        with self.assertRaises(InputStopped) as caught:
            self.control.split_slots(10, 2, (1, 2))
        self.assertTrue(caught.exception.emitted)
        self.assertReleased()
        self.assertEqual(len(self.presses()), 3)
        pending = self.control.batch_pending
        self.assertEqual((pending.action, pending.stage), ("split", "fill"))
        # l'opérateur lève l'arrêt : la réconciliation relit sans cliquer et rapporte l'état
        self.desktop.stop_file = False
        before = len(self.presses())
        report = self.control.reconcile_batch()
        self.assertEqual((report.status, report.reason), ("suspended", "cursor_not_empty"))
        self.assertEqual(len(self.presses()), before)
        self.control.resume_maintenance()
        self.assertIsNone(self.control.batch_pending)

    def test_loss_of_focus_in_the_middle_releases_everything_and_is_reported(self):
        def lose(game, press, event):
            if press == 2:
                self.desktop.lost_focus_at = 0.0
        self.build(inventory={10: (IRON, 12)}, on_press=lose)
        with self.assertRaises(InputAborted) as caught:
            self.control.split_slots(10, 2, (1, 2))
        self.assertEqual((caught.exception.code, caught.exception.emitted), ("focus_lost", True))
        self.assertReleased()
        self.assertEqual(len(self.presses()), 2)
        self.desktop.lost_focus_at = None
        report = self.control.reconcile_batch()
        self.assertEqual(report.status, "suspended")
        self.assertEqual(len(self.presses()), 2)

    def test_a_pending_batch_blocks_new_batches_and_stack_clicks(self):
        self.build(inventory={10: (IRON, 12)})
        self.control.batch_pending = object()
        result = self.control.split_slots(10, 2, (1,))
        self.assertEqual((result.status, result.reason), ("refused", "pending"))
        self.assertEqual(self.control.pickup_slot(10).reason, "pending")
        self.assertNoClick()


class TestCapturesAndGuard(BatchCase):
    """E8.2 (10.69) : garde sans capture entre les visites, confirmation au début, à la fin et autour de la prise."""

    # Avant 10.69 : une capture de confirmation par visite (et une de plus pour le stationnement des lectures).
    BEFORE = {"entonnoir n=1": 19, "entonnoir n=3": 19, "coffre n=2": 19, "planches n=2": 12, "split": 8}

    def captures(self, result):
        """Captures de confirmation d'un lot : trames prises, moins deux par lecture complète (rafale de deux)."""
        return self.source.grabs - 2 * result.reads

    def run_fill(self, inventory, recipe, quantity, kind="crafting"):
        self.build(kind, inventory=inventory)
        result = self.control.craft_items(recipe, quantity)
        self.assertEqual(result.status, "done", result)
        return result

    def test_a_fill_confirms_the_screen_only_at_the_first_and_last_visit_and_at_the_take(self):
        cases = {"entonnoir n=1": ({10: (IRON, 12), 11: (CHEST, 3)}, HOPPER_RECIPE, 1),
                 "entonnoir n=3": ({10: (IRON, 30), 11: (CHEST, 5)}, HOPPER_RECIPE, 3),
                 "coffre n=2": ({10: (PLANKS, 32)}, CHEST_RECIPE, 2),
                 "planches n=2": ({10: (LOG, 5)}, PLANKS_RECIPE, 2)}
        for name, (inventory, recipe, quantity) in cases.items():
            with self.subTest(name=name):
                result = self.run_fill(inventory, recipe, quantity)
                self.assertEqual((result.reads, self.captures(result)), (3, 3))  # premier, dernier remplissage ; prise
                self.assertLess(self.source.grabs, self.BEFORE[name])
                visits = [e for e in self.control.journal if e.reason == "batch_visit"]
                blind = [e for e in visits if "(sans capture)" in e.detail]
                self.assertEqual(len(blind), result.plans - 3)
                self.assertNotIn("(sans capture)", visits[0].detail)
                self.assertNotIn("(sans capture)", visits[result.plans - 2].detail)  # dernière visite du remplissage
                self.assertNotIn("(sans capture)", visits[-1].detail)  # la prise

    def test_the_guard_of_the_executor_still_runs_before_every_step_of_a_blind_visit(self):
        from minecraftia.crafting_actions import plan_visit
        self.build(inventory={10: (IRON, 12)})
        plan = plan_visit((100, 100), (1280, 720), "right", 3)
        grabs, guards = self.source.grabs, self.desktop.guards
        report = self.control.inputs.run(plan, frames=2, capture=False)
        self.assertEqual(self.source.grabs, grabs)  # aucune capture
        self.assertGreaterEqual(self.desktop.guards - guards, len(plan.steps))  # une garde avant chaque étape
        self.assertEqual((report.frame_seq, report.completed), (-1, len(plan.steps)))
        self.assertReleased()

    def test_the_pointer_is_parked_by_the_last_move_of_the_last_visit_without_a_parking_plan(self):
        self.build(inventory={10: (IRON, 12)})
        result = self.control.split_slots(10, 5, (1,))
        self.assertEqual(result.status, "done")
        self.assertEqual(self.source.cursor.client_xy, self.source.park)
        self.assertEqual([e for e in self.control.journal if e.reason == "batch_parked"], [])
        self.assertEqual(self.captures(result), 2)  # première et dernière visites : deux captures au lieu de trois
        self.assertLess(self.source.grabs, self.BEFORE["split"])

    def test_a_long_blind_stretch_forces_a_confirmation(self):
        self.build(inventory={10: (IRON, 30), 11: (CHEST, 5)})
        with mock.patch("runtime.screen_batch.BATCH_MAX_BLIND", 0.0):
            result = self.control.craft_items(HOPPER_RECIPE, 3)
        self.assertEqual(result.status, "done")
        self.assertEqual(self.captures(result), result.plans)  # une capture par visite, comme avant 10.69
        self.assertEqual(self.source.grabs, self.BEFORE["entonnoir n=3"] - 2)  # moins les 2 plans de stationnement

    def test_f8_between_two_blind_visits_stops_before_any_further_input(self):
        def stop(game, press, event):
            if press == 2:  # dernier appui de la visite de la case 1 : la visite suivante ne doit rien émettre
                self.desktop.stop_file = True
        self.build(inventory={10: (IRON, 12)}, on_press=stop)
        with self.assertRaises(InputStopped) as caught:
            self.control.split_slots(10, 2, (1, 2, 3))
        self.assertReleased()
        self.assertEqual(len(self.presses()), 2)
        self.assertEqual(self.control.batch_pending.action, "split")
        self.assertFalse(caught.exception.emitted and self.control.inputs.holds.owned())

    def test_loss_of_focus_between_two_blind_visits_stops_the_clicks_and_is_not_resent(self):
        def lose(game, press, event):
            if press == 3:  # visite de la case 1 (deux appuis) achevée : la visite de la case 2 est sans capture
                self.desktop.lost_focus_at = 0.0
        self.build(inventory={10: (IRON, 12)}, on_press=lose)
        with self.assertRaises(InputAborted) as caught:
            self.control.split_slots(10, 2, (1, 2, 3))
        self.assertEqual((caught.exception.code, caught.exception.emitted), ("focus_lost", True))
        self.assertEqual(len(self.presses()), 3)  # rien de plus : la garde de la visite sans capture refuse
        self.assertReleased()
        self.assertIsNotNone(self.control.batch_pending)
        self.desktop.lost_focus_at = None
        report = self.control.reconcile_batch()  # la relecture ne clique jamais
        self.assertEqual(len(self.presses()), 3)
        self.assertEqual(report.status, "suspended")

    def test_a_window_that_stops_being_the_foreground_between_visits_is_refused_by_the_guard(self):
        def swap(game, press, event):
            if press == 3:
                self.desktop.lost_focus_at = 0.0  # le garde du bureau : plus la même fenêtre ou plus au premier plan
        self.build(inventory={10: (IRON, 12)}, on_press=swap)
        with self.assertRaises(InputAborted):
            self.control.split_slots(10, 2, (1, 2, 3))
        self.assertEqual(len(self.presses()), 3)
        self.assertReleased()

    def test_the_executor_refuses_a_blind_plan_with_a_confirmation(self):
        self.build(inventory={10: (IRON, 12)})
        from minecraftia.crafting_actions import plan_visit
        from minecraftia.screen_input import InputRefused
        plan = plan_visit((100, 100), (1280, 720), "left", 1)
        with self.assertRaises(InputRefused):
            self.control.inputs.run(plan, frames=2, capture=False, confirm=lambda frame: None)
        self.assertNoClick()


# ---------------------------------------------------------------------------------------------------
# Lecture du curseur : stationnement, décor, illisible
# ---------------------------------------------------------------------------------------------------

class TestCursorParking(BatchCase):
    def outside(self):
        self.source.cursor = CursorState(True, (20, 20))

    def decor_point(self):
        left, top = self.source.park[0] - 156 * self.source.scale, self.source.park[1] - 9 * self.source.scale
        return CursorState(True, (left + 114 * self.source.scale, top + 70 * self.source.scale))

    def old_rule(self):
        """Avant 10.69 : le pointeur n'est garé que si des cases sont cachées."""
        from runtime import screen_batch
        return mock.patch.object(screen_batch.Batch, "_must_park",
                                 lambda self, read, layout: screen_batch.needs_parking(read.interface, read.cursor,
                                                                                       layout.scale))

    def test_a_pointer_outside_the_panel_used_to_refuse_the_lot_and_is_now_parked_then_read(self):
        self.build(inventory={10: (IRON, 12)})
        self.outside()
        with self.old_rule():
            old = self.control.split_slots(10, 2, (1,))
        self.assertEqual((old.status, old.reason), ("refused", "cursor_not_empty"))
        self.assertNoClick()
        self.outside()
        result = self.control.split_slots(10, 2, (1,))
        self.assertEqual((result.status, result.reason), ("done", "split_done"))
        self.assertEqual([e.reason for e in self.control.journal if e.reason == "batch_parked"], ["batch_parked"])
        self.assertEqual(self.slots(10, 1), [(IRON, 10), (IRON, 2)])

    def test_the_same_holds_for_a_craft_and_the_two_by_two_grid(self):
        self.build("inventory", inventory={10: (LOG, 5)})
        self.outside()
        result = self.control.craft_items(PLANKS_RECIPE, 2)
        self.assertEqual((result.status, self.total(PLANKS)), ("done", 8))

    def test_a_cursor_that_stays_unreadable_after_parking_refuses_without_any_click(self):
        self.build(inventory={10: (IRON, 12)})
        self.outside()
        real = self.desktop.on_input
        self.desktop.on_input = lambda event: None if event[0] == "point" else real(event)  # le pointeur ne bouge pas
        result = self.control.split_slots(10, 2, (1,))
        self.assertEqual((result.status, result.reason), ("refused", "cursor_not_empty"))
        self.assertNoClick()
        self.assertIsNone(self.control.batch_pending)
        self.assertEqual(self.source.cursor.client_xy, (20, 20))
        craft = self.control.craft_items(PLANKS_RECIPE, 1)
        self.assertEqual(craft.status, "refused")
        self.assertNoClick()

    def test_a_pointer_on_the_decor_of_the_panel_is_parked_before_any_decision(self):
        self.build("inventory", inventory={10: (LOG, 5)}, decor=True)
        self.source.cursor = self.decor_point()
        self.assertEqual(self.control.craft_items(PLANKS_RECIPE, 1).status, "done")
        self.assertEqual([e.reason for e in self.control.journal if e.reason == "batch_parked"], ["batch_parked"])
        self.assertEqual(self.total(PLANKS), 4)

    def test_the_false_not_empty_of_the_decor_is_reproduced_without_both_fixes_and_never_with_them(self):
        from minecraftia import screen_menus
        self.build("inventory", inventory={10: (LOG, 5)}, decor=True)
        self.source.cursor = self.decor_point()
        with self.old_rule(), mock.patch.object(screen_menus, "_decor_mask",
                                                lambda layout, rect: __import__("numpy").zeros(
                                                    (rect.height, rect.width), dtype=bool)):
            old = self.control.craft_items(PLANKS_RECIPE, 1)
        self.assertEqual((old.status, old.reason), ("refused", "cursor_not_empty"))  # « non vide » sans objet
        self.assertNoClick()
        self.assertIsNone(self.source.carried)

    def test_a_real_carried_stack_found_at_the_start_is_still_not_empty(self):
        self.build(inventory={10: (IRON, 12)})
        self.source.carried = (IRON, 3)
        self.source.cursor = CursorState(True, self.source.park)
        result = self.control.split_slots(10, 2, (1,))
        self.assertEqual((result.status, result.reason), ("refused", "cursor_not_empty"))
        self.assertNoClick()


# ---------------------------------------------------------------------------------------------------
# Prise partielle vers la grille de fabrication
# ---------------------------------------------------------------------------------------------------

class TestSplitToTheGrid(BatchCase):
    def test_a_split_to_the_workbench_grid_ignores_the_changing_result_and_never_clicks_it(self):
        self.build(inventory={10: (LOG, 5)})
        result = self.control.split_slots(10, 1, (1,))
        self.assertEqual((result.status, result.reason), ("done", "split_done"))
        self.assertEqual(self.slots(0, 1, 10), [(PLANKS, 4), (LOG, 1), (LOG, 4)])  # le résultat a bien changé
        self.assertEqual([e for e in self.game.effects if len(e) > 1 and e[1] == 0], [])  # jamais cliqué
        self.assertIsNone(self.source.carried)
        self.assertReleased()

    def test_the_two_by_two_grid_and_the_source_in_the_grid_behave_the_same(self):
        self.build("inventory", inventory={10: (LOG, 5)})
        self.assertEqual(self.control.split_slots(10, 2, (1, 2)).status, "done")
        self.assertEqual(self.slots(0, 1, 2, 10), [None, (LOG, 2), (LOG, 2), (LOG, 1)])  # deux bûches : aucune recette
        self.build("inventory", inventory={1: (LOG, 1), 10: (LOG, 5)})
        self.assertEqual(self.control.split_slots(10, 1, (2,)).status, "done")

    def test_the_old_comparison_failed_on_the_result_cell(self):
        import dataclasses

        from runtime import screen_batch
        self.build(inventory={10: (LOG, 5)})
        real = screen_batch.plan_split
        with mock.patch.object(screen_batch, "plan_split",
                               lambda *a, **k: dataclasses.replace(real(*a, **k), ignored=())):
            result = self.control.split_slots(10, 1, (1,))
        self.assertEqual((result.status, result.reason), ("suspended", "other_state"))  # avant 10.69

    def test_any_other_wrong_cell_is_still_detected(self):
        self.build(inventory={10: (LOG, 12)}, lost={3})  # un clic droit perdu : 1 bûche au lieu de 2 dans la grille
        result = self.control.split_slots(10, 2, (1, 2))
        self.assertEqual((result.status, result.reason), ("suspended", "other_state"))
        self.assertEqual(len(self.presses()), 6)

    def test_a_split_not_touching_the_grid_still_compares_every_cell(self):
        self.build(inventory={10: (IRON, 12)})
        self.assertEqual(self.control.split_slots(10, 2, (11,)).status, "done")


# ---------------------------------------------------------------------------------------------------
# Silhouettes de l'inventaire
# ---------------------------------------------------------------------------------------------------

class TestInventorySilhouettes(BatchCase):
    def test_five_unread_silhouette_cells_used_to_suspend_every_action(self):
        self.build("inventory", inventory={10: (IRON, 12)}, silhouettes="drawn")
        result = self.control.split_slots(10, 5, (1,))
        self.assertNotEqual(result.status, "done")
        self.assertIn("unreadable_slot", [e.reason for e in self.control.journal if e.kind == "verification"])

    def test_with_the_silhouettes_read_as_empty_the_actions_prove_normally(self):
        self.build("inventory", inventory={10: (IRON, 12)}, silhouettes="read")
        result = self.control.split_slots(10, 5, (1,))
        self.assertEqual((result.status, result.reason), ("done", "split_done"))
        self.assertEqual(self.slots(5, 6, 7, 8, 9), [None] * 5)
        self.build("inventory", inventory={10: (LOG, 5)}, silhouettes="read")
        crafted = self.control.craft_items(PLANKS_RECIPE, 2)
        self.assertEqual((crafted.status, self.total(PLANKS)), ("done", 8))

    def test_a_silhouette_slot_is_never_a_source_or_a_destination(self):
        self.build("inventory", inventory={10: (IRON, 12)}, silhouettes="read")
        for source, dests in ((10, (5,)), (10, (8,)), (6, (1,)), (9, (6,))):
            self.assertEqual(self.control.split_slots(source, 1, dests).reason, "slot_not_allowed")
        self.assertNoClick()


# ---------------------------------------------------------------------------------------------------
# Fabrication rapide
# ---------------------------------------------------------------------------------------------------

def hopper_inventory(**extra):
    return {10: (IRON, 12), 11: (CHEST, 3), **extra}


class TestCraft(BatchCase):
    def test_one_hopper_consumes_exactly_the_recipe_and_is_proven_by_a_full_reading(self):
        self.build(inventory=hopper_inventory())
        result = self.control.craft_items(HOPPER_RECIPE, 1)
        self.assertEqual((result.status, result.reason), ("done", "craft_done"))
        self.assertEqual((self.total(IRON), self.total(CHEST), self.total(HOPPER)), (7, 2, 1))
        self.assertEqual(self.slots(*range(0, 10)), [None] * 10)  # grille et résultat vides
        self.assertIsNone(self.source.carried)
        self.assertEqual(result.reads, 3)  # avant, après le remplissage (résultat lu), après la prise
        self.assertEqual(len(self.shift_presses()), 1)
        self.assertEqual(len(self.presses(LEFT_BUTTON)) + len(self.presses(RIGHT_BUTTON)), result.clicks)
        self.assertReleased()
        self.assertIsNone(self.control.batch_pending)
        self.assertEqual(result.data["consumed"], {IRON: 5, CHEST: 1})

    def test_the_result_cell_is_read_before_the_take(self):
        self.build(inventory=hopper_inventory())
        self.control.craft_items(HOPPER_RECIPE, 1)
        entries = [(e.kind, e.reason) for e in self.control.journal if e.action == "craft"]
        fill = entries.index(("verification", "fill_done"))
        take = max(i for i, e in enumerate(entries) if e == ("input", "batch_visit"))
        self.assertLess(fill, take)  # la case résultat est vérifiée avant la prise
        self.assertEqual(self.game.effects.count(("craft",)), 1)

    def test_n_crafts_fill_n_per_cell_and_one_shift_click_takes_them_all(self):
        self.build(inventory={10: (IRON, 30), 11: (CHEST, 5)})
        result = self.control.craft_items(HOPPER_RECIPE, 4)
        self.assertEqual(result.status, "done", result)
        self.assertEqual((self.total(IRON), self.total(CHEST), self.total(HOPPER)), (10, 1, 4))
        self.assertEqual(result.data["takes"], 1)
        self.assertEqual(len(self.shift_presses()), 1)

    def test_a_shapeless_recipe_with_a_product_count(self):
        self.build(inventory={10: (LOG, 5)})
        result = self.control.craft_items(PLANKS_RECIPE, 3)
        self.assertEqual((result.status, self.total(LOG), self.total(PLANKS)), ("done", 2, 12))

    def test_the_two_by_two_grid_of_the_inventory_is_supported(self):
        self.build("inventory", inventory={10: (LOG, 5)})
        result = self.control.craft_items(PLANKS_RECIPE, 2)
        self.assertEqual((result.status, self.total(LOG), self.total(PLANKS)), ("done", 3, 8))

    def test_a_recipe_larger_than_the_two_by_two_grid_is_refused(self):
        self.build("inventory", inventory=hopper_inventory())
        result = self.control.craft_items(HOPPER_RECIPE, 1)
        self.assertEqual((result.status, result.reason), ("refused", "recipe_too_large"))
        self.assertNoClick()

    def test_the_first_feasible_candidate_recipe_is_used(self):
        self.build(inventory={10: (LOG, 5)})
        result = self.control.craft_items((HOPPER_RECIPE, PLANKS_RECIPE), 1)
        self.assertEqual((result.status, self.total(PLANKS)), ("done", 4))

    def test_the_funnel_chest_and_planks_click_and_read_counts(self):
        counts = {}
        self.build(inventory=hopper_inventory())
        counts["hopper"] = self.control.craft_items(HOPPER_RECIPE, 1)
        self.build(inventory={10: (PLANKS, 16)})
        counts["chest"] = self.control.craft_items(CHEST_RECIPE, 1)
        self.build(inventory={10: (LOG, 4)})
        counts["planks"] = self.control.craft_items(PLANKS_RECIPE, 1)
        self.assertEqual({k: (v.status, v.clicks, v.reads) for k, v in counts.items()},
                         {"hopper": ("done", 11, 3), "chest": ("done", 11, 3), "planks": ("done", 4, 3)})

    # -- refus avant tout clic -----------------------------------------------------------------------

    def test_insufficient_ingredients_are_refused_before_any_click(self):
        self.build(inventory={10: (IRON, 4), 11: (CHEST, 1)})
        result = self.control.craft_items(HOPPER_RECIPE, 1)
        self.assertEqual((result.status, result.reason), ("refused", "ingredients_insufficient"))
        self.assertNoClick()

    def test_an_unidentified_stack_that_could_carry_the_ingredient_is_refused(self):
        self.build(inventory={10: (IRON, 4), 11: (CHEST, 1), 12: (GOLD, 9)})
        result = self.control.craft_items(HOPPER_RECIPE, 1)
        self.assertEqual((result.status, result.reason), ("refused", "ingredient_unidentified"))
        self.assertNoClick()

    def test_an_unidentified_stack_elsewhere_does_not_block_a_sufficient_stock(self):
        self.build(inventory={**hopper_inventory(), 13: (GOLD, 9)})
        result = self.control.craft_items(HOPPER_RECIPE, 1)
        self.assertEqual((result.status, self.total(HOPPER)), ("done", 1))
        self.assertEqual(self.source.slots[13], (GOLD, 9))

    def test_a_non_empty_grid_is_refused(self):
        self.build(inventory={**hopper_inventory(), 5: (IRON, 1)})
        result = self.control.craft_items(HOPPER_RECIPE, 1)
        self.assertEqual((result.status, result.reason), ("refused", "grid_not_empty"))
        self.assertNoClick()

    def test_a_carried_stack_is_refused(self):
        self.build(inventory=hopper_inventory())
        self.source.carried = (IRON, 1)
        result = self.control.craft_items(HOPPER_RECIPE, 1)
        self.assertEqual((result.status, result.reason), ("refused", "cursor_not_empty"))
        self.assertNoClick()

    def test_a_chest_is_not_a_crafting_interface(self):
        self.build("chest27", inventory={1: (IRON, 12)})
        result = self.control.craft_items(HOPPER_RECIPE, 1)
        self.assertEqual((result.status, result.reason), ("refused", "interface_not_crafting"))
        self.assertNoClick()

    def test_insufficient_room_for_the_products_is_refused(self):
        full = {i: ("minecraft:cobblestone", 64) for i in range(12, 46)}
        self.build(inventory={10: (LOG, 1), 11: ("minecraft:torch", 5), **full})
        result = self.control.craft_items(PLANKS_RECIPE, 1)
        # la bûche libère une case : 4 planches y tiennent (taille de pile inconnue : une case par objet, borne
        # sûre) — avec 4 planches pour 1 case libre, le refus est prudent
        self.assertEqual((result.status, result.reason), ("refused", "room_insufficient"))
        self.assertNoClick()

    # -- tailles de pile apprises par l'observation (décision du 2026-12-17) ------------------------------

    def crowded_logs(self, **options):
        """10 bûches et une cobblestone : 35 cases libres une fois les bûches posées dans la grille."""
        self.build(inventory={10: (LOG, 10), 11: ("minecraft:cobblestone", 1)}, **options)
        return self.control

    def test_an_unknown_stack_size_splits_the_fabrication_into_lots_whose_products_fit_anyway(self):
        control = self.crowded_logs()
        self.assertIsNone(stack_limit(PLANKS, "1.20.6"))  # la table ne qualifie pas les planches
        result = control.craft_items(PLANKS_RECIPE, 10)  # 40 planches pour 35 cases libres
        self.assertEqual((result.status, result.reason), ("done", "craft_done"), result)
        self.assertEqual([lot["quantity"] for lot in result.data["lots"]], [8, 2])  # 32 planches d'abord
        self.assertEqual({lot["status"] for lot in result.data["lots"]}, {"done"})
        self.assertEqual((result.data["crafted"], self.total(PLANKS), self.total(LOG)), (10, 40, 0))
        self.assertNotEqual(result.reason, "room_insufficient")
        self.assertEqual(len(self.shift_presses()), 2)  # un lot, une prise : le refus du lot de 10 n'a rien émis
        self.assertEqual(control.stacks.lower(PLANKS, control._client_version()), 40)  # lu : au moins 40
        # aucun débordement lu : pas de maximum
        self.assertIsNone(control.stacks.proven(PLANKS, control._client_version()))
        self.assertReleased()

    def test_the_first_lot_is_the_largest_whose_products_fit_with_the_cautious_hypothesis(self):
        control = self.crowded_logs()
        _, menu = Batch(control, "craft").read_parked()
        with self.assertRaises(InputRefused) as caught:
            plan_craft(menu, PLANKS_RECIPE, 10, stacks=control.stacks)
        self.assertEqual((caught.exception.code, caught.exception.room_cap), ("room_insufficient", 8))
        self.assertEqual(plan_craft(menu, PLANKS_RECIPE, 8, stacks=control.stacks).produced, (PLANKS, 32))

    def test_a_batch_whose_first_minimal_lot_does_not_fit_is_still_refused(self):
        full = {i: ("minecraft:cobblestone", 64) for i in range(12, 46)}
        self.build(inventory={10: (LOG, 1), 11: ("minecraft:torch", 5), **full})
        result = self.control.craft_items(PLANKS_RECIPE, 1)
        self.assertEqual((result.status, result.reason), ("refused", "room_insufficient"))
        self.assertEqual(result.data.get("room_cap"), 0)
        self.assertNoClick()

    def test_an_overflow_read_after_a_lot_proves_the_maximum_and_sizes_the_next_lots(self):
        control = self.crowded_logs(stack_limit={PLANKS: 16})
        result = control.craft_items(PLANKS_RECIPE, 10)
        self.assertEqual((result.status, result.data["crafted"], self.total(PLANKS)), ("done", 10, 40), result)
        # 32 planches arrivent en deux cases de 16 : la première est pleine avant que la seconde s'ouvre
        self.assertEqual(control.stacks.proven(PLANKS, control._client_version()), 16)
        self.assertEqual(control.stacks.limit(PLANKS, control._client_version()), 16)

    def test_a_reading_above_the_proven_maximum_forgets_it(self):
        control = self.crowded_logs()
        version = control._client_version()
        control.stacks.observe_change(version, [None] * 3, [(PLANKS, 16), (PLANKS, 4), None])
        self.assertEqual(control.stacks.limit(PLANKS, version), 16)
        result = control.craft_items(PLANKS_RECIPE, 10)  # le jeu empile 40 planches dans une case : 40 > 16
        self.assertEqual(result.status, "done", result)
        self.assertIsNone(control.stacks.proven(PLANKS, version))
        self.assertEqual(control.stacks.assumed(PLANKS, version), 40)  # prudence : la borne basse

    def test_the_session_knowledge_never_comes_from_a_previous_session(self):
        first = self.crowded_logs()
        first.craft_items(PLANKS_RECIPE, 10)
        self.assertEqual(first.stacks.lower(PLANKS, first._client_version()), 40)
        second = self.crowded_logs()
        self.assertEqual(second.stacks.lower(PLANKS, second._client_version()), 0)

    def test_a_batch_larger_than_a_stack_is_split_into_proven_lots(self):
        planks = {i: (PLANKS, 4) for i in range(10, 22)}
        self.build(inventory=planks, stack_limit={PLANKS: 4})
        result = self.control.craft_items(CHEST_RECIPE, 6)
        self.assertEqual(result.status, "done", result)
        self.assertEqual([lot["quantity"] for lot in result.data["lots"]], [4, 2])
        self.assertEqual((self.total(PLANKS), self.total(CHEST)), (0, 6))
        self.assertEqual(len(self.shift_presses()), 2)  # un lot, une prise, une preuve
        self.assertEqual(result.data["crafted"], 6)

    def test_a_lot_that_fails_stops_the_chain(self):
        planks = {i: (PLANKS, 4) for i in range(10, 22)}
        self.build(inventory=planks, stack_limit={PLANKS: 4}, lost={2})
        result = self.control.craft_items(CHEST_RECIPE, 6)
        self.assertNotEqual(result.status, "done")
        self.assertEqual(len(result.data["lots"]), 1)

    # -- échecs en cours de lot ----------------------------------------------------------------------

    def wrong_result(self):
        other = Recipe("minecraft:x", "shaped", HOPPER_RECIPE.cells, PLANKS, 1, 3, 3)
        return (other, *cf.RECIPES[1:])

    def test_an_unexpected_result_is_refused_before_the_take_and_the_grid_is_emptied(self):
        self.build(inventory=hopper_inventory(), recipes=self.wrong_result())
        result = self.control.craft_items(HOPPER_RECIPE, 1)
        self.assertEqual((result.status, result.reason), ("restored", "result_unexpected"))
        self.assertEqual(self.game.effects.count(("craft",)), 0)  # le résultat n'a jamais été pris
        self.assertTrue(all(effect[1] != 0 for effect in self.game.effects if effect[0] == "shift"))
        self.assertEqual((self.total(IRON), self.total(CHEST), self.total(HOPPER), self.total(PLANKS)),
                         (12, 3, 0, 0))
        self.assertEqual(self.slots(*range(0, 10)), [None] * 10)
        self.assertReleased()
        self.assertIsNone(self.control.batch_pending)

    def test_an_empty_result_cell_is_also_refused_before_the_take(self):
        self.build(inventory=hopper_inventory(), recipes=())
        result = self.control.craft_items(HOPPER_RECIPE, 1)
        self.assertEqual((result.status, result.reason), ("restored", "result_unexpected"))
        self.assertEqual((self.total(IRON), self.total(CHEST)), (12, 3))

    def test_a_lost_click_while_filling_is_detected_and_the_inventory_is_restored(self):
        self.build(inventory=hopper_inventory(), lost={3})
        result = self.control.craft_items(HOPPER_RECIPE, 1)
        self.assertEqual((result.status, result.reason), ("restored", "fill_mismatch"))
        self.assertEqual(self.game.effects.count(("craft",)), 0)  # rien n'a été fabriqué sur un remplissage faux
        self.assertEqual((self.total(IRON), self.total(CHEST)), (12, 3))
        self.assertEqual(self.slots(*range(0, 10)), [None] * 10)
        self.assertIsNone(self.source.carried)
        self.assertReleased()

    def test_a_lost_pickup_while_filling_is_restored_without_a_duplicated_effect(self):
        self.build(inventory=hopper_inventory(), lost={1})
        result = self.control.craft_items(HOPPER_RECIPE, 1)
        self.assertEqual(result.status, "restored", result)
        self.assertEqual(result.reason, "fill_mismatch")
        self.assertEqual((self.total(IRON), self.total(CHEST), self.total(HOPPER)), (12, 3, 0))
        self.assertEqual(self.slots(*range(0, 10)), [None] * 10)

    def test_a_lost_take_click_leaves_the_filled_grid_which_is_emptied_by_a_bounded_cleanup(self):
        self.build(inventory=hopper_inventory())
        seen = []

        def lose_the_take(game, press, event):
            if game.shift and event[1] == LEFT_BUTTON and not seen:
                seen.append(press)
                game.lost.add(press)
        self.game.on_press = lose_the_take
        result = self.control.craft_items(HOPPER_RECIPE, 1)
        # la prise perdue n'est pas renvoyée (N = 1) : la grille est vidée par Maj + clic, l'inventaire d'avant relu
        self.assertEqual((result.status, result.data["crafted"]), ("restored", 0))
        self.assertEqual((self.total(IRON), self.total(CHEST), self.total(HOPPER)), (12, 3, 0))
        self.assertEqual(self.slots(*range(0, 10)), [None] * 10)
        self.assertEqual(self.game.effects.count(("craft",)), 0)
        self.assertEqual(len(self.shift_presses()), 1 + 6)  # la prise perdue puis six cases de grille
        self.assertReleased()
        self.assertIsNone(self.control.batch_pending)

    def test_f8_in_the_middle_of_the_fill_releases_and_reports_the_state(self):
        def stop(game, press, event):
            if press == 4:
                self.desktop.stop_file = True
        self.build(inventory=hopper_inventory(), on_press=stop)
        with self.assertRaises(InputStopped):
            self.control.craft_items(HOPPER_RECIPE, 1)
        self.assertReleased()
        self.assertEqual(len(self.presses()), 4)
        self.assertEqual(self.control.batch_pending.action, "craft")
        self.desktop.stop_file = False
        report = self.control.reconcile_batch()
        self.assertEqual(report.status, "suspended")
        self.assertEqual(len(self.presses()), 4)  # la réconciliation ne clique jamais

    def test_loss_of_focus_during_the_take_is_reported_and_nothing_is_resent(self):
        self.build(inventory=hopper_inventory())

        def lose(game, press, event):
            if game.shift:
                self.desktop.lost_focus_at = 0.0
        self.game.on_press = lose
        with self.assertRaises(InputAborted) as caught:
            self.control.craft_items(HOPPER_RECIPE, 1)
        self.assertEqual(caught.exception.code, "focus_lost")
        self.assertReleased()
        self.assertEqual(self.control.batch_pending.stage, "take")
        self.assertEqual(len(self.shift_presses()), 1)
        self.desktop.lost_focus_at = None
        report = self.control.reconcile_batch()
        self.assertEqual(report.status, "done")  # la fabrication a eu lieu avant l'interruption : prouvée par lecture
        self.assertIsNone(self.control.batch_pending)

    def test_a_take_stops_at_the_bound_when_the_grid_is_never_emptied(self):
        self.build(inventory={10: (IRON, 30), 11: (CHEST, 5)})

        def one_only():  # un jeu qui ne fabrique qu'un exemplaire par Maj + clic : la prise est répétée, bornée à N
            slots = self.source.slots
            if slots[0] is not None and self.game.deposit(slots[0]) is None:
                self.game.consume()
        self.game.quick_craft = one_only
        result = self.control.craft_items(HOPPER_RECIPE, 3)
        self.assertEqual((result.status, result.data["takes"]), ("done", 3))
        self.assertEqual(len(self.shift_presses()), 3)
        self.assertEqual(self.total(HOPPER), 3)

    def test_a_shorter_craft_than_asked_is_reported_partial_after_the_grid_is_emptied(self):
        self.build(inventory={10: (IRON, 30), 11: (CHEST, 5)})
        made = []

        def two_at_most():
            slots = self.source.slots
            while slots[0] is not None and len(made) < 2:
                if self.game.deposit(slots[0]) is not None:
                    break
                self.game.consume()
                made.append(1)
        self.game.quick_craft = two_at_most
        result = self.control.craft_items(HOPPER_RECIPE, 4)
        self.assertEqual((result.status, result.reason, result.data["crafted"]), ("partial", "craft_partial", 2))
        self.assertEqual((self.total(IRON), self.total(CHEST), self.total(HOPPER)), (20, 3, 2))
        self.assertEqual(self.slots(*range(0, 10)), [None] * 10)
        self.assertEqual(len(self.shift_presses()) - 6, 4)  # prises bornées à N = 4, puis un clic par case de grille
        self.assertIsNone(self.control.batch_pending)


# ---------------------------------------------------------------------------------------------------
# Session d'opérateur
# ---------------------------------------------------------------------------------------------------

class TestSession(BatchCase):
    def run_session(self, *commands, recipes=None):
        lines = iter([ARM_WORD, *commands, "quit"])
        self.out = []
        reports = Path(tempfile.mkdtemp(prefix="mc-batch-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(reports, ignore_errors=True))
        config = Config.load(ROOT / "config.example.json")
        result = screen_session(self.control, config, reports=reports, hwnd=1001, read_line=lambda prompt: next(lines),
                                write=self.out.append, recipes=recipes)
        files = sorted(reports.glob("screen-session-*.jsonl"))
        return result, [json.loads(line) for line in files[0].read_text(encoding="utf-8").splitlines()]

    def results(self, events):
        return [e["result"] for e in events if e.get("event") == "command"]

    def test_split_and_craft_are_commands_of_the_session_and_are_journaled(self):
        self.build(inventory={10: (IRON, 12), 11: (CHEST, 3), 12: (PLANKS, 9)})
        book = mock.Mock()
        book.recipes_for.return_value = (HOPPER_RECIPE,)
        book.alternatives.side_effect = lambda ing: tuple(sorted(ing.items))
        result, events = self.run_session("split 12 2 20 21", "craft hopper 1", "status", recipes=lambda: book)
        split, craft, status = self.results(events)
        self.assertEqual((split["status"], split["reason"]), ("done", "split_done"))
        self.assertEqual((craft["status"], craft["reason"]), ("done", "craft_done"))
        self.assertEqual(status["batch_pending"], False)
        book.recipes_for.assert_called_once_with("minecraft:hopper")
        self.assertEqual(self.slots(20, 21, 12), [(PLANKS, 2), (PLANKS, 2), (PLANKS, 5)])
        commands = [e for e in events if e.get("event") == "command"]
        self.assertTrue(any(entry["action"] == "craft" for entry in commands[1]["journal"]))
        self.assertEqual(self.total(HOPPER), 1)

    def test_malformed_commands_and_a_missing_recipe_book_are_refused_without_input(self):
        self.build(inventory={10: (IRON, 12)})
        result, events = self.run_session("split", "split 10 2", "split 10 0 1", "split a b c", "craft", "craft hopper",
                                          "craft hopper 0", "craft hopper 1")
        self.assertTrue(all(r["status"] == "refused" for r in self.results(events)))
        self.assertNoClick()

    def test_an_unknown_recipe_is_refused(self):
        self.build(inventory={10: (IRON, 12)})
        book = mock.Mock()
        book.recipes_for.return_value = ()
        result, events = self.run_session("craft dirt 1", recipes=lambda: book)
        self.assertEqual(self.results(events)[0]["status"], "refused")
        self.assertNoClick()

    def test_a_pending_batch_blocks_the_other_commands_until_reconcile(self):
        def stop(game, press, event):
            if press == 3:
                self.desktop.stop_file = True
        self.build(inventory={10: (IRON, 12)}, on_press=stop)
        result, events = self.run_session("split 10 2 1 2")
        self.assertEqual(result["status"], "stopped")  # F8 : fin de session, entrées relâchées
        self.assertReleased()
        self.desktop.stop_file = False
        result, events = self.run_session("split 10 2 3", "reconcile", "status")
        blocked, reconciled, status = self.results(events)
        self.assertEqual(blocked["status"], "refused")
        self.assertEqual(reconciled["status"], "suspended")
        self.assertTrue(status["batch_pending"])


class TestRecipeBookWiring(unittest.TestCase):
    def test_the_book_is_read_only_when_the_craft_command_asks_for_it(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("mc_cli", ROOT / "scripts" / "mc.py")
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        folder = Path(tempfile.mkdtemp(prefix="mc-recipes-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        config = folder / "config.json"
        config.write_text(json.dumps({"screen": {"instance_dir": str(folder)}}), encoding="utf-8")
        control = mock.Mock()
        control._client_version.return_value = "1.20.6"
        book = object()
        with mock.patch("runtime.recipe_files.cached", return_value=mock.Mock(book=book)) as cached:
            self.assertIs(cli.session_recipe_book(config, control), book)
        cached.assert_called_once_with(str(folder), "1.20.6")


if __name__ == "__main__":
    unittest.main()
