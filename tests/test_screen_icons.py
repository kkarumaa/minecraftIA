import json
import os
import sys
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import hashlib

from runtime.client_files import parse_lang, read_lang, read_lang_from_assets
from runtime.icon_store import calibration_path, load_calibration, save_calibration

import icon_fixtures as ic
import screen_fixtures as fx
from minecraftia.screen_contracts import Rect
from minecraftia.screen_icons import (
    TOOLTIP_STYLE,
    CalibrationMismatch,
    FingerprintIconReader,
    IconCalibration,
    IconGeometry,
    LearnStatus,
    fingerprint_icon,
    item_names_from_lang,
    learn_from_hover,
    plan_hovers,
    read_tooltip_name,
)
from minecraftia.screen_observation import Field, Quality, Source
from minecraftia.screen_reading import IconReader
from minecraftia.screen_text import GlyphFont, TemplateGlyphReader, TextStyle
from minecraftia.state import Uncertain

T = 100.0
IRON, GOLD, COAL = "minecraft:iron_ingot", "minecraft:gold_ingot", "minecraft:coal"
LANG = {"item.minecraft.iron_ingot": "Iron Ingot", "item.minecraft.gold_ingot": "Gold Ingot",
        "item.minecraft.coal": "Coal", "block.minecraft.stone": "Stone", "block.minecraft.wall_torch": "Torch",
        "item.minecraft.torch": "Torch", "item.minecraft.music_disc_13.desc": "C418 - 13",
        "item.minecraft.potion.effect.water": "Water Bottle", "item.minecraft.apple": "Apple %s"}
FONT = fx.fictive_font()
STYLE = TextStyle(color=fx.TEXT, shadow=fx.SHADOW)


def geometry(scale=2):
    return IconGeometry(scale)


def reader(items=(), scale=2, profile=None):
    profile = profile or ic.client_profile(scale)
    calibration = IconCalibration.empty(profile, geometry(scale))
    probe = FingerprintIconReader(geometry(scale), calibration)
    for item in items:
        frame, rect = ic.icon_frame(item, scale=scale)
        calibration = calibration.with_item(probe.fingerprint(frame, rect).exact, item)
    return FingerprintIconReader(geometry(scale), calibration, profile=profile)


class FingerprintTests(unittest.TestCase):
    def test_protocol(self):
        self.assertTrue(callable(reader().identify))
        self.assertEqual(IconReader.identify.__name__, "identify")

    def test_same_icon_any_count_and_durability(self):
        reference = None
        for scale in (2,):
            for count, durability in ((1, None), (2, None), (64, None), (37, None), (1, 0.3), (1, 1.0), (12, 0.5)):
                frame, rect = ic.icon_frame(IRON, count, scale, durability)
                exact = fingerprint_icon(frame, rect, geometry(scale)).exact
                reference = reference or exact
                self.assertEqual(exact, reference, (count, durability))

    def test_other_scales_have_their_own_fingerprint_and_work(self):
        for scale in (1, 2, 3, 4):
            r = reader((IRON, GOLD), scale)
            frame, rect = ic.icon_frame(GOLD, 17, scale)
            field = r.identify(frame, rect, captured_at=T)
            self.assertEqual((field.value, field.source, field.quality), (GOLD, Source.SCREEN, Quality.OK))
            self.assertLess(field.confidence, 1.0)

    def test_different_icons_differ(self):
        prints = {fingerprint_icon(*ic.icon_frame(i), geometry()).exact for i in (IRON, GOLD, COAL)}
        self.assertEqual(len(prints), 3)

    def test_icon_difference_outside_mask_changes_fingerprint(self):
        frame, rect = ic.icon_frame(IRON)
        other, _ = ic.icon_frame(IRON, overlay=(0, 0, 3, 3, (1, 2, 3)))
        first = fingerprint_icon(frame, rect, geometry()).exact
        self.assertNotEqual(first, fingerprint_icon(other, rect, geometry()).exact)

    def test_empty_slot(self):
        frame, rect = ic.icon_frame(None)
        field = reader((IRON,)).identify(frame, rect, captured_at=T)
        self.assertTrue(field.ok)
        self.assertIsNone(field.value)

    def test_empty_color_must_be_declared(self):
        frame, rect = ic.icon_frame(None)
        other = IconGeometry(2, empty_colors=((1, 2, 3),))
        calibration = IconCalibration.empty(ic.client_profile(2), other)
        field = FingerprintIconReader(other, calibration).identify(frame, rect, captured_at=T)
        self.assertFalse(field.ok)  # fond uni mais pas déclaré : jamais « vide » par défaut

    def test_unknown_icon_is_not_guessed(self):
        frame, rect = ic.icon_frame(COAL)
        field = reader((IRON, GOLD)).identify(frame, rect, captured_at=T)
        self.assertFalse(field.ok)
        self.assertIsNone(field.value)
        self.assertEqual(field.quality, Quality.UNREADABLE)

    def test_enchant_glint_is_unknown_and_never_another_item(self):
        r = reader((IRON, GOLD))
        for phase in range(5):
            frame, rect = ic.icon_frame(IRON, glint=phase)
            self.assertFalse(r.identify(frame, rect, captured_at=T).ok)
        prints = {fingerprint_icon(*ic.icon_frame(IRON, glint=p), geometry()).exact for p in range(5)}
        self.assertEqual(len(prints), 5)  # animé : l'apprentissage le refusera (UNSTABLE)

    def test_hover_highlight_or_cursor_item_overlay_is_unknown(self):
        frame, rect = ic.icon_frame(IRON, overlay=(0, 0, 16, 16, (200, 200, 200)))
        self.assertFalse(reader((IRON,)).identify(frame, rect, captured_at=T).ok)

    def test_collision_is_unknown(self):
        r = reader((IRON,))
        frame, rect = ic.icon_frame(IRON)
        exact = r.fingerprint(frame, rect).exact
        calibration = r.calibration.with_item(exact, GOLD)
        self.assertIn(exact, calibration.collisions)
        self.assertNotIn(exact, calibration.items)
        field = r.with_calibration(calibration).identify(frame, rect, captured_at=T)
        self.assertFalse(field.ok)
        self.assertIn("collision", field.evidence)
        # une collision ne se résout pas toute seule en réapprenant l'un des deux objets
        self.assertIs(calibration.with_item(exact, IRON), calibration)

    def test_invalid_inputs_are_unreadable_not_raised(self):
        r = reader((IRON,))
        frame, rect = ic.icon_frame(IRON)
        for bad in (Rect(0, 0, 10, 10), Rect(1000, 1000, 32, 32), Rect(rect.x, rect.y, 31, 31)):
            self.assertFalse(r.identify(frame, bad, captured_at=T).ok)
        self.assertFalse(r.identify(fx.FakeFrame(4, 4, b"\0"), rect, captured_at=T).ok)

    def test_geometry_validation(self):
        for bad in (dict(scale=0), dict(scale=2, count_zone=(4, 8, 17, 16)),
                    dict(scale=2, durability_zone=(5, 5, 5, 6)),
                    dict(scale=2, empty_colors=((1, 2),)), dict(scale=2, min_colors=0)):
            with self.assertRaises(Uncertain):
                IconGeometry(**bad)

    def test_geometry_change_changes_fingerprint_key(self):
        self.assertNotEqual(IconGeometry(2).key, IconGeometry(2, count_zone=(3, 8, 16, 16)).key)
        frame, rect = ic.icon_frame(IRON)
        self.assertNotEqual(fingerprint_icon(frame, rect, IconGeometry(2)).exact,
                            fingerprint_icon(frame, rect, IconGeometry(2, count_zone=(3, 8, 16, 16))).exact)


class CalibrationTests(unittest.TestCase):
    def test_other_profile_is_rejected(self):
        r = reader((IRON,))
        for other in (ic.client_profile(2, packs=("fresh-animations",)), ic.client_profile(2, language="fr_fr"),
                      ic.client_profile(2, version="1.21")):
            with self.assertRaises(CalibrationMismatch):
                FingerprintIconReader(geometry(), r.calibration, profile=other)

    def test_other_scale_or_geometry_is_rejected(self):
        r = reader((IRON,))
        with self.assertRaises(CalibrationMismatch):
            FingerprintIconReader(geometry(3), r.calibration)
        with self.assertRaises(CalibrationMismatch):
            FingerprintIconReader(IconGeometry(2, count_zone=(3, 8, 16, 16)), r.calibration)

    def test_profile_without_scale_or_packs_cannot_calibrate(self):
        with self.assertRaises(Uncertain):
            IconCalibration.empty(ic.client_profile(2, packs=None), geometry())
        with self.assertRaises(CalibrationMismatch):
            IconCalibration.empty(ic.client_profile(3), geometry(2))

    def test_dict_roundtrip_and_strictness(self):
        r = reader((IRON, GOLD))
        data = r.calibration.to_dict()
        self.assertEqual(IconCalibration.from_dict(json.loads(json.dumps(data))), r.calibration)
        for bad in ({**data, "format": 2}, {**data, "algorithm": "autre"}, {**data, "extra": 1},
                    {**data, "items": {"zz": IRON}}, {**data, "items": {"a" * 32: "Iron"}},
                    {**data, "scale": "2"}, {**data, "profile": "x"}, [], {"format": 1},
                    {**data, "collisions": list(data["items"])}):
            with self.assertRaises(Uncertain, msg=str(bad)[:60]):
                IconCalibration.from_dict(bad)


class LangTests(unittest.TestCase):
    def test_names(self):
        names = item_names_from_lang(LANG)
        self.assertEqual(names.ids("Iron Ingot"), (IRON,))
        self.assertEqual(names.ids("  Stone "), ("minecraft:stone",))
        self.assertEqual(names.ids("Torch"), ("minecraft:torch", "minecraft:wall_torch"))  # ambigu
        self.assertEqual(names.ids("C418 - 13"), ())  # sous-clé .desc ignorée
        self.assertEqual(names.ids("Water Bottle"), ())  # effet de potion ignoré
        self.assertEqual(names.ids("Apple %s"), ())
        self.assertEqual(names.ids("iron ingot"), ())  # sensible à la casse
        self.assertEqual(item_names_from_lang(LANG, ignore=["minecraft:wall_torch"]).ids("Torch"), ("minecraft:torch",))
        self.assertEqual(item_names_from_lang(LANG, ignore=lambda i: "torch" in i).ids("Torch"), ())

    def test_read_lang_file_archive_and_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "en_us.json").write_text(json.dumps(LANG), encoding="utf-8")
            self.assertEqual(read_lang(tmp / "en_us.json"), LANG)
            with zipfile.ZipFile(tmp / "client.jar", "w") as jar:
                jar.writestr("assets/minecraft/lang/en_us.json", json.dumps(LANG))
            self.assertEqual(read_lang(tmp / "client.jar", "assets/minecraft/lang/en_us.json"), LANG)
            for bad in (lambda: read_lang(tmp / "absent.json"), lambda: read_lang(tmp / "client.jar", "x.json"),
                        lambda: read_lang(tmp / "client.jar"), lambda: parse_lang(b"[1]"),
                        lambda: parse_lang(b'{"a": 1}'),
                        lambda: parse_lang(b"\xff\xfe"), lambda: parse_lang(b"{")):
                with self.assertRaises(Uncertain):
                    bad()

    def test_read_lang_from_assets_index(self):
        data = json.dumps({"item.minecraft.coal": "Charbon"}).encode()
        digest = hashlib.sha1(data).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            (assets / "indexes").mkdir()
            (assets / "objects" / digest[:2]).mkdir(parents=True)
            (assets / "objects" / digest[:2] / digest).write_bytes(data)
            index = {"objects": {"minecraft/lang/fr_fr.json": {"hash": digest, "size": len(data)}}}
            (assets / "indexes" / "12.json").write_text(json.dumps(index))
            self.assertEqual(read_lang_from_assets(assets, "fr_fr"), {"item.minecraft.coal": "Charbon"})
            self.assertEqual(read_lang_from_assets(assets, "fr_fr", "12"), {"item.minecraft.coal": "Charbon"})
            for call in (lambda: read_lang_from_assets(assets, "de_de"), lambda: read_lang_from_assets(assets, "../x"),
                         lambda: read_lang_from_assets(assets, "fr_fr", "../12")):
                with self.assertRaises(Uncertain):
                    call()
            (assets / "objects" / digest[:2] / digest).write_bytes(data.replace(b"Charbon", b"Hacked_"))
            with self.assertRaises(Uncertain):  # contenu différent du hash de l'index
                read_lang_from_assets(assets, "fr_fr")
            bad = {"objects": {"minecraft/lang/fr_fr.json": {"hash": "../../etc", "size": 1}}}
            (assets / "indexes" / "12.json").write_text(json.dumps(bad))
            with self.assertRaises(Uncertain):
                read_lang_from_assets(assets, "fr_fr")


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.profile = ic.client_profile(2)
        self.calibration = IconCalibration.empty(self.profile, geometry())
        self.names = item_names_from_lang(LANG)
        self.reader = TemplateGlyphReader(FONT, 2, style=STYLE)

    def print_of(self, item, **kwargs):
        return fingerprint_icon(*ic.icon_frame(item, **kwargs), geometry())

    def tooltip(self, name):
        frame, rect = ic.tooltip_frame(name)
        return read_tooltip_name(frame, rect, [self.reader], captured_at=T)

    def test_tooltip_name_is_read(self):
        field = self.tooltip("Iron Ingot")
        self.assertEqual((field.ok, field.value), (True, "Iron Ingot"))

    def test_tooltip_colors_and_disagreement(self):
        gold = TemplateGlyphReader(FONT, 2, style=TextStyle(color=(250, 250, 80), shadow=(62, 62, 20)))
        frame, rect = ic.tooltip_frame("Coal")
        both = read_tooltip_name(frame, rect, [gold, self.reader], captured_at=T)
        self.assertEqual(both.value, "Coal")
        self.assertFalse(read_tooltip_name(frame, rect, [gold], captured_at=T).ok)
        self.assertFalse(read_tooltip_name(frame, rect, [], captured_at=T).ok)

        class Fixed:
            def __init__(self, text):
                self.text = text

            def read_text(self, frame, rect, *, captured_at, alphabet=None):
                return Field.valid(self.text, Source.SCREEN, 0.95, captured_at)
        self.assertFalse(read_tooltip_name(frame, rect, [Fixed("a"), Fixed("b")], captured_at=T).ok)

    def test_bordered_tooltip_reads_exact_ink_and_shadow_despite_tint(self):
        reader = TemplateGlyphReader(FONT, 4, style=TOOLTIP_STYLE)
        before = self.print_of(IRON, count=5)
        for tinted in (False, True):
            with self.subTest(tinted=tinted):
                canvas, rect = ic.bordered_tooltip("Iron Ingot", tinted=tinted)
                field = read_tooltip_name(canvas.freeze(), rect, [reader], captured_at=T)
                self.assertEqual((field.ok, field.value), (True, "Iron Ingot"))
                _, result = learn_from_hover(self.calibration, before, before, field, self.names)
                self.assertEqual((result.status, result.item), (LearnStatus.LEARNED, IRON))

    def test_bordered_tooltip_refuses_wrong_color_menu_or_additional_lines(self):
        reader = TemplateGlyphReader(FONT, 4, style=TOOLTIP_STYLE)
        for options in ({"color": (255, 255, 85)}, {"border": False}, {"second_line": True}):
            with self.subTest(options=options):
                canvas, rect = ic.bordered_tooltip("Coal", **options)
                tip = read_tooltip_name(canvas.freeze(), rect, [reader], captured_at=T)
                self.assertFalse(tip.ok)

    def test_bordered_tooltip_refuses_partial_cell_missing_glyph_and_clipped_region(self):
        reader = TemplateGlyphReader(FONT, 4, style=TOOLTIP_STYLE)
        ink = next(i for i, pixel in enumerate(fx.FONT["l"]) if pixel)
        for mask in ("partial_cell", "last_glyph", "short_region", "shifted"):
            with self.subTest(mask=mask):
                canvas, rect = ic.bordered_tooltip("Coal", tinted=True)
                if mask == "partial_cell":
                    x = rect.x + (3 * fx.ADVANCE + ink % fx.GLYPH_W) * 4
                    y = rect.y + ink // fx.GLYPH_W * 4
                    canvas.rect(x, y, 1, 1, (27, 12, 27))
                elif mask == "last_glyph":
                    canvas.rect(rect.x + 3 * fx.ADVANCE * 4, rect.y, fx.ADVANCE * 4, rect.height, (27, 12, 27))
                elif mask == "short_region":
                    rect = replace(rect, width=rect.width - fx.ADVANCE * 4)
                else:
                    rect = replace(rect, x=rect.x + 4)
                tip = read_tooltip_name(canvas.freeze(), rect, [reader], captured_at=T)
                self.assertFalse(tip.ok)

    def test_bordered_tooltip_refuses_ambiguous_glyph_even_with_restricted_reader(self):
        font = GlyphFont({**FONT.glyphs, "X": FONT.glyphs["C"]}, FONT.height)
        reader = TemplateGlyphReader(font, 4, style=TOOLTIP_STYLE, alphabet="Coal")
        canvas, rect = ic.bordered_tooltip("Coal", tinted=True)
        tip = read_tooltip_name(canvas.freeze(), rect, [reader], captured_at=T)
        self.assertFalse(tip.ok)

    def test_learn_then_identify_at_other_counts(self):
        before = self.print_of(IRON, count=5)
        after = self.print_of(IRON, count=5)
        calibration, result = learn_from_hover(self.calibration, before, after, self.tooltip("Iron Ingot"), self.names)
        self.assertEqual((result.status, result.item), (LearnStatus.LEARNED, IRON))
        self.assertTrue(result.learned)
        icon_reader = FingerprintIconReader(geometry(), calibration, profile=self.profile)
        for count, durability in ((1, None), (64, None), (3, 0.5)):
            frame, rect = ic.icon_frame(IRON, count, 2, durability)
            self.assertEqual(icon_reader.identify(frame, rect, captured_at=T).value, IRON)
        again, result = learn_from_hover(calibration, before, before, self.tooltip("Iron Ingot"), self.names)
        self.assertEqual(result.status, LearnStatus.ALREADY_KNOWN)
        self.assertIs(again, calibration)
        self.assertIsNone(self.calibration.lookup(before.exact)[0])  # immuable : l'original est intact

    def test_unreadable_tooltip(self):
        frame, rect = ic.tooltip_frame("Iron Ingot")
        blank = Rect(rect.x, rect.y + 60, rect.width, rect.height)
        masked = read_tooltip_name(frame, blank, [self.reader], captured_at=T)
        before = self.print_of(IRON)
        for field in (masked, Field.unknown(Quality.UNREADABLE, T, "glyphe ambigu")):
            calibration, result = learn_from_hover(self.calibration, before, before, field, self.names)
            self.assertEqual(result.status, LearnStatus.TOOLTIP_UNREADABLE)
            self.assertIs(calibration, self.calibration)

    def test_name_missing_from_lang_file(self):
        before = self.print_of(IRON)
        calibration, result = learn_from_hover(self.calibration, before, before, self.tooltip("Bronze"), self.names)
        self.assertEqual(result.status, LearnStatus.NAME_UNKNOWN)
        self.assertIs(calibration, self.calibration)

    def test_ambiguous_name(self):
        before = self.print_of(IRON)
        calibration, result = learn_from_hover(self.calibration, before, before, self.tooltip("Torch"), self.names)
        self.assertEqual(result.status, LearnStatus.NAME_AMBIGUOUS)
        self.assertIs(calibration, self.calibration)

    def test_unstable_print_glint_or_moved_stack(self):
        before, after = self.print_of(IRON, glint=1), self.print_of(IRON, glint=2)
        calibration, result = learn_from_hover(self.calibration, before, after, self.tooltip("Iron Ingot"), self.names)
        self.assertEqual(result.status, LearnStatus.UNSTABLE)
        self.assertIs(calibration, self.calibration)
        tip = self.tooltip("Iron Ingot")
        _, result = learn_from_hover(self.calibration, self.print_of(IRON), self.print_of(GOLD), tip, self.names)
        self.assertEqual(result.status, LearnStatus.UNSTABLE)

    def test_empty_or_uniform_region_is_never_learned(self):
        empty = self.print_of(None)
        _, result = learn_from_hover(self.calibration, empty, empty, self.tooltip("Coal"), self.names)
        self.assertEqual(result.status, LearnStatus.NOT_INFORMATIVE)
        flat_frame, rect = ic.icon_frame(None, overlay=(0, 0, 16, 16, (7, 7, 7)))
        flat = fingerprint_icon(flat_frame, rect, geometry())
        self.assertFalse(flat.informative)
        _, result = learn_from_hover(self.calibration, flat, flat, self.tooltip("Coal"), self.names)
        self.assertEqual(result.status, LearnStatus.NOT_INFORMATIVE)

    def test_conflicting_lesson_creates_collision(self):
        before = self.print_of(IRON)
        learned, _ = learn_from_hover(self.calibration, before, before, self.tooltip("Iron Ingot"), self.names)
        conflicted, result = learn_from_hover(learned, before, before, self.tooltip("Gold Ingot"), self.names)
        self.assertEqual(result.status, LearnStatus.COLLISION)
        self.assertEqual(conflicted.lookup(before.exact), (None, "collision"))
        final, result = learn_from_hover(conflicted, before, before, self.tooltip("Iron Ingot"), self.names)
        self.assertEqual(result.status, LearnStatus.KNOWN_COLLISION)
        self.assertIs(final, conflicted)

    def test_plan_hovers(self):
        known = self.print_of(IRON)
        calibration = self.calibration.with_item(known.exact, IRON)
        slots = [(0, self.print_of(IRON)), (1, self.print_of(None)), (2, self.print_of(GOLD)),
                 (3, self.print_of(GOLD, count=9)), (4, self.print_of(COAL)), (5, self.print_of(COAL, glint=3))]
        self.assertEqual(plan_hovers(slots, calibration), (2, 4, 5))
        self.assertEqual(plan_hovers(slots, calibration, limit=1), (2,))
        self.assertEqual(plan_hovers(slots, calibration, attempted=frozenset({known.exact, slots[2][1].exact})), (4, 5))
        colliding = calibration.with_item(slots[2][1].exact, COAL).with_item(slots[2][1].exact, IRON)
        self.assertNotIn(2, plan_hovers(slots, colliding))
        self.assertEqual(plan_hovers([], calibration), ())


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.profile = ic.client_profile(2)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name) / "reports"
        self.calibration = reader((IRON, GOLD), profile=self.profile).calibration
        self.path = calibration_path(self.directory, self.calibration)

    def test_save_load_roundtrip_and_atomic(self):
        save_calibration(self.path, self.calibration)
        self.assertEqual([p.name for p in self.directory.iterdir()], [self.path.name])  # aucun temporaire
        loaded, problems = load_calibration(self.path, self.profile, geometry())
        self.assertEqual((loaded, problems), (self.calibration, ()))

    def test_missing_file_is_empty_without_problem(self):
        loaded, problems = load_calibration(self.path, self.profile, geometry())
        self.assertEqual((len(loaded.items), problems), (0, ()))

    def test_failed_write_keeps_previous_file(self):
        save_calibration(self.path, self.calibration)
        before = self.path.read_bytes()
        real = os.replace

        def boom(*args):
            raise OSError("disque plein")
        os.replace = boom
        try:
            with self.assertRaises(OSError):
                save_calibration(self.path, replace(self.calibration, items={}))
        finally:
            os.replace = real
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual([p.name for p in self.directory.iterdir()], [self.path.name])

    def test_corrupted_files_are_rejected_not_repaired(self):
        self.directory.mkdir()
        good = json.dumps(self.calibration.to_dict())
        wrong_format = good.replace('"format": 1', '"format": 9').encode()
        for content in (b"", b"{", b"\xff\xfe", b"[]", good.encode()[:-5], wrong_format,
                        b" " * 10, good.replace(IRON, "Iron").encode()):
            self.path.write_bytes(content)
            loaded, problems = load_calibration(self.path, self.profile, geometry())
            self.assertEqual(len(loaded.items), 0, content[:20])
            self.assertEqual(problems[0].field, "icons.calibration")
            self.assertEqual(self.path.read_bytes(), content)  # rien n'est écrit au chargement

    def test_other_profile_scale_or_geometry_rejected(self):
        save_calibration(self.path, self.calibration)
        other_pack = ic.client_profile(2, packs=("autre",))
        loaded, problems = load_calibration(self.path, other_pack, geometry())
        self.assertEqual((len(loaded.items), problems[0].code), (0, "inconsistent"))
        self.assertEqual(loaded.profile, other_pack.fingerprint)
        loaded, problems = load_calibration(self.path, self.profile, IconGeometry(2, count_zone=(3, 8, 16, 16)))
        self.assertEqual((len(loaded.items), problems[0].code), (0, "inconsistent"))
        self.assertNotEqual(self.path, calibration_path(self.directory, loaded))  # fichiers distincts par profil
        loaded, problems = load_calibration(self.path, ic.client_profile(3), IconGeometry(3))
        self.assertEqual(problems[0].code, "inconsistent")

    def test_save_rejects_non_calibration(self):
        with self.assertRaises(Uncertain):
            save_calibration(self.path, {"items": {}})


class EndToEndTests(unittest.TestCase):
    def test_hover_workflow_from_two_inventories(self):
        profile = ic.client_profile(2)
        calibration = IconCalibration.empty(profile, geometry())
        names = item_names_from_lang(LANG)
        text_reader = TemplateGlyphReader(FONT, 2, style=STYLE)
        slots = [(0, IRON, 12), (1, None, 0), (2, GOLD, 64), (3, IRON, 3)]
        prints = [(i, fingerprint_icon(*ic.icon_frame(item, count), geometry())) for i, item, count in slots]
        todo = plan_hovers(prints, calibration)
        self.assertEqual(todo, (0, 2))  # la case 3 a la même icône que la case 0 : un seul survol
        for index in todo:
            item = slots[index][1]
            before = prints[index][1]
            after = fingerprint_icon(*ic.icon_frame(item, slots[index][2]), geometry())
            frame, rect = ic.tooltip_frame({IRON: "Iron Ingot", GOLD: "Gold Ingot"}[item])
            tip = read_tooltip_name(frame, rect, [text_reader], captured_at=T)
            calibration, result = learn_from_hover(calibration, before, after, tip, names)
            self.assertTrue(result.learned)
        icon_reader = FingerprintIconReader(geometry(), calibration, profile=profile)
        got = [icon_reader.identify(*ic.icon_frame(item, count), captured_at=T) for _, item, count in slots]
        self.assertEqual([f.value for f in got], [IRON, None, GOLD, IRON])
        self.assertTrue(all(f.ok for f in got))
        self.assertEqual(plan_hovers(prints, calibration), ())


if __name__ == "__main__":
    unittest.main()
