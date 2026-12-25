"""``walk_segment`` (docs/deplacement.md, N2) : capacité interne du moteur et exécution au backend écran, **en
simulation** (aucune fenêtre Minecraft, aucune entrée réelle)."""

import dataclasses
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

import runtime.screen_control as screen_control
from runtime.screen_control import INTERNAL_QUALIFIED, WALK_PITCH, LookResult

from minecraftia.engine import RULES, Engine
from minecraftia.navigation import Action
from minecraftia.screen_target import aim_angles
from minecraftia.screen_walk import SNEAKING, STANDING, SegmentResult
from minecraftia.simulation import Simulation
from minecraftia.state import Config, Uncertain
from minecraftia.terrain import EMPTY, SOLID
from test_engine_stations import StationCase

CONFIG = Config.load(ROOT / "config.example.json")
ORIGIN = CONFIG.zone.origin  # (100.5, 65.0, 100.5), fictif


class WalkingSimulation(Simulation):
    """Simulation qui exécute ``walk_segment`` : arrivée, arrêt à ``stop_at`` (mur), ``drift`` latéral ou chute."""

    internal_capabilities = ("walk_segment",)

    def __init__(self, *args, stop_at=None, drift=0.0, fall=False, **kw):
        super().__init__(*args, **kw)
        self.stop_at, self.drift, self.fall, self.walks = stop_at, drift, fall, []

    def execute(self, action, before):
        if action.label != "walk_segment":
            return super().execute(action, before)
        self.guard()
        x, y, z = self.reading.position
        ex, _, ez = action.target
        length = math.hypot(ex - x, ez - z)
        travel = length if self.stop_at is None else min(length, self.stop_at)
        ux, uz = (ex - x) / length, (ez - z) / length
        y -= 1.0 if self.fall else 0.0
        position = (x + ux * travel - uz * self.drift, y, z + uz * travel + ux * self.drift)
        self.reading = replace(self.reading, position=position, yaw=math.degrees(math.atan2(-(ex - x), ez - z)))
        self.walks.append(action.target)

    def effect_proven(self, action, before, after):
        if action.label != "walk_segment":
            raise Uncertain("Aucune autre capacité interne simulée.")


def engine(**kw):
    backend = WalkingSimulation(CONFIG, "normal", lambda: False, **kw)
    return Engine(CONFIG, backend), backend


def propose(eng, to, internal=True):
    return eng.propose("walk_segment", {"to": list(to)}, eng.observe(), internal=internal)


class EngineWalkTests(unittest.TestCase):
    def test_a_segment_arrives_at_the_column_centre(self):
        eng, backend = engine()
        result = propose(eng, (104, 100))
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(backend.walks, [(104.5, 65.0, 100.5)])
        self.assertEqual(tuple(result["observation"]["reading"]["position"]), (104.5, 65.0, 100.5))

    def test_internal_only_and_never_in_the_manager_catalogue(self):
        eng, backend = engine()
        self.assertNotIn("walk_segment", RULES)
        self.assertNotIn("walk_segment", [entry["name"] for entry in eng.capabilities()])
        self.assertIn("walk_segment", [entry["name"] for entry in eng.internal_capabilities()])
        self.assertEqual(propose(eng, (104, 100), internal=False)["status"], "refused")
        self.assertEqual(backend.walks, [])

    def test_preconditions_refuse_without_input(self):
        eng, backend = engine()
        for to in ((100, 100), (100, 115), (112, 100), (130, 100)):  # trop court, trop long, hors zone avec marge
            with self.subTest(to=to):
                self.assertEqual(propose(eng, to)["status"], "refused")
        for args in ({"to": [1, 2, 3]}, {"to": [1.5, 2]}, {}, {"to": [1, 2], "x": 1}):
            with self.subTest(args=args):
                self.assertEqual(eng.propose("walk_segment", args, eng.observe(), internal=True)["status"],
                                 "refused")
        self.assertEqual(backend.walks, [])

    def test_at_night_only_towards_the_bed(self):
        eng, backend = engine()
        backend.reading = replace(backend.reading, phase="nuit", day_tick=14000)
        self.assertEqual(propose(eng, (96, 100))["status"], "refused")  # s'éloigne du lit (104, 65, 103)
        self.assertEqual(propose(eng, (104, 102))["status"], "confirmed")

    def test_a_stop_before_the_end_is_a_known_effect(self):
        eng, _ = engine(stop_at=1.5)
        result = propose(eng, (105, 100))
        self.assertEqual(result["status"], "confirmed", result)
        self.assertAlmostEqual(result["observation"]["reading"]["position"][0], 102.0)

    def test_a_drift_or_a_fall_is_uncertain(self):
        for kw in ({"drift": 0.8}, {"fall": True}):
            with self.subTest(kw):
                eng, _ = engine(**kw)
                result = propose(eng, (104, 100))
                self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"))
                self.assertIsNotNone(eng.pending)


# ---------------------------------------------------------------------------------------------------
# Backend écran : regard, mode, marcheur (simulés)
# ---------------------------------------------------------------------------------------------------

class FakeWalker:
    calls = []
    result = None

    def __init__(self, inputs, tracker, *, calibration, terrain):
        self.terrain = terrain

    def walk(self, end, mode):
        FakeWalker.calls.append((end, mode))
        if isinstance(FakeWalker.result, Exception):
            raise FakeWalker.result
        return FakeWalker.result


class ScreenWalkTests(StationCase):
    def setUp(self):
        self.build(tables=())
        self.config = dataclasses.replace(self.engine.config)
        self.control.internal = frozenset({"walk_segment"})
        self.looks = []
        self.control.look_by = lambda to: self.looks.append(to) or LookResult("aligned", "", 1, to)
        self.control.calibration = lambda: None
        FakeWalker.calls = []
        original = screen_control.ScreenWalker
        screen_control.ScreenWalker = FakeWalker
        self.addCleanup(setattr, screen_control, "ScreenWalker", original)

    def result(self, status="proven", reason="arrived", mode=SNEAKING):
        return SegmentResult(status, reason, (100.5, 65.0, 100.5), (100.5, 103.5), (100.5, 65.0, 103.4), mode,
                             readings=50, released=reason)

    def test_qualified_and_offered_only_in_game_view(self):
        self.assertIn("walk_segment", INTERNAL_QUALIFIED)
        self.engine.observe()
        self.assertIn("walk_segment", self.control.internal_capabilities)
        self.control.internal = frozenset()
        self.assertNotIn("walk_segment", self.control.internal_capabilities)

    def test_unknown_ground_walks_sneaking_after_turning_towards_the_end(self):
        FakeWalker.result = self.result()
        before = self.engine.observe()
        action = Action("walk_segment", target=(100.5, 65.0, 103.5))
        self.control.execute(action, before)
        self.assertEqual(FakeWalker.calls, [((100.5, 103.5), SNEAKING)])
        self.assertEqual(len(self.looks), 1)
        yaw, pitch = self.looks[0]
        self.assertAlmostEqual(yaw, 0.0)
        self.assertEqual(pitch, WALK_PITCH)
        self.control.effect_proven(action, before, before)

    def test_known_flat_ground_walks_standing(self):
        terrain = self.control.terrain
        for x in range(99, 102):
            for z in range(99, 106):
                terrain.observe((x, 64, z), SOLID, "minecraft:stone", 1.0, "probe")
                for y in (65, 66):
                    terrain.observe((x, y, z), EMPTY, None, 1.0, "probe")
        FakeWalker.result = self.result(mode=STANDING)
        self.control.execute(Action("walk_segment", target=(100.5, 65.0, 102.5)),
                             self.engine.observe())
        self.assertEqual(FakeWalker.calls[-1][1], STANDING)

    def test_a_known_hole_on_the_path_is_refused_before_any_input(self):
        terrain = self.control.terrain
        terrain.observe((100, 64, 101), EMPTY, None, 1.0, "probe")
        terrain.observe((100, 65, 101), EMPTY, None, 1.0, "probe")
        terrain.observe((100, 66, 101), EMPTY, None, 1.0, "probe")
        with self.assertRaises(screen_control.InputRefused) as caught:
            self.control.execute(Action("walk_segment", target=(100.5, 65.0, 103.5)),
                                 self.engine.observe())
        self.assertEqual(caught.exception.code, "route_unsupported")
        self.assertEqual((self.looks, FakeWalker.calls), ([], []))

    def test_an_unaligned_look_or_a_walker_refusal(self):
        self.control.look_by = lambda to: LookResult("refused", "f3", 0)
        with self.assertRaises(screen_control.InputRefused):
            self.control.execute(Action("walk_segment", target=(100.5, 65.0, 103.5)),
                                 self.engine.observe())
        self.control.look_by = lambda to: LookResult("aligned", "", 1, to)
        FakeWalker.result = Uncertain("heading_mismatch: regard non aligné")
        with self.assertRaises(screen_control.InputRefused) as caught:
            self.control.execute(Action("walk_segment", target=(100.5, 65.0, 103.5)),
                                 self.engine.observe())
        self.assertEqual(caught.exception.code, "walk_refused")

    def test_an_uncertain_segment_is_not_proven(self):
        FakeWalker.result = self.result("uncertain", "y_changed")
        action = Action("walk_segment", target=(100.5, 65.0, 103.5))
        before = self.engine.observe()
        with self.assertRaises(Uncertain):
            self.control.execute(action, before)
        with self.assertRaises(Uncertain):
            self.control.effect_proven(action, before, before)


class FakeTracker:
    def __init__(self, usable=True):
        self.layout, self.reads, self.usable = None, 0, usable

    def read(self):
        self.reads += 1
        field = SimpleNamespace(ok=False, value=None)
        return SimpleNamespace(usable=self.usable, position=SimpleNamespace(ok=True, value=(100.5, 65.0, 103.2)),
                               yaw=field, pitch=field, target_block=field, target_id=field)


class SweepTests(ScreenWalkTests):
    def test_a_blocked_stop_sweeps_both_sides_and_feeds_the_map(self):
        self.control._tracker = tracker = FakeTracker()
        FakeWalker.result = self.result(status="stopped", reason="path_blocked", mode=STANDING)
        self.control.execute(Action("walk_segment", target=(100.5, 65.0, 103.5)), self.engine.observe())
        self.assertEqual(len(self.looks), 1 + len(screen_control.SWEEP_OFFSETS))
        yaws = [yaw for yaw, _ in self.looks[1:]]
        self.assertEqual(yaws, [((offset + 180.0) % 360.0) - 180.0 for offset in screen_control.SWEEP_OFFSETS])
        self.assertTrue(all(pitch == screen_control.SWEEP_PITCH for _, pitch in self.looks[1:]))
        self.assertEqual(tracker.reads, len(screen_control.SWEEP_OFFSETS))
        self.assertEqual(self.control.last_sweep["looks"], len(screen_control.SWEEP_OFFSETS))
        self.assertGreater(self.control.last_sweep["cells"], 0)

    def stopped_at_an_edge(self):
        """Arrêt accroupi au bord de la case (100, 103) : le jeu retient le joueur, la suite est inconnue."""
        self.control._tracker = FakeTracker()
        self.control.terrain.observe((100, 64, 103), SOLID, "minecraft:stone", 1.0, "probe")
        for y in (65, 66):
            self.control.terrain.observe((100, y, 103), EMPTY, None, 1.0, "probe")
        FakeWalker.result = self.result(status="stopped", reason="path_blocked")
        self.control.execute(Action("walk_segment", target=(100.5, 65.0, 105.5)), self.engine.observe())

    def test_a_sneaking_stop_looks_at_the_unseen_floor_ahead_first(self):
        self.stopped_at_an_edge()
        self.assertEqual(self.looks[1], aim_angles((100.5, 65.0, 103.2), (100, 64, 104)))
        self.assertEqual(len(self.looks), 2 + len(screen_control.SWEEP_OFFSETS))  # rien d'appris : balayage

    def test_a_floor_seen_missing_ahead_needs_no_sweep(self):
        def look(to):
            self.looks.append(to)
            if len(self.looks) == 2:
                self.control.fluids.observe((100, 64, 104), "minecraft:water", 2.0)
            return LookResult("aligned", "", 1, to)
        self.control.look_by = look
        self.stopped_at_an_edge()
        self.assertEqual(len(self.looks), 2)
        self.assertIsNone(self.control.last_sweep)

    def test_an_arrival_does_not_sweep(self):
        self.control._tracker = FakeTracker()
        FakeWalker.result = self.result()
        self.control.execute(Action("walk_segment", target=(100.5, 65.0, 103.5)), self.engine.observe())
        self.assertEqual(len(self.looks), 1)
        self.assertIsNone(self.control.last_sweep)

    def test_an_unproven_look_ends_the_sweep_quietly(self):
        self.control._tracker = tracker = FakeTracker()
        looks = iter([LookResult("aligned", "", 1, (0.0, 35.0)), LookResult("unverified", "f3", 1)])
        self.control.look_by = lambda to: next(looks)
        FakeWalker.result = self.result(status="stopped", reason="path_blocked", mode=STANDING)
        self.control.execute(Action("walk_segment", target=(100.5, 65.0, 103.5)), self.engine.observe())
        self.assertEqual((tracker.reads, self.control.last_sweep["reason"]), (0, "look_unverified"))

    def test_an_emergency_stop_during_the_sweep_is_raised(self):
        self.control._tracker = FakeTracker()
        calls = []

        def look(to):
            calls.append(to)
            if len(calls) > 1:
                raise screen_control.InputAborted("focus_lost", "focus perdu", emitted=1, completed=False, ended_at=1.0)
            return LookResult("aligned", "", 1, to)
        self.control.look_by = look
        FakeWalker.result = self.result(status="stopped", reason="path_blocked")
        with self.assertRaises(screen_control.InputAborted):
            self.control.execute(Action("walk_segment", target=(100.5, 65.0, 103.5)), self.engine.observe())
        self.assertEqual(self.control.last_walk.reason, "path_blocked")


if __name__ == "__main__":
    unittest.main()
