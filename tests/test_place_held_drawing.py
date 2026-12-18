"""Objet tenu de ``place_block`` lu par le dessin de l'icône en vue de jeu (solution B, essai 10.100) : la barre lue
par ``read_hotbar`` avec le lecteur composite donne ``Held`` à ``block_place.held_from_hotbar`` et ``check_place`` ne
refuse plus ``held_unknown``. Trames synthétiques, simulation seulement."""

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_hotbar_icon_drawing as drawing  # noqa: E402,I001 - module de test voisin (sys.path ci-dessus)
from minecraftia.block_place import Held, PlacePermission, PlaceRefused, check_place, held_from_hotbar
from minecraftia.engine import Observation
from minecraftia.screen_icons import IconGeometry
from minecraftia.screen_identity import CompositeIconReader
from minecraftia.state import Reading

LOG, SCALE, STONE, learned = drawing.LOG, drawing.SCALE, drawing.STONE, drawing.learned


def composite(*items):
    return CompositeIconReader(IconGeometry(SCALE), learned=learned(*items))


class PlaceHeldByDrawingTests(unittest.TestCase):
    def hotbar(self, icons_reader):
        helper = drawing.TestHotbar()
        return helper.read(helper.frame(LOG), icons_reader)

    def test_held_item_comes_from_the_learned_drawing_through_the_composite_reader(self):
        self.assertEqual(held_from_hotbar(self.hotbar(composite(LOG))), Held(LOG, 4, 0))

    def test_unknown_drawing_keeps_the_placement_refused_without_input(self):
        self.assertIsNone(held_from_hotbar(self.hotbar(composite(STONE))))
        permission = PlacePermission(frozenset({LOG}), None, None, frozenset())
        reading = Reading((0.0, 64.0, 0.0), 0.0, 30.0, "minecraft:overworld", "jour", "jeu", True, False, None)
        before = Observation("fake", 1, reading, time.monotonic())
        with self.assertRaises(PlaceRefused) as caught:
            check_place((1, 64, 2), LOG, before, permission, held=held_from_hotbar(self.hotbar(composite(STONE))))
        self.assertEqual(caught.exception.code, "held_unknown")


if __name__ == "__main__":
    unittest.main()
