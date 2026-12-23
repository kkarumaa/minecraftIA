"""Effets lus à l'écran et leur durée (SUB-01) : ``minecraftia.effects``, sur images fictives et horloge simulée."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_effects import Breath, breath_of, look_icons

import effect_fixtures as ef
import screen_fixtures as fx
from minecraftia.effects import (
    DURATION_MAX_AGE,
    DURATION_STYLE,
    EFFECTS,
    ICON_MAX_AGE,
    EffectBook,
    EffectSprites,
    build_effects,
    parse_duration,
    read_icons,
    read_panel,
    sprite_path,
)
from minecraftia.engine import Stopped
from minecraftia.screen_contracts import Rect
from minecraftia.screen_text import PixelSheet, TemplateGlyphReader
from minecraftia.state import FocusLost, Uncertain

WATER, NIGHT, DOLPHIN, CONDUIT, FIRE = EFFECTS
GUI = Rect(464, 194, 352, 332)
SPRITES = ef.sprites()


class IconTests(unittest.TestCase):
    """Vue de jeu : quels effets sont encore là, F3 affiché par-dessus ou non."""

    def seen(self, canvas, scale=2, sprites=SPRITES):
        return read_icons(canvas.freeze(), scale, sprites, fx.TEXT)

    def test_the_five_effects_are_told_apart(self):
        canvas = fx.Canvas(1280, 60)
        ef.draw_hud(canvas, EFFECTS)
        self.assertEqual(self.seen(canvas), set(EFFECTS))
        canvas = fx.Canvas(1280, 60)
        ef.draw_hud(canvas, (NIGHT, FIRE))
        self.assertEqual(self.seen(canvas), {NIGHT, FIRE})
        self.assertEqual(self.seen(fx.Canvas(1280, 60)), set())

    def test_an_icon_under_the_lines_of_f3_is_still_read(self):
        canvas = fx.Canvas(1280, 60)
        ef.draw_hud(canvas, (WATER,))
        x, y = ef.hud_place(canvas, 1, 2)
        ef.veil(canvas, x, y, 36, 22)  # la première ligne couvre le haut de l'icône, le bas reste nu
        for at, char in enumerate("123"):
            canvas.glyph(x + at * fx.ADVANCE * 2, y + 2, char, 2, fx.TEXT)
        self.assertEqual(self.seen(canvas), {WATER})

    def test_a_hidden_altered_blinking_or_doubled_icon_is_absent(self):
        def hide(canvas, x, y):
            canvas.rect(x, y, 36, 36, fx.TEXT)

        def alter(canvas, x, y):
            canvas.rect(x + 10, y + 10, 2, 2, (1, 254, 1))

        def split(canvas, x, y):
            canvas.rect(x + 10, y + 10, 1, 1, (1, 254, 1))
        for change in (hide, alter, split):
            with self.subTest(change.__name__):
                canvas = fx.Canvas(1280, 60)
                ef.draw_hud(canvas, (WATER,))
                change(canvas, *ef.hud_place(canvas, 1, 2))
                self.assertEqual(self.seen(canvas), set())
        canvas = fx.Canvas(1280, 60)
        ef.draw_hud(canvas, (WATER,), alpha=0.5)
        self.assertEqual(self.seen(canvas), set())
        canvas = fx.Canvas(1280, 60)
        ef.draw_hud(canvas, (WATER, WATER))
        self.assertEqual(self.seen(canvas), set())

    def test_without_sprites_or_with_an_invalid_frame_nothing_is_read(self):
        canvas = fx.Canvas(1280, 60)
        ef.draw_hud(canvas, (WATER,))
        self.assertEqual(self.seen(canvas, sprites=EffectSprites()), set())
        self.assertEqual(read_icons(None, 2, SPRITES, fx.TEXT), set())

    def test_sprites_come_from_the_client_files_and_a_wrong_one_is_ignored(self):
        sheets = {sprite_path(name): PixelSheet(18, 18, 4, ef.icon(name).tobytes()) for name in EFFECTS}
        sheets[sprite_path(NIGHT)] = PixelSheet(16, 16, 4, bytes(16 * 16 * 4))
        sheets[sprite_path(FIRE)] = PixelSheet(18, 18, 4, bytes(18 * 18 * 4))  # transparente
        paths = {str(rank).encode(): sheet for rank, sheet in enumerate(sheets.values())}
        raws = dict(zip(sheets, paths, strict=True))
        raws.pop(sprite_path(DOLPHIN))
        found = build_effects(raws.get, paths.__getitem__)
        self.assertEqual(set(found.icons), {WATER, CONDUIT})


class PanelTests(unittest.TestCase):
    """Inventaire ouvert : la seule source d'une durée."""

    def read(self, effects, change=lambda canvas: None, *, gui=GUI, sprites=SPRITES, step=33):
        canvas = fx.Canvas(1280, 720)
        ef.draw_panel(canvas, gui, effects, step=step)
        change(canvas)
        reader = TemplateGlyphReader(fx.fictive_font(), 2, style=DURATION_STYLE)
        return read_panel(canvas.freeze(), gui, 2, sprites, reader, captured_at=1.0)

    def test_every_effect_gives_its_own_duration(self):
        shown = tuple(zip(EFFECTS, ("03:00", "08:00", "00:07", "00:13", "01:02:03"), strict=True))
        self.assertEqual(self.read(shown), {WATER: 180, NIGHT: 480, DOLPHIN: 7, CONDUIT: 13, FIRE: 3723})

    def test_panels_closer_together_are_read_too(self):
        self.assertEqual(self.read(((WATER, "02:59"), (FIRE, "00:42")), step=26), {WATER: 179, FIRE: 42})

    def test_a_doubtful_duration_or_icon_leaves_the_effect_absent(self):
        left, top = GUI.right + 4, GUI.y

        def cover_digit(canvas):
            canvas.rect(left + 56, top + 32, 6, 16, ef.PANEL_COLOR)  # trois colonnes du premier chiffre

        def cover_icon(canvas):
            canvas.rect(left + 20, top + 20, 2, 2, ef.PANEL_COLOR)
        for change in (cover_digit, cover_icon):
            with self.subTest(change.__name__):
                self.assertEqual(self.read(((WATER, "03:00"), (NIGHT, "01:00")), change), {NIGHT: 60})
        for text in ("3", "00:75", "03:00:"):
            with self.subTest(text):
                self.assertEqual(self.read(((WATER, text),)), {})
        self.assertEqual(self.read(((WATER, "03:00"), (WATER, "01:00"))), {})

    def test_no_room_for_the_durations_or_no_sprites_is_not_an_absence(self):
        self.assertIsNone(self.read((), gui=Rect(700, 194, 352, 332)))
        self.assertIsNone(self.read(((WATER, "03:00"),), sprites=EffectSprites()))
        self.assertEqual(self.read(()), {})

    def test_durations(self):
        self.assertEqual([parse_duration(text) for text in ("00:09", "10:00", "1:00:00", "9", "00:60", "")],
                         [9, 600, 3600, None, None, None])


class BookTests(unittest.TestCase):
    """Durée qui vieillit, icône qui doit être revue, oubli sans retour."""

    def book(self, seconds=60, at=100.0):
        book = EffectBook()
        book.note_panel({WATER: seconds}, at, "s")
        return book

    def test_a_duration_ages_with_the_clock_and_ends_ten_seconds_early(self):
        book = self.book()
        book.note_icons({WATER}, 130.0)
        self.assertEqual(book.remaining(WATER, 130.0), 30.0)
        self.assertEqual(book.deadline(WATER, 130.0), 150.0)
        book.note_icons({WATER}, 150.0)
        self.assertEqual(book.remaining(WATER, 150.0), 10.0)
        self.assertIsNone(book.deadline(WATER, 150.0))
        book.note_icons({WATER}, 160.0)
        self.assertIsNone(book.remaining(WATER, 160.0))

    def test_an_icon_not_seen_again_soon_enough_proves_nothing(self):
        book = self.book()
        self.assertIsNotNone(book.remaining(WATER, 100.0 + ICON_MAX_AGE))
        self.assertIsNone(book.remaining(WATER, 100.0 + ICON_MAX_AGE + 0.01))
        self.assertIsNone(book.remaining(WATER, 99.0))  # lecture datée du futur

    def test_a_lost_icon_that_comes_back_does_not_give_the_duration_back(self):
        book = self.book()
        book.note_icons({NIGHT}, 100.1)
        book.note_icons({WATER}, 100.2)
        self.assertIsNone(book.remaining(WATER, 100.2))
        self.assertIsNone(book.remaining(NIGHT, 100.2))  # une icône seule ne donne jamais de durée

    def test_an_old_duration_must_be_read_again(self):
        book = self.book(seconds=900)
        for late, known in ((DURATION_MAX_AGE, True), (DURATION_MAX_AGE + 0.1, False)):
            book.note_icons({WATER}, 100.0 + late)
            self.assertEqual(book.remaining(WATER, 100.0 + late) is not None, known)

    def test_a_new_reading_replaces_everything_and_a_missed_one_forgets(self):
        book = self.book()
        book.note_panel({FIRE: 30}, 101.0, "s")
        self.assertEqual((book.remaining(WATER, 101.0), book.remaining(FIRE, 101.0)), (None, 30.0))
        book.note_panel(None, 102.0, "s")
        self.assertIsNone(book.remaining(FIRE, 102.0))


class BreathTests(unittest.TestCase):
    """Relecture de l'icône en vue de jeu (``runtime.screen_effects``)."""

    def setUp(self):
        self.clock, self.bands = fx.FakeClock(), []
        self.canvas = fx.Canvas(1280, 720)
        ef.draw_hud(self.canvas, (WATER,))

    def control(self):
        def grab_band(top, height):
            self.bands.append((top, height))
            row = self.canvas.width * 3
            return SimpleNamespace(captured_at=self.clock(), frame=fx.FakeFrame(
                self.canvas.width, height, bytes(self.canvas.pixels[top * row:(top + height) * row])))
        observer = SimpleNamespace(source=SimpleNamespace(grab_band=grab_band),
                                   profile=SimpleNamespace(gui_scale=SimpleNamespace(ok=True, value=2)),
                                   config=SimpleNamespace(f3_style=SimpleNamespace(color=fx.TEXT)))
        book = EffectBook()
        book.note_panel({WATER: 60}, self.clock(), "s")
        return SimpleNamespace(observer=observer, effect_icons=SPRITES, effects=book)

    def test_the_top_band_is_read_again(self):
        control = self.control()
        breath = breath_of(control, "s")
        self.clock.advance(5)
        self.assertIsNone(breath.deadline(self.clock()))
        breath.refresh()
        self.assertEqual(breath.deadline(self.clock()), 150.0)
        self.assertEqual(self.bands, [(0, 48)])
        self.canvas = fx.Canvas(1280, 720)
        breath.refresh()
        self.assertIsNone(breath.deadline(self.clock()))
        breath.refresh()
        self.assertEqual(len(self.bands), 2)  # sans durée connue, plus aucune capture

    def test_another_session_forgets_the_durations(self):
        control = self.control()
        self.assertIsNone(breath_of(control, "autre").deadline(self.clock()))

    def test_a_reading_that_fails_forgets_and_an_interruption_goes_up(self):
        for error in (Uncertain("illisible"), FocusLost("focus"), Stopped("arrêt")):
            with self.subTest(type(error).__name__):
                def look(error=error):
                    raise error
                breath = Breath(self.control().effects, look)
                if isinstance(error, (FocusLost, Stopped)):
                    with self.assertRaises(type(error)):
                        breath.refresh()
                else:
                    breath.refresh()
                self.assertIsNone(breath.deadline(self.clock()))

    def test_a_session_without_sprites_reads_nothing(self):
        control = self.control()
        control.effect_icons = None  # observateur sans ressources du client
        with self.assertRaises(Uncertain):
            look_icons(control)
        self.assertEqual(self.bands, [])


if __name__ == "__main__":
    unittest.main()
