"""Critères de construction sur la carte des blocs prouvés (E12, docs/monde-construire.md B5, B6, B9)."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.block_map import BlockMap, evaluate_block_criterion, recheck_candidates, validate_block_criterion
from minecraftia.objectives import CRITERIA_SCHEMA, evaluate, validate_criteria
from minecraftia.state import Uncertain

PLANKS = "minecraft:oak_planks"
STONE = "minecraft:stone"
NOW = 1000.0


def known(**cells):
    """Carte à partir de ``{"x_y_z": (état, bloc[, session[, âge]])}``."""
    facts = BlockMap()
    for name, spec in cells.items():
        state, block, *rest = spec
        session = rest[0] if rest else "s1"
        age = rest[1] if len(rest) > 1 else 5.0
        cell = tuple(int(v) for v in name.lstrip("c").replace("m", "-").split("_"))
        facts.record(cell, state, block, proof="inspected", source="inspect_block", session_id=session, at=NOW - age)
    return facts


def judge(criterion, facts, session="s1", near=None):
    return evaluate_block_criterion(criterion, facts, session_id=session, now=NOW, near=near)


class BlockAtTests(unittest.TestCase):
    CRITERION = {"id": "c", "kind": "block_at", "at": [0, 64, 0], "block": PLANKS}

    def test_true_false_unknown(self):
        self.assertEqual(judge(self.CRITERION, known(c0_64_0=("solid", PLANKS)))["status"], "confirmed")
        row = judge(self.CRITERION, known(c0_64_0=("solid", STONE)))
        self.assertEqual((row["status"], row["evidence"]["contrary"]), ("unmet", [[0, 64, 0]]))
        self.assertEqual(judge(self.CRITERION, known(c0_64_0=("empty", None)))["status"], "unmet")
        row = judge(self.CRITERION, BlockMap())
        self.assertEqual((row["status"], row["evidence"]["unproven"], row["evidence"]["recheck"]),
                         ("unavailable", [[0, 64, 0]], [[0, 64, 0]]))
        self.assertEqual(row["evidence"]["evidence"], "block_map")
        self.assertEqual(row["evidence"]["session_id"], "s1")

    def test_unknown_identifier_neither_proves_nor_contradicts(self):
        row = judge(self.CRITERION, known(c0_64_0=("solid", None)))
        self.assertEqual((row["status"], row["evidence"]["unproven_count"], row["evidence"]["remembered"]),
                         ("unavailable", 1, 0))

    def test_air(self):
        criterion = {"id": "c", "kind": "block_at", "at": [0, 64, 0], "block": "air"}
        self.assertEqual(judge(criterion, known(c0_64_0=("empty", None)))["status"], "confirmed")
        self.assertEqual(judge(criterion, known(c0_64_0=("solid", None)))["status"], "unmet")

    def test_freshness_other_session_and_age(self):
        other = judge(self.CRITERION, known(c0_64_0=("solid", PLANKS, "old")))
        self.assertEqual((other["status"], other["evidence"]["remembered"]), ("unavailable", 1))
        # QV1 : un fait de la session prouve toute la session ; ``max_age_seconds`` donné borne encore l'âge.
        self.assertEqual(judge(self.CRITERION, known(c0_64_0=("solid", STONE, "s1", 7200.0)))["status"], "unmet")
        bounded = {**self.CRITERION, "max_age_seconds": 600}
        stale = judge(bounded, known(c0_64_0=("solid", STONE, "s1", 601.0)))
        self.assertEqual(stale["status"], "unavailable")  # contraire mais au-delà de la borne : rien n'est conclu
        self.assertEqual(judge(bounded, known(c0_64_0=("solid", PLANKS, "s1", 599.0)))["status"], "confirmed")
        self.assertEqual(judge(self.CRITERION, known(c0_64_0=("solid", PLANKS)), session=None)["status"],
                         "unavailable")


class VolumeTests(unittest.TestCase):
    def test_solid_with_and_without_identifier(self):
        box = {"id": "v", "kind": "volume", "min": [0, 64, 0], "max": [1, 64, 0], "fill": "solid"}
        full = known(c0_64_0=("solid", None), c1_64_0=("solid", STONE))
        self.assertEqual(judge(box, full)["status"], "confirmed")
        self.assertEqual(judge({**box, "block": STONE}, full)["status"], "unavailable")
        self.assertEqual(judge({**box, "block": PLANKS}, full)["status"], "unmet")
        self.assertEqual(judge(box, known(c0_64_0=("solid", None)))["evidence"]["unproven"], [[1, 64, 0]])

    def test_empty(self):
        box = {"id": "v", "kind": "volume", "min": [0, 64, 0], "max": [0, 65, 0], "fill": "empty"}
        self.assertEqual(judge(box, known(c0_64_0=("empty", None), c0_65_0=("empty", None)))["status"], "confirmed")
        self.assertEqual(judge(box, known(c0_64_0=("empty", None), c0_65_0=("solid", None)))["status"], "unmet")

    def test_validation(self):
        for bad in ({"fill": "empty", "block": STONE}, {"fill": "full"}, {"max": [100, 100, 100]},
                    {"min": [2, 64, 0]}):
            criterion = {"id": "v", "kind": "volume", "min": [0, 64, 0], "max": [1, 64, 0], "fill": "solid", **bad}
            with self.assertRaises(Uncertain, msg=bad):
                validate_block_criterion(criterion)
        validate_block_criterion({"id": "v", "kind": "volume", "min": [0, 0, 0], "max": [15, 15, 15],
                                  "fill": "empty"})  # 4 096 cases : à la borne


class EnclosureTests(unittest.TestCase):
    # Intérieur 1 x 2 x 1 en (0, 64..65, 0) : coque de 10 cases (4 murs x 2, sol, toit).
    CRITERION = {"id": "e", "kind": "enclosure", "min": [0, 64, 0], "max": [0, 65, 0],
                 "openings": [[1, 64, 0]], "interior": "empty"}

    def shell(self, missing=(), **extra):
        cells = {}
        for x, y, z in [(1, 64, 0), (-1, 64, 0), (0, 64, 1), (0, 64, -1), (1, 65, 0), (-1, 65, 0), (0, 65, 1),
                        (0, 65, -1), (0, 63, 0), (0, 66, 0)]:
            if (x, y, z) not in missing and (x, y, z) != (1, 64, 0):
                cells[f"c{x}_{y}_{z}".replace("-", "m")] = ("solid", None)
        cells.update(c0_64_0=("empty", None), c0_65_0=("empty", None))
        cells.update(extra)
        return known(**cells)

    def test_closed_with_opening(self):
        row = judge(self.CRITERION, self.shell())
        self.assertEqual(row["status"], "confirmed")
        self.assertEqual(row["evidence"]["cells"], 11)  # 9 cases de coque (ouverture exclue) et 2 intérieures

    def test_missing_wall_unknown_then_open(self):
        row = judge(self.CRITERION, self.shell(missing={(0, 65, 1)}))
        self.assertEqual((row["status"], row["evidence"]["unproven"]), ("unavailable", [[0, 65, 1]]))
        row = judge(self.CRITERION, self.shell(missing={(0, 65, 1)}, c0_65_1=("empty", None)))
        self.assertEqual((row["status"], row["evidence"]["contrary"]), ("unmet", [[0, 65, 1]]))

    def test_interior_rule(self):
        cluttered = self.shell(c0_64_0=("solid", STONE))
        self.assertEqual(judge(self.CRITERION, cluttered)["status"], "unmet")
        self.assertEqual(judge({**self.CRITERION, "interior": "any"}, cluttered)["status"], "confirmed")

    def test_validation(self):
        for bad in ({"openings": [[1, 65, 1]]}, {"openings": [[0, 64, 0]]}, {"openings": [[1, 64, 0]] * 2},
                    {"interior": "full"}, {"openings": [[x, 64, 0] for x in range(9)]}):
            with self.assertRaises(Uncertain, msg=bad):
                validate_block_criterion({**self.CRITERION, **bad})


class StructureTests(unittest.TestCase):
    CRITERION = {"id": "s", "kind": "structure", "origin": [10, 64, 10],
                 "blocks": [{"at": [0, 0, 0], "block": STONE}, {"at": [1, 0, 0], "block": PLANKS},
                            {"at": [0, 1, 0], "block": "air"}]}

    def test_statuses(self):
        self.assertEqual(judge(self.CRITERION, known(c10_64_10=("solid", STONE), c11_64_10=("solid", PLANKS),
                                                     c10_65_10=("empty", None)))["status"], "confirmed")
        partial = judge(self.CRITERION, known(c10_64_10=("solid", STONE)), near=(11.5, 64, 10.5))
        self.assertEqual(partial["status"], "unavailable")
        self.assertEqual(partial["evidence"]["recheck"], [[11, 64, 10], [10, 65, 10]])
        self.assertEqual(judge(self.CRITERION, known(c11_64_10=("solid", STONE)))["status"], "unmet")

    def test_validation(self):
        for blocks in ([], [{"at": [33, 0, 0], "block": STONE}],
                       [{"at": [0, 0, 0], "block": STONE}, {"at": [0, 0, 0], "block": PLANKS}],
                       [{"at": [0, 0, 0], "block": "stone"}], [{"at": [0, 0, 0]}]):
            with self.assertRaises(Uncertain, msg=blocks):
                validate_block_criterion({**self.CRITERION, "blocks": blocks})


class SharedTests(unittest.TestCase):
    def test_recheck_bounded_and_sorted(self):
        cells = [(x, 64, 0) for x in range(40)]
        self.assertEqual(len(recheck_candidates(cells)), 16)
        self.assertEqual(recheck_candidates(cells, near=(30.2, 64, 0))[0], [30, 64, 0])

    def test_max_age_bounds(self):
        for age in (0, 3601, "600", True):
            with self.assertRaises(Uncertain, msg=age):
                validate_block_criterion({"id": "c", "kind": "block_at", "at": [0, 0, 0], "block": STONE,
                                          "max_age_seconds": age})

    def test_evidence_bounds(self):
        criterion = {"id": "v", "kind": "volume", "min": [0, 0, 0], "max": [9, 9, 0], "fill": "empty"}
        row = judge(criterion, BlockMap())
        evidence = row["evidence"]
        self.assertEqual((len(evidence["unproven"]), evidence["unproven_count"], len(evidence["recheck"])),
                         (64, 100, 16))


class ProtocolCriteriaTests(unittest.TestCase):
    def test_schema_accepts_new_kinds_and_keeps_old_ones(self):
        kinds = [entry["properties"]["kind"]["const"] for entry in CRITERIA_SCHEMA["items"]["oneOf"]]
        self.assertEqual(kinds, ["action_effect", "state", "position", "inventory", "block_at", "volume",
                                 "enclosure", "structure"])
        self.assertEqual(CRITERIA_SCHEMA["items"]["oneOf"][3]["required"],
                         ["id", "kind", "owner", "chest", "item", "min", "max"])
        block_at = CRITERIA_SCHEMA["items"]["oneOf"][4]
        self.assertEqual(block_at["required"], ["id", "kind", "at", "block"])

    def test_validate_criteria_mixes_kinds(self):
        criteria = [{"id": "p", "kind": "position", "center": [0, 64, 0], "radius": 2},
                    {"id": "b", "kind": "block_at", "at": [0, 64, 0], "block": STONE},
                    {"id": "e", "kind": "enclosure", "min": [0, 64, 0], "max": [0, 64, 0]}]
        self.assertEqual(validate_criteria(criteria), criteria)
        with self.assertRaises(Uncertain):
            validate_criteria([{"id": "b", "kind": "block_at", "at": [0, 64, 0], "block": STONE, "extra": 1}])

    def test_objectives_evaluate_without_map(self):
        criterion = {"id": "b", "kind": "block_at", "at": [0, 64, 0], "block": STONE}
        row = evaluate(criterion, None, {}, "pas d'observation")
        self.assertEqual(row["status"], "unavailable")
        row = evaluate(criterion, None, {}, "", block_map=known(c0_64_0=("solid", STONE)), session_id="s1", now=NOW)
        self.assertEqual(row["status"], "confirmed")


if __name__ == "__main__":
    unittest.main()
