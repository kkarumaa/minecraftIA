"""Poser un bloc par le moteur (docs/monde-poser.md, lot P2) : configuration ``placing``, catalogue, ``Engine.propose``
et réconciliation avec un faux backend, refus de ``ScreenControl`` avant toute entrée. Simulation seulement."""

import json
import tempfile
import time
import unittest
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

from minecraftia.block_place import (
    Held,
    PlaceAbsent,
    PlacePermission,
    PlaceRefused,
    PlaceSettings,
    PlaceUncertain,
    held_from_hotbar,
    load_placing,
)
from minecraftia.engine import Engine, Observation
from minecraftia.hotbar import HotbarReading, HotbarSlot
from minecraftia.screen_observation import Field, Quality, Source
from minecraftia.state import Config, Reading, Uncertain
from minecraftia.terrain import TerrainMap

BASE = {"origin": [0, 64, 0], "base_min": [-8, 60, -8], "base_max": [8, 70, 8], "radius": 10, "max_travel": 2,
        "dimension": "minecraft:overworld", "chests": [[3, 64, 3]]}
PLACING = {"blocks": ["minecraft:cobblestone"], "radius": 6}
TARGET = [1, 64, 2]


def write_config(folder, **extra):
    path = Path(folder) / "config.json"
    path.write_text(json.dumps({**BASE, **extra}), encoding="utf-8")
    return path


class FakeBackend:
    """Backend minimal : un monde où la case cible est vide ou posée, une pose possiblement refusée par le jeu."""

    qualification = "simulation"

    def __init__(self, placing, *, outcome="place"):
        self.placing, self.outcome = placing, outcome
        self.capabilities = ("place_block",)
        self.tick, self.placed, self.executed = 0, False, []

    def guard(self):
        pass

    def observe(self):
        self.tick += 1
        target = tuple(TARGET) if self.placed else (1, 63, 2)
        reading = Reading((0.0, 64.0, 0.0), 0.0, 30.0, "minecraft:overworld", "jour", "jeu", True, False, target)
        return Observation("fake", self.tick, reading, time.monotonic())

    def execute(self, action, before):
        self.executed.append(action)
        if self.outcome == "place":
            self.placed = True
            return
        if self.outcome == "no_support":  # refus avant toute entrée (motif précis du backend)
            raise PlaceRefused("no_support", "Aucun appui admissible.")
        if self.outcome == "proven_absent":  # échec prouvé (QP3) : rien en attente, rendu à l'agent local
            raise PlaceAbsent("place_absent", "Bloc non apparu, quantité inchangée : échec prouvé, réessayer.")
        raise PlaceUncertain("place_absent", "Bloc non apparu, quantité inchangée.")

    def effect_proven(self, action, before, after):
        if not self.placed:
            raise Uncertain("Pose non prouvée.")


class PlacingConfigTests(unittest.TestCase):
    def test_placing_is_validated_but_stays_out_of_the_config(self):
        with tempfile.TemporaryDirectory() as folder:
            plain = Config.load(write_config(folder))
            with_key = Config.load(write_config(folder, placing=PLACING))
            self.assertEqual(asdict(plain), asdict(with_key))
            permission = load_placing(write_config(folder, placing=PLACING), with_key.zone)
            self.assertEqual(permission.blocks, frozenset({"minecraft:cobblestone"}))
            self.assertIsNone(load_placing(write_config(folder), plain.zone))
            for bad in ({"blocks": []}, {"blocks": ["minecraft:stone"], "radius": 50}, {"other": 1}):
                with self.subTest(bad=bad), self.assertRaises(Uncertain):
                    Config.load(write_config(folder, placing=bad))


class EnginePlacingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = write_config(folder.name, placing=PLACING)
        self.config = Config.load(path)
        self.permission = load_placing(path, self.config.zone, tuple(self.config.chests))

    def engine(self, **options):
        backend = FakeBackend(self.permission, **options)
        engine = Engine(self.config, backend)
        return engine, backend

    def test_the_capability_is_offered_only_with_a_session_permission(self):
        engine, backend = self.engine()
        self.assertEqual([entry["name"] for entry in engine.capabilities()], ["place_block"])
        entry = engine.capabilities()[0]
        self.assertEqual(set(entry["parameters"]["required"]), {"target", "item"})
        backend.placing = None
        self.assertEqual(engine.capabilities(), [])

    def test_a_confirmed_placement(self):
        engine, backend = self.engine()
        result = engine.propose("place_block", {"target": TARGET, "item": "minecraft:cobblestone"}, engine.observe())
        self.assertEqual(result["status"], "confirmed")
        self.assertEqual(backend.executed[0].target, tuple(TARGET))
        self.assertEqual(backend.executed[0].item, "minecraft:cobblestone")
        self.assertIsNone(engine.pending)

    def test_a_target_outside_the_zone_is_refused_before_any_input(self):
        engine, backend = self.engine()
        result = engine.propose("place_block", {"target": [40, 64, 0], "item": "minecraft:cobblestone"},
                                engine.observe())
        self.assertEqual(result["status"], "refused")  # précondition du moteur : aucune entrée
        self.assertEqual(backend.executed, [])
        self.assertIsNone(engine.pending)

    def test_a_backend_refusal_carries_its_precise_code(self):
        engine, backend = self.engine(outcome="no_support")
        result = engine.propose("place_block", {"target": TARGET, "item": "minecraft:cobblestone"}, engine.observe())
        self.assertEqual((result["status"], result["code"], result.get("detail_code")),
                         ("refused", "precondition", "no_support"))
        self.assertIsNone(engine.pending)

    def test_an_absent_placement_stays_pending_until_the_block_is_seen(self):
        engine, backend = self.engine(outcome="absent")
        result = engine.propose("place_block", {"target": TARGET, "item": "minecraft:cobblestone"}, engine.observe())
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"))
        self.assertIsNotNone(engine.pending)
        self.assertEqual(engine.reconcile()["status"], "uncertain")
        refused = engine.propose("place_block", {"target": TARGET, "item": "minecraft:cobblestone"}, engine.latest)
        self.assertNotEqual(refused["status"], "confirmed")
        self.assertEqual(len(backend.executed), 1)  # jamais de seconde pose sans réconciliation
        backend.placed = True  # le bloc apparaît (latence du serveur)
        self.assertEqual(engine.reconcile()["status"], "confirmed")
        self.assertIsNone(engine.pending)


class ScreenControlPlacingTests(unittest.TestCase):
    """Refus de ``ScreenControl`` avant toute entrée (objet construit sans fenêtre ni entrées)."""

    def control(self, placing):
        from runtime.screen_control import ScreenControl

        control = ScreenControl.__new__(ScreenControl)
        control.__dict__.update(qualified=frozenset({"place_block"}), suspended=None, batch_pending=None,
                                stack_pending=None, placing=placing, terrain=TerrainMap(), _held_seen={},
                                observer=SimpleNamespace(last_read=None),
                                place_settings=PlaceSettings(), calibration=lambda: None)
        return control

    def before(self):
        reading = Reading((0.0, 64.0, 0.0), 0.0, 30.0, "minecraft:overworld", "jour", "jeu", True, False, None)
        return Observation("fake", 1, reading, time.monotonic())

    def action(self):
        from minecraftia.navigation import Action

        return Action("place_block", target=tuple(TARGET), item="minecraft:cobblestone")

    def test_no_permission_and_unknown_held_item_are_refused_without_input(self):
        permission = PlacePermission(frozenset({"minecraft:cobblestone"}), None, None, frozenset())
        for placing, code in ((None, "placing_not_permitted"), (permission, "held_unknown")):
            with self.subTest(code=code), self.assertRaises(PlaceRefused) as caught:
                self.control(placing)._place_request(self.action(), self.before())
            self.assertEqual(caught.exception.code, code)
            self.assertFalse(getattr(caught.exception, "emitted", False))


    def test_held_item_reads_the_hotbar_of_the_same_reading_only(self):
        control = self.control(None)
        before = self.before()
        hotbar = hotbar_reading(0, {0: ("minecraft:cobblestone", 12)})
        control.observer = SimpleNamespace(last_read=SimpleNamespace(observation=SimpleNamespace(seq=before.tick),
                                                                     hotbar=hotbar))
        self.assertEqual(control.held_item(before), Held("minecraft:cobblestone", 12, 0))
        control.observer = SimpleNamespace(last_read=SimpleNamespace(observation=SimpleNamespace(seq=before.tick + 1),
                                                                     hotbar=hotbar_reading(0, {})))
        self.assertEqual(control.held_item(before), Held("minecraft:cobblestone", 12, 0))  # déjà lu pour elle
        later = Observation("fake", before.tick + 5, before.reading, time.monotonic())
        self.assertIsNone(control.held_item(later))  # lecture d'un autre numéro : inconnu


def valid(value):
    return Field.valid(value, Source.SCREEN, 1.0, 0.0, "test")


def hotbar_reading(selected, contents, unknown=()):
    slots = []
    for index in range(9):
        if index in unknown:
            gone = Field.unknown(Quality.UNREADABLE, 0.0, "test")
            slots.append(HotbarSlot(index, gone, gone))
            continue
        item, count = contents.get(index, (None, None))
        slots.append(HotbarSlot(index, valid(item), valid(count)))
    chosen = valid(selected) if selected is not None else Field.unknown(Quality.UNREADABLE, 0.0, "test")
    return HotbarReading(chosen, tuple(slots), valid(contents.get(selected, (None,))[0]))


class HeldFromHotbarTests(unittest.TestCase):
    def test_main_hand_from_the_selected_slot(self):
        self.assertEqual(held_from_hotbar(hotbar_reading(2, {2: ("minecraft:dirt", 5)})), Held("minecraft:dirt", 5, 2))
        self.assertEqual(held_from_hotbar(hotbar_reading(1, {})), Held(None, 0, 1))
        self.assertIsNone(held_from_hotbar(None))
        self.assertIsNone(held_from_hotbar(hotbar_reading(None, {})))
        self.assertIsNone(held_from_hotbar(hotbar_reading(3, {}, unknown=(3,))))
        unread = hotbar_reading(0, {0: ("minecraft:dirt", 5)})
        slots = (HotbarSlot(0, valid("minecraft:dirt"), Field.unknown(Quality.UNREADABLE, 0.0, "test")),
                 *unread.slots[1:])
        self.assertEqual(held_from_hotbar(HotbarReading(unread.selected, slots, unread.main_hand)),
                         Held("minecraft:dirt", None, 0))


if __name__ == "__main__":
    unittest.main()
