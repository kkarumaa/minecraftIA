import json
import sys
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.engine import Engine
from minecraftia.inference import InferenceError, load_agent, make_agent
from minecraftia.state import Config

EXAMPLE = ROOT / "config.inference.example.json"
CATALOG = [{"name": "transfer_exact", "parameters": {"type": "object"}}]
OBJECTIVE = {"type": "transfer", "quantity": 3}
STATE = {"tick": 20, "screen": "coffre"}
DECISION = {"kind": "action", "name": "transfer_exact", "args": {"quantity": 3}}


class ConfigurationTests(unittest.TestCase):
    def test_example_profiles_select_the_expected_models(self):
        cpu = load_agent(EXAMPLE, "cpu")
        limited = load_agent(EXAMPLE, "gpu-limite")
        standard = load_agent(EXAMPLE, "gpu-standard")
        large = load_agent(EXAMPLE, "gpu-plus")
        self.assertEqual(load_agent(EXAMPLE), standard)
        self.assertEqual(cpu.hardware, "cpu")
        self.assertEqual(limited.hardware, "gpu_limited")
        self.assertEqual(standard.hardware, "gpu_large")
        self.assertEqual(large.hardware, "gpu_large")
        self.assertEqual([agent.model for agent in (cpu, limited, standard, large)],
                         ["qwen2.5:1.5b", "qwen3.5:4b", "qwen3.5:9b", "gemma4:12b"])
        self.assertIsNone(cpu.think)
        for agent in (limited, standard, large):
            self.assertIs(agent.think, False)
        self.assertLess(limited.context_tokens, large.context_tokens)

    def test_configuration_rejects_nonlocal_endpoint_and_invalid_limits(self):
        config = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        for field, value in [("endpoint", "http://example.test"), ("context_tokens", True),
                             ("timeout_seconds", 0), ("model", "example:cloud")]:
            with self.subTest(field=field), patch.object(Path, "read_text") as read_text:
                updated = {**config["profiles"]["cpu"], field: value}
                read_text.return_value = json.dumps({**config, "profiles": {"cpu": updated}})
                with self.assertRaises(InferenceError):
                    load_agent(EXAMPLE, "cpu")

    def test_empty_catalog_returns_without_request(self):
        with patch("minecraftia.inference.HTTPConnection") as connection:
            result = load_agent(EXAMPLE).decide(OBJECTIVE, STATE, [])
        self.assertEqual(result["kind"], "no_decision")
        connection.assert_not_called()

    def test_suspended_session_returns_without_request(self):
        state = {"suspended": True, **STATE}
        with patch("minecraftia.inference.HTTPConnection") as connection:
            result = load_agent(EXAMPLE).decide(OBJECTIVE, state, CATALOG)
        self.assertEqual(result["kind"], "no_decision")
        connection.assert_not_called()

    def test_explicit_engine_factory_can_supply_another_agent(self):
        alternate = object()
        settings = {"engine": "alternate", "model": "configured-tag"}
        self.assertIs(make_agent(settings, engines={"alternate": lambda _: alternate}), alternate)

    def test_unmeasured_configuration_has_no_verified_delegation_budget(self):
        with patch("minecraftia.inference.HTTPConnection") as connection:
            report = load_agent(EXAMPLE).profile_report()
        self.assertEqual(report["qualification"]["status"], "unmeasured")
        self.assertEqual(report["recommended_granularity"]["max_verified_actions_per_objective"], 0)
        connection.assert_not_called()


class FakeOllama(BaseHTTPRequestHandler):
    def respond(self, obj, status=200):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.server.calls.append(("GET", self.path))
        if self.path == "/api/version":
            self.respond({"version": "0.40.21"})
        else:
            self.respond({"models": self.server.models})

    def do_POST(self):
        self.server.calls.append(("POST", self.path))
        self.server.payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.respond(self.server.response, self.server.status)

    def log_message(self, format, *args):
        pass


class OllamaHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.server = HTTPServer(("127.0.0.1", 0), FakeOllama)
        except PermissionError as exc:
            raise unittest.SkipTest("Bouclage HTTP indisponible.") from exc
        worker = Thread(target=cls.server.serve_forever, daemon=True)
        worker.start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(worker.join)
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        self.agent = replace(load_agent(EXAMPLE, "cpu"), port=self.server.server_port, timeout_seconds=2)
        self.server.models = [{"model": self.agent.model}]
        self.server.calls = []
        self.server.status = 200
        self.server.response = {"done": True, "done_reason": "stop",
                                "message": {"content": json.dumps(DECISION)}}

    def test_posts_single_prompt_with_catalog_and_limits(self):
        self.assertEqual(self.agent.decide(OBJECTIVE, STATE, CATALOG), DECISION)
        self.assertEqual(self.server.calls, [("GET", "/api/tags"), ("POST", "/api/chat")])
        payload = self.server.payload
        self.assertFalse(payload["stream"])
        self.assertNotIn("think", payload)
        self.assertEqual(payload["options"], {
            "num_ctx": 4096, "num_gpu": 0, "num_predict": 256, "temperature": 0,
        })
        action_schema = payload["format"]["oneOf"][1]["properties"]
        self.assertEqual(action_schema["name"], {"const": "transfer_exact"})
        self.assertEqual(action_schema["args"], CATALOG[0]["parameters"])
        self.assertEqual(json.loads(payload["messages"][1]["content"]), {
            "objective": OBJECTIVE, "state": STATE, "capabilities": CATALOG,
        })

    def test_gpu_profiles_request_short_structured_decisions(self):
        for profile in ("gpu-limite", "gpu-standard", "gpu-plus"):
            with self.subTest(profile=profile):
                agent = replace(load_agent(EXAMPLE, profile), port=self.server.server_port, timeout_seconds=2)
                self.server.models = [{"model": agent.model}]
                self.assertEqual(agent.decide(OBJECTIVE, STATE, CATALOG), DECISION)
                self.assertEqual(self.server.payload["model"], agent.model)
                self.assertIs(self.server.payload["think"], False)
                self.assertEqual(self.server.payload["options"]["num_ctx"], agent.context_tokens)
                self.assertNotIn("num_gpu", self.server.payload["options"])

    def test_reports_no_decision_without_fabricating_action(self):
        decision = {"kind": "no_decision", "reason": "Coffre inconnu."}
        self.server.response["message"]["content"] = json.dumps(decision)
        self.assertEqual(self.agent.decide(OBJECTIVE, STATE, CATALOG), decision)

    def test_refuses_missing_or_cloud_model_before_sending_prompt(self):
        for models in ([], [{"model": self.agent.model, "remote_model": "cloud-model"}]):
            with self.subTest(models=models), self.assertRaisesRegex(InferenceError, "Modèle local absent"):
                self.server.models = models
                self.agent.decide(OBJECTIVE, STATE, CATALOG)
        self.assertEqual(self.server.calls, [("GET", "/api/tags"), ("GET", "/api/tags")])

    def test_reports_installed_identity_and_effective_placement(self):
        self.server.models = [{"model": self.agent.model, "digest": "a" * 64, "size": 20,
                               "size_vram": 0, "context_length": 4096}]
        self.assertEqual(self.agent.installed_model(), {"version": "0.40.21", "digest": "a" * 64,
                                                        "weights_bytes": 20})
        self.assertEqual(self.agent.loaded_model(), {"size": 20, "size_vram": 0, "context_length": 4096})

    def test_refuses_unknown_action_and_unstructured_decision(self):
        for content in ('{"kind":"action","name":"unknown","args":{}}',
                        '{"kind":"action","name":"transfer_exact","args":{"quantity":1e999}}',
                        '{"kind":"action","name":"transfer_exact","args":{},"args":{}}',
                        json.dumps([DECISION, DECISION])):
            with self.subTest(content=content), self.assertRaises(InferenceError):
                self.server.response["message"]["content"] = content
                self.agent.decide(OBJECTIVE, STATE, CATALOG)

    def test_checks_catalog_parameter_constraints_before_returning_action(self):
        backend = type("Backend", (), {"capabilities": ("transfer_exact",)})()
        config = Config.load(ROOT / "config.example.json")
        catalogue = Engine(config, backend).capabilities()
        args = {"quantity": 3, "direction": "take", "item": "minecraft:iron_ingot"}
        for invalid in ({"quantity": True}, {"quantity": 2400}, {"direction": "drop"}, {"item": 2}):
            with self.subTest(invalid=invalid), self.assertRaises(InferenceError):
                self.server.response["message"]["content"] = json.dumps({**DECISION, "args": args | invalid})
                self.agent.decide(OBJECTIVE, STATE, catalogue)
        self.server.response["message"]["content"] = json.dumps({**DECISION, "args": args})
        self.assertEqual(self.agent.decide(OBJECTIVE, STATE, catalogue)["args"], args)

    def test_refuses_truncation_redirect_and_timeout(self):
        self.server.response["done_reason"] = "length"
        with self.assertRaisesRegex(InferenceError, "complète"):
            self.agent.decide(OBJECTIVE, STATE, CATALOG)
        self.server.status = 307
        with self.assertRaisesRegex(InferenceError, "HTTP 307"):
            self.agent.decide(OBJECTIVE, STATE, CATALOG)
        with patch("minecraftia.inference.HTTPConnection", side_effect=AssertionError), \
                patch("minecraftia.inference.time.monotonic", side_effect=[0, 3]):
            with self.assertRaisesRegex(InferenceError, "Délai"):
                self.agent.decide(OBJECTIVE, STATE, CATALOG)
