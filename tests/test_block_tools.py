"""Lot A (agir sur le monde) : outil adapté à un bloc d'après les tags, sur des documents de tags fictifs."""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.block_tools import (
    TIERS,
    BlockTags,
    TagCollector,
    classify_tag_member,
    drops_with,
    empty_hand_drops,
    parse_tags,
    rank_tools,
    tool_for_block,
    tool_kind,
    tool_tier,
    unbreakable,
)


def doc(*values, replace=None):
    document = {"values": list(values)}
    if replace is not None:
        document["replace"] = replace
    return json.dumps(document).encode()


def vanilla(folder="blocks", items="items", incorrect=True):
    """Tags 1.20.6 réduits : pierre, minerais de fer et de diamant, terre, bûche."""
    files = {
        f"data/minecraft/tags/{folder}/mineable/pickaxe.json": doc(
            "minecraft:stone", "minecraft:iron_ore", "minecraft:diamond_ore", "#minecraft:deepslate_ores"),
        f"data/minecraft/tags/{folder}/deepslate_ores.json": doc("minecraft:deepslate_iron_ore"),
        f"data/minecraft/tags/{folder}/mineable/shovel.json": doc("minecraft:dirt"),
        f"data/minecraft/tags/{folder}/mineable/axe.json": doc("minecraft:oak_log"),
        f"data/minecraft/tags/{folder}/needs_stone_tool.json": doc("minecraft:iron_ore", "#minecraft:deepslate_ores"),
        f"data/minecraft/tags/{folder}/needs_diamond_tool.json": doc("minecraft:diamond_ore"),
        f"data/minecraft/tags/{folder}/wool.json": doc("minecraft:white_wool"),
        f"data/minecraft/tags/{items}/pickaxes.json": doc(*(f"minecraft:{t}_pickaxe" for t in
                                                            ("wooden", "stone", "golden", "iron", "diamond",
                                                             "netherite"))),
        f"data/minecraft/tags/{items}/swords.json": doc("minecraft:iron_sword"),
    }
    if incorrect:
        files.update({
            f"data/minecraft/tags/{folder}/incorrect_for_wooden_tool.json": doc(
                "#minecraft:needs_diamond_tool", "#minecraft:needs_iron_tool", "#minecraft:needs_stone_tool"),
            f"data/minecraft/tags/{folder}/incorrect_for_gold_tool.json": doc(
                "#minecraft:needs_diamond_tool", "#minecraft:needs_iron_tool", "#minecraft:needs_stone_tool"),
            f"data/minecraft/tags/{folder}/incorrect_for_stone_tool.json": doc(
                "#minecraft:needs_diamond_tool", "#minecraft:needs_iron_tool"),
            f"data/minecraft/tags/{folder}/incorrect_for_iron_tool.json": doc("#minecraft:needs_diamond_tool"),
            f"data/minecraft/tags/{folder}/incorrect_for_diamond_tool.json": doc(),
            f"data/minecraft/tags/{folder}/incorrect_for_netherite_tool.json": doc(),
            f"data/minecraft/tags/{folder}/needs_iron_tool.json": doc("minecraft:diamond_ore_placeholder"),
        })
    return files


class ParseTests(unittest.TestCase):
    def test_nested_references_are_resolved(self):
        tags = parse_tags(vanilla())
        self.assertIn("minecraft:deepslate_iron_ore", tags.blocks["minecraft:mineable/pickaxe"])
        self.assertEqual(tags.blocks["minecraft:incorrect_for_iron_tool"], frozenset({"minecraft:diamond_ore"}))

    def test_both_folder_forms_are_equivalent(self):
        old = parse_tags(vanilla("blocks", "items"))
        new = parse_tags(vanilla("block", "item"))
        self.assertEqual(old.blocks, new.blocks)
        self.assertEqual(old.items, new.items)

    def test_cycles_do_not_loop(self):
        tags = parse_tags({
            "data/a/tags/blocks/x.json": doc("a:one", "#a:y"),
            "data/a/tags/blocks/y.json": doc("a:two", "#a:x", "#a:y"),
        })
        self.assertEqual(tags.blocks["a:x"], frozenset({"a:one", "a:two"}))
        self.assertEqual(tags.blocks["a:y"], frozenset({"a:one", "a:two"}))

    def test_depth_is_bounded(self):
        files = {f"data/a/tags/blocks/t{i}.json": doc(f"a:b{i}", f"#a:t{i + 1}") for i in range(100)}
        tags = parse_tags(files)  # ne lève pas ; la profondeur est bornée
        self.assertIn("a:b0", tags.blocks["a:t0"])
        self.assertLess(len(tags.blocks["a:t0"]), 100)

    def test_optional_entries_and_missing_references(self):
        tags = parse_tags({
            "data/a/tags/blocks/x.json": json.dumps({"values": [
                {"id": "a:one", "required": False}, {"id": "#b:missing", "required": False}, "#b:other",
                {"nothing": 1}, 3, "Bad Id"]}).encode()})
        self.assertEqual(tags.blocks["a:x"], frozenset({"a:one"}))

    def test_replace_inside_one_collector_and_text_flag(self):
        collector = TagCollector()
        collector.add_member("data/a/tags/blocks/x.json", doc("a:one"))
        collector.add_member("data/b/tags/blocks/x.json", doc("b:one"))
        collector.add_member("data/a/tags/blocks/x.json", doc("a:two"))
        self.assertEqual(collector.build().blocks["a:x"], frozenset({"a:one", "a:two"}))
        collector.add_member("data/a/tags/blocks/x.json", doc("a:three", replace="true"))
        self.assertEqual(collector.build().blocks["a:x"], frozenset({"a:three"}))

    def test_invalid_conditional_and_foreign_documents(self):
        collector = TagCollector()
        self.assertFalse(collector.add_member("data/a/tags/blocks/x.json", b"{"))
        self.assertFalse(collector.add_member("data/a/tags/blocks/y.json", b'{"values": 3}'))
        self.assertFalse(collector.add_member(
            "data/a/tags/blocks/z.json", b'{"values": ["a:b"], "forge:conditions": []}'))
        self.assertFalse(collector.add_member("data/a/tags/blocks/w.json", b"\xff\xfe"))
        self.assertFalse(collector.add_member("data/a/recipes/r.json", doc("a:b")))
        self.assertFalse(collector.add_member("data/a/tags/blocks/../x.json", doc("a:b")))
        self.assertEqual(collector.skipped, {"invalid": 3, "conditions": 1})

    def test_classify(self):
        self.assertEqual(classify_tag_member("data/m/tags/item/a/b.json"), ("item", "m:a/b"))
        self.assertIsNone(classify_tag_member("data/m/tags/fluids/a.json"))


class RequirementTests(unittest.TestCase):
    def setUp(self):
        self.tags = parse_tags(vanilla())

    def test_stone_is_mineable_without_tier_and_unknown_requirement(self):
        req = tool_for_block("minecraft:stone", self.tags)
        self.assertEqual((req.known, req.tool_kinds, req.min_tier, req.requires_tool),
                         (True, ("pickaxe",), None, None))

    def test_tiers_from_needs_and_incorrect_for(self):
        iron = tool_for_block("minecraft:iron_ore", self.tags)
        self.assertEqual((iron.min_tier, iron.requires_tool), ("stone", True))
        self.assertIn("#minecraft:needs_stone_tool", iron.evidence)
        diamond = tool_for_block("minecraft:diamond_ore", self.tags)
        self.assertEqual(diamond.min_tier, "diamond")  # needs_diamond_tool ; incorrect_for_iron concorde
        deep = tool_for_block("minecraft:deepslate_iron_ore", self.tags)
        self.assertEqual(deep.min_tier, "stone")

    def test_needs_only_before_1_20_5(self):
        tags = parse_tags(vanilla(incorrect=False))
        self.assertEqual(tool_for_block("minecraft:iron_ore", tags).min_tier, "stone")
        self.assertEqual(tool_for_block("minecraft:diamond_ore", tags).min_tier, "diamond")

    def test_conflict_takes_the_stricter_and_is_noted(self):
        files = {
            "data/minecraft/tags/blocks/mineable/pickaxe.json": doc("minecraft:x"),
            "data/minecraft/tags/blocks/needs_stone_tool.json": doc("minecraft:x"),
            "data/minecraft/tags/blocks/incorrect_for_wooden_tool.json": doc("minecraft:x"),
            "data/minecraft/tags/blocks/incorrect_for_stone_tool.json": doc("minecraft:x"),
            "data/minecraft/tags/blocks/incorrect_for_iron_tool.json": doc(),
        }
        req = tool_for_block("minecraft:x", parse_tags(files))
        self.assertEqual(req.min_tier, "iron")
        self.assertTrue(any(e.startswith("tier_conflict") for e in req.evidence))

    def test_gold_tag_is_wooden(self):
        files = {"data/minecraft/tags/blocks/incorrect_for_gold_tool.json": doc("minecraft:x"),
                 "data/minecraft/tags/blocks/incorrect_for_stone_tool.json": doc(),
                 "data/minecraft/tags/blocks/mineable/pickaxe.json": doc("minecraft:x")}
        self.assertEqual(tool_for_block("minecraft:x", parse_tags(files)).min_tier, "stone")

    def test_known_block_without_tool_tag_does_not_require_one(self):
        req = tool_for_block("minecraft:white_wool", self.tags)
        self.assertEqual((req.known, req.tool_kinds, req.requires_tool), (True, (), False))

    def test_unknown_block(self):
        req = tool_for_block("minecraft:mystery", self.tags)
        self.assertEqual((req.known, req.tool_kinds, req.min_tier, req.requires_tool), (False, (), None, None))

    def test_mod_family_is_kept_as_is(self):
        tags = parse_tags({"data/m/tags/blocks/mineable/hammer.json": doc("m:rock"),
                           "data/minecraft/tags/blocks/mineable/pickaxe.json": doc("m:rock")})
        self.assertEqual(tool_for_block("m:rock", tags).tool_kinds, ("hammer", "pickaxe"))

    def test_sword_is_not_invented(self):
        self.assertNotIn("sword", tool_for_block("minecraft:oak_log", self.tags).tool_kinds)


class ItemTests(unittest.TestCase):
    def setUp(self):
        self.tags = parse_tags(vanilla())

    def test_kind_and_tier_of_vanilla_tools(self):
        self.assertEqual(tool_kind("minecraft:iron_pickaxe", self.tags), "pickaxe")
        self.assertEqual(tool_tier("minecraft:iron_pickaxe", self.tags), "iron")
        self.assertEqual(tool_tier("minecraft:golden_pickaxe", self.tags), "wooden")
        self.assertEqual(tool_kind("minecraft:iron_sword", self.tags), "sword")

    def test_kind_by_id_when_no_item_tags(self):
        empty = BlockTags({}, {})
        self.assertEqual(tool_kind("minecraft:diamond_axe", empty), "axe")
        self.assertEqual(tool_kind("minecraft:emerald_hoe", empty), None)  # palier hors liste
        self.assertEqual(tool_tier("minecraft:emerald_hoe", empty), None)
        self.assertEqual(tool_kind("minecraft:stone", empty), None)

    def test_mod_tool_is_known_by_tag_only_and_tier_unknown(self):
        tags = parse_tags({"data/m/tags/items/pickaxes.json": doc("m:ruby_pickaxe"),
                           "data/forge/tags/items/tools/axes.json": doc("m:ruby_axe")})
        self.assertEqual(tool_kind("m:ruby_pickaxe", tags), "pickaxe")
        self.assertEqual(tool_kind("m:ruby_axe", tags), "axe")
        self.assertIsNone(tool_tier("m:ruby_pickaxe", tags))
        self.assertIsNone(tool_kind("m:ruby_shovel", tags))
        self.assertIsNone(tool_kind("m:iron_pickaxe", BlockTags({}, {})))  # pas de déduction hors minecraft
        self.assertIsNone(tool_kind(None, tags))


class DropsTests(unittest.TestCase):
    def setUp(self):
        self.tags = parse_tags(vanilla())
        self.stone = tool_for_block("minecraft:stone", self.tags)
        self.iron = tool_for_block("minecraft:iron_ore", self.tags)
        self.dirt = tool_for_block("minecraft:dirt", self.tags)
        self.wool = tool_for_block("minecraft:white_wool", self.tags)

    def test_hand_and_non_tools(self):
        self.assertIs(drops_with(self.iron, None, self.tags), False)
        self.assertIs(drops_with(self.iron, "minecraft:stick", self.tags), False)
        self.assertIsNone(drops_with(self.stone, None, self.tags))
        self.assertIsNone(drops_with(self.dirt, None, self.tags))
        self.assertIs(drops_with(self.wool, None, self.tags), True)

    def test_right_family_tiers(self):
        self.assertIs(drops_with(self.iron, "minecraft:stone_pickaxe", self.tags), True)
        self.assertIs(drops_with(self.iron, "minecraft:wooden_pickaxe", self.tags), False)
        self.assertIs(drops_with(self.iron, "minecraft:golden_pickaxe", self.tags), False)
        self.assertIs(drops_with(self.iron, "minecraft:netherite_pickaxe", self.tags), True)

    def test_unknown_tier_with_min_tier(self):
        tags = parse_tags({**vanilla(), "data/m/tags/items/pickaxes.json": doc("m:ruby_pickaxe")})
        self.assertIsNone(drops_with(self.iron, "m:ruby_pickaxe", tags))

    def test_right_family_without_min_tier_suffices(self):
        self.assertIs(drops_with(self.stone, "minecraft:wooden_pickaxe", self.tags), True)

    def test_wrong_family_acts_like_empty_hand(self):
        self.assertIs(drops_with(self.iron, "minecraft:iron_axe", self.tags), False)
        self.assertIsNone(drops_with(self.stone, "minecraft:iron_axe", self.tags))


class RankTests(unittest.TestCase):
    def test_ranking(self):
        tags = parse_tags({**vanilla(), "data/m/tags/items/pickaxes.json": doc("m:ruby_pickaxe")})
        req = tool_for_block("minecraft:iron_ore", tags)
        items = ["minecraft:wooden_pickaxe", "minecraft:stone_pickaxe", "m:ruby_pickaxe", "minecraft:iron_axe",
                 "minecraft:diamond_pickaxe", "minecraft:iron_pickaxe", "minecraft:stone_pickaxe", "minecraft:dirt"]
        self.assertEqual(rank_tools(req, items, tags),
                         ("minecraft:diamond_pickaxe", "minecraft:iron_pickaxe", "minecraft:stone_pickaxe",
                          "m:ruby_pickaxe"))

    def test_stable_order_for_equal_tiers(self):
        tags = parse_tags(vanilla())
        req = tool_for_block("minecraft:stone", tags)
        self.assertEqual(rank_tools(req, ["minecraft:wooden_pickaxe", "minecraft:golden_pickaxe"], tags),
                         ("minecraft:wooden_pickaxe", "minecraft:golden_pickaxe"))

    def test_no_family_gives_empty(self):
        tags = parse_tags(vanilla())
        self.assertEqual(rank_tools(tool_for_block("minecraft:white_wool", tags), ["minecraft:iron_pickaxe"], tags), ())
        self.assertEqual(rank_tools(tool_for_block("minecraft:nope", tags), ["minecraft:iron_pickaxe"], tags), ())

    def test_tiers_order(self):
        self.assertEqual(TIERS[0], "wooden")
        self.assertEqual(TIERS[-1], "netherite")


class EmptyHandTests(unittest.TestCase):
    """QB3 : main vide seulement sans perte (le bloc donne son objet à main nue) et jamais pour un bloc incassable."""

    def tags(self, *, immune=True):
        blocks = {"minecraft:mineable/shovel": frozenset({"minecraft:dirt"}),
                  "minecraft:impermeable": frozenset({"minecraft:glass", "minecraft:bedrock"})}
        if immune:
            blocks["minecraft:wither_immune"] = frozenset({"minecraft:bedrock", "minecraft:barrier"})
        return BlockTags(blocks=blocks, items={})

    def test_bedrock_needs_no_tool_but_is_never_breakable(self):
        tags = self.tags()
        bedrock = tool_for_block("minecraft:bedrock", tags)
        self.assertIs(bedrock.requires_tool, False)
        self.assertIs(drops_with(bedrock, None, tags), True)  # le piège : « donne son objet » sans outil
        self.assertIs(unbreakable("minecraft:bedrock", tags), True)
        self.assertFalse(empty_hand_drops(bedrock, tags))

    def test_a_block_that_drops_by_hand_and_is_breakable(self):
        tags = self.tags()
        glass = tool_for_block("minecraft:glass", tags)
        self.assertIs(unbreakable("minecraft:glass", tags), False)
        self.assertTrue(empty_hand_drops(glass, tags))

    def test_unknown_data_is_never_guessed(self):
        tags = self.tags()
        self.assertFalse(empty_hand_drops(tool_for_block("minecraft:dirt", tags), tags))  # requires_tool inconnu
        self.assertFalse(empty_hand_drops(tool_for_block("minecraft:nothing", tags), tags))
        no_tag = self.tags(immune=False)
        self.assertIsNone(unbreakable("minecraft:glass", no_tag))
        self.assertFalse(empty_hand_drops(tool_for_block("minecraft:glass", no_tag), no_tag))


if __name__ == "__main__":
    unittest.main()
