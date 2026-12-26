import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from runtime.minecraft_control import ControlError
from runtime.screen_control import InputAborted
from runtime.screen_walk import ScreenWalker

import screen_fixtures as fx
from minecraftia.screen_input import resolve_binding
from minecraftia.screen_walk import (
    SNEAKING,
    STANDING,
    Segment,
    StopWatch,
    WalkCalibration,
    WalkMonitor,
    choose_mode,
    heading,
    make_segment,
    prove_segment,
)
from minecraftia.state import FocusLost, Uncertain
from minecraftia.terrain import EMPTY, SOLID, TerrainMap

PROFILE = fx.options_profile("options_default_qwerty.txt")
FORWARD = resolve_binding(PROFILE, "key.forward")
SNEAK = resolve_binding(PROFILE, "key.sneak")
CAL = WalkCalibration()


def field(value, ok=True):
    return SimpleNamespace(value=value, ok=ok)


def reading(position, yaw=0.0, at=0.0, usable=True):
    return SimpleNamespace(usable=usable, position=field(position), yaw=field(yaw), pitch=field(0.0),
                           target_block=field(None, False), target_id=field(None, False), captured_at=at)


def flat(terrain, x_range, z_range, y=64, holes=()):
    for x in x_range:
        for z in z_range:
            if (x, z) in holes:
                terrain.observe((x, y - 1, z), EMPTY, None, 1.0, "probe")
            else:
                terrain.observe((x, y - 1, z), SOLID, "minecraft:stone", 1.0, "probe")
            terrain.observe((x, y, z), EMPTY, None, 1.0, "probe")
            terrain.observe((x, y + 1, z), EMPTY, None, 1.0, "probe")


class PlanningTests(unittest.TestCase):
    def test_heading_follows_the_game_convention(self):
        self.assertAlmostEqual(heading((0, 0), (0, 5)), 0.0)
        self.assertAlmostEqual(heading((0, 0), (-5, 0)), 90.0)
        self.assertAlmostEqual(abs(heading((0, 0), (0, -5))), 180.0)

    def test_mode_is_standing_on_known_flat_ground_and_sneaking_before_unknown(self):
        terrain = TerrainMap()
        flat(terrain, range(-1, 2), range(0, 9))
        self.assertEqual(choose_mode(terrain, (0.5, 64.0, 0.5), (0.5, 6.5)), STANDING)
        self.assertEqual(choose_mode(terrain, (0.5, 64.0, 0.5), (0.5, 8.5)), SNEAKING)  # au-delà : inconnu

    def test_a_hole_or_water_beyond_the_end_requires_sneaking(self):
        terrain = TerrainMap()
        flat(terrain, range(-1, 2), range(0, 9), holes={(0, 7)})
        self.assertEqual(choose_mode(terrain, (0.5, 64.0, 0.5), (0.5, 6.5)), SNEAKING)

    def test_a_known_wall_beyond_the_end_stops_the_glide(self):
        terrain = TerrainMap()
        flat(terrain, range(-1, 2), range(0, 7))
        self.assertEqual(choose_mode(terrain, (0.5, 64.0, 0.5), (0.5, 6.5)), SNEAKING)
        for z in (7, 8):
            terrain.observe((0, 64, z), "solid", "minecraft:oak_log", 0.0, "probe")
        self.assertEqual(choose_mode(terrain, (0.5, 64.0, 0.5), (0.5, 6.5)), STANDING)

    def test_unwalkable_cells_on_the_path_are_refused(self):
        terrain = TerrainMap()
        flat(terrain, range(-1, 2), range(0, 9), holes={(0, 4)})
        with self.assertRaisesRegex(Uncertain, "hole_on_path"):
            choose_mode(terrain, (0.5, 64.0, 0.5), (0.5, 6.5))
        with self.assertRaisesRegex(Uncertain, "unknown_ground"):
            choose_mode(TerrainMap(), (0.5, 64.0, 0.5), (0.5, 6.5))
        with self.assertRaisesRegex(Uncertain, "unknown_ground"):
            choose_mode(terrain, (0.5, 64.5, 0.5), (0.5, 3.5))

    def test_a_blocked_cell_behind_the_start_does_not_block_leaving(self):
        terrain = TerrainMap()
        flat(terrain, range(-1, 2), range(0, 9))
        del terrain.cells[(0, 64, 5)]
        terrain.observe((0, 64, 5), SOLID, "minecraft:chest", 1.0, "probe")  # coffre contre lequel le joueur s'arrête
        start = (0.5, 64.0, 4.76)  # corps jusqu'à z = 5,06 : chevauche la case du coffre
        self.assertEqual(choose_mode(terrain, start, (0.5, 1.5)), STANDING)
        with self.assertRaisesRegex(Uncertain, "blocked_on_path"):
            choose_mode(terrain, start, (0.5, 7.5))

    def test_segment_preconditions(self):
        start = reading((0.5, 64.0, 0.5))
        self.assertEqual(make_segment(start, (0.5, 5.5), STANDING).length, 5.0)
        with self.assertRaisesRegex(Uncertain, "segment_too_short"):
            make_segment(start, (0.5, 0.8), STANDING)
        with self.assertRaisesRegex(Uncertain, "heading_mismatch"):
            make_segment(start, (5.5, 0.5), STANDING)
        with self.assertRaisesRegex(Uncertain, "unreadable"):
            make_segment(reading((0.5, 64.0, 0.5), usable=False), (0.5, 5.5), STANDING)
        with self.assertRaisesRegex(Uncertain, "segment_too_long"):
            WalkMonitor(make_segment(start, (0.5, 80.5), STANDING), 0.0)


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.segment = Segment((0.5, 64.0, 0.5), (0.5, 5.5), STANDING)
        self.monitor = WalkMonitor(self.segment, 0.0)

    def test_continues_then_releases_at_the_glide_distance(self):
        self.assertIsNone(self.monitor.step(reading((0.5, 64.0, 2.0), at=0.5), 0.51))
        self.assertEqual(self.monitor.step(reading((0.5, 64.0, 5.25), at=1.2), 1.21), "arrived")

    def test_an_isolated_unusable_reading_is_tolerated_briefly(self):
        self.assertIsNone(self.monitor.step(reading((0.5, 64.0, 1.0), at=0.5), 0.5))
        self.assertIsNone(self.monitor.step(reading((0.5, 64.0, 1.0), usable=False, at=0.6), 0.6))
        self.assertEqual(self.monitor.step(reading((0.5, 64.0, 1.0), usable=False, at=0.75), 0.75), "unreadable")
        self.assertEqual(self.monitor.unusable, 2)

    def test_stop_conditions(self):
        cases = {
            "unreadable": (reading((0.5, 64.0, 1.0), usable=False, at=0.5), 0.5),
            "stale": (reading((0.5, 64.0, 1.0), at=0.1), 0.5),
            "y_changed": (reading((0.5, 63.2, 1.0), at=0.5), 0.5),
            "off_corridor": (reading((1.0, 64.0, 1.0), at=0.5), 0.5),
            "heading_lost": (reading((0.5, 64.0, 1.0), yaw=5.0, at=0.5), 0.5),
            "timeout": (reading((0.5, 64.0, 1.0), at=9.0), 9.0),
        }
        for reason, (read, now) in cases.items():
            with self.subTest(reason):
                self.assertEqual(WalkMonitor(self.segment, 0.0).step(read, now), reason)
        outside = WalkMonitor(self.segment, 0.0, zone_ok=lambda p: p[2] < 1.0)
        self.assertEqual(outside.step(reading((0.5, 64.0, 1.5), at=0.5), 0.5), "out_of_zone")

    def test_no_progress_after_the_start_delay_is_a_blocked_path(self):
        for i in range(80):
            at = i * 0.011
            reason = self.monitor.step(reading((0.5, 64.0, 1.2), at=at), at)
            if reason:
                break
        self.assertEqual(reason, "path_blocked")
        self.assertGreater(at, CAL.start_delay)

    def test_stop_watch(self):
        watch = StopWatch(1.0)
        self.assertFalse(watch.step(reading((0.5, 64.0, 5.0), at=1.0), 1.0))
        self.assertFalse(watch.step(reading((0.5, 64.0, 5.0005), at=1.1), 1.1))  # fenêtre pas encore couverte
        self.assertTrue(watch.step(reading((0.5, 64.0, 5.001), at=1.2), 1.2))
        edge = StopWatch(1.0, settle=0.6)  # accroupi contre un bord : immobile, mais Maj tenu 0,6 s
        for i in range(30):
            done = edge.step(reading((0.5, 64.0, 5.0), at=1.0 + 0.011 * i), 1.0 + 0.011 * i)
        self.assertFalse(done)
        times = [1.0 + 0.011 * i for i in range(30, 60)]
        flags = [edge.step(reading((0.5, 64.0, 5.0), at=t), t) for t in times]
        self.assertEqual(times[flags.index(True)] >= 1.6, True)
        slow = StopWatch(1.0)  # fin de glissade lente : deux lectures voisines proches, mais le joueur avance
        for i in range(20):
            moving = slow.step(reading((0.5, 64.0, 5.0 + 0.0015 * i), at=1.0 + 0.011 * i), 1.0 + 0.011 * i)
        self.assertFalse(moving)
        with self.assertRaisesRegex(Uncertain, "not_stopped"):
            StopWatch(1.0).step(reading((0.5, 64.0, 5.0)), 3.5)

    def test_proof(self):
        seg = self.segment
        self.assertEqual(prove_segment(seg, "arrived", (0.5, 64.0, 5.4)).status, "proven")
        self.assertEqual(prove_segment(seg, "arrived", (0.5, 64.0, 4.9)).reason, "end_missed")
        self.assertEqual(prove_segment(seg, "arrived", (0.5, 63.0, 5.5)).reason, "y_changed")
        blocked = prove_segment(seg, "path_blocked", (0.5, 64.0, 2.7))
        self.assertEqual((blocked.status, blocked.reason), ("stopped", "path_blocked"))
        self.assertEqual(prove_segment(seg, "path_blocked", (0.5, 60.0, 2.7)).status, "uncertain")
        self.assertEqual(prove_segment(seg, "arrived", None).status, "uncertain")

    def test_a_half_block_on_the_same_floor_is_walked(self):
        seg = self.segment
        self.assertEqual(prove_segment(seg, "arrived", (0.5, 64.5625, 5.5)).status, "proven")  # sur un lit
        self.assertEqual(prove_segment(seg, "arrived", (0.5, 65.0, 5.5)).reason, "y_changed")  # un bloc plus haut
        monitor = WalkMonitor(seg, 0.0)
        self.assertIsNone(monitor.step(reading((0.5, 64.5625, 2.0), at=1.0), 1.0))
        self.assertEqual(monitor.step(reading((0.5, 65.1, 2.2), at=1.1), 1.1), "y_changed")
        bed = Segment((0.5, 64.5625, 0.5), (0.5, 5.5), STANDING)  # départ sur le lit, retour au plancher
        self.assertEqual(prove_segment(bed, "arrived", (0.5, 64.0, 5.5)).status, "proven")


# ---------------------------------------------------------------------------------------------------
# Marche simulée de bout en bout : touches tenues, physique simplifiée mesurée en N0/N1, lecture réduite simulée
# ---------------------------------------------------------------------------------------------------

class SimWorld:
    """Joueur simulé : délai de démarrage, vitesse debout ou accroupi, glissade après relâchement, mur, bord (un joueur
    accroupi reste au bord ; debout, il tombe)."""

    DT = 0.011  # durée d'une lecture réduite (10.86)

    def __init__(self, position=(0.5, 64.0, 0.5), yaw=0.0, wall_z=None, edge_z=None):
        self.clock = fx.FakeClock(100.0)
        self.position, self.yaw = list(position), yaw
        self.wall_z, self.edge_z = wall_z, edge_z
        self.keys, self.pressed_at, self.released_at, self.events = set(), None, None, []
        self.glide_left = 0.0
        self.focus = True

    # -- bureau simulé --
    def key_code(self, code, pressed):
        self.events.append((round(self.clock.now, 3), code, pressed))
        if pressed:
            self.keys.add(code)
            if code == FORWARD:
                self.pressed_at = self.clock.now
        else:
            if code == FORWARD and FORWARD in self.keys:
                self.glide_left = CAL.sneak_glide if SNEAK in self.keys else CAL.glide
            self.keys.discard(code)

    def guard(self, target):
        if not self.focus:
            raise ControlError("The game window lost focus.")

    def check_stop(self):
        pass

    def client_box(self, target):
        return (0, 0, 100, 100)

    def focus_window(self, target):
        pass

    # -- physique --
    def advance(self, dt):
        sneaking = SNEAK in self.keys
        speed = CAL.sneak_speed if sneaking else CAL.speed
        step = 0.0
        if FORWARD in self.keys and self.clock.now - self.pressed_at > 0.2:
            step = speed * dt
        elif self.glide_left > 0:
            step = min(self.glide_left, speed * dt)
            self.glide_left -= step
        z = self.position[2] + step
        if self.wall_z is not None:
            z = min(z, self.wall_z - 0.3)
        if self.edge_z is not None and z > self.edge_z + 0.3:
            if sneaking:
                z = self.edge_z + 0.3
            elif self.position[1] == 64.0:
                self.position[1] -= 1.0  # chute d'un bloc
        self.position[2] = z
        self.clock.advance(dt)

    def read(self):
        self.advance(self.DT)
        return reading(tuple(self.position), self.yaw, at=self.clock.now)


class SimTracker:
    def __init__(self, world):
        self.world = world
        self.observer = SimpleNamespace(profile=PROFILE)

    def read(self):
        return self.world.read()


def rig(world, **kw):
    desktop = world
    desktop.focus = desktop.focus  # attribut d'état ; ``focus`` (méthode) n'est pas utilisé sans focus_first
    inputs = fx.screen_inputs(desktop, SimpleNamespace(grab=None), clock=world.clock, target={"hwnd": 1})
    return ScreenWalker(inputs, SimTracker(world), clock=world.clock, wall=world.clock,
                        final=lambda: tuple(world.position), **kw)


class WalkTests(unittest.TestCase):
    def test_standing_walk_arrives_and_is_proven(self):
        world = SimWorld()
        result = rig(world).walk((0.5, 6.5), STANDING)
        self.assertEqual((result.status, result.released), ("proven", "arrived"))
        self.assertAlmostEqual(world.position[2], 6.5, delta=0.3)
        self.assertAlmostEqual(result.glide, CAL.glide, delta=0.06)
        self.assertEqual(world.keys, set())
        self.assertEqual([code for _, code, down in world.events if down], [FORWARD])

    def test_wall_stops_with_path_blocked(self):
        world = SimWorld(wall_z=3.0)
        result = rig(world).walk((0.5, 6.5), STANDING)
        self.assertEqual((result.status, result.reason), ("stopped", "path_blocked"))
        self.assertEqual(world.keys, set())

    def test_sneaking_presses_sneak_first_and_releases_it_after_the_stop(self):
        world = SimWorld()
        result = rig(world).walk((0.5, 3.5), SNEAKING)
        self.assertEqual(result.status, "proven")
        downs = [(t, code) for t, code, down in world.events if down]
        ups = {code: t for t, code, down in world.events if not down}
        self.assertEqual([code for _, code in downs], [SNEAK, FORWARD])
        self.assertLess(ups[FORWARD], ups[SNEAK])
        self.assertGreaterEqual(ups[SNEAK] - ups[FORWARD], 0.6)  # Maj tenu après l'avance (élan contre un bord)

    def test_sneak_is_released_early_only_on_one_proven_solid_column(self):
        def held(world, terrain, end):
            result = rig(world, terrain=terrain).walk(end, SNEAKING)
            ups = {code: t for t, code, down in world.events if not down}
            return result, ups[SNEAK] - ups[FORWARD]
        result, seconds = held(SimWorld(), TerrainMap(), (0.5, 3.5))
        self.assertEqual(result.status, "proven")
        self.assertLess(seconds, 0.5)  # sol prouvé par la marche, loin de tout bord
        _, seconds = held(SimWorld(), TerrainMap(), (0.5, 4.0))  # à cheval sur deux colonnes
        self.assertGreaterEqual(seconds, 0.6)

    def test_sneaking_at_an_edge_with_a_map_stops_without_falling(self):
        world = SimWorld(edge_z=2.0)
        result = rig(world, terrain=TerrainMap()).walk((0.5, 4.5), SNEAKING)
        self.assertEqual((result.status, result.reason), ("stopped", "path_blocked"))
        self.assertEqual(world.position[1], 64.0)
        ups = {code: t for t, code, down in world.events if not down}
        self.assertGreaterEqual(ups[SNEAK] - ups[FORWARD], 0.6)

    def test_sneaking_at_an_edge_stops_without_falling(self):
        world = SimWorld(edge_z=2.0)
        result = rig(world).walk((0.5, 4.5), SNEAKING)
        self.assertEqual((result.status, result.reason), ("stopped", "path_blocked"))
        self.assertEqual(world.position[1], 64.0)

    def test_standing_fall_is_uncertain(self):
        world = SimWorld(edge_z=2.0)
        result = rig(world).walk((0.5, 4.5), STANDING)
        self.assertEqual((result.status, result.reason), ("uncertain", "y_changed"))
        self.assertEqual(world.keys, set())

    def test_focus_loss_during_the_hold_releases_everything(self):
        world = SimWorld()
        walker = rig(world)
        original = world.read

        def losing():
            if world.clock.now > 100.5:
                world.focus = False
            return original()
        walker.tracker.read = losing
        with self.assertRaises(InputAborted) as caught:
            walker.walk((0.5, 6.5), SNEAKING)
        self.assertEqual(caught.exception.code, "focus_lost")
        self.assertEqual(world.keys, set())

    def test_misaligned_start_sends_nothing(self):
        world = SimWorld(yaw=40.0)
        with self.assertRaisesRegex(Uncertain, "heading_mismatch"):
            rig(world).walk((0.5, 6.5), STANDING)
        self.assertEqual(world.events, [])

    def test_the_walk_fills_the_terrain_map(self):
        world = SimWorld()
        terrain = TerrainMap()
        rig(world, terrain=terrain).walk((0.5, 6.5), STANDING)
        self.assertEqual(terrain.classify((0, 64, 5)), "walkable")
        self.assertTrue(math.isclose(len({k for k in terrain.cells if k[1] == 63}), 7, abs_tol=1))


class HoldDuringTests(unittest.TestCase):
    def inputs(self, world):
        return fx.screen_inputs(world, SimpleNamespace(grab=None), clock=world.clock, target={"hwnd": 1})

    def test_invalid_holds_send_nothing(self):
        world = SimWorld()
        inputs = self.inputs(world)
        for codes, seconds in (((), 1.0), ((FORWARD, FORWARD), 1.0), ((FORWARD,), 0), ((FORWARD,), 90), (("w",), 1)):
            with self.subTest(codes=codes, seconds=seconds), self.assertRaises(InputAborted.__mro__[1]):
                inputs.hold_during(codes, lambda: None, max_seconds=seconds)
        self.assertEqual(world.events, [])

    def test_a_step_cannot_press_a_new_key_and_everything_is_released(self):
        world = SimWorld()
        with self.assertRaises(InputAborted) as caught:
            self.inputs(world).hold_during((FORWARD,), lambda: {FORWARD, SNEAK}, max_seconds=1.0)
        self.assertEqual(caught.exception.code, "invalid_plan")
        self.assertEqual(world.keys, set())

    def test_an_observation_error_in_a_step_is_reported_and_released(self):
        world = SimWorld()

        def broken():
            raise Uncertain("lecture impossible")
        with self.assertRaises(InputAborted) as caught:
            self.inputs(world).hold_during((SNEAK, FORWARD), broken, max_seconds=1.0)
        self.assertEqual(caught.exception.code, "observation_failed")
        self.assertEqual(world.keys, set())

    def test_a_focus_loss_seen_while_reading_keeps_its_name(self):
        """``observation_failed`` permet une remontée après coupure ; une fenêtre perdue ne permet aucune entrée."""
        world = SimWorld()

        def lost():
            raise FocusLost("fenêtre perdue")
        with self.assertRaises(InputAborted) as caught:
            self.inputs(world).hold_during((SNEAK, FORWARD), lost, max_seconds=1.0)
        self.assertEqual(caught.exception.code, "focus_lost")
        self.assertEqual(world.keys, set())

    def test_overrun_is_aborted(self):
        world = SimWorld()

        def slow():
            world.clock.advance(0.5)
            return {FORWARD}
        with self.assertRaises(InputAborted) as caught:
            self.inputs(world).hold_during((FORWARD,), slow, max_seconds=1.0)
        self.assertEqual(caught.exception.code, "plan_timeout")
        self.assertEqual(world.keys, set())


if __name__ == "__main__":
    unittest.main()
