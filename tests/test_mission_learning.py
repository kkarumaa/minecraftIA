"""Identification par survol **en cours de mission** (ID4, décision du 2026-12-14, docs/execution-ecran.md 10.54).

Résultats **en simulation** : coffre simulé (``ChestGame``), infobulles fictives, bureau simulé ; aucune fenêtre
Minecraft, aucune entrée système, aucun poids de modèle. Un ``transfer_exact`` refusé ``item_unidentified`` déclenche,
une fois, le survol des piles bloquantes puis une nouvelle décision du moteur sur une lecture neuve."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import LearningEngine, screen_managed_session

from minecraftia.engine import Engine
from minecraftia.memory import WorldMemory
from minecraftia.screen_icons import FingerprintIconReader, IconCalibration, IconGeometry
from minecraftia.state import Config, IdentityConfig, Uncertain, parse_identity_config
from test_screen_hover import COBBLE, IRON, TAKE, TORCH, LearningCase

REFUSAL = "item_unidentified"


class TemplatedReader(FingerprintIconReader):
    """Lecteur d'empreintes qui se déclare aussi lecteur par gabarits (``sources``) : une pile inconnue reste alors une
    case lue (pile non identifiée, ID3) et ``transfer_exact`` reste offert, comme avec ``client_jar`` configuré."""

    sources = ("learned", "templates")

    def with_calibration(self, calibration):
        return TemplatedReader(self.geometry, calibration, profile=self._profile)


class MissionCase(LearningCase):
    def blank(self, **options):
        geometry = IconGeometry(self.profile.gui_scale.value)
        self.build(TemplatedReader(geometry, IconCalibration.empty(self.profile, geometry), profile=self.profile),
                   **options)

    def build(self, *args, **options):
        super().build(*args, **options)
        self.plain = self.engine
        self.engine = LearningEngine(self.config, self.control)

    def propose(self):
        state = self.engine.observe()
        return self.engine.propose("transfer_exact", TAKE, state)

    def refused(self, outcome):
        self.assertEqual(outcome["status"], "refused", outcome)
        self.assertTrue(outcome["reason"].startswith(REFUSAL), outcome)

    def learn_entries(self):
        return [entry for entry in self.hover_entries() if entry.reason.startswith("learn_")]

    def hovered(self):
        return [event for event in self.points() if event[1:] != tuple(self.source.park)]


class TestMissionLearning(MissionCase):
    def test_the_plain_engine_still_refuses_with_no_hover(self):
        self.open_parked()
        state = self.plain.observe()
        outcome = self.plain.propose("transfer_exact", TAKE, state)
        self.refused(outcome)
        self.assertNotIn("learning", outcome)
        self.assertEqual(self.hover_entries(), [])

    def test_a_blocking_pile_is_learned_by_hover_then_the_transfer_is_confirmed(self):
        self.open_parked()
        outcome = self.propose()
        self.assertEqual(outcome["status"], "confirmed", outcome)
        self.assertEqual(self.game.effects[-1], ("shift", 1, (COBBLE, 64), 64))
        self.assertEqual(len(self.clicks()), 1)  # un seul clic : celui du transfert, jamais un survol
        learned = sorted(item for _, item in outcome["learning"]["learned"])
        self.assertEqual(learned, sorted([COBBLE, IRON, TORCH]))
        self.assertEqual(self.calibrated(), 3)
        self.assertEqual(self.desktop.down, set())
        motives = [entry.detail for entry in self.hover_entries() if entry.reason.startswith("learn_")]
        self.assertEqual(len(motives), 3)
        self.assertTrue(all(f"mission:{COBBLE}" in text for text in motives), motives)
        self.assertEqual(self.control.hover_left, self.control.hover_budget - 3)

    def test_only_the_blocking_piles_are_hovered(self):
        self.open_parked()
        self.assertEqual(len(self.control.learn_by_hover({12, 1}).learned), 2)  # fer et torche déjà connus
        hovers = len(self.learn_entries())
        self.assertEqual(self.propose()["status"], "confirmed")
        entries = self.learn_entries()[hovers:]
        self.assertEqual(len(entries), 1)  # la seule pile encore inconnue : le coffre, case 1
        self.assertTrue(entries[0].detail.startswith("case 1 :"), entries[0].detail)

    def test_the_new_decision_uses_a_fresh_read_never_the_one_before_the_hovers(self):
        self.open_parked()
        before = self.engine.observe()
        outcome = self.engine.propose("transfer_exact", TAKE, before)
        self.assertEqual(outcome["status"], "confirmed", outcome)
        self.assertGreater(self.engine.latest.tick, before.tick)

    def test_an_ambiguous_name_keeps_the_refusal_without_loop(self):
        self.blank(lang={"item.minecraft.cobblestone": "Cobblestone", "item.minecraft.stone": "Cobblestone"})
        self.open_parked()
        outcome = self.propose()
        self.refused(outcome)
        self.assertEqual(outcome["learning"]["learned"], [])
        self.assertIn("Apprentissage par survol", outcome["reason"])
        self.assertEqual(self.clicks(), [])
        hovers = len(self.hovered())
        self.assertGreater(hovers, 0)
        again = self.propose()  # même refus, les empreintes tentées ne sont pas survolées de nouveau
        self.refused(again)
        self.assertEqual(len(self.hovered()), hovers)
        self.assertEqual(again["learning"]["attempts"], [])
        self.assertEqual(self.clicks(), [])

    def test_an_absent_name_keeps_the_refusal(self):
        self.source.names.update({1: "Mystery", 27: "Mystery", 54: "Mystery"})
        self.open_parked()
        outcome = self.propose()
        self.refused(outcome)
        self.assertEqual(outcome["learning"]["learned"], [])
        self.assertEqual({status for _, status in outcome["learning"]["attempts"]}, {"name_unknown"})
        self.assertEqual(self.calibrated(), 0)
        self.assertEqual(self.clicks(), [])

    def test_the_budget_is_spent_across_actions_and_an_exhausted_budget_hovers_nothing(self):
        self.blank(identity=IdentityConfig(max_hover_per_mission=1))
        self.assertEqual(self.control.hover_left, 1)
        self.open_parked()
        first = self.propose()
        self.refused(first)  # un survol seulement : deux piles restent inconnues
        self.assertEqual(len(first["learning"]["attempts"]), 1)
        self.assertEqual(first["learning"]["budget_left"], 0)
        hovers = len(self.hovered())
        second = self.propose()  # même mission : le budget n'est pas réarmé entre deux actions
        self.refused(second)
        self.assertEqual(len(self.hovered()), hovers)
        self.assertEqual(second["learning"]["reason"], "hover_budget_exhausted")
        self.assertIn("hover_budget_exhausted", second["reason"])
        self.assertEqual(self.clicks(), [])

    def test_a_new_mission_rearms_the_budget_but_no_other_operation_does(self):
        self.blank(identity=IdentityConfig(max_hover_per_mission=1))
        memory = WorldMemory(Path(self.temp.name) / "worlds.sqlite3")
        managed = screen_managed_session(self.engine, memory, "w", "screen", None, self.control)
        self.open_parked()
        self.refused(self.propose())
        self.assertEqual(self.control.hover_left, 0)
        managed.mission_create("m1", "Vider le coffre", None)
        self.assertEqual(self.control.hover_left, 1)
        self.assertEqual(self.control.hover_attempted, set())
        self.refused(self.propose())
        self.assertEqual(self.control.hover_left, 0)
        self.refused(self.propose())  # pas de réarmement entre deux actions de la même mission
        self.assertEqual(self.control.hover_left, 0)
        with self.assertRaises(Uncertain):  # une création refusée ne réarme rien
            managed.mission_create("m2", "", None)
        self.assertEqual(self.control.hover_left, 0)
        managed.mission_create("m3", "Autre mission", None)
        self.assertEqual(self.control.hover_left, 1)
        self.propose()  # le survol de la mission m3 consomme son budget
        self.assertEqual(self.control.hover_left, 0)
        managed.mission_create("m3", "Autre mission", None)  # création rejouée à l'identique : pas de réarmement
        self.assertEqual(self.control.hover_left, 0)

    def test_a_zero_budget_disables_the_automatic_learning(self):
        self.blank(identity=IdentityConfig(max_hover_per_mission=0))
        self.open_parked()
        outcome = self.propose()
        self.refused(outcome)
        self.assertNotIn("learning", outcome)
        self.assertEqual(self.hovered(), [])
        self.assertEqual(self.hover_entries(), [])

    def unchanged_with(self, identity):
        self.open_parked()
        self.observer.identity_config = identity
        outcome = self.propose()
        self.refused(outcome)
        self.assertNotIn("learning", outcome)
        self.assertEqual(self.learn_entries(), [])
        self.assertEqual(self.clicks(), [])

    def test_a_per_read_limit_of_zero_changes_nothing(self):
        self.unchanged_with(IdentityConfig(max_hover_per_read=0))

    def test_a_mode_without_hover_learning_changes_nothing(self):
        self.unchanged_with(IdentityConfig(mode="templates"))

    def test_the_off_mode_changes_nothing(self):
        self.unchanged_with(IdentityConfig(mode="off"))

    def test_no_hover_when_the_session_is_suspended_or_a_click_is_pending(self):
        self.open_parked()
        state = self.engine.observe()
        for attribute, value, reason in (("suspended", "look:test", "suspended"),
                                         ("stack_pending", object(), "pending")):
            with self.subTest(attribute=attribute):
                setattr(self.control, attribute, value)
                report = self.control.learn_for_transfer(state, COBBLE)
                self.assertEqual((report.status, report.reason, report.attempts), ("refused", reason, ()))
                setattr(self.control, attribute, None)
        self.assertEqual(self.learn_entries(), [])
        self.assertEqual(self.hovered(), [])

    def test_no_hover_when_the_chest_menu_is_not_read_open(self):
        self.open_parked()
        state = self.engine.observe()
        self.source.world = True  # vue de jeu : le menu n'est plus lu
        self.engine.observe()
        report = self.control.learn_for_transfer(state, COBBLE)
        self.assertEqual((report.reason, report.attempts), ("not_chest", ()))
        self.assertEqual(self.learn_entries(), [])

    def test_the_emergency_stop_during_a_hover_does_nothing_more(self):
        self.open_parked()
        calls = []

        def stop(event):
            self.game(event)
            if event[0] == "point" and event[1:] != tuple(self.source.park):
                calls.append(event)
                self.desktop.stop_file = True
        self.desktop.on_input = stop
        outcome = self.propose()
        self.assertEqual(outcome["status"], "refused", outcome)
        self.assertEqual(outcome["code"], "stopped")
        self.assertEqual(outcome["learning"]["status"], "stopped")
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.calibrated(), 0)


class TestConfiguration(unittest.TestCase):
    def test_the_additive_key_defaults_to_the_historical_budget_and_is_validated(self):
        from runtime.screen_control import MISSION_HOVER_BUDGET

        self.assertEqual(IdentityConfig().max_hover_per_mission, MISSION_HOVER_BUDGET)
        self.assertEqual(parse_identity_config(None), IdentityConfig())
        self.assertEqual(parse_identity_config({"max_hover_per_mission": 0}).max_hover_per_mission, 0)
        self.assertEqual(parse_identity_config({"max_hover_per_mission": 5}).max_hover_per_mission, 5)
        for bad in (-1, 65, 1.5, "3", True, None):
            with self.subTest(bad=bad), self.assertRaises(Uncertain):
                parse_identity_config({"max_hover_per_mission": bad})

    def test_the_example_configuration_is_not_changed_by_the_key(self):
        self.assertEqual(IdentityConfig("auto", 3, "mutating", 4), IdentityConfig())
        self.assertIs(Engine, LearningEngine.__mro__[1])


if __name__ == "__main__":
    unittest.main()


class TestServeWiring(unittest.TestCase):
    def test_serve_screen_uses_the_learning_engine_and_the_rearming_session(self):
        from unittest import mock

        from test_mc_screen_serve import ServeCase

        case = ServeCase("setUp")
        case.setUp()
        self.addCleanup(case.doCleanups)
        seen = {}

        def capture(args, config, backend, streams=None, **options):
            seen.update(options)
            seen["backend"] = backend

        with mock.patch.object(case.cli, "serve_backend", capture):
            case.serve([])
        self.assertIs(seen["engine_factory"], LearningEngine)
        engine = seen["engine_factory"](Config.load(ROOT / "config.example.json"), seen["backend"])
        memory = WorldMemory(case.tmp / "other.sqlite3")
        managed = seen["session_factory"](engine, memory, "w", "screen", None)
        seen["backend"].hover_left = 0
        managed.mission_create("m", "Mission", None)
        self.assertEqual(seen["backend"].hover_left, seen["backend"].hover_budget)
