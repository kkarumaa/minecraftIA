import re
import sys
import time
import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import screen_fixtures as fx
from minecraftia.screen_f3 import (
    F3_KEY,
    F3Checks,
    F3Expectation,
    F3Format,
    F3Geometry,
    F3State,
    F3Verdict,
    OpenReason,
    decide_f3_open,
    read_f3,
    verify_f3_opened,
)
from minecraftia.screen_observation import NOT_READ, Field, Interface, Quality, Source, WorldReading
from minecraftia.screen_profile import ClientProfile, physical_key_code
from minecraftia.screen_text import TextStyle
from minecraftia.state import Uncertain

T = 100.0
FONT = fx.fictive_font()
STYLE = TextStyle(color=fx.TEXT, shadow=fx.SHADOW)
TRUTH = {"position": (12.345, 64.0, -7.25), "yaw": 180.0, "pitch": 12.5, "dimension": "minecraft:overworld",
         "target_block": (12, 65, -10), "target_type": "chest"}


def profile(scale=2, size=(1280, 720), version="0.0", keys=True, reduced=None, scale_ok=True):
    def config(value):
        return Field.valid(value, Source.CONFIG, 0.9, None, "test")
    scale_field = Field.valid(scale, Source.DERIVED, 1.0, None, "test") if scale_ok else NOT_READ
    return ClientProfile(
        resolution=size, version=config(version) if version else NOT_READ, gui_scale=scale_field,
        key_codes=config((("key.forward", 0x11),)) if keys else NOT_READ,
        reduced_debug_info=config(reduced) if reduced is not None else NOT_READ)


def read(fixture, prof=None, **options):
    prof = prof or profile(fixture.scale, (fixture.frame.width, fixture.frame.height))
    options.setdefault("style", STYLE)
    options.setdefault("seq", 7)
    return read_f3(fixture.frame, prof, captured_at=T, font=FONT, **options)


def values(reading):
    return {name: getattr(reading, name).value for name in TRUTH}


def lines_frame(left, right=(), scale=2, width=1280, height=720, noise=None, cover=None):
    """Trame F3 fictive avec des lignes libres. ``None`` laisse une ligne vide ; ``("!", n)`` dessine une ligne
    illisible (blocs de la couleur du texte, sans ombre) ; ``right`` est aligné à droite."""
    canvas = fx.Canvas(width, height)
    if noise is not None:
        canvas.pixels[:] = noise
    pitch, top = 9 * scale, 2 * scale
    for column, lines in (("left", left), ("right", right)):
        for slot, text in enumerate(lines):
            if text is None:
                continue
            y = top + slot * pitch
            if isinstance(text, tuple):
                x = 2 * scale if column == "left" else width - 2 * scale - text[1] * 6 * scale
                for k in range(text[1]):
                    canvas.rect(x + k * 6 * scale, y, 4 * scale, 5 * scale, fx.TEXT)
                continue
            x = 2 * scale if column == "left" else width - 2 * scale - len(text) * fx.ADVANCE * scale
            canvas.text(x, y, text, scale)
    if cover is not None:
        canvas.rect(*cover, (90, 20, 120))
    return fx.Fixture("custom", canvas.freeze(), scale)


STANDARD = ["FictiveCraft 0.0 (fictive/none)", "XYZ: 12.345 / 64.00000 / -7.250", "Block: 12 64 -8",
            "Facing: south (0.0 / 12.5)", "Dimension: minecraft:overworld"]


class NominalReadingTests(unittest.TestCase):
    def test_nominal_variants_at_three_scales_give_validated_fields(self):
        variants = fx.f3_variants()
        for name in ("f3_nominal_s1_small", "f3_nominal_s2", "f3_nominal_s3_1080p", "f3_layout_b"):
            with self.subTest(name):
                reading = read(variants[name])
                self.assertIs(reading.state, F3State.OPEN)
                self.assertEqual(reading.problems, ())
                self.assertEqual(values(reading), TRUTH)
                for field_name in TRUTH:
                    field = getattr(reading, field_name)
                    self.assertTrue(field.ok, field_name)
                    self.assertIs(field.source, Source.SCREEN)
                    self.assertEqual(field.captured_at, T)
                    self.assertNotIn("12.345", field.evidence)  # jamais de coordonnées dans la preuve
                self.assertEqual(reading.position.confidence, 1.0)  # recoupée par Block
                self.assertEqual(reading.yaw.confidence, 1.0)  # recoupé par la direction
                self.assertLess(reading.pitch.confidence, 1.0)
                self.assertEqual((reading.client_version.value, reading.loader.value), ("0.0", "none"))
                self.assertEqual(reading.seq, 7)

    def test_negative_coordinates_keep_their_sign(self):
        reading = read(fx.f3_variants()["f3_negative_sign"])
        self.assertEqual(reading.position.value, (-12.5, 64.0, -7.25))

    def test_to_world_reading_is_partial(self):
        reading = read(fx.f3_variants()["f3_nominal_s2"])
        world = reading.to_world_reading()
        self.assertIsInstance(world, WorldReading)
        self.assertEqual(world.position, reading.position)
        for name in ("stationary", "empty_hands", "phase", "day_tick", "target_chest_partner"):
            self.assertIs(getattr(world, name), NOT_READ)
        later = reading.to_world_reading(stationary=Field.valid(True, Source.DERIVED, 0.9, T, "test"))
        self.assertTrue(later.stationary.value)

    def test_reading_is_deterministic(self):
        fixture = fx.f3_variants()["f3_nominal_s2"]
        self.assertEqual(read(fixture), read(fixture))

    def test_target_absent_is_a_valid_none_when_nothing_is_unreadable(self):
        fixture = fx.f3_frame(spec=fx.F3Spec(target=None))
        reading = read(fixture)
        self.assertIs(reading.state, F3State.OPEN)
        self.assertTrue(reading.target_block.ok)
        self.assertIsNone(reading.target_block.value)
        self.assertIsNone(reading.target_type.value)
        self.assertTrue(reading.target_type.ok)


class StateDistinctionTests(unittest.TestCase):
    def test_closed_f3_is_masked_with_an_explicit_problem(self):
        reading = read(fx.f3_variants()["f3_closed"])
        self.assertIs(reading.state, F3State.CLOSED)
        self.assertEqual([p.code for p in reading.problems], ["f3_closed"])
        for name in TRUTH:
            self.assertIs(getattr(reading, name).quality, Quality.MASKED)
        self.assertEqual(reading.lines_read, 0)

    def test_reduced_debug_info_is_distinct_from_closed(self):
        reading = read(fx.f3_variants()["f3_reduced_debug"])
        self.assertIs(reading.state, F3State.REDUCED)
        self.assertEqual([p.code for p in reading.problems], ["reduced_debug_info"])
        for name in ("position", "target_block", "target_type"):
            self.assertIs(getattr(reading, name).quality, Quality.MASKED, name)
        self.assertEqual((reading.yaw.value, reading.dimension.value), (180.0, "minecraft:overworld"))

    def test_unreadable_line_in_the_position_column_forbids_the_reduced_claim(self):
        frame = lines_frame([STANDARD[0], ("!", 10), STANDARD[3], STANDARD[4]])
        reading = read(frame)
        self.assertIs(reading.state, F3State.OPEN)
        self.assertIs(reading.position.quality, Quality.UNREADABLE)
        self.assertNotIn("reduced_debug_info", {p.code for p in reading.problems})

    def test_unknown_text_is_neither_closed_nor_reduced(self):
        reading = read(lines_frame(["Hello world", "Nothing here"]))
        self.assertIs(reading.state, F3State.UNKNOWN)
        self.assertEqual({p.code for p in reading.problems}, {"unreadable"})
        for name in TRUTH:
            self.assertIs(getattr(reading, name).quality, Quality.UNREADABLE)

    def test_altered_glyph_and_covered_line_are_unreadable_not_masked(self):
        for name in ("f3_ambiguous_glyph", "f3_partially_covered"):
            with self.subTest(name):
                reading = read(fx.f3_variants()[name])
                self.assertIs(reading.state, F3State.OPEN)
                self.assertIs(reading.position.quality, Quality.UNREADABLE)
                self.assertIsNone(reading.position.value)
                self.assertIn(("unreadable", "position"), [(p.code, p.field) for p in reading.problems])
                self.assertTrue(reading.yaw.ok and reading.dimension.ok)  # les autres lignes restent lues

    def test_scale_not_validated_or_bad_frame_gives_unknown_fields(self):
        fixture = fx.f3_variants()["f3_nominal_s2"]
        reading = read(fixture, profile(scale_ok=False))
        self.assertIs(reading.state, F3State.UNKNOWN)
        self.assertEqual([(p.code, p.field) for p in reading.problems], [("unreadable", "profile.gui_scale")])
        broken = replace(fixture, frame=replace(fixture.frame, rgb=fixture.frame.rgb[:-3]))
        self.assertIs(read(broken).position.quality, Quality.UNREADABLE)

    @staticmethod
    def decision_for(reading):
        return decide_f3_open(reading, profile(), seq=1, captured_at=T)

    def test_wrong_profile_scale_never_yields_values(self):
        fixture = fx.f3_variants()["f3_nominal_s2"]
        for wrong in (1, 3):
            reading = read(fixture, profile(wrong))
            self.assertFalse(reading.position.ok, wrong)
            self.assertIsNot(reading.state, F3State.CLOSED)  # jamais « fermé » : F3 est ouvert, l'échelle est fausse
            self.assertEqual(self.decision_for(reading).press, False)

    def test_random_noise_never_produces_validated_fields(self):
        noise = np.random.default_rng(3).integers(0, 256, (240, 320, 3), dtype=np.uint8).tobytes()
        frame = fx.Fixture("noise", fx.FakeFrame(320, 240, noise), 1)
        reading = read(frame, profile(1, (320, 240)))
        self.assertFalse(any(getattr(reading, name).ok for name in TRUTH))


class CrossCheckTests(unittest.TestCase):
    def test_block_that_contradicts_xyz_is_inconsistent(self):
        reading = read(fx.f3_variants()["f3_block_mismatch"])
        self.assertIs(reading.position.quality, Quality.INCONSISTENT)
        self.assertIsNone(reading.position.value)
        self.assertIn(("inconsistent", "position"), [(p.code, p.field) for p in reading.problems])

    def test_facing_that_contradicts_the_yaw_is_inconsistent(self):
        reading = read(fx.f3_variants()["f3_facing_mismatch"])
        self.assertIs(reading.yaw.quality, Quality.INCONSISTENT)
        self.assertIs(reading.pitch.quality, Quality.INCONSISTENT)
        self.assertTrue(reading.position.ok)

    def test_facing_boundaries_follow_the_client_rounding(self):
        def yaw_quality(direction, yaw):
            frame = lines_frame([STANDARD[1], STANDARD[2], f"Facing: {direction} ({yaw} / 0.0)"])
            return read(frame).yaw.quality

        self.assertIs(yaw_quality("west", "45.0"), Quality.OK)  # [45, 135[ : ouest
        self.assertIs(yaw_quality("south", "45.0"), Quality.OK)  # 44.96 s'affiche 45.0 : tolérance d'affichage
        self.assertIs(yaw_quality("south", "46.0"), Quality.INCONSISTENT)
        self.assertIs(yaw_quality("north", "-180.0"), Quality.OK)
        self.assertIs(yaw_quality("east", "-90.0"), Quality.OK)
        self.assertIs(yaw_quality("east", "90.0"), Quality.INCONSISTENT)

    def test_relative_block_coordinates_are_crossed_when_present(self):
        good = lines_frame([STANDARD[1], "Block: 12 64 -8 [12 0 8]"])
        self.assertEqual(read(good).position.confidence, 1.0)
        bad = lines_frame([STANDARD[1], "Block: 12 64 -8 [1 0 8]"])
        self.assertIs(read(bad).position.quality, Quality.INCONSISTENT)

    def test_position_without_block_line_is_less_trusted(self):
        reading = read(lines_frame([STANDARD[0], STANDARD[1], STANDARD[3], STANDARD[4]]))
        self.assertTrue(reading.position.ok)
        self.assertLess(reading.position.confidence, 1.0)
        self.assertIs(reading.state, F3State.OPEN)

    def test_duplicate_lines_are_unreadable(self):
        reading = read(lines_frame(STANDARD + [STANDARD[1]]))
        self.assertIs(reading.position.quality, Quality.UNREADABLE)
        reading = read(lines_frame(STANDARD + [STANDARD[4]]))
        self.assertIs(reading.dimension.quality, Quality.UNREADABLE)

    def test_target_geometry_checks_are_on_by_default_and_configurable(self):
        spec = fx.F3Spec(position=(0.5, 64.0, 0.5), yaw=0.0, pitch=0.0, target=(0, 65, 3))
        ray = F3Checks(target_max_distance=6.0, target_ray=True)
        self.assertTrue(read(fx.f3_frame(spec=spec), checks=ray).target_block.ok)
        self.assertEqual(read(fx.f3_frame(spec=spec), checks=ray).target_block.confidence, 1.0)
        for target in ((10, 65, 3), (0, 65, -3), (0, 65, 30)):  # de côté, derrière, trop loin
            bad = read(fx.f3_frame(spec=replace(spec, target=target)), checks=ray)
            self.assertIs(bad.target_block.quality, Quality.INCONSISTENT, target)
            self.assertIs(bad.target_type.quality, Quality.INCONSISTENT, target)
        # activé par défaut : portée 6,0 et rayon du regard
        self.assertEqual(F3Checks().target_max_distance, 6.0)
        self.assertTrue(read(fx.f3_variants()["f3_nominal_s2"]).target_block.ok)
        self.assertEqual(read(fx.f3_variants()["f3_nominal_s2"]).target_block.confidence, 1.0)
        out = read(fx.f3_variants()["f3_target_out_of_range"])
        self.assertIs(out.target_block.quality, Quality.INCONSISTENT)
        self.assertIn(("inconsistent", "target_block"), [(p.code, p.field) for p in out.problems])
        off = F3Checks(target_max_distance=None, target_ray=False)
        self.assertTrue(read(fx.f3_variants()["f3_target_out_of_range"], checks=off).target_block.ok)
        wider = F3Checks(target_max_distance=60.0)  # client moddé : portée augmentée
        self.assertTrue(read(fx.f3_variants()["f3_target_out_of_range"], checks=wider).target_block.ok)
        # distance seule
        far = replace(spec, target=(40, 65, 3))
        loose = F3Checks(target_max_distance=None, target_ray=True, ray_margin=500)
        self.assertTrue(read(fx.f3_frame(spec=far), checks=loose).target_block.ok)
        self.assertIs(read(fx.f3_frame(spec=far), checks=F3Checks(target_max_distance=6.0)).target_block.quality,
                      Quality.INCONSISTENT)
        with self.assertRaises(Uncertain):
            F3Checks(target_max_distance=-1.0)

    def test_version_mismatch_with_the_profile_is_reported_without_blocking(self):
        fixture = fx.f3_variants()["f3_nominal_s2"]
        reading = read(fixture, profile(2, version="9.9"))
        self.assertEqual([p.code for p in reading.problems], ["version_mismatch"])
        self.assertTrue(reading.position.ok)
        self.assertEqual(read(fixture, profile(2, version=None)).client_version.value, "0.0")


class FormatTests(unittest.TestCase):
    def test_strict_formats_reject_instead_of_guessing(self):
        cases = {
            "position": [STANDARD[0], "XYZ: 12.35 / 64.00000 / -7.250", STANDARD[2], STANDARD[3], STANDARD[4]],
            "yaw": [STANDARD[0], STANDARD[1], STANDARD[2], "Facing: south (200.0 / 12.5)", STANDARD[4]],
            "dimension": [STANDARD[0], STANDARD[1], STANDARD[2], STANDARD[3], "Dimension: Over World"],
        }
        for name, lines in cases.items():
            with self.subTest(name):
                self.assertFalse(getattr(read(lines_frame(lines)), name).ok)
        up = read(lines_frame([STANDARD[1], STANDARD[2], "Facing: up (0.0 / 12.5)"]))
        self.assertIs(up.yaw.quality, Quality.UNREADABLE)

    def test_coordinates_beyond_the_world_limits_are_refused(self):
        frame = lines_frame(["XYZ: 31000000.000 / 64.00000 / -7.250", "Block: 31000000 64 -8"])
        self.assertIs(read(frame).position.quality, Quality.UNREADABLE)

    def test_alternative_dimension_line(self):
        frame = lines_frame(STANDARD[:4] + ["minecraft:the_nether FC: 0"])
        self.assertEqual(read(frame).dimension.value, "minecraft:the_nether")

    def test_replaceable_format_and_geometry(self):
        custom = F3Format(xyz=re.compile(r"POS (?P<x>-?[0-9]+\.[0-9]{3}) (?P<y>-?[0-9]+\.[0-9]{5}) "
                                         r"(?P<z>-?[0-9]+\.[0-9]{3})"))
        frame = lines_frame(["POS 12.345 64.00000 -7.250", STANDARD[2], STANDARD[3], STANDARD[4]])
        self.assertEqual(read(frame, format=custom).position.value, (12.345, 64.0, -7.25))
        self.assertFalse(read(frame).position.ok)  # le format par défaut ne le reconnaît pas
        shifted = lines_frame([None, None] + STANDARD)
        self.assertEqual(read(shifted, geometry=F3Geometry(first_line_y=2, pitch=9, max_lines=10)).position.value,
                         (12.345, 64.0, -7.25))
        with self.assertRaises(Uncertain):
            F3Geometry(pitch=0)
        with self.assertRaises(Uncertain):
            F3Format(position_side="middle")

    def test_target_type_classification_and_right_column(self):
        left = STANDARD[1:]
        for block_id, expected in (("minecraft:chest", "chest"), ("minecraft:red_bed", "bed"),
                                   ("minecraft:furnace", "furnace"), ("minecraft:stone", None)):
            with self.subTest(block_id):
                frame = lines_frame(left, ["Targeted Block: 12, 64, -4", block_id])
                reading = read(frame)
                self.assertEqual(reading.target_block.value, (12, 64, -4))
                self.assertTrue(reading.target_type.ok)
                self.assertEqual(reading.target_type.value, expected)

    def test_target_without_its_type_line_keeps_the_block_and_flags_the_type(self):
        reading = read(lines_frame(STANDARD[1:], ["Targeted Block: 12, 64, -4"]))
        self.assertEqual(reading.target_block.value, (12, 64, -4))
        self.assertIs(reading.target_type.quality, Quality.UNREADABLE)

    def test_missing_target_is_uncertain_when_an_unreadable_line_could_hide_it(self):
        right_noise = lines_frame(STANDARD[1:], [("!", 12)])
        self.assertIs(read(right_noise).target_block.quality, Quality.UNREADABLE)
        left_noise = lines_frame(STANDARD[1:] + [("!", 12)])  # côté gauche : ne concerne pas la cible à droite
        self.assertIsNone(read(left_noise).target_block.value)
        self.assertTrue(read(left_noise).target_block.ok)
        lax = F3Format(target_side="left")
        self.assertIs(read(left_noise, format=lax).target_block.quality, Quality.UNREADABLE)


class OpenDecisionTests(unittest.TestCase):
    def setUp(self):
        self.closed = read(fx.f3_variants()["f3_closed"], seq=5)
        self.open = read(fx.f3_variants()["f3_nominal_s2"], seq=5)
        self.reduced = read(fx.f3_variants()["f3_reduced_debug"], seq=5)
        self.unknown = read(lines_frame(["Hello world"]), seq=5)
        self.profile = profile()

    def decide(self, reading, prof=None, **options):
        return decide_f3_open(reading, prof or self.profile, seq=5, captured_at=T, **options)

    def test_press_only_when_f3_is_certainly_closed(self):
        decision = self.decide(self.closed)
        self.assertTrue(decision.press)
        self.assertIs(decision.reason, OpenReason.F3_CLOSED)
        self.assertEqual(decision.key, F3_KEY)
        self.assertEqual(decision.key_code, physical_key_code("key.keyboard.f3"))
        self.assertEqual(decision.expectation, F3Expectation(after_seq=5, not_before=T))
        self.assertEqual([p.code for p in decision.problems], ["f3_closed"])

    def test_no_press_in_every_other_state(self):
        expected = {OpenReason.ALREADY_OPEN: self.open, OpenReason.REDUCED_DEBUG_INFO: self.reduced,
                    OpenReason.STATE_UNCERTAIN: self.unknown}
        for reason, reading in expected.items():
            with self.subTest(reason):
                decision = self.decide(reading)
                self.assertFalse(decision.press)
                self.assertIs(decision.reason, reason)
                self.assertIsNone(decision.expectation)
                self.assertIsNone(decision.key_code)

    def test_blocking_profiles_forbid_the_key(self):
        for prof in (profile(keys=False), profile(scale_ok=False)):
            decision = self.decide(self.closed, prof)
            self.assertFalse(decision.press)
            self.assertIs(decision.reason, OpenReason.PROFILE_BLOCKING)
        unknown_version = self.decide(self.closed, profile(version=None))
        self.assertTrue(unknown_version.press)  # unknown_format seul : F3 sert à lire la version
        self.assertFalse(self.decide(self.closed, profile(version=None, keys=False)).press)
        self.assertFalse(self.decide(self.closed, profile(version=None, scale_ok=False)).press)

    def test_reduced_debug_info_option_forbids_the_key(self):
        decision = self.decide(self.closed, profile(reduced=True))
        self.assertFalse(decision.press)
        self.assertIs(decision.reason, OpenReason.REDUCED_DEBUG_INFO)
        self.assertTrue(self.decide(self.closed, profile(reduced=False)).press)

    def test_interface_must_be_the_game_view_when_given(self):
        def interface(value, quality=Quality.OK):
            if quality is Quality.OK:
                return Field.valid(value, Source.SCREEN, 0.9, T, "test")
            return Field.unknown(quality, T, "test")

        self.assertTrue(self.decide(self.closed, interface=interface(Interface.WORLD)).press)
        for given in (interface(Interface.PAUSE), interface(Interface.CHEST), interface(None, Quality.UNREADABLE)):
            decision = self.decide(self.closed, interface=given)
            self.assertFalse(decision.press)
            self.assertIs(decision.reason, OpenReason.INTERFACE_NOT_WORLD)

    def test_stale_observation_and_invalid_identity_are_refused(self):
        self.assertIs(self.decide(self.closed, now=T + 60, max_age=2.0).reason, OpenReason.STALE)
        self.assertTrue(self.decide(self.closed, now=T + 1, max_age=2.0).press)
        for seq in (-1, "5", None):
            self.assertIs(decide_f3_open(self.closed, self.profile, seq=seq, captured_at=T).reason,
                          OpenReason.INVALID)
        self.assertIs(decide_f3_open(self.closed, self.profile, seq=5, captured_at=float("nan")).reason,
                      OpenReason.INVALID)

    def test_f3_key_is_configurable(self):
        self.assertEqual(self.decide(self.closed, key="key.keyboard.f12").key_code,
                         physical_key_code("key.keyboard.f12"))
        direct = self.decide(self.closed, key_code=0x3E)
        self.assertEqual((direct.key_code, direct.key), (0x3E, None))
        unknown = self.decide(self.closed, key="key.keyboard.nope")
        self.assertFalse(unknown.press)
        self.assertIs(unknown.reason, OpenReason.UNKNOWN_KEY)
        self.assertIs(self.decide(self.closed, resolver=lambda name: None).reason, OpenReason.UNKNOWN_KEY)

    def test_effect_is_proved_only_by_a_distinct_later_observation(self):
        decision = self.decide(self.closed)
        expectation = decision.expectation
        opened = read(fx.f3_variants()["f3_nominal_s2"])
        reduced = read(fx.f3_variants()["f3_reduced_debug"])
        closed = read(fx.f3_variants()["f3_closed"])
        self.assertTrue(verify_f3_opened(expectation, opened, seq=6, captured_at=T + 0.2).confirmed)
        self.assertTrue(verify_f3_opened(expectation, reduced, seq=6, captured_at=T + 0.2).confirmed)
        same_seq = verify_f3_opened(expectation, opened, seq=5, captured_at=T + 0.2)
        self.assertIs(same_seq.verdict, F3Verdict.NOT_DISTINCT)
        old_time = verify_f3_opened(expectation, opened, seq=6, captured_at=T)
        self.assertIs(old_time.verdict, F3Verdict.NOT_DISTINCT)
        self.assertIs(verify_f3_opened(expectation, closed, seq=6, captured_at=T + 0.2).verdict,
                      F3Verdict.NOT_VISIBLE)
        self.assertIs(verify_f3_opened(expectation, self.unknown, seq=6, captured_at=T + 0.2).verdict,
                      F3Verdict.UNCERTAIN)
        self.assertIs(verify_f3_opened(expectation, opened, seq="6", captured_at=T + 0.2).verdict,
                      F3Verdict.UNCERTAIN)

    def test_scripted_sequence_never_presses_twice_on_an_unproven_effect(self):
        first = self.decide(self.closed)
        self.assertTrue(first.press)
        # la touche n'a pas encore d'effet visible : la trame suivante montre toujours F3 fermé
        still_closed = verify_f3_opened(first.expectation, self.closed, seq=6, captured_at=T + 0.2)
        self.assertFalse(still_closed.confirmed)
        # aucune nouvelle décision n'est prise sur la trame ancienne : elle reste soumise à la péremption
        late = decide_f3_open(self.closed, self.profile, seq=6, captured_at=T + 0.2, now=T + 30, max_age=2.0)
        self.assertFalse(late.press)


class TimingTests(unittest.TestCase):
    def test_full_hd_frame_with_a_busy_background_is_read_within_budget(self):
        rng = np.random.default_rng(11)
        noise = rng.integers(0, 256, (1080, 1920, 3), dtype=np.uint8).tobytes()
        left = STANDARD + ["Chunk: 0 4 -1 in r.0.-1"] + [f"Line {n}: {n * 37 % 100}.{n}" for n in range(16)]
        right = ["Java: 21 64bit", "Mem: 40 400/1000MB"] + [None] * 4 + ["Targeted Block: 12, 64, -4",
                                                                           "minecraft:chest"]
        frame = lines_frame(left, right, scale=3, width=1920, height=1080, noise=noise)
        started = time.perf_counter()
        reading = read(frame, profile(3, (1920, 1080)))
        elapsed = time.perf_counter() - started
        self.assertEqual(reading.position.value, (12.345, 64.0, -7.25))
        self.assertEqual(reading.target_type.value, "chest")
        self.assertLess(elapsed, 0.3, f"lecture trop lente : {elapsed:.3f} s")

    def test_rects_used_by_scanning_stay_inside_the_frame(self):
        # géométrie extrême : peu de lignes sur une petite trame, aucune exception
        fixture = fx.f3_frame(width=854, height=480, scale=1)
        reading = read(fixture, profile(1, (854, 480)), geometry=F3Geometry(max_lines=200))
        self.assertTrue(reading.position.ok)
        narrow = fx.f3_frame(width=320, height=240, scale=1)  # lignes plus larges que la moitié : coupées, illisibles
        cut = read(narrow, profile(1, (320, 240)))
        self.assertFalse(cut.position.ok)
        self.assertTrue(read(narrow, profile(1, (320, 240)), geometry=F3Geometry(split=0.8)).position.ok)
        with self.assertRaises(Uncertain):
            F3Geometry(split=0.1)


if __name__ == "__main__":
    unittest.main()
