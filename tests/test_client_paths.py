"""Lot ID5 : détection des chemins du client (jar, index d'actifs) depuis les dossiers de l'instance et du lanceur.
Arborescences temporaires et jars factices (un ``version.json``) ; aucun fichier de compte ni ligne de commande."""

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

from runtime.client_files import (
    FONT_MEMBER,
    detect_assets,
    detect_client_jar,
    detect_client_paths,
    resolve_client_version,
)
from runtime.screen_observer import build_screen_observer

import screen_fixtures as fx
from minecraftia.state import ScreenConfig, Uncertain
from test_client_resources import snapshot
from test_screen_observer import DATA, SPEC, FakeApi

V = "1.20.6"
LANG_FR = b'{"container.chest": "Coffre"}'


def fake_jar(path, version=V, *, version_json=True, extra=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        if version_json:
            archive.writestr("version.json", json.dumps({"id": version, "name": version}))
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return path


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
    return path


class Launcher(unittest.TestCase):
    """Disposition fictive : ``<tmp>/launcher/{bin/{versions,assets},instances/mon-instance}``."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.launcher = self.tmp / "launcher"
        self.bin = self.launcher / "bin"
        self.instance = self.launcher / "instances" / "mon-instance"
        self.instance.mkdir(parents=True)

    def add_jar(self, version=V, **options):
        return fake_jar(self.bin / "versions" / version / f"{version}.jar", **options)

    def add_assets(self, version=V, index="17"):
        write(self.bin / "versions" / version / f"{version}.json", {"id": version, "assetIndex": {"id": index},
                                                                    "arguments": {"jvm": ["--accessToken"]}})
        write(self.bin / "assets" / "indexes" / f"{index}.json", {"objects": {}})
        return self.bin / "assets"


class VersionTests(Launcher):
    def test_configured_version_wins_and_is_validated(self):
        write(self.instance / "instance.json", {"mcVersion": "1.21.1"})
        self.assertEqual(resolve_client_version(self.instance, V), V)
        for bad in ("", "../x", "a/b", "1.20 6", 3):
            with self.assertRaises(Uncertain, msg=repr(bad)):
                resolve_client_version(self.instance, bad)

    def test_version_is_read_from_whitelisted_metadata_only(self):
        write(self.instance / "instance.json", {"mcVersion": V, "version": "9.9", "jvmArgs": "--accessToken x"})
        self.assertEqual(resolve_client_version(self.instance), V)

    def test_unknown_or_contradictory_metadata_is_refused(self):
        with self.assertRaises(Uncertain):
            resolve_client_version(self.instance)
        write(self.instance / "instance.json", {"mcVersion": V})
        write(self.instance / "mmc-pack.json", {"components": [{"uid": "net.minecraft", "version": "1.21.1"},
                                                               {"uid": "net.fabricmc", "version": "0.1"}]})
        with self.assertRaises(Uncertain) as context:
            resolve_client_version(self.instance)
        self.assertIn("1.21.1", str(context.exception))


class JarTests(Launcher):
    def test_single_candidate_in_a_launcher_folder_next_to_the_instance_ancestors(self):
        jar = self.add_jar()
        self.assertEqual(detect_client_jar(self.instance, V), jar)

    def test_library_layout_and_instance_local_layout(self):
        jar = fake_jar(self.launcher / "libraries/com/mojang/minecraft" / V / f"minecraft-{V}-client.jar")
        self.assertEqual(detect_client_jar(self.instance, V), jar)
        local = fake_jar(self.instance / "versions" / V / f"{V}.jar")
        self.assertEqual(detect_client_jar(self.instance, V), local)  # identique : un seul candidat distinct

    def test_version_read_from_metadata_when_not_configured(self):
        write(self.instance / "instance.json", {"mcVersion": V})
        jar = self.add_jar()
        self.assertEqual(detect_client_jar(self.instance), jar)

    def test_jar_of_another_internal_version_is_rejected_and_reported(self):
        fake_jar(self.bin / "versions" / V / f"{V}.jar", "1.20.1")
        with self.assertRaises(Uncertain) as context:
            detect_client_jar(self.instance, V)
        message = str(context.exception)
        self.assertIn("aucun candidat", message)
        self.assertIn("1.20.1", message)
        self.assertNotIn(str(self.tmp), message)  # emplacements relatifs à l'instance, pas de chemin réel

    def test_jar_without_internal_version_json_or_unreadable_is_rejected(self):
        self.add_jar(version_json=False)
        with self.assertRaises(Uncertain):
            detect_client_jar(self.instance, V)
        write(self.bin / "versions" / V / f"{V}.jar", b"pas un zip")
        with self.assertRaises(Uncertain):
            detect_client_jar(self.instance, V)

    def test_two_different_valid_jars_fail_and_list_both_candidates(self):
        self.add_jar()
        fake_jar(self.launcher / "libraries/com/mojang/minecraft" / V / f"minecraft-{V}-client.jar",
                 extra={"assets/minecraft/x": b"different"})
        with self.assertRaises(Uncertain) as context:
            detect_client_jar(self.instance, V)
        message = str(context.exception)
        self.assertIn("plusieurs candidats", message)
        self.assertIn(f"<instance>/../../bin/versions/{V}/{V}.jar", message)
        self.assertIn("libraries/com/mojang/minecraft", message)
        self.assertNotIn(str(self.tmp), message)

    def test_no_candidate_fails_explicitly(self):
        with self.assertRaises(Uncertain) as context:
            detect_client_jar(self.instance, V)
        self.assertIn("aucun candidat", str(context.exception))

    def test_search_is_bounded_in_depth(self):
        self.add_jar()
        deep = self.launcher
        for name in "abcdef":
            deep = deep / name
        deep.mkdir(parents=True)
        with self.assertRaises(Uncertain):
            detect_client_jar(deep, V, max_ancestors=2)
        self.assertTrue(detect_client_jar(deep, V, max_ancestors=6))

    def test_a_loader_version_directory_is_never_taken_for_the_vanilla_jar(self):
        fake_jar(self.bin / "versions" / f"{V}-forge-1.0" / f"{V}-forge-1.0.jar", f"{V}-forge-1.0")
        with self.assertRaises(Uncertain):
            detect_client_jar(self.instance, V)


class AssetsTests(Launcher):
    def test_index_id_comes_from_the_version_json_and_the_folder_from_the_index_file(self):
        assets = self.add_assets()
        self.assertEqual(detect_assets(self.instance, V), (assets, "17"))

    def test_unknown_index_or_missing_folder_or_two_folders_fail(self):
        with self.assertRaises(Uncertain):
            detect_assets(self.instance, V)
        write(self.bin / "versions" / V / f"{V}.json", {"id": V, "assetIndex": {"id": "17"}})
        with self.assertRaises(Uncertain) as context:
            detect_assets(self.instance, V)
        self.assertIn("aucun candidat", str(context.exception))
        write(self.bin / "assets/indexes/17.json", {"objects": {}})
        write(self.launcher / "assets/indexes/17.json", {"objects": {}})
        with self.assertRaises(Uncertain) as context:
            detect_assets(self.instance, V)
        self.assertIn("plusieurs candidats", str(context.exception))

    def test_unsafe_index_id_is_ignored(self):
        write(self.bin / "versions" / V / f"{V}.json", {"id": V, "assetIndex": {"id": "../../x"}})
        with self.assertRaises(Uncertain):
            detect_assets(self.instance, V)


class GroupedDetectionTests(Launcher):
    def test_problems_are_values_without_absolute_paths(self):
        result = detect_client_paths(self.instance, V)
        self.assertIsNone(result.client_jar)
        self.assertEqual({p.field for p in result.problems}, {"client.jar", "client.assets"})
        self.assertTrue(all(str(self.tmp) not in p.detail for p in result.problems))
        self.assertEqual(detect_client_paths(self.instance).problems[0].field, "client.version")

    def test_found_everything(self):
        jar, assets = self.add_jar(), self.add_assets()
        result = detect_client_paths(self.instance, V)
        self.assertEqual((result.client_jar, result.assets_dir, result.assets_index, result.problems),
                         (jar, assets, "17", ()))


class SafetyTests(Launcher):
    def test_account_files_are_never_opened_or_listed_and_nothing_is_written(self):
        self.add_jar()
        self.add_assets()
        write(self.instance / "instance.json", {"mcVersion": V})
        decoys = [write(folder / name, {"accessToken": "SECRET"})
                  for folder in (self.instance, self.launcher, self.bin, self.tmp)
                  for name in ("launcher_accounts.json", "accounts.json", "accounts-v2.json", "launcher_profiles.json")]
        opened, real_open = [], builtins.open

        def spy(file, *args, **kwargs):
            opened.append(str(file))
            return real_open(file, *args, **kwargs)

        before = snapshot(self.tmp)
        with mock.patch.object(builtins, "open", spy), mock.patch.object(io, "open", spy):
            detect_client_paths(self.instance)
            detect_client_paths(self.instance, V)
        self.assertTrue(opened)
        for decoy in decoys:
            self.assertNotIn(str(decoy), opened)
        self.assertFalse([name for name in opened if "account" in Path(name).name.lower()
                          or "profiles" in Path(name).name.lower()])
        self.assertEqual(snapshot(self.tmp), before)


class ObserverWiringTests(Launcher):
    def setUp(self):
        super().setUp()
        shutil.copy(DATA / "options_default_qwerty.txt", self.instance / "options.txt")
        self.clock = fx.FakeClock(100.0)
        profile = fx.reader_config(fx.fictive_profile())
        self.reader_options = {"phase": fx.day_phase, "f3_style": profile.f3_style, "menu_style": profile.menu_style}

    def build(self, **options):
        options.setdefault("api", FakeApi(fx.world_scene(SPEC)))
        options.setdefault("hwnd", 1001)
        options.setdefault("version", V)
        options.setdefault("reader_options", self.reader_options)
        options.setdefault("clock", self.clock)
        options.setdefault("sleep", self.clock.advance)
        return build_screen_observer(**options)

    def fonts(self):
        """Mémorise le chemin et le membre passés à ``read_png`` (feuille fictive de la police)."""
        calls = []

        def fake_read_png(path, member=None):
            calls.append((str(path), member))
            return None

        return calls, fake_read_png

    def test_missing_keys_are_detected_and_explicit_keys_win(self):
        jar = self.add_jar(extra={"assets/minecraft/lang/en_us.json": LANG_FR})
        self.add_assets()
        calls, fake_read_png = self.fonts()
        with mock.patch("runtime.screen_observer.read_png", fake_read_png), \
                mock.patch("runtime.screen_observer.font_from_glyph_sheet", return_value=fx.fictive_font()):
            observer = self.build(instance_dir=self.instance, screen=ScreenConfig(version=V))
            self.assertEqual(calls[-1], (str(jar), FONT_MEMBER))
            self.assertEqual(observer.identity.client_jar, str(jar))
            self.assertEqual(observer.detection_problems, ())
            self.assertEqual(observer.names_loader("en_us"), {"container.chest": "Coffre"})  # en_us : dans le jar
            with self.assertRaises(Uncertain):  # autre langue : par l'index d'actifs détecté (ici vide)
                observer.names_loader("fr_fr")
            explicit = fake_jar(self.tmp / "explicite" / "client.jar", "1.20.1")  # version quelconque : jamais recoupée
            observer = self.build(instance_dir=self.instance,
                                  screen=ScreenConfig(version=V, client_jar=str(explicit), font_path=str(explicit),
                                                      font_member="assets/x.png"))
            self.assertEqual(calls[-1], (str(explicit), "assets/x.png"))
            self.assertEqual(observer.identity.client_jar, str(explicit))

    def test_an_undeclared_version_comes_from_the_instance_metadata_and_reaches_the_profile(self):
        self.add_jar()
        self.add_assets()
        write(self.instance / "instance.json", {"mcVersion": V})
        observer = self.build(instance_dir=self.instance, screen=ScreenConfig(), version=None, font=fx.fictive_font())
        self.assertEqual(observer.profile.version.value, V)
        self.assertEqual(observer.detection_problems, ())
        observer = self.build(instance_dir=self.instance, screen=ScreenConfig(), version=None, font=fx.fictive_font(),
                              detect_paths=False)  # détection coupée : rien n'est déduit, le profil reste sans version
        self.assertFalse(observer.profile.version.ok)

    def test_detection_can_be_disabled_and_changes_nothing_without_an_instance(self):
        self.add_jar()
        observer = self.build(instance_dir=self.instance, screen=ScreenConfig(version=V), font=fx.fictive_font(),
                              detect_paths=False)
        self.assertIsNone(observer.identity)
        self.assertEqual(observer.detection_problems, ())

    def test_failure_is_a_problem_without_path_and_the_font_error_is_explicit(self):
        observer = self.build(instance_dir=self.instance, screen=ScreenConfig(version=V), font=fx.fictive_font())
        self.assertIsNone(observer.identity)
        fields = [row["field"] for row in observer.context()["client_paths"]]
        self.assertIn("client.jar", fields)
        self.assertNotIn("client.jar", [row["field"] for row in observer.context()["resources"]])
        self.assertNotIn(str(self.tmp), json.dumps(observer.context()["client_paths"]))
        with self.assertRaises(Uncertain) as context:
            self.build(instance_dir=self.instance, screen=ScreenConfig(version=V))
        self.assertIn("Détection", str(context.exception))

    def test_ambiguity_is_reported_and_no_jar_is_chosen(self):
        self.add_jar()
        fake_jar(self.launcher / "libraries/com/mojang/minecraft" / V / f"minecraft-{V}-client.jar",
                 extra={"assets/minecraft/x": b"d"})
        observer = self.build(instance_dir=self.instance, screen=ScreenConfig(version=V), font=fx.fictive_font())
        self.assertIsNone(observer.identity)
        self.assertIn("plusieurs candidats", observer.detection_problems[0].detail)


if __name__ == "__main__":
    unittest.main()
