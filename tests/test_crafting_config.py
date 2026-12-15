"""Lot E8.1 : clés facultatives ``crafting_tables`` et ``furnaces`` de la configuration (D4)."""

import json
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.state import Config, Uncertain

BASE = {"origin": [100.5, 65.0, 100.5], "base_min": [93, 62, 93], "base_max": [112, 70, 112], "radius": 20,
        "max_travel": 2, "dimension": "minecraft:overworld", "bed": [104, 65, 103],
        "chests": [[102, 65, 100], [106, 65, 100]]}


class CraftingConfigTests(unittest.TestCase):
    def load(self, **extra):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text(json.dumps({**BASE, **extra}), encoding="utf-8")
            return Config.load(path)

    def test_existing_configuration_is_unchanged_and_valid(self):
        config = self.load()
        self.assertEqual((config.crafting_tables, config.furnaces), ((), ()))
        self.assertEqual(config.chests, ((102, 65, 100), (106, 65, 100)))
        self.assertEqual(config.bed, (104, 65, 103))

    def test_blocks_are_read(self):
        config = self.load(crafting_tables=[[100, 65, 104]], furnaces=[[108, 65, 104], [109, 65, 104]])
        self.assertEqual(config.crafting_tables, ((100, 65, 104),))
        self.assertEqual(config.furnaces, ((108, 65, 104), (109, 65, 104)))
        self.assertEqual(asdict(config)["furnaces"], ((108, 65, 104), (109, 65, 104)))

    def test_invalid_blocks_are_refused(self):
        cases = {
            "non-list": {"furnaces": "x"},
            "dict": {"crafting_tables": {"a": 1}},
            "float": {"furnaces": [[108.5, 65, 104]]},
            "short": {"furnaces": [[108, 65]]},
            "outside the zone": {"crafting_tables": [[500, 65, 104]]},
            "duplicate table": {"crafting_tables": [[100, 65, 104], [100, 65, 104]]},
            "duplicate furnace": {"furnaces": [[100, 65, 104], [100, 65, 104]]},
            "table on a chest": {"crafting_tables": [[102, 65, 100]]},
            "furnace on the bed": {"furnaces": [[104, 65, 103]]},
            "table and furnace": {"crafting_tables": [[100, 65, 104]], "furnaces": [[100, 65, 104]]},
            "non finite": {"furnaces": [[None, 65, 104]]},
        }
        for name, extra in cases.items():
            with self.subTest(name), self.assertRaises(Uncertain):
                self.load(**extra)

    def test_blocks_without_bed(self):
        config = self.load(bed=None, furnaces=[[104, 65, 103]])
        self.assertEqual(config.furnaces, ((104, 65, 103),))


if __name__ == "__main__":
    unittest.main()
