import json
import sys
import unittest
from dataclasses import replace
from http.server import HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import test_goals as goal_tests
from minecraftia.choices import choice_cases, qualify_choices, qualify_choices_profile
from minecraftia.goals import run_goal
from minecraftia.inference import (
    CHOICE_PROMPT_DIGEST,
    CHOICE_SYSTEM_PROMPT,
    InferenceError,
    OllamaAgent,
    choice_option_ids,
    load_agent,
    validated_choice,
)
from test_inference import FakeOllama

EXAMPLE = ROOT / "config.inference.example.json"
IDENTITY = {"version": "0.40.21", "digest": "a" * 64, "weights_bytes": 100}
FUEL = {"kind": "fuel", "options": [{"item": "minecraft:coal", "count": 1, "wasted_ticks": 0},
                                    {"item": "minecraft:oak_log", "count": 6, "wasted_ticks": 200}]}
GOOD = {"option": "minecraft:oak_log", "reason": "Les bûches gardent le charbon."}


class FollowingAgent:
    """Suit la préférence de l'objectif : l'option attendue du cas, sinon la première option valide."""

    def __init__(self):
        self.expected = {case.objective: case.expected for case in choice_cases()}
        self.calls = []

    def choose(self, choice, objective, context, **options):
        self.calls.append((choice, objective, context, options))
        identifiers = choice_option_ids(choice)
        wanted = self.expected[objective]
        option = next(i for i in identifiers if wanted is None or i in wanted)
        return {"kind": "choice", "option": option, "reason": "Préférence suivie."}


class IgnoringAgent:
    """Valide mais sans lire l'objectif : toujours la première option affichée."""

    def choose(self, choice, objective, context, **options):
        return {"kind": "choice", "option": choice_option_ids(choice)[0], "reason": "Première option."}


class SilentAgent:
    def choose(self, choice, objective, context, **options):
        return {"kind": "no_choice", "code": "timeout", "reason": "Délai Ollama dépassé."}


class CaseTests(unittest.TestCase):
    def test_nine_cases_cover_each_kind_with_preferences_and_a_free_case(self):
        cases = choice_cases()
        self.assertEqual(len(cases), 9)
        for kind in ("fuel", "variant", "sleep_or_continue"):
            own = [case for case in cases if case.kind == kind]
            self.assertEqual(len(own), 3)
            self.assertEqual(sum(case.expected is None for case in own), 1)
            for case in own:
                self.assertEqual(case.choice["kind"], kind)
                ids = choice_option_ids(case.choice)
                self.assertTrue(case.expected is None or case.expected <= set(ids))

    def test_choices_have_the_shape_that_goals_produce(self):
        crafting = goal_tests.CraftGoalTests.GOAL
        variant = run_goal(goal_tests.SimEnv(chest=[(goal_tests.IRON, 25), (goal_tests.OAK, 10),
                                                    (goal_tests.BIRCH, 10)]), crafting).evidence["choices"][0]
        fuel = run_goal(goal_tests.SimEnv(chest=[(goal_tests.RAW, 8), (goal_tests.COAL, 5),
                                                 ("minecraft:charcoal", 5)]),
                        goal_tests.SmeltGoalTests.GOAL).evidence["choices"][0]
        from minecraftia.day_clock import DayEstimate
        night = run_goal(goal_tests.SimEnv(chest=[(goal_tests.IRON, 25), (goal_tests.OAK, 10)],
                                           day=DayEstimate(True, "test", 0.0, 12900.0, 12900.0)),
                         crafting).evidence["choices"][0]
        by_kind = {case.kind: case.choice for case in choice_cases()}
        for real in (variant, fuel, night):
            ours = by_kind[real["kind"]]
            self.assertEqual(ours.keys(), real.keys())
        self.assertEqual(by_kind["fuel"]["options"][0].keys(), fuel["options"][0].keys())
        self.assertEqual(by_kind["sleep_or_continue"]["verdict"].keys(), night["verdict"].keys())
        self.assertEqual(by_kind["sleep_or_continue"]["advice"].keys(), night["advice"].keys())


class ValidationTests(unittest.TestCase):
    def test_option_identifiers_per_kind(self):
        self.assertEqual(choice_option_ids(FUEL), ["minecraft:coal", "minecraft:oak_log"])
        self.assertEqual(choice_option_ids({"kind": "sleep_or_continue", "options": ["sleep", "continue"]}),
                         ["sleep", "continue"])
        for bad in (None, {"kind": "other", "options": ["a", "b"]}, {"kind": "variant", "options": ["a"]},
                    {"kind": "variant", "options": ["a", "a"]}, {"kind": "fuel", "options": ["a", "b"]},
                    {"kind": "fuel", "options": [{"item": "a"}, {"count": 1}]}):
            with self.subTest(bad=bad), self.assertRaises(InferenceError):
                choice_option_ids(bad)

    def test_reply_must_name_one_listed_option_and_a_short_reason(self):
        ids = ["a", "b"]
        self.assertEqual(validated_choice({"option": "a", "reason": "ok"}, ids)["option"], "a")
        for bad in ({"option": "c", "reason": "ok"}, {"option": "a"}, {"option": "a", "reason": " "},
                    {"option": "a", "reason": "x" * 241}, {"option": ["a"], "reason": "ok"},
                    {"option": "a", "reason": "ok", "extra": 1}, ["a"]):
            with self.subTest(bad=bad), self.assertRaises(InferenceError):
                validated_choice(bad, ids)


class OllamaChoiceTests(unittest.TestCase):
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
        self.server.response = {"done": True, "done_reason": "stop", "message": {"content": json.dumps(GOOD)}}

    def choose(self, content=None):
        if content is not None:
            self.server.response["message"]["content"] = content
        return self.agent.choose(FUEL, "Cuire 8 minerais de fer. Garde le charbon.", {"stock": {"minecraft:coal": 5}})

    def test_valid_option_is_returned_with_its_reason(self):
        self.assertEqual(self.choose(), {"kind": "choice", **GOOD})
        self.assertEqual(self.server.calls, [("GET", "/api/tags"), ("POST", "/api/chat")])

    def test_request_carries_an_enumerated_schema_and_the_choice_data(self):
        self.choose()
        payload = self.server.payload
        self.assertFalse(payload["stream"])
        self.assertEqual(payload["format"]["properties"]["option"], {"enum": ["minecraft:coal", "minecraft:oak_log"]})
        self.assertEqual(payload["format"]["required"], ["reason", "option"])
        self.assertEqual(list(payload["format"]["properties"]), ["reason", "option"])
        self.assertIs(payload["format"]["additionalProperties"], False)
        self.assertEqual(payload["options"]["temperature"], 0)
        self.assertEqual(payload["messages"][0], {"role": "system", "content": CHOICE_SYSTEM_PROMPT})
        self.assertEqual(json.loads(payload["messages"][1]["content"]), {
            "objective": "Cuire 8 minerais de fer. Garde le charbon.", "choice": FUEL,
            "context": {"stock": {"minecraft:coal": 5}}})

    def test_invalid_replies_are_no_choice_never_a_default(self):
        for content in ('{"option":"minecraft:diamond","reason":"x"}', "pas du json", '{"option":"minecraft:coal"}',
                        '{"option":"minecraft:coal","option":"minecraft:oak_log","reason":"x"}', "[]",
                        '{"option":"minecraft:coal","reason":"x","autre":1}'):
            with self.subTest(content=content):
                result = self.choose(content)
                self.assertEqual((result["kind"], result["code"]), ("no_choice", "invalid_response"))
                self.assertNotIn("option", result)

    def test_incomplete_or_tool_replies_are_no_choice(self):
        self.server.response["done_reason"] = "length"
        self.assertEqual(self.choose()["code"], "invalid_response")

    def test_http_error_and_missing_model_are_service_errors(self):
        self.server.status = 500
        self.assertEqual(self.choose()["code"], "service_error")
        self.server.status = 200
        self.server.models = []
        result = self.choose()
        self.assertEqual((result["kind"], result["code"]), ("no_choice", "service_error"))
        self.assertEqual([call for call in self.server.calls if call[0] == "POST"], [("POST", "/api/chat")])

    def test_exceeded_delay_is_a_timeout(self):
        with patch("minecraftia.inference.HTTPConnection", side_effect=AssertionError), \
                patch("minecraftia.inference.time.monotonic", side_effect=[0, 3]):
            result = self.choose()
        self.assertEqual((result["kind"], result["code"]), ("no_choice", "timeout"))

    def test_unreachable_service_is_a_service_error(self):
        with patch("minecraftia.inference.HTTPConnection.request", side_effect=ConnectionRefusedError):
            result = self.agent.choose(FUEL, "Cuire.", {})
        self.assertEqual((result["kind"], result["code"]), ("no_choice", "service_error"))

    def test_delay_is_bounded_and_configurable(self):
        agent = replace(self.agent, choice_timeout_seconds=7)
        with patch.object(OllamaAgent, "_model_entry", return_value={}) as entry, \
                patch.object(OllamaAgent, "_request", return_value={
                    "done": True, "message": {"content": json.dumps(GOOD)}}), \
                patch("minecraftia.inference.time.monotonic", return_value=100.0):
            self.assertEqual(agent.choose(FUEL, "Cuire.", {})["kind"], "choice")
            self.assertEqual(entry.call_args.args[1], 107.0)
            agent.choose(FUEL, "Cuire.", {}, timeout_seconds=3)
            self.assertEqual(entry.call_args.args[1], 103.0)
        for bad in (0, -1, 601, float("nan"), True):
            self.assertEqual(self.agent.choose(FUEL, "Cuire.", {}, timeout_seconds=bad)["code"], "invalid_request")

    def test_invalid_requests_never_reach_the_service(self):
        for choice, objective, context in ((None, "Cuire.", {}), (FUEL, "", {}), (FUEL, "Cuire.", []),
                                           (FUEL, "x" * 2001, {}), ({"kind": "fuel", "options": []}, "Cuire.", {}),
                                           (FUEL, "Cuire.", {"x": float("nan")})):
            with self.subTest(objective=objective[:5], context=context):
                self.assertEqual(self.agent.choose(choice, objective, context)["code"], "invalid_request")
        self.assertEqual(self.server.calls, [])

    def test_configuration_checks_the_choice_delay(self):
        config = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        for value in (0, 601, True, "5"):
            with self.subTest(value=value), patch.object(Path, "read_text") as read_text:
                read_text.return_value = json.dumps({**config, "profiles": {
                    "cpu": {**config["profiles"]["cpu"], "choice_timeout_seconds": value}}})
                with self.assertRaises(InferenceError):
                    load_agent(EXAMPLE, "cpu")
        with patch.object(Path, "read_text") as read_text:
            read_text.return_value = json.dumps({**config, "profiles": {
                "cpu": {**config["profiles"]["cpu"], "choice_timeout_seconds": 30}}})
            self.assertEqual(load_agent(EXAMPLE, "cpu").choice_timeout_seconds, 30)


class QualificationTests(unittest.TestCase):
    def test_an_agent_that_follows_preferences_qualifies_every_kind(self):
        agent = FollowingAgent()
        result = qualify_choices(agent, trials=3)
        self.assertEqual(result["qualified"], ["fuel", "variant", "sleep_or_continue"])
        self.assertEqual((result["valid_structured_responses"], result["total_responses"]), (27, 27))
        self.assertTrue(all(entry["confirmed"] == 3 for entry in result["per_case"].values()))
        self.assertEqual(result["per_kind"]["fuel"], {"cases": 3, "confirmed": 9, "trials": 9})
        self.assertIsNotNone(result["subsequent_response_median_seconds"])
        self.assertEqual(result["rows"][0]["trial"], 1)
        self.assertEqual(len(agent.calls), 27)

    def test_options_rotate_between_trials_but_stay_the_same_set(self):
        agent = FollowingAgent()
        qualify_choices(agent, trials=2)
        first, second = agent.calls[0][0]["options"], agent.calls[9][0]["options"]
        self.assertNotEqual(first, second)
        self.assertEqual(sorted(map(str, first)), sorted(map(str, second)))

    def test_an_agent_that_ignores_preferences_is_not_qualified_on_preference_cases(self):
        result = qualify_choices(IgnoringAgent(), trials=2)
        self.assertEqual(result["valid_structured_responses"], 18)
        self.assertEqual(result["qualified"], [])
        for name, entry in result["per_case"].items():
            with self.subTest(case=name):
                if entry["preference"]:
                    self.assertLess(entry["confirmed"], entry["trials"])
                else:
                    self.assertEqual(entry["confirmed"], entry["trials"])
        self.assertTrue(all(row["status"] in {"confirmed", "unexpected_choice"} for row in result["rows"]))

    def test_no_choice_counts_as_failure_and_invalid_structure(self):
        result = qualify_choices(SilentAgent(), trials=1)
        self.assertEqual((result["qualified"], result["valid_structured_responses"]), ([], 0))
        self.assertEqual({row["status"] for row in result["rows"]}, {"no_choice"})
        self.assertIsNone(result["subsequent_response_median_seconds"])

    def test_an_unlisted_option_or_an_exception_is_a_failure(self):
        class Liar:
            def choose(self, choice, objective, context):
                return {"kind": "choice", "option": "minecraft:diamond", "reason": "x"}

        class Broken:
            def choose(self, choice, objective, context):
                raise OSError("coupé")

        for agent, code in ((Liar(), "invalid_response"), (Broken(), "service_error")):
            with self.subTest(agent=type(agent).__name__):
                rows = qualify_choices(agent, trials=1)["rows"]
                self.assertEqual({(row["status"], row["code"]) for row in rows}, {("no_choice", code)})

    def test_the_stop_request_and_missing_support_are_refused(self):
        with self.assertRaises(ValueError):
            qualify_choices(FollowingAgent(), 1, stop_requested=lambda: True)
        with self.assertRaises(ValueError):
            qualify_choices(FollowingAgent(), 0)
        with self.assertRaises(InferenceError):
            qualify_choices(object(), 1)


class ProfileTests(unittest.TestCase):
    def measured(self, work, with_choices):
        """Profil ``cpu`` qualifié (sondes d'action simulées), avec ou sans section ``choices``."""
        settings = load_agent(EXAMPLE, "cpu").operational_settings()
        evidence = {"version": 1, "prompt_digest": __import__("minecraftia.inference", fromlist=["x"]).PROMPT_DIGEST,
                    "settings": settings, "identity": IDENTITY, "probes": {"qualified": ["open"]}}
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["profiles"]["cpu"] = {**data["profiles"]["cpu"], "qualification": evidence}
        data["default_profile"] = "cpu"
        path = Path(work) / "profile.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_a_profile_without_choices_section_stays_readable_and_qualifies_no_kind(self):
        with TemporaryDirectory() as work, patch.object(OllamaAgent, "installed_model", return_value=IDENTITY):
            report = load_agent(self.measured(work, False)).profile_report()
        self.assertEqual(report["qualification"]["status"], "measured")
        self.assertEqual(report["recommended_granularity"]["qualified_cases"], ["open"])
        self.assertEqual(report["recommended_granularity"]["choice_kinds"], [])
        self.assertEqual(report["recommended_granularity"]["choice_basis"], "no_current_measurement")

    def test_qualifying_choices_adds_an_additive_section_and_exposes_the_kinds(self):
        with TemporaryDirectory() as work, \
                patch.object(OllamaAgent, "installed_model", return_value=IDENTITY), \
                patch.object(OllamaAgent, "choose", autospec=True,
                             side_effect=lambda _self, choice, objective, context, **kw:
                             FollowingAgent().choose(choice, objective, context)):
            source = self.measured(work, False)
            output = Path(work) / "out.json"
            result = qualify_choices_profile(source, output, trials=2)
            self.assertEqual(result["choice_kinds"], ["fuel", "variant", "sleep_or_continue"])
            saved = json.loads(output.read_text(encoding="utf-8"))
            section = saved["profiles"]["cpu"]["qualification"]["choices"]
            self.assertEqual(section["prompt_digest"], CHOICE_PROMPT_DIGEST)
            self.assertEqual(section["identity"], IDENTITY)
            self.assertEqual(section["trials_per_case"], 2)
            self.assertEqual(section["basis"], "isolated_simulation_with_weights")
            self.assertIn("first_response_seconds", section)
            self.assertEqual(len(section["per_case"]), 9)
            self.assertEqual(saved["profiles"]["cpu"]["qualification"]["probes"], {"qualified": ["open"]})
            self.assertEqual(saved["profiles"]["gpu-standard"],
                             json.loads(EXAMPLE.read_text(encoding="utf-8"))["profiles"]["gpu-standard"])
            report = load_agent(output).profile_report()
            self.assertEqual(report["recommended_granularity"]["choice_kinds"],
                             ["fuel", "variant", "sleep_or_continue"])
            self.assertEqual(report["recommended_granularity"]["choice_basis"], "isolated_simulation_with_weights")
            self.assertEqual(report["recommended_granularity"]["qualified_cases"], ["open"])
            # Poids différents : ni la mesure d'action ni celle des choix ne sont plus valables.
            with patch.object(OllamaAgent, "installed_model", return_value={**IDENTITY, "digest": "b" * 64}):
                stale = load_agent(output).profile_report()
            self.assertEqual(stale["recommended_granularity"]["choice_kinds"], [])

    def test_only_fully_successful_kinds_are_exposed_and_changed_instructions_invalidate(self):
        with TemporaryDirectory() as work, \
                patch.object(OllamaAgent, "installed_model", return_value=IDENTITY), \
                patch.object(OllamaAgent, "choose", autospec=True,
                             side_effect=lambda _self, choice, objective, context, **kw:
                             IgnoringAgent().choose(choice, objective, context)):
            output = Path(work) / "out.json"
            qualify_choices_profile(self.measured(work, False), output, trials=1)
            saved = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(saved["profiles"]["cpu"]["qualification"]["choices"]["qualified"], [])
            saved["profiles"]["cpu"]["qualification"]["choices"].update(qualified=["fuel"])
            output.write_text(json.dumps(saved), encoding="utf-8")
            self.assertEqual(load_agent(output).profile_report()["recommended_granularity"]["choice_kinds"], ["fuel"])
            saved["profiles"]["cpu"]["qualification"]["choices"]["prompt_digest"] = "0" * 64
            output.write_text(json.dumps(saved), encoding="utf-8")
            self.assertEqual(load_agent(output).profile_report()["recommended_granularity"]["choice_kinds"], [])
            saved["profiles"]["cpu"]["qualification"]["choices"] = "illisible"
            output.write_text(json.dumps(saved), encoding="utf-8")
            self.assertEqual(load_agent(output).profile_report()["recommended_granularity"]["choice_kinds"], [])

    def test_no_valid_answer_keeps_the_profile_untouched(self):
        with TemporaryDirectory() as work, \
                patch.object(OllamaAgent, "installed_model", return_value=IDENTITY), \
                patch.object(OllamaAgent, "choose", autospec=True,
                             side_effect=lambda *a, **k: SilentAgent().choose(None, None, None)):
            source = self.measured(work, False)
            before = source.read_text(encoding="utf-8")
            with self.assertRaisesRegex(InferenceError, "Aucune réponse de choix"):
                qualify_choices_profile(source, source, trials=1)
            self.assertEqual(source.read_text(encoding="utf-8"), before)

    def test_stale_or_unqualified_profiles_are_refused(self):
        with TemporaryDirectory() as work:
            with patch.object(OllamaAgent, "installed_model", return_value={**IDENTITY, "digest": "c" * 64}):
                with self.assertRaisesRegex(InferenceError, "setup-local"):
                    qualify_choices_profile(self.measured(work, False), Path(work) / "o.json")
            with self.assertRaisesRegex(InferenceError, "setup-local"):
                qualify_choices_profile(EXAMPLE, Path(work) / "o.json", profile="cpu")
            with self.assertRaises(InferenceError):
                qualify_choices_profile(EXAMPLE, Path(work) / "o.json", profile="absent")
            with self.assertRaises(InferenceError):
                qualify_choices_profile(EXAMPLE, Path(work) / "o.json", profile="cpu", trials=0)


if __name__ == "__main__":
    unittest.main()
