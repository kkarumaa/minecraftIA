"""Eaux difficiles au backend écran et au moteur : DIF-01, DIF-02, DIF-03. **En simulation** : ``ScreenInputs`` réel,
bureau simulé, eau de ``rapids_sim``, horloge simulée ; aucune fenêtre, aucune entrée réelle."""

import contextlib
import sys
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import INTERNAL_QUALIFIED, INVENTORY_NEUTRAL, InputAborted, ScreenControl
from runtime.screen_rapids import (
    RAPIDS_CAPABILITIES,
    RISE_AFTER,
    ScreenRapids,
    break_refusal,
    ice_break_time,
    rapids_proven,
)
from runtime.screen_swim import ScreenSwimmer

import screen_fixtures as fx
from minecraftia.block_break import parse_breaking
from minecraftia.block_place import Held
from minecraftia.break_timing import BreakTimes
from minecraftia.engine import RULES, Engine
from minecraftia.screen_input import DEFAULT_LIMITS, InputRefused, resolve_binding
from minecraftia.state import Uncertain
from minecraftia.swim import SwimRefused
from minecraftia.water_config import DEFAULT_WATER, WaterSettings
from minecraftia.water_map import EMPTY_FLUID
from rapids_sim import ICE, MAGMA, SOUL, RapidsWorld
from test_screen_dive import HELD, DiveCase
from test_screen_swim import CONFIG, LEVEL, SwimCase, WaterObserver
from water_sim import STONE

NAMES = ("jump", "forward", "back", "sneak", "attack")


def block(xs, zs):
    return {(x, z) for x in xs for z in zs}


class RapidsCase(SwimCase):
    def build(self, water, position, *, zone_ok=lambda position: True, may_break=None,
              break_time=lambda block: None, settings=DEFAULT_WATER, crouch=HELD, **options):
        self.clock = fx.FakeClock()
        text = (ROOT / "tests" / "data" / "options_default_qwerty.txt").read_text(encoding="utf-8")
        self.profile = fx.options_profile(None, text=text + crouch)
        codes = {resolve_binding(self.profile, f"key.{name}"): name for name in NAMES}
        self.world = RapidsWorld(self.clock, water, position, codes=codes, **options)
        self.terrain, self.fluids = self.world.maps()
        self.desktop, self.keys = fx.FakeDesktop(self.clock), []

        def on_input(event):
            if event[0] in ("key", "button"):
                self.keys.append((self.clock(), codes[event[1]], event[2]))
            self.world.on_input(event)
        self.desktop.on_input = on_input
        self.inputs = fx.screen_inputs(self.desktop, fx.FakeFrameSource(self.clock), clock=self.clock)
        extra = {} if may_break is None else {"may_break": may_break}
        self.current = ScreenRapids(
            self.inputs, self.world, self.profile, self.terrain, self.fluids, zone_ok=zone_ok,
            gain=lambda: self.world.gain, pitch_gain=lambda: self.world.gain, look_limits=DEFAULT_LIMITS,
            identify=self.world.aimed, break_time=break_time, water=settings, **extra)
        return self.current

    def no_banks(self, height=LEVEL + 1):
        """Plus aucune berge prouvée sèche à cette hauteur."""
        for cell in [cell for cell in self.fluids.cells
                     if cell[1] == height and (cell[0], cell[2]) not in self.world.water]:
            del self.fluids.cells[cell]

    def surfaced(self, status, reason):
        report = self.ends(status, reason)
        self.assertTrue(report["head_out"], report)
        self.assertFalse(self.world.head_under)
        return report

    def refused(self, code, request):
        with self.assertRaises(SwimRefused) as caught:
            request(self.current)
        self.assertEqual((caught.exception.code, self.keys), (code, []))

    def fails(self, condition, request, *, risen=False):
        """Une lecture lève une erreur imprévue, au premier pas où ``condition`` est vraie. ``risen`` : la capacité a sa
        propre sortie de secours, tête prouvée hors de l'eau."""
        def broken(now):
            self.world.blind = lambda now: False
            raise RuntimeError("panne")
        self.when(condition, lambda world: setattr(world, "blind", broken))
        with self.assertRaises(InputAborted) as caught:
            request(self.current)
        self.assertEqual((caught.exception.code, caught.exception.emitted), ("error", True))
        (self.surfaced if risen else self.ends)("interrupted", "error")

    @contextlib.contextmanager
    def merged(self):
        """La nage d'A4 : après une erreur imprévue, ``ScreenSwimmer._hold`` commande une remontée. Doublure tant
        que cette base ne l'a pas, sinon la vraie. Rend les étapes où cette remontée a réellement eu lieu."""
        rises, hold = [], ScreenSwimmer._hold
        real = getattr(ScreenSwimmer, "_rise_after", None)

        def rise(swimmer, cause):
            rises.append(swimmer.step_label)
            if real is not None:
                return real(swimmer, cause)
            try:
                swimmer.float_up()
            except InputRefused:
                pass
            swimmer.status, swimmer.reason = "interrupted", cause

        def rising_hold(swimmer, names, step, seconds, label):
            try:
                hold(swimmer, names, step, seconds, label)
            except InputRefused as error:
                if (swimmer.emitted and swimmer.cut is None and error.code in RISE_AFTER
                        and label not in ("dive_to", "swim_rise")):
                    swimmer._rise_after(error.code)
                raise

        with (unittest.mock.patch.object(ScreenSwimmer, "_rise_after", rise, create=True),
              unittest.mock.patch.object(ScreenSwimmer, "_hold", hold if real is not None else rising_hold)):
            yield rises

    def at_step(self, label):
        """Vrai pendant le maintien ``label`` d'une étape qui a sa propre sortie de secours."""
        return lambda world: self.current.own_rescue and self.current.step_label == label

    def rescued(self, name, calls, condition, request, *, risen=True):
        """Erreur imprévue avec la nage d'A4 : aucune remontée du parent, ``name`` appelée ``calls`` fois en tout."""
        rescue = unittest.mock.patch.object(self.current, name, wraps=getattr(self.current, name))
        with self.merged() as rises, rescue as spy:
            self.fails(condition, request, risen=risen)
        self.assertEqual((rises, spy.call_count), ([], calls))

    def raised(self, condition, request):
        """Erreur imprévue avec la nage d'A4, hors de ces étapes : une remontée du parent, tête sortie."""
        with self.merged() as rises:
            self.fails(condition, request, risen=True)
        self.assertEqual(len(rises), 1)

    def alarms(self, start, condition, request, after):
        """Air non lu, dégât, lecture perdue : la demande s'arrête avec ce motif, tête ressortie ; ``after`` : suite."""
        def blind(world):
            until = self.clock() + 0.3
            world.blind = lambda now: now < until
        for reason, effect in (("air_unknown", lambda world: setattr(world, "shown_air", lambda air: None)),
                               ("damage", lambda world: setattr(world, "health", 19)), ("unreadable", blind)):
            with self.subTest(reason):
                start()
                self.when(condition, effect)
                request(self.current)
                self.surfaced("stopped", reason)
                after()

    def cut(self, condition, request, start=None):
        """Arrêt d'urgence, puis focus perdu, au premier pas où ``condition`` est vraie : rien ne suit."""
        for attribute, code in (("stop_at", "stopped"), ("lost_focus_at", "focus_lost")):
            with self.subTest(code):
                swimmer, times = (start or self.start)(), []

                def change(world, attribute=attribute, times=times):
                    times.append(self.clock())
                    setattr(self.desktop, attribute, self.clock())
                self.when(condition, change)
                with self.assertRaises(InputAborted) as caught:
                    request(swimmer)
                self.assertTrue(caught.exception.emitted)
                self.ends("interrupted", code)
                self.assertEqual([entry for entry in self.keys if entry[0] > times[0] and entry[2]], [])
                self.assertLess(self.clock() - times[0], 0.1)


class MergeTests(RapidsCase):
    """Accord avec la nage d'A4 : options du constructeur transmises, une seule sortie après une erreur imprévue."""

    def test_the_constructor_hands_unknown_options_and_the_pitch_to_the_swimmer(self):
        self.build({(101, 100), (102, 100)}, (101.5, 64.2, 100.5))
        seen, real = {}, ScreenSwimmer.__init__

        def init(swimmer, *args, pitch_gain=None, first_bank=None, **options):
            seen.update(pitch_gain=pitch_gain, first_bank=first_bank)
            real(swimmer, *args, **options)

        def pitch():
            return 0.15
        with unittest.mock.patch.object(ScreenSwimmer, "__init__", init):
            swimmer = ScreenRapids(
                self.inputs, self.world, self.profile, self.terrain, self.fluids, zone_ok=lambda position: True,
                gain=lambda: 0.15, look_limits=DEFAULT_LIMITS, pitch_gain=pitch, first_bank="berge")
        self.assertEqual((seen, swimmer.pitch_gain), ({"pitch_gain": pitch, "first_bank": "berge"}, pitch))

    def test_without_a_rise_in_the_parent_the_override_does_nothing(self):
        self.build({(101, 100), (102, 100)}, (101.5, 64.2, 100.5))
        with unittest.mock.patch.object(ScreenSwimmer, "_rise_after", lambda swimmer, cause: None, create=True):
            self.current._rise_after("error")
        if not hasattr(ScreenSwimmer, "_rise_after"):
            self.current._rise_after("error")
        self.assertEqual(self.keys, [])


class CurrentTests(RapidsCase):
    """DIF-01 : rivière de 9 cases, courant de 1,4 bloc/s au milieu."""

    GOAL = (109, 95)

    def start(self, currents=None, **options):
        channel = {column: (0.0, 1.4) for column in block(range(104, 108), range(88, 113))}
        return self.build(block(range(101, 110), range(88, 113)), (102.5, 64.2, 95.5),
                          currents=channel if currents is None else currents, **options)

    def test_a_strong_current_is_crossed_and_ends_near_a_known_bank(self):
        self.start().cross(self.GOAL)
        report = self.surfaced("crossed", "arrived")
        self.assertGreaterEqual(report["arrival"][0], 108)
        self.assertGreater(self.world.position[0], 107.5)

    def test_a_current_too_strong_is_never_a_crossing(self):
        every = {column: (0.0, 3.0) for column in block(range(101, 110), range(88, 113))}
        self.start(every).cross(self.GOAL)
        self.surfaced("stopped", "current_too_strong")

    def test_refusals_press_nothing(self):
        beside = (105, LEVEL, 97)
        cases = (("belt_unknown", lambda: self.fluids.cells.pop(beside)),
                 ("fall_on_belt", lambda: self.fluids.observe(beside, EMPTY_FLUID, 2.0)),
                 ("hazard_on_path", lambda: self.fluids.observe(beside, "minecraft:lava", 2.0)),
                 ("no_known_exit", self.no_banks))
        for code, change in cases:
            with self.subTest(code):
                self.start()
                change()
                self.refused(code, lambda swimmer: swimmer.cross(self.GOAL))
        self.start(zone_ok=lambda position: position[0] < 109)
        self.refused("out_of_zone", lambda swimmer: swimmer.cross(self.GOAL))

    def test_an_interruption_in_the_current(self):
        self.cut(lambda world: "forward" in world.keys and world.position[0] > 104,
                 lambda swimmer: swimmer.cross(self.GOAL))

    def test_an_error_in_the_current_releases_everything(self):
        self.start()
        self.fails(lambda world: "forward" in world.keys and world.position[0] > 104,
                   lambda swimmer: swimmer.cross(self.GOAL))


class FallTests(RapidsCase):
    """DIF-01 : bassin à 64, chute de trois blocs en (106, 100), bassin haut à 67."""

    UP, DOWN = (106, 67, 100), (106, 64, 100)
    LOW, HIGH = (103.5, 64.2, 100.5), (108.5, 67.2, 100.5)

    def start(self, position=LOW, **options):
        pools = {column: (67, 66) for column in block(range(107, 110), range(99, 102))}
        pools[(106, 100)] = 67, 60
        return self.build(block(range(101, 106), range(99, 102)), position, pools=pools, falls={(106, 100)},
                          ground=dict.fromkeys(block(range(106, 114), range(95, 106)), 67), **options)

    def test_a_fall_is_climbed(self):
        self.start().fall(self.UP)
        self.surfaced("climbed", "reached")
        self.assertGreater(self.world.position[1], 66.3)

    def test_a_fall_is_descended(self):
        self.start(self.HIGH).fall(self.DOWN)
        self.surfaced("descended", "reached")
        self.assertLess(self.world.position[1], 65)
        self.assertLess(self.world.position[0], 106)

    def test_the_foot_no_look_can_name_and_the_air_only_read_empty_do_not_forbid_the_fall(self):
        """Vu en jeu : cerné d'eau, le pied de la chute n'est jamais nommé ; l'air du côté n'est que lu vide."""
        self.start()
        self.fluids.cells.pop((106, 64, 100))
        for y in (67, 68, 69):
            self.fluids.cells.pop((105, y, 100), None)
        self.current.fall(self.UP)
        self.surfaced("climbed", "reached")

    def test_refusals_press_nothing(self):
        cases = (("fall_too_high", (106, 69, 100), lambda: None),
                 ("not_a_fall", self.DOWN, lambda: None),
                 ("ascent_unknown", self.UP, lambda: self.fluids.cells.pop((106, 66, 100))),
                 ("no_side_exit", self.UP, lambda: self.terrain.placed((105, 66, 100), STONE, 2.0)),
                 ("no_known_exit", self.UP, lambda: self.no_banks(68)))
        for code, to, change in cases:
            with self.subTest(code):
                self.start()
                change()
                self.refused(code, lambda swimmer, to=to: swimmer.fall(to))

    def test_low_air_in_the_fall_leaves_it_by_the_open_side(self):
        self.start()
        self.when(lambda world: world.position[1] > 65.3 and world.column() == (106, 100),
                  lambda world: setattr(world, "shown_air", lambda air: 10))
        self.current.fall(self.UP)
        self.surfaced("stopped", "low_air")
        self.assertLess(self.world.position[0], 106)
        self.assertEqual(len(self.pressed("back")), 1)

    def test_an_interruption_in_the_fall(self):
        self.cut(lambda world: world.position[1] > 65.3 and world.column() == (106, 100),
                 lambda swimmer: swimmer.fall(self.UP))

    def test_an_error_in_the_fall_still_leaves_it(self):
        self.start()
        self.fails(lambda world: world.position[1] > 65.3 and world.column() == (106, 100),
                   lambda swimmer: swimmer.fall(self.UP), risen=True)
        self.assertLess(self.world.position[0], 106)

    def test_the_swimmers_own_rise_never_precedes_the_way_out_of_the_fall(self):
        def inside(world):
            return world.position[1] > 65.3 and world.column() == (106, 100)
        for start, to, condition, calls in ((self.LOW, self.UP, inside, 1),
                                            (self.HIGH, self.DOWN, self.at_step("follow_fall"), 1),
                                            (self.HIGH, self.DOWN, self.at_step("leave_fall"), 2)):
            with self.subTest(to=to, calls=calls):
                self.start(start)
                self.rescued("_leave_fall", calls, condition, lambda swimmer, to=to: swimmer.fall(to))
                self.assertLess(self.world.position[0], 106)

    def test_an_interruption_on_the_way_out_of_the_fall(self):
        with self.merged() as rises:
            self.cut(self.at_step("leave_fall"), lambda swimmer: swimmer.fall(self.DOWN),
                     lambda: self.start(self.HIGH))
        self.assertEqual(rises, [])

    def test_every_alarm_in_the_fall_leaves_it_by_the_open_side(self):
        self.alarms(self.start, lambda world: world.position[1] > 65.3 and world.column() == (106, 100),
                    lambda swimmer: swimmer.fall(self.UP), lambda: self.assertLess(self.world.position[0], 106))

    def test_an_obstacle_that_was_not_seen_ends_the_climb(self):
        self.start(hidden={(106, 66, 100)}).fall(self.UP)
        self.surfaced("stopped", "path_blocked")
        self.assertLess(self.world.position[1], 66)

    def test_a_sneak_key_that_toggles_is_refused(self):
        self.start(self.HIGH, crouch="toggleCrouch:true\n")
        self.refused("sneak_toggled", lambda swimmer: swimmer.fall(self.DOWN))

    keep_sneak = DiveCase.keep_sneak

    def test_sneak_still_read_as_held_only_delays_the_way_out(self):
        self.start(self.HIGH)
        self.keep_sneak(0.3)
        self.current.fall(self.DOWN)
        self.surfaced("descended", "reached")

    def test_a_sneak_key_that_never_lets_go_is_reported(self):
        self.start(self.HIGH)
        self.keep_sneak(float("inf"))
        with self.assertRaises(InputAborted) as caught:
            self.current.fall(self.DOWN)
        self.assertEqual((caught.exception.code, caught.exception.emitted), ("modifiers_held", True))
        self.ends("interrupted", "modifiers_held")
        sneak = self.pressed("sneak")[0]
        self.assertEqual([entry for entry in self.keys if entry[0] > sneak and entry[2]], [])
        self.assertLess(self.clock() - sneak, 7)


class BubbleTests(RapidsCase):
    """DIF-02 : bassin de 9 x 9, profond de 6 ; colonne de bulles en (105, 100)."""

    COLUMN = (105, 100)

    def start(self, floor=MAGMA, y=60.2, **options):
        swimmer = self.build(block(range(101, 110), range(96, 105)), (105.5, y, 100.5), depth=6,
                             floors={self.COLUMN: floor}, **options)
        self.world.air_ticks = 240  # déjà sous l'eau : des bulles d'air manquent
        return swimmer

    def test_a_known_pulling_column_is_left(self):
        self.start().leave_pull()
        self.surfaced("clear", "clear")
        self.assertNotEqual(self.world.column(), self.COLUMN)

    def test_an_unexpected_pull_is_recognised_and_left_at_once(self):
        self.start(unseen_floors={self.COLUMN}).cross((109, 100))
        report = self.surfaced("stopped", "pulled_down")
        self.assertEqual(report["push"], "pulled_down")
        self.assertNotEqual(self.world.column(), self.COLUMN)
        self.assertLess(self.world.position[0], 108)

    def test_a_known_pulling_column_is_avoided(self):
        self.start()
        self.refused("pull_on_path", lambda swimmer: swimmer.cross((109, 100)))

    def test_a_lifting_column_is_used_only_with_its_push_measured(self):
        self.start(SOUL, 59.2).ride()
        self.assertEqual(self.surfaced("lifted", "lifted")["push"], "lifted_up")

    def test_a_push_that_is_not_measured_ends_with_an_ordinary_rise(self):
        self.start(SOUL, 59.2)
        self.world.floors.clear()  # le fond est connu, mais aucune bulle ne pousse
        self.current.ride()
        self.assertIsNone(self.surfaced("stopped", "lift_unproven")["push"])

    def test_refusals_press_nothing(self):
        for code, options in (("no_lift", {"floor": STONE}), ("pull_on_path", {}),
                              ("lift_unknown", {"floor": SOUL, "unseen_floors": {self.COLUMN}})):
            with self.subTest(code):
                self.start(**options)
                self.refused(code, lambda swimmer: swimmer.ride())
        self.start(STONE)
        self.refused("no_pull", lambda swimmer: swimmer.leave_pull())

    def test_low_air_never_waits_for_the_bubbles(self):
        self.start(SOUL, 59.2)
        self.world.shown_air = lambda air: 10
        self.current.ride()
        self.surfaced("stopped", "low_air")

    def test_an_interruption_while_leaving_the_column(self):
        self.cut(lambda world: "forward" in world.keys, lambda swimmer: swimmer.leave_pull())

    def test_an_error_while_leaving_the_column_releases_everything(self):
        self.start()
        self.fails(lambda world: "forward" in world.keys, lambda swimmer: swimmer.leave_pull())

    def test_an_interruption_while_riding(self):
        self.cut(lambda world: world.position[1] > 60.5, lambda swimmer: swimmer.ride(),
                 lambda: self.start(SOUL, 59.2))

    def test_an_error_while_riding_releases_everything(self):
        self.start(SOUL, 59.2)
        self.fails(lambda world: world.position[1] > 60.5, lambda swimmer: swimmer.ride())

    def test_elsewhere_the_swimmers_own_rise_takes_place(self):
        self.start(y=62.5)
        self.raised(lambda world: "forward" in world.keys, lambda swimmer: swimmer.leave_pull())
        self.start(SOUL, 59.2)
        self.raised(lambda world: world.position[1] > 60.5, lambda swimmer: swimmer.ride())
        self.start(STONE)
        self.raised(lambda world: "forward" in world.keys, lambda swimmer: swimmer.cross((109, 100)))

    def test_without_calm_water_the_player_only_rises(self):
        water = block(range(101, 110), range(96, 105))
        self.build(water, (105.5, 62.8, 100.5), depth=6, floors=dict.fromkeys(water, MAGMA)).leave_pull()
        self.surfaced("stopped", "no_calm_water")
        self.assertEqual(self.pressed("forward"), [])


class IceTests(RapidsCase):
    """DIF-03 : bassin gelé de 9 x 3, trous en (102, 100) et (105, 100)."""

    HOLES = ((102, 100), (105, 100))
    UNDER = (107.5, 61.5, 100.5)

    def start(self, position=(102.5, 64.2, 100.5), holes=HOLES, **options):
        water = block(range(101, 110), range(99, 102))
        return self.build(water, position, depth=5, ice=water - set(holes), **options)

    def test_the_player_goes_from_a_hole_to_another_known_hole(self):
        self.start().under((105, 100))
        report = self.surfaced("emerged", "emerged")
        self.assertEqual(report["arrival"], [105, 100])
        self.assertLess(report["dive_seconds"], 8)

    def test_refusals_press_nothing(self):
        cases = (("no_exit_hole", (106, 100), self.HOLES, lambda: None),
                 ("dive_too_long", (108, 100), ((102, 100), (108, 100)), lambda: None),
                 ("unseen_on_path", (105, 100), self.HOLES, lambda: self.fluids.cells.pop((104, 62, 100))))
        for code, to, holes, change in cases:
            with self.subTest(code):
                self.start(holes=holes)
                change()
                self.refused(code, lambda swimmer, to=to: swimmer.under(to))

    def test_low_air_under_the_ice_goes_to_the_nearest_hole(self):
        self.start()
        self.when(lambda world: world.position[0] > 103.2,
                  lambda world: setattr(world, "shown_air", lambda air: 10))
        self.current.under((105, 100))
        self.surfaced("stopped", "low_air")
        self.assertIn(self.world.column(), self.HOLES)

    def test_an_interruption_under_the_ice(self):
        self.cut(lambda world: world.position[0] > 103.2, lambda swimmer: swimmer.under((105, 100)))

    def test_a_known_hole_is_preferred_to_breaking(self):
        self.start(self.UNDER, may_break=lambda cell, block: None).leave_ice()
        self.surfaced("emerged", "emerged")
        self.assertEqual((self.pressed("attack"), self.world.column()), ([], (105, 100)))

    def test_a_known_hole_that_froze_again_gives_way_to_breaking_the_known_ice(self):
        """Vu en jeu : poussé contre un trou refermé, le joueur y restait jusqu'au bout de son air."""
        for may, status, column in ((lambda *found: None, "emerged", (107, 100)),
                                    (lambda *found: "breaking_not_permitted", "uncertain", (105, 100))):
            with self.subTest(status):
                self.start(self.UNDER, may_break=may)
                self.world.ice.add((105, 100))
                self.current.leave_ice()
                self.assertEqual((self.current.status, self.world.column()), (status, column), self.current.reason)
                self.assertEqual(len(self.pressed("attack")), int(status == "emerged"))
                self.released()

    def test_the_water_under_the_ice_may_be_only_deduced(self):
        """F3 ne nomme jamais l'eau sous la glace : seul un regard passé par un trou la fait déduire."""
        self.start()
        for cell in [cell for cell in self.fluids.cells if cell[1] < LEVEL and self.fluids.state(cell) == "water"]:
            self.fluids.deduced[cell] = self.fluids.cells.pop(cell)
        self.current.under((105, 100))
        self.surfaced("emerged", "emerged")

    def test_the_ice_is_broken_only_with_the_permission(self):
        self.start(self.UNDER, holes=())
        self.refused("breaking_not_permitted", lambda swimmer: swimmer.leave_ice())
        asked = []
        self.start(self.UNDER, holes=(), may_break=lambda *found: asked.append(found)).leave_ice()
        self.assertEqual(self.surfaced("emerged", "emerged")["broken"], [107, LEVEL, 100])
        self.assertEqual((asked, len(self.pressed("attack"))), ([((107, LEVEL, 100), ICE)], 1))

    def test_another_block_in_sight_is_never_attacked(self):
        self.start(self.UNDER, holes=(), may_break=lambda *found: None)
        self.current.identify = lambda: ((107, LEVEL, 101), ICE)
        self.current.leave_ice()
        self.assertEqual((self.current.reason, self.pressed("attack")), ("ice_not_targeted", []))
        self.released()

    def test_an_interruption_while_breaking(self):
        self.start_plain, self.start = self.start, lambda: self.start_plain(
            self.UNDER, holes=(), may_break=lambda *found: None)
        self.cut(lambda world: "attack" in world.keys, lambda swimmer: swimmer.leave_ice())

    def test_an_error_while_breaking_releases_everything(self):
        self.start(self.UNDER, holes=(), may_break=lambda *found: None)
        self.fails(lambda world: "attack" in world.keys, lambda swimmer: swimmer.leave_ice())

    def test_an_error_under_the_ice_still_goes_to_a_hole(self):
        self.start()
        self.fails(lambda world: world.position[0] > 103.2, lambda swimmer: swimmer.under((105, 100)), risen=True)
        self.assertIn(self.world.column(), self.HOLES)

    def test_the_swimmers_own_rise_never_precedes_the_way_out_of_the_ice(self):
        self.start()
        self.rescued("_to_hole", 1, lambda world: world.position[0] > 103.2,
                     lambda swimmer: swimmer.under((105, 100)))
        self.assertIn(self.world.column(), self.HOLES)
        self.start(self.UNDER)
        self.rescued("_to_hole", 2, self.at_step("swim_aim"), lambda swimmer: swimmer.leave_ice())
        self.assertEqual(self.world.column(), (105, 100))
        for label in ("ice_aim", "leave_ice"):
            with self.subTest(label):
                self.start(self.UNDER, holes=(), may_break=lambda *found: None)
                self.rescued("float_up", 1, self.at_step(label), lambda swimmer: swimmer.leave_ice(), risen=False)
                self.assertLessEqual(len(self.pressed("attack")), 1)

    def test_every_alarm_under_the_ice_goes_to_a_hole(self):
        self.alarms(self.start, lambda world: world.position[0] > 103.2, lambda swimmer: swimmer.under((105, 100)),
                    lambda: self.assertIn(self.world.column(), self.HOLES))

    def test_a_sneak_key_that_toggles_is_refused(self):
        self.start(crouch="toggleCrouch:true\n")
        self.refused("sneak_toggled", lambda swimmer: swimmer.under((105, 100)))

    def frozen(self, seconds, *, ticks=20, allowed=10):
        """Un seul trou, en (102, 100) ; glace que la session permet de casser, en ``seconds`` s estimées."""
        self.start(holes=((102, 100),), may_break=lambda *found: None, break_time=lambda block: seconds,
                   settings=WaterSettings(allowed))
        self.world.break_ticks = ticks

    def test_an_exit_by_breaking_is_used_when_its_known_time_fits(self):
        self.frozen(1.0)
        self.current.under((104, 100))
        report = self.surfaced("emerged", "emerged")
        self.assertEqual((report["breaking"], report["broken"]), ([104, LEVEL, 100], [104, LEVEL, 100]))
        self.assertLess(report["dive_seconds"], 10)

    def test_an_exit_by_breaking_of_unknown_or_too_long_time_is_refused(self):
        for code, seconds, allowed in (("break_time_unknown", None, 10), ("dive_too_long", 2.5, 10),
                                       ("dive_too_long", 1.0, 8)):
            with self.subTest(code=code, seconds=seconds):
                self.frozen(seconds, allowed=allowed)
                self.refused(code, lambda swimmer: swimmer.under((104, 100)))

    def test_ice_that_does_not_break_leaves_time_to_come_back(self):
        self.frozen(1.0, ticks=10 ** 6)
        self.current.under((104, 100))
        report = self.surfaced("stopped", "dive_timeout")
        self.assertEqual((self.world.column(), report["broken"]), ((102, 100), None))
        self.assertLess(report["dive_seconds"], 10)

    def test_the_breaking_time_comes_from_the_tool_in_hand(self):
        times = BreakTimes()
        times.record(("1.20.6", ICE, "minecraft:iron_pickaxe"), 0.04)
        for held, expected in ((Held("minecraft:iron_pickaxe", 1), 1.28), (Held(None, 0), None), (None, None)):
            with self.subTest(held=held):
                control = SimpleNamespace(held_item=lambda before, held=held: held, break_times=times,
                                          _client_version=lambda: "1.20.6")
                self.assertEqual(ice_break_time(control, None, ICE), expected)

    def test_the_permission_is_the_one_of_the_session(self):
        def control(**breaking):
            found = parse_breaking({"breaking": breaking} if breaking else {}, CONFIG.zone)
            return SimpleNamespace(breaking=found, block_tags=None, reverted_blocks=set())
        cell = (101, 64, 100)
        self.assertEqual(break_refusal(control(), cell, ICE), "breaking_not_permitted")
        self.assertEqual(break_refusal(control(blocks=[STONE]), cell, ICE), "block_not_allowed")
        self.assertEqual(break_refusal(control(blocks=[ICE]), cell, ICE), "no_drop")
        self.assertIsNone(break_refusal(control(blocks=[ICE], require_drop=False), cell, ICE))


class EngineTests(RapidsCase):
    ICE_CELL = (107, 66, 100)

    def start(self, *, frozen=False):
        """``frozen`` : joueur sous une glace sans trou, que la session permet de casser."""
        water = block(range(101, 110), range(96, 105))
        if frozen:
            self.build(water, (107.5, 63.5, 100.5), level=66, depth=5, ice=water)
        else:
            self.build(water, (102.5, 64.2, 100.5))
        self.control = control = ScreenControl(WaterObserver(self.world, self.profile, self.clock), self.inputs)
        control.internal, control.swim_reader = frozenset(RAPIDS_CAPABILITIES), self.world
        control.terrain, control.fluids = self.terrain, self.fluids
        gain = SimpleNamespace(degrees_per_count=self.world.gain)
        control.calibration = lambda: SimpleNamespace(yaw=gain, pitch=gain)
        control.target_identity = self.world.aimed
        if frozen:
            control.breaking = parse_breaking({"breaking": {"blocks": [ICE], "require_drop": False}}, CONFIG.zone)
        patch = unittest.mock.patch("minecraftia.engine.time",
                                    SimpleNamespace(monotonic=self.clock, sleep=self.clock.advance))
        patch.start()
        self.addCleanup(patch.stop)
        self.engine = Engine(CONFIG, control)
        self.engine.started = True  # l'origine de départ est vérifiée ailleurs
        self.clock.advance(0.2)
        self.world.run()

    def propose(self, name, internal=True, **args):
        return self.engine.propose(name, args, self.engine.observe(), internal=internal)

    def test_a_crossing_is_confirmed_by_the_engine(self):
        self.start()
        result = self.propose("cross_current", to=[108, 100])
        self.assertEqual((result["status"], result["swim"]["status"]), ("confirmed", "crossed"), result)
        self.assertIsNone(self.engine.pending)
        self.released()

    def test_they_are_internal_only(self):
        self.start()
        self.engine.observe()
        self.assertFalse(set(RAPIDS_CAPABILITIES) & set(RULES))
        self.assertLessEqual(set(RAPIDS_CAPABILITIES), set(INTERNAL_QUALIFIED))
        self.assertEqual({entry["name"] for entry in self.engine.internal_capabilities()}, set(RAPIDS_CAPABILITIES))
        self.assertEqual(self.propose("leave_pull", internal=False)["status"], "refused")
        self.assertEqual(self.keys, [])

    def test_refusals_carry_their_reason_and_press_nothing(self):
        for name, args, code in (("follow_fall", {"to": [104, 66, 100]}, "ascent_unknown"),
                                 ("swim_under_ice", {"to": [102, 100]}, "too_close"),
                                 ("leave_ice", {}, "not_under_ice"), ("ride_bubbles", {}, "already_out"),
                                 ("leave_pull", {}, "no_pull")):
            with self.subTest(name):
                self.start()
                result = self.propose(name, **args)
                found = result["status"], result.get("detail_code"), self.keys
                self.assertEqual(found, ("refused", code, []), result)
                self.assertIsNone(self.engine.pending)

    def test_an_emergency_stop_is_reconciled_without_input(self):
        self.start()
        self.when(lambda world: "forward" in world.keys, lambda world: setattr(self.desktop, "stop_file", True))
        result = self.propose("cross_current", to=[108, 100])
        self.assertEqual((result["status"], result["code"]), ("uncertain", "stopped"), result)
        self.released()
        count = len(self.keys)
        self.desktop.stop_file = False
        result = self.engine.reconcile()
        self.assertEqual((result["status"], result["swim"]["in_water"], len(self.keys)), ("failed", True, count))

    def test_every_label_reaches_its_own_proof(self):
        self.start()
        before = self.engine.observe()
        after = self.engine.observe()
        for name in RAPIDS_CAPABILITIES:
            with self.subTest(name), unittest.mock.patch(
                    "runtime.screen_control.rapids_proven", wraps=rapids_proven) as proof:
                action = SimpleNamespace(label=name)
                # Aucune demande menée : refus de la preuve de la nage, pas celui de la preuve des lots de clics.
                with self.assertRaisesRegex(Uncertain, "La nage n'a pas été menée"):
                    self.control.effect_proven(action, before, after)
                proof.assert_called_once_with(self.control, action, after)
        self.assertEqual(set(RAPIDS_CAPABILITIES) - INVENTORY_NEUTRAL, {"swim_under_ice", "leave_ice"})

    def test_broken_ice_has_its_own_proof(self):
        self.start(frozen=True)
        result = self.propose("leave_ice")
        self.assertEqual((result["status"], result["swim"]["status"]), ("confirmed", "emerged"), result)
        self.assertEqual(result["swim"]["broken"], list(self.ICE_CELL))
        x, y, z = self.engine.observe().reading.position
        action = SimpleNamespace(label="leave_ice")
        self.control.effect_proven(action, None, SimpleNamespace(reading=SimpleNamespace(position=(x, y, z))))
        for position in ((x, 64.2, z), (x, 68.0, z), (x + 1, y, z)):
            with self.subTest(position=position), self.assertRaisesRegex(Uncertain, "glace"):
                self.control.effect_proven(action, None, SimpleNamespace(reading=SimpleNamespace(position=position)))

    def test_a_cut_while_breaking_is_reconciled_by_the_place_of_the_player(self):
        for opened in (False, True):
            with self.subTest(opened=opened):
                self.start(frozen=True)
                self.when(lambda world: "attack" in world.keys,
                          lambda world: setattr(self.desktop, "stop_file", True))
                result = self.propose("leave_ice")
                self.assertEqual((result["status"], result["code"]), ("uncertain", "stopped"), result)
                self.assertEqual((result["swim"]["breaking"], result["swim"]["broken"]), (list(self.ICE_CELL), None))
                self.released()
                if opened:  # la glace a cédé juste avant l'arrêt et le joueur est passé dans sa case
                    self.world.ice.discard((107, 100))
                    self.world.position, self.world.velocity = [107.5, 66.0, 100.5], [0.0, 0.0, 0.0]
                self.desktop.stop_file, count = False, len(self.keys)
                result = self.engine.reconcile()
                self.assertEqual((result["status"], result["swim"]["broken"], len(self.keys)),
                                 ("failed", list(self.ICE_CELL) if opened else None, count), result)
                self.assertIsNone(self.engine.pending)


if __name__ == "__main__":
    unittest.main()
