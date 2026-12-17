"""Buts à choix, lot 2 : le modèle local tranche les sortes qualifiées (``goals.AgentChoiceDecider``), **en
simulation** : faux agent, aucun Ollama, aucune entrée, aucune fenêtre Minecraft."""

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import recipe_fixtures as rf
from minecraftia import goals
from minecraftia.day_clock import DayEstimate
from minecraftia.engine import Stopped
from minecraftia.goals import (
    AgentChoiceDecider,
    GoalRun,
    Outcome,
    agent_choice_decider,
    announce_goal,
    parse_goal,
    run_goal,
)
from minecraftia.recipes import RecipeBook
from test_goals import CHEST, COAL, HOPPER, IRON, RAW, SimEnv
from test_sub_missions import Fixture, delegate, statuses

BIRCH_LOG, SPRUCE_LOG = "minecraft:birch_log", "minecraft:spruce_log"
OAK_PLANKS, BIRCH_PLANKS, SPRUCE_PLANKS = "minecraft:oak_planks", "minecraft:birch_planks", "minecraft:spruce_planks"
CHARCOAL = "minecraft:charcoal"
BED = (110, 65, 100)
CRAFT = {"kind": "craft", "item": HOPPER, "quantity": 5, "source": list(CHEST)}
SMELT = {"kind": "smelt", "item": RAW, "quantity": 8, "source": list(CHEST), "destination": "player"}
VARIANT_STOCK = [(IRON, 25), ("minecraft:oak_log", 10), (BIRCH_LOG, 10)]
FUEL_STOCK = [(RAW, 8), (COAL, 5), (CHARCOAL, 5)]


def late():
    return DayEstimate(True, "test", 0.0, 12900.0, 12900.0)


class FakeAgent:
    """Agent local simulé : ``answers`` associe une sorte à une option ou à un résultat complet (liste : un par appel) ;
    ``kinds`` : sortes que son profil qualifie ; ``cost`` : secondes que l'appel fait passer sur l'horloge de l'env."""

    def __init__(self, answers=None, kinds=("variant", "sleep_or_continue"), cost=3.0, report=None):
        self.answers, self.kinds, self.cost, self.report = dict(answers or {}), kinds, cost, report
        self.calls, self.profile_reads, self.env = [], 0, None
        self.choice_timeout_seconds, self.timeout_seconds = None, 60.0

    def profile_report(self):
        self.profile_reads += 1
        if self.report is not None:
            raise self.report
        return {"recommended_granularity": {"choice_kinds": list(self.kinds)}}

    def choose(self, choice, objective, context, *, timeout_seconds=None):
        self.calls.append({"choice": choice, "objective": objective, "context": context, "timeout": timeout_seconds,
                           "inputs_so_far": list(self.env.log) if self.env is not None else None})
        if self.env is not None:
            self.env.clock += self.cost
        answer = self.answers.get(choice["kind"])
        if isinstance(answer, list):
            answer = answer.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, dict):
            return answer
        return {"kind": "choice", "option": answer, "reason": "préférence du joueur"}


def run(env, goal, agent, *, objective="Fabriquer des entonnoirs.", **options):
    agent.env = env
    return run_goal(env, goal, chooser=agent_choice_decider(agent), objective=objective, **options)


def inputs(env):
    return [name for name, _ in env.log if name != "smelt_status"]


class VariantChoiceTests(unittest.TestCase):
    def test_the_chosen_variant_constrains_the_plan_and_the_crafts(self):
        env = SimEnv(chest=VARIANT_STOCK)
        agent = FakeAgent({"variant": BIRCH_PLANKS})
        report = run(env, CRAFT, agent)
        self.assertEqual((report.status, report.reason), ("succeeded", "goal_reached"), report.to_dict())
        self.assertEqual(env.stock()[HOPPER], 5)
        crafts = [args for name, args in env.log if name == "craft"]
        self.assertEqual([c["item"] for c in crafts], [BIRCH_PLANKS, "minecraft:chest", HOPPER])
        self.assertEqual(crafts[1]["prefer"], [BIRCH_PLANKS])  # le coffre n'est fait qu'en planches de bouleau
        self.assertEqual(len(agent.calls), 1)
        self.assertEqual(agent.calls[0]["choice"]["options"], [BIRCH_PLANKS, OAK_PLANKS])
        self.assertEqual(agent.calls[0]["objective"], "Fabriquer des entonnoirs.")
        self.assertEqual(agent.calls[0]["context"]["stock"][BIRCH_LOG], 10)

    def test_the_other_variant_is_used_when_it_is_chosen(self):
        env = SimEnv(chest=VARIANT_STOCK)
        report = run(env, CRAFT, FakeAgent({"variant": OAK_PLANKS}))
        self.assertEqual(report.status, "succeeded", report.to_dict())
        crafts = [args for name, args in env.log if name == "craft"]
        self.assertEqual(crafts[0]["item"], OAK_PLANKS)
        self.assertEqual(crafts[1]["prefer"], [OAK_PLANKS])

    def test_the_choice_is_recorded_in_the_steps_and_the_report(self):
        env = SimEnv(chest=VARIANT_STOCK)
        report = run(env, CRAFT, FakeAgent({"variant": BIRCH_PLANKS}))
        entry = next(step for step in report.evidence["steps"] if step["name"] == "choice")
        self.assertEqual({key: entry[key] for key in ("kind", "option", "reason", "by")},
                         {"kind": "variant", "option": BIRCH_PLANKS, "reason": "préférence du joueur",
                          "by": "local_model"})
        self.assertEqual(entry["seconds"], 3.0)
        self.assertEqual(report.evidence["choices_made"], [{k: v for k, v in entry.items() if k not in ("n", "name")}])

    def test_the_choice_step_sends_no_input(self):
        env = SimEnv(chest=VARIANT_STOCK)
        agent = FakeAgent({"variant": BIRCH_PLANKS})
        run(env, CRAFT, agent)
        # Au moment de la question, seuls la visée et l'ouverture du coffre ont eu lieu ; l'appel n'ajoute rien.
        self.assertEqual([name for name, _ in agent.calls[0]["inputs_so_far"]], ["target", "open"])

    def test_the_choice_is_a_bounded_step_of_its_own(self):
        env = SimEnv(chest=VARIANT_STOCK)
        agent = FakeAgent({"variant": BIRCH_PLANKS})
        agent.env = env
        goal_run = GoalRun(parse_goal(CRAFT, env.config), env, chooser=agent_choice_decider(agent), objective="x")
        phases, calls = [], []
        while goal_run.step() is None:
            phases.append(goal_run.phase)
            calls.append(len(agent.calls))
        self.assertIn("choose", phases)
        at = phases.index("choose")
        self.assertEqual((calls[at - 1], calls[at]), (0, 0))  # la phase est annoncée avant l'appel
        self.assertEqual(calls[at + 1], 1)  # l'appel se fait pendant le pas ``choose``, sans autre pas de jeu
        self.assertEqual(phases[at + 1:at + 3], ["refresh", "take"])  # lecture neuve avant la première prise
        self.assertEqual(env.log[-1][0], "close")

    def test_a_chosen_variant_that_the_stock_cannot_supply_blocks_with_a_reason(self):
        env = SimEnv(chest=VARIANT_STOCK)
        env.station = ("chest", CHEST)
        inventory = env.inventory()
        goal = parse_goal(CRAFT, env.config)
        decided = {("minecraft:chest", "minecraft:chest", (BIRCH_PLANKS, OAK_PLANKS)): SPRUCE_PLANKS}
        with self.assertRaises(goals._Stop) as raised:
            goals.plan_craft(env.book, goal, inventory, inventory, env.version, variants=decided)
        stop = raised.exception
        self.assertEqual((stop.status, stop.reason), ("blocked", "chosen_variant_unrealizable"))
        self.assertEqual(stop.evidence["variants"], [{"recipe": "minecraft:chest", "item": "minecraft:chest",
                                                      "option": SPRUCE_PLANKS}])
        self.assertTrue(stop.missing)

    def test_several_variant_choices_in_one_plan_make_one_call_each(self):
        env = SimEnv(chest=[(IRON, 25), ("minecraft:oak_log", 10), (BIRCH_LOG, 10)])
        agent = FakeAgent({"variant": [BIRCH_PLANKS, OAK_PLANKS]})
        choices = [{"kind": "variant", "recipe": "r1", "item": "a", "options": [BIRCH_PLANKS, OAK_PLANKS]},
                   {"kind": "variant", "recipe": "r2", "item": "b", "options": [BIRCH_PLANKS, OAK_PLANKS]}]
        agent.env = env
        goal_run = GoalRun(parse_goal(CRAFT, env.config), env, chooser=agent_choice_decider(agent), objective="x")
        goal_run.pending, goal_run.replan, goal_run.phase = list(choices), lambda: None, "choose"
        goal_run.step()
        self.assertEqual((len(agent.calls), len(goal_run.pending), goal_run.phase), (1, 1, "choose"))
        goal_run.step()
        self.assertEqual((len(agent.calls), len(goal_run.pending)), (2, 0))
        self.assertEqual([e["option"] for e in goal_run.choice_log], [BIRCH_PLANKS, OAK_PLANKS])
        self.assertEqual(len(goal_run.decisions["variants"]), 2)

    def test_constrained_book_pins_only_the_decided_recipe(self):
        env = SimEnv(chest=VARIANT_STOCK)
        choice = {"recipe": "minecraft:chest", "item": "minecraft:chest",
                  "options": [BIRCH_PLANKS, OAK_PLANKS]}
        book = goals.ConstrainedBook(env.book, {("minecraft:chest", "minecraft:chest", tuple(choice["options"])):
                                                BIRCH_PLANKS})
        (recipe,) = book.recipes_for("minecraft:chest")
        pinned = [book.alternatives(ingredient) for ingredient, _ in recipe.requirements()]
        self.assertEqual(pinned, [(BIRCH_PLANKS,)])
        free = book.alternatives(env.book.recipes["minecraft:chest"].cells[0])
        self.assertEqual(free, (BIRCH_PLANKS, OAK_PLANKS, SPRUCE_PLANKS))  # le livre réel reste intact


class FuelChoiceTests(unittest.TestCase):
    def test_a_fuel_that_is_not_qualified_stays_blocked_with_the_reason(self):
        env = SimEnv(chest=FUEL_STOCK)
        agent = FakeAgent({"fuel": COAL})
        report = run(env, SMELT, agent)
        self.assertEqual((report.status, report.reason), ("blocked", "choice_unqualified"))
        self.assertEqual(report.evidence["choice_basis"], "kind_not_qualified")
        self.assertEqual(report.evidence["unqualified_kinds"], ["fuel"])
        self.assertEqual(report.evidence["qualified_kinds"], ["variant", "sleep_or_continue"])
        self.assertEqual(agent.calls, [])
        self.assertEqual(report.evidence["choices"][0]["kind"], "fuel")
        self.assertNotIn("context", report.evidence)

    def test_a_qualified_fuel_choice_determines_the_plan(self):
        for fuel in (COAL, CHARCOAL):
            with self.subTest(fuel=fuel):
                env = SimEnv(chest=FUEL_STOCK)
                agent = FakeAgent({"fuel": fuel}, kinds=("fuel",))
                report = run(env, SMELT, agent, objective="Cuire 8 minerais de fer.", poll=10)
                self.assertEqual(report.status, "succeeded", report.to_dict())
                smelt = [args for name, args in env.log if name == "smelt"]
                self.assertEqual(smelt, [{"item": RAW, "quantity": 8, "fuel": fuel}])
                plan = next(step for step in report.evidence["steps"] if step["name"] == "plan")
                self.assertEqual((plan["fuel"], plan["fuel_count"]), (fuel, 1))
                self.assertEqual(agent.calls[0]["context"]["a_cuire"], {RAW: 8})
                self.assertEqual(agent.calls[0]["context"]["stock"][COAL], 5)

    def test_a_chosen_fuel_outside_the_options_is_refused_by_the_code(self):
        env = SimEnv(chest=FUEL_STOCK)
        agent = FakeAgent({"fuel": "minecraft:lava_bucket"}, kinds=("fuel",))
        report = run(env, SMELT, agent)
        self.assertEqual((report.status, report.reason), ("blocked", "choice_unqualified"))
        self.assertEqual((report.evidence["choice_basis"], report.evidence["choice_failure"]["code"]),
                         ("no_choice", "invalid_response"))
        self.assertNotIn("smelt", inputs(env))


class SleepChoiceTests(unittest.TestCase):
    def env(self, **options):
        env = SimEnv(chest=[(IRON, 25), ("minecraft:oak_log", 10)], day=late(), **options)
        env.config.bed = BED
        return env

    def test_continue_lets_the_goal_proceed(self):
        env = self.env()
        agent = FakeAgent({"sleep_or_continue": "continue"})
        report = run(env, CRAFT, agent)
        self.assertEqual(report.status, "succeeded", report.to_dict())
        self.assertEqual(report.evidence["choices_made"][0]["option"], "continue")
        self.assertEqual(agent.calls[0]["context"], {"duree_tache_secondes": 23})
        self.assertEqual(len(agent.calls), 1)  # la décision n'est pas redemandée à la replanification

    def test_sleep_stops_the_goal_cleanly_before_any_later_input(self):
        env = self.env()
        report = run(env, CRAFT, FakeAgent({"sleep_or_continue": "sleep"}))
        self.assertEqual((report.status, report.reason), ("blocked", "sleep_chosen"))
        self.assertEqual(report.evidence["choice"]["option"], "sleep")
        self.assertEqual(report.evidence["choice"]["by"], "local_model")
        self.assertEqual(report.evidence["choices"][0]["kind"], "sleep_or_continue")
        # Ni prise ni fabrication : seuls la visée, l'ouverture et la fermeture du menu restent.
        self.assertEqual(inputs(env), ["target", "open", "close"])
        self.assertEqual(env.screen, "jeu")
        self.assertEqual(report.evidence["close_on_block"], {"status": "closed", "menu": "chest"})

    def test_a_session_without_an_authorized_bed_continues_without_asking_the_model(self):
        env = SimEnv(chest=[(IRON, 25), ("minecraft:oak_log", 10)], day=late())
        env.config.bed = None
        agent = FakeAgent({"sleep_or_continue": "sleep"}, kinds=())
        report = run(env, CRAFT, agent)
        self.assertEqual(report.status, "succeeded", report.to_dict())
        self.assertEqual(agent.calls, [])
        self.assertEqual(agent.profile_reads, 0)  # même pas de lecture du profil
        entry = report.evidence["choices_made"][0]
        self.assertEqual((entry["option"], entry["by"], entry["seconds"]), ("continue", "code", 0.0))
        self.assertIn("lit", entry["reason"])

    def test_a_session_without_a_bed_attribute_is_treated_as_without_a_bed(self):
        env = SimEnv(chest=[(IRON, 25), ("minecraft:oak_log", 10)], day=late())
        report = run(env, CRAFT, FakeAgent({}, kinds=()))
        self.assertEqual(report.status, "succeeded", report.to_dict())

    def test_without_an_agent_the_night_stays_a_choice(self):
        env = SimEnv(chest=[(IRON, 25), ("minecraft:oak_log", 10)], day=late())
        report = run_goal(env, CRAFT)
        self.assertEqual((report.status, report.reason), ("blocked", "choice_unqualified"))
        self.assertEqual(report.evidence["choice_basis"], "no_local_agent")

    def test_the_smelt_goal_asks_about_the_night_with_its_own_duration(self):
        env = SimEnv(chest=[(RAW, 8), (COAL, 5)], day=late())
        env.config.bed = BED
        agent = FakeAgent({"sleep_or_continue": "continue"})
        report = run(env, SMELT, agent, poll=10)
        self.assertEqual(report.status, "succeeded", report.to_dict())
        self.assertEqual(agent.calls[0]["context"], {"duree_tache_secondes": 140})


class ModeEnv(SimEnv):
    """``SimEnv`` qui connaît le mode du monde (``ScreenGoalEnv.day_mode``)."""

    def __init__(self, mode, **options):
        super().__init__(**options)
        self.mode = mode

    def day_mode(self):
        return self.mode


class ServerNightTests(unittest.TestCase):
    """Serveur : la nuit se règle avec le joueur ; ni le code ni le modèle local ne tranchent."""

    def env(self, mode, bed=BED):
        env = ModeEnv(mode, chest=[(IRON, 25), ("minecraft:oak_log", 10)], day=late())
        env.config.bed = bed
        return env

    def test_a_server_hands_the_night_back_to_the_player(self):
        for bed in (BED, None):  # même sans lit autorisé : le code ne tranche pas non plus
            env = self.env("serveur", bed)
            agent = FakeAgent({"sleep_or_continue": "continue"})
            report = run(env, CRAFT, agent)
            self.assertEqual((report.status, report.reason), ("blocked", "night_player_decision"), report.to_dict())
            self.assertEqual(agent.calls, [])
            self.assertEqual(agent.profile_reads, 0)
            self.assertEqual(inputs(env), ["target", "open", "close"])  # aucune entrée après la décision
            self.assertEqual(env.screen, "jeu")
            self.assertEqual(report.evidence["close_on_block"], {"status": "closed", "menu": "chest"})
            self.assertNotIn("choices_made", report.evidence)

    def test_the_proof_lets_the_manager_ask_the_player(self):
        report = run(self.env("serveur"), CRAFT, FakeAgent({}))
        choice = report.evidence["choices"][0]
        self.assertEqual((choice["kind"], choice["options"]), ("sleep_or_continue", ["sleep", "continue"]))
        self.assertIs(choice["verdict"]["fits"], False)
        self.assertIn("advice", choice)
        self.assertEqual(report.evidence["mode"], "serveur")
        self.assertEqual(report.evidence["day"]["origin"], "wake")
        self.assertEqual(report.evidence["day_origin"], "wake")
        self.assertEqual(report.evidence["context"], {"duree_tache_secondes": 23})

    def test_the_restored_origin_is_reported(self):
        env = self.env("serveur")
        env.day_estimate = DayEstimate(True, "test", 0.0, 12900.0, 12900.0, "restored")
        report = run(env, CRAFT, FakeAgent({}))
        self.assertEqual(report.evidence["day_origin"], "restored")

    def test_the_smelt_goal_also_hands_the_night_back(self):
        env = ModeEnv("serveur", chest=[(RAW, 8), (COAL, 5)], day=late())
        env.config.bed = BED
        agent = FakeAgent({"sleep_or_continue": "continue"})
        report = run(env, SMELT, agent, poll=10)
        self.assertEqual((report.status, report.reason), ("blocked", "night_player_decision"), report.to_dict())
        self.assertEqual(agent.calls, [])
        self.assertNotIn("smelt", inputs(env))

    def test_a_task_that_ends_before_the_night_is_not_stopped_on_a_server(self):
        env = ModeEnv("serveur", chest=[(IRON, 25), ("minecraft:oak_log", 10)],
                      day=DayEstimate(True, "test", 0.0, 1000.0, 1000.0))
        report = run(env, CRAFT, FakeAgent({}))
        self.assertEqual(report.status, "succeeded", report.to_dict())

    def test_the_screen_env_reads_the_mode_from_the_day_clock_and_never_guesses(self):
        from types import SimpleNamespace

        from runtime.screen_goals import ScreenGoalEnv

        from minecraftia.day_clock import DayClock

        def mode(control):
            env = ScreenGoalEnv(SimpleNamespace(config=None), control)
            return env.day_mode()

        for stops, expected in ((True, "solo"), (False, "serveur"), (None, "inconnu")):
            self.assertEqual(mode(SimpleNamespace(day_clock=DayClock(pause_stops_time=stops))), expected)
        self.assertEqual(mode(SimpleNamespace()), "inconnu")

    def test_solo_and_unknown_modes_are_unchanged(self):
        for mode in ("solo", "inconnu"):
            env = self.env(mode)
            agent = FakeAgent({"sleep_or_continue": "continue"})
            report = run(env, CRAFT, agent)
            self.assertEqual(report.status, "succeeded", report.to_dict())
            self.assertEqual(len(agent.calls), 1)
            without = run_goal(self.env(mode), CRAFT)
            self.assertEqual((without.reason, without.evidence["choice_basis"]),
                             ("choice_unqualified", "no_local_agent"))


class SyncEnv(ModeEnv):
    """``ModeEnv`` qui sait lire l'heure (``ScreenGoalEnv.sync_day``) : ``result`` est rendu à chaque appel ; une issue
    ``synced`` pose l'heure ``adopted`` ; ``raises`` : exception levée par la lecture (arrêt d'urgence)."""

    def __init__(self, mode="solo", *, result=None, adopted=None, raises=None, **options):
        super().__init__(mode, **options)
        self.result, self.adopted, self.raises, self.syncs = result, adopted, raises, 0

    def sync_day(self):
        self.syncs += 1
        self.log.append(("day_sync", {}))
        self.clock += 1.0
        if self.raises is not None:
            raise self.raises
        if self.result.status == "synced":
            self.day_estimate = self.adopted
        return self.result


def synced(day=None):
    return SimpleNamespace(status="synced", code="synced", reason="", paused=False, estimate=day or late())


def sync_result(status, code, *, paused=False):
    return SimpleNamespace(status=status, code=code, reason=f"motif {code}", paused=paused, estimate=None)


def sync_names(report):
    return [step["name"] for step in report.evidence["steps"]]


class DayReadAtStartTests(unittest.TestCase):
    """Heure inconnue au démarrage d'un but en solo : un pas ``day_sync`` borné avant la source (simulation)."""

    STOCK = [(IRON, 25), ("minecraft:oak_log", 10)]

    def env(self, mode="solo", **options):
        env = SyncEnv(mode, chest=self.STOCK, **options)
        env.config.bed = BED
        return env

    def test_solo_with_an_unknown_time_syncs_first_then_goes_on(self):
        env = self.env(result=synced(DayEstimate(True, "test", 0.0, 1000.0, 1000.0, "level_dat")))
        report = run_goal(env, CRAFT)
        self.assertEqual(report.status, "succeeded", report.to_dict())
        self.assertEqual(env.syncs, 1)
        self.assertEqual(env.log[0][0], "day_sync")  # avant la première entrée (ouverture de la source)
        steps = report.evidence["steps"]
        self.assertEqual([s["name"] for s in steps[:2]], ["goal", "day_sync"])
        self.assertEqual((steps[1]["status"], steps[1]["code"]), ("synced", "synced"))
        self.assertNotIn("day_unknown", report.evidence)

    def test_an_unknown_estimate_that_is_not_known_syncs_too(self):
        env = self.env(day=DayEstimate(False, "aucune base"), result=synced(DayEstimate(True, "t", 0.0, 1.0, 1.0)))
        run_goal(env, CRAFT)
        self.assertEqual(env.syncs, 1)

    def test_the_smelt_goal_syncs_as_well(self):
        env = SyncEnv("solo", chest=[(RAW, 8), (COAL, 5)], result=synced(DayEstimate(True, "t", 0.0, 1.0, 1.0)))
        report = run_goal(env, SMELT)
        self.assertEqual(env.syncs, 1)
        self.assertIn("day_sync", sync_names(report))

    def test_a_known_time_is_never_resynced(self):
        env = self.env(day=DayEstimate(True, "test", 0.0, 1000.0, 1000.0, "wake"), result=synced())
        report = run_goal(env, CRAFT)
        self.assertEqual((report.status, env.syncs), ("succeeded", 0), report.to_dict())
        self.assertNotIn("day_sync", sync_names(report))

    def test_a_server_or_an_unknown_mode_never_syncs(self):
        for mode in ("serveur", "inconnu"):
            with self.subTest(mode=mode):
                env = self.env(mode, result=synced())
                run_goal(env, CRAFT, night="continue")
                self.assertEqual(env.syncs, 0)

    def test_an_env_without_sync_day_changes_nothing(self):
        env = ModeEnv("solo", chest=self.STOCK)
        report = run_goal(env, CRAFT)
        self.assertEqual(report.status, "succeeded", report.to_dict())
        self.assertNotIn("day_sync", sync_names(report))

    def test_a_refused_or_failed_sync_without_pause_goes_on_with_a_note(self):
        for status, code in (("refused", "not_solo"), ("failed", "pause_not_proven")):
            with self.subTest(code=code):
                env = self.env(result=sync_result(status, code))
                run = GoalRun(parse_goal(CRAFT, env.config), env)
                report = run.run()
                self.assertEqual(report.status, "succeeded", report.to_dict())
                self.assertEqual(report.evidence["day_unknown"]["code"], code)
                self.assertEqual(report.evidence["day_unknown"]["status"], status)
                self.assertIn(f"day_unknown:{code}", run.notes)

    def test_a_pause_possibly_left_open_blocks_without_any_other_entry(self):
        for paused in (True, None):
            with self.subTest(paused=paused):
                env = self.env(result=sync_result("failed", "pause_exit_failed", paused=paused))
                report = run_goal(env, CRAFT)
                self.assertEqual((report.status, report.reason), ("blocked", "pause_left_open"), report.to_dict())
                self.assertEqual(report.evidence["sync_code"], "pause_exit_failed")
                self.assertEqual([name for name, _ in env.log], ["day_sync"])

    def test_a_leftover_menu_is_closed_before_the_sync(self):
        env = self.env(result=synced(DayEstimate(True, "t", 0.0, 1.0, 1.0))).leave_open("chest", CHEST)
        report = run_goal(env, CRAFT)
        self.assertEqual(report.status, "succeeded", report.to_dict())
        names = [name for name, _ in env.log]
        self.assertEqual(names[:2], ["close", "day_sync"])
        self.assertEqual(env.syncs, 1)

    def test_the_sync_never_runs_with_a_menu_open_that_stays_open(self):
        env = self.env(result=synced())
        env.leave_open("chest", CHEST)
        env.cursor_empty = False  # pile tenue : le but s'arrête avant toute entrée
        report = run_goal(env, CRAFT)
        self.assertEqual(report.reason, "carried_stack")
        self.assertEqual(env.syncs, 0)

    def test_an_emergency_stop_during_the_sync_stops_the_goal(self):
        env = self.env(raises=Stopped("F8"))
        report = run_goal(env, CRAFT)
        self.assertEqual((report.status, report.reason), ("blocked", "stopped"), report.to_dict())
        self.assertEqual([name for name, _ in env.log], ["day_sync"])

    def test_an_emergency_stop_before_the_sync_emits_nothing(self):
        env = self.env(result=synced())
        env.check_stop = lambda: (_ for _ in ()).throw(Stopped("F8"))
        report = run_goal(env, CRAFT)
        self.assertEqual(report.reason, "stopped")
        self.assertEqual(env.syncs, 0)

    def test_the_sync_time_counts_in_the_wall_budget(self):
        env = self.env(result=synced(DayEstimate(True, "t", 0.0, 1.0, 1.0)))
        report = run_goal(env, CRAFT, max_seconds=0.5)
        self.assertEqual(report.reason, "wall_budget_exhausted", report.to_dict())

    def test_the_night_is_then_judged_with_the_synced_time_and_the_mission_preference(self):
        for night, option, reason in (("sleep", "sleep", "sleep_chosen"), ("continue", "continue", "goal_reached")):
            with self.subTest(night=night):
                env = self.env(result=synced(), adopted=late())
                report = run_goal(env, CRAFT, night=night)
                self.assertEqual(report.reason, reason, report.to_dict())
                self.assertEqual(env.syncs, 1)
                self.assertEqual(report.evidence["choices_made"][0]["option"], option)

    def test_without_a_preference_the_synced_late_time_asks_the_choice(self):
        env = self.env(result=synced(), adopted=late())
        report = run_goal(env, CRAFT)
        self.assertEqual(report.reason, "choice_unqualified", report.to_dict())

    def test_an_unknown_time_after_a_failed_sync_asks_no_night_choice(self):
        env = self.env(result=sync_result("failed", "level_unreadable"))
        report = run_goal(env, CRAFT)
        self.assertEqual(report.status, "succeeded", report.to_dict())

    def test_the_screen_env_delegates_to_the_control(self):
        from types import SimpleNamespace as NS

        from runtime.screen_goals import ScreenGoalEnv

        control = NS(sync_day_from_save=lambda: "result")
        env = ScreenGoalEnv(NS(config=None), control)
        self.assertEqual(env.sync_day(), "result")


class NightPreferenceTests(unittest.TestCase):
    """Préférence de nuit portée par la mission (``night``) : prime sur le code, le modèle et le mode."""

    def env(self, mode, bed=BED):
        env = ModeEnv(mode, chest=[(IRON, 25), ("minecraft:oak_log", 10)], day=late())
        env.config.bed = bed
        return env

    def test_continue_goes_on_without_the_model_in_every_mode(self):
        for mode in ("serveur", "solo", "inconnu"):
            for bed in (BED, None):
                env, agent = self.env(mode, bed), FakeAgent({"sleep_or_continue": "sleep"})
                report = run(env, CRAFT, agent, night="continue")
                self.assertEqual(report.status, "succeeded", (mode, report.to_dict()))
                self.assertEqual((agent.calls, agent.profile_reads), ([], 0))
                made = report.evidence["choices_made"]
                self.assertEqual([(c["kind"], c["option"], c["by"]) for c in made],
                                 [("sleep_or_continue", "continue", "mission_preference")])
                self.assertNotEqual(made[0]["by"], "player")
                self.assertIn("choice", [step["name"] for step in report.evidence["steps"]])

    def test_continue_works_without_any_local_agent(self):
        report = run_goal(self.env("serveur"), CRAFT, night="continue")
        self.assertEqual(report.status, "succeeded", report.to_dict())

    def test_sleep_stops_cleanly_in_every_mode_and_is_attributed_to_the_player(self):
        for mode in ("serveur", "solo", "inconnu"):
            env, agent = self.env(mode), FakeAgent({"sleep_or_continue": "continue"})
            report = run(env, CRAFT, agent, night="sleep")
            self.assertEqual((report.status, report.reason), ("blocked", "sleep_chosen"), report.to_dict())
            self.assertEqual(agent.calls, [])
            self.assertEqual(report.evidence["choice"]["by"], "player")
            self.assertEqual(inputs(env), ["target", "open", "close"])

    def test_ask_hands_the_night_back_in_solo_as_on_a_server(self):
        for mode, expected in (("serveur", "serveur"), ("solo", "solo"), ("inconnu", "inconnu")):
            env, agent = self.env(mode), FakeAgent({"sleep_or_continue": "continue"})
            report = run(env, CRAFT, agent, night="ask")
            self.assertEqual((report.status, report.reason), ("blocked", "night_player_decision"), report.to_dict())
            self.assertEqual((agent.calls, report.evidence["mode"]), ([], expected))
            self.assertIn("mission_plan", report.evidence["detail"])
            self.assertNotIn("choices_made", report.evidence)

    def test_no_preference_keeps_the_current_behaviour(self):
        server = run(self.env("serveur"), CRAFT, FakeAgent({}), night=None)
        self.assertEqual(server.reason, "night_player_decision")
        solo_agent = FakeAgent({"sleep_or_continue": "continue"})
        solo = run(self.env("solo"), CRAFT, solo_agent)
        self.assertEqual((solo.status, len(solo_agent.calls)), ("succeeded", 1))
        self.assertEqual(solo.evidence["choices_made"][0]["by"], "local_model")

    def test_the_preference_wins_over_a_forced_choice(self):
        env = self.env("solo", None)  # sans lit : le code tranche continue ; le joueur veut dormir
        report = run(env, CRAFT, FakeAgent({}), night="sleep")
        self.assertEqual(report.reason, "sleep_chosen")

    def test_a_task_that_ends_before_the_night_asks_nothing(self):
        env = ModeEnv("serveur", chest=[(IRON, 25), ("minecraft:oak_log", 10)],
                      day=DayEstimate(True, "test", 0.0, 1000.0, 1000.0))
        for night in ("ask", "sleep", "continue"):
            report = run(env, CRAFT, FakeAgent({}), night=night)
            self.assertEqual(report.status, "succeeded", (night, report.to_dict()))
            env = ModeEnv("serveur", chest=[(IRON, 25), ("minecraft:oak_log", 10)],
                          day=DayEstimate(True, "test", 0.0, 1000.0, 1000.0))

    def test_a_relaunch_after_the_answer_does_not_ask_again(self):
        first = run(self.env("serveur"), CRAFT, FakeAgent({}), night="ask")
        self.assertEqual(first.reason, "night_player_decision")
        again = run(self.env("serveur"), CRAFT, FakeAgent({}), night="continue")  # mission_plan night: continue
        self.assertEqual(again.status, "succeeded", again.to_dict())


class NoChoiceTests(unittest.TestCase):
    def blocked(self, answer, kinds=("variant",)):
        env = SimEnv(chest=VARIANT_STOCK)
        agent = FakeAgent({"variant": answer}, kinds=kinds)
        report = run(env, CRAFT, agent)
        self.assertEqual((report.status, report.reason), ("blocked", "choice_unqualified"), report.to_dict())
        self.assertEqual(report.evidence["choice_basis"], "no_choice")
        self.assertNotIn("craft", inputs(env))
        self.assertEqual(env.screen, "jeu")
        step = next(step for step in report.evidence["steps"] if step["name"] == "choice")
        self.assertIsNone(step["option"])
        self.assertEqual(report.evidence["choices"][0]["kind"], "variant")
        return report.evidence["choice_failure"], env

    def test_a_timeout_blocks_without_a_default_option(self):
        failure, _ = self.blocked({"kind": "no_choice", "code": "timeout", "reason": "Délai dépassé."})
        self.assertEqual((failure["code"], failure["reason"]), ("timeout", "Délai dépassé."))

    def test_a_service_error_blocks(self):
        failure, _ = self.blocked({"kind": "no_choice", "code": "service_error", "reason": "Ollama absent."})
        self.assertEqual(failure["code"], "service_error")

    def test_an_exception_of_the_agent_is_a_service_error(self):
        failure, _ = self.blocked(RuntimeError("boum"))
        self.assertEqual(failure["code"], "service_error")
        self.assertIn("boum", failure["reason"])

    def test_an_invalid_response_blocks(self):
        failure, _ = self.blocked({"kind": "no_choice", "code": "invalid_response", "reason": "Hors liste."})
        self.assertEqual(failure["code"], "invalid_response")

    def test_an_option_outside_the_list_is_rejected_by_the_code(self):
        failure, _ = self.blocked(SPRUCE_PLANKS)
        self.assertEqual(failure["code"], "invalid_response")

    def test_an_unreadable_result_blocks(self):
        failure, _ = self.blocked({"kind": "choice"})
        self.assertEqual(failure["code"], "invalid_response")

    def test_an_unqualified_kind_never_calls_the_model(self):
        env = SimEnv(chest=VARIANT_STOCK)
        agent = FakeAgent({"variant": BIRCH_PLANKS}, kinds=("fuel",))
        report = run(env, CRAFT, agent)
        self.assertEqual((report.status, report.reason), ("blocked", "choice_unqualified"))
        self.assertEqual(report.evidence["choice_basis"], "kind_not_qualified")
        self.assertEqual(agent.calls, [])

    def test_a_profile_that_cannot_be_read_qualifies_nothing(self):
        env = SimEnv(chest=VARIANT_STOCK)
        agent = FakeAgent({"variant": BIRCH_PLANKS}, report=ValueError("Ollama absent"))
        report = run(env, CRAFT, agent)
        self.assertEqual(report.evidence["choice_basis"], "profile_unavailable")
        self.assertEqual(agent.calls, [])

    def test_no_agent_keeps_the_previous_behaviour_with_its_basis(self):
        env = SimEnv(chest=VARIANT_STOCK)
        report = run_goal(env, CRAFT)
        self.assertEqual((report.status, report.reason), ("blocked", "choice_unqualified"))
        self.assertEqual(report.evidence["choice_basis"], "no_local_agent")
        self.assertEqual(report.evidence["choices"][0]["options"], [BIRCH_PLANKS, OAK_PLANKS])

    def test_an_agent_without_choose_gives_no_decider(self):
        self.assertIsNone(agent_choice_decider(None))
        self.assertIsNone(agent_choice_decider(object()))


class BoundsTests(unittest.TestCase):
    def test_the_timeout_is_the_profile_one_capped_at_twenty_seconds(self):
        agent = FakeAgent({"variant": BIRCH_PLANKS})
        self.assertEqual(AgentChoiceDecider(agent).timeout(), 20.0)  # ``timeout_seconds`` du profil : 60 s
        agent.choice_timeout_seconds = 8.0
        self.assertEqual(AgentChoiceDecider(agent).timeout(), 8.0)
        agent.choice_timeout_seconds = 300.0
        self.assertEqual(AgentChoiceDecider(agent).timeout(), 20.0)
        env = SimEnv(chest=VARIANT_STOCK)
        agent.choice_timeout_seconds = 8.0
        run(env, CRAFT, agent)
        self.assertEqual(agent.calls[0]["timeout"], 8.0)

    def test_the_timeout_never_exceeds_the_remaining_wall_budget(self):
        env = SimEnv(chest=VARIANT_STOCK)
        agent = FakeAgent({"variant": BIRCH_PLANKS})
        run(env, CRAFT, agent, max_seconds=12.0)
        self.assertEqual(agent.calls[0]["timeout"], 12.0)

    def test_the_time_of_the_choice_counts_in_the_goal_budget(self):
        env = SimEnv(chest=VARIANT_STOCK)
        agent = FakeAgent({"variant": BIRCH_PLANKS}, cost=15.0)
        report = run(env, CRAFT, agent, max_seconds=10.0)
        self.assertEqual((report.status, report.reason), ("blocked", "wall_budget_exhausted"))
        self.assertNotIn("transfer_exact", inputs(env))

    def test_an_emergency_stop_before_the_call_prevents_it(self):
        env = SimEnv(chest=VARIANT_STOCK)
        agent = FakeAgent({"variant": BIRCH_PLANKS})

        def check():
            if env.log and env.log[-1][0] == "open":
                raise Stopped("Arrêt d'urgence.")

        env.check_stop = check
        report = run(env, CRAFT, agent)
        self.assertEqual((report.status, report.reason), ("blocked", "stopped"))
        self.assertEqual(agent.calls, [])
        self.assertEqual(inputs(env), ["target", "open"])  # arrêt : aucune entrée de plus, pas de fermeture

    def test_an_emergency_stop_during_the_call_discards_the_answer(self):
        env = SimEnv(chest=VARIANT_STOCK)
        agent = FakeAgent({"variant": BIRCH_PLANKS})
        raised = []

        def check():
            if agent.calls:
                raised.append(1)
                raise Stopped("Arrêt d'urgence.")

        env.check_stop = check
        report = run(env, CRAFT, agent)
        self.assertEqual((report.status, report.reason), ("blocked", "stopped"))
        self.assertEqual(len(agent.calls), 1)
        self.assertNotIn("choices_made", report.evidence)  # la réponse n'a pas été appliquée
        self.assertEqual(inputs(env), ["target", "open"])

    def test_an_abort_between_steps_never_calls_the_model(self):
        env = SimEnv(chest=VARIANT_STOCK)
        agent = FakeAgent({"variant": BIRCH_PLANKS})
        agent.env = env
        goal_run = GoalRun(parse_goal(CRAFT, env.config), env, chooser=agent_choice_decider(agent), objective="x")
        while goal_run.phase != "choose":
            self.assertIsNone(goal_run.step())
        report = goal_run.abort("cancelled")
        self.assertEqual((report.status, report.reason), ("blocked", "cancelled"))
        self.assertEqual(agent.calls, [])

    def test_the_decider_reads_the_profile_once_and_not_at_construction(self):
        agent = FakeAgent({"variant": BIRCH_PLANKS})
        decider = AgentChoiceDecider(agent)
        self.assertEqual(agent.profile_reads, 0)
        self.assertEqual(decider.qualified(), (("variant", "sleep_or_continue"), None))
        decider.qualified()
        self.assertEqual(agent.profile_reads, 1)

    def test_the_objective_is_bounded_and_the_timeout_is_passed_only_when_accepted(self):
        seen = {}

        class Legacy:
            def profile_report(self):
                return {"recommended_granularity": {"choice_kinds": ["variant"]}}

            def choose(self, choice, objective, context):
                seen["objective"] = objective
                return {"kind": "no_choice", "code": "timeout", "reason": "x"}

        decider = agent_choice_decider(Legacy())
        outcome = decider.choose({"kind": "variant", "options": ["a", "b"]}, "o" * 5000, {}, 5.0)
        self.assertEqual(outcome["code"], "timeout")
        self.assertEqual(len(seen["objective"]), 2000)

    def test_the_announced_deadline_gains_the_choice_allowance(self):
        env = SimEnv(chest=VARIANT_STOCK)
        goal = parse_goal(CRAFT, env.config)
        plain = announce_goal(goal, env.book)
        with_choice = announce_goal(goal, env.book, choice_seconds=goals.CHOICE_ALLOWANCE)
        self.assertEqual(with_choice["deadline_seconds"], plain["deadline_seconds"] + goals.CHOICE_ALLOWANCE)
        self.assertNotIn("choice_seconds", plain)
        self.assertEqual(with_choice["choice_seconds"], goals.CHOICE_ALLOWANCE)


class ProgressTests(unittest.TestCase):
    def test_progress_shows_the_choices_made_without_reading_the_game(self):
        env = SimEnv(chest=VARIANT_STOCK)
        agent = FakeAgent({"variant": BIRCH_PLANKS})
        agent.env = env
        goal_run = GoalRun(parse_goal(CRAFT, env.config), env, chooser=agent_choice_decider(agent), objective="x")
        while goal_run.phase != "take":
            self.assertIsNone(goal_run.step())
        progress = goal_run.progress()
        self.assertEqual(progress["choices_made"][0]["option"], BIRCH_PLANKS)
        self.assertIn("choice", [step["name"] for step in progress["steps"]])


class SubMissionChoiceTests(Fixture, unittest.TestCase):
    """Par ``delegate`` et ``request_status`` : vraie ``ManagedSession``, mémoire SQLite, serveur ``json``."""

    KIND = "json"

    def test_delegate_answers_at_once_then_the_model_decides_and_request_status_shows_it(self):
        rig = self.rig(chest=VARIANT_STOCK)
        agent = FakeAgent({"variant": BIRCH_PLANKS})
        agent.env = None
        rig.session.agent = agent
        seen = []
        replies = self.serve(rig, [delegate(before=lambda: seen.append((agent.profile_reads, len(agent.calls)))),
                                   *statuses(60)])
        first, final = replies[0].value, replies[-1].value
        self.assertEqual((first["status"], first["phase"]), ("in_progress", "start"))
        self.assertEqual(seen, [(0, 0)])  # ni profil lu ni appel au modèle avant la réponse de ``delegate``
        self.assertEqual(first["choice_seconds"], goals.CHOICE_ALLOWANCE)
        self.assertEqual((final["status"], final["result"]["status"]), ("succeeded", "succeeded"), final["result"])
        self.assertEqual(rig.sim.stock()[HOPPER], 5)
        made = final["result"]["report"]["evidence"]["choices_made"]
        self.assertEqual([(m["kind"], m["option"], m["by"]) for m in made], [("variant", BIRCH_PLANKS, "local_model")])
        self.assertEqual(final["result"]["choices_made"], made)
        steps = final["result"]["report"]["evidence"]["steps"]
        self.assertIn("choice", [step["name"] for step in steps])
        self.assertEqual(agent.calls[0]["objective"], "Sous-mission")
        # Les capacités de jeu ont fabriqué des planches de bouleau seulement.
        self.assertNotIn(("craft", OAK_PLANKS), rig.sim.executed)

    def test_a_no_choice_leaves_the_goal_blocked_choice_unqualified_with_the_reason(self):
        rig = self.rig(chest=VARIANT_STOCK)
        agent = FakeAgent({"variant": {"kind": "no_choice", "code": "timeout", "reason": "Délai dépassé."}})
        rig.session.agent = agent
        replies = self.serve(rig, [delegate(), *statuses(60)])
        report = replies[-1].value["result"]["report"]
        self.assertEqual((report["status"], report["reason"]), ("blocked", "choice_unqualified"))
        self.assertEqual(report["evidence"]["choice_basis"], "no_choice")
        self.assertEqual(report["evidence"]["choice_failure"]["code"], "timeout")
        self.assertEqual(rig.sim.open_chest, None)

    def test_without_an_agent_nothing_changes_and_delegate_adds_no_allowance(self):
        rig = self.rig(chest=VARIANT_STOCK)
        replies = self.serve(rig, [delegate(), *statuses(60)])
        self.assertNotIn("choice_seconds", replies[0].value)
        report = replies[-1].value["result"]["report"]
        self.assertEqual((report["reason"], report["evidence"]["choice_basis"]),
                         ("choice_unqualified", "no_local_agent"))


# ---------------------------------------------------------------------------------------------------
# Choix réels seulement, un à la fois, et lecture neuve après un choix (essai en jeu du 2026-12-17)
# ---------------------------------------------------------------------------------------------------

OAK_LOG, OAK_WOOD, STRIPPED_OAK = "minecraft:oak_log", "minecraft:oak_wood", "minecraft:stripped_oak_log"
SPRUCE_WOOD = "minecraft:spruce_wood"
CHEST_GOAL = {"kind": "craft", "item": "minecraft:chest", "quantity": 1, "source": list(CHEST)}


def wood_book():
    """Recettes vanilla de test, plus le bois écorcé fabriqué depuis la bûche (``oak_wood`` : 4 bûches, 3 bois) : il
    entre dans le tag des bûches de son essence comme en 1.20.6."""
    files = rf.vanilla_files()
    for wood in ("oak", "spruce"):
        files[f"data/minecraft/recipes/{wood}_wood.json"] = rf.shaped(
            f"{wood}_wood", ["##", "##"], {"#": rf.item(f"{wood}_log")}, 3)
        files[f"data/minecraft/tags/items/{wood}_logs.json"] = rf.tag_doc(
            f"minecraft:{wood}_log", f"minecraft:{wood}_wood", f"minecraft:stripped_{wood}_log")
    book = RecipeBook()
    for name, document in files.items():
        book.add_member(name, json.dumps(document).encode())
    return book


def wood_env(chest, env_class=SimEnv):
    env = env_class(chest=chest)
    env.book = wood_book()
    return env


class GapEnv(SimEnv):
    """``SimEnv`` dont l'identité du coffre ouvert expire comme la mémoire du menu de la lecture d'écran : au-delà de
    ``max_open_gap`` sans lecture, ``open_chest`` n'est plus identifié et ``transfer_exact`` n'est plus offert
    (``Engine.permits`` : « Capacité indisponible dans cette session. »). Chaque pas relit d'abord, comme
    ``ScreenGoalEnv.propose``. ``trace`` : lectures, entrées et appels au modèle dans l'ordre."""

    MAX_OPEN_GAP = 5.0

    def __init__(self, **options):
        super().__init__(**options)
        self.identified, self.seen_at, self.trace = True, None, []

    def touch(self):
        if self.screen == "coffre":
            if self.seen_at is not None and self.clock - self.seen_at > self.MAX_OPEN_GAP:
                self.identified = False
            self.seen_at = self.clock

    def observe(self):
        self.touch()
        self.trace.append(("observe", self.clock))
        state = super().observe()
        if self.screen == "coffre" and not self.identified:
            state.open_chest = None
        return state

    def inventory(self):
        self.touch()
        self.trace.append(("inventory", self.clock))
        return super().inventory()

    def propose(self, name, args):
        self.observe()
        self.trace.append(("input", name, self.clock))
        return super().propose(name, args)

    def do_open(self, args):
        outcome = super().do_open(args)
        self.identified, self.seen_at = True, self.clock  # le coffre vient d'être visé : identité neuve
        return outcome

    def do_transfer_exact(self, args):
        if not self.identified:
            return Outcome("refused", "Capacité indisponible dans cette session.", "")
        return super().do_transfer_exact(args)


class TracingAgent(FakeAgent):
    def choose(self, choice, objective, context, *, timeout_seconds=None):
        outcome = super().choose(choice, objective, context, timeout_seconds=timeout_seconds)
        self.env.trace.append(("choice", self.env.clock))
        return outcome


class RealChoicesTests(unittest.TestCase):
    STOCK = [(OAK_LOG, 10), ("minecraft:spruce_log", 10)]

    def test_a_wood_made_from_the_same_log_is_not_a_second_option(self):
        env = wood_env(self.STOCK)
        env.station = ("chest", CHEST)
        inventory = env.inventory()
        with self.assertRaises(goals._Stop) as raised:
            goals.plan_craft(env.book, parse_goal(CHEST_GOAL, env.config), inventory, inventory, env.version)
        # Un seul choix réel : l'essence des planches ; ``oak_log`` ou ``oak_wood`` consomme la même bûche.
        self.assertEqual(raised.exception.evidence["choices"], [
            {"kind": "variant", "recipe": "minecraft:chest", "item": "minecraft:chest",
             "options": [OAK_PLANKS, SPRUCE_PLANKS]}])

    def test_a_wood_in_stock_beside_its_log_is_a_distinct_option(self):
        env = wood_env([(OAK_LOG, 10), (OAK_WOOD, 10)])
        stock = {OAK_LOG: 10, OAK_WOOD: 10}
        bom = goals.bill_of_materials(env.book, OAK_PLANKS, 8, stock)
        (choice,) = goals.find_choices(env.book, bom, stock)
        self.assertEqual(choice["options"], [OAK_LOG, OAK_WOOD])

    def test_the_oak_spruce_case_asks_the_model_once_with_the_two_woods(self):
        env = wood_env(self.STOCK)
        agent = FakeAgent({"variant": [SPRUCE_PLANKS]})  # une deuxième question lèverait une erreur du faux agent
        report = run(env, CHEST_GOAL, agent, objective="Fabriquer un coffre en planches d'épicéa.")
        self.assertEqual((report.status, report.reason), ("succeeded", "goal_reached"), report.to_dict())
        self.assertEqual(len(agent.calls), 1)
        self.assertEqual(agent.calls[0]["choice"]["options"], [OAK_PLANKS, SPRUCE_PLANKS])
        crafts = [args for name, args in env.log if name == "craft"]
        self.assertEqual([(c["item"], c["times"]) for c in crafts], [(SPRUCE_PLANKS, 2), ("minecraft:chest", 1)])
        self.assertEqual(env.stock()["minecraft:chest"], 1)

    def test_a_choice_made_moot_by_an_earlier_decision_is_never_asked(self):
        # Chêne : bûche ou bûche écorcée (deux consommations différentes) ; épicéa : une seule bûche. Le coffre prend
        # l'essence d'abord ; l'épicéa rend sans objet le choix de la matière des planches de chêne.
        env = wood_env(self.STOCK + [(STRIPPED_OAK, 10)])
        agent = FakeAgent({"variant": [SPRUCE_PLANKS]})
        report = run(env, CHEST_GOAL, agent)
        self.assertEqual(report.status, "succeeded", report.to_dict())
        self.assertEqual([call["choice"]["item"] for call in agent.calls], ["minecraft:chest"])
        self.assertEqual(len(report.evidence["choices_made"]), 1)

    def test_the_remaining_choice_is_asked_after_the_first_one_and_replanned(self):
        env = wood_env(self.STOCK + [(STRIPPED_OAK, 10)])
        agent = FakeAgent({"variant": [OAK_PLANKS, STRIPPED_OAK]})
        report = run(env, CHEST_GOAL, agent)
        self.assertEqual(report.status, "succeeded", report.to_dict())
        self.assertEqual([call["choice"]["item"] for call in agent.calls], ["minecraft:chest", OAK_PLANKS])
        self.assertEqual(agent.calls[1]["choice"]["options"], [OAK_LOG, STRIPPED_OAK])
        crafts = [args for name, args in env.log if name == "craft"]
        self.assertEqual(crafts[0]["prefer"], [STRIPPED_OAK])

    def test_a_single_distinct_option_is_taken_by_the_code_without_calling_the_model(self):
        env = wood_env(self.STOCK)
        agent = FakeAgent({"variant": [SPRUCE_PLANKS]})
        agent.env = env
        goal_run = GoalRun(parse_goal(CHEST_GOAL, env.config), env, chooser=agent_choice_decider(agent), objective="x")
        choice = {"kind": "variant", "recipe": "r", "item": "a", "options": [SPRUCE_PLANKS]}
        goal_run.pending, goal_run.replan, goal_run.phase = [choice], lambda: None, "choose"
        goal_run.step()
        self.assertEqual(agent.calls, [])
        entry = goal_run.choice_log[0]
        self.assertEqual((entry["option"], entry["by"], entry["seconds"]), (SPRUCE_PLANKS, "code", 0.0))
        self.assertFalse(goal_run.refresh)  # aucun appel au modèle : rien à relire


class FreshReadAfterChoiceTests(unittest.TestCase):
    STOCK = [(OAK_LOG, 10), ("minecraft:spruce_log", 10)]

    def run_goal(self, cost):
        env = wood_env(self.STOCK, GapEnv)
        agent = TracingAgent({"variant": [SPRUCE_PLANKS]}, cost=cost)
        return env, run(env, CHEST_GOAL, agent, objective="Fabriquer un coffre en planches d'épicéa.")

    def test_the_simulation_reproduces_the_refusal_after_a_long_choice(self):
        env = wood_env(self.STOCK, GapEnv)
        env.aim, env.screen, env.station = ("chest", CHEST), "coffre", ("chest", CHEST)
        env.seen_at = env.clock
        env.clock += 9.4  # la phase de choix : plus de ``max_open_gap`` sans lecture
        outcome = env.propose("transfer_exact", {"direction": "take", "item": "minecraft:spruce_log", "quantity": 10})
        self.assertEqual((outcome.status, outcome.reason), ("refused", "Capacité indisponible dans cette session."))

    def test_a_long_choice_reopens_the_chest_instead_of_taking_blind(self):
        env, report = self.run_goal(cost=9.4)
        self.assertEqual((report.status, report.reason), ("succeeded", "goal_reached"), report.to_dict())
        self.assertEqual(inputs(env)[:4], ["target", "open", "close", "target"])
        self.assertEqual(inputs(env)[4], "open")
        self.assertEqual(inputs(env).index("transfer_exact"), 5)
        step = next(step for step in report.evidence["steps"] if step["name"] == "reopen_source")
        self.assertEqual(step["reason"], "open_chest_unidentified")
        self.assertEqual(env.stock()["minecraft:chest"], 1)

    def test_a_short_choice_reads_again_and_does_not_reopen(self):
        env, report = self.run_goal(cost=2.0)
        self.assertEqual(report.status, "succeeded", report.to_dict())
        self.assertEqual(inputs(env)[:3], ["target", "open", "transfer_exact"])  # le coffre reste ouvert
        self.assertNotIn("reopen_source", [step["name"] for step in report.evidence["steps"]])

    def test_a_fresh_reading_always_follows_the_choice_before_the_first_entry(self):
        for cost in (2.0, 9.4):
            with self.subTest(cost=cost):
                env, _ = self.run_goal(cost)
                trace = env.trace
                chosen = next(i for i, event in enumerate(trace) if event[0] == "choice")
                first_input = next(i for i, event in enumerate(trace) if i > chosen and event[0] == "input")
                reads = [event for event in trace[chosen + 1:first_input] if event[0] in ("observe", "inventory")]
                self.assertTrue(reads, trace)
                self.assertGreaterEqual(reads[0][1], trace[chosen][1])


if __name__ == "__main__":
    unittest.main()
