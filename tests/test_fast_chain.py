"""Enchaînement rapide d'une récolte d'arbre, **en simulation** : lecture réduite adoptée comme départ du pas suivant
(``ScreenControl._adopt``), lecture complète pendant l'appui, preuve commencée avant le relâchement, et carte des
chutes (``minecraftia.loot``). Aucune entrée réelle, aucune fenêtre Minecraft."""

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import COMPOSED_AGE, InputAborted, ScreenControl

import screen_fixtures as fx
from minecraftia.break_timing import BreakTimes
from minecraftia.collect_drops import CollectDropsGoal, CollectSettings
from minecraftia.collect_run import QUICK_DELAY, CollectRun
from minecraftia.engine import TARGET_RETRIES, Engine
from minecraftia.foliage import LookPlan
from minecraftia.harvest_run import _SeriesEnv
from minecraftia.loot import LootPlan, spread
from minecraftia.navigation import angle_difference
from minecraftia.screen_adapter import ScreenAdapter
from minecraftia.screen_aim import AimCalibration, AxisGain, GainSource, calibration_key
from minecraftia.screen_f3 import F3Reading, F3State
from minecraftia.screen_input import InputPlan, InputRefused, InputStep, StepKind, plan_smooth_look
from minecraftia.screen_observation import Field, Interface, ScreenObservation, ScreenUncertain, WorldReading
from minecraftia.screen_reader import ScreenRead
from minecraftia.screen_target import eye_position, reachable_angles
from minecraftia.screen_track import TrackReading
from minecraftia.simulation import Simulation
from minecraftia.state import Uncertain
from test_block_break_engine import (
    BLOCK,
    CONFIG,
    FAST,
    POSITION,
    TARGET,
    BreakWorld,
    FakeTracker,
    ok,
    permissions,
    profile,
    unknown,
)
from test_pillar import LOG, PillarCase, PillarWorld

NEXT = (TARGET[0], TARGET[1] + 1, TARGET[2])
OTHER = "minecraft:stone"


def screen_read(tick, at, position, yaw, pitch, seen, hotbar):
    """Vraie ``ScreenRead`` d'une vue de jeu (champs utiles seulement)."""
    look = {"position": ok(position, at), "yaw": ok(yaw, at), "pitch": ok(pitch, at), "target_block": ok(seen, at),
            "target_type": ok(None, at), "dimension": ok("minecraft:overworld", at)}
    world = WorldReading(**look, stationary=ok(True, at), empty_hands=ok(False, at), phase=ok("jour", at),
                         hotbar=hotbar)
    observation = ScreenObservation("session", tick, at, SimpleNamespace(minimized=False), "profil", world, None,
                                    interface=Field.valid(Interface.WORLD, look["yaw"].source, 1.0, at))
    f3 = F3Reading(F3State.OPEN, **look, captured_at=at, seq=tick)
    return ScreenRead(observation, None, f3, None, None, None, False, None, hotbar=hotbar)


class FastWorld(BreakWorld):
    """``BreakWorld`` dont les lectures complètes sont de vraies ``ScreenRead`` et coûtent ``full_cost`` s ; numéros de
    lecture communs aux lectures complètes et réduites, comme ``ScreenAdapter``."""

    full_cost, adopted_at, yaw, pitch, behind, breaks_tool = 0.15, None, 0.0, 0.0, None, False

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self.full_reads, self.adopted, self.full_at = [], 0, None

    def _seen(self):
        seen = self.target if self.block_present() else self.behind
        self.simulation.reading = replace(self.simulation.reading, target=seen, yaw=self.yaw, pitch=self.pitch)
        return seen

    def _read(self, tick):
        at, seen = self.clock(), self._seen()
        self.last_read = screen_read(tick, at, POSITION, self.yaw, self.pitch, seen, self.hotbar(at))
        self.last_burst, self.adopted_at, self.full_at = (SimpleNamespace(captured_at=at),), None, at
        self.full_reads.append(self.pressed_at is not None)

    def observe_report(self, park=None, *, not_before=0.0):
        if self.breaks_tool and self.pressed_at is not None:
            self.held = None
        self.clock.advance(self.full_cost)
        return super().observe_report(park, not_before=not_before)

    def read_reduced(self):
        reading = super().read_reduced()
        self.simulation.tick += 1
        present = self.block_present()
        seen = self.target if present else self.behind
        at = reading.captured_at
        return TrackReading(ok(POSITION, at), ok(self.yaw, at), ok(self.pitch, at),
                            ok(seen, at) if seen else unknown(at), ok(None, at) if seen else unknown(at),
                            ok(self.seen_id if present else OTHER, at) if seen else unknown(at), at,
                            self.simulation.tick, nothing_targeted=seen is None)

    def full_age(self):
        return None if self.full_at is None else self.clock() - self.full_at

    def adopt(self, read, captured_at):
        self.last_read, self.adopted_at, self.adopted = read, captured_at, self.adopted + 1

    def observe_since(self, since, max_age):
        read = ScreenAdapter.report_since(self, since, max_age)
        if read is None:
            return None
        seen = read.f3.target_block.value
        self.simulation.reading = replace(self.simulation.reading, target=seen, yaw=read.f3.yaw.value,
                                          pitch=read.f3.pitch.value)
        tick, self.simulation.tick = self.simulation.tick, read.observation.seq - 1
        observation = self.simulation.observe()
        self.simulation.tick = max(tick, read.observation.seq)
        return observation


class ChainCase(unittest.TestCase):
    def build(self, *, learned=0.6, solo=True, **world):
        self.clock, self.log = fx.RealClock(), []
        desktop = self.desktop = fx.FakeDesktop(self.clock, log=self.log)
        source = fx.FakeFrameSource(self.clock, fx.black_frame(), age=0.0, log=self.log)
        simulation = Simulation(CONFIG, "normal", lambda: False)
        self.world = FastWorld(simulation, profile(), self.clock, break_after=0.6, **world)
        self.world.day_clock = SimpleNamespace(pause_stops_time=solo)
        desktop.on_input = self.world.on_input
        self.inputs = fx.screen_inputs(desktop, source, clock=self.clock)
        self.control = ScreenControl(self.world, self.inputs, breaking=permissions(), drop_check=lambda *_: True,
                                     break_times=BreakTimes(FAST))
        self.control._tracker, self.looks = FakeTracker(self.world), []

        def look_by(to, start=None, quick=None):
            self.looks.append((to, quick, set(self.desktop.down)))
            self.world.yaw, self.world.pitch = to
            return SimpleNamespace(status="aligned", impulses=1, reason="")
        self.control.look_by = look_by
        self.engine = Engine(CONFIG, self.control)
        self.engine.started = True
        if learned is not None:
            self.key = (self.control._client_version() or "unknown", BLOCK, "minecraft:axe")
            self.control.break_times.record(self.key, learned)

    def propose(self):
        before = self.engine.observe()
        self.world.full_reads.clear()
        return self.engine.propose("break_block", {"target": list(TARGET), "block": BLOCK}, before,
                                   internal=True)


class BreakChainTests(ChainCase):
    def test_a_long_break_reads_the_whole_screen_only_while_the_button_is_held(self):
        self.build()
        result = self.propose()
        self.assertEqual((result["status"], result["break"]["status"]), ("confirmed", "broken"), result)
        self.assertEqual(self.world.full_reads, [True])  # une seule, pendant l'appui
        self.assertEqual(self.world.adopted, 1)
        self.assertEqual((self.world.presses, self.desktop.down), (1, set()))
        self.assertEqual(result["break"]["held_after"], "minecraft:axe")

    def test_the_turn_to_the_next_block_is_proven_by_reduced_readings(self):
        self.build()
        self.control.next_aim = NEXT
        result = self.propose()
        self.assertEqual(result["status"], "confirmed", result)
        (_, quick, held), = self.looks
        self.assertIsNotNone(quick)
        self.assertEqual(held, set())  # relâché avant de tourner
        self.assertEqual(self.world.full_reads, [True])
        self.assertGreater(self.world.last_read.observation.captured_at, self.inputs.last_input_end)

    def test_an_unknown_or_short_break_time_never_reads_the_whole_screen_while_holding(self):
        for learned in (None, 0.2):
            with self.subTest(learned):
                self.build(learned=learned)
                self.world.break_after = 0.2
                self.assertEqual(self.propose()["status"], "confirmed")
                self.assertNotIn(True, self.world.full_reads)

    def test_a_server_keeps_the_full_reading_after_the_release(self):
        self.build(solo=False)
        self.assertEqual(self.propose()["status"], "confirmed")
        self.assertEqual(self.world.adopted, 0)
        self.assertIn(False, self.world.full_reads)
        self.assertNotIn(True, self.world.full_reads)

    def test_a_block_that_comes_back_is_not_taken_for_broken(self):
        self.build(solo=False, revert=True)
        self.assertNotEqual((self.propose().get("break") or {}).get("status"), "broken")

    def test_a_tool_lost_during_the_hold_is_reported_and_teaches_no_time(self):
        self.build()
        self.world.breaks_tool = True
        count = self.control.break_times.count(self.key)
        result = self.propose()
        self.assertEqual(result["status"], "confirmed", result)
        self.assertNotEqual(result["break"]["held_after"], "minecraft:axe")
        self.assertEqual(self.control.break_times.count(self.key), count)


class HeldTurnTests(ChainCase):
    """Regard vers la bûche suivante émis « Attaquer » tenu, dans l'attente du jeu après un cassage (vrai
    ``look_by``, vraie émission des mouvements)."""

    GAIN = 0.15  # degrés par count

    def build(self, *, known=BLOCK, held=True, following=NEXT, **world):
        super().build(**world)
        del self.control.look_by
        self.world.yaw, self.world.pitch = reachable_angles(POSITION, TARGET, 0.0)
        gain = AxisGain(self.GAIN, GainSource.MEASURED, (self.GAIN,))
        self.control.aim = AimCalibration(calibration_key(self.world.profile), gain, gain)
        self.moves, self.gone_at, self.on_move = [], None, lambda: None
        world_input = self.world.on_input

        def on_input(event):
            world_input(event)
            if event[0] == "move":
                self.moves.append((self.clock(), bool(self.desktop.down)))
                self.world.yaw += event[1] * self.GAIN
                self.world.pitch += event[2] * self.GAIN
                self.on_move()
        self.desktop.on_input = on_input
        self.control.next_aim, self.control.turn_held = following, held
        if known is not None:
            self.control.terrain.observe(following, "solid", known, 0.0, "probe")

    def release_time(self):
        return self.inputs.last_input_end

    def aimed(self):
        yaw, pitch = reachable_angles(POSITION, self.control.next_aim, 0.0)
        return abs(angle_difference(yaw, self.world.yaw)) <= 0.5 and abs(pitch - self.world.pitch) <= 0.5

    def test_the_turn_to_a_known_log_ends_before_the_game_can_mine_again(self):
        self.build()
        start = self.clock()
        result = self.propose()
        self.assertEqual((result["status"], result["break"]["status"]), ("confirmed", "broken"), result)
        self.assertTrue(self.moves and all(held for _, held in self.moves), self.moves)
        self.assertTrue(self.aimed())
        self.assertEqual((self.world.presses, self.desktop.down), (1, set()))
        mined = self.world.pressed_total - self.world.break_after  # appui au-delà du cassage : sous les 5 ticks
        self.assertLess(mined, 0.25)
        self.assertGreater(self.world.last_read.observation.captured_at, self.moves[-1][0])  # preuve postérieure
        self.assertLess(start, self.moves[0][0])

    def test_an_unknown_other_or_unannounced_block_is_only_looked_at_after_the_release(self):
        for options in ({"known": None}, {"known": OTHER}, {"held": False}):
            with self.subTest(options):
                self.build(**options)
                self.assertEqual(self.propose()["status"], "confirmed")
                self.assertTrue(self.moves and not any(held for _, held in self.moves), self.moves)
                self.assertTrue(self.aimed())

    def test_a_server_never_turns_while_holding(self):
        self.build(solo=False)
        self.assertEqual(self.propose()["status"], "confirmed")
        self.assertFalse(any(held for _, held in self.moves))

    def test_a_turn_too_long_for_the_delay_waits_for_the_release(self):
        self.build()
        self.world.yaw = self.world.pitch = 0.0  # 135 degrés à tourner : dix sous-pas
        self.assertEqual(self.propose()["status"], "confirmed")
        self.assertTrue(self.moves and not any(held for _, held in self.moves))

    def test_a_turn_cut_by_the_delay_is_finished_after_the_release(self):
        self.build()
        self.on_move = lambda: self.desktop.down and self.clock.advance(0.2)  # le premier sous-pas prend tout le délai
        self.assertEqual(self.propose()["status"], "confirmed")
        self.assertEqual([held for _, held in self.moves][:2], [True, False])
        self.assertTrue(self.aimed())
        self.assertEqual((self.world.presses, self.desktop.down), (1, set()))

    def test_a_stop_or_a_lost_focus_during_the_turn_releases_at_once(self):
        for name in ("stop_at", "lost_focus_at"):
            with self.subTest(name):
                self.build()
                self.on_move = lambda name=name: setattr(self.desktop, name, self.clock())
                self.assertNotEqual(self.propose()["status"], "confirmed")
                self.assertEqual((len(self.moves), self.desktop.down), (1, set()))

    def test_a_block_seen_again_before_the_turn_never_turns_while_holding(self):
        self.build()
        read, seen = self.world.read_reduced, []

        def read_reduced():
            reading = read()
            if reading.nothing_targeted and self.desktop.down:
                seen.append(reading)
                if len(seen) > 1:  # la deuxième lecture remontre le bloc
                    return replace(reading, target_block=ok(TARGET, reading.captured_at), nothing_targeted=False,
                                   target_id=ok(BLOCK, reading.captured_at))
            return reading
        self.world.read_reduced = read_reduced
        self.propose()
        self.assertFalse(any(held for _, held in self.moves))

    def test_only_mouse_moves_are_admitted_and_only_during_a_hold(self):
        self.build()
        plan = plan_smooth_look(10, 0, profile=self.world.profile)
        with self.assertRaises(InputRefused):
            self.inputs.move_held(plan, until=self.clock() + 1.0)
        press = InputPlan((InputStep(StepKind.KEY_DOWN, code=30), InputStep(StepKind.KEY_UP, code=30)), 0.5)

        def step():
            self.inputs.move_held(press, until=self.clock() + 1.0)
        with self.assertRaises(InputAborted):
            self.inputs.hold_during((31,), step, max_seconds=1.0)
        self.assertNotIn(("key", 30, True), self.desktop.events)
        self.assertEqual(self.desktop.down, set())


class FastPillarWorld(PillarWorld):
    """``PillarWorld`` dont les lectures complètes sont de vraies ``ScreenRead`` (compte : ``full``)."""

    full, adopted_at, full_at = 0, None, None
    full_age, adopt = FastWorld.full_age, lambda self, read, at: (setattr(self, "last_read", read),
                                                                 setattr(self, "adopted_at", at))

    def _read(self, tick):
        super()._read(tick)
        old, at = self.last_read, self.clock()
        self.last_read = screen_read(tick, at, old.f3.position.value, 0.0, self.pitch, old.f3.target_block.value,
                                     old.hotbar)
        self.last_burst, self.adopted_at, self.full_at = (SimpleNamespace(captured_at=at),), None, at
        self.full += 1

    def read_reduced(self):
        reading = super().read_reduced()
        self.simulation.tick += 1
        return replace(reading, seq=self.simulation.tick, target_type=ok(None, reading.captured_at))

    def observe_since(self, since, max_age):
        read = ScreenAdapter.report_since(self, since, max_age)
        if read is None:
            return None
        f3 = read.f3
        self.simulation.reading = replace(self.simulation.reading, position=f3.position.value, pitch=f3.pitch.value,
                                          target=f3.target_block.value)
        tick, self.simulation.tick = self.simulation.tick, read.observation.seq - 1
        observation = self.simulation.observe()
        self.simulation.tick = max(tick, read.observation.seq)
        return observation


class PillarChainTests(PillarCase):
    def build(self, **world):
        super().build(**world)
        self.world.__class__ = FastPillarWorld
        self.world.day_clock = SimpleNamespace(pause_stops_time=True)

    def test_steps_up_and_down_are_proven_by_reduced_readings(self):
        self.build(hardness=0.6)
        self.control.break_times.record((self.control._client_version() or "unknown", LOG, LOG), 0.6)
        state = self.engine.observe()
        for name, args in (("pillar_up", {"item": LOG}), ("pillar_up", {"item": LOG}), ("pillar_down", {})):
            state, before = self.engine.recent() or self.engine.observe(), self.world.full
            result = self.engine.propose(name, args, state, internal=True)
            self.assertEqual(result["status"], "confirmed", result)
            self.assertLessEqual(self.world.full - before, 1)
            self.settled()
        self.assertEqual((len(self.control.pillar), self.world.position[1]), (1, 66.0))

    def test_holding_during_the_fall_never_breaks_the_block_below(self):
        self.build(hardness=0.6)
        self.control.break_times.record((self.control._client_version() or "unknown", LOG, LOG), 0.6)
        for _ in range(2):
            self.engine.propose("pillar_up", {"item": LOG}, self.engine.observe(), internal=True)
        self.engine.propose("pillar_down", {}, self.engine.observe(), internal=True)
        self.assertEqual(self.world.blocks.get((100, 65, 100)), LOG)
        self.assertLess(self.world.mined, self.world.hardness)

    def test_the_last_block_of_the_stack_forces_a_full_reading(self):
        self.build(count=1)
        state, before = self.engine.observe(), self.world.full
        self.assertEqual(self.engine.propose("pillar_up", {"item": LOG}, state, internal=True)["status"], "confirmed")
        self.assertGreater(self.world.full, before)


class AdoptTests(ChainCase):
    def setUp(self):
        self.build()
        self.engine.observe()

    def test_an_adopted_reading_takes_the_look_from_the_reduced_one_and_the_rest_from_the_full_one(self):
        full = self.world.last_read
        self.world.yaw = 12.0
        reading = self.control._adopt()
        read = self.world.last_read
        self.assertEqual((read.f3.yaw.value, read.observation.world.yaw.value), (12.0, 12.0))
        self.assertEqual(read.observation.seq, reading.seq)
        self.assertGreater(read.observation.seq, full.observation.seq)
        self.assertIs(read.hotbar, full.hotbar)

    def test_the_engine_accepts_the_carried_fields_but_never_an_old_look(self):
        self.control._adopt()
        self.control._adopt()  # deux de suite : l'âge reste celui de la lecture complète
        observation = replace(self.world.last_read.observation,
                              window=fx.window(800, 600))
        self.assertLess(observation.world.dimension.captured_at, observation.captured_at)
        self.assertEqual(observation.carried_since, observation.world.dimension.captured_at)
        self.assertEqual(observation.to_engine(now=self.clock()).reading.position, POSITION)
        with self.assertRaisesRegex(Uncertain, "antérieure"):
            replace(observation, carried_since=None).to_engine(now=self.clock())
        old = replace(observation.world.yaw, captured_at=observation.carried_since)
        with self.assertRaisesRegex(Uncertain, "antérieure"):
            replace(observation, world=replace(observation.world, yaw=old)).to_engine(now=self.clock())

    def test_nothing_is_adopted_under_an_old_full_reading_a_menu_or_an_unreadable_one(self):
        self.clock.advance(COMPOSED_AGE + 0.1)
        self.assertIsNone(self.control._adopt())
        self.engine.observe()
        read = self.world.last_read
        menu = replace(read.observation.interface, value=Interface.CHEST)
        self.world.last_read = replace(read, observation=replace(read.observation, interface=menu))
        self.assertIsNone(self.control._adopt())
        self.engine.observe()

        def broken():
            raise Uncertain("illisible")
        self.control._tracker = SimpleNamespace(read=broken, layout=None)
        self.assertIsNone(self.control._adopt())

    def test_a_reading_taken_before_the_end_of_the_input_is_not_enough(self):
        old = self.control._tracker.read()
        self.inputs.last_input_end = self.clock()
        reading = self.control._adopt(old)
        self.assertIsNot(reading, old)
        self.assertGreater(reading.captured_at, self.inputs.last_input_end)

    def test_the_adapter_dates_an_adopted_reading_by_its_own_capture(self):
        fake = SimpleNamespace(last_read="lecture", last_burst=(SimpleNamespace(captured_at=10.0),),
                               clock=lambda: 12.1)
        self.assertIsNone(ScreenAdapter.report_since(fake, 11.0, 0.35))
        ScreenAdapter.adopt(fake, "composée", 12.0)
        self.assertEqual(ScreenAdapter.report_since(fake, 11.0, 0.35), "composée")
        self.assertAlmostEqual(ScreenAdapter.full_age(fake), 2.1)  # l'âge reste celui de la vraie lecture


class MaskedTargetTests(ChainCase):
    """Essai du 2026-12-19 : la ligne du bloc visé illisible deux secondes arrêtait la série pendant une visée."""

    def failing(self, count, names, code="unreadable"):
        real, self.reads = self.control.observe, 0

        def observe():
            self.reads += 1
            if self.reads <= count:
                raise ScreenUncertain(code, "Champs non validés.", names)
            return real()
        self.control.observe = observe

    def test_a_target_line_hidden_for_a_moment_is_read_again_without_any_input(self):
        self.build()
        self.failing(4, ["target_block", "target_type"])
        self.assertEqual(self.control._observe_target().reading.position, POSITION)
        self.assertEqual((self.reads, self.desktop.down), (5, set()))

    def test_another_field_or_a_lasting_mask_is_an_error(self):
        self.build()
        self.failing(1, ["target_block", "position"])
        self.assertRaises(Uncertain, self.control._observe_target)
        self.assertEqual(self.reads, 1)
        self.failing(1000, ["target_block"])
        self.assertRaises(Uncertain, self.control._observe_target)
        self.assertEqual(self.reads, TARGET_RETRIES + 1)


class SeriesReferenceTests(unittest.TestCase):
    def test_the_gain_is_counted_from_before_the_first_break(self):
        first, later, env = object(), object(), SimpleNamespace()
        env.known_inventory = lambda: later
        self.assertIs(_SeriesEnv(env, [], first).known_inventory(), first)
        self.assertIs(_SeriesEnv(env, []).known_inventory(), later)
        env.known_inventory = lambda: None  # une action a pu changer l'inventaire : plus de référence
        self.assertIsNone(_SeriesEnv(env, [], first).known_inventory())


class PickupWaitTests(unittest.TestCase):
    def test_the_wait_counts_real_time_since_the_last_drop(self):
        clock = [10.0]

        def read(_):
            clock[0] += 0.12
        env = SimpleNamespace(now=lambda: clock[0], wait=lambda seconds: clock.__setitem__(0, clock[0] + seconds))
        run = CollectRun(CollectDropsGoal((0, 64, 0)), env, settings=CollectSettings())
        run.hotbar_proof, run.expected, run.since, run.phase = True, ("minecraft:oak_log", 3), 10.0, "wait"
        run._gain_in_hotbar = lambda: read(None)
        while run.phase == "wait":
            run._wait()
        self.assertGreaterEqual(clock[0] - 10.0, QUICK_DELAY)
        self.assertLess(clock[0] - 10.0, QUICK_DELAY + 0.35)


class LootTests(unittest.TestCase):
    def test_an_object_spreads_more_when_it_falls_from_higher(self):
        self.assertLess(spread(0), spread(5))
        self.assertLess(spread(5), spread(10))
        self.assertLess(spread(10), 3.0)

    def test_the_next_place_is_where_more_objects_can_lie_and_the_search_ends(self):
        plan, feet, seen = LootPlan([(0, y, 0) for y in range(64, 74)], 64), (0.5, 64.0, 0.5), []
        plan.visit((0.5, 0.5))
        while (column := plan.next(feet, 2, lambda c: True)) is not None:
            self.assertNotIn(column, seen)
            seen.append(column)
            plan.visit((column[0] + 0.5, column[1] + 0.5))
        self.assertTrue(1 <= len(seen) <= 6, seen)
        self.assertIsNone(plan.next(feet, 0, lambda c: True))

    def test_a_forbidden_column_is_never_given(self):
        plan = LootPlan([(0, 70, 0)], 64)
        self.assertIsNone(plan.next((0.5, 64.0, 0.5), 1, lambda c: False))


class LookPlanTests(unittest.TestCase):
    def test_a_cell_hidden_by_a_block_just_found_is_looked_at_by_another_face(self):
        position, solid = (0.5, 64.0, 0.5), set()
        cells = [(2, 72, 0), (2, 73, 0)]
        plan, seen = LookPlan(position, eye_position(position), cells, lambda b: b in solid), []
        solid.add((2, 72, 0))
        yaw, pitch = 0.0, 0.0
        while (chosen := plan.next(yaw, pitch, lambda cell: cell in solid)) is not None and len(seen) < 9:
            seen.append(chosen[0])
            (yaw, pitch) = chosen[1]
        self.assertEqual(set(seen), {(2, 73, 0)})
        self.assertLessEqual(len(seen), 2)


if __name__ == "__main__":
    unittest.main()
