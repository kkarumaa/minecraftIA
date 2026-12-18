"""Décisions du joueur du 2026-12-18 sur ``break_block`` : un bloc intact prouvé est rendu **d'abord à l'agent local**
(``ManagedSession.delegate_steps``), et ``collect`` enchaîne le but ``collect_drops`` comme étape distincte
(``ManagedSession.chain_collect``). **Simulation** : ``delegate_one`` et ``delegate_goal`` sont remplacés, aucune
entrée, aucune fenêtre."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.manager import ManagedSession
from minecraftia.state import GoalRefused, Uncertain

BREAK = {"name": "break_block", "args": {"target": [101, 65, 100], "block": "minecraft:stone"}}
BROKEN = {"status": "broken", "reason": "target_changed", "released": "broken", "position": [101, 65, 100],
          "block": "minecraft:stone", "expected_drop": "minecraft:stone"}
INTACT = {**BROKEN, "status": "not_broken", "reason": "still_there", "released": "timeout"}


def record(status, *, code=None, found=None, action=BREAK, state="finished"):
    result = {"status": status, "action": action, "reason": f"{status}!"}
    if code:
        result["code"] = code
    if found is not None:
        result["break"] = found
    return {"status": state, "result": result}


class Bare(ManagedSession):
    """``ManagedSession`` sans mémoire ni moteur (``scope`` est une propriété du vrai objet)."""

    scope = ("w", "d")

    def __init__(self):
        pass


def session(outcomes, *, goal_factory=None):
    """``ManagedSession`` sans mémoire ni moteur : ``outcomes`` rend les réponses successives de ``delegate_one``."""
    live = Bare()
    live.active = None
    live.mission = lambda mission_id: {"mission": {}}
    live.replay = lambda *args: None
    live.memory = SimpleNamespace(get=lambda *args: None)
    live.calls, live.focus = [], 0
    iterator = iter(outcomes)

    def delegate_one(mission_id, request_id, request, payload, choices):
        live.calls.append((request_id, request, payload))
        item = next(iterator)
        if isinstance(item, Exception):
            raise item
        return item
    live.delegate_one = delegate_one
    live.delegate_goal = goal_factory or (lambda *args: {"status": "in_progress", "request_id": args[1],
                                                         "deadline_seconds": 90.0, "next_poll_seconds": 10.0})
    live.note_focus_lost = lambda: None
    return live


def steps(live, count=1):
    return live.delegate_steps("m", "plan", "Casser la pierre.", [BREAK] * count)


class RetryTests(unittest.TestCase):
    def test_an_intact_block_goes_back_to_the_local_agent_which_retries(self):
        live = session([record("failed", code="action_failed", found=INTACT), record("confirmed", found=BROKEN)])
        reply = steps(live)
        self.assertEqual((reply["status"], reply["completed"]), ("confirmed", 1), reply)
        self.assertEqual([call[0] for call in live.calls], ["plan#1", "plan#1~2"])
        retry_payload = live.calls[1][2]
        self.assertEqual(retry_payload["attempt"], 2)
        self.assertEqual(retry_payload["previous_attempt"]["request_id"], "plan#1")
        self.assertEqual(retry_payload["previous_attempt"]["break"]["status"], "not_broken")
        step = reply["steps"][0]
        self.assertEqual((step["request_id"], step["status"], step["attempts"]), ("plan#1~2", "confirmed", 2))
        self.assertEqual(step["failed_attempts"][0]["request_id"], "plan#1")

    def test_the_manager_only_sees_a_final_failure_after_the_local_attempts(self):
        failed = record("failed", code="action_failed", found=INTACT)
        live = session([failed] * ManagedSession.MAX_LOCAL_ATTEMPTS)
        reply = steps(live, 2)
        self.assertEqual((reply["status"], reply["completed"]), ("failed", 0), reply)
        self.assertEqual(len(live.calls), ManagedSession.MAX_LOCAL_ATTEMPTS)  # borné : jamais de boucle sans fin
        self.assertEqual(reply["steps"][0]["attempts"], ManagedSession.MAX_LOCAL_ATTEMPTS)
        self.assertEqual(len(reply["steps"]), 1)  # la suite du plan n'est pas tentée

    def test_an_uncertain_effect_is_never_retried(self):
        live = session([record("uncertain", code="effect_unverified", found={**BROKEN, "status": "uncertain"},
                               state="uncertain")])
        reply = steps(live)
        self.assertEqual((reply["status"], len(live.calls)), ("uncertain", 1), reply)

    def test_a_refusal_before_input_is_not_retried(self):
        live = session([record("refused")])
        self.assertEqual(steps(live)["status"], "refused")
        self.assertEqual(len(live.calls), 1)

    def test_a_refusal_during_a_retry_keeps_the_failed_attempts(self):
        live = session([record("failed", code="action_failed", found=INTACT), Uncertain("no_progress_known")])
        reply = steps(live)
        self.assertEqual(reply["status"], "refused")
        self.assertEqual(reply["steps"][0]["request_id"], "plan#1~2")
        self.assertEqual(reply["steps"][0]["failed_attempts"][0]["request_id"], "plan#1")

    def test_the_local_agent_may_change_its_approach_with_the_same_choices(self):
        live = session([record("failed", code="action_failed", found=INTACT), record("confirmed", found=BROKEN)])
        steps(live)
        self.assertEqual(live.calls[0][2]["permitted_actions"], live.calls[1][2]["permitted_actions"])


class ChainTests(unittest.TestCase):
    ARGS = {"target": [101, 65, 100], "block": "minecraft:stone", "collect": True}
    ACTION = {"name": "break_block", "args": ARGS}

    def chain(self, live, result_record, mission_id="m"):
        return live.chain_collect("req", {"op": "mission_execute", "mission_id": mission_id}, result_record)

    def test_a_confirmed_break_with_collect_starts_the_goal_from_the_real_break_field(self):
        started = []
        live = session([], goal_factory=lambda *args: started.append(args) or {
            "status": "in_progress", "request_id": args[1], "deadline_seconds": 90.0, "next_poll_seconds": 10.0})
        reply = self.chain(live, record("confirmed", found=BROKEN, action=self.ACTION))
        self.assertEqual(started[0][1], "req+collect")
        self.assertEqual(started[0][3], {"kind": "collect_drops", "at": [101, 65, 100]})
        self.assertEqual(reply["collect"]["status"], "in_progress")
        self.assertEqual(reply["collect"]["request_id"], "req+collect")

    def test_without_collect_nothing_is_chained(self):
        live = session([])
        plain = record("confirmed", found=BROKEN)
        self.assertEqual(self.chain(live, plain), plain)
        off = record("confirmed", found=BROKEN, action={"name": "break_block", "args": {**self.ARGS, "collect": False}})
        self.assertNotIn("collect", self.chain(live, off))

    def test_a_failed_or_uncertain_break_is_never_followed_by_a_collect(self):
        live = session([])
        for status, found in (("failed", INTACT), ("uncertain", {**BROKEN, "status": "uncertain"})):
            reply = self.chain(live, record(status, found=found, action=self.ACTION))
            self.assertEqual(reply["collect"], {"status": "not_started", "reason": "break_not_confirmed"})

    def test_no_expected_drop_means_no_collect(self):
        live = session([])
        reply = self.chain(live, record("confirmed", found={**BROKEN, "expected_drop": None}, action=self.ACTION))
        self.assertEqual(reply["collect"]["status"], "not_started")

    def test_a_goal_refusal_is_reported_not_raised(self):
        def refuse(*args):
            raise GoalRefused("Ce backend n'exécute pas de buts.", "goal_unavailable")
        live = session([], goal_factory=refuse)
        reply = self.chain(live, record("confirmed", found=BROKEN, action=self.ACTION))
        self.assertEqual((reply["collect"]["status"], reply["collect"]["code"]), ("not_started", "goal_unavailable"))

    def test_without_a_mission_the_collect_is_still_chained(self):
        # décision du joueur du 2026-12-18 : casser puis ramasser relève de l'agent local, hors mission comme dedans
        live = session([])
        reply = self.chain(live, record("confirmed", found=BROKEN, action=self.ACTION), mission_id=None)
        self.assertEqual(reply["collect"]["status"], "in_progress", reply)
        self.assertEqual(reply["collect"]["request_id"], "req+collect")
        self.assertNotIn("reason", reply["collect"])

    def test_a_chained_collect_stops_the_plan_and_the_reply_says_it_is_in_progress(self):
        confirmed = {**record("confirmed", found=BROKEN, action=self.ACTION),
                     "collect": {"status": "in_progress", "request_id": "plan#1+collect"}}
        live = session([confirmed])
        reply = live.delegate_steps("m", "plan", "Casser et ramasser.", [self.ACTION, BREAK])
        self.assertEqual((reply["status"], reply["completed"], reply["total"]), ("in_progress", 1, 2), reply)
        self.assertEqual(reply["collect"]["request_id"], "plan#1+collect")
        self.assertEqual(len(live.calls), 1)  # l'étape suivante attend la fin du ramassage


if __name__ == "__main__":
    unittest.main()
