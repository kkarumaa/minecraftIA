"""Lot E8.1 : rôles des cases de l'établi et du four, lecture exploitable sur captures synthétiques."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import screen_fixtures as fx
from minecraftia import menu_roles as mr
from minecraftia.screen_layout import DEFAULT_TEMPLATES
from minecraftia.screen_observation import Interface
from minecraftia.state import Uncertain
from test_screen_menus import ICONS, at_slot, paint, read

COBBLE, IRON, COAL = "minecraft:cobblestone", "minecraft:iron_ingot", "minecraft:coal"


def crafting_slots():
    slots = [None] * 46
    slots[mr.CRAFTING_GRID[0]] = (COBBLE, 3)
    slots[mr.CRAFTING_GRID[4]] = (IRON, 12)
    slots[mr.CRAFTING_GRID[8]] = ("minecraft:stick", 1)
    slots[mr.CRAFTING_RESULT] = ("minecraft:torch", 4)
    slots[mr.CRAFTING_CONTAINER] = (IRON, 64)
    slots[mr.CRAFTING_CONTAINER + 35] = (COAL, 7)
    return slots


def furnace_slots():
    slots = [None] * 39
    slots[mr.FURNACE_INPUT] = ("minecraft:cobblestone", 8)
    slots[mr.FURNACE_FUEL] = (COAL, 5)
    slots[mr.FURNACE_OUTPUT] = (IRON, 2)
    slots[mr.FURNACE_CONTAINER + 27] = ("minecraft:torch", 1)
    return slots


class RoleTableTests(unittest.TestCase):
    def test_table_matches_the_layout_templates(self):
        names = {"crafting": Interface.CRAFTING, "furnace": Interface.FURNACE}
        for template in DEFAULT_TEMPLATES:
            if template.name not in names:
                continue
            kind = names[template.name]
            self.assertEqual(len(template.slots), mr.SLOT_COUNTS[kind])
            by_role = {}
            for index, spec in enumerate(template.slots[:template.container_size]):
                by_role.setdefault(spec.role, []).append(index)
            expected = {"crafting": {"result": "result", "craft": "craft"},
                        "furnace": {"input": "input", "fuel": "fuel", "output": "output"}}[template.name]
            for role, layout_role in expected.items():
                self.assertEqual(list(mr.slot_indices(kind, role)), by_role[layout_role], role)
            self.assertEqual(mr.slot_indices(kind, "player_main")[0], template.container_size)
            self.assertEqual(mr.slot_indices(kind, "player_hotbar")[-1], len(template.slots) - 1)

    def test_roles_partition_every_slot_once(self):
        for kind, count in mr.SLOT_COUNTS.items():
            indices = [i for role in mr.ROLES[kind].values() for i in role]
            self.assertEqual(sorted(indices), list(range(count)))
            self.assertEqual(mr.role_of(kind, 0), "input" if kind is Interface.FURNACE else "result")

    def test_inventory_roles_follow_the_inventory_template(self):
        template = next(t for t in DEFAULT_TEMPLATES if t.name == "inventory")
        by_role = {}
        for index, spec in enumerate(template.slots[:template.container_size]):
            by_role.setdefault(spec.role, []).append(index)
        for role in ("result", "craft", "armor", "offhand"):
            self.assertEqual(list(mr.slot_indices(Interface.INVENTORY, role)), by_role[role], role)
        self.assertEqual(mr.slot_indices(Interface.INVENTORY, "player_main")[0], template.container_size)
        self.assertEqual(mr.slot_indices(Interface.INVENTORY, "player_hotbar")[-1], len(template.slots) - 1)

    def test_unknown_roles_are_refused(self):
        with self.assertRaises(Uncertain):
            mr.slot_indices(Interface.CHEST, "result")
        with self.assertRaises(Uncertain):
            mr.slot_indices(Interface.FURNACE, "result")
        self.assertIsNone(mr.role_of(Interface.CHEST, 0))


class CraftingReadingTests(unittest.TestCase):
    def test_grid_result_and_player_inventory(self):
        reading = read(fx.menu_frame("crafting", slots=crafting_slots()))
        view = mr.read_crafting(reading)
        self.assertEqual(len(view.grid), 9)
        self.assertEqual([(s.state, s.item, s.count) for s in view.grid],
                         [("stack", COBBLE, 3), *[("empty", None, 0)] * 3, ("stack", IRON, 12),
                          *[("empty", None, 0)] * 3, ("stack", "minecraft:stick", 1)])
        self.assertEqual((view.result.state, view.result.item, view.result.count), ("stack", "minecraft:torch", 4))
        self.assertEqual(len(view.player), 36)
        self.assertEqual((view.player[0].item, view.player[0].count), (IRON, 64))
        self.assertEqual((view.player[35].item, view.player[35].count), (COAL, 7))
        self.assertTrue(all(s.known for s in view.grid))

    def test_empty_table_and_slot_indices_follow_the_reading(self):
        view = mr.read_crafting(read(fx.crafting_frame(slots=[None] * 46)))
        self.assertTrue(all(s.state == "empty" for s in (*view.grid, view.result, *view.player)))
        self.assertEqual([s.index for s in view.grid], list(mr.CRAFTING_GRID))
        self.assertEqual(view.result.index, mr.CRAFTING_RESULT)

    def test_covered_result_is_unknown_never_empty(self):
        fixture = fx.menu_frame("crafting", slots=crafting_slots(), cover_slot=mr.CRAFTING_RESULT)
        view = mr.read_crafting(read(fixture))
        self.assertEqual(view.result.state, "unknown")
        self.assertFalse(view.result.known)
        self.assertEqual(view.grid[0].state, "stack")

    def test_hovered_occupied_grid_slot_is_unknown(self):
        fixture = fx.menu_frame("crafting", slots=crafting_slots())
        reading = read(fixture, cursor=at_slot(fixture, mr.CRAFTING_GRID[4]))
        view = mr.read_crafting(reading)
        self.assertEqual(view.grid[4].state, "unknown")

    def test_unknown_icon_gives_an_unknown_slot(self):
        reading = read(fx.menu_frame("crafting", slots=crafting_slots()), icons=type(ICONS)(items=(COBBLE,)))
        view = mr.read_crafting(reading)
        self.assertEqual(view.grid[0].state, "stack")
        self.assertEqual(view.grid[4].state, "unknown")

    def test_wrong_interface_is_refused(self):
        for kind in ("furnace", "chest27", "inventory"):
            with self.subTest(kind=kind), self.assertRaises(Uncertain):
                mr.read_crafting(read(fx.menu_frame(kind)))
        with self.assertRaises(Uncertain):
            mr.read_crafting(object())


class FurnaceReadingTests(unittest.TestCase):
    def test_input_fuel_output_progress_and_player(self):
        reading = read(fx.furnace_frame(0.5, slots=furnace_slots()))
        view = mr.read_furnace(reading)
        self.assertEqual((view.input.item, view.input.count), (COBBLE, 8))
        self.assertEqual((view.fuel.item, view.fuel.count), (COAL, 5))
        self.assertEqual((view.output.item, view.output.count), (IRON, 2))
        self.assertAlmostEqual(view.progress, 0.5)
        self.assertEqual(len(view.player), 36)
        self.assertEqual((view.player[27].item, view.player[27].count), ("minecraft:torch", 1))

    def test_empty_furnace_and_idle_arrow(self):
        view = mr.read_furnace(read(fx.furnace_frame(0.0, slots=[None] * 39)))
        self.assertTrue(all(s.state == "empty" for s in (view.input, view.fuel, view.output)))
        self.assertEqual(view.progress, 0.0)

    def test_covered_arrow_gives_no_progress_but_slots_stay_readable(self):
        fixture = fx.furnace_frame(0.5, slots=furnace_slots())
        reading = read(paint(fixture, fixture.rects["arrow"]))
        view = mr.read_furnace(reading)
        self.assertIsNone(view.progress)
        self.assertEqual(view.input.state, "stack")

    def test_covered_output_is_unknown(self):
        view = mr.read_furnace(read(fx.furnace_frame(1.0, slots=furnace_slots(), cover_slot=mr.FURNACE_OUTPUT)))
        self.assertEqual(view.output.state, "unknown")

    def test_wrong_interface_is_refused(self):
        for kind in ("crafting", "chest27", "inventory"):
            with self.subTest(kind=kind), self.assertRaises(Uncertain):
                mr.read_furnace(read(fx.menu_frame(kind)))


if __name__ == "__main__":
    unittest.main()
