"""MCP stdio adapter for clients using the 2025-11-25 handshake."""

import json

from .engine import BLOCK, ITEM, VERSION, integer
from .manager import OPTIONAL_ARGUMENTS
from .objectives import ACTION_SCHEMA, CRITERIA_SCHEMA
from .objectives import schema_object as object_schema
from .protocol import dispatch, error_body, reject_constant, unique_object
from .serving import request_lines

MCP_VERSION = "2025-11-25"


REFERENCE = object_schema({"session_id": {"type": "string"}, "tick": {"type": "integer", "minimum": 0}})
MISSION = object_schema({"source": BLOCK, "destination": BLOCK, "item": {"type": "string",
                        "pattern": f"^{ITEM.pattern}$"}, "quantity": integer(1, 2304)})
TRANSFER_PLAN = {"anyOf": [MISSION, object_schema({
    "transfers": {"type": "array", "items": MISSION, "minItems": 1, "maxItems": 64},
})]}
OBJECTIVE = {"anyOf": [{"type": "object"}, {"type": "string", "minLength": 1}]}
TEXT = {"type": "string", "minLength": 1}
# Ajout additif v1, 2026-12-17 : préférence de nuit de la mission (réponse du joueur gardée par la mission).
NIGHT = {"enum": ["ask", "sleep", "continue"]}
ACTION = ACTION_SCHEMA
CHOICE = {"anyOf": [ACTION, object_schema({
    "any_of": {"type": "array", "items": ACTION, "minItems": 1, "maxItems": 8},
})]}
# Ajout additif du protocole v1 : ``steps`` délègue une sous-mission de une à huit étapes enchaînées dans un appel.
CRITERIA = {"anyOf": [*CHOICE["anyOf"], object_schema({
    "steps": {"type": "array", "items": CHOICE, "minItems": 1, "maxItems": 8},
})]}
# Ajout additif v1 (E8.5 lot 2) : ``goal`` délègue un but à l'agent local, sous-mission asynchrone (réponse immédiate
# ``in_progress`` avec le délai annoncé). Formes de ``goals.parse_goal`` : ``craft``, ``smelt`` (et ``resume``) ;
# ajout additif (lot B du déplacement) : ``find`` (``resource``, ``radius``, ``seconds``).
# Ajouts additifs v1 (chantier « Casser, outils et récolte », 2026-12-18) : ``collect_drops`` (``at``, ``item``,
# ``quantity``, ``final``, docs/monde-ramasser.md) et ``harvest`` (``at``, ``block``, ``shape``, ``max_blocks``,
# ``collect``, ``tool``, docs/monde-recolter.md), déjà acceptés par ``goals.parse_goal`` : la manageuse MCP peut les
# déléguer comme le serveur JSON. Les contrôles fins restent ceux de ``parse_goal`` (refus motivé, sans entrée).
# Ajout additif v1, 2026-12-18 (chantier « Poser des blocs ») : ``place_blocks`` (plan de poses ordonnées,
# docs/monde-poser.md) et sa clé ``placements`` (1 à 64 poses ``{target, item}``) ; ``resume`` sert aussi à reprendre
# un plan de poses.
PLACEMENT = object_schema({"target": BLOCK, "item": {"type": "string",
                                                     "pattern": f"^{ITEM.pattern}$|^[a-z0-9_./-]+$"}})
GOAL = {"type": "object", "properties": {
    # ``move_to`` (ajout additif v1, docs/eau-et-bateaux.md) : ``at`` (case des pieds) et ``seconds`` facultatif.
<<<<<<< 414384b417fdc049bc2621c6d96f4eaf6603f392
    # ``fish`` (ajout additif v1, C3) : ``quantity``, ``item`` et ``seconds`` facultatifs.
    "kind": {"enum": ["craft", "smelt", "find", "collect_drops", "harvest", "place_blocks", "move_to", "fish"]},
=======
    "kind": {"enum": ["craft", "smelt", "find", "collect_drops", "harvest", "place_blocks", "move_to",
                      "bucket"]},
    # ``bucket`` (ajout additif v1, docs/eau-et-bateaux.md, C1) : ``at`` (case exacte de la source à prendre ou à
    # verser), ``action``, ``fluid``, et ``pour_lava`` exigé pour verser de la lave.
    "action": {"enum": ["fill", "empty"]}, "fluid": {"enum": ["water", "lava"]},
    "pour_lava": {"type": "boolean", "description": "bucket : demande explicite de verser de la lave."},
>>>>>>> a3f832dc105ff8d0cefea1f0e382daef462ed6f0
    "item": {"type": "string", "pattern": f"^{ITEM.pattern}$|^[a-z0-9_./-]+$"},
    "quantity": integer(1, 2304), "source": BLOCK, "table": BLOCK, "furnace": BLOCK,
    "destination": {"anyOf": [BLOCK, {"const": "player"}]}, "resume": {"type": "string", "minLength": 1,
                                                                        "maxLength": 118},
    "resource": {"type": "string", "minLength": 1, "maxLength": 128}, "radius": integer(1, 1000),
    "seconds": integer(60, 600),
    "at": BLOCK, "final": {"type": "boolean"}, "block": {"type": "string", "pattern": f"^{ITEM.pattern}$"},
    "shape": {"enum": ["column", "connected", "tree"]}, "max_blocks": integer(1, 160), "collect": {"type": "boolean"},
    "tool": {"type": "boolean"},
    "placements": {"type": "array", "items": PLACEMENT, "minItems": 1, "maxItems": 64}},
    "required": ["kind"], "additionalProperties": False}
CRITERIA["anyOf"].append(object_schema({"goal": GOAL}))
# Ajout additif v1, 2026-12-15 : ``summary`` facultatif de ``context``, ``mission_status`` et ``request_status``
# (observations condensées, profil et exécution réduits).
SUMMARY = {"type": "boolean"}
REQUEST = {"request_id": TEXT}
TRACKED = {"mission_id": TEXT, **REQUEST}
BOX = object_schema({"min": BLOCK, "max": BLOCK})


def tools_for(engine, agent, managed=None):
    tools = {"state": ("Lire l’observation récente et l’état de suspension.", {})}
    capabilities = engine.capabilities()
    if managed is not None:
        tools.update({
            "context": ("Lire les permissions, le catalogue et le profil local. Lit l’écran (sans aucune entrée) si "
                        "le moteur n’a pas de lecture récente ; un échec de lecture est décrit dans observation_error. "
                        "offered (context.observation.execution) reflète la dernière lecture de l’écran et vaut "
                        "faux tant qu’aucune lecture n’existe. summary: true réduit local_profile (sans les mesures "
                        "détaillées) et observation.execution.", {"summary": SUMMARY}),
            "memory": ("Consulter les faits persistants du monde.", {
                "dimension": TEXT, "filters": {"type": "object"},
            }),
            "mission_create": ("Enregistrer une demande et, si défini, un objectif de transfert précis. night "
                               "(facultatif) : préférence de nuit du joueur pour les buts de la mission : ask (le "
                               "consulter, en solo comme sur serveur), sleep ou continue ; absent : serveur, le but "
                               "s'arrête (night_player_decision) ; solo, le moteur tranche.", {
                "mission_id": TEXT, "objective": TEXT,
                "transfer": {"anyOf": [*TRANSFER_PLAN["anyOf"], {"type": "null"}]}, "night": NIGHT,
            }),
            "mission_plan": ("Fixer le transfert d’une mission dont l’objectif était encore à préciser et/ou sa "
                             "préférence de nuit (night : ask, sleep ou continue ; au moins l'un des deux). Après un "
                             "but arrêté par night_player_decision : demander au joueur, poser night ici, puis "
                             "relancer le but (la question n'est pas reposée).", {
                "mission_id": TEXT, "transfer": TRANSFER_PLAN, "night": NIGHT,
            }),
            "mission_define": ("Enregistrer une révision de critères vérifiables.", {
                "mission_id": TEXT, "revision": {"type": "integer", "minimum": 1},
                "criteria": CRITERIA_SCHEMA,
            }),
            "mission_verify": ("Contrôler la révision actuelle contre les effets et observations du moteur.", {
                "mission_id": TEXT, "revision": {"type": "integer", "minimum": 1},
            }),
            "mission_status": ("Lire l’objectif, les preuves et les résultats enregistrés (confirmed_transfers : "
                               "transferts confirmés). summary: true remplace chaque observation par un condensé "
                               "(écran, coffre ouvert, comptes) et allège les requêtes.",
                               {"mission_id": TEXT, "summary": SUMMARY}),
            "mission_advance": ("Avancer d’au plus une action vers l’objectif enregistré.", TRACKED),
            "mission_execute": ("Associer une action validée au journal de la mission.", {
                **TRACKED, "action": ACTION, "observation": REFERENCE,
            }),
            "delegate": ("Déléguer au modèle local une action bornée, ou une sous-mission de une à huit étapes "
                         "(criteria.steps) enchaînées sans retour à la manageuse, avec leurs critères. offered dépend "
                         "de la dernière lecture de l’écran : delegate revérifie préconditions, fraîcheur et capacités "
                         "avant toute entrée. criteria.goal (craft, smelt, resume, find, place_blocks : poses "
                         "ordonnées placements [{target, item}], arrêt à la première pose non prouvée) lance une "
                         "sous-mission asynchrone : réponse immédiate in_progress avec deadline_seconds et "
                         "next_poll_seconds ; jusqu'à l'échéance ou au retour de l'agent, state, context, "
                         "mission_verify, execute, mission_execute, mission_advance, request_reconcile et un "
                         "nouveau delegate sont refusés (code sub_mission_active, délai restant) ; suivre par "
                         "request_status, annuler par request_cancel.", {
                **TRACKED, "objective": TEXT, "criteria": CRITERIA,
            }),
            "execute": ("Exécuter une action validée avec une référence d’observation.", {
                **REQUEST, "action": ACTION, "observation": REFERENCE,
            }),
            "request_status": ("Lire le résultat d’une requête durable. summary: true remplace chaque "
                               "observation par un condensé (écran, coffre ouvert, comptes). Pour une sous-mission "
                               "asynchrone : phase, avancement, délai restant et, à la fin, le compte rendu (report) ; "
                               "aucune observation du jeu.",
                               {**REQUEST, "summary": SUMMARY}),
            "request_cancel": ("Annuler la sous-mission asynchrone en cours à la frontière de pas : le menu qu'elle "
                               "avait ouvert est fermé par une seule fermeture validée (aucune entrée pendant un arrêt "
                               "d'urgence), compte rendu partiel rendu (pas faits, produits, cuisson reprenable par un "
                               "but smelt avec resume). Sans effet sur une sous-mission déjà terminée.",
                               REQUEST),
            "recipe": ("Recettes connues du livre de la session pour un objet (fabrication, cuisson) et "
                       "nomenclature descendue pour la quantité (1 par défaut), sans observation ni entrée. Refus "
                       "sans livre de recettes (backend sans écran).", {"item": TEXT, "quantity": {
                           "type": "integer", "minimum": 1, "maximum": 2304}}),
            "request_reconcile": ("Revérifier un effet sans réenvoyer d’entrée.", REQUEST),
            # Ajouts additifs v1 (E12, docs/monde-construire.md B7, B9) : carte des blocs prouvés.
            "blocks": ("Lire la carte des blocs prouvés dans une boîte (min, max ; au plus 4 096 cases), sans "
                       "observation ni entrée : état, identifiant, preuve (placed, broken, inspected, targeted, "
                       "walked), session et proven (fait de la session courante non invalidé, preuve non faible).",
                       {"box": BOX}),
            "blocks_inspect": ("Revérifier de 1 à 16 cases par le regard seulement (aucune modification du monde) : "
                               "une requête durable <request_id>#<n> par case, arrêt au premier résultat non "
                               "confirmé ; les faits appris (inspected) entrent dans la carte. Refusé pendant une "
                               "sous-mission.", {**REQUEST, "cells": {"type": "array", "items": BLOCK, "minItems": 1,
                                                                       "maxItems": 16}}),
            "build_plan": ("Calculer sans observation ni entrée le plan d'un gabarit {origin, blocks: [{at: "
                           "[dx, dy, dz], block}]} (1 à 512 blocs, décalages de 32 au plus) : cases déjà faites, "
                           "conflits, ordre de pose et appuis, cases sans appui, matériaux nécessaires et manquants "
                           "(inventaire de la dernière lecture), sous-missions prêtes pour delegate (criteria.steps) "
                           "et critère structure pour mission_define.", {"template": {"type": "object"}}),
        })
    elif capabilities:
        tools["reconcile"] = ("Vérifier l’effet d’une action suspendue.", {})
        tools["mission"] = ("Exécuter une mission de transfert entre deux coffres connus.", {"mission": MISSION})
    if agent is not None:
        tools["decide"] = ("Demander une proposition au modèle local.", {"objective": OBJECTIVE})
        if capabilities and managed is None:
            tools["step"] = ("Décider puis valider au plus une action.", {"objective": OBJECTIVE})
    if managed is None:
        for capability in capabilities:
            tools[capability["name"]] = (capability["description"], {
                "observation": REFERENCE, "args": capability["parameters"],
            })
    return {
        f"minecraftia_{name}": {"name": f"minecraftia_{name}", "description": description,
                               "inputSchema": input_schema(name, properties)}
        for name, (description, properties) in tools.items()
    }


def input_schema(name, properties):
    """Schéma d'entrée d'un outil : toutes les propriétés sont obligatoires, sauf les arguments facultatifs du
    protocole (``OPTIONAL_ARGUMENTS``, ajout additif v1)."""
    schema = object_schema(properties)
    optional = OPTIONAL_ARGUMENTS.get(name, ())
    schema["required"] = [key for key in properties if key not in optional]
    return schema


def tool_result(engine, agent, tools, params, managed=None):
    name = params.get("name")
    if not isinstance(name, str) or name not in tools:
        return {"error": {"code": -32602, "message": "Outil MCP inconnu."}}
    args = params.get("arguments", {})
    try:
        schema = tools[name]["inputSchema"]
        if (not isinstance(args, dict) or not set(schema["required"]) <= args.keys()
                or not args.keys() <= schema["properties"].keys()):
            raise ValueError("Arguments MCP invalides.")
        name = name.removeprefix("minecraftia_")
        if managed is None and "observation" in args:
            request = {"version": VERSION, "op": "propose", "name": name, **args}
        else:
            request = {"version": VERSION, "op": name, **args}
        result = dispatch(engine, request, agent, managed)
        return {"result": {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
                           "structuredContent": result}}
    except (ValueError, RuntimeError, OSError, RecursionError) as exc:
        failure = {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
        body = error_body(exc)
        if "code" in body:  # ajout additif v1, 2026-12-15 : motif stable (``focus_lost``, ``input_lock_held``…)
            failure["structuredContent"] = {"error": body}
        return {"result": failure}


def serve(engine, source, destination, agent=None, managed=None):
    tools = tools_for(engine, agent, managed)

    def reply(request_id, **message):
        response = {"jsonrpc": "2.0", "id": request_id, **message}
        print(json.dumps(response, ensure_ascii=True, allow_nan=False), file=destination, flush=True)

    try:
        serve_lines(request_lines(source, managed), engine, agent, managed, tools, reply)
    finally:
        getattr(managed, "end_service", lambda: None)()


def serve_lines(lines, engine, agent, managed, tools, reply):
    negotiated = ready = False
    for line in lines:
        try:
            request = json.loads(line, parse_constant=reject_constant, object_pairs_hook=unique_object)
        except (ValueError, RecursionError):
            reply(None, error={"code": -32700, "message": "JSON invalide."})
            continue
        if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0"
                or not isinstance(request.get("method"), str)
                or ("id" in request and type(request["id"]) not in {str, int})):
            reply(None, error={"code": -32600, "message": "Requête JSON-RPC invalide."})
            continue
        method = request["method"]
        if "id" not in request:
            if method == "notifications/initialized" and negotiated:
                ready = True
            continue
        params = request.get("params", {})
        if not isinstance(params, dict):
            message = {"error": {"code": -32602, "message": "Paramètres JSON-RPC invalides."}}
        elif method == "initialize" and not negotiated and isinstance(params.get("protocolVersion"), str):
            negotiated = True
            message = {"result": {"protocolVersion": MCP_VERSION, "capabilities": {"tools": {}},
                                  "serverInfo": {"name": "MinecraftIA", "version": "0.1.0"}}}
        elif method == "ping":
            message = {"result": {}}
        elif not ready:
            message = {"error": {"code": -32000, "message": "Initialisation MCP requise."}}
        elif method == "tools/list":
            message = {"result": {"tools": list(tools.values())}}
        elif method == "tools/call":
            message = tool_result(engine, agent, tools, params, managed)
        else:
            message = {"error": {"code": -32601, "message": "Méthode MCP inconnue."}}
        reply(request["id"], **message)
