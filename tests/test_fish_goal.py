"""C3 : but ``fish`` (format, gain relu en inventaire, arrêts motivés)."""

import unittest
from types import SimpleNamespace

from minecraftia.collect_drops import PlayerReading
from minecraftia.fish_run import FishGoal, announce_fish, catch_gains
from minecraftia.goals import Outcome, parse_goal, run_goal
from minecraftia.state import Uncertain

ROD = ("minecraft:fishing_rod", 1)


def slots(*cells, filler=None):
    found = [ROD, *cells]
    return tuple(found + [filler] * (36 - len(found)))


class FakeEnv:
    config = SimpleNamespace()

    def __init__(self, inventories, casts=("struck",), offered=True):
        self.inventories, self.casts, self.offered = list(inventories), list(casts), offered
        self.t = 0.0
        self.report = None
        self.proposed = []

    def now(self):
        return self.t

    def fish_offered(self):
        return self.offered

    def fish_report(self):
        return self.report

    def fish_water_aimed(self):
        return True

    def fish_water_cells(self):
        return ()

    def propose(self, name, args):
        self.proposed.append(name)
        if name != "fish_once":
            return Outcome("confirmed")
        self.t += 10
        cast = self.casts.pop(0) if len(self.casts) > 1 else self.casts[0]
        if cast in ("struck", "no_bite"):
            self.report = {"outcome": cast, "reason": "bite" if cast == "struck" else cast, "line_in_water": False}
            return Outcome("confirmed")
        self.report = {"outcome": "stopped", "reason": cast, "line_in_water": True}
        return Outcome("confirmed" if cast == "bobber_lost" else "refused", cast, cast)

    def read_player(self, source):
        return PlayerReading(source, self.inventories.pop(0) if len(self.inventories) > 1 else self.inventories[0])

    def wait(self, seconds):
        self.t += seconds


def fish(env, **goal):
    return run_goal(env, {"kind": "fish", "quantity": 1, **goal})


class ParseTests(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(parse_goal({"kind": "fish", "quantity": 3}, None), FishGoal(3, None, 300))
        self.assertEqual(parse_goal({"kind": "fish", "item": "cod", "quantity": 2, "seconds": 60}, None),
                         FishGoal(2, "minecraft:cod", 60))
        self.assertGreater(announce_fish(FishGoal(1))["deadline_seconds"], 300)

    def test_errors(self):
        for goal in ({}, {"quantity": 0}, {"quantity": True}, {"quantity": 1, "seconds": 30},
                     {"quantity": 1, "bait": 1}):
            with self.subTest(goal), self.assertRaises(Uncertain):
                parse_goal({"kind": "fish", **goal}, None)


class CatchTests(unittest.TestCase):
    def test_a_stack_recognised_later_is_not_a_catch(self):
        self.assertEqual(catch_gains(slots(False), slots(("minecraft:cod", 5))), {})


class RunTests(unittest.TestCase):
    def test_catch_read_in_inventory(self):
        env = FakeEnv([slots(), slots(("minecraft:cod", 1))])
        report = fish(env)
        self.assertEqual((report.status, report.reason), ("succeeded", "quantity_reached"))
        self.assertEqual(report.produced, ({"item": "minecraft:cod", "count": 1},))
        self.assertEqual(env.proposed, ["hold_item", "fish_once"])

    def test_only_the_requested_item_counts(self):
        cod, salmon = ("minecraft:cod", 1), ("minecraft:salmon", 1)
        env = FakeEnv([slots(), slots(cod), slots(cod, salmon)])
        report = fish(env, item="salmon")
        self.assertEqual(report.status, "succeeded")
        self.assertEqual(report.produced, ({"item": "minecraft:salmon", "count": 1},))
        self.assertEqual(report.evidence["other"], [{"item": "minecraft:cod", "count": 1}])

    def test_a_strike_without_gain_is_not_a_success(self):
        report = fish(FakeEnv([slots()]))
        self.assertEqual((report.status, report.reason, report.produced), ("blocked", "no_gain", ()))

    def test_full_inventory_never_casts(self):
        env = FakeEnv([slots(filler=("minecraft:dirt", 64))])
        self.assertEqual(fish(env).reason, "inventory_full")
        self.assertNotIn("fish_once", env.proposed)

    def test_motivated_stops(self):
        for reason in ("rod_worn", "low_health", "water_not_targeted", "bobber_lost"):
            with self.subTest(reason):
                report = fish(FakeEnv([slots()], casts=(reason,)))
                self.assertEqual((report.status, report.reason), ("blocked", reason))
                self.assertTrue(report.evidence["line_in_water"])

    def test_no_bite_and_duration(self):
        self.assertEqual(fish(FakeEnv([slots()], casts=("no_bite",))).reason, "no_bite")
        env = FakeEnv([slots()], casts=("no_bite",))
        self.assertEqual(fish(env, seconds=60).reason, "no_bite")
        self.assertLessEqual(env.t, 60)

    def test_duration_reached_stops_casting(self):
        class SlowEnv(FakeEnv):
            def propose(self, name, args):
                if name == "fish_once":
                    self.t += 20  # en plus des 10 s d'un lancer
                return super().propose(name, args)

        env = SlowEnv([slots()], casts=("no_bite",))
        self.assertEqual(fish(env, seconds=60).reason, "budget_exhausted")
        self.assertEqual(env.proposed.count("fish_once"), 2)

    def test_not_offered(self):
        env = FakeEnv([slots()], offered=False)
        self.assertEqual(fish(env).reason, "fishing_unavailable")
        self.assertEqual(env.proposed, [])


class AimEnv(FakeEnv):
    """Eau non visée : ``found`` paraît après le balayage, ``good`` est la case dont le regard montre l'eau."""

    def __init__(self, known=(), found=(), good=None):
        super().__init__([slots(), slots(("minecraft:cod", 1))])
        self.cells, self.found, self.good = tuple(known), tuple(found), good
        self.aimed, self.scans = False, []

    def fish_water_aimed(self):
        return self.aimed

    def fish_water_cells(self):
        return self.cells

    def propose(self, name, args):
        if name != "scan_area":
            return super().propose(name, args)
        self.proposed.append(name)
        self.scans.append(args)
        if "targets" in args:
            self.aimed = tuple(args["targets"][0]) == self.good
        else:
            self.cells = self.found
        return Outcome("confirmed")


class AimTests(unittest.TestCase):
    def test_known_water_is_looked_at_before_casting(self):
        env = AimEnv(known=[(5, 63, 0), (6, 63, 0)], good=(6, 63, 0))
        self.assertEqual(fish(env).status, "succeeded")
        self.assertEqual(env.scans, [{"targets": [[5, 63, 0]], "water": True},
                                     {"targets": [[6, 63, 0]], "water": True}])
        self.assertEqual(env.proposed, ["hold_item", "scan_area", "scan_area", "fish_once"])

    def test_one_scan_discovers_water(self):
        env = AimEnv(found=[(5, 63, 0)], good=(5, 63, 0))
        self.assertEqual(fish(env).status, "succeeded")
        self.assertEqual(env.scans[0], {"band": "ground"})

    def test_no_water_in_range_never_casts(self):
        env = AimEnv()
        report = fish(env)
        self.assertEqual((report.status, report.reason), ("blocked", "no_water_in_range"))
        self.assertEqual(env.proposed, ["hold_item", "scan_area"])

    def test_aims_are_bounded(self):
        env = AimEnv(known=[(x, 63, 0) for x in range(3, 9)])
        self.assertEqual(fish(env).reason, "water_not_targeted")
        self.assertEqual(env.proposed, ["hold_item", "scan_area", "scan_area", "scan_area"])


if __name__ == "__main__":
    unittest.main()
