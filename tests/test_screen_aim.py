"""Lot E6.3 : regard par impulsions et calibration du gain (``screen_aim``), en simulation pure.

Les lectures viennent de ``ReportBench`` (vue de jeu fictive à F3 lisible) ; aucune entrée, aucune fenêtre."""

import dataclasses
import functools
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import screen_fixtures as fx
from minecraftia.screen_actions import Effect, Next
from minecraftia.screen_aim import (
    AimCalibration,
    AimLimits,
    AxisGain,
    GainSource,
    after_look_input,
    calibration_key,
    decide_look,
    estimate_calibration,
    estimated_degrees_per_count,
    f3_orientation,
    usable_calibration,
    verify_look,
    wrap_yaw,
)
from minecraftia.screen_contracts import CursorState
from minecraftia.screen_input import InputLimits, InputRefused, StepKind
from minecraftia.screen_profile import build_client_profile, parse_options

SPEC = fx.F3Spec(position=(100.5, 65.0, 100.5), yaw=-90.0, pitch=30.0, target=None)
QWERTY = fx.options_profile("options_default_qwerty.txt")
HIDDEN = CursorState(False, None)
LIMITS = AimLimits()


@functools.cache
def scene(yaw=-90.0, pitch=30.0, position=SPEC.position, f3=True):
    return fx.world_scene(dataclasses.replace(SPEC, yaw=yaw, pitch=pitch, position=position), f3=f3)


def profile_with(**options):
    text = (ROOT / "tests" / "data" / "options_default_qwerty.txt").read_text(encoding="utf-8")
    for name, value in options.items():
        lines = [line for line in text.splitlines() if not line.startswith(name + ":")]
        text = "\n".join([*lines, f"{name}:{value}", ""])
    return build_client_profile(parse_options(text), (1280, 720), version="1.20.6")


class Bench:
    def __init__(self, profile=QWERTY, fixture=None):
        self.bench = fx.ReportBench(fixture or scene(), profile, HIDDEN)
        self.profile, self.calibration = profile, None
        if profile.mouse_sensitivity.ok and profile.raw_mouse_input.ok and profile.invert_y.ok:
            self.calibration = estimate_calibration(profile)

    @property
    def clock(self):
        return self.bench.clock

    def read(self, fixture=None):
        return self.bench.read(fixture)

    def decide(self, report, target, **options):
        return decide_look(report, self.profile, self.calibration, target, now=self.clock(), **options)


class TestGainEstimate(unittest.TestCase):
    def test_the_estimate_follows_the_client_formula(self):
        self.assertAlmostEqual(estimated_degrees_per_count(0.5), 0.15)  # (0,6 * 0,5 + 0,2)^3 * 8 * 0,15
        self.assertAlmostEqual(estimated_degrees_per_count(0.0), 0.2 ** 3 * 8 * 0.15)
        self.assertAlmostEqual(estimated_degrees_per_count(1.0), 0.8 ** 3 * 8 * 0.15)
        for bad in (-0.1, 1.1, float("nan"), "0.5", None):
            with self.assertRaises(InputRefused):
                estimated_degrees_per_count(bad)

    def test_the_default_profile_estimate_is_not_a_measure(self):
        calibration = estimate_calibration(QWERTY)
        self.assertEqual((calibration.yaw.source, calibration.pitch.source), (GainSource.ESTIMATED,) * 2)
        self.assertEqual(calibration.source, GainSource.ESTIMATED)
        self.assertAlmostEqual(calibration.yaw.counts_per_degree, 6.667, places=2)  # environ 6,7 counts par degré
        self.assertEqual(calibration.yaw.samples, ())

    def test_vertical_inversion_flips_only_the_pitch_sign(self):
        calibration = estimate_calibration(profile_with(invertYMouse="true"))
        self.assertGreater(calibration.yaw.degrees_per_count, 0)
        self.assertLess(calibration.pitch.degrees_per_count, 0)
        self.assertAlmostEqual(abs(calibration.pitch.degrees_per_count), calibration.yaw.degrees_per_count)

    def test_unknown_mouse_settings_refuse_the_estimate(self):
        for profile in (fx.fictive_profile(), None):
            with self.assertRaises(InputRefused) as caught:
                estimate_calibration(profile)
            self.assertEqual(caught.exception.code, "unknown_mouse_settings")

    def test_the_key_depends_on_every_setting_that_changes_the_gain(self):
        keys = {calibration_key(QWERTY), calibration_key(profile_with(mouseSensitivity="0.8")),
                calibration_key(profile_with(rawMouseInput="false")),
                calibration_key(profile_with(invertYMouse="true"))}
        self.assertEqual(len(keys), 4)
        stale = estimate_calibration(profile_with(mouseSensitivity="0.8"))
        self.assertEqual(usable_calibration(QWERTY, stale).key, calibration_key(QWERTY))  # autre réglage : réestimé
        self.assertIs(usable_calibration(QWERTY, estimate_calibration(QWERTY)).source, GainSource.ESTIMATED)


class TestAxisGain(unittest.TestCase):
    def test_the_first_measure_replaces_the_estimate_and_is_a_median_of_bounded_samples(self):
        gain = AxisGain(0.15, GainSource.ESTIMATED)
        gain, kept = gain.with_sample(0.135, LIMITS)
        self.assertTrue(kept)
        self.assertEqual((gain.source, gain.degrees_per_count, gain.samples), (GainSource.MEASURED, 0.135, (0.135,)))
        for sample in (0.133, 0.137, 0.136):
            gain, _ = gain.with_sample(sample, LIMITS)
        self.assertAlmostEqual(gain.degrees_per_count, 0.1355)  # médiane de quatre échantillons
        for _ in range(20):
            gain, _ = gain.with_sample(0.14, LIMITS)
        self.assertEqual(len(gain.samples), LIMITS.max_samples)
        self.assertEqual(gain.degrees_per_count, 0.14)

    def test_outliers_and_sign_flips_are_rejected(self):
        estimated = AxisGain(0.15, GainSource.ESTIMATED)
        for sample in (-0.15, 0.0, 0.15 * 2.6, 0.15 / 2.6, float("nan"), "0.15", None):
            gain, kept = estimated.with_sample(sample, LIMITS)
            self.assertFalse(kept, sample)
            self.assertIs(gain, estimated)
        self.assertTrue(estimated.with_sample(0.15 * 2.4, LIMITS)[1])  # l'estimation est large
        measured, _ = estimated.with_sample(0.135, LIMITS)
        self.assertFalse(measured.with_sample(0.135 * 1.6, LIMITS)[1])  # la mesure est plus stricte que l'estimation
        self.assertTrue(measured.with_sample(0.135 * 1.4, LIMITS)[1])

    def test_invalid_gains_are_refused(self):
        for args in ((0.0, GainSource.ESTIMATED), (float("nan"), GainSource.ESTIMATED),
                     (0.1, GainSource.MEASURED), ("0.1", GainSource.ESTIMATED)):
            with self.assertRaises(InputRefused):
                AxisGain(*args)
        with self.assertRaises(InputRefused):
            AxisGain(0.1, GainSource.ESTIMATED, (0.1,))  # une estimation n'a pas d'échantillon

    def test_serialisation_round_trip_keeps_the_measure_estimate_distinction(self):
        calibration = estimate_calibration(QWERTY)
        gain, _ = calibration.yaw.with_sample(0.135, LIMITS)
        calibration = dataclasses.replace(calibration, yaw=gain, undelivered=1)
        again = AimCalibration.from_dict(calibration.to_dict())
        self.assertEqual(again, calibration)
        self.assertEqual((again.yaw.source, again.pitch.source), (GainSource.MEASURED, GainSource.ESTIMATED))
        for data in ({}, {"format": 2, "key": "k"}, {**calibration.to_dict(), "yaw": {"degrees_per_count": "x"}},
                     {**calibration.to_dict(), "key": ""}, None):
            with self.assertRaises(InputRefused):
                AimCalibration.from_dict(data)

    def test_limits_are_validated(self):
        for changes in ({"tolerance": 0.05}, {"tolerance": 0}, {"max_impulses": 0}, {"pitch_limit": 91},
                        {"estimated_ratio": 0.5}, {"max_age": 10.0}, {"max_samples": 0}):
            with self.assertRaises(InputRefused):
                AimLimits(**changes)


class TestDecision(unittest.TestCase):
    def test_a_turn_is_a_bounded_relative_pulse_with_the_estimated_gain(self):
        bench = Bench()
        report = bench.read()
        decision = bench.decide(report, (-90.0 + 1.0, 30.0 - 0.6))
        self.assertTrue(decision.act)
        self.assertEqual((decision.dx, decision.dy), (7, -4))  # 1,0 / 0,15 et -0,6 / 0,15
        steps = decision.plan.steps
        self.assertTrue(all(step.kind is StepKind.MOVE_REL for step in steps))
        self.assertEqual(tuple(map(sum, zip(*((s.dx, s.dy) for s in steps), strict=True))), (7, -4))
        self.assertLessEqual(decision.plan.duration, 0.12 + 1e-9)
        self.assertEqual(decision.expectation.after_seq, report.observation.seq)
        self.assertEqual(decision.expectation.yaw_source, GainSource.ESTIMATED)

    def test_a_big_turn_is_clamped_to_one_bounded_impulse(self):
        bench = Bench()
        decision = bench.decide(bench.read(), (-30.0, 30.0))
        self.assertEqual((decision.dx, decision.dy), (12, 0))  # l'axe déjà dans la tolérance n'est pas touché
        short = Bench()
        limited = decide_look(short.read(), QWERTY, short.calibration, (-30.0, 30.0), now=short.clock(),
                              input_limits=InputLimits(look_max_counts=5, look_max_seconds=0.12))
        self.assertEqual(limited.dx, 5)

    def test_the_yaw_takes_the_short_way_around_the_wrap(self):
        bench = Bench(fixture=scene(yaw=179.0))
        decision = bench.decide(bench.read(), (-179.0, 30.0))  # +2 degrés à travers 180
        self.assertEqual((decision.dx, decision.dy), (12, 0))
        self.assertAlmostEqual(decision.remaining[0], 2.0)
        self.assertEqual(wrap_yaw(190.0), -170.0)

    def test_a_null_rotation_or_one_within_the_tolerance_sends_nothing(self):
        bench = Bench()
        report = bench.read()
        for target in ((-90.0, 30.0), (-89.7, 30.4), (-90.5, 29.5)):
            decision = bench.decide(report, target)
            self.assertEqual((decision.act, decision.reason, decision.plan), (False, "within_tolerance", None))
        wide = bench.decide(report, (-89.0, 30.0), limits=AimLimits(tolerance=1.5))
        self.assertEqual(wide.reason, "within_tolerance")

    def test_unreadable_f3_refuses_the_look(self):
        for fixture, reason in ((scene(f3=False), "f3_closed"),):
            bench = Bench(fixture=fixture)
            decision = bench.decide(bench.read(), (-80.0, 30.0))
            self.assertEqual((decision.act, decision.reason), (False, reason))
            self.assertIsNone(f3_orientation(bench.read())[0])

    def test_other_interfaces_and_stale_readings_refuse(self):
        pause = Bench(fixture=fx.menu_scene(fx.pause_frame(), SPEC))
        self.assertEqual(pause.decide(pause.read(), (-80.0, 30.0)).act, False)
        bench = Bench()
        report = bench.read()
        late = decide_look(report, QWERTY, bench.calibration, (-80.0, 30.0), now=bench.clock() + 2.0)
        self.assertEqual((late.act, late.reason), (False, "stale"))
        for bad in ((float("nan"), 0.0), (1.0,), "x", None):
            self.assertEqual(bench.decide(report, bad).reason, "invalid")

    def test_unknown_mouse_settings_and_a_foreign_calibration_refuse(self):
        bench = Bench()
        report = bench.read()
        unknown = decide_look(report, fx.fictive_profile(), bench.calibration, (-80.0, 30.0), now=bench.clock())
        self.assertEqual(unknown.reason, "unknown_mouse_settings")
        foreign = dataclasses.replace(bench.calibration, key="autre")
        self.assertEqual(decide_look(report, QWERTY, foreign, (-80.0, 30.0), now=bench.clock()).reason,
                         "calibration_mismatch")

    def test_pitch_beyond_the_stop_is_refused(self):
        bench = Bench()
        self.assertEqual(bench.decide(bench.read(), (-90.0, 89.5)).reason, "pitch_limit")

    def test_the_look_is_withdrawn_after_repeated_absent_rotations(self):
        bench = Bench()
        report = bench.read()
        withdrawn = dataclasses.replace(bench.calibration, undelivered=2)
        decision = decide_look(report, QWERTY, withdrawn, (-80.0, 30.0), now=bench.clock())
        self.assertEqual((decision.act, decision.reason), (False, "raw_input_not_delivered"))
        raw_off = profile_with(rawMouseInput="false")
        calibration = dataclasses.replace(estimate_calibration(raw_off), undelivered=2)
        other = fx.ReportBench(scene(), raw_off, HIDDEN)
        self.assertEqual(decide_look(other.read(), raw_off, calibration, (-80.0, 30.0), now=other.clock.now).reason,
                         "input_not_delivered")


class TestVerification(unittest.TestCase):
    def setUp(self):
        self.bench = Bench()
        self.before = self.bench.read()
        self.decision = self.bench.decide(self.before, (-90.0 + 1.6, 30.0))  # 12 counts à droite (estimé : 11 counts)
        self.assertTrue(self.decision.act)
        self.expectation = after_look_input(self.decision.expectation, ended_at=self.bench.clock() + 0.1)

    def after(self, **kwargs):
        self.bench.clock.advance(0.3)
        return self.bench.read(scene(**kwargs))

    def verify(self, report, calibration=None):
        return verify_look(self.expectation, report, calibration or self.bench.calibration, QWERTY)

    def test_a_rotation_in_the_predicted_direction_is_expected_and_measures_the_gain(self):
        dx = self.decision.dx
        check = self.verify(self.after(yaw=-90.0 + dx * 0.135))
        self.assertEqual((check.effect, check.code, check.next), (Effect.EXPECTED, "rotated", Next.CONTINUE))
        self.assertEqual(check.measured, ("yaw",))
        self.assertEqual(check.calibration.yaw.source, GainSource.MEASURED)
        self.assertAlmostEqual(check.calibration.yaw.degrees_per_count, 0.135, delta=0.01)
        self.assertEqual(check.calibration.pitch.source, GainSource.ESTIMATED)  # axe non demandé : inchangé
        self.assertEqual(check.calibration.undelivered, 0)
        self.assertEqual(check.check.effect, Effect.EXPECTED)

    def test_a_null_rotation_is_absent_never_retried_and_counted(self):
        check = self.verify(self.after())
        self.assertEqual((check.effect, check.code, check.next),
                         (Effect.ABSENT, "raw_input_not_delivered", Next.REREAD))
        self.assertEqual(check.calibration.undelivered, 1)
        self.assertIs(check.calibration.yaw, self.bench.calibration.yaw)  # rien de mesuré
        # Après la deuxième absence consécutive, le regard est retiré.
        again = self.verify(self.after(), check.calibration)
        self.assertEqual(again.calibration.undelivered, 2)
        withdrawn = decide_look(self.bench.read(), QWERTY, again.calibration, (-80.0, 30.0), now=self.bench.clock())
        self.assertEqual(withdrawn.reason, "raw_input_not_delivered")

    def test_wrong_direction_excessive_or_unrequested_rotations_are_ambiguous_and_suspend(self):
        for kwargs, why in (({"yaw": -90.0 - 1.6}, "rotation_unexpected"),  # sens inverse
                            ({"yaw": -90.0 + 1.6, "pitch": 33.0}, "rotation_unexpected"),  # autre axe
                            ({"yaw": -90.0 + 20.0}, "rotation_unexpected"),  # trop grand pour le gain
                            ({"yaw": -90.0 + 50.0}, "excessive_rotation")):
            check = self.verify(self.after(**kwargs))
            self.assertEqual((check.effect, check.code, check.next), (Effect.AMBIGUOUS, why, Next.SUSPEND), kwargs)
            self.assertEqual(check.calibration, self.bench.calibration)  # aucune mesure retenue

    def test_the_same_reading_or_an_unreadable_f3_is_not_a_proof(self):
        same = self.verify(self.before)
        self.assertEqual((same.effect, same.code, same.next), (Effect.AMBIGUOUS, "not_distinct", Next.REREAD))
        closed = self.verify(self.after(f3=False))
        self.assertEqual((closed.effect, closed.code, closed.next), (Effect.AMBIGUOUS, "f3_closed", Next.REREAD))
        self.assertEqual(closed.calibration, self.bench.calibration)
        early = dataclasses.replace(self.expectation, not_before=self.bench.clock() + 100)
        self.assertEqual(verify_look(early, self.after(yaw=-88.4), self.bench.calibration, QWERTY).code,
                         "not_distinct")

    def test_a_moved_player_or_a_closed_view_is_ambiguous(self):
        moved = self.verify(self.after(yaw=-88.4, position=(101.5, 65.0, 100.5)))
        self.assertEqual((moved.effect, moved.code, moved.next), (Effect.AMBIGUOUS, "moved", Next.SUSPEND))
        self.bench.clock.advance(0.3)
        pause = self.verify(self.bench.read(fx.menu_scene(fx.pause_frame(), SPEC)))
        self.assertEqual((pause.effect, pause.code), (Effect.AMBIGUOUS, "interface_changed"))

    def test_a_measured_gain_tightens_the_prediction(self):
        measured, _ = self.bench.calibration.yaw.with_sample(0.135, LIMITS)
        calibration = dataclasses.replace(self.bench.calibration, yaw=measured)
        decision = decide_look(self.before, QWERTY, calibration, (-88.4, 30.0), now=self.bench.clock())
        self.assertEqual(decision.expectation.yaw_source, GainSource.MEASURED)
        self.expectation = after_look_input(decision.expectation, ended_at=self.bench.clock() + 0.1)
        far = self.verify(self.after(yaw=-90.0 + decision.dx * 0.135 * 1.7), calibration)  # hors du rapport mesuré
        self.assertEqual(far.code, "rotation_unexpected")

    def test_an_invalid_expectation_is_refused(self):
        check = verify_look("preuve", self.after(), self.bench.calibration, QWERTY)
        self.assertEqual((check.effect, check.next), (Effect.AMBIGUOUS, Next.SUSPEND))
        with self.assertRaises(InputRefused):
            after_look_input(self.expectation, ended_at=float("nan"))
        with self.assertRaises(InputRefused):
            after_look_input(self.expectation, ended_at=1.0, settle=-1)


if __name__ == "__main__":
    unittest.main()
