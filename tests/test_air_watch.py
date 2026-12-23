"""Air douteux sous l'eau (EAU-06) : ``minecraftia.air_watch``, module pur."""

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.air_watch import DOUBT_SECONDS, FULL_AIR, AirWatch


class AirWatchTests(unittest.TestCase):
    def test_full_air_is_believed_until_two_seconds_of_immersion(self):
        watch = AirWatch(10.0)
        self.assertEqual((DOUBT_SECONDS, FULL_AIR), (2.0, 20))
        self.assertEqual(watch.judge(20, 11.9), 20)
        self.assertEqual(watch.judge(20, 12.0), 20)
        self.assertIsNone(watch.judge(20, 12.1))

    def test_bubbles_that_are_read_keep_their_value(self):
        watch = AirWatch(10.0)
        for air in (0, 1, 10, 19):
            self.assertEqual(watch.judge(air, 60.0), air)
        self.assertIsNone(watch.judge(None, 10.1))

    def test_only_a_proven_head_out_restarts_the_count(self):
        watch = AirWatch(10.0)
        for at, head_out in ((11.0, None), (11.5, False), (12.0, None)):  # illisible, sous l'eau, illisible
            watch.step(at, head_out)
        self.assertEqual(watch.immersed(12.5), 2.5)
        self.assertIsNone(watch.judge(20, 12.5))
        watch.step(12.6, True)
        self.assertEqual(watch.judge(20, 13.0), 20)

    def test_an_older_proof_never_moves_the_count_back(self):
        watch = AirWatch(10.0)
        watch.step(9.0, True)
        self.assertEqual(watch.out_at, 10.0)

    def test_without_any_proof_full_air_is_unknown(self):
        watch = AirWatch()
        watch.step(5.0, None)
        self.assertEqual(watch.immersed(5.0), math.inf)
        self.assertIsNone(watch.judge(20, 5.0))


if __name__ == "__main__":
    unittest.main()
