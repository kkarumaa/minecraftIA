"""EAU-01 et EAU-02 : carte des fluides et berges (docs/eau-et-bateaux.md). **En simulation** : cartes construites à la
main, trames F3 fictives et monde de voxels ; aucune fenêtre Minecraft, aucune entrée."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from explore_fixtures import VoxelWorld
from minecraftia.state import Uncertain
from minecraftia.terrain import STANDING_EYE, TerrainMap
from minecraftia.water_map import (
    DRY,
    EMPTY_FLUID,
    LAVA,
    UNKNOWN,
    WATER,
    FluidMap,
    column_state,
    crossed_down,
    doubtful_cells,
    exit_search,
    find_banks,
    judge_bank,
    surface,
)
from test_screen_f3 import STANDARD as F3_STANDARD
from test_screen_f3 import lines_frame
from test_screen_f3 import read as f3_read

WATER_ID, LAVA_ID, STONE = "minecraft:water", "minecraft:lava", "minecraft:stone"
OVERWORLD = "minecraft:overworld"
EAST, WEST = (1, 0), (-1, 0)
POND = (5, 64, 5)


def field(value):
    return SimpleNamespace(ok=value is not None, value=value)


def reading(fluid, *, position=(100.5, 65.0, 100.5), yaw=0.0, pitch=45.0, dimension=OVERWORLD):
    """Lecture complète simulée (champs de ``F3Reading`` utiles ici) ; ``None`` : champ inconnu."""
    return SimpleNamespace(target_fluid=field(fluid), position=field(position), yaw=field(yaw), pitch=field(pitch),
                           dimension=field(dimension))


def pool(waters=((5, 5),), *, proven=True):
    """Sol de pierre plat (y 63 et 64), air connu au-dessus, colonnes ``waters`` remplies d'eau vue à y 64 dont le
    dessus est prouvé sec. ``proven`` : la case des pieds de chaque autre colonne est prouvée sèche aussi."""
    terrain, fluids = TerrainMap(), FluidMap()
    for x in range(10):
        for z in range(10):
            terrain.placed((x, 63, z), STONE, 1.0)
            terrain.placed((x, 64, z), STONE, 1.0)
            for y in range(65, 70):
                terrain.cleared((x, y, z), 1.0)
            if (x, z) in waters:
                terrain.cleared((x, 64, z), 1.0)
                fluids.observe((x, 64, z), WATER_ID, 1.0)
            if (x, z) in waters or proven:
                fluids.observe((x, 65, z), EMPTY_FLUID, 1.0)
    return terrain, fluids


class FluidStateTests(unittest.TestCase):
    def test_water_lava_dry_and_unknown_are_distinct(self):
        fluids = FluidMap()
        fluids.observe((0, 0, 0), WATER_ID, 1.0)
        fluids.observe((1, 0, 0), "minecraft:flowing_water", 1.0)
        fluids.observe((2, 0, 0), LAVA_ID, 1.0)
        fluids.observe((3, 0, 0), EMPTY_FLUID, 1.0)
        fluids.observe((4, 0, 0), "modded:oil", 1.0)
        self.assertEqual([fluids.state((x, 0, 0)) for x in range(6)], [WATER, WATER, LAVA, DRY, UNKNOWN, UNKNOWN])

    def test_dates_are_kept_and_an_older_observation_is_ignored(self):
        fluids = FluidMap()
        self.assertEqual(fluids.observe(POND, WATER_ID, 10.0), "new")
        self.assertEqual(fluids.observe(POND, WATER_ID, 20.0), "confirmed")
        self.assertEqual(fluids.observe(POND, EMPTY_FLUID, 15.0), "stale")
        self.assertEqual(fluids.crossed(POND, 15.0), "stale")
        seen = fluids.get(POND)
        self.assertEqual((seen.kind, seen.first_at, seen.seen_at, seen.confirmations), (WATER, 10.0, 20.0, 2))
        self.assertEqual(fluids.observe(POND, EMPTY_FLUID, 30.0), "replaced")
        self.assertEqual((fluids.state(POND), fluids.get(POND).first_at), (DRY, 30.0))

    def test_an_expired_cell_becomes_unknown_but_lava_stays(self):
        fluids = FluidMap()
        fluids.observe(POND, WATER_ID, 10.0)
        fluids.observe((0, 0, 0), LAVA_ID, 10.0)
        fluids.observe((1, 0, 0), WATER_ID, 90.0)
        recent = fluids.recent(100.0, 50.0)
        self.assertEqual([recent.state(cell) for cell in (POND, (0, 0, 0), (1, 0, 0))], [UNKNOWN, LAVA, WATER])
        self.assertEqual(fluids.state(POND), WATER)  # la carte d'origine ne change pas

    def test_a_deduction_never_erases_a_fluid_that_was_read(self):
        fluids = FluidMap()
        fluids.observe(POND, WATER_ID, 1.0)
        self.assertEqual(fluids.crossed(POND, 2.0), "doubtful")
        self.assertEqual(fluids.state(POND), UNKNOWN)
        fluids.observe(POND, WATER_ID, 3.0)
        self.assertEqual(fluids.state(POND), WATER)
        fluids.observe((0, 0, 0), LAVA_ID, 1.0)
        self.assertEqual(fluids.crossed((0, 0, 0), 2.0), "kept")
        self.assertEqual(fluids.state((0, 0, 0)), LAVA)

    def test_invalid_observations_are_refused(self):
        fluids = FluidMap()
        for cell, identifier, at in (((0, 0), WATER_ID, 1.0), ((0.5, 0, 0), WATER_ID, 1.0), (POND, "", 1.0),
                                     (POND, None, 1.0), (POND, WATER_ID, float("nan")), (POND, WATER_ID, None)):
            with self.subTest(cell=cell, identifier=identifier, at=at), self.assertRaises(Uncertain):
                fluids.observe(cell, identifier, at)
        self.assertEqual(len(fluids), 0)


class RayTests(unittest.TestCase):
    EYE = (100.5, 65.0 + STANDING_EYE, 100.5)

    def test_only_cells_crossed_down_to_their_bottom_are_dry(self):
        # À 45° : (100, 66, 100) et (100, 65, 101) sont quittées par le côté, rien n'y est prouvé.
        self.assertEqual(crossed_down(self.EYE, 0.0, 45.0, (100, 64, 102)), ((100, 66, 101), (100, 65, 102)))

    def test_a_grazing_ray_proves_nothing_about_the_cells_it_flies_over(self):
        # À 10°, le rayon survole neuf colonnes. Il change aussi de hauteur à 0,02 bloc d'un bord : trop près.
        self.assertEqual(crossed_down(self.EYE, 0.0, 10.0, (100, 64, 109)), ((100, 65, 109),))

    def test_a_target_off_the_ray_proves_nothing(self):
        self.assertEqual(crossed_down(self.EYE, 0.0, 45.0, (90, 64, 90)), ())


class RecordTests(unittest.TestCase):
    def test_a_water_reading_teaches_the_water_and_the_dry_cell_above(self):
        fluids = FluidMap()
        outcomes = fluids.record(reading(((100, 64, 102), WATER_ID)), 5.0)
        self.assertEqual(outcomes, {(100, 64, 102): "new", (100, 66, 101): "new", (100, 65, 102): "new"})
        self.assertEqual((fluids.state((100, 64, 102)), fluids.state((100, 65, 102))), (WATER, DRY))
        self.assertEqual(fluids.state((100, 65, 101)), UNKNOWN)
        self.assertEqual(fluids.get((100, 64, 102)).seen_at, 5.0)

    def test_an_absent_line_or_an_unknown_dimension_teaches_nothing(self):
        fluids = FluidMap()
        self.assertEqual(fluids.record(reading(None), 1.0), {})
        self.assertEqual(fluids.record(reading(((100, 64, 102), WATER_ID), dimension=None), 1.0), {})
        self.assertEqual((len(fluids), fluids.dimension), (0, None))

    def test_without_a_known_look_only_the_cell_that_was_read_is_learnt(self):
        fluids = FluidMap()
        fluids.record(reading(((100, 64, 102), WATER_ID), pitch=None), 1.0)
        self.assertEqual(set(fluids.cells), {(100, 64, 102)})

    def test_another_dimension_is_refused(self):
        fluids = FluidMap()
        fluids.record(reading(((100, 64, 102), WATER_ID)), 1.0)
        with self.assertRaisesRegex(Uncertain, "other_dimension"):
            fluids.record(reading(((100, 64, 102), LAVA_ID), dimension="minecraft:the_nether"), 2.0)
        self.assertEqual(fluids.state((100, 64, 102)), WATER)

    def test_the_real_f3_reader_feeds_the_map_and_its_absent_line_does_not(self):
        target = ["Targeted Block: 12, 64, -4", "minecraft:sand"]
        fluids = FluidMap()
        self.assertEqual(fluids.record(f3_read(lines_frame(F3_STANDARD[1:], target)), 1.0), {})
        seen = f3_read(lines_frame(F3_STANDARD[1:], [*target, "Targeted Fluid: 12, 64, -5", WATER_ID]))
        fluids.record(seen, 2.0)
        self.assertEqual((fluids.state((12, 64, -5)), fluids.state((12, 65, -5))), (WATER, DRY))
        self.assertEqual(fluids.state((12, 64, -4)), UNKNOWN)
        self.assertEqual(fluids.dimension, OVERWORLD)


class DoubtTests(unittest.TestCase):
    def test_an_empty_cell_not_recognised_as_water_stays_a_hole_to_aim_at(self):
        terrain, fluids = pool()
        fluids.cells.clear()
        before = dict(terrain.cells)
        self.assertEqual(column_state(terrain, fluids, (5, 65, 5)), "hole")
        self.assertEqual(doubtful_cells(terrain, fluids, [POND]), (POND,))
        fluids.observe(POND, WATER_ID, 2.0)
        self.assertEqual(column_state(terrain, fluids, (5, 65, 5)), WATER)
        self.assertEqual(doubtful_cells(terrain, fluids, [POND]), ())
        self.assertEqual(terrain.classify((5, 65, 5)), "hole")  # le terrain, lui, ne change pas (QD7)
        self.assertEqual(terrain.cells, before)

    def test_doubtful_cells_keep_the_order_without_duplicates_or_known_obstacles(self):
        terrain, fluids = pool(proven=False)
        terrain.placed((3, 64, 3), "minecraft:kelp", 1.0)
        cells = [(5, 65, 4), (5, 64, 4), POND, (50, 64, 50), (3, 64, 3), (5, 65, 4), (5, 65, 5)]
        self.assertEqual(doubtful_cells(terrain, fluids, cells), ((5, 65, 4), (50, 64, 50), (3, 64, 3)))

    def test_lava_wins_over_water_and_ground(self):
        terrain, fluids = pool()
        fluids.observe((5, 65, 5), LAVA_ID, 2.0)
        self.assertEqual(column_state(terrain, fluids, (5, 65, 5)), LAVA)
        self.assertEqual(column_state(terrain, fluids, (4, 65, 4)), "walkable")


class BankTests(unittest.TestCase):
    def judge(self, terrain, fluids, side=EAST):
        bank = judge_bank(terrain, fluids, POND, side)
        return bank.status, bank.reason

    def test_flush_ground_next_to_seen_surface_water_is_a_bank_on_each_side(self):
        banks = find_banks(*pool())
        self.assertEqual({bank.feet for bank in banks}, {(4, 65, 5), (6, 65, 5), (5, 65, 4), (5, 65, 6)})
        self.assertTrue(all(bank.confirmed and bank.rise == 0 for bank in banks))

    def test_one_block_higher_is_accepted_and_two_are_refused(self):
        terrain, fluids = pool()
        terrain.placed((6, 65, 5), STONE, 2.0)
        fluids.observe((6, 66, 5), EMPTY_FLUID, 2.0)
        bank = judge_bank(terrain, fluids, POND, EAST)
        self.assertEqual((bank.status, bank.rise, bank.feet, bank.confirmed), ("usable", 1, (6, 66, 5), True))
        terrain.placed((6, 66, 5), STONE, 3.0)
        self.assertEqual(self.judge(terrain, fluids), ("refused", "bank_too_high"))
        self.assertNotIn((6, 5), {found.column for found in find_banks(terrain, fluids)})

    def test_water_must_be_seen_and_its_surface_proven(self):
        terrain, fluids = pool()
        del fluids.cells[(5, 65, 5)]
        bank = judge_bank(terrain, fluids, POND, EAST)
        self.assertEqual((bank.status, bank.reason, bank.doubts), (UNKNOWN, "surface_unproven", ((5, 65, 5),)))
        fluids.observe((5, 65, 5), WATER_ID, 2.0)
        self.assertEqual(self.judge(terrain, fluids), ("refused", "not_surface"))
        del fluids.cells[POND]
        self.assertEqual(self.judge(terrain, fluids), (UNKNOWN, "surface_unproven"))

    def test_a_block_over_the_water_is_not_a_surface(self):
        terrain, fluids = pool()
        terrain.placed((5, 65, 5), "minecraft:lily_pad", 2.0)
        self.assertEqual(surface(terrain, fluids, POND)[0], "refused")
        self.assertEqual(find_banks(terrain, fluids), ())

    def test_feet_not_proven_dry_are_reported_as_a_doubt(self):
        terrain, fluids = pool(proven=False)
        bank = judge_bank(terrain, fluids, POND, EAST)
        self.assertEqual((bank.status, bank.doubts, bank.confirmed), ("usable", ((6, 65, 5),), False))

    def test_lower_ground_may_be_a_submerged_bottom(self):
        terrain, fluids = pool()
        terrain.cleared((6, 64, 5), 2.0)
        self.assertEqual(self.judge(terrain, fluids), (UNKNOWN, "maybe_submerged"))
        fluids.observe((6, 64, 5), WATER_ID, 2.0)
        self.assertEqual(self.judge(terrain, fluids), ("refused", "bank_submerged"))

    def test_missing_doubtful_or_unusual_ground_is_never_a_bank(self):
        for name in ("absent", "contradicted", "unidentified", "kelp", "slab"):
            with self.subTest(name):
                terrain, fluids = pool()
                ground = (6, 64, 5)
                if name == "absent":
                    del terrain.cells[ground]
                elif name == "contradicted":
                    terrain.observe(ground, "empty", None, 2.0, "probe")
                else:
                    block = {"unidentified": None, "kelp": "minecraft:kelp", "slab": "minecraft:stone_slab"}[name]
                    terrain.placed(ground, block, 2.0)
                bank = judge_bank(terrain, fluids, POND, EAST)
                self.assertEqual((bank.status, bank.reason, bank.doubts), (UNKNOWN, "unknown_ground", (ground,)))

    def test_holes_hazards_ceilings_and_covered_exits_are_refused(self):
        terrain, fluids = pool()
        terrain.cleared((6, 64, 5), 2.0)
        terrain.cleared((6, 63, 5), 2.0)
        self.assertEqual(self.judge(terrain, fluids), ("refused", "no_ground"))
        terrain, fluids = pool()
        terrain.placed((6, 64, 5), "minecraft:magma_block", 2.0)
        self.assertEqual(self.judge(terrain, fluids), ("refused", "bank_hazard"))
        terrain, fluids = pool()
        terrain.placed((6, 65, 5), STONE, 2.0)
        terrain.placed((6, 67, 5), STONE, 2.0)
        self.assertEqual(self.judge(terrain, fluids), ("refused", "bank_blocked"))
        terrain, fluids = pool()
        terrain.placed((5, 66, 5), STONE, 2.0)
        self.assertEqual(self.judge(terrain, fluids), ("refused", "exit_blocked"))
        terrain, fluids = pool()
        del terrain.cells[(5, 66, 5)]
        self.assertEqual(self.judge(terrain, fluids), (UNKNOWN, "exit_unproven"))

    def test_lava_next_to_a_bank_refuses_it_and_keeps_the_other_side(self):
        terrain, fluids = pool()
        fluids.observe((7, 64, 5), LAVA_ID, 2.0)
        self.assertEqual(self.judge(terrain, fluids, EAST), ("refused", "lava_near"))
        self.assertEqual(self.judge(terrain, fluids, WEST), ("usable", "ok"))

    def test_an_invalid_side_is_refused(self):
        with self.assertRaises(Uncertain):
            judge_bank(*pool(), POND, (1, 1))


class ExitSearchTests(unittest.TestCase):
    ROW = tuple((x, 5) for x in range(2, 8))

    def test_allowed_with_a_confirmed_return_bank_reached_through_seen_water(self):
        terrain, fluids = pool(self.ROW, proven=False)
        fluids.observe((1, 65, 5), EMPTY_FLUID, 1.0)
        found = exit_search(terrain, fluids, (7, 64, 5))
        self.assertTrue(found.allowed, found)
        self.assertEqual(found.bank.column, (1, 5))
        self.assertEqual(found.path, tuple((x, 64, 5) for x in range(7, 1, -1)))

    def test_refused_when_the_return_bank_is_only_supposed(self):
        found = exit_search(*pool(self.ROW, proven=False), (7, 64, 5))
        self.assertEqual((found.allowed, found.reason), (False, "return_bank_unconfirmed"))
        self.assertEqual(found.doubts, found.bank.doubts)
        self.assertTrue(found.doubts)

    def test_refused_when_the_known_bank_is_not_reachable(self):
        terrain, fluids = pool(self.ROW, proven=False)
        fluids.observe((1, 65, 5), EMPTY_FLUID, 1.0)
        del fluids.cells[(4, 64, 5)]  # une case du passage n'a pas été vue
        self.assertFalse(exit_search(terrain, fluids, (7, 64, 5)).allowed)
        self.assertTrue(exit_search(terrain, fluids, (3, 64, 5)).allowed)

    def test_refused_between_walls_without_any_bank(self):
        terrain, fluids = pool(self.ROW)
        for x in range(10):
            for z in range(10):
                if (x, z) not in self.ROW:
                    terrain.placed((x, 65, z), STONE, 2.0)
                    terrain.placed((x, 66, z), STONE, 2.0)
        found = exit_search(terrain, fluids, (7, 64, 5))
        self.assertEqual((found.allowed, found.reason, found.bank), (False, "no_return_bank", None))

    def test_refused_from_an_unseen_start_or_next_to_lava(self):
        terrain, fluids = pool(self.ROW)
        self.assertEqual(exit_search(terrain, fluids, (8, 64, 5)).reason, "start_not_surface")
        fluids.observe((7, 63, 5), LAVA_ID, 2.0)
        self.assertEqual(exit_search(terrain, fluids, (7, 64, 5)).reason, "lava_near")


class SimulatedPondTests(unittest.TestCase):
    def test_looking_around_a_pond_never_contradicts_the_world_and_finds_the_bank(self):
        world = VoxelWorld().ground().pond(range(99, 102), range(102, 105))
        position = (100.5, 65.0, 100.5)
        eye = (position[0], position[1] + STANDING_EYE, position[2])
        terrain, fluids = TerrainMap(), FluidMap()
        terrain.walked(position, 1.0)
        for yaw in range(-180, 180, 6):
            for pitch in range(6, 80, 2):
                hit, block, fluid, identifier = world.ray(position, yaw, pitch)
                if hit is None:
                    continue
                terrain.probe(eye, yaw, pitch, hit, block, 1.0)
                # Ligne de fluide supposée du jeu : le premier fluide, sinon le bloc visé avec « empty ».
                seen = (fluid, identifier) if fluid is not None else (hit, EMPTY_FLUID)
                fluids.record(reading(seen, position=position, yaw=yaw, pitch=pitch), 1.0)
        states = {cell: fluids.state(cell) for cell in fluids.cells}
        self.assertTrue(all(cell in world.fluids for cell, state in states.items() if state == WATER))
        self.assertFalse([cell for cell, state in states.items() if state == DRY and cell in world.fluids])
        self.assertIn((100, 65, 101), {bank.feet for bank in find_banks(terrain, fluids) if bank.confirmed})
        for bank in find_banks(terrain, fluids):
            self.assertIn((bank.feet[0], bank.feet[1] - 1, bank.feet[2]), world.blocks)
            self.assertNotIn(bank.feet, world.fluids)


if __name__ == "__main__":
    unittest.main()
