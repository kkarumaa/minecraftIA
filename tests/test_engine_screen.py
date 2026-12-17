"""Bout en bout du lot L7 : trames fictives (F3 + coffre + barre rapide) -> ``ScreenAdapter`` -> ``Engine``.

Résultats **en simulation** : aucune fenêtre Minecraft, aucune entrée envoyée. Les trames portent l'horloge
monotone réelle, car ``Engine.observe`` compare ``captured_at`` à ``time.monotonic()``."""

import dataclasses
import json
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import InputAborted, ScreenControl, ScreenInputs

import screen_fixtures as fx
from minecraftia.engine import Engine, Stopped, plan_observed, refused_before_input, verify_observed
from minecraftia.screen_adapter import ScreenAdapter
from minecraftia.screen_contracts import CursorState
from minecraftia.screen_input import LEFT_BUTTON, RIGHT_BUTTON, InputRefused
from minecraftia.screen_menus import NullIconReader, read_interface
from minecraftia.screen_observation import Field, ScreenUncertain, Source
from minecraftia.screen_policy import ClickMotif, ScreenPolicy, click_permission
from minecraftia.screen_reader import click_target_with_parked, hovered_confirmation, parked_confirmation
from minecraftia.state import Config, Uncertain

PROFILE = fx.fictive_profile()
SPEC = fx.F3Spec(position=(100.5, 65.0, 100.5), yaw=-90.0, pitch=30.0, target=(102, 65, 100),
                 target_props=("facing: east", "type: single"))
HIDDEN = CursorState(False, None)
OTHER = [None, ("minecraft:coal", 9)] + [None] * 61


def world(spec=SPEC, **options):
    return fx.world_scene(spec, **options)


def chest(spec=SPEC, **options):
    return fx.menu_scene(fx.menu_frame("chest27", **options), spec)


def parked(fixture):
    return CursorState(True, fixture.truth["park"])


class EngineCase(unittest.TestCase):
    def setUp(self):
        self.config = Config.load(ROOT / "config.example.json")
        self.source = fx.LiveSource(world(), HIDDEN)
        self.parked_at = []
        self.adapter = self.make_adapter()
        self.engine = Engine(self.config, self.adapter)

    def make_adapter(self, profile=PROFILE, **options):
        options.setdefault("burst_gap", 0.002)
        options.setdefault("session_prefix", "scr-e2e")
        options.setdefault("parker", self.park)
        return ScreenAdapter(self.source, profile, fx.reader_config(profile), **options)

    def park(self, point):
        """Parker simulé : aucune entrée réelle, la scène de test déplace seulement son curseur."""
        self.parked_at.append(point)
        self.source.show(cursor=CursorState(True, tuple(point)))

    def open_menu(self, scene=None, **options):
        """Vue de jeu sur le coffre, puis menu ouvert curseur garé (état d'une ouverture réussie)."""
        self.engine.observe()
        scene = scene or chest(**options)
        self.source.show(scene, parked(scene))
        return self.engine.observe()

    def names(self):
        return {item["name"] for item in self.engine.capabilities()}


class TestCatalogueAndPreconditions(EngineCase):
    def test_nothing_is_offered_before_the_first_reading(self):
        self.assertEqual(self.engine.capabilities(), [])
        self.assertEqual(self.adapter.capabilities, ())

    def test_world_view_offers_the_catalogue_and_open_is_plannable(self):
        state = self.engine.observe()
        self.assertEqual((state.reading.screen, state.target_type), ("jeu", "chest"))
        self.assertGreaterEqual(self.names(), {"open", "close", "transfer_exact"})
        action = plan_observed(self.config, state, "open", {})
        self.assertEqual(action.label, "open")
        self.assertEqual(action.target, (102, 65, 100))
        for entry in self.engine.capabilities():
            self.assertEqual(entry["qualification"], "screen_unqualified")
            self.assertEqual(entry["limits"]["backend"], "screen")
        json.dumps(self.engine.state(), allow_nan=False)

    def test_open_is_refused_when_the_target_is_not_a_chest_or_the_hands_are_full(self):
        stone = world(dataclasses.replace(SPEC, target_type="minecraft:stone", target_props=()))
        self.source.show(stone)
        state = self.engine.observe()
        with self.assertRaises(Uncertain):
            plan_observed(self.config, state, "open", {})
        busy = fx.world_scene(SPEC, hotbar=[("minecraft:torch", 1)] + [None] * 8, selected=0)
        self.source.show(busy)
        state = self.engine.observe()
        self.assertFalse(state.reading.empty_hands)
        with self.assertRaises(Uncertain):
            plan_observed(self.config, state, "open", {})

    def test_chest_menu_exposes_close_and_exact_transfers(self):
        state = self.open_menu()
        self.assertEqual(state.reading.screen, "coffre")
        self.assertEqual(state.open_chest, (102, 65, 100))
        self.assertTrue(state.cursor_empty)
        self.assertEqual(plan_observed(self.config, state, "close", {}).label, "close")
        take = plan_observed(self.config, state, "transfer_exact",
                             {"direction": "take", "item": "minecraft:cobblestone", "quantity": 10})
        self.assertEqual((take.target, take.quantity), ((102, 65, 100), 10))
        plan_observed(self.config, state, "transfer_exact",
                      {"direction": "deposit", "item": "minecraft:iron_ingot", "quantity": 12})
        for args in ({"direction": "take", "item": "minecraft:cobblestone", "quantity": 65},
                     {"direction": "take", "item": "minecraft:diamond", "quantity": 1},
                     {"direction": "deposit", "item": "minecraft:cobblestone", "quantity": 1}):
            with self.subTest(args=args), self.assertRaises(Uncertain):
                plan_observed(self.config, state, "transfer_exact", args)

    def test_consecutive_readings_keep_the_session_and_the_tick_increases(self):
        first = self.open_menu()
        second = self.engine.observe()
        self.assertEqual(first.session_id, second.session_id)
        self.assertGreater(second.tick, first.tick)

    def test_player_leaving_the_origin_before_the_first_reading_is_refused(self):
        self.source.show(world(dataclasses.replace(SPEC, position=(103.5, 65.0, 100.5))))
        with self.assertRaises(Uncertain):
            self.engine.observe()

    def test_adapter_never_executes(self):
        state = self.engine.observe()
        with self.assertRaises(Uncertain):
            self.adapter.execute(plan_observed(self.config, state, "open", {}), state)

    def test_unknown_phase_keeps_only_phase_independent_actions_plannable(self):
        self.adapter.config = dataclasses.replace(self.adapter.config, phase=None)
        state = self.engine.observe()
        self.assertIsNone(state.reading.phase)
        self.assertEqual(self.names(), {"look", "close", "navigate", "target"})
        self.assertEqual(plan_observed(self.config, state, "look", {"dx": 2, "dy": 0}).label, "look")
        approach = dataclasses.replace(state, reading=dataclasses.replace(state.reading, position=(101.5, 65.0, 101.5)))
        for name in ("navigate", "target"):
            self.assertEqual(plan_observed(self.config, approach, name, {"target": self.config.bed}).target,
                             self.config.bed)
            with self.assertRaises(Uncertain):
                plan_observed(self.config, state, name, {"target": self.config.chests[0]})
        for name, args in (("walk", {"ms": 60}), ("open", {}), ("sleep", {})):
            with self.subTest(name=name), self.assertRaises(Uncertain):
                plan_observed(self.config, state, name, args)
        chest_state = self.open_menu()
        self.assertEqual(plan_observed(self.config, chest_state, "close", {}).label, "close")
        take = {"direction": "take", "item": "minecraft:cobblestone", "quantity": 1}
        with self.assertRaises(Uncertain):
            plan_observed(self.config, chest_state, "transfer_exact", take)

    def test_session_without_required_day_keeps_phase_gated_actions_with_unknown_phase(self):
        config = dataclasses.replace(self.config, require_day=False)
        adapter = self.make_adapter(require_day=False)
        engine = Engine(config, adapter)
        adapter.config = dataclasses.replace(adapter.config, phase=None)
        state = engine.observe()
        self.assertIsNone(state.reading.phase)
        names = {item["name"] for item in engine.capabilities()}
        self.assertGreaterEqual(names, {"look", "close", "navigate", "target", "walk", "open"})
        self.assertNotIn("sleep", names)  # le sommeil garde ses exigences (phase et day_tick)
        self.assertIs(adapter.capability_limits("open")["require_day"], False)
        self.assertIs(adapter.context()["require_day"], False)
        self.assertEqual(plan_observed(config, state, "open", {}).label, "open")
        self.assertEqual(plan_observed(config, state, "walk", {"ms": 60}).label, "walk")
        self.assertEqual(plan_observed(config, state, "target", {"target": config.chests[0]}).target,
                         config.chests[0])
        with self.assertRaises(Uncertain):
            plan_observed(config, state, "sleep", {})
        engine.observe()
        scene = chest()
        self.source.show(scene, parked(scene))
        menu = engine.observe()
        self.assertIn("transfer_exact", {item["name"] for item in engine.capabilities()})
        take = {"direction": "take", "item": "minecraft:cobblestone", "quantity": 1}
        self.assertEqual(plan_observed(config, menu, "transfer_exact", take).label, "transfer_exact")
        # Les autres motifs de retrait restent : sans la règle, un menu illisible retire toujours le transfert.
        self.assertTrue(adapter.capability_limits("open")["parked_recheck"])

    def test_default_session_still_requires_the_day(self):
        self.assertIs(self.config.require_day, True)
        self.assertIs(self.adapter.capability_limits("open")["require_day"], True)
        self.assertIs(self.adapter.context()["require_day"], True)

    def test_context_exposes_the_estimated_day_clock_and_the_pause_key_reaches_the_clock(self):
        before = self.adapter.context()["day_clock"]  # aucune lecture : inconnue, jamais devinée
        self.assertIs(before["known"], False)
        self.assertTrue(before["reason"])
        self.assertIsNone(self.adapter.day_clock.pause_stops_time)
        self.engine.observe()
        context = self.adapter.context()
        self.assertIn("known", context["day_clock"])
        self.assertIn("reason", context["day_clock"])
        json.dumps(context["day_clock"])
        for value in (True, False):
            self.assertIs(self.make_adapter(pause_stops_time=value).day_clock.pause_stops_time, value)

    def test_unknown_phase_after_open_does_not_hide_the_verified_effect(self):
        state = self.engine.observe()
        action = plan_observed(self.config, state, "open", {})
        self.adapter.config = dataclasses.replace(self.adapter.config, phase=None)
        scene = chest()
        self.source.show(scene, parked(scene))
        after = self.engine.observe()
        self.assertIsNone(after.reading.phase)
        verify_observed(self.config, state, after, action)

    def test_sleep_requires_night_and_a_concordant_counter_near_the_authorized_bed(self):
        self.engine.observe()
        bed_spec = dataclasses.replace(SPEC, position=(103.5, 65.0, 103.5), pitch=48.2,
                                       target=self.config.bed, target_type="minecraft:red_bed", target_props=())
        self.source.show(fx.with_sky(world(bed_spec), "nuit"))
        # Le lit est à plus de 4 blocs de la position précédente : sans vitesse maximale généreuse, ce saut n'est
        # plausible que si la lecture dure assez longtemps (le temps écoulé borne la vitesse), ce qui ouvrait une
        # nouvelle époque de session selon la durée de la lecture. Le test porte sur la phase, pas sur le saut.
        self.adapter.config = dataclasses.replace(self.adapter.config, max_speed=1e6)
        for day_tick, authorized in ((3000, False), (13500, True)):
            with self.subTest(day_tick=day_tick):
                def nocturnal(first, last, tick=day_tick):
                    return (Field.valid("nuit", Source.DERIVED, 0.9, last.captured_at),
                            Field.valid(tick, Source.DERIVED, 0.9, last.captured_at))

                self.adapter.config = dataclasses.replace(self.adapter.config, phase=nocturnal)
                state = self.engine.observe()
                self.assertEqual(state.target_type, "bed")
                self.assertEqual("sleep" in self.names(), authorized)
                if authorized:
                    self.assertEqual(plan_observed(self.config, state, "sleep", {}).target, self.config.bed)
                else:
                    with self.assertRaises(Uncertain):
                        plan_observed(self.config, state, "sleep", {})


class TestRefusals(EngineCase):
    def refused(self, scene=None, cursor=None, code=None, **source):
        if scene is not None:
            self.source.show(scene, cursor)
        for key, value in source.items():
            setattr(self.source, key, value)
        with self.assertRaises(Uncertain) as caught:
            self.engine.observe()
        if code is not None:
            self.assertIsInstance(caught.exception, ScreenUncertain)
            self.assertEqual(caught.exception.code, code)
        return caught.exception

    def assertNoActions(self, reason=None):
        self.assertEqual(self.engine.capabilities(), [])
        removed = {item["name"]: item for item in self.adapter.context()["removed"]}
        self.assertTrue(removed)
        if reason is not None:
            self.assertTrue(all(item["reason"] == reason for item in removed.values()), removed)

    def test_f3_closed_removes_every_action_with_its_reason(self):
        self.refused(world(f3=False), code="masked")
        self.assertNoActions()
        context = self.adapter.context()
        self.assertEqual(context["mode"], "observe_only")
        self.assertIn("f3_closed", {p["code"] for p in context["problems"]})
        json.dumps(context, allow_nan=False)

    def test_reduced_debug_info_is_reported_as_the_reason(self):
        omitted = ("xyz", "block", "target", "target_type", "target_prop_0", "target_prop_1")
        self.refused(world(dataclasses.replace(SPEC, omit=omitted)), code="masked")
        self.assertNoActions()
        reasons = {item["reason"] for item in self.adapter.context()["removed"]}
        self.assertEqual(len(reasons), 1)
        self.assertIn("reduced", next(iter(reasons)).lower())

    def test_unlisted_plugin_menu_is_not_exposed(self):
        self.engine.observe()
        scene = chest(title="Shop")
        self.source.show(scene, parked(scene))
        with self.assertRaises(Uncertain):
            self.engine.observe()
        report = self.adapter.last_read
        self.assertIsNone(report.observation.menu)
        self.assertIn("plugin_menu_unknown", {p.code for p in report.observation.problems})
        self.assertNotIn("transfer_exact", self.adapter.capabilities)

    def test_stale_frame_is_refused(self):
        self.refused(code="stale", age=3.0)

    def test_screens_without_menu_are_unsupported(self):
        self.engine.observe()
        for name, base in {"pause": fx.pause_frame(), "death": fx.death_frame(), "chat": fx.chat_frame()}.items():
            with self.subTest(name):
                self.refused(fx.menu_scene(base, SPEC), CursorState(True, (640, 360)), code="unsupported_interface")
                self.assertNotIn("open", self.adapter.capabilities)
        self.assertEqual({r["reason"] for r in self.adapter.context()["removed"]}, {"unsupported_interface"})

    def test_minimized_window_is_refused(self):
        self.refused(window_override=fx.window(minimized=True))

    def test_lost_focus_stops_before_any_reading(self):
        self.source.stop = "arrêt d'urgence"
        with self.assertRaises(Stopped):
            self.engine.observe()
        self.assertEqual(self.source.grabs, 0)

    def test_teleport_opens_a_new_session_and_the_engine_refuses_the_mix(self):
        first = self.engine.observe()
        far = world(dataclasses.replace(SPEC, position=(180.5, 65.0, 100.5), target=(182, 65, 100)))
        self.source.show(far)
        state = self.adapter.observe()
        self.assertNotEqual(state.session_id, first.session_id)
        with self.assertRaises(Uncertain):
            self.engine.observe()  # la manageuse doit se reconnecter : le moteur n'accepte pas l'amalgame

    def test_dimension_change_opens_a_new_session(self):
        first = self.engine.observe()
        self.source.show(world(dataclasses.replace(SPEC, dimension="minecraft:the_nether")))
        self.assertNotEqual(self.adapter.observe().session_id, first.session_id)

    def test_without_profile_keys_nothing_is_offered(self):
        profile = fx.fictive_profile(keys=False)
        self.adapter = self.make_adapter(profile)
        self.engine = Engine(self.config, self.adapter)
        self.engine.observe()  # l'observation reste lisible, mais aucune action n'est offerte
        self.assertEqual(self.engine.capabilities(), [])
        self.assertEqual(self.adapter.context()["mode"], "observe_only")


class TestParkingFlow(EngineCase):
    def hover_scene(self, scene):
        return CursorState(True, scene.truth["centers"][1])

    def test_slots_under_the_cursor_stay_unknown_until_the_cursor_is_parked(self):
        self.engine.observe()
        scene = chest()
        self.source.show(scene, self.hover_scene(scene))
        state = self.engine.observe()
        self.assertIsNone(state.chest_slots)
        self.assertEqual(self.parked_at, [])  # observer ne déplace jamais le curseur
        report = self.adapter.last_read
        self.assertTrue(report.needs_parking)
        self.assertIn("cursor_not_parked", {p.code for p in report.observation.problems})
        self.assertEqual(self.adapter.context()["cursor_parking"], list(report.parking_point))
        # Le transfert exact est impossible sans contenu lu.
        with self.assertRaises(Uncertain):
            plan_observed(self.config, state, "transfer_exact",
                          {"direction": "take", "item": "minecraft:cobblestone", "quantity": 1})

    def test_explicit_parking_reads_the_slots(self):
        self.engine.observe()
        scene = chest()
        self.source.show(scene, self.hover_scene(scene))
        state = self.adapter.observe_parked()
        self.assertEqual(len(self.parked_at), 1)
        self.assertEqual(len(state.chest_slots), 27)
        self.assertFalse(self.adapter.last_read.needs_parking)
        self.assertIsNone(self.adapter.context()["cursor_parking"])

    def test_auto_park_is_off_by_default_and_without_a_parker_nothing_moves(self):
        self.assertFalse(self.adapter.auto_park)
        bare = ScreenAdapter(self.source, PROFILE, fx.reader_config(PROFILE), burst_gap=0.002)
        bare.observe()
        scene = chest()
        self.source.show(scene, self.hover_scene(scene))
        self.assertIsNone(bare.observe_parked().chest_slots)

    def test_auto_park_option_parks_when_needed(self):
        adapter = self.make_adapter(auto_park=True)
        adapter.observe()
        scene = chest()
        self.source.show(scene, self.hover_scene(scene))
        self.assertEqual(len(adapter.observe().chest_slots), 27)
        self.assertEqual(len(self.parked_at), 1)


class TestClickGuardThroughTheAdapter(EngineCase):
    """La faille de la garde du clic de case (1.10, point 2), de bout en bout depuis les trames de l'adaptateur."""

    SLOT = 1

    def prepare(self, hover_slots, recheck_slots=None, final_slots=None, *, recheck=True):
        """Lecture complète garée par l'adaptateur, puis survol, relecture garée, survol ; retourne la décision."""
        self.engine.observe()
        scene = chest()
        self.source.show(scene, parked(scene))
        self.adapter.observe()
        reading = self.adapter.last_read
        center = scene.truth["centers"][self.SLOT]
        over, away = CursorState(True, center), parked(scene)
        style = self.adapter.config.menu_style

        def frame(slots, cursor, hovered):
            fixture = fx.menu_scene(fx.menu_frame("chest27", slots=slots, hover_slot=self.SLOT if hovered else None),
                                    SPEC)
            self.source.show(fixture, cursor)
            return self.source.grab(not_before=0.0)

        frames = [hovered_confirmation(frame(hover_slots, over, True), PROFILE, self.SLOT, style=style)]
        if recheck:
            frames.append(parked_confirmation(frame(recheck_slots or hover_slots, away, False), PROFILE, self.SLOT,
                                              style=style))
        last = frame(final_slots or hover_slots, over, True)
        frames.append(hovered_confirmation(last, PROFILE, self.SLOT, style=style))
        hovered = read_interface(last.frame, PROFILE, captured_at=last.captured_at, cursor=over, style=style,
                                 contents=False)
        target = click_target_with_parked(hovered, reading.interface, reading.cursor, self.SLOT)

        def decide(policy):
            import time
            return click_permission(reading.observation, over, time.monotonic(), policy, profile=PROFILE,
                                    current_window=fx.window(), confirmations=frames, target=target)
        return decide, target

    def test_unchanged_cell_is_allowed(self):
        decide, _ = self.prepare(None)
        self.assertEqual(decide(ScreenPolicy.strict()), (True, ClickMotif.ALLOWED))

    def test_cell_swapped_between_the_parked_reading_and_the_hover_never_authorises_a_click(self):
        decide, target = self.prepare(OTHER)
        self.assertEqual(decide(ScreenPolicy.strict()), (False, ClickMotif.CONTENT_CHANGED))

    def test_old_guard_alone_let_the_swap_through(self):
        """Preuve de la faille : sans relecture garée (garde antérieure), le même échange est autorisé."""
        decide, target = self.prepare(OTHER, recheck=False)
        self.assertEqual(decide(ScreenPolicy(require_parked_recheck=False)), (True, ClickMotif.ALLOWED))
        self.assertEqual(decide(ScreenPolicy.strict()), (False, ClickMotif.PARKED_RECHECK_MISSING))

    def test_cell_swapped_after_the_recheck_is_refused(self):
        decide, _ = self.prepare(None, final_slots=OTHER)
        allowed, motif = decide(ScreenPolicy.strict())
        self.assertFalse(allowed)

    def test_cell_swapped_between_hover_and_recheck_is_refused(self):
        decide, _ = self.prepare(None, recheck_slots=OTHER)
        self.assertFalse(decide(ScreenPolicy.strict())[0])


TARGET = {"hwnd": 1001, "pid": 4242, "minimized": False}
ESCAPE = 0x01


class ExecutionCase(unittest.TestCase):
    """``Engine`` de bout en bout sur ``ScreenControl`` : un coffre simulé (``ChestGame``) réagit aux entrées reçues par
    un bureau simulé. Horloge **réelle** (``Engine.observe`` compare les trames à ``time.monotonic``). Résultats en
    simulation : aucune fenêtre Minecraft, aucune entrée envoyée au système."""

    def setUp(self):
        self.config = Config.load(ROOT / "config.example.json")
        self.profile = fx.options_profile("options_default_qwerty.txt")
        self.log, self.tripped = [], []
        self.source = fx.LiveHoverSource(fx.RealClock(), SPEC, log=self.log)
        self.game = fx.ChestGame(self.source, world=True)
        self.desktop = fx.FakeDesktop(time.monotonic, log=self.log)
        self.desktop.on_input = self.game
        adapter = ScreenAdapter(self.source, self.profile, fx.reader_config(self.profile), burst_gap=0.002,
                                session_prefix="scr-exec")
        inputs = ScreenInputs(self.desktop, TARGET, self.source, trip_stop=lambda: self.tripped.append(True))
        self.control = ScreenControl(adapter, inputs, qualified={"open", "close", "transfer_exact"},
                                     reread_delay=0.01)
        self.engine = Engine(self.config, self.control)

    def presses(self, code):
        return [event for event in self.log if event[0] in ("button", "key") and event[1:] == (code, True)]

    def propose(self, name):
        return self.engine.propose(name, {}, self.engine.observe())


class TestExecutionEndToEnd(ExecutionCase):
    def test_open_waits_before_capturing_the_first_proof_frame(self):
        ready_at = None

        def delayed_input(event):
            nonlocal ready_at
            self.game(event)
            if event == ("button", RIGHT_BUTTON, True):
                ready_at = time.monotonic() + 0.12

        def render(source, _):
            if ready_at is not None:
                source.world = time.monotonic() < ready_at

        self.desktop.on_input, self.source.on_grab = delayed_input, render
        self.engine.observe()
        opened = self.propose("open")
        self.assertEqual(opened["status"], "confirmed", opened)
        emitted, proof = [entry for entry in self.control.journal if entry.action == "open"]
        self.assertEqual((emitted.reason, proof.reason), ("open_emitted", "first_proof_burst"))
        self.assertGreaterEqual(proof.at, emitted.at + self.control.open_settle)
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 1)

    def test_open_stays_uncertain_if_the_interface_changes_during_the_proof_burst(self):
        opening_frames = []

        def render(source, n):
            if self.game.effects == ["open"]:
                source.world = not opening_frames
                opening_frames.append(n)

        self.source.on_grab = render
        self.engine.observe()
        opened = self.propose("open")
        self.assertEqual((opened["status"], opened["code"]), ("uncertain", "effect_unverified"), opened)
        self.assertIsNotNone(self.engine.pending)
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 1)

    def test_open_preserves_a_longer_existing_stabilization_delay(self):
        self.control.settle = 0.30
        self.engine.observe()
        opened = self.propose("open")
        self.assertEqual(opened["status"], "confirmed", opened)
        emitted, proof = [entry for entry in self.control.journal if entry.action == "open"]
        self.assertGreaterEqual(proof.at - emitted.at, 0.28)  # pas de l'horloge monotone Windows

    def test_open_and_close_surround_a_proven_anonymous_pickup_and_placement(self):
        self.control.observer.config = dataclasses.replace(self.control.observer.config, icons=NullIconReader())
        self.source.matching_stack_sprites = True
        self.source.slots[54] = ("minecraft:coal", 16)
        self.engine.observe()
        opened = self.propose("open")
        self.assertEqual(opened["status"], "confirmed", opened)
        taken = self.control.pickup_slot(54)
        self.assertEqual((taken.status, taken.reason), ("done", "pickup_done"), taken)
        self.assertEqual(self.control.carried, (None, 16))
        placed = self.control.place_slot(0)
        self.assertEqual((placed.status, placed.reason), ("done", "place_done"), placed)
        closed = self.propose("close")
        self.assertEqual(closed["status"], "confirmed", closed)
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 2)
        self.assertIsNone(self.control.carried)

    def open_chest_with_anonymous_carried_stack(self):
        self.control.observer.config = dataclasses.replace(self.control.observer.config, icons=NullIconReader())
        self.source.matching_stack_sprites = True
        self.engine.observe()
        self.assertEqual(self.propose("open")["status"], "confirmed")
        self.source.carried = ("minecraft:coal", 16)
        self.source.cursor = CursorState(True, self.source.park)

    def post_click_moves(self):
        clicks = self.presses(LEFT_BUTTON)
        self.assertEqual(len(clicks), 1)
        return [event for event in self.log[self.log.index(clicks[0]) + 1:] if event[0] == "point"]

    def test_anonymous_placement_parks_when_the_destination_tooltip_masks_the_title(self):
        self.open_chest_with_anonymous_carried_stack()

        def display_tooltip(event):
            self.game(event)
            if event == ("button", LEFT_BUTTON, True):
                self.source.tooltip = True

        self.desktop.on_input = display_tooltip
        placed = self.control.place_slot(0)
        self.assertEqual((placed.status, placed.reason), ("done", "place_done"), placed)
        self.assertEqual(self.post_click_moves(), [("point", *self.source.park)])
        self.assertEqual(self.propose("close")["status"], "confirmed")

    def test_tooltip_reconciliation_parks_after_an_interrupted_placement_without_clicking_again(self):
        self.open_chest_with_anonymous_carried_stack()

        def drop_the_release(event):
            self.game(event)
            if event == ("button", LEFT_BUTTON, True):
                self.source.tooltip = True
                self.desktop.fail_on = self.desktop.calls
                self.desktop.failed = False

        self.desktop.on_input = drop_the_release
        with self.assertRaises(InputAborted) as caught:
            self.control.place_slot(0)
        self.assertTrue(caught.exception.emitted)
        self.assertEqual(self.post_click_moves(), [])
        result = self.control.reconcile_stack()
        self.assertEqual((result.status, result.reason), ("done", "place_done"), result)
        self.assertEqual(self.post_click_moves(), [("point", *self.source.park)])

    def test_masked_title_parking_refuses_a_chest_closed_on_the_executor_frame(self):
        self.open_chest_with_anonymous_carried_stack()

        def close_after_the_burst(event):
            self.game(event)
            if event == ("button", LEFT_BUTTON, True):
                self.source.tooltip = True
                close_on = self.source.grabs + 3  # rafale de continuité suivie de la trame d'exécution

                def close(source, grab):
                    if grab == close_on:
                        source.world = True

                self.source.on_grab = close

        self.desktop.on_input = close_after_the_burst
        result = self.control.place_slot(0)
        self.assertEqual((result.status, result.reason), ("unresolved", "park_context_changed"), result)
        self.assertIsNotNone(self.control.stack_pending)
        self.assertEqual(self.post_click_moves(), [])
        self.assertNotEqual(self.control.reconcile_stack().status, "done")
        self.assertEqual(self.post_click_moves(), [])

    def test_placement_never_parks_after_a_different_readable_menu_title(self):
        self.open_chest_with_anonymous_carried_stack()

        def replace_menu_title(event):
            self.game(event)
            if event == ("button", LEFT_BUTTON, True):
                self.source.title = "Store"

        self.desktop.on_input = replace_menu_title
        result = self.control.place_slot(0)
        self.assertEqual((result.status, result.reason), ("suspended", "interface_uncertain"), result)
        self.assertEqual(self.post_click_moves(), [])

    def test_masked_title_with_changed_dpi_discards_the_old_chest_anchor(self):
        self.open_chest_with_anonymous_carried_stack()
        original_grab = self.source.grab

        def capture(**options):
            frame = original_grab(**options)
            if self.presses(LEFT_BUTTON):
                return dataclasses.replace(frame, window=dataclasses.replace(frame.window, dpi=120))
            return frame

        def display_tooltip(event):
            self.game(event)
            if event == ("button", LEFT_BUTTON, True):
                self.source.tooltip = True

        self.source.grab, self.desktop.on_input = capture, display_tooltip
        result = self.control.place_slot(0)
        self.assertEqual((result.status, result.reason), ("unresolved", "park_context_changed"), result)
        self.assertIsNone(self.control.observer.memory.menu)
        self.assertEqual(self.post_click_moves(), [])

    def test_an_unproven_masked_title_move_is_not_repeated_by_reconcile(self):
        self.open_chest_with_anonymous_carried_stack()

        def prevent_parking(event):
            self.game(event)
            if event == ("button", LEFT_BUTTON, True):
                self.source.tooltip = True
            elif event == ("point", *self.source.park) and self.presses(LEFT_BUTTON):
                self.source.cursor = CursorState(True, self.source.centers[0])

        self.desktop.on_input = prevent_parking
        result = self.control.place_slot(0)
        self.assertNotEqual(result.status, "done")
        self.assertEqual(self.post_click_moves(), [("point", *self.source.park)])
        self.source.tooltip = False  # le stationnement ordinaire verrait maintenant un titre lisible
        retry = self.control.reconcile_stack()
        self.assertEqual((retry.status, retry.reason), ("unresolved", "park_already_attempted"), retry)
        self.assertEqual(self.post_click_moves(), [("point", *self.source.park)])

    def test_anonymous_pickup_does_not_confirm_a_different_sprite_with_the_same_count(self):
        self.control.observer.config = dataclasses.replace(self.control.observer.config, icons=NullIconReader())
        self.source.matching_stack_sprites = True
        self.source.slots[54] = ("minecraft:coal", 16)

        def replace_carried(event):
            self.game(event)
            if event == ("button", LEFT_BUTTON, True):
                self.source.carried = ("minecraft:iron_ingot", 16)

        self.desktop.on_input = replace_carried
        self.engine.observe()
        self.assertEqual(self.propose("open")["status"], "confirmed")
        taken = self.control.pickup_slot(54)
        self.assertEqual((taken.status, taken.reason), ("suspended", "stack_visual_mismatch"), taken)
        self.assertIsNotNone(self.control.stack_pending)
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 1)

    def test_anonymous_placement_refuses_a_sprite_changed_since_preparation_without_clicking(self):
        self.control.observer.config = dataclasses.replace(self.control.observer.config, icons=NullIconReader())
        self.source.matching_stack_sprites = True
        self.engine.observe()
        self.assertEqual(self.propose("open")["status"], "confirmed")
        self.source.carried = ("minecraft:coal", 16)
        self.source.cursor = CursorState(True, self.source.park)

        def substitute_at_hover(event):
            self.game(event)
            if event == ("point", *self.source.centers[0]):
                self.source.carried = ("minecraft:iron_ingot", 16)

        self.desktop.on_input = substitute_at_hover
        placed = self.control.place_slot(0)
        # La pile portée lue à la préparation est la référence : une autre pile au survol n'a pas son rendu exact.
        self.assertEqual((placed.status, placed.reason), ("refused", "frames_discordant"), placed)
        self.assertEqual(self.presses(LEFT_BUTTON), [])
        self.assertIsNone(self.control.stack_pending)

    def test_open_take_place_close_each_proven_by_a_distinct_reading(self):
        offered = {item["name"] for item in self.engine.capabilities()}
        self.assertEqual(offered, set())  # rien n'est offert avant la première lecture
        self.engine.observe()
        self.assertEqual({item["name"] for item in self.engine.capabilities()}, {"open", "close", "transfer_exact"})
        opened = self.propose("open")
        self.assertEqual(opened["status"], "confirmed", opened)
        self.assertEqual(tuple(opened["observation"]["open_chest"]), (102, 65, 100))
        taken = self.control.pickup_slot(1)
        self.assertEqual((taken.status, taken.reason, taken.effect), ("done", "pickup_done", "expected"), taken)
        self.assertEqual(self.control.carried, ("minecraft:cobblestone", 64))
        placed = self.control.place_slot(5)
        self.assertEqual((placed.status, placed.reason), ("done", "place_done"), placed)
        self.assertIsNone(self.control.carried)
        closed = self.propose("close")
        self.assertEqual(closed["status"], "confirmed", closed)
        self.assertEqual(self.game.effects, ["open", ("pickup", 1, ("minecraft:cobblestone", 64)),
                                             ("place", 5, ("minecraft:cobblestone", 64)), "close"])
        # Une seule entrée par action : jamais de renvoi, tout est relâché, rien n'est resté en attente.
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 1)
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 2)
        self.assertEqual(len(self.presses(ESCAPE)), 1)
        self.assertEqual(self.desktop.down, set())
        self.assertIsNone(self.engine.pending)
        self.assertIsNone(self.control.stack_pending)
        proofs = [(e.action, e.reason, e.effect) for e in self.control.journal if e.kind == "verification"]
        self.assertIn(("pickup_stack", "pickup_done", "expected"), proofs)
        self.assertIn(("place_stack", "place_done", "expected"), proofs)

    def test_the_pointer_is_parked_before_the_click_and_again_to_read_its_effect(self):
        self.engine.observe()
        self.propose("open")
        self.assertEqual([event for event in self.log if event[0] == "point"], [])  # l'ouverture ne garde rien
        self.source.cursor = CursorState(True, self.source.centers[1])  # pointeur sur la case à prendre
        result = self.control.pickup_slot(1)
        self.assertEqual(result.status, "done", result)
        self.assertEqual({event[0] for event in self.log if event[0] in ("point", "move")}, {"point"})
        kinds = [(e.kind, e.action) for e in self.control.journal]
        parks = [i for i, kind in enumerate(kinds) if kind == ("input", "park")]
        click = kinds.index(("input", "pickup_stack"))
        proof = kinds.index(("verification", "pickup_stack"))
        self.assertEqual(len(parks), 2)
        self.assertLess(parks[0], click)  # lecture garée avant le clic
        self.assertLess(click, parks[1])  # puis stationnement pour relire les cases
        self.assertLess(parks[1], proof)

    def test_a_refusal_before_any_input_is_a_refusal_without_uncertainty(self):
        self.engine.observe()
        self.desktop.modifiers = [0x10]  # une touche de modification est tenue : refus de l'exécuteur avant l'entrée
        result = self.propose("open")
        self.assertEqual((result["status"], result["code"]), ("refused", "precondition"), result)
        self.assertIsNone(self.engine.pending)
        self.assertEqual([e for e in self.log if e[0] in ("key", "button", "move", "point")], [])
        self.assertEqual(self.game.effects, [])
        self.desktop.modifiers = []
        retry = self.propose("open")  # aucun état en attente : la même action est de nouveau permise
        self.assertEqual(retry["status"], "confirmed", retry)
        self.assertEqual(self.game.effects, ["open"])

    def test_a_stop_before_the_first_input_is_a_refusal_with_the_stop_code(self):
        self.engine.observe()
        self.desktop.stop_file = True
        result = self.propose("open")
        self.assertEqual((result["status"], result["code"]), ("refused", "stopped"), result)
        self.assertIsNone(self.engine.pending)
        self.assertEqual(self.game.effects, [])

    def test_an_interrupted_input_is_uncertain_then_reconciled_without_resending(self):
        self.engine.observe()
        self.desktop.fail_on = 1  # le relâchement du bouton droit échoue : ouverture faite, entrée partielle
        result = self.propose("open")
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"), result)
        self.assertIsNotNone(self.engine.pending)
        self.assertEqual(self.desktop.down, set())  # tout relâché malgré l'échec
        blocked = self.engine.propose("close", {}, self.engine.observe())
        self.assertEqual(blocked["status"], "refused")  # aucune autre action tant que l'effet n'est pas réconcilié
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 1)
        reconciled = self.engine.reconcile()
        self.assertEqual(reconciled["status"], "confirmed", reconciled)
        self.assertIsNone(self.engine.pending)
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 1)  # jamais renvoyé
        self.assertEqual(self.game.effects, ["open"])

    def test_an_absent_effect_stays_uncertain_and_the_input_is_never_resent(self):
        self.engine.observe()
        self.game.use_button = RIGHT_BUTTON + 5  # le jeu ignore ce bouton : l'entrée part, rien ne se passe
        result = self.propose("open")
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"), result)
        for _ in range(2):
            self.assertEqual(self.engine.reconcile()["status"], "uncertain")
        self.assertEqual(len(self.presses(RIGHT_BUTTON)), 1)
        self.assertEqual(self.game.effects, [])

    def test_a_click_without_effect_is_proven_absent_and_never_resent(self):
        self.engine.observe()
        self.propose("open")
        self.game.mode = "ignore"
        result = self.control.pickup_slot(1)
        self.assertEqual((result.status, result.effect), ("absent", "absent"), result)
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 1)
        self.assertIsNotNone(self.control.suspended)
        again = self.control.pickup_slot(1)
        self.assertEqual((again.status, again.reason), ("suspended", self.control.suspended))
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 1)

    def test_an_interrupted_click_keeps_the_proof_pending_and_reconcile_reads_without_clicking(self):
        self.engine.observe()
        self.propose("open")
        self.desktop.on_input = self.game
        clicks = []
        original = self.game

        def drop_the_release(event):
            original(event)
            if event == ("button", LEFT_BUTTON, True):
                clicks.append(event)
                self.desktop.fail_on = self.desktop.calls  # le prochain appel (relâchement) échoue
                self.desktop.failed = False
        self.desktop.on_input = drop_the_release
        with self.assertRaises(InputAborted) as caught:
            self.control.pickup_slot(1)
        self.assertTrue(caught.exception.emitted)
        self.assertIsNotNone(self.control.stack_pending)
        self.assertEqual(self.desktop.down, set())
        refused = self.control.place_slot(5)
        self.assertEqual((refused.status, refused.reason), ("refused", "pending"))
        self.desktop.on_input = self.game
        done = self.control.reconcile_stack()
        self.assertEqual((done.status, done.reason), ("done", "pickup_done"), done)
        self.assertIsNone(self.control.stack_pending)
        self.assertEqual(len(clicks), 1)
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 1)

    def test_the_stack_actions_refuse_without_input_when_the_preconditions_fail(self):
        self.engine.observe()
        self.propose("open")
        empty = self.control.pickup_slot(2)  # case vide
        self.assertEqual((empty.status, empty.reason), ("refused", "stack_precondition"))
        nothing = self.control.place_slot(5)  # curseur vide : rien à poser
        self.assertEqual((nothing.status, nothing.reason), ("refused", "stack_precondition"))
        self.assertEqual(self.presses(LEFT_BUTTON), [])
        self.assertEqual(self.game.effects, ["open"])


class TestNewProcessOnAnAlreadyOpenChest(ExecutionCase):
    """Un processus qui démarre coffre ouvert n'a ni vue de jeu antérieure (mains inconnues sous le menu) ni coffre
    identifié : la lecture et la fermeture n'en dépendent pas, ``open``, ``sleep`` et ``transfer_exact`` si.
    Résultats en simulation.

    Règle de démarrage : un coffre ouvert à l'origine est lu sans démarrer la session ; le démarrage complet exige la
    vue de jeu à l'origine."""

    def setUp(self):
        super().setUp()
        self.source.world = False  # le coffre est déjà ouvert, curseur garé, avant le premier appel de ce processus

    def inputs(self):
        return [event for event in self.log if event[0] in ("key", "button", "move", "point")]

    def test_state_is_readable_with_unknown_hands_and_only_close_is_offered(self):
        state = self.control.observe_idle()
        self.assertEqual(state.reading.screen, "coffre")
        self.assertIsNone(state.reading.empty_hands)
        self.assertIsNone(state.open_chest)
        self.assertTrue(state.cursor_empty)
        self.assertEqual(set(self.control.capabilities), {"close"})
        json.dumps(state.public(), allow_nan=False)
        self.assertIsNone(state.public()["reading"]["empty_hands"])
        self.assertEqual(self.inputs(), [])

    def test_a_chest_read_does_not_start_the_session_and_only_close_is_offered(self):
        state = self.engine.observe()
        self.assertEqual((state.reading.screen, state.reading.empty_hands, state.open_chest), ("coffre", None, None))
        self.assertFalse(self.engine.started)
        self.assertEqual({item["name"] for item in self.engine.capabilities()}, {"close"})
        self.assertEqual(self.inputs(), [])

    def test_close_then_full_start_in_the_game_view(self):
        closed = self.propose("close")
        self.assertEqual(closed["status"], "confirmed", closed)
        self.assertEqual(self.game.effects, ["close"])
        self.assertEqual(len(self.presses(ESCAPE)), 1)
        self.assertEqual(self.desktop.down, set())
        self.assertIsNone(self.engine.pending)
        after = self.engine.observe()
        self.assertEqual(after.reading.screen, "jeu")
        self.assertIs(after.reading.empty_hands, True)  # relues à l'écran en vue de jeu
        self.assertTrue(self.engine.started)
        self.assertGreaterEqual({item["name"] for item in self.engine.capabilities()}, {"open", "close"})

    def test_open_sleep_and_transfer_are_refused_before_any_input_and_before_the_start(self):
        state = self.engine.observe()
        for name, args in (("open", {}), ("sleep", {}),
                           ("transfer_exact", {"direction": "take", "item": "minecraft:cobblestone", "quantity": 64})):
            with self.subTest(action=name):
                with self.assertRaises(Uncertain):
                    plan_observed(self.config, state, name, args)
                result = self.engine.propose(name, args, state)
                self.assertNotEqual(result["status"], "confirmed", result)
        self.assertEqual(self.inputs(), [])
        self.assertEqual(self.game.effects, [])
        self.assertIsNone(self.engine.pending)
        self.assertFalse(self.engine.started)

    def test_another_screen_or_a_position_off_the_origin_still_refuses_the_start(self):
        self.source.spec = dataclasses.replace(SPEC, position=(100.5, 65.0, 104.5))  # coffre ouvert, hors de l'origine
        with self.assertRaises(Uncertain):
            self.engine.observe()
        self.assertFalse(self.engine.started)
        self.assertEqual(self.inputs(), [])

    def test_a_pause_or_other_menu_still_refuses_the_start(self):
        with unittest.mock.patch.object(self.engine.backend, "observe_idle", return_value=self._screen("autre")):
            with self.assertRaises(Uncertain):
                self.engine.observe()
        self.assertFalse(self.engine.started)

    def _screen(self, screen):
        state = self.control.observe_idle()
        return dataclasses.replace(state, reading=dataclasses.replace(state.reading, screen=screen))


class TestRefusedBeforeInput(unittest.TestCase):
    def test_only_a_refusal_that_proves_no_input_is_a_clean_refusal(self):
        self.assertTrue(refused_before_input(InputRefused("invalid_plan", "plan")))
        self.assertTrue(refused_before_input(InputAborted("stale_input", "vieux", emitted=False, completed=0,
                                                          ended_at=1.0)))
        self.assertFalse(refused_before_input(InputAborted("send_failed", "partiel", emitted=True, completed=1,
                                                           ended_at=1.0)))
        self.assertFalse(refused_before_input(Uncertain("effet incertain")))
        self.assertFalse(refused_before_input(RuntimeError("autre")))


class TestTransferThroughTheEngine(ExecutionCase):
    """``transfer_exact`` du catalogue par ``Engine.propose`` (E6.5) : mêmes paramètres et même vérification que la
    simulation ; résultats en simulation, objets identifiés (le moteur exige les deux inventaires lus)."""

    TAKE = {"direction": "take", "item": "minecraft:cobblestone", "quantity": 64}

    def open_parked(self):
        self.engine.observe()
        self.assertEqual(self.propose("open")["status"], "confirmed")
        self.control.maintain_once(only="park")  # sans effet ici : le curseur de l'ouverture est sur une case vide
        return self.engine.observe()

    def test_the_catalogue_offers_it_once_qualified_and_the_session_limits_are_declared(self):
        self.open_parked()
        entry = {item["name"]: item for item in self.engine.capabilities()}["transfer_exact"]
        self.assertEqual(entry["parameters"]["required"], ["direction", "item", "quantity"])
        self.assertIn("fill_rule", entry["limits"])
        self.assertTrue(entry["limits"]["executable"])
        self.assertEqual(entry["qualification"], "screen_operator_trial")

    def test_a_whole_stack_is_transferred_and_confirmed_by_the_engine_on_both_inventories(self):
        state = self.open_parked()
        outcome = self.engine.propose("transfer_exact", self.TAKE, state)
        self.assertEqual(outcome["status"], "confirmed", outcome)
        self.assertEqual(self.game.effects[-1], ("shift", 1, ("minecraft:cobblestone", 64), 64))
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 1)
        self.assertEqual(self.presses(0x2A) and len(self.presses(0x2A)), 1)  # une seule Maj
        self.assertIsNone(self.engine.pending)
        self.assertIsNone(self.control.stack_pending)
        self.assertEqual(self.desktop.down, set())
        after = self.engine.observe()
        self.assertEqual(sum(s[1] for s in after.player_slots if s and s[0] == "minecraft:cobblestone"), 64)
        self.assertEqual(self.propose("close")["status"], "confirmed")

    def test_a_partial_quantity_is_refused_before_any_input(self):
        state = self.open_parked()
        clicks = len(self.presses(LEFT_BUTTON))
        outcome = self.engine.propose("transfer_exact", {**self.TAKE, "quantity": 10}, state)
        self.assertEqual((outcome["status"], outcome["code"]), ("refused", "precondition"), outcome)
        self.assertEqual(len(self.presses(LEFT_BUTTON)), clicks)
        self.assertIsNone(self.engine.pending)

    def test_a_full_destination_is_a_refusal_without_input_or_pending_effect(self):
        for index in range(27, 63):
            self.source.slots[index] = ("minecraft:stick", 7)
        state = self.open_parked()
        outcome = self.engine.propose("transfer_exact", self.TAKE, state)
        self.assertEqual((outcome["status"], outcome["code"]), ("refused", "precondition"), outcome)
        self.assertEqual(self.presses(LEFT_BUTTON), [])
        self.assertIsNone(self.engine.pending)

    def test_a_click_without_effect_leaves_an_uncertain_effect_that_reconcile_does_not_resend(self):
        self.game.mode = "ignore"
        state = self.open_parked()
        outcome = self.engine.propose("transfer_exact", self.TAKE, state)
        self.assertEqual((outcome["status"], outcome["code"]), ("uncertain", "effect_unverified"), outcome)
        self.assertIsNotNone(self.engine.pending)
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 1)
        self.assertEqual(self.engine.reconcile()["status"], "uncertain")
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 1)  # jamais de renvoi
        again = self.engine.propose("transfer_exact", self.TAKE, state)
        self.assertNotEqual(again["status"], "confirmed")
        self.assertIn("Réconcilier", again["reason"])
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 1)

    def test_a_tooltip_over_the_source_masks_the_title_and_the_masked_path_parks_once(self):
        self.game.mode = "ignore"
        self.open_parked()

        def display_tooltip(event):
            self.game(event)
            if event == ("button", LEFT_BUTTON, True):
                self.source.tooltip = True

        self.desktop.on_input = display_tooltip
        result = self.control.transfer_slot(1)
        self.assertEqual((result.status, result.reason), ("absent", "transfer_absent"), result)
        clicks = self.presses(LEFT_BUTTON)
        self.assertEqual(len(clicks), 1)
        moves = [event for event in self.log[self.log.index(clicks[0]) + 1:] if event[0] == "point"]
        self.assertEqual(moves, [("point", *self.source.park)])
        self.assertEqual(len(self.presses(LEFT_BUTTON)), 1)


if __name__ == "__main__":
    unittest.main()
