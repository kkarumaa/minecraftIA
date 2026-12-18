"""Simulation de bout en bout des sous-missions asynchrones (E8.5 lot 2) : un **vrai** ``Engine``, une vraie
``ManagedSession`` (mémoire SQLite), un vrai ``ScreenGoalEnv`` et les vrais serveurs ``json`` et ``mcp``, sur un monde
simulé en mémoire (coffres, établi, four) et une **horloge simulée** (aucune attente réelle, aucune entrée système,
aucune
fenêtre Minecraft)."""

import dataclasses
import json
import sys
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from time import monotonic
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT / "src", ROOT, ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from runtime.minecraft_control import ControlError
from runtime.screen_batch import chain_lots
from runtime.screen_goals import ScreenGoalEnv

import recipe_fixtures as rf
from minecraftia.crafting_actions import BatchResult, MenuView, plan_craft
from minecraftia.engine import Engine, Observation, Stopped, station_kind
from minecraftia.manager import ManagedSession
from minecraftia.memory import WorldMemory
from minecraftia.recipes import RecipeBook
from minecraftia.screen_input import InputRefused
from minecraftia.screen_observation import Interface
from minecraftia.screen_target import aim_at_block
from minecraftia.simulation import Simulation
from minecraftia.smelting import SmeltJob
from minecraftia.stack_sizes import StackKnowledge
from minecraftia.state import Config, Uncertain
from target_fixtures import ray_hit

CHEST, DEPOT = (102, 65, 100), (106, 65, 100)
TABLE, FURNACE = (101, 65, 102), (99, 65, 102)
IRON, HOPPER = "minecraft:iron_ingot", "minecraft:hopper"
RAW, COAL, OAK = "minecraft:raw_iron", "minecraft:coal", "minecraft:oak_log"
COOK_SECONDS = 10.0  # par objet (200 ticks)


def recipe_book():
    book = RecipeBook()
    for name, document in rf.vanilla_files().items():
        book.add_member(name, json.dumps(document).encode())
    return book


def cells(*stacks, size=27):
    contents = [None] * size
    for index, stack in enumerate(stacks):
        contents[index] = stack
    return contents


class Clock:
    """Horloge simulée : ``now`` (monotone, en secondes) et ``wall`` (heure Unix) avancent ensemble."""

    def __init__(self, wall=1_800_000_000.0):
        self.now, self.base = 1000.0, wall

    def time(self):
        return self.now

    def wall(self):
        return self.base + self.now

    def advance(self, seconds):
        self.now += seconds


@dataclass
class Batch:
    action: str
    status: str
    reason: str = ""
    data: dict = field(default_factory=dict)

    def to_dict(self):
        return {"action": self.action, "status": self.status, "reason": self.reason, "data": self.data}


class StationSimulation(Simulation):
    """``Simulation`` du coffre étendue d'un établi, d'un four et des capacités internes ``craft``, ``smelt`` et
    ``collect`` : sert à la fois de backend du ``Engine`` et de ``control`` du ``ScreenGoalEnv``. Le monde survit à un
    « redémarrage » du serveur (une nouvelle ``ManagedSession`` sur la même simulation)."""

    internal_capabilities = ("craft", "smelt", "collect", "smelt_status")
    internal = frozenset(internal_capabilities)

    def __init__(self, config, clock, *, chest=(), depot=(), player=(), caps=None, stop_requested=lambda: False):
        super().__init__(config, "normal", stop_requested)
        self.caps = dict(caps or {})  # tailles de pile **réelles** du jeu simulé (64 par défaut) ; ignorées du moteur
        self.stacks = StackKnowledge()  # ce que le moteur en a appris par la lecture (``ScreenControl.stacks``)
        self.lots = []  # ``(objet produit, fabrications)`` de chaque lot de fabrication joué
        self.clock, self.book = clock, recipe_book()
        self.chests = {block: cells() for block in config.chests}
        self.chests[CHEST] = cells(*chest)
        self.chests[DEPOT] = cells(*depot)
        self.player = cells(*player, size=36)
        self.station = None
        self.furnace = None
        self.smelt_job = None
        self.last_batch = None
        self.modify_furnace = False
        self.break_proof = None  # nom de capacité interne dont la preuve échoue (effet incertain)
        self.stop_flag = False
        self.stop_at = None  # heure simulée à laquelle F8 est levé (pendant une attente)
        self.cook_factor = 1.0  # > 1 : le four réel est plus lent que la durée annoncée
        self.status_reads = []  # heure simulée de chaque lecture de la cuisson (sans entrée)
        self.inputs = SimpleNamespace(clock=clock.time, desktop=SimpleNamespace(check_stop=self.check_stop))
        self.hide_f3 = False  # F3 recouvert par le panneau d'un établi ou d'un four (position inconnue)
        self.cursor_empty = True  # ``False`` : une pile est portée par le curseur
        self.menu_override = None  # type de menu lu à la place du vrai (« pause », « inconnu »…)
        self.executed = []  # (nom, arguments) de chaque entrée émise par le backend
        self.aimed = []  # (bloc visé, lacet, tangage, impulsions) de chaque ``target`` exécuté par ``aim_at_block``

    # -- contrat de ``control`` pour ``ScreenGoalEnv`` -------------------------------------------------------------

    def check_stop(self):
        if self.stop_flag:
            raise ControlError("Stopped: F8 or stop file.")

    def guard(self):
        if self.stop_flag:
            raise Stopped("Arrêt demandé (simulation).")
        super().guard()

    def _recipes(self):
        return self.book

    def _client_version(self):
        return "1.20.6"

    def _pause(self, seconds):
        self.clock.advance(seconds)
        if self.stop_at is not None and self.clock.now >= self.stop_at:
            self.stop_flag = True

    # -- lecture ------------------------------------------------------------------------------------------------------

    def observe(self):
        self.tick += 1
        reading, config = self.reading, self.config
        target = reading.target
        kind = None
        if target in self.chests:
            kind = "chest"
        elif config.bed is not None and target == config.bed:
            kind = "bed"
        elif target is not None:
            kind = station_kind(config, target)
        open_chest = self.open_chest
        menu = chest_slots = None
        if open_chest is not None:
            menu, chest_slots = "chest", tuple(self.chests[open_chest])
        elif self.station is not None:
            reading = replace(reading, screen="autre")
            if self.hide_f3:
                reading = replace(reading, position=None, yaw=None, pitch=None, dimension=None, stationary=None)
            menu = {"crafting_table": "crafting", "furnace": "furnace"}[self.station[0]]
        menu = self.menu_override or menu
        return Observation(session_id=self.session_id, tick=self.tick, reading=reading, captured_at=monotonic(),
                           target_type=kind, open_chest=open_chest, chest_slots=chest_slots,
                           player_slots=tuple(self.player), cursor_empty=self.cursor_empty, menu_kind=menu)

    # -- exécution
    # -------------------------------------------------------------------------------------------------------

    def execute(self, action, before):
        self.guard()
        self.executed.append((action.label, action.item))
        label = action.label
        if label == "open" and station_kind(self.config, before.reading.target) in ("crafting_table", "furnace"):
            self.station = (station_kind(self.config, before.reading.target), before.reading.target)
        elif label == "target":
            self.aim(action, before)
        elif label == "close" and self.station is not None:
            self.station = None
        elif label in self.internal:
            self.internal_action(action)
        else:
            super().execute(action, before)

    def world_blocks(self):
        config = self.config
        blocks = {block: "chest" for block in config.chests}
        blocks.update({block: "crafting_table" for block in config.crafting_tables})
        blocks.update({block: "furnace" for block in config.furnaces})
        if config.bed is not None:
            blocks[config.bed] = "bed"
        return blocks

    def aim(self, action, before):
        """``target`` par le **vrai** ``aim_at_block`` : la vue tourne vers l'orientation demandée (rotation
        parfaite, la boucle d'impulsions étant couverte par ``test_screen_target``) et le bloc visé est relu par un
        lancer de rayon de l'œil contre les blocs déclarés."""
        blocks = self.world_blocks()

        def look_to(yaw, pitch):
            yaw, pitch = round(yaw, 1), round(pitch, 1)
            block, _ = ray_hit(self.reading.position, yaw, pitch, blocks)
            self.reading = replace(self.reading, yaw=yaw, pitch=pitch, target=block)
            self.aimed.append((action.target, yaw, pitch))
            return SimpleNamespace(status="aligned", reason="within_tolerance", impulses=1)
        aim_at_block(action.target, action.kind, before, observe=self.observe, look_to=look_to, tolerance=0.5)

    def stock(self):
        total = Counter()
        for cell in self.player:
            if cell:
                total[cell[0]] += cell[1]
        return total

    def remove(self, item, count):
        for index, cell in enumerate(self.player):
            if cell and cell[0] == item and count:
                take = min(count, cell[1])
                count -= take
                self.player[index] = (item, cell[1] - take) if cell[1] > take else None
        assert count == 0, "stock insuffisant dans la simulation"

    def add(self, item, count):
        """Range ``count`` ``item`` comme le jeu : d'abord les piles partielles, puis les cases vides, selon la taille
        de pile **réelle** (``caps``)."""
        cap = self.caps.get(item, 64)
        for index, cell in enumerate(self.player):
            if count and cell is not None and cell[0] == item and cell[1] < cap:
                moved = min(cap - cell[1], count)
                self.player[index], count = (item, cell[1] + moved), count - moved
        for index, cell in enumerate(self.player):
            if count and cell is None:
                moved = min(cap, count)
                self.player[index], count = (item, moved), count - moved
        if count:
            raise AssertionError("inventaire plein")

    def table_view(self):
        """Ce que la lecture complète de l'établi dirait : résultat et grille vides, cases du joueur."""
        contents = (None,) * 10 + tuple(self.player)
        self.stacks.observe(self._client_version(), contents)
        return MenuView(Interface.CRAFTING, contents, True, self._client_version())

    def craft_lots(self, action):
        """Fabrication par les **vrais** ``plan_craft`` (tailles de pile apprises, place des produits) et
        ``chain_lots`` (lots redimensionnés) ; seul l'effet sur l'inventaire est simulé."""
        recipe, version = self.book.recipes[action.recipe], self._client_version()

        def run_lot(size):
            try:
                plan = plan_craft(self.table_view(), recipe, size, book=self.book, prefer=tuple(action.prefer),
                                  stacks=self.stacks)
            except InputRefused as error:
                data = {name: getattr(error, name) for name in ("cap", "room_cap") if getattr(error, name, None)}
                return BatchResult("refused", error.code, "craft", detail=str(error), data=data)
            before = tuple(self.player)
            for item, count in plan.consumed.items():
                self.remove(item, count)
            self.add(plan.produced[0], plan.produced[1])
            self.stacks.observe(version, self.player)
            self.stacks.observe_change(version, before, tuple(self.player), vacated=tuple(plan.consumed))
            self.lots.append((plan.produced[0], size))
            return BatchResult("done", "craft_done", "craft", data={"crafted": size})

        last, lots, crafted, _, remaining = chain_lots(action.quantity, run_lot)
        status = "done" if remaining == 0 else last.status
        self.last_batch = Batch("craft", status, last.reason, {"crafted": crafted, "lots": lots})
        if status != "done":  # comme ``ScreenControl._execute_internal``
            if last.status == "refused" and not crafted:
                raise InputRefused(last.reason, last.detail)
            raise Uncertain(f"craft non prouvé ({status} : {last.reason}).")

    def internal_action(self, action):
        if action.label == "craft":
            self.craft_lots(action)
        elif action.label == "smelt":
            self.remove(action.item, action.quantity)
            self.remove(action.fuel, 1)
            now, duration = self.clock.now, action.quantity * COOK_SECONDS
            self.furnace = {"item": action.item, "count": action.quantity, "fuel": action.fuel,
                            "end": now + duration * self.cook_factor}
            self.smelt_job = SmeltJob(action.item, IRON, "minecraft:iron_ingot_from_smelting_raw_iron",
                                      action.quantity, action.quantity, 1, 200, action.fuel, 1, 0, now, duration,
                                      now + duration, confirmed=True)
            self.last_batch = Batch("smelt", "in_progress", data={"deadline_in_seconds": duration})
        else:
            count = self.furnace["count"]
            self.add(IRON, count)
            self.furnace = self.smelt_job = None
            self.last_batch = Batch("collect", "done", data={"collected": count})

    def effect_proven(self, action, before, after):
        result = self.last_batch
        if result is None or result.action != action.label or self.break_proof == action.label:
            raise Uncertain(f"{action.label} non prouvé (simulation).")

    def read_smelt_status(self):
        self.status_reads.append(self.clock.now)
        job = self.furnace
        if job is None:
            return {"status": "refused", "reason": "no_job"}
        if self.modify_furnace:
            return {"status": "modified", "reason": "furnace_emptied", "data": {"state": {"reason": "furnace_emptied"}}}
        left = max(0.0, job["end"] - self.clock.now)
        return {"status": "cooking" if left > 0 else "complete", "data": {"state": {"remaining_seconds": left}}}


class SimGoalEnv(ScreenGoalEnv):
    """``ScreenGoalEnv`` réel ; seule la lecture du menu d'un établi ou d'un four (lecture d'écran complète) est
    simulée."""

    def inventory(self):
        sim = self.control
        if sim.station is None:
            return super().inventory()
        from minecraftia.goals import Inventory

        self.learn(tuple(sim.player))
        return Inventory(sim.station[0], (), tuple(sim.player))


def test_config():
    config = Config.load(ROOT / "config.example.json")
    return dataclasses.replace(config, crafting_tables=(TABLE,), furnaces=(FURNACE,))


class Rig:
    """Un « processus » : ``Engine`` + ``ManagedSession`` sur la simulation et la mémoire données. Un nouveau ``Rig``
    sur les mêmes ``sim`` et ``database`` représente un redémarrage du serveur (le jeu, lui, continue)."""

    def __init__(self, database, clock, sim=None, *, config=None, **world):
        self.config = config or test_config()
        self.clock = clock
        self.sim = sim if sim is not None else StationSimulation(self.config, clock, **world)
        self.engine = Engine(self.config, self.sim)
        self.memory = WorldMemory(database, wall_clock=clock.wall)
        self.session = ManagedSession(self.engine, self.memory, "w", "screen", None)
        self.session.goal_env_factory = lambda performer: SimGoalEnv(self.engine, self.sim, performer=performer,
                                                                     wall=clock.wall)
        self.session.recipe_book = self.sim._recipes
        self.session.mission_create("m", "Fabriquer ou cuire", None)


def json_request(op, **fields):
    return json.dumps({"version": 1, "op": op, **fields}) + "\n"


class FindSimulation(StationSimulation):
    """Lot B du déplacement : ``StationSimulation`` étendue d'un monde en voxels (``explore_fixtures.VoxelWorld``), de
    la carte du terrain de la session et de la capacité interne ``scan_area`` (balayage simulé par lancer de rayon,
    comme ``ScreenControl._scan_area`` : sondes sur la carte, fluides visés dans ``fluid_hits``) ; ``block_tags`` lit
    les tags simulés ``tags`` (``{tag: ensemble d'identifiants}``)."""

    internal_capabilities = StationSimulation.internal_capabilities + ("scan_area",)
    internal = frozenset(internal_capabilities)

    def __init__(self, config, clock, *, voxels=None, tags=None, **world):
        from explore_fixtures import VoxelWorld
        from minecraftia.terrain import TerrainMap

        super().__init__(config, clock, **world)
        self.voxels = voxels if voxels is not None else VoxelWorld().ground()
        self.tags = dict(tags or {})
        self.terrain = TerrainMap()
        self.fluid_hits, self.last_scan, self.scans = {}, None, 0

    def block_tags(self, block, tag):
        members = self.tags.get(tag)
        return None if members is None else block in members

    def internal_action(self, action):
        if action.label != "scan_area":
            return super().internal_action(action)
        from explore_fixtures import scan_duration, scan_into

        self.scans += 1
        looks, yaw, pitch, _ = scan_into(self.voxels, self.terrain, self.fluid_hits, self.reading.position,
                                         self.reading.yaw, step=action.quantity, band=action.kind,
                                         at=self.clock.now, number=self.scans)
        self.clock.advance(scan_duration(looks))
        self.reading = replace(self.reading, yaw=yaw, pitch=pitch)
        self.last_scan = {"scan": self.scans, "status": "done", "looks": looks}
        self.last_batch = Batch("scan_area", "done", data={"looks": looks})
