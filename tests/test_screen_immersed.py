"""``fight_entity`` tête sous l'eau (tâche D8, docs/eau-et-bateaux.md) : du moteur aux touches, **en simulation**. Même
montage que D2 : ``ScreenInputs`` et ``Engine`` réels, bureau, eau et créatures simulés, horloge simulée."""

import math
import sys
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_immersed import EntityReader, ImmersedFighter

import screen_fixtures as fx
from minecraftia.combat import fight_limits
from minecraftia.effects import WATER_BREATHING
from minecraftia.immersed_combat import SURFACE, ImmersedWatch, Way, surface_way
from minecraftia.screen_f3 import DEFAULT_FORMAT, DEFAULT_GEOMETRY
from minecraftia.state import Uncertain
from minecraftia.swim import HEAD_OUT, SwimReading
from minecraftia.water_config import DEFAULT_WATER
from test_screen_f3 import FONT, STYLE, T, lines_frame
from test_screen_swim import ASHORE, LEVEL, POND
from test_screen_water_combat import DROWNED, GUARDIAN, UNDER, FightCase
from water_fight_sim import Creature
from water_sim import STONE

LIMIT = DEFAULT_WATER.max_dive_seconds


class Sight:
    """Bande de l'entité visée, simulée : 0,05 s par lecture. ``hook`` : effet pendant une lecture."""

    def __init__(self, world):
        self.world, self.hook, self.known = world, None, True

    def read(self):
        self.world.clock.advance(0.05)
        self.world.run()
        if self.hook is not None:
            self.hook()
        self.world.full_at = self.world.clock()
        target = self.world.seen()
        return self.known, None if target is None else target.entity, self.world.clock()


class Retreat:
    """Retraite de l'appelant : ouvre le plafond, puis remonte. ``lies`` : se dit réussie sans rien faire."""

    def __init__(self, case, seconds=2.0, lies=False):
        self.case, self.needed, self.lies, self.ran = case, seconds, lies, 0

    def seconds(self, position, now):
        return self.needed

    def run(self, swimmer):
        self.ran += 1
        if self.lies:
            return HEAD_OUT
        for x, z in POND:
            self.case.terrain.cleared((x, LEVEL + 1, z), 3.0)
        swimmer.level = LEVEL
        return swimmer.float_up()


class ImmersedCase(FightCase):
    def begin(self, position=UNDER, *, proof=True, **options):
        self.start(position, **options)
        self.sight = self.control.sight_reader = Sight(self.world)
        self.out_at = self.clock()
        self.retreat = None
        self.offer(self.out_at if proof else None)
        # Aucune lecture complète pendant le combat : elle ferait échouer l'essai.
        self.observer.observe_report = unittest.mock.Mock(side_effect=AssertionError("lecture complète"))

    def offer(self, out_at, retreat=None):
        self.retreat = retreat
        self.control.offer_immersed(out_at, retreat)

    def cover(self):
        """Plafond connu au-dessus de tout le bassin."""
        for x, z in POND:
            self.terrain.placed((x, LEVEL + 1, z), STONE, 2.0)

    def immersed(self, entity=DROWNED, **args):
        return self.fight(entity, immersed=True, **args)

    def stops(self, status, strikes=1, **args):
        found = self.ends(self.immersed(**args), status, strikes=strikes)
        self.assertTrue(found["head_out"], found)
        self.assertEqual((found["escape"]["status"], found["escape"]["reason"]), ("head_out", status))
        return found


class VictoryTests(ImmersedCase):
    def test_a_creature_is_beaten_with_the_head_under_then_the_player_surfaces(self):
        for entity in (GUARDIAN, DROWNED):
            with self.subTest(entity):
                self.begin(creatures=[Creature(entity)])
                found = self.ends(self.immersed(entity), "gone", strikes=2)
                self.assertTrue(all(strike.head_under for strike in self.world.strikes))
                self.assertGreater(min(self.pressed("jump")), self.world.strikes[-1].at)
                self.assertEqual((found["escape"]["goal"], found["head_out"]), ("surface", True))
                self.assertEqual(self.pressed("forward"), [])
                self.assertFalse(self.world.head_under)

    def test_the_offer_is_worth_one_fight_only(self):
        self.begin()
        self.assertEqual(self.immersed()["status"], "confirmed")
        self.assertIsNone(self.control.immersed_offer.out_at)

    def test_without_the_option_the_fight_of_d2_still_surfaces_first(self):
        self.start(UNDER)
        self.world.air_ticks = 100
        self.ends(self.fight(), "gone", strikes=2)
        self.assertFalse(any(strike.head_under for strike in self.world.strikes))


class RefusalTests(ImmersedCase):
    def test_without_the_permission_nothing_is_pressed(self):
        self.begin(fighting=None)
        self.refused(self.immersed())

    def test_a_player_ashore_is_refused(self):
        self.begin(ASHORE)
        self.refused(self.immersed())

    def test_no_proof_of_air_no_fight(self):
        for shift in (None, -LIMIT - 1, 5.0):  # aucune preuve, trop vieille, datée du futur
            with self.subTest(shift):
                self.begin()
                self.offer(None if shift is None else self.out_at + shift)
                self.refused(self.immersed(), "air_unknown")

    def test_a_covered_column_without_a_retreat(self):
        self.begin()
        self.cover()
        self.refused(self.immersed(), "no_retreat")

    def test_a_retreat_that_is_not_guaranteed_or_too_long(self):
        for seconds, code in ((None, "no_retreat"), (float("nan"), "no_retreat"), (LIMIT - 0.2, "dive_timeout")):
            with self.subTest(seconds):
                self.begin()
                self.cover()
                self.offer(self.out_at, Retreat(self, seconds))
                self.refused(self.immersed(), code)
                self.assertEqual(self.retreat.ran, 0)

    def test_air_and_health_low_or_unknown(self):
        cases = (("low_air", "air_ticks", 100), ("air_unknown", "shown_air", lambda air: None),
                 ("low_health", "health", 10), ("health_unknown", "health", None))
        for code, name, value in cases:
            with self.subTest(code):
                self.begin()
                setattr(self.world, name, value)
                self.refused(self.immersed(), code)


class StopTests(ImmersedCase):
    def test_every_reason_ends_the_fight_and_the_player_surfaces(self):
        def blind(world):
            until = self.clock() + 0.3
            world.blind = lambda now: now < until
        cases = (("low_air", lambda world: setattr(world, "air_ticks", 100)),
                 ("air_unknown", lambda world: setattr(world, "shown_air", lambda air: None)),
                 ("low_health", lambda world: setattr(world, "health", 10)),
                 ("health_unknown", lambda world: setattr(world, "health", None)),
                 ("out_of_zone", lambda world: setattr(self.control, "zone",
                                                       SimpleNamespace(contains=lambda *_: False))),
                 ("no_retreat", lambda world: self.cover()),
                 ("unreadable", blind))
        for status, change in cases:
            with self.subTest(status):
                self.begin()
                self.world.on_strike = change
                self.stops(status)

    def test_the_head_is_out_before_the_air_limit(self):
        self.begin(creatures=[Creature(DROWNED, hp=100)])
        out = []
        self.once(lambda: not self.world.head_under, lambda: out.append(self.clock()))
        result = self.immersed(max_hits=20, max_seconds=30)
        found = self.ends(result, "dive_timeout", strikes=len(self.world.strikes))
        self.assertGreater(found["hits"], 2)
        self.assertLessEqual(out[0] - self.out_at, LIMIT)

    def test_blows_and_time_are_bounded(self):
        self.begin(creatures=[Creature(DROWNED, hp=100)])
        self.stops("max_hits", 2, max_hits=2)
        self.begin(creatures=[Creature(DROWNED, hp=100)])
        began = self.clock()
        self.assertEqual(self.immersed(max_seconds=1)["fight"]["status"], "max_seconds")
        self.assertLess(self.clock() - began, 4.0)

    def test_a_reason_that_appears_while_the_target_is_read_forbids_the_blow(self):
        self.begin()
        self.sight.hook = lambda: setattr(self.world, "health", 10)
        self.stops("low_health", 0)

    def test_a_wound_from_a_target_that_is_not_shown(self):
        self.begin()
        self.world.on_strike = lambda world: setattr(self.creature, "reach", False)
        self.once(lambda: self.world.strikes and self.clock() > self.world.strikes[0].at + 1.3,
                  lambda: setattr(self.world, "health", 18))
        self.stops("hurt_unseen")

    def test_an_unread_target_is_never_struck_nor_said_gone(self):
        self.begin()
        self.sight.known = False
        self.stops("lost_target", 0)


class RetreatTests(ImmersedCase):
    def covered(self, **options):
        self.begin()
        self.cover()
        self.offer(self.out_at, Retreat(self, **options))

    def test_under_a_ceiling_the_retreat_of_the_caller_is_used(self):
        self.covered()
        found = self.ends(self.immersed(), "gone", strikes=2)
        self.assertEqual((found["escape"]["goal"], found["head_out"], self.retreat.ran), ("caller", True, 1))

    def test_a_retreat_lost_during_the_fight_ends_it(self):
        self.covered()
        self.world.on_strike = lambda world: setattr(self.retreat, "needed", None)
        self.stops("no_retreat")
        self.assertEqual(self.retreat.ran, 1)

    def test_a_retreat_that_claims_the_air_is_not_believed(self):
        self.covered(lies=True)
        result = self.immersed()
        self.assertEqual((result["status"], result["fight"]["status"], result["fight"]["head_out"]),
                         ("uncertain", "uncertain", False), result)


class BreathingTests(ImmersedCase):
    def breathing(self, seconds):
        self.begin(proof=False, creatures=[Creature(DROWNED, hp=100)])
        self.icons = {WATER_BREATHING}
        self.world.shown_air = lambda air: 20
        self.world.on_tick = lambda world: setattr(world, "air_ticks", 300)
        self.control.effects.note_panel({WATER_BREATHING: seconds}, self.clock(), "eau")

        def look(control):
            if self.icons is None:
                raise Uncertain("bande illisible")
            return frozenset(self.icons), self.clock()
        patch = unittest.mock.patch("runtime.screen_effects.look_icons", side_effect=look)
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_proven_effect_allows_more_than_the_air_limit(self):
        self.breathing(60)
        began = self.clock()
        self.stops("max_hits", 20, max_hits=20, max_seconds=30)
        self.assertGreater(self.clock() - began, LIMIT)

    def test_an_effect_lost_or_unread_ends_the_fight(self):
        for icons in (set(), None):
            with self.subTest(icons):
                self.breathing(60)
                self.world.on_strike = lambda world, icons=icons: setattr(self, "icons", icons)
                self.stops("breathing_lost")

    def test_the_last_ten_seconds_of_the_effect_are_not_used(self):
        self.breathing(14)
        end = self.clock() + 4
        result = self.immersed(max_hits=20, max_seconds=30)
        self.assertEqual(result["fight"]["status"], "dive_timeout", result)
        self.assertLessEqual(self.clock(), end + 0.1)


class InterruptionTests(ImmersedCase):
    def prepare(self, phase, effect):
        self.begin()
        world = self.world

        def cut():
            self.cut = len(self.keys)
            effect()
        if phase == "strike":
            world.on_strike = lambda _: cut()
        elif phase == "search":
            world.on_strike = lambda _: setattr(self.creature, "reach", False)
            self.once(lambda: world.strikes and self.clock() > world.strikes[0].at + 1.3, cut)
        else:
            world.on_strike = lambda _: setattr(world, "health", 10)
            self.once(lambda: "jump" in world.keys, cut)

    def after_cut(self):
        """Appuis émis après la coupure, par leur **rang** : l'horloge simulée n'avance pas entre une panne et l'appui
        du repli, et comparer les heures cacherait un appui du même instant."""
        self.assertEqual((self.desktop.down, self.world.keys), (set(), set()))
        return [key for _, key, down in self.keys[self.cut:] if down]

    def test_nothing_is_pressed_after_a_stop_or_a_lost_focus(self):
        for phase in ("strike", "search", "retreat"):
            for attribute, reason in (("stop_at", "stopped"), ("lost_focus_at", "focus_lost")):
                with self.subTest(phase=phase, reason=reason):
                    self.prepare(phase, lambda attribute=attribute: setattr(self.desktop, attribute, self.clock()))
                    result = self.immersed()
                    self.assertEqual((result["status"], result["fight"]["status"], result["fight"]["reason"]),
                                     ("uncertain", "uncertain", reason), result)
                    self.assertIs(result["fight"]["in_water"], True)
                    self.assertEqual(self.after_cut(), [])
                    count = len(self.keys)
                    self.desktop.stop_at = self.desktop.lost_focus_at = None
                    self.desktop.stop_file = False
                    self.assertEqual((self.engine.reconcile()["status"], len(self.keys)), ("confirmed", count))

    def test_a_stop_before_any_input_is_a_refusal(self):
        self.begin()
        self.once(lambda: self.clock() > self.out_at + 0.1, lambda: setattr(self.desktop, "stop_at", self.clock()))
        self.refused(self.immersed())

    def broken(self):
        self.cut = len(self.keys)
        raise RuntimeError("panne")

    def retreats(self, reason, strikes):
        """Interruption incertaine, tête ressortie par le seul saut."""
        result = self.immersed()
        self.assertEqual((result["status"], result["fight"]["reason"]), ("uncertain", reason), result)
        self.assertEqual(self.after_cut(), ["jump"])
        self.assertIs(result["fight"]["head_out"], True)
        self.assertFalse(self.world.head_under)
        self.assertEqual((len(self.world.strikes), result["fight"]["hits"]), (strikes, strikes))

    def test_an_unexpected_error_is_followed_by_the_retreat_only(self):
        self.begin()
        self.world.on_strike = lambda world: setattr(self.sight, "hook", self.broken)
        self.retreats("error", 1)

    def test_an_error_once_admitted_leads_to_the_retreat_even_before_any_input(self):
        self.begin()
        self.sight.hook = self.broken  # la cible ne se lit qu'une fois le combat admis
        self.retreats("error", 0)
        self.assertEqual(self.cut, 0)

    def test_an_error_before_the_admission_is_a_refusal_without_input(self):
        self.begin()
        self.once(lambda: self.clock() > self.out_at + 0.1, self.broken)
        self.refused(self.immersed(), "error")
        self.assertEqual(self.cut, 0)

    def test_a_stop_or_a_lost_focus_once_admitted_presses_nothing(self):
        for attribute, reason in (("stop_at", "stopped"), ("lost_focus_at", "focus_lost")):
            with self.subTest(reason):
                self.begin()
                self.sight.hook = lambda attribute=attribute: setattr(self.desktop, attribute, self.clock())
                result = self.immersed()
                self.assertEqual((result["status"], result["fight"]["reason"], result["fight"]["in_water"]),
                                 ("uncertain", reason, True), result)
                self.assertEqual((self.keys, self.desktop.down), ([], set()))
                self.desktop.stop_at = self.desktop.lost_focus_at = None
                self.desktop.stop_file = False
                self.assertEqual((self.engine.reconcile()["status"], self.keys), ("confirmed", []))

    def test_a_modifier_held_by_the_player_delays_the_retreat_without_cancelling_it(self):
        self.begin()
        self.world.on_strike = lambda world: setattr(world, "health", 10)
        self.desktop.held_modifiers = lambda: (
            ["shift"] if self.world.strikes and self.clock() < self.world.strikes[0].at + 0.5 else [])
        self.stops("low_health")
        self.assertGreaterEqual(self.pressed("jump")[0], self.world.strikes[0].at + 0.5)

    def test_a_blow_refused_by_a_modifier_leads_to_the_retreat(self):
        self.begin()
        until = []

        def held():
            until[:] = until or [self.clock() + 0.5]
            return ["shift"] if self.clock() < until[0] else []
        self.desktop.held_modifiers, self.cut = held, 0
        self.retreats("modifiers_held", 0)


class WayTests(ImmersedCase):
    def way(self, x=104.5, drift=(0.0, 0.0)):
        return surface_way(self.terrain, self.fluids, (x, 63.0, 100.5), drift)

    def test_the_whole_way_up_must_be_open_with_its_margin_and_its_drift(self):
        self.start(UNDER)
        for z in (99, 100, 101):
            self.terrain.placed((106, LEVEL + 1, z), STONE, 2.0)
        self.assertEqual(self.way().kind, SURFACE)
        self.assertIsNone(self.way(105.5))  # le corps passe, pas sa marge
        self.assertIsNone(self.way(drift=(0.8, 0.0)))  # le courant porterait sous le plafond
        self.assertIsNotNone(self.way(drift=(-0.8, 0.0)))

    def test_deduced_water_is_enough_below_the_seen_surface(self):
        self.start(UNDER)
        below = [cell for cell in self.fluids.cells if cell[1] < LEVEL]
        for cell in below:
            del self.fluids.cells[cell]
        self.assertIsNone(self.way())
        for cell in below:
            self.assertTrue(self.fluids._deduce(cell, 2.0))
        self.assertEqual(self.way().kind, SURFACE)
        del self.fluids.cells[(104, LEVEL, 100)]  # la surface doit être vue
        self.assertIsNone(self.way())

    def test_the_recoil_of_a_blow_is_not_a_current(self):
        """Lectures relevées en jeu : la santé baisse, le joueur bouge 0,08 s plus tard, pendant 0,5 s."""
        drifts = []
        judge = ImmersedWatch(zone_ok=lambda position: True, min_health=12, max_dive=8.0, out_at=0.0,
                              ways=lambda position, drift, now: drifts.append(drift) or Way(SURFACE, 2.0, LEVEL))
        for step in range(40):
            at = 1.0 + step * 0.05
            pushed = min(max(at - 1.38, 0.0), 0.5) * 3.0
            judge.step(SwimReading(at, (4.5 - pushed, 60.0, 1.5), 0.0, 20 if at < 1.3 else 19, 18), at)
        self.assertEqual({drift for drift in drifts if math.hypot(*drift) > 0.01}, set())

    def test_the_reserve_follows_the_slowest_step(self):
        def watch():
            return ImmersedWatch(zone_ok=lambda position: True, min_health=12, max_dive=8.0,
                                 ways=lambda *_: Way(SURFACE, 2.0, LEVEL), out_at=0.0)

        def step(judge, at):
            return judge.step(SwimReading(at, (4.5, 60.0, 1.5), 0.0, 20, 15), at)
        judge = watch()
        self.assertEqual([step(judge, at) for at in (4.9, 5.0)], ["fight", "fight"])
        judge = watch()
        self.assertEqual([step(judge, at) for at in (3.5, 5.0)], ["fight", "dive_timeout"])


ANCHOR, BLOCK = "minecraft:stone", ["Targeted Block: 12, 64, -4", "minecraft:sand"]


class EntityBandTests(unittest.TestCase):
    """Entité visée lue sur une bande de F3, trames fictives."""

    def reader(self, right):
        self.shown, self.whole = lines_frame([], right), 0

        def grab():
            self.whole += 1
            return SimpleNamespace(frame=self.shown.frame, captured_at=T)

        def grab_band(top, height):
            frame, row = self.shown.frame, self.shown.frame.width * 3
            return SimpleNamespace(captured_at=T, frame=fx.FakeFrame(
                frame.width, height, bytes(frame.rgb[top * row:(top + height) * row])))
        reader = EntityReader(SimpleNamespace(
            source=SimpleNamespace(grab=grab, grab_band=grab_band),
            profile=SimpleNamespace(gui_scale=SimpleNamespace(ok=True, value=2)),
            config=SimpleNamespace(font=FONT, f3_style=STYLE, f3_geometry=DEFAULT_GEOMETRY, f3_format=DEFAULT_FORMAT)))
        reader.prepare()
        return reader

    def test_the_entity_is_found_wherever_its_lines_move(self):
        reader = self.reader([ANCHOR, None, "Targeted Entity", DROWNED])
        self.assertEqual(reader.read()[:2], (True, DROWNED))
        self.shown = lines_frame([], [ANCHOR, None, *BLOCK, None, "Targeted Entity", GUARDIAN])
        self.assertEqual(reader.read()[:2], (True, GUARDIAN))
        self.assertEqual(self.whole, 1)  # une seule trame entière, au repérage

    def test_no_entity_is_said_only_when_it_is_proven(self):
        reader = self.reader([ANCHOR, None, *BLOCK])
        self.assertEqual(reader.read()[:2], (True, None))
        toast = lines_frame([], [ANCHOR, None, *BLOCK])
        canvas = fx.Canvas(1280, 720)
        canvas.pixels[:] = toast.frame.rgb
        canvas.rect(1280 - 320, 128, 320, 64, (0, 0, 0))
        cases = {"ancre déplacée": lines_frame([], [None, ANCHOR, None, *BLOCK]),
                 "ligne illisible": lines_frame([], [ANCHOR, None, *BLOCK, ("!", 12)]),
                 "sans identifiant": lines_frame([], [ANCHOR, None, *BLOCK, None, "Targeted Entity"]),
                 "bulle": SimpleNamespace(frame=canvas.freeze()),
                 "colonne pleine": lines_frame([], [ANCHOR, None, *[BLOCK[1]] * 37])}
        for name, frame in cases.items():
            with self.subTest(name):
                self.shown = frame
                self.assertEqual(reader.read()[:2], (False, None))

    def test_without_a_target_line_the_band_is_not_found(self):
        with self.assertRaises(Uncertain):
            self.reader([ANCHOR])

    def test_a_lost_reading_never_asks_for_a_whole_frame(self):
        tracker = SimpleNamespace(layout="bande", seen=[])

        def read():
            tracker.seen.append(tracker.layout)
            tracker.layout = None  # comme ``ScreenTracker`` après une lecture inutilisable
        tracker.read = read
        fighter = ImmersedFighter(
            SimpleNamespace(clock=lambda: T), SimpleNamespace(tracker=tracker), None, None, None,
            zone_ok=None, gain=None, look_limits=None, port=None, entity=DROWNED, bounds=fight_limits())
        self.assertTrue(fighter.band.pin())
        fighter.reader.tracker.read()
        fighter.reader.tracker.read()
        self.assertEqual(tracker.seen, ["bande", "bande"])


if __name__ == "__main__":
    unittest.main()
