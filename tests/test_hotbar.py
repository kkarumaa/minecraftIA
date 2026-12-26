"""Lecture de la barre rapide (lot B de docs/monde-barre-rapide.md) : trames simulées, aucune capture réelle."""

import dataclasses
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import screen_fixtures as fx
from minecraftia.hotbar import HotbarReading, HotbarSlot, read_hotbar
from minecraftia.screen_contracts import CursorState, Rect
from minecraftia.screen_observation import Quality
from minecraftia.screen_reader import read_screen

T = 100.0
INK = ((221, 221, 221),)  # encre de F3 du jeu (0xE0E0E0 quantifié) : distincte des chiffres de quantité (252)
# Les trames fictives dessinent F3 et les quantités de la même couleur ; ces tests en prennent une autre pour F3.
TORCH, COAL, DIAMOND = "minecraft:torch", "minecraft:coal", "minecraft:diamond"  # le diamant n'a pas de gabarit
SCALES = ((2, 1280, 720), (3, 1920, 1080), (4, 1888, 1104))


def read(fixture, *, ink=INK, icons=True, font=True):
    scale = fixture.scale
    # Les icônes se calibrent à l'échelle de la trame ; la taille de la fenêtre n'y change rien.
    profile = fx.fictive_profile(scale, (fixture.frame.width, fixture.frame.height))
    config = fx.reader_config(profile)
    return read_hotbar(fixture.frame, scale, captured_at=T, ink=ink, icons=config.icons if icons else None,
                       font=config.font if font else None, menu_style=config.menu_style)


def stacks(**by_slot):
    hotbar = [None] * 9
    for key, stack in by_slot.items():
        hotbar[int(key[1:])] = stack
    return hotbar


def painted(fixture, rect, color):
    canvas = fx.Canvas(fixture.frame.width, fixture.frame.height)
    canvas.pixels = bytearray(fixture.frame.rgb)
    canvas.rect(rect.x, rect.y, rect.width, rect.height, color)
    return dataclasses.replace(fixture, frame=canvas.freeze())


def hud_origin(scale, width, height):
    gui_w, gui_h = -(-width // scale), -(-height // scale)
    return (gui_w // 2 - 91) * scale, (gui_h - 22) * scale


class TestHotbarReading(unittest.TestCase):
    def test_empty_bar_proves_nine_empty_slots_and_an_empty_main_hand(self):
        for scale, width, height in SCALES:
            for selected in (0, 4, 8):
                with self.subTest(scale=scale, selected=selected):
                    reading = read(fx.hotbar_frame(scale, width, height, selected=selected))
                    self.assertIsInstance(reading, HotbarReading)
                    self.assertEqual(reading.problems, ())
                    self.assertEqual((reading.selected.ok, reading.selected.value), (True, selected))
                    self.assertEqual(len(reading.slots), 9)
                    self.assertEqual(reading.empty_slots(), tuple(range(9)))
                    self.assertTrue(reading.main_hand.ok)
                    self.assertIsNone(reading.main_hand.value)
                    for index, slot in enumerate(reading.slots):
                        self.assertIsInstance(slot, HotbarSlot)
                        self.assertEqual(slot.index, index)
                        self.assertTrue(slot.item.ok and slot.count.ok)
                        self.assertIsNone(slot.item.value)
                        self.assertIsNone(slot.count.value)

    def test_selected_slot_identified_with_a_single_item(self):
        for scale, width, height in SCALES:
            with self.subTest(scale=scale):
                fixture = fx.hotbar_frame(scale, width, height, hotbar=stacks(s3=(TORCH, 1)), selected=3)
                reading = read(fixture)
                self.assertEqual((reading.main_hand.ok, reading.main_hand.value), (True, TORCH))
                self.assertEqual((reading.slots[3].item.value, reading.slots[3].count.value), (TORCH, 1))
                self.assertEqual(reading.find(TORCH), (3,))
                self.assertEqual(reading.find(COAL), ())
                self.assertEqual(reading.empty_slots(), (0, 1, 2, 4, 5, 6, 7, 8))

    def test_quantities_with_one_and_two_digits(self):
        hotbar = stacks(s0=(TORCH, 7), s1=(COAL, 64), s5=(TORCH, 12))
        for scale, width, height in SCALES:
            with self.subTest(scale=scale):
                reading = read(fx.hotbar_frame(scale, width, height, hotbar=hotbar, selected=1))
                self.assertEqual([(s.item.value, s.count.value) for s in (reading.slots[0], reading.slots[1],
                                                                          reading.slots[5])],
                                 [(TORCH, 7), (COAL, 64), (TORCH, 12)])
                self.assertEqual(reading.find(TORCH), (0, 5))
                self.assertEqual(reading.main_hand.value, COAL)

    def test_item_without_template_stays_unknown_and_is_never_empty(self):
        fixture = fx.hotbar_frame(2, 1280, 720, hotbar=stacks(s2=(DIAMOND, 5), s6=(TORCH, 1)), selected=2)
        reading = read(fixture)
        self.assertFalse(reading.slots[2].item.ok)
        self.assertEqual(reading.slots[2].count.value, 5)  # la quantité reste lue
        self.assertFalse(reading.main_hand.ok)
        self.assertIsNone(reading.main_hand.value)
        self.assertNotIn(2, reading.empty_slots())
        self.assertEqual(reading.find(DIAMOND), ())
        self.assertEqual(reading.find(TORCH), (6,))

    def test_without_an_icon_reader_occupied_slots_are_unknown_and_empty_ones_still_proved(self):
        fixture = fx.hotbar_frame(2, 1280, 720, hotbar=stacks(s0=(TORCH, 3)), selected=0)
        reading = read(fixture, icons=False)
        self.assertFalse(reading.slots[0].item.ok)
        self.assertEqual(reading.slots[0].count.value, 3)
        self.assertFalse(reading.main_hand.ok)
        self.assertEqual(reading.empty_slots(), (1, 2, 3, 4, 5, 6, 7, 8))
        self.assertTrue(reading.selected.ok)

    def test_without_a_digit_font_the_count_of_an_occupied_slot_is_unknown(self):
        fixture = fx.hotbar_frame(2, 1280, 720, hotbar=stacks(s0=(TORCH, 3)), selected=0)
        reading = read(fixture, font=False)
        self.assertEqual(reading.slots[0].item.value, TORCH)
        self.assertFalse(reading.slots[0].count.ok)

    def test_the_translucent_background_does_not_change_the_reading_of_opaque_icons(self):
        hotbar = stacks(s0=(TORCH, 1), s4=(COAL, 32))
        for world in ((255, 255, 255), (200, 220, 255), (90, 130, 60), (20, 20, 20), (0, 0, 0)):
            with self.subTest(world=world):
                reading = read(fx.hotbar_frame(2, 1280, 720, hotbar=hotbar, selected=4, world=world))
                self.assertEqual(reading.empty_slots(), (1, 2, 3, 5, 6, 7, 8))
                self.assertEqual((reading.main_hand.value, reading.slots[4].count.value), (COAL, 32))
                self.assertEqual(reading.find(TORCH), (0,))

    def test_a_transparent_icon_depends_on_the_world_and_is_never_guessed(self):
        # L'empreinte est un hachage exact : des texels transparents laissent voir le monde, donc l'icône apprise sur
        # un fond uni ne correspond plus. La case est inconnue, jamais vide ni confondue avec un autre objet.
        for world in ((255, 255, 255), (20, 20, 20), fx.BACKGROUND):
            with self.subTest(world=world):
                base = fx.hotbar_frame(2, 1280, 720, hotbar=stacks(s1=(TORCH, 1)), selected=1, world=world)
                reading = read(fx.with_transparent_corner(base, 1, world=world))
                self.assertFalse(reading.slots[1].item.ok)
                self.assertEqual(reading.slots[1].item.quality, Quality.UNREADABLE)
                self.assertFalse(reading.main_hand.ok)
                self.assertNotIn(1, reading.empty_slots())
                self.assertEqual(reading.find(TORCH), ())
                self.assertEqual(reading.slots[1].count.value, 1)
                self.assertEqual(reading.slots[0].item.value, None)
                self.assertTrue(reading.slots[0].item.ok)

    def test_f3_text_over_a_slot_makes_it_unknown_not_empty(self):
        scale = 2
        left, top = hud_origin(scale, 1280, 720)
        base = fx.hotbar_frame(scale, 1280, 720, hotbar=stacks(s0=(TORCH, 1)), selected=3)
        # trait de la couleur du texte de F3 posé sur la case 4 (voisine de la case choisie)
        ground = Rect(left + 20 * 4 * scale - scale, top + 5 * scale, 26 * scale, 7 * scale)  # fond de la ligne
        covered = painted(painted(base, ground, (112, 112, 112)),
                          Rect(left + 20 * 4 * scale, top + 6 * scale, 24 * scale, 5 * scale), INK[0])
        reading = read(covered)
        self.assertEqual(reading.slots[4].item.quality, Quality.MASKED)
        self.assertEqual(reading.slots[3].item.quality, Quality.MASKED)  # sa marge touche aussi la case choisie
        self.assertFalse(reading.main_hand.ok)
        self.assertNotIn(4, reading.empty_slots())
        self.assertTrue(reading.selected.ok)
        self.assertEqual(reading.problems, ())
        # loin de la case 8 : les cases éloignées restent lues
        self.assertTrue(reading.slots[8].item.ok)
        # sans la couleur de F3 en argument, rien ne dit que c'est du texte : la case n'est plus masquée
        self.assertNotEqual(read(covered, ink=()).slots[4].item.quality, Quality.MASKED)

    def test_no_selection_marker_makes_everything_unknown(self):
        # HUD masqué (F1) : aucune barre
        reading = read(fx.no_hud_frame())
        self.assertFalse(reading.selected.ok)
        self.assertFalse(reading.main_hand.ok)
        self.assertEqual(len(reading.slots), 9)
        self.assertTrue(all(not s.item.ok and not s.count.ok for s in reading.slots))
        self.assertEqual(reading.empty_slots(), ())
        self.assertEqual(len(reading.problems), 1)
        self.assertEqual(reading.problems[0].field, "hotbar")
        self.assertIn("0 repères", reading.problems[0].detail)

    def test_two_selection_markers_make_everything_unknown(self):
        scale = 2
        left, top = hud_origin(scale, 1280, 720)
        fixture = fx.hotbar_frame(scale, 1280, 720, selected=1)
        both = painted(fixture, Rect(left + 20 * 6 * scale - scale, top - scale, 24 * scale, scale), (0, 0, 0))
        both = painted(both, Rect(left + 20 * 6 * scale, top, 22 * scale, scale), (213, 232, 208))
        reading = read(both)
        self.assertFalse(reading.selected.ok)
        self.assertFalse(reading.main_hand.ok)
        self.assertEqual(reading.empty_slots(), ())
        self.assertIn("2 repères", reading.problems[0].detail)

    def test_invalid_frame_scale_and_out_of_frame_bar(self):
        fixture = fx.hotbar_frame(2, 1280, 720)
        for name, reading in (("trame", read_hotbar("trame", 2, captured_at=T)),
                              ("échelle nulle", read_hotbar(fixture.frame, 0, captured_at=T)),
                              ("échelle flottante", read_hotbar(fixture.frame, 2.0, captured_at=T)),
                              ("mauvaise échelle", read_hotbar(fixture.frame, 7, captured_at=T)),
                              ("barre hors trame", read_hotbar(fx.Canvas(100, 40).freeze(), 2, captured_at=T))):
            with self.subTest(name):
                self.assertFalse(reading.selected.ok)
                self.assertFalse(reading.main_hand.ok)
                self.assertEqual(len(reading.slots), 9)
                self.assertEqual(len(reading.problems), 1)

    def test_a_single_pixel_scale_never_proves_an_empty_slot(self):
        reading = read(fx.hotbar_frame(1, 640, 360, selected=2))
        self.assertEqual(reading.empty_slots(), ())


class TestHotbarPublication(unittest.TestCase):
    PROFILE = fx.fictive_profile(2, (1280, 720))
    CONFIG = fx.reader_config(PROFILE)

    def screen(self, scene):
        first = fx.captured(scene, 1, T, cursor=CursorState(False, None))
        last = fx.captured(scene, 2, T + 0.03, cursor=CursorState(False, None))
        return read_screen(self.CONFIG, self.PROFILE, first, last, session_prefix="hotbar-test")

    def test_game_view_publishes_the_hotbar_on_the_screen_read_and_the_world_reading(self):
        scene = fx.world_scene(hotbar=stacks(s2=(COAL, 1)), selected=2)
        result = self.screen(scene)
        self.assertIsNotNone(result.hotbar)
        self.assertIs(result.observation.world.hotbar, result.hotbar)
        self.assertEqual((result.hotbar.main_hand.value, result.hotbar.slots[2].count.value), (COAL, 1))
        # les lectures existantes sont inchangées
        self.assertIs(result.hud.empty_hands.value, False)
        self.assertEqual(result.hud.selected.value, 2)
        # additif : le dictionnaire du monde garde sa forme (aucune clé « hotbar »)
        self.assertNotIn("hotbar", result.observation.to_dict()["world"])

    def test_menu_open_publishes_no_hotbar(self):
        scene = fx.menu_scene(fx.menu_frame("inventory"))
        result = self.screen(scene)
        self.assertIsNone(result.hotbar)
        self.assertIsNone(result.observation.world.hotbar)

    def test_hidden_hud_world_view_marks_the_hotbar_unknown_without_blocking_the_observation(self):
        scene = fx.no_hud_frame()
        result = self.screen(scene)
        if result.hotbar is not None:
            self.assertFalse(result.hotbar.main_hand.ok)
            self.assertNotIn("hotbar", {p.field for p in result.observation.problems})


if __name__ == "__main__":
    unittest.main()
