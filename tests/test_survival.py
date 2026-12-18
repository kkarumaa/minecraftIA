"""Décisions pures de la survie (docs/monde-survie.md S5 à S10) et clés de configuration ``survival`` et ``fighting``
(validées par ``Config.load`` hors de ``Config``). Valeurs fictives ; aucune capture, aucune entrée."""

import json
import sys
import unittest
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.block_place import Held
from minecraftia.state import Config, Uncertain, load_fighting, load_survival
from minecraftia.survival import (
    DEFAULT_SURVIVAL,
    FOODS,
    NEVER_ATTACK,
    FightPermissions,
    SurvivalLimits,
    SurvivalRefused,
    check_attack,
    damage_between,
    eat_check,
    parse_fighting,
    parse_survival,
    prove_attack,
    prove_eat,
    survival_stop,
    vitals_block,
    vitals_of,
)

EXAMPLE = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
ZOMBIE, BREAD = "minecraft:zombie", "minecraft:bread"
FIGHT = FightPermissions((ZOMBIE, "minecraft:skeleton"), ("minecraft:skeleton",))


def vitals(**values):
    return {"vitals": {"health": None, "food": None, "air": None, "armor": None, "max_health": None, "states": [],
                       "captured_at": 1.0, **values}}


class ConfigTests(unittest.TestCase):
    def write(self, **extra):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "config.json"
        path.write_text(json.dumps({**EXAMPLE, **extra}), encoding="utf-8")
        return path

    def test_keys_are_validated_by_config_load_without_changing_the_config(self):
        plain = Config.load(self.write())
        path = self.write(survival={"min_health": 8, "min_food": 4, "on_damage": "stop"},
                          fighting={"entities": [ZOMBIE], "deny": ["minecraft:pig"]})
        loaded = Config.load(path)
        self.assertEqual(asdict(loaded), asdict(plain))  # rien n'entre dans ``Config``
        self.assertEqual(load_survival(path), SurvivalLimits(8, 4, "stop"))
        self.assertEqual(load_fighting(path), FightPermissions((ZOMBIE,), ("minecraft:pig",)))

    def test_absent_keys_give_defaults_and_no_fighting(self):
        path = self.write()
        self.assertEqual(load_survival(path), DEFAULT_SURVIVAL)
        self.assertEqual((DEFAULT_SURVIVAL.min_health, DEFAULT_SURVIVAL.min_food), (12, 6))
        self.assertIsNone(load_fighting(path))
        self.assertEqual(load_survival(None), DEFAULT_SURVIVAL)
        self.assertIsNone(load_fighting(Path(path).parent / "absent.json"))

    def test_invalid_values_refuse_the_whole_configuration(self):
        for extra in ({"survival": []}, {"survival": {"min_health": "12"}}, {"survival": {"min_food": -1}},
                      {"survival": {"min_health": 41}}, {"survival": {"min_health": True}},
                      {"survival": {"on_damage": "flee"}}, {"survival": {"other": 1}},
                      {"fighting": {}}, {"fighting": {"entities": []}}, {"fighting": {"entities": ["Zombie"]}},
                      {"fighting": {"entities": [ZOMBIE], "deny": "minecraft:pig"}},
                      {"fighting": {"entities": [ZOMBIE], "radius": 3}},
                      {"fighting": {"entities": ["minecraft:player"]}},
                      {"fighting": {"entities": ["minecraft:villager"]}},
                      {"fighting": {"entities": ["minecraft:wolf"]}}):
            with self.subTest(extra=extra), self.assertRaises(Uncertain):
                Config.load(self.write(**extra))

    def test_parsers_on_plain_data(self):
        self.assertEqual(parse_survival({}), DEFAULT_SURVIVAL)
        self.assertEqual(parse_survival({"survival": {"min_food": 0}}), SurvivalLimits(12, 0, "stop"))
        self.assertIsNone(parse_fighting({}))
        self.assertEqual(parse_fighting({"fighting": {"entities": [ZOMBIE, ZOMBIE]}}).entities, (ZOMBIE,))


class VitalsTests(unittest.TestCase):
    def test_vitals_of_accepts_observations_and_metadata(self):
        data = vitals(health=20)
        self.assertEqual(vitals_of(data)["health"], 20)
        self.assertEqual(vitals_of(SimpleNamespace(metadata=data))["health"], 20)
        self.assertEqual(vitals_of({"health": 4, "food": 3})["food"], 3)
        for absent in (None, {}, {"focused": True}, SimpleNamespace(metadata=None), SimpleNamespace(),
                       {"vitals": None}):
            self.assertIsNone(vitals_of(absent), absent)

    def test_thresholds_are_strict_and_unknown_never_blocks(self):
        limits = DEFAULT_SURVIVAL
        self.assertIsNone(vitals_block(vitals(health=12, food=6), limits))
        self.assertEqual(vitals_block(vitals(health=11, food=20), limits), "low_health")
        self.assertEqual(vitals_block(vitals(health=20, food=5), limits), "low_food")
        self.assertEqual(vitals_block(vitals(health=3, food=0), limits), "low_health")  # santé d'abord
        for unknown in (vitals(), vitals(health="3"), vitals(health=True), vitals(health=-1), None, {}):
            self.assertIsNone(vitals_block(unknown, limits), unknown)
        self.assertEqual(vitals_block(vitals(food=2)), "low_food")  # santé inconnue, faim lue
        self.assertIsNone(vitals_block(vitals(health=2), SurvivalLimits(0, 0)))

    def test_survival_stop_carries_the_evidence(self):
        stop = survival_stop(SimpleNamespace(metadata=vitals(health=6, food=20, max_health=20)))
        self.assertEqual(stop["reason"], "low_health")
        self.assertEqual(stop["vitals"], {"health": 6, "food": 20, "max_health": 20})
        self.assertEqual(stop["limits"], DEFAULT_SURVIVAL.to_dict())
        self.assertIsNone(survival_stop(None))

    def test_damage_needs_both_health_readings(self):
        self.assertEqual(damage_between(vitals(health=20), vitals(health=17)),
                         {"health_before": 20, "health_after": 17})
        self.assertIsNone(damage_between(vitals(health=17), vitals(health=17)))
        self.assertIsNone(damage_between(vitals(health=15), vitals(health=17)))
        self.assertIsNone(damage_between(vitals(), vitals(health=17)))
        self.assertIsNone(damage_between(vitals(health=20), None))


class AttackTests(unittest.TestCase):
    def check(self, **overrides):
        values = dict(permissions=FIGHT, screen="jeu", reduced_debug=False, target_entity=ZOMBIE, target_known=True,
                      entity=ZOMBIE)
        values.update(overrides)
        check_attack(**values)

    def refused(self, code, **overrides):
        with self.assertRaises(SurvivalRefused) as caught:
            self.check(**overrides)
        self.assertEqual(caught.exception.code, code)

    def test_codes_in_order(self):
        self.check()
        self.refused("fighting_not_permitted", permissions=None, screen="autre")
        self.refused("not_game_view", screen="autre", reduced_debug=True)
        self.refused("reduced_debug_info", reduced_debug=True, target_known=False)
        self.refused("entity_forbidden", entity="minecraft:skeleton", target_entity="minecraft:skeleton")  # deny
        self.refused("entity_forbidden", entity="minecraft:pig", target_entity="minecraft:pig")  # hors liste
        self.refused("entity_forbidden", entity="minecraft:player", target_entity="minecraft:player")
        self.refused("entity_not_targeted", target_entity=None)
        self.refused("entity_not_targeted", target_known=False)
        self.refused("entity_mismatch", target_entity="minecraft:creeper")

    def test_never_attackable_entities_win_over_the_configuration(self):
        permissive = FightPermissions(tuple(NEVER_ATTACK))  # construit à la main : jamais par parse_fighting
        for entity in sorted(NEVER_ATTACK):
            with self.subTest(entity), self.assertRaises(SurvivalRefused):
                check_attack(permissions=permissive, screen="jeu", reduced_debug=False, target_entity=entity,
                             target_known=True, entity=entity)
        for entity in ("minecraft:player", "minecraft:iron_golem", "minecraft:snow_golem", "minecraft:cat",
                       "minecraft:parrot", "minecraft:horse"):
            self.assertIn(entity, NEVER_ATTACK)

    def test_proof_reports_only_the_aim(self):
        result = prove_attack(ZOMBIE, screen="jeu", target_known=True, target_entity=None, duration=0.06)
        self.assertEqual((result.status, result.reason), ("gone", "no_target"))
        self.assertEqual(prove_attack(ZOMBIE, screen="jeu", target_known=True, target_entity="minecraft:cow").status,
                         "gone")
        self.assertEqual(prove_attack(ZOMBIE, screen="jeu", target_known=True, target_entity=ZOMBIE).status,
                         "still_targeted")
        self.assertEqual(prove_attack(ZOMBIE, screen="jeu", target_known=False, target_entity=None).reason,
                         "unreadable")
        self.assertEqual(prove_attack(ZOMBIE, screen="autre", target_known=True, target_entity=None).reason,
                         "view_lost")
        self.assertIn("proves", result.to_dict())


class EatTests(unittest.TestCase):
    def test_food_list_is_prudent(self):
        self.assertIn(BREAD, FOODS)
        for excluded in ("minecraft:rotten_flesh", "minecraft:spider_eye", "minecraft:pufferfish",
                         "minecraft:poisonous_potato", "minecraft:chicken", "minecraft:chorus_fruit",
                         "minecraft:mushroom_stew", "minecraft:honey_bottle", "minecraft:suspicious_stew"):
            self.assertNotIn(excluded, FOODS)

    def test_preconditions(self):
        eat_check(screen="jeu", vitals=vitals(food=14), held=Held(BREAD, 3, 0), item=BREAD)
        for code, overrides in (("not_game_view", {"screen": "autre"}),
                                ("food_not_allowed", {"item": "minecraft:rotten_flesh"}),
                                ("food_unknown", {"vitals": vitals()}),
                                ("not_hungry", {"vitals": vitals(food=20)}),
                                ("food_not_held", {"held": Held("minecraft:stick", 1, 0)}),
                                ("food_not_held", {"held": None})):
            values = dict(screen="jeu", vitals=vitals(food=14), held=Held(BREAD, 3, 0), item=BREAD)
            values.update(overrides)
            with self.subTest(code=code), self.assertRaises(SurvivalRefused) as caught:
                eat_check(**values)
            self.assertEqual(caught.exception.code, code)

    def prove(self, food_after, held_after, held_before=(BREAD, 3)):
        return prove_eat(vitals(food=14), vitals(food=food_after), item=BREAD, held_before=held_before,
                         held_after=held_after)

    def test_both_proofs_confirm(self):
        result = self.prove(19, (BREAD, 2))
        self.assertEqual((result.status, result.count_after), ("confirmed", 2))
        self.assertEqual(self.prove(19, Held(None, 0, 0), held_before=Held(BREAD, 1, 0)).status, "confirmed")

    def test_both_unchanged_is_a_known_failure(self):
        result = self.prove(14, (BREAD, 3))
        self.assertEqual((result.status, result.reason), ("failed", "effect_absent"))

    def test_partial_or_unreadable_evidence_is_uncertain(self):
        for food, held in ((19, (BREAD, 3)), (14, (BREAD, 2)), (None, (BREAD, 2)), (19, None), (19, (BREAD, None)),
                           (19, ("minecraft:bowl", 1)), (19, (None, None))):
            with self.subTest(food=food, held=held):
                self.assertEqual(self.prove(food, held).status, "uncertain")
        self.assertEqual(self.prove(19, (BREAD, 2), held_before=(BREAD, None)).status, "uncertain")


if __name__ == "__main__":
    unittest.main()
