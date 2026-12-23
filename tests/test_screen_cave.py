"""Grottes noyées au backend écran (``runtime.screen_cave``) et au moteur : SUB-04. **En simulation** :
``ScreenInputs`` réel, bureau simulé, grotte de ``cave_sim``, horloge simulée ; aucune fenêtre, aucune entrée réelle."""

import sys
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_cave import CAVE_CAPABILITIES, ScreenCaver
from runtime.screen_control import INTERNAL_QUALIFIED, InputAborted, ScreenControl
from runtime.screen_effects import Breath

import screen_fixtures as fx
from cave_sim import CaveWorld
from minecraftia.air_watch import AirWatch
from minecraftia.cave import Guide
from minecraftia.effects import WATER_BREATHING, EffectBook
from minecraftia.engine import RULES, Engine, Stopped
from minecraftia.screen_input import DEFAULT_LIMITS, resolve_binding
from minecraftia.state import FocusLost
from minecraftia.swim import SwimRefused
from minecraftia.water_config import DEFAULT_WATER
from minecraftia.water_map import EMPTY_FLUID
from test_cave import cave, line
from test_screen_dive import HELD
from test_screen_swim import CONFIG, LEVEL, SwimCase, WaterObserver
from water_sim import STONE, SwimBody

NAMES = ("jump", "forward", "sneak")


class CaveScreenCase(SwimCase):
    def build(self, *pockets, false=(), width=(100,), breath=None, zone_ok=lambda position: True, crouch=HELD,
              **options):
        """``false`` : poches que la carte croit pleines d'air et qui sont noyées ; ``breath`` : durée (s) de
        respiration aquatique lue."""
        self.clock = fx.FakeClock()
        text = (ROOT / "tests" / "data" / "options_default_qwerty.txt").read_text(encoding="utf-8")
        self.profile = fx.options_profile(None, text=text + crouch)
        codes = {resolve_binding(self.profile, f"key.{name}"): name for name in NAMES}
        wet, air = cave(*pockets, width=width)
        flooded = {(x, LEVEL + 1, 100) for x in false}
        self.world = CaveWorld(self.clock, wet | flooded, air - flooded, (100.5, 64.2, 100.5), codes=codes,
                               lies=dict.fromkeys(flooded, EMPTY_FLUID), **options)
        self.terrain, self.fluids = self.world.maps()
        self.desktop, self.keys = fx.FakeDesktop(self.clock), []

        def on_input(event):
            if event[0] == "key":
                self.keys.append((self.clock(), codes[event[1]], event[2]))
            self.world.on_input(event)
        self.desktop.on_input = on_input
        self.inputs = fx.screen_inputs(self.desktop, fx.FakeFrameSource(self.clock), clock=self.clock)
        self.icons = {WATER_BREATHING}
        if breath is not None:
            book = EffectBook()
            book.note_panel({WATER_BREATHING: breath}, self.clock(), "eau")
            breath = Breath(book, lambda: (frozenset(self.icons), self.clock()))
            self.world.shown_air = lambda air: 20
        self.current = ScreenCaver(
            self.inputs, self.world, self.profile, self.terrain, self.fluids, zone_ok=zone_ok,
            gain=lambda: self.world.gain, pitch_gain=lambda: self.world.gain, look_limits=DEFAULT_LIMITS,
            breath=breath, learn=lambda: self.world.look_down(self.fluids))
        return self.current

    def explore(self, x):
        return self.current.explore((x, LEVEL, 100))

    def past(self, x, effect):
        """``effect(monde)`` une seule fois, dès que le joueur passe ``x``."""
        def change(world):
            self.changed = self.clock()
            effect(world)
        self.when(lambda world: world.position[0] > x, change)

    def surfaced(self, status, reason, column):
        report = self.ends(status, reason)
        self.assertTrue(report["head_out"], report)
        self.assertFalse(self.world.head_under)
        self.assertEqual(self.world.column(), (column, 100), report)
        return report

    def comes_back(self, reason, column=100):
        report = self.surfaced("stopped", reason, column)
        self.assertEqual((report["turned_back"], report["pockets"]), (reason, []))
        self.assertLessEqual(report["dive_seconds"], DEFAULT_WATER.max_dive_seconds)
        self.assertGreater(self.world.health, 0)
        return report


class PocketTests(CaveScreenCase):
    def test_two_pockets_one_after_the_other_with_the_air_refilled(self):
        self.build(102, 104)
        self.explore(104)
        report = self.surfaced("pocket", "proven", 104)
        self.assertEqual(report["pockets"], [[102, LEVEL, 100], [104, LEVEL, 100]])
        self.assertEqual((report["air"], report["turned_back"]), ([104, LEVEL, 100], None))
        self.assertLessEqual(report["dive_seconds"], DEFAULT_WATER.max_dive_seconds)
        self.assertEqual((self.world.health, self.world.air), (20, 20))

    def test_the_air_is_read_full_again_before_leaving_a_pocket(self):
        self.build(102, 104)
        left = []
        self.when(lambda world: world.position[0] > 103.0, lambda world: left.append(world.air_ticks))
        self.explore(104)
        self.surfaced("pocket", "proven", 104)
        # Sans attente, les 2,5 s du premier passage s'ajouteraient à celles du second.
        self.assertGreater(left[0], 300 - 20 * 2.5)

    def test_without_full_air_the_player_never_leaves(self):
        self.build(102)
        self.world.shown_air = lambda air: 18
        self.explore(102)
        self.surfaced("stopped", "air_not_full", 100)
        self.assertEqual(self.pressed("sneak"), [])

    def test_a_flooded_pocket_is_never_believed(self):
        self.build(102, false=(102,))
        self.explore(102)
        self.assertEqual(self.comes_back("false_pocket")["air"], [100, LEVEL, 100])
        self.assertEqual(self.world.health, 20)

    def test_air_always_shown_full_proves_nothing(self):
        self.build(102, false=(102,))
        self.world.shown_air = lambda air: 20
        self.explore(102)
        self.comes_back("air_unknown")

    def test_a_flooded_pocket_read_full_after_a_long_immersion_stays_unknown(self):
        """L'air lu passe d'un coup de 16 à 20, à la hauteur où la tête serait sortie : ce n'est pas une hausse."""
        self.build(103, false=(103,))
        full = []

        def shown(air):
            if self.world.position[0] > 103 and self.world.position[1] > LEVEL - 0.6:
                full.append(self.clock())
            return 20 if full else 16 if self.world.head_under else 20
        self.world.shown_air = shown
        self.explore(103)
        self.comes_back("air_unknown")
        self.assertTrue(full)

    def test_a_refill_already_over_when_the_examination_starts_is_still_seen(self):
        """Immersion courte : l'air est plein dès les premières lectures de la poche. La hausse depuis le dernier air lu
        sous l'eau le prouve ; sans elle, un air plein après 2 s d'immersion resterait inconnu."""
        self.build(102)

        def shorten(world):
            world.air_ticks = 280
        self.when(lambda world: world.position[0] > 102.2, shorten)
        self.explore(102)
        self.surfaced("pocket", "proven", 102)
        self.assertLess(self.current.report()["dive_seconds"], 4.0)

    def test_a_pocket_closed_by_a_block_is_not_surfaced(self):
        self.build(102, hidden={(102, LEVEL + 1, 100)})
        self.explore(102)
        self.assertIn(self.current.report()["reason"], ("dive_timeout", "path_blocked", "not_surfaced"))
        self.comes_back(self.current.report()["reason"])


class ReturnTests(CaveScreenCase):
    """Chaque motif de demi-tour : retour par le chemin connu, tête sortie à l'air de départ."""

    def turns_back(self, reason, effect, *, pocket=103, x=101.3, **options):
        self.build(pocket, **options)
        self.past(x, effect)
        self.explore(pocket)
        return self.comes_back(reason)

    def test_unread_air(self):
        self.turns_back("air_unknown", lambda world: setattr(world, "shown_air", lambda air: None))

    def test_low_air(self):
        self.turns_back("low_air", lambda world: setattr(world, "shown_air", lambda air: 10))

    def test_a_loss_of_health(self):
        self.turns_back("damage", lambda world: setattr(world, "health", 19))

    def test_an_unreadable_position(self):
        def blind(world):
            until = self.clock() + 0.3
            world.blind = lambda now: now < until
        self.turns_back("unreadable", blind)

    def test_an_obstacle_that_was_not_seen(self):
        self.turns_back("path_blocked", lambda world: None, x=101.0,
                        hidden={(102, LEVEL, 100), (102, LEVEL - 1, 100)})

    def test_a_way_known_closed_ahead_is_not_even_tried(self):
        reached = []

        def close(world):
            for y in (LEVEL - 1, LEVEL):
                self.terrain.placed((103, y, 100), STONE, 2.0)
            world.on_tick = lambda sim: reached.append(sim.position[0])
        self.turns_back("path_closed", close)
        self.assertLess(max(reached), 102.2)  # élan compris, le corps n'entre pas dans la case

    def test_a_cell_that_became_doubtful_is_not_entered(self):
        self.turns_back("unseen_on_path", lambda world: self.fluids.crossed((103, LEVEL, 100), 2.0))

    def test_a_current_that_leaves_the_line(self):
        def push(world):
            until, world.current = self.clock() + 0.8, (0.0, 3.0)

            def calm(sim):
                if self.clock() > until:
                    sim.current = (0.0, 0.0)
            world.on_tick = calm
        self.turns_back("off_path", push, width=(99, 100, 101))

    def test_a_slow_way_out_turns_back_while_the_return_still_fits(self):
        class Slow(SwimBody):
            """Un courant contraire à l'aller, favorable au retour."""

            def thrust(self, world):
                return 0.007 if super().thrust(world) and world.yaw < 0 else super().thrust(world)
        self.build(103, body=Slow())
        self.explore(103)
        self.comes_back("dive_timeout")

    def test_the_turn_happens_exactly_when_only_the_return_is_left(self):
        self.build(103)
        caver, position = self.current, (102.5, 63.1, 100.5)
        caver.air = AirWatch(0.0)
        guide = Guide(line(100, 103), (103, LEVEL, 100), self.terrain, 0.0)
        last = DEFAULT_WATER.max_dive_seconds - guide.back(position)
        self.assertFalse(caver._late(guide, position, last - 0.01))
        self.assertTrue(caver._late(guide, position, last + 0.01))

    def test_a_return_that_closes_leads_to_the_other_air_and_says_it_is_not_proven(self):
        self.build(103)

        def close(world):
            for y in (LEVEL - 1, LEVEL):
                self.terrain.placed((101, y, 100), STONE, 2.0)
                world.blocks.add((101, y, 100))
        self.past(102.4, close)
        self.explore(103)
        report = self.surfaced("stopped", "return_closed", 103)
        self.assertEqual((report["air"], report["exit"], report["pockets"]), (None, [103, LEVEL, 100], []))


class BreathTests(CaveScreenCase):
    """Respiration aquatique (D1) : l'air lu reste plein, la poche se prouve par une nouvelle lecture de l'eau."""

    def test_a_longer_passage_and_a_pocket_read_again(self):
        self.build(104, breath=90.0)
        self.explore(104)
        self.assertEqual(self.surfaced("pocket", "proven", 104)["pockets"], [[104, LEVEL, 100]])

    def test_the_same_passage_is_refused_without_the_effect(self):
        with self.assertRaises(SwimRefused) as caught:
            self.build(104).explore((104, LEVEL, 100))
        self.assertEqual((caught.exception.code, self.keys), ("dive_too_long", []))

    def test_a_flooded_pocket_is_told_by_the_reading(self):
        self.build(104, false=(104,), breath=90.0)
        self.explore(104)
        self.surfaced("stopped", "false_pocket", 100)

    def test_without_a_new_reading_nothing_is_proven(self):
        self.build(104, breath=90.0)
        look, looks = self.current.learn, []

        def learn():
            looks.append(True)
            return look() if len(looks) == 1 else False  # l'air de départ est relu, pas la poche
        self.current.learn = learn
        self.explore(104)
        self.surfaced("stopped", "pocket_unproven", 100)

    def test_an_effect_lost_on_the_way_never_proves_the_pocket(self):
        self.build(104, breath=90.0)
        self.past(102.5, lambda world: self.icons.clear())
        self.explore(104)
        self.assertIn(self.current.report()["reason"], ("air_unknown", "pocket_unproven", "dive_timeout"))
        self.surfaced("stopped", self.current.report()["reason"], 100)


class SightTests(CaveScreenCase):
    """Lecture complète d'une poche sous respiration aquatique : aucune garde ne joue pendant qu'elle dure."""

    def at_pocket(self, effect, pocket=104, **options):
        """``effect()`` pendant la lecture de la poche ; la première lecture est celle de l'air de départ."""
        self.build(pocket, **{"breath": 90.0, **options})
        look, self.looks = self.current.learn, []

        def learn():
            self.looks.append(self.clock())
            if len(self.looks) == 2:
                effect()
            return look()
        self.current.learn = learn

    def test_a_reading_longer_than_its_reserve_ends_in_a_return_without_another_try(self):
        self.at_pocket(lambda: self.clock.advance(2.0))
        self.explore(104)
        report = self.surfaced("stopped", "sight_overrun", 100)
        self.assertEqual((len(self.looks), report["pockets"]), (2, []))
        self.assertGreaterEqual(report["sight_seconds"], 2.0)

    def test_a_long_reading_within_its_reserve_still_proves_the_pocket(self):
        self.at_pocket(lambda: self.clock.advance(1.4))
        self.explore(104)
        self.surfaced("pocket", "proven", 104)

    def test_an_effect_lost_during_the_reading_never_proves_the_pocket(self):
        for seconds, flooded in ((1.0, ()), (1.0, (104,)), (2.0, ())):
            with self.subTest(seconds=seconds, flooded=flooded):
                def lose(seconds=seconds):
                    self.icons.clear()
                    self.clock.advance(seconds)
                self.at_pocket(lose, false=flooded)
                self.explore(104)
                self.surfaced("stopped", "air_unknown", 100)
                # De la dernière preuve de l'effet à la tête sortie, lecture comprise.
                self.assertLessEqual(self.clock() - self.looks[1], DEFAULT_WATER.max_dive_seconds)

    def test_the_time_of_the_reading_counts_when_the_effect_is_gone(self):
        self.build(103)
        caver = self.current
        caver.air = AirWatch(0.0)
        guide = Guide(line(100, 103), (103, LEVEL, 100), self.terrain, 0.0)
        position = (103.5, 64.2, 100.5)
        reserve, back = caver.cave_limits.sight_seconds, guide.back(position)
        now = DEFAULT_WATER.max_dive_seconds - reserve - back
        ends = {"at": 100.0}
        caver.breath = SimpleNamespace(deadline=lambda at: ends["at"])
        self.assertFalse(caver._sight_refused(guide, position, now - 0.01))
        self.assertTrue(caver._sight_refused(guide, position, now + 0.01))
        ends["at"] = 1.0 + reserve + back
        self.assertFalse(caver._sight_refused(guide, position, 0.99))
        self.assertTrue(caver._sight_refused(guide, position, 1.01))

    def test_an_effect_too_short_for_the_reading_and_the_return_forbids_the_reading(self):
        self.at_pocket(lambda: None, pocket=102, breath=17.5)  # 7,5 s une fois la marge retirée
        self.explore(102)
        self.surfaced("stopped", "pocket_unproven", 100)
        self.assertEqual(len(self.looks), 1)

    def test_a_stop_or_a_lost_focus_during_the_reading_sends_nothing_more(self):
        for attribute, code, error in (("stop_at", "stopped", None), ("lost_focus_at", "focus_lost", None),
                                       ("stop_at", "stopped", Stopped("arrêt")),
                                       ("lost_focus_at", "focus_lost", FocusLost("focus"))):
            with self.subTest(code=code, raised=error is not None):
                def cut(attribute=attribute, error=error):
                    self.clock.advance(1.0)
                    self.changed = self.clock()
                    setattr(self.desktop, attribute, self.changed)
                    if error is not None:
                        raise error
                self.at_pocket(cut)
                with self.assertRaises(InputAborted) as caught:
                    self.explore(104)
                self.assertTrue(caught.exception.emitted)
                self.assertIsNone(self.ends("interrupted", code)["head_out"])
                self.assertEqual([entry for entry in self.keys if entry[0] >= self.changed and entry[2]], [])
                self.assertEqual((len(self.looks), self.current.report()["pockets"]), (2, []))


class RefusalTests(CaveScreenCase):
    def refused(self, code, change=lambda: None, **options):
        self.build(102, **options)
        change()
        with self.assertRaises(SwimRefused) as caught:
            self.explore(102)
        self.assertEqual((caught.exception.code, self.keys, self.current.emitted), (code, [], False))

    def test_refusals_press_nothing(self):
        self.refused("no_known_way", lambda: self.fluids.cells.pop((101, LEVEL, 100)))
        self.refused("pocket_unknown", lambda: self.fluids.cells.pop((102, LEVEL + 1, 100)))
        self.refused("out_of_zone", zone_ok=lambda position: position[0] < 102)
        self.refused("sneak_toggled", crouch="toggleCrouch:true\n")


class InterruptionTests(CaveScreenCase):
    """Arrêt d'urgence et focus perdu : tout est relâché, rien ne suit, à l'aller comme au retour."""

    def cut(self, attribute, code, *, returning):
        self.build(103)

        def change(world):
            self.changed = self.clock()
            setattr(self.desktop, attribute, self.changed)

        if returning:
            def wait_for_the_turn(world):
                world.shown_air = lambda air: None
                self.when(lambda sim: sim.yaw > 0 and "forward" in sim.keys, change)
            self.when(lambda world: world.position[0] > 101.6, wait_for_the_turn)
        else:
            self.when(lambda world: world.position[0] > 101.6, change)
        with self.assertRaises(InputAborted) as caught:
            self.explore(103)
        self.assertTrue(caught.exception.emitted)
        report = self.ends("interrupted", code)  # in_water signalé, touches relâchées
        self.assertIsNone(report["head_out"])
        self.assertTrue(self.world.head_under)
        self.assertEqual([entry for entry in self.keys if entry[0] > self.changed and entry[2]], [])
        self.assertLess(self.clock() - self.changed, 0.2)

    def test_an_emergency_stop(self):
        for returning in (False, True):
            with self.subTest(returning=returning):
                self.cut("stop_at", "stopped", returning=returning)

    def test_a_lost_focus(self):
        for returning in (False, True):
            with self.subTest(returning=returning):
                self.cut("lost_focus_at", "focus_lost", returning=returning)

    def test_an_unexpected_error_leads_back_to_the_air(self):
        self.build(103)

        def fail(world):
            def broken(now):
                world.blind = lambda now: False
                raise RuntimeError("panne")
            world.blind = broken
        self.past(101.6, fail)
        with self.assertRaises(InputAborted) as caught:
            self.explore(103)
        self.assertEqual(caught.exception.code, "error")
        self.surfaced("interrupted", "error", 100)


class EngineTests(CaveScreenCase):
    def start(self):
        self.build(102)
        self.control = control = ScreenControl(WaterObserver(self.world, self.profile, self.clock), self.inputs)
        control.internal, control.swim_reader = frozenset(CAVE_CAPABILITIES), self.world
        control.terrain, control.fluids = self.terrain, self.fluids
        gain = SimpleNamespace(degrees_per_count=self.world.gain)
        control.calibration = lambda: SimpleNamespace(yaw=gain, pitch=gain)
        patch = unittest.mock.patch("minecraftia.engine.time",
                                    SimpleNamespace(monotonic=self.clock, sleep=self.clock.advance))
        patch.start()
        self.addCleanup(patch.stop)
        self.engine = Engine(CONFIG, control)
        self.engine.started = True  # l'origine de départ est vérifiée ailleurs
        self.clock.advance(0.2)
        self.world.run()

    def propose(self, internal=True):
        return self.engine.propose("swim_to_pocket", {"to": [102, LEVEL, 100]}, self.engine.observe(),
                                   internal=internal)

    def test_a_pocket_is_confirmed_by_the_engine(self):
        self.start()
        result = self.propose()
        self.assertEqual((result["status"], result["swim"]["status"]), ("confirmed", "pocket"), result)
        self.assertEqual((result["swim"]["in_water"], result["swim"]["head_out"]), (True, True))
        self.assertIsNone(self.engine.pending)
        self.released()

    def test_it_is_internal_only(self):
        self.start()
        self.assertNotIn("swim_to_pocket", RULES)
        self.assertIn("swim_to_pocket", INTERNAL_QUALIFIED)
        self.assertEqual(self.propose(internal=False)["status"], "refused")
        self.assertEqual(self.keys, [])

    def test_a_turn_back_is_a_failure_that_leaves_nothing_pending(self):
        self.start()
        self.past(101.3, lambda world: setattr(world, "shown_air", lambda air: 10))
        result = self.propose()
        self.assertEqual((result["status"], result["code"]), ("failed", "action_failed"), result)
        self.assertEqual((result["swim"]["reason"], result["swim"]["head_out"]), ("low_air", True))
        self.assertIsNone(self.engine.pending)

    def test_an_emergency_stop_is_reconciled_without_input(self):
        self.start()
        self.past(101.3, lambda world: setattr(self.desktop, "stop_file", True))
        result = self.propose()
        self.assertEqual((result["status"], result["code"]), ("uncertain", "stopped"), result)
        self.assertEqual((result["swim"]["in_water"], result["swim"]["head_out"]), (True, None))
        self.released()
        count = len(self.keys)
        self.desktop.stop_file = False
        result = self.engine.reconcile()
        self.assertEqual((result["status"], result["swim"]["in_water"], len(self.keys)), ("failed", True, count))
        self.assertIsNone(self.engine.pending)


if __name__ == "__main__":
    unittest.main()
