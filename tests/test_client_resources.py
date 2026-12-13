"""Lot ID2 : sources de ressources du client (jar, zip, dossier de pack), lecture seule. Données synthétiques."""

import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.client_files import (
    ResourceSource,
    ResourceStack,
    open_resource_stack,
    resource_signature,
    resource_stack_signature,
    safe_resource_path,
)

from minecraftia.state import Uncertain

COAL = "assets/minecraft/textures/item/coal.png"
MODEL = "assets/minecraft/models/item/coal.json"
LANG = "assets/minecraft/lang/en_us.json"


def make_zip(path, files, *, compression=zipfile.ZIP_DEFLATED):
    with zipfile.ZipFile(path, "w", compression) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return Path(path)


def make_dir(root, files):
    for name, data in files.items():
        target = Path(root, *name.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return Path(root)


def snapshot(folder):
    """Arbre complet (chemins, tailles, dates, octets) : pour prouver qu'une lecture n'écrit rien."""
    state = {}
    for base, dirs, files in os.walk(folder):
        for name in [*dirs, *files]:
            path = Path(base, name)
            stat = path.stat()
            state[str(path)] = (stat.st_size, stat.st_mtime_ns, path.read_bytes() if path.is_file() else None)
    return state


class TempCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)


class SafePathTests(unittest.TestCase):
    def test_only_relative_lowercase_resource_paths_are_accepted(self):
        self.assertEqual(safe_resource_path(COAL), COAL)
        for bad in ("", "/etc/passwd", "../x", "assets/../x", "assets/./x", "assets//x", "C:/x", "C:\\x",
                    "assets\\minecraft\\x", "assets/mine\0craft/x", "Assets/x", "assets/x/", "a" * 600, None, 3):
            self.assertIsNone(safe_resource_path(bad), msg=repr(bad))


class ZipSourceTests(TempCase):
    def test_reads_members_and_lists_assets_without_writing(self):
        jar = make_zip(self.tmp / "client.jar", {COAL: b"png", MODEL: b"{}", "META-INF/x": b"y",
                                                 "assets/minecraft/lang/": b""})
        before = snapshot(self.tmp)
        with ResourceSource(jar) as source:
            self.assertEqual(source.kind, "zip")
            self.assertEqual(source.read(COAL), b"png")
            self.assertIsNone(source.read("assets/minecraft/textures/item/absent.png"))
            self.assertIsNone(source.read("assets/minecraft/lang"))  # entrée de dossier
            self.assertEqual(source.paths(), (MODEL, COAL))
            self.assertEqual((source.errors, source.refused), (0, 0))
        self.assertEqual(snapshot(self.tmp), before)

    def test_path_outside_the_source_is_refused_and_counted(self):
        jar = make_zip(self.tmp / "client.jar", {COAL: b"png", "x": b"secret"})
        with ResourceSource(jar) as source:
            for bad in ("../client.jar", "/x", "C:/x", "assets/../../x", "assets\\minecraft\\x"):
                self.assertIsNone(source.read(bad), msg=bad)
            self.assertEqual(source.refused, 5)

    def test_size_is_bounded_even_when_the_declared_size_is_small(self):
        jar = make_zip(self.tmp / "client.jar", {COAL: b"x" * 100, MODEL: b"{}"})
        with ResourceSource(jar, max_bytes=50) as source:
            self.assertIsNone(source.read(COAL))
            self.assertEqual(source.errors, 1)
            self.assertEqual(source.read(MODEL), b"{}")

    def test_corrupt_member_is_an_error_not_a_crash(self):
        jar = make_zip(self.tmp / "client.jar", {COAL: bytes(range(256)) * 8}, compression=zipfile.ZIP_STORED)
        raw = bytearray(jar.read_bytes())
        raw[raw.index(bytes(range(256))) + 10] ^= 0xFF  # un octet de données change : somme de contrôle fausse
        jar.write_bytes(bytes(raw))
        with ResourceSource(jar) as source:
            self.assertIsNone(source.read(COAL))
            self.assertEqual(source.errors, 1)

    def test_truncated_or_invalid_archive_is_uncertain(self):
        jar = make_zip(self.tmp / "client.jar", {COAL: b"png" * 1000})
        data = jar.read_bytes()
        truncated = self.tmp / "truncated.jar"
        truncated.write_bytes(data[: len(data) // 2])
        empty = self.tmp / "empty.jar"
        empty.write_bytes(b"")
        garbage = self.tmp / "garbage.jar"
        garbage.write_bytes(b"pas une archive" * 10)
        for bad in (truncated, empty, garbage, self.tmp / "absent.jar"):
            with self.assertRaises(Uncertain, msg=bad.name):
                ResourceSource(bad)
        with self.assertRaises(Uncertain):
            ResourceSource(jar, max_bytes=0)


class DirectorySourceTests(TempCase):
    def test_reads_files_and_lists_assets_without_writing(self):
        pack = make_dir(self.tmp / "pack", {COAL: b"png", MODEL: b"{}", "pack.mcmeta": b"{}"})
        before = snapshot(self.tmp)
        with ResourceSource(pack) as source:
            self.assertEqual(source.kind, "dir")
            self.assertEqual(source.read(COAL), b"png")
            self.assertIsNone(source.read("assets/minecraft/textures/item/absent.png"))
            self.assertIsNone(source.read("assets/minecraft/textures"))  # dossier
            self.assertEqual(source.paths(), (MODEL, COAL))
        self.assertEqual(snapshot(self.tmp), before)

    def test_a_file_next_to_the_pack_is_never_read(self):
        make_dir(self.tmp, {"secret.txt": b"secret"})
        pack = make_dir(self.tmp / "pack", {COAL: b"png"})
        with ResourceSource(pack) as source:
            for bad in ("../secret.txt", "assets/../../secret.txt", "/secret.txt", f"{self.tmp.as_posix()}/secret.txt"):
                self.assertIsNone(source.read(bad), msg=bad)
            self.assertEqual(source.refused, 4)

    def test_symbolic_link_leaving_the_pack_is_refused(self):
        outside = make_dir(self.tmp / "outside", {"data.png": b"secret"})
        pack = make_dir(self.tmp / "pack", {COAL: b"png"})
        link = pack / "assets" / "minecraft" / "linked"
        try:
            os.symlink(outside, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("liens symboliques indisponibles")
        with ResourceSource(pack) as source:
            self.assertIsNone(source.read("assets/minecraft/linked/data.png"))
            self.assertEqual(source.refused, 1)

    def test_oversized_file_is_an_error(self):
        pack = make_dir(self.tmp / "pack", {COAL: b"x" * 100})
        with ResourceSource(pack, max_bytes=50) as source:
            self.assertIsNone(source.read(COAL))
            self.assertEqual(source.errors, 1)


class StackTests(TempCase):
    def test_first_source_that_provides_a_path_wins_and_the_jar_is_last(self):
        jar = make_zip(self.tmp / "client.jar", {COAL: b"jar", MODEL: b"jar-model", LANG: b"jar-lang"})
        zipped = make_zip(self.tmp / "zipped.zip", {COAL: b"zip", MODEL: b"zip-model"})
        folder = make_dir(self.tmp / "folder", {COAL: b"dir"})
        stack, problems = open_resource_stack(jar, [folder, zipped])
        self.assertEqual(problems, ())
        with stack:
            self.assertEqual(stack.read(COAL), b"dir")  # le dossier, premier de la liste
            self.assertEqual(stack.read(MODEL), b"zip-model")  # le zip, deuxième
            self.assertEqual(stack.read(LANG), b"jar-lang")  # seul le jar le fournit
            self.assertIsNone(stack.read("assets/minecraft/textures/item/none.png"))
            self.assertEqual(stack.paths(), (LANG, MODEL, COAL))
        reversed_stack, _ = open_resource_stack(jar, [zipped, folder])
        with reversed_stack:
            self.assertEqual(reversed_stack.read(COAL), b"zip")

    def test_packs_without_a_jar_are_allowed(self):
        folder = make_dir(self.tmp / "folder", {COAL: b"dir"})
        stack, problems = open_resource_stack(None, [folder])
        self.assertEqual(problems, ())
        with stack:
            self.assertEqual(stack.read(COAL), b"dir")

    def test_one_unreadable_source_refuses_the_whole_stack_with_an_explicit_problem(self):
        jar = make_zip(self.tmp / "client.jar", {COAL: b"jar"})
        data = jar.read_bytes()
        broken = self.tmp / "broken.zip"
        broken.write_bytes(data[:20])
        for client_jar, sources, label in ((broken, [], "client_jar"), (jar, [broken], "resource_sources[0]"),
                                           (jar, [self.tmp / "absent"], "resource_sources[0]")):
            stack, problems = open_resource_stack(client_jar, sources)
            self.assertIsNone(stack)
            self.assertEqual(problems[0].code, "unreadable")
            self.assertEqual(problems[0].field, "identity.sources")
            self.assertIn(label, problems[0].detail)
            self.assertNotIn(str(self.tmp), problems[0].detail)  # jamais de chemin réel

    def test_invalid_lists_are_refused_without_crash(self):
        for client_jar, sources in ((None, []), ("", []), (None, [""]), (None, [3]), (None, ["x"] * 17)):
            stack, problems = open_resource_stack(client_jar, sources)
            self.assertIsNone(stack)
            self.assertTrue(problems)

    def test_stack_counts_errors_and_refusals_of_every_source(self):
        jar = make_zip(self.tmp / "client.jar", {COAL: b"x" * 100})
        stack, _ = open_resource_stack(jar, [], max_bytes=50)
        with stack:
            stack.read(COAL)
            stack.read("../x")
            self.assertEqual((stack.errors, stack.refused), (1, 1))
        self.assertIsInstance(stack, ResourceStack)


class SignatureTests(TempCase):
    def test_archive_signature_follows_size_and_date_and_directory_signature_follows_files(self):
        jar = make_zip(self.tmp / "client.jar", {COAL: b"a"})
        folder = make_dir(self.tmp / "folder", {COAL: b"a"})
        before = (resource_signature(jar), resource_signature(folder), resource_stack_signature(jar, [folder]))
        self.assertEqual(before, (resource_signature(jar), resource_signature(folder),
                                  resource_stack_signature(jar, [folder])))
        os.utime(jar, ns=(1, 1))
        self.assertNotEqual(resource_signature(jar), before[0])
        (folder / "assets" / "minecraft" / "textures" / "item" / "coal.png").write_bytes(b"ab")
        self.assertNotEqual(resource_signature(folder), before[1])
        make_dir(folder, {MODEL: b"{}"})
        self.assertNotEqual(resource_stack_signature(jar, [folder]), before[2])

    def test_stack_signature_depends_on_the_order_but_not_on_the_paths(self):
        one = make_zip(self.tmp / "one.zip", {COAL: b"1"})
        two = make_zip(self.tmp / "two.zip", {COAL: b"22"})
        self.assertNotEqual(resource_stack_signature(None, [one, two]), resource_stack_signature(None, [two, one]))
        moved = self.tmp / "other"
        moved.mkdir()
        shutil.copy2(one, moved / "renamed.zip")
        self.assertEqual(resource_stack_signature(None, [one]), resource_stack_signature(None, [moved / "renamed.zip"]))

    def test_missing_source_is_uncertain(self):
        with self.assertRaises(Uncertain):
            resource_signature(self.tmp / "absent")
        with self.assertRaises(Uncertain):
            resource_stack_signature(None, [])


if __name__ == "__main__":
    unittest.main()
