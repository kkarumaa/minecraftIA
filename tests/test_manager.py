import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.engine import Engine
from minecraftia.manager import ManagedSession
from minecraftia.memory import WorldMemory
from minecraftia.simulation import make_simulation
from minecraftia.state import Config, Uncertain


class ManagedSessionTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.database = Path(folder.name) / "worlds.sqlite3"
        self.config = Config.load(ROOT / "config.example.json")
        self.transfer = json.loads((ROOT / "missions/transfer.example.json").read_text())

    def session(self, scenario="normal", agent=None):
        backend = make_simulation(self.config, scenario)
        self.engine = Engine(self.config, backend)
        return ManagedSession(self.engine, WorldMemory(self.database), "test", "simulation", agent)

    def test_exact_transfer_replay_and_reopen(self):
        session = self.session()
        session.mission_create("collecte", "Déposer cinq lingots", self.transfer)
        with patch.object(self.engine.backend, "execute", wraps=self.engine.backend.execute) as sender:
            for step in range(30):
                result = session.mission_advance("collecte", f"step-{step}")
                calls = sender.call_count
                self.assertEqual(result, session.mission_advance("collecte", f"step-{step}"))
                self.assertEqual(calls, sender.call_count)
                if session.mission_status("collecte")["status"] == "confirmed":
                    break
        reopened = self.session()
        status = reopened.mission_status("collecte")
        self.assertEqual((status["status"], status["deposited_confirmed"], status["remaining"]), ("confirmed", 5, 0))
        inventories = reopened.memory.query(*reopened.scope, kind="inventory")
        chests = {tuple(fact["value"]["block"]): fact["value"]["items"]["minecraft:iron_ingot"]
                  for fact in inventories if fact["value"]["owner"] == "chest"}
        self.assertEqual(chests, {(102, 65, 100): 7, (106, 65, 100): 6})

    def test_uncertain_transfer_blocks_retry_across_sessions(self):
        session = self.session("uncertain")
        session.mission_create("collecte", "Déposer cinq lingots", self.transfer)
        for step in range(12):
            request_id = str(step)
            result = session.mission_advance("collecte", request_id)
            if result["status"] == "uncertain":
                break
        self.assertEqual(result["status"], "uncertain")
        self.assertEqual(session.mission_status("collecte")["taken_confirmed"], 0)
        self.assertEqual(session.request_reconcile(request_id)["status"], "uncertain")
        reopened = self.session()
        self.assertEqual(reopened.mission_advance("collecte", request_id), result)
        with self.assertRaises(Uncertain):
            reopened.mission_advance("collecte", "fresh")
        with self.assertRaises(Uncertain):
            reopened.request_reconcile(request_id)

    def test_reconciled_effect_uses_same_durable_request(self):
        session = self.session()
        observation = session.state()["observation"]
        ref = {key: observation[key] for key in ("session_id", "tick")}
        action = {"name": "target", "args": {"target": [102, 65, 100]}}
        with patch.object(self.engine, "confirm", side_effect=Uncertain("Observation indisponible")):
            self.assertEqual(session.execute("target", action, ref)["status"], "uncertain")
        self.assertTrue(session.state()["suspended"])
        with patch.object(self.engine.backend, "execute") as sender:
            result = session.request_reconcile("target")
            self.assertEqual(result["result"]["status"], "confirmed")
            self.assertEqual(session.execute("target", action, ref), result)
            sender.assert_not_called()
        self.assertFalse(session.state()["suspended"])

    def test_recovery_after_response_is_lost_rechecks_persisted_evidence(self):
        session = self.session()
        observation = session.state()["observation"]
        ref = {key: observation[key] for key in ("session_id", "tick")}
        action = {"name": "target", "args": {"target": [102, 65, 100]}}
        with patch.object(session.memory, "finish", side_effect=OSError("Journal indisponible")):
            with self.assertRaises(OSError):
                session.execute("target", action, ref)
        backend = self.engine.backend
        recovered = ManagedSession(Engine(self.config, backend), WorldMemory(self.database), "test", "simulation")
        self.assertEqual(recovered.request_status("target")["status"], "pending")
        with patch.object(backend, "execute") as sender:
            result = recovered.request_reconcile("target")
            self.assertEqual(result["result"]["status"], "confirmed")
            sender.assert_not_called()
        self.assertEqual(recovered.execute("target", action, ref), result)

    def test_parallel_recovery_cannot_clear_a_pending_effect_during_send(self):
        session = self.session()
        with session.memory.exclusive_effect():
            with self.assertRaises(Uncertain):
                self.session().request_reconcile("target")

    def test_delegation_enforces_the_requested_effect(self):
        choice = {"name": "target", "args": {"target": [102, 65, 100]}}
        agent = Mock()
        agent.decide.return_value = {"kind": "action", "name": "close", "args": {}}
        session = self.session(agent=agent)
        session.mission_create("collecte", "Repérer les coffres", None)
        with patch.object(self.engine.backend, "execute", wraps=self.engine.backend.execute) as sender:
            with self.assertRaises(Uncertain):
                session.delegate("collecte", "target", "Viser la source", choice)
            sender.assert_not_called()
            agent.decide.return_value = {"kind": "action", **choice}
            result = session.delegate("collecte", "target", "Viser la source", choice)
            self.assertEqual(result["result"]["status"], "confirmed")
            self.assertEqual(session.delegate("collecte", "target", "Viser la source", choice), result)
            sender.assert_called_once()

    def test_json_and_offline_cli_share_memory(self):
        cli = [sys.executable, str(ROOT / "scripts/mc.py")]
        requests = [
            {"version": 1, "op": "context"},
            {"version": 1, "op": "state"},
            {"version": 1, "op": "mission_create", "mission_id": "cli",
             "objective": "Déposer cinq lingots", "transfer": self.transfer},
            {"version": 1, "op": "mission_advance", "mission_id": "cli", "request_id": "first"},
        ]
        result = subprocess.run(
            [*cli, "json", "--world", "test", "--memory", str(self.database)], cwd=ROOT, check=True,
            input="".join(json.dumps(request) + "\n" for request in requests),
            capture_output=True, encoding="utf-8", timeout=10,
        )
        context, _, mission, action = [json.loads(row)["result"] for row in result.stdout.splitlines()]
        self.assertEqual(context["world"], "simulation.test")
        self.assertEqual(mission["mission_id"], "cli")
        self.assertEqual(action["result"]["status"], "confirmed")
        offline = subprocess.run(
            [*cli, "memory", "--world", "test", "--backend", "simulation", "--memory", str(self.database)],
            cwd=ROOT, check=True, capture_output=True, encoding="utf-8", timeout=10,
        )
        self.assertIn("inventory", {fact["kind"] for fact in json.loads(offline.stdout)["facts"]})

    def test_mcp_runs_and_verifies_a_revisable_mission_with_two_kinds_of_evidence(self):
        command = [sys.executable, str(ROOT / "scripts/mc.py"), "mcp", "--world", "test",
                   "--memory", str(self.database)]
        process = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   encoding="utf-8")
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait, 10)
        self.addCleanup(process.stdin.close)

        def rpc(method, params=None, *, notification=False):
            payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
            if not notification:
                payload["id"] = 1
            process.stdin.write(json.dumps(payload) + "\n")
            process.stdin.flush()
            return None if notification else json.loads(process.stdout.readline())["result"]

        def call(name, **arguments):
            result = rpc("tools/call", {"name": f"minecraftia_{name}", "arguments": arguments})
            self.assertNotIn("isError", result)
            return result["structuredContent"]

        rpc("initialize", {"protocolVersion": "2025-11-25"})
        rpc("notifications/initialized", notification=True)
        mission = {"mission_id": "repere"}
        call("mission_create", **mission, objective="Repérer, ouvrir et vérifier le coffre", transfer=None)
        actions = [
            {"name": "target", "args": {"target": [102, 65, 100]}},
            {"name": "open", "args": {}},
        ]
        criteria = [{"id": action["name"], "kind": "action_effect", "request_id": action["name"], "action": action}
                    for action in actions]
        inventory = {"id": "stock", "kind": "inventory", "owner": "chest", "chest": [102, 65, 100],
                     "item": "minecraft:iron_ingot", "min": 13, "max": None}
        call("mission_define", **mission, revision=1, criteria=[*criteria, inventory])
        self.assertEqual(call("mission_status", **mission)["status"], "awaiting_verification")
        for action in actions:
            observation = call("state")["observation"]
            ref = {key: observation[key] for key in ("session_id", "tick")}
            result = call("mission_execute", **mission, request_id=action["name"], action=action, observation=ref)
            self.assertEqual(result["result"]["status"], "confirmed")
        first = call("mission_verify", **mission, revision=1)["verification"]
        self.assertEqual(first["remaining_criteria"], ["stock"])
        self.assertEqual(first["checks"][-1]["evidence"]["count"], 12)
        call("mission_define", **mission, revision=2, criteria=[*criteria, {**inventory, "min": 12}])
        self.assertEqual(call("mission_verify", **mission, revision=2)["verification"]["status"], "confirmed")
        self.assertEqual(call("mission_status", **mission)["status"], "confirmed")


if __name__ == "__main__":
    unittest.main()
