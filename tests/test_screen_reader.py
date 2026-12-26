import dataclasses
import json
import sys
import time
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import screen_fixtures as fx
from minecraftia.screen_contracts import CursorState, Rect
from minecraftia.screen_f3 import DEFAULT_FORMAT, F3_STYLE, F3State
from minecraftia.screen_icons import IconGeometry
from minecraftia.screen_identity import CompositeIconReader
from minecraftia.screen_menus import read_interface
from minecraftia.screen_observation import Field, Interface, Quality, ScreenUncertain, Source
from minecraftia.screen_policy import (
    CapabilityReason,
    ClickMotif,
    ScreenPolicy,
    capability_mask,
    click_permission,
)
from minecraftia.screen_reader import (
    ChestStateFormat,
    HudStyle,
    ReaderConfig,
    chest_partner,
    click_target_with_parked,
    cursor_reach,
    hovered_confirmation,
    parked_confirmation,
    read_hud,
    read_screen,
)
from minecraftia.state import Uncertain
from test_screen_templates import COAL, TORCH, build, catalog

T = 100.0
PROFILE = fx.fictive_profile()
CONFIG = fx.reader_config(PROFILE)
SPEC = fx.F3Spec(position=(100.5, 65.0, 100.5), yaw=-90.0, pitch=30.0, target=(102, 65, 100),
                 target_props=("facing: east", "type: single"))
HIDDEN = CursorState(False, None)


def burst(a, b=None, *, first_cursor=None, last_cursor=None, seq=1, at=T, gap=0.03, win=None):
    """Rafale de deux trames : ``a`` puis ``b`` (par défaut la même scène)."""
    b = b or a
    first = fx.captured(a, seq, at, win=win, cursor=first_cursor or HIDDEN)
    last = fx.captured(b, seq + 1, at + gap, win=win, cursor=last_cursor or first_cursor or HIDDEN)
    return first, last


def read(a, b=None, *, memory=None, config=CONFIG, profile=PROFILE, cursor=None, **options):
    if memory is not None:
        options.setdefault("at", T + 0.5)  # la lecture suivante est postérieure à celle dont vient la mémoire
    first, last = burst(a, b, first_cursor=cursor, last_cursor=cursor, **options)
    return read_screen(config, profile, first, last, session_prefix="scr-test", memory=memory)


def world(spec=SPEC, **options):
    return fx.world_scene(spec, **options)


def chest_slots(hotbar=None):
    """Cases du coffre fictif par défaut (63), torche déplacée de la case 0 à la case 8 de la barre pour que la case
    choisie par défaut (0) soit vide ; ``hotbar`` : ``{indice de la barre: (objet, quantité)}`` ajoutés."""
    slots = [None] * 63
    slots[1], slots[27], slots[27 + 27 + 8] = ("minecraft:cobblestone", 64), ("minecraft:iron_ingot", 12), \
        ("minecraft:torch", 1)
    for index, stack in (hotbar or {}).items():
        slots[54 + index] = stack
    return slots


def chest(spec=SPEC, **options):
    options.setdefault("slots", chest_slots())
    return fx.menu_scene(fx.menu_frame("chest27", **options), spec)


def parked(fixture):
    return CursorState(True, fixture.truth["park"])


def paint(fixture, rect, color=fx.TOOLTIP):
    canvas = fx.Canvas(fixture.frame.width, fixture.frame.height)
    canvas.pixels = bytearray(fixture.frame.rgb)
    canvas.rect(rect.x, rect.y, rect.width, rect.height, color)
    return dataclasses.replace(fixture, frame=canvas.freeze())


def refusal(read_, code, *, field=None, **kwargs):
    """Vérifie que ``to_engine`` refuse avec ce code (et, si ``field`` est donné, qu'il nomme ce champ)."""
    caught = ScreenUncertainContext(read_, **kwargs).code(code)
    if field is not None:
        assert field in caught.names, (field, caught.names)
    return caught


class ScreenUncertainContext:
    def __init__(self, read_, **kwargs):
        self.read, self.kwargs = read_, kwargs

    def code(self, expected):
        try:
            self.read.observation.to_engine(**self.kwargs)
        except ScreenUncertain as caught:
            assert caught.code == expected, (caught.code, str(caught))
            return caught
        raise AssertionError("to_engine devait refuser")


class TestWorldAssembly(unittest.TestCase):
    def test_world_scene_assembles_a_consistent_observation(self):
        first, last = burst(world())
        result = read_screen(CONFIG, PROFILE, first, last, session_prefix="scr-test")
        obs = result.observation
        self.assertEqual(obs.problems, ())
        self.assertEqual(obs.interface.value, Interface.WORLD)
        self.assertIsNone(obs.menu)
        # Une seule trame de référence : champs de ``last`` ; l'observation date de la trame la plus ancienne.
        self.assertEqual(obs.seq, last.seq)
        self.assertEqual(obs.captured_at, first.captured_at)
        for name in ("position", "yaw", "pitch", "dimension", "target_block", "target_type", "empty_hands"):
            self.assertEqual(getattr(obs.world, name).captured_at, last.captured_at, name)
        self.assertEqual(obs.world.stationary.captured_at, first.captured_at)
        self.assertEqual(obs.world.stationary.source, Source.DERIVED)
        engine = obs.to_engine()
        self.assertEqual(engine.reading.screen, "jeu")
        self.assertEqual(engine.reading.target, (102, 65, 100))
        self.assertEqual(engine.reading.position, (100.5, 65.0, 100.5))
        self.assertEqual(engine.target_type, "chest")
        self.assertTrue(engine.reading.stationary)
        self.assertTrue(engine.reading.empty_hands)
        self.assertEqual(engine.tick, last.seq)
        self.assertEqual(engine.session_id, "scr-test-0")
        self.assertEqual(engine.metadata["target_chest_partner"], None)
        self.assertEqual(engine.metadata["provenance"]["stationary"], ["derived", 0.85])

    def test_observation_is_json_serialisable(self):
        result = read(world())
        json.dumps(result.observation.to_dict(), allow_nan=False)
        json.dumps(result.observation.to_engine().public(), allow_nan=False)

    def test_moving_player_is_not_stationary(self):
        moved = world(dataclasses.replace(SPEC, position=(100.75, 65.0, 100.5)))
        result = read(world(), moved)
        self.assertTrue(result.observation.world.stationary.ok)
        self.assertFalse(result.observation.world.stationary.value)
        turned = world(dataclasses.replace(SPEC, yaw=-89.9))
        self.assertFalse(read(world(), turned).observation.world.stationary.value)

    def test_unreadable_position_on_one_frame_makes_stationary_unknown(self):
        result = read(world(dataclasses.replace(SPEC, alter="xyz")), world())
        self.assertFalse(result.observation.world.stationary.ok)
        self.assertEqual(result.observation.world.stationary.quality, Quality.UNREADABLE)

    def test_f3_closed_is_masked_with_its_problem(self):
        result = read(world(f3=False))
        self.assertIn("f3_closed", {p.code for p in result.observation.problems})
        refusal(result, "masked")
        self.assertEqual({r.reason for r in capability_mask(result.observation, PROFILE)},
                         {CapabilityReason.F3_CLOSED})

    def test_reduced_debug_info_is_explicit(self):
        reduced = world(dataclasses.replace(SPEC, omit=("xyz", "block", "target", "target_type", "target_prop_0",
                                                        "target_prop_1")))
        result = read(reduced)
        self.assertIn("reduced_debug_info", {p.code for p in result.observation.problems})
        self.assertNotIn("f3_closed", {p.code for p in result.observation.problems})
        refusal(result, "masked")
        removals = capability_mask(result.observation, PROFILE)
        self.assertEqual({r.reason for r in removals}, {CapabilityReason.REDUCED_DEBUG_INFO})

    def test_ambiguous_glyph_and_inconsistent_lines_propagate(self):
        refusal(read(world(dataclasses.replace(SPEC, alter="xyz"))), "unreadable")
        mismatch = read(world(dataclasses.replace(SPEC, block=(99, 65, 100))))
        self.assertIn("inconsistent", {p.code for p in mismatch.observation.problems})
        refusal(mismatch, "inconsistent")

    def test_single_burst_without_a_wake_keeps_phase_and_counter_unknown(self):
        result = read(world(), config=dataclasses.replace(CONFIG, phase=None))
        self.assertFalse(result.observation.world.phase.ok)
        self.assertFalse(result.observation.world.day_tick.ok)
        self.assertIsNone(result.observation.to_engine().reading.phase)

    def test_pixel_and_menu_sequence_reanchors_only_this_screen_session(self):
        config = dataclasses.replace(CONFIG, phase=None)
        bed_spec = dataclasses.replace(SPEC, target_type="minecraft:red_bed", target_props=())
        night = read(fx.with_sky(world(bed_spec), "nuit"), config=config)
        self.assertEqual(night.observation.world.target_type.value, "bed")
        self.assertIn("indice visuel nuit", night.observation.world.phase.evidence)
        self.assertIsNone(night.observation.to_engine().reading.phase)
        reading = night
        scene = fx.menu_scene(fx.bed_frame(), bed_spec)
        for offset in range(1, 12):
            reading = read(fx.with_sky(scene, render_id=offset), memory=reading.memory, config=config,
                           cursor=CursorState(True, (640, 360)), at=T + offset / 2, seq=2 * offset + 1)
            self.assertEqual(reading.observation.interface.value, Interface.BED)
        day = fx.with_sky(world(bed_spec), "jour")
        first, last = burst(day, at=T + 6, seq=25)
        awake = read_screen(config, PROFILE, first, last, session_prefix="scr-test", memory=reading.memory)
        observed = awake.observation.to_engine().reading
        self.assertEqual((observed.phase, observed.day_tick), ("jour", 0))
        stranger = read_screen(config, PROFILE, first, last, session_prefix="autre-session", memory=reading.memory)
        self.assertIsNone(stranger.observation.to_engine().reading.phase)


class TestBlankFrames(unittest.TestCase):
    """Une trame noire ou uniforme n'est jamais une vue de jeu avec F3 fermé."""

    def check_not_established(self, fixture):
        result = read(fixture)
        self.assertNotEqual(result.observation.interface.value, Interface.WORLD)
        self.assertEqual(result.observation.interface.value, Interface.UNKNOWN)
        self.assertIn("blank_frame", [p.code for p in result.observation.problems])
        self.assertIsNot(result.f3.state, F3State.CLOSED)
        self.assertIsNone(result.observation.menu)

    def test_black_frame_is_not_a_game_view(self):
        self.check_not_established(fx.black_frame())

    def test_uniform_grey_frame_is_not_a_game_view(self):
        self.check_not_established(fx.uniform_frame((96, 96, 96)))

    def test_world_without_hotbar_does_not_conclude_f3_closed(self):
        result = read(fx.no_hud_frame())  # F1 / barre recouverte : échec fermé, non établi
        self.assertIsNot(result.f3.state, F3State.CLOSED)
        self.assertIn("f3", [p.field for p in result.observation.problems])

    def test_normal_game_view_with_f3_closed_is_unchanged(self):
        result = read(world(f3=False))
        self.assertEqual(result.observation.interface.value, Interface.WORLD)
        self.assertEqual(result.f3.state, F3State.CLOSED)
        self.assertEqual(result.observation.problems[:0], ())
        self.assertNotIn("blank_frame", [p.code for p in result.observation.problems])


class TestBurst(unittest.TestCase):
    def test_burst_must_be_two_distinct_frames_of_the_same_window(self):
        scene = world()
        same = (fx.captured(scene, 3, T, cursor=HIDDEN), fx.captured(scene, 3, T + 0.03, cursor=HIDDEN))
        late = (fx.captured(scene, 4, T, cursor=HIDDEN), fx.captured(scene, 3, T + 0.03, cursor=HIDDEN))
        flat = (fx.captured(scene, 3, T, cursor=HIDDEN), fx.captured(scene, 4, T, cursor=HIDDEN))
        moved = (fx.captured(scene, 3, T, cursor=HIDDEN),
                 fx.captured(scene, 4, T + 0.03, cursor=HIDDEN, win=fx.window(origin=(300, 200))))
        for name, (first, last) in {"same seq": same, "reversed": late, "same instant": flat,
                                    "moved window": moved}.items():
            with self.subTest(name):
                result = read_screen(CONFIG, PROFILE, first, last, session_prefix="scr-test")
                self.assertIn(("inconsistent", "frames"),
                              {(p.code, p.field) for p in result.observation.problems})
                refusal(result, "inconsistent")

    def test_interface_changing_during_the_burst_is_inconsistent(self):
        chest_scene = chest()
        result = read(world(), chest_scene, cursor=parked(chest_scene))
        self.assertIn(("inconsistent", "interface"), {(p.code, p.field) for p in result.observation.problems})
        refusal(result, "inconsistent")

    def test_profile_computed_for_another_size_is_refused(self):
        result = read(world(), profile=fx.fictive_profile(2, (1920, 1080)))
        self.assertIn("profile.resolution", {p.field for p in result.observation.problems})
        refusal(result, "inconsistent")

    def test_minimized_window_is_refused(self):
        scene = world()
        win = fx.window(minimized=True)
        result = read(scene, win=win)
        self.assertIn("frames", {p.field for p in result.observation.problems})

    def test_invalid_parameters_raise(self):
        first, last = burst(world())
        for args in ((None, PROFILE, first, last), (CONFIG, None, first, last), (CONFIG, PROFILE, None, last),
                     (CONFIG, PROFILE, first, "trame")):
            with self.assertRaises(Uncertain):
                read_screen(*args, session_prefix="scr-test")
        with self.assertRaises(Uncertain):
            read_screen(CONFIG, PROFILE, first, last, session_prefix="")
        with self.assertRaises(Uncertain):
            ReaderConfig(font="police")


INK = (fx.TEXT,)  # couleur du texte de F3 des fixtures


def hud_geometry(scale, width, height):
    """``(gauche, haut)`` de la barre d'objets, écrits ici comme le jeu les calcule (largeur d'interface arrondie en
    haut), indépendamment de ``read_hud``."""
    gui_w, gui_h = -(-width // scale), -(-height // scale)
    return (gui_w // 2 - 91) * scale, (gui_h - 22) * scale


class TestHud(unittest.TestCase):
    """Barre d'objets au rendu MESURÉ sur 1.20.6 vanilla (2026-12-12) : voir ``fx.measured_hud_frame``."""

    def hud(self, scale=2, width=1280, height=720, ink=INK, **options):
        fixture = fx.measured_hud_frame(scale, width, height, **options)
        return read_hud(fixture.frame, scale, captured_at=T, ink=ink), fixture

    def test_both_hands_empty_on_every_slot_and_scale(self):
        for scale, width, height in ((2, 1280, 720), (3, 1920, 1080), (4, 1888, 1104), (2, 1277, 719)):
            for selected in (0, 4, 8):
                with self.subTest(scale=scale, size=(width, height), selected=selected):
                    reading, _ = self.hud(scale, width, height, selected=selected)
                    self.assertEqual((reading.selected.value, reading.empty_hands.value), (selected, True))
                    self.assertTrue(reading.empty_hands.ok)
                    self.assertEqual(reading.empty_hands.source, Source.DERIVED)
                    self.assertLess(reading.empty_hands.confidence, 1.0)
                    self.assertEqual(reading.problems, ())

    def test_the_translucent_slot_background_stays_empty_on_any_world(self):
        # Un canal d'une case vide ne dépasse jamais ``empty_max`` : même sur un monde blanc (ciel, neige).
        for world in ((255, 255, 255), (200, 220, 255), (90, 130, 60), (20, 20, 20)):
            with self.subTest(world=world):
                reading, _ = self.hud(selected=2, world=world)
                self.assertTrue(reading.empty_hands.ok)
                self.assertIs(reading.empty_hands.value, True)

    def test_measured_constants_match_the_fixture(self):
        style = HudStyle()
        self.assertEqual((style.width, style.height, style.pitch, style.slots), (182, 22, 20, 9))
        top_world = max(fx.HOTBAR_TINT[i] * fx.HOTBAR_ALPHA // 255 + 69 + 1 for i in (0,))
        self.assertGreaterEqual(style.empty_max[0], top_world)  # monde blanc + teinte de l'intérieur
        self.assertLess(max(style.empty_max), 128)  # bien en dessous d'un objet clair
        left, top = hud_geometry(4, 1888, 1104)
        self.assertEqual((left, top), (580, 1016))  # les valeurs mesurées sur la capture réelle
        fixture = fx.measured_hud_frame(4, 1888, 1104)
        self.assertEqual(fixture.rects["hotbar_0"], Rect(left + 12, top + 12, 64, 64))

    def test_item_in_the_selected_slot_or_the_offhand(self):
        hotbar = [None] * 9
        hotbar[2] = ("minecraft:torch", 1)
        reading, _ = self.hud(hotbar=hotbar, selected=2)
        self.assertTrue(reading.empty_hands.ok)
        self.assertIs(reading.empty_hands.value, False)
        # Un objet dans une autre case de la barre n'occupe pas la main.
        self.assertIs(self.hud(hotbar=hotbar, selected=3)[0].empty_hands.value, True)
        for item in ("minecraft:coal", "minecraft:iron_ingot", "minecraft:stick"):
            reading, _ = self.hud(offhand=(item, 4), selected=3)
            self.assertTrue(reading.empty_hands.ok, item)
            self.assertIs(reading.empty_hands.value, False, item)
        both, _ = self.hud(hotbar=hotbar, offhand=("minecraft:coal", 4), selected=2)
        self.assertIs(both.empty_hands.value, False)

    def test_in_band_graphic_on_the_selected_slot_is_ambiguous(self):
        for scale, width, height in ((2, 1280, 720), (3, 1920, 1080), (4, 1888, 1104)):
            with self.subTest(scale=scale):
                fixture = world(scale=scale, width=width, height=height, selected=4)
                inner = fixture.rects["hotbar_4"]
                # Deux teintes du HUD qui restent dans la bande d'une case vide, sans compteur de pile visible.
                painted = paint(fixture, Rect(inner.x + 4 * scale, inner.y + 4 * scale, 7 * scale, 7 * scale),
                                (23, 24, 25))
                painted = paint(painted, Rect(inner.x + 5 * scale, inner.y + 5 * scale, 5 * scale, 5 * scale),
                                (50, 46, 41))
                reading = read_hud(painted.frame, scale, captured_at=T, ink=INK)
                self.assertIsNone(reading.empty_hands.value)
                self.assertEqual(reading.empty_hands.quality, Quality.UNREADABLE)
                profile = fx.fictive_profile(scale, (width, height))
                observed = read(painted, profile=profile, config=fx.reader_config(profile))
                self.assertIsNone(observed.observation.world.empty_hands.value)
                refusal(observed, "unreadable", field="empty_hands")

    def test_an_empty_slot_is_compared_with_the_texture_of_the_client(self):
        """Vu en jeu : le grain de ``hotbar.png`` devant une neige unie rendait une case vide ambiguë, et un bloc sombre
        dessiné en volume (boue, bûche de chêne noir), sans contour aligné, passait pour une case vide."""
        scale, texture = 4, np.zeros((22, 182, 4), dtype=np.uint8)
        texture[...] = (39, 37, 5, 186)
        grain = [(column, row) for column in range(3, 14, 3) for row in range(3, 14, 4)]
        for column, row in grain:
            texture[3 + row, 83 + column, :3] = (13, 11, 0)
        fixture = world(scale=scale, width=1888, height=1104, selected=4)
        inner = fixture.rects["hotbar_4"]

        def slot(ground, mark):
            painted = paint(fixture, inner, ground)
            for column, row in grain:
                painted = paint(painted, Rect(inner.x + column * scale, inner.y + row * scale, scale, scale), mark)
            return painted

        def hands(painted, style):
            return read_hud(painted.frame, scale, captured_at=T, style=style, ink=INK).empty_hands.value

        snow = slot((95, 94, 70), (76, 75, 67))
        self.assertIsNone(hands(snow, HudStyle()))
        self.assertIs(hands(snow, HudStyle(texture=texture)), True)
        mud = paint(fixture, Rect(inner.x + 2 * scale, inner.y + 2 * scale, 10 * scale, 10 * scale), (22, 20, 25))
        for x in range(2 * scale, 12 * scale, 3):  # facettes : aucun texel uni
            mud = paint(mud, Rect(inner.x + x, inner.y + 2 * scale, 1, 10 * scale), (26, 24, 28))
        self.assertIs(hands(mud, HudStyle()), True)  # limite connue, sans la texture
        self.assertIs(hands(mud, HudStyle(texture=texture)), False)

    def test_scale_one_without_item_or_frame_evidence_is_unreadable(self):
        empty, _ = self.hud(scale=1)
        self.assertIsNone(empty.empty_hands.value)
        self.assertEqual(empty.empty_hands.quality, Quality.UNREADABLE)
        offhand, _ = self.hud(scale=1, offhand=("minecraft:torch", 1))
        self.assertIs(offhand.empty_hands.value, False)
        hotbar = [("minecraft:torch", 1)] + [None] * 8
        main, _ = self.hud(scale=1, hotbar=hotbar)
        self.assertIs(main.empty_hands.value, False)

    def test_selection_marker_missing_or_ambiguous_is_unreadable(self):
        fixture = fx.measured_hud_frame(2, 1280, 720, selected=1)
        left, top = hud_geometry(2, 1280, 720)
        # rangée noire du repère recouverte : aucune case choisie
        hidden = paint(fixture, Rect(left + 20 * 1 * 2 - 2, top - 2, 48, 2), (30, 60, 30))
        result = read_hud(hidden.frame, 2, captured_at=T, ink=INK)
        self.assertFalse(result.empty_hands.ok)
        self.assertEqual(result.empty_hands.quality, Quality.UNREADABLE)
        self.assertFalse(result.selected.ok)
        # un second repère : ambiguïté
        other = fx.measured_hud_frame(2, 1280, 720, selected=6)
        both = paint(fixture, Rect(left + 20 * 6 * 2 - 2, top - 2, 48, 2), (0, 0, 0))
        both = paint(both, Rect(left + 20 * 6 * 2, top, 44, 2), (213, 232, 208))
        self.assertFalse(read_hud(both.frame, 2, captured_at=T, ink=INK).empty_hands.ok)
        self.assertTrue(read_hud(other.frame, 2, captured_at=T, ink=INK).empty_hands.ok)

    def test_text_over_the_bar_is_never_read_as_empty(self):
        """F3 qui descend jusqu'à la barre : la case choisie ou la main secondaire recouverte est illisible."""
        scale = 2
        left, top = hud_geometry(scale, 1280, 720)

        def inked(fixture, x, y, width=24):
            canvas = fx.Canvas(1280, 720)
            canvas.pixels = bytearray(fixture.frame.rgb)
            canvas.rect(x - scale, y - scale, (width + 2) * scale, 7 * scale, (112, 112, 112))  # fond de la ligne
            canvas.rect(x, y, width * scale, 5 * scale, fx.TEXT)  # trait de la couleur du texte de F3
            return canvas.freeze()

        fixture = fx.measured_hud_frame(scale, 1280, 720, selected=3)
        cases = {
            "contre la case choisie": (left + 20 * 3 * scale + 24 * scale, top + 6 * scale),
            "sur la case voisine": (left + 20 * 4 * scale, top + 6 * scale),
            "à gauche de la main secondaire": (left - 50 * scale, top + 6 * scale),
            "sur la main secondaire": (left - 29 * scale, top + 6 * scale),
        }
        for name, (x, y) in cases.items():
            with self.subTest(name):
                reading = read_hud(inked(fixture, x, y), scale, captured_at=T, ink=INK)
                self.assertFalse(reading.empty_hands.ok)
                self.assertEqual(reading.empty_hands.quality, Quality.UNREADABLE)
                self.assertEqual([p.code for p in reading.problems], ["unreadable"])
        # trop loin pour toucher la case ou la main secondaire : la lecture reste établie
        far = inked(fixture, left + 20 * 8 * scale, top + 6 * scale, 12)
        self.assertIs(read_hud(far, scale, captured_at=T, ink=INK).empty_hands.value, True)

    def test_a_world_of_the_colour_of_the_text_hides_nothing(self):
        """Neige derrière la barre (vu en jeu) : la couleur exacte du texte de F3, sans le fond sombre d'une ligne."""
        scale = 2
        left, top = hud_geometry(scale, 1280, 720)
        canvas = fx.Canvas(1280, 720)
        canvas.pixels = bytearray(fx.measured_hud_frame(scale, 1280, 720, selected=0).frame.rgb)
        for x in range(left - 60 * scale, left - 4 * scale, 4 * scale):
            canvas.rect(x, top - 4 * scale, 4 * scale, 24 * scale, (240, 250, 250))
            canvas.rect(x, top + 6 * scale, 3 * scale, 5 * scale, fx.TEXT)
        self.assertIs(read_hud(canvas.freeze(), scale, captured_at=T, ink=INK).empty_hands.value, True)

    def test_text_over_an_occupied_slot_is_unreadable_not_occupied(self):
        scale = 2
        left, top = hud_geometry(scale, 1280, 720)
        hotbar = [None] * 9
        hotbar[0] = ("minecraft:torch", 1)
        fixture = fx.measured_hud_frame(scale, 1280, 720, hotbar=hotbar, selected=0)
        self.assertIs(read_hud(fixture.frame, scale, captured_at=T, ink=INK).empty_hands.value, False)
        canvas = fx.Canvas(1280, 720)
        canvas.pixels = bytearray(fixture.frame.rgb)
        canvas.rect(left + 20 * scale + scale, top + 5 * scale, 22 * scale, 7 * scale, (112, 112, 112))
        canvas.rect(left + 20 * scale + 2 * scale, top + 6 * scale, 20 * scale, 5 * scale, fx.TEXT)
        self.assertFalse(read_hud(canvas.freeze(), scale, captured_at=T, ink=INK).empty_hands.ok)
        # sans la couleur du texte de F3 en argument, rien ne dit que c'est du texte : la case reste occupée
        self.assertIs(read_hud(canvas.freeze(), scale, captured_at=T).empty_hands.value, False)

    def test_covered_slot_or_offhand_is_never_read_as_empty(self):
        scale = 2
        left, top = hud_geometry(scale, 1280, 720)
        fixture = fx.measured_hud_frame(scale, 1280, 720, selected=0)
        # surcouche sombre opaque sur l'intérieur de la case choisie (infobulle) : hors de la bande du fond d'une case
        covered = paint(fixture, Rect(left + 3 * scale, top + 3 * scale, 16 * scale, 16 * scale))
        self.assertIsNot(read_hud(covered.frame, scale, captured_at=T, ink=INK).empty_hands.value, True)
        # surcouche claire (bulle, texte, cœurs) : objet ou recouvrement, jamais vide
        light = paint(fixture, Rect(left + 3 * scale, top + 3 * scale, 16 * scale, 16 * scale), (230, 230, 230))
        self.assertIsNot(read_hud(light.frame, scale, captured_at=T, ink=INK).empty_hands.value, True)
        # cadre de la main secondaire à demi masqué : ni vide ni occupée
        with_offhand = fx.measured_hud_frame(scale, 1280, 720, selected=0, offhand=("minecraft:coal", 2))
        masked = paint(with_offhand, Rect(left - 29 * scale, top + 3 * scale, 6 * scale, 16 * scale), fx.TOOLTIP)
        result = read_hud(masked.frame, scale, captured_at=T, ink=INK)
        self.assertFalse(result.empty_hands.ok)
        self.assertEqual(result.empty_hands.quality, Quality.UNREADABLE)
        # main occupée + main secondaire masquée : la main occupée reste établie
        occupied = fx.measured_hud_frame(scale, 1280, 720, selected=0, hotbar=[("minecraft:torch", 1)] + [None] * 8,
                                         offhand=("minecraft:coal", 2))
        masked = paint(occupied, Rect(left - 29 * scale, top + 3 * scale, 6 * scale, 16 * scale), fx.TOOLTIP)
        self.assertIs(read_hud(masked.frame, scale, captured_at=T, ink=INK).empty_hands.value, False)

    def test_dark_pixels_where_the_offhand_frame_would_be_are_undecidable(self):
        scale = 2
        left, top = hud_geometry(scale, 1280, 720)
        with_offhand = fx.measured_hud_frame(scale, 1280, 720, selected=0, offhand=("minecraft:coal", 2))
        half = Rect(left - 29 * scale, top + 5 * scale, 2 * scale, 6 * scale)  # bord et colonne grise en partie cachés
        edge = Rect(left - 29 * scale, top, 2 * scale, 22 * scale)
        for name, frame in (("half", paint(with_offhand, half, (90, 60, 20))),
                            ("edge", paint(with_offhand, edge, (90, 60, 20)))):
            with self.subTest(name):
                result = read_hud(frame.frame, scale, captured_at=T, ink=INK)
                self.assertFalse(result.empty_hands.ok)
                self.assertEqual(result.empty_hands.quality, Quality.UNREADABLE)

    def test_a_dark_world_without_the_grey_column_has_no_offhand_frame(self):
        """Vu en jeu, en bateau dans l'ombre : la main restait illisible et bloquait un trajet réussi."""
        for world in ((0, 0, 0), (6, 7, 9)):
            reading, _ = self.hud(selected=0, world=world)
            self.assertIs(reading.empty_hands.value, True, world)

    def test_a_world_dark_on_one_side_only_has_no_offhand_frame_either(self):
        """Vu en jeu, dans une poche d'air : une limite entre noir et gris sombre passait entre les deux bords."""
        scale = 2
        left, top = hud_geometry(scale, 1280, 720)
        bare = fx.measured_hud_frame(scale, 1280, 720, selected=0)
        for x in (-29, -9):  # du noir sous un seul des deux bords du cadre absent
            frame = paint(bare, Rect(left + x * scale, top, 2 * scale, 22 * scale), (4, 5, 6)).frame
            self.assertIs(read_hud(frame, scale, captured_at=T, ink=INK).empty_hands.value, True, x)

    def test_bar_outside_the_frame_or_invalid_input(self):
        fixture = fx.measured_hud_frame(3, 1920, 1080, selected=8)
        reading = read_hud(fixture.frame, 3, captured_at=T)
        self.assertEqual((reading.selected.value, reading.empty_hands.value), (8, True))
        self.assertFalse(read_hud(fixture.frame, 2, captured_at=T).empty_hands.ok)  # mauvaise échelle
        self.assertFalse(read_hud("trame", 2, captured_at=T).empty_hands.ok)
        tiny = fx.Canvas(200, 40).freeze()
        self.assertFalse(read_hud(tiny, 2, captured_at=T).empty_hands.ok)
        for bad in ({"width": 0}, {"empty_max": (1, 2)}, {"offhand_gray": (200, 100)}, {"interior": 30}):
            with self.assertRaises(Uncertain):
                HudStyle(**bad)


class RealHudCaptureTests(unittest.TestCase):
    """Captures réelles de 1.20.6 vanilla (non versionnées : ``captures/`` est ignoré) ; sautées si absentes."""

    ROOT = Path(__file__).resolve().parents[1]
    CAPTURES = {"f3_open": "qualif3-20261212-001025", "f3_closed": "qualif2-20261212-001001"}

    def read(self, relative_path):
        from runtime.client_files import read_png

        from minecraftia.screen_f3 import F3_STYLE
        from minecraftia.screen_observation import Field
        from minecraftia.screen_profile import ClientProfile
        from minecraftia.screen_text import font_from_glyph_sheet

        capture, config = self.ROOT / "captures" / relative_path, self.ROOT / "config.local.json"
        if not capture.is_file() or not config.is_file():
            self.skipTest("capture réelle ou config.local.json absents (fichiers locaux, non versionnés)")
        screen = json.loads(config.read_text(encoding="utf-8")).get("screen") or {}
        if not screen.get("font_path") or not Path(screen["font_path"]).exists():
            self.skipTest("police du client introuvable (clé screen.font_path)")
        font = font_from_glyph_sheet(read_png(screen["font_path"], screen.get("font_member")))
        sheet = read_png(capture)
        frame = fx.FakeFrame(sheet.width, sheet.height, bytes(sheet.data))

        def config_field(value):
            return Field.valid(value, Source.CONFIG, 0.9, None, "capture réelle")
        profile = ClientProfile(
            resolution=(sheet.width, sheet.height), version=config_field("1.20.6"), language=config_field("en_us"),
            gui_scale=Field.valid(4, Source.DERIVED, 1.0, None, "capture réelle"),
            resource_packs=config_field(("vanilla",)), key_codes=config_field((("key.forward", 0x11),)),
            reduced_debug_info=config_field(False))
        first, last = burst(frame, win=fx.window(sheet.width, sheet.height))
        return read_screen(ReaderConfig(font=font, f3_style=F3_STYLE), profile, first, last, session_prefix="real")

    def test_real_bar_is_read_with_empty_hands_f3_open_or_closed(self):
        for name, folder in self.CAPTURES.items():
            with self.subTest(name):
                result = self.read(Path(folder) / "apres.png")
                self.assertEqual(result.observation.interface.value, Interface.WORLD)
                hands = result.observation.world.empty_hands
                self.assertTrue(hands.ok, hands.evidence)
                self.assertIs(hands.value, True)
                self.assertEqual(result.hud.selected.value, 0)  # case 1 sélectionnée
                self.assertNotIn("empty_hands", [p.field for p in result.observation.problems])

    def test_real_f3_capture_still_reads_the_targeted_block(self):
        world = self.read(Path(self.CAPTURES["f3_open"]) / "apres.png").observation.world
        self.assertEqual(world.target_block.value, (-5, -61, 11))
        self.assertTrue(world.target_type.ok)

    def test_actual_coal_does_not_read_as_empty(self):
        cases = {"mains-vides": (True, Quality.OK), "charbon-seul": (None, Quality.UNREADABLE),
                 "deux-mains": (False, Quality.OK)}
        for name, expected in cases.items():
            with self.subTest(name):
                result = self.read(Path("qualification-coffres") / f"{name}.png")
                hands = result.observation.world.empty_hands
                self.assertEqual((hands.value, hands.quality), expected)

    def test_actual_right_half_facing_north_has_its_partner_to_the_west(self):
        world = self.read(Path("qualification-coffres") / "visee-double.png").observation.world
        self.assertTrue(world.target_block.ok)
        self.assertTrue(world.target_chest_partner.ok)
        shift = tuple(p - q for p, q in zip(world.target_chest_partner.value, world.target_block.value, strict=True))
        self.assertEqual(shift, (-1, 0, 0))


class TestChestPartner(unittest.TestCase):
    BLOCK = (102, 65, 100)

    def lines(self, facing="facing: east", kind="type: single", ident="minecraft:chest", extra=()):
        texts = {("left", 5): "Targeted Block: 102, 65, 100", ("left", 6): ident, ("left", 7): facing,
                 ("left", 8): kind}
        texts.update(extra)
        return {key: value for key, value in texts.items() if value is not None}

    def partner(self, texts, spec=None):
        return chest_partner(texts, DEFAULT_FORMAT, spec or ChestStateFormat(), self.BLOCK, T)

    def test_single_chest_has_no_partner(self):
        field = self.partner(self.lines())
        self.assertTrue(field.ok)
        self.assertIsNone(field.value)
        self.assertEqual(field.source, Source.DERIVED)

    def test_halves_point_to_their_partner(self):
        cases = {("east", "right"): (102, 65, 99), ("east", "left"): (102, 65, 101),
                 ("north", "right"): (101, 65, 100), ("north", "left"): (103, 65, 100),
                 ("south", "right"): (103, 65, 100), ("west", "right"): (102, 65, 101)}
        for (facing, kind), expected in cases.items():
            with self.subTest(facing=facing, kind=kind):
                field = self.partner(self.lines(f"facing: {facing}", f"type: {kind}"))
                self.assertEqual(field.value, expected)
        flipped = ChestStateFormat(right_turns_clockwise=True)
        self.assertEqual(self.partner(self.lines("facing: east", "type: right"), flipped).value, (102, 65, 101))

    def test_missing_duplicate_or_foreign_lines_are_unreadable(self):
        cases = {"no facing": self.lines(facing=None), "no type": self.lines(kind=None),
                 "duplicate type": self.lines(extra={("left", 9): "type: left"}),
                 "not a chest": self.lines(ident="minecraft:furnace"),
                 "no identifier": self.lines(ident=None),
                 "second target": self.lines(extra={("right", 3): "Targeted Block: 1, 2, 3"}),
                 "other block": {**self.lines(), ("left", 5): "Targeted Block: 103, 65, 100"},
                 "no target line": {("left", 6): "minecraft:chest"}}
        for name, texts in cases.items():
            with self.subTest(name):
                field = self.partner(texts)
                self.assertFalse(field.ok)
                self.assertEqual(field.quality, Quality.UNREADABLE)

    def test_scene_without_properties_refuses_a_targeted_chest(self):
        bare = world(dataclasses.replace(SPEC, target_props=()))
        result = read(bare)
        self.assertFalse(result.observation.world.target_chest_partner.ok)
        refusal(result, "unreadable")

    def test_scene_double_chest_partner_comes_from_f3(self):
        scene = world(dataclasses.replace(SPEC, target_props=("facing: east", "type: left")))
        self.assertEqual(read(scene).observation.world.target_chest_partner.value, (102, 65, 101))

    def test_other_targets_do_not_need_a_partner(self):
        scene = world(dataclasses.replace(SPEC, target_type="minecraft:stone", target_props=()))
        result = read(scene)
        self.assertEqual(result.observation.to_engine().target_type, None)
        self.assertFalse(result.observation.world.target_chest_partner.ok)

    def test_format_validation(self):
        with self.assertRaises(Uncertain):
            ChestStateFormat(max_lines=0)


class TestMenusAndMemory(unittest.TestCase):
    def open_chest(self, **options):
        """Vue de jeu sur le coffre, puis son menu ouvert curseur garé ; retourne les deux lectures."""
        before = read(world())
        scene = chest(**options)
        return before, read(scene, cursor=parked(scene), memory=before.memory)

    def test_opening_derives_the_chest_and_unlocks_the_slots(self):
        before, after = self.open_chest()
        self.assertEqual(after.observation.interface.value, Interface.CHEST)
        engine = after.observation.to_engine()
        self.assertEqual(engine.reading.screen, "coffre")
        self.assertEqual(engine.open_chest, (102, 65, 100))
        self.assertIsNone(engine.metadata["open_chest_partner"])
        self.assertEqual(len(engine.chest_slots), 27)
        self.assertEqual(len(engine.player_slots), 36)
        self.assertEqual(engine.chest_slots[1], ("minecraft:cobblestone", 64))
        self.assertEqual(engine.player_slots[0], ("minecraft:iron_ingot", 12))
        self.assertTrue(engine.cursor_empty)
        self.assertTrue(engine.reading.empty_hands)  # dernier état lu en vue de jeu, conservé sous le menu
        self.assertEqual(engine.metadata["menu_id"], after.observation.menu.fingerprint)
        self.assertEqual(len(engine.metadata["menu_slot_centers"]), 63)
        self.assertEqual(engine.metadata["provenance"]["menu.open_chest"][0], "derived")
        self.assertLess(after.observation.menu.open_chest.confidence, 1.0)
        self.assertEqual(after.observation.session_id, before.observation.session_id)

    def test_identity_is_kept_while_the_same_menu_stays_open(self):
        _, first = self.open_chest()
        scene = chest()
        second = read(scene, cursor=parked(scene), memory=first.memory, seq=10, at=T + 1)
        engine = second.observation.to_engine()
        self.assertEqual(engine.open_chest, (102, 65, 100))
        self.assertEqual(engine.metadata["menu_id"], first.observation.to_engine().metadata["menu_id"])
        self.assertTrue(engine.reading.empty_hands)

    def test_title_obscured_by_a_post_place_tooltip_preserves_only_an_internal_recent_anchor(self):
        _, opened = self.open_chest()
        scene = chest(hover_slot=0, tooltip=True)
        cursor = CursorState(True, scene.truth["centers"][0])
        first, last = burst(scene, first_cursor=cursor, last_cursor=cursor, seq=10, at=T + 1)

        for slot in (None, 0, 1):
            with self.subTest(slot=slot):
                result = read_screen(CONFIG, PROFILE, first, last, session_prefix="scr-test", memory=opened.memory,
                                     post_place_slot=slot)
                self.assertTrue(result.interface.title_obscured)
                self.assertIs(result.observation.interface.value, Interface.UNKNOWN)
                self.assertIsNone(result.observation.menu)
                self.assertFalse(result.needs_parking)
                self.assertEqual(result.memory.menu, opened.memory.menu if slot == 0 else None)

        late = burst(scene, first_cursor=cursor, last_cursor=cursor, seq=10, at=T + CONFIG.max_open_gap + 1)
        expired = read_screen(CONFIG, PROFILE, *late, session_prefix="scr-test", memory=opened.memory,
                              post_place_slot=0)
        self.assertIsNone(expired.memory.menu)

    def test_double_chest_identity_has_both_halves(self):
        spec = dataclasses.replace(SPEC, target_props=("facing: east", "type: left"))
        profile = fx.fictive_profile(2, (1280, 800))
        before = read(fx.world_scene(spec, 2, 1280, 800), profile=profile, config=fx.reader_config(profile))
        scene = fx.menu_scene(fx.menu_frame("chest54", 2, 1280, 800), spec)
        after = read(scene, cursor=parked(scene), memory=before.memory, profile=profile,
                     config=fx.reader_config(profile))
        engine = after.observation.to_engine()
        self.assertEqual((engine.open_chest, engine.metadata["open_chest_partner"]),
                         ((102, 65, 100), (102, 65, 101)))
        self.assertEqual(len(engine.chest_slots), 54)

    def test_menu_without_a_prior_look_has_no_identity_and_unknown_hands(self):
        scene = chest()
        result = read(scene, cursor=parked(scene))
        menu = result.observation.menu
        self.assertEqual((menu.open_chest.quality, menu.open_chest_partner.quality), (Quality.MASKED,) * 2)
        self.assertFalse(result.observation.world.empty_hands.ok)  # jamais devinées : le champ du monde reste masqué
        # Nouveau processus sous un menu déjà ouvert : lecture publiée, mains inconnues (``None``), coffre non
        # identifié (``transfer_exact`` n'est pas offert) ; la fermeture ne dépend que du curseur vide du menu.
        engine = result.observation.to_engine()
        self.assertEqual(engine.reading.screen, "coffre")
        self.assertIsNone(engine.reading.empty_hands)
        self.assertIsNone(engine.open_chest)
        self.assertTrue(engine.cursor_empty)
        self.assertNotIn("empty_hands", engine.metadata["provenance"])
        json.dumps(engine.public(), allow_nan=False)

    def test_old_or_moving_looks_derive_nothing(self):
        scene = chest()
        old = read(world())
        later = read(scene, cursor=parked(scene), memory=old.memory, at=T + 30)
        self.assertEqual(later.observation.menu.open_chest.quality, Quality.MASKED)
        moving = read(world(), world(dataclasses.replace(SPEC, position=(100.7, 65.0, 100.5))))
        self.assertIsNone(moving.memory.world)
        after = read(scene, cursor=parked(scene), memory=moving.memory)
        self.assertEqual(after.observation.menu.open_chest.quality, Quality.MASKED)

    def test_player_moving_while_the_menu_is_open_is_inconsistent(self):
        config = dataclasses.replace(CONFIG, phase=None)
        before = read(world(), config=config)
        seeded = dataclasses.replace(before.memory, phase=dataclasses.replace(before.memory.phase, wake_at=T - 1))
        closed = chest()
        opened = read(closed, cursor=parked(closed), memory=seeded, seq=3, config=config)
        self.assertTrue(opened.observation.world.day_tick.ok)
        scene = chest(dataclasses.replace(SPEC, position=(100.6, 65.0, 100.5)))
        moved = read(scene, cursor=parked(scene), memory=opened.memory, at=T + 1, seq=5, config=config)
        self.assertIn(("inconsistent", "menu.open_chest"), {(p.code, p.field) for p in moved.observation.problems})
        self.assertIsNone(moved.memory.phase.wake_at)
        self.assertFalse(moved.observation.world.day_tick.ok)
        refusal(moved, "inconsistent")

    def test_looking_at_something_else_clears_the_menu_memory(self):
        _, opened = self.open_chest()
        closed = read(world(), memory=opened.memory, at=T + 1, seq=10)
        self.assertIsNone(closed.memory.menu)
        self.assertEqual(closed.observation.to_engine().reading.screen, "jeu")

    def test_menu_memory_expires_after_an_observation_gap(self):
        _, opened = self.open_chest()
        scene = chest()
        later = read(scene, cursor=parked(scene), memory=opened.memory, at=T + 0.5 + CONFIG.max_open_gap + 1)
        menu = later.observation.menu
        self.assertEqual((menu.open_chest.quality, menu.open_chest_partner.quality), (Quality.MASKED,) * 2)
        self.assertFalse(later.observation.world.empty_hands.ok)
        self.assertIsNone(later.observation.to_engine().reading.empty_hands)  # inconnues sous le menu
        self.assertIsNone(later.observation.to_engine().open_chest)
        self.assertIsNone(later.memory.menu.empty_hands)

    def test_menu_memory_within_the_gap_is_kept_and_renewed(self):
        _, opened = self.open_chest()
        scene = chest()
        step = CONFIG.max_open_gap * 0.8
        second = read(scene, cursor=parked(scene), memory=opened.memory, at=T + 0.5 + step, seq=10)
        third = read(scene, cursor=parked(scene), memory=second.memory, at=T + 0.5 + 2 * step, seq=12)
        engine = third.observation.to_engine()  # chaque lecture renouvelle la confirmation : 2 x 0,8 x borne > borne
        self.assertEqual(engine.open_chest, (102, 65, 100))
        self.assertTrue(engine.reading.empty_hands)

    def test_reopening_after_a_gap_with_a_stack_in_hand_never_reports_empty_hands(self):
        _, opened = self.open_chest()
        stack = [("minecraft:coal", 16)] + [None] * 8
        busy = read(world(hotbar=stack), memory=opened.memory, at=T + 2, seq=10)
        self.assertIsNone(busy.memory.menu)
        scene = chest()
        again = read(scene, cursor=parked(scene), memory=busy.memory, at=T + 3, seq=12)
        self.assertIsNot(again.observation.world.empty_hands.value, True)
        stale = read(scene, cursor=parked(scene), memory=busy.memory, at=T + 60, seq=12)
        self.assertIsNot(stale.observation.world.empty_hands.value, True)
        self.assertEqual(stale.observation.menu.open_chest.quality, Quality.MASKED)

    def test_menu_memory_is_dropped_when_an_intermediate_read_leaves_the_menu(self):
        _, opened = self.open_chest()
        pause = fx.menu_scene(fx.pause_frame(), SPEC)
        left = read(pause, cursor=CursorState(True, (640, 360)), memory=opened.memory, at=T + 1, seq=10)
        self.assertIsNone(left.memory.menu)
        scene = chest()
        back = read(scene, cursor=parked(scene), memory=left.memory, at=T + 2, seq=12)
        self.assertEqual(back.observation.menu.open_chest.quality, Quality.MASKED)
        self.assertEqual(back.observation.menu.open_chest_partner.quality, Quality.MASKED)
        self.assertIsNone(back.memory.menu.open_chest)

    def hands_in_menu(self, hotbar=None, *, selected=0, look=None, **options):
        """Vue de jeu (case choisie ``selected``) puis menu : retourne la lecture du menu (curseur garé par défaut)."""
        before = read(world(selected=selected, **(look or {})))
        scene = chest(slots=chest_slots(hotbar), **options)
        cursor = options.pop("cursor", None)
        return read(scene, cursor=CursorState(True, cursor) if cursor else parked(scene), memory=before.memory)

    def test_hands_stay_empty_when_the_selected_bar_slot_is_read_empty_in_the_menu(self):
        for selected in (0, 3, 7):
            with self.subTest(selected=selected):
                after = self.hands_in_menu(selected=selected)
                self.assertEqual(after.memory.menu.selected, selected)
                hands = after.observation.world.empty_hands
                self.assertTrue(hands.ok, hands.evidence)
                self.assertIs(hands.value, True)
                self.assertEqual(hands.source, Source.DERIVED)
                self.assertTrue(after.observation.to_engine().reading.empty_hands)

    def test_item_placed_in_the_selected_slot_during_the_menu_reports_occupied_hands(self):
        for selected in (0, 3):
            with self.subTest(selected=selected):
                after = self.hands_in_menu({selected: ("minecraft:coal", 16)}, selected=selected)
                hands = after.observation.world.empty_hands
                self.assertTrue(hands.ok, hands.evidence)
                self.assertIs(hands.value, False)
                self.assertFalse(after.observation.to_engine().reading.empty_hands)

    def test_item_placed_in_another_bar_slot_keeps_the_hands_empty(self):
        after = self.hands_in_menu({4: ("minecraft:coal", 16)}, selected=0)
        self.assertIs(after.observation.world.empty_hands.value, True)
        after = self.hands_in_menu({0: ("minecraft:coal", 16)}, selected=5)
        self.assertIs(after.observation.world.empty_hands.value, True)

    def test_selected_slot_hidden_by_a_tooltip_or_a_floating_stack_is_never_taken_for_empty(self):
        scene_args = {"cover_slot": 54}
        tooltip = self.hands_in_menu(**scene_args)
        hands = tooltip.observation.world.empty_hands
        self.assertFalse(hands.ok)
        self.assertIsNone(hands.value)
        self.assertEqual(hands.quality, Quality.UNREADABLE)
        self.assertIsNone(tooltip.observation.to_engine().reading.empty_hands)  # inconnues, jamais vides
        probe = chest(slots=chest_slots())
        center = probe.truth["centers"][54]
        floating = self.hands_in_menu(cursor=center, held=("minecraft:coal", 16))
        hands = floating.observation.world.empty_hands
        self.assertFalse(hands.ok)
        self.assertIsNot(hands.value, True)
        self.assertEqual(hands.quality, Quality.UNREADABLE)

    def test_unknown_selected_index_leaves_the_hands_unestablished(self):
        before = read(world())
        for carried in ((True, T), (True, T, None)):
            with self.subTest(carried=carried):
                memory = dataclasses.replace(before.memory, hands=carried)
                scene = chest()
                after = read(scene, cursor=parked(scene), memory=memory)
                hands = after.observation.world.empty_hands
                self.assertFalse(hands.ok)
                self.assertIsNone(hands.value)
                self.assertEqual(hands.quality, Quality.MASKED)
                self.assertIsNone(after.memory.menu.selected)
                self.assertIsNone(after.observation.to_engine().reading.empty_hands)  # inconnues, jamais vides

    def test_occupied_hands_carried_into_the_menu_are_never_promoted_to_empty(self):
        stack = [("minecraft:coal", 16)] + [None] * 8
        before = read(world(hotbar=stack))
        self.assertIs(before.observation.world.empty_hands.value, False)
        for hotbar in (None, {0: ("minecraft:coal", 16)}):  # case relue vide (pile portée ailleurs) ou occupée
            scene = chest(slots=chest_slots(hotbar))
            after = read(scene, cursor=parked(scene), memory=before.memory)
            hands = after.observation.world.empty_hands
            self.assertTrue(hands.ok)
            self.assertIs(hands.value, False)

    def test_menu_uses_the_most_recent_selected_slot_after_the_player_switches_slots(self):
        stack = [("minecraft:coal", 16)] + [None] * 8
        initial = read(world(hotbar=stack))
        changed = read(world(hotbar=stack, selected=3), memory=initial.memory, at=T + 1, seq=10)
        scene = chest(slots=chest_slots({0: stack[0]}))
        after = read(scene, cursor=parked(scene), memory=changed.memory, at=T + 2, seq=12)
        self.assertEqual(after.memory.menu.selected, 3)
        self.assertIs(after.observation.world.empty_hands.value, True)

    def test_a_missing_offhand_read_never_makes_an_empty_hotbar_prove_empty_hands(self):
        before = read(world())
        memory = dataclasses.replace(before.memory, hands=(None, T, 0, None))
        scene = chest()
        after = read(scene, cursor=parked(scene), memory=memory)
        self.assertFalse(after.observation.world.empty_hands.ok)
        self.assertIsNone(after.observation.to_engine().reading.empty_hands)  # inconnues, jamais vides

    def test_an_explicitly_occupied_offhand_stays_occupied_with_an_empty_selected_slot(self):
        before = read(world(offhand=("minecraft:torch", 1)))
        scene = chest()
        after = read(scene, cursor=parked(scene), memory=before.memory)
        self.assertIs(after.observation.world.empty_hands.value, False)

    def test_menu_can_read_the_new_selected_slot_when_only_its_world_content_is_ambiguous(self):
        stack = [("minecraft:coal", 16)] + [None] * 8
        initial = read(world(hotbar=stack))
        changed = world(selected=4, hotbar=stack)
        slot = changed.rects["hotbar_4"]
        changed = paint(changed, Rect(slot.x + 8, slot.y + 8, 14, 14), (23, 24, 25))
        changed = paint(changed, Rect(slot.x + 10, slot.y + 10, 10, 10), (50, 46, 41))
        last = read(changed, memory=initial.memory, at=T + 1, seq=10)
        self.assertFalse(last.observation.world.empty_hands.ok)
        self.assertEqual(last.hud.selected.value, 4)
        self.assertIs(last.hud.offhand_empty, True)
        scene = chest(slots=chest_slots({0: stack[0]}))
        after = read(scene, cursor=parked(scene), memory=last.memory, at=T + 2, seq=12)
        self.assertIs(after.observation.world.empty_hands.value, True)

    def test_hotbar_reading_applies_to_the_chest_menu_only_and_never_persists(self):
        _, opened = self.open_chest()
        self.assertEqual(opened.memory.menu.selected, 0)
        # Mémoire de session seulement : aucune trace dans la sortie publique de l'observation.
        self.assertNotIn("selected", json.dumps(opened.observation.to_engine().metadata, default=str))

    def test_bed_screen_keeps_the_hands_of_the_last_look(self):
        before = read(world())
        scene = fx.menu_scene(fx.bed_frame(), SPEC)
        result = read(scene, cursor=CursorState(True, (640, 360)), memory=before.memory)
        self.assertEqual(result.observation.interface.value, Interface.BED)
        engine = result.observation.to_engine()
        self.assertEqual(engine.reading.screen, "lit")
        self.assertTrue(engine.reading.empty_hands)

    def test_screens_without_menu_have_their_own_refusal_code(self):
        cases = {"pause": fx.pause_frame(), "death": fx.death_frame(), "chat": fx.chat_frame()}
        for name, base in cases.items():
            with self.subTest(name):
                scene = fx.menu_scene(base, SPEC)
                result = read(scene, cursor=CursorState(True, (640, 360)), memory=read(world()).memory)
                self.assertIsNone(result.observation.menu)
                refusal(result, "unsupported_interface")
                reasons = {r.reason for r in capability_mask(result.observation, PROFILE)}
                self.assertEqual(reasons, {CapabilityReason.UNSUPPORTED_INTERFACE})

    def test_world_with_a_visible_cursor_is_not_assumed(self):
        result = read(world(), cursor=CursorState(True, (640, 360)))
        self.assertEqual(result.observation.interface.value, Interface.UNKNOWN)
        with self.assertRaises(ScreenUncertain):
            result.observation.to_engine()


class TestMenuAcceptance(unittest.TestCase):
    def test_unknown_title_is_not_exposed(self):
        scene = chest(title="Shop")
        result = read(scene, cursor=parked(scene), memory=read(world()).memory)
        obs = result.observation
        self.assertEqual(obs.interface.value, Interface.UNKNOWN)
        self.assertIsNone(obs.menu)  # aucune case exposée
        self.assertIn(("plugin_menu_unknown", "menu.title"), {(p.code, p.field) for p in obs.problems})
        with self.assertRaises(ScreenUncertain):
            result.observation.to_engine()
        # La lecture détaillée garde le menu pour le diagnostic.
        self.assertIsNotNone(result.interface.menu)

    def test_allowlisted_title_is_accepted_with_standard_geometry(self):
        config = dataclasses.replace(CONFIG, policy=ScreenPolicy.strict(plugin_title_allowlist={"Shop"}))
        scene = chest(title="Shop")
        result = read(scene, cursor=parked(scene), memory=read(world()).memory, config=config)
        self.assertEqual(result.observation.interface.value, Interface.CHEST)
        self.assertEqual(result.observation.to_engine().reading.screen, "coffre")

    def test_unreadable_title_is_refused(self):
        base = fx.menu_frame("chest27")
        scene = fx.menu_scene(paint(base, base.rects["title"].__class__(base.rects["title"].x, base.rects["title"].y,
                                                                          base.rects["title"].width // 2 + 2,
                                                                          base.rects["title"].height)), SPEC)
        result = read(scene, cursor=parked(base))
        self.assertEqual(result.observation.interface.value, Interface.UNKNOWN)
        self.assertIn("plugin_menu_unknown", {p.code for p in result.observation.problems})

    def test_accepted_title_goes_through_the_policy_only_for_chests(self):
        scene = fx.menu_scene(fx.menu_frame("furnace"), SPEC)
        result = read(scene, cursor=parked(scene))
        self.assertEqual(result.observation.interface.value, Interface.FURNACE)


class TestDimmedChestF3(unittest.TestCase):
    config = dataclasses.replace(CONFIG, f3_style=F3_STYLE)
    left = ("FictiveCraft 0.0 (fictive/none)", "Dimension: test:cave", "XYZ: 100.500 / 65.00000 / 100.500",
            "Block: 100 65 100", "Facing: east (-90.0 / 30.0)")
    right = (None, None, "Targeted Block: 102, 65, 100", "minecraft:chest", "facing: east", "type: single")

    def scene(self, *, left=None, right=None, title="Chest", dimmed=True, in_world=False, scale=2, size=(1280, 720),
              inset=None):
        """``inset`` : ``{ligne: colonnes}`` de décalage vers la gauche de lignes de droite (hors de leur ancrage)."""
        width, height = size
        blank = (world(dataclasses.replace(SPEC, closed=True), scale=scale, width=width, height=height) if in_world
                 else fx.menu_frame("chest27", scale=scale, width=width, height=height, title=title))
        canvas = fx.Canvas(blank.frame.width, blank.frame.height)
        canvas.pixels = bytearray(blank.frame.rgb)
        columns = (self.left if left is None else left, self.right if right is None else right)
        for side, lines in enumerate(columns):
            for slot, line in enumerate(lines):
                if line is None:
                    continue
                # Le texte de droite suit la largeur d'interface du jeu, arrondie au-dessus.
                x = ((-(-canvas.width // scale) - 2 - len(line) * fx.ADVANCE - (inset or {}).get(slot, 0)) * scale
                     if side else 2 * scale)
                y = (2 + 9 * slot) * scale
                canvas.text(x, y, line, scale, color=F3_STYLE.color, shadow=False)
        if dimmed:
            data = np.frombuffer(canvas.pixels, np.uint8).reshape(canvas.height, canvas.width, 3)
            for y, row in enumerate(data):
                ink = (row == F3_STYLE.color).all(axis=1)
                row[ink] = round(67 - 14 * y / canvas.height)
        return dataclasses.replace(blank, frame=canvas.freeze())

    def look(self):
        return read(self.scene(dimmed=False, in_world=True), config=self.config)

    def check_chest(self, scene, second=None, *, memory=None, seq=3):
        return read(scene, second, config=self.config, cursor=parked(scene), memory=memory, seq=seq)

    def test_dimmed_lines_recoup_both_frames_and_can_confirm_the_prior_look(self):
        before = self.look()
        self.assertIsNotNone(before.memory.world)
        opened = self.check_chest(self.scene(), memory=before.memory)
        self.assertEqual(opened.f3.state, F3State.OPEN)
        self.assertEqual(opened.observation.world.dimension.value, "test:cave")
        self.assertEqual(opened.observation.world.position.value, (100.5, 65.0, 100.5))
        self.assertEqual(opened.observation.world.target_block.value, (102, 65, 100))
        self.assertTrue(opened.observation.world.stationary.value)
        self.assertEqual(opened.observation.menu.open_chest.value, (102, 65, 100))
        self.assertEqual(opened.observation.menu.open_chest.source, Source.DERIVED)

    def test_inconsistent_world_burst_cannot_seed_chest_identity(self):
        first, last = burst(self.scene(dimmed=False, in_world=True))
        last = dataclasses.replace(last, seq=first.seq)
        rejected = read_screen(self.config, PROFILE, first, last, session_prefix="scr-test")
        self.assertIn("inconsistent", {problem.code for problem in rejected.problems})
        self.assertIsNone(rejected.memory.world)
        self.assertIsNone(rejected.memory.hands)
        self.assertFalse(rejected.observation.world.empty_hands.ok)
        opened = self.check_chest(self.scene(), memory=rejected.memory)
        self.assertFalse(opened.observation.menu.open_chest.ok)

    def test_closed_f3_and_text_in_the_panel_do_not_supply_world_fields(self):
        scene = self.scene(left=(), right=())
        result = self.check_chest(scene, memory=self.look().memory)
        self.assertEqual(result.f3.state, F3State.CLOSED)
        self.assertFalse(result.observation.world.position.ok)
        self.assertFalse(result.observation.menu.open_chest.ok)

    def test_dimmed_reduced_debug_info_does_not_invent_coordinates(self):
        scene = self.scene(left=self.left[:1], right=())
        profile = fx.fictive_profile(reduced=True)
        result = read(scene, config=self.config, profile=profile, cursor=parked(scene))
        self.assertEqual(result.f3.state, F3State.REDUCED)
        self.assertEqual(result.f3.position.quality, Quality.MASKED)
        self.assertEqual(result.f3.target_block.quality, Quality.MASKED)

    def test_missing_or_contradictory_block_and_missing_target_are_unusable(self):
        for block_line in (None, "Block: 101 65 100"):
            with self.subTest(block_line=block_line):
                left = (*self.left[:3], block_line, self.left[4])
                result = self.check_chest(self.scene(left=left), memory=self.look().memory)
                self.assertFalse(result.f3.position.ok)
                self.assertFalse(result.f3.target_block.ok)
                self.assertFalse(result.observation.menu.open_chest.ok)
        clipped = (*self.right[:3], None, *self.right[4:])
        result = self.check_chest(self.scene(right=clipped), memory=self.look().memory)
        self.assertTrue(result.f3.position.ok)
        self.assertFalse(result.f3.target_block.ok)
        self.assertFalse(result.observation.menu.open_chest.ok)

    def at_geometry(self, scale, size):
        profile = fx.fictive_profile(scale=scale, size=size)
        return profile, dataclasses.replace(fx.reader_config(profile), f3_style=F3_STYLE)

    def test_right_aligned_text_is_anchored_on_the_rounded_up_interface_width(self):
        # La largeur d'interface est ``ceil(largeur / échelle)`` : 2752 / 3 et 2750 / 3 ne tombent pas juste.
        for size, scale in (((1280, 720), 2), ((2752, 900), 3), ((2750, 900), 3), ((2752, 1104), 4)):
            with self.subTest(size=size, scale=scale):
                profile, config = self.at_geometry(scale, size)
                before = read(self.scene(dimmed=False, in_world=True, scale=scale, size=size), config=config,
                              profile=profile)
                scene = self.scene(scale=scale, size=size)
                opened = read(scene, config=config, profile=profile, cursor=parked(scene), memory=before.memory,
                              seq=3)
                self.assertEqual(opened.observation.world.target_block.value, (102, 65, 100))
                self.assertEqual(opened.observation.problems, ())
                self.assertEqual(opened.observation.menu.open_chest.value, (102, 65, 100))

    def test_the_look_that_stops_just_before_the_panel_is_read_a_longer_line_is_not(self):
        """Regard au nord à lacet de trois chiffres, vu en jeu à l'échelle 4 : le texte finit contre le panneau."""
        panel = self.scene().rects["gui"].x // 2
        head, tail = "Facing: east (", ") (-90.0 / 30.0)"
        for spare, readable in ((0, True), (1, False)):
            room = (panel - 2) // fx.ADVANCE - len(head) - len(tail) + spare
            facing = head + "x" * room + tail
            left = (*self.left[:4], *(None,) * 8, facing)
            with self.subTest(spare=spare, gap=panel - 2 - len(facing) * fx.ADVANCE):
                result = self.check_chest(self.scene(left=left), memory=self.look().memory)
                self.assertEqual(result.f3.yaw.ok, readable)

    LONG = "Display: 1280x720 (Fictive Graphics Vendor Corporation)"  # plus large que le bord du panneau

    def covered(self, **options):
        """Cible absente de la colonne de droite dont une longue ligne passe sous le panneau (rangée 12)."""
        scene = self.scene(right=(*(None,) * 12, self.LONG), **options)
        return self.check_chest(scene, memory=self.look().memory)

    def test_a_right_line_cut_by_the_panel_masks_the_target_and_the_observation_is_still_read(self):
        result = self.covered()
        self.assertTrue(result.f3.position.ok)
        for field in (result.f3.target_block, result.f3.target_type):
            self.assertIs(field.quality, Quality.MASKED)
            self.assertIn("panneau", field.evidence)
        self.assertNotIn("target_block", {p.field for p in result.observation.problems})
        engine = result.observation.to_engine()
        self.assertEqual(engine.reading.screen, "coffre")
        self.assertIsNone(engine.reading.target)
        self.assertIsNone(engine.target_type)
        self.assertNotIn("target_block", engine.metadata["provenance"])
        self.assertNotIn("target_type", engine.metadata["provenance"])
        # sans visée recoupée derrière le panneau, l'identité du coffre reste inconnue : ni ``open`` ni
        # ``transfer_exact`` ne peuvent s'appuyer sur cette lecture
        self.assertFalse(result.observation.menu.open_chest.ok)
        self.assertIsNone(engine.open_chest)
        self.assertIsNone(result.memory.menu.open_chest)

    def test_a_line_unreadable_outside_the_panel_still_refuses_the_observation(self):
        # rangée 1 : hors des rangées du panneau, texte décalé hors de l'ancrage de droite ⇒ illisible
        for right in ((None, "Mem: 40 400/1000MB"), (None, "Mem: 40 400/1000MB", None, None, None, None, None, None,
                                                       None, None, None, None, self.LONG)):
            with self.subTest(rows=len(right)):
                scene = self.scene(right=right, inset={1: 20})
                result = self.check_chest(scene, memory=self.look().memory)
                self.assertIs(result.f3.target_block.quality, Quality.UNREADABLE)
                caught = refusal(result, "unreadable")
                self.assertEqual(tuple(caught.names), ("target_block", "target_type"))

    def test_the_game_view_never_publishes_a_masked_target(self):
        for quality in (Quality.MASKED, Quality.UNREADABLE):
            with self.subTest(quality=quality):
                result = self.look()
                world_ = dataclasses.replace(result.observation.world, target_block=Field.unknown(quality, T),
                                             target_type=Field.unknown(quality, T))
                refusal(dataclasses.replace(result, observation=dataclasses.replace(result.observation, world=world_)),
                        quality.value, field="target_block")

    def test_wrong_title_or_target_attributes_break_the_chest_identity(self):
        before = self.look()
        rejected = self.check_chest(self.scene(title="Shop"), memory=before.memory)
        self.assertIsNone(rejected.observation.menu)
        self.assertIsNone(rejected.memory.world)
        for prop in ("type: left", "type: unknown"):
            with self.subTest(prop=prop):
                other = self.scene(right=(*self.right[:-1], prop))
                result = self.check_chest(other, memory=before.memory)
                self.assertFalse(result.observation.menu.open_chest.ok)
        after = self.check_chest(self.scene(), memory=rejected.memory)
        self.assertFalse(after.observation.menu.open_chest.ok)

    def test_transition_or_incompatible_dimension_does_not_restore_identity(self):
        before = self.look()
        scene = self.scene()
        for first in (self.scene(dimmed=False), self.scene(title="Shop"),
                      self.scene(left=(self.left[0], "Dimension: test:other", *self.left[2:]))):
            with self.subTest():
                changed = self.check_chest(first, scene, memory=before.memory)
                self.assertFalse(changed.observation.menu.open_chest.ok)
                self.assertIsNone(changed.memory.world)
        opened = self.check_chest(scene, memory=before.memory)
        target_hidden = self.scene(right=())
        obscured = self.check_chest(target_hidden, memory=opened.memory, seq=5)
        self.assertFalse(obscured.f3.target_block.ok)
        self.assertFalse(obscured.observation.menu.open_chest.ok)
        returned = self.check_chest(scene, memory=obscured.memory, seq=7)
        self.assertFalse(returned.observation.menu.open_chest.ok)


class TestParking(unittest.TestCase):
    def test_cursor_on_an_occupied_slot_makes_the_slots_unknown_and_asks_to_park(self):
        scene = chest()
        on_slot = CursorState(True, scene.truth["centers"][1])
        result = read(scene, cursor=on_slot, memory=read(world()).memory)
        self.assertTrue(result.needs_parking)
        self.assertIsNotNone(result.parking_point)
        self.assertIn("cursor_not_parked", {p.code for p in result.observation.problems})
        engine = result.observation.to_engine()
        self.assertIsNone(engine.chest_slots)  # jamais une case vide
        self.assertFalse(engine.cursor_empty)

    def test_parking_point_is_neutral(self):
        scene = chest()
        result = read(scene, cursor=CursorState(False, None), memory=read(world()).memory)
        self.assertTrue(result.needs_parking)
        point = result.parking_point
        gui = result.interface.layout.region("gui")
        self.assertTrue(gui.contains(point))
        self.assertFalse(any(rect.contains(point) for rect in result.interface.layout.slots))
        # Garé là, tout se lit.
        again = read(scene, cursor=CursorState(True, point), memory=result.memory)
        self.assertFalse(again.needs_parking)
        self.assertNotIn("cursor_not_parked", {p.code for p in again.observation.problems})
        self.assertIsNotNone(again.observation.to_engine().chest_slots)

    def test_cursor_on_an_empty_slot_needs_no_parking(self):
        scene = chest()
        result = read(scene, cursor=CursorState(True, scene.truth["centers"][5]), memory=read(world()).memory)
        # Les autres cases sont lisibles ; seule une case occupée sous le curseur imposerait de garer.
        self.assertFalse(result.needs_parking)
        self.assertIsNotNone(result.observation.to_engine().chest_slots)

    def test_unreadable_icons_do_not_ask_for_parking(self):
        scene = chest()
        config = dataclasses.replace(CONFIG, icons=None)
        result = read(scene, cursor=parked(scene), memory=read(world()).memory, config=config)
        self.assertFalse(result.needs_parking)  # le curseur n'est pas en cause
        self.assertIsNone(result.observation.to_engine().chest_slots)

    def test_the_world_view_never_asks_to_park(self):
        self.assertFalse(read(world()).needs_parking)

    def test_cursor_reach_matches_the_reader(self):
        reach = cursor_reach(CursorState(True, (640, 360)), 2)
        self.assertEqual((reach.width, reach.height), (36, 36))
        self.assertTrue(reach.contains((640, 360)))


class TestContinuity(unittest.TestCase):
    def test_small_moves_keep_the_session(self):
        first = read(world())
        second = read(world(dataclasses.replace(SPEC, position=(100.8, 65.0, 100.5))), memory=first.memory,
                      seq=3, at=T + 0.5)
        self.assertEqual(second.memory.epoch, 0)
        self.assertEqual(second.observation.session_id, first.observation.session_id)
        self.assertIsNone(second.epoch_break)

    def test_dimension_change_opens_a_new_epoch(self):
        first = read(world())
        nether = world(dataclasses.replace(SPEC, dimension="minecraft:the_nether"))
        second = read(nether, memory=first.memory, seq=3, at=T + 0.5)
        self.assertEqual(second.epoch_break, "dimension modifiée")
        self.assertEqual(second.observation.session_id, "scr-test-1")
        self.assertIn("session_epoch", {p.code for p in second.observation.problems})
        self.assertEqual(second.memory.epoch, 1)

    def test_impossible_jump_opens_a_new_epoch(self):
        first = read(world())
        far = world(dataclasses.replace(SPEC, position=(180.5, 65.0, 100.5), target=(182, 65, 100)))
        second = read(far, memory=first.memory, seq=3, at=T + 0.5)
        self.assertIn("saut", second.epoch_break)
        self.assertEqual(second.observation.session_id, "scr-test-1")
        # Même distance mais sur un temps suffisant : pas de rupture.
        slow = read(far, memory=first.memory, seq=3, at=T + 5)
        self.assertIsNone(slow.epoch_break)

    def test_profile_or_window_change_opens_a_new_epoch(self):
        first = read(world())
        other_profile = fx.fictive_profile(version="9.9")
        config = fx.reader_config(other_profile)
        second = read(world(), memory=first.memory, seq=3, at=T + 0.5, profile=other_profile, config=config)
        self.assertEqual(second.epoch_break, "profil client modifié")
        third = read(world(), memory=first.memory, seq=3, at=T + 0.5, win=fx.window(pid=1))
        self.assertEqual(third.epoch_break, "fenêtre ou processus modifié")

    def test_epoch_break_drops_the_derived_memory(self):
        before = read(world())
        scene = chest(dataclasses.replace(SPEC, dimension="minecraft:the_nether"))
        result = read(scene, cursor=parked(scene), memory=before.memory, seq=3, at=T + 0.5)
        self.assertEqual(result.observation.menu.open_chest.quality, Quality.MASKED)


class TestClickEvidence(unittest.TestCase):
    """Garde du clic de bout en bout sur des trames : un changement entre la lecture et le survol est refusé."""

    SLOT = 1
    OTHER = [None, ("minecraft:coal", 9)] + [None] * 61

    def setUp(self):
        self.scene = chest()
        self.park = parked(self.scene)
        self.reading = read(self.scene, cursor=self.park, memory=read(world()).memory)  # lecture complète garée
        self.center = self.scene.truth["centers"][self.SLOT]
        self.over = CursorState(True, self.center)
        self.style = CONFIG.menu_style

    def frame(self, slots=None, hover=False):
        return fx.menu_scene(fx.menu_frame("chest27", slots=slots, hover_slot=self.SLOT if hover else None), SPEC)

    def captured(self, fixture, seq, at, cursor):
        return fx.captured(fixture, seq, at, cursor=cursor)

    def evidence(self, *, before_hover=None, after_recheck=None, between=None, recheck=True):
        """Trames d'un clic : survol, relecture garée, survol ; ``*_slots`` : contenu de la case à cet instant."""
        slots_h1, slots_p, slots_h2 = before_hover, between or before_hover, after_recheck or before_hover
        frames = [
            hovered_confirmation(self.captured(self.frame(slots_h1, True), 3, T + 0.60, self.over), PROFILE,
                                 self.SLOT, style=self.style)]
        if recheck:
            frames.append(parked_confirmation(self.captured(self.frame(slots_p), 4, T + 0.66, self.park), PROFILE,
                                              self.SLOT, style=self.style))
        frames.append(hovered_confirmation(self.captured(self.frame(slots_h2, True), 5, T + 0.72, self.over),
                                           PROFILE, self.SLOT, style=self.style))
        hover_frame = self.frame(slots_h2, True)
        hovered = read_interface(hover_frame.frame, PROFILE, captured_at=T + 0.72, cursor=self.over,
                                 style=self.style, contents=False)
        target = click_target_with_parked(hovered, self.reading.interface, self.reading.cursor, self.SLOT)
        return frames, target

    def decide(self, frames, target, *, policy=None, now=T + 0.8):
        return click_permission(self.reading.observation, self.over, now, policy or ScreenPolicy.strict(),
                                profile=PROFILE, current_window=fx.window(), confirmations=frames, target=target)

    def test_nominal_bracketed_click_is_allowed(self):
        frames, target = self.evidence()
        self.assertIsNotNone(target.parked_thumbnail)
        self.assertNotEqual(target.parked_thumbnail, target.thumbnail)
        self.assertEqual([f.parked for f in frames], [False, True, False])
        self.assertEqual(self.decide(frames, target), (True, ClickMotif.ALLOWED))

    def test_other_slots_may_change_freely(self):
        slots = [None] * 63
        slots[1], slots[1 + 5] = ("minecraft:cobblestone", 64), ("minecraft:coal", 3)
        self.assertEqual(self.scene.truth["slots"][1], ("minecraft:cobblestone", 64))
        frames, target = self.evidence(before_hover=slots)
        self.assertEqual(self.decide(frames, target), (True, ClickMotif.ALLOWED))

    def test_content_swapped_between_reading_and_hover_is_refused(self):
        """La faille de la garde antérieure : les trames survolées s'accordent entre elles, pas avec la lecture."""
        frames, target = self.evidence(before_hover=self.OTHER)
        self.assertEqual(self.decide(frames, target), (False, ClickMotif.CONTENT_CHANGED))
        # Sans la relecture garée, la garde antérieure laissait passer ce clic.
        no_recheck, old_target = self.evidence(before_hover=self.OTHER, recheck=False)
        old = self.decide(no_recheck, dataclasses.replace(old_target, parked_thumbnail=None),
                          policy=ScreenPolicy(require_parked_recheck=False))
        self.assertEqual(old, (True, ClickMotif.ALLOWED))
        self.assertEqual(self.decide(no_recheck, old_target), (False, ClickMotif.PARKED_RECHECK_MISSING))

    def test_count_change_alone_is_refused(self):
        fewer = [None, ("minecraft:cobblestone", 32)] + [None] * 61
        frames, target = self.evidence(before_hover=fewer)
        self.assertEqual(self.decide(frames, target), (False, ClickMotif.CONTENT_CHANGED))

    def test_content_swapped_between_hover_and_recheck_is_refused(self):
        frames, target = self.evidence(between=self.OTHER)
        self.assertFalse(self.decide(frames, target)[0])
        frames, target = self.evidence(between=self.OTHER, after_recheck=self.OTHER)
        self.assertFalse(self.decide(frames, target)[0])

    def test_content_swapped_after_the_recheck_is_refused(self):
        frames, target = self.evidence(after_recheck=self.OTHER)
        self.assertEqual(self.decide(frames, target)[1], ClickMotif.FRAMES_DISCORDANT)

    def test_target_builder_refuses_unsafe_evidence(self):
        frames, target = self.evidence()
        hover_frame = self.frame(None, True)
        hovered = read_interface(hover_frame.frame, PROFILE, captured_at=T, cursor=self.over, style=self.style,
                                 contents=False)
        with self.assertRaises(Uncertain):  # la lecture garée avait le curseur sur la case visée
            click_target_with_parked(hovered, self.reading.interface, self.over, self.SLOT)
        with self.assertRaises(Uncertain):
            click_target_with_parked(hovered, self.reading.interface, CursorState(False, None), self.SLOT)
        other_menu = read(fx.menu_scene(fx.menu_frame("chest54", 2, 1280, 800), SPEC), cursor=self.park)
        with self.assertRaises(Uncertain):  # autre menu
            click_target_with_parked(hovered, other_menu.interface, self.park, self.SLOT)
        tooltip = fx.menu_scene(fx.menu_frame("chest27", cover_slot=self.SLOT), SPEC)
        covered = read(tooltip, cursor=self.park)
        with self.assertRaises(Uncertain):  # case non vérifiée sur la lecture garée
            click_target_with_parked(hovered, covered.interface, self.park, self.SLOT)

    def test_confirmation_helpers_record_the_cursor(self):
        hover = hovered_confirmation(self.captured(self.frame(None, True), 3, T + 0.6, self.over), PROFILE, 1,
                                     style=self.style)
        away = parked_confirmation(self.captured(self.frame(None), 4, T + 0.7, self.park), PROFILE, 1,
                                   style=self.style)
        self.assertEqual((hover.parked, hover.cursor_xy), (False, self.center))
        self.assertEqual((away.parked, away.cursor_xy), (True, self.scene.truth["park"]))
        self.assertNotEqual(hover.thumbnail, away.thumbnail)


class TestPerformance(unittest.TestCase):
    @staticmethod
    def median_read(config, profile, first, last, memory=None, trials=5):
        """Médiane de plusieurs lectures (la première, qui chauffe les caches de numpy, n'est pas comptée)."""
        read_screen(config, profile, first, last, session_prefix="p", memory=memory)
        timings = []
        for _ in range(trials):
            started = time.perf_counter()
            result = read_screen(config, profile, first, last, session_prefix="p", memory=memory)
            timings.append(time.perf_counter() - started)
        return sorted(timings)[len(timings) // 2], result

    def test_world_view_with_f3_budget_at_2752x1104(self):
        """Vue de jeu de la qualification (échelle 4, F3 ouvert) : la lecture précédente prenait ~0,5 s sur cette
        scène (~0,75 s sur la capture réelle) ; elle est ici bien en dessous du budget, qui garde de la marge pour
        une machine chargée mais échoue si une lecture de toute la trame revient."""
        width, height, scale = 2752, 1104, 4
        profile = fx.fictive_profile(scale, (width, height))
        config = fx.reader_config(profile)
        spec = dataclasses.replace(SPEC, target_props=("facing: east", "type: left"))
        first, last = burst(fx.world_scene(spec, scale, width, height))
        median, result = self.median_read(config, profile, first, last)
        self.assertEqual(result.observation.interface.value, Interface.WORLD)
        self.assertEqual(result.f3.state, F3State.OPEN)
        self.assertEqual(result.observation.problems, ())
        print(f"\n[mesure] vue de jeu avec F3 à {width}x{height} (échelle {scale}) : {median * 1000:.0f} ms (médiane)")
        self.assertLess(median, 0.200)

    def test_open_chest_with_templates_budget_at_2752x1104(self):
        """Coffre double ouvert, lecteur d'icônes composite (apprises puis gabarits), F3 assombri derrière le panneau.
        Échelle 3 : à l'échelle 4 de cette fenêtre, le panneau de la fixture recouvre la ligne du type de bloc visé."""
        width, height, scale = 2752, 1104, 3
        profile = fx.fictive_profile(scale, (width, height))
        learned = fx.fictive_icon_reader(profile)
        icons = CompositeIconReader(IconGeometry(scale), learned=learned, templates=build(catalog(), [COAL, TORCH]))
        config = fx.reader_config(profile, icons=icons)
        spec = dataclasses.replace(SPEC, target_props=("facing: east", "type: left"))
        before = read_screen(config, profile, *burst(fx.world_scene(spec, scale, width, height)), session_prefix="p")
        stacks = [None] * 90
        for index in range(0, 54, 3):
            stacks[index] = (fx.FICTIVE_ITEMS[index % len(fx.FICTIVE_ITEMS)], 5 + index)
        for index in range(54, 90, 2):
            stacks[index] = (fx.FICTIVE_ITEMS[index % len(fx.FICTIVE_ITEMS)], 3)
        scene = fx.menu_scene(fx.menu_frame("chest54", scale, width, height, slots=stacks), spec)
        first, last = burst(scene, first_cursor=CursorState(True, scene.truth["park"]), seq=3, at=T + 1)
        median, result = self.median_read(config, profile, first, last, memory=before.memory)
        self.assertEqual(result.observation.interface.value, Interface.CHEST)
        self.assertIsNotNone(result.observation.to_engine().chest_slots)
        identified = [slot.item.value for slot in result.observation.menu.slots if slot.item.ok and slot.item.value]
        self.assertEqual(len(identified), 18 + 18)  # chaque pile posée est identifiée, rien n'est inventé
        print(f"\n[mesure] coffre ouvert avec gabarits à {width}x{height} (échelle {scale}) : {median * 1000:.0f} ms "
              "(médiane)")
        self.assertLess(median, 0.250)


if __name__ == "__main__":
    unittest.main()
