"""Bateau au backend écran (``runtime.screen_boat``) et au moteur : BAT-02, BAT-03, BAT-05. **En simulation** :
``ScreenInputs`` réel, bureau simulé, bateau de ``boat_sim``, horloge simulée ; aucune fenêtre, aucune entrée réelle."""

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

from runtime.screen_boat import BOAT_CAPABILITIES, ScreenBoater, boat_sight, run_boat
from runtime.screen_control import INTERNAL_QUALIFIED, InputAborted, ScreenControl
from runtime.screen_tracker import aimed_block

import screen_fixtures as fx
import test_screen_track as tracks
from boat_sim import FLOAT, BoatWorld, SimBoat, StiffBoat
from minecraftia.boat import DEFAULT_BOAT_LIMITS, BoatLimits, SessionBoat, hull_aim, hull_entry
from minecraftia.engine import RULES, Engine, Stopped
from minecraftia.screen_f3 import DEFAULT_FORMAT, read_f3
from minecraftia.screen_input import DEFAULT_LIMITS, InputRefused, resolve_binding
from minecraftia.state import FocusLost, Uncertain
from minecraftia.swim import DEFAULT_SWIM_LIMITS, SwimReading
from test_screen_swim import ASHORE, CONFIG, LAVA, LEVEL, POND, SwimCase, WaterObserver
from test_water_map import field
from water_sim import DIMENSION, STONE, WATER_ID

OAK, ENTITY = "minecraft:oak_boat", "minecraft:boat"
AT = (102, LEVEL, 100)  # case la plus proche de la berge dont les huit voisines sont de l'eau
DOCKED = 101.7  # bateau contre la berge : une descente mène sur la case (100, 65, 100)
HELD = "toggleCrouch:false\n"  # « S'accroupir » se maintient


def boat_at(x, z=100.5, entity=ENTITY, **options):
    return SimBoat(x, LEVEL + FLOAT, z, entity, **options)


def every_block(name):
    """Tout bloc visé est ``name``, là où le regard se pose au moment de l'appui."""
    return lambda case: setattr(case.world, "block", lambda cell: name)


def reduced(aim):
    """Ce que la lecture réduite dit du bloc visé."""
    return lambda case: setattr(case, "aim", aim)


def raises(make):
    def aim(block, name):
        raise make()
    return reduced(aim)


# C9 : visées qui interdisent tout clic « utiliser » du bateau, quel que soit le geste.
FORBIDDEN_AIMS = (
    ("target_unread", reduced(lambda block, name: (block, None))),
    ("target_unread", reduced(lambda block, name: (None, None))),
    ("target_unread", reduced(lambda block, name: ((0, 0, 0), name))),  # lu sur une autre case
    ("target_unread", raises(lambda: Uncertain("bande illisible"))),
    ("interactive_target", every_block("minecraft:chest")),  # nommé par la lecture complète
    ("interactive_target", every_block("minecraft:barrel")),  # par la lecture réduite seule, comme les suivants
    ("interactive_target", every_block("minecraft:trapped_chest")),
    ("interactive_target", every_block("minecraft:oak_door")),
    ("target_doubtful", every_block("minecraft:lectern")),
    ("target_doubtful", every_block("autre:machine")),
    ("stopped", raises(lambda: Stopped("F8"))),
    ("focus_lost", raises(lambda: FocusLost("fenêtre"))))


class BoatCase(SwimCase):
    def build(self, position=ASHORE, *, boats=(), aboard=False, session=None, crouch=HELD,
              zone_ok=lambda position: True, **options):
        """``aboard`` : le joueur est assis dans le premier bateau ; ``session`` : bateau que la session retient."""
        self.clock = fx.FakeClock()
        text = (ROOT / "tests" / "data" / "options_default_qwerty.txt").read_text(encoding="utf-8")
        self.profile = fx.options_profile(None, text=text + crouch)
        codes = {resolve_binding(self.profile, f"key.{name}"): name
                 for name in ("jump", "forward", "sneak", "use", "left", "right", "attack")}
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

    OVERBOARD = staticmethod(lambda world: world.riding is None)  # le joueur a quitté le siège

    def lose_sight(self, seconds, when=None):
        """Lectures perdues pendant ``seconds`` dès la première où ``when(monde)`` est vrai (joueur descendu)."""
        began, when = [], when or self.OVERBOARD

        def blind(now):
            if not began and not when(self.world):
                return False
            began.append(now)
            return now - began[0] < seconds
        self.world.blind = blind

    def break_reader(self, when, *, once=True):
        """Erreur imprévue à la première lecture où ``when(monde)`` est vrai, ou à chacune."""
        done = []

        def blind(now):
            if when(self.world) and not (once and done):
                done.append(now)
                raise RuntimeError("panne")
            return False
        self.world.blind = blind

    def keep_sneak(self, seconds):
        """``key.sneak`` se lit encore tenue ``seconds`` après son relâchement."""
        def held():
            up = [at for at, key, down in self.keys if key == "sneak" and not down]
            return ["Maj"] if up and self.clock() - up[-1] < seconds else []
        self.desktop.held_modifiers = held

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

    def held_back(self, prepare, name, **args):
        """Avec le moteur (``EngineTests.start``) : chaque visée de ``FORBIDDEN_AIMS`` refuse la demande avant toute
        entrée, avec son motif ; rien n'est actionné ni en attente."""
        for index, (code, change) in enumerate(FORBIDDEN_AIMS):
            with self.subTest(name=name, code=code, index=index):
                prepare()
                change(self)
                result = self.propose(name, **args)
                self.assertEqual((result["status"], result["boat"]["reason"], result["boat"]["pressed"]),
                                 ("refused", code, False), result)
                self.assertEqual((self.keys, self.world.uses, self.world.opened, self.engine.pending),
                                 ([], 0, 0, None))


class PlaceTests(BoatCase):
    def test_one_press_puts_the_boat_and_the_session_remembers_it(self):
        self.build()
        self.place()
        report = self.ended("placed", "placed", in_boat=False)
        self.assertEqual((report["count"], self.world.uses, len(self.pressed("use"))), ([1, 0], 1, 1))
        self.assertEqual(self.current.boat, SessionBoat(OAK, ENTITY, AT, (102.5, 100.5), DIMENSION, bow=-90.0))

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

    def test_a_hull_whose_top_is_out_of_reach_is_boarded_on_the_reading_that_shows_it(self):
        with unittest.mock.patch("runtime.screen_boat.surveyable", return_value=False), \
                unittest.mock.patch("runtime.screen_boat.board_point") as survey:
            self.moored()
            self.board()
        survey.assert_not_called()
        self.ended("boarded", "boarded", in_boat=True)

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

    def test_a_boat_with_its_back_to_the_bank_is_swung_before_leaving(self):
        self.docked(boats=[boat_at(DOCKED, yaw=-90.0)])  # berge derrière : le cap du bateau borne le regard
        self.leave()
        self.ended("landed", "landed", in_boat=False)
        self.assertEqual(len(self.pressed("left") + self.pressed("right")), 1)

    def test_a_boat_that_does_not_swing_keeps_its_player_seated(self):
        self.docked(boats=[StiffBoat(DOCKED, LEVEL + FLOAT, 100.5, yaw=-90.0)])
        self.leave()
        self.ended("stopped", "look_unaligned", in_boat=True)
        self.assertEqual(len(self.pressed("left") + self.pressed("right")), 1)
        self.assertFalse(self.pressed("sneak"))

    def test_refusals_never_press_sneak(self):
        cases = (("bank_too_far", {"x": 102.5}), ("sneak_toggled", {"crouch": "toggleCrouch:true\n"}),
                 ("sneak_mode_unknown", {"crouch": ""}), ("not_aboard", {"session": None}),
                 ("not_aboard", {"session": self.record(DOCKED)}),
                 ("seat_unproven", {"aboard": False}),
                 ("out_of_zone", {"zone_ok": lambda position: position[0] > 101}))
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
            # Débarquement et erreur imprévue : une remontée, et elle seule, est due (``RiseTests``).
            for name in ("place", "board") if code == "error" else self.REQUESTS:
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


class GuardTests(BoatCase):
    """Gardes de l'exécution que les autres cas ne mettent pas seules en cause."""

    def test_an_unknown_binding_is_refused_before_the_gaze_moves(self):
        text = (ROOT / "tests" / "data" / "options_default_qwerty.txt").read_text(encoding="utf-8") + HELD
        for binding, prepare, request in (("use", self.build, self.place), ("use", self.moored, self.board),
                                          ("sneak", self.docked, self.leave)):
            with self.subTest(request=request.__name__):
                prepare()
                kept = [line for line in text.splitlines() if not line.startswith(f"key_key.{binding}:")]
                self.current.profile = fx.options_profile(None, text="\n".join(kept) + "\n")
                self.refused("unknown_binding", request)
                self.assertEqual((self.world.yaw, self.world.pitch), (0.0, 0.0))

    def test_a_reading_older_than_the_press_proves_no_placement(self):
        self.build()
        self.current.scan = lambda since: replace(self.world.scan(since), at=0.0)
        self.place()
        self.ended("uncertain", "place_unproven", in_boat=False)
        self.assertIsNone(self.current.boat)

    def test_the_hull_must_still_be_aimed_at_by_the_last_full_reading(self):
        for code, changes in (("boat_not_found", {"entity": None}), ("other_entity", {"entity": "minecraft:pig"}),
                              ("entity_unreadable", {"entity": None, "entity_known": False}),
                              ("interactive_target", {"interactive": True})):
            with self.subTest(code):
                self.moored()

                def scan(since, changes=changes):
                    sight = self.world.scan(since)
                    return replace(sight, **changes) if self.current.naming else sight
                self.current.scan = scan
                self.refused(code, self.board)

    def test_the_reference_reading_must_be_there_and_unmoved(self):
        for code, reading in (("unreadable", SwimReading(0.0)), ("moved", SwimReading(0.0, (100.5, 65.0, 100.7), 0.0))):
            with self.subTest(code):
                self.moored()
                self.current.reader = SimpleNamespace(read=lambda reading=reading: reading)
                self.refused(code, self.board)


class RiseTests(BoatCase):
    """EAU-07 : après ``key.sneak``, un joueur prouvé ni assis ni posé est remonté, une fois, jamais en succès."""

    def rose(self, jumps=1):
        """``jumps`` appuis sur le saut, tous après le relâchement de ``key.sneak``."""
        up = [at for at, key, down in self.keys if key == "sneak" and not down][-1]
        self.assertEqual(len(self.pressed("jump")), jumps)
        self.assertGreaterEqual(self.pressed("jump")[0], up)
        return up - self.pressed("sneak")[0]

    def reread(self, status, reason, *, in_boat):
        """Réconciliation : lectures seules."""
        count = len(self.keys)
        self.current.perform(ScreenBoater.reconcile)
        self.ended(status, reason, in_boat=in_boat)
        self.assertEqual(len(self.keys), count)

    def test_a_player_in_the_water_whose_exit_is_unproven_is_brought_up(self):
        self.docked(dismount="water")
        self.lose_sight(2.6)  # au-delà du délai de preuve : la vue revient pendant la remontée
        self.leave()
        report = self.ended("stopped", "leave_unproven", in_boat=False)
        self.assertEqual((report["in_water"], report["head_out"]), (True, True))
        self.assertFalse(self.world.head_under)
        self.assertFalse(self.current.boat.aboard)
        self.assertLess(self.rose(), 0.6)  # lectures perdues : ``key.sneak`` relâchée avant son maintien maximal

    def test_readings_lost_for_good_still_bring_a_bounded_rise(self):
        self.docked(dismount="water")
        self.lose_sight(float("inf"))
        began = self.clock()
        self.leave()
        report = self.ended("uncertain", "leave_unproven", in_boat=None)
        self.assertEqual((report["in_water"], report["head_out"]), (None, False))
        self.assertFalse(self.world.head_under)
        self.assertLess(self.clock() - began, 9.0)
        self.rose()
        self.reread("uncertain", "leave_unproven", in_boat=None)

    def test_the_jump_never_proves_nor_denies_that_the_player_is_seated(self):
        self.docked(dismount="none")
        self.lose_sight(2.8, lambda world: "sneak" in world.keys)
        self.leave()
        report = self.ended("uncertain", "leave_unproven", in_boat=None)
        self.assertEqual((report["in_water"], report["head_out"]), (None, True))
        self.assertTrue(self.current.boat.aboard)
        self.rose()
        self.reread("stopped", "still_seated", in_boat=True)

    def fall_later(self):
        """Joueur debout sur le bateau 0,8 s, assez pour deux lectures concordantes, puis tombé à l'eau."""
        self.docked(hidden={(100, LEVEL + 1, 100)})
        stood = []

        def on_tick(world):
            if world.stood is not None:
                stood.append(True)
                if len(stood) == 16:
                    world.stood, world.position = None, [DOCKED, 63.9, 101.6]
        self.world.on_tick = on_tick
        return lambda world: len(stood) == 16

    def test_a_player_who_falls_off_the_boat_is_taken_out_of_the_water(self):
        self.fall_later()
        self.leave()
        report = self.ended("landed", "landed", in_boat=False)
        self.assertEqual(report["leave_water"]["status"], "landed")

    def test_a_fall_hidden_by_lost_readings_is_not_a_player_standing_on_the_boat(self):
        self.lose_sight(1.4, self.fall_later())
        self.leave()
        report = self.ended("stopped", "leave_unproven", in_boat=False)
        self.assertEqual((report["in_water"], report["head_out"]), (True, True))
        self.rose()

    def test_an_unexpected_error_after_the_press_is_followed_by_a_rise(self):
        out = self.OVERBOARD
        for phase, when, jumps in (
                ("maintien", lambda world: out(world) and "sneak" in world.keys, 1),
                ("preuve", lambda world: out(world) and "sneak" not in world.keys, 1),
                ("leave_water", lambda world: "jump" in world.keys, 2)):
            with self.subTest(phase):
                self.docked(dismount="water")
                self.break_reader(when)
                with self.assertRaises((InputAborted, RuntimeError)):
                    self.leave()
                report = self.ended("interrupted", "error", in_boat=False)
                self.assertEqual((report["in_water"], report["head_out"]), (True, True))
                self.rose(jumps)

    def test_a_rise_of_the_swimmer_cut_short_is_never_started_again(self):
        """Erreur pendant ``leave_water``, puis arrêt ou focus perdu pendant la remontée du nageur."""
        for attribute, code in (("stop_at", "stopped"), ("lost_focus_at", "focus_lost")):
            with self.subTest(code):
                self.docked(dismount="water")
                self.break_reader(lambda world: "jump" in world.keys)

                def change(world, attribute=attribute):
                    setattr(self.desktop, attribute, self.clock())
                self.when(lambda world: "jump" in world.keys and len(self.pressed("jump")) == 2, change)
                with self.assertRaises(InputAborted):
                    self.leave()
                self.ended("interrupted", code, in_boat=False)
                self.rose(2)

    def test_an_error_that_lasts_releases_everything_after_one_try(self):
        self.docked(dismount="water")
        self.break_reader(self.OVERBOARD, once=False)
        with self.assertRaises(InputAborted):
            self.leave()
        self.ended("interrupted", "error", in_boat=None)
        self.rose()

    def test_sneak_still_read_as_held_only_delays_the_rise(self):
        self.docked(dismount="water")
        self.break_reader(lambda world: self.OVERBOARD(world) and "sneak" in world.keys)
        self.keep_sneak(0.5)
        with self.assertRaises(InputAborted):
            self.leave()
        self.assertTrue(self.current.report()["head_out"])
        self.rose()
        self.assertGreaterEqual(self.pressed("jump")[0] - self.pressed("sneak")[0], 0.5)

    def test_a_sneak_key_that_never_lets_go_is_never_a_refusal_without_input(self):
        self.docked(dismount="water")
        self.keep_sneak(float("inf"))
        with self.assertRaises(InputRefused) as caught:
            self.leave()
        self.assertTrue(caught.exception.emitted)
        report = self.ended("interrupted", "modifiers_held", in_boat=False)
        self.assertEqual((report["in_water"], report["head_out"]), (True, None))
        self.assertEqual(self.pressed("jump"), [])

    def test_an_emergency_stop_or_a_lost_focus_during_the_rise_sends_nothing_more(self):
        for attribute, code in (("stop_at", "stopped"), ("lost_focus_at", "focus_lost")):
            with self.subTest(code):
                self.docked(dismount="water")
                self.lose_sight(float("inf"))
                cut = []

                def change(world, attribute=attribute, cut=cut):
                    cut.append(self.clock())
                    setattr(self.desktop, attribute, self.clock())
                self.when(lambda world: "jump" in world.keys, change)
                with self.assertRaises(InputAborted):
                    self.leave()
                self.ended("interrupted", code, in_boat=None)
                self.rose()
                self.assertLess(self.clock() - cut[0], 0.1)

    def dead_end(self):
        """Joueur à l'eau, une seule berge connue, bassin **entièrement** ceint d'un mur que la carte ignore. Un mur
        d'une seule case ne suffit pas : le nageur, parti de côté, glisse le long de la berge et monte juste après."""
        ring = {(x, z) for x in range(100, 111) for z in range(98, 103)} - POND
        self.docked(dismount="water", hidden={(x, y, z) for x, z in ring for y in (LEVEL + 1, LEVEL + 2)})
        self.only_banks((100, 100))
        self.close_banks((100, 100))  # une berge au seul doute des pieds serait essayée aussi (A4)

    def missed(self):
        """Trois essais manqués à la seule berge, joueur encore dans le bassin, tête hors de l'eau."""
        report = self.ended("stopped", "exit_missed", in_boat=False)
        self.assertEqual(report["leave_water"]["exit_tries"], DEFAULT_SWIM_LIMITS.exit_tries)
        self.assertEqual((report["in_water"], report["head_out"]), (True, True))
        self.assertIn(self.world.column(), POND)
        self.assertFalse(self.world.head_under)
        return report

    def test_the_time_given_covers_the_whole_request(self):
        self.dead_end()
        began = self.clock()
        self.current.perform(lambda boater: boater.leave(120))
        self.missed()
        self.assertGreaterEqual(self.clock() - began, 119.9)
        self.assertLess(self.clock() - began, 121.2)

    def test_without_a_given_time_the_head_is_kept_out_for_twenty_seconds(self):
        self.dead_end()
        self.leave()
        self.assertAlmostEqual(self.missed()["leave_water"]["afloat_seconds"], 20.0, delta=0.1)


# ---------------------------------------------------------------------------------------------------
# Moteur
# ---------------------------------------------------------------------------------------------------

def known(value):
    return SimpleNamespace(ok=True, value=value)


class BoatObserver(WaterObserver):
    """``WaterObserver`` dont les lectures complètes portent l'entité, le fluide et le bloc visés, et l'objet tenu.
    Comme la vraie lecture (``F3Format.block_type``), ``target_type`` ne nomme que les stations :
    ``None`` valide ailleurs."""

    def observe(self, *, not_before=0.0):
        state, sight, block = super().observe(), self.world.sight(), self.world.block_hit()
        self.last_read.f3 = SimpleNamespace(
            position=known(sight.position), target_block=known(block),
            target_type=known(None if block is None else DEFAULT_FORMAT.block_type(self.world.block(block))),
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
        self.aim = lambda block, name: (block, name)  # ce que la lecture réduite dit du bloc visé
        self.aims = []  # clics « utiliser » déjà faits à chaque lecture réduite

        def track():
            self.aims.append(self.world.uses)
            block = self.world.block_hit()
            seen, name = self.aim(block, None if block is None else self.world.block(block))
            return SimpleNamespace(usable=True, target_block=field(seen), target_id=field(name))
        control._tracker = SimpleNamespace(layout=None, read=track)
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

    def test_a_lost_focus_or_an_error_is_settled_by_readings_alone(self):
        def cut_focus(world):
            self.desktop.lost_focus_at = self.clock()

        def broken(now):
            self.world.blind = lambda now: False
            raise RuntimeError("panne")

        def cut_reader(world):
            world.blind = broken
        for reason, effect in (("focus_lost", cut_focus), ("error", cut_reader)):
            for prepare, name, args, status in (
                    (lambda case: case.build(), "place_boat", {"at": list(AT)}, "placed"),
                    (lambda case: case.moored(), "board_boat", {}, "boarded"),
                    (lambda case: case.docked(), "leave_boat", {}, "landed")):
                with self.subTest(name=name, reason=reason):
                    self.start(prepare)
                    self.when(lambda world: world.keys & {"use", "sneak"}, effect)
                    result = self.propose(name, **args)
                    self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"), result)
                    self.assertEqual((result["boat"]["status"], result["boat"]["reason"]), ("interrupted", reason))
                    self.assertIsNotNone(self.engine.pending)
                    self.released()
                    rise = 1 if (name, reason) == ("leave_boat", "error") else 0  # EAU-07
                    self.assertEqual(self.presses(), 1 + rise)
                    self.settle(1.0)
                    self.desktop.lost_focus_at, count = None, len(self.keys)
                    result = self.engine.reconcile()
                    self.assertEqual((result["status"], result["boat"]["status"]), ("confirmed", status), result)
                    self.assertEqual(len(self.keys), count)
                    self.assertIsNone(self.engine.pending)

    def test_an_unproven_exit_into_the_water_is_a_failure_with_the_head_out(self):
        self.start(lambda case: case.docked(dismount="water"))
        self.lose_sight(2.6)
        result = self.propose("leave_boat")
        self.assertEqual((result["status"], result["code"]), ("failed", "action_failed"), result)
        self.assertEqual((result["boat"]["reason"], result["boat"]["in_water"], result["boat"]["head_out"]),
                         ("leave_unproven", True, True))
        self.assertIsNone(self.engine.pending)
        self.assertFalse(self.control.boat.aboard)

    def test_an_unknown_exit_is_settled_later_without_any_input(self):
        self.start(lambda case: case.docked(dismount="none"))
        self.lose_sight(2.8, lambda world: "sneak" in world.keys)
        self.assertEqual(self.propose("leave_boat")["status"], "uncertain")
        self.assertIsNotNone(self.engine.pending)
        count = len(self.keys)
        result = self.engine.reconcile()
        self.assertEqual((result["status"], result["boat"]["reason"]), ("failed", "still_seated"), result)
        self.assertEqual((len(self.keys), self.engine.pending), (count, None))

    def test_the_context_of_the_session_is_checked_without_any_input(self):
        self.start()
        self.control.look_by = lambda **_: SimpleNamespace(status="unaligned", reason="borne", impulses=1)
        self.assertEqual(self.propose("place_boat", at=list(AT))["detail_code"], "look_unaligned")
        self.fluids.dimension = "minecraft:the_nether"
        self.assertEqual(self.propose("place_boat", at=list(AT))["detail_code"], "other_dimension")
        self.control.zone = None
        with self.assertRaises(InputRefused) as caught:
            run_boat(self.control, SimpleNamespace(label="place_boat"), None)
        self.assertEqual((caught.exception.code, self.keys), ("zone_unknown", []))

    def test_a_full_reading_is_never_completed_by_a_guess(self):
        floor = (104, 60, 100)
        fields = {"position": known(ASHORE), "target_entity": known(None), "target_fluid": known((AT, WATER_ID)),
                  "target_block": known(floor), "target_type": known(None)}

        def sight(world=True, aimed=(floor, STONE), **changes):
            read = SimpleNamespace(observation=SimpleNamespace(captured_at=1.0), hotbar=None,
                                   f3=SimpleNamespace(**{**fields, **changes}))
            return boat_sight(SimpleNamespace(_game_view=lambda _: world), read, aimed)
        seen, unread = sight(), field(None)
        self.assertEqual((seen.usable, seen.entity_known, seen.water, seen.interactive, seen.held),
                         (True, True, AT, False, None))
        self.assertFalse(sight(world=False).usable)
        self.assertFalse(sight(position=unread).usable)
        self.assertFalse(sight(target_entity=unread).entity_known)
        self.assertIsNone(sight(target_fluid=unread).water)
        self.assertIsNone(sight(target_fluid=known((AT, LAVA))).water)
        nothing = {"target_block": known(None), "aimed": None}
        for code, changes in (
                (None, {}), (None, nothing), (None, {"aimed": (floor, "minecraft:sand")}),
                (None, {"aimed": (floor, "minecraft:tall_seagrass")}),
                ("target_unread", {"target_block": unread}), ("target_unread", {"target_type": unread}),
                ("target_unread", {"aimed": None}), ("target_unread", {"aimed": (AT, STONE)}),
                ("interactive_target", {"target_type": known("chest"), "aimed": None}),
                ("interactive_target", {"aimed": (floor, "minecraft:barrel")}),
                ("target_doubtful", {"aimed": (floor, "minecraft:lectern")})):
            with self.subTest(code=code, changes=changes):
                found = sight(**changes)
                self.assertEqual((found.interactive, found.aim), (code is not None, code))

    def test_a_block_that_forbids_a_click_presses_nothing(self):
        # Eau d'un bloc de profondeur : le fond est à portée du clic qui pose, un tonneau s'y ouvrirait.
        self.held_back(lambda: self.start(lambda case: case.build(depth=1)), "place_boat", at=list(AT))
        self.held_back(lambda: self.start(lambda case: case.moored()), "board_boat")

    def test_an_ordinary_block_a_water_plant_or_nothing_lets_the_boat_be_used(self):
        def nothing(case):
            case.world.block_hit = lambda: None
        for change in (every_block(STONE), every_block("minecraft:sand"), every_block("minecraft:seagrass"), nothing):
            for prepare, name, args, status in (
                    (lambda case: case.build(depth=1), "place_boat", {"at": list(AT)}, "placed"),
                    (lambda case: case.moored(), "board_boat", {}, "boarded")):
                with self.subTest(name=name, change=change):
                    self.start(prepare)
                    change(self)
                    result = self.propose(name, **args)
                    self.assertEqual((result["status"], result["boat"]["status"]), ("confirmed", status), result)
                    self.assertEqual((self.world.uses, self.world.opened), (1, 0))
                    self.assertEqual(set(self.aims), {0})  # nommé avant l'appui, jamais après

    def test_a_proven_placement_stays_proven_and_another_issue_is_read_again(self):
        self.start()
        self.propose("place_boat", at=list(AT))
        self.control.before_reconcile()
        self.assertEqual(self.control.boater.status, "placed")
        self.propose("board_boat")
        self.control.before_reconcile()
        self.assertEqual(self.control.boater.status, "interrupted")

    def test_a_landing_is_confirmed_only_by_a_still_player_at_the_bank_height(self):
        self.start(lambda case: case.docked())
        action, seen = SimpleNamespace(label="leave_boat"), self.engine.observe().reading
        with self.assertRaises(Uncertain):  # aucune demande menée
            self.control.effect_proven(action, None, SimpleNamespace(reading=seen))
        self.propose("leave_boat")
        seen = self.engine.observe().reading
        self.control.effect_proven(action, None, SimpleNamespace(reading=seen))
        for changes in ({"stationary": False}, {"position": (100.4, 65.5, 100.5)}):
            with self.subTest(changes), self.assertRaises(Uncertain):
                self.control.effect_proven(action, None, SimpleNamespace(
                    reading=SimpleNamespace(**{**vars(seen), **changes})))

    def test_a_reading_that_contradicts_the_proof_is_not_confirmed(self):
        self.start(lambda case: case.moored())
        self.propose("board_boat")
        seen = self.engine.observe().reading
        action = SimpleNamespace(label="board_boat")
        self.control.effect_proven(action, None, SimpleNamespace(reading=seen))
        with self.assertRaises(Uncertain):
            self.control.effect_proven(action, None, SimpleNamespace(reading=SimpleNamespace(
                **{**vars(seen), "position": ASHORE})))


class RealReaderTests(unittest.TestCase):
    """Vrais lecteurs de F3, complet et réduit, sur une même image dessinée (C9)."""

    def test_the_block_is_named_by_the_two_readings_together(self):
        for block, alone, both in ((STONE, "target_unread", None), ("minecraft:barrel", "target_unread",
                                                                     "interactive_target"),
                                   ("minecraft:lectern", "target_unread", "target_doubtful"),
                                   ("minecraft:chest", "interactive_target", "interactive_target")):
            with self.subTest(block):
                full = tracks.frame(right=[*tracks.RIGHT[:5], block])
                f3 = read_f3(full, tracks.profile(), captured_at=tracks.T, font=tracks.FONT, style=tracks.STYLE)
                control = SimpleNamespace(_tracker=None, observer=tracks._Observer(full), _game_view=lambda _: True)
                read = SimpleNamespace(observation=SimpleNamespace(captured_at=tracks.T), f3=f3, hotbar=None)
                self.assertEqual(boat_sight(control, read).aim, alone)
                self.assertEqual(boat_sight(control, read, aimed_block(control)).aim, both)


class HullAimTests(unittest.TestCase):
    """Vu en jeu (1.20.6) : ligne d'entité masquée, bateau à trois cases ; l'appui vers le milieu ne touchait rien."""

    EYE = (69.5, 124.62, -60.5)

    def test_the_near_edge_is_aimed_when_the_middle_is_out_of_reach(self):
        center, reach = (72.5, -61.5), BoatLimits().entity_reach
        self.assertGreater(hull_entry(self.EYE, (72.5, 122.8, -61.5), center, 122), reach)
        point = hull_aim(self.EYE, center, 122)
        self.assertLess(hull_entry(self.EYE, point, center, 122), reach)

    def test_a_close_boat_keeps_its_middle_and_a_far_one_has_no_aim(self):
        self.assertEqual(hull_aim(self.EYE, (71.5, -60.5), 122)[::2], (71.5, -60.5))
        self.assertIsNone(hull_aim(self.EYE, (73.5, -61.5), 122))
        self.assertIsNone(hull_entry(self.EYE, (72.5, 124.62, -61.5), (72.5, -61.5), 122))


if __name__ == "__main__":
    unittest.main()
