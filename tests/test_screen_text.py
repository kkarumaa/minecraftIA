import struct
import sys
import tempfile
import unittest
import zipfile
import zlib
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from runtime.client_files import decode_png, read_png

import screen_fixtures as fx
from minecraftia.screen_contracts import Rect
from minecraftia.screen_observation import Quality, Source
from minecraftia.screen_reading import GlyphReader
from minecraftia.screen_text import (
    BLANK_ADVANCES,
    IDENTITY_ROWS,
    Glyph,
    GlyphFont,
    PixelSheet,
    TemplateGlyphReader,
    TextStyle,
    font_from_glyph_sheet,
)
from minecraftia.state import Uncertain

T = 100.0
STYLE = TextStyle(color=fx.TEXT, shadow=fx.SHADOW)
FONT = fx.fictive_font()


def draw_variable(canvas, x, y, text, font, scale, color=fx.TEXT, shadow=fx.SHADOW):
    """Dessine ``text`` avec les largeurs et avances propres à chaque glyphe de ``font``."""
    def one(px, py, glyph, tint):
        for column, bits in enumerate(glyph.columns):
            for row in range(font.height):
                if bits >> row & 1:
                    canvas.rect(px + column * scale, py + row * scale, scale, scale, tint)

    cursor = x
    for char in text:
        glyph = font.glyphs[char]
        if shadow is not None:
            one(cursor + scale, y + scale, glyph, shadow)
        one(cursor, y, glyph, color)
        cursor += glyph.advance * scale


def line_frame(text, scale=2, x=0, width=640, height=120, shadow=True, font=FONT, name="line"):
    canvas = fx.Canvas(width, height)
    y = 4 * scale
    if font is FONT:
        canvas.text(x * scale, y, text, scale, shadow=shadow)
    else:
        draw_variable(canvas, x * scale, y, text, font, scale, shadow=fx.SHADOW if shadow else None)
    rect = Rect(0, y, width, (font.height + 1) * scale)
    return canvas.freeze(), rect


def fixture_rect(fixture, key):
    rect = fixture.rects[key]
    return Rect(rect.x, rect.y, rect.width + fixture.scale, rect.height)


class GlyphModelTests(unittest.TestCase):
    def test_glyph_from_rows_encodes_columns_top_to_bottom(self):
        glyph = Glyph.from_rows([[1, 0], [0, 0], [1, 1]])
        self.assertEqual(glyph.columns, (0b101, 0b100))
        self.assertEqual(glyph.advance, 3)

    def test_invalid_glyphs_and_fonts_are_refused(self):
        for rows in ([], [[]], [[1, 0], [1]]):
            with self.assertRaises(Uncertain):
                Glyph.from_rows(rows)
        with self.assertRaises(Uncertain):
            Glyph((1, 2, 3), 2)  # avance plus étroite que la largeur
        with self.assertRaises(Uncertain):
            GlyphFont({"a": Glyph((1 << 8,), 2)}, 7)  # colonne plus haute que la cellule
        with self.assertRaises(Uncertain):
            GlyphFont({"ab": Glyph((1,), 2)}, 7)
        with self.assertRaises(Uncertain):
            GlyphFont({"a": Glyph((1,), 2)}, 17)

    def test_reader_satisfies_the_glyph_reader_protocol(self):
        reader: GlyphReader = TemplateGlyphReader(FONT, 2, style=STYLE)
        frame, rect = line_frame("Block: 1 2 3")
        self.assertEqual(reader.read_text(frame, rect, captured_at=T).value, "Block: 1 2 3")

    def test_invalid_reader_parameters(self):
        for scale in (0, 1.5, "2"):
            with self.assertRaises(Uncertain):
                TemplateGlyphReader(FONT, scale)
        with self.assertRaises(Uncertain):
            TextStyle(color=(300, 0, 0))
        with self.assertRaises(Uncertain):
            TextStyle(shadow_offset=0)


class FixtureReadingTests(unittest.TestCase):
    def test_every_f3_line_is_read_exactly_at_each_scale(self):
        for name, fixture in fx.f3_variants().items():
            if name in ("f3_ambiguous_glyph", "f3_partially_covered"):
                continue
            reader = TemplateGlyphReader(FONT, fixture.scale, style=STYLE)
            for key in fixture.rects:
                with self.subTest(fixture=name, line=key):
                    field = reader.read_text(fixture.frame, fixture_rect(fixture, key), captured_at=T)
                    self.assertTrue(field.ok, field.evidence)
                    self.assertEqual(field.value, fixture.truth[key])
                    self.assertIs(field.source, Source.SCREEN)
                    self.assertLess(field.confidence, 1.0)  # 1.0 est réservé au recoupement
                    self.assertEqual(field.captured_at, T)

    def test_negative_sign_is_read(self):
        fixture = fx.f3_variants()["f3_negative_sign"]
        reader = TemplateGlyphReader(FONT, fixture.scale, style=STYLE)
        self.assertEqual(reader.read_text(fixture.frame, fixture_rect(fixture, "xyz"), captured_at=T).value,
                         "XYZ: -12.500 / 64.00000 / -7.250")

    def test_altered_glyph_makes_the_whole_line_unreadable(self):
        fixture = fx.f3_variants()["f3_ambiguous_glyph"]
        reader = TemplateGlyphReader(FONT, fixture.scale, style=STYLE)
        field = reader.read_text(fixture.frame, fixture_rect(fixture, "xyz"), captured_at=T)
        self.assertIs(field.quality, Quality.UNREADABLE)
        self.assertIsNone(field.value)
        other = reader.read_text(fixture.frame, fixture_rect(fixture, "dimension"), captured_at=T)
        self.assertTrue(other.ok)  # les autres lignes restent lisibles

    def test_covered_line_is_unreadable_not_masked(self):
        fixture = fx.f3_variants()["f3_partially_covered"]
        reader = TemplateGlyphReader(FONT, fixture.scale, style=STYLE)
        field = reader.read_text(fixture.frame, fixture_rect(fixture, "xyz"), captured_at=T)
        self.assertIs(field.quality, Quality.UNREADABLE)

    def test_region_without_text_is_masked(self):
        fixture = fx.f3_variants()["f3_closed"]
        reader = TemplateGlyphReader(FONT, fixture.scale, style=STYLE)
        field = reader.read_text(fixture.frame, Rect(0, 4, 500, reader.line_height), captured_at=T)
        self.assertIs(field.quality, Quality.MASKED)

    def test_wrong_scale_is_unreadable(self):
        fixture = fx.f3_variants()["f3_nominal_s2"]
        for wrong in (1, 3):
            reader = TemplateGlyphReader(FONT, wrong, style=STYLE)
            field = reader.read_text(fixture.frame, fixture_rect(fixture, "xyz"), captured_at=T)
            self.assertFalse(field.ok)

    def test_invalid_frame_or_region_is_unreadable_and_never_raises(self):
        fixture = fx.f3_variants()["f3_nominal_s2"]
        reader = TemplateGlyphReader(FONT, 2, style=STYLE)
        too_far = Rect(fixture.frame.width - 10, 0, 100, reader.line_height)
        small = Rect(0, 0, 100, reader.line_height - 2)
        broken = replace(fixture.frame, rgb=fixture.frame.rgb[:-3])
        for frame, rect in ((fixture.frame, too_far), (fixture.frame, small),
                            (broken, fixture_rect(fixture, "xyz"))):
            self.assertIs(reader.read_text(frame, rect, captured_at=T).quality, Quality.UNREADABLE)

    def test_text_without_shadow_is_unreadable_for_a_shadowed_style(self):
        frame, rect = line_frame("12.5 / -7", shadow=False)
        reader = TemplateGlyphReader(FONT, 2, style=STYLE)
        self.assertIs(reader.read_text(frame, rect, captured_at=T).quality, Quality.UNREADABLE)
        flat = TemplateGlyphReader(FONT, 2, style=TextStyle(color=fx.TEXT, shadow=None))
        self.assertEqual(flat.read_text(frame, Rect(0, 8, 640, flat.line_height), captured_at=T).value, "12.5 / -7")

    def test_color_tolerance(self):
        canvas = fx.Canvas(300, 60)
        canvas.text(0, 8, "12.5", 2, color=(fx.TEXT[0] - 3, fx.TEXT[1], fx.TEXT[2] + 2))
        frame, rect = canvas.freeze(), Rect(0, 8, 300, 16)
        self.assertFalse(TemplateGlyphReader(FONT, 2, style=STYLE).read_text(frame, rect, captured_at=T).ok)
        tolerant = TemplateGlyphReader(FONT, 2, style=replace(STYLE, tolerance=4))
        self.assertEqual(tolerant.read_text(frame, rect, captured_at=T).value, "12.5")

    def test_accent_colors_form_glyphs_of_a_shadowless_text(self):
        red = (252, 84, 84)
        canvas = fx.Canvas(300, 60)
        canvas.text(0, 8, "snowy: ", 2, color=fx.TEXT, shadow=False)
        canvas.text(7 * fx.ADVANCE * 2, 8, "false", 2, color=red, shadow=False)
        frame, rect = canvas.freeze(), Rect(0, 8, 300, 14)
        plain = TemplateGlyphReader(FONT, 2, style=TextStyle(color=fx.TEXT, shadow=None))
        self.assertEqual(plain.read_text(frame, rect, captured_at=T).value, "snowy:")  # la couleur d'accent est ignorée
        accented = TemplateGlyphReader(FONT, 2, style=TextStyle(color=fx.TEXT, shadow=None, accents=(red,)))
        self.assertEqual(accented.read_text(frame, rect, captured_at=T).value, "snowy: false")
        self.assertEqual(accented.read_aligned(frame, rect, captured_at=T).value, "snowy: false")

    def test_accents_are_validated_and_forbidden_with_a_shadow(self):
        for bad in (((1, 2),), ((300, 0, 0),), [(1, 2, 3)], ("abc",)):
            with self.assertRaises(Uncertain):
                TextStyle(color=fx.TEXT, shadow=None, accents=bad)
        with self.assertRaises(Uncertain):
            TextStyle(color=fx.TEXT, shadow=fx.SHADOW, accents=((252, 84, 84),))
        self.assertEqual(TextStyle(color=fx.TEXT, shadow=None, accents=((1, 2, 3),)).accents, ((1, 2, 3),))

    def test_ink_columns_mark_text_colored_columns_without_validating_glyphs(self):
        frame, rect = line_frame("12.5", x=10)
        reader = TemplateGlyphReader(FONT, 2, style=STYLE)
        ink = reader.ink_columns(frame, Rect(0, rect.y, 640, reader.line_height))
        self.assertEqual(len(ink), 320)
        index = ink.nonzero()[0]
        self.assertTrue(10 <= index[0] < 13 and index[-1] < 10 + 4 * fx.ADVANCE)  # colonnes d'interface, pas de pixels
        self.assertFalse(ink[:10].any() or ink[40:].any())
        blank = fx.Canvas(100, 40).freeze()
        self.assertFalse(reader.ink_columns(blank, Rect(0, 0, 100, 16)).any())
        self.assertIsNone(reader.ink_columns(blank, Rect(90, 0, 100, 16)))  # hors de la trame
        self.assertIsNone(reader.ink_columns(replace(blank, rgb=blank.rgb[:-3]), Rect(0, 0, 100, 16)))
        self.assertIsNone(reader.ink_columns(blank, Rect(0, 0, 1, 16)))  # plus étroite qu'une colonne d'interface

    def test_word_gap_covers_the_blanks_around_a_space(self):
        # police fictive : espace de 6, vides de fin de glyphe jusqu'à 2 et de début jusqu'à 1
        self.assertEqual(TemplateGlyphReader(FONT, 1, style=STYLE).word_gap, 10)
        thin = GlyphFont({" ": Glyph((0, 0, 0), 4), "a": Glyph((3, 5), 3)}, 8)  # modèle vanilla : fin 1, début 0
        self.assertEqual(TemplateGlyphReader(thin, 1, style=STYLE).word_gap, 6)

    def test_alphabet_restricts_the_candidates(self):
        frame, rect = line_frame("12.5 / -7")
        reader = TemplateGlyphReader(FONT, 2, style=STYLE)
        digits = "0123456789 .-/"
        self.assertEqual(reader.read_text(frame, rect, captured_at=T, alphabet=digits).value, "12.5 / -7")
        self.assertIs(reader.read_text(frame, rect, captured_at=T, alphabet="0123").quality, Quality.UNREADABLE)
        restricted = TemplateGlyphReader(FONT, 2, style=STYLE, alphabet=digits)
        self.assertEqual(restricted.read_text(frame, rect, captured_at=T).value, "12.5 / -7")

    def test_blank_runs_are_refused_unless_allowed(self):
        frame, rect = line_frame("ab  cd")
        strict = TemplateGlyphReader(FONT, 2, style=STYLE)
        self.assertIs(strict.read_text(frame, rect, captured_at=T).quality, Quality.UNREADABLE)
        lax = TemplateGlyphReader(FONT, 2, style=STYLE, max_blank_run=2)
        self.assertEqual(lax.read_text(frame, rect, captured_at=T).value, "ab  cd")

    def test_aligned_reading_finds_the_origin_of_right_aligned_text(self):
        reader = TemplateGlyphReader(FONT, 2, style=STYLE)
        for x in (3, 50, 131):
            frame, rect = line_frame("Block: 1 2 3", x=x)
            self.assertEqual(reader.read_aligned(frame, rect, captured_at=T).value, "Block: 1 2 3")

    def test_reading_is_deterministic_and_does_not_modify_the_frame(self):
        fixture = fx.f3_variants()["f3_nominal_s2"]
        reader = TemplateGlyphReader(FONT, 2, style=STYLE)
        before = fixture.frame.rgb
        first = reader.read_text(fixture.frame, fixture_rect(fixture, "xyz"), captured_at=T)
        second = reader.read_text(fixture.frame, fixture_rect(fixture, "xyz"), captured_at=T)
        self.assertEqual(first, second)
        self.assertEqual(before, fixture.frame.rgb)


class OverArtworkTests(unittest.TestCase):
    """Texte à ombre dessiné sur une illustration (quantité d'une pile) : ``read_over_artwork``, fond de 18 colonnes."""

    SCALE, COLUMNS, ROWS = 2, 18, 8
    ICON = (34, 46, 40)  # fond de la trame fictive ; les texels clairs de l'icône ont la couleur du texte

    def reader(self, scale=None, style=STYLE):
        return TemplateGlyphReader(FONT, scale or self.SCALE, style=style, alphabet="0123456789")

    def frame(self, label=None, paints=(), scale=None):
        scale = scale or self.SCALE
        canvas = fx.Canvas(self.COLUMNS * scale, self.ROWS * scale)
        if label is not None:
            canvas.text(17 * scale - fx.text_width(label, scale), 0, label, scale)
        for column, row, color in paints:
            canvas.rect(column * scale, row * scale, scale, scale, color)
        return canvas.freeze(), Rect(0, 0, self.COLUMNS * scale, self.ROWS * scale)

    def read(self, frame, rect, scale=None, reader=None, **options):
        return (reader or self.reader(scale)).read_over_artwork(frame, rect, captured_at=T, end_cell=self.COLUMNS,
                                                                max_chars=3, **options)

    @staticmethod
    def ink(char):
        return {(i // fx.GLYPH_W, i % fx.GLYPH_W) for i, on in enumerate(fx.FONT[char]) if on}

    def diagonal_hole(self):
        """(chiffre, ligne, colonne) : cellule vide du glyphe, hors de son ombre, dont la diagonale basse est de
        l'encre (son ombre serait sous le glyphe) : le cas d'un texel clair collé au glyphe."""
        for char in "23456789":
            ink = self.ink(char)
            for row in range(fx.GLYPH_H - 1):
                for column in range(fx.GLYPH_W - 1):
                    cell = (row, column)
                    if cell not in ink and (row - 1, column - 1) not in ink and (row + 1, column + 1) in ink:
                        return char, row, column
        self.fail("police fictive : aucune cellule vide adossée à de l'encre")

    def test_clean_quantities_are_read_at_each_scale(self):
        for scale in (1, 2, 3, 4):
            for label in ("2", "16", "64", "128"):
                with self.subTest(scale=scale, label=label):
                    frame, rect = self.frame(label, scale=scale)
                    field = self.read(frame, rect, scale)
                    self.assertEqual((field.value, field.source), (label, Source.SCREEN))

    def test_light_icon_texels_near_the_digits_are_the_icon_not_text(self):
        char, row, column = self.diagonal_hole()
        start = 18 - fx.ADVANCE * 2
        cases = {
            "far left of the text": [(3, 0, fx.TEXT), (4, 0, fx.TEXT)],
            "column just before the text": [(start - 1, 0, fx.TEXT), (start - 1, 1, fx.TEXT)],
            "on the glyph box, shadow hidden under the ink": [(start + column, row, fx.TEXT)],
            "wide light area of the icon": [(c, r, fx.TEXT) for c in range(0, start - 1) for r in range(3, 7)],
        }
        for name, paints in cases.items():
            with self.subTest(name):
                frame, rect = self.frame(char + char, paints)
                self.assertEqual(self.read(frame, rect).value, char + char)

    def test_a_stack_without_digit_is_masked_whatever_the_light_texels(self):
        scale = self.SCALE
        for paints in ([], [(5, 2, fx.TEXT)], [(c, 3, fx.TEXT) for c in range(3, 15)]):
            frame, rect = self.frame(None, paints)
            self.assertIs(self.read(frame, rect).quality, Quality.MASKED)
        # texels clairs d'un rendu 3D : pixels isolés à l'intérieur de cellules non uniformes
        canvas = fx.Canvas(self.COLUMNS * scale, self.ROWS * scale)
        for x, y in ((9, 1), (10, 1), (13, 6), (14, 9)):
            canvas.rect(x, y, 1, 1, fx.TEXT)
        field = self.read(canvas.freeze(), Rect(0, 0, self.COLUMNS * scale, self.ROWS * scale))
        self.assertIs(field.quality, Quality.MASKED)

    def test_glyph_drawn_without_its_shadow_is_not_proven_text(self):
        frame, rect = self.frame("16", [(0, 0, fx.BACKGROUND)])
        shadowless = fx.Canvas(18 * 2, 8 * 2)
        shadowless.text(17 * 2 - fx.text_width("16", 2), 0, "16", 2, shadow=False)
        self.assertIs(self.read(shadowless.freeze(), rect).quality, Quality.MASKED)
        self.assertEqual(self.read(frame, rect).value, "16")

    def test_partial_or_covered_glyph_is_unreadable_never_a_shorter_number(self):
        start = 18 - fx.ADVANCE * 2
        for first in "23456789":
            ink = self.ink(first)
            # encre de la première colonne dont l'ombre (colonne suivante) reste visible
            if any(column == 0 and (row + 1, 1) not in ink for row, column in ink):
                break
        else:
            self.fail("police fictive : pas de glyphe à encre prouvée en première colonne")
        frame, rect = self.frame(first + "4")
        canvas = fx.Canvas(18 * 2, 8 * 2)
        canvas.pixels = bytearray(frame.rgb)
        canvas.rect((start + 2) * 2, 0, 4 * 2, 8 * 2, fx.TOOLTIP)  # masque la droite du premier chiffre
        self.assertIs(self.read(canvas.freeze(), rect).quality, Quality.UNREADABLE)

    def test_altered_glyph_or_unknown_ink_is_unreadable(self):
        frame, rect = self.frame("16")
        canvas = fx.Canvas(18 * 2, 8 * 2)
        canvas.pixels = bytearray(frame.rgb)
        row, column = sorted(self.ink("6"))[0]
        canvas.rect((12 + column) * 2, row * 2, 2, 2, self.ICON)
        self.assertIs(self.read(canvas.freeze(), rect).quality, Quality.UNREADABLE)

    def test_text_must_end_on_the_anchor_column(self):
        frame, rect = self.frame("16")
        reader = self.reader()
        for end in (17, 19):
            field = reader.read_over_artwork(frame, rect, captured_at=T, end_cell=end, max_chars=3)
            self.assertFalse(field.ok)
        # un chiffre manquant à gauche (hors de la zone du texte) : la lecture reste ancrée sur le dernier glyphe
        self.assertEqual(self.read(*self.frame("6")).value, "6")

    def test_style_without_shadow_and_invalid_arguments_are_refused(self):
        frame, rect = self.frame("16")
        flat = self.reader(style=TextStyle(color=fx.TEXT, shadow=None))
        self.assertIs(self.read(frame, rect, reader=flat).quality, Quality.UNREADABLE)
        reader = self.reader()
        for options in ({"end_cell": 0, "max_chars": 3}, {"end_cell": 18, "max_chars": 0},
                        {"end_cell": 18.0, "max_chars": 3}, {"end_cell": 40, "max_chars": 3}):
            self.assertIs(reader.read_over_artwork(frame, rect, captured_at=T, **options).quality, Quality.UNREADABLE)
        too_far = Rect(frame.width - 10, 0, 100, 16)
        self.assertIs(self.read(frame, too_far).quality, Quality.UNREADABLE)
        self.assertIs(self.read(replace(frame, rgb=frame.rgb[:-3]), rect).quality, Quality.UNREADABLE)

    def test_two_readings_of_the_same_cells_are_ambiguous(self):
        glyph = Glyph.from_rows([[1, 1], [1, 1]], 3)
        font = GlyphFont({"a": glyph, "b": glyph}, 2)
        reader = TemplateGlyphReader(font, 1, style=STYLE)
        canvas = fx.Canvas(6, 3)
        for x, y, color in ((5, 1, fx.SHADOW), (4, 2, fx.SHADOW), (5, 2, fx.SHADOW),
                            (3, 0, fx.TEXT), (4, 0, fx.TEXT), (3, 1, fx.TEXT), (4, 1, fx.TEXT)):
            canvas.rect(x, y, 1, 1, color)
        field = reader.read_over_artwork(canvas.freeze(), Rect(0, 0, 6, 3), captured_at=T, end_cell=6, max_chars=2)
        self.assertFalse(field.ok)
        self.assertIn("ambiguë", field.evidence)

    def test_strict_readers_still_refuse_light_pixels_without_shadow(self):
        frame, rect = self.frame("16", [(3, 0, fx.TEXT)])
        strict = self.reader()
        self.assertIs(strict.read_aligned(frame, rect, captured_at=T, alphabet="0123456789").quality,
                      Quality.UNREADABLE)
        self.assertEqual(self.read(frame, rect).value, "16")


class VariableWidthTests(unittest.TestCase):
    def setUp(self):
        self.font = GlyphFont({
            "I": Glyph((0b1111111,), 2),
            "H": Glyph((0b1111111, 0b0001000, 0b1111111), 4),
            "a": Glyph((0b1111111, 0, 0b1111111), 4),  # même colonnes que « I » + vide + « I »
            ".": Glyph((0b1000000,), 2),
            " ": Glyph((), 4),
        }, 7)

    def read(self, text, alphabet=None):
        frame, rect = line_frame(text, font=self.font)
        reader = TemplateGlyphReader(self.font, 2, style=STYLE, alphabet=alphabet)
        return reader.read_text(frame, Rect(rect.x, rect.y, rect.width, reader.line_height), captured_at=T)

    def test_narrow_and_wide_glyphs_decode(self):
        self.assertEqual(self.read("HI.H").value, "HI.H")
        self.assertEqual(self.read("I H").value, "I H")

    def test_glyph_prefix_is_not_confused_with_a_wider_glyph(self):
        self.assertEqual(self.read("H").value, "H")  # « I » n'est pas un préfixe de « H »

    def test_two_decodings_are_ambiguous_and_the_alphabet_resolves_it(self):
        ambiguous = self.read("II")  # « II » et « a » donnent les mêmes pixels
        self.assertIs(ambiguous.quality, Quality.UNREADABLE)
        self.assertEqual(self.read("II", alphabet="IH. ").value, "II")
        self.assertEqual(self.read("a", alphabet="aH. ").value, "a")

    def test_identical_glyphs_in_the_font_are_ambiguous(self):
        twin = GlyphFont({"l": Glyph((0b1111111,), 2), "|": Glyph((0b1111111,), 2)}, 7)
        frame, rect = line_frame("l", font=twin)
        reader = TemplateGlyphReader(twin, 2, style=STYLE)
        self.assertIs(reader.read_text(frame, rect, captured_at=T).quality, Quality.UNREADABLE)
        self.assertEqual(reader.read_text(frame, rect, captured_at=T, alphabet="l").value, "l")


class GlyphSheetTests(unittest.TestCase):
    CELL = 8

    def sheet(self, chars=None, channels=4, blank_background=True):
        """Feuille 128x128 : la cellule de chaque caractère porte son motif fictif (point de code = ligne*16+col)."""
        chars = chars or [c for c in fx.FONT if c != " "]
        data = bytearray(128 * 128 * channels)
        for char in chars:
            code = ord(char)
            row, col = divmod(code, 16)
            for index, on in enumerate(fx.FONT[char]):
                if on:
                    px, py = col * 8 + index % fx.GLYPH_W, row * 8 + index // fx.GLYPH_W
                    offset = (py * 128 + px) * channels
                    data[offset:offset + channels] = bytes([255] * channels)
        return PixelSheet(128, 128, channels, bytes(data))

    def expected_columns(self, char):
        pattern = fx.FONT[char]
        cols = [sum(1 << r for r in range(fx.GLYPH_H) if pattern[r * fx.GLYPH_W + c]) for c in range(fx.GLYPH_W)]
        while cols and cols[-1] == 0:
            cols.pop()
        return tuple(cols)

    def test_glyphs_are_cut_with_trimmed_width_and_client_advance(self):
        font = font_from_glyph_sheet(self.sheet())
        self.assertEqual(font.height, 8)
        for char in ("a", "X", "0", "-", "/"):
            glyph = font.glyphs[char]
            self.assertEqual(glyph.columns, self.expected_columns(char), char)
            self.assertEqual(glyph.advance, len(self.expected_columns(char)) + 1)
        self.assertEqual(font.glyphs[" "], Glyph((), BLANK_ADVANCES[" "]))

    def test_other_channel_layouts_give_the_same_font(self):
        reference = font_from_glyph_sheet(self.sheet(channels=4)).glyphs
        for channels in (1, 3):
            self.assertEqual(dict(font_from_glyph_sheet(self.sheet(channels=channels)).glyphs), dict(reference))

    def test_blank_cells_are_omitted_and_the_alphabet_limits_the_font(self):
        font = font_from_glyph_sheet(self.sheet(chars=["a", "b"]))
        self.assertEqual(set(font.glyphs), {"a", "b", " "})
        small = font_from_glyph_sheet(self.sheet(), alphabet="ab ")
        self.assertEqual(set(small.glyphs), {"a", "b", " "})

    def test_custom_cell_layout(self):
        rows = list(IDENTITY_ROWS)
        rows[6] = rows[6].replace("a", "~")  # la cellule de « a » porte « ~ » dans cette disposition
        font = font_from_glyph_sheet(self.sheet(), rows=rows)
        self.assertEqual(font.glyphs["~"].columns, self.expected_columns("a"))
        self.assertNotIn("a", font.glyphs)

    def test_unsupported_sheets_are_refused(self):
        with self.assertRaises(Uncertain):
            font_from_glyph_sheet(PixelSheet(256, 256, 4, bytes(256 * 256 * 4)))  # cellules de 16
        with self.assertRaises(Uncertain):
            font_from_glyph_sheet(PixelSheet(128, 128, 4, bytes(128 * 128 * 4)), alphabet="a", advances={})  # vide
        with self.assertRaises(Uncertain):
            font_from_glyph_sheet(self.sheet(), rows=("abc",) * 16)
        with self.assertRaises(Uncertain):
            PixelSheet(2, 2, 2, bytes(8))
        with self.assertRaises(Uncertain):
            PixelSheet(2, 2, 4, bytes(3))

    def test_a_font_cut_from_a_sheet_reads_text_drawn_with_it(self):
        font = font_from_glyph_sheet(self.sheet())
        for scale in (1, 2, 3):
            frame, rect = line_frame("Block: 12 64 -8", scale=scale, font=font)
            reader = TemplateGlyphReader(font, scale, style=STYLE)
            field = reader.read_aligned(frame, Rect(rect.x, rect.y, rect.width, reader.line_height), captured_at=T)
            self.assertEqual(field.value, "Block: 12 64 -8", (scale, field.evidence))


def png(width, height, color, rows, filters=None, extra=(), bad_crc=False, interlace=0, depth=8):
    """PNG minimal : ``rows`` = lignes d'octets déjà au format du type de couleur ; ``filters`` : un type par ligne."""
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color]
    filters = filters or [0] * height
    out, previous = bytearray(), bytes(max(width * channels, len(rows[0])))
    for row, kind in zip(rows, filters, strict=True):
        line = bytearray()
        for i, value in enumerate(row):
            left = row[i - channels] if i >= channels else 0
            up = previous[i]
            up_left = previous[i - channels] if i >= channels else 0
            if kind == 0:
                predictor = 0
            elif kind == 1:
                predictor = left
            elif kind == 2:
                predictor = up
            elif kind == 3:
                predictor = (left + up) // 2
            else:
                estimate = left + up - up_left
                dl, du, dul = abs(estimate - left), abs(estimate - up), abs(estimate - up_left)
                predictor = left if dl <= du and dl <= dul else up if du <= dul else up_left
            line.append((value - predictor) & 255)
        out += bytes([kind]) + line
        previous = bytes(row)

    def chunk(kind, body):
        crc = zlib.crc32(kind + body) ^ (1 if bad_crc and kind == b"IDAT" else 0)
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)

    header = struct.pack(">IIBBBBB", width, height, depth, color, 0, 0, interlace)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + b"".join(chunk(k, b) for k, b in extra)
            + chunk(b"IDAT", zlib.compress(bytes(out))) + chunk(b"IEND", b""))


class PngTests(unittest.TestCase):
    ROWS_RGBA = [bytes((10 * r + 3 * c) % 256 for c in range(12)) for r in range(5)]  # 3 pixels RVBA x 5 lignes

    def test_all_filter_types_round_trip(self):
        width = 3
        for kind in range(5):
            data = png(width, 5, 6, self.ROWS_RGBA, filters=[kind] * 5)
            sheet = decode_png(data)
            self.assertEqual((sheet.width, sheet.height, sheet.channels), (3, 5, 4), kind)
            self.assertEqual(sheet.data, b"".join(self.ROWS_RGBA), kind)

    def test_mixed_filters_per_row(self):
        data = png(3, 5, 6, self.ROWS_RGBA, filters=[0, 1, 2, 3, 4])
        self.assertEqual(decode_png(data).data, b"".join(self.ROWS_RGBA))

    def test_color_types(self):
        gray = decode_png(png(2, 2, 0, [bytes([1, 2]), bytes([3, 4])]))
        self.assertEqual((gray.channels, gray.data), (1, bytes([1, 2, 3, 4])))
        rgb = decode_png(png(1, 2, 2, [bytes([1, 2, 3]), bytes([4, 5, 6])]))
        self.assertEqual((rgb.channels, rgb.data), (3, bytes(range(1, 7))))
        gray_alpha = decode_png(png(1, 2, 4, [bytes([9, 255]), bytes([8, 0])]))
        self.assertEqual((gray_alpha.channels, gray_alpha.data), (4, bytes([9, 9, 9, 255, 8, 8, 8, 0])))
        palette = [(b"PLTE", bytes([1, 2, 3, 4, 5, 6])), (b"tRNS", bytes([128]))]
        indexed = decode_png(png(2, 1, 3, [bytes([0, 1])], extra=palette))
        self.assertEqual((indexed.channels, indexed.data), (4, bytes([1, 2, 3, 128, 4, 5, 6, 255])))
        opaque = decode_png(png(2, 1, 3, [bytes([1, 0])], extra=palette[:1]))
        self.assertEqual((opaque.channels, opaque.data), (3, bytes([4, 5, 6, 1, 2, 3])))
        # tRNS 00 0a : Pillow 13 n'en garde que « entrée 0 transparente » ; l'alpha 10 de l'entrée 1 doit rester.
        newline_alpha = [(b"PLTE", bytes([1, 2, 3, 4, 5, 6])), (b"tRNS", bytes([0, 10]))]
        faded = decode_png(png(2, 1, 3, [bytes([0, 1])], extra=newline_alpha))
        self.assertEqual(faded.data, bytes([1, 2, 3, 0, 4, 5, 6, 10]))

    @staticmethod
    def pack(values, depth):
        """Une ligne de valeurs -> octets de ``depth`` bits, bourrage de fin de ligne à zéro."""
        bits = "".join(format(v, f"0{depth}b") for v in values)
        bits += "0" * (-len(bits) % 8)
        return bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))

    def test_low_bit_depths_gray_and_palette(self):
        for depth in (1, 2, 4):
            top = (1 << depth) - 1
            rows = [[(r + c) % (top + 1) for c in range(11)] for r in range(3)]  # 11 : bourrage de ligne
            packed = [self.pack(row, depth) for row in rows]
            gray = decode_png(png(11, 3, 0, packed, depth=depth))
            self.assertEqual((gray.width, gray.height, gray.channels), (11, 3, 1), depth)
            self.assertEqual(list(gray.data), [v * 255 // top for row in rows for v in row], depth)
            palette = [(b"PLTE", bytes(v for i in range(top + 1) for v in (i, 2 * i, 3 * i))),
                       (b"tRNS", bytes([0]))]
            indexed = decode_png(png(11, 3, 3, packed, extra=palette, depth=depth))
            expected = b"".join(bytes((v, 2 * v, 3 * v, 0 if v == 0 else 255)) for row in rows for v in row)
            self.assertEqual((indexed.channels, indexed.data), (4, expected), depth)
            opaque = decode_png(png(11, 3, 3, packed, extra=palette[:1], depth=depth))
            self.assertEqual(opaque.channels, 3)

    def test_low_bit_filters_use_byte_neighbours(self):
        rows = [self.pack([(r + c) % 2 for c in range(20)], 1) for r in range(4)]
        sheet = decode_png(png(20, 4, 0, rows, filters=[0, 1, 2, 4], depth=1))
        self.assertEqual(list(sheet.data), [((r + c) % 2) * 255 for r in range(4) for c in range(20)])

    def test_ascii_sheet_like_vanilla_one_bit_two_entry_palette(self):
        rows = [self.pack([1 if (r % 8) in (1, 3, 5) and (c % 8) in (0, 1, 3) else 0 for c in range(128)], 1)
                for r in range(128)]
        extra = [(b"PLTE", bytes([255] * 6)), (b"tRNS", bytes([0]))]
        sheet = decode_png(png(128, 128, 3, rows, extra=extra, depth=1))
        self.assertEqual((sheet.width, sheet.height, sheet.channels), (128, 128, 4))
        self.assertEqual(int(sheet.ink().sum()), 16 * 16 * 9)
        self.assertIsInstance(font_from_glyph_sheet(sheet), GlyphFont)

    def test_low_bit_refusals(self):
        packed = [self.pack([1, 0, 1], 1)]
        cases = {
            "indice hors palette": png(3, 1, 3, [self.pack([0, 1, 1], 1)], extra=[(b"PLTE", bytes([1, 2, 3]))],
                                       depth=1),
            "rvb 4 bits": png(3, 1, 2, [bytes(9)], depth=4),
            "profondeur 3": png(3, 1, 0, packed, depth=3),
        }
        for name, data in cases.items():
            with self.subTest(name), self.assertRaises(Uncertain):
                decode_png(data)

    def test_gains_of_the_pillow_decoder(self):
        """Formats refusés par l'ancien décodeur maison, acceptés depuis Pillow (mêmes conventions de sortie)."""
        gray16 = decode_png(png(3, 1, 0, [bytes([0x12, 0x34, 0xAB, 0xCD, 0xFF, 0xFF])], depth=16))
        self.assertEqual((gray16.channels, gray16.data), (1, bytes([0x12, 0xAB, 0xFF])))
        rgba16 = decode_png(png(1, 1, 6, [bytes(range(1, 9))], depth=16))
        self.assertEqual((rgba16.channels, rgba16.data), (4, bytes([1, 3, 5, 7])))
        gray_trns = decode_png(png(3, 1, 0, [self.pack([1, 0, 1], 1)], extra=[(b"tRNS", bytes([0, 0]))], depth=1))
        # tRNS d'un gris ignorée, comme en 8 bits.
        self.assertEqual((gray_trns.channels, gray_trns.data), (1, bytes([255, 0, 255])))
        # Entrelacement Adam7 sur 2 x 1 : le pixel (0, 0) vient de la passe 1, le pixel (1, 0) de la passe 6.
        first, second = bytes([1, 2, 3, 4]), bytes([5, 6, 7, 8])
        interlaced = decode_png(png(2, 1, 6, [first, second], filters=[0, 0], interlace=1))
        self.assertEqual((interlaced.width, interlaced.channels, interlaced.data), (2, 4, first + second))

    def test_invalid_files_are_refused_not_repaired(self):
        good = png(3, 5, 6, self.ROWS_RGBA)
        raw = b"".join(b"\x00" + row for row in self.ROWS_RGBA)
        idat = zlib.compress(raw)[:-6]  # flux zlib inachevé, sommes de contrôle des blocs exactes
        truncated_stream = (good[:33] + struct.pack(">I", len(idat)) + b"IDAT" + idat
                            + struct.pack(">I", zlib.crc32(b"IDAT" + idat)) + good[-12:])
        cases = {
            "signature": b"nope" + good[4:],
            "tronqué": good[:-10],
            "somme": png(3, 5, 6, self.ROWS_RGBA, bad_crc=True),
            "sans IEND": good[:good.rindex(b"IEND") - 4],
            "flux compressé tronqué": truncated_stream,
            "filtre inconnu": png(3, 5, 6, self.ROWS_RGBA, filters=[0, 0, 9, 0, 0]),
            "palette absente": png(2, 1, 3, [bytes([0, 1])]),
            "indice": png(2, 1, 3, [bytes([0, 5])], extra=[(b"PLTE", bytes([1, 2, 3]))]),
            "vide": b"",
        }
        for name, data in cases.items():
            with self.subTest(name), self.assertRaises(Uncertain):
                decode_png(data)

    def test_read_png_from_file_and_archive_is_read_only(self):
        data = png(3, 5, 6, self.ROWS_RGBA)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ascii.png"
            path.write_bytes(data)
            stamp = path.stat().st_mtime_ns
            self.assertEqual(read_png(path).data, b"".join(self.ROWS_RGBA))
            self.assertEqual(path.stat().st_mtime_ns, stamp)
            archive = Path(folder) / "client.jar"
            with zipfile.ZipFile(archive, "w") as handle:
                handle.writestr("assets/minecraft/textures/font/ascii.png", data)
            self.assertEqual(read_png(archive, "assets/minecraft/textures/font/ascii.png").width, 3)
            for missing in ((Path(folder) / "absent.png", None), (archive, "absent.png"),
                            (Path(folder) / "ascii.png", "x"), (folder, None)):
                with self.assertRaises(Uncertain):
                    read_png(*missing)


class PerformanceTests(unittest.TestCase):
    def test_one_full_hd_frame_is_read_well_within_budget(self):
        import time

        fixture = fx.f3_variants()["f3_nominal_s3_1080p"]
        reader = TemplateGlyphReader(FONT, 3, style=STYLE)
        started = time.perf_counter()
        for key in fixture.rects:
            self.assertTrue(reader.read_text(fixture.frame, fixture_rect(fixture, key), captured_at=T).ok)
        self.assertLess(time.perf_counter() - started, 0.3)


if __name__ == "__main__":
    unittest.main()
