"""Poser contre un appui interactif de forme partielle (QP2b de docs/monde-poser.md), **en simulation** : le monde
simulé lance le rayon contre les boîtes de sélection réelles (``block_shapes``) et la lecture réduite rend les
propriétés d'état du bloc visé (``target_state``). Aucune entrée réelle."""

import math
import unittest
from types import SimpleNamespace

import test_block_place as tbp
from minecraftia import block_place as bp
from minecraftia import block_shapes as bs
from minecraftia.screen_observation import NOT_READ

DOOR = "minecraft:oak_door"
TARGET = (0, 64, 3)
DOOR_CELL = (0, 64, 4)


def door_state(**values):
    return {"facing": "north", "half": "lower", "hinge": "left", "open": "false", "powered": "false", **values}


class ShapeWorld(tbp.World):
    """``tbp.World`` dont les blocs listés dans ``states`` ont leur forme réelle ; ``show_state`` : la lecture réduite
    rend leurs propriétés (sinon le champ manque, comme pour une lecture sans propriétés)."""

    def __init__(self, blocks, states, show_state=True, **kwargs):
        super().__init__(blocks, **kwargs)
        self.states = dict(states)
        self.show_state = show_state
        self.use_effect = None  # rappel appelé à l'impulsion (porte basculée…)

    def boxes(self, cell):
        if cell in self.states:
            return bs.outline(self.blocks[cell], self.states[cell])
        return None

    def hit(self):
        eye = (self.position[0], self.position[1] + tbp.EYE, self.position[2])
        best = None
        for cell in self.blocks:
            entry = bp.ray_entry(eye, self.yaw, self.pitch, cell, self.boxes(cell))
            if entry is not None:
                distance = math.dist(eye, entry[1])
                if distance <= 20.0 and (best is None or distance < best[0]):
                    best = (distance, cell)
        return None if best is None else best[1]

    def track(self):
        reading = super().track()
        cell = self.hit() if self.track_ok else None
        state = NOT_READ
        if cell is not None and self.show_state:
            state = tbp.ok(dict(self.states.get(cell, {})))
        fields = {name: getattr(reading, name) for name in ("position", "yaw", "pitch", "target_block", "target_type",
                                                             "target_id")}
        return SimpleNamespace(**fields, target_state=state)

    def press_use(self, sneak=False):
        super().press_use(sneak)
        if self.use_effect is not None:
            self.use_effect(self)


def door_world(state=None, upper=True, **kwargs):
    """Sol de pierre, la case sous la cible retirée ; porte (moitié basse, et haute) au sud de la cible ; le joueur
    en (0,5 ; 64 ; 1,5) regarde vers le sud."""
    blocks = {(x, 63, z): tbp.STONE for x in range(-4, 5) for z in range(-4, 6)}
    del blocks[(0, 63, 3)]
    blocks[DOOR_CELL] = DOOR
    states = {DOOR_CELL: state or door_state()}
    if upper:
        blocks[(0, 65, 4)] = DOOR
        states[(0, 65, 4)] = {**(state or door_state()), "half": "upper"}
    kwargs.setdefault("position", (0.5, 64.0, 1.5))
    return ShapeWorld(blocks, states, **kwargs)


def door_terrain(known=None):
    """Seule la porte est un appui possible : les autres voisins de la cible sont connus vides ; ``known`` : cases
    connues en plus."""
    cells = {cell: tbp.FakeCell("empty") for cell in ((0, 63, 3), (-1, 64, 3), (1, 64, 3), (0, 65, 3))}
    cells.update(known or {})
    return tbp.FakeTerrain(cells)


class DoorSupportTests(unittest.TestCase):
    def test_a_closed_door_with_its_state_read_is_used_sneaking_against_its_real_face(self):
        world = door_world()
        result = tbp.run(world, TARGET, terrain=door_terrain())
        self.assertTrue(result.placed)
        self.assertEqual((result.support, result.face), (DOOR_CELL, "north"))
        self.assertTrue(result.sneaked)
        self.assertEqual(world.sneaks, [True])
        self.assertEqual(world.blocks[TARGET], tbp.STONE)
        # dernière visée : centre de la face nord de la boîte réelle (z = 4 + 13/16), entre les deux hauteurs d'yeux
        (shape,) = bs.outline(DOOR, door_state())
        mid = (bp.PlaceSettings().eye_height + bp.PlaceSettings().sneak_eye_height) / 2
        expected = bp.angles_to((0.5, 64.0 + mid, 1.5), bp.face_aim_point(DOOR_CELL, "north", 0.0, shape))
        self.assertAlmostEqual(world.look_calls[-1][1], expected[1], places=6)
        self.assertGreaterEqual(len(world.look_calls), 2)  # cube d'abord, forme réelle ensuite

    def test_a_door_known_from_the_map_is_aimed_between_the_eye_heights_from_the_start(self):
        world = door_world()
        result = tbp.run(world, TARGET, terrain=door_terrain({DOOR_CELL: tbp.FakeCell("solid", DOOR)}))
        self.assertTrue(result.placed)
        mid = (bp.PlaceSettings().eye_height + bp.PlaceSettings().sneak_eye_height) / 2
        first = bp.angles_to((0.5, 64.0 + mid, 1.5), bp.face_aim_point(DOOR_CELL, "north"))
        self.assertAlmostEqual(world.look_calls[0][1], first[1], places=6)

    def test_without_its_state_the_door_is_refused_before_any_use(self):
        world = door_world(show_state=False)
        with self.assertRaises(bp.PlaceRefused) as caught:
            tbp.run(world, TARGET, terrain=door_terrain())
        self.assertEqual(caught.exception.code, "support_shape_unknown")
        self.assertEqual(world.uses, 0)

    def test_an_incomplete_or_unexpected_state_is_refused(self):
        partial = door_state()
        del partial["hinge"]
        for state in (partial, {**door_state(), "waterlogged": "false"}, door_state(open="maybe")):
            with self.subTest(state=state):
                world = door_world()
                world.states[DOOR_CELL] = state  # la forme simulée reste celle de la porte fermée
                world.boxes = lambda cell, w=world: bs.outline(DOOR, door_state()) if cell == DOOR_CELL else None
                with self.assertRaises(bp.PlaceRefused) as caught:
                    tbp.run(world, TARGET, terrain=door_terrain())
                self.assertEqual(caught.exception.code, "support_shape_unknown")
                self.assertEqual(world.uses, 0)

    def test_an_open_door_seen_edge_on_offers_no_face_wide_enough(self):
        # ouverte, charnière à gauche (est) : plaquée contre le côté est, sa face nord n'a que 3/16 de large
        world = door_world(door_state(open="true"))
        with self.assertRaises(bp.PlaceRefused) as caught:
            tbp.run(world, TARGET, terrain=door_terrain())
        self.assertIn(caught.exception.code, ("face_ambiguous", "support_obstructed"))
        self.assertEqual(world.uses, 0)

    def test_without_a_sneak_key_the_door_is_refused(self):
        world = door_world()
        with self.assertRaises(bp.PlaceRefused) as caught:
            tbp.run(world, TARGET, terrain=door_terrain(), sneak_available=False)
        self.assertEqual(caught.exception.code, "sneak_unavailable")
        self.assertEqual(world.uses, 0)

    def test_a_low_ray_through_a_cell_known_solid_is_refused(self):
        # la case (0, 64, 2) n'est que sur le rayon accroupi ; la carte la dit pleine (F3 ne la voit pas debout)
        world = door_world()
        with self.assertRaises(bp.PlaceRefused) as caught:
            tbp.run(world, TARGET, terrain=door_terrain({(0, 64, 2): tbp.FakeCell("solid", tbp.STONE)}))
        self.assertEqual(caught.exception.code, "support_obstructed")
        self.assertEqual(world.uses, 0)
        # contrôle : la même pose sans cette case connue réussit
        self.assertTrue(tbp.run(door_world(), TARGET, terrain=door_terrain()).placed)


class ProofTests(unittest.TestCase):
    def test_a_door_that_changed_state_instead_of_receiving_the_block_is_not_a_proven_absence(self):
        world = door_world(mode="refuse")

        def toggle(w):
            w.states[DOOR_CELL] = door_state(powered="true")  # même forme, autre état : un effet a eu lieu
        world.use_effect = toggle
        with self.assertRaises(bp.PlaceUncertain) as caught:
            tbp.run(world, TARGET, terrain=door_terrain())
        self.assertNotIsInstance(caught.exception, bp.PlaceAbsent)
        self.assertEqual(caught.exception.code, "place_unproven")
        self.assertEqual(world.uses, 1)

    def test_an_unchanged_door_and_count_is_a_proven_absence(self):
        world = door_world(mode="refuse")
        with self.assertRaises(bp.PlaceAbsent) as caught:
            tbp.run(world, TARGET, terrain=door_terrain())
        self.assertEqual((caught.exception.support, caught.exception.face), (DOOR_CELL, "north"))
        self.assertEqual(world.uses, 1)


class FloorShapeTests(unittest.TestCase):
    """Appuis de forme partielle sous la cible, enfoncés dans le sol : le joueur se tient juste à côté."""

    def world(self, ident, state):
        blocks = {(x, 63, z): tbp.STONE for x in range(-4, 5) for z in range(-4, 6)}
        blocks[(0, 63, 3)] = ident
        return ShapeWorld(blocks, {(0, 63, 3): state}, position=(0.5, 64.0, 2.5))

    def terrain(self, ident):
        return tbp.FakeTerrain({(0, 63, 3): tbp.FakeCell("solid", ident)})

    def test_an_unknown_low_support_is_missed_by_the_cube_aim_and_refused_without_use(self):
        # la carte ne connaît pas la trappe : la visée du centre de la face du cube passe au-delà, sur le sol voisin
        state = {"facing": "north", "half": "bottom", "open": "false", "powered": "false", "waterlogged": "false"}
        world = self.world("minecraft:oak_trapdoor", state)
        with self.assertRaises(bp.PlaceRefused):
            tbp.run(world, TARGET, terrain=tbp.FakeTerrain({}))
        self.assertEqual(world.uses, 0)

    def test_on_a_closed_bottom_trapdoor_the_block_goes_above(self):
        state = {"facing": "north", "half": "bottom", "open": "false", "powered": "false", "waterlogged": "false"}
        world = self.world("minecraft:oak_trapdoor", state)
        result = tbp.run(world, TARGET, terrain=self.terrain("minecraft:oak_trapdoor"))
        self.assertTrue(result.placed)
        self.assertEqual((result.support, result.face, result.sneaked), ((0, 63, 3), "up", True))
        # visées : centre de la face du cube (manqué, sol voisin), centre de la case (trappe lue), face réelle
        mid = (bp.PlaceSettings().eye_height + bp.PlaceSettings().sneak_eye_height) / 2
        eye = (0.5, 64.0 + mid, 2.5)
        (shape,) = bs.outline("minecraft:oak_trapdoor", state)
        wanted = [bp.angles_to(eye, point) for point in (bp.face_aim_point((0, 63, 3), "up"), (0.5, 63.5, 3.5),
                                                          bp.face_aim_point((0, 63, 3), "up", 0.0, shape))]
        self.assertEqual(len(world.look_calls), 3)
        for (yaw, pitch), (want_yaw, want_pitch) in zip(world.look_calls, wanted, strict=True):
            self.assertAlmostEqual(pitch, want_pitch, places=6)
            self.assertAlmostEqual(yaw, want_yaw, places=6)

    def test_on_an_enchanting_table_and_a_bed(self):
        for ident, state in (("minecraft:enchanting_table", {}),
                             ("minecraft:red_bed", {"facing": "east", "occupied": "false", "part": "foot"})):
            with self.subTest(ident=ident):
                world = self.world(ident, state)
                result = tbp.run(world, TARGET, terrain=self.terrain(ident))
                self.assertTrue(result.placed)
                self.assertEqual((result.face, result.sneaked), ("up", True))


if __name__ == "__main__":
    unittest.main()
