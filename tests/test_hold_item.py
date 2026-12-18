"""``hold_item`` (docs/monde-barre-rapide.md, lot D) : capacité interne du moteur et exécution par ``ScreenControl``,
**en simulation** (bureau, source de trames et observateur simulés ; aucune entrée réelle).

L'observateur simulé rend des lectures de vue de jeu (barre lue par le vrai ``plan_hold``) et d'inventaire ; la lecture
garée du menu et la prise-pose de la pile (``split_slots``, qualifiées par ``tests/test_screen_batch.py``) sont
remplacées par des doublures qui suivent les règles du jeu ; un essai de bout en bout sur le banc d'inventaire réel
vérifie que la pile entière rejoint bien une case de la barre."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import (
    HOLD_CLOSE_SETTLE,
    INTERNAL_QUALIFIED,
    INVENTORY_SETTLE,
    SESSION_QUALIFICATION,
    ScreenControl,
)

import screen_fixtures as fx
from minecraftia.block_tools import BlockTags
from minecraftia.engine import INTERNAL_RULES, RULES, Engine
from minecraftia.hotbar import HOTBAR_MENU_OFFSET
from minecraftia.menu_roles import slot_indices
from minecraftia.navigation import Action
from minecraftia.screen_actions import SHEETS, make_planner
from minecraftia.screen_input import DEFAULT_FIXED_KEYS, InputRefused
from minecraftia.screen_observation import Interface
from minecraftia.simulation import Simulation
from minecraftia.state import Config, Uncertain
from test_hold_plan import hotbar as hotbar_reading
from test_hold_plan import menu as menu_reading

CONFIG = Config.load(ROOT / "config.example.json")
QWERTY = fx.options_profile("options_default_qwerty.txt")
AZERTY = fx.options_profile("options_azerty_remapped.txt")
TRUNCATED = fx.options_profile("options_truncated.txt")
NUMBER_ROW = {slot: 2 + slot for slot in range(9)}
MAIN = slot_indices(Interface.INVENTORY, "player_main")
INVENTORY_KEY = dict(QWERTY.key_codes.value)["key.inventory"]
ESCAPE_KEY = DEFAULT_FIXED_KEYS.code("escape")
TORCH, SWORD = "minecraft:torch", "minecraft:iron_sword"
WOOD_PICK, DIAMOND_PICK = "minecraft:wooden_pickaxe", "minecraft:diamond_pickaxe"
TAGS = BlockTags(blocks={"minecraft:mineable/pickaxe": frozenset({"minecraft:stone"}),
                         "minecraft:mineable/shovel": frozenset({"minecraft:dirt"})}, items={})


class HoldWorld:
    """Observateur simulé : vue de jeu ou inventaire. ``bar`` : contenu réel des neuf cases ; ``hidden`` : cases que la
    vue de jeu ne sait pas identifier (fond translucide) ; ``main`` : ``{indice du menu: objet}`` ; ``carried`` : pile
    portée au curseur."""

    def __init__(self, simulation, clock, *, bar, hidden=(), main=None, selected=0, carried=False, open_works=True,
                 close_works=True, select_works=True):
        self.simulation, self.clock = simulation, clock
        self.bar, self.hidden, self.main, self.selected, self.carried = list(bar), set(hidden), dict(main or {}), \
            selected, carried
        self.open_works, self.close_works, self.select_works = open_works, close_works, select_works
        self.view, self.profile = Interface.WORLD, QWERTY
        self.capabilities, self.last_read, self.sleeps, self.numbers_in_menu = ("look",), None, [], []

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.clock.advance(seconds)

    def guard(self):
        self.simulation.guard()

    def on_input(self, event):
        if event[0] != "key" or not event[2]:
            return
        code = event[1]
        if code == INVENTORY_KEY and self.view is Interface.WORLD and self.open_works:
            self.view = Interface.INVENTORY
        elif code == ESCAPE_KEY and self.view is Interface.INVENTORY and self.close_works:
            self.view = Interface.WORLD
        elif code in NUMBER_ROW.values():
            if self.view is not Interface.WORLD:
                self.numbers_in_menu.append(code)
            elif self.select_works:
                self.selected = code - 2

    def _read(self, observation):
        world = self.view is Interface.WORLD
        seen = ["?" if i in self.hidden else item for i, item in enumerate(self.bar)]
        bar = [item for item in seen]
        interface = SimpleNamespace(ok=True, value=self.view)
        read = SimpleNamespace(
            observation=SimpleNamespace(interface=interface, seq=observation.tick, captured_at=observation.captured_at,
                                        menu=None if world else menu_reading(self.main, self.bar)),
            hud=SimpleNamespace(selected=SimpleNamespace(ok=True, value=self.selected)),
            hotbar=hotbar_reading(bar, self.selected) if world else None)
        self.last_read = read
        return read

    def observe(self):
        observation = self.simulation.observe()
        self._read(observation)
        return observation

    def observe_report(self, park=None, *, not_before=0.0, **_):
        return self._read(self.simulation.observe())


class HoldControl(ScreenControl):
    """``ScreenControl`` dont la lecture garée du menu et la prise-pose de la pile suivent le monde simulé."""

    split_result = None  # ``SimpleNamespace`` imposé (échec simulé) ; ``None`` : les règles du jeu

    def _hold_read_menu(self, floor):
        read = self._read_for_maintenance(not_before=floor)
        if read.observation.interface.value is not Interface.INVENTORY:
            raise InputRefused("interface_unconfirmed", "Interface de fabrication ou de conteneur non confirmée.")
        return read, SimpleNamespace(kind=Interface.INVENTORY, cursor_empty=not self.observer.carried)

    def split_slots(self, source, quantity, destinations):
        self.splits = getattr(self, "splits", [])
        self.splits.append((source, quantity, tuple(destinations)))
        if self.split_result is not None:
            return self.split_result
        world = self.observer
        if source >= HOTBAR_MENU_OFFSET:  # rangement d'une case de la barre dans l'inventaire principal
            slot = source - HOTBAR_MENU_OFFSET
            world.main[destinations[0]], world.bar[slot] = world.bar[slot], None
            return SimpleNamespace(status="done", reason="split_done", detail="", clicks=2)
        item, target = world.main.pop(source), destinations[0] - HOTBAR_MENU_OFFSET
        world.bar[target] = item
        return SimpleNamespace(status="done", reason="split_done", detail="", clicks=2)


class HoldCase(unittest.TestCase):
    def build(self, *, profile=QWERTY, bar=None, hidden=(), main=None, selected=0, internal=("hold_item",), tags=TAGS,
              **world_options):
        self.clock = fx.RealClock()
        self.log = []
        self.desktop = fx.FakeDesktop(self.clock, log=self.log)
        source = fx.FakeFrameSource(self.clock, fx.black_frame(), age=0.0, log=self.log)
        self.simulation = Simulation(CONFIG, "normal", lambda: False)
        self.world = HoldWorld(self.simulation, self.clock, bar=bar or [None] * 9, hidden=hidden, main=main,
                               selected=selected, **world_options)
        self.world.profile = profile
        self.desktop.on_input = self.world.on_input
        inputs = fx.screen_inputs(self.desktop, source, clock=self.clock)
        self.control = HoldControl(self.world, inputs, internal=internal, max_rereads=2, reread_delay=0.01)
        self.control.tag_source = (lambda: tags) if not isinstance(tags, Exception) else self._raise(tags)
        self.engine = Engine(CONFIG, self.control)
        return self.engine

    @staticmethod
    def _raise(error):
        def fail():
            raise error
        return fail

    def presses(self):
        return [event[1] for event in self.log if event[0] == "key" and event[2]]

    def keys(self):
        return [event for event in self.log if event[0] == "key"]

    def hold(self, **args):
        return self.engine.propose("hold_item", args, self.engine.observe(), internal=True)

    def assertNothingPressed(self):
        self.assertEqual(self.keys(), [])
        self.assertEqual(self.desktop.down, set())

    def assertClean(self):
        self.assertEqual(self.world.numbers_in_menu, [])  # Q8 : jamais de touche numérique sous un menu
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.control.inputs.holds.owned(), ())


class TestDeclaration(HoldCase):
    def test_qualification_is_declared_simulation_only(self):
        self.assertIn("hold_item", INTERNAL_QUALIFIED)
        self.assertIn("simulation seulement", SESSION_QUALIFICATION["hold_item"])
        self.assertGreater(INVENTORY_SETTLE, 0)
        self.assertGreater(HOLD_CLOSE_SETTLE, 0)

    def test_internal_only_never_in_the_manager_catalogue(self):
        self.build(bar=[TORCH] + [None] * 8)
        self.engine.observe()
        self.assertNotIn("hold_item", [entry["name"] for entry in self.engine.capabilities()])
        self.assertNotIn("hold_item", RULES)
        entry, = (e for e in self.engine.internal_capabilities() if e["name"] == "hold_item")
        self.assertEqual(entry["parameters"]["required"], [])
        self.assertEqual(sorted(entry["parameters"]["properties"]), ["for_block", "free_slot", "item"])
        refused_call = self.engine.propose("hold_item", {"item": TORCH}, self.engine.observe())
        self.assertEqual(refused_call["status"], "refused")
        self.assertNothingPressed()

    def test_an_unqualified_session_does_not_offer_it(self):
        self.build(internal=(), bar=[TORCH] + [None] * 8)
        self.assertEqual(self.hold(item=TORCH)["status"], "refused")
        self.assertNothingPressed()

    def test_the_sheet_is_internal_and_matches_the_rules(self):
        sheet = SHEETS["hold_item"]
        self.assertEqual(sheet.category, "internal")
        self.assertEqual(sheet.parameters, INTERNAL_RULES["hold_item"][1])
        self.assertIn("jamais la molette", sheet.limits["wheel"])

    def test_the_inventory_key_comes_from_the_profile_never_from_a_default(self):
        action = Action("open_inventory", seconds=0.0)
        plan = make_planner(QWERTY)(action)
        self.assertEqual((plan.label, plan.steps[0].code), ("open_inventory", INVENTORY_KEY))
        self.assertEqual(make_planner(AZERTY)(action).steps[0].code, dict(AZERTY.key_codes.value)["key.inventory"])
        with self.assertRaises(InputRefused) as caught:
            make_planner(TRUNCATED)(action)
        self.assertEqual(caught.exception.code, "unknown_binding")

    def test_exactly_one_of_item_and_for_block(self):
        self.build(bar=[TORCH] + [None] * 8)
        for args in ({}, {"item": TORCH, "for_block": "minecraft:stone"}, {"item": "torch"}, {"item": 3},
                     {"for_block": "STONE"}, {"item": TORCH, "x": 1}):
            with self.subTest(args=args):
                self.assertEqual(self.hold(**args)["status"], "refused")
        self.assertNothingPressed()


class TestInView(HoldCase):
    def test_already_in_hand_sends_nothing_and_is_confirmed(self):
        self.build(bar=[None, None, TORCH] + [None] * 6, selected=2)
        result = self.hold(item=TORCH)
        self.assertEqual(result["status"], "confirmed", result)
        self.assertNothingPressed()
        self.assertIsNone(self.engine.pending)

    def test_an_item_in_the_hotbar_is_selected_by_its_key_only(self):
        self.build(profile=AZERTY, bar=[None] * 5 + [TORCH] + [None] * 3, selected=1)
        result = self.hold(item=TORCH)
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(self.presses(), [NUMBER_ROW[5]])
        self.assertEqual(self.world.selected, 5)
        self.assertClean()

    def test_the_tool_for_a_block_is_the_best_ranked_one(self):
        self.build(bar=[WOOD_PICK, SWORD, DIAMOND_PICK] + [None] * 6, selected=0)
        result = self.hold(for_block="minecraft:stone")
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(self.presses(), [NUMBER_ROW[2]])

    def test_tags_that_cannot_be_read_refuse_without_input(self):
        self.build(bar=[WOOD_PICK] + [None] * 8, tags=Uncertain("jar introuvable"))
        result = self.hold(for_block="minecraft:stone")
        self.assertEqual(result["status"], "refused", result)
        self.assertNothingPressed()

    def test_no_suitable_tool_refuses_after_reading_the_inventory(self):
        # la barre lue sans outil ne suffit pas : l'outil peut être dans l'inventaire principal (lu puis refermé)
        self.build(bar=[SWORD] * 9)
        result = self.hold(for_block="minecraft:stone")
        self.assertEqual(result["status"], "refused", result)
        self.assertIn("no_suitable_tool", result["reason"])
        self.assertEqual(self.presses(), [INVENTORY_KEY, ESCAPE_KEY])
        self.assertEqual(self.world.view, Interface.WORLD)

    def test_an_item_absent_from_the_bar_is_searched_in_the_inventory_before_refusing(self):
        self.build(bar=[SWORD] + [None] * 8)
        result = self.hold(item=TORCH)
        self.assertEqual(result["status"], "refused", result)
        self.assertIn("item_not_found", result["reason"])
        self.assertEqual(self.presses(), [INVENTORY_KEY, ESCAPE_KEY])
        self.assertEqual(self.world.view, Interface.WORLD)

    def test_a_missing_effect_is_uncertain_and_never_resent(self):
        self.build(bar=[None, TORCH] + [None] * 7, select_works=False)
        result = self.hold(item=TORCH)
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"))
        self.assertEqual(self.presses(), [NUMBER_ROW[1]])
        self.assertEqual(self.hold(item=TORCH)["status"], "refused")  # effet en attente : réconcilier d'abord
        self.assertEqual(self.presses(), [NUMBER_ROW[1]])

    def test_unknown_shortcuts_refuse_without_input(self):
        self.build(profile=TRUNCATED, bar=[None, TORCH] + [None] * 7)
        self.assertEqual(self.hold(item=TORCH)["status"], "refused")
        self.assertNothingPressed()

    def test_under_a_menu_already_open_nothing_is_sent(self):
        self.build(bar=[TORCH] + [None] * 8)
        self.engine.observe()
        self.world.view = Interface.CHEST
        result = self.engine.propose("hold_item", {"item": TORCH}, self.engine.observe(), internal=True)
        self.assertEqual(result["status"], "refused", result)
        self.assertNothingPressed()


class TestThroughTheInventory(HoldCase):
    def test_a_stack_in_the_main_inventory_is_moved_closed_over_and_selected(self):
        self.build(bar=[SWORD] + [None] * 8, hidden=range(9), main={14: TORCH}, selected=0)
        result = self.hold(item=TORCH)
        self.assertEqual(result["status"], "confirmed", result)
        # ouverture, fermeture, puis la touche de la case : la première case vide est la 1 (la case 0 porte l'épée)
        self.assertEqual(self.presses(), [INVENTORY_KEY, ESCAPE_KEY, NUMBER_ROW[1]])
        self.assertEqual(self.control.splits, [(14, 3, (HOTBAR_MENU_OFFSET + 1,))])
        self.assertEqual((self.world.bar[1], self.world.selected, self.world.view), (TORCH, 1, Interface.WORLD))
        self.assertNotIn(14, self.world.main)
        self.assertClean()
        self.assertIsNone(self.engine.pending)

    def test_the_selected_slot_is_the_destination_when_empty_and_nothing_is_pressed_to_select(self):
        self.build(bar=[None] * 9, hidden=range(9), main={14: TORCH}, selected=4)
        result = self.hold(item=TORCH)
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(self.control.splits[0][2], (HOTBAR_MENU_OFFSET + 4,))
        self.assertEqual(self.presses(), [INVENTORY_KEY, ESCAPE_KEY])

    def test_the_menu_hotbar_identifies_an_item_hidden_in_the_world_view(self):
        self.build(bar=[None, None, TORCH] + [None] * 6, hidden=range(9), selected=0)
        result = self.hold(item=TORCH)
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(self.presses(), [INVENTORY_KEY, ESCAPE_KEY, NUMBER_ROW[2]])
        self.assertFalse(hasattr(self.control, "splits"))
        self.assertClean()

    def test_the_tool_for_a_block_can_come_from_the_inventory(self):
        self.build(bar=[WOOD_PICK] + [None] * 8, hidden=(0,), main={20: DIAMOND_PICK}, selected=0)
        result = self.hold(for_block="minecraft:stone")
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(self.control.splits[0][0], 20)
        self.assertEqual(self.world.selected, 1)

    def test_a_full_hotbar_refuses_after_closing_the_menu_it_opened(self):
        self.build(bar=[SWORD] * 9, hidden=range(9), main={14: TORCH})
        result = self.hold(item=TORCH)
        self.assertEqual(result["status"], "refused", result)
        self.assertIn("hotbar_full", result["reason"])
        self.assertEqual(self.presses(), [INVENTORY_KEY, ESCAPE_KEY])
        self.assertEqual(self.world.view, Interface.WORLD)
        self.assertFalse(hasattr(self.control, "splits"))
        self.assertIsNone(self.engine.pending)
        self.assertClean()

    def test_an_item_absent_from_the_whole_inventory_refuses_after_closing(self):
        self.build(bar=[SWORD] + [None] * 8, hidden=range(9), main={14: SWORD})
        result = self.hold(item=TORCH)
        self.assertEqual(result["status"], "refused", result)
        self.assertIn("item_not_found", result["reason"])
        self.assertEqual(self.presses(), [INVENTORY_KEY, ESCAPE_KEY])
        self.assertEqual(self.world.view, Interface.WORLD)

    def test_a_carried_stack_is_never_dropped(self):
        self.build(bar=[None] * 9, hidden=range(9), main={14: TORCH}, carried=True)
        result = self.hold(item=TORCH)
        self.assertEqual(result["status"], "refused", result)
        self.assertIn("carried_stack", result["reason"])
        self.assertEqual(self.presses(), [INVENTORY_KEY])  # ni Échap, ni clic : la pile reste au joueur
        self.assertFalse(hasattr(self.control, "splits"))
        self.assertEqual(self.world.view, Interface.INVENTORY)

    def test_an_inventory_that_never_opens_is_uncertain_and_closes_nothing(self):
        self.build(bar=[None] * 9, hidden=range(9), main={14: TORCH}, open_works=False)
        result = self.hold(item=TORCH)
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"))
        self.assertEqual(self.presses(), [INVENTORY_KEY])  # jamais Échap en vue de jeu : ouvrirait la pause
        self.assertEqual(self.hold(item=TORCH)["status"], "refused")
        self.assertEqual(self.presses(), [INVENTORY_KEY])

    def test_an_unproven_move_is_uncertain_and_resends_nothing(self):
        self.build(bar=[None] * 9, hidden=range(9), main={14: TORCH})
        self.control.split_result = SimpleNamespace(status="unresolved", reason="no_proof", detail="", clicks=2)
        result = self.hold(item=TORCH)
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"))
        self.assertEqual(self.presses(), [INVENTORY_KEY])  # ni fermeture ni choix de case
        self.assertEqual(len(self.control.splits), 1)
        self.assertEqual(self.hold(item=TORCH)["status"], "refused")
        self.assertEqual(len(self.control.splits), 1)
        self.assertClean()

    def test_a_restored_state_closes_the_menu_and_stays_uncertain(self):
        self.build(bar=[None] * 9, hidden=range(9), main={14: TORCH})
        self.control.split_result = SimpleNamespace(status="restored", reason="restored", detail="", clicks=2)
        result = self.hold(item=TORCH)
        self.assertEqual(result["status"], "uncertain", result)
        self.assertEqual(self.presses(), [INVENTORY_KEY, ESCAPE_KEY])
        self.assertEqual(self.world.view, Interface.WORLD)

    def test_a_refused_move_without_a_click_closes_and_refuses(self):
        self.build(bar=[None] * 9, hidden=range(9), main={14: TORCH})
        self.control.split_result = SimpleNamespace(status="refused", reason="destination_other_item", detail="",
                                                    clicks=0)
        result = self.hold(item=TORCH)
        self.assertEqual(result["status"], "refused", result)
        self.assertEqual(self.presses(), [INVENTORY_KEY, ESCAPE_KEY])
        self.assertEqual(self.world.view, Interface.WORLD)

    def test_a_closing_that_is_not_proven_is_uncertain_and_selects_nothing(self):
        self.build(bar=[SWORD] + [None] * 8, hidden=range(9), main={14: TORCH}, close_works=False)
        result = self.hold(item=TORCH)
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"))
        self.assertEqual(self.presses(), [INVENTORY_KEY, ESCAPE_KEY])  # aucun renvoi d'Échap, aucune touche de case
        self.assertClean()

    def test_the_final_selection_is_proven_by_a_later_reading(self):
        self.build(bar=[SWORD] + [None] * 8, hidden=range(9), main={14: TORCH}, select_works=False)
        result = self.hold(item=TORCH)
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"))
        self.assertEqual(self.presses(), [INVENTORY_KEY, ESCAPE_KEY, NUMBER_ROW[1]])


class TestFullHotbar(HoldCase):
    """QB2 : barre pleine. Le moteur refuse ``hotbar_full`` en donnant le contenu des cases ; l'agent local désigne
    la case à libérer (``free_slot``) et la relance : sa pile est rangée dans l'inventaire principal, vérifiée par
    lecture."""

    def test_a_full_hotbar_refusal_tells_the_local_agent_the_slots_and_the_way_out(self):
        self.build(bar=[SWORD] * 9, hidden=range(9), main={14: TORCH})
        result = self.hold(item=TORCH)
        self.assertEqual(result["status"], "refused", result)
        self.assertIn("hotbar_full", result["reason"])
        self.assertIn("free_slot", result["reason"])
        self.assertIn(f"0 {SWORD} ; 1 {SWORD}", result["reason"])
        # Refus structuré additif (QB2) : les neuf cases traversent l'engine, le texte reste inchangé.
        self.assertEqual(result["hotbar"]["reason"], "hotbar_full")
        self.assertEqual(result["hotbar"]["slots"], [SWORD] * 9)

    def test_the_chosen_slot_is_freed_then_the_item_is_selected(self):
        self.build(bar=[SWORD, "minecraft:dirt"] + [SWORD] * 7, hidden=range(9), main={14: TORCH}, selected=0)
        result = self.hold(item=TORCH, free_slot=1)
        self.assertEqual(result["status"], "confirmed", result)
        first_empty = min(i for i in MAIN if i != 14)
        self.assertEqual(self.control.splits, [(HOTBAR_MENU_OFFSET + 1, 3, (first_empty,)),
                                               (14, 3, (HOTBAR_MENU_OFFSET + 1,))])
        self.assertEqual((self.world.bar[1], self.world.main[first_empty]), (TORCH, "minecraft:dirt"))
        self.assertEqual((self.world.selected, self.world.view), (1, Interface.WORLD))
        self.assertEqual(self.presses(), [INVENTORY_KEY, ESCAPE_KEY, NUMBER_ROW[1]])
        self.assertClean()
        self.assertIsNone(self.engine.pending)

    def test_the_chosen_slot_is_validated_by_the_engine(self):
        self.build(bar=[SWORD] * 9, hidden=range(9), main={14: TORCH})
        for bad in (9, -1, "1", True):
            with self.subTest(slot=bad):
                self.assertEqual(self.hold(item=TORCH, free_slot=bad)["status"], "refused")
        self.assertNothingPressed()

    def test_an_inventory_without_room_refuses_after_closing(self):
        main = {i: SWORD for i in MAIN}
        main[14] = TORCH
        self.build(bar=[SWORD] * 9, hidden=range(9), main=main)
        result = self.hold(item=TORCH, free_slot=0)
        self.assertEqual(result["status"], "refused", result)
        self.assertIn("inventory_full", result["reason"])
        self.assertEqual(self.presses(), [INVENTORY_KEY, ESCAPE_KEY])
        self.assertEqual(self.world.view, Interface.WORLD)
        self.assertFalse(hasattr(self.control, "splits"))
        self.assertClean()

    def test_an_unproven_eviction_is_uncertain_and_never_resent(self):
        self.build(bar=[SWORD] * 9, hidden=range(9), main={14: TORCH})
        self.control.split_result = SimpleNamespace(status="unresolved", reason="no_proof", detail="", clicks=2)
        result = self.hold(item=TORCH, free_slot=3)
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"))
        self.assertEqual(len(self.control.splits), 1)  # la pile voulue n'est pas déplacée sur un état non prouvé
        self.assertEqual(self.presses(), [INVENTORY_KEY])
        self.assertEqual(self.hold(item=TORCH, free_slot=3)["status"], "refused")
        self.assertEqual(len(self.control.splits), 1)
        self.assertClean()

    def test_a_carried_stack_is_never_dropped_to_make_room(self):
        self.build(bar=[SWORD] * 9, hidden=range(9), main={14: TORCH}, carried=True)
        result = self.hold(item=TORCH, free_slot=0)
        self.assertEqual(result["status"], "refused", result)
        self.assertIn("carried_stack", result["reason"])
        self.assertFalse(hasattr(self.control, "splits"))
        self.assertEqual(self.presses(), [INVENTORY_KEY])


class TestEmptyHand(HoldCase):
    """QB3 : main vide active par défaut, jamais pour un bloc incassable ni sans preuve que le bloc donne son objet."""

    HAND = BlockTags(blocks={**TAGS.blocks,
                             "minecraft:impermeable": frozenset({"minecraft:glass", "minecraft:bedrock"}),
                             "minecraft:wither_immune": frozenset({"minecraft:bedrock"})}, items={})

    def test_the_default_accepts_the_empty_hand_for_a_block_that_drops_without_a_tool(self):
        self.build(bar=[SWORD, None] + [SWORD] * 7, tags=self.HAND, selected=0)
        self.assertTrue(self.control.hold_allow_empty_hand)
        result = self.hold(for_block="minecraft:glass")
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(self.presses(), [NUMBER_ROW[1]])
        self.assertEqual(self.world.selected, 1)

    def test_bedrock_is_never_a_hand_block(self):
        self.build(bar=[SWORD, None] + [SWORD] * 7, tags=self.HAND, selected=0)
        result = self.hold(for_block="minecraft:bedrock")
        self.assertEqual(result["status"], "refused", result)
        self.assertIn("no_suitable_tool", result["reason"])
        self.assertNothingPressed()

    def test_a_full_hotbar_with_a_chosen_slot_makes_room_for_the_empty_hand(self):
        self.build(bar=[SWORD] * 9, hidden=range(9), tags=self.HAND, selected=0)
        result = self.hold(for_block="minecraft:glass", free_slot=2)
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(self.control.splits[0][0], HOTBAR_MENU_OFFSET + 2)
        self.assertIsNone(self.world.bar[2])
        self.assertEqual(self.world.selected, 2)
        self.assertClean()


class TestRealInventoryBench(unittest.TestCase):
    """Le banc d'inventaire réel (lecteur d'images, bureau et jeu simulés) : la pile entière rejoint la barre."""

    def test_split_slots_moves_a_whole_stack_into_a_hotbar_slot(self):
        import crafting_fixtures as cf
        control, source, _, desktop, log = cf.build_bench("inventory", inventory={10: (cf.IRON, 12)})
        result = control.split_slots(10, 12, (HOTBAR_MENU_OFFSET + 3,))
        self.assertEqual((result.status, result.reason), ("done", "split_done"))
        self.assertEqual((source.slots[10], source.slots[HOTBAR_MENU_OFFSET + 3]), (None, (cf.IRON, 12)))
        self.assertEqual([e for e in log if e[0] == "key" and e[1] in NUMBER_ROW.values()], [])
        self.assertEqual(desktop.down, set())


if __name__ == "__main__":
    unittest.main()
