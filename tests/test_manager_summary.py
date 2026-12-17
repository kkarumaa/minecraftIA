"""Constats de la manageuse après la requalification 10.64 (ajouts du protocole v1, 2026-12-15) : ``summary`` qui résume
vraiment, ``context`` résumé, évidence ``current_reading``, conflit d'identifiant de mission, compteurs nuls sans
``transfer``. Niveau de preuve : simulation."""

import io
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from minecraftia.manager import condensed_observation, slot_counts
from minecraftia.mcp import tool_result, tools_for
from minecraftia.protocol import serve
from minecraftia.state import MissionIdConflict, Uncertain
from test_manager_followup import CHEST, ITEM, PLAYER, STOCK, TAKE, Base, follower


def text(value):
    return json.dumps(value, ensure_ascii=False)


class Populated(Base):
    def populated(self):
        session = self.session(agent=follower())
        session.mission_create("m", "Prendre", None)
        session.delegate("m", "sous", "Prendre", {"steps": TAKE})
        return session


class NullCountersTests(Base):
    def test_a_mission_without_transfer_has_null_counters(self):
        session = self.session()
        session.mission_create("libre", "Repérer", None)
        status = session.mission_status("libre")
        self.assertEqual((status["taken_confirmed"], status["deposited_confirmed"], status["remaining"]),
                         (None, None, None))
        self.assertIsNone(status["transfer_status"])
        self.assertEqual(status["confirmed_transfers"], [])

    def test_a_mission_with_transfer_keeps_its_numbers(self):
        transfer = json.loads((ROOT / "missions/transfer.example.json").read_text())
        session = self.session()
        session.mission_create("m", "Déposer", transfer)
        status = session.mission_status("m")
        self.assertEqual((status["taken_confirmed"], status["deposited_confirmed"], status["remaining"]),
                         (0, 0, transfer["quantity"]))


class SummaryTests(Populated):
    def test_helpers_count_by_item_and_report_unread_slots(self):
        self.assertEqual(slot_counts([["a:b", 2], None, ["a:b", 3], ["c:d", 1]]), ({"a:b": 5, "c:d": 1}, 0))
        self.assertEqual(slot_counts([["a:b", 2], "illisible", ["a:b", -1]]), ({"a:b": 2}, 2))
        self.assertEqual(slot_counts(None), (None, 0))
        observation = {"session_id": "s", "tick": 3, "reading": {"screen": "coffre"}, "open_chest": [1, 2, 3],
                       "chest_slots": [["a:b", 2], "?"], "player_slots": None}
        self.assertEqual(condensed_observation(observation, 1.5, "request.updated_at"), {
            "screen": "coffre", "open_chest": [1, 2, 3], "session_id": "s", "tick": 3, "age_seconds": 1.5,
            "age_basis": "request.updated_at", "chest_counts": {"a:b": 2}, "player_counts": None,
            "unread_slots": 1})
        bare = condensed_observation({**observation, "chest_slots": [None], "open_chest": None})
        self.assertNotIn("age_seconds", bare)
        self.assertNotIn("unread_slots", bare)
        self.assertEqual((bare["open_chest"], bare["chest_counts"]), (None, {}))

    def test_status_keeps_what_is_needed_and_condenses_every_observation(self):
        session = self.populated()
        short = session.mission_status("m", summary=True)
        full = session.mission_status("m")
        self.assertEqual({key: short[key] for key in short if key != "requests"},
                         {key: full[key] for key in full if key != "requests"})
        for light, heavy in zip(short["requests"], full["requests"], strict=True):
            for key in ("request_id", "status", "session_id", "started_at", "updated_at", "local_agent"):
                self.assertEqual(light[key], heavy[key])
            self.assertEqual(light["result"]["action"], heavy["result"]["action"])
            self.assertEqual((light["result"]["status"], light["result"]["role"], light["result"]["stage"]),
                             (heavy["result"]["status"], None, 0))
            self.assertEqual(light["prepared"]["action"], heavy["prepared"]["action"])
            self.assertEqual(set(light["prepared"]), {"before", "action", "role", "stage"})
            self.assertNotIn("local_agent", light["result"])  # déjà au premier niveau de la requête
            for observation in (light["prepared"]["before"], light["result"]["observation"]):
                self.assertEqual(set(observation), {"screen", "open_chest", "session_id", "tick", "age_seconds",
                                                    "age_basis", "chest_counts", "player_counts"})
                self.assertGreaterEqual(observation["age_seconds"], 0)
            self.assertEqual(set(light["request"]["sub_mission"]), {"request_id", "step", "of"})
            self.assertNotIn("criteria", light["request"])
        last = short["requests"][-1]["result"]["observation"]
        self.assertEqual((last["screen"], last["open_chest"]), ("jeu", None))
        taken = short["requests"][2]["result"]["observation"]
        self.assertEqual((taken["chest_counts"], taken["player_counts"]), ({}, {ITEM: 14}))
        for gone in ("menu_slot_centers", "chest_slots", "player_slots", '"reading"', '"planned"', '"config"',
                     '"steps"'):
            self.assertNotIn(gone, text(short))

    def test_request_status_keeps_the_local_decision_in_the_result(self):
        session = self.populated()
        short = session.request_status("sous#3", summary=True)
        full = session.request_status("sous#3")
        self.assertEqual(short["result"]["local_agent"], full["result"]["local_agent"])
        self.assertEqual(short["result"]["observation"]["player_counts"], {ITEM: 14})
        self.assertNotIn("chest_slots", text(short))

    def test_a_refusal_keeps_its_reason_code_and_candidates(self):
        agent = follower()
        agent.decide.side_effect = lambda *args: {"kind": "no_decision", "reason": "Rien à faire."}
        session = self.session(agent=agent)
        session.mission_create("m", "Rien", None)
        session.delegate("m", "r", "Rien", {"name": "open", "args": {}})
        light = session.mission_status("m", summary=True)["requests"][0]
        self.assertEqual((light["result"]["status"], light["result"]["reason"]), ("refused", "Rien à faire."))
        self.assertIn("criteria", light["request"])  # aucune action exécutée : les candidates restent
        self.assertEqual(light["local_agent"]["decision"]["kind"], "no_decision")

    def test_without_summary_the_response_is_the_stored_record_byte_for_byte(self):
        session = self.populated()
        records = session.memory.list_requests(*session.scope, "m")
        status = session.mission_status("m")
        self.assertEqual(text(status["requests"]),
                         text([{**record, "local_agent": (record["result"] or {}).get("local_agent")}
                               for record in records]))
        self.assertEqual(text(session.request_status("sous#3")), text(session.memory.get(*session.scope, "sous#3")))
        self.assertEqual(text(session.mission_status("m", summary=False)), text(status))

    def test_size_of_a_three_step_mission_status(self):
        session = self.session(agent=follower())
        ref = {k: session.state()["observation"][k] for k in ("session_id", "tick")}
        session.execute("viser", TAKE[0], ref)
        session.mission_create("m", "Prendre", None)
        session.delegate("m", "sous", "Prendre", {"steps": TAKE[1:]})
        full, short = len(text(session.mission_status("m"))), len(text(session.mission_status("m", summary=True)))
        print(f"\n[mesure summary] mission_status de 3 étapes : {full} octets, résumé {short} octets")
        self.assertLess(short, full // 2)
        self.assertLess(short, 5000)


class ContextSummaryTests(Base):
    PROFILE = {"profile": "gpu_limited", "engine": "ollama", "endpoint": "http://127.0.0.1:11434", "model": "m:1b",
               "hardware": "gpu_limited", "think": False, "context_tokens": 4096, "max_output_tokens": 256,
               "timeout_seconds": 60,
               "qualification": {"status": "measured", "evidence": {"probes": {"x" * 20: ["y" * 20] * 40}},
                                 "reason": None},
               "recommended_granularity": {"max_verified_objectives": 1, "qualified_cases": ["open"]}}

    def with_screen_context(self):
        agent = follower()
        agent.profile_report = lambda: json.loads(json.dumps(self.PROFILE))
        session = self.session(agent=agent)
        entry = {"executable": True, "offered": True, "backend": "screen", "level": "direct",
                 "reference": "docs/execution-ecran.md 10.13", "detail": "Détail long. " * 30}
        self.engine.backend.observation_context = lambda: {
            "mode": "actions", "available": ["open"], "removed": [{"name": "sleep", "reason": "x"}],
            "execution": {"backend": "screen", "qualification": "screen_operator_trial", "suspended": False,
                          "stack_pending": False, "capabilities": {"open": dict(entry), "walk": {
                              **entry, "executable": False, "offered": False, "level": "none"}}}}
        return session

    def test_the_default_context_is_identical_byte_for_byte(self):
        session = self.with_screen_context()
        session.state()
        base = text(session.context())
        self.assertEqual(text(session.context(summary=False)), base)
        self.assertEqual(text(session.dispatch("context", {})), base)
        self.assertIn("evidence", base)
        self.assertIn("Détail long.", base)

    def test_the_summary_reduces_the_profile_and_the_execution_only(self):
        session = self.with_screen_context()
        session.state()
        full, short = session.context(), session.context(summary=True)
        for key in ("capabilities", "permissions", "criteria_schema", "pending", "world", "dimension", "backend",
                    "foreground"):
            self.assertEqual(short.get(key), full.get(key))
        self.assertEqual(short["local_profile"], {
            "profile": "gpu_limited", "model": "m:1b", "engine": "ollama", "hardware": "gpu_limited",
            "endpoint": "http://127.0.0.1:11434", "recommended_granularity": self.PROFILE["recommended_granularity"],
            "qualification": {"status": "measured", "reason": None}})
        self.assertEqual(short["observation"]["removed"], full["observation"]["removed"])
        self.assertEqual(short["observation"]["execution"], {
            "backend": "screen", "qualification": "screen_operator_trial", "suspended": False, "stack_pending": False,
            "capabilities": {"open": {"executable": True, "level": "direct"},
                             "walk": {"executable": False, "level": "none"}}})
        self.assertLess(len(text(short)), len(text(full)))

    def test_day_clock_stays_in_the_summary_and_is_absent_without_the_screen_backend(self):
        session = self.with_screen_context()
        clock = {"known": True, "reason": "base", "tick": 100, "uncertainty_ticks": 10, "night": False,
                 "seconds_to_night": {"min": 1.0, "mid": 2.0, "max": 3.0},
                 "seconds_to_day": {"min": 1.0, "mid": 2.0, "max": 3.0}}
        observation = self.engine.backend.observation_context()
        self.engine.backend.observation_context = lambda: {**observation, "day_clock": clock}
        session.state()
        self.assertEqual(session.context()["observation"]["day_clock"], clock)
        self.assertEqual(session.context(summary=True)["observation"]["day_clock"], clock)
        plain = self.session()
        plain.state()
        self.assertNotIn("observation", plain.context(summary=True))

    def test_a_context_without_agent_or_screen_backend_stays_as_it_was(self):
        session = self.session()
        session.state()
        self.assertEqual(text(session.context(summary=True)), text(session.context()))
        self.assertIsNone(session.context(summary=True)["local_profile"])

    def test_summary_must_be_a_boolean_in_json_and_mcp(self):
        session = self.with_screen_context()
        for bad in (1, "true", None):
            with self.assertRaises(Uncertain):
                session.context(summary=bad)
        lines = [json.dumps({"version": 1, "op": "context", "summary": True}) + "\n",
                 json.dumps({"version": 1, "op": "context"}) + "\n",
                 json.dumps({"version": 1, "op": "context", "summary": "oui"}) + "\n",
                 json.dumps({"version": 1, "op": "context", "extra": 1}) + "\n"]
        out = io.StringIO()
        serve(self.engine, iter(lines), out, None, session)
        short, full, bad, extra = (json.loads(line) for line in out.getvalue().splitlines())
        self.assertNotIn("evidence", short["result"]["local_profile"]["qualification"])
        self.assertIn("evidence", full["result"]["local_profile"]["qualification"])
        self.assertIn("error", bad)
        self.assertIn("error", extra)
        tools = tools_for(self.engine, None, session)
        schema = tools["minecraftia_context"]["inputSchema"]
        self.assertEqual((schema["properties"], schema["required"]), ({"summary": {"type": "boolean"}}, []))

        def call(**arguments):
            return tool_result(self.engine, None, tools, {"name": "minecraftia_context", "arguments": arguments},
                               session)["result"]
        self.assertNotIn("evidence", call(summary=True)["structuredContent"]["local_profile"]["qualification"])
        self.assertIn("evidence", call()["structuredContent"]["local_profile"]["qualification"])
        self.assertTrue(call(summary="oui")["isError"])
        self.assertTrue(call(extra=1)["isError"])


class CurrentReadingEvidenceTests(Base):
    def verify(self, session, criteria):
        session.mission_define("m", 1, criteria)
        return session.mission_verify("m", 1)["verification"]["checks"]

    def test_state_and_inventory_criteria_carry_the_current_reading(self):
        session = self.session(agent=follower())
        session.mission_create("m", "x", None)
        checks = self.verify(session, [
            {"id": "ecran", "kind": "state", "field": "screen", "equals": "jeu"},
            {"id": "coffre", "kind": "state", "field": "open_chest", "equals": None},
            {"id": "pos", "kind": "position", "center": [0, 0, 0], "radius": 20},
            {**PLAYER, "min": 0, "max": None}])
        latest = self.engine.latest
        self.assertTrue(len(checks) == 4 and all(check["status"] in {"confirmed", "unmet"} for check in checks))
        for check in checks:
            evidence = check["evidence"]
            self.assertEqual((evidence["evidence"], evidence["session_id"], evidence["tick"]),
                             ("current_reading", latest.session_id, latest.tick))
            self.assertGreaterEqual(evidence["age_seconds"], 0)
            self.assertLess(evidence["age_seconds"], 5)
        self.assertEqual(checks[0]["evidence"]["value"], "jeu")

    def test_the_deferred_proof_keeps_its_own_form(self):
        session = self.session(agent=follower())
        session.mission_create("m", "x", None)
        session.delegate("m", "sous", "Vider", {"steps": TAKE})
        check = self.verify(session, [STOCK])[0]
        self.assertEqual(check["evidence"]["evidence"], "last_container_reading")

    def test_an_action_effect_names_its_kind_and_keeps_its_request(self):
        session = self.session(agent=follower())
        session.mission_create("m", "x", None)
        action = {"name": "target", "args": {"target": CHEST}}
        ref = {k: session.state()["observation"][k] for k in ("session_id", "tick")}
        session.mission_execute("m", "viser", action, ref)
        check = self.verify(session, [{"id": "effet", "kind": "action_effect", "request_id": "viser",
                                       "action": action}])[0]
        self.assertEqual(check["status"], "confirmed")
        self.assertEqual(check["evidence"], {"evidence": "action_effect", "request_id": "viser",
                                             "result_status": "confirmed", "action": action})


class NightPreferenceTests(Base):
    """``night`` : préférence de nuit portée par la mission (ajout additif v1, 2026-12-17)."""

    TRANSFER = json.loads((ROOT / "missions/transfer.example.json").read_text())

    def call(self, session, operation, **args):
        out = io.StringIO()
        serve(self.engine, iter([json.dumps({"version": 1, "op": operation, **args}) + "\n"]), out, None, session)
        return json.loads(out.getvalue())

    def test_creation_with_and_without_night(self):
        session = self.session()
        self.assertNotIn("night", session.mission_create("a", "Sans", None)["mission"])
        for night in ("ask", "sleep", "continue"):
            created = session.mission_create(f"m-{night}", "Avec", None, night)
            self.assertEqual(created["mission"]["night"], night)
            self.assertEqual(session.mission(f"m-{night}")["mission"]["night"], night)

    def test_an_invalid_night_is_refused_without_effect(self):
        session = self.session()
        for bad in ("Sleep", "", "maybe", 1, True, ["sleep"]):
            with self.assertRaises(Uncertain):
                session.mission_create("m", "Objectif", None, bad)
            self.assertIsNone(session.memory.get_mission(*session.scope, "m"))
        session.mission_create("m", "Objectif", None)
        for bad in ("nope", None, 3):
            with self.assertRaises(Uncertain):
                session.mission_plan("m", night=bad)
        self.assertNotIn("night", session.mission("m")["mission"])
        with self.assertRaises(Uncertain):  # ni transfer ni night
            session.mission_plan("m")

    def test_replay_and_conflict_follow_the_creation_rules(self):
        session = self.session()
        session.mission_create("m", "Objectif", None, "ask")
        self.assertEqual(session.mission_create("m", "Objectif", None, "ask")["mission"]["night"], "ask")
        for other in ("sleep", None):
            with self.assertRaises(MissionIdConflict) as caught:
                session.mission_create("m", "Objectif", None, other)
            self.assertIn("night", str(caught.exception))
        session.mission_create("n", "Objectif", None)
        with self.assertRaises(MissionIdConflict):
            session.mission_create("n", "Objectif", None, "ask")

    def test_mission_plan_changes_only_night_or_only_transfer(self):
        session = self.session()
        session.mission_create("m", "Objectif", None)
        planned = session.mission_plan("m", night="continue")["mission"]
        self.assertEqual((planned["night"], planned["transfer"]), ("continue", None))
        planned = session.mission_plan("m", self.TRANSFER)["mission"]
        self.assertEqual((planned["night"], planned["transfer"]), ("continue", self.TRANSFER))
        self.assertEqual(session.mission_plan("m", night="sleep")["mission"]["transfer"], self.TRANSFER)
        self.assertEqual(session.mission("m")["mission"]["night"], "sleep")
        both = self.session()
        both.mission_create("b", "Objectif", None, "ask")
        planned = both.mission_plan("b", self.TRANSFER, "continue")["mission"]
        self.assertEqual((planned["night"], planned["transfer"]), ("continue", self.TRANSFER))

    def test_the_creation_replay_still_works_after_a_plan_change(self):
        session = self.session()
        session.mission_create("m", "Objectif", None, "ask")
        session.mission_plan("m", self.TRANSFER, "continue")
        again = session.mission_create("m", "Objectif", None, "ask")["mission"]  # rejeu de la création
        self.assertEqual((again["night"], again["transfer"]), ("continue", self.TRANSFER))
        self.assertNotIn("initial_night", again)
        with self.assertRaises(MissionIdConflict):
            session.mission_create("m", "Objectif", None, "sleep")
        plain = self.session()
        plain.mission_create("p", "Objectif", None)
        plain.mission_plan("p", night="sleep")
        self.assertEqual(plain.mission_create("p", "Objectif", None)["mission"]["night"], "sleep")

    def test_a_mission_stored_by_the_old_code_stays_readable(self):
        session = self.session()
        session.memory.save_mission(*session.scope, "ancienne", {"objective": "Ancien", "transfer": None})
        mission = session.mission("ancienne")["mission"]
        self.assertEqual(mission, {"objective": "Ancien", "transfer": None})
        self.assertEqual(session.mission_status("ancienne")["status"], "in_progress")
        self.assertEqual(session.mission_plan("ancienne", night="ask")["mission"]["night"], "ask")
        self.assertEqual(session.mission_create("ancienne", "Ancien", None)["mission"]["night"], "ask")

    def test_the_json_protocol_takes_the_optional_field(self):
        session = self.session()
        reply = self.call(session, "mission_create", mission_id="m", objective="Objectif", transfer=None, night="ask")
        self.assertEqual(reply["result"]["mission"]["night"], "ask")
        reply = self.call(session, "mission_create", mission_id="m2", objective="Objectif", transfer=None)
        self.assertNotIn("night", reply["result"]["mission"])
        self.assertIn("error", self.call(session, "mission_create", mission_id="m3", objective="O", transfer=None,
                                         night="x"))
        reply = self.call(session, "mission_plan", mission_id="m2", night="sleep")
        self.assertEqual(reply["result"]["mission"]["night"], "sleep")
        reply = self.call(session, "mission_plan", mission_id="m2", transfer=self.TRANSFER)  # appel d'avant
        self.assertEqual(reply["result"]["mission"]["transfer"], self.TRANSFER)
        self.assertIn("error", self.call(session, "mission_plan", mission_id="m2"))

    def test_the_mcp_schemas_declare_night_as_optional(self):
        session = self.session()
        tools = tools_for(self.engine, None, session)
        create = tools["minecraftia_mission_create"]["inputSchema"]
        plan = tools["minecraftia_mission_plan"]["inputSchema"]
        self.assertEqual(create["properties"]["night"], {"enum": ["ask", "sleep", "continue"]})
        self.assertEqual(sorted(create["required"]), ["mission_id", "objective", "transfer"])
        self.assertEqual(plan["required"], ["mission_id"])
        self.assertEqual(set(plan["properties"]), {"mission_id", "transfer", "night"})
        reply = tool_result(self.engine, None, tools, {"name": "minecraftia_mission_create", "arguments": {
            "mission_id": "m", "objective": "Objectif", "transfer": None, "night": "continue"}}, session)["result"]
        self.assertEqual(reply["structuredContent"]["mission"]["night"], "continue")
        reply = tool_result(self.engine, None, tools, {"name": "minecraftia_mission_plan", "arguments": {
            "mission_id": "m", "night": "sleep"}}, session)["result"]
        self.assertEqual(reply["structuredContent"]["mission"]["night"], "sleep")


class MissionIdConflictTests(Base):
    def test_a_different_content_names_the_fields_and_the_creation_date(self):
        session = self.session()
        transfer = json.loads((ROOT / "missions/transfer.example.json").read_text())
        created = session.mission_create("m", "Un objectif très long " + "x" * 200, None)["created_at"]
        with self.assertRaises(MissionIdConflict) as caught:
            session.mission_create("m", "Un autre objectif", transfer)
        error = caught.exception
        self.assertEqual(error.code, "mission_id_conflict")
        self.assertIsInstance(error, Uncertain)
        message = str(error)
        self.assertIn("objective", message)
        self.assertIn("transfer", message)
        self.assertIn("Un objectif très long", message)
        self.assertLess(len(message), 400)  # l'objectif existant est tronqué
        self.assertIn("UTC", message)
        self.assertIn(__import__("time").strftime("%Y-%m-%d", __import__("time").gmtime(created)), message)

    def test_only_the_differing_field_is_named(self):
        session = self.session()
        session.mission_create("m", "Même objectif", None)
        with self.assertRaises(MissionIdConflict) as caught:
            session.mission_create("m", "Même objectif",
                                   json.loads((ROOT / "missions/transfer.example.json").read_text()))
        message = str(caught.exception)
        self.assertIn("champs différents : transfer)", message)
        self.assertNotIn("objective, transfer", message)

    def test_an_identical_recreation_is_still_accepted(self):
        session = self.session()
        first = session.mission_create("m", "Objectif", None)
        self.assertEqual(session.mission_create("m", "Objectif", None), first)

    def test_the_code_is_published_by_json_and_mcp(self):
        session = self.session()
        session.mission_create("m", "Objectif", None)
        request = {"version": 1, "op": "mission_create", "mission_id": "m", "objective": "Autre", "transfer": None}
        out = io.StringIO()
        serve(self.engine, iter([json.dumps(request) + "\n"]), out, None, session)
        error = json.loads(out.getvalue())["error"]
        self.assertEqual(error["code"], "mission_id_conflict")
        self.assertIn("objective", error["message"])
        tools = tools_for(self.engine, None, session)
        reply = tool_result(self.engine, None, tools, {"name": "minecraftia_mission_create", "arguments": {
            "mission_id": "m", "objective": "Autre", "transfer": None}}, session)["result"]
        self.assertTrue(reply["isError"])
        self.assertEqual(reply["structuredContent"]["error"]["code"], "mission_id_conflict")


if __name__ == "__main__":
    unittest.main()
