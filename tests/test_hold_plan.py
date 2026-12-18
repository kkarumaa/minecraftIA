"""``plan_hold`` (docs/monde-barre-rapide.md, lot D) : planificateur pur de l'objet tenu, **en simulation** (lectures
construites à la main, aucune entrée)."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.block_tools import BlockTags
from minecraftia.hotbar import HOTBAR_MENU_OFFSET, SLOTS, HoldIntent, HoldPlan, HotbarReading, HotbarSlot, plan_hold
from minecraftia.menu_roles import SLOT_COUNTS, slot_indices
from minecraftia.screen_observation import Field, Interface, Quality, Source
from minecraftia.state import Uncertain

AT = 1.0
STONE_PICK, WOOD_PICK, DIAMOND_PICK = "minecraft:stone_pickaxe", "minecraft:wooden_pickaxe", "minecraft:diamond_pickaxe"
SHOVEL, SWORD, TORCH = "minecraft:iron_shovel", "minecraft:iron_sword", "minecraft:torch"
TAGS = BlockTags(
    blocks={"minecraft:mineable/pickaxe": frozenset({"minecraft:stone", "minecraft:iron_ore"}),
            "minecraft:mineable/shovel": frozenset({"minecraft:dirt"}),
            "minecraft:needs_stone_tool": frozenset({"minecraft:iron_ore"})},
    items={})
# Blocs qui donnent leur objet à main nue d'après les données (connus, sans famille d'outil) et incassables (QB3).
HAND_TAGS = BlockTags(
    blocks={**TAGS.blocks,
            "minecraft:impermeable": frozenset({"minecraft:glass", "minecraft:bedrock"}),
            "minecraft:wither_immune": frozenset({"minecraft:bedrock", "minecraft:barrier"})},
    items={})


def known(value):
    return Field.valid(value, Source.SCREEN, 0.9, AT, "test")


def unknown():
    return Field.unknown(Quality.UNREADABLE, AT, "test")


def hotbar(cells=None, selected=0, *, selected_ok=True):
    """``cells`` : 9 entrées, un objet, ``None`` (vide prouvée) ou ``"?"`` (inconnue)."""
    cells = list(cells or ["?"] * SLOTS)
    slots = tuple(HotbarSlot(i, unknown() if c == "?" else known(c),
                             unknown() if c == "?" else known(None if c is None else 1))
                  for i, c in enumerate(cells))
    chosen = known(selected) if selected_ok else unknown()
    return HotbarReading(chosen, slots, slots[selected].item if selected_ok else unknown())


def menu(main=None, bar=None, kind=Interface.INVENTORY):
    """``main`` : ``{indice du menu: objet}`` ; ``bar`` : 9 entrées (objet, ``None`` vide, ``"?"`` inconnue) ou ``None``
    (barre toute vide). Les autres cases sont vides ; ``"?"`` rend une case inconnue."""
    main, bar = dict(main or {}), list(bar or [None] * SLOTS)
    slots = []
    for index in range(SLOT_COUNTS[Interface.INVENTORY]):
        value = main.get(index, None)
        if index in slot_indices(Interface.INVENTORY, "player_hotbar"):
            value = bar[index - HOTBAR_MENU_OFFSET]
        if value == "?":
            slots.append(SimpleNamespace(index=index, item=unknown(), count=unknown()))
        else:
            slots.append(SimpleNamespace(index=index, item=known(value), count=known(None if value is None else 3)))
    return SimpleNamespace(kind=known(kind), slots=tuple(slots))


class TestIntent(unittest.TestCase):
    def test_exactly_one_of_item_and_for_block(self):
        bar = hotbar([None] * 9)
        for intent in (HoldIntent(), HoldIntent(item=TORCH, for_block="minecraft:stone")):
            with self.subTest(intent=intent), self.assertRaises(Uncertain):
                plan_hold(intent, bar, TAGS)

    def test_a_menu_that_is_not_the_player_inventory_is_uncertain(self):
        with self.assertRaises(Uncertain):
            plan_hold(HoldIntent(item=TORCH), hotbar(), inventory=menu(kind=Interface.CRAFTING))


class TestItem(unittest.TestCase):
    def test_already_in_hand_needs_nothing(self):
        cells = [None] * 9
        cells[3] = TORCH
        self.assertEqual(plan_hold(HoldIntent(item=TORCH), hotbar(cells, selected=3)), HoldPlan("held", TORCH, 3))

    def test_in_the_hotbar_selects_that_slot(self):
        cells = [None] * 9
        cells[5] = TORCH
        self.assertEqual(plan_hold(HoldIntent(item=TORCH), hotbar(cells, selected=1)), HoldPlan("select", TORCH, 5))

    def test_the_first_matching_slot_is_taken(self):
        cells = [None, TORCH, None, TORCH] + [None] * 5
        self.assertEqual(plan_hold(HoldIntent(item=TORCH), hotbar(cells, selected=0)).slot, 1)

    def test_unknown_slots_are_never_the_item_nor_empty(self):
        cells = ["?"] * 9
        cells[2] = None
        plan = plan_hold(HoldIntent(item=TORCH), hotbar(cells, selected=2))
        self.assertEqual((plan.status, plan.reason), ("unknown", "hotbar_unreadable"))
        full = plan_hold(HoldIntent(item=TORCH), hotbar(["?"] * 9, selected_ok=False))
        self.assertEqual((full.status, full.reason), ("unknown", "hotbar_unreadable"))

    def test_everything_read_and_absent_is_item_not_found(self):
        # barre lue sans l'objet, inventaire principal non lu : il faut l'ouvrir avant de conclure
        plan = plan_hold(HoldIntent(item=TORCH), hotbar([SWORD] + [None] * 8))
        self.assertEqual((plan.status, plan.reason), ("unknown", "inventory_needed"))
        bar = [SWORD] + [None] * 8
        with_menu = plan_hold(HoldIntent(item=TORCH), hotbar(bar), inventory=menu({12: SWORD}, bar=bar))
        self.assertEqual((with_menu.status, with_menu.reason), ("unavailable", "item_not_found"))

    def test_the_menu_hotbar_identifies_what_the_world_view_cannot(self):
        bar = [None] * 9
        bar[6] = TORCH
        plan = plan_hold(HoldIntent(item=TORCH), hotbar(["?"] * 9, selected=0), inventory=menu(bar=bar))
        self.assertEqual(plan, HoldPlan("select", TORCH, 6))  # indice du menu 43 - 37

    def test_the_menu_shows_the_item_is_already_in_hand(self):
        bar = [None] * 9
        bar[4] = TORCH
        plan = plan_hold(HoldIntent(item=TORCH), hotbar(["?"] * 9, selected=4), inventory=menu(bar=bar))
        self.assertEqual(plan.status, "held")

    def test_conflicting_readings_make_the_slot_unknown(self):
        cells = [None] * 9
        cells[2] = SWORD
        bar = [None] * 9
        bar[2] = TORCH
        plan = plan_hold(HoldIntent(item=TORCH), hotbar(cells), inventory=menu(bar=bar))
        self.assertEqual((plan.status, plan.reason), ("unknown", "hotbar_unreadable"))

    def test_from_the_main_inventory_into_the_selected_slot_when_empty(self):
        plan = plan_hold(HoldIntent(item=TORCH), hotbar([None] * 9, selected=2), inventory=menu({15: TORCH}))
        self.assertEqual(plan, HoldPlan("from_inventory", TORCH, 2, 15))

    def test_from_the_main_inventory_into_the_first_empty_slot_otherwise(self):
        cells = [SWORD, SWORD, SWORD, None, None, SWORD, SWORD, SWORD, SWORD]
        plan = plan_hold(HoldIntent(item=TORCH), hotbar(cells, selected=1), inventory=menu({15: TORCH}, bar=cells))
        self.assertEqual(plan, HoldPlan("from_inventory", TORCH, 3, 15))

    def test_a_full_hotbar_refuses(self):
        cells = [SWORD] * 9
        plan = plan_hold(HoldIntent(item=TORCH), hotbar(cells), inventory=menu({15: TORCH}, bar=cells))
        self.assertEqual((plan.status, plan.reason, plan.source), ("unavailable", "hotbar_full", 15))

    def test_an_unknown_hotbar_slot_is_not_a_proof_that_the_hotbar_is_full(self):
        cells = [SWORD] * 8 + ["?"]
        plan = plan_hold(HoldIntent(item=TORCH), hotbar(cells), inventory=menu({15: TORCH}, bar=cells))
        self.assertEqual((plan.status, plan.reason), ("unknown", "hotbar_unreadable"))

    def test_an_unknown_main_slot_keeps_the_answer_open(self):
        plan = plan_hold(HoldIntent(item=TORCH), hotbar([None] * 9), inventory=menu({15: "?"}))
        self.assertEqual((plan.status, plan.reason), ("unknown", "inventory_unreadable"))


class TestTool(unittest.TestCase):
    def test_no_tags_is_tool_unknown(self):
        plan = plan_hold(HoldIntent(for_block="minecraft:stone"), hotbar([STONE_PICK] + [None] * 8))
        self.assertEqual((plan.status, plan.reason), ("unknown", "tool_unknown"))

    def test_a_block_missing_from_every_tag_is_tool_unknown(self):
        plan = plan_hold(HoldIntent(for_block="minecraft:nothing"), hotbar([STONE_PICK] + [None] * 8), TAGS)
        self.assertEqual((plan.status, plan.reason), ("unknown", "tool_unknown"))

    def test_the_best_ranked_tool_wins_in_the_hotbar(self):
        cells = [WOOD_PICK, SWORD, DIAMOND_PICK, STONE_PICK] + [None] * 5
        plan = plan_hold(HoldIntent(for_block="minecraft:stone"), hotbar(cells, selected=0), TAGS)
        self.assertEqual(plan, HoldPlan("select", DIAMOND_PICK, 2))

    def test_the_tool_already_in_hand_is_held(self):
        cells = [WOOD_PICK, DIAMOND_PICK] + [None] * 7
        plan = plan_hold(HoldIntent(for_block="minecraft:stone"), hotbar(cells, selected=1), TAGS)
        self.assertEqual(plan, HoldPlan("held", DIAMOND_PICK, 1))

    def test_a_better_tool_in_the_inventory_beats_a_worse_one_in_hand(self):
        cells = [WOOD_PICK] + [None] * 8
        plan = plan_hold(HoldIntent(for_block="minecraft:stone"), hotbar(cells, selected=0), TAGS,
                         menu({20: DIAMOND_PICK}, bar=cells))
        self.assertEqual(plan, HoldPlan("from_inventory", DIAMOND_PICK, 1, 20))

    def test_a_tier_too_low_is_not_a_tool(self):
        cells = [WOOD_PICK] + [None] * 8
        plan = plan_hold(HoldIntent(for_block="minecraft:iron_ore"), hotbar(cells), TAGS, menu({}, cells))
        self.assertEqual((plan.status, plan.reason), ("unavailable", "no_suitable_tool"))
        unread = plan_hold(HoldIntent(for_block="minecraft:iron_ore"), hotbar(cells), TAGS)
        self.assertEqual((unread.status, unread.reason), ("unknown", "inventory_needed"))

    def test_the_wrong_family_is_not_a_tool(self):
        cells = [STONE_PICK] + [None] * 8
        plan = plan_hold(HoldIntent(for_block="minecraft:dirt"), hotbar(cells), TAGS, menu({}, cells))
        self.assertEqual((plan.status, plan.reason), ("unavailable", "no_suitable_tool"))

    def test_unknown_slots_keep_a_possible_tool_open(self):
        cells = [SWORD] + ["?"] * 8
        plan = plan_hold(HoldIntent(for_block="minecraft:stone", allow_empty_hand=True), hotbar(cells), TAGS)
        self.assertEqual((plan.status, plan.reason), ("unknown", "hotbar_unreadable"))

    def test_the_empty_hand_is_acceptable_when_allowed_and_the_block_drops(self):
        intent = HoldIntent(for_block="minecraft:glass")  # main vide active par défaut (QB3)
        cells = [SWORD, None] + [SWORD] * 7
        self.assertEqual(plan_hold(intent, hotbar(cells, selected=1), HAND_TAGS), HoldPlan("empty_hand", None, 1))
        self.assertTrue(HoldIntent(for_block="minecraft:glass").allow_empty_hand)

    def test_an_empty_hand_needs_an_empty_slot_to_choose(self):
        intent = HoldIntent(for_block="minecraft:glass")
        cells = [SWORD, None, SWORD] + [SWORD] * 6
        plan = plan_hold(intent, hotbar(cells, selected=0), HAND_TAGS)
        self.assertEqual((plan.status, plan.item, plan.slot), ("select", None, 1))
        full = plan_hold(intent, hotbar([SWORD] * 9), HAND_TAGS)
        self.assertEqual((full.status, full.reason), ("unavailable", "hotbar_full"))

    def test_the_empty_hand_is_refused_when_the_block_needs_a_tool(self):
        intent = HoldIntent(for_block="minecraft:iron_ore", allow_empty_hand=True)
        plan = plan_hold(intent, hotbar([None] * 9), TAGS, menu({}, [None] * 9))
        self.assertEqual((plan.status, plan.reason), ("unavailable", "no_suitable_tool"))

    def test_the_empty_hand_is_not_assumed_for_an_unknown_selected_slot(self):
        intent = HoldIntent(for_block="minecraft:glass")
        cells = ["?", None] + [SWORD] * 7
        plan = plan_hold(intent, hotbar(cells, selected=0), HAND_TAGS)
        self.assertEqual((plan.status, plan.reason), ("unknown", "hotbar_unreadable"))

    def test_the_empty_hand_is_never_assumed_when_the_data_do_not_say_the_block_drops(self):
        # terre : mineable à la pelle sans palier lu, ``drops_with`` main vide inconnu : refus par défaut (sans perte)
        plan = plan_hold(HoldIntent(for_block="minecraft:dirt"), hotbar([None] * 9), HAND_TAGS, menu({}, [None] * 9))
        self.assertEqual((plan.status, plan.reason), ("unavailable", "no_suitable_tool"))

    def test_an_unbreakable_block_is_never_breakable_by_hand(self):
        # la bedrock n'a aucun tag d'outil : ``requires_tool`` est faux, ce qui ne la rend pas cassable
        from minecraftia.block_tools import tool_for_block
        self.assertIs(tool_for_block("minecraft:bedrock", HAND_TAGS).requires_tool, False)
        for block in ("minecraft:bedrock", "minecraft:barrier"):
            plan = plan_hold(HoldIntent(for_block=block), hotbar([None] * 9), HAND_TAGS)
            self.assertEqual((plan.status, plan.reason), ("unavailable", "no_suitable_tool"), block)
        # sans le tag des incassables dans les données : jamais deviné, refus
        no_tag = BlockTags(blocks={k: v for k, v in HAND_TAGS.blocks.items() if k != "minecraft:wither_immune"},
                           items={})
        plan = plan_hold(HoldIntent(for_block="minecraft:glass"), hotbar([None] * 9), no_tag)
        self.assertEqual((plan.status, plan.reason), ("unavailable", "no_suitable_tool"))

    def test_the_empty_hand_can_be_turned_off(self):
        intent = HoldIntent(for_block="minecraft:glass", allow_empty_hand=False)
        plan = plan_hold(intent, hotbar([None] * 9), HAND_TAGS)
        self.assertEqual((plan.status, plan.reason), ("unavailable", "no_suitable_tool"))


class TestFullHotbar(unittest.TestCase):
    """Barre pleine (QB2) : refus ``hotbar_full`` tant que l'agent local n'a pas désigné la case à libérer."""

    FULL = [SWORD] * 9

    def test_without_a_choice_the_hotbar_full_is_refused(self):
        plan = plan_hold(HoldIntent(item=TORCH), hotbar(self.FULL), inventory=menu({14: TORCH}, self.FULL))
        self.assertEqual((plan.status, plan.reason, plan.evict_to), ("unavailable", "hotbar_full", None))

    def test_a_chosen_slot_is_freed_into_the_first_empty_main_slot(self):
        intent = HoldIntent(item=TORCH, free_slot=4)
        plan = plan_hold(intent, hotbar(self.FULL), inventory=menu({14: TORCH}, self.FULL))
        first_empty = min(i for i in slot_indices(Interface.INVENTORY, "player_main") if i != 14)
        self.assertEqual(plan, HoldPlan("from_inventory", TORCH, 4, 14, evict_to=first_empty))

    def test_an_inventory_without_room_refuses_inventory_full(self):
        main = {i: SWORD for i in slot_indices(Interface.INVENTORY, "player_main")}
        main[14] = TORCH
        plan = plan_hold(HoldIntent(item=TORCH, free_slot=0), hotbar(self.FULL), inventory=menu(main, self.FULL))
        self.assertEqual((plan.status, plan.reason), ("unavailable", "inventory_full"))

    def test_an_unreadable_main_slot_keeps_the_answer_open(self):
        main = {i: SWORD for i in slot_indices(Interface.INVENTORY, "player_main")}
        main[14], main[15] = TORCH, "?"
        plan = plan_hold(HoldIntent(item=TORCH, free_slot=0), hotbar(self.FULL), inventory=menu(main, self.FULL))
        self.assertEqual((plan.status, plan.reason), ("unknown", "inventory_unreadable"))

    def test_the_chosen_slot_must_be_known_and_valid(self):
        bar = [SWORD] * 8 + ["?"]
        # la barre contient une case inconnue : « pleine » ne se conclut pas, même avec une case désignée
        plan = plan_hold(HoldIntent(item=TORCH, free_slot=0), hotbar(bar), inventory=menu({14: TORCH}, bar))
        self.assertEqual((plan.status, plan.reason), ("unknown", "hotbar_unreadable"))
        for bad in (9, -1, True, "3"):
            with self.subTest(slot=bad), self.assertRaises(Uncertain):
                plan_hold(HoldIntent(item=TORCH, free_slot=bad), hotbar(self.FULL),
                          inventory=menu({14: TORCH}, self.FULL))

    def test_an_item_already_in_the_bar_ignores_the_chosen_slot(self):
        bar = [SWORD] * 8 + [TORCH]
        plan = plan_hold(HoldIntent(item=TORCH, free_slot=0), hotbar(bar, selected=0), inventory=menu({}, bar))
        self.assertEqual((plan.status, plan.slot, plan.evict_to), ("select", 8, None))

    def test_the_empty_hand_makes_room_in_the_chosen_slot(self):
        intent = HoldIntent(for_block="minecraft:glass", free_slot=2)
        plan = plan_hold(intent, hotbar(self.FULL), HAND_TAGS, inventory=menu({}, self.FULL))
        first_empty = min(slot_indices(Interface.INVENTORY, "player_main"))
        self.assertEqual(plan, HoldPlan("make_room", None, 2, None, evict_to=first_empty))
        # sans lecture de l'inventaire : il faut d'abord l'ouvrir
        needed = plan_hold(intent, hotbar(self.FULL), HAND_TAGS)
        self.assertEqual((needed.status, needed.reason), ("unknown", "inventory_needed"))

    def test_the_summary_tells_the_local_agent_what_each_slot_holds(self):
        from minecraftia.hotbar import hotbar_summary
        text = hotbar_summary(hotbar([SWORD, None, "?"] + [TORCH] * 6))
        self.assertTrue(text.startswith(f"0 {SWORD} ; 1 (vide) ; 2 (inconnue) ; 3 {TORCH}"), text)


if __name__ == "__main__":
    unittest.main()
