"""Pilier (``pillar_up``, ``pillar_down``) **en simulation** : la physique du saut et de la chute est celle du jeu, par
pas de 1/20 s (0,42 bloc de vitesse au départ, gravité 0,08, frottement 0,98), l'appui « utiliser » est réessayé tous
les 4 pas. Aucune fenêtre, aucune entrée réelle."""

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

from runtime.minecraft_control import ControlError
from runtime.screen_control import INTERNAL_QUALIFIED, ScreenControl

import screen_fixtures as fx
from minecraftia.block_place import Held, parse_placing
from minecraftia.break_timing import BreakTimes
from minecraftia.engine import RULES, Engine
from minecraftia.pillar import UpMonitor, item_refusal, stance_refusal
from minecraftia.screen_input import resolve_binding
from minecraftia.screen_observation import Interface
from minecraftia.screen_track import TrackReading
from minecraftia.simulation import Simulation
from minecraftia.state import Uncertain
from minecraftia.terrain import SOLID
from test_block_break_engine import (
    CONFIG,
    FAST,
    STATIONS,
    ZONE,
    BreakWorld,
    FakeTracker,
    ok,
    permissions,
    profile,
    unknown,
)

LOG, STONE = "minecraft:oak_log", "minecraft:stone"
START = (100.5, 65.0, 100.5)
FLOOR, CELL = (100, 64, 100), (100, 65, 100)
TICK = 0.05


class PillarWorld(BreakWorld):
    """Joueur sur une colonne de blocs. ``places`` faux : la pose échoue ; ``drift`` : glissade pendant le saut."""

    def __init__(self, simulation, profile, clock, *, position=START, count=3, places=True, drift=0.0, hardness=0.3,
                 focus_after=None):
        super().__init__(simulation, profile, clock)
        self.capabilities = ("look", "walk")
        self.position, self.vy, self.count = list(position), 0.0, count
        self.blocks = {FLOOR: STONE, (100, 63, 100): STONE}
        self.places, self.drift, self.hardness, self.focus_after = places, drift, hardness, focus_after
        self.down, self.ticked, self.use_delay, self.mined = set(), clock(), 0, 0.0
        self.codes = {resolve_binding(profile, f"key.{n}"): n for n in ("jump", "use", "attack")}
        self.pitch, self.placed = 0.0, 0

    def on_input(self, event):
        if event[0] in ("key", "button"):
            self.run()
            (self.down.add if event[2] else self.down.discard)(self.codes[event[1]])

    def under(self):
        x, y, z = self.position
        return next(((int(x), level, int(z)) for level in range(math.ceil(y) - 1, 60, -1)
                     if (int(x), level, int(z)) in self.blocks), None)

    def run(self):
        while self.clock() - self.ticked >= TICK:
            self.ticked += TICK
            self.tick()

    def tick(self):
        x, y, z = self.position
        target = self.under()
        self.use_delay = max(0, self.use_delay - 1)
        if "use" in self.down and not self.use_delay:
            self.use_delay = 4
            cell = (target[0], target[1] + 1, target[2])
            if self.places and self.count and y >= cell[1] + 1:
                self.blocks[cell] = LOG
                self.count, self.placed = self.count - 1, self.placed + 1
        if "attack" in self.down:
            self.mined += TICK
            if self.mined >= self.hardness:
                del self.blocks[target]
                self.mined = 0.0
        top = self.under()[1] + 1.0
        if y <= top and self.vy <= 0:
            self.vy = 0.42 if "jump" in self.down else 0.0
        if self.vy or y > top:
            y += self.vy
            self.vy = (self.vy - 0.08) * 0.98
            if y <= top:
                y, self.vy = top, 0.0
            x += self.drift / 10
        self.position = [x, y, z]

    def hotbar(self, at):
        return SimpleNamespace(main_hand=ok(LOG if self.count else None, at))

    def _read(self, tick):
        self.run()
        at, seen = self.clock(), self.under() if self.pitch > 80 else None
        f3 = SimpleNamespace(position=ok(tuple(self.position), at), yaw=ok(0.0, at), pitch=ok(self.pitch, at),
                             target_block=ok(seen, at), problems=())
        self.last_read = SimpleNamespace(f3=f3, hotbar=self.hotbar(at), problems=(), observation=SimpleNamespace(
            interface=SimpleNamespace(ok=True, value=Interface.WORLD), seq=tick, captured_at=at))

    def observe(self):
        self.run()
        self.simulation.reading = replace(self.simulation.reading, position=tuple(self.position), pitch=self.pitch,
                                          target=self.under() if self.pitch > 80 else None)
        observation = self.simulation.observe()
        self._read(observation.tick)
        return observation

    def read_reduced(self):
        self.tracker_calls += 1
        self.clock.advance(0.011)
        self.run()
        if self.focus_after is not None and self.placed >= self.focus_after:
            raise ControlError("The game window lost focus.")
        at, seen = self.clock(), self.under() if self.pitch > 80 else None
        return TrackReading(ok(tuple(self.position), at), ok(0.0, at), ok(self.pitch, at),
                            ok(seen, at) if seen else unknown(at), unknown(at),
                            ok(self.blocks[seen], at) if seen else unknown(at), at, self.tracker_calls)


class PillarCase(unittest.TestCase):
    def build(self, *, placing=True, break_blocks=(LOG,), **world):
        self.clock = fx.RealClock()
        self.log = []
        desktop = fx.FakeDesktop(self.clock, log=self.log)
        source = fx.FakeFrameSource(self.clock, fx.black_frame(), age=0.0, log=self.log)
        simulation = Simulation(CONFIG, "normal", lambda: False)
        simulation.reading = replace(simulation.reading, position=world.get("position", START))
        self.world = PillarWorld(simulation, profile(), self.clock, **world)
        desktop.on_input = self.world.on_input
        self.inputs = fx.screen_inputs(desktop, source, clock=self.clock)
        self.control = control = ScreenControl(
            self.world, self.inputs, breaking=permissions(blocks=list(break_blocks), require_drop=False),
            break_times=BreakTimes(FAST))
        control._tracker, control.internal = FakeTracker(self.world), frozenset(INTERNAL_QUALIFIED)
        control.placing = parse_placing({"placing": {"blocks": [LOG]}}, ZONE, STATIONS) if placing else None
        control.calibration = lambda: None
        control.held_item = lambda observation: Held(LOG, self.world.count) if self.world.count else None

        def look_by(*, to, **_):
            self.world.pitch = to[1]
            return SimpleNamespace(status="aligned", reason="", impulses=1)
        control.look_by = look_by
        self.engine = Engine(CONFIG, control)
        self.engine.started = True  # l'origine de départ est vérifiée ailleurs

    def propose(self, name, **args):
        return self.engine.propose(name, args, self.engine.observe(), internal=True)

    def up(self):
        return self.propose("pillar_up", item=LOG)

    def presses(self):
        return [event for event in self.log if event[0] in ("key", "button") and event[2]]

    def settled(self):
        self.assertEqual(self.world.down, set())  # tout est relâché


class UpTests(PillarCase):
    def test_up_twice_then_down_twice_leaves_nothing(self):
        self.build()
        for height in (1, 2):
            self.assertEqual(self.up()["status"], "confirmed")
            self.assertEqual((self.world.position[1], self.world.placed), (65.0 + height, height))
            self.settled()
        self.assertEqual(self.control.pillar, {CELL: LOG, (100, 66, 100): LOG})
        self.assertEqual(self.control.terrain.get(CELL).block, LOG)
        for height in (1, 0):
            self.assertEqual(self.propose("pillar_down")["status"], "confirmed")
            self.assertEqual(self.world.position[1], 65.0 + height)
            self.settled()
        self.assertEqual((self.control.pillar, self.world.blocks), ({}, {FLOOR: STONE, (100, 63, 100): STONE}))
        self.assertIsNone(self.engine.pending)

    def test_the_jump_places_one_block_whatever_the_moment_of_the_press(self):
        for delay in range(0, 50, 7):
            with self.subTest(delay=delay):
                self.build()
                self.clock.advance(delay / 1000)
                self.assertEqual((self.up()["status"], self.world.placed), ("confirmed", 1))

    def test_a_jump_without_a_block_is_a_proven_absence(self):
        self.build(places=False)
        result = self.up()
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("place_absent", result["reason"])
        self.assertIsNone(self.engine.pending)
        self.assertEqual((self.control.pillar, self.world.position[1]), ({}, 65.0))
        self.settled()

    def test_drift_or_focus_loss_is_uncertain_and_releases(self):
        for options in ({"drift": 9.0}, {"focus_after": 1}):
            with self.subTest(options):
                self.build(**options)
                self.assertEqual(self.up()["status"], "uncertain")
                self.assertIsNotNone(self.engine.pending)
                self.assertEqual(self.control.pillar, {})
                self.settled()

    def test_an_interrupted_jump_is_reconciled_by_reading_the_block_then_undone(self):
        self.build(focus_after=1)
        self.assertEqual(self.up()["status"], "uncertain")
        self.world.focus_after = None
        self.clock.advance(1.0)
        count = len(self.presses())
        self.assertEqual(self.engine.reconcile()["status"], "confirmed")
        self.assertIsNone(self.engine.pending)
        self.assertEqual((self.control.pillar, len(self.presses())), ({CELL: LOG}, count))
        self.assertEqual(self.propose("pillar_down")["status"], "confirmed")

    def test_refusals_press_nothing(self):
        cases = (({"count": 0}, "item_not_held"), ({"position": (100.85, 65.0, 100.5)}, "not_centred"))
        for options, code in cases:
            with self.subTest(code):
                self.build(**options)
                result = self.up()
                self.assertEqual((result["status"], self.presses()), ("refused", []))
                self.assertIn(code, result["reason"])
        self.build()
        self.control.terrain.observe((100, 67, 100), SOLID, STONE, 0.0, "probe")
        self.assertIn("overhead_blocked", self.up()["reason"])
        self.build()
        self.world.blocks[FLOOR] = "minecraft:chest"
        self.assertIn("support_unsupported", self.up()["reason"])
        self.assertEqual(self.presses(), [])

    def test_without_the_placing_permission_the_pillar_is_not_offered(self):
        self.build(placing=False)
        self.engine.observe()
        self.assertFalse(self.engine.permits("pillar_up", internal=True))
        self.assertEqual((self.up()["status"], self.presses()), ("refused", []))

    def test_internal_only(self):
        self.build()
        self.assertNotIn("pillar_up", RULES)
        self.assertEqual(self.engine.propose("pillar_up", {"item": LOG}, self.engine.observe())["status"], "refused")


class DownTests(PillarCase):
    def test_a_block_the_session_did_not_place_is_never_broken(self):
        self.build()
        self.world.blocks[CELL] = LOG  # même bloc, posé par quelqu'un d'autre
        self.world.position[1] = 66.0
        result = self.propose("pillar_down")
        self.assertEqual((result["status"], self.presses()), ("refused", []))
        self.assertIn("not_own_pillar", result["reason"])

    def test_a_replaced_block_is_refused(self):
        self.build()
        self.up()
        self.world.blocks[CELL] = STONE
        count = len(self.presses())
        self.assertIn("not_own_pillar", self.propose("pillar_down")["reason"])
        self.assertEqual(len(self.presses()), count)

    def test_a_block_that_does_not_break_is_a_proven_failure(self):
        self.build(hardness=99.0)
        self.up()
        result = self.propose("pillar_down")
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("not_broken", result["reason"])
        self.assertEqual(self.control.pillar, {CELL: LOG})
        self.settled()

    def test_an_unreadable_background_is_left_by_turning(self):
        self.build()
        self.up()
        read, look, yaws = self.control._tracker.read, self.control.look_by, []

        def look_by(*, to, **options):
            yaws.append(to[0])
            return look(to=to, **options)

        def hidden():
            if len(yaws) < 2:
                raise Uncertain("Lecture réduite impossible : ligne block de F3 absente.")
            return read()
        self.control.look_by, self.control._tracker.read = look_by, hidden
        self.assertEqual(self.propose("pillar_down")["status"], "confirmed")
        self.assertEqual(len(yaws), 2)
        self.assertAlmostEqual(abs(yaws[1] - yaws[0]), 90.0)

    def test_a_background_unreadable_everywhere_is_refused_without_a_press(self):
        self.build()
        self.up()
        count = len(self.presses())

        def hidden():
            raise Uncertain("Lecture réduite impossible.")
        self.control._tracker.read = hidden
        self.assertIn("unreadable", self.propose("pillar_down")["reason"])
        self.assertEqual((len(self.presses()), self.control.pillar), (count, {CELL: LOG}))

    def test_the_own_block_is_broken_even_outside_the_breaking_list(self):
        self.build(break_blocks=("minecraft:birch_log",))
        self.up()
        self.assertEqual(self.propose("pillar_down")["status"], "confirmed")


class RulesTests(unittest.TestCase):
    def test_stance_and_items(self):
        self.assertIsNone(stance_refusal((1.5, 64.0, -2.5)))
        self.assertEqual(stance_refusal((1.5, 64.5, 2.5))[0], "not_on_block")
        self.assertEqual(stance_refusal((1.95, 64.0, 2.5))[0], "not_centred")
        self.assertEqual(item_refusal(LOG, None, None)[0], "placing_not_permitted")
        blocks = [LOG, "minecraft:sand"]
        permission = parse_placing({"placing": {"blocks": blocks}}, ZONE, STATIONS)
        self.assertIsNone(item_refusal(LOG, None, permission))
        self.assertEqual(item_refusal("minecraft:sand", None, permission)[0], "gravity_block")
        self.assertEqual(item_refusal(STONE, None, permission)[0], "item_not_allowed")
        self.assertIsNotNone(item_refusal(LOG, (0, 0, 0), permission))

    def test_unreadable_frames_end_the_jump(self):
        blind = SimpleNamespace(usable=False)
        monitor = UpMonitor(START, 0.0)
        self.assertEqual(monitor.step(blind, 0.1), {"jump", "use"})
        self.assertIsNone(monitor.step(blind, 0.5))
        self.assertEqual(monitor.reason, "unreadable")


if __name__ == "__main__":
    unittest.main()
