"""Accélérations de lecture : chaque chemin rapide donne exactement le résultat de la formulation d'origine.

Les références ci-dessous reprennent les formulations de l'état d'avant l'optimisation (masques par ``all(axis=2)``,
sommes intégrales sur toute la trame, balayage de toutes les lignes) ; les scènes aléatoires portent des leurres
(aplats de la couleur sombre ou du fond des boutons, pixels isolés) pour couvrir les sorties rapides."""

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import screen_fixtures as fx
from minecraftia.screen_layout import SlotStyle, pixels_of, slot_frames
from minecraftia.screen_menus import ButtonStyle, find_buttons
from minecraftia.screen_pixels import color_mask, spread_exceeds

STYLE = SlotStyle(overdraw=(fx.SHADOW,))


def reference_mask(pixels, color, tolerance):
    if tolerance == 0:
        return (pixels == np.array(color, dtype=np.uint8)).all(axis=2)
    return (np.abs(pixels.astype(np.int16) - np.array(color, dtype=np.int16)) <= tolerance).all(axis=2)


def reference_slot_frames(frame, scale, style):
    """Cadres de case par essai de chaque coin possible (bords haut, gauche, bas et droit du biseau)."""
    pixels = pixels_of(frame)
    height, width = pixels.shape[:2]
    size, core = 18 * scale, 16 * scale
    dark = reference_mask(pixels, style.dark, style.tolerance)
    light = reference_mask(pixels, style.light, style.tolerance)
    for color in style.overdraw:
        light |= reference_mask(pixels, color, style.tolerance)
    found = []
    for y in range(height - size + 1):
        for x in range(width - size + 1):
            if (dark[y:y + scale, x + scale:x + scale + core].all()
                    and dark[y + scale:y + scale + core, x:x + scale].all()
                    and light[y + 17 * scale:y + 18 * scale, x + scale:x + scale + core].all()
                    and light[y + scale:y + scale + core, x + 17 * scale:x + 18 * scale].all()):
                found.append((x, y))
    return tuple(found)


def reference_buttons(pixels, scale, style):
    """``find_buttons`` d'origine : masque de toute la trame, aucune sonde."""
    from minecraftia.screen_contracts import Rect

    height, width = pixels.shape[:2]
    mask = reference_mask(pixels, style.fill, style.tolerance)
    padded = np.zeros((height, width + 2), dtype=np.int8)
    padded[:, 1:-1] = mask
    delta = np.diff(padded, axis=1)
    start_rows, start_cols = np.nonzero(delta == 1)
    _, end_cols = np.nonzero(delta == -1)
    keep = (end_cols - start_cols) >= style.min_width * scale
    groups = {}
    for y, x0, x1 in zip(start_rows[keep].tolist(), start_cols[keep].tolist(), end_cols[keep].tolist(), strict=True):
        groups.setdefault((x0, x1), []).append(y)
    margin, buttons = style.margin * scale, []
    for (x0, x1), rows in groups.items():
        blocks = []
        for y in rows:
            if blocks and y == blocks[-1][1] + 1:
                blocks[-1][1] = y
            else:
                blocks.append([y, y])
        merged = [blocks[0]]
        for block in blocks[1:]:
            previous = merged[-1]
            gap = slice(previous[1] + 1, block[0])
            if (block[0] - previous[1] - 1 <= style.max_gap * scale and mask[gap, x0:x0 + margin].all()
                    and mask[gap, x1 - margin:x1].all()):
                previous[1] = block[1]
            else:
                merged.append(block)
        for top, bottom in merged:
            if style.min_height * scale <= bottom - top + 1 <= style.max_height * scale:
                buttons.append(Rect(x0, top, x1 - x0, bottom - top + 1))
    return tuple(sorted(buttons, key=lambda r: (r.y, r.x)))


class TestColorMask(unittest.TestCase):
    def test_matches_the_all_axis_formulation_including_the_clamped_tolerances(self):
        rng = np.random.default_rng(3)
        pixels = rng.integers(0, 256, size=(40, 50, 3), dtype=np.uint8)
        pixels[5:9, 5:9] = (221, 221, 221)  # des correspondances exactes parmi le bruit
        pixels[20:24, 8:30] = (1, 254, 128)
        for color in ((221, 221, 221), (0, 0, 0), (255, 255, 255), (1, 254, 128), (111, 111, 111)):
            for tolerance in (0, 1, 16, 32):
                with self.subTest(color=color, tolerance=tolerance):
                    expected = reference_mask(pixels, color, tolerance)
                    self.assertTrue(np.array_equal(color_mask(pixels, color, tolerance), expected))
                    self.assertTrue(expected.any() or tolerance == 0 or color != (221, 221, 221))

    def test_does_not_modify_its_input_and_accepts_columns_and_empty_views(self):
        pixels = np.full((6, 4, 3), 7, dtype=np.uint8)
        before = pixels.copy()
        self.assertTrue(color_mask(pixels, (7, 7, 7)).all())
        self.assertTrue(np.array_equal(pixels, before))
        self.assertEqual(color_mask(pixels[:, 1:2], (7, 7, 7), 2).shape, (6, 1))
        self.assertEqual(color_mask(pixels[:0], (7, 7, 7)).shape, (0, 4))
        self.assertTrue(color_mask(pixels[2:4, 1:1], (7, 7, 7)).all())  # région vide : ``all`` est vrai, comme avant


class TestSpreadExceeds(unittest.TestCase):
    @staticmethod
    def reference(pixels, spread):
        return bool((pixels.max(axis=(0, 1)).astype(np.int16) - pixels.min(axis=(0, 1)).astype(np.int16)
                     > spread).any())

    def test_matches_the_reference_including_an_outlier_outside_the_sample(self):
        rng = np.random.default_rng(5)
        for case in range(40):
            pixels = np.full((60, 70, 3), 30, dtype=np.uint8)
            if case % 4:
                pixels += rng.integers(0, 1 + case % 9, size=pixels.shape, dtype=np.uint8)
            if case % 5 == 0:
                y, x = int(rng.integers(0, 60)), int(rng.integers(0, 70))  # un pixel isolé, souvent hors échantillon
                pixels[y, x, int(rng.integers(0, 3))] += 7
            for spread in (0, 6, 12):
                with self.subTest(case=case, spread=spread):
                    self.assertEqual(spread_exceeds(pixels, spread), self.reference(pixels, spread))

    def test_a_uniform_frame_is_not_exceeding_and_one_lit_pixel_is(self):
        pixels = np.zeros((33, 35, 3), dtype=np.uint8)
        self.assertFalse(spread_exceeds(pixels, 6))
        pixels[31, 33, 2] = 7  # ni sur une ligne ni sur une colonne de l'échantillon
        self.assertTrue(spread_exceeds(pixels, 6))
        self.assertFalse(spread_exceeds(pixels, 7))


class TestSlotFramesWindow(unittest.TestCase):
    def scene(self, rng, scale, width, height):
        canvas = fx.Canvas(width, height)
        for _ in range(int(rng.integers(0, 4))):  # leurres : aplats sombres, pixels sombres isolés, bords clairs seuls
            x, y = int(rng.integers(0, width - 8)), int(rng.integers(0, height - 8))
            canvas.rect(x, y, int(rng.integers(1, 40 * scale)), int(rng.integers(1, 3 * scale)), fx.SLOT_DARK)
        for _ in range(30):
            canvas.rect(int(rng.integers(0, width)), int(rng.integers(0, height)), 1, 1, fx.SLOT_DARK)
        for _ in range(int(rng.integers(0, 4))):
            x = int(rng.integers(-4, width - 18 * scale + 5))  # y compris des cadres coupés par le bord
            y = int(rng.integers(-4, height - 18 * scale + 5))
            fx.draw_slot(canvas, x, y, scale)
            if rng.integers(0, 2):  # coins d'un autre dessin : seul le cœur des bords est exigé (packs de ressources)
                for corner_x, corner_y in ((x, y), (x + 17 * scale, y), (x, y + 17 * scale),
                                           (x + 17 * scale, y + 17 * scale)):
                    canvas.rect(corner_x, corner_y, scale, scale, fx.SLOT_FILL)
        if rng.integers(0, 2):  # deux cases voisines au pas de 18 : leurs bords se touchent
            x, y = int(rng.integers(0, width - 36 * scale)), int(rng.integers(0, height - 18 * scale))
            fx.draw_slot(canvas, x, y, scale)
            fx.draw_slot(canvas, x + 18 * scale, y, scale)
        return canvas.freeze()

    def test_random_scenes_give_the_same_frames_as_trying_every_corner(self):
        rng = np.random.default_rng(11)
        total = 0
        for scale, width, height in ((1, 90, 70), (2, 150, 110), (3, 170, 130)) * 3:
            frame = self.scene(rng, scale, width, height)
            expected = reference_slot_frames(frame, scale, STYLE)
            total += len(expected)
            with self.subTest(scale=scale, expected=len(expected)):
                self.assertEqual(slot_frames(frame, scale, STYLE), expected)
        self.assertGreater(total, 3)  # les scènes portent bien des cadres : le test ne compare pas du vide

    def test_menu_fixtures_and_a_dark_world_give_the_same_frames(self):
        fixture = fx.menu_frame("chest54", 3, 640, 480)
        self.assertEqual(slot_frames(fixture.frame, 3, STYLE), reference_slot_frames(fixture.frame, 3, STYLE))
        dark = fx.Canvas(200, 150, fx.SLOT_DARK).freeze()  # tout est sombre : la fenêtre reste toute la trame
        self.assertEqual(slot_frames(dark, 2, STYLE), reference_slot_frames(dark, 2, STYLE))


class TestFindButtonsProbe(unittest.TestCase):
    def scene(self, rng, scale):
        style = ButtonStyle()
        pixels = np.full((120, 330, 3), 20, dtype=np.uint8)
        for _ in range(int(rng.integers(0, 4))):  # boutons, avec ou sans texte qui interrompt le fond
            x, y = int(rng.integers(0, 330 - 190)), int(rng.integers(0, 120 - 40))
            height = int(rng.integers(20, 44))
            pixels[y:y + height, x:x + 190] = rng.integers(101, 124, size=(height, 190, 1), dtype=np.uint8)
            if rng.integers(0, 2):
                top = y + int(rng.integers(3, 12))
                pixels[top:top + int(rng.integers(4, 20)), x + 6:x + 184] = 20
        for _ in range(int(rng.integers(0, 3))):  # leurres : traits fins, plages trop courtes, colonnes
            x, y = int(rng.integers(0, 200)), int(rng.integers(0, 110))
            pixels[y:y + int(rng.integers(1, 5)), x:x + int(rng.integers(100, 130))] = 111
            pixels[y:y + 60, x:x + 3] = 111
        return style, pixels

    def test_random_scenes_give_the_same_buttons_as_scanning_every_row(self):
        rng = np.random.default_rng(23)
        found = 0
        for index in range(30):
            style, pixels = self.scene(rng, 2)
            expected = reference_buttons(pixels, 2, style)
            found += len(expected)
            with self.subTest(index=index):
                self.assertEqual(find_buttons(pixels, 2, style), expected)
        self.assertGreater(found, 5)

    def test_a_frame_without_any_fill_colour_has_no_button(self):
        pixels = np.zeros((90, 400, 3), dtype=np.uint8)
        self.assertEqual(find_buttons(pixels, 2, ButtonStyle()), ())
        self.assertEqual(find_buttons(pixels[:, :150], 2, ButtonStyle()), ())  # plus étroit que la plage minimale


if __name__ == "__main__":
    unittest.main()
