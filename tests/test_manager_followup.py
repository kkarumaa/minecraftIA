"""Suite du parcours 10.63 (ajouts additifs du protocole v1, 2026-12-15) : ``context`` qui observe, inventaire du
joueur après fermeture, ``confirmed_transfers``, âge de la preuve différée et ``last_known``, réponses résumées
(``summary``), schéma MCP. Niveau de preuve : simulation."""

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
from minecraftia.manager import ManagedSession, without_geometry
from minecraftia.mcp import tool_result, tools_for
from minecraftia.memory import WorldMemory
from minecraftia.objectives import DEFERRED_PROOF_MAX_AGE, DeferredUnavailable, evaluate
from minecraftia.protocol import serve
from minecraftia.simulation import ITEM, make_simulation
from minecraftia.state import Config, FocusLost, Uncertain

CHEST = [102, 65, 100]
TAKE = [{"name": "target", "args": {"target": CHEST}}, {"name": "open", "args": {}},
        {"name": "transfer_exact", "args": {"direction": "take", "item": ITEM, "quantity": 12}},
        {"name": "close", "args": {}}]
PLAYER = {"id": "joueur", "kind": "inventory", "owner": "player", "chest": None, "item": ITEM, "min": 14, "max": 14}
STOCK = {"id": "stock", "kind": "inventory", "owner": "chest", "chest": CHEST, "item": ITEM, "min": 0, "max": 0}
CENTERS = [[100 + 72 * column, 200 + 72 * row] for row in range(7) for column in range(9)]  # 63 cases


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

    def session(self, agent=None, *, game_view=False, focused=None):
        """``game_view`` : comme un vrai écran, l'inventaire du joueur est illisible en vue de jeu ; ``focused`` :
        liste à un élément publiée dans ``metadata.focused`` ; les observations portent des centres de cases."""
        backend = make_simulation(self.config, "normal")
        original = backend.observe

        def observe():
            state = original()
            if game_view and state.reading.screen == "jeu":
                state = replace(state, player_slots=None)
            metadata = {"menu_slot_centers": CENTERS if state.reading.screen == "coffre" else None}
            if focused is not None:
                metadata["focused"] = focused[0]
            return replace(state, metadata=metadata)
        backend.observe = observe
        self.engine = Engine(self.config, backend)
        return ManagedSession(self.engine, WorldMemory(self.database), "test", "simulation", agent)


class ContextObservesTests(Base):
    def test_the_first_context_reads_the_screen_without_any_input(self):
        session = self.session(focused=[True])
        with patch.object(self.engine.backend, "execute") as sender:
            context = session.context()
            sender.assert_not_called()
        self.assertIsNone(self.engine.pending)
        self.assertEqual(context["foreground"]["source"], "observation")
        self.assertTrue(context["foreground"]["ok"])
        self.assertNotIn("observation_error", context)
        self.assertIsNotNone(self.engine.latest)

    def test_a_fresh_reading_is_not_read_again_and_a_stale_one_is(self):
        session = self.session()
        session.context()
        tick = self.engine.latest.tick
        session.context()
        self.assertEqual(self.engine.latest.tick, tick)
        later = time.monotonic() + 2
        with patch("minecraftia.manager.monotonic", return_value=later):
            session.context()
        self.assertGreater(self.engine.latest.tick, tick)

    def test_a_focus_loss_does_not_raise_and_is_reported(self):
        focused = [True]
        session = self.session(focused=focused)
        error = FocusLost("La fenêtre du client n'est plus au premier plan.")
        with patch.object(self.engine.backend, "observe", side_effect=error), \
                patch.object(self.engine.backend, "execute") as sender:
            context = session.context()
            sender.assert_not_called()
        self.assertEqual(context["observation_error"], {"message": str(error), "code": "focus_lost"})
        self.assertEqual((context["foreground"]["ok"], context["foreground"]["source"]), (False, "refusal"))
        self.assertIn("capabilities", context)

    def test_another_failure_gives_a_message_without_code(self):
        session = self.session()
        with patch.object(self.engine.backend, "observe", side_effect=Uncertain("Fenêtre absente.")):
            context = session.context()
        self.assertEqual(context["observation_error"], {"message": "Fenêtre absente."})
        self.assertNotIn("foreground", context)

    def test_the_simulation_with_a_reading_answers_as_before(self):
        session = self.session()
        session.state()
        context = session.context()
        self.assertEqual(set(context), {"world", "dimension", "backend", "permissions", "capabilities",
                                        "criteria_schema", "local_profile", "pending"})

    def test_mcp_context_reads_first(self):
        session = self.session(focused=[True])
        tools = tools_for(self.engine, None, session)
        reply = tool_result(self.engine, None, tools, {"name": "minecraftia_context", "arguments": {}}, session)
        self.assertTrue(reply["result"]["structuredContent"]["foreground"]["ok"])


class DeferredBase(Base):
    def prepare(self, criteria=None):
        session = self.session(agent=follower(), game_view=True)
        session.mission_create("m", "Vider le coffre", None)
        self.assertEqual(session.delegate("m", "sous", "Vider", {"steps": TAKE})["status"], "confirmed")
        self.assertIsNone(self.engine.latest.player_slots)  # illisible en vue de jeu
        session.mission_define("m", 1, criteria or [PLAYER])
        return session

    def check(self, session, revision=1):
        return session.mission_verify("m", revision)["verification"]["checks"][0]


class PlayerInventoryAfterClosingTests(DeferredBase):
    def test_the_last_readable_inventory_proves_the_content_after_closing(self):
        session = self.prepare()
        with patch.object(self.engine.backend, "execute") as sender:
            check = self.check(session)
            sender.assert_not_called()
        self.assertEqual(check["status"], "confirmed")
        evidence = check["evidence"]
        self.assertEqual((evidence["evidence"], evidence["request_id"], evidence["count"]),
                         ("last_player_reading", "sous#3", 14))
        self.assertEqual(evidence["max_age_seconds"], DEFERRED_PROOF_MAX_AGE)
        self.assertEqual(evidence["session_id"], self.engine.latest.session_id)
        for key in ("tick", "read_at", "age_seconds"):
            self.assertIn(key, evidence)
        session.mission_define("m", 2, [{**PLAYER, "min": 15, "max": None}])
        self.assertEqual(self.check(session, 2)["status"], "unmet")

    def test_a_later_action_other_than_close_refuses_the_reading_but_keeps_last_known(self):
        session = self.prepare()
        ref = {k: session.state()["observation"][k] for k in ("session_id", "tick")}
        self.assertEqual(session.execute("viser", TAKE[0], ref)["result"]["status"], "confirmed")
        check = self.check(session)
        self.assertEqual(check["status"], "unavailable")
        self.assertIn("viser", check["reason"])
        self.assertTrue(check["last_known"]["possibly_modified"])
        self.assertEqual(check["last_known"]["counts"], {ITEM: 14})
        self.assertEqual(check["last_known"]["request_id"], "sous#3")
        # le coffre, lui, n'est pas invalidé par un simple ``target`` (condition moins stricte)
        session.mission_define("m", 2, [STOCK])
        self.assertEqual(self.check(session, 2)["status"], "confirmed")

    def test_a_refusal_or_a_close_afterwards_does_not_matter_but_a_pending_wait_does(self):
        session = self.prepare()
        observation = self.engine.latest
        session.memory.begin(*session.scope, "refus", {"op": "execute"}, session_id=observation.session_id)
        session.memory.finish(*session.scope, "refus", {"status": "refused", "reason": "x", "action": None,
                                                        "role": None, "stage": 0})
        self.assertEqual(self.check(session)["status"], "confirmed")
        session.memory.begin(*session.scope, "attente", {"op": "execute"}, session_id=observation.session_id)
        with self.assertRaises(DeferredUnavailable) as caught:
            session.last_player_reading(observation)
        self.assertTrue(caught.exception.last_known["possibly_modified"])
        with self.assertRaises(Uncertain):  # la vérification exige d'abord de réconcilier l'attente
            self.check(session)

    def test_an_unknown_effect_is_never_a_proof(self):
        session = self.prepare()
        observation = self.engine.latest
        session.memory.begin(*session.scope, "inconnu", {"op": "execute"}, session_id=observation.session_id)
        session.memory.finish(*session.scope, "inconnu", {"status": "unknown", "action": None, "role": None,
                                                          "stage": 0})
        with self.assertRaises(Uncertain):
            session.last_player_reading(observation)
        self.assertEqual(self.check(session)["status"], "unavailable")

    def test_another_session_has_no_reading_and_no_last_known(self):
        self.prepare()
        other = self.session(game_view=True)
        other.mission_define("m", 2, [PLAYER])
        check = other.mission_verify("m", 2)["verification"]["checks"][0]
        self.assertEqual(check["status"], "unavailable")
        self.assertIn("aucune lecture antérieure", check["reason"])
        self.assertNotIn("last_known", check)

    def test_a_readable_current_inventory_still_wins(self):
        session = self.session(agent=follower(), game_view=False)
        session.mission_create("m", "x", None)
        session.mission_define("m", 1, [{**PLAYER, "min": 2, "max": 2}])
        evidence = self.check_open(session)
        self.assertEqual(evidence["evidence"], "current_reading")
        self.assertNotIn("request_id", evidence)

    @staticmethod
    def check_open(session):
        return session.mission_verify("m", 1)["verification"]["checks"][0]["evidence"]


class DeferredAgeTests(DeferredBase):
    def aged(self, session, seconds):
        real = session.memory.wall_clock
        return patch.object(session.memory, "wall_clock", side_effect=lambda: real() + seconds)

    def test_an_old_reading_is_not_asserted_but_remembered_for_the_player_and_the_chest(self):
        session = self.prepare([PLAYER, STOCK])
        with self.aged(session, DEFERRED_PROOF_MAX_AGE + 100):
            checks = session.mission_verify("m", 1)["verification"]["checks"]
        for check, content in zip(checks, ({ITEM: 14}, {}), strict=True):
            self.assertEqual(check["status"], "unavailable")
            self.assertIn("au-delà de 300 s", check["reason"])
            self.assertIn("pour vérifier", check["reason"])
            known = check["last_known"]
            self.assertEqual((known["counts"], known["request_id"], known["possibly_modified"]),
                             (content, "sous#3", False))
            self.assertGreater(known["age_seconds"], DEFERRED_PROOF_MAX_AGE)
        self.assertIn("rouvrir le coffre", checks[1]["reason"])

    def test_a_reading_within_the_limit_is_judged_and_announces_the_limit(self):
        session = self.prepare([PLAYER, STOCK])
        with self.aged(session, 200):
            checks = session.mission_verify("m", 1)["verification"]["checks"]
        for check in checks:
            self.assertEqual(check["status"], "confirmed")
            self.assertEqual(check["evidence"]["max_age_seconds"], 300)
            self.assertGreaterEqual(check["evidence"]["age_seconds"], 200)

    def test_the_limit_is_inclusive(self):
        session = self.prepare([STOCK])
        observation = self.engine.latest
        base = session.last_chest_reading(observation, CHEST)
        for age, status in ((300, "confirmed"), (300.5, "unavailable")):
            reading = {**base, "age_seconds": age}
            row = evaluate(STOCK, observation, {}, "", lambda chest, reading=reading: reading)
            self.assertEqual(row["status"], status)

    def test_an_old_and_invalidated_reading_keeps_the_invalidation_reason(self):
        session = self.prepare([STOCK])
        observation = self.engine.latest
        session.memory.begin(*session.scope, "plus-tard", {"op": "execute"}, session_id=observation.session_id)
        session.memory.finish(*session.scope, "plus-tard", {
            "status": "confirmed", "action": {"name": "transfer_exact", "args": {}}, "role": None, "stage": 0,
            "observation": observation.public()})
        with self.aged(session, 1000):
            check = session.mission_verify("m", 1)["verification"]["checks"][0]
        self.assertEqual(check["status"], "unavailable")
        self.assertIn("plus-tard", check["reason"])
        self.assertTrue(check["last_known"]["possibly_modified"])


class ConfirmedTransfersTests(Base):
    def test_a_delegated_sub_mission_lists_its_transfer_in_order(self):
        session = self.session(agent=follower())
        session.mission_create("m", "Prendre", None)
        self.assertEqual(session.mission_status("m")["confirmed_transfers"], [])
        session.delegate("m", "sous", "Prendre", {"steps": TAKE})
        listed = session.mission_status("m")["confirmed_transfers"]
        self.assertEqual(listed, [{"request_id": "sous#3", "direction": "take", "item": ITEM, "quantity": 12,
                                   "chest": CHEST}])
        before = session.mission_status("m")
        # Sans ``transfer`` : compteurs nuls (changement de valeur approuvé, 2026-12-15), comme ``transfer_status``.
        self.assertEqual((before["deposited_confirmed"], before["taken_confirmed"], before["remaining"]),
                         (None, None, None))

    def test_a_mission_with_transfer_lists_each_confirmed_transfer_and_keeps_the_tallies(self):
        transfer = json.loads((ROOT / "missions/transfer.example.json").read_text())
        session = self.session()
        session.mission_create("m", "Déposer", transfer)
        for step in range(30):
            session.mission_advance("m", f"s{step}")
            if session.mission_status("m")["status"] == "confirmed":
                break
        status = session.mission_status("m")
        self.assertEqual([t["direction"] for t in status["confirmed_transfers"]], ["take", "deposit"])
        self.assertEqual(status["deposited_confirmed"], 5)
        self.assertTrue(all(t["item"] == ITEM and t["chest"] is not None for t in status["confirmed_transfers"]))

    def test_direct_execution_is_listed_only_when_attached_to_the_mission(self):
        session = self.session()
        session.mission_create("m", "Prendre", None)
        for action in TAKE[:3]:
            ref = {k: session.state()["observation"][k] for k in ("session_id", "tick")}
            session.mission_execute("m", f"a-{action['name']}", action, ref)
        self.assertEqual(len(session.mission_status("m")["confirmed_transfers"]), 1)
        session.mission_create("autre", "Rien", None)
        self.assertEqual(session.mission_status("autre")["confirmed_transfers"], [])


class SummaryTests(Base):
    def populated(self):
        session = self.session(agent=follower())
        session.mission_create("m", "Prendre", None)
        session.delegate("m", "sous", "Prendre", {"steps": TAKE})
        return session

    def text(self, value):
        return json.dumps(value, ensure_ascii=False)

    def test_summary_replaces_every_observation_and_keeps_the_request_essentials(self):
        session = self.populated()
        full = session.mission_status("m")
        self.assertIn("menu_slot_centers", self.text(full))
        short = session.mission_status("m", summary=True)
        text = self.text(short)
        for gone in ("menu_slot_centers", "chest_slots", "player_slots", '"reading"', '"planned"', '"config"'):
            self.assertNotIn(gone, text)
        self.assertEqual(short["confirmed_transfers"], full["confirmed_transfers"])
        self.assertEqual(short["goals"], full["goals"])
        record = session.request_status("sous#3", summary=True)
        self.assertNotIn("menu_slot_centers", self.text(record))
        self.assertEqual(record["result"]["status"], "confirmed")
        self.assertEqual(record["request_id"], "sous#3")
        self.assertEqual(without_geometry({"a": [{"menu_slot_centers": 1, "b": 2}]}), {"a": [{"b": 2}]})

    def test_the_default_response_is_identical_byte_for_byte(self):
        session = self.populated()
        implicit, explicit = session.mission_status("m"), session.mission_status("m", summary=False)
        self.assertEqual(self.text(implicit), self.text(explicit))
        self.assertEqual(self.text(session.request_status("sous#3")),
                         self.text(session.request_status("sous#3", summary=False)))
        self.assertEqual(self.text(session.dispatch("mission_status", {"mission_id": "m"})), self.text(implicit))
        self.assertIn("menu_slot_centers", self.text(implicit))

    def test_summary_must_be_a_boolean(self):
        session = self.populated()
        for bad in (1, "true", None):
            with self.assertRaises(Uncertain):
                session.mission_status("m", summary=bad)

    def test_size_measurement(self):
        """Mesure rapportée : trois étapes (open, transfer_exact, close) avec 63 centres de cases par menu lu."""
        session = self.session(agent=follower())
        ref = {k: session.state()["observation"][k] for k in ("session_id", "tick")}
        session.execute("viser", TAKE[0], ref)  # hors mission : la sous-mission part du coffre visé
        session.mission_create("m", "Prendre", None)
        session.delegate("m", "sous", "Prendre", {"steps": TAKE[1:]})
        full = len(self.text(session.mission_status("m")))
        short = len(self.text(session.mission_status("m", summary=True)))
        self.assertLess(short, full)
        print(f"\n[mesure summary] mission_status de 3 étapes : {full} octets, résumé {short} octets")

    def test_json_lines_accepts_the_optional_argument_and_rejects_unknown_ones(self):
        session = self.populated()
        lines = [json.dumps({"version": 1, "op": "mission_status", "mission_id": "m", "summary": True}) + "\n",
                 json.dumps({"version": 1, "op": "mission_status", "mission_id": "m"}) + "\n",
                 json.dumps({"version": 1, "op": "mission_status", "mission_id": "m", "extra": 1}) + "\n",
                 json.dumps({"version": 1, "op": "memory", "dimension": "minecraft:overworld", "filters": {},
                             "summary": True}) + "\n"]
        out = io.StringIO()
        serve(self.engine, iter(lines), out, None, session)
        short, full, extra, memory = (json.loads(line) for line in out.getvalue().splitlines())
        self.assertNotIn("menu_slot_centers", json.dumps(short))
        self.assertIn("menu_slot_centers", json.dumps(full))
        self.assertIn("error", extra)
        self.assertIn("error", memory)

    def test_mcp_schema_and_calls(self):
        session = self.populated()
        tools = tools_for(self.engine, None, session)
        for name, required in (("mission_status", ["mission_id"]), ("request_status", ["request_id"])):
            schema = tools[f"minecraftia_{name}"]["inputSchema"]
            self.assertEqual(schema["properties"]["summary"], {"type": "boolean"})
            self.assertEqual(schema["required"], required)
            self.assertFalse(schema["additionalProperties"])
        self.assertEqual(tools["minecraftia_mission_advance"]["inputSchema"]["required"], ["mission_id", "request_id"])

        def call(name, **arguments):
            reply = tool_result(self.engine, None, tools, {"name": f"minecraftia_{name}", "arguments": arguments},
                                session)
            return reply["result"]
        full, short = call("mission_status", mission_id="m"), call("mission_status", mission_id="m", summary=True)
        self.assertIn("menu_slot_centers", json.dumps(full["structuredContent"]))
        self.assertNotIn("menu_slot_centers", json.dumps(short["structuredContent"]))
        self.assertTrue(call("mission_status", mission_id="m", summary="oui")["isError"])
        self.assertTrue(call("mission_status", summary=True)["isError"])  # mission_id reste obligatoire
        self.assertTrue(call("mission_status", mission_id="m", extra=1)["isError"])
        self.assertNotIn("menu_slot_centers", json.dumps(call("request_status", request_id="sous#3",
                                                              summary=True)["structuredContent"]))
        self.assertIn("offered", tools["minecraftia_context"]["description"])
        self.assertIn("revérifie", tools["minecraftia_delegate"]["description"])


if __name__ == "__main__":
    unittest.main()
