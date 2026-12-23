"""Plongée avec respiration aquatique (SUB-01) : durée admise, effet perdu, illisible ou finissant sous l'eau. **En
simulation** : eau de ``dive_sim``, horloge simulée, icône simulée ; aucune entrée réelle."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import InputAborted
from runtime.screen_dive import ScreenDiver
from runtime.screen_effects import Breath

from minecraftia.air_watch import AirWatch
from minecraftia.dive import DiveMonitor, plan_dive
from minecraftia.effects import WATER_BREATHING, EffectBook
from minecraftia.engine import Stopped
from minecraftia.screen_input import DEFAULT_LIMITS
from minecraftia.state import FocusLost, Uncertain
from minecraftia.swim import SafetyWatch, SwimReading, SwimRefused
from minecraftia.water_config import DEFAULT_WATER
from test_dive import LEVEL, MapCase
from test_screen_dive import DEEP, DEEPER, SLOW, DiveCase

ORDINARY = DEFAULT_WATER.max_dive_seconds


class AirTests(unittest.TestCase):
    def test_full_air_is_believed_only_while_the_effect_is_proven(self):
        watch = AirWatch(10.0)
        self.assertEqual(watch.judge(20, 60.0, breathing=True), 20)
        self.assertIsNone(watch.judge(None, 60.0, breathing=True))
        self.assertIsNone(watch.judge(20, 60.0, breathing=False))


class MonitorTests(MapCase):
    """Échéance ordinaire à 8 s ; ``self.end`` : heure jusqu'à laquelle l'effet compte."""

    def setUp(self):
        super().setUp()
        self.end = 60.0
        safety = SafetyWatch(0.0, zone_ok=lambda position: True, min_health=12)
        safety.health = 20
        plan = plan_dive(self.terrain, self.fluids, (4, 59, 1), LEVEL, 50)
        self.monitor = DiveMonitor(plan, 8.0, safety, AirWatch(0.0), lambda position, low: None,
                                   breath=lambda now: self.end)

    def step(self, y, at, air=18):
        return self.monitor.step(SwimReading(at, (4.5, y, 1.5), 0.0, 20, air), at)

    def test_the_effect_moves_the_deadline_and_its_own_end_is_kept(self):
        self.assertIsNone(self.step(62.0, 20.0))
        self.end = 24.2  # depuis 61 : 3,23 s à garder
        self.assertIsNone(self.step(61.0, 20.9))
        self.end = 24.1
        self.assertEqual(self.step(61.0, 20.95), "dive_timeout")

    def test_a_lost_effect_gives_the_ordinary_deadline_back_at_once(self):
        self.assertIsNone(self.step(62.0, 6.0))
        self.end = None
        self.assertEqual(self.step(61.9, 6.05), "dive_timeout")

    def test_a_lost_effect_makes_full_air_doubtful_at_once(self):
        self.assertIsNone(self.step(62.0, 3.0, air=20))
        self.end = None
        self.assertEqual(self.step(61.9, 3.05, air=20), "air_unknown")

    def test_an_effect_shorter_than_the_ordinary_limit_never_shortens_it(self):
        self.end = 1.0
        self.assertIsNone(self.step(62.0, 3.0))


class BreathingDiveTests(DiveCase):
    seconds = 60.0

    def diver(self):
        self.book, self.icons, self.looks, self.failure = EffectBook(), {WATER_BREATHING}, 0, None
        if self.seconds is not None:
            self.book.note_panel({WATER_BREATHING: self.seconds}, self.clock(), "eau")

        def look():
            self.looks += 1
            if self.failure is not None:
                raise self.failure
            return frozenset(self.icons), self.clock()
        self.current = ScreenDiver(
            self.inputs, self.world, self.profile, self.terrain, self.fluids, zone_ok=self.zone_ok,
            gain=lambda: self.world.gain, look_limits=DEFAULT_LIMITS, water=self.water,
            breath=Breath(self.book, look))
        return self.current

    def long_dive(self, **options):
        """Plongée de six blocs, refusée en temps ordinaire ; l'air se lit plein, comme sous cet effet."""
        self.build(**{"sink": SLOW, **options})
        self.world.shown_air = lambda air: 20

    def test_the_time_admitted_is_the_time_left_minus_ten_seconds(self):
        self.long_dive(lift=0.02)
        self.current.dive(DEEPER)
        report = self.surfaced("dived", "reached")
        self.assertGreater(report["dive_seconds"], ORDINARY)
        self.assertEqual((report["breathing"], report["dive_overrun"]), (True, False))
        self.assertLess(report["deepest"], 59)

    def refused(self):
        with self.assertRaises(SwimRefused) as caught:
            self.current.dive(DEEPER)
        self.assertEqual((caught.exception.code, self.keys), ("dive_too_long", []))

    def test_an_absent_unreadable_or_short_effect_leaves_the_ordinary_limit(self):
        self.long_dive()
        self.icons.clear()
        self.refused()
        self.long_dive()
        self.failure = Uncertain("bande illisible")
        self.refused()
        self.seconds = 18.0  # 8 s une fois la marge retirée, 8,2 s prévues
        self.long_dive()
        self.refused()

    def test_an_effect_worn_out_while_getting_ready_never_starts_the_descent(self):
        self.seconds = 18.5
        self.long_dive()
        self.current.dive(DEEPER)
        self.surfaced("stopped", "dive_too_long")
        self.assertEqual(self.pressed("sneak"), [])

    def test_without_a_known_duration_the_screen_is_not_read_again(self):
        self.seconds = None
        self.build().dive(DEEP)
        report = self.surfaced("dived", "reached")
        self.assertEqual((self.looks, report["breathing"]), (0, False))

    def lost(self, height, reason, effect, air=20):
        self.long_dive()
        self.world.shown_air = lambda value: air
        self.below(height, lambda world: effect())
        self.current.dive(DEEPER)
        report = self.surfaced("stopped", reason)
        up = max(at for at, key, down in self.keys if key == "sneak" and not down)
        self.assertGreaterEqual(up, self.changed)
        self.assertLess(up - self.changed, 0.1)
        return report

    def test_an_effect_lost_or_unread_under_water_sends_the_player_up_at_once(self):
        self.lost(61.5, "air_unknown", lambda: self.icons.clear())
        self.lost(61.5, "air_unknown", lambda: setattr(self, "failure", Uncertain("illisible")))

    def test_an_effect_lost_past_the_ordinary_time_to_rise_is_a_timeout(self):
        report = self.lost(59.7, "dive_timeout", lambda: self.icons.clear(), air=18)
        self.assertEqual(report["descent_end"], "dive_timeout")

    def test_a_stop_or_a_lost_focus_while_the_icon_is_read_sends_nothing_more(self):
        for failure, code in ((FocusLost("focus"), "focus_lost"), (Stopped("arrêt"), "stopped")):
            with self.subTest(code):
                self.long_dive()

                def cut(world, failure=failure):
                    self.changed, self.failure = self.clock(), failure
                self.when(lambda world: "sneak" in world.keys and world.position[1] < 62, cut)
                with self.assertRaises(InputAborted):
                    self.current.dive(DEEPER)
                self.ends("interrupted", code)
                self.assertEqual([entry for entry in self.keys if entry[0] > self.changed and entry[2]], [])


if __name__ == "__main__":
    unittest.main()
