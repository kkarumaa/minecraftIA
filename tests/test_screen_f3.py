import dataclasses
import json
import re
import sys
import time
import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import screen_fixtures as fx
from minecraftia.screen_f3 import (
    DEFAULT_GEOMETRY,
    F3_KEY,
    F3_STYLE,
    F3Checks,
    F3Expectation,
    F3Format,
    F3Geometry,
    F3State,
    F3Verdict,
    OpenReason,
    assemble_f3,
    decide_f3_open,
    find_target_row,
    find_toasts,
    read_f3,
    scan_f3,
    verify_f3_opened,
)
from minecraftia.screen_observation import NOT_READ, Field, Interface, Quality, Source, WorldReading
from minecraftia.screen_profile import ClientProfile, physical_key_code
from minecraftia.screen_text import TemplateGlyphReader, TextStyle, font_from_glyph_sheet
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
    def test_shadowless_text_on_translucent_background_is_a_style_parameter(self):
        """Variante « vanilla probable » de F3 (à confirmer sur le client) : sans ombre, fond translucide."""
        shadowless = TextStyle(color=fx.TEXT, shadow=None)
        for scale in (1, 2, 3):
            fixture = fx.f3_frame(scale=scale, shadow=False, translucent=True)
            reading = read(fixture, style=shadowless)
            self.assertEqual(values(reading), TRUTH, scale)
            self.assertEqual(reading.problems, ())
        shadowed = fx.f3_frame(shadow=False, translucent=True)
        self.assertIsNot(read(shadowed).state, F3State.OPEN)  # le style avec ombre ne lit pas ce rendu : échec sûr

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
        # activé par défaut : portée de F3 (20,0) et rayon du regard
        self.assertEqual(F3Checks().target_max_distance, 20.0)
        level = fx.F3Spec(position=(4.5, -60.0, 8.5), yaw=0.0, pitch=5.3, target=(4, -61, 26))  # cas mesuré, 1.20.1
        self.assertTrue(read(fx.f3_frame(spec=level)).target_block.ok)
        self.assertIs(read(fx.f3_frame(spec=level), checks=F3Checks(target_max_distance=6.0)).target_block.quality,
                      Quality.INCONSISTENT)  # l'ancienne portée bloquait ce regard au loin
        beyond = fx.F3Spec(position=(0.5, 64.0, 0.5), yaw=0.0, pitch=0.0, target=(0, 65, 22))
        self.assertIs(read(fx.f3_frame(spec=beyond)).target_block.quality, Quality.INCONSISTENT)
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

    def test_the_sun_in_the_last_column_is_not_damaged_text(self):
        """Essai du 2026-12-19 : le halo du soleil a la couleur du texte dans la marge que le fond ne couvre pas."""
        fixture = lines_frame(STANDARD[1:], ["Targeted Block: 12, 64, -4", "minecraft:oak_log"])
        width, height = fixture.frame.width, fixture.frame.height
        for columns, readable in ((1, True), (4, False)):  # plus large, le texte est vraiment recouvert
            with self.subTest(columns):
                canvas = fx.Canvas(width, height)
                canvas.pixels[:] = fixture.frame.rgb
                canvas.rect(width - columns * 2, 5, columns * 2, 3, fx.TEXT)
                self.assertEqual(read(fx.Fixture("sun", canvas.freeze(), 2)).target_block.ok, readable)

    def test_the_sun_in_the_first_column_is_not_damaged_text(self):
        """Essai du 2026-12-19 (bouleau naturel, regard vers le haut) : même halo, dans la marge de gauche."""
        fixture = lines_frame(STANDARD[1:], ["Targeted Block: 12, 64, -4", "minecraft:oak_log"])
        width, height = fixture.frame.width, fixture.frame.height
        canvas = fx.Canvas(width, height)
        canvas.pixels[:] = fixture.frame.rgb
        canvas.rect(0, 0, 2, height, fx.TEXT)
        found = read(fx.Fixture("sun", canvas.freeze(), 2))
        self.assertTrue(found.position.ok and found.yaw.ok and found.pitch.ok and found.target_block.ok)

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


# ---------------------------------------------------------------------------------------------------
# Rendu réel de 1.20.6 vanilla (mesuré le 2026-12-12) : texte gris sans ombre, fond translucide par ligne,
# colonne droite alignée à droite, soulignement, valeur colorée, bulle de tutoriel, chevauchements
# ---------------------------------------------------------------------------------------------------

RED, GREEN = (252, 84, 84), (84, 252, 84)
BG_ALPHA = 144  # fond de F3 : (80, 80, 80) à l'opacité 0x90, mesuré


def vanilla_frame(left, right=(), scale=4, width=1888, height=1104, underline=(), toast=None, seed=5, snow=False):
    """Trame fictive qui reproduit la mise en forme mesurée sur 1.20.6 vanilla : texte (221, 221, 221) sans ombre, fond
    translucide de la rangée -1 à la rangée 7 de chaque ligne (une ligne ``None`` reste sans fond), colonne droite
    finissant à ``largeur - 2`` px d'interface, trait de soulignement juste sous la cellule du texte. Une ligne est un
    texte ou une liste de ``(texte, couleur)``. ``underline`` : ``(colonne, rang)`` des lignes soulignées ; ``toast`` :
    rectangle ``(x, y, l, h)`` d'une bulle opaque posée par-dessus. ``snow`` : monde clair, semé
    de pixels d'interface de la couleur exacte du texte."""
    rng = np.random.default_rng(seed)
    cells = rng.integers(40, 130, (height // scale + 1, width // scale + 1, 3), dtype=np.uint8)
    if snow:
        cells = cells // 8 + 238
        cells[rng.random(cells.shape[:2]) < 0.2] = F3_STYLE.color
    terrain = np.repeat(np.repeat(cells, scale, axis=0), scale, axis=1)[:height, :width]
    canvas = fx.Canvas(width, height)
    canvas.pixels[:] = terrain.tobytes()
    view = np.frombuffer(canvas.pixels, dtype=np.uint8).reshape(height, width, 3)
    for column, lines in (("left", left), ("right", right)):
        for slot, item in enumerate(lines):
            if item is None:
                continue
            parts = [(item, None)] if isinstance(item, str) else list(item)
            total = sum(len(text) for text, _ in parts) * fx.ADVANCE * scale
            gui_width = -(-width // scale)  # largeur d'interface (arrondie en haut) : la grille part de la gauche
            x = 2 * scale if column == "left" else (gui_width - 2) * scale - total
            y = (2 + 9 * slot) * scale
            x0, y0, x1, y1 = max(x - scale, 0), y - scale, min(x + total + scale, width), y + 8 * scale
            region = view[y0:y1, x0:x1].astype(np.uint16)
            view[y0:y1, x0:x1] = ((region * (255 - BG_ALPHA) + 80 * BG_ALPHA) // 255).astype(np.uint8)
            offset = 0
            for text, color in parts:
                shade = color or F3_STYLE.color
                canvas.text(x + offset * fx.ADVANCE * scale, y, text, scale, color=shade, shadow=False)
                offset += len(text)
            if (column, slot) in underline:
                canvas.rect(x, y + fx.GLYPH_H * scale, total, scale, F3_STYLE.color)
    if toast is not None:
        canvas.rect(*toast, (198, 198, 198))
        canvas.rect(toast[0] + 2 * scale, toast[1] + 2 * scale, toast[2] // 2, 2 * scale, (60, 20, 80))
    return fx.Fixture("vanilla_1_20_6", canvas.freeze(), scale)


def _tags(count=6):
    names = ("foxes_spawnable_on", "valid_spawn", "lush_ground_replaceable", "dirt", "sculk_replaceable",
             "azalea_root_replaceable", "rabbits_spawnable_on", "wolves_spawnable_on")
    return [f"#minecraft:{name}" for name in names[:count]]


VANILLA_LEFT = ["Minecraft 1.20.6 (1.20.6/vanilla)", "115 fps T: 120 vsync fancy fancy-clouds B: 2 GPU: 2",
                "Integrated server @ 2.1/50.0 ms, 2 tx, 13 rx", "C: 35/15000 (s) D: 12, pC: 000, pU: 00, aB: 32",
                "E: 0/13, B: 0, SD: 12", "P: 0. T: 13", "Chunks[C] W: 961, 609 E: 13,6,609",
                "Chunks[S] W: 2809 E: 13,13,6,841,841,0,0", "minecraft:overworld FC: 0", None,
                "XYZ: -4.500 / -60.00000 / 9.500", "Block: -5 -60 9 [11 4 9]", "Chunk: -1 -4 0 [31 0 in r.-1.0.mca]",
                "Facing: south (Towards positive Z) (1.2 / 45.3)", "Client Light: 15 (15 sky, 0 block)"]
VANILLA_RIGHT = (["Java: 21 64bit", "Mem: 40 400/1000MB", "Allocated: 19 1164MB", "Off-heap: 190MB",
                  "CPU: 32x AMD Ryzen 9 16-Core Processor", None, "Display: 1888x1104 (NVIDIA Corporation)", None, None,
                  None, None, "Targeted Block: -5, -61, 11", "minecraft:grass_block",
                  [("snowy: ", None), ("false", RED)]]
                 + _tags())
VANILLA_TRUTH = {"position": (-4.5, -60.0, 9.5), "yaw": 1.2, "pitch": 45.3, "dimension": "minecraft:overworld",
                 "target_block": (-5, -61, 11), "target_type": None}
UNDERLINED = (("right", 11),)


def vanilla_read(fixture, **options):
    options.setdefault("style", F3_STYLE)
    return read(fixture, profile(fixture.scale, (fixture.frame.width, fixture.frame.height), version="1.20.6"),
                **options)


class Vanilla1206RenderTests(unittest.TestCase):
    """Mise en forme mesurée sur 1.20.6 vanilla : style, géométrie et formats par défaut."""

    def test_measured_defaults_read_the_fictive_render_without_any_option(self):
        fixture = vanilla_frame(VANILLA_LEFT, VANILLA_RIGHT, underline=UNDERLINED)
        prof = profile(4, (1888, 1104), version="1.20.6")
        reading = read_f3(fixture.frame, prof, captured_at=T, font=FONT, seq=3)  # style, formats, géométrie par défaut
        self.assertIs(reading.state, F3State.OPEN)
        self.assertEqual(reading.problems, ())
        self.assertEqual(values(reading), VANILLA_TRUTH)
        for name in TRUTH:
            self.assertTrue(getattr(reading, name).ok, name)
        self.assertEqual((reading.position.confidence, reading.target_block.confidence), (1.0, 1.0))  # recoupés
        self.assertEqual((reading.client_version.value, reading.loader.value), ("1.20.6", "vanilla"))

    def test_the_measured_style_is_shadowless_gray_with_colored_booleans(self):
        self.assertEqual(F3_STYLE.color, (221, 221, 221))
        self.assertIsNone(F3_STYLE.shadow)
        self.assertIn((252, 84, 84), F3_STYLE.accents)  # ``false`` mesuré
        self.assertEqual(DEFAULT_GEOMETRY.first_line_y, 2)
        self.assertEqual(DEFAULT_GEOMETRY.pitch, 9)

    def test_underlined_line_reads_like_the_plain_one(self):
        plain = vanilla_read(vanilla_frame(VANILLA_LEFT, VANILLA_RIGHT))
        underlined_frame = vanilla_frame(VANILLA_LEFT, VANILLA_RIGHT, underline=UNDERLINED)
        self.assertNotEqual(vanilla_frame(VANILLA_LEFT, VANILLA_RIGHT).frame.rgb, underlined_frame.frame.rgb)
        underlined = vanilla_read(underlined_frame)
        self.assertEqual(values(underlined), values(plain))
        self.assertEqual(values(underlined)["target_block"], (-5, -61, 11))

    def test_colored_boolean_is_read_whole_not_truncated(self):
        fixture = vanilla_frame(VANILLA_LEFT, VANILLA_RIGHT, underline=UNDERLINED)
        reader = TemplateGlyphReader(FONT, 4, style=F3_STYLE)
        texts = scan_f3(fixture.frame, reader, DEFAULT_GEOMETRY, T).texts
        self.assertEqual(texts[("right", 13)], "snowy: false")
        self.assertEqual(texts[("right", 11)], "Targeted Block: -5, -61, 11")
        # sans couleur d'accent, la valeur colorée serait ignorée : la ligne serait tronquée (d'où ``accents``)
        gray_only = TemplateGlyphReader(FONT, 4, style=TextStyle(color=F3_STYLE.color, shadow=None))
        alone = vanilla_frame([], VANILLA_RIGHT)
        self.assertEqual(scan_f3(alone.frame, gray_only, DEFAULT_GEOMETRY, T).texts[("right", 13)], "snowy:")

    def test_translucent_background_is_not_text(self):
        fixture = vanilla_frame(VANILLA_LEFT, VANILLA_RIGHT, seed=9)
        self.assertEqual(values(vanilla_read(fixture)), VANILLA_TRUTH)
        other_style = read(fixture, profile(4, (1888, 1104)), style=STYLE)
        self.assertIsNot(other_style.state, F3State.OPEN)  # un autre style ne lit pas ce rendu : échec sûr

    def test_tutorial_bubble_over_the_top_right_corner_hides_only_the_lines_it_covers(self):
        # la bulle (128 px de haut) masque les trois premières lignes de droite et le haut de la quatrième
        fixture = vanilla_frame(VANILLA_LEFT, VANILLA_RIGHT, underline=UNDERLINED, toast=(1888 - 640, 0, 640, 128))
        reader = TemplateGlyphReader(FONT, 4, style=F3_STYLE)
        scan = scan_f3(fixture.frame, reader, DEFAULT_GEOMETRY, T)
        self.assertFalse(any(side == "right" and slot < 4 for side, slot in scan.texts))  # dont la quatrième, à demi
        self.assertGreaterEqual(scan.unreadable["right"], 1)  # visible par le bas : jamais lue à demi
        reading = vanilla_read(fixture)
        self.assertEqual(values(reading), VANILLA_TRUTH)
        self.assertEqual(reading.problems, ())

    def test_a_snowy_world_of_the_colour_of_the_text_hides_no_line(self):
        """Vu en jeu : la neige a la couleur exacte du texte ; dimension, position et bloc visé étaient illisibles."""
        fixture = vanilla_frame(VANILLA_LEFT, VANILLA_RIGHT, underline=UNDERLINED, snow=True)
        reading = vanilla_read(fixture)
        self.assertEqual(values(reading), VANILLA_TRUTH)
        self.assertEqual(reading.problems, ())

    def test_covered_corner_makes_an_absent_target_unprovable_when_a_line_is_unreadable(self):
        right = [None] * 3 + ["Off-heap: 190MB"]  # pas de bloc visé ; la quatrième ligne est à demi cachée
        fixture = vanilla_frame(VANILLA_LEFT, right, toast=(1888 - 640, 0, 640, 128))
        reading = vanilla_read(fixture)
        self.assertIs(reading.target_block.quality, Quality.UNREADABLE)  # une ligne illisible pourrait être la cible
        self.assertTrue(reading.position.ok and reading.yaw.ok)  # les lignes utiles de gauche restent lues

    def test_right_tags_that_overlap_a_left_line_make_both_unreadable_but_not_the_others(self):
        long_tag = "#minecraft:" + "azalea_root_replaceable_" * 3 + "dirt"
        right = list(VANILLA_RIGHT)
        right[10] = long_tag  # sur la rangée de XYZ : les deux textes se touchent
        fixture = vanilla_frame(VANILLA_LEFT, right, underline=UNDERLINED)
        reading = vanilla_read(fixture)
        self.assertIs(reading.state, F3State.OPEN)
        self.assertIs(reading.position.quality, Quality.UNREADABLE)
        self.assertIn(("unreadable", "position"), [(p.code, p.field) for p in reading.problems])
        for name in ("yaw", "pitch", "dimension", "target_block", "target_type"):
            self.assertTrue(getattr(reading, name).ok, name)  # Block, Facing, dimension, bloc visé : intacts
        self.assertEqual((reading.yaw.value, reading.target_block.value), (1.2, (-5, -61, 11)))

    def test_overlap_below_the_useful_lines_does_not_disturb_them(self):
        # comme sur la capture : une longue étiquette de droite recouvre une ligne de gauche plus bas
        left = VANILLA_LEFT + [None, None, "Debug charts: [F3+1] Profiler hidden; [F3+2] FPS + TPS"]
        right = list(VANILLA_RIGHT) + [None] * 4
        right += ["#minecraft:" + "sculk_replaceable_world_gen_" * 4 + "x"]
        slot = len(VANILLA_LEFT) + 2
        right = right[:slot] + [None] * (slot - len(right)) + [right[-1]]
        fixture = vanilla_frame(left, right, underline=UNDERLINED)
        scan = scan_f3(fixture.frame, TemplateGlyphReader(FONT, 4, style=F3_STYLE), DEFAULT_GEOMETRY, T)
        self.assertNotIn(("left", slot), scan.texts)  # jamais lue tronquée
        self.assertGreaterEqual(scan.unreadable["left"], 1)
        self.assertEqual(values(vanilla_read(fixture)), VANILLA_TRUTH)

    def test_long_left_line_crossing_the_middle_stays_readable(self):
        # ``Facing: north`` à ``-179.5`` dépasse la moitié d'une fenêtre à l'échelle 3 : la coupure suit le vide
        left = [None] * 2 + ["XYZ: 12.345 / 64.00000 / -7.250", "Block: 12 64 -8",
                             "Facing: north (Towards negative Z) (-179.5 / 12.5)", "minecraft:overworld FC: 0"]
        fixture = vanilla_frame(left, [], scale=3, width=1600, height=900)
        text_end = 2 + len("Facing: north (Towards negative Z) (-179.5 / 12.5)") * fx.ADVANCE
        self.assertGreater(text_end, 1600 // 3 // 2)  # la ligne franchit bien le milieu
        reading = vanilla_read(fixture)
        self.assertEqual((reading.yaw.value, reading.pitch.value), (-179.5, 12.5))
        self.assertEqual(reading.position.value, (12.345, 64.0, -7.25))
        legacy = vanilla_read(fixture, geometry=F3Geometry(gap=0))  # coupure fixe : la ligne est coupée
        self.assertIs(legacy.yaw.quality, Quality.UNREADABLE)

    def test_two_columns_stay_separated_when_both_are_long(self):
        right = [None] * 3 + ["Targeted Block: 12345, -12, -12345", "minecraft:grass_block"]
        left = [None] * 2 + ["XYZ: 12.345 / 64.00000 / -7.250", "Block: 12 64 -8", "Facing: north (-179.5 / 12.5)",
                             "minecraft:overworld FC: 0"]
        fixture = vanilla_frame(left, right, scale=3, width=1600, height=900)
        texts = scan_f3(fixture.frame, TemplateGlyphReader(FONT, 3, style=F3_STYLE), DEFAULT_GEOMETRY, T).texts
        self.assertEqual(texts[("left", 3)], "Block: 12 64 -8")  # rangée de gauche et de droite à la fois
        self.assertEqual(texts[("right", 3)], "Targeted Block: 12345, -12, -12345")
        self.assertEqual(texts[("left", 4)], "Facing: north (-179.5 / 12.5)")
        self.assertEqual(texts[("right", 4)], "minecraft:grass_block")

    def test_word_gap_follows_the_font_space(self):
        # police fictive : espace (6) + vide de fin de glyphe (2 au plus) + vide de début de glyphe (1 au plus) + 1
        self.assertEqual(TemplateGlyphReader(FONT, 2, style=F3_STYLE).word_gap, fx.ADVANCE + 2 + 1 + 1)
        wide = replace(DEFAULT_GEOMETRY, gap=40)
        reading = vanilla_read(vanilla_frame(VANILLA_LEFT, VANILLA_RIGHT, underline=UNDERLINED), geometry=wide)
        self.assertEqual(values(reading), VANILLA_TRUTH)

    def test_orientation_and_target_are_crossed_on_the_measured_render(self):
        wrong_facing = [line.replace("south", "north") if line and line.startswith("Facing") else line
                        for line in VANILLA_LEFT]
        reading = vanilla_read(vanilla_frame(wrong_facing, VANILLA_RIGHT, underline=UNDERLINED))
        self.assertIs(reading.yaw.quality, Quality.INCONSISTENT)
        wrong_block = [line.replace("Block: -5 -60 9", "Block: -5 -61 9") if line else line for line in VANILLA_LEFT]
        self.assertIs(vanilla_read(vanilla_frame(wrong_block, VANILLA_RIGHT)).position.quality, Quality.INCONSISTENT)
        far = list(VANILLA_RIGHT)
        far[11] = "Targeted Block: -5, -61, 40"  # au-delà de la portée de 6 blocs
        reading = vanilla_read(vanilla_frame(VANILLA_LEFT, far, underline=UNDERLINED))
        self.assertIs(reading.target_block.quality, Quality.INCONSISTENT)
        behind = list(VANILLA_RIGHT)
        behind[11] = "Targeted Block: -5, -61, 5"  # derrière le regard (cap sud, bloc plus au nord)
        self.assertIs(vanilla_read(vanilla_frame(VANILLA_LEFT, behind)).target_block.quality, Quality.INCONSISTENT)


# ---------------------------------------------------------------------------------------------------
# Ligne du bloc visé absente : « rien n'est visé » seulement si la zone où elle serait est libre
# ---------------------------------------------------------------------------------------------------

SKY_RIGHT = ["Java: 21 64bit", "Mem: 40 400/1000MB", "Allocated: 19 1164MB", "Off-heap: 190MB",
             "CPU: 32x AMD Ryzen 9 16-Core Processor", None, "Display: 1888x1104 (NVIDIA Corporation)",
             "NVIDIA GeForce RTX 4090/PCIe/SSE2", "3.2.0 NVIDIA 621.14"]  # regard vers le ciel : aucune ligne de bloc
SHORT_TARGET = "Targeted Block: 1, 64, 4"  # 144 px d'interface : tient sous une bulle de 160
NEAR_LEFT = ["Minecraft 1.20.6 (1.20.6/vanilla)"] + [None] * 7 + ["minecraft:overworld FC: 0", None,
             "XYZ: 1.500 / 64.00000 / 2.500", "Block: 1 64 2 [1 0 2]", None,
             "Facing: south (Towards positive Z) (0.0 / 30.0)"]  # cible (1, 64, 4) cohérente avec le regard


def toast_scene(left, right, *, slot=0, visible=160):
    return fx.measured_toast(vanilla_frame(left, right), slot, visible=visible)


class AbsentTargetTests(unittest.TestCase):
    """Une ligne entièrement recouverte ne laisse aucun pixel de texte : son absence ne vaut « rien n'est visé » que si
    la zone attendue (les rangées qui suivent la dernière ligne de droite lue) est vérifiablement libre de bulle."""

    def test_looking_at_the_sky_without_overlay_is_a_valid_nothing(self):
        reading = vanilla_read(vanilla_frame(VANILLA_LEFT, SKY_RIGHT))
        self.assertIs(reading.state, F3State.OPEN)
        for field in (reading.target_block, reading.target_type):
            self.assertTrue(field.ok)
            self.assertIsNone(field.value)
            self.assertEqual(field.confidence, 0.8)
        self.assertEqual(reading.problems, ())
        self.assertEqual(reading.position.value, VANILLA_TRUTH["position"])

    def test_memory_under_ten_percent_padded_with_two_spaces_keeps_the_absence_proven(self):
        # Essai 10.102 (2026-12-18) : F3 formate « Mem: %2d%% » ; sous 10 %, deux espaces se suivent. La ligne était
        # illisible, et l'absence de la ligne du bloc visé n'était plus établie (cassage face au ciel non prouvé).
        right = list(SKY_RIGHT)
        right[1] = "Mem:  6 400/1000MB"
        reading = vanilla_read(vanilla_frame(VANILLA_LEFT, right))
        for field in (reading.target_block, reading.target_type):
            self.assertTrue(field.ok, field.evidence)
            self.assertIsNone(field.value)
        self.assertEqual(reading.problems, ())

    def test_three_spaces_in_a_row_stay_unreadable_and_the_absence_unproven(self):
        right = list(SKY_RIGHT)
        right[1] = "Mem:   6 400/1000MB"
        reading = vanilla_read(vanilla_frame(VANILLA_LEFT, right))
        self.assertFalse(reading.target_block.ok)
        self.assertIs(reading.target_block.quality, Quality.UNREADABLE)

    def test_bubble_covering_the_whole_line_makes_the_absence_unprovable(self):
        # lignes de droite lues au-dessus d'une bulle (rangée 2) qui recouvre entièrement la ligne attendue
        right = ["Java: 21 64bit", "Mem: 40 400/1000MB", "Allocated: 19 1164MB", "Off-heap: 190MB",
                 "CPU: 32x AMD Ryzen 9 16-Core Processor", None, None, None, SHORT_TARGET]
        covered = toast_scene(NEAR_LEFT, right, slot=2)
        scan = scan_f3(covered.frame, TemplateGlyphReader(FONT, 4, style=F3_STYLE), DEFAULT_GEOMETRY, T)
        self.assertNotIn(("right", 8), scan.texts)  # aucun pixel de texte : la ligne est invisible
        self.assertEqual(scan.unreadable["right"], 0)  # et rien d'illisible ne la trahit
        reading = vanilla_read(covered)
        self.assertTrue(reading.position.ok)
        for field in (reading.target_block, reading.target_type):
            self.assertFalse(field.ok)
            self.assertIs(field.quality, Quality.UNREADABLE)
        self.assertIn(("unreadable", "target_block"), [(p.code, p.field) for p in reading.problems])
        self.assertTrue(any("bulle" in p.detail for p in reading.problems if p.field == "target_block"))
        self.assertTrue(reading.position.ok and reading.yaw.ok)  # les autres champs ne sont pas touchés
        # la même scène sans la bulle : le bloc visé est lu
        self.assertEqual(vanilla_read(vanilla_frame(NEAR_LEFT, right)).target_block.value, (1, 64, 4))

    def test_known_empty_row_proves_nothing_is_targeted_under_a_bubble(self):
        # Récolte en jeu (2026-12-19) : la bulle de recette du premier ramassage recouvre le haut de la colonne, et la
        # preuve du cassage attendait 6 s sa disparition. La rangée de la ligne, lue juste avant, tranche.
        seen = scan_f3(vanilla_frame(NEAR_LEFT, [*SKY_RIGHT, None, SHORT_TARGET]).frame,
                       TemplateGlyphReader(FONT, 4, style=F3_STYLE), DEFAULT_GEOMETRY, T)
        prof = profile(4, (1888, 1104), version="1.20.6")
        row = find_target_row(seen.texts, (1888, 1104), 4, F3Format())
        self.assertEqual((row.side, row.slot, row.anchor_slot), ("right", 10, 8))

        def target(right, slot, known=row):
            scene = toast_scene(NEAR_LEFT, right, slot=slot)
            scan = scan_f3(scene.frame, TemplateGlyphReader(FONT, 4, style=F3_STYLE), DEFAULT_GEOMETRY, T)
            return assemble_f3(scan, None, prof, T, 1, F3Format(), F3Checks(), known).target_block
        proven = target(SKY_RIGHT, 0)
        self.assertTrue(proven.ok, proven.evidence)
        self.assertIsNone(proven.value)
        self.assertFalse(target(SKY_RIGHT, 0, None).ok)  # sans rangée connue : comme avant
        self.assertFalse(target([*SKY_RIGHT, None, SHORT_TARGET], 3).ok)  # la bulle recouvre la rangée elle-même
        moved = [*SKY_RIGHT[:8], "autre ligne"]
        self.assertFalse(target(moved, 0).ok)  # ancre différente : la colonne a pu changer
        other = dataclasses.replace(row, size=(1280, 720))
        self.assertFalse(target(SKY_RIGHT, 0, other).ok)

    def test_every_right_line_hidden_under_bubbles_is_unprovable(self):
        reading = vanilla_read(toast_scene(VANILLA_LEFT, [None] * 3))
        self.assertIs(reading.target_block.quality, Quality.UNREADABLE)

    def test_bubble_over_the_top_lines_is_a_covering_too(self):
        # bulle du haut, lignes de droite lues dessous : la place exacte de la ligne est inconnue, rien n'est prouvé
        right = [None] * 4 + SKY_RIGHT[4:]
        reading = vanilla_read(toast_scene(VANILLA_LEFT, right))
        self.assertIs(reading.target_block.quality, Quality.UNREADABLE)
        free = vanilla_read(vanilla_frame(VANILLA_LEFT, right))  # la même scène sans bulle : zone libre
        self.assertTrue(free.target_block.ok)
        self.assertIsNone(free.target_block.value)

    def test_bubble_still_sliding_in_is_a_covering_too(self):
        right = ["Java: 21 64bit", "Mem: 40 400/1000MB", "Allocated: 19 1164MB", "Off-heap: 190MB",
                 "CPU: 32x AMD Ryzen 9 16-Core Processor", None, None, None, SHORT_TARGET]
        sliding = toast_scene(NEAR_LEFT, right, slot=2, visible=40)
        self.assertIs(vanilla_read(sliding).target_block.quality, Quality.UNREADABLE)

    def test_zone_follows_the_side_of_the_target_line(self):
        """La zone attendue est celle de la colonne de la cible : une bulle à droite ne cache pas une cible à gauche."""
        plain = vanilla_frame(VANILLA_LEFT, SKY_RIGHT)
        scan = scan_f3(plain.frame, TemplateGlyphReader(FONT, 4, style=F3_STYLE), DEFAULT_GEOMETRY, T)
        self.assertEqual(scan.toasts, ())
        prof = profile(4, (1888, 1104), version="1.20.6")
        bubble = ((1248, 332, 1888, 460),)  # sur les rangées qui suivent la dernière ligne de droite (rangée 8)
        self.assertEqual(scan.absence_zone("right"), (1888 - 1040, 0, 1888, 440))
        for side, hidden in (("right", True), ("left", False)):
            with self.subTest(side):
                tampered = dataclasses.replace(scan, toasts=bubble)
                reading = assemble_f3(tampered, None, prof, T, 1, F3Format(target_side=side), F3Checks())
                self.assertEqual(reading.target_block.ok, not hidden)
        # une bulle plus bas que la zone (sous les rangées qui suivent la dernière ligne) ne gêne pas ; au-dessus, si
        for toasts, ok in ((((1248, 600, 1888, 728),), True), (((1248, 0, 1888, 128),), False)):
            reading = assemble_f3(dataclasses.replace(scan, toasts=toasts), None, prof, T, 1, F3Format(), F3Checks())
            self.assertEqual(reading.target_block.ok, ok, toasts)
        # sans trame connue, l'absence n'est pas établie
        blind = dataclasses.replace(scan, layout=None)
        self.assertFalse(assemble_f3(blind, None, prof, T, 1, F3Format(), F3Checks()).target_block.ok)

    def test_lines_cut_by_a_menu_panel_are_masked_unless_something_else_is_unreadable(self):
        """Derrière un panneau de menu, une ligne coupée par son bord rend le bloc visé inconnu (masqué), jamais « rien
        n'est visé » ; une ligne illisible pour une autre cause, ou de l'autre colonne, garde le refus."""
        plain = vanilla_frame(VANILLA_LEFT, VANILLA_RIGHT)
        scan = scan_f3(plain.frame, TemplateGlyphReader(FONT, 4, style=F3_STYLE), DEFAULT_GEOMETRY, T)
        prof = profile(4, (1888, 1104), version="1.20.6")
        self.assertEqual(scan.texts[("right", 11)], "Targeted Block: -5, -61, 11")

        def read_scan(scan_, **changes):
            return assemble_f3(dataclasses.replace(scan_, dimmed=True, **changes), None, prof, T, 1, F3Format(),
                               F3Checks())

        no_type = {key: text for key, text in scan.texts.items() if key != ("right", 12)}
        no_target = {key: text for key, text in no_type.items() if key != ("right", 11)}
        for name, texts, clipped in (("ligne du type coupée", no_type, {("right", 12)}),
                                     ("ligne du bloc visé coupée", no_target, {("right", 11)})):
            with self.subTest(name):
                reading = read_scan(scan, texts=texts, clipped=clipped)
                for field in (reading.target_block, reading.target_type):
                    self.assertIs(field.quality, Quality.MASKED)
                self.assertTrue(reading.position.ok)
                self.assertNotIn("target_block", {p.field for p in reading.problems})
                # autre ligne illisible dans la colonne d'une ligne absente, ou ligne coupée de l'autre colonne : refus
                other = read_scan(scan, texts=texts, clipped=clipped, unreadable={"left": 0, "right": 1})
                # (ligne du bloc trouvée : l'illisible ne peut pas être elle ; absente : elle pourrait l'être)
                self.assertIs(other.target_block.quality,
                              Quality.UNREADABLE if texts is no_target else Quality.MASKED)
                left = read_scan(scan, texts=texts, clipped={("left", slot) for _, slot in clipped})
                self.assertIs(left.target_block.quality, Quality.UNREADABLE)
        # sans ligne coupée, derrière un panneau : l'absence reste illisible
        self.assertIs(read_scan(scan, texts=no_target).target_block.quality, Quality.UNREADABLE)
        self.assertIs(read_scan(scan, texts=no_type).target_type.quality, Quality.UNREADABLE)

    def test_toast_detector_on_measured_and_degraded_renders(self):
        plain = vanilla_frame(VANILLA_LEFT, SKY_RIGHT)
        self.assertEqual(find_toasts(plain.frame, 4), ())
        for slot in (0, 1, 4):
            with self.subTest(slot):
                found = find_toasts(fx.measured_toast(plain, slot).frame, 4)
                self.assertEqual(found, ((1888 - 640, slot * 128, 1888, slot * 128 + 128),))
        sliding = find_toasts(fx.measured_toast(plain, 1, visible=50).frame, 4)
        self.assertEqual(sliding, ((1888 - 200, 128, 1888, 256),))
        two = fx.measured_toast(fx.measured_toast(plain, 0), 1)
        self.assertEqual(len(find_toasts(two.frame, 4)), 2)
        self.assertEqual(find_toasts("trame", 4), ())
        self.assertEqual(find_toasts(plain.frame, 0), ())
        black = fx.Fixture("black", fx.Canvas(1888, 1104, (0, 0, 0)).freeze(), 4)
        self.assertEqual(find_toasts(black.frame, 4), ())  # un monde noir n'est pas une bulle

    def test_fictive_f3_layouts_without_a_target_stay_conclusive(self):
        fixture = fx.f3_frame(spec=fx.F3Spec(target=None))
        self.assertIsNone(read(fixture).target_block.value)
        self.assertTrue(read(fixture).target_block.ok)


class RealCaptureTests(unittest.TestCase):
    """Capture réelle de 1.20.6 vanilla (non versionnée : ``captures/`` est ignoré) ; sautée si elle est absente."""

    CAPTURE = ROOT / "captures" / "qualif3-20261212-001025" / "apres.png"

    def test_real_f3_capture_is_read(self):
        from runtime.client_files import read_png

        config = ROOT / "config.local.json"
        if not self.CAPTURE.is_file() or not config.is_file():
            self.skipTest("capture réelle ou config.local.json absents (fichiers locaux, non versionnés)")
        screen = json.loads(config.read_text(encoding="utf-8")).get("screen") or {}
        font_path = screen.get("font_path")
        if not font_path or not Path(font_path).exists():
            self.skipTest("police du client introuvable (clé screen.font_path)")
        font = font_from_glyph_sheet(read_png(font_path, screen.get("font_member")))
        sheet = read_png(self.CAPTURE)
        self.assertEqual((sheet.width, sheet.height, sheet.channels), (1888, 1104, 3))
        frame = fx.FakeFrame(sheet.width, sheet.height, bytes(sheet.data))
        reading = read_f3(frame, profile(4, (1888, 1104), version="1.20.6"), captured_at=T, font=font, seq=1)
        self.assertIs(reading.state, F3State.OPEN)
        self.assertEqual(reading.problems, ())
        self.assertEqual(reading.position.value, (-4.5, -60.0, 9.5))
        self.assertEqual((reading.yaw.value, reading.pitch.value), (1.2, 45.3))
        self.assertEqual(reading.dimension.value, "minecraft:overworld")
        self.assertEqual(reading.target_block.value, (-5, -61, 11))
        self.assertTrue(reading.target_type.ok)
        self.assertIsNone(reading.target_type.value)  # minecraft:grass_block : aucun type du moteur
        self.assertEqual((reading.client_version.value, reading.loader.value), ("1.20.6", "vanilla"))
        scan = scan_f3(frame, TemplateGlyphReader(font, 4, style=F3_STYLE), DEFAULT_GEOMETRY, T)
        self.assertEqual(scan.texts[("right", 13)], "snowy: false")
        self.assertEqual(scan.texts[("right", 12)], "minecraft:grass_block")
        self.assertNotIn(("left", 22), scan.texts)  # étiquettes qui recouvrent « Debug charts » : jamais lue tronquée
        self.assertFalse(any(side == "right" and slot < 4 for side, slot in scan.texts))  # sous la bulle de tutoriel
        self.assertEqual(scan.toasts, ((1888 - 640, 0, 1888, 128),))  # la bulle est reconnue : 160 x 32 px d'interface
        self.assertEqual(find_toasts(frame, 4), scan.toasts)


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
        narrow = fx.f3_frame(width=320, height=240, scale=1)  # lignes plus larges que la moitié
        fixed = F3Geometry(gap=0)  # coupure fixe à ``split`` : une ligne qui la franchit est coupée, illisible
        self.assertFalse(read(narrow, profile(1, (320, 240)), geometry=fixed).position.ok)
        self.assertTrue(read(narrow, profile(1, (320, 240)), geometry=F3Geometry(split=0.8, gap=0)).position.ok)
        # coupure dans le vide entre les amas (défaut) : la ligne large reste lisible tant qu'aucune autre ne la touche
        self.assertTrue(read(narrow, profile(1, (320, 240))).position.ok)
        with self.assertRaises(Uncertain):
            F3Geometry(split=0.1)
        for bad in (-1, 1.5, "6"):
            with self.assertRaises(Uncertain):
                F3Geometry(gap=bad)


if __name__ == "__main__":
    unittest.main()
