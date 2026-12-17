"""Lot E8.5 lot 1 : exécuteur de buts (``minecraftia.goals``), **en simulation** : monde, coffre, établi et four en
mémoire derrière l'interface ``GoalEnv`` ; aucune entrée, aucune fenêtre Minecraft, aucun modèle."""

import json
import sys
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import recipe_fixtures as rf
from minecraftia import goals
from minecraftia.engine import Stopped
from minecraftia.goals import Inventory, Outcome, run_goal
from minecraftia.recipes import RecipeBook
from minecraftia.state import Uncertain

CHEST, TABLE, FURNACE, DEPOT = (102, 65, 100), (104, 65, 100), (106, 65, 100), (108, 65, 100)
IRON, HOPPER = "minecraft:iron_ingot", "minecraft:hopper"
RAW, COAL, OAK, BIRCH = "minecraft:raw_iron", "minecraft:coal", "minecraft:oak_log", "minecraft:birch_log"
VERSION = "1.20.6"
POSITION = (104.5, 65.0, 100.5)


def book():
    result = RecipeBook()
    for name, document in rf.vanilla_files().items():
        result.add_member(name, json.dumps(document).encode())
    return result


def cells(*stacks, size=27):
    contents = [None] * size
    for index, stack in enumerate(stacks):
        contents[index] = stack
    return contents


class SimEnv:
    """``GoalEnv`` simulé : un joueur (36 cases), deux coffres, un établi, un four et une horloge. ``fail`` : table
    ``{(nom, n-ième appel): Outcome}`` d'échecs injectés ; ``log`` : tous les pas proposés, dans l'ordre."""

    def __init__(self, *, chest=None, depot=None, player=None, day=None, fail=None, cook_ticks=200, modify=False):
        self.config = SimpleNamespace(chests=[CHEST, DEPOT], crafting_tables=[TABLE], furnaces=[FURNACE])
        self.book, self.version = book(), VERSION
        self.contents = {CHEST: cells(*(chest or ())), DEPOT: cells(*(depot or ()))}
        self.player = cells(*(player or ()), size=36)
        self.screen, self.station, self.aim = "jeu", None, None
        self.clock, self.fail, self.counts, self.log = 1000.0, dict(fail or {}), Counter(), []
        self.day_estimate, self.cook_ticks, self.modify = day, cook_ticks, modify
        self.furnace = None  # {"item", "count", "fuel", "end"}
        self.waited = 0.0
        self.cursor_empty, self.menu_override = True, None  # curseur de l'inventaire ; menu d'un autre type (pause…)

    def leave_open(self, kind, block):
        """État de départ : un menu resté ouvert (arrêt d'urgence d'un essai précédent)."""
        self.screen, self.station = "coffre" if kind == "chest" else "autre", (kind, block)
        return self

    # -- interface GoalEnv ---------------------------------------------------------------------------------

    @property
    def opened(self):
        return None if self.screen == "jeu" else (self.station[0], self.station[1])

    def now(self):
        return self.clock

    def day(self):
        return self.day_estimate

    def wait(self, seconds):
        self.clock += seconds
        self.waited += seconds

    def observe(self):
        kind = None if self.aim is None else self.aim[0]
        menu = None if self.screen == "jeu" else {"chest": "chest", "crafting_table": "crafting",
                                                  "furnace": "furnace"}[self.station[0]]
        reading = SimpleNamespace(screen=self.screen, position=POSITION,
                                  target=None if self.aim is None else self.aim[1])
        open_chest = self.station[1] if self.station and self.station[0] == "chest" else None
        return SimpleNamespace(reading=reading, target_type=kind, open_chest=open_chest,
                               menu_kind=self.menu_override or menu, cursor_empty=self.cursor_empty)

    def inventory(self):
        kind, block = self.station
        container = tuple(self.contents[block]) if kind == "chest" else ()
        return Inventory(kind, container, tuple(self.player))

    def query(self, name):
        self.log.append((name, {}))
        job = self.furnace
        if job is None:
            return Outcome("info", data={"status": "refused", "reason": "no_job"})
        if self.modify:
            return Outcome("info", data={"status": "modified", "reason": "input_changed",
                                         "data": {"state": {"reason": "input_changed"}}})
        left = max(0.0, job["end"] - self.clock)
        phase = "cooking" if left > 0 else "complete"
        return Outcome("info", data={"status": phase, "data": {"state": {"remaining_seconds": left}}})

    def propose(self, name, args):
        self.log.append((name, args))
        self.counts[name] += 1
        injected = self.fail.get((name, self.counts[name]))
        if injected is not None:
            return injected
        return getattr(self, f"do_{name}")(args)

    # -- capacités ----------------------------------------------------------------------------------------

    def refuse(self, reason, code="precondition"):
        return Outcome("refused", reason, code)

    def done(self, **data):
        return Outcome("confirmed", data={"batch": {"status": "done", "data": data}} if data else {})

    def do_target(self, args):
        block = tuple(args["target"])
        self.aim = ({CHEST: "chest", DEPOT: "chest", TABLE: "crafting_table", FURNACE: "furnace"}[block], block)
        return self.done()

    do_navigate = do_target

    def do_open(self, args):
        if self.screen != "jeu" or self.aim is None:
            return self.refuse("Rien à ouvrir.")
        self.screen, self.station = "autre" if self.aim[0] != "chest" else "coffre", self.aim
        return self.done()

    def do_close(self, args):
        self.screen, self.station, self.aim = "jeu", None, None
        return self.done()

    def do_transfer_exact(self, args):
        if self.station[0] != "chest":
            return self.refuse("Pas un coffre.")
        chest = self.contents[self.station[1]]
        source, target = (chest, self.player) if args["direction"] == "take" else (self.player, chest)
        for index, cell in enumerate(source):
            if cell and cell == (args["item"], args["quantity"]):
                free = next((i for i, c in enumerate(target) if c is None), None)
                if free is None:
                    return self.refuse("Pas de place.")
                target[free], source[index] = cell, None
                return self.done()
        return self.refuse("Aucune pile entière de cette quantité.", "transfer_not_whole_stack")

    def stock(self):
        total = Counter()
        for cell in self.player:
            if cell:
                total[cell[0]] += cell[1]
        return total

    def remove(self, item, count):
        for index, cell in enumerate(self.player):
            if cell and cell[0] == item and count:
                take = min(count, cell[1])
                count -= take
                self.player[index] = (item, cell[1] - take) if cell[1] > take else None
        assert count == 0, "stock insuffisant dans la simulation"

    def add(self, item, count):
        for index, cell in enumerate(self.player):
            if cell is None:
                self.player[index] = (item, count)
                return
        raise AssertionError("inventaire plein")

    def do_craft(self, args):
        recipe = self.book.recipes[args["recipe"]]
        times = args["times"]
        for ingredient, per in recipe.requirements():
            options = self.book.alternatives(ingredient)
            have = self.stock()
            wanted = [o for o in args.get("prefer", ()) if o in options and have[o] >= per * times] or \
                     [o for o in options if have[o] >= per * times]
            if not wanted:
                return Outcome("refused", "matériaux absents", "precondition", {"batch": {"reason": "absent"}})
            self.remove(wanted[0], per * times)
        self.add(recipe.result, recipe.result_count * times)
        return self.done(crafted=times)

    def do_smelt(self, args):
        self.remove(args["item"], args["quantity"])
        self.remove(args["fuel"], 1)
        self.furnace = {"item": args["item"], "count": args["quantity"], "fuel": args["fuel"],
                        "end": self.clock + args["quantity"] * self.cook_ticks / 20}
        return Outcome("confirmed", data={"batch": {"status": "in_progress", "data": {}}})

    def do_collect(self, args):
        count = self.furnace["count"]
        self.add("minecraft:iron_ingot", count)
        self.furnace = None
        return self.done(collected=count)


def crafted(env):
    return env.stock()


class LearnedSizesTests(unittest.TestCase):
    """Place des piles à prendre avec les tailles de pile apprises (décision du 2026-12-17)."""

    ITEM = "mymod:gear"

    def player(self, free):
        return Inventory("chest", (), tuple([None] * free + [("minecraft:dirt", 64)] * (36 - free)))

    def test_without_knowledge_the_rule_is_one_free_cell_per_taken_stack(self):
        takes = ((self.ITEM, 10), (self.ITEM, 5))
        self.assertFalse(goals._room(takes, self.player(1), VERSION))
        self.assertTrue(goals._room(takes, self.player(2), VERSION))

    def test_a_proven_maximum_lets_the_stacks_share_a_cell(self):
        from minecraftia.stack_sizes import StackKnowledge
        takes = ((self.ITEM, 10), (self.ITEM, 5))
        stacks = StackKnowledge()
        self.assertFalse(goals._room(takes, self.player(1), VERSION, stacks))  # borne basse 10 seulement : 15 > 10
        self.assertEqual(stacks.lower(self.ITEM, VERSION), 10)  # les piles lues minorent la taille, rien de plus
        stacks.observe_change(VERSION, [None] * 3, [(self.ITEM, 64), (self.ITEM, 2), None])
        self.assertTrue(goals._room(takes, self.player(1), VERSION, stacks))

    def test_a_hypothetical_size_never_refuses_a_smelt_goal_in_advance(self):
        from minecraftia.stack_sizes import StackKnowledge
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)])
        env.stacks = StackKnowledge()
        report = run_goal(env, {"kind": "smelt", "item": RAW, "quantity": 8, "source": list(CHEST),
                                "destination": "player"})
        self.assertNotEqual(report.reason, "room_insufficient", report)


class ParsingTests(unittest.TestCase):
    def setUp(self):
        self.config = SimEnv().config

    def test_a_goal_names_only_declared_blocks(self):
        goal = goals.parse_goal({"kind": "craft", "item": "hopper", "quantity": 5, "source": list(CHEST)}, self.config)
        self.assertEqual((goal.item, goal.table, goal.source), (HOPPER, TABLE, CHEST))
        for bad in ({"kind": "craft", "item": "hopper", "quantity": 5, "source": [1, 2, 3]},
                    {"kind": "craft", "item": "hopper", "quantity": 0},
                    {"kind": "craft", "item": "hopper", "quantity": 1, "extra": 1},
                    {"kind": "smelt", "item": RAW, "source": list(CHEST), "destination": [9, 9, 9]},
                    {"kind": "smelt", "item": RAW, "destination": "player"},
                    {"kind": "smelt", "item": RAW, "quantity": 65, "source": list(CHEST), "destination": "player"},
                    {"kind": "mine", "item": "stone"}):
            with self.assertRaises(Uncertain, msg=bad):
                goals.parse_goal(bad, self.config)

    def test_an_invalid_goal_is_reported_without_any_read(self):
        env = SimEnv()
        report = run_goal(env, {"kind": "craft", "item": "hopper", "quantity": 1, "source": [1, 2, 3]})
        self.assertEqual((report.status, report.reason, report.actions_used), ("blocked", "invalid_goal", 0))
        self.assertEqual(env.log, [])

    def test_stack_helpers_move_whole_stacks_only(self):
        self.assertEqual(goals.pick_stacks([5, 25, 64], 20), (25,))
        self.assertEqual(goals.pick_stacks([10, 20, 30], 45), (30, 20))
        self.assertIsNone(goals.pick_stacks([10, 20], 40))
        self.assertEqual(goals.subset_sum([8, 5, 3], 11), (8, 3))
        self.assertIsNone(goals.subset_sum([8, 5], 7))


class CraftGoalTests(unittest.TestCase):
    GOAL = {"kind": "craft", "item": HOPPER, "quantity": 5, "source": list(CHEST)}

    def test_five_hoppers_from_a_chest_descend_the_bill_of_materials_for_what_is_missing(self):
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)])
        report = run_goal(env, self.GOAL)
        self.assertEqual((report.status, report.reason), ("succeeded", "goal_reached"), report.to_dict())
        self.assertEqual(env.stock()[HOPPER], 5)
        self.assertEqual(report.produced, ({"item": HOPPER, "count": 5},))
        names = [name for name, _ in env.log]
        self.assertEqual(names[:5], ["target", "open", "transfer_exact", "transfer_exact", "close"])
        crafts = [args for name, args in env.log if name == "craft"]
        self.assertEqual([(c["item"], c["times"]) for c in crafts],
                         [("minecraft:oak_planks", 10), ("minecraft:chest", 5), (HOPPER, 5)])
        self.assertEqual(report.actions_used, sum(1 for name, _ in env.log if name not in ("smelt_status",)))
        self.assertEqual(env.screen, "jeu")

    def test_stock_already_in_the_inventory_is_not_taken_again(self):
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)], player=[(HOPPER, 3)])
        report = run_goal(env, {**self.GOAL, "quantity": 3})
        self.assertEqual(report.status, "succeeded", report.to_dict())
        self.assertEqual([name for name, _ in env.log if name == "craft"], [])
        self.assertEqual(report.produced, ())

    def test_an_empty_chest_blocks_with_the_missing_items(self):
        env = SimEnv(chest=[])
        report = run_goal(env, self.GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "missing_materials"))
        self.assertEqual(dict((m["item"], m["count"]) for m in report.missing)[IRON], 25)
        self.assertNotIn("craft", [name for name, _ in env.log])
        self.assertNotIn("transfer_exact", [name for name, _ in env.log])

    def test_two_usable_wood_species_expose_a_choice_and_the_goal_is_refused(self):
        env = SimEnv(chest=[(IRON, 25), (OAK, 10), (BIRCH, 10)])
        report = run_goal(env, self.GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "choice_unqualified"))
        options = report.evidence["choices"][0]["options"]
        self.assertEqual(options, ["minecraft:birch_planks", "minecraft:oak_planks"])
        self.assertNotIn("transfer_exact", [name for name, _ in env.log])

    def test_insufficient_room_blocks_before_any_move(self):
        full = [("minecraft:dirt", 64)] * 36
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)], player=full)
        report = run_goal(env, self.GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "room_insufficient"))
        self.assertNotIn("transfer_exact", [name for name, _ in env.log])

    def test_an_unread_cell_stops_instead_of_guessing(self):
        env = SimEnv(chest=[(IRON, 10)])
        env.contents[CHEST][5] = False
        report = run_goal(env, self.GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "inventory_unreadable"))

    def test_an_engine_refusal_midway_stops_without_resending(self):
        refusal = Outcome("refused", "Le curseur n'est pas vide.", "precondition")
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)], fail={("craft", 2): refusal})
        report = run_goal(env, self.GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "engine_refused"))
        self.assertEqual(report.evidence["step"], "craft")
        self.assertEqual(env.counts["craft"], 2)  # un seul essai du second pas, jamais renvoyé
        self.assertEqual(env.screen, "jeu")  # le but bloqué ferme lui-même l'établi resté ouvert (``close_on_block``)
        self.assertEqual(env.counts["close"], 2)  # source fermée, puis établi fermé au blocage
        self.assertEqual(report.evidence["close_on_block"], {"status": "closed", "menu": "crafting"})

    def test_an_uncertain_effect_stops_the_goal_as_uncertain(self):
        unsure = Outcome("uncertain", "effet non prouvé", "effect_unverified", {"batch": {"reason": "unresolved"}})
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)], fail={("transfer_exact", 1): unsure})
        report = run_goal(env, self.GOAL)
        self.assertEqual((report.status, report.reason), ("uncertain", "effect_unverified"))
        self.assertEqual(env.counts["transfer_exact"], 1)

    def test_an_emergency_stop_is_reported_blocked(self):
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)],
                     fail={("open", 1): Outcome("refused", "arrêt", "stopped")})
        report = run_goal(env, self.GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "stopped"))

    def test_a_stop_raised_while_reading_ends_the_goal(self):
        env = SimEnv(chest=[])

        def stopped():
            raise Stopped("F8")

        env.observe = stopped
        report = run_goal(env, self.GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "stopped"))

    def test_the_action_budget_bounds_the_goal(self):
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)])
        report = run_goal(env, self.GOAL, max_actions=3)
        self.assertEqual((report.status, report.reason, report.actions_used),
                         ("blocked", "actions_budget_exhausted", 4))  # 3 pas + l'action réservée à la fermeture

    def test_the_wall_clock_budget_bounds_the_goal(self):
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)])
        ticks = iter(range(0, 100000, 400))
        env.now = lambda: float(next(ticks))
        report = run_goal(env, self.GOAL, max_seconds=500)
        self.assertEqual((report.status, report.reason), ("blocked", "wall_budget_exhausted"))

    def test_a_night_that_cannot_be_avoided_is_a_choice(self):
        from minecraftia.day_clock import DayEstimate
        late = DayEstimate(True, "test", 0.0, 12900.0, 12900.0)
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)], day=late)
        report = run_goal(env, self.GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "choice_unqualified"))
        self.assertEqual(report.evidence["choices"][0]["kind"], "sleep_or_continue")

    def test_without_a_source_the_table_inventory_decides(self):
        env = SimEnv(player=[(IRON, 5), ("minecraft:chest", 1)])
        report = run_goal(env, {"kind": "craft", "item": HOPPER, "quantity": 1})
        self.assertEqual((report.status, report.reason), ("succeeded", "goal_reached"), report.to_dict())
        self.assertEqual(env.stock()[HOPPER], 1)


class SmeltGoalTests(unittest.TestCase):
    GOAL = {"kind": "smelt", "item": RAW, "quantity": 8, "source": list(CHEST), "destination": "player"}

    def test_eight_raw_iron_are_smelted_with_coal_from_chest_to_player(self):
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)])
        report = run_goal(env, self.GOAL, poll=10)
        self.assertEqual((report.status, report.reason), ("succeeded", "goal_reached"), report.to_dict())
        self.assertEqual(env.stock()[IRON], 8)
        self.assertEqual(report.produced, ({"item": IRON, "count": 8},))
        smelt = [args for name, args in env.log if name == "smelt"]
        self.assertEqual(smelt, [{"item": RAW, "quantity": 8, "fuel": COAL}])
        self.assertEqual(report.evidence["waits"], 8)  # 80 s de cuisson lus par tranches de 10 s, sans entrée
        self.assertGreaterEqual(env.waited, 80)
        names = [name for name, _ in env.log]
        self.assertLess(names.index("smelt"), names.index("collect"))
        self.assertEqual(names[-1], "close")

    def test_the_product_can_be_named_instead_of_the_raw_item(self):
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)])
        report = run_goal(env, {**self.GOAL, "item": IRON, "quantity": 8})
        self.assertEqual(report.status, "succeeded", report.to_dict())

    def test_the_product_goes_to_a_declared_chest(self):
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)])
        report = run_goal(env, {**self.GOAL, "destination": list(DEPOT)})
        self.assertEqual(report.status, "succeeded", report.to_dict())
        self.assertEqual(env.contents[DEPOT][0], (IRON, 8))
        self.assertEqual(env.stock()[IRON], 0)

    def test_an_empty_chest_blocks_with_the_missing_items(self):
        env = SimEnv(chest=[(COAL, 5)])
        report = run_goal(env, self.GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "missing_materials"))
        self.assertEqual(report.missing, ({"item": RAW, "count": 8},))
        self.assertNotIn("smelt", [name for name, _ in env.log])

    def test_missing_fuel_is_named(self):
        env = SimEnv(chest=[(RAW, 8)])
        report = run_goal(env, self.GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "missing_fuel"))
        self.assertEqual(report.missing[0]["item"], COAL)

    def test_two_covering_fuels_expose_a_choice(self):
        env = SimEnv(chest=[(RAW, 8), (COAL, 5), ("minecraft:charcoal", 5)])
        report = run_goal(env, self.GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "choice_unqualified"))
        self.assertEqual(report.evidence["choices"][0]["kind"], "fuel")

    def test_insufficient_room_for_the_taken_stacks_blocks(self):
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)], player=[("minecraft:dirt", 64)] * 36)
        report = run_goal(env, self.GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "room_insufficient"))
        self.assertNotIn("transfer_exact", [name for name, _ in env.log])

    def test_a_furnace_modified_from_outside_is_never_collected_blindly(self):
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)], modify=True)
        report = run_goal(env, self.GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "furnace_modified"))
        self.assertNotIn("collect", [name for name, _ in env.log])

    def test_an_unreadable_furnace_ends_uncertain_after_three_reads(self):
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)])
        env.query = lambda name: Outcome("info", data={"status": "unreadable", "reason": "read_failed"})
        report = run_goal(env, self.GOAL)
        self.assertEqual((report.status, report.reason), ("uncertain", "furnace_unreadable"))
        self.assertNotIn("collect", [name for name, _ in env.log])

    def test_an_engine_refusal_while_starting_the_smelt_does_not_resend(self):
        refusal = Outcome("refused", "Le four n'est pas ouvert.", "precondition", {"batch": {"reason": "no_furnace"}})
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)], fail={("smelt", 1): refusal})
        report = run_goal(env, self.GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "no_furnace"))
        self.assertEqual(env.counts["smelt"], 1)

    def test_a_partial_collect_is_reported_blocked_with_what_was_produced(self):
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)])

        def partial(args):
            env.add(IRON, 5)
            env.furnace = None
            return Outcome("confirmed", data={"batch": {"status": "partial", "reason": "output_left",
                                                        "data": {"collected": 5, "anomaly": "output_left"}}})

        env.do_collect = partial
        report = run_goal(env, self.GOAL)
        self.assertEqual((report.status, report.reason), ("blocked", "smelt_incomplete:output_left"))
        self.assertEqual(report.produced, ({"item": IRON, "count": 5},))

    def test_a_goal_never_exceeds_one_pass(self):
        env = SimEnv(chest=[(RAW, 64), (RAW, 10), (COAL, 10)])
        report = run_goal(env, {**self.GOAL, "quantity": None})
        self.assertEqual(report.status, "succeeded", report.to_dict())
        self.assertEqual(env.stock()[IRON], 64)


class LeftoverMenuTests(unittest.TestCase):
    """Un menu resté ouvert au démarrage d'un but est fermé par le moteur (un ``close`` borné), sinon refus sans
    entrée."""

    SMELT = {"kind": "smelt", "item": RAW, "quantity": 8, "source": list(CHEST), "destination": "player"}
    CRAFT = {"kind": "craft", "item": "hopper", "quantity": 5, "source": list(CHEST)}

    def test_a_new_smelt_goal_closes_a_furnace_left_open_then_succeeds(self):
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)]).leave_open("furnace", FURNACE)
        report = run_goal(env, self.SMELT)
        self.assertEqual(report.status, "succeeded", report.to_dict())
        self.assertEqual(env.log[0][0], "close")
        self.assertEqual(env.counts["smelt"], 1)
        self.assertEqual(env.stock()[IRON], 8)
        self.assertEqual(report.actions_used, sum(env.counts.values()))
        self.assertIn("leftover_menu", [step["name"] for step in report.evidence["steps"]])

    def test_a_new_craft_goal_closes_a_chest_left_open(self):
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)]).leave_open("chest", CHEST)
        report = run_goal(env, self.CRAFT)
        self.assertEqual(report.status, "succeeded", report.to_dict())
        self.assertEqual([name for name, _ in env.log][:2], ["close", "target"])

    def test_the_player_inventory_left_open_is_closed(self):
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)]).leave_open("furnace", FURNACE)
        env.menu_override = "inventory"
        env.do_close = lambda args: (setattr(env, "menu_override", None), SimEnv.do_close(env, args))[1]
        report = run_goal(env, self.SMELT)
        self.assertEqual(report.status, "succeeded", report.to_dict())
        self.assertEqual(env.log[0][0], "close")

    def test_a_start_refused_off_origin_after_the_close_is_blocked_not_at_origin_without_any_move(self):
        from minecraftia.engine import NotAtOrigin
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)]).leave_open("furnace", FURNACE)
        real = env.observe

        def observe():
            if env.screen == "jeu":  # lecture neuve en vue de jeu : le moteur refuse le démarrage hors de l'origine
                raise NotAtOrigin("hors origine")
            return real()

        env.observe = observe
        report = run_goal(env, self.SMELT)
        self.assertEqual((report.status, report.reason), ("blocked", "not_at_origin"))
        self.assertEqual([name for name, _ in env.log], ["close"])
        self.assertNotIn("close_on_block", report.evidence)

    def test_a_carried_stack_refuses_the_goal_without_any_input(self):
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)]).leave_open("furnace", FURNACE)
        env.cursor_empty = False
        report = run_goal(env, self.SMELT)
        self.assertEqual((report.status, report.reason), ("blocked", "carried_stack"))
        self.assertEqual((env.log, report.actions_used), ([], 0))

    def test_an_unknown_or_pause_menu_is_refused_without_any_input(self):
        for menu in ("pause", "other_screen", None):
            with self.subTest(menu=menu):
                env = SimEnv(chest=[(RAW, 8), (COAL, 5)]).leave_open("furnace", FURNACE)
                env.menu_override = menu or "inconnu"
                report = run_goal(env, self.SMELT)
                self.assertEqual((report.status, report.reason), ("blocked", "unexpected_screen"))
                self.assertEqual((env.log, report.actions_used), ([], 0))

    def test_a_failed_close_proof_ends_uncertain_without_a_second_attempt(self):
        unproven = Outcome("uncertain", "Aucune observation distincte.", "",
                           {"batch": {"reason": "close_unproven"}})
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)], fail={("close", 1): unproven}).leave_open("furnace", FURNACE)
        report = run_goal(env, self.SMELT)
        self.assertEqual((report.status, report.reason), ("uncertain", "effect_unverified"))
        self.assertEqual(env.counts["close"], 1)
        self.assertEqual(len(env.log), 1)

    def test_a_refused_close_blocks_without_a_second_attempt(self):
        refusal = Outcome("refused", "La fermeture exige un curseur vide.", "precondition")
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)], fail={("close", 1): refusal}).leave_open("furnace", FURNACE)
        report = run_goal(env, self.SMELT)
        self.assertEqual((report.status, report.reason), ("blocked", "engine_refused"))
        self.assertEqual(env.counts["close"], 1)

    def test_the_closing_counts_in_the_action_budget(self):
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)]).leave_open("furnace", FURNACE)
        report = run_goal(env, self.SMELT, max_actions=1)
        self.assertEqual((report.status, report.reason), ("blocked", "actions_budget_exhausted"))
        self.assertEqual([name for name, _ in env.log], ["close"])
        self.assertEqual(report.actions_used, 1)


class CloseOnBlockTests(unittest.TestCase):
    """Un but ``blocked`` qui laisse un menu connu ouvert le ferme par un seul ``close`` (motif d'origine conservé) ;
    jamais après un arrêt, une perte de focus, un effet incertain ou un délai mural épuisé."""

    SMELT = {"kind": "smelt", "item": RAW, "quantity": 8, "source": list(CHEST), "destination": "player"}
    CRAFT = {"kind": "craft", "item": "hopper", "quantity": 5, "source": list(CHEST)}

    def night(self):
        from minecraftia.day_clock import DayEstimate
        return DayEstimate(True, "test", 0.0, 12900.0, 12900.0)

    def test_a_choice_unqualified_block_closes_the_chest(self):
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)], day=self.night())
        report = run_goal(env, self.SMELT)
        self.assertEqual((report.status, report.reason), ("blocked", "choice_unqualified"))
        self.assertEqual(report.evidence["phase"], "inspect_source")
        self.assertEqual(env.screen, "jeu")
        self.assertEqual(env.counts["close"], 1)
        self.assertEqual(report.evidence["close_on_block"], {"status": "closed", "menu": "chest"})
        self.assertNotIn("menu_left_open", report.evidence)
        self.assertEqual(report.actions_used, sum(env.counts.values()))
        self.assertIn("close_on_block", [step["name"] for step in report.evidence["steps"]])

    def test_a_blocked_goal_with_the_table_open_closes_it(self):
        refusal = Outcome("refused", "matériaux absents", "precondition")
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)], fail={("craft", 1): refusal})
        report = run_goal(env, self.CRAFT)
        self.assertEqual((report.status, report.reason), ("blocked", "engine_refused"))
        self.assertEqual((env.screen, env.counts["close"]), ("jeu", 2))  # source fermée, puis établi fermé au blocage
        self.assertEqual(report.evidence["close_on_block"]["menu"], "crafting")

    def test_a_blocked_goal_with_the_furnace_open_closes_it(self):
        refusal = Outcome("refused", "refus", "precondition")
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)], fail={("smelt", 1): refusal})
        report = run_goal(env, self.SMELT)
        self.assertEqual((report.status, report.reason), ("blocked", "engine_refused"))
        self.assertEqual(report.evidence["step"], "smelt")
        self.assertEqual((env.screen, report.evidence["close_on_block"]["menu"]), ("jeu", "furnace"))

    def test_an_emergency_stop_or_lost_focus_sends_no_input(self):
        for code in ("stopped", "focus_lost"):
            with self.subTest(code=code):
                env = SimEnv(chest=[(RAW, 8), (COAL, 5)], fail={("transfer_exact", 1): Outcome("refused", "x", code)})
                report = run_goal(env, self.SMELT)
                self.assertEqual((report.status, report.reason), ("blocked", code))
                self.assertEqual(env.counts["close"], 0)
                self.assertEqual(env.screen, "coffre")
                self.assertNotIn("close_on_block", report.evidence)

    def test_an_uncertain_end_sends_no_input(self):
        unsure = Outcome("uncertain", "effet non prouvé", "effect_unverified", {"batch": {"reason": "unresolved"}})
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)], fail={("transfer_exact", 1): unsure})
        report = run_goal(env, self.SMELT)
        self.assertEqual(report.status, "uncertain")
        self.assertEqual(env.counts["close"], 0)

    def test_the_wall_budget_sends_no_input(self):
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)])
        ticks = iter(range(0, 100000, 400))
        env.now = lambda: float(next(ticks))
        report = run_goal(env, self.CRAFT, max_seconds=500)
        self.assertEqual(report.reason, "wall_budget_exhausted")
        self.assertEqual(env.counts["close"], 0)

    def test_an_unreadable_state_sends_no_input(self):
        env = SimEnv(chest=[(IRON, 10)])
        env.contents[CHEST][5] = False
        report = run_goal(env, self.CRAFT)
        self.assertEqual(report.reason, "inventory_unreadable")
        self.assertEqual(env.counts["close"], 1)  # menu de coffre lu et connu : fermé

        env = SimEnv(chest=[(IRON, 10)])
        real_observe, real_inventory, read = env.observe, env.inventory, []

        def inventory():
            read.append(1)
            return real_inventory()

        def flaky():
            if read:  # la lecture neuve du blocage échoue
                raise Uncertain("illisible")
            return real_observe()

        env.observe, env.inventory = flaky, inventory
        env.contents[CHEST][5] = False
        report = run_goal(env, self.CRAFT)
        self.assertEqual((report.status, env.counts["close"]), ("blocked", 0))
        self.assertEqual(report.evidence["close_on_block"], {"status": "skipped", "reason": "observation_unavailable"})

    def test_a_carried_stack_prevents_the_close_and_is_reported(self):
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)], day=self.night())
        env.cursor_empty = False
        report = run_goal(env, self.SMELT)
        self.assertEqual((report.status, report.reason), ("blocked", "choice_unqualified"))
        self.assertEqual(env.counts["close"], 0)
        self.assertEqual(report.evidence["menu_left_open"], {"menu": "chest", "reason": "carried_stack"})

    def test_a_failed_close_proof_ends_uncertain_without_a_second_attempt(self):
        unproven = Outcome("uncertain", "Aucune observation distincte.", "",
                           {"batch": {"reason": "close_unproven"}})
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)], day=self.night(), fail={("close", 1): unproven})
        report = run_goal(env, self.SMELT)
        self.assertEqual((report.status, report.reason), ("uncertain", "effect_unverified"))
        self.assertEqual(report.evidence["blocked_reason"], "choice_unqualified")
        self.assertEqual(report.evidence["close_on_block"]["status"], "unverified")
        self.assertEqual(env.counts["close"], 1)

    def test_a_refused_close_stays_blocked_and_names_the_open_menu(self):
        refusal = Outcome("refused", "refus", "precondition")
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)], day=self.night(), fail={("close", 1): refusal})
        report = run_goal(env, self.SMELT)
        self.assertEqual((report.status, report.reason), ("blocked", "choice_unqualified"))
        self.assertEqual(report.evidence["menu_left_open"], {"menu": "chest", "reason": "close_refused"})
        self.assertEqual(report.evidence["close_on_block"]["status"], "refused")
        self.assertEqual(env.counts["close"], 1)

    def test_a_close_that_failed_by_itself_is_not_retried(self):
        refusal = Outcome("refused", "refus", "precondition")
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)], fail={("close", 1): refusal})
        report = run_goal(env, self.CRAFT)
        self.assertEqual(report.evidence["step"], "close")
        self.assertEqual(env.counts["close"], 1)

    def test_the_action_budget_still_allows_the_closing(self):
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)])
        report = run_goal(env, self.CRAFT, max_actions=3)
        self.assertEqual((report.status, report.reason), ("blocked", "actions_budget_exhausted"))
        self.assertEqual(report.actions_used, 4)  # 3 pas du but + 1 action réservée à la fermeture
        self.assertEqual((env.screen, env.counts["close"]), ("jeu", 1))

    def test_a_block_in_the_game_view_adds_no_action(self):
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)])
        env.config.chests = [DEPOT]  # source non déclarée : but invalide, aucune lecture
        report = run_goal(env, self.SMELT)
        self.assertEqual(report.reason, "invalid_goal")
        refusal = Outcome("refused", "hors de portée", "precondition")
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)], fail={("target", 1): refusal})
        report = run_goal(env, self.SMELT)
        self.assertEqual((report.status, report.reason), ("blocked", "not_in_position"))
        self.assertEqual(env.counts["close"], 0)
        self.assertEqual(report.actions_used, 1)
        self.assertNotIn("close_on_block", report.evidence)

    def test_a_goal_that_ends_after_its_own_closing_does_not_close_again(self):
        env = SimEnv(chest=[(HOPPER, 5)])
        report = run_goal(env, self.CRAFT)
        self.assertEqual(report.status, "succeeded", report.to_dict())
        self.assertEqual(env.counts["close"], 1)
        self.assertNotIn("close_on_block", report.evidence)


class CancelCloseTests(unittest.TestCase):
    """``abort(..., close_menu=True)`` (annulation par la manageuse) ferme le menu encore ouvert par le chemin de
    ``close_on_block`` : un seul ``close``, preuve ``close_on_cancel``, statut et motif d'annulation conservés."""

    SMELT = CloseOnBlockTests.SMELT
    CRAFT = CloseOnBlockTests.CRAFT

    def run_until(self, env, goal, ready):
        run = goals.GoalRun(goals.parse_goal(goal, env.config), env)
        for _ in range(200):
            if ready(env):
                return run
            self.assertIsNone(run.step())
        self.fail("état attendu jamais atteint")

    def cancel(self, run, **kwargs):
        return run.abort("cancelled", close_menu=True, cancelled_at_step_boundary=True, **kwargs)

    def test_an_open_chest_is_closed_by_one_close(self):
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)])
        run = self.run_until(env, self.CRAFT, lambda e: e.screen == "coffre")
        before = env.counts["close"]
        report = self.cancel(run)
        self.assertEqual((report.status, report.reason), ("blocked", "cancelled"))
        self.assertEqual((env.screen, env.counts["close"] - before), ("jeu", 1))
        self.assertEqual(report.evidence["close_on_cancel"], {"status": "closed", "menu": "chest"})
        self.assertNotIn("open_station", report.evidence)
        self.assertNotIn("menu_left_open", report.evidence)
        self.assertTrue(report.evidence["cancelled_at_step_boundary"])
        self.assertEqual(report.actions_used, sum(env.counts.values()))

    def test_a_table_is_closed_by_one_close(self):
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)])
        run = self.run_until(env, self.CRAFT, lambda e: e.screen != "jeu" and e.station[0] == "crafting_table")
        before = env.counts["close"]
        report = self.cancel(run)
        self.assertEqual((env.screen, env.counts["close"] - before), ("jeu", 1))
        self.assertEqual(report.evidence["close_on_cancel"], {"status": "closed", "menu": "crafting"})

    def test_a_furnace_with_a_cooking_job_is_closed_and_the_job_stays(self):
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)])
        run = self.run_until(env, self.SMELT, lambda e: e.furnace is not None and e.screen != "jeu")
        before = env.counts["close"]
        report = self.cancel(run)
        self.assertEqual((env.screen, env.counts["close"] - before), ("jeu", 1))
        self.assertEqual(report.evidence["close_on_cancel"], {"status": "closed", "menu": "furnace"})
        self.assertIsNotNone(env.furnace)  # fermer le menu n'arrête pas la cuisson
        self.assertEqual(report.reason, "cancelled")

    def test_the_game_view_sends_no_input(self):
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)])
        run = self.run_until(env, self.CRAFT, lambda e: True)
        report = self.cancel(run)  # avant tout pas
        self.assertEqual((report.reason, sum(env.counts.values())), ("cancelled", 0))
        self.assertNotIn("close_on_cancel", report.evidence)
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)])
        run = self.run_until(env, self.CRAFT, lambda e: bool(e.log))  # une action faite, vue de jeu
        report = self.cancel(run)
        self.assertEqual((env.screen, env.counts["close"]), ("jeu", 0))
        self.assertNotIn("close_on_cancel", report.evidence)

    def test_a_carried_stack_sends_no_input_and_is_reported(self):
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)])
        run = self.run_until(env, self.CRAFT, lambda e: e.screen == "coffre")
        env.cursor_empty = False
        before = env.counts["close"]
        report = self.cancel(run)
        self.assertEqual(env.counts["close"], before)
        self.assertEqual((report.status, report.reason), ("blocked", "cancelled"))
        self.assertEqual(report.evidence["menu_left_open"], {"menu": "chest", "reason": "carried_stack"})
        self.assertEqual(report.evidence["open_station"], ["chest", list(CHEST)])

    def test_an_unknown_menu_is_never_closed(self):
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)])
        run = self.run_until(env, self.CRAFT, lambda e: e.screen == "coffre")
        env.menu_override = "pause"
        before = env.counts["close"]
        report = self.cancel(run)
        self.assertEqual(env.counts["close"], before)
        self.assertEqual(report.evidence["menu_left_open"], {"menu": "pause", "reason": "unclosable_menu"})

    def test_a_missing_proof_ends_uncertain_without_a_second_attempt(self):
        unproven = Outcome("uncertain", "Aucune observation distincte.", "", {"batch": {"reason": "close_unproven"}})
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)], fail={("close", 1): unproven})
        run = self.run_until(env, self.CRAFT, lambda e: e.screen == "coffre")
        report = self.cancel(run)
        self.assertEqual((report.status, report.reason), ("uncertain", "effect_unverified"))
        self.assertEqual(report.evidence["blocked_reason"], "cancelled")
        self.assertEqual(report.evidence["close_on_cancel"]["status"], "unverified")
        self.assertEqual(env.counts["close"], 1)

    def test_a_refused_close_keeps_the_cancellation_and_names_the_menu(self):
        refusal = Outcome("refused", "refus", "precondition")
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)], fail={("close", 1): refusal})
        run = self.run_until(env, self.CRAFT, lambda e: e.screen == "coffre")
        report = self.cancel(run)
        self.assertEqual((report.status, report.reason), ("blocked", "cancelled"))
        self.assertEqual(report.evidence["menu_left_open"], {"menu": "chest", "reason": "close_refused"})
        self.assertEqual(env.counts["close"], 1)

    def test_an_interrupted_close_keeps_the_cancellation(self):
        for code in ("stopped", "focus_lost"):
            with self.subTest(code=code):
                env = SimEnv(chest=[(IRON, 25), (OAK, 10)], fail={("close", 1): Outcome("refused", "x", code)})
                run = self.run_until(env, self.CRAFT, lambda e: e.screen == "coffre")
                report = self.cancel(run)
                self.assertEqual((report.status, report.reason), ("blocked", "cancelled"))
                self.assertEqual(report.evidence["close_on_cancel"]["status"], "interrupted")
                self.assertEqual(report.evidence["menu_left_open"], {"menu": "chest", "reason": "close_interrupted"})
                self.assertEqual(env.counts["close"], 1)

    def test_a_plain_abort_still_sends_nothing(self):
        env = SimEnv(chest=[(IRON, 25), (OAK, 10)])
        run = self.run_until(env, self.CRAFT, lambda e: e.screen == "coffre")
        before = env.counts["close"]
        report = run.abort("service_closed")
        self.assertEqual((env.counts["close"] - before, env.screen), (0, "coffre"))
        self.assertEqual(report.evidence["open_station"], ["chest", list(CHEST)])


if __name__ == "__main__":
    unittest.main()
