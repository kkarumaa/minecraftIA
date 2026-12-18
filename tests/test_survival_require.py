"""Interrupteur QS2 (docs/monde-survie.md) : ``survival.require_vitals`` et ``survival.difficulty``. Santé ou faim
inconnues ⇒ motif ``vitals_unknown`` seulement si l'interrupteur est actif hors Paisible ; sous un menu, dernière
lecture en vue de jeu de moins de ``vitals_max_age`` s. Défaut : comportement antérieur. Simulation seulement."""

import json
import sys
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from manager_support import SUB_MISSION, ManagerCase, follower
from minecraftia.goals import NO_CLOSE_REASONS, GoalRun, Outcome, _Stop
from minecraftia.simulation import make_simulation
from minecraftia.state import Config, Uncertain, load_survival
from minecraftia.survival import (
    DEFAULT_SURVIVAL,
    SurvivalLimits,
    VitalsMemory,
    parse_survival,
    survival_stop,
    vitals_memory,
)

CHEST = SUB_MISSION[0]["args"]["target"]
EASY = SurvivalLimits(require_vitals=True, difficulty="easy")


def obs(screen="jeu", at=100.0, **vitals):
    """Observation simulée : écran lu, instant de capture et constantes (absentes si aucune n'est donnée)."""
    return SimpleNamespace(reading=SimpleNamespace(screen=screen), captured_at=at,
                           metadata={"vitals": vitals} if vitals else {})


class ParseTests(unittest.TestCase):
    def test_defaults_are_unchanged(self):
        for data in ({}, {"survival": {}}, {"survival": {"min_health": 12, "min_food": 6}}):
            with self.subTest(data=data):
                limits = parse_survival(data)
                self.assertEqual(limits, DEFAULT_SURVIVAL)
                self.assertFalse(limits.require_vitals)
                self.assertIsNone(limits.difficulty)
                self.assertEqual(limits.vitals_max_age, 10.0)
                self.assertFalse(limits.requires_vitals)
                self.assertEqual(limits.to_dict(), {"min_health": 12, "min_food": 6, "on_damage": "stop"})

    def test_new_keys_are_read(self):
        limits = parse_survival({"survival": {"require_vitals": True, "difficulty": "easy", "vitals_max_age": 4}})
        self.assertEqual((limits.require_vitals, limits.difficulty, limits.vitals_max_age), (True, "easy", 4.0))
        self.assertTrue(limits.requires_vitals)
        self.assertEqual(limits.to_dict()["difficulty"], "easy")
        for difficulty, required in (("peaceful", False), ("normal", True), ("hard", True)):
            parsed = parse_survival({"survival": {"require_vitals": True, "difficulty": difficulty}})
            self.assertEqual(parsed.requires_vitals, required, difficulty)
        unknown = parse_survival({"survival": {"require_vitals": True}})  # difficulté absente : inconnue
        self.assertTrue(unknown.requires_vitals)
        self.assertFalse(parse_survival({"survival": {"difficulty": "hard"}}).requires_vitals)

    def test_invalid_values_refuse_the_configuration(self):
        for value in ({"require_vitals": 1}, {"require_vitals": "true"}, {"require_vitals": None},
                      {"difficulty": "Easy"}, {"difficulty": None}, {"difficulty": 1}, {"difficulty": "hardcore"},
                      {"vitals_max_age": 0}, {"vitals_max_age": -1}, {"vitals_max_age": 61},
                      {"vitals_max_age": True}, {"vitals_max_age": "10"}, {"vitals_max_age": float("nan")},
                      {"vitals_max_age": float("inf")}, {"require_vital": True}):
            with self.subTest(value=value), self.assertRaises(Uncertain):
                parse_survival({"survival": value})

    def test_config_load_validates_and_asdict_is_unchanged(self):
        base = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps(base), encoding="utf-8")
            plain = asdict(Config.load(path))
            path.write_text(json.dumps({**base, "survival": {"require_vitals": True, "difficulty": "easy"}}),
                            encoding="utf-8")
            self.assertEqual(asdict(Config.load(path)), plain)
            self.assertTrue(load_survival(path).requires_vitals)
            path.write_text(json.dumps({**base, "survival": {"difficulty": "facile"}}), encoding="utf-8")
            with self.assertRaises(Uncertain):
                Config.load(path)
            with self.assertRaises(Uncertain):
                load_survival(path)


class StopTests(unittest.TestCase):
    def test_default_ignores_unknown_values_and_memory(self):
        memory = VitalsMemory()
        for observation in (None, obs(), obs(health=None, food=None), obs("coffre")):
            with self.subTest(observation=observation):
                self.assertIsNone(survival_stop(observation, DEFAULT_SURVIVAL, memory))
        self.assertIsNone(memory.vitals)  # interrupteur inactif : rien n'est retenu
        peaceful = SurvivalLimits(require_vitals=True, difficulty="peaceful")
        self.assertIsNone(survival_stop(obs(), peaceful, memory))
        self.assertEqual(survival_stop(obs(health=10, food=20), peaceful)["reason"], "low_health")
        self.assertNotIn("require_vitals", survival_stop(obs(health=10, food=20)))

    def test_unknown_health_or_food_in_easy_gives_vitals_unknown(self):
        for vitals, unknown in (({}, ["health", "food"]), ({"health": 20}, ["food"]), ({"food": 20}, ["health"]),
                                ({"health": None, "food": 20}, ["health"]), ({"health": 20, "food": -1}, ["food"])):
            with self.subTest(vitals=vitals):
                stop = survival_stop(obs(**vitals) if vitals else obs(), EASY, VitalsMemory())
                self.assertEqual(stop["reason"], "vitals_unknown")
                self.assertEqual(stop["unknown"], unknown)
                self.assertEqual(stop["source"], "observation")
                self.assertTrue(stop["require_vitals"])
        self.assertEqual(survival_stop(None, EASY)["reason"], "vitals_unknown")

    def test_known_values_use_the_usual_thresholds(self):
        self.assertIsNone(survival_stop(obs(health=12, food=6), EASY))
        self.assertEqual(survival_stop(obs(health=11, food=20), EASY)["reason"], "low_health")
        self.assertEqual(survival_stop(obs(health=20, food=5), EASY)["reason"], "low_food")
        low = survival_stop(obs(health=8), EASY)  # seuil franchi prioritaire sur l'inconnu
        self.assertEqual((low["reason"], low["unknown"]), ("low_health", ["food"]))

    def test_under_a_menu_the_recent_game_view_reading_is_used(self):
        memory = VitalsMemory()
        self.assertIsNone(survival_stop(obs(at=100.0, health=20, food=20), EASY, memory))
        self.assertIsNone(survival_stop(obs("coffre", at=109.0), EASY, memory))  # 9 s < 10 s
        stale = survival_stop(obs("coffre", at=110.5), EASY, memory)
        self.assertEqual((stale["reason"], stale["source"]), ("vitals_unknown", "none"))
        survival_stop(obs(at=120.0, health=10, food=20), EASY, memory)
        low = survival_stop(obs("coffre", at=121.0), EASY, memory)
        self.assertEqual((low["reason"], low["source"], low["age_seconds"]), ("low_health", "memory", 1.0))
        short = SurvivalLimits(require_vitals=True, vitals_max_age=0.5)
        self.assertEqual(survival_stop(obs("coffre", at=121.0), short, memory)["reason"], "vitals_unknown")

    def test_memory_keeps_the_latest_game_view_reading_even_unreadable(self):
        memory = VitalsMemory()
        memory.note(obs(at=100.0, health=20, food=20))
        memory.note(obs(at=101.0))  # vue de jeu illisible plus récente : remplace
        self.assertEqual(memory.recall(obs("coffre", at=102.0), 10), ({"health": None, "food": None,
                                                                         "max_health": None}, 1.0))
        memory.note(obs(at=99.0, health=20, food=20))  # plus ancienne : ignorée
        memory.note(obs("coffre", at=103.0))  # menu : ignoré
        self.assertEqual(memory.at, 101.0)
        self.assertEqual(memory.recall(obs("coffre", at=100.0), 10), (None, None))  # horloge à rebours
        self.assertEqual(memory.recall(SimpleNamespace(reading=None), 10), (None, None))
        self.assertEqual(survival_stop(obs("coffre", at=102.0), EASY, memory)["source"], "memory")

    def test_memory_is_attached_to_the_engine(self):
        engine = SimpleNamespace()
        self.assertIs(vitals_memory(engine), vitals_memory(engine))
        self.assertIsInstance(vitals_memory(object()), VitalsMemory)  # attribut refusé : mémoire locale


class GoalEnv:
    def __init__(self, latest=None, survival=None):
        self.engine = SimpleNamespace(latest=latest, last_damage=None, survival=survival)
        self.proposed = []
        self.config = SimpleNamespace(bed=None)

    def now(self):
        return 0.0

    def propose(self, name, args):
        self.proposed.append(name)
        return Outcome("confirmed")

    def observe(self):
        return SimpleNamespace(reading=SimpleNamespace(screen="jeu"), menu_kind=None)


class OneStep(GoalRun):
    first_step = "target"

    def _start(self):
        self.act(self.first_step, {"target": CHEST} if self.first_step == "target" else {})
        self.phase = "done"

    def _done(self):
        raise _Stop("succeeded", "done")


class CloseStep(OneStep):
    first_step = "close"


class GoalTests(unittest.TestCase):
    def test_default_lets_unknown_values_run(self):
        env = GoalEnv(latest=obs("coffre"))
        self.assertEqual(OneStep(None, env).run().status, "succeeded")
        self.assertEqual(env.proposed, ["target"])

    def test_switch_on_in_easy_blocks_before_any_step(self):
        env = GoalEnv(latest=obs(health=20), survival=EASY)
        report = OneStep(None, env).run()
        self.assertEqual((report.status, report.reason), ("blocked", "vitals_unknown"))
        self.assertEqual(env.proposed, [])
        self.assertEqual(report.actions_used, 0)
        self.assertIn("vitals_unknown", NO_CLOSE_REASONS)
        self.assertEqual(report.evidence["unknown"], ["food"])
        self.assertEqual(report.evidence["survival"]["difficulty"], "easy")

    def test_peaceful_and_known_values(self):
        peaceful = GoalEnv(latest=obs(), survival=SurvivalLimits(require_vitals=True, difficulty="peaceful"))
        self.assertEqual(OneStep(None, peaceful).run().status, "succeeded")
        known = GoalEnv(latest=obs(health=20, food=20), survival=EASY)
        self.assertEqual(OneStep(None, known).run().status, "succeeded")
        low = OneStep(None, GoalEnv(latest=obs(health=20, food=2), survival=EASY)).run()
        self.assertEqual(low.reason, "low_food")

    def test_memory_under_a_menu_and_close_never_held(self):
        engine_env = GoalEnv(latest=obs(at=100.0, health=20, food=20), survival=EASY)
        self.assertEqual(OneStep(None, engine_env).run().status, "succeeded")  # lecture retenue sur le moteur
        engine_env.engine.latest = obs("coffre", at=105.0)
        self.assertEqual(OneStep(None, engine_env).run().status, "succeeded")
        engine_env.engine.latest = obs("coffre", at=111.0)
        self.assertEqual(OneStep(None, engine_env).run().reason, "vitals_unknown")
        closing = CloseStep(None, engine_env).run()
        self.assertEqual(closing.status, "succeeded")
        self.assertEqual(engine_env.proposed[-1], "close")


def menu_vitals(backend, vitals):
    """Simulation qui publie ``metadata.vitals`` en vue de jeu seulement (HUD caché sous un menu)."""
    observe = backend.observe

    def observed():
        state = observe()
        return replace(state, metadata={"vitals": dict(vitals)}) if vitals and state.reading.screen == "jeu" \
            else state
    backend.observe = observed
    return backend


class DelegatedStepsTests(ManagerCase):
    def session(self, vitals, limits):
        session = self.new_session(menu_vitals(make_simulation(self.config, "normal"), vitals), follower())
        self.engine.survival = limits
        session.mission_create("collecte", "Prendre les lingots", None)
        return session

    def test_default_unknown_values_let_the_steps_run(self):
        session = self.session({}, None)
        result = session.delegate("collecte", "sous", "Prendre", {"steps": SUB_MISSION})
        self.assertEqual(result["status"], "confirmed", result)
        self.assertNotIn("reason", result)

    def test_switch_on_refuses_the_step_before_any_input(self):
        session = self.session({}, EASY)
        with patch.object(self.engine.backend, "execute") as sender:
            result = session.delegate("collecte", "sous", "Prendre", {"steps": SUB_MISSION[:2]})
            sender.assert_not_called()
        self.assertEqual((result["status"], result["completed"], result["reason"]),
                         ("refused", 0, "vitals_unknown"))
        self.assertEqual(result["steps"][0]["code"], "vitals_unknown")
        self.assertIn("vitals_unknown", result["steps"][0]["reason"])

    def test_peaceful_lets_unknown_values_run(self):
        session = self.session({}, SurvivalLimits(require_vitals=True, difficulty="peaceful"))
        result = session.delegate("collecte", "sous", "Prendre", {"steps": SUB_MISSION})
        self.assertEqual(result["status"], "confirmed", result)

    def test_recent_reading_carries_under_the_chest_menu(self):
        session = self.session({"health": 20, "food": 20}, EASY)
        result = session.delegate("collecte", "sous", "Prendre", {"steps": SUB_MISSION})
        self.assertEqual(result["status"], "confirmed", result)

    def test_stale_reading_under_the_menu_and_close_only_step(self):
        session = self.session({"health": 20, "food": 20}, EASY)
        opened = session.delegate("collecte", "ouvrir", "Ouvrir", {"steps": SUB_MISSION[:2]})
        self.assertEqual(opened["status"], "confirmed", opened)
        vitals_memory(self.engine).at -= 60  # dernière lecture en vue de jeu vieillie au-delà de 10 s
        result = session.delegate("collecte", "sous", "Prendre", {"steps": SUB_MISSION[2:3]})
        self.assertEqual((result["completed"], result["reason"]), (0, "vitals_unknown"), result)
        self.assertEqual(result["steps"][0]["code"], "vitals_unknown")
        plan = [SUB_MISSION[3]]  # menu toujours ouvert : une étape qui ne permet que ``close`` n'est pas retenue
        closed = session.delegate("collecte", "fermer", "Fermer", {"steps": plan})
        self.assertEqual(closed["status"], "confirmed", closed)


if __name__ == "__main__":
    unittest.main()
