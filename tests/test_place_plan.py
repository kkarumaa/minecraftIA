"""Plan de poses ordonnées (but ``place_blocks``, ``minecraftia.place_plan``) **en simulation** : objet tenu, poses et
résultats du moteur en mémoire derrière l'interface ``GoalEnv``. Aucune entrée réelle, aucune fenêtre Minecraft."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from minecraftia.engine import Stopped
from minecraftia.goals import Outcome, parse_goal, run_goal
from minecraftia.place_plan import (
    MAX_PLACEMENTS,
    PlaceBlocksGoal,
    PlacePlanRun,
    announce_place,
    parse_place_goal,
    placed_from_record,
    run_place_plan,
)
from minecraftia.state import Uncertain
from test_sub_missions import Fixture, delegate, statuses

STONE, DIRT = "minecraft:stone", "minecraft:dirt"
A, B, C = [0, 65, 0], [1, 65, 0], [2, 65, 0]


def plan(*entries):
    return {"kind": "place_blocks", "placements": [{"target": list(t), "item": i} for t, i in entries]}


THREE = plan((A, STONE), (B, STONE), (C, STONE))


class PlaceEnv:
    """``GoalEnv`` simulé : objet tenu (``held`` : ``(objet, quantité)`` ou ``None`` = illisible), poses faites,
    résultats imposés par cible (``results``) ou par appel de ``hold_item`` (``holds``). ``reader`` : l'environnement
    lit l'objet tenu (``held_item``). ``log`` : tous les pas proposés ; ``details`` rend le dernier détail du moteur."""

    def __init__(self, *, held=None, reader=True, results=None, holds=None, hold_unknown=False, stock=64,
                 stop_after=None):
        self.config = SimpleNamespace(zone=None)
        self.state, self.stock, self.hold_unknown = held, stock, hold_unknown
        self.results, self.holds = dict(results or {}), list(holds or [])
        self.log, self.placed, self.last = [], [], None
        self.clock, self.stop_flag, self.stop_after = 100.0, False, stop_after
        self.always_refused = set()
        if reader:
            self.held_item = lambda observation: (None if self.state is None
                                                  else {"item": self.state[0], "count": self.state[1]})

    def now(self):
        return self.clock

    def check_stop(self):
        if self.stop_flag:
            raise Stopped("Arrêt (simulation).")

    def observe(self):
        return SimpleNamespace(reading=SimpleNamespace(screen="jeu", position=(0.5, 65.0, 2.5)), menu_kind=None)

    def details(self):
        found, self.last = self.last, None
        return found

    def inputs(self):
        return [(name, args.get("target") or args.get("item")) for name, args in self.log]

    def propose(self, name, args):
        self.log.append((name, args))
        self.clock += 1.0
        if self.stop_after is not None and len(self.log) >= self.stop_after:
            self.stop_flag = True
        if name == "hold_item":
            if self.holds:
                outcome, self.last = self.holds.pop(0)
                return outcome
            self.state = None if self.hold_unknown else (args["item"], self.stock)
            return Outcome("confirmed")
        target = tuple(args["target"])
        if target in self.always_refused:
            return REFUSED[0]
        if target in self.results:
            outcome, self.last = self.results.pop(target)
            return outcome
        if self.state is None or self.state[0] != args["item"] or self.state[1] < 1:
            return Outcome("refused", "L'objet tenu n'est pas celui de la pose.", "precondition")
        self.state = (self.state[0], self.state[1] - 1)
        self.placed.append(target)
        self.last = {"place": {"status": "placed", "support": [target[0], 64, target[2]], "face": "up",
                               "sneaked": False, "target": list(target), "item": args["item"]}}
        return Outcome("confirmed")


def run(env, goal=THREE, **options):
    return run_place_plan(env, goal, details=env.details, **options)


ABSENT = (Outcome("failed", "Pose sans effet prouvé.", "action_failed"),
          {"place": {"status": "not_placed", "code": "place_absent", "support": [1, 64, 0], "face": "up",
                     "target": B, "item": STONE}})
UNCERTAIN = (Outcome("uncertain", "Pose non prouvée.", "effect_unverified"), None)
REFUSED = (Outcome("refused", "Aucun appui.", "precondition"), None)


class ParseTests(unittest.TestCase):
    def test_a_valid_plan_keeps_the_given_order(self):
        goal = parse_place_goal(plan((C, "stone"), (A, DIRT)))
        self.assertEqual(goal, PlaceBlocksGoal(((tuple(C), STONE), (tuple(A), DIRT))))
        self.assertIsInstance(parse_goal(THREE, SimpleNamespace(zone=None)), PlaceBlocksGoal)

    def test_invalid_plans_are_refused_with_a_readable_reason(self):
        cases = {
            "empty": {"kind": "place_blocks", "placements": []},
            "too_long": plan(*[([x, 65, 0], STONE) for x in range(MAX_PLACEMENTS + 1)]),
            "duplicate": plan((A, STONE), (A, DIRT)),
            "float": plan(([0.5, 65, 0], STONE)),
            "short": plan(([0, 65], STONE)),
            "bad_item": plan((A, "Pierre!")),
            "goal_key": {**THREE, "order": "free"},
            "entry_key": {"kind": "place_blocks", "placements": [{"target": A, "item": STONE, "face": "up"}]},
            "missing": {"kind": "place_blocks", "placements": [{"target": A}]},
            "not_list": {"kind": "place_blocks", "placements": {"target": A, "item": STONE}},
            "resume": {**THREE, "resume": ""},
        }
        for name, goal in cases.items():
            with self.subTest(name), self.assertRaises(Uncertain) as caught:
                parse_place_goal(goal)
            self.assertTrue(str(caught.exception))
        report = run_place_plan(PlaceEnv(), cases["duplicate"])
        self.assertEqual((report.status, report.reason), ("blocked", "invalid_goal"))

    def test_announce_counts_one_hold_per_run_of_the_same_item(self):
        goal = parse_place_goal(plan((A, STONE), (B, STONE), (C, DIRT)))
        announce = announce_place(goal)
        self.assertEqual(announce["actions_bound"], 3 + 2 + 2)
        self.assertEqual(announce["deadline_seconds"], 30.0 + 6.0 * 5)
        self.assertEqual(announce_place(goal, done=[(tuple(A), STONE)])["actions_bound"], 2 + 2)


class RunTests(unittest.TestCase):
    def test_three_poses_are_chained_and_reported(self):
        env = PlaceEnv(held=None)  # objet tenu illisible au départ : hold_item d'abord
        report = run(env)
        self.assertEqual((report.status, report.reason), ("succeeded", "blocks_placed"), report.evidence)
        self.assertEqual(env.inputs(), [("hold_item", STONE), ("place_block", A), ("place_block", B),
                                        ("place_block", C)])
        evidence = report.evidence
        self.assertEqual([entry["target"] for entry in evidence["placed"]], [A, B, C])
        self.assertEqual(evidence["placed"][0], {"index": 0, "target": A, "item": STONE, "support": [0, 64, 0],
                                                 "face": "up", "sneaked": False})
        self.assertEqual((evidence["failed_at"], evidence["remaining"], evidence["total"]), (None, 0, 3))
        self.assertEqual(report.actions_used, 4)

    def test_no_hold_when_the_item_is_already_held(self):
        env = PlaceEnv(held=(STONE, 10))
        self.assertEqual(run(env).status, "succeeded")
        self.assertNotIn("hold_item", [name for name, _ in env.log])

    def test_hold_item_is_intercalated_when_the_item_changes(self):
        env = PlaceEnv(held=(STONE, 10))
        report = run(env, plan((A, STONE), (B, DIRT), (C, STONE)))
        self.assertEqual(report.status, "succeeded", report.evidence)
        self.assertEqual(env.inputs(), [("place_block", A), ("hold_item", DIRT), ("place_block", B),
                                        ("hold_item", STONE), ("place_block", C)])

    def test_an_exhausted_stack_is_held_again_before_the_next_pose(self):
        env = PlaceEnv(held=(STONE, 1), stock=5)
        report = run(env)
        self.assertEqual(report.status, "succeeded", report.evidence)
        self.assertEqual(env.inputs(), [("place_block", A), ("hold_item", STONE), ("place_block", B),
                                        ("place_block", C)])

    def test_an_unknown_held_item_after_hold_item_stops_held_unknown(self):
        env = PlaceEnv(held=None, hold_unknown=True)
        report = run(env)
        self.assertEqual((report.status, report.reason), ("blocked", "held_unknown"))
        self.assertEqual(env.inputs(), [("hold_item", STONE)])
        self.assertEqual(report.evidence["failed_at"]["code"], "held_unknown")
        self.assertEqual(report.evidence["remaining"], 3)

    def test_an_absent_pose_stops_the_plan(self):
        env = PlaceEnv(held=(STONE, 10), results={tuple(B): ABSENT})
        report = run(env)
        self.assertEqual((report.status, report.reason), ("blocked", "place_absent"))
        self.assertEqual(env.inputs(), [("place_block", A), ("place_block", B)])
        evidence = report.evidence
        self.assertEqual([entry["target"] for entry in evidence["placed"]], [A])
        self.assertEqual({key: evidence["failed_at"][key] for key in ("index", "target", "step", "code")},
                         {"index": 1, "target": B, "step": "place_block", "code": "place_absent"})
        self.assertEqual(evidence["failed_at"]["engine_code"], "action_failed")
        self.assertEqual(evidence["remaining"], 2)
        self.assertEqual(evidence["place"]["status"], "not_placed")

    def test_an_uncertain_pose_stops_without_any_new_input(self):
        env = PlaceEnv(held=(STONE, 10), results={tuple(B): UNCERTAIN})
        report = run(env)
        self.assertEqual((report.status, report.reason), ("uncertain", "place_unverified"))
        self.assertEqual(env.inputs(), [("place_block", A), ("place_block", B)])
        self.assertEqual(report.evidence["failed_at"]["code"], "place_unverified")
        self.assertEqual(report.evidence["remaining"], 2)

    def test_an_uncertain_hold_stops_without_any_pose(self):
        env = PlaceEnv(held=None, holds=[(Outcome("uncertain", "Main non prouvée.", "effect_unverified"), None)])
        report = run(env)
        self.assertEqual((report.status, report.reason), ("uncertain", "hold_unverified"))
        self.assertEqual(env.inputs(), [("hold_item", STONE)])

    def test_a_refused_pose_stops_the_plan_with_its_code(self):
        env = PlaceEnv(held=(STONE, 10), results={tuple(B): REFUSED})
        report = run(env)
        self.assertEqual((report.status, report.reason), ("blocked", "engine_refused"))
        self.assertEqual(env.inputs(), [("place_block", A), ("place_block", B)])
        failed = report.evidence["failed_at"]
        self.assertEqual((failed["code"], failed["engine_code"], failed["reason"]),
                         ("engine_refused", "precondition", "Aucun appui."))

    def test_a_refused_pose_reports_the_precise_engine_code(self):
        refused = (Outcome("refused", "Case cible occupée.", "precondition"), {"detail_code": "target_occupied"})
        report = run(PlaceEnv(held=(STONE, 10), results={tuple(B): refused}))
        self.assertEqual((report.status, report.reason), ("blocked", "target_occupied"))
        failed = report.evidence["failed_at"]
        self.assertEqual((failed["index"], failed["code"], failed["engine_code"]),
                         (1, "target_occupied", "precondition"))

    def test_a_focus_loss_keeps_its_code(self):
        env = PlaceEnv(held=(STONE, 10), results={tuple(A): (Outcome("refused", "Focus.", "focus_lost"), None)})
        report = run(env)
        self.assertEqual((report.reason, report.evidence["failed_at"]["code"]), ("focus_lost", "focus_lost"))

    def test_a_full_hotbar_refusal_is_returned_as_is(self):
        hotbar = {"reason": "hotbar_full", "slots": [DIRT] * 9, "selected": 0}
        env = PlaceEnv(held=None, holds=[(Outcome("refused", "Barre pleine.", "precondition"), {"hotbar": hotbar})])
        report = run(env)
        self.assertEqual((report.status, report.reason), ("blocked", "hotbar_full"))
        self.assertEqual(report.evidence["hotbar"], hotbar)
        self.assertEqual(report.evidence["failed_at"]["step"], "hold_item")

    def test_the_emergency_stop_ends_the_plan_without_more_inputs(self):
        env = PlaceEnv(held=(STONE, 10), stop_after=1)
        report = run(env)
        self.assertEqual((report.status, report.reason), ("blocked", "stopped"))
        self.assertEqual(env.inputs(), [("place_block", A)])
        self.assertEqual((report.evidence["remaining"], report.evidence["failed_at"]["index"]), (2, 1))

    def test_the_action_budget_stops_the_plan(self):
        env = PlaceEnv(held=(STONE, 10))
        report = run(env, max_actions=2)
        self.assertEqual((report.status, report.reason), ("blocked", "actions_budget_exhausted"))
        self.assertEqual(len(env.log), 2)
        self.assertEqual((report.evidence["remaining"], report.evidence["failed_at"]["code"]),
                         (1, "actions_budget_exhausted"))

    def test_a_resume_never_places_a_proven_pose_twice(self):
        env = PlaceEnv(held=(STONE, 10))
        report = run(env, done=[(tuple(A), STONE), (tuple(C), DIRT)])  # C a été posé avec un autre objet : refait
        self.assertEqual(report.status, "succeeded")
        self.assertEqual(env.inputs(), [("place_block", B), ("place_block", C)])
        self.assertEqual(report.evidence["skipped"], [{"index": 0, "target": A, "item": STONE}])
        self.assertEqual(report.evidence["remaining"], 0)

    def test_placed_from_record_reads_progress_and_final_report(self):
        record = {"request": {"criteria": {"goal": THREE}},
                  "result": {"placed": [{"target": A, "item": STONE}],
                             "report": {"evidence": {"placed": [{"target": A, "item": STONE},
                                                                {"target": B, "item": STONE}]}}}}
        self.assertEqual(placed_from_record(record), [(tuple(A), STONE), (tuple(B), STONE)])
        with self.assertRaises(Uncertain):
            placed_from_record({"request": {"criteria": {"goal": {"kind": "smelt"}}}, "result": {}})

    def test_without_a_held_reader_a_refusal_after_a_pose_is_held_and_proposed_once_more(self):
        env = PlaceEnv(held=(STONE, 10), reader=False, stock=1)
        report = run(env)
        self.assertEqual(report.status, "succeeded", report.evidence)
        self.assertEqual(env.inputs(), [("hold_item", STONE), ("place_block", A), ("place_block", B),
                                        ("hold_item", STONE), ("place_block", B), ("place_block", C),
                                        ("hold_item", STONE), ("place_block", C)])

    def test_without_a_held_reader_a_second_refusal_stops_the_plan(self):
        env = PlaceEnv(held=(STONE, 10), reader=False, results={tuple(B): REFUSED})
        env.always_refused = {tuple(B)}
        report = run(env)
        self.assertEqual((report.status, report.reason), ("blocked", "engine_refused"))
        self.assertEqual(env.inputs(), [("hold_item", STONE), ("place_block", A), ("place_block", B),
                                        ("hold_item", STONE), ("place_block", B)])
        self.assertEqual(report.evidence["failed_at"]["index"], 1)

    def test_run_goal_dispatches_the_place_plan(self):
        env = PlaceEnv(held=(STONE, 10))
        report = run_goal(env, THREE)
        self.assertEqual((report.status, report.reason), ("succeeded", "blocks_placed"))
        self.assertNotIn("support", report.evidence["placed"][0])  # sans ``details`` : ni appui ni face

    def test_progress_exposes_placed_and_remaining(self):
        env = PlaceEnv(held=(STONE, 10))
        runner = PlacePlanRun(parse_place_goal(THREE), env, details=env.details)
        runner.step()  # start
        runner.step()  # check
        runner.step()  # place A
        progress = runner.progress()
        self.assertEqual(([entry["target"] for entry in progress["placed"]], progress["remaining"]), ([A], 2))


class DelegateTests(Fixture, unittest.TestCase):
    """``delegate`` d'un but ``place_blocks`` par le serveur JSON (et MCP) : vraie ``ManagedSession`` et mémoire
    SQLite, environnement de pose simulé."""

    KIND = "json"

    def test_a_place_plan_answers_at_once_then_succeeds(self):
        rig, env = self.rig(), PlaceEnv(held=(STONE, 10))
        rig.session.goal_env_factory = lambda performer: env
        replies = self.serve(rig, [delegate("sub", THREE), *statuses(20)])
        first = replies[0].value
        self.assertEqual((first["status"], first["kind"], first["actions_bound"]), ("in_progress", "goal", 3 + 1 + 4))
        final = replies[-1].value
        self.assertEqual((final["status"], final["result"]["report"]["reason"]), ("succeeded", "blocks_placed"),
                         final["result"])
        self.assertEqual([entry["target"] for entry in final["result"]["report"]["evidence"]["placed"]], [A, B, C])
        self.assertEqual(final["result"]["remaining"], 0)

    def test_a_resumed_plan_skips_the_poses_already_proven(self):
        rig, env = self.rig(), PlaceEnv(held=(STONE, 10), results={tuple(B): ABSENT})
        rig.session.goal_env_factory = lambda performer: env
        resumed = {**THREE, "resume": "sub"}
        replies = self.serve(rig, [delegate("sub", THREE), *statuses(10), delegate("again", resumed),
                                   *statuses(10, "again")])
        self.assertEqual(self.record(rig)["status"], "blocked")
        final = replies[-1].value
        self.assertEqual(final["status"], "succeeded", final)
        self.assertEqual(final["result"]["report"]["evidence"]["skipped"], [{"index": 0, "target": A, "item": STONE}])
        self.assertEqual(env.inputs().count(("place_block", A)), 1)
        self.assertEqual(env.placed, [tuple(A), tuple(B), tuple(C)])

    def test_resume_of_another_kind_of_goal_is_refused(self):
        rig = self.rig()
        replies = self.serve(rig, [delegate("again", {**THREE, "resume": "unknown"})])
        self.assertIsNotNone(replies[0].error)
        self.assertIsNone(self.record(rig, "again"))

    def test_an_invalid_plan_is_refused_at_once_without_a_row(self):
        rig = self.rig()
        replies = self.serve(rig, [delegate("bad", plan((A, STONE), (A, STONE)))])
        self.assertEqual(replies[0].error["code"], "invalid_goal", replies[0].error)
        self.assertIsNone(self.record(rig, "bad"))

    def test_the_mcp_schema_accepts_a_place_plan(self):
        rig, env = self.rig(), PlaceEnv(held=(STONE, 10))
        rig.session.goal_env_factory = lambda performer: env
        replies = self.serve(rig, [delegate("sub", THREE), *statuses(20)], kind="mcp")
        self.assertIsNone(replies[0].error, replies[0].error)
        self.assertEqual(replies[-1].value["status"], "succeeded")


if __name__ == "__main__":
    unittest.main()
