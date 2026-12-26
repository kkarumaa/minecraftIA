"""Épaves et ruines : décisions pures (``minecraftia.wreck``) et but ``loot_wreck`` (``minecraftia.wreck_run``), SUB-05.
**En simulation** : cartes de ``cave_sim``, issues des capacités au niveau du moteur, horloge simulée. Les touches sont
éprouvées par ``test_screen_wreck``."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from cave_sim import CaveWorld
from goal_sim import FindSimulation, find_config
from minecraftia.collect_drops import PlayerReading
from minecraftia.goals import GOAL_KINDS, Inventory, Outcome, parse_goal, run_goal
from minecraftia.mcp import GOAL
from minecraftia.screen_target import aim_angles
from minecraftia.state import Uncertain, Zone
from minecraftia.swim import SwimReading
from minecraftia.water_map import FluidMap
from minecraftia.wreck import (
    AIMED,
    BREATH,
    CHEST_SECONDS,
    CLOSE,
    COSTS,
    OCEAN_RUIN,
    POCKET,
    READ,
    SHIPWRECK,
    TRANSFER,
    AimAt,
    MenuClock,
    ashore,
    breath_ways,
    chest_refusal,
    chest_stay,
    choose,
    pocket_ways,
    recognise,
    same_sheet,
)
from minecraftia.wreck_run import parse_wreck_goal
from test_sub_missions import Fixture, delegate

GOLD = "minecraft:gold_ingot"
CHEST_ID, PLANKS, STAIRS = "minecraft:chest", "minecraft:oak_planks", "minecraft:oak_stairs"
ZONE = Zone((100.5, 65.0, 100.5), (80, 55, 80), (121, 80, 121), 20, 2)
HOME, BANK, POCKET_AT, INNER = (100, 64, 100), (99, 65, 100), (103, 64, 100), (104, 65, 100)
IN_POCKET, SUNKEN, ON_LAND = (106, 65, 100), (104, 63, 100), (98, 65, 100)
SHIP = {(x, y, z): PLANKS if z != 99 else STAIRS for x in (101, 102, 103) for y, z in ((62, 100), (63, 99), (63, 101))}
GOAL_DICT = {"kind": "loot_wreck", "item": GOLD, "quantity": 5}


def shore():
    """Rive, bassin en x = 100 et galerie noyée jusqu'en x = 103."""
    wet = {(x, y, 100) for x in range(100, 104) for y in (63, 64)}
    air = {(x, y, z) for x in range(96, 101) for y in range(65, 69) for z in (99, 100, 101)}
    return wet, air


def maps(chest, *, pocket=False, wide=False):
    """``wide`` : le bassin de départ s'ouvre à l'air jusqu'en x = 101."""
    wet, air = shore()
    if wide:
        air |= {(101, y, 100) for y in range(65, 69)}
    if pocket:
        air |= {(x, y, 100) for x in (103, 104, 105) for y in (65, 66)}
    terrain, fluids = CaveWorld(lambda: 0.0, wet, air, (99.5, 65.0, 100.5)).maps()
    terrain.placed(chest, "minecraft:stone", 1.0)
    return terrain, fluids


def shown(terrain, chest, ship=SHIP):
    """Les blocs de l'épave et le coffre sont lus."""
    for cell, block in {**ship, chest: CHEST_ID}.items():
        terrain.placed(cell, block, 2.0)
    return {*ship, chest}


class RecogniseTests(unittest.TestCase):
    def found(self, ship=SHIP, *, water=True, extra=None, wanted="any"):
        terrain, fluids = maps(SUNKEN)
        keys = shown(terrain, SUNKEN, ship)
        for cell, block in (extra or {}).items():
            terrain.placed(cell, block, 2.0)
            keys.add(cell)
        return recognise(terrain, fluids if water else FluidMap("minecraft:overworld"), keys, wanted)

    def test_a_wreck_and_a_ruin_are_known_by_their_blocks(self):
        wreck, = self.found()
        self.assertEqual((wreck.kind, len(wreck.cells), wreck.parts), (SHIPWRECK, 9, ("planks", "stairs")))
        bricks = {cell: "minecraft:stone_bricks" if cell[1] == 62 else "minecraft:cracked_stone_bricks"
                  for cell in SHIP}
        self.assertEqual([found.kind for found in self.found(bricks)], [OCEAN_RUIN])
        self.assertEqual(self.found(wanted=OCEAN_RUIN), ())

    def test_each_criterion_is_required(self):
        few = dict(list(SHIP.items())[:5])
        cases = ((few, {}), (dict.fromkeys(SHIP, PLANKS), {}), (SHIP, {"water": False}),
                 (dict.fromkeys(SHIP, "minecraft:stone"), {}),
                 (SHIP, {"extra": {(102, 61, 100): "minecraft:prismarine_bricks"}}))
        for number, (ship, options) in enumerate(cases):
            with self.subTest(number=number):
                self.assertEqual(self.found(ship, **options), ())

    def test_only_a_declared_chest_opens(self):
        terrain, _ = maps(SUNKEN)
        shown(terrain, SUNKEN)
        self.assertIsNone(chest_refusal(terrain, SUNKEN, {SUNKEN}))
        self.assertEqual(chest_refusal(terrain, SUNKEN, {ON_LAND}), "chest_not_authorized")
        terrain.placed((104, 63, 101), CHEST_ID, 2.0)
        self.assertEqual(chest_refusal(terrain, SUNKEN, {SUNKEN}), "chest_partner_not_authorized")


class AccessTests(unittest.TestCase):
    def test_each_chest_has_its_own_access(self):
        terrain, fluids = maps(SUNKEN)
        way = breath_ways(terrain, fluids, SUNKEN)[0]
        self.assertEqual((way.mode, way.stand, way.home), (BREATH, (101, 63, 100), HOME))
        self.assertGreater(way.need, CHEST_SECONDS + 10)
        self.assertIsNone(ashore(terrain, fluids, SUNKEN))
        terrain, fluids = maps(IN_POCKET, pocket=True)
        way = pocket_ways(terrain, fluids, IN_POCKET, 8)[0]
        self.assertEqual((way.mode, way.stand, way.home, way.pocket), (POCKET, INNER, HOME, POCKET_AT))
        self.assertEqual(pocket_ways(terrain, fluids, IN_POCKET, 5), ())  # aller et retour trop longs

    def test_the_way_out_of_a_pocket_ends_at_the_nearest_open_water(self):
        """Vu en jeu : viser la berge de départ faisait un passage plus long, coupé par une surface trop proche."""
        terrain, fluids = maps(IN_POCKET, pocket=True, wide=True)
        way = pocket_ways(terrain, fluids, IN_POCKET, 8)[0]
        self.assertEqual((way.home, way.exit), (HOME, (101, 64, 100)))
        self.assertTrue(same_sheet(terrain, fluids, way.exit, HOME))
        self.assertFalse(same_sheet(terrain, fluids, POCKET_AT, HOME))

    def test_an_unseen_cell_closes_the_view_or_the_way(self):
        for cell in ((103, 64, 100), (101, 64, 100)):
            with self.subTest(cell=cell):
                terrain, fluids = maps(SUNKEN)
                del terrain.cells[cell], fluids.cells[cell]
                self.assertEqual(breath_ways(terrain, fluids, SUNKEN), ())

    def test_the_bottom_must_be_firm(self):
        terrain, fluids = maps(SUNKEN)
        for x in (101, 102, 103):
            terrain.placed((x, 62, 100), "minecraft:oak_slab", 2.0)
        self.assertEqual(breath_ways(terrain, fluids, SUNKEN), ())


class AimTests(unittest.TestCase):
    def test_a_sinking_player_is_left_to_rest_on_the_bottom(self):
        """À 0,5 bloc/s, la tenue de hauteur de ``Guide`` presserait le saut juste avant le fond, sans fin."""
        terrain, _ = maps(SUNKEN)
        guide = AimAt((102, 63, 100), HOME, terrain, 0.0, 6.0, SUNKEN, lambda yaw, pitch: 0.0)
        yaw, pitch = aim_angles((102.5, 63.0, 100.5), SUNKEN)
        for count in range(20):
            at = count * 0.05
            y = max(63.0, 63.2 - 0.5 * at)
            keys = guide.step(SwimReading(at, (102.5, y, 100.5), yaw, 20, 20, pitch), at)
            if keys is None:
                break
            self.assertEqual(keys, frozenset(), y)
        self.assertEqual(guide.done, AIMED)
        self.assertLessEqual(y, 63.02)


class MenuClockTests(unittest.TestCase):
    def test_a_gesture_starts_only_if_it_and_the_closing_fit(self):
        clock = MenuClock(100.0)
        last = 100.0 + CHEST_SECONDS - COSTS[TRANSFER] - COSTS[CLOSE]
        self.assertTrue(clock.fits(last, TRANSFER))
        self.assertFalse(clock.fits(last + 0.1, TRANSFER))

    def test_a_slow_reading_lengthens_every_gesture_to_come(self):
        clock = MenuClock(100.0)
        clock.note(READ, 5.0)
        self.assertEqual((clock.cost(TRANSFER), clock.cost(CLOSE)), (15.0, 10.0))

    def test_the_stay_announces_the_whole_menu_without_a_look(self):
        stay = chest_stay()
        self.assertEqual((stay.seconds, stay.blind), (CHEST_SECONDS, CHEST_SECONDS - COSTS["aim"]))

    def test_whole_stacks(self):
        self.assertEqual((choose([3, 9, 6], 5), choose([3, 2], 9)), ((6,), (3, 2)))


# ---------------------------------------------------------------------------------------------------
# But, issues des capacités simulées
# ---------------------------------------------------------------------------------------------------

def swim(status, reason, in_water, **extra):
    return {"swim": {"status": status, "reason": reason, "in_water": in_water, "bank": None, **extra}}


def missed(reason, in_water=True, **extra):
    return Outcome("failed", f"stopped : {reason}", "action_failed", swim("stopped", reason, in_water, **extra))


class WreckEnv:
    """``GoalEnv`` simulé. ``script`` : ``{capacité: [Outcome ou None]}`` rendus d'abord ; ``None`` : effet normal."""

    version = stacks = opened = None
    entry_banks = ()

    def __init__(self, chest, *, declared=None, content=((GOLD, 5),), pocket=False, position=(99.5, 65.0, 100.5),
                 ship=SHIP):
        self.terrain, self.fluids = maps(chest, pocket=pocket)
        self.chest, self.ship, self.position = chest, ship, position
        self.config = SimpleNamespace(zone=ZONE, bed=None, chests=(chest,) if declared is None else declared)
        self.content, self.pack = [*content] + [None] * (27 - len(content)), [None] * 36
        self.clock, self.log, self.script, self.target, self.menu = 1000.0, [], {}, None, False
        self.offers = {"swim_to_pocket", "loot_submerged", "read_effects", "drink_potion"}
        self.effect, self.hands = None, True

    def names(self):
        return [name for name, _ in self.log]

    def now(self):
        return self.clock

    def wait(self, seconds):
        self.clock += seconds

    def observe(self):
        wet = self.position[1] < 65
        reading = SimpleNamespace(screen="coffre" if self.menu else "jeu", position=self.position, target=self.target,
                                  stationary=not wet, phase="jour", empty_hands=self.hands)
        return SimpleNamespace(reading=reading, menu_kind="chest" if self.menu else None, cursor_empty=True,
                               open_chest=self.chest if self.menu else None,
                               target_type="chest" if self.target == self.chest else None)

    def scan_offered(self):
        return True

    walk_offered = step_offered = swim_offered = scan_offered

    def rapids_offered(self, name):
        return name in self.offers

    def dive_seconds(self):
        return 8

    def breathing_left(self):
        return self.effect

    def empty_slot(self):
        return 3

    def inventory(self):
        return Inventory("chest", tuple(self.content), tuple(self.pack))

    def read_player(self, source):
        self.log.append(("read_player", source))
        return PlayerReading("full", tuple(self.pack), at=self.clock)

    def reconcile(self):
        self.log.append(("reconcile", {}))
        return Outcome("failed", "relu", "action_failed")

    def take(self, count):
        index = self.content.index((GOLD, count))
        self.pack[self.pack.index(None)], self.content[index] = (GOLD, count), None

    def propose(self, name, args):
        self.log.append((name, args))
        self.clock += 2.0
        if self.script.get(name):
            found = self.script[name].pop(0)
            if found is not None:
                return found
        data = {}
        if name == "scan_area" and "targets" not in args:
            shown(self.terrain, self.chest, self.ship)
        elif name == "target":
            self.target = tuple(args["target"])
        elif name in ("open", "close"):
            self.menu = name == "open"
        elif name == "transfer_exact":
            self.take(args["quantity"])
        elif name == "select_hotbar":
            self.hands = True
        elif name == "enter_water":
            self.position, data = (args["to"][0] + 0.5, 64.2, 100.5), swim("entered", "entered", True)
        elif name == "swim_to_pocket":
            self.position, data = (args["to"][0] + 0.5, 64.2, 100.5), swim("pocket", "proven", True, air=args["to"])
        elif name == "leave_water":
            x, _, z = INNER if self.position[0] > 102 else BANK
            self.position, data = (x + 0.5, 65.0, z + 0.5), swim("landed", "landed", False, bank=[x, 65, z])
        elif name == "loot_submerged":
            self.take(args["quantity"])
            data = swim("visited", "visited", True, chest={"count": args["quantity"], "menu": "closed", "click": None})
        return Outcome("confirmed", data=data)


class GoalCase(unittest.TestCase):
    def ends(self, env, status, reason, **goal):
        found = run_goal(env, {**GOAL_DICT, **goal})
        self.assertEqual((found.status, found.reason), (status, reason), found.evidence)
        self.assertEqual((found.evidence.get("in_water"), env.position[1]), (False, 65.0), found.evidence)
        return found


class PocketGoalTests(GoalCase):
    WATER = ["enter_water", "swim_to_pocket", "leave_water"]

    def acts(self, env):
        return [name for name in env.names() if name not in ("scan_area", "read_player")]

    def test_the_chest_of_a_pocket_is_emptied_from_its_bank_then_the_player_comes_back(self):
        env = WreckEnv(IN_POCKET, pocket=True)
        found = self.ends(env, "succeeded", "looted")
        self.assertEqual(self.acts(env), [*self.WATER, "target", "open", "transfer_exact", "close", *self.WATER])
        self.assertEqual((found.produced, env.position), (({"item": GOLD, "count": 5},), (99.5, 65.0, 100.5)))
        self.assertEqual((found.evidence["structure"]["kind"], found.evidence["chests"][0]["access"]),
                         (SHIPWRECK, POCKET))

    def test_a_missing_item_or_a_full_inventory_still_leads_back(self):
        for reason, change in (("item_absent", lambda env: env.content.__setitem__(0, ("minecraft:dirt", 5))),
                               ("content_unreadable", lambda env: env.content.__setitem__(0, False)),
                               ("inventory_full", lambda env: env.pack.__setitem__(slice(None), [("a:b", 64)] * 36))):
            with self.subTest(reason):
                env = WreckEnv(IN_POCKET, pocket=True)
                change(env)
                self.ends(env, "blocked", reason)
                self.assertNotIn("transfer_exact", env.names())
                self.assertEqual(self.acts(env)[-4:], ["close", *self.WATER])

    def test_an_unproven_click_is_never_sent_again(self):
        doubt = Outcome("uncertain", "preuve absente", "effect_unverified")
        for moved in (False, True):
            with self.subTest(moved=moved):
                env = WreckEnv(IN_POCKET, pocket=True)
                env.script = {"transfer_exact": [doubt]}
                if moved:  # le clic avait agi : seul l'inventaire relu le dit
                    env.reconcile = lambda env=env: env.take(5) or Outcome("confirmed")
                self.ends(env, *(("succeeded", "looted") if moved else ("blocked", "click_unproven")))
                self.assertEqual((env.names().count("transfer_exact"), env.menu), (1, False))
                self.assertEqual(self.acts(env)[-4:], ["close", *self.WATER])

    def test_an_emergency_stop_near_the_chest_sends_nothing_more(self):
        for name in ("open", "transfer_exact"):
            with self.subTest(name):
                env = WreckEnv(IN_POCKET, pocket=True)
                env.script = {name: [Outcome("uncertain", "F8", "stopped")]}
                found = run_goal(env, GOAL_DICT)
                self.assertEqual((found.status, env.names()[-1]), ("uncertain", name), found.evidence)
                self.assertEqual(found.evidence["menu_left_open"]["proven"], name != "open")
                self.assertEqual(found.evidence["sheltered"]["return_by"], list(HOME))

    def test_a_return_refused_leaves_the_player_ashore_in_the_pocket(self):
        env = WreckEnv(IN_POCKET, pocket=True)
        lost = missed("path_blocked", air=list(POCKET_AT))
        env.script = {"swim_to_pocket": [None, lost, lost]}
        found = self.ends(env, "blocked", "return_blocked")
        self.assertEqual((env.position[0], found.evidence["return_by"]), (104.5, list(HOME)))
        self.assertEqual(env.names().count("swim_to_pocket"), 3)

    def test_a_pocket_missed_brings_the_player_ashore(self):
        env = WreckEnv(IN_POCKET, pocket=True)
        env.script = {"swim_to_pocket": [missed("dive_timeout", air=list(HOME))]}
        self.ends(env, "blocked", "dive_timeout")
        self.assertEqual(self.acts(env), self.WATER)


class LandGoalTests(GoalCase):
    PLACE = (96.5, 65.0, 100.5)

    def test_a_chest_ashore_is_opened_with_the_head_in_proven_air(self):
        env = WreckEnv(ON_LAND, position=self.PLACE)
        self.ends(env, "succeeded", "looted")
        self.assertEqual(env.names(), ["scan_area", "read_player", "target", "open", "transfer_exact", "close",
                                       "read_player"])

    def test_the_air_at_head_height_is_looked_at_when_only_the_ground_is_known(self):
        env = WreckEnv(ON_LAND, position=self.PLACE)
        cells, whole = env.fluids.cells, env.propose
        head = cells.pop((96, 66, 100))

        def propose(name, args):
            if name == "scan_area" and args.get("targets") == [[96, 64, 100]]:
                cells[96, 66, 100] = head
            return whole(name, args)
        env.propose = propose
        self.ends(env, "succeeded", "looted")
        self.assertIn(("scan_area", {"targets": [[96, 64, 100]], "water": True}), env.log)

    def test_air_that_is_not_proven_forbids_the_opening(self):
        env = WreckEnv(ON_LAND, position=self.PLACE)
        env.offers = set()
        del env.fluids.cells[(96, 66, 100)]
        self.ends(env, "blocked", "air_unproven")
        self.assertNotIn("open", env.names())

    def test_the_hands_are_emptied_first(self):
        env = WreckEnv(ON_LAND, position=self.PLACE)
        env.hands = False
        self.ends(env, "succeeded", "looted")
        self.assertLess(env.names().index("select_hotbar"), env.names().index("open"))

    def test_a_gain_that_the_inventory_does_not_show_is_uncertain(self):
        env = WreckEnv(ON_LAND, position=self.PLACE)
        env.script = {"transfer_exact": [Outcome("confirmed")]}
        self.ends(env, "uncertain", "gain_unproven")


class BreathGoalTests(GoalCase):
    def test_an_effect_already_long_enough_needs_no_potion(self):
        env = WreckEnv(SUNKEN)
        env.effect = 150.0
        self.ends(env, "succeeded", "looted")
        self.assertEqual(env.names()[2:-1], ["read_effects", "enter_water", "loot_submerged", "leave_water"])

    def test_a_potion_is_drunk_once_then_the_hands_are_emptied(self):
        env = WreckEnv(SUNKEN)
        propose = env.propose

        def drink(name, args):
            if name == "drink_potion":
                env.effect, env.hands = 180.0, False
            return propose(name, args)
        env.propose = drink
        self.ends(env, "succeeded", "looted")
        self.assertEqual(env.names()[2:7], ["read_effects", "hold_item", "scan_area", "drink_potion",
                                            "select_hotbar"])
        self.assertGreater(env.log[4][1]["targets"][0][1], 70)

    def test_a_refused_look_at_the_sky_does_not_forbid_drinking(self):
        env = WreckEnv(SUNKEN)
        env.script = {"scan_area": [None, Outcome("refused", "regard refusé", "precondition")],
                      "drink_potion": [Outcome("refused", "motif", "precondition")]}
        self.ends(env, "blocked", "submerged_needs_breathing")
        self.assertIn("drink_potion", env.names())

    def test_with_the_ordinary_air_alone_the_water_is_never_entered(self):
        env = WreckEnv(SUNKEN)
        env.script = {"hold_item": [Outcome("refused", "aucune potion", "precondition")]}
        self.ends(env, "blocked", "submerged_needs_breathing")
        self.assertFalse({"enter_water", "loot_submerged", "open"} & set(env.names()))

    def test_without_the_time_to_come_back_the_water_is_never_entered(self):
        env = WreckEnv(SUNKEN)
        env.effect = 150.0
        self.ends(env, "blocked", "budget_exhausted", seconds=100)
        self.assertNotIn("enter_water", env.names())

    def test_a_failed_trip_leads_ashore_with_its_reason(self):
        env = WreckEnv(SUNKEN)
        env.effect = 150.0
        env.script = {"loot_submerged": [missed("menu_time", chest={"count": 0, "menu": "closed", "click": None})]}
        self.ends(env, "blocked", "menu_time")
        self.assertEqual(env.names()[-1], "leave_water")


class SearchTests(GoalCase):
    def test_an_unauthorised_chest_is_told_and_never_visited(self):
        env = WreckEnv(SUNKEN, declared=((90, 65, 90),))
        env.effect = 150.0
        found = self.ends(env, "blocked", "chest_not_authorized")
        self.assertEqual(found.evidence["chests_refused"], [{"at": list(SUNKEN), "reason": "chest_not_authorized"}])
        self.assertEqual(env.names(), ["scan_area"])

    def test_without_a_known_structure_nothing_is_found(self):
        env = WreckEnv(SUNKEN, ship=dict(list(SHIP.items())[:4]))
        env.walk_offered = lambda: False
        found = self.ends(env, "blocked", "not_found")
        self.assertIsNone(found.evidence["structure"])

    def test_a_structure_barely_seen_is_looked_at_more_closely_before_going_elsewhere(self):
        chest = (103, 63, 100)
        env = WreckEnv(chest)
        del env.terrain.cells[101, 65, 100]  # rien ne cache le coffre depuis la berge
        env.effect, first, whole = 150.0, dict(list(SHIP.items())[:1]), env.propose

        def propose(name, args):
            if name != "scan_area":
                return whole(name, args)
            env.log.append((name, args))
            env.clock += 2.0
            for cell, block in (SHIP | {chest: CHEST_ID} if "targets" in args else first).items():
                env.terrain.placed(cell, block, 2.0)
            return Outcome("confirmed", data={})
        env.propose = propose
        self.ends(env, "succeeded", "looted")
        self.assertEqual(env.names()[:2], ["scan_area", "scan_area"])
        targets = [tuple(cell) for cell in env.log[1][1]["targets"]]
        self.assertEqual(targets[0], chest)  # coffre déclaré d'abord
        self.assertLessEqual(len(targets), 16)

    def test_a_closer_look_that_shows_nothing_new_is_not_repeated(self):
        env = WreckEnv(SUNKEN, ship=dict(list(SHIP.items())[:1]))
        env.walk_offered = lambda: False
        self.ends(env, "blocked", "not_found")
        self.assertLessEqual(env.names().count("scan_area"), 2)

    def test_the_goal_is_validated_without_any_reading(self):
        config = SimpleNamespace(zone=ZONE, chests=(SUNKEN,))
        self.assertEqual(parse_wreck_goal(GOAL_DICT, config).seconds, 300)
        for bad in ({"quantity": 0}, {"structure": "monument"}, {"seconds": 5}, {"at": [1, 2, 3]}, {"item": None}):
            with self.subTest(bad), self.assertRaises(Uncertain):
                parse_wreck_goal({**GOAL_DICT, **bad}, config)
        env = WreckEnv(SUNKEN, declared=())
        self.assertEqual((run_goal(env, GOAL_DICT).reason, env.log), ("invalid_goal", []))


class ManagerTests(Fixture, unittest.TestCase):
    def test_the_manager_cannot_ask_for_it(self):
        self.assertNotIn("loot_wreck", GOAL["properties"]["kind"]["enum"])
        self.assertNotIn("loot_wreck", GOAL_KINDS)
        config = find_config()
        with self.assertRaises(Uncertain):
            parse_goal(GOAL_DICT, config)
        for kind in ("json", "mcp"):
            with self.subTest(kind):
                self.database = self.database.with_name(f"{kind}.sqlite3")
                rig = self.rig(sim=FindSimulation(config, self.clock), config=config)
                replies = self.serve(rig, [delegate(goal=GOAL_DICT)], kind)
                self.assertIsNone(replies[0].value)
                self.assertEqual(rig.sim.executed, [])


if __name__ == "__main__":
    unittest.main()
