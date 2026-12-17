"""Provider-independent suggestions for one objective and one observation."""

import hashlib
import json
import math
import re
import time
from dataclasses import dataclass, replace
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from typing import Literal, Protocol, TypedDict
from urllib.parse import urlsplit


class InferenceError(ValueError):
    """The local provider could not produce a usable decision."""


class InferenceTimeout(InferenceError):
    """The local provider exceeded its time budget."""


class InvalidResponse(InferenceError):
    """The provider answered, but not with a complete and valid structured reply."""


class ActionDecision(TypedDict):
    kind: Literal["action"]
    name: str
    args: dict


class NoDecision(TypedDict):
    kind: Literal["no_decision"]
    reason: str


class ChoiceMade(TypedDict):
    kind: Literal["choice"]
    option: str
    reason: str


class NoChoice(TypedDict):
    kind: Literal["no_choice"]
    code: Literal["invalid_request", "timeout", "service_error", "invalid_response"]
    reason: str


class LocalAgent(Protocol):
    def decide(self, objective: dict | str, state: dict,
               capabilities: list[dict]) -> ActionDecision | NoDecision:
        """Return one suggestion for the caller to validate against the session."""

    def choose(self, choice: dict, objective: str, context: dict) -> ChoiceMade | NoChoice:
        """Pick exactly one listed option of a goal choice, or report that no valid choice was made.

        Never falls back to a default option: the caller decides what an unanswered choice means."""

    def profile_report(self) -> dict:
        """Describe the configured model and the basis of its delegation limits."""


MAX_RESPONSE_BYTES = 1024 * 1024
SYSTEM_PROMPT = (
    "Traite uniquement l'objectif fourni et propose au plus une action. "
    "Utilise exactement un nom et les arguments du catalogue. "
    "Choisis la prochaine action réalisable qui fait progresser vers le résultat, "
    "y compris si elle prépare une action ultérieure. "
    "Les coordonnées explicites dans l'objectif désignent le bloc voulu. Une cible actuelle absente "
    "ou différente permet encore de proposer une visée si le bloc voulu est à portée. "
    "Fonde la décision sur l'objectif et l'état fournis et n'invente aucune lecture. "
    "Réponds avec un objet JSON kind=action, name et args, ou "
    "kind=no_decision et reason si aucune action ne convient."
)
PROMPT_DIGEST = hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()
CHOICE_SYSTEM_PROMPT = (
    "Tu tranches un seul choix pour le joueur parmi les options listées. "
    "Écris d'abord dans « reason » un motif court qui cite la préférence du joueur s'il en exprime une, "
    "puis l'identifiant exact de l'option retenue dans « option ». "
    "Règle prioritaire : si l'objectif du joueur exprime une préférence ou une interdiction "
    "(matériau, essence de bois, combustible à utiliser ou à garder, dormir ou ne pas dormir), "
    "choisis l'option qui la respecte, même si les données des options (perte, compte, verdict, conseil) "
    "suggèrent autre chose. Garder un objet pour plus tard veut dire ne pas le choisir ; "
    "« ne dors pas » veut dire continuer. "
    "Sans préférence, choisis une option valide en t'appuyant sur ces données. "
    "N'invente aucune option et ne propose rien d'autre."
)
CHOICE_PROMPT_DIGEST = hashlib.sha256(CHOICE_SYSTEM_PROMPT.encode("utf-8")).hexdigest()
CHOICE_KINDS = ("fuel", "variant", "sleep_or_continue")
MAX_CHOICE_OBJECTIVE = 2000
MAX_TIMEOUT_SECONDS = 600


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InferenceError("Clé JSON dupliquée.")
        result[key] = value
    return result


def _json_object(data):
    try:
        obj = json.loads(data, object_pairs_hook=_unique_pairs)
        json.dumps(obj, allow_nan=False)
    except (ValueError, RecursionError, UnicodeError) as exc:
        raise InferenceError("Objet JSON d’inférence invalide.") from exc
    if not isinstance(obj, dict):
        raise InferenceError("Objet JSON d’inférence attendu.")
    return obj


def _decision_schema(capabilities):
    choices = [{
        "type": "object",
        "properties": {
            "kind": {"const": "no_decision"},
            "reason": {"type": "string", "minLength": 1, "maxLength": 240},
        },
        "required": ["kind", "reason"],
        "additionalProperties": False,
    }]
    for name, parameters in capabilities.items():
        choices.append({
            "type": "object",
            "properties": {"kind": {"const": "action"}, "name": {"const": name}, "args": parameters},
            "required": ["kind", "name", "args"],
            "additionalProperties": False,
        })
    return {"oneOf": choices}


def _arguments_match(arguments, schema):
    """Check the object and primitive constraints used by the action catalogue."""
    constraints = schema.get("properties", {})
    if not set(schema.get("required", ())).issubset(arguments):
        return False
    for key, value in arguments.items():
        spec = constraints.get(key)
        if spec is None:
            if schema.get("additionalProperties") is False:
                return False
            continue
        kind = spec.get("type")
        if kind == "integer" and (type(value) is not int
                                  or not spec.get("minimum", -math.inf) <= value <= spec.get("maximum", math.inf)):
            return False
        if kind == "string" and (not isinstance(value, str)
                                 or "pattern" in spec and not re.fullmatch(spec["pattern"], value)
                                 or "enum" in spec and value not in spec["enum"]):
            return False
        if kind == "array" and (not isinstance(value, list)
                                or not spec.get("minItems", 0) <= len(value) <= spec.get("maxItems", math.inf)
                                or spec.get("items", {}).get("type") == "integer"
                                and any(type(element) is not int for element in value)):
            return False
    return True


def _validated_decision(decision, capabilities):
    kind = decision.get("kind")
    name = decision.get("name")
    if (kind == "action" and decision.keys() == {"kind", "name", "args"}
            and isinstance(name, str) and name in capabilities and isinstance(decision["args"], dict)
            and _arguments_match(decision["args"], capabilities[name])):
        return decision
    if (kind == "no_decision" and decision.keys() == {"kind", "reason"}
            and isinstance(decision["reason"], str)
            and 0 < len(decision["reason"].strip()) <= 240):
        return decision
    raise InferenceError("La décision renvoyée ne correspond pas au catalogue ou au format attendu.")


def no_choice(code, reason):
    """Explicit « no choice » result: the caller never receives a default option."""
    return {"kind": "no_choice", "code": code, "reason": reason}


def choice_option_ids(choice):
    """Identifiers of the options of a goal choice (``fuel``: the item, ``variant`` and ``sleep_or_continue``: the
    option itself). Raises ``InferenceError`` when the choice does not have the shape produced by ``goals.py``."""
    if not isinstance(choice, dict) or choice.get("kind") not in CHOICE_KINDS:
        raise InferenceError("Sorte de choix inconnue.")
    options = choice.get("options")
    if not isinstance(options, list) or len(options) < 2:
        raise InferenceError("Un choix exige au moins deux options.")
    if choice["kind"] == "fuel":
        if not all(isinstance(option, dict) for option in options):
            raise InferenceError("Option de combustible illisible.")
        identifiers = [option.get("item") for option in options]
    else:
        identifiers = list(options)
    if (not all(isinstance(item, str) and item.strip() for item in identifiers)
            or len(set(identifiers)) != len(identifiers)):
        raise InferenceError("Les options doivent avoir des identifiants distincts.")
    return identifiers


def validated_choice(reply, identifiers):
    """The reply of a model as ``ChoiceMade``; ``InvalidResponse`` unless it names one listed option and a reason."""
    if not isinstance(reply, dict) or reply.keys() != {"option", "reason"}:
        raise InvalidResponse("Le choix renvoyé n'a pas le format attendu.")
    option, reason = reply["option"], reply["reason"]
    if not isinstance(option, str) or option not in identifiers:
        raise InvalidResponse("L'option renvoyée ne fait pas partie de la liste.")
    if not isinstance(reason, str) or not 0 < len(reason.strip()) <= 240:
        raise InvalidResponse("Le motif du choix est absent ou trop long.")
    return {"kind": "choice", "option": option, "reason": reason}


def _choice_schema(identifiers):
    return {"type": "object",
            # « reason » précède « option » : le modèle énonce la préférence avant de choisir.
            "properties": {"reason": {"type": "string", "minLength": 1, "maxLength": 240},
                           "option": {"enum": list(identifiers)}},
            "required": ["reason", "option"], "additionalProperties": False}


@dataclass(frozen=True)
class OllamaAgent:
    host: str
    port: int
    model: str
    hardware: Literal["cpu", "gpu_limited", "gpu_large"]
    timeout_seconds: float
    context_tokens: int
    max_output_tokens: int
    think: bool | None = None
    profile_name: str | None = None
    qualification: dict | None = None
    choice_timeout_seconds: float | None = None

    def _request(self, method, path, deadline, payload=None):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise InferenceTimeout("Délai Ollama dépassé.")
        connection = HTTPConnection(self.host, self.port, timeout=remaining)
        try:
            body = json.dumps(payload, allow_nan=False).encode("utf-8") if payload is not None else None
            connection.request(method, path, body=body, headers={"Content-Type": "application/json"})
            with connection.getresponse() as response:
                if response.status != 200:
                    raise InferenceError(f"Ollama a refusé la requête {path} (HTTP {response.status}).")
                raw = response.read(MAX_RESPONSE_BYTES + 1)
            if time.monotonic() >= deadline:
                raise InferenceTimeout("Délai Ollama dépassé.")
            if len(raw) > MAX_RESPONSE_BYTES:
                raise InferenceError("Réponse Ollama trop volumineuse.")
            return _json_object(raw)
        except TimeoutError as exc:
            raise InferenceTimeout("Délai Ollama dépassé.") from exc
        except (OSError, HTTPException) as exc:
            raise InferenceError("Connexion au service Ollama local impossible.") from exc
        finally:
            connection.close()

    def decide(self, objective: dict | str, state: dict,
               capabilities: list[dict]) -> ActionDecision | NoDecision:
        if not (isinstance(objective, dict) and objective
                or isinstance(objective, str) and objective.strip()):
            raise InferenceError("Un objectif court est requis.")
        if not isinstance(state, dict) or not isinstance(capabilities, list):
            raise InferenceError("L’état et le catalogue doivent être des données JSON.")
        if state.get("suspended") is True:
            return {"kind": "no_decision", "reason": "La session attend la réconciliation d’un effet."}
        parameters = {}
        for capability in capabilities:
            if not isinstance(capability, dict):
                raise InferenceError("Capacité illisible dans le catalogue.")
            name, schema = capability.get("name"), capability.get("parameters")
            if not isinstance(name, str) or not name or name in parameters or not isinstance(schema, dict):
                raise InferenceError("Nom ou paramètres de capacité invalides dans le catalogue.")
            parameters[name] = schema
        if not parameters:
            return {"kind": "no_decision", "reason": "Aucune capacité disponible."}
        try:
            prompt = json.dumps({"objective": objective, "state": state, "capabilities": capabilities},
                                ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        except (TypeError, ValueError, RecursionError) as exc:
            raise InferenceError("Objectif, état ou catalogue illisible.") from exc

        deadline = time.monotonic() + self.timeout_seconds
        if self._model_entry("/api/tags", deadline) is None:
            raise InferenceError(f"Modèle local absent du service Ollama ({self.model}).")
        options = {"num_ctx": self.context_tokens, "num_predict": self.max_output_tokens, "temperature": 0}
        if self.hardware == "cpu":
            options["num_gpu"] = 0
        payload = {
            "model": self.model,
            "stream": False,
            "format": _decision_schema(parameters),
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "options": options,
        }
        if self.think is not None:
            payload["think"] = self.think
        response = self._request("POST", "/api/chat", deadline, payload)
        message = response.get("message")
        if (response.get("done") is not True or response.get("done_reason") not in (None, "stop")
                or response.get("remote_model") or response.get("remote_host")
                or not isinstance(message, dict) or message.get("tool_calls")
                or not isinstance(message.get("content"), str)):
            raise InferenceError("Réponse Ollama locale, complète et structurée attendue.")
        return _validated_decision(_json_object(message["content"]), parameters)

    def choose(self, choice: dict, objective: str, context: dict | None = None, *,
               timeout_seconds: float | None = None) -> ChoiceMade | NoChoice:
        """Ask the model for one option of ``choice``. The answer is checked against the listed options; an invalid
        answer, a timeout or a service error is a ``no_choice`` result with its code, never a default option."""
        try:
            identifiers = choice_option_ids(choice)
            if (not isinstance(objective, str) or not objective.strip()
                    or len(objective) > MAX_CHOICE_OBJECTIVE):
                raise InferenceError("Un objectif court est requis.")
            context = {} if context is None else context
            if not isinstance(context, dict):
                raise InferenceError("Le contexte doit être un objet JSON.")
            timeout = (timeout_seconds if timeout_seconds is not None
                       else self.choice_timeout_seconds or self.timeout_seconds)
            if (type(timeout) not in (int, float) or not math.isfinite(timeout)
                    or not 0 < timeout <= MAX_TIMEOUT_SECONDS):
                raise InferenceError("Délai de choix invalide.")
            prompt = json.dumps({"objective": objective, "choice": choice, "context": context},
                                ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        except InferenceError as exc:
            return no_choice("invalid_request", str(exc))
        except (TypeError, ValueError, RecursionError):
            return no_choice("invalid_request", "Choix, objectif ou contexte illisible.")

        try:
            deadline = time.monotonic() + timeout
            if self._model_entry("/api/tags", deadline) is None:
                raise InferenceError(f"Modèle local absent du service Ollama ({self.model}).")
            options = {"num_ctx": self.context_tokens, "num_predict": self.max_output_tokens, "temperature": 0}
            if self.hardware == "cpu":
                options["num_gpu"] = 0
            payload = {"model": self.model, "stream": False, "format": _choice_schema(identifiers),
                       "messages": [{"role": "system", "content": CHOICE_SYSTEM_PROMPT},
                                    {"role": "user", "content": prompt}],
                       "options": options}
            if self.think is not None:
                payload["think"] = self.think
            response = self._request("POST", "/api/chat", deadline, payload)
            message = response.get("message")
            if (response.get("done") is not True or response.get("done_reason") not in (None, "stop")
                    or response.get("remote_model") or response.get("remote_host")
                    or not isinstance(message, dict) or message.get("tool_calls")
                    or not isinstance(message.get("content"), str)):
                raise InvalidResponse("Réponse Ollama locale, complète et structurée attendue.")
            try:
                reply = _json_object(message["content"])
            except InferenceError as exc:
                raise InvalidResponse(str(exc)) from exc
            return validated_choice(reply, identifiers)
        except InferenceTimeout as exc:
            return no_choice("timeout", str(exc))
        except InvalidResponse as exc:
            return no_choice("invalid_response", str(exc))
        except InferenceError as exc:
            return no_choice("service_error", str(exc))

    def _model_entry(self, path, deadline):
        models = self._request("GET", path, deadline).get("models")
        if not isinstance(models, list):
            raise InferenceError("Liste des modèles Ollama illisible.")
        return next((entry for entry in models
                     if isinstance(entry, dict) and self.model in (entry.get("name"), entry.get("model"))
                     and not (entry.get("remote_model") or entry.get("remote_host"))), None)

    def installed_model(self, *, pull=False):
        """Return the versioned model identity and optionally provision missing weights."""
        deadline = time.monotonic() + min(self.timeout_seconds, 5)
        entry = self._model_entry("/api/tags", deadline)
        if entry is None and pull:
            result = self._request("POST", "/api/pull", time.monotonic() + 1800,
                                   {"model": self.model, "stream": False})
            if result.get("status") != "success":
                raise InferenceError("Le téléchargement du modèle n’a pas abouti.")
            deadline = time.monotonic() + min(self.timeout_seconds, 5)
            entry = self._model_entry("/api/tags", deadline)
        if entry is None:
            raise InferenceError(f"Modèle local absent du service Ollama ({self.model}).")
        version = self._request("GET", "/api/version", deadline).get("version")
        digest = entry.get("digest")
        if not isinstance(version, str) or not version or not isinstance(digest, str) or not digest:
            raise InferenceError("L’identité du moteur ou des poids Ollama est indisponible.")
        return {"version": version, "digest": digest, "weights_bytes": entry.get("size")}

    def loaded_model(self):
        entry = self._model_entry("/api/ps", time.monotonic() + min(self.timeout_seconds, 5))
        if entry is None:
            return None
        return {key: entry.get(key) for key in ("size", "size_vram", "context_length")}

    def operational_settings(self):
        """Fields that invalidate a saved qualification when changed."""
        host = f"[{self.host}]" if ":" in self.host else self.host
        return {"engine": "ollama", "endpoint": f"http://{host}:{self.port}", "model": self.model,
                "hardware": self.hardware, "think": self.think, "context_tokens": self.context_tokens,
                "max_output_tokens": self.max_output_tokens, "timeout_seconds": self.timeout_seconds}

    def profile_report(self):
        settings = self.operational_settings()
        evidence = self.qualification
        status = "unmeasured"
        reason = None
        suites = []
        if evidence is not None:
            status = "stale"
            if evidence.get("settings") != settings:
                reason = "Les réglages du profil ont changé depuis la mesure."
            elif evidence.get("prompt_digest") != PROMPT_DIGEST:
                reason = "Les consignes d’inférence ont changé depuis la mesure."
            else:
                try:
                    same_identity = self.installed_model() == evidence.get("identity")
                except InferenceError as exc:
                    status, reason = "unavailable", str(exc)
                else:
                    if same_identity:
                        status = "measured"
                        suites = evidence["probes"]["qualified"]
                    else:
                        reason = "Le moteur ou les poids ont changé depuis la mesure."
        can_act = any(case != "abstain" for case in suites)
        choice_kinds = []
        if status == "measured":
            choice_kinds = measured_choice_kinds(evidence, settings)
        report = {"profile": self.profile_name, **settings,
                  "qualification": {"status": status, "evidence": evidence},
                  "recommended_granularity": {
                      "max_verified_objectives": int(bool(suites)),
                      "max_verified_actions_per_objective": int(can_act),
                      "qualified_cases": suites,
                      "choice_kinds": choice_kinds,
                      "choice_basis": "isolated_simulation_with_weights" if choice_kinds else "no_current_measurement",
                      "basis": "isolated_simulation_with_weights" if status == "measured" else "no_current_measurement",
                      "planning_default": "one_next_action_with_explicit_success_criterion",
                  }}
        if reason is not None:
            report["qualification"]["reason"] = reason
        return report


def measured_choice_kinds(evidence, settings):
    """Kinds of goal choices qualified by the ``choices`` section of a measured profile. A profile without the section,
    or whose section was measured with other settings, instructions or weights, qualifies no kind."""
    section = evidence.get("choices") if isinstance(evidence, dict) else None
    if (not isinstance(section, dict) or section.get("settings") != settings
            or section.get("prompt_digest") != CHOICE_PROMPT_DIGEST
            or section.get("identity") != evidence.get("identity")):
        return []
    kinds = section.get("qualified")
    if not isinstance(kinds, list):
        return []
    return [kind for kind in CHOICE_KINDS if kind in kinds]


def _ollama_agent(settings):
    endpoint = settings.get("endpoint", "http://127.0.0.1:11434")
    if not isinstance(endpoint, str):
        raise InferenceError("Adresse Ollama invalide.")
    try:
        address = urlsplit(endpoint)
        port = address.port
    except ValueError as exc:
        raise InferenceError("Adresse Ollama invalide.") from exc
    if (address.scheme != "http" or address.hostname not in {"127.0.0.1", "::1"}
            or address.path not in ("", "/") or address.username is not None
            or address.query or address.fragment or port == 0):
        raise InferenceError("Un service Ollama HTTP sur 127.0.0.1 ou ::1 est requis.")
    model = settings.get("model")
    hardware = settings.get("hardware")
    timeout = settings.get("timeout_seconds")
    context = settings.get("context_tokens")
    output = settings.get("max_output_tokens")
    think = settings.get("think")
    choice_timeout = settings.get("choice_timeout_seconds")
    if (not isinstance(model, str) or not model or any(char.isspace() for char in model)
            or model.lower().endswith((":cloud", "-cloud"))
            or hardware not in ("cpu", "gpu_limited", "gpu_large")
            or type(timeout) not in (int, float) or not 0 < timeout <= 600 or not math.isfinite(timeout)
            or type(context) is not int or not 512 <= context <= 262144
            or type(output) is not int or not 32 <= output <= min(1024, context // 4)
            or think is not None and type(think) is not bool
            or choice_timeout is not None and (type(choice_timeout) not in (int, float)
                                               or not 0 < choice_timeout <= MAX_TIMEOUT_SECONDS
                                               or not math.isfinite(choice_timeout))):
        raise InferenceError("Modèle local, profil matériel ou limites d’inférence invalides.")
    return OllamaAgent(address.hostname, port or 11434, model, hardware, timeout, context, output, think,
                       choice_timeout_seconds=choice_timeout)


def read_profiles(path):
    data = _json_object(Path(path).read_text(encoding="utf-8-sig"))
    if type(data.get("version")) is not int or data["version"] != 1:
        raise InferenceError("Version de configuration d’inférence attendue : 1.")
    if not isinstance(data.get("profiles"), dict):
        raise InferenceError("Aucun profil d’inférence lisible.")
    return data


def make_agent(settings, profile=None, *, engines=None) -> LocalAgent:
    """Create a provider using the same decision contract for every engine."""
    factory = {"ollama": _ollama_agent, **(engines or {})}.get(str(settings.get("engine")))
    if factory is None:
        raise InferenceError("Moteur d’inférence non disponible.")
    agent = factory(settings)
    if isinstance(agent, OllamaAgent):
        evidence = settings.get("qualification")
        if evidence is not None and (
            not isinstance(evidence, dict) or evidence.get("version") != 1
            or not isinstance(evidence.get("probes"), dict)
            or not isinstance(evidence["probes"].get("qualified"), list)
            or not all(isinstance(case, str) for case in evidence["probes"]["qualified"])
        ):
            raise InferenceError("Rapport de qualification du profil invalide.")
        return replace(agent, profile_name=profile, qualification=evidence)
    return agent


def load_agent(path, profile=None, *, engines=None) -> LocalAgent:
    """Read an inference profile independently of the world configuration."""
    data = read_profiles(path)
    if profile is None:
        profile = data.get("default_profile")
    settings = data["profiles"].get(profile) if isinstance(profile, str) else None
    if not isinstance(settings, dict):
        raise InferenceError("Profil d’inférence introuvable.")
    return make_agent(settings, profile, engines=engines)
