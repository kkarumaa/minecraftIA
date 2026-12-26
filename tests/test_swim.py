"""Nage de surface (EAU-03, EAU-04, EAU-07, EAU-08) : décisions pures de ``minecraftia.swim`` et simulateur d'eau
(``water_sim``). **En simulation**, horloge simulée : aucune fenêtre Minecraft, aucune entrée réelle."""

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from minecraftia.lava import lava_reach
from minecraftia.screen_walk import heading
from minecraftia.state import Uncertain
from minecraftia.swim import (
    ARRIVED,
    DEFAULT_SWIM_LIMITS,
    HEAD_OUT,
    DriftMeter,
    ExitMonitor,
    RiseMonitor,
    SafetyWatch,
    Shore,
    SwimLimits,
    SwimMonitor,
    SwimReading,
    center,
    column_ahead,
    compensate,
    flat,
    ground_hazard,
    head_out,
    known_banks,
    line_refusal,
    locate,
    nearest_water,
    surface_level,
    swimmable,
    water_lengths,
    water_path,
    water_route,
)
from screen_fixtures import FakeClock
from water_sim import STONE, SwimBody, WaterWorld

LEVEL = 64
POND = {(x, z) for x in range(10) for z in range(3)}
START = (0.5, 64.2, 1.5)
EAST = -90.0  # lacet vers +x
LAVA = "minecraft:lava"
LIMITS = DEFAULT_SWIM_LIMITS


def world(position=START, *, water=POND, **options):
    return WaterWorld(FakeClock(), water, position, **options)


def drive(sim, step, *keys, seconds=30.0):
    """Tient ``keys`` tant que ``step(lecture, heure)`` les rend ; ``None`` finit. Tout est relâché à la fin."""
    sim.press(*keys)
    until = sim.clock() + seconds
    try:
        while sim.clock() < until:
            keep = step(sim.read(), sim.clock())
            if keep is None:
                return
            sim.release(*(sim.keys - set(keep)) or ("none",))
        raise AssertionError("Le moniteur n'a pas borné le maintien.")
    finally:
        sim.release()


def rise(sim, *keys, settle=0.0):
    monitor, out = RiseMonitor(sim.clock(), LEVEL, settle=settle), []

    def step(reading, now):
        out.append(monitor.step(reading, now))
        return keys if out[-1] is None else None
    drive(sim, step, *keys)
    return out[-1], monitor.final


def drift_of(sim):
    meter, began = DriftMeter(), sim.clock()

    def step(reading, now):
        meter.add(reading)
        return {"jump"} if now - began < LIMITS.drift_seconds else None
    drive(sim, step, "jump")
    return meter.value()


def swim(sim, end, drift=(0.0, 0.0)):
    """Tronçon jusqu'à ``end``, cap compensé pour ``drift`` : ``(motif, lecture après l'arrêt)``."""
    start = flat(sim.position)
    sim.yaw, ground = compensate(start, end, drift)
    monitor, why = SwimMonitor(start, end, sim.yaw, ground, sim.clock()), []

    def step(reading, now):
        why.append(monitor.step(reading, now))
        return {"jump", "forward"} if why[-1] is None else None
    drive(sim, step, "jump", "forward")
    return why[-1], rise(sim, "jump", settle=LIMITS.settle)[1]


class WaterSimTests(unittest.TestCase):
    def test_jump_floats_and_nothing_sinks(self):
        sim = world()
        rise(sim, "jump", settle=3.0)
        self.assertFalse(sim.head_under)
        for _ in range(500):
            sim.read()
        self.assertTrue(sim.head_under)
        self.assertAlmostEqual(sim.position[1], 61.0)  # posé au fond
        self.assertEqual(rise(sim, "jump")[0], HEAD_OUT)

    def test_air_runs_out_then_drowning_hurts_and_the_screen_reads_full(self):
        sim = world((0.5, 61.0, 1.5))
        seen = [sim.read() for _ in range(900)]
        self.assertIn(10, {reading.air for reading in seen})
        self.assertLess(sim.health, 20)
        self.assertEqual(seen[-1].air, 20)  # aucune bulle dessinée : la limite connue de l'écran
        rise(sim, "jump", settle=3.0)
        self.assertGreater(sim.air_ticks, 60)  # l'air revient, tête sortie

    def test_a_current_carries_a_floating_body(self):
        drift = drift_of(world(current=(0.6, 0.0)))
        self.assertAlmostEqual(drift[0], 0.6, delta=0.08)
        self.assertAlmostEqual(drift[1], 0.0, delta=0.01)

    def test_a_body_may_have_a_heading_of_its_own(self):
        class Boat(SwimBody):
            def heading(self, sim):
                return EAST
        sim = world(yaw=0.0, body=Boat())  # regard vers +z, cap vers +x
        sim.press("jump", "forward")
        for _ in range(100):
            reading = sim.read()
        self.assertGreater(reading.position[0], 2.0)
        self.assertAlmostEqual(reading.position[2], 1.5, delta=0.01)
        self.assertEqual(reading.yaw, 0.0)


class PathTests(unittest.TestCase):
    def setUp(self):
        self.terrain, self.fluids = world().maps()

    def refusal(self, column=(8, 1), position=START, **options):
        return line_refusal(self.terrain, self.fluids, position, column, LEVEL, **options)

    def test_a_line_of_seen_water_is_accepted(self):
        self.assertIsNone(self.refusal())
        self.assertEqual(surface_level(self.terrain, self.fluids, START), LEVEL)
        self.assertIsNone(surface_level(self.terrain, self.fluids, (-1.5, 65.0, 1.5)))

    def test_an_unseen_cell_refuses_the_line_even_at_its_ends(self):
        for column in ((0, 1), (4, 1), (8, 1)):
            with self.subTest(column):
                self.setUp()
                del self.fluids.cells[(column[0], LEVEL, column[1])]
                self.assertEqual(self.refusal(), "unseen_on_path")

    def test_lava_blocks_distance_and_known_failures_refuse(self):
        self.assertEqual(self.refusal(limits=SwimLimits(max_distance=5.0)), "too_far")
        self.assertEqual(self.refusal(avoid={(4, 1)}), "path_blocked")
        self.fluids.observe((5, LEVEL, 0), LAVA, 2.0)
        self.assertEqual(self.refusal(), "hazard_on_path")
        self.setUp()
        self.terrain.placed((4, LEVEL + 1, 1), STONE, 2.0)
        self.assertEqual(self.refusal(), "path_blocked")

    def test_a_route_goes_around_a_failed_column_by_straight_legs(self):
        here = (3.7, 64.3, 1.5)
        route = water_route(self.terrain, self.fluids, here, (8, 1), LEVEL, {(4, 1)})
        self.assertEqual(route[-1], (8, 1))
        self.assertNotIn((4, 1), route)
        for column in route:
            self.assertIsNone(self.refusal(column, here, avoid={(4, 1)}, started=True))
            x, z = center(column)
            here = (x, 64.3, z)

    def test_no_route_through_a_closed_row_or_to_a_failed_goal(self):
        for avoid in ({(4, 0), (4, 1), (4, 2)}, {(8, 1)}):
            self.assertIsNone(water_route(self.terrain, self.fluids, START, (8, 1), LEVEL, avoid))


class BankTests(unittest.TestCase):
    ENTRY = Shore((0, LEVEL, 1), (-1, LEVEL + 1, 1), "entry")

    def setUp(self):
        self.terrain, self.fluids = world().maps()

    def banks(self, **options):
        return known_banks(self.terrain, self.fluids, START, LEVEL, **options)

    def hide_ground_fluids(self):
        """Berge en herbe : la ligne de fluide sort de l'écran, aucune case hors de l'eau n'est prouvée sèche."""
        for cell in [cell for cell in self.fluids.cells if (cell[0], cell[2]) not in POND]:
            del self.fluids.cells[cell]

    def test_the_nearest_bank_comes_first_and_the_others_follow(self):
        banks = self.banks()
        self.assertEqual(banks[0].column, (-1, 1))
        self.assertGreater(len({bank.column for bank in banks}), 3)

    def test_a_near_bank_one_block_higher_is_never_an_exit(self):
        """Mesuré en jeu : le joueur ne s'y hisse pas."""
        self.terrain, self.fluids = world(blocks={(-1, LEVEL + 1, 1)}).maps()
        for cell in [cell for cell in self.fluids.cells
                     if (cell[0], cell[2]) not in POND and (cell[0], cell[2]) not in ((-1, 1), (10, 1))]:
            del self.fluids.cells[cell]
        self.assertEqual([bank.column for bank in self.banks()], [(10, 1)])

    def test_a_doubtful_bank_is_not_used_but_the_entry_is(self):
        self.hide_ground_fluids()
        self.assertEqual(self.banks(), ())
        self.assertEqual(self.banks(entries=(self.ENTRY,)), (self.ENTRY,))

    def test_an_entry_that_is_no_longer_open_or_reachable_is_dropped(self):
        def block():
            self.terrain.placed((-1, LEVEL + 1, 1), STONE, 2.0)
            self.terrain.placed((-1, LEVEL + 2, 1), STONE, 2.0)

        def lava():
            self.fluids.observe((-2, LEVEL + 1, 1), LAVA, 2.0)

        def cut():
            for z in range(3):
                del self.fluids.cells[(4, LEVEL, z)]
        for change, position in ((block, START), (lava, START), (cut, (8.5, 64.2, 1.5))):
            with self.subTest(change.__name__):
                self.setUp()
                self.hide_ground_fluids()
                change()
                self.assertEqual(known_banks(self.terrain, self.fluids, position, LEVEL, (self.ENTRY,)), ())


class LengthTests(unittest.TestCase):
    """Un seul parcours de l'eau pour toutes les berges : mêmes longueurs que ``water_path``, lave comprise."""

    def test_one_walk_gives_the_length_of_every_path(self):
        for lava in (None, (3, LEVEL, 1)):
            sim = world()
            terrain, fluids = sim.maps()
            if lava is not None:
                fluids.observe(lava, "minecraft:lava", 0.0)
            start = nearest_water(terrain, fluids, START, LEVEL)
            goals = sorted(POND | {(99, 99)})
            for avoid in ((), (goals[len(goals) // 2],)):
                paths = {goal: water_path(terrain, fluids, start, goal, LEVEL, avoid) for goal in goals}
                self.assertEqual(water_lengths(terrain, fluids, start, goals, LEVEL, avoid),
                                 {goal: len(path) for goal, path in paths.items() if path is not None})
            hot = lava_reach(fluids)
            for goal in goals:
                self.assertEqual(swimmable(terrain, fluids, goal, LEVEL, hot), swimmable(terrain, fluids, goal, LEVEL))


class LocateTests(unittest.TestCase):
    def test_water_is_said_when_seen_and_dry_land_only_when_proven(self):
        terrain, fluids = world().maps()
        bank = (-0.5, 65.0, 1.5)
        cases = (((0.5, 64.3, 1.5), False, True, None), ((0.5, 61.0, 1.5), True, True, None),
                 (bank, True, False, (-1, 65, 1)), (bank, False, None, None),  # un joueur qui bouge n'est pas posé
                 ((-0.5, 65.4, 1.5), True, None, None), ((-20.5, 65.0, 1.5), True, None, None))
        for position, still, in_water, feet in cases:
            with self.subTest(position=position, still=still):
                wet, shore = locate(terrain, fluids, position, still)
                self.assertIs(wet, in_water)
                self.assertEqual(None if shore is None else shore.feet, feet)


class DriftTests(unittest.TestCase):
    def test_still_water_is_a_straight_heading(self):
        yaw, ground = compensate((0.0, 0.0), (5.0, 0.0), (0.0, 0.0))
        self.assertAlmostEqual(yaw, heading((0.0, 0.0), (5.0, 0.0)))
        self.assertAlmostEqual(ground, LIMITS.speed)

    def test_a_drift_that_swimming_cannot_beat_is_refused(self):
        self.assertIsNone(compensate((0.0, 0.0), (5.0, 0.0), (0.0, 2.2)))  # de côté
        self.assertIsNone(compensate((0.0, 0.0), (5.0, 0.0), (-2.0, 0.0)))  # de face
        self.assertIsNotNone(compensate((0.0, 0.0), (5.0, 0.0), (1.6, 0.0)))

    def test_too_short_a_measure_is_not_a_drift(self):
        meter = DriftMeter()
        self.assertIsNone(meter.value())
        for at in (1.0, 1.1):
            meter.add(SwimReading(at, START, 0.0))
        self.assertIsNone(meter.value())

    def test_a_measured_drift_is_compensated_by_the_heading(self):
        sim = world((0.5, 64.2, 0.5), current=(0.0, 0.8))
        drift = drift_of(sim)
        why, final = swim(sim, (8.5, 1.5), drift)
        self.assertEqual(why, ARRIVED)
        self.assertLessEqual(math.dist(flat(final.position), (8.5, 1.5)), LIMITS.end_tolerance)

    def test_the_same_drift_ignored_leaves_the_line(self):
        sim = world((0.5, 64.2, 0.5), current=(0.0, 0.8))
        drift_of(sim)
        self.assertEqual(swim(sim, (8.5, 1.5))[0], "off_course")


class SwimTests(unittest.TestCase):
    def test_arrival_is_proven_after_the_movement_key_is_released(self):
        sim = world()
        why, final = swim(sim, (8.5, 1.5))
        self.assertEqual(why, ARRIVED)
        self.assertLessEqual(math.dist(flat(final.position), (8.5, 1.5)), LIMITS.end_tolerance)
        self.assertTrue(head_out(final.position, LEVEL))
        self.assertFalse(sim.on_ground)  # la preuve n'attend ni pose, ni immobilité

    def test_an_obstacle_stops_the_swim_and_names_the_column(self):
        sim = world(hidden={(4, LEVEL, 1), (4, LEVEL + 1, 1)})
        why, final = swim(sim, (8.5, 1.5))
        self.assertEqual(why, "path_blocked")
        self.assertEqual(column_ahead(final.position, (8.5, 1.5)), (4, 1))

    def test_a_lost_heading_and_the_time_bound_stop(self):
        def monitor():
            return SwimMonitor((0.5, 1.5), (8.5, 1.5), EAST, 1.9, 0.0)
        self.assertIsNone(monitor().step(SwimReading(0.1, START, EAST + 3), 0.1))
        self.assertEqual(monitor().step(SwimReading(0.1, START, EAST + 8), 0.1), "heading_lost")
        self.assertEqual(monitor().step(SwimReading(60.0, START, EAST), 60.0), "timeout")


class RiseTests(unittest.TestCase):
    def test_a_sunk_player_surfaces_within_the_bound(self):
        sim = world((0.5, 61.0, 1.5))
        why, final = rise(sim, "jump")
        self.assertEqual(why, HEAD_OUT)
        self.assertTrue(head_out(final.position, LEVEL, LIMITS.head_margin))

    def test_a_rise_that_fails_or_cannot_be_read_ends_without_a_proof(self):
        for blind, expected in ((False, "not_surfaced"), (True, "unreadable")):
            with self.subTest(expected):
                sim = world((0.5, 61.0, 1.5))
                sim.blind = lambda now, blind=blind: blind
                began = sim.clock()
                self.assertEqual(rise(sim), (expected, None))
                self.assertLess(sim.clock() - began, LIMITS.rise_seconds + 0.1)

    def test_the_proof_waits_for_the_settling_time(self):
        sim = world()
        began = sim.clock()
        final = rise(sim, "jump", settle=LIMITS.settle)[1]
        self.assertGreaterEqual(final.at - began, LIMITS.settle)


class SafetyTests(unittest.TestCase):
    def watch(self, **options):
        options.setdefault("zone_ok", lambda position: True)
        return SafetyWatch(0.0, min_health=12, **options)

    def run_with(self, readings, watch=None):
        watch = watch or self.watch()
        for reading in readings:
            why = watch.step(reading, reading.at)
            if why is not None:
                return why, reading.at
        return None, None

    def steady(self, until=3.0, **changes):
        values = {"position": START, "yaw": EAST, "health": 20, "air": 20, **changes}
        return [SwimReading(i / 10, **values) for i in range(1, int(until * 10) + 1)]

    def test_a_readable_healthy_swimmer_continues(self):
        self.assertEqual(self.run_with(self.steady()), (None, None))

    def test_low_air_stops_at_the_threshold(self):
        self.assertEqual(self.run_with(self.steady(air=11))[0], None)
        self.assertEqual(self.run_with(self.steady(air=10))[0], "low_air")

    def test_unread_air_or_health_is_tolerated_briefly_then_stops(self):
        for name in ("air", "health"):
            with self.subTest(name):
                why, at = self.run_with(self.steady(**{name: None}))
                self.assertEqual(why, f"{name}_unknown")
                self.assertGreater(at, LIMITS.vitals_blind)

    def test_low_health_and_any_loss_stop(self):
        self.assertEqual(self.run_with(self.steady(health=11))[0], "low_health")
        self.assertEqual(self.run_with([*self.steady(1.0), SwimReading(1.1, START, EAST, 19, 20)])[0], "damage")

    def test_unreadable_or_old_readings_stop(self):
        why, at = self.run_with([SwimReading(i / 10) for i in range(1, 20)])
        self.assertEqual(why, "unreadable")
        self.assertLess(at, 0.7)
        self.assertEqual(self.watch().step(self.steady()[0], 1.0), "stale")

    def test_leaving_the_zone_stops(self):
        self.assertEqual(self.run_with(self.steady(), self.watch(zone_ok=lambda position: False))[0], "out_of_zone")

    def test_a_head_that_goes_back_under_stops(self):
        watch = self.watch()
        sunk = self.steady(position=(0.5, 62.0, 1.5))
        self.assertIsNone(self.run_with(sunk, watch)[0])  # avant la première remontée : elle est en cours
        watch = self.watch()
        watch.surfaced(LEVEL)
        why, at = self.run_with(sunk, watch)
        self.assertEqual(why, "head_under")
        self.assertLess(at, 2.0)  # avant le délai où l'air lu plein ne vaut plus rien (EAU-06)


class ExitTests(unittest.TestCase):
    def leave(self, sim, shore):
        """Un essai de sortie : ``(motif, touches tenues à la preuve)``."""
        rise(sim, "jump")
        sim.yaw = heading(flat(sim.position), center(shore.column))
        monitor, state = ExitMonitor(shore, sim.clock()), {"why": None, "keys": None}

        def step(reading, now):
            if monitor.released_at is None:
                state["why"] = monitor.push(reading, now)
                if state["why"] is None:
                    return {"forward"} if monitor.over else {"jump", "forward"}
                return set() if state["why"] == "up" else None
            state["why"], state["keys"] = monitor.land(reading, now), set(sim.keys)
            return set() if state["why"] is None else None
        drive(sim, step, "jump", "forward")
        return state["why"], state["keys"]

    def test_leaving_is_proven_by_a_player_standing_at_the_expected_height(self):
        sim, shore = world((9.5, 64.2, 1.5)), Shore((9, LEVEL, 1), (10, LEVEL + 1, 1))
        self.assertEqual(self.leave(sim, shore), ("landed", set()))
        self.assertAlmostEqual(sim.position[1], 65.0)
        self.assertTrue(sim.on_ground)

    def test_a_bank_out_of_reach_is_missed_within_the_bound(self):
        sim = world((9.5, 64.2, 1.5), blocks={(10, LEVEL + 1, 1)})
        began = sim.clock()
        self.assertEqual(self.leave(sim, Shore((9, LEVEL, 1), (10, LEVEL + 2, 1)))[0], "exit_missed")
        self.assertLess(sim.clock() - began, LIMITS.rise_seconds + LIMITS.exit_seconds)
        self.assertEqual(sim.column(), (9, 1))  # toujours dans la case d'eau

    def test_passing_over_the_bank_or_standing_elsewhere_is_not_a_landing(self):
        shore = Shore((9, LEVEL, 1), (10, LEVEL + 1, 1))
        for position in ((10.5, 65.6, 1.5), (14.5, 65.0, 1.5), (10.5, 64.6, 1.5)):
            with self.subTest(position):
                monitor = ExitMonitor(shore, 0.0)
                monitor.released_at = 0.0
                seen = [monitor.land(SwimReading(i / 10, position, EAST), i / 10) for i in range(1, 30)]
                self.assertNotIn("landed", seen)
                self.assertIn("exit_missed", seen)


class StrayTests(unittest.TestCase):
    """A8 : joueur lu hors de l'eau sur une autre colonne que la berge visée."""

    SHORE = Shore((9, LEVEL, 1), (10, LEVEL + 1, 1))

    def monitor(self, fluids):
        return ExitMonitor(self.SHORE, 0.0, fluids=fluids)

    def test_only_another_column_out_of_the_water_is_a_stray(self):
        _, fluids = world().maps()
        cases = (((10.1, 65.1, 2.2), True), ((10.1, 65.1, 1.8), False),  # colonne voisine, puis berge visée
                 ((9.7, 65.6, 2.2), False), ((9.7, 64.2, 2.2), False))  # au-dessus de l'eau vue, puis dedans
        for position, expected in cases:
            with self.subTest(position):
                monitor = self.monitor(fluids)
                self.assertIs(monitor.stray(SwimReading(0.1, position, EAST), 0.1), expected)
                self.assertEqual(monitor.released_at, 0.1 if expected else None)
        self.assertFalse(self.monitor(fluids).stray(SwimReading(0.1), 0.1))
        self.assertFalse(self.monitor(None).stray(SwimReading(0.1, cases[0][0], EAST), 0.1))

    def test_a_stray_is_judged_once_still_and_missed_when_moving_or_sinking(self):
        _, fluids = world().maps()
        del fluids.cells[(10, LEVEL + 1, 2)]  # rien ne prouve cette colonne sèche
        still = [(10.4, 65.0, 2.4)] * 40
        moving = [(10.1 + i / 50, 65.0, 2.4) for i in range(40)]
        sinking = [(10.4, 65.1 - i / 10, 2.4) for i in range(40)]
        for name, positions, expected, before in (
                ("still", still, "aside", 0.5), ("moving", moving, "exit_missed", 1.8),
                ("sinking", sinking, "exit_missed", 0.6)):
            with self.subTest(name):
                monitor = self.monitor(fluids)
                self.assertTrue(monitor.stray(SwimReading(0.1, positions[0], EAST), 0.1))
                for i, position in enumerate(positions):
                    now = 0.1 + i / 20
                    why = monitor.land(SwimReading(now, position, EAST), now)
                    if why is not None:
                        break
                self.assertEqual(why, expected)
                self.assertLess(now, before)

    def test_known_dangers_of_the_ground(self):
        terrain, fluids = world().maps()
        here = (10.4, 65.0, 2.4)
        self.assertIsNone(ground_hazard(terrain, fluids, here))
        terrain.placed((10, LEVEL, 2), "minecraft:magma_block", 2.0)
        self.assertEqual(ground_hazard(terrain, fluids, here), "bank_hazard")
        fluids.observe((11, LEVEL + 1, 2), LAVA, 2.0)
        self.assertEqual(ground_hazard(terrain, fluids, here), "lava_near")


class LimitsTests(unittest.TestCase):
    def test_a_bound_must_be_a_positive_finite_number(self):
        for value in (0, -1.0, math.inf, True, None):
            with self.subTest(value), self.assertRaises(Uncertain):
                SwimLimits(rise_seconds=value)


if __name__ == "__main__":
    unittest.main()
