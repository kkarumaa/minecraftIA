"""Lot A du chantier « Casser, outils et récolte » (docs/monde-casser.md) : blocs de début de partie (terre, herbe,
sable, gravier, pierre, minerais de charbon et de fer, feuilles, bûches), **en simulation**.

Les tags sont **fictifs** mais suivent la structure des données 1.20.6 (dossiers ``tags/blocks`` et ``tags/items``,
``mineable/<famille>``, ``needs_<palier>_tool``, ``incorrect_for_<palier>_tool`` qui référencent les ``needs_*``) ; ils
sont construits ici, aucun jar n'est lu. Les objets obtenus (pavé, fer brut, silex, « rien » pour les feuilles) ne
viennent que d'**observations simulées** : le code n'en contient aucun (décision QB3b)."""

import json
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import test_block_break_engine as bb
import test_hold_item as hold
from minecraftia.block_tools import drops_with, parse_tags, rank_tools, tool_for_block
from minecraftia.break_timing import NOTHING_CONFIRMATIONS, break_key
from minecraftia.collect_drops import request_from_break
from minecraftia.state import Uncertain

DIRT, GRASS, SAND, GRAVEL = "minecraft:dirt", "minecraft:grass_block", "minecraft:sand", "minecraft:gravel"
STONE, COAL_ORE, IRON_ORE = "minecraft:stone", "minecraft:coal_ore", "minecraft:iron_ore"
LEAVES, LOG = "minecraft:oak_leaves", "minecraft:oak_log"
WOOD_PICK, STONE_PICK, IRON_PICK = "minecraft:wooden_pickaxe", "minecraft:stone_pickaxe", "minecraft:iron_pickaxe"
WOOD_SHOVEL, WOOD_AXE, WOOD_HOE = "minecraft:wooden_shovel", "minecraft:wooden_axe", "minecraft:wooden_hoe"
TORCH = "minecraft:torch"


def _documents():
    """Documents de tags au format des jars 1.20.6 (``data/minecraft/tags/blocks|items/<chemin>.json``)."""
    blocks = {
        "mineable/shovel": [DIRT, GRASS, SAND, GRAVEL],
        "mineable/pickaxe": [STONE, COAL_ORE, IRON_ORE, "minecraft:diamond_ore", "minecraft:obsidian"],
        "mineable/axe": ["#minecraft:logs"],
        "mineable/hoe": ["#minecraft:leaves"],
        "logs": ["#minecraft:oak_logs"],
        "oak_logs": [LOG],
        "leaves": [LEAVES],
        "needs_stone_tool": [IRON_ORE],
        "needs_iron_tool": ["minecraft:diamond_ore"],
        "needs_diamond_tool": ["minecraft:obsidian"],
        "incorrect_for_wooden_tool": ["#minecraft:needs_diamond_tool", "#minecraft:needs_iron_tool",
                                      "#minecraft:needs_stone_tool"],
        "incorrect_for_gold_tool": ["#minecraft:needs_diamond_tool", "#minecraft:needs_iron_tool",
                                    "#minecraft:needs_stone_tool"],
        "incorrect_for_stone_tool": ["#minecraft:needs_diamond_tool", "#minecraft:needs_iron_tool"],
        "incorrect_for_iron_tool": ["#minecraft:needs_diamond_tool"],
        "incorrect_for_diamond_tool": [],
        "incorrect_for_netherite_tool": [],
        "wither_immune": ["minecraft:bedrock"],
    }
    items = {
        "pickaxes": [WOOD_PICK, STONE_PICK, IRON_PICK],
        "shovels": [WOOD_SHOVEL],
        "axes": [WOOD_AXE],
        "hoes": [WOOD_HOE],
    }
    files = {}
    for kind, table in (("blocks", blocks), ("items", items)):
        for path, values in table.items():
            files[f"data/minecraft/tags/{kind}/{path}.json"] = json.dumps({"values": values}).encode()
    return files


TAGS = parse_tags(_documents(), ("client-1.20.6-fictif.jar",))
ALL = ["#minecraft:mineable/shovel", "#minecraft:mineable/pickaxe", "#minecraft:mineable/axe",
       "#minecraft:mineable/hoe"]


class TestToolChoice(unittest.TestCase):
    def test_families_and_tiers_come_from_the_tags(self):
        cases = {DIRT: ("shovel",), GRASS: ("shovel",), SAND: ("shovel",), GRAVEL: ("shovel",),
                 STONE: ("pickaxe",), COAL_ORE: ("pickaxe",), IRON_ORE: ("pickaxe",), LOG: ("axe",),
                 LEAVES: ("hoe",)}
        for block, kinds in cases.items():
            with self.subTest(block=block):
                requirement = tool_for_block(block, TAGS)
                self.assertTrue(requirement.known)
                self.assertEqual(requirement.tool_kinds, kinds)
        self.assertEqual(tool_for_block(IRON_ORE, TAGS).min_tier, "stone")
        self.assertIs(tool_for_block(IRON_ORE, TAGS).requires_tool, True)
        for block in (DIRT, STONE, COAL_ORE, LOG, LEAVES):  # sans palier : les données ne disent rien de la main nue
            self.assertIsNone(tool_for_block(block, TAGS).requires_tool, block)

    def test_drops_with(self):
        iron, stone, coal = (tool_for_block(b, TAGS) for b in (IRON_ORE, STONE, COAL_ORE))
        self.assertIs(drops_with(iron, WOOD_PICK, TAGS), False)
        self.assertIs(drops_with(iron, STONE_PICK, TAGS), True)
        self.assertIs(drops_with(iron, None, TAGS), False)
        self.assertIs(drops_with(stone, WOOD_PICK, TAGS), True)
        self.assertIsNone(drops_with(stone, None, TAGS))
        self.assertIs(drops_with(coal, WOOD_PICK, TAGS), True)
        self.assertIsNone(drops_with(tool_for_block(DIRT, TAGS), None, TAGS))
        self.assertIs(drops_with(tool_for_block(DIRT, TAGS), WOOD_SHOVEL, TAGS), True)
        self.assertIsNone(drops_with(tool_for_block(LEAVES, TAGS), None, TAGS))

    def test_rank_tools(self):
        carried = [WOOD_PICK, WOOD_SHOVEL, STONE_PICK, TORCH, IRON_PICK, WOOD_AXE]
        self.assertEqual(rank_tools(tool_for_block(IRON_ORE, TAGS), carried, TAGS), (IRON_PICK, STONE_PICK))
        self.assertEqual(rank_tools(tool_for_block(STONE, TAGS), carried, TAGS), (IRON_PICK, STONE_PICK, WOOD_PICK))
        self.assertEqual(rank_tools(tool_for_block(GRAVEL, TAGS), carried, TAGS), (WOOD_SHOVEL,))
        self.assertEqual(rank_tools(tool_for_block(LOG, TAGS), carried, TAGS), (WOOD_AXE,))
        self.assertEqual(rank_tools(tool_for_block(LEAVES, TAGS), carried, TAGS), ())


class TestHoldForBlock(hold.HoldCase):
    """``hold_item {for_block}`` : le meilleur outil de la barre ; sans outil adapté, refus ``no_suitable_tool`` sans
    entrée (la main vide n'est retenue que si les tags prouvent l'objet obtenu à main nue, jamais pour ces blocs)."""

    def test_the_best_tool_of_the_bar_is_selected(self):
        for block, bar, slot in ((IRON_ORE, [WOOD_PICK, STONE_PICK], 1), (STONE, [TORCH, WOOD_PICK], 1),
                                 (DIRT, [WOOD_PICK, WOOD_SHOVEL], 1), (LOG, [WOOD_AXE, TORCH], 0),
                                 (LEAVES, [TORCH, WOOD_HOE], 1)):
            with self.subTest(block=block):
                self.build(bar=bar + [None] * (9 - len(bar)), selected=0 if slot else 1, tags=TAGS)
                result = self.hold(for_block=block)
                self.assertEqual(result["status"], "confirmed", result)
                self.assertEqual(self.world.selected, slot)

    def test_without_a_suitable_tool_the_request_is_refused_after_reading_the_inventory(self):
        # barre lue sans outil adapté : l'inventaire principal est lu (ouvert puis refermé) avant le refus
        for block, bar in ((IRON_ORE, [WOOD_PICK]), (DIRT, [TORCH]), (LOG, [WOOD_PICK]), (LEAVES, [TORCH])):
            with self.subTest(block=block):
                self.build(bar=bar + [None] * (9 - len(bar)), tags=TAGS)
                result = self.hold(for_block=block)
                self.assertEqual(result["status"], "refused", result)
                self.assertIn("no_suitable_tool", result["reason"])
                self.assertEqual(self.presses(), [hold.INVENTORY_KEY, hold.ESCAPE_KEY])

    def test_a_learned_empty_hand_drop_does_not_change_hold_item(self):
        """Limite documentée : ``plan_hold`` ne lit que les tags ; l'objet obtenu appris (terre à main nue) ne lui
        sert pas. L'agent casse alors avec ce qu'il tient (``break_block`` consulte l'appris)."""
        self.build(bar=[TORCH] + [None] * 8, tags=TAGS)
        self.control.drop_knowledge.record_obtained(("1.20.6", DIRT, "empty"), {DIRT: 1})
        result = self.hold(for_block=DIRT)
        self.assertEqual(result["status"], "refused", result)
        self.assertIn("no_suitable_tool", result["reason"])


class StartCase(bb.BreakCase):
    def start(self, block, held, *, require_drop=True, break_after=0.12):
        self.build(drop=None, tags=lambda: TAGS, held=held, seen_id=block, break_after=break_after,
                   perms=bb.permissions(blocks=ALL, require_drop=require_drop))
        return self.engine

    def again(self, block, held="same", *, break_after=None):
        """Le même bloc est de nouveau là (autre bloc identique au même endroit), mêmes moteur et connaissances."""
        self.world.pressed_total, self.world.pressed_at, self.world.seen_id = 0.0, None, block
        if held != "same":  # ``None`` : main vide
            self.world.held = held
        if break_after is not None:
            self.world.break_after = break_after

    def key(self, block, held):
        return break_key(self.control._client_version() or "unknown", block, held)

    def refused_without_input(self, result, code=None):
        """Refus sans aucune entrée **nouvelle** (des cassages ont pu précéder dans le même essai)."""
        if not hasattr(self, "_seen_events"):
            return super().refused_without_input(result, code)
        self.assertEqual(result["status"], "refused", result)
        self.assertIn(code, result["reason"])
        self.assertEqual(len(self.events()), self._seen_events)
        self.assertEqual(self.desktop.down, set())

    def go(self, block, **args):
        self._seen_events = len(self.events())
        return self.engine.propose("break_block", {"target": list(bb.TARGET), "block": block, **args},
                                   self.engine.observe())


class TestStartBlocks(StartCase):
    def test_iron_ore_is_refused_with_a_wooden_pickaxe_and_gives_raw_iron_with_a_stone_one(self):
        self.start(IRON_ORE, "wooden_pickaxe")
        self.refused_without_input(self.go(IRON_ORE), "no_drop")
        self.again(IRON_ORE, held="stone_pickaxe")
        result = self.go(IRON_ORE)
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual((result["break"]["drop"], result["break"]["expected_drop"]), ("expected", IRON_ORE))
        self.assertEqual(self.control.learn_drop(bb.TARGET, {"minecraft:raw_iron": 1}), "obtained")
        self.assertEqual(self.control.drop_knowledge.obtained(self.key(IRON_ORE, STONE_PICK)),
                         {"minecraft:raw_iron": 1})
        self.again(IRON_ORE)
        result = self.go(IRON_ORE)  # l'objet appris devient l'objet probable du résultat
        self.assertEqual(result["break"]["expected_drop"], "minecraft:raw_iron")

    def test_stone_is_accepted_with_a_wooden_pickaxe_and_gives_cobblestone(self):
        self.start(STONE, "wooden_pickaxe")
        result = self.go(STONE)  # rien d'appris : les tags suffisent
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(self.control.learn_drop(bb.TARGET, {"minecraft:cobblestone": 1}), "obtained")
        self.assertEqual(self.control.drop_knowledge.obtained(self.key(STONE, WOOD_PICK)), {"minecraft:cobblestone": 1})
        self.again(STONE)
        self.assertEqual(self.go(STONE)["break"]["expected_drop"], "minecraft:cobblestone")
        self.again(STONE, held=None)  # main nue : les tags ne savent pas, rien d'appris : cassé quand même (fluidité)
        self.assertEqual(self.go(STONE)["break"]["drop"], "unknown")

    def test_a_slow_cold_preparation_reads_once_again_instead_of_refusing(self):
        # 10.102 : la première préparation d'une session (suiveur, version, tags des jars) vieillissait la lecture
        # complète au-delà de max_observation_age : refus observation_stale. Une seule relecture, sans entrée.
        self.start(STONE, "wooden_pickaxe")
        version, slow = self.control._client_version, []

        def slow_once():
            if not slow:
                slow.append(True)
                time.sleep(self.control.break_limits.max_observation_age + 0.1)
            return version()
        self.control._client_version = slow_once
        result = self.go(STONE)
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(slow, [True])

    def test_coal_ore_with_a_wooden_pickaxe(self):
        self.start(COAL_ORE, "wooden_pickaxe")
        self.assertEqual(self.go(COAL_ORE)["status"], "confirmed")
        self.control.learn_drop(bb.TARGET, {"minecraft:coal": 1})
        self.assertEqual(self.control.drop_knowledge.obtained(self.key(COAL_ORE, WOOD_PICK)), {"minecraft:coal": 1})

    def test_dirt_and_grass_at_bare_hand_are_unknown_then_learned(self):
        for block, gain in ((DIRT, {DIRT: 1}), (GRASS, {DIRT: 1})):  # l'herbe donne de la terre
            with self.subTest(block=block):
                self.start(block, None)  # require_drop vrai : accepté quand même (fluidité), apprentissage
                first = self.go(block, collect=False)
                self.assertEqual((first["status"], first["break"]["drop"]), ("confirmed", "unknown"), first)
                self.assertEqual(self.control.learn_drop(bb.TARGET, gain), "obtained")
                knowledge = self.control.drop_knowledge
                self.start(block, None)  # require_drop de nouveau vrai, même connaissance reprise
                self.control.drop_knowledge = knowledge
                result = self.go(block)
                self.assertEqual(result["status"], "confirmed", result)
                self.assertEqual((result["break"]["drop"], result["break"]["expected_drop"]), ("expected", DIRT))

    def test_sand_and_a_shovel(self):
        self.start(SAND, "wooden_shovel")
        result = self.go(SAND)
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(result["break"]["drop"], "expected")

    def test_gravel_gives_gravel_or_flint_as_observed(self):
        self.start(GRAVEL, "wooden_shovel")
        self.assertEqual(self.go(GRAVEL)["status"], "confirmed")
        self.control.learn_drop(bb.TARGET, {GRAVEL: 1})
        self.again(GRAVEL)
        self.assertEqual(self.go(GRAVEL)["break"]["expected_drop"], GRAVEL)
        self.control.learn_drop(bb.TARGET, {"minecraft:flint": 1})  # le dernier gain prouvé fait foi
        self.assertEqual(self.control.drop_knowledge.obtained(self.key(GRAVEL, WOOD_SHOVEL)), {"minecraft:flint": 1})
        self.assertIs(self.control.drop_knowledge.drop(self.key(GRAVEL, WOOD_SHOVEL)), True)

    def test_logs_with_an_axe_and_at_bare_hand(self):
        self.start(LOG, "wooden_axe")
        self.assertEqual(self.go(LOG)["break"]["drop"], "expected")  # bonne famille, sans palier
        self.again(LOG, held=None)  # main nue, objet inconnu : cassé quand même (fluidité du cassage)
        self.assertEqual(self.go(LOG)["break"]["drop"], "unknown")

    def test_leaves_that_give_nothing_are_learned_but_never_refused(self):
        self.start(LEAVES, None, require_drop=False)
        for count in range(NOTHING_CONFIRMATIONS):
            if count:
                self.again(LEAVES)
            result = self.go(LEAVES)
            self.assertEqual(result["status"], "confirmed", result)
            self.assertEqual(self.control.learn_drop(bb.TARGET, {}, nothing=True), "nothing")
        self.assertIs(self.control.drop_knowledge.drop(self.key(LEAVES, None)), False)
        self.again(LEAVES)
        accepted = self.go(LEAVES)  # require_drop faux : la mission accepte de ne rien récupérer
        self.assertEqual((accepted["status"], accepted["break"]["drop"]), ("confirmed", "none"))
        with self.assertRaises(Uncertain):
            request_from_break(accepted["break"])  # « rien » connu : aucun ramassage
        knowledge = self.control.drop_knowledge
        self.start(LEAVES, None)  # require_drop vrai
        self.control.drop_knowledge = knowledge
        result = self.go(LEAVES)  # « rien » appris : jamais bloquant, même avec require_drop
        self.assertEqual((result["status"], result["break"]["drop"]), ("confirmed", "none"))

    def test_times_are_learned_per_block_and_held_item(self):
        self.start(DIRT, None, require_drop=False, break_after=0.3)
        self.assertEqual(self.go(DIRT)["status"], "confirmed")
        self.again(DIRT, held="wooden_shovel", break_after=0.05)
        self.assertEqual(self.go(DIRT)["status"], "confirmed")
        bare, shovel = self.times.learned(self.key(DIRT, None)), self.times.learned(self.key(DIRT, WOOD_SHOVEL))
        self.assertIsNotNone(bare)
        self.assertIsNotNone(shovel)
        self.assertGreater(bare, shovel)
        self.assertIsNone(self.times.learned(self.key(SAND, None)))
        self.assertEqual(self.times.count(self.key(DIRT, None)), 1)


if __name__ == "__main__":
    unittest.main()
