"""Lecture réduite de F3 (lot N1 du déplacement) : bande étalonnée, recoupements conservés, échec fermé."""

import statistics
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from runtime.screen_tracker import ScreenTracker

import screen_fixtures as fx
from minecraftia.screen_contracts import CapturedFrame, CursorState
from minecraftia.screen_f3 import DEFAULT_GEOMETRY, read_f3, scan_f3
from minecraftia.screen_observation import NOT_READ, Field, Quality, Source
from minecraftia.screen_profile import ClientProfile
from minecraftia.screen_reader import ReaderConfig
from minecraftia.screen_text import TemplateGlyphReader, TextStyle
from minecraftia.screen_track import TrackLayout, read_track, track_layout
from minecraftia.state import Uncertain

T = 100.0
FONT = fx.fictive_font()
STYLE = TextStyle(color=fx.TEXT, shadow=fx.SHADOW)
LEFT = ["FictiveCraft 0.0 (fictive/none)", None, "XYZ: 12.345 / 64.00000 / -7.250", "Block: 12 64 -8",
        "Facing: north (180.0 / 12.5)", "Dimension: minecraft:overworld"]
RIGHT = [None, None, "Display: 1280x720", None, "Targeted Block: 12, 65, -10", "minecraft:chest", "facing: east"]


def profile(scale=2, size=(1280, 720)):
    def config(value):
        return Field.valid(value, Source.CONFIG, 0.9, None, "test")
    return ClientProfile(resolution=size, version=config("0.0"),
                         gui_scale=Field.valid(scale, Source.DERIVED, 1.0, None, "test"),
                         key_codes=config((("key.forward", 0x11),)), reduced_debug_info=NOT_READ)


def frame(left=LEFT, right=RIGHT, scale=2, width=1280, height=720, shift=0):
    canvas = fx.Canvas(width, height)
    pitch, top = 9 * scale, 2 * scale
    for column, lines in (("left", left), ("right", right)):
        for slot, text in enumerate(lines):
            if text is None:
                continue
            y = top + (slot + shift) * pitch
            x = 2 * scale if column == "left" else width - 2 * scale - len(text) * fx.ADVANCE * scale
            canvas.text(x, y, text, scale)
    return canvas.freeze()


def band(full, layout):
    top, height = layout.band
    row = full.width * 3
    return fx.FakeFrame(full.width, height, full.rgb[top * row:(top + height) * row])


def calibrate(full, scale=2):
    reader = TemplateGlyphReader(FONT, scale, style=STYLE)
    texts = scan_f3(full, reader, DEFAULT_GEOMETRY, T).texts
    return track_layout(texts, (full.width, full.height), scale)


def track(strip, layout, prof=None, **options):
    prof = prof or profile(layout.scale, layout.size)
    return read_track(strip, layout, prof, captured_at=T, font=FONT, style=STYLE, seq=3, **options)


class LayoutTests(unittest.TestCase):
    def test_band_covers_position_and_target_rows_only(self):
        layout = calibrate(frame())
        self.assertEqual((layout.first_slot, layout.last_slot, layout.target_slot), (2, 5, 4))
        top, height = layout.band
        self.assertEqual(top, (2 + 2 * 9 - 1) * 2)
        self.assertEqual(height, (4 * 9 + 1) * 2)
        self.assertLess(height, 720 / 4)

    def test_without_target_line_the_band_tracks_position_only(self):
        layout = calibrate(frame(right=RIGHT[:3]))
        self.assertIsNone(layout.target_slot)
        self.assertEqual((layout.first_slot, layout.last_slot), (2, 4))

    def test_missing_or_duplicated_position_line_refuses_calibration(self):
        for left in ([LEFT[0], None, LEFT[2], None, LEFT[4]],  # Block absent
                     [LEFT[0], LEFT[2], LEFT[2], LEFT[3], LEFT[4]],  # XYZ en double
                     [LEFT[0]]):  # reducedDebugInfo : aucune ligne de position
            with self.subTest(left=left), self.assertRaises(Uncertain):
                calibrate(frame(left=left))

    def test_invalid_layout_is_refused(self):
        with self.assertRaises(Uncertain):
            TrackLayout((1280, 720), 2, 5, 3, None)
        with self.assertRaises(Uncertain):
            TrackLayout((1280, 720), 2, 0, 60, None)  # bande au-delà du bas de la fenêtre


class ReadingTests(unittest.TestCase):
    def test_band_gives_the_same_validated_fields_as_the_full_read(self):
        full = frame()
        layout = calibrate(full)
        reading = track(band(full, layout), layout)
        whole = read_f3(full, profile(), captured_at=T, font=FONT, style=STYLE)
        self.assertTrue(reading.usable)
        self.assertEqual(reading.problems, ())
        for name in ("position", "yaw", "pitch", "target_block", "target_type"):
            self.assertEqual(getattr(reading, name).value, getattr(whole, name).value, name)
            self.assertEqual(getattr(reading, name).quality, Quality.OK, name)
        self.assertEqual(reading.target_id.value, "minecraft:chest")
        self.assertEqual(reading.captured_at, T)
        self.assertEqual(reading.seq, 3)

    def test_raw_identifier_of_an_ordinary_block_is_kept(self):
        right = RIGHT[:5] + ["minecraft:stone_slab"]
        full = frame(right=right)
        layout = calibrate(full)
        reading = track(band(full, layout), layout)
        self.assertEqual(reading.target_id.value, "minecraft:stone_slab")
        self.assertIsNone(reading.target_type.value)  # type du moteur : aucune station
        self.assertTrue(reading.target_type.ok)

    def test_lines_moved_out_of_the_band_make_the_reading_unusable(self):
        layout = calibrate(frame())
        moved = frame(shift=6)
        reading = track(band(moved, layout), layout)
        self.assertFalse(reading.usable)
        self.assertIn("layout_changed", [p.code for p in reading.problems])
        self.assertFalse(reading.target_block.ok)

    def test_absent_target_line_never_means_nothing_is_targeted(self):
        full = frame()
        layout = calibrate(full)
        without = frame(right=RIGHT[:3])
        reading = track(band(without, layout), layout)
        self.assertTrue(reading.usable)
        self.assertFalse(reading.target_block.ok)
        self.assertIsNot(reading.target_block.quality, Quality.OK)
        self.assertFalse(reading.target_id.ok)

    def test_target_off_the_view_ray_is_inconsistent(self):
        right = RIGHT[:4] + ["Targeted Block: 40, 65, 30", "minecraft:chest"]
        full = frame(right=right)
        layout = calibrate(full)
        reading = track(band(full, layout), layout)
        self.assertTrue(reading.usable)
        self.assertIs(reading.target_block.quality, Quality.INCONSISTENT)
        self.assertFalse(reading.target_id.ok)

    def test_xyz_contradicting_block_is_not_usable(self):
        left = LEFT[:3] + ["Block: 13 64 -8"] + LEFT[4:]
        full = frame(left=left)
        layout = calibrate(full)
        reading = track(band(full, layout), layout)
        self.assertIs(reading.position.quality, Quality.INCONSISTENT)
        self.assertFalse(reading.usable)

    def test_band_of_wrong_size_or_other_window_is_refused(self):
        full = frame()
        layout = calibrate(full)
        strip = band(full, layout)
        short = fx.FakeFrame(strip.width, strip.height - 2, strip.rgb[:strip.width * 3 * (strip.height - 2)])
        self.assertFalse(track(short, layout).usable)
        other = track(strip, layout, prof=profile(2, (1920, 1080)))
        self.assertFalse(other.usable)
        self.assertIn("layout_changed", [p.code for p in other.problems])
        rescaled = track(strip, layout, prof=profile(3, (1280, 720)))
        self.assertFalse(rescaled.usable)

    def test_journal_form_has_no_raw_line_text(self):
        full = frame()
        layout = calibrate(full)
        data = track(band(full, layout), layout).to_dict()
        self.assertEqual(data["target_id"], "minecraft:chest")
        self.assertTrue(data["usable"])
        self.assertNotIn("XYZ", str(data))


class NothingTargetedTests(unittest.TestCase):
    """Face au ciel, la ligne du bloc visé disparaît quand le bloc casse : la bande le prouve sans lecture complète."""

    def read(self, right, *, tweak=None):
        layout = calibrate(frame())
        strip = band(frame(right=right), layout)
        if tweak is not None:
            canvas = fx.Canvas(strip.width, strip.height)
            canvas.pixels = bytearray(strip.rgb)
            tweak(canvas, layout)
            strip = canvas.freeze()
        return track(strip, layout)

    def test_empty_row_with_the_anchor_reread_proves_nothing_is_targeted(self):
        reading = self.read(RIGHT[:3])
        self.assertTrue(reading.usable)
        self.assertTrue(reading.nothing_targeted)
        self.assertFalse(reading.target_block.ok)  # les autres usages gardent « inconnu »

    def test_target_still_there_other_anchor_or_residual_line_proves_nothing(self):
        self.assertFalse(self.read(RIGHT).nothing_targeted)
        self.assertFalse(self.read([None, None, "Display: 1920x1080"]).nothing_targeted)
        self.assertFalse(self.read([None] * 3).nothing_targeted)
        self.assertFalse(self.read([*RIGHT[:3], None, None, "minecraft:chest"]).nothing_targeted)

    def test_a_bubble_over_the_row_leaves_it_unknown(self):
        def bubble(canvas, layout):  # bord gauche noir d'une bulle qui couvre les rangées, intérieur opaque
            x = canvas.width - 160 * 2
            canvas.rect(x, 2 * 18, 320, canvas.height - 2 * 18, (0, 0, 0))
            canvas.rect(x + 2, 2 * 18, 316, canvas.height - 2 * 18, (222, 222, 222))
        self.assertFalse(self.read(RIGHT[:3], tweak=bubble).nothing_targeted)


class CostTests(unittest.TestCase):
    def test_band_read_is_much_cheaper_than_the_full_read_at_scale_4(self):
        scale, width, height = 4, 2752, 1104
        left = LEFT + [f"Line {k}" for k in range(14)]
        right = ["Java: 21.0.3", "Mem: 11", "Allocation rate: 53", "Allocated: 15", None, "CPU: 32x"] + RIGHT[2:]
        full = frame(left=left, right=right, scale=scale, width=width, height=height)
        prof = profile(scale, (width, height))
        layout = calibrate(full, scale)
        strip = band(full, layout)
        reader = TemplateGlyphReader(FONT, scale, style=STYLE)

        def timed(call):
            samples = []
            for _ in range(5):
                start = time.perf_counter()
                call()
                samples.append(time.perf_counter() - start)
            return statistics.median(samples)
        whole = timed(lambda: read_f3(full, prof, captured_at=T, font=FONT, style=STYLE))
        reduced = timed(lambda: track(strip, layout, prof, reader=reader))
        self.assertTrue(track(strip, layout, prof, reader=reader).usable)
        self.assertLess(reduced, whole / 2, (reduced, whole))


class _Source:
    """Source fictive : trame entière pour l'étalonnage, bande découpée dans la trame courante."""

    def __init__(self, full):
        self.full, self.seq, self.bands = full, 0, []

    def _captured(self, frame):
        self.seq += 1
        return CapturedFrame(self.seq, frame, fx.window(self.full.width, self.full.height),
                             CursorState(False, None), T + self.seq, 1.0)

    def grab(self, *, not_before=0.0):
        return self._captured(self.full)

    def grab_band(self, top, height):
        self.bands.append((top, height))
        row = self.full.width * 3
        return self._captured(fx.FakeFrame(self.full.width, height, self.full.rgb[top * row:(top + height) * row]))


class _Observer:
    def __init__(self, full, scale=2):
        self.source = _Source(full)
        self.profile = profile(scale, (full.width, full.height))
        self.config = ReaderConfig(font=FONT, f3_style=STYLE)


class TrackerTests(unittest.TestCase):
    def test_tracker_calibrates_once_then_reads_bands(self):
        observer = _Observer(frame())
        tracker = ScreenTracker(observer)
        first, second = tracker.read(), tracker.read()
        self.assertTrue(first.usable and second.usable)
        self.assertEqual(tracker.calibrations, 1)
        self.assertEqual(observer.source.bands, [tracker.layout.band] * 2)
        self.assertEqual(second.position.value, (12.345, 64.0, -7.25))
        self.assertGreater(second.seq, first.seq)

    def test_the_first_property_of_the_target_is_read_only_when_asked(self):
        for lead, text in ((False, None), (True, "facing: east")):
            with self.subTest(lead=lead):
                reading = ScreenTracker(_Observer(frame()), lead=lead).read()
                self.assertTrue(reading.usable)
                self.assertEqual(reading.lead, text)

    def test_unusable_band_forgets_the_calibration_and_recalibrates(self):
        observer = _Observer(frame())
        tracker = ScreenTracker(observer)
        tracker.read()
        observer.source.full = frame(shift=6)
        reading = tracker.read()
        self.assertFalse(reading.usable)
        self.assertIsNone(tracker.layout)
        again = tracker.read()
        self.assertTrue(again.usable)
        self.assertEqual(tracker.calibrations, 2)

    def test_calibration_without_position_lines_is_refused(self):
        tracker = ScreenTracker(_Observer(frame(left=[LEFT[0]])))
        with self.assertRaises(Uncertain):
            tracker.read()
        self.assertIsNone(tracker.layout)


if __name__ == "__main__":
    unittest.main()
