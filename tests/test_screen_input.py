import ast
import dataclasses
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import screen_fixtures as fx
from minecraftia.engine import MAX_AGE, RULES
from minecraftia.screen_input import (
    DEFAULT_FIXED_KEYS,
    DEFAULT_LIMITS,
    HARD_MAX_PLAN_SECONDS,
    LEFT_BUTTON,
    RIGHT_BUTTON,
    FixedKeys,
    InputLimits,
    InputPlan,
    InputRefused,
    InputStep,
    PlanScope,
    StepKind,
    analyze_holds,
    button_down,
    button_up,
    held_after,
    key_down,
    key_up,
    plan_click,
    plan_fixed_keytap,
    plan_keytap,
    plan_move_to,
    plan_pulse_look,
    plan_shift_click,
    release_steps,
    require_fresh,
    resolve_binding,
    validate_plan,
    wait,
)
from minecraftia.screen_policy import ClickMotif, ScreenPolicy
from minecraftia.screen_profile import EXTENDED_FLAG, ProfileReason, build_client_profile, parse_options

ALLOWED = (True, ClickMotif.ALLOWED)
ESCAPE, F3, SHIFT = 0x01, 0x3D, 0x2A

QWERTY = fx.options_profile("options_default_qwerty.txt")
AZERTY = fx.options_profile("options_azerty_remapped.txt")


def options_text(name="options_default_qwerty.txt", **replacements):
    """Texte d'un fichier d'options de test dont certaines lignes ``clé:valeur`` sont remplacées."""
    text = (Path(__file__).resolve().parent / "data" / name).read_bytes().decode("utf-8")
    lines = []
    for line in text.split("\n"):
        key = line.partition(":")[0].rstrip("\r")
        lines.append(f"{key}:{replacements[key]}" + ("\r" if line.endswith("\r") else "") if key in replacements
                     else line)
    return "\n".join(lines)


def refused(test, code, call, *args, **kwargs):
    with test.assertRaises(InputRefused) as caught:
        call(*args, **kwargs)
    test.assertEqual(caught.exception.code, code)


class TestSteps(unittest.TestCase):
    def test_valid_steps_and_durations(self):
        self.assertEqual(key_down(0x11).duration, 0.0)
        self.assertEqual(wait(0.05).duration, 0.05)
        move = InputStep(StepKind.MOVE_REL, dx=1, dy=-1, seconds=0.01)
        self.assertEqual(move.duration, 0.01)
        self.assertEqual(InputStep(StepKind.MOVE_TO, point=(10, 20)).duration, 0.0)

    def test_invalid_steps_are_refused(self):
        bad = [
            lambda: InputStep("key_down", code=0x11),
            lambda: key_down(None), lambda: key_down(0), lambda: key_down(True),
            lambda: key_down(LEFT_BUTTON),  # un code de souris n'est pas une touche
            lambda: button_down(0x11),  # un code clavier n'est pas un bouton
            lambda: wait(0), lambda: wait(-1), lambda: wait(float("nan")), lambda: wait(float("inf")),
            lambda: InputStep(StepKind.WAIT, seconds=0.1, code=5),  # champ étranger
            lambda: InputStep(StepKind.KEY_DOWN, code=0x11, seconds=0.1),
            lambda: InputStep(StepKind.MOVE_REL, dx=0, dy=0, seconds=0.01),
            lambda: InputStep(StepKind.MOVE_REL, dx=1, dy=0, seconds=0),
            lambda: InputStep(StepKind.MOVE_REL, dx=1.5, dy=0, seconds=0.01),
            lambda: InputStep(StepKind.MOVE_TO, point=(-1, 0)),
            lambda: InputStep(StepKind.MOVE_TO, point=[1, 2]),
            lambda: InputStep(StepKind.MOVE_TO),
        ]
        for build in bad:
            with self.assertRaises(InputRefused) as caught:
                build()
            self.assertEqual(caught.exception.code, "invalid_step")

    def test_steps_are_immutable(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            key_down(0x11).code = 5

    def test_extended_keys_are_accepted(self):
        self.assertEqual(key_down(0x48 | EXTENDED_FLAG).code, 0xE048)


class TestHoldAnalysis(unittest.TestCase):
    def test_balanced_sequence(self):
        steps = (key_down(0x11), wait(0.05), key_up(0x11))
        analysis = analyze_holds(steps)
        self.assertEqual(analysis.errors, ())
        self.assertEqual(analysis.acquired, frozenset({0x11}))
        self.assertEqual(analysis.still_held, frozenset())
        self.assertEqual(dict(analysis.max_hold), {0x11: 0.05})
        self.assertAlmostEqual(analysis.duration, 0.05)

    def test_errors_are_named(self):
        self.assertEqual(analyze_holds((key_down(5), wait(0.1))).errors, ("unreleased",))
        self.assertEqual(analyze_holds((key_up(5),)).errors, ("release_without_press",))
        self.assertEqual(analyze_holds((key_down(5), key_down(5), key_up(5))).errors, ("double_press",))
        self.assertEqual(analyze_holds((key_down(5), key_down(5))).errors, ("double_press", "unreleased"))

    def test_held_after_every_prefix_of_a_shift_click(self):
        plan = plan_shift_click(ALLOWED)
        steps = plan.steps
        expected = [frozenset(), {SHIFT}, {SHIFT}, {SHIFT, LEFT_BUTTON}, {SHIFT, LEFT_BUTTON}, {SHIFT},
                    {SHIFT}, frozenset()]
        self.assertEqual(len(steps) + 1, len(expected))
        for executed, codes in enumerate(expected):
            self.assertEqual(held_after(steps, executed), frozenset(codes), executed)
            self.assertEqual(plan.held_after(executed), frozenset(codes))
        refused(self, "invalid_step", held_after, steps, len(steps) + 1)
        refused(self, "invalid_step", held_after, steps, -1)

    def test_emergency_release_order_buttons_first(self):
        steps = release_steps({SHIFT, LEFT_BUTTON, 0x11})
        self.assertEqual([(s.kind, s.code) for s in steps], [
            (StepKind.BUTTON_UP, LEFT_BUTTON), (StepKind.KEY_UP, 0x11), (StepKind.KEY_UP, SHIFT)])
        self.assertEqual(release_steps(()), ())

    def test_emergency_release_after_partial_failure_restores_everything(self):
        plan = plan_shift_click(ALLOWED)
        for executed in range(len(plan.steps) + 1):
            held = plan.held_after(executed)
            rest = analyze_holds(plan.steps[:executed] + release_steps(held))
            self.assertEqual(rest.still_held, frozenset())
            self.assertEqual(rest.errors, ())


class TestPlanInvariants(unittest.TestCase):
    def test_unbalanced_plans_are_refused_at_construction(self):
        refused(self, "unreleased", InputPlan, (key_down(5), wait(0.05)), 1.0)
        refused(self, "release_without_press", InputPlan, (key_up(5),), 1.0)
        refused(self, "double_press", InputPlan, (key_down(5), key_down(5), key_up(5)), 1.0)

    def test_plan_longer_than_its_maximum_is_refused(self):
        refused(self, "plan_too_long", InputPlan, (wait(1.0),), 0.5)
        InputPlan((wait(0.5),), 0.5)

    def test_maximum_never_exceeds_five_seconds(self):
        self.assertEqual(HARD_MAX_PLAN_SECONDS, 5.0)
        InputPlan((wait(5.0),), 5.0)
        refused(self, "invalid_plan", InputPlan, (wait(1.0),), 5.01)
        refused(self, "invalid_plan", InputPlan, (wait(1.0),), 0)
        refused(self, "invalid_plan", InputPlan, (), 1.0)
        refused(self, "invalid_plan", InputPlan, ("x",), 1.0)

    def test_declared_holds_must_match_the_steps(self):
        steps = (key_down(5), wait(0.05), key_up(5))
        self.assertEqual(InputPlan(steps, 1.0).holds, frozenset({5}))
        self.assertEqual(InputPlan(steps, 1.0, holds=frozenset({5})).holds, frozenset({5}))
        refused(self, "invalid_plan", InputPlan, steps, 1.0, holds=frozenset({6}))

    def test_modifier_must_enclose_the_other_inputs(self):
        inside = (key_down(5), wait(0.01), button_down(LEFT_BUTTON), wait(0.01), button_up(LEFT_BUTTON),
                  wait(0.01), key_up(5))
        InputPlan(inside, 1.0, modifiers=frozenset({5}))
        early = (button_down(LEFT_BUTTON), key_down(5), wait(0.01), button_up(LEFT_BUTTON), key_up(5))
        refused(self, "modifier_not_enclosing", InputPlan, early, 1.0, modifiers=frozenset({5}))
        refused(self, "invalid_plan", InputPlan, inside, 1.0, modifiers=frozenset({9}))

    def test_plan_is_immutable_and_compares_by_value(self):
        first, second = plan_fixed_keytap(0x11), plan_fixed_keytap(0x11)
        self.assertEqual(first, second)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            first.steps = ()


class TestLimits(unittest.TestCase):
    def test_defaults_follow_decisions_n8_and_q7(self):
        limits = DEFAULT_LIMITS
        self.assertEqual((limits.world_max_age, limits.menu_max_age, limits.menu_min_frames, limits.max_hold),
                         (0.5, 0.25, 2, 0.08))
        self.assertLessEqual(limits.world_max_age, MAX_AGE)

    def test_defaults_match_the_click_guard_policy(self):
        policy = ScreenPolicy.strict()
        self.assertEqual((DEFAULT_LIMITS.menu_max_age, DEFAULT_LIMITS.menu_min_frames, DEFAULT_LIMITS.max_hold),
                         (policy.max_capture_age, policy.min_frames, policy.max_hold))
        tuned = InputLimits.from_policy(ScreenPolicy.strict(max_capture_age=0.2, max_hold=0.06))
        self.assertEqual((tuned.menu_max_age, tuned.max_hold), (0.2, 0.06))
        self.assertLessEqual(tuned.tap_hold, tuned.max_hold)
        refused(self, "invalid_limits", InputLimits.from_policy, "politique")

    def test_incoherent_limits_are_refused(self):
        for changes in ({"world_max_age": MAX_AGE + 0.1}, {"menu_max_age": 0.6}, {"menu_min_frames": 1},
                        {"max_hold": 0}, {"tap_hold": 0.2}, {"max_modifier_hold": 0.05},
                        {"max_plan_seconds": 6.0}, {"look_max_counts": 0}, {"look_max_seconds": 5.0},
                        {"world_max_age": float("nan")}, {"look_max_seconds": 0.05}):
            refused(self, "invalid_limits", InputLimits, **changes)

    def test_freshness_thresholds(self):
        require_fresh(PlanScope.WORLD, 0.5)
        refused(self, "stale_input", require_fresh, PlanScope.WORLD, 0.51)
        refused(self, "stale_input", require_fresh, PlanScope.WORLD, -0.01)
        require_fresh(PlanScope.MENU, 0.25, frames=2)
        refused(self, "stale_input", require_fresh, PlanScope.MENU, 0.26, frames=2)
        refused(self, "frames_insufficient", require_fresh, PlanScope.MENU, 0.1, frames=1)
        refused(self, "frames_insufficient", require_fresh, PlanScope.MENU, 0.1)
        refused(self, "stale_input", require_fresh, "world", 0.1)
        refused(self, "stale_input", require_fresh, PlanScope.WORLD, float("nan"))

    def test_freshness_is_tunable_but_never_above_max_age(self):
        wide = InputLimits(world_max_age=1.0, menu_max_age=0.4)
        require_fresh(PlanScope.WORLD, 0.9, wide)
        self.assertEqual(plan_fixed_keytap(0x11, limits=wide).freshness_limit(wide), 1.0)
        self.assertEqual(plan_click(ALLOWED).freshness_limit(), 0.25)


class TestBindings(unittest.TestCase):
    def test_qwerty_profile_resolves_to_physical_codes(self):
        self.assertEqual(resolve_binding(QWERTY, "key.forward"), 0x11)
        self.assertEqual(resolve_binding(QWERTY, "key.inventory"), 0x12)
        self.assertEqual(resolve_binding(QWERTY, "key.use"), RIGHT_BUTTON)
        self.assertEqual(resolve_binding(QWERTY, "key.attack"), LEFT_BUTTON)

    def test_azerty_player_has_the_same_physical_scancodes(self):
        # Le fichier nomme la touche par sa position physique : sur AZERTY, ``key.keyboard.w`` s'affiche « Z ».
        azerty_player = fx.options_profile("options_default_qwerty.txt",
                                           text=options_text(lang="fr_fr", **{"key_key.forward": "key.keyboard.w"}))
        self.assertEqual(azerty_player.language.value, "fr_fr")
        self.assertEqual(resolve_binding(azerty_player, "key.forward"), resolve_binding(QWERTY, "key.forward"))
        self.assertEqual(plan_keytap(azerty_player, "key.forward"), plan_keytap(QWERTY, "key.forward"))

    def test_remapped_shortcuts_follow_the_file(self):
        self.assertEqual(resolve_binding(AZERTY, "key.forward"), 0x48 | EXTENDED_FLAG)  # flèche haut, étendue
        self.assertEqual(resolve_binding(AZERTY, "key.inventory"), 0x17)  # I
        self.assertEqual(resolve_binding(AZERTY, "key.sneak"), 0x36)  # Maj droite
        plan = plan_keytap(AZERTY, "key.inventory")
        self.assertEqual([(s.kind, s.code) for s in plan.steps if s.code], [
            (StepKind.KEY_DOWN, 0x17), (StepKind.KEY_UP, 0x17)])

    def test_unknown_keys_refuse_every_binding(self):
        truncated = fx.options_profile("options_truncated.txt")
        self.assertIn(ProfileReason.UNKNOWN_KEYS, truncated.reasons)
        missing = build_client_profile(parse_options(None), (1280, 720))
        for profile in (truncated, missing, fx.fictive_profile(keys=False)):
            refused(self, "unknown_binding", resolve_binding, profile, "key.use")
            refused(self, "unknown_binding", plan_keytap, profile, "key.use")
        refused(self, "unknown_binding", resolve_binding, None, "key.use")
        refused(self, "unknown_binding", resolve_binding, QWERTY, None)

    def test_unbound_required_shortcut_makes_the_table_unknown(self):
        unbound = fx.options_profile("options_default_qwerty.txt",
                                     text=options_text(**{"key_key.use": "key.keyboard.unknown"}))
        self.assertFalse(unbound.key_codes.ok)
        refused(self, "unknown_binding", plan_keytap, unbound, "key.use")
        refused(self, "unknown_binding", plan_keytap, unbound, "key.inventory")  # toute la table est inconnue

    def test_missing_optional_shortcut_is_refused_for_that_action_only(self):
        unbound = fx.options_profile("options_default_qwerty.txt",
                                     text=options_text(**{"key_key.sprint": "key.keyboard.unknown"}))
        self.assertTrue(unbound.key_codes.ok)
        refused(self, "unknown_binding", plan_keytap, unbound, "key.sprint")
        refused(self, "unknown_binding", plan_keytap, unbound, "key.inexistante")
        plan_keytap(unbound, "key.inventory")

    def test_fixed_keys_defaults_and_overrides(self):
        self.assertEqual((DEFAULT_FIXED_KEYS.code("escape"), DEFAULT_FIXED_KEYS.code("debug"),
                          DEFAULT_FIXED_KEYS.code("shift")), (ESCAPE, F3, SHIFT))
        custom = FixedKeys(escape="key.keyboard.f4", debug="key.keyboard.f6", shift="key.keyboard.right.shift")
        self.assertEqual((custom.code("escape"), custom.code("debug"), custom.code("shift")), (0x3E, 0x40, 0x36))
        refused(self, "unknown_binding", FixedKeys(debug="key.keyboard.nothing").code, "debug")
        refused(self, "unknown_binding", FixedKeys(shift="key.mouse.left").code, "shift")
        refused(self, "unknown_binding", FixedKeys(escape="key.keyboard.unknown").code, "escape")
        refused(self, "unknown_binding", DEFAULT_FIXED_KEYS.code, "alt")

    def test_fixed_keys_ignore_the_profile(self):
        broken = fx.options_profile("options_truncated.txt")
        self.assertEqual(plan_fixed_keytap(DEFAULT_FIXED_KEYS.code("escape")).holds, frozenset({ESCAPE}))
        self.assertFalse(broken.key_codes.ok)


class TestKeytap(unittest.TestCase):
    def test_mouse_binding_gives_button_steps(self):
        plan = plan_keytap(QWERTY, "key.use")
        self.assertEqual(plan.steps, (button_down(RIGHT_BUTTON), wait(0.05), button_up(RIGHT_BUTTON)))
        self.assertEqual(plan.label, "key.use")
        self.assertEqual(plan.scope, PlanScope.WORLD)

    def test_keyboard_binding_gives_key_steps(self):
        plan = plan_keytap(QWERTY, "key.inventory")
        self.assertEqual(plan.steps, (key_down(0x12), wait(0.05), key_up(0x12)))

    def test_use_rebound_to_a_keyboard_key_or_another_button(self):
        keyboard = fx.options_profile("options_default_qwerty.txt",
                                      text=options_text(**{"key_key.use": "key.keyboard.r"}))
        self.assertEqual(plan_keytap(keyboard, "key.use").steps[0], key_down(0x13))
        middle = fx.options_profile("options_default_qwerty.txt",
                                    text=options_text(**{"key_key.use": "key.mouse.4"}))
        self.assertEqual(plan_keytap(middle, "key.use").steps[0], button_down(LEFT_BUTTON + 3))

    def test_world_left_click_is_never_emitted(self):
        refused(self, "world_click_forbidden", plan_keytap, QWERTY, "key.attack")
        leftie = fx.options_profile("options_default_qwerty.txt",
                                    text=options_text(**{"key_key.use": "key.mouse.left"}))
        refused(self, "world_click_forbidden", plan_keytap, leftie, "key.use")

    def test_number_keys_are_refused(self):
        for n in range(1, 10):
            refused(self, "number_key_refused", plan_keytap, QWERTY, f"key.hotbar.{n}")

    def test_hold_bounds(self):
        self.assertEqual(plan_keytap(QWERTY, "key.use", 0.08).steps[1], wait(0.08))
        refused(self, "hold_too_long", plan_keytap, QWERTY, "key.use", 0.081)
        refused(self, "hold_too_short", plan_keytap, QWERTY, "key.use", 0.01)
        refused(self, "hold_too_short", plan_keytap, QWERTY, "key.use", 0)
        refused(self, "hold_too_short", plan_keytap, QWERTY, "key.use", float("nan"))
        tight = InputLimits(max_hold=0.06, tap_hold=0.05)
        refused(self, "hold_too_long", plan_keytap, QWERTY, "key.use", 0.07, limits=tight)

    def test_default_hold_is_inside_the_bound_for_every_binding(self):
        for action in ("key.use", "key.inventory", "key.forward", "key.jump"):
            plan = plan_keytap(QWERTY, action)
            self.assertLessEqual(dict(plan.analysis.max_hold)[next(iter(plan.holds))], DEFAULT_LIMITS.max_hold)

    def test_plan_exceeding_session_bounds_fails_validation(self):
        long_plan = InputPlan((key_down(5), wait(0.5), key_up(5)), 1.0)
        refused(self, "hold_too_long", validate_plan, long_plan)
        slow = InputPlan((wait(3.0),), 3.0)
        refused(self, "plan_too_long", validate_plan, slow)
        refused(self, "invalid_plan", validate_plan, "plan")


class TestLook(unittest.TestCase):
    def test_pulse_sums_are_exact_and_bounded(self):
        for dx in (-12, -7, -1, 0, 1, 5, 12):
            for dy in (-12, -3, 0, 2, 12):
                if dx == 0 and dy == 0:
                    continue
                plan = plan_pulse_look(dx, dy)
                self.assertEqual(sum(s.dx for s in plan.steps), dx)
                self.assertEqual(sum(s.dy for s in plan.steps), dy)
                self.assertLessEqual(plan.duration, 0.12 + 1e-9)
                self.assertTrue(all(s.kind is StepKind.MOVE_REL for s in plan.steps))
                self.assertEqual(plan.holds, frozenset())  # aucune touche ni bouton tenu
                self.assertEqual(plan.analysis.errors, ())

    def test_pulse_is_split_in_steps_of_ten_milliseconds(self):
        plan = plan_pulse_look(12, 0)
        self.assertEqual(len(plan.steps), 12)
        self.assertTrue(all(s.seconds == 0.01 and s.dx == 1 for s in plan.steps))
        self.assertAlmostEqual(plan.duration, 0.12)

    def test_bounds(self):
        refused(self, "look_too_large", plan_pulse_look, 13, 0)
        refused(self, "look_too_large", plan_pulse_look, 0, -13)
        refused(self, "invalid_look", plan_pulse_look, 0, 0)
        refused(self, "invalid_look", plan_pulse_look, 1.5, 0)
        refused(self, "invalid_look", plan_pulse_look, True, 0)
        refused(self, "invalid_look", plan_pulse_look, None, 3)
        self.assertEqual(RULES["look"][1]["dx"]["maximum"], DEFAULT_LIMITS.look_max_counts)

    def test_unknown_mouse_settings_remove_the_look(self):
        plan_pulse_look(2, 0, profile=QWERTY)
        for profile in (fx.fictive_profile(), build_client_profile(parse_options(None), (1280, 720))):
            refused(self, "unknown_mouse_settings", plan_pulse_look, 2, 0, profile=profile)
        refused(self, "unknown_mouse_settings", plan_pulse_look, 2, 0, profile="profil")


class TestMoveAndClicks(unittest.TestCase):
    def test_move_to_stays_inside_the_client_area(self):
        plan = plan_move_to((776, 210), (1280, 720))
        self.assertEqual(plan.steps, (InputStep(StepKind.MOVE_TO, point=(776, 210)),))
        self.assertEqual(plan.holds, frozenset())
        plan_move_to((0, 0), (1280, 720))
        plan_move_to((1279, 719), (1280, 720))
        for point in ((1280, 0), (0, 720), (-1, 5)):
            refused(self, "point_outside", plan_move_to, point, (1280, 720))
        refused(self, "point_outside", plan_move_to, (1.5, 2), (1280, 720))
        refused(self, "point_outside", plan_move_to, (5, 5), (0, 720))
        refused(self, "point_outside", plan_move_to, None, (1280, 720))

    def test_click_exists_only_under_a_favourable_guard(self):
        plan = plan_click(ALLOWED)
        self.assertEqual(plan.steps, (button_down(LEFT_BUTTON), wait(0.05), button_up(LEFT_BUTTON)))
        self.assertEqual(plan.scope, PlanScope.MENU)
        self.assertEqual(plan.holds, frozenset({LEFT_BUTTON}))
        refused(self, "stale_capture", plan_click, (False, ClickMotif.STALE_CAPTURE))
        refused(self, "parked_recheck_missing", plan_click, (False, ClickMotif.PARKED_RECHECK_MISSING))
        for permission in (None, False, (True, "allowed"), (True,), (False, ClickMotif.ALLOWED), ()):
            refused(self, "click_not_permitted", plan_click, permission)

    def test_click_hold_is_limited_to_eighty_milliseconds(self):
        self.assertEqual(plan_click(ALLOWED, 0.08).steps[1], wait(0.08))
        refused(self, "hold_too_long", plan_click, ALLOWED, 0.09)

    def test_click_never_moves_the_cursor(self):
        for plan in (plan_click(ALLOWED), plan_shift_click(ALLOWED)):
            self.assertFalse({StepKind.MOVE_TO, StepKind.MOVE_REL} & {s.kind for s in plan.steps})

    def test_shift_click_order_and_bounds(self):
        plan = plan_shift_click(ALLOWED)
        kinds = [(s.kind, s.code) for s in plan.steps if s.kind is not StepKind.WAIT]
        self.assertEqual(kinds, [(StepKind.KEY_DOWN, SHIFT), (StepKind.BUTTON_DOWN, LEFT_BUTTON),
                                 (StepKind.BUTTON_UP, LEFT_BUTTON), (StepKind.KEY_UP, SHIFT)])
        self.assertEqual(plan.modifiers, frozenset({SHIFT}))
        holds = dict(plan.analysis.max_hold)
        self.assertLessEqual(holds[LEFT_BUTTON], 0.08)
        self.assertLessEqual(holds[SHIFT], 0.3)
        self.assertGreater(holds[SHIFT], holds[LEFT_BUTTON])
        self.assertFalse(any(s.code and 0x02 <= s.code <= 0x0B for s in plan.steps))  # aucune touche numérique
        refused(self, "click_not_permitted", plan_shift_click, None)
        refused(self, "hold_too_long", plan_shift_click, ALLOWED, hold=0.09)

    def test_shift_hold_is_bounded_by_the_modifier_limit(self):
        tight = InputLimits(max_modifier_hold=0.1, modifier_settle=0.05)
        refused(self, "hold_too_long", plan_shift_click, ALLOWED, limits=tight)
        short = InputLimits(max_modifier_hold=0.2, modifier_settle=0.02)
        plan_shift_click(ALLOWED, limits=short)

    def test_shift_key_can_be_overridden(self):
        plan = plan_shift_click(ALLOWED, FixedKeys(shift="key.keyboard.right.shift"))
        self.assertEqual(plan.steps[0], key_down(0x36))
        refused(self, "unknown_binding", plan_shift_click, ALLOWED, FixedKeys(shift="key.keyboard.unknown"))


class TestPurity(unittest.TestCase):
    def test_modules_never_import_runtime(self):
        root = Path(__file__).resolve().parents[1] / "src" / "minecraftia"
        for name in ("screen_input.py", "screen_actions.py"):
            tree = ast.parse((root / name).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    modules = [("." * node.level) + (node.module or "")]
                else:
                    continue
                for module in modules:
                    self.assertNotEqual(module.split(".")[0].lstrip("."), "runtime", f"{name} : {module}")
                    self.assertFalse(module.startswith("..") and not module.startswith("..."), f"{name} : {module}")

    def test_modules_import_without_windows_apis(self):
        import minecraftia.screen_actions
        import minecraftia.screen_input
        for module in (minecraftia.screen_input, minecraftia.screen_actions):
            self.assertFalse({"ctypes", "win32api", "msvcrt"} & set(vars(module)))


if __name__ == "__main__":
    unittest.main()
