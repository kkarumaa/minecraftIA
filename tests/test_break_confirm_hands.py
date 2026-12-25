"""Confirmation de ``break_block`` (essai en jeu 10.98) : l'objet ramassé pendant l'appui change la main, dont la case
peut être illisible un instant. Seul ce refus est relu, borné, sans entrée. **Simulation** : ni fenêtre ni entrée."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia import engine
from minecraftia.engine import Engine
from minecraftia.screen_observation import ScreenUncertain
from minecraftia.state import Uncertain

HANDS = ScreenUncertain("unreadable", "Champs non validés (unreadable) : empty_hands.", ["empty_hands"])


def fake(results, *, guard=None):
    """Objet portant ``observe`` et ``backend`` : ``results`` rend les lectures successives (exception ou valeur)."""
    calls = []
    iterator = iter(results)

    def observe():
        calls.append(1)
        item = next(iterator)
        if isinstance(item, Exception):
            raise item
        return item
    backend = SimpleNamespace(guard=guard or (lambda: None))
    return SimpleNamespace(observe=observe, backend=backend), calls


def action(label):
    return SimpleNamespace(label=label)


class BreakConfirmHandsTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(engine.time, "sleep")
        self.sleep = patcher.start()
        self.addCleanup(patcher.stop)

    def test_unreadable_hand_after_a_break_is_read_again(self):
        target, calls = fake([HANDS, HANDS, "lecture"])
        self.assertEqual(Engine._observe_after(target, action("break_block")), "lecture")
        self.assertEqual(len(calls), 3)
        self.assertEqual(self.sleep.call_count, 2)

    def test_the_retries_are_bounded(self):
        target, calls = fake([HANDS] * (engine.HANDS_RETRIES + 1))
        with self.assertRaises(ScreenUncertain):
            Engine._observe_after(target, action("break_block"))
        self.assertEqual(len(calls), engine.HANDS_RETRIES + 1)

    def test_another_action_never_reads_the_hand_again(self):
        target, calls = fake([HANDS, "lecture"])
        self.assertEqual(Engine._observe_after(target, action("swim_segment")), "lecture")  # fond sombre dans l'eau
        target, calls = fake([HANDS, "lecture"])
        with self.assertRaises(ScreenUncertain):
            Engine._observe_after(target, action("place_block"))
        self.assertEqual(len(calls), 1)

    def test_another_field_or_code_is_never_read_again(self):
        for error in (ScreenUncertain("unreadable", "x", ["empty_hands", "position"]),
                      ScreenUncertain("stale", "x", ["empty_hands"]),
                      ScreenUncertain("inconsistent", "x", ["empty_hands"]),
                      Uncertain("générique")):
            target, calls = fake([error, "lecture"])
            with self.assertRaises(Uncertain):
                Engine._observe_after(target, action("break_block"))
            self.assertEqual(len(calls), 1)

    def test_a_stop_during_the_wait_ends_the_retries(self):
        def guard():
            raise engine.Stopped("arrêt")
        target, calls = fake([HANDS, "lecture"], guard=guard)
        with self.assertRaises(engine.Stopped):
            Engine._observe_after(target, action("break_block"))
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()


TARGET = ScreenUncertain("unreadable", "Champs non validés (unreadable) : target_block, target_type.",
                         ["target_block", "target_type"])


class TargetConfirmTests(unittest.TestCase):
    """Essai 10.102 : une bulle (recette débloquée au premier ramassage) recouvre la ligne du bloc visé ; la lecture de
    confirmation est relue sans entrée, bornée, après toute action."""

    def setUp(self):
        patcher = mock.patch.object(engine.time, "sleep")
        self.sleep = patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_target_hidden_by_a_toast_is_read_again_after_any_action(self):
        for label in ("target", "place_block", "break_block"):
            target, calls = fake([TARGET] * 8 + ["lecture"])
            self.assertEqual(Engine._observe_after(target, action(label)), "lecture")
            self.assertEqual(len(calls), 9)

    def test_the_target_retries_are_bounded_and_spaced(self):
        target, calls = fake([TARGET] * (engine.TARGET_RETRIES + 1))
        with self.assertRaises(ScreenUncertain):
            Engine._observe_after(target, action("target"))
        self.assertEqual(len(calls), engine.TARGET_RETRIES + 1)
        self.sleep.assert_called_with(engine.TARGET_RETRY_DELAY)

    def test_hand_and_target_together_are_read_again_only_after_a_break(self):
        both = ScreenUncertain("unreadable", "x", ["empty_hands", "target_block"])
        target, calls = fake([both, "lecture"])
        self.assertEqual(Engine._observe_after(target, action("break_block")), "lecture")
        target, calls = fake([both, "lecture"])
        with self.assertRaises(ScreenUncertain):
            Engine._observe_after(target, action("target"))
        self.assertEqual(len(calls), 1)

    def test_a_target_mixed_with_another_field_or_code_is_never_read_again(self):
        for error in (ScreenUncertain("unreadable", "x", ["target_block", "position"]),
                      ScreenUncertain("inconsistent", "x", ["target_block"]),
                      ScreenUncertain("stale", "x", ["target_type"])):
            target, calls = fake([error, "lecture"])
            with self.assertRaises(Uncertain):
                Engine._observe_after(target, action("target"))
            self.assertEqual(len(calls), 1)
