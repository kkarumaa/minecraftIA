"""Eau profonde (tâche D10, docs/eau-et-bateaux.md) : règle de déduction, eau déduite tenue à part, trajets de D7 et
buts de D5 et D4 de bout en bout. **En simulation** : chaque carte est apprise par des regards simulés (``deep_sim``),
jamais remplie à la main. Aucune fenêtre, aucune entrée réelle."""

import dataclasses
import sys
import time
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import InputAborted
from runtime.screen_goals import ScreenGoalEnv
from runtime.screen_monument import KnownReturn
from runtime.screen_swim import feed_fluids, note_eye_fluid

import monument_sim
import test_screen_monument
import test_screen_wreck
from cave_sim import CaveWorld
from deep_sim import SHORE, LookTracker, box, glance, learn
from minecraftia.breath_trip import DEFAULT_TRIP_LIMITS, MAX_WATER_LOOKS, Effect, plan_trip
from minecraftia.cave import DEFAULT_CAVE_LIMITS, body_of, cell_refusal, make_passage, search, way_back
from minecraftia.collect_drops import PlayerReading
from minecraftia.effects import WATER_BREATHING
from minecraftia.goals import run_goal
from minecraftia.lava import touching
from minecraftia.monument_run import run_monument_goal
from minecraftia.screen_target import aim_angles
from minecraftia.state import Zone
from minecraftia.swim import SwimRefused, swimmable
from minecraftia.terrain import TerrainMap
from minecraftia.water_map import (
    DRY,
    EMPTY_FLUID,
    LAVA,
    UNKNOWN,
    WATER,
    FluidMap,
    column_state,
    deduced_water,
    find_banks,
    surface,
    water_known,
)
from monument_sim import BRICKS, PICKAXE, PRISMARINE, MonumentWorld, SiteObserver
from test_screen_breath_trip import TripCase
from test_screen_monument import RaidCase
from test_screen_swim import CONFIG
from test_screen_wreck import ChestCase
from test_wreck import CHEST_ID, GOAL_DICT, GOLD, SHIP, SUNKEN
from water_sim import STONE, WATER_ID

LAVA_ID, FLOWING = "minecraft:lava", "minecraft:flowing_water"
# Lac de quatre blocs de fond, de x = 100 à 106 ; la rive est en x = 99.
LAKE = box(range(100, 107), range(61, 65), range(98, 103))
SKY = box(range(96, 108), range(65, 70), range(97, 104))
LOOKS = sorted(box(range(100, 107), range(61, 65), (99, 100, 101)))
HOME, TO = (100, 64, 100), (104, 61, 100)
DEEP = (101, 62, 100)  # case sous la surface : aucune ligne de fluide ne la nomme
LONG = Effect(1000.0, 1000.0, 0.0)


class RuleTests(unittest.TestCase):
    """``deduced_water`` seule : un regard de la rive vers (102, 61, 100)."""

    EYE = (99.5, 66.62, 100.5)
    WATER, BLOCK = ((100, 64, 100), WATER_ID), (102, 60, 100)

    def rule(self, *, eye=EYE, fluid=WATER, block=BLOCK, angles=None):
        yaw, pitch = angles or aim_angles(SHORE, (102, 61, 100))
        return deduced_water(eye, yaw, pitch, fluid, block)

    def test_only_the_cells_crossed_below_the_surface_and_before_the_block(self):
        self.assertEqual(self.rule(), ((101, 63, 100), (101, 62, 100), (102, 62, 100), (102, 61, 100)))
        self.assertEqual(self.rule(block=(102, 61, 100)), ((101, 63, 100), (101, 62, 100), (102, 62, 100)))

    def test_nothing_when_the_reading_does_not_hold_together(self):
        cases = {"eau qui coule": {"fluid": (HOME, FLOWING)}, "lave": {"fluid": (HOME, LAVA_ID)},
                 "aucun fluide": {"fluid": (self.BLOCK, EMPTY_FLUID)},
                 "eau hors du rayon": {"fluid": ((100, 64, 103), WATER_ID)},
                 "bloc hors du rayon": {"block": (102, 60, 104)}, "bloc avant l'eau": {"block": (99, 65, 100)},
                 "eau touchée par le côté": {"fluid": ((102, 62, 100), WATER_ID)},
                 "regard vers le haut": {"angles": (-90.0, -45.0)}}
        for name, change in cases.items():
            with self.subTest(name):
                self.assertEqual(self.rule(**change), ())

    def test_a_cell_only_grazed_is_not_deduced(self):
        self.assertEqual(self.rule(eye=(99.5, 66.62, 100.02)), ())

    def test_an_eye_in_the_water_deduces_only_below_its_own_cell(self):
        self.assertEqual(deduced_water((100.5, 62.6, 100.5), -90.0, 60.0, ((100, 62, 100), WATER_ID), (101, 60, 100)),
                         ((100, 61, 100), (101, 61, 100)))
        self.assertEqual(deduced_water((100.5, 62.6, 100.5), -90.0, 0.0, ((100, 62, 100), WATER_ID), (107, 62, 100)),
                         ())


class LakeCase(unittest.TestCase):
    def setUp(self):
        self.world = CaveWorld(lambda: 0.0, LAKE, SKY, SHORE)
        self.terrain, self.fluids = TerrainMap(), FluidMap()
        self.look()

    def look(self, at=1.0, **options):
        learn(self.world, self.terrain, self.fluids, LOOKS, at=at, **options)

    def plan(self):
        return plan_trip(self.terrain, self.fluids, HOME, TO, LONG, 0.0, ())


class MapTests(LakeCase):
    def test_a_deduced_cell_is_dated_and_never_shown_as_seen(self):
        self.assertIn(DEEP, self.fluids.deduced)
        self.assertEqual((self.fluids.state(DEEP), self.fluids.get(DEEP)), (UNKNOWN, None))
        self.assertEqual((self.fluids.deduced[DEEP].first_at, self.fluids.deduced[DEEP].seen_at), (1.0, 1.0))
        self.look(at=5.0)
        self.assertEqual((self.fluids.deduced[DEEP].first_at, self.fluids.deduced[DEEP].seen_at), (1.0, 5.0))
        self.assertTrue(set(self.fluids.deduced) <= LAKE)
        self.assertTrue(all(cell[1] < 64 for cell in self.fluids.deduced))
        self.assertNotIn(DEEP, self.fluids.recent(100.0, 50.0).deduced)

    def test_without_a_readable_block_nothing_is_deduced(self):
        self.fluids = FluidMap()
        self.look(block=False)
        self.assertEqual((self.fluids.deduced, self.fluids.state(HOME)), ({}, WATER))

    def test_a_direct_reading_wins_over_the_deduction(self):
        for identifier, state in ((WATER_ID, WATER), (EMPTY_FLUID, DRY), (LAVA_ID, LAVA)):
            with self.subTest(state):
                self.setUp()
                self.fluids.observe(DEEP, identifier, 2.0)
                self.assertEqual(self.fluids.state(DEEP), state)
                self.look(at=3.0)
                self.assertNotIn(DEEP, self.fluids.deduced)
                self.assertEqual(self.fluids.state(DEEP), state)

    def test_a_block_seen_there_later_erases_it(self):
        self.world.blocks.add(DEEP)
        yaw, pitch = aim_angles(SHORE, DEEP)
        self.fluids.record(glance(self.world, SHORE, yaw, pitch), 2.0)
        self.assertNotIn(DEEP, self.fluids.deduced)
        self.setUp()  # la même chose apprise par une lecture réduite, sans ligne de fluide
        self.terrain.placed(DEEP, STONE, 2.0)
        self.fluids.drop_blocks(self.terrain)
        self.assertNotIn(DEEP, self.fluids.deduced)

    def test_a_look_that_goes_through_it_to_something_farther_erases_it(self):
        self.world.air_cells |= self.world.wet
        self.world.wet = set()  # lac vidé
        self.look(at=2.0)
        self.assertEqual(self.fluids.deduced, {})

    def test_lava_seen_later_clears_its_margin_and_forbids_any_deduction_there(self):
        lava = (102, 60, 101)
        self.fluids.observe(lava, LAVA_ID, 2.0)
        for _ in range(2):
            near = [cell for cell in self.fluids.deduced
                    if max(abs(a - b) for a, b in zip(cell, lava, strict=True)) <= 2]
            self.assertEqual(near, [])
            self.look(at=3.0)
        self.assertTrue(self.fluids.deduced)


class CallerTests(LakeCase):
    """Sans demande explicite, l'eau déduite est refusée ; elle ne prouve aucune surface, berge ni case sèche."""

    def test_every_other_use_keeps_the_water_seen(self):
        terrain, fluids = self.terrain, self.fluids
        self.assertFalse(water_known(fluids, DEEP))
        self.assertTrue(water_known(fluids, DEEP, deduced=True))
        self.assertFalse(water_known(fluids, DEEP, deduced={HOME}))
        self.assertEqual(cell_refusal(terrain, fluids, DEEP), "unseen_on_path")
        self.assertIsNone(cell_refusal(terrain, fluids, DEEP, deduced=True))
        self.assertEqual(surface(terrain, fluids, DEEP)[0], UNKNOWN)
        self.assertFalse(swimmable(terrain, fluids, (101, 100), 62))
        self.assertEqual(column_state(terrain, fluids, DEEP), terrain.classify(DEEP))
        self.assertEqual(touching(fluids, (101.5, 62.0, 100.5), WATER), ())
        self.assertFalse({bank.water for bank in find_banks(terrain, fluids)} & set(fluids.deduced))

    def test_a_bottom_that_pulls_is_known_under_deduced_water(self):
        self.terrain.placed((101, 60, 100), "minecraft:magma_block", 2.0)
        self.assertEqual(cell_refusal(self.terrain, self.fluids, DEEP, deduced=True), "pull_on_path")

    def test_the_way_back_takes_only_the_deduced_cells_already_travelled(self):
        """Sous un plafond : le seul air est celui du départ, en x = 100. À l'air libre, remonter sous une surface vue
        resterait permis."""
        for x, _, z in box(range(101, 107), (65,), range(98, 103)):
            self.terrain.placed((x, 65, z), STONE, 2.0)
        cells = self.plan().cells
        self.assertTrue(set(body_of(cells)) & set(self.fluids.deduced))
        leg = make_passage(HOME, HOME, cells)
        x, y, z = cells[3]
        here = x + 0.5, y + 0.1, z + 0.5
        self.assertEqual(way_back(self.terrain, self.fluids, leg, here), (cells[3::-1], HOME))
        self.terrain.placed(cells[2], STONE, 2.0)  # derrière : fermé ; autour, des cases seulement déduites
        around = search(self.terrain, self.fluids, cells[3], DEFAULT_CAVE_LIMITS.detour_seconds, deduced=True)
        self.assertIn(cells[0], around)  # toutes acceptées, elles ramèneraient à l'air
        self.assertIsNone(way_back(self.terrain, self.fluids, leg, here))

    def test_the_retreat_of_a_fight_accepts_the_way_travelled(self):
        plan = self.plan()
        trip = SimpleNamespace(plan=plan, terrain=self.terrain, fluids=self.fluids, trip_limits=DEFAULT_TRIP_LIMITS)
        self.assertIsNotNone(KnownReturn(trip).seconds((104.5, 61.0, 100.5), 0.0))


class DeepTripTests(TripCase):
    """D7, des regards aux touches."""

    def lake(self, **options):
        self.build(cells=LAKE)
        self.world.air_cells |= SKY
        self.terrain, self.fluids = self.current.terrain, self.current.fluids = TerrainMap(), FluidMap()
        learn(self.world, self.terrain, self.fluids, LOOKS, **options)

    def test_a_deep_place_is_visited_through_deduced_water(self):
        self.lake()
        lowest = []
        self.world.on_tick = lambda world: lowest.append(world.position[1])
        self.current.visit(TO)
        self.surfaced("visited", "visited", 100)
        self.assertTrue(set(body_of(self.current.plan.cells)) & set(self.fluids.deduced))
        self.assertLess(min(lowest), 61.5)
        self.assertEqual(self.world.health, 20)

    def refused(self, code):
        with self.assertRaises(SwimRefused) as caught:
            self.current.visit(TO)
        self.assertEqual((caught.exception.code, self.keys), (code, []))

    def test_without_any_deduction_the_trip_is_refused_without_any_input(self):
        self.lake(block=False)
        self.refused("no_air_here")  # la case des pieds sous la surface de départ n'est pas connue

    def test_lava_seen_near_the_place_refuses_the_trip(self):
        self.lake()
        self.fluids.observe((104, 60, 101), LAVA_ID, 2.0)
        self.refused("unseen_on_path")

    def test_an_obstacle_leads_back_and_its_cell_is_never_tried_again(self):
        self.lake()
        self.world.hidden |= box((102,), range(61, 65), range(98, 103))
        self.current.visit(TO)
        self.home("path_blocked")
        rejected = self.fluids.rejected
        self.assertTrue(rejected)
        self.assertEqual({x for x, _, _ in rejected}, {102})
        self.world.hidden.clear()  # les mêmes regards qu'avant : seul l'écart retenu empêche de déduire de nouveau
        learn(self.world, TerrainMap(), self.fluids, LOOKS, at=2.0)
        self.assertFalse(rejected & set(self.fluids.deduced))
        try:
            again = plan_trip(self.terrain, self.fluids, HOME, TO, LONG, 0.0, ())
        except SwimRefused:
            return
        self.assertFalse(rejected & set(body_of(again.cells)))

    def test_an_emergency_stop_or_a_lost_focus_sends_nothing_more(self):
        for attribute, code in (("stop_at", "stopped"), ("lost_focus_at", "focus_lost")):
            with self.subTest(code):
                self.lake()
                self.past(101.3, lambda world, attribute=attribute: setattr(self.desktop, attribute, self.clock()))
                with self.assertRaises(InputAborted):
                    self.current.visit(TO)
                self.assertIsNone(self.ends("interrupted", code)["head_out"])
                self.assertEqual([entry for entry in self.keys if entry[0] > self.changed and entry[2]], [])


# ---------------------------------------------------------------------------------------------------
# D5 : but ``monument``, monument au fond d'un lac ouvert
# ---------------------------------------------------------------------------------------------------

RELIC = (103, 61, 100)
RELICS = {RELIC: PRISMARINE, (101, 60, 100): PRISMARINE, (101, 60, 99): PRISMARINE, (101, 60, 101): PRISMARINE,
          (102, 60, 100): BRICKS, (102, 60, 99): BRICKS, (102, 60, 101): BRICKS}
DEEP_GOAL = {"kind": "monument", "entry": [99, 65, 100], "stand": [102, 61, 100], "guardians": False,
             "blocks": [{"at": list(RELIC), "block": PRISMARINE}]}


class DeepMonumentWorld(MonumentWorld):
    def aimed(self):
        return glance(self, tuple(self.position), self.yaw, self.pitch).target_block.value


class DeepObserver(SiteObserver):
    """Lectures complètes avec la ligne de fluide. ``block_read`` faux : bloc visé illisible."""

    block_read = True

    def _fill(self):
        vitals, world, f3 = super()._fill(), self.world, self.last_read.f3
        seen = glance(world, tuple(world.position), world.yaw, world.pitch, block=self.block_read)
        f3.target_fluid, f3.dimension = seen.target_fluid, seen.dimension
        if not self.block_read:
            f3.target_block = seen.target_block
        return vitals


class DeepMonumentTests(RaidCase):
    def deep(self, *, block_read=True):
        """Blocs du monument vus par des lectures réduites, sans fluide ; sol de la rive par une lecture complète."""
        config = dataclasses.replace(CONFIG, zone=Zone((100.5, 65.0, 100.5), (80, 50, 80), (121, 80, 121), 20, 2))
        for target, name, value in (
                (monument_sim, "site", lambda: (LAKE - set(RELICS), SKY)), (monument_sim, "RUIN", RELICS),
                (test_screen_monument, "MonumentWorld", DeepMonumentWorld), (test_screen_monument, "CONFIG", config),
                (test_screen_monument, "SiteObserver", DeepObserver),
                (test_screen_monument, "chart", lambda world: (TerrainMap(), FluidMap()))):
            patch = unittest.mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.start()
        self.observer.block_read = block_read
        learn(self.world, self.terrain, None, RELICS, names=RELICS)
        learn(self.world, self.terrain, self.fluids, [(99, 64, 100)])
        self.assertEqual(self.fluids.deduced, {})

        def look_by(*, to, **_):
            self.world.yaw, self.world.pitch = to
            self.observer.observe()
            return SimpleNamespace(status="aligned", reason="", impulses=1)
        self.control.look_by, real, self.looks = look_by, self.control._scan_area, []

        def scan(action, before):
            self.looks.append(len(action.target))
            self.assertEqual((action.kind, self.world.in_water, self.world.keys), ("water", False, set()))  # à terre
            real(action, before)
        self.control._scan_area = scan

    def trapped(self, reason, spring):
        """Carte apprise en entier de la rive. ``spring(monde)`` agit tant que le joueur est, à l'aller, dans la
        deuxième case du premier trajet. Rend le compte rendu et les chemins prévus par D7, dans l'ordre."""
        self.deep()
        learn(self.world, self.terrain, self.fluids, LOOKS, names=RELICS)
        plans, state = [], {"armed": True, "inside": False}

        def plan(*args, **options):
            found = plan_trip(*args, **options)
            plans.append(found.cells)
            return found

        def on_tick(world):
            state["armed"] = state["armed"] or not world.head_under
            inside = bool(plans) and world._feet() == plans[0][1]
            if inside and state["armed"]:
                state["inside"] = True
                spring(world)
            elif state["inside"]:
                world.current = (0.0, 0.0)
                state["armed"] = state["inside"] = False
        self.world.on_tick = on_tick
        with unittest.mock.patch("runtime.screen_breath_trip.plan_trip", plan):
            found = run_monument_goal(self.env, DEEP_GOAL)
        raids = [step["swim"]["reason"] for step in found.evidence["steps"] if step["name"] == "raid_monument"]
        self.assertEqual(raids[0], reason, found.evidence)
        self.assertTrue(self.fluids.rejected)
        self.assertFalse(self.fluids.rejected & set(self.fluids.deduced))
        self.assertEqual(len(set(plans)), len(plans))  # jamais deux fois le même chemin
        self.ashore()
        return found, plans

    def test_a_place_that_carries_the_player_away_is_not_tried_again(self):
        self.trapped("off_path", lambda world: setattr(world, "current", (0.0, 3.0)))

    def test_a_place_that_hurts_condemns_the_rest_of_its_way(self):
        found, plans = self.trapped("damage", lambda world: setattr(world, "health", 19))
        self.assertEqual((found.status, found.reason), ("blocked", "unseen_on_path"), found.evidence)
        self.assertEqual((found.evidence["trips"], len(plans)), (1, 1))
        self.assertLessEqual({(102, 61, 100), (102, 62, 100)}, self.fluids.rejected)

    def test_the_goal_looks_at_the_water_then_brings_the_block_ashore(self):
        self.deep()
        found = self.ends_with("succeeded", "collected", DEEP_GOAL)
        self.assertEqual((found["broken"], found["trips"]), ([list(RELIC)], 1))
        self.assertTrue(1 <= len(self.looks) <= MAX_WATER_LOOKS, self.looks)
        self.assertEqual(self.fluids.state((101, 64, 100)), WATER)  # surface où porte l'élan, regardée de la rive
        key = self.control._client_version() or "unknown", PRISMARINE, PICKAXE
        self.assertIsNotNone(self.control.wet_breaks.learned(key))  # yeux dans l'eau déduite : cassage immergé
        self.assertTrue(self.fluids.deduced)
        self.assertEqual(self.world.health, 20)
        self.ashore()

    def test_without_any_deduction_the_looks_are_bounded_and_the_water_is_never_entered(self):
        self.deep(block_read=False)
        self.ends_with("blocked", "no_entry_water", DEEP_GOAL)
        self.assertTrue(1 <= len(self.looks) <= MAX_WATER_LOOKS, self.looks)
        self.assertEqual((self.fluids.deduced, self.menus), ({}, []))
        self.dry()


# ---------------------------------------------------------------------------------------------------
# D4 : but ``loot_wreck``, coffre au fond d'une eau ouverte
# ---------------------------------------------------------------------------------------------------

NAMES = {**SHIP, SUNKEN: CHEST_ID}
BAY = box(range(100, 108), (63, 64), range(98, 103)) - set(NAMES)
OPEN = box(range(96, 109), range(65, 69), range(97, 104))
FIRST = [*SHIP, SUNKEN, (99, 64, 100), (100, 64, 100), (106, 64, 100)]  # ce que voit le premier balayage


class DeepWreckTests(ChestCase):
    def goal(self, *, block_read=True):
        """But entier. Le premier balayage lit l'épave et l'eau, sans bloc visé lisible sur les lectures complètes ;
        les regards du but vers l'eau sont ceux du vrai ``ScreenControl``."""
        with unittest.mock.patch.object(test_screen_wreck, "shore", lambda: (BAY, OPEN)):
            self.start(position=SHORE, seconds=None, seen=False)
        world, control = self.world, self.control
        self.terrain, self.fluids = control.terrain, control.fluids = TerrainMap(), FluidMap()
        control._tracker, real, self.looks = LookTracker(world, NAMES), control._scan_area, []
        readable = []

        def look_by(*, to, **_):
            world.yaw, world.pitch = to
            control.observer.observe()
            control.observer.last_read.f3 = glance(world, tuple(world.position), *to, block=bool(readable))
            return SimpleNamespace(status="aligned", reason="", impulses=1)

        def scan(action, before):
            if action.kind == "water":
                self.looks.append(len(action.target))
                self.assertEqual((world.in_water, self.keys), (False, []))  # de la terre ferme
                readable.extend([True] if block_read else [])
                real(action, before)
                return
            for cell in FIRST:
                look_by(to=aim_angles(tuple(world.position), cell, world.yaw))
                feed_fluids(control, control.observer.last_read.f3, time.time())
                control.terrain.record(control._tracker.read(), time.time())
            self.assertEqual(control.fluids.deduced, {})
            control.last_scan = {"status": "done", "looks": len(FIRST)}

        def potion(target, action, before):
            control.effects.note_panel({WATER_BREATHING: 150.0}, self.clock(), "eau")
            control.last_potion = {"status": "read", "reason": "read", "pressed": False}
        control.look_by, control._scan_area = look_by, scan
        with unittest.mock.patch("runtime.screen_potion.run_potion", potion), unittest.mock.patch(
                "runtime.screen_goals.read_player",
                lambda control, source, since=None: PlayerReading("full", tuple(world.pack), at=self.clock())):
            found = run_goal(ScreenGoalEnv(self.engine, control), GOAL_DICT)
        world.run()
        self.assertEqual((world.on_ground, world.position[1], found.evidence["in_water"]), (True, 65.0, False),
                         found.evidence)
        self.assertTrue(1 <= len(self.looks) <= MAX_WATER_LOOKS, self.looks)
        self.released()
        return found

    def test_the_goal_looks_at_the_water_then_brings_the_gold_ashore(self):
        found = self.goal()
        self.assertEqual((found.status, found.reason), ("succeeded", "looted"), found.evidence)
        self.assertEqual((found.produced, self.world.health), (({"item": GOLD, "count": 5},), 20))
        names = [step["name"] for step in found.evidence["steps"]]  # porté au-dessus de sa place, le joueur revient
        self.assertEqual(names[names.index("enter_water"):][:3], ["enter_water", "swim_segment", "loot_submerged"])
        self.assertTrue(self.fluids.deduced)

    def test_without_any_deduction_the_chest_stays_out_of_reach(self):
        found = self.goal(block_read=False)
        self.assertEqual((found.status, found.reason), ("blocked", "chest_unreachable"), found.evidence)
        self.assertEqual((self.keys, self.world.done, self.fluids.deduced), ([], [], {}))


class EyeFluidTests(unittest.TestCase):
    def test_each_reading_keeps_the_water_where_the_eye_is(self):
        """Vu en jeu : au fond d'une eau seulement déduite, le combat immergé se disait hors de l'eau et le cassage,
        cinq fois plus lent, recevait la borne apprise à terre."""
        def ok(value):
            return SimpleNamespace(ok=True, value=value)
        for cell, state in (((0, 65, 0), WATER), ((0, 65, 1), UNKNOWN)):  # case de l'œil, puis un autre fluide visé
            with self.subTest(cell=cell):
                f3 = SimpleNamespace(position=ok((0.5, 64.0, 0.5)), yaw=ok(0.0), pitch=ok(0.0),
                                     target_fluid=ok((cell, "minecraft:water")), target_block=ok(None),
                                     dimension=ok("minecraft:overworld"))
                control = SimpleNamespace(observer=SimpleNamespace(last_read=SimpleNamespace(f3=f3)),
                                          fluids=FluidMap(), terrain=TerrainMap(), entry_banks=())
                note_eye_fluid(control)
                self.assertEqual(control.fluids.state(cell), state)
        note_eye_fluid(SimpleNamespace(observer=SimpleNamespace(last_read=None)))


if __name__ == "__main__":
    unittest.main()
