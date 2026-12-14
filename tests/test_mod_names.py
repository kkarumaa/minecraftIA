"""Noms d'objets des mods installés (identification par infobulle) : jars factices dans ``<jeu>/mods``, lecture
seule, aucune exécution de code de mod. Aucune entrée Windows, aucun Minecraft."""

import builtins
import io
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import runtime.client_files as client_files
from runtime.client_files import locate_mods_dir, read_mod_names
from runtime.screen_observer import build_screen_observer

import screen_fixtures as fx
from minecraftia.state import ScreenConfig
from test_client_resources import snapshot
from test_screen_observer import DATA, SPEC, FakeApi

VANILLA = {"item.minecraft.iron_ingot": "Iron Ingot", "block.minecraft.stone": "Stone",
           "item.minecraft.torch": "Torch"}


def lang(**entries):
    return json.dumps(entries).encode()


def jar(path, members):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


class ModsCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.instance = self.tmp / "instance"
        self.mods = self.instance / "mods"
        self.mods.mkdir(parents=True)


class ReadTests(ModsCase):
    def test_item_and_block_names_of_the_active_language_are_read(self):
        jar(self.mods / "alpha.jar", {
            "assets/alpha/lang/fr_fr.json": lang(**{"item.alpha.gem": "Gemme", "block.alpha.ore": "Minerai",
                                                    "item.alpha.gem.desc": "x", "item.alpha.fmt": "%s fois"}),
            "assets/alpha/lang/en_us.json": lang(**{"item.alpha.gem": "Gem"}),
            "alpha/Main.class": b"\xca\xfe\xba\xbe"})
        found = read_mod_names(self.instance, "fr_fr")
        self.assertEqual(len(found.tables), 1)
        self.assertEqual(set(found.tables[0]), {"item.alpha.gem", "block.alpha.ore"})
        self.assertEqual(found.problems, ())
        self.assertEqual(found.status, {"jars": 1, "with_lang": 1, "names": 2})
        self.assertEqual(set(read_mod_names(self.instance, "en_us").tables[0]), {"item.alpha.gem"})  # pas de repli
        self.assertEqual(read_mod_names(self.instance, "de_de").tables, ())

    def test_foreign_namespaces_and_minecraft_are_ignored_and_names_are_validated(self):
        jar(self.mods / "beta.jar", {
            "assets/beta/lang/en_us.json": lang(**{"item.beta.ok": "Ok", "item.gamma.stolen": "Stolen",
                                                   "item.minecraft.iron_ingot": "Renamed", "item.beta.Bad": "Bad"}),
            "assets/minecraft/lang/en_us.json": lang(**{"item.minecraft.stick": "Stick"}),
            "assets/Bad Space/lang/en_us.json": lang(**{"item.bad.x": "X"})})
        self.assertEqual(read_mod_names(self.instance, "en_us").tables, ({"item.beta.ok": "Ok"},))

    def test_corrupt_oversized_and_non_jar_files_are_ignored_and_reported_without_failing(self):
        jar(self.mods / "good.jar", {"assets/good/lang/en_us.json": lang(**{"item.good.a": "A"})})
        (self.mods / "broken.jar").write_bytes(b"not a zip at all")
        jar(self.mods / "badjson.jar", {"assets/x/lang/en_us.json": b"{ not json"})
        jar(self.mods / "badtype.jar", {"assets/y/lang/en_us.json": b'{"item.y.a": 3}'})
        jar(self.mods / "huge.jar", {"assets/z/lang/en_us.json": b" " * ((8 << 20) + 1)})
        (self.mods / "legacy.jar.disabled").write_bytes(b"x")
        (self.mods / "notes.txt").write_text("x")
        found = read_mod_names(self.instance, "en_us")
        self.assertEqual(found.tables, ({"item.good.a": "A"},))
        self.assertEqual(len(found.problems), 4)
        self.assertTrue(all(p.code == "unreadable" and p.field == "mods.names" for p in found.problems))
        text = " ".join(p.detail for p in found.problems)
        for name in ("broken.jar", "badjson.jar", "badtype.jar", "huge.jar"):
            self.assertIn(name, text)
        self.assertNotIn(str(self.tmp), text)  # nom de fichier seulement, jamais de chemin
        self.assertEqual(found.status["jars"], 5)

    def test_bounds_stop_reading_and_are_reported(self):
        for index in range(3):
            jar(self.mods / f"m{index}.jar", {f"assets/m{index}/lang/en_us.json": lang(**{f"item.m{index}.a": "A"})})
        with mock.patch.object(client_files, "MAX_MOD_JARS", 2):
            found = read_mod_names(self.instance, "en_us")
        self.assertEqual(len(found.tables), 2)
        self.assertEqual(found.problems[-1].code, "masked")
        with mock.patch.object(client_files, "MAX_MOD_NAMES", 1):
            found = read_mod_names(self.instance, "en_us")
        self.assertEqual(len(found.tables), 1)
        self.assertEqual(found.problems[-1].code, "masked")
        with mock.patch.object(client_files, "MAX_RESOURCE_ENTRIES", 0):
            self.assertEqual(len(read_mod_names(self.instance, "en_us").problems), 3)

    def test_invalid_language_reads_nothing(self):
        jar(self.mods / "a.jar", {"assets/a/lang/en_us.json": lang(**{"item.a.x": "X"})})
        for language in (None, "../x", "EN_US"):
            found = read_mod_names(self.instance, language)
            self.assertEqual(found.tables, ())
            self.assertEqual(len(found.problems), 1)

    def test_without_a_mods_folder_nothing_is_read(self):
        shutil.rmtree(self.mods)
        self.assertIsNone(locate_mods_dir(self.instance))
        self.assertIsNone(read_mod_names(self.instance, "en_us"))
        self.assertIsNone(read_mod_names(None, "en_us"))

    def test_mods_folder_follows_the_game_folder_of_options(self):
        shutil.rmtree(self.mods)
        game = self.instance / ".minecraft"
        (game / "mods").mkdir(parents=True)
        self.assertEqual(locate_mods_dir(self.instance), game / "mods")

    def test_nothing_is_written_and_only_jars_are_opened(self):
        jar(self.mods / "a.jar", {"assets/a/lang/en_us.json": lang(**{"item.a.x": "X"})})
        (self.mods / "broken.jar").write_bytes(b"junk")
        before, modes = snapshot(self.tmp), []
        real_open = builtins.open

        def spy(file, mode="r", *args, **kwargs):
            modes.append(mode)
            return real_open(file, mode, *args, **kwargs)

        with mock.patch.object(builtins, "open", spy), mock.patch.object(io, "open", spy):
            read_mod_names(self.instance, "en_us")
        self.assertTrue(modes)
        self.assertTrue(all(set(mode) <= set("rb") for mode in modes), modes)
        self.assertEqual(snapshot(self.tmp), before)


class ObserverTests(ModsCase):
    def setUp(self):
        super().setUp()
        shutil.copy(DATA / "options_default_qwerty.txt", self.instance / "options.txt")
        self.vanilla = self.tmp / "vanilla.json"
        self.vanilla.write_text(json.dumps(VANILLA), encoding="utf-8")
        self.clock = fx.FakeClock(100.0)
        profile = fx.reader_config(fx.fictive_profile())
        self.reader_options = {"phase": fx.day_phase, "f3_style": profile.f3_style, "menu_style": profile.menu_style}

    def build(self, **options):
        screen = ScreenConfig(instance_dir=str(self.instance), lang_path=str(self.vanilla))
        options.setdefault("api", FakeApi(fx.world_scene(SPEC)))
        options.setdefault("hwnd", 1001)
        options.setdefault("reader_options", self.reader_options)
        options.setdefault("clock", self.clock)
        options.setdefault("sleep", self.clock.advance)
        return build_screen_observer(screen=screen, font=fx.fictive_font(), detect_paths=False, **options)

    def language(self, observer):
        return observer.profile.language.value

    def test_mod_names_complete_the_table_and_collisions_stay_ambiguous(self):
        observer = self.build()
        language = self.language(observer)
        jar(self.mods / "alpha.jar", {f"assets/alpha/lang/{language}.json": lang(**{
            "item.alpha.gem": "Gem", "item.alpha.stone": "Stone", "item.alpha.twin": "Twin"})})
        jar(self.mods / "beta.jar", {f"assets/beta/lang/{language}.json": lang(**{"item.beta.twin": "Twin"})})
        names = observer.item_names()
        self.assertEqual(names.ids("Gem"), ("alpha:gem",))
        self.assertEqual(names.ids("Iron Ingot"), ("minecraft:iron_ingot",))  # vanilla inchangé
        self.assertEqual(names.ids("Stone"), ("alpha:stone", "minecraft:stone"))  # vanilla + mod : ambigu
        self.assertEqual(names.ids("Twin"), ("alpha:twin", "beta:twin"))  # deux mods : ambigu
        context = observer.context()["mod_names"]
        self.assertEqual((context["jars"], context["with_lang"], context["names"]), (2, 2, 4))

    def test_unreadable_mod_is_reported_in_the_context_and_the_rest_works(self):
        observer = self.build()
        (self.mods / "broken.jar").write_bytes(b"junk")
        jar(self.mods / "alpha.jar", {f"assets/alpha/lang/{self.language(observer)}.json": lang(**{
            "item.alpha.gem": "Gem"})})
        self.assertEqual(observer.item_names().ids("Gem"), ("alpha:gem",))
        problems = observer.context()["mod_names"]["problems"]
        self.assertEqual([p["field"] for p in problems], ["mods.names"])
        self.assertIn("broken.jar", problems[0]["detail"])

    def test_active_language_only(self):
        observer = self.build()
        jar(self.mods / "alpha.jar", {"assets/alpha/lang/xx_yy.json": lang(**{"item.alpha.gem": "Gem"})})
        self.assertEqual(observer.item_names().ids("Gem"), ())

    def test_instance_without_mods_is_identical_and_adds_no_context_key(self):
        shutil.rmtree(self.mods)
        observer = self.build()
        self.assertEqual(observer.item_names().ids("Stone"), ("minecraft:stone",))
        self.assertNotIn("mod_names", observer.context())

    def test_reading_can_be_disabled_and_explicit_names_win(self):
        observer = self.build(mod_names=False)
        jar(self.mods / "alpha.jar", {f"assets/alpha/lang/{self.language(observer)}.json": lang(**{
            "item.alpha.gem": "Gem"})})
        self.assertIsNone(observer.mod_names_loader)
        self.assertEqual(observer.item_names().ids("Gem"), ())
        explicit = build_screen_observer(
            screen=ScreenConfig(instance_dir=str(self.instance)), font=fx.fictive_font(), detect_paths=False,
            lang=VANILLA, api=FakeApi(fx.world_scene(SPEC)), hwnd=1001, reader_options=self.reader_options,
            clock=self.clock, sleep=self.clock.advance)
        self.assertIsNone(explicit.mod_names_loader)


if __name__ == "__main__":
    unittest.main()
