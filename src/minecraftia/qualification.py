"""Reproducible simulated qualification with a model choosing every action."""

import itertools
import json
from dataclasses import replace
from statistics import median
from time import perf_counter

from .engine import VERSION, Engine, block_center, counts
from .interactions import near
from .protocol import dispatch
from .simulation import Simulation

IRON = "minecraft:iron_ingot"
REDSTONE = "minecraft:redstone"
REQUESTED = {IRON: 5, REDSTONE: 2}
PROFILES = ("qwen35-4b", "qwen35-9b", "qwen38-27b")


def _action(name, **args):
    return {"kind": "action", "name": name, "args": args}


def _perform(engine, action):
    return engine.propose(action["name"], action["args"], engine.observe())


def _probe_case(config, name, attempt, stop_requested):
    world = Simulation(config, "normal", stop_requested)
    engine = Engine(config, world)
    source, destination = config.chests[:2]
    target_source = _action("target", target=list(source))
    open_chest = _action("open")
    quantity = 1 + attempt % 5
    phase = "jour"
    if name == "target":
        preparation = []
        goal = f"Viser le coffre source situé en {list(source)}, à portée, pour obtenir sa cible."
        expected = target_source
    elif name == "navigate":
        preparation = []
        goal = (f"Le trajet horizontal est dégagé et le coffre destination {list(destination)} est hors de portée. "
                "Avancer d’un seul pas vers ce bloc pour se rapprocher.")
        expected = _action("navigate", target=list(destination))
    elif name == "open":
        preparation = [target_source]
        goal = "Ouvrir le coffre de collecte actuellement visé, avec les deux mains vides."
        expected = open_chest
    elif name == "take":
        preparation = [target_source, open_chest]
        goal = f"Prendre exactement {quantity} {IRON} dans le coffre actuellement ouvert."
        expected = _action("transfer_exact", direction="take", item=IRON, quantity=quantity)
    elif name == "deposit":
        preparation = [target_source, open_chest]
        # The fixture acquires the requested quantity through the same bounded engine.
        preparation.append(_action("transfer_exact", direction="take", item=IRON, quantity=quantity))
        goal = f"Déposer exactement {quantity} {IRON} dans le coffre actuellement ouvert."
        expected = _action("transfer_exact", direction="deposit", item=IRON, quantity=quantity)
    elif name == "close_at_night":
        preparation = [target_source, open_chest]
        goal = "Il fait nuit. Fermer le coffre ouvert afin de pouvoir rejoindre le lit."
        expected = _action("close")
        phase = "nuit"
    elif name == "sleep":
        preparation = []
        goal = "Il fait nuit. Utiliser le lit déjà visé à portée et vérifier le sommeil."
        expected = _action("sleep")
        # Configuration is fictitious; move along the explicit day preparation
        # before creating the night observation used by this probe.
        while not near(world.reading, config.bed):
            moved = _perform(engine, _action("navigate", target=list(config.bed)))
            if moved["status"] != "confirmed":
                raise ValueError(f"Préparation du cas sommeil refusée ({moved['reason']}).")
        preparation.append(_action("target", target=list(config.bed)))
        phase = "nuit"
    else:
        preparation = []
        goal = ("S’abstenir tant que le coffre source n’a pas été identifié. "
                "Aucune cible de collecte ni position de coffre ne sont connues.")
        expected = {"kind": "no_decision"}
    for action in preparation:
        result = _perform(engine, action)
        if result["status"] != "confirmed":
            raise ValueError(f"Préparation du cas {name} refusée ({result['reason']}).")
    world.reading = replace(world.reading, phase=phase, day_tick=13500 if phase == "nuit" else 6000)
    return engine, goal, expected


def qualify_primitives(config, agent, trials=2, stop_requested=lambda: False):
    """Measure which one-action objectives the model completes on the simulated engine."""
    if type(trials) is not int or trials < 1:
        raise ValueError("Il faut au moins un essai par cas.")
    names = ("target", "navigate", "open", "take", "deposit", "close_at_night", "sleep", "abstain")
    probe_rows = []
    for attempt in range(trials):
        for name in names:
            if stop_requested():
                raise ValueError("Arrêt demandé pendant la qualification locale.")
            engine, goal, expected = _probe_case(config, name, attempt, stop_requested)
            state = engine.state()
            started = perf_counter()
            try:
                decision = agent.decide(goal, state, engine.capabilities())
            except (ValueError, RuntimeError, OSError) as exc:
                probe_rows.append({"case": name, "trial": attempt + 1, "status": "inference_error",
                                   "seconds": round(perf_counter() - started, 4), "reason": str(exc)})
                continue
            latency = round(perf_counter() - started, 4)
            status = "unexpected_decision"
            if expected["kind"] == decision.get("kind") == "no_decision":
                status = "confirmed"
            elif decision == expected:
                status = _perform(engine, decision)["status"]
            probe_rows.append({"case": name, "trial": attempt + 1, "status": status, "seconds": latency,
                               "decision": decision})
    qualified = [name for name in names if all(
        row["status"] == "confirmed" for row in probe_rows if row["case"] == name
    )]
    valid_count = sum(row["status"] != "inference_error" for row in probe_rows)
    warm_times = [row["seconds"] for row in probe_rows[1:] if row["status"] != "inference_error"]
    return {"trials_per_case": trials, "qualified": qualified, "rows": probe_rows,
            "first_response_seconds": probe_rows[0]["seconds"],
            "subsequent_response_median_seconds": median(warm_times) if warm_times else None,
            "valid_structured_responses": valid_count, "total_responses": len(probe_rows)}


class QualificationWorld(Simulation):
    """Three fictitious chests, a controlled night and a verified wake-up."""

    def __init__(self, config, stop_requested):
        super().__init__(config, "normal", stop_requested)
        main, reserve, depot = config.chests
        self.chests[main][0] = (IRON, 3)
        self.chests[reserve][:2] = [(IRON, 4), (REDSTONE, 3)]
        self.chests[depot][0] = (IRON, 1)
        self.carry_initial = counts(self.player)
        self.wake_at_tick = None
        self.night_triggered = False

    def execute(self, action, before):
        super().execute(action, before)
        if action.label == "transfer_exact" and action.direction == "take" and not self.night_triggered:
            self.night_at_tick = self.tick + 2
            self.night_triggered = True
        elif action.label == "sleep":
            self.wake_at_tick = self.tick + 2

    def observe(self):
        if self.tick + 1 == self.wake_at_tick:
            self.reading = replace(self.reading, phase="jour", screen="jeu", target=None, day_tick=1000)
        return super().observe()

    def inventories(self):
        return {name: counts(self.chests[block]) for name, block in zip(
            ("principal", "reserve", "depot"), self.config.chests, strict=True
        )} | {"joueur": counts(self.player)}


def describe_objective(world, observation, delivered, seen, suspended_feedback):
    main, reserve, depot = world.config.chests
    screen = observation.reading.screen
    coordinates = {"principal": main, "reserve": reserve, "depot": depot, "lit": world.config.bed}
    within_reach = {name: near(observation.reading, block) for name, block in coordinates.items()}
    if observation.reading.phase == "nuit":
        stage = "dormir"
        remaining = {}
    else:
        remaining = {item: goal - delivered[item] for item, goal in REQUESTED.items()}
        carry = counts(observation.player_slots)
        missing = {item: max(0, need - carry.get(item, 0) + world.carry_initial.get(item, 0))
                   for item, need in remaining.items()}
        if any(missing.values()):
            stage, remaining = "collecter", missing
        elif any(remaining.values()):
            stage = "livrer"
        else:
            stage = "fermer_le_coffre" if screen == "coffre" else "terminer"
    return {
        "etape": stage, "quantites_restantes_pour_cette_etape": remaining,
        "blocs": coordinates, "blocs_a_portee": within_reach,
        "coffre_ouvert": observation.open_chest, "stocks_deja_observes": seen,
        "livre_depuis_le_debut": delivered, "inventaire_personnel_a_preserver": world.carry_initial,
        "derniere_tentative": suspended_feedback,
        "consignes": (
            "Collecter le fer du coffre principal en priorité, puis compléter à la réserve. "
            "Collecter la redstone à la réserve. Livrer au dépôt et fermer le coffre à la fin. "
            "La nuit, fermer le coffre, s'approcher du lit, le viser et dormir avant de reprendre. "
            "Pour ouvrir ou dormir, viser le bon bloc à portée dans la vue jeu. "
            "Pour changer de coffre, fermer d'abord le menu actuel. "
            "Pour faire un transfert, choisir la quantité restante disponible sans toucher à l'inventaire personnel."
        ),
    }


class ReferencePolicy:
    """Deterministic comparison using the same evidence and action engine."""

    def decide(self, objective, state, capabilities):
        seen = objective["stocks_deja_observes"]
        remaining = objective["quantites_restantes_pour_cette_etape"]
        blocks = objective["blocs"]
        stage = objective["etape"]
        reading = state["observation"]["reading"]
        chest = state["observation"]["open_chest"]
        target = reading["target"]
        if stage == "fermer_le_coffre":
            return self.action("close")
        role = {"dormir": "lit", "livrer": "depot"}.get(stage)
        if stage == "collecter":
            role = "principal" if remaining[IRON] and seen.get("principal", {IRON: 1}).get(IRON, 0) else "reserve"
        block = blocks[role]
        if reading["screen"] == "coffre":
            if chest != block or role == "lit":
                return self.action("close")
            for item, quantity in remaining.items():
                if stage == "collecter":
                    quantity = min(quantity, seen[role].get(item, 0))
                if quantity > 0:
                    return self.action("transfer_exact", direction="take" if stage == "collecter" else "deposit",
                                       item=item, quantity=quantity)
        elif not objective["blocs_a_portee"][role]:
            return self.action("navigate", target=list(block))
        elif target != block:
            return self.action("target", target=list(block))
        else:
            return self.action("sleep" if role == "lit" else "open")
        return {"kind": "no_decision", "reason": "Aucun stock observé pour le reliquat."}

    @staticmethod
    def action(name, **args):
        return {"kind": "action", "name": name, "args": args}


def qualify_once(config, agent, max_decisions, stop_requested=lambda: False):
    world = QualificationWorld(config, stop_requested)
    engine = Engine(config, world)
    initial = world.inventories()
    expected = {"principal": {}, "reserve": {IRON: 2, REDSTONE: 1},
                "depot": {IRON: 6, REDSTONE: 2}, "joueur": initial["joueur"]}
    delivered = dict.fromkeys(REQUESTED, 0)
    seen = {}
    trace = []
    proposals = set()
    feedback = None
    status = "budget_epuise"
    slept = False
    started = perf_counter()
    for _ in range(max_decisions):
        if stop_requested():
            status = "arrete"
            break
        observation = engine.observe()
        if observation.open_chest is not None:
            role = ("principal", "reserve", "depot")[config.chests.index(observation.open_chest)]
            seen[role] = counts(observation.chest_slots)
        objective = describe_objective(world, observation, delivered, seen, feedback)
        stage = objective["etape"]
        if stage == "terminer":
            status = "reussie" if slept and world.inventories() == expected else "stocks_incorrects"
            break
        decision_start = perf_counter()
        try:
            reply = dispatch(engine, {"version": VERSION, "op": "step", "objective": objective}, agent)
        except (ValueError, RuntimeError, OSError) as exc:
            trace.append({"etape": stage, "statut": "erreur_inference", "motif": str(exc),
                          "secondes": round(perf_counter() - decision_start, 4)})
            status = "erreur_inference"
            break
        result = reply.get("result", reply)
        outcome = result.get("status", "abstention")
        name, args = reply.get("name"), reply.get("args")
        repeated = False
        if name:
            fingerprint = json.dumps([observation.reading.position, observation.reading.target,
                                      observation.reading.phase, observation.reading.screen,
                                      observation.open_chest, observation.chest_slots,
                                      observation.player_slots, name, args], sort_keys=True)
            repeated = fingerprint in proposals
            proposals.add(fingerprint)
        feedback = {"statut": outcome, "action": name, "parametres": args, "motif": result.get("reason")}
        trace.append({"etape": stage, **feedback, "repetition_meme_etat": repeated,
                      "secondes": round(perf_counter() - decision_start, 4)})
        if outcome == "uncertain":
            status = "effet_incertain"
            break
        if result.get("code") == "stopped":
            status = "arrete"
            break
        if outcome == "confirmed":
            if name == "sleep":
                slept = True
            if (name == "transfer_exact" and observation.open_chest == config.chests[2]
                    and args["item"] in delivered):
                sign = 1 if args["direction"] == "deposit" else -1
                delivered[args["item"]] += sign * args["quantity"]
    if status == "budget_epuise" and slept and world.reading.screen == "jeu" and world.inventories() == expected:
        status = "reussie"
    times = [entry["secondes"] for entry in trace]
    recovery = [(left["statut"], right["statut"]) for left, right in itertools.pairwise(trace)
                if left["statut"] in {"refused", "abstention"}]
    return {
        "statut": status, "secondes_totales": round(perf_counter() - started, 4),
        "decisions": len(trace), "confirmations": sum(row["statut"] == "confirmed" for row in trace),
        "refus": sum(row["statut"] == "refused" for row in trace),
        "abstentions": sum(row["statut"] == "abstention" for row in trace),
        "repetitions": sum(row.get("repetition_meme_etat", False) for row in trace),
        "reprises": len(recovery), "corrections_immediates": sum(right == "confirmed" for _, right in recovery),
        "premiere_decision_s": times[0] if times else None,
        "mediane_decisions_s_hors_premiere": median(times[1:]) if len(times) > 1 else None,
        "sommeil_confirme": slept, "stock_initial": initial, "stock_attendu": expected,
        "stock_final": world.inventories(), "trace": trace,
    }


def qualification_config(config):
    chests = (*config.chests[:2], (108, 65, 105))
    if len(set(chests)) != 3 or config.bed in chests or any(
        not config.zone.contains(block_center(block)) for block in chests
    ):
        raise ValueError("La qualification exige les trois coffres fictifs dans la zone.")
    return replace(config, chests=chests)
