"""But ``move_to`` (BUT-01, BUT-03, BUT-05, BUT-07) **en simulation** : paramètres, trajets, chaque motif, mise au sec,
schéma MCP. Monde et durées de ``travel_sim`` ; aucune fenêtre, aucune entrée réelle."""

import math
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from goal_sim import FindSimulation, find_config
from minecraftia.engine import RULES
from minecraftia.goals import Outcome, parse_goal, run_goal
from minecraftia.mcp import GOAL
from minecraftia.move_run import MoveRun, parse_move_goal
from minecraftia.screen_observation import ScreenUncertain
from minecraftia.state import Uncertain
from minecraftia.travel_run import (
    LEAVE_SLICE,
    MAX_CROSSINGS,
    MAX_LOOKS,
    MAX_LOST,
    MAX_SURFACE_LOOKS,
    STAY_SLICE,
)
from minecraftia.water_map import DRY
from test_sub_missions import Fixture, delegate, statuses
from travel_sim import START, STONE, ZONE, RiverEnv, failed, report, river

AT = (112, 65, 100)
CONFIG = SimpleNamespace(zone=ZONE)
RIVER = river(104, 108)


def move(env, at=AT, **goal):
    run = MoveRun(parse_move_goal({"kind": "move_to", "at": list(at), **goal}, CONFIG), env)
    return run.run()


class MoveCase(unittest.TestCase):
    def ends(self, found, status, reason, in_water=False):
        evidence = found.evidence
        self.assertEqual((found.status, found.reason, evidence["in_water"]), (status, reason, in_water), evidence)
        self.assertEqual((evidence["in_boat"], evidence["boat_left"]), (False, None))
        self.assertEqual(len(evidence["position"]), 3)
        return evidence


class ParseTests(unittest.TestCase):
    def test_at_and_optional_seconds_only(self):
        parsed = parse_goal({"kind": "move_to", "at": list(AT)}, CONFIG)
        self.assertEqual((parsed.at, parsed.seconds), (AT, 180))
        self.assertEqual(parse_goal({"kind": "move_to", "at": list(AT), "seconds": 90}, CONFIG).seconds, 90)
        for bad in ({}, {"at": [1, 2]}, {"at": [112.0, 65, 100]}, {"at": [300, 65, 100]},
                    {"at": list(AT), "seconds": 5}, {"at": list(AT), "seconds": True}, {"at": list(AT), "mode": "swim"},
                    {"at": list(AT), "boat": True}):
            with self.subTest(bad), self.assertRaises(Uncertain):
                parse_goal({"kind": "move_to", **bad}, CONFIG)

    def test_an_invalid_goal_sends_nothing(self):
        env = RiverEnv(RIVER)
        found = run_goal(env, {"kind": "move_to", "at": [300, 65, 100]})
        self.assertEqual((found.reason, env.log), ("invalid_goal", []))

    def test_the_mcp_schema_offers_the_goal_without_any_means(self):
        self.assertIn("move_to", GOAL["properties"]["kind"]["enum"])
        self.assertEqual((GOAL["required"], GOAL["additionalProperties"]), (["kind"], False))
        self.assertFalse({"mode", "modes", "means", "boat", "swim"} & set(GOAL["properties"]))
        self.assertFalse({"move_to", "enter_water", "swim_segment", "leave_water", "stay_afloat"} & set(RULES))


class TripTests(MoveCase):
    def test_a_short_crossing(self):
        env = RiverEnv(RIVER)
        evidence = self.ends(move(env), "succeeded", "arrived")
        self.assertEqual(env.log, [("walk_segment", {"to": [103, 100]}), ("enter_water", {"to": [104, 100]}),
                                   ("swim_segment", {"to": [108, 100]}),
                                   ("leave_water", {"seconds": 120, "to": [109, 100]}),
                                   ("walk_segment", {"to": [112, 100]})])
        self.assertEqual((evidence["position"], evidence["modes"]), ([112.5, 65.0, 100.5], ["walk", "swim"]))

    def test_a_faster_way_round_wins(self):
        env = RiverEnv(river(104, 108, range(99, 102)))
        evidence = self.ends(move(env), "succeeded", "arrived")
        self.assertEqual((set(env.names()), evidence["modes"]), ({"walk_segment"}, ["walk"]))

    def test_a_long_crossing_is_cut_in_legs_and_has_no_boat(self):
        env = RiverEnv(river(90, 108), position=(87.5, 65.0, 100.5))
        self.ends(move(env), "succeeded", "arrived")
        self.assertGreaterEqual(env.names().count("swim_segment"), 2)
        self.assertEqual((env.names().count("enter_water"), env.names().count("leave_water")), (1, 1))

    def test_a_mixed_trip_lands_between_two_rivers(self):
        env = RiverEnv(river(102, 104) | river(108, 110))
        self.ends(move(env), "succeeded", "arrived")
        self.assertEqual((env.names().count("enter_water"), env.names().count("leave_water")), (2, 2))

    def test_unread_water_is_aimed_at_before_it_is_used(self):
        env = RiverEnv(RIVER, fluids=False)
        found = move(env)
        self.assertEqual(found.status, "succeeded", found.evidence)
        names = env.names()
        self.assertIn("scan_area", names[:names.index("enter_water")])
        self.assertIsNot(found.evidence["in_water"], True)

    def test_a_grass_bank_is_aimed_at_then_reached(self):
        far = {(x, z) for x in range(109, 122) for z in range(80, 122)}  # ligne de fluide jamais lue
        env = RiverEnv(RIVER, unreadable=far)
        found = move(env)
        self.assertEqual((found.status, env.position), ("succeeded", (112.5, 65.0, 100.5)), found.evidence)
        names = env.names()
        self.assertIn("scan_area", names[:names.index("enter_water")])
        self.assertEqual([args["to"] for name, args in env.log if name == "leave_water"], [[109, 100]])

    def test_one_unreadable_frame_is_read_again_without_stopping_the_trip(self):
        for bad, status in ((2, "succeeded"), (3, "blocked")):
            with self.subTest(bad=bad):
                env, left = RiverEnv(RIVER), []
                observe = env.observe

                def flaky(env=env, observe=observe, left=left, bad=bad):
                    if env.names()[-1:] == ["enter_water"] and len(left) < bad:
                        left.append(1)
                        raise ScreenUncertain("unreadable", "Champs non validés (unreadable) : empty_hands.")
                    return observe()

                env.observe = flaky
                found = move(env)
                self.assertEqual((found.status, len(left)), (status, bad), found.evidence)

    def test_a_lake_wider_than_the_sight_is_crossed_by_looking_from_the_water(self):
        env = RiverEnv(river(90, 108), position=(87.5, 65.0, 100.5), fluids=False)
        found = move(env, seconds=600)
        self.assertEqual((found.status, env.position), ("succeeded", (112.5, 65.0, 100.5)), found.evidence)
        names = env.names()
        self.assertLess(names.index("enter_water"), names.index("look_afloat"))
        self.assertEqual((names.count("enter_water"), names.count("leave_water")), (1, 1))
        env = RiverEnv(river(90, 108), position=(87.5, 65.0, 100.5), fluids=False)
        env.look_afloat_offered = lambda: False
        self.ends(move(env, seconds=600), "blocked", "no_route")  # sol sous le joueur regardé : au sec, prouvé
        self.assertEqual(env.fluids.state((87, 65, 100)), DRY)
        self.assertNotIn("enter_water", env.names())

    def test_an_obstacle_met_in_the_water_changes_the_trip(self):
        env = RiverEnv(RIVER)
        env.script = {"swim_segment": [failed("stopped", "path_blocked")]}
        self.ends(move(env), "succeeded", "arrived")
        self.assertNotEqual([args for name, args in env.log if name == "swim_segment"][1], {"to": [108, 100]})

    def test_a_goal_that_starts_in_the_water_gets_out(self):
        env = RiverEnv(RIVER, position=(106.5, 64.2, 100.5))
        env.afloat = True
        self.ends(move(env), "succeeded", "arrived")
        self.assertNotIn("enter_water", env.names())

    def test_at_night_a_crossing_must_bring_closer_to_the_bed(self):
        away = RiverEnv(RIVER, bed=(95, 65, 100), phase="nuit")
        self.ends(move(away), "blocked", "no_route")
        self.assertNotIn("enter_water", away.names())
        closer = RiverEnv(RIVER, bed=(113, 65, 101), phase="nuit")
        self.ends(move(closer), "succeeded", "arrived")


class BlockedTests(MoveCase):
    """Chaque motif de BUT-05, et ce que devient le joueur."""

    def test_no_route_when_the_far_bank_is_closed(self):
        """Changé : une berge dont seule la case des pieds est douteuse est maintenant essayée
        (``test_a_grass_bank_is_aimed_at_then_reached``) ; celle-ci est fermée par un mur."""
        env = RiverEnv(RIVER)
        for z in range(80, 122):
            for y in (65, 66):
                env.terrain.placed((109, y, z), STONE, 2.0)
        self.ends(move(env), "blocked", "no_route")
        self.assertNotIn("enter_water", env.names())

    def test_a_search_turns_back_in_time_to_land(self):
        env = RiverEnv(river(90, 108), position=(87.5, 65.0, 100.5), fluids=False)
        self.ends(move(env, seconds=60), "blocked", "budget_exhausted")
        self.assertEqual((env.names().count("enter_water"), env.names().count("leave_water")), (1, 1))
        self.assertLess(env.position[0], 90.0)  # revenu à la berge de départ, dans le temps du but
        self.assertLessEqual(env.clock - 1000.0, 60.0)

    def test_grass_without_a_return_bank_is_never_tried(self):
        ground = river(80, 103) | river(109, 121)
        env = RiverEnv(RIVER, position=(108.5, 64.2, 100.5), unreadable=ground)
        env.afloat = True
        self.ends(move(env, seconds=60), "blocked", "exit_failed", in_water=True)
        self.assertEqual(env.position, (108.5, 64.2, 100.5))

    def test_drift(self):
        env = RiverEnv(RIVER)
        env.script = {"swim_segment": [failed("stopped", "drift")] * 9}
        self.ends(move(env), "blocked", "drift")
        self.assertEqual(env.names()[-1], "leave_water")

    def test_exit_failed_keeps_the_head_out_for_the_rest_of_the_goal(self):
        env = RiverEnv(RIVER)
        env.script = {"leave_water": [failed("exit_failed", "exit_missed")]}
        self.ends(move(env, seconds=200), "blocked", "exit_failed", in_water=True)
        self.assertGreaterEqual(env.clock - 1000.0, 199.0)
        self.assertEqual(env.names().count("leave_water"), 1)
        self.assertEqual(set(env.names()[-4:]), {"stay_afloat"})

    def test_low_air_and_low_health_still_lead_ashore(self):
        for reason, seen in (("low_air", "low_air"), ("low_air", "air_unknown"), ("low_health", "low_health")):
            with self.subTest(seen):
                env = RiverEnv(RIVER)
                env.script = {"swim_segment": [failed("stopped", seen)], "leave_water": [failed("stopped", seen)]}
                self.ends(move(env), "blocked", reason)
                self.assertEqual(env.names()[-3:], ["leave_water", "stay_afloat", "leave_water"])

    def test_ashore_on_unproven_ground_is_settled_and_on_dangerous_ground_ends(self):
        """A8 : sorti sur une colonne voisine. Sol non prouvé : la mise au sec continue ; danger, déjà au sec : rien ne
        suit."""
        env = RiverEnv(RIVER)
        env.script = {"leave_water": [failed("stopped", "bank_unproven", in_water=None)]}
        self.ends(move(env), "blocked", "observation_unavailable")
        self.assertEqual(env.names().count("leave_water"), 2)
        for reason in ("lava_near", "bank_hazard"):
            with self.subTest(reason):
                env = RiverEnv(RIVER)
                env.script = {"leave_water": [failed("stopped", reason, in_water=False)]}
                found = move(env)  # ``in_water`` final non jugé : ce simulateur n'a pas déplacé le joueur
                self.assertEqual((found.status, found.reason), ("blocked", "hazard"), found.evidence)
                self.assertEqual((env.names()[-1], env.names().count("leave_water")), ("leave_water", 1))

    def test_the_blocks_under_the_feet_are_looked_at_and_the_trip_goes_on(self):
        """Vu en jeu : porté par le courant sur une berge jamais vue, le joueur au sec tournait en rond."""
        env = RiverEnv(RIVER)
        leave = env._leave_water

        def beside(args):
            leave(args)
            x, y, z = (math.floor(value) for value in env.position)
            env.terrain.cells.pop((x, y - 1, z), None)
            env.fluids.cells.pop((x, y, z), None)
            return failed("stopped", "bank_unproven", in_water=None)
        env._leave_water = beside
        self.ends(move(env), "succeeded", "arrived")
        self.assertEqual(env.names().count("leave_water"), 1)
        after = env.log[env.names().index("leave_water") + 1]
        self.assertEqual((after[0], after[1]["targets"][0][1], after[1]["water"]), ("scan_area", 64, True))

    def test_a_flowing_water_is_seen_downstream_then_crossed_in_one_go(self):
        env = RiverEnv(RIVER)
        env.water_id = "minecraft:flowing_water"
        env.rapids_offered = lambda name: name == "cross_current"
        propose = env.propose

        def cross(name, args):
            if name != "cross_current":
                return propose(name, args)
            env.log.append((name, args))
            return env._swim_segment(args)
        env.propose = cross
        for cell in list(env.fluids.cells):
            if env.fluids.state(cell) == "water":
                env.fluids.cells[cell] = replace(env.fluids.cells[cell], identifier=env.water_id)
        for z in (98, 103):
            for seen in (env.fluids.cells, env.terrain.cells):  # en aval de la ligne : jamais vues
                seen.pop((105, 64, z))
        self.ends(move(env), "succeeded", "arrived")
        names = env.names()
        self.assertEqual((names.count("scan_area"), names.count("cross_current")), (1, 1), names)
        self.assertLess(names.index("scan_area"), names.index("enter_water"))
        self.assertNotIn("swim_segment", names)

    def test_an_exit_on_another_bank_bars_the_one_that_was_aimed_at(self):
        env = RiverEnv(RIVER)
        env.script = {"leave_water": [Outcome("confirmed", data={
            "swim": report("landed", "landed", False, bank=[109, 65, 101])})]}
        run = MoveRun(parse_move_goal({"kind": "move_to", "at": list(AT)}, CONFIG), env)
        while "leave_water" not in env.names():
            self.assertIsNone(run.step())
        self.assertEqual((run.trip.barred, run.trip.failures), ({(109, 65, 100)}, 1))

    def test_hazard_when_only_lava_closes_the_way(self):
        env = RiverEnv(RIVER, lava=True)
        self.ends(move(env), "blocked", "hazard")
        self.assertLessEqual(set(env.names()), {"walk_segment"})  # au plus s'approcher ; jamais dans la lave

    def test_damage_is_reconciled_once_then_the_player_is_brought_ashore(self):
        env = RiverEnv(RIVER)
        env.script = {"swim_segment": [Outcome("uncertain", "damage_taken", "effect_unverified", {
            "swim": report("stopped", "damage"), "damage": {"health_before": 20, "health_after": 18}})]}
        self.ends(move(env), "blocked", "hazard")
        self.assertEqual(env.names()[-2:], ["reconcile", "leave_water"])

    def test_budget_exhausted_in_the_water(self):
        env = RiverEnv(RIVER)
        env.slow = 60.0
        self.ends(move(env, seconds=60), "blocked", "budget_exhausted")
        self.assertEqual(env.names()[-1], "leave_water")

    def test_an_emergency_stop_sends_nothing_more(self):
        for code in ("stopped", "focus_lost"):
            with self.subTest(code):
                env = RiverEnv(RIVER)
                env.script = {"swim_segment": [Outcome("uncertain", code, "effect_unverified", {
                    "swim": report("interrupted", code)})]}
                found = move(env)
                self.assertEqual((found.status, found.evidence["in_water"]), ("uncertain", True), found.evidence)
                self.assertEqual(env.names()[-1], "swim_segment")

    def test_an_unknown_state_is_never_taken_for_dry_land(self):
        env = RiverEnv(RIVER, unreadable={(103, z) for z in range(80, 122)})  # rive de départ jamais prouvée sèche
        env.script = {"enter_water": [failed("stopped", "unreadable", in_water=None)],
                      "leave_water": [Outcome("refused", "état changé", "precondition")]}
        self.ends(move(env), "blocked", "observation_unavailable", in_water=None)
        after = env.names()[env.names().index("enter_water") + 1:]
        self.assertEqual(set(after), {"leave_water", "stay_afloat", "scan_area"})  # sortir, flotter, puis regarder

    def test_an_unknown_state_ends_at_once_on_ground_proven_dry(self):
        env = RiverEnv(RIVER)
        env.script = {"enter_water": [failed("stopped", "unreadable", in_water=None)]}
        self.ends(move(env), "blocked", "observation_unavailable")
        self.assertEqual(env.names()[-1], "enter_water")

    def test_refusals_never_end_the_rescue(self):
        env = RiverEnv(RIVER)
        held = Outcome("refused", "modifiers_held : touche encore lue tenue.", "precondition")
        env.script = {"swim_segment": [Outcome("uncertain", "modifiers_held", "effect_unverified", {
            "swim": report("interrupted", "modifiers_held")})], "leave_water": [held] * 4, "stay_afloat": [held] * 4}
        evidence = self.ends(move(env), "blocked", "drift")
        self.assertEqual((evidence["cause"], env.names()[-1]), ("effect_unverified", "leave_water"))
        self.assertEqual((env.names().count("reconcile"), env.names().count("stay_afloat")), (1, 4))

    def test_an_emergency_stop_ends_the_rescue(self):
        env = RiverEnv(RIVER)
        env.script = {"swim_segment": [failed("stopped", "low_air")], "leave_water": [Outcome(
            "uncertain", "F8", "stopped", {"swim": report("interrupted", "stopped")})]}
        evidence = self.ends(move(env), "blocked", "stopped", in_water=True)
        self.assertEqual((evidence["blocked_reason"], env.names()[-1]), ("low_air", "leave_water"))

    def test_an_unexpected_failure_of_a_step_still_leads_ashore(self):
        env = RiverEnv(RIVER)
        env.script = {"swim_segment": [RuntimeError("panne")]}
        found = move(env)
        self.assertEqual((found.status, found.reason, found.evidence["in_water"]), ("uncertain", "step_failed", False))
        self.assertEqual(env.names()[-1], "leave_water")

    def test_a_cancelled_goal_leaves_the_water_first(self):
        env = RiverEnv(RIVER)
        run = MoveRun(parse_move_goal({"kind": "move_to", "at": list(AT)}, CONFIG), env)
        while "enter_water" not in env.names():
            run.step()
        run.reach_shore()
        self.ends(run.abort("cancelled", close_menu=True), "blocked", "cancelled")
        self.assertEqual(env.names()[-1], "leave_water")


class BoundTests(MoveCase):
    """Bornes de ``Crossing`` : chaque compteur part près de sa borne, le but s'arrête au lieu de continuer."""

    def begin(self, env, seconds=600, **counters):
        run = MoveRun(parse_move_goal({"kind": "move_to", "at": list(AT), "seconds": seconds}, CONFIG), env)
        for name, value in counters.items():
            setattr(run.trip, name, value)
        return run

    def test_no_crossing_beyond_the_bound(self):
        env = RiverEnv(RIVER)
        self.ends(self.begin(env, entered=MAX_CROSSINGS).run(), "blocked", "no_route")
        self.assertNotIn("enter_water", env.names())

    def test_no_look_from_the_ground_beyond_the_bound(self):
        env = RiverEnv(RIVER, fluids=False)
        self.ends(self.begin(env, looks=MAX_LOOKS).run(), "blocked", "no_route", in_water=None)
        self.assertLessEqual(set(env.names()), {"walk_segment"})

    def test_no_look_from_the_water_beyond_the_bound(self):
        env = RiverEnv(river(90, 108), position=(87.5, 65.0, 100.5), fluids=False)
        self.ends(self.begin(env, surface_looks=MAX_SURFACE_LOOKS - 1).run(), "blocked", "no_route")
        names = env.names()
        self.assertEqual([names.count(name) for name in ("enter_water", "look_afloat", "leave_water")], [1, 1, 1])
        self.assertLess(env.position[0], 90.0)

    def test_an_unseen_water_is_searched_a_bounded_number_of_times(self):
        env = RiverEnv(RIVER, unreadable={(103, z) for z in range(80, 122)})
        env.script = {"enter_water": [failed("stopped", "unreadable", in_water=None)]}
        self.ends(self.begin(env).run(), "blocked", "observation_unavailable", in_water=None)
        self.assertEqual(sum(args == {"band": "ground"} for _, args in env.log), MAX_LOST)

    def test_a_rescue_is_cut_in_slices_and_a_cancellation_is_bounded(self):
        env = RiverEnv(RIVER)
        env.script = {"leave_water": [failed("exit_failed", "exit_missed")]}
        run = self.begin(env)
        while "enter_water" not in env.names():
            run.step()
        began = env.clock
        run.reach_shore()
        self.assertGreater(env.clock - began, LEAVE_SLICE - 5)
        self.assertLessEqual(env.clock - began, LEAVE_SLICE)
        self.assertLessEqual(max(args["seconds"] for name, args in env.log if name == "stay_afloat"), STAY_SLICE)


class NoFluidTests(MoveCase):
    def test_swimming_not_offered_leaves_the_water_a_hole(self):
        env = RiverEnv(RIVER)
        env.swim_offered = lambda: False
        self.ends(move(env), "blocked", "no_route")
        self.assertEqual((env.position, env.log), (START, []))

    def test_a_backend_without_fluids_only_walks(self):
        env = RiverEnv(river(104, 108, range(99, 102)))
        env.fluids = None
        self.ends(move(env), "succeeded", "arrived", in_water=None)
        self.assertEqual(set(env.names()), {"walk_segment"})
        env = RiverEnv(RIVER)
        env.fluids = None
        self.ends(move(env), "blocked", "no_route", in_water=None)
        self.assertEqual((env.position, env.log), (START, []))


class DelegateMoveTests(Fixture, unittest.TestCase):
    """Entrée publique : ``delegate`` par les serveurs JSON et MCP, backend sans marche ni lecture des fluides."""

    def test_move_to_is_delegated_and_reported(self):
        for kind in ("json", "mcp"):
            with self.subTest(kind):
                self.database = self.database.with_name(f"{kind}.sqlite3")
                config = find_config()
                rig = self.rig(sim=FindSimulation(config, self.clock), config=config)
                at = [int(value // 1) for value in config.zone.origin]
                at[0] += 1
                replies = self.serve(rig, [delegate(goal={"kind": "move_to", "at": at}), *statuses(5)], kind)
                self.assertEqual(replies[0].value["status"], "in_progress", replies[0].error)
                self.assertEqual(replies[0].value["deadline_seconds"], 210)
                found = replies[-1].value["result"]["report"]
                self.assertEqual((found["status"], found["reason"]), ("blocked", "no_route"), found)
                self.assertLessEqual({"position", "in_water", "in_boat", "modes", "boat_left"}, set(found["evidence"]))
                self.assertEqual(rig.sim.executed, [])


if __name__ == "__main__":
    unittest.main()
