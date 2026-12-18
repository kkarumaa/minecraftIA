"""Verifiable mission criteria shared by management clients."""

import math
from time import monotonic

from .block_map import CRITERIA_KINDS as BLOCK_CRITERIA_KINDS
from .block_map import evaluate_block_criterion, validate_block_criterion
from .engine import BLOCK, ITEM, RULES, counts, parameters
from .state import Uncertain, vector

# Ajout additif v1, 2026-12-15 : âge maximal (secondes) d'une lecture différée (coffre refermé, inventaire du joueur)
# pour être affirmée comme preuve. Au-delà, le critère reste ``unavailable`` et ``last_known`` rend le contenu
# remémoré sans l'affirmer. Le contenu est gardé quelle que soit son ancienneté ; seule son affirmation est bornée.
DEFERRED_PROOF_MAX_AGE = 300


class DeferredUnavailable(Uncertain):
    """Preuve différée inutilisable ; ``last_known`` (facultatif) porte le dernier contenu connu, non affirmé."""

    def __init__(self, message, last_known=None):
        super().__init__(message)
        self.last_known = last_known


def last_known(reading, *, possibly_modified):
    """Contenu remémoré d'une lecture différée, pour planifier sans l'affirmer (ajout additif v1, 2026-12-15)."""
    try:
        content = counts(reading["slots"])
    except Uncertain:
        content = None
    return {"counts": content, "request_id": reading["request_id"], "session_id": reading["session_id"],
            "tick": reading["tick"], "read_at": reading["read_at"], "age_seconds": reading["age_seconds"],
            "possibly_modified": possibly_modified}


def action_spec(action):
    if not isinstance(action, dict) or set(action) != {"name", "args"}:
        raise Uncertain("Attendu : un nom de capacité et ses arguments.")
    name = action["name"]
    if not isinstance(name, str) or name not in RULES:
        raise Uncertain("Capacité inconnue.")
    return {"name": name, "args": parameters(name, action["args"])}


def identifier(value):
    return (isinstance(value, str) and 1 <= len(value) <= 128 and value == value.strip()
            and all(ord(char) >= 32 and ord(char) != 127 for char in value))


def block(value):
    return isinstance(value, list) and len(value) == 3 and all(type(axis) is int for axis in vector(value, 3))


STATE_FIELDS = {
    "screen": lambda value: value in ("jeu", "coffre", "lit", "autre"),
    "phase": lambda value: value in ("jour", "nuit"),
    "target": block,
    "open_chest": lambda value: value is None or block(value),
}


def schema_object(properties):
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


IDENTIFIER = {"type": "string", "minLength": 1, "maxLength": 128}
ACTION_SCHEMA = schema_object({"name": IDENTIFIER, "args": {"type": "object"}})
CRITERIA_SCHEMA = {"type": "array", "minItems": 1, "maxItems": 64, "items": {"oneOf": [
    schema_object({"id": IDENTIFIER, "kind": {"const": "action_effect"},
                   "request_id": IDENTIFIER, "action": ACTION_SCHEMA}),
    schema_object({"id": IDENTIFIER, "kind": {"const": "state"}, "field": {"enum": list(STATE_FIELDS)},
                   "equals": {"anyOf": [{"type": "string"}, BLOCK, {"type": "null"}]}}),
    schema_object({"id": IDENTIFIER, "kind": {"const": "position"},
                   "center": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}},
                   "radius": {"type": "number", "minimum": 0, "maximum": 20}}),
    schema_object({"id": IDENTIFIER, "kind": {"const": "inventory"}, "owner": {"enum": ["chest", "player"]},
                   "chest": {"anyOf": [BLOCK, {"type": "null"}]},
                   "item": {"type": "string", "pattern": f"^{ITEM.pattern}$"},
                   "min": {"type": "integer", "minimum": 0},
                   "max": {"type": ["integer", "null"], "minimum": 0}}),
]}}


def optional_schema(properties, optional):
    """``schema_object`` dont les clés de ``optional`` sont facultatives."""
    schema = schema_object(properties)
    schema["required"] = [key for key in properties if key not in optional]
    return schema


# Ajouts additifs v1 (E12, docs/monde-construire.md B6) : critères de construction jugés sur la carte des blocs
# prouvés. ``block`` : identifiant ``espace:nom`` ou ``air`` (case prouvée vide).
BLOCK_ID = {"type": "string", "pattern": f"^{ITEM.pattern}$"}
BLOCK_OR_AIR = {"anyOf": [BLOCK_ID, {"const": "air"}]}
MAX_AGE_SECONDS = {"type": "number", "minimum": 1, "maximum": 3600}
CRITERIA_SCHEMA["items"]["oneOf"] += [
    optional_schema({"id": IDENTIFIER, "kind": {"const": "block_at"}, "at": BLOCK, "block": BLOCK_OR_AIR,
                     "max_age_seconds": MAX_AGE_SECONDS}, ("max_age_seconds",)),
    optional_schema({"id": IDENTIFIER, "kind": {"const": "volume"}, "min": BLOCK, "max": BLOCK,
                     "fill": {"enum": ["solid", "empty"]}, "block": {"anyOf": [BLOCK_ID, {"type": "null"}]},
                     "max_age_seconds": MAX_AGE_SECONDS}, ("block", "max_age_seconds")),
    optional_schema({"id": IDENTIFIER, "kind": {"const": "enclosure"}, "min": BLOCK, "max": BLOCK,
                     "openings": {"type": "array", "items": BLOCK, "maxItems": 8},
                     "interior": {"enum": ["any", "empty"]}, "max_age_seconds": MAX_AGE_SECONDS},
                    ("openings", "interior", "max_age_seconds")),
    optional_schema({"id": IDENTIFIER, "kind": {"const": "structure"}, "origin": BLOCK,
                     "blocks": {"type": "array", "minItems": 1, "maxItems": 512, "items": schema_object({
                         "at": BLOCK, "block": BLOCK_OR_AIR})},
                     "max_age_seconds": MAX_AGE_SECONDS}, ("max_age_seconds",)),
]


def validate_criteria(criteria):
    if not isinstance(criteria, list) or not 1 <= len(criteria) <= 64:
        raise Uncertain("La mission doit avoir entre 1 et 64 critères.")
    seen = set()
    common = {"id", "kind"}
    for criterion in criteria:
        if not isinstance(criterion, dict) or not identifier(criterion.get("id")):
            raise Uncertain("Chaque critère doit porter un identifiant.")
        if criterion["id"] in seen:
            raise Uncertain("Les identifiants de critères doivent être distincts.")
        seen.add(criterion["id"])
        kind = criterion.get("kind")
        if kind in BLOCK_CRITERIA_KINDS:
            validate_block_criterion(criterion)
            continue
        if kind == "action_effect" and criterion.keys() == common | {"request_id", "action"}:
            if identifier(criterion["request_id"]):
                action_spec(criterion["action"])
                continue
        elif kind == "state" and criterion.keys() == common | {"field", "equals"}:
            field = criterion["field"]
            if isinstance(field, str) and field in STATE_FIELDS and STATE_FIELDS[field](criterion["equals"]):
                continue
        elif kind == "position" and criterion.keys() == common | {"center", "radius"}:
            vector(criterion["center"], 3)
            radius = criterion["radius"]
            if type(radius) in (int, float) and 0 <= radius <= 20:
                continue
        elif kind == "inventory" and criterion.keys() == common | {"owner", "chest", "item", "min", "max"}:
            owner, chest, item = (criterion[key] for key in ("owner", "chest", "item"))
            minimum, maximum = criterion["min"], criterion["max"]
            if ((owner == "player" and chest is None or owner == "chest" and block(chest))
                    and isinstance(item, str) and ITEM.fullmatch(item) and type(minimum) is int
                    and minimum >= 0 and (maximum is None or type(maximum) is int and maximum >= minimum)):
                continue
        raise Uncertain(f"Critère invalide ou non pris en charge : {criterion['id']}.")
    return criteria


def evaluate(criterion, observation, journal, observation_error, chest_reading=None, player_reading=None, *,
             block_map=None, session_id=None, now=None):
    """Critères de construction (``block_at``, ``volume``, ``enclosure``, ``structure``, ajout additif v1, E12) :
    jugés sur ``block_map`` (carte des blocs prouvés) pour la session ``session_id`` à l'heure murale ``now`` ;
    sans carte, ``unavailable``.
``chest_reading`` (facultatif) : ``chest -> lecture`` ou ``Uncertain`` ; preuve différée d'un coffre refermé.
    ``player_reading`` (facultatif) : ``() -> lecture`` ou ``Uncertain`` ; preuve différée de l'inventaire du joueur
    quand il est illisible en vue de jeu. Une lecture plus vieille que ``DEFERRED_PROOF_MAX_AGE`` n'est jamais
    affirmée : le critère reste ``unavailable`` et porte ``last_known``."""
    kind = criterion["kind"]
    if kind in BLOCK_CRITERIA_KINDS:
        if block_map is None or now is None:
            return {"id": criterion["id"], "status": "unavailable",
                    "reason": "Carte des blocs indisponible pour ce critère."}
        near = observation.reading.position if observation is not None else None
        return evaluate_block_criterion(criterion, block_map, session_id=session_id, now=now, near=near)
    try:
        if kind == "action_effect":
            record = journal.get(criterion["request_id"])
            if record is None or record["result"] is None or record["status"] == "uncertain":
                raise Uncertain("L’effet de la requête n’a pas été confirmé.")
            result = record["result"]
            confirmed = result["status"] == "confirmed" and result["action"] == criterion["action"]
            # ``evidence`` (ajout additif v1, 2026-12-15) : même clé discriminante que les autres critères.
            evidence = {"evidence": "action_effect", "request_id": record["request_id"],
                        "result_status": result["status"], "action": result["action"]}
        else:
            deferred = None
            if observation is None:
                raise Uncertain(observation_error)
            if kind == "state":
                field = criterion["field"]
                actual = observation.open_chest if field == "open_chest" else getattr(observation.reading, field)
                if isinstance(actual, tuple):
                    actual = list(actual)
                if (field == "target" and actual is None
                        or field == "open_chest" and actual is None and observation.reading.screen not in {"jeu", "lit"}
                        or field == "phase" and actual not in {"jour", "nuit"}):
                    raise Uncertain("Ce champ n’est pas établi par l’observation.")
                confirmed = actual == criterion["equals"]
                evidence = {"value": actual}
            elif kind == "position":
                position = observation.reading.position
                distance = math.dist(position, criterion["center"])
                confirmed = distance <= criterion["radius"]
                evidence = {"position": position, "distance": distance}
            else:
                if criterion["owner"] == "chest":
                    if observation.open_chest == tuple(criterion["chest"]):
                        slots = observation.chest_slots
                    elif chest_reading is None:
                        raise Uncertain("Le coffre demandé doit être effectivement ouvert et identifié.")
                    else:
                        try:
                            deferred = chest_reading(criterion["chest"])
                        except Uncertain as exc:
                            raise DeferredUnavailable(
                                "Le coffre demandé n’est pas ouvert et aucune lecture antérieure ne peut servir de "
                                f"preuve : {exc}", getattr(exc, "last_known", None)) from exc
                        slots = deferred["slots"]
                elif observation.player_slots is None and observation.reading.screen == "jeu" \
                        and player_reading is not None:
                    try:
                        deferred = player_reading()
                    except DeferredUnavailable as exc:
                        raise DeferredUnavailable(
                            "L’inventaire du joueur est illisible et aucune lecture antérieure ne peut servir de "
                            f"preuve : {exc}", exc.last_known) from exc
                    except Uncertain as exc:
                        raise Uncertain("L’inventaire du joueur est illisible et aucune lecture antérieure ne peut "
                                        f"servir de preuve : {exc}") from exc
                    slots = deferred["slots"]
                else:
                    slots = observation.player_slots
                if deferred is not None and deferred["age_seconds"] > DEFERRED_PROOF_MAX_AGE:
                    what = "le coffre" if criterion["owner"] == "chest" else "un menu qui montre l’inventaire"
                    raise DeferredUnavailable(
                        f"Lecture de {round(deferred['age_seconds'])} s, au-delà de {DEFERRED_PROOF_MAX_AGE} s : "
                        f"rouvrir {what} pour vérifier.", last_known(deferred, possibly_modified=False))
                actual = counts(slots).get(criterion["item"], 0)
                maximum = criterion["max"]
                confirmed = actual >= criterion["min"] and (maximum is None or actual <= maximum)
                evidence = {"count": actual}
                if deferred is not None:  # lecture de la session, pas de l'observation courante
                    evidence.update({"evidence": deferred.get("evidence", "last_container_reading"),
                                     "max_age_seconds": DEFERRED_PROOF_MAX_AGE,
                                     "request_id": deferred["request_id"],
                                     "session_id": deferred["session_id"], "tick": deferred["tick"],
                                     "read_at": deferred["read_at"], "age_seconds": deferred["age_seconds"]})
            if deferred is None:
                # Critère jugé sur l'observation courante (ajout additif v1, 2026-12-15) : même place et même forme
                # que l'évidence des preuves différées (``evidence``, ``session_id``, ``tick``, ``age_seconds``).
                evidence.update({"evidence": "current_reading", "session_id": observation.session_id,
                                 "tick": observation.tick,
                                 "age_seconds": round(max(0.0, monotonic() - observation.captured_at), 3)})
    except Uncertain as exc:
        row = {"id": criterion["id"], "status": "unavailable", "reason": str(exc)}
        if getattr(exc, "last_known", None) is not None:
            row["last_known"] = exc.last_known
        return row
    return {"id": criterion["id"], "status": "confirmed" if confirmed else "unmet", "evidence": evidence}
