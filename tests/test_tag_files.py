"""Lot A : lecture des tags de blocs et d'objets dans des jars fabriqués (client et mods)."""

import io
import json
import sys
import tempfile
import unittest
import unittest.mock
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime import tag_files
from runtime.tag_files import cached, read_block_tags

from minecraftia.block_tools import MAX_TAG_BYTES, tool_for_block
from minecraftia.state import Uncertain
from test_block_tools import doc, vanilla


def write_jar(path, files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data if isinstance(data, bytes) else json.dumps(data))
    path.write_bytes(buffer.getvalue())
    return path


class TagFilesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        tag_files.clear_cache()
        self.addCleanup(tag_files.clear_cache)
        self.client = write_jar(self.root / "client.jar", vanilla())

    def mods(self, **jars):
        folder = self.root / "mods"
        folder.mkdir(exist_ok=True)
        for name, files in jars.items():
            write_jar(folder / f"{name}.jar", files)
        return self.root

    def test_client_only(self):
        tags = read_block_tags(self.client)
        self.assertEqual(tags.sources, ("client.jar",))
        self.assertEqual(tool_for_block("minecraft:iron_ore", tags).min_tier, "stone")

    def test_1_21_folder_names(self):
        jar = write_jar(self.root / "new.jar", vanilla("block", "item"))
        self.assertEqual(read_block_tags(jar).blocks, read_block_tags(self.client).blocks)

    def test_mods_extend_and_replace_in_order(self):
        instance = self.mods(
            a_mod={"data/minecraft/tags/blocks/mineable/pickaxe.json": doc("m:rock"),
                   "data/m/tags/blocks/mineable/hammer.json": doc("m:rock")},
            b_mod={"data/minecraft/tags/blocks/mineable/shovel.json": doc("minecraft:sand", replace=True)})
        tags = read_block_tags(self.client, instance)
        self.assertEqual(tags.sources, ("client.jar", "a_mod.jar", "b_mod.jar"))
        self.assertEqual(tool_for_block("m:rock", tags).tool_kinds, ("hammer", "pickaxe"))
        self.assertEqual(tags.blocks["minecraft:mineable/shovel"], frozenset({"minecraft:sand"}))
        self.assertIn("minecraft:stone", tags.blocks["minecraft:mineable/pickaxe"])

    def test_unreadable_mod_is_ignored_unreadable_client_is_uncertain(self):
        instance = self.mods(good={"data/m/tags/blocks/x.json": doc("m:one")})
        (instance / "mods" / "bad.jar").write_bytes(b"not a zip")
        tags = read_block_tags(self.client, instance)
        self.assertEqual(tags.sources, ("client.jar", "good.jar"))
        bad = self.root / "bad_client.jar"
        bad.write_bytes(b"not a zip")
        with self.assertRaises(Uncertain):
            read_block_tags(bad, instance)
        with self.assertRaises(Uncertain):
            read_block_tags(self.root / "missing.jar")

    def test_no_block_tag_is_uncertain(self):
        empty = write_jar(self.root / "empty.jar", {"data/minecraft/recipes/a.json": {}})
        with self.assertRaises(Uncertain):
            read_block_tags(empty)

    def test_oversized_document_is_skipped(self):
        files = {**vanilla(), "data/m/tags/blocks/huge.json": b" " * (MAX_TAG_BYTES + 10)}
        tags = read_block_tags(write_jar(self.root / "big.jar", files))
        self.assertNotIn("m:huge", tags.blocks)
        self.assertIn("minecraft:wool", tags.blocks)

    def test_budget_stops_further_jars(self):
        instance = self.mods(a_mod={"data/m/tags/blocks/x.json": doc("m:one")})
        with unittest.mock.patch.object(tag_files, "MAX_TAG_TOTAL_BYTES", 1):
            with self.assertRaises(Uncertain):  # le client dépasse déjà la borne : rien n'est lu
                read_block_tags(self.client, instance)

    def test_no_recipes_or_lookalike_folders_are_read(self):
        files = {**vanilla(), "data/minecraft/datapacks/p/data/minecraft/tags/blocks/mineable/axe.json": doc("x:y")}
        tags = read_block_tags(write_jar(self.root / "dp.jar", files))
        self.assertNotIn("x:y", tags.blocks["minecraft:mineable/axe"])

    def test_cached_reads_once_and_rereads_on_change(self):
        first = cached(None, "1.20.6", client_jar=self.client)
        self.assertIs(cached(None, "1.20.6", client_jar=self.client), first)
        write_jar(self.client, {**vanilla(), "data/m/tags/blocks/new.json": doc("m:one")})
        second = cached(None, "1.20.6", client_jar=self.client)
        self.assertIsNot(second, first)
        self.assertIn("m:new", second.blocks)
        tag_files.clear_cache()
        self.assertIsNot(cached(None, "1.20.6", client_jar=self.client), second)


if __name__ == "__main__":
    unittest.main()
