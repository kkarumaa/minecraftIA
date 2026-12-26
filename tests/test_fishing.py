"""C3 : lecture du bouchon, déroulé d'un lancer (images synthétiques, horloge simulée) et exécution sans écran."""

import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np
from runtime import screen_fishing

from fishing_sim import CENTER, REST, SimPorts, dipping, image
from minecraftia.engine import Stopped
from minecraftia.fishing import (
    FISHING_ROD,
    FishRefused,
    Setup,
    cast_cells,
    fish_once,
    look_up,
    read_bobber,
    read_rod_wear,
)
from minecraftia.screen_input import InputRefused
from minecraftia.state import FocusLost
from minecraftia.water_map import FluidMap


def run(ports, wait=10):
    report = {}
    fish_once(ports, report, wait_seconds=wait, min_health=12)
    return report


class BobberTests(unittest.TestCase):
    def test_found_and_absent(self):
        found = read_bobber(image(REST), CENTER, 12)
        self.assertEqual((found.status, found.height), ("found", 8))
        self.assertAlmostEqual(found.y, REST[1] + 3.5)
        self.assertEqual(read_bobber(image(), CENTER, 12).status, "absent")

    def test_crosshair_axes_are_never_a_bobber(self):
        self.assertEqual(read_bobber(image((96, 96)), CENTER, 12).status, "absent")

    def test_doubtful_scenes(self):
        self.assertEqual(read_bobber(image(REST, (140, 140)), CENTER, 12).status, "ambiguous")
        self.assertEqual(read_bobber(image((108, 96)), CENTER, 12).status, "ambiguous")  # tronqué par le viseur
        self.assertEqual(read_bobber(image((20, 120), side=60), CENTER, 12).status, "ambiguous")
        self.assertEqual(read_bobber(image(REST, background=(5, 8, 16)), CENTER, 12).status, "dark")

    def test_brown_and_skin_are_not_red(self):
        for color in ((137, 103, 39), (180, 130, 100)):
            self.assertEqual(read_bobber(image(background=color), CENTER, 12).status, "absent")


class CastTests(unittest.TestCase):
    def test_bite_is_struck_once(self):
        ports = SimPorts(dipping(range(60, 80)))
        report = run(ports)
        self.assertEqual((report["outcome"], report["reason"], report["line_in_water"]), ("struck", "bite", False))
        self.assertEqual(len(ports.presses), 2)
        self.assertLess(ports.presses[1], 6.0)

    def test_a_bobber_hidden_for_two_frames_is_not_a_bite(self):
        ports = SimPorts(dipping({60, 61, 70, 71}))
        report = run(ports)
        self.assertEqual(report["outcome"], "no_bite")
        self.assertGreaterEqual(ports.presses[1], 10.0)

    def test_idle_bobbing_is_not_a_bite(self):
        """Houle mesurée en jeu : d'une hauteur de tache environ, de part et d'autre."""
        ports = SimPorts(lambda index: [(REST[0], REST[1] + round(9 * np.sin(index / 3)))])
        self.assertEqual(run(ports)["outcome"], "no_bite")

    def test_a_stripe_cut_by_particles_is_still_one_bobber(self):
        rgb = image()
        rgb[140:149, 40:49] = rgb[140:148, 60:71] = (208, 41, 41)
        seen = read_bobber(rgb, CENTER, 12)
        self.assertEqual((seen.status, seen.height), ("found", 9))
        rgb[170:178, 50:58] = (208, 41, 41)  # un second objet, plus bas
        self.assertEqual(read_bobber(rgb, CENTER, 12).status, "ambiguous")

    def test_a_visible_deep_dip_is_a_bite(self):
        ports = SimPorts(lambda index: [(REST[0], REST[1] + (24 if index in range(60, 80) else 0))])
        self.assertEqual(run(ports)["reason"], "bite")

    def test_a_bobber_gone_because_the_view_turned_is_not_a_bite(self):
        ports = SimPorts(dipping(range(60, 80)),
                         aim=lambda p: ((0.5, 64.0, 0.5), 20.0 if p.index > 60 else 0.0, 30.0))
        self.assertEqual(run(ports)["reason"], "water_lost")
        self.assertEqual(len(ports.presses), 1)

    def test_a_bobber_under_the_crosshair_is_uncovered_by_looking_higher(self):
        """Vu en jeu : bouchon tombé sous le viseur, jamais lu, ligne laissée à l'eau."""
        ports = SimPorts()
        ports.scene = lambda index: [REST] if len(ports.tilts) > 1 else [CENTER]
        self.assertEqual(run(ports)["outcome"], "no_bite")
        self.assertEqual(ports.tilts, [-18.0, -6.0, 24.0])

    def test_the_look_follows_the_cast(self):
        self.assertEqual([look_up(pitch) for pitch in (-10, 25, 32, 80)], [8.0, 15.0, 19.2, 24.0])

    def test_stops_without_striking(self):
        cases = {
            "bobber_unreadable": SimPorts(lambda _: []),
            "bobber_ambiguous": SimPorts(lambda i: [REST, (140, 140)] if i >= 60 else [REST]),
            "view_moved": SimPorts(lambda i: [(REST[0] + 40, REST[1] + 8)] if i >= 60 else [REST]),
            "too_dark": SimPorts(dark_at=60),
            "frames_too_sparse": SimPorts(dipping(range(60, 80)), slow_at=60),
        }
        for reason, ports in cases.items():
            with self.subTest(reason):
                report = run(ports)
                self.assertEqual((report["outcome"], report["reason"]), ("stopped", reason))
                self.assertEqual(len(ports.presses), 1)
                self.assertTrue(report["line_in_water"])

    def test_refusals_send_nothing(self):
        def setup(**changes):
            values = {"game_view": True, "held": FISHING_ROD, "health": 20, "fluid": "minecraft:water", "wear": 13}
            return Setup(**{**values, **changes})

        cases = {
            "not_game_view": SimPorts(setup=setup(game_view=False)),
            "rod_not_held": SimPorts(setup=setup(held=None)),
            "health_unknown": SimPorts(setup=setup(health=None)),
            "low_health": SimPorts(setup=setup(health=8)),
            "rod_wear_unreadable": SimPorts(setup=setup(wear=None)),
            "rod_worn": SimPorts(setup=setup(wear=2)),
            "water_not_targeted": SimPorts(setup=setup(fluid="minecraft:lava")),
            "aim_unreadable": SimPorts(aim=lambda _: None),
            "line_already_out": SimPorts(before=(REST,)),
            "bobber_ambiguous": SimPorts(before=(REST, (140, 140))),
        }
        for code, ports in cases.items():
            with self.subTest(code):
                with self.assertRaises(FishRefused) as caught:
                    run(ports)
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(ports.presses, [])

    def test_health_and_water_watched_while_waiting(self):
        cases = {
            "damage_taken": SimPorts(health=lambda p: 14 if p.t > 4 else 20),
            "low_health": SimPorts(health=lambda p: 6 if p.t > 4 else 20),
            "health_unknown": SimPorts(health=lambda p: None),
            "water_lost": SimPorts(aim=lambda p: ((0.5, 64.0, 0.5), 20.0 if p.t > 4 else 0.0, 30.0)),
        }
        for reason, ports in cases.items():
            with self.subTest(reason):
                self.assertEqual(run(ports)["reason"], reason)
                self.assertEqual(len(ports.presses), 1)

    def test_damage_just_before_the_strike(self):
        ports = SimPorts(dipping(range(60, 80)), health=lambda p: 6 if p.index > 60 else 20)
        self.assertEqual(run(ports)["reason"], "low_health")
        self.assertEqual(len(ports.presses), 1)

    def test_emergency_and_focus_send_nothing_more(self):
        for error in (Stopped("F8"), FocusLost("focus")):
            with self.subTest(type(error).__name__):
                ports = SimPorts(dipping(range(60, 80)), raise_at=4.0, error=error)
                report = {}
                with self.assertRaises(type(error)):
                    fish_once(ports, report, wait_seconds=10, min_health=12)
                self.assertEqual(len(ports.presses), 1)
                self.assertTrue(report["line_in_water"])

    def test_view_raised_after_the_cast_and_given_back(self):
        ports = SimPorts(dipping(range(60, 80)))
        run(ports)
        self.assertEqual(ports.tilts, [-18.0, 18.0])
        blocked = SimPorts()
        blocked.tilt_ok = False
        self.assertEqual(run(blocked)["reason"], "look_failed")
        self.assertEqual(len(blocked.presses), 1)

    def test_slow_checks_stop_without_striking(self):
        """Santé ou visée relues pendant l'attente plus lentes que ``MAX_GAP`` : arrêt, pas de seconde impulsion."""
        def slow(value):
            def check(ports):
                if ports.presses:  # la visée d'avant le lancer reste rapide
                    ports.pause(0.5)
                return value
            return check

        for name, options in (("health", {"health": slow(20)}),
                              ("aim", {"aim": slow(((0.5, 64.0, 0.5), 0.0, 30.0))})):
            with self.subTest(name):
                ports = SimPorts(dipping(range(60, 80)), **options)
                self.assertEqual(run(ports)["reason"], "frames_too_sparse")
                self.assertEqual(len(ports.presses), 1)

    def test_cast_cells_are_deterministic_and_in_range(self):
        fluids = FluidMap()
        for cell in ((5, 63, 0), (0, 63, 4), (2, 63, 0), (12, 63, 0), (0, 63, -6), (6, 70, 0)):
            fluids.observe(cell, "minecraft:water", 1.0)
        fluids.observe((-5, 63, 0), "minecraft:water", 1.0)
        fluids.observe((-5, 64, 0), "minecraft:water", 1.0)  # (-5, 63, 0) n'est pas la surface
        fluids.observe((4, 63, 3), "minecraft:lava", 1.0)
        found = cast_cells(fluids, (0.5, 65.0, 0.5))
        self.assertEqual(found, ((-5, 64, 0), (5, 63, 0), (0, 63, -6), (0, 63, 4)))
        self.assertEqual(cast_cells(fluids, (0.5, 65.0, 0.5), lambda point: point[0] > 1), ((5, 63, 0),))

    def test_a_red_catch_flying_by_is_not_the_bobber(self):
        ports = SimPorts(dipping(range(60, 80)), stuck=True)
        see = ports.view
        def view():
            ports.stuck = len(ports.presses) < 2 or ports.t < ports.presses[1] + 0.9
            return see()
        ports.view = view
        self.assertEqual(run(ports)["outcome"], "struck")

    def test_line_not_reeled(self):
        report = run(SimPorts(dipping(range(60, 80)), stuck=True))
        self.assertEqual((report["outcome"], report["reason"], report["line_in_water"]),
                         ("stopped", "line_not_reeled", True))


class RodWearTests(unittest.TestCase):
    def icon(self, fill, scale=2):
        icon = np.full((16 * scale, 16 * scale, 3), 90, dtype=np.uint8)
        if fill is not None:
            icon[13 * scale:15 * scale, 2 * scale:15 * scale] = 0
            icon[13 * scale:14 * scale, 2 * scale:(2 + fill) * scale] = (255, 40, 0)
        return icon

    def test_bar(self):
        self.assertEqual(read_rod_wear(self.icon(None), 2), 13)
        self.assertEqual(read_rod_wear(self.icon(9), 2), 9)
        self.assertEqual(read_rod_wear(self.icon(1), 2), 1)

    def test_doubtful_bar(self):
        icon = self.icon(4)
        icon[13 * 2 + 1, 12 * 2 + 1] = (90, 90, 90)
        self.assertIsNone(read_rod_wear(icon, 2))
        self.assertIsNone(read_rod_wear(self.icon(4), 3))


class ScreenRunTests(unittest.TestCase):
    def control(self):
        return SimpleNamespace(stack_pending=None, survival_limits=None, last_fish=None,
                               observer=SimpleNamespace(profile=None), _internal_request=lambda action: None,
                               _journal=lambda *args: None)

    def run_fish(self, control, ports):
        with mock.patch.object(screen_fishing, "resolve_binding", return_value=2):
            screen_fishing.run_fish(control, SimpleNamespace(seconds=10.0), None, ports=ports)

    def test_report_is_kept(self):
        control = self.control()
        self.run_fish(control, SimPorts(dipping(range(60, 80))))
        self.assertEqual(control.last_fish["outcome"], "struck")

    def test_refusal_is_an_input_refusal(self):
        control = self.control()
        with self.assertRaises(InputRefused) as caught:
            self.run_fish(control, SimPorts(before=(REST,)))
        self.assertEqual(caught.exception.code, "line_already_out")
        self.assertTrue(control.last_fish["line_in_water"])

    def test_interruption_reports_the_line(self):
        control = self.control()
        with self.assertRaises(Stopped):
            self.run_fish(control, SimPorts(raise_at=3.0, error=Stopped("F8")))
        # Attendu changé (correction demandée) : après une interruption, la ligne est inconnue jusqu'à sa relecture.
        self.assertEqual((control.last_fish["reason"], control.last_fish["line_in_water"]), ("stopped", None))


if __name__ == "__main__":
    unittest.main()
