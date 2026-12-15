"""Lot E8.1 : recettes et tags (modèle, analyse, lecture des jars) sur des jars de test fabriqués."""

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

from runtime import recipe_files
from runtime.recipe_files import read_recipe_files

import recipe_fixtures as rf
from minecraftia import recipes
from minecraftia.recipes import RecipeBook, RecipeSkip, classify_member, parse_recipe


def book_of(files):
    book = RecipeBook()
    for name, document in files.items():
        book.add_member(name, json.dumps(document).encode())
    return book


class ParsingTests(unittest.TestCase):
    def test_member_names_cover_both_namings(self):
        self.assertEqual(classify_member("data/minecraft/recipes/a/b.json"), ("recipe", "minecraft:a/b"))
        self.assertEqual(classify_member("data/mod/recipe/x.json"), ("recipe", "mod:x"))
        self.assertEqual(classify_member("data/minecraft/tags/items/planks.json"), ("tag", "minecraft:planks"))
        self.assertEqual(classify_member("data/minecraft/tags/item/planks.json"), ("tag", "minecraft:planks"))
        for other in ("data/minecraft/tags/blocks/planks.json", "data/minecraft/advancements/recipes/x.json",
                      "assets/minecraft/recipes/x.json", "data/minecraft/recipes/x.txt", None):
            self.assertIsNone(classify_member(other))

    def test_shaped_keeps_the_grid_and_requirements(self):
        recipe = parse_recipe("minecraft:hopper", rf.shaped(
            "hopper", ["I I", "ICI", " I "], {"C": rf.item("chest"), "I": rf.item("iron_ingot")}))
        self.assertEqual((recipe.kind, recipe.result, recipe.result_count, recipe.width, recipe.height),
                         ("shaped", "minecraft:hopper", 1, 3, 3))
        self.assertEqual(sum(cell is None for cell in recipe.cells), 3)
        counts = {ingredient.items[0]: n for ingredient, n in recipe.requirements()}
        self.assertEqual(counts, {"minecraft:iron_ingot": 5, "minecraft:chest": 1})

    def test_result_formats_of_1_20_6_and_1_20_1(self):
        modern = parse_recipe("a", rf.shapeless("stick", [rf.item("bamboo")], 2, modern=True))
        legacy = parse_recipe("a", rf.shapeless("stick", [rf.item("bamboo")], 2, modern=False))
        self.assertEqual((modern.result, modern.result_count), (legacy.result, legacy.result_count))
        self.assertEqual(modern.result_count, 2)
        text = parse_recipe("a", rf.smelting(rf.item("raw_iron"), "iron_ingot", modern=False))
        self.assertEqual((text.result, text.cooking_time), ("minecraft:iron_ingot", 200))

    def test_smelting_cooking_time(self):
        self.assertEqual(parse_recipe("a", rf.smelting(rf.item("raw_iron"), "iron_ingot", 100)).cooking_time, 100)
        self.assertEqual(parse_recipe("a", rf.smelting(rf.item("raw_iron"), "iron_ingot")).cooking_time,
                         recipes.DEFAULT_COOKING_TIME)

    def test_alternatives_and_1_21_text_ingredients(self):
        recipe = parse_recipe("a", rf.shapeless("x", [[rf.item("a"), rf.tag("b")], "minecraft:c", "#minecraft:d"]))
        self.assertEqual(recipe.cells[0].items, ("minecraft:a",))
        self.assertEqual(recipe.cells[0].tags, ("minecraft:b",))
        self.assertEqual(recipe.cells[1].items, ("minecraft:c",))
        self.assertEqual(recipe.cells[2].tags, ("minecraft:d",))

    def test_unknown_namespace_defaults_to_minecraft_and_foreign_keys_are_ignored(self):
        recipe = parse_recipe("a", rf.shapeless("x", [{"item": "diamond", "data": 0}]))
        self.assertEqual(recipe.cells[0].items, ("minecraft:diamond",))

    def test_unsupported_documents_raise_with_a_reason(self):
        cases = {
            "type:minecraft:blasting": {"type": "minecraft:blasting", "ingredient": rf.item("a"),
                                        "result": "minecraft:b"},
            "type:minecraft:crafting_special_armordye": {"type": "minecraft:crafting_special_armordye"},
            "conditions": {**rf.shapeless("x", [rf.item("a")]), "conditions": [{"type": "forge:true"}]},
            "ingredient_type": rf.shapeless("x", [{"type": "forge:nbt", "item": "minecraft:a"}]),
            "grid_too_large": rf.shaped("x", ["####"], {"#": rf.item("a")}),
            "invalid": rf.shaped("x", ["#"], {}),
            "result_data": {**rf.shapeless("x", [rf.item("a")]),
                            "result": {"id": "minecraft:x", "components": {}}},
        }
        for reason, document in cases.items():
            with self.subTest(reason=reason), self.assertRaises(RecipeSkip) as raised:
                parse_recipe("a", document)
            self.assertEqual(raised.exception.reason, reason)
        for bad in (None, [], {"type": 3}):
            with self.assertRaises(RecipeSkip):
                parse_recipe("a", bad)


class BookTests(unittest.TestCase):
    def test_skips_are_counted_by_reason_and_never_guessed(self):
        book = RecipeBook()
        book.add_member("data/m/recipes/ok.json", json.dumps(rf.shapeless("x", [rf.item("a")])).encode())
        book.add_member("data/m/recipes/blast.json", json.dumps({"type": "minecraft:blasting"}).encode())
        book.add_member("data/m/recipes/blast2.json", json.dumps({"type": "minecraft:blasting"}).encode())
        book.add_member("data/m/recipes/bad.json", b"{not json")
        book.add_member("data/m/recipes/big.json", b" " * (recipes.MAX_DOCUMENT_BYTES + 1))
        book.add_member("data/m/tags/items/bad.json", b'{"values": 3}')
        book.add_member("data/m/other/file.json", b"{}")
        self.assertEqual(list(book.recipes), ["m:ok"])
        self.assertEqual(dict(book.skipped), {"type:minecraft:blasting": 2, "invalid": 1, "too_large": 1})
        self.assertEqual(dict(book.tags_skipped), {"invalid": 1})

    def test_first_recipe_of_an_id_wins(self):
        book = RecipeBook()
        name = "data/minecraft/recipes/x.json"
        book.add_member(name, json.dumps(rf.shapeless("a", [rf.item("c")])).encode())
        book.add_member(name, json.dumps(rf.shapeless("b", [rf.item("c")])).encode())
        self.assertEqual(book.recipes["minecraft:x"].result, "minecraft:a")
        self.assertEqual(book.skipped["duplicate_id"], 1)

    def test_nested_tags_resolve_and_cycles_terminate(self):
        book = book_of(rf.vanilla_files())
        self.assertEqual(book.resolve_tag("minecraft:logs"),
                         tuple(sorted(f"minecraft:{p}{w}_log" for w in ("oak", "birch", "spruce")
                                      for p in ("", "stripped_"))))
        book = RecipeBook()
        book.add_member("data/minecraft/tags/items/a.json", json.dumps(rf.tag_doc("#minecraft:b", "x:one")).encode())
        book.add_member("data/minecraft/tags/items/b.json", json.dumps(rf.tag_doc("#minecraft:a", "x:two")).encode())
        self.assertEqual(book.resolve_tag("minecraft:a"), ("x:one", "x:two"))
        self.assertEqual(book.resolve_tag("minecraft:missing"), ())
        self.assertIn("minecraft:missing", book.unresolved_tags)

    def test_tags_merge_across_sources_unless_replaced(self):
        book = RecipeBook()
        for name, doc in (("data/minecraft/tags/items/t.json", rf.tag_doc("a:one")),
                          ("data/minecraft/tags/items/t.json", rf.tag_doc({"id": "a:two", "required": False})),
                          ):
            book.add_member(name, json.dumps(doc).encode())
        self.assertEqual(book.resolve_tag("minecraft:t"), ("a:one", "a:two"))
        book.add_member("data/minecraft/tags/items/t.json", json.dumps(rf.tag_doc("a:three", replace="true")).encode())
        self.assertEqual(book.resolve_tag("minecraft:t"), ("a:three",))

    def test_lookup_by_result_and_by_smelting_input(self):
        book = book_of(rf.vanilla_files())
        self.assertEqual([r.id for r in book.recipes_for("minecraft:iron_ingot")],
                         ["minecraft:iron_ingot_from_iron_block"])
        self.assertEqual([r.id for r in book.smelting_for("minecraft:iron_ingot")],
                         ["minecraft:iron_ingot_from_smelting_raw_iron"])
        self.assertEqual([r.result for r in book.smelting_of("minecraft:raw_iron")], ["minecraft:iron_ingot"])
        self.assertEqual([r.result for r in book.smelting_of("minecraft:oak_log")], ["minecraft:charcoal"])
        self.assertEqual(book.smelting_of("minecraft:stick"), ())


class JarReadingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        recipe_files.clear_cache()
        self.addCleanup(recipe_files.clear_cache)

    def test_vanilla_1_20_6_jar(self):
        jar = rf.write_jar(self.root / "1.20.6.jar", rf.vanilla_files(modern=True))
        files = read_recipe_files(jar)
        self.assertEqual(files.problems, ())
        self.assertEqual(files.book.summary()["recipes"], {"shaped": 4, "shapeless": 4, "smelting": 2})
        self.assertEqual(files.status["jars"], 1)

    def test_vanilla_1_20_1_jar_gives_the_same_book(self):
        modern = read_recipe_files(rf.write_jar(self.root / "a.jar", rf.vanilla_files(modern=True))).book
        legacy = read_recipe_files(rf.write_jar(self.root / "b.jar", rf.vanilla_files(modern=False))).book
        self.assertEqual(modern.recipes, legacy.recipes)
        self.assertEqual(modern.tags, legacy.tags)

    def test_1_21_folder_names_are_read(self):
        jar = rf.write_jar(self.root / "c.jar", rf.vanilla_files(folder="recipe", tags="item"))
        book = read_recipe_files(jar).book
        self.assertEqual(len(book.recipes), 10)
        self.assertIn("minecraft:planks", book.tags)

    def test_mods_are_read_after_the_client_and_report_their_skips(self):
        client = rf.write_jar(self.root / "client.jar", rf.vanilla_files())
        mods = self.root / "game" / "mods"
        mods.mkdir(parents=True)
        rf.write_jar(mods / "b_mod.jar", {
            "data/b_mod/recipes/gear.json": rf.shapeless("gear", [rf.item("iron_ingot")]),
            "data/b_mod/recipes/cond.json": {**rf.shapeless("x", [rf.item("a")]), "conditions": []},
            "data/b_mod/recipes/press.json": {"type": "b_mod:press", "ingredient": rf.item("a")},
            "data/minecraft/tags/items/planks.json": rf.tag_doc("b_mod:plank", "minecraft:oak_planks")})
        (mods / "a_broken.jar").write_bytes(b"not a zip")
        (mods / "notes.txt").write_text("x")
        files = read_recipe_files(client, self.root / "game")
        self.assertEqual(files.status["jars"], 3)
        self.assertEqual([(p.code, p.field) for p in files.problems], [("unreadable", "recipes")])
        self.assertIn("a_broken.jar", files.problems[0].detail)
        self.assertNotIn(str(self.root), files.problems[0].detail)
        book = files.book
        self.assertIn("b_mod:gear", book.recipes)
        self.assertEqual(book.skipped["conditions"], 1)
        self.assertEqual(book.skipped["type:b_mod:press"], 1)
        self.assertIn("b_mod:plank", book.resolve_tag("minecraft:planks"))
        self.assertEqual(len(book.resolve_tag("minecraft:planks")), 4)

    def test_mods_dir_without_a_client_jar(self):
        mods = self.root / "mods"
        mods.mkdir()
        rf.write_jar(mods / "m.jar", {"data/m/recipes/r.json": rf.shapeless("x", [rf.item("a")])})
        self.assertEqual(list(read_recipe_files(None, self.root).book.recipes), ["m:r"])

    def test_oversized_declared_member_is_counted_not_read(self):
        jar = self.root / "big.jar"
        with zipfile.ZipFile(jar, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("data/minecraft/recipes/huge.json", b" " * (recipes.MAX_DOCUMENT_BYTES + 5))
        self.assertEqual(dict(read_recipe_files(jar).book.skipped), {"too_large": 1})

    def test_total_byte_bound_stops_reading_and_is_reported(self):
        jar = rf.write_jar(self.root / "a.jar", rf.vanilla_files())
        with unittest.mock.patch.object(recipe_files, "MAX_RECIPE_BYTES", 100):
            files = read_recipe_files(jar)
        self.assertEqual([p.code for p in files.problems], ["masked"])

    def test_missing_and_unreadable_files_never_raise(self):
        self.assertEqual(read_recipe_files(self.root / "absent.jar").book.recipes, {})

    def test_cached_reads_once_and_rereads_when_a_jar_changes(self):
        jar = rf.write_jar(self.root / "client.jar", rf.vanilla_files())
        first = recipe_files.cached(None, client_jar=jar)
        self.assertIs(recipe_files.cached(None, client_jar=jar), first)
        rf.write_jar(jar, {"data/minecraft/recipes/only.json": rf.shapeless("x", [rf.item("a")])})
        second = recipe_files.cached(None, client_jar=jar)
        self.assertIsNot(second, first)
        self.assertEqual(list(second.book.recipes), ["minecraft:only"])

    def test_the_jars_are_never_written(self):
        jar = rf.write_jar(self.root / "client.jar", rf.vanilla_files())
        before = (jar.read_bytes(), jar.stat().st_mtime_ns)
        read_recipe_files(jar)
        self.assertEqual((jar.read_bytes(), jar.stat().st_mtime_ns), before)


if __name__ == "__main__":
    unittest.main()
