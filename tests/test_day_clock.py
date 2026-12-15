"""Lot E8.4 : heure du jeu estimée (``DayClock``) et planification autour de la nuit.

Résultats **en simulation** : lectures fictives (``SimpleNamespace``) portant les champs que le lecteur de phase dérive.
Aucune fenêtre Minecraft, aucune entrée."""

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from minecraftia.day_clock import (
    SLEEP_START_CLEAR,
    SLEEP_START_RAIN,
    DayClock,
    DayEstimate,
    finishes_before_night,
    sleep_advice,
)
from minecraftia.screen_observation import DAY_END, Field, Interface, Problem, Quality, Source, tick_margin
from minecraftia.state import Uncertain


def read(at, interface=Interface.WORLD, tick=None, *, visual=None, foreground=True, session="s", problems=(),
         quality=Quality.MASKED):
    """Lecture fictive : ``tick`` fourni = compteur dérivé du lecteur ; sinon inconnu (ciel masqué, pas de base)."""
    field = (Field.valid(tick, Source.DERIVED, 0.9, at, "compteur") if tick is not None
             else Field.unknown(quality, at, "aucun réveil vérifié", source=Source.DERIVED))
    return SimpleNamespace(
        observation=SimpleNamespace(
            captured_at=at, session_id=session, world=SimpleNamespace(day_tick=field),
            interface=Field.valid(interface, Source.SCREEN, 0.9, at),
            window=SimpleNamespace(foreground=foreground, minimized=False), problems=tuple(problems)),
        memory=SimpleNamespace(phase=SimpleNamespace(visual=visual)))


class Feed:
    """Alimente une ``DayClock`` à cadence continue (une lecture toutes les 0,5 s)."""

    def __init__(self, **options):
        self.clock, self.now = DayClock(**options), 0.0

    def anchor(self, tick, **options):
        self.clock.update(read(self.now, tick=tick, **options))

    def run(self, seconds, interface=Interface.WORLD, step=0.5, **options):
        end = self.now + seconds
        while self.now + 1e-9 < end:
            self.now += step
            self.clock.update(read(self.now, interface, **options))

    def estimate(self):
        return self.clock.estimate(self.now)


class TestEstimate(unittest.TestCase):
    def test_without_a_base_the_time_is_unknown_with_the_reason_and_nothing_is_guessed(self):
        feed = Feed()
        self.assertFalse(feed.estimate().known)
        feed.run(5)
        estimate = feed.estimate()
        self.assertEqual((estimate.known, estimate.tick, estimate.uncertainty_ticks), (False, None, None))
        self.assertIn("aucun réveil", estimate.reason)
        self.assertIsNone(estimate.seconds_to_night())
        self.assertIsNone(estimate.night())
        self.assertEqual(estimate.to_dict()["known"], False)

    def test_a_wake_anchors_the_counter_then_continuous_reads_extend_it_with_a_bounded_uncertainty(self):
        feed = Feed()
        feed.anchor(0)
        feed.run(60)
        estimate = feed.estimate()
        self.assertTrue(estimate.known)
        self.assertAlmostEqual(estimate.tick, 1200, delta=15)
        self.assertLessEqual(estimate.uncertainty_ticks, tick_margin(0) + 20 * 60 * 0.01 + 1)
        self.assertLessEqual(estimate.low, 1200)
        self.assertGreaterEqual(estimate.high, 1200)

    def test_each_new_reader_value_replaces_the_extrapolation(self):
        feed = Feed()
        feed.anchor(100)
        feed.run(30)
        feed.anchor(700)  # le lecteur reste maître : valeur plus récente, même sans écart
        self.assertEqual(feed.estimate().tick, 700)

    def test_the_masked_sky_of_a_chest_view_keeps_the_base_and_the_counter(self):
        feed = Feed()
        feed.anchor(3000)
        feed.run(20, Interface.CHEST)
        self.assertAlmostEqual(feed.estimate().tick, 3400, delta=10)

    def test_a_pause_widens_the_interval_when_the_world_may_go_on_and_is_exact_in_solo(self):
        results = {}
        for name, stops in (("unknown", None), ("solo", True), ("server", False)):
            feed = Feed(pause_stops_time=stops)
            feed.anchor(3000)
            feed.run(5)
            feed.run(60, Interface.PAUSE)
            feed.run(5)
            results[name] = feed.estimate()
        solo, server, unknown = results["solo"], results["server"], results["unknown"]
        self.assertAlmostEqual(solo.tick, 3000 + 20 * 10 + 20 * 0.5, delta=60)  # seulement 10 s de jeu comptées
        self.assertTrue(server.known)
        self.assertAlmostEqual(server.tick, 3000 + 20 * 70, delta=60)  # le temps a continué sous la pause
        self.assertGreater(unknown.uncertainty_ticks, solo.uncertainty_ticks + 200)
        self.assertLessEqual(unknown.low, solo.tick)
        self.assertGreaterEqual(unknown.high, server.tick)
        # Sans savoir, l'intervalle contient les deux mondes possibles (solo arrêté, serveur qui continue).

    def test_a_lost_window_or_a_missed_read_widens_instead_of_being_ignored(self):
        feed = Feed()
        feed.anchor(3000)
        feed.run(2)
        feed.run(10, foreground=False)
        feed.run(2)
        estimate = feed.estimate()
        self.assertGreater(estimate.uncertainty_ticks, 90)
        self.assertLessEqual(estimate.low, 3000 + 20 * 2 + 20 * 2 + 20)
        self.assertGreaterEqual(estimate.high, 3000 + 20 * 14)

    def test_a_guard_refusal_marks_the_next_interval_as_unobserved(self):
        feed = Feed()
        feed.anchor(3000)
        feed.clock.interrupt()
        feed.run(1)
        self.assertGreater(feed.estimate().uncertainty_ticks, tick_margin(3000))
        self.assertTrue(feed.estimate().known)

    def test_after_the_last_read_the_elapsed_time_counts_as_unobserved_and_too_much_forgets(self):
        feed = Feed()
        feed.anchor(3000)
        short = feed.clock.estimate(feed.now + 1.0)
        later = feed.clock.estimate(feed.now + 30.0)
        self.assertEqual(short.low, 3000 - tick_margin(3000) + 20 * 1.0 * 0.99)
        self.assertLess(later.low, 3000 + 5)  # bas : rien ne prouve que le jeu a tourné
        self.assertGreaterEqual(later.high, 3000 + 20 * 30)
        far = feed.clock.estimate(feed.now + 3600.0)
        self.assertFalse(far.known)
        self.assertIn("incertitude", far.reason)

    def test_the_bed_screen_drops_the_base_because_sleeping_skips_the_time(self):
        feed = Feed()
        feed.anchor(13500)
        feed.run(1)
        feed.run(2, Interface.BED)
        estimate = feed.estimate()
        self.assertFalse(estimate.known)
        self.assertIn("lit", estimate.reason)
        feed.run(1)
        self.assertFalse(feed.estimate().known)  # jamais deviné tant que le lecteur ne recale pas
        feed.anchor(0)
        self.assertEqual(feed.estimate().tick, 0)

    def test_a_sky_that_contradicts_the_estimate_drops_the_base(self):
        for visual, tick in (("nuit", 3000), ("jour", 15000)):
            with self.subTest(visual=visual):
                feed = Feed()
                feed.anchor(tick)
                feed.run(2, visual=visual)
                estimate = feed.estimate()
                self.assertFalse(estimate.known)
                self.assertIn("désaccord", estimate.reason)
        feed = Feed()
        feed.anchor(15000)
        feed.run(2, visual="nuit")  # ciel concordant : la base reste
        self.assertTrue(feed.estimate().known)

    def test_an_inconsistent_reader_value_a_new_session_or_a_clock_going_back_forget_the_base(self):
        feed = Feed()
        feed.anchor(3000)
        feed.clock.update(read(feed.now + 0.5, quality=Quality.INCONSISTENT))
        self.assertFalse(feed.estimate().known)
        feed = Feed()
        feed.anchor(3000)
        feed.clock.update(read(feed.now + 0.5, session="autre"))
        self.assertFalse(feed.estimate().known)
        feed = Feed()
        feed.anchor(3000)
        feed.clock.update(read(feed.now - 1.0))
        self.assertFalse(feed.estimate().known)

    def test_blocking_problems_and_other_screens_do_not_count_as_running_time(self):
        feed = Feed()
        feed.anchor(3000)
        feed.run(2)
        feed.clock.update(read(feed.now + 0.5, problems=[Problem("stale", "frame", "trame périmée")]))
        feed.run(2)
        self.assertGreater(feed.estimate().uncertainty_ticks, tick_margin(3000) + 5)

    def test_the_counter_goes_on_past_dawn_and_the_time_to_the_next_day_follows(self):
        feed = Feed()
        feed.anchor(23000)
        feed.run(80)
        estimate = feed.estimate()
        self.assertAlmostEqual(estimate.tick, (23000 + 1600) % 24000, delta=25)
        self.assertGreater(estimate.high, 24000)  # absolu : le jour suivant
        self.assertAlmostEqual(estimate.seconds_to_night(raining=False).mid, (12542 - 600) / 20, delta=15)

    def test_invalid_parameters_are_refused(self):
        for options in ({"pause_stops_time": "oui"}, {"max_half_width": 0}, {"continuous_gap": -1}, {"drift": 0.9}):
            with self.subTest(options=options), self.assertRaises(Uncertain):
                DayClock(**options)


class TestNightAndPlanning(unittest.TestCase):
    @staticmethod
    def at(tick, half=40, now=10.0):
        return DayEstimate(True, "simulée", now, tick - half, tick + half)

    def test_time_before_the_night_is_bounded_by_the_vanilla_thresholds_to_qualify(self):
        estimate = self.at(6000)
        self.assertEqual(SLEEP_START_RAIN, 12010)
        self.assertEqual(SLEEP_START_CLEAR, 12542)
        clear, rain, unknown = (estimate.seconds_to_night(raining) for raining in (False, True, None))
        self.assertAlmostEqual(clear.min, (12542 - 6040) / 20)
        self.assertAlmostEqual(rain.min, (12010 - 6040) / 20)
        self.assertAlmostEqual(unknown.min, rain.min)  # météo inconnue : le plus tôt
        self.assertAlmostEqual(unknown.max, clear.max)  # et le plus tard
        self.assertLessEqual(unknown.min, unknown.mid)
        self.assertLessEqual(unknown.mid, unknown.max)
        self.assertEqual(estimate.night(), False)
        self.assertAlmostEqual(estimate.seconds_to_day().min, (24000 - 6040) / 20)
        self.assertEqual(estimate.to_dict()["tick"], 6000)

    def test_a_certain_night_has_no_wait_and_a_possible_one_is_not_claimed(self):
        self.assertIs(self.at(15000).night(), True)
        self.assertEqual(self.at(15000).seconds_to_night().max, 0.0)
        borderline = self.at(12300, half=100)  # entre 12010 et 12542 selon la météo
        self.assertIsNone(borderline.night())
        self.assertIs(borderline.night(raining=True), True)
        self.assertIs(borderline.night(raining=False), False)
        self.assertEqual(borderline.seconds_to_night().min, 0.0)
        self.assertIsNone(DayEstimate(False, "x").night())
        self.assertIs(self.at(23700, half=20).night(raining=False), False)  # aube proche : plus de sommeil
        self.assertIs(self.at(3000).night(), False)
        self.assertEqual(DAY_END, 12000)

    def test_a_task_that_ends_before_the_earliest_night_fits_with_its_margin(self):
        estimate = self.at(6000)
        fits = finishes_before_night(estimate, 200)
        self.assertEqual((fits.fits, fits.reason), (True, "la tâche finit avant la nuit la plus proche"))
        self.assertGreater(fits.spare_seconds, 0)
        exact = (12010 - 6040) / 20
        self.assertTrue(finishes_before_night(estimate, exact - 1).fits)
        self.assertFalse(finishes_before_night(estimate, exact + 1).fits)
        self.assertFalse(finishes_before_night(estimate, exact - 20, margin=30).fits)  # la marge compte
        self.assertTrue(finishes_before_night(estimate, exact + 20, raining=False).fits)  # météo claire connue

    def test_unknown_time_or_established_night_never_fits(self):
        unknown = finishes_before_night(DayEstimate(False, "aucune base"), 10)
        self.assertEqual((unknown.fits, unknown.spare_seconds), (None, None))
        self.assertIn("aucune base", unknown.reason)
        self.assertEqual(finishes_before_night(self.at(15000), 1).fits, False)
        self.assertEqual(finishes_before_night(self.at(12300, half=300), 1).reason, "la nuit a peut-être commencé")

    def test_sleep_advice_follows_the_estimate(self):
        self.assertEqual(sleep_advice(DayEstimate(False, "x"), 10).action, "inconnu")
        near = sleep_advice(self.at(6000), 100)
        self.assertEqual(near.action, "poursuivre")
        self.assertGreater(near.budget_seconds, 100)
        long = sleep_advice(self.at(6000), 100_000)
        self.assertEqual(long.action, "dormir_a_la_nuit")
        self.assertLess(long.budget_seconds, 100_000)
        self.assertEqual(sleep_advice(self.at(15000), 10).action, "dormir_maintenant")
        self.assertEqual(sleep_advice(self.at(12300, half=300), 10).action, "observer_la_nuit")

    def test_invalid_durations_are_refused_and_results_are_json(self):
        for seconds, margin in ((-1, 0), (float("nan"), 0), (float("inf"), 0), ("10", 0), (1, -1), (None, 0)):
            with self.subTest(seconds=seconds, margin=margin), self.assertRaises(Uncertain):
                finishes_before_night(self.at(6000), seconds, margin=margin)
        payload = {"estimate": self.at(6000).to_dict(), "task": finishes_before_night(self.at(6000), 10).to_dict(),
                   "advice": sleep_advice(self.at(6000), 10).to_dict()}
        json.dumps(payload, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
