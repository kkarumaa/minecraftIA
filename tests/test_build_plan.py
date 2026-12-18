import json
import random

import pytest

from minecraftia.build_plan import plan_build, validate_template
from minecraftia.state import Uncertain

STONE = "minecraft:stone"
SAND = "minecraft:sand"


def world(solids=(), empties=(), proven=True, blocks=None):
    blocks = blocks or {}
    solids, empties = set(map(tuple, solids)), set(map(tuple, empties))

    def known(cell):
        if cell in solids:
            return "solid", blocks.get(cell), proven
        if cell in empties:
            return "empty", None, proven
        return None
    return known


def ground(y, x0=-5, x1=5, z0=-5, z1=5):
    return [(x, y, z) for x in range(x0, x1 + 1) for z in range(z0, z1 + 1)]


def tpl(*blocks, origin=(0, 0, 0)):
    return {"origin": list(origin), "blocks": [{"at": list(at), "block": b} for at, b in blocks]}


@pytest.mark.parametrize("bad", [
    None, [], {"origin": [0, 0, 0]}, {"blocks": []},
    {"origin": [0, 0, 0], "blocks": [], },
    {"origin": [0, 0], "blocks": [{"at": [0, 0, 0], "block": STONE}]},
    {"origin": [0, 0, 0.5], "blocks": [{"at": [0, 0, 0], "block": STONE}]},
    {"origin": [0, 0, 0], "blocks": [{"at": [33, 0, 0], "block": STONE}]},
    {"origin": [0, 0, 0], "blocks": [{"at": [0, 0, 0], "block": "stone"}]},
    {"origin": [0, 0, 0], "blocks": [{"at": [0, 0, 0], "block": STONE, "x": 1}]},
    {"origin": [0, 0, 0], "blocks": [{"at": [0, 0, 0], "block": STONE}] * 2},
    {"origin": [0, 0, 0], "blocks": [{"at": [0, 0, 0], "block": STONE}], "extra": 1},
    {"origin": [0, 0, 0], "blocks": [{"at": [i % 30, i // 30, 0], "block": STONE} for i in range(513)]},
    {"origin": [True, 0, 0], "blocks": [{"at": [0, 0, 0], "block": STONE}]},
])
def test_invalid_template(bad):
    with pytest.raises(Uncertain):
        validate_template(bad)


def test_wall_on_known_ground():
    blocks = [((x, y, 0), STONE) for x in range(3) for y in range(2)]
    plan = plan_build(tpl(*blocks, origin=(10, 64, 10)), world(solids=ground(63, 5, 15, 5, 15)))
    assert plan["unsupported"] == [] and plan["done"] == [] and plan["conflicts"] == []
    assert len(plan["order"]) == 6
    assert [s["at"][1] for s in plan["order"]] == [64, 64, 64, 65, 65, 65]
    assert plan["order"][0] == {"at": [10, 64, 10], "block": STONE, "support": [10, 63, 10], "face": "up"}
    assert plan["materials"] == {"needed": {STONE: 6}, "have": None, "missing": None}
    assert plan["criterion"]["kind"] == "structure" and plan["origin"] == [10, 64, 10]
    json.dumps(plan)


def test_overhang_after_neighbour():
    # (1,0,0) n'a rien dessous mais (0,0,0) lui sert d'appui latéral ; (0,0,0) est posé sur le sol.
    solids = [(0, -1, 0)]
    plan = plan_build(tpl(((1, 0, 0), STONE), ((0, 0, 0), STONE)), world(solids=solids))
    assert [s["at"] for s in plan["order"]] == [[0, 0, 0], [1, 0, 0]]
    assert plan["order"][1]["support"] == [0, 0, 0] and plan["order"][1]["face"] == "east"


def test_support_from_above_last_resort():
    plan = plan_build(tpl(((0, 0, 0), STONE)), world(solids=[(0, 1, 0)]))
    assert plan["order"][0]["support"] == [0, 1, 0] and plan["order"][0]["face"] == "down"


def test_unsupported_tower():
    plan = plan_build(tpl(((0, 5, 0), STONE), ((0, 6, 0), STONE)), world())
    assert plan["order"] == [] and plan["unsupported"] == [[0, 5, 0], [0, 6, 0]]
    assert plan["materials"]["needed"] == {}


def test_gravity_needs_support_below():
    side_only = world(solids=[(1, 0, 0)])
    plan = plan_build(tpl(((0, 0, 0), SAND)), side_only)
    assert plan["order"] == [] and plan["unsupported"] == [[0, 0, 0]]
    plan = plan_build(tpl(((0, 0, 0), SAND)), world(solids=[(0, -1, 0)]))
    assert plan["order"][0]["face"] == "up"


def test_done_and_conflicts():
    known = world(solids=[(0, -1, 0), (1, -1, 0), (2, -1, 0), (0, 0, 0), (1, 0, 0)],
                  blocks={(0, 0, 0): STONE, (1, 0, 0): "minecraft:dirt"})
    plan = plan_build(tpl(((0, 0, 0), STONE), ((1, 0, 0), STONE), ((2, 0, 0), STONE)), known)
    assert plan["done"] == [[0, 0, 0]]
    assert plan["conflicts"] == [{"at": [1, 0, 0], "found": "minecraft:dirt"}]
    assert [s["at"] for s in plan["order"]] == [[2, 0, 0]]


def test_unknown_identifier_is_conflict_and_unproven_is_planned():
    known = world(solids=[(0, -1, 0), (0, 0, 0)])
    plan = plan_build(tpl(((0, 0, 0), STONE)), known)
    assert plan["conflicts"] == [{"at": [0, 0, 0], "found": None}]
    remembered = world(solids=[(0, -1, 0), (0, 0, 0)], proven=False, blocks={(0, 0, 0): STONE})
    plan = plan_build(tpl(((0, 0, 0), STONE)), remembered)
    assert plan["done"] == [] and len(plan["order"]) == 1


def test_materials_missing_and_unreadable_inventory():
    blocks = [((x, 0, 0), STONE) for x in range(3)] + [((3, 0, 0), "minecraft:glass")]
    known = world(solids=ground(-1))
    plan = plan_build(tpl(*blocks), known, inventory={STONE: 1, "minecraft:dirt": 5})
    assert plan["materials"]["needed"] == {"minecraft:glass": 1, STONE: 3}
    assert plan["materials"]["missing"] == {"minecraft:glass": 1, STONE: 2}
    assert plan["materials"]["have"] == {"minecraft:dirt": 5, STONE: 1}
    assert plan_build(tpl(*blocks), known)["materials"]["missing"] is None


def test_split_by_eight_and_by_item():
    known = world(solids=ground(-1, -1, 20, -1, 1))
    blocks = [((x, 0, 0), STONE) for x in range(10)]
    plan = plan_build(tpl(*blocks), known)
    assert [len(s["cells"]) for s in plan["sub_missions"]] == [8, 2]
    first = plan["sub_missions"][0]
    assert first["criteria"]["steps"][0] == {"name": "place_block", "args": {"target": [0, 0, 0], "item": STONE}}
    assert len(first["criteria"]["steps"]) == 8 and isinstance(first["objective"], str)
    mixed = [((0, 0, 0), STONE), ((1, 0, 0), "minecraft:glass"), ((2, 0, 0), STONE)]
    plan = plan_build(tpl(*mixed), known, max_steps=2)
    assert [s["item"] for s in plan["sub_missions"]] == [STONE, "minecraft:glass", STONE]
    with pytest.raises(Uncertain):
        plan_build(tpl(*mixed), known, max_steps=9)


def test_deterministic_and_permutation_invariant():
    known = world(solids=ground(-1))
    blocks = [((x, y, z), STONE if (x + y) % 2 else "minecraft:glass")
              for x in range(3) for y in range(3) for z in range(2)]
    first = plan_build(tpl(*blocks), known)
    assert plan_build(tpl(*blocks), known) == first
    shuffled = list(blocks)
    random.Random(7).shuffle(shuffled)
    assert plan_build(tpl(*shuffled), known) == first
