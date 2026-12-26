"""Grottes noyées au backend écran (``runtime.screen_cave``) et au moteur : SUB-04. **En simulation** :
``ScreenInputs`` réel, bureau simulé, grotte de ``cave_sim``, horloge simulée ; aucune fenêtre, aucune entrée réelle."""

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

from runtime.screen_cave import CAVE_CAPABILITIES, BandTracker, ScreenCaver
from runtime.screen_control import INTERNAL_QUALIFIED, InputAborted, ScreenControl
from runtime.screen_tracker import ScreenTracker

import screen_fixtures as fx
from cave_sim import CaveWorld
from minecraftia.air_watch import AirWatch
from minecraftia.cave import PROVEN, Guide, plan_cave
from minecraftia.effects import CONDUIT_POWER, NIGHT_VISION, WATER_BREATHING
from minecraftia.engine import RULES, Engine, Stopped
from minecraftia.screen_input import DEFAULT_LIMITS, resolve_binding
from minecraftia.state import FocusLost, Uncertain
from minecraftia.swim import SURFACE, SwimReading, SwimRefused
from minecraftia.terrain import STANDING_EYE
from minecraftia.water_config import DEFAULT_WATER
from minecraftia.water_map import EMPTY_FLUID
from test_cave import cave, line
from test_screen_dive import HELD
from test_screen_swim import CONFIG, LEVEL, SwimCase, WaterObserver
from water_sim import STONE, SwimBody

NAMES = ("jump", "forward", "sneak")


class CaveScreenCase(SwimCase):
    def build(self, *pockets, false=(), width=(100,), icons=(), zone_ok=lambda position: True, crouch=HELD,
              **options):
        """``false`` : poches que la carte croit pleines d'air et qui sont noyées ; ``icons`` : effets montrés."""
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
        self.icons, self.unread = set(icons), None
        self.current = ScreenCaver(
            self.inputs, self.world, self.profile, self.terrain, self.fluids, zone_ok=zone_ok,
            gain=lambda: self.world.gain, look_limits=DEFAULT_LIMITS, look=self.look)
        return self.current

    def look(self):
        """Icônes d'effet de la vue de jeu, sans aucune durée ; ``unread`` : erreur levée à leur place."""
        if self.unread is not None:
            raise self.unread
        return frozenset(self.icons), self.clock()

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
        self.build(102, 105)
        self.explore(105)
        report = self.surfaced("pocket", "proven", 105)
        self.assertEqual(report["pockets"], [[102, LEVEL, 100], [105, LEVEL, 100]])
        self.assertEqual((report["air"], report["turned_back"]), ([105, LEVEL, 100], None))
        self.assertLessEqual(report["dive_seconds"], DEFAULT_WATER.max_dive_seconds)
        self.assertEqual((self.world.health, self.world.air), (20, 20))

    def test_the_air_is_read_full_again_before_leaving_a_pocket(self):
        self.build(102, 105)
        left = []
        self.when(lambda world: world.position[0] > 103.0, lambda world: left.append(world.air_ticks))
        self.explore(105)
        self.surfaced("pocket", "proven", 105)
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

    def test_an_eye_that_only_breaks_the_surface_judges_nothing(self):
        """Vu en jeu : l'œil affleure et replonge, l'air lu remonte puis rebaisse ; la vraie poche était jugée fausse.
        L'examen recommence quand la tête est franchement sortie."""
        self.build(102)
        self.explore(102)
        current, out = self.current, LEVEL + SURFACE - STANDING_EYE
        current.leg = SimpleNamespace(goal=(102, LEVEL, 100), home=(100, LEVEL, 100))
        current.air, current.proof, current.below, current.dropped = AirWatch(0.0), None, 18, True

        def read(at, above, air):
            current._immersion(SwimReading(at, (102.5, out + above, 100.5), 0.0, 20, air), at)
            return current.found
        self.assertEqual([read(at, 0.03, air) for at, air in ((1.0, 18), (1.4, 20), (1.6, 18))], [None] * 3)
        self.assertIsNone(current.proof)
        self.assertEqual([read(at, 0.3, air) for at, air in ((2.0, 18), (2.2, 20), (2.4, 20))], [None, None, PROVEN])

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
    """Respiration aquatique : l'air lu reste plein et ne prouve aucune poche, donc pas de départ. L'icône suffit :
    aucune durée n'est connue ici."""

    def begin(self, world):
        """L'effet apparaît."""
        self.appeared = self.clock()
        self.icons.add(WATER_BREATHING)
        world.shown_air = lambda air: 20

    def test_the_departure_is_refused_without_any_input(self):
        for icon in (WATER_BREATHING, CONDUIT_POWER):
            with self.subTest(icon):
                self.build(102, icons={icon})
                with self.assertRaises(SwimRefused) as caught:
                    self.explore(102)
                self.assertEqual((caught.exception.code, self.keys, self.current.emitted),
                                 ("breathing_active", [], False))

    def test_another_effect_changes_nothing(self):
        self.build(102, icons={NIGHT_VISION})
        self.explore(102)
        self.assertIs(self.surfaced("pocket", "proven", 102)["breathing"], False)

    def test_the_next_passage_is_refused_at_the_proven_pocket(self):
        self.build(102, 105)
        self.when(lambda world: bool(self.current.passed), self.begin)
        self.explore(105)
        report = self.surfaced("stopped", "breathing_active", 102)
        self.assertEqual((report["pockets"], report["air"], report["turned_back"]),
                         ([[102, LEVEL, 100]], [102, LEVEL, 100], None))
        self.assertEqual([at for at in self.pressed("sneak") if at >= self.appeared], [])  # aucune descente
        self.assertIn("poche", report["detail"])

    def test_an_effect_that_appears_on_the_way_turns_the_player_back(self):
        for x in (101.3, 102.5):
            with self.subTest(x=x):
                self.build(103)
                self.past(x, self.begin)
                self.explore(103)
                self.assertIs(self.comes_back("breathing_active")["breathing"], True)

    def lose_icons(self, world):
        """Les icônes deviennent illisibles."""
        self.appeared, self.unread = self.clock(), Uncertain("bande illisible")

    def test_unread_icons_or_no_reader_of_icons_forbid_the_departure(self):
        def unread():
            self.unread = Uncertain("bande illisible")

        def no_reader():
            self.current.icons.look = None
        for change in (unread, no_reader):
            with self.subTest(change.__name__):
                self.build(102)
                change()
                with self.assertRaises(SwimRefused) as caught:
                    self.explore(102)
                self.assertEqual((caught.exception.code, self.keys, self.current.emitted),
                                 ("breathing_unknown", [], False))

    def test_icons_unread_at_a_proven_pocket_forbid_the_next_passage(self):
        self.build(102, 105)
        self.when(lambda world: bool(self.current.passed), self.lose_icons)
        self.explore(105)
        report = self.surfaced("stopped", "breathing_unknown", 102)
        self.assertEqual((report["pockets"], report["air"], report["breathing"]),
                         ([[102, LEVEL, 100]], [102, LEVEL, 100], None))
        self.assertEqual([at for at in self.pressed("sneak") if at >= self.appeared], [])
        self.assertIn("non lisibles", report["detail"])

    def test_icons_unread_on_the_way_turn_the_player_back(self):
        for x in (101.3, 102.5):
            with self.subTest(x=x):
                self.build(103)
                self.past(x, self.lose_icons)
                self.explore(103)
                self.comes_back("breathing_unknown")

    def test_a_rise_already_read_keeps_the_player_in_the_pocket(self):
        for change, reason in ((self.lose_icons, "breathing_unknown"), (self.begin, "breathing_active")):
            with self.subTest(reason):
                self.build(102)
                self.when(lambda world: self.current.breathed, change)
                self.explore(102)
                report = self.surfaced("stopped", reason, 102)
                self.assertEqual((report["pockets"], report["turned_back"]), ([], None))

    def test_air_that_stays_full_proves_no_pocket_when_the_icon_is_not_recognised(self):
        """``breathing`` à faux alors que l'effet agit : icône qui clignote."""
        for flooded in ((102,), ()):
            with self.subTest(flooded=flooded):
                self.build(102, false=flooded)
                self.world.shown_air = lambda air: 20
                self.explore(102)
                self.assertIs(self.comes_back("air_unknown")["breathing"], False)

    def test_the_shortest_passage_with_full_air_proves_no_pocket(self):
        """Poche contre le départ, effet non reconnu. ``doubt`` : délai du doute sur l'air plein ; très long, il ne
        protège plus, et seule la règle « baisse puis hausse » interdit la preuve. Le plan refuse désormais un trajet
        si court (``min_hop``) : la garde est levée ici pour juger la preuve seule."""
        def plan(terrain, fluids, home, to, seconds, limits, *args, **options):
            return plan_cave(terrain, fluids, home, to, seconds, replace(limits, min_hop=1), *args, **options)
        for flooded in ((101,), ()):
            for doubt in (2.0, 60.0):
                with self.subTest(flooded=flooded, doubt=doubt), unittest.mock.patch(
                        "runtime.screen_cave.AirWatch", lambda at, doubt=doubt: AirWatch(at, doubt_seconds=doubt)), \
                        unittest.mock.patch("runtime.screen_cave.plan_cave", plan):
                    self.build(101, false=flooded)
                    self.world.shown_air = lambda air: 20
                    self.explore(101)
                    report = self.comes_back("air_unknown" if doubt == 2.0 else "pocket_unproven")
                    self.assertEqual((report["breathing"], report["air"]), (False, [100, LEVEL, 100]))

    def test_a_surface_not_proven_yet_is_not_reported_as_air(self):
        self.build(102)
        self.world.shown_air = lambda air: 18
        self.explore(102)
        self.assertIsNone(self.surfaced("stopped", "air_not_full", 100)["air"])

    def test_a_rise_without_a_drop_read_under_water_proves_no_pocket(self):
        """Air lu plein sous l'eau, puis 19 et 20 à la hauteur où la tête serait sortie. ``at_home`` : 19 lu aussi à la
        surface de départ, qui n'est pas une baisse sous l'eau."""
        for at_home in (False, True):
            with self.subTest(at_home=at_home):
                self.build(102, false=(102,))
                out = []

                def shown(air, at_home=at_home, out=out):
                    x, y, _ = self.world.position
                    if x > 102 and y > 63.3:
                        out.append(self.clock())
                    low = out and self.clock() < out[0] + 0.2 or at_home and x < 101 and "sneak" in self.world.keys \
                        and not self.world.head_under
                    return 19 if low else 20
                self.world.shown_air = shown
                self.explore(102)
                self.comes_back("air_unknown")
                self.assertTrue(out)

    def test_a_stop_or_a_lost_focus_seen_by_the_icons_sends_nothing_more(self):
        for error, code in ((Stopped("arrêt"), "stopped"), (FocusLost("focus"), "focus_lost")):
            with self.subTest(code):
                self.build(103)
                self.past(101.6, lambda world, error=error: setattr(self, "unread", error))
                with self.assertRaises(InputAborted):
                    self.explore(103)
                self.assertIsNone(self.ends("interrupted", code)["head_out"])
                self.assertEqual([entry for entry in self.keys if entry[0] > self.changed and entry[2]], [])

    def test_the_time_admitted_is_the_ordinary_one(self):
        with self.assertRaises(SwimRefused) as caught:
            self.build(105).explore((105, LEVEL, 100))
        self.assertEqual((caught.exception.code, self.keys), ("dive_too_long", []))


class FrameTracker:
    """Doublure de ``ScreenTracker`` : sans bande connue, un étalonnage lit une trame entière ; une lecture inutilisable
    fait oublier la bande. ``scans`` : colonne et tête sous l'eau à chaque étalonnage."""

    def __init__(self, world):
        self.world, self.layout, self.scans = world, None, []

    def read(self):
        if self.layout is None:
            self.scans.append((self.world.column(), self.world.head_under))
            self.layout = "bande"
        reading = self.world.read()
        if not reading.usable:
            self.layout = None
        return reading


class ShortReadingTests(unittest.TestCase):
    def test_a_pinned_band_is_read_again_without_any_whole_frame(self):
        def grab():
            raise Uncertain("trame entière demandée")
        band = SimpleNamespace(frame=fx.FakeFrame(8, 10, bytes(240)), captured_at=1.0, seq=1)  # inutilisable
        tracker = ScreenTracker(SimpleNamespace(
            profile=SimpleNamespace(gui_scale=SimpleNamespace(ok=True)),
            config=SimpleNamespace(font=None, f3_style=None, f3_format=None, f3_checks=None),
            source=SimpleNamespace(grab=grab, grab_band=lambda top, height: band)))
        short = BandTracker(tracker)
        self.assertFalse(short.pin())
        tracker.layout = SimpleNamespace(band=(0, 10), size=(100, 50))
        self.assertTrue(short.pin())
        for _ in range(3):
            self.assertFalse(short.read().usable)
        short.release()
        with self.assertRaises(Uncertain):
            short.read()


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
    def test_no_whole_frame_is_read_while_immersed(self):
        """Ni lecture complète, ni étalonnage du suiveur, de la surface de départ au retour : après une lecture perdue,
        après un effet apparu en route, et pour un passage réussi."""
        def blind(world):
            until = self.clock() + 0.3
            world.blind = lambda now: now < until

        def breathe(world):
            self.icons.add(WATER_BREATHING)
        for reason, effect in (("unreadable", blind), ("breathing_active", breathe), ("proven", None)):
            with self.subTest(reason):
                self.start()
                tracker, whole = FrameTracker(self.world), []
                reader = SimpleNamespace(tracker=tracker)
                reader.read = lambda reader=reader: reader.tracker.read()
                self.control.swim_reader = reader
                observe = self.control.observer.observe

                def observed(observe=observe, whole=whole):
                    whole.append((self.clock(), self.world.head_under))
                    return observe()
                self.control.observer.observe = observed
                if effect is not None:
                    self.past(101.3, effect)
                with unittest.mock.patch("runtime.screen_cave.look_icons", lambda control: self.look()):
                    result = self.propose()
                self.assertEqual(result["swim"]["reason"], reason, result)
                self.assertEqual(tracker.scans, [((100, 100), False)])  # une fois, avant le départ
                left, back = self.pressed("sneak")[0], max(at for at, _, down in self.keys if not down)
                self.assertTrue(whole)
                self.assertEqual([entry for entry in whole if left <= entry[0] < back or entry[1]], [])
                self.assertIsInstance(reader.tracker, BandTracker)

    def test_a_refusal_under_the_effect_is_explained_and_presses_nothing(self):
        self.start()
        self.icons.add(WATER_BREATHING)
        with unittest.mock.patch("runtime.screen_cave.look_icons", lambda control: self.look()):
            result = self.propose()
        self.assertEqual((result["status"], result["detail_code"], self.keys),
                         ("refused", "breathing_active", []), result)
        self.assertIn("ne peut pas être prouvée", result["reason"])
        self.assertIn("ne peut pas être prouvée", result["swim"]["detail"])
        self.assertIsNone(self.engine.pending)

    def test_a_session_without_effect_icons_refuses_every_departure(self):
        for partial in (False, True):  # aucune icône (``look_icons`` réel), ou celle de la respiration absente du pack
            with self.subTest(partial=partial):
                self.start(icons=partial)
                if partial:
                    self.control.effect_icons = SimpleNamespace(icons={CONDUIT_POWER: None})
                result = self.propose()
                self.assertEqual((result["status"], result["detail_code"], self.keys),
                                 ("refused", "breathing_unknown", []), result)
                self.assertIn("non lisibles", result["swim"]["detail"])
                self.assertIsNone(self.engine.pending)

    def start(self, icons=True):
        """``icons`` : la session sait lire les icônes d'effet ; sans elles, tout départ est refusé."""
        self.build(102)
        if icons:
            look = unittest.mock.patch("runtime.screen_cave.look_icons", lambda control: self.look())
            look.start()
            self.addCleanup(look.stop)
        self.control = control = ScreenControl(WaterObserver(self.world, self.profile, self.clock), self.inputs)
        control.internal, control.swim_reader = frozenset(CAVE_CAPABILITIES), self.world
        control.terrain, control.fluids = self.terrain, self.fluids
        if icons:
            control.effect_icons = SimpleNamespace(icons=dict.fromkeys((WATER_BREATHING, CONDUIT_POWER)))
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
