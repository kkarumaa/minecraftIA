"""Chemins rapides de l'observation : chaque accélération donne exactement le résultat du chemin d'origine.

- clés de couleur empaquetées (``screen_pixels.packed_rows``) contre ``color_mask`` canal par canal ;
- lecteur de glyphes : trame aux octets immuables (clés empaquetées) contre la même trame en ``bytearray`` (chemin
  canal par canal d'origine), sur des scènes aléatoires avec leurres ; empreinte ``signature`` ;
- barres de survie : ``_row`` vectorisé contre ``_icon`` position par position ;
- capture : conversion BGRX vers RVB contre l'ancienne copie par tranches d'octets.

Trames synthétiques uniquement ; rien n'est qualifié dans Minecraft ici."""

import ctypes as C
import random
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import screen_fixtures as fx
import vitals_fixtures as vf
from minecraftia import screen_vitals as sv
from minecraftia.screen_contracts import Rect
from minecraftia.screen_f3 import TOAST_HEIGHT, TOAST_MIN_RUN, TOAST_SLOTS, find_toasts
from minecraftia.screen_pixels import color_mask, pack_color, packed_rows
from minecraftia.screen_text import TemplateGlyphReader, TextStyle


class Pixels:
    """Trame minimale (``FrameLike``) ; ``mutable`` : octets en ``bytearray`` (chemin d'origine, jamais empaqueté)."""

    def __init__(self, array, mutable=False):
        self.height, self.width = array.shape[:2]
        data = np.ascontiguousarray(array, dtype=np.uint8).tobytes()
        self.rgb = bytearray(data) if mutable else data


class PackedRowsTests(unittest.TestCase):
    def test_keys_match_channel_masks_including_the_last_pixel(self):
        rng = np.random.default_rng(1)
        palette = np.array([(10, 20, 30), (221, 221, 221), (252, 84, 84), (0, 0, 0), (255, 255, 255)], np.uint8)
        array = palette[rng.integers(0, len(palette), size=(37, 53))]
        frame = Pixels(array)
        packed = packed_rows(frame)
        for top, bottom in ((5, 9), (0, 37), (30, 37), (36, 37), (0, 1)):
            for left, right in ((48, 53), (3, 9), (0, 53), (10, 53), (48, 53)):  # étroites, puis bande mémorisée
                keys = packed.region(left, top, right, bottom)
                for color in palette:
                    expected = color_mask(array[top:bottom, left:right], tuple(int(v) for v in color))
                    self.assertTrue(np.array_equal(keys == pack_color(color), expected), (top, bottom, left, color))

    def test_cache_by_identity_and_refusals(self):
        array = np.zeros((4, 4, 3), np.uint8)
        frame = Pixels(array)
        self.assertIs(packed_rows(frame), packed_rows(frame))
        self.assertIsNone(packed_rows(Pixels(array, mutable=True)))
        broken = Pixels(array)
        broken.rgb = broken.rgb[:-3]
        self.assertIsNone(packed_rows(broken))
        self.assertFalse(packed_rows(frame).region(0, 0, 4, 4).flags.writeable)


def scene(rng, width, height, scale, style, text):
    """Texte aux couleurs du style sur un fond bruité, avec leurres : pixels isolés et blocs mêlés des couleurs du
    texte, de l'ombre et des accents."""
    pixels = rng.integers(0, 64, size=(height, width, 3), dtype=np.uint8)
    font = fx.fictive_font()
    colors = [style.color, *style.accents] + ([style.shadow] if style.shadow else [])
    y = 2 * scale
    x = rng.integers(0, 6) * scale
    for char in text:
        glyph = font.glyphs.get(char)
        if glyph is None:
            continue
        tint = style.accents[rng.integers(len(style.accents))] if style.accents and rng.random() < 0.3 \
            else style.color
        for column, bits in enumerate(glyph.columns):
            for row in range(font.height):
                if bits >> row & 1:
                    if style.shadow is not None:
                        sy, sx = y + (row + 1) * scale, x + (column + 1) * scale
                        pixels[sy:sy + scale, sx:sx + scale] = style.shadow
                    pixels[y + row * scale:y + (row + 1) * scale, x + column * scale:x + (column + 1) * scale] = tint
        x += glyph.advance * scale
    for _ in range(int(rng.integers(0, 6))):  # leurres
        py, px = int(rng.integers(0, height)), int(rng.integers(0, width))
        pixels[py, px] = colors[int(rng.integers(len(colors)))]
    if rng.random() < 0.3:  # bloc mêlé : couleur du texte et accent dans une même cellule
        py, px = int(rng.integers(0, height // scale)) * scale, int(rng.integers(0, width // scale)) * scale
        pixels[py:py + scale, px:px + scale] = colors[0]
        pixels[py, px + scale - 1] = colors[-1]
    return pixels


class GlyphReaderEquivalenceTests(unittest.TestCase):
    STYLES = (
        TextStyle(color=fx.TEXT, shadow=fx.SHADOW),
        TextStyle(color=(221, 221, 221), shadow=None, accents=((252, 84, 84), (84, 252, 84))),
        TextStyle(color=fx.TEXT, shadow=fx.SHADOW, tolerance=3),  # chemin d'origine des deux côtés
    )

    def test_fast_and_original_paths_agree(self):
        rng = np.random.default_rng(7)
        texts = ("XYZ: 12.5 / 64", "Facing: north", "a  b", "", "0123456789", "-:./")
        font = fx.fictive_font()
        for trial in range(240):
            style = self.STYLES[trial % len(self.STYLES)]
            scale = (1, 2, 3)[trial % 3]
            reader = TemplateGlyphReader(font, scale, style=style, max_blank_run=2)
            width, height = 70 * scale + int(rng.integers(0, scale)), 14 * scale
            array = scene(rng, width, height, scale, style, texts[int(rng.integers(len(texts)))])
            fast, slow = Pixels(array), Pixels(array, mutable=True)
            for rect in (Rect(0, 2 * scale, width - width % scale, (font.height + 1) * scale),
                         Rect(scale, 2 * scale, width - 2 * scale, 10 * scale),
                         Rect(0, 0, width, height)):
                with self.subTest(trial=trial, rect=rect):
                    for method in ("read_text", "read_aligned"):
                        self.assertEqual(getattr(reader, method)(fast, rect, captured_at=1.0),
                                         getattr(reader, method)(slow, rect, captured_at=1.0))
                    a, b = reader.ink_columns(fast, rect), reader.ink_columns(slow, rect)
                    self.assertTrue(np.array_equal(a, b))
                    if style.shadow is not None:
                        end = int(rng.integers(1, rect.width // scale + 1))
                        self.assertEqual(
                            reader.read_over_artwork(fast, rect, captured_at=1.0, end_cell=end, max_chars=3),
                            reader.read_over_artwork(slow, rect, captured_at=1.0, end_cell=end, max_chars=3))

    def test_signature_ignores_other_colors_only(self):
        style = self.STYLES[1]
        reader = TemplateGlyphReader(fx.fictive_font(), 2, style=style, max_blank_run=2)
        rng = np.random.default_rng(3)
        array = scene(rng, 140, 28, 2, style, "Facing: north")
        other = array.copy()
        glyph = color_mask(array, style.color) | color_mask(array, style.accents[0]) | color_mask(array,
                                                                                                    style.accents[1])
        other[~glyph] = 255 - other[~glyph]  # fond changé, glyphes intacts (aucune couleur de glyphe créée ?)
        for color in (style.color, *style.accents):
            other[~glyph & color_mask(other, color)] = (1, 2, 3)
        rect = Rect(0, 4, 140, 18)
        self.assertEqual(reader.signature(Pixels(array), rect), reader.signature(Pixels(other), rect))
        self.assertEqual(reader.read_aligned(Pixels(array), rect, captured_at=1.0),
                         reader.read_aligned(Pixels(other), rect, captured_at=1.0))
        self.assertIsNone(reader.signature(Pixels(array, mutable=True), rect))
        self.assertIsNone(TemplateGlyphReader(fx.fictive_font(), 2, style=self.STYLES[2]).signature(Pixels(array),
                                                                                                      rect))
        moved = array.copy()
        moved[4:6, 0:2] = style.color
        self.assertNotEqual(reader.signature(Pixels(array), rect), reader.signature(Pixels(moved), rect))


def reference_toasts(array, scale):
    """``find_toasts`` d'origine : réduction ``all(axis=(0, 2))`` des rangées noires."""
    height, width = array.shape[:2]
    found = []
    for slot in range(TOAST_SLOTS):
        y = slot * TOAST_HEIGHT * scale
        if y + TOAST_HEIGHT * scale > height:
            break
        runs = []
        for row in (y, y + (TOAST_HEIGHT - 1) * scale):
            black = (array[row:row + scale] == 0).all(axis=(0, 2))
            runs.append(int(black.size - np.flatnonzero(~black)[-1] - 1) if not black.all() else black.size)
        run = min(runs)
        if run < TOAST_MIN_RUN * scale:
            continue
        inner = array[y + scale:y + 2 * scale, width - run + 2 * scale:width - 2 * scale]
        if inner.size and bool((inner != 0).any()):
            found.append((width - run, y, width, y + TOAST_HEIGHT * scale))
    return tuple(found)


class ToastTests(unittest.TestCase):
    def test_black_rows_match_the_original_reduction(self):
        rng = np.random.default_rng(11)
        seen = 0
        for trial in range(120):
            scale = 1 + trial % 3
            array = rng.integers(1, 256, size=(100 * scale, 120 * scale, 3), dtype=np.uint8)
            for slot in range(3):
                for row in (0, TOAST_HEIGHT - 1):
                    run = int(rng.integers(0, 121)) * scale
                    y = (slot * TOAST_HEIGHT + row) * scale
                    array[y:y + scale, 120 * scale - run:] = 0
                    if rng.random() < 0.3:  # un seul canal d'un seul pixel non nul coupe la série
                        array[y + int(rng.integers(scale)), int(rng.integers(120 * scale)), int(rng.integers(3))] = 1
            expected = reference_toasts(array, scale)
            seen += len(expected)
            self.assertEqual(find_toasts(Pixels(array), scale), expected)
        self.assertGreater(seen, 50)


class VitalsRowTests(unittest.TestCase):
    def test_vectorised_row_matches_icon_by_icon(self):
        sprites = vf.vitals_sprites()
        rng = random.Random(5)
        for scale in (2, 3):
            for kind in ("plain", "noise", "bright", "stripes"):
                frame = vf.vitals_frame(scale, kind=kind, health=rng.randint(1, 20), food=rng.randint(0, 20),
                                        armor=rng.randint(0, 20), air=rng.randint(1, 20))
                pixels = np.frombuffer(frame.rgb, np.uint8).reshape(frame.height, frame.width, 3)
                gui_w, gui_h = -(-frame.width // scale), -(-frame.height // scale)
                left = gui_w // 2 - sv.BAR_HALF_WIDTH
                xs = [left + sv.PITCH * i for i in range(sv.ICONS_PER_ROW)] + [-3, gui_w - 2]  # dont hors trame
                for gy in range(gui_h - sv.TOP_FROM_BOTTOM - 14, gui_h - sv.TOP_FROM_BOTTOM + 4):
                    for banks in ((sprites.hearts,), (sprites.food,), (sprites.armor, sprites.air), ()):
                        with self.subTest(scale=scale, kind=kind, gy=gy):
                            expected = [sv._icon(pixels, gx, gy, scale, banks, sv.OFFSETS, sv.COLOR_TOLERANCE)
                                        for gx in xs]
                            self.assertEqual(sv._row(pixels, scale, xs, gy, banks, sv.OFFSETS, sv.COLOR_TOLERANCE),
                                             expected)


class CaptureConversionTests(unittest.TestCase):
    def test_bgrx_conversion_matches_byte_slices(self):
        from runtime.win_capture import bgrx_to_rgb

        data = bytes(random.Random(2).randrange(256) for _ in range(4 * 997))
        buffer = C.create_string_buffer(data, len(data))
        rgb = bytearray(997 * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = data[2::4], data[1::4], data[0::4]
        converted = bgrx_to_rgb(C.addressof(buffer), 997)
        self.assertIs(type(converted), bytes)
        self.assertEqual(converted, bytes(rgb))


if __name__ == "__main__":
    unittest.main()
