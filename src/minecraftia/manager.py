"""Durable, bounded operations shared by JSON Lines and MCP."""

import json
from dataclasses import asdict
from time import monotonic

from .block_map import CRITERIA_KINDS as BLOCK_CRITERIA_KINDS
from .block_map import DEFAULT_MAX_AGE as BLOCK_MAX_AGE
from .block_map import (
    MAX_CRITERION_CELLS,
    box_bounds,
    box_volume,
    cell_key,
    cells_to_invalidate,
    criterion_cells,
    facts_from_observation,
    facts_from_result,
    facts_from_terrain,
    is_proven,
    newly_doubtful,
)
from .build_plan import plan_build, validate_template
from .collect_drops import request_from_break
from .engine import INTERNAL_RULES, MAX_AGE, Observation, counts, same_evidence, verify_observed
from .goals import NIGHT_PREFERENCES
from .hotbar import default_free_slot, free_slot_candidates, parse_hotbar_refusal
from .memory import ABSENT as _ABSENT
from .memory import SUB_MISSION_STATES
from .navigation import Action
from .objectives import CRITERIA_SCHEMA, DeferredUnavailable, action_spec, evaluate, last_known, validate_criteria
from .simulation import Simulation, approach, validate_mission
from .state import FocusLost, Reading, Uncertain
from .sub_missions import SubMissionMixin
from .survival import DEFAULT_SURVIVAL, survival_stop, vitals_memory

MANAGED_OPERATIONS = {
    "context": (),
    "memory": ("dimension", "filters"),
    "mission_create": ("mission_id", "objective", "transfer"),
    "mission_plan": ("mission_id",),
    "mission_define": ("mission_id", "revision", "criteria"),
    "mission_verify": ("mission_id", "revision"),
    "mission_status": ("mission_id",),
    "mission_advance": ("mission_id", "request_id"),
    "mission_execute": ("mission_id", "request_id", "action", "observation"),
    "delegate": ("mission_id", "request_id", "objective", "criteria"),
    "execute": ("request_id", "action", "observation"),
    "request_status": ("request_id",),
    "request_reconcile": ("request_id",),
    # Ajouts additifs v1, E8.5 lot 2 : annulation d'une sous-mission asynchrone et recette en lecture seule.
    "request_cancel": ("request_id",),
    "recipe": ("item",),
    # Ajouts additifs v1 (E12, docs/monde-construire.md B7, B9) : lecture de la carte des blocs prouvés (sans
    # observation ni entrée) et revérification bornée des cases (regard seulement, une requête durable par case).
    "blocks": ("box",),
    "blocks_inspect": ("request_id", "cells"),
    # Ajout additif v1 (E12, B8) : plan de construction calculé par le code, sans observation ni entrée.
    "build_plan": ("template",),
}
MAX_INSPECT_CELLS = 16
# Ajout additif v1, 2026-12-15 : arguments facultatifs (absents = valeur par défaut, réponse inchangée).
# Ajout additif v1, 2026-12-17 : ``night`` (préférence de nuit de la mission) ; ``mission_plan`` accepte ``transfer``
# et/ou ``night`` (au moins un des deux), ``transfer`` seul reste l'appel d'avant.
OPTIONAL_ARGUMENTS = {"mission_create": ("night",), "mission_plan": ("transfer", "night"),
                      "context": ("summary",), "mission_status": ("summary",), "request_status": ("summary",),
                      "recipe": ("quantity",)}
# Géométrie d'écran retirée des réponses ``summary: true`` : centres des cases du menu (grande liste de points).
GEOMETRY_KEYS = frozenset({"menu_slot_centers"})


def without_geometry(value):
    """Copie de ``value`` sans les clés de ``GEOMETRY_KEYS`` (parcours récursif des dictionnaires et des listes)."""
    if isinstance(value, dict):
        return {key: without_geometry(item) for key, item in value.items() if key not in GEOMETRY_KEYS}
    if isinstance(value, list):
        return [without_geometry(item) for item in value]
    return value


def is_observation(value):
    """Vrai pour une observation complète publiée (``Observation.public``) : lecture, session et tick."""
    return isinstance(value, dict) and {"session_id", "tick", "reading"} <= value.keys() \
        and isinstance(value["reading"], dict)


def slot_counts(slots):
    """``(comptes par objet, cases illisibles)`` d'une liste de cases publiées ; ``(None, 0)`` si le groupe est absent
    (illisible ou contenant des piles non identifiées : l'enregistrement ne distingue pas ces cas)."""
    if not isinstance(slots, (list, tuple)):
        return None, 0
    total, unread = {}, 0
    for slot in slots:
        if slot is None:
            continue
        if (isinstance(slot, (list, tuple)) and len(slot) == 2 and isinstance(slot[0], str)
                and type(slot[1]) is int and slot[1] > 0):
            total[slot[0]] = total.get(slot[0], 0) + slot[1]
        else:
            unread += 1
    return total, unread


def condensed_observation(observation, age_seconds=None, age_basis=None):
    """Condensé d'une observation complète pour les réponses ``summary: true`` (ajout additif v1, 2026-12-15).

    ``age_seconds`` : âge de l'enregistrement qui la porte (l'observation publiée ne porte pas son propre instant),
    ``age_basis`` dit lequel ; absent si aucun horodatage. ``chest_counts`` / ``player_counts`` : quantité par objet,
    ``null`` si le groupe est absent ; ``unread_slots`` (présent seulement s'il est non nul) : cases illisibles."""
    chest, chest_unread = slot_counts(observation.get("chest_slots"))
    player, player_unread = slot_counts(observation.get("player_slots"))
    chest_block = observation.get("open_chest")
    condensed = {"screen": observation["reading"].get("screen"),
                 "open_chest": list(chest_block) if chest_block is not None else None,
                 "session_id": observation["session_id"], "tick": observation["tick"]}
    if age_seconds is not None:
        condensed["age_seconds"] = age_seconds
        condensed["age_basis"] = age_basis
    condensed["chest_counts"], condensed["player_counts"] = chest, player
    if chest_unread + player_unread:
        condensed["unread_slots"] = chest_unread + player_unread
    return condensed


def condensed(value, age_seconds=None, age_basis=None):
    """Copie de ``value`` dont chaque observation complète est remplacée par son condensé."""
    if is_observation(value):
        return condensed_observation(value, age_seconds, age_basis)
    if isinstance(value, dict):
        return {key: condensed(item, age_seconds, age_basis) for key, item in value.items()}
    if isinstance(value, list):
        return [condensed(item, age_seconds, age_basis) for item in value]
    return value


def condensed_request(record, now):
    """Enregistrement de requête allégé pour ``summary: true`` : l'action, le motif, le code, le rôle, l'étape, la
    décision locale et les observations condensées restent ; ``prepared`` perd la configuration et les points ou deltas
    planifiés, ``request.sub_mission`` ses étapes répétées (il garde ``request_id``, ``step`` et ``of``) et
    ``request.criteria`` les actions candidates quand l'action exécutée est connue."""
    def age(moment):
        return round(max(0.0, now - moment), 3) if isinstance(moment, (int, float)) else None

    light = dict(record)
    request = record.get("request")
    if isinstance(request, dict) and isinstance(request.get("sub_mission"), dict):
        sub = request["sub_mission"]
        light["request"] = {**request, "sub_mission": {
            "request_id": sub.get("request_id"), "step": sub.get("step"),
            "of": len(sub["steps"]) if isinstance(sub.get("steps"), list) else None}}
    result = record.get("result")
    prepared = record.get("prepared")
    known = (isinstance(result, dict) and result.get("action") is not None) \
        or (isinstance(prepared, dict) and prepared.get("action") is not None)
    if known and isinstance(light.get("request"), dict) and "criteria" in light["request"]:
        # Les actions candidates de la délégation répètent l'action exécutée, déjà dans ``prepared`` et ``result``.
        light["request"] = {key: item for key, item in light["request"].items() if key != "criteria"}
    if isinstance(prepared, dict):
        light["prepared"] = {
            **({"before": condensed_observation(prepared["before"], age(record.get("started_at")),
                                                "request.started_at")}
               if is_observation(prepared.get("before")) else {}),
            **{key: prepared[key] for key in ("action", "role", "stage") if key in prepared}}
    if isinstance(result, dict):
        kept = {key: item for key, item in result.items() if not (key == "local_agent" and "local_agent" in record)}
        light["result"] = condensed(kept, age(record.get("updated_at")), "request.updated_at")
    return light


def summary_flag(summary):
    if type(summary) is not bool:
        raise Uncertain("Le paramètre summary doit être un booléen.")
    return summary


def transfer_entries(plan):
    instructions = plan.get("transfers") if isinstance(plan, dict) and plan.keys() == {"transfers"} else [plan]
    if not isinstance(instructions, list) or not 1 <= len(instructions) <= 64:
        raise Uncertain("Le plan exige entre 1 et 64 objectifs de transfert.")
    return instructions


def abandon_request(memory, world, dimension, request_id, *, reason=None):
    """Abandon explicite d'une attente, **hors protocole** : appelé seulement par ``mc.py abandon`` (opérateur).

    Ne propose ni n'exécute rien et ne touche à aucun backend : l'effet de la requête est noté inconnu, le monde de
    mémoire est libéré, la mission concernée est suspendue (``progress``) jusqu'à une nouvelle requête prise sur une
    observation fraîche. Le verrou d'effet est pris comme pour une action ou une réconciliation."""
    reason = reason or "Attente abandonnée par le joueur : effet inconnu, aucune entrée renvoyée."
    with memory.exclusive_effect():
        return memory.abandon(world, dimension, request_id, reason=reason)


def in_scope(reading, dimension):
    """La dimension de ``reading`` (objet ``Reading`` ou dictionnaire de ``public()``) est celle de la session. Un menu
    d'établi ou de four, ou l'écran du lit, recouvre F3 : la dimension y est **inconnue** (``None``), jamais devinée,
    et la portée reste celle de la session, établie en vue de jeu avant l'entrée. En vue de jeu et au coffre, une
    dimension absente ou différente est refusée comme avant."""
    get = reading.get if isinstance(reading, dict) else lambda key: getattr(reading, key)
    seen = get("dimension")
    return seen == dimension or seen is None and get("screen") in ("autre", "lit")


class SurvivalBlocked(Uncertain):
    """Étape refusée avant toute entrée par un garde-fou de survie : ``code`` ``low_health``, ``low_food`` ou
    ``vitals_unknown`` (interrupteur QS2 ``require_vitals`` actif hors Paisible)."""

    def __init__(self, stop):
        if stop["reason"] == "vitals_unknown":
            message = (f"vitals_unknown : santé ou faim non lues ({', '.join(stop.get('unknown', ()))} ; source "
                       f"{stop.get('source')}) alors que la session exige les constantes ; la sous-mission rend la "
                       "main.")
        else:
            message = (f"{stop['reason']} : constantes lues sous les seuils de la session ({stop['vitals']} ; "
                       f"seuils {stop['limits']}) ; la sous-mission rend la main.")
        super().__init__(message)
        self.code = stop["reason"]


class ManagedSession(SubMissionMixin):
    _survival_steps = False  # vrai pendant les étapes de ``delegate_steps`` (garde-fous de survie, S5)

    def __init__(self, engine, memory, world_id, source, agent=None):
        self.engine = engine
        self.memory = memory
        if not isinstance(world_id, str) or not 1 <= len(world_id) <= 100 or world_id != world_id.strip():
            raise Uncertain("Identifiant de monde invalide.")
        self.world = f"{source}.{world_id}"
        self.dimension = engine.config.dimension
        self.source = source
        self.agent = agent
        self._attach_day_memory()
        self.focus_lost_at = None  # monotonic du dernier refus ``focus_lost`` (ajout v1, 2026-12-15)
        self.init_sub_missions()  # E8.5 lot 2 : une sous-mission restée ``in_progress`` passe à ``interrupted``

    def _attach_day_memory(self):
        """Branche l'heure du jeu sur la mémoire du monde (backend écran) : la dernière estimation est gardée et reprise
        au démarrage suivant, pour ce monde seulement. Sans effet pour un backend sans horloge du jeu."""
        attach = getattr(self.engine.backend, "attach_day_memory", None)
        store = getattr(self.memory, "day_clock_store", None)
        if callable(attach) and callable(store):
            attach(store(self.world))

    @property
    def scope(self):
        return self.world, self.dimension

    def remember(self):
        observation = self.engine.latest
        self.memory.remember(self.world, observation, self.source, dimension=self.dimension)
        self.note_targeted_block(observation)
        return observation

    # -- carte des blocs prouvés (E12, B3) ---------------------------------------------------------------------------

    def record_block_facts(self, entries, *, session_id, request_id=None, at=None):
        """Inscrit des faits ``(case, état, bloc, preuve, source)`` dans la carte du monde et de la dimension de la
        session (fusion par ``BlockMap.record``, puis enregistrement des cases changées)."""
        if not entries:
            return 0
        at = self.memory.wall_clock() if at is None else at
        cells = [entry[0] for entry in entries]
        box = ([min(c[a] for c in cells) for a in range(3)], [max(c[a] for c in cells) for a in range(3)])
        known = self.memory.load_block_map(*self.scope, box=box)
        for cell, state, block, proof, source in entries:
            known.record(cell, state, block, proof=proof, source=source, session_id=session_id, at=at,
                         request_id=request_id)
        return self.memory.save_block_facts(*self.scope, known.take_changes())

    def note_targeted_block(self, observation):
        """Bloc visé d'une observation complète en vue de jeu (``targeted``), une fois par observation. Jamais
        bloquant : une erreur d'inscription de la carte est ignorée (une case non inscrite reste non prouvée)."""
        try:
            if observation is None or not in_scope(observation.reading, self.dimension):
                return
            key = (observation.session_id, observation.tick)
            if getattr(self, "_targeted_seen", None) == key:
                return
            self._targeted_seen = key
            entries = facts_from_observation(observation)
            if entries:
                epoch = getattr(self.memory, "capture_epoch", None)
                at = epoch + observation.captured_at if isinstance(epoch, (int, float)) else None
                self.record_block_facts(entries, session_id=observation.session_id, at=at)
        except Exception:  # noqa: BLE001 - la carte des blocs ne bloque jamais une lecture
            pass
        self.sync_walked_blocks()

    def sync_walked_blocks(self):
        """QV2 (décision du joueur du 2026-12-18) : copie en **preuve faible** (``walked``) les cases de la carte du
        terrain du backend (chantier « Déplacement », ``backend.terrain``) observées depuis la dernière copie. Lecture
        seule de ``terrain.cells`` : la carte du terrain n'est jamais modifiée (ni ``take_changes``). Jamais bloquant ;
        rend le nombre de cases copiées."""
        try:
            terrain = getattr(self.engine.backend, "terrain", None)
            cells = getattr(terrain, "cells", None)
            latest = self.engine.latest
            if not isinstance(cells, dict) or not cells or latest is None:
                return 0
            if getattr(self, "_walked_source", None) is not terrain:  # nouvelle carte : tout est nouveau
                self._walked_source, self._walked_mark, self._walked_doubts = terrain, None, {}
            entries = facts_from_terrain(cells, self._walked_mark)
            # Case devenue douteuse sur la carte du terrain (``observed_at`` inchangé) : la preuve de la carte des
            # blocs tombe (même règle qu'un vide traversé contre un bloc plein, QV1).
            doubts = newly_doubtful(cells, self._walked_doubts)
            if not entries and not doubts:
                return 0
            touched = [entry[0] for entry in entries] + list(doubts)
            box = ([min(c[a] for c in touched) for a in range(3)], [max(c[a] for c in touched) for a in range(3)])
            known = self.memory.load_block_map(*self.scope, box=box)
            for cell, state, block, at in sorted(entries, key=lambda entry: entry[3]):
                known.record(cell, state, block, proof="walked", source="terrain", session_id=latest.session_id,
                             at=at)
            for cell in doubts:
                known.invalidate(cell)
            self.memory.save_block_facts(*self.scope, known.take_changes())
            if entries:
                self._walked_mark = max(entry[3] for entry in entries)
            self._walked_doubts.update(doubts)
            return len(entries)
        except Exception:  # noqa: BLE001 - la carte des blocs ne bloque jamais une lecture ni une action
            return 0

    def invalidate_block_facts(self, action, result):
        """QV1 : la preuve d'une case tombe si une action a pu la changer (pose ou cassage incertains, bloc à gravité
        au-dessus d'un cassage). Rend ``None`` ou le texte de l'erreur (jamais levée)."""
        try:
            def known(cell):
                return self.memory.load_block_map(*self.scope, box=(cell, cell)).get(cell)

            cells = cells_to_invalidate(action, result, known)
            if not cells:
                return None
            box = ([min(c[a] for c in cells) for a in range(3)], [max(c[a] for c in cells) for a in range(3)])
            facts = self.memory.load_block_map(*self.scope, box=box)
            for cell in cells:
                facts.invalidate(cell)
            self.memory.save_block_facts(*self.scope, facts.take_changes())
        except Exception as error:  # noqa: BLE001 - une erreur de la carte ne change jamais le statut
            return f"{type(error).__name__}: {error}"
        return None

    def block_facts_of(self, result, request_id):
        """Point d'accroche B3 : inscrit les faits d'un résultat **confirmé** (``place``, ``break``, ``inspect``).
        Rend ``None``, ou le texte de l'erreur d'inscription (jamais levée : le statut de l'action ne change pas)."""
        try:
            entries = facts_from_result(result)
            if not entries:
                return None
            seen = result.get("observation")
            session_id = seen.get("session_id") if isinstance(seen, dict) else None
            if not isinstance(session_id, str) or not session_id:
                latest = self.engine.latest
                session_id = latest.session_id if latest is not None else None
            if not isinstance(session_id, str) or not session_id:
                return "Session d'observation inconnue : faits de blocs non inscrits."
            self.record_block_facts(entries, session_id=session_id, request_id=request_id)
        except Exception as error:  # noqa: BLE001 - une erreur de la carte ne change jamais le statut
            return f"{type(error).__name__}: {error}"
        return None

    def observe(self):
        self.engine.observe()
        return self.remember()

    def state(self):
        try:
            state = self.engine.state()
        except FocusLost:
            self.note_focus_lost()
            raise
        self.remember()
        pending = self.memory.pending(*self.scope)
        state["suspended"] = state["suspended"] or pending is not None
        state["pending_request_id"] = pending["request_id"] if pending else None
        return state

    def note_focus_lost(self):
        self.focus_lost_at = monotonic()

    def foreground(self):
        """Premier plan de la fenêtre du client, ou ``None`` si le backend ne le dit pas (simulation).

        Source : la dernière observation (``metadata.focused``), sauf si un refus ``focus_lost`` est plus récent
        qu'elle (la perte de premier plan empêche justement toute nouvelle observation). Jamais une entrée."""
        latest = self.engine.latest
        now = monotonic()
        lost = self.focus_lost_at
        if lost is not None and (latest is None or latest.captured_at <= lost):
            return {"ok": False, "source": "refusal", "age_seconds": round(max(0.0, now - lost), 3)}
        focused = (latest.metadata or {}).get("focused") if latest is not None else None
        if type(focused) is not bool:
            return None
        return {"ok": focused, "source": "observation", "session_id": latest.session_id, "tick": latest.tick,
                "age_seconds": round(max(0.0, now - latest.captured_at), 3)}

    def ensure_reading(self):
        """Lecture de l'écran pour ``context`` quand le moteur n'en a pas ou qu'elle dépasse ``MAX_AGE`` (ajout
        additif v1, 2026-12-15). Même chemin que ``state`` (lecture seule, aucune entrée de la manageuse) ; un échec ne
        lève pas : il rend le corps d'erreur (``message``, ``code`` éventuel) pour ``observation_error``."""
        latest = self.engine.latest
        if latest is not None and 0 <= monotonic() - latest.captured_at <= MAX_AGE:
            return None
        try:
            self.state()  # un refus ``focus_lost`` y est déjà noté (``note_focus_lost``)
        except (ValueError, RuntimeError, OSError) as exc:
            body = {"message": str(exc)}
            code = getattr(exc, "code", None)
            if isinstance(code, str) and code:
                body["code"] = code
            return body
        return None

    @staticmethod
    def summarized_profile(profile):
        """``local_profile`` résumé (ajout additif v1, 2026-12-15) : identité, granularité recommandée et état de la
        mesure (``qualification.status`` et son motif), sans les preuves détaillées de la qualification."""
        if not isinstance(profile, dict):
            return profile
        light = {key: profile[key] for key in ("profile", "model", "engine", "hardware", "endpoint",
                                               "recommended_granularity") if key in profile}
        qualification = profile.get("qualification")
        if isinstance(qualification, dict):
            light["qualification"] = {key: qualification[key] for key in ("status", "reason") if key in qualification}
        return light

    @staticmethod
    def summarized_execution(execution):
        """``observation.execution`` résumé : le détail par capacité (``offered``, ``backend``, ``reference``,
        ``detail``) recouvre le catalogue et ``observation.available`` ; restent le niveau d'exécution par capacité
        (``executable``, ``level``) et l'état d'attente (``suspended``, ``stack_pending``)."""
        if not isinstance(execution, dict):
            return execution
        light = {key: value for key, value in execution.items() if key != "capabilities"}
        if isinstance(execution.get("capabilities"), dict):
            light["capabilities"] = {
                name: {key: entry[key] for key in ("executable", "level") if key in entry}
                for name, entry in execution["capabilities"].items() if isinstance(entry, dict)}
        return light

    def context(self, summary=False):
        summary = summary_flag(summary)
        observation_error = self.ensure_reading()
        profile_report = getattr(self.agent, "profile_report", None)
        profile = profile_report() if profile_report is not None else None
        context = {
            "world": self.world, "dimension": self.dimension, "backend": self.source,
            "permissions": asdict(self.engine.config),
            "capabilities": self.engine.capabilities(),
            "criteria_schema": CRITERIA_SCHEMA,
            "local_profile": self.summarized_profile(profile) if summary else profile,
            "pending": self.memory.pending(*self.scope),
        }
        # Ajout additif du protocole v1 : seul le backend d'observation par écran décrit ses capacités retirées, ses
        # motifs et ce qui les rétablirait. Sans lui, la clé est absente et la réponse reste celle d'avant.
        describe = getattr(self.engine.backend, "observation_context", None)
        if callable(describe):
            context["observation"] = describe()
            if summary and isinstance(context["observation"], dict) and "execution" in context["observation"]:
                context["observation"] = {**context["observation"], "execution":
                                          self.summarized_execution(context["observation"]["execution"])}
        # Ajout additif du protocole v1 (2026-12-15) : état du premier plan, absent si le backend ne le dit pas.
        foreground = self.foreground()
        if foreground is not None:
            context["foreground"] = foreground
        if observation_error is not None:  # ajout additif v1, 2026-12-15 : absent sans échec de lecture
            context["observation_error"] = observation_error
        return context

    def mission(self, mission_id):
        record = self.memory.get_mission(*self.scope, mission_id)
        if record is None:
            raise Uncertain("Mission inconnue dans ce monde et cette dimension.")
        return record

    @staticmethod
    def night_preference(night):
        if night not in NIGHT_PREFERENCES:
            raise Uncertain("night : « ask », « sleep » ou « continue » attendu.")
        return night

    def mission_create(self, mission_id, objective, transfer, night=None):
        self.text_objective(objective)
        if transfer is not None:
            for entry in transfer_entries(transfer):
                validate_mission(self.engine.config, entry)
        mission = {"objective": objective, "transfer": transfer}
        if night is not None:  # champ additif : une mission sans préférence garde exactement la forme d'avant
            mission["night"] = self.night_preference(night)
        return self.memory.save_mission(*self.scope, mission_id, mission)

    def mission_plan(self, mission_id, transfer=_ABSENT, night=_ABSENT):
        if transfer is _ABSENT and night is _ABSENT:
            raise Uncertain("mission_plan : transfer et/ou night attendu.")
        if transfer is not _ABSENT:
            for entry in transfer_entries(transfer):
                validate_mission(self.engine.config, entry)
        if night is not _ABSENT:
            self.night_preference(night)
        return self.memory.set_transfer(*self.scope, mission_id, transfer, night)

    @staticmethod
    def text_objective(objective):
        if not isinstance(objective, str) or not 1 <= len(objective.strip()) <= 2000:
            raise Uncertain("Un objectif en langage naturel de 1 à 2 000 caractères est requis.")

    def progress(self, mission_id):
        records = self.memory.list_requests(*self.scope, mission_id)
        plan = self.mission(mission_id)
        transfer = plan["mission"]["transfer"]
        stages = [{**entry, "taken_confirmed": 0, "deposited_confirmed": 0, "status": "in_progress"}
                  for entry in transfer_entries(transfer)] if transfer else []
        last_action = None
        for record in records:
            result = record["result"]
            if not result or result["status"] != "confirmed" or record["request"]["op"] != "mission_advance":
                continue
            role = result.get("role")
            if role in {"take", "deposit"}:
                stage = stages[result.get("stage", 0)]
                tally = "taken_confirmed" if role == "take" else "deposited_confirmed"
                stage[tally] += result["action"]["args"]["quantity"]
                last_action = record
            elif role == "cleanup":
                stages[result.get("stage", 0)]["status"] = "confirmed"
        pending = self.memory.pending(*self.scope)
        # Attente abandonnée par le joueur (effet inconnu) : la mission reste suspendue tant qu'aucune requête
        # n'a été enregistrée après elle ; la manageuse la lit ici avec son motif.
        abandoned = records[-1] if records and records[-1]["status"] == "abandoned" else None
        complete = bool(stages) and all(stage["status"] == "confirmed" for stage in stages)
        return records, plan, last_action, {
            "status": "confirmed" if complete else "suspended" if pending or abandoned else "in_progress",
            "abandoned_request_id": abandoned["request_id"] if abandoned else None,
            "suspension_reason": abandoned["result"]["reason"] if abandoned else None,
            # Sans ``transfer`` : ``null`` (changement de valeur approuvé par le joueur, 2026-12-15), comme
            # ``transfer_status`` ; ``confirmed_transfers`` reste la source du décompte.
            "taken_confirmed": sum(stage["taken_confirmed"] for stage in stages) if stages else None,
            "deposited_confirmed": sum(stage["deposited_confirmed"] for stage in stages) if stages else None,
            "remaining": sum(stage["quantity"] - stage["deposited_confirmed"] for stage in stages)
            if stages else None,
            "objectives": stages,
            "pending_request_id": pending["request_id"] if pending else None,
        }

    @staticmethod
    def confirmed_transfers(records):
        """Chaque ``transfer_exact`` confirmé des requêtes de la mission, dans l'ordre chronologique (ajout additif
        v1, 2026-12-15) ; ``chest`` : coffre ouvert dans l'observation qui a prouvé l'effet, quand elle le donne."""
        transfers = []
        for record in records:
            result = record["result"]
            action = result.get("action") if isinstance(result, dict) else None
            if (record["status"] != "finished" or not isinstance(result, dict) or result.get("status") != "confirmed"
                    or not isinstance(action, dict)
                    or action.get("name") != "transfer_exact"):
                continue
            args = action["args"]
            entry = {"request_id": record["request_id"], "direction": args["direction"], "item": args["item"],
                     "quantity": args["quantity"]}
            seen = result.get("observation")
            if isinstance(seen, dict) and seen.get("open_chest") is not None:
                entry["chest"] = list(seen["open_chest"])
            transfers.append(entry)
        return transfers

    def mission_status(self, mission_id, summary=False):
        summary = summary_flag(summary)
        records, plan, _, progress = self.progress(mission_id)
        criteria = self.memory.criteria(*self.scope, mission_id)
        status = progress["status"]
        if criteria["revision"] and status != "suspended":
            verification = criteria["verification"]
            status = verification["status"] if verification else "awaiting_verification"
            if verification and records and verification["checked_through"] != records[-1]["request_id"]:
                status = "awaiting_verification"
        # ``transfer_status`` vaut ``null`` sans ``transfer`` (la clé reste présente : forme stable, ajout v1) ;
        # ``local_agent`` par requête : décision et durée d'inférence de l'agent local, ``null`` sinon (anciennes
        # requêtes comprises).
        has_transfer = plan["mission"]["transfer"] is not None
        requests = [{**record, "local_agent": (record["result"] or {}).get("local_agent")} for record in records]
        response = {**plan, **progress, "status": status,
                    "transfer_status": progress["status"] if has_transfer else None,
                    "goals": criteria, "requests": requests,
                    "confirmed_transfers": self.confirmed_transfers(records)}
        active = self.active_summary()  # ajout additif v1 (E8.5 lot 2) : absente sans sous-mission en cours
        if active is not None:
            response["active_sub_mission"] = active
        if summary:
            now = self.memory.wall_clock()
            response = without_geometry({
                **response, "requests": [condensed_request(request, now) for request in requests],
                "goals": condensed(criteria, None, None)})
        return response

    def mission_define(self, mission_id, revision, criteria):
        return self.memory.define_criteria(*self.scope, mission_id, revision, validate_criteria(criteria))

    def mission_verify(self, mission_id, revision):
        if type(revision) is not int or revision < 1:
            raise Uncertain("Une révision de critères est requise.")
        with self.memory.exclusive_effect():
            self.mission(mission_id)
            plan = self.memory.criteria(*self.scope, mission_id)
            if plan["revision"] != revision:
                raise Uncertain("La demande doit utiliser la dernière révision de la mission.")
            if self.memory.pending(*self.scope) is not None:
                raise Uncertain("Réconcilier la requête en attente avant de vérifier la mission.")
            observation = None
            observation_error = ""
            if any(criterion["kind"] != "action_effect" for criterion in plan["criteria"]):
                try:
                    observation = self.observe()
                    if not in_scope(observation.reading, self.dimension):
                        raise Uncertain("L’observation concerne une autre dimension.")
                except (ValueError, RuntimeError, OSError) as exc:
                    observation = None
                    observation_error = str(exc)
            journal = {row["request_id"]: row for row in self.memory.list_requests(*self.scope, mission_id)}
            # Critères de construction (E12) : session courante = celle de l'observation, sinon de la dernière
            # lecture du moteur ; sans aucune, tout fait n'est que remémoré.
            latest = observation if observation is not None else self.engine.latest
            session_id = latest.session_id if latest is not None else None
            now = self.memory.wall_clock()
            checks = [evaluate(criterion, observation, journal, observation_error,
                               lambda chest: self.last_chest_reading(observation, chest),
                               lambda: self.last_player_reading(observation),
                               **({"block_map": self.criterion_block_map(criterion), "session_id": session_id,
                                   "now": now} if criterion["kind"] in BLOCK_CRITERIA_KINDS else {}))
                      for criterion in plan["criteria"]]
            remaining = [row["id"] for row in checks if row["status"] != "confirmed"]
            verification = {
                "status": "in_progress" if remaining else "confirmed",
                "checks": checks, "remaining_criteria": remaining,
                "verified_unix": self.memory.wall_clock(),
                "checked_through": next(reversed(journal), None),
            }
            return self.memory.verify_criteria(*self.scope, mission_id, revision, verification)

    def criterion_block_map(self, criterion):
        """Carte des blocs limitée à la boîte englobante des cases du critère ; ``None`` si la mémoire est illisible
        (le critère est alors ``unavailable``)."""
        cells = [cell for cell, _ in criterion_cells(criterion)]
        box = ([min(c[a] for c in cells) for a in range(3)], [max(c[a] for c in cells) for a in range(3)])
        try:
            return self.memory.load_block_map(*self.scope, box=box)
        except Uncertain:
            return None

    def current_session_id(self):
        latest = self.engine.latest
        return latest.session_id if latest is not None else None

    def blocks(self, box):
        """Faits de la carte des blocs dans une boîte (au plus 4 096 cases), sans observation ni entrée. ``proven`` :
        fait de la session de la dernière lecture du moteur et d'âge au plus 600 s (défaut des critères)."""
        low, high = box_bounds(box)
        if box_volume((low, high)) > MAX_CRITERION_CELLS:
            raise Uncertain(f"blocks : au plus {MAX_CRITERION_CELLS} cases par boîte.")
        known = self.memory.load_block_map(*self.scope, box=(low, high))
        session_id, now = self.current_session_id(), self.memory.wall_clock()
        facts = [fact.public(cell, proven=is_proven(fact, session_id=session_id, now=now, max_age=BLOCK_MAX_AGE))
                 for cell, fact in known.facts_in((low, high)).items()]
        return {"facts": facts, "summary": known.summary(), "session_id": session_id}

    def blocks_inspect(self, request_id, cells):
        """Revérification bornée (B7) : pour chaque case (1 à 16), une requête durable ``<request_id>#<n>`` de la
        capacité interne ``inspect_block`` sur une lecture neuve (regard seulement, aucune modification du monde).
        Arrêt au premier résultat non confirmé ; un rejeu relit les cases enregistrées sans rien renvoyer. Les faits
        appris sont inscrits par le point d'accroche de ``finish``."""
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 124:
            raise Uncertain("Identifiant de revérification invalide (124 caractères au plus).")
        if not isinstance(cells, list) or not 1 <= len(cells) <= MAX_INSPECT_CELLS:
            raise Uncertain(f"blocks_inspect : entre 1 et {MAX_INSPECT_CELLS} cases.")
        targets = [cell_key(cell) for cell in cells]
        if len(set(targets)) != len(targets):
            raise Uncertain("blocks_inspect : cases distinctes attendues.")
        if self.active is not None:
            raise self.refusal("blocks_inspect")
        plan = [list(cell) for cell in targets]
        requests = [(f"{request_id}#{index}", {"op": "blocks_inspect", "request_id": request_id, "step": index,
                                                "cells": plan, "target": list(cell)})
                    for index, cell in enumerate(targets, 1)]
        for step_id, request in requests:  # identifiant déjà pris par un autre plan : erreur du client, avant tout
            self.replay(step_id, request)
        steps, learned = [], []
        for (step_id, request), cell in zip(requests, targets, strict=True):
            action = {"name": "inspect_block", "args": {"target": list(cell)}}
            try:
                record = self.replay(step_id, request)
                if record is None:
                    if self.state()["suspended"]:
                        raise Uncertain("La requête en attente doit être réconciliée.")
                    live = self.observe()
                    record = self.perform(step_id, request, live, action, internal=True)
            except Uncertain as error:  # refus avant toute entrée : rien n'est enregistré pour cette case
                refusal = {"request_id": step_id, "status": "refused", "reason": str(error)}
                if getattr(error, "code", None) is not None:
                    refusal["code"] = error.code
                    if error.code == "focus_lost":
                        self.note_focus_lost()
                steps.append(refusal)
                break
            result = record.get("result") or {}
            step = {"request_id": step_id, "status": result.get("status", record.get("status")),
                    "reason": result.get("reason"), "target": list(cell)}
            for key in ("code", "inspect", "block_map_error"):
                if result.get(key) is not None:
                    step[key] = result[key]
            steps.append(step)
            if record.get("status") != "finished" or result.get("status") != "confirmed":
                break
            try:
                learned += [entry[0] for entry in facts_from_result(result)]
            except Uncertain:
                pass
        statuses = [step["status"] for step in steps]
        status = ("confirmed" if len(steps) == len(targets) and all(s == "confirmed" for s in statuses)
                  else "uncertain" if "uncertain" in statuses else "failed" if "failed" in statuses else "refused")
        facts = []
        if learned:
            try:
                box = ([min(c[a] for c in learned) for a in range(3)], [max(c[a] for c in learned) for a in range(3)])
                known = self.memory.load_block_map(*self.scope, box=box)
                session_id, now = self.current_session_id(), self.memory.wall_clock()
                for cell in dict.fromkeys(learned):
                    fact = known.get(cell)
                    if fact is not None:
                        facts.append(fact.public(cell, proven=is_proven(fact, session_id=session_id, now=now)))
            except Uncertain:
                facts = []
        return {"request_id": request_id, "status": status, "completed": statuses.count("confirmed"),
                "total": len(targets), "steps": steps, "facts": facts}

    def build_plan(self, template):
        """Plan de construction (B8) d'un gabarit ``{origin, blocks: [{at, block}]}`` : cases faites, conflits, ordre
        de pose et appuis, matériaux comparés à l'inventaire du joueur de la dernière lecture (``None`` s'il n'y est
        pas lu), sous-missions prêtes pour ``delegate`` et critère ``structure`` pour ``mission_define``. Calcul pur
        sur la carte des blocs et la dernière lecture : aucune observation ni entrée."""
        normalized = validate_template(template)
        origin = normalized["origin"]
        cells = [[origin[a] + block["at"][a] for a in range(3)] for block in normalized["blocks"]]
        # Appuis possibles : une case autour du gabarit.
        box = ([min(c[a] for c in cells) - 1 for a in range(3)], [max(c[a] for c in cells) + 1 for a in range(3)])
        known_map = self.memory.load_block_map(*self.scope, box=box)
        session_id, now = self.current_session_id(), self.memory.wall_clock()

        def known(cell):
            fact = known_map.get(tuple(cell))
            if fact is None:
                return None
            return fact.state, fact.block, is_proven(fact, session_id=session_id, now=now)

        latest = self.engine.latest
        inventory = None
        if latest is not None and latest.player_slots is not None:
            try:
                inventory = counts(latest.player_slots)
            except Uncertain:
                inventory = None
        plan = plan_build(normalized, known, inventory=inventory)
        plan["inventory_source"] = None if inventory is None else {
            "evidence": "current_reading", "session_id": latest.session_id, "tick": latest.tick}
        return plan

    def guard_operation(self, operation):
        """``blocks`` (lecture de la mémoire, sans observation ni entrée) reste servie pendant une sous-mission et un
        arrêt d'urgence, comme ``memory`` ; toute autre opération suit la règle des sous-missions."""
        if operation in ("blocks", "build_plan"):
            return
        super().guard_operation(operation)

    # Actions qui ne peuvent pas modifier le contenu d'un coffre (ajout v1, 2026-12-15) : elles ne remettent pas en
    # cause une lecture antérieure ; tout autre nom d'action, une attente ou un effet inconnu la rendent inutilisable.
    CHEST_SAFE_ACTIONS = frozenset({"open", "close", "target", "navigate", "look"})

    @staticmethod
    def is_sub_mission_row(record):
        """Ligne d'une sous-mission asynchrone (E8.5 lot 2) : une enveloppe, ses pas ``<request_id>#<n>`` portent chacun
        leur propre effet et décident seuls de la validité d'une lecture antérieure."""
        return record["status"] in SUB_MISSION_STATES

    @classmethod
    def leaves_chests_unchanged(cls, record):
        if cls.is_sub_mission_row(record):
            return True
        result = record["result"]
        if record["status"] != "finished" or not isinstance(result, dict):
            return False
        if result.get("status") == "refused":
            return True  # refus avant toute entrée
        if result.get("status") in {"confirmed", "paused"}:
            action = result.get("action")
            return action is None or action.get("name") in cls.CHEST_SAFE_ACTIONS
        return False

    # Pour l'inventaire du joueur (plus strict : il change davantage), seuls un refus avant entrée et ``close``
    # laissent une lecture antérieure intacte (ajout additif v1, 2026-12-15).
    PLAYER_SAFE_ACTIONS = frozenset({"close"})

    @classmethod
    def leaves_player_unchanged(cls, record):
        if cls.is_sub_mission_row(record):
            return True
        result = record["result"]
        if record["status"] != "finished" or not isinstance(result, dict):
            return False
        if result.get("status") == "refused":
            return True  # refus avant toute entrée
        action = result.get("action")
        return result.get("status") == "confirmed" and isinstance(action, dict) \
            and action.get("name") in cls.PLAYER_SAFE_ACTIONS

    def last_reading(self, observation, subject, evidence, matches, unchanged):
        """Cherche la dernière lecture **confirmée** de ``subject`` (``matches(observation_enregistrée)`` la reconnaît),
        du monde et de la dimension de la session, de la session d'observation courante. Si une attente ou une requête
        postérieure ne passe pas ``unchanged``, lève ``DeferredUnavailable`` (avec ``last_known`` si la lecture existe,
        marquée possiblement modifiée) ; sans lecture, ``Uncertain``. Aucune entrée, jamais."""
        invalid = f"Une requête en attente a pu modifier {subject} depuis sa dernière lecture." \
            if self.memory.pending(*self.scope) is not None else None
        for record in self.memory.progress(*self.scope, limit=1000):  # de la plus récente à la plus ancienne
            result = record["result"]
            seen = result.get("observation") if isinstance(result, dict) else None
            if (record["status"] == "finished" and isinstance(result, dict) and result.get("status") == "confirmed"
                    and isinstance(seen, dict)
                    and seen.get("session_id") == observation.session_id
                    and in_scope(seen["reading"], self.dimension) and matches(seen)):
                at = record["updated_at"]
                reading = {"slots": seen["chest_slots"] if evidence == "last_container_reading"
                           else seen["player_slots"], "evidence": evidence, "request_id": record["request_id"],
                           "session_id": seen["session_id"], "tick": seen["tick"], "read_at": at,
                           "age_seconds": round(max(0.0, self.memory.wall_clock() - at), 3)}
                if invalid is not None:
                    raise DeferredUnavailable(invalid, last_known(reading, possibly_modified=True))
                return reading
            if invalid is None and not unchanged(record):
                invalid = (f"La requête {record['request_id']} a pu modifier {subject} depuis sa dernière lecture.")
        if invalid is not None:
            raise Uncertain(invalid)
        raise Uncertain(f"Aucune lecture confirmée de {subject} dans cette session.")

    def last_chest_reading(self, observation, chest):
        """Dernière lecture **confirmée** du contenu d'un coffre refermé : preuve différée d'un critère ``inventory``.

        Retient le résultat confirmé le plus récent de ce monde et de cette dimension, de la session courante, dont
        l'observation montrait ce coffre ouvert et identifié avec son contenu lisible. Aucune entrée, jamais. La
        lecture ne sert que si rien n'a pu modifier le coffre depuis : aucune attente, et chaque requête postérieure
        (toute mission) est un refus avant entrée ou une action de ``CHEST_SAFE_ACTIONS``. Limite : une modification
        extérieure aux requêtes (autre joueur, mécanisme, le joueur lui-même) n'est pas visible ; la configuration ne
        connaît pas le mode serveur, la preuve n'y est donc pas refusée automatiquement (voir ``docs/manager.md``).
        L'âge maximal affirmable est jugé par ``objectives.evaluate`` (``DEFERRED_PROOF_MAX_AGE``)."""
        chest = tuple(chest)
        if observation.reading.screen == "coffre" and observation.open_chest is None:
            raise Uncertain("Un coffre est ouvert mais non identifié : il pourrait être celui demandé.")
        return self.last_reading(
            observation, "ce coffre", "last_container_reading",
            lambda seen: (seen.get("open_chest") is not None and tuple(seen["open_chest"]) == chest
                          and seen.get("chest_slots") is not None),
            self.leaves_chests_unchanged)

    def last_player_reading(self, observation):
        """Dernière lecture **confirmée** de l'inventaire du joueur (``player_slots`` lisible), même monde, même
        dimension, même session : preuve différée d'un critère ``inventory`` du joueur quand la vue de jeu ne le
        montre pas. Condition plus stricte que pour un coffre : toute requête postérieure doit être un refus avant
        entrée ou un ``close`` confirmé (``PLAYER_SAFE_ACTIONS``), sans attente."""
        return self.last_reading(
            observation, "l’inventaire du joueur", "last_player_reading",
            lambda seen: seen.get("player_slots") is not None, self.leaves_player_unchanged)

    def replay(self, request_id, request):
        previous = self.memory.get(*self.scope, request_id)
        if previous is not None and previous["request"] != request:
            raise Uncertain("Cet identifiant désigne déjà une autre requête.")
        return previous

    def perform(self, request_id, request, before, action, *, role=None, stage=0, journal=None, result=None,
                extra=None, internal=False):
        if not in_scope(before.reading, self.dimension):
            raise Uncertain("La dimension observée ne correspond pas à celle de la session.")
        expectation = {} if journal is None else {
            "expected_mission_request": journal[-1]["request_id"] if journal else None,
        }
        def persist_evidence(observation, planned):
            self.memory.prepare(*self.scope, request_id, {
                "before": observation.public(), "planned": asdict(planned),
                "config": asdict(self.engine.config), "action": action, "role": role, "stage": stage,
            })

        with self.memory.exclusive_effect():
            created, record = self.memory.begin(
                *self.scope, request_id, request, session_id=before.session_id, **expectation,
            )
            if not created:
                return record
            if action is not None:
                options = {"internal": True} if internal else {}  # capacités internes : jamais par le protocole
                result = self.engine.propose(action["name"], action["args"], before, before_execute=persist_evidence,
                                             **options)
            return self.finish(request_id, result, action, role, stage, extra=extra)

    def finish(self, request_id, result, action, role, stage=0, *, reconcile=False, extra=None):
        result = {**result, "action": action, "role": role, "stage": stage, **(extra or {})}
        if result.get("code") == "focus_lost":
            self.note_focus_lost()
        status = "uncertain" if result["status"] == "uncertain" else "finished"
        if "observation" in result:
            # Avant l'enregistrement du résultat. Une erreur ici survient **après** l'entrée (effet possible) :
            # elle rend la requête ``uncertain`` (réconciliable, aucun renvoi), jamais un refus (invariants 3 et 4).
            try:
                self.memory.remember(self.world, self.engine.latest, self.source, dimension=self.dimension)
            except FocusLost:
                raise
            except Exception as error:  # noqa: BLE001
                result = {**result, "status": "uncertain", "code": "effect_unverified",
                          "reason": f"Observation non enregistrée après l'entrée, effet non prouvé "
                                    f"({type(error).__name__}: {error}). Relire l'état sans rien renvoyer."}
                status = "uncertain"
        failure = self.block_facts_of(result, request_id) if result.get("status") == "confirmed" else None
        failure = self.invalidate_block_facts(action, result) or failure
        if failure is not None:  # clé additive, absente sans erreur : la réponse reste celle d'avant
            result = {**result, "block_map_error": failure}
        self.sync_walked_blocks()
        return self.memory.finish(*self.scope, request_id, result, status=status, reconcile=reconcile)

    def execute(self, request_id, action, observation):
        return self.direct_action(request_id, action, observation, {"op": "execute"})

    def mission_execute(self, mission_id, request_id, action, observation):
        self.mission(mission_id)
        return self.direct_action(request_id, action, observation, {
            "op": "mission_execute", "mission_id": mission_id,
        })

    def direct_action(self, request_id, action, observation, operation):
        action = action_spec(action)
        request = {**operation, "action": action, "observation": observation}
        previous = self.replay(request_id, request)
        if previous is not None:
            return previous
        before = self.engine.latest
        if (before is None or not isinstance(observation, dict) or type(observation.get("tick")) is not int
                or observation != {"session_id": before.session_id, "tick": before.tick}):
            raise Uncertain("Une référence à la dernière observation est requise.")
        return self.chain_collect(request_id, request, self.perform(request_id, request, before, action))

    def request_status(self, request_id, summary=False):
        summary = summary_flag(summary)
        record = self.memory.get(*self.scope, request_id)
        if record is None:
            raise Uncertain("Requête inconnue dans ce monde et cette dimension.")
        record = self.with_live_progress(record)  # sous-mission en cours : phase et délai restant, sans lecture du jeu
        return without_geometry(condensed_request(record, self.memory.wall_clock())) if summary else record

    def request_reconcile(self, request_id):
        with self.memory.exclusive_effect():
            record = self.request_status(request_id)
            if record["status"] in ("finished", "abandoned", *SUB_MISSION_STATES):
                return record  # une attente abandonnée par le joueur n'est jamais rouverte : effet inconnu
            proof = record["prepared"]
            if proof is None:
                return self.finish(request_id, {"status": "refused", "reason": "Aucun envoi préparé."},
                                   None, None, reconcile=True)
            config = json.loads(json.dumps(asdict(self.engine.config)))
            if proof.get("config") != config:
                raise Uncertain("La configuration enregistrée avant l’action est indisponible ou a changé.")
            if self.engine.pending is not None:
                result = self.engine.reconcile()
                if result["status"] == "uncertain" and record["status"] == "uncertain":
                    return record
            else:
                result = self.verify_persisted_effect(proof)
            kept = (record["result"] or {}).get("local_agent")  # la décision locale reste attachée à la requête
            return self.finish(request_id, result, proof["action"], proof["role"], proof.get("stage", 0),
                               reconcile=True, extra={"local_agent": kept} if kept is not None else None)

    def verify_persisted_effect(self, proof):
        """Relit l'effet d'une requête dont la session d'émission n'est plus là, sans aucune entrée.

        Même session : un tick ultérieur est exigé. **Autre session** (processus terminé, session redémarrée) : les
        ticks ne sont plus comparables ; l'effet n'est reconnu que si la fenêtre de jeu est la même (titre, pid,
        hwnd), si le monde et la dimension de la session sont les mêmes (portée de la requête, configuration
        enregistrée et dimension lue) et si la lecture fraîche **montre l'effet attendu** par la même vérification que
        dans la session d'origine (``verify_observed``) contre l'observation de référence persistée. Toute autre issue
        maintient l'attente : l'**absence** d'effet n'est jamais conclue depuis une autre session (un coffre a pu être
        ouvert puis refermé, une entrée a pu être émise sans trace), seul un effet prouvé présent libère l'attente."""
        stored = proof["before"]
        if (proof.get("action") or {}).get("name") in INTERNAL_RULES:
            raise Uncertain("Le lot d'une capacité interne (craft, smelt, collect) ne se prouve pas depuis une autre "
                            "session : l'attente est maintenue ; relire le four ou l'inventaire par une nouvelle "
                            "sous-mission, ou abandon par le joueur.")
        live = self.engine.backend.observe()
        if (not isinstance(live, Observation) or not isinstance(live.session_id, str) or not live.session_id
                or type(live.tick) is not int or not 0 <= monotonic() - live.captured_at <= MAX_AGE):
            raise Uncertain("Une lecture fraîche d’un tick ultérieur de la même session est requise.")
        foreign = live.session_id != stored["session_id"]
        if not foreign and live.tick <= stored["tick"]:
            raise Uncertain("Une lecture fraîche d’un tick ultérieur de la même session est requise.")
        if not in_scope(live.reading, self.dimension) or not in_scope(stored["reading"], self.dimension):
            raise Uncertain("L’observation concerne une autre dimension que celle de la requête en attente.")
        if foreign:
            self.require_same_connection(stored["metadata"], live.metadata)
        reading = dict(stored["reading"])
        for field in ("position", "target"):
            if reading[field] is not None:
                reading[field] = tuple(reading[field])
        metadata = stored["metadata"]
        if metadata is not None:  # le JSON a remplacé les tuples par des listes
            metadata = dict(metadata)
            for field in ("target_chest_partner", "open_chest_partner"):
                if metadata.get(field) is not None:
                    metadata[field] = tuple(metadata[field])
            if metadata.get("menu_slot_centers") is not None:
                metadata["menu_slot_centers"] = tuple(tuple(point) for point in metadata["menu_slot_centers"])
        before = Observation(
            stored["session_id"], stored["tick"], Reading(**reading), 0,
            size=tuple(stored["size"]), target_type=stored["target_type"],
            open_chest=tuple(stored["open_chest"]) if stored["open_chest"] is not None else None,
            chest_slots=stored["chest_slots"], player_slots=stored["player_slots"],
            cursor_empty=bool(stored["cursor_empty"]), metadata=metadata,
        )
        action = dict(proof["planned"])
        for field in ("keys", "buttons", "delta", "point", "target"):
            if action[field] is not None:
                action[field] = tuple(action[field])
        try:
            verify_observed(self.engine.config, before, live, Action(**action))
        except Uncertain as error:
            if not foreign:
                raise
            raise Uncertain(
                f"Réconciliation depuis une autre session : effet attendu non prouvé ({error}) ; l’absence d’effet "
                "ne peut pas être conclue depuis une autre session, l’attente est maintenue."
            ) from error
        self.memory.remember(self.world, live, self.source, dimension=self.dimension)
        self.engine.latest = live
        return {"status": "confirmed", "observation": live.public()}

    @staticmethod
    def require_same_connection(stored, live):
        """Contexte de connexion identique pour une réconciliation entre sessions : même fenêtre de jeu (titre, pid et
        hwnd présents et égaux) et même mode (``integrated`` quand il est publié). Sans ces métadonnées (simulation),
        rien ne rattache la nouvelle session à l'ancienne : l'attente est maintenue."""
        keys = ("window", "pid", "hwnd")
        stored, live = stored or {}, live or {}
        if (any(stored.get(key) in (None, "") or live.get(key) != stored.get(key) for key in keys)
                or stored.get("integrated") != live.get("integrated")):
            raise Uncertain("La fenêtre ou la connexion de jeu n’est pas établie comme identique à celle de la "
                            "requête en attente : l’attente est maintenue.")

    def mission_advance(self, mission_id, request_id):
        request = {"op": "mission_advance", "mission_id": mission_id}
        previous = self.replay(request_id, request)
        if previous is not None:
            return previous
        records, plan, last_action, progress = self.progress(mission_id)
        transfer = plan["mission"]["transfer"]
        if transfer is None:
            raise Uncertain("La manageuse doit définir un transfert vérifiable ou déléguer une action.")
        if progress["status"] == "confirmed":
            return self.mission_status(mission_id)
        stage_index, stage = next((index, stage) for index, stage in enumerate(progress["objectives"])
                                  if stage["status"] != "confirmed")
        entry = transfer_entries(transfer)[stage_index]
        source, destination, item, quantity = validate_mission(self.engine.config, entry)
        missing = sorted(set(Simulation.capabilities) - {cap["name"] for cap in self.engine.capabilities()})
        if missing:
            return {**progress, "status": "refused", "missing_capabilities": missing}
        if progress["pending_request_id"]:
            raise Uncertain("La requête en attente doit être réconciliée.")
        before = self.observe()
        reading = before.reading
        if last_action is not None:
            evidence = last_action["result"]["observation"]
            if (evidence["session_id"] != before.session_id
                    or counts(evidence["player_slots"]) != counts(before.player_slots)):
                raise Uncertain("La session ou l’inventaire a changé depuis le transfert confirmé.")
        taken = stage["taken_confirmed"]
        deposited = stage["deposited_confirmed"]
        role = None
        result = None
        if reading.screen == "lit":
            name, args = None, {}
            result = {"status": "paused", "reason": "Attendre le réveil."}
        elif reading.phase == "nuit":
            name, args = ("close", {}) if reading.screen == "coffre" else approach(
                before, self.engine.config.bed, "bed",
            )
        elif deposited == quantity:
            role = "cleanup"
            name, args = ("close", {}) if reading.screen == "coffre" else (None, {})
            if name is None:
                if reading.screen != "jeu":
                    raise Uncertain("Quitter l’interface avant de terminer la mission.")
                result = {"status": "confirmed", "observation": before.public()}
        else:
            taking = taken == 0
            chest = source if taking else destination
            if reading.screen == "jeu":
                name, args = approach(before, chest, "chest")
            elif before.open_chest != chest:
                name, args = "close", {}
            else:
                role = "take" if taking else "deposit"
                name, args = "transfer_exact", {"direction": role, "item": item, "quantity": quantity}
        action = {"name": name, "args": args} if name else None
        return self.perform(request_id, request, before, action, role=role, stage=stage_index,
                            journal=records, result=result)

    MAX_STEPS = 8  # étapes d'une sous-mission déléguée
    # Essais de l'agent local par étape quand l'action échoue de façon **prouvée** (``failed`` / ``action_failed`` :
    # bloc intact après l'appui) : il réessaie ou change d'approche avant que la manageuse n'en entende parler.
    MAX_LOCAL_ATTEMPTS = 3  # à qualifier

    def chain_collect(self, request_id, request, record):
        """``break_block`` avec ``collect`` vrai (ajout additif v1, 2026-12-18) : après un cassage **confirmé**,
        enchaîne le but ``collect_drops`` comme **étape suivante distincte** (sous-mission asynchrone ``<id>+collect``,
        sa propre observation et sa propre preuve par l'inventaire). Rend ``record`` avec le champ additif ``collect``
        (``status`` ``in_progress`` et suivi par ``request_status``, ou ``not_started`` et son motif) ; ``record`` tel
        quel sans ``collect``. Jamais d'entrée ici : seul le but, ensuite, agit. Un rejeu ne rechaîne rien (la réponse
        est relue). Hors mission (``execute`` direct), le ramassage est lancé de même, sans mission (décision du joueur
        du 2026-12-18 : le refus ``mission_required`` est retiré)."""
        result = record.get("result") if isinstance(record, dict) else None
        action = (result or {}).get("action") or {}
        if action.get("name") != "break_block" or (action.get("args") or {}).get("collect") is not True:
            return record
        mission_id = request.get("mission_id")
        if result.get("status") != "confirmed":
            return {**record, "collect": {"status": "not_started", "reason": "break_not_confirmed"}}
        try:
            goal = request_from_break(result.get("break"))
        except Uncertain as error:
            return {**record, "collect": {"status": "not_started", "reason": str(error)}}
        collect_id = f"{request_id}+collect"
        try:
            started = self.delegate_goal(mission_id, collect_id, f"Ramasser les objets du bloc cassé ({request_id}).",
                                         goal)
        except Uncertain as error:
            return {**record, "collect": {"status": "not_started", "reason": str(error),
                                          "code": getattr(error, "code", None), "goal": goal}}
        info = {key: started[key] for key in ("status", "request_id", "deadline_seconds", "next_poll_seconds")
                if key in started}
        return {**record, "collect": {**info, "goal": goal}}

    @staticmethod
    def delegated_choices(criteria):
        """Actions candidates d'une délégation : une action, ou ``{"any_of": [...]}`` (une à huit)."""
        if isinstance(criteria, dict) and criteria.keys() == {"any_of"}:
            choices = criteria["any_of"]
            if not isinstance(choices, list) or not 1 <= len(choices) <= 8:
                raise Uncertain("Déléguer entre une et huit actions candidates.")
        else:
            choices = [criteria]
        return [action_spec(choice) for choice in choices]

    def delegate(self, mission_id, request_id, objective, criteria):
        self.text_objective(objective)
        if isinstance(criteria, dict) and criteria.keys() == {"goal"}:  # ajout additif v1 (E8.5 lot 2) : asynchrone
            return self.delegate_goal(mission_id, request_id, objective, criteria["goal"])
        if self.active is not None:
            raise self.refusal("delegate")
        if isinstance(criteria, dict) and criteria.keys() == {"steps"}:
            return self.delegate_steps(mission_id, request_id, objective, criteria["steps"])
        choices = self.delegated_choices(criteria)
        request = {"op": "delegate", "mission_id": mission_id, "objective": objective,
                   "criteria": {"any_of": choices}}
        return self.delegate_one(mission_id, request_id, request,
                                 {"objective": objective, "permitted_actions": choices}, choices)

    def delegate_steps(self, mission_id, request_id, objective, steps):
        """Sous-mission déléguée (ajout additif du protocole v1) : jusqu'à ``MAX_STEPS`` étapes enchaînées dans un
        seul appel, chacune une délégation ordinaire (décision locale, lecture neuve, ``Engine.propose``, preuve
        d'effet) enregistrée sous ``<request_id>#<n>``. L'enchaînement s'arrête à la première étape non confirmée :
        aucune étape n'est retentée, un effet incertain reste à réconcilier par ``request_reconcile`` sur l'étape.
        Rejouer le même appel relit les étapes enregistrées sans rien renvoyer et ne poursuit qu'après une étape
        confirmée."""
        if not isinstance(steps, list) or not 1 <= len(steps) <= self.MAX_STEPS:
            raise Uncertain(f"Une sous-mission compte entre une et {self.MAX_STEPS} étapes.")
        if not isinstance(request_id, str) or len(request_id) > 124:
            raise Uncertain("Identifiant de sous-mission trop long (124 caractères au plus).")
        plans = [self.delegated_choices(step) for step in steps]
        self.mission(mission_id)
        if self.memory.get(*self.scope, request_id) is not None:
            raise Uncertain("Cet identifiant désigne déjà une autre requête.")
        plan = [{"any_of": choices} for choices in plans]
        requests = [(f"{request_id}#{index}", {
            "op": "delegate", "mission_id": mission_id, "objective": objective, "criteria": {"any_of": choices},
            "sub_mission": {"request_id": request_id, "step": index, "steps": plan},
        }) for index, choices in enumerate(plans, 1)]
        for step_id, request in requests:  # identifiant déjà pris par un autre plan : erreur du client, avant tout
            self.replay(step_id, request)
        results = []
        self._survival_steps = True  # garde-fous de survie (S5) avant chaque étape : lus par ``delegate_one``
        try:
            chained = self._run_steps(mission_id, objective, requests, plans, results)
        finally:
            self._survival_steps = False
        statuses = [step["status"] for step in results]
        if chained is not None and len(results) <= len(plans) and all(s == "confirmed" for s in statuses):
            status = "confirmed" if len(results) == len(plans) else "in_progress"
        else:
            status = ("confirmed" if len(results) == len(plans) and all(s == "confirmed" for s in statuses)
                      else "uncertain" if "uncertain" in statuses else "failed" if "failed" in statuses
                      else "refused")
        response = {"request_id": request_id, "mission_id": mission_id, "status": status,
                    "completed": statuses.count("confirmed"), "total": len(plans), "steps": results}
        if chained is not None:
            response["collect"] = chained
        stopped = results[-1] if results else {}
        if stopped.get("status") == "uncertain" and isinstance(stopped.get("damage"), dict):
            response["reason"] = "damage_taken"  # S6 (additif) : dégât pendant l'étape, effet à réconcilier
        elif stopped.get("code") in ("low_health", "low_food", "vitals_unknown"):
            response["reason"] = stopped["code"]  # S5 (additif) : garde-fou de survie avant l'étape, aucune entrée
        return response

    def _run_steps(self, mission_id, objective, requests, plans, results):
        """Boucle de ``delegate_steps`` : étapes enchaînées jusqu'à la première non confirmée ; ``results`` reçoit
        chaque étape. Rend le ramassage enchaîné en cours (``collect``) ou ``None``."""
        chained = None
        for index, ((step_id, request), choices) in enumerate(zip(requests, plans, strict=True), 1):
            payload = {"objective": objective, "step": index, "of": len(plans), "permitted_actions": choices}
            attempts, current_id = [], step_id
            try:
                record = self.delegate_one(mission_id, step_id, request, payload, choices)
                result = record.get("result") or {}
                # Échec prouvé (bloc intact) : rendu d'abord à l'agent local, qui réessaie ou change d'approche ; la
                # manageuse ne voit qu'un blocage final. Chaque essai est une requête durable distincte.
                # Barre pleine (``hotbar_full``, QB2) : l'agent local choisit la case à libérer et ``hold_item`` repart
                # avec ``free_slot`` (``hotbar_full_retry``) ; sans case sûre, le refus est rendu tel quel.
                while len(attempts) + 1 < self.MAX_LOCAL_ATTEMPTS:
                    failed = result.get("status") == "failed" and result.get("code") == "action_failed"
                    held = None if failed else self.hotbar_full_retry(result, attempts, objective)
                    if not failed and held is None:
                        break
                    attempts.append({"request_id": current_id, "reason": result.get("reason"),
                                     "break": result.get("break"), "place": result.get("place"),
                                     **({"free_slot": held["action"]["args"]["free_slot"]} if held else {})})
                    current_id = f"{step_id}~{len(attempts) + 1}"
                    retry = {**request, "attempt": len(attempts) + 1}
                    hint = {**payload, "attempt": len(attempts) + 1, "previous_attempt": attempts[-1]}
                    if held is not None:
                        record = self.delegate_hold(mission_id, current_id, retry, held)
                    else:
                        record = self.delegate_one(mission_id, current_id, retry, hint, choices)
                    result = record.get("result") or {}
            except Uncertain as error:  # refus avant toute entrée : rien n'est enregistré pour cette étape
                refusal = {"request_id": current_id, "status": "refused", "reason": str(error)}
                if attempts:
                    refusal["failed_attempts"] = attempts
                if getattr(error, "code", None) is not None:
                    refusal["code"] = error.code
                    if error.code == "focus_lost":
                        self.note_focus_lost()
                results.append(refusal)
                break
            step = {"request_id": current_id, "status": result.get("status", record.get("status")),
                    "reason": result.get("reason"), "action": result.get("action")}
            # ajouts v1 : présents seulement s'ils existent (``damage``, ``eat``, ``attack`` : survie)
            for key in ("code", "local_agent", "break", "place", "damage", "eat", "attack"):
                if result.get(key) is not None:
                    step[key] = result[key]
            if attempts:
                step["attempts"] = len(attempts) + 1
                step["failed_attempts"] = attempts
            if record.get("collect") is not None:
                step["collect"] = record["collect"]
            results.append(step)
            if record.get("status") != "finished" or result.get("status") != "confirmed":
                break
            if (record.get("collect") or {}).get("status") == "in_progress":  # le ramassage enchaîné agit seul d'abord
                chained = record["collect"]
                break
        return chained

    def hotbar_full_retry(self, result, attempts, objective=""):
        """Refus ``hotbar_full`` de ``hold_item`` (QB2) rendu à l'agent local : ``{"action", "local_agent"}`` de la
        relance ``hold_item`` avec ``free_slot``, ou ``None`` (pas de relance : autre refus, ``inventory_full``,
        contenu des cases illisible, aucune case candidate). Les candidates viennent du code (``free_slot_candidates`` :
        objet identifié, ni l'objet voulu, ni un outil quand l'étape vise un bloc, ni une case déjà essayée) ; le
        modèle local en choisit une (``decide``), et une réponse hors candidates, une erreur ou l'absence de modèle
        donnent le choix déterministe de ``default_free_slot``. Aucune lecture, aucune entrée."""
        action = result.get("action") or {}
        if result.get("status") != "refused" or action.get("name") != "hold_item":
            return None
        structured = result.get("hotbar")  # refus structuré (additif) ; sinon relecture du texte
        if isinstance(structured, dict) and isinstance(structured.get("slots"), list) and len(structured["slots"]) == 9:
            parsed = (structured.get("reason"), list(structured["slots"]))
        else:
            parsed = parse_hotbar_refusal(result.get("reason"))
        if parsed is None or parsed[0] != "hotbar_full":
            return None
        _, cells = parsed
        args = action.get("args") or {}
        tried = {attempt["free_slot"] for attempt in attempts if "free_slot" in attempt}
        candidates = free_slot_candidates(cells, item=args.get("item"), for_block=args.get("for_block"), tried=tried)
        if not candidates:
            return None
        chosen, source, decision, started = None, "rule", None, monotonic()
        if self.agent is not None:
            capability = {"name": "hold_item", "description": "Libérer une case de la barre pleine et tenir l'objet.",
                          "parameters": {"type": "object", "required": ["free_slot"], "additionalProperties": False,
                                         "properties": {"free_slot": {"type": "integer", "minimum": 0, "maximum": 8}}}}
            asked = {"objective": "Barre pleine : choisir la case à libérer (free_slot), son objet sera rangé dans "
                                  "l'inventaire. Ne choisir qu'une case candidate.",
                     "mission_objective": objective, "wanted": {key: args[key] for key in ("item", "for_block")
                                                                if key in args},
                     "hotbar": {str(index): cell for index, cell in enumerate(cells)}, "candidates": candidates}
            try:
                decision = self.agent.decide(asked, {"suspended": False}, [capability])
            except Exception:  # noqa: BLE001 - un modèle en panne laisse la règle déterministe, jamais un refus
                decision = None
            given = (decision or {}).get("args", {}).get("free_slot") if (decision or {}).get("kind") == "action" \
                else None
            if type(given) is int and given in candidates:
                chosen, source = given, "model"
        if chosen is None:
            chosen = default_free_slot(cells, candidates)
        local_agent = {"decision": {"kind": "action", "name": "hold_item", "args": {"free_slot": chosen}},
                       "source": source, "candidates": candidates, "inference_seconds": round(monotonic() - started, 3)}
        if source == "rule" and decision is not None:
            local_agent["model_answer"] = decision
        return {"action": {"name": "hold_item", "args": {**args, "free_slot": chosen}}, "local_agent": local_agent}

    def delegate_hold(self, mission_id, request_id, request, held):
        """Relance ``hold_item`` avec ``free_slot`` : comme ``delegate_one``, mais l'action est celle que le code a
        validée (``hotbar_full_retry``) ; capacité interne, jamais offerte à la manageuse. Même circuit : lecture
        neuve, ``Engine.propose``, preuve par l'observation distincte."""
        previous = self.replay(request_id, request)
        if previous is not None:
            return previous
        self.mission(mission_id)
        records = self.memory.list_requests(*self.scope, mission_id)
        if self.state()["suspended"]:
            raise Uncertain("La requête en attente doit être réconciliée.")
        before = self.engine.latest
        live = self.observe()
        if not same_evidence(before, live):
            raise Uncertain("L’état a changé pendant l’inférence.")
        return self.perform(request_id, request, live, held["action"], journal=records, internal=True,
                            extra={"local_agent": held["local_agent"]})

    def survival_guard(self, choices=None):
        """Garde-fou de survie (docs/monde-survie.md S5) sur la dernière observation du moteur : ``SurvivalBlocked``
        (code ``low_health`` ou ``low_food``) avant toute entrée ; valeurs inconnues : rien. Interrupteur QS2 actif
        (``require_vitals`` hors Paisible) : valeur inconnue ⇒ ``vitals_unknown`` (sous un menu, dernière lecture en
        vue de jeu récente), et une étape qui ne permet que ``close`` n'est jamais retenue (rendre la vue de jeu)."""
        limits = getattr(self.engine, "survival", None) or DEFAULT_SURVIVAL
        required = getattr(limits, "requires_vitals", False)
        memory = vitals_memory(self.engine) if required else None
        stop = survival_stop(self.engine.latest, limits, memory)
        if stop is None:
            return
        if required and choices and all(choice.get("name") == "close" for choice in choices):
            return
        raise SurvivalBlocked(stop)

    def delegate_one(self, mission_id, request_id, request, payload, choices):
        """Une délégation. Pendant les étapes d'une sous-mission (``delegate_steps``) : garde-fou de survie sur la
        lecture neuve, avant la décision locale et toute entrée."""
        previous = self.replay(request_id, request)
        if previous is not None:
            return previous
        self.mission(mission_id)
        if self.agent is None:
            raise Uncertain("Aucun agent local configuré.")
        records = self.memory.list_requests(*self.scope, mission_id)
        state = self.state()
        if state["suspended"]:
            raise Uncertain("La requête en attente doit être réconciliée.")
        if getattr(self, "_survival_steps", False):
            self.survival_guard(choices)
        before = self.engine.latest
        allowed = {choice["name"] for choice in choices}
        capabilities = [cap for cap in self.engine.capabilities() if cap["name"] in allowed]
        if {cap["name"] for cap in capabilities} != allowed:
            raise Uncertain("Une capacité requise n’est pas disponible.")
        state["memory"] = self.memory.query(self.world, before.reading.dimension, kind="place", limit=8)
        started = monotonic()
        decision = self.agent.decide(payload, state, capabilities)
        # Décision de l'agent local et durée d'inférence mesurée, conservées dans le résultat de la requête (ajout
        # v1, 2026-12-15 ; aucun changement de schéma, les anciennes requêtes n'ont simplement pas cette clé).
        local_agent = {"decision": decision, "inference_seconds": round(monotonic() - started, 3)}
        if decision.get("kind") == "no_decision":
            return self.perform(request_id, request, before, None, journal=records,
                                result={"status": "refused", "reason": decision["reason"]},
                                extra={"local_agent": local_agent})
        selected = next((choice for choice in choices if decision == {"kind": "action", **choice}), None)
        if selected is None:
            raise Uncertain("La décision locale ne correspond pas au critère de réussite.")
        live = self.observe()
        if not same_evidence(before, live):
            raise Uncertain("L’état a changé pendant l’inférence.")
        record = self.perform(request_id, request, live, selected, journal=records,
                              extra={"local_agent": local_agent})
        return self.chain_collect(request_id, request, record)

    def dispatch(self, operation, args):
        if operation == "memory":
            filters = args["filters"]
            if not isinstance(filters, dict) or filters.keys() - {"kind", "session_id", "max_age", "limit", "history"}:
                raise Uncertain("Filtres de mémoire inconnus.")
            return {"facts": self.memory.query(self.world, args["dimension"], **filters)}
        try:
            return getattr(self, operation)(**args)
        except FocusLost:
            self.note_focus_lost()
            raise
