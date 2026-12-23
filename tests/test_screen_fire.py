"""Réaction au feu et à la lave au backend écran (``runtime.screen_fire``) et au moteur : LAV-03. **En simulation** :
``ScreenInputs`` réel, bureau simulé, lave de ``lava_sim``, horloge simulée ; aucune fenêtre, aucune entrée réelle."""

import sys
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import INTERNAL_QUALIFIED, InputAborted, ScreenControl
from runtime.screen_fire import ScreenFire

import screen_fixtures as fx
from lava_sim import LavaWorld
from minecraftia.engine import RULES, Engine
from minecraftia.lava import FireMemory
from minecraftia.navigation import Action
from minecraftia.screen_input import DEFAULT_LIMITS, resolve_binding
from minecraftia.swim import SwimRefused
from minecraftia.water_map import WATER
from test_screen_swim import CONFIG, WaterObserver

LAVA_POOL = {(x, z) for x in range(101, 104) for z in range(99, 102)}
POND = {(x, z) for x in range(108, 111) for z in range(99, 102)}
IN_LAVA, SAFE = (103.5, 64.2, 100.5), (105.5, 65.0, 100.5)


class FireCase(unittest.TestCase):
    def build(self, position=IN_LAVA, **options):
        self.clock = fx.FakeClock()
        self.profile = fx.options_profile("options_default_qwerty.txt")
        codes = {resolve_binding(self.profile, f"key.{name}"): name for name in ("jump", "forward")}
        self.world = LavaWorld(self.clock, POND, LAVA_POOL, position, codes=codes, **options)
        self.terrain, self.fluids = self.world.maps()
        self.desktop, self.keys = fx.FakeDesktop(self.clock), []
        self.memory, self.inside = FireMemory(), True

        def on_input(event):
            if event[0] == "key":
                self.keys.append((self.clock(), codes[event[1]], event[2]))
            self.world.on_input(event)
        self.desktop.on_input = on_input
        self.inputs = fx.screen_inputs(self.desktop, fx.FakeFrameSource(self.clock), clock=self.clock)
        self.current = ScreenFire(
            self.inputs, self.world, self.profile, self.terrain, self.fluids, zone_ok=lambda position: self.inside,
            gain=lambda: self.world.gain, look_limits=DEFAULT_LIMITS, memory=self.memory)
        return self.current

    def forget_water(self):
        for cell in [cell for cell, seen in self.fluids.cells.items() if seen.kind == WATER]:
            del self.fluids.cells[cell]

    def forget_ground(self):
        for cell in [cell for cell in self.terrain.cells if (cell[0], cell[2]) not in LAVA_POOL]:
            del self.terrain.cells[cell]

    def when(self, condition, effect):
        """``effect(monde)`` une seule fois, au premier pas où ``condition(monde)`` est vraie."""
        done = []

        def on_tick(world):
            if not done and condition(world):
                done.append(True)
                self.changed = self.clock()
                effect(world)
        self.world.on_tick = on_tick

    def pressed_after(self, at):
        return [entry for entry in self.keys if entry[0] > at and entry[2]]

    def released(self):
        self.assertEqual((self.desktop.down, self.world.keys), (set(), set()))

    def ends(self, status, reason):
        report = self.current.report()
        self.assertEqual((report["status"], report["reason"]), (status, reason), report)
        self.released()
        return report


class EscapeTests(FireCase):
    def test_a_player_in_lava_reaches_the_ground_then_the_water(self):
        self.build().escape()
        report = self.ends("extinguished", "in_known_water")
        self.assertEqual((report["cause"], report["in_lava"], report["in_water"], report["head_out"]),
                         ("lava", False, True, True))
        self.assertIn(self.world.column(), POND)
        self.assertFalse(self.world.burning)
        self.assertGreater(self.world.health, 0)
        self.assertLess(self.world.health, 20)  # la santé a baissé : elle n'a pas arrêté la fuite
        self.assertIsNone(self.memory.cause(self.clock()))

    def test_a_player_in_a_fire_block_leaves_it_then_reaches_the_water(self):
        self.build((106.5, 65.0, 100.5), fire={(106, 65, 100)}).escape()
        self.assertEqual(self.ends("extinguished", "in_known_water")["cause"], "fire")
        self.assertFalse(self.world.burning)
        self.assertGreater(self.world.health, 0)

    def test_a_recent_contact_is_enough_to_go_and_put_the_fire_out(self):
        self.build(SAFE)
        self.memory.note("lava", self.clock())
        self.world.fire_ticks = 290
        self.current.escape()
        self.assertEqual(self.ends("extinguished", "in_known_water")["cause"], "lava")
        self.assertFalse(self.world.burning)


class KnownFailureTests(FireCase):
    """Sans sol sûr ou sans eau connue : un motif, jamais une réussite."""

    def refused(self, code):
        with self.assertRaises(SwimRefused) as caught:
            self.current.escape()
        self.assertEqual((caught.exception.code, self.keys, self.current.emitted), (code, [], False))
        self.ends("refused", code)

    def test_without_any_safe_ground_nothing_is_pressed(self):
        self.build()
        self.forget_ground()
        self.refused("no_safe_ground")

    def test_without_known_water_the_player_leaves_the_lava_and_is_still_burning(self):
        self.build()
        self.forget_water()
        self.current.escape()
        report = self.ends("burning", "no_known_water")
        self.assertEqual((report["in_lava"], report["in_water"], report["on_safe_ground"], report["extinguished"]),
                         (False, False, True, False))
        self.assertFalse(self.world.in_lava)
        self.assertTrue(self.world.on_ground)

    def test_on_safe_ground_without_known_water_nothing_is_pressed(self):
        self.build(SAFE)
        self.forget_water()
        self.memory.note("fire", self.clock())
        self.refused("no_known_water")

    def test_a_cause_that_is_not_proven_starts_nothing(self):
        self.build(SAFE)
        self.world.fire_ticks, self.world.health = 200, 9  # en feu, mais rien de lu ne le prouve
        self.refused("not_burning")
        self.build()
        self.fluids.cells.clear()  # lave jamais lue
        self.refused("not_burning")
        self.build()
        self.world.blind = lambda now: True
        self.refused("unreadable")


class StopTests(FireCase):
    """Arrêts en route : tout est relâché, plus rien n'est pressé."""

    def stop(self, condition, effect, reason, status="stopped"):
        self.build()
        self.when(condition, effect)
        self.current.escape()
        report = self.ends(status, reason)
        self.assertEqual(self.pressed_after(self.changed), [])
        self.assertLess(self.clock() - self.changed, 1.0)
        return report

    def test_lost_readings(self):
        self.stop(lambda world: "forward" in world.keys, lambda world: setattr(world, "blind", lambda now: True),
                  "unreadable", "uncertain")

    def test_the_edge_of_the_zone(self):
        self.stop(lambda world: world.position[0] > 106, lambda world: setattr(self, "inside", False), "out_of_zone")

    def test_a_dead_player(self):
        self.stop(lambda world: "forward" in world.keys, lambda world: setattr(world, "health", 0), "dead")

    def walled(self, columns):
        """Murs présents mais absents des cartes ; santé sans fin, pour juger la seule durée."""
        self.build(hidden={(x, y, z) for x, z in columns for y in (65, 66, 67)})
        self.world.health = 10 ** 6
        self.began = self.clock()
        self.current.escape()
        self.released()
        return self.current.report()

    def test_an_unseen_wall_sends_the_player_to_another_side(self):
        report = self.walled({(104, z) for z in range(96, 105)})
        self.assertGreater(report["legs"], 1)
        self.assertFalse(self.world.in_lava)
        self.assertIsNot(report["in_lava"], True)

    def test_a_player_who_cannot_leave_the_lava_is_given_up_in_a_bounded_time(self):
        report = self.walled({(x, z) for x in range(100, 105) for z in range(98, 103)} - LAVA_POOL)
        self.assertEqual((report["status"], report["extinguished"]), ("stopped", False), report)
        self.assertIsNot(report["in_lava"], False)
        self.assertLess(self.clock() - self.began, 120.0)


class InterruptionTests(FireCase):
    """Arrêt d'urgence, focus perdu, exception : relâchement immédiat, aucune entrée ensuite."""

    MOMENTS = {"in_lava": lambda world: "forward" in world.keys and world.in_lava,
               "on_ground": lambda world: "forward" in world.keys and world.position[0] > 106,
               "in_water": lambda world: "jump" in world.keys and world.in_water}

    def cut(self, moment, effect, code, yaw=0.0):
        self.build(yaw=yaw)
        self.when(self.MOMENTS[moment], lambda world: effect())
        with self.assertRaises(InputAborted) as caught:
            self.current.escape()
        report = self.ends("interrupted", code)
        self.assertTrue(caught.exception.emitted)
        self.assertEqual(self.pressed_after(self.changed), [])
        self.assertLess(self.clock() - self.changed, 0.1)
        return report

    def test_an_emergency_stop(self):
        for moment in self.MOMENTS:
            with self.subTest(moment):
                self.cut(moment, lambda: setattr(self.desktop, "stop_at", self.clock()), "stopped")

    def test_a_lost_focus(self):
        for moment in self.MOMENTS:
            with self.subTest(moment):
                self.cut(moment, lambda: setattr(self.desktop, "lost_focus_at", self.clock()), "focus_lost")

    def test_an_unexpected_error(self):
        def broken(now):
            raise RuntimeError("panne")
        for moment in self.MOMENTS:
            with self.subTest(moment):
                # Regard déjà aligné : l'erreur est levée par une lecture, pas après la fin d'un mouvement.
                self.cut(moment, lambda: setattr(self.world, "blind", broken), "error", yaw=-90.0)

    def test_a_stop_between_two_runs(self):
        self.build(SAFE)
        self.memory.note("lava", self.clock())
        self.desktop.stop_at = self.clock() + 0.1  # pendant que le regard tourne, aucune touche tenue
        with self.assertRaises(InputAborted):
            self.current.escape()
        self.ends("interrupted", "stopped")
        self.assertEqual(self.keys, [])


class EngineTests(FireCase):
    def start(self, position=IN_LAVA):
        self.build(position, yaw=-90.0)
        self.world.health = 40  # le temps de plusieurs demandes
        self.control = control = ScreenControl(WaterObserver(self.world, self.profile, self.clock), self.inputs)
        control.internal, control.swim_reader = frozenset({"escape_fire", "stay_afloat"}), self.world
        control.terrain, control.fluids = self.terrain, self.fluids
        control.calibration = lambda: SimpleNamespace(yaw=SimpleNamespace(degrees_per_count=self.world.gain))
        patch = unittest.mock.patch("minecraftia.engine.time",
                                    SimpleNamespace(monotonic=self.clock, sleep=self.clock.advance))
        patch.start()
        self.addCleanup(patch.stop)
        self.engine = Engine(CONFIG, control)
        self.engine.started = True  # l'origine de départ est vérifiée ailleurs
        self.clock.advance(0.1)
        self.world.run()

    def propose(self, name="escape_fire", internal=True, **args):
        return self.engine.propose(name, args, self.engine.observe(), internal=internal)

    def test_the_reaction_is_confirmed_although_health_went_down(self):
        self.start()
        result = self.propose()
        self.assertEqual((result["status"], result["fire"]["status"]), ("confirmed", "extinguished"), result)
        self.assertLess(self.world.health, 40)
        self.assertIsNone(self.engine.pending)
        self.released()

    def test_it_is_internal_only(self):
        self.start()
        self.assertNotIn("escape_fire", RULES)
        self.assertIn("escape_fire", INTERNAL_QUALIFIED)
        self.assertEqual(self.propose(internal=False)["status"], "refused")
        self.assertEqual(self.keys, [])

    def test_it_comes_before_any_other_action(self):
        self.start()
        result = self.propose("stay_afloat", seconds=5)
        self.assertEqual(result["status"], "refused")
        self.assertIn("fire_first", result["reason"])
        self.assertEqual(self.keys, [])
        self.start(SAFE)
        self.assertNotIn("fire_first", self.propose("stay_afloat", seconds=5)["reason"])
        self.control.fire_memory.note("lava", self.clock(), CONFIG.dimension)
        self.assertIn("fire_first", self.propose("stay_afloat", seconds=5)["reason"])

    def test_it_gives_way_only_while_the_maps_offer_nothing_more(self):
        self.start()
        self.forget_ground()
        result = self.propose()
        self.assertEqual((result["status"], result["detail_code"]), ("refused", "no_safe_ground"), result)
        self.assertEqual(result["fire"]["in_lava"], True)
        self.assertNotIn("fire_first", self.propose("stay_afloat", seconds=5)["reason"])
        self.terrain.placed((90, 64, 90), "minecraft:stone", 2.0)
        self.assertIn("fire_first", self.propose("stay_afloat", seconds=5)["reason"])
        self.assertEqual(self.keys, [])

    def test_without_known_water_the_result_is_a_failure(self):
        self.start()
        self.forget_water()
        result = self.propose()
        self.assertEqual((result["status"], result["code"]), ("failed", "action_failed"), result)
        self.assertEqual((result["fire"]["reason"], result["fire"]["in_lava"]), ("no_known_water", False))
        self.assertIsNone(self.engine.pending)

    def test_an_emergency_stop_is_reconciled_without_any_input(self):
        self.start()
        self.when(lambda world: "forward" in world.keys, lambda world: setattr(self.desktop, "stop_file", True))
        result = self.propose()
        self.assertEqual((result["status"], result["code"]), ("uncertain", "stopped"), result)
        self.released()
        count, self.desktop.stop_file = len(self.keys), False
        result = self.engine.reconcile()
        self.assertEqual((result["status"], result["fire"]["status"], result["fire"]["in_lava"]),
                         ("failed", "stopped", True), result)
        self.assertEqual(len(self.keys), count)
        self.assertIsNone(self.engine.pending)

    def test_an_uncertain_effect_does_not_hold_the_reaction_and_is_not_forgotten(self):
        self.start()
        held = (self.engine.observe(), Action("walk_segment", target=(105.5, 65.0, 100.5)))
        self.engine.pending = held
        result = self.propose()
        self.assertEqual((result["status"], result["fire"]["status"]), ("confirmed", "extinguished"), result)
        self.assertIs(self.engine.pending, held)
        self.assertEqual(self.propose("stay_afloat", seconds=5)["status"], "refused")


if __name__ == "__main__":
    unittest.main()
