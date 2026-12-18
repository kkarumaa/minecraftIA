"""Lot A du chantier « Casser, outils et récolte » (docs/monde-casser.md) : blocs qui tombent (sable, gravier), **en
simulation** (aucune fenêtre Minecraft, aucune entrée réelle).

Après un cassage vu par le moniteur, le même identifiant revu à la même position est, en monde solo **prouvé**
(``pause_stops_time`` vrai), la chute du bloc du dessus : ``broken`` motif ``refilled``. Sur serveur ou en mode
inconnu, la règle prudente ``reverted`` reste. Aucune liste de blocs qui tombent n'est écrite ni lue."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import test_block_break_engine as bb
from minecraftia.block_break import BreakMonitor, prove_break
from minecraftia.break_timing import break_key
from minecraftia.collect_drops import request_from_break
from test_block_break import BLOCK, LIMITS, TARGET, final, reading

SAND = "minecraft:sand"


class TestProofRule(unittest.TestCase):
    def monitor(self):
        m = BreakMonitor(TARGET, BLOCK, reading(0.0), 0.0, budget=5.0, limits=LIMITS)
        m.step(reading(0.4, target=None), 0.42)
        return m

    def again(self, **options):
        return prove_break(TARGET, BLOCK, "broken", final(target_block=TARGET, target_id=BLOCK),
                           monitor=self.monitor(), limits=LIMITS, **options)

    def test_a_block_seen_again_in_solo_is_a_refill(self):
        result = self.again(refill=True)
        self.assertEqual((result.status, result.reason), ("broken", "refilled"))
        self.assertAlmostEqual(result.measured_seconds, 0.4)

    def test_without_proven_solo_the_cautious_rule_stays(self):
        self.assertEqual(self.again().reason, "reverted")
        self.assertEqual(self.again(server=True).reason, "reverted")
        self.assertEqual(self.again(refill=True, reverted=True).reason, "reverted")

    def test_a_block_never_seen_broken_is_not_a_refill(self):
        result = prove_break(TARGET, BLOCK, "timeout", final(target_block=TARGET, target_id=BLOCK), refill=True,
                             limits=LIMITS)
        self.assertEqual((result.status, result.reason), ("not_broken", "still_there"))

    def test_another_block_at_the_same_place_is_a_plain_break(self):
        result = prove_break(TARGET, BLOCK, "broken", final(target_block=TARGET, target_id="minecraft:gravel"),
                             monitor=self.monitor(), refill=True, limits=LIMITS)
        self.assertEqual((result.status, result.reason), ("broken", "target_changed"))


class FallingCase(bb.BreakCase):
    def build_sand(self, mode=True, **options):
        self.build(revert=True, seen_id=SAND, perms=bb.permissions(blocks=[SAND]), **options)
        self.world.day_clock.pause_stops_time = mode
        self.control.terrain.observe(bb.TARGET, "solid", SAND, 0.0, "probe")  # bloc plein connu avant le cassage
        return self.engine

    def propose_sand(self, **args):
        return self.engine.propose("break_block", {"target": list(bb.TARGET), "block": SAND, **args},
                                   self.engine.observe())


class TestFallingInSolo(FallingCase):
    def test_a_refill_is_broken_learned_not_written_empty_and_breakable_again(self):
        self.build_sand()
        result = self.propose_sand()
        self.assertEqual(result["status"], "confirmed", result)
        report = result["break"]
        self.assertEqual((report["status"], report["reason"]), ("broken", "refilled"))
        self.assertIsNone(self.engine.pending)
        self.assertNotIn(bb.TARGET, self.control.reverted_blocks)
        self.assertEqual(self.control.terrain.get(bb.TARGET).state, "solid")  # la case n'est pas inscrite vide
        key = break_key(self.control._client_version() or "unknown", SAND, "minecraft:axe")
        self.assertIsNotNone(self.times.learned(key))
        self.assertIn(bb.TARGET, self.control.break_contexts)  # l'objet obtenu peut s'apprendre par le ramassage
        self.assertEqual(request_from_break(report), {"kind": "collect_drops", "at": list(bb.TARGET)})
        reasons = [entry.reason for entry in self.control.journal if entry.action == "break_block"]
        self.assertIn("refilled", reasons)
        self.assertNotIn("terrain", reasons)
        # le bloc tombé se recasse : aucun refus reverted_known
        again = self.propose_sand()
        self.assertEqual(again["status"], "confirmed", again)
        self.assertEqual(again["break"]["reason"], "refilled")
        self.assertEqual(self.world.presses, 2)


class TestFallingElsewhere(FallingCase):
    def test_on_a_server_the_block_seen_again_stays_reverted(self):
        for mode in (False, None):  # serveur, mode inconnu
            with self.subTest(mode=mode):
                self.build_sand(mode)
                result = self.propose_sand()
                self.assertEqual((result["status"], result["break"]["reason"]), ("uncertain", "reverted"), result)
                self.assertIn(bb.TARGET, self.control.reverted_blocks)
                self.assertEqual(self.control.terrain.get(bb.TARGET).state, "solid")
                self.assertIsNotNone(self.engine.pending)


if __name__ == "__main__":
    unittest.main()
