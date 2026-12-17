import dataclasses
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import screen_fixtures as fx
from minecraftia.menu_roles import slot_state
from minecraftia.screen_contracts import CursorState, Rect
from minecraftia.screen_layout import SlotStyle, chest_template
from minecraftia.screen_menus import (
    ButtonStyle,
    ChatStyle,
    MenuStyle,
    NullIconReader,
    carried_slot_thumbnail,
    chat_bar,
    click_target,
    find_buttons,
    hovered_slot_thumbnail,
    hovered_target,
    make_confirmation,
    menu_slot_centers,
    read_interface,
    slot_thumbnail,
    veil_pixels,
)
from minecraftia.screen_observation import (
    NOT_READ,
    Field,
    Interface,
    Quality,
    ScreenObservation,
    ScreenUncertain,
    Source,
    WorldReading,
)
from minecraftia.screen_policy import (
    CONTAINER_GAP,
    CapabilityReason,
    ClickMotif,
    ScreenPolicy,
    capability_mask,
    click_permission,
    menu_acceptance,
    standard_container_geometry,
)
from minecraftia.screen_profile import ClientProfile
from minecraftia.screen_text import TemplateGlyphReader, TextStyle
from minecraftia.state import Uncertain

T = 100.0
FONT = fx.fictive_font()
STYLE = MenuStyle(slot=SlotStyle(overdraw=(fx.SHADOW,)), count=TextStyle(color=fx.TEXT, shadow=fx.SHADOW),
                  progress_empty=fx.ARROW_EMPTY, progress_full=fx.ARROW_FULL)
ITEMS = ("minecraft:cobblestone", "minecraft:iron_ingot", "minecraft:torch", "minecraft:coal", "minecraft:stick")
HIDDEN, NO_CURSOR = CursorState(False, None), None


def profile(scale=2, size=(1280, 720), scale_ok=True):
    def ok(value):
        return Field.valid(value, Source.CONFIG, 0.9, None, "test")
    return ClientProfile(
        resolution=size, version=ok("fictive"), gui_scale=Field.valid(scale, Source.DERIVED, 1.0, None, "test")
        if scale_ok else NOT_READ, key_codes=ok((("key.forward", 0x11),)), reduced_debug_info=ok(False))


class FixtureIcons:
    """``IconReader`` de test : retrouve l'objet par la couleur centrale de l'icône fictive."""

    def __init__(self, items=ITEMS, empty_for=()):
        self.colors = {fx.icon_color(item)[0]: item for item in items}
        self.empty_for = set(empty_for)

    def identify(self, frame, rect, *, captured_at):
        x, y = rect.x + rect.width // 2, rect.y + rect.height // 2
        offset = (y * frame.width + x) * 3
        pixel = tuple(frame.rgb[offset:offset + 3])
        if pixel in self.empty_for:
            return Field.valid(None, Source.SCREEN, 0.9, captured_at, "icône fantôme")
        item = self.colors.get(pixel)
        if item is None:
            return Field.unknown(Quality.UNREADABLE, captured_at, "icône inconnue")
        return Field.valid(item, Source.SCREEN, 0.95, captured_at, "test")


ICONS = FixtureIcons()


def read(fixture, cursor="park", prof=None, icons=ICONS, **options):
    """Lecture d'une fixture ; le curseur est garé au point neutre par défaut."""
    if cursor == "park":
        cursor = CursorState(True, fixture.truth["park"])
    prof = prof or profile(fixture.scale, (fixture.frame.width, fixture.frame.height))
    return read_interface(fixture.frame, prof, captured_at=T, cursor=cursor, font=FONT, style=STYLE, icons=icons,
                          **options)


def at_slot(fixture, index):
    return CursorState(True, fixture.truth["centers"][index])


def expected(stack):
    """(objet, quantité) attendu pour une pile de la fixture : une pile non annotée vaut 1."""
    return None if stack is None else (stack[0], stack[1])


def stacks(reading):
    return [(s.item.value, s.count.value) if s.item.ok and s.count.ok and s.item.value is not None
            else (None if s.item.ok and s.item.value is None else "?") for s in reading.menu.slots]


def paint(fixture, rect, color=fx.TOOLTIP):
    canvas = fx.Canvas(fixture.frame.width, fixture.frame.height)
    canvas.pixels = bytearray(fixture.frame.rgb)
    canvas.rect(rect.x, rect.y, rect.width, rect.height, color)
    return dataclasses.replace(fixture, frame=canvas.freeze())


def full_stacks():
    slots = [None] * 63
    for index in range(0, 63, 2):
        slots[index] = (ITEMS[index % 4], 2 + (index * 7) % 62)
    return slots


class TestRecognition(unittest.TestCase):
    def test_each_interface_is_recognised_by_its_geometry(self):
        cases = {"chest27": Interface.CHEST, "chest54": Interface.CHEST, "inventory": Interface.INVENTORY,
                 "crafting": Interface.CRAFTING, "furnace": Interface.FURNACE}
        for kind, interface in cases.items():
            fixture = fx.menu_frame(kind, 2, 1280, 800)
            reading = read(fixture)
            with self.subTest(kind=kind):
                self.assertEqual(reading.interface.value, interface)
                self.assertEqual(reading.menu.kind.value, interface)
                self.assertTrue(reading.interface.ok)
                self.assertLess(reading.interface.confidence, 1.0)  # 1.0 est réservé au recoupement
                self.assertEqual(reading.interface.source, Source.SCREEN)
                self.assertEqual(reading.menu.title.value, fixture.truth["title"])
                self.assertEqual(menu_slot_centers(reading.menu), fixture.truth["centers"])

    def test_scales_and_resolutions(self):
        for scale, size in ((1, (854, 480)), (2, (1280, 720)), (3, (1920, 1080))):
            fixture = fx.menu_frame("chest27", scale, *size)
            with self.subTest(scale=scale):
                reading = read(fixture)
                self.assertEqual(reading.interface.value, Interface.CHEST)
                self.assertEqual(stacks(reading), [expected(s) for s in fixture.truth["slots"]])

    def test_legacy_chest_fixtures(self):
        for name, fixture in fx.chest_variants().items():
            reading = read(fixture, cursor=HIDDEN if name != "chest_cursor_holding" else HIDDEN)
            with self.subTest(name=name):
                self.assertEqual(reading.interface.value, Interface.CHEST)
                self.assertEqual(reading.menu.title.value, fixture.truth["title"])

    def test_extra_fixtures_of_section_7(self):
        for name, fixture in fx.menu_variants().items():
            reading = read(fixture, cursor=CursorState(True, (640, 360)))
            with self.subTest(name=name):
                self.assertNotEqual(reading.interface.value, Interface.WORLD)
                self.assertNotEqual(reading.interface.value, Interface.UNKNOWN)

    def test_pause_death_and_chat_have_no_menu_and_never_look_like_an_inventory(self):
        cursor = CursorState(True, (640, 360))
        expected_screens = {"pause_menu": (fx.pause_frame(), Interface.PAUSE, "pause"),
                            "death_screen": (fx.death_frame(), Interface.OTHER_SCREEN, "death"),
                            "chat_open": (fx.chat_frame(), Interface.CHAT, "chat")}
        for name, (fixture, interface, label) in expected_screens.items():
            reading = read(fixture, cursor=cursor)
            with self.subTest(name=name):
                self.assertEqual(reading.interface.value, interface)
                self.assertEqual(reading.label, label)
                self.assertIsNone(reading.menu)
                self.assertIsNone(reading.layout)
                self.assertIsNone(reading.parking_point)

    def test_bed_screen_gets_a_slotless_menu(self):
        reading = read(fx.bed_frame(), cursor=CursorState(True, (640, 360)))
        self.assertEqual(reading.interface.value, Interface.BED)
        self.assertEqual(reading.menu.kind.value, Interface.BED)
        self.assertEqual(reading.menu.slots, ())
        self.assertFalse(reading.menu.cursor_empty.ok)  # rien ne le prouve : inconnu, jamais « vide »
        self.assertTrue(reading.menu.fingerprint)

    def night_bed(self, *, bar=True, world=(28, 28, 30), scale=4, width=2752, height=1104):
        """Écran du lit de nuit : monde très sombre (somme des canaux de 60 à 90 à l'extérieur, comme mesuré)."""
        canvas = fx.Canvas(width, height, world)
        rect = Rect((width - 200 * scale) // 2, height - 40 * scale, 200 * scale, 20 * scale)
        canvas.rect(rect.x, rect.y, rect.width, rect.height, fx.BUTTON)
        canvas.text(rect.x + 8 * scale, rect.y + 6 * scale, "Leave Bed", scale)
        if bar:
            fx._chat_bar(canvas, scale, "")
        return fx.Fixture("night_bed", canvas.freeze(), scale)

    def test_bed_screen_is_recognised_at_night_by_the_dimmed_bar_and_the_lone_button(self):
        for world in ((28, 28, 30), (24, 24, 28), (20, 20, 25), (8, 8, 10), (4, 4, 6)):
            with self.subTest(world=world):
                fixture = self.night_bed(world=world)
                self.assertIsNone(chat_bar(np.frombuffer(fixture.frame.rgb, np.uint8).reshape(1104, 2752, 3), 4))
                reading = read(fixture, cursor=CursorState(True, (640, 360)), prof=profile(4, (2752, 1104)))
                self.assertEqual((reading.interface.value, reading.label), (Interface.BED, "bed"))

    def test_a_grey_notification_at_the_top_never_hides_the_bed_screen(self):
        """Une notification (fond de la couleur d'un bouton) en haut à droite ne change pas l'écran du lit ; le même
        bloc au bas de l'écran, lui, fait un écran inconnu."""
        prof, cursor = profile(4, (2752, 1104)), CursorState(True, (640, 360))
        for world in ((28, 28, 30), (4, 4, 6)):
            canvas = fx.Canvas(2752, 1104, world)
            canvas.pixels = bytearray(self.night_bed(world=world).frame.rgb)
            canvas.rect(2000, 20, 700, 80, fx.BUTTON)
            self.assertEqual(read(fx.Fixture("toast", canvas.freeze(), 4), cursor=cursor, prof=prof).interface.value,
                             Interface.BED)
            canvas.rect(100, 700, 800, 80, fx.BUTTON)
            self.assertEqual(read(fx.Fixture("low", canvas.freeze(), 4), cursor=cursor, prof=prof).interface.value,
                             Interface.OTHER_SCREEN)

    def test_a_button_like_texture_with_the_mouse_captured_is_the_world(self):
        """Paroi de pierre qui remplit la vue (10.89) : un motif de bouton isolé, souris capturée par le jeu (curseur
        système masqué), n'est pas un menu ; le même motif avec le curseur visible reste un écran inconnu."""
        prof = profile(4, (2752, 1104))
        canvas = fx.Canvas(2752, 1104, (28, 28, 30))
        canvas.rect(100, 700, 800, 80, fx.BUTTON)
        frame = fx.Fixture("stone_wall", canvas.freeze(), 4)
        self.assertEqual(read(frame, cursor=CursorState(True, (640, 360)), prof=prof).interface.value,
                         Interface.OTHER_SCREEN)
        reading = read(frame, cursor=HIDDEN, prof=prof)
        self.assertEqual((reading.interface.value, reading.label), (Interface.WORLD, "world"))

    def test_night_relaxation_never_makes_a_bed_of_other_screens(self):
        cursor = CursorState(True, (640, 360))
        prof = profile(4, (2752, 1104))
        # bouton seul sans barre : écran inconnu ; pas de bouton : jamais un lit ; noir complet : rien de reconnu
        self.assertEqual(read(self.night_bed(bar=False), cursor=cursor, prof=prof).interface.value,
                         Interface.OTHER_SCREEN)
        self.assertNotEqual(read(self.night_bed(world=(0, 0, 0)), cursor=cursor, prof=prof).interface.value,
                            Interface.BED)
        flat = fx.Fixture("night_flat", fx.Canvas(2752, 1104, (30, 30, 38)).freeze(), 4)
        self.assertNotEqual(read(flat, cursor=HIDDEN, prof=prof).interface.value, Interface.BED)
        # deux boutons centrés sur le même fond : jamais un lit
        canvas = fx.Canvas(2752, 1104, (30, 30, 38))
        canvas.pixels = bytearray(self.night_bed().frame.rgb)
        canvas.rect((2752 - 800) // 2, 1104 - 220, 800, 80, fx.BUTTON)
        self.assertNotEqual(read(fx.Fixture("two", canvas.freeze(), 4), cursor=cursor, prof=prof).interface.value,
                            Interface.BED)
        with self.assertRaises(Uncertain):
            ChatStyle(night_brightness=120)

    def test_world_requires_a_hidden_system_cursor(self):
        hud = fx.hud_frame(hotbar=[("minecraft:torch", 1)] * 9)
        self.assertEqual(read(hud, cursor=HIDDEN).interface.value, Interface.WORLD)
        self.assertEqual(read(hud, cursor=HIDDEN).label, "world")
        self.assertEqual(read(hud, cursor=CursorState(True, (5, 5))).interface.value, Interface.UNKNOWN)
        self.assertEqual(read(hud, cursor=NO_CURSOR).interface.value, Interface.UNKNOWN)
        self.assertEqual(read(fx.black_frame(), cursor=HIDDEN).interface.value, Interface.WORLD)

    def test_flat_world_is_not_taken_for_a_chat_bar(self):
        flat = fx.Fixture("flat", fx.Canvas(1280, 720, (80, 90, 70)).freeze(), 2)
        self.assertEqual(read(flat, cursor=HIDDEN).interface.value, Interface.WORLD)

    def test_chat_on_a_dark_world_is_unknown_not_world_when_the_cursor_is_visible(self):
        dark = fx.chat_frame()
        canvas = fx.Canvas(1280, 720, (20, 20, 20))
        canvas.pixels = bytearray(dark.frame.rgb)
        for y in range(720):
            canvas.rect(0, y, 1280, 1, (2, 2, 2))
        _bar = fx._chat_bar(canvas, 2)
        frame = canvas.freeze()
        reading = read(fx.Fixture("dark", frame, 2), cursor=CursorState(True, (10, 10)))
        self.assertEqual(reading.interface.value, Interface.UNKNOWN)

    def test_non_standard_geometry_is_unknown(self):
        fixture = fx.menu_frame("chest27")
        canvas = fx.Canvas(1280, 720)
        canvas.pixels = bytearray(fixture.frame.rgb)
        gui = fixture.rects["gui"]
        canvas.rect(gui.x, gui.y + 32, gui.width, 18 * 2 * 3 + 8, fx.PANEL)
        for r in range(3):
            for c in range(3):
                fx.draw_slot(canvas, gui.x + (62 + 18 * c) * 2, gui.y + (18 + 18 * r) * 2, 2)
        reading = read(fx.Fixture("dispenser", canvas.freeze(), 2, fixture.truth, fixture.rects))
        self.assertEqual(reading.interface.value, Interface.UNKNOWN)
        self.assertTrue(reading.interface.ok)
        self.assertIsNone(reading.menu)
        self.assertEqual([p.code for p in reading.problems], ["geometry_not_standard"])

    def test_unreadable_scale_gives_an_unreadable_interface(self):
        fixture = fx.menu_frame("chest27")
        reading = read(fixture, prof=profile(scale_ok=False))
        self.assertFalse(reading.interface.ok)
        self.assertIsNone(reading.menu)
        self.assertEqual(reading.problems[0].field, "profile.gui_scale")

    def test_invalid_frame_gives_an_unreadable_interface(self):
        reading = read_interface(fx.FakeFrame(10, 10, b"x"), profile(), captured_at=T, cursor=HIDDEN, font=FONT)
        self.assertEqual(reading.interface.quality, Quality.UNREADABLE)

    def test_invalid_parameters_raise(self):
        frame = fx.menu_frame("chest27").frame
        with self.assertRaises(Uncertain):
            read_interface(frame, profile(), captured_at=T, cursor=HIDDEN, font=None)
        with self.assertRaises(Uncertain):
            read_interface(frame, "profil", captured_at=T, cursor=HIDDEN, font=FONT)
        with self.assertRaises(Uncertain):
            read_interface(frame, profile(), captured_at=T, cursor=(1, 2), font=FONT)
        with self.assertRaises(Uncertain):
            read_interface(frame, profile(), captured_at="now", cursor=HIDDEN, font=FONT)
        for bad in ({"max_digits": 0}, {"count_top": 40}, {"red_ratio": 1}, {"clean_colors": [(1, 2, 3)]}):
            with self.assertRaises(Uncertain):
                MenuStyle(**bad)
        for bad in (ButtonStyle(fill=(1, 2, 3)), ChatStyle()):
            self.assertIsNotNone(bad)
        with self.assertRaises(Uncertain):
            ButtonStyle(min_width=0)
        with self.assertRaises(Uncertain):
            ChatStyle(top=2, bottom=2)

    def test_buttons_and_stacked_buttons_stay_distinct(self):
        pixels = np.frombuffer(fx.pause_frame().frame.rgb, dtype=np.uint8).reshape(720, 1280, 3)
        buttons = find_buttons(pixels, 2)
        self.assertEqual(len(buttons), 3)
        self.assertEqual({b.height for b in buttons}, {40})
        self.assertEqual([b.y for b in buttons], sorted(b.y for b in buttons))

    def test_measured_button_defaults_and_textured_button_recognised(self):
        style = ButtonStyle()
        self.assertEqual((style.fill, style.tolerance, style.min_height, style.min_width),
                         ((111, 111, 111), 16, 12, 90))
        pause = fx.pause_frame()
        pixels = np.frombuffer(pause.frame.rgb, dtype=np.uint8).reshape(720, 1280, 3).copy()
        rng = np.random.default_rng(7)
        for rect in pause.rects.values():  # texture vanilla : valeurs 101 à 123 au pixel près
            noise = rng.integers(101, 124, size=(rect.height, rect.width, 1), dtype=np.uint8)
            pixels[rect.y:rect.y + rect.height, rect.x:rect.x + rect.width] = noise
        found = find_buttons(pixels, 2)
        self.assertEqual(len(found), 3)
        # demi-bouton de 94 px GUI de plage unie, 15 px GUI de haut (mesures de 1.20.6)
        narrow = np.full((720, 1280, 3), 20, dtype=np.uint8)
        narrow[100:130, 100:288] = rng.integers(101, 124, size=(30, 188, 1), dtype=np.uint8)
        self.assertEqual(len(find_buttons(narrow, 2)), 1)
        # un aplat hors de la plage mesurée n'est pas un bouton
        other = np.full((720, 1280, 3), 20, dtype=np.uint8)
        other[100:140, 100:500] = 150
        self.assertEqual(len(find_buttons(other, 2)), 0)

    def test_buttons_colour_is_a_parameter(self):
        pause = fx.pause_frame()
        reading = read_interface(pause.frame, profile(), captured_at=T, cursor=CursorState(True, (1, 1)),
                                 font=FONT, style=dataclasses.replace(STYLE, buttons=ButtonStyle(fill=(1, 2, 3))))
        self.assertEqual(reading.interface.value, Interface.UNKNOWN)  # inconnu : jamais un menu à cases ni le monde


class TestSlotReading(unittest.TestCase):
    def test_nominal_chest_with_icons(self):
        fixture = fx.menu_frame("chest27")
        reading = read(fixture)
        self.assertEqual(stacks(reading), [expected(s) for s in fixture.truth["slots"]])
        self.assertEqual([s.index for s in reading.menu.slots], list(range(63)))
        self.assertEqual(reading.problems, ())
        for slot, stack in zip(reading.menu.slots, fixture.truth["slots"], strict=True):
            self.assertEqual(slot.center, fixture.truth["centers"][slot.index])
            if stack is None:
                self.assertTrue(slot.item.ok and slot.item.value is None)
                self.assertTrue(slot.count.ok and slot.count.value is None)

    def test_unannotated_stack_counts_one(self):
        reading = read(fx.menu_frame("chest27"))
        torch = reading.menu.slots[27 + 27]
        self.assertEqual((torch.item.value, torch.count.value), ("minecraft:torch", 1))
        self.assertEqual(torch.count.source, Source.DERIVED)

    def test_hotbar_slot_state_reads_the_player_bar_of_the_panel(self):
        from minecraftia.screen_menus import hotbar_slot_state
        slots = [None] * 63
        slots[54 + 2] = ("minecraft:coal", 16)
        slots[54 + 4] = ("minecraft:torch", 1)
        fixture = fx.menu_frame("chest27", slots=slots)
        menu = read(fixture).menu
        self.assertEqual([hotbar_slot_state(menu, i) for i in range(9)],
                         ["empty", "empty", "occupied", "empty", "occupied", "empty", "empty", "empty", "empty"])
        self.assertIsNone(hotbar_slot_state(menu, None))
        self.assertIsNone(hotbar_slot_state(menu, 9))
        self.assertIsNone(hotbar_slot_state(None, 0))
        unknown = read(fixture, icons=None).menu  # icône inconnue : case vide toujours vide, pile à quantité occupée
        self.assertEqual(hotbar_slot_state(unknown, 0), "empty")
        self.assertEqual(hotbar_slot_state(unknown, 2), "occupied")
        self.assertEqual(hotbar_slot_state(unknown, 4), "occupied")  # pile non annotée (compte 1) d'icône inconnue
        covered = read(paint(fixture, fixture.rects["slot_54"])).menu
        self.assertIsNone(hotbar_slot_state(covered, 0))

    def test_without_an_icon_reader_the_item_stays_unknown_and_the_group_unusable(self):
        fixture = fx.menu_frame("chest27")
        reading = read(fixture, icons=None)
        cobble = reading.menu.slots[1]
        self.assertFalse(cobble.item.ok)
        self.assertEqual(cobble.count.value, 64)  # la quantité est lue sans L5
        self.assertTrue(reading.menu.slots[0].item.ok and reading.menu.slots[0].item.value is None)
        self.assertIsInstance(NullIconReader().identify(fixture.frame, Rect(0, 0, 4, 4), captured_at=T), Field)
        self.assertIsNone(engine_observation(reading).to_engine().chest_slots)  # objets inconnus : groupe inconnu

    def test_two_digit_and_three_digit_quantities(self):
        slots = [None] * 63
        slots[0], slots[1], slots[2] = ("minecraft:coal", 99), ("minecraft:coal", 10), ("minecraft:coal", 2)
        reading = read(fx.menu_frame("chest27", slots=slots))
        self.assertEqual([reading.menu.slots[i].count.value for i in range(3)], [99, 10, 2])

    def test_three_digit_quantity_is_never_misread(self):
        slots = [None] * 63
        slots[0] = ("minecraft:coal", 100)
        reading = read(fx.menu_frame("chest27", slots=slots))
        slot = reading.menu.slots[0]
        self.assertFalse(slot.count.ok and slot.count.value != 100)

    def test_covered_slots_are_unreadable_never_empty(self):
        fixture = fx.menu_frame("chest27", cover_slot=1)
        reading = read(fixture)
        covered = [s for s in reading.menu.slots if not s.item.ok]
        self.assertGreaterEqual(len(covered), 5)
        for slot in covered:
            self.assertEqual(slot.item.quality, Quality.UNREADABLE)
            self.assertIsNone(slot.item.value)
            self.assertFalse(slot.count.ok)
        self.assertEqual(reading.interface.value, Interface.CHEST)
        self.assertTrue(any(p.field == "menu.slots" for p in reading.problems))
        self.assertEqual(menu_slot_centers(reading.menu), fixture.truth["centers"])

    def test_engine_gets_none_for_the_unreadable_group_only(self):
        reading = read(fx.menu_frame("chest27", cover_slot=1))
        observation = engine_observation(reading).to_engine()
        self.assertIsNone(observation.chest_slots)  # jamais une case None isolée
        self.assertEqual(len(observation.player_slots), 36)

    def test_altered_digit_makes_the_group_unreadable(self):
        fixture = fx.menu_frame("chest27")
        rect = fixture.rects["slot_1"]  # 64 cobblestone
        canvas = fx.Canvas(1280, 720)
        canvas.pixels = bytearray(fixture.frame.rgb)
        for index in range(10):  # inverse les pixels d'un chiffre de « 64 »
            x, y = rect.x + 12 + (index % 5) * 2, rect.y + 20 + (index // 5) * 2
            for dy in range(2):
                for dx in range(2):
                    offset = ((y + dy) * 1280 + x + dx) * 3
                    canvas.pixels[offset:offset + 3] = bytes(255 - v for v in canvas.pixels[offset:offset + 3])
        reading = read(dataclasses.replace(fixture, frame=canvas.freeze()))
        self.assertFalse(reading.menu.slots[1].count.ok)
        self.assertIsNone(engine_observation(reading).to_engine().chest_slots)

    @staticmethod
    def cell(fixture, index, column, row, scale=2):
        """Cellule GUI (``column``, ``row`` depuis le haut de la zone de quantité) de la case ``index``."""
        rect = fixture.rects[f"slot_{index}"]
        return Rect(rect.x + column * scale, rect.y + (STYLE.count_top + row) * scale, scale, scale)

    def paint_cells(self, fixture, index, cells, color=fx.TEXT):
        for column, row in cells:
            fixture = paint(fixture, self.cell(fixture, index, column, row), color)
        return fixture

    def test_light_icon_texels_in_the_count_zone_do_not_hide_the_quantity(self):
        slots = [None] * 63
        slots[0], slots[1], slots[2], slots[3] = (("minecraft:coal", 16), ("minecraft:coal", 2),
                                                  ("minecraft:torch", 1), ("minecraft:stick", 64))
        fixture = fx.menu_frame("chest27", slots=slots)
        fixture = self.paint_cells(fixture, 0, [(5, 0), (6, 0), (3, 4)])  # touche le chiffre « 1 »
        fixture = self.paint_cells(fixture, 1, [(6, 0), (6, 1), (11, 0)])
        fixture = self.paint_cells(fixture, 2, [(4, 2), (5, 2), (6, 2), (9, 5)])  # pile sans chiffre
        fixture = self.paint_cells(fixture, 3, [(c, r) for c in range(2, 5) for r in range(0, 6)])
        counts = [read(fixture).menu.slots[i].count for i in range(4)]
        self.assertEqual([c.value for c in counts], [16, 2, 1, 64])
        self.assertEqual([c.source for c in counts], [Source.SCREEN, Source.SCREEN, Source.DERIVED, Source.SCREEN])

    def test_light_texel_against_the_ink_of_a_digit_is_not_taken_for_ink(self):
        for char in "23456789":  # cellule vide du glyphe dont l'ombre serait sous l'encre du glyphe
            ink = {(i // fx.GLYPH_W, i % fx.GLYPH_W) for i, on in enumerate(fx.FONT[char]) if on}
            holes = [(r, c) for r in range(fx.GLYPH_H - 1) for c in range(fx.GLYPH_W - 1)
                     if (r, c) not in ink and (r - 1, c - 1) not in ink and (r + 1, c + 1) in ink]
            if holes:
                break
        else:
            self.fail("police fictive : aucune cellule vide adossée à de l'encre")
        slots = [None] * 63
        slots[0] = ("minecraft:coal", int(char))
        fixture = fx.menu_frame("chest27", slots=slots)
        row, column = holes[0]
        fixture = self.paint_cells(fixture, 0, [(18 - fx.ADVANCE + column, row)])
        self.assertEqual(read(fixture).menu.slots[0].count.value, int(char))

    def test_light_texels_inside_a_cell_of_a_3d_icon_leave_a_unannotated_stack_at_one(self):
        fixture = fx.menu_frame("chest27")
        rect = fixture.rects["slot_54"]  # la torche : pile non annotée
        for dx, dy in ((20, 21), (22, 21), (26, 25)):  # pixels isolés : jamais un aplat d'une cellule GUI
            fixture = paint(fixture, Rect(rect.x + dx, rect.y + dy, 1, 1), fx.TEXT)
        slot = read(fixture).menu.slots[54]
        self.assertTrue(slot.item.ok)
        self.assertEqual((slot.count.value, slot.count.source), (1, Source.DERIVED))

    def test_a_proven_glyph_fragment_is_never_a_smaller_quantity(self):
        slots = [None] * 63
        slots[0] = ("minecraft:coal", 64)
        fixture = fx.menu_frame("chest27", slots=slots)
        for column in range(3, 8):  # masque tout ou partie du premier chiffre : jamais « 4 »
            covered = paint(fixture, Rect(self.cell(fixture, 0, column, 0).x, self.cell(fixture, 0, 0, 0).y,
                                          (12 - column) * 2, 8 * 2), fx.TOOLTIP)
            count = read(covered).menu.slots[0].count
            self.assertFalse(count.ok and count.value not in (64,), (column, count))
        lone = self.paint_cells(fixture, 0, [(2, 3)], fx.SHADOW)  # une ombre sans encre ne passe pas pour une icône
        self.assertFalse(read(lone).menu.slots[0].count.ok and read(lone).menu.slots[0].count.value != 64)

    def test_light_texel_with_a_shadow_coloured_neighbour_is_unreadable_not_one(self):
        fixture = fx.menu_frame("chest27")  # torche non annotée : un « début de glyphe » prouvé sans texte entier
        fixture = self.paint_cells(fixture, 54, [(10, 2)])
        fixture = self.paint_cells(fixture, 54, [(11, 3)], fx.SHADOW)
        self.assertFalse(read(fixture).menu.slots[54].count.ok)

    def test_held_stack_count_stays_strict_about_light_pixels(self):
        from minecraftia.screen_menus import _read_count
        fixture = fx.menu_frame("chest27")
        rect = fixture.rects["slot_54"]
        marked = paint(fixture, Rect(rect.x + 20, rect.y + 24, 2, 2), fx.TEXT)
        pixels = np.frombuffer(marked.frame.rgb, dtype=np.uint8).reshape(marked.frame.height, marked.frame.width, 3)
        reader = TemplateGlyphReader(FONT, 2, style=STYLE.count, alphabet="0123456789")
        strict = _read_count(pixels, rect, 2, reader, STYLE, T, bevel=False)
        self.assertFalse(strict.ok)  # pile portée : la tolérance de l'icône ne s'y applique pas
        tolerant = _read_count(pixels, rect, 2, reader, STYLE, T, bevel=True)
        self.assertEqual(tolerant.value, 1)

    def test_shadow_pixels_without_digits_do_not_make_a_unannotated_stack(self):
        fixture = fx.menu_frame("chest27")
        rect = fixture.rects["slot_54"]
        marked = paint(fixture, Rect(rect.x + 24, rect.y + 24, 6, 4), fx.SHADOW)
        self.assertFalse(read(marked).menu.slots[54].count.ok)
        relaxed = dataclasses.replace(STYLE, shadow_guard=0)
        reading = read_interface(marked.frame, profile(), captured_at=T,
                                 cursor=CursorState(True, marked.truth["park"]), font=FONT, style=relaxed, icons=ICONS)
        self.assertEqual(reading.menu.slots[54].count.value, 1)

    def test_icon_reader_may_declare_a_ghost_icon_empty(self):
        fixture = fx.menu_frame("inventory")
        main = fx.icon_color("minecraft:cobblestone")[0]
        ghost = FixtureIcons(empty_for=[main])
        slot = read(fixture, icons=ghost).menu.slots[1]
        self.assertTrue(slot.item.ok)
        self.assertIsNone(slot.item.value)
        self.assertTrue(slot.count.ok)
        self.assertIsNone(slot.count.value)

    def test_hovered_empty_slot_is_empty(self):
        fixture = fx.menu_frame("chest27", hover_slot=3)
        reading = read(fixture, cursor=at_slot(fixture, 3))
        self.assertTrue(reading.menu.slots[3].item.ok)
        self.assertIsNone(reading.menu.slots[3].item.value)

    def test_hovered_occupied_slot_is_unreadable(self):
        fixture = fx.menu_frame("chest27", hover_slot=1)
        reading = read(fixture, cursor=at_slot(fixture, 1))
        self.assertFalse(reading.menu.slots[1].item.ok)
        self.assertFalse(reading.menu.slots[1].count.ok)
        neighbours_unread = [s.index for s in reading.menu.slots if not s.item.ok]
        self.assertIn(1, neighbours_unread)
        self.assertLess(len(neighbours_unread), 8)

    def test_slots_far_from_the_cursor_stay_readable(self):
        fixture = fx.menu_frame("chest27")
        reading = read(fixture, cursor=at_slot(fixture, 20))
        far = [s for s in reading.menu.slots if s.index not in (11, 12, 13, 19, 20, 21, 29, 30, 31)]
        self.assertTrue(all(s.item.ok for s in far))

    def test_without_a_cursor_every_slot_is_unknown(self):
        fixture = fx.menu_frame("chest27")
        for cursor in (NO_CURSOR, HIDDEN, CursorState(True, None)):
            reading = read(fixture, cursor=cursor)
            with self.subTest(cursor=cursor):
                self.assertEqual(reading.interface.value, Interface.CHEST)
                self.assertTrue(all(not s.item.ok and not s.count.ok for s in reading.menu.slots))
                self.assertFalse(reading.menu.cursor_empty.ok)
                self.assertTrue(any(p.code == "cursor_unknown" for p in reading.problems))

    def test_slots_of_all_kinds_have_contiguous_indices_and_distinct_centers(self):
        for kind in ("inventory", "crafting", "furnace", "chest54"):
            reading = read(fx.menu_frame(kind, 2, 1280, 800))
            centers = [s.center for s in reading.menu.slots]
            self.assertEqual([s.index for s in reading.menu.slots], list(range(len(centers))))
            self.assertEqual(len(set(centers)), len(centers))
            self.assertGreaterEqual(len(centers), 39)

    def test_inventory_slot_order(self):
        fixture = fx.inventory_frame()
        reading = read(fixture)
        self.assertEqual(len(reading.menu.slots), 46)
        self.assertEqual(stacks(reading)[1], ("minecraft:cobblestone", 64))  # première case de fabrication
        self.assertEqual(stacks(reading)[10], ("minecraft:iron_ingot", 12))  # première case de l'inventaire principal

    def test_deterministic_and_input_unchanged(self):
        fixture = fx.menu_frame("chest27", slots=full_stacks())
        before = bytes(fixture.frame.rgb)
        self.assertEqual(read(fixture), read(fixture))
        self.assertEqual(bytes(fixture.frame.rgb), before)


class RealCountReplayTests(unittest.TestCase):
    """Rejeu d'une trame réelle (1.20.6 vanilla, échelle 4, coffre ouvert) : fichiers locaux ignorés par Git ; sauté
    s'ils sont absents. Cases 27 à 38 : lingot de fer, fer brut, torche, seau, entonnoir, bloc de fer, planches,
    minerai, four, coffre, lit (sans chiffre), pomme dorée enchantée."""

    ROOT = Path(__file__).resolve().parents[1]
    CAPTURE = ROOT / "captures" / "qualification-e6" / "id4-survol" / "d7b2e684-1-return_frame.png"
    EXPECTED = {27: 16, 28: 4, 29: 4, 30: 2, 31: 2, 32: 2, 33: 4, 34: 2, 35: 2, 36: 2, 37: 1, 38: 2}

    def test_counts_over_light_icons_are_read_on_the_real_frame(self):
        import json

        from runtime.client_files import read_png

        from minecraftia.screen_text import font_from_glyph_sheet
        config = self.ROOT / "config.local.json"
        if not self.CAPTURE.is_file() or not config.is_file():
            self.skipTest("trame réelle ou config.local.json absents (fichiers locaux, non versionnés)")
        screen = json.loads(config.read_text(encoding="utf-8")).get("screen") or {}
        if not screen.get("font_path") or not Path(screen["font_path"]).exists():
            self.skipTest("police du client introuvable (clé screen.font_path)")
        font = font_from_glyph_sheet(read_png(screen["font_path"], screen.get("font_member")))
        sheet = read_png(self.CAPTURE)
        frame = fx.FakeFrame(sheet.width, sheet.height, bytes(sheet.data))
        prof = ClientProfile(
            resolution=(sheet.width, sheet.height), version=Field.valid("1.20.6", Source.CONFIG, 0.9, None, "rejeu"),
            gui_scale=Field.valid(4, Source.DERIVED, 1.0, None, "rejeu"),
            key_codes=Field.valid((("key.forward", 0x11),), Source.CONFIG, 0.9, None, "rejeu"),
            reduced_debug_info=Field.valid(False, Source.CONFIG, 0.9, None, "rejeu"))
        reading = read_interface(frame, prof, captured_at=T, cursor=CursorState(True, (10, 10)), font=font)
        if reading.menu is None or len(reading.menu.slots) < 39:
            self.skipTest("la trame locale n'est plus un coffre lisible")
        counts = {i: reading.menu.slots[i].count.value for i in self.EXPECTED}
        self.assertEqual(counts, self.EXPECTED)


class TestCursor(unittest.TestCase):
    def test_parked_cursor_with_nothing_held(self):
        field = read(fx.menu_frame("chest27")).menu.cursor_empty
        self.assertTrue(field.ok)
        self.assertIs(field.value, True)

    def test_parked_cursor_with_raster_overlay_is_unknown_even_using_panel_palette(self):
        fixture = fx.menu_frame("chest27")
        x, y = fixture.truth["park"]
        for color in ((106, 174, 237), fx.SLOT_LIGHT):
            with self.subTest(color=color):
                shot = paint(fixture, Rect(x + 1, y + 1, 7, 5), color)
                reading = read(shot)
                self.assertEqual(reading.menu.cursor_empty.quality, Quality.UNREADABLE)
                self.assertIsNone(reading.held)
                self.assertFalse(engine_observation(reading).to_engine().cursor_empty)

    def test_color_intrusion_with_no_icon_or_annotated_quantity_does_not_prove_a_stack(self):
        fixture = fx.menu_frame("chest27")
        x, y = fixture.truth["park"]
        shot = paint(fixture, Rect(x, y, 4, 4), (106, 174, 237))
        reading = read(shot, icons=None)
        self.assertEqual(reading.menu.cursor_empty.quality, Quality.UNREADABLE)
        self.assertIsNone(reading.held)

    def test_parked_cursor_holding_a_stack(self):
        base = fx.menu_frame("chest27")
        fixture = fx.menu_frame("chest27", cursor=base.truth["park"], held=("minecraft:iron_ingot", 5))
        reading = read(fixture)
        self.assertTrue(reading.menu.cursor_empty.ok)
        self.assertIs(reading.menu.cursor_empty.value, False)
        self.assertEqual((reading.held.item.value, reading.held.count.value), ("minecraft:iron_ingot", 5))
        expected_stacks = [expected(s) for s in fixture.truth["slots"]]
        # L'ombre de la quantité portée tombe sur le bord supérieur de la dernière case de la première rangée.
        expected_stacks[8] = "?"
        self.assertEqual(stacks(reading), expected_stacks)

    def test_annotated_quantity_proves_a_stack_on_the_panel_even_with_unknown_icon(self):
        base = fx.menu_frame("chest27")
        x, y = base.truth["park"]
        cursor = (x, y - base.scale)
        fixture = fx.menu_frame("chest27", cursor=cursor, held=("minecraft:iron_ingot", 5))
        reading = read(fixture, cursor=CursorState(True, cursor), icons=None)
        self.assertIs(reading.menu.cursor_empty.value, False)
        self.assertFalse(reading.held.item.ok)
        self.assertEqual(reading.held.count.value, 5)

    def _dark_parked_pile(self, count=None):
        """Pile sombre stationnée à droite du titre : l'icône est repeinte en noir (aplat 16 x 16 px GUI)."""
        base = fx.menu_frame("chest27")
        scale = base.scale
        park = base.truth["park"]
        held = ("minecraft:coal", count if count is not None else 1)
        fixture = fx.menu_frame("chest27", cursor=park, held=held)
        x, y = (park[0] // scale - 8) * scale, (park[1] // scale - 8) * scale
        return paint(fixture, Rect(x, y, 16 * scale, 16 * scale), (20, 20, 20))

    def test_dark_pile_parked_right_of_the_title_does_not_mask_the_title(self):
        for count in (None, 16):
            with self.subTest(count=count):
                reading = read(self._dark_parked_pile(count), icons=None)
                self.assertTrue(reading.menu.title.ok)
                self.assertEqual(reading.menu.title.value, "Chest")
                self.assertTrue(reading.menu.cursor_empty.ok)
                self.assertIs(reading.menu.cursor_empty.value, False)

    def test_tooltip_over_the_title_still_masks_it_even_with_a_parked_pile(self):
        fixture = self._dark_parked_pile(16)
        title = fixture.rects["title"]
        scale = fixture.scale
        covered = paint(fixture, Rect(title.x + 2 * fx.ADVANCE * scale, title.y - scale, 130 * scale, 10 * scale))
        reading = read(covered, icons=None)
        self.assertEqual(reading.menu.title.quality, Quality.MASKED)

    def test_tooltip_away_from_the_text_is_still_an_overlay(self):
        fixture = fx.menu_frame("chest27")
        title = fixture.rects["title"]
        scale = fixture.scale
        covered = paint(fixture, Rect(title.x + 40 * scale, title.y - scale, 40 * scale, 10 * scale))
        self.assertEqual(read(covered).menu.title.quality, Quality.MASKED)

    def test_empty_parked_cursor_stays_empty_and_title_is_read(self):
        reading = read(fx.menu_frame("chest27"))
        self.assertEqual(reading.menu.title.value, "Chest")
        self.assertIs(reading.menu.cursor_empty.value, True)

    def test_quantity_touching_verified_slots_still_proves_a_parked_stack(self):
        base = fx.menu_frame("chest27")
        fixture = fx.menu_frame("chest27", cursor=base.truth["park"], held=("minecraft:iron_ingot", 16))
        reading = read(fixture, icons=None)
        self.assertIs(reading.menu.cursor_empty.value, False)
        self.assertEqual(reading.held.count.value, 16)

    def test_held_stack_without_a_label_counts_one(self):
        base = fx.menu_frame("chest27")
        fixture = fx.menu_frame("chest27", cursor=base.truth["park"], held=("minecraft:torch", 1))
        self.assertEqual(read(fixture).held.count.value, 1)

    def test_cursor_on_an_empty_slot_proves_nothing_is_held(self):
        fixture = fx.menu_frame("chest27", hover_slot=5)
        field = read(fixture, cursor=at_slot(fixture, 5)).menu.cursor_empty
        self.assertIs(field.value, True)

    def test_cursor_on_an_occupied_slot_cannot_tell_held_from_content(self):
        fixture = fx.menu_frame("chest27", hover_slot=1)
        field = read(fixture, cursor=at_slot(fixture, 1)).menu.cursor_empty
        self.assertFalse(field.ok)
        self.assertEqual(field.quality, Quality.UNREADABLE)

    def test_held_stack_exactly_over_a_slot_is_ambiguous_and_hides_the_slot(self):
        base = fx.menu_frame("chest27")
        centre = base.truth["centers"][4]
        fixture = fx.menu_frame("chest27", cursor=centre, held=("minecraft:coal", 7))
        reading = read(fixture, cursor=CursorState(True, centre))
        self.assertFalse(reading.menu.cursor_empty.ok)
        self.assertFalse(reading.menu.slots[4].item.ok)  # la pile portée recouvre la case : pas de lecture
        self.assertIsNone(reading.held)

    def test_held_stack_between_slots_is_detected(self):
        base = fx.menu_frame("chest27")
        a, b = base.truth["centers"][4], base.truth["centers"][5]
        middle = ((a[0] + b[0]) // 2, a[1])
        fixture = fx.menu_frame("chest27", cursor=middle, held=("minecraft:coal", 7))
        reading = read(fixture, cursor=CursorState(True, middle))
        self.assertIs(reading.menu.cursor_empty.value, False)
        self.assertTrue(all(not reading.menu.slots[i].item.ok for i in (4, 5)))  # cadres masqués : inconnus

    def test_cursor_outside_the_gui_is_not_provable(self):
        fixture = fx.menu_frame("chest27")
        field = read(fixture, cursor=CursorState(True, (20, 20))).menu.cursor_empty
        self.assertFalse(field.ok)

    def test_legacy_fixture_holding_a_stack_is_not_empty_for_the_engine(self):
        fixture = fx.chest_variants()["chest_cursor_holding"]
        reading = read(fixture, cursor=CursorState(True, (fixture.frame.width // 2 + 49 * 2, 600)))
        self.assertIsNot(reading.menu.cursor_empty.value, True)
        self.assertFalse(engine_observation(reading).to_engine().cursor_empty)

    def test_cursor_empty_is_false_for_the_engine_when_unknown(self):
        reading = read(fx.menu_frame("chest27"), cursor=HIDDEN)
        self.assertFalse(engine_observation(reading).to_engine().cursor_empty)

    def test_parking_point_is_a_clean_spot(self):
        for kind in ("chest27", "chest54", "inventory", "crafting", "furnace"):
            fixture = fx.menu_frame(kind, 2, 1280, 800)
            reading = read(fixture, cursor=None)
            self.assertEqual(reading.parking_point, fixture.truth["park"])
            self.assertIs(read(fixture).menu.cursor_empty.value, True, kind)


class TestCursorOnPanelDecor(unittest.TestCase):
    """E8.2 (10.69) : un point du fond proche du bouton du livre de recettes a été lu « curseur non vide » sans objet
    porté. Cause : la masse de pixels étrangers au fond tenait lieu de preuve d'une pile, alors que le jeu dessine sur
    le fond des éléments qui n'y figurent pas dans la palette (silhouette du joueur noire, bouton du livre, liseré du
    fond). Ces pixels n'expliquent jamais un objet : illisible, jamais « non vide » sans objet."""

    SCALE = 4

    def real_inventory(self, kind="inventory", **options):
        """Interface à l'échelle 4 avec le décor réel de 1.20.6 (``fx.draw_panel_decor``)."""
        return fx.menu_frame(kind, self.SCALE, 1280, 720, decor=True, **options)

    def at(self, fixture, panel_x, panel_y):
        gui, s = fixture.rects["gui"], fixture.scale
        return CursorState(True, (gui.x + panel_x * s, gui.y + panel_y * s))

    def test_the_parking_point_stays_a_clean_spot_with_the_real_decor(self):
        for kind in ("inventory", "crafting", "furnace"):
            fixture = self.real_inventory(kind)
            with self.subTest(kind=kind):
                reading = read(fixture)
                self.assertEqual(reading.parking_point, fixture.truth["park"])
                self.assertIs(reading.menu.cursor_empty.value, True)

    def test_a_cursor_near_the_recipe_book_button_is_never_read_as_a_held_stack(self):
        fixture = self.real_inventory()
        for name, point in (("bouton", (114, 70)), ("bord du bouton", (108, 66)), ("silhouette", (50, 40)),
                            ("sous la main secondaire", (100, 70)), ("liseré haut", (130, 8)),
                            ("liseré droit", (168, 40))):
            with self.subTest(point=name):
                reading = read(fixture, cursor=self.at(fixture, *point))
                self.assertIsNot(reading.menu.cursor_empty.value, False)
                self.assertFalse(reading.menu.cursor_empty.ok)
                self.assertIsNone(reading.held)

    def test_the_decor_of_the_crafting_table_and_the_furnace_is_not_a_held_stack_either(self):
        for kind, point in (("crafting", (15, 44)), ("furnace", (30, 58)), ("furnace", (63, 43))):
            fixture = self.real_inventory(kind)
            with self.subTest(kind=kind, point=point):
                reading = read(fixture, cursor=self.at(fixture, *point))
                self.assertFalse(reading.menu.cursor_empty.ok)

    def test_a_recognised_item_over_the_decor_is_still_a_held_stack(self):
        base = fx.menu_frame("inventory", self.SCALE, 1280, 720)
        cursor = self.at(base, 114, 70).client_xy
        fixture = fx.menu_frame("inventory", self.SCALE, 1280, 720, cursor=cursor,
                                held=("minecraft:iron_ingot", 5))
        self.assertIs(read(fixture, cursor=CursorState(True, cursor)).menu.cursor_empty.value, False)


class SilhouetteIcons(FixtureIcons):
    """``FixtureIcons`` qui sait aussi reconnaître les silhouettes fictives des cases d'armure et de seconde main."""

    def __init__(self, silhouettes=None, **options):
        super().__init__(**options)
        from minecraftia.screen_icons import IconGeometry
        from minecraftia.screen_identity import CompositeIconReader
        from minecraftia.screen_templates import SilhouetteSet

        self.composite = CompositeIconReader(IconGeometry(4), silhouettes=SilhouetteSet(
            silhouettes if silhouettes is not None else fx.fictive_silhouettes()))

    def empty_silhouette(self, frame, rect, key, *, captured_at):
        return self.composite.empty_silhouette(frame, rect, key, captured_at=captured_at)


class TestEmptySlotSilhouettes(unittest.TestCase):
    """E8.2 (10.69) : les cases d'armure et de seconde main vides de l'inventaire affichent une silhouette, lue
    illisible (« aucun gabarit ne correspond ») : cinq cases non lues pour une tolérance de quatre, d'où une
    suspension. Elles sont lues **vides** par leur silhouette exacte, dans la seule case du bon rôle."""

    SCALE = 4
    SLOTS = (5, 6, 7, 8, 9)

    def inventory(self, **options):
        return fx.menu_frame("inventory", self.SCALE, 1280, 720, silhouettes=fx.fictive_silhouettes(), **options)

    def test_without_a_silhouette_reader_the_five_slots_stay_unreadable(self):
        reading = read(self.inventory())
        unread = [i for i, slot in enumerate(reading.menu.slots) if not slot.item.ok]
        self.assertEqual(unread, list(self.SLOTS))
        self.assertTrue(all(reading.menu.slots[i].count.ok and reading.menu.slots[i].count.value == 1
                            for i in self.SLOTS))  # la quantité 1 (pile non annotée) accompagne un objet illisible

    def test_each_silhouette_reads_an_empty_slot_of_the_right_role(self):
        reading = read(self.inventory(), icons=SilhouetteIcons())
        for index in self.SLOTS:
            with self.subTest(slot=index):
                slot = reading.menu.slots[index]
                self.assertTrue(slot.item.ok and slot.item.value is None)
                self.assertTrue(slot.count.ok and slot.count.value is None)
                self.assertEqual(slot_state(slot).state, "empty")
        self.assertEqual([i for i, slot in enumerate(reading.menu.slots) if not slot.item.ok], [])

    def test_a_silhouette_is_never_a_phantom_stack_of_one(self):
        from minecraftia.crafting_actions import contents_of
        from minecraftia.menu_roles import slot_state as state_of

        plain = read(self.inventory())
        states = tuple(state_of(slot) for slot in plain.menu.slots)
        self.assertTrue(all(states[i].state == "unknown" for i in self.SLOTS))  # jamais une pile (objet, 1)
        contents = contents_of(states)
        self.assertTrue(all(contents[i] is False for i in self.SLOTS))

    def test_the_silhouette_only_empties_the_slot_of_its_own_role_and_rank(self):
        silhouettes = fx.fictive_silhouettes()
        # le casque dessiné dans la case des jambières : aucune lecture vide
        fixture = fx.menu_frame("inventory", self.SCALE, 1280, 720,
                                silhouettes={**silhouettes, ("armor", 2): silhouettes[("armor", 0)]})
        reading = read(fixture, icons=SilhouetteIcons(silhouettes))
        self.assertFalse(reading.menu.slots[7].item.ok)
        self.assertTrue(all(reading.menu.slots[i].item.ok for i in (5, 6, 8, 9)))
        # la silhouette de la main secondaire dans une case de l'inventaire principal : jamais vide
        s = self.SCALE
        origin = fixture.rects["slot_12"]
        shifted = paint(fixture, Rect(origin.x + s, origin.y + s, 16 * s, 16 * s), fx.SLOT_FILL)
        canvas = fx.Canvas(shifted.frame.width, shifted.frame.height)
        canvas.pixels = bytearray(shifted.frame.rgb)
        for row in range(16):
            for column in range(16):
                if silhouettes[("offhand", 0)][row, column, 3]:
                    canvas.rect(origin.x + (1 + column) * s, origin.y + (1 + row) * s, s, s, fx.SILHOUETTE_GRAY)
        shifted = dataclasses.replace(shifted, frame=canvas.freeze())
        reading = read(shifted, icons=SilhouetteIcons(silhouettes))
        self.assertFalse(reading.menu.slots[12].item.ok)

    def test_one_different_pixel_or_an_item_is_not_an_empty_slot(self):
        base = self.inventory()
        origin = base.rects["slot_6"]
        s = self.SCALE
        damaged = paint(base, Rect(origin.x + 5 * s, origin.y + 5 * s, s, s), (200, 30, 30))
        self.assertFalse(read(damaged, icons=SilhouetteIcons()).menu.slots[6].item.ok)
        stacks_ = [None] * 46
        stacks_[6] = ("minecraft:iron_ingot", 3)
        item = fx.menu_frame("inventory", self.SCALE, 1280, 720, slots=stacks_, silhouettes=fx.fictive_silhouettes())
        slot = read(item, icons=SilhouetteIcons()).menu.slots[6]
        self.assertEqual((slot.item.value, slot.count.value), ("minecraft:iron_ingot", 3))

    def test_a_silhouette_under_the_cursor_is_not_trusted_through_the_hover_veil(self):
        fixture = fx.menu_frame("inventory", self.SCALE, 1280, 720, silhouettes=fx.fictive_silhouettes(),
                                hover_slot=6)
        reading = read(fixture, cursor=at_slot(fixture, 6), icons=SilhouetteIcons())
        self.assertFalse(reading.menu.slots[6].item.ok)  # le voile du survol change tous les pixels

    def test_no_silhouette_reader_changes_nothing_for_the_other_interfaces(self):
        fixture = fx.menu_frame("crafting", 2, 1280, 800)
        self.assertEqual(stacks(read(fixture, icons=SilhouetteIcons())), stacks(read(fixture)))


class TestFurnaceProgress(unittest.TestCase):
    def test_arrow_progress(self):
        for progress in (0.0, 0.5, 1.0):
            fixture = fx.furnace_frame(progress)
            with self.subTest(progress=progress):
                self.assertAlmostEqual(read(fixture).menu.progress.value, progress)

    def test_covered_arrow_is_unreadable(self):
        fixture = fx.furnace_frame(0.5)
        arrow = fixture.rects["arrow"]
        covered = paint(fixture, Rect(arrow.x + 10, arrow.y + 4, 14, 14))
        self.assertEqual(read(covered).menu.progress.quality, Quality.UNREADABLE)

    def test_non_contiguous_arrow_is_unreadable(self):
        fixture = fx.furnace_frame(0.0)
        arrow = fixture.rects["arrow"]
        marked = paint(fixture, Rect(arrow.x + 20, arrow.y, 4, arrow.height), fx.ARROW_FULL)
        self.assertEqual(read(marked).menu.progress.quality, Quality.UNREADABLE)

    def test_no_progress_outside_the_furnace(self):
        self.assertEqual(read(fx.menu_frame("chest27")).menu.progress, NOT_READ)


class TestFingerprint(unittest.TestCase):
    def test_stable_while_the_same_menu_stays_open(self):
        a = read(fx.menu_frame("chest27"))
        b = read(fx.menu_frame("chest27", slots=full_stacks()))
        c = read(fx.menu_frame("chest27", cover_slot=2))
        d = read(fx.menu_frame("chest27", cursor=fx.menu_frame("chest27").truth["park"], held=("minecraft:coal", 3)))
        self.assertTrue(a.menu.fingerprint)
        self.assertEqual({a.menu.fingerprint, b.menu.fingerprint, c.menu.fingerprint, d.menu.fingerprint},
                         {a.menu.fingerprint})

    def test_differs_by_type_scale_and_position(self):
        prints = {read(fx.menu_frame(kind, 2)).menu.fingerprint for kind in ("chest27", "chest54", "inventory",
                                                                               "crafting", "furnace")}
        self.assertEqual(len(prints), 5)
        self.assertNotEqual(read(fx.menu_frame("chest27", 2)).menu.fingerprint,
                            read(fx.menu_frame("chest27", 3, 1920, 1080)).menu.fingerprint)
        self.assertNotEqual(read(fx.menu_frame("chest27", 2, 1280, 720)).menu.fingerprint,
                            read(fx.menu_frame("chest27", 2, 1400, 720)).menu.fingerprint)


# ---------------------------------------------------------------------------------------------------
# Intégration : contrats du lot 0 et politique du lot L6
# ---------------------------------------------------------------------------------------------------

def ok(value, source=Source.SCREEN):
    return Field.valid(value, source, 0.9, T, "test")


def engine_observation(reading, seq=1, size=(1280, 720)):
    world = WorldReading(
        position=ok((12.5, 64.0, -7.25)), yaw=ok(180.0), pitch=ok(10.0), dimension=ok("minecraft:overworld"),
        target_block=ok((3, 64, -5)), target_type=ok("chest"), stationary=ok(True, Source.DERIVED),
        empty_hands=ok(True, Source.DERIVED), phase=ok("jour", Source.DERIVED), target_chest_partner=ok(None))
    return ScreenObservation("scr-test", seq, T, fx.window(*size), "fp", world, reading.menu, reading.problems,
                             reading.interface)


class TestEngineContract(unittest.TestCase):
    def test_chest_reaches_the_engine_with_the_contract_rules(self):
        fixture = fx.menu_frame("chest27", slots=full_stacks())
        observation = engine_observation(read(fixture)).to_engine()
        truth = [expected(s) for s in fixture.truth["slots"]]
        self.assertEqual(list(observation.chest_slots), truth[:27])
        self.assertEqual(list(observation.player_slots), truth[27:])
        self.assertEqual(observation.metadata["menu_slot_centers"], fixture.truth["centers"])
        self.assertTrue(observation.cursor_empty)
        self.assertIsNone(observation.open_chest)  # identité du coffre non lisible à l'écran (DERIVED, L7)

    def test_double_chest_has_54_container_slots(self):
        fixture = fx.menu_frame("chest54", 3, 1920, 1080)
        observation = engine_observation(read(fixture), size=(1920, 1080)).to_engine()
        self.assertEqual((len(observation.chest_slots), len(observation.player_slots)), (54, 36))

    def test_other_interfaces_are_accepted_as_autre_and_bed_as_lit(self):
        for kind in ("inventory", "crafting", "furnace"):
            observation = engine_observation(read(fx.menu_frame(kind))).to_engine()
            self.assertEqual(observation.reading.screen, "autre")
            self.assertIsNone(observation.chest_slots)
        bed = read(fx.bed_frame(), cursor=CursorState(True, (640, 360)))
        self.assertEqual(engine_observation(bed).to_engine().reading.screen, "lit")

    def test_slotless_screens_are_refused_by_the_engine(self):
        for fixture in (fx.pause_frame(), fx.death_frame(), fx.chat_frame()):
            reading = read(fixture, cursor=CursorState(True, (640, 360)))
            with self.assertRaises(ScreenUncertain):
                engine_observation(reading).to_engine()


class TestPolicy(unittest.TestCase):
    policy = ScreenPolicy(require_parked_recheck=False)

    def test_standard_titles_are_accepted_with_standard_geometry(self):
        for kind in ("chest27", "chest54"):
            reading = read(fx.menu_frame(kind, 2, 1280, 800))
            scale = 2
            self.assertTrue(standard_container_geometry(reading.menu.slots, scale), kind)
            self.assertEqual(menu_acceptance(reading.menu, profile(), self.policy), (True, ClickMotif.ALLOWED))

    def test_geometry_of_the_other_template_gap_is_not_standard_for_the_policy(self):
        odd = chest_template(3, gap=14)
        self.assertEqual(odd.gui[3], 101 + 54 + 14)
        self.assertEqual(chest_template(3).gui[3], 114 + 54)  # écart par défaut : 13, comme la politique
        self.assertEqual(CONTAINER_GAP, 13)

    def test_unknown_title_is_left_to_menu_acceptance(self):
        fixture = fx.menu_frame("chest27", title="Shop")
        reading = read(fixture)
        self.assertEqual(reading.interface.value, Interface.CHEST)  # la géométrie décide du type
        self.assertEqual(reading.menu.title.value, "Shop")
        self.assertEqual(menu_acceptance(reading.menu, profile(), self.policy), (False, ClickMotif.PLUGIN_MENU_UNKNOWN))
        allowed = ScreenPolicy(plugin_title_allowlist={"Shop"}, require_parked_recheck=False)
        self.assertEqual(menu_acceptance(reading.menu, profile(), allowed), (True, ClickMotif.ALLOWED))

    def test_unreadable_title_is_refused(self):
        fixture = fx.menu_frame("chest27")
        title = fixture.rects["title"]
        marked = paint(fixture, Rect(title.x + 1, title.y, 4, 8), fx.TITLE_COLOR)
        reading = read(marked)
        self.assertFalse(reading.menu.title.ok)
        self.assertEqual(menu_acceptance(reading.menu, profile(), self.policy), (False, ClickMotif.PLUGIN_MENU_UNKNOWN))

    def test_cursor_overlay_blocks_capabilities_requiring_a_readable_cursor(self):
        fixture = fx.menu_frame("chest27")
        x, y = fixture.truth["park"]
        reading = read(paint(fixture, Rect(x + 1, y + 1, 7, 5), fx.SLOT_LIGHT))
        prof = profile()
        self.assertEqual(menu_acceptance(reading.menu, prof, self.policy), (True, ClickMotif.ALLOWED))
        removals = capability_mask(engine_observation(reading), prof, names=("close", "transfer_exact"))
        self.assertEqual({removal.name for removal in removals}, {"close", "transfer_exact"})
        self.assertTrue(all("menu.cursor_empty" in removal.missing for removal in removals))

    def test_tooltip_cannot_turn_a_plugin_title_prefix_into_a_standard_title(self):
        scale = 2
        fixture = fx.menu_frame("chest27", scale, title="Chest Shop")
        title = fixture.rects["title"]
        allowed = ScreenPolicy(plugin_title_allowlist={"Chest Shop"}, require_parked_recheck=False)
        self.assertEqual(menu_acceptance(read(fixture).menu, profile(), allowed), (True, ClickMotif.ALLOWED))
        suffix_x = title.x + len("Chest ") * fx.ADVANCE * scale
        covered = paint(fixture, Rect(suffix_x, title.y, 42 * scale, 16 * scale))
        reading = read(covered)
        self.assertEqual(reading.interface.value, Interface.CHEST)
        self.assertEqual(reading.menu.title.quality, Quality.MASKED)
        self.assertEqual(menu_acceptance(reading.menu, profile(), allowed), (False, ClickMotif.PLUGIN_MENU_UNKNOWN))

    def test_title_hint_mismatch_is_reported_not_refused_here(self):
        fixture = fx.menu_frame("chest27", title="Shop")
        reading = read(fixture, title_hints={Interface.CHEST: {"Chest"}})
        self.assertEqual([p.code for p in reading.problems], ["title_unexpected"])
        self.assertEqual(reading.interface.value, Interface.CHEST)

    def test_unreadable_slot_removes_transfer_only(self):
        for cover in (None, 1):  # open_chest est inconnu (L7) : transfer_exact est retiré dans les deux cas
            reading = read(fx.menu_frame("chest27", cover_slot=cover))
            names = {r.name for r in capability_mask(engine_observation(reading), profile())}
            self.assertIn("transfer_exact", names)
        reading = read(fx.menu_frame("chest27", cover_slot=1))
        removal = {r.name: r for r in capability_mask(engine_observation(reading), profile())}["transfer_exact"]
        self.assertIn("menu.slots", removal.missing)
        self.assertEqual(removal.reason, CapabilityReason.UNREADABLE)


class TestClickGuard(unittest.TestCase):
    """Parcours réel : lecture curseur garé, puis déplacement sur la case, puis trames de confirmation."""

    policy = ScreenPolicy(require_parked_recheck=False)

    def flow(self, slot=1, fixture_kwargs=None, second_kwargs=None, cursor_on=True):
        base = fx.menu_frame("chest27", **(fixture_kwargs or {}))
        reading = read(base)
        observation = engine_observation(reading, seq=1)
        hover = fx.menu_frame("chest27", hover_slot=slot, **{**(fixture_kwargs or {}), **(second_kwargs or {})})
        center = hover.truth["centers"][slot]
        prof = profile()
        first = fx.captured(hover, seq=2, at=T + 0.1, cursor=CursorState(True, center))
        second = fx.captured(hover, seq=3, at=T + 0.15, cursor=CursorState(True, center))
        confirmations = [make_confirmation(first, prof, slot, style=STYLE),
                         make_confirmation(second, prof, slot, style=STYLE)]
        hover_reading = read_interface(hover.frame, prof, captured_at=T + 0.15, cursor=CursorState(True, center),
                                       style=STYLE, contents=False)
        target = click_target(hover_reading, slot)
        return observation, confirmations, target, CursorState(cursor_on, center), prof

    def decide(self, flow, now=T + 0.2, **changes):
        observation, confirmations, target, cursor, prof = flow
        return click_permission(changes.get("observation", observation), cursor, now, self.policy, profile=prof,
                                current_window=fx.window(), confirmations=changes.get("confirmations", confirmations),
                                target=target)

    def test_nominal_click_on_an_occupied_slot_is_allowed(self):
        self.assertEqual(self.decide(self.flow()), (True, ClickMotif.ALLOWED))

    def test_confirmation_matches_the_reading(self):
        observation, confirmations, target, _, _ = self.flow()
        for item in confirmations:
            self.assertEqual(item.menu_fingerprint, observation.menu.fingerprint)
            self.assertEqual(item.slot_centers, menu_slot_centers(observation.menu))
            self.assertEqual(item.interface, Interface.CHEST)
            self.assertEqual(item.thumbnail, target.thumbnail)
        self.assertEqual(target.point, observation.menu.slots[target.slot].center)
        self.assertEqual(target.cell, Rect(*(getattr(target.cell, a) for a in ("x", "y", "width", "height"))))

    def test_slot_content_changing_between_frames_is_refused(self):
        flow = self.flow()
        changed = fx.menu_frame("chest27", hover_slot=1, slots=[None] + [("minecraft:coal", 9)] + [None] * 61)
        other = make_confirmation(fx.captured(changed, seq=3, at=T + 0.15,
                                              cursor=CursorState(True, changed.truth["centers"][1])), profile(), 1,
                                 style=STYLE)
        observation, confirmations, target, cursor, prof = flow
        self.assertEqual(self.decide(flow, confirmations=[confirmations[0], other]),
                         (False, ClickMotif.FRAMES_DISCORDANT))

    def test_pause_screen_instead_of_the_chest_is_refused(self):
        flow = self.flow()
        pause = fx.captured(fx.pause_frame(), seq=3, at=T + 0.15, cursor=CursorState(True, (640, 360)))
        closed = make_confirmation(pause, profile(), 1, style=STYLE)
        self.assertEqual(closed.interface, Interface.PAUSE)
        self.assertEqual(self.decide(flow, confirmations=[flow[1][0], closed]), (False, ClickMotif.INTERFACE_CLOSED))

    def test_cursor_hidden_is_refused(self):
        observation, confirmations, target, cursor, prof = self.flow()
        flow = (observation, confirmations, target, CursorState(False, None), prof)
        self.assertEqual(self.decide(flow), (False, ClickMotif.CURSOR_HIDDEN))

    def test_unknown_title_is_refused(self):
        flow = self.flow(fixture_kwargs={"title": "Shop"}, second_kwargs={"title": "Shop"})
        self.assertEqual(self.decide(flow), (False, ClickMotif.PLUGIN_MENU_UNKNOWN))

    def test_unverified_slot_cannot_be_targeted(self):
        fixture = fx.menu_frame("chest27", cover_slot=1)
        reading = read(fixture, cursor=HIDDEN, contents=False)
        with self.assertRaises(Uncertain):
            click_target(reading, 1)  # cadre masqué par l'infobulle
        self.assertEqual(click_target(reading, 40).slot, 40)  # une case lointaine reste visable
        for bad in (-1, 99, "1", None):
            with self.assertRaises(Uncertain):
                click_target(reading, bad)
        with self.assertRaises(Uncertain):
            click_target(read(fx.pause_frame(), cursor=HIDDEN), 0)

    def test_confirmation_of_an_unreadable_frame_is_refused_later_by_the_policy(self):
        pause = fx.captured(fx.black_frame(), seq=3, at=T + 0.15)
        item = make_confirmation(pause, profile(), 1, style=STYLE)
        self.assertEqual(item.menu_fingerprint, "")
        self.assertEqual(item.slot_centers, ())
        with self.assertRaises(Uncertain):
            make_confirmation("trame", profile(), 1)

    def test_thumbnail_is_stable_and_sensitive(self):
        fixture = fx.menu_frame("chest27")
        rect = fixture.rects["slot_1"]
        same = fx.menu_frame("chest27")
        self.assertEqual(slot_thumbnail(fixture.frame, rect, 2), slot_thumbnail(same.frame, rect, 2))
        other = fx.menu_frame("chest27", slots=[None, ("minecraft:iron_ingot", 64)] + [None] * 61)
        self.assertNotEqual(slot_thumbnail(fixture.frame, rect, 2), slot_thumbnail(other.frame, rect, 2))
        with self.assertRaises(Uncertain):
            slot_thumbnail(fixture.frame, Rect(1270, 710, 36, 36), 2)

    def test_thumbnail_sees_the_hover_highlight(self):
        """Documente la limite : vignette de lecture (curseur garé) ≠ vignette survolée ; L7 doit comparer des trames
        survolées entre elles (la lecture du contenu se fait curseur garé, la garde du clic curseur sur la case)."""
        rect = fx.menu_frame("chest27").rects["slot_1"]
        parked = slot_thumbnail(fx.menu_frame("chest27").frame, rect, 2)
        hovered = slot_thumbnail(fx.menu_frame("chest27", hover_slot=1).frame, rect, 2)
        self.assertNotEqual(parked, hovered)


class TestHoveredSlotStrictReading(unittest.TestCase):
    """Lecture stricte de la seule case survolée (voile mesuré sur 1.20.6 : 0x80FFFFFF sur l'intérieur 16 x 16)."""

    FULL = [None, ("minecraft:coal", 16)] + [None] * 61

    def frames(self, slots=None, hovered_slots=None, **options):
        parked = fx.menu_frame("chest27", slots=slots)
        hovered = fx.menu_frame("chest27", slots=hovered_slots or slots, hover_slot=1, **options)
        return parked, hovered, parked.rects["slot_1"]

    def test_measured_veil_formula(self):
        grey = np.full((2, 2, 3), 139, dtype=np.uint8)
        self.assertEqual(set(veil_pixels(grey, 128).flatten().tolist()), {197})  # case vide mesurée : 139 -> 197
        self.assertEqual(set(veil_pixels(np.zeros((1, 1, 3), dtype=np.uint8), 128).flatten().tolist()), {128})
        self.assertEqual(set(veil_pixels(np.full((1, 1, 3), 255, dtype=np.uint8), 128).flatten().tolist()), {255})

    def test_occupied_hovered_slot_with_same_item_and_count_is_proven(self):
        parked, hovered, rect = self.frames(self.FULL)
        self.assertEqual(hovered_slot_thumbnail(hovered.frame, parked.frame, rect, 2),
                         slot_thumbnail(hovered.frame, rect, 2))

    def test_empty_hovered_slot_is_proven(self):
        parked = fx.menu_frame("chest27")
        hovered = fx.menu_frame("chest27", hover_slot=3)
        rect = parked.rects["slot_3"]
        self.assertEqual(hovered_slot_thumbnail(hovered.frame, parked.frame, rect, 2),
                         slot_thumbnail(hovered.frame, rect, 2))

    def test_tooltip_on_the_frame_of_the_slot_does_not_hide_the_interior(self):
        parked, hovered, rect = self.frames(self.FULL, tooltip=True)
        reading = read_interface(hovered.frame, profile(), captured_at=T, cursor=CursorState(True, rect.center),
                                 contents=False, style=STYLE)
        self.assertFalse(reading.layout.verified[1])  # le biseau de la case est recouvert : cadre non vérifié
        self.assertEqual(hovered_slot_thumbnail(hovered.frame, parked.frame, rect, 2),
                         slot_thumbnail(hovered.frame, rect, 2))
        self.assertEqual(hovered_target(reading, 1, "t").cell, rect)

    def test_different_count_or_item_is_refused(self):
        for other in (("minecraft:coal", 15), ("minecraft:iron_ingot", 16), ("minecraft:coal", 1)):
            parked, hovered, rect = self.frames(self.FULL, [None, other] + [None] * 61)
            with self.assertRaises(Uncertain):
                hovered_slot_thumbnail(hovered.frame, parked.frame, rect, 2)
        parked, hovered, rect = self.frames(self.FULL, [None] * 63)  # vidé entre-temps
        with self.assertRaises(Uncertain):
            hovered_slot_thumbnail(hovered.frame, parked.frame, rect, 2)

    def test_tooltip_over_the_interior_is_refused(self):
        for offset in ((-6, 0), (-12, 4), (-8, 6)):
            parked, hovered, rect = self.frames(self.FULL, tooltip=offset)
            with self.assertRaises(Uncertain):
                hovered_slot_thumbnail(hovered.frame, parked.frame, rect, 2)

    def test_a_frame_without_veil_is_refused(self):
        parked = fx.menu_frame("chest27", slots=self.FULL)
        rect = parked.rects["slot_1"]
        with self.assertRaises(Uncertain):
            hovered_slot_thumbnail(fx.menu_frame("chest27", slots=self.FULL).frame, parked.frame, rect, 2)
        # Un autre voile (opacité 100) ou le voile d'une autre case n'est pas celui de la case visée.
        with self.assertRaises(Uncertain):
            hovered_slot_thumbnail(fx.menu_frame("chest27", slots=self.FULL, hover_slot=2).frame, parked.frame, rect, 2)
        with self.assertRaises(Uncertain):
            hovered_slot_thumbnail(parked.frame, parked.frame, rect, 2, style=dataclasses.replace(STYLE, hover_alpha=1))

    def test_an_interior_the_veil_cannot_change_proves_nothing(self):
        white = fx.menu_frame("chest27")
        pixels = bytearray(white.frame.rgb)
        rect = white.rects["slot_1"]
        for y in range(rect.y + 2, rect.y + 34):
            start = (y * white.frame.width + rect.x + 2) * 3
            pixels[start:start + 96] = b"\xff" * 96
        frame = dataclasses.replace(white.frame, rgb=bytes(pixels))
        with self.assertRaises(Uncertain):
            hovered_slot_thumbnail(frame, frame, rect, 2)

    def test_invalid_frames_are_refused(self):
        parked, hovered, rect = self.frames(self.FULL)
        small = fx.menu_frame("chest27", 2, 1000, 600).frame
        with self.assertRaises(Uncertain):
            hovered_slot_thumbnail(hovered.frame, small, rect, 2)
        with self.assertRaises(Uncertain):
            hovered_slot_thumbnail(hovered.frame, parked.frame, Rect(1270, 710, 36, 36), 2)
        with self.assertRaises(Uncertain):
            MenuStyle(hover_alpha=0)


class TestCarriedStackStrictReading(unittest.TestCase):
    """Case survolée sous une pile portée (pose) : voile sous la pile, pile lue sur la référence garée, case vide."""

    COAL = ("minecraft:coal", 16)
    SLOT = 3

    def frames(self, *, slots=None, hovered_slots=None, parked_carried=COAL, carried=COAL, offset=(0, 0), **options):
        park = fx.menu_frame("chest27").truth["park"]
        parked = fx.menu_frame("chest27", slots=slots, cursor=park, carried=parked_carried)
        rect = parked.rects[f"slot_{self.SLOT}"]
        pointer = (rect.center[0] + offset[0] * 2, rect.center[1] + offset[1] * 2)
        hovered = fx.menu_frame("chest27", slots=hovered_slots or slots, hover_slot=self.SLOT, cursor=pointer,
                                carried=carried, **options)
        return parked, hovered, rect, park, pointer

    def proof(self, **kwargs):
        parked, hovered, rect, park, pointer = self.frames(**kwargs)
        return hovered_slot_thumbnail(hovered.frame, parked.frame, rect, 2, carried=(park, pointer)), hovered, rect

    def refuses(self, **kwargs):
        with self.assertRaises(Uncertain):
            self.proof(**kwargs)

    def test_the_fixture_matches_the_measured_composition(self):
        """Voile sous la pile portée, pile au pointeur, coins de la vignette transparents : la case montre les deux."""
        parked, hovered, rect, park, pointer = self.frames()
        inner = hovered.frame.rgb
        width = hovered.frame.width
        corner = (rect.y + 2) * width * 3 + (rect.x + 2) * 3
        self.assertEqual(tuple(inner[corner:corner + 3]), fx.HOVER_FILL)  # coin transparent : voile sur le remplissage
        middle = (rect.y + 18) * width * 3 + (rect.x + 18) * 3
        self.assertNotEqual(tuple(inner[middle:middle + 3]), fx.HOVER_FILL)  # pile au-dessus

    def test_a_carried_stack_over_an_empty_hovered_slot_is_proven(self):
        thumbnail, hovered, rect = self.proof()
        self.assertEqual(thumbnail, slot_thumbnail(hovered.frame, rect, 2))

    def test_the_strict_proof_without_a_carried_stack_refuses_the_same_frames(self):
        parked, hovered, rect, _, _ = self.frames()
        with self.assertRaises(Uncertain):
            hovered_slot_thumbnail(hovered.frame, parked.frame, rect, 2)

    def test_the_carried_stack_must_be_exactly_the_one_read_on_the_reference(self):
        for other in (("minecraft:coal", 15), ("minecraft:coal", 1), ("minecraft:iron_ingot", 16)):
            self.refuses(carried=other)

    def test_a_stack_that_is_not_carried_on_the_hovered_frame_is_refused(self):
        self.refuses(carried=None)

    def test_a_reference_without_a_carried_stack_is_refused(self):
        self.refuses(parked_carried=None)

    def test_an_occupied_target_slot_is_refused(self):
        slots = [None] * 3 + [("minecraft:coal", 16)] + [None] * 59
        self.refuses(slots=slots)
        self.refuses(slots=[None] * 3 + [("minecraft:iron_ingot", 5)] + [None] * 59)

    def test_a_target_slot_emptied_or_filled_meanwhile_is_refused(self):
        self.refuses(hovered_slots=[None] * 3 + [("minecraft:coal", 3)] + [None] * 59)

    def test_a_hovered_frame_without_veil_is_refused(self):
        parked, _, rect, park, pointer = self.frames()
        plain = fx.menu_frame("chest27", cursor=pointer, carried=self.COAL)
        with self.assertRaises(Uncertain):
            hovered_slot_thumbnail(plain.frame, parked.frame, rect, 2, carried=(park, pointer))

    def test_the_veil_of_another_slot_is_not_the_target_s(self):
        parked, _, rect, park, pointer = self.frames()
        other = fx.menu_frame("chest27", hover_slot=4, cursor=pointer, carried=self.COAL)
        with self.assertRaises(Uncertain):
            hovered_slot_thumbnail(other.frame, parked.frame, rect, 2, carried=(park, pointer))

    def test_a_veil_hidden_by_the_stack_proves_nothing(self):
        with unittest.mock.patch("minecraftia.screen_menus.CARRIED_MIN_VEIL_CELLS", 200):
            self.refuses()

    def test_a_tooltip_or_any_overlay_on_the_interior_is_refused(self):
        for offset in ((-6, 0), (-12, 4), (-8, 6)):
            self.refuses(tooltip=offset)

    def test_the_pointer_decides_where_the_stack_is(self):
        # Pile dessinée un px GUI à droite du pointeur lu : toléré (écart de qualification) ; deux : refusé.
        parked, hovered, rect, park, pointer = self.frames(offset=(1, 0))
        shifted = (pointer[0] - 2, pointer[1])
        self.assertTrue(hovered_slot_thumbnail(hovered.frame, parked.frame, rect, 2, carried=(park, shifted)))
        with self.assertRaises(Uncertain):
            carried_slot_thumbnail(hovered.frame, parked.frame, rect, 2, park, shifted, tolerance=0)
        far = (pointer[0] - 8, pointer[1])
        with self.assertRaises(Uncertain):
            hovered_slot_thumbnail(hovered.frame, parked.frame, rect, 2, carried=(park, far))

    def test_the_pointer_far_from_the_slot_is_refused(self):
        parked, hovered, rect, park, pointer = self.frames()
        for away in ((pointer[0] + 120, pointer[1]), (pointer[0], pointer[1] + 200), (10, 10)):
            with self.assertRaises(Uncertain):
                hovered_slot_thumbnail(hovered.frame, parked.frame, rect, 2, carried=(park, away))

    def test_a_parked_stack_that_touches_the_slot_or_the_hovered_stack_is_refused(self):
        parked, hovered, rect, _, pointer = self.frames()
        with self.assertRaises(Uncertain):
            hovered_slot_thumbnail(hovered.frame, parked.frame, rect, 2, carried=(pointer, pointer))
        with self.assertRaises(Uncertain):
            hovered_slot_thumbnail(hovered.frame, parked.frame, rect, 2,
                                   carried=((pointer[0] - 20, pointer[1]), pointer))

    def test_invalid_positions_and_tolerance_are_refused(self):
        parked, hovered, rect, park, pointer = self.frames()
        for bad in (None, (1.5, 2), (1,), "xy", (park[0], True)):
            with self.assertRaises(Uncertain):
                hovered_slot_thumbnail(hovered.frame, parked.frame, rect, 2, carried=(bad, pointer))
            with self.assertRaises(Uncertain):
                hovered_slot_thumbnail(hovered.frame, parked.frame, rect, 2, carried=(park, bad))
        for tolerance in (-1, 3, 1.0, True):
            with self.assertRaises(Uncertain):
                carried_slot_thumbnail(hovered.frame, parked.frame, rect, 2, park, pointer, tolerance=tolerance)

    def test_an_altered_pixel_of_the_slot_is_refused(self):
        parked, hovered, rect, park, pointer = self.frames()
        pixels = bytearray(hovered.frame.rgb)
        start = ((rect.y + 3) * hovered.frame.width + rect.x + 3) * 3  # coin transparent : voile seul
        pixels[start] ^= 1
        altered = dataclasses.replace(hovered.frame, rgb=bytes(pixels))
        with self.assertRaises(Uncertain):
            hovered_slot_thumbnail(altered, parked.frame, rect, 2, carried=(park, pointer))

    def test_a_carried_stack_changes_nothing_for_the_take_path(self):
        parked = fx.menu_frame("chest27", slots=TestHoveredSlotStrictReading.FULL)
        hovered = fx.menu_frame("chest27", slots=TestHoveredSlotStrictReading.FULL, hover_slot=1)
        rect = parked.rects["slot_1"]
        self.assertEqual(hovered_slot_thumbnail(hovered.frame, parked.frame, rect, 2, carried=None),
                         slot_thumbnail(hovered.frame, rect, 2))


class TestPerformance(unittest.TestCase):
    def test_double_chest_full_read_at_1080p(self):
        fixture = fx.menu_frame("chest54", 3, 1920, 1080, slots=full_stacks() + [None] * 27)
        read(fixture)
        start = time.perf_counter()
        runs = 5
        for _ in range(runs):
            reading = read(fixture)
        elapsed = (time.perf_counter() - start) / runs
        print(f"\n[mesure] lecture complète d'un coffre double à 1920x1080 : {elapsed * 1000:.0f} ms")
        self.assertEqual(reading.interface.value, Interface.CHEST)
        self.assertLess(elapsed, 2.0)


if __name__ == "__main__":
    unittest.main()
