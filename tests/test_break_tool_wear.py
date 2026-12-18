"""Lot A du chantier « Casser, outils et récolte » (docs/monde-casser.md) : outil cassé pendant l'appui, **en
simulation** (observateur et bureau simulés ; aucune fenêtre Minecraft, aucune entrée réelle).

En vanilla, un outil perd sa dernière durabilité au moment où le bloc casse : la main principale lue par la lecture
complète finale devient vide. Le résultat le dit (champs additifs ``held``, ``held_after``, ``tool_broken``) ;
l'apprentissage (temps, objet obtenu) reste celui de l'objet tenu **avant** l'appui. L'usure (barre de durabilité)
n'est pas lue."""

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import test_block_break_engine as bb
from minecraftia.block_break import BreakResult, held_name, tool_change
from minecraftia.break_timing import break_key

WOOD_PICK = "minecraft:wooden_pickaxe"


class WearWorld(bb.BreakWorld):
    """``BreakWorld`` dont l'objet tenu change une fois le bloc cassé : ``held_after`` (``None`` : main vide,
    ``False`` : illisible, sinon nom court comme ``held``)."""

    def __init__(self, *args, held_after="same", **kwargs):
        super().__init__(*args, **kwargs)
        self.held_after = held_after

    def hotbar(self, at):
        if self.held_after != "same" and self.presses and self.held_total() >= self.break_after:
            before, self.held = self.held, self.held_after
            try:
                return super().hotbar(at)
            finally:
                self.held = before
        return super().hotbar(at)


class WearCase(bb.BreakCase):
    def build(self, *, held_after="same", **options):
        def world(*args, **kwargs):
            return WearWorld(*args, held_after=held_after, **kwargs)
        with mock.patch.object(bb, "BreakWorld", world):
            return super().build(**options)

    def key(self, held):
        return break_key(self.control._client_version() or "unknown", bb.BLOCK, held)

    def reasons(self):
        return [entry.reason for entry in self.control.journal if entry.action == "break_block"]


class TestToolChange(unittest.TestCase):
    def test_names(self):
        self.assertEqual(held_name(True, None), "empty")
        self.assertEqual(held_name(True, WOOD_PICK), WOOD_PICK)
        self.assertEqual(held_name(False, WOOD_PICK), "unknown")

    def test_only_a_hand_left_empty_is_a_broken_tool(self):
        self.assertIs(tool_change(WOOD_PICK, "empty"), True)
        self.assertIs(tool_change(WOOD_PICK, WOOD_PICK), False)
        self.assertIs(tool_change(WOOD_PICK, "minecraft:dirt"), False)  # autre objet en main : aucune conclusion
        self.assertIs(tool_change("empty", "minecraft:oak_log"), False)  # ramassage dans la case vide choisie
        self.assertIs(tool_change("empty", "empty"), False)
        self.assertIsNone(tool_change("unknown", "empty"))
        self.assertIsNone(tool_change(WOOD_PICK, "unknown"))

    def test_the_default_result_says_unknown(self):
        data = BreakResult("broken", "target_changed", "broken", (1, 2, 3), "minecraft:stone").to_dict()
        self.assertEqual((data["held"], data["held_after"], data["tool_broken"]), ("unknown", "unknown", None))


class TestBrokenToolDuringThePress(WearCase):
    def test_a_tool_that_breaks_with_the_block_is_reported_and_learning_keeps_the_tool_before(self):
        self.build(held="wooden_pickaxe", held_after=None)
        result = self.propose()
        self.assertEqual(result["status"], "confirmed", result)
        report = result["break"]
        self.assertEqual((report["status"], report["held"], report["held_after"], report["tool_broken"]),
                         ("broken", WOOD_PICK, "empty", True))
        self.assertIn("tool_broken", self.reasons())
        # le temps mesuré vaut pour l'outil d'avant, pas pour la main vide
        self.assertIsNotNone(self.times.learned(self.key(WOOD_PICK)))
        self.assertIsNone(self.times.learned(self.key(None)))
        # l'objet obtenu se rattache aussi à l'outil d'avant
        self.assertEqual(self.control.break_contexts[bb.TARGET]["key"], self.key(WOOD_PICK))
        self.assertEqual(self.control.learn_drop(bb.TARGET, {"minecraft:cobblestone": 1}), "obtained")
        self.assertIs(self.control.drop_knowledge.drop(self.key(WOOD_PICK)), True)
        self.assertIsNone(self.control.drop_knowledge.drop(self.key(None)))
        self.assertEqual(self.world.presses, 1)

    def test_another_item_in_hand_is_logged_without_conclusion(self):
        self.build(held="axe", held_after="dirt")
        report = self.propose()["break"]
        self.assertEqual((report["held"], report["held_after"], report["tool_broken"]),
                         ("minecraft:axe", "minecraft:dirt", False))
        self.assertIn("held_changed", self.reasons())
        self.assertNotIn("tool_broken", self.reasons())
        self.assertIsNotNone(self.times.learned(self.key("minecraft:axe")))

    def test_an_item_picked_up_into_the_empty_selected_slot_is_not_a_broken_tool(self):
        self.build(held=None, held_after="oak_log")
        report = self.propose()["break"]
        self.assertEqual((report["held"], report["held_after"], report["tool_broken"]),
                         ("empty", "minecraft:oak_log", False))
        self.assertIsNotNone(self.times.learned(self.key(None)))

    def test_an_unchanged_tool_is_not_broken_and_nothing_is_logged(self):
        self.build(held="axe")
        report = self.propose()["break"]
        self.assertEqual((report["held"], report["held_after"], report["tool_broken"]),
                         ("minecraft:axe", "minecraft:axe", False))
        self.assertNotIn("held_changed", self.reasons())
        self.assertNotIn("tool_broken", self.reasons())

    def test_an_unreadable_hand_after_the_press_is_unknown(self):
        self.build(held="wooden_pickaxe", held_after=False)
        report = self.propose()["break"]
        self.assertEqual((report["held"], report["held_after"], report["tool_broken"]), (WOOD_PICK, "unknown", None))

    def test_an_unread_hand_before_the_press_is_unknown(self):
        self.build(held=False, held_after=None, perms=bb.permissions(require_drop=False))
        report = self.propose()["break"]
        self.assertEqual((report["held"], report["held_after"], report["tool_broken"]), ("unknown", "empty", None))

    def test_a_reconciled_break_keeps_what_was_read_before(self):
        self.build(held="axe", held_after=None)
        self.world.final_unreadable = True  # aucune lecture complète finale : main d'après inconnue
        result = self.propose()
        self.assertEqual(result["status"], "confirmed", result)
        report = result["break"]
        self.assertEqual(report["reason"], "unreadable_reconciled")
        self.assertEqual((report["held"], report["held_after"], report["tool_broken"]),
                         ("minecraft:axe", "unknown", None))


if __name__ == "__main__":
    unittest.main()
