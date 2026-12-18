"""Réconciliation d'une pose incertaine (docs/monde-poser.md, P9) : l'objet tenu lu avant l'impulsion suit l'attente,
même quand la mémoire bornée par numéro de lecture l'a oublié. Simulation seulement."""

import time
import unittest
from types import SimpleNamespace

from minecraftia.block_place import Held, PlaceSettings
from minecraftia.engine import Observation
from minecraftia.navigation import Action
from minecraftia.screen_observation import Field, Source
from minecraftia.state import Reading, Uncertain
from minecraftia.terrain import TerrainMap

TARGET = (1, 64, 2)
ITEM = "minecraft:cobblestone"


def valid(value):
    return Field.valid(value, Source.SCREEN, 1.0, 0.0, "test")


def observation(tick):
    reading = Reading((0.0, 64.0, 0.0), 0.0, 30.0, "minecraft:overworld", "jour", "jeu", True, False, TARGET)
    return Observation("fake", tick, reading, time.monotonic())


class PlaceReconcileTests(unittest.TestCase):
    def control(self, *, track_target=TARGET, track_id=ITEM):
        from runtime.screen_control import ScreenControl

        control = ScreenControl.__new__(ScreenControl)
        control.__dict__.update(qualified=frozenset({"place_block"}), suspended=None, batch_pending=None,
                                stack_pending=None, placing=None, terrain=TerrainMap(), _held_seen={},
                                _place_held_before=None, last_place=None,
                                observer=SimpleNamespace(last_read=None), place_settings=PlaceSettings())
        track = SimpleNamespace(target_block=valid(track_target), target_id=valid(track_id))
        control._place_track = lambda: track
        return control

    def action(self):
        return Action("place_block", target=TARGET, item=ITEM)

    def test_held_before_kept_with_the_pending_effect_proves_the_placement(self):
        control = self.control()
        before, after = observation(1), observation(60)
        control._held_seen = {60: Held(ITEM, 3, 0)}  # la lecture d'avant est sortie de la mémoire bornée
        with self.assertRaises(Uncertain):
            control._place_proven(self.action(), before, after)
        control._place_held_before = (TARGET, ITEM, Held(ITEM, 4, 0))
        control._place_proven(self.action(), before, after)  # bloc visé, identifiant et quantité -1 : prouvé

    def test_a_kept_value_of_another_placement_is_not_used(self):
        control = self.control()
        control._held_seen = {60: Held(ITEM, 3, 0)}
        control._place_held_before = ((9, 64, 9), ITEM, Held(ITEM, 4, 0))
        with self.assertRaises(Uncertain):
            control._place_proven(self.action(), observation(1), observation(60))

    def test_a_count_drop_in_another_slot_proves_nothing(self):
        control = self.control()
        control._held_seen = {60: Held(ITEM, 3, 5)}
        control._place_held_before = (TARGET, ITEM, Held(ITEM, 4, 0))
        with self.assertRaises(Uncertain):
            control._place_proven(self.action(), observation(1), observation(60))

    def test_the_block_must_still_be_seen_at_the_target(self):
        control = self.control(track_id="minecraft:dirt")
        control._held_seen = {60: Held(ITEM, 3, 0)}
        control._place_held_before = (TARGET, ITEM, Held(ITEM, 4, 0))
        with self.assertRaises(Uncertain):
            control._place_proven(self.action(), observation(1), observation(60))

    def test_last_stack_becomes_an_empty_hand(self):
        control = self.control()
        control._held_seen = {60: Held(None, 0, 0)}
        control._place_held_before = (TARGET, ITEM, Held(ITEM, 1, 0))
        control._place_proven(self.action(), observation(1), observation(60))


if __name__ == "__main__":
    unittest.main()
