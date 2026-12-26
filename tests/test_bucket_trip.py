"""Seau en trajet (C2 : SEA-02, LAV-02, LAV-03) **en simulation** : lave neutralisée puis relue, joueur éteint, eau
reprise ou signalée, refus, interruptions ; du but (``delegate`` compris) aux touches. Mondes de ``test_lava_travel`` et
``bucket_sim`` ; aucune fenêtre, aucune entrée réelle."""

import dataclasses
import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_goals import ScreenGoalEnv

import test_screen_bucket as buckets
import test_screen_fire as fires
from goal_sim import find_config
from minecraftia import lava_bridge, travel_run
from minecraftia.bucket import BUCKET, FILLED, SOURCES, BucketRequest, site_refusal, stand_refusal
from minecraftia.bucket_trip import (
    MAX_CHECKS,
    STAND,
    TAKE_TRIES,
    Wash,
    calm_refusal,
    doubt_flow,
    douse_allowed,
    forget_flow,
    push_refusal,
    wash_refusal,
)
from minecraftia.engine import Stopped, plan_bucket
from minecraftia.goals import Outcome, parse_goal
from minecraftia.goals import run_goal as run_any_goal
from minecraftia.lava import FireMap
from minecraftia.screen_target import STEEP_LIMIT, aim_angles, eye_position
from minecraftia.state import FocusLost, Uncertain
from minecraftia.terrain import direction, traversed
from minecraftia.water_map import DRY, EMPTY_FLUID, LAVA, UNKNOWN, WATER, crossed_down
from test_bucket_goal import FILL, BucketEnv
from test_lava_travel import AT, COBBLE, FIRE_FIRST, LavaEnv, fire, goal
from test_sub_missions import Fixture, delegate, statuses
from test_travel_delegate import WorldSimulation
from travel_sim import LAVA_ID, LEVEL, STONE, WATER_ID, ZONE, river

PAIL, OBSIDIAN, FLOWING = FILLED[WATER], "minecraft:obsidian", "minecraft:flowing_water"
NETHER = "minecraft:the_nether"
THREE = river(105, 107)  # trois cases de lave, sans détour
POUR, STAND_AT, HERE = (104, 65, 100), [101, 100], (100, 65, 100)
SAFE = {"on_safe_ground": True, "in_water": False}
BURNING = fire("burning", "no_known_water", "failed", **SAFE)


def told(status, reason, outcome="confirmed", code=""):
    return Outcome(outcome, f"{status} : {reason}", code, {"bucket": {"status": status, "reason": reason}})


class SoakEnv(LavaEnv):
    """``LavaEnv`` et un seau d'eau. L'eau versée durcit la lave case après case ; reprise, elle met 2 s à s'écouler.
    ``stubborn`` : lave que l'eau n'atteint pas ; ``blurred`` : demandes dont l'effet a lieu sans être prouvé, puis
    réconcilié en ``settled`` ; ``cut`` : exception levée quand la reprise est demandée ; ``drift`` : poussée après le
    versement."""

    def __init__(self, lava=(), *, pail=PAIL, dimension="minecraft:overworld", stubborn=(), alight=False, **options):
        super().__init__(lava, **options)
        self.pail, self.dimension, self.stubborn, self.burning = pail, dimension, set(stubborn), alight
        self.hardened, self.source, self.poured, self.dry_at = set(), None, 0.0, 0.0
        self.blurred, self.settled, self.cut, self.drift = set(), None, None, 0.0

    @property
    def carried(self):
        return self.pail

    def bucket_offered(self):
        return True

    def water_bucket(self):
        return self.pail == PAIL

    def observe(self):
        state = super().observe()
        state.reading.dimension = self.dimension
        return state

    def reconcile(self):
        if self.settled is None:
            return super().reconcile()
        self.log.append(("reconcile", {}))
        return self.settled

    def propose(self, name, args):
        if self.script.get(name) or name not in ("empty_bucket", "fill_bucket"):
            return super().propose(name, args)
        if self.cut is not None and name == "fill_bucket":
            raise self.cut
        self.log.append((name, args))
        at, pouring = tuple(args["at"]), name == "empty_bucket"
        request = BucketRequest("empty" if pouring else "fill", args["fluid"], at, False, self.dimension,
                                args.get("underfoot") is True)
        assert request.fluid == WATER and self.held == request.item, (args, self.held)
        assert site_refusal(self.terrain, self.fluids, request) is None, self.log
        assert stand_refusal(self.terrain, self.fluids, self.position, request) is None, (self.position, self.log)
        if pouring:
            self.clock += 1.0
            self.source, self.poured, self.dry_at = at, self.clock, math.inf
            self.fluids.observe(at, WATER_ID, self.clock)
            if at == (math.floor(self.position[0]), 65, math.floor(self.position[2])):
                self.burning = False
            self.position = (self.position[0] + self.drift, *self.position[1:])
        else:
            assert self.source == at
            self.clock += 1.0  # la reprise elle-même laisse le temps à l'eau de couler (mesuré)
            for x, z in set(self.lava) - self.stubborn:
                far = abs(x - at[0]) + abs(z - at[2])
                if far <= 7 and far * 0.25 <= self.clock - self.poured:
                    self.lava.discard((x, z))
                    self.hardened.add((x, z))
            self.dry_at = self.clock + 2.0
            self.fluids.observe(at, FLOWING, self.clock)
        self.held = self.pail = request.result
        done = "emptied" if pouring else "filled"
        return told("uncertain", "effect_unproven", "uncertain") if name in self.blurred else told(done, done)

    def _look(self, target, feet=None):
        eye = eye_position(self.position)
        yaw, pitch = aim_angles(self.position, target)
        hit = fluid = None
        for cell, _ in traversed(eye, direction(yaw, pitch), 20.0):
            molten = (cell[0], cell[2]) in self.lava and LEVEL - 2 <= cell[1] <= LEVEL
            if fluid is None and cell == self.source and self.clock < self.dry_at:
                fluid = cell, FLOWING if self.dry_at < math.inf else WATER_ID
            if fluid is None and molten:
                fluid = cell, LAVA_ID
            if cell[1] <= LEVEL and not molten:
                hit = cell
                break
        if hit is None:
            return
        hard = hit[1] == LEVEL and (hit[0], hit[2]) in self.hardened
        self.terrain.probe(eye, yaw, pitch, hit, OBSIDIAN if hard else STONE, self.clock)
        seen, name = fluid or (hit, EMPTY_FLUID)
        self.fluids.observe(seen, name, self.clock)
        for cell in crossed_down(eye, yaw, pitch, seen):
            self.fluids.crossed(cell, self.clock)


class TripCase(unittest.TestCase):
    def ends(self, env, status, reason=None, seconds=300):
        found = goal(env, seconds=seconds).run()
        self.assertEqual(found.status, status, found.evidence)
        if reason is not None:
            self.assertEqual(found.reason, reason, found.evidence)
        return found.evidence

    def nothing_after(self, env, name):
        self.assertEqual(env.names()[-1], name, env.log)


class WashTests(TripCase):
    """LAV-02 : la neutralisation au seau s'ajoute au détour et au passage de blocs."""

    def test_the_lava_is_neutralised_read_again_and_only_then_crossed(self):
        env = SoakEnv(THREE, stock="placing_not_permitted")
        evidence = self.ends(env, "succeeded", "arrived")
        names = env.names()
        first = names.index("hold_item")
        self.assertEqual(names[first:first + 8], ["hold_item", "walk_segment", "scan_area", "scan_area",
                                                  "empty_bucket", "fill_bucket", "scan_area", "scan_area"])
        self.assertEqual([args for name, args in env.log if name == "walk_segment"][1:3],
                         [{"to": STAND_AT}, {"to": [103, 100]}])
        self.assertEqual([args for name, args in env.log if name.endswith("_bucket")],
                         [{"at": list(POUR), "fluid": WATER}] * 2)
        self.assertNotIn("place_block", names)
        survey = next(args for name, args in env.log[first:] if name == "scan_area")["targets"]
        self.assertTrue({(98, LEVEL + 1, 100), (103, LEVEL + 1, 101)} <= {tuple(cell) for cell in survey})
        self.assertEqual((evidence["bucket_uses"][0]["status"], evidence["lava_passages"][0]["status"]),
                         ("crossed", "crossed"))
        self.assertNotIn("water_left", evidence)
        self.assertEqual((env.held, env.fluids.state(POUR)), (PAIL, DRY))

    def test_a_thin_block_seen_at_its_centre_stops_the_pour(self):
        """Vu en jeu : une torche dont la case passait pour vide a été emportée par l'eau."""
        class TorchEnv(SoakEnv):
            def _look(self, target, feet=None):
                if tuple(target) == (99, LEVEL + 1, 101):
                    self.terrain.placed(target, "minecraft:torch", self.clock)
                else:
                    super()._look(target, feet)

        env = TorchEnv(THREE, stock="placing_not_permitted")
        evidence = self.ends(env, "blocked")
        self.assertEqual(evidence["lava_passages"][0]["status"], "fragile_near")
        self.assertNotIn("empty_bucket", env.names())
        self.assertNotIn("water_left", evidence)

    def test_a_flowing_remainder_is_not_a_renewed_source(self):
        """Vu en jeu : eau reprise et prouvée, mais un reste qui coule la faisait déclarer laissée."""
        for proof, left in (("held_and_fluid", False), ("held_renewing", True)):
            env = SoakEnv(THREE, stock="placing_not_permitted")
            propose = env.propose

            def told_so(name, args, propose=propose, proof=proof):
                outcome = propose(name, args)
                if name == "fill_bucket":
                    outcome.data["bucket"].update(proof=proof, fluid_present=True)
                return outcome
            env.propose = told_so
            with self.subTest(proof):
                evidence = goal(env, seconds=300).run().evidence
                self.assertEqual("water_left" in evidence, left, evidence)

    def test_the_estimated_time_decides_between_the_blocks_and_the_bucket(self):
        for lava, count in ((river(105, 106), 2), (THREE, 3)):  # poser : 1 s par bloc, mesuré ; le seau en prend 15
            env = SoakEnv(lava)
            self.ends(env, "succeeded")
            self.assertEqual((env.names().count("place_block"), env.names().count("empty_bucket")), (count, 0))
        logs = []
        for _ in range(2):
            env = SoakEnv(THREE)
            self.ends(env, "succeeded")
            logs.append(env.log)
        self.assertEqual(logs[0], logs[1])

    def test_without_blocks_the_bucket_serves_even_for_one_cell(self):
        env = SoakEnv(river(105, 105), stock="placing_not_permitted")
        self.ends(env, "succeeded")
        self.assertEqual(env.names().count("empty_bucket"), 1)

    def test_a_way_round_is_preferred(self):
        env = SoakEnv(river(105, 107, range(95, 106)))
        evidence = self.ends(env, "succeeded")
        self.assertEqual(set(env.names()), {"walk_segment"})
        self.assertNotIn("bucket_uses", evidence)

    def test_lava_still_there_is_never_walked(self):
        env = SoakEnv(THREE, stubborn={(106, 100)}, stock="placing_not_permitted")
        evidence = self.ends(env, "blocked", "hazard")
        self.assertIn("lava_not_neutralised", evidence["detail"])
        self.assertEqual((env.names().count("scan_area"), env.names().count("empty_bucket")), (MAX_CHECKS + 2, 1))
        self.assertNotIn("edge_walk", env.names())
        self.assertLess(env.position[0], 104)

    def test_blocks_take_over_when_the_bucket_did_not_do(self):
        env = SoakEnv(THREE, stubborn={(106, 100)})
        with patch.object(lava_bridge, "PLACE_SECONDS", 20.0):  # des blocs plus lents : le seau d'abord
            evidence = self.ends(env, "succeeded")
        self.assertEqual([entry["status"] for entry in evidence["lava_passages"]], ["lava_not_neutralised", "crossed"])
        self.assertEqual(evidence["lava_passages"][1]["placed"], [[106, LEVEL, 100]])

    def test_lava_known_again_on_the_way_turns_the_player_back(self):
        env = SoakEnv(THREE, stock="placing_not_permitted")
        run = goal(env)
        while run.trip.bucket.stage != "done":
            self.assertIsNone(run.step())
        env.fluids.observe((106, LEVEL, 100), LAVA_ID, env.clock)
        found = run.run()
        self.assertEqual(found.status, "blocked", found.evidence)
        self.assertIn("lava_not_neutralised", found.evidence["detail"])
        self.assertFalse({"edge_walk", "place_block"} & set(env.names()))

    def test_a_refusal_carries_both_reasons(self):
        for options, code in (({"dimension": NETHER}, "evaporates"), ({"dimension": None}, "dimension_unknown"),
                              ({"pail": BUCKET}, "no_water_bucket")):
            with self.subTest(code):
                env = SoakEnv(THREE, stock="no_blocks", **options)
                detail = self.ends(env, "blocked", "hazard")["detail"]
                self.assertIn("no_blocks", detail)
                self.assertIn(code, detail)
                self.assertFalse({"hold_item", "empty_bucket"} & set(env.names()))

    def test_in_the_nether_the_blocks_serve(self):
        env = SoakEnv(THREE, dimension=NETHER)
        self.ends(env, "succeeded")
        self.assertEqual((env.names().count("place_block"), env.names().count("empty_bucket")), (3, 0))

    def test_too_little_time_left_pours_nothing(self):
        env = SoakEnv(THREE)
        with patch.object(travel_run, "PASSAGE_MARGIN", 60.0):
            self.assertIn("budget", self.ends(env, "blocked", seconds=60)["detail"])
        self.assertNotIn("hold_item", env.names())


class TakeBackTests(TripCase):
    """L'eau est reprise et prouvée, sinon signalée avec sa place."""

    LEFT = {"at": list(POUR), "proven": True}

    def env(self, **script):
        env = SoakEnv(THREE, stock="placing_not_permitted")
        env.script = script
        return env

    def test_a_request_refused_without_any_input_is_made_again(self):
        env = self.env(fill_bucket=[told("refused", "moved", "refused", "precondition")] * 2)
        self.assertNotIn("water_left", self.ends(env, "succeeded"))
        self.assertEqual(env.names().count("fill_bucket"), 3)

    def test_water_that_cannot_be_taken_back_is_told_with_its_place(self):
        env = self.env(fill_bucket=[told("refused", "out_of_reach", "refused", "precondition")] * 9)
        evidence = self.ends(env, "blocked")
        self.assertEqual((evidence["water_left"], evidence["bucket_uses"][0]["reason"]), (self.LEFT, "out_of_reach"))
        self.assertEqual(env.names().count("fill_bucket"), TAKE_TRIES)
        self.assertNotIn("edge_walk", env.names())

    def test_a_press_without_the_effect_is_never_sent_again(self):
        env = self.env(fill_bucket=[told("stopped", "fluid_unchanged", "failed", "action_failed")])
        self.assertEqual(self.ends(env, "blocked")["water_left"], self.LEFT)
        self.assertEqual(env.names().count("fill_bucket"), 1)

    def test_a_pour_without_any_effect_leaves_nothing(self):
        env = self.env(empty_bucket=[told("stopped", "no_effect", "failed", "action_failed")])
        evidence = self.ends(env, "blocked")
        self.assertNotIn("water_left", evidence)
        self.assertEqual((env.names().count("empty_bucket"), env.names().count("fill_bucket")), (1, 0))

    def test_an_uncertain_pour_is_read_again_never_sent_again(self):
        env = self.env()
        env.blurred, env.settled = {"empty_bucket"}, told("emptied", "emptied")
        self.ends(env, "succeeded")
        self.assertEqual((env.names().count("empty_bucket"), env.names().count("reconcile")), (1, 1))
        env = self.env()
        env.blurred, env.settled = {"empty_bucket"}, told("uncertain", "effect_unproven", "uncertain")
        evidence = self.ends(env, "uncertain", "effect_unverified")
        self.assertEqual(evidence["water_left"], {"at": list(POUR), "proven": False})
        self.nothing_after(env, "reconcile")

    def test_a_stop_or_a_lost_focus_during_a_request_sends_nothing_more(self):
        for code, engine in (("stopped", "stopped"), ("focus_lost", "effect_unverified")):
            for name, proven in (("empty_bucket", False), ("fill_bucket", True)):
                with self.subTest(code=code, name=name):
                    env = self.env(**{name: [told("interrupted", code, "uncertain", engine)]})
                    evidence = self.ends(env, "uncertain", "effect_unverified")
                    self.assertEqual(evidence["water_left"], {"at": list(POUR), "proven": proven})
                    self.nothing_after(env, name)

    def test_a_stop_or_a_lost_focus_while_the_water_flows_sends_nothing_more(self):
        for error, code in ((Stopped("F8"), "stopped"), (FocusLost("fenêtre"), "focus_lost")):
            with self.subTest(code):
                env = self.env()
                env.cut = error
                self.assertEqual(self.ends(env, "blocked", code)["water_left"], self.LEFT)
                self.nothing_after(env, "empty_bucket")


class DouseTests(TripCase):
    """LAV-03 : joueur en feu, sans eau connue accessible."""

    def env(self, lava=(), **options):
        env = SoakEnv(lava, alight=True, **options)
        env.burns, env.script = [BURNING], {"walk_segment": [FIRE_FIRST]}
        return env

    def test_the_water_poured_underfoot_puts_the_player_out_and_is_taken_back(self):
        env = self.env()
        evidence = self.ends(env, "succeeded", "arrived")
        self.assertEqual(env.names()[:7], ["walk_segment", "escape_fire", "hold_item", "empty_bucket", "fill_bucket",
                                           "scan_area", "walk_segment"])
        self.assertEqual(env.log[3][1], {"at": list(HERE), "fluid": WATER, "underfoot": True})
        self.assertEqual(evidence["bucket_uses"],
                         [{"use": "fire", "status": "extinguished", "at": list(HERE), "extinguished": True}])
        self.assertNotIn("water_left", evidence)
        self.assertEqual((env.burning, env.held, env.fluids.state(HERE)), (False, PAIL, DRY))

    def test_near_lava_the_player_first_goes_where_the_water_cannot_push_him_into_it(self):
        env = self.env({(103, 100)})
        self.ends(env, "succeeded")
        names = env.names()
        self.assertEqual(names[2], "walk_segment")
        self.assertLess(names.index("walk_segment", 2), names.index("empty_bucket"))
        x, _, z = next(args["at"] for name, args in env.log if name == "empty_bucket")
        self.assertGreater(max(abs(x - 103), abs(z - 100)), 5)

    def test_known_water_nether_or_no_bucket_pour_nothing(self):
        cases = ((self.env(dimension=NETHER), "evaporates"), (self.env(pail=BUCKET), "no_water_bucket"))
        for env, code in cases:
            with self.subTest(code):
                evidence = self.ends(env, "succeeded")
                self.assertEqual(evidence["bucket_uses"], [{"use": "fire", "status": code}])
                self.assertFalse({"hold_item", "empty_bucket"} & set(env.names()))
        env = self.env()
        env.burns = [fire(**SAFE)]  # éteint dans une eau connue
        self.assertNotIn("bucket_uses", self.ends(env, "succeeded"))
        self.assertNotIn("empty_bucket", env.names())

    def test_a_player_not_read_in_the_water_is_not_said_put_out(self):
        env = self.env()
        env.drift = 1.2
        evidence = self.ends(env, "succeeded")
        self.assertEqual((evidence["bucket_uses"][0]["status"], evidence["bucket_uses"][0]["extinguished"]),
                         ("fire_unproven", False))
        self.assertEqual(env.names().count("fill_bucket"), 1)

    def test_water_left_underfoot_ends_the_goal_with_its_place(self):
        env = self.env()
        env.script["fill_bucket"] = [told("refused", "moved", "refused", "precondition")] * 9
        evidence = self.ends(env, "blocked", "water_left")
        self.assertEqual(evidence["water_left"], {"at": list(HERE), "proven": True})
        self.nothing_after(env, "fill_bucket")

    def test_a_stop_or_a_lost_focus_sends_nothing_more(self):
        for code, engine in (("stopped", "stopped"), ("focus_lost", "effect_unverified")):
            for name in ("empty_bucket", "fill_bucket"):
                with self.subTest(code=code, name=name):
                    env = self.env()
                    env.script[name] = [told("interrupted", code, "uncertain", engine)]
                    found = goal(env).run()
                    self.assertEqual((found.reason, found.evidence["water_left"]["at"]), (code, list(HERE)),
                                     found.evidence)
                    self.nothing_after(env, name)


class RuleTests(unittest.TestCase):
    """Où l'eau peut être versée, et ce que les cartes en gardent."""

    def setUp(self):
        self.env = SoakEnv(THREE)
        self.maps = self.env.terrain, self.env.fluids
        self.wash = Wash((103, 65, 100), (109, 65, 100), tuple((x, 100) for x in range(104, 110)),
                         tuple((x, LEVEL, 100) for x in range(105, 108)), PAIL, POUR, (104 - STAND, 65, 100))

    def test_the_current_must_find_known_ground_behind_the_player(self):
        stand, east = self.wash.stand, (1, 0)
        self.assertIsNone(push_refusal(*self.maps, stand, east))
        for change, code in ((lambda: self.env.terrain.cells.pop((98, LEVEL, 100)), "push_unproven"),
                             (lambda: self.env.terrain.cleared((98, LEVEL, 103), 2.0), "slope_near"),
                             (lambda: self.env.fluids.observe((97, LEVEL, 97), LAVA_ID, 2.0), "slope_near")):
            with self.subTest(code):
                self.setUp()
                change()
                self.assertEqual(push_refusal(*self.maps, stand, east), code)
        self.setUp()
        for z in (99, 100, 101):
            self.env.terrain.placed((99, 65, z), STONE, 2.0)
        self.assertIsNone(push_refusal(*self.maps, stand, east))  # un mur arrête aussi bien
        self.assertIsNotNone(push_refusal(*self.maps, stand, (-1, 0)))  # il serait poussé vers la lave

    def test_a_wash_keeps_the_lava_asked_for_and_what_water_breaks(self):
        self.assertIsNone(wash_refusal(*self.maps, self.wash, AT))
        self.assertEqual(wash_refusal(*self.maps, self.wash, (106, LEVEL, 102)), "goal_cell")
        for change, code in ((lambda: self.env.terrain.placed((103, 65, 102), "minecraft:torch", 2.0), "fragile_near"),
                             (lambda: self.env.fluids.observe((104, 65, 101), WATER_ID, 2.0), "water_near")):
            with self.subTest(code):
                self.setUp()
                change()
                self.assertEqual(wash_refusal(*self.maps, self.wash), code)
        self.setUp()
        far = dataclasses.replace(self.wash, gaps=(*self.wash.gaps, (111, LEVEL, 100)))
        self.assertEqual(wash_refusal(*self.maps, far), "too_far")

    def test_pouring_underfoot_needs_free_sides_and_no_slope(self):
        env = SoakEnv()
        self.assertIsNone(calm_refusal(env.terrain, env.fluids, HERE))
        env.terrain.placed((101, 65, 100), STONE, 2.0)
        self.assertEqual(calm_refusal(env.terrain, env.fluids, HERE), "push_unproven")
        for change in (lambda env: env.terrain.cleared((104, LEVEL, 103), 2.0),
                       lambda env: env.fluids.observe((95, LEVEL, 100), LAVA_ID, 2.0)):
            env = SoakEnv()
            change(env)
            self.assertEqual(calm_refusal(env.terrain, env.fluids, HERE), "slope_near")

    def test_the_fire_that_burnt_the_player_does_not_forbid_the_bucket(self):
        """Vu en jeu : le feu dont le joueur sortait, à moins de cinq cases, comptait comme une pente."""
        for x, change, code in (
                (103, lambda env: None, None), (101, lambda env: None, "slope_near"),  # au contact : s'écarter d'abord
                (103, lambda env: env.terrain.cells.pop((103, LEVEL, 100)), None),
                (103, lambda env: env.terrain.cells.pop((103, LEVEL, 100)) and env.terrain.cleared(
                    (103, LEVEL, 100), 2.0), "slope_near"),
                (103, lambda env: env.terrain.placed((103, LEVEL, 100), "minecraft:magma_block", 2.0), "slope_near")):
            with self.subTest(x=x, code=code):
                env = SoakEnv()
                env.terrain.placed((x, 65, 100), "minecraft:fire", 2.0)
                change(env)
                self.assertEqual(calm_refusal(env.terrain, env.fluids, HERE), code)

    def test_a_cell_wetted_by_the_water_is_never_said_dry_without_a_new_reading(self):
        fluids = self.env.fluids
        fluids.observe((90, LEVEL, 100), WATER_ID, 2.0)
        fluids.observe(POUR, WATER_ID, 2.0)
        forget_flow(fluids, frozenset({(90, LEVEL, 100)}), POUR)
        self.assertEqual((fluids.state(POUR), fluids.state((90, LEVEL, 100))), (UNKNOWN, WATER))
        doubt_flow(fluids, POUR)  # eau restée là : plus rien autour n'est prouvé sec, la lave reste connue
        self.assertEqual((fluids.state((102, 65, 100)), fluids.state((105, LEVEL, 100))), (UNKNOWN, LAVA))


class BurntBucketEnv(BucketEnv):
    """But ``bucket`` d'un joueur qui prend feu."""

    def __init__(self, burning=False):
        super().__init__({(108, 100)})
        self.burning = burning

    def on_fire(self):
        return self.burning

    def propose(self, name, args):
        if name != "escape_fire":
            return super().propose(name, args)
        self.log.append((name, args))
        self.burning, self.position = False, (100.5, 65.0, 103.5)
        return fire("extinguished", "in_known_water", **SAFE)


class BucketGoalFireTests(unittest.TestCase):
    """Joueur qui prend feu pendant le but ``bucket`` : réagir, puis reprendre sans refaire un clic parti."""

    def run_it(self, env):
        return run_any_goal(env, FILL)

    def test_a_request_refused_by_the_fire_is_taken_up_after_the_reaction(self):
        for name in ("fill_bucket", "hold_item"):
            with self.subTest(name):
                env = BurntBucketEnv()
                env.script = {name: [FIRE_FIRST]}
                found = self.run_it(env)
                self.assertEqual((found.status, found.reason), ("succeeded", "filled"), found.evidence)
                after = env.names()[env.names().index("escape_fire"):]
                self.assertEqual(after[:2], ["escape_fire", "walk_segment"])
                self.assertEqual(after[-1], "fill_bucket")
                self.assertEqual(env.names().count("escape_fire"), 1)

    def test_a_click_already_made_is_never_made_again(self):
        proven = told("filled", "filled")
        for first, settled in ((proven, None), (told("uncertain", "effect_unproven", "uncertain"), proven)):
            with self.subTest(first.status):
                env = BurntBucketEnv(burning=True)
                env.script, env.settled = {"fill_bucket": [first]}, settled
                found = self.run_it(env)
                self.assertEqual((found.status, found.reason), ("succeeded", "filled"), found.evidence)
                self.assertEqual((env.names().count("fill_bucket"), env.names()[-1]), (1, "escape_fire"))

    def test_the_goal_itself_is_unchanged(self):
        self.assertEqual(parse_goal(FILL, SimpleNamespace(zone=ZONE)).request.underfoot, False)


class UnderfootTests(buckets.BucketCase):
    """Touches réelles sur le bureau simulé : verser et reprendre dans la case du joueur."""

    start, propose, presses = (getattr(buckets.EngineTests, name) for name in ("start", "propose", "presses"))

    def ask_here(self, action, fluid=WATER, underfoot=True):
        request = BucketRequest(action, fluid, HERE, False, buckets.DIMENSION, underfoot)
        return self.current.perform(lambda bucketer: bucketer.transfer(request))

    def test_one_press_each_with_the_gaze_short_of_the_vertical(self):
        self.build(slots=((PAIL, 1),))
        self.ask_here("empty")
        self.ended("emptied", "emptied", (BUCKET, 1))
        self.assertEqual((self.world.fluids, self.world.pitch), ({HERE: SOURCES[WATER]}, STEEP_LIMIT))
        self.build(fluids={HERE: SOURCES[WATER]})
        self.ask_here("fill")
        self.ended("filled", "filled", (PAIL, 1))
        self.assertEqual(self.world.fluids, {})

    def test_only_water_and_only_when_asked(self):
        self.build(slots=((PAIL, 1),))
        self.refused("player_in_target", lambda: self.ask_here("empty", underfoot=False))
        self.build(fluids={HERE: SOURCES[LAVA]})
        self.refused("player_in_target", lambda: self.ask_here("fill", LAVA))
        reading = SimpleNamespace(screen="jeu", position=buckets.ASHORE, yaw=0.0, pitch=0.0,
                                  dimension=buckets.DIMENSION)
        with self.assertRaisesRegex(Uncertain, "underfoot"):
            plan_bucket(buckets.CONFIG, reading, "fill_bucket", {"at": list(HERE), "fluid": LAVA, "underfoot": True})

    def test_the_engine_confirms_both_requests(self):
        self.start(lambda case: case.build(slots=((PAIL, 1),)))
        for name, status in (("empty_bucket", "emptied"), ("fill_bucket", "filled")):
            result = self.propose(name, at=HERE, fluid=WATER, underfoot=True)
            self.assertEqual((result["status"], result.get("bucket", {}).get("status")), ("confirmed", status), result)
            self.clock.advance(0.2)
            self.world.run()
        self.assertEqual((self.presses(), self.engine.pending), (2, None))


class FirePriorityTests(fires.EngineCase):
    """``fire_first`` ne laisse passer que le seau d'eau tenu puis versé aux pieds, sur un sol sûr, après une réaction
    sans eau connue. Les cartes apprennent toujours un bloc après l'abandon : sans cela, la règle de B2 cède déjà sa
    priorité à toute action."""

    FEET = (105, 65, 100)  # case des pieds en ``SAFE``
    HOLD = ("hold_item", {"item": PAIL})
    POUR_HERE = ("empty_bucket", {"at": list(FEET), "fluid": WATER, "underfoot": True})

    def abandon(self, position=fires.SAFE, reason="no_known_water", ground=None):
        """Vraie réaction qui finit par ``reason`` ; ``ground`` : colonnes de sol connues à ce moment. Le joueur est
        ensuite posé en ``SAFE``, le terrain de nouveau connu, l'eau non."""
        self.start(position)
        self.engine.permits = lambda name, internal=False: True  # seule la priorité du feu est jugée ici
        self.forget_water()
        self.burn()
        whole = dict(self.terrain.cells)
        if ground is not None:
            for cell in [cell for cell in whole if (cell[0], cell[2]) not in fires.LAVA_POOL | ground]:
                del self.terrain.cells[cell]
        self.assertEqual(self.propose()["fire"]["reason"], reason)
        self.terrain.cells.update(whole)
        self.terrain.placed((90, 64, 90), STONE, 2.0)
        self.move(fires.SAFE)
        self.burn()
        self.keys.clear()

    def move(self, position):
        self.world.position, self.world.velocity = list(position), [0.0, 0.0, 0.0]

    def judged(self, *requests):
        """Pour chaque demande, passée au vrai moteur : ``fire_first`` la retient-il ? Aucune touche n'est pressée."""
        found = ["fire_first" in self.propose(name, **args).get("reason", "") for name, args in requests]
        self.assertEqual(self.keys, [])
        return found

    def test_the_bucket_passes_after_a_reaction_without_known_water(self):
        self.abandon()
        self.assertEqual(self.judged(self.HOLD, self.POUR_HERE), [False, False])

    def test_without_an_abandoned_reaction_nothing_passes(self):
        self.start(fires.SAFE)
        self.engine.permits = lambda name, internal=False: True
        self.forget_water()
        self.burn()
        self.assertEqual(self.judged(self.HOLD, self.POUR_HERE), [True, True])

    def test_a_contact_read_again_holds_the_bucket(self):
        self.abandon()
        self.move(fires.IN_LAVA)
        self.assertEqual(self.judged(self.HOLD, self.POUR_HERE), [True, True])
        self.abandon()
        self.terrain.placed(self.FEET, "minecraft:fire", 2.0)
        self.assertEqual(self.judged(self.HOLD, self.POUR_HERE), [True, True])

    def test_a_new_contact_with_unchanged_maps_holds_the_bucket_until_the_player_is_safe_again(self):
        self.start(fires.SAFE)
        self.engine.permits = lambda name, internal=False: True
        self.forget_water()
        self.burn()
        self.assertEqual(self.propose()["fire"]["reason"], "no_known_water")
        self.keys.clear()
        self.move(fires.IN_LAVA)
        self.assertEqual(self.judged(self.HOLD, self.POUR_HERE), [True, True])
        self.move(fires.SAFE)
        self.assertEqual(self.judged(self.HOLD, self.POUR_HERE, ("hold_item", {"item": COBBLE})), [False, False, True])

    def test_a_reaction_ended_without_safe_ground_does_not_open_the_way(self):
        for reason, ground in (("no_safe_ground", set()), ("margin_ground", {(104, 100)})):
            with self.subTest(reason):
                self.abandon(fires.IN_LAVA, reason, ground)
                self.assertEqual(self.judged(self.HOLD, self.POUR_HERE), [True, True])

    def test_the_margin_of_lava_holds_the_bucket(self):
        self.abandon()
        self.move((104.5, 65.0, 100.5))
        here = ("empty_bucket", {**self.POUR_HERE[1], "at": [104, 65, 100]})
        self.assertEqual(self.judged(self.HOLD, here), [True, True])

    def test_any_other_item_or_pour_is_held(self):
        self.abandon()
        pour = self.POUR_HERE[1]
        self.assertEqual(self.judged(
            ("hold_item", {"item": COBBLE}), ("hold_item", {"item": FILLED[LAVA]}), ("hold_item", {"item": BUCKET}),
            ("empty_bucket", {"at": pour["at"], "fluid": WATER}), ("empty_bucket", {**pour, "at": [106, 65, 100]}),
            ("empty_bucket", {**pour, "fluid": LAVA}), ("fill_bucket", pour)), [True] * 7)

    def test_accessible_water_learnt_since_comes_before_the_bucket(self):
        self.abandon()
        self.fluids.observe((115, 64, 100), WATER_ID, 2.0)  # eau vue, mais dont la surface n'est pas prouvée
        self.assertEqual(self.judged(self.HOLD, self.POUR_HERE), [False, False])
        for x, z in fires.POND:
            self.fluids.observe((x, 64, z), WATER_ID, 2.0)
        self.assertEqual(self.judged(self.HOLD, self.POUR_HERE), [True, True])
        result = self.propose()
        self.assertEqual((result["status"], result["fire"]["reason"]), ("confirmed", "in_known_water"), result)


class CarriedTests(unittest.TestCase):
    def test_a_water_bucket_is_read_in_the_hotbar_or_in_the_known_inventory(self):
        def env(item, known=()):
            slot = SimpleNamespace(item=SimpleNamespace(ok=True, value=item))
            control = SimpleNamespace(last_inventory=SimpleNamespace(slots=known), observer=SimpleNamespace(
                last_read=SimpleNamespace(hotbar=SimpleNamespace(slots=[slot]))))
            return ScreenGoalEnv(SimpleNamespace(config=None), control)
        self.assertTrue(env(PAIL).water_bucket())
        self.assertTrue(env(None, [None, (PAIL, 1)]).water_bucket())
        for item in (BUCKET, FILLED[LAVA], None):
            self.assertFalse(env(item).water_bucket())


class SoakSimulation(WorldSimulation):
    """Backend du moteur au-dessus de ``SoakEnv`` : seau, regards et marche au bord compris."""

    MOVES = (*WorldSimulation.MOVES, "empty_bucket", "fill_bucket", "scan_area")
    internal_capabilities = WorldSimulation.internal_capabilities + ("empty_bucket", "fill_bucket")
    internal = frozenset(internal_capabilities)
    last_fire = None

    def bucket_report(self):
        return self.reports.get("bucket")

    def fire_douses(self, state, name, args):
        view = FireMap(self.terrain, self.fluids, state.reading.position, lambda position: True)
        return douse_allowed(self.last_fire, view, name, args)

    def _pause(self, seconds):
        super()._pause(seconds)
        self.world.clock += seconds

    def execute(self, action, before):
        if action.label in ("empty_bucket", "fill_bucket"):
            args = {"at": list(action.target), "fluid": action.item,
                    **({"underfoot": True} if action.kind == "underfoot" else {})}
        elif action.label == "scan_area":
            args = {"targets": [list(cell) for cell in action.target], "water": True}
        elif action.kind == "edge":
            args = {"to": [math.floor(action.target[0]), math.floor(action.target[2])], "edge": True}
        else:
            super().execute(action, before)
            if action.label == "escape_fire":
                self.last_fire = self.reports["fire"]
            return
        self.guard()
        began = self.world.clock
        outcome = self.world.propose(action.label, args)
        self.clock.advance(self.world.clock - began)
        self.reports, self.burning = outcome.data, self.world.burning


class DelegatedBucketTests(Fixture, unittest.TestCase):
    """Entrée publique : ``delegate`` d'un trajet, vrais serveur, session, moteur et ``ScreenGoalEnv``."""

    KIND = "json"

    def travel(self, world):
        config = dataclasses.replace(find_config(), zone=ZONE)
        sim = SoakSimulation(config, self.clock, world)
        sim.burning = world.burning
        rig = self.rig(sim=sim, config=config)
        rig.engine.started = True  # l'origine de départ est vérifiée ailleurs
        replies = self.serve(rig, [delegate(goal={"kind": "move_to", "at": list(AT), "seconds": 400}), *statuses(80)])
        self.assertEqual(replies[0].value["status"], "in_progress", replies[0].error)
        report = replies[-1].value["result"]["report"]
        self.assertIsNone(rig.engine.pending)
        self.assertIsNone(rig.memory.pending(*rig.session.scope))
        return report, report["evidence"]

    def test_a_lava_river_is_neutralised_and_crossed(self):
        world = SoakEnv(THREE)
        report, evidence = self.travel(world)
        self.assertEqual((report["status"], report["reason"]), ("succeeded", "arrived"), report)
        self.assertEqual([name for name in world.names() if name.endswith("_bucket")], ["empty_bucket", "fill_bucket"])
        self.assertEqual([entry["status"] for entry in evidence["bucket_uses"]], ["crossed"])
        self.assertNotIn("water_left", evidence)

    def test_a_burning_player_is_put_out_then_goes_on(self):
        world = SoakEnv(alight=True)
        world.burns = [fire("burning", "no_known_water", cause="lava", **SAFE)]
        report, evidence = self.travel(world)
        self.assertEqual(report["status"], "succeeded", report)
        self.assertEqual(world.names()[:5], ["escape_fire", "hold_item", "empty_bucket", "fill_bucket", "scan_area"])
        self.assertEqual(evidence["bucket_uses"][0]["status"], "extinguished")
        self.assertFalse(world.burning)


if __name__ == "__main__":
    unittest.main()
