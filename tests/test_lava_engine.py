"""Lave, glace et bateau au backend écran et au moteur (B3) **en simulation** : marge rejugée avant les touches, marche
accroupie d'un passage, joueur en feu à bord. Entrées simulées, aucune fenêtre."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import runtime.screen_control as screen_control
from runtime.screen_boat import BOAT_CAPABILITIES
from runtime.screen_control import LookResult
from runtime.screen_goals import ScreenGoalEnv
from runtime.screen_sail import SAIL_CAPABILITIES

import test_screen_boat as boats
from minecraftia.block_place import PlacePermission
from minecraftia.engine import plan_observed
from minecraftia.navigation import Action
from minecraftia.screen_input import InputRefused
from minecraftia.screen_walk import SNEAKING, STANDING, SegmentResult
from minecraftia.water_map import EMPTY_FLUID
from test_engine_stations import StationCase
from test_screen_swim import CONFIG

LAVA, ICE, STONE = "minecraft:lava", "minecraft:ice", "minecraft:stone"


class FakeWalker:
    calls = []

    def __init__(self, inputs, tracker, *, calibration, terrain):
        pass

    def walk(self, end, mode, ice=None):
        FakeWalker.calls.append((mode, ice))
        return SegmentResult("proven", "arrived", (0.0, 0.0, 0.0), end, (end[0], 0.0, end[1]), mode)


class BackendWalkTests(StationCase):
    """Le backend juge lui-même la marge et la glace, sur ses propres cartes."""

    def setUp(self):
        self.build(tables=())
        self.control.internal = frozenset({"walk_segment"})
        self.control.look_by = lambda to, **_: LookResult("aligned", "", 1, to)
        self.control.calibration = lambda: None
        FakeWalker.calls = []
        self.addCleanup(setattr, screen_control, "ScreenWalker", screen_control.ScreenWalker)
        screen_control.ScreenWalker = FakeWalker
        self.before = self.engine.observe()
        x, y, z = self.before.reading.position
        self.x, self.feet, self.z = int(x // 1), round(y), int(z // 1)
        for dx in range(-4, 5):
            for dz in range(-9, 5):
                cell = self.x + dx, self.feet, self.z + dz
                self.control.terrain.placed((cell[0], self.feet - 1, cell[2]), STONE, 1.0)
                for up in range(4):
                    above = cell[0], self.feet + up, cell[2]
                    self.control.terrain.cleared(above, 1.0)
                    self.control.fluids.observe(above, EMPTY_FLUID, 1.0)

    def lava(self, dz):
        cell = self.x, self.feet - 1, self.z + dz
        self.control.terrain.cleared(cell, 2.0)
        self.control.fluids.observe(cell, LAVA, 2.0)

    def walk(self, dz=-4, kind=None):
        target = self.x + 0.5, self.before.reading.position[1], self.z + dz + 0.5
        self.control.execute(Action("walk_segment", target=target, kind=kind), self.before)

    def refused(self, text, **options):
        with self.assertRaises(InputRefused) as caught:
            self.walk(**options)
        self.assertIn(text, str(caught.exception))
        self.assertEqual(FakeWalker.calls, [])

    def test_a_walk_into_the_margin_is_refused_before_any_key(self):
        self.walk()
        self.assertEqual(FakeWalker.calls, [(STANDING, None)])
        FakeWalker.calls = []
        self.lava(-5)
        self.refused("hazard_on_path")

    def test_known_ice_is_walked_crouched_with_its_stopping_distance(self):
        self.control.terrain.placed((self.x, self.feet - 1, self.z - 3), ICE, 2.0)
        self.walk()
        self.assertEqual(FakeWalker.calls, [(SNEAKING, ICE)])

    def test_a_slide_towards_the_margin_is_refused(self):
        self.control.terrain.placed((self.x, self.feet - 1, self.z - 3), ICE, 2.0)
        self.lava(-6)  # marge à partir de la colonne qui suit l'arrivée
        self.refused("ice_slide_hazard")

    def test_the_edge_of_a_passage_is_reached_crouched_and_only_on_proven_columns(self):
        self.lava(-4)
        self.walk(kind="edge")
        self.assertEqual(FakeWalker.calls, [(SNEAKING, None)])
        FakeWalker.calls = []
        del self.control.fluids.cells[(self.x, self.feet, self.z - 3)]
        self.refused("passage_unproven", kind="edge")

    def test_the_parameter_reaches_the_backend(self):
        state = self.before
        column = [self.x, self.z - 1]
        for args, kind in (({"to": column}, None), ({"to": column, "edge": True}, "edge")):
            with self.subTest(kind):
                self.assertEqual(plan_observed(self.engine.config, state, "walk_segment", args).kind, kind)


class SeatedFireTests(boats.BoatCase):
    """Règle entre ``leave_boat``, ``recover_boat`` et ``escape_fire``."""

    start, settle, propose = (getattr(boats.EngineTests, name) for name in ("start", "settle", "propose"))

    def burn(self):
        self.start(lambda case: case.docked())
        self.control.internal = frozenset((*BOAT_CAPABILITIES, *SAIL_CAPABILITIES, "escape_fire"))
        self.control.fire_memory.note("lava", self.clock(), CONFIG.dimension)

    def test_a_burning_player_aboard_may_leave_at_once_then_flees_before_anything_else(self):
        self.burn()
        result = self.propose("leave_boat", seconds=30)
        self.assertEqual((result["status"], result["boat"]["status"]), ("confirmed", "landed"), result)
        self.assertIn("fire_first", self.propose("recover_boat")["reason"])

    def test_the_reaction_is_refused_aboard_without_any_key(self):
        self.burn()
        result = self.propose("escape_fire")
        self.assertEqual((result["status"], result["detail_code"]), ("refused", "aboard"), result)
        self.assertEqual(self.keys, [])

    def test_the_water_under_the_boat_puts_nothing_out(self):
        self.burn()
        state = self.engine.observe()
        self.assertEqual(self.control.fire_alert(state, "walk_segment"), "lava")
        self.assertIsNone(self.control.fire_alert(state, "sail_segment"))
        self.assertEqual(self.control.fire_memory.cause(self.clock(), CONFIG.dimension), "lava")


class PassageBlockTests(unittest.TestCase):
    """Blocs qu'une session accorde à un passage : permission ``placing`` d'abord."""

    def env(self, placing, *stacks, offered=True):
        def field(value):
            return SimpleNamespace(ok=True, value=value)
        slots = [SimpleNamespace(item=field(item), count=field(count)) for item, count in stacks]
        control = SimpleNamespace(
            placing=placing, internal=frozenset({"walk_segment", "hold_item"}), block_tags=None, last_inventory=None,
            observer=SimpleNamespace(last_read=SimpleNamespace(hotbar=SimpleNamespace(slots=slots))))
        engine = SimpleNamespace(config=None, permits=lambda name, internal=False: offered)
        return ScreenGoalEnv(engine, control)

    def test_without_permission_offer_or_blocks_a_reason_is_given(self):
        allowed = PlacePermission(frozenset({"minecraft:cobblestone", "minecraft:oak_planks"}), None, None, frozenset())
        cobble = "minecraft:cobblestone", 12
        self.assertEqual(self.env(None, cobble).passage_blocks(), "placing_not_permitted")
        self.assertEqual(self.env(allowed, cobble, offered=False).passage_blocks(), "placing_not_offered")
        for stack in ((STONE, 64), ("minecraft:oak_planks", 64)):  # non permis ; inflammable
            with self.subTest(stack):
                self.assertEqual(self.env(allowed, stack).passage_blocks(), "no_blocks")
        item, count, refusal = self.env(allowed, (STONE, 64), cobble).passage_blocks()
        self.assertEqual((item, count, refusal((1, 2, 3))), (*cobble, None))


if __name__ == "__main__":
    unittest.main()
