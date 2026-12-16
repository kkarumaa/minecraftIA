"""Lot E8.5 lot 3 : capacité ``target`` du backend écran (viser un bloc déclaré à portée).

Résultats **en simulation** : trames fictives (F3 et barre rapide) lues par le vrai lecteur, bureau et caméra simulés
(``FakeDesktop``, ``TargetCamera`` : lancer de rayon de l'œil vers des blocs pleins), vrai ``Engine`` et vrai
``ScreenControl``. Aucune fenêtre Minecraft, aucune entrée envoyée au système, aucun modèle local."""

import dataclasses
import math
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import SESSION_QUALIFIED, ScreenControl, ScreenInputs

import screen_fixtures as fx
from minecraftia.engine import Engine
from minecraftia.navigation import angle_difference
from minecraftia.screen_adapter import ScreenAdapter
from minecraftia.screen_contracts import CursorState
from minecraftia.screen_input import InputLimits
from minecraftia.screen_target import EYE_HEIGHT, TargetRefused, aim_angles, aim_at_block
from minecraftia.state import Config, Uncertain
from target_fixtures import TargetCamera, direction, ray_hit

TARGET = {"hwnd": 1001, "pid": 4242, "minimized": False}
ORIGIN = (100.5, 65.0, 100.5)
CHEST, DEPOT = (102, 65, 100), (106, 65, 100)
TABLE, FURNACE, BED = (101, 65, 102), (99, 65, 102), (104, 65, 103)
BEHIND = (100, 65, 97)  # derrière le joueur, lacet autour de 180
ABOVE, BELOW = (100, 68, 101), (100, 63, 101)
UNDER_FEET = (100, 63, 100)
PLAIN = {CHEST: "chest", DEPOT: "chest", TABLE: "crafting_table", FURNACE: "furnace", BED: "bed"}
FAST = InputLimits(look_step_seconds=0.0005)  # impulsions sans attente réelle : seul le circuit compte


class TestAimAngles(unittest.TestCase):
    def test_known_directions(self):
        position = (100.5, 65.0, 100.5)  # œil à 66,62
        yaw, pitch = aim_angles(position, (100, 67, 103))  # 3 vers +Z, 0,88 plus haut
        self.assertAlmostEqual(yaw, 0.0, places=9)
        self.assertAlmostEqual(pitch, -math.degrees(math.atan2(0.88, 3.0)), places=9)
        yaw, pitch = aim_angles(position, (97, 66, 100))  # 3 vers -X : lacet 90, un peu plus bas que l'œil
        self.assertAlmostEqual(yaw, 90.0, places=9)
        self.assertAlmostEqual(pitch, math.degrees(math.atan2(0.12, 3.0)), places=9)
        self.assertAlmostEqual(aim_angles(position, (103, 66, 100))[0], -90.0, places=9)  # vers +X
        self.assertEqual(EYE_HEIGHT, 1.62)

    def test_the_ray_of_the_computed_angles_reaches_the_block_center_for_varied_positions_and_blocks(self):
        positions = [(100.5, 65.0, 100.5), (97.13, 64.0, 104.88), (110.0, 70.2, 95.5), (93.4, 65.5, 111.9)]
        offsets = [(2, 0, 0), (-3, 1, 2), (0, 2, -3), (-1, -2, 1), (3, 0, -3), (0, -1, 2), (-2, 3, -1), (1, 1, 4)]
        for position in positions:
            for offset in offsets:
                block = tuple(int(math.floor(p)) + o for p, o in zip(position, offset, strict=True))
                with self.subTest(position=position, block=block):
                    yaw, pitch = aim_angles(position, block)
                    self.assertTrue(-180 <= yaw <= 180 and -90 <= pitch <= 90)
                    d = direction(yaw, pitch)
                    eye = (position[0], position[1] + EYE_HEIGHT, position[2])
                    center = tuple(v + 0.5 for v in block)
                    reach = math.dist(eye, center)
                    end = tuple(e + reach * c for e, c in zip(eye, d, strict=True))
                    self.assertLess(math.dist(end, center), 1e-9)
                    self.assertEqual(ray_hit(position, yaw, pitch, {block: "stone"})[0], block)

    def test_yaw_around_plus_or_minus_180_is_wrapped(self):
        position = (100.5, 65.0, 100.5)
        spread = math.degrees(math.atan2(1.0, 3.0))  # 3 derrière, 1 de côté
        self.assertAlmostEqual(aim_angles(position, (99, 65, 97))[0], 180.0 - spread, places=9)  # -X : lacet positif
        self.assertAlmostEqual(aim_angles(position, (101, 65, 97))[0], -180.0 + spread, places=9)
        self.assertAlmostEqual(abs(aim_angles(position, (100, 65, 97))[0]), 180.0, places=9)

    def test_block_straight_above_or_below_keeps_the_yaw(self):
        yaw, pitch = aim_angles((100.5, 65.0, 100.5), (100, 63, 100), 37.5)
        self.assertEqual(yaw, 37.5)
        self.assertAlmostEqual(pitch, 90.0, places=9)


class FakeLook:
    """``look_to`` et ``observe`` scriptés pour ``aim_at_block`` (aucun contrôle)."""

    def __init__(self, observations, results=None):
        self.observations, self.calls = list(observations), []
        self.results = list(results or [])

    def look_to(self, yaw, pitch):
        self.calls.append((yaw, pitch))
        return self.results.pop(0) if self.results else SimpleNamespace(status="aligned", reason="within", impulses=2)

    def observe(self):
        return self.observations.pop(0) if len(self.observations) > 1 else self.observations[0]


def observation(position=ORIGIN, yaw=0.0, pitch=0.0, target=None, kind=None, screen="jeu"):
    from minecraftia.engine import Observation
    from minecraftia.state import Reading
    reading = Reading(position, yaw, pitch, "minecraft:overworld", "jour", screen, True, True, target, 6000)
    return Observation("s", 1, reading, time.monotonic(), target_type=kind)


class TestAimDriver(unittest.TestCase):
    def aim(self, fake, first, **options):
        return aim_at_block(CHEST, "chest", first, observe=fake.observe, look_to=fake.look_to, tolerance=0.5,
                            **options)

    def test_a_gap_after_the_rotation_is_corrected_at_most_twice_then_refused(self):
        yaw, pitch = aim_angles(ORIGIN, CHEST)
        # Le regard n'est pas dans la tolérance du centre (borne d'impulsions atteinte) et un autre bloc est visé.
        off = observation(yaw=yaw + 3.0, pitch=pitch, target=(102, 66, 100), kind=None)
        good = observation(yaw=yaw, pitch=pitch, target=CHEST, kind="chest")
        fake = FakeLook([off, good])
        aimed = self.aim(fake, observation())
        self.assertEqual((aimed.adjustments, len(fake.calls)), (1, 2))
        fake = FakeLook([off, off, good])
        self.assertEqual(self.aim(fake, observation()).adjustments, 2)
        fake = FakeLook([off, off, off, good])
        with self.assertRaises(TargetRefused) as raised:
            self.aim(fake, observation())
        self.assertEqual(raised.exception.code, "target_not_reached")
        self.assertEqual(len(fake.calls), 3)  # une visée, deux corrections, jamais plus

    def test_another_block_under_the_centre_of_the_target_is_an_obstacle_without_any_correction(self):
        yaw, pitch = aim_angles(ORIGIN, CHEST)
        fake = FakeLook([observation(yaw=yaw, pitch=pitch, target=(101, 66, 100), kind=None)])
        with self.assertRaises(TargetRefused) as raised:
            self.aim(fake, observation())
        self.assertEqual(raised.exception.code, "target_obstructed")
        self.assertEqual(len(fake.calls), 1)

    def test_the_declared_block_with_another_type_is_refused(self):
        yaw, pitch = aim_angles(ORIGIN, CHEST)
        fake = FakeLook([observation(yaw=yaw, pitch=pitch, target=CHEST, kind="furnace")])
        with self.assertRaises(TargetRefused) as raised:
            self.aim(fake, observation())
        self.assertEqual(raised.exception.code, "target_type_mismatch")

    def test_movement_or_a_view_that_is_not_the_game_ends_the_aim(self):
        for after, code in ((observation(position=(100.6, 65.0, 100.5)), "moved"),
                            (observation(screen="autre"), "not_in_world")):
            with self.subTest(code=code), self.assertRaises(TargetRefused) as raised:
                self.aim(FakeLook([after]), observation())
            self.assertEqual(raised.exception.code, code)

    def test_a_look_that_is_refused_or_unproven_is_never_retried(self):
        fake = FakeLook([observation()], [SimpleNamespace(status="refused", reason="f3_closed", impulses=0)])
        with self.assertRaises(TargetRefused) as raised:
            self.aim(fake, observation())
        self.assertEqual(raised.exception.code, "look_f3_closed")
        fake = FakeLook([observation()], [SimpleNamespace(status="unverified", reason="no_rotation", impulses=1)])
        with self.assertRaises(Uncertain) as raised:
            self.aim(fake, observation())
        self.assertNotIsInstance(raised.exception, TargetRefused)
        self.assertEqual(len(fake.calls), 1)

    def test_the_block_straight_below_is_refused_before_any_look(self):
        fake = FakeLook([observation()])
        with self.assertRaises(TargetRefused) as raised:
            aim_at_block((100, 63, 100), "stone", observation(), observe=fake.observe, look_to=fake.look_to,
                         tolerance=0.5)
        self.assertEqual((raised.exception.code, fake.calls), ("pitch_limit", []))


class TargetCase(unittest.TestCase):
    """``Engine`` sur ``ScreenControl`` : une caméra simulée tourne avec les impulsions de souris reçues."""

    qualified = SESSION_QUALIFIED

    def build(self, *, position=ORIGIN, yaw=0.0, pitch=0.0, blocks=None, gain=(0.135, 0.135), deliver=True,
              extra=None, qualified=None):
        base = Config.load(ROOT / "config.example.json")
        zone = dataclasses.replace(base.zone, origin=position)
        self.config = dataclasses.replace(base, zone=zone, crafting_tables=(TABLE, *(extra or ())),
                                          furnaces=(FURNACE,))
        self.blocks = dict(PLAIN if blocks is None else blocks)
        self.profile = fx.options_profile("options_default_qwerty.txt")
        spec = fx.F3Spec(position=position, yaw=yaw, pitch=pitch, target=None)
        self.log, self.tripped = [], []
        self.source = fx.LiveSource(fx.world_scene(spec), CursorState(False, None))
        self.desktop = fx.FakeDesktop(time.monotonic, log=self.log)
        self.camera = TargetCamera(self.source, spec, self.blocks, gain=gain, deliver=deliver)
        self.desktop.on_input = self.camera
        adapter = ScreenAdapter(self.source, self.profile, fx.reader_config(self.profile), burst_gap=0.002,
                                session_prefix="scr-target")
        inputs = ScreenInputs(self.desktop, TARGET, self.source, limits=FAST,
                              trip_stop=lambda: self.tripped.append(True))
        self.control = ScreenControl(adapter, inputs, qualified=set(qualified or self.qualified), limits=FAST,
                                     reread_delay=0.01, look_settle=0.0)
        self.engine = Engine(self.config, self.control)
        return self.engine.observe()

    def propose(self, block):
        return self.engine.propose("target", {"target": list(block)}, self.engine.observe())

    def clicks(self):
        return [event for event in self.log if event[0] in ("button", "key", "point")]

    def assertAimed(self, block, kind, outcome):
        self.assertEqual(outcome["status"], "confirmed", outcome)
        observed = self.engine.observe()
        self.assertEqual((observed.reading.target, observed.target_type), (block, kind))
        yaw, pitch = aim_angles(ORIGIN if not hasattr(self, "origin") else self.origin, block)
        self.assertLessEqual(abs(angle_difference(self.camera.yaw, yaw)), 1.0)
        self.assertLessEqual(abs(self.camera.pitch - pitch), 1.0)
        self.assertEqual(self.clicks(), [])  # visée seule : ni touche, ni bouton, ni pointeur
        self.assertEqual(self.desktop.down, set())


class TestTargetExecution(TargetCase):
    def test_the_session_qualifies_target_and_offers_it_in_the_catalogue(self):
        self.assertIn("target", SESSION_QUALIFIED)
        self.build()
        entry = {item["name"]: item for item in self.engine.capabilities()}["target"]
        self.assertEqual(entry["parameters"]["required"], ["target"])
        context = self.control.observation_context()["execution"]["capabilities"]["target"]
        self.assertEqual((context["executable"], context["level"]), (True, "simulation"))

    def test_without_the_qualification_target_stays_unavailable(self):
        self.build(qualified={"open", "close", "transfer_exact"})
        self.assertNotIn("target", {item["name"] for item in self.engine.capabilities()})
        outcome = self.propose(CHEST)
        self.assertNotEqual(outcome["status"], "confirmed")
        self.assertEqual(self.camera.moves, [])

    def test_each_declared_kind_is_aimed_and_proven_by_f3(self):
        for block, kind, yaw in ((CHEST, "chest", 0.0), (TABLE, "crafting_table", 90.0),
                                 (FURNACE, "furnace", -90.0), (CHEST, "chest", 179.0)):
            with self.subTest(block=block, start=yaw):
                self.build(yaw=yaw, pitch=-20.0)
                self.assertAimed(block, kind, self.propose(block))
                self.assertGreater(len(self.camera.moves), 0)

    def test_the_bed_is_aimed_from_beside_it(self):
        self.origin = (102.5, 65.0, 101.5)
        self.build(position=self.origin, yaw=-45.0, pitch=0.0)
        self.assertAimed(BED, "bed", self.propose(BED))
        del self.origin

    def test_blocks_above_and_below_the_eye_and_behind_the_player(self):
        for block in (ABOVE, BELOW, BEHIND):
            with self.subTest(block=block):
                self.build(yaw=10.0, pitch=0.0, extra=(block,), blocks={**PLAIN, block: "crafting_table"})
                self.assertAimed(block, "crafting_table", self.propose(block))

    def test_the_yaw_crosses_180_by_the_short_way(self):
        self.build(yaw=170.0, pitch=0.0, extra=(BEHIND,), blocks={**PLAIN, BEHIND: "crafting_table"})
        self.assertAimed(BEHIND, "crafting_table", self.propose(BEHIND))
        total = sum(abs(dx) for dx, _ in self.camera.moves) * 0.135
        self.assertLess(total, 45.0)  # une dizaine de degrés, pas un tour presque complet

    def test_a_real_gain_far_from_the_estimate_still_ends_on_the_block(self):
        self.build(yaw=60.0, pitch=0.0, gain=(0.09, 0.2))
        self.assertAimed(CHEST, "chest", self.propose(CHEST))

    def test_the_proof_is_an_observation_distinct_from_the_one_that_motivated_the_aim(self):
        before = self.build(yaw=30.0)
        outcome = self.propose(CHEST)
        self.assertEqual(outcome["status"], "confirmed", outcome)
        self.assertGreater(outcome["observation"]["tick"], before.tick)
        self.assertEqual(outcome["observation"]["target_type"], "chest")
        self.assertEqual(tuple(outcome["observation"]["reading"]["target"]), CHEST)


class TestTargetRefusals(TargetCase):
    def test_an_obstacle_between_the_eye_and_the_target_is_refused_after_the_view_turned_without_any_click(self):
        self.build(yaw=0.0, blocks={**PLAIN, (101, 66, 100): "stone"})
        outcome = self.propose(CHEST)
        self.assertEqual((outcome["status"], outcome["code"]), ("refused", "precondition"), outcome)
        self.assertIn("aucune ouverture", outcome["reason"])
        self.assertEqual(self.engine.pending, None)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.engine.observe().target_type, None)  # le bloc visé n'est pas le coffre
        refusal = self.engine.propose("open", {}, self.engine.observe())
        self.assertNotEqual(refusal["status"], "confirmed")  # jamais d'ouverture sur un bloc non vérifié
        self.assertEqual(self.clicks(), [])

    def test_a_block_out_of_reach_or_undeclared_is_refused_before_any_input(self):
        self.build()
        for block in (DEPOT, (101, 65, 101), (104, 65, 103)):
            with self.subTest(block=block):
                outcome = self.propose(block)
                self.assertNotEqual(outcome["status"], "confirmed")
                self.assertEqual(self.camera.moves, [])

    def test_a_block_straight_under_the_feet_is_refused_before_any_input(self):
        self.build(extra=(UNDER_FEET,), blocks={**PLAIN, UNDER_FEET: "crafting_table"})
        outcome = self.propose(UNDER_FEET)
        self.assertEqual(outcome["status"], "refused", outcome)
        self.assertIn("verticale", outcome["reason"])
        self.assertEqual(self.camera.moves, [])

    def test_a_declared_block_whose_game_type_differs_is_refused(self):
        self.build(blocks={**PLAIN, CHEST: "furnace"})
        outcome = self.propose(CHEST)
        self.assertEqual(outcome["status"], "refused", outcome)
        self.assertIn("type", outcome["reason"])
        self.assertEqual(self.clicks(), [])

    def test_a_lost_rotation_is_uncertain_and_nothing_else_is_sent(self):
        self.build(deliver=False)
        outcome = self.propose(CHEST)
        self.assertEqual(outcome["status"], "uncertain", outcome)
        self.assertEqual(len(self.camera.moves) > 0, True)
        count = len(self.camera.moves)
        self.assertNotEqual(self.engine.propose("target", {"target": list(CHEST)}, self.engine.observe())["status"],
                            "confirmed")  # l'effet reste en attente : aucune autre visée
        self.assertEqual(len(self.camera.moves), count)
        self.assertEqual(self.clicks(), [])

    def test_the_focus_lost_during_the_rotation_stops_it_and_releases_everything(self):
        self.build(yaw=100.0)

        def lose(camera):
            if len(camera.moves) >= 3:
                self.desktop.lost_focus_at = time.monotonic()
        self.camera.on_move = lose
        outcome = self.propose(CHEST)
        self.assertNotEqual(outcome["status"], "confirmed", outcome)
        stopped_at = len(self.camera.moves)
        self.assertLess(stopped_at, 40)
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.clicks(), [])
        self.assertEqual(len(self.camera.moves), stopped_at)  # rien après l'échec

    def test_f3_closed_refuses_without_any_input(self):
        self.build()
        self.source.show(fx.world_scene(fx.F3Spec(position=ORIGIN, yaw=0.0, pitch=0.0, target=None), f3=False))
        outcome = self.engine.propose("target", {"target": list(CHEST)}, self.engine.latest)
        self.assertNotEqual(outcome["status"], "confirmed")
        self.assertEqual(self.camera.moves, [])


if __name__ == "__main__":
    unittest.main()
