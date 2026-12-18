"""Carte des blocs prouvés et critères de construction (chantier E12, docs/monde-construire.md, B1–B6).

Un **fait** par case ``(x, y, z)`` d'un monde et d'une dimension : ``state`` (``solid`` / ``empty``), ``block``
(identifiant, ou ``None`` s'il n'est pas lu), ``proof`` (niveau de preuve, B2), ``source``, ``session_id``,
``request_id`` facultatif, ``observed_unix`` (heure murale), ``confirmations`` et ``contradictions``.

Distincte de la carte du terrain (``terrain.py``, chantier « Déplacement ») : celle-ci sert à **prouver** une
construction. Le fait le plus récent l'emporte (une pose ou un cassage changent réellement le monde) ; une
contradiction est comptée. Exceptions : un bloc plein d'identifiant inconnu ne remplace pas un bloc plein d'identifiant
connu, et un simple bloc visé (``targeted``) ne remplace pas un fait plus fort qu'il confirme : la confirmation est
comptée sans rafraîchir le fait (limite documentée : la revérification passe par ``inspect_block``).

Fraîcheur (B5, décision du joueur QV1 du 2026-12-18) : un fait **prouve** quelque chose pour un critère s'il vient de
la session courante, **pendant toute la session**, sauf s'il a été **invalidé** par une action qui a pu changer la case
(pose ou cassage à l'effet incertain, bloc à gravité au-dessus d'une case cassée) ; ``max_age_seconds``, facultatif,
borne encore l'âge s'il est donné. Un fait d'une autre session est **remémoré** : utile pour planifier, jamais pour
conclure.

Preuve faible (QV2) : ``walked``, case vue pendant la marche (carte du terrain du déplacement, copiée en lecture
seule) : utile pour planifier, **jamais** suffisante pour qu'un critère conclue. Elle ne remplace pas un fait plus fort
qu'elle confirme ; un vide traversé contre un bloc plein plus fort l'invalide seulement (un rayon passe à travers un
bloc non plein).

Module pur : aucune capture, aucune entrée, aucune base de données.
"""

import math
import re
from dataclasses import dataclass, replace

from .state import Uncertain

SOLID, EMPTY = "solid", "empty"
STATES = (SOLID, EMPTY)
PROOFS = ("placed", "broken", "inspected", "targeted", "walked")
WEAK_PROOFS = frozenset({"walked"})  # QV2 : planifier seulement, jamais conclure
SOURCES = ("place_block", "break_block", "observation", "inspect_block", "terrain")
AIR = "air"
MAX_COORD = 30_000_000
MAX_CRITERION_CELLS = 4096
MAX_OPENINGS = 8
MAX_STRUCTURE_BLOCKS = 512
MAX_STRUCTURE_OFFSET = 32
DEFAULT_MAX_AGE = None  # QV1 (2026-12-18) : toute la session ; ``max_age_seconds`` reste accepté
MAX_MAX_AGE = 3600
MAX_CONTRARY = 32
MAX_UNPROVEN = 64
MAX_RECHECK = 16
BLOCK_ID = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")
# Identifiant des stations reconnues par le bloc visé d'une observation complète (``target_type``) ; le lit (couleur
# inconnue) et tout autre bloc restent d'identifiant inconnu.
STATION_BLOCKS = {"chest": "minecraft:chest", "crafting_table": "minecraft:crafting_table",
                  "furnace": "minecraft:furnace"}
CRITERIA_KINDS = ("block_at", "volume", "enclosure", "structure")


def cell_key(cell):
    if (not isinstance(cell, (tuple, list)) or len(cell) != 3 or not all(type(c) is int for c in cell)
            or any(abs(c) > MAX_COORD for c in cell)):
        raise Uncertain("Coordonnées de case invalides.")
    return tuple(cell)


def block_id(value):
    return isinstance(value, str) and len(value) <= 128 and BLOCK_ID.fullmatch(value) is not None


@dataclass(frozen=True)
class BlockFact:
    state: str
    block: str | None
    proof: str
    source: str
    session_id: str
    observed_unix: float
    request_id: str | None = None
    confirmations: int = 1
    contradictions: int = 0
    invalidated: bool = False  # QV1 : une action a pu changer la case depuis ce fait

    def __post_init__(self):
        if (self.state not in STATES or self.proof not in PROOFS or self.source not in SOURCES
                or self.block is not None and (self.state != SOLID or not block_id(self.block))
                or not isinstance(self.session_id, str) or not self.session_id
                or self.request_id is not None and (not isinstance(self.request_id, str) or not self.request_id)
                or type(self.observed_unix) not in (int, float) or not math.isfinite(self.observed_unix)
                or type(self.confirmations) is not int or self.confirmations < 1
                or type(self.contradictions) is not int or self.contradictions < 0
                or type(self.invalidated) is not bool):
            raise Uncertain("Fait de bloc invalide.")

    def public(self, cell, *, proven=None):
        row = {"at": list(cell), "state": self.state, "block": self.block, "proof": self.proof,
               "source": self.source, "session_id": self.session_id, "request_id": self.request_id,
               "observed_unix": self.observed_unix, "confirmations": self.confirmations,
               "contradictions": self.contradictions, "invalidated": self.invalidated}
        if proven is not None:
            row["proven"] = proven
        return row


def is_proven(fact, *, session_id, now, max_age=DEFAULT_MAX_AGE):
    """Le fait prouve-t-il quelque chose maintenant : même session, non invalidé, preuve non faible, et âge borné
    seulement si ``max_age`` est donné (QV1, QV2) ?"""
    return (fact is not None and session_id is not None and fact.session_id == session_id
            and not fact.invalidated and fact.proof not in WEAK_PROOFS
            and (max_age is None or now - fact.observed_unix <= max_age))


class BlockMap:
    """Faits connus d'un monde et d'une dimension ; ``take_changes`` rend les cases modifiées depuis le dernier
    appel (pour l'enregistrement)."""

    def __init__(self, facts=None):
        self.facts = {}
        self._changed = set()
        for cell, fact in (facts or {}).items():
            if not isinstance(fact, BlockFact):
                raise Uncertain("Fait de bloc invalide.")
            self.facts[cell_key(cell)] = fact

    def __len__(self):
        return len(self.facts)

    def get(self, cell):
        return self.facts.get(cell_key(cell))

    def take_changes(self):
        changed = {cell: self.facts[cell] for cell in self._changed}
        self._changed = set()
        return changed

    def record(self, cell, state, block, *, proof, source, session_id, at, request_id=None):
        """Intègre un fait ; rend ``new``, ``confirmed`` ou ``replaced``."""
        cell = cell_key(cell)
        new = BlockFact(state, block, proof, source, session_id, at, request_id)
        old = self.facts.get(cell)
        weak = proof in WEAK_PROOFS
        if old is None:
            outcome, fact = "new", new
        elif weak and old.proof not in WEAK_PROOFS:
            # QV2 : une case vue en marchant ne rafraîchit ni ne remplace un fait plus fort qui concorde ; un vide
            # traversé contre un bloc plein l'invalide seulement ; un autre bloc plein le remplace (preuve faible).
            if old.state == state and (state == EMPTY or block in (None, old.block)):
                outcome, fact = "confirmed", replace(old, confirmations=old.confirmations + 1)
            elif state == EMPTY:
                outcome, fact = "invalidated", replace(old, invalidated=True, contradictions=old.contradictions + 1)
            else:
                outcome, fact = "replaced", replace(new, contradictions=old.contradictions + 1)
        elif old.invalidated and not weak:
            # QV1 : une observation neuve remplace un fait invalidé (le fait d'avant ne prouve plus rien).
            outcome, fact = "replaced", replace(new, confirmations=old.confirmations + 1,
                                                contradictions=old.contradictions)
        elif old.state == state and (state == SOLID and block is None and old.block is not None
                                     or proof == "targeted" and old.proof != "targeted"
                                     and (state == EMPTY or block in (None, old.block))):
            # Bloc plein sans identifiant contre identifiant connu, ou simple bloc visé qui confirme un fait plus fort
            # (pose, cassage, inspection) : confirmation comptée, le fait (preuve, identité, date) n'est pas rafraîchi.
            outcome, fact = "confirmed", replace(old, confirmations=old.confirmations + 1)
        elif old.state == state and (state == EMPTY or old.block == block or old.block is None):
            outcome = "confirmed"
            fact = replace(new, confirmations=old.confirmations + 1, contradictions=old.contradictions)
        else:
            outcome, fact = "replaced", replace(new, contradictions=old.contradictions + 1)
        self.facts[cell] = fact
        self._changed.add(cell)
        return outcome

    def invalidate(self, cell):
        """QV1 : une action a pu changer la case : le fait connu ne prouve plus rien (il reste pour planifier) ; rend
        ``True`` si un fait a été invalidé."""
        cell = cell_key(cell)
        old = self.facts.get(cell)
        if old is None or old.invalidated:
            return False
        self.facts[cell] = replace(old, invalidated=True)
        self._changed.add(cell)
        return True

    def summary(self):
        """Comptes, étendue et dates (sans coordonnées individuelles)."""
        counts = {state: 0 for state in STATES}
        proofs = {proof: 0 for proof in PROOFS}
        contradicted = invalidated = 0
        for fact in self.facts.values():
            counts[fact.state] += 1
            proofs[fact.proof] += 1
            contradicted += fact.contradictions > 0
            invalidated += fact.invalidated
        bounds = oldest = newest = None
        if self.facts:
            keys = list(self.facts)
            bounds = [[min(k[a] for k in keys) for a in range(3)], [max(k[a] for k in keys) for a in range(3)]]
            times = [fact.observed_unix for fact in self.facts.values()]
            oldest, newest = min(times), max(times)
        return {"cells": len(self.facts), **counts, "proofs": proofs, "contradicted": contradicted,
                "invalidated": invalidated, "bounds": bounds, "oldest_unix": oldest, "newest_unix": newest}

    def facts_in(self, box):
        """``{case: fait}`` des cases de la boîte ``(min, max)`` (bornes comprises), triées."""
        low, high = box_bounds(box)
        return {cell: self.facts[cell] for cell in sorted(self.facts)
                if all(low[a] <= cell[a] <= high[a] for a in range(3))}


def box_bounds(box):
    """``(min, max)`` validés d'une boîte ``{"min", "max"}`` ou d'un couple ; chaque borne inférieure ≤ supérieure."""
    if isinstance(box, dict):
        if box.keys() != {"min", "max"}:
            raise Uncertain("Une boîte porte exactement min et max.")
        box = (box["min"], box["max"])
    if not isinstance(box, (tuple, list)) or len(box) != 2:
        raise Uncertain("Boîte invalide.")
    low, high = cell_key(box[0]), cell_key(box[1])
    if any(low[a] > high[a] for a in range(3)):
        raise Uncertain("Boîte invalide : min doit être inférieur ou égal à max sur chaque axe.")
    return low, high


def box_volume(box):
    low, high = box_bounds(box)
    return math.prod(high[a] - low[a] + 1 for a in range(3))


def box_cells(low, high):
    return [(x, y, z) for x in range(low[0], high[0] + 1) for y in range(low[1], high[1] + 1)
            for z in range(low[2], high[2] + 1)]


# -- ingestion -----------------------------------------------------------------------------------------------------

def facts_from_result(result, *, session_id=None, request_id=None, at=None):
    """Faits ``(case, état, bloc, preuve, source)`` d'un résultat **confirmé** (B3) : ``place`` (posé), ``break``
    (cassé) et ``inspect`` (revérification). Un résultat non confirmé ou sans ces champs n'apprend rien. Les arguments
    nommés sont acceptés pour la symétrie de l'interface ; l'appelant les passe à ``BlockMap.record``."""
    del session_id, request_id, at
    if not isinstance(result, dict) or result.get("status") != "confirmed":
        return []
    entries = []
    place = result.get("place")
    if isinstance(place, dict) and place.get("status") == "placed":
        item = place.get("item")
        entries.append((cell_key(place.get("target")), SOLID, item if block_id(item) else None, "placed",
                        "place_block"))
    broken = result.get("break")
    if isinstance(broken, dict) and broken.get("status") == "broken":
        entries.append((cell_key(broken.get("position")), EMPTY, None, "broken", "break_block"))
    inspect = result.get("inspect")
    if isinstance(inspect, dict):
        status = inspect.get("status")
        if status in (SOLID, EMPTY):
            found = inspect.get("block") if status == SOLID else None
            entries.append((cell_key(inspect.get("target")), status, found if block_id(found) else None,
                            "inspected", "inspect_block"))
        seen = inspect.get("seen")
        if seen is not None and not (status == SOLID and seen == inspect.get("target")):
            found = inspect.get("seen_block")
            entries.append((cell_key(seen), SOLID, found if block_id(found) else None, "inspected",
                            "inspect_block"))
    return entries


MUTATING_ACTIONS = ("place_block", "break_block")
MAX_TERRAIN_SYNC = 4096


def cells_to_invalidate(action, result, known=None):
    """QV1 : cases dont la preuve tombe après ``action`` (``{"name", "args"}``) et son ``result``. Une pose ou un
    cassage à l'effet **incertain** (``uncertain`` : l'entrée a pu agir) invalident leur cible ; un cassage confirmé
    invalide la case du dessus si on y connaît un bloc à gravité (il a pu tomber). Un refus (aucune entrée) ou un échec
    prouvé (rien n'a changé) n'invalide rien. ``known`` : ``cell -> BlockFact | None``."""
    if not isinstance(action, dict) or action.get("name") not in MUTATING_ACTIONS or not isinstance(result, dict):
        return []
    try:
        target = cell_key((action.get("args") or {}).get("target"))
    except Uncertain:
        return []
    status = result.get("status")
    if status == "uncertain":
        return [target]
    if status == "confirmed" and action["name"] == "break_block" and known is not None:
        from .block_place import is_gravity_block

        above = (target[0], target[1] + 1, target[2])
        fact = known(above)
        if fact is not None and fact.state == SOLID and fact.block and is_gravity_block(fact.block):
            return [above]
    return []


def facts_from_terrain(cells, since=None, *, limit=MAX_TERRAIN_SYNC):
    """QV2 : cases de la carte du terrain (``{(x, y, z): terrain.Cell}``, lue sans la modifier) observées après
    ``since`` (heure murale), en preuve faible : ``[(case, état, bloc, heure)]``, les plus récentes d'abord, au plus
    ``limit``. Une case douteuse (``contradictions``) est ignorée."""
    out = []
    for cell, known in cells.items():
        try:
            at = float(known.observed_at)
            if since is not None and at <= since or known.contradictions or not math.isfinite(at):
                continue
            state = known.state if known.state in STATES else None
            block = known.block if state == SOLID and block_id(known.block) else None
            if state is not None:
                out.append((cell_key(cell), state, block, at))
        except (AttributeError, TypeError, ValueError, Uncertain):
            continue
    out.sort(key=lambda entry: (-entry[3], entry[0]))
    return out[:limit]


def newly_doubtful(cells, seen):
    """QV2 : cases de la carte du terrain devenues douteuses depuis la dernière copie. Une observation douteuse (vide
    traversé contre un bloc connu) incrémente ``contradictions`` **sans** changer ``observed_at`` : le repère de
    ``facts_from_terrain`` ne la voit pas. ``seen`` : ``{case: contradictions déjà vues}``. Rend ``{case: compte}``
    pour les cases dont le compte a augmenté."""
    out = {}
    for cell, known in cells.items():
        count = getattr(known, "contradictions", 0)
        if type(count) is int and count > seen.get(cell, 0):
            try:
                out[cell_key(cell)] = count
            except Uncertain:
                continue
    return out


def facts_from_observation(observation, at=None):
    """Fait du bloc visé d'une observation complète en vue de jeu (``targeted``) : plein, identifiant des stations
    seulement (``target_type``). Accepte une ``Observation`` ou sa forme publiée ; ``[]`` sans bloc visé."""
    del at
    if observation is None:
        return []
    if isinstance(observation, dict):
        reading = observation.get("reading") or {}
        screen, target, kind = reading.get("screen"), reading.get("target"), observation.get("target_type")
    else:
        reading = getattr(observation, "reading", None)
        screen, target = getattr(reading, "screen", None), getattr(reading, "target", None)
        kind = getattr(observation, "target_type", None)
    if screen != "jeu" or target is None:
        return []
    try:
        cell = cell_key(list(target))
    except (Uncertain, TypeError):
        return []
    return [(cell, SOLID, STATION_BLOCKS.get(kind), "targeted", "observation")]


# -- critères (B6) ---------------------------------------------------------------------------------------------------

def _max_age(criterion):
    if "max_age_seconds" not in criterion:
        return DEFAULT_MAX_AGE
    value = criterion["max_age_seconds"]
    if type(value) not in (int, float) or isinstance(value, bool) or not 1 <= value <= MAX_MAX_AGE:
        raise Uncertain(f"max_age_seconds doit être compris entre 1 et {MAX_MAX_AGE} : {criterion['id']}.")
    return value


def _expected_block(value):
    """``("empty", None)`` pour ``air``, ``("solid", id)`` sinon."""
    if value == AIR:
        return EMPTY, None
    if not block_id(value):
        raise Uncertain("Identifiant de bloc invalide.")
    return SOLID, value


def _shell(low, high):
    """Cases voisines par une face de la boîte intérieure (murs, sol, toit), sans coins ni arêtes."""
    shell = set()
    interior = box_cells(low, high)
    inside = set(interior)
    for x, y, z in interior:
        for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
            neighbour = (x + dx, y + dy, z + dz)
            if neighbour not in inside:
                shell.add(neighbour)
    return sorted(shell), interior


def criterion_cells(criterion):
    """Liste ordonnée ``[(case, attendu)]`` où ``attendu`` vaut ``(état, identifiant ou None)`` ; ``None`` pour une
    ouverture (tout état admis, non comptée). Valide le critère (``Uncertain`` sinon)."""
    kind = criterion.get("kind")
    ident = criterion.get("id")
    common = {"id", "kind", "max_age_seconds"}
    if kind == "block_at":
        if not {"at", "block"} <= criterion.keys() <= common | {"at", "block"}:
            raise Uncertain(f"Critère block_at : at et block attendus : {ident}.")
        return [(cell_key(criterion["at"]), _expected_block(criterion["block"]))]
    if kind == "volume":
        if not {"min", "max", "fill"} <= criterion.keys() <= common | {"min", "max", "fill", "block"}:
            raise Uncertain(f"Critère volume : min, max et fill attendus : {ident}.")
        fill, block = criterion["fill"], criterion.get("block")
        if fill == "empty" and block is None:
            expected = (EMPTY, None)
        elif fill == "solid" and (block is None or block_id(block)):
            expected = (SOLID, block)
        else:
            raise Uncertain(f"Critère volume : fill « solid » (block facultatif) ou « empty » (sans block) : {ident}.")
        low, high = box_bounds((criterion["min"], criterion["max"]))
        if box_volume((low, high)) > MAX_CRITERION_CELLS:
            raise Uncertain(f"Critère volume : au plus {MAX_CRITERION_CELLS} cases : {ident}.")
        return [(cell, expected) for cell in box_cells(low, high)]
    if kind == "enclosure":
        allowed = common | {"min", "max", "openings", "interior"}
        if not {"min", "max"} <= criterion.keys() <= allowed:
            raise Uncertain(f"Critère enclosure : min et max attendus : {ident}.")
        low, high = box_bounds((criterion["min"], criterion["max"]))
        dims = [high[a] - low[a] + 1 for a in range(3)]
        volume = math.prod(dims)
        shell_size = 2 * (dims[0] * dims[1] + dims[1] * dims[2] + dims[0] * dims[2])
        if volume + shell_size > MAX_CRITERION_CELLS:
            raise Uncertain(f"Critère enclosure : au plus {MAX_CRITERION_CELLS} cases : {ident}.")
        interior_rule = criterion.get("interior", "any")
        if interior_rule not in ("any", "empty"):
            raise Uncertain(f"Critère enclosure : interior « any » ou « empty » : {ident}.")
        openings = criterion.get("openings", [])
        if not isinstance(openings, list) or len(openings) > MAX_OPENINGS:
            raise Uncertain(f"Critère enclosure : au plus {MAX_OPENINGS} ouvertures : {ident}.")
        shell, interior = _shell(low, high)
        holes = {cell_key(opening) for opening in openings}
        if len(holes) != len(openings) or not holes <= set(shell):
            raise Uncertain(f"Critère enclosure : ouvertures distinctes et sur la coque : {ident}.")
        cells = [(cell, None if cell in holes else (SOLID, None)) for cell in shell]
        if interior_rule == "empty":
            cells += [(cell, (EMPTY, None)) for cell in interior]
        return cells
    if kind == "structure":
        if not {"origin", "blocks"} <= criterion.keys() <= common | {"origin", "blocks"}:
            raise Uncertain(f"Critère structure : origin et blocks attendus : {ident}.")
        origin = cell_key(criterion["origin"])
        blocks = criterion["blocks"]
        if not isinstance(blocks, list) or not 1 <= len(blocks) <= MAX_STRUCTURE_BLOCKS:
            raise Uncertain(f"Critère structure : 1 à {MAX_STRUCTURE_BLOCKS} blocs : {ident}.")
        cells, seen = [], set()
        for entry in blocks:
            if not isinstance(entry, dict) or entry.keys() != {"at", "block"}:
                raise Uncertain(f"Critère structure : chaque bloc porte at et block : {ident}.")
            offset = cell_key(entry["at"])
            if any(abs(d) > MAX_STRUCTURE_OFFSET for d in offset) or offset in seen:
                raise Uncertain(f"Critère structure : décalages distincts, au plus {MAX_STRUCTURE_OFFSET} : {ident}.")
            seen.add(offset)
            cells.append((cell_key([origin[a] + offset[a] for a in range(3)]), _expected_block(entry["block"])))
        return cells
    raise Uncertain(f"Genre de critère de construction inconnu : {ident}.")


def validate_block_criterion(criterion):
    """Valide un critère de construction (``Uncertain`` sinon) ; rend le critère inchangé."""
    if not isinstance(criterion, dict):
        raise Uncertain("Critère invalide.")
    criterion_cells(criterion)
    _max_age(criterion)
    return criterion


def recheck_candidates(cells, *, near=None, limit=MAX_RECHECK):
    """Positions à proposer à ``blocks_inspect`` (au plus ``limit``) : les plus proches de ``near`` (position lue,
    flottants) d'abord s'il est donné, sinon dans l'ordre reçu."""
    cells = [cell_key(cell) for cell in cells]
    if near is not None:
        try:
            point = [float(v) for v in near]
        except (TypeError, ValueError):
            point = None
        if point is not None and len(point) == 3 and all(math.isfinite(v) for v in point):
            cells = sorted(cells, key=lambda c: sum((c[a] + 0.5 - point[a]) ** 2 for a in range(3)))
    return [list(cell) for cell in cells[:max(0, limit)]]


def evaluate_block_criterion(criterion, block_map, *, session_id, now, near=None):
    """``{"id", "status", "evidence"}`` (et ``reason`` si ``unavailable``) d'un critère de construction sur la carte.

    ``confirmed`` : toutes les cases prouvées conformes ; ``unmet`` : au moins une **prouvée** contraire ; sinon
    ``unavailable``. Un fait plein d'identifiant inconnu satisfait « plein » mais ne prouve ni ne contredit un
    identifiant précis."""
    cells = criterion_cells(criterion)
    max_age = _max_age(criterion)
    proven, contrary, unproven, remembered, weak, invalid = 0, [], [], 0, 0, 0
    for cell, expected in cells:
        if expected is None:
            continue
        fact = block_map.get(cell) if block_map is not None else None
        if not is_proven(fact, session_id=session_id, now=now, max_age=max_age):
            unproven.append(cell)
            remembered += fact is not None
            weak += fact is not None and fact.proof in WEAK_PROOFS
            invalid += fact is not None and fact.invalidated
            continue
        state, block = expected
        if fact.state != state:
            contrary.append(cell)
        elif state == EMPTY or block is None or fact.block == block:
            proven += 1
        elif fact.block is None:
            unproven.append(cell)
        else:
            contrary.append(cell)
    counted = sum(expected is not None for _, expected in cells)
    evidence = {"evidence": "block_map", "cells": counted, "proven": proven,
                "contrary": [list(c) for c in contrary[:MAX_CONTRARY]], "contrary_count": len(contrary),
                "unproven": [list(c) for c in unproven[:MAX_UNPROVEN]], "unproven_count": len(unproven),
                "remembered": remembered, "weak": weak, "invalidated": invalid,
                "recheck": recheck_candidates(unproven, near=near),
                "max_age_seconds": max_age, "session_id": session_id}
    row = {"id": criterion["id"], "evidence": evidence}
    if contrary:
        row["status"] = "unmet"
    elif unproven:
        row["status"] = "unavailable"
        row["reason"] = (f"{len(unproven)} case(s) non prouvée(s) dans cette session (inconnues ou seulement "
                         "remémorées, invalidées ou vues seulement en marchant) : les revérifier par blocks_inspect.")
    else:
        row["status"] = "confirmed"
    return row
