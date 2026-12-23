"""BUT-06 : clé facultative ``water`` de la configuration (docs/eau-et-bateaux.md). Aucun jeu, aucune entrée."""

import json
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.state import Config, Uncertain, load_water
from minecraftia.water_config import DEFAULT_WATER, WaterSettings, parse_water

BASE = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))  # coordonnées fictives


def load(**extra):
    """``(Config, WaterSettings)`` lus du même fichier temporaire."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "config.json"
        path.write_text(json.dumps({**BASE, **extra}), encoding="utf-8")
        return Config.load(path), load_water(path)


class WaterConfigTests(unittest.TestCase):
    def test_a_configuration_without_water_stays_valid_with_eight_seconds(self):
        self.assertNotIn("water", BASE)
        _, water = load()
        self.assertEqual(water, DEFAULT_WATER)
        self.assertEqual(water.max_dive_seconds, 8)
        self.assertEqual(load_water(None), DEFAULT_WATER)
        self.assertEqual(load_water(ROOT / "absent.json"), DEFAULT_WATER)

    def test_an_empty_object_keeps_the_default(self):
        self.assertEqual(load(water={})[1], DEFAULT_WATER)

    def test_values_from_one_to_ten_are_accepted(self):
        for value in (1, 2.5, 8, 10):
            with self.subTest(value=value):
                self.assertEqual(load(water={"max_dive_seconds": value})[1].max_dive_seconds, value)

    def test_invalid_values_are_refused_at_load_with_the_name_of_the_key(self):
        for value in (0, 0.99, 10.01, 11, -1, 10 ** 400, True, False, "8", None, [8], float("nan"), float("inf")):
            with self.subTest(value=str(value)[:8]), self.assertRaisesRegex(Uncertain, "water.max_dive_seconds"):
                load(water={"max_dive_seconds": value})

    def test_unknown_keys_are_named(self):
        with self.assertRaisesRegex(Uncertain, "max_dive_second'"):
            load(water={"max_dive_second": 5})

    def test_water_must_be_an_object(self):
        for value in (None, 8, True, [], "8"):
            with self.subTest(value=value), self.assertRaisesRegex(Uncertain, "water doit être un objet"):
                load(water=value)

    def test_the_config_representation_is_unchanged(self):
        self.assertEqual(asdict(load(water={"max_dive_seconds": 3})[0]), asdict(load()[0]))

    def test_settings_built_in_code_are_validated_too(self):
        with self.assertRaises(Uncertain):
            WaterSettings(True)
        self.assertEqual(parse_water({"water": {"max_dive_seconds": 1}}), WaterSettings(1))


if __name__ == "__main__":
    unittest.main()
