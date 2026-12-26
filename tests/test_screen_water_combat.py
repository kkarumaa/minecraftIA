"""``fight_entity`` dans l'eau (tâche D2, docs/eau-et-bateaux.md) : du moteur aux touches, **en simulation**.
``ScreenInputs`` et ``Engine`` réels, bureau, eau et créatures simulés, horloge simulée ; aucune entrée réelle."""

import sys
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import ScreenControl
from runtime.screen_water_combat import fights_in_water

import screen_fixtures as fx
from minecraftia.combat import CHASE_LOOKS
from minecraftia.engine import Engine
from minecraftia.screen_input import resolve_binding
from minecraftia.state import FocusLost
from minecraftia.survival import parse_fighting
from minecraftia.water_combat import DEFAULT_WATER_FIGHT
from test_screen_swim import ASHORE, CONFIG, POND
from water_fight_sim import Creature, FightObserver, FightWorld

DROWNED, GUARDIAN, ELDER = "minecraft:drowned", "minecraft:guardian", "minecraft:elder_guardian"
COD, PIG = "minecraft:cod", "minecraft:pig"
BREAD, SWORD = "minecraft:bread", "minecraft:iron_sword"
FIGHTING = parse_fighting({"fighting": {"entities": [DROWNED, GUARDIAN, ELDER, COD], "deny": [PIG]}})
AFLOAT, UNDER = (104.5, 64.2, 100.5), (104.5, 63.0, 100.5)  # ``UNDER`` : posé au fond, tête sous l'eau


class FightCase(unittest.TestCase):
    def start(self, position=AFLOAT, *, creatures=None, fighting=FIGHTING, **options):
        self.clock = fx.FakeClock()
        profile = fx.options_profile("options_default_qwerty.txt")
        codes = {resolve_binding(profile, f"key.{name}"): name for name in ("jump", "forward")}
        attack = resolve_binding(profile, "key.attack")
        hotbar = {resolve_binding(profile, f"key.hotbar.{index + 1}"): index for index in range(9)}
        names = {**codes, attack: "attack", **{code: f"hotbar.{index + 1}" for code, index in hotbar.items()}}
        self.creature = Creature(DROWNED)
        self.world = world = FightWorld(self.clock, POND, position, codes=codes, attack=attack, hotbar=hotbar,
                                        creatures=[self.creature] if creatures is None else creatures, depth=2,
                                        **options)
        self.terrain, self.fluids = world.maps()
        self.desktop, self.keys, self.on_key = fx.FakeDesktop(self.clock), [], None

        def on_input(event):
            if event[0] in ("key", "button"):
                self.keys.append((self.clock(), names[event[1]], event[2]))
            world.on_input(event)
            if event[0] == "key" and self.on_key is not None:
                self.on_key(names[event[1]], event[2])
        self.desktop.on_input = on_input
        inputs = fx.screen_inputs(self.desktop, fx.FakeFrameSource(self.clock), clock=self.clock)
        self.observer = FightObserver(world, profile, self.clock)
        self.control = control = ScreenControl(self.observer, inputs, fighting=fighting)
        control.internal, control.swim_reader = frozenset({"fight_entity"}), world
        control.terrain, control.fluids = self.terrain, self.fluids
        gain = SimpleNamespace(degrees_per_count=world.gain)
        control.calibration = lambda: SimpleNamespace(yaw=gain, pitch=gain)
        patch = unittest.mock.patch("minecraftia.engine.time",
                                    SimpleNamespace(monotonic=self.clock, sleep=self.clock.advance))
        patch.start()
        self.addCleanup(patch.stop)
        self.engine = Engine(CONFIG, control)
        self.engine.started = True  # l'origine de départ est vérifiée ailleurs
        self.clock.advance(0.2)
        world.run()

    def fight(self, entity=DROWNED, **args):
        return self.engine.propose("fight_entity", {"entity": entity, **args}, self.engine.observe(), internal=True)

    def once(self, condition, effect):
        """``effect()`` une seule fois, au premier pas du monde où ``condition()`` est vraie."""
        done = []

        def on_tick(_):
            if not done and condition():
                done.append(True)
                effect()
        self.world.on_tick = on_tick

    def pressed(self, name):
        return [at for at, key, down in self.keys if key == name and down]

    def ends(self, result, status, *, strikes, in_water=True):
        """Combat terminé et connu : motif, coups, rien en attente, tout relâché. Rend le champ ``fight``."""
        self.assertEqual(result["status"], "confirmed", result)
        found = result["fight"]
        self.assertEqual((found["status"], found["hits"], found["in_water"]), (status, strikes, in_water), found)
        self.assertEqual(len(self.world.strikes), strikes)
        self.assertIsNone(self.engine.pending)
        self.assertEqual((self.desktop.down, self.world.keys), (set(), set()))
        return found

    def refused(self, result, code=None):
        self.assertEqual(result["status"], "refused", result)
        if code is not None:
            self.assertEqual(result["detail_code"], code, result)
        self.assertEqual((self.keys, self.engine.pending), ([], None))


class VictoryTests(FightCase):
    def test_hostile_creatures_are_struck_until_gone_with_the_head_out(self):
        for entity in (DROWNED, GUARDIAN, ELDER):
            with self.subTest(entity):
                self.start(creatures=[Creature(entity)])
                found = self.ends(self.fight(entity), "gone", strikes=2)
                self.assertEqual([strike.entity for strike in self.world.strikes], [entity] * 2)
                self.assertEqual((found["looks"], found["breaths"], found["escape"]), (len(CHASE_LOOKS), 0, None))
                self.assertTrue(found["head_out"])
                self.assertEqual(self.pressed("forward"), [])  # jamais de poursuite
                first, second = self.world.strikes
                self.assertGreaterEqual(second.at - first.at, 0.6)  # recharge gardée

    def test_a_target_that_moves_is_found_again_by_the_gaze_alone(self):
        self.start()
        self.world.on_strike = lambda world: setattr(self.creature, "yaw", 20.0)
        found = self.ends(self.fight(), "gone", strikes=2)
        self.assertEqual([strike.entity for strike in self.world.strikes], [DROWNED] * 2)
        self.assertGreaterEqual(found["reacquired"], 1)
        self.assertEqual(self.pressed("forward"), [])

    def test_blows_exchanged_with_a_shown_target_do_not_end_the_fight(self):
        self.start()
        self.world.on_strike = lambda world: setattr(world, "health", world.health - 2)
        found = self.ends(self.fight(), "gone", strikes=2)
        self.assertEqual(found["damage_taken"]["lost"], 4)

    def test_the_best_weapon_is_proven_in_hand_before_any_blow(self):
        self.start(slots=[BREAD, SWORD] + [None] * 7)
        found = self.ends(self.fight(), "gone", strikes=2)
        self.assertEqual((found["weapon"]["item"], found["weapon"]["changed"]), (SWORD, True))
        self.assertEqual([strike.held for strike in self.world.strikes], [SWORD] * 2)
        self.assertEqual(len(self.pressed("hotbar.2")), 1)

    def test_a_weapon_that_is_not_proven_allows_no_blow(self):
        self.start(slots=[BREAD, SWORD] + [None] * 7)
        self.world.hotbar_works = False
        self.ends(self.fight(), "weapon_unproven", strikes=0)

    def test_the_held_item_is_kept_on_request(self):
        self.start(slots=[BREAD, SWORD] + [None] * 7)
        self.ends(self.fight(weapon=False), "gone", strikes=2)
        self.assertEqual(self.pressed("hotbar.2"), [])


class RefusalTests(FightCase):
    def test_without_the_permission_nothing_is_pressed(self):
        self.start(fighting=None)
        self.refused(self.fight())

    def test_other_entities_are_refused_without_input(self):
        cases = (("not_hostile", COD, COD), ("entity_forbidden", PIG, PIG), ("entity_mismatch", DROWNED, GUARDIAN),
                 ("entity_forbidden", "minecraft:player", "minecraft:player"))
        for code, asked, aimed in cases:
            with self.subTest(code=code, asked=asked):
                self.start(creatures=[Creature(aimed)])
                self.refused(self.fight(asked), code)

    def test_a_target_out_of_reach_or_unread_is_refused_and_never_approached(self):
        for change in (lambda: setattr(self.creature, "reach", False),
                       lambda: setattr(self.observer, "entity_known", False)):
            self.start()
            change()
            self.refused(self.fight(), "entity_not_targeted")

    def test_bubbles_missing_in_unseen_water_mean_breathing_first(self):
        self.start(UNDER)
        self.fluids.cells.clear()
        self.world.air_ticks = 150
        self.refused(self.fight(), "breathe_first")


class LandTests(FightCase):
    def test_a_player_ashore_keeps_the_fight_of_the_land(self):
        self.start(ASHORE)
        with unittest.mock.patch.object(self.control, "_fight") as land:
            self.assertEqual(self.fight()["status"], "confirmed")
        self.assertIsNone(land.call_args.args[0].kind)
        self.assertEqual(self.keys, [])

    def test_a_player_moving_ashore_is_still_refused(self):
        self.start((98.5, 65.6, 98.5))
        self.refused(self.fight())

    def test_a_boat_or_a_ledge_above_the_water_is_not_the_water(self):
        self.start()
        reading = SimpleNamespace(screen="jeu", dimension=CONFIG.dimension, position=(104.5, 65.0, 100.5),
                                  stationary=False)
        self.assertTrue(fights_in_water(self.control, reading))
        with unittest.mock.patch("runtime.screen_water_combat.aboard", return_value=True):
            self.assertFalse(fights_in_water(self.control, reading))
        reading.stationary = True
        self.assertFalse(fights_in_water(self.control, reading))


class BreathTests(FightCase):
    def breathed(self):
        for strike in self.world.strikes:
            self.assertFalse(strike.head_under)
            self.assertGreaterEqual(strike.air, DEFAULT_WATER_FIGHT.resume_air)

    def test_low_air_at_the_start_is_taken_before_the_first_blow(self):
        self.start(UNDER)
        self.world.air_ticks = 100
        self.assertEqual(self.ends(self.fight(), "gone", strikes=2)["breaths"], 1)
        self.breathed()

    def test_a_full_air_read_under_water_without_any_proof_is_unknown(self):
        self.start(UNDER)
        self.world.shown_air = lambda air: 20
        self.assertEqual(self.ends(self.fight(), "gone", strikes=2)["breaths"], 1)
        self.assertFalse(self.world.strikes[0].head_under)

    def test_low_air_during_the_fight_suspends_it(self):
        self.start()

        def drag(world):
            if len(world.strikes) == 1:
                world.position[1], world.velocity[1], world.air_ticks = 63.0, 0.0, 100
        self.world.on_strike = drag
        self.assertEqual(self.ends(self.fight(), "gone", strikes=2)["breaths"], 1)
        self.breathed()

    def test_a_proven_air_allows_a_blow_on_the_way_up(self):
        self.start(UNDER)
        self.creature.hp, self.world.air_ticks = 1, 230

        def pin(world):
            world.position[1], world.velocity[1] = 63.0, 0.0
        self.world.on_tick = pin
        self.world.on_strike = lambda world: setattr(world, "on_tick", None)
        self.assertEqual(self.ends(self.fight(), "gone", strikes=1)["breaths"], 0)
        self.assertTrue(self.world.strikes[0].head_under)

    def test_an_air_that_does_not_come_back_ends_the_fight_at_the_surface(self):
        for reason, shown in (("low_air", 5), ("air_unknown", None)):
            with self.subTest(reason):
                self.start()
                self.world.shown_air = lambda air, shown=shown: shown
                found = self.ends(self.fight(), reason, strikes=0)
                self.assertTrue(found["head_out"])
                self.assertEqual((found["escape"]["goal"], found["escape"]["status"]), ("surface", "head_out"))

    def test_a_head_that_never_comes_out_is_uncertain_and_never_strikes(self):
        self.start(UNDER)
        self.world.shown_air = lambda air: 20

        def pin(world):
            world.position[1], world.velocity[1] = 63.0, 0.0
        self.world.on_tick = pin
        began, result = self.clock(), self.fight()
        self.assertEqual((result["status"], result["fight"]["status"], result["fight"]["reason"]),
                         ("uncertain", "uncertain", "not_surfaced"), result)
        self.assertEqual((result["fight"]["in_water"], result["fight"]["head_out"]), (True, False))
        self.assertEqual(self.world.strikes, [])
        self.assertLess(self.clock() - began, 12.0)
        self.assertEqual(self.engine.reconcile()["status"], "confirmed")
        self.assertIsNone(self.engine.pending)


class FlightTests(FightCase):
    def test_low_health_leads_to_a_known_bank_despite_new_wounds(self):
        self.start()
        self.world.on_strike = lambda world: setattr(world, "health", 10)
        self.once(lambda: "forward" in self.world.keys, lambda: setattr(self.world, "health", 8))
        found = self.ends(self.fight(), "low_health", strikes=1, in_water=False)
        self.assertEqual((found["escape"]["goal"], found["escape"]["status"]), ("bank", "landed"))
        x, z = self.world.column()
        self.assertEqual(found["escape"]["bank"], [x, 65, z])
        self.assertTrue(self.world.on_ground)
        self.assertEqual(self.world.health, 8)

    def test_a_low_health_at_the_start_allows_no_blow(self):
        self.start()
        self.world.health = 11
        found = self.ends(self.fight(), "low_health", strikes=0, in_water=False)
        self.assertEqual(found["escape"]["status"], "landed")

    def test_without_a_known_bank_the_surface_is_the_way_out(self):
        self.start()
        for cell in [cell for cell in self.fluids.cells if (cell[0], cell[2]) not in POND]:
            del self.fluids.cells[cell]
        self.world.on_strike = lambda world: setattr(world, "health", 10)
        found = self.ends(self.fight(), "low_health", strikes=1)
        self.assertEqual((found["escape"]["goal"], found["head_out"]), ("surface", True))
        self.assertEqual(self.pressed("forward"), [])

    def test_a_wound_from_a_target_that_is_not_shown_makes_the_player_flee(self):
        """Trident d'un noyé, rayon d'un gardien : hors de portée de coup, F3 ne montre plus la créature."""
        for entity in (DROWNED, GUARDIAN):
            with self.subTest(entity):
                self.start(creatures=[Creature(entity)])
                self.world.on_strike = lambda world: setattr(world.creatures[0], "reach", False)
                self.once(lambda: self.world.strikes and self.clock() > self.world.strikes[0].at + 1.3,
                          lambda: setattr(self.world, "health", 18))
                found = self.ends(self.fight(entity), "hurt_unseen", strikes=1, in_water=False)
                self.assertEqual((found["escape"]["goal"], found["escape"]["status"]), ("bank", "landed"))


class StopTests(FightCase):
    def test_a_lost_target_is_never_struck(self):
        def unread(world):
            self.observer.entity_known = False

        def replaced(world):
            world.creatures[:] = [Creature(COD)]
        for status, change in (("lost_target", unread), ("gone", replaced)):
            with self.subTest(status):
                self.start()
                self.world.on_strike = change
                self.ends(self.fight(), status, strikes=1)
                self.assertEqual([strike.entity for strike in self.world.strikes], [DROWNED])

    def test_a_reading_grown_old_before_the_press_is_taken_again(self):
        self.start()
        self.creature.hp, slowed = 1, []

        def slow(name, down):
            if name == "jump" and not down and not slowed:
                slowed.append(True)
                self.clock.advance(1.0)
        self.on_key = slow
        self.ends(self.fight(), "gone", strikes=1)
        self.assertTrue(slowed)
        self.assertLessEqual(self.world.strikes[0].sight_age, DEFAULT_WATER_FIGHT.sight_age)

    def test_blows_and_time_are_bounded(self):
        self.start(creatures=[Creature(DROWNED, hp=100)])
        self.ends(self.fight(max_hits=3), "max_hits", strikes=3)
        self.start(creatures=[Creature(DROWNED, hp=100)])
        began, result = self.clock(), self.fight(max_seconds=2)
        self.assertEqual(result["fight"]["status"], "max_seconds", result)
        self.assertLessEqual(len(self.world.strikes), 3)
        self.assertLess(self.clock() - began, 5.0)

    def test_the_zone_and_an_unknown_health_stop_it(self):
        def leave_zone(world):
            self.control.zone = SimpleNamespace(contains=lambda *_: False)
        for reason, change in (("out_of_zone", leave_zone),
                               ("health_unknown", lambda world: setattr(world, "health", None))):
            with self.subTest(reason):
                self.start()
                self.world.on_strike = change
                self.assertTrue(self.ends(self.fight(), reason, strikes=1)["head_out"])


class InterruptionTests(FightCase):
    """Arrêt d'urgence et focus perdu, à chaque phase : plus aucun appui, joueur signalé dans l'eau."""

    def prepare(self, phase, effect):
        self.start(UNDER if phase == "breathe" else AFLOAT)
        world, self.cut = self.world, None

        def cut():
            self.cut = self.clock()
            effect()
        if phase == "strike":
            world.on_strike = lambda _: cut()
        elif phase == "breathe":
            world.air_ticks = 100
            self.once(lambda: "jump" in world.keys, cut)
        elif phase == "search":
            world.on_strike = lambda _: setattr(self.creature, "reach", False)
            self.once(lambda: world.strikes and self.clock() > world.strikes[0].at + 1.3, cut)
        else:
            world.on_strike = lambda _: setattr(world, "health", 10)
            self.once(lambda: "forward" in world.keys, cut)

    def interrupted(self, result, reason):
        self.assertEqual((result["status"], result["fight"]["status"], result["fight"]["reason"]),
                         ("uncertain", "uncertain", reason), result)
        self.assertIs(result["fight"]["in_water"], True)
        self.assertEqual(result["fight"]["hits"], len(self.world.strikes))
        self.assertEqual((self.desktop.down, self.world.keys), (set(), set()))
        return [key for at, key, down in self.keys if down and at > self.cut]

    def test_nothing_is_pressed_after_a_stop_or_a_lost_focus_then_a_reading_settles(self):
        for phase in ("strike", "breathe", "search", "flee"):
            for attribute, reason in (("stop_at", "stopped"), ("lost_focus_at", "focus_lost")):
                with self.subTest(phase=phase, reason=reason):
                    self.prepare(phase, lambda attribute=attribute: setattr(self.desktop, attribute, self.clock()))
                    self.assertEqual(self.interrupted(self.fight(), reason), [])
                    count = len(self.keys)
                    self.desktop.stop_at = self.desktop.lost_focus_at = None
                    self.desktop.stop_file = False
                    settled = self.engine.reconcile()
                    self.assertEqual((settled["status"], len(self.keys)), ("confirmed", count), settled)
                    self.assertEqual((settled["fight"]["reason"], settled["fight"]["in_water"]),
                                     (f"{reason}_reconciled", True))
                    self.assertIsNone(self.engine.pending)

    def test_a_focus_lost_seen_by_the_complete_reading(self):
        self.prepare("strike", lambda: setattr(self.observer, "broken", FocusLost("focus")))
        self.assertEqual(self.interrupted(self.fight(), "focus_lost"), [])

    def test_an_unexpected_error_is_followed_by_a_bounded_rise_only(self):
        self.prepare("strike", lambda: setattr(self.observer, "broken", RuntimeError("panne")))
        result = self.fight()
        self.assertEqual(self.interrupted(result, "error"), ["jump"])
        self.assertIs(result["fight"]["head_out"], True)


if __name__ == "__main__":
    unittest.main()
