"""``eat`` et ``attack_entity`` (docs/monde-survie.md S7, S8, lot B) : capacités internes exécutées par
``ScreenControl`` **en simulation** (bureau, source de trames et observateur simulés ; aucune fenêtre Minecraft, aucune
entrée réelle). Constantes vitales simulées selon le contrat ``Observation.metadata["vitals"]``."""

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import INTERNAL_QUALIFIED, SESSION_QUALIFICATION, ScreenControl

import screen_fixtures as fx
from minecraftia.engine import Engine
from minecraftia.hotbar import HotbarReading, HotbarSlot
from minecraftia.screen_observation import Field, Interface, Problem, Quality, Source
from minecraftia.screen_profile import MOUSE_CODE_BASE
from minecraftia.screen_track import TrackReading
from minecraftia.simulation import Simulation
from minecraftia.state import Config
from minecraftia.survival import parse_fighting

CONFIG = Config.load(ROOT / "config.example.json")
POSITION, YAW, PITCH = CONFIG.zone.origin, 0.0, 0.0
LEFT, RIGHT = MOUSE_CODE_BASE, MOUSE_CODE_BASE + 1  # key.attack, key.use du profil par défaut
BREAD, ZOMBIE = "minecraft:bread", "minecraft:zombie"
FIGHTING = parse_fighting({"fighting": {"entities": [ZOMBIE], "deny": ["minecraft:pig"]}})


def ok(value, at):
    return Field.valid(value, Source.SCREEN, 1.0, at)


def unknown(at):
    return Field.unknown(Quality.UNREADABLE, at)


class SurvivalWorld:
    """Observateur simulé d'une vue de jeu : faim, santé, aliment tenu, entité visée.

    Un repas réussit si ``key.use`` a été tenue au moins ``eat_needed`` s (cumulées) : faim +5, quantité -1, une fois.
    ``never`` : le repas ne fait rien ; ``hide_food_after`` : faim illisible après l'entrée. Un clic de ``key.attack``
    sur ``target`` tue l'entité si ``kills``."""

    def __init__(self, simulation, clock, *, food=14, health=20, held=(BREAD, 3), target=ZOMBIE, kills=True,
                 never=False, eat_needed=0.15):
        self.simulation, self.clock = simulation, clock
        self.profile = fx.options_profile("survival", text=(ROOT / "tests" / "data" / "options_default_qwerty.txt")
                                          .read_bytes().decode("utf-8"))
        self.food, self.health, self.held, self.target, self.kills = food, health, held, target, kills
        self.never, self.eat_needed, self.hide_food_after = never, eat_needed, False
        self.capabilities, self.last_read, self.view, self.problems = ("look",), None, Interface.WORLD, ()
        self.use_at, self.use_total, self.ate, self.clicks, self.uses = None, 0.0, False, 0, 0
        self.entity_known = True
        self.reports = 0

    # entrées
    def on_input(self, event):
        if event[0] != "button":
            return
        if event[1] == LEFT and event[2]:
            self.clicks += 1
            if self.kills:
                self.target = None
        elif event[1] == RIGHT:
            if event[2]:
                self.use_at, self.uses = self.clock(), self.uses + 1
            elif self.use_at is not None:
                self.use_total += self.clock() - self.use_at
                self.use_at = None
                if self.use_total >= self.eat_needed and not self.ate and not self.never and self.food < 20:
                    self.ate = True
                    self.food = min(20, self.food + 5)
                    item, count = self.held
                    self.held = (item, count - 1) if count > 1 else (None, None)

    def sleep(self, seconds):
        self.clock.advance(seconds)

    def guard(self):
        self.simulation.guard()

    def capability_limits(self, name):
        return {"backend": "screen"}

    def observation_context(self):
        return {"mode": "actions", "available": ["look"], "removed": []}

    def vitals(self):
        food = None if self.hide_food_after and self.uses else self.food
        return {"health": self.health, "food": food, "air": 20, "armor": 0, "max_health": 20, "states": [],
                "captured_at": self.clock()}

    def _read(self, tick):
        at = self.clock()
        item, count = self.held
        slots = tuple(HotbarSlot(i, ok(item if i == 0 else None, at), ok(count if i == 0 else None, at))
                      for i in range(9))
        hotbar = HotbarReading(ok(0, at), slots, ok(item, at))
        entity = ok(self.target, at) if self.entity_known else unknown(at)
        f3 = SimpleNamespace(position=ok(POSITION, at), yaw=ok(YAW, at), pitch=ok(PITCH, at), target_block=ok(None, at),
                             target_entity=entity, problems=self.problems)
        interface = SimpleNamespace(ok=True, value=self.view)
        self.last_read = SimpleNamespace(observation=SimpleNamespace(interface=interface, seq=tick, captured_at=at),
                                         f3=f3, hotbar=hotbar, hud=hotbar, problems=())

    def observe(self, *, not_before=0.0):
        while self.clock() < not_before:
            self.clock.advance(0.002)
        observation = self.simulation.observe()
        observation = replace(observation, metadata={"vitals": self.vitals()})
        self._read(observation.tick)
        return observation

    def observe_report(self, park=None, *, not_before=0.0):
        self.reports += 1
        while self.clock() < not_before:
            self.clock.advance(0.002)
        self.simulation.tick += 1
        self._read(self.simulation.tick)
        return self.last_read

    def read_reduced(self):
        at = self.clock()
        return TrackReading(ok(POSITION, at), ok(YAW, at), ok(PITCH, at), ok(None, at), unknown(at), unknown(at), at,
                            0)


class FakeTracker:
    def __init__(self, world):
        self.world, self.layout = world, None

    def read(self):
        return self.world.read_reduced()


class SurvivalCase(unittest.TestCase):
    def build(self, *, fighting=FIGHTING, **world):
        self.clock = fx.RealClock()
        self.log = []
        self.desktop = fx.FakeDesktop(self.clock, log=self.log)
        source = fx.FakeFrameSource(self.clock, fx.black_frame(), age=0.0, log=self.log)
        self.simulation = Simulation(CONFIG, "normal", lambda: False)
        self.world = SurvivalWorld(self.simulation, self.clock, **world)
        self.desktop.on_input = self.world.on_input
        self.inputs = fx.screen_inputs(self.desktop, source, clock=self.clock)
        self.control = ScreenControl(self.world, self.inputs, internal=("eat", "attack_entity"), fighting=fighting)
        self.control._tracker = FakeTracker(self.world)
        self.control.eat_seconds = 0.3  # simulation : le repas réel (2,4 s, à qualifier) rallongerait les essais
        self.engine = Engine(CONFIG, self.control)
        return self.engine

    def events(self):
        return [event for event in self.log if event[0] in ("key", "button")]

    def propose(self, name, args):
        return self.engine.propose(name, args, self.engine.observe(), internal=True)

    def refused_without_input(self, result, code):
        self.assertEqual(result["status"], "refused", result)
        self.assertIn(code, result["reason"])
        self.assertEqual(self.events(), [])
        self.assertIsNone(self.engine.pending)


class EatTests(SurvivalCase):
    def test_eat_is_internal_and_simulated_only(self):
        self.assertIn("eat", INTERNAL_QUALIFIED)
        self.assertIn("simulation seulement", SESSION_QUALIFICATION["eat"])
        engine = self.build()
        engine.observe()
        self.assertNotIn("eat", [entry["name"] for entry in engine.capabilities()])
        self.assertIn("eat", [entry["name"] for entry in engine.internal_capabilities()])

    def test_eating_is_proven_by_food_up_and_one_item_less(self):
        self.build()
        result = self.propose("eat", {"item": BREAD})
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(result["eat"]["status"], "confirmed")
        self.assertEqual((result["eat"]["food_before"], result["eat"]["food_after"]), (14, 19))
        self.assertEqual((result["eat"]["count_before"], result["eat"]["count_after"]), (3, 2))
        self.assertEqual(self.world.uses, 1)  # un seul maintien de key.use
        self.assertEqual(self.desktop.down, set())
        self.assertIsNone(self.engine.pending)

    def test_the_last_item_leaves_an_empty_hand(self):
        self.build(held=(BREAD, 1))
        result = self.propose("eat", {"item": BREAD})
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(result["eat"]["count_after"], 0)

    def test_refusals_before_any_input(self):
        for world, item, code in (({"food": 20}, BREAD, "not_hungry"), ({"food": None}, BREAD, "food_unknown"),
                                  ({"held": ("minecraft:stick", 1)}, BREAD, "food_not_held"),
                                  ({"held": ("minecraft:rotten_flesh", 4)}, "minecraft:rotten_flesh",
                                   "food_not_allowed")):
            with self.subTest(code=code):
                self.build(**world)
                self.refused_without_input(self.propose("eat", {"item": item}), code)

    def test_eat_under_a_menu_is_refused_by_the_engine(self):
        self.build()
        self.simulation.reading = replace(self.simulation.reading, screen="coffre")
        self.world.view = Interface.CHEST
        result = self.propose("eat", {"item": BREAD})
        self.assertEqual(result["status"], "refused")
        self.assertEqual(self.events(), [])

    def test_an_absent_effect_is_a_known_failure(self):
        self.build(never=True)
        result = self.propose("eat", {"item": BREAD})
        self.assertEqual((result["status"], result["code"]), ("failed", "action_failed"), result)
        self.assertEqual(result["eat"]["status"], "failed")
        self.assertIsNone(self.engine.pending)  # rien en attente : l'agent local décide de la suite
        self.assertEqual(self.desktop.down, set())

    def test_an_unreadable_food_after_eating_stays_pending(self):
        self.build()
        self.world.hide_food_after = True
        result = self.propose("eat", {"item": BREAD})
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"), result)
        self.assertIsNotNone(self.engine.pending)
        self.assertEqual(self.world.uses, 1)
        self.world.hide_food_after = False  # la faim redevient lisible : réconciliation par relecture seule
        reconciled = self.engine.reconcile()
        self.assertEqual(reconciled["status"], "confirmed", reconciled)
        self.assertEqual(reconciled["eat"]["status"], "confirmed")
        self.assertEqual(self.world.uses, 1)  # jamais de second maintien

    def test_inputs_are_released_after_a_focus_loss(self):
        self.build()
        self.desktop.lost_focus_at = self.clock() + 0.1
        result = self.propose("eat", {"item": BREAD})
        self.assertNotEqual(result["status"], "confirmed")
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.world.uses, 1)


class AttackTests(SurvivalCase):
    def test_attack_needs_the_fighting_permission(self):
        self.build(fighting=None)
        self.engine.observe()
        self.assertNotIn("attack_entity", [entry["name"] for entry in self.engine.internal_capabilities()])
        result = self.propose("attack_entity", {"entity": ZOMBIE})
        self.assertEqual(result["status"], "refused")
        self.assertEqual(self.events(), [])

    def test_one_short_click_then_the_entity_is_gone(self):
        self.build()
        result = self.propose("attack_entity", {"entity": ZOMBIE})
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual((result["attack"]["status"], result["attack"]["reason"]), ("gone", "no_target"))
        self.assertEqual(self.world.clicks, 1)
        self.assertEqual([event for event in self.events() if event[1] == LEFT], [("button", LEFT, True),
                                                                                  ("button", LEFT, False)])
        self.assertEqual(self.desktop.down, set())
        self.assertIsNone(self.engine.pending)

    def test_a_surviving_entity_is_still_targeted_and_nothing_is_pending(self):
        self.build(kills=False)
        result = self.propose("attack_entity", {"entity": ZOMBIE})
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(result["attack"]["status"], "still_targeted")
        self.assertIsNone(self.engine.pending)
        self.assertEqual(self.world.clicks, 1)  # aucune relance automatique

    def test_refusals_before_any_input(self):
        cases = (({"target": "minecraft:pig"}, "minecraft:pig", "entity_forbidden"),
                 ({"target": "minecraft:player"}, "minecraft:player", "entity_forbidden"),
                 ({"target": "minecraft:skeleton"}, ZOMBIE, "entity_mismatch"),
                 ({"target": None}, ZOMBIE, "entity_not_targeted"))
        for world, entity, code in cases:
            with self.subTest(code=code, entity=entity):
                self.build(**world)
                self.refused_without_input(self.propose("attack_entity", {"entity": entity}), code)

    def test_unreadable_entity_line_and_reduced_debug_info_refuse(self):
        self.build()
        self.world.entity_known = False
        self.refused_without_input(self.propose("attack_entity", {"entity": ZOMBIE}), "entity_not_targeted")
        self.build()
        self.world.problems = (Problem("reduced_debug_info", "f3", "lignes absentes"),)
        self.refused_without_input(self.propose("attack_entity", {"entity": ZOMBIE}), "reduced_debug_info")

    def test_the_click_is_released_after_a_focus_loss(self):
        self.build()
        self.desktop.lost_focus_at = self.clock() + 0.02
        result = self.propose("attack_entity", {"entity": ZOMBIE})
        self.assertNotEqual(result["status"], "confirmed")
        self.assertEqual(self.desktop.down, set())
        self.assertLessEqual(self.world.clicks, 1)
        if self.engine.pending is not None:  # entrée émise : réconciliée par relecture, rien n'est renvoyé
            self.desktop.lost_focus_at = None
            reconciled = self.engine.reconcile()
            self.assertEqual(reconciled["status"], "confirmed", reconciled)
            self.assertEqual(reconciled["attack"]["status"], "uncertain")
            self.assertLessEqual(self.world.clicks, 1)


if __name__ == "__main__":
    unittest.main()
