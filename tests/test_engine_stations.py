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

    def __init__(self, source, escape=0x01, menu_spec=None):
        self.source, self.escape, self.effects = source, escape, []
        self.world_spec, self.menu_spec = source.spec, menu_spec
        source.world, source.hide_in_world = True, True
        source.slots = [None] * len(source.centers)

    def __call__(self, event):
        source = self.source
        if event[0] == "point" and not source.world:
            source.cursor = fx.CursorState(True, (event[1], event[2]))
        elif event[0] == "button" and event[2] is True and source.world and event[1] == RIGHT_BUTTON:
            source.world = False
            source.spec = self.menu_spec or self.world_spec  # le panneau du menu peut recouvrir des lignes de F3
            source.cursor = fx.CursorState(True, source.park)
            self.effects.append("open")
        elif event[0] == "key" and event[2] is True and event[1] == self.escape and not source.world:
            source.world, source.carried, source.spec = True, None, self.world_spec
            self.effects.append("close")


class StationCase(unittest.TestCase):
    kind, target_type = "crafting", "minecraft:crafting_table"
    tables, furnaces = (BLOCK,), ()

    def build(self, *, target=BLOCK, target_type=None, tables=None, furnaces=None, chests=(), cover=()):
        spec = fx.F3Spec(position=(100.5, 65.0, 100.5), yaw=-90.0, pitch=30.0, target=target,
                         target_type=target_type or self.target_type)
        config = dataclasses.replace(Config.load(ROOT / "config.example.json"), chests=tuple(chests),
                                     crafting_tables=self.tables if tables is None else tables,
                                     furnaces=self.furnaces if furnaces is None else furnaces)
        profile = fx.options_profile("options_default_qwerty.txt")
        self.log = []
        self.source = fx.LiveHoverSource(fx.RealClock(), spec, log=self.log, kind=self.kind)
        covered = dataclasses.replace(spec, cover=cover) if cover else None
        self.game = StationGame(self.source, menu_spec=covered)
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


MASKED = ("xyz", "block", "facing", "dimension", "target", "target_type")


class TestMenuMasksF3(StationCase):
    """Le panneau de l'établi ou du four recouvre la colonne de F3 (position, angles, dimension, bloc visé) : ces champs
    sont inconnus sous le menu, comme à l'écran du lit ; la vue de jeu reste exigeante."""

    def setUp(self):
        self.build(cover=MASKED)

    def test_the_table_opens_and_closes_with_f3_masked_by_its_menu(self):
        opened = self.propose("open")
        self.assertEqual(opened["status"], "confirmed", opened)
        observation = self.engine.observe()
        self.assertEqual((observation.reading.screen, observation.menu_kind), ("autre", "crafting"))
        self.assertIsNone(observation.reading.position)
        self.assertEqual(self.engine.opened, ("crafting_table", BLOCK))
        closed = self.propose("close")
        self.assertEqual(closed["status"], "confirmed", closed)
        self.assertIsNone(self.engine.opened)
        self.assertIsNotNone(self.engine.observe().reading.position)

    def test_a_fresh_engine_reads_a_left_open_menu_and_closes_it_through_the_same_circuit(self):
        """Menu resté ouvert après un arrêt : un nouveau moteur le lit (démarrage en attente), le ferme par ``close``
        (curseur prouvé vide), puis vérifie l'origine en vue de jeu."""
        self.assertEqual(self.propose("open")["status"], "confirmed")
        fresh = Engine(self.engine.config, self.control)
        observation = fresh.observe()
        self.assertEqual((observation.reading.screen, observation.menu_kind), ("autre", "crafting"))
        self.assertFalse(fresh.started)
        closed = fresh.propose("close", {}, observation)
        self.assertEqual(closed["status"], "confirmed", closed)
        self.assertEqual(fresh.observe().reading.screen, "jeu")
        self.assertTrue(fresh.started)

    def test_an_undeclared_menu_left_open_keeps_the_start_refusal(self):
        from minecraftia.state import Uncertain
        self.assertEqual(self.propose("open")["status"], "confirmed")
        fresh = Engine(dataclasses.replace(self.engine.config, crafting_tables=()), self.control)
        with self.assertRaises(Uncertain):
            fresh.observe()

    def test_the_game_view_stays_strict_with_f3_masked(self):
        from minecraftia.state import Uncertain
        self.source.spec = dataclasses.replace(self.source.spec, cover=MASKED)  # vue de jeu : F3 recouvert
        with self.assertRaises(Uncertain):
            self.engine.observe()

    def test_an_open_with_the_world_view_unchanged_is_never_confirmed_by_masked_fields(self):
        self.source.hide_in_world = True
        self.assertEqual(self.engine.observe().reading.screen, "jeu")
        self.game.menu_spec = self.source.spec  # le menu ne s'ouvre pas : la vue de jeu reste
        self.desktop.on_input = lambda event: None
        result = self.propose("open")
        self.assertNotEqual(result["status"], "confirmed", result)

    def test_an_uncertain_open_is_reconciled_by_the_menu_seen(self):
        self.control.reread_delay = 0.01
        original = self.engine.confirm
        calls = []

        def failing(before, action):
            calls.append(action)
            if len(calls) == 1:
                raise RuntimeError("preuve perdue")
            return original(before, action)

        self.engine.confirm = failing
        opened = self.propose("open")
        self.assertEqual((opened["status"], opened["code"]), ("uncertain", "effect_unverified"), opened)
        self.assertIsNone(self.engine.opened)
        self.engine.confirm = original
        reconciled = self.engine.reconcile()
        self.assertEqual(reconciled["status"], "confirmed", reconciled)
        self.assertEqual(self.engine.opened, ("crafting_table", BLOCK))
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 1)


def with_doors(base):
    """Jeu de banc (``MenuGame`` ou ``FurnaceGame``) précédé de la vue de jeu : un clic droit ouvre le menu, Échap le
    ferme ; le panneau du menu recouvre les lignes de F3 de ``MASKED`` (``menu_spec``)."""

    class Doors(base):
        def __init__(self, source, kind, **options):
            super().__init__(source, kind, **options)
            self.world_spec, self.menu_spec = source.spec, source.spec
            source.world = True

        def __call__(self, event):
            source = self.source
            if source.world:
                if event[0] == "button" and event[2] is True and event[1] == RIGHT_BUTTON:
                    source.world, source.spec = False, self.menu_spec
                    source.cursor = fx.CursorState(True, source.park)
                return None
            if event[0] == "key" and event[2] is True and event[1] == 0x01:
                source.world, source.carried, source.spec = True, None, self.world_spec
                return None
            return super().__call__(event)

    return Doors


class TestRealPathUnderMaskedMenus(unittest.TestCase):
    """Chemin réel (lecteur, ``to_engine``, moteur, ``ScreenControl``) avec F3 recouvert par le menu : de ``open`` à
    ``close`` pour l'établi (``craft``) et le four (``smelt``, ``collect``). Simulation, horloge simulée."""

    def build(self, kind, target_type, game, **options):
        from unittest import mock

        import crafting_fixtures as cf
        from minecraftia.recipes import RecipeBook
        self.control, self.source, self.game, self.desktop, self.log = cf.build_bench(
            kind, game_class=with_doors(game), **options)
        world = dataclasses.replace(self.source.spec, target=BLOCK, target_type=target_type)
        self.source.spec = self.game.world_spec = world
        self.game.menu_spec = dataclasses.replace(world, cover=MASKED)
        self.control.qualified = frozenset({"open", "close", "transfer_exact"})
        self.source.tick = 0.2  # la source simulée n'attend pas ``not_before`` : une trame passe plus de 0,17 s
        self.control.internal = frozenset(INTERNAL_QUALIFIED)
        self.book = RecipeBook()
        self.control.recipe_book = lambda: self.book
        config = dataclasses.replace(Config.load(ROOT / "config.example.json"), chests=(),
                                     crafting_tables=(BLOCK,) if kind == "crafting" else (),
                                     furnaces=(BLOCK,) if kind == "furnace" else ())
        self.engine = Engine(config, self.control)
        patch = mock.patch("minecraftia.engine.time.monotonic", self.control.inputs.clock)
        patch.start()
        self.addCleanup(patch.stop)

    def propose(self, name, args=None, **options):
        return self.engine.propose(name, args or {}, self.engine.observe(), **options)

    def test_table_open_craft_close(self):
        import crafting_fixtures as cf
        self.build("crafting", "minecraft:crafting_table", cf.MenuGame, inventory={10: (cf.PLANKS, 2)})
        self.book.recipes = {recipe.id: recipe for recipe in cf.RECIPES}
        self.book._by_result = {}
        for recipe in cf.RECIPES:
            self.book._by_result.setdefault(recipe.result, set()).add(recipe.id)
        self.assertEqual(self.engine.observe().reading.screen, "jeu")
        opened = self.propose("open")
        self.assertEqual(opened["status"], "confirmed", opened)
        self.assertEqual(self.engine.opened, ("crafting_table", BLOCK))
        self.assertIsNone(self.engine.observe().reading.position)
        crafted = self.propose("craft", {"item": "minecraft:stick", "times": 1}, internal=True)
        self.assertEqual(crafted["status"], "confirmed", crafted)
        self.assertEqual(self.control.last_batch.data["crafted"], 1)
        closed = self.propose("close")
        self.assertEqual(closed["status"], "confirmed", closed)
        self.assertIsNone(self.engine.opened)
        self.assertEqual(self.engine.observe().reading.screen, "jeu")

    def test_furnace_open_smelt_collect_close(self):
        import furnace_fixtures as ff
        self.build("furnace", "minecraft:furnace", ff.FurnaceGame, inventory={3: (ff.RAW_IRON, 8), 4: (ff.COAL, 5)},
                   items=ff.FURNACE_ITEMS, gauges=True)
        self.book.recipes = ff.smelting_book().recipes
        self.book._by_result = ff.smelting_book()._by_result
        opened = self.propose("open")
        self.assertEqual(opened["status"], "confirmed", opened)
        self.assertEqual(self.engine.opened, ("furnace", BLOCK))
        smelting = self.propose("smelt", {"item": ff.RAW_IRON, "quantity": 8}, internal=True)
        self.assertEqual(smelting["status"], "confirmed", smelting)
        self.assertEqual(self.control.last_batch.status, "in_progress")
        self.control.inputs.clock.advance(90)
        status = self.engine.query("smelt_status")
        self.assertEqual(status["status"], "complete", status)
        collected = self.propose("collect", {}, internal=True)
        self.assertEqual(collected["status"], "confirmed", collected)
        self.assertEqual(self.control.last_batch.data["collected"], 8)
        closed = self.propose("close")
        self.assertEqual(closed["status"], "confirmed", closed)
        self.assertEqual(self.engine.observe().reading.screen, "jeu")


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
