"""Lot E8.4 : action ``sleep`` du backend écran et commandes ``sleep`` / ``time`` de la session d'opérateur.

Résultats **en simulation** : scènes fictives (F3, écran du lit), bureau simulé (``FakeDesktop``), phase simulée par
``ReaderConfig.phase`` (le lecteur de ciel et de réveil est couvert par ``test_screen_phase``). Aucune fenêtre
Minecraft, aucune entrée envoyée au système."""

import dataclasses
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from types import SimpleNamespace
from unittest import mock

from runtime.screen_control import (
    OPERATOR_QUALIFIED,
    SESSION_QUALIFIED,
    ScreenControl,
    ScreenInputs,
    _sleep_command,
    _time_command,
    await_wake,
)

import screen_fixtures as fx
import test_mc_screen_session as base
from minecraftia.engine import Engine, Stopped
from minecraftia.interactions import sleep_blocker
from minecraftia.screen_adapter import ScreenAdapter
from minecraftia.screen_contracts import CursorState
from minecraftia.screen_input import RIGHT_BUTTON
from minecraftia.screen_observation import Field, Interface, Source
from minecraftia.screen_phase import PhaseMemory
from minecraftia.state import Reading
from test_engine_screen import SPEC, TARGET, world

BED_SPEC = dataclasses.replace(SPEC, position=(103.5, 65.0, 103.5), pitch=48.2, target=(104, 65, 103),
                               target_type="minecraft:red_bed", target_props=())


class SleepCase(base.SessionCase):
    """Lit autorisé visé de nuit ; le clic droit ouvre l'écran du lit, qui dure ``bed_reads`` lectures puis cède à la
    vue de jour (réveil simulé)."""

    bed_reads = 6

    def setUp(self):
        super().setUp()
        self.stage = {"phase": "nuit", "tick": 13500, "mode": "night"}
        self.night_scene = fx.with_sky(world(BED_SPEC), "nuit")
        self.bed_scene = fx.menu_scene(fx.bed_frame(), BED_SPEC)
        self.day_scene = fx.with_sky(world(BED_SPEC), "jour")
        self.hidden = CursorState(False, None)
        self.source = fx.LiveSource(world(), self.hidden)
        self.bed_grabs, self.effects = 0, []
        self.source.on_grab = self.on_grab
        self.desktop.on_input = self.on_input
        self.profile = fx.options_profile("options_default_qwerty.txt")
        config = dataclasses.replace(fx.reader_config(self.profile), phase=self.phase, max_speed=1e6)
        adapter = ScreenAdapter(self.source, self.profile, config, burst_gap=0.002, session_prefix="scr-sleep")
        inputs = ScreenInputs(self.desktop, TARGET, self.source, trip_stop=lambda: self.tripped.append(True))
        self.control = ScreenControl(adapter, inputs, qualified=set(OPERATOR_QUALIFIED), reread_delay=0.01)
        self.control._pause = lambda seconds: None  # l'attente du réveil ne dort pas : seules les lectures comptent
        # Le joueur se tient à l'origine configurée, près du lit (le démarrage exige la vue de jeu à l'origine).
        self.config = dataclasses.replace(
            self.config, zone=dataclasses.replace(self.config.zone, origin=BED_SPEC.position))
        self.engine = Engine(self.config, self.control)
        self.go("night")
        self.engine.observe()

    def go(self, mode):
        self.stage["mode"] = mode
        shown = CursorState(True, (640, 360))
        scene, cursor = {"night": (self.night_scene, self.hidden), "bed": (self.bed_scene, shown),
                         "day": (self.day_scene, self.hidden), "noon": (self.day_scene, self.hidden)}[mode]
        self.source.show(scene, cursor)
        if mode in ("night", "noon"):
            self.stage.update(phase="nuit" if mode == "night" else "jour", tick=13500 if mode == "night" else 3000)
        if mode == "day":
            self.stage.update(phase="jour", tick=0)

    def phase(self, first, last):
        stage = self.stage
        return (Field.valid(stage["phase"], Source.DERIVED, 0.9, last.captured_at),
                Field.valid(stage["tick"], Source.DERIVED, 0.9, last.captured_at))

    def on_input(self, event):
        if event == ("button", RIGHT_BUTTON, True) and self.stage["mode"] == "night":
            self.effects.append("sleep")
            self.go("bed")

    def on_grab(self, _source):
        if self.stage["mode"] == "bed":
            self.bed_grabs += 1
            if self.bed_grabs > self.bed_reads * 2 + 6:  # le coucher prouvé, puis ``bed_reads`` lectures au lit
                self.go("day")

    def results(self):
        return [event["result"] for event in self.journal() if event["event"] == "command"]


class TestSleepCommand(SleepCase):
    def test_the_operator_session_alone_executes_sleep(self):
        self.assertIn("sleep", OPERATOR_QUALIFIED)
        self.assertNotIn("sleep", SESSION_QUALIFIED)
        self.assertEqual(set(OPERATOR_QUALIFIED) - set(SESSION_QUALIFIED), {"sleep"})

    def test_nominal_sleep_is_one_right_click_proved_by_the_bed_screen_then_the_wake(self):
        self.run_session("sleep", "status")
        sleep, status = self.results()
        self.assertEqual(sleep["status"], "confirmed", sleep)
        self.assertEqual(sleep["observation"]["reading"]["screen"], "lit")  # preuve distincte : écran du lit
        self.assertEqual(sleep["wake"]["status"], "woke", sleep["wake"])
        self.assertEqual(sleep["wake"]["day_tick"], 0)
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 1)  # une seule action bornée, aucun renvoi
        self.assertEqual(self.effects, ["sleep"])
        self.assertEqual(sleep["day"]["tick"], 0)
        self.assertTrue(sleep["day"]["known"])
        self.assertIs(status["day"]["known"], True)
        self.assertIsNone(self.engine.pending)
        self.assertEqual(self.desktop.down, set())

    def test_waiting_for_the_wake_sends_no_input(self):
        self.run_session("sleep")
        right_clicks = [event for event in self.log if event[0] == "button"]
        self.assertEqual(right_clicks, [("button", RIGHT_BUTTON, True), ("button", RIGHT_BUTTON, False)])

    def test_sleeping_stays_asleep_when_the_wake_is_not_seen_in_time(self):
        self.bed_reads = 10_000
        with mock.patch("runtime.screen_control.SLEEP_WAIT", 0.3):
            self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual((sleep["status"], sleep["wake"]["status"]), ("confirmed", "asleep"))

    def test_during_the_day_sleep_is_refused_with_a_readable_reason_and_no_input(self):
        self.go("noon")
        self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual((sleep["status"], sleep["code"]), ("refused", "not_night"))
        self.assertIn("You can only sleep at night", sleep["reason"])
        self.assertEqual(self.inputs(), [])

    def state(self, **changes):
        """Observation (``SimpleNamespace``) pour ``sleep_blocker`` : joueur à 1,1 bloc du lit, nuit, mains vides."""
        reading = Reading((103.5, 65.0, 103.5), 0.0, 45.0, "minecraft:overworld", "nuit", "jeu", True, True,
                          (104, 65, 103), 13500)
        target_type = changes.pop("target_type", "bed")
        return SimpleNamespace(reading=dataclasses.replace(reading, **changes), target_type=target_type)

    def test_each_obstacle_has_its_own_readable_code(self):
        cases = {
            "wrong_screen": {"screen": "lit"}, "phase_unknown": {"phase": None}, "not_night": {"phase": "jour"},
            "hands_not_empty": {"empty_hands": False}, "bed_not_targeted": {"target_type": "chest"},
            "bed_not_authorized": {"target": (110, 65, 103)}, "bed_too_far": {"position": (90.5, 65.0, 103.5)},
        }
        for code, changes in cases.items():
            with self.subTest(code=code):
                found = sleep_blocker(self.config, self.state(**changes))
                self.assertEqual(found[0], code)
                self.assertTrue(found[1])
        self.assertIsNone(sleep_blocker(self.config, self.state()))
        self.assertEqual(sleep_blocker(dataclasses.replace(self.config, bed=None), self.state())[0], "no_bed")
        narrow = dataclasses.replace(self.config, zone=dataclasses.replace(self.config.zone, low=(103.0, 60.0, 100.0),
                                                                           high=(106.0, 70.0, 106.0)))
        self.assertEqual(sleep_blocker(narrow, self.state())[0], "bed_margin")

    def test_an_unreadable_phase_never_clicks_the_bed(self):
        """Phase non confirmée par le compteur : ``sleep`` lève le regard lire le ciel (``test_sleep_sky``) ; ici le
        regard simulé n'obtient pas la rotation prouvée (aucune caméra simulée) : refus, aucun clic droit. Heure
        inconnue ici : une base connue de nuit suffirait sans regard (``test_sleep_sky``)."""
        self.control.observer.config = dataclasses.replace(self.control.observer.config, phase=self.unknown_phase)
        self.control.observer.day_clock.reset("test : aucun réveil observé")
        self.run_session("sleep")
        (sleep,) = self.results()
        self.assertEqual((sleep["status"], sleep["code"]), ("refused", "sky_look_failed"))
        self.assertEqual(self.presses(RIGHT_BUTTON), [])
        self.assertEqual(self.effects, [])

    @staticmethod
    def unknown_phase(first, last):
        from minecraftia.screen_observation import Quality
        field = Field.unknown(Quality.MASKED, last.captured_at, "illisible", source=Source.DERIVED)
        return field, field

    def test_without_an_effect_the_result_is_uncertain_and_never_resent(self):
        self.desktop.on_input = lambda event: None  # le clic n'a aucun effet (monstres proches, lit occupé…)
        self.run_session("sleep", "sleep")
        first, second = self.results()
        self.assertEqual((first["status"], first["code"]), ("uncertain", "effect_unverified"))
        self.assertIn("monstres", first["hint"])
        self.assertEqual(second["status"], "refused")  # effet sans preuve : reconcile d'abord
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 1)

    def test_focus_lost_before_the_click_refuses_the_sleep_without_any_effect(self):
        self.desktop.lost_focus_at = 0.0
        self.run_session("sleep")
        (sleep,) = self.results()
        self.assertNotEqual(sleep["status"], "confirmed")
        self.assertEqual(self.effects, [])
        self.assertEqual(self.presses(RIGHT_BUTTON), [])

    def test_the_focus_option_gives_the_foreground_before_the_click(self):
        self.desktop.foreground = False
        self.run_session("sleep", focus=True)
        self.assertEqual(self.log.count(("focus",)), 1)
        self.assertEqual(self.effects, ["sleep"])

    def test_f8_during_the_click_releases_everything_and_ends_the_session(self):
        original = self.desktop.on_input

        def stop_on_press(event):
            original(event)
            if event == ("button", RIGHT_BUTTON, True):
                self.desktop.stop_file = True
        self.desktop.on_input = stop_on_press
        result = self.run_session("sleep", "status")
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 1)
        self.assertEqual([event["event"] for event in self.journal()], ["start", "command", "closed"])

    def test_f8_while_waiting_for_the_wake_stops_the_wait_without_input(self):
        self.engine.observe()
        original = self.source.on_grab
        count = []

        def stop(source):
            original(source)
            count.append(1)
            if self.stage["mode"] == "bed" and len(count) > 12:
                self.desktop.stop_file = True
        self.source.on_grab = stop
        result = self.run_session("sleep")
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 1)

    def test_sleep_takes_no_argument(self):
        self.run_session("sleep now")
        (sleep,) = self.results()
        self.assertEqual(sleep["status"], "refused")
        self.assertEqual(self.inputs(), [])


class TestTimeCommand(SleepCase):
    def test_time_reads_without_any_input_and_unknown_clock_is_never_guessed(self):
        self.run_session("time", "time 100")
        first, second = self.results()
        self.assertEqual(self.inputs(), [])
        self.assertEqual(first["status"], "info")
        self.assertIn("day", first)
        self.assertTrue(first["day"]["known"])  # le compteur du lecteur simulé fournit la base
        self.assertTrue(first["day"]["night"])
        self.assertEqual((second["task"]["fits"], second["task"]["reason"]), (False, "la nuit est établie"))
        self.assertEqual(second["advice"]["action"], "dormir_maintenant")

    def test_with_a_duration_it_answers_whether_the_task_ends_before_the_night(self):
        self.go("noon")
        self.run_session("time", "time 100", "time 100000", "time x", "time -1", "time 1 2")
        statuses = [r["status"] for r in self.results()]
        self.assertEqual(statuses, ["info", "info", "info", "refused", "refused", "refused"])
        known, short, long_ = self.results()[:3]
        self.assertTrue(known["day"]["known"])
        self.assertTrue(short["task"]["fits"])
        self.assertFalse(long_["task"]["fits"])
        self.assertEqual(long_["advice"]["action"], "dormir_a_la_nuit")

    def test_a_guard_refusal_of_the_adapter_marks_the_clock_as_interrupted(self):
        self.go("noon")
        self.control.observe_report(False)
        self.assertEqual(self.control.observer.day_clock._state, "running")
        self.source.stop = "arrêt"
        with self.assertRaises(Stopped):
            self.control.guard()
        self.assertEqual(self.control.observer.day_clock._state, "unobserved")
        self.assertTrue(self.control.day_estimate().known)  # la base reste, l'intervalle s'élargit seulement

    def test_status_carries_the_day_estimate_without_reading(self):
        self.run_session("status")
        (status,) = self.results()
        self.assertIn("day", status)


class TestAwaitWake(SleepCase):
    def test_wake_needs_the_day_view_with_a_derived_counter(self):
        self.go("day")
        wake = await_wake(self.control, self.desktop, wait=5.0, poll=0.0)
        self.assertEqual((wake["status"], wake["day_tick"]), ("woke", 0))

    def test_a_world_view_without_a_confirmed_wake_stays_unconfirmed(self):
        self.go("noon")
        self.stage.update(phase="nuit")  # nuit encore établie : pas de réveil
        wake = await_wake(self.control, self.desktop, wait=0.2, poll=0.0)
        self.assertEqual(wake["status"], "unconfirmed")


class TestRealPhaseThroughTheSession(SleepCase):
    """Cycle sommeil -> fondu -> aube par le **vrai** lecteur de phase (``ReaderConfig.phase`` à ``None``) et le chemin
    de la session : lectures successives de ``ScreenControl`` (``time``, ``await_wake``), mémoire de phase entre les
    rafales. Caractéristiques mesurées en jeu (1.20.6 vanilla) : au lit, la ligne du bloc visé de F3 est absente, la
    position est celle du lit (légèrement plus bas), le curseur système est visible ; après le réveil, le joueur est
    déplacé à côté du lit. Simulation : scènes fictives, bureau simulé, horloge réelle (durée minimale du lit abaissée,
    la durée réelle est couverte par ``test_screen_phase``)."""

    SCRIPT = ("night", "night", "bed", "bed", "bed", "bed_dim", "bed_dark", "bed_chat", "bed_chat", "fade",
              "dawn", "dawn", "day", "day", "day")

    @staticmethod
    def dark_bed(world_color):
        """Écran du lit dont le fond (monde de nuit, fondu du sommeil) est très sombre : le seuil de luminosité de la
        barre de chat ordinaire ne le reconnaît plus."""
        canvas = fx.Canvas(1280, 720, world_color)
        rect = fx.Rect((1280 - 400) // 2, 720 - 80, 400, 40)
        canvas.rect(rect.x, rect.y, rect.width, rect.height, fx.BUTTON)
        canvas.text(rect.x + 16, rect.y + 12, "Leave Bed", 2)
        fx._chat_bar(canvas, 2, "")
        return fx.Fixture("dark_bed", canvas.freeze(), 2)

    def setUp(self):
        patcher = mock.patch("minecraftia.screen_phase.MIN_BED_TIME", 0.0)
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()
        spec_bed = dataclasses.replace(BED_SPEC, position=(104.0, 64.4375, 103.5), target=None, target_type=None)
        spec_awake = dataclasses.replace(BED_SPEC, position=(103.5, 65.0, 102.5), target=None, target_type=None)
        shown = CursorState(True, (640, 360))
        self.scenes = {
            "night": (self.night_scene, self.hidden),
            "bed": (fx.menu_scene(fx.bed_frame(), spec_bed), shown),
            "bed_dim": (fx.menu_scene(self.dark_bed((16, 16, 20)), spec_bed), shown),
            "bed_dark": (fx.menu_scene(self.dark_bed((6, 6, 8)), spec_bed), shown),
            "bed_chat": (self.chat_over_f3(fx.menu_scene(self.dark_bed((16, 16, 20)), spec_bed)), shown),
            "fade": (world(spec_awake), self.hidden), "dawn": (world(spec_awake), self.hidden),
            "day": (fx.with_sky(world(spec_awake), "jour"), self.hidden)}
        adapter = self.control.observer
        adapter.config = dataclasses.replace(adapter.config, phase=None)
        adapter.memory = dataclasses.replace(adapter.memory, phase=PhaseMemory())
        adapter.day_clock.reset("test")
        adapter.day_clock._generic = True

    @staticmethod
    def chat_over_f3(scene):
        """L'historique du chat, affiché en entier à l'écran du lit, recouvre la colonne gauche de F3 (position et
        dimension illisibles) ; le serveur ou le joueur le remplit, le moteur n'y touche pas."""
        canvas = fx.Canvas(scene.frame.width, scene.frame.height)
        canvas.pixels = bytearray(scene.frame.rgb)
        canvas.rect(0, 0, scene.frame.width * 45 // 100, scene.frame.height - 90, (8, 8, 10))
        canvas.text(8, 8, "Respawn point set", 2)
        return dataclasses.replace(scene, frame=canvas.freeze())

    def read(self, stage):
        time.sleep(0.04)  # horloge monotone de Windows : pas de 15,6 ms, deux lectures ne partagent pas la date
        self.source.show(*self.scenes[stage])
        return _time_command(self.control, [])

    def test_time_reads_in_a_row_recognise_the_wake_and_never_report_a_broken_burst(self):
        reasons = []
        for stage in self.SCRIPT:
            result = self.read(stage)
            reasons.append(result["day"].get("reason", ""))
            read = self.control.observer.last_read
            self.assertFalse([p for p in read.observation.problems if p.code in ("inconsistent", "stale")], stage)
            if stage.startswith("bed"):
                self.assertEqual(read.observation.interface.value, Interface.BED, stage)
            if stage == "bed_chat":
                self.assertIsNone(read.observation.world.position.value)  # F3 masqué par le chat
                self.assertEqual(read.observation.world.target_type.value, None)  # ligne du bloc visé absente au lit
        self.assertFalse(any("continuité non établies" in reason for reason in reasons), reasons)
        self.assertTrue(result["day"]["known"], result)
        self.assertGreaterEqual(result["day"]["tick"], 0)
        self.assertLess(result["day"]["tick"], 200)  # compteur ancré à la sortie du lit

    def test_a_refused_sleep_before_the_manual_bed_changes_nothing_for_the_wake(self):
        """Essai en jeu : ``sleep`` refusé (phase inconnue, aucun clic), puis coucher manuel."""
        self.read("night")
        refused = _sleep_command(self.control, self.engine, self.config, self.desktop, [])
        self.assertEqual(refused["status"], "refused", refused)
        self.assertEqual(refused["code"], "sky_look_failed", refused)  # E8.4 : regard levé lit le ciel d'abord
        self.assertEqual(self.presses(RIGHT_BUTTON), [])
        self.assertEqual(self.effects, [])
        reasons = []
        for stage in self.SCRIPT[1:]:
            reasons.append(self.read(stage)["day"].get("reason", ""))
            if stage.startswith("bed"):
                self.assertEqual(self.control.observer.last_read.observation.interface.value, Interface.BED, stage)
        self.assertFalse(any("continuité non établies" in reason for reason in reasons), reasons)
        self.assertTrue(self.read("day")["day"]["known"])

    def test_leaving_the_bed_in_a_night_sky_never_gives_a_wake(self):
        """Le ciel de nuit lu après la sortie du lit contredit le réveil : rien d'ancré."""
        self.scenes["dusk"] = (fx.with_sky(self.scenes["dawn"][0], "nuit"), self.hidden)
        for stage in ("night", "night", "bed", "bed", "bed", "fade", "dusk", "dusk", "dusk", "dusk"):
            result = self.read(stage)
        self.assertFalse(result["day"]["known"])

    def test_leaving_the_bed_with_an_undecidable_sky_is_an_inferred_wake(self):
        """Observé en jeu : vue horizontale (0/0, F3 en haut) au réveil, phase nulle, ciel indécidable pendant toute
        la suite. Le retour en vue de jeu au bord du lit, après le séjour au lit, ancre le réveil."""
        for stage in ("night", "night", "bed", "bed", "bed", "bed", "fade", "dawn", "dawn", "dawn", "dawn", "dawn"):
            result = self.read(stage)
        self.assertTrue(result["day"]["known"], result)
        self.assertLess(result["day"]["tick"], 200)

    def test_await_wake_recognises_the_cycle_after_a_proven_bed_screen(self):
        for stage in self.SCRIPT[:2]:
            self.read(stage)
        self.stage["mode"] = "bed"
        stages = iter(("bed",) * 2 + ("bed_dim",) * 2 + ("bed_chat",) * 2 + ("bed_dark",) + ("fade",) + ("dawn",) * 2)
        counter = []

        def advance(_source):  # une lecture = deux captures ; la scène change entre les lectures
            counter.append(1)
            if len(counter) % 2 == 1:
                time.sleep(0.04)
                stage = next(stages, "day")
                self.source.show(*self.scenes[stage])
        self.source.on_grab = advance
        wake = await_wake(self.control, self.desktop, wait=10.0, poll=0.0)
        self.assertEqual(wake["status"], "woke", wake)
        self.assertLess(wake["day_tick"], 200)

    def test_await_wake_recognises_the_wake_when_the_sky_stays_undecidable(self):
        """Essai en jeu 2026-12-16 : réveil en vue horizontale, ciel indécidable pendant toute l'attente."""
        for stage in self.SCRIPT[:2]:
            self.read(stage)
        self.stage["mode"] = "bed"
        stages = iter(("bed",) * 2 + ("bed_dim",) * 2 + ("bed_chat",) * 2 + ("bed_dark",) + ("fade",))
        counter = []

        def advance(_source):
            counter.append(1)
            if len(counter) % 2 == 1:
                time.sleep(0.04)
                self.source.show(*self.scenes[next(stages, "dawn")])  # jamais de ciel de jour
        self.source.on_grab = advance
        wake = await_wake(self.control, self.desktop, wait=10.0, poll=0.0)
        self.assertEqual(wake["status"], "woke", wake)
        self.assertLess(wake["day_tick"], 200)


if __name__ == "__main__":
    unittest.main()
