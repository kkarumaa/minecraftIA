"""Plan de construction déterministe (E12, B8) : module pur, sans entrée ni accès au jeu.

À partir d'un gabarit fourni par la manageuse et d'une lecture de la carte des blocs, le code calcule l'ordre de pose,
les appuis, les matériaux manquants et le découpage en sous-missions bornées. Aucune décision n'est laissée au modèle.
"""
from __future__ import annotations

from .block_place import FACES, OPPOSITE, SIDES, is_gravity_block, neighbor
from .engine import ITEM
from .state import Uncertain

MAX_TEMPLATE_BLOCKS = 512
MAX_OFFSET = 32
MAX_SUB_STEPS = 8
SUPPORT_SIDES = tuple(SIDES)  # ordre fixe : north, south, west, east
assert set(SUPPORT_SIDES) <= set(FACES)


def _integer(value):
    return type(value) is int


def _vector(value, name, bound=None):
    if not isinstance(value, (list, tuple)) or len(value) != 3 or not all(_integer(v) for v in value):
        raise Uncertain(f"Gabarit invalide : « {name} » doit être trois entiers [x, y, z].")
    if bound is not None and any(abs(v) > bound for v in value):
        raise Uncertain(f"Gabarit invalide : « {name} » dépasse {bound} blocs de l'origine.")
    return [int(v) for v in value]


def validate_template(template):
    """Valide un gabarit ``{"origin": [x, y, z], "blocks": [{"at": [dx, dy, dz], "block": id}]}`` et le rend
    normalisé (listes, blocs triés par position relative). Lève ``Uncertain`` sinon."""
    if not isinstance(template, dict):
        raise Uncertain("Gabarit invalide : un objet {origin, blocks} est attendu.")
    extra = set(template) - {"origin", "blocks"}
    if extra:
        raise Uncertain(f"Gabarit invalide : clé inconnue {sorted(extra)}.")
    if "origin" not in template or "blocks" not in template:
        raise Uncertain("Gabarit invalide : « origin » et « blocks » sont requis.")
    origin = _vector(template["origin"], "origin")
    blocks = template["blocks"]
    if not isinstance(blocks, list) or not 1 <= len(blocks) <= MAX_TEMPLATE_BLOCKS:
        raise Uncertain(f"Gabarit invalide : « blocks » compte de 1 à {MAX_TEMPLATE_BLOCKS} blocs.")
    seen, normalized = set(), []
    for entry in blocks:
        if not isinstance(entry, dict) or set(entry) != {"at", "block"}:
            raise Uncertain("Gabarit invalide : chaque bloc est {\"at\": [dx, dy, dz], \"block\": identifiant}.")
        at = _vector(entry["at"], "at", MAX_OFFSET)
        block = entry["block"]
        if not isinstance(block, str) or not ITEM.fullmatch(block):
            raise Uncertain(f"Gabarit invalide : identifiant de bloc illisible ({block!r}).")
        if tuple(at) in seen:
            raise Uncertain(f"Gabarit invalide : position en double {at}.")
        seen.add(tuple(at))
        normalized.append({"at": at, "block": block})
    normalized.sort(key=lambda b: (b["at"][1], b["at"][0], b["at"][2]))
    return {"origin": origin, "blocks": normalized}


def _support_for(cell, block, solid):
    """Meilleur appui ``(case, face)`` de ``cell`` ou ``None`` : dessous, côtés dans l'ordre fixe, dessus."""
    below = neighbor(cell, "down")
    if solid(below):
        return below, "up"
    if is_gravity_block(block):
        return None
    for side in SUPPORT_SIDES:
        other = neighbor(cell, side)
        if solid(other):
            return other, OPPOSITE[side]
    above = neighbor(cell, "up")
    if solid(above):
        return above, "down"
    return None


def plan_build(template, known, *, inventory=None, max_steps=MAX_SUB_STEPS):
    """Plan déterministe d'une construction.

    ``known(cell)`` rend ``None`` (inconnu) ou ``(state, block, proven)`` ; ``inventory`` est ``{id: quantité}`` ou
    ``None`` (illisible). Rend un dict JSON-sérialisable (voir ``docs/monde-construire.md``, B8)."""
    template = validate_template(template)
    if not _integer(max_steps) or not 1 <= max_steps <= MAX_SUB_STEPS:
        raise Uncertain(f"« max_steps » doit être un entier de 1 à {MAX_SUB_STEPS}.")
    ox, oy, oz = template["origin"]
    absolute = sorted(
        (((ox + b["at"][0], oy + b["at"][1], oz + b["at"][2]), b["block"]) for b in template["blocks"]),
        key=lambda item: (item[0][1], item[0][0], item[0][2]))

    facts = {}

    def fact(cell):
        if cell not in facts:
            facts[cell] = known(cell)
        return facts[cell]

    done, conflicts, pending = [], [], []
    for cell, block in absolute:
        found = fact(cell)
        if found is not None and found[2] and found[0] == "solid":
            if found[1] == block:
                done.append(list(cell))
            else:
                conflicts.append({"at": list(cell), "found": found[1]})
            continue
        pending.append((cell, block))
    pending.sort(key=lambda item: (item[0][1], abs(item[0][0] - ox) + abs(item[0][1] - oy) + abs(item[0][2] - oz),
                                   item[0][0], item[0][2]))

    placed = set()

    def solid(cell):
        if cell in placed:
            return True
        found = fact(cell)
        return found is not None and found[0] == "solid"

    order = []
    remaining = list(pending)
    while remaining:
        for index, (cell, block) in enumerate(remaining):
            support = _support_for(cell, block, solid)
            if support is not None:
                order.append({"at": list(cell), "block": block, "support": list(support[0]), "face": support[1]})
                placed.add(cell)
                del remaining[index]
                break
        else:
            break
    unsupported = [list(cell) for cell, _ in remaining]

    needed = {}
    for step in order:
        needed[step["block"]] = needed.get(step["block"], 0) + 1
    needed = dict(sorted(needed.items()))
    if inventory is None:
        have, missing = None, None
    else:
        have = {k: inventory[k] for k in sorted(inventory)}
        missing = {k: n - have.get(k, 0) for k, n in needed.items() if n > have.get(k, 0)}

    sub_missions, current = [], None
    for step in order:
        if current is None or current["item"] != step["block"] or len(current["cells"]) >= max_steps:
            current = {"item": step["block"], "cells": []}
            sub_missions.append(current)
        current["cells"].append(step["at"])
    for sub in sub_missions:
        count = len(sub["cells"])
        sub["objective"] = f"Poser {count} bloc{'s' if count > 1 else ''} de {sub['item']}"
        sub["criteria"] = {"steps": [{"name": "place_block", "args": {"target": list(cell), "item": sub["item"]}}
                                     for cell in sub["cells"]]}
    sub_missions = [{"objective": s["objective"], "item": s["item"], "cells": s["cells"],
                     "criteria": s["criteria"]} for s in sub_missions]

    return {
        "origin": list(template["origin"]),
        "blocks": [{"at": list(cell), "block": block} for cell, block in absolute],
        "done": done,
        "conflicts": conflicts,
        "order": order,
        "unsupported": unsupported,
        "materials": {"needed": needed, "have": have, "missing": missing},
        "sub_missions": sub_missions,
        "criterion": {"id": "structure", "kind": "structure", "origin": list(template["origin"]),
                      "blocks": [{"at": list(b["at"]), "block": b["block"]} for b in template["blocks"]]},
    }
