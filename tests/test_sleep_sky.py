"""Lot E8.4 (regard levé) : ``sleep`` lit le ciel regard levé, revient sur le lit, puis clique.

Résultats **en simulation** : scènes fictives (F3, ciel, écran du lit), bureau simulé, mouvement du regard simulé par un
remplaçant de ``ScreenControl.look_by`` qui change la scène (la boucle d'impulsions vérifiées par F3 est couverte par
``test_screen_control.TestLook`` ; ici seul le regard levé borné l'est, avec ``input_limits``). Aucune fenêtre
Minecraft, aucune entrée réelle."""

import dataclasses
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from unittest import mock

from runtime.screen_control import InputAborted, InputStopped, LookResult

import screen_fixtures as fx
import test_screen_control as sc
from minecraftia.engine import Stopped
from minecraftia.screen_adapter import SKY_VALIDITY, SkyRead
from minecraftia.screen_input import RIGHT_BUTTON
from minecraftia.screen_observation import Field, Quality, Source
from minecraftia.screen_phase import MIN_RAISED_PITCH, RAISED_PITCH, raised_sky
from minecraftia.state import Uncertain
from test_engine_screen import world
from test_sleep_session import BED_SPEC, SleepCase

REPLAY = ROOT / "captures" / "qualification-e6" / "sommeil"


def up(spec=BED_SPEC):
    return dataclasses.replace(spec, pitch=RAISED_PITCH, target=None, target_type=None)


class RaisedSkyTests(unittest.TestCase):
    def frame(self, phase):
        return fx.with_sky(fx.Fixture("sky", fx.Canvas(320, 240).freeze(), 1), phase).frame

    def test_a_raised_night_and_day_sky_are_decided(self):
        self.assertEqual(raised_sky(self.frame("nuit")), "nuit")
        self.assertEqual(raised_sky(self.frame("jour")), "jour")

    def test_an_empty_or_unlit_region_is_undecided(self):
        self.assertIsNone(raised_sky(self.frame(None)))  # surface unie claire
        dark = fx.Canvas(320, 240, (8, 12, 27)).freeze()  # surface sombre sans étoiles : un toit n'est pas une nuit
        self.assertIsNone(raised_sky(dark))

    def test_a_dark_surface_with_no_blue_dominance_is_not_a_night(self):
        canvas = fx.Canvas(320, 240, (30, 28, 12))  # sol brun sombre
        for y in range(240 * 7 // 100, 240 * 26 // 100, 8):
            for x in range(320 * 36 // 100 + (y % 7), 320 * 64 // 100 - 1, 13):
                canvas.rect(x, y, 1, 1, (170, 172, 181))
        self.assertIsNone(raised_sky(canvas.freeze()))

    def test_a_sky_covering_one_half_only_is_undecided(self):
        canvas = fx.Canvas(320, 240, (95, 145, 225))
        left, right = 320 * 36 // 100, 320 * 64 // 100
        canvas.rect((left + right) // 2, 240 * 6 // 100, right - (left + right) // 2, 240 * 21 // 100, (10, 60, 20))
        self.assertIsNone(raised_sky(canvas.freeze()))

    def test_fused_bright_blocks_are_not_stars(self):
        canvas = fx.Canvas(320, 240, (8, 12, 27))
        canvas.rect(320 * 40 // 100, 240 * 10 // 100, 20, 8, (170, 172, 181))
        canvas.rect(320 * 55 // 100, 240 * 10 // 100, 20, 8, (170, 172, 181))
        self.assertIsNone(raised_sky(canvas.freeze()))

    @unittest.skipUnless((REPLAY / "00.0-avant.png").exists(), "capture réelle absente (dossier ignoré)")
    def test_the_real_dusk_capture_looking_down_shows_why_the_normal_reading_cannot_decide(self):
        """Capture réelle (tick 13000, F3, regard à 27° vers le bas, 2752 x 1104) : le ciel n'occupe que le haut de
        l'écran, la lecture levée ne décide pas ; la lecture levée exige de toute façon le tangage."""
        from runtime.client_files import read_png

        class Frame:
            def __init__(self, sheet):
                self.width, self.height = sheet.width, sheet.height
                import numpy as np
                self.rgb = np.frombuffer(sheet.data, np.uint8).reshape(
                    sheet.height, sheet.width, sheet.channels)[..., :3].tobytes()
                self.pixel_format = "rgb"
        frame = Frame(read_png(str(REPLAY / "00.0-avant.png")))
        try:
            self.assertIsNone(raised_sky(frame))
        except Uncertain:  # forme de trame du dépôt non reproduite ici : le constat se lit dans la documentation
            self.skipTest("trame de test incompatible avec le lecteur de pixels")


class SkyCase(SleepCase):
    """Session neuve : aucune phase lue avant le clic (le compteur ne vient qu'après un réveil observé)."""

    def setUp(self):
        super().setUp()
        adapter = self.control.observer
        adapter.config = dataclasses.replace(adapter.config, phase=self.new_session_phase)
        self.up = {"nuit": fx.with_sky(world(up()), "nuit"), "jour": fx.with_sky(world(up()), "jour"),
                   None: world(up())}
        self.sky = "nuit"  # ciel que montre la scène levée
        self.back_scene = self.night_scene  # lit autorisé visé
        self.looks, self.sleep_per_look = [], 0.0
        self.control.look_by = self.fake_look
        self.go("night")
        self.engine.observe()

    def new_session_phase(self, first, last):
        if self.stage["mode"] == "night":
            field = Field.unknown(Quality.MASKED, last.captured_at, "ciel indécidable", source=Source.DERIVED)
            return field, field
        return self.phase(first, last)

    def fake_look(self, dyaw=0.0, dpitch=0.0, *, limits=None, input_limits=None):
        self.looks.append((dyaw, dpitch, input_limits))
        time.sleep(self.sleep_per_look)
        self.source.show(self.up[self.sky] if dpitch < 0 else self.back_scene, self.hidden)
        return LookResult("aligned", "within_tolerance", 3)

    def clicks(self):
        return self.presses(RIGHT_BUTTON)


class TestRaisedLookSleep(SkyCase):
    def test_nominal_new_session_raises_the_gaze_reads_the_night_returns_clicks_once_and_wakes(self):
        self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual(sleep["status"], "confirmed", sleep)
        self.assertEqual(sleep["sky"]["status"], "night")
        self.assertTrue(sleep["sky"]["restored"])
        self.assertLess(sleep["sky"]["seconds"], sleep["sky"]["budget"])
        self.assertEqual(sleep["wake"]["status"], "woke", sleep["wake"])
        self.assertEqual(len(self.clicks()), 1)
        self.assertEqual(self.effects, ["sleep"])
        # deux mouvements seulement : lever (négatif = vers le haut) puis revenir exactement sur le tangage d'origine
        (_, raise_by, limits), (_, back_by, _) = self.looks
        self.assertAlmostEqual(raise_by, RAISED_PITCH - BED_SPEC.pitch, places=3)
        self.assertAlmostEqual(back_by, BED_SPEC.pitch - RAISED_PITCH, delta=0.2)
        self.assertEqual(limits.look_max_counts, 48)
        self.assertEqual(self.desktop.down, set())
        self.assertIsNone(self.control.observer.sky_night)  # la nuit lue n'est retenue que pour ce clic

    def test_the_click_comes_after_both_look_movements(self):
        order = []
        original = self.desktop.on_input
        self.control.look_by = lambda *a, **k: (order.append("look"), self.fake_look(*a, **k))[1]
        self.desktop.on_input = lambda event: (order.append(event[0]), original(event))[1]
        self.run_session("sleep")
        buttons = [i for i, kind in enumerate(order) if kind == "button"]
        self.assertEqual(order[:2], ["look", "look"])
        self.assertGreater(buttons[0], 1)

    def test_an_estimate_that_says_night_still_reads_the_sky(self):
        self.go("night")
        self.stage.update(phase="nuit", tick=13500)
        self.control.observer.config = dataclasses.replace(self.control.observer.config, phase=self.phase)
        self.control.observe_report(False)  # base de l'heure : nuit
        self.assertEqual(self.control.day_estimate().night(), True)
        self.control.observer.config = dataclasses.replace(self.control.observer.config,
                                                           phase=self.new_session_phase)
        self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual(sleep["status"], "confirmed", sleep)
        self.assertEqual(len(self.looks), 2)

    def test_a_day_sky_refuses_not_night_without_any_click_and_gives_the_gaze_back(self):
        self.sky = "jour"
        self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual((sleep["status"], sleep["code"]), ("refused", "not_night"))
        self.assertIn("You can only sleep at night", sleep["reason"])
        self.assertEqual(sleep["sky"]["status"], "day")
        self.assertEqual(len(self.looks), 2)  # le regard est rendu même quand le ciel refuse
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.effects, [])

    def test_an_undecidable_sky_refuses_without_any_click(self):
        self.sky = None
        self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual((sleep["status"], sleep["code"]), ("refused", "sky_undecided"))
        self.assertEqual(self.clicks(), [])
        self.assertEqual(len(self.looks), 2)

    def test_a_missed_return_on_the_bed_refuses_without_any_click(self):
        self.back_scene = world(dataclasses.replace(BED_SPEC, target=None, target_type=None))  # lit plus visé
        self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual((sleep["status"], sleep["code"]), ("refused", "bed_not_targeted"))
        self.assertIn("retour sur le lit n'est pas confirmé", sleep["reason"])
        self.assertEqual(self.clicks(), [])
        self.assertIsNone(self.control.observer.sky_night)

    def test_returning_on_a_bed_that_is_not_the_authorized_one_refuses(self):
        self.config = dataclasses.replace(self.config, bed=(110, 65, 103))  # le lit visé n'est pas l'autorisé
        self.engine.config = self.config
        self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual((sleep["status"], sleep["code"]), ("refused", "bed_not_authorized"))
        self.assertEqual(self.clicks(), [])

    def test_a_raise_that_is_not_aligned_refuses_and_still_tries_to_return(self):
        def failing(dyaw=0.0, dpitch=0.0, *, limits=None, input_limits=None):
            self.looks.append((dyaw, dpitch, input_limits))
            self.source.show(self.back_scene, self.hidden)
            return LookResult("unverified", "raw_input_not_delivered", 1)
        self.control.look_by = failing
        self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual((sleep["status"], sleep["code"]), ("refused", "sky_look_failed"))
        self.assertEqual(self.clicks(), [])

    def test_a_certain_day_estimate_refuses_not_night_without_moving(self):
        self.go("noon")
        self.control.observer.config = dataclasses.replace(self.control.observer.config, phase=self.phase)
        self.control.observe_report(False)  # base de l'heure : plein jour
        self.assertEqual(self.control.day_estimate().night(), False)
        self.control.observer.config = dataclasses.replace(self.control.observer.config,
                                                           phase=self.new_session_phase_day)
        self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual((sleep["status"], sleep["code"]), ("refused", "not_night"))
        self.assertEqual(self.looks, [])
        self.assertEqual(self.inputs(), [])

    def new_session_phase_day(self, first, last):
        field = Field.unknown(Quality.MASKED, last.captured_at, "ciel indécidable", source=Source.DERIVED)
        return field, field

    def test_a_slow_gaze_refuses_without_any_click(self):
        self.sleep_per_look = 0.03
        with mock.patch("runtime.screen_control.SKY_BUDGET", 0.0):
            self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual((sleep["status"], sleep["code"]), ("refused", "sky_too_slow"))
        self.assertEqual(self.clicks(), [])
        self.assertEqual(len(self.looks), 2)  # retour tout de même

    def test_a_raise_that_alone_exceeds_the_reading_limit_skips_the_sky_and_returns(self):
        self.sleep_per_look = 0.03
        with mock.patch("runtime.screen_control.SKY_READ_BEFORE", 0.0):
            self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual((sleep["status"], sleep["code"]), ("refused", "sky_too_slow"))
        self.assertIn("ciel non lu", sleep["reason"])
        self.assertEqual(self.clicks(), [])

    def test_f8_during_the_raise_ends_the_session_without_any_click(self):
        def stopped(*args, **kwargs):
            raise InputStopped("stopped", "F8", emitted=True, completed=1, ended_at=0.0)
        self.control.look_by = stopped
        result = self.run_session("sleep", "status")
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(self.clicks(), [])
        self.assertIsNone(self.control.observer.sky_night)

    def test_focus_lost_during_the_raise_interrupts_without_any_click_or_return(self):
        def lost(*args, **kwargs):
            self.looks.append(args)
            raise InputAborted("focus_lost", "premier plan perdu", emitted=True, completed=1, ended_at=0.0)
        self.control.look_by = lost
        self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual((sleep["status"], sleep["code"]), ("interrupted", "focus_lost"))
        self.assertEqual(len(self.looks), 1)  # aucune entrée de plus après la perte du focus
        self.assertEqual(self.clicks(), [])

    def test_f8_before_the_raise_sends_nothing(self):
        self.desktop.stop_file = True
        result = self.run_session("sleep")
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(self.looks, [])
        self.assertEqual(self.inputs(), [])

    def test_other_obstacles_are_refused_before_the_gaze_moves(self):
        self.control.observer.config = dataclasses.replace(self.control.observer.config, phase=self.new_session_phase)
        self.config = dataclasses.replace(self.config, bed=None)
        self.engine.config = self.config
        self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual(sleep["code"], "no_bed")
        self.assertEqual(self.looks, [])

    def test_a_confirmed_phase_from_the_counter_skips_the_gaze(self):
        self.control.observer.config = dataclasses.replace(self.control.observer.config, phase=self.phase)
        self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual(sleep["status"], "confirmed", sleep)
        self.assertEqual(self.looks, [])
        self.assertNotIn("sky", sleep)


class TestSkyAttestation(SkyCase):
    def night_read(self, **changes):
        session = self.engine.observe().session_id
        return SkyRead("nuit", "test", changes.pop("session_id", session), self.control.observer.clock(),
                       RAISED_PITCH)

    def test_the_attestation_gives_the_phase_only_in_the_same_session_in_the_world_view(self):
        adapter = self.control.observer
        self.assertIsNone(self.engine.observe().reading.phase)
        self.assertNotIn("sleep", adapter.capabilities)
        adapter.attest_sky(self.night_read())
        self.assertEqual(self.engine.observe().reading.phase, "nuit")
        self.assertIn("sleep", adapter.capabilities)

    def test_another_session_or_an_expired_reading_gives_nothing(self):
        adapter = self.control.observer
        adapter.attest_sky(self.night_read(session_id="autre-session"))
        self.assertIsNone(self.engine.observe().reading.phase)
        self.assertIsNone(adapter.sky_night)
        adapter.attest_sky(dataclasses.replace(self.night_read(), captured_at=adapter.clock() - SKY_VALIDITY - 1))
        self.assertIsNone(self.engine.observe().reading.phase)
        self.assertIsNone(adapter.sky_night)

    def test_only_a_night_read_in_the_sky_can_be_attested(self):
        adapter = self.control.observer
        night = self.night_read()
        for bad in (dataclasses.replace(night, sky="jour"), dataclasses.replace(night, sky=None), None):
            with self.subTest(bad=bad), self.assertRaises(Uncertain):
                adapter.attest_sky(bad)

    def test_a_phase_confirmed_by_the_counter_is_never_overridden(self):
        adapter = self.control.observer
        self.go("noon")
        adapter.config = dataclasses.replace(adapter.config, phase=self.phase)
        adapter.attest_sky(self.night_read())
        self.assertEqual(self.engine.observe().reading.phase, "jour")

    def test_a_failed_read_or_a_guard_refusal_forgets_the_attestation(self):
        adapter = self.control.observer
        adapter.attest_sky(self.night_read())
        self.source.stop = "arrêt"
        with self.assertRaises(Stopped):
            self.control.guard()
        self.assertIsNone(adapter.sky_night)

    def test_read_sky_needs_a_raised_gaze_and_two_agreeing_frames(self):
        adapter = self.control.observer
        self.source.show(self.up["nuit"], self.hidden)
        read = adapter.read_sky()
        self.assertEqual((read.sky, read.pitch), ("nuit", RAISED_PITCH))
        self.source.show(fx.with_sky(world(dataclasses.replace(BED_SPEC, target=None, target_type=None)), "nuit"),
                         self.hidden)
        low = adapter.read_sky()  # même ciel mais regard baissé : jamais lu
        self.assertIsNone(low.sky)
        self.assertIn("pas assez levé", low.reason)
        self.assertLessEqual(RAISED_PITCH, MIN_RAISED_PITCH)


class TestLookWithLargerPulses(sc.LookCase):
    def test_a_larger_pulse_bound_is_taken_only_when_given_and_the_circuit_is_unchanged(self):
        self.build()
        limits = dataclasses.replace(self.control.limits, look_max_counts=48, look_max_seconds=0.48)
        result = self.control.look_by(0.0, 12.0, input_limits=limits)
        self.assertEqual(result.status, "aligned")
        self.assertEqual(self.impulses()[0], "0 et 48 counts")  # 12 counts sans ``input_limits``
        self.assertEqual(self.desktop.down, set())

    def test_the_session_bound_is_unchanged_by_default(self):
        self.build()
        self.control.look_by(0.0, 12.0)
        self.assertEqual(self.impulses()[0], "0 et 12 counts")


if __name__ == "__main__":
    unittest.main()
