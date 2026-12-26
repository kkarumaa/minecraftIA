"""Corrections tirées des essais de l'eau en jeu (1.20.6, solo) : chaque test rejoue **en simulation** le défaut vu,
avec des coordonnées fictives. Aucune fenêtre, aucune entrée réelle."""

import math
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_swim import BOB, CALM_SECONDS

from boat_sim import SimBoat
from minecraftia.boat import lands_on
from minecraftia.goals import HANDS_AGAIN, READ_AGAIN, GoalRun
from minecraftia.sail import DEFAULT_SAIL_LIMITS, Helm, gained, worn
from minecraftia.screen_f3 import _Scan
from minecraftia.screen_observation import ScreenUncertain
from minecraftia.swim import SURFACE, Shore, center, ledge
from minecraftia.terrain import EMPTY, STANDING_EYE, TerrainMap
from minecraftia.water_map import DRY, LAVA, UNKNOWN, FluidMap, skimmed
from test_screen_swim import LEVEL, POND, SwimCase
from test_water_map import pool

EAST = -90.0  # lacet vers +x


class ReadTests(unittest.TestCase):
    """Une gerbe d'eau passe derrière la case vide pendant une seconde : la main, seule illisible, est relue."""

    def reads(self, failures, names, code="unreadable"):
        waits, left = [], [failures]
        run = GoalRun.__new__(GoalRun)
        run.reads, run.env = 0, SimpleNamespace(wait=waits.append)

        def look():
            if left[0]:
                left[0] -= 1
                raise ScreenUncertain(code, "illisible", names)
            return "lu"
        return run.read(look), len(waits)

    def test_a_splash_over_the_hand_is_waited_out(self):
        self.assertEqual(self.reads(HANDS_AGAIN, ["empty_hands"]), ("lu", HANDS_AGAIN))

    def test_other_fields_and_a_lasting_doubt_still_stop(self):
        for failures, names, code in ((HANDS_AGAIN + 1, ["empty_hands"], "unreadable"),
                                      (READ_AGAIN + 1, ["empty_hands", "position"], "unreadable"),
                                      (1, ["empty_hands"], "masked")):
            with self.subTest(names=names, code=code), self.assertRaises(ScreenUncertain):
                self.reads(failures, names, code)


class HelmTests(unittest.TestCase):
    """Le regard du passager tourne avec le bateau : son lacet donne le cap, même à l'arrêt."""

    def test_the_heading_is_known_before_any_move(self):
        helm = Helm((10.0, 0.0), LEVEL, bow=EAST)
        helm.add(0.0, (0.0, 64.1, 0.0), 30.0)  # le regard peut viser ailleurs que l'avant du bateau
        self.assertTrue(helm.tracked)
        self.assertAlmostEqual(helm.gap(), 0.0)
        helm.add(0.1, (0.0, 64.1, 0.0), 50.0)
        self.assertAlmostEqual(helm.gap(), -20.0)

    def test_a_heading_lost_by_a_cut_is_read_again_from_one_straight_stroke(self):
        """Vu en jeu : sans étalonnage, la glissade d'un virage passait pour le cap et le bateau zigzaguait."""
        helm = Helm((10.0, 0.0), LEVEL)
        for step in range(5):
            helm.add(0.05 * step, (0.1 * step, 64.1, 0.0), 30.0)
        self.assertTrue(helm.tracked)
        self.assertAlmostEqual(helm.gap(), 0.0)
        helm.spin(0.2, 0.2)
        for step in range(5, 45):  # le bateau glisse toujours vers l'est, mais il a tourné de 40°
            helm.add(0.05 * step, (0.4 + 0.02 * step, 64.1, 0.0), 70.0)
        self.assertAlmostEqual(helm.heading, EAST + 40.0)
        turning = Helm((10.0, 0.0), LEVEL)
        for step in range(5):
            turning.add(0.05 * step, (0.1 * step, 64.1, 0.0), 30.0 + 5.0 * step)
        self.assertFalse(turning.tracked)  # un bateau qui tourne encore n'étalonne rien

    def test_the_rotation_still_to_come_is_not_asked_twice(self):
        helm = Helm((10.0, 0.0), LEVEL, bow=EAST - 40.0)
        helm.add(0.0, (0.0, 64.1, 0.0), 0.0)
        self.assertAlmostEqual(helm.gap(), 40.0)
        boat, ticks = SimBoat(0.5, 64.1, 0.5), 4  # même règle de rotation que le jeu : 0,2 s d'appui, 40° en tout
        world = SimpleNamespace(current=(0.0, 0.0), surface=64.9, blocks_box=lambda box: False)
        for _ in range(ticks):
            boat.tick(world, {"right"})
        helm.add(0.2, (0.0, 64.1, 0.0), boat.yaw)
        helm.spin(0.2, 0.05 * ticks)
        self.assertLess(abs(helm.gap()), 2.0)
        for _ in range(20):
            boat.tick(world, ())
        helm.add(1.2, (0.0, 64.1, 0.0), boat.yaw)
        self.assertLess(abs(helm.gap()), 2.0)

    def test_a_fast_straight_line_corrects_a_wrong_heading(self):
        helm = Helm((20.0, 0.0), LEVEL, bow=0.0)
        for index in range(6):
            helm.add(0.1 * index, (0.6 * index, 64.1, 0.0), 0.0)
        self.assertAlmostEqual(helm.gap(), 0.0)

    def test_a_slanted_push_stays_in_a_lane_of_three_columns(self):
        for degrees in (3.0, 5.0):
            helm = Helm((15.0, 0.0), LEVEL, bow=EAST + degrees)
            helm.add(0.0, (0.0, 64.1, 0.0), 0.0)
            side = helm.order().forward * DEFAULT_SAIL_LIMITS.push_speed * math.sin(math.radians(degrees))
            self.assertLessEqual(side, DEFAULT_SAIL_LIMITS.sway + 1e-6)


class RecoverTests(unittest.TestCase):
    def test_the_boat_mends_between_strikes(self):
        self.assertEqual(worn(()), 0.0)
        self.assertAlmostEqual(worn((0.0, 0.25)), 15.0)
        self.assertAlmostEqual(worn((0.0, 5.0)), 10.0)
        self.assertGreater(worn([0.25 * index for index in range(8)]), DEFAULT_SAIL_LIMITS.strength)

    def test_an_oblique_look_still_lands_on_the_bank(self):
        shore = Shore((5, 64, 5), (4, 65, 5))
        seat = (5.72, 64.1, 5.5)
        self.assertTrue(lands_on(shore, seat, 90.0))
        self.assertTrue(lands_on(shore, seat, 70.0))
        self.assertFalse(lands_on(shore, seat, EAST))


class LedgeTests(unittest.TestCase):
    def test_a_player_held_over_the_water_stands_on_the_next_block(self):
        terrain, fluids = pool()
        self.assertEqual(ledge(terrain, fluids, (4.9 + 0.2, 65.0, 5.5)), (4, 5))
        for position in ((4.5, 65.0, 5.5), (5.5, 65.0, 5.5), (5.1, 64.7, 5.5)):  # au sol, au-dessus, dans l'eau
            with self.subTest(position=position):
                self.assertIsNone(ledge(terrain, fluids, position))


class ReadingTests(unittest.TestCase):
    def scan(self, *rows, unreadable=None, height=1104):
        scan = _Scan(texts={("right", row): text for row, text in rows}, layout=(2752, height, 4, 2, 9))
        if unreadable is not None:
            scan.unreadable["right"], scan.unreadable_slots = 1, {("right", unreadable)}
        return scan

    def test_a_line_glued_to_a_tag_hides_no_header(self):
        rows = (10, "minecraft:stone"), (12, "#minecraft:mineable/pickaxe")
        self.assertFalse(self.scan(*rows, unreadable=11).may_hide_header("right"))
        self.assertTrue(self.scan(rows[1], unreadable=11).may_hide_header("right"))  # après une rangée vide
        self.assertTrue(self.scan(rows[0], unreadable=11).may_hide_header("right"))  # avant une ligne inconnue

    def test_a_full_column_proves_no_absence(self):
        last = (1104 // 4 - 2) // 9 - 1
        for row, full in ((last, True), (last - 1, True), (last - 2, False)):
            with self.subTest(row=row):
                self.assertIs(self.scan((row, "x")).overflows("right"), full)


class BobTests(unittest.TestCase):
    def test_a_grazing_look_of_a_swimmer_does_not_empty_the_ground(self):
        eye = 0.5, 64.0 + 0.4 + STANDING_EYE, 0.5
        pitch = math.degrees(math.atan2(eye[1] - 65.02, 9.0))  # passe à 2 cm au-dessus du sol, à 9 blocs
        still, moving = TerrainMap(), TerrainMap()
        still.clear_ray(eye, 0.0, pitch, 1.0)
        moving.clear_ray(eye, 0.0, pitch, 1.0, bob=BOB)
        empty = {cell for cell, seen in still.cells.items() if seen.state == EMPTY}
        kept = {cell for cell, seen in moving.cells.items() if seen.state == EMPTY}
        self.assertLess(kept, empty)
        self.assertIn((0, 65, 3), kept)


class LaneTests(unittest.TestCase):
    """Barre d'un tronçon : suivre la ligne, prévoir la glissade, ne pas revenir pour un petit dépassement."""

    def helm(self, *points, shore=None, end=(0.0, 10.0)):
        helm = Helm(end, 64, shore=shore, bow=0.0)
        for index, (x, z) in enumerate(points):
            helm.add(index * 0.1, (x, 64.1, z), 0.0)
        return helm

    def test_a_boat_beside_its_lane_comes_back_early(self):
        self.assertAlmostEqual(self.helm((0.0, 0.0), (0.0, 0.0)).gap(), 0.0)
        beside = self.helm((0.0, 0.0), *[(0.5, 1.0)] * 3)
        self.assertGreater(beside.gap(), DEFAULT_SAIL_LIMITS.tolerance)  # à l'est de la ligne : vers l'ouest
        aim_at_end = math.degrees(math.atan2(0.5, 9.0))
        self.assertLess(aim_at_end, DEFAULT_SAIL_LIMITS.tolerance)  # viser la fin seule ne corrigeait rien

    def test_the_turn_back_starts_before_the_lane_is_reached(self):
        coming = self.helm((0.6, 1.0), (0.5, 1.3), (0.4, 1.6))  # revient à 1 bloc/s de côté
        coming.start = (0.0, 0.0)
        self.assertLess(coming.gap(), 0.5)

    def test_a_small_overshoot_in_open_water_is_an_arrival(self):
        self.assertTrue(self.helm((0.0, 0.0), (0.0, 11.8)).reached)
        self.assertFalse(self.helm((0.0, 0.0), (0.0, 8.2)).reached)
        self.assertFalse(self.helm((0.0, 0.0), (0.0, 12.2)).reached)

    def test_a_boat_still_sliding_along_the_bank_has_not_docked(self):
        shore = Shore((0, 64, 9), (0, 65, 10))
        z = 9.31
        still = self.helm((0.5, 0.0), *[(0.4, z)] * 4, shore=shore, end=(0.5, z))
        sliding = self.helm((0.5, 0.0), (0.0, z), (0.2, z), (0.4, z), shore=shore, end=(0.5, z))
        self.assertEqual((still.reached, sliding.reached), (True, False))


class GainedTests(unittest.TestCase):
    BOAT, EMPTY = ("minecraft:oak_boat", 1), (None, 0)

    def test_only_cells_read_twice_prove_the_boat_came_back(self):
        item = self.BOAT[0]
        self.assertTrue(gained([self.EMPTY, None], [self.BOAT, None], item))
        self.assertFalse(gained([None, self.EMPTY], [self.BOAT, self.EMPTY], item))  # case illisible devenue lisible
        self.assertFalse(gained([self.BOAT], [self.BOAT], item))
        self.assertFalse(gained([self.EMPTY], [self.BOAT, self.EMPTY], item))


class SkimTests(unittest.TestCase):
    """Un regard rasant prouve l'air au-dessus d'une eau vue, mais rien au-dessus d'une berge."""

    EYE = 100.5, 66.4, 100.5

    def glance(self, height, far):
        """Regard qui passe à ``height`` (cote) au-dessus de la case z = 104 et touche l'eau plus loin."""
        pitch = math.degrees(math.atan2(self.EYE[1] - height, 104.0 - self.EYE[2] + 0.5))
        return skimmed(self.EYE, 0.0, pitch, (100, 64, far))

    def test_a_low_look_over_seen_water_proves_the_air_above_it(self):
        self.assertIn((100, 65, 104), self.glance(65.4, 106))
        self.assertNotIn((100, 65, 104), self.glance(65.8, 110))  # trop haut : une eau à mi-hauteur serait possible
        fluids = FluidMap("minecraft:overworld")
        fluids.skims[(100, 65, 104)] = 1.0
        self.assertEqual(fluids.state((100, 65, 104)), UNKNOWN)  # rien en dessous : une nappe mince reste possible
        fluids.observe((100, 64, 104), "minecraft:water", 2.0)
        self.assertEqual(fluids.state((100, 65, 104)), DRY)
        fluids.observe((100, 65, 104), "minecraft:lava", 3.0)
        self.assertEqual(fluids.state((100, 65, 104)), LAVA)  # une lecture directe l'emporte
        old = FluidMap("minecraft:overworld")
        old.skims[(100, 65, 104)] = 1.0
        self.assertEqual(old.recent(100.0, 10.0).skims, {})


class SwimTests(SwimCase):
    def test_a_calm_water_is_not_measured_again_for_the_next_segment(self):
        def lasted(calm):
            swimmer = self.build()
            began = self.clock()
            swimmer.calm = (began - calm, swimmer.reader.read().position[::2]) if calm is not None else None
            swimmer.swim((108, 100))
            self.ends("arrived", "arrived")
            return self.clock() - began
        self.assertLess(lasted(1.0), lasted(None) - 0.3)
        self.assertAlmostEqual(lasted(CALM_SECONDS + 1.0), lasted(None), delta=0.2)

    def test_a_current_leaves_no_calm_behind(self):
        for current, calm in (((0.0, 0.0), True), ((0.0, 0.5), False)):
            with self.subTest(current=current):
                swimmer = self.build(current=current).swim((106, 100))
                self.assertIs(swimmer.calm is not None, calm)

    def test_a_current_met_after_a_calm_water_is_measured(self):
        swimmer = self.build(current=(0.0, 1.0))
        swimmer.calm = self.clock(), swimmer.reader.read().position[::2]  # eau crue calme
        swimmer.swim((108, 100))
        self.assertGreater(swimmer.drift[1], 0.0)  # remesurée ; la berge toute proche retient le nageur

    def test_a_look_pierces_the_same_water_whatever_the_height_of_the_eye(self):
        swimmer = self.build()
        swimmer.level = LEVEL
        for height in (63.9, 64.3, 65.0):
            with self.subTest(height=height):
                eye = 101.5, height + STANDING_EYE, 100.5
                point, pierced = swimmer._pierce((101.5, height, 100.5), (110, 62, 100))
                self.assertEqual(pierced, (105, LEVEL, 100))
                self.assertAlmostEqual(point[1], LEVEL + SURFACE)
                self.assertGreater(eye[1], point[1])
        self.assertEqual(swimmer._pierce((101.5, 64.3, 100.5), (106, 66, 100))[1], (106, 66, 100))  # tête d'une berge

    def test_the_swimmer_looks_ahead_without_leaving_its_line(self):
        swimmer = self.build()
        self.assertIn((109, 100), POND)
        del self.fluids.cells[(109, LEVEL, 100)]
        learnt, pitch, turned = [], [0.0], self.desktop.on_input

        def on_input(event):
            pitch[0] += event[2] * self.world.gain if event[0] == "move" else 0.0
            turned(event)
        self.desktop.on_input = on_input
        read = self.world.read
        self.world.read = lambda: replace(read(), pitch=pitch[0])
        swimmer.learn, swimmer._learn = object(), lambda learn: learnt.append(pitch[0]) or 1
        swimmer.swim((107, 100))
        self.ends("arrived", "arrived")
        self.assertTrue(learnt)
        self.assertTrue(all(0.0 < seen < 60.0 for seen in learnt), learnt)
        self.assertLessEqual(math.dist(swimmer.final.position[::2], center((107, 100))), 1.0)


if __name__ == "__main__":
    unittest.main()
