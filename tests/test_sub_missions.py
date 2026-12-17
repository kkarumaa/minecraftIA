"""E8.5 lot 2 : sous-missions asynchrones (``delegate`` avec ``criteria.goal``), **en simulation** : vrai ``Engine``,
vraie ``ManagedSession`` et mémoire SQLite, vrai ``ScreenGoalEnv``, vrais serveurs ``json`` et ``mcp`` ; monde, établi,
four et horloge simulés (``goal_sim``). Aucune fenêtre Minecraft, aucune entrée système, aucun modèle, aucune attente
réelle."""

import contextlib
import dataclasses
import io
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.minecraft_control import ControlError

from goal_sim import CHEST, COAL, FURNACE, HOPPER, IRON, OAK, RAW, Clock, Rig
from minecraftia import mcp, memory, protocol
from minecraftia.manager import MANAGED_OPERATIONS, ManagedSession
from minecraftia.protocol import error_body
from minecraftia.screen_input import InputRefused
from minecraftia.screen_target import aim_angles
from minecraftia.serving import EOF, LineSource, request_lines
from minecraftia.state import SubMissionActive, Uncertain

CRAFT = {"kind": "craft", "item": "hopper", "quantity": 5, "source": list(CHEST)}
SMELT = {"kind": "smelt", "item": RAW, "quantity": 8, "source": list(CHEST), "destination": "player"}
RESUME = {"kind": "smelt", "resume": "sub", "destination": "player"}
FUEL = (COAL, 4)
CRAFT_STOCK = [(IRON, 25), (OAK, 10)]
SMELT_STOCK = [(RAW, 8), FUEL]
REFERENCE = {"session_id": "x", "tick": 1}


# ---------------------------------------------------------------------------------------------------
# Transports et scénarios
# ---------------------------------------------------------------------------------------------------

@dataclass
class Reply:
    value: dict | None
    error: dict | None


class Wire:
    """Un transport (``json`` ou ``mcp``) : fabrique les lignes de requête et lit les réponses."""

    def __init__(self, kind):
        self.kind, self.count = kind, 0

    def preamble(self):
        if self.kind == "json":
            return []
        init = {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
            "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}
        return [json.dumps(init) + "\n", json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"]

    def line(self, op, **args):
        self.count += 1
        if self.kind == "json":
            return json.dumps({"version": 1, "id": self.count, "op": op, **args}) + "\n"
        return json.dumps({"jsonrpc": "2.0", "id": self.count, "method": "tools/call",
                           "params": {"name": f"minecraftia_{op}", "arguments": args}}) + "\n"

    def parse(self, text):
        replies = []
        for raw in text.splitlines():
            row = json.loads(raw)
            if self.kind == "json":
                replies.append(Reply(row.get("result"), row.get("error")))
                continue
            if row["id"] == 0:
                continue
            result = row["result"]
            if result.get("isError"):
                error = result.get("structuredContent", {}).get("error") or {"message": result["content"][0]["text"]}
                replies.append(Reply(None, error))
            else:
                replies.append(Reply(result["structuredContent"], None))
        return replies


@dataclass
class Item:
    op: str
    args: object = None
    # ``() -> bool`` : la requête n'« arrive » que quand elle est vraie (sinon la boucle fait un pas)
    when: object = None
    before: object = None  # appelé à l'envoi de la requête


class Script:
    """Source de lignes déterministe (protocole de ``LineSource.get``) : une requête n'est rendue à la boucle que si sa
    condition ``when`` est vraie ; sinon la boucle avance la sous-mission d'un pas. Sans sous-mission en cours, la
    requête part toujours (lecture bloquante)."""

    def __init__(self, wire, items):
        self.wire, self.items, self.lines = wire, list(items), wire.preamble()

    def get(self, timeout=None):
        if self.lines:
            return self.lines.pop(0)
        if not self.items:
            return EOF
        item = self.items[0]
        if timeout is not None and item.when is not None and not item.when():
            return None
        self.items.pop(0)
        if item.before is not None:
            item.before()
        args = item.args() if callable(item.args) else (item.args or {})
        return self.wire.line(item.op, **args)


def delegate(request_id="sub", goal=CRAFT, **options):
    return Item("delegate", {"mission_id": "m", "request_id": request_id, "objective": "Sous-mission",
                             "criteria": {"goal": goal}}, **options)


def status(request_id="sub", **options):
    return Item("request_status", {"request_id": request_id}, **options)


def statuses(count, request_id="sub"):
    return [status(request_id) for _ in range(count)]


class Fixture:
    """Base des tests : base de mémoire jetable, horloge simulée, ``Rig`` (processus) et exécution d'un script."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.database = Path(folder.name) / "worlds.sqlite3"
        self.clock = Clock()

    def rig(self, **world):
        self.rigs = getattr(self, "rigs", [])
        rig = Rig(self.database, self.clock, **world)
        self.rigs.append(rig)
        return rig

    def serve(self, rig, items, kind=None):
        wire = Wire(kind or self.KIND)
        output = io.StringIO()
        serve = protocol.serve if wire.kind == "json" else mcp.serve
        serve(rig.engine, Script(wire, items), output, None, rig.session)
        return wire.parse(output.getvalue())

    def record(self, rig, request_id="sub"):
        return rig.memory.get(*rig.session.scope, request_id)


class Scenarios(Fixture):
    """Scénarios communs aux deux transports."""

    def test_a_craft_goal_answers_at_once_refuses_observations_then_succeeds(self):
        rig, marks = self.rig(chest=CRAFT_STOCK), []
        refused = [Item("state"), Item("context"),
                   Item("execute", {"request_id": "r", "action": {"name": "close", "args": {}},
                                    "observation": REFERENCE}),
                   Item("mission_execute", {"mission_id": "m", "request_id": "r2", "observation": REFERENCE,
                                            "action": {"name": "close", "args": {}}}),
                   Item("mission_advance", {"mission_id": "m", "request_id": "r3"}),
                   Item("request_reconcile", {"request_id": "r4"}),
                   Item("mission_verify", {"mission_id": "m", "revision": 1}),
                   delegate("other", CRAFT)]
        replies = self.serve(rig, [delegate(before=lambda: marks.append(len(rig.sim.executed))),
                                   *[Item(i.op, i.args, before=lambda: marks.append(len(rig.sim.executed)))
                                     for i in refused],
                                   *statuses(60), Item("state", when=lambda: False)])
        first = replies[0].value
        self.assertEqual((first["status"], first["request_id"], first["phase"]), ("in_progress", "sub", "start"))
        self.assertTrue(first["deadline_seconds"] > 0 and first["next_poll_seconds"] > 0)
        self.assertEqual(marks[0], 0)  # la réponse précède toute entrée du but
        for reply in replies[1:9]:
            self.assertIsNone(reply.value)
            self.assertEqual(reply.error["code"], "sub_mission_active", reply.error)
            self.assertEqual(reply.error["request_id"], "sub")
            self.assertGreater(reply.error["remaining_seconds"], 0)
            self.assertFalse(reply.error["overdue"])
        final = replies[-2].value
        self.assertEqual((final["status"], final["result"]["status"]), ("succeeded", "succeeded"), final["result"])
        self.assertEqual(final["result"]["report"]["produced"], [{"item": HOPPER, "count": 5}])
        self.assertEqual(rig.sim.stock()[HOPPER], 5)
        self.assertEqual(self.record(rig)["status"], "succeeded")
        self.assertIsNotNone(replies[-1].value["observation"])  # observations rendues à la fin du but
        ids = final["result"]["step_requests"]
        self.assertEqual(ids[:2], ["sub#1", "sub#2"])
        self.assertEqual(self.record(rig, ids[-1])["result"]["status"], "confirmed")  # chaque pas est durable
        self.assertEqual(rig.session.mission_status("m")["requests"][0]["request_id"], "sub")

    def test_a_craft_goal_whose_planks_do_not_fit_one_per_cell_is_cut_into_lots_by_the_learned_sizes(self):
        # 5 entonnoirs : 40 planches (10 bûches) pour 35 cases libres, taille de pile des planches inconnue du moteur
        rig = self.rig(chest=CRAFT_STOCK)
        replies = self.serve(rig, [delegate(), *statuses(80), Item("state", when=lambda: False)])
        final = replies[-2].value
        self.assertEqual((final["status"], final["result"]["status"]), ("succeeded", "succeeded"), final["result"])
        self.assertEqual(final["result"]["report"]["produced"], [{"item": HOPPER, "count": 5}])
        self.assertEqual(rig.sim.stock()[HOPPER], 5)
        planks = "minecraft:oak_planks"
        self.assertEqual([size for item, size in rig.sim.lots if item == planks], [8, 2])  # 32 planches, puis 8
        self.assertNotIn("room_insufficient", json.dumps(final["result"]))
        self.assertEqual(rig.sim.stacks.lower(planks, "1.20.6"), 40)  # appris par la lecture, jamais supposé
        self.assertIsNone(rig.sim.stacks.proven(planks, "1.20.6"))  # aucun débordement : pas de maximum

    def test_a_craft_goal_learns_a_proven_maximum_from_an_overflow(self):
        rig = self.rig(chest=CRAFT_STOCK, caps={"minecraft:oak_planks": 16})
        replies = self.serve(rig, [delegate(), *statuses(80), Item("state", when=lambda: False)])
        final = replies[-2].value
        self.assertEqual(final["result"]["status"], "succeeded", final["result"])
        self.assertEqual(rig.sim.stock()[HOPPER], 5)
        self.assertEqual(rig.sim.stacks.proven("minecraft:oak_planks", "1.20.6"), 16)

    def test_a_smelt_goal_waits_by_spaced_reads_without_any_input(self):
        rig = self.rig(chest=SMELT_STOCK)
        replies = self.serve(rig, [delegate("sub", SMELT), *statuses(400)])
        final = replies[-1].value
        self.assertEqual(final["status"], "succeeded", final["result"])
        self.assertEqual(final["result"]["report"]["produced"], [{"item": IRON, "count": 8}])
        self.assertEqual(rig.sim.stock()[IRON], 8)
        executed = [name for name, _ in rig.sim.executed]
        self.assertEqual(executed[executed.index("smelt") + 1], "collect")  # aucune entrée pendant la cuisson
        reads = rig.sim.status_reads
        self.assertGreater(len(reads), 70)
        self.assertLessEqual(max(b - a for a, b in zip(reads, reads[1:], strict=False)), 2.0)  # CONTINUOUS_GAP
        self.assertEqual(final["result"]["announced"]["cook_seconds"], 80.0)

    def test_a_smelt_goal_from_a_chest_to_the_furnace_aims_each_station_with_the_real_target_driver(self):
        """E8.5 lot 3 : coffre source, puis four, puis joueur ; chaque visée passe par ``aim_at_block`` (angles
        calculés, bloc et type relus), jamais par un déplacement de la vue posé d'office par la simulation."""
        rig = self.rig(chest=SMELT_STOCK)
        replies = self.serve(rig, [delegate("sub", SMELT), *statuses(400)])
        final = replies[-1].value
        self.assertEqual(final["status"], "succeeded", final["result"])
        self.assertEqual(rig.sim.stock()[IRON], 8)
        self.assertEqual([block for block, _, _ in rig.sim.aimed], [CHEST, FURNACE])
        executed = [name for name, _ in rig.sim.executed]
        self.assertLess(executed.index("target"), executed.index("open"))
        self.assertEqual(executed.count("target"), 2)
        self.assertNotIn("navigate", executed)
        for block, yaw, pitch in rig.sim.aimed:
            # angles dérivés de l'œil, arrondis au dixième comme l'affiche F3
            self.assertLessEqual(abs(aim_angles(rig.config.zone.origin, block)[0] - yaw), 0.05 + 1e-9)
            self.assertLessEqual(abs(aim_angles(rig.config.zone.origin, block)[1] - pitch), 0.05 + 1e-9)

    def test_observations_come_back_at_the_deadline_while_the_goal_keeps_running(self):
        rig = self.rig(chest=SMELT_STOCK)
        rig.sim.cook_factor = 3.0  # le four réel est plus lent que la durée annoncée
        started = self.clock.now
        replies = []
        overdue = lambda: self.clock.now >= started + replies_deadline()  # noqa: E731

        def replies_deadline():
            return 224.0

        script = [delegate("sub", SMELT), Item("state"), Item("state", when=overdue),
                  Item("execute", {"request_id": "late", "action": {"name": "close", "args": {}},
                                   "observation": REFERENCE}, when=overdue),
                  Item("context", when=overdue), Item("mission_advance", {"mission_id": "m", "request_id": "late2"},
                                                      when=overdue),
                  status("sub", when=overdue), *statuses(400)]
        replies = self.serve(rig, script)
        self.assertEqual(replies[0].value["deadline_seconds"], replies_deadline())
        self.assertEqual(replies[1].error["code"], "sub_mission_active")
        self.assertFalse(replies[1].error["overdue"])
        state = replies[2]
        self.assertIsNone(state.error, state.error)
        self.assertEqual(state.value["observation"]["reading"]["screen"], "autre")  # lecture rendue en cours de but
        self.assertGreaterEqual(self.clock.now, started + 218.0)
        for refused in (replies[3], replies[5]):  # les actions restent refusées tant que le but tourne
            self.assertEqual(refused.error["code"], "sub_mission_active")
            self.assertTrue(refused.error["overdue"])
            self.assertEqual(refused.error["remaining_seconds"], 0.0)
        self.assertIsNone(replies[4].error)  # context : lecture permise
        self.assertEqual(replies[6].value["status"], "in_progress")
        self.assertEqual(replies[-1].value["status"], "succeeded")  # le but a continué jusqu'au bout

    def test_a_goal_past_its_own_budget_stops_and_leaves_a_resumable_cook(self):
        rig = self.rig(chest=SMELT_STOCK)
        rig.sim.cook_factor = 10.0
        replies = self.serve(rig, [delegate("sub", SMELT), *statuses(2000)])
        final = replies[-1].value
        self.assertEqual((final["status"], final["result"]["report"]["reason"]), ("blocked", "wall_budget_exhausted"))
        self.assertEqual(final["result"]["job"]["count"], 8)
        self.assertEqual(rig.sim.executed.count(("collect", None)), 0)

    def test_cancelling_midway_closes_the_furnace_once_and_returns_the_partial_report_then_resumes(self):
        rig = self.rig(chest=SMELT_STOCK)
        started, marks, after = self.clock.now, [], []
        cooking = lambda: rig.sim.furnace is not None and self.clock.now >= started + 30  # noqa: E731
        replies = self.serve(rig, [
            delegate("sub", SMELT), Item("request_cancel", {"request_id": "sub"}, when=cooking,
                                         before=lambda: marks.append(list(rig.sim.executed))),
            status("sub", before=lambda: after.append((rig.sim.station, rig.sim.furnace))),
            Item("request_cancel", {"request_id": "sub"}),  # idempotent
            Item("recipe", {"item": "hopper"}),
            delegate("again", RESUME), *statuses(400, "again")])
        cancelled = replies[1].value
        self.assertEqual((cancelled["status"], cancelled["result"]["status"]), ("cancelled", "cancelled"))
        report = cancelled["result"]["report"]
        self.assertEqual((report["status"], report["reason"]), ("blocked", "cancelled"))
        self.assertEqual(report["evidence"]["close_on_cancel"], {"status": "closed", "menu": "furnace"})
        self.assertNotIn("open_station", report["evidence"])  # le four n'est plus ouvert
        self.assertNotIn("menu_left_open", report["evidence"])
        self.assertTrue(report["evidence"]["cancelled_at_step_boundary"])
        self.assertEqual(cancelled["result"]["job"]["count"], 8)  # la cuisson reste mémorisée
        self.assertEqual(marks[0][-1], ("smelt", RAW))  # rien après la mise à cuire avant l'annulation
        self.assertEqual(rig.sim.executed[len(marks[0]):][:1], [("close", None)])  # puis un seul close
        self.assertIsNone(after[0][0])  # menu fermé
        self.assertIsNotNone(after[0][1])  # fermer le menu n'arrête pas la cuisson
        self.assertEqual(replies[2].value["status"], "cancelled")
        self.assertEqual(replies[3].value["status"], "cancelled")
        final = replies[-1].value
        self.assertEqual((final["status"], final["result"]["report"]["reason"]), ("succeeded", "goal_reached"))
        self.assertEqual(final["result"]["report"]["produced"], [{"item": IRON, "count": 8}])
        names = [name for name, _ in rig.sim.executed]
        self.assertEqual((names.count("smelt"), names.count("collect")), (1, 1))  # rien n'est rejoué
        self.assertEqual(rig.sim.stock()[IRON], 8)  # récupéré une seule fois, sans duplication

    # -- annulation : fermeture du menu ouvert par la sous-mission ---------------------------------------------------

    def cancel_run(self, rig, goal, ready, *, before=None, repeat=False):
        """Lance ``goal``, annule dès que ``ready()`` est vrai ; rend ``(réponse, entrées avant, entrées après)``."""
        marks = []
        items = [delegate("sub", goal),
                 Item("request_cancel", {"request_id": "sub"}, when=ready,
                      before=lambda: (marks.append(len(rig.sim.executed)), before and before()))]
        if repeat:
            items.append(Item("request_cancel", {"request_id": "sub"}))
        replies = self.serve(rig, items)
        return replies, marks[0], rig.sim.executed[marks[0]:]

    def test_cancelling_with_the_chest_open_closes_it_with_one_input(self):
        rig = self.rig(chest=CRAFT_STOCK)
        replies, _, sent = self.cancel_run(rig, CRAFT, lambda: rig.sim.open_chest is not None, repeat=True)
        report = replies[1].value["result"]["report"]
        self.assertEqual(replies[1].value["status"], "cancelled")
        self.assertEqual((report["status"], report["reason"]), ("blocked", "cancelled"))
        self.assertEqual(report["evidence"]["close_on_cancel"], {"status": "closed", "menu": "chest"})
        self.assertEqual(sent, [("close", None)])
        self.assertIsNone(rig.sim.open_chest)
        self.assertEqual(replies[2].value, replies[1].value)  # annulation répétée : même compte rendu
        self.assertEqual(rig.sim.executed[-1], ("close", None))
        self.assertEqual(self.record(rig)["status"], "cancelled")

    def test_a_repeated_cancel_sends_nothing_more(self):
        rig = self.rig(chest=CRAFT_STOCK)
        count = []
        replies = self.serve(rig, [
            delegate("sub", CRAFT),
            Item("request_cancel", {"request_id": "sub"}, when=lambda: rig.sim.open_chest is not None),
            Item("request_cancel", {"request_id": "sub"}, before=lambda: count.append(len(rig.sim.executed))),
            Item("request_cancel", {"request_id": "sub"})])
        self.assertEqual(replies[2].value, replies[1].value)
        self.assertEqual(replies[3].value, replies[1].value)
        self.assertEqual(len(rig.sim.executed), count[0])

    def test_cancelling_with_the_table_open_closes_it_with_one_input(self):
        rig = self.rig(chest=CRAFT_STOCK)
        ready = lambda: rig.sim.station is not None and rig.sim.station[0] == "crafting_table"  # noqa: E731
        replies, _, sent = self.cancel_run(rig, CRAFT, ready)
        report = replies[1].value["result"]["report"]
        self.assertEqual(report["evidence"]["close_on_cancel"], {"status": "closed", "menu": "crafting"})
        self.assertEqual(sent, [("close", None)])
        self.assertIsNone(rig.sim.station)

    def test_cancelling_in_the_game_view_sends_nothing(self):
        rig = self.rig(chest=CRAFT_STOCK)
        replies, _, sent = self.cancel_run(rig, CRAFT, lambda: True)
        report = replies[1].value["result"]["report"]
        self.assertEqual((replies[1].value["status"], report["reason"]), ("cancelled", "cancelled"))
        self.assertNotIn("close_on_cancel", report["evidence"])
        self.assertEqual(sent, [])

    def test_cancelling_with_a_carried_stack_sends_nothing_and_names_the_menu(self):
        rig = self.rig(chest=CRAFT_STOCK)
        ready = lambda: rig.sim.open_chest is not None  # noqa: E731
        replies, _, sent = self.cancel_run(rig, CRAFT, ready, before=lambda: setattr(rig.sim, "cursor_empty", False))
        report = replies[1].value["result"]["report"]
        self.assertEqual(replies[1].value["status"], "cancelled")
        self.assertEqual(report["evidence"]["menu_left_open"], {"menu": "chest", "reason": "carried_stack"})
        self.assertEqual(sent, [])

    @staticmethod
    def ignore_close(rig):
        """Le jeu ignore ``close`` : l'entrée part, mais aucune observation distincte ne la prouve."""
        real = rig.sim.execute

        def execute(action, before):
            if action.label == "close":
                rig.sim.guard()
                rig.sim.executed.append((action.label, action.item))
                return
            return real(action, before)

        rig.sim.execute = execute

    def test_cancelling_with_a_missing_proof_is_uncertain_without_a_second_close(self):
        rig = self.rig(chest=CRAFT_STOCK)
        ready = lambda: rig.sim.open_chest is not None  # noqa: E731
        replies, _, sent = self.cancel_run(rig, CRAFT, ready, before=lambda: self.ignore_close(rig),
                                           repeat=True)
        report = replies[1].value["result"]["report"]
        self.assertEqual((report["status"], report["reason"]), ("uncertain", "effect_unverified"))
        self.assertEqual(report["evidence"]["blocked_reason"], "cancelled")
        self.assertEqual(report["evidence"]["close_on_cancel"]["status"], "unverified")
        self.assertEqual([name for name, _ in sent].count("close"), 1)
        self.assertEqual(replies[2].value, replies[1].value)

    def test_cancelling_during_an_emergency_stop_sends_nothing(self):
        for how in ("flag", "transport"):
            with self.subTest(how=how):
                rig = Rig(self.database.with_name(f"{how}.sqlite3"), self.clock, chest=CRAFT_STOCK)
                target, name = (rig.sim, "stop_flag") if how == "flag" else (rig.session, "emergency_stop")
                replies, _, sent = self.cancel_run(rig, CRAFT, lambda sim=rig.sim: sim.open_chest is not None,
                                                   before=lambda t=target, n=name: setattr(t, n, True))
                report = replies[1].value["result"]["report"]
                self.assertEqual(sent, [])
                self.assertEqual(report["reason"], "cancelled")
                self.assertNotIn("close_on_cancel", report["evidence"])

    def test_the_end_of_the_service_sends_nothing(self):
        rig = self.rig(chest=CRAFT_STOCK)
        count = []
        self.serve(rig, [delegate("sub", CRAFT), status(when=lambda: rig.sim.open_chest is not None,
                                                        before=lambda: count.append(len(rig.sim.executed)))])
        self.assertIsNotNone(rig.sim.open_chest)  # fin de service : le menu reste ouvert, aucune entrée
        self.assertEqual(self.record(rig)["status"], "cancelled")
        self.assertEqual(len(rig.sim.executed), count[0])

    def test_f8_during_the_wait_stops_the_goal_without_any_further_input(self):
        rig = self.rig(chest=SMELT_STOCK)
        rig.sim.stop_at = self.clock.now + 40
        replies = self.serve(rig, [delegate("sub", SMELT), *statuses(400)])
        final = replies[-1].value
        self.assertEqual((final["status"], final["result"]["report"]["reason"]), ("blocked", "stopped"))
        self.assertEqual(rig.sim.executed[-1], ("smelt", RAW))
        self.assertEqual(rig.sim.stock()[IRON], 0)

    def test_the_stop_file_is_checked_before_every_step_not_only_while_waiting(self):
        rig = self.rig(chest=CRAFT_STOCK)
        replies = self.serve(rig, [delegate("sub", CRAFT), status(), status(), status(), status(),
                                   Item("request_status", {"request_id": "sub"},
                                        before=lambda: setattr(rig.sim, "stop_flag", True)), *statuses(40)])
        final = replies[-1].value
        self.assertEqual((final["status"], final["result"]["report"]["reason"]), ("blocked", "stopped"))
        executed = len(rig.sim.executed)
        self.assertLess(executed, 11)  # le but complet compte 11 entrées
        self.assertEqual(len(rig.sim.executed), executed)

    def test_the_recipe_operation_reads_the_book_without_observation_or_input(self):
        rig = self.rig()
        replies = self.serve(rig, [Item("recipe", {"item": "hopper", "quantity": 5}),
                                   Item("recipe", {"item": RAW}), Item("recipe", {"item": "minecraft:dirt"}),
                                   Item("recipe", {"item": "Bad Item"})])
        hopper = replies[0].value
        self.assertEqual((hopper["item"], hopper["known"], hopper["observation"]), (HOPPER, True, False))
        self.assertEqual(hopper["crafting"][0]["kind"], "shaped")
        raw = hopper["bill_of_materials"]["raw"]
        self.assertEqual(raw[IRON], 25)
        self.assertEqual(sum(count for item, count in raw.items() if item.endswith("_log")), 10)
        self.assertEqual(hopper["bill_of_materials"]["quantity"], 5)
        self.assertEqual(replies[1].value["smelts_into"][0]["result"], IRON)
        self.assertFalse(replies[2].value["known"])
        self.assertIsNotNone(replies[3].error)
        self.assertEqual((rig.sim.tick, rig.sim.executed), (0, []))  # aucune observation, aucune entrée

    def test_recipe_stays_available_during_a_sub_mission(self):
        rig = self.rig(chest=CRAFT_STOCK)
        replies = self.serve(rig, [delegate(), Item("recipe", {"item": "hopper"}), Item("mission_status",
                                                                                          {"mission_id": "m"}),
                                   Item("memory", {"dimension": "minecraft:overworld", "filters": {}})]
                              + ([Item("capabilities")] if self.KIND == "json" else []))
        self.assertTrue(all(reply.error is None for reply in replies), [r.error for r in replies])
        self.assertEqual(replies[2].value["active_sub_mission"]["request_id"], "sub")

    def test_an_invalid_goal_is_refused_at_once_without_a_row_or_an_input(self):
        rig = self.rig(chest=CRAFT_STOCK)
        replies = self.serve(rig, [delegate("bad", {**CRAFT, "source": [1, 2, 3]}),
                                   delegate("bad2", {"kind": "mine", "item": "stone"}),
                                   delegate("bad3", {"kind": "craft", "item": "hopper", "quantity": 0})])
        for reply in replies:
            self.assertEqual(reply.error["code"], "invalid_goal", reply.error)
        for request_id in ("bad", "bad2", "bad3"):
            self.assertIsNone(self.record(rig, request_id))
        self.assertEqual((rig.sim.tick, rig.sim.executed), (0, []))
        self.assertFalse(rig.session.busy())

    def test_a_goal_that_needs_a_choice_is_blocked_choice_unqualified(self):
        rig = self.rig(chest=[(IRON, 25), (OAK, 10), ("minecraft:birch_log", 10)])
        replies = self.serve(rig, [delegate(), *statuses(60)])
        final = replies[-1].value
        self.assertEqual((final["status"], final["result"]["report"]["reason"]), ("blocked", "choice_unqualified"))
        self.assertEqual(final["result"]["report"]["evidence"]["choices"][0]["kind"], "variant")
        self.assertNotIn("craft", [name for name, _ in rig.sim.executed])
        # Le but bloqué ferme lui-même le coffre resté ouvert (une seule fermeture), motif d'origine conservé.
        self.assertIsNone(rig.sim.open_chest)
        self.assertEqual([name for name, _ in rig.sim.executed].count("close"), 1)
        self.assertEqual(final["result"]["report"]["evidence"]["close_on_block"], {"status": "closed", "menu": "chest"})

    def test_a_failed_close_proof_on_a_blocked_goal_ends_unverified_without_a_second_close(self):
        rig = self.rig(chest=[(IRON, 25), (OAK, 10), ("minecraft:birch_log", 10)])
        real = rig.sim.execute

        def sticky(action, before):  # la fermeture ne ferme rien : la preuve (retour en vue de jeu) échoue
            if action.label == "close":
                rig.sim.executed.append((action.label, action.item))
                return
            real(action, before)

        rig.sim.execute = sticky
        replies = self.serve(rig, [delegate(), *statuses(60)])
        final = replies[-1].value
        report = final["result"]["report"]
        self.assertEqual((final["status"], report["status"], report["reason"]), ("unverified", "uncertain",
                                                                                "effect_unverified"))
        self.assertEqual(report["evidence"]["blocked_reason"], "choice_unqualified")
        self.assertEqual([name for name, _ in rig.sim.executed].count("close"), 1)

    def test_an_unproven_step_stays_reconcilable_and_the_goal_row_does_not_take_the_unresolved_slot(self):
        rig = self.rig(chest=CRAFT_STOCK)
        rig.sim.break_proof = "craft"
        replies = self.serve(rig, [delegate(), *statuses(60)])
        final = replies[-1].value
        self.assertEqual((final["status"], final["result"]["status"]), ("unverified", "uncertain"))
        self.assertEqual(final["result"]["report"]["reason"], "effect_unverified")
        step = final["result"]["step_requests"][-1]
        self.assertEqual(self.record(rig, step)["status"], "uncertain")
        self.assertEqual(rig.memory.pending(*rig.session.scope)["request_id"], step)
        refused = self.serve(rig, [delegate("next", CRAFT)])
        self.assertIn("réconcil", refused[0].error["message"])
        rig.sim.break_proof = None
        reconciled = self.serve(rig, [Item("request_reconcile", {"request_id": step})])[0].value
        self.assertEqual(reconciled["status"], "finished")
        self.assertEqual(reconciled["result"]["status"], "confirmed")
        self.assertIsNone(rig.memory.pending(*rig.session.scope))
        self.assertEqual(self.serve(rig, [Item("request_reconcile", {"request_id": "sub"})])[0].value["status"],
                         "unverified")  # la ligne de la sous-mission se rend telle quelle


class TestJsonServer(Scenarios, unittest.TestCase):
    KIND = "json"


class TestMcpServer(Scenarios, unittest.TestCase):
    KIND = "mcp"

    def test_the_tools_publish_the_new_operations_and_the_goal_criteria(self):
        rig = self.rig()
        tools = mcp.tools_for(rig.engine, None, rig.session)
        self.assertTrue({"minecraftia_request_cancel", "minecraftia_recipe"} <= set(tools))
        self.assertEqual(tools["minecraftia_recipe"]["inputSchema"]["required"], ["item"])
        self.assertIn("quantity", tools["minecraftia_recipe"]["inputSchema"]["properties"])
        options = tools["minecraftia_delegate"]["inputSchema"]["properties"]["criteria"]["anyOf"]
        self.assertTrue(any("goal" in option.get("properties", {}) for option in options))
        self.assertTrue(any("steps" in option.get("properties", {}) for option in options))  # ancien format conservé


# ---------------------------------------------------------------------------------------------------
# Sans transport
# ---------------------------------------------------------------------------------------------------

class TestDirect(Fixture, unittest.TestCase):
    KIND = "json"

    def start(self, rig, goal=CRAFT, request_id="sub"):
        return rig.session.delegate("m", request_id, "Sous-mission", {"goal": goal})

    def test_delegate_hands_the_mission_night_preference_to_the_goal(self):
        for night in (None, "ask", "sleep", "continue"):
            rig = self.rig(chest=CRAFT_STOCK)
            rig.session.mission_create(f"n-{night}", "Nuit", None, *([night] if night else []))
            rig.session.delegate(f"n-{night}", f"sub-{night}", "Sous-mission", {"goal": CRAFT})
            self.assertEqual(rig.session.active.run.night, night)
        rig = self.rig(chest=CRAFT_STOCK)  # lue au moment du delegate : un changement ultérieur vaut pour le suivant
        rig.session.mission_create("later", "Nuit", None)
        rig.session.mission_plan("later", night="sleep")
        rig.session.delegate("later", "sub-later", "Sous-mission", {"goal": CRAFT})
        self.assertEqual(rig.session.active.run.night, "sleep")

    def test_refusals_and_follow_up_cause_no_observation(self):
        rig = self.rig(chest=SMELT_STOCK)
        self.start(rig, SMELT)
        for _ in range(12):
            rig.session.run_sub_mission_step()
        tick, executed = rig.sim.tick, list(rig.sim.executed)
        for operation, args in (("state", {}), ("context", {}), ("mission_verify", {"mission_id": "m", "revision": 1}),
                                ("execute", {"request_id": "x", "action": {"name": "close", "args": {}},
                                             "observation": REFERENCE})):
            request = {"version": 1, "op": operation, **args}
            with self.assertRaises(SubMissionActive) as caught:
                protocol.dispatch(rig.engine, request, None, rig.session)
            self.assertEqual(caught.exception.code, "sub_mission_active")
        for operation, args in (("request_status", {"request_id": "sub"}), ("mission_status", {"mission_id": "m"}),
                                ("recipe", {"item": "hopper"}), ("capabilities", {}),
                                ("memory", {"dimension": "minecraft:overworld", "filters": {}})):
            protocol.dispatch(rig.engine, {"version": 1, "op": operation, **args}, None, rig.session)
        self.assertEqual((rig.sim.tick, rig.sim.executed), (tick, executed))
        live = rig.session.request_status("sub")
        self.assertEqual(live["status"], "in_progress")
        self.assertIsInstance(live["result"]["phase"], str)
        self.assertGreater(live["result"]["remaining_seconds"], 0)
        self.assertEqual(live["result"]["announced"]["deadline_seconds"], 224.0)

    def test_the_status_is_the_stored_row_with_the_live_overlay(self):
        rig = self.rig(chest=CRAFT_STOCK)
        self.start(rig)
        stored = self.record(rig)
        self.assertEqual((stored["status"], stored["result"]["goal"]), ("in_progress", CRAFT))
        self.assertEqual(stored["request"]["criteria"], {"goal": CRAFT})
        self.assertNotIn("remaining_seconds", stored["result"])  # le délai restant n'est jamais figé en base
        self.assertIn("remaining_seconds", rig.session.request_status("sub")["result"])
        summary = rig.session.request_status("sub", summary=True)
        self.assertEqual(summary["status"], "in_progress")

    def test_replaying_delegate_returns_the_follow_up_and_never_restarts(self):
        rig = self.rig(chest=CRAFT_STOCK)
        first = self.start(rig)
        for _ in range(5):
            rig.session.run_sub_mission_step()
        again = self.start(rig)
        self.assertEqual(again["request_id"], first["request_id"])
        self.assertEqual(again["status"], "in_progress")
        self.assertIn("phase", again["result"])
        with self.assertRaises(Uncertain):  # même identifiant, autre but
            self.start(rig, {**CRAFT, "quantity": 4})
        with self.assertRaises(SubMissionActive):
            self.start(rig, CRAFT, "other")

    def test_a_non_goal_delegate_is_refused_while_a_sub_mission_runs(self):
        rig = self.rig(chest=CRAFT_STOCK)
        self.start(rig)
        with self.assertRaises(SubMissionActive):
            rig.session.delegate("m", "legacy", "Fermer", {"name": "close", "args": {}})

    def test_the_old_delegate_forms_are_untouched_without_a_goal(self):
        rig = self.rig(chest=CRAFT_STOCK)
        with self.assertRaises(Uncertain) as caught:  # aucun agent local : refus d'avant, rien d'autre
            rig.session.delegate("m", "legacy", "Fermer", {"name": "close", "args": {}})
        self.assertNotIsInstance(caught.exception, SubMissionActive)
        steps = rig.session.delegate("m", "legacy2", "Fermer", {"steps": [{"name": "close", "args": {}}]})
        self.assertNotEqual(steps.get("status"), "in_progress")  # l'ancienne forme reste synchrone
        self.assertFalse(rig.session.busy())

    def test_a_backend_without_goals_refuses_them_cleanly(self):
        rig = self.rig()
        rig.session.goal_env_factory = None
        with self.assertRaises(Uncertain) as caught:
            self.start(rig)
        self.assertEqual(caught.exception.code, "goal_unavailable")
        rig.session.recipe_book = None
        with self.assertRaises(Uncertain) as caught:
            rig.session.recipe("hopper")
        self.assertEqual(caught.exception.code, "no_recipe_book")
        self.assertIsNone(self.record(rig))

    def test_a_missing_recipe_book_refuses_the_goal_before_any_row(self):
        rig = self.rig(chest=CRAFT_STOCK)
        with mock.patch.object(rig.sim, "_recipes", side_effect=InputRefused("no_recipe_book", "Aucun livre.")):
            with self.assertRaises(Uncertain) as caught:
                self.start(rig)
        self.assertEqual(caught.exception.code, "no_recipe_book")
        self.assertIsNone(self.record(rig))
        self.assertEqual(rig.sim.tick, 0)

    def test_the_wiring_of_the_screen_backend_installs_goals_and_recipes(self):
        from runtime.screen_control import screen_managed_session

        rig = self.rig()
        session = screen_managed_session(rig.engine, rig.memory, "w2", "screen", None, rig.sim)
        self.assertTrue(callable(session.goal_env_factory) and callable(session.recipe_book))
        self.assertIsNone(ManagedSession(rig.engine, rig.memory, "w3", "simulation").goal_env_factory)

    def test_error_bodies_carry_the_remaining_delay_flat(self):
        body = error_body(SubMissionActive("m", {"remaining_seconds": 12.5, "request_id": "sub"}))
        self.assertEqual(body, {"message": "m", "code": "sub_mission_active", "remaining_seconds": 12.5,
                                "request_id": "sub"})
        self.assertEqual(error_body(Uncertain("x")), {"message": "x"})  # corps d'avant inchangés

    # -- redémarrage -----------------------------------------------------------------------------------------------

    def interrupt_midway(self, **world):
        first = self.rig(chest=SMELT_STOCK, **world)
        self.start(first, SMELT)
        for _ in range(400):  # jusqu'en pleine cuisson, sans jamais terminer : le processus « meurt » ici
            first.session.run_sub_mission_step()
            if first.sim.furnace is not None and self.clock.now >= 1010:
                break
        self.assertTrue(first.session.busy())
        return first

    def test_a_restart_marks_the_sub_mission_interrupted_and_replays_no_input(self):
        first = self.interrupt_midway()
        executed = list(first.sim.executed)
        self.clock.advance(120)  # le serveur est éteint ; le jeu continue : la cuisson s'achève
        first.sim.station = None  # l'opérateur ferme le menu resté ouvert (le moteur exige la vue de jeu au démarrage)
        second = self.rig(sim=first.sim)
        self.assertEqual(second.session.interrupted, ["sub"])
        row = self.record(second)
        self.assertEqual((row["status"], row["result"]["status"]), ("interrupted", "interrupted"))
        self.assertEqual(row["result"]["goal"], SMELT)
        self.assertEqual(row["result"]["job"]["count"], 8)
        self.assertEqual(first.sim.executed, executed)  # aucune entrée rejouée au démarrage
        self.assertEqual(second.memory.pending(*second.session.scope), None)
        # nouvelle sous-mission qui relit le four : la cuisson est finie, un seul ``collect``, ni ``smelt`` ni clic
        # perdu
        self.start(second, RESUME, "resumed")
        for _ in range(60):
            second.session.run_sub_mission_step()
            if not second.session.busy():
                break
        self.assertEqual(second.session.request_status("sub")["status"], "interrupted")  # ligne d'origine intacte
        self.assertEqual(second.session.request_status("resumed")["status"], "succeeded")
        self.assertEqual(first.sim.stock()[IRON], 8)

    def test_resuming_reads_the_furnace_and_collects_exactly_once(self):
        first = self.interrupt_midway()
        self.clock.advance(120)
        first.sim.station = None
        second = self.rig(sim=first.sim)
        response = second.session.delegate("m", "resumed", "Reprendre", {"goal": RESUME})
        self.assertEqual(response["status"], "in_progress")
        self.assertLessEqual(response["cook_seconds"], 0.0)  # cuisson terminée pendant l'arrêt : rien à attendre
        for _ in range(60):
            second.session.run_sub_mission_step()
            if not second.session.busy():
                break
        final = second.session.request_status("resumed")
        self.assertEqual((final["status"], final["result"]["report"]["reason"]), ("succeeded", "goal_reached"))
        self.assertEqual(final["result"]["report"]["produced"], [{"item": IRON, "count": 8}])
        names = [name for name, _ in first.sim.executed]
        self.assertEqual((names.count("smelt"), names.count("collect")), (1, 1))
        self.assertEqual(first.sim.stock()[IRON], 8)

    def test_resuming_closes_a_furnace_left_open_then_collects_exactly_once(self):
        """Essai en jeu du 2026-12-17 : arrêt d'urgence pendant l'attente, menu du four resté ouvert (F3 recouvert)."""
        first = self.interrupt_midway()
        self.clock.advance(120)
        first.sim.hide_f3 = True  # le menu du four est toujours ouvert : aucune opération de l'opérateur
        self.assertIsNotNone(first.sim.station)
        second = self.rig(sim=first.sim)
        self.start(second, RESUME, "resumed")
        for _ in range(60):
            second.session.run_sub_mission_step()
            if not second.session.busy():
                break
        final = second.session.request_status("resumed")
        self.assertEqual((final["status"], final["result"]["report"]["reason"]), ("succeeded", "goal_reached"))
        self.assertEqual(final["result"]["report"]["produced"], [{"item": IRON, "count": 8}])
        names = [name for name, _ in first.sim.executed]
        self.assertEqual((names.count("smelt"), names.count("collect")), (1, 1))
        self.assertEqual(first.sim.stock()[IRON], 8)
        steps = final["result"]["report"]["evidence"]["steps"]
        self.assertIn("leftover_menu", [step["name"] for step in steps])
        self.assertEqual(steps[[s["name"] for s in steps].index("leftover_menu") + 1]["name"], "close")

    def test_a_new_goal_closes_a_chest_left_open(self):
        rig = self.rig(chest=SMELT_STOCK)
        rig.sim.open_chest = CHEST
        rig.sim.reading = dataclasses.replace(rig.sim.reading, screen="coffre")
        self.start(rig, SMELT)
        for _ in range(400):
            rig.session.run_sub_mission_step()
            if not rig.session.busy():
                break
        self.assertEqual(rig.sim.executed[0][0], "close")
        self.assertEqual(rig.session.request_status("sub")["result"]["report"]["reason"], "goal_reached")

    OFF_ORIGIN = (102.5, 65.0, 100.5)  # dans la zone, à 2 blocs de l'origine configurée

    def leave_menu_open(self, menu, *, off_origin=True, **world):
        """Rig dont le menu ``menu`` est resté ouvert au démarrage (F3 lisible), joueur hors de l'origine ou non."""
        self.database = self.database.with_name(f"worlds{len(getattr(self, 'rigs', []))}.sqlite3")  # mémoire neuve
        rig = self.rig(chest=SMELT_STOCK, **world)
        sim = rig.sim
        if off_origin:
            sim.reading = dataclasses.replace(sim.reading, position=self.OFF_ORIGIN)
        if menu == "chest":
            sim.open_chest = CHEST
            sim.reading = dataclasses.replace(sim.reading, screen="coffre")
        elif menu == "inventory":
            sim.reading = dataclasses.replace(sim.reading, screen="autre")
            sim.menu_override = "inventory"
            real = sim.execute

            def execute(action, before):
                real(action, before)
                if action.label == "close":
                    sim.menu_override, sim.reading = None, dataclasses.replace(sim.reading, screen="jeu")
            sim.execute = execute
        else:
            sim.station = ("crafting_table" if menu == "crafting" else "furnace", None)
        return rig

    def drive(self, rig, goal=SMELT, steps=40):
        self.start(rig, goal)
        for _ in range(steps):
            rig.session.run_sub_mission_step()
            if not rig.session.busy():
                break
        return rig.session.request_status("sub")["result"]["report"]

    def test_a_menu_left_open_off_origin_is_closed_then_the_goal_is_blocked_not_at_origin(self):
        for menu in ("chest", "crafting", "furnace", "inventory"):
            with self.subTest(menu=menu):
                rig = self.leave_menu_open(menu)
                report = self.drive(rig)
                self.assertEqual((report["status"], report["reason"]), ("blocked", "not_at_origin"))
                self.assertEqual([name for name, _ in rig.sim.executed], ["close"])  # un seul close, aucun déplacement
                self.assertEqual(report["actions_used"], 1)
                self.assertFalse(rig.engine.started)
                names = [step["name"] for step in report["evidence"]["steps"]]
                self.assertEqual(names[names.index("leftover_menu") + 1], "close")
                self.assertNotIn("close_on_block", report["evidence"])
                self.assertEqual(rig.sim.reading.screen, "jeu")

    def test_a_menu_left_open_at_the_origin_is_closed_then_the_goal_starts_normally(self):
        for menu in ("chest", "furnace"):
            with self.subTest(menu=menu):
                rig = self.leave_menu_open(menu, off_origin=False)
                report = self.drive(rig, steps=400)
                self.assertEqual((report["status"], report["reason"]), ("succeeded", "goal_reached"))
                self.assertEqual(rig.sim.executed[0][0], "close")
                self.assertTrue(rig.engine.started)

    def test_the_off_origin_close_keeps_the_start_rule_for_other_actions(self):
        rig = self.leave_menu_open("furnace")
        self.drive(rig)
        from minecraftia.engine import NotAtOrigin
        with self.assertRaises(NotAtOrigin):
            rig.engine.observe()  # la tolérance n'a servi qu'à la preuve de fermeture
        self.assertFalse(rig.engine.started)

    def test_resuming_with_the_furnace_open_off_origin_closes_it_then_is_blocked_not_at_origin(self):
        first = self.interrupt_midway()
        self.clock.advance(120)
        first.sim.reading = dataclasses.replace(first.sim.reading, position=self.OFF_ORIGIN)  # F3 lisible
        executed = list(first.sim.executed)
        second = self.rig(sim=first.sim)
        self.start(second, RESUME, "resumed")
        for _ in range(20):
            second.session.run_sub_mission_step()
            if not second.session.busy():
                break
        final = second.session.request_status("resumed")
        self.assertEqual((final["status"], final["result"]["report"]["reason"]), ("blocked", "not_at_origin"))
        self.assertEqual([name for name, _ in first.sim.executed[len(executed):]], ["close"])
        self.assertIsNone(first.sim.station)

    def propose_unstarted(self, rig, name="transfer_exact", **args):
        args = args or {"direction": "take", "item": RAW, "quantity": 8}
        return rig.engine.propose(name, args, rig.engine.observe())

    def test_only_close_is_proposed_before_the_start_off_origin_or_without_position(self):
        for menu, hide in (("chest", False), ("furnace", True), ("crafting", True), ("furnace", False)):
            with self.subTest(menu=menu, hide_f3=hide):
                rig = self.leave_menu_open(menu)
                rig.sim.hide_f3 = hide
                for name in ("transfer_exact", "open", "target"):
                    result = self.propose_unstarted(rig, name) if name == "transfer_exact" else \
                        rig.engine.propose(name, {} if name == "open" else {"target": list(CHEST)},
                                           rig.engine.observe())
                    self.assertNotEqual(result["status"], "confirmed", (name, result))
                self.assertEqual(rig.sim.executed, [])
                self.assertFalse(rig.engine.started)
                closed = rig.engine.propose("close", {}, rig.engine.observe())
                self.assertEqual(closed["status"], "confirmed", closed)
                self.assertEqual([name for name, _ in rig.sim.executed], ["close"])

    def test_a_chest_left_open_at_the_origin_keeps_its_behavior(self):
        rig = self.leave_menu_open("chest", off_origin=False)
        result = self.propose_unstarted(rig)
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual([name for name, _ in rig.sim.executed], ["transfer_exact"])

    def test_a_menu_off_origin_with_a_carried_stack_gets_no_input(self):
        rig = self.leave_menu_open("furnace")
        rig.sim.cursor_empty = False
        report = self.drive(rig)
        self.assertEqual((report["status"], report["reason"]), ("blocked", "carried_stack"))
        self.assertEqual(rig.sim.executed, [])

    def test_an_unknown_menu_off_origin_gets_no_input(self):
        for override in ("pause", "inconnu"):
            with self.subTest(menu=override):
                rig = self.leave_menu_open("furnace")
                rig.sim.menu_override = override
                report = self.drive(rig)
                self.assertEqual((report["status"], report["reason"]), ("blocked", "observation_unavailable"))
                self.assertEqual(rig.sim.executed, [])

    def test_the_stop_file_before_the_off_origin_close_sends_no_input(self):
        rig = self.leave_menu_open("furnace")
        self.start(rig, SMELT)
        rig.sim.stop_flag = True
        for _ in range(10):
            rig.session.run_sub_mission_step()
            if not rig.session.busy():
                break
        report = rig.session.request_status("sub")["result"]["report"]
        self.assertEqual((report["status"], report["reason"]), ("blocked", "stopped"))
        self.assertEqual(rig.sim.executed, [])

    def test_a_missing_close_proof_off_origin_ends_uncertain_without_a_second_attempt(self):
        rig = self.leave_menu_open("chest")
        original = rig.engine.confirm

        def failing(before, action):
            if action.label == "close":
                raise RuntimeError("preuve perdue")
            return original(before, action)

        rig.engine.confirm = failing
        report = self.drive(rig, steps=20)
        self.assertEqual((report["status"], report["reason"]), ("uncertain", "effect_unverified"))
        self.assertEqual([name for name, _ in rig.sim.executed], ["close"])

    def refused_leftover(self, reason, **change):
        first = self.interrupt_midway()
        first.sim.hide_f3 = True
        for name, value in change.items():
            setattr(first.sim, name, value)
        executed = list(first.sim.executed)
        second = self.rig(sim=first.sim)
        self.start(second, RESUME, "resumed")
        for _ in range(20):
            second.session.run_sub_mission_step()
            if not second.session.busy():
                break
        final = second.session.request_status("resumed")
        self.assertEqual((final["status"], final["result"]["report"]["reason"]), ("blocked", reason))
        self.assertEqual(first.sim.executed, executed)  # aucune entrée

    def test_a_carried_stack_refuses_the_resume_without_input(self):
        self.refused_leftover("carried_stack", cursor_empty=False)

    def test_a_pause_or_unknown_menu_refuses_the_resume_without_input(self):
        self.refused_leftover("observation_unavailable", menu_override="pause")

    def test_a_modified_furnace_is_never_collected_blindly_on_resume(self):
        first = self.interrupt_midway()
        first.sim.station = None
        first.sim.modify_furnace = True  # le four a été vidé ou modifié pendant l'arrêt
        second = self.rig(sim=first.sim)
        self.start(second, RESUME, "resumed")
        for _ in range(60):
            second.session.run_sub_mission_step()
            if not second.session.busy():
                break
        final = second.session.request_status("resumed")
        self.assertEqual((final["status"], final["result"]["report"]["reason"]), ("blocked", "furnace_modified"))
        self.assertNotIn("collect", [name for name, _ in first.sim.executed])

    def test_resume_needs_a_finished_sub_mission_with_a_remembered_cook(self):
        rig = self.rig(chest=CRAFT_STOCK)
        for goal, text in ((RESUME, "aucune sous-mission"), ):
            with self.assertRaisesRegex(Uncertain, text):
                rig.session.delegate("m", "r1", "Reprendre", {"goal": goal})
        self.start(rig, CRAFT, "done")
        for _ in range(40):
            rig.session.run_sub_mission_step()
        with self.assertRaisesRegex(Uncertain, "aucune cuisson"):
            rig.session.delegate("m", "r2", "Reprendre", {"goal": {**RESUME, "resume": "done"}})
        for bad in ({"kind": "smelt", "resume": "sub", "item": RAW, "destination": "player"},
                    {"kind": "smelt", "resume": 3, "destination": "player"},
                    {"kind": "smelt", "resume": "sub"}):
            with self.assertRaises(Uncertain):
                rig.session.delegate("m", "r3", "Reprendre", {"goal": bad})

    def test_the_end_of_the_service_stops_a_running_goal_without_input(self):
        rig = self.rig(chest=SMELT_STOCK)
        replies = self.serve(rig, [delegate("sub", SMELT), *statuses(30)])  # l'entrée se ferme en pleine cuisson
        self.assertEqual(replies[-1].value["status"], "in_progress")
        row = self.record(rig)
        self.assertEqual((row["status"], row["result"]["reason"]), ("cancelled", "service_closed"))
        self.assertNotIn("collect", [name for name, _ in rig.sim.executed])
        self.assertEqual(row["result"]["job"]["count"], 8)  # reprenable

    # -- mémoire --------------------------------------------------------------------------------------------------

    def test_the_schema_and_the_version_do_not_change(self):
        rig = self.rig(chest=CRAFT_STOCK)
        self.start(rig)
        with contextlib.closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
            names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'index')")}
        db.close()
        self.assertEqual(names - {"sqlite_autoindex_requests_1", "sqlite_autoindex_sessions_1",
                                  "sqlite_autoindex_missions_1", "sqlite_autoindex_mission_criteria_1",
                                  "sqlite_autoindex_facts_1", "sqlite_autoindex_snapshots_1"},
                         {"sessions", "snapshots", "facts", "session_scope", "requests", "mission_requests",
                          "one_unresolved_per_scope", "missions", "mission_criteria"})

    def test_an_old_database_is_read_as_before_without_migration(self):
        legacy = self.database.with_name("legacy.sqlite3")
        with contextlib.closing(sqlite3.connect(legacy)) as db, db:
            for statement in (*memory._SCHEMA, memory._CRITERIA_SCHEMA):
                db.execute(statement)
            db.execute("PRAGMA user_version = 3")
            db.execute("INSERT INTO missions VALUES ('screen.w', 'minecraft:overworld', 'm0', "
                       "'{\"objective\": \"x\", \"transfer\": null}', 1.0)")
            db.execute("INSERT INTO requests(world_id, dimension, request_id, session_id, mission_id, request, "
                       "status, result, prepared, started_at, updated_at) VALUES ('screen.w', 'minecraft:overworld', "
                       "'old', 's', 'm0', '{\"op\": \"delegate\", \"mission_id\": \"m\"}', 'finished', "
                       "'{\"status\": \"confirmed\", \"action\": null}', NULL, 1.0, 2.0)")
            before = sorted(db.execute("SELECT type, name, sql FROM sqlite_master").fetchall())
        world = memory.WorldMemory(legacy)
        scope = ("screen.w", "minecraft:overworld")
        self.assertEqual(world.get(*scope, "old")["status"], "finished")
        self.assertEqual(world.get(*scope, "old")["result"]["status"], "confirmed")
        self.assertEqual(world.interrupt_in_progress(*scope, reason="x"), [])
        with contextlib.closing(sqlite3.connect(legacy)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
            self.assertEqual(sorted(db.execute("SELECT type, name, sql FROM sqlite_master").fetchall()), before)
        rig = Rig(legacy, self.clock, chest=CRAFT_STOCK)  # une session complète s'ouvre dessus
        self.assertEqual(rig.session.request_status("old")["status"], "finished")
        self.assertEqual(rig.session.mission_status("m0")["requests"][0]["request_id"], "old")

    def test_memory_refuses_a_second_goal_and_a_goal_beside_an_unresolved_effect(self):
        world = memory.WorldMemory(self.database)
        scope = ("screen.w", "minecraft:overworld")
        request = {"op": "delegate", "mission_id": None}
        created, _ = world.begin_sub_mission(*scope, "a", request, session_id="s", progress={"status": "in_progress"})
        self.assertTrue(created)
        self.assertFalse(world.begin_sub_mission(*scope, "a", request, session_id="s", progress={})[0])  # rejeu
        with self.assertRaisesRegex(Uncertain, "déjà en cours"):
            world.begin_sub_mission(*scope, "b", {"op": "delegate", "x": 1}, session_id="s", progress={})
        self.assertTrue(world.update_sub_mission(*scope, "a", {"status": "in_progress", "phase": "take"}))
        world.end_sub_mission(*scope, "a", "blocked", {"status": "blocked"})
        self.assertFalse(world.update_sub_mission(*scope, "a", {"status": "in_progress"}))
        with self.assertRaises(Uncertain):
            world.end_sub_mission(*scope, "a", "succeeded", {"status": "succeeded"})
        with self.assertRaises(Uncertain):
            world.end_sub_mission(*scope, "a", "finished", {"status": "x"})
        world.begin(*scope, "p", {"op": "execute", "k": 1}, session_id="s")  # un effet en attente
        with self.assertRaisesRegex(Uncertain, "Réconcilier"):
            world.begin_sub_mission(*scope, "c", {"op": "delegate", "x": 2}, session_id="s", progress={})

    def test_the_new_operations_are_managed_operations_and_abandon_stays_off_the_protocol(self):
        self.assertEqual(MANAGED_OPERATIONS["request_cancel"], ("request_id",))
        self.assertEqual(MANAGED_OPERATIONS["recipe"], ("item",))
        self.assertNotIn("request_abandon", MANAGED_OPERATIONS)


class TestOneThreadLoop(unittest.TestCase):
    def test_a_lazy_source_is_read_in_the_calling_thread_until_a_poll_is_needed(self):
        before = threading.active_count()
        seen = []

        def lines():
            for index in range(3):
                seen.append(threading.current_thread().name)
                yield f"{index}\n"

        source = LineSource(lines())
        self.assertEqual(source.get(), "0\n")
        self.assertEqual(threading.active_count(), before)  # aucun fil sans sous-mission
        self.assertEqual(seen, [threading.current_thread().name])

    def test_the_reader_thread_only_queues_lines_and_keeps_order_and_eof(self):
        source = LineSource(iter(["a\n", "b\n", "c\n"]))
        got = []
        for _ in range(500):
            line = source.get(0.01)
            if line is EOF:
                break
            if line is not None:
                got.append(line)
        self.assertEqual(got, ["a\n", "b\n", "c\n"])
        self.assertIs(source.get(), EOF)
        self.assertIs(source.get(0), EOF)  # fin sticky

    def test_a_reader_failure_is_raised_in_the_main_thread(self):
        def broken():
            yield "ok\n"
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalide")

        source = LineSource(broken())
        self.assertEqual(source.get(1), "ok\n")
        with self.assertRaises(UnicodeDecodeError):
            while source.get(1) is None:
                pass

    def test_without_goals_the_source_is_simply_iterated(self):
        class Plain:
            goal_env_factory = None

        self.assertEqual(list(request_lines(["a", "b"], Plain())), ["a", "b"])
        self.assertEqual(list(request_lines(["a"], None)), ["a"])

    def test_alternation_is_one_request_then_one_step(self):
        class Managed:
            goal_env_factory = object()

            def __init__(self):
                self.steps, self.log = 3, []

            def busy(self):
                return self.steps > 0

            def run_sub_mission_step(self):
                self.steps -= 1
                self.log.append("step")

        managed, served = Managed(), []
        for line in request_lines(LineSource(iter(["r1", "r2", "r3", "r4"])), managed):
            served.append(line)
            managed.log.append(line)
        self.assertEqual(managed.log[:6], ["r1", "step", "r2", "step", "r3", "step"])
        self.assertEqual(served, ["r1", "r2", "r3", "r4"])

    def test_the_json_server_runs_a_goal_with_the_real_reader_thread(self):
        with tempfile.TemporaryDirectory() as folder:
            clock = Clock()
            rig = Rig(Path(folder) / "w.sqlite3", clock, chest=CRAFT_STOCK)
            wire, output = Wire("json"), io.StringIO()
            lines = [wire.line("delegate", mission_id="m", request_id="sub", objective="x", criteria={"goal": CRAFT})]
            lines += [wire.line("request_status", request_id="sub") for _ in range(80)]
            protocol.serve(rig.engine, LineSource(iter(lines)), output, None, rig.session)
            replies = wire.parse(output.getvalue())
            self.assertEqual(replies[0].value["status"], "in_progress")
            self.assertEqual(replies[-1].value["status"], "succeeded")
            self.assertEqual(rig.sim.stock()[HOPPER], 5)


class StopServing(Fixture):
    """Arrêt d'urgence pendant une sous-mission, avec le vrai filtre ``ServeJournal`` du backend écran : le compte rendu
    ``stopped`` est rendu par le même serveur, qui reste ouvert (simulation, aucune fenêtre)."""

    def serve_journal(self, rig, items):
        cli = TestJournalRequests().cli()
        control = SimpleNamespace(inputs=SimpleNamespace(desktop=SimpleNamespace(check_stop=rig.sim.check_stop)),
                                  journal_dicts=lambda: [])
        journal = cli.ServeJournal(io.StringIO(), control, io.StringIO())
        journal.managed = rig.session
        wire, output = Wire(self.KIND), io.StringIO()
        serve = protocol.serve if wire.kind == "json" else mcp.serve
        serve(rig.engine, journal.requests(Script(wire, items)), output, None, rig.session)
        return journal, wire.parse(output.getvalue())

    def stop(self, rig):
        return lambda: setattr(rig.sim, "stop_flag", True)

    def test_the_stopped_report_is_returned_by_the_same_server_which_stays_open(self):
        rig = self.rig(chest=CRAFT_STOCK)
        execute = Item("execute", {"request_id": "r", "action": {"name": "close", "args": {}},
                                   "observation": REFERENCE})
        journal, replies = self.serve_journal(rig, [
            delegate("sub", CRAFT), status(), status(), Item("request_status", {"request_id": "sub"},
                                                             before=self.stop(rig)),
            status(), execute, status(), Item("request_cancel", {"request_id": "sub"}), status()])
        self.assertEqual(len(replies), 9)  # aucune requête n'est perdue, le serveur ne se ferme qu'à la fin de l'entrée
        final = replies[4].value
        self.assertEqual((final["status"], final["result"]["report"]["reason"]), ("blocked", "stopped"), final)
        self.assertIsNone(replies[5].value)  # aucune nouvelle action tant que le fichier d'arrêt existe
        self.assertIn("message", replies[5].error)
        self.assertEqual(replies[6].value["status"], "blocked")
        self.assertEqual(replies[7].value["status"], "blocked")  # request_cancel rend le même compte rendu final
        self.assertEqual(replies[8].value["status"], "blocked")
        self.assertEqual(self.record(rig)["status"], "blocked")
        self.assertEqual(journal.status, "stopped")
        self.assertLess(len(rig.sim.executed), 11)

    def test_a_stop_without_any_sub_mission_still_ends_the_service(self):
        rig = self.rig(chest=CRAFT_STOCK)
        _, replies = self.serve_journal(rig, [Item("capabilities", before=self.stop(rig)), Item("capabilities")])
        self.assertEqual(replies, [])


class StopServingJson(StopServing, unittest.TestCase):
    KIND = "json"


class StopServingMcp(StopServing, unittest.TestCase):
    KIND = "mcp"


class TestStepNeverEndsTheLoop(Fixture, unittest.TestCase):
    KIND = "json"

    def started(self, request_id="sub"):
        rig = self.rig(chest=CRAFT_STOCK)
        rig.session.delegate("m", request_id, "Sous-mission", {"goal": CRAFT})
        return rig

    def test_a_control_error_that_is_a_stop_concludes_stopped_without_input(self):
        rig = self.started()

        def stopping():
            rig.sim.stop_flag = True
            raise ControlError("Stopped: F8 or stop file.")

        with mock.patch.object(rig.session.active.run, "step", side_effect=stopping):
            # la vérification préalable passe : l'arrêt se lève pendant le pas, avant toute entrée
            record = rig.session.run_sub_mission_step()
        self.assertEqual((record["status"], record["result"]["report"]["reason"]), ("blocked", "stopped"), record)
        self.assertEqual(rig.sim.executed, [])

    def test_an_unexpected_error_is_uncertain_and_never_escapes_the_loop(self):
        for number, error in enumerate((ControlError("fenêtre perdue"), KeyError("x"))):
            with self.subTest(error=type(error).__name__):
                rig = self.started(f"sub{number}")
                with mock.patch.object(rig.session.active.run, "step", side_effect=error):
                    record = rig.session.run_sub_mission_step()
                self.assertEqual((record["status"], record["result"]["report"]["reason"]),
                                 ("unverified", "step_failed"), record)
                self.assertIsNone(rig.session.active)

    def test_an_error_after_an_input_stays_uncertain_even_if_stopped(self):
        rig = self.started()
        run = rig.session.active.run

        def input_then_stop():
            rig.session.active.step_no += 1  # une entrée a pu partir pendant ce pas
            rig.sim.stop_flag = True
            raise ControlError("Stopped: F8 or stop file.")

        with mock.patch.object(run, "step", side_effect=input_then_stop):
            record = rig.session.run_sub_mission_step()
        self.assertEqual((record["status"], record["result"]["report"]["reason"]), ("unverified", "step_failed"))


class TestJournalRequests(unittest.TestCase):
    """``ServeJournal.requests`` : arrêt d'urgence vérifié et journal écrit dans le fil appelant, lecture avec délai."""

    def cli(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location("mc_cli_sub", ROOT / "scripts" / "mc.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def journal(self, stop=None):
        from types import SimpleNamespace

        cli = self.cli()
        log = io.StringIO()
        checks = []

        def check_stop():
            checks.append(threading.current_thread().name)
            if stop is not None and stop():
                raise cli.ControlError("Stopped: F8 or stop file.")

        control = SimpleNamespace(inputs=SimpleNamespace(desktop=SimpleNamespace(check_stop=check_stop)),
                                  journal_dicts=lambda: [])
        return cli.ServeJournal(log, control, io.StringIO()), log, checks

    def test_it_iterates_like_the_old_generator_and_logs_each_request(self):
        journal, log, checks = self.journal()
        self.assertEqual(list(journal.requests(iter(["a\n", "b\n"]))), ["a\n", "b\n"])
        self.assertEqual(len(checks), 2)
        self.assertEqual({threading.current_thread().name}, set(checks))
        self.assertEqual([json.loads(row)["line"] for row in log.getvalue().splitlines()], ["a", "b"])
        self.assertEqual((journal.status, journal.reason), ("closed", "input_closed"))

    def test_an_emergency_stop_ends_the_service_before_the_next_request(self):
        state = {"stop": False}
        journal, _, _ = self.journal(lambda: state["stop"])
        feed = journal.requests(iter(["a\n", "b\n"]))
        self.assertEqual(next(feed), "a\n")
        state["stop"] = True
        with self.assertRaises(StopIteration):
            next(feed)
        self.assertEqual(journal.status, "stopped")
        self.assertIs(feed.get(), EOF)

    def test_an_emergency_stop_keeps_serving_while_a_sub_mission_is_unreported(self):
        from types import SimpleNamespace

        journal, _, _ = self.journal(lambda: state["stop"])
        state = {"stop": False}
        journal.managed = SimpleNamespace(keeps_serving_after_stop=lambda: True, emergency_stop=False)
        feed = journal.requests(iter(["a\n", "b\n", "c\n"]))
        self.assertEqual(next(feed), "a\n")
        state["stop"] = True
        self.assertEqual(next(feed), "b\n")  # l'arrêt ne ferme plus le service : le suivi reste servi
        self.assertTrue(journal.managed.emergency_stop)
        self.assertEqual(journal.status, "stopped")
        state["stop"] = False
        self.assertEqual(next(feed), "c\n")
        self.assertFalse(journal.managed.emergency_stop)

    def test_a_poll_without_a_line_neither_checks_nor_logs(self):
        journal, log, checks = self.journal()
        release = threading.Event()

        def slow():
            release.wait(5)
            yield "late\n"

        feed = journal.requests(LineSource(slow()))
        self.assertIsNone(feed.get(0))
        self.assertEqual((checks, log.getvalue()), ([], ""))
        release.set()
        self.assertEqual(feed.get(5), "late\n")
        self.assertEqual(len(checks), 1)


if __name__ == "__main__":
    unittest.main()
