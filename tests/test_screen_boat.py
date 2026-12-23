"""Bateau au backend écran (``runtime.screen_boat``) et au moteur : BAT-02, BAT-03, BAT-05. **En simulation** :
``ScreenInputs`` réel, bureau simulé, bateau de ``boat_sim``, horloge simulée ; aucune fenêtre, aucune entrée réelle."""

import sys
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_boat import BOAT_CAPABILITIES, ScreenBoater
from runtime.screen_control import INTERNAL_QUALIFIED, InputAborted, ScreenControl

import screen_fixtures as fx
from boat_sim import FLOAT, BoatWorld, SimBoat
from minecraftia.boat import DEFAULT_BOAT_LIMITS, SessionBoat
from minecraftia.engine import RULES, Engine
from minecraftia.screen_input import DEFAULT_LIMITS, InputRefused, resolve_binding
from minecraftia.state import FocusLost, Uncertain
from test_screen_swim import ASHORE, CONFIG, LAVA, LEVEL, POND, SwimCase, WaterObserver
from test_water_map import field
from water_sim import DIMENSION, STONE, WATER_ID

OAK, ENTITY = "minecraft:oak_boat", "minecraft:boat"
AT = (102, LEVEL, 100)  # case la plus proche de la berge dont les huit voisines sont de l'eau
DOCKED = 101.7  # bateau contre la berge : une descente mène sur la case (100, 65, 100)
HELD = "toggleCrouch:false\n"  # « S'accroupir » se maintient


def boat_at(x, z=100.5, entity=ENTITY, **options):
    return SimBoat(x, LEVEL + FLOAT, z, entity, **options)


class BoatCase(SwimCase):
    def build(self, position=ASHORE, *, boats=(), aboard=False, session=None, crouch=HELD,
              zone_ok=lambda position: True, **options):
        """``aboard`` : le joueur est assis dans le premier bateau ; ``session`` : bateau que la session retient."""
        self.clock = fx.FakeClock()
        text = (ROOT / "tests" / "data" / "options_default_qwerty.txt").read_text(encoding="utf-8")
        self.profile = fx.options_profile(None, text=text + crouch)
        codes = {resolve_binding(self.profile, f"key.{name}"): name for name in ("jump", "forward", "sneak", "use")}
        if aboard:
            position = boats[0].position[0], boats[0].seat, boats[0].position[2]
        self.world = BoatWorld(self.clock, POND, position, codes=codes, boats=boats, **options)
        self.world.riding = boats[0] if aboard else None
        self.terrain, self.fluids = self.world.maps()
        self.desktop, self.keys = fx.FakeDesktop(self.clock), []
        self.zone_ok, self.session = zone_ok, session

        def on_input(event):
            if event[0] in ("key", "button"):
                self.keys.append((self.clock(), codes[event[1]], event[2]))
            self.world.on_input(event)
        self.desktop.on_input = on_input
        self.inputs = fx.screen_inputs(self.desktop, fx.FakeFrameSource(self.clock), clock=self.clock)
        return self.boater()

    def record(self, x=102.5, *, item=OAK, dimension=DIMENSION, aboard=False):
        return SessionBoat(item, ENTITY, AT, (x, 100.5), dimension, aboard)

    def moored(self, x=102.5, *, near=102.5, **options):
        """Joueur à terre, bateau de la session retenu à ``near``, en réalité à ``x``."""
        return self.build(**{"boats": [boat_at(x)], "session": self.record(near), **options})

    def docked(self, x=DOCKED, **options):
        """Joueur assis dans le bateau de la session."""
        return self.build(**{"boats": [boat_at(x)], "aboard": True, "session": self.record(x, aboard=True), **options})

    def turn(self, yaw, pitch):
        self.clock.advance(0.1)
        self.world.run()
        self.world.yaw, self.world.pitch = yaw, pitch

    def boater(self):
        self.current = ScreenBoater(
            self.inputs, self.world, self.world.scan, self.turn, self.profile, self.terrain, self.fluids,
            zone_ok=lambda position: self.zone_ok(position), gain=lambda: self.world.gain, look_limits=DEFAULT_LIMITS,
            boat=self.session, dimension=DIMENSION)
        return self.current

    def place(self, at=AT):
        return self.current.perform(lambda boater: boater.place(at))

    def board(self):
        return self.current.perform(ScreenBoater.board)

    def leave(self):
        return self.current.perform(ScreenBoater.leave)

    def ended(self, status, reason, *, in_boat):
        report = self.current.report()
        self.assertEqual((report["status"], report["reason"], report["in_boat"]), (status, reason, in_boat), report)
        self.released()
        return report

    def refused(self, code, request):
        """Refus avant tout effet : ni « utiliser » ni « s'accroupir » n'est pressé."""
        with self.assertRaises(InputRefused) as caught:
            request()
        self.assertEqual((caught.exception.code, self.keys), (code, []))
        self.assertFalse(getattr(caught.exception, "emitted", False))
        self.assertEqual((self.current.status, self.current.pressed), ("refused", False))


class PlaceTests(BoatCase):
    def test_one_press_puts_the_boat_and_the_session_remembers_it(self):
        self.build()
        self.place()
        report = self.ended("placed", "placed", in_boat=False)
        self.assertEqual((report["count"], self.world.uses, len(self.pressed("use"))), ([1, 0], 1, 1))
        self.assertEqual(self.current.boat, SessionBoat(OAK, ENTITY, AT, (102.5, 100.5), DIMENSION))

    def test_rafts_chests_and_other_namespaces(self):
        for item, entity in (("minecraft:bamboo_raft", "minecraft:bamboo_raft"), ("minecraft:bamboo_raft", ENTITY),
                             ("minecraft:oak_chest_boat", "minecraft:chest_boat"),
                             ("biomes:palm_boat", "biomes:palm_boat")):
            with self.subTest(item=item, entity=entity):
                self.build(held=(item, 2), entity=entity)
                self.place()
                self.assertEqual(self.ended("placed", "placed", in_boat=False)["count"], [2, 1])

    def test_refusals_press_nothing(self):
        def later(change):
            """``change`` pendant le regard, donc entre les deux lectures complètes."""
            return lambda: self.when(lambda world: world.pitch > 0, change)
        cases = (
            ("unseen_water", lambda: self.fluids.cells.pop(AT)),
            ("not_surface", lambda: self.terrain.placed((102, LEVEL + 1, 100), STONE, 2.0)),
            ("hazard_near", lambda: self.fluids.observe((103, LEVEL, 100), LAVA, 2.0)),
            ("no_room", lambda: self.fluids.cells.pop((103, LEVEL, 101))),
            ("out_of_zone", lambda: setattr(self, "zone_ok", lambda position: position[0] < 102)),
            ("held_unknown", lambda: setattr(self.world, "held", (OAK, None))),
            ("boat_not_held", lambda: setattr(self.world, "held", ("minecraft:stick", 1))),
            ("entity_in_the_way", lambda: self.world.boats.append(boat_at(102.5, entity="minecraft:pig"))),
            ("entity_unreadable", lambda: setattr(self.world, "entity_read", False)),
            ("interactive_target", lambda: setattr(self.world, "interactive", True)),
            ("water_unconfirmed", lambda: setattr(self.world, "fluid_read", False)),
            ("unreadable", lambda: setattr(self.world, "blind", lambda now: True)),
            ("held_changed", later(lambda world: setattr(world, "held", (OAK, 2)))),
            ("moved", later(lambda world: world.position.__setitem__(2, 100.7))))
        for code, change in cases:
            with self.subTest(code):
                self.build()
                change()
                self.refused(code, self.place)
        self.build()
        self.refused("no_room", lambda: self.place((101, LEVEL, 100)))  # contre la berge
        self.build()
        self.refused("out_of_reach", lambda: self.place((105, LEVEL, 100)))
        self.docked()
        self.refused("already_aboard", lambda: self.place((104, LEVEL, 100)))

    def test_a_press_without_any_effect_is_a_known_failure_never_repeated(self):
        self.build(place="nothing")
        self.place()
        self.ended("stopped", "place_absent", in_boat=False)
        self.assertEqual((self.world.uses, self.current.boat), (1, None))

    def test_a_single_proof_is_uncertain_and_nothing_is_remembered(self):
        for options in ({"place": "entity_only"}, {"place": "count_only"}, {"entity": "minecraft:chest_boat"}):
            with self.subTest(options):
                self.build(**options)
                self.place()
                self.ended("uncertain", "place_unproven", in_boat=False)
                self.assertEqual((self.world.uses, self.current.boat), (1, None))

    def test_readings_lost_after_the_press_are_uncertain(self):
        self.build()
        self.when(lambda world: "use" in world.keys, lambda world: setattr(world, "blind", lambda now: True))
        self.place()
        self.ended("uncertain", "place_unproven", in_boat=False)
        self.assertEqual((self.world.uses, self.current.boat), (1, None))


class BoardTests(BoatCase):
    def test_one_press_seats_the_player(self):
        for item, raft in ((OAK, False), ("minecraft:bamboo_raft", True)):
            with self.subTest(item):
                self.build(boats=[boat_at(102.5, raft=raft)], session=self.record(item=item))
                self.board()
                self.ended("boarded", "boarded", in_boat=True)
                self.assertIsNotNone(self.world.riding)
                self.assertEqual((self.world.uses, len(self.pressed("use"))), (1, 1))
                self.assertTrue(self.current.boat.aboard)

    def test_a_player_who_stays_on_the_bank_has_not_boarded(self):
        self.moored(boards=False)
        self.board()
        self.ended("stopped", "not_boarded", in_boat=False)
        self.assertEqual((self.world.uses, self.current.boat.aboard), (1, False))

    def test_a_player_pushed_elsewhere_is_uncertain(self):
        self.moored(boards=False)
        self.when(lambda world: "use" in world.keys, lambda world: world.position.__setitem__(2, 101.4))
        self.board()
        self.ended("uncertain", "board_unproven", in_boat=None)
        self.assertEqual((self.world.uses, self.current.boat.aboard), (1, False))

    def test_a_boat_that_drifted_nearby_is_found_again(self):
        self.moored(103.8)
        self.board()
        self.ended("boarded", "boarded", in_boat=True)
        self.assertAlmostEqual(self.current.boat.near[0], 103.8, delta=0.05)

    def test_refusals_press_nothing(self):
        away = {"boats": [boat_at(106.5)]}
        cases = (("no_session_boat", {"session": None}), ("boat_not_found", away),
                 ("other_entity", {"boats": [boat_at(102.5, entity="minecraft:chest_boat")]}),
                 ("already_aboard", {"session": self.record(aboard=True)}),
                 ("other_dimension", {"session": self.record(dimension="minecraft:the_nether")}),
                 ("out_of_reach", {"session": self.record(108.5)}),
                 ("out_of_zone", {"zone_ok": lambda position: position[0] < 102}))
        for code, options in cases:
            with self.subTest(code):
                self.moored(**options)
                self.refused(code, self.board)
        for code, name, value in (("entity_unreadable", "entity_read", False),
                                  ("unreadable", "blind", lambda now: True)):
            with self.subTest(code):
                self.moored()
                setattr(self.world, name, value)
                self.refused(code, self.board)

    def test_a_player_who_moves_before_the_press_is_refused(self):
        self.moored()
        self.when(lambda world: world.pitch > 0, lambda world: world.position.__setitem__(2, 100.7))
        self.refused("moved", self.board)


class LeaveTests(BoatCase):
    def test_leaving_stands_the_player_on_the_bank(self):
        self.docked()
        self.leave()
        report = self.ended("landed", "landed", in_boat=False)
        self.assertEqual((report["bank"], report["in_water"], report["leave_water"]), ([100, 65, 100], False, None))
        self.assertEqual((self.world.column(), self.world.position[1]), ((100, 100), 65.0))
        self.assertEqual((len(self.pressed("sneak")), self.pressed("jump")), (1, []))
        self.assertFalse(self.current.boat.aboard)

    def test_a_player_in_the_water_then_leaves_it(self):
        self.docked(dismount="water")
        self.leave()
        report = self.ended("landed", "landed", in_boat=False)
        self.assertEqual((report["leave_water"]["status"], report["in_water"]), ("landed", False))
        self.assertAlmostEqual(self.world.position[1], 65.0)
        self.assertTrue(self.pressed("jump"))

    def test_a_player_still_seated_has_not_left(self):
        self.docked(dismount="none")
        self.leave()
        self.ended("stopped", "still_seated", in_boat=True)
        self.assertTrue(self.current.boat.aboard)
        (_, _, _), (up, _, _) = self.keys
        self.assertLess(up - self.pressed("sneak")[0], DEFAULT_BOAT_LIMITS.leave_hold + 0.2)

    def test_a_player_standing_on_the_boat_is_neither_ashore_nor_in_the_water(self):
        self.docked(hidden={(100, LEVEL + 1, 100)})
        self.leave()
        report = self.ended("stopped", "on_boat", in_boat=False)
        self.assertEqual((report["in_water"], report["bank"]), (False, None))

    def test_refusals_never_press_sneak(self):
        cases = (("bank_too_far", {"x": 102.5}), ("sneak_toggled", {"crouch": "toggleCrouch:true\n"}),
                 ("sneak_mode_unknown", {"crouch": ""}), ("not_aboard", {"session": None}),
                 ("not_aboard", {"session": self.record(DOCKED)}),
                 ("seat_unproven", {"aboard": False}),
                 ("out_of_zone", {"zone_ok": lambda position: position[0] > 101}),
                 ("look_unaligned", {"boats": [boat_at(DOCKED, yaw=-90.0)]}))  # berge derrière : regard borné
        for code, options in cases:
            with self.subTest(code):
                self.docked(**options)
                self.refused(code, self.leave)
        self.docked()
        self.only_banks()
        self.refused("no_known_bank", self.leave)
        self.docked()
        self.world.blind = lambda now: True
        self.refused("unreadable", self.leave)

    def test_a_boat_that_drifts_away_while_turning_is_refused(self):
        self.docked()
        self.when(lambda world: world.yaw > 30, lambda world: world.riding.position.__setitem__(0, 102.6))
        self.refused("drift", self.leave)


class InterruptionTests(BoatCase):
    """Arrêt d'urgence, focus perdu, exception : tout est relâché et plus aucune touche n'est pressée."""

    REQUESTS = {"place": (lambda case: case.build(), lambda case: case.place()),
                "board": (lambda case: case.moored(), lambda case: case.board()),
                "leave": (lambda case: case.docked(), lambda case: case.leave())}

    def interrupt(self, name, effect, code):
        prepare, request = self.REQUESTS[name]
        prepare(self)
        cut = []

        def change(world):
            cut.append(self.clock())
            effect()
        self.when(lambda world: world.keys & {"use", "sneak"}, change)
        with self.assertRaises((InputAborted, FocusLost, RuntimeError)):
            request(self)
        report = self.ended("interrupted", code, in_boat=False if name == "place" else None)
        self.assertTrue(report["pressed"])
        self.assertEqual([entry for entry in self.keys if entry[0] > cut[0] and entry[2]], [])
        self.assertEqual(len([entry for entry in self.keys if entry[2]]), 1)
        self.assertLess(self.clock() - cut[0], 0.5)

    def test_an_emergency_stop(self):
        for name in self.REQUESTS:
            with self.subTest(name):
                self.interrupt(name, lambda: setattr(self.desktop, "stop_file", True), "stopped")

    def test_a_lost_focus(self):
        for name in self.REQUESTS:
            with self.subTest(name):
                self.interrupt(name, lambda: setattr(self.desktop, "lost_focus_at", self.clock()), "focus_lost")

    def test_a_focus_lost_seen_by_the_reader_or_an_unexpected_error(self):
        for error, code in ((FocusLost("focus"), "focus_lost"), (RuntimeError("panne"), "error")):
            for name in self.REQUESTS:
                with self.subTest(name=name, code=code):
                    def broken(now, error=error):
                        raise error
                    self.interrupt(name, lambda broken=broken: setattr(self.world, "blind", broken), code)

    def test_a_focus_lost_before_the_press_is_a_refusal(self):
        self.build()

        def broken(now):
            raise FocusLost("focus")
        self.world.blind = broken
        self.refused("focus_lost", self.place)


# ---------------------------------------------------------------------------------------------------
# Moteur
# ---------------------------------------------------------------------------------------------------

def known(value):
    return SimpleNamespace(ok=True, value=value)


class BoatObserver(WaterObserver):
    """``WaterObserver`` dont les lectures complètes portent l'entité et le fluide visés, et l'objet tenu."""

    def observe(self, *, not_before=0.0):
        state, sight = super().observe(), self.world.sight()
        self.last_read.f3 = SimpleNamespace(
            position=known(sight.position), target_type=known(STONE),
            target_entity=SimpleNamespace(ok=sight.entity_known, value=sight.entity),
            target_fluid=field(None if sight.water is None else (sight.water, WATER_ID)))
        self.last_read.hotbar = SimpleNamespace(selected=known(0), slots=(
            SimpleNamespace(item=known(sight.held.item), count=known(sight.held.count)),))
        return state

    def observe_report(self, park=None, *, not_before=0.0):
        self.observe()
        return self.last_read


class EngineTests(BoatCase):
    def start(self, prepare=lambda case: case.build(), **changes):
        prepare(self)
        for name, value in changes.items():
            setattr(self.world, name, value)
        self.control = control = ScreenControl(BoatObserver(self.world, self.profile, self.clock), self.inputs)
        control.internal, control.swim_reader = frozenset(BOAT_CAPABILITIES), self.world
        control.terrain, control.fluids, control.boat = self.terrain, self.fluids, self.session
        control.calibration = lambda: SimpleNamespace(yaw=SimpleNamespace(degrees_per_count=self.world.gain))

        def look_by(*, to, **_):
            self.turn(*to)
            return SimpleNamespace(status="aligned", reason="", impulses=1)
        control.look_by = look_by
        patch = unittest.mock.patch("minecraftia.engine.time",
                                    SimpleNamespace(monotonic=self.clock, sleep=self.clock.advance))
        patch.start()
        self.addCleanup(patch.stop)
        self.engine = Engine(CONFIG, control)
        self.engine.started = True  # l'origine de départ est vérifiée ailleurs
        self.settle()

    def settle(self, seconds=0.2):
        self.clock.advance(seconds)
        self.world.run()

    def propose(self, name, internal=True, **args):
        return self.engine.propose(name, args, self.engine.observe(), internal=internal)

    def presses(self):
        return len([entry for entry in self.keys if entry[2]])

    def test_place_board_and_leave_are_confirmed_by_the_engine(self):
        self.start()
        for name, args, status, in_boat in (("place_boat", {"at": list(AT)}, "placed", False),
                                            ("board_boat", {}, "boarded", True),
                                            ("leave_boat", {"seconds": 30}, "landed", False)):
            with self.subTest(name):
                if name == "leave_boat":  # la navigation jusqu'à la berge relève d'A6
                    # Bateau de flanc, regard au large : le demi-tour ne passe que par un côté.
                    self.world.riding.position[0], self.world.riding.yaw = DOCKED, 0.0
                    self.settle()
                result = self.propose(name, **args)
                self.assertEqual(result["status"], "confirmed", result)
                self.assertEqual((result["boat"]["status"], result["boat"]["in_boat"]), (status, in_boat))
                self.assertEqual(self.control.boat.aboard, in_boat)
                self.assertIsNone(self.engine.pending)
                self.released()
        self.assertEqual(self.presses(), 3)

    def test_internal_only(self):
        self.start()
        self.engine.observe()
        self.assertFalse(set(BOAT_CAPABILITIES) & set(RULES))
        self.assertLessEqual(set(BOAT_CAPABILITIES), set(INTERNAL_QUALIFIED))
        self.assertEqual({entry["name"] for entry in self.engine.internal_capabilities()}, set(BOAT_CAPABILITIES))
        self.assertEqual(self.propose("place_boat", internal=False, at=list(AT))["status"], "refused")
        self.assertEqual(self.keys, [])

    def test_a_refusal_carries_its_reason(self):
        self.start()
        result = self.propose("board_boat")
        self.assertEqual((result["status"], result["detail_code"]), ("refused", "no_session_boat"), result)
        self.assertEqual(self.propose("place_boat", at=[140, LEVEL, 100])["status"], "refused")  # hors de la zone
        self.assertEqual((self.keys, self.engine.pending), ([], None))

    def test_known_failures_leave_nothing_pending(self):
        for prepare, name, args, changes, reason in (
                (lambda case: case.build(), "place_boat", {"at": list(AT)}, {"place": "nothing"}, "place_absent"),
                (lambda case: case.moored(), "board_boat", {}, {"boards": False}, "not_boarded"),
                (lambda case: case.docked(), "leave_boat", {}, {"dismount": "none"}, "still_seated")):
            with self.subTest(name):
                self.start(prepare, **changes)
                result = self.propose(name, **args)
                self.assertEqual((result["status"], result["code"]), ("failed", "action_failed"), result)
                self.assertEqual(result["boat"]["reason"], reason)
                self.assertIsNone(self.engine.pending)

    def test_a_partial_proof_stays_pending_and_is_never_pressed_again(self):
        self.start(place="entity_only")
        self.assertEqual(self.propose("place_boat", at=list(AT))["status"], "uncertain")
        self.assertIsNone(self.control.boat)
        self.assertEqual(self.propose("place_boat", at=list(AT))["status"], "refused")
        self.assertEqual(self.engine.reconcile()["status"], "uncertain")
        self.assertIsNotNone(self.engine.pending)
        self.assertEqual((self.world.uses, self.presses(), self.control.boat), (1, 1, None))

    def cut(self, prepare, name, **args):
        """Demande coupée par l'arrêt d'urgence pendant l'appui, puis réconciliation sans aucune entrée."""
        self.start(prepare)
        self.when(lambda world: world.keys & {"use", "sneak"}, lambda world: setattr(self.desktop, "stop_file", True))
        result = self.propose(name, **args)
        self.assertEqual((result["status"], result["code"]), ("uncertain", "stopped"), result)
        self.released()
        self.settle(1.0)
        self.desktop.stop_file, count = False, len(self.keys)
        result = self.engine.reconcile()
        self.assertEqual((len(self.keys), self.presses()), (count, 1))
        self.assertIsNone(self.engine.pending)
        return result

    def test_an_interrupted_press_is_settled_by_readings_alone(self):
        for prepare, name, args, status, aboard in (
                (lambda case: case.build(), "place_boat", {"at": list(AT)}, "placed", False),
                (lambda case: case.moored(), "board_boat", {}, "boarded", True),
                (lambda case: case.docked(), "leave_boat", {}, "landed", False)):
            with self.subTest(name):
                result = self.cut(prepare, name, **args)
                self.assertEqual((result["status"], result["boat"]["status"]), ("confirmed", status), result)
                self.assertEqual(self.control.boat.aboard, aboard)

    def test_a_player_found_in_the_water_is_reported_without_any_input(self):
        result = self.cut(lambda case: case.docked(dismount="water"), "leave_boat")
        self.assertEqual((result["status"], result["boat"]["reason"]), ("failed", "in_water"), result)
        self.assertEqual((result["boat"]["in_boat"], result["boat"]["in_water"]), (False, True))

    def test_a_reading_that_contradicts_the_proof_is_not_confirmed(self):
        self.start(lambda case: case.moored())
        self.propose("board_boat")
        seen = self.engine.observe().reading
        action = SimpleNamespace(label="board_boat")
        self.control.effect_proven(action, None, SimpleNamespace(reading=seen))
        with self.assertRaises(Uncertain):
            self.control.effect_proven(action, None, SimpleNamespace(reading=SimpleNamespace(
                **{**vars(seen), "position": ASHORE})))


if __name__ == "__main__":
    unittest.main()
