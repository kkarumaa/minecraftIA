"""QB2 : un refus ``hotbar_full`` de ``hold_item`` est rendu **à l'agent local**, qui choisit la case à libérer et
relance ``hold_item`` avec ``free_slot`` (``ManagedSession.delegate_steps`` / ``hotbar_full_retry``). **Simulation** :
``delegate_one`` et ``delegate_hold`` sont remplacés, aucune entrée, aucune fenêtre."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.hotbar import default_free_slot, free_slot_candidates, parse_hotbar_refusal
from minecraftia.manager import ManagedSession

FULL = ("0 minecraft:iron_pickaxe ; 1 minecraft:dirt ; 2 minecraft:cobblestone ; 3 minecraft:iron_sword ; "
        "4 minecraft:bread ; 5 minecraft:torch ; 6 (inconnue) ; 7 minecraft:oak_log ; 8 minecraft:stick")


def refusal(summary=FULL, reason="hotbar_full", item="minecraft:diamond_pickaxe", for_block=None):
    advice = (" L'inventaire principal n'a aucune case vide pour ranger l'objet de la case à libérer : libérer de la "
              "place d'abord." if reason == "inventory_full"
              else " Choisir la case à libérer (0 à 8) et relancer hold_item avec free_slot = cette case : son objet "
                   "sera rangé dans une case vide de l'inventaire principal.")
    args = {"for_block": for_block} if for_block else {"item": item}
    return {"status": "refused", "code": "precondition", "action": {"name": "hold_item", "args": args},
            "reason": f"Objet non tenable après lecture de l'inventaire : {reason}. Cases de la barre : {summary}."
                      + advice}


def finished(result):
    return {"status": "finished", "result": result}


class Bare(ManagedSession):
    scope = ("w", "d")

    def __init__(self):
        pass


class Agent:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def decide(self, objective, state, capabilities):
        self.calls.append((objective, capabilities))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def session(outcomes, agent=None):
    live = Bare()
    live.active, live.agent = None, agent
    live.mission = lambda mission_id: {"mission": {}}
    live.replay = lambda *args: None
    live.memory = SimpleNamespace(get=lambda *args: None)
    live.note_focus_lost = lambda: None
    live.calls, live.holds = [], []
    iterator = iter(outcomes)

    def delegate_one(mission_id, request_id, request, payload, choices):
        live.calls.append(request_id)
        return next(iterator)

    def delegate_hold(mission_id, request_id, request, held):
        live.holds.append((request_id, held))
        return next(iterator)
    live.delegate_one, live.delegate_hold = delegate_one, delegate_hold
    # ``hold_item`` est une capacité interne : ``action_spec`` ne l'accepte pas comme étape publique. Le test pose
    # l'étape telle que l'enchaînement la verrait (résultat portant l'action ``hold_item``).
    live.delegated_choices = lambda step: [step]
    return live


HOLD = {"name": "hold_item", "args": {"item": "minecraft:diamond_pickaxe"}}


class ParseTests(unittest.TestCase):
    def test_the_refusal_text_gives_the_nine_cells(self):
        reason, cells = parse_hotbar_refusal(refusal()["reason"])
        self.assertEqual((reason, len(cells), cells[0], cells[6]), ("hotbar_full", 9, "minecraft:iron_pickaxe",
                                                                    "unknown"))

    def test_other_texts_and_truncated_summaries_are_not_parsed(self):
        self.assertIsNone(parse_hotbar_refusal("item_not_found"))
        self.assertIsNone(parse_hotbar_refusal(refusal("0 minecraft:dirt ; 1 minecraft:stick")["reason"]))
        self.assertIsNone(parse_hotbar_refusal(None))

    def test_inventory_full_is_recognised(self):
        self.assertEqual(parse_hotbar_refusal(refusal(reason="inventory_full")["reason"])[0], "inventory_full")

    def test_the_candidates_never_include_unknown_wanted_or_tools_for_a_block(self):
        _, cells = parse_hotbar_refusal(refusal()["reason"])
        self.assertNotIn(6, free_slot_candidates(cells))
        self.assertEqual(free_slot_candidates(cells, for_block="minecraft:stone"), [1, 2, 4, 7, 8])
        self.assertNotIn(1, free_slot_candidates(cells, item="minecraft:dirt"))
        self.assertNotIn(2, free_slot_candidates(cells, tried=(2,)))

    def test_the_default_prefers_a_non_utility_item_then_the_highest_slot(self):
        _, cells = parse_hotbar_refusal(refusal()["reason"])
        self.assertEqual(default_free_slot(cells, free_slot_candidates(cells)), 8)
        self.assertEqual(default_free_slot(cells, [0, 3, 5]), 5)
        self.assertEqual(default_free_slot(cells, [0, 3]), 3)
        self.assertIsNone(default_free_slot(cells, []))


class RetryTests(unittest.TestCase):
    def steps(self, live):
        return live.delegate_steps("m", "plan", "Tenir la pioche.", [HOLD])

    def test_the_local_agent_frees_a_slot_and_hold_item_is_retried(self):
        agent = Agent({"kind": "action", "name": "hold_item", "args": {"free_slot": 2}})
        live = session([finished(refusal()), finished({"status": "confirmed", "action": HOLD})], agent)
        reply = self.steps(live)
        self.assertEqual((reply["status"], reply["completed"]), ("confirmed", 1), reply)
        request_id, held = live.holds[0]
        self.assertEqual(request_id, "plan#1~2")
        self.assertEqual(held["action"], {"name": "hold_item", "args": {"item": "minecraft:diamond_pickaxe",
                                                                         "free_slot": 2}})
        self.assertEqual(held["local_agent"]["source"], "model")
        step = reply["steps"][0]
        self.assertEqual((step["attempts"], step["failed_attempts"][0]["free_slot"]), (2, 2))
        self.assertEqual(agent.calls[0][0]["candidates"], [0, 1, 2, 3, 4, 5, 7, 8])

    def test_an_answer_outside_the_candidates_falls_back_to_the_rule(self):
        for answer in ({"kind": "action", "name": "hold_item", "args": {"free_slot": 6}},
                       {"kind": "no_decision", "reason": "je ne sais pas"}, RuntimeError("panne")):
            live = session([finished(refusal()), finished({"status": "confirmed", "action": HOLD})], Agent(answer))
            self.steps(live)
            held = live.holds[0][1]
            self.assertEqual(held["local_agent"]["source"], "rule")
            self.assertEqual(held["action"]["args"]["free_slot"], 8)

    def test_without_a_model_the_rule_chooses(self):
        live = session([finished(refusal()), finished({"status": "confirmed", "action": HOLD})])
        self.assertEqual(self.steps(live)["status"], "confirmed")
        self.assertEqual(live.holds[0][1]["action"]["args"]["free_slot"], 8)

    def test_a_tool_is_never_freed_for_a_block(self):
        text = refusal(for_block="minecraft:stone")
        live = session([finished(text), finished({"status": "confirmed", "action": text["action"]})])
        self.steps(live)
        self.assertIn(live.holds[0][1]["action"]["args"]["free_slot"], (1, 2, 4, 7, 8))

    def test_no_candidate_means_no_retry(self):
        tools = " ; ".join(f"{i} minecraft:iron_sword" for i in range(9))
        live = session([finished(refusal(tools, for_block="minecraft:stone"))])
        reply = self.steps(live)
        self.assertEqual((reply["status"], live.holds), ("refused", []), reply)

    def test_an_unknown_cell_is_never_freed(self):
        cells = " ; ".join(f"{i} (inconnue)" for i in range(9))
        live = session([finished(refusal(cells))])
        self.assertEqual((self.steps(live)["status"], live.holds), ("refused", []))

    def test_a_full_inventory_is_not_retried(self):
        live = session([finished(refusal(reason="inventory_full"))])
        reply = self.steps(live)
        self.assertEqual((reply["status"], live.holds), ("refused", []), reply)

    def test_the_retries_are_bounded_and_never_repeat_a_slot(self):
        live = session([finished(refusal())] * ManagedSession.MAX_LOCAL_ATTEMPTS)
        reply = self.steps(live)
        self.assertEqual(reply["status"], "refused")
        self.assertEqual(len(live.holds), ManagedSession.MAX_LOCAL_ATTEMPTS - 1)
        slots = [held["action"]["args"]["free_slot"] for _, held in live.holds]
        self.assertEqual(len(set(slots)), len(slots))

    def test_another_refusal_or_another_action_is_not_retried(self):
        live = session([finished({"status": "refused", "code": "precondition", "reason": "item_not_found",
                                  "action": HOLD})])
        self.assertEqual((self.steps(live)["status"], live.holds), ("refused", []))


if __name__ == "__main__":
    unittest.main()


class GoalPerformerTests(unittest.TestCase):
    """Chemin réel : un but (``goal_performer``) rencontre ``hotbar_full`` puis relance avec ``free_slot``."""

    def live(self, outcomes, agent=None):
        live = Bare()
        live.agent = agent
        live.memory = SimpleNamespace()
        live.holds, live.performed = [], []
        iterator = iter(outcomes)

        def perform(step_id, request, observation, action, internal=False, **kwargs):
            live.performed.append((step_id, action, internal))
            return next(iterator)

        def delegate_hold(mission_id, step_id, request, held):
            live.holds.append((step_id, request, held))
            return next(iterator)
        live.perform, live.delegate_hold = perform, delegate_hold
        live.active = SimpleNamespace(request_id="goal", mission_id="m", step_no=0, step_ids=[],
                                      run=SimpleNamespace(objective="Tenir la pioche."))
        return live

    def perform_goal(self, live):
        return live.goal_performer("hold_item", {"item": "minecraft:diamond_pickaxe"}, object())

    def test_a_goal_meets_hotbar_full_then_retries_with_free_slot_and_succeeds(self):
        done = {"status": "finished", "result": {"status": "confirmed", "action": HOLD}}
        live = self.live([finished(refusal()), done])
        reply = self.perform_goal(live)
        self.assertEqual(reply["status"], "confirmed", reply)
        self.assertEqual([step for step, *_ in live.performed], ["goal#1"])
        step_id, request, held = live.holds[0]
        self.assertEqual((step_id, request["attempt"], request["sub_mission"]["step"]), ("goal#2", 2, 2))
        self.assertEqual(held["action"]["args"]["free_slot"], 8)
        self.assertEqual(live.active.step_ids, ["goal#1", "goal#2"])

    def test_the_structured_refusal_wins_over_the_text(self):
        slots = ["minecraft:dirt"] * 9
        result = {**refusal("0 (inconnue)"), "hotbar": {"reason": "hotbar_full", "slots": slots, "selected": 0}}
        live = self.live([finished(result), {"status": "finished", "result": {"status": "confirmed"}}])
        self.assertEqual(self.perform_goal(live)["status"], "confirmed")
        self.assertEqual(live.holds[0][2]["action"]["args"]["free_slot"], 8)

    def test_no_retry_without_candidate_or_on_inventory_full(self):
        for text in (refusal(" ; ".join(f"{i} (inconnue)" for i in range(9))), refusal(reason="inventory_full")):
            live = self.live([finished(text)])
            reply = self.perform_goal(live)
            self.assertEqual((reply["status"], live.holds), ("refused", []))

    def test_the_goal_retries_are_bounded(self):
        live = self.live([finished(refusal())] * ManagedSession.MAX_LOCAL_ATTEMPTS)
        self.assertEqual(self.perform_goal(live)["status"], "refused")
        self.assertEqual(len(live.holds), ManagedSession.MAX_LOCAL_ATTEMPTS - 1)

    def test_an_uncertain_first_step_is_not_retried(self):
        live = self.live([{"status": "uncertain", "result": refusal()}])
        self.assertEqual((self.perform_goal(live)["status"], live.holds), ("uncertain", []))
