import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from minecraftia import stack_sizes
from minecraftia.stack_sizes import QUALIFIED, StackKnowledge, confirms_table, stack_limit, table_value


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


PLANKS, MODDED, IRON, ODD = "minecraft:oak_planks", "mymod:gear", "minecraft:iron_ingot", "minecraft:hopper"
V = "1.20.6"


class TestLearnedStackSizes(unittest.TestCase):
    """Tailles de pile apprises par l'observation du jeu (décision du 2026-12-17)."""

    def test_a_cell_read_with_n_items_proves_a_lower_bound(self):
        stacks = StackKnowledge()
        self.assertEqual((stacks.lower(PLANKS, V), stacks.limit(PLANKS, V), stacks.assumed(PLANKS, V)), (0, None, 1))
        stacks.observe(V, [(PLANKS, 12), None, False, (PLANKS, 40), (None, 7), (MODDED, 3)])
        self.assertEqual((stacks.lower(PLANKS, V), stacks.lower(MODDED, V)), (40, 3))
        self.assertIsNone(stacks.limit(PLANKS, V))  # une borne basse n'est jamais un maximum
        self.assertEqual((stacks.assumed(PLANKS, V), stacks.assumed(MODDED, V)), (40, 3))
        stacks.observe(V, [(PLANKS, 5)])
        self.assertEqual(stacks.lower(PLANKS, V), 40)  # la borne ne baisse pas

    def test_knowledge_is_per_version_and_per_object(self):
        stacks = StackKnowledge()
        stacks.observe(V, [(PLANKS, 40)])
        self.assertEqual((stacks.lower(PLANKS, "1.20.1"), stacks.lower(IRON, V)), (0, 0))
        self.assertEqual(StackKnowledge().lower(PLANKS, V), 0)  # une nouvelle session repart de zéro

    def test_the_qualified_value_is_a_shortcut_and_a_proof_wins_over_it(self):
        stacks = StackKnowledge()
        self.assertEqual((stacks.limit(IRON, V), stacks.assumed(IRON, V)), (64, 64))
        self.assertIsNone(stacks.limit(ODD, V))  # dans la table, pas qualifié

    def test_an_overflow_next_to_a_full_pile_proves_the_maximum(self):
        stacks = StackKnowledge()
        before = [(PLANKS, 3), None, None, (IRON, 1)]
        after = [(PLANKS, 16), (PLANKS, 7), None, (IRON, 1)]  # 20 planches ajoutées : 16 pleine, 7 dans une autre case
        self.assertEqual(stacks.observe_change(V, before, after), {PLANKS: 16})
        self.assertEqual((stacks.proven(PLANKS, V), stacks.limit(PLANKS, V), stacks.assumed(PLANKS, V)), (16, 16, 16))

    def test_two_new_cells_prove_the_maximum_from_the_full_one(self):
        stacks = StackKnowledge()
        self.assertEqual(stacks.observe_change(V, [None] * 3, [(MODDED, 99), (MODDED, 20), None]), {MODDED: 99})
        self.assertEqual(stacks.limit(MODDED, V), 99)

    def test_a_cell_vacated_by_a_consumed_ingredient_may_receive_the_product(self):
        stacks = StackKnowledge()
        before, after = [(PLANKS, 4), ("minecraft:oak_log", 1), None], [(PLANKS, 4), (PLANKS, 2), None]
        self.assertEqual(stacks.observe_change(V, before, after), {})  # case d'un autre objet : pas vacated
        self.assertEqual(stacks.observe_change(V, before, after, vacated={"minecraft:oak_log"}), {PLANKS: 4})

    def test_no_maximum_without_proof(self):
        cases = {
            "one cell only": ([None, None], [(PLANKS, 40), None]),
            "no new cell": ([(PLANKS, 3), None], [(PLANKS, 40), None]),
            "unread cell": ([None, False], [(PLANKS, 9), (PLANKS, 9)]),
            "unread after": ([None, None], [(PLANKS, 9), False]),
            "an existing pile that did not grow": ([(PLANKS, 5), None, None], [(PLANKS, 5), (PLANKS, 9), (PLANKS, 9)]),
            "two partial piles": ([None, None, None], [(PLANKS, 9), (PLANKS, 5), (PLANKS, 5)]),
            "the short pile is the old one": ([(PLANKS, 3), None, None], [(PLANKS, 9), (PLANKS, 20), None]),
            "a pile decreased": ([(PLANKS, 30), None], [(PLANKS, 10), (PLANKS, 10)]),
            "other object took the cell": ([(IRON, 1), None], [(PLANKS, 9), (PLANKS, 9)]),
            "unidentified cell": ([None, None], [(None, 9), (PLANKS, 9)]),
        }
        for name, (before, after) in cases.items():
            with self.subTest(name):
                stacks = StackKnowledge()
                self.assertEqual(stacks.observe_change(V, before, after), {})
                self.assertIsNone(stacks.proven(PLANKS, V))

    def test_a_lower_bound_alone_never_becomes_a_maximum(self):
        stacks = StackKnowledge()
        for _ in range(3):
            stacks.observe(V, [(PLANKS, 40)])
            stacks.observe_change(V, [None, None], [(PLANKS, 40), None])
        self.assertIsNone(stacks.proven(PLANKS, V))

    def test_a_cell_above_the_proven_maximum_forgets_it(self):
        stacks = StackKnowledge()
        stacks.observe_change(V, [None] * 3, [(MODDED, 16), (MODDED, 4), None])
        self.assertEqual(stacks.limit(MODDED, V), 16)
        stacks.observe(V, [(MODDED, 17)])
        self.assertIsNone(stacks.proven(MODDED, V))
        self.assertIsNone(stacks.limit(MODDED, V))  # prudence : la borne basse décide
        self.assertEqual(stacks.assumed(MODDED, V), 17)

    def test_a_cell_above_the_qualified_value_drops_the_shortcut(self):
        stacks = StackKnowledge()
        stacks.observe(V, [(IRON, 100)])
        self.assertIsNone(stacks.limit(IRON, V))
        self.assertEqual(stacks.assumed(IRON, V), 100)
        self.assertEqual(stack_limit(IRON, V), 64)  # la table elle-même ne bouge pas

    def test_a_proof_contradicting_a_known_value_is_not_recorded(self):
        stacks = StackKnowledge()
        self.assertEqual(stacks.observe_change(V, [None] * 3, [(IRON, 32), (IRON, 5), None]), {})  # qualifié 64
        self.assertIsNone(stacks.proven(IRON, V))
        self.assertIsNone(stacks.limit(IRON, V))
        stacks = StackKnowledge()
        stacks.observe(V, [(MODDED, 50)])  # borne basse 50 puis débordement à 16 : contradiction
        self.assertEqual(stacks.observe_change(V, [None] * 3, [(MODDED, 16), (MODDED, 4), None]), {})
        self.assertIsNone(stacks.proven(MODDED, V))


if __name__ == "__main__":
    unittest.main()
