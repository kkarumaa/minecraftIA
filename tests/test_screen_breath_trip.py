"""Trajet sous respiration aquatique au backend écran (``runtime.screen_breath_trip``) et au moteur : SUB-01, SUB-04.
**En simulation** : ``ScreenInputs`` réel, bureau simulé, galerie de ``cave_sim``, icône et horloge simulées ; aucune
fenêtre, aucune entrée réelle."""

import sys
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.minecraft_control import ControlError
from runtime.screen_breath_trip import BREATH_CAPABILITIES, ScreenBreather, StepFailed, linger
from runtime.screen_cave import BandTracker
from runtime.screen_control import INTERNAL_QUALIFIED, InputAborted, ScreenControl
from runtime.screen_effects import Breath

import screen_fixtures as fx
from cave_sim import CaveWorld
from minecraftia.breath_trip import Stay, TripLimits
from minecraftia.effects import WATER_BREATHING, EffectBook
from minecraftia.engine import RULES, Engine, Stopped
from minecraftia.screen_input import DEFAULT_LIMITS, InputRefused, resolve_binding
from minecraftia.state import FocusLost, Uncertain
from minecraftia.swim import SwimRefused
from minecraftia.water_config import DEFAULT_WATER
from test_cave import cave
from test_screen_cave import NAMES, CaveScreenCase, FrameTracker
from test_screen_dive import HELD
from test_screen_swim import CONFIG, LEVEL, WaterObserver
from water_sim import FULL_AIR, STONE

FEET = LEVEL - 1
PLACE = (103, FEET, 100)
ORDINARY = DEFAULT_WATER.max_dive_seconds


class BreathWorld(CaveWorld):
    """``breathing`` : l'effet agit, l'air ne baisse pas sous l'eau."""

    breathing = True

    def _breathe(self):
        if not self.breathing:
            super()._breathe()
        elif not self.head_under:
            self.air_ticks = min(FULL_AIR, self.air_ticks + 4)


class TripCase(CaveScreenCase):
    def build(self, end=103, *, cells=None, seconds=90.0, aged=0.0, pocket=False, width=(100,),
              zone_ok=lambda position: True, crouch=HELD, **options):
        """Galerie de x = 100 à ``end``, sans poche au bout sauf ``pocket``. ``seconds`` : durée lue dans l'inventaire
        il y a ``aged`` s, ``None`` : jamais lue. ``cells`` : cases d'eau données à la place de la galerie."""
        self.clock = fx.FakeClock()
        text = (ROOT / "tests" / "data" / "options_default_qwerty.txt").read_text(encoding="utf-8")
        self.profile = fx.options_profile(None, text=text + crouch)
        codes = {resolve_binding(self.profile, f"key.{name}"): name for name in NAMES}
        wet, air = cave(end, width=width)
        if not pocket:
            air.discard((end, LEVEL + 1, 100))
        self.world = BreathWorld(self.clock, cells or wet, air, (100.5, 64.2, 100.5), codes=codes, **options)
        self.terrain, self.fluids = self.world.maps()
        self.desktop, self.keys = fx.FakeDesktop(self.clock), []

        def on_input(event):
            if event[0] == "key":
                self.keys.append((self.clock(), codes[event[1]], event[2]))
            self.world.on_input(event)
        self.desktop.on_input = on_input
        self.inputs = fx.screen_inputs(self.desktop, fx.FakeFrameSource(self.clock), clock=self.clock)
        self.book, self.icons, self.unread = EffectBook(), {WATER_BREATHING}, None
        if seconds is not None:
            self.book.note_panel({WATER_BREATHING: seconds}, self.clock() - aged, "eau")
        self.current = ScreenBreather(
            self.inputs, self.world, self.profile, self.terrain, self.fluids, zone_ok=zone_ok,
            gain=lambda: self.world.gain, look_limits=DEFAULT_LIMITS, breath=Breath(self.book, self.look))
        return self.current

    # -- ce qui arrive en route ----------------------------------------------------------------------------------------

    def lose(self, world):
        """L'effet cesse : icône disparue, l'air baisse."""
        self.icons.clear()
        world.breathing = False

    def hide(self, world):
        self.unread = Uncertain("bande illisible")

    def ends_in(self, seconds):
        """L'effet ne compte plus que ``seconds`` s, marge de 10 s retirée."""
        self.book.durations[WATER_BREATHING] = (seconds + 10.0, self.clock())

    def home(self, reason, **more):
        """Revenu au départ, tête sortie, avec ``reason`` ; l'air ordinaire a suffi si l'effet s'est perdu."""
        report = self.surfaced("stopped", reason, 100)
        self.assertEqual((report["turned_back"], report["exit"]), (reason, None))
        self.assertEqual(self.world.health, more.get("health", 20))
        if report["airless_seconds"] is not None:
            self.assertLessEqual(report["airless_seconds"], ORDINARY)
        return report


class VisitTests(TripCase):
    def test_a_visit_with_a_stay_comes_back_to_the_start(self):
        self.build().visit(PLACE, (linger(5),))
        report = self.surfaced("visited", "visited", 100)
        self.assertEqual((report["turned_back"], report["breathing"], report["dive_overrun"]), (None, True, False))
        self.assertGreaterEqual(report["stays"][0]["seconds"], 5)
        self.assertLess(report["stays"][0]["seconds"], 5.8)
        self.assertGreater(report["dive_seconds"], ORDINARY)  # plus long que l'air ordinaire ne le permettrait
        self.assertIsNone(report["airless_seconds"])

    def test_a_long_stay_is_held_by_several_bounded_holds(self):
        self.build().visit(PLACE, (linger(45),))
        self.assertGreaterEqual(self.surfaced("visited", "visited", 100)["stays"][0]["seconds"], 45)

    def test_a_place_below_the_way_is_reached_and_left(self):
        self.build(102, cells={(x, y, 100) for x in (100, 101, 102) for y in range(61, LEVEL + 1)})
        lowest = []

        def look(trip, judge):
            lowest.append(self.world.position[1])
        self.current.visit((102, 61, 100), ((Stay("regard", 1.0), look),))
        self.surfaced("visited", "visited", 100)
        self.assertLess(lowest[0], 61.5)

    def test_steps_are_done_in_order_and_their_real_duration_is_told(self):
        done = []

        def step(name, seconds):
            def run(trip, judge):
                done.append(name)
                self.clock.advance(seconds)
            return Stay(name, 2.0), run
        self.build(102).visit((102, FEET, 100), (step("a", 1.5), step("b", 0.5)))
        report = self.surfaced("visited", "visited", 100)
        self.assertEqual(done, ["a", "b"])
        self.assertAlmostEqual(report["stays"][0]["seconds"], 1.5, delta=0.1)
        self.assertAlmostEqual(report["airless_max"], self.current.plan.back + 2.0, delta=0.01)

    def test_an_effect_lost_on_the_way_back_changes_nothing_to_the_return(self):
        self.build()
        self.when(lambda world: world.yaw > 0 and "forward" in world.keys, self.lose)
        self.current.visit(PLACE)
        self.surfaced("visited", "visited", 100)
        self.assertEqual(self.world.health, 20)


class FarTests(TripCase):
    """Au-delà de ce que l'air ordinaire couvre (D9, PR2) : seule la durée de l'effet compte."""

    FAR = (118, FEET, 100)

    def test_a_far_place_is_visited_and_the_accepted_risk_is_told(self):
        for to, over in ((self.FAR, True), (PLACE, False)):
            with self.subTest(to=to):
                self.build(to[0])
                self.current.visit(to, (linger(5),))
                report = self.surfaced("visited", "visited", 100)
                self.assertIs(report["airless_over_ordinary"], over)
                self.assertIs(report["airless_max"] > ORDINARY, over)

    def test_an_effect_lost_far_away_turns_back_at_once(self):
        for x in (112.0, None):
            with self.subTest(x=x):
                self.build(118)
                reached = []

                def lose(world, reached=reached):
                    self.where = world.position[0]
                    self.lose(world)
                    world.on_tick = lambda sim: reached.append(sim.position[0])

                def run(trip, judge, lose=lose):
                    lose(self.world)
                    return trip.hover(5.0, judge)
                if x is not None:
                    self.past(x, lose)
                self.current.visit(self.FAR, () if x is not None else ((Stay("étape", 5.0, blind=0.0), run),))
                report = self.surfaced("stopped", "effect_absent", 100)
                self.assertEqual((report["turned_back"], report["breathing"]), ("effect_absent", False))
                self.assertLess(max(reached) - self.where, 0.8)
                self.assertLessEqual(report["airless_seconds"], report["airless_max"])
                if x is None:
                    self.assertGreater(report["airless_seconds"], ORDINARY)

    def test_a_long_stay_without_a_look_is_led_when_the_effect_covers_it(self):
        def run(trip, judge):
            self.clock.advance(19.0)
        self.build(102)
        self.current.visit((102, FEET, 100), ((Stay("coffre", 20.0), run),))
        report = self.surfaced("visited", "visited", 100)
        self.assertAlmostEqual(report["airless_max"], self.current.plan.back + 20.0, delta=0.01)
        self.assertIs(report["airless_over_ordinary"], True)

    def test_a_long_straight_way_renews_its_holds(self):
        self.build(107)
        self.current.trip_limits = TripLimits(slice_seconds=1.0)
        self.current.visit((107, FEET, 100))
        self.surfaced("visited", "visited", 100)
        since, longest = None, 0.0
        for at, name, down in self.keys:
            if name == "forward":
                longest = longest if down or since is None else max(longest, at - since)
                since = at if down else None
        self.assertGreater(longest, 0.5)
        self.assertLess(longest, 1.3)

    def test_a_far_return_that_closes_takes_a_detour_longer_than_the_one_of_the_caves(self):
        cells = {(x, y, z) for x in range(100, 114) for y in (FEET, LEVEL) for z in (100, 102)}
        cells |= {(x, y, 101) for x in (100, 113) for y in (FEET, LEVEL)}
        self.build(113, cells=cells)

        def close(world):
            for y in (FEET, LEVEL):
                self.terrain.placed((101, y, 100), STONE, 2.0)
                world.blocks.add((101, y, 100))
        self.past(112.4, close)
        self.current.visit((113, FEET, 100))
        report = self.surfaced("stopped", "return_closed", 100)
        self.assertIsNone(report["exit"])


class RefusalTests(TripCase):
    """Refus motivés : aucune touche pressée."""

    def refused(self, code, to=PLACE, steps=(), change=lambda: None, **options):
        self.build(**options)
        change()
        with self.assertRaises(SwimRefused) as caught:
            self.current.visit(to, steps)
        self.assertEqual((caught.exception.code, self.keys, self.current.emitted), (code, [], False))

    def test_without_a_proven_effect(self):
        self.refused("effect_absent", seconds=None)
        self.refused("effect_absent", change=lambda: self.icons.clear())
        self.refused("effect_absent", change=lambda: self.hide(None))
        self.refused("effect_ending", seconds=10.0)
        self.refused("duration_too_old", seconds=300.0, aged=121.0)

    def test_an_effect_or_a_recent_duration_too_short(self):
        self.refused("effect_too_short", seconds=20.0)
        self.refused("duration_too_old", seconds=300.0, aged=95.0, steps=(linger(20),))

    def test_a_stay_that_does_not_fit(self):
        def never(trip, judge):
            self.fail("étape menée malgré le refus")
        self.refused("stay_too_long", steps=(linger(70),))
        self.refused("stay_too_long", steps=(linger(35), linger(35)))
        self.refused("stay_too_long", seconds=40.0, steps=((Stay("coffre", 20.0), never),))

    def test_a_place_too_far_unknown_or_out_of_the_zone(self):
        self.refused("effect_too_short", (108, FEET, 100), end=108, seconds=30.0)
        self.refused("search_bounded", change=lambda: setattr(self.current, "trip_limits", TripLimits(max_nodes=2)))
        self.refused("no_known_way", change=lambda: self.fluids.cells.pop((101, LEVEL, 100)))
        self.refused("already_there", (100, FEET, 100))
        self.refused("out_of_zone", zone_ok=lambda position: position[0] < 103)
        self.refused("sneak_toggled", crouch="toggleCrouch:true\n")


class DepartureTests(TripCase):
    """Arrêts à la surface : la touche de descente n'est jamais pressée."""

    def held_back(self, reason, effect, delay=1.5):
        self.build()
        began = self.clock()
        self.when(lambda world: self.clock() > began + delay, effect)
        self.current.visit(PLACE)
        self.surfaced("stopped", reason, 100)
        self.assertEqual(self.pressed("sneak"), [])

    def test_an_effect_lost_or_worn_out_while_getting_ready(self):
        self.held_back("effect_absent", self.lose)
        self.held_back("effect_too_short", lambda world: self.ends_in(9.0))

    def test_air_that_is_not_full(self):
        self.held_back("air_not_full", lambda world: setattr(world, "shown_air", lambda air: 18), delay=0.0)


class TurnBackTests(TripCase):
    """Chaque motif de demi-tour, à l'aller puis pendant une étape."""

    def turns_back(self, reason, effect, *, x=101.3, steps=(), **options):
        """À l'aller, dès ``x`` ; ``x`` à ``None`` : pendant une étape."""
        self.build(**options)
        reached = []

        def change(world):
            self.where = world.position[0]
            effect(world)
            world.on_tick = lambda sim: reached.append(sim.position[0])
        if x is None:
            def run(trip, judge):
                change(self.world)
                return trip.hover(5.0, judge)
            steps = ((Stay("étape", 5.0, blind=0.0), run),)
        else:
            self.past(x, change)
        self.current.visit(PLACE, steps)
        self.assertLess(max(reached) - self.where, 0.8)  # élan compris : plus aucune avance
        return self

    def test_the_effect_or_the_air_no_longer_proven_at_every_stage(self):
        cases = (("effect_absent", self.lose), ("effect_absent", self.hide),
                 ("air_dropping", lambda world: setattr(world, "shown_air", lambda air: 19)),
                 ("air_unknown", lambda world: setattr(world, "shown_air", lambda air: None)),
                 ("effect_ending", lambda world: self.ends_in(-1.0)))
        for number, (reason, effect) in enumerate(cases):
            for x in (101.3, 102.6, None):
                with self.subTest(number=number, reason=reason, x=x):
                    self.turns_back(reason, effect, x=x).home(reason)

    def test_an_effect_lost_at_the_farthest_place_leaves_enough_ordinary_air(self):
        self.build(107)

        def run(trip, judge):
            self.lose(self.world)
            return trip.hover(5.0, judge)
        self.current.visit((107, FEET, 100), ((Stay("étape", 5.0, blind=0.0), run),))
        report = self.home("effect_absent")
        self.assertGreater(report["airless_seconds"], 3.0)
        self.assertLessEqual(report["airless_seconds"], report["airless_max"])
        self.assertLessEqual(report["airless_max"], ORDINARY)

    def test_only_the_return_and_its_margin_are_left(self):
        for x in (102.0, None):
            with self.subTest(x=x):
                report = self.turns_back("effect_too_short", lambda world: self.ends_in(5.0), x=x)\
                    .home("effect_too_short")
                self.assertIs(report["dive_overrun"], False)

    def test_a_stay_that_no_longer_fits_is_not_reached(self):
        self.turns_back("stay_too_long", lambda world: self.ends_in(10.0), x=102.0, steps=(linger(10),))
        self.assertEqual(self.home("stay_too_long")["stays"], [])

    def test_damage_or_a_lost_reading(self):
        def blind(world):
            until = self.clock() + 0.3
            world.blind = lambda now: now < until
        for x in (101.3, None):
            with self.subTest(x=x):
                self.turns_back("damage", lambda world: setattr(world, "health", 19), x=x).home("damage", health=19)
                self.turns_back("unreadable", blind, x=x).home("unreadable")

    def test_an_obstacle_that_was_not_seen(self):
        self.build(hidden={(102, LEVEL, 100), (102, FEET, 100)})
        self.current.visit(PLACE)
        self.home("path_blocked")

    def test_a_current_that_leaves_the_line(self):
        self.build(width=(99, 100, 101))

        def push(world):
            until, world.current = self.clock() + 0.8, (0.0, 3.0)

            def calm(sim):
                if self.clock() > until:
                    sim.current = (0.0, 0.0)
            world.on_tick = calm
        self.past(101.3, push)
        self.current.visit(PLACE)
        self.home("off_path")

    def test_a_way_ahead_closed_or_doubtful(self):
        def close(world):
            self.terrain.placed((103, LEVEL, 100), STONE, 2.0)
        self.turns_back("path_closed", close).home("path_closed")
        self.turns_back("unseen_on_path", lambda world: self.fluids.crossed((103, LEVEL, 100), 2.0))\
            .home("unseen_on_path")

    def test_a_return_that_closes_leads_to_the_other_known_air(self):
        self.build(pocket=True)

        def close(world):
            for y in (FEET, LEVEL):
                self.terrain.placed((101, y, 100), STONE, 2.0)
                world.blocks.add((101, y, 100))
        self.past(102.4, close)
        self.current.visit(PLACE)
        report = self.surfaced("stopped", "return_closed", 103)
        self.assertEqual(report["exit"], [103, LEVEL, 100])


class StepTests(TripCase):
    """Étapes données par l'appelant."""

    AT = (102, FEET, 100)

    def visit(self, run, stay=None, *after, **options):
        self.build(102, **options)
        self.current.visit(self.AT, ((stay or Stay("étape", 2.0), run), *after))

    def never(self, trip, judge):
        self.fail("étape menée alors que la précédente a échoué")

    def test_a_step_longer_than_announced_ends_the_trip(self):
        self.visit(lambda trip, judge: self.clock.advance(3.5) and None, None, (Stay("suite", 1.0), self.never))
        report = self.home("stay_overrun")
        self.assertEqual([(stay["name"], stay["announced"]) for stay in report["stays"]], [("étape", 2.0)])
        self.assertAlmostEqual(report["stays"][0]["seconds"], 3.5, delta=0.1)

    def test_a_watched_step_longer_than_announced_is_ended_by_the_judge(self):
        self.visit(lambda trip, judge: trip.hover(20.0, judge), Stay("étape", 2.0, blind=0.0))
        self.assertLess(self.home("stay_overrun")["stays"][0]["seconds"], 3.0)

    def test_the_effect_is_judged_before_the_overrun_itself(self):
        self.visit(lambda trip, judge: self.clock.advance(36.0) and None, seconds=40.0)
        self.surfaced("stopped", "effect_ending", 100)

    def test_the_effect_lost_during_a_blind_step_is_seen_right_after_it(self):
        def run(trip, judge):
            self.lose(self.world)
            self.clock.advance(1.5)
        self.visit(run, None, (Stay("suite", 1.0), self.never))
        self.home("effect_absent")

    def test_a_step_that_did_not_read_the_effect_as_announced_ends_the_trip(self):
        self.visit(lambda trip, judge: self.clock.advance(2.0) and None, Stay("étape", 5.0, blind=0.0),
                   (Stay("suite", 1.0), self.never))
        self.home("stay_overrun")

    def test_a_reason_given_by_the_judge_cannot_be_ignored(self):
        def run(trip, judge):
            self.world.shown_air = lambda air: 19
            trip.hover(1.0, judge)
            self.world.shown_air = lambda air: 20
        self.visit(run, Stay("étape", 2.0, blind=0.0), (Stay("suite", 1.0), self.never))
        self.home("air_dropping")

    def test_a_step_that_fails_or_is_refused_without_input_leads_back(self):
        def refused(trip, judge):
            raise InputRefused("no_chest", "coffre absent")
        for run in (lambda trip, judge: "no_chest", refused):
            with self.subTest(run.__name__):
                self.visit(run, None, (Stay("suite", 1.0), self.never))
                self.home("no_chest")

    def test_an_unexpected_error_in_a_step_leads_back_and_stays_uncertain(self):
        def run(trip, judge):
            raise RuntimeError("panne")
        with self.assertRaises(StepFailed):
            self.visit(run)
        self.surfaced("interrupted", "step_error", 100)

    def test_an_interruption_raised_by_a_step_sends_nothing_more(self):
        aborted = {"completed": 0, "ended_at": 0.0}
        cases = (("stopped", lambda: Stopped("arrêt")), ("focus_lost", lambda: FocusLost("focus")),
                 ("stopped", lambda: ControlError("Stopped: F8 or stop file.")),
                 ("focus_lost", lambda: InputAborted("focus_lost", "focus", emitted=False, **aborted)),
                 ("send_failed", lambda: InputAborted("send_failed", "envoi", emitted=True, **aborted)))
        for number, (code, error) in enumerate(cases):
            with self.subTest(number=number, code=code):
                def run(trip, judge, error=error):
                    self.changed = self.clock()
                    raise error()
                with self.assertRaises((InputAborted, Uncertain, ControlError)) as caught:
                    self.visit(run)
                self.assertIsNone(self.ends("interrupted", code)["head_out"])
                self.assertEqual([entry for entry in self.keys if entry[0] >= self.changed and entry[2]], [])
                self.assertIsNot(getattr(caught.exception, "emitted", True), False)


class InterruptionTests(TripCase):
    """Arrêt d'urgence et focus perdu : tout est relâché, rien ne suit, à l'aller, sur place et au retour."""

    def cut(self, attribute, code, stage):
        self.build()

        def change(world):
            self.changed = self.clock()
            setattr(self.desktop, attribute, self.changed)

        def run(trip, judge):
            change(self.world)
            return trip.hover(5.0, judge)
        steps = ((Stay("étape", 5.0, blind=0.0), run),) if stage == "stay" else ()
        if stage == "out":
            self.when(lambda world: world.position[0] > 101.6, change)
        elif stage == "back":
            self.when(lambda world: world.yaw > 0 and "forward" in world.keys, change)
        with self.assertRaises(InputAborted) as caught:
            self.current.visit(PLACE, steps)
        self.assertTrue(caught.exception.emitted)
        self.assertIsNone(self.ends("interrupted", code)["head_out"])  # in_water signalé, touches relâchées
        self.assertTrue(self.world.head_under)
        self.assertEqual([entry for entry in self.keys if entry[0] > self.changed and entry[2]], [])
        self.assertLess(self.clock() - self.changed, 0.2)

    def test_an_emergency_stop_or_a_lost_focus(self):
        for attribute, code in (("stop_at", "stopped"), ("lost_focus_at", "focus_lost")):
            for stage in ("out", "stay", "back"):
                with self.subTest(code=code, stage=stage):
                    self.cut(attribute, code, stage)

    def test_a_stop_or_a_lost_focus_seen_by_the_icon(self):
        for error, code in ((Stopped("arrêt"), "stopped"), (FocusLost("focus"), "focus_lost")):
            with self.subTest(code):
                self.build()
                self.past(101.6, lambda world, error=error: setattr(self, "unread", error))
                with self.assertRaises(InputAborted):
                    self.current.visit(PLACE)
                self.assertIsNone(self.ends("interrupted", code)["head_out"])
                self.assertEqual([entry for entry in self.keys if entry[0] > self.changed and entry[2]], [])

    def test_an_unexpected_error_leads_back_to_the_start(self):
        self.build()

        def fail(world):
            def broken(now):
                world.blind = lambda now: False
                raise RuntimeError("panne")
            world.blind = broken
        self.past(101.6, fail)
        with self.assertRaises(InputAborted):
            self.current.visit(PLACE)
        self.surfaced("interrupted", "error", 100)


class EngineTests(TripCase):
    def start(self, **options):
        self.build(102, **options)
        look = unittest.mock.patch("runtime.screen_effects.look_icons", lambda control: self.look())
        look.start()
        self.addCleanup(look.stop)
        self.control = control = ScreenControl(WaterObserver(self.world, self.profile, self.clock), self.inputs)
        control.internal, control.swim_reader = frozenset(BREATH_CAPABILITIES), self.world
        control.terrain, control.fluids, control.effects = self.terrain, self.fluids, self.book
        gain = SimpleNamespace(degrees_per_count=self.world.gain)
        control.calibration = lambda: SimpleNamespace(yaw=gain, pitch=gain)
        patch = unittest.mock.patch("minecraftia.engine.time",
                                    SimpleNamespace(monotonic=self.clock, sleep=self.clock.advance))
        patch.start()
        self.addCleanup(patch.stop)
        self.engine = Engine(CONFIG, control)
        self.engine.started = True  # l'origine de départ est vérifiée ailleurs
        self.clock.advance(0.2)
        self.world.run()

    def propose(self, internal=True, **args):
        return self.engine.propose("swim_breathing", {"to": [102, FEET, 100], **args}, self.engine.observe(),
                                   internal=internal)

    def test_a_visit_is_confirmed_by_the_engine(self):
        self.start()
        result = self.propose(seconds=3)
        self.assertEqual((result["status"], result["swim"]["status"]), ("confirmed", "visited"), result)
        self.assertEqual((result["swim"]["in_water"], result["swim"]["head_out"]), (True, True))
        self.assertGreaterEqual(result["swim"]["stays"][0]["seconds"], 3)
        self.assertIsNone(self.engine.pending)
        self.released()

    def test_it_is_internal_only(self):
        self.start()
        self.assertNotIn("swim_breathing", RULES)
        self.assertIn("swim_breathing", INTERNAL_QUALIFIED)
        self.assertEqual(self.propose(internal=False)["status"], "refused")
        self.assertEqual(self.keys, [])

    def test_refusals_are_explained_and_press_nothing(self):
        def other_session():
            self.book.session = "autre"
        for code, change, args in (("effect_absent", lambda: self.book.forget(), {}),
                                   ("effect_absent", other_session, {}),
                                   ("stay_too_long", lambda: None, {"seconds": 90})):
            with self.subTest(code=code, change=change.__name__):
                self.start()
                change()
                result = self.propose(**args)
                self.assertEqual((result["status"], result["detail_code"], self.keys), ("refused", code, []), result)
                self.assertTrue(result["swim"]["detail"])
                self.assertIsNone(self.engine.pending)

    def test_a_turn_back_is_a_failure_that_leaves_nothing_pending(self):
        self.start()
        self.past(101.3, self.lose)
        result = self.propose()
        self.assertEqual((result["status"], result["code"]), ("failed", "action_failed"), result)
        self.assertEqual((result["swim"]["reason"], result["swim"]["head_out"]), ("effect_absent", True))
        self.assertIsNone(self.engine.pending)

    def test_an_emergency_stop_is_reconciled_without_input(self):
        self.start()
        self.past(101.3, lambda world: setattr(self.desktop, "stop_file", True))
        result = self.propose()
        self.assertEqual((result["status"], result["code"]), ("uncertain", "stopped"), result)
        self.assertEqual((result["swim"]["in_water"], result["swim"]["head_out"]), (True, None))
        self.released()
        count = len(self.keys)
        self.desktop.stop_file = False
        result = self.engine.reconcile()
        self.assertEqual((result["status"], result["swim"]["in_water"], len(self.keys)), ("failed", True, count))
        self.assertIsNone(self.engine.pending)

    def test_no_whole_frame_is_read_from_the_departure_to_the_return(self):
        def blind(world):
            until = self.clock() + 0.3
            world.blind = lambda now: now < until
        self.start()
        tracker = FrameTracker(self.world)
        reader = SimpleNamespace(tracker=tracker)
        reader.read = lambda: reader.tracker.read()
        self.control.swim_reader = reader
        self.past(101.3, blind)
        result = self.propose()
        self.assertEqual(result["swim"]["reason"], "unreadable", result)
        self.assertEqual(tracker.scans, [((100, 100), False)])  # une fois, avant le départ
        self.assertIsInstance(reader.tracker, BandTracker)


if __name__ == "__main__":
    unittest.main()
