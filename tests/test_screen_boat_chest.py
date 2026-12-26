"""Coffre du bateau, radeau à coffre et laisse (``minecraftia.boat_chest``, ``runtime.screen_boat_chest``, garde de
``ScreenSailer.recover``) : BAT-08, BAT-10. **En simulation** : ``ScreenInputs`` réel, bureau simulé, ``boat_sim``.

Le clic de transfert (``ScreenControl._stack``) est remplacé ici : il est éprouvé par les tests des coffres."""

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_boat_chest import CHEST_CAPABILITIES, ChestSight, ScreenChestBoater
from runtime.screen_control import INTERNAL_QUALIFIED, InputAborted, StackResult
from runtime.screen_goals import ScreenGoalEnv

import test_screen_boat as boats
import test_screen_sail as sails
import test_travel_boat as ferries
from minecraftia.boat import SessionBoat
from minecraftia.boat_chest import (
    CHEST_SLOTS,
    EMPTY,
    OCCUPIED,
    PROOF_SECONDS,
    UNREAD,
    ChestSeen,
    chest_state,
    item_may_hold,
    leash_offer,
    may_hold,
)
from minecraftia.engine import RULES
from minecraftia.screen_input import DEFAULT_FIXED_KEYS, DEFAULT_LIMITS
from minecraftia.screen_observation import Interface
from test_screen_boat import AT, DOCKED, OAK, boat_at, known
from test_screen_swim import ASHORE, LEVEL
from water_sim import DIMENSION

NOTHING = (None, 0)
CHEST, CHEST_ENTITY, RAFT = "minecraft:oak_chest_boat", "minecraft:chest_boat", "minecraft:bamboo_chest_raft"
BREAD = ("minecraft:bread", 3)
LEFT = {"item": CHEST, "at": [101, LEVEL, 100]}


class RuleTests(unittest.TestCase):
    def test_only_a_whole_reading_proves_an_empty_chest(self):
        none = (None,) * CHEST_SLOTS
        self.assertEqual(chest_state(none), (EMPTY, 0))
        self.assertEqual(chest_state((*none[:-1], False)), (UNREAD, None))
        self.assertEqual(chest_state((*none[:-2], False, BREAD)), (OCCUPIED, 1))
        self.assertEqual(chest_state((*none[:-1], (None, 3, "vignette"))), (OCCUPIED, 1))  # pile non identifiée
        self.assertEqual(chest_state(none[:-1]), (UNREAD, None))
        self.assertEqual(chest_state(None), (UNREAD, None))

    def test_a_container_is_named_by_the_item_or_by_the_entity(self):
        for item, entity, found in ((OAK, "minecraft:boat", False), ("minecraft:bamboo_raft", None, False),
                                    (CHEST, CHEST_ENTITY, True), (RAFT, RAFT, True), (OAK, CHEST_ENTITY, True),
                                    ("biomes:palm_barrel_boat", "biomes:boat", True)):
            with self.subTest(item=item, entity=entity):
                self.assertEqual(may_hold(SessionBoat(item, entity, AT, (0.0, 0.0))), found)

    def test_the_leash_is_never_offered_without_a_proof_in_the_game_data(self):
        for version, reason in (("1.20.6", "version_without_boat_leash"), ("1.21.4", "leash_not_in_game_data"),
                                (None, "version_unknown"), ("24w20a", "version_unknown")):
            with self.subTest(version):
                self.assertEqual(leash_offer(version), {"offered": False, "reason": reason})

    def test_a_trip_prefers_a_boat_without_a_chest(self):
        slots = [SimpleNamespace(item=known(item)) for item in (CHEST, OAK)]
        control = SimpleNamespace(observer=SimpleNamespace(last_read=SimpleNamespace(
            hotbar=SimpleNamespace(slots=slots))), last_inventory=None)
        env = ScreenGoalEnv(SimpleNamespace(config=None), control)
        self.assertEqual(env.boat_carried(), OAK)
        slots.pop()
        self.assertEqual(env.boat_carried(), CHEST)
        slots.pop()
        self.assertIsNone(env.boat_carried())
        self.assertTrue(item_may_hold(CHEST))


class ChestCase(sails.SailCase):
    block, unread = None, False

    def build(self, *args, **options):
        found = super().build(*args, **options)
        self.world.codes[DEFAULT_FIXED_KEYS.code("escape")] = "escape"
        self.world.pack = [None] * 36
        return found

    def lake(self, chest=(), *, x=DOCKED, item=CHEST, entity=CHEST_ENTITY, raft=False, **options):
        """Joueur à terre, mains vides, bateau à coffre de la session contre la berge."""
        self.block, self.unread = None, False
        boat = boat_at(x, entity=entity, item=item, raft=raft, chest=chest)
        return self.build(**{"boats": [boat], "held": NOTHING,
                             "session": SessionBoat(item, entity, AT, (x, 100.5), DIMENSION), **options})

    def view(self, since):
        self.clock.advance(0.04)
        self.world.run()
        at, position, menu = self.clock(), tuple(self.world.position), self.world.menu
        if menu is None:
            return ChestSight(at, True, position)
        cells = [False if self.unread and index == 5 else cell for index, cell in enumerate(menu.chest)]
        return ChestSight(at, False, position, True, tuple(cells), self.block)

    def opener(self):
        self.current = ScreenChestBoater(
            self.inputs, self.world, self.world.scan, self.turn, self.profile, self.terrain, self.fluids,
            zone_ok=lambda position: self.zone_ok(position), gain=lambda: self.world.gain, look_limits=DEFAULT_LIMITS,
            boat=self.current.boat, dimension=DIMENSION, menu=self.view)
        return self.current

    def open(self):
        return self.opener().perform(ScreenChestBoater.open_chest)

    def proven(self, state=EMPTY, *, age=0.0, near=(DOCKED, 100.5)):
        self.current.boat = replace(self.current.boat, chest=ChestSeen(state, self.clock() - age, near))


class OpenTests(ChestCase):
    def test_one_sneaking_press_opens_and_reads_the_chest(self):
        for item, entity, raft in ((CHEST, CHEST_ENTITY, False), (RAFT, RAFT, True)):
            for chest, state in (((), EMPTY), ((None, BREAD), OCCUPIED)):
                with self.subTest(item=item, state=state):
                    self.lake(chest, item=item, entity=entity, raft=raft)
                    self.open()
                    report = self.ended("opened", "opened", in_boat=False)
                    self.assertEqual(report["chest"], {"state": state, "used": len(chest) // 2})
                    self.assertEqual((len(self.pressed("use")), len(self.pressed("sneak"))), (1, 1))
                    self.assertLess(self.pressed("sneak")[0], self.pressed("use")[0])
                    self.assertIsNone(self.world.riding)

    def test_a_masked_entity_line_still_opens_with_an_empty_hand(self):
        self.lake((BREAD,))
        self.world.entity_hidden = True
        self.open()
        self.assertEqual(self.ended("opened", "opened", in_boat=False)["chest"]["state"], OCCUPIED)
        self.assertEqual((len(self.pressed("use")), len(self.pressed("sneak"))), (1, 1))
        for code, options, change in (("entity_unreadable", {"held": (OAK, 1)}, "entity_hidden"),
                                      ("interactive_target", {}, "interactive")):
            with self.subTest(code):
                self.lake(**options)
                self.world.entity_hidden = True
                setattr(self.world, change, True)
                self.refused(code, self.open)

    def test_a_slot_not_read_leaves_the_content_unknown(self):
        self.lake()
        self.unread = True
        self.open()
        self.assertEqual(self.ended("opened", "opened", in_boat=False)["chest"], {"state": UNREAD, "used": None})

    def test_the_menu_of_a_block_is_not_the_chest_of_the_boat(self):
        self.lake()
        self.block = (103, 62, 100)
        self.open()
        self.ended("stopped", "other_menu", in_boat=False)
        self.assertIsNone(self.current.boat.chest)

    def test_a_press_without_effect_forgets_what_was_known(self):
        self.lake()
        self.world.opens = False
        self.proven()
        self.open()
        self.ended("stopped", "not_opened", in_boat=False)
        self.assertEqual((self.current.boat.chest, len(self.pressed("use"))), (None, 1))

    def test_a_player_seated_instead_is_reported_aboard(self):
        self.lake(dismount="none")
        self.world.boats[0].chest = None  # l'accroupissement n'a pas compté : le clic fait monter
        self.open()
        self.ended("stopped", "boarded_instead", in_boat=True)
        self.assertTrue(self.current.boat.aboard)

    def test_refusals_press_nothing(self):
        session = SessionBoat(CHEST, CHEST_ENTITY, AT, (DOCKED, 100.5), DIMENSION)
        cases = (("no_session_boat", {"session": None}, None),
                 ("no_chest", {"session": replace(session, item=OAK, entity="minecraft:boat")}, None),
                 ("boat_broken", {"session": replace(session, broken=True)}, None),
                 ("still_aboard", {"session": replace(session, aboard=True)}, None),
                 ("other_dimension", {"session": replace(session, dimension="minecraft:the_nether")}, None),
                 ("sneak_toggled", {"crouch": "toggleCrouch:true\n"}, None),
                 ("out_of_zone", {"zone_ok": lambda position: position[0] < 101}, None),
                 ("boat_not_found", {"boats": [boat_at(105.5)]}, None),
                 ("other_entity", {"boats": [boat_at(DOCKED)]}, None),
                 ("hands_not_empty", {"held": (OAK, 1)}, None),
                 ("interactive_target", {}, lambda: setattr(self.world, "interactive", True)))
        for code, options, change in cases:
            with self.subTest(code):
                self.lake(**options)
                if change is not None:
                    change()
                self.refused(code, self.open)

    def test_an_interruption_sends_nothing_more_then_the_menu_is_read_again(self):
        for code, name, value in (("stopped", "stop_file", lambda: True), ("focus_lost", "lost_focus_at", self.now)):
            with self.subTest(code):
                self.lake((BREAD,))
                self.when(lambda world: world.menu is not None,
                          lambda world, name=name, value=value: setattr(self.desktop, name, value()))
                with self.assertRaises(InputAborted):
                    self.open()
                self.ended("interrupted", code, in_boat=None)
                self.assertIsNone(self.current.boat.chest)
                self.desktop.stop_file, self.desktop.lost_focus_at, count = False, None, len(self.keys)
                self.current.perform(ScreenChestBoater.reconcile)
                self.assertEqual(self.ended("opened", "opened", in_boat=False)["chest"]["state"], OCCUPIED)
                self.assertEqual(len(self.keys), count)

    def now(self):
        return self.clock()


class StrikeTests(ChestCase):
    """Un bateau dont le coffre n'est pas prouvé vide n'est jamais frappé."""

    def test_an_empty_chest_just_read_allows_the_recovery(self):
        for item, entity, raft in ((CHEST, CHEST_ENTITY, False), (RAFT, RAFT, True)):
            with self.subTest(item):
                self.lake(item=item, entity=entity, raft=raft)
                self.proven()
                self.recover()
                self.assertIsNone(self.ended("recovered", "recovered", in_boat=False)["left"])
                self.assertEqual((self.world.held, self.world.boats, self.world.spilled), ((item, 1), [], []))

    def test_any_other_content_leaves_the_boat_and_tells_where(self):
        for code, known_chest in (("chest_unproven", None), ("chest_unproven", {"state": UNREAD}),
                                  ("chest_not_empty", {"state": OCCUPIED}), ("chest_stale", {"age": PROOF_SECONDS + 1}),
                                  ("chest_stale", {"age": -5.0}), ("chest_moved", {"near": (102.2, 100.5)})):
            with self.subTest(code=code, known_chest=known_chest):
                self.lake((BREAD,))
                if known_chest is not None:
                    self.proven(**known_chest)
                self.refused(code, self.recover)
                self.assertEqual(self.current.report()["left"], LEFT)
                self.assertEqual((self.world.strikes, len(self.world.boats)), ([], 1))

    def test_a_proof_that_expires_between_two_strikes_stops_them(self):
        self.lake()
        self.proven()
        self.when(lambda world: world.strikes, lambda world: self.clock.advance(PROOF_SECONDS))
        self.recover()
        self.assertEqual(self.ended("stopped", "chest_stale", in_boat=False)["left"], LEFT)
        self.assertEqual((len(self.world.strikes), len(self.world.boats)), (1, 1))


class ChestObserver(boats.BoatObserver):
    """Lectures complètes qui montrent aussi le menu du coffre ouvert."""

    phase, hands = "jour", True

    @property
    def capabilities(self):
        return ("look", "walk") if self.world.menu is None else ("close", "transfer_exact")

    def observe(self, *, not_before=0.0):
        state = super().observe(not_before=not_before)
        reading, menu = replace(state.reading, phase=self.phase, empty_hands=self.hands), self.world.menu
        if menu is None:
            return replace(state, reading=reading)
        cells = (*menu.chest, *self.world.pack)
        self.last_read.observation.interface = known(Interface.CHEST)
        self.last_read.observation.menu = SimpleNamespace(
            open_chest=SimpleNamespace(ok=False, value=None),
            slots=tuple(SimpleNamespace(index=index, item=known(cell and cell[0]), count=known(cell[1] if cell else 0))
                        for index, cell in enumerate(cells)))
        return replace(state, reading=replace(reading, screen="coffre"), chest_slots=tuple(menu.chest),
                       player_slots=tuple(self.world.pack), cursor_empty=True, menu_kind="chest",
                       metadata={**state.metadata, "menu_id": "menu-27"})


class EngineTests(ChestCase):
    settle, propose = boats.EngineTests.settle, boats.EngineTests.propose

    def test_a_block_behind_the_boat_that_forbids_a_click_presses_nothing(self):
        self.held_back(lambda: self.start(lambda case: case.lake()), "open_boat_chest")

    def start(self, prepare):
        boats.EngineTests.start(self, prepare)
        control = self.control
        control.observer = ChestObserver(self.world, self.profile, self.clock)
        control.internal, control.qualified = frozenset(INTERNAL_QUALIFIED), frozenset({"close", "transfer_exact"})
        self.moves, self.stack_status = [], "done"

        def stack(name, index, carried=None, *, catalogue=None):
            """Maj + clic : la pile entière va dans la première case vide de l'autre inventaire."""
            chest, pack = self.world.menu.chest, self.world.pack
            source, target = (chest, pack) if index < CHEST_SLOTS else (pack, chest)
            place = index % CHEST_SLOTS if source is chest else index - CHEST_SLOTS
            if self.stack_status != "refused":
                target[target.index(None)], source[place] = source[place], None
                self.moves.append(index)
            self.clock.advance(0.1)
            return StackResult(self.stack_status, "essai", name, index)
        control._stack = stack

    def confirmed(self, name, **args):
        result = self.propose(name, **args)
        self.assertEqual(result["status"], "confirmed", result)
        self.released()
        return result

    def left(self, code):
        """La reprise est refusée sans un coup, et dit où reste le bateau."""
        result, strikes = self.propose("recover_boat"), len(self.world.strikes)
        self.assertEqual((result["status"], result["detail_code"]), ("refused", code), result)
        self.assertEqual((result["boat"]["left"]["item"], strikes, self.world.spilled), (CHEST, 0, []))

    def test_a_chest_raft_has_the_capabilities_of_the_plain_boat(self):
        for item, entity in ((RAFT, RAFT), (CHEST, CHEST_ENTITY)):
            with self.subTest(item):
                self.start(lambda case, item=item, entity=entity: case.build(held=(item, 1), entity=entity))
                for name, args, status in (("place_boat", {"at": list(AT)}, "placed"), ("board_boat", {}, "boarded"),
                                           ("sail_segment", {"to": [109, 100]}, "arrived"),
                                           ("leave_boat", {"seconds": 30}, "landed"),
                                           ("open_boat_chest", {}, "opened"), ("close", {}, None),
                                           ("recover_boat", {}, "recovered")):
                    with self.subTest(name):
                        result = self.confirmed(name, **args)
                        if status is not None:
                            self.assertEqual(result["boat"]["status"], status)
                self.assertEqual((self.control.boat, self.world.held), (None, (item, 1)))

    def test_a_boat_placed_but_never_opened_is_not_proven_empty(self):
        self.start(lambda case: case.build(held=(CHEST, 1), entity=CHEST_ENTITY))
        self.confirmed("place_boat", at=list(AT))
        self.left("chest_unproven")
        self.assertIsNone(self.engine.pending)

    def test_taking_the_last_stack_makes_the_boat_recoverable(self):
        self.start(lambda case: case.lake((BREAD,)))
        self.assertEqual(self.confirmed("open_boat_chest")["boat"]["chest"], {"state": OCCUPIED, "used": 1})
        self.confirmed("close")
        self.left("chest_not_empty")
        self.confirmed("open_boat_chest")
        self.confirmed("transfer_boat_chest", direction="take", item=BREAD[0], quantity=BREAD[1])
        self.assertEqual((self.moves, self.world.pack[0], self.control.boat.chest.state), ([0], BREAD, EMPTY))
        self.confirmed("close")
        self.confirmed("recover_boat")
        self.assertEqual((self.world.held, self.world.spilled), ((CHEST, 1), []))

    def test_a_deposit_takes_the_proof_away(self):
        self.start(lambda case: case.lake())
        self.world.pack[2] = BREAD
        self.confirmed("open_boat_chest")
        self.assertEqual(self.control.boat.chest.state, EMPTY)
        self.confirmed("transfer_boat_chest", direction="deposit", item=BREAD[0], quantity=BREAD[1])
        self.assertEqual((self.moves, self.world.boats[0].chest[0]), ([CHEST_SLOTS + 2], BREAD))
        self.confirmed("close")
        self.left("chest_not_empty")

    def test_an_unproven_transfer_leaves_the_content_unknown_until_it_is_read_again(self):
        self.start(lambda case: case.lake())
        self.world.pack[0], self.stack_status = BREAD, "unresolved"
        self.confirmed("open_boat_chest")
        result = self.propose("transfer_boat_chest", direction="deposit", item=BREAD[0], quantity=BREAD[1])
        self.assertEqual(result["status"], "uncertain", result)
        self.assertIsNone(self.control.boat.chest)
        count = len(self.keys)
        self.assertEqual(self.engine.reconcile()["status"], "confirmed")
        self.assertEqual((self.control.boat.chest.state, len(self.moves), len(self.keys)), (OCCUPIED, 1, count))

    def test_transfers_keep_the_rules_of_the_chests(self):
        self.start(lambda case: case.lake((BREAD,)))
        take = {"direction": "take", "item": BREAD[0], "quantity": BREAD[1]}
        self.assertEqual(self.propose("transfer_boat_chest", **take)["status"], "refused")  # aucun menu
        self.confirmed("open_boat_chest")
        self.assertEqual(self.propose("transfer_boat_chest", **{**take, "quantity": 9})["status"], "refused")
        self.assertEqual(self.propose("transfer_boat_chest", **{**take, "quantity": 2})["detail_code"],
                         "transfer_not_whole_stack")
        self.assertEqual(self.propose("transfer_exact", **take)["status"], "refused")  # coffre non déclaré
        self.stack_status = "refused"
        self.assertEqual(self.propose("transfer_boat_chest", **take)["detail_code"], "essai")
        self.assertEqual(self.control.boat.chest.state, OCCUPIED)  # aucun clic : la lecture vaut encore
        self.control.boat_menu = None
        self.assertEqual(self.propose("transfer_boat_chest", **take)["detail_code"], "boat_chest_not_open")
        self.assertEqual((self.moves, self.engine.pending), ([], None))

    def test_the_chest_opens_by_day_with_empty_hands_only(self):
        for change in ({"phase": "nuit"}, {"phase": None}, {"hands": False}):
            with self.subTest(change):
                self.start(lambda case: case.lake())
                vars(self.control.observer).update(change)
                self.assertEqual(self.propose("open_boat_chest")["status"], "refused")
                self.assertEqual(self.keys, [])

    def test_another_action_in_between_makes_the_proof_worthless(self):
        self.start(lambda case: case.lake())
        self.confirmed("open_boat_chest")
        self.confirmed("close")
        self.assertEqual(self.propose("sail_segment", to=[109, 100])["detail_code"], "not_aboard")
        self.left("chest_unproven")

    def test_a_cut_opening_is_settled_by_readings_alone(self):
        self.start(lambda case: case.lake((BREAD,)))
        self.when(lambda world: world.menu is not None, lambda world: setattr(self.desktop, "stop_file", True))
        result = self.propose("open_boat_chest")
        self.assertEqual((result["status"], result["code"]), ("uncertain", "stopped"), result)
        self.desktop.stop_file, count = False, len(self.keys)
        result = self.engine.reconcile()
        self.assertEqual((result["status"], result["boat"]["status"]), ("confirmed", "opened"), result)
        self.assertEqual((len(self.keys), self.engine.pending), (count, None))
        self.confirmed("transfer_boat_chest", direction="take", item=BREAD[0], quantity=BREAD[1])

    def test_a_press_without_effect_is_a_known_failure(self):
        self.start(lambda case: case.lake())
        self.world.opens = False
        result = self.propose("open_boat_chest")
        self.assertEqual((result["status"], result["boat"]["reason"]), ("failed", "not_opened"), result)
        self.assertIsNone(self.engine.pending)

    def test_internal_only_and_the_leash_is_not_offered(self):
        self.start(lambda case: case.lake())
        self.assertFalse(set(CHEST_CAPABILITIES) & set(RULES))
        self.assertEqual(self.propose("open_boat_chest", internal=False)["status"], "refused")
        self.assertEqual(self.keys, [])
        self.assertIs(self.confirmed("open_boat_chest")["boat"]["leash"]["offered"], False)


class TripTests(unittest.TestCase):
    def test_a_trip_leaves_the_boat_whose_chest_is_not_proven_empty_and_tells_where(self):
        env = ferries.FerryEnv(ferries.LAKE, position=ferries.WEST)
        env.script = {"recover_boat": [ferries.told("refused", "chest_unproven", False, outcome="refused",
                                                    code="precondition")]}
        found = ferries.move(env)
        self.assertEqual((found.status, env.names().count("recover_boat")), ("succeeded", 1), found.evidence)
        self.assertEqual(found.evidence["boat_left"], {"item": OAK, "at": [117, LEVEL, 100]})  # C6 : lac élargi


assert ASHORE == (100.5, 65.0, 100.5)  # place du joueur dans ces tests

if __name__ == "__main__":
    unittest.main()
