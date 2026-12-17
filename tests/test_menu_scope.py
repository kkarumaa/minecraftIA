"""E8.5 : portée mémoire (monde, dimension) d'un pas sous un menu d'établi ou de four qui recouvre F3, et erreur après
l'entrée. Chemin réel (lecteur, ``to_engine``, ``Engine``, ``ScreenControl``, ``ManagedSession``, mémoire SQLite) sur le
banc des menus ; simulation, horloge simulée. Aucune fenêtre Minecraft, aucune entrée système."""

import dataclasses
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import test_engine_stations as stations
from minecraftia import manager
from minecraftia.manager import ManagedSession
from minecraftia.memory import WorldMemory
from minecraftia.state import Uncertain


class MenuScope(unittest.TestCase):
    """Banc de ``TestRealPathUnderMaskedMenus`` (seule sa méthode ``build`` est réutilisée)."""

    build = stations.TestRealPathUnderMaskedMenus.build

    def session(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.memory = WorldMemory(Path(folder.name) / "worlds.sqlite3")
        self.session = ManagedSession(self.engine, self.memory, "w", "screen", None)
        self.session.observe()
        self.count = 0

    def step(self, name, args=None, *, remember=True, **options):
        self.count += 1
        action = {"name": name, "args": args or {}}
        before = self.engine.observe()
        if remember:
            self.session.remember()
        return self.session.perform(f"step#{self.count}", {"op": "goal_step", "n": self.count, "action": action},
                                    before, action, **options)

    def stock_book(self, cf):
        self.book.recipes = {recipe.id: recipe for recipe in cf.RECIPES}
        self.book._by_result = {}
        for recipe in cf.RECIPES:
            self.book._by_result.setdefault(recipe.result, set()).add(recipe.id)

    # -- chemin réel ---------------------------------------------------------------------------------

    def test_table_steps_are_recorded_in_the_session_scope_with_an_unknown_dimension_in_the_proof(self):
        import crafting_fixtures as cf
        self.build("crafting", "minecraft:crafting_table", cf.MenuGame, inventory={10: (cf.PLANKS, 2)})
        self.stock_book(cf)
        self.session()
        opened = self.step("open")
        self.assertEqual((opened["status"], opened["result"]["status"]), ("finished", "confirmed"), opened)
        self.assertIsNone(self.engine.latest.reading.dimension)  # la preuve sous le menu ne porte pas la dimension
        crafted = self.step("craft", {"item": "minecraft:stick", "times": 1}, internal=True)
        self.assertEqual(crafted["result"]["status"], "confirmed", crafted)
        closed = self.step("close")
        self.assertEqual(closed["result"]["status"], "confirmed", closed)
        scope = self.session.scope
        self.assertEqual(scope[1], "minecraft:overworld")
        self.assertIsNone(self.memory.pending(*scope))
        self.assertEqual([self.memory.get(*scope, f"step#{n}")["status"] for n in (1, 2, 3)], ["finished"] * 3)

    def test_furnace_steps_are_recorded_in_the_session_scope(self):
        import furnace_fixtures as ff
        self.build("furnace", "minecraft:furnace", ff.FurnaceGame, inventory={3: (ff.RAW_IRON, 8), 4: (ff.COAL, 5)},
                   items=ff.FURNACE_ITEMS, gauges=True)
        self.book.recipes, self.book._by_result = ff.smelting_book().recipes, ff.smelting_book()._by_result
        self.session()
        self.assertEqual(self.step("open")["result"]["status"], "confirmed")
        smelting = self.step("smelt", {"item": ff.RAW_IRON, "quantity": 8}, internal=True)
        self.assertEqual(smelting["result"]["status"], "confirmed", smelting)
        self.control.inputs.clock.advance(90)
        collected = self.step("collect", internal=True)
        self.assertEqual(collected["result"]["status"], "confirmed", collected)
        self.assertEqual(self.step("close")["result"]["status"], "confirmed")

    def test_without_the_session_scope_the_proof_would_fail_with_the_real_message(self):
        """Contre-épreuve : l'ancienne portée (la seule preuve sous le menu) refuse l'observation."""
        import crafting_fixtures as cf
        self.build("crafting", "minecraft:crafting_table", cf.MenuGame, inventory={10: (cf.PLANKS, 2)})
        self.session()
        self.step("open")
        with self.assertRaises(Uncertain) as caught:
            self.memory.remember(self.session.world, self.engine.latest, "screen")
        self.assertIn("Identifiant de mémoire invalide : dimension", str(caught.exception))

    def test_a_menu_observation_never_changes_the_scope_when_the_dimension_is_known(self):
        import crafting_fixtures as cf
        self.build("crafting", "minecraft:crafting_table", cf.MenuGame, inventory={10: (cf.PLANKS, 2)})
        self.session()
        self.assertTrue(manager.in_scope({"dimension": None, "screen": "autre"}, "minecraft:overworld"))
        self.assertTrue(manager.in_scope({"dimension": None, "screen": "lit"}, "minecraft:overworld"))
        self.assertFalse(manager.in_scope({"dimension": None, "screen": "jeu"}, "minecraft:overworld"))
        self.assertFalse(manager.in_scope({"dimension": None, "screen": "coffre"}, "minecraft:overworld"))
        self.assertFalse(manager.in_scope({"dimension": "minecraft:the_nether", "screen": "autre"},
                                          "minecraft:overworld"))

    def test_the_bed_screen_proof_with_an_unreadable_dimension_is_recorded_in_the_session_scope(self):
        """``sleep`` : preuve à l'écran du lit sans dimension. Observation dérivée d'une vraie lecture (le banc n'a pas
        d'écran du lit), enregistrée par le chemin de ``ManagedSession``."""
        import crafting_fixtures as cf
        self.build("crafting", "minecraft:crafting_table", cf.MenuGame, inventory={10: (cf.PLANKS, 2)})
        self.session()
        live = self.engine.observe()
        reading = dataclasses.replace(live.reading, screen="lit", dimension=None, position=None, yaw=None, pitch=None,
                                      stationary=None)
        bed = dataclasses.replace(live, reading=reading)
        self.assertTrue(manager.in_scope(bed.reading, self.session.dimension))
        self.memory.remember(self.session.world, bed, "screen", dimension=self.session.dimension)

    # -- défense en profondeur -----------------------------------------------------------------------

    def test_an_error_after_the_input_is_uncertain_never_refused(self):
        import crafting_fixtures as cf
        self.build("crafting", "minecraft:crafting_table", cf.MenuGame, inventory={10: (cf.PLANKS, 2)})
        self.session()
        failing = mock.patch.object(self.memory, "remember", side_effect=Uncertain("mémoire en panne"))
        before = len([e for e in self.log if e[0] in ("button", "key")])
        with failing:
            record = self.step("open", remember=False)
        self.assertEqual(record["status"], "uncertain", record)
        self.assertEqual(record["result"]["code"], "effect_unverified")
        self.assertIn("mémoire en panne", record["result"]["reason"])
        self.assertGreater(len([e for e in self.log if e[0] in ("button", "key")]), before)  # l'entrée est bien partie
        self.assertIsNotNone(self.memory.pending(*self.session.scope))  # attend une réconciliation, rien n'est renvoyé

    def test_an_error_before_the_input_is_still_a_refusal(self):
        import crafting_fixtures as cf
        self.build("crafting", "minecraft:crafting_table", cf.MenuGame, inventory={10: (cf.PLANKS, 2)})
        self.session()
        with self.assertRaises(Uncertain):
            self.session.perform("bad", {"op": "x"}, dataclasses.replace(
                self.engine.latest, reading=dataclasses.replace(self.engine.latest.reading, dimension="x:y")),
                {"name": "open", "args": {}})
        self.assertEqual([e for e in self.log if e[0] in ("button", "key")], [])


if __name__ == "__main__":
    unittest.main()
