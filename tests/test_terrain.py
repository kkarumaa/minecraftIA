import contextlib
import math
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from minecraftia import memory
from minecraftia.memory import WorldMemory
from minecraftia.state import Uncertain
from minecraftia.terrain import EMPTY, SOLID, STANDING_EYE, Cell, TerrainMap, direction, traversed

FEET = (0.5, 64.0, 0.5)  # coordonnées fictives
EYE = (FEET[0], FEET[1] + STANDING_EYE, FEET[2])
SCOPE = ("screen.test", "minecraft:overworld")


class GeometryTests(unittest.TestCase):
    def test_direction_follows_the_game_convention(self):
        for (yaw, pitch), expected in (((0, 0), (0, 0, 1)), ((90, 0), (-1, 0, 0)), ((180, 0), (0, 0, -1)),
                                       ((0, 90), (0, -1, 0))):
            for got, want in zip(direction(yaw, pitch), expected, strict=True):
                self.assertAlmostEqual(got, want)

    def test_traversal_lists_cells_in_order_with_their_length(self):
        cells = traversed((0.5, 0.5, 0.5), (1.0, 0.0, 0.0), 2.25)
        self.assertEqual([cell for cell, _ in cells], [(0, 0, 0), (1, 0, 0), (2, 0, 0)])
        self.assertEqual([round(length, 3) for _, length in cells], [0.5, 1.0, 0.75])


class ProbeTests(unittest.TestCase):
    def test_probe_down_marks_the_floor_solid_and_the_body_empty(self):
        terrain = TerrainMap()
        out = terrain.probe(EYE, 0, 90, (0, 63, 0), "minecraft:grass_block", 10.0)
        self.assertEqual(out, {(0, 65, 0): "new", (0, 64, 0): "new", (0, 63, 0): "new"})
        self.assertEqual(terrain.get((0, 63, 0)).block, "minecraft:grass_block")
        self.assertEqual(terrain.get((0, 64, 0)).state, EMPTY)
        self.assertEqual(terrain.classify((0, 64, 0)), "walkable")

    def test_a_look_that_meets_nothing_proves_the_crossed_cells_empty(self):
        terrain = TerrainMap()
        terrain.clear_ray(EYE, 0, -90, 10.0)
        self.assertEqual([terrain.get((0, y, 0)).state for y in (66, 70, 84)], [EMPTY] * 3)
        self.assertIsNone(terrain.get((0, 87, 0)))  # au-delà de la portée de F3
        self.assertIsNone(terrain.get((0, 64, 0)))

    def test_oblique_probe_proves_the_ground_ahead(self):
        terrain = TerrainMap()
        terrain.probe(EYE, 0, 45, (0, 63, 2), "minecraft:grass_block", 10.0)
        self.assertEqual(terrain.get((0, 63, 2)).state, SOLID)
        self.assertEqual(terrain.get((0, 64, 1)).state, EMPTY)
        self.assertIsNone(terrain.get((0, 63, 1)))  # sous le rayon : rien n'est déduit
        self.assertEqual(terrain.classify((0, 64, 1)), "unknown")

    def test_water_traversed_by_the_ray_is_a_hole(self):
        terrain = TerrainMap()
        terrain.probe(EYE, 0, 45, (0, 62, 3), "minecraft:sand", 10.0)  # F3 vise le fond, l'eau est traversée
        self.assertEqual(terrain.get((0, 63, 3)).state, EMPTY)
        self.assertEqual(terrain.classify((0, 64, 3)), "hole")

    def test_a_target_off_the_ray_or_out_of_range_is_refused_without_change(self):
        terrain = TerrainMap()
        for hit in ((0, 63, 5), (0, 40, 0)):
            with self.subTest(hit=hit), self.assertRaises(Uncertain):
                terrain.probe(EYE, 0, 90 if hit[2] == 0 else 45, hit, "minecraft:stone", 10.0)
        with self.assertRaises(Uncertain):
            terrain.probe(EYE, 0, 90, (0, 63, 0), "", 10.0)
        self.assertEqual(len(terrain), 0)

    def test_confirmation_contradiction_and_replacement(self):
        terrain = TerrainMap()
        terrain.probe(EYE, 0, 90, (0, 63, 0), "minecraft:grass_block", 10.0)
        self.assertEqual(terrain.probe(EYE, 0, 90, (0, 63, 0), "minecraft:grass_block", 11.0)[(0, 63, 0)],
                         "confirmed")
        self.assertEqual(terrain.get((0, 63, 0)).confirmations, 2)
        # un rayon qui traverse un bloc connu (dalle, barrière, bloc cassé) : douteux, jamais vidé
        self.assertEqual(terrain.observe((0, 63, 0), EMPTY, None, 12.0, "probe"), "doubtful")
        self.assertEqual(terrain.get((0, 63, 0)).state, SOLID)
        self.assertEqual(terrain.classify((0, 64, 0)), "unknown")
        # un bloc visé l'emporte sur un vide (bloc posé), en gardant la trace de la contradiction
        self.assertEqual(terrain.observe((0, 64, 0), SOLID, "minecraft:dirt", 13.0, "probe"), "replaced")
        self.assertEqual(terrain.get((0, 64, 0)).contradictions, 1)
        self.assertEqual(terrain.classify((0, 64, 0)), "unknown")
        # une nouvelle sonde positive lève le doute
        terrain.observe((0, 63, 0), SOLID, "minecraft:grass_block", 14.0, "probe")
        self.assertEqual(terrain.get((0, 63, 0)).contradictions, 0)

    def test_changes_are_taken_once(self):
        terrain = TerrainMap()
        terrain.probe(EYE, 0, 90, (0, 63, 0), "minecraft:grass_block", 10.0)
        self.assertEqual(len(terrain.take_changes()), 3)
        self.assertEqual(terrain.take_changes(), {})


class NearRayTests(unittest.TestCase):
    def test_a_far_block_missed_by_the_rounding_still_clears_the_near_cells(self):
        eye, ray = (0.5, 65.62, 0.5), (0.0, 4.9)  # sol rasant : le rayon y entre à 18,9 blocs
        along = 1.62 / math.sin(math.radians(4.9)) * math.cos(math.radians(4.9))
        hit = (0, 63, math.floor(0.5 + along) - 1)  # un bloc plus près que le rayon calculé
        terrain = TerrainMap()
        with self.assertRaises(Uncertain):
            terrain.probe(eye, *ray, hit, "minecraft:grass_block", 1.0)
        learned = terrain.near_ray(eye, *ray, hit, 1.0)
        self.assertIn((0, 65, 5), learned)
        self.assertEqual(max(cell[2] for cell in learned), 8)
        self.assertIsNone(terrain.get(hit))

    def test_a_near_block_or_one_off_the_ray_teaches_nothing(self):
        terrain, eye = TerrainMap(), (0.5, 65.62, 0.5)
        self.assertEqual(terrain.near_ray(eye, 0.0, 0.0, (0, 65, 5), 1.0), {})
        self.assertEqual(terrain.near_ray(eye, 0.0, 0.0, (2, 65, 15), 1.0), {})


class WalkTests(unittest.TestCase):
    def test_walking_on_a_whole_height_proves_floor_and_body(self):
        terrain = TerrainMap()
        out = terrain.walked((0.5, 64.0, 0.5), 10.0)
        self.assertEqual(set(out), {(0, 63, 0), (0, 64, 0), (0, 65, 0)})
        self.assertEqual(terrain.classify((0, 64, 0)), "walkable")
        self.assertIsNone(terrain.get((0, 63, 0)).block)

    def test_a_body_across_four_columns_and_a_slab_height(self):
        terrain = TerrainMap()
        terrain.walked((1.1, 64.0, 1.9), 10.0)
        self.assertEqual({(x, z) for x, _, z in terrain.cells}, {(0, 1), (0, 2), (1, 1), (1, 2)})
        # Corps sur plusieurs colonnes : une seule porte peut-être le joueur (bord d'un trou) ; aucun sol n'est déduit.
        self.assertEqual({key for key, cell in terrain.cells.items() if cell.state == SOLID}, set())
        self.assertEqual(terrain.classify((0, 64, 2)), "unknown")
        # Retenu tout au bord, à l'arrondi de F3 : la colonne du vide n'est pas un sol (vu en jeu au bord de la lave).
        edge = TerrainMap()
        edge.walked((1.3, 64.0, 0.5), 10.0)
        self.assertIsNone(edge.get((1, 63, 0)))
        slab = TerrainMap()
        slab.walked((0.5, 64.5, 0.5), 10.0)  # sur une dalle : ni la case de la dalle ni le dessous ne sont déduits
        self.assertEqual(set(slab.cells), {(0, 65, 0), (0, 66, 0)})

    def test_fire_is_only_seen_at_its_base_and_a_look_above_it_does_not_deny_it(self):
        for order in ((SOLID, EMPTY), (EMPTY, SOLID)):
            terrain = TerrainMap()
            for state in order:
                terrain.observe((0, 64, 0), state, "minecraft:fire" if state == SOLID else None, 1.0, "probe")
            self.assertEqual((terrain.get((0, 64, 0)).block, terrain.get((0, 64, 0)).contradictions),
                             ("minecraft:fire", 0))
            self.assertEqual(terrain.classify((0, 64, 0)), "hazard")
            terrain.probe((0.5, 66.62, 0.5), 0.0, 90.0, (0, 63, 0), "minecraft:stone", 2.0)  # feu éteint : sol vu
            self.assertEqual((terrain.get((0, 64, 0)).state, terrain.classify((0, 64, 0))), (EMPTY, "walkable"))

    def test_invalid_positions_are_refused(self):
        with self.assertRaises(Uncertain):
            TerrainMap().walked((math.nan, 64.0, 0.5), 10.0)
        with self.assertRaises(Uncertain):
            Cell("air", None, 1.0, "probe")


class _F:
    def __init__(self, value, ok=True):
        self.value, self.ok = value, ok


class _Reading:
    def __init__(self, target=(0, 63, 2), block="minecraft:grass_block", usable=True, target_ok=True):
        self.usable = usable
        self.position, self.yaw, self.pitch = _F(FEET), _F(0.0), _F(45.0)
        self.target_block, self.target_id = _F(target, target_ok), _F(block, target_ok)


class RecordTests(unittest.TestCase):
    def test_a_reading_records_the_walk_and_the_probe(self):
        terrain = TerrainMap()
        out = terrain.record(_Reading(), 10.0)
        self.assertIn((0, 63, 0), out)  # sous les pieds
        self.assertEqual(terrain.get((0, 63, 2)).block, "minecraft:grass_block")

    def test_unusable_or_unknown_target_learns_only_what_is_proven(self):
        terrain = TerrainMap()
        self.assertEqual(terrain.record(_Reading(usable=False), 10.0), {})
        terrain.record(_Reading(target_ok=False), 10.0)
        self.assertIsNone(terrain.get((0, 63, 2)))
        self.assertEqual(terrain.get((0, 63, 0)).state, SOLID)


class TerrainMemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "worlds.sqlite3"
        self.now = 1_800_000_000.0

    def world(self):
        return WorldMemory(self.path, wall_clock=lambda: self.now)

    def version(self):
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            return db.execute("PRAGMA user_version").fetchone()[0]

    def test_terrain_round_trips_and_migrates_lazily(self):
        world = self.world()
        self.assertEqual(self.version(), 3)
        self.assertEqual(len(world.load_terrain(*SCOPE)), 0)
        self.assertEqual(world.clear_terrain(*SCOPE), 0)
        self.assertEqual(self.version(), 3)  # lecture et effacement ne migrent pas
        terrain = TerrainMap()
        terrain.probe(EYE, 0, 90, (0, 63, 0), "minecraft:grass_block", self.now - 5)
        self.assertEqual(world.save_terrain(*SCOPE, terrain.take_changes()), 3)
        self.assertEqual(self.version(), 4)
        loaded = self.world().load_terrain(*SCOPE)
        self.assertEqual(loaded.cells, terrain.cells)
        self.assertEqual(loaded.classify((0, 64, 0)), "walkable")
        self.assertEqual(len(world.load_terrain("screen.autre", SCOPE[1])), 0)

    def test_filters_summary_and_clear(self):
        world = self.world()
        terrain = TerrainMap()
        terrain.probe(EYE, 0, 90, (0, 63, 0), "minecraft:grass_block", self.now - 100)
        terrain.observe((40, 63, 0), SOLID, "minecraft:stone", self.now - 1, "probe")
        world.save_terrain(*SCOPE, terrain.take_changes())
        self.assertEqual(set(world.load_terrain(*SCOPE, center=(0, 64, 0), radius=5).cells),
                         {(0, 63, 0), (0, 64, 0), (0, 65, 0)})
        self.assertEqual(set(world.load_terrain(*SCOPE, max_age=10).cells), {(40, 63, 0)})
        summary = world.terrain_summary(*SCOPE)
        self.assertEqual((summary["cells"], summary["solid"], summary["empty"]), (4, 2, 2))
        self.assertEqual(summary["bounds"], [[0, 63, 0], [40, 65, 0]])
        self.assertEqual(summary["oldest_unix"], self.now - 100)
        with self.assertRaises(Uncertain):
            world.load_terrain(*SCOPE, center=(0, 64, 0))
        self.assertEqual(world.clear_terrain(*SCOPE), 4)
        self.assertEqual(len(world.load_terrain(*SCOPE)), 0)

    def test_invalid_cells_and_the_size_cap_write_nothing(self):
        world = self.world()
        with self.assertRaises(Uncertain):
            world.save_terrain(*SCOPE, {(0, 0, 0): "solid"})
        with self.assertRaises(Uncertain):
            world.save_terrain(*SCOPE, {(0.5, 0, 0): Cell(SOLID, None, 1.0, "walk")})
        original = memory.MAX_TERRAIN_CELLS
        memory.MAX_TERRAIN_CELLS = 2
        self.addCleanup(setattr, memory, "MAX_TERRAIN_CELLS", original)
        with self.assertRaises(Uncertain):
            world.save_terrain(*SCOPE, {(i, 0, 0): Cell(SOLID, None, 1.0, "walk") for i in range(3)})
        self.assertEqual(len(world.load_terrain(*SCOPE)), 0)

    def test_a_version_4_database_opens_and_facts_still_work(self):
        world = self.world()
        world.save_terrain(*SCOPE, {(0, 0, 0): Cell(SOLID, None, 1.0, "walk")})
        reopened = self.world()
        self.assertEqual(reopened.query(*SCOPE), [])
        self.assertEqual(len(reopened.load_terrain(*SCOPE)), 1)


class ClearedTests(unittest.TestCase):
    def test_a_proven_break_replaces_a_known_solid_block(self):
        terrain = TerrainMap()
        terrain.observe((1, 64, 1), SOLID, "minecraft:stone", 0.0, "probe")
        self.assertEqual(terrain.observe((1, 64, 1), EMPTY, None, 1.0, "probe"), "doubtful")  # observe ne remplace pas
        terrain.cleared((1, 64, 1), 2.0)
        cell = terrain.get((1, 64, 1))
        self.assertEqual((cell.state, cell.contradictions, cell.block), (EMPTY, 0, None))


if __name__ == "__main__":
    unittest.main()
