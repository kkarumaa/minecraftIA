"""Mise au sec et recherche de berge **de bout en bout, en simulation** : ``MoveRun`` -> ``ScreenGoalEnv`` -> vrai
``Engine`` -> vrai ``ScreenControl`` -> ``ScreenSwimmer`` sur ``DiveWorld``. L'eau, la tête, l'air et le sol se
vérifient dans le monde simulé, jamais dans le compte rendu. Bureau, horloge et lectures d'écran simulés."""

import dataclasses
import sys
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

import test_screen_swim as swim
from dive_sim import DiveWorld
from minecraftia.engine import plan_observed
from minecraftia.move_run import MoveGoal, MoveRun
from minecraftia.state import Uncertain
from minecraftia.terrain import STANDING_EYE, direction, traversed
from minecraftia.travel_run import MAX_SURFACE_LOOKS
from minecraftia.water_map import DRY, EMPTY_FLUID, WATER
from test_water_map import field
from water_sim import DIMENSION, STONE, WATER_ID

WEST, EAST = (100, 65, 100), (110, 65, 100)


class SeaWorld(DiveWorld):
    """``DiveWorld`` dont le regard baisse aussi, avec ce que F3 montre du rayon : bloc visé (l'eau est traversée) et
    fluide visé. ``grass`` : colonnes dont la ligne de fluide ne se lit jamais. ``trace`` : ``(heure, tête sous l'eau)``
    à chaque pas du monde."""

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self.pitch, self.grass, self.trace = 0.0, set(), []

    def _tick(self):
        super()._tick()
        self.trace.append((self.clock(), self.head_under))

    def on_input(self, event):
        super().on_input(event)
        if event[0] == "move":
            self.pitch = max(-90.0, min(90.0, self.pitch + event[2] * self.gain))

    def read(self):
        reading = super().read()
        return dataclasses.replace(reading, pitch=self.pitch) if reading.usable else reading

    def rays(self):
        """``(bloc, fluide)`` visés, ou ``None`` : le fluide n'occupe que le bas (8/9) de la case de surface."""
        x, y, z = self.position
        eye, ray, fluid, spent = (x, y + STANDING_EYE, z), direction(self.yaw, self.pitch), None, 0.0
        for cell, length in traversed(eye, ray, 20.0):
            spent += length
            low = min(eye[1] + ray[1] * spent, eye[1] + ray[1] * (spent - length))
            if self.solid(*cell):
                return cell, fluid
            if fluid is None and (cell[0], cell[2]) in self.water and cell[1] <= self.level and low < self.surface:
                fluid = cell
        return None, fluid

    def f3(self):
        block, fluid = self.rays()
        seen = (fluid, WATER_ID) if fluid is not None else None if block is None else (block, EMPTY_FLUID)
        if seen is not None and (seen[0][0], seen[0][2]) in self.grass:
            seen = None
        return SimpleNamespace(target_fluid=field(seen), dimension=field(DIMENSION), yaw=field(self.yaw),
                               position=field(tuple(self.position)), pitch=field(self.pitch))

    def probe(self):
        block, _ = self.rays()
        return SimpleNamespace(usable=True, position=field(tuple(self.position)), yaw=field(self.yaw),
                               pitch=field(self.pitch), target_block=field(block),
                               target_id=field(None if block is None else STONE), nothing_targeted=block is None)


class SeaObserver(swim.WaterObserver):
    def __init__(self, world, profile, clock):
        super().__init__(world, profile, clock)
        self.sleep = clock.advance

    def observe(self):
        state = super().observe()
        self.last_read.f3 = self.world.f3()
        return state


class SeaCase(swim.SwimCase):
    """Eau de deux blocs : un joueur qu'on laisse couler se pose au fond, la tête sous l'eau."""

    engine_start = swim.EngineTests.start

    def start(self, position, **options):
        for name, made in (("WaterWorld", SeaWorld), ("WaterObserver", SeaObserver)):
            patch = unittest.mock.patch.object(swim, name, made)
            patch.start()
            self.addCleanup(patch.stop)
        self.engine_start(position, depth=2, **options)
        gain = SimpleNamespace(degrees_per_count=self.world.gain)
        self.control.calibration = lambda: SimpleNamespace(yaw=gain, pitch=gain)

    def goal(self, at, seconds=180):
        self.began = self.clock()
        return MoveRun(MoveGoal(at, seconds), ScreenGoalEnv(self.engine, self.control))

    def ashore(self):
        world = self.world
        world.run()
        self.assertTrue(world.on_ground, world.position)
        self.assertNotIn(world.column(), swim.POND)
        self.assertAlmostEqual(world.position[1], 65.0)
        self.assertEqual(world.health, 20)
        self.released()

    def head_never_under(self, since):
        self.assertEqual([at for at, under in self.world.trace if at >= since and under], [])


class RescueTests(SeaCase):
    def test_a_lost_reading_then_an_unknown_state_still_ends_ashore(self):
        self.start(swim.FAR)
        self.only_banks(WEST[::2])  # la seule berge sûre est le but : la nage y mène, sans détour à pied

        def blind(world):
            until = self.clock() + 12.0  # plus long que deux remontées : l'issue de la nage reste incertaine
            world.blind = lambda now: now < until
            for x in range(103, 107):
                self.fluids.cells.pop((x, swim.LEVEL, 100), None)  # l'eau autour du joueur n'est plus connue
        self.when(lambda world: world.position[0] < 105.5, blind)
        found = self.goal(WEST).run()
        self.assertIn(("reconcile", None), [(step["name"], step.get("in_water")) for step in found.evidence["steps"]])
        self.ashore()

    def test_refused_exits_are_asked_again_until_the_player_stands_ashore(self):
        self.start(swim.AFLOAT)
        self.desktop.modifiers, due = ["shift"], self.clock() + 8.0  # Maj tenue : toute entrée est refusée

        def let_go(world):
            if self.clock() >= due:
                self.desktop.modifiers = []
        self.world.on_tick = let_go
        self.goal(WEST).run()
        self.assertEqual([at for at in self.pressed("jump") if at < due], [])
        self.assertTrue(any(under for _, under in self.world.trace))  # il avait coulé
        self.ashore()

    def test_a_failed_exit_keeps_the_head_out_until_the_time_is_spent(self):
        self.start(swim.AFLOAT)
        self.only_banks()
        run = self.goal(WEST, 60)
        run.trip.surface_looks = MAX_SURFACE_LOOKS  # plus aucun regard permis : la berge reste inconnue
        run.run()
        self.assertGreater(self.clock() - self.began, 110.0)
        self.head_never_under(self.began)
        self.assertEqual(self.world.health, 20)

    def test_a_swimmer_without_any_known_bank_looks_round_and_leaves_by_the_one_it_sees(self):
        """Vu en jeu : porté par le courant, le nageur flottait sans fin à un bloc d'une berge jamais regardée."""
        self.start(swim.AFLOAT)
        self.only_banks()
        found = self.goal(WEST, 60).run()
        self.assertEqual((found.status, found.evidence["in_water"]), ("succeeded", False), found.evidence)
        self.assertLess(self.clock() - self.began, 30.0)
        self.ashore()

    def test_a_cancelled_goal_takes_the_player_ashore_first(self):
        self.start(swim.FAR)
        self.only_banks(WEST[::2])
        run = self.goal(WEST)
        while self.world.position[0] > 108.0:
            self.assertIsNone(run.step())
        self.assertIn(self.world.column(), swim.POND)
        run.reach_shore()
        run.abort("cancelled", close_menu=True)
        self.ashore()


class SearchTests(SeaCase):
    def fog(self, last):
        """Rien n'est connu au-delà de la colonne ``last``."""
        for cells in (self.terrain.cells, self.fluids.cells):
            for cell in [cell for cell in cells if cell[0] > last]:
                del cells[cell]

    def test_an_unseen_bank_is_found_from_the_surface(self):
        self.start(swim.AFLOAT)
        self.close_banks(WEST[::2], EAST[::2])  # aucun tour du bassin à pied
        self.fog(104)
        found = self.goal(EAST).run()
        self.assertIn("look_afloat", [step["name"] for step in found.evidence["steps"]])
        self.assertEqual(self.world.column(), (110, 100), found.evidence)
        self.head_never_under(self.began)
        self.ashore()

    def test_a_grass_bank_is_tried_and_proven_by_standing_on_it(self):
        self.start(swim.AFLOAT)
        self.only_banks(WEST[::2])
        self.close_banks(WEST[::2], EAST[::2])
        self.world.grass = {(110, z) for z in range(96, 105)}
        found = self.goal(EAST).run()
        self.assertEqual(self.world.column(), (110, 100), found.evidence)
        self.assertNotEqual(self.fluids.state(EAST), DRY)  # jamais prouvée sèche : seul le joueur posé l'a prouvée
        self.ashore()

    def test_grass_alone_is_never_tried(self):
        self.start(swim.AFLOAT)
        self.only_banks()
        self.world.grass = {(x, z) for x in range(98, 113) for z in range(96, 105)}
        self.goal(EAST, 60).run()
        self.assertEqual(self.pressed("forward"), [])
        self.assertIn(self.world.column(), swim.POND)


class LookTests(SeaCase):
    """Gardes de l'observation depuis la surface, celles de ``stay_afloat``."""

    CELLS = ((104, 64, 100), (105, 64, 100), (106, 64, 101))

    def look(self, effect=None, **options):
        self.learned = []
        self.start(swim.AFLOAT, **options)
        swimmer = swim.ScreenSwimmer(
            self.inputs, self.world, self.profile, self.terrain, self.fluids, zone_ok=self.zone_ok,
            gain=lambda: self.world.gain, look_limits=swim.DEFAULT_LIMITS)
        self.current = swimmer

        def learn():
            self.learned.append(self.clock())
            if effect is not None and len(self.learned) == 1:
                effect(self.world)
            return True
        self.began = self.clock()
        return swimmer.look(self.CELLS, learn)

    def test_every_cell_is_looked_at_with_the_head_out_and_no_move(self):
        self.look()
        self.assertEqual(len(self.learned), len(self.CELLS))
        self.assertTrue(self.ends("looked", "looked")["head_out"])
        self.assertEqual(self.pressed("forward"), [])
        self.head_never_under(self.began)

    def test_health_air_and_zone_stop_it(self):
        for reason, effect in (("damage", lambda world: setattr(world, "health", 19)),
                               ("low_air", lambda world: setattr(world, "shown_air", lambda air: 10))):
            with self.subTest(reason):
                self.look(effect)
                self.ends("stopped", reason)
                self.assertEqual(len(self.learned), 1)  # aucun autre regard
        self.look(zone_ok=lambda position: not self.learned)
        self.ends("stopped", "out_of_zone")

    def test_a_head_kept_under_stops_it_then_rises(self):
        self.CELLS = tuple((x, 64, z) for x in range(102, 110) for z in (99, 101))

        def drag(world):
            until = self.clock() + 2.5

            def hold_down(sim):
                if self.clock() < until:
                    sim.position[1], sim.velocity[1] = 63.0, 0.0
            world.on_tick = hold_down
        self.look(drag)
        self.assertTrue(self.ends("stopped", "head_under")["head_out"])
        self.assertLess(len(self.learned), len(self.CELLS))
        self.assertFalse(self.world.head_under)

    def test_a_low_health_allows_no_look(self):
        self.look()
        self.world.health, seen = 11, len(self.learned)
        self.current.look(self.CELLS, lambda: self.learned.append(self.clock()) or True)
        self.ends("stopped", "low_health")
        self.assertEqual(len(self.learned), seen)

    def test_an_emergency_stop_or_a_lost_focus_releases_everything(self):
        for attribute, code in (("stop_at", "stopped"), ("lost_focus_at", "focus_lost")):
            with self.subTest(code):
                with self.assertRaises(InputAborted):
                    self.look(lambda world, attribute=attribute: setattr(self.desktop, attribute, self.clock()))
                self.ends("interrupted", code)
                self.assertEqual([at for at in self.pressed("jump") if at > self.learned[0]], [])

    def test_the_engine_feeds_both_maps_and_a_scan_still_needs_a_still_player(self):
        self.start(swim.AFLOAT)
        for cells in (self.terrain.cells, self.fluids.cells):
            for cell in [cell for cell in cells if cell[0] > 103]:
                del cells[cell]
        result = self.propose("look_afloat", targets=[[105, 64, 100], [106, 64, 100]])
        self.assertEqual((result["status"], result["swim"]["status"]), ("confirmed", "looked"), result)
        self.assertTrue(any(self.fluids.state(cell) == WATER for cell in self.fluids.cells if cell[0] > 103))
        self.assertTrue(any(cell[0] > 103 for cell in self.terrain.cells))
        with self.assertRaises(Uncertain):
            plan_observed(swim.CONFIG, self.engine.observe(), "scan_area", {})

    propose = swim.EngineTests.propose


if __name__ == "__main__":
    unittest.main()
