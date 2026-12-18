"""Lot A du chantier survie : branchement de la lecture des barres de survie (``read_screen``, ``to_engine``,
``ScreenAdapter.context``, ``build_screen_observer``). Trames synthétiques, aucune fenêtre ni Minecraft."""

import dataclasses
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import screen_fixtures as fx
import vitals_fixtures as vf
from minecraftia.screen_observation import Interface, jsonable
from minecraftia.screen_reader import read_screen
from minecraftia.screen_vitals import VitalsSprites, sprite_path
from minecraftia.state import Uncertain
from reader_fixtures import reader_options

PROFILE = fx.fictive_profile()
SPRITES = vf.vitals_sprites()
CONFIG = fx.reader_config(PROFILE)
VITALS_CONFIG = fx.reader_config(PROFILE, vitals=SPRITES)
SPEC = fx.F3Spec(position=(100.5, 65.0, 100.5), yaw=-90.0, pitch=30.0, target=(102, 65, 100),
                 target_props=("facing: east", "type: single"))


def with_vitals(fixture, **options):
    pixels = np.frombuffer(fixture.frame.rgb, dtype=np.uint8).reshape(fixture.frame.height, fixture.frame.width, 3)
    pixels = vf.draw_vitals(pixels.copy(), fixture.scale, **options)
    return dataclasses.replace(fixture, frame=vf.frame(pixels))


def world(**options):
    return with_vitals(fx.world_scene(SPEC), **options)


def burst(fixture, at=100.0):
    return fx.captured(fixture, 1, at), fx.captured(fixture, 2, at + 0.03)


def read(fixture, config=VITALS_CONFIG):
    first, last = burst(fixture)
    return read_screen(config, PROFILE, first, last, session_prefix="scr-test"), last


class ReadScreenTests(unittest.TestCase):
    def test_world_view_publishes_vitals_without_touching_other_fields(self):
        scene = world(health=13, food=7, armor=9)
        result, last = read(scene)
        plain, _ = read(scene, CONFIG)
        observation = result.observation
        vitals = observation.world.vitals
        self.assertEqual((vitals.health.value, vitals.food.value, vitals.air.value, vitals.armor.value),
                         (13, 7, 20, 9))
        self.assertIsNone(plain.observation.world.vitals)
        self.assertEqual(observation.problems, plain.observation.problems)
        self.assertEqual(dataclasses.replace(observation.world, vitals=None), plain.observation.world)
        engine = observation.to_engine()
        self.assertEqual(engine.metadata["vitals"], {"health": 13, "food": 7, "air": 20, "armor": 9,
                                                     "max_health": 20, "states": [],
                                                     "captured_at": last.captured_at})
        before = plain.observation.to_engine()
        self.assertNotIn("vitals", before.metadata)
        self.assertEqual(engine.reading, before.reading)
        self.assertEqual({k: v for k, v in engine.metadata.items() if k != "vitals"}, before.metadata)
        self.assertNotIn("vitals", jsonable(observation)["world"])  # interne, comme ``hotbar``
        self.assertEqual(jsonable(observation), jsonable(plain.observation))

    def test_vitals_problems_never_block(self):
        # Cœurs d'absorption : santé illisible, armure et air non conclus ; l'observation reste utilisable.
        result, _ = read(world(absorption=4))
        self.assertEqual(result.observation.problems, ())
        self.assertTrue(result.observation.world.vitals.problems)
        engine = result.observation.to_engine()
        self.assertEqual(engine.metadata["vitals"]["health"], None)
        self.assertEqual(engine.metadata["vitals"]["food"], 20)

    def test_no_bar_read_means_no_metadata_key(self):
        result, _ = read(fx.world_scene(SPEC))  # vue de jeu sans barres de survie (créatif, F1…)
        self.assertIsNotNone(result.observation.world.vitals)
        self.assertNotIn("vitals", result.observation.to_engine().metadata)

    def test_menu_view_reads_no_vitals(self):
        chest = fx.menu_scene(fx.chest_frame(rows=3, scale=2), SPEC)
        result, _ = read(with_vitals(chest))
        self.assertIsNot(result.observation.interface.value, Interface.WORLD)
        self.assertIsNone(result.observation.world.vitals)

    def test_config_rejects_another_type(self):
        with self.assertRaises(Uncertain):
            fx.reader_config(PROFILE, vitals={"heart/container": None})
        self.assertIsNone(CONFIG.vitals)


class ContextTests(unittest.TestCase):
    def bench(self):
        bench = fx.ReportBench(world(health=11, food=15))
        bench.adapter.config = VITALS_CONFIG
        return bench

    def test_context_keeps_the_last_seen_vitals_with_their_age(self):
        bench = self.bench()
        self.assertNotIn("vitals", bench.adapter.context())
        bench.read()
        seen = bench.adapter.context()["vitals"]
        self.assertEqual((seen["health"], seen["food"], seen["air"], seen["armor"]), (11, 15, 20, 0))
        self.assertEqual(seen["age_seconds"], 0.0)
        self.assertEqual(set(seen), {"health", "food", "air", "armor", "max_health", "states", "captured_at",
                                     "age_seconds"})
        bench.read(fx.inventory_frame(scale=2), advance=2.0)  # menu : HUD caché, dernière valeur vue avec son âge
        later = bench.adapter.context()["vitals"]
        self.assertEqual(later["health"], 11)
        self.assertEqual(later["captured_at"], seen["captured_at"])
        self.assertGreaterEqual(later["age_seconds"], 2.0)

    def test_without_sprites_the_context_is_unchanged(self):
        bench = fx.ReportBench(world())
        bench.read()
        self.assertNotIn("vitals", bench.adapter.context())


class ObserverWiringTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def pack(self):
        from PIL import Image
        pack = self.tmp / "pack"
        for name, sprite in vf.sprites().items():
            path = pack / sprite_path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            Image.fromarray(sprite, "RGBA").save(path)
        return pack

    def test_load_vitals_reads_the_resource_sprites(self):
        from runtime.screen_observer import load_vitals
        loaded = load_vitals(None, (self.pack(),))
        self.assertIsInstance(loaded, VitalsSprites)
        self.assertEqual(set(loaded.sprites), set(vf.sprites()))
        self.assertIsNone(load_vitals(None, (self.tmp / "absent",)))
        empty = self.tmp / "empty"
        empty.mkdir()
        self.assertIsNone(load_vitals(None, (empty,)))

    def test_build_screen_observer_wires_the_sprites(self):
        from runtime.screen_observer import build_screen_observer
        bench = fx.ReportBench(world(health=13))
        options = dict(source=bench, profile=PROFILE, font=fx.fictive_font(), reader_options=reader_options(PROFILE),
                       clock=bench.clock, sleep=bench.clock.advance, session_prefix="scr-x")
        observer = build_screen_observer(resource_sources=(self.pack(),), **options)
        self.assertIsInstance(observer.config.vitals, VitalsSprites)
        self.assertEqual(observer.observe().metadata["vitals"]["health"], 13)
        self.assertEqual(observer.context()["vitals"]["health"], 13)
        bare = build_screen_observer(**options)
        self.assertIsNone(bare.config.vitals)
        self.assertNotIn("vitals", bare.observe().metadata)


if __name__ == "__main__":
    unittest.main()
