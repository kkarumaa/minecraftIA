import sys
import time
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import screen_fixtures as fx
from minecraftia.screen_contracts import Rect
from minecraftia.screen_layout import (
    DEFAULT_TEMPLATES,
    GUI_PITCH,
    MeasuredLayout,
    SlotSpec,
    SlotStyle,
    chest_template,
    lattice_frames,
    measure_layout,
    slot_frames,
)
from minecraftia.screen_observation import Interface
from minecraftia.screen_reading import LayoutModel
from minecraftia.state import Uncertain

STYLE = SlotStyle(overdraw=(fx.SHADOW,))  # l'ombre fictive de la quantité recouvre le bas et la droite des cases


def painted(fixture, *rects, color=fx.TOOLTIP):
    """Copie de la trame où ``rects`` sont recouverts d'un aplat (infobulle, objet porté…)."""
    canvas = fx.Canvas(fixture.frame.width, fixture.frame.height)
    canvas.pixels = bytearray(fixture.frame.rgb)
    for rect in rects:
        canvas.rect(rect.x, rect.y, rect.width, rect.height, color)
    return canvas.freeze()


def measure(frame, scale, **options):
    options.setdefault("style", STYLE)
    return measure_layout(frame, scale, **options)


def truth_rects(fixture):
    count = fixture.truth["container"] + 36 if "container" in fixture.truth else len(fixture.truth["slots"])
    return [fixture.rects[f"slot_{i}"] for i in range(count)]


class TestSlotFrames(unittest.TestCase):
    def test_every_frame_is_found_at_each_scale(self):
        for kind, scale, size in (("chest27", 1, (854, 480)), ("chest27", 2, (1280, 720)),
                                  ("chest54", 3, (1920, 1080)), ("furnace", 2, (1280, 720))):
            with self.subTest(kind=kind, scale=scale):
                fixture = fx.menu_frame(kind, scale, *size)
                found = slot_frames(fixture.frame, scale, STYLE)
                self.assertEqual(sorted(found), sorted((r.x, r.y) for r in truth_rects(fixture)))

    def test_quantity_text_over_the_bevel_does_not_hide_the_frame(self):
        fixture = fx.menu_frame("chest27")  # des piles de 64 et 12 : l'ombre recouvre bas et droite de la case
        self.assertEqual(len(slot_frames(fixture.frame, 2, STYLE)), 63)
        self.assertLess(len(slot_frames(fixture.frame, 2, SlotStyle(overdraw=())) ), 63)

    def test_native_quantity_colors_can_overdraw_the_light_edges(self):
        scale = 2
        fixture = fx.menu_frame("chest27", scale, slots=[None] * 63)
        slot = fixture.rects["slot_0"]
        frame = painted(fixture, Rect(slot.right - scale, slot.bottom - 3 * scale, scale, scale), color=(252,) * 3)
        fixture = fx.Fixture(fixture.name, frame, scale, fixture.truth, fixture.rects)
        frame = painted(fixture, Rect(slot.right - 3 * scale, slot.bottom - scale, scale, scale), color=(62,) * 3)
        self.assertIn((slot.x, slot.y), slot_frames(frame, scale))
        self.assertNotIn((slot.x, slot.y), slot_frames(frame, scale, SlotStyle(overdraw=())))

    def test_legacy_chest_fixtures_with_unaligned_origin(self):
        fixture = fx.chest_variants()["chest_54_s3"]
        self.assertEqual(sorted(slot_frames(fixture.frame, 3, STYLE)),
                         sorted((r.x, r.y) for r in truth_rects(fixture)))

    def test_nothing_in_other_screens(self):
        for frame in (fx.pause_frame().frame, fx.death_frame().frame, fx.chat_frame().frame, fx.black_frame().frame):
            self.assertEqual(slot_frames(frame, 2, STYLE), ())

    def test_hotbar_hud_is_not_a_lattice(self):
        fixture = fx.hud_frame(hotbar=[("minecraft:torch", 1)] * 9)
        frames = slot_frames(fixture.frame, 2, STYLE)
        self.assertEqual(len(frames), 10)  # 9 cases et la main secondaire, au pas de 20
        self.assertEqual(lattice_frames(frames, 2), ())

    def test_wrong_scale_finds_nothing(self):
        fixture = fx.menu_frame("chest27", 2)
        self.assertEqual(slot_frames(fixture.frame, 3, STYLE), ())

    def test_frame_smaller_than_a_slot(self):
        self.assertEqual(slot_frames(fx.Canvas(20, 20).freeze(), 2, STYLE), ())

    def test_invalid_input_raises(self):
        with self.assertRaises(Uncertain):
            slot_frames(fx.menu_frame("chest27").frame, 0, STYLE)
        with self.assertRaises(Uncertain):
            slot_frames(fx.FakeFrame(10, 10, b"short"), 2, STYLE)

    def test_pack_colors_are_a_parameter_not_a_constant(self):
        fixture = fx.menu_frame("chest27")
        pixels = np.frombuffer(fixture.frame.rgb, dtype=np.uint8).reshape(720, 1280, 3).copy()
        pixels[(pixels == fx.SLOT_DARK).all(axis=2)] = (60, 50, 58)
        recolored = fx.FakeFrame(1280, 720, pixels.tobytes())
        self.assertEqual(len(slot_frames(recolored, 2, STYLE)), 0)
        pack = SlotStyle(dark=(60, 50, 58), overdraw=(fx.SHADOW,))
        self.assertEqual(len(slot_frames(recolored, 2, pack)), 63)
        close = SlotStyle(dark=(58, 52, 56), overdraw=(fx.SHADOW,), tolerance=4)
        self.assertEqual(len(slot_frames(recolored, 2, close)), 63)

    def test_invalid_style_rejected(self):
        for changes in ({"dark": (1, 2)}, {"tolerance": 99}, {"hover": (300, 0, 0)}, {"overdraw": [(1, 2, 3)]}):
            with self.assertRaises(Uncertain):
                SlotStyle(**changes)


class TestMeasureLayout(unittest.TestCase):
    def test_every_type_matches_the_independent_fixture_geometry(self):
        """Les décalages de ``screen_layout`` et ceux des fixtures sont écrits séparément : ils doivent coïncider."""
        cases = {"chest27": Interface.CHEST, "chest54": Interface.CHEST, "inventory": Interface.INVENTORY,
                 "crafting": Interface.CRAFTING, "furnace": Interface.FURNACE}
        for kind, interface in cases.items():
            for scale, size in ((1, (854, 480)), (2, (1280, 720)), (3, (1920, 1080))):
                if kind == "chest54" and scale == 1:
                    size = (854, 480)  # 6 rangées de 18 px + 114 : tient dans 480
                with self.subTest(kind=kind, scale=scale):
                    fixture = fx.menu_frame(kind, scale, *size)
                    result = measure(fixture.frame, scale)
                    self.assertEqual(result.reason, "ok")
                    layout = result.layout
                    self.assertEqual(layout.kind, interface)
                    self.assertEqual(list(layout.slots), truth_rects(fixture))
                    self.assertEqual(tuple(r.center for r in layout.slots), fixture.truth["centers"])
                    self.assertEqual(layout.unverified, ())
                    self.assertEqual(layout.region("gui"), fixture.rects["gui"])

    def test_slot_order_is_container_first_then_36_player_slots(self):
        for template in DEFAULT_TEMPLATES:
            self.assertEqual(len(template.slots) - template.container_size, 36)
            roles = [s.role for s in template.slots[template.container_size:]]
            self.assertEqual(roles, ["main"] * 27 + ["hotbar"] * 9)
        self.assertEqual([t.container_size for t in DEFAULT_TEMPLATES], [27, 54, 10, 10, 3])

    def test_chest_sizes_match_the_engine_contract(self):
        self.assertEqual(measure(fx.menu_frame("chest27").frame, 2).layout.container_size, 27)
        self.assertEqual(measure(fx.menu_frame("chest54", 3, 1920, 1080).frame, 3).layout.container_size, 54)

    def test_layout_model_protocol(self):
        fixture = fx.menu_frame("chest27")
        layout = measure(fixture.frame, 2).layout
        self.assertIsInstance(layout, MeasuredLayout)
        self.assertEqual((layout.scale, layout.size), (2, (1280, 720)))
        self.assertEqual(len(layout.slot_rects(Interface.CHEST)), 63)
        self.assertEqual(layout.slot_rects(Interface.FURNACE), ())
        self.assertIsNone(layout.region("nothing"))
        self.assertEqual(layout.region("title").x, fixture.rects["title"].x)
        for name in ("scale", "size", "region", "slot_rects"):
            self.assertTrue(hasattr(LayoutModel, name))

    def test_furnace_exposes_its_arrow(self):
        fixture = fx.furnace_frame(0.5)
        self.assertEqual(measure(fixture.frame, 2).layout.region("arrow"), fixture.rects["arrow"])
        self.assertIsNone(measure(fx.menu_frame("chest27").frame, 2).layout.region("arrow"))

    def test_parking_zone_is_clean_panel_inside_the_gui(self):
        for kind in ("chest27", "chest54", "inventory", "crafting", "furnace"):
            with self.subTest(kind=kind):
                fixture = fx.menu_frame(kind, 2, 1280, 720 if kind != "chest54" else 800)
                layout = measure(fixture.frame, 2).layout
                park = layout.region("park")
                self.assertTrue(layout.region("gui").contains((park.x, park.y)))
                self.assertTrue(layout.region("gui").contains((park.right - 1, park.bottom - 1)))
                self.assertEqual(park.center, fixture.truth["park"])
                block = np.frombuffer(fixture.frame.rgb, dtype=np.uint8).reshape(
                    fixture.frame.height, fixture.frame.width, 3)[park.y:park.bottom, park.x:park.right]
                self.assertTrue((block == fx.PANEL).all())

    def test_covered_slots_are_unverified_never_dropped(self):
        fixture = fx.menu_frame("chest27", cover_slot=1)
        layout = measure(fixture.frame, 2).layout
        self.assertEqual(layout.kind, Interface.CHEST)
        self.assertEqual(len(layout.slots), 63)
        cover = Rect(fixture.rects["slot_1"].x - 4, fixture.rects["slot_1"].y - 4, 180, 48)
        touched = {i for i, r in enumerate(truth_rects(fixture))
                   if r.x < cover.right and cover.x < r.right and r.y < cover.bottom and cover.y < r.bottom}
        self.assertTrue(touched >= set(layout.unverified) >= {1, 2, 3, 4})
        self.assertEqual(tuple(r.center for r in layout.slots), fixture.truth["centers"])

    def test_missing_first_column_does_not_shift_the_chest_anchor(self):
        for kind, scale, size in (("chest27", 2, (1280, 720)), ("chest54", 3, (1501, 983))):
            with self.subTest(kind=kind, scale=scale):
                fixture = fx.menu_frame(kind, scale, *size)
                column = tuple(range(0, len(fixture.truth["slots"]), 9))
                frame = painted(fixture, *(fixture.rects[f"slot_{i}"] for i in column), color=fx.PANEL)
                result = measure(frame, scale)
                self.assertEqual(result.reason, "ok")
                self.assertEqual(result.layout.unverified, column)
                self.assertEqual(tuple(rect.center for rect in result.layout.slots), fixture.truth["centers"])

    def test_chest_without_visible_side_edge_refuses_the_anchor(self):
        fixture = fx.menu_frame("chest27")
        gui = fixture.rects["gui"]
        frame = painted(fixture, Rect(gui.right, gui.y, 36, 24), color=fx.PANEL)
        result = measure(frame, fixture.scale)
        self.assertIsNone(result.layout)
        self.assertEqual(result.reason, "panel_mismatch")

    def test_chest_with_partially_covered_header_uses_the_intact_side_below(self):
        scale = 2
        for kind in ("chest27", "chest54"):
            fixture = fx.menu_frame(kind, scale, 1280, 800)
            gui = fixture.rects["gui"]
            for side, x, slot_index in (("left", gui.x + 5 * scale, 0), ("right", gui.right - 27 * scale, 8)):
                with self.subTest(kind=kind, side=side):
                    cover = Rect(x, gui.y + 4 * scale, 22 * scale, 24 * scale)
                    result = measure(painted(fixture, cover), scale)
                    self.assertEqual(result.reason, "ok")
                    self.assertEqual(tuple(rect.center for rect in result.layout.slots), fixture.truth["centers"])
                    self.assertFalse(result.layout.verified[slot_index])

    def test_chest_with_covered_side_probes_never_substitutes_a_shifted_anchor(self):
        scale = 2
        for kind in ("chest27", "chest54"):
            fixture = fx.menu_frame(kind, scale, 1280, 800)
            gui = fixture.rects["gui"]
            for side, x, column in (("left", gui.x + 5 * scale, 0), ("right", gui.right - 7 * scale, 8)):
                with self.subTest(kind=kind, side=side):
                    missing = tuple(fixture.rects[f"slot_{i}"] for i in range(column, len(fixture.truth["slots"]), 9))
                    cleared = painted(fixture, *missing, color=fx.PANEL)
                    altered = fx.Fixture(fixture.name, cleared, scale, fixture.truth, fixture.rects)
                    cover = Rect(x, gui.y + 4 * scale, 2 * scale, 32 * scale)
                    result = measure(painted(altered, cover), scale)
                    self.assertIsNone(result.layout)
                    self.assertEqual(result.reason, "panel_mismatch")

    def test_output_slot_without_standard_frame_is_still_measured(self):
        fixture = fx.menu_frame("crafting", plain_output=True)
        layout = measure(fixture.frame, 2).layout
        self.assertEqual(layout.kind, Interface.CRAFTING)
        self.assertEqual(layout.unverified, ())
        self.assertEqual(layout.matched, layout.expected)

    def test_double_chest_with_covered_top_is_not_taken_for_a_simple_one(self):
        fixture = fx.menu_frame("chest54", 2, 1280, 800)
        gui = fixture.rects["gui"]
        first_lower = fixture.rects["slot_27"]
        frame = painted(fixture, Rect(gui.x, gui.y, gui.width, first_lower.y - gui.y))
        result = measure(frame, 2)
        self.assertIsNone(result.layout)  # fond interrompu : ni coffre simple ni double

    def test_simple_chest_is_not_taken_for_a_double_one(self):
        layout = measure(fx.menu_frame("chest27", 2, 1280, 800).frame, 2).layout
        self.assertEqual(layout.template.name, "chest27")

    def test_container_fully_covered_gives_no_guess(self):
        fixture = fx.menu_frame("chest27")
        gui, last_row = fixture.rects["gui"], fixture.rects["slot_26"]
        frame = painted(fixture, Rect(gui.x, gui.y + 20, gui.width, last_row.bottom - gui.y - 20))
        result = measure(frame, 2)
        self.assertIsNone(result.layout)
        self.assertEqual(result.reason, "no_template")  # un réseau de cases subsiste, rien ne distingue le type

    def test_non_standard_grid_is_not_standard(self):
        fixture = fx.menu_frame("chest27")  # inventaire standard + conteneur 3x3 (distributeur) en lieu de 3x9
        gui = fixture.rects["gui"]
        canvas = fx.Canvas(1280, 720)
        canvas.pixels = bytearray(fixture.frame.rgb)
        canvas.rect(gui.x, gui.y + 16 * 2, gui.width, 18 * 2 * 3 + 4, fx.PANEL)
        for r in range(3):
            for c in range(3):
                fx.draw_slot(canvas, gui.x + (62 + 18 * c) * 2, gui.y + (18 + 18 * r) * 2, 2)
        result = measure(canvas.freeze(), 2)
        self.assertIsNone(result.layout)
        self.assertEqual(result.reason, "no_template")
        self.assertGreaterEqual(result.lattice, 9)

    def test_other_screens_have_no_slot_frames(self):
        for fixture in (fx.pause_frame(), fx.death_frame(), fx.chat_frame(), fx.bed_frame(), fx.hud_frame()):
            result = measure(fixture.frame, 2)
            self.assertIsNone(result.layout)
            self.assertEqual(result.reason, "no_slot_frames", fixture.name)

    def test_gui_partly_outside_the_window_is_refused(self):
        fixture = fx.menu_frame("chest54", 2, 1280, 720)  # 6 rangées : 222 px GUI de haut, 360 disponibles : tient
        self.assertIsNotNone(measure(fixture.frame, 2).layout)
        small = fx.menu_frame("chest27", 2, 400, 300)
        self.assertIsNone(measure(small.frame, 2).layout)  # fond de 352 px de large dans 400 : tient seul ?

    def test_lookalike_only_with_player_inventory_is_ambiguous_or_unknown(self):
        fixture = fx.menu_frame("furnace")
        gui = fixture.rects["gui"]
        cover = Rect(gui.x, gui.y, gui.width, fixture.rects["slot_3"].y - gui.y - 4)
        result = measure(painted(fixture, cover), 2)
        self.assertIsNone(result.layout)

    def test_deterministic_and_does_not_modify_the_frame(self):
        fixture = fx.menu_frame("chest54", 3, 1920, 1080)
        before = bytes(fixture.frame.rgb)
        first, second = measure(fixture.frame, 3), measure(fixture.frame, 3)
        self.assertEqual(first, second)
        self.assertEqual(bytes(fixture.frame.rgb), before)

    def test_custom_template_is_honored(self):
        odd = chest_template(3, gap=10)
        result = measure(fx.menu_frame("chest27").frame, 2, templates=(odd,))
        self.assertIsNone(result.layout)  # un autre écart entre blocs : disposition non reconnue
        self.assertEqual(odd.gui[3], 101 + GUI_PITCH * 3 + 10)

    def test_invalid_template_rejected(self):
        from minecraftia.screen_layout import MenuTemplate
        with self.assertRaises(Uncertain):
            MenuTemplate("x", Interface.CHEST, (SlotSpec(0, 0),), (0, 0, 1, 1), (0, 0, 1))

    def test_double_chest_read_time_at_1080p(self):
        fixture = fx.menu_frame("chest54", 3, 1920, 1080)
        measure(fixture.frame, 3)
        start = time.perf_counter()
        for _ in range(5):
            measure(fixture.frame, 3)
        elapsed = (time.perf_counter() - start) / 5
        print(f"\n[mesure] géométrie d'un coffre double à 1920x1080 : {elapsed * 1000:.0f} ms")
        self.assertLess(elapsed, 1.0)


if __name__ == "__main__":
    unittest.main()
