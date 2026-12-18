"""Corrections du cassage et du ramassage après l'essai en jeu 10.96 (docs/monde-casser.md, QB3b) **en simulation** :
objet obtenu appris par observation (``DropKnowledge``, table mémoire ``drop_outcomes``), refus ``drop_unknown``,
ramassage enchaîné sans objet attendu connu, référence d'inventaire prise **avant** l'appui. Aucune fenêtre
Minecraft, aucune entrée réelle."""

import contextlib
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import test_block_break_engine as bb
import test_break_retry_chain as chain
from minecraftia.block_break import BreakRefused, check_break
from minecraftia.break_timing import NOTHING_CONFIRMATIONS, BreakTimes, DropKnowledge, break_key
from minecraftia.collect_drops import CollectDropsGoal, PlayerReading, request_from_break
from minecraftia.memory import WorldMemory
from minecraftia.state import Uncertain
from test_collect_run import AT, COBBLE, DIRT, PickupEnv, SeriesEnv, run_goal

KEY = ("1.20.6", "minecraft:oak_log", "empty")


class Learning(PickupEnv):
    """``PickupEnv`` qui enregistre ce que le but apprend (``learn_drop``), comme ``ScreenGoalEnv``."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.learned = []

    def learn_drop(self, at, gain, *, nothing=False):
        self.learned.append((tuple(at), dict(gain), nothing))


class LearningSeries(SeriesEnv, Learning):
    pass


class TestDropKnowledge(unittest.TestCase):
    def test_nothing_is_learned_at_first(self):
        self.assertIsNone(DropKnowledge().drop(KEY))

    def test_a_proven_gain_is_obtained_and_overrides_nothing(self):
        knowledge = DropKnowledge()
        for _ in range(NOTHING_CONFIRMATIONS):
            knowledge.record_nothing(KEY)
        self.assertIs(knowledge.drop(KEY), False)
        knowledge.record_obtained(KEY, {"minecraft:oak_log": 1})
        self.assertIs(knowledge.drop(KEY), True)
        self.assertEqual(knowledge.obtained(KEY), {"minecraft:oak_log": 1})
        knowledge.record_nothing(KEY)  # un « rien » ne défait jamais un gain prouvé
        self.assertIs(knowledge.drop(KEY), True)

    def test_a_single_nothing_is_trusted(self):
        # fluidité du cassage : « rien » dès une observation nette (avant : deux)
        knowledge = DropKnowledge()
        knowledge.record_nothing(KEY)
        self.assertIs(knowledge.drop(KEY), False)
        knowledge.record_obtained(KEY, {"minecraft:stick": 1})  # un gain ultérieur l'efface
        self.assertIs(knowledge.drop(KEY), True)

    def test_invalid_gains_are_refused(self):
        for bad in ({}, None, {"x": 0}, {"x": 1.5}, {"": 1}):
            with self.assertRaises(Uncertain):
                DropKnowledge().record_obtained(KEY, bad)

    def test_persistence_per_world_and_additive_table(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "worlds.sqlite3"
            memory = WorldMemory(path)
            self.assertEqual(memory.load_drop_outcomes("w"), [])  # table absente : lisible, vide
            with contextlib.closing(sqlite3.connect(path)) as db:
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master")}
            self.assertNotIn("drop_outcomes", tables)  # créée à la première écriture seulement
            knowledge = DropKnowledge()
            knowledge.attach(memory.drop_store("w"))
            knowledge.record_obtained(KEY, {"minecraft:oak_log": 2})
            other = ("1.20.6", "minecraft:dirt", "empty")
            knowledge.record_nothing(other)
            knowledge.record_nothing(other)
            fresh = DropKnowledge()
            self.assertEqual(fresh.attach(WorldMemory(path).drop_store("w")), 2)
            self.assertIs(fresh.drop(KEY), True)
            self.assertEqual(fresh.obtained(KEY), {"minecraft:oak_log": 2})
            self.assertIs(fresh.drop(other), False)
            self.assertEqual(DropKnowledge().attach(WorldMemory(path).drop_store("autre")), 0)

    def test_existing_break_times_are_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            memory = WorldMemory(Path(folder) / "worlds.sqlite3")
            times = BreakTimes()
            times.attach(memory.break_time_store("w"))
            times.record(KEY, 3.0)
            DropKnowledge().attach(memory.drop_store("w"))
            self.assertEqual(memory.load_drop_outcomes("w"), [])
            again = BreakTimes()
            self.assertEqual(again.attach(memory.break_time_store("w")), 1)
            self.assertEqual(again.learned(KEY), 3.0)


class TestCheckBreakCodes(unittest.TestCase):
    def check(self, **overrides):
        ok = dict(screen="jeu", reduced_debug=False, position=bb.POSITION, yaw=0.0, pitch=0.0,
                  target_block=bb.TARGET, target_id="minecraft:oak_log", age=0.1, target=bb.TARGET,
                  block="minecraft:oak_log", drop=None,
                  permissions=bb.parse_breaking({"breaking": {"blocks": ["minecraft:oak_log"]}}, bb.ZONE))
        return check_break(**{**ok, **overrides})

    def test_unknown_drop_with_a_read_held_item_is_accepted(self):
        # fluidité du cassage (décision du joueur du 2026-12-18) : le premier cassage sert d'apprentissage
        self.assertGreater(self.check(held_known=True), 0)

    def test_a_learned_nothing_never_blocks_but_the_game_data_do(self):
        self.assertGreater(self.check(held_known=True, drop=False, drop_learned=True), 0)
        with self.assertRaises(BreakRefused) as caught:
            self.check(held_known=True, drop=False)
        self.assertEqual(caught.exception.code, "no_drop")

    def test_an_unread_held_item_stays_held_item_unknown(self):
        with self.assertRaises(BreakRefused) as caught:
            self.check(held_known=False)
        self.assertEqual(caught.exception.code, "held_item_unknown")


class TestEngineRefusalAndLearning(bb.BreakCase):
    def test_an_empty_hand_on_a_log_is_broken_while_unknown_then_learned_obtained(self):
        self.build(drop=None, held=None)
        first = self.propose()  # fluidité : objet obtenu inconnu, cassage accepté (apprentissage)
        self.assertEqual(first["status"], "confirmed", first)
        self.assertEqual(first["break"]["drop"], "unknown")
        self.assertEqual(self.control.learn_drop((1, 2, 3), {"x": 1}), None)  # aucun cassage connu à cette position
        self.build(drop=None, held=None)
        key = break_key(self.control._client_version() or "unknown", bb.BLOCK, None)
        self.control.drop_knowledge.record_obtained(key, {"minecraft:oak_log": 1})
        result = self.propose()
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(result["break"]["drop"], "expected")

    def test_learned_nothing_never_blocks_the_break(self):
        self.build(drop=None, held=None)
        key = break_key(self.control._client_version() or "unknown", bb.BLOCK, None)
        self.control.drop_knowledge.record_nothing(key)  # une seule observation suffit
        result = self.propose()
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(result["break"]["drop"], "none")  # aucun ramassage enchaîné ne sera lancé

    def test_tags_win_over_what_was_learned(self):
        self.build(drop=lambda block, held: False)
        key = break_key(self.control._client_version() or "unknown", bb.BLOCK, "minecraft:axe")
        self.control.drop_knowledge.record_obtained(key, {"minecraft:oak_log": 1})
        self.refused_without_input(self.propose(), "no_drop")

    def test_a_first_break_without_require_drop_teaches_through_the_collect_proof(self):
        self.build(drop=None, held=None, perms=bb.permissions(require_drop=False))
        self.control.last_inventory = PlayerReading("full", (None,) * 36, selected=0, offhand=None, at=self.clock())
        args = {"target": list(bb.TARGET), "block": bb.BLOCK, "collect": True}
        result = self.engine.propose("break_block", args, self.engine.observe())
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual((result["break"]["drop"], result["break"]["expected_drop"]), ("unknown", None))
        # ramassage enchaîné malgré l'objet inconnu
        self.assertEqual(request_from_break(result["break"]), {"kind": "collect_drops", "at": list(bb.TARGET)})
        # la preuve d'inventaire relie le gain au (bloc, objet tenu) de ce cassage
        self.assertEqual(self.control.learn_drop(bb.TARGET, {"minecraft:oak_log": 1}), "obtained")
        key = break_key(self.control._client_version() or "unknown", bb.BLOCK, None)
        self.assertIs(self.control.drop_knowledge.drop(key), True)
        self.assertEqual(self.control.learn_drop(bb.TARGET, {}, nothing=False), None)

    def test_a_known_nothing_starts_no_collect(self):
        found = {**chain.BROKEN, "drop": "none", "expected_drop": None}
        with self.assertRaises(Uncertain):
            request_from_break(found)
        unknown = {**chain.BROKEN, "drop": "unknown", "expected_drop": None}
        self.assertEqual(request_from_break(unknown)["kind"], "collect_drops")


class TestReferenceBeforeThePress(bb.BreakCase):
    ARGS = {"target": list(bb.TARGET), "block": bb.BLOCK, "collect": True}

    def propose_collect(self, **extra):
        return self.engine.propose("break_block", {**self.ARGS, **extra}, self.engine.observe())

    def reading(self):
        return PlayerReading("full", (None,) * 36, selected=0, offhand=None, at=self.clock())

    def test_without_a_reference_a_full_reading_is_made_before_any_attack_input(self):
        self.build()
        seen = []

        def fake(control, source):
            seen.append((source, self.events()))
            return self.reading()
        with mock.patch("runtime.screen_inventory.read_player", fake):
            result = self.propose_collect()
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(seen, [("full", [])])  # lecture complète, aucune entrée d'attaque encore émise
        self.assertTrue(self.events())  # puis l'attaque a bien eu lieu
        # la référence d'avant l'appui est transmise au ramassage
        self.assertIsNotNone(self.control.last_inventory)
        self.assertEqual(self.control.last_inventory.source, "full")

    def test_a_valid_known_inventory_is_the_reference_and_no_menu_is_read(self):
        self.build()
        reference = self.reading()
        self.control.last_inventory = reference
        with mock.patch("runtime.screen_inventory.read_player") as read:
            result = self.propose_collect()
        self.assertEqual(result["status"], "confirmed", result)
        read.assert_not_called()
        self.assertIs(self.control.last_inventory, reference)  # le cassage ne l'oublie pas

    def test_a_stale_reference_is_replaced_before_the_press(self):
        self.build()
        self.control.last_inventory = PlayerReading("full", (None,) * 36, selected=0, offhand=None,
                                                    at=self.clock() - 10_000.0)
        calls = []

        def fake(control, source):
            calls.append(self.events())
            return self.reading()
        with mock.patch("runtime.screen_inventory.read_player", fake):
            self.assertEqual(self.propose_collect()["status"], "confirmed")
        self.assertEqual(calls, [[]])

    def test_an_unreadable_reference_refuses_without_any_attack(self):
        from runtime.screen_inventory import InventoryUncertain
        self.build()
        failure = InventoryUncertain("not_in_world", "Le départ doit être la vue de jeu.")
        with mock.patch("runtime.screen_inventory.read_player", side_effect=failure):
            result = self.propose_collect()
        self.refused_without_input(result, "reference_unavailable")
        self.assertEqual(self.world.presses, 0)

    def test_a_reading_that_touched_the_menu_leaves_the_effect_pending_and_never_attacks(self):
        from runtime.screen_inventory import InventoryUncertain
        self.build()
        failure = InventoryUncertain("inventory_left_open", "Le menu peut être resté ouvert.")
        with mock.patch("runtime.screen_inventory.read_player", side_effect=failure):
            result = self.propose_collect()
        self.assertNotEqual(result["status"], "confirmed")
        self.assertEqual(self.world.presses, 0)
        self.assertEqual(self.desktop.down, set())

    def test_a_refusal_of_the_break_opens_no_menu(self):
        self.build(target=bb.FAR)
        with mock.patch("runtime.screen_inventory.read_player") as read:
            result = self.engine.propose("break_block", {"target": list(bb.FAR), "block": bb.BLOCK, "collect": True},
                                         self.engine.observe())
        read.assert_not_called()
        self.refused_without_input(result, "out_of_reach")

    def test_without_collect_the_reference_is_forgotten_by_the_press(self):
        self.build()
        self.control.last_inventory = self.reading()
        with mock.patch("runtime.screen_inventory.read_player") as read:
            result = self.engine.propose("break_block", {"target": list(bb.TARGET), "block": bb.BLOCK},
                                         self.engine.observe())
        read.assert_not_called()
        self.assertEqual(result["status"], "confirmed", result)
        self.assertIsNone(self.control.last_inventory)  # un objet a pu être ramassé pendant l'appui


class TestCollectRunLearningAndReference(unittest.TestCase):
    def test_an_item_picked_up_during_the_press_still_counts_against_the_pre_break_reference(self):
        env = LearningSeries(player={})
        reference = env.read_player("full")  # inventaire d'avant le cassage : vide
        env.reads.clear()
        env.player[0] = (COBBLE, 1)  # ramassé automatiquement pendant l'appui : déjà là au début du but
        env.clock = reference.at
        _, report = run_goal(env, CollectDropsGoal(AT))
        self.assertEqual((report.status, report.reason), ("succeeded", "drops_collected"), report.evidence)
        self.assertEqual(report.evidence["gain"], {COBBLE: 1})
        self.assertTrue(report.evidence["reference"])

    def test_the_series_reference_is_the_reading_before_the_first_break(self):
        env = LearningSeries()
        env.read_player("full")
        env.reads.clear()
        env.player[0] = (COBBLE, 1)  # premier cassage ramassé pendant l'appui
        env.player[1] = (COBBLE, 1)  # second cassage de la série
        _, report = run_goal(env, CollectDropsGoal(AT, COBBLE, 2, final=False))
        self.assertEqual(report.reason, "drops_pending_proof")
        self.assertEqual(env.learned, [])  # but non final : aucune preuve, rien appris
        _, final = run_goal(env, CollectDropsGoal(AT, COBBLE, 2))
        self.assertEqual(final.evidence["gain"], {COBBLE: 2})

    def test_a_proven_gain_teaches_obtained(self):
        env = Learning(drops=[(AT, DIRT, 2, 0.0)])
        _, report = run_goal(env, CollectDropsGoal(AT))
        self.assertEqual(report.status, "succeeded", report.evidence)
        self.assertEqual(env.learned, [(AT, {DIRT: 2}, False)])

    def test_an_unambiguous_zero_gain_teaches_nothing_obtained(self):
        env = Learning()
        _, report = run_goal(env, CollectDropsGoal(AT))
        self.assertEqual((report.status, report.reason), ("blocked", "drops_missing"))
        self.assertEqual(env.learned, [(AT, {}, True)])

    def test_an_ambiguous_zero_gain_teaches_nothing_at_all(self):
        # case non lue : l'objet a pu y tomber
        env = Learning()
        read = env.read_player

        def partly_unread(source):
            reading = read(source)
            slots = list(reading.slots)
            slots[20] = False
            return PlayerReading(reading.source, tuple(slots), selected=0, offhand=None, at=reading.at)
        env.read_player = partly_unread
        _, report = run_goal(env, CollectDropsGoal(AT))
        self.assertEqual(report.reason, "drops_missing")
        self.assertEqual(env.learned, [])
        # main secondaire non lue
        env = Learning()
        env.read_player = lambda source: PlayerReading("full", (None,) * 36, selected=0, offhand=False, at=env.clock)
        _, report = run_goal(env, CollectDropsGoal(AT))
        self.assertEqual(env.learned, [])

    def test_a_player_who_never_reached_the_pickup_box_teaches_nothing(self):
        env = Learning(frozen=True)  # la marche n'avance pas : jamais dans la boîte
        _, report = run_goal(env, CollectDropsGoal(AT))
        self.assertEqual(report.status, "blocked")
        self.assertEqual(env.learned, [])

    def test_an_env_without_learning_is_unaffected(self):
        env = PickupEnv(drops=[(AT, COBBLE, 1, 0.0)])
        _, report = run_goal(env)
        self.assertEqual(report.status, "succeeded")

    def test_a_memory_error_never_breaks_the_report(self):
        env = Learning(drops=[(AT, COBBLE, 1, 0.0)])

        def broken(*args, **kwargs):
            raise Uncertain("mémoire illisible")
        env.learn_drop = broken
        _, report = run_goal(env)
        self.assertEqual(report.status, "succeeded")


if __name__ == "__main__":
    unittest.main()
