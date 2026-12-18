"""Survie côté moteur (docs/monde-survie.md S5, S6) : dégât pendant une action (``Engine``), garde-fous avant chaque
pas d'un but (``GoalRun.act``) et de ``delegate_steps``. Simulation seulement ; constantes vitales simulées selon le
contrat ``Observation.metadata["vitals"]``."""

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from manager_support import SUB_MISSION, ManagerCase, follower
from minecraftia.engine import Engine
from minecraftia.goals import NO_CLOSE_REASONS, GoalRun, Outcome
from minecraftia.simulation import make_simulation
from minecraftia.survival import SurvivalLimits

CHEST = SUB_MISSION[0]["args"]["target"]


def with_vitals(backend, vitals, hurt=None):
    """Simulation qui publie ``metadata.vitals`` (``vitals`` : dictionnaire modifiable ; ``None`` ou vide : absent).
    ``hurt`` : santé imposée pendant la prochaine exécution (dégât subi pendant l'action)."""
    observe, execute = backend.observe, backend.execute

    def observed():
        state = observe()
        return replace(state, metadata={"vitals": dict(vitals)}) if vitals else state

    def executed(action, before):
        execute(action, before)
        if hurt:
            vitals["health"] = hurt.pop()
    backend.observe, backend.execute = observed, executed
    return backend


class DamageTests(ManagerCase):
    def engine_for(self, vitals, hurt=None):
        backend = with_vitals(make_simulation(self.config, "normal"), vitals, hurt)
        self.new_session(backend)
        return self.engine

    def test_a_health_drop_during_a_confirmed_action_makes_it_uncertain_and_pending(self):
        engine = self.engine_for({"health": 20, "food": 20}, hurt=[16])
        result = engine.propose("target", {"target": CHEST}, engine.observe())
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"), result)
        self.assertEqual(result["damage"], {"health_before": 20, "health_after": 16})
        self.assertIn("damage_taken", result["reason"])
        self.assertNotIn("observation", result)
        self.assertIsNotNone(engine.pending)
        self.assertEqual(engine.last_damage, result["damage"])
        with patch.object(engine.backend, "execute") as sender:  # réconciliation : relecture seule, santé ignorée
            reconciled = engine.reconcile()
            sender.assert_not_called()
        self.assertEqual(reconciled["status"], "confirmed", reconciled)
        self.assertIsNone(engine.pending)

    def test_unknown_or_rising_health_changes_nothing(self):
        for vitals, hurt in (({"health": 18}, [20]), ({"food": 10}, None), ({}, None), ({"health": 20}, [None])):
            with self.subTest(vitals=vitals, hurt=hurt):
                engine = self.engine_for(vitals, hurt)
                result = engine.propose("target", {"target": CHEST}, engine.observe())
                self.assertEqual(result["status"], "confirmed", result)
                self.assertNotIn("damage", result)
                self.assertIsNone(engine.last_damage)


class GoalEnv:
    """Environnement de but minimal : moteur simulé (``latest``, ``last_damage``) et pas scriptés."""

    def __init__(self, latest=None, outcome=None, last_damage=None, survival=None):
        self.engine = SimpleNamespace(latest=latest, last_damage=last_damage, survival=survival)
        self.outcome = outcome or Outcome("confirmed")
        self.proposed = []
        self.config = SimpleNamespace(bed=None)

    def now(self):
        return 0.0

    def propose(self, name, args):
        self.proposed.append(name)
        return self.outcome

    def observe(self):
        return SimpleNamespace(reading=SimpleNamespace(screen="jeu"), menu_kind=None)


class OneStep(GoalRun):
    """But d'un seul pas : ``target`` puis fin."""

    def _start(self):
        self.act("target", {"target": CHEST})
        self.phase = "done"

    def _done(self):
        from minecraftia.goals import _Stop
        raise _Stop("succeeded", "done")


def observation(**vitals):
    return SimpleNamespace(metadata={"vitals": vitals})


class GoalGuardTests(unittest.TestCase):
    def run_goal(self, env):
        return OneStep(None, env).run()

    def test_low_health_or_food_blocks_before_any_step(self):
        for vitals, reason in (({"health": 10, "food": 20}, "low_health"), ({"health": 20, "food": 4}, "low_food")):
            with self.subTest(reason=reason):
                env = GoalEnv(latest=observation(**vitals))
                report = self.run_goal(env)
                self.assertEqual((report.status, report.reason), ("blocked", reason))
                self.assertEqual(env.proposed, [])
                self.assertEqual(report.actions_used, 0)
                self.assertIn(reason, NO_CLOSE_REASONS)
                self.assertEqual(report.evidence["survival"], {"min_health": 12, "min_food": 6, "on_damage": "stop"})

    def test_unknown_vitals_or_session_limits_let_the_step_run(self):
        for env in (GoalEnv(), GoalEnv(latest=observation(health=None, food=None)),
                    GoalEnv(latest=SimpleNamespace(metadata=None)),
                    GoalEnv(latest=observation(health=10, food=4), survival=SurvivalLimits(4, 2))):
            with self.subTest(env=env.engine):
                report = self.run_goal(env)
                self.assertEqual(report.status, "succeeded")
                self.assertEqual(env.proposed, ["target"])

    def test_a_step_uncertain_with_damage_stops_with_damage_taken(self):
        damage = {"health_before": 20, "health_after": 14}
        for env in (GoalEnv(outcome=Outcome("uncertain", "dégât", "effect_unverified", {"damage": damage})),
                    GoalEnv(outcome=Outcome("uncertain", "dégât", "effect_unverified"), last_damage=damage)):
            report = self.run_goal(env)
            self.assertEqual((report.status, report.reason), ("uncertain", "damage_taken"))
            self.assertEqual(report.evidence["damage"], damage)
        plain = self.run_goal(GoalEnv(outcome=Outcome("uncertain", "illisible", "effect_unverified")))
        self.assertEqual(plain.reason, "effect_unverified")


class DelegatedStepsTests(ManagerCase):
    def session(self, vitals, hurt=None):
        backend = with_vitals(make_simulation(self.config, "normal"), vitals, hurt)
        session = self.new_session(backend, follower())
        session.mission_create("collecte", "Prendre les lingots", None)
        return session

    def test_low_health_refuses_the_step_before_any_input(self):
        session = self.session({"health": 8, "food": 20})
        with patch.object(self.engine.backend, "execute") as sender:
            result = session.delegate("collecte", "sous", "Prendre", {"steps": SUB_MISSION[:2]})
            sender.assert_not_called()
        self.assertEqual((result["status"], result["completed"], result["reason"]), ("refused", 0, "low_health"))
        self.assertEqual(result["steps"][0]["code"], "low_health")
        self.assertFalse(session._survival_steps)
        single = session.delegate("collecte", "seule", "Viser", SUB_MISSION[0])  # délégation simple : inchangée
        self.assertEqual(single["result"]["status"], "confirmed")

    def test_the_guard_is_checked_before_each_step(self):
        vitals = {"health": 20, "food": 20}
        session = self.session(vitals)
        original = self.engine.backend.execute

        def starve(action, before):
            original(action, before)
            vitals["food"] = 2
        self.engine.backend.execute = starve
        result = session.delegate("collecte", "sous", "Prendre", {"steps": SUB_MISSION[:2]})
        self.assertEqual((result["completed"], result["reason"]), (1, "low_food"))
        self.assertEqual(result["steps"][1]["code"], "low_food")

    def test_a_damaged_step_stops_the_chain_with_damage_taken(self):
        session = self.session({"health": 20, "food": 20}, hurt=[15])
        result = session.delegate("collecte", "sous", "Prendre", {"steps": SUB_MISSION[:2]})
        self.assertEqual((result["status"], result["completed"], result["reason"]), ("uncertain", 0, "damage_taken"))
        self.assertEqual(result["steps"][0]["damage"], {"health_before": 20, "health_after": 15})
        self.assertEqual(len(result["steps"]), 1)


if __name__ == "__main__":
    unittest.main()


class SurvivalWiringTest(unittest.TestCase):
    """``scripts/mc.py`` : ``fighting`` posée sur le contrôleur, seuils ``survival`` repris par le moteur."""

    def test_prepare_and_engine_factory(self):
        import json
        import tempfile
        from argparse import Namespace
        from pathlib import Path

        from cli_support import load_cli
        from minecraftia.survival import DEFAULT_SURVIVAL

        cli = load_cli()

        class Desktop:
            def choose(self, hwnd, criteria):
                return {"hwnd": 1001, "pid": 4242}

        class Control:
            internal = frozenset()

        with tempfile.TemporaryDirectory() as tmp:
            base = json.loads((Path(__file__).resolve().parents[1] / "config.example.json").read_text(encoding="utf-8"))
            base["screen"] = {"instance_dir": tmp}
            for extra, fighting in (({}, False), ({"fighting": {"entities": ["minecraft:zombie"]},
                                                  "survival": {"min_health": 8}}, True)):
                path = Path(tmp) / "config.json"
                path.write_text(json.dumps({**base, **extra}), encoding="utf-8")
                control = Control()
                _, config, _, _ = cli.prepare_screen_control(Namespace(config=path, hwnd=None), desktop=Desktop(),
                                           build=lambda hwnd, _c=control, **options: _c,
                                           make_layout=lambda hwnd: None, reports=Path(tmp) / "reports")
                self.assertEqual(hasattr(control, "fighting"), fighting)
                limits = control.survival_limits
                if extra:
                    self.assertEqual(limits.min_health, 8)
                else:
                    self.assertEqual(limits, DEFAULT_SURVIVAL)
                self.assertIs(Engine(config, control).survival, limits)  # repris par le moteur
