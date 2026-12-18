"""Ligne « Targeted Entity » de F3 (docs/monde-survie.md S8, ajout additif ``F3Reading.target_entity``) : trames
fictives (police et formats fictifs des fixtures). Le format vanilla (en-tête « Targeted Entity » puis identifiant du
type d'entité sur la ligne suivante, colonne droite) est une hypothèse tirée du code de 1.20.6, à qualifier en jeu."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import screen_fixtures as fx
from minecraftia.screen_f3 import F3Format, F3State
from minecraftia.screen_observation import Quality
from test_screen_f3 import STANDARD, lines_frame, read

LEFT = STANDARD[1:]
BLOCK = ["Targeted Block: 12, 64, -4", "minecraft:stone"]


class TargetEntityTests(unittest.TestCase):
    def test_the_identifier_after_the_header_is_read(self):
        reading = read(lines_frame(LEFT, [*BLOCK, None, "Targeted Entity", "minecraft:zombie"]))
        self.assertIs(reading.state, F3State.OPEN)
        self.assertTrue(reading.target_entity.ok)
        self.assertEqual(reading.target_entity.value, "minecraft:zombie")
        self.assertNotIn("zombie", reading.target_entity.evidence)

    def test_other_fields_are_unchanged_by_the_entity_lines(self):
        plain = read(lines_frame(LEFT, BLOCK))
        with_entity = read(lines_frame(LEFT, [*BLOCK, None, "Targeted Entity", "minecraft:zombie"]))
        for name in ("position", "yaw", "pitch", "dimension", "target_block", "target_type", "state", "problems"):
            self.assertEqual(getattr(plain, name), getattr(with_entity, name), name)

    def test_no_header_with_a_readable_column_means_no_entity(self):
        reading = read(lines_frame(LEFT, BLOCK))
        self.assertTrue(reading.target_entity.ok)
        self.assertIsNone(reading.target_entity.value)

    def test_header_without_identifier_is_unreadable(self):
        for right in ([*BLOCK, "Targeted Entity"], [*BLOCK, "Targeted Entity", ("!", 10)],
                      [*BLOCK, "Targeted Entity", "zombie"]):
            with self.subTest(right=right):
                reading = read(lines_frame(LEFT, right))
                self.assertIs(reading.target_entity.quality, Quality.UNREADABLE)
                self.assertEqual(reading.target_block.value, (12, 64, -4))  # le bloc visé reste lu

    def test_duplicate_header_is_unreadable(self):
        right = [*BLOCK, "Targeted Entity", "minecraft:zombie", "Targeted Entity", "minecraft:pig"]
        self.assertIs(read(lines_frame(LEFT, right)).target_entity.quality, Quality.UNREADABLE)

    def test_unreadable_line_in_the_right_column_forbids_the_absence(self):
        reading = read(lines_frame(LEFT, [*BLOCK, ("!", 12)]))
        self.assertIs(reading.target_entity.quality, Quality.UNREADABLE)
        left_noise = read(lines_frame([*LEFT, ("!", 12)], BLOCK))  # côté gauche : ne concerne pas la colonne droite
        self.assertTrue(left_noise.target_entity.ok)
        self.assertIsNone(left_noise.target_entity.value)

    def test_reduced_debug_info_and_closed_f3_mask_the_entity(self):
        reduced = read(lines_frame([STANDARD[0]], []))
        self.assertIs(reduced.state, F3State.REDUCED)
        self.assertIs(reduced.target_entity.quality, Quality.MASKED)
        closed = read(fx.f3_variants()["f3_closed"])
        self.assertIs(closed.state, F3State.CLOSED)
        self.assertIs(closed.target_entity.quality, Quality.MASKED)

    def test_entity_in_the_wrong_column_is_not_taken(self):
        reading = read(lines_frame([*LEFT, "Targeted Entity", "minecraft:zombie"], BLOCK))
        self.assertNotEqual(reading.target_entity.value, "minecraft:zombie")

    def test_the_header_is_a_replaceable_format(self):
        fmt = F3Format(target_entity=r"Entity:")
        reading = read(lines_frame(LEFT, [*BLOCK, "Entity:", "minecraft:cow"]), format=fmt)
        self.assertEqual(reading.target_entity.value, "minecraft:cow")


if __name__ == "__main__":
    unittest.main()
