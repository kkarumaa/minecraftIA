"""Deterministic fixture and one-action-at-a-time chest mission."""

import math
from dataclasses import replace
from time import monotonic
from uuid import uuid4

from .engine import INSPECT_RANGE, Observation, Stopped, block_center, counts, inspect_outcome, parameters
from .interactions import near
from .state import Reading, Uncertain
from .terrain import direction, traversed

SCENARIOS = ("normal", "insufficient", "night", "stopped", "uncertain")
ITEM = "minecraft:iron_ingot"
STACK_LIMIT = 64
ACTION_LIMIT = 100


def item_count(slots, item):
    return counts(slots).get(item, 0)


def check_transfer_capacity(source, destination, item, quantity):
    available = item_count(source, item)
    capacity = sum(STACK_LIMIT if slot is None else STACK_LIMIT - slot[1]
                   for slot in destination if slot is None or slot[0] == item)
    if available < quantity or capacity < quantity:
        raise Uncertain("Le transfert simulé dépasse le stock ou la place disponible.")


def move_items(source, destination, item, quantity):
    check_transfer_capacity(source, destination, item, quantity)
    remaining = quantity
    for index, slot in enumerate(source):
        if remaining and slot and slot[0] == item:
            count = min(slot[1], remaining)
            source[index] = (item, slot[1] - count) if slot[1] > count else None
            remaining -= count
    remaining = quantity
    # Fill matching stacks first, then empty slots, as in a standard inventory.
    for index in sorted(range(len(destination)), key=lambda index: destination[index] is None):
        slot = destination[index]
        if remaining and (slot is None or slot[0] == item):
            current = slot[1] if slot else 0
            count = min(STACK_LIMIT - current, remaining)
            destination[index] = (item, current + count)
            remaining -= count


class Simulation:
    qualification = "simulation"
    capabilities = ("navigate", "target", "open", "close", "transfer_exact", "sleep")
    internal_capabilities = ("inspect_block",)  # revérification d'une case (B7) : interne, jamais au catalogue

    def __init__(self, config, scenario, stop_requested):
        self.config = config
        self.scenario = scenario
        self.stop_requested = stop_requested
        self.session_id = uuid4().hex
        self.tick = 0
        self.reading = Reading(config.zone.origin, 0, 0, config.dimension, "jour", "jeu",
                               True, True, None, 6000)
        self.open_chest = None
        self.chests = {chest: [None] * 27 for chest in config.chests}
        if config.chests:
            self.chests[config.chests[0]][0] = (ITEM, 2 if scenario == "insufficient" else 12)
        if len(config.chests) > 1:
            self.chests[config.chests[1]][0] = (ITEM, 1)
        self.player = [(ITEM, 2)] + [None] * 35
        self.night_at_tick = None
        # Blocs pleins connus du monde simulé, ``{case: identifiant}`` (coffres et lit déclarés ; modifiable par les
        # tests) : ce que ``inspect_block`` relit. Toute autre case est vide.
        self.blocks = {**{chest: "minecraft:chest" for chest in config.chests},
                       **({config.bed: "minecraft:red_bed"} if config.bed is not None else {})}
        self.last_inspect = None

    def guard(self):
        if self.scenario == "stopped" or self.stop_requested():
            raise Stopped("Arrêt demandé avant l’action simulée.")

    def observe(self):
        self.tick += 1
        if self.tick == self.night_at_tick:
            self.reading = replace(self.reading, phase="nuit", day_tick=13500)
        reading = self.reading
        target_type = None
        if reading.target in self.chests:
            target_type = "chest"
        elif self.config.bed is not None and reading.target == self.config.bed:
            target_type = "bed"
        slots = tuple(self.chests[self.open_chest]) if self.open_chest is not None else None
        return Observation(session_id=self.session_id, tick=self.tick, reading=reading,
                           captured_at=monotonic(), target_type=target_type, open_chest=self.open_chest,
                           chest_slots=slots, player_slots=tuple(self.player), cursor_empty=True)

    def validate(self, action, before):
        if action.label == "navigate":
            target = block_center(action.target)
            if math.dist(before.reading.position[::2], target[::2]) <= 0.75:
                raise Uncertain("Déplacement horizontal simulé impossible depuis cette position.")
        elif action.label == "transfer_exact":
            source, destination = before.chest_slots, before.player_slots
            if action.direction == "deposit":
                source, destination = destination, source
            check_transfer_capacity(source, destination, action.item, action.quantity)

    def execute(self, action, before):
        self.guard()
        if action.label == "navigate":
            x, y, z = self.reading.position
            target_x, _, target_z = block_center(action.target)
            dx, dz = target_x - x, target_z - z
            distance = math.hypot(dx, dz)
            if distance <= 0.75:
                raise Uncertain("Déplacement horizontal simulé impossible depuis cette position.")
            position = (x + 0.75 * dx / distance, y, z + 0.75 * dz / distance)
            self.reading = replace(self.reading, position=position, target=None)
        elif action.label == "target":
            x, y, z = self.reading.position
            target_x, target_y, target_z = block_center(action.target)
            dx, dy, dz = target_x - x, target_y - (y + 1.62), target_z - z
            yaw = math.degrees(math.atan2(-dx, dz))
            pitch = math.degrees(math.atan2(-dy, math.hypot(dx, dz)))
            self.reading = replace(self.reading, yaw=yaw, pitch=pitch, target=action.target)
        elif action.label == "open":
            self.open_chest = before.reading.target
            self.reading = replace(self.reading, screen="coffre")
        elif action.label == "close":
            self.open_chest = None
            self.reading = replace(self.reading, screen="jeu")
        elif action.label == "sleep":
            position = block_center(self.config.bed)
            self.reading = replace(self.reading, position=position, screen="lit")
        elif action.label == "transfer_exact":
            chest = self.chests[self.open_chest]
            taking = action.direction == "take"
            source, destination = (chest, self.player) if taking else (self.player, chest)
            quantity = action.quantity
            if self.scenario == "uncertain":
                quantity -= 1
            move_items(source, destination, action.item, quantity)
            if taking and self.scenario == "night":
                self.night_at_tick = self.tick + 2
        elif action.label == "inspect_block":
            self._inspect(action.target)
        else:
            raise Uncertain("Action indisponible dans cette simulation.")

    def _inspect(self, target):
        """Regard sur le centre de ``target`` puis lecture du premier bloc plein du rayon (portée de F3) : même issue
        que la lecture réduite réelle (``inspect_outcome``). Aucune modification du monde."""
        self.last_inspect = None
        x, y, z = self.reading.position
        dx, dy, dz = (c - e for c, e in zip(block_center(target), (x, y + 1.62, z), strict=True))
        yaw = math.degrees(math.atan2(-dx, dz))
        pitch = math.degrees(math.atan2(-dy, math.hypot(dx, dz)))
        eye, hit = (x, y + 1.62, z), None
        for cell, _ in traversed(eye, direction(yaw, pitch), INSPECT_RANGE):
            if cell in self.blocks:
                hit = cell
                break
        self.reading = replace(self.reading, yaw=yaw, pitch=pitch, target=hit)
        self.last_inspect = inspect_outcome(target, (x, y, z), yaw, pitch, hit, self.blocks.get(hit))

    def inspect_report(self):
        """Issue de la dernière revérification simulée (champ additif ``inspect``), ou ``None``."""
        return self.last_inspect


def make_simulation(config, scenario="normal", stop_requested=lambda: False):
    if scenario not in SCENARIOS:
        raise ValueError(f"Scénario inconnu. Choisir parmi {', '.join(SCENARIOS)}.")
    return Simulation(config, scenario, stop_requested)


def validate_mission(config, mission):
    if not isinstance(mission, dict) or set(mission) != {"source", "destination", "item", "quantity"}:
        raise ValueError("La mission exige source, destination, item et quantity.")
    blocks = []
    for key in ("source", "destination"):
        values = mission[key]
        if (not isinstance(values, (list, tuple)) or len(values) != 3
                or not all(type(value) is int for value in values)
                or tuple(values) not in config.chests):
            raise ValueError(f"Le point {key} doit désigner un coffre configuré.")
        blocks.append(tuple(values))
    item, quantity = mission["item"], mission["quantity"]
    if blocks[0] == blocks[1]:
        raise ValueError("La source et la destination doivent être distinctes.")
    parameters("transfer_exact", {"direction": "take", "item": item, "quantity": quantity})
    source, destination = blocks
    return source, destination, item, quantity


def approach(observation, block, target_type):
    reading = observation.reading
    if not near(reading, block):
        return "navigate", {"target": list(block)}
    if reading.target != block or observation.target_type != target_type:
        return "target", {"target": list(block)}
    return ("sleep" if target_type == "bed" else "open"), {}


def run_mission(engine, mission):
    """Run the objective once, preserving partial effects for the life of the engine."""
    steps = []
    taken = deposited = 0
    key = None
    stock_by_chest = {"source": {"before": None, "after": None},
                      "destination": {"before": None, "after": None}}

    def summary(status, **extra):
        progress = {"status": status, "taken_confirmed": taken, "deposited_confirmed": deposited}
        if key is not None:
            if status != "confirmed" and (taken or deposited or status == "uncertain"):
                engine.mission_checkpoints[key] = progress
            else:
                engine.mission_checkpoints.pop(key, None)
        return {**progress, "chest_stock": stock_by_chest, "steps": steps, **extra}

    try:
        source, destination, item, quantity = validate_mission(engine.config, mission)
    except ValueError as exc:
        return summary("refused", reason=str(exc))

    supported = {capability["name"] for capability in engine.capabilities()}
    missing = sorted(set(Simulation.capabilities) - supported)
    if missing:
        return summary("refused", reason="Capacités requises indisponibles.", missing_capabilities=missing)

    identity = (source, destination, item, quantity)
    if identity in engine.mission_checkpoints:
        return summary("refused",
                       reason="Cette mission est déjà entamée. Vérifier les stocks et traiter le reliquat directement.",
                       checkpoint=engine.mission_checkpoints[identity])
    key = identity
    engine.mission_checkpoints[key] = {"status": "in_progress", "taken_confirmed": 0, "deposited_confirmed": 0}

    for _ in range(ACTION_LIMIT):
        try:
            observation = engine.observe()
        except (RuntimeError, ValueError, OSError) as exc:
            return summary("refused", reason=str(exc))
        reading = observation.reading
        if reading.screen == "lit":
            return summary("paused", reason="Sommeil observé. La mission attend une reprise après le réveil.")

        if reading.phase == "nuit":
            subgoal = "sleep"
            name, args = ("close", {}) if reading.screen == "coffre" else approach(
                observation, engine.config.bed, "bed")
        elif deposited == quantity:
            if reading.screen == "jeu":
                return summary("confirmed")
            subgoal, name, args = "close_destination", "close", {}
        else:
            taking = taken == 0
            block = source if taking else destination
            subgoal = "take_from_source" if taking else "deposit_at_destination"
            if reading.screen == "jeu":
                name, args = approach(observation, block, "chest")
            elif observation.open_chest != block:
                name, args = "close", {}
            else:
                slots = observation.chest_slots if taking else observation.player_slots
                try:
                    stock = item_count(slots, item)
                    chest = "source" if taking else "destination"
                    stock_by_chest[chest]["before"] = item_count(observation.chest_slots, item)
                except Uncertain as exc:
                    return summary("refused", reason=str(exc))
                if stock < quantity:
                    return summary("insufficient_stock", required=quantity, available=stock, item=item,
                                   reason="La quantité demandée manque dans l’inventaire source.")
                name = "transfer_exact"
                args = {"direction": "take" if taking else "deposit", "item": item, "quantity": quantity}

        result = engine.propose(name, args, observation)
        evidence = result.get("observation")
        concise = {key: value for key, value in result.items() if key != "observation"}
        if evidence is not None:
            concise["tick"] = evidence["tick"]
        steps.append({"subgoal": subgoal, "action": name, "parameters": args, "result": concise})
        if result["status"] != "confirmed":
            status = result["status"]
            if status == "refused" and result.get("code") == "stopped":
                status = "stopped"
            return summary(status, reason=result.get("reason"))
        if name == "transfer_exact":
            if args["direction"] == "take":
                taken = quantity
            else:
                deposited = quantity
            engine.mission_checkpoints[key].update(taken_confirmed=taken, deposited_confirmed=deposited)
            stock_by_chest[chest]["after"] = item_count(evidence["chest_slots"], item)
        elif name == "sleep":
            return summary("paused", reason="Sommeil confirmé. La mission attend une reprise après le réveil.")

    return summary("paused", reason="La limite d’actions de la mission est atteinte.")
