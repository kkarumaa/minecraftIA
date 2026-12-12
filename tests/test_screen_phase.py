import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import screen_fixtures as fx
from minecraftia.screen_observation import Interface, Quality, Source, phase_for_tick
from minecraftia.screen_phase import OVERWORLD, PhaseMemory, PhaseSample, read_phase, visual_phase

CONTEXT = ("session-0", "profil", OVERWORLD)
BED = (100, 65, 103)
NEAR_BED = (100.5, 65.0, 102.5)


class PhaseTests(unittest.TestCase):
    def setUp(self):
        frame = fx.Canvas(320, 240).freeze()
        self.fixture = fx.Fixture("phase", frame, 1)
        self.scene = {key: fx.with_sky(self.fixture, key) for key in ("jour", "nuit", None)}
        self.seq = 0
        self.memory = PhaseMemory()

    def sample(self, at, interface, sky, **changes):
        self.seq += 1
        marker = changes.pop("marker", self.seq)
        scene = self.scene[sky]
        # Le marqueur simule une animation ; son pixel reste hors de la zone lue.
        frame = replace(scene, frame=replace(scene.frame, rgb=scene.frame.rgb[:-1] + bytes([marker % 256])))
        capture = fx.captured(frame, self.seq, at, win=changes.pop("win", None))
        return PhaseSample(capture, interface, **{"dimension": OVERWORLD, "position": NEAR_BED, "bed": BED, **changes})

    def burst(self, at, interface, sky=None, *, valid=True, context=CONTEXT, first_sky=None, **changes):
        first = self.sample(at, interface, sky if first_sky is None else first_sky, **changes)
        last = self.sample(at + 0.04, interface, sky, **changes)
        phase, tick, self.memory = read_phase(self.memory, first, last, context=context, valid=valid)
        return phase, tick

    def sleep_sequence(self):
        self.burst(100, Interface.WORLD, "nuit")
        for offset in range(1, 12):
            self.burst(100 + offset / 2, Interface.BED)

    def wake(self):
        self.sleep_sequence()
        phase, day_tick = self.burst(106, Interface.WORLD, "jour")
        self.assertEqual((phase.value, day_tick.value), ("jour", 0))
        self.assertEqual((phase.source, day_tick.source), (Source.DERIVED, Source.DERIVED))
        return phase, day_tick

    def test_strict_visual_sky(self):
        for sky in ("jour", "nuit", None):
            with self.subTest(sky=sky):
                self.assertEqual(visual_phase(self.sample(1, Interface.WORLD, sky)), sky)
        self.assertIsNone(visual_phase(self.sample(1, Interface.PAUSE, "jour")))
        self.assertIsNone(visual_phase(self.sample(1, Interface.WORLD, "nuit", dimension="minecraft:the_nether")))
        solid = fx.Canvas(320, 240, (110, 150, 225)).freeze()
        sample = self.sample(1, Interface.WORLD, "jour")
        blank = replace(sample, capture=replace(sample.capture, frame=solid))
        self.assertIsNone(visual_phase(blank))

    def test_visual_day_or_star_field_alone_is_never_an_engine_phase(self):
        for sky in ("jour", "nuit"):
            phase, tick = self.burst(100, Interface.WORLD, sky)
            self.assertIn(f"indice visuel {sky}", phase.evidence)
            self.assertEqual((phase.value, tick.value), (None, None))

    def test_continuous_wake_anchors_tick_zero_then_confidence_decays(self):
        _, wake_tick = self.wake()
        phase, tick = self.burst(106.5, Interface.WORLD, "jour")
        self.assertEqual((phase.value, tick.value), ("jour", 10))
        self.assertLess(tick.confidence, wake_tick.confidence)
        phase, tick = self.burst(107.0, Interface.CHEST)
        self.assertIsNone(phase.value)
        self.assertEqual(tick.value, 20)
        phase, tick = self.burst(107.5, Interface.CHEST, "jour")
        self.assertEqual((phase.value, tick.value), ("jour", 30))

    def test_early_exit_wrong_bed_and_waking_in_darkness_cannot_anchor(self):
        self.burst(100, Interface.WORLD, "nuit")
        self.burst(100.5, Interface.BED)
        self.assertIsNone(self.burst(101, Interface.WORLD, "jour")[1].value)
        for sky, position in (("nuit", NEAR_BED), ("jour", (110.0, 65.0, 102.5))):
            with self.subTest(sky=sky, position=position):
                self.sleep_sequence()
                self.assertIsNone(self.burst(106, Interface.WORLD, sky, position=position)[1].value)

    def test_bed_menu_needs_the_preceding_night_view_with_an_identified_bed(self):
        self.burst(100, Interface.WORLD, "nuit", bed=None)
        for offset in range(1, 12):
            self.burst(100 + offset / 2, Interface.BED)
        self.assertIsNone(self.burst(106, Interface.WORLD, "jour")[1].value)

    def test_focus_pause_sequence_gap_and_context_loss_invalidate_clock(self):
        breaks = (
            (107.5, Interface.WORLD, {}),
            (106.5, Interface.PAUSE, {}),
            (106.5, Interface.WORLD, {"valid": False}),
            (106.5, Interface.WORLD, {"win": fx.window(320, 240, foreground=False)}),
            (106.5, Interface.WORLD, {"win": fx.window(320, 240, origin=(300, 200))}),
            (106.5, Interface.WORLD, {"dimension": None}),
            (106.5, Interface.WORLD, {"context": ("new-session", "profil", OVERWORLD)}),
        )
        for at, interface, options in breaks:
            with self.subTest(at=at, interface=interface, options=options):
                self.wake()
                self.assertEqual(tuple(field.value for field in self.burst(at, interface, "jour", **options)),
                                 (None, None))
                self.assertIsNone(self.burst(at + 0.5, Interface.WORLD, "jour")[1].value)
        self.wake()
        self.seq += 1
        self.assertIsNone(self.burst(106.5, Interface.WORLD, "jour")[1].value)

    def test_repeated_frozen_frames_never_keep_advancing_the_phase(self):
        self.wake()
        self.burst(106.5, Interface.WORLD, "jour", marker=8)
        self.burst(107, Interface.WORLD, "jour", marker=8)
        phase, tick = self.burst(107.6, Interface.WORLD, "jour", marker=8)
        self.assertEqual((phase.value, tick.value), (None, None))
        self.assertIn("identiques", phase.evidence)

    def test_disagreeing_visual_sources_clear_the_counter(self):
        self.wake()
        phase, tick = self.burst(106.5, Interface.WORLD, "nuit")
        self.assertEqual((phase.quality, tick.quality), (Quality.INCONSISTENT, Quality.INCONSISTENT))
        self.assertIsNone(self.burst(107, Interface.WORLD, "jour")[1].value)

    def test_masked_pixels_and_discordant_burst_cannot_confirm_phase(self):
        self.wake()
        phase, tick = self.burst(106.5, Interface.WORLD, "jour", first_sky="nuit")
        self.assertIsNone(phase.value)
        self.assertTrue(tick.ok)
        phase, tick = self.burst(107, Interface.WORLD)
        self.assertIsNone(phase.value)
        self.assertTrue(tick.ok)

    def test_night_requires_visual_agreement_and_a_tick_outside_transition_margins(self):
        for day_tick, sky, expected in ((12542, "nuit", None), (13500, "nuit", "nuit"), (22500, "nuit", None),
                                        (13500, None, None), (13500, "jour", None), (24000, "jour", None)):
            with self.subTest(day_tick=day_tick, sky=sky):
                self.wake()
                self.memory = replace(self.memory, wake_at=106.54 - day_tick / 20)
                self.assertEqual(self.burst(106.5, Interface.WORLD, sky)[0].value, expected)
        self.assertEqual(phase_for_tick(0), "jour")
        self.assertIsNone(phase_for_tick(12000))
        self.assertIsNone(phase_for_tick(12542))
        self.assertEqual(phase_for_tick(13500), "nuit")
        self.assertIsNone(phase_for_tick(22500))

    def test_clock_reaches_validated_night_through_a_continuous_simulated_day(self):
        self.wake()
        for half_second in range(1, 1351):
            elapsed = half_second / 2
            sky = "jour" if elapsed < 580 else None
            if elapsed >= 650:
                sky = "nuit"
            phase, tick = self.burst(106 + elapsed, Interface.WORLD, sky)
        self.assertEqual((phase.value, tick.value), ("nuit", 13500))


if __name__ == "__main__":
    unittest.main()
