"""Retours de la manageuse après 10.62 (ajouts additifs du protocole v1, 2026-12-15) : code ``focus_lost``,
premier plan dans ``context``, décision et durée d'inférence de l'agent local, ``transfer_status`` nul, critère
d'inventaire d'un coffre refermé, ``cursor_empty`` en vue de jeu. Niveau de preuve : simulation."""

import io
import json
import sys
import time
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.engine import Engine
from minecraftia.manager import ManagedSession
from minecraftia.mcp import tool_result, tools_for
from minecraftia.memory import WorldMemory
from minecraftia.protocol import serve
from minecraftia.simulation import ITEM, make_simulation
from minecraftia.state import Config, FocusLost, Uncertain

CHEST = [102, 65, 100]
SUB_MISSION = [{"name": "target", "args": {"target": CHEST}}, {"name": "open", "args": {}},
               {"name": "transfer_exact", "args": {"direction": "take", "item": ITEM, "quantity": 12}},
               {"name": "close", "args": {}}]
INVENTORY = {"id": "stock", "kind": "inventory", "owner": "chest", "chest": CHEST, "item": ITEM,
             "min": 0, "max": 0}


def follower():
    agent = Mock()
    agent.decide.side_effect = lambda objective, state, caps: {"kind": "action",
                                                                 **objective["permitted_actions"][0]}
    return agent


class Base(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.database = Path(folder.name) / "worlds.sqlite3"
        self.config = Config.load(ROOT / "config.example.json")

    def session(self, agent=None, backend=None):
        backend = backend or make_simulation(self.config, "normal")
        self.engine = Engine(self.config, backend)
        return ManagedSession(self.engine, WorldMemory(self.database), "test", "simulation", agent)

    def with_focus(self, backend, focused):
        """Simulation dont les observations publient ``metadata.focused`` (comme les backends écran et Forge)."""
        original = backend.observe
        backend.observe = lambda: replace(original(), metadata={"focused": focused[0]})


class FocusLostTests(Base):
    def lost(self, session, *, observe=False):
        backend = self.engine.backend
        error = FocusLost("La fenêtre du client n'est plus au premier plan.")
        return patch.object(backend, "observe" if observe else "guard", side_effect=error)

    def reference(self, session):
        observation = session.state()["observation"]
        return {key: observation[key] for key in ("session_id", "tick")}

    def test_the_code_is_stable_on_every_tool_that_reaches_the_window(self):
        session = self.session(agent=follower())
        session.mission_create("m", "Repérer", None)
        ref = self.reference(session)
        action = {"name": "target", "args": {"target": CHEST}}
        with self.lost(session):  # garde du backend refusée avant toute entrée
            for result in (session.execute("a", action, ref), session.mission_execute("m", "b", action, ref)):
                self.assertEqual((result["result"]["status"], result["result"]["code"]), ("refused", "focus_lost"))
        with self.lost(session, observe=True):
            for call in (session.state, lambda: session.delegate("m", "d", "Viser", action),
                         lambda: session.delegate("m", "e", "Viser", {"steps": [action]})["steps"][0]):
                try:
                    outcome = call()
                except FocusLost as error:
                    self.assertEqual(error.code, "focus_lost")
                else:  # étapes d'une sous-mission : refus avec code, rien d'enregistré
                    self.assertEqual((outcome["status"], outcome["code"]), ("refused", "focus_lost"))

    def test_json_and_mcp_errors_carry_the_code_and_other_errors_do_not(self):
        session = self.session(agent=follower())
        out = io.StringIO()
        lines = [json.dumps({"version": 1, "op": "state"}) + "\n", json.dumps({"version": 1, "op": "nope"}) + "\n"]
        with self.lost(session, observe=True):
            serve(self.engine, iter(lines), out, None, session)
        first, second = (json.loads(line) for line in out.getvalue().splitlines())
        self.assertEqual(first["error"]["code"], "focus_lost")
        self.assertIn("premier plan", first["error"]["message"])
        self.assertEqual(second["error"], {"message": "Opération inconnue."})  # inchangé
        tools = tools_for(self.engine, None, session)
        with self.lost(session, observe=True):
            reply = tool_result(self.engine, None, tools, {"name": "minecraftia_state", "arguments": {}}, session)
        self.assertTrue(reply["result"]["isError"])
        self.assertEqual(reply["result"]["structuredContent"]["error"]["code"], "focus_lost")
        self.assertIn("premier plan", reply["result"]["content"][0]["text"])
        other = tool_result(self.engine, None, tools, {"name": "minecraftia_state", "arguments": {"x": 1}}, session)
        self.assertNotIn("structuredContent", other["result"])

    def test_context_reports_the_foreground_only_when_the_backend_says_it(self):
        self.assertNotIn("foreground", self.session().context())  # simulation : clé absente, réponse inchangée
        focused = [True]
        backend = make_simulation(self.config, "normal")
        self.with_focus(backend, focused)
        session = self.session(backend=backend)
        # Depuis 2026-12-15 (suivi 10.63), ``context`` lit l'écran s'il n'a rien vu : présent dès le premier appel.
        self.assertTrue(session.context()["foreground"]["ok"])
        session.state()
        self.assertEqual({k: session.context()["foreground"][k] for k in ("ok", "source")},
                         {"ok": True, "source": "observation"})
        focused[0] = False
        session.state()
        self.assertFalse(session.context()["foreground"]["ok"])

    def test_a_refusal_is_reported_by_context_until_a_newer_reading(self):
        backend = make_simulation(self.config, "normal")
        self.with_focus(backend, [True])
        session = self.session(backend=backend)
        session.state()
        with self.lost(session, observe=True):
            with self.assertRaises(FocusLost):
                session.state()
        foreground = session.context()["foreground"]
        self.assertEqual((foreground["ok"], foreground["source"]), (False, "refusal"))
        time.sleep(0.05)  # résolution de l'horloge monotone de Windows
        session.state()  # le premier plan est revenu : lecture plus récente que le refus
        self.assertEqual(session.context()["foreground"]["source"], "observation")
        self.assertTrue(session.context()["foreground"]["ok"])

    def test_an_effect_that_may_have_happened_is_never_relabelled_focus_lost(self):
        session = self.session()
        ref = self.reference(session)
        action = {"name": "target", "args": {"target": CHEST}}
        with patch.object(self.engine, "confirm", side_effect=FocusLost("perdu après l'entrée")):
            result = session.execute("t", action, ref)["result"]
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"))


class MissionStatusTests(Base):
    def test_a_mission_without_transfer_has_a_null_transfer_status(self):
        session = self.session()
        session.mission_create("libre", "Repérer le coffre", None)
        status = session.mission_status("libre")
        self.assertIn("transfer_status", status)
        self.assertIsNone(status["transfer_status"])
        transfer = json.loads((ROOT / "missions/transfer.example.json").read_text())
        session.mission_create("coffres", "Déposer", transfer)
        self.assertEqual(session.mission_status("coffres")["transfer_status"], "in_progress")

    def test_the_local_decision_and_inference_time_are_kept_with_the_request(self):
        agent = follower()
        inner = agent.decide.side_effect

        def slow(*args):
            time.sleep(0.05)
            return inner(*args)

        agent.decide.side_effect = slow
        session = self.session(agent=agent)
        session.mission_create("m", "Viser", None)
        action = {"name": "target", "args": {"target": CHEST}}
        record = session.delegate("m", "viser", "Viser le coffre", action)
        stored = record["result"]["local_agent"]
        self.assertEqual(stored["decision"], {"kind": "action", **action})
        self.assertGreaterEqual(stored["inference_seconds"], 0.03)
        self.assertLess(stored["inference_seconds"], 5)
        status = session.mission_status("m")
        self.assertEqual(status["requests"][0]["local_agent"], stored)
        self.assertEqual(session.request_status("viser")["result"]["local_agent"], stored)  # durable
        self.assertEqual(session.delegate("m", "viser", "Viser le coffre", action), record)  # rejeu : relu

    def test_an_abstention_keeps_its_decision_and_old_requests_have_none(self):
        agent = Mock()
        agent.decide.return_value = {"kind": "no_decision", "reason": "Rien de sûr."}
        session = self.session(agent=agent)
        session.mission_create("m", "Viser", None)
        refused = session.delegate("m", "abstention", "Viser", {"name": "close", "args": {}})
        self.assertEqual(refused["result"]["status"], "refused")
        self.assertEqual(refused["result"]["local_agent"]["decision"], agent.decide.return_value)
        # Requête enregistrée avant cet ajout : même forme qu'avant, sans la clé, toujours lisible.
        observation = self.engine.latest
        session.memory.begin(*session.scope, "ancienne", {"op": "delegate", "mission_id": "m"},
                             session_id=observation.session_id)
        session.memory.finish(*session.scope, "ancienne", {"status": "refused", "reason": "ancien", "action": None,
                                                           "role": None, "stage": 0})
        requests = {r["request_id"]: r for r in session.mission_status("m")["requests"]}
        self.assertIsNone(requests["ancienne"]["local_agent"])
        self.assertIsNotNone(requests["abstention"]["local_agent"])

    def test_reconciling_keeps_the_local_decision(self):
        session = self.session(agent=follower())
        session.mission_create("m", "Viser", None)
        action = {"name": "target", "args": {"target": CHEST}}
        with patch.object(self.engine, "confirm", side_effect=Uncertain("Observation indisponible")):
            self.assertEqual(session.delegate("m", "viser", "Viser", action)["status"], "uncertain")
        decision = session.request_status("viser")["result"]["local_agent"]
        self.assertEqual(session.request_reconcile("viser")["result"]["local_agent"], decision)


class ChestAfterClosingTests(Base):
    def prepare(self, criteria=None):
        """Ouvre le coffre, y prend les 12 lingots et le referme (sous-mission déléguée) : coffre vide ensuite."""
        session = self.session(agent=follower())
        session.mission_create("m", "Vider le coffre", None)
        result = session.delegate("m", "sous", "Vider le coffre", {"steps": SUB_MISSION})
        self.assertEqual(result["status"], "confirmed")
        self.assertIsNone(session.engine.latest.open_chest)
        session.mission_define("m", 1, criteria or [INVENTORY])
        return session

    def check(self, session):
        return session.mission_verify("m", 1)["verification"]["checks"][0]

    def test_the_last_confirmed_reading_proves_the_content_after_closing(self):
        session = self.prepare()
        with patch.object(self.engine.backend, "execute") as sender:
            check = self.check(session)
            sender.assert_not_called()  # jamais d'entrée pour vérifier
        self.assertEqual(check["status"], "confirmed")
        evidence = check["evidence"]
        self.assertEqual((evidence["evidence"], evidence["request_id"], evidence["count"]),
                         ("last_container_reading", "sous#3", 0))
        self.assertEqual(evidence["session_id"], self.engine.latest.session_id)
        self.assertIsInstance(evidence["read_at"], float)
        self.assertGreaterEqual(evidence["age_seconds"], 0)
        unmet = {**INVENTORY, "min": 1, "max": None}
        session.mission_define("m", 2, [unmet])
        self.assertEqual(session.mission_verify("m", 2)["verification"]["checks"][0]["status"], "unmet")

    def test_an_open_chest_still_uses_the_live_reading(self):
        session = self.prepare()
        for number, action in ((1, SUB_MISSION[1]),):  # rouvrir : la lecture courante prime
            ref = {k: session.state()["observation"][k] for k in ("session_id", "tick")}
            self.assertEqual(session.execute(f"reopen-{number}", action, ref)["result"]["status"], "confirmed")
        evidence = self.check(session)["evidence"]
        self.assertEqual(evidence["evidence"], "current_reading")
        self.assertEqual(evidence["tick"], self.engine.latest.tick)

    def test_a_later_modifying_action_makes_the_reading_unusable(self):
        session = self.prepare()
        observation = self.engine.latest
        session.memory.begin(*session.scope, "plus-tard", {"op": "execute"}, session_id=observation.session_id)
        session.memory.finish(*session.scope, "plus-tard", {
            "status": "confirmed", "action": {"name": "transfer_exact", "args": {}}, "role": None, "stage": 0,
            "observation": observation.public()})
        check = self.check(session)
        self.assertEqual(check["status"], "unavailable")
        self.assertIn("plus-tard", check["reason"])

    def test_a_pending_wait_or_an_unknown_effect_is_never_a_proof(self):
        session = self.prepare()
        observation = self.engine.latest
        session.memory.begin(*session.scope, "attente", {"op": "execute"}, session_id=observation.session_id)
        with self.assertRaises(Uncertain):
            session.last_chest_reading(observation, CHEST)  # attente en suspens
        session.memory.finish(*session.scope, "attente", {"status": "unknown", "action": None, "role": None,
                                                          "stage": 0})
        with self.assertRaises(Uncertain):
            session.last_chest_reading(observation, CHEST)  # effet inconnu
        self.assertEqual(self.check(session)["status"], "unavailable")

    def test_a_refused_request_after_the_reading_does_not_matter(self):
        session = self.prepare()
        observation = self.engine.latest
        session.memory.begin(*session.scope, "refus", {"op": "execute"}, session_id=observation.session_id)
        session.memory.finish(*session.scope, "refus", {"status": "refused", "reason": "x", "action": None,
                                                        "role": None, "stage": 0})
        self.assertEqual(self.check(session)["status"], "confirmed")

    def test_another_session_or_another_chest_or_dimension_has_no_reading(self):
        session = self.prepare()
        other = self.session()  # nouvelle session d'observation, même mémoire
        other.mission_define("m", 2, [INVENTORY])
        check = other.mission_verify("m", 2)["verification"]["checks"][0]
        self.assertEqual(check["status"], "unavailable")
        self.assertIn("aucune lecture antérieure", check["reason"])
        with self.assertRaises(Uncertain):
            session.last_chest_reading(self.engine.latest, [106, 65, 100])
        elsewhere = ManagedSession(session.engine, WorldMemory(self.database), "test", "simulation")
        elsewhere.dimension = "minecraft:the_nether"
        with self.assertRaises(Uncertain):
            elsewhere.last_chest_reading(self.engine.latest, CHEST)


class CursorTests(Base):
    def test_the_cursor_is_not_applicable_in_game_view_and_known_in_a_menu(self):
        session = self.session()
        self.assertIsNone(session.state()["observation"]["cursor_empty"])
        self.assertTrue(self.engine.latest.cursor_empty)  # valeur interne inchangée : aucune garde affaiblie
        action = [{"name": "target", "args": {"target": CHEST}}, {"name": "open", "args": {}}]
        for number, step in enumerate(action):
            ref = {k: session.state()["observation"][k] for k in ("session_id", "tick")}
            session.execute(f"s{number}", step, ref)
        self.assertEqual(session.state()["observation"]["reading"]["screen"], "coffre")
        self.assertIs(session.state()["observation"]["cursor_empty"], True)


if __name__ == "__main__":
    unittest.main()
