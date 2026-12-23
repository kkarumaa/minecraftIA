"""Glace et eaux difficiles dans les trajets (B3 : DIF-01 à DIF-03) **en simulation** : distance d'arrêt, chutes admises
ou évitées, colonnes de bulles, courant. Aucune fenêtre, aucune entrée réelle."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import InputAborted

import test_screen_walk as walks
from minecraftia.bubbles import calm_column, known_pulls
from minecraftia.dive import ascent_refusal
from minecraftia.footing import landing_refusal, slide_refusal
from minecraftia.ice import stopping_distance
from minecraftia.screen_walk import SNEAKING, swept_columns
from minecraftia.state import Uncertain
from minecraftia.swim import center
from minecraftia.terrain import TerrainMap
from minecraftia.travel import plan_trip, walker_view
from minecraftia.water_map import in_lava_margin
from rapids_sim import MAGMA, SOUL, RapidsWorld
from screen_fixtures import FakeClock
from test_lava_travel import LavaEnv, goal
from test_travel import plan
from travel_sim import LAVA_ID, STONE, RiverEnv, failed, river

ICE = "minecraft:ice"
EVERYWHERE = river(80, 121)


def freeze(env, columns=EVERYWHERE):
    for x, z in columns:
        if env.terrain.get((x, 64, z)).state == "solid":
            env.terrain.placed((x, 64, z), ICE, 2.0)


class IceWorld(walks.SimWorld):
    """Sol de glace : la vitesse suit la touche avec retard et s'éteint lentement (0,05 / (1 - 0,98 * 0,91) s)."""

    TAU = 0.05 / (1 - 0.98 * 0.91)
    speed = 0.0

    def advance(self, dt):
        wanted = 0.0
        if walks.FORWARD in self.keys:
            wanted = walks.CAL.sneak_speed if walks.SNEAK in self.keys else walks.CAL.speed
        self.speed += (wanted - self.speed) * dt / self.TAU
        self.position[2] += self.speed * dt
        self.clock.advance(dt)


class IceWalkTests(unittest.TestCase):
    def test_the_walk_is_released_early_enough_to_stop_before_the_end(self):
        for end in (1.5, 3.5, 6.5):
            with self.subTest(end):
                world = IceWorld()
                result = walks.rig(world).walk((0.5, end), SNEAKING, ice=ICE)
                self.assertEqual((result.status, result.released), ("proven", "arrived"), result)
                self.assertLessEqual(world.position[2], end)
                self.assertGreater(world.position[2], end - 0.5)
                self.assertEqual(world.keys, set())

    def test_the_ordinary_glide_would_go_past_the_end(self):
        world = IceWorld()
        try:
            result = walks.rig(world).walk((0.5, 6.5), SNEAKING)
            self.assertNotEqual(result.status, "proven")
        except InputAborted as error:  # arrêt jamais constaté dans la borne ordinaire : l'issue n'est pas prouvée non plus
            self.assertIn("not_stopped", str(error))
        self.assertGreater(world.position[2], 6.5)

    def test_sneak_is_held_until_the_slide_is_over(self):
        world = IceWorld()
        walks.rig(world).walk((0.5, 6.5), SNEAKING, ice=ICE)
        ups = {code: at for at, code, down in world.events if not down}
        self.assertGreater(ups[walks.SNEAK] - ups[walks.FORWARD], 1.0)

    def test_no_walk_ends_where_the_slide_would_reach_the_margin_of_lava(self):
        env = LavaEnv(river(110, 110))
        self.assertEqual(plan(env, (108, 65, 100)).action, ("walk_segment", [108, 100]))
        freeze(env)
        view = walker_view(env.terrain, env.fluids)
        self.assertEqual(slide_refusal(view, (100.5, 65.0, 100.5), (108.5, 100.5)), "ice_slide_hazard")
        name, to = plan(env, (108, 65, 100)).action
        self.assertEqual(name, "walk_segment")
        self.assertLess(to[0], 108)

    def test_a_step_onto_ice_needs_the_whole_stopping_distance(self):
        def world(hole):
            terrain = TerrainMap()
            for x in range(8):
                terrain.placed((x, 63 if x else 64, 0), ICE, 1.0)
                for y in range(64 if x else 65, 68):
                    terrain.cleared((x, y, 0), 1.0)
            if hole:
                terrain.cleared((3, 63, 0), 2.0)
            return terrain
        self.assertGreater(stopping_distance(4.31, ICE), 3.0)
        self.assertIsNone(landing_refusal(world(False), (0, 65, 0), (1, 64, 0)))
        self.assertEqual(landing_refusal(world(True), (0, 65, 0), (1, 64, 0)), "ice_landing")
        ground = world(True)
        ground.placed((1, 63, 0), STONE, 3.0)
        self.assertIsNone(landing_refusal(ground, (0, 65, 0), (1, 64, 0)))


def cells(xs, zs):
    return {(x, z) for x in xs for z in zs}


class FallTripTests(unittest.TestCase):
    """Bassin à 64, chute en (106, 100), bassin haut à 67 : le but est en haut."""

    LOW = (105.5, 64.2, 100.5)

    def setUp(self):
        pools = {column: (67, 66) for column in cells(range(107, 110), range(99, 102))}
        pools[(106, 100)] = 67, 60
        self.maps = RapidsWorld(FakeClock(), cells(range(101, 106), range(99, 102)), self.LOW, pools=pools,
                                falls={(106, 100)},
                                ground=dict.fromkeys(cells(range(106, 114), range(95, 106)), 67)).maps()

    def trip(self, position=LOW, falls=8.0):
        return plan_trip(*self.maps, position, (111, 68, 100), reach=0.0, wet=True, falls=falls,
                         contains=lambda point: 98 <= point[0] <= 113 and 96 <= point[2] <= 105,
                         arrive=lambda point: point == (111.5, 68, 100.5))

    def test_an_admitted_fall_is_part_of_the_trip(self):
        self.assertEqual(self.trip().action, ("follow_fall", [106, 67, 100]))
        self.assertEqual(self.trip((102.5, 64.2, 100.5)).action[0], "swim_segment")

    def test_a_fall_that_is_not_offered_or_not_admitted_is_never_used(self):
        for falls in (None, 3.0):
            with self.subTest(falls), self.assertRaises(Uncertain):
                self.trip(falls=falls)
        self.maps[0].placed((105, 66, 100), STONE, 2.0)  # plus de côté ouvert
        with self.assertRaises(Uncertain):
            self.trip()


class BubbleTripTests(unittest.TestCase):
    COLUMN = (105, 100)

    def maps(self, **options):
        return RapidsWorld(FakeClock(), cells(range(101, 110), range(96, 105)), (102.5, 64.2, 100.5), depth=6,
                           **options).maps()

    def trip(self, maps):
        """Premier tronçon vers la rive est. ``contains`` écarte les trois autres rives : sortir à l'ouest et faire le
        tour à pied serait estimé aussi rapide que nager, et le trajet ne dirait plus rien de la colonne."""
        position = (102.5, 64.2, 100.5)
        name, to = plan_trip(*maps, position, (111, 65, 100), reach=0.0, wet=True,
                             contains=lambda point: point[0] > 101 and 96 < point[2] < 105,
                             arrive=lambda point: point == (111.5, 65, 100.5)).action
        self.assertEqual(name, "swim_segment")
        return swept_columns(position, center(to))

    def test_a_pulling_column_is_swum_around(self):
        self.assertIn(self.COLUMN, self.trip(self.maps()))
        maps = self.maps(floors={self.COLUMN: MAGMA})
        self.assertEqual(known_pulls(*maps), {self.COLUMN})
        self.assertNotIn(self.COLUMN, self.trip(maps))

    def test_leaving_a_pull_never_leads_into_the_margin_of_lava(self):
        terrain, fluids = self.maps(floors={self.COLUMN: MAGMA})
        here = (105.5, 60.2, 100.5)

        def out():
            return calm_column(terrain, fluids, here, 64, lambda position: True)
        first = out()
        beyond = 2 * first[0] - self.COLUMN[0], 62, 2 * first[1] - self.COLUMN[1]
        fluids.observe(beyond, LAVA_ID, 2.0)
        second = out()
        self.assertNotEqual(first, second)
        self.assertFalse(in_lava_margin(terrain, fluids, [(second[0], y, second[1]) for y in range(60, 66)]))

    def test_no_rise_by_the_bubbles_in_the_margin_of_lava(self):
        """``ride_bubbles`` refuse sa colonne par ``ascent_refusal`` : une voisine jamais vue, contre la lave, suffit."""
        terrain, fluids = self.maps(floors={self.COLUMN: SOUL})
        self.assertIsNone(ascent_refusal(terrain, fluids, {self.COLUMN}, 60, 64))
        fluids.observe((107, 62, 100), LAVA_ID, 2.0)
        del fluids.cells[(106, 62, 100)]
        self.assertEqual(ascent_refusal(terrain, fluids, {self.COLUMN}, 60, 64), "hazard_on_path")


class HardWaterEnv(RiverEnv):
    offered = True

    def rapids_offered(self, name):
        return self.offered

    def propose(self, name, args):
        if name == "cross_current":
            self.log.append((name, args))
            return self._swim_segment(args)
        if name == "leave_pull":
            self.log.append((name, args))
            self.position = (self.position[0], self.position[1], self.position[2] + 2.0)
            return self._done("clear", True)
        if name == "ride_bubbles":
            self.log.append((name, args))
            self.position = (self.position[0], 64.2, self.position[2])
            return self._done("lifted", True)
        return super().propose(name, args)


class HardWaterTests(unittest.TestCase):
    def test_a_drift_is_answered_by_an_admitted_crossing_once(self):
        env = HardWaterEnv(river(104, 108))
        env.script = {"swim_segment": [failed("stopped", "drift")]}
        found = goal(env).run()
        self.assertEqual(found.status, "succeeded", found.evidence)
        names = env.names()
        self.assertEqual(names[names.index("swim_segment") + 1], "cross_current")
        self.assertEqual(names.count("cross_current"), 1)

    def test_a_crossing_that_is_not_admitted_leaves_another_passage(self):
        env = HardWaterEnv(river(104, 108))
        del env.fluids.cells[(106, 64, 102)]  # le courant pourrait porter le joueur vers une case jamais vue
        env.script = {"swim_segment": [failed("stopped", "drift")]}
        found = goal(env).run()
        self.assertEqual(found.status, "succeeded", found.evidence)
        self.assertNotIn("cross_current", env.names())

    def test_a_head_under_water_rides_known_lifting_bubbles_only_if_offered(self):
        for offered in (True, False):
            with self.subTest(offered):
                env = HardWaterEnv(river(104, 108), position=(105.5, 62.5, 100.5))
                env.afloat, env.offered = True, offered
                env.terrain.placed((105, 63, 100), SOUL, 2.0)
                found = goal(env).run()
                self.assertEqual(found.status, "succeeded", found.evidence)
                self.assertEqual(env.names()[0] == "ride_bubbles", offered, env.log)
                self.assertEqual("ride_bubbles" in env.names(), offered)

    def test_a_known_pull_under_the_player_is_left_first(self):
        env = HardWaterEnv(river(104, 108), position=(105.5, 64.2, 100.5))
        env.afloat = True
        env.terrain.placed((105, 63, 100), MAGMA, 2.0)
        found = goal(env).run()
        self.assertEqual((found.status, env.names()[0]), ("succeeded", "leave_pull"), found.evidence)


if __name__ == "__main__":
    unittest.main()
