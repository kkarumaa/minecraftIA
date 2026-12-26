"""But ``bucket`` (SEA-01, BUT-07) **en simulation** : paramètres, regards, approche, seau tenu, une seule demande,
relecture, schéma MCP. Monde de ``travel_sim`` ; aucune fenêtre, aucune entrée réelle."""

import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from goal_sim import FindSimulation, find_config
from minecraftia.block_place import Held
from minecraftia.bucket import BUCKET, FILLED
from minecraftia.bucket_run import LOOK_TRIES, MAX_STANDS
from minecraftia.goals import GOAL_KINDS, Outcome, parse_goal, run_goal
from minecraftia.mcp import GOAL
from minecraftia.screen_target import aim_angles, eye_position
from minecraftia.state import Uncertain
from minecraftia.terrain import direction, traversed
from minecraftia.water_map import EMPTY_FLUID, LAVA, WATER
from test_sub_missions import Fixture, delegate, statuses
from travel_sim import LEVEL, STONE, WATER_ID, ZONE, RiverEnv

AT = (108, 64, 100)  # case creusée dans le sol, hors de portée du départ
BELOW = (108, 63, 100)
CONFIG = SimpleNamespace(zone=ZONE)
FILL = {"kind": "bucket", "action": "fill", "fluid": WATER, "at": list(AT)}
POUR = {**FILL, "action": "empty"}
POUR_LAVA = {**POUR, "fluid": LAVA, "pour_lava": True}
APPROACH = ("walk_segment", {"to": [105, 100]})  # trois blocs de la case : à portée, sans être trop près


def report(status, reason, item=BUCKET):
    return {"bucket": {"status": status, "reason": reason, "held": [None, {"item": item, "count": 1}]}}


class BucketEnv(RiverEnv):
    """Plaine de ``RiverEnv``. ``water`` : colonnes d'eau ; ``pits`` : cases creuses ; ``dark`` : un balayage n'apprend
    rien. ``settled`` : issue rendue par la réconciliation."""

    def __init__(self, water=(), *, pits=(), dimension="minecraft:overworld"):
        super().__init__(set(water))
        self.pits, self.dimension, self.dark = set(pits), dimension, False
        self.hand, self.readable, self.settled = Held(None, 0, 0), True, None
        for cell in pits:
            self.terrain.cleared(cell, 1.0)

    def bucket_offered(self):
        return True

    def bucket_held(self, observation):
        return self.hand if self.readable else None

    def observe(self):
        state = super().observe()
        state.reading.dimension = self.dimension
        return state

    def propose(self, name, args):
        if name in ("fill_bucket", "empty_bucket") and not self.script.get(name):
            self.log.append((name, args))
            done = "filled" if name == "fill_bucket" else "emptied"
            return Outcome("confirmed", data=report(done, done))
        outcome = super().propose(name, args)
        if name == "hold_item" and outcome.status == "confirmed":
            self.hand = Held(args["item"], 1, 0)
        return outcome

    def reconcile(self):
        self.log.append(("reconcile", {}))
        return self.settled

    def _look(self, target, feet=None):
        if self.dark:
            return
        eye = eye_position(self.position)
        yaw, pitch = aim_angles(self.position, target)
        hit = next(cell for cell, _ in traversed(eye, direction(yaw, pitch), 20.0)
                   if cell[1] <= LEVEL and cell not in self.pits and (cell[0], cell[2]) not in self.water)
        self.terrain.probe(eye, yaw, pitch, hit, STONE, self.clock)
        wet = next((cell for cell, _ in traversed(eye, direction(yaw, pitch), math.dist(eye, hit))
                    if cell[1] <= LEVEL and (cell[0], cell[2]) in self.water), None)
        self.fluids.observe(wet or hit, WATER_ID if wet else EMPTY_FLUID, self.clock)


class ParseTests(unittest.TestCase):
    def test_the_four_requests(self):
        for goal in (FILL, {**FILL, "fluid": LAVA}, POUR, POUR_LAVA):
            with self.subTest(goal):
                request = parse_goal(goal, CONFIG).request
                self.assertEqual((request.action, request.fluid, request.at), (goal["action"], goal["fluid"], AT))
                self.assertEqual(request.explicit, goal is POUR_LAVA)

    def test_everything_else_is_refused_with_its_reason(self):
        for changes, words in (({"action": "drink"}, "action"), ({"fluid": "milk"}, "fluid"), ({"at": [1, 2]}, "at"),
                               ({"at": [108.0, 64, 100]}, "at"), ({"at": [300, 64, 100]}, "zone"),
                               ({"item": BUCKET}, "inconnues"), ({"pour_lava": 1}, "pour_lava"),
                               ({"pour_lava": True}, "pour_lava"),
                               ({"action": "empty", "fluid": LAVA}, "lava_not_requested"),
                               ({"action": "empty", "fluid": LAVA, "pour_lava": False}, "lava_not_requested"),
                               ({"action": "fill", "fluid": LAVA, "pour_lava": True}, "pour_lava")):
            with self.subTest(changes), self.assertRaisesRegex(Uncertain, words):
                parse_goal({**FILL, **changes}, CONFIG)

    def test_the_schema_offers_the_goal(self):
        self.assertEqual(set(GOAL["properties"]["kind"]["enum"]), set(GOAL_KINDS))
        self.assertLessEqual(set(FILL) | {"pour_lava"}, set(GOAL["properties"]))
        self.assertEqual((GOAL["required"], GOAL["additionalProperties"]), (["kind"], False))


class BucketGoalTests(unittest.TestCase):
    def ends(self, env, goal, status, reason):
        found = run_goal(env, goal)
        self.assertEqual((found.status, found.reason), (status, reason), found.evidence)
        self.assertEqual(found.evidence["at"], list(AT))
        return found.evidence

    def test_the_player_approaches_holds_the_bucket_then_fills_it(self):
        env = BucketEnv({(108, 100)})
        evidence = self.ends(env, FILL, "succeeded", "filled")
        self.assertEqual(env.log, [APPROACH, ("hold_item", {"item": BUCKET}),
                                   ("fill_bucket", {"at": list(AT), "fluid": WATER})])
        self.assertEqual((evidence["bucket"]["status"], evidence["held"]), ("filled", {"item": BUCKET, "count": 1}))

    def test_a_bucket_already_in_hand_is_kept(self):
        env = BucketEnv(pits=[AT])
        env.hand = Held(FILLED[WATER], 1, 0)
        self.ends(env, POUR, "succeeded", "emptied")
        self.assertEqual(env.log, [APPROACH, ("empty_bucket", {"at": list(AT), "fluid": WATER})])

    def test_lava_is_poured_with_the_request_of_the_manager(self):
        env = BucketEnv(pits=[AT])
        self.ends(env, POUR_LAVA, "succeeded", "emptied")
        self.assertEqual(env.log, [APPROACH, ("hold_item", {"item": FILLED[LAVA]}),
                                   ("empty_bucket", {"at": list(AT), "fluid": LAVA, "explicit": True})])

    def test_an_unknown_cell_is_looked_at_from_where_it_shows(self):
        env = BucketEnv(pits=[AT])
        del env.terrain.cells[BELOW]
        self.ends(env, POUR_LAVA, "succeeded", "emptied")
        self.assertEqual(env.names(), ["walk_segment", "scan_area", "walk_segment", "hold_item", "empty_bucket"])
        self.assertEqual(env.log[1][1], {"targets": [list(BELOW)], "water": True})
        self.assertEqual(env.position, (105.5, 65.0, 100.5))

    def test_a_cell_that_stays_unknown_is_a_refusal_that_names_it(self):
        env = BucketEnv(pits=[AT])
        del env.terrain.cells[BELOW]
        env.dark = True
        evidence = self.ends(env, POUR_LAVA, "blocked", "surroundings_unknown")
        self.assertEqual((evidence["look_at"], env.names().count("scan_area")), ([list(BELOW)], LOOK_TRIES))
        self.assertFalse({"hold_item", "empty_bucket"} & set(env.names()))

    def test_water_in_the_nether_is_refused_before_any_input(self):
        env = BucketEnv(pits=[AT], dimension="minecraft:the_nether")
        self.ends(env, POUR, "blocked", "evaporates")
        self.assertEqual(env.log, [])

    def test_a_lake_is_filled_from_the_very_cell_asked_for(self):
        env = BucketEnv({(108, 100), (108, 101), (109, 100), (106, 103)})  # la dernière est plus proche
        self.ends(env, FILL, "succeeded", "filled")
        self.assertEqual(env.log, [APPROACH, ("hold_item", {"item": BUCKET}),
                                   ("fill_bucket", {"at": list(AT), "fluid": WATER})])

    def test_a_doubtful_neighbour_is_looked_at_and_never_forbids(self):
        side = (108, 64, 101)
        for name, water, looks in (("pierre", set(), 1), ("eau", {(108, 101)}, 1), ("inconnue", set(), LOOK_TRIES)):
            with self.subTest(name):
                env = BucketEnv({(108, 100), (109, 100)} | water)
                env.terrain.cells.pop(side)
                env.fluids.cells.pop(side, None)
                env.dark = name == "inconnue"
                self.ends(env, FILL, "succeeded", "filled")
                self.assertEqual(env.names(), ["walk_segment", *["scan_area"] * looks, "hold_item", "fill_bucket"])

    def test_a_doubt_that_stays_after_the_press_is_told_with_the_bucket_read(self):
        env = BucketEnv({(108, 100)})
        env.script = {"fill_bucket": [Outcome("failed", "relu", "action_failed",
                                              report("stopped", "renewal_unproven", FILLED[WATER]))]}
        evidence = self.ends(env, FILL, "blocked", "renewal_unproven")
        self.assertEqual((evidence["held"], env.names().count("fill_bucket")), ({"item": FILLED[WATER], "count": 1}, 1))
        self.assertIn("deux sources", evidence["detail"])

    def test_a_flammable_block_stops_the_goal_before_any_input(self):
        env = BucketEnv(pits=[AT])
        env.terrain.placed((110, 65, 100), "minecraft:oak_log", 2.0)
        self.ends(env, POUR_LAVA, "blocked", "flammable_near")
        self.assertEqual(env.log, [])

    def test_unseen_flammable_blocks_are_looked_for_before_pouring_lava(self):
        """Vu en jeu : des planches à deux cases de la fosse n'étaient jamais regardées."""
        env = BucketEnv(pits=[AT])
        del env.terrain.cells[(110, 64, 100)]
        look = env._look

        def seen(target, feet=None):
            look(target, feet)
            if env.terrain.get((110, 64, 100)) is not None:
                env.terrain.placed((110, 64, 100), "minecraft:oak_planks", 2.0)
        env._look = seen
        self.ends(env, POUR_LAVA, "blocked", "flammable_near")
        self.assertNotIn("empty_bucket", env.names())

    def test_the_way_back_is_looked_at_before_giving_up(self):
        """Vu en jeu : les cases derrière le joueur, jamais regardées, rendaient toute place ``no_retreat``."""
        env = BucketEnv(pits=[AT])
        for cell in [cell for cell in env.terrain.cells if cell[0] <= 103 or abs(cell[2] - 100) > 2]:
            del env.terrain.cells[cell]
        for cell in [cell for cell in env.fluids.cells if cell[0] <= 103 or abs(cell[2] - 100) > 2]:
            del env.fluids.cells[cell]
        env.position = (105.5, 65.0, 100.5)
        self.ends(env, POUR_LAVA, "succeeded", "emptied")
        self.assertIn("scan_area", env.names())

    def test_a_bucket_never_seen_before_is_named_in_the_inventory(self):
        """Vu en jeu : le dessin du seau de lave, jamais appris, laissait la session dans l'incertitude."""
        env = BucketEnv({(108, 100)})
        env.script["fill_bucket"] = [Outcome("failed", "stopped", "action_failed",
                                             data=report("stopped", "result_unnamed"))]
        self.ends(env, FILL, "succeeded", "filled")
        self.assertEqual(env.log[-1], ("hold_item", {"item": FILLED[WATER]}))

    def test_the_bucket_must_be_read_in_hand(self):
        env = BucketEnv({(108, 100)})
        env.readable = False
        self.ends(env, FILL, "blocked", "held_unknown")
        self.assertNotIn("fill_bucket", env.names())
        env = BucketEnv({(108, 100)})
        env.refuse = {"hold_item": Outcome("refused", "aucun seau", "precondition")}
        self.ends(env, FILL, "blocked", "engine_refused")
        self.assertEqual(env.names()[-1], "hold_item")

    def test_an_uncertain_effect_is_read_again_and_never_sent_again(self):
        unproven = Outcome("uncertain", "non prouvé", "effect_unverified", report("uncertain", "effect_unproven"))
        full = FILLED[WATER]
        for settled, status, reason in (
                (Outcome("confirmed", data=report("filled", "filled", full)), "succeeded", "filled"),
                (Outcome("failed", "relu", "action_failed", report("stopped", "fluid_unchanged", full)), "blocked",
                 "fluid_unchanged"),
                (unproven, "uncertain", "effect_unverified")):
            with self.subTest(reason):
                env = BucketEnv({(108, 100)})
                env.script, env.settled = {"fill_bucket": [unproven]}, settled
                evidence = self.ends(env, FILL, status, reason)
                self.assertEqual((env.names()[-1], env.names().count("fill_bucket")), ("reconcile", 1))
                if settled is not unproven:
                    self.assertEqual(evidence["held"], {"item": full, "count": 1})

    def test_an_emergency_stop_or_a_lost_focus_is_followed_by_nothing(self):
        for code, engine in (("stopped", "stopped"), ("focus_lost", "effect_unverified")):
            with self.subTest(code):
                env = BucketEnv(pits=[AT])
                env.script = {"empty_bucket": [Outcome("uncertain", code, engine, report("interrupted", code))]}
                self.ends(env, POUR, "uncertain", "effect_unverified")
                self.assertEqual(env.names()[-1], "empty_bucket")

    def test_a_view_that_fails_is_tried_from_a_few_other_places(self):
        refused = Outcome("refused", "source non vue", "precondition", report("refused", "source_unconfirmed"))
        env = BucketEnv({(108, 100)})
        env.script = {"fill_bucket": [refused] * 9}
        self.ends(env, FILL, "blocked", "source_unconfirmed")
        self.assertEqual((env.names().count("fill_bucket"), env.names().count("hold_item")), (MAX_STANDS + 1, 1))

    def test_a_backend_without_the_bucket_is_told_at_once(self):
        env = BucketEnv({(108, 100)})
        env.bucket_offered = lambda: False
        self.ends(env, FILL, "blocked", "bucket_unavailable")
        self.assertEqual(env.log, [])


class DelegateBucketTests(Fixture, unittest.TestCase):
    """Entrée publique : ``delegate`` par les serveurs JSON et MCP, backend sans seau."""

    def test_bucket_is_delegated_and_reported(self):
        for kind in ("json", "mcp"):
            with self.subTest(kind):
                self.database = self.database.with_name(f"{kind}.sqlite3")
                config = find_config()
                rig = self.rig(sim=FindSimulation(config, self.clock), config=config)
                at = [int(value // 1) for value in config.zone.origin]
                at[0] += 1
                goal = {"kind": "bucket", "action": "fill", "fluid": "water", "at": at}
                replies = self.serve(rig, [delegate(goal=goal), *statuses(5)], kind)
                self.assertEqual(replies[0].value["status"], "in_progress", replies[0].error)
                found = replies[-1].value["result"]["report"]
                self.assertEqual((found["status"], found["reason"]), ("blocked", "bucket_unavailable"), found)
                self.assertEqual(rig.sim.executed, [])


if __name__ == "__main__":
    unittest.main()
