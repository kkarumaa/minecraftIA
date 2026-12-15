"""Lot ID2 : clés de configuration d'identité, lecteur composite S4 -> S1, cache des gabarits et câblage de
l'observateur. Données synthétiques seulement (jar zip et pack dossier fabriqués ici), aucun asset Mojang."""

import dataclasses
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime import screen_observer as observer_module
from runtime.client_files import decode_png
from runtime.identity_store import (
    cache_key,
    cache_path,
    is_inside,
    load_templates,
    save_templates,
)
from runtime.screen_observer import IdentitySources, build_screen_observer

import icon_fixtures as ic
import screen_fixtures as fx
from minecraftia.screen_icons import FingerprintIconReader, IconCalibration, IconGeometry
from minecraftia.screen_identity import CompositeIconReader, identity_key
from minecraftia.screen_observation import NOT_READ, Field, Quality
from minecraftia.state import (
    IdentityConfig,
    ScreenConfig,
    Uncertain,
    parse_screen_config,
)
from test_client_resources import make_dir, make_zip, snapshot
from test_screen_observer import DATA, SPEC, FakeApi
from test_screen_templates import (
    COAL,
    TORCH,
    build,
    catalog,
    coal_texels,
    rgba_png,
    slot_frame,
    torch_texels,
)

T = 60.0


def write_jar(path, files=None):
    return make_zip(path, files if files is not None else catalog())


def learned_reader(item, texels, scale=2):
    profile = ic.client_profile(scale)
    geometry = IconGeometry(scale)
    calibration = IconCalibration.empty(profile, geometry)
    frame, rect = slot_frame(texels, scale)
    calibration = calibration.with_item(FingerprintIconReader(geometry, calibration).fingerprint(frame, rect).exact,
                                        item)
    return FingerprintIconReader(geometry, calibration, profile=profile)


class TempCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)


# ---------------------------------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------------------------------

class ScreenConfigTests(unittest.TestCase):
    def test_configuration_without_the_new_keys_is_unchanged(self):
        self.assertEqual(parse_screen_config({}), ScreenConfig())
        old = parse_screen_config({"instance_dir": "C:/Fictif/instance", "version": "1.20.6", "loader": "vanilla",
                                   "font_path": "C:/Fictif/client.jar", "font_member": "a.png",
                                   "lang_path": "C:/Fictif/fr_fr.json", "plugin_titles": ["Boutique"]})
        self.assertIsNone(old.client_jar)
        self.assertEqual((old.resource_sources, old.identity), ((), IdentityConfig()))
        self.assertEqual(IdentityConfig(), IdentityConfig("auto", 3, "mutating", 4))

    def test_new_keys_are_parsed(self):
        screen = parse_screen_config({
            "client_jar": "C:/Fictif/client.jar",
            "resource_sources": ["C:/Fictif/pack.zip", "C:/Fictif/dossier", "C:/Fictif/pack.zip"],
            "identity": {"mode": "templates", "tolerance": 2, "confirm_by_tooltip": "never",
                         "max_hover_per_read": 0}})
        self.assertEqual(screen.client_jar, "C:/Fictif/client.jar")
        self.assertEqual(screen.resource_sources, ("C:/Fictif/pack.zip", "C:/Fictif/dossier"))
        self.assertEqual(screen.identity, IdentityConfig("templates", 2, "never", 0))
        self.assertEqual(parse_screen_config({"identity": {"tolerance": 5}}).identity, IdentityConfig(tolerance=5))
        self.assertEqual(parse_screen_config({"identity": None}).identity, IdentityConfig())
        self.assertTrue(IdentityConfig("auto").templates_enabled)
        self.assertFalse(IdentityConfig("hover").templates_enabled)
        self.assertFalse(IdentityConfig("off").templates_enabled)

    def test_unknown_keys_and_bad_values_are_still_refused(self):
        for bad in ({"client": "x"}, {"client_jar": ""}, {"client_jar": 3}, {"client_jar": " x "},
                    {"resource_sources": "x"}, {"resource_sources": [""]}, {"resource_sources": [3]},
                    {"resource_sources": [f"p{i}" for i in range(17)]},
                    {"resource_sources": ["a\nb"]}, {"resource_sources": ["x" * 2000]},
                    {"identity": "auto"}, {"identity": {"inconnue": 1}}, {"identity": {"mode": "magie"}},
                    {"identity": {"mode": None}}, {"identity": {"tolerance": -1}}, {"identity": {"tolerance": 33}},
                    {"identity": {"tolerance": True}}, {"identity": {"tolerance": 1.5}},
                    {"identity": {"confirm_by_tooltip": "toujours"}}, {"identity": {"max_hover_per_read": 17}},
                    {"identity": {"max_hover_per_read": "4"}}):
            with self.assertRaises(Uncertain, msg=repr(bad)):
                parse_screen_config(bad)


# ---------------------------------------------------------------------------------------------------
# Clé d'identité
# ---------------------------------------------------------------------------------------------------

class IdentityKeyTests(unittest.TestCase):
    def test_key_ignores_resolution_and_language_but_not_version_packs_or_scale(self):
        base = fx.fictive_profile()
        key = identity_key(base)
        self.assertRegex(key, r"^[0-9a-f]{16}$")
        self.assertEqual(identity_key(fx.fictive_profile(size=(1920, 1080))), key)
        other_language = dataclasses.replace(base, language=Field.valid("fr_fr", base.language.source, 0.9, None, "t"))
        self.assertEqual(identity_key(other_language), key)
        self.assertNotEqual(other_language.fingerprint, base.fingerprint)  # la clé de calibration, elle, change
        self.assertNotEqual(identity_key(fx.fictive_profile(version="9.9")), key)
        self.assertNotEqual(identity_key(fx.fictive_profile(packs=("vanilla", "file/Pack.zip"))), key)
        self.assertNotEqual(identity_key(fx.fictive_profile(packs=None)), key)
        self.assertNotEqual(identity_key(fx.fictive_profile(scale=3)), key)


# ---------------------------------------------------------------------------------------------------
# Lecteur composite
# ---------------------------------------------------------------------------------------------------

class CompositeReaderTests(unittest.TestCase):
    def setUp(self):
        self.templates = build(catalog(), [COAL, TORCH])
        self.geometry = IconGeometry(2)

    def test_templates_alone_identify_a_flat_item_and_a_blank_slot(self):
        reader = CompositeIconReader(self.geometry, templates=self.templates)
        self.assertEqual(reader.sources, ("templates",))
        field = reader.identify(*slot_frame(coal_texels()), captured_at=T)
        self.assertEqual((field.value, field.confidence), (COAL, 0.9))
        empty = reader.identify(*slot_frame(None), captured_at=T)
        self.assertTrue(empty.ok)
        self.assertIsNone(empty.value)
        unknown = reader.identify(*slot_frame(torch_texels(seed=40)), captured_at=T)
        self.assertFalse(unknown.ok)

    def test_learned_alone_behaves_exactly_like_the_fingerprint_reader(self):
        learned = learned_reader("minecraft:stone", coal_texels())
        for templates in (None, build({}, [])):
            reader = CompositeIconReader(self.geometry, learned=learned, templates=templates)
            self.assertEqual(reader.sources, ("learned",))
            for texels in (coal_texels(), torch_texels(), None):
                frame, rect = slot_frame(texels)
                self.assertEqual(reader.identify(frame, rect, captured_at=T),
                                 learned.identify(frame, rect, captured_at=T))
        self.assertIs(reader.held(), reader)
        self.assertIsNone(reader.explain(*slot_frame(coal_texels())))

    def test_agreement_is_cross_checked_and_disagreement_is_unknown(self):
        agree = CompositeIconReader(self.geometry, learned=learned_reader(COAL, coal_texels()),
                                    templates=self.templates)
        field = agree.identify(*slot_frame(coal_texels()), captured_at=T)
        self.assertEqual((field.value, field.confidence), (COAL, 1.0))
        clash = CompositeIconReader(self.geometry, learned=learned_reader(TORCH, coal_texels()),
                                    templates=self.templates)
        field = clash.identify(*slot_frame(coal_texels()), captured_at=T)
        self.assertEqual((field.ok, field.quality), (False, Quality.UNREADABLE))
        self.assertIn("identity_conflict", field.evidence)

    def test_learned_covers_what_templates_do_not(self):
        unknown = torch_texels(seed=40)
        reader = CompositeIconReader(self.geometry, learned=learned_reader("minecraft:stone", unknown),
                                     templates=self.templates)
        field = reader.identify(*slot_frame(unknown), captured_at=T)
        self.assertEqual((field.value, field.confidence), ("minecraft:stone", 0.95))
        self.assertEqual(reader.sources, ("learned", "templates"))

    def test_nothing_configured_identifies_nothing(self):
        field = CompositeIconReader(self.geometry).identify(*slot_frame(coal_texels()), captured_at=T)
        self.assertFalse(field.ok)

    def test_calibration_can_be_replaced_and_held_stack_uses_opaque_texels_only(self):
        learned = learned_reader("minecraft:stone", torch_texels(seed=40))
        reader = CompositeIconReader(self.geometry, learned=learned, templates=self.templates)
        self.assertIs(reader.calibration, learned.calibration)
        richer = learned.calibration.with_item("0" * 32, "minecraft:dirt")
        renewed = reader.with_calibration(richer)
        self.assertEqual(renewed.calibration.items["0" * 32], "minecraft:dirt")
        self.assertEqual(renewed.sources, reader.sources)
        with self.assertRaises(Uncertain):
            CompositeIconReader(self.geometry, templates=self.templates).with_calibration(richer)
        world = (20, 90, 30)
        frame, rect = slot_frame(coal_texels(), canvas_bg=world, background=world)
        self.assertEqual(reader.held().identify(frame, rect, captured_at=T).value, COAL)
        self.assertFalse(reader.identify(frame, rect, captured_at=T).ok)  # le fond d'une case n'est pas celui-là

    def test_invalid_arguments_are_refused(self):
        with self.assertRaises(Uncertain):
            CompositeIconReader("géométrie")
        with self.assertRaises(Uncertain):
            CompositeIconReader(self.geometry, templates="gabarits")
        with self.assertRaises(Uncertain):
            CompositeIconReader(self.geometry, learned=object())
        with self.assertRaises(Uncertain):  # empreintes d'une autre échelle
            CompositeIconReader(IconGeometry(3), learned=learned_reader(COAL, coal_texels()))


# ---------------------------------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------------------------------

class StoreTests(TempCase):
    def setUp(self):
        super().setUp()
        self.templates = build(catalog({"item/ghost": {"parent": "minecraft:item/nowhere"}}), [COAL, TORCH,
                                                                                               "minecraft:ghost"])
        self.key = cache_key("sources", "identite")

    def test_round_trip_keeps_templates_and_skipped_reasons(self):
        path = cache_path(self.tmp, self.key)
        save_templates(path, self.key, self.templates)
        loaded, problems = load_templates(path, self.key)
        self.assertEqual(problems, ())
        self.assertEqual(loaded.items, self.templates.items)
        self.assertTrue((loaded.texels == self.templates.texels).all())
        self.assertEqual(dict(loaded.skipped), dict(self.templates.skipped))
        self.assertEqual([p.name for p in self.tmp.iterdir()], [path.name])  # aucun fichier temporaire

    def test_missing_cache_is_normal_and_other_keys_are_other_files(self):
        self.assertEqual(load_templates(cache_path(self.tmp, self.key), self.key), (None, ()))
        self.assertNotEqual(cache_key("sources", "identite"), cache_key("sources2", "identite"))
        self.assertNotEqual(cache_key("sources", "identite"), cache_key("sources", "identite2"))
        with self.assertRaises(Uncertain):
            cache_path(self.tmp, "../x")

    def test_stale_or_corrupt_caches_are_rejected_with_a_problem(self):
        path = cache_path(self.tmp, self.key)
        save_templates(path, self.key, self.templates)
        good = json.loads(path.read_text(encoding="utf-8"))
        other_key = cache_key("autres", "sources")
        variants = {
            "autre clé": lambda d: d.update(key=other_key),
            "format": lambda d: d.update(format=2),
            "algorithme": lambda d: d.update(algorithm="templates-0"),
            "clé en trop": lambda d: d.update(extra=1),
            "base64": lambda d: d.update(texels="!!!"),
            "taille": lambda d: d.update(texels=d["texels"][:-8]),
            "identifiant": lambda d: d.update(items=["Coal", "minecraft:torch"]),
            "motif": lambda d: d["skipped"].update({"minecraft:ghost": ["inconnu", None, ""]}),
            "doublon": lambda d: d["skipped"].update({COAL: ["model_missing", None, ""]}),
        }
        for name, damage in variants.items():
            data = json.loads(json.dumps(good))
            damage(data)
            path.write_text(json.dumps(data), encoding="utf-8")
            loaded, problems = load_templates(path, self.key)
            self.assertIsNone(loaded, msg=name)
            self.assertEqual((problems[0].code, problems[0].field), ("unreadable", "identity.cache"), msg=name)
        for raw in (b"", b"pas du json", b"[]", good and json.dumps(good).encode()[:100]):
            path.write_bytes(raw)
            loaded, problems = load_templates(path, self.key)
            self.assertIsNone(loaded)
            self.assertTrue(problems)

    def test_old_caches_are_pruned_to_a_bounded_number(self):
        for index in range(12):
            other = cache_key("s", str(index))
            save_templates(cache_path(self.tmp, other), other, self.templates)
            os.utime(cache_path(self.tmp, other), ns=(index + 1, index + 1))
        self.assertLessEqual(len(list(self.tmp.glob("identity-*.json"))), 8)

    def test_is_inside(self):
        self.assertTrue(is_inside(self.tmp / "a" / "b", self.tmp))
        self.assertTrue(is_inside(self.tmp, self.tmp))
        self.assertFalse(is_inside(self.tmp, self.tmp / "a"))
        self.assertFalse(is_inside(self.tmp / "autre", self.tmp / "a"))


# ---------------------------------------------------------------------------------------------------
# Sources d'identité et observateur
# ---------------------------------------------------------------------------------------------------

class WiringCase(TempCase):
    def setUp(self):
        super().setUp()
        self.instance = self.tmp / "instance"
        self.instance.mkdir()
        shutil.copy(DATA / "options_default_qwerty.txt", self.instance / "options.txt")
        self.reports = self.tmp / "reports" / "screen"
        self.jar = write_jar(self.tmp / "client.jar")
        self.fixture = fx.world_scene(SPEC)
        self.api = FakeApi(self.fixture)
        self.clock = fx.FakeClock(100.0)
        profile = fx.reader_config(fx.fictive_profile())
        self.reader_options = {"phase": fx.day_phase, "f3_style": profile.f3_style, "menu_style": profile.menu_style}

    def build(self, **options):
        options.setdefault("api", self.api)
        options.setdefault("hwnd", 1001)
        options.setdefault("instance_dir", self.instance)
        options.setdefault("version", "0.0")
        options.setdefault("font", fx.fictive_font())
        options.setdefault("reader_options", self.reader_options)
        options.setdefault("clock", self.clock)
        options.setdefault("sleep", self.clock.advance)
        return build_screen_observer(**options)

    def reader(self, **options):
        return self.build(**options).config.icons


class ObserverWiringTests(WiringCase):
    def test_without_the_new_keys_the_icon_reader_is_unchanged(self):
        self.assertIsNone(self.reader(screen=ScreenConfig()))
        self.assertIsNone(self.reader())
        observer = self.build(screen=ScreenConfig(), calibration_dir=self.reports)
        self.assertIsInstance(observer.config.icons, FingerprintIconReader)
        self.assertIsNone(observer.identity)
        self.assertNotIn("identity_sources", observer.context())
        self.assertFalse(self.reports.exists())  # rien n'est écrit sans source configurée

    def test_client_jar_builds_the_composite_reader_and_caches_the_templates(self):
        before = snapshot(self.tmp)
        observer = self.build(screen=ScreenConfig(client_jar=str(self.jar)), calibration_dir=self.reports)
        icons = observer.config.icons
        self.assertIsInstance(icons, CompositeIconReader)
        self.assertEqual(icons.sources, ("learned", "templates"))
        field = icons.identify(*slot_frame(coal_texels()), captured_at=T)
        self.assertEqual((field.value, field.confidence), (COAL, 0.9))
        self.assertEqual(len(list(self.reports.glob("identity-*.json"))), 1)
        context = observer.context()
        self.assertEqual(context["identity_sources"], {"mode": "auto", "active": True, "templates": 2,
                                                       "skipped": 1, "cache": "built"})
        self.assertNotIn(str(self.tmp), json.dumps(context))  # aucun chemin réel dans le contexte
        after = snapshot(self.tmp)
        written = {name for name in after if name not in before}
        self.assertTrue(all(Path(name).is_relative_to(self.tmp / "reports") for name in written), written)
        for name, state in before.items():  # instance, options.txt et jar : octets, tailles et dates identiques
            self.assertEqual(after[name], state, msg=name)

    def test_the_silhouettes_of_empty_armor_slots_come_from_the_configured_resources(self):
        from test_screen_templates import silhouette_files

        jar = write_jar(self.tmp / "with-silhouettes.jar", {**catalog(), **silhouette_files()})
        icons = self.build(client_jar=str(jar)).config.icons
        self.assertEqual(icons.silhouettes.keys(), (("armor", 0), ("armor", 1), ("armor", 2), ("armor", 3),
                                                    ("offhand", 0)))
        plain = self.build(client_jar=str(self.jar))  # un client sans ces textures : comportement d'avant
        self.assertIsNone(plain.config.icons.silhouettes)
        self.assertNotIn("silhouettes", plain.identity.status)  # le contexte public ne change pas

    def test_without_a_calibration_directory_the_templates_work_without_any_disk_cache(self):
        before = snapshot(self.tmp)
        observer = self.build(client_jar=str(self.jar))
        self.assertEqual(observer.config.icons.sources, ("templates",))
        self.assertEqual(observer.identity.status["cache"], "built")
        self.assertEqual(snapshot(self.tmp), before)

    def test_the_cache_is_reused_then_invalidated_by_sources_identity_or_corruption(self):
        counter = mock.Mock(wraps=observer_module.build_templates)
        with mock.patch.object(observer_module, "build_templates", counter):
            screen = ScreenConfig(client_jar=str(self.jar))
            self.build(screen=screen, calibration_dir=self.reports)
            self.assertEqual(counter.call_count, 1)
            again = self.build(screen=screen, calibration_dir=self.reports)  # autre session : lu sur disque
            self.assertEqual(counter.call_count, 1)
            self.assertEqual(again.identity.status["cache"], "hit")
            self.assertEqual(again.config.icons.identify(*slot_frame(coal_texels()), captured_at=T).value, COAL)
            os.utime(self.jar, ns=(5_000_000_000, 5_000_000_000))  # les sources changent
            self.build(screen=screen, calibration_dir=self.reports)
            self.assertEqual(counter.call_count, 2)
            self.build(screen=screen, calibration_dir=self.reports, version="9.9")  # l'identité change
            self.assertEqual(counter.call_count, 3)
            for path in self.reports.glob("identity-*.json"):  # cache illisible : reconstruit, jamais utilisé
                path.write_bytes(path.read_bytes()[:-40])
            damaged = self.build(screen=screen, calibration_dir=self.reports, version="9.9")
            self.assertEqual(counter.call_count, 4)
            self.assertEqual(damaged.config.icons.identify(*slot_frame(coal_texels()), captured_at=T).value, COAL)
            self.assertIn("identity.cache", [p["field"] for p in damaged.context()["resources"]])
            healed = self.build(screen=screen, calibration_dir=self.reports, version="9.9")  # réécrit proprement
            self.assertEqual(counter.call_count, 4)
            self.assertEqual(healed.identity.status["cache"], "hit")

    def test_resize_keeps_the_composite_and_reuses_the_templates_in_memory(self):
        counter = mock.Mock(wraps=observer_module.build_templates)
        with mock.patch.object(observer_module, "build_templates", counter):
            observer = self.build(client_jar=str(self.jar), calibration_dir=self.reports)
            self.api.size = (1280, 800)
            self.api.fixture = fx.world_scene(SPEC, 2, 1280, 800)
            observer.source.accept_current_window()
            before = observer.profile
            observer.observe()
            self.assertIsNot(observer.profile, before)
            self.assertIsInstance(observer.config.icons, CompositeIconReader)
            self.assertEqual(observer.identity.status["cache"], "memory")
            self.assertEqual(counter.call_count, 1)

    def test_resource_pack_directory_overrides_the_jar_in_priority_order(self):
        recolored = coal_texels().copy()
        recolored[recolored[:, :, 3] == 255, :3] = (200, 20, 20)
        pack = make_dir(self.tmp / "pack", {"assets/minecraft/textures/item/coal.png": rgba_png(recolored)})
        reader = self.reader(client_jar=str(self.jar), resource_sources=(str(pack),))
        self.assertEqual(reader.identify(*slot_frame(recolored), captured_at=T).value, COAL)
        self.assertFalse(reader.identify(*slot_frame(coal_texels()), captured_at=T).ok)  # le jar est masqué
        plain = self.reader(client_jar=str(self.jar))
        self.assertEqual(plain.identify(*slot_frame(coal_texels()), captured_at=T).value, COAL)

    def test_truncated_or_missing_sources_keep_the_current_reader_with_an_explicit_problem(self):
        broken = self.tmp / "broken.jar"
        broken.write_bytes(self.jar.read_bytes()[:30])
        for options in ({"client_jar": str(broken)}, {"client_jar": str(self.tmp / "absent.jar")},
                        {"client_jar": str(self.jar), "resource_sources": (str(broken),)}):
            observer = self.build(calibration_dir=self.reports, **options)
            self.assertIsInstance(observer.config.icons, FingerprintIconReader)  # la calibration seule, inchangée
            problems = [p for p in observer.context()["resources"] if p["field"] == "identity.sources"]
            self.assertTrue(problems, msg=options)
            self.assertEqual(problems[0]["code"], "unreadable")
            self.assertNotIn(str(self.tmp), problems[0]["detail"])
            self.assertFalse(observer.context()["identity_sources"]["active"])
        bare = self.build(client_jar=str(broken))
        self.assertIsNone(bare.config.icons)

    def test_a_jar_without_flat_items_adds_no_reader(self):
        empty = make_zip(self.tmp / "empty.jar", {"assets/minecraft/lang/en_us.json": b"{}"})
        observer = self.build(client_jar=str(empty), calibration_dir=self.reports)
        self.assertIsInstance(observer.config.icons, FingerprintIconReader)
        self.assertIn("identity.templates", [p["field"] for p in observer.context()["resources"]])

    def test_modes_off_and_hover_disable_the_templates_and_an_explicit_reader_wins(self):
        for mode in ("off", "hover"):
            screen = ScreenConfig(client_jar=str(self.jar), identity=IdentityConfig(mode=mode))
            observer = self.build(screen=screen, calibration_dir=self.reports)
            self.assertIsInstance(observer.config.icons, FingerprintIconReader, msg=mode)
            self.assertIsNone(observer.identity)
        explicit = learned_reader("minecraft:stone", coal_texels())
        observer = self.build(screen=ScreenConfig(client_jar=str(self.jar)), icons=explicit)
        self.assertIs(observer.config.icons, explicit)

    def test_tolerance_comes_from_the_configuration(self):
        near = coal_texels().copy()
        near[near[:, :, 3] == 255, 0] += 2
        strict = ScreenConfig(client_jar=str(self.jar), identity=IdentityConfig(tolerance=1))
        self.assertFalse(self.reader(screen=strict).identify(*slot_frame(near), captured_at=T).ok)
        default = ScreenConfig(client_jar=str(self.jar))
        self.assertEqual(self.reader(screen=default).identify(*slot_frame(near), captured_at=T).value, COAL)

    def test_the_cache_is_never_written_inside_the_instance_or_a_pack_directory(self):
        pack = make_dir(self.tmp / "pack", {"assets/minecraft/textures/item/coal.png": b"x"})
        for folder, options in ((self.instance / "reports", {"client_jar": str(self.jar)}),
                                (pack / "cache", {"client_jar": str(self.jar), "resource_sources": (str(pack),)})):
            before = snapshot(self.instance) | snapshot(pack)
            observer = self.build(calibration_dir=folder, **options)
            self.assertFalse(folder.exists(), msg=str(folder))
            self.assertEqual(snapshot(self.instance) | snapshot(pack), before)
            self.assertIn("identity.cache", [p["field"] for p in observer.context()["resources"]])
            self.assertIsNotNone(observer.config.icons)

    def test_identity_sources_require_a_source_and_valid_options(self):
        with self.assertRaises(Uncertain):
            IdentitySources()
        with self.assertRaises(Uncertain):
            IdentitySources(self.jar, config="auto")

    def test_unknown_scale_disables_the_templates_with_a_problem(self):
        sources = IdentitySources(self.jar)
        reader, problems = sources.compose(dataclasses.replace(fx.fictive_profile(), gui_scale=NOT_READ), None)
        self.assertIsNone(reader)
        self.assertEqual(problems[0].field, "identity.templates")

    def test_listed_file_packs_without_resource_sources_are_reported(self):
        sources = IdentitySources(self.jar)
        reader, problems = sources.compose(fx.fictive_profile(packs=("vanilla", "file/Pack.zip")), None)
        self.assertIsInstance(reader, CompositeIconReader)
        self.assertIn("identity.packs", [p.field for p in problems])
        _, plain = sources.compose(fx.fictive_profile(), None)
        self.assertNotIn("identity.packs", [p.field for p in plain])

    def test_decode_is_the_client_png_decoder(self):
        self.assertIs(observer_module.decode_png, decode_png)


if __name__ == "__main__":
    unittest.main()
