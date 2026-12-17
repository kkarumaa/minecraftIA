"""Cas de qualification des choix de buts confiés au modèle local, et mesure en simulation.

Les trois sortes de choix sont celles que ``goals.py`` expose avec ``choice_unqualified`` : ``fuel`` (``plan_smelt``),
``variant`` (``find_choices``) et ``sleep_or_continue`` (``night_choice``). Les choix de combustible et de sommeil sont
construits avec les fonctions réelles (``fuel_options``, ``night_choice``) ; le choix de variante reproduit la forme de
``find_choices``. Les sondes tournent sans Minecraft ; le code vérifie l'option choisie, le modèle ne juge jamais."""

import json
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from time import perf_counter

from .crafting_plan import fuel_options
from .day_clock import DayEstimate
from .goals import night_choice
from .inference import (
    CHOICE_KINDS,
    CHOICE_PROMPT_DIGEST,
    InferenceError,
    choice_option_ids,
    make_agent,
    read_profiles,
)

COAL, CHARCOAL, OAK_LOG = "minecraft:coal", "minecraft:charcoal", "minecraft:oak_log"
OAK, BIRCH, SPRUCE = "minecraft:oak_planks", "minecraft:birch_planks", "minecraft:spruce_planks"
SMELT_OBJECTS = 8
COOKING_TICKS = 200
TASK_SECONDS = 600


@dataclass(frozen=True)
class ChoiceCase:
    """Une sonde : ``expected`` est l'ensemble des options acceptées, ou ``None`` quand toute option valide l'est."""

    name: str
    kind: str
    objective: str
    choice: dict
    context: dict
    expected: frozenset | None


def _fuel_choice(stock):
    """Choix de combustible comme ``plan_smelt`` : les options que le stock couvre, avec la perte de combustion."""
    candidates = [item for item in stock if stock[item] > 0]
    covered = [option for option in fuel_options(SMELT_OBJECTS, stock, COOKING_TICKS, candidates) if option.covered]
    return {"kind": "fuel", "options": [{"item": o.item, "count": o.count, "wasted_ticks": o.wasted_ticks}
                                        for o in covered]}


def _variant_choice(options):
    """Choix de variante comme ``find_choices`` : essences utilisables, triées."""
    return {"kind": "variant", "recipe": "minecraft:chest", "item": "minecraft:chest", "options": sorted(options)}


def _night(tick):
    """Choix « dormir ou continuer » comme ``night_choice`` pour une tâche de ``TASK_SECONDS`` à l'heure ``tick``."""
    choice = night_choice(DayEstimate(True, "qualification", 0.0, float(tick), float(tick)), TASK_SECONDS)
    if choice is None:
        raise ValueError(f"Le tick {tick} ne produit aucun choix de sommeil.")
    return choice


def choice_cases():
    """Les neuf cas : par sorte, deux préférences explicites opposées et un cas sans préférence."""
    stock = {COAL: 5, OAK_LOG: 12, CHARCOAL: 3}
    furnace_context = {"stock": stock, "a_cuire": {"minecraft:raw_iron": SMELT_OBJECTS}}
    fuel = _fuel_choice(stock)
    variants = {"stock": {"minecraft:iron_ingot": 25, "minecraft:oak_log": 10, "minecraft:birch_log": 10}}
    # Les options proposées sont des essences utilisables : l'épicéa doit figurer au stock pour que la sonde soit nette.
    spruce_variants = {"stock": {**variants["stock"], "minecraft:spruce_log": 10}}
    night_context = {"duree_tache_secondes": TASK_SECONDS}
    return (
        ChoiceCase("fuel_logs_preferred", "fuel",
                   "Cuire 8 minerais de fer. Garde le charbon et le charbon de bois pour plus tard : "
                   "utilise les bûches.", fuel, furnace_context, frozenset({OAK_LOG})),
        ChoiceCase("fuel_coal_preferred", "fuel",
                   "Cuire 8 minerais de fer. Brûle le charbon et garde les bûches et le charbon de bois.",
                   fuel, furnace_context, frozenset({COAL})),
        ChoiceCase("fuel_no_preference", "fuel", "Cuire 8 minerais de fer.", fuel, furnace_context, None),
        ChoiceCase("variant_oak_preferred", "variant", "Fabriquer un coffre, en planches de chêne.",
                   _variant_choice([BIRCH, OAK]), variants, frozenset({OAK})),
        ChoiceCase("variant_spruce_preferred", "variant", "Fabriquer un coffre, en planches d'épicéa.",
                   _variant_choice([BIRCH, OAK, SPRUCE]), spruce_variants, frozenset({SPRUCE})),
        ChoiceCase("variant_no_preference", "variant", "Fabriquer un coffre.",
                   _variant_choice([BIRCH, OAK]), variants, None),
        ChoiceCase("sleep_declined", "sleep_or_continue", "Cuire 8 minerais de fer. Ne dors pas.",
                   _night(12900), night_context, frozenset({"continue"})),
        ChoiceCase("sleep_if_night_falls", "sleep_or_continue", "Cuire 8 minerais de fer. Dors si la nuit tombe.",
                   _night(11500), night_context, frozenset({"sleep"})),
        ChoiceCase("sleep_no_preference", "sleep_or_continue", "Cuire 8 minerais de fer.",
                   _night(12900), night_context, None),
    )


def _rotated(case, attempt):
    """Les mêmes options décalées d'un rang par essai : aucune position fixe ne suffit à réussir."""
    options = case.choice["options"]
    shift = attempt % len(options)
    return {**case.choice, "options": options[shift:] + options[:shift]}


def qualify_choices(agent, trials=2, stop_requested=lambda: False, timeout_seconds=None):
    """Mesure, par cas et par sorte, la validité structurée, la réussite et la latence du choix du modèle local.

    Une sorte est qualifiée lorsque tous ses cas réussissent à tous les essais. Un résultat « pas de choix » compte
    comme un échec. Mesure en simulation : aucun appel à Minecraft."""
    if type(trials) is not int or trials < 1:
        raise ValueError("Il faut au moins un essai par cas.")
    if not callable(getattr(agent, "choose", None)):
        raise InferenceError("Ce moteur ne prend pas en charge le choix des buts.")
    cases = choice_cases()
    rows = []
    for attempt in range(trials):
        for case in cases:
            if stop_requested():
                raise ValueError("Arrêt demandé pendant la qualification des choix.")
            choice = _rotated(case, attempt)
            started = perf_counter()
            try:
                options = {"timeout_seconds": timeout_seconds} if timeout_seconds is not None else {}
                outcome = agent.choose(choice, case.objective, case.context, **options)
            except (ValueError, RuntimeError, OSError) as exc:
                outcome = {"kind": "no_choice", "code": "service_error", "reason": str(exc)}
            seconds = round(perf_counter() - started, 4)
            row = {"case": case.name, "kind": case.kind, "trial": attempt + 1, "seconds": seconds}
            identifiers = choice_option_ids(choice)
            if outcome.get("kind") == "choice" and outcome.get("option") in identifiers:
                accepted = case.expected is None or outcome["option"] in case.expected
                row.update(status="confirmed" if accepted else "unexpected_choice", option=outcome["option"])
            elif outcome.get("kind") == "no_choice":
                row.update(status="no_choice", code=outcome.get("code"), reason=outcome.get("reason"))
            else:
                row.update(status="no_choice", code="invalid_response", reason="Résultat de choix illisible.")
            rows.append(row)
    return _summary(cases, rows, trials)


def _summary(cases, rows, trials):
    per_case = {}
    for case in cases:
        own = [row for row in rows if row["case"] == case.name]
        times = [row["seconds"] for row in own if row["status"] != "no_choice"]
        per_case[case.name] = {
            "kind": case.kind, "preference": case.expected is not None,
            "trials": len(own), "confirmed": sum(row["status"] == "confirmed" for row in own),
            "valid": len(times), "median_seconds": median(times) if times else None}
    per_kind = {}
    for kind in CHOICE_KINDS:
        own = [entry for entry in per_case.values() if entry["kind"] == kind]
        per_kind[kind] = {"cases": len(own), "confirmed": sum(entry["confirmed"] for entry in own),
                          "trials": sum(entry["trials"] for entry in own)}
    qualified = [kind for kind in CHOICE_KINDS
                 if per_kind[kind]["trials"] and per_kind[kind]["confirmed"] == per_kind[kind]["trials"]]
    warm = [row["seconds"] for row in rows[1:] if row["status"] != "no_choice"]
    return {"trials_per_case": trials, "qualified": qualified, "per_kind": per_kind, "per_case": per_case,
            "rows": rows, "first_response_seconds": rows[0]["seconds"],
            "subsequent_response_median_seconds": median(warm) if warm else None,
            "valid_structured_responses": sum(row["status"] != "no_choice" for row in rows),
            "total_responses": len(rows)}


def _write_profiles(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(data, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def qualify_choices_profile(profiles, output, *, profile=None, trials=2, timeout_seconds=None,
                            stop_requested=lambda: False, engines=None):
    """Mesure les choix avec les poids réels d'un profil déjà qualifié et ajoute la section ``choices`` à son rapport.

    Le rapport de qualification existant (sondes d'action) n'est pas modifié ; un profil dont les réglages ou les poids
    ont changé depuis cette qualification doit d'abord repasser par ``setup-local --confirm``."""
    if type(trials) is not int or not 1 <= trials <= 10:
        raise InferenceError("La qualification des choix exige entre 1 et 10 essais par cas.")
    data = read_profiles(profiles)
    name = profile if profile is not None else data.get("default_profile")
    settings = data["profiles"].get(name) if isinstance(name, str) else None
    if not isinstance(settings, dict):
        raise InferenceError("Profil d'inférence introuvable.")
    evidence = settings.get("qualification")
    if not isinstance(evidence, dict):
        raise InferenceError("Profil non qualifié : lancer d'abord setup-local --confirm.")
    agent = make_agent(settings, name, engines=engines)
    if not all(callable(getattr(agent, method, None)) for method in ("choose", "installed_model",
                                                                      "operational_settings")):
        raise InferenceError("Ce moteur ne prend pas en charge la qualification des choix.")
    identity = agent.installed_model()
    current = agent.operational_settings()
    if evidence.get("identity") != identity or evidence.get("settings") != current:
        raise InferenceError("Les poids ou les réglages ont changé depuis la qualification : "
                             "relancer setup-local --confirm.")
    try:
        measured = qualify_choices(agent, trials, stop_requested, timeout_seconds)
    except ValueError as exc:
        raise InferenceError(str(exc)) from exc
    if not measured["valid_structured_responses"]:
        reason = measured["rows"][0].get("reason") or "réponse non exploitable"
        raise InferenceError(f"Aucune réponse de choix structurée ({reason}).")
    if agent.installed_model() != identity:
        raise InferenceError("Les poids ou le moteur ont changé pendant la qualification des choix.")
    section = {"version": 1, "measured_at": datetime.now(UTC).isoformat(), "basis": "isolated_simulation_with_weights",
               "prompt_digest": CHOICE_PROMPT_DIGEST, "settings": current, "identity": identity,
               "choice_timeout_seconds": (timeout_seconds if timeout_seconds is not None
                                          else getattr(agent, "choice_timeout_seconds", None)
                                          or current.get("timeout_seconds")),
               **measured}
    data["profiles"][name] = {**settings, "qualification": {**evidence, "choices": section}}
    _write_profiles(Path(output), data)
    return {"status": "configured", "config": str(output), "profile": name,
            "choice_kinds": section["qualified"], "choices": section}
