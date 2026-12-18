"""Carte des blocs dans la session gérée (E12, docs/monde-construire.md B3, B7, B9) : point d'accroche, critères,
opérations ``blocks`` et ``blocks_inspect``, exposition JSON v1 et MCP. Simulation seulement."""

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from manager_support import CHEST, ManagerCase
from minecraftia.manager import MANAGED_OPERATIONS
from minecraftia.mcp import tools_for
from minecraftia.protocol import dispatch
from minecraftia.simulation import make_simulation
from minecraftia.state import Uncertain

PLANKS = "minecraft:oak_planks"
STONE = "minecraft:stone"
CELL = [101, 64, 98]
BOX = {"min": [100, 63, 97], "max": [103, 66, 100]}


class ManagedBlocksTests(ManagerCase):
    def session(self):
        return self.new_session(make_simulation(self.config, "normal"))

    def fake_propose(self, results):
        """``Engine.propose`` factice : rend tour à tour ``results`` (complétés de l'observation de départ)."""
        queue = list(results)
        calls = []

        def propose(name, args, observation, *, before_execute=None, internal=False):
            calls.append((name, args, internal))
            return {**queue.pop(0), "observation": observation.public()}

        return patch.object(self.engine, "propose", side_effect=propose), calls

    def place(self, session, request_id, status="confirmed", place_status="placed"):
        observation = session.state()["observation"]
        reference = {key: observation[key] for key in ("session_id", "tick")}
        patcher, _ = self.fake_propose([{"status": status, "place": {"status": place_status, "target": CELL,
                                                                     "item": PLANKS}}])
        with patcher:
            return session.execute(request_id, {"name": "place_block", "args": {"target": CELL, "item": PLANKS}},
                                   reference)

    def fact(self, session, cell=CELL):
        return next((row for row in session.blocks(BOX)["facts"] if row["at"] == cell), None)

    # -- point d'accroche B3 ---------------------------------------------------------------------------------------

    def test_confirmed_place_recorded(self):
        session = self.session()
        record = self.place(session, "p1")
        self.assertEqual(record["result"]["status"], "confirmed")
        self.assertNotIn("block_map_error", record["result"])
        fact = self.fact(session)
        self.assertEqual((fact["state"], fact["block"], fact["proof"], fact["source"], fact["proven"]),
                         ("solid", PLANKS, "placed", "place_block", True))
        self.assertEqual(fact["session_id"], self.engine.latest.session_id)
        self.assertEqual(fact["request_id"], "p1")

    def test_uncertain_or_failed_place_not_recorded(self):
        session = self.session()
        self.place(session, "p1", status="uncertain")
        self.assertIsNone(self.fact(session))
        session.memory.abandon(*session.scope, "p1", reason="test")
        self.place(session, "p2", status="failed", place_status="failed")
        self.assertIsNone(self.fact(session))

    def test_map_error_never_changes_status(self):
        session = self.session()
        with patch.object(session.memory, "save_block_facts", side_effect=Uncertain("disque plein")):
            record = self.place(session, "p1")
        self.assertEqual((record["status"], record["result"]["status"]), ("finished", "confirmed"))
        self.assertIn("disque plein", record["result"]["block_map_error"])
        self.assertIsNone(self.fact(session))

    def test_targeted_block_of_observation_recorded(self):
        session = self.session()
        observation = session.state()["observation"]
        reference = {key: observation[key] for key in ("session_id", "tick")}
        result = session.execute("t1", {"name": "target", "args": {"target": CHEST}}, reference)
        self.assertEqual(result["result"]["status"], "confirmed")
        session.state()
        fact = self.fact(session, CHEST)
        self.assertEqual((fact["state"], fact["block"], fact["proof"], fact["source"]),
                         ("solid", "minecraft:chest", "targeted", "observation"))

    # -- critères -----------------------------------------------------------------------------------------------------

    def test_mission_verify_block_at_and_other_session(self):
        session = self.session()
        session.mission_create("base", "Poser une planche", None)
        session.mission_define("base", 1, [{"id": "planche", "kind": "block_at", "at": CELL, "block": PLANKS}])
        self.place(session, "p1")
        check = session.mission_verify("base", 1)["verification"]["checks"][0]
        self.assertEqual((check["status"], check["evidence"]["proven"]), ("confirmed", 1))
        self.assertEqual(check["evidence"]["session_id"], self.engine.latest.session_id)
        # Autre session d'observation (même session_id que ``s-autre``) : le fait n'est plus que remémoré.
        foreign = replace(self.engine.latest, session_id="s-autre")
        with patch.object(session, "observe", side_effect=Uncertain("pas de lecture")), \
                patch.object(session.engine, "latest", foreign):
            check = session.mission_verify("base", 1)["verification"]["checks"][0]
        self.assertEqual((check["status"], check["evidence"]["remembered"], check["evidence"]["session_id"]),
                         ("unavailable", 1, "s-autre"))
        # Sans aucune lecture : tout est remémoré.
        reopened = self.new_session(make_simulation(self.config, "normal"))
        reopened.engine.latest = None
        with patch.object(reopened, "observe", side_effect=Uncertain("pas de lecture")):
            check = reopened.mission_verify("base", 1)["verification"]["checks"][0]
        self.assertEqual((check["status"], check["evidence"]["remembered"], check["evidence"]["unproven"]),
                         ("unavailable", 1, [CELL]))

    def test_mission_verify_enclosure_missing_wall(self):
        session = self.session()
        session.mission_create("abri", "Abri", None)
        session.mission_define("abri", 1, [{"id": "abri", "kind": "enclosure", "min": [101, 64, 98],
                                            "max": [101, 64, 98], "openings": [[102, 64, 98]]}])
        session.state()
        sid = self.engine.latest.session_id
        now = session.memory.wall_clock()
        walls = [[100, 64, 98], [101, 64, 99], [101, 64, 97], [101, 63, 98]]
        session.record_block_facts([(tuple(c), "solid", STONE, "inspected", "inspect_block") for c in walls],
                                   session_id=sid, at=now)
        check = session.mission_verify("abri", 1)["verification"]["checks"][0]
        self.assertEqual((check["status"], check["evidence"]["unproven"]), ("unavailable", [[101, 65, 98]]))
        session.record_block_facts([((101, 65, 98), "empty", None, "inspected", "inspect_block")], session_id=sid)
        check = session.mission_verify("abri", 1)["verification"]["checks"][0]
        self.assertEqual((check["status"], check["evidence"]["contrary"]), ("unmet", [[101, 65, 98]]))
        session.record_block_facts([((101, 65, 98), "solid", STONE, "inspected", "inspect_block")], session_id=sid)
        self.assertEqual(session.mission_verify("abri", 1)["verification"]["status"], "confirmed")

    # -- opérations ---------------------------------------------------------------------------------------------------

    def test_blocks_operation_reads_without_input(self):
        session = self.session()
        self.place(session, "p1")
        with patch.object(self.engine.backend, "execute") as sender, \
                patch.object(self.engine.backend, "observe") as reader:
            answer = dispatch(self.engine, {"version": 1, "op": "blocks", "box": BOX}, managed=session)
        sender.assert_not_called()
        reader.assert_not_called()
        self.assertEqual(answer["summary"]["cells"], len(answer["facts"]))
        self.assertTrue({"at", "state", "block", "proof", "source", "session_id", "observed_unix", "proven"}
                        <= answer["facts"][0].keys())
        with self.assertRaises(Uncertain):
            session.blocks({"min": [0, 0, 0], "max": [16, 16, 16]})
        with self.assertRaises(Uncertain):
            session.blocks({"min": [0, 0, 0]})

    def test_blocks_inspect_records_facts_and_stops(self):
        session = self.session()
        cells = [[101, 64, 98], [101, 65, 98], [101, 66, 98]]
        patcher, calls = self.fake_propose([
            {"status": "confirmed", "inspect": {"status": "solid", "target": cells[0], "block": STONE,
                                                "seen": cells[0], "seen_block": STONE}},
            {"status": "confirmed", "inspect": {"status": "empty", "target": cells[1], "block": None,
                                                "seen": [101, 66, 99], "seen_block": PLANKS}},
            {"status": "uncertain", "reason": "lecture ambiguë"},
        ])
        with patcher:
            answer = session.blocks_inspect("insp", cells)
        self.assertEqual((answer["status"], answer["completed"], answer["total"]), ("uncertain", 2, 3))
        self.assertEqual([step["request_id"] for step in answer["steps"]], ["insp#1", "insp#2", "insp#3"])
        self.assertEqual(calls, [("inspect_block", {"target": cell}, True) for cell in cells])
        self.assertEqual({(tuple(f["at"]), f["state"], f["proof"]) for f in answer["facts"]},
                         {((101, 64, 98), "solid", "inspected"), ((101, 65, 98), "empty", "inspected"),
                          ((101, 66, 99), "solid", "inspected")})
        self.assertEqual(self.fact(session, [101, 64, 98])["block"], STONE)
        # La case incertaine attend sa réconciliation : un rejeu ne renvoie rien et s'arrête au même point.
        with patch.object(self.engine, "propose") as again:
            replay = session.blocks_inspect("insp", cells)
        again.assert_not_called()
        self.assertEqual(replay["completed"], 2)

    def test_blocks_inspect_validation_and_sub_mission_guard(self):
        session = self.session()
        for cells in ([], [[0, 0, 0]] * 2, [[x, 0, 0] for x in range(17)], [[0.5, 0, 0]]):
            with self.assertRaises(Uncertain, msg=cells):
                session.blocks_inspect("i", cells)
        session.active = object()
        with patch.object(session, "refusal", return_value=Uncertain("sous-mission")) as refusal:
            with self.assertRaises(Uncertain):
                session.blocks_inspect("i", [[0, 0, 0]])
            refusal.assert_called_with("blocks_inspect")
            session.guard_operation("blocks")  # lecture permise pendant une sous-mission
            with self.assertRaises(Uncertain):
                session.guard_operation("blocks_inspect")
        session.active = None

    def test_protocol_and_mcp_exposure(self):
        session = self.session()
        self.assertEqual(MANAGED_OPERATIONS["blocks"], ("box",))
        self.assertEqual(MANAGED_OPERATIONS["blocks_inspect"], ("request_id", "cells"))
        tools = tools_for(self.engine, None, session)
        self.assertEqual(tools["minecraftia_blocks"]["inputSchema"]["required"], ["box"])
        self.assertEqual(tools["minecraftia_blocks_inspect"]["inputSchema"]["required"], ["request_id", "cells"])
        schema = tools["minecraftia_mission_define"]["inputSchema"]["properties"]["criteria"]
        self.assertIn("structure", [entry["properties"]["kind"]["const"] for entry in schema["items"]["oneOf"]])
        with self.assertRaises(Uncertain):
            dispatch(self.engine, {"version": 1, "op": "blocks", "box": BOX, "extra": 1}, managed=session)
        context = session.context()
        self.assertIn("block_at", str(context["criteria_schema"]))
        self.assertEqual(tools["minecraftia_build_plan"]["inputSchema"]["required"], ["template"])

    # -- plan de construction (B8) -----------------------------------------------------------------------------------

    def test_build_plan_uses_block_map_and_skips_done(self):
        session = self.session()
        self.place(session, "p1")  # CELL prouvée oak_planks dans cette session
        template = {"origin": CELL, "blocks": [{"at": [0, 0, 0], "block": PLANKS}, {"at": [1, 0, 0], "block": PLANKS},
                                               {"at": [0, 1, 0], "block": STONE}]}
        response = dispatch(self.engine, {"version": 1, "op": "build_plan", "template": template}, managed=session)
        self.assertEqual(response["done"], [CELL])
        planned = [step["at"] for step in response["order"]]
        self.assertEqual(sorted(planned), sorted([[102, 64, 98], [101, 65, 98]]))  # appuyés sur la case posée
        self.assertEqual(response["unsupported"], [])
        self.assertEqual(response["criterion"]["kind"], "structure")
        self.assertEqual(response["materials"]["needed"], {PLANKS: 1, STONE: 1})
        for sub in response["sub_missions"]:
            self.assertLessEqual(len(sub["criteria"]["steps"]), 8)
        # Critère rendu accepté tel quel par ``mission_define``.
        session.mission_create("m", "Construire", None)
        session.mission_define("m", 1, [response["criterion"]])

    # -- décisions du joueur QV1 et QV2 (2026-12-18) -------------------------------------------------------------------

    def test_uncertain_place_invalidates_known_fact(self):
        session = self.session()
        self.place(session, "p1")
        self.assertTrue(self.fact(session)["proven"])
        self.place(session, "p2", status="uncertain")
        fact = self.fact(session)
        self.assertEqual((fact["invalidated"], fact["proven"], fact["proof"]), (True, False, "placed"))

    def test_walked_cells_copied_as_weak_proof(self):
        from minecraftia.terrain import TerrainMap

        session = self.session()
        session.state()
        terrain = TerrainMap()
        terrain.observe(tuple(CELL), "solid", STONE, session.memory.wall_clock(), "probe")
        self.engine.backend.terrain = terrain
        try:
            self.assertEqual(session.sync_walked_blocks(), 1)
            self.assertEqual(session.sync_walked_blocks(), 0)  # rien de neuf depuis le repère
            fact = self.fact(session)
            self.assertEqual((fact["proof"], fact["source"], fact["proven"]), ("walked", "terrain", False))
            self.assertEqual(len(terrain.take_changes()), 1)  # la carte du terrain n'a pas été vidée
            # Case devenue douteuse (``observed_at`` inchangé) : la preuve de la carte des blocs tombe.
            self.place(session, "p1")
            self.assertTrue(self.fact(session)["proven"])
            terrain.observe(tuple(CELL), "empty", None, 0.0, "probe")  # vide traversé contre le bloc connu
            session.sync_walked_blocks()
            fact = self.fact(session)
            self.assertEqual((fact["invalidated"], fact["proven"]), (True, False))
        finally:
            del self.engine.backend.terrain

    def test_build_plan_invalid_template_refused(self):
        session = self.session()
        with self.assertRaises(Uncertain):
            session.build_plan({"origin": CELL, "blocks": []})


if __name__ == "__main__":
    unittest.main()
