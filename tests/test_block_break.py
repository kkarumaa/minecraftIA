import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from minecraftia.block_break import (
    BreakLimits,
    BreakMonitor,
    BreakRefused,
    FinalReading,
    check_break,
    parse_breaking,
    permits,
    prove_break,
)
from minecraftia.screen_observation import Field, Quality, Source
from minecraftia.screen_track import TrackReading
from minecraftia.state import Uncertain, Zone

ZONE = Zone((0.0, 64.0, 0.0), (-50.0, 0.0, -50.0), (50.0, 200.0, 50.0), 30.0, 100.0)
TARGET, BLOCK = (2, 64, 0), "minecraft:oak_log"
POS, LIMITS = (0.5, 64.0, 0.5), BreakLimits()


def perms(**breaking):
    breaking.setdefault("blocks", ["minecraft:oak_log"])
    return parse_breaking({"breaking": breaking}, ZONE, {(5, 64, 5)})


def ok(value, at=0.0):
    return Field.valid(value, Source.SCREEN, 1.0, at)


def unknown(at=0.0):
    return Field.unknown(Quality.UNREADABLE, at)


def reading(at=0.0, *, position=POS, yaw=-90.0, pitch=0.0, target=TARGET, block=BLOCK, target_field=None,
            usable=True):
    """Lecture réduite. ``target_field`` : champ du bloc visé imposé (inconnu, ``None`` connu...)."""
    if not usable:
        return TrackReading(unknown(at), unknown(at), unknown(at), unknown(at), unknown(at), unknown(at), at, 0)
    tb = target_field if target_field is not None else ok(target, at)
    tid = ok(block, at) if tb.ok and tb.value is not None else unknown(at)
    return TrackReading(ok(position, at), ok(yaw, at), ok(pitch, at), tb, unknown(at), tid, at, 0)


def check(**over):
    args = dict(screen="jeu", reduced_debug=False, position=POS, yaw=-90.0, pitch=0.0, target_block=TARGET,
                target_id=BLOCK, age=0.1, target=TARGET, block=BLOCK, permissions=perms(), stations=frozenset(),
                drop=True, limits=LIMITS)
    args.update(over)
    return check_break(**args)


def final(**over):
    args = dict(screen="jeu", position=POS, yaw=-90.0, pitch=0.0, target_block=None, target_id=None)
    args.update(over)
    return FinalReading(**args)


class PermissionTests(unittest.TestCase):
    def test_absent_key_means_no_permissions(self):
        self.assertIsNone(parse_breaking({}, ZONE))
        self.assertEqual(permits(None, TARGET, BLOCK), (False, "breaking_not_permitted"))

    def test_allowed_block_in_zone(self):
        self.assertEqual(permits(perms(), TARGET, BLOCK), (True, "allowed"))
        self.assertTrue(perms().require_drop)

    def test_stations_are_never_breakable_even_when_allowed(self):
        self.assertEqual(permits(perms(blocks=["minecraft:chest"]), (5, 64, 5), "minecraft:chest"),
                         (False, "station_protected"))

    def test_area_and_radius(self):
        area = perms(area={"min": [0, 60, -2], "max": [3, 70, 2]})
        self.assertEqual(permits(area, TARGET, BLOCK), (True, "allowed"))
        self.assertEqual(permits(area, (4, 64, 0), BLOCK), (False, "outside_area"))
        radius = perms(radius=5)
        self.assertEqual(permits(radius, TARGET, BLOCK), (True, "allowed"))
        self.assertEqual(permits(radius, (10, 64, 0), BLOCK), (False, "outside_area"))
        self.assertEqual(permits(perms(), (40, 64, 0), BLOCK), (False, "outside_area"))  # hors du rayon de zone

    def test_deny_wins_and_unlisted_blocks_are_refused(self):
        self.assertEqual(permits(perms(deny=[BLOCK]), TARGET, BLOCK), (False, "block_denied"))
        self.assertEqual(permits(perms(), TARGET, "minecraft:stone"), (False, "block_not_allowed"))

    def test_tags_unknown_do_not_allow_but_do_deny(self):
        tagged = perms(blocks=["#minecraft:logs"])
        self.assertEqual(permits(tagged, TARGET, BLOCK), (False, "block_not_allowed"))
        self.assertEqual(permits(tagged, TARGET, BLOCK, lambda b, t: None), (False, "block_not_allowed"))
        self.assertEqual(permits(tagged, TARGET, BLOCK, lambda b, t: t == "minecraft:logs"), (True, "allowed"))
        denied = perms(deny=["#minecraft:logs"])
        self.assertEqual(permits(denied, TARGET, BLOCK), (False, "block_denied"))
        self.assertEqual(permits(denied, TARGET, BLOCK, lambda b, t: False), (True, "allowed"))
        self.assertEqual(permits(denied, TARGET, BLOCK, lambda b, t: None), (False, "block_denied"))

    def test_invalid_values_are_uncertain(self):
        bad = [{"blocks": []}, {"blocks": ["stone"]}, {"blocks": "minecraft:stone"}, {"blocks": [BLOCK], "deny": [1]},
               {"blocks": [BLOCK], "radius": 0}, {"blocks": [BLOCK], "radius": 31}, {"blocks": [BLOCK], "radius": True},
               {"blocks": [BLOCK], "area": {"min": [0, 0, 0], "max": [1, 1, 1]}, "radius": 3},
               {"blocks": [BLOCK], "area": {"min": [0, 0, 0], "max": [1, 1]}},
               {"blocks": [BLOCK], "area": {"min": [0, 0, 0], "max": [1.5, 1, 1]}},
               {"blocks": [BLOCK], "area": {"min": [5, 0, 0], "max": [1, 1, 1]}},
               {"blocks": [BLOCK], "area": {"min": [0, 0, 0], "max": [90, 1, 1]}},
               {"blocks": [BLOCK], "require_drop": "yes"}, {"blocks": [BLOCK], "extra": 1}]
        for breaking in bad:
            with self.subTest(breaking=breaking), self.assertRaises(Uncertain):
                parse_breaking({"breaking": breaking}, ZONE)
        with self.assertRaises(Uncertain):
            parse_breaking({"breaking": []}, ZONE)

    def test_to_dict_hides_stations(self):
        self.assertNotIn("stations", perms(radius=5, require_drop=False).to_dict())


class CheckTests(unittest.TestCase):
    def refused(self, code, **over):
        with self.assertRaises(BreakRefused) as caught:
            check(**over)
        self.assertEqual(caught.exception.code, code)

    def test_passes_and_returns_reach(self):
        # face du bloc à 1,5 bloc sur les 2 blocs qui séparent l'œil du centre, plus la réserve
        self.assertAlmostEqual(check(), (2.0 ** 2 + 1.12 ** 2) ** 0.5 * 1.5 / 2 + 0.1, places=2)

    def test_each_refusal(self):
        self.refused("not_game_view", screen="coffre")
        self.refused("reduced_debug_info", reduced_debug=True)
        self.refused("observation_stale", age=0.6)
        self.refused("observation_stale", age=None)
        self.refused("target_mismatch", target_block=(3, 64, 0))
        self.refused("target_mismatch", target_block=None)
        self.refused("block_mismatch", target_id="minecraft:stone")
        self.refused("breaking_not_permitted", permissions=None)
        self.refused("station_protected", target=(5, 64, 5), target_block=(5, 64, 5))
        self.refused("station_protected", stations={(2, 64, 0)})
        self.refused("outside_area", permissions=perms(radius=1))
        self.refused("block_denied", permissions=perms(deny=[BLOCK]))
        self.refused("block_not_allowed", permissions=perms(blocks=["minecraft:stone"]))
        self.refused("out_of_reach", position=(-5.0, 64.0, 0.5))
        self.refused("no_drop", drop=False)
        self.refused("held_item_unknown", drop=None)

    def test_drop_is_ignored_when_not_required(self):
        permissions = perms(require_drop=False)
        check(permissions=permissions, drop=False)
        check(permissions=permissions, drop=None)

    def test_refusal_is_an_uncertain(self):
        self.assertTrue(issubclass(BreakRefused, Uncertain))


class MonitorTests(unittest.TestCase):
    def monitor(self, budget=5.0):
        return BreakMonitor(TARGET, BLOCK, reading(0.0), 0.0, budget=budget, limits=LIMITS)

    def test_continues_while_the_block_is_still_targeted(self):
        m = self.monitor()
        self.assertIsNone(m.step(reading(0.1), 0.12))
        self.assertIsNone(m.step(reading(0.2), 0.22))
        self.assertEqual(m.first_seen, 0.1)
        self.assertIsNone(m.broken_at)

    def test_broken_when_another_block_or_nothing_or_other_id(self):
        cases = {"next": reading(0.3, target=(2, 64, 1)),
                 "nothing": reading(0.3, target_field=ok(None, 0.3)),
                 "id": reading(0.3, block="minecraft:dirt")}
        for name, r in cases.items():
            with self.subTest(name):
                m = self.monitor()
                self.assertIsNone(m.step(reading(0.1), 0.12))
                self.assertEqual(m.step(r, 0.32), "broken")
                self.assertEqual(m.broken_at, 0.3)
                self.assertEqual(m.reason, "broken")

    def test_unknown_field_is_not_broken(self):
        m = self.monitor()
        self.assertIsNone(m.step(reading(0.1, target_field=unknown(0.1)), 0.12))
        self.assertIsNone(m.broken_at)
        self.assertEqual(m.step(reading(0.5, target_field=unknown(0.5)), 0.52), "unreadable")  # au-delà de blind_max

    def test_drift_and_movement(self):
        self.assertEqual(self.monitor().step(reading(0.1, yaw=-85.0), 0.12), "aim_drift")
        self.assertEqual(self.monitor().step(reading(0.1, pitch=3.0), 0.12), "aim_drift")
        self.assertEqual(self.monitor().step(reading(0.1, position=(0.7, 64.0, 0.5)), 0.12), "moved")

    def test_yaw_wraps_around(self):
        m = BreakMonitor(TARGET, BLOCK, reading(0.0, yaw=179.5), 0.0, budget=5.0, limits=LIMITS)
        self.assertIsNone(m.step(reading(0.1, yaw=-179.5), 0.12))

    def test_blind_stale_and_timeout(self):
        m = self.monitor()
        self.assertIsNone(m.step(reading(0.1), 0.12))
        self.assertIsNone(m.step(reading(0.2, usable=False), 0.25))
        self.assertEqual(m.unusable, 1)
        self.assertEqual(m.step(reading(0.4, usable=False), 0.45), "unreadable")
        self.assertEqual(self.monitor().step(reading(0.1), 0.6), "stale")
        self.assertEqual(self.monitor(budget=1.0).step(reading(1.0), 1.1), "timeout")


class ProofTests(unittest.TestCase):
    def test_broken_when_final_shows_something_else(self):
        m = BreakMonitor(TARGET, BLOCK, reading(0.0), 0.0, budget=5.0, limits=LIMITS)
        m.step(reading(0.8, target=(2, 64, 1)), 0.82)
        result = prove_break(TARGET, BLOCK, "broken", final(target_block=(2, 64, 1), target_id="minecraft:dirt"),
                             monitor=m, duration=0.9, timing_source="formula", limits=LIMITS)
        self.assertEqual((result.status, result.reason), ("broken", "target_changed"))
        data = result.to_dict()
        self.assertEqual(data["position"], [2, 64, 0])
        self.assertEqual(data["expected_drop"], BLOCK)
        self.assertEqual(data["measured_seconds"], 0.8)
        self.assertEqual(data["timing_source"], "formula")
        self.assertEqual(set(data), {"status", "reason", "released", "position", "block", "expected_drop", "duration",
                                    "measured_seconds", "timing_source", "readings", "unusable", "server", "drop",
                                    "held", "held_after", "tool_broken"})  # lot A : champs additifs

    def test_broken_when_nothing_is_targeted(self):
        result = prove_break(TARGET, BLOCK, "broken", final(), start=(POS, -90.0, 0.0), limits=LIMITS)
        self.assertEqual(result.status, "broken")
        self.assertIsNone(result.measured_seconds)

    def test_not_broken_when_still_there(self):
        result = prove_break(TARGET, BLOCK, "timeout", final(target_block=TARGET, target_id=BLOCK),
                             start=(POS, -90.0, 0.0), limits=LIMITS)
        self.assertEqual((result.status, result.reason), ("not_broken", "still_there"))

    def test_reappeared_block_is_uncertain_reverted(self):
        result = prove_break(TARGET, BLOCK, "broken", final(target_block=TARGET, target_id=BLOCK), server=True,
                             limits=LIMITS)
        self.assertEqual((result.status, result.reason), ("uncertain", "reverted"))
        self.assertTrue(result.to_dict()["server"])
        flagged = prove_break(TARGET, BLOCK, "stale", final(target_block=TARGET, target_id=BLOCK), reverted=True,
                              limits=LIMITS)
        self.assertEqual(flagged.reason, "reverted")

    def test_unreadable_view_lost_and_moved(self):
        self.assertEqual(prove_break(TARGET, BLOCK, "broken", None, limits=LIMITS).reason, "unreadable")
        self.assertEqual(prove_break(TARGET, BLOCK, "broken", final(target_block=None, target_id=None,
                                                                    target_known=False), limits=LIMITS).reason,
                         "unreadable")
        self.assertEqual(prove_break(TARGET, BLOCK, "broken", final(screen="coffre"), limits=LIMITS).reason,
                         "view_lost")
        moved = prove_break(TARGET, BLOCK, "broken", final(position=(1.5, 64.0, 0.5)), start=(POS, -90.0, 0.0),
                            limits=LIMITS)
        self.assertEqual((moved.status, moved.reason), ("uncertain", "moved"))

    def test_from_reading_keeps_unknown_apart_from_nothing(self):
        nothing = FinalReading.from_reading("jeu", reading(0.0, target_field=ok(None)))
        self.assertTrue(nothing.target_known)
        self.assertIsNone(nothing.target_block)
        self.assertFalse(FinalReading.from_reading("jeu", reading(0.0, target_field=unknown())).target_known)

    def test_settle_is_longer_on_a_server(self):
        self.assertGreater(LIMITS.settle_for(True), LIMITS.settle_for(False))


if __name__ == "__main__":
    unittest.main()
