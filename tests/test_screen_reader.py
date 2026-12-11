import dataclasses
import json
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import screen_fixtures as fx
from minecraftia.screen_contracts import CursorState, Rect
from minecraftia.screen_f3 import DEFAULT_FORMAT
from minecraftia.screen_menus import read_interface
from minecraftia.screen_observation import Interface, Quality, ScreenUncertain, Source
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


def chest(spec=SPEC, **options):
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

    def test_stale_frames_are_refused_by_age(self):
        result = read(world())
        refusal(result, "stale", now=T + 1.6)
        self.assertIsNotNone(result.observation.to_engine(now=T + 0.5))

    def test_unknown_phase_is_masked_until_l9(self):
        result = read(world(), config=dataclasses.replace(CONFIG, phase=ReaderConfig.__dataclass_fields__[
            "phase"].default))
        self.assertFalse(result.observation.world.phase.ok)
        refusal(result, "masked")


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


class TestHud(unittest.TestCase):
    def hud(self, **options):
        fixture = fx.hud_frame(2, 1280, 720, **options)
        return read_hud(fixture.frame, 2, captured_at=T), fixture

    def test_both_hands_empty(self):
        reading, _ = self.hud(selected=4)
        self.assertEqual((reading.selected.value, reading.empty_hands.value), (4, True))
        self.assertEqual(reading.empty_hands.source, Source.DERIVED)
        self.assertLess(reading.empty_hands.confidence, 1.0)

    def test_item_in_the_selected_slot_or_the_offhand(self):
        hotbar = [None] * 9
        hotbar[2] = ("minecraft:torch", 1)
        self.assertFalse(self.hud(hotbar=hotbar, selected=2)[0].empty_hands.value)
        # Un objet dans une autre case de la barre n'occupe pas la main.
        self.assertTrue(self.hud(hotbar=hotbar, selected=3)[0].empty_hands.value)
        self.assertFalse(self.hud(offhand=("minecraft:coal", 4), selected=3)[0].empty_hands.value)

    def test_selection_marker_missing_or_ambiguous_is_unreadable(self):
        fixture = fx.hud_frame(2, 1280, 720, selected=1)
        left = (1280 - 182 * 2) // 2
        top = 720 - 23 * 2
        hidden = paint(fixture, Rect(left + 20 * 1 * 2, top - 2, 44, 2), (30, 30, 30))
        result = read_hud(hidden.frame, 2, captured_at=T)
        self.assertFalse(result.empty_hands.ok)
        self.assertEqual(result.empty_hands.quality, Quality.UNREADABLE)
        both = paint(fixture, Rect(left + 20 * 5 * 2, top - 2, 44, 2), (255, 255, 255))
        both = paint(both, Rect(left + 20 * 5 * 2, top + 42, 44, 2), (255, 255, 255))
        self.assertFalse(read_hud(both.frame, 2, captured_at=T).empty_hands.ok)

    def test_covered_frames_are_never_read_as_empty(self):
        fixture = fx.hud_frame(2, 1280, 720, selected=0)
        left = (1280 - 182 * 2) // 2
        top = 720 - 23 * 2
        selected_cell = Rect(left + 2, top + 2, 36, 36)
        self.assertFalse(read_hud(paint(fixture, selected_cell).frame, 2, captured_at=T).empty_hands.ok)
        offhand = Rect(left - 58, top + 2, 36, 36)
        self.assertFalse(read_hud(paint(fixture, offhand).frame, 2, captured_at=T).empty_hands.ok)
        # Une main occupée reste établie même si l'autre est masquée : elle n'est pas vide.
        occupied = fx.hud_frame(2, 1280, 720, selected=0, hotbar=[("minecraft:torch", 1)] + [None] * 8)
        covered = paint(occupied, offhand)
        self.assertFalse(read_hud(covered.frame, 2, captured_at=T).empty_hands.value)

    def test_other_scales_and_invalid_input(self):
        fixture = fx.hud_frame(3, 1920, 1080, selected=8)
        reading = read_hud(fixture.frame, 3, captured_at=T)
        self.assertEqual((reading.selected.value, reading.empty_hands.value), (8, True))
        self.assertFalse(read_hud(fixture.frame, 2, captured_at=T).empty_hands.ok)  # mauvaise échelle
        self.assertFalse(read_hud("trame", 2, captured_at=T).empty_hands.ok)
        with self.assertRaises(Uncertain):
            HudStyle(width=0)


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
        # Hypothèse du format (à qualifier) : droite = sens horaire, gauche = antihoraire.
        cases = {("east", "right"): (102, 65, 101), ("east", "left"): (102, 65, 99),
                 ("north", "right"): (103, 65, 100), ("north", "left"): (101, 65, 100),
                 ("south", "right"): (101, 65, 100), ("west", "right"): (102, 65, 99)}
        for (facing, kind), expected in cases.items():
            with self.subTest(facing=facing, kind=kind):
                field = self.partner(self.lines(f"facing: {facing}", f"type: {kind}"))
                self.assertEqual(field.value, expected)
        flipped = ChestStateFormat(right_turns_clockwise=False)
        self.assertEqual(self.partner(self.lines("facing: east", "type: right"), flipped).value, (102, 65, 99))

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
        self.assertEqual(read(scene).observation.world.target_chest_partner.value, (102, 65, 99))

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

    def test_double_chest_identity_has_both_halves(self):
        spec = dataclasses.replace(SPEC, target_props=("facing: east", "type: left"))
        profile = fx.fictive_profile(2, (1280, 800))
        before = read(fx.world_scene(spec, 2, 1280, 800), profile=profile, config=fx.reader_config(profile))
        scene = fx.menu_scene(fx.menu_frame("chest54", 2, 1280, 800), spec)
        after = read(scene, cursor=parked(scene), memory=before.memory, profile=profile,
                     config=fx.reader_config(profile))
        engine = after.observation.to_engine()
        self.assertEqual((engine.open_chest, engine.metadata["open_chest_partner"]),
                         ((102, 65, 100), (102, 65, 99)))
        self.assertEqual(len(engine.chest_slots), 54)

    def test_menu_without_a_prior_look_has_no_identity_and_unknown_hands(self):
        scene = chest()
        result = read(scene, cursor=parked(scene))
        menu = result.observation.menu
        self.assertEqual((menu.open_chest.quality, menu.open_chest_partner.quality), (Quality.MASKED,) * 2)
        refusal(result, "masked")  # mains non connues : le moteur refuse plutôt que de les deviner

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
        _, opened = self.open_chest()
        scene = chest(dataclasses.replace(SPEC, position=(100.6, 65.0, 100.5)))
        moved = read(scene, cursor=parked(scene), memory=opened.memory, at=T + 1, seq=10)
        self.assertIn(("inconsistent", "menu.open_chest"), {(p.code, p.field) for p in moved.observation.problems})
        refusal(moved, "inconsistent")

    def test_looking_at_something_else_clears_the_menu_memory(self):
        _, opened = self.open_chest()
        closed = read(world(), memory=opened.memory, at=T + 1, seq=10)
        self.assertIsNone(closed.memory.menu)
        self.assertEqual(closed.observation.to_engine().reading.screen, "jeu")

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
        base = self.frame(None)
        self.assertEqual(self.scene.truth["slots"][1], ("minecraft:cobblestone", 64))
        frames, target = self.evidence(before_hover=slots)
        self.assertEqual(self.decide(frames, target), (True, ClickMotif.ALLOWED))
        del base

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
    def test_full_observation_budget_at_1080p(self):
        profile = fx.fictive_profile(3, (1920, 1080))
        config = fx.reader_config(profile)
        spec = dataclasses.replace(SPEC, target_props=("facing: east", "type: left"))
        before = read_screen(config, profile, *burst(fx.world_scene(spec, 3, 1920, 1080)), session_prefix="p")
        scene = fx.menu_scene(fx.menu_frame("chest54", 3, 1920, 1080), spec)
        first, last = burst(scene, first_cursor=CursorState(True, scene.truth["park"]), seq=3, at=T + 1)
        timings = []
        for _ in range(3):
            started = time.perf_counter()
            result = read_screen(config, profile, first, last, session_prefix="p", memory=before.memory)
            timings.append(time.perf_counter() - started)
        self.assertEqual(result.observation.interface.value, Interface.CHEST)
        self.assertIsNotNone(result.observation.to_engine().chest_slots)
        best = min(timings)
        print(f"\n[mesure] observation complète (rafale, F3 + coffre double) à 1920x1080 : {best * 1000:.0f} ms")
        self.assertLess(best, 0.300)


if __name__ == "__main__":
    unittest.main()
