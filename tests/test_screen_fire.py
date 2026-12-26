"""Réaction au feu et à la lave au backend écran (``runtime.screen_fire``) et au moteur : LAV-03. **En simulation** :
``ScreenInputs`` réel, bureau simulé, lave de ``lava_sim``, horloge simulée ; aucune fenêtre, aucune entrée réelle."""

import sys
import unittest
import unittest.mock
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import INTERNAL_QUALIFIED, InputAborted, ScreenControl
from runtime.screen_fire import FIRE_RENEWALS, ScreenFire, boat_columns

import screen_fixtures as fx
from lava_sim import LAVA_ID, LavaWorld
from minecraftia.engine import FIRE_BREATHES, INTERNAL_RULES, RULES, Engine
from minecraftia.lava import DEFAULT_FIRE_LIMITS, FireMemory
from minecraftia.navigation import Action
from minecraftia.screen_input import DEFAULT_LIMITS, InputRefused, resolve_binding
from minecraftia.swim import DEFAULT_SWIM_LIMITS, SwimRefused
from minecraftia.water_map import WATER
from test_screen_swim import CONFIG, WaterObserver
from water_sim import TICK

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
                self.changed, self.mark = self.clock(), len(self.keys)
                effect(world)
        self.world.on_tick = on_tick

    def pressed_after(self):
        """Appuis qui suivent l'événement de ``when``, dans l'ordre des entrées : l'horloge simulée n'avance qu'aux
        lectures et aux attentes, un appui peut donc porter la même heure que l'événement."""
        return [entry for entry in self.keys[self.mark:] if entry[2]]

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

    def test_the_boat_left_on_the_water_is_walked_around(self):
        """Vu en jeu : le joueur montait sur son bateau, posé devant lui, et n'entrait jamais dans l'eau."""
        boat = SimpleNamespace(near=(108.6, 100.5), aboard=False, broken=False)
        taken = boat_columns(boat)
        self.assertEqual(taken, {(108, 100), (109, 100)})
        self.assertEqual(boat_columns(None), frozenset())
        self.assertEqual(boat_columns(SimpleNamespace(near=(108.6, 100.5), aboard=True, broken=False)), frozenset())
        self.build((106.5, 65.0, 100.5), fire={(106, 65, 100)})
        self.current.avoid |= taken
        self.current.escape()
        self.ends("extinguished", "in_known_water")
        self.assertNotIn(self.world.column(), taken)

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


class MarginGroundTests(FireCase):
    """Dans la lave sans sol sûr connu : sortir quand même, sur le sol connu le plus proche, avec un motif distinct."""

    def keep_ground(self, columns):
        for cell in [cell for cell in self.terrain.cells if (cell[0], cell[2]) not in LAVA_POOL | POND | columns]:
            del self.terrain.cells[cell]

    def test_the_player_leaves_the_lava_for_margin_ground_and_says_so(self):
        self.build(yaw=-90.0)
        self.keep_ground({(104, 100)})
        self.current.escape()
        report = self.ends("burning", "margin_ground")
        self.assertEqual((report["in_lava"], report["on_margin_ground"], report["on_safe_ground"],
                          report["extinguished"]), (False, True, False, False))
        self.assertFalse(self.world.in_lava)
        self.assertTrue(self.world.on_ground)
        self.assertGreater(self.world.health, 0)

    def test_from_margin_ground_the_player_goes_on_to_the_known_water(self):
        self.build(yaw=-90.0)
        self.keep_ground({(x, 100) for x in range(104, 107)} | {(107, z) for z in (99, 100, 101)})
        for x in range(104, 107):
            for z in (99, 101):
                self.fluids.observe((x, 64, z), LAVA_ID, 2.0)  # aucun sol n'est hors de la marge
        self.current.escape()
        self.ends("extinguished", "in_known_water")
        self.assertFalse(self.world.burning)

    def test_safe_ground_is_preferred_to_a_nearer_margin_ground(self):
        self.build()
        self.forget_water()
        self.current.escape()
        self.assertTrue(self.ends("burning", "no_known_water")["on_safe_ground"])
        self.assertGreaterEqual(self.world.position[0], 105)

    def test_burning_out_of_the_lava_margin_ground_is_no_goal(self):
        self.build((104.5, 65.0, 100.5))
        self.keep_ground({(104, z) for z in (99, 100, 101)})
        self.memory.note("lava", self.clock())
        with self.assertRaises(SwimRefused) as caught:
            self.current.escape()
        self.assertEqual((caught.exception.code, self.keys), ("no_safe_ground", []))


class StopTests(FireCase):
    """Arrêts en route : tout est relâché, plus rien n'est pressé."""

    def stop(self, condition, effect, reason, status="stopped"):
        self.build()
        self.when(condition, effect)
        self.current.escape()
        report = self.ends(status, reason)
        self.assertEqual(self.pressed_after(), [])
        self.assertLess(self.clock() - self.changed, 1.0)
        return report

    def test_lost_readings(self):
        self.stop(lambda world: "forward" in world.keys, lambda world: setattr(world, "blind", lambda now: True),
                  "unreadable", "uncertain")

    def test_the_edge_of_the_zone(self):
        self.stop(lambda world: world.position[0] > 106, lambda world: setattr(self, "inside", False), "out_of_zone")

    def test_a_dead_player(self):
        self.stop(lambda world: "forward" in world.keys, lambda world: setattr(world, "health", 0), "dead")

    def test_in_the_water_the_rise_starts_before_the_fire_is_proven_out(self):
        self.build()
        entered, jumps, on_input = [], [], self.desktop.on_input
        # ``on_tick`` précède chaque pas : le joueur lu dans l'eau ici y est entré au pas d'avant.
        self.when(lambda world: world.in_water, lambda world: entered.append(world.ticked - TICK))

        def watch(event):
            on_input(event)
            if event[0] == "key" and self.keys[-1][1:] == ("jump", True):
                jumps.append((len(self.keys) - 1, self.current.extinguished, self.world.in_water))
        self.desktop.on_input = watch
        self.current.escape()
        self.assertTrue(self.ends("extinguished", "in_known_water")["head_out"])
        self.assertFalse(self.world.head_under)
        self.assertEqual(len(entered), 1)  # l'entrée dans l'eau a bien eu lieu
        index, proven, in_water = jumps[-1]
        self.assertFalse(proven, "le saut a attendu la preuve d'extinction")
        # Ordre lu dans le monde au moment de l'appui, pas déduit des heures : l'appui peut tomber à l'instant même de
        # l'entrée, et les deux heures viennent d'additions différentes, à un arrondi près.
        self.assertTrue(in_water, "le saut a précédé l'entrée dans l'eau")
        self.assertLess(self.keys[index][0] - entered[0], DEFAULT_FIRE_LIMITS.wet_seconds)
        after = [(name, down) for _, name, down in self.keys[index:] if name == "jump"]
        self.assertEqual(after, [("jump", True), ("jump", False)])  # tenu sans interruption jusqu'à la tête sortie

    def test_a_head_that_never_comes_out_is_not_a_success(self):
        def drag(world):
            def hold_down(sim):
                sim.position[1] = min(sim.position[1], 62.0)
            world.on_tick = hold_down
        self.build()
        self.when(lambda world: world.in_water, drag)
        self.current.escape()
        self.assertFalse(self.ends("stopped", "not_surfaced")["head_out"])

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
    """Arrêt d'urgence, focus perdu, exception : relâchement immédiat, aucune entrée ensuite, à chaque étape."""

    MOMENTS = {"in_lava": lambda world: "forward" in world.keys and world.in_lava,
               "on_ground": lambda world: "forward" in world.keys and 106 < world.position[0] < 107,
               "entering": lambda world: "forward" in world.keys and world.column() in POND,
               "in_water": lambda world: "jump" in world.keys and world.in_water}

    def cut(self, moment, effect, code, yaw=0.0):
        self.build(yaw=yaw)
        self.when(self.MOMENTS[moment], lambda world: effect())
        with self.assertRaises(InputAborted) as caught:
            self.current.escape()
        report = self.ends("interrupted", code)
        self.assertTrue(caught.exception.emitted)
        self.assertEqual(self.pressed_after(), [])
        self.assertLess(self.clock() - self.changed, 0.1)
        return report

    def stopped_or_unfocused(self, moment):
        for attribute, code in (("stop_at", "stopped"), ("lost_focus_at", "focus_lost")):
            with self.subTest(code):
                self.cut(moment, lambda name=attribute: setattr(self.desktop, name, self.clock()), code)

    def test_stop_or_lost_focus_while_leaving_the_lava(self):
        self.stopped_or_unfocused("in_lava")

    def test_stop_or_lost_focus_on_the_way_to_the_water(self):
        self.stopped_or_unfocused("on_ground")

    def test_stop_or_lost_focus_while_entering_the_water(self):
        self.stopped_or_unfocused("entering")

    def test_stop_or_lost_focus_while_rising_in_the_water(self):
        self.stopped_or_unfocused("in_water")

    def test_an_unexpected_error_out_of_the_water_presses_nothing_more(self):
        def broken(now):
            raise RuntimeError("panne")
        for moment in ("in_lava", "on_ground"):
            with self.subTest(moment):
                # Regard déjà aligné : l'erreur est levée par une lecture, pas après la fin d'un mouvement.
                self.cut(moment, lambda: setattr(self.world, "blind", broken), "error", yaw=-90.0)

    def test_an_unexpected_error_in_the_water_still_ends_with_the_head_out(self):
        def once(now):
            self.world.blind = lambda now: False
            raise RuntimeError("panne")

        def fail(world):
            world.position[1], world.velocity[1] = 62.0, 0.0  # tête sous l'eau : sans remontée, elle y resterait
            world.blind = once
        self.build()
        self.when(self.MOMENTS["in_water"], fail)
        with self.assertRaises(InputAborted):
            self.current.escape()
        self.assertTrue(self.ends("interrupted", "error")["head_out"])
        self.assertFalse(self.world.head_under)
        after = self.keys[self.mark:]  # l'erreur relâche le saut, puis la remontée le reprend aussitôt
        self.assertEqual([entry[1:] for entry in after], [("jump", False), ("jump", True), ("jump", False)])
        self.assertLess(after[1][0] - self.changed, 0.1)
        self.assertLessEqual(after[2][0] - after[1][0], DEFAULT_SWIM_LIMITS.rise_seconds)

    def test_the_rise_of_a_swimmer_is_never_started_in_the_lava(self):
        self.build()
        self.current._note(self.world.read())
        self.current._rise_after("error")  # appelée par ``ScreenSwimmer._hold`` depuis A4
        self.current._rise_in_water()
        self.assertEqual(self.keys, [])

    def test_a_stop_between_two_runs(self):
        self.build(SAFE)
        self.memory.note("lava", self.clock())
        self.desktop.stop_at = self.clock() + 0.1  # pendant que le regard tourne, aucune touche tenue
        with self.assertRaises(InputAborted):
            self.current.escape()
        self.ends("interrupted", "stopped")
        self.assertEqual(self.keys, [])


class EngineCase(FireCase):
    OFFERED = frozenset({"escape_fire", "stay_afloat", "leave_water", "swim_segment"})

    def start(self, position=IN_LAVA, **options):
        self.build(position, yaw=-90.0, **options)
        self.world.health = 80  # le temps de plusieurs demandes
        self.control = control = ScreenControl(WaterObserver(self.world, self.profile, self.clock), self.inputs)
        control.internal, control.swim_reader = self.OFFERED, self.world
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

    def burn(self):
        """Contact avec la lave, retenu à l'instant."""
        self.control.fire_memory.note("lava", self.clock(), CONFIG.dimension)

    def other_action(self):
        """Motif rendu à une action ordinaire : ``fire_first`` dit que la réaction la bloque."""
        return self.propose("swim_segment", to=[108, 100]).get("reason", "")


class BreathingTests(EngineCase):
    """``fire_first`` n'empêche jamais de respirer et ne fige pas une session."""

    UNDER = (109.5, 63.0, 100.5)  # au fond d'une eau de deux blocs, tête dessous

    def test_a_head_under_seen_water_is_never_held_back(self):
        for name, seconds, status in (("stay_afloat", 5, "afloat"), ("leave_water", 60, "landed")):
            with self.subTest(name):
                self.start(self.UNDER, depth=2)
                self.assertTrue(self.world.head_under)
                self.burn()
                result = self.propose(name, seconds=seconds)
                self.assertEqual((result["status"], result["swim"]["status"]), ("confirmed", status), result)
                self.assertIsNone(self.control.fire_memory.cause(self.clock(), CONFIG.dimension))

    def test_in_unseen_water_only_the_water_itself_is_refused_never_the_breathing(self):
        self.start(self.UNDER, depth=2)
        self.forget_water()
        self.world.air_ticks = 150
        self.burn()
        for name in ("stay_afloat", "leave_water"):
            with self.subTest(name):
                self.assertEqual(self.propose(name, seconds=5)["detail_code"], "not_in_water")
        result = self.propose()  # sans air, la réaction ne part pas marcher au fond
        self.assertEqual((result["status"], result["detail_code"], self.keys), ("refused", "breathe_first", []), result)

    def test_no_way_back_to_the_air_is_held_by_a_contact_that_is_only_kept(self):
        self.start(self.UNDER, depth=2)
        self.forget_water()
        self.burn()
        state = self.engine.observe()
        self.assertLessEqual({"leave_pull", "leave_ice", "ride_bubbles"}, FIRE_BREATHES)  # sorties de B1
        for name in FIRE_BREATHES:
            with self.subTest(name):
                self.assertIn(name, INTERNAL_RULES)
                self.assertIsNone(self.control.fire_alert(state, name))
        self.assertEqual(self.control.fire_alert(state, "swim_segment"), "lava")

    def test_seen_lava_beside_seen_water_does_not_hold_the_breathing(self):
        self.start(self.UNDER, depth=2)
        self.fluids.observe((109, 64, 100), "minecraft:lava", 2.0)
        self.world.position[0] = 110.0  # le corps touche la case de lave et sa voisine d'eau
        self.assertNotIn("fire_first", self.propose("stay_afloat", seconds=5).get("reason", ""))

    def test_an_expired_contact_holds_nothing(self):
        self.start(SAFE)
        self.burn()
        self.assertIn("fire_first", self.other_action())
        self.clock.advance(15.1)
        self.assertNotIn("fire_first", self.other_action())

    def test_a_reaction_that_cannot_run_gives_way(self):
        def unknown_mouse():
            raise InputRefused("unknown_mouse_settings", "sensibilité inconnue")

        def outside():
            self.control.zone = SimpleNamespace(contains=lambda position, margin=0.0: False)
        for code, change in (("out_of_zone", outside),
                             ("unknown_mouse_settings", lambda: setattr(self.control, "calibration", unknown_mouse))):
            with self.subTest(code):
                self.start()
                change()
                self.assertIn("fire_first", self.other_action())
                self.assertEqual(self.propose()["detail_code"], code)
                self.assertNotIn("fire_first", self.other_action())
                self.assertEqual(self.keys, [])

    def test_margin_ground_without_water_gives_way(self):
        self.start()
        for cell in [cell for cell in self.terrain.cells if (cell[0], cell[2]) not in LAVA_POOL | {(104, 100)}]:
            del self.terrain.cells[cell]
        result = self.propose()
        self.assertEqual((result["status"], result["fire"]["reason"]), ("failed", "margin_ground"), result)
        self.assertNotIn("fire_first", self.other_action())

    def test_lost_readings_leave_a_session_that_goes_on(self):
        self.start()
        self.when(lambda world: "forward" in world.keys, lambda world: setattr(world, "blind", lambda now: True))
        self.assertEqual(self.propose()["status"], "uncertain")
        self.assertEqual(self.engine.reconcile()["status"], "failed")
        self.assertIsNone(self.engine.pending)
        self.world.blind = lambda now: False
        self.assertEqual(self.propose()["status"], "confirmed")

    def test_an_interrupted_reaction_does_not_hold_the_breathing(self):
        self.start()
        self.when(lambda world: "jump" in world.keys and world.in_water,
                  lambda world: setattr(self.desktop, "stop_file", True))
        self.assertEqual(self.propose()["status"], "uncertain")
        self.desktop.stop_file, pending = False, self.engine.pending
        self.assertEqual(self.propose("stay_afloat", seconds=5)["status"], "confirmed")
        self.assertIs(self.engine.pending, pending)
        self.clock.advance(0.5)  # touches relâchées, le joueur s'enfonce dans l'eau vue
        self.assertEqual(self.engine.reconcile()["fire"]["status"], "extinguished")
        self.assertIsNone(self.engine.pending)

    def left(self, action, position=IN_LAVA):
        """Effet incertain d'``action``, puis réaction demandée."""
        self.start(position)
        seen = self.engine.observe()
        x, _, z = seen.reading.position
        self.held = (replace(seen, reading=replace(seen.reading, position=(x, 66.0, z))), action)
        self.engine.pending = self.held
        return self.propose()

    def test_a_walk_left_by_the_escape_is_closed_as_unknown(self):
        self.left(Action("walk_segment", target=(105.5, 65.0, 100.5)))
        self.assertIs(self.engine.pending, self.held)
        self.assertEqual(self.propose("stay_afloat", seconds=5)["status"], "confirmed")
        self.assertIs(self.engine.pending, self.held)
        self.assertEqual(self.propose("swim_segment", to=[109, 100])["status"], "refused")
        result = self.engine.reconcile()
        self.assertEqual((result["status"], result["effect"]), ("failed", "unknown"), result)
        self.assertIn("left_by_fire", result["reason"])
        self.assertIsNone(self.engine.pending)

    def test_an_inventory_effect_is_never_closed_but_does_not_hold_the_breathing(self):
        self.left(Action("transfer_exact", target=(102, 65, 100), item="minecraft:coal", quantity=1))
        self.assertEqual(self.propose("stay_afloat", seconds=5)["status"], "confirmed")
        self.assertEqual(self.engine.reconcile()["status"], "uncertain")
        self.assertIs(self.engine.pending, self.held)

    def test_without_a_proven_contact_an_uncertain_effect_stays_as_it_was(self):
        result = self.left(Action("walk_segment", target=(105.5, 65.0, 102.5)), SAFE)
        self.assertEqual(result["detail_code"], "not_burning", result)
        self.assertEqual(self.propose("stay_afloat", seconds=5)["status"], "refused")
        self.assertEqual(self.engine.reconcile()["status"], "uncertain")
        self.assertIs(self.engine.pending, self.held)


class EngineTests(EngineCase):
    def test_the_reaction_is_confirmed_although_health_went_down(self):
        self.start()
        result = self.propose()
        self.assertEqual((result["status"], result["fire"]["status"]), ("confirmed", "extinguished"), result)
        self.assertLess(self.world.health, 80)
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
        self.assertNotIn("fire_first", self.other_action())
        self.burn()
        self.assertIn("fire_first", self.other_action())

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
        self.assertEqual(self.propose("swim_segment", to=[109, 100])["status"], "refused")


class NewContactTests(EngineCase):
    """B5 : après une réaction sans issue, cartes inchangées, un nouveau contact rend la priorité à ``escape_fire`` ; le
    même contact, au même endroit, ne la rend pas."""

    HERE, BESIDE, FURTHER = IN_LAVA, (102.5, 64.2, 100.5), (101.5, 64.2, 100.5)

    def abandon(self, **options):
        """Réaction refusée dans la lave, en ``HERE`` : ni sol ni eau connus, aucune touche pressée."""
        self.start(**options)
        self.world.health = 1000  # les règles seules sont jugées ici, pas la durée de survie
        self.forget_ground()
        self.forget_water()
        self.react()

    def react(self):
        result = self.propose()
        self.assertEqual((result["status"], result["detail_code"]), ("refused", "no_safe_ground"), result)

    def move(self, position):
        self.world.position, self.world.velocity = list(position), [0.0, 0.0, 0.0]

    def held(self):
        return "fire_first" in self.other_action()

    def reactions(self, *places):
        """Réactions menées chaque fois que ``fire_first`` l'exige, le joueur passant par ``places``."""
        count = 0
        for place in places:
            self.move(place)
            if self.held():
                self.react()
                count += 1
            self.assertFalse(self.held(), "la session resterait figée")
        self.assertEqual(self.keys, [])
        return count

    def test_a_contact_read_in_another_column_gives_the_priority_back(self):
        self.abandon()
        self.assertFalse(self.held())
        self.move(self.BESIDE)
        self.assertEqual((self.held(), self.held()), (True, True))  # rendue jusqu'à la réaction, pas une seule lecture
        self.react()
        self.assertFalse(self.held())

    def test_a_contact_read_after_a_reading_without_contact_gives_the_priority_back(self):
        self.abandon()
        self.move(SAFE)
        self.assertFalse(self.held())  # contact seulement retenu : rien de nouveau
        self.move(self.HERE)
        self.assertTrue(self.held())
        self.react()
        self.assertFalse(self.held())

    def test_a_way_out_read_without_any_request_counts(self):
        def fresh():
            self.engine.observe()

        def reused():  # lecture de confirmation déjà prise par le backend
            self.inputs.last_input_end = self.clock()
            self.control.observer.observe_since = lambda since, age: self.control.observer.observe()
            self.assertIsNotNone(self.control.proof_after())

        def parked():
            self.control.observer.observe_parked = self.control.observer.observe
            self.assertIsNotNone(self.control.observe_parked())
        for read in (fresh, reused, parked):
            with self.subTest(read.__name__):
                self.abandon()
                self.move(SAFE)
                read()
                self.move(self.HERE)
                self.assertTrue(self.held())

    def read_after_opening(self, **change):
        """Première lecture qui suit une ouverture, par le vrai ``ScreenControl`` ; ``change`` : champs lus autrement.
        Elle est rendue au moteur telle quelle, sans aucune entrée."""
        observer, real, asked, given = self.control.observer, self.control.observer.observe, [], []

        def observe(not_before=None):
            asked.append(not_before)
            state = real()
            given.append(replace(state, reading=replace(state.reading, **change)))
            return given[-1]
        self.control._track_open(self.clock())
        ended = self.inputs.last_input_end
        with unittest.mock.patch.object(observer, "observe", observe):
            self.assertIs(self.engine.observe(), given[0])
        self.assertEqual(len(asked), 1)
        self.assertIsNotNone(asked[0])  # c'est bien la lecture stabilisée d'après une ouverture
        self.assertIsNone(self.control._open_ended_at)
        self.assertEqual((self.inputs.last_input_end, self.keys), (ended, []))

    def test_a_way_out_read_right_after_an_opening_counts(self):
        self.abandon()
        self.move(SAFE)
        self.read_after_opening()
        self.move(self.HERE)
        self.assertTrue(self.held())

    def test_a_menu_still_open_after_an_opening_is_a_missed_reading(self):
        for screen in ("coffre", "autre"):
            with self.subTest(screen):
                self.abandon()
                self.move(SAFE)
                self.read_after_opening(screen=screen)
                self.move(self.HERE)
                self.assertFalse(self.held())

    def test_the_same_contact_never_gives_it_back(self):
        self.abandon()
        self.assertEqual(self.reactions(*[self.HERE] * 5), 0)
        self.assertEqual(self.reactions((103.2, 63.0, 100.7)), 0)  # enfoncé dans la lave, même colonne

    def test_a_missed_reading_is_neither_a_contact_nor_a_way_out(self):
        for change in ({"position": None}, {"screen": "autre"}, {"dimension": "minecraft:the_nether"}):
            with self.subTest(change):
                self.abandon()
                for place in (SAFE, self.BESIDE):
                    self.move(place)
                    state = self.control.observer.observe()
                    missed = replace(state, reading=replace(state.reading, **change))
                    with unittest.mock.patch.object(self.control.observer, "observe", return_value=missed):
                        self.assertIsNone(self.control.fire_alert(self.control.observe(), "swim_segment"))
                self.move(self.HERE)
                self.assertFalse(self.held())

    def test_a_player_going_back_and_forth_between_two_columns_reacts_once_in_each(self):
        self.abandon()
        self.assertEqual(self.reactions(*(self.BESIDE, self.HERE) * 6), 1)

    def test_a_player_going_in_and_out_reacts_a_bounded_number_of_times(self):
        self.abandon()
        self.assertEqual(self.reactions(*(SAFE, self.HERE) * 6), FIRE_RENEWALS)
        self.move(SAFE)
        self.clock.advance(15.1)  # plus rien ne prouve que le joueur brûle
        self.assertFalse(self.held())
        self.move(self.HERE)
        self.assertTrue(self.held())

    def test_ever_new_columns_are_bounded_too(self):
        self.abandon()
        columns = [(x + 0.5, 64.2, z + 0.5) for z in (99, 100, 101) for x in (101, 102, 103)]
        self.assertEqual(self.reactions(*columns), FIRE_RENEWALS)

    def test_a_reaction_that_cannot_run_gives_way_again_after_each_new_contact(self):
        def unknown_mouse():
            raise InputRefused("unknown_mouse_settings", "sensibilité inconnue")
        self.start()
        self.forget_water()
        self.control.calibration = unknown_mouse
        for place in (self.HERE, self.BESIDE):
            self.move(place)
            self.assertTrue(self.held())
            self.assertEqual(self.propose()["detail_code"], "unknown_mouse_settings")
            self.assertFalse(self.held())
        self.assertEqual(self.keys, [])

    def test_breathing_in_seen_water_still_comes_first(self):
        self.start(depth=2)
        self.world.health = 1000
        self.forget_ground()
        self.terrain.placed((110, 64, 100), "minecraft:fire", 2.0)
        self.react()
        self.move((110.0, 63.0, 100.5))  # tête sous l'eau vue, au contact d'un feu : nouveau contact
        self.assertTrue(self.held())
        self.assertNotIn("fire_first", self.propose("stay_afloat", seconds=5).get("reason", ""))

    def test_the_reaction_given_back_takes_the_player_out_again(self):
        self.start()
        self.world.health = 1000
        self.forget_water()
        for _ in range(2):
            self.move(self.HERE)
            self.assertTrue(self.held())
            result = self.propose()
            self.assertEqual((result["fire"]["reason"], result["fire"]["in_lava"]), ("no_known_water", False), result)
            self.assertFalse(self.world.in_lava)
            self.assertFalse(self.held())

    def test_a_stop_or_a_lost_focus_during_the_reaction_given_back_sends_nothing_more(self):
        for attribute in ("stop_at", "lost_focus_at"):
            with self.subTest(attribute):
                self.start()
                self.forget_water()
                self.assertEqual(self.propose()["fire"]["reason"], "no_known_water")
                self.move(self.HERE)
                self.assertTrue(self.held())
                self.when(lambda world: "forward" in world.keys,
                          lambda world, attribute=attribute: setattr(self.desktop, attribute, self.clock()))
                self.assertEqual(self.propose()["status"], "uncertain")
                self.assertEqual(self.pressed_after(), [])
                self.released()


if __name__ == "__main__":
    unittest.main()
