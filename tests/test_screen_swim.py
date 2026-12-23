"""Nage au backend écran (``runtime.screen_swim``) et au moteur : EAU-03, EAU-04, EAU-07, EAU-08. **En simulation** :
``ScreenInputs`` réel, bureau simulé, eau de ``water_sim``, horloge simulée ; aucune fenêtre, aucune entrée réelle."""

import math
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
from runtime.screen_swim import SWIM_CAPABILITIES, ScreenSwimmer, WaterReader

import screen_fixtures as fx
import vitals_fixtures as vf
from minecraftia.engine import RULES, Engine, Observation
from minecraftia.screen_input import DEFAULT_LIMITS, resolve_binding
from minecraftia.screen_observation import Interface
from minecraftia.state import Config, FocusLost, Reading, Uncertain
from minecraftia.swim import DEFAULT_SWIM_LIMITS, Shore, SwimRefused, center, flat
from minecraftia.water_map import WATER
from test_water_map import field
from test_water_map import reading as f3_reading
from water_sim import STONE, WATER_ID, WaterWorld

CONFIG = Config.load(ROOT / "config.example.json")  # coordonnées fictives
LEVEL = 64
POND = {(x, z) for x in range(101, 110) for z in range(99, 102)}
ASHORE, AFLOAT, FAR = (100.5, 65.0, 100.5), (101.5, 64.2, 100.5), (109.5, 64.2, 100.5)
LAVA = "minecraft:lava"


class SwimCase(unittest.TestCase):
    def build(self, position=AFLOAT, *, zone_ok=lambda position: True, **options):
        self.clock = fx.FakeClock()
        self.profile = fx.options_profile("options_default_qwerty.txt")
        codes = {resolve_binding(self.profile, f"key.{name}"): name for name in ("jump", "forward")}
        self.world = WaterWorld(self.clock, POND, position, codes=codes, **options)
        self.terrain, self.fluids = self.world.maps()
        self.desktop, self.keys = fx.FakeDesktop(self.clock), []
        self.zone_ok = zone_ok

        def on_input(event):
            if event[0] == "key":
                self.keys.append((self.clock(), codes[event[1]], event[2]))
            self.world.on_input(event)
        self.desktop.on_input = on_input
        self.inputs = fx.screen_inputs(self.desktop, fx.FakeFrameSource(self.clock), clock=self.clock)
        return self.swimmer()

    def swimmer(self, *, reader=None, entries=()):
        def face(yaw):
            self.world.yaw = yaw
        self.current = ScreenSwimmer(
            self.inputs, reader or self.world, self.profile, self.terrain, self.fluids, zone_ok=self.zone_ok,
            gain=lambda: self.world.gain, look_limits=DEFAULT_LIMITS, face=face, entries=entries)
        return self.current

    def only_banks(self, *columns):
        """Seules ces berges restent prouvées sèches (les autres : ligne de fluide hors de l'écran)."""
        for cell in [cell for cell in self.fluids.cells
                     if (cell[0], cell[2]) not in POND and (cell[0], cell[2]) not in columns]:
            del self.fluids.cells[cell]

    def close_banks(self, *columns):
        """Toute berge hors de ``columns`` est connue fermée (bloc à hauteur de tête). Ajouté en A4 : « si le seul doute
        porte sur la case des pieds, accepte-la comme sortie à essayer », donc effacer une preuve ne ferme plus une
        berge."""
        for x in range(98, 113):
            for z in range(96, 105):
                if (x, z) not in POND and (x, z) not in columns:
                    self.terrain.placed((x, LEVEL + 2, z), STONE, 2.0)

    def when(self, condition, effect):
        """``effect(monde)`` une seule fois, au premier pas où ``condition(monde)`` est vraie."""
        done = []

        def on_tick(world):
            if not done and condition(world):
                done.append(True)
                effect(world)
        self.world.on_tick = on_tick

    def pressed(self, name):
        return [at for at, key, down in self.keys if key == name and down]

    def released(self):
        self.assertEqual((self.desktop.down, self.world.keys), (set(), set()))

    def ends(self, status, reason, *, in_water=True):
        report = self.current.report()
        self.assertEqual((report["status"], report["reason"], report["in_water"]), (status, reason, in_water), report)
        self.released()
        return report


class SegmentTests(SwimCase):
    def test_a_segment_arrives_with_the_head_out_and_a_distinct_proof(self):
        swimmer = self.build().swim((108, 100))
        self.assertTrue(self.ends("arrived", "arrived")["head_out"])
        self.assertEqual(swimmer.legs, 1)
        self.assertLessEqual(math.dist(flat(swimmer.final.position), center((108, 100))),
                             DEFAULT_SWIM_LIMITS.end_tolerance)
        stop = max(at for at, key, down in self.keys if key == "forward" and not down)
        self.assertGreaterEqual(swimmer.final.at - stop, DEFAULT_SWIM_LIMITS.settle)
        self.assertGreater(max(at for at, key, down in self.keys if key == "jump" and not down), stop)

    def test_a_refused_line_never_presses_forward_and_still_surfaces(self):
        cases = (("unseen_on_path", lambda: self.fluids.cells.pop((104, LEVEL, 100))),
                 ("hazard_on_path", lambda: self.fluids.observe((104, LEVEL, 99), LAVA, 2.0)),
                 ("path_blocked", lambda: self.terrain.placed((104, LEVEL + 1, 100), STONE, 2.0)),
                 ("out_of_zone", lambda: setattr(self, "zone_ok", lambda position: position[0] < 107)))
        for reason, change in cases:
            with self.subTest(reason):
                self.build()
                change()
                self.swimmer().swim((108, 100))
                self.assertTrue(self.ends("stopped", reason)["head_out"])
                self.assertEqual(self.pressed("forward"), [])

    def test_a_player_ashore_is_refused_without_any_input(self):
        swimmer = self.build(ASHORE)
        for request in (lambda: swimmer.swim((108, 100)), swimmer.leave):
            with self.assertRaises(SwimRefused) as caught:
                request()
            self.assertEqual(caught.exception.code, "not_in_water")
        self.assertEqual((self.keys, swimmer.emitted), ([], False))


class CurrentTests(SwimCase):
    def test_a_side_current_is_measured_and_compensated(self):
        swimmer = self.build(current=(0.0, 0.4)).swim((108, 100))
        self.ends("arrived", "arrived")
        self.assertAlmostEqual(swimmer.drift[1], 0.4, delta=0.1)

    def test_an_obstacle_is_passed_by_another_route(self):
        swimmer = self.build(hidden={(105, LEVEL, 100), (105, LEVEL + 1, 100)}).swim((108, 100))
        self.ends("arrived", "arrived")
        self.assertGreater(swimmer.legs, 1)

    def test_without_another_route_the_swimmer_goes_to_the_nearest_bank(self):
        wall = {(105, y, z) for y in (LEVEL, LEVEL + 1) for z in (99, 100, 101)}
        self.build(hidden=wall).swim((108, 100))
        report = self.ends("stopped", "path_blocked")
        self.assertIsNotNone(report["bank"])
        self.assertTrue(report["head_out"])
        self.assertLess(self.world.position[0], 105)

    def test_a_current_too_strong_never_ends_as_an_arrival(self):
        self.build((106.5, 64.2, 100.5), current=(-1.7, 0.0)).swim((108, 100))
        report = self.current.report()
        self.assertEqual((report["status"], report["in_water"], report["head_out"]), ("stopped", True, True), report)
        self.released()


class StopTests(SwimCase):
    """EAU-07 : tout arrêt ordinaire en route finit par une remontée bornée, jamais par une nouvelle avance."""

    def stop(self, effect, reason, *, sink=True, **options):
        self.build(**options)

        def change(world):
            self.changed = self.clock()
            if sink:
                world.position[1], world.velocity[1] = 62.0, 0.0
            effect(world)
        self.when(lambda world: world.position[0] > 104, change)
        self.current.swim((108, 100))
        report = self.ends("stopped", reason)
        self.assertTrue(report["head_out"])  # remontée faite, même après avoir coulé
        self.assertFalse(self.world.head_under)
        self.assertEqual([at for at in self.pressed("forward") if at > self.changed], [])
        self.assertLess(self.clock() - self.changed, 12.0)

    def test_low_air(self):
        self.stop(lambda world: setattr(world, "shown_air", lambda air: 10), "low_air")

    def test_unreadable_air(self):
        self.stop(lambda world: setattr(world, "shown_air", lambda air: None), "air_unknown")

    def test_a_loss_of_health(self):
        self.stop(lambda world: setattr(world, "health", 19), "damage")

    def test_a_head_that_stays_under(self):
        def drag(world):
            until, tick = self.clock() + 1.5, self.world.on_tick

            def hold_down(sim):
                tick(sim)
                if self.clock() < until:
                    sim.position[1], sim.velocity[1] = 62.0, 0.0
            world.on_tick = hold_down
        self.stop(drag, "head_under")

    def test_readings_lost_for_a_moment(self):
        def blind(world):
            until = self.clock() + 0.8
            world.blind = lambda now: now < until
        self.stop(blind, "unreadable", sink=False)

    def test_the_edge_of_the_zone(self):
        self.build(zone_ok=lambda position: position[0] < 105 or position[0] > 108.2 and position[1] == LEVEL + 8 / 9)
        self.current.swim((108, 100))
        self.assertTrue(self.ends("stopped", "out_of_zone")["head_out"])
        self.assertLess(self.world.position[0], 106)

    def test_readings_lost_for_good_end_uncertain_and_bounded(self):
        self.build()
        self.when(lambda world: world.position[0] > 104,
                  lambda world: setattr(world, "blind", lambda now: True))
        began = self.clock()
        self.current.swim((108, 100))
        self.ends("uncertain", "unreadable")
        self.assertLess(self.clock() - began, 25.0)


class InterruptionTests(SwimCase):
    """Arrêt d'urgence, focus perdu, exception : tout est relâché et plus aucune touche n'est pressée."""

    REQUESTS = {"swim": (AFLOAT, lambda swimmer: swimmer.swim((108, 100)), True),
                "enter": (ASHORE, lambda swimmer: swimmer.enter((101, 100)), None),
                "leave": (AFLOAT, lambda swimmer: swimmer.leave(), True)}

    def interrupt(self, name, effect, code):
        position, request, in_water = self.REQUESTS[name]
        self.build(position)
        cut = []

        def change(world):
            cut.append(self.clock())
            effect()
        self.when(lambda world: "forward" in world.keys, change)
        with self.assertRaises(InputAborted) as caught:
            request(self.current)
        self.ends("interrupted", code, in_water=in_water)
        self.assertTrue(caught.exception.emitted)
        self.assertEqual([entry for entry in self.keys if entry[0] > cut[0] and entry[2]], [])
        self.assertLess(self.clock() - cut[0], 0.1)

    def test_an_emergency_stop(self):
        for name in self.REQUESTS:
            with self.subTest(name):
                self.interrupt(name, lambda: setattr(self.desktop, "stop_at", self.clock()), "stopped")

    def test_a_lost_focus(self):
        for name in self.REQUESTS:
            with self.subTest(name):
                self.interrupt(name, lambda: setattr(self.desktop, "lost_focus_at", self.clock()), "focus_lost")

    def test_a_focus_lost_seen_by_the_reader(self):
        for name in self.REQUESTS:
            with self.subTest(name):
                def broken(now):
                    raise FocusLost("focus")
                self.interrupt(name, lambda broken=broken: setattr(self.world, "blind", broken), "focus_lost")

    def test_an_unexpected_error_is_followed_by_a_bounded_rise(self):
        """Changé en A4. Motif : « une erreur imprévue en nage (ni urgence ni focus) est suivie d'une remontée, comme
        dans screen_dive.py ». Seul le saut est pressé, l'erreur est rendue comme avant ; une erreur qui dure coupe
        aussi la remontée, sans autre essai."""
        for lasting in (False, True):
            for name, (position, request, in_water) in self.REQUESTS.items():
                with self.subTest(name=name, lasting=lasting):
                    self.build(position)
                    marks = []

                    def broken(now, lasting=lasting, marks=marks):
                        if lasting or len(marks) == 1:
                            marks.append("raised")
                            raise RuntimeError("panne")
                        return False

                    def change(world, broken=broken, marks=marks):
                        marks.append(len(self.keys))
                        world.blind = broken
                    self.when(lambda world: "forward" in world.keys, change)
                    with self.assertRaises(InputAborted) as caught:
                        request(self.current)
                    report = self.ends("interrupted", "error", in_water=in_water)
                    self.assertTrue(caught.exception.emitted)
                    pressed = [key for _, key, down in self.keys[marks[0]:] if down]
                    self.assertEqual(pressed, ["jump"])
                    self.assertIs(report["head_out"], None if lasting else True)

    def test_a_cut_between_two_holds_is_never_a_refusal_without_input(self):
        swimmer = self.build()
        swimmer._begin(None)
        swimmer.float_up()
        self.desktop.stop_file = True
        with self.assertRaises(InputAborted) as caught:
            swimmer.float_up()
        self.assertTrue(caught.exception.emitted)
        self.released()


class EnterTests(SwimCase):
    def test_entering_keeps_the_dry_cell_as_a_return_bank(self):
        swimmer = self.build(ASHORE).enter((101, 100))
        self.assertTrue(self.ends("entered", "entered")["head_out"])
        self.assertEqual((swimmer.entry.feet, swimmer.entry.source), ((100, 65, 100), "entry"))
        self.assertTrue(self.world.column() in POND)

    def test_the_entry_cell_serves_when_no_bank_is_proven(self):
        self.build(ASHORE)
        self.only_banks()
        entry = self.current.enter((101, 100)).entry
        self.swimmer(entries=(entry,)).leave()
        self.assertEqual(self.ends("landed", "landed", in_water=False)["bank"], [100, 65, 100])

    def test_refusals_press_nothing(self):
        cases = (("unseen_water", lambda: self.fluids.cells.pop((101, LEVEL, 100))),
                 ("hazard_on_path", lambda: self.fluids.observe((102, LEVEL, 100), LAVA, 2.0)),
                 ("path_blocked", lambda: self.terrain.placed((101, LEVEL + 2, 100), STONE, 2.0)),
                 ("no_return_bank", lambda: self.terrain.placed((100, LEVEL + 2, 100), STONE, 2.0)),
                 ("out_of_zone", lambda: setattr(self, "zone_ok", lambda position: position[0] < 101)),
                 ("vitals_unreadable", lambda: setattr(self.world, "shown_air", lambda air: None)),
                 ("low_air", lambda: setattr(self.world, "shown_air", lambda air: 10)),
                 ("low_health", lambda: setattr(self.world, "health", 11)),
                 ("unreadable", lambda: setattr(self.world, "blind", lambda now: True)))
        for code, change in cases:
            with self.subTest(code):
                self.build(ASHORE)
                change()
                with self.assertRaises(SwimRefused) as caught:
                    self.swimmer().enter((101, 100))
                self.assertEqual((caught.exception.code, self.keys), (code, []))
        self.build(ASHORE)
        with self.assertRaises(SwimRefused) as caught:
            self.current.enter((103, 100))
        self.assertEqual((caught.exception.code, self.keys), ("not_adjacent", []))

    def test_an_entry_that_does_not_happen_is_a_known_stop_ashore(self):
        self.build(ASHORE, hidden={(101, LEVEL + 1, 100), (101, LEVEL + 2, 100)}).enter((101, 100))
        self.ends("stopped", "not_entered", in_water=False)
        self.assertEqual(self.pressed("jump"), [])


class LeaveTests(SwimCase):
    def test_leaving_stands_the_player_on_the_bank(self):
        swimmer = self.build().leave()
        report = self.ends("landed", "landed", in_water=False)
        self.assertEqual((report["bank"], swimmer.tries), ([100, 65, 100], 1))
        self.assertAlmostEqual(self.world.position[1], 65.0)
        self.assertTrue(self.world.on_ground)

    def test_a_missed_bank_is_tried_three_times_then_another_one_is_used(self):
        self.build(FAR, hidden={(110, LEVEL + 1, 100), (110, LEVEL + 2, 100)})
        self.only_banks((110, 100), (100, 100))
        swimmer = self.current.leave()
        report = self.ends("landed", "landed", in_water=False)
        self.assertEqual((report["bank"], swimmer.tries), ([100, 65, 100], DEFAULT_SWIM_LIMITS.exit_tries + 1))

    def test_after_every_bank_the_exit_fails_with_the_head_kept_out(self):
        self.build(FAR, hidden={(110, LEVEL + 1, 100), (110, LEVEL + 2, 100)})
        self.only_banks((110, 100))
        self.close_banks((110, 100))
        swimmer = self.current.leave()
        self.assertTrue(self.ends("exit_failed", "exit_missed")["head_out"])
        self.assertEqual(swimmer.tries, DEFAULT_SWIM_LIMITS.exit_tries)
        self.assertAlmostEqual(swimmer.afloat, DEFAULT_SWIM_LIMITS.afloat_seconds, delta=0.1)
        self.assertFalse(self.world.head_under)

    def test_a_failed_exit_keeps_the_head_out_for_all_the_time_the_session_allows(self):
        self.build(FAR, hidden={(110, LEVEL + 1, 100), (110, LEVEL + 2, 100)})
        self.only_banks((110, 100))
        self.close_banks((110, 100))
        under = []
        self.world.on_tick = lambda world: under.append(world.head_under)
        began = self.clock()
        swimmer = self.current.leave(seconds=120)
        self.assertTrue(self.ends("exit_failed", "exit_missed")["head_out"])
        self.assertGreaterEqual(self.clock() - began, 119.9)
        self.assertLess(self.clock() - began, 121.0)
        self.assertGreater(swimmer.afloat, 60.0)  # au-delà de toute borne fixe de 20 s et d'un seul maintien
        self.assertFalse(any(under))

    def test_the_time_of_the_session_also_ends_the_tries(self):
        self.build(FAR, hidden={(110, LEVEL + 1, 100), (110, LEVEL + 2, 100)})
        self.only_banks((110, 100))
        swimmer = self.current.leave(seconds=5)
        self.assertTrue(self.ends("exit_failed", "time_spent")["head_out"])
        self.assertLess(swimmer.tries, DEFAULT_SWIM_LIMITS.exit_tries)

    def test_without_any_known_bank_nothing_is_guessed(self):
        self.build()
        self.only_banks()
        self.current.leave()
        self.ends("exit_failed", "no_known_bank")
        self.assertEqual(self.pressed("forward"), [])


class AsideTests(SwimCase):
    """A8 : berge visée murée sur sa seule case. Parti un peu de côté, le joueur glisse le long du mur au premier essai,
    puis monte sur la colonne voisine au deuxième."""

    WALL = {(110, LEVEL + 1, 100), (110, LEVEL + 2, 100)}
    START = (109.5, 64.2, 100.55)

    def slide(self, effect=lambda world: None, *, when=lambda world: True, **options):
        """``effect(monde)`` une fois, dès que le joueur a quitté les colonnes d'eau et que ``when(monde)`` vaut."""
        self.build(self.START, hidden=self.WALL, **options)
        self.ashore, done = None, []

        def on_tick(world):
            if world.column() in POND:
                return
            if self.ashore is None:
                self.ashore = self.clock()
            if not done and when(world):
                done.append(True)
                effect(world)
        self.world.on_tick = on_tick
        return self.current

    def stopped_at_once(self, *, jumps=0):
        """Avance relâchée dès la montée, joueur resté sur la première colonne, sans saut répété."""
        up = max(at for at, key, down in self.keys if key == "forward" and not down)
        self.assertLess(up - self.ashore, 0.3)
        self.assertEqual([at for at in self.pressed("forward") if at > self.ashore], [])
        self.assertEqual(len([at for at in self.pressed("jump") if at > self.ashore]), jumps)
        self.assertTrue(self.world.on_ground)
        self.assertEqual((self.world.position[1], self.world.column()[0]), (65.0, 110))
        self.assertNotEqual(self.world.column(), (110, 100))

    def test_a_landing_on_the_next_column_is_recognised_with_the_real_bank(self):
        for seconds in (None, 60):
            with self.subTest(seconds=seconds):
                swimmer = self.slide()
                began = self.clock()
                swimmer.leave(seconds=seconds)
                report = self.ends("landed", "landed", in_water=False)
                self.stopped_at_once()
                x, z = self.world.column()
                self.assertEqual((report["bank"], swimmer.tries), ([x, 65, z], 2))
                self.assertEqual(swimmer.afloat, 0.0)
                self.assertLess(self.clock() - began, 15.0)

    def test_ground_that_is_not_proven_dry_is_neither_a_success_nor_dry_land(self):
        swimmer = self.slide()
        self.only_banks((110, 100))
        swimmer.leave(seconds=60)
        self.assertIsNone(self.ends("stopped", "bank_unproven", in_water=None)["bank"])
        self.stopped_at_once()

    def test_a_dangerous_or_forbidden_column_stops_and_is_never_a_success(self):
        def lava():
            # Dans la marge des colonnes voisines, hors de celle de la berge visée (B2 : diagonales et doutes compris).
            self.fluids.observe((111, LEVEL + 1, 103), LAVA, 2.0)

        def magma():
            for z in (101, 102, 103):
                self.terrain.placed((110, LEVEL, z), "minecraft:magma_block", 2.0)
        for reason, change, zone_ok in (
                ("lava_near", lava, lambda position: True), ("bank_hazard", magma, lambda position: True),
                ("out_of_zone", lambda: None, lambda position: position[0] < 110 or position[2] < 101)):
            with self.subTest(reason):
                swimmer = self.slide(zone_ok=zone_ok)
                change()
                swimmer.leave(seconds=60)
                self.assertIsNone(self.ends("stopped", reason, in_water=False)["bank"])
                self.stopped_at_once()

    def test_readings_lost_while_landing_are_waited_for_before_any_other_try(self):
        """Posé sans être lu : une remontée bornée (état inconnu), puis relecture sans touche, sortie reconnue."""
        def blind(world):
            until = self.clock() + 1.7
            world.blind = lambda now: now < until
        self.slide(blind, when=lambda world: "forward" not in world.keys).leave(seconds=60)
        self.ends("landed", "landed", in_water=False)
        self.stopped_at_once(jumps=1)

    def test_unseen_water_beside_the_bank_keeps_the_head_out(self):
        swimmer = self.slide()
        self.only_banks((110, 100))
        self.close_banks((110, 100))
        self.world.water |= {(110, 101), (110, 102)}
        swimmer.leave()
        report = self.current.report()
        self.assertEqual((report["status"], report["head_out"]), ("exit_failed", True), report)
        self.assertIsNot(report["in_water"], False)
        self.assertGreater(swimmer.afloat, 15.0)
        self.assertEqual((self.world.head_under, self.world.health), (False, 20))
        self.released()

    def test_an_emergency_stop_or_a_lost_focus_ends_every_input(self):
        for attribute, code in (("stop_at", "stopped"), ("lost_focus_at", "focus_lost")):
            with self.subTest(code):
                swimmer = self.slide(lambda world, attribute=attribute: setattr(
                    self.desktop, attribute, self.clock()))
                with self.assertRaises(InputAborted) as caught:
                    swimmer.leave(seconds=60)
                self.assertTrue(caught.exception.emitted)
                report = swimmer.report()
                self.assertEqual((report["status"], report["reason"]), ("interrupted", code))
                self.assertIsNot(report["in_water"], False)
                self.assertEqual([at for at, _, down in self.keys if down and at > self.ashore], [])
                self.assertLess(self.clock() - self.ashore, 0.3)
                self.released()

    def test_the_rereading_without_keys_is_guarded_too(self):
        shore = Shore((109, LEVEL, 100), (110, LEVEL + 1, 100))
        for attribute, value, code in (("stop_file", True, "stopped"), ("lost_focus_at", 0.0, "focus_lost")):
            with self.subTest(code):
                swimmer = self.build((110.5, 65.0, 101.5))
                swimmer.level, swimmer.last = LEVEL, self.world.read()
                setattr(self.desktop, attribute, value)
                with self.assertRaises(InputAborted):
                    swimmer._settled("exit_missed", shore)
                self.assertEqual((swimmer.report()["status"], swimmer.reason, self.keys), ("interrupted", code, []))


class StayTests(SwimCase):
    """Maintien à la surface, renouvelable par l'appelant, borné et surveillé à chaque fois."""

    def test_each_renewal_lasts_the_given_time_with_the_head_out(self):
        self.build()
        for _ in range(3):
            began = self.clock()
            self.swimmer().stay(45)
            self.assertTrue(self.ends("afloat", "afloat")["head_out"])
            self.assertAlmostEqual(self.clock() - began, 45.0, delta=1.0)
            self.assertFalse(self.world.head_under)
        self.assertEqual(self.pressed("forward"), [])

    def test_lost_readings_or_a_loss_of_health_end_it_early(self):
        def blind(world):
            until = self.clock() + 0.8
            world.blind = lambda now: now < until
        for reason, effect in (("unreadable", blind), ("damage", lambda world: setattr(world, "health", 19))):
            with self.subTest(reason):
                self.build()
                due = self.clock() + 10
                self.when(lambda world, due=due: self.clock() >= due, effect)
                self.current.stay(100)
                self.assertTrue(self.ends("stopped", reason)["head_out"])
                self.assertLess(self.clock() - due, 5.0)

    def test_an_emergency_stop_or_a_lost_focus_releases_at_once(self):
        for attribute, code in (("stop_at", "stopped"), ("lost_focus_at", "focus_lost")):
            with self.subTest(code):
                self.build()
                due = self.clock() + 10
                setattr(self.desktop, attribute, due)
                with self.assertRaises(InputAborted):
                    self.current.stay(100)
                self.ends("interrupted", code)
                self.assertLess(self.clock() - due, 0.1)


# ---------------------------------------------------------------------------------------------------
# Lecture de la santé et de l'air, carte des fluides
# ---------------------------------------------------------------------------------------------------

class WaterReaderTests(unittest.TestCase):
    def reader(self, *, usable=True, sprites=True, **bars):
        frame = vf.vitals_frame(2, **bars)

        def grab_band(top, height):
            row = frame.width * 3
            return SimpleNamespace(captured_at=2.0, frame=fx.FakeFrame(
                frame.width, height, bytes(frame.rgb[top * row:(top + height) * row])))
        observer = SimpleNamespace(
            profile=SimpleNamespace(gui_scale=field(2), resolution=(frame.width, frame.height)),
            config=SimpleNamespace(vitals=vf.vitals_sprites() if sprites else None,
                                   f3_style=SimpleNamespace(color=(1, 2, 3))),
            source=SimpleNamespace(grab_band=grab_band))
        track = SimpleNamespace(usable=usable, captured_at=1.9, position=field((1.0, 2.0, 3.0)), yaw=field(4.0))
        return WaterReader(SimpleNamespace(read=lambda: track), observer, lambda: 9.0)

    def test_health_and_air_come_from_the_bottom_band(self):
        reading = self.reader(health=13, air=9).read()
        self.assertEqual((reading.health, reading.air, reading.position, reading.yaw, reading.at),
                         (13, 9, (1.0, 2.0, 3.0), 4.0, 1.9))

    def test_missing_sprites_or_an_unusable_track_stay_unknown(self):
        reading = self.reader(sprites=False).read()
        self.assertEqual((reading.usable, reading.health, reading.air), (True, None, None))
        self.assertFalse(self.reader(usable=False).read().usable)


class WaterObserver:
    """Observateur complet simulé au-dessus de ``WaterWorld`` : un nageur qui flotte n'est jamais lu immobile."""

    capabilities = ("look", "walk")

    def __init__(self, world, profile, clock):
        self.world, self.profile, self.clock, self.tick, self.last_read = world, profile, clock, 0, None

    def guard(self):
        return None

    def observe(self):
        self.clock.advance(0.01)
        self.world.run()
        self.tick += 1
        self.last_read = SimpleNamespace(f3=None, observation=SimpleNamespace(
            interface=SimpleNamespace(ok=True, value=Interface.WORLD), seq=self.tick, captured_at=self.clock()))
        still = self.world.on_ground  # posé, même au fond de l'eau : F3 ne montre alors aucun mouvement
        reading = Reading(tuple(self.world.position), self.world.yaw, 0.0, CONFIG.dimension, "jour", "jeu", still, True,
                          None)
        return Observation("eau", self.tick, reading, self.clock(), metadata={
            "window": "Fictive", "focused": True, "vitals": {"health": self.world.health, "food": 20}})


class EngineTests(SwimCase):
    def start(self, position=ASHORE, **options):
        self.build(position, **options)
        self.control = control = ScreenControl(WaterObserver(self.world, self.profile, self.clock), self.inputs)
        control.internal, control.swim_reader = frozenset(SWIM_CAPABILITIES), self.world
        control.terrain, control.fluids = self.terrain, self.fluids
        control.calibration = lambda: SimpleNamespace(yaw=SimpleNamespace(degrees_per_count=self.world.gain))

        def look_by(*, to, **_):
            self.world.yaw = to[0]
            return SimpleNamespace(status="aligned", reason="", impulses=1)
        control.look_by = look_by
        patch = unittest.mock.patch("minecraftia.engine.time",
                                    SimpleNamespace(monotonic=self.clock, sleep=self.clock.advance))
        patch.start()
        self.addCleanup(patch.stop)
        self.engine = Engine(CONFIG, control)
        self.engine.started = True  # l'origine de départ est vérifiée ailleurs
        self.clock.advance(0.2)
        self.world.run()  # joueur posé, ou flottant, avant la première lecture

    def propose(self, name, internal=True, **args):
        return self.engine.propose(name, args, self.engine.observe(), internal=internal)

    def test_enter_swim_and_leave_are_confirmed_by_the_engine(self):
        self.start()
        self.only_banks()
        for name, args, status, in_water in (("enter_water", {"to": [101, 100]}, "entered", True),
                                             ("swim_segment", {"to": [107, 100]}, "arrived", True),
                                             ("stay_afloat", {"seconds": 5}, "afloat", True),
                                             ("leave_water", {"seconds": 60}, "landed", False)):
            with self.subTest(name):
                result = self.propose(name, **args)
                self.assertEqual(result["status"], "confirmed", result)
                self.assertEqual((result["swim"]["status"], result["swim"]["in_water"]), (status, in_water))
                self.released()
        self.assertEqual(self.control.entry_banks[0].feet, (100, 65, 100))
        self.assertIsNone(self.engine.pending)

    def test_an_exit_on_the_column_beside_the_aimed_bank_is_confirmed_with_the_real_one(self):
        self.start(AsideTests.START, hidden=AsideTests.WALL)
        result = self.propose("leave_water", to=[110, 100], seconds=60)
        self.assertEqual((result["status"], result["swim"]["status"], result["swim"]["in_water"]),
                         ("confirmed", "landed", False), result)
        x, z = self.world.column()
        self.assertEqual(result["swim"]["bank"], [x, 65, z])
        self.assertNotEqual((x, z), (110, 100))
        self.assertIsNone(self.engine.pending)
        self.released()

    def test_internal_only(self):
        self.start()
        self.engine.observe()
        self.assertFalse(set(SWIM_CAPABILITIES) & set(RULES))
        self.assertLessEqual(set(SWIM_CAPABILITIES), set(INTERNAL_QUALIFIED))
        self.assertEqual({entry["name"] for entry in self.engine.internal_capabilities()}, set(SWIM_CAPABILITIES))
        self.assertEqual(self.propose("enter_water", internal=False, to=[101, 100])["status"], "refused")
        self.assertEqual(self.keys, [])

    def test_a_known_stop_is_a_failure_that_leaves_nothing_pending(self):
        self.start(AFLOAT)
        self.when(lambda world: world.position[0] > 104,
                  lambda world: setattr(world, "shown_air", lambda air: 10))
        result = self.propose("swim_segment", to=[108, 100])
        self.assertEqual((result["status"], result["code"]), ("failed", "action_failed"), result)
        self.assertEqual((result["swim"]["reason"], result["swim"]["in_water"]), ("low_air", True))
        self.assertIsNone(self.engine.pending)

    def test_an_emergency_stop_signals_in_water_then_is_reconciled_without_input(self):
        self.start(AFLOAT)
        self.when(lambda world: world.position[0] > 104,
                  lambda world: setattr(self.desktop, "stop_file", True))
        result = self.propose("swim_segment", to=[108, 100])
        self.assertEqual((result["status"], result["code"]), ("uncertain", "stopped"), result)
        self.assertIs(result["swim"]["in_water"], True)
        self.released()
        self.assertEqual(self.propose("leave_water")["status"], "refused")
        count = len(self.keys)
        self.desktop.stop_file = False
        result = self.engine.reconcile()
        self.assertEqual((result["status"], result["swim"]["in_water"], len(self.keys)), ("failed", True, count))
        self.assertIsNone(self.engine.pending)
        self.assertEqual(self.propose("leave_water")["swim"]["status"], "landed")

    def reconciled_exit(self, position, change=lambda: None):
        """``leave_water`` coupée par l'arrêt d'urgence, joueur ensuite immobile à ``position``, puis réconciliation."""
        self.start(AFLOAT, depth=2)
        self.when(lambda world: "forward" in world.keys, lambda world: setattr(self.desktop, "stop_file", True))
        self.assertEqual(self.propose("leave_water", seconds=60)["status"], "uncertain")
        change()
        self.world.position, self.world.velocity = list(position), [0.0, 0.0, 0.0]
        self.clock.advance(0.2)
        self.world.run()
        self.assertEqual(tuple(self.world.position), tuple(position))
        self.desktop.stop_file, count = False, len(self.keys)
        result = self.engine.reconcile()
        self.assertEqual(len(self.keys), count)
        self.assertIsNone(self.engine.pending)
        return result

    def test_a_cut_exit_is_reconciled_as_landed_only_on_the_known_bank(self):
        result = self.reconciled_exit(ASHORE)
        self.assertEqual((result["status"], result["swim"]["status"], result["swim"]["in_water"],
                          result["swim"]["bank"]), ("confirmed", "landed", False, [100, 65, 100]), result)

    def test_a_cut_exit_at_the_bottom_of_unseen_water_is_not_a_landing(self):
        result = self.reconciled_exit((104.5, 63.0, 106.5), lambda: self.world.water.add((104, 106)))
        self.assertTrue(self.world.head_under)
        self.assertEqual((result["status"], result["swim"]["status"]), ("failed", "stopped"), result)
        self.assertIsNone(result["swim"]["in_water"])
        self.assertIn("inconnu", result["reason"])
        count = len(self.keys)
        for name in ("leave_water", "stay_afloat"):  # suite : refus clair, sans entrée, sans prétendre à la terre ferme
            with self.subTest(name):
                result = self.propose(name, seconds=5)
                self.assertEqual((result["status"], result["detail_code"]), ("refused", "not_in_water"), result)
                self.assertIsNone(result["swim"]["in_water"])
        self.assertEqual(len(self.keys), count)

    def test_a_cut_exit_at_another_height_than_the_bank_is_not_a_landing(self):
        result = self.reconciled_exit((100.5, 66.0, 100.5), lambda: self.world.hidden.add((100, 65, 100)))
        self.assertEqual((result["status"], result["swim"]["status"]), ("failed", "stopped"), result)
        self.assertIsNone(result["swim"]["in_water"])

    def test_proven_dry_ground_that_is_no_bank_is_out_of_water_but_not_a_landing(self):
        result = self.reconciled_exit((98.5, 65.0, 98.5))
        self.assertEqual((result["status"], result["swim"]["status"]), ("failed", "stopped"), result)
        self.assertIs(result["swim"]["in_water"], False)

    def test_a_grass_bank_counts_only_as_an_entry_that_is_still_open(self):
        entry = Shore((101, LEVEL, 100), (100, 65, 100), "entry")
        for entries, closed, status, in_water in (((), False, "stopped", None), ((entry,), False, "landed", False),
                                                  ((entry,), True, "stopped", None)):
            with self.subTest(entries=len(entries), closed=closed):
                def change(entries=entries, closed=closed):
                    self.only_banks()
                    self.control.entry_banks = entries
                    if closed:
                        self.terrain.placed((100, 66, 100), STONE, 2.0)
                found = self.reconciled_exit(ASHORE, change)["swim"]
                self.assertEqual((found["status"], found["in_water"]), (status, in_water), found)

    def test_a_refusal_ashore_is_reported_without_input(self):
        self.start()
        result = self.propose("leave_water")
        self.assertEqual((result["status"], result["detail_code"], self.keys), ("refused", "not_in_water", []), result)

    def test_the_zone_of_the_session_is_required_and_given_by_the_engine(self):
        self.start(AFLOAT)
        self.assertIs(self.control.zone, CONFIG.zone)
        before = self.engine.observe()
        self.control.zone = None
        self.assertNotIn("swim_segment", self.control.internal_capabilities)
        self.assertEqual(self.engine.propose("swim_segment", {"to": [105, 100]}, before, internal=True)["status"],
                         "refused")
        self.assertEqual(self.keys, [])

    def test_a_landing_is_confirmed_only_by_a_still_player_at_the_bank_height(self):
        self.start(AFLOAT)
        self.propose("leave_water")
        action = SimpleNamespace(label="leave_water")
        seen = self.engine.observe().reading
        self.control.effect_proven(action, None, SimpleNamespace(reading=seen))
        x, y, z = seen.position
        for changes in ({"stationary": False}, {"position": (x, y + 0.5, z)}, {"position": (x - 3, y, z)}):
            with self.subTest(changes), self.assertRaises(Uncertain):
                self.control.effect_proven(action, None, SimpleNamespace(
                    reading=SimpleNamespace(**{**vars(seen), **changes})))

    def test_a_scan_feeds_the_fluid_map_and_keeps_fluid_hits(self):
        self.start()
        control, cell = self.control, (100, 64, 102)
        control.fluids = type(control.fluids)()
        state = {"fluids": []}
        control.observer.last_read = SimpleNamespace(f3=f3_reading((cell, WATER_ID)))
        control._scan_fluid(state, 3)
        self.assertEqual(control.fluid_hits, {cell: {"id": WATER_ID, "scan": 3}})
        self.assertEqual(state["fluids"], [{"block": list(cell), "id": WATER_ID}])
        self.assertEqual(control.fluids.state(cell), WATER)
        control.entry_banks = ("berge",)
        control.observer.last_read = SimpleNamespace(f3=f3_reading((cell, LAVA), dimension="minecraft:the_nether"))
        control._scan_fluid(state, 4)
        self.assertEqual((control.fluids.state(cell), control.entry_banks), ("lava", ()))


if __name__ == "__main__":
    unittest.main()
