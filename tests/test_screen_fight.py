"""``fight_entity`` (docs/monde-survie.md, lot C) exécuté par ``ScreenControl`` **en simulation** : bureau, trames et
observateur simulés, regard simulé (``look_by`` remplacé) ; aucune fenêtre Minecraft, aucune entrée réelle."""

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import INTERNAL_QUALIFIED, SESSION_QUALIFICATION, LookResult, ScreenControl

import screen_fixtures as fx
from minecraftia.engine import Engine
from minecraftia.hotbar import HotbarReading, HotbarSlot
from minecraftia.navigation import angle_difference
from minecraftia.screen_input import resolve_binding
from minecraftia.screen_observation import Interface
from minecraftia.simulation import Simulation
from test_screen_eat_attack import CONFIG, FIGHTING, LEFT, ZOMBIE, FakeTracker, SurvivalWorld, ok, unknown

SKELETON, SWORD, BREAD = "minecraft:skeleton", "minecraft:iron_sword", "minecraft:bread"


class FightWorld(SurvivalWorld):
    """Vue de jeu simulée avec une orientation : l'entité est visée quand le regard est à moins de 4° de sa direction.
    ``hp`` coups la font disparaître ; ``moves`` : ``{n: lacet}`` (après le n-ième clic l'entité se déplace) ;
    ``hit_damage`` : points de santé perdus à chaque clic (coup rendu) ; ``knock`` : recul en blocs à chaque clic ;
    ``other`` : ``(lacet, entité)`` d'une autre entité ; ``blind_after`` : ligne illisible après n clics ; ``look`` :
    statut rendu par le regard simulé."""

    def __init__(self, simulation, clock, *, hp=2, moves=None, hit_damage=0, knock=0.0, other=None, slots=None,
                 blind_after=None, look_status="aligned", **options):
        super().__init__(simulation, clock, **options)
        self.yaw = self.pitch = 0.0
        self.hp, self.alive, self.entity_yaw = hp, True, 0.0
        self.moves, self.hit_damage, self.knock, self.other = dict(moves or {}), hit_damage, knock, other
        self.slots = list(slots) if slots is not None else [None] * 9
        self.selected, self.blind_after, self.look_status = 0, blind_after, look_status
        self.looks, self.hits_on = [], []
        self.hotbar_codes = {resolve_binding(self.profile, f"key.hotbar.{i + 1}"): i for i in range(9)}

    def seen_entity(self):
        if self.alive and abs(angle_difference(self.yaw, self.entity_yaw)) < 4 and abs(self.pitch) < 4:
            return ZOMBIE
        if self.other is not None and abs(angle_difference(self.yaw, self.other[0])) < 4 and abs(self.pitch) < 4:
            return self.other[1]
        return None

    def on_input(self, event):
        if event[0] == "key" and event[2] and event[1] in self.hotbar_codes:
            self.selected = self.hotbar_codes[event[1]]
            return
        if event[0] != "button" or event[1] != LEFT or not event[2]:
            return
        self.clicks += 1
        seen = self.seen_entity()
        self.hits_on.append(seen)
        if seen == ZOMBIE:
            self.hp -= 1
            self.alive = self.hp > 0
        self.health -= self.hit_damage
        if self.knock:
            x, y, z = self.simulation.reading.position
            self.simulation.reading = replace(self.simulation.reading, position=(x + self.knock, y, z))
        if self.clicks in self.moves:
            self.entity_yaw = self.moves[self.clicks]
        if self.blind_after is not None and self.clicks >= self.blind_after:
            self.entity_known = False

    def look(self, dyaw=0.0, dpitch=0.0, *, to=None, **_):
        self.looks.append(to)
        if self.look_status != "aligned":
            return LookResult(self.look_status, "simulated", 1)
        self.yaw, self.pitch = to
        return LookResult("aligned", "within_tolerance", 1, to, (0.0, 0.0))

    def _read(self, tick):
        at = self.clock()
        slots = tuple(HotbarSlot(i, ok(item, at), ok(None if item is None else 1, at))
                      for i, item in enumerate(self.slots))
        hotbar = HotbarReading(ok(self.selected, at), slots, ok(self.slots[self.selected], at))
        entity = ok(self.seen_entity(), at) if self.entity_known else unknown(at)
        position = self.simulation.reading.position
        f3 = SimpleNamespace(position=ok(position, at), yaw=ok(self.yaw, at), pitch=ok(self.pitch, at),
                             target_block=ok(None, at), target_entity=entity, problems=self.problems)
        interface = SimpleNamespace(ok=True, value=self.view)
        vitals = self.vitals()

        def to_engine(now=None, max_age=None):
            return SimpleNamespace(metadata={"vitals": vitals})
        observation = SimpleNamespace(interface=interface, seq=tick, captured_at=at, to_engine=to_engine)
        self.last_read = SimpleNamespace(observation=observation, f3=f3, hotbar=hotbar, hud=hotbar, problems=())


class FightCase(unittest.TestCase):
    def build(self, *, fighting=FIGHTING, internal=("fight_entity", "hold_item"), **world):
        self.clock = fx.RealClock()
        self.log = []
        self.desktop = fx.FakeDesktop(self.clock, log=self.log)
        source = fx.FakeFrameSource(self.clock, fx.black_frame(), age=0.0, log=self.log)
        self.simulation = Simulation(CONFIG, "normal", lambda: False)
        self.world = FightWorld(self.simulation, self.clock, **world)
        self.desktop.on_input = self.world.on_input
        self.inputs = fx.screen_inputs(self.desktop, source, clock=self.clock)
        self.control = ScreenControl(self.world, self.inputs, internal=internal, fighting=fighting)
        self.control._tracker = FakeTracker(self.world)
        self.control.look_by = self.world.look
        self.control.fight_interval = 0.06  # simulation : la recharge réelle (0,65 s, à qualifier) rallongerait tout
        self.engine = Engine(CONFIG, self.control)
        return self.engine

    def fight(self, **args):
        return self.engine.propose("fight_entity", {"entity": ZOMBIE, **args}, self.engine.observe(), internal=True)

    def events(self):
        return [event for event in self.log if event[0] in ("key", "button")]


class OfferTests(FightCase):
    def test_internal_simulated_and_behind_the_fighting_permission(self):
        self.assertIn("fight_entity", INTERNAL_QUALIFIED)
        self.assertIn("simulation seulement", SESSION_QUALIFICATION["fight_entity"])
        engine = self.build()
        engine.observe()
        self.assertNotIn("fight_entity", [entry["name"] for entry in engine.capabilities()])
        self.assertIn("fight_entity", [entry["name"] for entry in engine.internal_capabilities()])
        self.build(fighting=None)
        self.engine.observe()
        self.assertNotIn("fight_entity", [entry["name"] for entry in self.engine.internal_capabilities()])
        result = self.fight()
        self.assertEqual(result["status"], "refused")
        self.assertEqual(self.events(), [])

    def test_same_refusals_as_attack_entity_before_any_input(self):
        cases = ((ZOMBIE, "entity_not_targeted"), ("minecraft:pig", "entity_forbidden"),
                 ("minecraft:villager", "entity_forbidden"))
        for entity, code in cases:
            with self.subTest(code=code, entity=entity):
                self.build()
                if code == "entity_not_targeted":
                    self.world.alive = False
                result = self.engine.propose("fight_entity", {"entity": entity}, self.engine.observe(), internal=True)
                self.assertEqual(result["status"], "refused", result)
                self.assertIn(code, result["reason"])
                self.assertEqual(self.events(), [])
                self.assertIsNone(self.engine.pending)

    def test_other_entity_targeted_refuses_without_input(self):
        self.build(other=(0.0, SKELETON))
        self.world.entity_yaw = 90.0
        result = self.fight()
        self.assertEqual(result["status"], "refused")
        self.assertIn("entity_mismatch", result["reason"])
        self.assertEqual(self.events(), [])


class FightTests(FightCase):
    def test_hits_until_the_entity_is_gone(self):
        self.build(hp=2)
        result = self.fight()
        self.assertEqual(result["status"], "confirmed", result)
        fight = result["fight"]
        self.assertEqual((fight["status"], fight["reason"], fight["hits"]), ("gone", "not_reacquired", 2))
        self.assertEqual(self.world.hits_on, [ZOMBIE, ZOMBIE])  # chaque clic sur l'entité demandée
        self.assertEqual(fight["looks"], 8)  # recherche bornée avant de conclure
        self.assertEqual(fight["missed"], 1)
        self.assertEqual(fight["weapon"]["reason"], "no_weapon")
        self.assertIsNone(self.engine.pending)  # rien en attente
        self.assertEqual(self.desktop.down, set())
        presses = [event for event in self.events() if event[1] == LEFT]
        self.assertEqual(presses, [("button", LEFT, True), ("button", LEFT, False)] * 2)

    def test_a_moving_target_is_reacquired_by_small_looks(self):
        self.build(hp=3, moves={1: 20.0})
        result = self.fight()
        self.assertEqual(result["status"], "confirmed", result)
        fight = result["fight"]
        self.assertEqual((fight["status"], fight["hits"]), ("gone", 3))
        self.assertGreaterEqual(fight["reacquired"], 1)
        self.assertEqual(self.world.looks[:5], [(10.0, 0.0), (-10.0, 0.0), (0.0, 10.0), (0.0, -10.0), (20.0, 0.0)])
        self.assertEqual(self.world.hits_on, [ZOMBIE] * 3)

    def test_never_clicks_another_entity(self):
        self.build(hp=1, other=(10.0, SKELETON))
        result = self.fight()
        self.assertEqual(result["fight"]["status"], "gone", result)
        self.assertEqual(self.world.hits_on, [ZOMBIE])
        self.assertEqual(self.world.clicks, 1)

    def test_bounds(self):
        self.build(hp=100)
        result = self.fight(max_hits=3)
        self.assertEqual((result["fight"]["status"], result["fight"]["hits"]), ("max_hits", 3), result)
        self.assertEqual(self.world.clicks, 3)
        self.build(hp=100)
        self.control.fight_interval = 0.3
        result = self.fight(max_seconds=1)
        self.assertEqual(result["fight"]["status"], "max_seconds", result)
        self.assertLessEqual(self.world.clicks, 4)
        self.assertIsNone(self.engine.pending)

    def test_low_health_hands_back_without_pending_effect(self):
        self.build(hp=100, hit_damage=4)
        result = self.fight()
        self.assertEqual(result["status"], "confirmed", result)
        fight = result["fight"]
        self.assertEqual((fight["status"], fight["hits"]), ("low_health", 3))
        self.assertEqual(fight["damage_taken"], {"health_before": 20, "health_after": 8, "lost": 12})
        self.assertNotIn("damage", result)  # les coups reçus du combat sont rendus dans « fight », pas en attente
        self.assertIsNone(self.engine.pending)

    def test_unverified_look_is_lost_target(self):
        self.build(hp=1, look_status="unverified")
        result = self.fight()
        self.assertEqual((result["fight"]["status"], result["fight"]["looks"]), ("lost_target", 0), result)
        self.assertEqual(len(self.world.looks), 1)
        self.assertIsNone(self.engine.pending)

    def test_unreadable_entity_line_is_lost_target_and_never_clicked(self):
        self.build(hp=5, blind_after=1)
        result = self.fight()
        self.assertEqual(result["fight"]["status"], "lost_target", result)
        self.assertEqual(self.world.clicks, 1)

    def test_recoil_within_bound_is_tolerated(self):
        self.build(hp=2, knock=1.0)
        result = self.fight()
        self.assertEqual(result["status"], "confirmed", result)
        self.assertEqual(result["fight"]["status"], "gone")

    def test_recoil_beyond_bound_stays_uncertain(self):
        self.build(hp=2, knock=2.0)
        result = self.fight()
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"), result)
        self.assertIsNotNone(self.engine.pending)
        reconciled = self.engine.reconcile()
        self.assertNotEqual(reconciled["status"], "confirmed")
        self.assertEqual(self.world.clicks, 2)  # jamais de relance

    def test_focus_loss_mid_fight_leaves_an_uncertain_effect_reconciled_by_reading(self):
        self.build(hp=100)
        self.control.fight_interval = 0.3
        self.desktop.lost_focus_at = self.clock() + 0.35
        result = self.fight()
        self.assertEqual(result["status"], "uncertain", result)  # un coup a été émis : jamais « refusé sans entrée »
        self.assertEqual(result["fight"]["status"], "uncertain")
        self.assertGreaterEqual(result["fight"]["hits"], 1)
        self.assertEqual(self.desktop.down, set())
        clicks = self.world.clicks
        self.desktop.lost_focus_at = None
        reconciled = self.engine.reconcile()
        self.assertEqual(reconciled["status"], "confirmed", reconciled)
        self.assertEqual(reconciled["fight"]["status"], "uncertain")
        self.assertTrue(reconciled["fight"]["reason"].endswith("_reconciled"))
        self.assertEqual(self.world.clicks, clicks)  # aucune relance


class WeaponTests(FightCase):
    def test_best_hotbar_weapon_is_held_first(self):
        self.build(hp=1, slots=[BREAD, SWORD] + [None] * 7)
        result = self.fight()
        self.assertEqual(result["status"], "confirmed", result)
        weapon = result["fight"]["weapon"]
        self.assertEqual((weapon["status"], weapon["item"], weapon["changed"]), ("change", SWORD, True))
        self.assertEqual(self.world.selected, 1)
        self.assertEqual(result["fight"]["hits"], 1)

    def test_weapon_false_keeps_the_held_item(self):
        self.build(hp=1, slots=[BREAD, SWORD] + [None] * 7)
        result = self.fight(weapon=False)
        self.assertEqual(result["fight"]["weapon"]["reason"], "disabled")
        self.assertEqual(self.world.selected, 0)

    def test_hold_item_refused_keeps_the_held_item(self):
        self.build(hp=1, slots=[BREAD, SWORD] + [None] * 7, internal=("fight_entity",))
        result = self.fight()
        self.assertEqual(result["status"], "confirmed", result)
        weapon = result["fight"]["weapon"]
        self.assertEqual((weapon["status"], weapon["reason"], weapon["changed"]),
                         ("keep", "hold_refused:not_qualified", False))
        self.assertEqual(self.world.selected, 0)
        self.assertEqual(result["fight"]["hits"], 1)

    def test_unread_hotbar_slots_are_never_chosen(self):
        self.build(hp=1, slots=[BREAD] + [None] * 8)
        self.world.view = Interface.WORLD
        result = self.fight()
        self.assertEqual(result["fight"]["weapon"]["reason"], "no_weapon")
        self.assertEqual(self.world.selected, 0)


if __name__ == "__main__":
    unittest.main()
