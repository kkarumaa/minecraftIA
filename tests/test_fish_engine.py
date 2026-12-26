"""C3 : ``fish_offered``, ``ScreenFishPorts`` et trajet complet but -> ``Engine`` -> ``ScreenControl``. **En
simulation** : ``ScreenInputs`` réel, bureau et horloge simulés, images synthétiques. ``hold_item`` (canne déjà tenue)
et la lecture de l'inventaire sont remplacés ; le regard (``look_by``) et la lecture réduite de F3 aussi."""

import sys
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import numpy as np
from runtime.screen_control import ScreenControl
from runtime.screen_fishing import ScreenFishPorts, fish_offered
from runtime.screen_goals import ScreenGoalEnv

import screen_fixtures as fx
import vitals_fixtures as vf
from minecraftia.collect_drops import PlayerReading
from minecraftia.engine import Engine, Observation
from minecraftia.fishing import look_up
from minecraftia.goals import Outcome, run_goal
from minecraftia.screen_input import resolve_binding
from minecraftia.screen_observation import Interface
from minecraftia.screen_target import aim_angles
from minecraftia.state import Config, FocusLost, Reading

CONFIG = Config.load(ROOT / "config.example.json")  # coordonnées fictives
POSITION, WATER_CELL = (100.5, 65.0, 100.5), (105, 64, 100)
ROD = "minecraft:fishing_rod"
RED, WATER_RGB = (200, 30, 30), (40, 80, 160)


def field(value, ok=True):
    return SimpleNamespace(ok=ok, value=value)


def red_at(band):
    return np.argwhere((band == RED).all(axis=-1))


class OfferedTests(unittest.TestCase):
    def control(self, **changes):
        parts = {"last_read": "lecture", "profile": SimpleNamespace(gui_scale=field(3)),
                 "source": SimpleNamespace(grab_band=lambda *args: None), "config": SimpleNamespace(vitals=object())}
        return SimpleNamespace(observer=SimpleNamespace(**{**parts, **changes}),
                               _game_view=lambda read: read is not None)

    def test_each_condition_is_required(self):
        self.assertTrue(fish_offered(self.control()))
        cases = {"vue de jeu": {"last_read": None},
                 "échelle": {"profile": SimpleNamespace(gui_scale=field(None, ok=False))},
                 "capture par bande": {"source": SimpleNamespace()},
                 "sprites de santé": {"config": SimpleNamespace(vitals=None)}}
        for name, changes in cases.items():
            with self.subTest(name):
                self.assertFalse(fish_offered(self.control(**changes)))


class PortsTests(unittest.TestCase):
    def setUp(self):
        self.profile = fx.options_profile("options_default_qwerty.txt")
        self.scale = self.profile.gui_scale.value
        self.bands = []

    def ports(self, frame=None):
        def grab_band(top, height):
            self.bands.append((top, height))
            band = np.zeros((height, 1280, 3), dtype=np.uint8)
            band[200 - top, 400] = RED
            return SimpleNamespace(frame=fx.FakeFrame(1280, height, band.tobytes()), captured_at=5.0)
        source = SimpleNamespace(grab_band=grab_band, grab=lambda: SimpleNamespace(frame=frame, captured_at=5.0))
        observer = SimpleNamespace(source=source, profile=self.profile,
                                   config=SimpleNamespace(vitals=vf.vitals_sprites()))
        return ScreenFishPorts(SimpleNamespace(observer=observer, _tracker=None), None)

    def test_region_crosshair_and_scale(self):
        rgb, at, center, scale = self.ports().view()
        self.assertEqual(self.bands, [(180, 360)])
        self.assertEqual((rgb.shape, at, center, scale), ((360, 512, 3), 5.0, (256.0, 180.0), self.scale))
        self.assertEqual(red_at(rgb).tolist(), [[20, 16]])

    def test_health(self):
        frame = vf.vitals_frame(self.scale, width=1280, height=720, health=14)
        self.assertEqual(self.ports(frame).health(), 14)
        self.assertIsNone(self.ports(fx.black_frame()).health())

    def test_rod_wear_on_the_selected_slot(self):
        fixture = fx.measured_hud_frame(self.scale, 1280, 720, selected=3)
        hotbar = SimpleNamespace(selected=field(3))
        self.assertEqual(self.ports()._wear(fixture.frame, hotbar), 13)
        rect, s = fixture.rects["hotbar_3"], self.scale
        pixels = np.frombuffer(fixture.frame.rgb, dtype=np.uint8).reshape(720, 1280, 3).copy()
        pixels[rect.y + 13 * s:rect.y + 15 * s, rect.x + 2 * s:rect.x + 15 * s] = 0
        pixels[rect.y + 13 * s:rect.y + 14 * s, rect.x + 2 * s:rect.x + 4 * s] = (255, 40, 0)
        worn = fx.FakeFrame(1280, 720, pixels.tobytes())
        self.assertEqual(self.ports()._wear(worn, hotbar), 2)
        self.assertIsNone(self.ports()._wear(worn, SimpleNamespace(selected=field(None, ok=False))))

    def test_tilt_uses_look_by(self):
        looks = []
        ports = self.ports()
        ports.control._tracker = SimpleNamespace(layout="ancien")
        ports.control.look_by = lambda dpitch: looks.append(dpitch) or SimpleNamespace(status="unverified")
        self.assertFalse(ports.tilt(-10.0))
        self.assertEqual((looks, ports.control._tracker.layout), ([-10.0], None))


class Scene:
    """Monde simulé : ligne, bouchon (sous le viseur tant que le regard n'est pas relevé), prise."""

    def __init__(self):
        self.clock = fx.FakeClock()
        self.profile = fx.options_profile("options_default_qwerty.txt")
        self.use = resolve_binding(self.profile, "key.use")
        self.water_yaw, self.water_pitch = aim_angles(POSITION, WATER_CELL)
        self.yaw, self.pitch = self.water_yaw, self.water_pitch
        self.rod = ROD
        self.line_out, self.cast_at, self.caught = False, None, 0
        self.presses = []
        self.dipped_views = 0
        self.unfocused = self.bobber_hidden = False
        self.during_wait = self.before_strike = None  # (s après le lancer, effet) ; effet
        self.health_frame = vf.vitals_frame(self.profile.gui_scale.value, width=1280, height=720, health=20)

    def aimed(self):
        return abs(self.yaw - self.water_yaw) < 1 and abs(self.pitch - self.water_pitch) < 1

    def dipping(self):
        return self.line_out and 5.0 <= self.clock() - self.cast_at < 5.8  # durée d'une touche mesurée en jeu

    def on_input(self, event):
        if event[0] in ("button", "key") and event[1] == self.use and event[2] is True:
            self.presses.append(self.clock())
            if self.line_out:
                self.caught += int(self.dipping())
                self.line_out = False
            else:
                self.line_out, self.cast_at = True, self.clock()

    def grab_band(self, top, height):
        if self.during_wait and self.line_out and self.clock() - self.cast_at >= self.during_wait[0]:
            effect, self.during_wait = self.during_wait[1], None
            effect()
        band = np.zeros((height, 1280, 3), dtype=np.uint8)
        band[:] = WATER_RGB
        if self.line_out and not self.bobber_hidden:
            y = 440 - round((look_up(self.water_pitch) - (self.water_pitch - self.pitch)) * 14) - top
            if self.dipping():
                self.dipped_views += 1  # tiré sous l'eau : plus aucun texel rouge
            elif 0 <= y <= height - 8:
                band[y:y + 8, 636:644] = RED
        return SimpleNamespace(frame=fx.FakeFrame(1280, height, band.tobytes()), captured_at=self.clock())

    def grab(self):
        if self.before_strike and self.line_out and self.dipped_views >= 3:
            effect, self.before_strike = self.before_strike, None
            effect()
        return SimpleNamespace(frame=self.health_frame, captured_at=self.clock())


class FishObserver:
    capabilities = ("look", "walk")

    def __init__(self, scene):
        self.scene, self.profile, self.clock, self.sleep = scene, scene.profile, scene.clock, scene.clock.advance
        self.tick, self.last_read, self.source = 0, None, scene
        self.config = SimpleNamespace(vitals=vf.vitals_sprites())

    def guard(self):
        if self.scene.unfocused:
            raise FocusLost("La fenêtre du client n'est plus au premier plan.")

    def observe(self, **_options):
        scene = self.scene
        self.clock.advance(0.01)
        self.tick += 1
        fluid = field((WATER_CELL, "minecraft:water")) if scene.aimed() else field(None, ok=False)
        f3 = SimpleNamespace(target_fluid=fluid, dimension=field(CONFIG.dimension), position=field(POSITION),
                             yaw=field(scene.yaw), pitch=field(scene.pitch))
        interface = SimpleNamespace(ok=True, value=Interface.WORLD)
        self.last_read = SimpleNamespace(
            f3=f3, hotbar=SimpleNamespace(main_hand=field(scene.rod), selected=field(0)),
            observation=SimpleNamespace(interface=interface, seq=self.tick, captured_at=self.clock()))
        reading = Reading(POSITION, scene.yaw, scene.pitch, CONFIG.dimension, "jour", "jeu", True, True, None)
        return Observation("peche", self.tick, reading, self.clock(), metadata={
            "window": "Fictive", "focused": True, "vitals": {"health": 20, "food": 20}})

    def observe_report(self, park=None):
        self.observe()
        return self.last_read


class FishEnv(ScreenGoalEnv):
    def propose(self, name, args):
        self.proposed.append(name)
        return Outcome("confirmed") if name == "hold_item" else super().propose(name, args)

    def read_player(self, source):
        cells = [(ROD, 1)] + [("minecraft:cod", 1)] * self.scene.caught
        return PlayerReading(source, tuple(cells + [None] * (36 - len(cells))))


class JourneyTests(unittest.TestCase):
    def setUp(self):
        self.scene = scene = Scene()
        self.desktop = fx.FakeDesktop(scene.clock)
        self.desktop.on_input = scene.on_input
        inputs = fx.screen_inputs(self.desktop, fx.FakeFrameSource(scene.clock), clock=scene.clock)
        observer = FishObserver(scene)
        self.control = control = ScreenControl(observer, inputs)
        control.internal = frozenset({"fish_once", "scan_area"})
        control.calibration = lambda: SimpleNamespace(yaw=SimpleNamespace(degrees_per_count=0.15))
        control._tracker = SimpleNamespace(layout=None, read=lambda: SimpleNamespace(
            usable=True, nothing_targeted=True, position=field(POSITION), yaw=field(scene.yaw),
            pitch=field(scene.pitch)))

        def look_by(dyaw=0.0, dpitch=0.0, *, to=None, **_options):
            scene.yaw, scene.pitch = (scene.yaw + dyaw, scene.pitch + dpitch) if to is None else to
            observer.observe()
            return SimpleNamespace(status="aligned", reason="", impulses=1)
        control.look_by = look_by
        patch = unittest.mock.patch("minecraftia.engine.time",
                                    SimpleNamespace(monotonic=scene.clock, sleep=scene.clock.advance))
        patch.start()
        self.addCleanup(patch.stop)
        self.engine = Engine(CONFIG, control)
        self.engine.started = True  # l'origine de départ est vérifiée ailleurs
        self.env = FishEnv(self.engine, control)
        self.env.scene, self.env.proposed = scene, []

    def fish(self):
        return run_goal(self.env, {"kind": "fish", "quantity": 1})

    def test_one_catch(self):
        report = self.fish()
        self.assertEqual((report.status, report.reason), ("succeeded", "quantity_reached"), report.evidence)
        self.assertEqual(report.produced, ({"item": "minecraft:cod", "count": 1},))
        self.assertEqual(len(self.scene.presses), 2)
        self.assertTrue(self.scene.aimed())  # regard rendu à l'eau
        self.assertIsNone(self.engine.pending)
        self.assertEqual(self.desktop.down, set())

    def test_water_known_but_not_aimed_is_aimed_first(self):
        self.scene.yaw, self.scene.pitch = 0.0, 0.0
        self.control.fluids.observe(WATER_CELL, "minecraft:water", 1.0)
        report = self.fish()
        self.assertEqual(report.status, "succeeded", report.evidence)
        self.assertEqual(self.env.proposed, ["hold_item", "scan_area", "fish_once"])

    def test_refusal_sends_nothing(self):
        self.scene.rod = "minecraft:stick"
        report = self.fish()
        self.assertEqual((report.status, report.reason), ("blocked", "rod_not_held"), report.evidence)
        self.assertEqual(self.scene.presses, [])
        self.assertIsNone(self.engine.pending)

    def interrupted(self, reason):
        """But arrêté après le seul lancer ; rend la réconciliation, sans aucune entrée de plus."""
        report = self.fish()
        self.assertEqual((report.status, report.reason), ("uncertain", reason), report.evidence)
        self.assertIsNone(report.evidence["line_in_water"])
        self.assertEqual(len(self.scene.presses), 1)
        self.assertIsNotNone(self.engine.pending)
        self.scene.unfocused = False
        self.desktop.stop_at, self.desktop.stop_file, self.desktop.lost_focus_at = None, False, None
        self.scene.clock.advance(1.0)  # la touche est passée : le bouchon est remonté
        result = self.engine.reconcile()
        self.assertEqual((result["status"], result["code"]), ("failed", "action_failed"), result)
        self.assertIsNone(self.engine.pending)
        self.assertEqual(len(self.scene.presses), 1)
        self.assertEqual(self.desktop.down, set())
        return result["fish"]

    def stop_key(self):
        self.desktop.stop_at = self.scene.clock()

    def test_f8_while_waiting(self):
        self.scene.during_wait = (3.0, self.stop_key)
        self.assertIs(self.interrupted("stopped")["line_in_water"], True)

    def test_focus_lost_while_waiting_and_line_unreadable(self):
        def lose():
            self.scene.unfocused = self.scene.bobber_hidden = True
        self.scene.during_wait = (3.0, lose)
        self.assertIsNone(self.interrupted("focus_lost")["line_in_water"])

    def test_f8_between_bite_and_strike(self):
        self.scene.before_strike = self.stop_key
        self.assertIs(self.interrupted("stopped")["line_in_water"], True)

    def test_focus_lost_between_bite_and_strike(self):
        """Le plan de traction est refusé sans rien émettre : le lancer reste pourtant à réconcilier."""
        def lose():
            self.desktop.lost_focus_at = self.scene.clock()
        self.scene.before_strike = lose
        self.assertIs(self.interrupted("focus_lost")["line_in_water"], True)


if __name__ == "__main__":
    unittest.main()
