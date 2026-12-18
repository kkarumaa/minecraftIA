"""Lot E6.6 : ``mc.py json --screen`` et ``mc.py mcp --screen`` (backend écran exposé au protocole v1).

Résultats **en simulation** : bureau et jeu simulés (``FakeDesktop``, ``ChestGame``), horloge réelle car ``Engine``
compare l'âge des trames à ``time.monotonic``. Aucune fenêtre Minecraft, aucune entrée envoyée au système."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.minecraft_control import INPUT_LOCK_HELD_MESSAGE, InputLockHeld, Windows
from runtime.screen_control import EXECUTION_QUALIFICATION

from cli_support import load_cli, shared_cli
from minecraftia.manager import ManagedSession
from minecraftia.screen_contracts import CursorState
from minecraftia.screen_input import LEFT_BUTTON, RIGHT_BUTTON
from test_engine_screen import TARGET, EngineCase, ExecutionCase

TAKE = {"direction": "take", "item": "minecraft:cobblestone", "quantity": 64}
TRANSFER_EFFECT = ("shift", 1, ("minecraft:cobblestone", 64), 64)


class ServeCase(ExecutionCase):
    """Sert un script de requêtes à ``serve_screen`` sur le ``ScreenControl`` simulé de ``ExecutionCase``."""

    COMMAND = "json"

    def setUp(self):
        super().setUp()
        self.cli = shared_cli()  # les tests de ``ServeCase`` ne modifient pas le module
        self.tmp = Path(tempfile.mkdtemp(prefix="mc-serve-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        data = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        data["screen"] = {"instance_dir": str(self.tmp)}
        self.config_path = self.tmp / "config.json"
        self.config_path.write_text(json.dumps(data), encoding="utf-8")
        self.out = io.StringIO()
        self.chosen = []

    def responses(self):
        return [json.loads(line) for line in self.out.getvalue().splitlines()]

    def serve(self, steps, command=None):
        """``steps`` : fonctions ``() -> dict`` évaluées paresseusement, après la réponse précédente."""
        command = command or self.COMMAND
        args = Namespace(command=command, config=self.config_path, hwnd=None, screen=True, world="w",
                         memory=self.tmp / "worlds.sqlite3", agent_config=None, profile=None, telemetry=None,
                         session_id=None, qualified_trial=None)

        def lines():
            for step in steps:
                yield json.dumps(step()) + "\n"

        def choose(hwnd, criteria):
            self.chosen.append(hwnd)
            return TARGET

        with contextlib.redirect_stderr(io.StringIO()) as banner:
            self.cli.serve_screen(args, desktop=SimpleNamespace(choose=choose),
                                  build=lambda hwnd, **options: self.control, make_layout=lambda hwnd: None,
                                  reports=self.tmp / "reports", source=lines(), destination=self.out)
        self.banner = banner.getvalue()

    def results(self):
        return [r.get("result") for r in self.responses()]

    def journal(self):
        files = sorted((self.tmp / "reports").glob("screen-*.jsonl"))
        self.assertEqual(len(files), 1)
        return [json.loads(line) for line in files[0].read_text(encoding="utf-8").splitlines()]

    def inputs(self):
        return [event for event in self.log if event[0] in ("key", "button", "move", "point", "focus")]


class TestJsonJourney(ServeCase):
    def reference(self, index=-1):
        observation = self.responses()[index]["result"]["observation"]
        return {"session_id": observation["session_id"], "tick": observation["tick"]}

    def state(self):
        return {"version": 1, "op": "state"}

    def execute(self, request_id, name, args=None, index=-1):
        return lambda: {"version": 1, "op": "execute", "request_id": request_id,
                        "action": {"name": name, "args": args or {}}, "observation": self.reference(index)}

    def mission_execute(self, request_id, name, args=None):
        return lambda: {"version": 1, "op": "mission_execute", "mission_id": "m", "request_id": request_id,
                        "action": {"name": name, "args": args or {}}, "observation": self.reference()}

    def test_a_mission_runs_from_the_request_to_a_verified_result_through_the_public_circuit(self):
        criteria = [
            {"id": f"c-{name}", "kind": "action_effect", "request_id": f"r-{name}",
             "action": {"name": name, "args": args}}
            for name, args in (("open", {}), ("transfer_exact", TAKE), ("close", {}))
        ] + [{"id": "c-view", "kind": "state", "field": "screen", "equals": "jeu"}]
        self.serve([
            self.state,
            lambda: {"version": 1, "op": "mission_create", "mission_id": "m", "objective": "Vider le coffre",
                     "transfer": None},
            lambda: {"version": 1, "op": "mission_define", "mission_id": "m", "revision": 1, "criteria": criteria},
            self.state, self.mission_execute("r-open", "open"),
            self.state, self.mission_execute("r-transfer_exact", "transfer_exact", TAKE),
            self.state, self.mission_execute("r-close", "close"),
            lambda: {"version": 1, "op": "mission_verify", "mission_id": "m", "revision": 1},
            lambda: {"version": 1, "op": "mission_status", "mission_id": "m"},
        ])
        responses = self.responses()
        self.assertNotIn("error", {key for r in responses for key in r}, responses)
        results = self.results()
        for index in (4, 6, 8):
            self.assertEqual(results[index]["result"]["status"], "confirmed", results[index])
        self.assertEqual(results[9]["verification"]["status"], "confirmed", results[9])
        self.assertEqual((results[10]["status"], results[10]["goals"]["verification"]["status"]),
                         ("confirmed", "confirmed"))
        self.assertEqual(self.game.effects, ["open", TRANSFER_EFFECT, "close"])
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 1)
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 1)  # un seul clic, jamais renvoyé
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.desktop.locks, ["lock", ("unlock", "mutex")])  # verrou unique pris puis rendu

    def test_a_mission_created_with_night_keeps_the_preference_on_the_screen_backend(self):
        self.serve([
            self.state,
            lambda: {"version": 1, "op": "mission_create", "mission_id": "m", "objective": "Vider le coffre",
                     "transfer": None, "night": "sleep"},
            lambda: {"version": 1, "op": "mission_status", "mission_id": "m"},
        ])
        responses = self.responses()
        self.assertNotIn("error", {key for r in responses for key in r}, responses)
        results = self.results()
        self.assertEqual(results[1]["mission"]["night"], "sleep", results[1])
        self.assertEqual(results[2]["mission"]["night"], "sleep", results[2])

    def test_the_memory_is_the_one_of_the_other_backends_with_a_screen_prefixed_world(self):
        from minecraftia.memory import WorldMemory

        self.serve([self.state, {"version": 1, "op": "context"}.copy, self.state])
        context = self.results()[1]
        self.assertEqual((context["world"], context["backend"]), ("screen.w", "screen"))
        facts = WorldMemory(self.tmp / "worlds.sqlite3").query("screen.w", "minecraft:overworld")
        self.assertTrue(facts)  # les observations de l'écran sont mémorisées sous le monde préfixé
        self.assertEqual(WorldMemory(self.tmp / "worlds.sqlite3").query("simulation.w", "minecraft:overworld"), [])

    def test_the_journal_records_requests_responses_and_the_control_entries_in_reports(self):
        self.serve([self.state, self.execute("r1", "open")])
        events = self.journal()
        self.assertEqual(events[0]["event"], "start")
        self.assertEqual(events[0]["qualified"], ["close", "open", "transfer_exact"])
        self.assertEqual([e["event"] for e in events if e["event"] in ("request", "response")],
                         ["request", "response", "request", "response"])
        self.assertTrue(any(e["event"] == "control" for e in events))
        self.assertEqual((events[-1]["event"], events[-1]["status"]), ("closed", "closed"))
        self.assertEqual(self.chosen, [None])
        self.assertIn("F8", self.banner)  # l'avertissement va sur l'erreur standard : stdout reste le protocole

    def test_the_context_is_additive_and_describes_each_capability_execution(self):
        # État « avant toute lecture » : la lecture automatique de ``context`` (2026-12-15) est désactivée ici.
        with mock.patch.object(ManagedSession, "ensure_reading", return_value=None):
            self.serve([lambda: {"version": 1, "op": "context"}, self.state,
                        lambda: {"version": 1, "op": "context"}])
        before, _, after = self.results()
        context = before["observation"]
        for key in ("world", "dimension", "backend", "permissions", "capabilities", "criteria_schema",
                    "local_profile", "pending"):  # clés existantes conservées
            self.assertIn(key, before)
        self.assertEqual(before["capabilities"], [])  # aucune lecture : rien d'offert
        self.assertEqual((context["mode"], context["observed"]), ("observe_only", False))
        for key in ("available", "removed", "profile", "menu_titles", "require_day"):
            self.assertIn(key, context)
        execution = context["execution"]
        self.assertEqual((execution["backend"], execution["qualification"]), ("screen", "screen_operator_trial"))
        self.assertEqual((execution["suspended"], execution["stack_pending"]), (None, False))
        entries = execution["capabilities"]
        self.assertEqual(set(entries), {"walk", "look", "navigate", "target", "open", "close", "sleep",
                                        "transfer_exact", "place_block"})
        # Poser un bloc (docs/monde-poser.md) : jamais offert sans permission ``placing`` de la session.
        self.assertFalse(entries["place_block"]["offered"])
        for name in ("open", "close"):
            self.assertEqual((entries[name]["executable"], entries[name]["level"]), (True, "direct"))
            self.assertIn("10.13", entries[name]["reference"])
        self.assertEqual((entries["transfer_exact"]["executable"], entries["transfer_exact"]["level"]),
                         (True, "direct"))
        self.assertIn("10.20", entries["transfer_exact"]["reference"])
        for name in ("walk", "look", "navigate", "target", "sleep"):
            self.assertEqual((entries[name]["executable"], entries[name]["level"]), (False, "none"))
            self.assertFalse(entries[name]["offered"])
        self.assertTrue(all(entry["backend"] == "screen" for entry in entries.values()))
        self.assertFalse(any(entry["offered"] for entry in entries.values()))
        self.assertNotIn(str(self.tmp), json.dumps(execution))  # ni chemin ni coordonnée dans le bloc d'exécution
        offered = after["observation"]["execution"]["capabilities"]
        expected = {"open", "close", "transfer_exact"}  # le masque d'observation retire seulement ce qui est illisible
        self.assertEqual({name for name, entry in offered.items() if entry["offered"]}, expected)
        self.assertEqual({item["name"] for item in after["capabilities"]}, expected)
        self.assertEqual(after["capabilities"][0]["qualification"], "screen_operator_trial")

    def test_a_client_that_ignores_the_new_keys_still_reads_the_same_answers(self):
        self.serve([self.state, lambda: {"version": 1, "op": "capabilities"}])
        state, capabilities = self.responses()
        self.assertEqual(set(state["result"]), {"observation", "suspended", "pending_request_id"})
        self.assertEqual(state["version"], 1)
        entry = capabilities["result"]["capabilities"][0]
        for key in ("name", "description", "preconditions", "evidence", "reconcile", "qualification", "parameters",
                    "limits"):
            self.assertIn(key, entry)
        self.assertTrue(entry["limits"]["executable"])
        self.assertIn("ScreenControl", entry["limits"]["execution"])
        self.assertNotIn("non branchée", entry["limits"]["execution"])

    def test_the_execution_table_is_the_one_of_the_documented_qualification(self):
        self.assertEqual({name: level for name, (level, _, _) in EXECUTION_QUALIFICATION.items()},
                         {"open": "direct", "close": "direct", "transfer_exact": "direct",
                          "place_block": "simulation"})

    def test_actions_without_a_proper_observation_or_capability_are_refused_before_any_input(self):
        stale = {"session_id": "autre", "tick": 3}
        self.serve([
            lambda: {"version": 1, "op": "execute", "request_id": "a", "action": {"name": "open", "args": {}},
                     "observation": stale},
            self.state,
            self.execute("b", "look", {"dx": 1, "dy": 1}, index=1),
            self.execute("c", "transfer_exact", TAKE, index=1),
        ])
        responses = self.responses()
        self.assertIn("error", responses[0])
        self.assertEqual(responses[2]["result"]["result"]["status"], "refused")
        self.assertIn("Capacité indisponible", responses[2]["result"]["result"]["reason"])
        self.assertEqual(responses[3]["result"]["result"]["status"], "refused")
        self.assertEqual(self.inputs(), [])
        self.assertEqual(self.game.effects, [])

    def test_an_unproven_transfer_blocks_every_action_until_reconcile_reads_it_without_resending(self):
        real = self.control._read_for_maintenance
        self.control.max_rereads = 1

        def no_proof_after_the_click():
            self.control._read_for_maintenance = lambda **options: (
                None if self.presses(LEFT_BUTTON) else real(**options))
            return self.execute("take", "transfer_exact", TAKE)()

        def restore_reads():
            self.control._read_for_maintenance = real
            return {"version": 1, "op": "request_reconcile", "request_id": "take"}

        self.serve([
            self.state, self.execute("open", "open"), self.state, no_proof_after_the_click,
            self.state, self.execute("close1", "close"),
            restore_reads, self.state, self.execute("close2", "close"),
        ])
        responses = self.responses()
        results = self.results()
        self.assertEqual(results[3]["result"]["status"], "uncertain")
        self.assertEqual(results[3]["result"]["code"], "effect_unverified")
        self.assertTrue(results[4]["suspended"])
        self.assertIn("Réconcilier", responses[5]["error"]["message"])  # refus de la mémoire : requête en attente
        self.assertEqual(results[6]["result"]["status"], "confirmed")
        self.assertFalse(results[7]["suspended"])
        self.assertEqual(results[8]["result"]["status"], "confirmed")
        self.assertIsNone(self.control.stack_pending)
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 1)  # relu seulement, jamais recliqué
        self.assertEqual(self.game.effects, ["open", TRANSFER_EFFECT, "close"])

    def test_an_unproven_click_without_effect_stays_blocked_after_reconcile(self):
        self.game.mode = "ignore"
        self.serve([self.state, self.execute("open", "open"), self.state, self.execute("take", "transfer_exact", TAKE),
                    lambda: {"version": 1, "op": "request_reconcile", "request_id": "take"}, self.state,
                    self.execute("close", "close")])
        responses = self.responses()
        results = self.results()
        self.assertEqual((results[3]["result"]["status"], results[3]["result"]["code"]),
                         ("uncertain", "effect_unverified"))
        self.assertEqual(results[4]["status"], "uncertain")
        self.assertTrue(results[5]["suspended"])
        self.assertIn("error", responses[6])
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 1)
        self.assertEqual(self.game.effects, ["open"])

    def test_f8_pressed_between_requests_ends_the_service_before_any_input(self):
        def stop_then_open():
            self.desktop.stop_file = True  # F8 pressé avant la requête suivante
            return self.execute("a", "open")()

        self.serve([self.state, stop_then_open, self.state])
        self.assertEqual(len(self.responses()), 1)  # la requête d'après l'arrêt n'est pas servie
        self.assertEqual(self.inputs(), [])
        events = self.journal()
        self.assertEqual((events[-1]["event"], events[-1]["status"]), ("closed", "stopped"))
        self.assertEqual(self.desktop.locks, ["lock", ("unlock", "mutex")])

    def test_f8_during_an_action_releases_everything_and_nothing_more_is_served(self):
        original = self.game

        def stop_on_press(event):
            original(event)
            if event == ("button", RIGHT_BUTTON, True):
                self.desktop.stop_file = True

        self.desktop.on_input = stop_on_press
        self.serve([self.state, self.execute("a", "open"), self.state, self.execute("b", "close")])
        results = self.results()
        self.assertEqual(len(results), 2)
        self.assertEqual((results[1]["result"]["status"], results[1]["result"]["code"]), ("uncertain", "stopped"))
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 1)  # jamais renvoyé
        self.assertEqual(self.journal()[-1]["status"], "stopped")

    def test_the_inputs_are_released_and_the_lock_returned_even_if_the_service_fails(self):
        with mock.patch.object(self.cli, "serve_backend", side_effect=ValueError("panne")):
            with self.assertRaises(ValueError):
                self.serve([self.state])
        self.assertEqual(self.desktop.locks, ["lock", ("unlock", "mutex")])
        self.assertEqual(self.desktop.down, set())
        events = self.journal()
        self.assertEqual((events[-1]["event"], events[-1]["status"]), ("closed", "error"))


class TestPointerParking(ServeCase):
    """Stationnement interne avant la lecture d'un coffre ouvert dont des cases sont sous le curseur."""

    def hover_after_open(self):
        original = self.game

        def hover(event):
            original(event)
            if event == ("button", RIGHT_BUTTON, True):  # le pointeur reste sur une case occupée
                self.source.cursor = CursorState(True, self.source.centers[1])
        self.desktop.on_input = hover

    def points(self):
        return [event for event in self.log if event[0] == "point"]

    def state(self):
        return {"version": 1, "op": "state"}

    def execute(self, name, index):
        return lambda: {"version": 1, "op": "execute", "request_id": name, "action": {"name": name, "args": {}},
                        "observation": {"session_id": self.responses()[index]["result"]["observation"]["session_id"],
                                        "tick": self.responses()[index]["result"]["observation"]["tick"]}}

    def test_a_chest_read_with_slots_under_the_cursor_parks_once_then_reads_it_completely(self):
        self.hover_after_open()
        self.serve([self.state, self.execute("open", 0), self.state])
        results = self.results()
        self.assertEqual(results[1]["result"]["status"], "confirmed")
        self.assertEqual(len(results[2]["observation"]["chest_slots"]), 27)  # lecture complète après stationnement
        self.assertEqual(len(self.points()), 1)  # un seul déplacement, aucun bouton supplémentaire
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 1)
        self.assertEqual(self.presses(LEFT_BUTTON), [])
        entries = [entry for e in self.journal() if e["event"] == "control" for entry in e["entries"]]
        self.assertIn("auto_park_before_read", {entry["reason"] for entry in entries})

    def test_the_game_view_never_moves_the_pointer(self):
        self.serve([self.state, self.state])
        self.assertEqual(self.inputs(), [])

    def test_without_auto_park_nothing_moves_and_slots_stay_unknown(self):
        self.hover_after_open()
        self.control.auto_park = False
        self.engine.observe()
        self.assertEqual(self.propose("open")["status"], "confirmed")
        state = self.engine.observe()
        self.assertIsNone(state.chest_slots)
        self.assertEqual(self.points(), [])

    def test_a_pointer_with_an_unproven_click_or_a_suspension_is_not_moved_by_a_read(self):
        self.hover_after_open()
        self.control.auto_park = True
        self.engine.observe()
        self.assertEqual(self.propose("open")["status"], "confirmed")
        self.control.stack_pending = object()
        self.engine.observe()
        self.assertEqual(self.points(), [])
        self.control.stack_pending, self.control.suspended = None, "park:test"
        self.engine.observe()
        self.assertEqual(self.points(), [])

    def test_a_read_during_a_pending_effect_does_not_park(self):
        self.hover_after_open()
        self.control.auto_park = True
        self.engine.observe()
        self.assertEqual(self.propose("open")["status"], "confirmed")
        self.engine.pending = ("avant", "action")  # un effet reste à prouver : aucune entrée autre que la preuve
        self.engine.observe()
        self.assertEqual(self.points(), [])

    def test_f8_stops_the_parking_before_any_input(self):
        self.hover_after_open()
        real = self.control.maintain_once

        def stop_then_park(*args, **options):
            self.desktop.stop_file = True
            return real(*args, **options)
        self.control.maintain_once = stop_then_park
        self.serve([self.state, self.execute("open", 0), self.state, self.state])
        responses = self.responses()
        self.assertEqual(len(responses), 3)  # la requête d'après l'arrêt n'est pas servie
        self.assertIn("error", responses[2])
        self.assertEqual(self.points(), [])
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.journal()[-1]["status"], "stopped")


class TestMcpJourney(ServeCase):
    COMMAND = "mcp"

    def rpc(self, method, params=None):
        return lambda: {"jsonrpc": "2.0", "id": method + str(len(self.responses())), "method": method,
                        **({"params": params} if params is not None else {})}

    def call(self, tool, arguments):
        return self.rpc("tools/call", {"name": f"minecraftia_{tool}", "arguments": arguments})

    def structured(self, index):
        return self.responses()[index]["result"]["structuredContent"]

    def reference(self, index):
        observation = self.structured(index)["observation"]
        return {"session_id": observation["session_id"], "tick": observation["tick"]}

    def execute(self, request_id, name, args, index):
        return lambda: self.call("execute", {"request_id": request_id, "action": {"name": name, "args": args},
                                              "observation": self.reference(index)})()

    INIT = {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}

    def test_a_round_trip_lists_the_tools_then_executes_through_the_validated_circuit(self):
        self.serve([
            self.rpc("initialize", self.INIT), lambda: {"jsonrpc": "2.0", "method": "notifications/initialized"},
            self.rpc("tools/list"),
            self.call("state", {}), self.execute("r-open", "open", {}, 2),
            self.call("state", {}), self.execute("r-take", "transfer_exact", TAKE, 4),
            self.call("state", {}), self.execute("r-close", "close", {}, 6),
            self.call("context", {}),
        ])
        responses = self.responses()
        names = {tool["name"] for tool in responses[1]["result"]["tools"]}
        self.assertTrue({f"minecraftia_{name}" for name in ("state", "context", "execute", "mission_create",
                                                            "request_reconcile")} <= names)
        for index in (3, 5, 7):
            self.assertEqual(self.structured(index)["result"]["status"], "confirmed", responses[index])
        self.assertEqual(self.game.effects, ["open", TRANSFER_EFFECT, "close"])
        context = self.structured(8)
        self.assertEqual(context["world"], "screen.w")
        self.assertEqual(context["observation"]["execution"]["capabilities"]["open"]["level"], "direct")
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.desktop.locks, ["lock", ("unlock", "mutex")])

    def test_an_unobserved_action_is_refused_before_any_input_through_mcp(self):
        stale = {"session_id": "autre", "tick": 3}
        self.serve([
            self.rpc("initialize", self.INIT), lambda: {"jsonrpc": "2.0", "method": "notifications/initialized"},
            self.call("execute", {"request_id": "a", "action": {"name": "open", "args": {}}, "observation": stale}),
        ])
        self.assertTrue(self.responses()[1]["result"]["isError"])
        self.assertEqual(self.inputs(), [])


class TestReadOnlyAdapterIsUnchanged(EngineCase):
    def test_the_read_only_backend_adds_no_execution_key_and_says_it_is_read_only(self):
        self.engine.observe()
        context = self.adapter.context()
        self.assertNotIn("execution", context)
        limits = self.adapter.capability_limits("open")
        self.assertIn("lecture seule", limits["execution"])
        self.assertNotIn("non branchée", limits["execution"])


class TestCommandLine(unittest.TestCase):
    def setUp(self):
        self.cli = load_cli()

    def parse(self, *argv):
        seen = {}
        self.cli.serve_screen = lambda args: seen.update(vars(args))
        with mock.patch.object(sys, "argv", ["mc.py", *argv]), mock.patch.object(sys.stdin, "reconfigure",
                                                                                   create=True):
            self.cli.main()
        return seen

    def test_screen_is_an_explicit_option_of_json_and_mcp_with_an_optional_window(self):
        for command in ("json", "mcp"):
            with self.subTest(command):
                seen = self.parse(command, "--screen", "--world", "w", "--config", "c.json", "--hwnd", "7")
                self.assertEqual((seen["command"], seen["screen"], seen["hwnd"], seen["world"]),
                                 (command, True, 7, "w"))

    def test_without_screen_the_default_backend_is_untouched(self):
        called = []
        self.cli.serve_screen = lambda args: called.append(args)
        args = Namespace(command="json", config=ROOT / "config.example.json", telemetry=None, scenario="normal",
                         screen=False, qualified_trial=None, agent_config=None, profile=None, world=None,
                         memory=None)
        out = io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO('{"version": 1, "op": "capabilities"}\n')), \
                contextlib.redirect_stdout(out):
            self.cli.structured(args)
        self.assertEqual(called, [])
        self.assertEqual(json.loads(out.getvalue())["result"]["capabilities"][0]["qualification"], "simulation")

    def test_screen_needs_a_world_and_is_exclusive_with_the_other_backends(self):
        for argv in (["json", "--screen", "--telemetry", "t.json"], ["json", "--screen", "--scenario", "night"],
                     ["mcp", "--screen"], ["json", "--screen", "--memory", "m.sqlite3"],
                     ["json", "--screen", "--world", "w", "--qualified-trial", "r.json"], ["json", "--hwnd", "7"],
                     ["memory", "--screen", "--world", "w", "--backend", "simulation"]):
            with self.subTest(argv), mock.patch.object(sys, "argv", ["mc.py", *argv]):
                with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                    self.cli.main()

    def test_a_configuration_without_the_screen_key_is_refused_before_any_window_or_input(self):
        class Desktop:
            def choose(self, *_):
                raise AssertionError("aucune fenêtre ne doit être touchée")

        args = Namespace(command="json", config=ROOT / "config.example.json", hwnd=None, screen=True, world="w",
                         memory=None, agent_config=None, profile=None)
        with self.assertRaises(ValueError):
            self.cli.serve_screen(args, desktop=Desktop(), build=lambda *a, **k: self.fail("rien à construire"))

    def test_the_window_must_be_chosen_without_ambiguity_before_the_control_is_built(self):
        tmp = Path(tempfile.mkdtemp(prefix="mc-serve-cfg-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        data = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        data["screen"] = {"instance_dir": str(tmp)}
        path = tmp / "config.json"
        path.write_text(json.dumps(data), encoding="utf-8")

        class Desktop:
            def choose(self, hwnd, criteria):
                raise ValueError("Plusieurs fenêtres : indiquer --hwnd.")

        args = Namespace(command="json", config=path, hwnd=None, screen=True, world="w", memory=None,
                         agent_config=None, profile=None)
        with self.assertRaises(ValueError):
            self.cli.serve_screen(args, desktop=Desktop(), reports=tmp / "reports",
                                  build=lambda *a, **k: self.fail("rien à construire"))
        self.assertFalse((tmp / "reports").exists())  # aucun journal avant l'armement

    def test_a_world_is_required_before_any_window_is_touched(self):
        args = Namespace(command="json", config=ROOT / "config.example.json", hwnd=None, screen=True, world=None,
                         memory=None, agent_config=None, profile=None)
        with self.assertRaises(ValueError):
            self.cli.serve_screen(args, desktop=SimpleNamespace(choose=lambda *a: self.fail("fenêtre touchée")))


class TestInputLockHeld(ServeCase):
    """Un autre processus garde le verrou d'entrées (ajout additif v1, 2026-12-15) : message lisible, erreur de
    protocole au code stable ``input_lock_held``, sortie non nulle, aucune entrée ni journal."""

    def refuse(self, command):
        self.control.inputs.desktop.lock = mock.Mock(side_effect=InputLockHeld(INPUT_LOCK_HELD_MESSAGE))
        args = Namespace(command=command, config=self.config_path, hwnd=None, screen=True, world="w",
                         memory=self.tmp / "worlds.sqlite3", agent_config=None, profile=None, telemetry=None,
                         session_id=None, qualified_trial=None)
        with contextlib.redirect_stderr(io.StringIO()) as banner, self.assertRaises(SystemExit) as raised:
            self.cli.serve_screen(args, desktop=SimpleNamespace(choose=lambda hwnd, criteria: TARGET),
                                  build=lambda hwnd, **options: self.control, make_layout=lambda hwnd: None,
                                  reports=self.tmp / "reports", source=iter(["{}\n"]), destination=self.out)
        return raised.exception.code, banner.getvalue()

    def test_json_says_it_in_french_with_a_stable_code_and_exits_non_zero(self):
        code, stderr = self.refuse("json")
        self.assertEqual(code, 1)
        self.assertIn("verrou d’entrées", stderr)
        self.assertIn("une autre session cliente garde ouvert son serveur", stderr)
        self.assertNotIn("Another adapter", stderr)
        (reply,) = self.responses()
        self.assertEqual(reply["version"], 1)
        self.assertEqual(reply["error"]["code"], "input_lock_held")
        self.assertEqual(reply["error"]["message"], INPUT_LOCK_HELD_MESSAGE)

    def test_mcp_answers_with_a_json_rpc_error_carrying_the_code(self):
        code, _ = self.refuse("mcp")
        self.assertEqual(code, 1)
        (reply,) = self.responses()
        self.assertEqual((reply["jsonrpc"], reply["id"]), ("2.0", None))
        self.assertEqual(reply["error"]["data"], {"code": "input_lock_held"})

    def test_nothing_is_sent_nor_journalled(self):
        self.refuse("json")
        self.assertEqual(self.inputs(), [])
        reports = self.tmp / "reports"
        self.assertEqual(list(reports.glob("screen-*.jsonl")) if reports.exists() else [], [])

    def test_the_windows_mutex_raises_the_dedicated_error(self):
        windows = Windows.__new__(Windows)
        windows.k = mock.Mock()
        windows.k.CreateMutexW.return_value = 7
        windows.k.WaitForSingleObject.return_value = 0x102  # WAIT_TIMEOUT : détenu ailleurs
        with self.assertRaises(InputLockHeld) as raised:
            windows.lock()
        self.assertEqual(raised.exception.code, "input_lock_held")
        self.assertIsInstance(raised.exception, RuntimeError)  # ControlError : le CLI le traite comme avant
        windows.k.CloseHandle.assert_called_once_with(7)


if __name__ == "__main__":
    unittest.main()
