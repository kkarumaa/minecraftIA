"""Combat enchaîné (docs/monde-survie.md, lot C) : décisions pures de ``minecraftia.combat`` (aucune entrée)."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.block_tools import BlockTags
from minecraftia.combat import (
    AXE_INTERVAL,
    CHASE_LOOKS,
    HIT_INTERVAL,
    REACQUIRE_LOOKS,
    FightLimits,
    FightMachine,
    Sight,
    chase_centre,
    chase_look,
    choose_weapon,
    fight_limits,
    hit_interval,
    reacquire_plan,
    weapon_kind,
    weapon_score,
    weapon_tier,
)
from minecraftia.state import Uncertain
from minecraftia.survival import SurvivalLimits

ZOMBIE = "minecraft:zombie"
MOD_SWORD = "examplemod:ruby_sword"
TAGS = BlockTags({}, {"minecraft:swords": frozenset({"minecraft:iron_sword", MOD_SWORD}),
                      "minecraft:axes": frozenset({"minecraft:diamond_axe"})})


def sight(entity=ZOMBIE, *, view=True, known=True, health=20, fresh=True):
    vitals = None if health is None else {"health": health, "food": 20}
    return Sight(view, known, entity, vitals, fresh)


class LimitsTests(unittest.TestCase):
    def test_defaults_and_caps(self):
        self.assertEqual(fight_limits(), FightLimits(8, 15.0))
        self.assertEqual(fight_limits(20, 30), FightLimits(20, 30.0))
        for hits, seconds in ((0, 10), (21, 10), (True, 10), (5, 0), (5, 31), (5, float("nan"))):
            with self.subTest(hits=hits, seconds=seconds), self.assertRaises(Uncertain):
                fight_limits(hits, seconds)


class WeaponTests(unittest.TestCase):
    def test_kind_and_tier(self):
        self.assertEqual(weapon_kind("minecraft:stone_sword"), "sword")  # identifiant vanilla sans tags
        self.assertEqual(weapon_kind(MOD_SWORD, TAGS), "sword")  # tag des jars
        self.assertIsNone(weapon_kind(MOD_SWORD))
        self.assertIsNone(weapon_kind("minecraft:iron_pickaxe"))
        self.assertIsNone(weapon_kind(None))
        self.assertEqual(weapon_tier("minecraft:golden_axe"), "golden")
        self.assertIsNone(weapon_tier(MOD_SWORD))

    def test_scores_order_swords_then_axes_then_tiers(self):
        order = ["minecraft:netherite_axe", "minecraft:wooden_sword", "minecraft:golden_sword",
                 "minecraft:stone_sword", "minecraft:iron_sword", "minecraft:diamond_sword",
                 "minecraft:netherite_sword"]
        scores = [weapon_score(item) for item in order]
        self.assertEqual(scores, sorted(scores))
        self.assertEqual(weapon_score(None), (0, 0))
        self.assertEqual(weapon_score("minecraft:bread"), (0, 0))
        self.assertIsNone(weapon_score(MOD_SWORD, TAGS))  # palier inconnu : jamais comparée

    def test_best_hotbar_weapon_is_chosen(self):
        choice = choose_weapon(held_known=True, held="minecraft:bread",
                               items=["minecraft:bread", "minecraft:stone_sword", "minecraft:diamond_axe",
                                      "minecraft:iron_sword"], tags=TAGS)
        self.assertEqual((choice.status, choice.item, choice.reason), ("change", "minecraft:iron_sword", "better"))

    def test_axe_when_no_sword(self):
        choice = choose_weapon(held_known=True, held=None, items=["minecraft:diamond_axe", "minecraft:dirt"])
        self.assertEqual((choice.status, choice.item), ("change", "minecraft:diamond_axe"))

    def test_keep_cases(self):
        cases = (
            (dict(held_known=False, held=None, items=["minecraft:iron_sword"]), "held_unknown"),
            (dict(held_known=True, held=None, items=None), "hotbar_unreadable"),
            (dict(held_known=True, held=MOD_SWORD, items=["minecraft:iron_sword"], tags=TAGS),
             "held_weapon_unknown_tier"),
            (dict(held_known=True, held="minecraft:diamond_sword", items=["minecraft:iron_sword"]), "held_best"),
            (dict(held_known=True, held="minecraft:iron_sword", items=["minecraft:iron_sword"]), "held_best"),
            (dict(held_known=True, held=None, items=["minecraft:dirt", MOD_SWORD], tags=TAGS), "no_weapon"),
            (dict(held_known=True, held=None, items=["minecraft:iron_sword"], enabled=False), "disabled"),
        )
        for kwargs, reason in cases:
            with self.subTest(reason=reason):
                choice = choose_weapon(**kwargs)
                self.assertEqual((choice.status, choice.reason), ("keep", reason))
                self.assertIsNone(choice.item)

    def test_hit_interval_by_weapon(self):
        self.assertEqual(hit_interval("minecraft:iron_sword"), HIT_INTERVAL)
        self.assertEqual(hit_interval(None), HIT_INTERVAL)
        self.assertEqual(hit_interval("minecraft:stone_axe"), AXE_INTERVAL)


class ReacquireTests(unittest.TestCase):
    def test_bounded_spiral_around_the_last_direction(self):
        plan = reacquire_plan(170.0, 10.0)
        self.assertEqual(len(plan), REACQUIRE_LOOKS)
        self.assertEqual(plan[:4], ((-180.0, 10.0), (160.0, 10.0), (170.0, 20.0), (170.0, 0.0)))
        for yaw, pitch in plan:
            self.assertLessEqual(abs((yaw - 170.0 + 180) % 360 - 180), 30.0)
            self.assertLessEqual(abs(pitch - 10.0), 20.0)
        self.assertEqual(len(set(plan)), len(plan))

    def test_a_player_pushed_away_looks_where_the_target_was(self):
        """Relevé en jeu : poussé de 1,5 bloc en arrière et 1,3 en hauteur, cible restée sur place, plus bas."""
        seen = (108.1, 103.0, -37.5), -90.0, -3.0
        centre = chase_centre(seen, (106.6, 104.3, -37.5), -90.0)
        self.assertAlmostEqual(centre[0], -90.0, places=2)
        self.assertTrue(15.0 < centre[1] < 25.0, centre)
        looks = [chase_look(centre, offset) for offset in CHASE_LOOKS]
        self.assertEqual(looks[0], (round(centre[0], 3), round(centre[1], 3)))
        self.assertAlmostEqual(looks[2][1], centre[1] + 20.0, places=2)  # le corps, sous le point visé
        self.assertEqual(chase_look((175.0, 75.0), (1, 2)), (-175.0, 80.0))
        for position, bob in ((seen[0], 0.0), ((108.1, 103.7, -37.5), 0.9)):  # immobile, puis simple balancement
            self.assertEqual([round(angle, 3) for angle in chase_centre(seen, position, -90.0, bob)], [-90.0, -3.0])

    def test_pitch_stays_away_from_the_stops(self):
        plan = reacquire_plan(0.0, 78.0, looks=20)
        self.assertTrue(all(-80.0 <= pitch <= 80.0 for _, pitch in plan))
        self.assertEqual(len(set(plan)), len(plan))

    def test_invalid_requests(self):
        for args, kwargs in (((0.0, 0.0), {"step": 2.0}), ((float("nan"), 0.0), {}), ((0.0, 0.0), {"looks": -1})):
            with self.subTest(kwargs=kwargs), self.assertRaises(Uncertain):
                reacquire_plan(*args, **kwargs)


class MachineTests(unittest.TestCase):
    def machine(self, **options):
        return FightMachine(ZOMBIE, 0.0, options.pop("limits", FightLimits(3, 10.0)), health_before=20, **options)

    def test_hit_only_on_a_fresh_read_of_the_requested_entity(self):
        machine = self.machine()
        self.assertEqual(machine.decide(sight(), 0.1), "hit")
        self.assertEqual(machine.decide(sight(fresh=False), 0.1), "reread")
        for other in (sight("minecraft:skeleton"), sight(None), sight(ZOMBIE, known=False)):
            self.assertEqual(machine.decide(other, 0.1), "reacquire")
        self.assertEqual(machine.missed, 3)
        self.assertIsNone(machine.status)

    def test_stops(self):
        machine = self.machine()
        self.assertEqual(machine.decide(sight(view=False), 0.1), "stop")
        self.assertEqual(machine.status, "view_lost")
        machine = self.machine()
        self.assertEqual(machine.decide(sight(health=10), 0.1), "stop")
        self.assertEqual(machine.status, "low_health")
        machine = self.machine(survival=SurvivalLimits(min_health=4))
        self.assertEqual(machine.decide(sight(health=10), 0.1), "hit")  # seuil de la session
        machine = self.machine()
        self.assertEqual(machine.decide(sight(), 10.0), "stop")
        self.assertEqual(machine.status, "max_seconds")
        machine = self.machine()
        for _ in range(3):
            machine.hit()
        self.assertEqual(machine.decide(sight(), 0.1), "stop")
        self.assertEqual(machine.status, "max_hits")
        self.assertEqual(machine.decide(sight(), 0.1), "stop")  # arrêt définitif

    def test_unknown_health_never_stops(self):
        machine = self.machine()
        self.assertEqual(machine.decide(sight(health=None), 0.1), "hit")

    def test_search_gone_only_when_every_look_proves_absence(self):
        machine = self.machine()
        self.assertEqual(machine.seen(sight(None), 0.2), "absent")
        self.assertEqual(machine.seen(sight("minecraft:pig"), 0.3), "absent")
        machine.search_end(["absent", "absent"])
        self.assertEqual((machine.status, machine.reason), ("gone", "not_reacquired"))
        for verdicts in ([], ["absent", "unknown"]):
            machine = self.machine()
            machine.search_end(verdicts)
            self.assertEqual(machine.status, "lost_target")

    def test_search_verdicts(self):
        machine = self.machine()
        self.assertEqual(machine.seen(sight(), 0.2), "found")
        self.assertEqual(machine.seen(sight(None, known=False), 0.2), "unknown")
        self.assertEqual(machine.seen(sight(None), 0.2, aligned=False), "unknown")
        self.assertEqual(machine.seen(sight(health=2), 0.2), "stop")
        self.assertEqual((machine.looks, machine.reacquired, machine.status), (4, 1, "low_health"))

    def test_result_reports_damage_taken(self):
        machine = self.machine()
        machine.hit()
        machine.decide(sight(None, health=16), 0.5)
        machine.search_end(["absent"])
        result = machine.result(seconds=1.23456, weapon={"status": "keep"}).to_dict()
        self.assertEqual((result["status"], result["hits"], result["missed"]), ("gone", 1, 1))
        self.assertEqual(result["damage_taken"], {"health_before": 20, "health_after": 16, "lost": 4})
        self.assertEqual(result["seconds"], 1.235)
        self.assertEqual(result["limits"], {"max_hits": 3, "max_seconds": 10.0})
        interrupted = self.machine().result(seconds=0.0, status="uncertain", reason="stopped")
        self.assertEqual((interrupted.status, interrupted.reason, interrupted.damage_taken), ("uncertain", "stopped",
                                                                                              None))


if __name__ == "__main__":
    unittest.main()
