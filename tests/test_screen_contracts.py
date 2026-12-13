import dataclasses
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import screen_fixtures as fx
from minecraftia.engine import MAX_AGE, Observation, same_evidence
from minecraftia.screen_contracts import CapturedFrame, FrameLike, FrameSource, Rect, region
from minecraftia.screen_observation import (
    METADATA_KEYS,
    NOT_READ,
    Field,
    Interface,
    MenuReading,
    Problem,
    Quality,
    ScreenObservation,
    ScreenUncertain,
    SlotReading,
    Source,
    WorldReading,
    jsonable,
)
from minecraftia.screen_profile import ClientProfile, OptionsReading, ProfileReason
from minecraftia.screen_reading import FixedLayout
from minecraftia.state import Uncertain

T = 100.0


def ok(value, at=T, source=Source.SCREEN, confidence=0.9):
    return Field.valid(value, source, confidence, at, "test")


def bad(quality, at=T):
    return Field.unknown(quality, at, "test")


def world(**changes):
    base = WorldReading(
        position=ok((12.5, 64.0, -7.25)), yaw=ok(180.0), pitch=ok(10.0), dimension=ok("minecraft:overworld"),
        target_block=ok((3, 64, -5)), target_type=ok("chest"), stationary=ok(True, source=Source.DERIVED),
        empty_hands=ok(True, source=Source.DERIVED), phase=ok("jour", source=Source.DERIVED),
        day_tick=ok(1000, source=Source.DERIVED, confidence=0.5), target_chest_partner=ok(None))
    return dataclasses.replace(base, **changes)


def slot(index, item=None, count=None, at=T, item_q=None):
    item_field = bad(item_q, at) if item_q else ok(item, at)
    return SlotReading(index, (50 + index * 4, 60 + (index // 9) * 4), item_field, ok(count, at))


def chest_menu(rows=3, at=T, **changes):
    slots = [slot(i) for i in range(rows * 9 + 36)]
    slots[0] = slot(0, "minecraft:cobblestone", 64)
    slots[rows * 9] = slot(rows * 9, "minecraft:torch", 3)
    menu = MenuReading(kind=ok(Interface.CHEST, at), title=ok("Chest", at), slots=tuple(slots),
                       cursor_empty=ok(True, at), fingerprint="chest-27-s2",
                       open_chest=ok((3, 64, -5), at, Source.DERIVED), open_chest_partner=ok(None, at, Source.DERIVED))
    return dataclasses.replace(menu, **changes)


def observation(menu=None, interface=Interface.WORLD, **changes):
    values = dict(session_id="scr-1-1-abc", seq=5, captured_at=T, window=fx.window(1280, 720),
                  profile_fingerprint="fp", world=world(), menu=menu, problems=(), interface=ok(interface))
    values.update(changes)
    return ScreenObservation(**values)


def chest_observation(**menu_changes):
    return observation(chest_menu(**menu_changes), Interface.CHEST)


class FieldTests(unittest.TestCase):
    def test_value_must_be_unknown_when_not_ok(self):
        with self.assertRaises(Uncertain):
            Field(1, Quality.UNREADABLE, Source.SCREEN, 0.0, T)
        with self.assertRaises(Uncertain):
            Field(1, Quality.OK, Source.UNKNOWN, 0.5, T)

    def test_confidence_and_timestamp_must_be_finite(self):
        for confidence in (float("nan"), -0.1, 1.5):
            with self.assertRaises(Uncertain):
                Field.valid(1, Source.SCREEN, confidence, T)
        with self.assertRaises(Uncertain):
            Field.valid(1, Source.SCREEN, 0.5, float("inf"))

    def test_unknown_factory_and_immutability(self):
        field = Field.unknown(Quality.MASKED)
        self.assertIsNone(field.value)
        self.assertFalse(field.ok)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            field.value = 3
        with self.assertRaises(Uncertain):
            Field.unknown(Quality.OK)

    def test_json_round_trip(self):
        data = json.loads(json.dumps(observation(chest_menu(), Interface.CHEST).to_dict(), allow_nan=False))
        self.assertEqual(data["world"]["position"]["quality"], "ok")
        self.assertEqual(data["world"]["position"]["value"], [12.5, 64.0, -7.25])
        self.assertEqual(data["interface"]["value"], "chest")
        self.assertEqual(data["menu"]["slots"][0]["item"]["value"], "minecraft:cobblestone")
        with self.assertRaises(Uncertain):
            jsonable({"x": float("nan")})


class ContractTests(unittest.TestCase):
    def test_runtime_frame_satisfies_frame_like(self):
        try:
            from runtime.win_capture import Frame
        except ImportError as exc:  # plateforme sans ctypes.wintypes
            self.skipTest(str(exc))
        frame = Frame(2, 1, bytes(6))
        self.assertIsInstance(frame, FrameLike)
        self.assertEqual(region(frame, Rect(1, 0, 1, 1)), bytes(3))
        self.assertIsInstance(fx.Canvas(2, 2).freeze(), FrameLike)

    def test_src_does_not_import_runtime(self):
        for path in (Path(__file__).resolve().parents[1] / "src" / "minecraftia").glob("screen_*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("import runtime", text)
            self.assertNotIn("from runtime", text)

    def test_captured_frame_validation_and_immutability(self):
        captured = fx.captured(fx.f3_frame(320, 240, 1))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            captured.seq = 9
        with self.assertRaises(Uncertain):
            CapturedFrame(1, fx.FakeFrame(2, 2, bytes(5)), captured.window, captured.cursor, T, T)
        with self.assertRaises(Uncertain):
            dataclasses.replace(captured, captured_at=float("nan"))

    def test_region_bounds_and_rect(self):
        frame = fx.Canvas(4, 4, (1, 2, 3)).freeze()
        self.assertEqual(region(frame, Rect(1, 1, 2, 2)), bytes((1, 2, 3)) * 4)
        with self.assertRaises(Uncertain):
            region(frame, Rect(3, 3, 2, 2))
        with self.assertRaises(Uncertain):
            Rect(0, 0, 0, 1)
        self.assertEqual(Rect(2, 2, 4, 4).center, (4, 4))

    def test_frame_source_protocol_with_barrier(self):
        first, second = fx.frozen_pair(fx.black_frame(64, 48))
        source = fx.ScriptedFrameSource([first, second])
        self.assertEqual(source.grab(not_before=100.1).seq, 2)
        with self.assertRaises(Uncertain):
            source.grab(not_before=200.0)
        self.assertTrue(callable(FrameSource.grab) and callable(FrameSource.guard))
        source.guard()
        self.assertEqual(source.guards, 1)

    def test_window_identity(self):
        a, b = fx.window(), fx.window(origin=(5, 5))
        self.assertEqual(a.size, (1280, 720))
        self.assertTrue(a.same_window(fx.window()))
        self.assertFalse(a.same_window(b))

    def test_layout_model_and_profile_types(self):
        layout = FixedLayout(2, (1280, 720), {"title": Rect(0, 0, 10, 10)}, {Interface.CHEST: (Rect(0, 0, 4, 4),)})
        self.assertEqual(layout.region("title"), Rect(0, 0, 10, 10))
        self.assertIsNone(layout.region("absent"))
        self.assertEqual(layout.slot_rects(Interface.INVENTORY), ())
        with self.assertRaises(TypeError):
            layout.regions["x"] = Rect(0, 0, 1, 1)
        options = OptionsReading(True, (("guiScale", "2"), ("guiScale", "3")), ("guiScale",))
        self.assertEqual(options.get("guiScale"), "3")
        self.assertEqual(OptionsReading(False).get("fov", "?"), "?")

    def test_profile_reasons_and_fingerprint(self):
        profile = ClientProfile((1280, 720))
        self.assertIn(ProfileReason.UNKNOWN_KEYS, profile.reasons)
        self.assertEqual(ProfileReason.UNKNOWN_KEYS, "unknown_keys")
        known = dataclasses.replace(profile, version=ok("1.20.6", None, Source.SCREEN), gui_scale=ok(2, None),
                                    key_codes=ok((("forward", 0x11),), None, Source.CONFIG))
        self.assertEqual(known.reasons, ())
        self.assertEqual(known.fingerprint, dataclasses.replace(known, fov=ok(70.0, None)).fingerprint)
        self.assertNotEqual(known.fingerprint, dataclasses.replace(known, gui_scale=ok(3, None)).fingerprint)
        self.assertNotEqual(profile.fingerprint, ClientProfile((1280, 721)).fingerprint)
        self.assertNotEqual(profile.fingerprint, dataclasses.replace(profile, language=ok("fr_fr")).fingerprint)


class ToEngineTests(unittest.TestCase):
    def test_world_observation(self):
        result = observation().to_engine(now=T + 0.5)
        self.assertIsInstance(result, Observation)
        self.assertEqual((result.session_id, result.tick, result.captured_at, result.size),
                         ("scr-1-1-abc", 5, T, (1280, 720)))
        reading = result.reading
        self.assertEqual((reading.position, reading.screen, reading.phase, reading.stationary, reading.target),
                         ((12.5, 64.0, -7.25), "jeu", "jour", True, (3, 64, -5)))
        self.assertEqual(reading.day_tick, 1000)
        self.assertEqual(result.target_type, "chest")
        self.assertIsNone(result.chest_slots)
        self.assertEqual(set(result.metadata), set(METADATA_KEYS))
        self.assertIs(result.metadata["integrated"], False)
        self.assertIs(result.metadata["focused"], True)
        self.assertEqual(result.metadata["pid"], 4242)

    def test_metadata_is_deterministic_and_json_safe(self):
        first, second = observation().to_engine(), observation().to_engine()
        self.assertEqual(first.metadata, second.metadata)
        self.assertEqual(first, second)
        provenance = first.metadata["provenance"]
        self.assertEqual(provenance["position"], ["screen", 0.9])
        self.assertEqual(provenance["stationary"], ["derived", 0.9])
        text = json.dumps(first.public(), allow_nan=False, sort_keys=True)
        self.assertNotIn("captured_at", text)
        self.assertNotIn("age", provenance)
        self.assertTrue(all(isinstance(v, list) and len(v) == 2 for v in provenance.values()))
        self.assertTrue(same_evidence(first, second))

    def test_chest_observation(self):
        result = chest_observation().to_engine()
        self.assertEqual(result.reading.screen, "coffre")
        self.assertEqual(len(result.chest_slots), 27)
        self.assertEqual(len(result.player_slots), 36)
        self.assertEqual(result.chest_slots[0], ("minecraft:cobblestone", 64))
        self.assertIsNone(result.chest_slots[1])
        self.assertEqual(result.player_slots[0], ("minecraft:torch", 3))
        self.assertTrue(result.cursor_empty)
        self.assertEqual(result.open_chest, (3, 64, -5))
        self.assertIsNone(result.metadata["open_chest_partner"])
        self.assertEqual(len(result.metadata["menu_slot_centers"]), 63)
        self.assertEqual(result.metadata["menu_id"], "chest-27-s2")

    def test_double_chest_needs_partner(self):
        slots = tuple(slot(i) for i in range(54 + 36))
        menu = dataclasses.replace(chest_menu(), slots=slots)
        with self.assertRaises(ScreenUncertain) as caught:
            observation(menu, Interface.CHEST).to_engine()
        self.assertEqual(caught.exception.code, "inconsistent")
        menu = dataclasses.replace(menu, open_chest_partner=ok((4, 64, -5)))
        self.assertEqual(observation(menu, Interface.CHEST).to_engine().metadata["open_chest_partner"], (4, 64, -5))

    def test_unreadable_slot_makes_group_unknown_never_empty(self):
        menu = chest_menu()
        slots = list(menu.slots)
        slots[1] = slot(1, item_q=Quality.UNREADABLE)
        result = observation(dataclasses.replace(menu, slots=tuple(slots)), Interface.CHEST).to_engine()
        self.assertIsNone(result.chest_slots)
        self.assertIsNotNone(result.player_slots)
        slots[40] = SlotReading(40, slots[40].center, ok("minecraft:torch"), bad(Quality.UNREADABLE))
        result = observation(dataclasses.replace(menu, slots=tuple(slots)), Interface.CHEST).to_engine()
        self.assertIsNone(result.player_slots)

    def test_invalid_slot_content_is_unknown(self):
        menu = chest_menu()
        slots = list(menu.slots)
        slots[2] = SlotReading(2, slots[2].center, ok("Not An Id"), ok(1))
        slots[3] = SlotReading(3, slots[3].center, ok("minecraft:stone"), ok(0))
        result = observation(dataclasses.replace(menu, slots=tuple(slots)), Interface.CHEST).to_engine()
        self.assertIsNone(result.chest_slots)

    def test_unknown_cursor_is_not_empty(self):
        result = chest_observation(cursor_empty=bad(Quality.UNREADABLE)).to_engine()
        self.assertFalse(result.cursor_empty)

    def test_unknown_open_chest_is_none(self):
        result = chest_observation(open_chest=bad(Quality.MASKED)).to_engine()
        self.assertIsNone(result.open_chest)

    def test_other_screen_maps_to_autre(self):
        menu = dataclasses.replace(chest_menu(), kind=ok(Interface.PAUSE), slots=())
        self.assertEqual(observation(menu, Interface.PAUSE).to_engine().reading.screen, "autre")

    def test_inconsistent_menu_and_interface(self):
        with self.assertRaises(ScreenUncertain):
            observation(chest_menu(), Interface.WORLD).to_engine()
        with self.assertRaises(ScreenUncertain):
            observation(None, Interface.CHEST).to_engine()
        with self.assertRaises(ScreenUncertain):
            observation(chest_menu(), Interface.PAUSE).to_engine()
        slots = list(chest_menu().slots)
        slots[1] = dataclasses.replace(slots[1], center=slots[0].center)
        with self.assertRaises(ScreenUncertain) as caught:
            observation(dataclasses.replace(chest_menu(), slots=tuple(slots)), Interface.CHEST).to_engine()
        self.assertEqual(caught.exception.code, "inconsistent")

    def test_screens_without_menu_are_unsupported_not_inconsistent(self):
        for interface in (Interface.PAUSE, Interface.CHAT, Interface.OTHER_SCREEN):
            with self.subTest(interface=interface), self.assertRaises(ScreenUncertain) as caught:
                observation(None, interface).to_engine()
            self.assertEqual(caught.exception.code, "unsupported_interface")
            self.assertEqual(caught.exception.names, ("interface",))
            self.assertIsInstance(caught.exception, Uncertain)

    def test_unsupported_screen_is_named_before_the_world_fields(self):
        """Pause, mort et chat n'ont ni main lisible ni toujours F3 : le refus doit rester explicite."""
        blind = world(position=bad(Quality.MASKED), empty_hands=bad(Quality.MASKED), phase=bad(Quality.MASKED))
        with self.assertRaises(ScreenUncertain) as caught:
            observation(None, Interface.PAUSE, world=blind).to_engine()
        self.assertEqual(caught.exception.code, "unsupported_interface")
        # Interface non lue : le refus est celui du champ d'interface, pas un écran non pris en charge.
        with self.assertRaises(ScreenUncertain) as caught:
            dataclasses.replace(observation(None, Interface.PAUSE), interface=bad(Quality.UNREADABLE)).to_engine()
        self.assertEqual(caught.exception.code, "unreadable")

    def test_missing_menu_of_a_menu_interface_stays_inconsistent(self):
        for interface in (Interface.CHEST, Interface.INVENTORY, Interface.FURNACE, Interface.CRAFTING,
                          Interface.BED):
            with self.subTest(interface=interface), self.assertRaises(ScreenUncertain) as caught:
                observation(None, interface).to_engine()
            self.assertEqual(caught.exception.code, "inconsistent")


class RefusalTests(unittest.TestCase):
    def refused(self, obs, code, **kwargs):
        with self.assertRaises(ScreenUncertain) as caught:
            obs.to_engine(**kwargs)
        self.assertEqual(caught.exception.code, code)
        self.assertIsInstance(caught.exception, Uncertain)
        return caught.exception

    def test_each_required_field_refuses_each_quality(self):
        for name in ("position", "yaw", "pitch", "dimension", "target_block", "target_type", "stationary",
                     "empty_hands"):
            for quality in (Quality.UNREADABLE, Quality.MASKED, Quality.STALE, Quality.INCONSISTENT):
                with self.subTest(field=name, quality=quality):
                    exc = self.refused(observation(world=world(**{name: bad(quality)})), quality.value)
                    self.assertIn(name, exc.names)

    def test_hands_are_required_in_the_world_view_but_unknown_hands_under_a_menu_are_published_unknown(self):
        for quality in (Quality.UNREADABLE, Quality.MASKED):
            with self.subTest(quality=quality):
                self.refused(observation(world=world(empty_hands=bad(quality))), quality.value)
                menu_obs = chest_observation()
                menu_obs = dataclasses.replace(menu_obs, world=world(empty_hands=bad(quality)))
                result = menu_obs.to_engine()
                self.assertIsNone(result.reading.empty_hands)
                self.assertEqual(result.reading.screen, "coffre")
                self.assertNotIn("empty_hands", result.metadata["provenance"])
                self.assertIn("empty_hands", json.dumps(result.public()))
        # Une valeur établie reste validée ; une trame ancienne ou incohérente refuse toujours, même sous un menu.
        kept = dataclasses.replace(chest_observation(), world=world(empty_hands=ok(False, source=Source.DERIVED)))
        self.assertIs(kept.to_engine().reading.empty_hands, False)
        for quality in (Quality.STALE, Quality.INCONSISTENT):
            with self.subTest(quality=quality):
                self.refused(dataclasses.replace(chest_observation(), world=world(empty_hands=bad(quality))),
                             quality.value, )
        self.refused(dataclasses.replace(chest_observation(), world=world(empty_hands=ok("oui"))), "unreadable")

    def test_target_cut_by_the_menu_panel_is_published_unknown_under_a_menu_only(self):
        cut = {"target_block": bad(Quality.MASKED), "target_type": bad(Quality.MASKED)}
        # vue de jeu : un bloc visé masqué refuse toujours
        self.refused(observation(world=world(**cut)), "masked")
        for name in cut:
            self.refused(observation(world=world(**{name: bad(Quality.MASKED)})), "masked")
        # sous un menu : le couple est inconnu, hors des champs requis et de la provenance
        for changes in (cut, {"target_block": bad(Quality.MASKED)}, {"target_type": bad(Quality.MASKED)}):
            with self.subTest(changes=sorted(changes)):
                result = dataclasses.replace(chest_observation(), world=world(**changes)).to_engine()
                self.assertIsNone(result.reading.target)
                self.assertIsNone(result.target_type)
                self.assertEqual(result.reading.screen, "coffre")
                self.assertTrue({"target_block", "target_type"}.isdisjoint(result.metadata["provenance"]))
                self.assertEqual(result.open_chest, (3, 64, -5))  # l'identité vient d'ailleurs
        # une ligne illisible (hors du panneau), périmée ou incohérente refuse, même avec l'autre champ masqué
        for quality in (Quality.UNREADABLE, Quality.STALE, Quality.INCONSISTENT):
            for changes in ({"target_block": bad(quality)}, {"target_block": bad(quality), **{
                    "target_type": bad(Quality.MASKED)}}, {"target_type": bad(quality)}):
                with self.subTest(quality=quality, changes=sorted(changes)):
                    self.refused(dataclasses.replace(chest_observation(), world=world(**changes)), quality.value)
        # une valeur établie reste validée et publiée
        kept = dataclasses.replace(chest_observation(), world=world()).to_engine()
        self.assertEqual((kept.reading.target, kept.target_type), ((3, 64, -5), "chest"))
        self.refused(dataclasses.replace(chest_observation(), world=world(target_block=ok("ici"))), "unreadable")

    def test_unavailable_or_stale_phase_is_optional(self):
        for field in (bad(Quality.MASKED), bad(Quality.INCONSISTENT), ok("jour", at=T - 1)):
            self.assertIsNone(observation(world=world(phase=field)).to_engine().reading.phase)

    def test_phase_requires_a_concordant_counter_from_the_same_frame(self):
        for label, tick in (("jour", 14000), ("nuit", 1000), ("nuit", 12542), ("jour", None), ("nuit", None)):
            with self.subTest(label=label, tick=tick):
                reading = observation(world=world(phase=ok(label, source=Source.DERIVED),
                                                    day_tick=ok(tick, source=Source.DERIVED))).to_engine().reading
                self.assertIsNone(reading.phase)
        old = world(phase=ok("nuit", source=Source.DERIVED),
                    day_tick=ok(14000, at=T - 1, source=Source.DERIVED))
        self.assertIsNone(observation(world=old).to_engine().reading.phase)
        nightly = world(phase=ok("nuit", source=Source.DERIVED), day_tick=ok(14000, source=Source.DERIVED))
        self.assertEqual(observation(world=nightly).to_engine().reading.phase, "nuit")
    def test_worst_quality_wins(self):
        obs = observation(world=world(position=bad(Quality.MASKED), yaw=bad(Quality.INCONSISTENT)))
        self.assertEqual(self.refused(obs, "inconsistent").names, ("position", "yaw"))

    def test_unknown_interface_and_default_fields(self):
        self.refused(dataclasses.replace(observation(), interface=NOT_READ), "masked")
        self.refused(observation(interface=Interface.UNKNOWN), "unreadable")

    def test_masked_reduced_debug_info(self):
        masked = {"position": bad(Quality.MASKED), "target_block": bad(Quality.MASKED),
                  "target_type": bad(Quality.MASKED)}
        self.refused(observation(world=world(**masked)), "masked")

    def test_bad_values_are_never_guessed(self):
        for changes in ({"position": ok((1.0, float("nan"), 2.0))}, {"position": ok((1.0, 2.0))},
                        {"yaw": ok(181.0)}, {"pitch": ok(-91.0)}, {"dimension": ok("Overworld")},
                        {"phase": ok("crepuscule")}, {"stationary": ok(1)}, {"empty_hands": ok("oui")},
                        {"target_block": ok((1, 2))}, {"target_block": ok((1.5, 2, 3))}):
            with self.subTest(changes=changes):
                self.refused(observation(world=world(**changes)), "unreadable")

    def test_stale_by_age_and_by_field(self):
        self.refused(observation(), "stale", now=T + MAX_AGE + 0.1)
        observation().to_engine(now=T + MAX_AGE)
        old_field = world(position=ok((1.0, 64.0, 1.0), at=T - 1))
        self.refused(observation(world=old_field), "stale")

    def test_blocking_problems(self):
        for code in ("inconsistent", "stale"):
            self.refused(observation(problems=(Problem(code, "xyz", "Block contredit XYZ"),)), code)
        observation(problems=(Problem("reduced_debug_info", "position"),)).to_engine()

    def test_window_minimized_and_unfocused(self):
        self.refused(observation(window=fx.window(minimized=True)), "masked")
        result = observation(window=fx.window(foreground=False)).to_engine()
        self.assertFalse(result.metadata["focused"])

    def test_chest_target_without_partner_info_is_refused(self):
        self.refused(observation(world=world(target_chest_partner=NOT_READ)), "masked")
        observation(world=world(target_type=ok("bed"), target_chest_partner=NOT_READ)).to_engine()

    def test_invalid_identity(self):
        self.refused(observation(session_id=""), "unreadable")
        self.refused(observation(captured_at=float("nan")), "unreadable")


class FixtureTests(unittest.TestCase):
    def test_generator_is_deterministic(self):
        self.assertEqual(fx.f3_frame().frame, fx.f3_frame().frame)
        self.assertEqual(fx.chest_frame().frame.rgb, fx.chest_frame().frame.rgb)
        self.assertEqual(fx.hud_frame().frame, fx.hud_frame().frame)
        self.assertEqual(len({fx.FONT[c] for c in fx.ALPHABET}), len(set(fx.ALPHABET)))

    def test_f3_variants(self):
        variants = fx.f3_variants()
        self.assertEqual(variants["f3_nominal_s3_1080p"].frame.width, 1920)
        self.assertEqual(variants["f3_nominal_s1_small"].scale, 1)
        for name, fixture in variants.items():
            self.assertEqual(len(fixture.frame.rgb), fixture.frame.width * fixture.frame.height * 3, name)
            for rect in fixture.rects.values():
                self.assertTrue(rect.within(fixture.frame.width, fixture.frame.height), name)
        self.assertIn("-12.500", variants["f3_negative_sign"].truth["xyz"])
        self.assertNotIn("xyz", variants["f3_reduced_debug"].rects)
        self.assertEqual(variants["f3_closed"].rects, {})
        self.assertEqual(variants["f3_closed"].frame.rgb, fx.Canvas(1280, 720).freeze().rgb)
        self.assertNotEqual(variants["f3_ambiguous_glyph"].frame, fx.f3_frame().frame)
        self.assertIn("Block: 99", variants["f3_block_mismatch"].truth["block"])
        self.assertIn("north", variants["f3_facing_mismatch"].truth["facing"])
        self.assertEqual(list(variants["f3_layout_b"].rects)[1], "dimension")
        self.assertEqual(fx.facing_for(180.0), "north")

    def test_f3_text_is_pixel_exact(self):
        fixture = fx.f3_frame(scale=2)
        rect = fixture.rects["xyz"]
        canvas = fx.Canvas(rect.width + 4, rect.height + 4, (20, 20, 20))
        canvas.text(2, 2, fixture.truth["xyz"], 2)
        expected = region(canvas.freeze(), Rect(2, 2, rect.width, rect.height))
        self.assertEqual(region(fixture.frame, rect), expected)

    def test_chest_variants_geometry(self):
        small, double = fx.chest_frame(3, 2), fx.chest_frame(6, 3, 1920, 1080)
        self.assertEqual(len(small.truth["centers"]), 63)
        self.assertEqual(len(double.truth["centers"]), 90)
        self.assertEqual(len(set(small.truth["centers"])), 63)
        self.assertEqual(small.rects["slot_1"].x - small.rects["slot_0"].x, 18 * 2)
        for fixture in fx.chest_variants().values():
            for center in fixture.truth["centers"]:
                self.assertTrue(fixture.rects["container"].contains(center))
        self.assertEqual(fx.chest_variants()["chest_title_unknown"].truth["title"], "Shop")
        self.assertEqual(fx.chest_variants()["chest_cursor_holding"].truth["cursor_item"][0], "minecraft:iron_ingot")

    def test_hud_and_degraded_frames(self):
        self.assertTrue(fx.hud_frame().truth["empty_hands"])
        item = ("minecraft:torch", 1)
        hotbar = [None] * 9
        hotbar[2] = item
        self.assertFalse(fx.hud_frame(hotbar=hotbar, selected=2).truth["empty_hands"])
        self.assertFalse(fx.hud_frame(offhand=item).truth["empty_hands"])
        self.assertEqual(set(fx.pause_frame().rects), {"button_back", "button_options", "button_quit"})
        black = fx.black_frame(64, 48).frame
        self.assertEqual(black.rgb, bytes(64 * 48 * 3))
        first, second = fx.frozen_pair(fx.chest_frame())
        self.assertEqual(first.frame, second.frame)
        self.assertGreater(second.captured_at, first.captured_at)
        moved_a, moved_b = fx.moved_window_pair(fx.chest_frame())
        self.assertFalse(moved_a.window.same_window(moved_b.window))
        clock = fx.FakeClock(5.0)
        self.assertEqual(clock.advance(0.25), 5.25)

    def test_fixture_feeds_observation_contract(self):
        fixture = fx.chest_frame(3, 2)
        captured = fx.captured(fixture)
        slots = tuple(slot(i, *(stack or (None, None)), at=captured.captured_at)
                      for i, stack in enumerate(fixture.truth["slots"]))
        slots = tuple(dataclasses.replace(s, center=c) for s, c in zip(slots, fixture.truth["centers"], strict=True))
        menu = dataclasses.replace(chest_menu(), slots=slots)
        result = observation(menu, Interface.CHEST, window=captured.window).to_engine()
        self.assertEqual(result.metadata["menu_slot_centers"], fixture.truth["centers"])
        self.assertEqual(result.chest_slots[0], ("minecraft:cobblestone", 64))


if __name__ == "__main__":
    unittest.main()
