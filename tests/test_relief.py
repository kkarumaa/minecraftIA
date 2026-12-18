"""Lot A du déplacement : relief, blocs partiels, dangers, chute bornée, repli borné et itinéraires longs, **en
simulation** (cartes simulées, aucune fenêtre Minecraft, aucune entrée réelle)."""

import math
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import runtime.screen_control as screen_control
from runtime.screen_control import LookResult

from minecraftia import goals
from minecraftia.engine import Engine
from minecraftia.goals import run_goal
from minecraftia.interactions import near
from minecraftia.navigation import Action
from minecraftia.route import ROUTE_MAX_NODES, ROUTE_RADIUS, drop_clear, next_move
from minecraftia.screen_input import InputRefused
from minecraftia.screen_walk import (
    STANDING,
    Segment,
    SegmentResult,
    StepMonitor,
    check_rise,
    choose_mode,
    prove_step,
)
from minecraftia.state import Uncertain
from minecraftia.terrain import EMPTY, MAX_DROP, SOLID, TerrainMap, is_hazard, partial_height
from test_approach import GOAL, WalkingEnv
from test_engine_stations import StationCase
from test_goals import CHEST, IRON
from test_step_segment import StepSimulation
from test_walk_segment import CONFIG

STONE, MAGMA, SLAB, CARPET, BED = ("minecraft:stone", "minecraft:magma_block", "minecraft:oak_slab",
                                   "minecraft:white_carpet", "minecraft:red_bed")


def column(terrain, x, z, level, *, floor=STONE, body=None, clear=4):
    """Colonne connue : sol ``floor`` sous les pieds à ``level``, ``body`` (bloc partiel ou plein) dans la case des
    pieds, puis des cases vides jusqu'à ``level + clear - 1``."""
    terrain.observe((x, level - 2, z), SOLID, STONE, 0.0, "probe")
    terrain.observe((x, level - 1, z), SOLID, floor, 0.0, "probe")
    for y in range(level, level + clear):
        if y == level and body is not None:
            terrain.observe((x, y, z), SOLID, body, 0.0, "probe")
        else:
            terrain.observe((x, y, z), EMPTY, None, 0.0, "probe")


def world(levels, x_range, z_range, special=None):
    terrain = TerrainMap()
    for x in x_range:
        for z in z_range:
            column(terrain, x, z, levels(x, z), **(special or {}).get((x, z), {}))
    return terrain


# -- carte : blocs partiels, dangers, feuillages ---------------------------------------------------------------------

class BlockKindTests(unittest.TestCase):
    def test_partial_heights_by_identifier(self):
        self.assertEqual(partial_height(SLAB), (0.5, 1.0))
        self.assertEqual(partial_height("somemod:marble_slab"), (0.5, 1.0))  # suffixe, quel que soit l'espace de noms
        self.assertEqual(partial_height(CARPET), (1 / 16, 1 / 16))
        self.assertEqual(partial_height("minecraft:moss_carpet"), (1 / 16, 1 / 16))
        self.assertEqual(partial_height(BED), (9 / 16, 9 / 16))
        self.assertEqual(partial_height("minecraft:snow"), (0.0, 7 / 8))
        for full in ("minecraft:snow_block", STONE, "minecraft:oak_leaves", "somemod:unknown", None, ""):
            with self.subTest(full=full):
                self.assertIsNone(partial_height(full))  # inconnu : plein

    def test_hazards(self):
        for block in (MAGMA, "minecraft:cactus", "minecraft:sweet_berry_bush", "minecraft:powder_snow",
                      "minecraft:campfire", "minecraft:pointed_dripstone", "minecraft:fire"):
            self.assertTrue(is_hazard(block), block)
        self.assertFalse(is_hazard(STONE))
        self.assertFalse(is_hazard(None))


class ClassifyTests(unittest.TestCase):
    def test_a_low_partial_block_in_the_body_is_ground(self):
        terrain = TerrainMap()
        column(terrain, 0, 0, 64, body=CARPET)
        self.assertEqual(terrain.classify((0, 64, 0)), "walkable")
        column(terrain, 1, 0, 64, body=BED)
        self.assertEqual(terrain.classify((1, 64, 0)), "walkable")
        column(terrain, 2, 0, 64, body=CARPET, clear=2)  # case y + 2 inconnue : la tête y dépasse
        self.assertEqual(terrain.classify((2, 64, 0)), "unknown")
        column(terrain, 3, 0, 64, body=BED, clear=2)
        terrain.observe((3, 66, 0), SOLID, STONE, 0.0, "probe")  # plafond bas : la tête bute
        self.assertEqual(terrain.classify((3, 64, 0)), "blocked")

    def test_a_slab_of_unknown_height_is_unknown_never_a_wall_nor_a_floor(self):
        terrain = TerrainMap()
        column(terrain, 0, 0, 64, body=SLAB)
        self.assertEqual(terrain.classify((0, 64, 0)), "unknown")
        column(terrain, 1, 0, 64, floor=SLAB)  # dalle sous les pieds : haute (sol à y) ou basse (sol à y - 0,5)
        self.assertEqual(terrain.classify((1, 64, 0)), "unknown")
        column(terrain, 2, 0, 64, body="somemod:unknown_block")  # identifiant inconnu : plein
        self.assertEqual(terrain.classify((2, 64, 0)), "blocked")
        column(terrain, 3, 0, 64, clear=1)
        terrain.observe((3, 65, 0), SOLID, SLAB, 0.0, "probe")  # dalle à la tête : obstacle
        self.assertEqual(terrain.classify((3, 64, 0)), "blocked")

    def test_a_ray_over_a_partial_block_is_not_a_contradiction(self):
        terrain = TerrainMap()
        column(terrain, 0, 0, 64, body=CARPET)
        self.assertEqual(terrain.observe((0, 64, 0), EMPTY, None, 1.0, "probe"), "kept")
        self.assertEqual(terrain.get((0, 64, 0)).contradictions, 0)
        self.assertEqual(terrain.classify((0, 64, 0)), "walkable")
        column(terrain, 1, 0, 64)
        terrain.observe((1, 63, 0), SOLID, STONE, 0.0, "probe")
        self.assertEqual(terrain.observe((1, 63, 0), EMPTY, None, 1.0, "probe"), "doubtful")  # bloc plein : douteux

    def test_hazards_are_never_ground_nor_crossed(self):
        terrain = TerrainMap()
        column(terrain, 0, 0, 64, floor=MAGMA)
        column(terrain, 1, 0, 64, body="minecraft:sweet_berry_bush")
        column(terrain, 2, 0, 64)
        terrain.observe((2, 65, 0), SOLID, "minecraft:cactus", 0.0, "probe")
        column(terrain, 3, 0, 64, floor=MAGMA)
        terrain.observe((3, 63, 0), EMPTY, None, 1.0, "probe")  # douteux : reste un danger
        for x in range(4):
            with self.subTest(x=x):
                self.assertEqual(terrain.classify((x, 64, 0)), "hazard")

    def test_leaves_are_a_wall_at_body_height_and_ground_below_the_feet(self):
        terrain = TerrainMap()
        column(terrain, 0, 0, 64, body="minecraft:oak_leaves")
        self.assertEqual(terrain.classify((0, 64, 0)), "blocked")
        column(terrain, 1, 0, 64, floor="minecraft:oak_leaves")
        self.assertEqual(terrain.classify((1, 64, 0)), "walkable")


class ChooseModeTests(unittest.TestCase):
    def test_a_hazard_on_the_path_is_refused_first(self):
        terrain = world(lambda x, z: 64, range(-1, 2), range(0, 9), {(0, 3): {"floor": MAGMA}})
        del terrain.cells[(0, 64, 5)]  # case inconnue plus loin : le danger l'emporte
        with self.assertRaisesRegex(Uncertain, "hazard_on_path"):
            choose_mode(terrain, (0.5, 64.0, 0.5), (0.5, 6.5))

    def test_carpets_and_a_bed_on_the_path_keep_the_standing_mode(self):
        special = {(0, 3): {"body": CARPET}, (0, 4): {"body": BED}}
        terrain = world(lambda x, z: 64, range(-1, 2), range(0, 9), special)
        self.assertEqual(choose_mode(terrain, (0.5, 64.0, 0.5), (0.5, 6.5)), STANDING)

    def test_a_slab_on_the_path_is_unknown_ground(self):
        terrain = world(lambda x, z: 64, range(-1, 2), range(0, 9), {(0, 3): {"body": SLAB}})
        with self.assertRaisesRegex(Uncertain, "unknown_ground"):
            choose_mode(terrain, (0.5, 64.0, 0.5), (0.5, 6.5))

    def test_start_from_a_partial_block(self):
        terrain = world(lambda x, z: 64, range(-1, 2), range(0, 9), {(0, 0): {"body": BED}})
        self.assertEqual(choose_mode(terrain, (0.5, 64.5625, 0.5), (0.5, 4.5)), STANDING)  # lit : hauteur connue
        slab = world(lambda x, z: 64, range(-1, 2), range(0, 9), {(0, 0): {"body": SLAB}})
        with self.assertRaisesRegex(Uncertain, "unknown_ground"):  # dalle : hauteur inconnue, accroupi
            choose_mode(slab, (0.5, 64.5, 0.5), (0.5, 4.5))


# -- chute bornée : surveillance, preuve, moteur, backend ------------------------------------------------------------

START = (100.5, 65.0, 100.5)


def reading(progress, dy, at):
    position = (START[0], START[1] + dy, START[2] - progress)
    return SimpleNamespace(usable=True, position=SimpleNamespace(value=position), yaw=SimpleNamespace(value=180.0),
                           captured_at=at)


class DropTests(unittest.TestCase):
    def test_rise_bounds(self):
        self.assertEqual(MAX_DROP, 3)
        for rise in (1, -1, -2, -3):
            self.assertEqual(check_rise(rise), rise)
        with self.assertRaisesRegex(Uncertain, "drop_too_high"):
            check_rise(-4)
        for rise in (0, 2, 1.0):
            with self.assertRaises(Uncertain):
                check_rise(rise)
        with self.assertRaisesRegex(Uncertain, "drop_too_high"):
            StepMonitor(Segment(START, (100.5, 99.5), STANDING), -4, 0.0)

    def test_the_monitor_accepts_the_planned_drop_height_only(self):
        seg = Segment(START, (100.5, 99.5), STANDING)
        monitor = StepMonitor(seg, -2, 0.0)
        self.assertEqual(monitor.step(reading(0.3, -1.6, 0.1), 0.1), {"forward"})  # chute en cours : admise
        self.assertIsNone(monitor.reason)
        monitor = StepMonitor(seg, -2, 0.0)
        monitor.step(reading(0.3, -2.3, 0.1), 0.1)
        self.assertEqual(monitor.reason, "y_changed")
        monitor = StepMonitor(seg, -1, 0.0)
        monitor.step(reading(0.3, -1.6, 0.1), 0.1)
        self.assertEqual(monitor.reason, "y_changed")  # descente d'un bloc : comportement inchangé

    def test_proof_of_a_two_block_drop(self):
        seg = Segment(START, (100.5, 99.5), STANDING)
        self.assertEqual(prove_step(seg, -2, "arrived", (100.5, 63.0, 99.6)).status, "proven")
        self.assertEqual(prove_step(seg, -2, "arrived", (100.5, 64.0, 99.6)).status, "uncertain")  # pas assez bas
        self.assertEqual(prove_step(seg, -2, "arrived", (100.5, 62.0, 99.6)).status, "uncertain")  # trop bas
        self.assertEqual(prove_step(seg, -2, "arrived", (100.5, 65.0, 100.3)).status, "stopped")
        with self.assertRaisesRegex(Uncertain, "drop_too_high"):
            prove_step(seg, -4, "arrived", (100.5, 61.0, 99.6))
        self.assertEqual(prove_step(seg, -3, "arrived", (100.5, 62.0, 99.6)).status, "proven")  # chute de 3 (MAX_DROP)

    def test_drop_clear_on_the_map(self):
        terrain = TerrainMap()
        column(terrain, 0, 0, 65)
        column(terrain, 0, -1, 63, clear=5)  # 63 à 67 vides
        self.assertIsNone(drop_clear(terrain, (0, 65, 0), (0, 63, -1)))
        self.assertEqual(drop_clear(terrain, (0, 65, 0), (0, 61, -1)), "drop_too_high")
        partial = TerrainMap()
        column(partial, 0, 0, 65)
        column(partial, 0, -1, 63, clear=2)  # case de chute (0, 65, -1) inconnue
        self.assertEqual(drop_clear(partial, (0, 65, 0), (0, 63, -1)), "unknown_ground")
        hazard = TerrainMap()
        column(hazard, 0, -1, 63, floor=MAGMA, clear=5)
        self.assertEqual(drop_clear(hazard, (0, 65, 0), (0, 63, -1)), "hazard_on_path")


class EngineDropTests(unittest.TestCase):
    def propose(self, to):
        backend = StepSimulation(CONFIG, "normal", lambda: False)
        eng = Engine(CONFIG, backend)
        return eng.propose("step_segment", {"to": list(to)}, eng.observe(), internal=True), backend

    def test_a_two_block_drop_is_admitted(self):
        result, backend = self.propose((100, 63, 99))
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(backend.steps, [(100.5, 63.0, 99.5)])

    def test_beyond_the_bound_is_refused_without_input(self):
        for to, reason in (((100, 61, 99), "drop_too_high"), ((100, 67, 99), "")):
            with self.subTest(to=to):
                result, backend = self.propose(to)
                self.assertEqual(result["status"], "refused")
                self.assertIn(reason, result["reason"])
                self.assertEqual(backend.steps, [])


class FakeWalker:
    calls, result = [], None

    def __init__(self, inputs, tracker, *, calibration, terrain):
        pass

    def step(self, end, rise):
        FakeWalker.calls.append((end, rise))
        return FakeWalker.result


class ScreenDropTests(StationCase):
    def setUp(self):
        self.build(tables=())
        self.control.internal = frozenset({"walk_segment", "step_segment"})
        self.control.look_by = lambda to: LookResult("aligned", "", 1, to)
        self.control.calibration = lambda: None
        FakeWalker.calls = []
        original = screen_control.ScreenWalker
        screen_control.ScreenWalker = FakeWalker
        self.addCleanup(setattr, screen_control, "ScreenWalker", original)

    def drop(self, depth, *, mapped=True):
        before = self.engine.observe()
        x, y, z = before.reading.position
        feet, cx, cz = round(y), math.floor(x), math.floor(z)
        if mapped:
            column(self.control.terrain, cx, cz, feet)
            column(self.control.terrain, cx, cz - 1, feet - depth, clear=depth + 3)
        FakeWalker.result = SegmentResult("proven", "arrived", (x, y, z), (x, z - 1), (x, y - depth, z - 0.6),
                                          STANDING)
        self.control.execute(Action("step_segment", target=(cx + 0.5, float(feet - depth), cz - 0.5)), before)

    def test_a_proven_two_block_drop_is_walked(self):
        self.drop(2)
        self.assertEqual(FakeWalker.calls[-1][1], -2)

    def test_an_unproven_drop_is_refused_before_any_input(self):
        with self.assertRaises(InputRefused) as raised:
            self.drop(2, mapped=False)
        self.assertEqual(raised.exception.code, "drop_unproven")
        with self.assertRaises(InputRefused):
            self.drop(4)
        self.assertEqual(FakeWalker.calls, [])

    def test_a_proven_three_block_drop_is_walked(self):
        self.drop(3)
        self.assertEqual(FakeWalker.calls[-1][1], -3)


# -- itinéraire : escaliers, chutes, dangers, dalles, longueur ---------------------------------------------------------

FEET = 65


def staircase(x, z):
    """Monte de trois blocs (x = 70 à 72), plateau, descend par une chute de 2 puis d'un bloc (x = 81, 82)."""
    if x < 70:
        return FEET
    if x <= 72:
        return FEET + 1 + (x - 70)
    if x <= 80:
        return FEET + 3
    return FEET + 1 if x == 81 else FEET


class RouteReliefTests(unittest.TestCase):
    BLOCK = (102, FEET, 100)

    def follow(self, terrain, start, block, limit=40):
        """Suit l'itinéraire pas à pas (arrivée exacte) ; rend la liste des pas."""
        position, moves = start, []
        for _ in range(limit):
            centre = (position[0], position[1], position[2])
            if near(SimpleNamespace(position=centre), block):
                return moves, position
            name, to = next_move(terrain, position, block)
            moves.append((name, tuple(to)))
            position = ((to[0] + 0.5, position[1], to[1] + 0.5) if name == "walk_segment"
                        else (to[0] + 0.5, float(to[1]), to[2] + 0.5))
        self.fail(f"Itinéraire non terminé : {moves}")

    def test_a_natural_staircase_up_and_down_is_chained(self):
        terrain = world(staircase, range(60, 110), range(95, 106))
        moves, position = self.follow(terrain, (60.5, float(FEET), 100.5), self.BLOCK)
        steps = [to for name, to in moves if name == "step_segment"]
        self.assertEqual([to[1] for to in steps], [66, 67, 68, 66, 65], moves)  # montée 3 x 1, chute 2 puis 1
        self.assertEqual(position[1], FEET)

    def test_a_drop_beyond_the_bound_is_never_planned(self):
        cliff = world(lambda x, z: FEET + 4 if x <= 80 else FEET, range(70, 110), range(95, 106))
        with self.assertRaisesRegex(Uncertain, "no_route"):
            next_move(cliff, (75.5, float(FEET + 4), 100.5), self.BLOCK)

    def test_a_three_block_drop_is_planned(self):
        cliff = world(lambda x, z: FEET + 3 if x <= 80 else FEET, range(70, 110), range(95, 106))
        moves, position = self.follow(cliff, (75.5, float(FEET + 3), 100.5), self.BLOCK)
        self.assertIn(FEET, [to[1] for name, to in moves if name == "step_segment"], moves)
        self.assertEqual(position[1], FEET)

    def test_a_drop_into_unknown_fall_cells_is_not_planned(self):
        terrain = world(lambda x, z: FEET + 2 if x <= 80 else FEET, range(70, 110), range(95, 106))
        for z in range(95, 106):
            del terrain.cells[(81, FEET + 2, z)]  # case traversée en tombant : inconnue
        move = next_move(terrain, (80.5, float(FEET + 2), 100.5), self.BLOCK)
        self.assertNotEqual(move[0], "step_segment")

    def test_a_hazard_strip_is_walked_around(self):
        special = {(96, z): {"floor": MAGMA} for z in range(93, 108) if z != 104}
        terrain = world(lambda x, z: FEET, range(88, 110), range(92, 109), special)
        moves, _ = self.follow(terrain, (90.5, float(FEET), 100.5), self.BLOCK)
        crossed = [to for name, to in moves if name == "walk_segment"]
        self.assertTrue(crossed)
        for _name, to in moves:  # aucune arrivée ni aucun passage sur le magma
            self.assertNotIn((to[0], to[-1]), special)

    def test_a_line_of_slabs_is_not_a_wall(self):
        special = {(96, z): {"body": SLAB} for z in range(92, 109)}
        terrain = world(lambda x, z: FEET, range(88, 110), range(92, 109), special)
        name, to = next_move(terrain, (90.5, float(FEET), 100.5), self.BLOCK)
        self.assertEqual((name, to[1]), ("walk_segment", 100))  # tout droit, sans détour
        walls = {(96, z): {"body": STONE} for z in range(92, 109)}
        closed = world(lambda x, z: FEET, range(88, 110), range(92, 109), walls)
        with self.assertRaisesRegex(Uncertain, "no_route"):  # un vrai mur continu dans la zone : aucun passage
            next_move(closed, (90.5, float(FEET), 100.5), self.BLOCK, steps=False,
                      contains=lambda point: 92 <= point[2] <= 109)  # sans marche : pas de montée sur le mur

    def test_long_routes_fit_a_zone_of_32_to_64_blocks(self):
        self.assertGreaterEqual(ROUTE_RADIUS, 64)
        self.assertGreaterEqual(ROUTE_MAX_NODES, 20_000)
        terrain = world(staircase, range(50, 112), range(85, 116))
        for x in range(85, 90):  # un mur à contourner en plus du relief
            for z in range(88, 112):
                terrain.observe((x, FEET, z), SOLID, STONE, 0.0, "probe")
        started = time.perf_counter()
        name, _ = next_move(terrain, (55.5, float(FEET), 100.5), self.BLOCK)
        elapsed = time.perf_counter() - started
        self.assertEqual(name, "walk_segment")
        self.assertLess(elapsed, 0.5)
        moves, _ = self.follow(terrain, (55.5, float(FEET), 100.5), self.BLOCK)
        self.assertGreaterEqual(math.dist((55.5, 100.5), (102.5, 100.5)), 40)
        self.assertIn("step_segment", [name for name, _ in moves])


# -- buts de bout en bout : relief, dangers, écarts, repli borné ------------------------------------------------------

class ReliefEnv(WalkingEnv):
    """Monde en relief simulé : ``levels(x, z)`` donne la hauteur des pieds de chaque colonne ; ``floors`` et
    ``bodies`` des blocs particuliers. La carte se découvre autour du joueur (rayon ``sight``) à chaque lecture, comme
    les sondes d'un balayage. ``walk_segment`` avance jusqu'à l'arrivée ou s'arrête avant une colonne d'une autre
    hauteur (mur, ou bord retenu accroupi) ou dangereuse ; ``step_segment`` monte d'un bloc ou descend de
    ``MAX_DROP`` au plus vers la colonne voisine. ``land`` : décalage ``(dx, dz)`` ajouté aux ``n`` premières
    arrivées ; ``fraction`` : part du tronçon parcourue."""

    def __init__(self, levels, *, start, floors=None, bodies=None, sight=6, land=None, fraction=1.0, **kw):
        super().__init__(start=start, chest=[(IRON, 5)], **kw)
        self.levels, self.floors, self.bodies = levels, dict(floors or {}), dict(bodies or {})
        self.sight, self.land, self.fraction = sight, land, fraction
        self.terrain, self.visited, self.walks = TerrainMap(), set(), 0

    def step_offered(self):
        return True

    def reveal(self):
        px, _, pz = self.position
        for x in range(math.floor(px) - self.sight, math.floor(px) + self.sight + 1):
            for z in range(math.floor(pz) - self.sight, math.floor(pz) + self.sight + 1):
                level = self.levels(x, z)
                self.terrain.observe((x, level - 2, z), SOLID, STONE, 0.0, "probe")
                self.terrain.observe((x, level - 1, z), SOLID, self.floors.get((x, z), STONE), 0.0, "probe")
                for y in range(level, level + 4):
                    block = "minecraft:chest" if (x, y, z) == CHEST else self.bodies.get((x, z)) if y == level else None
                    self.terrain.observe((x, y, z), SOLID if block else EMPTY, block, 0.0, "probe")

    def observe(self):
        self.reveal()
        return super().observe()

    def _free(self, cx, cz, level):
        body = self.bodies.get((cx, cz))
        return (self.levels(cx, cz) == level and not is_hazard(self.floors.get((cx, cz)))
                and (body is None or partial_height(body) is not None) and (cx, level, cz) != CHEST)

    def do_walk_segment(self, args):
        x, y, z = self.position
        level = round(y)
        ex, ez = args["to"][0] + 0.5, args["to"][1] + 0.5
        length = math.hypot(ex - x, ez - z) * self.fraction
        ux, uz = (ex - x) / math.hypot(ex - x, ez - z), (ez - z) / math.hypot(ex - x, ez - z)
        for i in range(1, max(1, int(length / 0.05)) + 1):
            px, pz = x + ux * min(length, i * 0.05), z + uz * min(length, i * 0.05)
            cells = {(math.floor(px + dx), math.floor(pz + dz)) for dx in (-0.3, 0.3) for dz in (-0.3, 0.3)}
            if not all(self._free(cx, cz, level) for cx, cz in cells):
                break
            self.position = (px, y, pz)
            self.visited.add((math.floor(px), math.floor(pz)))
        self._landed()
        return self.done()

    def do_step_segment(self, args):
        tx, ty, tz = args["to"]
        x, y, z = self.position
        rise = ty - round(y)
        if (abs(tx - math.floor(x)) + abs(tz - math.floor(z)) != 1 or not -MAX_DROP <= rise <= 1 or rise == 0
                or not self._free(tx, tz, ty)):
            return self.refuse("Marche impossible dans le monde simulé.")
        self.position = (tx + 0.5, float(ty), tz + 0.5)
        self.visited.add((tx, tz))
        self._landed()
        return self.done()

    def _landed(self):
        self.walks += 1
        if self.land is not None and self.walks <= self.land[0]:
            x, y, z = self.position
            self.position = (x + self.land[1][0], y, z + self.land[1][1])


class GoalReliefTests(unittest.TestCase):
    def test_a_long_trip_over_a_staircase_and_drops_opens_the_chest(self):
        env = ReliefEnv(staircase, start=(60.5, float(FEET), 100.5))
        report = run_goal(env, GOAL)
        names = [name for name, _ in env.log]
        self.assertIn("open", names, report)
        drops = [args["to"][1] for name, args in env.log if name == "step_segment"]
        self.assertEqual(drops, [66, 67, 68, 66, 65], env.log)
        self.assertTrue(near(SimpleNamespace(position=env.position), CHEST))

    def test_a_hazard_strip_is_never_stepped_on(self):
        floors = {(96, z): MAGMA for z in range(90, 111) if z != 104}
        env = ReliefEnv(lambda x, z: FEET, start=(90.5, float(FEET), 100.5), floors=floors)
        report = run_goal(env, GOAL)
        self.assertIn("open", [name for name, _ in env.log], report)
        self.assertFalse(env.visited & set(floors))

    def test_slabs_across_the_way_are_crossed_without_a_detour(self):
        bodies = {(96, z): SLAB for z in range(85, 116)}
        env = ReliefEnv(lambda x, z: FEET, start=(90.5, float(FEET), 100.5), bodies=bodies)
        report = run_goal(env, GOAL)
        self.assertIn("open", [name for name, _ in env.log], report)
        self.assertEqual(env.log[0], ("walk_segment", {"to": [env.log[0][1]["to"][0], 100]}))

    def test_after_a_deviation_the_route_restarts_from_the_read_position(self):
        env = ReliefEnv(lambda x, z: FEET, start=(80.5, float(FEET), 100.5), land=(1, (0.0, 0.9)))
        report = run_goal(env, GOAL)
        names = [name for name, _ in env.log]
        self.assertIn("open", names, report)
        self.assertGreaterEqual(names.count("walk_segment"), 2)

    def test_repeated_deviations_end_in_path_blocked_with_the_last_position(self):
        env = ReliefEnv(lambda x, z: FEET, start=(50.5, float(FEET), 100.5), fraction=0.3)
        report = run_goal(env, GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "path_blocked"), report)
        self.assertEqual(report.evidence["approach_setbacks"], goals.MAX_APPROACH_SETBACKS + 1)
        self.assertEqual(report.evidence["position_reached"], list(env.position))
        self.assertEqual(env.counts["walk_segment"], goals.MAX_APPROACH_SETBACKS + 1)

    def test_the_number_of_moves_per_approach_is_bounded(self):
        env = ReliefEnv(lambda x, z: FEET, start=(50.5, float(FEET), 100.5))
        with mock.patch.object(goals, "MAX_APPROACH_MOVES", 2):
            report = run_goal(env, GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "path_blocked"), report)
        self.assertEqual(report.evidence["approach_moves"], 2)
        self.assertEqual(env.counts["walk_segment"], 2)


if __name__ == "__main__":
    unittest.main()
