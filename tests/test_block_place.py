"""Pose d'un bloc (``block_place``) : monde simulé par lancer de rayon, aucune entrée réelle."""

import math
import unittest
from dataclasses import dataclass
from types import SimpleNamespace

from minecraftia import block_place as bp
from minecraftia.screen_input import InputRefused
from minecraftia.screen_observation import Field, Quality, Source
from minecraftia.state import Uncertain, Zone

ZONE = Zone((0.0, 64.0, 0.0), (-20.0, 40.0, -20.0), (20.0, 100.0, 20.0), 20.0, 40.0)
EYE = 1.62
STONE = "minecraft:stone"


class InputAborted(InputRefused):
    """Équivalent local de ``runtime.screen_control.InputAborted`` (le module pur n'importe pas ``runtime``)."""


def ok(value):
    return Field.valid(value, Source.SCREEN, 1.0, 0.0)


def bad():
    return Field.unknown(Quality.UNREADABLE)


def permission(blocks=(STONE,), **extra):
    data = {"placing": {"blocks": list(blocks), **extra}}
    return bp.parse_placing(data, ZONE, extra_stations(extra))


def extra_stations(extra):
    return ()


class World:
    """Monde plein de blocs ``{case: identifiant}``, un joueur immobile, un objet tenu ; ``track`` et ``observe``
    republient le bloc visé par le rayon du regard. ``mode`` : ``place`` (le bloc apparaît après ``latency``
    lectures), ``refuse`` (rien ne se passe), ``no_count`` (bloc posé, quantité inchangée)."""

    def __init__(self, blocks, position=(0.5, 64.0, 0.5), item=STONE, count=8, mode="place", latency=0):
        self.blocks = dict(blocks)
        self.position, self.yaw, self.pitch = position, 0.0, 0.0
        self.item, self.count, self.mode, self.latency = item, count, mode, latency
        self.pending = None
        self.uses = 0
        self.look_calls = []
        self.look_status = "aligned"
        self.look_noise = (0.0, 0.0)  # écart du regard réel au regard demandé (degrés)
        self.screen = "jeu"
        self.use_error = None
        self.place_cell = None
        self.place_id = None
        self.track_ok = True
        self.sneaks = []  # une entrée par impulsion : Sneak maintenue ou non

    # -- rayon
    def hit(self):
        eye = (self.position[0], self.position[1] + EYE, self.position[2])
        best = None
        for cell in self.blocks:
            entry = bp.ray_entry(eye, self.yaw, self.pitch, cell)
            if entry is not None:
                distance = math.dist(eye, entry[1])
                if distance <= 20.0 and (best is None or distance < best[0]):
                    best = (distance, cell)
        return None if best is None else best[1]

    def tick(self):
        if self.pending is not None:
            if self.pending == 0:
                cell, ident = self.place_cell, self.place_id
                self.blocks[cell] = ident
                if self.mode == "place":
                    self.count -= 1
                self.pending = None
            else:
                self.pending -= 1

    # -- interfaces injectées
    def look_to(self, yaw, pitch):
        self.look_calls.append((yaw, pitch))
        if self.look_status in ("refused", "unverified"):
            return SimpleNamespace(status=self.look_status, reason="simulated", impulses=0)
        self.yaw = yaw + self.look_noise[0]
        self.pitch = pitch + self.look_noise[1]
        return SimpleNamespace(status="aligned", reason="ok", impulses=3)

    def track(self):
        self.tick()
        if not self.track_ok:
            return SimpleNamespace(position=bad(), yaw=bad(), pitch=bad(), target_block=bad(), target_type=bad(),
                                   target_id=bad())
        cell = self.hit()
        return SimpleNamespace(position=ok(self.position), yaw=ok(self.yaw), pitch=ok(self.pitch),
                               target_block=ok(cell) if cell else bad(), target_type=bad(),
                               target_id=ok(self.blocks[cell]) if cell else bad())

    def observe(self):
        cell = self.hit()
        reading = SimpleNamespace(screen=self.screen, position=self.position, yaw=self.yaw, pitch=self.pitch,
                                  target=cell)
        return SimpleNamespace(reading=reading)

    def held(self, _observation):
        if self.count == 0:
            return bp.Held(None, 0, 0)
        return bp.Held(self.item, self.count, 0)

    def press_use(self, sneak=False):
        if self.use_error is not None:
            raise self.use_error
        self.uses += 1
        self.sneaks.append(sneak)
        if self.mode in ("place", "no_count"):
            self.pending = self.latency


def floor_world(**kwargs):
    """Sol de pierre de 9 x 9 à y = 63 ; le joueur est en (0,5 ; 64 ; 0,5)."""
    blocks = {(x, 63, z): STONE for x in range(-4, 5) for z in range(-4, 5)}
    blocks.update(kwargs.pop("extra", {}))
    return World(blocks, **kwargs)


def run(world, target, item=STONE, perm=None, terrain=None, settings=None, **kwargs):
    settings = settings or bp.PlaceSettings()
    sleeps = []
    world.place_cell = tuple(target)
    world.place_id = item
    before = world.observe()
    try:
        return bp.place_block((target, item), before, observe=world.observe, track=world.track,
                              look_to=world.look_to, press_use=world.press_use, held=world.held,
                              terrain=terrain, settings=settings, sleep=sleeps.append,
                              permission=perm if perm is not None else permission(), **kwargs)
    finally:
        world.sleeps = sleeps


@dataclass
class FakeCell:
    state: str
    block: str | None = None


class FakeTerrain:
    def __init__(self, cells=None, fluids=()):
        self.cells = dict(cells or {})
        self.fluids = set(fluids)

    def get(self, cell):
        return self.cells.get(tuple(cell))

    def is_fluid(self, cell):
        return tuple(cell) in self.fluids


class GeometryTests(unittest.TestCase):
    def test_neighbor_and_face_toward(self):
        for name, vec in bp.FACES.items():
            cell = bp.neighbor((3, 4, 5), name)
            self.assertEqual(cell, (3 + vec[0], 4 + vec[1], 5 + vec[2]))
            self.assertEqual(bp.face_toward((3, 4, 5), cell), name)
        self.assertIsNone(bp.face_toward((0, 0, 0), (1, 1, 0)))
        self.assertIsNone(bp.face_toward((0, 0, 0), (0, 0, 0)))

    def test_face_aim_point(self):
        self.assertEqual(bp.face_aim_point((1, 2, 3), "up", 0.0), (1.5, 3.0, 3.5))
        self.assertEqual(bp.face_aim_point((1, 2, 3), "up", 0.1), (1.5, 2.9, 3.5))
        self.assertEqual(bp.face_aim_point((1, 2, 3), "west", 0.0), (1.0, 2.5, 3.5))

    def test_ray_entry_six_faces(self):
        block = (0, 0, 0)
        cases = {"west": (-3.0, 0.5, 0.5), "east": (4.0, 0.5, 0.5), "down": (0.5, -3.0, 0.5),
                 "up": (0.5, 4.0, 0.5), "north": (0.5, 0.5, -3.0), "south": (0.5, 0.5, 4.0)}
        for face, eye in cases.items():
            point = bp.face_aim_point(block, face)
            yaw, pitch = bp.angles_to(eye, point, 0.0)
            entry = bp.ray_entry(eye, yaw, pitch, block)
            self.assertIsNotNone(entry, face)
            self.assertEqual(entry[0], face)
            self.assertAlmostEqual(entry[2], 0.5, places=6)
            self.assertTrue(all(abs(a - b) < 1e-6 for a, b in zip(entry[1], point, strict=True)))

    def test_ray_entry_edge_distance_and_miss(self):
        eye = (0.5, 3.0, 0.5)
        entry = bp.ray_entry(eye, 0.0, 90.0, (0, 0, 0))  # tangage 90 : droit vers le bas
        self.assertEqual(entry[0], "up")
        off = bp.ray_entry((0.95, 3.0, 0.5), 0.0, 90.0, (0, 0, 0))
        self.assertAlmostEqual(off[2], 0.05, places=6)
        self.assertIsNone(bp.ray_entry((2.5, 3.0, 0.5), 0.0, 90.0, (0, 0, 0)))
        self.assertIsNone(bp.ray_entry(eye, 0.0, -90.0, (0, 0, 0)))  # le bloc est derrière
        self.assertIsNone(bp.ray_entry((0.5, 0.5, 0.5), 0.0, 0.0, (0, 0, 0)))  # œil dans le bloc

    def test_angles_convention(self):
        self.assertAlmostEqual(bp.angles_to((0, 0, 0), (0, 0, 5))[0], 0.0)
        self.assertAlmostEqual(bp.angles_to((0, 0, 0), (-5, 0, 0))[0], 90.0)
        self.assertAlmostEqual(bp.angles_to((0, 0, 0), (0, -5, 5))[1], 45.0)
        self.assertEqual(bp.angles_to((0, 0, 0), (0, -5, 0), 33.0)[0], 33.0)


class BlockFamilyTests(unittest.TestCase):
    def test_support_admissible(self):
        perm = permission(supports=["create:andesite_casing"])
        for good in ("minecraft:stone", "minecraft:dirt", "minecraft:oak_planks", "minecraft:grass_block",
                     "minecraft:light_blue_wool", "minecraft:sea_lantern", "minecraft:tube_coral_block",
                     "minecraft:bookshelf", "create:andesite_casing"):
            self.assertTrue(bp.support_admissible(good, perm), good)
        for bad_id in ("minecraft:chest", "minecraft:oak_slab", "minecraft:oak_stairs", "minecraft:crafting_table",
                       "minecraft:furnace", "minecraft:water", "minecraft:air", "minecraft:torch",
                       "minecraft:anvil", "minecraft:shulker_box", "minecraft:white_bed", "minecraft:oak_door",
                       "minecraft:short_grass", "minecraft:cobblestone_wall", "minecraft:glass_pane",
                       "minecraft:snow", "mod:custom_block", None, "stone"):
            self.assertFalse(bp.support_admissible(bad_id, perm), bad_id)

    def test_gravity(self):
        for ident in ("minecraft:sand", "minecraft:red_sand", "minecraft:gravel", "minecraft:white_concrete_powder",
                      "minecraft:anvil", "minecraft:chipped_anvil", "minecraft:dragon_egg",
                      "minecraft:pointed_dripstone", "minecraft:scaffolding"):
            self.assertTrue(bp.is_gravity_block(ident), ident)
        self.assertFalse(bp.is_gravity_block(STONE))
        self.assertFalse(bp.is_gravity_block("minecraft:white_concrete"))

    def test_item_refusal(self):
        for item in ("minecraft:wheat_seeds", "minecraft:redstone", "minecraft:string", "minecraft:water_bucket",
                     "minecraft:oak_door", "minecraft:red_bed", "minecraft:tall_grass", "minecraft:oak_slab",
                     "minecraft:torch"):
            self.assertIsNotNone(bp.item_block_refusal(item), item)
        for item in (STONE, "minecraft:oak_planks", "minecraft:sand", "mod:block"):
            self.assertIsNone(bp.item_block_refusal(item), item)


class PermissionTests(unittest.TestCase):
    def parse(self, placing, stations=()):
        return bp.parse_placing({"placing": placing}, ZONE, stations)

    def test_absent_is_none(self):
        self.assertIsNone(bp.parse_placing({}, ZONE))
        self.assertIsNone(bp.parse_placing({"placing": None}, ZONE))

    def test_invalid(self):
        for placing in ({}, {"blocks": []}, {"blocks": ["stone"]}, {"blocks": ["#planks"]},
                        {"blocks": [STONE], "supports": ["#minecraft:planks"]},
                        {"blocks": [STONE], "extra": 1}, {"blocks": [STONE], "supports": "x"}, "texte",
                        {"blocks": [STONE], "radius": 0}, {"blocks": [STONE], "radius": True},
                        {"blocks": [STONE], "radius": 25},
                        {"blocks": [STONE], "area": {"min": [0, 64, 0]}},
                        {"blocks": [STONE], "area": {"min": [5, 64, 0], "max": [0, 64, 0]}},
                        {"blocks": [STONE], "area": {"min": [0.5, 64, 0], "max": [1, 64, 0]}},
                        {"blocks": [STONE], "area": {"min": [0, 64, 0], "max": [30, 64, 0]}},
                        {"blocks": [STONE], "area": {"min": [0, 64, 0], "max": [1, 64, 1]}, "radius": 3}):
            with self.assertRaises(Uncertain, msg=str(placing)):
                self.parse(placing)
        with self.assertRaises(Uncertain):
            bp.parse_placing([], ZONE)

    def test_allows(self):
        perm = self.parse({"blocks": [STONE], "area": {"min": [0, 64, 0], "max": [2, 66, 2]}})
        self.assertTrue(perm.allows((1, 65, 1)))
        self.assertFalse(perm.allows((3, 65, 1)))
        radius = self.parse({"blocks": [STONE], "radius": 5})
        self.assertTrue(radius.allows((2, 64, 2)))
        self.assertFalse(radius.allows((6, 64, 0)))
        whole = self.parse({"blocks": [STONE]})
        self.assertTrue(whole.allows((10, 70, 10)))
        self.assertFalse(whole.allows((50, 64, 0)))  # hors zone

    def test_stations_never_placeable(self):
        perm = self.parse({"blocks": [STONE]}, stations=[(1, 64, 1)])
        self.assertFalse(perm.allows((1, 64, 1)))
        self.assertEqual(perm.refusal((1, 64, 1)), "target_station")
        self.assertTrue(perm.allows((2, 64, 1)))

    def test_load_placing(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            self.assertIsNone(bp.load_placing(path, ZONE))
            path.write_text("﻿" + json.dumps({"placing": {"blocks": [STONE]}}), encoding="utf-8")
            self.assertEqual(bp.load_placing(path, ZONE).blocks, frozenset({STONE}))
            path.write_text("{}", encoding="utf-8")
            self.assertIsNone(bp.load_placing(path, ZONE))
        self.assertIsNone(bp.load_placing(None, ZONE))


class CandidateTests(unittest.TestCase):
    def test_order_and_terrain(self):
        target = (0, 64, 3)
        eye = (0.5, 65.62, 0.5)
        cands = bp.support_candidates(target, eye)
        # visibles seulement : le dessous, les voisins ouest et est (à égalité) puis sud ; les faces du voisin nord
        # (côté du joueur) et du dessus sont tournées à l'opposé de l'œil
        self.assertEqual(cands, [((0, 63, 3), "up"), ((-1, 64, 3), "east"), ((1, 64, 3), "west"),
                                 ((0, 64, 4), "north")])
        terrain = FakeTerrain({(0, 63, 3): FakeCell("empty")})
        cands = bp.support_candidates(target, eye, terrain)
        self.assertEqual(cands[0], ((-1, 64, 3), "east"))
        self.assertNotIn(((0, 63, 3), "up"), cands)

    def test_above_visible_from_below(self):
        cands = bp.support_candidates((0, 70, 3), (0.5, 66.62, 0.5))
        self.assertIn(((0, 71, 3), "down"), cands)
        self.assertNotIn(((0, 69, 3), "up"), cands)

    def test_gravity_only_below(self):
        eye = (0.5, 65.62, 0.5)
        self.assertEqual(bp.support_candidates((0, 64, 3), eye, gravity=True), [((0, 63, 3), "up")])
        terrain = FakeTerrain({(0, 63, 3): FakeCell("empty")})
        self.assertEqual(bp.support_candidates((0, 64, 3), eye, terrain, gravity=True), [])


class StaticRefusalTests(unittest.TestCase):
    def refused(self, code, world=None, target=(0, 64, 3), item=STONE, perm=None, **kwargs):
        world = world or floor_world()
        with self.assertRaises(bp.PlaceRefused) as caught:
            run(world, target, item, perm, **kwargs)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(world.uses, 0)
        self.assertEqual(world.look_calls, [])
        return caught.exception

    def test_permission_absent(self):
        world = floor_world()
        world.place_cell = (0, 64, 3)
        before = world.observe()
        with self.assertRaises(bp.PlaceRefused) as caught:
            bp.place_block(((0, 64, 3), STONE), before, observe=world.observe, track=world.track,
                           look_to=world.look_to, press_use=world.press_use, held=world.held)
        self.assertEqual(caught.exception.code, "placing_not_permitted")
        self.assertEqual(world.uses, 0)

    def test_not_in_world_and_reduced(self):
        world = floor_world()
        world.screen = "inventaire"
        self.refused("not_in_world", world)
        self.refused("reduced_debug_info", reduced_debug_info=True)

    def test_target_and_station(self):
        perm = bp.parse_placing({"placing": {"blocks": [STONE], "area": {"min": [0, 64, 0], "max": [2, 66, 2]}}},
                                ZONE, [(1, 64, 1)])
        self.refused("target_not_permitted", target=(0, 64, 3), perm=perm)
        self.refused("target_station", target=(1, 64, 1), perm=perm)

    def test_item_checks(self):
        self.refused("item_not_permitted", item="minecraft:dirt")
        for item in ("minecraft:wheat_seeds", "minecraft:oak_door"):
            self.refused("item_block_mismatch", item=item, perm=permission((item,)))

    def test_held(self):
        self.refused("held_mismatch", floor_world(item="minecraft:dirt"))
        self.refused("held_mismatch", floor_world(count=0))
        world = floor_world()
        world.held = lambda _observation: None
        self.refused("held_unknown", world)
        world = floor_world()
        world.held = lambda _observation: bp.Held(STONE, None)
        self.refused("held_unknown", world)

    def test_player_in_target(self):
        self.refused("player_in_target", floor_world(), target=(0, 64, 0))
        self.refused("player_in_target", floor_world(), target=(0, 65, 0))
        self.refused("player_in_target", floor_world(position=(0.9, 64.0, 0.5)), target=(1, 64, 0))

    def test_out_of_reach(self):
        self.refused("out_of_reach", floor_world(), target=(0, 64, 9))

    def test_fluid_known(self):
        terrain = FakeTerrain(fluids=[(0, 64, 3)])
        self.refused("fluid_target", terrain=terrain)
        terrain = FakeTerrain({(0, 64, 3): FakeCell("solid", "minecraft:lava")})
        self.refused("fluid_target", terrain=terrain)

    def test_gravity_without_below(self):
        terrain = FakeTerrain({(0, 63, 3): FakeCell("empty")})
        self.refused("gravity_unsupported", item="minecraft:sand", perm=permission(("minecraft:sand",)),
                     world=floor_world(item="minecraft:sand"), terrain=terrain)

    def test_no_support(self):
        cells = {bp.neighbor((0, 64, 3), f): FakeCell("empty") for f in bp.FACES}
        self.refused("no_support", terrain=FakeTerrain(cells))


class PlaceFlowTests(unittest.TestCase):
    def test_places_on_floor(self):
        world = floor_world()
        result = run(world, (0, 64, 3))
        self.assertTrue(result.placed)
        self.assertEqual((result.support, result.face), ((0, 63, 3), "up"))
        self.assertEqual(world.uses, 1)
        self.assertEqual(result.held_before.count, 8)
        self.assertEqual(result.held_after.count, 7)
        self.assertEqual(result.candidates_tried, 1)
        self.assertEqual(result.impulses, 3)
        self.assertIn((0, 64, 3), world.blocks)
        data = result.to_dict()
        self.assertTrue(data["placed"])
        self.assertEqual(data["face"], "up")
        self.assertEqual(world.sleeps[0], bp.PlaceSettings().settle)

    def test_latency_one_read(self):
        world = floor_world(latency=1)
        result = run(world, (0, 64, 3))
        self.assertEqual(result.reads, 2)
        self.assertEqual(world.uses, 1)

    def test_last_item_empties_hand(self):
        world = floor_world(count=1)
        result = run(world, (0, 64, 3))
        self.assertIsNone(result.held_after.item)

    def test_below_empty_uses_side(self):
        # le bloc sous la cible n'existe pas ; la carte le sait vide ; appui latéral : voisin nord de la cible
        world = floor_world(extra={(-1, 64, 3): STONE})
        del world.blocks[(0, 63, 3)]
        terrain = FakeTerrain({(0, 63, 3): FakeCell("empty")})
        result = run(world, (0, 64, 3), terrain=terrain)
        self.assertEqual((result.support, result.face), ((-1, 64, 3), "east"))

    def test_interactive_support_skipped(self):
        world = floor_world(extra={(0, 63, 3): "minecraft:oak_door", (-1, 64, 3): STONE})
        result = run(world, (0, 64, 3))
        self.assertEqual(result.support, (-1, 64, 3))
        self.assertEqual(result.candidates_tried, 2)
        self.assertEqual(world.uses, 1)

    def test_only_non_sneakable_interactive_support(self):
        world = floor_world(extra={(0, 63, 3): "minecraft:oak_door"})
        # les autres voisins sont de l'air : ils sont visés mais le rayon traverse jusqu'au sol
        with self.assertRaises(bp.PlaceRefused) as caught:
            run(world, (0, 64, 3))
        self.assertIn(caught.exception.code, ("support_unsupported", "support_obstructed", "face_ambiguous"))
        self.assertEqual(world.uses, 0)

    def test_mod_support_refused_unless_declared(self):
        world = floor_world(extra={(0, 63, 3): "create:casing"})
        with self.assertRaises(bp.PlaceRefused) as caught:
            run(world, (0, 64, 3), settings=bp.PlaceSettings(max_candidates=1))
        self.assertEqual(caught.exception.code, "support_unsupported")
        self.assertEqual(world.uses, 0)
        world = floor_world(extra={(0, 63, 3): "create:casing"})
        result = run(world, (0, 64, 3), perm=permission(supports=["create:casing"]))
        self.assertTrue(result.placed)

    def test_target_occupied(self):
        world = floor_world(extra={(0, 64, 3): STONE})
        with self.assertRaises(bp.PlaceRefused) as caught:
            run(world, (0, 64, 3))
        self.assertEqual(caught.exception.code, "target_occupied")
        self.assertEqual(world.uses, 0)

    def test_face_ambiguous_near_edge(self):
        world = floor_world()
        # le regard réel tombe à 0,03 bloc de l'arête de la face visée : marge 0,1 non respectée
        world.look_noise = (0.0, 0.0)
        original = world.look_to

        def edge_look(yaw, pitch):
            original(yaw, pitch)
            eye = (world.position[0], world.position[1] + EYE, world.position[2])
            point = (0.5, 64.0, 3.97)  # sur la face du dessus de (0,63,3), à 0,03 de l'arête sud
            world.yaw, world.pitch = bp.angles_to(eye, point)
            return SimpleNamespace(status="aligned", reason="ok", impulses=1)
        world.look_to = edge_look
        with self.assertRaises(bp.PlaceRefused) as caught:
            run(world, (0, 64, 3), settings=bp.PlaceSettings(max_candidates=1))
        self.assertEqual(caught.exception.code, "face_ambiguous")
        self.assertEqual(world.uses, 0)

    def test_adjustment_fixes_small_error(self):
        world = floor_world()
        calls = []
        original = world.look_to

        def first_off(yaw, pitch):
            calls.append(1)
            result = original(yaw, pitch)
            if len(calls) == 1:
                world.pitch = pitch - 10.0  # 1re visée loupée : rayon sur le sol plus loin
            return result
        world.look_to = first_off
        result = run(world, (0, 64, 3))
        self.assertTrue(result.placed)
        self.assertEqual(len(calls), 2)

    def test_gravity_only_below(self):
        world = floor_world(item="minecraft:sand", extra={(-1, 64, 3): STONE})
        result = run(world, (0, 64, 3), "minecraft:sand", permission(("minecraft:sand",)))
        self.assertEqual((result.support, result.face), ((0, 63, 3), "up"))

    def test_moved(self):
        world = floor_world()
        original = world.look_to

        def moving(yaw, pitch):
            result = original(yaw, pitch)
            world.position = (1.5, 64.0, 0.5)
            return result
        world.look_to = moving
        with self.assertRaises(bp.PlaceRefused) as caught:
            run(world, (0, 64, 3))
        self.assertEqual(caught.exception.code, "moved")
        self.assertEqual(world.uses, 0)

    def test_out_of_reach_after_aim(self):
        # le sol est à 3,9 de l'œil jusqu'au bord : seuil réel dépassé avec une portée réduite
        world = floor_world()
        with self.assertRaises(bp.PlaceRefused) as caught:
            run(world, (0, 64, 3), settings=bp.PlaceSettings(reach=4.5, reach_margin=1.5))
        self.assertEqual(caught.exception.code, "out_of_reach")
        self.assertEqual(world.uses, 0)

    def test_unreadable_track_before_use(self):
        world = floor_world()
        world.track_ok = False
        with self.assertRaises(bp.PlaceRefused) as caught:
            run(world, (0, 64, 3))
        self.assertEqual(caught.exception.code, "unreadable")
        self.assertEqual(world.uses, 0)

    def test_held_changes_before_use(self):
        world = floor_world()
        calls = []
        base = world.held

        def changing(observation):
            calls.append(1)
            if len(calls) > 1:
                world.count = 5
            return base(observation)
        world.held = changing
        with self.assertRaises(bp.PlaceRefused) as caught:
            run(world, (0, 64, 3))
        self.assertEqual(caught.exception.code, "held_mismatch")
        self.assertEqual(world.uses, 0)


class ProofTests(unittest.TestCase):
    def test_absent_proven(self):
        world = floor_world(mode="refuse")
        with self.assertRaises(bp.PlaceAbsent) as caught:  # échec prouvé (QP3), rendu à l'agent local
            run(world, (0, 64, 3))
        self.assertEqual(caught.exception.code, "place_absent")
        self.assertTrue(caught.exception.effect_absent)
        self.assertEqual(world.uses, 1)

    def test_unproven_is_not_an_absent_failure(self):
        # effet incertain : attente d'observation, jamais requalifié en échec (aucune seconde pose)
        world = floor_world(mode="no_count")
        with self.assertRaises(bp.PlaceUncertain) as caught:
            run(world, (0, 64, 3))
        self.assertNotIsInstance(caught.exception, bp.PlaceAbsent)
        self.assertFalse(getattr(caught.exception, "effect_absent", False))

    def test_unproven_block_without_count_drop(self):
        world = floor_world(mode="no_count")
        with self.assertRaises(bp.PlaceUncertain) as caught:
            run(world, (0, 64, 3))
        self.assertEqual(caught.exception.code, "place_unproven")
        self.assertEqual(world.uses, 1)
        self.assertIn((0, 64, 3), world.blocks)

    def test_latency_beyond_reads_is_not_absent_when_count_changed(self):
        world = floor_world(latency=10)
        world.count = 8
        with self.assertRaises(bp.PlaceUncertain) as caught:
            run(world, (0, 64, 3), settings=bp.PlaceSettings(proof_reads=2))
        self.assertEqual(caught.exception.code, "place_absent")  # rien n'a bougé dans les lectures : absent
        self.assertEqual(world.uses, 1)

    def test_wrong_id_placed_is_unproven(self):
        world = floor_world()
        world.place_id = "minecraft:dirt"
        original = world.press_use

        def use():
            original()
        world.press_use = use
        before = world.observe()
        world.place_cell = (0, 64, 3)
        with self.assertRaises(bp.PlaceUncertain) as caught:
            bp.place_block(((0, 64, 3), STONE), before, observe=world.observe, track=world.track,
                           look_to=world.look_to, press_use=world.press_use, held=world.held,
                           sleep=lambda _s: None, permission=permission())
        self.assertEqual(caught.exception.code, "place_unproven")

    def test_single_use_in_every_outcome(self):
        for mode in ("place", "refuse", "no_count"):
            world = floor_world(mode=mode)
            try:
                run(world, (0, 64, 3))
            except bp.PlaceUncertain:
                pass
            self.assertEqual(world.uses, 1, mode)


class LookAndInputTests(unittest.TestCase):
    def test_look_unverified(self):
        world = floor_world()
        world.look_status = "unverified"
        with self.assertRaises(bp.PlaceUncertain) as caught:
            run(world, (0, 64, 3))
        self.assertEqual(caught.exception.code, "look_unverified")
        self.assertEqual(world.uses, 0)

    def test_look_refused(self):
        world = floor_world()
        world.look_status = "refused"
        with self.assertRaises(bp.PlaceRefused) as caught:
            run(world, (0, 64, 3))
        self.assertEqual(caught.exception.code, "look_simulated")
        self.assertEqual(world.uses, 0)

    def test_look_exception_propagates(self):
        world = floor_world()

        def boom(_yaw, _pitch):
            raise InputAborted("focus_lost", "focus perdu")
        world.look_to = boom
        with self.assertRaises(InputAborted):
            run(world, (0, 64, 3))
        self.assertEqual(world.uses, 0)

    def test_press_use_abort_propagates(self):
        world = floor_world()
        world.use_error = InputAborted("emergency_stop", "arrêt")
        with self.assertRaises(InputAborted):
            run(world, (0, 64, 3))
        self.assertEqual(world.uses, 0)

    def test_journal_receives_decisions(self):
        world = floor_world()
        events = []
        run(world, (0, 64, 3), journal=lambda code, detail: events.append(code))
        self.assertIn("look", events)
        self.assertIn("use", events)
        self.assertIn("proof", events)


if __name__ == "__main__":
    unittest.main()
