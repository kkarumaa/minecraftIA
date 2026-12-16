"""Versioned JSON Lines operations for a persistent engine session."""

import json

from .engine import VERSION, same_evidence
from .manager import MANAGED_OPERATIONS, OPTIONAL_ARGUMENTS
from .serving import request_lines
from .state import Uncertain

OPERATIONS = {
    "capabilities": (),
    "state": (),
    "propose": ("name", "args", "observation"),
    "reconcile": (),
    "mission": ("mission",),
    "decide": ("objective",),
    "step": ("objective",),
    **MANAGED_OPERATIONS,
}


def dispatch(engine, request, agent=None, managed=None):
    if not isinstance(request, dict) or type(request.get("version")) is not int or request["version"] != VERSION:
        raise Uncertain("Version du protocole attendue : 1.")
    operation = request.get("op")
    if not isinstance(operation, str) or operation not in OPERATIONS:
        raise Uncertain("Opération inconnue.")
    required = {"version", "op", *OPERATIONS[operation]}
    if not required <= request.keys() <= required | {"id", *OPTIONAL_ARGUMENTS.get(operation, ())}:
        raise Uncertain("Champs obligatoires ou clés inattendues.")

    if managed is not None:  # sous-mission en cours : refus sans effet (``sub_mission_active``)
        getattr(managed, "guard_operation", lambda _: None)(operation)
    if operation in MANAGED_OPERATIONS:
        if managed is None:
            raise Uncertain("Cette opération exige une mémoire et un monde configurés.")
        names = [*OPERATIONS[operation], *(n for n in OPTIONAL_ARGUMENTS.get(operation, ()) if n in request)]
        return managed.dispatch(operation, {name: request[name] for name in names})
    if managed is not None:
        if operation == "state":
            return managed.state()
        if operation in {"propose", "step", "mission", "reconcile"}:
            raise Uncertain("Utiliser les opérations de session avec un identifiant de requête durable.")
    if operation == "capabilities":
        return {"capabilities": engine.capabilities()}
    if operation == "state":
        return engine.state()
    if operation == "reconcile":
        return engine.reconcile()
    if operation == "mission":
        from .simulation import run_mission

        return run_mission(engine, request["mission"])
    if operation in {"decide", "step"}:
        if agent is None:
            raise Uncertain("Aucun agent local configuré.")
        state = managed.state() if managed is not None else engine.state()
        if state["suspended"]:
            return {"status": "refused", "reason": "Réconcilier d’abord l’effet incertain."}
        observation = engine.latest
        decision = agent.decide(request["objective"], state, engine.capabilities())
        if decision["kind"] == "action":
            live = engine.observe()
            if not same_evidence(observation, live):
                return {"status": "refused", "reason": "L’état a changé pendant l’inférence."}
            observation = live
            decision = {**decision, "observation": {"session_id": observation.session_id, "tick": observation.tick}}
            if operation == "step":
                decision["result"] = engine.propose(decision["name"], decision["args"], observation)
        return decision

    reference = request["observation"]
    latest = engine.latest
    valid = (isinstance(reference, dict) and reference.keys() == {"session_id", "tick"}
             and type(reference["tick"]) is int and latest is not None
             and reference["session_id"] == latest.session_id and reference["tick"] == latest.tick)
    return engine.propose(request["name"], request["args"], latest if valid else None)


def reject_constant(value):
    raise Uncertain(f"Constante JSON non valide : {value}.")


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Uncertain(f"Clé JSON dupliquée : {key}.")
        result[key] = value
    return result


def error_body(exc):
    """Corps d'erreur du protocole : ``message`` et, si l'erreur porte un motif stable (``focus_lost``…), ``code``
    (ajout additif v1, 2026-12-15 ; absent sinon, comme avant)."""
    body = {"message": str(exc)}
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        body["code"] = code
    details = getattr(exc, "details", None)
    if isinstance(details, dict):  # ajout additif v1 (E8.5 lot 2) : ``sub_mission_active`` et son délai restant
        body.update({key: value for key, value in details.items() if key not in body})
    return body


def serve(engine, source, destination, agent=None, managed=None):
    """Boucle à un seul fil : une requête servie, puis (avec une sous-mission en cours) un pas borné du but
    (``serving.request_lines``). Sans sous-mission, comportement et réponses inchangés."""
    try:
        for line in request_lines(source, managed):
            response = {"version": VERSION}
            try:
                request = json.loads(line, parse_constant=reject_constant, object_pairs_hook=unique_object)
                if isinstance(request, dict) and "id" in request:
                    if type(request["id"]) not in {str, int} and request["id"] is not None:
                        raise Uncertain("L’identifiant doit être une chaîne, un entier ou null.")
                    response["id"] = request["id"]
                response["result"] = dispatch(engine, request, agent, managed)
            except (ValueError, RuntimeError, OSError, RecursionError) as exc:
                response["error"] = error_body(exc)
            print(json.dumps(response, ensure_ascii=True, allow_nan=False), file=destination, flush=True)
    finally:
        getattr(managed, "end_service", lambda: None)()
