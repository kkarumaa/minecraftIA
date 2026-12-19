"""Lot B du déplacement : module pur ``explore`` (plan de balayage, ressources, candidats, couverture, frontière),
capacité interne ``scan_area`` (moteur et backend écran simulé) et lecture additive du fluide visé de F3. **En
simulation** : aucune fenêtre Minecraft, aucune entrée réelle."""

import dataclasses
import math
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import runtime.screen_control as screen_control
from runtime.screen_control import INTERNAL_QUALIFIED, INVENTORY_NEUTRAL, LookResult

from explore_fixtures import OAK, STONE, TAGS, WATER, VoxelWorld, scan_into, tags_of
from minecraftia.engine import RULES, Engine
from minecraftia.explore import (
    BANDS,
    DEFAULT_FIND_RADIUS,
    DEFAULT_YAW_STEP,
    MAX_FIND_RADIUS,
    MAX_SCAN_LOOKS,
    Matcher,
    announce_find,
    candidates,
    changed_keys,
    coverage,
    frontier_targets,
    parse_find_goal,
    parse_resource,
    scan_plan,
    scan_seconds,
)
from minecraftia.navigation import Action
from minecraftia.screen_f3 import F3State
from minecraftia.screen_observation import Field, Quality, Source
from minecraftia.simulation import Simulation
from minecraftia.state import Config, Uncertain, Zone
from minecraftia.terrain import TerrainMap
from test_engine_stations import StationCase
from test_screen_f3 import STANDARD as F3_STANDARD
from test_screen_f3 import lines_frame
from test_screen_f3 import read as f3_read

CONFIG = Config.load(ROOT / "config.example.json")
ZONE = Zone((100.5, 65.0, 100.5), (80, 60, 80), (121, 80, 121), 20, 2)


class ScanPlanTests(unittest.TestCase):
    def test_the_plan_covers_the_full_turn_for_each_pitch_of_the_band(self):
        plan = scan_plan(37.0, 30, "all")
        self.assertEqual(len(plan), 12 * len(BANDS["all"]))
        self.assertLessEqual(len(plan), MAX_SCAN_LOOKS)
        for pitch in BANDS["all"]:
            yaws = sorted(round((yaw - 37.0) % 360.0, 1) for yaw, p in plan if p == pitch)
            self.assertEqual(yaws, [float(offset) for offset in range(0, 360, 30)])
        self.assertTrue(all(-180.0 <= yaw < 180.0 for yaw, _ in plan))
        self.assertGreater(max(p for _, p in plan), 30)  # le sol proche est compris

    def test_rows_are_serpentine_and_the_bounds_are_enforced(self):
        plan = scan_plan(0.0, 90, "level")
        self.assertEqual([yaw for yaw, _ in plan[:4]], [0.0, 90.0, -180.0, -90.0])
        self.assertEqual([yaw for yaw, _ in plan[4:8]], [-90.0, -180.0, 90.0, 0.0])
        for step, band in ((10, "all"), (30, "sky"), (30.5, "all"), (True, "all")):
            with self.subTest(step=step, band=band), self.assertRaises(Uncertain):
                scan_plan(0.0, step, band)
        self.assertAlmostEqual(scan_seconds(12), scan_seconds(0) + 12 * (scan_seconds(1) - scan_seconds(0)))


class ResourceTests(unittest.TestCase):
    def test_named_resources_aliases_tags_and_ids(self):
        self.assertEqual(parse_resource("Arbre").name, "tree")
        self.assertEqual(parse_resource("tree").tags, ("minecraft:logs",))
        self.assertEqual(parse_resource("pierre").tags, ("minecraft:base_stone_overworld",))
        water = parse_resource("eau")
        self.assertTrue(water.fluid_only)
        self.assertEqual(parse_resource("#minecraft:logs").kind, "tag")
        self.assertEqual(parse_resource("#logs").tags, ("minecraft:logs",))
        self.assertEqual(set(parse_resource("oak_log").ids), {OAK})
        self.assertEqual(set(parse_resource("modded:ash_log").ids), {"modded:ash_log"})
        self.assertTrue(parse_resource("minecraft:water").fluid_only)
        for bad in (None, "", "Diamants brillants", "#", "a:b:c", 12):
            with self.subTest(bad=bad), self.assertRaises(Uncertain):
                parse_resource(bad)

    def test_matcher_uses_tags_then_documented_fallback_and_never_guesses(self):
        tree = parse_resource("tree")
        with_tags = Matcher(tree, tags_of(TAGS))
        self.assertTrue(with_tags.block("modded:ash_log"))
        self.assertFalse(with_tags.block(STONE))
        self.assertEqual(with_tags.sources, {"tags"})
        fallback = Matcher(tree, None)
        self.assertTrue(fallback.block(OAK))
        self.assertFalse(fallback.block("modded:ash_log"))
        self.assertEqual(fallback.sources, {"fallback_ids"})
        tag = Matcher(parse_resource("#minecraft:logs"), None)
        self.assertFalse(tag.tags_available())
        self.assertFalse(tag.block(OAK))
        self.assertTrue(Matcher(parse_resource("#minecraft:logs"), tags_of(TAGS)).tags_available())
        self.assertFalse(Matcher(parse_resource("#minecraft:unknown"), tags_of(TAGS)).tags_available())
        water = Matcher(parse_resource("water"), tags_of(TAGS))
        self.assertTrue(water.fluid(WATER))
        self.assertFalse(water.block(WATER))  # un bloc visé « eau » n'est jamais lu : seul le fluide visé compte
        self.assertFalse(water.fluid("minecraft:lava"))


class GoalTests(unittest.TestCase):
    def test_radius_and_seconds_are_bounded_and_announced(self):
        config = SimpleNamespace(zone=ZONE)
        goal = parse_find_goal({"kind": "find", "resource": "tree"}, config)
        self.assertEqual((goal.radius, goal.radius_clamped), (DEFAULT_FIND_RADIUS, False))
        self.assertEqual(parse_find_goal({"kind": "find", "resource": "tree", "radius": 999}, config).radius,
                         min(64, int(config.zone.radius)))
        wide = SimpleNamespace(zone=replace(ZONE, radius=500))
        self.assertEqual(parse_find_goal({"kind": "find", "resource": "tree", "radius": 999}, wide).radius,
                         MAX_FIND_RADIUS)
        announce = announce_find(goal)
        self.assertEqual(announce["deadline_seconds"], 30 + goal.seconds)
        self.assertGreater(announce["actions_bound"], 0)
        self.assertEqual(announce["cook_seconds"], 0)


def scanned(world, position=(100.5, 65.0, 100.5), band="all"):
    terrain, fluids = TerrainMap(), {}
    before = dict(terrain.cells)
    scan_into(world, terrain, fluids, position, 0.0, step=DEFAULT_YAW_STEP, band=band, at=1.0, number=1)
    return terrain, fluids, changed_keys(before, terrain.cells)


class MapTests(unittest.TestCase):
    def test_candidates_closest_accessible_first_and_inside_the_radius(self):
        world = VoxelWorld().ground().tree(96, 107).tree(103, 100).tree(100, 117)
        terrain, _, keys = scanned(world, band="level")
        found = candidates(terrain, keys, Matcher(parse_resource("tree"), tags_of(TAGS)), (100.5, 100.5), 12,
                           (100.5, 65.0, 100.5), zone=ZONE)
        self.assertTrue(found)
        self.assertEqual(found[0]["block"][0::2], [103, 100])
        self.assertTrue(all(math.hypot(e["block"][0] + 0.5 - 100.5, e["block"][2] + 0.5 - 100.5) <= 12 for e in found))
        distances = [e["distance"] for e in found if e["accessible"]]
        self.assertEqual(distances, sorted(distances))

    def test_coverage_and_frontier_point_towards_the_unknown(self):
        world = VoxelWorld().ground()
        terrain, _, keys = scanned(world, band="ground")
        seen = {(key[0], key[2]) for key in keys}
        report = coverage(seen, (100.5, 100.5), 16, ZONE)
        self.assertGreater(report["columns_seen"], 0)
        self.assertLess(report["fraction"], 1.0)
        self.assertLess(report["radius_covered"], 16)
        targets = frontier_targets(terrain, (100.5, 65.0, 100.5), (100.5, 100.5), 16, seen, zone=ZONE)
        self.assertTrue(targets)
        for column, feet, gain in targets:
            self.assertGreater(gain, 0)
            self.assertEqual(feet, 65)
            self.assertTrue(ZONE.contains((column[0] + 0.5, feet, column[1] + 0.5)))
        everything = {(x, z) for x in range(70, 131) for z in range(70, 131)}
        self.assertEqual(frontier_targets(terrain, (100.5, 65.0, 100.5), (100.5, 100.5), 16, everything), [])
        self.assertEqual(coverage(everything, (100.5, 100.5), 16)["fraction"], 1.0)

    def test_water_is_seen_only_as_a_targeted_fluid(self):
        world = VoxelWorld().ground().pond(range(102, 105), range(102, 105))
        terrain, fluids, keys = scanned(world, band="ground")
        self.assertTrue(fluids)
        self.assertTrue(all(entry["id"] == WATER for entry in fluids.values()))
        matcher = Matcher(parse_resource("water"), tags_of(TAGS))
        found = candidates(terrain, keys, matcher, (100.5, 100.5), 16, (100.5, 65.0, 100.5),
                           fluids={key: entry["id"] for key, entry in fluids.items()})
        self.assertTrue(found and all(entry["fluid"] for entry in found))
        self.assertEqual(candidates(terrain, keys, matcher, (100.5, 100.5), 16, (100.5, 65.0, 100.5)), [])


# ---------------------------------------------------------------------------------------------------
# Moteur : capacité interne ``scan_area``
# ---------------------------------------------------------------------------------------------------

class ScanningSimulation(Simulation):
    internal_capabilities = ("scan_area",)

    def __init__(self, *args, move=False, **kw):
        super().__init__(*args, **kw)
        self.scans, self.move = [], move

    def execute(self, action, before):
        if action.label != "scan_area":
            return super().execute(action, before)
        self.guard()
        self.scans.append((action.quantity, action.kind))
        x, y, z = self.reading.position
        self.reading = replace(self.reading, yaw=90.0, pitch=30.0,
                               position=(x + (1.0 if self.move else 0.0), y, z))

    def effect_proven(self, action, before, after):
        if action.label != "scan_area":
            raise Uncertain("Aucune autre capacité interne simulée.")


def engine(**kw):
    backend = ScanningSimulation(CONFIG, "normal", lambda: False, **kw)
    return Engine(CONFIG, backend), backend


class EngineScanTests(unittest.TestCase):
    def test_internal_only_bounded_and_confirmed_when_the_player_stayed(self):
        eng, backend = engine()
        self.assertNotIn("scan_area", RULES)
        self.assertNotIn("scan_area", [entry["name"] for entry in eng.capabilities()])
        self.assertIn("scan_area", [entry["name"] for entry in eng.internal_capabilities()])
        self.assertEqual(eng.propose("scan_area", {}, eng.observe(), internal=False)["status"], "refused")
        for args in ({"step": 5}, {"step": 120}, {"band": "sky"}, {"x": 1}, {"step": 30.5}):
            with self.subTest(args=args):
                self.assertEqual(eng.propose("scan_area", args, eng.observe(), internal=True)["status"], "refused")
        self.assertEqual(backend.scans, [])
        x, y, z = (math.floor(v) for v in eng.observe().reading.position)
        for cells in ([], [[x, y + 1]], [[x, y, z + 40]], [[x, y, z]] * 65, [[0.5, y, z]]):
            with self.subTest(cells=cells[:2]):
                self.assertEqual(eng.propose("scan_area", {"targets": cells}, eng.observe(), internal=True)["status"],
                                 "refused")
        self.assertEqual(backend.scans, [])
        result = eng.propose("scan_area", {"targets": [[x, y + 1, z + 2]]}, eng.observe(), internal=True)
        self.assertEqual((result["status"], backend.scans), ("confirmed", [(None, "cells")]), result)
        backend.scans.clear()
        result = eng.propose("scan_area", {"step": 45, "band": "ground"}, eng.observe(), internal=True)
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(backend.scans, [(45, "ground")])

    def test_a_scan_that_moved_the_player_is_uncertain(self):
        eng, _ = engine(move=True)
        result = eng.propose("scan_area", {}, eng.observe(), internal=True)
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"))

    def test_allowed_at_night_since_nothing_moves(self):
        eng, backend = engine()
        backend.reading = replace(backend.reading, phase="nuit", day_tick=14000)
        self.assertEqual(eng.propose("scan_area", {}, eng.observe(), internal=True)["status"], "confirmed")


# ---------------------------------------------------------------------------------------------------
# Backend écran : ``ScreenControl._scan_area`` (regard et lecteur simulés)
# ---------------------------------------------------------------------------------------------------

class ScanTracker:
    """Lecteur réduit simulé : chaque lecture rend un bloc visé sur le rayon du dernier regard."""

    def __init__(self, looks, *, usable=True):
        self.layout, self.reads, self.looks, self.usable = None, 0, looks, usable

    def read(self):
        self.reads += 1
        yaw, pitch = self.looks[-1]

        def ok(value):
            return SimpleNamespace(ok=True, value=value)
        target = (100, 64, 103) if pitch > 20 else None
        return SimpleNamespace(usable=self.usable, position=ok((100.5, 65.0, 100.5)), yaw=ok(yaw), pitch=ok(pitch),
                               target_block=ok(target), target_id=ok("minecraft:grass_block" if target else None))


class SurveyTests(StationCase):
    """``scan_area`` avec ``targets`` (``runtime.screen_survey``) : une rotation et une lecture réduite par case."""

    def setUp(self):
        self.build(tables=())
        self.control.internal = frozenset({"scan_area"})
        self.looks, self.lead, self.hits, self.shift = [], None, {}, 0.0
        self.control.look_by = self.look
        self.control._surveyor = self

    layout = None

    def look(self, to, start=None, quick=None):
        self.assertIs(quick, self.control._surveyor)
        self.looks.append(to)
        self.control._quick_reading = self.read()
        return LookResult("aligned", "", 1, to)

    def read(self):
        def ok(value):
            return SimpleNamespace(ok=value is not None, value=value)
        yaw, pitch = self.looks[-1] if self.looks else (0.0, 0.0)
        hit = self.hits.get(len(self.looks))
        position = self.control.observer.last_read.observation.world.position.value
        position = (position[0] + self.shift, *position[1:])
        return SimpleNamespace(usable=True, position=ok(position), yaw=ok(yaw), pitch=ok(pitch), target_block=ok(hit),
                               target_id=ok("minecraft:oak_leaves" if hit else None), nothing_targeted=hit is None,
                               lead=self.lead, captured_at=self.control.inputs.clock())

    def cells(self, *offsets):
        x, y, z = (math.floor(v) for v in self.engine.observe().reading.position)
        return tuple((x + dx, y + dy, z + dz) for dx, dy, dz in offsets)

    def survey(self, *cells):
        self.control.execute(Action("scan_area", target=cells, kind="cells"), self.engine.observe())
        return self.control.last_scan

    def test_cells_learnt_by_a_previous_look_are_not_aimed_at(self):
        far, near = self.cells((0, 1, 4), (0, 1, 2))
        self.assertEqual(self.survey(far, near)["status"], "done")
        self.assertLessEqual(len(self.looks), 2)
        self.assertTrue(all(self.control.terrain.get(cell).state == "empty" for cell in (far, near)))
        self.assertFalse(self.desktop.down)

    def test_a_leaf_without_any_log_around_rules_out_the_cells_around_it(self):
        leaf, side, above = self.cells((0, 1, 3), (1, 1, 3), (0, 2, 3))
        self.hits, self.lead = {1: leaf}, "distance: 7"
        scan = self.survey(leaf, side, above)
        self.assertEqual((scan["status"], scan["looks"]), ("done", 1))
        self.assertEqual(self.control.leaf_distances[leaf][0], 7)

    def test_a_cell_two_steps_away_is_looked_at_when_nothing_proves_a_leaf_in_between(self):
        leaf, far = self.cells((0, 1, 3), (2, 1, 3))
        self.hits, self.lead = {1: leaf}, "distance: 7"
        scan = self.survey(leaf, far)
        self.assertEqual((scan["status"], scan["looks"]), ("done", 2))

    def test_a_moved_player_or_an_unproven_look_ends_the_survey(self):
        cells = self.cells((0, 1, 3), (3, 1, 0))
        self.control.look_by = lambda **_: LookResult("unverified", "f3", 1)
        self.assertEqual(self.survey(*cells)["status"], "partial")

        def pushed(**options):
            self.shift = 0.5
            return self.look(**options)
        self.control.look_by = pushed
        scan = self.survey(*cells)
        self.assertEqual((scan["status"], scan["reason"], scan["looks"]), ("partial", "moved", 1))


class ScreenScanTests(StationCase):
    def setUp(self):
        self.build(tables=())
        self.control.internal = frozenset({"scan_area"})
        self.looks = []
        self.control.look_by = lambda to: self.looks.append(to) or LookResult("aligned", "", 1, to)
        self.control.calibration = lambda: None
        self.control._tracker = self.tracker = ScanTracker(self.looks)

    def action(self, step=90, band="level"):
        return Action("scan_area", quantity=step, kind=band)

    def test_qualified_neutral_and_offered_in_game_view(self):
        self.assertIn("scan_area", INTERNAL_QUALIFIED)
        self.assertIn("scan_area", INVENTORY_NEUTRAL)
        self.engine.observe()
        self.assertIn("scan_area", self.control.internal_capabilities)
        self.control.internal = frozenset()
        self.assertNotIn("scan_area", self.control.internal_capabilities)

    def test_each_look_of_the_plan_is_read_and_fed_to_the_map(self):
        before = self.engine.observe()
        self.control.execute(self.action(90, "ground"), before)
        self.assertEqual(self.looks, list(scan_plan(before.reading.yaw, 90, "ground")))
        self.assertEqual(self.tracker.reads, len(self.looks))
        scan = self.control.last_scan
        self.assertEqual((scan["status"], scan["looks"], scan["planned"]), ("done", 16, 16))
        self.assertGreater(scan["cells"], 0)
        self.assertIn("minecraft:grass_block", scan["blocks"])
        self.control.effect_proven(self.action(), before, before)

    def test_an_unproven_look_ends_the_scan_quietly(self):
        looks = iter([LookResult("aligned", "", 1, (0.0, 0.0)), LookResult("unverified", "f3", 1)])
        self.control.look_by = lambda to: self.looks.append(to) or next(looks)
        self.control.execute(self.action(), self.engine.observe())
        scan = self.control.last_scan
        self.assertEqual((scan["status"], scan["reason"], scan["looks"]), ("partial", "look_unverified", 1))

    def test_an_emergency_stop_or_focus_loss_is_raised_after_logging(self):
        def look(to):
            self.looks.append(to)
            if len(self.looks) > 2:
                raise screen_control.InputAborted("focus_lost", "focus perdu", emitted=1, completed=False,
                                                  ended_at=1.0)
            return LookResult("aligned", "", 1, to)
        self.control.look_by = look
        with self.assertRaises(screen_control.InputAborted):
            self.control.execute(self.action(), self.engine.observe())
        self.assertEqual((self.control.last_scan["status"], self.control.last_scan["reason"]),
                         ("interrupted", "focus_lost"))

    def test_the_targeted_fluid_is_kept_only_when_validated(self):
        observer = self.control.observer
        fluids = iter([Field.valid(((101, 64, 104), WATER), Source.SCREEN, 1.0, 1.0, "test"),
                       Field.unknown(Quality.UNREADABLE, 1.0, "absente")] * 8)

        def look(to):
            self.looks.append(to)
            observer.last_read = SimpleNamespace(f3=SimpleNamespace(target_fluid=next(fluids)), observation=None)
            return LookResult("aligned", "", 1, to)
        self.control.look_by = look
        original = observer.last_read
        self.addCleanup(setattr, observer, "last_read", original)
        self.control.execute(self.action(), self.engine.observe())
        self.assertEqual(self.control.fluid_hits, {(101, 64, 104): {"id": WATER, "scan": 1}})
        self.assertEqual(len(self.control.last_scan["fluids"]), 6)

    def test_without_a_scan_effect_proven_is_uncertain(self):
        before = self.engine.observe()
        with self.assertRaises(Uncertain):
            self.control.effect_proven(self.action(), before, before)


# ---------------------------------------------------------------------------------------------------
# F3 : fluide visé (ajout facultatif)
# ---------------------------------------------------------------------------------------------------

def assemble(right):
    """Lecture complète du F3 fictif (mêmes trames et police que ``test_screen_f3``) : position (12.345, 64, -7.25),
    regard plein sud (+Z) incliné de 12,5° ; ``right`` : lignes de la colonne de droite."""
    return f3_read(lines_frame(F3_STANDARD[1:], right))


class FluidLineTests(unittest.TestCase):
    def test_a_fluid_on_the_ray_is_read(self):
        # Depuis l'œil à 65,62, le rayon traverse l'eau (12, 64, -5) puis touche le bloc (12, 64, -4).
        reading = assemble(["Targeted Block: 12, 64, -4", "minecraft:sand", "Targeted Fluid: 12, 64, -5",
                            "minecraft:water"])
        self.assertIs(reading.state, F3State.OPEN)
        self.assertTrue(reading.target_fluid.ok, reading.target_fluid)
        self.assertEqual(reading.target_fluid.value, ((12, 64, -5), WATER))
        self.assertEqual(reading.target_block.value, (12, 64, -4))
        self.assertEqual(reading.problems, ())

    def test_absent_misplaced_or_unidentified_fluids_stay_unknown_and_change_nothing_else(self):
        cases = {"absent": ["Targeted Block: 12, 64, -4", "minecraft:sand"],
                 "off_ray": ["Targeted Block: 12, 64, -4", "minecraft:sand", "Targeted Fluid: 2, 64, 9",
                             "minecraft:water"],
                 "no_id": ["Targeted Block: 12, 64, -4", "minecraft:sand", "Targeted Fluid: 12, 64, -5"],
                 "twice": ["Targeted Fluid: 12, 64, -5", "minecraft:water", "Targeted Fluid: 12, 64, -5",
                           "minecraft:water"]}
        base = assemble(cases["absent"])
        for name, lines in cases.items():
            with self.subTest(name):
                reading = assemble(lines)
                self.assertFalse(reading.target_fluid.ok)
                self.assertIsNone(reading.target_fluid.value)
                if name != "twice":
                    self.assertEqual(reading.target_block, base.target_block)
                    self.assertEqual(reading.problems, base.problems)

    def test_the_new_field_is_optional_for_existing_constructors(self):
        fields = [field.name for field in dataclasses.fields(type(assemble([])))]
        # Champs ajoutés en fin, avec une valeur par défaut : fluide visé, puis propriétés du bloc visé (QP2b).
        self.assertEqual(fields[-2:], ["target_fluid", "target_state"])


if __name__ == "__main__":
    unittest.main()
