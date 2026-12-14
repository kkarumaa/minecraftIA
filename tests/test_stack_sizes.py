import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from minecraftia import stack_sizes
from minecraftia.stack_sizes import QUALIFIED, confirms_table, stack_limit, table_value


class TestStackSizes(unittest.TestCase):
    def test_an_uncovered_item_or_version_is_none(self):
        self.assertIsNone(table_value("minecraft:no_such_item", "1.20.6"))
        self.assertIsNone(stack_limit("minecraft:no_such_item", "1.20.6"))
        self.assertIsNone(table_value("minecraft:iron_ingot", "1.19.4"))
        for bad in (None, 1, "", "1.20"):
            self.assertIsNone(table_value("minecraft:iron_ingot", bad))
        for bad in (None, 1, ""):
            self.assertIsNone(table_value(bad, "1.20.6"))

    def test_only_qualified_values_are_used_and_they_agree_with_the_table(self):
        for item, size in QUALIFIED["1.20.6"].items():
            self.assertEqual(table_value(item, "1.20.6"), size)
        self.assertEqual(table_value("minecraft:gold_ingot", "1.20.6"), 64)
        self.assertNotIn("minecraft:gold_ingot", QUALIFIED["1.20.6"])
        self.assertIsNone(stack_limit("minecraft:gold_ingot", "1.20.6"))  # dans la table, pas qualifié

    def test_a_qualified_value_is_returned_only_when_it_matches_the_table(self):
        with unittest.mock.patch.dict(QUALIFIED["1.20.6"], {"minecraft:iron_ingot": 64, "minecraft:egg": 64}):
            self.assertEqual(stack_limit("minecraft:iron_ingot", "1.20.6"), 64)
            self.assertIsNone(stack_limit("minecraft:egg", "1.20.6"))  # qualifié autrement que la table : écarté
            self.assertIsNone(stack_limit("minecraft:iron_ingot", "1.19.4"))
            self.assertIsNone(stack_limit("minecraft:gold_ingot", "1.20.6"))

    def test_the_table_values_and_lists_are_consistent(self):
        table = stack_sizes._TABLES["1.20.6"]
        self.assertEqual(set(table.values()), {1, 16, 64})
        sets = (stack_sizes._STACK_1, stack_sizes._STACK_16, stack_sizes._STACK_64)
        self.assertEqual(sum(map(len, sets)), len(table))  # aucun identifiant dans deux listes
        self.assertTrue(all(item.startswith("minecraft:") for item in table))
        self.assertTrue(set(QUALIFIED["1.20.6"]) <= set(table))

    def test_the_1_20_1_table_drops_later_items_and_is_not_used_before_qualification(self):
        older, newer = stack_sizes._TABLES["1.20.1"], stack_sizes._TABLES["1.20.6"]
        self.assertNotIn("minecraft:wolf_armor", older)  # ajouté en 1.20.5
        self.assertEqual(set(newer) - set(older), {"minecraft:wolf_armor"})
        self.assertTrue(all(newer[item] == size for item, size in older.items()))
        self.assertEqual(table_value("minecraft:ender_pearl", "1.20.1"), 16)
        self.assertIsNone(stack_limit("minecraft:gold_ingot", "1.20.1"))  # dans la table, pas qualifié
        self.assertEqual(stack_limit("minecraft:iron_ingot", "1.20.1"), 64)  # qualifié en jeu (10.58)
        for item, size in QUALIFIED["1.20.1"].items():
            self.assertEqual(table_value(item, "1.20.1"), size)
        self.assertIsNone(stack_limit("mekanism:ingot_osmium", "1.20.1"))  # objet de mod : jamais couvert
        with unittest.mock.patch.dict(QUALIFIED["1.20.1"], {"minecraft:wolf_armor": 1}):
            self.assertIsNone(stack_limit("minecraft:wolf_armor", "1.20.1"))  # absent de la table 1.20.1

    def test_doubtful_or_later_items_are_not_covered(self):
        # written_book : relectures en désaccord (1 ou 16) ; music_disc_relic : ajouté après 1.20.6.
        for item in ("minecraft:written_book", "minecraft:music_disc_relic"):
            self.assertIsNone(stack_sizes.table_value(item, "1.20.6"))

    def test_known_reference_values(self):
        expected = {"minecraft:diamond_pickaxe": 1, "minecraft:netherite_boots": 1, "minecraft:water_bucket": 1,
                    "minecraft:bucket": 16, "minecraft:ender_pearl": 16, "minecraft:oak_sign": 16,
                    "minecraft:red_banner": 16, "minecraft:potion": 1, "minecraft:white_bed": 1,
                    "minecraft:shulker_box": 1, "minecraft:book": 64, "minecraft:feather": 64,
                    "minecraft:writable_book": 1, "minecraft:cobblestone": 64}
        for item, value in expected.items():
            self.assertEqual(table_value(item, "1.20.6"), value, item)

    def test_confirms_table(self):
        self.assertTrue(confirms_table("minecraft:egg", "1.20.6", 16))
        self.assertFalse(confirms_table("minecraft:egg", "1.20.6", 64))
        self.assertFalse(confirms_table("minecraft:egg", "1.20.6", "16"))
        self.assertFalse(confirms_table("minecraft:unknown", "1.20.6", 64))


if __name__ == "__main__":
    unittest.main()
