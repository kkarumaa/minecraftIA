"""Lecteur d'inventaire complet du backend écran (``runtime/screen_inventory.py``, docs/monde-ramasser.md R2).

Résultats **en simulation** : menu du joueur synthétique lu par le vrai lecteur, bureau et jeu simulés
(``FakeDesktop``), horloge simulée. Aucune fenêtre Minecraft, aucune entrée envoyée au système."""

import contextlib
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_batch import Batch
from runtime.screen_control import INVENTORY_NEUTRAL
from runtime.screen_goals import ScreenGoalEnv
from runtime.screen_inventory import player_cells, read_player

import crafting_fixtures as cf
import screen_fixtures as fx
from minecraftia.collect_drops import PlayerReading
from minecraftia.engine import Stopped
from minecraftia.menu_roles import ROLES
from minecraftia.screen_input import InputRefused
from minecraftia.screen_observation import Interface
from minecraftia.state import Uncertain

ESCAPE = 0x01
COBBLE, IRON, TORCH, COAL, STICK = ("minecraft:cobblestone", "minecraft:iron_ingot", "minecraft:torch",
                                    "minecraft:coal", "minecraft:stick")
HOTBAR0, HOTBAR8, MAIN0, MAIN26, OFFHAND = 37, 45, 10, 36, 9
STOCK = {HOTBAR0: (COBBLE, 5), HOTBAR8: (TORCH, 1), MAIN0: (IRON, 12), MAIN26: (COAL, 3), OFFHAND: (STICK, 2)}


class InventoryCase(unittest.TestCase):
    """Banc : la scène est la vue de jeu ; la touche d'inventaire ouvre le menu, Échap le referme."""

    def build(self, *, world=True, opens=True, closes=True, inventory=None, profile=None, **options):
        (self.control, self.source, self.game, self.desktop, self.log) = cf.build_bench(
            "inventory", inventory=STOCK if inventory is None else inventory, **options)
        if profile is not None:
            self.control.observer.profile = profile
        self.source.world = world
        self.opens, self.closes, self.codes = opens, closes, []
        self.desktop.on_input = self.react
        return self.control

    def react(self, event):
        if event[0] != "key" or event[2] is not True:
            return
        self.codes.append(event[1])
        if event[1] == ESCAPE and not self.source.world and self.closes:
            self.source.world = True
        elif event[1] != ESCAPE and self.source.world and self.opens:
            self.source.world = False

    def keys(self):
        return [e for e in self.log if e[0] == "key"]

    def inputs(self):
        return [e for e in self.log if e[0] in ("key", "button", "move", "point")]

    def assertReleased(self):
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.control.inputs.holds.owned(), ())

    def read(self, source="full"):
        return read_player(self.control, source)

    def journal(self):
        return [(e.kind, e.reason) for e in self.control.journal if e.action == "read_player"]


class TestSuccess(InventoryCase):
    def test_full_read_opens_reads_and_closes_with_proofs(self):
        self.build()
        reading = self.read()
        self.assertIsInstance(reading, PlayerReading)
        self.assertEqual(reading.source, "full")
        self.assertEqual(len(reading.slots), 36)
        self.assertEqual((reading.slots[0], reading.slots[8]), ((COBBLE, 5), (TORCH, 1)))
        self.assertEqual((reading.slots[9], reading.slots[35]), ((IRON, 12), (COAL, 3)))
        self.assertEqual(reading.offhand, (STICK, 2))
        self.assertIsNone(reading.selected)
        self.assertTrue(reading.session_id)
        self.assertGreater(reading.at, 0)
        # une touche d'inventaire, un Échap : deux impulsions complètes, rien d'autre, tout relâché, vue de jeu rendue
        self.assertEqual(self.codes, [0x12, ESCAPE])
        self.assertEqual([e for e in self.keys() if e[2] is False], [("key", 0x12, False), ("key", ESCAPE, False)])
        self.assertEqual([e for e in self.inputs() if e[0] != "key"], [])
        self.assertTrue(self.source.world)
        self.assertReleased()
        journal = self.journal()
        self.assertEqual([r for k, r in journal if k == "input"], ["open_inventory", "close_inventory"])
        self.assertIn(("verification", "open_proven"), journal)
        self.assertIn(("verification", "close_proven"), journal)

    def test_empty_and_unidentified_cells(self):
        self.build(inventory={HOTBAR0: (COBBLE, 5), MAIN0: ("minecraft:gold_ingot", 4)})
        reading = self.read()
        self.assertEqual(reading.slots[0], (COBBLE, 5))
        self.assertIsNone(reading.slots[1])  # vide prouvée
        self.assertIs(reading.slots[9], False)  # objet inconnu du lecteur : jamais deviné

    def test_a_new_unidentified_cell_is_named_by_its_tooltip(self):
        """Vu en jeu : la texture animée de la prismarine n'a pas de gabarit ; le gain restait sans preuve."""
        control = self.build(inventory={HOTBAR0: (COBBLE, 5), MAIN0: ("minecraft:gold_ingot", 4)})
        tooltip = SimpleNamespace(ok=True, value="Gold Ingot")
        control._item_names = lambda: SimpleNamespace(ids=lambda name: {"Gold Ingot": ("minecraft:gold_ingot",)}[name])
        hovered = []

        def hover(index, *, read):
            hovered.append(index)
            return SimpleNamespace(status="done", tooltip=tooltip, read=read)
        control.hover_slot = hover
        seen = read_player(control, "full")
        self.assertEqual((seen.slots[9], hovered), (False, []))  # sans lecture d'avant : rien n'est survolé
        self.assertIs(read_player(control, "full", seen).slots[9], False)  # déjà illisible avant : inutile
        before = replace(seen, slots=(None,) * 36)
        self.assertEqual(read_player(control, "full", before).slots[9], ("minecraft:gold_ingot", 4))
        self.assertEqual(hovered, [MAIN0])
        tooltip.ok = False
        self.assertIs(read_player(control, "full", before).slots[9], False)
        self.assertTrue(self.source.world)
        self.assertReleased()

    def test_through_the_goal_environment(self):
        control = self.build()
        env = ScreenGoalEnv(mock.Mock(config=None), control)
        self.assertEqual(env.read_player("full").slots[0], (COBBLE, 5))
        self.assertEqual(env.read_player("hotbar").source, "hotbar")

    def test_the_last_full_reading_is_the_series_reference_until_the_inventory_may_change(self):
        control = self.build()
        env = ScreenGoalEnv(mock.Mock(config=None), control)
        self.assertIsNone(env.known_inventory())
        full = env.read_player("full")
        self.assertIs(env.known_inventory(), full)
        env.read_player("hotbar")  # la barre ne remplace jamais la référence complète
        self.assertIs(env.known_inventory(), full)
        for neutral in ("walk_segment", "break_block", "select_hotbar"):
            self.assertIn(neutral, INVENTORY_NEUTRAL)
        self.assertNotIn("place_block", INVENTORY_NEUTRAL)
        self.assertNotIn("transfer_exact", INVENTORY_NEUTRAL)
        control.last_inventory = full
        with contextlib.suppress(Exception):  # une action qui change les quantités : la référence tombe, même en échec
            control.execute(mock.Mock(label="transfer_exact", target=None), mock.Mock())
        self.assertIsNone(env.known_inventory())
        control.last_inventory = full
        env.forget_inventory()
        self.assertIsNone(env.known_inventory())


class TestMapping(unittest.TestCase):
    def test_menu_indices_map_to_the_player_order(self):
        contents = [("x", n) if n in (*ROLES[Interface.INVENTORY]["player_hotbar"],
                                      *ROLES[Interface.INVENTORY]["player_main"]) else None for n in range(46)]
        contents[10] = False
        cells = player_cells(tuple(contents))
        self.assertEqual(len(cells), 36)
        self.assertEqual(cells[:9], tuple(("x", n) for n in range(37, 46)))  # 0 à 8 : barre rapide
        self.assertIs(cells[9], False)  # 9 : première case de l'inventaire principal (menu 10)
        self.assertEqual(cells[10:], tuple(("x", n) for n in range(11, 37)))
        self.assertNotIn(("x", 9), cells)  # la main secondaire n'est pas une case du joueur
        self.assertEqual(player_cells((None,) * 46), (None,) * 36)


def _field(value, ok=True):
    from types import SimpleNamespace

    return SimpleNamespace(ok=ok, value=value)


class TestHotbarSource(unittest.TestCase):
    """``read_player("hotbar")`` : barre lue par ``minecraftia.hotbar`` (lot monde-barre-rapide), sans entrée."""

    def control(self, interface, hotbar):
        from types import SimpleNamespace

        observation = SimpleNamespace(interface=_field(interface), captured_at=12.0, session_id="s1")
        control = mock.Mock()
        control._read_for_maintenance.return_value = SimpleNamespace(observation=observation, hotbar=hotbar)
        return control

    @staticmethod
    def hotbar(cells, selected=2):
        from types import SimpleNamespace

        slots = []
        for index, cell in enumerate(cells):
            if cell is False:
                slots.append(SimpleNamespace(index=index, item=_field(None, False), count=_field(None, False)))
            elif cell is None:
                slots.append(SimpleNamespace(index=index, item=_field(None), count=_field(None)))
            else:
                slots.append(SimpleNamespace(index=index, item=_field(cell[0]), count=_field(cell[1], cell[1] > 0)))
        return SimpleNamespace(selected=_field(selected), slots=tuple(slots))

    def test_cells_of_the_hotbar_are_never_guessed(self):
        from runtime.screen_inventory import hotbar_cells

        bar = self.hotbar([(COBBLE, 3), None, False, (TORCH, 0), None, None, None, None, None])
        self.assertEqual(hotbar_cells(bar)[:4], ((COBBLE, 3), None, False, False))  # quantité illisible : inconnue

    def test_a_world_view_gives_a_hotbar_reading_without_input(self):
        control = self.control(Interface.WORLD, self.hotbar([(COBBLE, 3)] + [None] * 8))
        reading = read_player(control, "hotbar")
        self.assertEqual((reading.source, reading.slots[0], reading.slots[1], reading.selected),
                         ("hotbar", (COBBLE, 3), None, 2))
        self.assertTrue(all(cell is False for cell in reading.slots[9:]))
        self.assertIs(reading.offhand, False)
        control.inputs.run.assert_not_called()

    def test_outside_the_world_view_or_without_hotbar_it_is_unavailable(self):
        for control in (self.control(Interface.INVENTORY, self.hotbar([None] * 9)),
                        self.control(Interface.WORLD, None)):
            with self.assertRaises(Uncertain) as raised:
                read_player(control, "hotbar")
            self.assertEqual(raised.exception.code, "hotbar_unavailable")
            control.inputs.run.assert_not_called()


class TestRefusals(InventoryCase):
    def test_hotbar_is_read_in_the_world_view_without_input(self):
        self.build()
        reading = self.read("hotbar")
        self.assertEqual(reading.source, "hotbar")
        self.assertTrue(all(cell is False for cell in reading.slots[9:]))  # inventaire principal non lu
        self.assertTrue(all(cell is False or cell is None or isinstance(cell, tuple) for cell in reading.slots[:9]))
        self.assertEqual(self.inputs(), [])

    def test_starting_outside_the_game_view_sends_nothing(self):
        self.build(world=False)
        with self.assertRaises(Uncertain) as raised:
            self.read()
        self.assertEqual(raised.exception.code, "not_in_world")
        self.assertEqual(self.inputs(), [])

    def test_a_pending_effect_or_a_suspension_sends_nothing(self):
        control = self.build()
        control.suspended = "park:stopped"
        with self.assertRaises(Uncertain) as raised:
            self.read()
        self.assertEqual(raised.exception.code, "suspended")
        control.suspended, control.stack_pending = None, object()
        with self.assertRaises(Uncertain) as raised:
            self.read()
        self.assertEqual(raised.exception.code, "pending")
        self.assertEqual(self.inputs(), [])

    def test_a_window_out_of_focus_sends_nothing(self):
        self.build()
        self.desktop.lost_focus_at = 0.0
        with self.assertRaises(Uncertain):
            self.read()
        self.assertEqual(self.keys(), [])

    def test_an_unbound_shortcut_sends_nothing(self):
        control = self.build()
        control.observer.profile = fx.options_profile("options_truncated.txt")
        with self.assertRaises(Uncertain):
            self.read()
        self.assertEqual(self.inputs(), [])

    def test_the_menu_not_opening_is_uncertain_and_nothing_else_is_sent(self):
        self.build(opens=False)
        with self.assertRaises(Uncertain) as raised:
            self.read()
        self.assertEqual(raised.exception.code, "inventory_not_opened")
        self.assertEqual(self.codes, [0x12])  # une seule touche, jamais renvoyée ni suivie d'Échap
        self.assertReleased()


class TestFailures(InventoryCase):
    def test_an_unreadable_menu_is_closed_with_proof_then_reported(self):
        self.build()
        with mock.patch.object(Batch, "read_parked", side_effect=InputRefused("read_failed", "illisible")):
            with self.assertRaises(Uncertain) as raised:
                self.read()
        self.assertEqual(raised.exception.code, "inventory_unreadable")
        self.assertEqual(self.codes, [0x12, ESCAPE])
        self.assertTrue(self.source.world)
        self.assertReleased()

    def test_an_unproven_closing_says_the_menu_may_be_open_and_tries_once(self):
        self.build(closes=False)
        with self.assertRaises(Uncertain) as raised:
            self.read()
        error = raised.exception
        self.assertEqual(error.code, "inventory_left_open")
        self.assertIn("resté ouvert", str(error))
        self.assertEqual(self.codes, [0x12, ESCAPE])  # un seul Échap : jamais de renvoi
        self.assertFalse(self.source.world)
        self.assertReleased()

    def test_unreadable_then_unclosable_is_left_open(self):
        self.build(closes=False)
        with mock.patch.object(Batch, "read_parked", side_effect=InputRefused("read_failed", "illisible")):
            with self.assertRaises(Uncertain) as raised:
                self.read()
        self.assertEqual(raised.exception.code, "inventory_left_open")
        self.assertEqual(self.codes.count(ESCAPE), 1)

    def test_emergency_stop_between_steps_sends_nothing_more(self):
        self.build()
        real = Batch.read_parked

        def stop_after_read(batch, **options):
            result = real(batch, **options)
            self.desktop.stop_file = True
            return result
        with mock.patch.object(Batch, "read_parked", autospec=True, side_effect=stop_after_read):
            with self.assertRaises(Stopped) as raised:
                self.read()
        self.assertIn("resté ouvert", str(raised.exception))
        self.assertEqual(self.codes, [0x12])  # aucun Échap après l'arrêt
        self.assertTrue(self.control.suspended.startswith("read_player"))
        self.assertReleased()

    def test_emergency_stop_before_the_first_input_leaves_no_trace_of_an_open_menu(self):
        self.build()
        self.desktop.stop_file = True
        with self.assertRaises(Stopped) as raised:
            self.read()
        self.assertNotIn("ouvert", str(raised.exception))
        self.assertEqual(self.inputs(), [])

    def test_focus_lost_between_steps_leaves_the_menu_open_without_a_blind_escape(self):
        self.build()
        real = Batch.read_parked

        def lose_focus_after_read(batch, **options):
            result = real(batch, **options)
            self.desktop.lost_focus_at = self.control.inputs.clock()
            return result
        with mock.patch.object(Batch, "read_parked", autospec=True, side_effect=lose_focus_after_read):
            with self.assertRaises(Uncertain) as raised:
                self.read()
        self.assertEqual(raised.exception.code, "inventory_left_open")
        self.assertEqual(self.codes.count(ESCAPE), 0)  # la garde refuse avant toute entrée : aucun Échap à l'aveugle
        self.assertFalse(self.source.world)
        self.assertReleased()

    def test_a_failing_escape_release_is_released_and_the_closing_is_still_proven(self):
        self.build()
        calls = self.desktop.calls
        self.desktop.fail_on = calls + 3  # ouverture : appui, relâchement ; Échap : appui (0), relâchement (1)
        self.desktop.fail_mode = "before"
        result = None
        try:
            result = self.read()
        except Uncertain as error:
            self.assertIn(error.code, ("inventory_left_open", "inventory_unreadable"))
        self.assertReleased()
        self.assertEqual(self.codes.count(ESCAPE), 1)
        if result is not None:
            self.assertEqual(result.source, "full")

    def test_a_failing_open_press_is_released(self):
        self.build()
        self.desktop.fail_on = 0
        with self.assertRaises(Uncertain):
            self.read()
        self.assertReleased()
        self.assertEqual(self.codes.count(ESCAPE), 0 if self.source.world else 1)


class TestBindings(InventoryCase):
    def test_qwerty_inventory_key_is_read_from_the_profile(self):
        self.build()
        self.read()
        self.assertEqual(self.codes[0], 0x12)  # E

    def test_a_remapped_inventory_key_is_followed(self):
        self.build(profile=fx.options_profile("options_azerty_remapped.txt"))
        self.read()
        self.assertEqual(self.codes[0], 0x17)  # I, d'après le fichier d'options
        self.assertEqual(self.codes[1], ESCAPE)


if __name__ == "__main__":
    unittest.main()
