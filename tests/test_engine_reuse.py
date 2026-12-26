"""Réutilisation d'une lecture neuve comme lecture de départ (récolte en 20 s, décision du joueur du 2026-12-18).

Seuls les pas **internes** de sous-mission en profitent ; une proposition du protocole est toujours relue. Une lecture
n'est réutilisée que prise depuis moins de ``REUSE_AGE`` s, sans aucune exécution depuis. **Simulation.**"""

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia import engine as engine_module
from minecraftia.engine import Engine
from minecraftia.simulation import make_simulation
from minecraftia.state import Config


class ReuseTests(unittest.TestCase):
    def setUp(self):
        self.config = Config.load(ROOT / "config.example.json")
        self.backend = make_simulation(self.config)
        self.engine = Engine(self.config, self.backend)
        self.engine.observe()
        self.block = self.config.chests[0]

    def count_reads(self):
        return patch.object(self.backend, "observe", wraps=self.backend.observe)

    def test_a_fresh_reading_is_recent_until_an_execution(self):
        state = self.engine.observe()
        self.assertIs(self.engine.recent(), state)
        self.engine.note_inputs()
        self.assertIsNone(self.engine.recent())

    def test_an_old_reading_is_not_recent(self):
        state = self.engine.observe()
        later = state.captured_at + engine_module.REUSE_AGE + 0.01
        with patch.object(engine_module.time, "monotonic", return_value=later):
            self.assertIsNone(self.engine.recent())

    def test_the_reading_before_a_step_keeps_a_margin(self):
        """Vu en jeu : une lecture encore récente au choix du pas expirait avant l'envoi ; le moteur relisait un nageur
        qui glisse et refusait trois pas de suite."""
        from runtime.screen_goals import ScreenGoalEnv
        half = engine_module.REUSE_AGE / 2
        state = self.engine.observe()
        for age, reads in ((half - 0.02, 0), (half + 0.02, 1)):
            env = ScreenGoalEnv(self.engine, self.backend, performer=lambda *_: {"status": "refused"})
            with self.count_reads() as found, \
                    patch.object(engine_module.time, "monotonic", return_value=state.captured_at + age):
                self.assertIs(self.engine.recent(), state)
                env.propose("wait", {})
            self.assertEqual(found.call_count, reads)

    def test_an_internal_step_reuses_the_fresh_reading_and_reads_once_after(self):
        before = self.engine.observe()
        with self.count_reads() as reads:
            result = self.engine.propose("target", {"target": self.block}, before, internal=True,
                                         before_execute=lambda *_: None)
        self.assertEqual(result["status"], "confirmed")
        self.assertEqual(reads.call_count, 1)  # la seule lecture : la confirmation, distincte

    def test_a_protocol_proposal_is_always_read_again(self):
        before = self.engine.observe()
        with self.count_reads() as reads:
            result = self.engine.propose("target", {"target": self.block}, before, before_execute=lambda *_: None)
        self.assertEqual(result["status"], "confirmed")
        self.assertEqual(reads.call_count, 3)  # départ, après l'enregistrement, confirmation

    def test_the_confirmation_of_an_execution_is_never_reused_as_the_reading_of_before(self):
        before = self.engine.observe()
        self.engine.propose("target", {"target": self.block}, before, internal=True)
        after = self.engine.latest
        self.assertIs(self.engine.recent(), after)  # prise après l'exécution : réutilisable
        with patch.object(self.backend, "execute"):
            self.engine.propose("target", {"target": self.block}, after, internal=True)
        self.assertIsNot(self.engine.recent(), after)

    def test_an_internal_step_on_an_old_reading_reads_again_and_refuses_a_change(self):
        before = self.engine.observe()
        self.backend.reading = replace(self.backend.reading, phase="nuit")
        later = before.captured_at + engine_module.REUSE_AGE + 0.01
        with patch.object(self.backend, "execute") as execute, \
                patch.object(engine_module.time, "monotonic", return_value=later):
            result = self.engine.propose("target", {"target": self.block}, before, internal=True)
        self.assertEqual(result["status"], "refused")
        execute.assert_not_called()

    def test_before_the_start_every_reading_is_checked_again(self):
        engine = Engine(self.config, make_simulation(self.config))
        engine.started = False
        engine.latest = None
        self.assertIsNone(engine.recent())



class ProofAfterTests(unittest.TestCase):
    """Confirmation par la lecture complète que le backend a prise **après sa dernière entrée** (lot 3)."""

    def engine_with(self, proof, reads):
        from types import SimpleNamespace

        backend = SimpleNamespace(proof_after=proof, guard=lambda: None)
        fake = SimpleNamespace(backend=backend, observe=lambda: reads.append(1) or "relue",
                               _accept=lambda state: ("acceptée", state))
        return fake

    def test_a_reading_taken_after_the_last_input_confirms_without_a_new_capture(self):
        reads = []
        fake = self.engine_with(lambda: "lecture", reads)
        self.assertEqual(Engine._observe_after(fake, SimpleAction("break_block")), ("acceptée", "lecture"))
        self.assertEqual(reads, [])

    def test_without_such_a_reading_the_engine_reads_again(self):
        reads = []
        fake = self.engine_with(lambda: None, reads)
        self.assertEqual(Engine._observe_after(fake, SimpleAction("target")), "relue")
        self.assertEqual(reads, [1])

    def test_an_unusable_reading_falls_back_to_a_new_one_but_a_stop_is_raised(self):
        from minecraftia.engine import Stopped
        from minecraftia.state import Uncertain

        def broken():
            raise Uncertain("illisible")

        def stop():
            raise Stopped("F8")
        reads = []
        self.assertEqual(Engine._observe_after(self.engine_with(broken, reads), SimpleAction("target")), "relue")
        with self.assertRaises(Stopped):
            Engine._observe_after(self.engine_with(stop, reads), SimpleAction("target"))


class SimpleAction:
    def __init__(self, label):
        self.label = label


class ObserveSinceTests(unittest.TestCase):
    """``ScreenAdapter.observe_since`` : seulement une lecture dont la première trame suit la fin de l'entrée."""

    def observer(self, first_at, now):
        from types import SimpleNamespace

        from minecraftia.screen_adapter import ScreenAdapter

        read = SimpleNamespace(observation=SimpleNamespace(to_engine=lambda **_: "observation"))
        fake = SimpleNamespace(last_read=read, last_burst=(SimpleNamespace(captured_at=first_at), None),
                               clock=lambda: now, _with_sky=lambda state: state, _thumbnails=lambda _: None)
        fake.report_since = lambda since, age: ScreenAdapter.report_since(fake, since, age)
        return lambda since: ScreenAdapter.observe_since(fake, since, 0.35)

    def test_a_reading_after_the_input_and_fresh_is_given(self):
        self.assertEqual(self.observer(10.1, 10.3)(10.0), "observation")

    def test_a_reading_before_or_at_the_input_end_is_refused(self):
        self.assertIsNone(self.observer(10.0, 10.1)(10.0))
        self.assertIsNone(self.observer(9.9, 10.1)(10.0))

    def test_an_old_reading_is_refused(self):
        self.assertIsNone(self.observer(10.1, 10.5)(10.0))

    def test_no_input_end_known_gives_nothing(self):
        self.assertIsNone(self.observer(10.1, 10.2)(None))


if __name__ == "__main__":
    unittest.main()
