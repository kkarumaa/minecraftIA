"""Dessin de l'objet appris dans un menu et retrouvé sur la barre rapide en vue de jeu (fond translucide).

Trames synthétiques uniquement : aucune capture réelle, aucune dépendance à Minecraft."""

import dataclasses
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from runtime.icon_store import load_calibration, save_calibration
from runtime.screen_observer import ScreenObserver

import icon_fixtures as icons
import screen_fixtures as fx
from minecraftia.hotbar import read_hotbar
from minecraftia.screen_contracts import Rect
from minecraftia.screen_icons import (
    DRAWINGS_PER_ITEM,
    FingerprintIconReader,
    IconCalibration,
    IconGeometry,
    draw_icon,
)
from minecraftia.screen_observation import Field, Quality, Source
from minecraftia.screen_reader import _menu_drawings

SCALE = 4
LOG, STONE, DIRT = "minecraft:oak_log", "minecraft:stone", "minecraft:dirt"
T = 100.0


def reader(profile=None):
    profile = profile or icons.client_profile(SCALE)
    geometry = IconGeometry(SCALE)
    return FingerprintIconReader(geometry, IconCalibration.empty(profile, geometry), profile=profile)


def menu_drawing(item, count=1, durability=None, cells=None):
    """Dessin de ``item`` lu sur le fond gris uni d'un menu."""
    frame, rect = icons.icon_frame(item, count=count, scale=SCALE, durability=durability)
    return draw_icon(frame, rect, IconGeometry(SCALE))


def world_icon(item, *, seed=1, count=None, keep=None, glint=None):
    """Icône ``item`` posée sur un fond non uniforme (le monde derrière une case translucide) ; ``(trame, rect)``.
    ``keep`` : filtre ``(ligne, colonne) -> bool`` des cellules dessinées ; ``glint`` : phase de reflet."""
    rng = random.Random(seed)
    canvas = fx.Canvas(400, 240)
    x0, y0 = icons.SLOT_ORIGIN
    ix, iy = x0 + SCALE, y0 + SCALE
    for y in range(iy, iy + 16 * SCALE):
        for x in range(ix, ix + 16 * SCALE):
            canvas.rect(x, y, 1, 1, (rng.randrange(20, 90), rng.randrange(60, 130), rng.randrange(20, 90)))
    for row, line in enumerate(icons.pattern(item)):
        for col, color in enumerate(line):
            if color is not None and (keep is None or keep(row, col)):
                canvas.rect(ix + col * SCALE, iy + row * SCALE, SCALE, SCALE,
                            icons.tint(color, glint) if glint is not None else color)
    if count is not None:
        label = str(count)
        canvas.text(ix + 16 * SCALE - fx.text_width(label, SCALE), iy + 9 * SCALE, label, SCALE)
    return canvas.freeze(), Rect(ix, iy, 16 * SCALE, 16 * SCALE)


def learned(*items):
    calibration = IconCalibration.empty(icons.client_profile(SCALE), IconGeometry(SCALE))
    for item in items:
        calibration = calibration.with_drawing(item, menu_drawing(item))
    return FingerprintIconReader(IconGeometry(SCALE), calibration, profile=icons.client_profile(SCALE))


class TestDrawing(unittest.TestCase):
    def test_object_pixels_exclude_the_menu_background_and_the_neutral_zones(self):
        plain, with_count = menu_drawing(LOG), menu_drawing(LOG, count=64, durability=0.5)
        self.assertIsNotNone(plain)
        self.assertEqual(plain.digest, with_count.digest)  # quantité et durabilité ne changent pas le dessin
        size = 16 * SCALE
        self.assertLess(plain.index.size, size * size)

    def test_item_learned_on_a_menu_background_is_found_on_a_noisy_background(self):
        reader_ = learned(LOG)
        for seed in (1, 2, 3):
            for count in (None, 4, 64):
                with self.subTest(seed=seed, count=count):
                    frame, rect = world_icon(LOG, seed=seed, count=count)
                    found = reader_.identify_drawing(frame, rect, captured_at=T)
                    self.assertTrue(found.ok)
                    self.assertEqual(found.value, LOG)
                    self.assertEqual(found.source, Source.SCREEN)
                    # le chemin des menus reste exact : le même rendu sur fond non uniforme n'y est pas identifié
                    self.assertFalse(reader_.identify(frame, rect, captured_at=T).ok)

    def test_two_distinct_objects_are_told_apart(self):
        reader_ = learned(LOG, STONE)
        for item in (LOG, STONE):
            frame, rect = world_icon(item, seed=7)
            self.assertEqual(reader_.identify_drawing(frame, rect, captured_at=T).value, item)

    def test_an_object_never_learned_stays_unreadable(self):
        reader_ = learned(LOG, STONE)
        frame, rect = world_icon(DIRT, seed=4)
        found = reader_.identify_drawing(frame, rect, captured_at=T)
        self.assertFalse(found.ok)
        self.assertEqual(found.quality, Quality.UNREADABLE)
        self.assertIn("jamais appris", found.evidence)

    def test_a_pixel_that_differs_makes_the_drawing_unreadable(self):
        frame, rect = world_icon(LOG, seed=5)
        canvas = fx.Canvas(frame.width, frame.height)
        canvas.pixels = bytearray(frame.rgb)
        row = next(r for r, line in enumerate(icons.pattern(LOG)) if line[5] is not None and r < 8)
        canvas.rect(rect.x + 5 * SCALE, rect.y + row * SCALE, 1, 1, (1, 2, 3))
        found = learned(LOG).identify_drawing(canvas.freeze(), rect, captured_at=T)
        self.assertFalse(found.ok)

    def test_an_enchantment_glint_is_never_matched_nor_learned(self):
        frame, rect = world_icon(LOG, seed=2, glint=3)
        self.assertFalse(learned(LOG).identify_drawing(frame, rect, captured_at=T).ok)

    def test_a_poor_drawing_is_never_used(self):
        geometry = IconGeometry(SCALE)
        empty, rect = icons.icon_frame(None, scale=SCALE)
        self.assertIsNone(draw_icon(empty, rect, geometry))  # fond seul : jamais un objet
        # quelques cellules seulement : sous le seuil de pixels
        canvas = fx.Canvas(400, 240)
        x0, y0 = icons.SLOT_ORIGIN
        canvas.rect(x0, y0, 18 * SCALE, 18 * SCALE, fx.SLOT_FILL)
        for index, color in enumerate(((200, 10, 10), (10, 200, 10), (10, 10, 200))):
            canvas.rect(x0 + SCALE * (1 + index), y0 + SCALE, SCALE, SCALE, color)
        self.assertIsNone(draw_icon(canvas.freeze(), Rect(x0 + SCALE, y0 + SCALE, 16 * SCALE, 16 * SCALE), geometry))
        # beaucoup de pixels mais deux couleurs seulement
        canvas.rect(x0 + SCALE, y0 + SCALE, 16 * SCALE, 8 * SCALE, (200, 10, 10))
        canvas.rect(x0 + SCALE, y0 + 9 * SCALE, 16 * SCALE, 4 * SCALE, (10, 200, 10))
        self.assertIsNone(draw_icon(canvas.freeze(), Rect(x0 + SCALE, y0 + SCALE, 16 * SCALE, 16 * SCALE), geometry))
        # un dessin appris n'est jamais ajouté si la calibration reçoit un objet hors format
        calibration = IconCalibration.empty(icons.client_profile(SCALE), geometry)
        self.assertIs(calibration.with_drawing("pas un identifiant", menu_drawing(LOG)), calibration)

    def test_same_drawing_for_two_objects_is_a_collision_for_ever(self):
        drawing = menu_drawing(LOG)
        calibration = IconCalibration.empty(icons.client_profile(SCALE), IconGeometry(SCALE))
        calibration = calibration.with_drawing(LOG, drawing).with_drawing(STONE, drawing)
        self.assertEqual(len(calibration.drawings), 0)
        self.assertEqual(len(calibration.drawing_collisions), 1)
        again = calibration.with_drawing(LOG, drawing)
        self.assertIs(again, calibration)
        frame, rect = world_icon(LOG)
        reader_ = FingerprintIconReader(IconGeometry(SCALE), calibration, profile=icons.client_profile(SCALE))
        found = reader_.identify_drawing(frame, rect, captured_at=T)
        self.assertFalse(found.ok)
        self.assertIn("collision", found.evidence)

    def test_subset_drawings_of_two_objects_are_ambiguous_and_both_unusable(self):
        # DIRT est exactement LOG privé de quelques cellules (même couleurs) : tout rendu de LOG contient DIRT.
        full, rect = icons.icon_frame(LOG, scale=SCALE)
        cells = [(r, c) for r, line in enumerate(icons.pattern(LOG)) for c, col in enumerate(line)
                 if col is not None and r < 12]
        removed = set(random.Random(3).sample(cells, 12))
        canvas = fx.Canvas(full.width, full.height)
        canvas.pixels = bytearray(full.rgb)
        for row, col in removed:
            canvas.rect(rect.x + col * SCALE, rect.y + row * SCALE, SCALE, SCALE, fx.SLOT_FILL)
        smaller = draw_icon(canvas.freeze(), rect, IconGeometry(SCALE))
        larger = menu_drawing(LOG)
        self.assertLess(smaller.index.size, larger.index.size)
        calibration = IconCalibration.empty(icons.client_profile(SCALE), IconGeometry(SCALE))
        calibration = calibration.with_drawing(LOG, larger).with_drawing(DIRT, smaller)
        self.assertEqual(len(calibration.drawings), 0)
        self.assertEqual(len(calibration.drawing_collisions), 2)
        reader_ = FingerprintIconReader(IconGeometry(SCALE), calibration, profile=icons.client_profile(SCALE))
        frame, rect = world_icon(LOG)
        self.assertFalse(reader_.identify_drawing(frame, rect, captured_at=T).ok)

    def test_two_different_drawings_of_one_object_are_both_kept_up_to_the_limit(self):
        calibration = IconCalibration.empty(icons.client_profile(SCALE), IconGeometry(SCALE))
        for index in range(DRAWINGS_PER_ITEM + 2):
            frame, rect = icons.icon_frame(f"minecraft:variant_{index}", scale=SCALE)
            calibration = calibration.with_drawing(LOG, draw_icon(frame, rect, IconGeometry(SCALE)))
        self.assertEqual(len(calibration.drawings), DRAWINGS_PER_ITEM)
        self.assertEqual({item for item, _ in calibration.drawings.values()}, {LOG})


class TestPersistence(unittest.TestCase):
    def test_old_calibration_without_drawings_loads_and_stays_byte_identical(self):
        profile, geometry = icons.client_profile(SCALE), IconGeometry(SCALE)
        old = IconCalibration.empty(profile, geometry).with_item("a" * 32, LOG)
        data = old.to_dict()
        self.assertNotIn("drawings", data)
        loaded = IconCalibration.from_dict(json.loads(json.dumps(data)))
        self.assertEqual(dict(loaded.items), {"a" * 32: LOG})
        self.assertEqual((loaded.drawings, loaded.drawing_collisions), ({}, {}))

    def test_round_trip_through_the_store_keeps_the_drawings(self):
        profile, geometry = icons.client_profile(SCALE), IconGeometry(SCALE)
        calibration = IconCalibration.empty(profile, geometry).with_drawing(LOG, menu_drawing(LOG))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "icons.json"
            save_calibration(path, calibration)
            loaded, problems = load_calibration(path, profile, geometry)
        self.assertEqual(problems, ())
        self.assertEqual(loaded.drawings.keys(), calibration.drawings.keys())
        frame, rect = world_icon(LOG, seed=9)
        reader_ = FingerprintIconReader(geometry, loaded, profile=profile)
        self.assertEqual(reader_.identify_drawing(frame, rect, captured_at=T).value, LOG)

    def test_corrupted_drawing_is_rejected(self):
        profile, geometry = icons.client_profile(SCALE), IconGeometry(SCALE)
        data = IconCalibration.empty(profile, geometry).with_drawing(LOG, menu_drawing(LOG)).to_dict()
        digest = next(iter(data["drawings"]))
        data["drawings"][digest][1] = "AAAA"
        with self.assertRaises(Exception) as caught:
            IconCalibration.from_dict(data)
        self.assertIn("Calibration", str(caught.exception))


class TestMenuHarvest(unittest.TestCase):
    def layout(self, rect):
        cell = Rect(rect.x - SCALE, rect.y - SCALE, 18 * SCALE, 18 * SCALE)
        return SimpleNamespace(scale=SCALE, slots=(cell,), verified=(True,))

    def deep(self, rect, item, *, cursor_empty=True, ok=True):
        slot = SimpleNamespace(index=0, item=(Field.valid(item, Source.SCREEN, 0.95, T, "test") if ok
                                              else Field.unknown(Quality.UNREADABLE, T, "x")))
        empty = Field.valid(cursor_empty, Source.SCREEN, 0.9, T, "test")
        return SimpleNamespace(menu=SimpleNamespace(cursor_empty=empty, slots=(slot,)), layout=self.layout(rect))

    def test_identified_slot_yields_its_drawing_only_with_an_empty_cursor(self):
        frame, rect = icons.icon_frame(LOG, count=3, scale=SCALE)
        config = SimpleNamespace(icons=reader())
        found = _menu_drawings(config, self.deep(rect, LOG), frame)
        self.assertEqual([item for item, _ in found], [LOG])
        self.assertEqual(found[0][1].digest, menu_drawing(LOG).digest)
        self.assertEqual(_menu_drawings(config, self.deep(rect, LOG, cursor_empty=False), frame), ())
        self.assertEqual(_menu_drawings(config, self.deep(rect, LOG, ok=False), frame), ())
        self.assertEqual(_menu_drawings(SimpleNamespace(icons=None), self.deep(rect, LOG), frame), ())

    def test_observer_records_new_drawings_once_and_survives_a_write_failure(self):
        frame, rect = icons.icon_frame(LOG, scale=SCALE)
        drawings = tuple(_menu_drawings(SimpleNamespace(icons=reader()), self.deep(rect, LOG), frame))
        adopted = []

        class Stub:
            calibration_dir = "x"
            config = SimpleNamespace(icons=reader())

            def adopt_calibration(self, calibration):
                adopted.append(calibration)
                self.config = SimpleNamespace(icons=self.config.icons.with_calibration(calibration))

        stub = Stub()
        read = SimpleNamespace(drawings=drawings)
        ScreenObserver._learn_drawings(stub, read)
        self.assertEqual(len(adopted), 1)
        ScreenObserver._learn_drawings(stub, read)
        self.assertEqual(len(adopted), 1)  # déjà connu : aucune réécriture

        class Failing(Stub):
            def adopt_calibration(self, calibration):
                from minecraftia.state import Uncertain
                raise Uncertain("calibration non écrite")

        ScreenObserver._learn_drawings(Failing(), read)  # ne lève pas


class TestHotbar(unittest.TestCase):
    def frame(self, item, seed=11):
        fixture = fx.hotbar_frame(SCALE, 1888, 1104, hotbar=[(item, 4)] + [None] * 8, selected=0)
        rect = fixture.rects["hotbar_0"]
        canvas = fx.Canvas(fixture.frame.width, fixture.frame.height)
        canvas.pixels = bytearray(fixture.frame.rgb)
        rng = random.Random(seed)
        geometry = IconGeometry(SCALE)
        keep = icons.pattern(item)
        for row in range(16):
            for col in range(16):
                x0, y0, x1, y1 = geometry.count_zone
                y2 = geometry.durability_zone
                if (x0 <= col < x1 and y0 <= row < y1) or (y2[0] <= col < y2[2] and y2[1] <= row < y2[3]):
                    continue  # zones de quantité et de durabilité : laissées telles que la barre les a dessinées
                color = keep[row][col] or (rng.randrange(20, 90), rng.randrange(60, 130), rng.randrange(20, 90))
                canvas.rect(rect.x + col * SCALE, rect.y + row * SCALE, SCALE, SCALE, color)
        return dataclasses.replace(fixture, frame=canvas.freeze())

    def read(self, fixture, icons_reader):
        profile = fx.fictive_profile(SCALE, (fixture.frame.width, fixture.frame.height))
        config = fx.reader_config(profile)
        return read_hotbar(fixture.frame, SCALE, captured_at=T, ink=((221, 221, 221),), icons=icons_reader,
                           font=config.font, menu_style=config.menu_style)

    def test_held_item_is_identified_from_its_drawing(self):
        reading = self.read(self.frame(LOG), learned(LOG))
        slot = reading.slots[0]
        self.assertTrue(slot.item.ok, slot.item.evidence)
        self.assertEqual((slot.item.value, reading.main_hand.value), (LOG, LOG))
        self.assertEqual(slot.count.value, 4)

    def test_without_the_drawing_the_slot_stays_unknown_and_never_empty(self):
        for icons_reader in (reader(), learned(STONE)):
            reading = self.read(self.frame(LOG), icons_reader)
            slot = reading.slots[0]
            self.assertFalse(slot.item.ok)
            self.assertIsNone(slot.item.value)
            self.assertEqual(reading.empty_slots(), (1, 2, 3, 4, 5, 6, 7, 8))
            self.assertIn("jamais appris", slot.item.evidence)

    def test_a_reader_without_drawings_keeps_the_previous_behaviour(self):
        class Plain:
            def identify(self, frame, rect, *, captured_at):
                return Field.unknown(Quality.UNREADABLE, captured_at, "icône jamais apprise")

        reading = self.read(self.frame(LOG), Plain())
        self.assertFalse(reading.slots[0].item.ok)


if __name__ == "__main__":
    unittest.main()
