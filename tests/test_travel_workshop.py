"""Bateau fabriqué pendant un trajet, et bateau à coffre repris (BAT-11, BAT-08, BUT-02, tâche C6) **en simulation** :
monde et durées de ``travel_sim``, issues de l'établi et du bateau au niveau du moteur. L'ouverture du coffre elle-même
est éprouvée par ``test_screen_boat_chest``, la fabrication par les tests du but ``craft``."""

import json
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_goals import ScreenGoalEnv

import recipe_fixtures as rf
from minecraftia.boat_build import CRAFT_MARGIN, boat_items, craftable
from minecraftia.boat_chest import EMPTY, OCCUPIED, UNREAD, ChestSeen
from minecraftia.goals import GoalRun, Inventory, Outcome
from minecraftia.move_run import MoveRun, parse_move_goal
from minecraftia.recipes import RecipeBook
from minecraftia.state import Zone
from minecraftia.travel_run import MAX_CLOSES, MAX_OPENINGS
from test_travel_boat import EAST, LAKE, OAK, SEAT, WEST, FerryEnv, told
from test_travel_boat import move as ferry
from travel_sim import LEVEL, river

PLANKS, LOG = "minecraft:oak_planks", "minecraft:oak_log"
CHEST, CHEST_ENTITY = "minecraft:oak_chest_boat", "minecraft:chest_boat"
WIDE = Zone((118.5, 65.0, 100.5), (80, 55, 96), (157, 80, 106), 64, 2)
BOX, ROWS = (80, 157, 96, 105), range(96, 106)
# L'arrivée reste à 64 colonnes au plus (``route.ROUTE_RADIUS``) de chaque place d'où un trajet est cherché, celle de
# l'établi comprise (x = 84 au plus loin) : au-delà, aucun trajet ne se calcule, à la nage comme en bateau.
HERE, THERE, TABLE = (86.5, 65.0, 100.5), (148, 65, 100), (84, 65, 102)
SEA, BROOK = river(88, 147, ROWS), river(88, 95, ROWS)
STATION = ("target", "open", "craft", "close")
CODES = ("stopped", "focus_lost")


def boat_book():
    files = rf.vanilla_files()
    for wood in ("oak", "birch"):
        files[f"data/minecraft/recipes/{wood}_boat.json"] = rf.shaped(
            f"{wood}_boat", ["# #", "###"], {"#": rf.item(f"{wood}_planks")})
        files[f"data/minecraft/recipes/{wood}_chest_boat.json"] = rf.shapeless(
            f"{wood}_chest_boat", [rf.item("chest"), rf.item(f"{wood}_boat")])
    book = RecipeBook()
    for name, document in files.items():
        book.add_member(name, json.dumps(document).encode())
    return book


BOOK = boat_book()


def stock(*stacks):
    return [*stacks, *[None] * (36 - len(stacks))]


class WorkshopEnv(FerryEnv):
    """Rive, large étendue d'eau, établi déclaré près du joueur. ``stock`` : inventaire réel ; ``seen`` : ce que la
    session en a lu ; ``shown`` : le bateau fabriqué se voit dans la barre rapide."""

    def __init__(self, water=SEA, *, stacks=((PLANKS, 6),), table=TABLE, **options):
        super().__init__(water, position=HERE, carried=False, box=BOX, **options)
        self.config = SimpleNamespace(zone=WIDE, bed=None, crafting_tables=() if table is None else (table,))
        if table is not None:
            self.terrain.placed(table, "minecraft:crafting_table", 2.0)
        self.book, self.stock = BOOK, stock(*stacks)
        self.seen, self.aimed, self.hands, self.shown = tuple(self.stock), None, True, True

    def craft_offered(self):
        return True

    def boat_materials(self):
        return self.seen

    def day(self):
        return None

    def inventory(self):
        assert self.screen == "autre"
        return Inventory("crafting", (None,) * 10, tuple(self.stock))

    def observe(self):
        state = super().observe()
        state.target_type, state.open_chest = None if self.aimed is None else "crafting_table", None
        state.reading.target, state.reading.empty_hands = self.aimed, self.hands
        return state

    def propose(self, name, args):
        if name not in STATION:
            assert self.screen == "jeu", f"{name} demandé sous un menu"
            return super().propose(name, args)
        self.log.append((name, args))
        self.clock += 1.0
        if self.script.get(name):
            return self.script[name].pop(0)
        getattr(self, f"_{name}")(args)
        return Outcome("confirmed")

    def _target(self, args):
        self.aimed = tuple(args["target"])

    def _open(self, args):
        self.screen, self.menu_kind, self.opened = "autre", "crafting", ("crafting_table", self.aimed)

    def _craft(self, args):
        assert args["item"] == OAK and args["times"] == 1
        self.stock[0] = (PLANKS, self.stock[0][1] - 5)
        self.stock[20], self.carried = (OAK, 1), OAK if self.shown else None

    def _close(self, args):
        self.screen, self.menu_kind, self.opened = "jeu", None, None


def goal(env, seconds=400):
    config = SimpleNamespace(zone=WIDE)
    return MoveRun(parse_move_goal({"kind": "move_to", "at": list(THERE), "seconds": seconds}, config), env)


class TripCase(unittest.TestCase):
    def ends(self, found, status, reason, **expected):
        self.assertEqual((found.status, found.reason), (status, reason), found.evidence)
        for name, value in expected.items():
            self.assertEqual(found.evidence.get(name), value, (name, found.evidence))
        return found.evidence


class MaterialTests(unittest.TestCase):
    def make(self, *stacks):
        return craftable(BOOK, boat_items(BOOK), stock(*stacks), "1.20.6", TABLE)

    def test_only_boats_without_a_chest_are_made(self):
        self.assertEqual(boat_items(BOOK), ["minecraft:birch_boat", OAK])

    def test_only_stacks_that_were_read_count(self):
        self.assertEqual(self.make((PLANKS, 5)), (OAK, 1))
        self.assertEqual(self.make((LOG, 2)), (OAK, 2))
        for stacks in ((), ((PLANKS, 4),), ((PLANKS, 4), False), (("minecraft:stone", 64),)):
            with self.subTest(stacks):
                self.assertIsNone(self.make(*stacks))

    def test_the_choice_of_the_boat_is_deterministic(self):
        birch = ("minecraft:birch_planks", 5)
        self.assertEqual(self.make((PLANKS, 5), birch), ("minecraft:birch_boat", 1))
        self.assertEqual(self.make(birch, (PLANKS, 5)), ("minecraft:birch_boat", 1))
        self.assertEqual(self.make((LOG, 9), birch), ("minecraft:birch_boat", 1))  # le moins de recettes d'abord


class CraftTripTests(TripCase):
    def swims(self, env, found):
        evidence = self.ends(found, "succeeded", "arrived", modes=["walk", "swim"], boat_left=None)
        self.assertNotIn("place_boat", env.names())
        return evidence

    def test_a_long_crossing_is_made_in_a_boat_built_first(self):
        env = WorkshopEnv()
        found = goal(env).run()
        self.ends(found, "succeeded", "arrived", modes=["walk", "boat"], boat_left=None, menu_left_open=None,
                  boat_built={"item": OAK, "table": list(TABLE), "status": "built", "reason": None})
        names = [name for name in env.names() if name not in ("walk_segment", "sail_segment")]
        self.assertEqual(names, [*STATION, "hold_item", "place_boat", "board_boat", "leave_boat", "recover_boat"])
        self.assertEqual(found.actions_used, len(env.log))  # les pas de la fabrication comptent dans le but

    def test_a_table_a_few_steps_away_is_reached_on_foot(self):
        env = WorkshopEnv(table=(82, 65, 104))
        self.ends(goal(env).run(), "succeeded", "arrived", modes=["walk", "boat"])
        self.assertEqual(env.names()[:2], ["walk_segment", "target"])

    def test_the_way_to_the_table_and_the_craft_are_counted(self):
        """Durées estimées, établi à quelques pas. Nage : marche 0,2, entrée 9, 59 cases 45,8, sortie 6 = 61,0 s.
        Bateau : marche 0,7, établi 4, recette 3, retour à la rive 0,8, pose et embarquement 11,85, 56 cases 24,5,
        descente et reprise 15,25 = 60,0 s (59,4 avant C9, qui compte 0,6 s pour nommer le bloc visé)."""
        table = (82, 65, 104)
        env = WorkshopEnv(table=table)
        run = goal(env)
        run.trip.request = THERE, run._options()
        builder, reading = run.trip.builder, env.observe().reading
        built, swum = builder._seconds(env, reading, table, 1), run.trip._plan(HERE).seconds
        self.assertAlmostEqual(built, 60.0, delta=0.5)
        self.assertAlmostEqual(swum, 61.0, delta=0.5)
        beside = WorkshopEnv()
        self.assertLess(builder._seconds(beside, beside.observe().reading, TABLE, 1), built)  # sans détour
        self.assertGreater(builder._seconds(env, reading, table, 2), swum)  # une recette de plus : la nage l'emporte

    def test_a_boat_that_is_not_seen_in_the_hotbar_is_still_used(self):
        env = WorkshopEnv()
        env.shown = False
        self.ends(goal(env).run(), "succeeded", "arrived", modes=["walk", "boat"])
        self.assertIn(("hold_item", {"item": OAK}), env.log)

    def test_without_a_reason_to_build_the_trip_is_the_same_as_before(self):
        def change(**values):
            def apply(env):
                vars(env).update(values)
            return apply
        cases = {
            "traversée courte": ({"water": BROOK}, None),
            "matériaux absents": ({"stacks": ((PLANKS, 4),)}, None),
            "matériaux non lus": ({}, change(seen=None)),
            "case non identifiée": ({}, change(seen=(False,) * 36)),
            "aucun établi": ({"table": None}, None),
            "établi de l'autre côté de l'eau": ({"table": (151, 65, 102)}, None),
            "établi disparu": ({}, lambda env: env.terrain.cleared(TABLE, 3.0)),
            "établi hors de la zone": ({"table": (70, 65, 100)}, None),
            "mains occupées": ({}, change(hands=False)),
            "nuit": ({"phase": "nuit"}, None),
            "fabrication non offerte": ({}, change(craft_offered=lambda: False)),
        }
        for label, (options, prepare) in cases.items():
            with self.subTest(label):
                env = WorkshopEnv(**options)
                if prepare is not None:
                    prepare(env)
                evidence = self.swims(env, goal(env).run())
                self.assertFalse(set(env.names()) & set(STATION))
                self.assertNotIn("boat_built", evidence)

    def test_a_known_failure_closes_the_table_and_the_trip_goes_on_without_a_boat(self):
        refused = Outcome("refused", "grille occupée", "precondition")
        for name, closes in (("target", 0), ("open", 0), ("craft", 1)):
            with self.subTest(name):
                env = WorkshopEnv()
                env.script = {name: [refused]}
                evidence = self.swims(env, goal(env).run())
                self.assertEqual((evidence["boat_built"]["status"], env.screen), ("failed", "jeu"))
                self.assertEqual((env.names().count(name), env.names().count("close")), (1, closes))
                self.assertNotIn("menu_left_open", evidence)

    def test_a_boat_that_cannot_be_held_is_not_built_again(self):
        env = WorkshopEnv()
        env.script = {"hold_item": [Outcome("refused", "barre pleine", "precondition")]}
        self.swims(env, goal(env).run())
        self.assertEqual(env.names().count("craft"), 1)

    def test_an_uncertain_craft_ends_the_goal_and_is_never_sent_again(self):
        env = WorkshopEnv()
        env.script = {"craft": [Outcome("uncertain", "lot non prouvé", "effect_unverified")]}
        self.ends(goal(env).run(), "uncertain", "effect_unverified",
                  menu_left_open={"menu": "crafting", "reason": "effect_unverified"})
        self.assertEqual(env.names()[-1], "craft")

    def test_an_emergency_stop_or_a_lost_focus_sends_nothing_more_and_tells_the_open_table(self):
        for code in CODES:
            for name in STATION:
                with self.subTest(code=code, name=name):
                    env = WorkshopEnv()
                    env.script = {name: [Outcome("refused", "interrompu", code)]}
                    evidence = self.ends(goal(env).run(), "blocked", code)
                    self.assertEqual(env.names()[-1], name)
                    left = {"menu": "crafting", "reason": code} if name in ("craft", "close") else None
                    self.assertEqual(evidence.get("menu_left_open"), left)

    def under_way(self):
        """But dont la fabrication est en cours, établi ouvert."""
        env = WorkshopEnv()
        run = goal(env)
        while env.screen == "jeu":
            self.assertIsNone(run.step())
        return env, run

    def test_a_cancelled_goal_closes_the_table(self):
        env, run = self.under_way()
        run.reach_shore()
        evidence = self.ends(run.abort("cancelled", close_menu=True), "blocked", "cancelled")
        self.assertEqual((env.names()[-1], env.screen), ("close", "jeu"))
        self.assertEqual(evidence["boat_built"]["status"], "abandoned")
        self.assertNotIn("menu_left_open", evidence)

    def test_the_end_of_the_service_sends_nothing_and_tells_the_open_table(self):
        env, run = self.under_way()
        count = len(env.log)
        self.ends(run.abort("service_closed"), "blocked", "service_closed",
                  menu_left_open={"menu": "crafting", "reason": "service_closed"})
        self.assertEqual(len(env.log), count)

    def test_too_little_time_left_gives_the_boat_up_and_closes_the_table(self):
        env, run = self.under_way()
        env.clock += run.time_left() - CRAFT_MARGIN + 1.0
        found = run.run()
        self.assertEqual((found.evidence["boat_built"]["status"], found.evidence["boat_built"]["reason"]),
                         ("failed", "budget"))
        self.assertEqual((env.names().count("close"), env.names().count("craft"), env.screen), (1, 0, "jeu"))

    def test_only_a_trip_goal_builds(self):
        self.assertTrue(MoveRun.builds_boat)
        self.assertFalse(getattr(GoalRun, "builds_boat", False))


class ChestFerry(FerryEnv):
    """Le but commence assis dans un bateau à coffre de la session. ``state`` : ce que l'ouverture y lira."""

    offered = True

    def __init__(self, state=EMPTY):
        super().__init__(LAKE, position=WEST)
        self.seat(100.5)
        self.boat, self.state = replace(self.boat, item=CHEST, entity=CHEST_ENTITY), state

    def boat_chest_offered(self):
        return self.offered

    def propose(self, name, args):
        assert self.screen == "jeu" or name == "close", f"{name} demandé sous un menu"
        if name != "close" or self.script.get(name):
            return super().propose(name, args)
        self.log.append((name, args))
        self.clock += 1.0
        self.screen, self.menu_kind = "jeu", None
        return Outcome("confirmed")

    def show(self):
        self.screen, self.menu_kind = "coffre", "chest"

    def opened_chest(self):
        self.boat = replace(self.boat, chest=ChestSeen(self.state, self.clock, self.boat.near))
        found = self.done("opened", False)
        found.data["boat"]["chest"] = {"state": self.state, "used": None}
        return found

    def _open_boat_chest(self, args):
        assert not self.boat.aboard
        self.show()
        return self.opened_chest()

    def _recover_boat(self, args):
        assert self.boat.chest is not None and self.boat.chest.state == EMPTY
        self.boat, self.carried = None, CHEST
        return self.done("recovered", False)


class ChestTripTests(TripCase):
    LEFT = {"item": CHEST, "at": [117, LEVEL, 100]}

    def ashore(self, env):
        names = env.names()
        return [name for name in names[names.index("leave_boat") + 1:] if name != "walk_segment"]

    def left(self, env, state, reason, names):
        """Bateau laissé et signalé, trajet réussi, vue de jeu rendue."""
        self.ends(ferry(env), "succeeded", "arrived", boat_left=self.LEFT, menu_left_open=None,
                  boat_chest={"state": state, "reason": reason})
        self.assertEqual((self.ashore(env), env.screen), (names, "jeu"))

    def test_an_empty_chest_is_opened_read_closed_then_the_boat_is_taken_back(self):
        env = ChestFerry()
        self.ends(ferry(env), "succeeded", "arrived", boat_left=None, menu_left_open=None,
                  boat_chest={"state": EMPTY, "reason": None})
        self.assertEqual((self.ashore(env), env.carried), (["open_boat_chest", "close", "recover_boat"], CHEST))

    def test_an_occupied_or_unread_chest_leaves_the_boat(self):
        self.left(ChestFerry(OCCUPIED), OCCUPIED, "chest_not_empty", ["open_boat_chest", "close"])
        self.left(ChestFerry(UNREAD), UNREAD, "chest_unread", ["open_boat_chest", "close"] * MAX_OPENINGS)

    def test_conditions_that_are_not_met_leave_the_boat(self):
        env = ChestFerry()
        env.offered = False
        self.left(env, None, "chest_not_offered", [])
        env = ChestFerry()  # nuit ou mains occupées : le moteur refuse sans aucune entrée
        env.script = {"open_boat_chest": [Outcome("refused", "de jour seulement", "precondition")] * MAX_OPENINGS}
        self.left(env, None, "chest_unread", ["open_boat_chest"] * MAX_OPENINGS)
        env = ChestFerry()
        env.script = {"open_boat_chest": [told("stopped", "not_opened", False)]}
        self.left(env, None, "not_opened", ["open_boat_chest"])

    def test_a_menu_that_is_not_the_chest_is_closed_too(self):
        def other(env):
            env.show()
            return told("stopped", "other_menu", False)
        env = ChestFerry()
        env.script = {"open_boat_chest": [other]}
        self.left(env, None, "other_menu", ["open_boat_chest", "close"])

    def test_a_player_in_the_water_never_opens_the_chest(self):
        def lose(env):
            env.throw()
            return told("stopped", "fell_in_water", False, True)
        env = ChestFerry()
        env.script = {"sail_segment": [lose]}
        self.ends(ferry(env), "succeeded", "arrived", boat_chest={"state": None, "reason": "not_ashore"},
                  boat_left={"item": CHEST, "at": [100, LEVEL, 100]})
        self.assertFalse({"open_boat_chest", "recover_boat"} & set(env.names()))

    def test_a_proof_grown_old_is_made_again_once(self):
        env = ChestFerry()
        env.script = {"recover_boat": [told("refused", "chest_stale", False, outcome="refused", code="precondition")]}
        self.ends(ferry(env), "succeeded", "arrived", boat_left=None)
        self.assertEqual(self.ashore(env), ["open_boat_chest", "close", "recover_boat"] * 2)

    def test_a_player_seated_instead_leaves_the_boat_then_tries_again(self):
        def seated(env):
            env.boat = replace(env.boat, aboard=True)
            env.position = (env.boat.near[0], SEAT, env.boat.near[1])
            return told("stopped", "boarded_instead", True)
        env = ChestFerry()
        env.script = {"open_boat_chest": [seated]}
        self.ends(ferry(env), "succeeded", "arrived", boat_left=None, in_boat=False)
        self.assertEqual(self.ashore(env),
                         ["open_boat_chest", "leave_boat", "open_boat_chest", "close", "recover_boat"])

    def test_a_close_that_fails_is_tried_again_then_told(self):
        refused = Outcome("refused", "curseur non lu", "precondition")
        env = ChestFerry()
        env.script = {"close": [refused]}
        self.ends(ferry(env), "succeeded", "arrived", boat_left=None, menu_left_open=None)
        self.assertEqual(env.names().count("close"), 2)
        env = ChestFerry()
        env.script = {"close": [refused] * 9}
        self.ends(ferry(env), "blocked", "unexpected_screen", boat_left=self.LEFT,
                  menu_left_open={"menu": "boat_chest", "reason": "close_unproven"})
        self.assertEqual((env.names().count("close"), env.names()[-1]), (MAX_CLOSES, "close"))

    def test_an_uncertain_opening_is_read_again_never_sent_again(self):
        def unproven(env):
            env.show()
            return told("uncertain", "open_unproven", None, None, "uncertain", "effect_unverified")
        env = ChestFerry()
        env.found, env.script = ChestFerry.opened_chest, {"open_boat_chest": [unproven]}
        self.ends(ferry(env), "succeeded", "arrived", boat_left=None)
        self.assertEqual(self.ashore(env), ["open_boat_chest", "reconcile", "close", "recover_boat"])
        env = ChestFerry()
        env.found, env.script = unproven, {"open_boat_chest": [unproven]}
        self.ends(ferry(env), "uncertain", "effect_unverified",
                  menu_left_open={"menu": "boat_chest", "reason": "close_unproven"})
        self.assertEqual(set(self.ashore(env)[1:]), {"reconcile"})

    def test_an_emergency_stop_or_a_lost_focus_sends_nothing_more_and_tells_the_menu(self):
        def cut(code):
            def opening(env):
                env.show()
                return told("interrupted", code, None, None, "uncertain", code)
            return opening
        for code in CODES:
            with self.subTest(code=code, during="ouverture"):
                env = ChestFerry()
                env.script = {"open_boat_chest": [cut(code)]}
                self.ends(ferry(env), "uncertain", "effect_unverified",
                          menu_left_open={"menu": "boat_chest", "reason": code, "proven": False})
                self.assertEqual(env.names()[-1], "open_boat_chest")
            with self.subTest(code=code, during="avant l'appui"):
                env = ChestFerry()
                env.script = {"open_boat_chest": [Outcome("refused", "interrompu", code)]}
                self.ends(ferry(env), "blocked", code, menu_left_open=None)
                self.assertEqual(env.names()[-1], "open_boat_chest")
            with self.subTest(code=code, during="fermeture"):
                env = ChestFerry()
                env.script = {"close": [Outcome("refused", "interrompu", code)]}
                self.ends(ferry(env), "blocked", code, menu_left_open={"menu": "boat_chest", "reason": code})
                self.assertEqual(env.names()[-1], "close")


class ScreenEnvTests(unittest.TestCase):
    """Ce que ``ScreenGoalEnv`` dit de la session : lecture seule."""

    def env(self, slots=None, known=None, **control):
        def field(value):
            return SimpleNamespace(ok=value is not False, value=value)
        hotbar = None if slots is None else SimpleNamespace(
            slots=[SimpleNamespace(item=field(item), count=field(count)) for item, count in slots])
        control = SimpleNamespace(**{
            "observer": SimpleNamespace(last_read=SimpleNamespace(hotbar=hotbar)), "last_inventory": known,
            "internal": ("craft",), "qualified": ("target", "open", "close"), **control})
        engine = SimpleNamespace(config=SimpleNamespace(crafting_tables=(TABLE,)),
                                 permits=lambda name, internal=False: internal)
        return ScreenGoalEnv(engine, control)

    def test_materials_come_only_from_what_was_read(self):
        self.assertIsNone(self.env().boat_materials())
        slots = [(PLANKS, 5), (None, 0), (False, 3), (PLANKS, False)]
        self.assertEqual(self.env(slots).boat_materials(), ((PLANKS, 5), None, False, False))
        known = SimpleNamespace(slots=((LOG, 2), None, False))
        self.assertEqual(self.env(slots, known).boat_materials(), ((LOG, 2), None, False))

    def test_nothing_is_opened_that_the_session_cannot_close(self):
        self.assertTrue(self.env().craft_offered())
        self.assertTrue(self.env().boat_chest_offered())
        env = self.env(qualified=("target", "open"))
        self.assertFalse(env.craft_offered() or env.boat_chest_offered())
        self.assertFalse(self.env(internal=()).craft_offered())


assert EAST[0] == 119  # la berge d'arrivée de ``ChestTripTests.LEFT``

if __name__ == "__main__":
    unittest.main()
