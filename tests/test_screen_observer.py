import dataclasses
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.icon_store import calibration_path, save_calibration
from runtime.minecraft_control import ControlError
from runtime.screen_observer import ScreenObserver, build_screen_observer, load_icon_reader
from runtime.screen_source import Win32FrameSource
from runtime.win_capture import Frame

import screen_fixtures as fx
from minecraftia.screen_adapter import ScreenAdapter
from minecraftia.screen_contracts import CursorState
from minecraftia.screen_icons import IconGeometry
from minecraftia.screen_observation import ScreenUncertain
from minecraftia.screen_policy import ScreenPolicy
from minecraftia.screen_reader import ReaderConfig
from minecraftia.state import Uncertain

SPEC = fx.F3Spec(position=(100.5, 65.0, 100.5), yaw=-90.0, pitch=30.0, target=(102, 65, 100),
                 target_props=("facing: east", "type: single"))
DATA = ROOT / "tests" / "data"
PROFILE = fx.fictive_profile()
HIDDEN = CursorState(False, None)


class FakeApi:
    """Fonctions Win32 simulées (même contrat que ``DesktopApi``) : aucune fenêtre réelle, aucune entrée."""

    def __init__(self, fixture, size=(1280, 720)):
        self.fixture, self.size = fixture, size
        self.state = {"exists": True, "pid": 4242, "title": "Fictive", "foreground": True, "minimized": False}
        self.cursor_value = (False, (0, 0))
        self.stop_message, self.captures = None, 0

    def window(self, hwnd):
        return dict(self.state)

    def client_box(self, hwnd):
        return (50, 40, 50 + self.size[0], 40 + self.size[1])

    def dpi(self, hwnd):
        return 96

    def cursor(self):
        return self.cursor_value

    def capture(self, box):
        self.captures += 1
        frame = self.fixture.frame
        return Frame(frame.width, frame.height, frame.rgb)

    def check_stop(self):
        if self.stop_message:
            raise ControlError(self.stop_message)


class Spy:
    """``FrameSource`` qui note les barrières ``not_before`` demandées et rend des trames de la scène courante."""

    def __init__(self, fixture, clock):
        self.fixture, self.clock, self.seq, self.barriers, self.guards = fixture, clock, 0, [], 0
        self.cursor, self.window = HIDDEN, None

    def guard(self):
        self.guards += 1

    def grab(self, *, not_before=0.0):
        self.barriers.append(not_before)
        self.clock.advance(0.01)
        self.clock.now = max(self.clock.now, not_before)
        self.seq += 1
        frame = self.fixture.frame
        win = self.window or fx.window(frame.width, frame.height)
        return fx.captured(self.fixture, self.seq, self.clock.now, win=win, cursor=self.cursor)


class AdapterCase(unittest.TestCase):
    def setUp(self):
        self.clock = fx.FakeClock(100.0)
        self.source = Spy(fx.world_scene(SPEC), self.clock)

    def adapter(self, profile=PROFILE, **options):
        options.setdefault("clock", self.clock)
        options.setdefault("sleep", self.clock.advance)
        options.setdefault("session_prefix", "scr-test")
        return ScreenAdapter(self.source, profile, fx.reader_config(profile), **options)


class TestScreenAdapter(AdapterCase):
    def test_invalid_parameters_are_refused(self):
        config = fx.reader_config(PROFILE)
        for args in ((object(), PROFILE, config), (self.source, "profil", config), (self.source, PROFILE, "config")):
            with self.assertRaises(Uncertain):
                ScreenAdapter(*args)
        for options in ({"burst_gap": -1}, {"park_settle": "vite"}, {"parker": 3}, {"profile_factory": 3}):
            with self.assertRaises(Uncertain):
                ScreenAdapter(self.source, PROFILE, config, **options)

    def test_observe_returns_the_engine_observation_after_a_two_frame_burst(self):
        adapter = self.adapter(burst_gap=0.04)
        state = adapter.observe()
        self.assertEqual(state.reading.screen, "jeu")
        self.assertEqual(len(self.source.barriers), 2)
        self.assertEqual(self.source.barriers[0], 0.0)
        # La seconde trame n'est demandée qu'après l'écart de la rafale : jamais deux trames quasi identiques.
        self.assertGreater(self.source.barriers[1], 100.0)
        self.assertGreaterEqual(self.source.guards, 2)
        self.assertTrue(state.reading.stationary)

    def test_capabilities_follow_the_last_reading(self):
        adapter = self.adapter()
        self.assertEqual(adapter.capabilities, ())
        adapter.observe()
        self.assertIn("open", adapter.capabilities)
        self.source.fixture = fx.world_scene(SPEC, f3=False)
        with self.assertRaises(ScreenUncertain):
            adapter.observe()
        self.assertEqual(adapter.capabilities, ())  # retirée même si la lecture est refusée
        self.assertEqual(adapter.context()["mode"], "observe_only")
        self.source.fixture = fx.world_scene(SPEC)
        adapter.observe()
        self.assertIn("open", adapter.capabilities)  # restituée dès que la cause disparaît

    def test_limits_and_qualification_are_declared(self):
        adapter = self.adapter()
        adapter.observe()
        self.assertEqual(adapter.qualification, "screen_unqualified")
        limits = adapter.capability_limits("transfer_exact")
        self.assertEqual(limits["backend"], "screen")
        self.assertTrue(limits["parked_recheck"])
        self.assertNotIn("removed", limits)
        self.source.fixture = fx.world_scene(SPEC, f3=False)
        with self.assertRaises(ScreenUncertain):
            adapter.observe()
        self.assertIn("removed", adapter.capability_limits("open"))

    def test_report_is_kept_when_the_observation_is_refused(self):
        adapter = self.adapter()
        self.source.fixture = fx.menu_scene(fx.pause_frame(), SPEC)
        self.source.cursor = CursorState(True, (640, 360))
        with self.assertRaises(ScreenUncertain) as caught:
            adapter.observe()
        self.assertEqual(caught.exception.code, "unsupported_interface")
        self.assertIsNotNone(adapter.last_read)
        self.assertEqual(adapter.context()["interface"], "pause")

    def test_context_is_json_and_carries_the_profile_and_problems(self):
        adapter = self.adapter()
        adapter.observe()
        context = adapter.context()
        json.dumps(context, allow_nan=False)
        self.assertEqual(context["mode"], "actions")
        self.assertEqual(context["profile"]["gui_scale"], 2)
        self.assertEqual(context["profile"]["fingerprint"], PROFILE.fingerprint)
        self.assertTrue(context["session_id"].startswith("scr-test-"))
        self.assertEqual(self.adapter().context().get("session_id"), None)  # avant toute lecture

    def test_guard_and_execute(self):
        adapter = self.adapter()
        adapter.guard()
        self.assertEqual(self.source.guards, 1)
        with self.assertRaises(Uncertain):
            adapter.execute(None, None)

    def test_default_session_prefix_names_window_and_launch(self):
        adapter = self.adapter(session_prefix=None)
        state = adapter.observe()
        self.assertRegex(state.session_id, r"^scr-4242-1001-[0-9a-f]{8}-0$")
        self.assertEqual(self.adapter(session_prefix=None).launch != adapter.launch, True)

    def test_profile_is_rebuilt_when_the_window_is_resized(self):
        calls = []

        def factory(size):
            calls.append(tuple(size))
            return fx.fictive_profile(2, tuple(size))

        adapter = self.adapter(profile_factory=factory)
        self.source.fixture = fx.world_scene(SPEC, 2, 1280, 800)
        adapter.config = dataclasses.replace(adapter.config)
        state = adapter.observe()
        self.assertEqual(calls, [(1280, 800)])
        self.assertEqual(state.size, (1280, 800))

    def test_resized_window_without_a_factory_is_refused(self):
        adapter = self.adapter()
        self.source.fixture = fx.world_scene(SPEC, 2, 1280, 800)
        with self.assertRaises(ScreenUncertain) as caught:
            adapter.observe()
        self.assertEqual(caught.exception.code, "inconsistent")


class TestParkingOnTheAdapter(AdapterCase):
    def test_parker_is_called_once_with_the_neutral_point_and_never_by_default(self):
        points = []
        adapter = self.adapter(parker=lambda point: (points.append(point),
                                                     setattr(self.source, "cursor", CursorState(True, point))))
        adapter.observe()
        scene = fx.menu_scene(fx.menu_frame("chest27"), SPEC)
        self.source.fixture, self.source.cursor = scene, CursorState(True, scene.truth["centers"][1])
        self.clock.advance(0.5)
        self.assertIsNone(adapter.observe().chest_slots)
        self.assertEqual(points, [])
        state = adapter.observe_parked()
        self.assertEqual(len(points), 1)
        self.assertEqual(len(state.chest_slots), 27)
        self.assertGreater(min(self.source.barriers[-2:]), 100.0)

    def test_parker_failure_propagates_and_stops_the_observation(self):
        def broken(point):
            raise Uncertain("curseur non déplaçable")

        adapter = self.adapter(parker=broken)
        adapter.observe()
        scene = fx.menu_scene(fx.menu_frame("chest27"), SPEC)
        self.source.fixture, self.source.cursor = scene, CursorState(True, scene.truth["centers"][1])
        self.clock.advance(0.5)
        with self.assertRaises(Uncertain):
            adapter.observe_parked()


class TestRuntimeWiring(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="screen-observer-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.instance = self.tmp / "instance"
        self.instance.mkdir()
        shutil.copy(DATA / "options_default_qwerty.txt", self.instance / "options.txt")
        self.fixture = fx.world_scene(SPEC)
        self.api = FakeApi(self.fixture)
        self.clock = fx.FakeClock(100.0)

    def build(self, **options):
        options.setdefault("api", self.api)
        options.setdefault("hwnd", 1001)
        options.setdefault("instance_dir", self.instance)
        options.setdefault("version", "0.0")
        options.setdefault("font", fx.fictive_font())
        options.setdefault("reader_options", {"phase": fx.day_phase, "f3_style": fx.reader_config(PROFILE).f3_style,
                                              "menu_style": fx.reader_config(PROFILE).menu_style})
        options.setdefault("clock", self.clock)
        options.setdefault("sleep", self.clock.advance)
        return build_screen_observer(**options)

    def test_build_from_the_instance_folder_and_a_win32_source(self):
        observer = self.build()
        self.assertIsInstance(observer, ScreenObserver)
        self.assertIsInstance(observer.source, Win32FrameSource)
        self.assertEqual(observer.profile.resolution, (1280, 720))
        self.assertEqual(observer.profile.gui_scale.value, 2)
        self.assertTrue(observer.config.policy.require_parked_recheck)
        with open(self.instance / "options.txt", "rb") as handle:  # options.txt n'est jamais modifié
            self.assertEqual(handle.read(), (DATA / "options_default_qwerty.txt").read_bytes())

    def test_no_icon_reader_means_no_slot_content_but_a_readable_world(self):
        observer = self.build()
        observer.clock = observer.source.clock
        state = observer.observe()
        self.assertEqual(state.reading.screen, "jeu")
        self.assertIsNone(observer.config.icons)

    def test_observation_through_the_win32_source_with_a_fake_api(self):
        observer = self.build()
        self.api.cursor_value = (False, (0, 0))
        state = observer.observe()
        self.assertTrue(state.session_id.startswith("scr-4242-1001-"))
        self.assertGreaterEqual(self.api.captures, 2)
        self.assertEqual(state.metadata["pid"], 4242)
        self.assertIn("open", observer.capabilities)

    def test_emergency_stop_prevents_any_capture(self):
        observer = self.build()
        self.api.stop_message = "arrêt d'urgence"
        with self.assertRaises(Uncertain):
            observer.observe()
        self.assertEqual(self.api.captures, 0)

    def test_loss_of_focus_discards_the_wake_even_without_a_capture(self):
        reader = fx.reader_config(PROFILE)
        observer = self.build(reader_options={"f3_style": reader.f3_style, "menu_style": reader.menu_style})
        bed_spec = dataclasses.replace(SPEC, target_type="minecraft:red_bed", target_props=())
        world = fx.world_scene(bed_spec)
        self.api.fixture = fx.with_sky(world, "nuit")
        self.assertIsNone(observer.observe().reading.phase)
        bed = fx.menu_scene(fx.bed_frame(), bed_spec)
        self.api.cursor_value = (True, (640, 360))
        for offset in range(11):
            self.clock.advance(0.5)
            self.api.fixture = fx.with_sky(bed, render_id=offset)
            observer.observe_report()
        self.clock.advance(0.5)
        self.api.fixture = fx.with_sky(world, "jour")
        self.api.cursor_value = (False, (0, 0))
        self.assertEqual(observer.observe().reading.day_tick, 0)
        self.assertIn("open", observer.capabilities)
        seq = observer.source.seq
        self.api.state["foreground"] = False
        with self.assertRaises(Uncertain):
            observer.observe()
        self.assertEqual(observer.source.seq, seq)
        self.assertEqual(observer.capabilities, ())
        self.api.state["foreground"] = True
        self.clock.advance(0.2)
        state = observer.observe().reading
        self.assertEqual((state.phase, state.day_tick), (None, None))
        self.assertNotIn("open", observer.capabilities)

    def test_missing_options_means_no_capability(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        observer = self.build(instance_dir=empty)
        with self.assertRaises(ScreenUncertain):
            observer.observe()
        self.assertEqual(observer.capabilities, ())
        self.assertEqual(observer.context()["mode"], "observe_only")

    def test_builder_requires_its_inputs(self):
        with self.assertRaises(Uncertain):
            build_screen_observer(api=self.api, instance_dir=self.instance, font=fx.fictive_font())  # sans HWND
        with self.assertRaises(Uncertain):
            self.build(font=None)  # ni police ni chemin
        with self.assertRaises(Uncertain):
            self.build(instance_dir=None)  # ni profil ni dossier d'instance
        with self.assertRaises(Uncertain):
            self.build(policy=ScreenPolicy(require_parked_recheck=False))  # garde non stricte

    def test_given_profile_and_source_are_used_without_touching_the_disk(self):
        source = Spy(self.fixture, self.clock)
        observer = build_screen_observer(source=source, profile=PROFILE, font=fx.fictive_font(),
                                         reader_options={"phase": fx.day_phase,
                                                         "f3_style": fx.reader_config(PROFILE).f3_style,
                                                         "menu_style": fx.reader_config(PROFILE).menu_style},
                                         clock=self.clock, sleep=self.clock.advance, session_prefix="scr-x")
        self.assertEqual(observer.observe().session_id, "scr-x-0")

    def test_calibration_is_loaded_per_profile_and_rejected_for_another(self):
        observer = self.build()
        profile = observer.profile
        directory = self.tmp / "calibrations"
        reader = fx.fictive_icon_reader(profile)
        save_calibration(calibration_path(directory, reader.calibration), reader.calibration)
        loaded, problems = load_icon_reader(directory, profile)
        self.assertEqual((loaded.calibration.items, problems), (reader.calibration.items, ()))
        self.assertEqual(loaded.geometry, IconGeometry(2))
        built = self.build(calibration_dir=directory)
        self.assertEqual(built.config.icons.calibration.items, reader.calibration.items)
        # Un fichier d'un autre profil n'est jamais appliqué.
        other = fx.fictive_profile(version="9.9")
        other_reader = fx.fictive_icon_reader(other)
        forged = calibration_path(directory, other_reader.calibration)
        forged.write_bytes(calibration_path(directory, reader.calibration).read_bytes())
        again, problems = load_icon_reader(directory, other)
        self.assertEqual(again.calibration.items, {})
        self.assertTrue(problems)
        self.assertEqual(problems[0].field, "icons.calibration")

    def test_unknown_scale_gives_no_icon_reader_and_a_problem(self):
        unknown = fx.fictive_profile(packs=None)
        icons, problems = load_icon_reader(self.tmp, unknown)
        self.assertIsNone(icons)
        self.assertEqual(problems[0].field, "icons.calibration")

    def test_resize_reloads_the_profile_and_the_calibration(self):
        directory = self.tmp / "calibrations"
        observer = self.build(calibration_dir=directory)
        self.api.size = (1280, 800)
        self.api.fixture = fx.world_scene(SPEC, 2, 1280, 800)
        observer.source.accept_current_window()
        before = observer.profile
        observer.observe()
        self.assertEqual(observer.profile.resolution, (1280, 800))
        self.assertIsNot(observer.profile, before)
        self.assertIsNotNone(observer.config.icons)
        self.assertEqual(observer.config.icons.calibration.profile, observer.profile.fingerprint)

    def test_reader_options_are_validated(self):
        with self.assertRaises(Uncertain):
            ReaderConfig(font="police")


if __name__ == "__main__":
    unittest.main()
