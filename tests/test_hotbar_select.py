"""``select_hotbar`` (docs/monde-barre-rapide.md, lot C) : plan d'entrées, capacité interne du moteur et exécution par
``ScreenControl``, **en simulation** (bureau, source de trames et observateur simulés ; aucune entrée réelle)."""

import dataclasses
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import HOTBAR_SETTLE, INTERNAL_QUALIFIED, SESSION_QUALIFICATION, ScreenControl

import screen_fixtures as fx
from minecraftia.engine import INTERNAL_RULES, RULES, Engine
from minecraftia.navigation import Action
from minecraftia.screen_actions import SHEETS, make_planner, plan_for
from minecraftia.screen_input import (
    LEFT_BUTTON,
    InputRefused,
    PlanScope,
    StepKind,
    plan_hotbar_select,
    plan_keytap,
)
from minecraftia.screen_observation import Interface
from minecraftia.simulation import Simulation
from minecraftia.state import Config

CONFIG = Config.load(ROOT / "config.example.json")
QWERTY = fx.options_profile("options_default_qwerty.txt")
AZERTY = fx.options_profile("options_azerty_remapped.txt")
TRUNCATED = fx.options_profile("options_truncated.txt")
NUMBER_ROW = {slot: 2 + slot for slot in range(9)}  # scancodes de la rangée des chiffres : 1 -> 0x02 ... 9 -> 0x0A


def rebound(**bindings):
    """Profil par défaut dont certaines cases ``n`` (1..9) sont liées à d'autres touches (``key.keyboard.xxx``)."""
    text = (ROOT / "tests" / "data" / "options_default_qwerty.txt").read_bytes().decode("utf-8")
    for number, key in bindings.items():
        text = text.replace(f"key_key.hotbar.{number}:key.keyboard.{number}", f"key_key.hotbar.{number}:{key}")
    return fx.options_profile("rebound", text=text)


def refused(test, code, call, *args, **kwargs):
    with test.assertRaises(InputRefused) as caught:
        call(*args, **kwargs)
    test.assertEqual(caught.exception.code, code)


class TestPlan(unittest.TestCase):
    def test_default_bindings_give_one_tap_of_the_number_row(self):
        for slot in range(9):
            with self.subTest(slot=slot):
                plan = plan_hotbar_select(QWERTY, slot)
                self.assertEqual([step.kind for step in plan.steps],
                                 [StepKind.KEY_DOWN, StepKind.WAIT, StepKind.KEY_UP])
                self.assertEqual(plan.steps[0].code, NUMBER_ROW[slot])
                self.assertEqual(plan.steps[2].code, NUMBER_ROW[slot])
                self.assertEqual((plan.label, plan.scope), ("select_hotbar", PlanScope.WORLD))
                self.assertLessEqual(plan.steps[1].seconds, 0.08)

    def test_azerty_takes_the_scancode_from_the_profile(self):
        for slot in range(9):
            self.assertEqual(plan_hotbar_select(AZERTY, slot).steps[0].code, NUMBER_ROW[slot])

    def test_rebound_shortcuts_follow_the_profile(self):
        profile = rebound(**{"3": "key.keyboard.f5", "5": "key.keyboard.g"})
        codes = dict(profile.key_codes.value)
        self.assertEqual(plan_hotbar_select(profile, 2).steps[0].code, codes["key.hotbar.3"])
        self.assertEqual(plan_hotbar_select(profile, 4).steps[0].code, codes["key.hotbar.5"])
        self.assertNotEqual(codes["key.hotbar.3"], NUMBER_ROW[2])
        self.assertEqual(plan_hotbar_select(profile, 0).steps[0].code, NUMBER_ROW[0])

    def test_unknown_bindings_refuse_without_any_default(self):
        refused(self, "unknown_binding", plan_hotbar_select, TRUNCATED, 0)
        refused(self, "unknown_binding", plan_hotbar_select, None, 0)

    def test_slot_out_of_range_or_not_an_integer(self):
        for slot in (-1, 9, 10, 1.0, "1", None, True):
            with self.subTest(slot=slot):
                refused(self, "invalid_slot", plan_hotbar_select, QWERTY, slot)

    def test_a_shortcut_bound_to_the_left_button_is_refused(self):
        profile = rebound(**{"4": "key.mouse.left"})
        self.assertEqual(dict(profile.key_codes.value)["key.hotbar.4"], LEFT_BUTTON)
        refused(self, "world_click_forbidden", plan_hotbar_select, profile, 3)

    def test_keytap_still_refuses_every_number_key(self):
        for number in range(1, 10):
            refused(self, "number_key_refused", plan_keytap, QWERTY, f"key.hotbar.{number}")

    def test_planner_and_sheet(self):
        action = Action("select_hotbar", quantity=6, seconds=0.0)
        self.assertEqual(make_planner(QWERTY)(action).steps[0].code, NUMBER_ROW[6])
        self.assertEqual(plan_for("select_hotbar", profile=QWERTY, slot=1).steps[0].code, NUMBER_ROW[1])
        refused(self, "invalid_slot", plan_for, "select_hotbar", profile=QWERTY, slot=12)
        sheet = SHEETS["select_hotbar"]
        self.assertEqual((sheet.category, sheet.scope), ("internal", PlanScope.WORLD))
        self.assertEqual(sheet.parameters, INTERNAL_RULES["select_hotbar"][1])
        self.assertIn("jamais la molette", sheet.inputs)
        self.assertNotIn("select_hotbar", RULES)


class HotbarWorld:
    """Observateur simulé d'une vue de jeu : la case choisie se lit sur ``selected`` et change quand une touche de la
    rangée des chiffres est enfoncée (``effect`` : ``"works"``, ``"none"``, ``"other"`` ou ``"unreadable"``)."""

    def __init__(self, simulation, profile, clock, *, selected=0, effect="works"):
        self.simulation, self.profile, self.clock = simulation, profile, clock
        self.selected, self.effect, self.view = selected, effect, Interface.WORLD
        self.capabilities, self.last_read, self.sleeps = ("look",), None, []

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.clock.advance(seconds)

    def guard(self):
        self.simulation.guard()

    def on_input(self, event):
        if event[0] != "key" or not event[2] or event[1] not in NUMBER_ROW.values():
            return
        if self.effect == "works":
            self.selected = event[1] - 2
        elif self.effect == "other":
            self.selected = (event[1] - 2 + 4) % 9
        elif self.effect == "unreadable":
            self.selected = None

    def observe(self):
        observation = self.simulation.observe()
        ok = self.selected is not None
        self.last_read = SimpleNamespace(
            observation=SimpleNamespace(interface=SimpleNamespace(ok=True, value=self.view), seq=observation.tick,
                                        captured_at=observation.captured_at),
            hud=SimpleNamespace(selected=SimpleNamespace(ok=ok, value=self.selected)))
        return observation


class HotbarCase(unittest.TestCase):
    def build(self, *, profile=QWERTY, selected=0, effect="works", internal=("select_hotbar",)):
        self.clock = fx.RealClock()
        self.log = []
        self.desktop = fx.FakeDesktop(self.clock, log=self.log)
        source = fx.FakeFrameSource(self.clock, fx.black_frame(), age=0.0, log=self.log)
        self.simulation = Simulation(CONFIG, "normal", lambda: False)
        self.world = HotbarWorld(self.simulation, profile, self.clock, selected=selected, effect=effect)
        self.desktop.on_input = self.world.on_input
        inputs = fx.screen_inputs(self.desktop, source, clock=self.clock)
        self.control = ScreenControl(self.world, inputs, internal=internal)
        self.engine = Engine(CONFIG, self.control)
        return self.engine

    def presses(self):
        return [event[1] for event in self.log if event[0] == "key" and event[2]]

    def keys(self):
        return [event for event in self.log if event[0] == "key"]

    def propose(self, slot, **options):
        return self.engine.propose("select_hotbar", {"slot": slot}, self.engine.observe(), internal=True, **options)


class TestEngineAndControl(HotbarCase):
    def test_qualification_is_declared_simulation_only(self):
        self.assertIn("select_hotbar", INTERNAL_QUALIFIED)
        self.assertIn("simulation seulement", SESSION_QUALIFICATION["select_hotbar"])
        self.assertEqual(HOTBAR_SETTLE, 0.05)

    def test_internal_only_never_in_the_manager_catalogue(self):
        self.build()
        self.engine.observe()
        self.assertNotIn("select_hotbar", [entry["name"] for entry in self.engine.capabilities()])
        entry, = (e for e in self.engine.internal_capabilities() if e["name"] == "select_hotbar")
        self.assertEqual(entry["parameters"]["required"], ["slot"])
        self.assertEqual(entry["parameters"]["properties"]["slot"], {"type": "integer", "minimum": 0, "maximum": 8})
        refused_call = self.engine.propose("select_hotbar", {"slot": 2}, self.engine.observe())
        self.assertEqual(refused_call["status"], "refused")
        self.assertEqual(self.keys(), [])

    def test_an_unqualified_session_does_not_offer_it(self):
        self.build(internal=())
        self.assertEqual(self.propose(2)["status"], "refused")
        self.assertEqual(self.keys(), [])

    def test_a_selection_is_pressed_once_and_proven_by_a_later_reading(self):
        self.build(profile=AZERTY, selected=0)
        result = self.propose(3)
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(self.presses(), [NUMBER_ROW[3]])
        self.assertEqual([event[2] for event in self.keys()], [True, False])
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.world.selected, 3)
        self.assertIn(HOTBAR_SETTLE, self.world.sleeps)
        self.assertIsNone(self.engine.pending)

    def test_a_rebound_shortcut_is_the_one_pressed(self):
        profile = rebound(**{"2": "key.keyboard.f5"})
        self.build(profile=profile, selected=0, effect="none")
        self.propose(1)
        self.assertEqual(self.presses(), [dict(profile.key_codes.value)["key.hotbar.2"]])

    def test_the_already_selected_slot_sends_nothing_and_is_confirmed(self):
        self.build(selected=4)
        result = self.propose(4)
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(self.keys(), [])

    def test_a_missing_effect_is_uncertain_and_never_resent(self):
        self.build(selected=1, effect="none")
        result = self.propose(5)
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"))
        self.assertIn("absent", result["reason"])
        self.assertEqual(self.presses(), [NUMBER_ROW[5]])
        self.assertIsNotNone(self.engine.pending)
        again = self.propose(5)
        self.assertEqual(again["status"], "refused")  # effet en attente : réconcilier d'abord
        self.assertEqual(self.presses(), [NUMBER_ROW[5]])  # aucun renvoi
        self.assertEqual(self.engine.reconcile()["status"], "uncertain")
        self.assertEqual(self.presses(), [NUMBER_ROW[5]])

    def test_another_slot_is_uncertain_without_resend_then_reconciles_when_it_is_the_one(self):
        self.build(selected=1, effect="other")
        result = self.propose(2)
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"))
        self.assertIn("Autre case", result["reason"])
        self.assertEqual(len(self.presses()), 1)
        self.world.selected = 2  # le jeu rattrape : la relecture montre la case attendue
        self.assertEqual(self.engine.reconcile()["status"], "confirmed")
        self.assertEqual(len(self.presses()), 1)

    def test_an_unreadable_selection_after_the_press_suspends(self):
        self.build(selected=1, effect="unreadable")
        result = self.propose(6)
        self.assertEqual(result["status"], "uncertain", result)
        self.assertIn("illisible", result["reason"])
        self.assertEqual(len(self.presses()), 1)

    def test_an_unreadable_selection_before_refuses_without_input(self):
        self.build(selected=None)
        result = self.propose(2)
        self.assertEqual(result["status"], "refused", result)
        self.assertEqual(self.keys(), [])

    def test_under_a_menu_nothing_is_sent(self):
        self.build(selected=0)
        self.engine.observe()
        self.world.view = Interface.CHEST
        result = self.propose(3)
        self.assertEqual(result["status"], "refused", result)
        self.assertEqual(self.keys(), [])
        action = Action("select_hotbar", quantity=3, seconds=0.0)
        refused(self, "not_world_view", self.control.validate, action, None)
        refused(self, "not_world_view", self.control.execute, action, None)
        self.assertEqual(self.keys(), [])

    def test_the_engine_screen_must_be_the_game_view(self):
        self.build(selected=0)
        self.simulation.reading = dataclasses.replace(self.simulation.reading, screen="autre")
        result = self.propose(3)
        self.assertEqual(result["status"], "refused", result)
        self.assertEqual(self.keys(), [])

    def test_invalid_slots_are_refused_without_input(self):
        self.build()
        for args in ({"slot": 9}, {"slot": -1}, {"slot": 1.0}, {"slot": "2"}, {}, {"slot": 1, "x": 1}):
            with self.subTest(args=args):
                result = self.engine.propose("select_hotbar", args, self.engine.observe(), internal=True)
                self.assertEqual(result["status"], "refused")
        self.assertEqual(self.keys(), [])

    def test_unknown_shortcuts_refuse_without_input(self):
        self.build(profile=TRUNCATED)
        result = self.propose(2)
        self.assertEqual(result["status"], "refused", result)
        self.assertEqual(self.keys(), [])

    def test_a_failed_input_releases_the_key(self):
        self.build(selected=0)
        self.desktop.fail_on, self.desktop.fail_mode = 1, "after"  # touche appliquée puis erreur d'envoi
        result = self.propose(3)
        self.assertNotEqual(result["status"], "confirmed")
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.control.inputs.holds.owned(), ())
        self.assertEqual(self.presses().count(NUMBER_ROW[3]), 1)


if __name__ == "__main__":
    unittest.main()
