"""Lot E6.4 : ``mc.py screen-session`` et ``runtime.screen_control.screen_session``.

Résultats **en simulation** : bureau et jeu simulés (``FakeDesktop``, ``ChestGame``), horloge réelle car ``Engine``
compare l'âge des trames à ``time.monotonic``. Aucune fenêtre Minecraft, aucune entrée envoyée au système."""

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.minecraft_control import ControlError
from runtime.screen_control import ARM_WORD, SESSION_QUALIFIED, screen_session

from minecraftia.screen_contracts import CursorState
from minecraftia.screen_input import LEFT_BUTTON, RIGHT_BUTTON
from minecraftia.state import Uncertain
from test_engine_screen import ESCAPE, ExecutionCase

SHIFT = 0x2A


def load_cli():
    spec = importlib.util.spec_from_file_location("mc_cli", ROOT / "scripts" / "mc.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SessionCase(ExecutionCase):
    """Session scriptée : ``read_line`` rend les lignes fournies, puis ``quit``."""

    def setUp(self):
        super().setUp()
        self.reports = Path(tempfile.mkdtemp(prefix="mc-session-"))
        self.addCleanup(self._cleanup)
        self.out, self.asked = [], []

    def _cleanup(self):
        import shutil
        shutil.rmtree(self.reports, ignore_errors=True)

    def run_session(self, *commands, arm=ARM_WORD, **options):
        lines = iter([arm, *commands, "quit"])

        def read_line(prompt):
            self.asked.append(prompt)
            return next(lines)
        return screen_session(self.control, self.config, reports=self.reports, hwnd=1001, read_line=read_line,
                              write=self.out.append, **options)

    def journal(self):
        files = sorted(self.reports.glob("screen-session-*.jsonl"))
        self.assertEqual(len(files), 1)
        return [json.loads(line) for line in files[0].read_text(encoding="utf-8").splitlines()]

    def inputs(self):
        return [event for event in self.log if event[0] in ("key", "button", "move", "point", "focus")]


class TestArming(SessionCase):
    def test_a_session_that_is_not_armed_sends_nothing_reads_nothing_and_writes_no_journal(self):
        for word in ("", "armer", "OUI", "QUALIFIER"):
            with self.subTest(word=word), self.assertRaises(Uncertain):
                self.run_session("open", arm=word)
        self.assertEqual(self.log, [])  # ni capture ni entrée
        self.assertEqual(self.source.grabs, 0)
        self.assertEqual(list(self.reports.glob("*")), [])
        self.assertEqual(self.asked, [f"Saisir {ARM_WORD} pour armer cette session > "] * 4)  # jamais de commande lue

    def test_explicit_arming_opens_the_journal_and_announces_what_is_not_qualified_in_game(self):
        result = self.run_session()
        self.assertEqual((result["status"], result["reason"]), ("closed", "quit"))
        events = self.journal()
        self.assertEqual([event["event"] for event in events], ["start", "closed"])
        self.assertEqual(events[0]["qualified"], sorted(SESSION_QUALIFIED))
        self.assertIn("à qualifier en direct", events[0]["qualification"]["open"])
        self.assertIn("à qualifier en direct", events[0]["qualification"]["transfer"])
        self.assertTrue(any("à qualifier en direct" in line for line in self.out))
        self.assertEqual(self.inputs(), [])  # armée, mais aucune commande : aucune entrée

    def test_the_session_keeps_the_whole_input_circuit_and_takes_no_world_click(self):
        self.run_session("open", "pickup 1", "place 5", "close")
        self.assertEqual({event[1] for event in self.log if event[0] == "button"}, {RIGHT_BUTTON, LEFT_BUTTON})
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 2)


class TestCommands(SessionCase):
    def test_open_take_place_close_are_journaled_with_their_proofs(self):
        result = self.run_session("status", "observe", "open", "pickup 1", "place 5", "close")
        self.assertEqual(result["status"], "closed")
        self.assertEqual(self.game.effects, ["open", ("pickup", 1, ("minecraft:cobblestone", 64)),
                                             ("place", 5, ("minecraft:cobblestone", 64)), "close"])
        commands = [event for event in self.journal() if event["event"] == "command"]
        self.assertEqual([c["line"] for c in commands], ["status", "observe", "open", "pickup 1", "place 5", "close"])
        statuses = [c["result"]["status"] for c in commands]
        self.assertEqual(statuses, ["info", "info", "confirmed", "done", "done", "confirmed"])
        self.assertEqual(commands[3]["result"]["reason"], "pickup_done")
        proofs = [e for c in commands for e in c["journal"] if e["kind"] == "verification"]
        self.assertEqual({e["reason"] for e in proofs if e["effect"] == "expected"}, {"parked", "pickup_done",
                                                                                      "place_done"})
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(len(self.presses(ESCAPE)), 1)

    def test_open_transfer_close_is_proven_and_journaled_without_any_second_click(self):
        result = self.run_session("open", "transfer 1", "close")
        self.assertEqual(result["status"], "closed")
        self.assertEqual(self.game.effects, ["open", ("shift", 1, ("minecraft:cobblestone", 64), 64), "close"])
        commands = [event for event in self.journal() if event["event"] == "command"]
        self.assertEqual([c["line"] for c in commands], ["open", "transfer 1", "close"])
        self.assertEqual([c["result"]["status"] for c in commands], ["confirmed", "done", "confirmed"])
        self.assertEqual(commands[1]["result"]["reason"], "transfer_done")
        proofs = [e for e in commands[1]["journal"] if e["kind"] == "verification"]
        self.assertEqual([e["reason"] for e in proofs if e["effect"] == "expected"], ["transfer_done"])
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 1)
        self.assertEqual(len(self.presses(SHIFT)), 1)
        self.assertEqual(self.desktop.down, set())

    def test_transfer_with_bad_arguments_or_a_refusing_state_sends_nothing(self):
        self.run_session("transfer", "transfer x", "transfer 1 2", "open", "transfer 2")
        results = [e["result"] for e in self.journal() if e["event"] == "command"]
        self.assertEqual([r["status"] for r in results], ["refused", "refused", "refused", "confirmed", "refused"])
        self.assertEqual(results[4]["reason"], "stack_precondition")
        self.assertEqual(self.presses(LEFT_BUTTON), [])

    def test_an_unproven_transfer_blocks_the_session_until_reconcile_reads_it(self):
        real = self.control._read_for_maintenance
        self.control.max_rereads = 1
        lines = iter([ARM_WORD, "open", "transfer 1", "transfer 1", "reconcile", "quit"])

        def read_line(prompt):
            line = next(lines)
            if line == "transfer 1":  # après le clic, plus aucune lecture n'aboutit
                self.control._read_for_maintenance = lambda **options: (
                    None if self.presses(LEFT_BUTTON) else real(**options))
            if line == "reconcile":
                self.control._read_for_maintenance = real
            return line
        screen_session(self.control, self.config, reports=self.reports, hwnd=1001, read_line=read_line,
                       write=self.out.append)
        results = [e["result"] for e in self.journal() if e["event"] == "command"]
        self.assertEqual([r["status"] for r in results], ["confirmed", "unresolved", "refused", "done"])
        self.assertEqual(results[3]["reason"], "transfer_done")
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 1)  # relu seulement, jamais recliqué

    def test_a_command_is_one_bounded_action_and_help_and_bad_arguments_send_nothing(self):
        self.run_session("help", "bogus", "pickup", "pickup x", "look 1", "look a b", "place 1 minecraft:coal",
                         "maintain nothing")
        statuses = [event["result"]["status"] for event in self.journal() if event["event"] == "command"]
        self.assertEqual(statuses, ["info", "refused", "refused", "refused", "refused", "error", "refused", "error"])
        self.assertEqual(self.inputs(), [])

    def test_maintenance_and_observation_run_without_any_engine_action(self):
        result = self.run_session("maintain", "observe")
        commands = [event for event in self.journal() if event["event"] == "command"]
        self.assertEqual(result["status"], "closed")
        self.assertEqual(commands[0]["result"]["status"], "none")  # vue de jeu, F3 ouvert : rien à faire
        self.assertEqual(self.inputs(), [])

    def test_the_focus_option_gives_the_foreground_before_an_action_without_any_game_input(self):
        self.desktop.foreground = False
        self.run_session("open", focus=True)
        self.assertEqual(self.log.count(("focus",)), 1)
        first_input = next(i for i, event in enumerate(self.log) if event[0] in ("key", "button"))
        self.assertLess(self.log.index(("focus",)), first_input)
        self.assertEqual(self.game.effects, ["open"])

    def test_a_refused_action_is_a_result_and_the_session_goes_on(self):
        self.desktop.modifiers = [0x10]
        self.run_session("open")
        command = next(event for event in self.journal() if event["event"] == "command")
        self.assertEqual((command["result"]["status"], command["result"]["code"]), ("refused", "precondition"))
        self.assertEqual(self.game.effects, [])


class TestStopAndPending(SessionCase):
    def test_f8_between_commands_ends_the_session_before_any_input(self):
        lines = iter([ARM_WORD, "status", "open", "quit"])

        def read_line(prompt):
            line = next(lines)
            if line == "status":
                self.desktop.stop_file = True  # F8 pressé pendant la saisie suivante
            return line
        result = screen_session(self.control, self.config, reports=self.reports, hwnd=1001, read_line=read_line,
                                write=self.out.append)
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(self.inputs(), [])
        self.assertEqual([event["event"] for event in self.journal()], ["start", "command", "closed"])

    def test_f8_during_a_command_releases_everything_and_ends_the_session(self):
        original = self.game

        def stop_on_press(event):
            original(event)
            if event == ("button", RIGHT_BUTTON, True):
                self.desktop.stop_file = True
        self.desktop.on_input = stop_on_press
        result = self.run_session("open", "close")
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(self.desktop.down, set())
        events = self.journal()
        self.assertEqual([e["event"] for e in events], ["start", "command", "closed"])
        self.assertEqual((events[1]["result"]["status"], events[1]["result"]["code"]), ("uncertain", "stopped"))
        self.assertEqual(events[2]["status"], "stopped")
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 1)  # jamais renvoyé, la commande suivante n'est pas lue

    def test_an_interrupted_input_blocks_every_action_until_it_is_reconciled(self):
        self.desktop.fail_on = 1  # le relâchement du bouton droit échoue après l'ouverture
        self.run_session("open", "close", "pickup 1", "look 1 1", "maintain", "status", "reconcile", "status",
                         "close")
        commands = [event for event in self.journal() if event["event"] == "command"]
        results = [c["result"] for c in commands]
        self.assertEqual(results[0]["status"], "uncertain")
        for blocked in results[1:5]:
            self.assertEqual(blocked["status"], "refused")
            self.assertIn("reconcile", blocked["reason"])
        self.assertTrue(results[5]["engine_pending"])
        self.assertEqual(results[6]["status"], "confirmed")
        self.assertFalse(results[7]["engine_pending"])
        self.assertEqual(results[8]["status"], "confirmed")
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 1)
        self.assertEqual(self.game.effects, ["open", "close"])

    def test_an_unproven_click_blocks_the_clicks_and_reconcile_reads_it_without_clicking(self):
        real = self.control._read_for_maintenance
        self.control.max_rereads = 1
        lines = iter([ARM_WORD, "open", "pickup 1", "pickup 1", "reconcile", "reconcile", "quit"])

        def read_line(prompt):
            line = next(lines)
            if line == "pickup 1":  # après le clic, plus aucune lecture n'aboutit : la preuve reste en attente
                self.control._read_for_maintenance = lambda: None if self.presses(LEFT_BUTTON) else real()
            if line == "reconcile":
                self.control._read_for_maintenance = real
            return line
        screen_session(self.control, self.config, reports=self.reports, hwnd=1001, read_line=read_line,
                       write=self.out.append)
        results = [e["result"] for e in self.journal() if e["event"] == "command"]
        self.assertEqual([r["status"] for r in results], ["confirmed", "unresolved", "refused", "done", "refused"])
        self.assertEqual(results[3]["reason"], "pickup_done")
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 1)  # relu seulement, jamais recliqué


class TestFreshSessionOnAnOpenChest(SessionCase):
    """Coffre ouvert laissé par un autre processus (10.35) : la session neuve lit comme ``json --screen`` (stationnement
    borné et prouvé avant la lecture), puis ``close`` passe par le même circuit."""

    def setUp(self):
        super().setUp()
        self.source.world = False  # coffre déjà ouvert avant le premier appel de cette session

    def hover_slots(self):
        self.source.cursor = CursorState(True, self.source.centers[1])  # pointeur sur des cases occupées

    def moves(self):
        return [event for event in self.log if event[0] == "point"]

    def commands(self):
        return [event for event in self.journal() if event["event"] == "command"]

    def reasons(self):
        return [entry["reason"] for c in self.commands() for entry in c["journal"]]

    def test_the_pointer_over_the_slots_is_parked_once_before_the_read_then_close_is_confirmed(self):
        self.hover_slots()
        result = self.run_session("close")
        self.assertEqual(result["status"], "closed")
        command = self.commands()[0]["result"]
        self.assertEqual(command["status"], "confirmed", command)
        self.assertEqual(self.game.effects, ["close"])
        self.assertIn("auto_park_before_read", self.reasons())
        self.assertEqual(len(self.moves()), 1)  # un seul déplacement, aucun bouton
        self.assertEqual(self.presses(LEFT_BUTTON), [])
        self.assertEqual(self.presses(RIGHT_BUTTON), [])
        self.assertEqual(len(self.presses(ESCAPE)), 1)
        self.assertEqual(self.desktop.down, set())
        self.assertFalse(self.control.auto_park)  # réglage du processus rendu : seuls open/close le lèvent

    def test_a_pointer_already_parked_needs_no_parking(self):
        self.source.cursor = CursorState(True, self.source.park)
        self.run_session("close")
        self.assertEqual(self.commands()[0]["result"]["status"], "confirmed")
        self.assertNotIn("auto_park_before_read", self.reasons())
        self.assertEqual(self.moves(), [])
        self.assertEqual(self.game.effects, ["close"])

    def test_observe_and_status_never_park(self):
        self.hover_slots()
        self.run_session("status", "observe")
        self.assertEqual(self.moves(), [])
        self.assertEqual(self.inputs(), [])

    def test_a_parking_that_is_not_proven_refuses_close_without_any_other_input(self):
        self.hover_slots()
        self.control.maintain_once = lambda *args, **options: None  # stationnement sans effet ni preuve
        self.run_session("close")
        result = self.commands()[0]["result"]
        self.assertEqual(result["status"], "refused", result)
        self.assertEqual(self.game.effects, [])
        self.assertEqual(self.inputs(), [])
        self.assertFalse(self.control.auto_park)

    def test_a_pointer_that_does_not_move_leaves_close_refused_and_sends_no_key(self):
        self.hover_slots()
        original = self.desktop.on_input

        def pointer_stuck(event):
            if event[0] != "point":  # le déplacement n'atteint pas le jeu : la preuve du stationnement manque
                original(event)
        self.desktop.on_input = pointer_stuck
        self.run_session("close")
        result = self.commands()[0]["result"]
        self.assertNotEqual(result["status"], "confirmed", result)
        self.assertEqual(self.game.effects, [])
        self.assertEqual(self.presses(ESCAPE), [])
        self.assertEqual(self.presses(LEFT_BUTTON) + self.presses(RIGHT_BUTTON), [])
        self.assertEqual(self.desktop.down, set())

    def test_the_emergency_stop_during_the_parking_ends_the_session_before_any_input(self):
        self.hover_slots()
        real = self.control.maintain_once

        def stop_then_park(*args, **options):
            self.desktop.stop_file = True
            return real(*args, **options)
        self.control.maintain_once = stop_then_park
        result = self.run_session("close", "status")
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(self.inputs(), [])
        self.assertEqual(self.game.effects, [])
        self.assertEqual(self.desktop.down, set())
        self.assertFalse(self.control.auto_park)

    def test_the_focus_option_gives_the_foreground_once_before_the_parking(self):
        self.hover_slots()
        self.desktop.foreground = False
        self.run_session("close", focus=True)
        self.assertEqual(self.commands()[0]["result"]["status"], "confirmed")
        self.assertEqual(self.log.count(("focus",)), 1)
        self.assertLess(self.log.index(("focus",)), self.log.index(self.moves()[0]))

    def test_a_focus_that_fails_refuses_close_before_any_parking_or_input(self):
        self.hover_slots()
        self.desktop.foreground = False

        def failing_focus(target):
            raise ControlError("focus impossible")
        self.desktop.focus = failing_focus
        self.run_session("close", focus=True)
        result = self.commands()[0]["result"]
        self.assertNotEqual(result["status"], "confirmed", result)
        self.assertEqual(self.inputs(), [])
        self.assertEqual(self.game.effects, [])

    def test_a_non_chest_read_in_the_game_view_never_moves_the_pointer(self):
        self.source.world = True
        self.run_session("open")
        self.assertNotIn("auto_park_before_read", self.reasons())
        self.assertEqual(self.game.effects, ["open"])


class TestCommandLine(unittest.TestCase):
    def setUp(self):
        self.cli = load_cli()
        self.tmp = Path(tempfile.mkdtemp(prefix="mc-cli-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def config(self, **extra):
        data = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        data.update(extra)
        path = self.tmp / "config.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_the_command_exists_with_its_options_and_memory_never_takes_the_screen_option(self):
        seen = {}
        self.cli.screen_session_command = lambda args: seen.update(vars(args)) or {"ok": True}
        with mock.patch.object(sys, "argv", ["mc.py", "screen-session", "--config", "c.json", "--hwnd", "7",
                                             "--focus"]):
            self.assertEqual(self.cli.main(), {"ok": True})
        self.assertEqual((seen["command"], seen["hwnd"], seen["focus"]), ("screen-session", 7, True))
        # E6.6 : ``json`` et ``mcp`` acceptent ``--screen`` (tests/test_mc_screen_serve.py) ; ``memory`` jamais.
        with mock.patch.object(sys, "argv", ["mc.py", "memory", "--screen"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                self.cli.main()

    def test_the_session_is_built_from_the_screen_key_without_starting_inputs_before_arming(self):
        config = self.config(screen={"instance_dir": str(self.tmp)})
        calls = {}

        class Desktop:
            def choose(self, hwnd, criteria):
                calls["choose"] = hwnd
                return {"hwnd": 1001, "pid": 4242}

        class Control:
            def __enter__(self):
                calls["entered"] = True
                return self

            def __exit__(self, *_):
                calls["closed"] = True

        def build(hwnd, **options):
            calls["build"] = (hwnd, options)
            return Control()

        def session(control, config, **options):
            calls["session"] = options
            return {"status": "closed"}

        args = Namespace(config=config, hwnd=None, focus=True)
        result = self.cli.screen_session_command(args, desktop=Desktop(), build=build, session=session,
                                                 make_layout=lambda hwnd: None, reports=self.tmp / "reports")
        self.assertEqual(result, {"status": "closed"})
        hwnd, options = calls["build"]
        self.assertEqual(hwnd, 1001)
        self.assertEqual((options["start"], set(options["qualified"])),
                         (False, {"open", "close", "transfer_exact", "sleep"}))
        self.assertEqual(options["screen"].instance_dir, str(self.tmp))
        self.assertEqual(Path(options["aim_path"]).parent, self.tmp / "reports" / "screen")  # emplacement ignoré
        self.assertEqual((calls["session"]["focus"], calls["session"]["hwnd"]), (True, 1001))
        self.assertTrue(calls["entered"] and calls["closed"])

    def test_pause_stops_time_is_passed_to_the_screen_backend_and_defaults_to_unknown(self):
        class Desktop:
            def choose(self, hwnd, criteria):
                return {"hwnd": 1001, "pid": 4242}

        for extra, expected in (({}, None), ({"pause_stops_time": True}, True), ({"pause_stops_time": False}, False)):
            config = self.config(screen={"instance_dir": str(self.tmp)}, **extra)
            seen = {}
            control, _, _, _ = self.cli.prepare_screen_control(
                Namespace(config=config, hwnd=None), desktop=Desktop(),
                build=lambda hwnd, _seen=seen, **options: _seen.update(options) or object(),
                make_layout=lambda hwnd: None, reports=self.tmp / "reports")
            self.assertIsNotNone(control)
            self.assertEqual(seen["pause_stops_time"], expected)
        config = self.config(screen={"instance_dir": str(self.tmp)}, pause_stops_time="oui")
        with self.assertRaises(Uncertain):
            self.cli.prepare_screen_control(Namespace(config=config, hwnd=None), desktop=Desktop(),
                                            build=lambda hwnd, **options: object(), make_layout=lambda hwnd: None,
                                            reports=self.tmp / "reports")

    def test_trace_dir_is_optional_and_limited_to_ignored_folders(self):
        config = self.config(screen={"instance_dir": str(self.tmp)})

        class Desktop:
            def choose(self, hwnd, criteria):
                return {"hwnd": 1001, "pid": 4242}

        class Control:
            trace_dir = None

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return None

        def run(**extra):
            control = Control()
            self.cli.screen_session_command(
                Namespace(config=config, hwnd=None, focus=False, **extra), desktop=Desktop(),
                build=lambda hwnd, **options: control, session=lambda *args, **options: {"status": "closed"},
                make_layout=lambda hwnd: None, reports=self.tmp / "reports")
            return control.trace_dir

        self.assertIsNone(run())  # aucune trace par défaut
        self.assertIsNone(run(trace_dir=None))
        self.assertEqual(run(trace_dir=self.tmp / "reports" / "traces"), self.tmp / "reports" / "traces")
        for refused in (self.tmp / "reports", self.tmp / "ailleurs", self.tmp / "reports" / ".." / "x"):
            with self.subTest(refused), self.assertRaises(ValueError):
                run(trace_dir=refused)
        seen = {}
        self.cli.screen_session_command = lambda args: seen.update(vars(args)) or {"ok": True}
        with mock.patch.object(sys, "argv", ["mc.py", "screen-session", "--config", "c.json", "--trace-dir",
                                             "reports/t"]):
            self.cli.main()
        self.assertEqual(seen["trace_dir"], Path("reports/t"))

    def test_a_configuration_without_the_screen_key_is_refused_before_touching_any_window(self):
        class Desktop:
            def choose(self, *_):
                raise AssertionError("aucune fenêtre ne doit être touchée")

        with self.assertRaises(ValueError):
            self.cli.screen_session_command(Namespace(config=self.config(), hwnd=None, focus=False),
                                            desktop=Desktop())


if __name__ == "__main__":
    unittest.main()
