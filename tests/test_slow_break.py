"""Fatigue de minage et cassage ralenti (SUB-06, tâche D8, docs/eau-et-bateaux.md) : icône sur images fictives, durée
prévue, puis ``break_block`` au moteur. **En simulation** : aucune fenêtre, aucune entrée réelle."""

import sys
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_effects import look_fatigue

import effect_fixtures as ef
import screen_fixtures as fx
from minecraftia.effects import EFFECTS, MINING_FATIGUE, WATER_BREATHING, read_fatigue, read_icons
from minecraftia.engine import Stopped
from minecraftia.ice import UNDERWATER_SLOWDOWN
from minecraftia.slow_break import (
    FATIGUE_SLOWDOWN,
    OFF_GROUND,
    TIRED,
    TOO_LONG,
    UNKNOWN,
    Slowness,
    expected_seconds,
    slow_refusal,
)
from minecraftia.state import FocusLost, Uncertain
from test_block_break_engine import POSITION, BreakCase

SPRITES = ef.sprites((*EFFECTS, MINING_FATIGUE))
SECOND_ROW = 30  # px d'interface : haut de l'icône d'un effet néfaste


def place(slot=1, row=SECOND_ROW, scale=2):
    return (1280 // scale - 25 * slot + 3) * scale, row * scale


class IconTests(unittest.TestCase):
    def canvas(self, slot=1, alpha=1.0):
        canvas = fx.Canvas(1280, 160)
        ef.draw_icon(canvas, MINING_FATIGUE, *place(slot), 2, alpha)
        return canvas

    def seen(self, canvas, sprites=SPRITES):
        return read_fatigue(canvas.freeze(), 2, sprites, fx.TEXT)

    def test_the_icon_is_seen_in_the_second_row(self):
        for slot in (1, 3):
            self.assertIs(self.seen(self.canvas(slot)), True)
        canvas = self.canvas()
        ef.draw_hud(canvas, (WATER_BREATHING,))
        self.assertIs(self.seen(canvas), True)
        self.assertEqual(read_icons(canvas.freeze(), 2, SPRITES, fx.TEXT), {WATER_BREATHING})

    def test_the_icon_is_seen_under_the_lines_of_f3(self):
        canvas, (x, y) = self.canvas(), place()
        ef.veil(canvas, x, y, 36, 22)
        canvas.glyph(x, y + 2, "1", 2, fx.TEXT)
        self.assertIs(self.seen(canvas), True)

    def test_an_absence_is_read_only_on_places_that_cannot_hold_it(self):
        self.assertIs(self.seen(fx.Canvas(1280, 160)), False)
        canvas = fx.Canvas(1280, 160)
        ef.draw_hud(canvas, EFFECTS)
        self.assertIs(self.seen(canvas), False)

    def test_a_doubtful_icon_is_unknown_never_absent(self):
        x, y = place()

        def hidden(canvas):
            canvas.rect(x, y, 36, 36, fx.TEXT)

        def altered(canvas):
            canvas.rect(x + 10, y + 10, 2, 2, (1, 254, 1))

        def doubled(canvas):
            ef.draw_icon(canvas, MINING_FATIGUE, *place(2), 2)

        def toast(canvas):  # deux bulles : la seconde recouvre toute la rangée
            for top in (0, 64):
                canvas.rect(1280 - 320, top, 320, 64, (0, 0, 0))
                canvas.rect(1280 - 318, top + 2, 316, 60, (40, 40, 40))
        for change in (hidden, altered, doubled, toast):
            with self.subTest(change.__name__):
                canvas = self.canvas()
                change(canvas)
                self.assertIsNone(self.seen(canvas))
        for alpha in (0.3, 0.7):  # clignotement des dix dernières secondes
            with self.subTest(alpha=alpha):
                self.assertIsNone(self.seen(self.canvas(alpha=alpha)))

    def test_without_the_sprite_or_the_whole_band_it_is_unknown(self):
        self.assertIsNone(self.seen(self.canvas(), ef.sprites()))
        self.assertIsNone(read_fatigue(fx.Canvas(1280, 100).freeze(), 2, SPRITES, fx.TEXT))

    def test_the_band_of_the_window_is_read_and_a_failure_is_unknown(self):
        bands, failure = [], []

        def grab_band(top, height):
            bands.append((top, height))
            if failure:
                raise failure[0]
            return SimpleNamespace(frame=self.canvas().freeze(), captured_at=1.0)
        control = SimpleNamespace(effect_icons=SPRITES, observer=SimpleNamespace(
            source=SimpleNamespace(grab_band=grab_band),
            profile=SimpleNamespace(gui_scale=SimpleNamespace(ok=True, value=2)),
            config=SimpleNamespace(f3_style=SimpleNamespace(color=fx.TEXT))))
        self.assertIs(look_fatigue(control), True)
        self.assertEqual(bands, [(0, 128)])
        failure.append(Uncertain("illisible"))
        self.assertIsNone(look_fatigue(control))
        for error in (FocusLost("focus"), Stopped("arrêt")):
            failure[0] = error
            with self.assertRaises(type(error)):
                look_fatigue(control)


class DurationTests(unittest.TestCase):
    def test_the_expected_time_counts_the_fatigue_and_the_water(self):
        tired, wet = Slowness(True), Slowness(False, True)
        self.assertEqual(expected_seconds(2.0, None, 6.0, Slowness(False)), 2.0)
        self.assertAlmostEqual(expected_seconds(2.0, None, 6.0, tired), 2.0 * FATIGUE_SLOWDOWN)
        self.assertAlmostEqual(expected_seconds(None, None, 6.0, tired), 6.0 * FATIGUE_SLOWDOWN)
        self.assertAlmostEqual(expected_seconds(0.4, None, 6.0, wet), 0.4 * UNDERWATER_SLOWDOWN / OFF_GROUND)
        self.assertAlmostEqual(expected_seconds(0.4, None, 6.0, Slowness(False, True, False)),
                               0.4 * UNDERWATER_SLOWDOWN)
        self.assertEqual(expected_seconds(0.4, 3.0, 6.0, wet), 3.0)  # mesuré sous l'eau : l'eau y est déjà comptée
        self.assertEqual(expected_seconds(None, None, 6.0, wet), 6.0)

    def test_a_time_beyond_the_bound_or_unknown_under_water_is_refused(self):
        self.assertEqual(slow_refusal(Slowness(True), 7.0, 6.0), TIRED)
        self.assertEqual(slow_refusal(Slowness(False, True), 7.0, 6.0), TOO_LONG)
        self.assertEqual(slow_refusal(Slowness(None, True), 1.0, 6.0), UNKNOWN)
        for slow in (Slowness(None), Slowness(True), Slowness(False, True)):
            self.assertIsNone(slow_refusal(slow, 6.0, 6.0))


class BreakTests(BreakCase):
    """``break_block`` ; ``self.fatigue()`` : ce que montre l'icône."""

    def start(self, fatigue, *, learned=None, wet=False, **world):
        self.build(**world)
        self.fatigue = fatigue if callable(fatigue) else lambda: fatigue
        patch = unittest.mock.patch("runtime.screen_control.look_fatigue", lambda control: self.fatigue())
        patch.start()
        self.addCleanup(patch.stop)
        if learned is not None:
            self.times.record(self.key_for(), learned)
        if wet:
            x, y, z = POSITION
            self.control.fluids.observe((int(x // 1), int((y + 1.62) // 1), int(z // 1)), "minecraft:water", 1.0)

    def pressed(self):
        return self.world.pressed_at is not None

    def stopped_by(self, code, result):
        self.assertEqual((result["status"], result["break"]["status"], result["break"]["released"]),
                         ("failed", "not_broken", code), result)
        self.assertEqual((self.desktop.down, self.world.presses), (set(), 1))
        self.assertIsNone(self.engine.pending)

    def test_a_seen_fatigue_refuses_a_break_that_would_last_too_long(self):
        for learned in (None, 0.12):
            with self.subTest(learned):
                self.start(True, learned=learned)
                self.refused_without_input(self.propose(), TIRED)

    def test_without_fatigue_or_when_it_is_unknown_ashore_the_bound_is_the_ordinary_one(self):
        for fatigue in (False, None):
            with self.subTest(fatigue):
                self.start(fatigue)
                report = self.propose()["break"]
                self.assertEqual((report["status"], report["fatigue"], report["immersed"]), ("broken", fatigue, False))
                self.start(fatigue, never=True)
                self.assertEqual(self.propose()["break"]["released"], "timeout")
                self.assertLess(self.world.held_total(), 0.9)  # 0,4 s admises, jamais prolongées

    def test_a_fatigue_that_appears_during_the_press_stops_it(self):
        self.start(self.pressed, learned=1.0, never=True)
        self.stopped_by(TIRED, self.propose())
        self.assertLess(self.world.held_total(), 0.9)  # 1,6 s étaient admises

    def test_a_press_that_ends_under_fatigue_does_not_condemn_the_block(self):
        self.start(True, learned=0.0, never=True)  # durée prévue nulle : l'appui va jusqu'à sa borne
        self.stopped_by("timeout", self.propose())
        self.assertEqual(self.times._no_progress, {})

    def test_a_time_measured_under_fatigue_is_not_learned(self):
        self.start(True, learned=0.0, break_after=0.02)
        self.assertEqual(self.propose()["break"]["status"], "broken")
        self.assertEqual(self.times.count(self.key_for()), 1)

    def test_under_water_an_unknown_fatigue_refuses_or_stops(self):
        self.start(None, wet=True)
        self.refused_without_input(self.propose(), UNKNOWN)
        self.start(lambda: None if self.pressed() else False, wet=True, never=True)
        self.stopped_by(UNKNOWN, self.propose())
        self.assertLess(self.world.held_total(), 0.3)

    def test_under_water_the_time_learned_ashore_is_recalculated(self):
        self.start(False, learned=0.2, wet=True)
        self.refused_without_input(self.propose(), TOO_LONG)

    def test_a_time_measured_under_water_is_kept_apart(self):
        self.start(False, wet=True)
        report = self.propose()["break"]
        self.assertEqual((report["status"], report["immersed"]), ("broken", True))
        self.assertEqual((self.times.count(self.key_for()), self.control.wet_breaks.count(self.key_for())), (0, 1))

    def test_the_permission_is_still_required(self):
        self.start(False, with_breaking=False)
        self.refused_without_input(self.propose())

    def test_a_stop_or_a_lost_focus_seen_by_the_icon(self):
        for error in (Stopped("Stopped: arrêt"), FocusLost("focus")):
            with self.subTest(type(error).__name__):
                def look(error=error):
                    raise error
                self.start(look)
                self.refused_without_input(self.propose())
                self.assertIsNone(self.engine.pending)

                def during(error=error):
                    if self.pressed():
                        raise error
                    return False
                self.start(during, learned=1.0, never=True)
                self.assertEqual(self.propose()["status"], "uncertain")
                self.assertEqual((self.desktop.down, self.world.presses), (set(), 1))


if __name__ == "__main__":
    unittest.main()
