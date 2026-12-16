"""E8.5 lot 1 : ouverture de l'établi et du four par le moteur, et capacités internes hors catalogue, **en simulation**
(trames fictives, bureau simulé : aucune fenêtre Minecraft, aucune entrée réelle)."""

import dataclasses
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import INTERNAL_QUALIFIED, ScreenControl, ScreenInputs

import screen_fixtures as fx
from minecraftia.engine import RULES, Engine
from minecraftia.screen_adapter import ScreenAdapter
from minecraftia.screen_input import RIGHT_BUTTON
from minecraftia.state import Config

BLOCK = (102, 65, 100)
OTHER = (103, 65, 100)
TARGET = {"hwnd": 1001, "pid": 4242, "minimized": False}


class StationGame:
    """Jeu simulé : un clic droit en vue de jeu ouvre le menu de la source, Échap le ferme."""

    def __init__(self, source, escape=0x01):
        self.source, self.escape, self.effects = source, escape, []
        source.world, source.hide_in_world = True, True
        source.slots = [None] * len(source.centers)

    def __call__(self, event):
        source = self.source
        if event[0] == "point" and not source.world:
            source.cursor = fx.CursorState(True, (event[1], event[2]))
        elif event[0] == "button" and event[2] is True and source.world and event[1] == RIGHT_BUTTON:
            source.world = False
            source.cursor = fx.CursorState(True, source.park)
            self.effects.append("open")
        elif event[0] == "key" and event[2] is True and event[1] == self.escape and not source.world:
            source.world, source.carried = True, None
            self.effects.append("close")


class StationCase(unittest.TestCase):
    kind, target_type = "crafting", "minecraft:crafting_table"
    tables, furnaces = (BLOCK,), ()

    def build(self, *, target=BLOCK, target_type=None, tables=None, furnaces=None, chests=()):
        spec = fx.F3Spec(position=(100.5, 65.0, 100.5), yaw=-90.0, pitch=30.0, target=target,
                         target_type=target_type or self.target_type)
        config = dataclasses.replace(Config.load(ROOT / "config.example.json"), chests=tuple(chests),
                                     crafting_tables=self.tables if tables is None else tables,
                                     furnaces=self.furnaces if furnaces is None else furnaces)
        profile = fx.options_profile("options_default_qwerty.txt")
        self.log = []
        self.source = fx.LiveHoverSource(fx.RealClock(), spec, log=self.log, kind=self.kind)
        self.game = StationGame(self.source)
        self.desktop = fx.FakeDesktop(time.monotonic, log=self.log)
        self.desktop.on_input = self.game
        adapter = ScreenAdapter(self.source, profile, fx.reader_config(profile), burst_gap=0.002,
                                session_prefix="scr-station")
        inputs = ScreenInputs(self.desktop, TARGET, self.source, trip_stop=lambda: None)
        self.control = ScreenControl(adapter, inputs, qualified={"open", "close", "transfer_exact"},
                                     reread_delay=0.01)
        self.engine = Engine(config, self.control)

    def presses(self, code):
        return [event for event in self.log if event[0] in ("button", "key") and event[1:] == (code, True)]

    def propose(self, name, args=None, **options):
        return self.engine.propose(name, args or {}, self.engine.observe(), **options)


class TestCraftingTable(StationCase):
    def setUp(self):
        self.build()

    def test_a_declared_table_opens_and_closes_through_the_engine(self):
        self.assertEqual(self.engine.observe().reading.screen, "jeu")
        opened = self.propose("open")
        self.assertEqual(opened["status"], "confirmed", opened)
        self.assertEqual(self.engine.opened, ("crafting_table", BLOCK))
        self.assertEqual(self.engine.observe().menu_kind, "crafting")
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 1)
        closed = self.propose("close")
        self.assertEqual(closed["status"], "confirmed", closed)
        self.assertIsNone(self.engine.opened)

    def test_a_different_targeted_block_is_refused_without_any_click(self):
        self.build(target=OTHER)
        refused = self.propose("open")
        self.assertEqual(refused["status"], "refused", refused)
        self.assertEqual(self.presses(RIGHT_BUTTON), [])
        self.assertEqual(self.game.effects, [])

    def test_a_table_outside_the_configuration_is_refused(self):
        self.build(tables=())
        self.assertNotIn("open", self.engine.capabilities())
        self.assertEqual(self.propose("open")["status"], "refused")
        self.assertEqual(self.presses(RIGHT_BUTTON), [])

    def test_the_targeted_type_must_match_the_declared_kind(self):
        self.build(target_type="minecraft:furnace")  # un four visé là où la configuration déclare un établi
        refused = self.propose("open")
        self.assertEqual(refused["status"], "refused", refused)
        self.assertEqual(self.presses(RIGHT_BUTTON), [])

    def test_a_declared_chest_still_needs_a_chest(self):
        self.build(chests=(BLOCK,), tables=())
        refused = self.propose("open")  # le bloc visé est un établi, déclaré comme coffre
        self.assertEqual(refused["status"], "refused", refused)
        self.assertEqual(self.presses(RIGHT_BUTTON), [])

    def test_internal_capabilities_are_not_in_the_catalogue(self):
        capabilities = self.engine.capabilities()
        for name in INTERNAL_QUALIFIED:
            self.assertNotIn(name, capabilities)
            self.assertNotIn(name, RULES)
        self.assertFalse(set(self.engine.internal_capabilities()) & set(capabilities))

    def test_an_internal_capability_is_refused_through_the_public_circuit(self):
        self.propose("open")
        for name, args in (("craft", {"item": "minecraft:stick", "times": 1}), ("collect", {})):
            refused = self.propose(name, args)
            self.assertEqual(refused["status"], "refused", (name, refused))
        self.assertEqual(self.presses(RIGHT_BUTTON), [self.presses(RIGHT_BUTTON)[0]])  # un seul clic : l'ouverture


class TestFurnace(StationCase):
    kind, target_type = "furnace", "minecraft:furnace"
    tables, furnaces = (), (BLOCK,)

    def setUp(self):
        self.build()

    def test_a_declared_furnace_opens_through_the_engine(self):
        opened = self.propose("open")
        self.assertEqual(opened["status"], "confirmed", opened)
        self.assertEqual(self.engine.opened, ("furnace", BLOCK))
        self.assertEqual(self.engine.observe().menu_kind, "furnace")

    def test_a_table_is_not_a_furnace(self):
        self.build(target_type="minecraft:crafting_table")
        self.assertEqual(self.propose("open")["status"], "refused")
        self.assertEqual(self.presses(RIGHT_BUTTON), [])

    def test_the_smelt_status_read_needs_a_furnace_opened_by_the_engine(self):
        from minecraftia.state import Uncertain
        with self.assertRaises(Uncertain):
            self.engine.query("smelt_status")


class TestInternalCapabilities(unittest.TestCase):
    """``craft`` et ``collect`` par ``Engine.propose(..., internal=True)`` sur le banc de l'établi (``build_bench``) :
    mêmes implémentations de lot que la session d'opérateur, validées par le moteur, preuve par le jeu simulé."""

    def setUp(self):
        from unittest import mock

        import crafting_fixtures as cf
        self.control, self.source, self.game, self.desktop, self.log = cf.build_bench(
            "crafting", inventory={10: (cf.PLANKS, 2)})
        self.control.internal = frozenset(INTERNAL_QUALIFIED)
        self.control.recipe_book = lambda: self.book
        from minecraftia.recipes import RecipeBook
        self.book = RecipeBook()
        self.book.recipes = {recipe.id: recipe for recipe in cf.RECIPES}
        self.book._by_result = {}
        for recipe in cf.RECIPES:
            self.book._by_result.setdefault(recipe.result, set()).add(recipe.id)
        config = dataclasses.replace(Config.load(ROOT / "config.example.json"), chests=(), crafting_tables=(BLOCK,))
        self.engine = Engine(config, self.control)
        patch = mock.patch("minecraftia.engine.time.monotonic", self.control.inputs.clock)
        patch.start()
        self.addCleanup(patch.stop)
        self.engine.opened = ("crafting_table", BLOCK)

    def propose(self, name, args, **options):
        return self.engine.propose(name, args, self.engine.observe(), **options)

    def test_craft_is_proven_by_the_batch_and_never_resent(self):
        result = self.propose("craft", {"item": "minecraft:stick", "times": 1}, internal=True)
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(self.control.last_batch.data["crafted"], 1)
        self.assertTrue(any(cell == ("minecraft:stick", 4) for cell in self.source.slots if cell))
        self.assertIsNone(self.engine.pending)

    def test_craft_without_internal_is_refused_and_emits_nothing(self):
        result = self.propose("craft", {"item": "minecraft:stick", "times": 1})
        self.assertEqual(result["status"], "refused", result)
        self.assertEqual([e for e in self.log if e[0] in ("button", "key")], [])

    def test_an_unknown_recipe_is_refused_before_any_input(self):
        result = self.propose("craft", {"item": "minecraft:stick", "times": 1, "recipe": "minecraft:nope"},
                              internal=True)
        self.assertEqual(result["status"], "refused", result)
        self.assertEqual([e for e in self.log if e[0] in ("button", "key")], [])
        self.assertIsNone(self.engine.pending)

    def test_a_session_without_a_recipe_book_refuses_before_any_input(self):
        self.control.recipe_book, self.control._book = None, None
        result = self.propose("craft", {"item": "minecraft:stick", "times": 1}, internal=True)
        self.assertEqual(result["status"], "refused", result)
        self.assertEqual([e for e in self.log if e[0] in ("button", "key")], [])

    def test_an_unqualified_internal_capability_is_refused(self):
        self.control.internal = frozenset()
        result = self.propose("craft", {"item": "minecraft:stick", "times": 1}, internal=True)
        self.assertEqual(result["status"], "refused", result)
        self.assertEqual([e for e in self.log if e[0] in ("button", "key")], [])


if __name__ == "__main__":
    unittest.main()
