"""Seau : décisions pures (``minecraftia.bucket``), backend écran (``runtime.screen_bucket``) et moteur (SEA-01). **En
simulation** : ``ScreenInputs`` réel, bureau simulé, monde de ``bucket_sim`` ; aucune fenêtre, aucune entrée réelle."""

import sys
import unittest
import unittest.mock
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_boat import ScreenBoater
from runtime.screen_bucket import BUCKET_CAPABILITIES, ScreenBucketer, bucket_sight
from runtime.screen_control import INTERNAL_QUALIFIED, InputAborted, ScreenControl
from runtime.screen_tracker import aimed_block

import screen_fixtures as fx
import test_screen_track as tracks
from boat_sim import SimBoat
from bucket_sim import BucketWorld
from minecraftia.bucket import (
    ABSENT,
    BUCKET,
    DONE,
    FILLED,
    FLUID_ONLY,
    HELD_ONLY,
    PARTIAL,
    RENEWED,
    SOURCES,
    BucketRequest,
    flammable,
    judge,
    pour_zone,
)
from minecraftia.engine import RULES, Engine, Stopped, plan_bucket
from minecraftia.screen_f3 import DEFAULT_FORMAT, ENTITY_CUT, read_f3
from minecraftia.screen_input import InputRefused, resolve_binding
from minecraftia.screen_observation import Field, Quality
from minecraftia.state import FocusLost, Uncertain
from minecraftia.water_map import LAVA, WATER
from test_screen_swim import ASHORE, CONFIG, SwimCase, WaterObserver
from test_water_map import field
from water_sim import DIMENSION, STONE

AT = (103, 64, 100)  # case creusée dans le sol, à trois blocs du joueur
BESIDE = (104, 64, 100)  # bloc plein derrière elle, seul appui visible du joueur
WATER_ID, LAVA_ID = SOURCES[WATER], SOURCES[LAVA]
FULL_WATER = FILLED[WATER]
NETHER = "minecraft:the_nether"


class JudgeTests(unittest.TestCase):
    def test_only_the_two_proofs_together_are_a_success(self):
        cases = {(True, True): DONE, (False, False): ABSENT, (True, False): HELD_ONLY, (False, True): FLUID_ONLY,
                 (None, True): PARTIAL, (True, None): PARTIAL, (None, None): PARTIAL, (False, None): PARTIAL}
        for (held, fluid), expected in cases.items():
            with self.subTest(held=held, fluid=fluid):
                self.assertEqual(judge(held, fluid), expected)

    def test_with_a_known_renewal_only_a_full_bucket_counts(self):
        cases = {(True, True): DONE, (True, False): RENEWED, (True, None): RENEWED, (False, True): FLUID_ONLY,
                 (False, False): ABSENT, (None, True): PARTIAL, (None, False): PARTIAL}
        for (held, fluid), expected in cases.items():
            with self.subTest(held=held, fluid=fluid):
                self.assertEqual(judge(held, fluid, True), expected)

    def test_flammable_blocks_are_known_by_their_name(self):
        for block in ("minecraft:oak_planks", "minecraft:birch_leaves", "minecraft:white_wool", "minecraft:tnt",
                      "minecraft:short_grass", "minecraft:coal_block", "chest", "biomes:palm_planks"):
            self.assertTrue(flammable(block), block)
        for block in ("minecraft:stone", "minecraft:grass_block", "minecraft:sand", "minecraft:obsidian", None):
            self.assertFalse(flammable(block), block)


class ZoneTests(unittest.TestCase):
    def zone(self, at, *, holes=(), dimension=DIMENSION, change=lambda terrain: None):
        terrain, _ = BucketWorld(fx.FakeClock(), ASHORE, holes=holes).maps()
        change(terrain)
        return pour_zone(terrain, BucketRequest("empty", LAVA, at, True, dimension))

    def test_lava_stays_in_a_pit_and_spreads_on_the_flat(self):
        self.assertEqual(self.zone(AT, holes=[AT]), ((AT,), ()))
        for dimension, cells in ((DIMENSION, 41), (NETHER, 145)):  # losange de 4 cases, 8 dans le Nether
            with self.subTest(dimension):
                zone, unknown = self.zone((102, 65, 100), dimension=dimension)
                self.assertEqual((len(zone), unknown), (cells, ()))

    def test_an_unknown_or_hollow_border_is_reported(self):
        below = (103, 63, 100)
        self.assertEqual(self.zone(AT, holes=[AT], change=lambda terrain: terrain.cells.pop(below))[1], (below,))
        self.assertEqual(self.zone(AT, holes=[AT], change=lambda terrain: terrain.placed(
            below, "minecraft:torch", 2.0))[1], (below,))

    def test_a_fall_is_followed_only_so_far(self):
        def shaft(terrain):
            for y in range(45, 65):
                terrain.cleared((103, y, 100), 2.0)
                for x, z in ((102, 100), (104, 100), (103, 99), (103, 101)):
                    terrain.placed((x, y, z), STONE, 2.0)
        zone, unknown = self.zone(AT, change=shaft)
        self.assertEqual((min(cell[1] for cell in zone), unknown), (52, ((103, 51, 100),)))


class BucketCase(SwimCase):
    def build(self, position=ASHORE, *, zone_ok=lambda position: True, **options):
        self.clock = fx.FakeClock()
        self.profile = fx.options_profile("options_default_qwerty.txt")
        codes = {resolve_binding(self.profile, "key.use"): "use"}
        self.world = BucketWorld(self.clock, position, codes=codes, **options)
        self.terrain, self.fluids = self.world.maps()
        self.desktop, self.keys, self.turns = fx.FakeDesktop(self.clock), [], 0
        self.zone_ok = zone_ok

        def on_input(event):
            if event[0] in ("key", "button"):
                self.keys.append((self.clock(), codes[event[1]], event[2]))
            self.world.on_input(event)
        self.desktop.on_input = on_input
        self.inputs = fx.screen_inputs(self.desktop, fx.FakeFrameSource(self.clock), clock=self.clock)
        self.current = ScreenBucketer(self.inputs, self.world.scan, self.turn, self.profile, self.terrain, self.fluids,
                                      zone_ok=lambda position: self.zone_ok(position))
        return self.current

    def source(self, fluid=WATER, **options):
        """Seau vide, source à ``AT``."""
        return self.build(fluids={AT: SOURCES[fluid]}, **options)

    def pit(self, fluid=WATER, **options):
        """Seau plein, case ``AT`` creuse et vide."""
        return self.build(**{"holes": [AT], "slots": ((FILLED[fluid], 1),), **options})

    def turn(self, yaw, pitch):
        self.turns += 1
        self.clock.advance(0.1)
        self.world.run()
        self.world.yaw, self.world.pitch = yaw, pitch

    def ask(self, action, fluid=WATER, at=AT, *, explicit=True, dimension=DIMENSION):
        request = BucketRequest(action, fluid, at, explicit and action == "empty" and fluid == LAVA, dimension)
        return self.current.perform(lambda bucketer: bucketer.transfer(request))

    def reread(self):
        """Réconciliation : lectures seules."""
        count, turns = len(self.keys), self.turns
        self.current.perform(ScreenBoater.reconcile)
        self.assertEqual((len(self.keys), self.turns), (count, turns))

    def ended(self, status, reason, held=None):
        report = self.current.report()
        self.assertEqual((report["status"], report["reason"]), (status, reason), report)
        if held is not None:
            self.assertEqual(report["held"][1], {"item": held[0], "count": held[1]})
        self.assertEqual((self.world.uses, len(self.pressed("use"))), (1, 1))
        self.assertEqual(self.world.opened, 0)
        self.released()
        return report

    def refused(self, code, request):
        """Refus avant l'appui : aucun bouton n'est pressé."""
        with self.assertRaises(InputRefused) as caught:
            request()
        self.assertEqual((caught.exception.code, self.keys, self.world.uses), (code, [], 0))
        self.assertFalse(getattr(caught.exception, "emitted", False))
        self.assertEqual((self.current.status, self.current.pressed), ("refused", False))

    def later(self, change):
        """``change`` pendant le regard, donc entre les deux lectures complètes."""
        self.when(lambda world: world.pitch > 0 or self.turns > 0, change)


class FillTests(BucketCase):
    def test_one_press_takes_the_source(self):
        for fluid in (WATER, LAVA):
            with self.subTest(fluid):
                self.source(fluid)
                self.ask("fill", fluid)
                self.ended("filled", "filled", (FILLED[fluid], 1))
                self.assertEqual(self.world.fluids, {})

    def test_from_a_stack_the_full_bucket_goes_to_another_slot(self):
        self.source(slots=((BUCKET, 3), (STONE, 5)))
        self.ask("fill")
        self.ended("filled", "filled", (BUCKET, 2))
        self.assertEqual(self.world.slots[:3], [(BUCKET, 2), (STONE, 5), (FULL_WATER, 1)])

    def test_a_full_bucket_that_is_not_found_is_no_success(self):
        self.source(slots=((BUCKET, 3),), anomaly="dropped")
        self.ask("fill")
        self.ended("uncertain", "effect_unproven")
        self.reread()
        self.ended("stopped", "effect_unknown", (BUCKET, 2))

    def test_refusals_press_nothing(self):
        def entity(world):
            boat = SimBoat(102.5, 65.0, 100.5, "minecraft:pig")
            boat.tick = lambda *_: None
            world.boats.append(boat)
        cases = (
            ("unseen_source", lambda: self.fluids.cells.pop(AT)),
            ("not_a_source", lambda: self.fluids.observe(AT, "minecraft:flowing_water", 2.0)),
            ("out_of_zone", lambda: setattr(self, "zone_ok", lambda position: position[0] < 103)),
            ("unreadable", lambda: setattr(self.world, "blind", lambda now: True)),
            ("held_unknown", lambda: self.world.slots.__setitem__(0, None)),
            ("held_unknown", lambda: self.world.slots.__setitem__(0, (BUCKET, None))),
            ("bucket_not_held", lambda: self.world.slots.__setitem__(0, (FULL_WATER, 1))),
            ("hotbar_unread", lambda: self.world.slots.__setitem__(slice(0, 2), [(BUCKET, 2), None])),
            ("no_free_slot", lambda: self.world.slots.__setitem__(slice(None), [(BUCKET, 2), *[(STONE, 1)] * 8])),
            ("lava_near", lambda: self.fluids.observe((101, 64, 100), LAVA_ID, 2.0)),
            ("target_hidden", lambda: self.terrain.placed((102, 65, 100), STONE, 2.0)),
            ("entity_unreadable", lambda: setattr(self.world, "entity_read", False)),
            ("entity_in_the_way", lambda: entity(self.world)),
            ("target_unread", lambda: setattr(self.world, "block_read", False)),
            ("interactive_target", lambda: self.world.ids.__setitem__(BESIDE, "minecraft:barrel")),
            ("support_refused", lambda: self.world.ids.__setitem__(BESIDE, "minecraft:cauldron")),
            ("fluid_unread", lambda: setattr(self.world, "fluid_read", False)),
            ("held_changed", lambda: self.later(lambda world: world.slots.__setitem__(0, (BUCKET, 2)))),
            ("source_unconfirmed", lambda: self.later(lambda world: world.fluids.clear())),
            ("moved", lambda: self.later(lambda world: world.position.__setitem__(2, 100.7))))
        for code, change in cases:
            with self.subTest(code):
                self.source()
                change()
                self.refused(code, lambda: self.ask("fill"))

    def test_an_entity_line_out_of_the_screen_does_not_forbid_the_click(self):
        """Devant de la pierre, à l'échelle 4, la ligne d'entité sort de l'écran : le seau était toujours refusé (vu en
        jeu). Un titre d'entité dont le nom est coupé, lui, interdit le clic."""
        for changes, code in (({"entity_hidden": True}, None),
                              ({"entity_hidden": True, "entity_unnamed": True}, "entity_in_the_way"),
                              ({}, "entity_unreadable")):
            with self.subTest(changes):
                self.source()
                scan = self.current.scan
                self.current.scan = lambda since, scan=scan, changes=changes: replace(
                    scan(since), entity_known=False, entity=None, **changes)
                if code:
                    self.refused(code, lambda: self.ask("fill"))
                else:
                    self.ask("fill")
                    self.assertEqual(self.current.report()["status"], "filled")

    def test_the_place_of_the_player_is_judged(self):
        for code, at in (("out_of_reach", (105, 64, 100)), ("player_in_target", (100, 65, 100))):
            with self.subTest(code):
                self.build(fluids={at: WATER_ID})
                self.refused(code, lambda at=at: self.ask("fill", at=at))


class RenewingTests(BucketCase):
    """Eau qui se renouvelle (décision du joueur, 2026-12-23) : le seau relu plein suffit ; l'eau est toujours là."""

    NORTH, SOUTH = (103, 64, 99), (103, 64, 101)
    RIVER = {(103, 64, z): WATER_ID for z in (99, 100, 101)}
    LAKE = {(x, 64, z): WATER_ID for x in range(102, 107) for z in range(98, 103)}

    def forget(self, *cells):
        """Voisines jamais vues : ni bloc ni fluide connus."""
        for cell in cells:
            self.terrain.cells.pop(cell, None)
            self.fluids.cells.pop(cell, None)

    def proven(self, proof, present, held=(FULL_WATER, 1)):
        report = self.ended("filled", "filled", held)
        self.assertEqual((report["proof"], report["fluid_present"]), (proof, present), report)

    def test_a_full_bucket_is_enough_in_a_river_or_a_lake(self):
        for fluids in (self.RIVER, self.LAKE):
            with self.subTest(cells=len(fluids)):
                self.build(fluids=fluids)
                self.ask("fill")
                self.proven("held_renewing", True)
                self.assertEqual((self.world.fluids, self.turns), (fluids, 1))

    def test_from_a_stack_both_items_are_counted(self):
        self.build(fluids=self.LAKE, slots=((BUCKET, 3), (STONE, 5)))
        self.ask("fill")
        self.proven("held_renewing", True, (BUCKET, 2))
        self.assertEqual(self.world.slots[2], (FULL_WATER, 1))
        self.build(fluids=self.LAKE, slots=((BUCKET, 3),), anomaly="dropped")
        self.ask("fill")
        self.ended("uncertain", "effect_unproven")
        self.reread()
        self.assertIsNone(self.ended("stopped", "effect_unknown", (BUCKET, 2))["proof"])

    def test_a_bucket_still_empty_is_never_a_success_in_a_lake(self):
        self.build(fluids=self.LAKE, anomaly="nothing")
        self.ask("fill")
        self.assertIsNone(self.ended("stopped", "no_effect", (BUCKET, 1))["proof"])
        self.build(fluids=self.LAKE, anomaly="fluid_only")
        self.ask("fill")
        self.ended("uncertain", "effect_unproven")
        self.reread()
        self.assertIsNone(self.ended("stopped", "held_unchanged", (BUCKET, 1))["proof"])

    def test_the_ordinary_proof_is_kept_without_a_known_renewal(self):
        self.source()
        self.ask("fill")
        self.proven("held_and_fluid", False)
        self.source()
        self.forget(self.NORTH, self.SOUTH)  # renouvellement douteux, mais l'eau a disparu
        self.ask("fill")
        self.proven("held_and_fluid", False)
        self.source(anomaly="held_only")  # bassin connu : l'eau restée là ne prouve rien
        self.ask("fill")
        self.ended("uncertain", "effect_unproven")

    def test_doubtful_neighbours_are_read_after_the_press(self):
        self.build(fluids={AT: WATER_ID, self.NORTH: WATER_ID, BESIDE: WATER_ID})
        self.forget(self.NORTH, BESIDE)
        self.ask("fill")
        self.proven("held_renewing", True)
        self.assertGreater(self.turns, 1)

    def test_a_doubt_that_stays_is_a_known_failure_never_sent_again(self):
        for name, change in (("pierre", lambda: None), ("illisible", lambda: self.when(
                lambda world: self.turns > 1, lambda world: setattr(world, "fluid_read", False)))):
            with self.subTest(name):
                self.source(anomaly="held_only")
                self.forget(self.NORTH, BESIDE)
                change()
                self.ask("fill")
                report = self.ended("stopped", "renewal_unproven", (FULL_WATER, 1))
                self.assertEqual((report["proof"], report["fluid_present"], bool(report["doubts"])),
                                 (None, True, name == "illisible"))

    def test_after_an_interruption_a_doubt_is_settled_by_readings_alone(self):
        self.source(anomaly="held_only")
        self.forget(self.NORTH, BESIDE)
        self.when(lambda world: "use" in world.keys, lambda world: setattr(self.desktop, "stop_file", True))
        with self.assertRaises(InputAborted):
            self.ask("fill")
        self.desktop.stop_file = False
        self.reread()
        self.ended("stopped", "renewal_unproven", (FULL_WATER, 1))

    def test_lava_and_pouring_always_need_both_proofs(self):
        for action, fluid in (("fill", LAVA), ("empty", WATER)):
            with self.subTest(action=action):
                (self.source if action == "fill" else self.pit)(fluid, anomaly="held_only")
                for cell in (self.NORTH, self.SOUTH):  # deux sources d'eau voisines sur la carte
                    self.fluids.observe(cell, WATER_ID, 2.0)
                self.ask(action, fluid)
                self.ended("uncertain", "effect_unproven")
                self.reread()
                self.assertIsNone(self.ended("stopped", "fluid_unchanged")["proof"])


class EmptyTests(BucketCase):
    def test_one_press_puts_the_source_in_the_cell(self):
        for fluid in (WATER, LAVA):
            with self.subTest(fluid):
                self.pit(fluid)
                self.ask("empty", fluid)
                self.ended("emptied", "emptied", (BUCKET, 1))
                self.assertEqual(self.world.fluids, {AT: SOURCES[fluid]})

    def test_a_source_hidden_by_its_own_flow_is_looked_at_again(self):
        at = (103, 65, 100)
        self.pit(holes=(), spread=True)
        self.ask("empty", at=at)
        self.ended("emptied", "emptied", (BUCKET, 1))
        self.assertEqual((self.world.fluids[at], self.turns), (WATER_ID, 2))

    def test_water_is_never_poured_in_the_nether(self):
        self.pit()
        self.refused("evaporates", lambda: self.ask("empty", dimension=NETHER))
        self.assertEqual((self.turns, self.current.readings), (0, 0))

    def test_refusals_press_nothing(self):
        cases = (
            ("target_unknown", lambda: self.terrain.cells.pop(AT)),
            ("target_occupied", lambda: self.terrain.placed(AT, STONE, 2.0)),
            ("fluid_target", lambda: self.fluids.observe(AT, WATER_ID, 2.0)),
            ("bucket_not_held", lambda: self.world.slots.__setitem__(0, (BUCKET, 1))),
            ("stacked_buckets", lambda: self.world.slots.__setitem__(0, (FULL_WATER, 2))),
            ("no_support", lambda: self.terrain.cells.pop(BESIDE)),
            ("interactive_target", lambda: self.world.ids.__setitem__(BESIDE, "minecraft:chest")),
            ("support_unconfirmed", lambda: self.world.ids.__setitem__(BESIDE, "minecraft:oak_leaves")),
            ("target_not_empty", lambda: self.world.fluids.__setitem__(AT, "minecraft:flowing_water")),
            ("fluid_unread", lambda: setattr(self.world, "fluid_read", False)))
        for code, change in cases:
            with self.subTest(code):
                self.pit()
                change()
                self.refused(code, lambda: self.ask("empty"))


class LavaTests(BucketCase):
    """Lave versée : chaque garde seule en cause, le reste étant permis (``EmptyTests`` le montre)."""

    def pour(self, code, change=lambda: None, at=AT, **options):
        with self.subTest(code):
            self.pit(LAVA, holes=[at] if at[1] <= 64 else ())
            change()
            self.refused(code, lambda: self.ask("empty", LAVA, at, **options))
            self.assertEqual(self.world.fluids, {})

    def test_only_on_an_explicit_request(self):
        self.pour("lava_not_requested", explicit=False)

    def test_never_near_the_player(self):
        self.pour("player_too_close", at=(102, 64, 100))
        self.pour("player_too_close", at=(103, 65, 100))  # à plat : elle coulerait jusqu'à lui

    def test_never_without_a_known_way_back(self):
        def walls():
            for cell in ((99, 65, 100), (100, 65, 99), (100, 65, 101)):
                self.terrain.placed(cell, STONE, 2.0)
        self.pour("no_retreat", walls)

        def unknown():
            for cell in ((99, 65, 100), (100, 65, 99), (100, 65, 101)):
                del self.terrain.cells[cell]
        self.pour("no_retreat", unknown)

    def test_never_near_a_known_flammable_block(self):
        self.pour("flammable_near", lambda: self.terrain.placed((106, 65, 102), "minecraft:oak_planks", 2.0))

    def test_never_beside_an_unknown_cell(self):
        self.pour("surroundings_unknown", lambda: self.terrain.cells.pop((103, 63, 100)))
        self.pour("surroundings_unknown", lambda: self.terrain.placed((103, 64, 101), "minecraft:torch", 2.0))
        self.pour("target_unknown", lambda: self.terrain.cells.pop(AT))


class EffectTests(BucketCase):
    REQUESTS = (("fill", WATER), ("fill", LAVA), ("empty", WATER), ("empty", LAVA))

    def prepare(self, action, fluid, **options):
        (self.source if action == "fill" else self.pit)(fluid, **options)

    def test_a_press_without_any_effect_is_a_known_failure(self):
        for action, fluid in self.REQUESTS:
            with self.subTest(action=action, fluid=fluid):
                self.prepare(action, fluid, anomaly="nothing")
                self.ask(action, fluid)
                self.ended("stopped", "no_effect")

    def test_a_single_proof_is_uncertain_then_closed_by_readings_alone(self):
        for anomaly, reason in (("held_only", "fluid_unchanged"), ("fluid_only", "held_unchanged")):
            for action, fluid in self.REQUESTS:
                with self.subTest(anomaly=anomaly, action=action, fluid=fluid):
                    self.prepare(action, fluid, anomaly=anomaly)
                    self.ask(action, fluid)
                    self.ended("uncertain", "effect_unproven")
                    self.reread()
                    self.ended("stopped", reason, self.world.slots[0])  # objet tenu réellement relu

    def test_lost_readings_are_uncertain_then_settled(self):
        for action, fluid in self.REQUESTS:
            with self.subTest(action=action, fluid=fluid):
                self.prepare(action, fluid)
                self.when(lambda world: "use" in world.keys,
                          lambda world: setattr(world, "blind", lambda now: True))
                self.ask(action, fluid)
                self.ended("uncertain", "effect_unproven")
                self.reread()
                self.ended("uncertain", "effect_unproven")  # toujours illisible : rien n'est conclu
                self.world.blind = lambda now: False
                self.reread()
                done = "filled" if action == "fill" else "emptied"
                self.ended(done, done)

    def test_a_reading_older_than_the_press_proves_nothing(self):
        self.source()
        self.current.scan = lambda since: replace(self.world.scan(since), at=0.0)
        self.ask("fill")
        self.ended("uncertain", "effect_unproven")

    def test_stop_focus_or_error_send_nothing_more_then_readings_settle(self):
        def broken(now):
            raise RuntimeError("panne")
        effects = (("stopped", lambda: setattr(self.desktop, "stop_file", True)),
                   ("focus_lost", lambda: setattr(self.desktop, "lost_focus_at", self.clock())),
                   ("error", lambda: setattr(self.world, "blind", broken)))
        for code, effect in effects:
            for action, fluid in self.REQUESTS:
                with self.subTest(code=code, action=action, fluid=fluid):
                    self.prepare(action, fluid)
                    cut = []

                    def change(world, effect=effect, cut=cut):
                        cut.append(self.clock())
                        effect()
                    self.when(lambda world: "use" in world.keys, change)
                    with self.assertRaises((InputAborted, FocusLost, RuntimeError)):
                        self.ask(action, fluid)
                    report = self.ended("interrupted", code)
                    self.assertTrue(report["pressed"])
                    self.assertLess(self.clock() - cut[0], 0.5)
                    self.assertEqual(self.turns, 1)
                    self.desktop.stop_file, self.desktop.lost_focus_at = False, None
                    self.world.blind = lambda now: False
                    self.reread()
                    done = "filled" if action == "fill" else "emptied"
                    self.ended(done, done)

    def test_an_unknown_binding_is_refused_before_the_gaze_moves(self):
        self.source()
        text = (ROOT / "tests" / "data" / "options_default_qwerty.txt").read_text(encoding="utf-8")
        kept = [line for line in text.splitlines() if not line.startswith("key_key.use:")]
        self.current.profile = fx.options_profile(None, text="\n".join(kept) + "\n")
        self.refused("unknown_binding", lambda: self.ask("fill"))
        self.assertEqual(self.turns, 0)


# -- moteur --

def known(value):
    return SimpleNamespace(ok=True, value=value)


class BucketObserver(WaterObserver):
    """``WaterObserver`` dont les lectures complètes portent les lignes de F3 et la barre rapide utiles au seau. Comme
    la vraie lecture (``F3Format.block_type``), ``target_type`` ne nomme que les stations : ``None`` valide ailleurs."""

    def observe(self, *, not_before=0.0):
        state, sight = super().observe(), self.world.sight()
        kind = None if sight.block_id is None else DEFAULT_FORMAT.block_type(sight.block_id)
        self.last_read.f3 = SimpleNamespace(
            position=field(sight.position), yaw=field(sight.yaw), pitch=field(sight.pitch), dimension=known(DIMENSION),
            target_block=known(sight.block), target_type=known(kind), target_entity=known(sight.entity),
            target_fluid=field(sight.fluid))
        self.last_read.hotbar = SimpleNamespace(selected=known(0), slots=tuple(
            SimpleNamespace(item=known(item), count=known(count)) for item, count in self.world.slots))
        return state

    def observe_report(self, park=None, *, not_before=0.0):
        self.observe()
        return self.last_read


class EngineTests(BucketCase):
    def start(self, prepare):
        prepare(self)
        self.control = control = ScreenControl(BucketObserver(self.world, self.profile, self.clock), self.inputs)
        control.internal = frozenset(BUCKET_CAPABILITIES)
        control.terrain, control.fluids = self.terrain, self.fluids
        control.calibration = lambda: SimpleNamespace(yaw=SimpleNamespace(degrees_per_count=self.world.gain))

        def look_by(*, to, **_):
            self.turn(*to)
            return SimpleNamespace(status="aligned", reason="", impulses=1)
        control.look_by = look_by
        self.aim = lambda block, name: (block, name)  # ce que la lecture réduite dit du bloc visé
        self.aims = []  # clics déjà faits à chaque lecture réduite

        def track():
            self.aims.append(self.world.uses)
            block = self.world.block_hit()
            seen, name = self.aim(block, None if block is None else self.world.block(block))
            return SimpleNamespace(usable=True, target_block=field(seen), target_id=field(name))
        control._tracker = SimpleNamespace(layout=None, read=track)
        patch = unittest.mock.patch("minecraftia.engine.time",
                                    SimpleNamespace(monotonic=self.clock, sleep=self.clock.advance))
        patch.start()
        self.addCleanup(patch.stop)
        self.engine = Engine(CONFIG, control)
        self.engine.started = True  # l'origine de départ est vérifiée ailleurs
        self.clock.advance(0.2)
        self.world.run()

    def propose(self, name, internal=True, *, at=AT, **args):
        return self.engine.propose(name, {"at": list(at), **args}, self.engine.observe(), internal=internal)

    def presses(self):
        return len([entry for entry in self.keys if entry[2]])

    def test_filling_and_emptying_are_confirmed_by_the_engine(self):
        for prepare, name, args, status in (
                (lambda case: case.source(), "fill_bucket", {"fluid": WATER}, "filled"),
                (lambda case: case.source(LAVA), "fill_bucket", {"fluid": LAVA}, "filled"),
                (lambda case: case.pit(), "empty_bucket", {"fluid": WATER}, "emptied"),
                (lambda case: case.pit(LAVA), "empty_bucket", {"fluid": LAVA, "explicit": True}, "emptied")):
            with self.subTest(name=name, args=args):
                self.start(prepare)
                result = self.propose(name, **args)
                self.assertEqual((result["status"], result.get("bucket", {}).get("status")), ("confirmed", status),
                                 result)
                self.assertEqual((self.presses(), self.engine.pending), (1, None))
                self.assertEqual(set(self.aims), {0})  # le bloc visé n'est nommé qu'avant l'appui
        self.assertEqual(self.control.fluids.state(AT), LAVA)  # la lave versée entre dans la carte

    REQUESTS = (("fill_bucket", lambda case: case.source()), ("empty_bucket", lambda case: case.pit()))

    def held_back(self, code, name):
        """Demande refusée avant toute entrée, rien en attente."""
        result = self.propose(name, fluid=WATER)
        self.assertEqual((result["status"], result["bucket"]["reason"], result["bucket"]["pressed"]),
                         ("refused", code, False), result)
        self.assertEqual((self.keys, self.world.uses, self.engine.pending), ([], 0, None))

    def test_an_aim_that_is_unread_interactive_doubtful_or_an_entity_presses_nothing(self):
        def beside(block):
            return lambda: self.world.ids.__setitem__(BESIDE, block)

        def reads(aim):
            return lambda: setattr(self, "aim", aim)

        def unreadable(block, name):
            raise Uncertain("bande illisible")

        def entity():
            pig = SimBoat(102.5, 65.0, 100.5, "minecraft:pig")
            pig.tick = lambda *_: None
            self.world.boats.append(pig)
        cases = (("target_unread", reads(lambda block, name: (block, None))),
                 ("target_unread", reads(lambda block, name: (None, None))),
                 ("target_unread", reads(lambda block, name: ((104, 64, 101), name))),
                 ("target_unread", reads(unreadable)),
                 ("interactive_target", beside("minecraft:chest")),  # nommé par la lecture complète
                 ("interactive_target", beside("minecraft:barrel")),  # par la lecture réduite seule
                 ("interactive_target", beside("minecraft:oak_door")),
                 ("support_refused", beside("minecraft:lectern")),
                 ("support_refused", beside("autre:machine")),
                 ("entity_in_the_way", entity))
        for name, prepare in self.REQUESTS:
            for index, (code, change) in enumerate(cases):
                with self.subTest(name=name, code=code, index=index):
                    self.start(prepare)
                    change()
                    self.held_back(code, name)

    def test_a_stop_or_a_lost_focus_while_the_block_is_named_presses_nothing(self):
        for name, prepare in self.REQUESTS:
            for code, error in (("stopped", Stopped("F8")), ("focus_lost", FocusLost("fenêtre"))):
                with self.subTest(name=name, code=code):
                    self.start(prepare)

                    def cut(block, seen, error=error):
                        if self.turns:  # regard déjà posé : dernière lecture avant l'appui
                            raise error
                        return block, seen
                    self.aim = cut
                    self.held_back(code, name)
                    self.assertEqual(self.turns, 1)

    def test_internal_only(self):
        self.start(lambda case: case.source())
        self.engine.observe()
        self.assertFalse(set(BUCKET_CAPABILITIES) & set(RULES))
        self.assertLessEqual(set(BUCKET_CAPABILITIES), set(INTERNAL_QUALIFIED))
        self.assertEqual({entry["name"] for entry in self.engine.internal_capabilities()}, set(BUCKET_CAPABILITIES))
        self.assertEqual(self.propose("fill_bucket", internal=False, fluid=WATER)["status"], "refused")
        self.assertEqual(self.keys, [])

    def test_the_engine_refuses_lava_without_a_request_the_nether_and_the_zone(self):
        self.start(lambda case: case.pit(LAVA))
        result = self.propose("empty_bucket", fluid=LAVA)
        self.assertEqual(result["status"], "refused")
        self.assertIn("lava_not_requested", result["reason"])
        self.assertEqual(self.propose("fill_bucket", at=(140, 64, 100), fluid=WATER)["status"], "refused")
        self.assertEqual((self.keys, self.turns), ([], 0))
        reading = replace(self.engine.observe().reading, dimension=NETHER)
        with self.assertRaisesRegex(Uncertain, "evaporates"):
            plan_bucket(CONFIG, reading, "empty_bucket", {"at": list(AT), "fluid": WATER})

    def test_a_refusal_carries_its_reason(self):
        self.start(lambda case: case.source())
        self.fluids.cells.pop(AT)
        result = self.propose("fill_bucket", fluid=WATER)
        self.assertEqual((result["status"], result["detail_code"], result["bucket"]["reason"]),
                         ("refused", "unseen_source", "unseen_source"), result)
        self.assertEqual((self.keys, self.engine.pending), ([], None))

    def test_a_lake_is_confirmed_by_the_bucket_and_an_unproven_doubt_leaves_nothing_pending(self):
        self.start(lambda case: case.build(fluids=RenewingTests.LAKE))
        result = self.propose("fill_bucket", fluid=WATER)
        self.assertEqual((result["status"], result["bucket"]["proof"], result["bucket"]["fluid_present"]),
                         ("confirmed", "held_renewing", True), result)
        self.assertEqual((self.presses(), self.engine.pending), (1, None))
        self.start(lambda case: case.source(anomaly="held_only"))
        for cell in ((103, 64, 99), BESIDE):
            del self.terrain.cells[cell]
        result = self.propose("fill_bucket", fluid=WATER)
        self.assertEqual((result["status"], result["bucket"]["reason"], result["bucket"]["proof"]),
                         ("failed", "renewal_unproven", None), result)
        self.assertEqual((self.presses(), self.engine.pending), (1, None))

    def test_a_basin_still_full_is_closed_as_a_failure_and_never_pressed_again(self):
        self.start(lambda case: case.source(anomaly="held_only"))
        self.assertEqual(self.propose("fill_bucket", fluid=WATER)["status"], "uncertain")
        self.assertIsNotNone(self.engine.pending)
        self.assertEqual(self.propose("fill_bucket", fluid=WATER)["status"], "refused")
        result = self.engine.reconcile()
        self.assertEqual((result["status"], result["bucket"]["reason"]), ("failed", "fluid_unchanged"), result)
        self.assertEqual(result["bucket"]["held"][1], {"item": FULL_WATER, "count": 1})
        self.assertEqual((self.engine.pending, self.world.uses, self.presses()), (None, 1, 1))

    def test_an_emergency_stop_is_settled_by_readings_alone(self):
        self.start(lambda case: case.pit(LAVA))
        self.when(lambda world: "use" in world.keys, lambda world: setattr(self.desktop, "stop_file", True))
        result = self.propose("empty_bucket", fluid=LAVA, explicit=True)
        self.assertEqual((result["status"], result["code"]), ("uncertain", "stopped"), result)
        self.released()
        self.desktop.stop_file, count, turns = False, len(self.keys), self.turns
        result = self.engine.reconcile()
        self.assertEqual((result["status"], result["bucket"]["status"]), ("confirmed", "emptied"), result)
        self.assertEqual((len(self.keys), self.turns, self.engine.pending), (count, turns, None))

    def test_a_reading_that_contradicts_the_proof_is_not_confirmed(self):
        self.start(lambda case: case.source())
        action = SimpleNamespace(label="fill_bucket")
        with self.assertRaises(Uncertain):  # aucune demande menée
            self.control.effect_proven(action, None, self.engine.observe())
        self.propose("fill_bucket", fluid=WATER)
        self.control.effect_proven(action, None, self.engine.observe())
        self.world.slots[0] = (BUCKET, 1)
        with self.assertRaises(Uncertain):
            self.control.effect_proven(action, None, self.engine.observe())

    def test_the_context_of_the_session_is_checked(self):
        self.start(lambda case: case.source())
        self.control.look_by = lambda **_: SimpleNamespace(status="unaligned", reason="borne", impulses=1)
        self.assertEqual(self.propose("fill_bucket", fluid=WATER)["detail_code"], "look_unaligned")
        self.fluids.dimension = NETHER
        self.control.fluids = self.fluids
        self.assertEqual(self.propose("fill_bucket", fluid=WATER)["detail_code"], "other_dimension")
        self.assertEqual(self.keys, [])

    def test_a_full_reading_is_never_completed_by_a_guess(self):
        fields = {"position": known(ASHORE), "yaw": known(0.0), "pitch": known(0.0), "target_entity": known(None),
                  "target_fluid": known((AT, WATER_ID)), "target_block": known(BESIDE), "target_type": known(None)}

        def sight(aimed=(BESIDE, STONE), **changes):
            slots = (SimpleNamespace(item=known(BUCKET), count=known(2)), SimpleNamespace(item=known(None), count=None),
                     SimpleNamespace(item=field(None), count=known(1)))
            read = SimpleNamespace(observation=SimpleNamespace(captured_at=1.0), f3=SimpleNamespace(
                **{**fields, **changes}), hotbar=SimpleNamespace(selected=known(0), slots=slots))
            return bucket_sight(SimpleNamespace(_game_view=lambda _: True), read, aimed)
        seen, unread = sight(), field(None)
        self.assertEqual((seen.usable, seen.fluid, seen.block_known, seen.block_id, seen.slots),
                         (True, (AT, WATER_ID), True, STONE, ((BUCKET, 2), (None, 0), None)))
        self.assertFalse(sight(position=unread).usable)
        self.assertFalse(sight(pitch=unread).usable)
        self.assertIsNone(sight(target_fluid=unread).fluid)
        self.assertFalse(sight(target_entity=unread).entity_known)
        hidden = sight(target_entity=Field.unknown(Quality.MASKED, 1.0, "colonne pleine"))  # cas ordinaire en jeu
        self.assertEqual((hidden.entity_known, hidden.entity_hidden, hidden.entity_unnamed), (False, True, False))
        cut = sight(target_entity=Field.unknown(Quality.MASKED, 1.0, ENTITY_CUT))
        self.assertTrue(cut.entity_unnamed)
        self.assertFalse(sight(target_block=unread).block_known)
        self.assertFalse(sight(target_type=unread).block_known)
        for aimed in (None, (AT, STONE)):  # identifiant non lu, ou lu sur une autre case
            self.assertFalse(sight(aimed=aimed).block_known)
        self.assertEqual(sight(target_type=known("chest")).block_id, "chest")
        nothing = sight(target_block=known(None))
        self.assertEqual((nothing.block_known, nothing.block, nothing.block_id), (True, None, None))


class AimedBlockTests(unittest.TestCase):
    """Vrais lecteurs de F3, complet et réduit, sur une même image dessinée."""

    def sight(self, block):
        full = tracks.frame(right=[*tracks.RIGHT[:5], block])
        f3 = read_f3(full, tracks.profile(), captured_at=tracks.T, font=tracks.FONT, style=tracks.STYLE)
        control = SimpleNamespace(_tracker=None, observer=tracks._Observer(full), _game_view=lambda _: True)
        read = SimpleNamespace(observation=SimpleNamespace(captured_at=tracks.T), f3=f3, hotbar=None)
        return f3.target_type, bucket_sight(control, read), bucket_sight(control, read, aimed_block(control))

    def test_the_real_readers_name_an_ordinary_block_together(self):
        for block in (STONE, "minecraft:barrel"):
            with self.subTest(block):
                kind, alone, both = self.sight(block)
                self.assertEqual((kind.ok, kind.value), (True, None))  # lu, mais jamais nommé
                self.assertFalse(alone.block_known)
                self.assertEqual((both.block_known, both.block, both.block_id), (True, (12, 65, -10), block))

    def test_the_full_reading_names_a_station_by_itself(self):
        kind, alone, both = self.sight("minecraft:chest")
        self.assertEqual((kind.value, alone.block_known, alone.block_id, both.block_id),
                         ("chest", True, "chest", "chest"))


if __name__ == "__main__":
    unittest.main()
