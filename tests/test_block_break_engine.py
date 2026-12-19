"""``break_block`` (docs/monde-casser.md, lot C) : capacité du catalogue, exécution par ``ScreenControl`` (appui
maintenu de la touche « Attaquer » effective, preuve par lecture complète distincte, temps appris), **en simulation**
(bureau, source de trames et observateur simulés ; aucune fenêtre Minecraft, aucune entrée réelle)."""

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import SESSION_QUALIFICATION, InputAborted, ScreenControl

import screen_fixtures as fx
from minecraftia.block_break import parse_breaking
from minecraftia.block_tools import BlockTags
from minecraftia.break_timing import BreakTimes, BreakTimingLimits, break_key
from minecraftia.collect_drops import PlayerReading
from minecraftia.engine import RULES, Engine
from minecraftia.navigation import Action
from minecraftia.screen_input import InputRefused
from minecraftia.screen_observation import Field, Interface, Problem, Quality, Source
from minecraftia.screen_profile import MOUSE_CODE_BASE
from minecraftia.screen_track import TrackReading
from minecraftia.simulation import Simulation
from minecraftia.state import Config, Uncertain

CONFIG = Config.load(ROOT / "config.example.json")
ZONE = CONFIG.zone
TARGET, BLOCK = (102, 65, 98), "minecraft:test_block"  # bloc fictif : ni dureté connue ni outil (délai prudent)
FAR = (108, 65, 98)  # dans la zone mais à plus de 4,5 blocs de l'œil
STATIONS = (*CONFIG.chests, CONFIG.bed)
LEFT = MOUSE_CODE_BASE  # bouton gauche
KEY_R = 0x13  # scancode de la touche R (réaffectation de test)
POSITION, YAW, PITCH = CONFIG.zone.origin, 0.0, 0.0
FAST = BreakTimingLimits(default_seconds=0.4, latency_margin=0.1)
PROFILE_TEXT = (ROOT / "tests" / "data" / "options_default_qwerty.txt").read_bytes().decode("utf-8")


def permissions(**breaking):
    breaking.setdefault("blocks", [BLOCK])
    return parse_breaking({"breaking": breaking}, ZONE, STATIONS)


def profile(attack="key.mouse.left"):
    text = PROFILE_TEXT.replace("key_key.attack:key.mouse.left", f"key_key.attack:{attack}")
    return fx.options_profile("attack", text=text)


def ok(value, at):
    return Field.valid(value, Source.SCREEN, 1.0, at)


def unknown(at):
    return Field.unknown(Quality.UNREADABLE, at)


class BreakWorld:
    """Observateur simulé d'une vue de jeu où un bloc se casse après ``break_after`` secondes d'appui cumulé.

    ``revert`` : le bloc réapparaît dès que l'appui est relâché ; ``never`` : le bloc ne casse jamais ; ``held`` :
    objet tenu (``None`` : main vide, ``False`` : inconnu) ; ``seen_id`` : identifiant lu pour le bloc visé."""

    def __init__(self, simulation, profile, clock, *, break_after=0.12, revert=False, never=False, held="axe",
                 seen_id=BLOCK, target=TARGET):
        self.simulation, self.profile, self.clock = simulation, profile, clock
        self.break_after, self.revert, self.never, self.held, self.seen_id = break_after, revert, never, held, seen_id
        self.target = target
        self.capabilities, self.last_read, self.sleeps = ("look",), None, []
        self.day_clock = SimpleNamespace(pause_stops_time=True)
        self.view, self.problems = Interface.WORLD, ()
        self.pressed_at, self.pressed_total, self.presses = None, 0.0, 0
        self.tracker_error, self.tracker_calls, self.final_unreadable, self.reports = None, 0, False, 0
        self.not_before = []

    # entrées
    def on_input(self, event):
        if event[0] not in ("key", "button") or event[1] not in (LEFT, KEY_R):
            return
        if event[2]:
            self.pressed_at, self.presses = self.clock(), self.presses + 1
        elif self.pressed_at is not None:
            self.pressed_total += self.clock() - self.pressed_at
            self.pressed_at = None

    # état du monde
    def held_total(self):
        return self.pressed_total + (0.0 if self.pressed_at is None else self.clock() - self.pressed_at)

    def block_present(self):
        if self.never:
            return True
        if self.revert and self.pressed_at is None:
            return True
        return self.held_total() < self.break_after

    def hotbar(self, at):
        if self.held is False:
            return SimpleNamespace(main_hand=unknown(at))
        return SimpleNamespace(main_hand=ok(None if self.held is None else f"minecraft:{self.held}", at))

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.clock.advance(seconds)

    def guard(self):
        self.simulation.guard()

    def capability_limits(self, name):
        return {"backend": "screen"}

    def observation_context(self):
        return {"mode": "actions", "available": ["look"], "removed": []}

    def _seen(self):
        """Bloc visé du moment ; le moteur le lit dans ``simulation.reading`` (mis à jour avant chaque observation)."""
        seen = self.target if self.block_present() else None
        self.simulation.reading = replace(self.simulation.reading, target=seen)
        return seen

    def _read(self, tick):
        at = self.clock()
        seen = self._seen()
        interface = SimpleNamespace(ok=True, value=self.view)
        f3 = SimpleNamespace(position=ok(POSITION, at), yaw=ok(YAW, at), pitch=ok(PITCH, at),
                             target_block=ok(seen, at), problems=self.problems)
        self.last_read = SimpleNamespace(observation=SimpleNamespace(interface=interface, seq=tick, captured_at=at),
                                         f3=f3, hotbar=self.hotbar(at), problems=())

    def observe(self):
        self._seen()
        observation = self.simulation.observe()
        self._read(observation.tick)
        return observation

    def observe_report(self, park=None, *, not_before=0.0):
        self.reports += 1
        self.not_before.append(not_before)
        while self.clock() < not_before:
            self.clock.advance(0.002)
        if self.final_unreadable and self.pressed_at is None and self.pressed_total > 0:
            self.final_unreadable = False
            raise Uncertain("lecture complète illisible")
        self.simulation.tick += 1
        self._read(self.simulation.tick)
        return self.last_read

    # lecture réduite (suiveur)
    def read_reduced(self):
        self.tracker_calls += 1
        self.clock.advance(0.01)
        if self.tracker_error is not None and self.pressed_at is not None and self.tracker_calls > 4:
            raise self.tracker_error
        at = self.clock()
        present = self.block_present()
        block = ok(self.target if present else None, at)
        identifier = ok(self.seen_id, at) if present else unknown(at)
        return TrackReading(ok(POSITION, at), ok(YAW, at), ok(PITCH, at), block, unknown(at), identifier, at,
                            self.tracker_calls)


class FakeTracker:
    def __init__(self, world):
        self.world, self.layout = world, None

    def read(self):
        return self.world.read_reduced()


class BreakCase(unittest.TestCase):
    def build(self, *, perms=None, key="key.mouse.left", times=None, drop=lambda block, held: True, tags=None,
              with_breaking=True, **world):
        self.clock = fx.RealClock()
        self.log = []
        self.desktop = fx.FakeDesktop(self.clock, log=self.log)
        source = fx.FakeFrameSource(self.clock, fx.black_frame(), age=0.0, log=self.log)
        self.simulation = Simulation(CONFIG, "normal", lambda: False)
        self.world = BreakWorld(self.simulation, profile(key), self.clock, **world)
        self.desktop.on_input = self.world.on_input
        self.inputs = fx.screen_inputs(self.desktop, source, clock=self.clock)
        self.times = times if times is not None else BreakTimes(FAST)
        self.control = ScreenControl(
            self.world, self.inputs, breaking=(perms or permissions()) if with_breaking else None,
            drop_check=drop, break_times=self.times, tags=tags)
        self.control._tracker = FakeTracker(self.world)
        self.engine = Engine(CONFIG, self.control)
        return self.engine

    def events(self):
        return [event for event in self.log if event[0] in ("key", "button")]

    def propose(self, target=TARGET, block=BLOCK, **options):
        return self.engine.propose("break_block", {"target": list(target), "block": block}, self.engine.observe(),
                                   **options)

    def refused_without_input(self, result, code=None):
        self.assertEqual(result["status"], "refused", result)
        if code is not None:
            self.assertIn(code, result["reason"])
        self.assertEqual(self.events(), [])
        self.assertEqual(self.desktop.down, set())
        self.assertNotIn("break", result)

    def key_for(self, held="minecraft:axe"):
        return break_key(self.control._client_version() or "unknown", BLOCK, held)


class TestCatalogue(BreakCase):
    def test_not_offered_without_the_breaking_key(self):
        self.build(with_breaking=False)
        self.engine.observe()
        self.assertNotIn("break_block", self.control.qualified)
        self.assertNotIn("break_block", [entry["name"] for entry in self.engine.capabilities()])
        self.assertNotIn("break_block", self.control.capabilities)
        self.assertNotIn("break_block", self.control.observation_context()["execution"]["capabilities"])
        self.refused_without_input(self.propose())

    def test_without_the_key_even_a_qualified_name_is_dropped(self):
        control = ScreenControl(BreakWorld(Simulation(CONFIG, "normal", lambda: False), profile(), fx.RealClock()),
                                fx.screen_inputs(fx.FakeDesktop(fx.RealClock()), fx.FakeFrameSource(fx.RealClock())),
                                qualified={"break_block", "open"})
        self.assertEqual(control.qualified, {"open"})
        self.assertIsNone(control.breaking)

    def test_offered_and_described_with_the_key(self):
        self.build(perms=permissions(blocks=[BLOCK, "#minecraft:logs"], deny=["minecraft:bedrock"], radius=8))
        self.engine.observe()
        entry, = (e for e in self.engine.capabilities() if e["name"] == "break_block")
        self.assertEqual(entry["parameters"]["required"], ["target", "block"])
        self.assertEqual(entry["limits"]["breaking"], self.control.breaking.to_dict())
        self.assertEqual(entry["limits"]["breaking"]["radius"], 8)
        self.assertEqual(entry["limits"]["break"]["reach"], 4.5)
        self.assertEqual(entry["qualification"], "screen_operator_trial")
        self.assertIn("simulation seulement", SESSION_QUALIFICATION["break_block"])
        context = self.control.observation_context()["execution"]["capabilities"]["break_block"]
        self.assertEqual((context["executable"], context["offered"], context["level"]),
                         (True, True, "simulation"))
        self.assertIn("break_block", RULES)

    def test_not_offered_under_a_menu(self):
        self.build()
        self.engine.observe()
        self.world.view = Interface.CHEST
        self.world.observe()
        self.assertNotIn("break_block", self.control.capabilities)
        self.refused_without_input(self.propose())


class TestRefusalsBeforeInput(BreakCase):
    def test_a_menu_open_at_execution(self):
        self.build()
        before = self.engine.observe()
        self.world.view = Interface.CHEST
        self.world._read(before.tick)
        with self.assertRaises(InputRefused) as caught:
            self.control.execute(Action("break_block", target=TARGET, item=BLOCK), before)
        self.assertEqual(caught.exception.code, "not_game_view")
        self.assertEqual(self.events(), [])

    def test_a_different_targeted_block(self):
        self.build()
        self.refused_without_input(self.propose(target=(103, 65, 98)), "target_mismatch")

    def test_a_different_block_identifier(self):
        self.build(seen_id="minecraft:stone")
        result = self.propose()
        self.refused_without_input(result, "block_mismatch")

    def test_outside_the_permitted_area_or_not_listed(self):
        self.build(perms=permissions(area={"min": [95, 63, 95], "max": [100, 68, 100]}))
        self.refused_without_input(self.propose(), "outside_area")
        self.build(perms=permissions(blocks=["minecraft:dirt"]))
        self.refused_without_input(self.propose(), "block_not_allowed")
        self.build(perms=permissions(deny=[BLOCK]))
        self.refused_without_input(self.propose(), "block_denied")

    def test_a_declared_station_is_never_breakable(self):
        station = CONFIG.chests[0]
        self.build(perms=permissions(blocks=["minecraft:chest"]), target=station, seen_id="minecraft:chest")
        self.refused_without_input(self.propose(target=station, block="minecraft:chest"), "station_protected")

    def test_out_of_reach(self):
        self.build(target=FAR)
        self.refused_without_input(self.propose(target=FAR), "out_of_reach")

    def test_held_item_unknown_with_require_drop(self):
        self.build(held=False)
        self.refused_without_input(self.propose(), "held_item_unknown")
        self.build(held=False, perms=permissions(require_drop=False))  # objet obtenu non exigé : l'appui est permis
        self.assertEqual(self.propose()["status"], "confirmed")

    def test_an_item_that_would_drop_nothing(self):
        self.build(drop=lambda block, held: False)
        self.refused_without_input(self.propose(), "no_drop")

    def test_reduced_debug_info_and_unknown_binding(self):
        self.build()
        self.world.problems = (Problem("reduced_debug_info", "f3", "ligne absente"),)
        self.refused_without_input(self.propose(), "reduced_debug_info")
        self.build(key="key.keyboard.unknown_key_name")
        self.refused_without_input(self.propose())

    def test_a_pending_effect_or_a_suspension_refuses_without_input(self):
        self.build()
        self.engine.observe()
        for field, value in (("suspended", "look:error"), ("stack_pending", object()), ("batch_pending", object())):
            with self.subTest(field):
                setattr(self.control, field, value)
                with self.assertRaises(InputRefused) as caught:
                    self.control.validate(Action("break_block", target=TARGET, item=BLOCK), None)
                self.assertEqual(caught.exception.code, "pending")
                setattr(self.control, field, None)
        self.assertEqual(self.events(), [])

    def test_the_core_still_refuses_a_world_attack_tap(self):
        from minecraftia.screen_input import plan_keytap
        with self.assertRaises(InputRefused):
            plan_keytap(profile(), "key.attack")


class TestBreaking(BreakCase):
    def test_a_break_with_the_left_button_is_pressed_once_released_and_proven(self):
        self.build()
        result = self.propose()
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual([(e[0], e[1], e[2]) for e in self.events()],
                         [("button", LEFT, True), ("button", LEFT, False)])
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.control.inputs.holds.owned(), ())
        report = result["break"]
        self.assertEqual((report["status"], report["reason"], report["released"]),
                         ("broken", "target_changed", "broken"))
        self.assertEqual((report["position"], report["block"], report["expected_drop"]),
                         (list(TARGET), BLOCK, BLOCK))
        self.assertEqual(report["timing_source"], "default")
        self.assertGreaterEqual(report["measured_seconds"], self.world.break_after - 0.02)
        self.assertIsNone(self.engine.pending)
        self.assertGreater(self.world.not_before[-1], 0)  # lecture complète distincte, postérieure à l'appui
        self.assertIn(self.control.break_limits.settle, self.world.sleeps)  # stabilisation avant la preuve
        self.assertEqual(self.world.presses, 1)

    def test_a_remapped_keyboard_key_is_pressed_and_released(self):
        self.build(key="key.keyboard.r")
        result = self.propose()
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual([(e[0], e[1], e[2]) for e in self.events()],
                         [("key", KEY_R, True), ("key", KEY_R, False)])
        self.assertEqual(self.desktop.down, set())

    def test_the_internal_circuit_gives_the_same_result(self):
        self.build()
        result = self.propose(internal=True)
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(result["break"]["status"], "broken")

    def overlap(self, **world):
        """Cassage avec un bloc suivant annoncé ; ``looks`` : (orientation, reste-t-il un bouton tenu)."""
        self.build(**world)
        self.looks = []

        def look_by(to, start=None):
            self.looks.append((to, set(self.desktop.down)))
            # la vue tourne vraiment : le moteur relit d'autres angles (essai en jeu du 2026-12-19)
            self.simulation.reading = replace(self.simulation.reading, yaw=to[0], pitch=to[1])
            return SimpleNamespace(status="aligned", impulses=1, reason="")
        self.control.look_by = look_by
        self.control.next_aim = (TARGET[0], TARGET[1] + 1, TARGET[2])

    def test_the_identity_of_the_target_is_read_without_any_input(self):
        self.build()
        self.assertEqual(self.control.target_identity(), (TARGET, BLOCK))
        self.assertEqual(self.events(), [])
        self.world.tracker_error, self.world.pressed_at, self.world.tracker_calls = Uncertain("illisible"), 0.0, 9
        self.assertIsNone(self.control.target_identity())

    def test_the_camera_turns_to_the_next_block_once_the_break_is_proven(self):
        self.overlap()
        result = self.propose()
        self.assertEqual((result["status"], result["break"]["status"]), ("confirmed", "broken"), result)
        self.assertEqual(len(self.looks), 1)
        self.assertEqual(self.looks[0][1], set())  # appui relâché avant de tourner
        self.assertNotIn(self.control.break_limits.settle, self.world.sleeps)
        self.assertEqual(self.world.presses, 1)
        self.assertEqual(result["break"]["held_after"], "minecraft:axe")

    def test_a_player_moved_during_the_turn_is_uncertain(self):
        self.overlap()
        turn = self.control.look_by

        def look_by(to, start=None):
            x, y, z = self.simulation.reading.position
            self.simulation.reading = replace(self.simulation.reading, position=(x + 1.0, y, z))
            return turn(to)
        self.control.look_by = look_by
        self.assertEqual(self.propose()["status"], "uncertain")

    def test_a_camera_moved_without_an_announced_turn_stays_uncertain(self):
        self.build()
        read = self.world.observe_report

        def observe_report(*args, **kwargs):
            self.simulation.reading = replace(self.simulation.reading, pitch=30.0)
            return read(*args, **kwargs)
        self.world.observe_report = observe_report
        self.assertEqual(self.propose()["status"], "uncertain")

    def test_no_early_turn_on_a_server_or_when_the_block_comes_back(self):
        self.overlap()
        self.world.day_clock = SimpleNamespace(pause_stops_time=False)
        self.assertEqual(self.propose()["status"], "confirmed")
        self.assertEqual(self.looks, [])
        self.overlap(revert=True)
        self.propose()
        self.assertEqual(self.looks, [])

    def test_an_intact_block_never_turns_the_camera(self):
        self.overlap(never=True)
        self.assertEqual(self.propose()["status"], "failed")
        self.assertEqual(self.looks, [])

    def test_a_view_lost_after_the_turn_is_uncertain(self):
        self.overlap()

        def look_by(to, start=None):
            self.world.view = Interface.UNKNOWN
            return SimpleNamespace(status="unverified", impulses=1, reason="")
        self.control.look_by = look_by
        self.assertEqual(self.propose()["status"], "uncertain")
        self.assertEqual(self.world.presses, 1)

    def test_a_server_waits_longer_before_the_proof(self):
        self.build()
        self.world.day_clock = SimpleNamespace(pause_stops_time=False)
        result = self.propose()
        self.assertTrue(result["break"]["server"])
        self.assertIn(self.control.break_limits.server_settle, self.world.sleeps)

    def test_the_learned_time_is_recorded_then_used(self):
        self.build()
        first = self.propose()
        self.assertEqual(first["status"], "confirmed", first)
        learned = self.times.learned(self.key_for())
        self.assertAlmostEqual(learned, first["break"]["measured_seconds"], places=3)
        self.world.pressed_at, self.world.pressed_total = None, 0.0  # le bloc est reposé
        second = self.propose()
        self.assertEqual(second["break"]["timing_source"], "learned")
        self.assertEqual(self.times.count(self.key_for()), 2)

    def test_the_learned_time_is_attached_to_the_world_memory(self):
        import tempfile

        from minecraftia.memory import WorldMemory
        with tempfile.TemporaryDirectory() as folder:
            memory = WorldMemory(Path(folder) / "worlds.sqlite3")
            self.build()
            self.control.attach_break_memory(memory.break_time_store("screen.monde"))
            self.assertEqual(self.propose()["status"], "confirmed")
            fresh = BreakTimes(FAST)
            self.assertEqual(fresh.attach(memory.break_time_store("screen.monde")), 1)
            self.assertIsNotNone(fresh.learned(self.key_for()))
            other = BreakTimes(FAST)
            self.assertEqual(other.attach(memory.break_time_store("screen.autre")), 0)

    def test_the_default_drop_check_reads_the_tags_and_the_held_tool(self):
        tags = BlockTags(blocks={"minecraft:mineable/axe": frozenset({BLOCK})},
                         items={"minecraft:axes": frozenset({"minecraft:iron_axe"})})
        self.build(drop=None, tags=lambda: tags, held="iron_axe", perms=permissions(blocks=["#minecraft:mineable/axe"]))
        result = self.propose()
        self.assertEqual(result["status"], "confirmed", result)
        # objet obtenu non établi (main vide, jar illisible) : accepté depuis la fluidité du cassage (2026-12-18)
        self.build(drop=None, tags=lambda: tags, held=None)
        self.assertEqual(self.propose()["break"]["drop"], "unknown")
        self.build(drop=None, tags=lambda: (_ for _ in ()).throw(Uncertain("jar illisible")))
        self.assertEqual(self.propose()["break"]["drop"], "unknown")


class TestReleaseOnEveryPath(BreakCase):
    def assertReleased(self):
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.control.inputs.holds.owned(), ())
        self.assertEqual(self.world.presses, 1)  # jamais de second appui

    def test_an_exception_in_the_monitoring_step(self):
        self.build(never=True)
        self.world.tracker_error = RuntimeError("lecture cassée")
        result = self.propose()
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"))
        self.assertReleased()
        self.assertIsNotNone(self.engine.pending)

    def test_loss_of_focus(self):
        self.build(never=True)
        self.engine.observe()
        self.desktop.lost_focus_at = self.clock() + 0.05
        result = self.propose()
        self.assertEqual(result["status"], "uncertain", result)
        self.assertIn("focus", result["reason"].lower())
        self.assertReleased()

    def test_the_emergency_stop(self):
        self.build(never=True)
        self.engine.observe()
        self.desktop.stop_at = self.clock() + 0.05
        result = self.propose()
        self.assertEqual(result["status"], "uncertain", result)
        self.assertEqual(result["code"], "stopped")
        self.assertReleased()
        self.desktop.stop_file = False

    def test_the_stop_file_before_any_input(self):
        self.build()
        self.engine.observe()
        self.desktop.stop_file = True
        result = self.propose()
        self.assertNotEqual(result["status"], "confirmed")
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.world.presses, 0)

    def test_a_failed_press_is_released(self):
        self.build()
        self.desktop.fail_on, self.desktop.fail_mode = 0, "after"  # appui appliqué puis erreur d'envoi
        result = self.propose()
        self.assertNotEqual(result["status"], "confirmed")
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.control.inputs.holds.owned(), ())

    def test_the_hold_deadline_releases_and_remembers_no_progress(self):
        self.build(never=True)
        result = self.propose()
        # Bloc intact prouvé = échec (décision du joueur, 2026-12-18), effet connu : rien n'est en attente
        self.assertEqual((result["status"], result["code"]), ("failed", "action_failed"), result)
        self.assertIn("observation", result)
        report = result["break"]
        self.assertEqual((report["status"], report["reason"], report["released"]),
                         ("not_broken", "still_there", "timeout"))
        self.assertReleased()
        self.assertIsNone(self.engine.pending)  # rien en attente, la session n'est pas bloquée
        self.assertTrue(self.times.known_unbreakable(self.key_for(), 0.4))
        events = len(self.events())
        again = self.propose()  # jamais de boucle de réessais
        self.assertEqual(again["status"], "refused", again)
        self.assertIn("no_progress_known", again["reason"])
        self.assertEqual(len(self.events()), events)

    def test_a_hold_that_uses_a_keyboard_key_also_times_out_and_releases(self):
        self.build(never=True, key="key.keyboard.r")
        result = self.propose()
        self.assertEqual(result["break"]["released"], "timeout")
        self.assertEqual(self.desktop.down, set())
        self.assertEqual([e[0] for e in self.events()], ["key", "key"])

    def test_hold_during_accepts_a_mouse_button_directly(self):
        self.build()
        calls = []

        def step():
            calls.append(1)
            return {LEFT} if len(calls) < 3 else None
        self.inputs.hold_during((LEFT,), step, max_seconds=1.0)
        self.assertEqual(self.events(), [("button", LEFT, True), ("button", LEFT, False)])
        failing = []

        def explode():
            failing.append(1)
            raise ValueError("boum")
        with self.assertRaises(InputAborted):
            self.inputs.hold_during((LEFT, KEY_R), explode, max_seconds=1.0)
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.control.inputs.holds.owned(), ())


class TestUncertain(BreakCase):
    def test_a_block_that_reappears_is_uncertain_and_never_pressed_again(self):
        self.build(revert=True)
        self.world.day_clock.pause_stops_time = None  # mode inconnu : règle prudente (en solo : chute, lot A)
        result = self.propose()
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"), result)
        report = result["break"]
        self.assertEqual((report["status"], report["reason"]), ("uncertain", "reverted"))
        self.assertIsNotNone(self.engine.pending)
        presses = self.world.presses
        self.assertEqual(self.propose()["status"], "refused")  # effet en attente
        self.assertEqual(self.engine.reconcile()["status"], "uncertain")
        self.assertEqual(self.world.presses, presses)  # jamais de renvoi
        self.assertIn(TARGET, self.control.reverted_blocks)

    def test_an_unreadable_final_reading_is_proven_by_the_engine_reading_that_follows(self):
        self.build()
        self.world.final_unreadable = True
        result = self.propose()  # la lecture du moteur, distincte et postérieure, ne montre plus le bloc
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual((result["break"]["status"], result["break"]["reason"]), ("broken", "unreadable_reconciled"))
        self.assertEqual(self.world.presses, 1)

    def test_a_block_still_there_after_an_unreadable_proof_stays_pending_then_reconciles(self):
        self.build(never=True)
        self.world.final_unreadable = True
        result = self.propose()
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"), result)
        self.assertIsNotNone(self.engine.pending)
        presses = self.world.presses
        self.assertEqual(self.engine.reconcile()["status"], "uncertain")  # le bloc est toujours la cible
        self.world.never = False
        self.world.break_after = 0.0  # le bloc a fini par disparaître (latence)
        reconciled = self.engine.reconcile()
        self.assertEqual(reconciled["status"], "confirmed", reconciled)
        self.assertEqual(reconciled["break"]["status"], "broken")
        self.assertEqual(self.world.presses, presses)  # jamais de renvoi
        self.assertIsNone(self.engine.pending)


class TestFailureAndCollect(BreakCase):
    """Décisions du joueur (2026-12-18) : bloc intact = échec ; ``collect`` facultatif ; aucune table de duretés."""

    def test_an_intact_block_is_a_failure_with_the_observation_and_nothing_pending(self):
        self.build(never=True)
        result = self.propose()
        self.assertEqual((result["status"], result["code"]), ("failed", "action_failed"), result)
        self.assertEqual(result["break"]["status"], "not_broken")
        self.assertIn("observation", result)
        self.assertIsNone(self.engine.pending)
        self.assertEqual(self.desktop.down, set())  # relâché après l'échec

    def test_a_failure_is_never_requalified_from_an_uncertain_effect(self):
        self.build(revert=True)
        self.world.day_clock.pause_stops_time = False  # serveur : un bloc revu reste incertain
        result = self.propose()
        self.assertEqual(result["status"], "uncertain")  # attente d'observation, jamais ``failed``
        presses = self.world.presses
        self.engine.reconcile()
        self.assertEqual(self.world.presses, presses)  # aucun second appui

    def test_a_proven_break_writes_the_cell_empty_on_the_terrain_map(self):
        self.build()
        self.control.terrain.observe(TARGET, "solid", BLOCK, 0.0, "probe")  # bloc plein connu avant le cassage
        self.assertEqual(self.propose()["status"], "confirmed")
        cell = self.control.terrain.get(TARGET)
        self.assertEqual((cell.state, cell.contradictions), ("empty", 0))

    def test_a_broken_block_stays_confirmed(self):
        self.build()
        self.assertEqual(self.propose()["status"], "confirmed")

    def test_collect_is_an_optional_boolean_of_the_catalogue(self):
        self.build()
        self.engine.observe()
        entry, = (e for e in self.engine.capabilities() if e["name"] == "break_block")
        self.assertEqual(entry["parameters"]["required"], ["target", "block"])
        self.assertEqual(entry["parameters"]["properties"]["collect"]["type"], "boolean")
        for value in (True, False):
            self.build()
            self.control.last_inventory = PlayerReading("full", (None,) * 36, selected=0, offhand=None,
                                                        at=self.clock())  # référence connue : aucun menu à ouvrir
            args = {"target": list(TARGET), "block": BLOCK, "collect": value}
            self.assertEqual(self.engine.propose("break_block", args, self.engine.observe())["status"], "confirmed")
        for bad in ("yes", 1, None, [True]):
            self.build()
            args = {"target": list(TARGET), "block": BLOCK, "collect": bad}
            self.refused_without_input(self.engine.propose("break_block", args, self.engine.observe()))

    def test_a_stale_observation_is_refused_without_input(self):
        self.build()
        stale = self.engine.observe()
        self.clock.advance(5.0)
        result = self.engine.propose("break_block", {"target": list(TARGET), "block": BLOCK}, stale)
        self.assertEqual(result["status"], "refused", result)
        self.assertEqual(self.events(), [])

    def test_the_press_is_bounded_by_the_fixed_default_before_anything_is_learned(self):
        self.build(never=True)
        self.propose()
        self.assertEqual(self.times.hold_budget(*self.key_for()), FAST.default_seconds)

    def test_tags_are_accepted_in_the_allowed_and_denied_lists(self):
        tags = SimpleNamespace(blocks={"minecraft:logs": {BLOCK}})
        self.build(tags=lambda: tags, perms=permissions(blocks=["#minecraft:logs"]))
        self.assertEqual(self.propose()["status"], "confirmed")
        self.build(tags=lambda: tags, perms=permissions(blocks=[BLOCK], deny=["#minecraft:logs"]))
        self.refused_without_input(self.propose(), "block_denied")

    def test_one_tag_source_serves_the_break_and_the_hotbar(self):
        tags = SimpleNamespace(blocks={})
        self.build(tags=lambda: tags)
        self.assertIs(self.control.tag_source(), tags)
        self.assertIs(self.control._tags(), tags)
        self.assertIs(self.control._load_tags(), tags)
        other = SimpleNamespace(blocks={"x": set()})
        self.control.tag_source = lambda: other  # un changement de source invalide les tags déjà lus
        self.assertIs(self.control._tags(), other)
        self.assertFalse(hasattr(self.control, "_tags_source"))


class TestEngineRules(unittest.TestCase):
    def test_parameters_are_validated(self):
        case = BreakCase()
        case.build()
        for args in ({"target": [1, 2], "block": BLOCK}, {"target": list(TARGET), "block": "pierre"},
                     {"target": list(TARGET)}, {"target": list(TARGET), "block": BLOCK, "x": 1}):
            with self.subTest(args=args):
                result = case.engine.propose("break_block", args, case.engine.observe())
                case.refused_without_input(result)

    def test_a_backend_without_permissions_never_offers_it(self):
        engine = Engine(CONFIG, Simulation(CONFIG, "normal", lambda: False))
        self.assertFalse(engine.permits("break_block"))
        self.assertNotIn("break_block", [entry["name"] for entry in engine.capabilities()])


if __name__ == "__main__":
    unittest.main()
