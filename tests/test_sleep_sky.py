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

from runtime.screen_control import InputAborted, InputStopped, LookResult, _sleep_command

import screen_fixtures as fx
import test_screen_control as sc
from minecraftia.engine import Stopped
from minecraftia.screen_adapter import SKY_VALIDITY, SkyRead
from minecraftia.screen_contracts import CursorState
from minecraftia.screen_input import RIGHT_BUTTON
from minecraftia.screen_observation import Field, Interface, Quality, Source
from minecraftia.screen_phase import MIN_RAISED_PITCH, RAISED_PITCH, raised_sky
from minecraftia.state import Uncertain
from test_engine_screen import world
from test_sleep_session import BED_SPEC, SleepCase

REPLAY = ROOT / "captures" / "qualification-e6" / "sommeil"


def up(spec=BED_SPEC):
    return dataclasses.replace(spec, pitch=RAISED_PITCH, target=None, target_type=None)


SKY_REPLAY = ROOT / "captures" / "qualification-e6" / "ciel"


def sky_canvas(color, *, stars=(), clouds=(), size=(640, 480), text=False):
    """Scène fictive fidèle aux mesures du ciel levé à -15° (2752 x 1104, F3 affiché) : fond uni, étoiles isolées,
    nuages sombres, texte gris de F3 en bandes semi-transparentes (gauche ~41 %, droite dès ~60 %)."""
    width, height = size
    canvas = fx.Canvas(width, height, color)
    for x, y, shade in stars:
        canvas.rect(width * 42 // 100 + x, height * 6 // 100 + y, 1, 1, shade)
    for x, y, w, h, shade in clouds:
        canvas.rect(width * 42 // 100 + x, height * 6 // 100 + y, w, h, shade)
    if text:
        for row in range(2):
            top = height * (6 + 9 * row) // 100
            canvas.rect(0, top, width * 41 // 100, 14, (40, 40, 44))
            canvas.rect(width * 60 // 100, top, width * 40 // 100, 14, (40, 40, 44))
            canvas.text(4, top + 1, "Chunks W: 961", 1, (221, 221, 221))
            canvas.text(width * 61 // 100, top + 1, "Display: 2752x1104", 1, (221, 221, 221))
    return canvas


def star_field(count=60, shade=(60, 60, 65)):
    return [(11 + (index * 37) % 90, 5 + (index * 53) % 90, shade) for index in range(count)]


class RaisedSkyTests(unittest.TestCase):
    """Mesures relevées sur les captures réelles : jour 1000 (126, 171, 255), crépuscule 13000 (42, 57, 85), minuit
    18000 (1, 1, 2) avec étoiles jusqu'à ~65 et nuages gris sombres jusqu'à ~16, sol de nuit (24, 31, 23)."""

    def test_midnight_with_stars_dark_clouds_and_f3_text_is_a_night(self):
        clouds = [(10, 8, 40, 12, (16, 16, 18)), (60, 40, 30, 10, (14, 14, 16))]
        canvas = sky_canvas((1, 1, 2), stars=star_field(), clouds=clouds, text=True)
        self.assertEqual(raised_sky(canvas.freeze()), "nuit")

    def test_the_dusk_of_tick_13000_is_a_night_by_its_sky_hue_even_without_stars(self):
        self.assertEqual(raised_sky(sky_canvas((42, 57, 85), text=True).freeze()), "nuit")
        self.assertEqual(raised_sky(sky_canvas((42, 57, 85), stars=star_field(10, (110, 118, 140))).freeze()), "nuit")

    def test_the_midday_sky_is_a_day(self):
        self.assertEqual(raised_sky(sky_canvas((126, 171, 255), text=True).freeze()), "jour")

    def test_the_lighter_dusk_before_the_threshold_stays_undecided(self):
        # ~ 55 % du ciel de jour (tick ~12 600) : au-dessus de ``NIGHT_LEVEL``, sous le seuil du jour
        self.assertIsNone(raised_sky(sky_canvas((69, 94, 140)).freeze()))

    def test_a_black_surface_without_stars_is_not_a_night(self):
        self.assertIsNone(raised_sky(sky_canvas((1, 1, 2), text=True).freeze()))  # toit ou grotte
        self.assertIsNone(raised_sky(sky_canvas((0, 0, 0), stars=star_field(1)).freeze()))  # un point ne suffit pas

    def test_an_overcast_neutral_dark_or_day_sky_is_not_a_night(self):
        for color in ((42, 44, 46), (80, 82, 84), (30, 30, 30), (110, 112, 115)):
            with self.subTest(color=color):
                self.assertIsNone(raised_sky(sky_canvas(color, stars=star_field()).freeze()))

    def test_the_night_ground_seen_from_above_is_never_a_night(self):
        self.assertIsNone(raised_sky(sky_canvas((24, 31, 23), stars=star_field()).freeze()))

    def test_a_sky_covering_one_half_only_is_undecided(self):
        canvas = sky_canvas((126, 171, 255))
        left, right = 640 * 42 // 100, 640 * 58 // 100
        canvas.rect((left + right) // 2, 480 * 6 // 100, right - (left + right) // 2, 480 * 21 // 100, (10, 60, 20))
        self.assertIsNone(raised_sky(canvas.freeze()))
        night = sky_canvas((1, 1, 2), stars=star_field())
        night.rect((left + right) // 2, 480 * 6 // 100, right - (left + right) // 2, 480 * 21 // 100, (24, 31, 23))
        self.assertIsNone(raised_sky(night.freeze()))

    def test_a_bright_block_in_the_night_sky_is_not_a_night(self):
        canvas = sky_canvas((1, 1, 2), stars=star_field())
        canvas.rect(640 * 44 // 100, 480 * 10 // 100, 60, 60, (150, 150, 150))
        self.assertIsNone(raised_sky(canvas.freeze()))

    def test_the_synthetic_fixture_skies_of_the_session_tests_are_still_decided(self):
        fixture = fx.Fixture("sky", fx.Canvas(320, 240).freeze(), 1)
        self.assertEqual(raised_sky(fx.with_sky(fixture, "nuit").frame), "nuit")
        self.assertEqual(raised_sky(fx.with_sky(fixture, "jour").frame), "jour")
        self.assertIsNone(raised_sky(fx.with_sky(fixture, None).frame))

    @staticmethod
    def real(name, folder=SKY_REPLAY):
        import numpy as np
        from runtime.client_files import read_png
        sheet = read_png(str(folder / f"{name}.png"))
        rgb = np.frombuffer(sheet.data, np.uint8).reshape(sheet.height, sheet.width, sheet.channels)[..., :3]
        return fx.FakeFrame(sheet.width, sheet.height, rgb.tobytes())

    @unittest.skipUnless((SKY_REPLAY / "nuit18000-leve.png").exists(), "captures réelles absentes (dossier ignoré)")
    def test_real_raised_captures_midnight_is_night_dusk_is_night_and_day_is_day(self):
        self.assertEqual(raised_sky(self.real("nuit18000-leve")), "nuit")
        self.assertEqual(raised_sky(self.real("nuit13000-leve")), "nuit")
        self.assertEqual(raised_sky(self.real("jour1000-leve")), "jour")

    @unittest.skipUnless((SKY_REPLAY / "nuit18000-lit.png").exists(), "captures réelles absentes (dossier ignoré)")
    def test_real_captures_looking_down_at_the_bed_are_never_decided(self):
        for name in ("nuit18000-lit", "nuit13000-lit"):
            if (SKY_REPLAY / f"{name}.png").exists():
                with self.subTest(name=name):
                    self.assertIsNone(raised_sky(self.real(name)))
        if (REPLAY / "00.0-avant.png").exists():
            self.assertIsNone(raised_sky(self.real("00.0-avant", REPLAY)))


class SkyCase(SleepCase):
    """Session neuve : aucune phase lue avant le clic (le compteur ne vient qu'après un réveil observé)."""

    def setUp(self):
        super().setUp()
        adapter = self.control.observer
        adapter.config = dataclasses.replace(adapter.config, phase=self.new_session_phase)
        adapter.day_clock.reset("session neuve : aucun réveil observé")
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
        (_, raise_by, bound), (_, back_by, _) = self.looks
        self.assertAlmostEqual(raise_by, RAISED_PITCH - BED_SPEC.pitch, places=3)
        self.assertAlmostEqual(back_by, BED_SPEC.pitch - RAISED_PITCH, delta=0.2)
        self.assertIsNone(bound)  # aucune borne d'entrée particulière : un mouvement continu, mêmes bornes de session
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

    def set_clock(self, low, high, *, age=0.0):
        """Base de l'heure posée à la main : intervalle de ticks ``[low, high]`` lu ``age`` s plus tôt."""
        clock = self.control.observer.day_clock
        clock._low, clock._high, clock._state = float(low), float(high), "running"
        clock._at = self.control.observer.clock() - age
        clock._reason = "test"

    def test_a_known_night_with_its_margin_is_trusted_without_any_gaze_or_sky(self):
        self.set_clock(13300, 13400)
        self.assertIs(self.control.day_estimate().night(), True)
        self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual(sleep["status"], "confirmed", sleep)
        self.assertEqual(self.looks, [])  # aucun mouvement de regard
        self.assertNotIn("sky", sleep)
        self.assertEqual((sleep["clock"]["night"], sleep["clock"]["source"]), (True, "day_clock"))
        self.assertEqual(len(self.clicks()), 1)
        self.assertEqual(self.effects, ["sleep"])
        self.assertEqual(sleep["wake"]["status"], "woke", sleep["wake"])
        self.assertIsNone(self.control.observer.sky_night)

    def test_a_known_night_still_keeps_every_other_refusal(self):
        self.set_clock(13300, 13400)
        self.back_scene = world(dataclasses.replace(BED_SPEC, target=None, target_type=None))
        self.source.show(self.back_scene, self.hidden)
        self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual((sleep["status"], sleep["code"]), ("refused", "bed_not_targeted"))
        self.assertEqual((self.looks, self.clicks()), ([], []))
        self.assertIsNone(self.control.observer.sky_night)

    def test_the_last_night_ticks_and_the_threshold_use_the_latest_clear_bounds(self):
        for low, high, trusted in ((12542, 12560, True), (12400, 12560, False), (23400, 23459, True),
                                   (23400, 23470, False)):
            with self.subTest(low=low, high=high):
                self.set_clock(low, high)
                self.assertIs(self.control.day_estimate().night(), True if trusted else None)

    def test_an_interval_straddling_the_start_or_the_end_of_the_night_reads_the_sky(self):
        """Choix : regard levé (et non refus ``not_night`` ou attente) : l'heure ne tranche pas, le ciel est la seule
        preuve indépendante, et il refuse lui-même (indécidable ou jour) sans clic ; refuser d'emblée empêcherait de
        dormir dans toute la zone d'ambiguïté (± quelques secondes à plusieurs minutes de jeu selon la dérive)."""
        for low, high in ((12400, 12700), (23300, 23600)):
            with self.subTest(low=low, high=high):
                self.looks.clear()
                self.effects.clear()
                self.set_clock(low, high)
                self.assertIsNone(self.control.day_estimate().night())
                self.run_session("sleep")
                self.assertEqual(len(self.looks), 2)
                self.assertEqual(self.results()[-1]["sky"]["status"], "night")
                self.setUp()

    def test_a_stale_known_time_reads_the_sky(self):
        self.set_clock(23000, 23050, age=100.0)  # 100 s sans lecture : intervalle élargi de 2000 ticks
        self.assertIsNone(self.control.day_estimate().night())
        self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual(len(self.looks), 2)
        self.assertEqual(sleep["status"], "confirmed", sleep)
        self.assertNotIn("clock", sleep)

    def test_a_restored_time_from_the_world_memory_never_decides_the_sleep(self):
        for low, high in ((13300, 13400), (3000, 3050)):  # nuit « établie » ou jour « certain » : sans effet
            with self.subTest(low=low):
                self.set_clock(low, high)
                self.control.observer.day_clock._origin = "restored"
                self.assertIsNotNone(self.control.day_estimate().night())
                self.run_session("sleep")
                (sleep,) = self.results()
                self.assertEqual(len(self.looks), 2)  # le ciel levé est lu comme pour une session neuve
                self.assertNotIn("clock", sleep)
                self.assertNotEqual(sleep.get("code"), "not_night")
                self.setUp()

    def test_an_abandoned_base_reads_the_sky(self):
        self.control.observer.day_clock.reset("test : base abandonnée")
        self.assertFalse(self.control.day_estimate().known)
        self.run_session("sleep")
        self.assertEqual(len(self.looks), 2)

    def test_a_known_night_clock_attestation_expires_like_a_sky_reading(self):
        self.set_clock(13300, 13400)
        adapter = self.control.observer
        adapter.attest_night(self.engine.observe().session_id, "test")
        self.assertEqual(self.engine.observe().reading.phase, "nuit")
        adapter.sky_night = dataclasses.replace(adapter.sky_night, captured_at=adapter.clock() - SKY_VALIDITY - 1)
        self.assertIsNone(self.engine.observe().reading.phase)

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


class TestBedProofWithUnreadableF3(SkyCase):
    """Essai en jeu du 2026-12-16 : sur l'écran du lit, la ligne F3 du bloc visé est illisible (``unreadable`` sur
    ``target_block`` et ``target_type``) ; l'historique du chat peut aussi recouvrir position, angles et dimension
    (``masked``). La lecture réelle de la scène est remplacée par ce que le lecteur a rendu en jeu ; tout le reste
    (clic, preuve du moteur, attente du réveil, base de l'heure, ``reconcile``) suit le chemin réel de la session."""

    chat = False

    def setUp(self):
        super().setUp()
        adapter = self.control.observer
        real_read = adapter._read

        def read(*args, **kwargs):
            result = real_read(*args, **kwargs)
            observation = result.observation
            if observation.interface.value is not Interface.BED:
                return result
            world = observation.world
            at = world.target_block.captured_at
            hidden = {"target_block": Field.unknown(Quality.UNREADABLE, at, "cible absente ou masquée par l'interface"),
                      "target_type": Field.unknown(Quality.UNREADABLE, at, "cible absente ou masquée par l'interface")}
            if self.chat:
                hidden.update({name: Field.unknown(Quality.MASKED, at, "recouvert par le chat")
                               for name in ("position", "yaw", "pitch", "dimension")})
            observation = dataclasses.replace(observation, world=dataclasses.replace(world, **hidden))
            return dataclasses.replace(result, observation=observation)
        adapter._read = read
        self.sleep_run = lambda: _sleep_command(self.control, self.engine, self.config, self.desktop, [])

    def test_the_bed_screen_proves_the_sleep_and_the_wake_follows_to_a_known_time(self):
        sleep = self.sleep_run()
        self.assertEqual(sleep["status"], "confirmed", sleep)
        self.assertEqual(sleep["observation"]["reading"]["screen"], "lit")
        self.assertIsNone(sleep["observation"]["reading"]["target"])  # bloc visé inconnu au lit, jamais inventé
        self.assertEqual(sleep["wake"]["status"], "woke", sleep["wake"])
        self.assertEqual(len(self.clicks()), 1)  # jamais de renvoi
        self.assertIsNone(self.engine.pending)
        self.assertTrue(self.control.day_estimate().known)  # la base de l'heure est posée par le réveil suivi

    def test_the_same_proof_holds_when_the_chat_hides_position_angles_and_dimension(self):
        self.chat = True
        sleep = self.sleep_run()
        self.assertEqual(sleep["status"], "confirmed", sleep)
        self.assertIsNone(sleep["observation"]["reading"]["position"])
        self.assertEqual(sleep["wake"]["status"], "woke", sleep["wake"])
        self.assertEqual(len(self.clicks()), 1)

    def test_a_second_sleep_then_trusts_the_known_time_without_any_gaze(self):
        first = self.sleep_run()
        self.assertEqual(first["wake"]["status"], "woke")
        self.assertEqual(len(self.looks), 2)
        self.set_clock_after_wake(13300, 13400)
        self.go("night")
        self.engine.observe()
        second = self.sleep_run()
        self.assertEqual(second["status"], "confirmed", second)
        self.assertEqual(second["clock"]["source"], "day_clock")
        self.assertEqual(len(self.looks), 2)  # aucun regard de plus
        self.assertEqual(len(self.clicks()), 2)

    def set_clock_after_wake(self, low, high):
        clock = self.control.observer.day_clock
        self.assertTrue(clock.based)  # base posée par le réveil, avant la dérive simulée
        clock._low, clock._high, clock._state = float(low), float(high), "running"
        clock._at = self.control.observer.clock()

    def test_the_other_actions_keep_their_strict_validation_on_an_unreadable_target(self):
        """Le champ ``target_block`` illisible refuse toujours l'observation en vue de jeu (``open``)."""
        from minecraftia.screen_observation import ScreenUncertain
        read = self.control.observe_report(False)
        world = dataclasses.replace(
            read.observation.world, target_block=Field.unknown(Quality.UNREADABLE, read.observation.captured_at, "x"))
        with self.assertRaises(ScreenUncertain):
            dataclasses.replace(read.observation, world=world).to_engine(now=self.control.observer.clock())

    def test_reconcile_concludes_a_sleep_without_proof_once_the_wake_is_followed(self):
        self.desktop.on_input = lambda event: None  # le clic n'a produit aucune preuve (écran du lit non vu)
        self.set_clock_after_wake_free()
        sleep = self.sleep_run()
        self.assertEqual((sleep["status"], sleep["code"]), ("uncertain", "effect_unverified"))
        self.assertIsNotNone(self.engine.pending)
        self.go("day")  # le réveil est ensuite vu en vue de jeu : jour, compteur dérivé près de zéro
        self.assertEqual(self.engine.reconcile()["status"], "confirmed")
        self.assertIsNone(self.engine.pending)
        self.assertEqual(len(self.clicks()), 1)  # reconcile relit, ne renvoie rien

    def set_clock_after_wake_free(self):
        self.control.observer.day_clock.reset("session neuve")


class TestBedScreenAtTheRealSessionLimits(SkyCase):
    """Essai en jeu du 2026-12-16 (journal de session) : la preuve du coucher était refusée par ``check_state``
    (« Position, angles, dimension, phase ou immobilité hors des limites configurées »). Configuration équivalente à
    ``config-sommeil.json`` (copie fictive : zone et lit du monde de qualification) et valeurs relevées au lit sur les
    captures réelles (``sommeil/00.5.png``) : joueur à (-5.5, -59.4375, 11.5), « Facing south (0.0 / 0.0) » imposé par
    jeu (la vue de jeu visait le lit à 27,1° vers le bas), F3 lisible mais bloc visé absent. À l'entrée au lit le jeu
    déplace le joueur et pivote sa vue : deux trames de la première rafale de preuve peuvent différer (immobilité
    fausse) ; la cause exacte du refus réel n'a pas été relevée (les lectures ne sont pas journalisées) : l'immobilité
    est la seule contrainte de ``check_state`` que ces valeurs peuvent violer, les autres sont vérifiées ici."""

    def setUp(self):
        super().setUp()
        from minecraftia.engine import Engine
        from minecraftia.state import Zone
        zone = Zone(origin=(-4.5, -60.0, 9.5), low=(-12, -64, 2), high=(3, -56, 18), radius=10, travel=2)
        self.config = dataclasses.replace(self.config, zone=zone, bed=(-5, -60, 11))
        self.engine = Engine(self.config, self.control)
        aiming = dataclasses.replace(BED_SPEC, position=(-4.5, -60.0, 9.5), yaw=0.0, pitch=27.1, target=(-5, -60, 11))
        self.night_scene = fx.with_sky(world(aiming), "nuit")
        self.back_scene = self.night_scene
        raised = world(up(aiming))
        self.up = {"nuit": fx.with_sky(raised, "nuit"), "jour": fx.with_sky(raised, "jour"), None: raised}
        lying = dataclasses.replace(aiming, position=(-5.5, -59.4375, 11.5), yaw=0.0, pitch=0.0, target=None,
                                    target_type=None, target_props=())
        turning = dataclasses.replace(lying, position=(-5.2, -59.7, 11.2), yaw=12.0, pitch=15.0)
        self.bed_scene = fx.menu_scene(fx.bed_frame(), lying)
        self.turning_scene = fx.menu_scene(fx.bed_frame(), turning)
        self.go("night")
        self.engine.observe()
        self.bed_proof_grabs = 0

    def on_grab(self, source):
        if self.stage["mode"] == "bed":
            self.bed_grabs += 1
            if self.bed_grabs <= 1:  # première trame de la première rafale : vue encore en rotation
                source.show(self.turning_scene, CursorState(True, (640, 360)))
            elif self.bed_grabs == 2:
                source.show(self.bed_scene, CursorState(True, (640, 360)))
            if self.bed_grabs > self.bed_reads * 2 + 6:
                self.go("day")

    def test_the_bed_screen_proves_the_sleep_even_when_the_view_is_still_turning_into_the_bed(self):
        sleep = _sleep_command(self.control, self.engine, self.config, self.desktop, [])
        self.assertEqual(sleep["status"], "confirmed", sleep)
        self.assertEqual(sleep["observation"]["reading"]["screen"], "lit")
        self.assertEqual(sleep["wake"]["status"], "woke", sleep["wake"])
        self.assertEqual(len(self.clicks()), 1)
        self.assertTrue(self.control.day_estimate().known)
        self.assertIsNone(self.engine.pending)

    def test_the_other_limits_still_refuse_at_the_bed_screen_and_name_the_failed_check(self):
        from minecraftia.navigation import check_state
        from minecraftia.state import Reading
        reading = Reading((-5.5, -59.4375, 11.5), 0.0, 0.0, "minecraft:overworld", "nuit", "lit", False, None, None)
        check_state(self.config, reading)  # le lit : immobilité sans objet
        for changes, name in (({"position": (40.0, -59.4, 11.5)}, "position"),
                              ({"dimension": "minecraft:the_nether"}, "dimension"), ({"yaw": 400.0}, "angles")):
            with self.subTest(name=name), self.assertRaises(Uncertain) as caught:
                check_state(self.config, dataclasses.replace(reading, **changes))
            self.assertIn(name, str(caught.exception))
        with self.assertRaises(Uncertain) as caught:  # en vue de jeu l'immobilité reste exigée
            check_state(self.config, dataclasses.replace(reading, screen="jeu"))
        self.assertIn("immobilité", str(caught.exception))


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


class TestRaisedLookInOneMovement(sc.LookCase):
    """Le regard levé de ``sleep`` et son retour par le vrai ``look_by`` (simulation) : un mouvement continu chacun."""

    def build(self, **options):
        control = super().build(**options)
        control.aim = sc.measured_calibration()
        self.reads = 0
        original = control._read_for_maintenance

        def counted(*args, **kwargs):
            self.reads += 1
            return original(*args, **kwargs)
        control._read_for_maintenance = counted
        return control

    def test_raise_and_return_are_one_movement_and_one_proof_read_each(self):
        self.build()
        started = self.clock()
        raised = self.control.look_by(0.0, RAISED_PITCH - sc.LOOK_SPEC.pitch)
        self.assertEqual((raised.status, raised.impulses), ("aligned", 1))
        self.assertAlmostEqual(self.camera.pitch, RAISED_PITCH, delta=0.5)
        back = self.control.look_by(0.0, sc.LOOK_SPEC.pitch - self.camera.pitch)
        self.assertEqual((back.status, back.impulses), ("aligned", 1))
        self.assertAlmostEqual(self.camera.pitch, sc.LOOK_SPEC.pitch, delta=0.5)
        self.assertEqual(self.reads, 3)  # lecture initiale, preuve (départ du second regard), preuve
        self.assertEqual(len(self.impulses()), 2)
        self.assertEqual(self.desktop.down, set())
        print(f"\n[mesure] regard leve de sleep aller-retour : {self.reads} lectures F3, "
              f"{self.clock() - started:.2f} s simulees (hors lecture du ciel)")

    def test_the_session_bounds_apply_and_a_larger_step_is_taken_only_when_given(self):
        from minecraftia.screen_input import InputLimits
        self.build()
        self.control.look_by(0.0, 12.0)
        self.assertEqual(self.impulses()[0], "0 et 89 counts")
        self.assertEqual(len(self.moves()), 1)  # entrée brute : sous-pas de 96 counts au plus
        self.build()
        self.control.look_by(0.0, 12.0, input_limits=InputLimits())
        self.assertEqual(len(self.moves()), 4)  # bornes de la session : 24 counts au plus
        self.build()
        self.control.look_by(0.0, 12.0, input_limits=InputLimits(move_step_counts=48))
        self.assertEqual(len(self.moves()), 2)
        self.assertEqual(self.desktop.down, set())


if __name__ == "__main__":
    unittest.main()


REPLAY3 = ROOT / "captures" / "qualification-e6" / "sommeil-3"
SESSION_CONFIG = ROOT / "captures" / "qualification-e6" / "config-sommeil.json"


@unittest.skipUnless(REPLAY3.is_dir() and (REPLAY3 / "12.2.png").is_file() and SESSION_CONFIG.is_file(),
                     "captures réelles de sommeil à l'horizontale ou configuration locale absentes (ignorées par Git)")
class RealHorizontalWakeReplayTests(unittest.TestCase):
    """Rejeu passif, par le lecteur complet (``ScreenObserver``, police et profil de l'instance lus en lecture seule
    comme la session), d'un sommeil réel capturé à l'horizontale (vue 0/0, F3, toast de tutoriel à droite) : vue de jeu
    avant le clic, **une trame prise entre la rafale et le lit** (garde du clic), écran du lit 4 à 5 s, retour en vue
    de jeu. Aucune entrée, aucun Minecraft. Le curseur système (visible au lit, absent des trames) est supposé."""

    GUARD_FRAME_AT = 0.3  # s après la rafale de jeu : seconde de la trame de garde, avant le premier écran du lit

    @classmethod
    def setUpClass(cls):
        from dataclasses import dataclass

        import numpy as np
        from runtime.client_files import read_png
        from runtime.screen_observer import build_screen_observer

        from minecraftia.screen_contracts import CapturedFrame, WindowIdentity
        from minecraftia.state import load_screen_config

        @dataclass(frozen=True)
        class Frame:
            width: int
            height: int
            rgb: bytes

        names = sorted(path.stem for path in REPLAY3.glob("*.png") if path.stem[0].isdigit())
        frames = {}
        for name in names:
            sheet = read_png(str(REPLAY3 / f"{name}.png"))
            pixels = np.frombuffer(sheet.data, np.uint8).reshape(sheet.height, sheet.width, sheet.channels)[..., :3]
            frames[name] = Frame(sheet.width, sheet.height, pixels.tobytes())
        cls.names, cls.frames = names, frames
        base = 10.0  # les dates commencent après 0 (barrière de stabilisation)

        class Source:
            def __init__(self):
                self.calls, self.at, self.queue = 0, 0.0, list(names[1:])

            def guard(self):
                pass

            def grab(self, *, not_before=0.0):
                self.calls += 1
                if self.calls <= 3:  # rafale de jeu avant le clic (2 trames) puis trame de garde
                    name, at = names[0], base + (0.1, 0.11, GUARD_AT)[self.calls - 1]
                    cursor = CursorState(False, None)
                else:
                    name = self.queue.pop(0) if self.queue else names[-1]
                    at = base + float(name[:4])
                    cursor = CursorState(True, (1376, 552)) if float(name[:4]) <= 5.0 else CursorState(False, None)
                self.at = at
                frame = frames[name]
                window = WindowIdentity(1, 1, "Minecraft", (0, 0, frame.width, frame.height), 96, True, False)
                return CapturedFrame(self.calls, frame, window, cursor, at, 1e9 + at)

        GUARD_AT = cls.GUARD_FRAME_AT + 0.0
        try:
            screen = load_screen_config(str(SESSION_CONFIG))
            cls.source = Source()
            cls.observer = build_screen_observer(
                source=cls.source, screen=screen.screen if hasattr(screen, "screen") else screen,
                clock=lambda: cls.source.at, sleep=lambda _s: None, burst_gap=0.0, resolution=(2752, 1104))
        except (Uncertain, OSError, ValueError, KeyError) as error:
            raise unittest.SkipTest(f"instance ou police locale illisible : {type(error).__name__}") from error

    def replay(self):
        reads = []
        self.observer.observe_report(False)  # rafale de jeu avant le clic
        self.source.grab()  # trame prise entre cette rafale et l'écran du lit (garde d'entrée du clic)
        while self.source.queue:
            try:
                reads.append(self.observer.observe_report(False))
            except Uncertain:
                reads.append(None)
        return reads

    def test_the_real_horizontal_wake_is_recognised_with_the_known_time(self):
        reads = self.replay()
        observed = [read for read in reads if read is not None]
        interfaces = [read.observation.interface.value for read in observed]
        self.assertIn(Interface.BED, interfaces)
        self.assertEqual(interfaces[-1], Interface.WORLD)
        woke = [read.observation for read in observed
                if read.observation.interface.value is Interface.WORLD
                and read.observation.confirmed_phase() == "jour" and read.observation.world.day_tick.ok]
        self.assertTrue(woke, "aucun réveil reconnu par await_wake")
        self.assertLess(woke[0].world.day_tick.value, 100)  # ancré à la sortie du lit, première rafale hors du lit
        self.assertTrue(self.observer.day_estimate().known)
