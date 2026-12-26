"""Réconciliation après recul (docs/monde-survie.md, lot C) : un coup reçu déplace le joueur. ``attack_entity`` et
``fight_entity`` tolèrent toujours un déplacement d'au plus ``RECOIL_MAX`` ; toute autre action restée en attente à
cause d'un dégât (S6) est réconciliée avec la même tolérance ; sans dégât, rien n'est assoupli. Simulation seulement."""

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from runtime.screen_control import ScreenControl

from minecraftia.engine import RECOIL_MAX, Engine, verify_observed
from minecraftia.navigation import Action
from minecraftia.simulation import Simulation
from minecraftia.state import Config, Uncertain

CONFIG = Config.load(ROOT / "config.example.json")
GAME_VIEW_ACTIONS = ("select_hotbar", "attack_entity", "fight_entity", "walk_segment")


class RecoilBackend:
    """Backend minimal : chaque action déplace le joueur de ``move`` blocs en x et retire ``damage`` points de santé ;
    l'effet propre est prouvé (``effect_proven``) sauf si ``proof_fails``."""

    qualification = "test"
    capabilities = ()

    def __init__(self, simulation, *, move=0.0, damage=0, proof_fails=False):
        self.simulation, self.move, self.damage, self.proof_fails = simulation, move, damage, proof_fails
        self.health, self.executed, self.proofs = 20, 0, []
        self.internal_capabilities = GAME_VIEW_ACTIONS

    def guard(self):
        self.simulation.guard()

    def observe(self):
        observation = self.simulation.observe()
        return replace(observation, metadata={"vitals": {"health": self.health, "food": 20}})

    def validate(self, action, before):
        pass

    def execute(self, action, before):
        self.executed += 1
        x, y, z = self.simulation.reading.position
        self.simulation.reading = replace(self.simulation.reading, position=(x + self.move, y, z))
        self.health -= self.damage

    def effect_proven(self, action, before, after):
        self.proofs.append(action.label)
        if self.proof_fails:
            raise Uncertain("Effet non prouvé par le backend.")


class EngineRecoilTests(unittest.TestCase):
    def build(self, **options):
        self.simulation = Simulation(CONFIG, "normal", lambda: False)
        self.backend = RecoilBackend(self.simulation, **options)
        self.engine = Engine(CONFIG, self.backend)
        return self.engine

    def propose(self, name, args):
        return self.engine.propose(name, args, self.engine.observe(), internal=True)

    def test_attack_tolerates_recoil_within_the_bound(self):
        self.build(move=2.0)
        result = self.propose("attack_entity", {"entity": "minecraft:zombie"})
        self.assertEqual(result["status"], "confirmed", result)
        self.build(move=RECOIL_MAX + 0.5)
        result = self.propose("attack_entity", {"entity": "minecraft:zombie"})
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"), result)

    def test_fight_damage_is_never_pending(self):
        self.build(move=1.0, damage=6)
        result = self.propose("fight_entity", {"entity": "minecraft:zombie"})
        self.assertEqual(result["status"], "confirmed", result)
        self.assertNotIn("damage", result)
        self.assertIsNone(self.engine.pending)

    def test_damage_without_recoil_reconciles_as_before(self):
        self.build(damage=4)
        result = self.propose("select_hotbar", {"slot": 2})
        self.assertEqual((result["status"], result["damage"]), ("uncertain", {"health_before": 20,
                                                                              "health_after": 16}), result)
        reconciled = self.engine.reconcile()
        self.assertEqual(reconciled["status"], "confirmed", reconciled)
        self.assertIsNone(self.engine.pending_damage)

    def test_damage_with_recoil_is_reconciled_by_the_backend_proof(self):
        self.build(move=1.5, damage=4)
        result = self.propose("select_hotbar", {"slot": 2})
        self.assertEqual(result["status"], "uncertain", result)
        self.assertEqual(result["damage"], {"health_before": 20, "health_after": 16})  # champ additif S6
        self.assertIsNotNone(self.engine.pending_damage)
        proofs = len(self.backend.proofs)
        reconciled = self.engine.reconcile()
        self.assertEqual(reconciled["status"], "confirmed", reconciled)
        self.assertEqual(len(self.backend.proofs), proofs + 1)  # effet propre vérifié par le backend
        self.assertEqual(self.backend.executed, 1)  # jamais de renvoi

    def test_backend_proof_still_required_after_recoil(self):
        self.build(move=1.5, damage=4, proof_fails=True)
        self.propose("select_hotbar", {"slot": 2})
        reconciled = self.engine.reconcile()
        self.assertNotEqual(reconciled["status"], "confirmed")
        self.assertIsNotNone(self.engine.pending)

    def test_recoil_beyond_the_bound_stays_uncertain(self):
        self.build(move=RECOIL_MAX + 1.0, damage=4)
        self.propose("select_hotbar", {"slot": 2})
        reconciled = self.engine.reconcile()
        self.assertNotEqual(reconciled["status"], "confirmed")
        self.assertIsNotNone(self.engine.pending)

    def test_motion_without_damage_is_not_relaxed(self):
        self.build(move=1.5)
        result = self.propose("select_hotbar", {"slot": 2})
        self.assertEqual(result["status"], "uncertain", result)
        self.assertNotIn("damage", result)
        reconciled = self.engine.reconcile()
        self.assertNotEqual(reconciled["status"], "confirmed")

    def test_a_walk_that_missed_its_end_is_closed_as_failed_where_the_player_stands(self):
        """Vu en jeu : un tronçon fini à 0,6 bloc du but bloquait toute la suite."""
        self.build(move=1.5)
        self.assertEqual(self.propose("walk_segment", {"to": [100, 104]})["status"], "uncertain")
        reconciled = self.engine.reconcile()
        self.assertEqual((reconciled["status"], reconciled["effect"]), ("failed", "known"))
        self.assertIsNone(self.engine.pending)

    def test_a_walk_is_not_closed_after_a_fall_a_damage_or_while_moving(self):
        def fall(reading):
            x, y, z = reading.position
            return replace(reading, position=(x, y - 2, z))
        cases = (("chute", {}, fall), ("dégât", {"damage": 4}, None),
                 ("mouvement", {}, lambda reading: replace(reading, stationary=False)))
        for name, options, change in cases:
            with self.subTest(name):
                self.build(move=1.5, **options)
                self.propose("walk_segment", {"to": [100, 104]})
                if change is not None:
                    self.simulation.reading = change(self.simulation.reading)
                self.assertEqual(self.engine.reconcile()["status"], "uncertain")
                self.assertIsNotNone(self.engine.pending)

    def test_walk_segment_is_never_relaxed(self):
        self.build(move=1.5, damage=4)
        self.propose("walk_segment", {"to": [100, 104]})
        self.assertIsNotNone(self.engine.pending)
        reconciled = self.engine.reconcile()
        self.assertNotEqual(reconciled["status"], "confirmed")  # le déplacement est l'effet : jamais assoupli


def observation(position=CONFIG.zone.origin, *, screen="jeu", dimension=None, target=None, tick=1, yaw=0.0):
    simulation = Simulation(CONFIG, "normal", lambda: False)
    simulation.reading = replace(simulation.reading, position=position, screen=screen, target=target, yaw=yaw,
                                 dimension=dimension or CONFIG.dimension)
    simulation.tick = tick - 1
    return simulation.observe()


def moved(distance):
    x, y, z = CONFIG.zone.origin
    return (x + distance, y, z)


class VerifyObservedTests(unittest.TestCase):
    def test_place_block_without_damage_keeps_its_checks(self):
        action = Action("place_block", target=(101, 65, 101), item="minecraft:dirt")
        before = observation(target=(101, 65, 101))
        after = observation(moved(1.0), target=(101, 65, 101), tick=2)
        with self.assertRaises(Uncertain):
            verify_observed(CONFIG, before, after, action)
        verify_observed(CONFIG, before, after, action, recoil=True)  # dégât : recul toléré, bloc visé exigé
        with self.assertRaises(Uncertain):
            verify_observed(CONFIG, before, observation(moved(1.0), target=(102, 65, 101), tick=2), action,
                            recoil=True)

    def test_break_block_and_walk_keep_their_checks_without_damage(self):
        before, after = observation(), observation(moved(0.5), tick=2)
        with self.assertRaises(Uncertain):
            verify_observed(CONFIG, before, after, Action("break_block", target=(101, 65, 101), item="minecraft:dirt"))
        with self.assertRaises(Uncertain):
            verify_observed(CONFIG, before, after, Action("walk", seconds=0.1, keys=("w",)))

    def test_recoil_needs_game_view_and_same_dimension(self):
        action = Action("attack_entity", item="minecraft:zombie")
        verify_observed(CONFIG, observation(), observation(moved(2.0), tick=2, yaw=30.0), action)  # caméra libre
        with self.assertRaises(Uncertain):
            verify_observed(CONFIG, observation(), observation(moved(2.0), tick=2, screen="coffre"), action)
        before = observation()
        after = replace(observation(moved(1.0), tick=2),
                        reading=replace(observation(moved(1.0), tick=2).reading, dimension="minecraft:the_nether"))
        with self.assertRaises(Uncertain):
            verify_observed(replace(CONFIG, dimension="minecraft:the_nether"), before, after, action)


class BreakRecoilProofTests(unittest.TestCase):
    """``ScreenControl.effect_proven`` de ``break_block`` après un recul : seul un résultat déjà jugé pendant l'appui
    est accepté (« le bloc n'est plus visé » ne prouve plus rien quand le joueur a bougé)."""

    def holder(self, last_break):
        calls = []
        holder = SimpleNamespace(last_break=last_break, calls=calls)
        holder._recoiled = lambda before, after: ScreenControl._recoiled(holder, before, after)
        holder._break_proven = lambda action, after: calls.append(action.label)
        return holder

    def test_unjudged_break_is_not_proven_after_recoil(self):
        action = Action("break_block", target=(101, 65, 101), item="minecraft:dirt")
        before, after = observation(), observation(moved(1.0), tick=2)
        holder = self.holder(None)
        with self.assertRaises(Uncertain):
            ScreenControl.effect_proven(holder, action, before, after)
        self.assertEqual(holder.calls, [])
        judged = self.holder(SimpleNamespace(status="broken"))
        ScreenControl.effect_proven(judged, action, before, after)
        self.assertEqual(judged.calls, ["break_block"])
        still = self.holder(None)
        ScreenControl.effect_proven(still, action, before, observation(tick=2))  # sans recul : chemin inchangé
        self.assertEqual(still.calls, ["break_block"])


if __name__ == "__main__":
    unittest.main()
