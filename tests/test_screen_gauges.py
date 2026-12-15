"""Lot E8.3 : flèche et flamme du four lues par masque de forme (``screen_gauges``).

Captures **synthétiques** qui reproduisent les sprites du client vanilla 1.20.6 (``gauge_fixtures``) à l'échelle
d'interface 4 (et 2, 3) ; rien n'a été qualifié dans Minecraft. Un test compare les motifs recopiés au jar du client
quand il est présent (lecture seule)."""

import dataclasses
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import gauge_fixtures as gf
import screen_fixtures as fx
from minecraftia.menu_roles import read_furnace
from minecraftia.screen_contracts import CursorState, Rect
from minecraftia.screen_gauges import GaugeSet, build_gauges
from minecraftia.screen_layout import SlotStyle
from minecraftia.screen_menus import MenuStyle, read_interface
from minecraftia.screen_observation import NOT_READ, Interface, Quality
from minecraftia.screen_profile import ClientProfile
from minecraftia.screen_text import PixelSheet, TextStyle
from test_screen_menus import ICONS, profile

FONT = fx.fictive_font()
# couleurs du client : la flèche vide est le gris 139, la pleine le blanc (valeurs par défaut de ``MenuStyle``)
STYLE = MenuStyle(slot=SlotStyle(overdraw=(fx.SHADOW,)), count=TextStyle(color=fx.TEXT, shadow=fx.SHADOW))
FLAME_ROWS = len(gf.flame_rows())
JAR = Path("C:/Users/admin/AppData/Local/.ftba/bin/versions/1.20.6/1.20.6.jar")


class GaugeIcons:
    """Lecteur d'icônes de test qui porte les jauges du client (comme ``CompositeIconReader.gauges``)."""

    def __init__(self, gauges):
        self.gauges = gauges

    def identify(self, frame, rect, *, captured_at):
        return ICONS.identify(frame, rect, captured_at=captured_at)


def reading(fixture, gauges=True, *, icons=None):
    icons = icons if icons is not None else (GaugeIcons(gf.gauge_set()) if gauges else ICONS)
    prof: ClientProfile = profile(fixture.scale, (fixture.frame.width, fixture.frame.height))
    return read_interface(fixture.frame, prof, captured_at=100.0, cursor=CursorState(True, fixture.truth["park"]),
                          font=FONT, style=STYLE, icons=icons)


def furnace(arrow=0.0, flame=0.0, scale=4, **options):
    return fx.menu_frame("furnace", scale, gauges=(arrow, flame), name=f"gauges_{scale}", **options)


def paint(fixture, rect, color):
    canvas = fx.Canvas(fixture.frame.width, fixture.frame.height)
    canvas.pixels = bytearray(fixture.frame.rgb)
    canvas.rect(rect.x, rect.y, rect.width, rect.height, color)
    return dataclasses.replace(fixture, frame=canvas.freeze())


def texel_rect(fixture, x, y, w=1, h=1):
    """``Rect`` (px client) de texels du fond, ``x`` et ``y`` en px GUI depuis le coin du fond."""
    gui = fixture.rects["gui"]
    scale = fixture.scale
    return Rect(gui.x + x * scale, gui.y + y * scale, w * scale, h * scale)


class TestArrowMask(unittest.TestCase):
    def test_empty_half_and_full_arrow_at_scale_4(self):
        for fraction, expected in ((0.0, 0.0), (0.5, 0.5), (1.0, 1.0), (1 / 22, 1 / 22), (21 / 22, 21 / 22)):
            with self.subTest(fraction=fraction):
                menu = reading(furnace(arrow=fraction)).menu
                self.assertEqual(menu.progress.quality, Quality.OK, menu.progress.evidence)
                self.assertAlmostEqual(menu.progress.value, expected)

    def test_rest_without_any_cooking_reads_zero(self):
        fixture = fx.menu_frame("furnace", 4, gauges=(0.0, 0.0))
        menu = reading(fixture).menu
        self.assertEqual((menu.progress.value, menu.progress.quality), (0.0, Quality.OK))

    def test_other_scales(self):
        for scale in (2, 3):
            for fraction in (0.0, 0.5, 1.0):
                with self.subTest(scale=scale, fraction=fraction):
                    self.assertAlmostEqual(reading(furnace(arrow=fraction, scale=scale)).menu.progress.value,
                                           fraction)

    def test_an_arrow_drawn_one_row_higher_is_still_read(self):
        for fraction in (0.0, 0.5, 1.0):
            with self.subTest(fraction=fraction):
                fixture = fx.menu_frame("furnace", 4, gauges=(fraction, 0.0, 0, 0))  # fond et sprite à y = 34
                menu = reading(fixture).menu
                self.assertAlmostEqual(menu.progress.value, fraction, msg=menu.progress.evidence)

    def test_real_layout_background_arrow_one_row_below_the_sprite(self):
        """Captures réelles 1.20.6 (10.72) : le sprite est à y = 34 et la flèche vide du fond une rangée plus bas ;
        la pointe et le haut de la tige du sprite voient donc le fond nu (198), pas le gris 139."""
        for dy, bg in ((0, 1), (1, 1), (0, 0)):
            for fraction in (0.0, 0.25, 0.5, 0.75, 1.0):
                with self.subTest(sprite_dy=dy, bg_dy=bg, fraction=fraction):
                    fixture = fx.menu_frame("furnace", 4, gauges=(fraction, 0.0, dy, bg))
                    progress = reading(fixture).menu.progress
                    self.assertEqual(progress.quality, Quality.OK, progress.evidence)
                    self.assertAlmostEqual(progress.value, round(fraction * 22) / 22)

    def test_the_bare_background_is_empty_only_where_the_background_arrow_is_missing(self):
        # un texel rempli plus à droite qu'une colonne vide (fond nu compris) reste incohérent
        base = furnace(arrow=0.25)
        marked = paint(base, texel_rect(base, 98, 41, 1, 3), (255, 255, 255))
        self.assertEqual(reading(marked).menu.progress.quality, Quality.UNREADABLE)

    def test_a_covered_top_of_the_shape_is_unreadable(self):
        base = furnace(arrow=0.5)
        covered = paint(base, texel_rect(base, 94, 34, 3, 2), fx.TOOLTIP)  # pointe recouverte
        progress = reading(covered).menu.progress
        self.assertEqual((progress.quality, progress.value), (Quality.UNREADABLE, None), progress.evidence)

    def test_any_pixel_of_the_shape_in_another_color_is_unreadable(self):
        base = furnace(arrow=0.5)
        cases = {"tooltip": paint(base, texel_rect(base, 92, 40, 6, 6), fx.TOOLTIP),
                 "hover veil": paint(base, texel_rect(base, 100, 41, 1, 1), (197, 197, 197)),
                 "one stray texel": paint(base, texel_rect(base, 85, 41, 1, 1), (254, 255, 255))}
        for name, fixture in cases.items():
            with self.subTest(name=name):
                progress = reading(fixture).menu.progress
                self.assertEqual((progress.quality, progress.value), (Quality.UNREADABLE, None), progress.evidence)

    def test_a_texel_that_is_not_uniform_is_unreadable(self):
        base = furnace(arrow=0.0)
        scale = base.scale
        spot = texel_rect(base, 90, 41, 1, 1)
        half = paint(base, Rect(spot.x, spot.y, scale // 2, scale), (255, 255, 255))
        self.assertEqual(reading(half).menu.progress.quality, Quality.UNREADABLE)

    def test_filled_columns_must_be_contiguous_from_the_left(self):
        base = furnace(arrow=0.0)
        marked = paint(base, texel_rect(base, 98, 41, 1, 3), (255, 255, 255))
        progress = reading(marked).menu.progress
        self.assertEqual(progress.quality, Quality.UNREADABLE, progress.evidence)

    def test_without_the_sprites_a_real_arrow_stays_unreadable_as_before(self):
        for fraction in (0.0, 0.5, 1.0):
            progress = reading(furnace(arrow=fraction), gauges=False).menu.progress
            self.assertEqual(progress.quality, Quality.UNREADABLE)

    def test_the_arrow_area_outside_the_shape_does_not_matter(self):
        base = furnace(arrow=0.5)
        # cases de la zone qui ne sont pas du masque : ombre, coin vide (le survol d'un voisin n'y change rien)
        noisy = paint(base, texel_rect(base, 80, 44, 1, 1), (10, 20, 30))
        self.assertAlmostEqual(reading(noisy).menu.progress.value, 0.5)

    def test_a_cursor_is_not_needed_to_read_the_arrow(self):
        fixture = furnace(arrow=1.0)
        read = reading(fixture)
        self.assertEqual(read.menu.progress.value, 1.0)


class TestFlameMask(unittest.TestCase):
    def test_full_half_and_off_flame_at_scale_4(self):
        for lit in (FLAME_ROWS, FLAME_ROWS // 2, 1, 0):
            with self.subTest(lit=lit):
                flame = reading(furnace(flame=lit / FLAME_ROWS)).menu.flame
                self.assertEqual(flame.quality, Quality.OK, flame.evidence)
                self.assertAlmostEqual(flame.value, lit / FLAME_ROWS)

    def test_other_scales(self):
        for scale in (2, 3):
            for lit in (0, 6, FLAME_ROWS):
                with self.subTest(scale=scale, lit=lit):
                    flame = reading(furnace(flame=lit / FLAME_ROWS, scale=scale)).menu.flame
                    self.assertAlmostEqual(flame.value, lit / FLAME_ROWS)

    def test_a_covered_flame_is_unreadable(self):
        base = furnace(flame=1.0)
        for color in (fx.TOOLTIP, (197, 197, 197)):
            covered = paint(base, texel_rect(base, 58, 44, 4, 3), color)
            flame = reading(covered).menu.flame
            self.assertEqual((flame.quality, flame.value), (Quality.UNREADABLE, None), flame.evidence)

    def test_lit_rows_must_be_contiguous_from_the_bottom(self):
        base = furnace(flame=0.0)
        row = gf.flame_rows()[0]  # la rangée la plus basse du masque, seule allumée : contiguë ; la plus haute : non
        top = gf.flame_rows()[-1]
        art = gf.FLAME_ART[top]
        marked = base
        for column, char in enumerate(art):
            if char in "royw":
                marked = paint(marked, texel_rect(base, gf.FLAME_ORIGIN[0] + column, gf.FLAME_ORIGIN[1] + top),
                               gf.PALETTE[char])
        self.assertEqual(reading(marked).menu.flame.quality, Quality.UNREADABLE)
        self.assertNotEqual(row, top)

    def test_the_flame_is_not_read_without_its_sprite_nor_outside_the_furnace(self):
        self.assertEqual(reading(furnace(flame=1.0), gauges=False).menu.flame, NOT_READ)
        arrow_only = GaugeIcons(GaugeSet(arrow=gf.art_array(gf.ARROW_ART)))
        self.assertEqual(reading(furnace(flame=1.0), icons=arrow_only).menu.flame, NOT_READ)
        self.assertEqual(reading(fx.menu_frame("chest27", 4)).menu.flame, NOT_READ)

    def test_the_furnace_view_exposes_an_additive_burning_indicator(self):
        lit = read_furnace(reading(furnace(arrow=0.5, flame=1.0)))
        off = read_furnace(reading(furnace(arrow=0.0, flame=0.0)))
        blind = read_furnace(reading(furnace(arrow=0.0, flame=0.0), gauges=False))
        self.assertEqual((lit.burning, lit.flame, lit.progress), (True, 1.0, 0.5))
        self.assertEqual((off.burning, off.flame, off.progress), (False, 0.0, 0.0))
        self.assertEqual((blind.burning, blind.flame, blind.progress), (None, None, None))

    def test_the_cursor_mass_is_not_confused_by_the_lit_flame(self):
        fixture = furnace(arrow=0.5, flame=1.0)
        menu = reading(fixture).menu
        self.assertTrue(menu.cursor_empty.ok and menu.cursor_empty.value is True, menu.cursor_empty.evidence)
        self.assertIs(menu.kind.value, Interface.FURNACE)


class TestBuildGauges(unittest.TestCase):
    @staticmethod
    def decode_of(arrays):
        def decode(raw):
            array = arrays[bytes(raw)]
            height, width, channels = array.shape
            return PixelSheet(width, height, channels, array.tobytes())
        return decode

    def files(self, **changes):
        arrow, flame = gf.art_array(gf.ARROW_ART), gf.art_array(gf.FLAME_ART)
        arrays = {b"arrow": arrow, b"flame": flame, **{name.encode(): array for name, array in changes.items()}}
        from minecraftia.screen_gauges import ARROW_TEXTURE, FLAME_TEXTURE
        return {ARROW_TEXTURE: b"arrow", FLAME_TEXTURE: b"flame"}, self.decode_of(arrays)

    def test_both_sprites_are_built_from_the_resources(self):
        files, decode = self.files()
        found = build_gauges(files.get, decode)
        self.assertEqual(len(found), 2)
        self.assertEqual(found.arrow.shape, (16, 24, 3))
        self.assertEqual(found.flame.shape, (14, 14, 3))
        self.assertFalse(found.arrow.flags.writeable)

    def test_missing_resized_or_transparent_sprites_are_ignored(self):
        files, decode = self.files()
        self.assertEqual(len(build_gauges({}.get, decode)), 0)
        self.assertEqual(len(build_gauges(files, decode)), 2)  # un mapping est aussi accepté
        wrong = gf.art_array(gf.ARROW_ART)[:, :20]
        files, decode = self.files(arrow=wrong)
        found = build_gauges(files.get, decode)
        self.assertIsNone(found.arrow)
        self.assertIsNotNone(found.flame)
        import numpy as np
        rgba = np.concatenate([gf.art_array(gf.FLAME_ART), np.full((14, 14, 1), 128, dtype=np.uint8)], axis=2)
        files, decode = self.files(flame=rgba)  # à moitié transparent : lecture par masque de couleurs impossible
        self.assertIsNone(build_gauges(files.get, decode).flame)

    def test_an_unreadable_sprite_raises_nothing(self):
        files, _ = self.files()

        def broken(_raw):
            from minecraftia.state import Uncertain
            raise Uncertain("png illisible")
        self.assertEqual(len(build_gauges(files.get, broken)), 0)

    @unittest.skipUnless(JAR.is_file(), "jar du client 1.20.6 absent")
    def test_the_copied_art_matches_the_vanilla_1_20_6_jar(self):
        import zipfile

        from runtime.client_files import decode_png
        with zipfile.ZipFile(JAR) as archive:
            found = build_gauges(lambda path: archive.read(path) if path in archive.namelist() else None,
                                 decode_png)
        self.assertEqual(len(found), 2)
        self.assertTrue((found.arrow == gf.art_array(gf.ARROW_ART)).all())
        self.assertTrue((found.flame == gf.art_array(gf.FLAME_ART)).all())


class TestLayout(unittest.TestCase):
    def test_the_flame_region_is_the_vanilla_flame_rectangle_of_the_furnace(self):
        fixture = furnace()
        layout = reading(fixture).layout
        flame, arrow, gui = layout.region("flame"), layout.region("arrow"), fixture.rects["gui"]
        self.assertEqual((flame.x - gui.x, flame.y - gui.y, flame.width, flame.height), (56 * 4, 36 * 4, 56, 56))
        self.assertEqual((arrow.x - gui.x, arrow.y - gui.y), (79 * 4, 34 * 4))

    def test_other_interfaces_have_no_flame_region(self):
        self.assertIsNone(reading(fx.menu_frame("crafting", 4)).layout.region("flame"))


if __name__ == "__main__":
    unittest.main()
