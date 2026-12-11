import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from dataclasses import replace
from unittest.mock import patch
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from minecraftia.engine import Engine
from minecraftia.protocol import dispatch, serve
from minecraftia.simulation import make_simulation
from minecraftia.state import Config


ROOT = Path(__file__).resolve().parents[1]


class ContractTests(unittest.TestCase):
    def setUp(self):
        config = Config.load(ROOT / "config.example.json")
        self.backend = make_simulation(config)
        self.engine = Engine(config, self.backend)
        self.parameters = {"target": list(config.chests[0])}

    def test_refusal_precedes_input_when_session_or_context_changes(self):
        before = self.engine.observe()
        def action_result(observation):
            return self.engine.propose("target", self.parameters, observation)
        with patch.object(self.backend, "execute", wraps=self.backend.execute) as execute:
            self.assertEqual(action_result(replace(before, session_id="other"))["status"], "refused")
            self.backend.reading = replace(before.reading, phase="nuit")
            self.assertEqual(action_result(before)["status"], "refused")
            execute.assert_not_called()

    def test_no_distinct_observation_latches_and_only_verified_effect_can_reconcile(self):
        before = self.engine.observe()
        with patch.object(self.backend, "observe", return_value=before):
            result = self.engine.propose("target", self.parameters, before)
            self.assertEqual(result["status"], "uncertain")
            self.assertEqual(self.engine.reconcile()["status"], "uncertain")
            self.assertEqual(self.engine.propose("target", self.parameters, before)["status"], "refused")
        self.assertEqual(self.engine.reconcile()["status"], "confirmed")
        self.assertFalse(self.engine.state()["suspended"])

    def test_step_revalidates_the_model_choice_and_never_acts_on_changed_evidence(self):
        class ChangingAgent:
            def decide(self, objective, state, capabilities):
                self.backend.reading = replace(self.backend.reading, phase="nuit")
                return {"kind": "action", "name": "target", "args": {"target": [102, 65, 100]}}

        model = ChangingAgent()
        model.backend = self.backend
        with patch.object(self.backend, "execute") as execute:
            result = dispatch(self.engine, {"version": 1, "op": "step", "objective": "Viser le coffre"}, model)
            self.assertEqual(result["status"], "refused")
            execute.assert_not_called()

    def test_decide_is_passive_and_step_routes_one_action_through_the_engine(self):
        agent = Mock()
        agent.decide.return_value = {"kind": "action", "name": "target", "args": self.parameters}
        request = {"version": 1, "op": "decide", "objective": "Viser le coffre"}
        with patch.object(self.backend, "execute", wraps=self.backend.execute) as execute:
            suggestion = dispatch(self.engine, request, agent)
            self.assertEqual(suggestion["observation"]["session_id"], self.backend.session_id)
            execute.assert_not_called()
            step = dispatch(self.engine, {**request, "op": "step"}, agent)
            self.assertEqual(step["result"]["status"], "confirmed")
            execute.assert_called_once()

    def test_bad_messages_leave_the_stream_usable(self):
        output = io.StringIO()
        source = io.StringIO('\n{"version":1,"version":2,"op":"state"}\n'
                             '{"version":2,"op":"state","id":9}\n'
                             '{"version":1,"op":"capabilities","id":"ok"}\n')
        serve(self.engine, source, output)
        malformed, duplicate, version, good = map(json.loads, output.getvalue().splitlines())
        self.assertTrue(all("error" in row for row in (malformed, duplicate, version)))
        self.assertEqual(version["id"], 9)
        self.assertEqual(good["id"], "ok")
        self.assertIn("transfer_exact", {entry["name"] for entry in good["result"]["capabilities"]})


class EntrypointTests(unittest.TestCase):
    def start(self, command):
        process = subprocess.Popen([sys.executable, "-u", str(ROOT / "scripts" / "mc.py"), command],
                                   cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   encoding="utf-8")
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait, 10)
        self.addCleanup(process.stdin.close)
        return process

    def send(self, process, request, response=True):
        process.stdin.write(json.dumps(request) + "\n")
        process.stdin.flush()
        return json.loads(process.stdout.readline()) if response else None

    def test_json_state_then_propose(self):
        process = self.start("json")
        state = self.send(process, {"version": 1, "op": "state"})["result"]["observation"]
        reference = {key: state[key] for key in ("session_id", "tick")}
        request = {"version": 1, "op": "propose", "observation": reference,
                   "name": "target", "args": {"target": [102, 65, 100]}}
        self.assertEqual(self.send(process, request)["result"]["status"], "confirmed")
        self.assertEqual(self.send(process, request)["result"]["status"], "refused")

    def test_mcp_lists_and_calls_tools(self):
        process = self.start("mcp")

        def rpc(method, params=None, request_id=1):
            request = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                request["params"] = params
            if request_id is not None:
                request["id"] = request_id
            return self.send(process, request, response=request_id is not None)

        init = rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                  "clientInfo": {"name": "test", "version": "1"}})
        self.assertEqual(init["result"]["protocolVersion"], "2025-11-25")
        rpc("notifications/initialized", request_id=None)
        names = {tool["name"] for tool in rpc("tools/list")["result"]["tools"]}
        self.assertIn("minecraftia_transfer_exact", names)
        self.assertNotIn("minecraftia_craft", names)
        result = rpc("tools/call", {"name": "minecraftia_state"})["result"]["structuredContent"]
        ref = {key: result["observation"][key] for key in ("session_id", "tick")}
        action = rpc("tools/call", {"name": "minecraftia_target",
                                   "arguments": {"observation": ref, "args": {"target": [102, 65, 100]}}})
        self.assertEqual(action["result"]["structuredContent"]["status"], "confirmed")


if __name__ == "__main__":
    unittest.main()
