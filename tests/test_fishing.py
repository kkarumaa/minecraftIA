"""C3 : lecture du bouchon, déroulé d'un lancer (images synthétiques, horloge simulée) et exécution sans écran."""

import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np
from fishing_sim import CENTER, REST, SimPorts, dipping, image
from runtime import screen_fishing

from minecraftia.engine import Stopped
from minecraftia.fishing import (
    FISHING_ROD,
    FishRefused,
    Setup,
    fish_once,
    read_bobber,
    read_rod_wear,
)
from minecraftia.screen_input import InputRefused
from minecraftia.state import FocusLost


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

    def test_single_dipped_frame_is_not_a_bite(self):
        ports = SimPorts(dipping({60}))
        report = run(ports)
        self.assertEqual(report["outcome"], "no_bite")
        self.assertGreaterEqual(ports.presses[1], 10.0)

    def test_idle_bobbing_is_not_a_bite(self):
        ports = SimPorts(lambda index: [(REST[0], REST[1] + index % 2)])
        self.assertEqual(run(ports)["outcome"], "no_bite")

    def test_stops_without_striking(self):
        cases = {
            "bobber_unreadable": SimPorts(lambda _: []),
            "bobber_ambiguous": SimPorts(lambda i: [REST, (140, 140)] if i >= 60 else [REST]),
            "bobber_lost": SimPorts(lambda i: [] if i >= 60 else [REST]),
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
        self.assertEqual((control.last_fish["reason"], control.last_fish["line_in_water"]), ("stopped", True))


if __name__ == "__main__":
    unittest.main()
