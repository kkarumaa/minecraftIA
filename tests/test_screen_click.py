"""Lot E6.3 : ``ClickSequencer`` (garde du clic de menu, Q7), en simulation pure.

Les trames viennent de ``HoverSource`` (un coffre fictif dont la case sous le curseur est surlignée) ; le déplacement et
l'appui sont des faux qui notent leurs événements : aucune entrée système, aucune fenêtre."""

import dataclasses
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import screen_fixtures as fx
from minecraftia import screen_menus
from minecraftia.screen_click import ClickAttempt, ClickSequencer, TooltipPending, proof_is_distinct
from minecraftia.screen_contracts import CursorState
from minecraftia.screen_input import (
    LEFT_BUTTON,
    InputLimits,
    InputRefused,
    StepKind,
    analyze_holds,
)
from minecraftia.screen_policy import ScreenPolicy

SPEC = fx.F3Spec(position=(100.5, 65.0, 100.5), yaw=-90.0, pitch=30.0, target=(102, 65, 100),
                 target_props=("facing: east", "type: single"))
PROFILE = fx.fictive_profile()
SLOT = 1
OTHER = [None, ("minecraft:coal", 9)] + [None] * 61


class EmittedAbort(InputRefused):
    """Faux ``InputAborted`` : une entrée a été émise puis interrompue."""

    def __init__(self, code, ended_at):
        super().__init__(code, "interrompu")
        self.emitted, self.ended_at = True, ended_at


class Rig:
    """Lecture complète d'un coffre curseur garé, source de trames qui suit le curseur, faux déplacement et appui."""

    def __init__(self, *, slots=None, title=None, policy=None, press_fails=None, land=True, carried=None, **options):
        park = fx.menu_frame("chest27").truth["park"]
        options = {**options, "carried": carried}
        self.scene = fx.menu_scene(fx.menu_frame("chest27", slots=slots, title=title, carried=carried,
                                                 cursor=park if carried else None), SPEC)
        self.bench = fx.ReportBench(self.scene, PROFILE, CursorState(True, self.scene.truth["park"]))
        self.clock, self.events = self.bench.clock, []
        self.source = fx.HoverSource(self.clock, SPEC, slots=slots, title=title, log=self.events, **options)
        self.read = self.bench.read()
        self.source.seq = self.bench.seq  # même source de numéros que la lecture
        self.plans, self.press_fails, self.land = [], press_fails, land
        self.sequencer = ClickSequencer(PROFILE, policy or ScreenPolicy.strict(), grab=self.source.grab,
                                        move=self.move, press=self.press, clock=self.clock,
                                        style=self.bench.adapter.config.menu_style)

    def move(self, plan):
        point = plan.steps[0].point
        self.events.append(("point", *point))
        if self.land:
            self.source.cursor = CursorState(True, point)
        self.clock.advance(0.05)

    def press(self, plan, *, frames, confirm):
        self.plans.append((plan, frames))
        started = self.clock()
        frame = self.source.grab()  # la trame que l'exécuteur prend lui-même avant l'appui
        confirm(frame)
        for step in plan.steps:
            if step.kind is StepKind.WAIT:
                self.clock.advance(step.seconds)
            else:
                self.events.append((step.kind.value, step.code))
        if self.press_fails is not None:
            raise EmittedAbort(self.press_fails, self.clock())
        return SimpleNamespace(completed=len(plan.steps), started_at=started, ended_at=self.clock(),
                               frame_seq=frame.seq, frame_age=self.clock() - frame.captured_at)

    def kinds(self):
        return [event[0] for event in self.events]

    def buttons(self):
        return [event for event in self.events if event[0].startswith("button")]


class TestNominalClick(unittest.TestCase):
    def test_the_guard_is_one_pass_of_the_pointer_then_one_held_click(self):
        rig = Rig()
        center = rig.read.interface.layout.slots[SLOT].center
        outcome = rig.sequencer.click(rig.read, SLOT)
        # Un seul aller sur la case : ni retour au point de stationnement, ni second survol (10.77).
        self.assertEqual([e for e in rig.events if e[0] == "point"], [("point", *center)])
        self.assertEqual(rig.kinds(), ["point", "grab", "grab", "grab", "button_down", "button_up"])
        plan, frames = rig.plans[0]
        self.assertEqual(frames, 3)  # lecture (référence garée) + deux trames survolées, avant la trame de l'exécuteur
        self.assertEqual((plan.label, plan.scope.value), ("click", "menu"))
        self.assertEqual(rig.buttons(), [("button_down", LEFT_BUTTON), ("button_up", LEFT_BUTTON)])
        self.assertLessEqual(analyze_holds(plan.steps).max_hold[0][1], 0.08)
        self.assertEqual((outcome.attempt.slot, outcome.attempt.frames, outcome.permission[0]), (SLOT, 3, True))

    def test_no_cursor_move_exists_in_the_click_plan_or_after_the_guard(self):
        rig = Rig()
        rig.sequencer.click(rig.read, SLOT)
        plan, _ = rig.plans[0]
        self.assertTrue(all(step.kind in (StepKind.BUTTON_DOWN, StepKind.WAIT, StepKind.BUTTON_UP)
                            for step in plan.steps))
        last_move = max(index for index, event in enumerate(rig.events) if event[0] == "point")
        self.assertEqual({event[0] for event in rig.events[last_move + 1:]},
                         {"grab", "button_down", "button_up"})

    def test_the_click_is_never_emitted_without_at_least_two_concordant_frames(self):
        rig = Rig()
        rig.sequencer.click(rig.read, SLOT)
        self.assertGreaterEqual(rig.plans[0][1], 2)
        # Sans trame de référence garée dans la lecture, la garde stricte refuse avant tout déplacement.
        lax = Rig()
        with self.assertRaises(InputRefused) as caught:
            lax.sequencer.click(dataclasses.replace(lax.read, reference=None), SLOT)
        self.assertEqual(caught.exception.code, "parked_recheck_missing")
        self.assertEqual((lax.events, lax.buttons()), ([], []))

    def test_shift_click_wraps_the_click_with_shift(self):
        rig = Rig()
        rig.sequencer.click(rig.read, SLOT, shift=True)
        plan, _ = rig.plans[0]
        self.assertEqual(plan.label, "shift_click")
        kinds = [step.kind for step in plan.steps if step.kind is not StepKind.WAIT]
        self.assertEqual(kinds, [StepKind.KEY_DOWN, StepKind.BUTTON_DOWN, StepKind.BUTTON_UP, StepKind.KEY_UP])

    def test_the_sequencer_never_concludes_it_hands_back_a_proof_to_make(self):
        rig = Rig()
        attempt = rig.sequencer.click(rig.read, SLOT).attempt
        self.assertIsInstance(attempt, ClickAttempt)
        before = SimpleNamespace(seq=attempt.after_seq, captured_at=attempt.ended_at + 1.0)
        same_instant = SimpleNamespace(seq=attempt.after_seq + 1, captured_at=attempt.ended_at)
        later = SimpleNamespace(seq=attempt.after_seq + 1, captured_at=attempt.ended_at + 0.01)
        self.assertFalse(proof_is_distinct(attempt, before))  # même trame que la garde : pas une preuve
        self.assertFalse(proof_is_distinct(attempt, same_instant))
        self.assertFalse(proof_is_distinct(attempt, later, settle=0.5))
        self.assertTrue(proof_is_distinct(attempt, later))
        expectation = attempt.expectation(settle=0.1)
        self.assertEqual((expectation.after_seq, expectation.not_before, expectation.fingerprint),
                         (attempt.after_seq, attempt.ended_at + 0.1, attempt.fingerprint))
        with self.assertRaises(InputRefused):
            attempt.expectation(settle=-1)


class TestRefusalsWithoutAnyClick(unittest.TestCase):
    def refused(self, rig, code, *, at_press=False):
        with self.assertRaises(InputRefused) as caught:
            rig.sequencer.click(rig.read, SLOT)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(rig.buttons(), [])  # jamais de bouton après un refus
        # Refus à la garde : aucun plan n'est lancé ; refus sur la trame de l'exécuteur : le plan existait mais rien n'a
        # été émis (ses étapes ne sont jamais jouées).
        self.assertEqual(len(rig.plans), 1 if at_press else 0)
        self.assertFalse(hasattr(caught.exception, "attempt"))
        return caught.exception

    def test_interface_closed_between_the_reading_and_the_last_hover(self):
        rig = Rig()
        rig.source.on_grab = lambda source, n: setattr(source, "world", n >= 2)
        self.refused(rig, "interface_closed")

    def test_interface_closed_on_the_frame_the_executor_takes_just_before_the_press(self):
        rig = Rig()
        rig.source.on_grab = lambda source, n: setattr(source, "world", n >= 3)
        self.refused(rig, "interface_closed", at_press=True)

    def test_a_stale_confirmation_frame_is_refused(self):
        rig = Rig()
        rig.source.late = {2: 0.3}  # la dernière trame survolée vieillit de 300 ms avant la décision
        self.refused(rig, "stale_capture")

    def test_a_frame_that_ages_between_the_guard_and_the_press_is_refused(self):
        rig = Rig()
        rig.source.late = {3: 0.3}
        self.refused(rig, "stale_capture", at_press=True)

    def test_slot_changed_between_the_parked_reference_and_the_hover(self):
        rig = Rig()
        rig.source.on_grab = lambda source, n: setattr(source, "slots", OTHER if n >= 1 else None)
        error = self.refused(rig, "frames_discordant")  # intérieur différent de la référence sous le voile
        self.assertIn("intérieur différent", str(error))

    def test_thumbnail_changed_after_the_first_hover(self):
        rig = Rig()
        rig.source.on_grab = lambda source, n: setattr(source, "slots", OTHER if n >= 2 else None)
        self.refused(rig, "frames_discordant")

    def test_thumbnail_changed_on_the_press_frame(self):
        rig = Rig()
        rig.source.on_grab = lambda source, n: setattr(source, "slots", OTHER if n >= 3 else None)
        self.refused(rig, "frames_discordant", at_press=True)

    def test_cursor_that_does_not_reach_the_cell_is_refused_before_anything_else(self):
        rig = Rig(land=False)
        self.refused(rig, "cursor_outside_cell")
        self.assertEqual(rig.kinds().count("point"), 1)

    def test_an_unknown_menu_title_is_refused_before_the_cursor_moves(self):
        rig = Rig(title="Shop")
        self.refused(rig, "interface_not_expected")  # le titre inconnu n'est pas lu comme le menu attendu
        self.assertEqual(rig.events, [])

    def test_an_old_reading_or_a_cursor_on_the_target_is_refused_before_the_cursor_moves(self):
        rig = Rig()
        rig.clock.advance(2.0)
        self.refused(rig, "stale_observation")
        self.assertEqual(rig.events, [])
        rig = Rig()
        cell = rig.read.interface.layout.slots[SLOT]
        hovered = dataclasses.replace(rig.read, cursor=CursorState(True, cell.center))
        with self.assertRaises(InputRefused) as caught:
            rig.sequencer.click(hovered, SLOT)
        self.assertEqual(caught.exception.code, "parked_recheck_missing")
        self.assertEqual(rig.events, [])

    def test_a_slot_that_is_not_in_the_reading_is_refused(self):
        rig = Rig()
        for index in (-1, 63, 1.0):
            with self.assertRaises(InputRefused):
                rig.sequencer.click(rig.read, index)
        self.assertEqual(rig.events, [])

    def test_a_hidden_cursor_on_a_confirmation_frame_is_refused(self):
        rig = Rig()
        rig.source.on_grab = lambda source, n: setattr(source, "cursor", CursorState(False, None))
        rig.sequencer.move = lambda plan: None  # le curseur reste caché
        with self.assertRaises(InputRefused) as caught:
            rig.sequencer.click(rig.read, SLOT)
        self.assertEqual(caught.exception.code, "cursor_hidden")
        self.assertEqual(rig.buttons(), [])

    def test_a_plugin_policy_that_skips_the_parked_recheck_is_refused_at_construction(self):
        with self.assertRaises(InputRefused) as caught:
            Rig(policy=ScreenPolicy(require_parked_recheck=False))
        self.assertEqual(caught.exception.code, "policy_not_strict")


class TestStrictHoveredSlot(unittest.TestCase):
    """Case survolée : voile blanc mesuré et info-bulle du client, lues strictement (aucun élargissement)."""

    FULL = [None, ("minecraft:coal", 16)] + [None] * 61

    def refused(self, rig, codes, slot=SLOT):
        with self.assertRaises(InputRefused) as caught:
            rig.sequencer.click(rig.read, slot)
        self.assertIn(caught.exception.code, codes)
        self.assertEqual(rig.buttons(), [])
        self.assertFalse(hasattr(caught.exception, "attempt"))
        return caught.exception

    def test_full_slot_with_tooltip_is_accepted_and_clicked_once(self):
        rig = Rig(slots=self.FULL, tooltip=True)
        outcome = rig.sequencer.click(rig.read, SLOT)
        self.assertEqual(rig.buttons(), [("button_down", LEFT_BUTTON), ("button_up", LEFT_BUTTON)])
        self.assertEqual((len(rig.plans), outcome.attempt.slot, outcome.permission[0]), (1, SLOT, True))
        self.assertEqual(rig.kinds(), ["point", "grab", "grab", "grab", "button_down", "button_up"])

    def test_empty_slot_hovered_is_accepted(self):
        rig = Rig()
        rig.sequencer.click(rig.read, 3)
        self.assertEqual(len(rig.buttons()), 2)

    def test_the_tooltip_really_leaves_the_hovered_frame_unverified(self):
        # Garde-fou de la simulation : sans lecture stricte, ce cas était refusé (``content_changed``).
        from minecraftia.screen_menus import read_interface
        rig = Rig(slots=self.FULL, tooltip=True)
        rig.source.cursor = CursorState(True, rig.read.interface.layout.slots[SLOT].center)
        frame = rig.source.grab()
        reading = read_interface(frame.frame, PROFILE, captured_at=frame.captured_at, cursor=frame.cursor,
                                 contents=False, style=rig.sequencer.style)
        self.assertFalse(reading.layout.verified[SLOT])

    def test_item_or_count_changed_only_on_the_hovered_frames_is_refused(self):
        for other in (("minecraft:coal", 15), ("minecraft:iron_ingot", 16)):
            rig = Rig(slots=self.FULL, tooltip=True)
            changed = [None, other] + [None] * 61
            rig.source.on_grab = lambda source, n, changed=changed: setattr(
                source, "slots", changed if n in (1, 2) else self.FULL)
            self.refused(rig, ("frames_discordant", "content_changed"))

    def test_tooltip_over_the_hovered_slot_is_refused(self):
        rig = Rig(slots=self.FULL, tooltip=(-6, 0))
        error = self.refused(rig, ("frames_discordant",))
        self.assertIn("recouvrement", str(error))

    def test_a_hovered_frame_without_veil_is_refused(self):
        rig = Rig(slots=self.FULL, veil=False)
        self.refused(rig, ("frames_discordant",))
        rig = Rig(veil=False)  # case vide sans voile : même refus
        self.refused(rig, ("frames_discordant",), slot=3)

    def test_veil_lost_on_the_press_frame_is_refused_without_a_click(self):
        rig = Rig(slots=self.FULL, tooltip=True)
        rig.source.on_grab = lambda source, n: setattr(source, "veil", n < 3)
        self.refused(rig, ("frames_discordant",))
        self.assertEqual(len(rig.plans), 1)  # refus sur la trame de l'exécuteur : rien n'est émis

    def test_pointer_outside_the_cell_is_still_refused(self):
        rig = Rig(slots=self.FULL, tooltip=True, land=False)
        self.refused(rig, ("cursor_outside_cell",))

    def test_a_reference_that_is_not_parked_is_refused_before_the_pointer_moves(self):
        rig = Rig(slots=self.FULL)
        center = rig.read.interface.layout.slots[SLOT].center
        on_cell = dataclasses.replace(rig.read, cursor=CursorState(True, center))
        with self.assertRaises(InputRefused) as caught:
            rig.sequencer.click(on_cell, SLOT)
        self.assertEqual(caught.exception.code, "parked_recheck_missing")
        self.assertEqual((rig.events, rig.buttons()), ([], []))


class TestCarriedStackPose(unittest.TestCase):
    """Pose d'une pile portée : la case visée est prouvée vide et survolée sous la pile lue sur la référence garée."""

    COAL = ("minecraft:coal", 16)
    TARGET = 3  # case vide du coffre simulé

    def refused(self, rig, codes, slot=TARGET):
        with self.assertRaises(InputRefused) as caught:
            rig.sequencer.click(rig.read, slot)
        self.assertIn(caught.exception.code, codes)
        self.assertEqual(rig.buttons(), [])
        self.assertFalse(hasattr(caught.exception, "attempt"))
        return caught.exception

    def test_the_reference_reads_a_carried_stack(self):
        rig = Rig(carried=self.COAL)
        self.assertIs(rig.read.observation.menu.cursor_empty.value, False)

    def test_a_pose_on_an_empty_slot_is_guarded_and_clicked_exactly_once(self):
        rig = Rig(carried=self.COAL)
        center = rig.read.interface.layout.slots[self.TARGET].center
        outcome = rig.sequencer.click(rig.read, self.TARGET)
        self.assertEqual(rig.buttons(), [("button_down", LEFT_BUTTON), ("button_up", LEFT_BUTTON)])
        self.assertEqual(len(rig.plans), 1)
        self.assertEqual([e for e in rig.events if e[0] == "point"], [("point", *center)])
        self.assertEqual((outcome.attempt.slot, outcome.attempt.frames, outcome.permission[0]), (self.TARGET, 3, True))
        last_move = max(index for index, event in enumerate(rig.events) if event[0] == "point")
        self.assertEqual({event[0] for event in rig.events[last_move + 1:]}, {"grab", "button_down", "button_up"})

    def test_pose_checks_the_geometry_once_per_confirmation_frame(self):
        rig = Rig(carried=self.COAL)
        original_grab = rig.source.grab
        frames = []

        def grab(**options):
            captured = original_grab(**options)
            # La source peut rendre deux fois la même image ; distinguer les acquisitions pour ce test.
            frame = dataclasses.replace(captured.frame)
            frames.append(frame)
            return dataclasses.replace(captured, frame=frame)

        rig.source.grab = rig.sequencer.grab = grab
        with mock.patch.object(screen_menus, "measure_layout", wraps=screen_menus.measure_layout) as measure:
            rig.sequencer.click(rig.read, self.TARGET)

        self.assertEqual(len(frames), 3)
        self.assertEqual([id(call.args[0]) for call in measure.call_args_list], [id(frame) for frame in frames])

    def test_a_pose_on_an_occupied_slot_is_refused_without_a_click(self):
        rig = Rig(carried=self.COAL)  # case 1 : cobblestone dans le coffre simulé
        self.refused(rig, ("frames_discordant",), slot=SLOT)
        rig = Rig(slots=[None] * 3 + [("minecraft:coal", 5)] + [None] * 59, carried=self.COAL)
        error = self.refused(rig, ("frames_discordant",))
        self.assertIn("vide", str(error))

    def test_another_stack_or_count_on_the_hovered_frames_is_refused(self):
        for other in (("minecraft:coal", 15), ("minecraft:iron_ingot", 16)):
            rig = Rig(carried=self.COAL)
            rig.source.on_grab = lambda source, n, other=other: setattr(
                source, "carried", other if n in (1, 2) else self.COAL)
            self.refused(rig, ("frames_discordant", "content_changed"))

    def test_the_stack_changing_on_the_press_frame_is_refused_without_an_emission(self):
        rig = Rig(carried=self.COAL)
        rig.source.on_grab = lambda source, n: setattr(source, "carried", ("minecraft:coal", 15) if n >= 3
                                                       else self.COAL)
        self.refused(rig, ("frames_discordant",))
        self.assertEqual(len(rig.plans), 1)  # refus sur la trame de l'exécuteur : rien n'est émis

    def test_a_hovered_frame_without_veil_or_with_a_tooltip_over_the_slot_is_refused(self):
        self.refused(Rig(carried=self.COAL, veil=False), ("frames_discordant",))
        self.refused(Rig(carried=self.COAL, tooltip=(-6, 0)), ("frames_discordant",))

    def test_the_stack_not_following_the_pointer_is_refused(self):
        rig = Rig(carried=self.COAL)
        center = rig.read.interface.layout.slots[self.TARGET].center
        rig.source.on_grab = lambda source, n: setattr(source, "carried", None) if n >= 2 else None
        self.refused(rig, ("frames_discordant",))
        self.assertEqual(rig.events[0], ("point", *center))

    def test_a_pointer_that_does_not_reach_the_cell_is_refused(self):
        rig = Rig(carried=self.COAL, land=False)
        self.refused(rig, ("cursor_outside_cell",))

    def test_without_a_proven_carried_stack_the_take_path_is_unchanged(self):
        rig = Rig()
        self.assertIs(rig.read.observation.menu.cursor_empty.value, True)
        rig.sequencer.click(rig.read, SLOT)
        self.assertEqual(len(rig.buttons()), 2)
        # Une pile dessinée à l'écran alors que la lecture garée n'en a pas prouvé : la preuve de la prise la refuse.
        rig = Rig()
        rig.source.carried = self.COAL
        self.refused(rig, ("frames_discordant",), slot=self.TARGET)


class TestOnePassTooltip(unittest.TestCase):
    """Infobulle lue sur la trame survolée du passage unique (10.77) ; attente sans déplacement ; refus sans clic."""

    FULL = [None, ("minecraft:coal", 16)] + [None] * 61

    def rig(self, **options):
        return Rig(slots=self.FULL, tooltip=True, **options)

    def points(self, rig):
        return [event for event in rig.events if event[0] == "point"]

    def test_the_tooltip_is_checked_on_the_first_hovered_frame_of_the_same_pass(self):
        rig = self.rig()
        seen = []
        rig.sequencer.click(rig.read, SLOT, tooltip=lambda frame: seen.append(
            (frame.seq, rig.read.interface.layout.slots[SLOT].contains(frame.cursor.client_xy))))
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0][1])  # le curseur est sur la case : c'est la trame survolée
        self.assertEqual(len(self.points(rig)), 1)  # aucun passage séparé pour l'infobulle
        self.assertEqual(len(rig.buttons()), 2)
        self.assertEqual(rig.kinds(), ["point", "grab", "grab", "grab", "button_down", "button_up"])

    def test_a_wrong_tooltip_refuses_without_a_click_and_flags_the_moved_pointer(self):
        rig = self.rig()

        def wrong(frame):
            raise InputRefused("tooltip_mismatch", "l'infobulle nomme un autre objet")
        with self.assertRaises(InputRefused) as caught:
            rig.sequencer.click(rig.read, SLOT, tooltip=wrong)
        self.assertEqual(caught.exception.code, "tooltip_mismatch")
        self.assertTrue(caught.exception.moved)  # l'appelant doit regarer ; aucun bouton n'a été émis
        self.assertEqual((rig.buttons(), rig.plans), ([], []))
        self.assertFalse(hasattr(caught.exception, "attempt"))

    def test_an_absent_tooltip_is_waited_for_on_new_frames_without_moving_the_pointer(self):
        rig = self.rig()
        calls = []

        def late(frame):
            calls.append(frame.seq)
            if len(calls) < 3:
                raise TooltipPending("pas encore affichée")
        rig.sequencer.click(rig.read, SLOT, tooltip=late)
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(set(calls)), 3)  # trois trames distinctes
        self.assertEqual(len(self.points(rig)), 1)  # le pointeur n'a pas bougé pendant l'attente
        self.assertEqual(len(rig.buttons()), 2)

    def test_a_tooltip_that_never_appears_refuses_after_a_bounded_wait(self):
        rig = self.rig()
        calls = []

        def never(frame):
            calls.append(frame.seq)
            raise TooltipPending("absente")
        with self.assertRaises(InputRefused) as caught:
            rig.sequencer.click(rig.read, SLOT, tooltip=never)
        self.assertEqual(caught.exception.code, "tooltip_unreadable")
        self.assertEqual(len(calls), 1 + rig.sequencer.tooltip_frames)
        self.assertEqual((len(self.points(rig)), rig.buttons()), (1, []))

    def test_the_wait_is_bounded_in_time_too(self):
        rig = Rig(slots=self.FULL, tooltip=True)
        rig.sequencer.tooltip_wait = 0.0
        calls = []

        def never(frame):
            calls.append(frame.seq)
            raise TooltipPending("absente")
        with self.assertRaises(InputRefused):
            rig.sequencer.click(rig.read, SLOT, tooltip=never)
        self.assertEqual(len(calls), 1)

    def test_no_tooltip_check_is_made_when_none_is_requested(self):
        rig = self.rig()
        rig.sequencer.click(rig.read, SLOT)
        self.assertEqual(len(rig.buttons()), 2)

    def test_an_emergency_stop_or_a_lost_focus_during_the_pass_sends_no_click(self):
        for code in ("stopped", "focus_lost"):
            with self.subTest(code=code):
                rig = self.rig()

                def failing_move(plan, code=code, rig=rig):
                    rig.events.append(("point", *plan.steps[0].point))
                    error = InputRefused(code, "interrompu")
                    error.emitted = False
                    raise error
                rig.sequencer.move = failing_move
                with self.assertRaises(InputRefused) as caught:
                    rig.sequencer.click(rig.read, SLOT, tooltip=lambda frame: None)
                self.assertEqual(caught.exception.code, code)
                self.assertEqual((rig.buttons(), rig.plans), ([], []))
                self.assertFalse(hasattr(caught.exception, "attempt"))

    def test_an_interrupted_move_flags_the_pointer_as_possibly_moved(self):
        rig = self.rig()

        def interrupted(plan):
            rig.events.append(("point", *plan.steps[0].point))
            raise EmittedAbort("stopped", rig.clock())
        rig.sequencer.move = interrupted
        with self.assertRaises(InputRefused) as caught:
            rig.sequencer.click(rig.read, SLOT)
        self.assertTrue(caught.exception.moved)
        self.assertEqual(rig.buttons(), [])

    def test_a_refusal_before_the_move_does_not_flag_the_pointer(self):
        rig = self.rig()
        with self.assertRaises(InputRefused) as caught:
            rig.sequencer.click(dataclasses.replace(rig.read, reference=None), SLOT)
        self.assertFalse(getattr(caught.exception, "moved", False))


class TestFailureAfterTheClick(unittest.TestCase):
    def test_an_interrupted_press_carries_the_consumed_attempt_and_is_never_repeated(self):
        rig = Rig(press_fails="stopped")
        with self.assertRaises(InputRefused) as caught:
            rig.sequencer.click(rig.read, SLOT)
        attempt = caught.exception.attempt
        self.assertEqual((caught.exception.code, attempt.slot, attempt.frames), ("stopped", SLOT, 3))
        self.assertEqual(len(rig.plans), 1)  # un seul appui tenté, aucune relance
        self.assertEqual(attempt.ended_at, rig.clock())  # fin réelle de l'entrée interrompue

    def test_a_refusal_before_any_input_carries_no_attempt(self):
        rig = Rig()
        rig.source.on_grab = lambda source, n: setattr(source, "world", n >= 3)
        with self.assertRaises(InputRefused) as caught:
            rig.sequencer.click(rig.read, SLOT)
        self.assertFalse(hasattr(caught.exception, "attempt"))


class TestConstruction(unittest.TestCase):
    def test_invalid_collaborators_or_bounds_are_refused(self):
        rig = Rig()
        base = {"grab": rig.source.grab, "move": rig.move, "press": rig.press}
        for changes in ({"grab": None}, {"hover_settle": -1}, {"max_read_age": 10.0}, {"max_read_age": 0}):
            with self.assertRaises(InputRefused):
                ClickSequencer(PROFILE, ScreenPolicy.strict(), **{**base, **changes})
        with self.assertRaises(InputRefused):
            ClickSequencer("profil", ScreenPolicy.strict(), **base)

    def test_limits_are_used_for_the_hold(self):
        rig = Rig()
        rig.sequencer.limits = InputLimits(tap_hold=0.03)
        rig.sequencer.click(rig.read, SLOT)
        self.assertAlmostEqual(analyze_holds(rig.plans[0][0].steps).max_hold[0][1], 0.03)


if __name__ == "__main__":
    unittest.main()
