"""Plongée au backend écran (``runtime.screen_dive``) et au moteur : EAU-05, EAU-06, EAU-07. **En simulation** :
``ScreenInputs`` réel, bureau simulé, eau de ``dive_sim``, horloge simulée ; aucune fenêtre, aucune entrée réelle."""

import sys
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import INTERNAL_QUALIFIED, InputAborted, ScreenControl
from runtime.screen_dive import ScreenDiver

import screen_fixtures as fx
from dive_sim import DiveWorld
from minecraftia.engine import RULES, Engine
from minecraftia.screen_input import DEFAULT_LIMITS, resolve_binding
from minecraftia.state import FocusLost
from minecraftia.swim import SwimRefused
from minecraftia.water_config import DEFAULT_WATER, WaterSettings
from test_screen_swim import AFLOAT, ASHORE, CONFIG, LAVA, LEVEL, POND, SwimCase, WaterObserver
from water_sim import STONE

OVER = (104.5, 64.2, 100.5)
DEEP = (104, 59, 100)  # 5 blocs sous la surface : le plus profond admis en 8 s
DEEPER = (104, 58, 100)  # 6 blocs : le plus profond admis en 10 s
SUPPOSED = {"sink": 0.015, "lift": 0.025}  # descente et remontée aux 2 blocs/s que suppose ``DiveLimits``
SLOW = 0.0035  # descente d'environ 0,85 bloc/s
HELD = "toggleCrouch:false\n"  # « S'accroupir » se maintient


class DiveCase(SwimCase):
    def build(self, position=OVER, *, zone_ok=lambda position: True, water=DEFAULT_WATER, crouch=HELD, **options):
        self.clock = fx.FakeClock()
        text = (ROOT / "tests" / "data" / "options_default_qwerty.txt").read_text(encoding="utf-8")
        self.profile = fx.options_profile(None, text=text + crouch)
        codes = {resolve_binding(self.profile, f"key.{name}"): name for name in ("jump", "forward", "sneak")}
        self.world = DiveWorld(self.clock, POND, position, codes=codes, **{"depth": 10, **options})
        self.terrain, self.fluids = self.world.maps()
        self.desktop, self.keys = fx.FakeDesktop(self.clock), []
        self.zone_ok, self.water = zone_ok, water

        def on_input(event):
            if event[0] == "key":
                self.keys.append((self.clock(), codes[event[1]], event[2]))
            self.world.on_input(event)
        self.desktop.on_input = on_input
        self.inputs = fx.screen_inputs(self.desktop, fx.FakeFrameSource(self.clock), clock=self.clock)
        return self.diver()

    def diver(self):
        self.current = ScreenDiver(
            self.inputs, self.world, self.profile, self.terrain, self.fluids, zone_ok=self.zone_ok,
            gain=lambda: self.world.gain, look_limits=DEFAULT_LIMITS, water=self.water)
        return self.current

    def below(self, height, effect):
        """``effect(monde)`` une seule fois, dès que les pieds passent sous ``height``."""
        def change(world):
            self.changed = self.clock()
            effect(world)
        self.when(lambda world: world.position[1] < height, change)

    def keep_sneak(self, seconds, cut=None):
        """La touche de descente se lit encore tenue ``seconds`` après son relâchement. ``cut`` : attribut du bureau
        simulé (arrêt d'urgence ou focus) armé 0,7 s après ce relâchement."""
        def held():
            up = [at for at, key, down in self.keys if key == "sneak" and not down]
            if up and cut is not None:
                self.changed = up[-1] + 0.7
                setattr(self.desktop, cut, self.changed)
            return ["Maj"] if up and self.clock() - up[-1] < seconds else []
        self.desktop.held_modifiers = held

    def surfaced(self, status, reason):
        report = self.ends(status, reason)
        self.assertTrue(report["head_out"], report)
        self.assertFalse(self.world.head_under)
        return report


class DiveTests(DiveCase):
    def test_a_dive_reaches_the_cell_and_comes_back_in_time(self):
        self.build().dive(DEEP)
        report = self.surfaced("dived", "reached")
        self.assertLess(report["deepest"], 60)
        self.assertGreater(report["deepest"], 58.9)
        self.assertEqual((report["descent_end"], report["dive_overrun"]), ("reached", False))
        self.assertLess(report["dive_seconds"], DEFAULT_WATER.max_dive_seconds)
        self.assertEqual(self.pressed("forward"), [])
        self.assertEqual(len(self.pressed("sneak")), 1)
        self.assertGreater(self.pressed("jump")[-1], self.pressed("sneak")[0])
        self.assertEqual(self.world.health, 20)

    def test_the_player_first_swims_above_the_cell(self):
        self.build(AFLOAT).dive(DEEP)
        self.surfaced("dived", "reached")
        self.assertLess(max(self.pressed("forward")), self.pressed("sneak")[0])

    def test_the_setting_of_the_session_bounds_the_dive(self):
        for seconds, y, admitted in ((10, 58, True), (10, 57, False), (8, 59, True), (8, 58, False),
                                     (7, 59, False)):
            with self.subTest(seconds=seconds, y=y):
                diver = self.build(water=WaterSettings(seconds))
                if admitted:
                    diver.dive((104, y, 100))
                    self.surfaced("dived", "reached")
                    continue
                with self.assertRaises(SwimRefused) as caught:
                    diver.dive((104, y, 100))
                self.assertEqual((caught.exception.code, self.keys), ("dive_too_long", []))

    def test_sneak_still_read_as_held_only_delays_the_rise(self):
        self.build()
        self.keep_sneak(0.12)
        self.current.dive(DEEP)
        self.surfaced("dived", "reached")


class DeducedTests(DiveCase):
    """Eau vue en surface seulement ; dessous, déduite."""

    def deep(self, **options):
        self.build(**options)
        for cell in [cell for cell in self.fluids.cells if cell[1] < LEVEL]:
            del self.fluids.cells[cell]
            self.fluids._deduce(cell, 1.0)
        return self.diver()

    def test_a_dive_through_deduced_water_reaches_the_cell(self):
        self.deep().dive(DEEP)
        self.surfaced("dived", "reached")

    def test_a_blocked_cell_is_not_deduced_again(self):
        self.deep(hidden={(104, 60, 100)}).dive(DEEP)
        self.surfaced("stopped", "path_blocked")
        self.assertEqual(self.fluids.rejected, {(104, 60, 100)})
        self.keys.clear()
        with self.assertRaises(SwimRefused) as caught:
            self.diver().dive(DEEP)
        self.assertEqual((caught.exception.code, self.keys), ("ascent_unknown", []))

    def test_a_hurt_condemns_the_rest_of_the_way_once_back(self):
        self.deep()
        self.below(62.0, lambda world: setattr(world, "health", world.health - 4))
        self.current.dive(DEEP)
        self.surfaced("stopped", "damage")
        self.assertIn(DEEP, self.fluids.rejected)
        self.assertNotIn((104, 63, 100), self.fluids.rejected)


class DeadlineTests(DiveCase):
    """Durée totale : tenue dans le pire cas prévu ; dépassée, jamais réussie, sans jamais abréger la remontée."""

    def test_the_deepest_dives_admitted_fit_at_the_supposed_speeds_and_the_worst_release(self):
        for seconds, to in ((8, DEEP), (10, DEEPER)):
            with self.subTest(seconds=seconds):
                self.build(water=WaterSettings(seconds), read_seconds=0.15, **SUPPOSED)
                self.keep_sneak(0.45)
                self.current.dive(to)
                report = self.surfaced("dived", "reached")
                self.assertGreater(report["dive_seconds"], 4)
                self.assertLessEqual(report["dive_seconds"], seconds)

    def test_a_rise_decided_at_the_last_moment_still_ends_in_time(self):
        # Lecture à 4,32 s : pieds à 60,13, 3,67 s à garder, 7,99 s en tout, la descente continue. Lecture suivante à
        # 4,56 s : 59,92 et 3,77 s, soit 8,33 s. La case est atteinte, mais trop tard : sans la garde, « dived ».
        self.build(sink=SLOW, lift=SUPPOSED["lift"], read_seconds=0.24)
        self.keep_sneak(0.45)
        self.current.dive(DEEP)
        report = self.surfaced("stopped", "dive_timeout")
        self.assertEqual(report["descent_end"], "dive_timeout")
        self.assertGreater(report["dive_seconds"], 7)
        self.assertLessEqual(report["dive_seconds"], DEFAULT_WATER.max_dive_seconds)

    def test_a_slow_rise_goes_on_past_the_deadline_and_is_an_overrun(self):
        self.build(lift=0.0111)  # environ 0,61 bloc/s : deux remontées bornées
        self.current.dive(DEEP)
        report = self.surfaced("stopped", "dive_overrun")
        self.assertEqual((report["dive_overrun"], report["descent_end"]), (True, "reached"))
        self.assertGreater(report["dive_seconds"], DEFAULT_WATER.max_dive_seconds)

    def test_a_cell_reached_but_a_late_head_is_not_a_dive(self):
        self.build(lift=SUPPOSED["lift"])
        self.keep_sneak(3.8)
        self.current.dive(DEEP)
        report = self.surfaced("stopped", "dive_overrun")
        self.assertGreater(report["dive_seconds"], DEFAULT_WATER.max_dive_seconds)
        self.assertEqual(len([at for at in self.pressed("jump") if at > self.pressed("sneak")[0]]), 1)


class ReleaseTests(DiveCase):
    """Touche de descente encore lue tenue : la remontée est retentée, chaque attente est gardée."""

    def test_a_key_held_past_the_planned_delay_still_ends_with_a_rise(self):
        self.build()
        self.keep_sneak(1.5)
        self.current.dive(DEEP)
        self.surfaced("dived", "reached")
        self.assertGreater(self.pressed("jump")[-1] - self.pressed("sneak")[0], 1.5)

    def interrupted(self, code):
        with self.assertRaises(InputAborted) as caught:
            self.current.dive(DEEP)
        self.assertTrue(caught.exception.emitted)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual([entry for entry in self.keys if entry[0] > self.pressed("sneak")[0] and entry[2]], [])
        return self.ends("interrupted", code)

    def test_a_key_that_never_lets_go_is_reported_after_a_bounded_wait(self):
        self.build()
        self.keep_sneak(float("inf"))
        report = self.interrupted("modifiers_held")
        self.assertIsNone(report["head_out"])
        self.assertEqual(report["descent_end"], "reached")
        self.assertGreater(report["dive_seconds"], 4)
        self.assertLess(report["dive_seconds"], 7)

    def test_an_emergency_stop_or_a_lost_focus_during_the_wait_sends_nothing_more(self):
        for attribute, code in (("stop_at", "stopped"), ("lost_focus_at", "focus_lost")):
            with self.subTest(code):
                self.build()
                self.keep_sneak(2.0, attribute)
                self.interrupted(code)
                self.assertGreaterEqual(self.clock(), self.changed)
                self.assertLess(self.clock() - self.changed, 0.1)


class RefusalTests(DiveCase):
    """Refus motivés : aucune touche pressée."""

    def refused(self, code, change=lambda: None, to=DEEP, **options):
        self.build(**options)
        change()
        diver = self.diver()
        with self.assertRaises(SwimRefused) as caught:
            diver.dive(to)
        self.assertEqual((caught.exception.code, self.keys, diver.emitted), (code, [], False))

    def test_an_unseen_cell_or_an_unknown_or_covered_way_up(self):
        cases = (("unseen_water", lambda: self.fluids.cells.pop(DEEP)),
                 ("ascent_unknown", lambda: self.fluids.cells.pop((104, 61, 100))),
                 ("ascent_covered", lambda: self.terrain.placed((104, 62, 100), STONE, 2.0)),
                 ("ascent_covered", lambda: self.terrain.placed((104, LEVEL + 1, 100), STONE, 2.0)),
                 ("hazard_on_path", lambda: self.fluids.observe((105, 60, 100), LAVA, 2.0)),
                 ("out_of_zone", lambda: setattr(self, "zone_ok", lambda position: position[1] > 60)))
        for number, (code, change) in enumerate(cases):
            with self.subTest(number=number, code=code):
                self.refused(code, change)

    def test_a_cell_at_the_surface_a_line_not_seen_or_a_player_ashore(self):
        self.refused("target_at_surface", to=(104, LEVEL, 100))
        self.refused("unseen_on_path", lambda: self.fluids.cells.pop((102, LEVEL, 100)), position=AFLOAT)
        self.refused("not_in_water", position=ASHORE)

    def test_a_sneak_key_that_toggles_or_an_unknown_setting(self):
        self.refused("sneak_toggled", crouch="toggleCrouch:true\n")
        self.refused("sneak_mode_unknown", crouch="")


class RiseTests(DiveCase):
    """Chaque cause de remontée : la descente cesse, la tête ressort, l'issue n'est jamais réussie."""

    def rises(self, reason, height, effect, **options):
        self.build(**options)
        self.below(height, effect)
        self.current.dive(DEEP)
        report = self.surfaced("stopped", reason)
        stop = max(at for at, key, down in self.keys if key == "sneak" and not down)
        self.assertGreaterEqual(stop, self.changed)
        self.assertEqual(len(self.pressed("sneak")), 1)
        self.assertGreaterEqual(self.pressed("jump")[-1], stop)
        return stop - self.changed, report

    def test_low_air(self):
        delay, _ = self.rises("low_air", 62.0, lambda world: setattr(world, "shown_air", lambda air: 10))
        self.assertLess(delay, 0.1)

    def test_unread_air_is_not_tolerated(self):
        delay, _ = self.rises("air_unknown", 62.0, lambda world: setattr(world, "shown_air", lambda air: None))
        self.assertLess(delay, 0.1)

    def test_full_air_read_while_drowning_is_unknown(self):
        delay, _ = self.rises("air_unknown", 61.4, lambda world: setattr(world, "air_ticks", 0), sink=SLOW)
        self.assertLess(delay, 0.1)  # avant le premier dégât de noyade, une seconde plus tard

    def test_air_shown_full_for_the_whole_dive_ends_it_after_two_seconds(self):
        self.build(sink=SLOW)
        self.world.shown_air = lambda air: 20
        self.current.dive(DEEP)
        self.surfaced("stopped", "air_unknown")
        self.assertGreater(self.current.deepest, 60.5)

    def test_a_loss_of_health(self):
        delay, _ = self.rises("damage", 62.0, lambda world: setattr(world, "health", 19))
        self.assertLess(delay, 0.1)

    def test_an_unreadable_position(self):
        def blind(world):
            until = self.clock() + 0.3
            world.blind = lambda now: now < until
        delay, _ = self.rises("unreadable", 62.0, blind)
        self.assertLess(delay, 0.1)

    def test_the_time_admitted_is_kept_for_the_rise(self):
        _, report = self.rises("dive_timeout", 63.0, lambda world: None, sink=SLOW)
        self.assertGreater(report["deepest"], 59)
        self.assertLess(report["dive_seconds"], DEFAULT_WATER.max_dive_seconds)

    def test_an_obstacle_that_was_not_seen(self):
        _, report = self.rises("path_blocked", 62.0, lambda world: None, hidden={(104, 60, 100)})
        self.assertAlmostEqual(report["deepest"], 61.0)

    def test_the_edge_of_the_zone(self):
        self.rises("out_of_zone", 61.5, lambda world: None, zone_ok=lambda position: not 60 < position[1] < 61)

    def test_a_current_that_leaves_the_known_way_up(self):
        self.build()
        for y in (59, 60):
            del self.fluids.cells[(105, y, 100)]
        self.below(63.0, lambda world: setattr(world, "current", (3.0, 0.0)))
        self.current.dive(DEEP)
        self.surfaced("stopped", "ascent_unknown")

    def test_a_rise_that_never_shows_the_head_out_is_bounded_and_unproven(self):
        self.build()

        def drag(world):
            def hold_down(sim):
                sim.position[1] = min(sim.position[1], 60.0)
            world.on_tick = hold_down
        self.below(60.0, drag)
        self.current.dive(DEEP)
        report = self.ends("uncertain", "dive_overrun")  # deux remontées bornées, au-delà de l'échéance
        self.assertFalse(report["head_out"])
        self.assertGreater(report["dive_seconds"], DEFAULT_WATER.max_dive_seconds)
        self.assertLess(self.clock() - self.changed, 12.0)


class StartTests(DiveCase):
    """Arrêts avant la descente : la touche de descente n'est jamais pressée, la tête est hors de l'eau."""

    def held_back(self, reason, change, **options):
        self.build(**options)
        change()
        self.current.dive(DEEP)
        self.surfaced("stopped", reason)
        self.assertEqual(self.pressed("sneak"), [])

    def test_a_current_that_would_carry_the_player_under_an_unknown_column(self):
        self.held_back("drift", lambda: self.fluids.cells.pop((106, 60, 100)), current=(0.2, 0.0))

    def test_a_body_that_overlaps_an_unknown_column(self):
        self.held_back("off_column", lambda: self.fluids.cells.pop((105, 60, 100)), position=(104.8, 64.2, 100.5))

    def test_low_air_or_unread_air_at_the_surface(self):
        self.held_back("low_air", lambda: setattr(self.world, "shown_air", lambda air: 10))
        self.held_back("air_unknown", lambda: setattr(self.world, "shown_air", lambda air: None))


class InterruptionTests(DiveCase):
    """Arrêt d'urgence et focus perdu : tout est relâché aussitôt, rien ne suit. Erreur imprévue : remontée."""

    def cut(self, effect, code, *, rising=False):
        self.build()

        def ready(world):
            y = world.position[1]
            return "jump" in world.keys and y < 60.5 if rising else "sneak" in world.keys and y < 62

        def change(world):
            self.changed = self.clock()
            effect()
        self.when(ready, change)
        with self.assertRaises(InputAborted) as caught:
            self.current.dive(DEEP)
        self.ends("interrupted", code)  # in_water signalé, touches relâchées
        self.assertTrue(caught.exception.emitted)
        self.assertEqual([entry for entry in self.keys if entry[0] > self.changed and entry[2]], [])
        self.assertLess(self.clock() - self.changed, 0.1)

    def test_an_emergency_stop_while_going_down_or_up(self):
        for rising in (False, True):
            with self.subTest(rising=rising):
                self.cut(lambda: setattr(self.desktop, "stop_at", self.clock()), "stopped", rising=rising)

    def test_a_lost_focus_while_going_down_or_up(self):
        for rising in (False, True):
            with self.subTest(rising=rising):
                self.cut(lambda: setattr(self.desktop, "lost_focus_at", self.clock()), "focus_lost", rising=rising)

    def test_a_focus_lost_seen_by_the_reader(self):
        def broken(now):
            raise FocusLost("focus")
        self.cut(lambda: setattr(self.world, "blind", broken), "focus_lost")

    def test_an_unexpected_error_releases_everything_then_rises(self):
        self.build()

        def fail(world):
            def broken(now):
                world.blind = lambda now: False
                raise RuntimeError("panne")
            world.blind = broken
        self.below(62.0, fail)
        with self.assertRaises(InputAborted) as caught:
            self.current.dive(DEEP)
        self.assertEqual(caught.exception.code, "error")
        self.surfaced("interrupted", "error")

    def test_an_error_that_lasts_still_releases_everything(self):
        self.build()

        def fail(world):
            def broken(now):
                raise RuntimeError("panne")
            world.blind = broken
        self.below(62.0, fail)
        with self.assertRaises(InputAborted):
            self.current.dive(DEEP)
        self.ends("interrupted", "error")
        self.assertLess(self.clock() - self.changed, 0.2)


class EngineTests(DiveCase):
    """Zone de la configuration d'exemple : hauteurs 62 à 70, donc une plongée de deux blocs."""

    CELL = [104, 62, 100]

    def start(self, **options):
        self.build(AFLOAT, **options)
        self.control = control = ScreenControl(WaterObserver(self.world, self.profile, self.clock), self.inputs)
        control.internal, control.swim_reader = frozenset({"dive_to"}), self.world
        control.terrain, control.fluids = self.terrain, self.fluids
        control.calibration = lambda: SimpleNamespace(yaw=SimpleNamespace(degrees_per_count=self.world.gain))
        patch = unittest.mock.patch("minecraftia.engine.time",
                                    SimpleNamespace(monotonic=self.clock, sleep=self.clock.advance))
        patch.start()
        self.addCleanup(patch.stop)
        self.engine = Engine(CONFIG, control)
        self.engine.started = True  # l'origine de départ est vérifiée ailleurs
        self.clock.advance(0.2)
        self.world.run()

    def propose(self, internal=True, to=None):
        return self.engine.propose("dive_to", {"to": to or self.CELL}, self.engine.observe(), internal=internal)

    def test_a_dive_is_confirmed_by_the_engine(self):
        self.start()
        result = self.propose()
        self.assertEqual((result["status"], result["swim"]["status"]), ("confirmed", "dived"), result)
        self.assertEqual((result["swim"]["in_water"], result["swim"]["head_out"]), (True, True))
        self.assertLess(result["swim"]["deepest"], 63)
        self.assertIsNone(self.engine.pending)
        self.released()

    def test_it_is_internal_only(self):
        self.start()
        self.assertNotIn("dive_to", RULES)
        self.assertIn("dive_to", INTERNAL_QUALIFIED)
        self.assertEqual(self.propose(internal=False)["status"], "refused")
        self.assertEqual(self.keys, [])

    def test_refusals_carry_their_reason_and_press_nothing(self):
        def short():
            self.control.water_settings = WaterSettings(1)
        for code, change in (("ascent_unknown", lambda: self.fluids.cells.pop((104, 63, 100))),
                             ("dive_too_long", short)):
            with self.subTest(code):
                self.start()
                change()
                result = self.propose()
                self.assertEqual((result["status"], result["detail_code"], self.keys), ("refused", code, []), result)
                self.assertIsNone(self.engine.pending)
        self.start()
        self.assertEqual(self.propose(to=[104, 61, 100])["status"], "refused")  # hors de la zone
        self.assertEqual(self.keys, [])

    def test_a_dive_cut_short_is_a_failure_that_leaves_nothing_pending(self):
        self.start()
        self.when(lambda world: "sneak" in world.keys,
                  lambda world: setattr(world, "shown_air", lambda air: 10))
        result = self.propose()
        self.assertEqual((result["status"], result["code"]), ("failed", "action_failed"), result)
        self.assertEqual((result["swim"]["reason"], result["swim"]["head_out"]), ("low_air", True))
        self.assertIsNone(self.engine.pending)

    def test_an_emergency_stop_under_water_is_reconciled_without_input(self):
        self.start()
        self.when(lambda world: "sneak" in world.keys and world.head_under,
                  lambda world: setattr(self.desktop, "stop_file", True))
        result = self.propose()
        self.assertEqual((result["status"], result["code"]), ("uncertain", "stopped"), result)
        self.assertIs(result["swim"]["in_water"], True)
        self.released()
        count = len(self.keys)
        self.desktop.stop_file = False
        result = self.engine.reconcile()
        self.assertEqual((result["status"], result["swim"]["status"], result["swim"]["in_water"]),
                         ("failed", "stopped", True), result)
        self.assertEqual(len(self.keys), count)
        self.assertIsNone(self.engine.pending)


if __name__ == "__main__":
    unittest.main()
