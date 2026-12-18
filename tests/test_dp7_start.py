"""DP7 du déplacement : démarrage hors de l'origine (clé facultative ``start_anywhere``), **en simulation**."""

import json
import sys
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.engine import Engine, NotAtOrigin
from minecraftia.simulation import Simulation
from minecraftia.state import Config, Uncertain, allow_start_anywhere, start_anywhere

BASE = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))  # origine fictive (100.5, 65, 100.5)


def load(**extra):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "config.json"
        path.write_text(json.dumps({**BASE, **extra}), encoding="utf-8")
        return Config.load(path)


def started(config, position):
    backend = Simulation(config, "normal", lambda: False)
    backend.reading = replace(backend.reading, position=position)
    engine = Engine(config, backend)
    engine.observe()
    return engine


class ConfigTests(unittest.TestCase):
    def test_absent_or_false_keeps_the_origin_requirement(self):
        self.assertFalse(start_anywhere(load()))
        self.assertFalse(start_anywhere(load(start_anywhere=False)))
        self.assertTrue(start_anywhere(load(start_anywhere=True)))

    def test_invalid_values_are_refused_at_load(self):
        for value in ("true", 1, None, [True]):
            with self.subTest(value=value), self.assertRaisesRegex(Uncertain, "start_anywhere"):
                load(start_anywhere=value)

    def test_the_config_representation_is_unchanged(self):
        default, anywhere = load(), load(start_anywhere=True)
        self.assertEqual(asdict(anywhere), asdict(default))  # contexte de la manageuse, requêtes en attente
        self.assertNotIn("start_anywhere", asdict(anywhere))
        self.assertEqual(anywhere, default)
        self.assertFalse(start_anywhere(replace(anywhere, chests=anywhere.chests)))  # copie : comportement historique

    def test_allow_start_anywhere_validates(self):
        with self.assertRaises(Uncertain):
            allow_start_anywhere(load(), "yes")


class ZoneRadiusTests(unittest.TestCase):
    """Rayon de zone relevé à 64 (décision du joueur du 2026-12-18), boîte élargie en conséquence."""

    def wide(self, radius):
        x, y, z = BASE["origin"]
        return load(radius=radius, base_min=[x - 70, y - 10, z - 70], base_max=[x + 70, y + 10, z + 70])

    def test_up_to_64_is_accepted(self):
        for radius in (20, 21, 40, 64):
            with self.subTest(radius=radius):
                self.assertEqual(self.wide(radius).zone.radius, radius)

    def test_beyond_64_is_refused(self):
        for radius in (64.5, 65, 1000):
            with self.subTest(radius=radius), self.assertRaisesRegex(Uncertain, "Rayon ≤ 64"):
                self.wide(radius)


class StartTests(unittest.TestCase):
    OFF = (106.5, 65.0, 96.5)  # dans la zone, à plus de 0,02 bloc de l'origine

    def test_default_off_origin_is_refused(self):
        with self.assertRaises(NotAtOrigin):
            started(load(), self.OFF)

    def test_the_key_accepts_any_position_in_the_zone(self):
        engine = started(load(start_anywhere=True), self.OFF)
        self.assertTrue(engine.started)
        self.assertTrue(started(load(start_anywhere=True), (100.5, 65.0, 100.5)).started)  # l'origine reste admise

    def test_outside_the_zone_is_still_refused(self):
        config = load(start_anywhere=True)
        for position in ((130.5, 65.0, 100.5), (111.99, 65.0, 100.5)):  # hors rayon ; contre le bord de la boîte
            with self.subTest(position=position), self.assertRaises(Uncertain) as raised:
                started(config, position)
            self.assertNotIsInstance(raised.exception, NotAtOrigin)

    def test_the_origin_stays_the_centre_of_the_radius(self):
        config = load(start_anywhere=True)
        self.assertEqual(config.zone.origin, tuple(BASE["origin"]))


if __name__ == "__main__":
    unittest.main()
