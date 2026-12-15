import json
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.engine import Engine
from minecraftia.manager import MANAGED_OPERATIONS, ManagedSession, abandon_request
from minecraftia.mcp import tools_for
from minecraftia.memory import WorldMemory
from minecraftia.protocol import dispatch
from minecraftia.simulation import ITEM, make_simulation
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
        self.assertEqual(session.mission_status("collecte")["taken_confirmed"], 0)  # avec transfer : inchangé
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

    @staticmethod
    def follower():
        """Agent local qui choisit la première action permise de l'étape."""
        agent = Mock()
        agent.decide.side_effect = lambda objective, state, caps: {"kind": "action",
                                                                     **objective["permitted_actions"][0]}
        return agent

    SUB_MISSION = [{"name": "target", "args": {"target": [102, 65, 100]}}, {"name": "open", "args": {}},
                   {"name": "transfer_exact", "args": {"direction": "take", "item": ITEM, "quantity": 12}},
                   {"name": "close", "args": {}}]

    def test_a_delegated_sub_mission_chains_its_steps_in_one_call_and_replays_without_sending(self):
        agent = self.follower()
        session = self.session(agent=agent)
        session.mission_create("collecte", "Prendre les lingots de la source", None)
        criteria = {"steps": self.SUB_MISSION}
        with patch.object(self.engine.backend, "execute", wraps=self.engine.backend.execute) as sender:
            result = session.delegate("collecte", "sous", "Prendre les lingots de la source", criteria)
            self.assertEqual((result["status"], result["completed"], result["total"]), ("confirmed", 4, 4))
            self.assertEqual([step["request_id"] for step in result["steps"]], [f"sous#{n}" for n in range(1, 5)])
            self.assertEqual(sender.call_count, 4)
            self.assertEqual(agent.decide.call_count, 4)
            self.assertEqual(agent.decide.call_args_list[2].args[0]["step"], 3)
            self.assertEqual(session.delegate("collecte", "sous", "Prendre les lingots de la source", criteria),
                             result)
            self.assertEqual(sender.call_count, 4)  # rejouée : aucune entrée renvoyée, aucune inférence
            self.assertEqual(agent.decide.call_count, 4)
        self.assertEqual(session.request_status("sous#3")["result"]["status"], "confirmed")
        with self.assertRaises(Uncertain):  # même identifiant, autre plan
            session.delegate("collecte", "sous", "Prendre les lingots de la source", {"steps": self.SUB_MISSION[:2]})
        with self.assertRaises(Uncertain):  # l'identifiant d'une étape n'est pas réutilisable comme sous-mission
            session.delegate("collecte", "sous#1", "Autre", {"steps": self.SUB_MISSION[:1]})

    def test_a_sub_mission_stops_at_the_first_step_that_is_not_confirmed(self):
        agent = self.follower()
        session = self.session(agent=agent)
        session.mission_create("collecte", "Prendre les lingots", None)
        steps = [self.SUB_MISSION[0], self.SUB_MISSION[2], self.SUB_MISSION[3]]  # transfert sans ouverture
        with patch.object(self.engine.backend, "execute", wraps=self.engine.backend.execute) as sender:
            result = session.delegate("collecte", "sans-ouverture", "Prendre les lingots", {"steps": steps})
            self.assertEqual(result["status"], "refused")
            self.assertEqual((result["completed"], len(result["steps"])), (1, 2))
            self.assertEqual(sender.call_count, 1)  # seule la visée a été envoyée
        agent.decide.side_effect = None
        agent.decide.return_value = {"kind": "no_decision", "reason": "Rien de sûr."}
        refused = session.delegate("collecte", "abstention", "Prendre", {"steps": self.SUB_MISSION})
        self.assertEqual((refused["status"], refused["completed"]), ("refused", 0))
        self.assertEqual(refused["steps"][0]["reason"], "Rien de sûr.")
        with self.assertRaises(Uncertain):
            session.delegate("collecte", "vide", "Prendre", {"steps": []})
        with self.assertRaises(Uncertain):
            session.delegate("collecte", "trop", "Prendre", {"steps": [self.SUB_MISSION[3]] * 9})

    def test_an_uncertain_step_ends_the_sub_mission_and_blocks_the_next_one(self):
        session = self.session("uncertain", agent=self.follower())
        session.mission_create("collecte", "Prendre", None)
        result = session.delegate("collecte", "incertaine", "Prendre", {"steps": self.SUB_MISSION})
        self.assertIn(result["status"], ("uncertain", "refused"))
        if result["status"] == "uncertain":
            self.assertEqual(result["steps"][-1]["status"], "uncertain")
            following = session.delegate("collecte", "suivante", "Prendre", {"steps": self.SUB_MISSION[3:]})
            self.assertEqual((following["status"], following["completed"]), ("refused", 0))
            self.assertIn("réconcili", following["steps"][0]["reason"])

    def test_the_mcp_schema_publishes_sub_missions(self):
        session = self.session(agent=self.follower())
        tools = tools_for(self.engine, session.agent, session)
        delegate = next(tool for tool in tools.values() if tool["name"].endswith("delegate"))
        options = delegate["inputSchema"]["properties"]["criteria"]["anyOf"]
        self.assertTrue(any("steps" in option.get("properties", {}) for option in options))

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


WINDOW = {"window": "Minecraft", "pid": 4242, "hwnd": 1717, "focused": True, "integrated": False}


class CrossProcessReconcileTests(unittest.TestCase):
    """Réconciliation d'une attente laissée par un processus terminé (nouvelle session, même fenêtre de jeu)."""

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.database = Path(folder.name) / "worlds.sqlite3"
        self.config = Config.load(ROOT / "config.example.json")
        self.backend = make_simulation(self.config)
        self.attach_window(self.backend, WINDOW)
        self.chest = tuple(self.config.chests[0])

    @staticmethod
    def attach_window(backend, metadata):
        original = type(backend).observe

        def observe():
            state = original(backend)
            return replace(state, metadata=dict(metadata)) if metadata is not None else state

        backend.observe = observe

    def session(self, backend=None, world="test", config=None):
        config = config or self.config
        engine = Engine(config, backend or self.backend)
        self.engine = engine
        return ManagedSession(engine, WorldMemory(self.database), world, "simulation")

    @staticmethod
    def ref(session):
        observation = session.state()["observation"]
        return {key: observation[key] for key in ("session_id", "tick")}

    def leave_pending(self, session, request_id, action, *, apply=True):
        """Émet ``action`` (appliquée ou non par le simulateur) puis perd la preuve : requête incertaine."""
        sender = self.backend.execute if apply else (lambda *_: None)
        with patch.object(self.backend, "execute", side_effect=sender), \
                patch.object(self.engine, "confirm", side_effect=Uncertain("Observation indisponible")):
            result = session.execute(request_id, action, self.ref(session))
        self.assertEqual(result["status"], "uncertain")
        self.assertEqual(session.request_status(request_id)["status"], "uncertain")

    def prepare_open(self, session):
        target = {"name": "target", "args": {"target": list(self.chest)}}
        self.assertEqual(session.execute("aim", target, self.ref(session))["result"]["status"], "confirmed")
        return {"name": "open", "args": {}}

    def new_process(self, **kwargs):
        """Même jeu et même fenêtre, nouvelle session d'observation : tout l'état du processus précédent est perdu."""
        self.backend.session_id = "new-process-session"
        return self.session(**kwargs)

    def test_effect_present_in_a_new_process_is_confirmed_without_input(self):
        first = self.session()
        action = self.prepare_open(first)
        self.leave_pending(first, "open", action)
        reopened = self.new_process()
        self.assertTrue(reopened.state()["suspended"])
        with patch.object(self.backend, "execute") as sender:
            result = reopened.request_reconcile("open")
            sender.assert_not_called()
        self.assertEqual(result["status"], "finished")
        self.assertEqual(result["result"]["status"], "confirmed")
        self.assertEqual(result["result"]["observation"]["open_chest"], list(self.chest))
        self.assertFalse(reopened.state()["suspended"])
        self.assertEqual(reopened.request_reconcile("open"), result)
        close = {"name": "close", "args": {}}  # le monde de mémoire est libéré : l'action suivante est acceptée
        self.assertEqual(reopened.execute("after", close, self.ref(reopened))["result"]["status"], "confirmed")

    def test_state_without_the_effect_keeps_the_block(self):
        first = self.session()
        action = self.prepare_open(first)
        self.leave_pending(first, "open", action, apply=False)  # l'entrée n'a rien produit : vue de jeu inchangée
        reopened = self.new_process()
        with patch.object(self.backend, "execute") as sender:
            with self.assertRaisesRegex(Uncertain, "absence d’effet"):
                reopened.request_reconcile("open")
            sender.assert_not_called()
        self.assertTrue(reopened.state()["suspended"])
        self.assertEqual(reopened.state()["pending_request_id"], "open")
        with self.assertRaises(Uncertain):  # toute autre action reste refusée
            reopened.execute("retry", action, self.ref(reopened))

    def test_inconsistent_state_keeps_the_block(self):
        first = self.session()
        action = self.prepare_open(first)
        self.leave_pending(first, "open", action)
        self.backend.reading = replace(self.backend.reading, position=(103.5, 65.0, 100.5))  # joueur déplacé
        reopened = self.new_process()
        with self.assertRaises(Uncertain):
            reopened.request_reconcile("open")
        self.assertEqual(reopened.memory.pending(*reopened.scope)["request_id"], "open")

    def test_other_world_or_dimension_cannot_lift_the_wait(self):
        first = self.session()
        action = self.prepare_open(first)
        self.leave_pending(first, "open", action)
        other_world = self.new_process(world="autre")
        with self.assertRaisesRegex(Uncertain, "inconnue"):
            other_world.request_reconcile("open")
        nether = replace(self.config, dimension="minecraft:the_nether")
        with self.assertRaisesRegex(Uncertain, "inconnue"):
            self.session(config=nether).request_reconcile("open")
        self.backend.reading = replace(self.backend.reading, dimension="minecraft:the_nether")
        reopened = self.new_process()  # même portée, mais la lecture fraîche vient d'une autre dimension
        with self.assertRaises(Uncertain):
            reopened.request_reconcile("open")
        self.assertEqual(self.session().memory.pending(reopened.world, self.config.dimension)["request_id"], "open")

    def test_connection_context_must_be_established_and_identical(self):
        first = self.session()
        action = self.prepare_open(first)
        self.leave_pending(first, "open", action)
        for window in ({**WINDOW, "pid": 1}, {**WINDOW, "hwnd": 2}, {**WINDOW, "window": "Autre"},
                       {**WINDOW, "integrated": True}):
            with self.subTest(window=window):
                backend = make_simulation(self.config)
                backend.open_chest, backend.reading = self.backend.open_chest, self.backend.reading
                backend.chests, backend.player = self.backend.chests, self.backend.player
                self.attach_window(backend, window)
                with self.assertRaises(Uncertain):
                    self.session(backend).request_reconcile("open")
        bare = make_simulation(self.config)  # sans métadonnées de fenêtre : rien ne rattache la session à l'ancienne
        bare.open_chest, bare.reading = self.backend.open_chest, self.backend.reading
        bare.chests, bare.player = self.backend.chests, self.backend.player
        with self.assertRaisesRegex(Uncertain, "connexion"):
            self.session(bare).request_reconcile("open")
        self.assertTrue(self.session().state()["suspended"])

    def test_same_session_still_requires_a_later_tick(self):
        session = self.session()
        action = self.prepare_open(session)
        self.leave_pending(session, "open", action)
        recovered = self.session()  # même backend, même session d'observation
        with patch.object(self.backend, "observe", side_effect=lambda: replace(
                type(self.backend).observe(self.backend), tick=0, metadata=dict(WINDOW))):
            with self.assertRaisesRegex(Uncertain, "même session"):
                recovered.request_reconcile("open")
        self.assertEqual(recovered.request_reconcile("open")["result"]["status"], "confirmed")

    def deposit_pending(self, session, *, apply=True):
        action = self.prepare_open(session)
        self.assertEqual(session.execute("open", action, self.ref(session))["result"]["status"], "confirmed")
        transfer = {"name": "transfer_exact",
                    "args": {"direction": "take", "item": ITEM, "quantity": 5}}
        self.leave_pending(session, "take", transfer, apply=apply)

    def test_exact_transfer_in_a_new_process_is_confirmed_by_the_persisted_reference(self):
        first = self.session()
        self.deposit_pending(first)
        reopened = self.new_process()
        with patch.object(self.backend, "execute") as sender:
            result = reopened.request_reconcile("take")
            sender.assert_not_called()
        self.assertEqual(result["result"]["status"], "confirmed")
        self.assertFalse(reopened.state()["suspended"])

    def test_uncertain_transfer_in_a_new_process_keeps_the_block(self):
        for label, tweak in (
            ("non appliqué", None),
            ("partiel", lambda: self.backend.player.__setitem__(0, (ITEM, 4))),  # 2 + 2 au lieu de 2 + 5
            ("surplus", lambda: self.backend.player.__setitem__(1, (ITEM, 1))),
        ):
            with self.subTest(label):
                self.setUp()
                first = self.session()
                self.deposit_pending(first, apply=tweak is not None)
                if tweak is not None:
                    tweak()
                reopened = self.new_process()
                with patch.object(self.backend, "execute") as sender:
                    with self.assertRaises(Uncertain):
                        reopened.request_reconcile("take")
                    sender.assert_not_called()
                self.assertTrue(reopened.state()["suspended"])

    def test_double_chest_partner_survives_the_json_round_trip(self):
        partner = tuple(self.config.chests[1])
        self.attach_window(self.backend, {**WINDOW, "target_chest_partner": partner, "open_chest_partner": partner})
        first = self.session()
        action = self.prepare_open(first)
        self.leave_pending(first, "open", action)
        result = self.new_process().request_reconcile("open")
        self.assertEqual(result["result"]["status"], "confirmed")


class AbandonTests(unittest.TestCase):
    """Abandon explicite d'une attente (opération d'opérateur) : effet inconnu, aucune entrée, mission suspendue."""

    setUp = CrossProcessReconcileTests.setUp
    attach_window = vars(CrossProcessReconcileTests)["attach_window"]
    session = CrossProcessReconcileTests.session
    ref = vars(CrossProcessReconcileTests)["ref"]
    leave_pending = CrossProcessReconcileTests.leave_pending
    prepare_open = CrossProcessReconcileTests.prepare_open
    new_process = CrossProcessReconcileTests.new_process

    def abandoned_open(self, mission=None, *, apply=False):
        """Un ``open`` incertain laissé par un processus terminé ; ``apply`` : l'entrée a (ou non) produit son effet."""
        first = self.session()
        action = self.prepare_open(first)
        self.first_ref = self.ref(first)
        if mission is None:
            self.leave_pending(first, "open", action, apply=apply)
        else:
            first.mission_create(mission, "Ouvrir le coffre", None)
            sender = self.backend.execute if apply else (lambda *_: None)
            with patch.object(self.backend, "execute", side_effect=sender), \
                    patch.object(self.engine, "confirm", side_effect=Uncertain("Observation indisponible")):
                self.assertEqual(first.mission_execute(mission, "open", action, self.first_ref)["status"],
                                 "uncertain")
        return action

    def abandon(self, session, request_id="open", **kwargs):
        with patch.object(self.backend, "execute") as sender:
            result = abandon_request(session.memory, session.world, session.dimension, request_id, **kwargs)
            sender.assert_not_called()
        return result

    def test_abandon_frees_the_world_without_input_and_records_unknown_effect(self):
        action = self.abandoned_open()
        reopened = self.new_process()
        with self.assertRaisesRegex(Uncertain, "Réconcilier la requête open"):
            reopened.execute("blocked", action, self.ref(reopened))
        record = self.abandon(reopened)
        self.assertEqual(record["status"], "abandoned")
        self.assertEqual(record["result"]["status"], "unknown")
        self.assertEqual(record["result"]["action"], action)
        self.assertEqual(record["result"]["abandoned"]["previous_status"], "uncertain")
        self.assertIn("inconnu", record["result"]["reason"])
        self.assertEqual(reopened.request_status("open"), record)
        self.assertFalse(reopened.state()["suspended"])
        self.assertIsNone(reopened.memory.pending(*reopened.scope))
        self.assertIsNone(reopened.context()["pending"])
        # même action : nouvelle requête, nouvel identifiant, observation fraîche ; l'ancienne n'est jamais renvoyée
        with patch.object(self.backend, "execute", wraps=self.backend.execute) as sender:
            result = reopened.execute("reopen", action, self.ref(reopened))
            self.assertEqual(sender.call_count, 1)
        self.assertEqual(result["result"]["status"], "confirmed")
        self.assertEqual(reopened.request_status("open"), record)

    def test_abandoned_request_is_never_replayed_or_reconciled(self):
        action = self.abandoned_open()
        reopened = self.new_process()
        record = self.abandon(reopened)
        with patch.object(self.backend, "execute") as sender:
            self.assertEqual(reopened.execute("open", action, record["request"]["observation"]), record)
            self.assertEqual(reopened.request_reconcile("open"), record)
            sender.assert_not_called()
        with self.assertRaises(Uncertain):  # le résultat ne peut plus être réécrit
            reopened.memory.finish(*reopened.scope, "open", {"status": "confirmed"}, status="finished",
                                   reconcile=True)
        self.assertEqual(reopened.request_status("open"), record)

    def test_abandon_is_idempotent(self):
        self.abandoned_open()
        reopened = self.new_process()
        first = self.abandon(reopened, reason="Premier motif")
        again = self.abandon(reopened, reason="Autre motif")
        self.assertEqual(again, first)
        self.assertEqual(again["result"]["reason"], "Premier motif")

    def test_mission_is_suspended_with_the_reason_until_a_new_request(self):
        action = self.abandoned_open("ouvrir")
        reopened = self.new_process()
        self.assertEqual(reopened.mission_status("ouvrir")["status"], "suspended")
        self.abandon(reopened, reason="Fenêtre disparue, effet inconnu.")
        status = reopened.mission_status("ouvrir")
        self.assertEqual(status["status"], "suspended")
        self.assertEqual(status["abandoned_request_id"], "open")
        self.assertEqual(status["suspension_reason"], "Fenêtre disparue, effet inconnu.")
        self.assertIsNone(status["pending_request_id"])
        self.assertEqual(status["requests"][0]["status"], "abandoned")
        result = reopened.mission_execute("ouvrir", "reopen", action, self.ref(reopened))
        self.assertEqual(result["result"]["status"], "confirmed")
        status = reopened.mission_status("ouvrir")
        self.assertEqual((status["status"], status["abandoned_request_id"]), ("in_progress", None))

    def test_finished_request_cannot_be_abandoned(self):
        session = self.session()
        action = self.prepare_open(session)
        self.assertEqual(session.execute("open", action, self.ref(session))["status"], "finished")
        with self.assertRaisesRegex(Uncertain, "en attente ou incertaine"):
            self.abandon(session)
        self.assertEqual(session.request_status("open")["status"], "finished")

    def test_unknown_request_or_other_world_is_refused_and_nothing_changes(self):
        self.abandoned_open()
        reopened = self.new_process()
        with self.assertRaisesRegex(Uncertain, "inconnue"):
            self.abandon(reopened, "absent")
        with self.assertRaisesRegex(Uncertain, "inconnue"):
            abandon_request(reopened.memory, "simulation.autre", reopened.dimension, "open")
        with self.assertRaisesRegex(Uncertain, "inconnue"):
            abandon_request(reopened.memory, reopened.world, "minecraft:the_nether", "open")
        self.assertEqual(reopened.memory.pending(*reopened.scope)["request_id"], "open")
        self.assertEqual(reopened.request_status("open")["status"], "uncertain")

    def test_abandon_only_touches_the_designated_request(self):
        self.abandoned_open()
        reopened = self.new_process()
        reopened.memory.begin("simulation.autre", reopened.dimension, "open", {"op": "execute"}, session_id="s2")
        self.abandon(reopened, "open")
        self.assertEqual(reopened.memory.pending("simulation.autre", reopened.dimension)["request_id"], "open")
        self.assertEqual(reopened.memory.get("simulation.autre", reopened.dimension, "open")["status"], "pending")

    def test_invalid_reason_is_refused(self):
        self.abandoned_open()
        reopened = self.new_process()
        with self.assertRaises(Uncertain):
            reopened.memory.abandon(*reopened.scope, "open", reason="")
        self.assertEqual(reopened.request_status("open")["status"], "uncertain")

    def test_json_and_mcp_cannot_abandon(self):
        self.abandoned_open()
        reopened = self.new_process()
        self.assertNotIn("request_abandon", MANAGED_OPERATIONS)
        for operation in ("request_abandon", "abandon"):
            for extra in ({}, {"request_id": "open"}):
                request = {"version": 1, "op": operation, **extra}
                with self.assertRaisesRegex(Uncertain, "Opération inconnue"):
                    dispatch(self.engine, request, None, reopened)
        names = set(tools_for(self.engine, None, reopened))
        self.assertFalse([name for name in names if "abandon" in name])
        self.assertEqual(reopened.request_status("open")["status"], "uncertain")
