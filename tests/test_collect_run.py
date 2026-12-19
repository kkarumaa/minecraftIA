"""Lot R1 de « ramasser » : exécuteur ``CollectRun`` (``minecraftia.collect_run``) **en simulation** : joueur,
inventaire, objets au sol, terrain et horloge en mémoire derrière l'interface ``GoalEnv`` (+ ``read_player``). Aucune
entrée réelle, aucune fenêtre Minecraft."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from minecraftia.collect_drops import (
    CollectDropsGoal,
    CollectSettings,
    PlayerReading,
    in_pickup_box,
    parse_collect_goal,
)
from minecraftia.collect_run import CollectRun, announce_collect
from minecraftia.engine import Stopped
from minecraftia.goals import Outcome
from minecraftia.state import FocusLost, Uncertain, Zone
from minecraftia.terrain import Cell, TerrainMap
from test_sub_missions import Fixture, delegate, statuses

COBBLE, DIRT = "minecraft:cobblestone", "minecraft:dirt"
ZONE = Zone((100.5, 65.0, 100.5), (93, 62, 93), (112, 70, 112), 20, 2)
START = (100.5, 65.0, 100.5)
AT = (104, 65, 100)


def flat_terrain():
    """Sol plein à y = 64, deux cases vides au-dessus, de x = 95 à 110 et z = 95 à 106 (bloc ``AT`` déjà cassé)."""
    terrain = TerrainMap()
    for x in range(95, 111):
        for z in range(95, 107):
            terrain.observe((x, 64, z), "solid", "minecraft:stone", 0.0, "probe")
            for y in (65, 66):
                terrain.observe((x, y, z), "empty", None, 0.0, "probe")
    return terrain


class PickupEnv:
    """``GoalEnv`` simulé d'un ramassage : un joueur (36 cases), des objets au sol (``drops`` : bloc, objet, nombre,
    délai avant ramassage), une carte, une horloge. ``log`` : tous les pas proposés ; ``reads`` : les lectures de
    l'inventaire (source) ; ``waits`` : les attentes."""

    def __init__(self, *, position=START, player=None, drops=(), terrain=True, refuse=None, frozen=False,
                 fail_reads=None, picks_up=True, screen="jeu"):
        self.config = SimpleNamespace(zone=ZONE)
        self.version, self.stacks = "1.20.6", None
        self.position, self.screen, self.menu_kind = position, screen, None if screen == "jeu" else "chest"
        self.player = [None] * 36
        for index, cell in dict(player or {}).items():
            self.player[index] = cell
        self.clock = 1000.0
        self.log, self.reads, self.waits = [], [], []
        self.drops = [{"at": at, "item": item, "count": count, "ready": self.clock + delay, "taken": False}
                      for at, item, count, delay in drops]
        self.terrain = flat_terrain() if terrain else None
        self.refuse, self.frozen, self.picks_up = dict(refuse or {}), frozen, picks_up
        self.fail_reads = dict(fail_reads or {})  # ``(source, n-ième lecture de cette source)`` -> exception
        self.stop_flag = False
        self.stop_after_waits = None
        self.opened = None

    # -- interface GoalEnv -----------------------------------------------------------------------------------
    def now(self):
        return self.clock

    def check_stop(self):
        if self.stop_flag:
            raise Stopped("Arrêt (simulation).")

    def observe(self):
        reading = SimpleNamespace(screen=self.screen, position=self.position, target=None)
        return SimpleNamespace(reading=reading, menu_kind=self.menu_kind, cursor_empty=True)

    def walk_offered(self):
        return True

    def step_offered(self):
        return True

    def wait(self, seconds):
        self.check_stop()
        self.clock += seconds
        self.waits.append(seconds)
        if self.stop_after_waits is not None and len(self.waits) >= self.stop_after_waits:
            self.stop_flag = True
        self.pickups()

    def propose(self, name, args):
        self.log.append((name, args))
        if name in self.refuse:
            return self.refuse[name]
        if not self.frozen:
            if name == "walk_segment":
                self.position = (args["to"][0] + 0.5, self.position[1], args["to"][1] + 0.5)
            elif name == "step_segment":
                self.position = (args["to"][0] + 0.5, float(args["to"][1]), args["to"][2] + 0.5)
        return Outcome("confirmed")

    def read_player(self, source):
        self.reads.append(source)
        number = self.reads.count(source)
        failure = self.fail_reads.get((source, number))
        if failure is not None:
            raise failure
        slots = list(self.player)
        if source == "hotbar":
            slots[9:] = [False] * 27
        return PlayerReading(source, tuple(slots), selected=0, offhand=None, at=self.clock)

    # -- monde --------------------------------------------------------------------------------------------------
    def pickups(self):
        for drop in self.drops:
            if drop["taken"] or drop["ready"] > self.clock or not self.picks_up:
                continue
            if in_pickup_box(self.position, drop["at"]) and self.add(drop["item"], drop["count"]):
                drop["taken"] = True

    def add(self, item, count):
        for index, cell in enumerate(self.player):
            if cell is not None and cell[0] == item and cell[1] + count <= 64:
                self.player[index] = (item, cell[1] + count)
                return True
        for index, cell in enumerate(self.player):
            if cell is None:
                self.player[index] = (item, count)
                return True
        return False

    def inputs(self):
        return [name for name, _ in self.log]


def run_goal(env, goal=None, *, settings=None, **options):
    goal = goal or CollectDropsGoal(AT, COBBLE, 1)
    run = CollectRun(goal, env, settings=settings, **options)
    return run, run.run()


class SlowWalkEnv(PickupEnv):
    """La marche dure ``walk_seconds`` : le délai de ramassage s'écoule pendant ce temps."""

    walk_seconds = 2.0

    def propose(self, name, args):
        self.clock += self.walk_seconds
        return super().propose(name, args)


class SuccessTests(unittest.TestCase):
    def test_the_walk_counts_in_the_pickup_delay_and_an_early_read_concludes_nothing(self):
        env = SlowWalkEnv(drops=[(AT, COBBLE, 1, 0.5)])
        _, report = run_goal(env)
        self.assertEqual(report.reason, "drops_collected")
        self.assertEqual(env.waits, [0.1])
        late = SlowWalkEnv(drops=[(AT, COBBLE, 1, 2.6)])  # encore intouchable à la première lecture
        _, report = run_goal(late)
        self.assertEqual(report.reason, "drops_collected", report.evidence)

    def test_success_by_the_hotbar_after_one_approach_and_a_silent_wait(self):
        env = PickupEnv(drops=[(AT, COBBLE, 1, 0.5)])
        run, report = run_goal(env)
        self.assertEqual((report.status, report.reason), ("succeeded", "drops_collected"), report.evidence)
        self.assertEqual(report.produced, ({"item": COBBLE, "count": 1},))
        self.assertEqual(env.inputs(), ["walk_segment"])  # une seule entrée : l'approche
        self.assertEqual(env.reads, ["full", "hotbar"])  # avant complet, après par la barre (rangement prévu : case 0)
        self.assertEqual(env.waits, [1.0])
        self.assertEqual(report.actions_used, 1)
        evidence = report.evidence
        self.assertEqual((evidence["before"]["source"], evidence["after"]["source"]), ("full", "hotbar"))
        self.assertEqual(evidence["gain"], {COBBLE: 1})
        self.assertEqual(evidence["drop_fate"], "collected")
        self.assertEqual(evidence["waited_seconds"], 1.0)
        self.assertTrue(in_pickup_box(env.position, AT))
        self.assertEqual(evidence["pickup_column"], [int(env.position[0]), int(env.position[2])])
        self.assertTrue(evidence["steps"])
        self.assertEqual(run.phase, "read_after")

    def test_success_by_the_full_inventory_when_the_hotbar_is_full(self):
        env = PickupEnv(player={i: (DIRT, 1) for i in range(9)}, drops=[(AT, COBBLE, 1, 0.0)])
        _, report = run_goal(env)
        self.assertEqual(report.status, "succeeded", report.evidence)
        self.assertEqual(env.reads, ["full", "full"])  # le premier rangement libre est la case 9 : hors de la barre
        self.assertEqual(report.evidence["after"]["source"], "full")

    def test_already_in_the_box_sends_no_input_at_all(self):
        env = PickupEnv(position=(104.5, 65.0, 100.5), drops=[(AT, COBBLE, 2, 0.0)])
        _, report = run_goal(env, CollectDropsGoal(AT, COBBLE, 2))
        self.assertEqual((report.status, report.actions_used, env.inputs()), ("succeeded", 0, []))

    def test_a_larger_gain_and_other_gains_are_noted(self):
        env = PickupEnv(drops=[(AT, COBBLE, 3, 0.0), (AT, DIRT, 2, 0.0)])
        _, report = run_goal(env, CollectDropsGoal(AT, COBBLE, 2))
        self.assertEqual(report.status, "succeeded", report.evidence)
        self.assertEqual(report.evidence["notes"], ["other_gains", "more_than_expected"])
        self.assertEqual(report.evidence["other_gains"], {DIRT: 2})
        self.assertEqual(report.produced, ({"item": COBBLE, "count": 3},))

    def test_without_an_item_any_gain_confirms_by_the_full_inventory(self):
        env = PickupEnv(drops=[(AT, DIRT, 2, 0.0)])
        _, report = run_goal(env, CollectDropsGoal(AT))
        self.assertEqual((report.status, report.evidence["notes"]), ("succeeded", ["item_uncertain"]))
        self.assertEqual(env.reads, ["full", "full"])

    def test_a_reading_failure_of_the_hotbar_falls_back_to_the_full_inventory(self):
        env = PickupEnv(drops=[(AT, COBBLE, 1, 0.0)], fail_reads={("hotbar", 1): Uncertain("barre masquée")})
        _, report = run_goal(env)
        self.assertEqual(report.status, "succeeded", report.evidence)
        self.assertEqual(env.reads, ["full", "hotbar", "full"])

    def test_an_item_arriving_after_the_first_read_is_found_by_a_later_one(self):
        env = PickupEnv(drops=[(AT, COBBLE, 1, 1.7)])
        _, report = run_goal(env)
        self.assertEqual(report.status, "succeeded", report.evidence)
        self.assertEqual(env.waits, [1.0, 1.5])  # recherche : fin de l'attente sans lecture, preuve finale ensuite
        self.assertEqual(report.evidence["waited_seconds"], 2.5)


class SeriesEnv(PickupEnv):
    """``PickupEnv`` avec la mémoire de la dernière lecture complète valide (``known_inventory``), comme
    ``ScreenGoalEnv`` : les lectures complètes la posent, ``forget_inventory`` l'oublie."""

    def __init__(self, *args, known=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.known = known
        self.forgotten = 0

    def read_player(self, source):
        reading = super().read_player(source)
        if source == "full":
            self.known = reading
        return reading

    def known_inventory(self):
        return self.known

    def forget_inventory(self):
        self.known, self.forgotten = None, self.forgotten + 1


class SeriesTests(unittest.TestCase):
    """Preuve par l'inventaire **une seule fois, à la fin de la série** (décision du joueur, 2026-12-18)."""

    def test_a_valid_reference_replaces_the_before_menu_reading(self):
        env = SeriesEnv(drops=[(AT, COBBLE, 1, 0.0)])
        reference = env.read_player("full")
        env.reads.clear()
        _, report = run_goal(env)
        self.assertEqual(report.status, "succeeded", report.evidence)
        self.assertEqual(env.reads, ["hotbar"])  # aucune ouverture de menu : référence connue, preuve par la barre
        self.assertTrue(report.evidence["reference"])
        self.assertEqual(report.evidence["before"]["source"], reference.source)

    def test_without_a_valid_reference_one_full_reading_starts_the_series(self):
        env = SeriesEnv(drops=[(AT, COBBLE, 1, 0.0)])
        _, report = run_goal(env)
        self.assertEqual(env.reads[0], "full")
        self.assertFalse(report.evidence["reference"])

    def test_a_stale_reference_is_not_used(self):
        env = SeriesEnv(drops=[(AT, COBBLE, 1, 0.0)])
        env.read_player("full")
        env.clock += 10_000.0
        env.reads.clear()
        run_goal(env)
        self.assertEqual(env.reads[0], "full")

    def test_a_non_final_collect_opens_no_menu_and_proves_nothing(self):
        env = SeriesEnv(drops=[(AT, COBBLE, 1, 0.0)])
        env.read_player("full")
        env.reads.clear()
        _, report = run_goal(env, CollectDropsGoal(AT, COBBLE, 1, final=False))
        self.assertEqual((report.status, report.reason), ("succeeded", "drops_pending_proof"))
        self.assertEqual(env.reads, ["hotbar"])  # indice sans menu
        self.assertEqual(report.produced, ())
        self.assertEqual(report.evidence["proof"], "deferred")
        self.assertEqual(report.evidence["hotbar_hint"]["gain"], {COBBLE: 1})
        self.assertEqual(env.forgotten, 0)  # la référence de la série reste celle du départ

    def test_a_non_final_collect_with_an_unreadable_hotbar_still_opens_no_menu(self):
        env = SeriesEnv(drops=[(AT, COBBLE, 1, 0.0)], fail_reads={("hotbar", 1): Uncertain("barre masquée")})
        env.read_player("full")
        env.reads.clear()
        _, report = run_goal(env, CollectDropsGoal(AT, COBBLE, 1, final=False))
        self.assertEqual((report.status, report.reason), ("succeeded", "drops_pending_proof"))
        self.assertEqual(env.reads, ["hotbar"])
        self.assertIsNone(report.evidence["hotbar_hint"])

    def test_a_series_is_proven_once_at_the_end_against_the_series_start(self):
        env = SeriesEnv(drops=[(AT, COBBLE, 1, 0.0), ((104, 65, 101), COBBLE, 1, 0.0)])
        _, first = run_goal(env, CollectDropsGoal(AT, COBBLE, 2, final=False))
        self.assertEqual(first.reason, "drops_pending_proof")
        _, last = run_goal(env, CollectDropsGoal((104, 65, 101), COBBLE, 2))
        self.assertEqual((last.status, last.reason), ("succeeded", "drops_collected"), last.evidence)
        self.assertEqual(last.produced, ({"item": COBBLE, "count": 2},))  # le gain de toute la série
        self.assertEqual(env.reads.count("full"), 1)  # une seule ouverture du menu, au début de la série

    def test_a_proof_by_the_hotbar_makes_the_reference_obsolete(self):
        env = SeriesEnv(drops=[(AT, COBBLE, 1, 0.0)])
        env.read_player("full")
        run_goal(env)
        self.assertEqual(env.forgotten, 1)
        self.assertIsNone(env.known_inventory())

    def test_an_env_without_a_reference_memory_keeps_the_previous_behaviour(self):
        env = PickupEnv(drops=[(AT, COBBLE, 1, 0.5)])
        _, report = run_goal(env)
        self.assertEqual(env.reads, ["full", "hotbar"])
        self.assertFalse(report.evidence["reference"])


class MissingTests(unittest.TestCase):
    def test_a_partial_gain_succeeds_with_the_shortfall_and_is_never_resent(self):
        env = PickupEnv(drops=[(AT, COBBLE, 2, 0.0)])
        _, report = run_goal(env, CollectDropsGoal(AT, COBBLE, 3))
        self.assertEqual((report.status, report.reason), ("succeeded", "drops_partial"))
        self.assertEqual(report.produced, ({"item": COBBLE, "count": 2},))
        self.assertEqual(report.missing, ({"item": COBBLE, "count": 1},))
        self.assertEqual(report.evidence["missing_count"], 1)
        self.assertEqual(report.evidence["drop_fate"], "unknown")
        self.assertIn("despawned", report.evidence["possible_causes"])
        self.assertEqual(env.inputs(), ["walk_segment"])

    def test_a_zero_gain_waits_the_timeout_without_a_loop_or_a_new_walk(self):
        env = PickupEnv(drops=[(AT, COBBLE, 1, 99.0)])
        _, report = run_goal(env, settings=CollectSettings(search_moves=0))  # sans recherche : comportement d'avant
        self.assertEqual((report.status, report.reason), ("blocked", "drops_missing"))
        self.assertEqual(report.produced, ())
        self.assertEqual(env.inputs(), ["walk_segment"])  # pas de nouvelle marche, pas de renvoi
        self.assertEqual(sum(env.waits), 2.5)  # exactement ``pickup_timeout``
        self.assertEqual(report.evidence["waited_seconds"], 2.5)
        self.assertEqual(report.evidence["gain"], {})
        self.assertLessEqual(len(env.reads), 1 + 6)

    def test_an_item_that_is_nowhere_in_the_inventory_never_confirms_by_a_neighbour_stack(self):
        env = PickupEnv(player={4: (COBBLE, 10)}, drops=[(AT, COBBLE, 1, 99.0)])
        _, report = run_goal(env)
        self.assertEqual(report.reason, "drops_missing")  # le stock déjà présent ne compte pas

    def test_a_full_inventory_blocks_before_any_input(self):
        env = PickupEnv(player={i: (DIRT, 1) for i in range(36)}, drops=[(AT, COBBLE, 1, 0.0)])
        _, report = run_goal(env)
        self.assertEqual((report.status, report.reason), ("blocked", "inventory_full"))
        self.assertEqual((env.inputs(), env.reads, env.waits), ([], ["full"], []))

    def test_a_partial_stack_of_the_item_gives_room_in_an_otherwise_full_inventory(self):
        player = {i: (DIRT, 1) for i in range(36)}
        player[20] = (COBBLE, 10)
        env = PickupEnv(player=player, drops=[(AT, COBBLE, 1, 0.0)])
        env.stacks = SimpleNamespace(limit=lambda item, version: 64)
        _, report = run_goal(env)
        self.assertEqual(report.status, "succeeded", report.evidence)


class RefusalTests(unittest.TestCase):
    def test_a_position_out_of_the_zone_is_refused_without_a_read_or_an_input(self):
        env = PickupEnv()
        _, report = run_goal(env, CollectDropsGoal((140, 65, 100), COBBLE, 1))
        self.assertEqual((report.status, report.reason), ("blocked", "out_of_zone"))
        self.assertEqual((env.inputs(), env.reads), ([], []))

    def test_too_far_is_refused_without_an_input(self):
        env = PickupEnv()
        _, report = run_goal(env, settings=CollectSettings(max_distance=3.0))
        self.assertEqual((report.status, report.reason), ("blocked", "too_far"))
        self.assertEqual(env.inputs(), [])

    def test_a_menu_left_open_is_never_closed_by_the_goal(self):
        env = PickupEnv(screen="coffre")
        _, report = run_goal(env)
        self.assertEqual((report.status, report.reason), ("blocked", "unexpected_screen"))
        self.assertEqual((env.inputs(), env.reads), ([], []))

    def test_a_backend_without_a_player_reader_is_refused(self):
        env = PickupEnv()
        env.read_player = None
        _, report = run_goal(env)
        self.assertEqual((report.status, report.reason), ("blocked", "inventory_reader_unavailable"))

    def test_a_blocked_path_stops_after_two_steps_without_progress(self):
        env = PickupEnv(frozen=True)
        _, report = run_goal(env)
        self.assertEqual((report.status, report.reason), ("blocked", "path_blocked"))
        self.assertEqual(env.inputs(), ["walk_segment", "walk_segment"])
        self.assertEqual(env.waits, [])

    def test_a_blocked_path_without_a_map_stops_after_one_step(self):
        env = PickupEnv(frozen=True, terrain=False)
        _, report = run_goal(env)
        self.assertEqual((report.reason, env.inputs()), ("path_blocked", ["walk_segment"]))

    def test_without_a_map_the_straight_line_approach_still_arrives(self):
        env = PickupEnv(terrain=False, drops=[(AT, COBBLE, 1, 0.0)])
        _, report = run_goal(env)
        self.assertEqual(report.status, "succeeded", report.evidence)

    def test_an_engine_refusal_is_not_in_position_and_never_resent(self):
        refused = Outcome("refused", "L'arrivée du tronçon sort de la zone autorisée (avec marge).", "precondition")
        env = PickupEnv(refuse={"walk_segment": refused})
        _, report = run_goal(env)
        self.assertEqual((report.status, report.reason), ("blocked", "not_in_position"))
        self.assertEqual(env.inputs(), ["walk_segment"])
        self.assertIn("zone", report.evidence["engine_reason"])

    def test_at_night_the_engine_refusal_of_a_walk_away_from_the_bed_blocks(self):
        night = Outcome("refused", "De nuit, seul un trajet qui rapproche du lit est permis.", "precondition")
        env = PickupEnv(refuse={"walk_segment": night})
        _, report = run_goal(env)
        self.assertEqual((report.reason, env.inputs()), ("not_in_position", ["walk_segment"]))
        self.assertIn("nuit", report.evidence["engine_reason"])

    def test_a_map_without_any_known_route_is_not_in_position(self):
        env = PickupEnv()
        env.terrain = TerrainMap()  # le départ est un îlot : tout autour, des trous connus
        for x in range(95, 111):
            for z in range(95, 107):
                env.terrain.observe((x, 64, z), "empty" if (x, z) != (100, 100) else "solid",
                                    None if (x, z) != (100, 100) else "minecraft:stone", 0.0, "probe")
        _, report = run_goal(env, CollectDropsGoal(AT, COBBLE, 1))
        self.assertEqual((report.status, report.reason), ("blocked", "not_in_position"))
        self.assertIn("no_route", report.evidence["detail"])
        self.assertEqual(env.inputs(), [])


class UncertainTests(unittest.TestCase):
    def test_an_unreadable_after_inventory_is_uncertain_and_nothing_is_resent(self):
        env = PickupEnv(drops=[(AT, COBBLE, 1, 0.0)],
                        fail_reads={("hotbar", 1): Uncertain("barre"), ("full", 2): Uncertain("menu illisible")})
        _, report = run_goal(env)
        self.assertEqual((report.status, report.reason), ("uncertain", "inventory_unproven"))
        self.assertEqual(env.inputs(), ["walk_segment"])
        self.assertEqual(report.evidence["drop_fate"], "unknown")
        self.assertIn("menu illisible", report.evidence["detail"])

    def test_an_emergency_stop_during_the_wait_is_reported_without_further_input(self):
        env = PickupEnv(drops=[(AT, COBBLE, 1, 0.0)])
        env.stop_flag = False
        run = CollectRun(CollectDropsGoal(AT, COBBLE, 1), env)
        while run.phase != "wait":
            self.assertIsNone(run.step())
        env.stop_flag = True
        report = run.step()
        self.assertEqual((report.status, report.reason), ("blocked", "stopped"))
        self.assertEqual(env.inputs(), ["walk_segment"])
        self.assertEqual(env.reads, ["full"])

    def test_a_lost_focus_while_reading_is_reported(self):
        env = PickupEnv(drops=[(AT, COBBLE, 1, 0.0)], fail_reads={("hotbar", 1): FocusLost("fenêtre")})
        _, report = run_goal(env)
        self.assertEqual((report.status, report.reason), ("blocked", "focus_lost"))
        self.assertEqual(env.inputs(), ["walk_segment"])

    def test_abort_sends_nothing_and_keeps_the_cancellation(self):
        env = PickupEnv()
        run = CollectRun(CollectDropsGoal(AT, COBBLE, 1), env)
        report = run.abort("cancelled", close_menu=True)
        self.assertEqual((report.status, report.reason, run.phase), ("blocked", "cancelled", "start"))
        self.assertEqual((env.inputs(), env.reads), ([], []))
        self.assertIs(run.abort("stopped"), report)  # idempotent


class InterfaceTests(unittest.TestCase):
    def test_progress_and_journal_are_readable_without_any_read(self):
        env = PickupEnv(drops=[(AT, COBBLE, 1, 0.0)])
        run = CollectRun(CollectDropsGoal(AT, COBBLE, 1), env)
        run.step()
        progress = run.progress()
        self.assertEqual((progress["phase"], progress["actions_used"], env.reads), ("read_before", 0, []))
        run.run()
        names = [step["name"] for step in run.journal()]
        self.assertIn("walk_segment", names)
        self.assertNotIn("wait", names)

    def test_the_announced_delay_is_bounded_and_has_the_goal_announce_shape(self):
        announce = announce_collect(CollectDropsGoal(AT, COBBLE, 1))
        self.assertEqual(set(announce), {"deadline_seconds", "next_poll_seconds", "actions_bound", "cook_seconds"})
        self.assertTrue(30.0 < announce["deadline_seconds"] <= 200.0)
        self.assertGreaterEqual(announce["next_poll_seconds"], 2.0)

    def test_a_parsed_goal_runs(self):
        goal = parse_collect_goal({"kind": "collect_drops", "at": list(AT), "item": "cobblestone", "quantity": 1},
                                  SimpleNamespace(zone=ZONE))
        env = PickupEnv(drops=[(AT, COBBLE, 1, 0.0)])
        _, report = run_goal(env, goal)
        self.assertEqual(report.status, "succeeded")

    def test_goals_run_goal_dispatches_a_collect_goal(self):
        from minecraftia.goals import run_goal as goals_run_goal

        env = PickupEnv(drops=[(AT, COBBLE, 1, 0.0)])
        report = goals_run_goal(env, {"kind": "collect_drops", "at": list(AT), "item": "cobblestone", "quantity": 1})
        self.assertEqual((report.status, report.reason), ("succeeded", "drops_collected"), report.evidence)

    def test_screen_sessions_carry_the_configured_settings(self):
        import json
        import tempfile

        sys.path.insert(0, str(ROOT / "scripts"))
        from mc import with_collect_settings

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text(json.dumps({"collect_drops": {"pickup_delay": 1.5}}), encoding="utf-8")
            session = with_collect_settings(SimpleNamespace(), path)
            self.assertEqual(session.collect_settings.pickup_delay, 1.5)
            self.assertEqual(with_collect_settings(SimpleNamespace(), None).collect_settings, CollectSettings())

    def test_the_action_budget_applies_to_the_approach(self):
        env = PickupEnv(frozen=True, terrain=False)
        _, report = run_goal(env, max_actions=1)
        self.assertIn(report.reason, ("path_blocked", "actions_budget_exhausted"))


class DelegateTests(Fixture, unittest.TestCase):
    """``delegate`` d'un but ``collect_drops`` par le serveur JSON : vraie ``ManagedSession`` et mémoire SQLite,
    environnement de ramassage simulé (le lecteur d'inventaire du backend écran n'existe pas encore : lot R2)."""

    KIND = "json"
    GOAL = {"kind": "collect_drops", "at": list(AT), "item": "cobblestone", "quantity": 1}

    def test_a_collect_goal_answers_at_once_then_succeeds_without_a_recipe_book(self):
        rig, env = self.rig(), PickupEnv(drops=[(AT, COBBLE, 1, 0.0)])
        rig.session.goal_env_factory = lambda performer: env
        rig.session.recipe_book = None
        replies = self.serve(rig, [delegate("sub", self.GOAL), *statuses(40)])
        first = replies[0].value
        self.assertEqual((first["status"], first["kind"], first["phase"]), ("in_progress", "goal", "start"))
        self.assertTrue(first["deadline_seconds"] > 0 and first["next_poll_seconds"] > 0)
        final = replies[-1].value
        self.assertEqual((final["status"], final["result"]["status"]), ("succeeded", "succeeded"), final["result"])
        report = final["result"]["report"]
        self.assertEqual((report["reason"], report["produced"]), ("drops_collected", [{"item": COBBLE, "count": 1}]))
        self.assertEqual(report["evidence"]["gain"], {COBBLE: 1})
        self.assertEqual(env.inputs(), ["walk_segment"])
        self.assertEqual(self.record(rig)["status"], "succeeded")

    def test_a_blocked_collect_goal_is_recorded_blocked(self):
        rig, env = self.rig(), PickupEnv(drops=[(AT, COBBLE, 1, 99.0)])
        rig.session.goal_env_factory = lambda performer: env
        replies = self.serve(rig, [delegate("sub", self.GOAL), *statuses(40)])
        final = replies[-1].value
        self.assertEqual((final["status"], final["result"]["report"]["reason"]), ("blocked", "drops_missing"))

    def test_an_invalid_collect_goal_is_refused_at_once_without_a_row(self):
        rig = self.rig()
        replies = self.serve(rig, [delegate("bad", {**self.GOAL, "at": [200, 65, 100]}),
                                   delegate("bad2", {**self.GOAL, "quantity": 0}),
                                   delegate("bad3", {**self.GOAL, "extra": 1})])
        for reply in replies:
            self.assertEqual(reply.error["code"], "invalid_goal", reply.error)
        for request_id in ("bad", "bad2", "bad3"):
            self.assertIsNone(self.record(rig, request_id))
        self.assertFalse(rig.session.busy())


class RollEnv(PickupEnv):
    """``PickupEnv`` où l'on ramasse aussi **pendant un déplacement** (objet roulé que la marche rejoint) et où un
    déplacement coûte ``move_seconds`` ; ``stop_after_moves`` : arrêt d'urgence après ce nombre de déplacements."""

    def __init__(self, *args, move_seconds=0.0, stop_after_moves=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.move_seconds, self.stop_after_moves = move_seconds, stop_after_moves

    def propose(self, name, args):
        self.check_stop()
        outcome = super().propose(name, args)
        self.clock += self.move_seconds
        self.pickups()
        if self.stop_after_moves is not None and len(self.log) >= self.stop_after_moves:
            self.stop_flag = True
        return outcome


ROLLED = (104, 65, 98)  # roulé de 2 blocs : hors de portée depuis la colonne du bloc cassé (centre à 2,0 blocs)


def put(terrain, key, state, block=None):
    """Case posée telle quelle sur la carte (``observe`` ne remplace pas une case connue sans la rendre douteuse)."""
    terrain.cells[key] = Cell(state, block, 0.0, "probe")


class SearchTests(unittest.TestCase):
    """Essai 10.97 : aller dans la colonne du bloc cassé, puis chercher de façon bornée sans lecture de menu."""

    def test_the_player_stands_in_the_column_of_the_broken_block(self):
        env = RollEnv(drops=[(AT, COBBLE, 1, 0.0)])
        _, report = run_goal(env)
        self.assertEqual(report.status, "succeeded", report.evidence)
        self.assertEqual((int(env.position[0]), int(env.position[2])), (AT[0], AT[2]))
        self.assertEqual(report.evidence["pickup_column"], [AT[0], AT[2]])
        self.assertTrue(report.evidence["column_mode"])
        self.assertNotIn("searched_columns", report.evidence)

    def test_an_item_rolled_into_a_neighbour_column_is_found(self):
        env = RollEnv(drops=[(ROLLED, COBBLE, 1, 0.0)])
        _, report = run_goal(env)
        self.assertEqual((report.status, report.reason), ("succeeded", "drops_collected"), report.evidence)
        self.assertEqual(report.produced, ({"item": COBBLE, "count": 1},))
        self.assertEqual(env.inputs(), ["walk_segment", "walk_segment"])  # approche, puis un seul pas de recherche
        self.assertEqual(report.evidence["searched_columns"], [{"column": [AT[0], AT[2] - 1], "reached": True}])
        self.assertEqual(report.evidence["search"]["ended"], "found")
        self.assertEqual(env.reads.count("full"), 2)  # avant, première attente : aucune lecture complète ensuite

    def test_the_search_reads_no_menu_between_steps_and_proves_once_at_the_end(self):
        env = RollEnv(drops=[(AT, COBBLE, 1, 99.0)])
        _, report = run_goal(env)
        self.assertEqual((report.status, report.reason), ("blocked", "drops_missing"), report.evidence)
        first_poll = env.reads.index("full", 1)
        self.assertEqual(set(env.reads[first_poll + 1:-1]), {"hotbar"})  # que des indices sans menu
        self.assertEqual(env.reads[-1], "full")  # la preuve finale
        self.assertEqual(env.reads.count("full"), 3)  # avant, première attente, fin
        self.assertEqual(sum(env.waits), 2.5)

    def test_an_exhausted_search_reports_the_visited_columns(self):
        env = RollEnv(drops=[(AT, COBBLE, 1, 99.0)])
        _, report = run_goal(env)
        evidence = report.evidence
        self.assertEqual(len(evidence["searched_columns"]), 8)
        self.assertTrue(all(entry["reached"] for entry in evidence["searched_columns"]))
        self.assertEqual(len({tuple(entry["column"]) for entry in evidence["searched_columns"]}), 8)
        self.assertEqual(evidence["search"]["moves"], 8)
        self.assertIn("item_rolled_beyond_search", evidence["possible_causes"])
        self.assertEqual(env.inputs().count("walk_segment"), 1 + 8)
        self.assertEqual(report.actions_used, 9)

    def test_the_search_order_is_deterministic(self):
        runs = []
        for _ in range(2):
            env = RollEnv(drops=[(AT, COBBLE, 1, 99.0)])
            _, report = run_goal(env)
            runs.append([entry["column"] for entry in report.evidence["searched_columns"]])
        self.assertEqual(runs[0], runs[1])

    def test_the_search_is_bounded_by_the_number_of_moves(self):
        env = RollEnv(drops=[(AT, COBBLE, 1, 99.0)])
        _, report = run_goal(env, settings=CollectSettings(search_moves=3))
        self.assertEqual(env.inputs().count("walk_segment"), 1 + 3)
        self.assertEqual(report.evidence["search"]["ended"], "moves_exhausted")
        self.assertEqual(report.reason, "drops_missing")

    def test_the_search_is_bounded_by_its_duration(self):
        env = RollEnv(drops=[(AT, COBBLE, 1, 99.0)], move_seconds=10.0)
        _, report = run_goal(env, settings=CollectSettings(search_seconds=15.0))
        self.assertEqual(report.evidence["search"]["ended"], "time_exhausted")
        self.assertEqual(env.inputs().count("walk_segment"), 1 + 2)

    def test_an_unsafe_neighbour_column_is_never_visited(self):
        env = RollEnv(drops=[(AT, COBBLE, 1, 99.0)])
        put(env.terrain, (AT[0], 64, AT[2] - 1), "empty")  # trou au nord
        _, report = run_goal(env)
        visited = [tuple(entry["column"]) for entry in report.evidence["searched_columns"]]
        self.assertNotIn((AT[0], AT[2] - 1), visited)
        self.assertEqual(len(visited), 7)

    def test_an_unknown_ground_neighbour_is_visited_carefully_and_so_is_an_unknown_origin_floor(self):
        env = RollEnv(drops=[(AT, COBBLE, 1, 99.0)])
        env.terrain.cells.pop((AT[0], 64, AT[2]))  # sol sous le bloc cassé non observé
        env.terrain.cells.pop((AT[0], 64, AT[2] - 1))  # sol de la colonne nord non observé
        _, report = run_goal(env)
        self.assertTrue(report.evidence["column_mode"], report.evidence)
        visited = [tuple(entry["column"]) for entry in report.evidence["searched_columns"]]
        self.assertIn((AT[0], AT[2] - 1), visited)
        self.assertEqual(len(visited), 8)

    def test_a_known_obstacle_neighbour_is_never_visited(self):
        env = RollEnv(drops=[(AT, COBBLE, 1, 99.0)])
        put(env.terrain, (AT[0] + 1, 65, AT[2]), "solid", "minecraft:stone")  # mur à l'est
        _, report = run_goal(env)
        visited = [tuple(entry["column"]) for entry in report.evidence["searched_columns"]]
        self.assertNotIn((AT[0] + 1, AT[2]), visited)

    def test_a_planned_full_read_gives_no_hint_so_no_menu_and_no_hotbar_read_during_the_search(self):
        env = RollEnv(player={i: (DIRT, 1) for i in range(9)}, drops=[(AT, COBBLE, 1, 99.0)])
        _, report = run_goal(env)
        self.assertEqual(report.reason, "drops_missing")
        self.assertEqual(env.reads, ["full", "full", "full"])

    def test_a_non_final_collect_never_searches(self):
        env = RollEnv(drops=[(ROLLED, COBBLE, 1, 0.0)])
        _, report = run_goal(env, CollectDropsGoal(AT, COBBLE, 1, final=False))
        self.assertEqual(report.reason, "drops_pending_proof")
        self.assertEqual(env.inputs(), ["walk_segment"])

    def test_a_partial_gain_does_not_search(self):
        env = RollEnv(drops=[(AT, COBBLE, 1, 0.0), (ROLLED, COBBLE, 1, 0.0)])
        _, report = run_goal(env, CollectDropsGoal(AT, COBBLE, 2))
        self.assertEqual((report.status, report.reason), ("succeeded", "drops_partial"))
        self.assertEqual(env.inputs(), ["walk_segment"])

    def series(self, env, expected, **settings):
        goal = CollectDropsGoal(AT, COBBLE, 1)
        run = CollectRun(goal, env, settings=CollectSettings(**settings))
        run.expected = expected
        return run.run()

    def test_a_series_searches_for_the_items_still_missing(self):
        env = RollEnv(drops=[(AT, COBBLE, 1, 0.0), (ROLLED, COBBLE, 1, 0.0)])
        report = self.series(env, (COBBLE, 2))
        self.assertEqual((report.status, report.reason), ("succeeded", "drops_collected"), report.evidence)
        self.assertEqual(report.evidence["gain"], {COBBLE: 2})
        self.assertEqual(report.evidence["search"]["ended"], "found")

    def test_a_series_counts_what_the_search_did_not_find(self):
        env = RollEnv(drops=[(AT, COBBLE, 1, 0.0)])
        report = self.series(env, (COBBLE, 2))
        self.assertEqual((report.status, report.reason), ("succeeded", "drops_partial"), report.evidence)
        self.assertEqual((report.evidence["missing_count"], report.evidence["search"]["moves"]), (1, 8))

    def test_a_block_that_gives_another_item_is_not_counted(self):
        env = RollEnv(drops=[(AT, COBBLE, 1, 0.0)])
        report = self.series(env, ("minecraft:stone", 2))
        self.assertEqual((report.reason, env.inputs()), ("drops_collected", ["walk_segment"]), report.evidence)

    def test_an_unsafe_origin_column_keeps_the_previous_behaviour(self):
        for label, prepare in (("plein", lambda t: put(t, AT, "solid", "minecraft:stone")),
                               ("trou", lambda t: put(t, (AT[0], 64, AT[2]), "empty")),
                               ("tête obstruée", lambda t: put(t, (AT[0], 66, AT[2]), "solid")),
                               ("inconnu", lambda t: t.cells.pop(AT))):
            with self.subTest(label):
                env = RollEnv(drops=[(AT, COBBLE, 1, 99.0)])
                prepare(env.terrain)
                _, report = run_goal(env)
                self.assertEqual(report.reason, "drops_missing")
                self.assertFalse(report.evidence["column_mode"])
                self.assertNotIn("searched_columns", report.evidence)
                self.assertEqual(env.inputs(), ["walk_segment"])
                self.assertTrue(in_pickup_box(env.position, AT))

    def test_without_a_terrain_map_the_previous_behaviour_is_kept(self):
        env = RollEnv(drops=[(AT, COBBLE, 1, 99.0)], terrain=False)
        _, report = run_goal(env)
        self.assertFalse(report.evidence["column_mode"])
        self.assertEqual(env.inputs(), ["walk_segment"])

    def test_a_player_already_in_the_box_but_not_the_column_still_walks_into_the_column(self):
        env = RollEnv(position=(105.9, 65.0, 100.5), drops=[(AT, COBBLE, 1, 0.0)])
        _, report = run_goal(env)
        self.assertEqual(report.status, "succeeded", report.evidence)
        self.assertEqual(env.inputs(), ["walk_segment"])
        self.assertEqual(report.evidence["pickup_column"], [AT[0], AT[2]])

    def test_an_emergency_stop_during_the_search_sends_no_further_input(self):
        env = RollEnv(drops=[(AT, COBBLE, 1, 99.0)], stop_after_moves=3)  # approche + 2 pas de recherche
        _, report = run_goal(env)
        self.assertEqual((report.status, report.reason), ("blocked", "stopped"))
        self.assertEqual(env.inputs().count("walk_segment"), 3)
        self.assertEqual(env.reads.count("full"), 2)  # jamais de preuve finale après l'arrêt

    def test_a_refused_search_move_ends_only_that_column(self):
        env = RollEnv(drops=[(AT, COBBLE, 1, 99.0)])
        outcomes = []
        original = env.propose

        def propose(name, args):
            outcomes.append(name)
            if len(outcomes) == 2:  # le premier pas de recherche est refusé
                return Outcome("refused", reason="obstacle", code="refused")
            return original(name, args)

        env.propose = propose
        _, report = run_goal(env)
        self.assertEqual(report.reason, "drops_missing")
        columns = report.evidence["searched_columns"]
        self.assertEqual((columns[0]["reached"], columns[0]["refused"]), (False, "engine_refused"))
        self.assertGreater(len(columns), 1)  # la recherche continue avec la colonne suivante
        self.assertTrue(any(entry["reached"] for entry in columns))
        self.assertEqual(env.reads[-1], "full")

    def test_a_learned_nothing_needs_the_whole_ring_to_have_been_visited(self):
        env = RollEnv(drops=[(AT, COBBLE, 1, 99.0)])
        learned = []
        env.learn_drop = lambda at, gain, nothing=False: learned.append((at, gain, nothing))
        run_goal(env)
        self.assertEqual(learned, [(AT, {}, True)])
        env = RollEnv(drops=[(AT, COBBLE, 1, 99.0)])
        env.learn_drop = lambda at, gain, nothing=False: learned.append((at, gain, nothing))
        run_goal(env, settings=CollectSettings(search_moves=3))
        self.assertEqual(len(learned), 1)  # recherche incomplète : rien n'est appris

    def test_the_announce_counts_the_search(self):
        plain = announce_collect(CollectDropsGoal(AT, COBBLE, 1), CollectSettings(search_moves=0))
        searching = announce_collect(CollectDropsGoal(AT, COBBLE, 1))
        self.assertEqual(searching["actions_bound"], plain["actions_bound"] + 8)
        self.assertGreater(searching["deadline_seconds"], plain["deadline_seconds"])


if __name__ == "__main__":
    unittest.main()
