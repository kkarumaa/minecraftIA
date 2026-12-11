import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from runtime.local_setup import GIB, recommend_profile, setup_local

from minecraftia.inference import InferenceError, OllamaAgent, load_agent

PROFILES = ROOT / "config.inference.example.json"
RESOURCES = {"ram": {"free_bytes": 17 * GIB},
             "gpus": [{"name": "GPU", "free_bytes": 15 * GIB}]}
IDENTITY = {"version": "0.40.21", "digest": "a" * 64, "weights_bytes": 6 * GIB}


class LocalSetupTests(unittest.TestCase):
    def test_recommendation_reserves_memory_and_can_fail_without_measurement(self):
        profiles = json.loads(PROFILES.read_text(encoding="utf-8"))["profiles"]
        self.assertEqual(recommend_profile(RESOURCES, profiles, 8, 4)["profile"], "gpu-standard")
        self.assertEqual(recommend_profile(RESOURCES, profiles, 8, 8)["profile"], "gpu-limite")
        self.assertEqual(recommend_profile(RESOURCES, profiles, 10, 12)["profile"], "cpu")
        self.assertIsNone(recommend_profile(RESOURCES, profiles, 16, 0)["profile"])
        self.assertIsNone(recommend_profile({"ram": None}, profiles, 8, 4)["profile"])
        profiles["gpu-standard"]["model"] = "custom:70b"
        self.assertEqual(recommend_profile(RESOURCES, profiles, 8, 4)["profile"], "gpu-limite")

    @patch("runtime.local_setup.host_resources", return_value=RESOURCES)
    def test_preview_has_no_side_effect_and_model_pull_is_explicit(self, _resources):
        with TemporaryDirectory() as work, patch("runtime.local_setup.make_agent") as make:
            output = Path(work) / "setup.json"
            self.assertEqual(setup_local(PROFILES, output)["selected_profile"], "gpu-standard")
            self.assertEqual(setup_local(PROFILES, output, profile="cpu")["selected_profile"], "cpu")
            self.assertFalse(output.exists())
            make.assert_not_called()
            with self.assertRaisesRegex(InferenceError, "--confirm"):
                setup_local(PROFILES, output, pull=True)

    @patch("runtime.local_setup.host_resources", return_value=RESOURCES)
    def test_selection_persists_identity_and_reports_stale_weights(self, _resources):
        cases = [
            {"kind": "action", "name": "target", "args": {"target": [102, 65, 100]}},
            {"kind": "action", "name": "navigate", "args": {"target": [106, 65, 100]}},
            {"kind": "action", "name": "open", "args": {}},
            {"kind": "action", "name": "transfer_exact",
             "args": {"direction": "take", "item": "minecraft:iron_ingot", "quantity": 1}},
            {"kind": "action", "name": "transfer_exact",
             "args": {"direction": "deposit", "item": "minecraft:iron_ingot", "quantity": 1}},
            {"kind": "action", "name": "close", "args": {}},
            {"kind": "action", "name": "sleep", "args": {}},
            {"kind": "no_decision", "reason": "Coffre inconnu."},
        ]
        with (
            TemporaryDirectory() as work,
            patch.object(OllamaAgent, "installed_model", return_value=IDENTITY) as model,
            patch.object(OllamaAgent, "loaded_model", side_effect=[None, {"size_vram": GIB}]),
            patch.object(OllamaAgent, "decide", side_effect=cases),
        ):
            output = Path(work) / "setup.json"
            result = setup_local(PROFILES, output, profile="gpu-limite", confirm=True, pull=True, trials=1)
            self.assertEqual(result["status"], "configured")
            self.assertEqual(result["profile"]["qualification"]["status"], "measured")
            self.assertEqual(result["profile"]["recommended_granularity"]["max_verified_actions_per_objective"], 1)
            probes = result["profile"]["qualification"]["evidence"]["probes"]
            self.assertEqual(len(probes["qualified"]), 8)
            self.assertEqual(probes["valid_structured_responses"], 8)
            self.assertFalse(result["profile"]["qualification"]["evidence"]["loaded_before_first_probe"])
            model.assert_any_call(pull=True)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["default_profile"], "gpu-limite")
            model.return_value = {**IDENTITY, "digest": "b" * 64}
            report = load_agent(output).profile_report()
            self.assertEqual(report["qualification"]["status"], "stale")
            self.assertEqual(report["recommended_granularity"]["max_verified_actions_per_objective"], 0)

    @patch("runtime.local_setup.host_resources", return_value=RESOURCES)
    def test_failed_requalification_preserves_previously_saved_configuration(self, _resources):
        with (
            TemporaryDirectory() as work,
            patch.object(OllamaAgent, "installed_model", return_value=IDENTITY),
            patch.object(OllamaAgent, "loaded_model", return_value=None),
            patch.object(OllamaAgent, "decide", side_effect=InferenceError("Réponse tronquée.")),
        ):
            output = Path(work) / "setup.json"
            output.write_text("previous profile", encoding="utf-8")
            with self.assertRaisesRegex(InferenceError, "Réponse tronquée"):
                setup_local(PROFILES, output, confirm=True, trials=1)
            self.assertEqual(output.read_text(encoding="utf-8"), "previous profile")


if __name__ == "__main__":
    unittest.main()
