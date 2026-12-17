import dataclasses
import json
import sys
import types
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import screen_fixtures as fx
from minecraftia import screen_actions
from minecraftia.engine import MAX_AGE, RULES
from minecraftia.screen_actions import (
    SHEETS,
    Effect,
    EffectCheck,
    Expectation,
    MaintenanceState,
    Next,
    StackExpectation,
    TransferExpectation,
    action_limits,
    after_input,
    arm_stack,
    decide_f3_open,
    decide_park,
    decide_pause_exit,
    is_animated_content,
    make_planner,
    observe_state,
    plan_for,
    prepare_stack,
    prepare_transfer,
    reconcile,
    resolve_transfer_source,
    slot_contents,
    verify_f3_open,
    verify_parked,
    verify_pause_exit,
    verify_pickup,
    verify_place,
    verify_transfer,
)
from minecraftia.screen_contracts import CursorState
from minecraftia.screen_f3 import F3State
from minecraftia.screen_input import (
    LEFT_BUTTON,
    RIGHT_BUTTON,
    FixedKeys,
    InputRefused,
    PlanScope,
    StepKind,
    button_down,
    button_up,
    key_down,
    key_up,
    wait,
)
from minecraftia.screen_menus import NullIconReader
from minecraftia.screen_observation import Field, Interface, Problem, Quality
from minecraftia.screen_policy import ClickMotif, ScreenPolicy
from minecraftia.screen_profile import EXTENDED_FLAG

SPEC = fx.F3Spec(position=(100.5, 65.0, 100.5), yaw=-90.0, pitch=30.0, target=(102, 65, 100),
                 target_props=("facing: east", "type: single"))
HIDDEN = CursorState(False, None)
ALLOWED = (True, ClickMotif.ALLOWED)
POLICY = ScreenPolicy.strict()
QWERTY = fx.options_profile("options_default_qwerty.txt")
AZERTY = fx.options_profile("options_azerty_remapped.txt")
WORLD = fx.world_scene(SPEC)
NO_F3 = fx.world_scene(SPEC, f3=False)
PAUSE = fx.menu_scene(fx.pause_frame(), SPEC)
CHEST = fx.menu_scene(fx.menu_frame("chest27"), SPEC)
OVER_SLOT = CursorState(True, CHEST.truth["centers"][1])
ESCAPE, F3 = 0x01, 0x3D


def refused(test, code, call, *args, **kwargs):
    with test.assertRaises(InputRefused) as caught:
        call(*args, **kwargs)
    test.assertEqual(caught.exception.code, code)


class TestSheets(unittest.TestCase):
    def test_first_batch_is_complete_and_ordered(self):
        self.assertEqual(list(SHEETS), ["pause_exit", "f3_open", "park", "look", "close", "open", "pickup_stack",
                                        "place_stack", "transfer_exact"])
        self.assertEqual([sheet.order for sheet in SHEETS.values()], [1, 2, 3, 4, 5, 6, 7, 7, 8])

    def test_maintenance_actions_are_internal_and_outside_the_catalogue(self):
        for name, sheet in SHEETS.items():
            if sheet.category != "qualification":
                self.assertEqual(sheet.category == "maintenance", name not in RULES, name)
            else:
                self.assertNotIn(name, RULES)  # N3 : primitives de qualification, hors catalogue
        self.assertEqual({n for n, s in SHEETS.items() if s.category == "maintenance"},
                         {"pause_exit", "f3_open", "park"})
        self.assertEqual({n for n, s in SHEETS.items() if s.category == "qualification"},
                         {"pickup_stack", "place_stack"})

    def test_catalogue_parameters_are_those_of_the_engine(self):
        for name in ("look", "open", "close", "transfer_exact"):
            self.assertEqual(SHEETS[name].parameters, RULES[name][1])
        self.assertNotIn("walk", SHEETS)  # N7 : aucun déplacement dans ce lot
        self.assertNotIn("navigate", SHEETS)
        self.assertNotIn("sleep", SHEETS)

    def test_every_sheet_documents_its_contract(self):
        for sheet in SHEETS.values():
            for text in (sheet.inputs, sheet.effect, sheet.proof, sheet.reconcile):
                self.assertTrue(text.strip(), sheet.name)
            self.assertTrue(sheet.preconditions and sheet.bounds, sheet.name)
            json.dumps(sheet.to_dict(), allow_nan=False)

    def test_click_actions_are_menu_scoped_and_the_rest_world_scoped(self):
        for name, sheet in SHEETS.items():
            self.assertEqual(sheet.scope, PlanScope.MENU if name in {"pickup_stack", "place_stack", "transfer_exact"}
                             else PlanScope.WORLD, name)

    def test_transfer_limits_are_declared(self):
        limits = action_limits("transfer_exact")
        self.assertIn("stack", limits)
        self.assertIn("destination", limits)
        self.assertIn("fill_rule", limits)
        self.assertEqual(action_limits("inconnue"), {})

    def test_f3_is_never_closed(self):
        self.assertNotIn("f3_close", SHEETS)
        self.assertFalse([name for name in dir(screen_actions) if "close" in name and "f3" in name.lower()])
        refused(self, "unknown_action", plan_for, "f3_close")
        refused(self, "unknown_action", plan_for, "walk")


class TestPlans(unittest.TestCase):
    def test_pause_exit_is_one_escape_tap(self):
        plan = plan_for("pause_exit")
        self.assertEqual(plan.steps, (key_down(ESCAPE), wait(0.05), key_up(ESCAPE)))
        self.assertEqual(plan.label, "pause_exit")
        self.assertLessEqual(dict(plan.analysis.max_hold)[ESCAPE], 0.08)

    def test_f3_open_is_one_f3_tap(self):
        plan = plan_for("f3_open")
        self.assertEqual(plan.steps, (key_down(F3), wait(0.05), key_up(F3)))
        custom = plan_for("f3_open", fixed=FixedKeys(debug="key.keyboard.f4"))
        self.assertEqual(custom.steps[0], key_down(0x3E))

    def test_fixed_key_override_reaches_the_pause_exit(self):
        self.assertEqual(plan_for("pause_exit", fixed=FixedKeys(escape="key.keyboard.f7")).steps[0], key_down(0x41))
        refused(self, "unknown_binding", plan_for, "pause_exit", fixed=FixedKeys(escape="key.keyboard.unknown"))

    def test_park_is_a_single_absolute_move_without_button_or_key(self):
        plan = plan_for("park", point=(776, 210), size=(1280, 720))
        self.assertEqual([s.kind for s in plan.steps], [StepKind.MOVE_TO])
        self.assertEqual(plan.holds, frozenset())
        refused(self, "point_outside", plan_for, "park", point=(2000, 5), size=(1280, 720))

    def test_look_is_a_bounded_relative_pulse_gated_by_the_profile(self):
        plan = plan_for("look", dx=3, dy=-2, profile=QWERTY)
        self.assertEqual((sum(s.dx for s in plan.steps), sum(s.dy for s in plan.steps)), (3, -2))
        refused(self, "look_too_large", plan_for, "look", dx=13, dy=0, profile=QWERTY)
        refused(self, "unknown_mouse_settings", plan_for, "look", dx=3, dy=0, profile=fx.fictive_profile())

    def test_open_uses_the_effective_use_binding(self):
        self.assertEqual(plan_for("open", profile=QWERTY).steps,
                         (button_down(RIGHT_BUTTON), wait(0.05), button_up(RIGHT_BUTTON)))
        self.assertEqual(plan_for("open", profile=QWERTY).label, "open")
        refused(self, "unknown_binding", plan_for, "open", profile=fx.options_profile("options_truncated.txt"))
        refused(self, "unknown_binding", plan_for, "open", profile=None)

    def test_close_is_escape_by_default_or_the_inventory_binding(self):
        self.assertEqual(plan_for("close", profile=QWERTY).steps, (key_down(ESCAPE), wait(0.05), key_up(ESCAPE)))
        self.assertEqual(plan_for("close", profile=AZERTY, via="inventory").steps[0], key_down(0x17))
        self.assertEqual(plan_for("close", profile=AZERTY, via="inventory").label, "close")
        refused(self, "unknown_binding", plan_for, "close", profile=None, via="inventory")
        refused(self, "invalid_plan", plan_for, "close", profile=QWERTY, via="chat")
        self.assertEqual(plan_for("close", via="escape").steps[0], key_down(ESCAPE))  # sans profil : aucune dépendance

    def test_click_actions_need_the_guard(self):
        for name in ("pickup_stack", "place_stack", "transfer_exact"):
            plan = plan_for(name, permission=ALLOWED)
            self.assertEqual(plan.label, name)
            self.assertEqual(plan.scope, PlanScope.MENU)
            self.assertIn(LEFT_BUTTON, plan.holds)
            refused(self, "frames_insufficient", plan_for, name, permission=(False, ClickMotif.FRAMES_INSUFFICIENT))
            refused(self, "click_not_permitted", plan_for, name)
        self.assertEqual(plan_for("pickup_stack", permission=ALLOWED).steps,
                         (button_down(LEFT_BUTTON), wait(0.05), button_up(LEFT_BUTTON)))

    def test_transfer_never_uses_number_keys_and_releases_in_order(self):
        steps = plan_for("transfer_exact", permission=ALLOWED).steps
        codes = [(s.kind, s.code) for s in steps if s.code]
        self.assertEqual([c for _, c in codes], [0x2A, LEFT_BUTTON, LEFT_BUTTON, 0x2A])

    def test_unknown_keys_never_produce_a_world_plan(self):
        broken = fx.options_profile("options_truncated.txt")
        for name in ("open",):
            refused(self, "unknown_binding", plan_for, name, profile=broken)
        refused(self, "unknown_binding", plan_for, "close", profile=broken, via="inventory")

    def test_no_plan_ever_holds_a_key_beyond_the_bounds(self):
        plans = [plan_for("pause_exit"), plan_for("f3_open"), plan_for("open", profile=QWERTY),
                 plan_for("close"), plan_for("pickup_stack", permission=ALLOWED),
                 plan_for("transfer_exact", permission=ALLOWED)]
        for plan in plans:
            for code, hold in plan.analysis.max_hold:
                self.assertLessEqual(hold, 0.3 if code in plan.modifiers else 0.08, plan.label)
            self.assertLessEqual(plan.duration, plan.max_seconds)
            self.assertLessEqual(plan.max_seconds, 5.0)


class Bench(unittest.TestCase):
    """Lectures complètes déterministes ; ``now`` suit l'horloge simulée du banc."""

    def bench(self, fixture, cursor=HIDDEN, profile=QWERTY):
        return fx.ReportBench(fixture, profile, cursor)

    @staticmethod
    def now(bench):
        return bench.clock()


class TestPauseExit(Bench):
    def test_pause_read_gives_one_escape_and_its_proof(self):
        bench = self.bench(PAUSE, CursorState(True, (640, 360)))
        report = bench.read()
        decision = decide_pause_exit(report, QWERTY, now=self.now(bench))
        self.assertTrue(decision.act)
        self.assertEqual(decision.plan, plan_for("pause_exit"))
        self.assertFalse(decision.focus_first)
        self.assertEqual(decision.expectation.action, "pause_exit")
        self.assertEqual(decision.expectation.after_seq, report.observation.seq)
        self.assertEqual(decision.expectation.not_before, self.now(bench))

    def test_background_window_asks_for_the_foreground_before_the_press(self):
        bench = self.bench(PAUSE, CursorState(True, (640, 360)))
        report = bench.read(win=fx.window(1280, 720, foreground=False))
        decision = decide_pause_exit(report, QWERTY, now=self.now(bench))
        self.assertTrue(decision.act)
        self.assertTrue(decision.focus_first)

    def test_second_pause_frame_does_not_produce_a_second_escape(self):
        bench = self.bench(PAUSE, CursorState(True, (640, 360)))
        first = decide_pause_exit(bench.read(), QWERTY, now=bench.clock())
        self.assertTrue(first.act)
        state = after_input(first.state, first.expectation, ended_at=bench.clock() + 0.06)
        for _ in range(3):  # la pause est relue sur plusieurs trames : jamais un deuxième Échap
            report = bench.read()
            again = decide_pause_exit(report, QWERTY, state, now=bench.clock())
            self.assertFalse(again.act)
            self.assertEqual(again.reason, "already_attempted")
            self.assertIsNone(again.plan)
            state = again.state
            self.assertIsNotNone(state.pause)

    def test_a_new_appearance_after_the_game_view_allows_a_new_attempt(self):
        bench = self.bench(PAUSE, CursorState(True, (640, 360)))
        first = decide_pause_exit(bench.read(), QWERTY, now=bench.clock())
        state = after_input(first.state, first.expectation, ended_at=bench.clock() + 0.06)
        world = bench.read(WORLD, HIDDEN)
        self.assertIsNone(observe_state(state, world).pause)
        self.assertEqual(decide_pause_exit(world, QWERTY, state, now=bench.clock()).reason, "interface_not_pause")
        report = bench.read(PAUSE, CursorState(True, (640, 360)))
        second = decide_pause_exit(report, QWERTY, observe_state(state, world), now=bench.clock())
        self.assertTrue(second.act)

    def test_an_unreadable_frame_keeps_the_attempt_blocked(self):
        bench = self.bench(PAUSE, CursorState(True, (640, 360)))
        first = decide_pause_exit(bench.read(), QWERTY, now=bench.clock())
        state = after_input(first.state, first.expectation, ended_at=bench.clock())
        dark = bench.read(fx.black_frame(), CursorState(True, (640, 360)))
        self.assertIsNotNone(observe_state(state, dark).pause)

    def test_only_a_certain_pause_screen_gets_a_key(self):
        cases = {
            "world": (WORLD, HIDDEN, "interface_not_pause"),
            "chest": (CHEST, OVER_SLOT, "interface_not_pause"),
            "death": (fx.menu_scene(fx.death_frame(), SPEC), CursorState(True, (640, 360)), "interface_not_pause"),
            "unknown": (fx.black_frame(), CursorState(True, (640, 360)), "interface_uncertain"),
        }
        for name, (fixture, cursor, reason) in cases.items():
            bench = self.bench(fixture, cursor)
            decision = decide_pause_exit(bench.read(), QWERTY, now=bench.clock())
            self.assertFalse(decision.act, name)
            self.assertIsNone(decision.plan, name)
            if name != "death":
                self.assertEqual(decision.reason, reason, name)

    def test_blocking_context_refuses_without_a_key(self):
        bench = self.bench(PAUSE, CursorState(True, (640, 360)))
        report = bench.read()
        now = bench.clock()
        truncated = fx.options_profile("options_truncated.txt")
        self.assertEqual(decide_pause_exit(report, truncated, now=now).reason, "profile_blocking")
        self.assertEqual(decide_pause_exit(report, QWERTY, now=now + MAX_AGE + 1).reason, "stale")
        broken = dataclasses.replace(report, observation=dataclasses.replace(
            report.observation, problems=(Problem("inconsistent", "frames", "test"),)))
        self.assertEqual(decide_pause_exit(broken, QWERTY, now=now).reason, "observation_blocked")
        minimized = bench.read(win=fx.window(1280, 720, minimized=True))
        self.assertEqual(decide_pause_exit(minimized, QWERTY, now=bench.clock()).reason, "window_minimized")
        self.assertEqual(decide_pause_exit(None, QWERTY, now=now).reason, "invalid")
        self.assertEqual(decide_pause_exit(report, QWERTY, now=float("nan")).reason, "invalid")

    def test_fixed_key_unknown_refuses_the_decision(self):
        bench = self.bench(PAUSE, CursorState(True, (640, 360)))
        decision = decide_pause_exit(bench.read(), QWERTY, now=bench.clock(),
                                     fixed=FixedKeys(escape="key.keyboard.unknown"))
        self.assertFalse(decision.act)
        self.assertEqual(decision.reason, "unknown_binding")

    def prove(self, after_scene, after_cursor=HIDDEN, **read):
        bench = self.bench(PAUSE, CursorState(True, (640, 360)))
        decision = decide_pause_exit(bench.read(), QWERTY, now=bench.clock())
        state = after_input(decision.state, decision.expectation, ended_at=bench.clock() + 0.06)
        bench.clock.advance(0.06)
        return decision.expectation, state, bench, verify_pause_exit(
            state.pause, bench.read(after_scene, after_cursor, **read))

    def test_expected_when_the_game_view_returns(self):
        _, state, bench, check = self.prove(WORLD)
        self.assertEqual((check.effect, check.code, check.next), (Effect.EXPECTED, "world_view", Next.CONTINUE))
        self.assertNotIn("curseur encore visible", check.detail)
        report = bench.read(WORLD, HIDDEN)
        shown = dataclasses.replace(report, cursor=CursorState(True, (5, 5)))
        visible = verify_pause_exit(state.pause, shown)
        self.assertEqual(visible.effect, Effect.EXPECTED)  # preuve du curseur [à qualifier] : simple indication
        self.assertIn("curseur encore visible", visible.detail)

    def test_absent_when_the_pause_persists_and_never_resend(self):
        _, _, _, check = self.prove(PAUSE, CursorState(True, (640, 360)))
        self.assertEqual((check.effect, check.code, check.next), (Effect.ABSENT, "pause_persists", Next.REREAD))

    def test_ambiguous_when_something_else_appears(self):
        _, _, _, other = self.prove(CHEST, OVER_SLOT)
        self.assertEqual((other.effect, other.next), (Effect.AMBIGUOUS, Next.SUSPEND))
        _, _, _, dark = self.prove(fx.black_frame(), CursorState(True, (640, 360)))
        self.assertEqual((dark.effect, dark.code, dark.next), (Effect.AMBIGUOUS, "interface_uncertain", Next.REREAD))

    def test_ambiguous_without_a_distinct_observation(self):
        bench = self.bench(PAUSE, CursorState(True, (640, 360)))
        report = bench.read()
        decision = decide_pause_exit(report, QWERTY, now=bench.clock())
        same = verify_pause_exit(decision.expectation, report)  # la lecture qui a motivé l'entrée
        self.assertEqual((same.effect, same.code), (Effect.AMBIGUOUS, "not_distinct"))
        # La lecture est plus récente que la décision, mais antérieure à la fin de l'entrée : pas une preuve.
        state = after_input(decision.state, decision.expectation, ended_at=bench.clock() + 5.0)
        early = verify_pause_exit(state.pause, bench.read(WORLD, HIDDEN))
        self.assertEqual((early.effect, early.code), (Effect.AMBIGUOUS, "not_distinct"))
        bad = verify_pause_exit("preuve", report)
        self.assertEqual(bad.effect, Effect.AMBIGUOUS)

    def test_unreadable_reading_is_ambiguous(self):
        expectation, state, bench, _ = self.prove(WORLD)
        report = bench.read(WORLD, HIDDEN)
        broken = dataclasses.replace(report, observation=dataclasses.replace(
            report.observation, problems=(Problem("stale", "captured_at", "test"),)))
        check = verify_pause_exit(state.pause, broken)
        self.assertEqual((check.effect, check.code, check.next), (Effect.AMBIGUOUS, "unreadable", Next.REREAD))
        minimized = verify_pause_exit(state.pause, bench.read(win=fx.window(1280, 720, minimized=True)))
        self.assertEqual(minimized.code, "window_minimized")

    def test_no_check_ever_allows_an_automatic_resend(self):
        self.assertEqual({n.value for n in Next}, {"continue", "reread", "suspend"})


class TestF3Open(Bench):
    def test_closed_f3_in_the_game_view_gives_one_key_and_its_proof(self):
        bench = self.bench(NO_F3)
        report = bench.read()
        decision = decide_f3_open(report, QWERTY, now=bench.clock())
        self.assertTrue(decision.act)
        self.assertEqual(decision.plan, plan_for("f3_open"))
        self.assertEqual(decision.expectation.action, "f3_open")
        self.assertEqual(decision.expectation.after_seq, report.observation.seq)
        self.assertEqual(report.f3.state, F3State.CLOSED)

    def test_blank_or_uniform_frames_never_get_the_f3_key(self):
        for name, fixture in (("black", fx.black_frame()), ("grey", fx.uniform_frame()), ("no_hud", fx.no_hud_frame())):
            bench = self.bench(fixture)
            report = bench.read()
            self.assertIsNot(report.f3.state, F3State.CLOSED, name)
            decision = decide_f3_open(report, QWERTY, now=bench.clock())
            self.assertFalse(decision.act, name)
            self.assertIsNone(decision.plan, name)

    def test_never_pressed_when_f3_is_open_or_the_state_is_uncertain(self):
        bench = self.bench(WORLD)
        report = bench.read()
        self.assertEqual(decide_f3_open(report, QWERTY, now=bench.clock()).reason, "already_open")
        unsure = dataclasses.replace(report, f3=dataclasses.replace(report.f3, state=F3State.UNKNOWN))
        self.assertEqual(decide_f3_open(unsure, QWERTY, now=bench.clock()).reason, "state_uncertain")
        reduced = dataclasses.replace(report, f3=dataclasses.replace(report.f3, state=F3State.REDUCED))
        self.assertEqual(decide_f3_open(reduced, QWERTY, now=bench.clock()).reason, "reduced_debug_info")

    def test_only_in_the_game_view(self):
        bench = self.bench(CHEST, OVER_SLOT)
        decision = decide_f3_open(bench.read(), QWERTY, now=bench.clock())
        self.assertFalse(decision.act)
        bench = self.bench(PAUSE, CursorState(True, (640, 360)))
        self.assertFalse(decide_f3_open(bench.read(), QWERTY, now=bench.clock()).act)

    def test_blocking_context_refuses_the_key(self):
        bench = self.bench(NO_F3)
        report = bench.read()
        now = bench.clock()
        reduced = fx.options_profile("options_default_qwerty.txt", text=_replace_option(
            "options_default_qwerty.txt", reducedDebugInfo="true"))
        self.assertEqual(decide_f3_open(report, reduced, now=now).reason, "reduced_debug_info")
        self.assertEqual(decide_f3_open(report, fx.options_profile("options_truncated.txt"), now=now).reason,
                         "profile_blocking")
        self.assertEqual(decide_f3_open(report, QWERTY, now=now + MAX_AGE + 1).reason, "stale")
        self.assertEqual(decide_f3_open(report, QWERTY, now=now, fixed=FixedKeys(debug="key.keyboard.unknown")).reason,
                         "unknown_key")
        minimized = bench.read(win=fx.window(1280, 720, minimized=True))
        self.assertEqual(decide_f3_open(minimized, QWERTY, now=bench.clock()).reason, "window_minimized")

    def test_f3_is_never_toggled_twice(self):
        bench = self.bench(NO_F3)
        first = decide_f3_open(bench.read(), QWERTY, now=bench.clock())
        self.assertTrue(first.act)
        state = after_input(first.state, first.expectation, ended_at=bench.clock() + 0.06)
        for _ in range(3):  # F3 est encore lu fermé (latence) : aucune seconde touche
            again = decide_f3_open(bench.read(), QWERTY, state, now=bench.clock())
            self.assertFalse(again.act)
            self.assertEqual(again.reason, "already_attempted")
            self.assertIsNone(again.plan)
            state = again.state
        # Une fois F3 lu ouvert, il le reste : aucune touche ne le referme.
        opened = bench.read(WORLD)
        self.assertEqual(decide_f3_open(opened, QWERTY, state, now=bench.clock()).reason, "already_open")
        self.assertIsNone(observe_state(state, opened).f3)

    def test_verification_expected_absent_ambiguous(self):
        bench = self.bench(NO_F3)
        decision = decide_f3_open(bench.read(), QWERTY, now=bench.clock())
        state = after_input(decision.state, decision.expectation, ended_at=bench.clock() + 0.06)
        bench.clock.advance(0.06)
        opened = verify_f3_open(state.f3, bench.read(WORLD))
        self.assertEqual((opened.effect, opened.code, opened.next), (Effect.EXPECTED, "f3_open", Next.CONTINUE))
        late = verify_f3_open(state.f3, bench.read(NO_F3))
        self.assertEqual((late.effect, late.code, late.next), (Effect.ABSENT, "f3_still_closed", Next.REREAD))
        report = bench.read(WORLD)
        unsure = verify_f3_open(state.f3, dataclasses.replace(
            report, f3=dataclasses.replace(report.f3, state=F3State.UNKNOWN)))
        self.assertEqual((unsure.effect, unsure.code), (Effect.AMBIGUOUS, "f3_state_uncertain"))
        paused = verify_f3_open(state.f3, bench.read(PAUSE, CursorState(True, (640, 360))))
        self.assertEqual((paused.effect, paused.code), (Effect.AMBIGUOUS, "interface_changed"))
        same = verify_f3_open(decision.expectation, bench.read(WORLD, advance=-0.19))
        self.assertEqual(same.effect, Effect.AMBIGUOUS)

    def test_not_distinct_reading_is_no_proof(self):
        bench = self.bench(NO_F3)
        report = bench.read()
        decision = decide_f3_open(report, QWERTY, now=bench.clock())
        check = verify_f3_open(decision.expectation, report)
        self.assertEqual((check.effect, check.code, check.next), (Effect.AMBIGUOUS, "not_distinct", Next.REREAD))


def _replace_option(name, **replacements):
    text = (Path(__file__).resolve().parent / "data" / name).read_bytes().decode("utf-8")
    lines = []
    for line in text.split("\n"):
        key = line.partition(":")[0].rstrip("\r")
        lines.append(f"{key}:{replacements[key]}" if key in replacements else line)
    return "\n".join(lines)


class TestPark(Bench):
    def covered(self):
        bench = self.bench(CHEST, OVER_SLOT)
        report = bench.read()
        self.assertTrue(report.needs_parking)
        return bench, report

    def test_cursor_over_cells_gives_one_move_to_the_parking_point(self):
        bench, report = self.covered()
        decision = decide_park(report, QWERTY, POLICY, now=bench.clock())
        self.assertTrue(decision.act)
        self.assertEqual(decision.plan.steps[0].point, tuple(report.parking_point))
        self.assertEqual([s.kind for s in decision.plan.steps], [StepKind.MOVE_TO])
        self.assertEqual(decision.plan.holds, frozenset())  # jamais de touche ni de clic implicite
        self.assertEqual(decision.expectation.fingerprint, report.observation.menu.fingerprint)
        self.assertEqual(decision.expectation.before_xy, tuple(OVER_SLOT.client_xy))

    def test_refusals(self):
        bench, report = self.covered()
        now = bench.clock()
        self.assertEqual(decide_park(report, QWERTY, POLICY, now=now, during_click=True).reason, "during_click")
        self.assertEqual(decide_park(report, QWERTY, "politique", now=now).reason, "invalid")
        self.assertEqual(decide_park(report, fx.options_profile("options_truncated.txt"), POLICY,
                                     now=now).reason, "profile_blocking")
        parked = bench.read(cursor=CursorState(True, tuple(report.parking_point)))
        self.assertFalse(parked.needs_parking)
        self.assertEqual(decide_park(parked, QWERTY, POLICY, now=bench.clock()).reason, "not_needed")
        world = fx.ReportBench(WORLD, QWERTY, HIDDEN)
        self.assertEqual(decide_park(world.read(), QWERTY, POLICY, now=world.clock()).reason, "interface_not_menu")
        shop = fx.ReportBench(fx.menu_scene(fx.menu_frame("chest27", title="Shop"), SPEC), QWERTY, OVER_SLOT)
        self.assertFalse(decide_park(shop.read(), QWERTY, POLICY, now=shop.clock()).act)  # menu de plugin inconnu

    def test_parking_point_outside_the_window_is_refused(self):
        bench, report = self.covered()
        broken = dataclasses.replace(report, parking_point=(5000, 10))
        decision = decide_park(broken, QWERTY, POLICY, now=bench.clock())
        self.assertEqual((decision.act, decision.reason), (False, "point_outside"))
        unknown = dataclasses.replace(report, parking_point=None)
        self.assertEqual(decide_park(unknown, QWERTY, POLICY, now=bench.clock()).reason, "not_needed")

    def parked(self, cursor, scene=CHEST, **read):
        bench, report = self.covered()
        decision = decide_park(report, QWERTY, POLICY, now=bench.clock())
        bench.clock.advance(0.06)
        return decision, verify_parked(decision.expectation, bench.read(scene, cursor, **read)), bench

    def test_expected_when_the_cells_are_readable_and_the_cursor_is_on_the_point(self):
        bench, report = self.covered()
        decision = decide_park(report, QWERTY, POLICY, now=bench.clock())
        bench.clock.advance(0.06)
        check = verify_parked(decision.expectation, bench.read(cursor=CursorState(True, tuple(report.parking_point))))
        self.assertEqual((check.effect, check.code, check.next), (Effect.EXPECTED, "parked", Next.CONTINUE))
        near = verify_parked(decision.expectation, bench.read(cursor=CursorState(True, (
            report.parking_point[0] + 2, report.parking_point[1] - 2))))
        self.assertEqual(near.effect, Effect.EXPECTED)

    def test_absent_when_the_cursor_did_not_move(self):
        _, check, _ = self.parked(OVER_SLOT)
        self.assertEqual((check.effect, check.code, check.next), (Effect.ABSENT, "cursor_unmoved", Next.REREAD))

    def test_ambiguous_cases_ask_to_reread(self):
        elsewhere = CursorState(True, (OVER_SLOT.client_xy[0] + 200, OVER_SLOT.client_xy[1] + 200))
        for name, (cursor, scene, code) in {
            "elsewhere": (elsewhere, CHEST, "cursor_elsewhere"),
            "hidden": (HIDDEN, CHEST, "cursor_unreadable"),
            "menu_closed": (HIDDEN, WORLD, "menu_changed"),
        }.items():
            _, check, _ = self.parked(cursor, scene)
            self.assertEqual((check.effect, check.code, check.next), (Effect.AMBIGUOUS, code, Next.REREAD), name)

    def test_not_distinct_and_unreadable_are_ambiguous(self):
        bench, report = self.covered()
        decision = decide_park(report, QWERTY, POLICY, now=bench.clock())
        self.assertEqual(verify_parked(decision.expectation, report).code, "not_distinct")
        later = bench.read(cursor=CursorState(True, tuple(report.parking_point)))
        broken = dataclasses.replace(later, observation=dataclasses.replace(
            later.observation, problems=(Problem("inconsistent", "frames", "test"),)))
        self.assertEqual(verify_parked(decision.expectation, broken).code, "unreadable")


class TestReconcile(unittest.TestCase):
    EXPECTED = EffectCheck(Effect.EXPECTED, "ok", "attendu", Next.CONTINUE)
    ABSENT = EffectCheck(Effect.ABSENT, "absent", "absent", Next.REREAD)
    AMBIGUOUS = EffectCheck(Effect.AMBIGUOUS, "flou", "ambigu", Next.REREAD)

    def test_no_reading_means_reread(self):
        check = reconcile(())
        self.assertEqual((check.effect, check.next), (Effect.AMBIGUOUS, Next.REREAD))

    def test_late_effect_is_expected(self):
        self.assertEqual(reconcile([self.ABSENT, self.EXPECTED]).effect, Effect.EXPECTED)
        self.assertEqual(reconcile([self.ABSENT, self.ABSENT, self.EXPECTED]).effect, Effect.EXPECTED)
        self.assertEqual(reconcile([self.AMBIGUOUS, self.EXPECTED]).effect, Effect.EXPECTED)

    def test_diverging_readings_suspend(self):
        for checks in ([self.EXPECTED, self.ABSENT], [self.EXPECTED, self.AMBIGUOUS],
                       [self.EXPECTED, self.ABSENT, self.EXPECTED]):
            check = reconcile(checks)
            self.assertEqual((check.effect, check.next), (Effect.AMBIGUOUS, Next.SUSPEND), checks)

    def test_single_absence_rereads_and_two_absences_are_final_without_resend(self):
        self.assertEqual(reconcile([self.ABSENT]).next, Next.REREAD)
        final = reconcile([self.ABSENT, self.ABSENT])
        self.assertEqual((final.effect, final.next), (Effect.ABSENT, Next.SUSPEND))

    def test_repeated_ambiguity_suspends(self):
        self.assertEqual(reconcile([self.AMBIGUOUS]).next, Next.REREAD)
        self.assertEqual(reconcile([self.AMBIGUOUS, self.AMBIGUOUS]).next, Next.SUSPEND)

    def test_effect_check_rejects_invalid_values(self):
        refused(self, "invalid_check", EffectCheck, "expected", "c", "d", Next.CONTINUE)
        refused(self, "invalid_check", EffectCheck, Effect.EXPECTED, "", "d", Next.CONTINUE)

    def test_state_and_expectation_are_immutable(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            MaintenanceState().pause = Expectation("pause_exit", 1, 1.0)
        refused(self, "invalid_check", after_input, MaintenanceState(), "preuve", ended_at=1.0)
        refused(self, "invalid_check", after_input, MaintenanceState(), Expectation("pause_exit", 1, 1.0),
                ended_at=float("nan"))

    def test_after_input_only_moves_the_barrier_forward(self):
        expectation = Expectation("f3_open", 1, 10.0)
        self.assertEqual(after_input(MaintenanceState(), expectation, ended_at=9.0).f3.not_before, 10.0)
        self.assertEqual(after_input(MaintenanceState(), expectation, ended_at=11.0, settle=0.5).f3.not_before, 11.5)
        self.assertEqual(after_input(MaintenanceState(), Expectation("park", 1, 1.0), ended_at=2.0),
                         MaintenanceState())

    def test_interface_enum_is_the_one_of_the_observation_contract(self):
        self.assertEqual(Interface.PAUSE.value, "pause")
        self.assertEqual(EXTENDED_FLAG, 0xE000)


COBBLE, COAL = ("minecraft:cobblestone", 64), ("minecraft:coal", 3)


def slots_with(**changes):
    """Les cases du coffre fictif par défaut (cobblestone 64 en 1, lingots en 27, torche en 54), modifiées."""
    slots = [None] * 63
    slots[1], slots[27], slots[54] = COBBLE, ("minecraft:iron_ingot", 12), ("minecraft:torch", 1)
    for key, value in changes.items():
        slots[int(key.removeprefix("s"))] = value
    return slots


def chest_scene(slots=None, carried=None):
    """Coffre curseur garé ; ``carried`` : pile dessinée au point de stationnement."""
    park = CHEST.truth["park"]
    options = {} if carried is None else {"carried": carried, "cursor": park}
    return fx.menu_scene(fx.menu_frame("chest27", slots=slots, **options), SPEC), CursorState(True, park)


class TestStackProof(Bench):
    """Prise et pose d'une pile : préconditions, preuve par une lecture distincte, aucune issue ne renvoie un clic."""

    def before(self, slots=None, carried=None):
        scene, cursor = chest_scene(slots, carried)
        bench = self.bench(scene, cursor)
        return bench, bench.read()

    def armed(self, bench, read, name, index, **kwargs):
        prepared = prepare_stack(name, read, index, **kwargs)
        return arm_stack(prepared, Expectation(name, read.observation.seq, bench.clock()))

    def after(self, bench, slots=None, carried=None, cursor=None):
        scene, parked = chest_scene(slots, carried)
        return bench.read(scene, cursor or parked)

    # -- préconditions -----------------------------------------------------------------------------------

    def test_a_pickup_needs_an_occupied_source_and_an_empty_cursor(self):
        bench, read = self.before()
        prepared = prepare_stack("pickup_stack", read, 1)
        self.assertIsInstance(prepared, StackExpectation)
        self.assertEqual((prepared.slot, prepared.item, prepared.count), (1, "minecraft:cobblestone", 64))
        self.assertEqual(prepared.before[1], COBBLE)
        refused(self, "stack_precondition", prepare_stack, "pickup_stack", read, 2)  # case vide
        refused(self, "stack_precondition", prepare_stack, "pickup_stack", read, 99)  # hors du menu
        refused(self, "stack_precondition", prepare_stack, "transfer_exact", read, 1)
        carrying = self.before(slots_with(s1=None), COBBLE)[1]
        refused(self, "stack_precondition", prepare_stack, "pickup_stack", carrying, 27)  # curseur non vide

    def test_a_placement_needs_a_carried_quantity_and_an_empty_destination(self):
        bench, read = self.before(slots_with(s1=None), COBBLE)
        anonymous = prepare_stack("place_stack", read, 5)
        self.assertEqual((anonymous.item, anonymous.count), (None, 64))
        self.assertIs(anonymous.visual_before, read)
        held = dataclasses.replace(read.interface.held, count=read.interface.held.item)  # quantité non lue
        unknown = dataclasses.replace(read, interface=dataclasses.replace(read.interface, held=held))
        refused(self, "stack_precondition", prepare_stack, "place_stack", unknown, 5)
        masked = dataclasses.replace(read.observation.world, position=held.count)
        unknown = dataclasses.replace(read, observation=dataclasses.replace(read.observation, world=masked))
        refused(self, "stack_precondition", prepare_stack, "place_stack", unknown, 5)
        prepared = prepare_stack("place_stack", read, 5, fallback=COBBLE)
        self.assertEqual((prepared.item, prepared.count), COBBLE)
        explicit = prepare_stack("place_stack", read, 5, carried=("minecraft:coal", 64))
        self.assertEqual(explicit.item, "minecraft:coal")
        refused(self, "stack_precondition", prepare_stack, "place_stack", read, 27, fallback=COBBLE)  # occupée
        refused(self, "stack_precondition", prepare_stack, "place_stack", read, 5, fallback=("minecraft:coal", 0))
        empty = self.before()[1]
        refused(self, "stack_precondition", prepare_stack, "place_stack", empty, 5, fallback=COBBLE)  # curseur vide

    def test_an_unreadable_or_absent_menu_gives_no_precondition(self):
        bench = self.bench(WORLD, HIDDEN)
        refused(self, "stack_precondition", prepare_stack, "pickup_stack", bench.read(), 1)

    # -- prise ---------------------------------------------------------------------------------------------

    def test_pickup_is_proven_by_an_empty_source_a_carried_stack_and_unchanged_others(self):
        bench, read = self.before()
        expectation = self.armed(bench, read, "pickup_stack", 1)
        check = verify_pickup(expectation, self.after(bench, slots_with(s1=None), COBBLE))
        self.assertEqual((check.effect, check.code, check.next), (Effect.EXPECTED, "pickup_done", Next.CONTINUE))

    def test_pickup_that_changed_nothing_is_absent_and_never_resent(self):
        bench, read = self.before()
        expectation = self.armed(bench, read, "pickup_stack", 1)
        check = verify_pickup(expectation, self.after(bench))
        self.assertEqual((check.effect, check.code, check.next), (Effect.ABSENT, "pickup_absent", Next.REREAD))
        again = verify_pickup(expectation, self.after(bench))
        self.assertEqual(reconcile([check, again]).next, Next.SUSPEND)
        self.assertEqual(reconcile([check, again]).effect, Effect.ABSENT)

    def test_pickup_with_another_state_suspends(self):
        bench, read = self.before()
        expectation = self.armed(bench, read, "pickup_stack", 1)
        swapped = verify_pickup(expectation, self.after(bench, slots_with(s1=COAL), COBBLE))
        self.assertEqual((swapped.effect, swapped.code, swapped.next), (Effect.AMBIGUOUS, "other_state", Next.SUSPEND))
        stranger = verify_pickup(expectation, self.after(bench, slots_with(s1=None, s27=None), COBBLE))
        self.assertEqual(stranger.code, "other_state")  # une autre case a changé : ce n'est pas notre effet

    def test_a_carried_quantity_that_differs_from_the_stack_taken_suspends(self):
        bench, read = self.before()
        expectation = self.armed(bench, read, "pickup_stack", 1)
        check = verify_pickup(expectation, self.after(bench, slots_with(s1=None), ("minecraft:cobblestone", 10)))
        self.assertEqual((check.code, check.next), ("carried_mismatch", Next.SUSPEND))

    def test_a_reading_that_is_not_distinct_or_not_parked_proves_nothing(self):
        bench, read = self.before()
        expectation = self.armed(bench, read, "pickup_stack", 1)
        stale = dataclasses.replace(expectation, not_before=bench.clock() + 100.0)
        check = verify_pickup(stale, self.after(bench, slots_with(s1=None), COBBLE))
        self.assertEqual((check.effect, check.code, check.next), (Effect.AMBIGUOUS, "not_distinct", Next.REREAD))
        covered = self.after(bench, slots_with(s1=None), COBBLE, cursor=OVER_SLOT)
        self.assertTrue(covered.needs_parking)
        check = verify_pickup(expectation, covered)
        self.assertEqual((check.code, check.next), ("not_parked", Next.REREAD))

    def test_a_menu_that_closed_after_the_click_suspends(self):
        bench, read = self.before()
        expectation = self.armed(bench, read, "pickup_stack", 1)
        check = verify_pickup(expectation, bench.read(WORLD, HIDDEN))
        self.assertEqual((check.effect, check.code, check.next), (Effect.AMBIGUOUS, "menu_changed", Next.SUSPEND))

    def test_a_proof_of_the_other_action_or_a_foreign_object_is_invalid(self):
        bench, read = self.before()
        expectation = self.armed(bench, read, "pickup_stack", 1)
        after = self.after(bench, slots_with(s1=None), COBBLE)
        self.assertEqual(verify_place(expectation, after).code, "invalid")
        self.assertEqual(verify_pickup(Expectation("pickup_stack", 0, 0.0), after).code, "invalid")
        refused(self, "invalid_check", arm_stack, "preuve", expectation)

    def test_a_late_proof_is_the_expected_effect_after_an_absent_reading(self):
        bench, read = self.before()
        expectation = self.armed(bench, read, "pickup_stack", 1)
        early = verify_pickup(expectation, self.after(bench))
        late = verify_pickup(expectation, self.after(bench, slots_with(s1=None), COBBLE))
        self.assertEqual(reconcile([early, late]).effect, Effect.EXPECTED)

    # -- pose ----------------------------------------------------------------------------------------------

    def test_a_placement_is_proven_by_the_destination_an_empty_cursor_and_unchanged_others(self):
        bench, read = self.before(slots_with(s1=None), COBBLE)
        expectation = self.armed(bench, read, "place_stack", 5, fallback=COBBLE)
        done = verify_place(expectation, self.after(bench, slots_with(s1=None, s5=COBBLE)))
        self.assertEqual((done.effect, done.code, done.next), (Effect.EXPECTED, "place_done", Next.CONTINUE))
        absent = verify_place(expectation, self.after(bench, slots_with(s1=None), COBBLE))
        self.assertEqual((absent.effect, absent.code), (Effect.ABSENT, "place_absent"))
        other = verify_place(expectation, self.after(bench, slots_with(s1=None, s5=COAL)))
        self.assertEqual((other.code, other.next), ("other_state", Next.SUSPEND))
        wrong = verify_place(expectation, self.after(bench, slots_with(s1=None, s5=("minecraft:cobblestone", 63))))
        self.assertEqual(wrong.code, "other_state")  # la mauvaise quantité n'est pas la pile posée

    def test_the_slots_hidden_by_the_parked_stack_are_a_bounded_residual(self):
        bench, read = self.before(slots_with(s1=None), COBBLE)
        self.assertTrue(any(content is False for content in prepare_stack(
            "place_stack", read, 5, fallback=COBBLE).before))  # la pile stationnée recouvre le cadre d'une case
        expectation = self.armed(bench, read, "place_stack", 5, fallback=COBBLE)
        done = verify_place(expectation, self.after(bench, slots_with(s1=None, s5=COBBLE)))
        self.assertEqual(done.effect, Effect.EXPECTED)
        self.assertIn("non lue", done.detail)


class AnimatedIcons:
    """Lecteur d'icônes de test : la case ``index`` (centre ``center``) est lue comme une pile à reflet animé (inconnue,
    jamais identifiée, preuve ``animated:<signature>``) tant que ``animated`` est vrai ; les autres cases gardent la
    lecture du lecteur d'empreintes fictif."""

    def __init__(self, base, center, scale):
        self.base, self.center, self.scale = base, center, scale
        self.animated, self.signature = True, "0123456789ab"
        self.candidates, self.confirm = ("minecraft:golden_apple",), True  # gabarit des piles identifiées confirmé
        self.geometry = base.geometry
        self.calibration = getattr(base, "calibration", None)

    def fingerprint(self, frame, rect):
        return self.base.fingerprint(frame, rect)

    def with_calibration(self, calibration):
        return self

    def identify(self, frame, rect, *, captured_at):
        if self.animated and (rect.x + rect.width // 2, rect.y + rect.height // 2) == self.center:
            return Field.unknown(Quality.UNREADABLE, captured_at, f"animated:{self.signature} reflet probable",
                                    candidates=self.candidates)
        field = self.base.identify(frame, rect, captured_at=captured_at)
        if self.confirm and field.ok and field.value is not None:  # gabarit concordant : confirmé (ID3)
            field = dataclasses.replace(field, candidates=(field.value,))
        return field


class TestAnimatedStackProof(Bench):
    """Pile à reflet animé : sa vignette change à chaque lecture, sa silhouette non. Elle est comparée par quantité,
    silhouette et état animé ; elle n'est jamais source d'un transfert. Résultats en simulation."""

    ANIMATED = 40
    PILE = ("minecraft:coal", 5)

    def scene(self, slots, wiggle=0):
        fixture = fx.menu_frame("chest27", slots=slots)
        if wiggle:  # le reflet : un pixel du coin de l'icône change de teinte, donc la vignette
            cx, cy = fixture.truth["centers"][self.ANIMATED]
            canvas = fx.Canvas(fixture.frame.width, fixture.frame.height)
            canvas.pixels = bytearray(fixture.frame.rgb)
            canvas.rect(cx - 7 * fixture.scale, cy - 7 * fixture.scale, 2, 2, (100 + wiggle, 40, 160))
            fixture = dataclasses.replace(fixture, frame=canvas.freeze())
        return fx.menu_scene(fixture, SPEC), CursorState(True, CHEST.truth["park"])

    def setUp(self):
        scene, cursor = self.scene(slots_with(s40=self.PILE))
        self.bench_ = self.bench(scene, cursor)
        base = self.bench_.adapter.config.icons
        centers = scene.truth["centers"][self.ANIMATED]
        self.icons = AnimatedIcons(base, tuple(centers), scene.scale)
        self.bench_.adapter.config = dataclasses.replace(self.bench_.adapter.config, icons=self.icons)

    def read(self, slots, wiggle=0):
        scene, cursor = self.scene(slots, wiggle)
        return self.bench_.read(scene, cursor)

    def armed(self, read, index):
        prepared = prepare_transfer(read, index)
        return arm_stack(prepared, Expectation("transfer_exact", read.observation.seq, self.bench_.clock()))

    def test_the_pile_is_read_as_animated_and_its_thumbnail_varies_while_the_content_is_stable(self):
        first, second = self.read(slots_with(s40=self.PILE)), self.read(slots_with(s40=self.PILE), wiggle=1)
        self.assertNotEqual(first.interface.thumbnails[self.ANIMATED], second.interface.thumbnails[self.ANIMATED])
        contents = [slot_contents(r.observation.menu, r.interface.thumbnails)[self.ANIMATED] for r in (first, second)]
        self.assertEqual(contents[0], contents[1])
        self.assertTrue(is_animated_content(contents[0]))
        self.assertEqual(contents[0][:2], (None, 5))

    def test_another_item_is_transferred_next_to_an_animated_pile_whose_thumbnail_changes(self):
        read = self.read(slots_with(s40=self.PILE))
        expectation = self.armed(read, 1)
        done = verify_transfer(expectation, self.read(slots_with(s1=None, s62=COBBLE, s40=self.PILE), wiggle=2))
        self.assertEqual((done.effect, done.code, done.next), (Effect.EXPECTED, "transfer_done", Next.CONTINUE))
        absent = verify_transfer(expectation, self.read(slots_with(s40=self.PILE), wiggle=3))
        self.assertEqual((absent.effect, absent.code), (Effect.ABSENT, "transfer_absent"))

    def test_any_other_change_of_the_animated_pile_is_a_contradiction(self):
        expectation = self.armed(self.read(slots_with(s40=self.PILE)), 1)
        for name, slots in (("quantité", {"s40": ("minecraft:coal", 4)}), ("disparition", {"s40": None})):
            with self.subTest(name):
                check = verify_transfer(expectation,
                                        self.read(slots_with(s1=None, s62=COBBLE, **slots), wiggle=2))
                self.assertEqual((check.effect, check.code, check.next), (Effect.AMBIGUOUS, "other_state",
                                                                          Next.SUSPEND))
        self.icons.signature = "ba9876543210"  # autre silhouette
        check = verify_transfer(expectation, self.read(slots_with(s1=None, s62=COBBLE, s40=self.PILE), wiggle=2))
        self.assertEqual((check.code, check.next), ("other_state", Next.SUSPEND))
        self.icons.signature = "0123456789ab"
        self.icons.animated = False  # passage animé -> non animé
        check = verify_transfer(expectation, self.read(slots_with(s1=None, s62=COBBLE, s40=self.PILE), wiggle=2))
        self.assertEqual((check.code, check.next), ("other_state", Next.SUSPEND))

    def test_an_arrival_in_the_animated_pile_is_never_a_proof(self):
        expectation = self.armed(self.read(slots_with(s40=self.PILE)), 1)
        merged = slots_with(s1=None, s40=("minecraft:cobblestone", 64))
        self.assertEqual(verify_transfer(expectation, self.read(merged, wiggle=2)).code, "other_state")

    def test_an_animated_pile_that_could_be_the_object_refuses_the_transfer_before_any_input(self):
        for candidates, confirm in ((("minecraft:cobblestone", "minecraft:golden_apple"), True),  # peut être l'objet
                                    (None, True),  # aucun avis des gabarits
                                    (("minecraft:golden_apple",), False)):  # exclue, source non prouvée
            with self.subTest(candidates=candidates, confirm=confirm):
                self.icons.candidates, self.icons.confirm = candidates, confirm
                refused(self, "item_unidentified", prepare_transfer, self.read(slots_with(s40=self.PILE)), 1)

    def test_an_animated_pile_beyond_the_absorbing_pile_is_never_reached(self):
        self.icons.candidates = None  # pourrait être l'objet, mais la pile entière est absorbée avant (ordre inversé)
        read = self.read(slots_with(s40=self.PILE, s45=("minecraft:cobblestone", 20)))
        prepared = prepare_transfer(read, 1, stack_limit=128)
        self.assertEqual((prepared.predicted, prepared.remainder), (((45, ("minecraft:cobblestone", 84)),), 0))
        refused(self, "item_unidentified", prepare_transfer, read, 1, stack_limit=64)  # 20 + 64 déborde vers la pile

    def test_an_animated_pile_is_never_a_source_and_refuses_before_any_input(self):
        read = self.read(slots_with(s40=self.PILE))
        refused(self, "stack_precondition", prepare_transfer, read, self.ANIMATED)
        refused(self, "stack_precondition", prepare_stack, "pickup_stack", read, self.ANIMATED)
        self.assertEqual(prepare_transfer(read, 1).targets, tuple(range(27, 63)))  # un autre objet reste transférable


class TestTransferProof(Bench):
    """Transfert Maj + clic d'une pile entière (E6.5) : préconditions sans entrée, preuve par une lecture garée
    distincte, aucune issue ne renvoie un clic. Résultats en simulation (trames fictives)."""

    def scene(self, slots=None, anonymous=False, carried=None):
        park = CHEST.truth["park"]
        options = {} if carried is None else {"carried": carried, "cursor": park}
        fixture = fx.menu_frame("chest27", slots=slots, matching_stack_sprites=anonymous, **options)
        return fx.menu_scene(fixture, SPEC), CursorState(True, park)

    def read(self, bench, slots=None, anonymous=False, carried=None, cursor=None):
        scene, parked = self.scene(slots, anonymous, carried)
        if anonymous:
            bench.adapter.config = dataclasses.replace(bench.adapter.config, icons=NullIconReader())
        return bench.read(scene, cursor or parked)

    def before(self, slots=None, anonymous=False, carried=None):
        scene, cursor = self.scene(slots, anonymous, carried)
        bench = self.bench(scene, cursor)
        return bench, self.read(bench, slots, anonymous, carried)

    def armed(self, bench, read, index, **options):
        prepared = prepare_transfer(read, index, **options)
        return arm_stack(prepared, Expectation("transfer_exact", read.observation.seq, bench.clock()))

    # -- préconditions (aucune entrée) ---------------------------------------------------------------------

    def test_the_whole_stack_is_prepared_with_the_other_inventory_as_destination(self):
        bench, read = self.before()
        prepared = prepare_transfer(read, 1)
        self.assertIsInstance(prepared, TransferExpectation)
        self.assertEqual((prepared.action, prepared.slot, prepared.item, prepared.count),
                         ("transfer_exact", 1, "minecraft:cobblestone", 64))
        self.assertEqual(prepared.targets, tuple(range(27, 63)))
        self.assertIsNone(prepared.visual_before)
        back = prepare_transfer(read, 27)
        self.assertEqual((back.targets, back.item, back.count), (tuple(range(27)), "minecraft:iron_ingot", 12))
        anonymous = prepare_transfer(self.before(anonymous=True)[1], 1)
        self.assertEqual((anonymous.item, anonymous.count), (None, 64))
        self.assertIsNotNone(anonymous.visual_before)
        armed = self.armed(bench, read, 1)
        self.assertIsInstance(armed, TransferExpectation)  # ``arm_stack`` conserve la preuve du transfert

    def test_an_empty_or_hidden_source_a_bad_index_or_no_menu_is_refused(self):
        bench, read = self.before()
        refused(self, "stack_precondition", prepare_transfer, read, 2)  # case source vide
        refused(self, "stack_precondition", prepare_transfer, read, 99)
        refused(self, "stack_precondition", prepare_transfer, read, "1")
        refused(self, "stack_precondition", prepare_transfer, self.bench(WORLD, HIDDEN).read(), 1)

    def test_a_carried_stack_refuses_the_transfer_before_any_input(self):
        bench, read = self.before(slots_with(s1=None, s2=COAL), carried=COBBLE)
        refused(self, "stack_precondition", prepare_transfer, read, 2)

    def test_a_full_destination_is_refused_before_any_input(self):
        full = slots_with(**{f"s{i}": ("minecraft:stick", 7) for i in range(27, 63)})
        bench, read = self.before(full)
        refused(self, "destination_full", prepare_transfer, read, 1)
        deposit = slots_with(**{f"s{i}": ("minecraft:stick", 7) for i in range(27)})
        bench, read = self.before(deposit)
        refused(self, "destination_full", prepare_transfer, read, 27)
        free = slots_with(**{f"s{i}": ("minecraft:stick", 7) for i in range(27) if i != 5})
        self.assertEqual(prepare_transfer(self.before(free)[1], 27).targets, tuple(range(27)))

    def test_an_anonymous_stack_needs_the_picture_of_the_parked_frame(self):
        bench, read = self.before(anonymous=True)
        blind = dataclasses.replace(read, reference=None)
        refused(self, "stack_precondition", prepare_transfer, blind, 1)

    # -- preuve : arrivée exacte --------------------------------------------------------------------------

    def test_an_exact_arrival_in_the_first_empty_slot_in_fill_order_is_the_expected_effect(self):
        bench, read = self.before()
        expectation = self.armed(bench, read, 1)
        self.assertEqual((expectation.predicted, expectation.remainder), (((62, COBBLE),), 0))  # ordre inversé
        done = verify_transfer(expectation, self.read(bench, slots_with(s1=None, s62=COBBLE)))
        self.assertEqual((done.effect, done.code, done.next), (Effect.EXPECTED, "transfer_done", Next.CONTINUE))
        for target in (28, 61, 40):  # une autre case vide que celle de Minecraft : l'arrivée contredit la prédiction
            check = verify_transfer(expectation, self.read(bench, slots_with(s1=None, **{f"s{target}": COBBLE})))
            self.assertEqual((check.effect, check.code, check.next), (Effect.AMBIGUOUS, "other_state", Next.SUSPEND),
                             target)

    def test_a_deposit_goes_the_other_way(self):
        bench, read = self.before()
        expectation = self.armed(bench, read, 27)
        done = verify_transfer(expectation, self.read(bench, slots_with(s27=None, s0=("minecraft:iron_ingot", 12))))
        self.assertEqual((done.effect, done.code), (Effect.EXPECTED, "transfer_done"))

    def test_the_whole_stack_merges_into_a_partial_identical_pile(self):
        start = slots_with(s1=("minecraft:cobblestone", 10), s30=("minecraft:cobblestone", 20))
        bench, read = self.before(start)
        expectation = self.armed(bench, read, 1, stack_limit=64)
        self.assertEqual((expectation.predicted, expectation.remainder), (((30, ("minecraft:cobblestone", 30)),), 0))
        done = verify_transfer(expectation, self.read(bench, slots_with(s1=None, s30=("minecraft:cobblestone", 30))))
        self.assertEqual((done.effect, done.code), (Effect.EXPECTED, "transfer_done"))
        self.assertIn("pile identique", done.detail)
        wrong = verify_transfer(expectation, self.read(bench, slots_with(s1=None, s30=("minecraft:cobblestone", 20),
                                                                         s62=("minecraft:cobblestone", 10))))
        self.assertEqual((wrong.code, wrong.next), ("other_state", Next.SUSPEND))  # somme exacte, autres cases
        less = verify_transfer(expectation, self.read(bench, slots_with(s1=None, s30=("minecraft:cobblestone", 29))))
        self.assertEqual(less.code, "transfer_mismatch")

    def test_a_merge_without_a_reliable_stack_size_is_proven_only_when_the_whole_stack_surely_fits(self):
        # sans taille maximale : une pile de 64 vue dans le menu minore la taille, 20 + 10 tient avec certitude
        fits = slots_with(s1=("minecraft:cobblestone", 10), s5=COBBLE, s30=("minecraft:cobblestone", 20))
        bench, read = self.before(fits)
        expectation = self.armed(bench, read, 1)
        self.assertEqual((expectation.predicted, expectation.limit), (((30, ("minecraft:cobblestone", 30)),), None))
        # 20 + 64 pourrait déborder : la répartition dépend de la taille maximale, inconnue : refus avant entrée
        overflow = slots_with(s30=("minecraft:cobblestone", 20))
        refused(self, "stack_precondition", prepare_transfer, self.before(overflow)[1], 1)
        refused(self, "stack_precondition", prepare_transfer, self.before(overflow)[1], 1, stack_limit=0)
        refused(self, "stack_precondition", prepare_transfer, self.before(overflow)[1], 1, stack_limit=32)
        refused(self, "stack_precondition", prepare_transfer, self.before(overflow)[1], 1, stack_limit="64")

    def test_the_stack_is_spread_over_identical_piles_then_the_first_empty_slot(self):
        start = slots_with(s30=("minecraft:cobblestone", 40), s31=("minecraft:cobblestone", 50))
        bench, read = self.before(start)
        expectation = self.armed(bench, read, 1, stack_limit=64)
        cobble = "minecraft:cobblestone"
        self.assertEqual((expectation.predicted, expectation.remainder),
                         (((30, (cobble, 64)), (31, (cobble, 64)), (62, (cobble, 26))), 0))  # 31 avant 30 : inversé
        expected = slots_with(s1=None, s30=(cobble, 64), s31=(cobble, 64), s62=(cobble, 26))
        done = verify_transfer(expectation, self.read(bench, expected))
        self.assertEqual((done.effect, done.code, done.next), (Effect.EXPECTED, "transfer_done", Next.CONTINUE))
        self.assertIn("case vide et pile identique", done.detail)
        # l'ancienne répartition (24 dans la première pile, 40 dans une case vide) n'est pas celle de Minecraft
        old = slots_with(s1=None, s30=(cobble, 64), s31=(cobble, 50), s32=(cobble, 40))
        self.assertEqual(verify_transfer(expectation, self.read(bench, old)).code, "other_state")
        wrong_order = slots_with(s1=None, s30=(cobble, 64), s31=(cobble, 64), s61=(cobble, 26))
        self.assertEqual(verify_transfer(expectation, self.read(bench, wrong_order)).code, "other_state")
        total = slots_with(s1=None, s30=(cobble, 64), s31=(cobble, 64), s62=(cobble, 25))
        self.assertEqual(verify_transfer(expectation, self.read(bench, total)).code, "transfer_mismatch")
        left = slots_with(s1=(cobble, 5), s30=(cobble, 64), s31=(cobble, 64), s62=(cobble, 21))
        self.assertEqual(verify_transfer(expectation, self.read(bench, left)).code, "transfer_partial")

    def test_a_qualified_table_value_drives_the_spread_and_an_unqualified_one_changes_nothing(self):
        from minecraftia import stack_sizes
        cobble = "minecraft:cobblestone"
        start = slots_with(s30=(cobble, 40), s31=(cobble, 50))
        bench, read = self.before(start)
        # non qualifiée, version non couverte, sans version : règle actuelle (refus, limite inconnue)
        for version in ("1.20.6", "1.19.4", None):
            refused(self, "stack_precondition", prepare_transfer, read, 1, version=version)
        with unittest.mock.patch.dict(stack_sizes.QUALIFIED["1.20.6"], {cobble: 64}):
            refused(self, "stack_precondition", prepare_transfer, read, 1, version="1.19.4")
            expectation = self.armed(bench, read, 1, version="1.20.6")
            self.assertEqual((expectation.limit, expectation.predicted, expectation.remainder),
                             (64, ((30, (cobble, 64)), (31, (cobble, 64)), (62, (cobble, 26))), 0))
            # une limite explicite l'emporte sur la table
            self.assertEqual(self.armed(bench, read, 1, stack_limit=128, version="1.20.6").limit, 128)
            # destination sans case vide : le reste demeure prédit dans la source
            full = {f"s{i}": ("minecraft:stick", 7) for i in range(27, 63)} | {"s30": (cobble, 40)}
            bench, read = self.before(slots_with(**full))
            expectation = self.armed(bench, read, 1, version="1.20.6")
            self.assertEqual((expectation.predicted, expectation.remainder), (((30, (cobble, 64)),), 40))
            # destination pleine de piles pleines : aucun clic
            packed = {f"s{i}": ("minecraft:stick", 7) for i in range(27, 63)} | {"s30": (cobble, 64)}
            refused(self, "destination_full", prepare_transfer, self.before(slots_with(**packed))[1], 1,
                    version="1.20.6")
            # valeur de la table inférieure à une pile lue : refus
            with unittest.mock.patch.dict(stack_sizes.QUALIFIED["1.20.6"], {cobble: 16}):
                with unittest.mock.patch.dict(stack_sizes._TABLES["1.20.6"], {cobble: 16}):
                    refused(self, "stack_precondition", prepare_transfer, read, 1, version="1.20.6")
        refused(self, "stack_precondition", prepare_transfer, read, 1, version="1.20.6")  # qualification retirée

    def test_learned_sizes_drive_the_spread_and_existing_transfers_are_unchanged_without_them(self):
        from minecraftia.stack_sizes import StackKnowledge
        cobble = "minecraft:cobblestone"
        start = slots_with(s30=(cobble, 40), s31=(cobble, 50))
        bench, read = self.before(start)
        refused(self, "stack_precondition", prepare_transfer, read, 1, version="1.20.6")  # sans connaissance : refus
        refused(self, "stack_precondition", prepare_transfer, read, 1, version="1.20.6", stacks=StackKnowledge())
        # un maximum prouvé en jeu sert de limite
        proven = StackKnowledge()
        proven.observe_change("1.20.6", [None] * 3, [(cobble, 64), (cobble, 3), None])
        expectation = self.armed(bench, read, 1, version="1.20.6", stacks=proven)
        self.assertEqual((expectation.limit, expectation.remainder), (64, 0))
        self.assertEqual(expectation.predicted, ((30, (cobble, 64)), (31, (cobble, 64)), (62, (cobble, 26))))
        # une borne basse apprise plus tôt dans la session étend ``seen`` : la pile entière tient avec certitude
        bench, read = self.before(slots_with(s30=(cobble, 10)))
        refused(self, "stack_precondition", prepare_transfer, read, 1, version="1.20.6")
        lower = StackKnowledge()
        lower.observe("1.20.6", [(cobble, 128)])
        expectation = self.armed(bench, read, 1, version="1.20.6", stacks=lower)
        self.assertEqual((expectation.limit, expectation.predicted), (None, ((30, (cobble, 74)),)))

    def test_a_destination_without_an_empty_slot_leaves_the_predicted_remainder_in_the_source(self):
        cobble = "minecraft:cobblestone"
        full = {f"s{i}": ("minecraft:stick", 7) for i in range(27, 63)} | {"s30": (cobble, 40)}
        bench, read = self.before(slots_with(**full))
        refused(self, "stack_precondition", prepare_transfer, read, 1)  # taille maximale inconnue : refus
        expectation = self.armed(bench, read, 1, stack_limit=64)
        self.assertEqual((expectation.predicted, expectation.remainder), (((30, (cobble, 64)),), 40))
        kept = slots_with(**full | {"s1": (cobble, 40), "s30": (cobble, 64)})
        done = verify_transfer(expectation, self.read(bench, kept))
        self.assertEqual((done.effect, done.code), (Effect.EXPECTED, "transfer_done"))
        self.assertIn("Source réduite à 40", done.detail)
        emptied = slots_with(**full | {"s1": None, "s30": (cobble, 64)})
        self.assertEqual(verify_transfer(expectation, self.read(bench, emptied)).code, "other_state")
        other = slots_with(**full | {"s1": (cobble, 30), "s30": (cobble, 64)})
        self.assertEqual(verify_transfer(expectation, self.read(bench, other)).code, "transfer_partial")
        # tout est plein : rien ne peut arriver
        packed = dict(full, s30=(cobble, 64))
        refused(self, "destination_full", prepare_transfer, self.before(slots_with(**packed))[1], 1, stack_limit=64)

    def test_an_unread_destination_slot_before_the_arrival_refuses_the_prediction(self):
        # une case vide lue existe, mais une case non lue la précède : elle pourrait être une pile identique
        bench, read = self.before()
        unread = list(slot_contents(read.observation.menu, read.interface.thumbnails))
        unread[62] = False
        with unittest.mock.patch.object(screen_actions, "slot_contents", return_value=tuple(unread)):
            refused(self, "stack_precondition", prepare_transfer, read, 1)

    def test_the_arrival_must_be_the_same_object(self):
        bench, read = self.before()
        expectation = self.armed(bench, read, 1)
        wrong = verify_transfer(expectation, self.read(bench, slots_with(s1=None, s40=COAL)))
        self.assertEqual((wrong.effect, wrong.code, wrong.next), (Effect.AMBIGUOUS, "other_state", Next.SUSPEND))
        short = verify_transfer(expectation, self.read(bench, slots_with(s1=None, s40=("minecraft:cobblestone", 63))))
        self.assertEqual((short.code, short.next), ("transfer_mismatch", Next.SUSPEND))

    def test_a_foreign_slot_that_changed_suspends(self):
        bench, read = self.before()
        expectation = self.armed(bench, read, 1)
        check = verify_transfer(expectation, self.read(bench, slots_with(s1=None, s40=COBBLE, s5=COAL)))
        self.assertEqual((check.effect, check.code, check.next), (Effect.AMBIGUOUS, "other_state", Next.SUSPEND))
        gone = verify_transfer(expectation, self.read(bench, slots_with(s1=None, s40=COBBLE, s27=None)))
        self.assertEqual(gone.code, "other_state")  # une pile du joueur a disparu : ce n'est pas notre effet

    # -- preuve : partiel, absent, curseur --------------------------------------------------------------------

    def test_a_partial_transfer_suspends_and_is_never_resent(self):
        bench, read = self.before()
        expectation = self.armed(bench, read, 1)
        half = verify_transfer(expectation, self.read(bench, slots_with(s1=("minecraft:cobblestone", 32),
                                                                        s40=("minecraft:cobblestone", 32))))
        self.assertEqual((half.effect, half.code, half.next), (Effect.AMBIGUOUS, "transfer_partial", Next.SUSPEND))
        again = verify_transfer(expectation, self.read(bench, slots_with(s1=("minecraft:cobblestone", 32),
                                                                         s40=("minecraft:cobblestone", 32))))
        self.assertEqual(reconcile([half, again]).next, Next.SUSPEND)
        lost = verify_transfer(expectation, self.read(bench, slots_with(s1=None)))  # vidée, rien n'est arrivé
        self.assertEqual((lost.code, lost.next), ("transfer_mismatch", Next.SUSPEND))

    def test_a_transfer_that_changed_nothing_is_absent(self):
        bench, read = self.before()
        expectation = self.armed(bench, read, 1)
        first = verify_transfer(expectation, self.read(bench))
        self.assertEqual((first.effect, first.code, first.next), (Effect.ABSENT, "transfer_absent", Next.REREAD))
        second = verify_transfer(expectation, self.read(bench))
        final = reconcile([first, second])
        self.assertEqual((final.effect, final.next), (Effect.ABSENT, Next.SUSPEND))
        late = verify_transfer(expectation, self.read(bench, slots_with(s1=None, s62=COBBLE)))
        self.assertEqual(reconcile([first, late]).effect, Effect.EXPECTED)  # effet tardif

    def test_a_destination_change_without_a_source_change_suspends(self):
        bench, read = self.before()
        expectation = self.armed(bench, read, 1)
        check = verify_transfer(expectation, self.read(bench, slots_with(s40=COBBLE)))
        self.assertEqual((check.code, check.next), ("other_state", Next.SUSPEND))

    def test_a_carried_stack_after_the_click_suspends(self):
        bench, read = self.before()
        expectation = self.armed(bench, read, 1)
        check = verify_transfer(expectation, self.read(bench, slots_with(s1=None), carried=COBBLE))
        self.assertEqual((check.code, check.next), ("cursor_not_empty", Next.SUSPEND))

    def test_a_reading_that_is_not_distinct_not_parked_or_of_another_menu_proves_nothing(self):
        bench, read = self.before()
        expectation = self.armed(bench, read, 1)
        done = slots_with(s1=None, s40=COBBLE)
        stale = dataclasses.replace(expectation, not_before=bench.clock() + 100.0)
        self.assertEqual(verify_transfer(stale, self.read(bench, done)).code, "not_distinct")
        covered = self.read(bench, done, cursor=CursorState(True, CHEST.truth["centers"][27]))
        self.assertEqual(verify_transfer(expectation, covered).code, "not_parked")
        closed = verify_transfer(expectation, bench.read(WORLD, HIDDEN))
        self.assertEqual((closed.code, closed.next), ("menu_changed", Next.SUSPEND))
        self.assertEqual(verify_transfer(Expectation("transfer_exact", 0, 0.0), covered).code, "invalid")
        self.assertEqual(verify_transfer(self.armed(bench, read, 1), covered).effect, Effect.AMBIGUOUS)
        self.assertEqual(verify_pickup(expectation, self.read(bench, done)).code, "invalid")
        self.assertEqual(verify_place(expectation, self.read(bench, done)).code, "invalid")

    # -- sans identifiant d'objet ------------------------------------------------------------------------------

    def test_an_anonymous_stack_is_proven_by_quantity_and_matching_picture(self):
        bench, read = self.before(anonymous=True)
        expectation = self.armed(bench, read, 1)
        done = verify_transfer(expectation, self.read(bench, slots_with(s1=None, s40=COBBLE), anonymous=True))
        self.assertEqual((done.effect, done.code), (Effect.EXPECTED, "transfer_done"))

    def test_an_anonymous_arrival_with_another_picture_or_quantity_suspends(self):
        bench, read = self.before(anonymous=True)
        expectation = self.armed(bench, read, 1)
        other = verify_transfer(expectation, self.read(bench, slots_with(s1=None, s40=("minecraft:coal", 64)),
                                                       anonymous=True))
        self.assertEqual((other.code, other.next), ("stack_visual_mismatch", Next.SUSPEND))
        short = verify_transfer(expectation, self.read(bench, slots_with(s1=None, s40=("minecraft:cobblestone", 63)),
                                                       anonymous=True))
        self.assertEqual((short.code, short.next), ("transfer_mismatch", Next.SUSPEND))

    def test_an_anonymous_merge_cannot_be_proven(self):
        start = slots_with(s1=("minecraft:cobblestone", 16), s30=("minecraft:cobblestone", 40))
        bench, read = self.before(start, anonymous=True)
        expectation = self.armed(bench, read, 1)
        merged = verify_transfer(expectation, self.read(
            bench, slots_with(s1=None, s30=("minecraft:cobblestone", 56)), anonymous=True))
        self.assertEqual((merged.effect, merged.code, merged.next), (Effect.AMBIGUOUS, "merge_unproven", Next.SUSPEND))

    # -- source de l'action du catalogue -----------------------------------------------------------------------

    def test_the_catalogue_action_resolves_a_whole_stack_in_the_source_inventory(self):
        from minecraftia.navigation import Action
        chest, player = tuple(slots_with()[:27]), tuple(slots_with()[27:])
        state = types.SimpleNamespace(chest_slots=chest, player_slots=player)
        take = Action("transfer_exact", direction="take", item="minecraft:cobblestone", quantity=64)
        self.assertEqual(resolve_transfer_source(state, take), 1)
        deposit = Action("transfer_exact", direction="deposit", item="minecraft:iron_ingot", quantity=12)
        self.assertEqual(resolve_transfer_source(state, deposit), 27)
        for partial in (dataclasses.replace(take, quantity=10), dataclasses.replace(take, item="minecraft:coal"),
                        dataclasses.replace(deposit, direction="take")):
            refused(self, "transfer_not_whole_stack", resolve_transfer_source, state, partial)
        refused(self, "stack_precondition", resolve_transfer_source,
                types.SimpleNamespace(chest_slots=None, player_slots=player), take)


class TestMakePlanner(unittest.TestCase):
    def test_open_close_and_look_follow_the_profile(self):
        planner = make_planner(QWERTY)
        opened = planner(plan_observed_action("open"), None)
        self.assertEqual((opened.label, opened.steps[0].kind), ("open", StepKind.BUTTON_DOWN))
        self.assertEqual(opened.steps[0].code, RIGHT_BUTTON)
        closed = planner(plan_observed_action("close"), None)
        self.assertEqual((closed.label, closed.steps[0].code), ("close", 0x01))
        looked = planner(dataclasses.replace(plan_observed_action("look"), delta=(3, -2)), None)
        self.assertEqual(looked.label, "look")
        self.assertEqual(sum(step.dx for step in looked.steps), 3)
        self.assertEqual(sum(step.dy for step in looked.steps), -2)

    def test_the_profile_is_read_at_each_call_and_inventory_closes_by_the_profile_key(self):
        profiles = [QWERTY, AZERTY]
        planner = make_planner(lambda: profiles[0], close_via="inventory")
        closed = planner(plan_observed_action("close"), None)
        self.assertEqual(closed.label, "close")
        self.assertNotEqual(closed.steps[0].code, 0x01)

    def test_other_actions_are_refused_before_any_input(self):
        planner = make_planner(QWERTY)
        for name in ("transfer_exact", "walk"):
            with self.subTest(name):
                refused(self, "unknown_action", planner, plan_observed_action(name), None)


def plan_observed_action(name):
    from minecraftia.navigation import Action
    return Action(name)


if __name__ == "__main__":
    unittest.main()
