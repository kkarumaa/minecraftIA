"""Propriétés d'état du bloc visé lues dans F3 (``target_state``, QP2b) : lecture complète, lecture réduite de la
pose et suivi de la pose de ``ScreenControl``. Trames synthétiques seulement ; aucune entrée."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_screen_f3 as tf3
import test_screen_track as tst
from minecraftia.screen_f3 import F3_STYLE, MAX_STATE_ROWS, target_state_lines
from minecraftia.screen_observation import NOT_READ, Quality
from minecraftia.screen_track import track_layout

RED, GREEN = tf3.RED, tf3.GREEN
DOOR_PROPS = ["facing: north", "half: lower", "hinge: left", [("open: ", None), ("false", RED)],
              [("powered: ", None), ("false", RED)]]
DOOR_STATE = {"facing": "north", "half": "lower", "hinge": "left", "open": "false", "powered": "false"}
TAGS = ["#minecraft:wooden_doors", "#minecraft:doors", "#minecraft:mineable/axe"]


def vanilla_right(ident="minecraft:oak_door", props=DOOR_PROPS, tail=TAGS):
    return tf3.VANILLA_RIGHT[:12] + [ident] + list(props) + list(tail)


def full_read(right, **options):
    return tf3.vanilla_read(tf3.vanilla_frame(tf3.VANILLA_LEFT, right, underline=tf3.UNDERLINED, **options))


class FullReadTests(unittest.TestCase):
    def test_the_measured_capture_layout_gives_the_grass_state(self):
        reading = full_read(tf3.VANILLA_RIGHT)
        self.assertTrue(reading.target_state.ok)
        self.assertEqual(reading.target_state.value, {"snowy": "false"})
        self.assertEqual(reading.problems, ())  # aucune ligne existante ne change de sens

    def test_door_properties_with_red_booleans(self):
        reading = full_read(vanilla_right())
        self.assertEqual(reading.target_state.value, DOOR_STATE)
        self.assertEqual(reading.target_block.value, (-5, -61, 11))

    def test_green_true_is_read_by_its_text_with_the_estimated_color(self):
        props = DOOR_PROPS[:3] + [[("open: ", None), ("true", GREEN)], DOOR_PROPS[4]]
        reading = full_read(vanilla_right(props=props))
        self.assertEqual(reading.target_state.value["open"], "true")
        self.assertIn(GREEN, F3_STYLE.accents)

    def test_an_unrecognized_color_leaves_the_state_unknown_never_guessed(self):
        props = DOOR_PROPS[:3] + [[("open: ", None), ("true", (90, 235, 90))], DOOR_PROPS[4]]
        reading = full_read(vanilla_right(props=props))
        self.assertFalse(reading.target_state.ok)
        self.assertIs(reading.target_state.quality, Quality.UNREADABLE)
        self.assertTrue(reading.target_block.ok)  # le reste de la lecture est inchangé

    def test_no_property_and_no_tag_is_an_empty_state_only_when_nothing_is_hidden(self):
        reading = full_read(vanilla_right("minecraft:enchanting_table", props=(), tail=()))
        self.assertEqual(reading.target_state.value, {})
        hidden = full_read(vanilla_right("minecraft:enchanting_table", props=(), tail=()),
                           toast=(1888 - 640, 0, 640, 128))
        self.assertFalse(hidden.target_state.ok)

    def test_a_missing_property_line_breaks_the_list(self):
        props = DOOR_PROPS[:2] + [None] + DOOR_PROPS[3:]
        reading = full_read(vanilla_right(props=props))
        self.assertFalse(reading.target_state.ok)

    def test_without_targeted_block_the_state_is_unknown(self):
        reading = full_read(tf3.VANILLA_RIGHT[:11])
        self.assertFalse(reading.target_state.ok)


class LinesTests(unittest.TestCase):
    FMT = tf3.F3Format()

    def lines(self, texts, **options):
        return target_state_lines({("right", slot): text for slot, text in enumerate(texts)}, self.FMT, "right", 0,
                                  **options)

    def test_rules(self):
        self.assertEqual(self.lines(["id", "a: b", "#m:t"]), ({"a": "b"}, None))
        self.assertEqual(self.lines(["id", "a: b"], end_blank_ok=True), ({"a": "b"}, None))
        self.assertIsNone(self.lines(["id", "a: b"])[0])  # rangée vide sans preuve qu'elle l'est
        self.assertIsNone(self.lines(["id", "a: b", "open:"])[0])  # valeur tronquée : fin non établie
        self.assertIsNone(self.lines(["id", "a: b", None, "c: d"], end_blank_ok=True)[0])  # trou dans la liste
        self.assertIsNone(self.lines(["id", "a: b", "a: c", "#m:t"])[0])  # en double
        self.assertEqual(self.lines(["id", "a: b", "c: d", "#m:t"], rows=2), ({"a": "b", "c": "d"}, None))
        self.assertIsNone(self.lines(["id", "a: b", "c: d", "#m:t"], rows=1)[0])  # une propriété de plus
        self.assertIsNone(self.lines(["id", "a: b", "#m:t"], rows=2)[0])  # une propriété de moins
        many = ["id"] + [f"p{i}: v" for i in range(MAX_STATE_ROWS + 1)] + ["#m:t"]
        self.assertIsNone(self.lines(many)[0])


RIGHT = [None, None, "Display: 1280x720", None, "Targeted Block: 12, 65, -10", "minecraft:oak_door", "facing: north",
         "half: lower", "hinge: left", "open: false", "powered: false", "#minecraft:doors"]


class TrackTests(unittest.TestCase):
    def calibrate(self, full, **options):
        reader = tst.TemplateGlyphReader(tst.FONT, 2, style=tst.STYLE)
        texts = tst.scan_f3(full, reader, tst.DEFAULT_GEOMETRY, tst.T).texts
        return track_layout(texts, (full.width, full.height), 2, **options)

    def test_by_default_the_band_and_the_reading_are_unchanged(self):
        full = tst.frame(right=RIGHT)
        layout = self.calibrate(full)
        self.assertIsNone(layout.state_rows)
        self.assertEqual(layout.last_slot, 5)
        reading = tst.track(tst.band(full, layout), layout)
        self.assertEqual(reading.target_id.value, "minecraft:oak_door")
        self.assertFalse(reading.target_state.ok)
        self.assertIs(reading.target_state, NOT_READ)
        self.assertNotIn("target_state", reading.to_dict())

    def test_the_place_band_reads_the_properties_and_their_end(self):
        full = tst.frame(right=RIGHT)
        layout = self.calibrate(full, target_state=True)
        self.assertEqual(layout.state_rows, 5)
        self.assertEqual(layout.last_slot, 11)  # cinq propriétés et la ligne de tag
        reading = tst.track(tst.band(full, layout), layout)
        self.assertTrue(reading.usable)
        self.assertEqual(reading.target_state.value, DOOR_STATE)

    def test_a_block_with_other_properties_in_the_same_band_is_unknown(self):
        layout = self.calibrate(tst.frame(right=RIGHT), target_state=True)
        for right in (RIGHT[:9] + ["#minecraft:doors"],  # moins de propriétés
                      RIGHT[:11] + ["waterlogged: false", "#minecraft:doors"],  # une de plus
                      RIGHT[:9] + ["open:", "powered: false", "#minecraft:doors"]):  # valeur perdue
            with self.subTest(right=right):
                reading = tst.track(tst.band(tst.frame(right=right), layout), layout)
                self.assertTrue(reading.target_id.ok)
                self.assertFalse(reading.target_state.ok)

    def test_an_empty_state_ends_on_a_blank_row(self):
        right = RIGHT[:5] + ["minecraft:enchanting_table"]
        full = tst.frame(right=right)
        layout = self.calibrate(full, target_state=True)
        self.assertEqual(layout.state_rows, 0)
        self.assertEqual(tst.track(tst.band(full, layout), layout).target_state.value, {})

    def test_a_band_that_would_leave_the_window_keeps_no_state(self):
        full = tst.frame(right=RIGHT, height=200)
        layout = self.calibrate(full, target_state=True)
        self.assertIsNone(layout.state_rows)
        self.assertEqual(layout.last_slot, 5)


class PlaceTrackerTests(unittest.TestCase):
    def test_the_place_track_reads_properties_without_touching_the_shared_tracker(self):
        from runtime.screen_control import ScreenControl

        control = ScreenControl.__new__(ScreenControl)
        control.__dict__.update(observer=tst._Observer(tst.frame(right=RIGHT)), _tracker=None)
        reading = control._place_track()
        self.assertEqual(reading.target_state.value, DOOR_STATE)
        self.assertIsNone(control._tracker)
        again = control._place_track()  # nouvel étalonnage à chaque lecture de la pose
        self.assertEqual(control._place_tracker.calibrations, 2)
        self.assertEqual(again.target_state.value, DOOR_STATE)

    def test_the_place_block_conversion_keeps_only_a_validated_state(self):
        from minecraftia import block_place as bp

        reading = tst.track(*self._band())
        self.assertEqual(bp._read_track(lambda: reading).state, DOOR_STATE)
        stripped = SimpleNamespace(**{name: getattr(reading, name) for name in
                                      ("position", "yaw", "pitch", "target_block", "target_id")})
        self.assertIsNone(bp._read_track(lambda: stripped).state)  # lecture sans le champ : inconnu

    def _band(self):
        full = tst.frame(right=RIGHT)
        layout = TrackTests.calibrate(None, full, target_state=True)
        return tst.band(full, layout), layout


if __name__ == "__main__":
    unittest.main()
