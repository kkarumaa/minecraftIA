"""Distance des feuilles et regards d'une récolte d'arbre (``minecraftia.foliage``), et portée à la face."""

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.foliage import leaf_distance, rules_out, survey_angles
from minecraftia.harvest import REACH_MARGIN, block_reach, eye_distance
from minecraftia.screen_target import eye_position
from minecraftia.terrain import MIN_SEGMENT, direction, traversed

LEAF = (0, 70, 0)


class DistanceTests(unittest.TestCase):
    def test_only_a_valid_distance_is_read(self):
        self.assertEqual([leaf_distance(text) for text in ("distance: 3", "distance: 8", "facing: east", None)],
                         [3, None, None, None])

    def test_a_log_closer_than_the_distance_is_ruled_out(self):
        self.assertTrue(rules_out(2, LEAF, (1, 70, 0)))
        self.assertFalse(rules_out(1, LEAF, (1, 70, 0)))
        self.assertFalse(rules_out(2, LEAF, (2, 70, 0)))
        self.assertFalse(rules_out(7, LEAF, LEAF))
        self.assertTrue(rules_out(7, LEAF, (2, 72, 0)))
        self.assertFalse(rules_out(6, LEAF, (2, 72, 0)))  # au-delà de deux pas : seulement une distance de 7

    def test_nothing_is_concluded_across_air(self):
        self.assertFalse(rules_out(7, LEAF, (2, 70, 0), clear=lambda cell: True))
        self.assertTrue(rules_out(7, LEAF, (1, 70, 0), clear=lambda cell: True))  # contact direct


class AngleTests(unittest.TestCase):
    position = (0.5, 64.0, 0.5)

    def hit(self, cell, solid):
        eye = eye_position(self.position)
        angles = survey_angles(self.position, eye, cell, 0.0, lambda block: block in solid)
        if angles is None:
            return None
        return next((block for block, inside in traversed(eye, direction(*angles), 20.0)
                     if block in {*solid, cell} and inside >= MIN_SEGMENT / 2), None)  # arête frôlée : ignorée

    def test_the_center_then_a_free_face(self):
        self.assertEqual(self.hit((3, 66, 0), set()), (3, 66, 0))
        eye, turned = eye_position(self.position), 0
        for cell in ((3, 66, 1), (2, 68, 1), (4, 64, 3)):
            center = survey_angles(self.position, eye, cell, 0.0, lambda block: False)
            for solid in ((x, y, z) for x in range(5) for y in range(64, 69) for z in range(4)):
                if solid in (cell, (0, 64, 0), (0, 65, 0)):
                    continue
                angles = survey_angles(self.position, eye, cell, 0.0, lambda block, solid=solid: block == solid)
                if angles is not None:
                    turned += angles != center
                    self.assertEqual(self.hit(cell, {solid}), cell)
        self.assertGreater(turned, 0)  # centre masqué, face libre trouvée

    def test_a_cell_behind_a_wall_is_not_aimed_at(self):
        wall = {(2, y, z) for y in range(60, 72) for z in range(-6, 7)}
        self.assertIsNone(self.hit((3, 65, 0), wall))


class ReachTests(unittest.TestCase):
    def test_the_reach_goes_to_the_face(self):
        feet = (0.5, 64.0, 0.5)
        self.assertAlmostEqual(block_reach(feet, (0, 70, 0)), 70 - 65.62 + REACH_MARGIN)
        for block in ((4, 66, 2), (-3, 64, 1), (0, 70, 0)):
            self.assertLess(block_reach(feet, block), eye_distance(feet, block))
            self.assertTrue(math.isfinite(block_reach(feet, block)))


if __name__ == "__main__":
    unittest.main()
