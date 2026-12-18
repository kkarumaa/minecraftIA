"""Formes de sélection des appuis de forme partielle (``block_shapes``, QP2b) et géométrie généralisée de la pose
(``ray_hit``, ``aim_box``, ``face_aim_point``, ``cells_on_segment``). Simulation seulement."""

import itertools
import unittest

from minecraftia import block_place as bp
from minecraftia import block_shapes as bs

DOOR = "minecraft:oak_door"
RIGHT_OF = {"north": "east", "east": "south", "south": "west", "west": "north"}
LEFT_OF = {value: key for key, value in RIGHT_OF.items()}


def door_state(facing="north", half="lower", hinge="left", open_="false", powered="false"):
    return {"facing": facing, "half": half, "hinge": hinge, "open": open_, "powered": powered}


def edge_side(shape):
    """Côté de la case contre lequel une boîte mince de 3/16 est plaquée (``None`` si elle ne l'est pas)."""
    x0, _, z0, x1, _, z1 = shape
    for side, test in (("west", x0 == 0 and x1 == 3 / 16), ("east", x0 == 13 / 16 and x1 == 1),
                       ("north", z0 == 0 and z1 == 3 / 16), ("south", z0 == 13 / 16 and z1 == 1)):
        if test:
            return side
    return None


class FamilyTests(unittest.TestCase):
    def test_families(self):
        cases = {DOOR: "door", "minecraft:iron_door": "door", "minecraft:waxed_copper_door": "door",
                 "minecraft:oak_trapdoor": "trapdoor", "minecraft:iron_trapdoor": "trapdoor",
                 "minecraft:birch_fence_gate": "fence_gate", "minecraft:stone_button": "button",
                 "minecraft:lever": "lever", "minecraft:anvil": "anvil", "minecraft:damaged_anvil": "anvil",
                 "minecraft:enchanting_table": "enchanting_table", "minecraft:stonecutter": "stonecutter",
                 "minecraft:red_bed": "bed"}
        for ident, name in cases.items():
            self.assertEqual(bs.family(ident), name, ident)
            self.assertTrue(bs.interactive(ident), ident)
        for ident in ("minecraft:stone", "minecraft:chest", "minecraft:oak_fence", "minecraft:oak_sign",
                      "minecraft:grindstone", "minecraft:oak_slab", "mymod:oak_door", "oak_door", None, 3):
            self.assertIsNone(bs.family(ident), ident)

    def test_every_shape_stays_inside_its_cell(self):
        for name, names in bs.PROPERTIES.items():
            ident = {"door": DOOR, "trapdoor": "minecraft:oak_trapdoor", "fence_gate": "minecraft:oak_fence_gate",
                     "button": "minecraft:stone_button", "lever": "minecraft:lever", "anvil": "minecraft:anvil",
                     "enchanting_table": "minecraft:enchanting_table", "stonecutter": "minecraft:stonecutter",
                     "bed": "minecraft:white_bed"}[name]
            keys = sorted(names)
            count = 0
            for values in itertools.product(*(bs.VALUES[key] for key in keys)):
                boxes = bs.outline(ident, dict(zip(keys, values, strict=True)))
                if boxes is None:  # moitié de porte « top » ou de trappe « upper » : valeurs d'une autre famille
                    continue
                count += 1
                for shape in boxes:
                    self.assertTrue(all(0 <= v <= 1 for v in shape), (ident, values))
                    self.assertTrue(all(shape[a] < shape[a + 3] for a in range(3)), (ident, values))
            self.assertGreater(count, 0, name)


class StateTests(unittest.TestCase):
    def test_a_shape_needs_the_exact_set_of_properties(self):
        self.assertIsNotNone(bs.outline(DOOR, door_state()))
        missing = door_state()
        del missing["hinge"]
        extra = {**door_state(), "waterlogged": "false"}
        for state in (None, {}, missing, extra, door_state(open_="yes"), door_state(facing="up"),
                      door_state(half="top"), "facing: north"):
            with self.subTest(state=state):
                self.assertIsNone(bs.outline(DOOR, state))

    def test_stateless_shapes_still_need_their_complete_state(self):
        self.assertEqual(bs.outline("minecraft:enchanting_table", {}), bs.ENCHANTING_TABLE)
        self.assertIsNone(bs.outline("minecraft:enchanting_table", None))
        self.assertIsNone(bs.outline("minecraft:enchanting_table", {"facing": "north"}))
        self.assertEqual(bs.outline("minecraft:stonecutter", {"facing": "east"}), bs.STONECUTTER)
        self.assertIsNone(bs.outline("minecraft:stonecutter", {}))
        self.assertEqual(bs.ENCHANTING_TABLE[0][4], 12 / 16)
        self.assertEqual(bs.STONECUTTER[0][4], 9 / 16)

    def test_uncovered_blocks_have_no_partial_shape(self):
        self.assertIsNone(bs.outline("minecraft:stone", {}))
        self.assertIsNone(bs.outline("mymod:door", door_state()))


class DoorTests(unittest.TestCase):
    def test_a_closed_door_lies_on_the_side_opposite_its_facing(self):
        for facing in bs.HORIZONTAL:
            (shape,) = bs.outline(DOOR, door_state(facing=facing))
            self.assertEqual(edge_side(shape), bp.OPPOSITE[facing], facing)
            for half in ("lower", "upper"):
                self.assertEqual(bs.outline(DOOR, door_state(facing=facing, half=half)), (shape,))

    def test_an_open_door_lies_on_its_hinge_side(self):
        for facing in bs.HORIZONTAL:
            for hinge, side in (("right", RIGHT_OF[facing]), ("left", LEFT_OF[facing])):
                (shape,) = bs.outline(DOOR, door_state(facing=facing, hinge=hinge, open_="true"))
                self.assertEqual(edge_side(shape), side, (facing, hinge))

    def test_powered_does_not_change_the_shape(self):
        self.assertEqual(bs.outline(DOOR, door_state(powered="true")), bs.outline(DOOR, door_state()))


class OtherFamilyTests(unittest.TestCase):
    def trapdoor(self, **values):
        state = {"facing": "north", "half": "bottom", "open": "false", "powered": "false", "waterlogged": "false"}
        return bs.outline("minecraft:spruce_trapdoor", {**state, **values})

    def test_trapdoor(self):
        self.assertEqual(self.trapdoor(), (bs.box(0, 0, 0, 16, 3, 16),))
        self.assertEqual(self.trapdoor(half="top"), (bs.box(0, 13, 0, 16, 16, 16),))
        self.assertEqual(self.trapdoor(open="true"), (bs.box(0, 0, 13, 16, 16, 16),))
        self.assertEqual(self.trapdoor(open="true", facing="east"), (bs.box(0, 0, 0, 3, 16, 16),))
        self.assertIsNone(self.trapdoor(half="lower"))

    def test_fence_gate_selection_ignores_open(self):
        state = {"facing": "east", "in_wall": "false", "open": "false", "powered": "false"}
        gate = "minecraft:oak_fence_gate"
        self.assertEqual(bs.outline(gate, state), (bs.box(6, 0, 0, 10, 16, 16),))
        self.assertEqual(bs.outline(gate, {**state, "open": "true"}), bs.outline(gate, state))
        self.assertEqual(bs.outline(gate, {**state, "facing": "south", "in_wall": "true"}),
                         (bs.box(0, 0, 6, 16, 13, 10),))

    def test_button_and_lever(self):
        button = "minecraft:oak_button"
        wall = {"face": "wall", "facing": "north", "powered": "false"}
        self.assertEqual(bs.outline(button, wall), (bs.box(5, 6, 14, 11, 10, 16),))
        self.assertEqual(bs.outline(button, {**wall, "powered": "true"}), (bs.box(5, 6, 15, 11, 10, 16),))
        self.assertEqual(bs.outline(button, {**wall, "face": "floor", "facing": "east"}),
                         (bs.box(6, 0, 5, 10, 2, 11),))
        lever = {"face": "ceiling", "facing": "north", "powered": "true"}
        self.assertEqual(bs.outline("minecraft:lever", lever), (bs.box(5, 10, 4, 11, 16, 12),))
        self.assertEqual(bs.outline("minecraft:lever", {**lever, "face": "wall", "facing": "west"}),
                         (bs.box(10, 4, 5, 16, 12, 11),))

    def test_anvil_is_composed_not_reduced_to_its_envelope(self):
        x_axis = bs.outline("minecraft:anvil", {"facing": "east"})
        self.assertEqual(len(x_axis), 4)
        self.assertEqual(x_axis[-1], bs.box(0, 10, 3, 16, 16, 13))
        self.assertEqual(bs.outline("minecraft:chipped_anvil", {"facing": "north"})[-1], bs.box(3, 10, 0, 13, 16, 16))

    def test_bed_legs_are_at_the_far_end_of_each_half(self):
        def legs(part):
            boxes = bs.outline("minecraft:blue_bed", {"facing": "north", "occupied": "false", "part": part})
            self.assertEqual(boxes[0], bs.box(0, 3, 0, 16, 9, 16))
            return {shape[2] for shape in boxes[1:]}
        self.assertEqual(legs("head"), {0.0})  # tête au nord : pieds au nord
        self.assertEqual(legs("foot"), {13 / 16})  # pied : pieds au sud


class GeometryTests(unittest.TestCase):
    def test_the_cube_behaviour_is_unchanged(self):
        eye = (0.5, 65.62, 0.5)
        yaw, pitch = bp.angles_to(eye, bp.face_aim_point((0, 63, 3), "up"))
        self.assertEqual(bp.ray_entry(eye, yaw, pitch, (0, 63, 3)), bp.ray_entry(eye, yaw, pitch, (0, 63, 3), bs.CUBE))
        self.assertEqual(bp.face_aim_point((0, 63, 3), "up", 0.0, bs.CUBE[0]), bp.face_aim_point((0, 63, 3), "up"))
        hit = bp.ray_hit(eye, yaw, pitch, (0, 63, 3))
        self.assertEqual((hit[0], hit[3]), ("up", 0))

    def test_the_face_of_the_real_box_is_aimed_and_hit(self):
        (shape,) = bs.outline(DOOR, door_state(facing="north"))  # fermée, plaquée au sud de la case
        point = bp.face_aim_point((0, 64, 4), "north", 0.0, shape)
        self.assertEqual(point, (0.5, 64.5, 4 + 13 / 16))
        eye = (0.5, 65.62, 1.5)
        yaw, pitch = bp.angles_to(eye, point)
        face, hit, edge, index = bp.ray_hit(eye, yaw, pitch, (0, 64, 4), (shape,))
        self.assertEqual((face, index), ("north", 0))
        self.assertAlmostEqual(hit[2], point[2])
        self.assertAlmostEqual(edge, 0.5, places=6)
        # contre le cube unité, le même regard entrerait par la face nord de la case, plus haut
        self.assertEqual(bp.ray_entry(eye, yaw, pitch, (0, 64, 4))[0], "north")
        self.assertLess(bp.ray_entry(eye, yaw, pitch, (0, 64, 4))[1][2], hit[2])

    def test_the_nearest_box_of_a_composed_shape_is_hit(self):
        anvil = bs.outline("minecraft:anvil", {"facing": "east"})
        self.assertEqual(bp.aim_box(anvil, "up"), 3)  # la tablette
        self.assertEqual(bp.aim_box(anvil, "down"), 0)  # le socle
        eye = (0.5, 66.0, -1.5)
        yaw, pitch = bp.angles_to(eye, bp.face_aim_point((0, 64, 0), "up", 0.0, anvil[3]))
        self.assertEqual(bp.ray_hit(eye, yaw, pitch, (0, 64, 0), anvil)[::3], ("up", 3))

    def test_a_ray_that_misses_the_thin_box_misses_the_block(self):
        (shape,) = bs.outline(DOOR, door_state(facing="north"))
        eye = (0.5, 65.62, 1.5)
        yaw, pitch = bp.angles_to(eye, (0.5, 63.9, 4.5))  # passe sous la porte, dans le sol
        self.assertIsNone(bp.ray_hit(eye, yaw, pitch, (0, 64, 4), (shape,)))
        self.assertIsNotNone(bp.ray_entry(eye, yaw, pitch, (0, 64, 4)))

    def test_cells_on_segment(self):
        self.assertEqual(bp.cells_on_segment((0.5, 0.5, 0.5), (2.5, 0.5, 0.5)), [(0, 0, 0), (1, 0, 0), (2, 0, 0)])
        self.assertEqual(bp.cells_on_segment((0.5, 0.5, 0.5), (0.5, 0.5, -1.5)), [(0, 0, 0), (0, 0, -1), (0, 0, -2)])
        diagonal = bp.cells_on_segment((0.2, 0.5, 0.2), (1.8, 0.5, 1.6))
        self.assertEqual(diagonal[0], (0, 0, 0))
        self.assertEqual(diagonal[-1], (1, 0, 1))
        self.assertEqual(len(diagonal), 3)  # par une case voisine, jamais en sautant un coin

    def test_support_use_needs_the_shape(self):
        self.assertIsNone(bp.support_use(DOOR))
        self.assertEqual(bp.support_use(DOOR, None, door_state()), "sneak")
        self.assertIsNone(bp.support_use(DOOR, None, {"facing": "north"}))
        # une famille couverte n'est jamais un appui plein, même déclarée dans ``supports``
        self.assertIsNone(bp.support_use(DOOR, SimpleSupports({DOOR})))
        self.assertEqual(bp.support_outline("minecraft:stone"), bs.CUBE)
        self.assertIsNone(bp.support_outline(DOOR))


class SimpleSupports:
    def __init__(self, supports):
        self.supports = frozenset(supports)


if __name__ == "__main__":
    unittest.main()
