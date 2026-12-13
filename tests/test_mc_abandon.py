"""``mc.py abandon`` : abandon explicite d'une attente, réservé au joueur (résultats **en simulation**).

Mémoire SQLite temporaire, aucune fenêtre, aucune entrée Windows : ``reports/`` n'est jamais touché."""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from minecraftia.memory import WorldMemory

SCRIPT = ROOT / "scripts" / "mc.py"
WORLD, DIMENSION = "screen.essai", "minecraft:overworld"


def load_cli():
    spec = importlib.util.spec_from_file_location("mc_cli_abandon", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AbandonCommandTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.reports = self.folder / "reports"
        self.memory = WorldMemory(self.folder / "worlds.sqlite3")
        self.cli = load_cli()
        self.out = []
        action = {"name": "open", "args": {}}
        request = {"op": "mission_execute", "mission_id": "m1", "action": action,
                   "observation": {"session_id": "s", "tick": 1}}
        self.memory.save_mission(WORLD, DIMENSION, "m1", {"objective": "Ouvrir", "transfer": None})
        self.memory.begin(WORLD, DIMENSION, "open-1", request, session_id="s")
        self.memory.prepare(WORLD, DIMENSION, "open-1", {"action": action, "role": None, "stage": 0})
        self.memory.finish(WORLD, DIMENSION, "open-1", {"status": "uncertain", "reason": "x"}, status="uncertain")

    def args(self, request_id="open-1", world="essai", backend="screen"):
        return Namespace(memory=self.memory.path, world=world, backend=backend, request_id=request_id,
                         dimension=None, config=None)

    def run_command(self, answer, **kwargs):
        asked = []

        def read_line(prompt):
            asked.append(prompt)
            return answer
        result = self.cli.abandon_command(self.args(**kwargs), read_line=read_line, reports=self.reports,
                                          write=self.out.append)
        self.assertEqual(len(asked), 1)
        return result

    def status(self, request_id="open-1"):
        return self.memory.get(WORLD, DIMENSION, request_id)["status"]

    def test_confirmation_abandons_and_frees_the_world(self):
        result = self.run_command(self.cli.ABANDON_WORD)
        self.assertEqual((result["abandoned"], result["changed"]), (True, True))
        self.assertEqual(self.status(), "abandoned")
        self.assertEqual(self.memory.get(WORLD, DIMENSION, "open-1")["result"]["status"], "unknown")
        self.assertIsNone(self.memory.pending(WORLD, DIMENSION))
        text = "\n".join(self.out)
        self.assertIn("open-1", text)
        self.assertIn("m1", text)
        self.assertIn("open", text)
        events = [json.loads(line)["event"] for line in Path(result["journal"]).read_text().splitlines()]
        self.assertEqual(events, ["shown", "abandoned"])
        self.assertEqual(Path(result["journal"]).parent, self.reports)

    def test_absent_or_wrong_confirmation_changes_nothing(self):
        for answer in ("", "abandonner", "ARMER", "oui", " ABANDONNER x"):
            with self.assertRaisesRegex(ValueError, "annulé"):
                self.run_command(answer)
            self.assertEqual(self.status(), "uncertain")
        self.assertEqual(self.memory.pending(WORLD, DIMENSION)["request_id"], "open-1")
        journals = list(self.reports.glob("abandon-*.jsonl"))
        self.assertTrue(journals)
        for journal in journals:
            self.assertEqual([json.loads(line)["event"] for line in journal.read_text().splitlines()],
                             ["shown", "cancelled"])

    def test_second_abandon_is_idempotent_without_prompt(self):
        first = self.run_command(self.cli.ABANDON_WORD)
        again = self.cli.abandon_command(self.args(), read_line=lambda _: self.fail("saisie inutile"),
                                         reports=self.reports, write=self.out.append)
        self.assertEqual((again["abandoned"], again["changed"]), (True, False))
        self.assertEqual(again["request"], first["request"])

    def test_finished_request_is_refused(self):
        self.memory.finish(WORLD, DIMENSION, "open-1", {"status": "confirmed"}, status="finished", reconcile=True)
        with self.assertRaisesRegex(ValueError, "terminée"):
            self.cli.abandon_command(self.args(), read_line=lambda _: self.fail("saisie inutile"),
                                     reports=self.reports, write=self.out.append)
        self.assertEqual(self.status(), "finished")

    def test_wrong_world_backend_or_identifier_is_refused(self):
        for options in ({"world": "autre"}, {"backend": "simulation"}, {"request_id": "absente"}):
            with self.assertRaisesRegex(ValueError, "inconnue"):
                self.cli.abandon_command(self.args(**options), read_line=lambda _: self.fail("saisie inutile"),
                                         reports=self.reports, write=self.out.append)
        self.assertEqual(self.status(), "uncertain")

    def test_missing_memory_file_is_refused_without_creating_it(self):
        args = self.args()
        args.memory = self.folder / "absente.sqlite3"
        with self.assertRaisesRegex(ValueError, "n’existe pas"):
            self.cli.abandon_command(args, read_line=lambda _: "", reports=self.reports)
        self.assertFalse(args.memory.exists())

    def test_command_is_reachable_only_from_the_operator_cli(self):
        for command in ("json", "mcp"):
            done = subprocess.run([sys.executable, str(SCRIPT), command, "--world", "w", "--request-id", "x"],
                                  capture_output=True, text=True, timeout=60, input="")
            self.assertNotEqual(done.returncode, 0)
        done = subprocess.run([sys.executable, str(SCRIPT), "abandon", "--help"], capture_output=True, text=True,
                              timeout=60)
        self.assertEqual(done.returncode, 0)
        self.assertIn("--request-id", done.stdout)


if __name__ == "__main__":
    unittest.main()
