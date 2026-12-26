"""``step_segment`` (marche d'un bloc : montée par saut, descente) : surveillance, preuve, moteur, itinéraire et
backend écran, **en simulation**. Les traces reprennent la forme des mesures en jeu (docs/execution-ecran.md 10.92)."""

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import runtime.screen_control as screen_control
from runtime.screen_control import INTERNAL_QUALIFIED, LookResult

from minecraftia.engine import RULES, Engine
from minecraftia.navigation import Action
from minecraftia.route import next_move
from minecraftia.screen_walk import (
    DOWN,
    STANDING,
    UP,
    Segment,
    SegmentResult,
    StepMonitor,
    edge_distance,
    prove_step,
)
from minecraftia.state import Uncertain
from minecraftia.terrain import EMPTY, SOLID, TerrainMap
from test_engine_stations import StationCase
from test_walk_segment import CONFIG, WalkingSimulation

START = (100.5, 65.0, 100.5)


def reading(progress, dy, at, *, lateral=0.0, yaw=180.0, usable=True):
    """Lecture d'une marche vers le nord (-z) depuis ``START``."""
    position = (START[0] + lateral, START[1] + dy, START[2] - progress)
    return SimpleNamespace(usable=usable, position=SimpleNamespace(value=position), yaw=SimpleNamespace(value=yaw),
                           captured_at=at)


def segment():
    return Segment(START, (100.5, 99.5), STANDING)


# Trace mesurée (10.92) : (s, avance, hauteur)
CLIMB = [(0.03, 0.0, 0.0), (0.05, 0.098, 0.42), (0.10, 0.171, 0.753), (0.15, 0.257, 1.001), (0.20, 0.355, 1.166),
         (0.25, 0.464, 1.249), (0.30, 0.583, 1.252), (0.35, 0.71, 1.177), (0.40, 0.846, 1.024), (0.46, 0.969, 1.0)]
DESCENT = [(0.02, 0.0, 0.0), (0.08, 0.25, 0.0), (0.13, 0.43, 0.0), (0.18, 0.627, 0.0), (0.23, 0.832, 0.0),
           (0.28, 1.042, -0.078)]


def run(monitor, trace):
    keys = []
    for at, progress, dy in trace:
        keys.append(monitor.step(reading(progress, dy, at), at))
        if monitor.reason is not None:
            return keys, (at, progress)
    return keys, None


class MonitorTests(unittest.TestCase):
    def test_edge_distance(self):
        self.assertAlmostEqual(edge_distance(START, (100.5, 99.5)), 0.5)
        self.assertAlmostEqual(edge_distance((100.8, 65.0, 100.5), (101.5, 100.5)), 0.2)
        self.assertAlmostEqual(edge_distance((100.8, 65.0, 100.5), (99.5, 100.5)), 0.8)

    def test_climb_releases_jump_at_half_a_block_and_forward_on_landing(self):
        monitor = StepMonitor(segment(), UP, 0.0)
        keys, released = run(monitor, CLIMB)
        self.assertEqual(keys[0], {"forward", "jump"})
        self.assertEqual(keys[1], {"forward", "jump"})  # 0,42 de hauteur : saut encore tenu
        self.assertEqual(keys[2], {"forward"})  # 0,75 : relâché (un seul saut)
        self.assertEqual(monitor.reason, "arrived")
        self.assertEqual(released, (0.40, 0.846))

    def test_descent_releases_before_the_fall_point(self):
        monitor = StepMonitor(segment(), DOWN, 0.0)
        keys, released = run(monitor, DESCENT)
        self.assertNotIn("jump", set().union(*keys))
        self.assertEqual((monitor.reason, released), ("arrived", (0.18, 0.627)))

    def test_a_climb_that_never_rises_is_blocked(self):
        monitor = StepMonitor(segment(), UP, 0.0)
        run(monitor, [(t / 10, 0.2, 0.0) for t in range(1, 13)])
        self.assertEqual(monitor.reason, "path_blocked")

    def test_unexpected_heights_drift_and_heading(self):
        for rise, trace, reason in ((UP, [(0.1, 0.2, -0.5)], "y_changed"), (DOWN, [(0.1, 0.2, 0.3)], "y_changed"),
                                    (DOWN, [(0.1, 0.9, -1.6)], "y_changed")):
            monitor = StepMonitor(segment(), rise, 0.0)
            run(monitor, trace)
            self.assertEqual(monitor.reason, reason)
        monitor = StepMonitor(segment(), UP, 0.0)
        monitor.step(reading(0.2, 0.4, 0.1, lateral=0.5), 0.1)
        self.assertEqual(monitor.reason, "off_corridor")
        monitor = StepMonitor(segment(), UP, 0.0)
        monitor.step(reading(0.2, 0.4, 0.1, yaw=170.0), 0.1)
        self.assertEqual(monitor.reason, "heading_lost")
        monitor = StepMonitor(segment(), UP, 0.0)
        self.assertEqual(monitor.step(reading(0.0, 0.0, 0.1), 3.0), set())
        self.assertEqual(monitor.reason, "timeout")

    def test_proof(self):
        seg = segment()
        self.assertEqual(prove_step(seg, UP, "arrived", (100.5, 66.0, 99.29)).status, "proven")
        self.assertEqual(prove_step(seg, DOWN, "arrived", (100.5, 64.0, 99.614)).status, "proven")
        stopped = prove_step(seg, UP, "path_blocked", (100.5, 65.0, 100.21))
        self.assertEqual((stopped.status, stopped.reason), ("stopped", "path_blocked"))
        self.assertEqual(prove_step(seg, DOWN, "arrived", (100.5, 64.0, 98.57)).status, "uncertain")  # trop loin
        self.assertEqual(prove_step(seg, UP, "arrived", (100.5, 65.0, 99.5)).status, "uncertain")  # au pied
        self.assertEqual(prove_step(seg, UP, "arrived", None).status, "uncertain")


class StepSimulation(WalkingSimulation):
    internal_capabilities = ("walk_segment", "step_segment")

    def __init__(self, *args, outcome="arrive", **kw):
        super().__init__(*args, **kw)
        self.outcome, self.steps = outcome, []

    def execute(self, action, before):
        if action.label != "step_segment":
            return super().execute(action, before)
        self.guard()
        self.steps.append(action.target)
        x, y, z = self.reading.position
        ex, ey, ez = action.target
        if self.outcome == "arrive":
            position = (ex, ey, ez - 0.2)
        elif self.outcome == "stay":
            position = (x, y, z)
        else:  # deux colonnes trop loin
            position = (ex, ey, ez - 1.2)
        self.reading = replace(self.reading, position=position)

    def effect_proven(self, action, before, after):
        if action.label not in ("walk_segment", "step_segment"):
            super().effect_proven(action, before, after)


class EngineStepTests(unittest.TestCase):
    def engine(self, **kw):
        backend = StepSimulation(CONFIG, "normal", lambda: False, **kw)
        return Engine(CONFIG, backend), backend

    def propose(self, eng, to, internal=True):
        return eng.propose("step_segment", {"to": list(to)}, eng.observe(), internal=internal)

    def test_up_and_down_to_a_neighbour_column(self):
        for to in ((100, 66, 99), (101, 64, 100)):
            with self.subTest(to=to):
                eng, backend = self.engine()
                result = self.propose(eng, to)
                self.assertEqual(result["status"], "confirmed", result)
                self.assertEqual(backend.steps, [(to[0] + 0.5, float(to[1]), to[2] + 0.5)])

    def test_internal_only(self):
        eng, backend = self.engine()
        self.assertNotIn("step_segment", RULES)
        self.assertIn("step_segment", [entry["name"] for entry in eng.internal_capabilities()])
        self.assertEqual(self.propose(eng, (100, 66, 99), internal=False)["status"], "refused")
        self.assertEqual(backend.steps, [])

    def test_preconditions(self):
        eng, backend = self.engine()
        for to in ((100, 65, 99), (100, 67, 99), (101, 66, 99), (100, 66, 98), (100, 66, 100)):
            with self.subTest(to=to):
                self.assertEqual(self.propose(eng, to)["status"], "refused")
        backend.reading = replace(backend.reading, position=(100.5, 65.4, 100.5))
        self.assertEqual(self.propose(eng, (100, 66, 99))["status"], "refused")
        self.assertEqual(backend.steps, [])

    def test_staying_is_known_and_landing_elsewhere_is_uncertain(self):
        eng, _ = self.engine(outcome="stay")
        self.assertEqual(self.propose(eng, (100, 66, 99))["status"], "confirmed")
        eng, _ = self.engine(outcome="far")
        result = self.propose(eng, (100, 66, 99))
        self.assertEqual(result["status"], "uncertain")
        self.assertIsNotNone(eng.pending)

    def test_a_scan_during_which_the_player_was_moved_is_closed_as_failed(self):
        """Vu en jeu : la position ne redevient jamais celle d'avant ; la session restait bloquée. Un balayage ne change
        rien au monde : une lecture immobile suffit à repartir. En mouvement, l'issue reste incertaine."""
        for still, status in ((True, "failed"), (False, "uncertain")):
            with self.subTest(still=still):
                eng, backend = self.engine()
                eng.pending = (eng.observe(), SimpleNamespace(label="scan_area", kind="look", target=None))
                x, y, z = backend.reading.position
                backend.reading = replace(backend.reading, position=(x + 1.4, y - 1.0, z), stationary=still)
                with patch.object(eng, "confirm", side_effect=Uncertain("bougé")):
                    found = eng.reconcile()
                self.assertEqual(found["status"], status, found)
                self.assertEqual(eng.pending is None, still)


FEET = 65


def ground(terrain, x, z, level):
    terrain.observe((x, level - 1, z), SOLID, "minecraft:stone", 0.0, "probe")
    for y in (level, level + 1, level + 2):
        terrain.observe((x, y, z), EMPTY, None, 0.0, "probe")


class RouteStepTests(unittest.TestCase):
    BLOCK = (100, 66, 92)  # station sur un plateau un bloc plus haut, au nord

    def plateau(self, *, known_step=True):
        terrain = TerrainMap()
        for x in range(96, 105):
            for z in range(98, 103):
                ground(terrain, x, z, FEET)
            for z in range(90, 98):
                if known_step or z != 97:
                    terrain.observe((x, FEET, z), SOLID, "minecraft:stone", 0.0, "probe")
                for y in (FEET + 1, FEET + 2):
                    terrain.observe((x, y, z), EMPTY, None, 0.0, "probe")
        return terrain

    def test_walks_to_the_foot_then_climbs(self):
        terrain = self.plateau()
        move = next_move(terrain, (100.5, FEET, 101.5), self.BLOCK)
        self.assertEqual(move[0], "walk_segment")
        self.assertEqual(move[1][1], 98)
        move = next_move(terrain, (move[1][0] + 0.5, FEET, 98.5), self.BLOCK)
        self.assertEqual(move[0], "step_segment")
        self.assertEqual(move[1][1:], [FEET + 1, 97])

    def test_without_steps_or_with_an_unknown_step_block_no_climb(self):
        self.assertEqual(next_move(self.plateau(), (100.5, FEET, 98.5), self.BLOCK, steps=False)[0], "walk_segment")
        terrain = self.plateau(known_step=False)
        move = next_move(terrain, (100.5, FEET, 98.5), self.BLOCK)
        self.assertNotEqual(move, ("step_segment", [100, FEET + 1, 97]))

    def test_descends_only_onto_known_ground(self):
        terrain = TerrainMap()
        for x in range(96, 105):
            for z in range(90, 103):
                ground(terrain, x, z, FEET if z >= 98 else FEET - 1)
                if z < 98:
                    terrain.observe((x, FEET - 1, z), EMPTY, None, 0.0, "probe")
        block = (100, FEET - 1, 92)
        move = next_move(terrain, (100.5, FEET, 98.5), block)
        self.assertEqual(move, ("step_segment", [100, FEET - 1, 97]))
        unknown = TerrainMap()
        for x in range(96, 105):
            for z in range(98, 103):
                ground(unknown, x, z, FEET)
        for x in range(96, 105):
            unknown.observe((x, FEET - 1, 97), EMPTY, None, 0.0, "probe")  # trou de profondeur inconnue
        move = next_move(unknown, (100.5, FEET, 98.5), block)
        self.assertNotEqual(move[0], "step_segment")


class FakeStepWalker:
    calls, result = [], None

    def __init__(self, inputs, tracker, *, calibration, terrain):
        pass

    def step(self, end, rise):
        FakeStepWalker.calls.append((end, rise))
        return FakeStepWalker.result


class ScreenStepTests(StationCase):
    def setUp(self):
        self.build(tables=())
        self.control.internal = frozenset({"walk_segment", "step_segment"})
        self.looks = []
        self.control.look_by = lambda to: self.looks.append(to) or LookResult("aligned", "", 1, to)
        self.control.calibration = lambda: None
        FakeStepWalker.calls = []
        original = screen_control.ScreenWalker
        screen_control.ScreenWalker = FakeStepWalker
        self.addCleanup(setattr, screen_control, "ScreenWalker", original)

    def test_offered_and_executed_after_turning(self):
        self.assertIn("step_segment", INTERNAL_QUALIFIED)
        before = self.engine.observe()
        self.assertIn("step_segment", self.control.internal_capabilities)
        x, y, z = before.reading.position
        FakeStepWalker.result = SegmentResult("proven", "arrived", (x, y, z), (x, z - 1), (x, y + 1, z - 0.8),
                                              STANDING)
        action = Action("step_segment", target=(x, y + 1, z - 1))
        self.control.execute(action, before)
        self.assertEqual(FakeStepWalker.calls, [((x, z - 1), 1)])
        self.assertEqual(len(self.looks), 1)
        self.control.effect_proven(action, before, before)

    def test_an_uncertain_step_raises(self):
        before = self.engine.observe()
        x, y, z = before.reading.position
        FakeStepWalker.result = SegmentResult("uncertain", "position_unexpected", (x, y, z), (x, z - 1), None,
                                              STANDING)
        with self.assertRaises(screen_control.Uncertain):
            self.control.execute(Action("step_segment", target=(x, y - 1, z - 1)), before)
        self.assertEqual(FakeStepWalker.calls[-1][1], -1)


if __name__ == "__main__":
    unittest.main()
