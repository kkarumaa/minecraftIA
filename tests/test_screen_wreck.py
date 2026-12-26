"""Coffre immergé au backend écran (``runtime.screen_wreck``), puis le but ``loot_wreck`` **de bout en bout** : but ->
``ScreenGoalEnv`` -> vrai ``Engine`` -> vrai ``ScreenControl`` -> touches. SUB-05, en simulation : bureau, eau, menu,
icône et horloge simulés.

Remplacés ici, car éprouvés ailleurs : le Maj + clic d'une pile (``ScreenControl._stack``), la lecture de
l'inventaire et des effets, le balayage du regard."""

import dataclasses
import sys
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import INTERNAL_QUALIFIED, ScreenControl, StackResult
from runtime.screen_goals import ScreenGoalEnv
from runtime.screen_swim import SWIM_CAPABILITIES
from runtime.screen_wreck import MAX_ESCAPES, WRECK_CAPABILITIES

import screen_fixtures as fx
from minecraftia.collect_drops import PlayerReading
from minecraftia.effects import WATER_BREATHING, EffectBook
from minecraftia.engine import RULES, Engine, Observation, Stopped
from minecraftia.goals import run_goal
from minecraftia.screen_input import DEFAULT_FIXED_KEYS, resolve_binding
from minecraftia.screen_observation import Interface
from minecraftia.state import FocusLost, Reading
from minecraftia.terrain import STANDING_EYE, direction, traversed
from minecraftia.wreck import CHEST_SECONDS, MAX_TRANSFERS
from test_screen_breath_trip import BreathWorld
from test_screen_dive import HELD
from test_screen_swim import CONFIG, SwimCase, WaterObserver
from test_wreck import BANK, GOAL_DICT, GOLD, HOME, SUNKEN, shore, shown

STAND = (102, 63, 100)


class ChestWorld(BreathWorld):
    """``BreathWorld`` dont le regard baisse aussi, avec un coffre. Sous un menu, aucune touche ne déplace le joueur."""

    pitch, menu, opens, closes = 0.0, False, True, True

    def aimed(self):
        """Premier bloc plein du regard ; l'eau est traversée."""
        x, y, z = self.position
        for cell, _ in traversed((x, y + STANDING_EYE, z), direction(self.yaw, self.pitch), 20.0):
            if self.solid(*cell):
                return cell
        return None

    def on_input(self, event):
        if event[0] in ("key", "button") and event[1] in self.gestures:
            if event[2]:
                self.run()
                name = self.gestures[event[1]]
                self.done.append(name)
                if name == "use" and self.opens and self.aimed() == self.chest:
                    self.menu = True
                    self.keys.clear()
                elif name == "escape" and self.closes:
                    self.menu = False
        elif not self.menu or event[0] == "key" and not event[2]:
            super().on_input(event)
            if event[0] == "move":
                self.pitch = max(-90.0, min(90.0, self.pitch + event[2] * self.gain))

    def read(self):
        reading = super().read()
        return dataclasses.replace(reading, pitch=self.pitch) if reading.usable else reading


class ChestObserver(WaterObserver):
    """Lectures complètes : bloc visé, menu du coffre ouvert et ses cases. ``seconds`` et ``menu_seconds`` : durées."""

    capabilities = ("look", "walk", "open", "close", "transfer_exact")
    seconds, menu_seconds, hands, phase, content_read = 0.2, 0.3, True, "jour", True

    def __init__(self, world, profile, clock, desktop):
        super().__init__(world, profile, clock)
        self.desktop, self.sleep = desktop, clock.advance

    def guard(self):
        if self.desktop.stop_file:
            raise Stopped("arrêt")
        if self.desktop.lost_focus_at is not None and self.clock() >= self.desktop.lost_focus_at:
            raise FocusLost("focus")

    def observe(self, *, not_before=0.0):
        self.guard()
        world = self.world
        self.clock.advance(max(self.menu_seconds if world.menu else self.seconds, not_before - self.clock()))
        world.run()
        self.guard()
        self.tick += 1
        menu, target = world.menu, world.aimed()
        valid = SimpleNamespace(ok=True, value=0)
        self.last_read = SimpleNamespace(
            f3=None, hud=SimpleNamespace(selected=valid), hotbar=SimpleNamespace(slots=()),
            observation=SimpleNamespace(seq=self.tick, captured_at=self.clock(), interface=SimpleNamespace(
                ok=True, value=Interface.CHEST if menu else Interface.WORLD)))
        reading = Reading(tuple(world.position), world.yaw, world.pitch, CONFIG.dimension, self.phase,
                          "coffre" if menu else "jeu", world.on_ground, self.hands, target)
        found = {} if not menu else {"open_chest": world.chest, "menu_kind": "chest", "cursor_empty": True,
                                     "chest_slots": tuple(world.content) if self.content_read else None,
                                     "player_slots": tuple(world.pack)}
        return Observation("eau", self.tick, reading, self.clock(),
                           target_type="chest" if target == world.chest else None, **found,
                           metadata={"window": "Fictive", "focused": True, "vitals": {"health": world.health,
                                                                                      "food": 20}})


class ChestCase(SwimCase):
    """Rive, bassin, galerie noyée et coffre au bout ; moteur et ``ScreenControl`` réels."""

    def start(self, *, content=((GOLD, 5),), seconds=120.0, position=(100.5, 64.2, 100.5), chests=(SUNKEN,),
              seen=True):
        self.clock = fx.FakeClock()
        text = (ROOT / "tests" / "data" / "options_default_qwerty.txt").read_text(encoding="utf-8")
        self.profile = fx.options_profile(None, text=text + HELD)
        codes = {resolve_binding(self.profile, f"key.{name}"): name for name in ("jump", "forward", "sneak")}
        wet, air = shore()
        self.world = world = ChestWorld(self.clock, wet, air, position, codes=codes)
        world.gestures = {resolve_binding(self.profile, "key.use"): "use",
                          DEFAULT_FIXED_KEYS.code("escape"): "escape"}
        world.chest, world.done = SUNKEN, []
        world.content, world.pack = [*content] + [None] * (27 - len(content)), [None] * 36
        self.terrain, self.fluids = world.maps()
        if seen:
            shown(self.terrain, SUNKEN)
        self.desktop, self.keys = fx.FakeDesktop(self.clock), []

        def on_input(event):
            if event[0] == "key" and event[1] in codes:
                self.keys.append((self.clock(), codes[event[1]], event[2]))
            world.on_input(event)
        self.desktop.on_input = on_input
        self.inputs = fx.screen_inputs(self.desktop, fx.FakeFrameSource(self.clock), clock=self.clock)
        self.book, self.icons = EffectBook(), {WATER_BREATHING}
        if seconds is not None:
            self.book.note_panel({WATER_BREATHING: seconds}, self.clock(), "eau")
        observer = ChestObserver(world, self.profile, self.clock, self.desktop)
        self.control = control = ScreenControl(observer, self.inputs)
        control.internal = frozenset({*SWIM_CAPABILITIES, *WRECK_CAPABILITIES, "scan_area", "read_effects",
                                      "drink_potion"})
        control.qualified = frozenset({"open", "close", "transfer_exact"})
        control.swim_reader, control.effects = world, self.book
        control.terrain, control.fluids = self.terrain, self.fluids
        gain = SimpleNamespace(degrees_per_count=world.gain)
        control.calibration = lambda: SimpleNamespace(yaw=gain, pitch=gain)

        def look_by(*, to, **_):
            world.yaw, world.pitch = to
            return SimpleNamespace(status="aligned", reason="", impulses=1)
        control.look_by, control._stack = look_by, self.stack
        self.moves, self.stack_status, self.stack_reason = [], "done", "essai"
        for name, made in (("runtime.screen_effects.look_icons", lambda control: self.look()),
                           ("minecraftia.engine.time", SimpleNamespace(monotonic=self.clock,
                                                                       sleep=self.clock.advance))):
            patch = unittest.mock.patch(name, made)
            patch.start()
            self.addCleanup(patch.stop)
        self.engine = Engine(dataclasses.replace(CONFIG, chests=chests), control)
        self.engine.started = True  # l'origine de départ est vérifiée ailleurs
        self.clock.advance(0.2)
        world.run()

    def look(self):
        return frozenset(self.icons), self.clock()

    def stack(self, name, index, carried=None, *, catalogue=None):
        """Maj + clic : la pile entière va dans la première case vide du joueur. Sans preuve, l'attente reste."""
        world = self.world
        self.clock.advance(0.5)
        if self.stack_status != "refused":
            world.pack[world.pack.index(None)], world.content[index] = world.content[index], None
            self.moves.append(index)
        if self.stack_status == "unresolved":
            self.control.stack_pending = SimpleNamespace(expectation=SimpleNamespace(action=name))
            self.control._suspend(name, "essai", "preuve absente")
        return StackResult(self.stack_status, self.stack_reason, name, index)

    def loot(self, internal=True, **args):
        return self.engine.propose("loot_submerged", {"to": list(STAND), "chest": list(SUNKEN), "item": GOLD,
                                                      "quantity": 5, **args}, self.engine.observe(), internal=internal)

    def on_menu(self, effect):
        self.when(lambda world: world.menu, effect)

    def back(self, result, reason, gestures=("use", "escape")):
        """Échec connu : menu refermé, joueur revenu tête sortie au départ, rien en attente."""
        self.assertEqual((result["status"], result["swim"]["reason"]), ("failed", reason), result)
        self.assertEqual((self.world.done, self.world.menu), (list(gestures), False))
        self.surfaced(result)
        return result["swim"]["chest"]

    def surfaced(self, result):
        self.assertEqual((result["swim"]["in_water"], result["swim"]["head_out"]), (True, True), result)
        self.assertEqual((self.world.column(), self.world.head_under), ((HOME[0], HOME[2]), False))
        self.assertEqual((result["swim"]["chest"]["menu"], self.engine.pending), ("closed", None))
        self.released()


class StepTests(ChestCase):
    def test_the_chest_is_emptied_closed_and_left(self):
        self.start()
        result = self.loot()
        self.assertEqual((result["status"], result["swim"]["status"]), ("confirmed", "visited"), result)
        chest, stay = result["swim"]["chest"], result["swim"]["stays"][0]
        self.assertEqual((chest["taken"], chest["click"], self.world.pack[0]), ([5], None, (GOLD, 5)))
        self.assertEqual((self.world.done, stay["announced"]), (["use", "escape"], CHEST_SECONDS))
        self.assertLess(stay["seconds"], CHEST_SECONDS)
        self.surfaced(result)

    def test_whole_stacks_up_to_the_quantity_and_to_the_bound(self):
        self.start(content=((GOLD, 2), (GOLD, 9), (GOLD, 2)))
        self.assertEqual(self.loot(quantity=10)["swim"]["chest"]["taken"], [9, 2])
        self.start(content=[(GOLD, 1)] * 9)
        chest = self.back(self.loot(quantity=9), "transfers_bounded")
        self.assertEqual(len(chest["taken"]), MAX_TRANSFERS)

    def test_refusals_press_nothing(self):
        def hands():
            self.control.observer.hands = False

        def night():
            self.control.observer.phase = "nuit"
        cases = (("chest_not_authorized", {"chests": ((106, 65, 100),)}, lambda: None, {}),
                 ("hands_not_empty", {}, hands, {}), ("de jour", {}, night, {}),
                 ("chest_out_of_reach", {}, lambda: None, {"to": [100, 63, 95]}),
                 ("effect_absent", {"seconds": None}, lambda: None, {}),
                 ("effect_absent", {}, lambda: self.icons.clear(), {}),
                 ("stay_too_long", {"seconds": 45.0}, lambda: None, {}),
                 ("not_qualified", {}, lambda: setattr(self.control, "qualified", frozenset({"open"})), {}))
        for number, (code, options, change, args) in enumerate(cases):
            with self.subTest(number=number, code=code):
                self.start(**options)
                change()
                result = self.loot(**args)
                self.assertEqual((result["status"], self.keys, self.world.done), ("refused", [], []), result)
                self.assertIn(code, f"{result['reason']} {result.get('detail_code')}")
                self.assertIsNone(self.engine.pending)

    def test_a_reading_longer_than_expected_closes_the_menu_before_the_limit(self):
        self.start()
        self.control.observer.menu_seconds = 5.0
        result = self.loot()
        self.back(result, "menu_time")
        self.assertEqual(self.moves, [])
        self.assertLess(result["swim"]["stays"][0]["seconds"], CHEST_SECONDS)

    def test_an_effect_lost_under_the_menu_is_seen_right_after_the_closing(self):
        self.start()

        def lose(world):
            self.icons.clear()
            world.breathing = False
        self.on_menu(lose)
        self.assertEqual(self.back(self.loot(), "effect_absent")["taken"], [5])
        self.assertEqual(self.world.health, 20)

    def test_known_failures_close_the_menu_and_lead_back(self):
        def full():
            self.stack_status, self.stack_reason = "refused", "destination_full"

        def unread():
            self.control.observer.content_read = False
        for reason, content, change in (("item_absent", (("minecraft:dirt", 5),), lambda: None),
                                        ("inventory_full", ((GOLD, 5),), full),
                                        ("content_unreadable", ((GOLD, 5),), unread)):
            with self.subTest(reason):
                self.start(content=content)
                change()
                self.back(self.loot(), reason)
                self.assertEqual(self.moves, [])

    def test_a_chest_that_does_not_open_or_is_not_aimed_at(self):
        self.start()
        self.world.opens = False
        self.back(self.loot(), "not_opened", ("use",))
        self.start()
        self.world.chest = (90, 60, 90)  # le bloc visé n'est pas relu comme un coffre : aucun appui
        self.back(self.loot(), "chest_not_aimed", ())

    def test_a_click_without_proof_is_never_sent_again_and_frees_the_exit(self):
        self.start(content=((GOLD, 5), (GOLD, 5)))
        self.stack_status = "unresolved"
        chest = self.back(self.loot(quantity=10), "click_unproven")
        self.assertEqual((chest["click"], chest["taken"], len(self.moves)), ("unproven", [], 1))
        self.assertEqual((self.control.stack_pending, self.control.suspended), (None, None))
        result = self.engine.propose("leave_water", {"seconds": 60}, self.engine.observe(), internal=True)
        self.assertEqual(result["swim"]["status"], "landed", result)

    def test_a_menu_that_stays_open_is_told(self):
        self.start()
        self.world.closes = False
        result = self.loot()
        self.assertNotEqual(result["status"], "confirmed")
        self.assertEqual((result["swim"]["chest"]["menu"], result["swim"]["in_water"]), ("open", True), result)
        self.assertEqual(self.world.done.count("escape"), MAX_ESCAPES)

    def test_an_emergency_stop_or_a_lost_focus_under_the_menu_sends_nothing_more(self):
        for code, change in (("stopped", lambda world: setattr(self.desktop, "stop_file", True)),
                             ("focus_lost", lambda world: setattr(self.desktop, "lost_focus_at", self.clock()))):
            with self.subTest(code):
                self.start()

                def cut(world, change=change):
                    self.cut_at = self.clock()
                    change(world)
                self.on_menu(cut)
                result = self.loot()
                self.assertEqual((result["status"], result["swim"]["reason"]), ("uncertain", code), result)
                self.assertEqual((result["swim"]["in_water"], result["swim"]["head_out"]), (True, None))
                self.assertNotEqual(result["swim"]["chest"]["menu"], "closed")
                self.assertEqual((self.world.done, self.moves), (["use"], []))
                self.assertEqual([entry for entry in self.keys if entry[0] > self.cut_at and entry[2]], [])

    def test_it_is_internal_only(self):
        self.start()
        self.assertNotIn("loot_submerged", RULES)
        self.assertIn("loot_submerged", INTERNAL_QUALIFIED)
        self.assertEqual(self.loot(internal=False)["status"], "refused")
        self.assertEqual((self.keys, self.world.done), ([], []))


class GoalTests(ChestCase):
    """Du but aux touches : le joueur part de la rive et y revient."""

    def goal(self, seconds=150.0, **options):
        self.start(position=(BANK[0] + 0.5, 65.0, BANK[2] + 0.5), seconds=None, seen=False, **options)
        control = self.control

        def scan(action, before):
            self.clock.advance(1.0)
            shown(self.terrain, SUNKEN)
            control.last_scan = {"status": "done", "looks": 1}

        def potion(target, action, before):
            control.effects.note_panel({} if seconds is None else {WATER_BREATHING: seconds}, self.clock(), "eau")
            control.last_potion = {"status": "read", "reason": "read", "pressed": False}
        control._scan_area = scan
        env = ScreenGoalEnv(self.engine, control)
        with unittest.mock.patch("runtime.screen_potion.run_potion", potion), unittest.mock.patch(
                "runtime.screen_goals.read_player",
                lambda control, source, since=None: PlayerReading("full", tuple(self.world.pack), at=self.clock())):
            return run_goal(env, GOAL_DICT)

    def ashore(self, found):
        self.world.run()
        self.assertEqual((self.world.on_ground, self.world.position[1], found.evidence["in_water"]),
                         (True, 65.0, False), found.evidence)
        self.released()

    def test_the_gold_of_a_sunken_chest_is_brought_ashore(self):
        found = self.goal()
        self.assertEqual((found.status, found.reason), ("succeeded", "looted"), found.evidence)
        self.assertEqual((found.produced, self.world.pack[0]), (({"item": GOLD, "count": 5},), (GOLD, 5)))
        self.assertEqual((self.world.done, self.world.health), (["use", "escape"], 20))
        self.assertTrue(self.pressed("sneak"))
        self.ashore(found)

    def test_without_the_effect_no_key_is_pressed(self):
        found = self.goal(seconds=None)
        self.assertEqual((found.status, found.reason), ("blocked", "submerged_needs_breathing"), found.evidence)
        self.assertEqual((self.keys, self.world.done), ([], []))
        self.ashore(found)

    def test_an_unauthorised_chest_presses_no_key(self):
        found = self.goal(chests=((94, 65, 95),))
        self.assertEqual((found.status, found.reason), ("blocked", "chest_not_authorized"), found.evidence)
        self.assertEqual((self.keys, self.world.done), ([], []))

    def test_an_emergency_stop_under_the_menu_ends_everything_and_is_told(self):
        def cut(world):
            self.cut_at = self.clock()
            self.desktop.stop_file = True
        prepare = self.start

        def start(**options):
            prepare(**options)
            self.on_menu(cut)
        self.start = start
        found = self.goal()
        self.assertEqual(found.status, "uncertain", found.evidence)
        self.assertEqual((found.evidence["in_water"], found.evidence["menu_left_open"]["menu"]), (True, "chest"))
        self.assertEqual((self.world.done, self.moves), (["use"], []))
        self.assertEqual([entry for entry in self.keys if entry[0] > self.cut_at and entry[2]], [])


if __name__ == "__main__":
    unittest.main()
