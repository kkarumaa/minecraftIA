"""Lave et feu (LAV-01, LAV-03) : décisions pures de ``minecraftia.lava``. **En simulation** : cartes d'un monde simulé,
aucune fenêtre Minecraft, aucune entrée."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from lava_sim import FIRE_ID, LAVA_ID, LavaWorld
from minecraftia.lava import (
    FIRE,
    GROUND,
    LAVA_DOUBT,
    LAVA_NEAR,
    FireLimits,
    FireMap,
    FireMemory,
    FireWatch,
    RunMonitor,
    Spot,
    burning_contact,
    lava_refusal,
    margin_refusal,
)
from minecraftia.state import Uncertain
from minecraftia.swim import SwimReading, line_refusal
from minecraftia.water_map import LAVA, WATER, near_lava
from screen_fixtures import FakeClock
from water_sim import STONE, WATER_ID

LEVEL = 64
LAVA_POOL = {(x, z) for x in range(101, 104) for z in range(99, 102)}
POND = {(x, z) for x in range(108, 111) for z in range(99, 102)}
IN_LAVA, SAFE = (103.5, 64.2, 100.5), (105.5, 65.0, 100.5)


class MapCase(unittest.TestCase):
    def setUp(self):
        self.terrain, self.fluids = LavaWorld(FakeClock(), POND, LAVA_POOL, IN_LAVA).maps()

    def view(self, position=IN_LAVA, zone_ok=lambda position: True, **limits):
        return FireMap(self.terrain, self.fluids, position, zone_ok, FireLimits(**limits))


class MarginTests(MapCase):
    """LAV-01 : une même règle pour la marche, la nage et le bateau."""

    def refusal(self, *cell, terrain=True):
        return lava_refusal(self.fluids, cell, self.terrain if terrain else None)

    def test_a_known_cell_is_refused_up_to_the_margin_diagonals_included(self):
        for cell in ((103, 64, 100), (104, 65, 100), (104, 65, 102), (104, 66, 98)):
            with self.subTest(cell):
                refused = cell != (104, 66, 98)  # deux cases au-dessus de la lave : hors de la marge
                self.assertEqual(self.refusal(*cell), LAVA_NEAR if refused else None)
                self.assertEqual(near_lava(self.fluids, cell), refused)
        self.assertIsNone(self.refusal(105, 65, 100))
        self.assertFalse(near_lava(self.fluids, (105, 65, 100)))

    def test_a_doubtful_cell_near_known_lava_is_refused_and_a_far_one_is_not(self):
        for x, refused in ((105, True), (106, False)):
            with self.subTest(x):
                del self.fluids.cells[(x, 65, 100)]
                self.assertEqual(self.refusal(x, 65, 100), LAVA_DOUBT if refused else None)
                self.assertEqual(near_lava(self.fluids, (x, 65, 100)), refused)

    def test_a_doubtful_neighbour_that_touches_lava_refuses_a_known_cell(self):
        del self.fluids.cells[(104, 65, 100)]
        self.assertEqual(self.refusal(105, 65, 100), LAVA_DOUBT)
        self.fluids.observe((104, 65, 100), WATER_ID, 2.0)
        self.assertIsNone(self.refusal(105, 65, 100))
        self.fluids.crossed((104, 65, 100), 3.0)  # eau lue puis contredite
        self.assertTrue(near_lava(self.fluids, (105, 65, 100)))

    def test_a_known_solid_block_is_not_a_doubt(self):
        self.assertIsNone(self.refusal(105, 64, 100))
        self.assertEqual(self.refusal(105, 64, 100, terrain=False), LAVA_DOUBT)

    def test_walking_judges_the_feet_and_the_head(self):
        self.assertIsNone(margin_refusal(self.terrain, self.fluids, ((105, 65, 100), (105, 66, 100))))
        self.fluids.observe((106, 67, 100), LAVA_ID, 2.0)
        self.assertIsNone(self.refusal(105, 65, 100))
        self.assertEqual(margin_refusal(self.terrain, self.fluids, ((105, 65, 100), (105, 66, 100))), LAVA_NEAR)

    def test_swimming_applies_the_margin_to_a_diagonal_lava(self):
        def line():
            return line_refusal(self.terrain, self.fluids, (108.5, 64.2, 99.5), (110, 99), LEVEL)
        self.assertIsNone(line())
        self.fluids.observe((111, LEVEL, 98), LAVA_ID, 2.0)
        self.assertEqual(line(), "hazard_on_path")


class ContactTests(MapCase):
    """LAV-03 : seul un contact avec une case où la lave ou le feu a été lu fait foi."""

    def contact(self, *position):
        return burning_contact(self.terrain, self.fluids, position)

    def test_lava_is_proven_only_where_the_body_overlaps_it(self):
        self.assertEqual(self.contact(*IN_LAVA), LAVA)
        self.assertEqual(self.contact(104.2, 64.8, 100.5), LAVA)  # un bord du corps suffit
        for position in ((104.2, 65.0, 100.5), (103.5, 64.95, 100.5), SAFE):
            with self.subTest(position):
                self.assertIsNone(self.contact(*position))
        for cell in [cell for cell, seen in self.fluids.cells.items() if seen.kind == LAVA]:
            del self.fluids.cells[cell]
        self.assertIsNone(self.contact(*IN_LAVA))  # lave jamais lue : rien n'est supposé

    def test_flowing_lava_counts_only_up_to_its_lowest_height(self):
        self.fluids.observe((106, 65, 100), "minecraft:flowing_lava", 2.0)
        self.assertEqual(self.contact(106.5, 65.0, 100.5), LAVA)
        self.assertIsNone(self.contact(106.5, 65.5, 100.5))

    def test_a_fire_block_that_was_read_and_not_contradicted(self):
        self.terrain.placed((106, 65, 100), FIRE_ID, 2.0)
        self.assertEqual(self.contact(106.5, 65.0, 100.5), FIRE)
        self.terrain.observe((106, 65, 100), "empty", None, 3.0, "probe")  # regard passé au-dessus de sa base
        self.assertEqual(self.contact(106.5, 65.0, 100.5), FIRE)
        self.terrain.observe((106, 65, 100), "empty", None, 4.0, "walk")
        self.assertIsNone(self.contact(106.5, 65.0, 100.5))

    def test_a_contact_is_kept_for_a_bounded_time_in_its_dimension(self):
        memory = FireMemory()
        memory.note(LAVA, 10.0, "monde")
        self.assertEqual(memory.cause(24.9, "monde"), LAVA)
        self.assertIsNone(memory.cause(25.0, "monde"))
        self.assertIsNone(memory.cause(11.0, "autre"))
        memory.note(FIRE, 11.0, "monde")  # huit secondes de feu n'abrègent pas quinze secondes de lave
        self.assertEqual(memory.cause(24.0, "monde"), LAVA)
        memory.clear()
        self.assertIsNone(memory.cause(11.0, "monde"))


class RouteTests(MapCase):
    def columns(self, route):
        return None if route is None else [spot.column for spot in route]

    def test_the_nearest_safe_ground_is_beyond_the_margin(self):
        route = self.view().to_ground()
        self.assertEqual(self.columns(route), [(103, 100), (104, 100), (105, 100)])
        self.assertEqual((route[-1].feet, route[-1].kind), (65, GROUND))

    def test_ground_that_is_only_inside_the_margin_is_not_safe(self):
        for cell in list(self.terrain.cells):
            if (cell[0], cell[2]) not in LAVA_POOL and not (100 <= cell[0] <= 104 and 98 <= cell[2] <= 102):
                del self.terrain.cells[cell]
        # Jamais un sol sûr. Mais LAV-03 demande de sortir : dans la lave, il reste le dernier recours, et la réaction
        # s'y arrête avec son propre motif, ``margin_ground`` (``test_screen_fire.MarginGroundTests``).
        self.assertIsNone(self.view().to_ground())
        route = self.view().to_margin()
        self.assertEqual(self.columns(route), [(103, 100), (104, 100)])
        self.assertFalse(self.view().safe(route[-1]))

    def test_standing_on_margin_ground_is_out_of_the_lava_but_not_safe(self):
        for position, posed in (((104.5, 65.0, 100.5), True), ((103.9, 65.0, 100.5), True), (IN_LAVA, False),
                                ((104.5, 65.3, 100.5), False)):
            with self.subTest(position):
                view = self.view(position)
                self.assertEqual((view.posed(), view.standing_safe()), (posed, False))

    def test_margin_ground_leads_to_the_water_only_by_its_own_route(self):
        for x in range(104, 107):
            for z in (99, 101):
                self.fluids.observe((x, LEVEL, z), LAVA_ID, 2.0)
        view = self.view((104.5, 65.0, 100.5))
        self.assertIsNone(view.water_spot((105, 100)))  # la règle ordinaire reste stricte
        self.assertEqual(self.columns(view.to_water_by_margin()), [(x, 100) for x in range(104, 109)])

    def test_a_hazard_a_wall_or_the_zone_moves_or_ends_the_route(self):
        self.terrain.placed((105, 64, 100), "minecraft:magma_block", 2.0)
        self.assertNotEqual(self.view().to_ground()[-1].column, (105, 100))
        self.setUp()
        self.assertIsNone(self.view(
            zone_ok=lambda position: 100 < position[0] < 105 and 98 < position[2] < 103).to_ground())
        self.assertIsNone(self.view(reach=1).to_ground())

    def test_the_way_to_the_water_uses_safe_ground_only(self):
        route = self.view(SAFE).to_water()
        self.assertEqual(self.columns(route), [(105, 100), (106, 100), (107, 100), (108, 100)])
        self.assertEqual((route[-1].kind, route[-1].feet), (WATER, LEVEL))
        for z in range(96, 105):
            self.fluids.observe((106, 64, z), LAVA_ID, 2.0)
        self.assertIsNone(self.view((105.5, 65.0, 100.5)).to_water())

    def test_water_in_the_margin_or_not_seen_is_not_a_goal(self):
        for cell in [cell for cell, seen in self.fluids.cells.items() if seen.kind == WATER]:
            del self.fluids.cells[cell]
        self.assertIsNone(self.view(SAFE).to_water())
        self.setUp()
        for x in range(107, 112):
            self.fluids.observe((x, 63, 100), LAVA_ID, 2.0)
        self.assertIsNone(self.view(SAFE).to_water())

    def test_a_straight_line_never_sweeps_a_refused_column(self):
        view = self.view(SAFE)
        self.assertEqual(view.next_end(view.to_water(), view.water_spot).column, (108, 100))
        self.terrain.placed((106, 65, 101), STONE, 2.0)
        view = self.view((105.5, 65.0, 100.95))  # le corps déborde sur la rangée du bloc
        self.assertEqual(view.next_end(view.to_water(), view.water_spot).column, (105, 100))


class MonitorTests(unittest.TestCase):
    def test_a_loss_of_health_does_not_stop_but_the_other_guards_do(self):
        watch = FireWatch(0.0, zone_ok=lambda position: position[0] < 110)
        self.assertIsNone(watch.step(SwimReading(0.1, SAFE, 0.0, 20), 0.1))
        self.assertIsNone(watch.step(SwimReading(0.2, SAFE, 0.0, 3), 0.2))
        self.assertEqual(watch.step(SwimReading(0.3, SAFE, 0.0, 0), 0.3), "dead")
        self.assertEqual(watch.step(SwimReading(0.4, (111.0, 65.0, 100.5), 0.0, 20), 0.4), "out_of_zone")
        self.assertEqual(watch.step(SwimReading(0.4, SAFE, 0.0, 20), 0.8), "stale")
        self.assertIsNone(watch.step(SwimReading(0.6), 0.6))
        self.assertEqual(watch.step(SwimReading(0.9), 0.9), "unreadable")

    def test_a_run_on_the_ground_is_bounded_and_kept_on_its_line(self):
        def run(position, yaw=-90.0, at=0.1):
            monitor = RunMonitor(SAFE, Spot((109, 100), 65, GROUND), False, 0.0)
            return monitor.step(SwimReading(at, position, yaw), at)
        self.assertIsNone(run((106.0, 65.0, 100.5)))
        self.assertEqual(run((109.3, 65.0, 100.5)), "arrived")
        self.assertEqual(run((106.0, 65.0, 101.0)), "off_course")
        self.assertEqual(run((106.0, 65.0, 100.5), yaw=-80.0), "heading_lost")
        self.assertEqual(run((106.0, 64.0, 100.5)), "fell")
        self.assertEqual(run((106.0, 65.0, 100.5), at=9.0), "timeout")

    def test_a_run_that_does_not_advance_is_blocked(self):
        monitor, seen = RunMonitor(SAFE, Spot((109, 100), 65, GROUND), False, 0.0), []
        for step in range(1, 20):
            seen.append(monitor.step(SwimReading(step * 0.05, SAFE, -90.0), step * 0.05))
        self.assertIn("path_blocked", seen)

    def test_bounds_must_be_positive_finite_numbers(self):
        for value in (0, -1.0, float("inf"), True, None):
            with self.subTest(value), self.assertRaises(Uncertain):
                FireLimits(ground_speed=value)


if __name__ == "__main__":
    unittest.main()
