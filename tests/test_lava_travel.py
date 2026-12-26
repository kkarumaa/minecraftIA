"""Lave dans les trajets (B3 : LAV-01, LAV-02, LAV-03) **en simulation** : marge, détour, passage de blocs, refus,
réaction d'urgence à pied et à bord. Monde et durées de ``travel_sim`` ; aucune fenêtre, aucune entrée réelle."""

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from minecraftia import travel_run
from minecraftia.goals import Outcome
from minecraftia.lava_bridge import GAP, Bridge, column_kind, edge_refusal, item_refusal, overhangs
from minecraftia.move_run import MoveRun, parse_move_goal
from minecraftia.sail import lane_refusal
from minecraftia.screen_walk import SNEAKING, choose_mode
from minecraftia.state import Uncertain
from minecraftia.swim import ledge, line_refusal
from minecraftia.travel import plan_bridge, walker_view
from minecraftia.travel_run import MARGIN_AIMS, MARGIN_LOOKS, MAX_ESCAPES
from minecraftia.water_map import EMPTY_FLUID, LAVA
from test_move_to_goal import CONFIG
from test_travel import plan
from test_travel_boat import EAST, LAKE, WEST, FerryEnv, told
from travel_sim import LAVA_ID, LEVEL, RiverEnv, river

COBBLE = "minecraft:cobblestone"
AT = (112, 65, 100)
FIRE_FIRST = Outcome("refused", "fire_first : contact prouvé avec la lave ; escape_fire passe avant.", "precondition")


def goal(env, at=AT, seconds=300):
    return MoveRun(parse_move_goal({"kind": "move_to", "at": list(at), "seconds": seconds}, CONFIG), env)


def fire(status="extinguished", reason="in_known_water", outcome="confirmed", **found):
    return Outcome(outcome, f"{status} : {reason}", "", {"fire": {
        "status": status, "reason": reason, "in_water": None, "in_lava": False, **found}})


class LavaEnv(RiverEnv):
    """``lava`` : colonnes de lave. Blocs du joueur : ``stock`` (``(objet, nombre)`` ou un motif de refus)."""

    def __init__(self, lava, *, stock=(COBBLE, 16), water=(), **options):
        super().__init__(set(water), **options)
        self.lava, self.stock, self.held, self.burns = set(lava), stock, None, []
        for x, z in lava:
            for y in range(LEVEL - 2, LEVEL + 1):
                self.terrain.cleared((x, y, z), 1.0)
            self.fluids.observe((x, LEVEL, z), LAVA_ID, 1.0)

    def passage_blocks(self):
        return self.stock if isinstance(self.stock, str) else (*self.stock, lambda cell: None)

    def on_fire(self):
        return bool(self.burns)

    def propose(self, name, args):
        if name == "escape_fire":
            self.log.append((name, args))
            self.clock += 5.0
            found = self.burns.pop(0)
            return found(self) if callable(found) else found
        if self.script.get(name):
            return super().propose(name, args)
        if name == "walk_segment" and args.get("edge"):
            return self._edge(args)
        if name == "hold_item":
            self.held = args["item"]
        if name == "place_block":
            return self._place(args)
        if name in ("walk_segment", "step_segment"):
            before = self.position
            outcome = super().propose(name, args)
            # Marche ordinaire : jamais dans la marge, hors des colonnes que le corps occupait déjà.
            view = walker_view(self.terrain, self.fluids, before)
            column = args["to"][0], args["to"][-1]
            assert view.classify((column[0], round(self.position[1]), column[1])) != "hazard", (args, self.log)
            return outcome
        return super().propose(name, args)

    def _edge(self, args):
        """Accroupi : retenu au bord d'une colonne sans bloc, le corps déborde de 0,25."""
        self.log.append(("edge_walk", args))
        x, z = args["to"]
        end = x + 0.5, z + 0.5
        assert edge_refusal(self.terrain, self.fluids, self.position, end) is None, (self.position, args)
        self.clock += 2.0
        if self.fluids.state((x, LEVEL, z)) == LAVA:
            way = 1 if x > self.position[0] else -1
            self.position = (x + 0.25 if way > 0 else x + 0.75, 65.0, end[1])
        else:
            self.position = (end[0], 65.0, end[1])
        return Outcome("confirmed")

    def _place(self, args):
        cell = tuple(args["target"])
        self.log.append(("place_block", args))
        assert self.held == args["item"] and overhangs(self.position, cell), (self.held, self.position, cell)
        self.clock += 4.0
        self.terrain.placed(cell, args["item"], self.clock)
        self.fluids.observe(cell, EMPTY_FLUID, self.clock)
        return Outcome("confirmed")


class MarginTests(unittest.TestCase):
    """LAV-01 : la marge complète pour la marche, la nage et le bateau."""

    def test_no_walk_enters_the_margin_even_when_the_way_is_longer(self):
        env = LavaEnv({(106, 100)}, stock="no_blocks")
        found = goal(env).run()
        self.assertEqual((found.status, found.reason), ("succeeded", "arrived"), found.evidence)
        self.assertEqual(set(env.names()), {"walk_segment"})
        self.assertGreater(len(env.names()), 1)  # la ligne droite passe sur la lave : détour

    def test_a_doubtful_cell_near_known_lava_is_never_walked(self):
        env = LavaEnv({(106, 100)})
        view = walker_view(env.terrain, env.fluids)
        self.assertEqual((view.classify((105, 65, 99)), view.classify((104, 65, 100))), ("hazard", "walkable"))
        del env.fluids.cells[(105, 65, 100)]  # case voisine jamais lue, au contact de la lave
        self.assertEqual(walker_view(env.terrain, env.fluids).classify((104, 65, 100)), "hazard")

    def test_the_columns_of_the_body_may_be_left(self):
        env = LavaEnv({(106, 100)})
        here = (105.5, 65.0, 100.5)
        self.assertEqual(walker_view(env.terrain, env.fluids).classify((105, 65, 100)), "hazard")
        self.assertEqual(walker_view(env.terrain, env.fluids, here).classify((105, 65, 100)), "walkable")
        env.position = here
        name, to = plan(env, (95, 65, 100), here).action
        self.assertEqual(name, "walk_segment")
        self.assertLess(to[0], 105)

    def test_a_player_held_at_the_edge_of_lava_steps_back_onto_the_block_that_bears_him(self):
        """Vu en jeu : tout au bord, le corps ne couvre plus que la colonne de lave et tout pas était refusé."""
        env = LavaEnv({(106, 100)})
        here = (106.3, 65.0, 100.5)
        self.assertEqual(ledge(env.terrain, env.fluids, here), (105, 100))
        view = walker_view(env.terrain, env.fluids, here)
        self.assertEqual((view.classify((105, 65, 100)), view.classify((106, 65, 100))), ("walkable", "hazard"))
        self.assertEqual(choose_mode(view, here, (105.5, 100.5)), SNEAKING)
        with self.assertRaisesRegex(Uncertain, "hazard_on_path"):
            choose_mode(view, here, (107.5, 100.5))

    def test_lava_just_discovered_is_looked_around_then_walked_around(self):
        class Discovered(LavaEnv):
            def _look(self, target, feet=None):
                if (target[0], target[2]) not in self.lava:
                    super()._look(target, feet)

        for scan, status in ((True, "succeeded"), (False, "blocked")):
            with self.subTest(scan=scan):
                env = Discovered({(107, z) for z in range(98, 103)}, stock="no_blocks", scan=scan)
                env.position = (107.3, 65.0, 100.5)
                for cell in [cell for cell in env.fluids.cells if cell[1] > LEVEL]:
                    del env.fluids.cells[cell]  # rien n'a encore été regardé que la lave
                self.assertEqual(goal(env).run().status, status)
                self.assertEqual(env.log[0], ("walk_segment", {"to": [106, 100]}))
                looks = [args["targets"] for name, args in env.log if name == "scan_area"]
                self.assertEqual(bool(looks), scan)
                self.assertTrue(all(len(targets) <= MARGIN_AIMS for targets in looks))
                self.assertLessEqual(len(looks), MARGIN_LOOKS)

    def test_without_lava_the_map_is_the_one_of_the_terrain(self):
        env = RiverEnv(river(104, 108))
        self.assertIs(walker_view(env.terrain, env.fluids), env.terrain)
        self.assertIs(walker_view(env.terrain, None), env.terrain)

    def test_a_swimmer_keeps_away_from_a_neighbour_never_seen_beside_lava(self):
        env = RiverEnv(river(104, 110))
        afloat = (104.5, 64.2, 100.5)
        self.assertIsNone(line_refusal(env.terrain, env.fluids, afloat, (108, 100), LEVEL))
        env.fluids.observe((106, LEVEL, 102), LAVA_ID, 2.0)  # à deux cases de la ligne
        del env.fluids.cells[(106, LEVEL, 101)]
        self.assertEqual(line_refusal(env.terrain, env.fluids, afloat, (108, 100), LEVEL), "hazard_on_path")

    def test_a_boat_keeps_away_from_a_neighbour_never_seen_beside_lava(self):
        env = RiverEnv(river(104, 112))
        lane = (106.5, 64.1, 100.5), (110.5, 100.5), LEVEL
        self.assertIsNone(lane_refusal(env.terrain, env.fluids, *lane))
        env.fluids.observe((108, LEVEL, 103), LAVA_ID, 2.0)  # à deux cases du bord du passage
        del env.fluids.cells[(108, LEVEL, 102)]
        self.assertEqual(lane_refusal(env.terrain, env.fluids, *lane), "hazard_on_path")

    def test_the_backend_without_swimming_keeps_the_margin_too(self):
        env = LavaEnv({(106, 100)}, stock="no_blocks")
        env.swim_offered = lambda: False
        found = goal(env).run()
        self.assertEqual(found.status, "succeeded", found.evidence)


class PassageTests(unittest.TestCase):
    """LAV-02 : rivière de lave de deux cases, sans détour."""

    LAVA = river(105, 106)

    def test_a_way_round_is_preferred_and_nothing_is_placed(self):
        env = LavaEnv(river(105, 106, range(95, 106)))
        found = goal(env).run()
        self.assertEqual(found.status, "succeeded", found.evidence)
        self.assertNotIn("place_block", env.names())

    def test_two_blocks_are_placed_from_the_edge_each_before_it_is_walked(self):
        env = LavaEnv(self.LAVA)
        found = goal(env).run()
        self.assertEqual((found.status, env.position), ("succeeded", (112.5, 65.0, 100.5)), found.evidence)
        names = env.names()
        first = names.index("hold_item")
        self.assertEqual(names[first:first + 6],
                         ["hold_item", "edge_walk", "place_block", "edge_walk", "place_block", "edge_walk"])
        passage, = found.evidence["lava_passages"]
        self.assertEqual((passage["status"], passage["item"]), ("crossed", COBBLE))
        self.assertEqual([cell[0] for cell in passage["placed"]], [105, 106])
        self.assertEqual([args.get("sneak") for name, args in env.log if name == "place_block"], [True, True])

    def test_a_refusal_carries_its_reason(self):
        for stock, code in (("placing_not_permitted", "placing_not_permitted"), ("no_blocks", "no_blocks"),
                            ("sneak_toggled", "sneak_toggled"), ("sneak_mode_unknown", "sneak_mode_unknown"),
                            ((COBBLE, 1), "no_proven_passage")):  # une pile trop courte
            with self.subTest(code):
                env = LavaEnv(self.LAVA, stock=stock)
                found = goal(env).run()
                self.assertEqual((found.status, found.reason), ("blocked", "hazard"), found.evidence)
                self.assertIn(code, found.evidence["detail"])
                self.assertFalse({"place_block", "hold_item", "edge_walk"} & set(env.names()))

    def test_the_permission_of_each_cell_is_asked(self):
        env = LavaEnv(self.LAVA)
        env.passage_blocks = lambda: (COBBLE, 16, lambda cell: "target_not_permitted")
        self.assertEqual(goal(env).run().reason, "hazard")
        self.assertNotIn("place_block", env.names())

    def test_the_cell_asked_by_the_goal_is_never_covered(self):
        """Lave à puiser (but ``bucket``) : le passage ne pose jamais de bloc sur la case demandée."""
        seen = []

        def spy(terrain, fluids, position, block, bridge, **options):
            seen.append((bridge.allows(tuple(block)), bridge.allows((105, 64, 100))))
            return plan_bridge(terrain, fluids, position, block, bridge, **options)

        with mock.patch("minecraftia.travel_run.plan_bridge", spy):
            found = goal(LavaEnv(self.LAVA)).run()
        self.assertEqual(found.status, "succeeded", found.evidence)
        self.assertEqual(set(seen), {("goal_cell", None)})

    def test_too_little_time_left_starts_no_passage(self):
        env = LavaEnv(self.LAVA)
        with mock.patch.object(travel_run, "PASSAGE_MARGIN", 60.0):
            found = goal(env, seconds=60).run()
        self.assertIn("budget", found.evidence["detail"])
        self.assertNotIn("hold_item", env.names())

    def test_a_block_that_is_not_proven_sends_the_player_back(self):
        env = LavaEnv(self.LAVA)
        env.script = {"place_block": [Outcome("failed", "place_absent : rien", "action_failed")]}
        found = goal(env).run()
        self.assertEqual((found.status, found.reason), ("blocked", "hazard"), found.evidence)
        self.assertIn("place_absent", found.evidence["detail"])
        self.assertEqual(env.names().count("place_block"), 1)
        self.assertLess(env.position[0], 104.0)  # revenu hors de la marge

    def test_an_uncertain_placement_ends_the_goal_without_another_input(self):
        env = LavaEnv(self.LAVA)
        env.script = {"place_block": [Outcome("uncertain", "place_unproven", "effect_unverified")]}
        found = goal(env).run()
        self.assertEqual((found.status, env.names()[-1]), ("uncertain", "place_block"), found.evidence)

    def test_an_emergency_stop_on_the_passage_sends_nothing_more(self):
        for code in ("stopped", "focus_lost"):
            with self.subTest(code):
                env = LavaEnv(self.LAVA)
                env.script = {"place_block": [Outcome("refused", code, code)]}
                found = goal(env).run()
                self.assertEqual((found.reason, env.names()[-1]), (code, "place_block"), found.evidence)


class PassageRuleTests(unittest.TestCase):
    """``lava_bridge`` : colonnes prouvées seulement."""

    def setUp(self):
        self.env = LavaEnv(river(105, 106))
        self.maps = self.env.terrain, self.env.fluids

    def test_a_column_needs_its_body_and_its_sides_proven(self):
        self.assertEqual(column_kind(*self.maps, (105, 100), 65), GAP)
        for change in (lambda: self.env.fluids.cells.pop((105, 65, 100)),
                       lambda: (self.env.fluids.cells.pop((105, 66, 101)), self.env.fluids.cells.pop((105, 65, 101))),
                       lambda: self.env.fluids.observe((105, 65, 101), LAVA_ID, 2.0),
                       lambda: self.env.fluids.observe((105, 67, 100), LAVA_ID, 2.0)):
            with self.subTest(change):
                self.setUp()
                change()
                self.assertIsNone(column_kind(*self.maps, (105, 100), 65))

    def test_a_head_seen_empty_above_dry_feet_is_dry(self):
        """Un fluide tomberait dans la case vide : au-delà de 5 blocs, F3 ne prouve jamais mieux la case de la tête."""
        terrain, fluids = self.maps
        del fluids.cells[(105, 66, 100)]
        self.assertEqual(column_kind(terrain, fluids, (105, 100), 65), GAP)
        for change in (lambda terrain, _fluids: terrain.cells.pop((105, 66, 100)),
                       lambda _terrain, fluids: fluids.cells.pop((105, 65, 100)),
                       lambda _terrain, fluids: fluids.observe((105, 66, 100), LAVA_ID, 2.0)):
            with self.subTest(change):
                self.setUp()
                terrain, fluids = self.maps
                del fluids.cells[(105, 66, 100)]
                change(terrain, fluids)
                self.assertIsNone(column_kind(terrain, fluids, (105, 100), 65))

    def test_ground_only_deduced_from_a_walk_does_not_carry(self):
        self.env.terrain.cells.pop((104, 64, 100))
        self.env.terrain.walked((104.5, 65.0, 100.5), 2.0)
        self.assertIsNone(column_kind(*self.maps, (104, 100), 65))

    def test_the_walk_stops_at_the_first_gap(self):
        here = (103.5, 65.0, 100.5)
        self.assertIsNone(edge_refusal(*self.maps, here, (105.5, 100.5)))
        self.assertEqual(edge_refusal(*self.maps, here, (106.5, 100.5)), "lava_on_path")
        self.assertEqual(edge_refusal(*self.maps, here, (104.5, 101.5)), "not_aligned")
        self.assertEqual(edge_refusal(*self.maps, (103.5, 65.5, 100.5), (105.5, 100.5)), "unknown_ground")
        over = (105.25, 65.0, 100.5)
        self.assertIsNone(edge_refusal(*self.maps, over, (103.5, 100.5)))  # retour depuis le bord
        self.assertEqual(edge_refusal(*self.maps, over, (106.5, 100.5)), "lava_on_path")

    def test_blocks_that_burn_fall_or_do_not_carry_are_refused(self):
        for item, code in ((COBBLE, None), ("minecraft:oak_planks", "flammable"), ("minecraft:sand", "unsafe_block"),
                           ("minecraft:ice", "unsafe_block"), ("minecraft:magma_block", "unsafe_block"),
                           ("minecraft:oak_door", "not_a_block")):
            with self.subTest(item):
                self.assertEqual(item_refusal(item), code)

    def test_a_passage_is_bounded(self):
        env = LavaEnv(river(105, 111))
        bridge = Bridge(COBBLE, 64, lambda cell: None)
        view = walker_view(env.terrain, env.fluids)
        found = bridge.passages(env.terrain, env.fluids, (103, 65, 100), lambda cell: view.classify(cell) == "walkable")
        self.assertEqual(list(found), [])


class EscapeTests(unittest.TestCase):
    """LAV-03 : la réaction interrompt le trajet, qui est ensuite réévalué."""

    def test_a_refused_step_is_followed_by_the_reaction_then_the_same_goal(self):
        def flee(env):
            env.position = (99.5, 65.0, 104.5)
            return fire("burning", "no_known_water", "failed", on_safe_ground=True, in_water=False)
        env = LavaEnv(())
        env.burns, env.script = [flee], {"walk_segment": [FIRE_FIRST]}
        found = goal(env).run()
        self.assertEqual((found.status, env.position), ("succeeded", (112.5, 65.0, 100.5)), found.evidence)
        self.assertEqual(env.names()[:3], ["walk_segment", "escape_fire", "walk_segment"])
        self.assertEqual(found.evidence["fire_escapes"], 1)

    def test_an_uncertain_step_burnt_on_the_way_is_reconciled_then_made_again(self):
        env = LavaEnv(())
        env.burns = [lambda env: fire("burning", "no_known_water", "failed", on_safe_ground=True, in_water=False)]
        env.script = {"walk_segment": [Outcome("uncertain", "damage_taken", "effect_unverified",
                                               {"damage": {"health_before": 20, "health_after": 16}})]}
        found = goal(env).run()
        self.assertEqual(found.status, "succeeded", found.evidence)
        self.assertEqual(env.names()[:3], ["walk_segment", "escape_fire", "reconcile"])

    def test_put_out_in_the_water_the_player_is_led_ashore(self):
        def flee(env):
            env.position, env.afloat = (104.5, 64.2, 100.5), True
            return fire(in_water=True)
        env = LavaEnv((), water=river(104, 108))
        env.burns, env.script = [flee], {"walk_segment": [FIRE_FIRST]}
        found = goal(env).run()
        self.assertEqual((found.status, found.evidence["in_water"]), ("succeeded", False), found.evidence)
        self.assertIn("leave_water", env.names())

    def test_the_reactions_are_bounded(self):
        env = LavaEnv(())
        safe = fire("burning", "no_known_water", "failed", on_safe_ground=True, in_water=False)
        env.burns, env.script = [safe] * 9, {"walk_segment": [FIRE_FIRST] * 9}
        found = goal(env).run()
        self.assertEqual((found.status, found.reason), ("blocked", "hazard"), found.evidence)
        self.assertEqual(env.names().count("escape_fire"), MAX_ESCAPES)

    def test_a_player_still_in_the_lava_ends_the_goal(self):
        env = LavaEnv(())
        env.burns = [fire("stopped", "legs_spent", "failed", in_lava=True)]
        env.script = {"walk_segment": [FIRE_FIRST]}
        found = goal(env).run()
        self.assertEqual((found.reason, env.names()[-1]), ("hazard", "escape_fire"), found.evidence)

    def test_an_emergency_stop_during_the_reaction_sends_nothing_more(self):
        for code in ("stopped", "focus_lost"):
            with self.subTest(code):
                env = LavaEnv(())
                env.burns = [fire("interrupted", code, "uncertain")]
                env.script = {"walk_segment": [FIRE_FIRST]}
                found = goal(env).run()
                self.assertEqual((found.reason, env.names()[-1]), (code, "escape_fire"), found.evidence)

    def test_an_emergency_stop_never_starts_the_reaction(self):
        env = LavaEnv(())
        env.burns = [fire()]
        env.script = {"walk_segment": [Outcome("refused", "F8", "stopped")]}
        self.assertEqual(goal(env).run().reason, "stopped")
        self.assertNotIn("escape_fire", env.names())


class BurningFerry(FerryEnv):
    burning = True

    def on_fire(self):
        return self.burning

    def propose(self, name, args):
        if name == "escape_fire":
            assert not self.boat.aboard, "réaction demandée à bord"
            self.log.append((name, args))
            self.burning = False
            return fire("burning", "no_known_water", "failed", on_safe_ground=True, in_water=False)
        if name == "recover_boat" and self.burning:
            self.log.append((name, args))
            return FIRE_FIRST
        return super().propose(name, args)


class SeatedTests(unittest.TestCase):
    """Joueur assis : il rejoint la berge la plus proche, descend, puis la réaction prend la main."""

    def ferry(self, x=92.5):
        env = BurningFerry(LAKE, position=WEST)
        env.seat(x)
        return env

    def test_the_nearest_bank_comes_before_the_goal_then_the_reaction(self):
        env = self.ferry()
        goal(env, EAST, 600).run()
        names = env.names()
        left = names.index("leave_boat")
        self.assertEqual(names[left:left + 3], ["leave_boat", "recover_boat", "escape_fire"])
        self.assertTrue(all(args["to"][0] <= 92 for name, args in env.log[:left] if name == "sail_segment"), env.log)

    def test_the_bank_reached_is_the_nearest_wherever_the_goal_is(self):
        """Le but est toujours à l'est : il n'attire jamais le bateau vers une berge plus lointaine."""
        first, last = min(LAKE)[0], max(LAKE)[0]
        for x in (90.5, 92.5, 96.5, 98.5, 103.5, 110.5):
            with self.subTest(x):
                west, east = x - first, last + 1 - x  # blocs jusqu'à chaque berge
                self.assertGreater(abs(west - east), 3.0)  # aucune égalité : la plus proche est sans ambiguïté
                env = self.ferry(x)
                goal(env, EAST, 600).run()
                before = env.log[:env.names().index("leave_boat")]
                reached = [args["to"][0] for name, args in before if name == "sail_segment"][-1]
                self.assertEqual(reached, first if west < east else last, env.log)

    def test_a_sail_cut_by_the_damage_goes_on(self):
        env = self.ferry()

        def hurt(env):
            return told("stopped", "damage", True)
        env.script = {"sail_segment": [hurt, hurt]}
        goal(env, EAST, 600).run()
        self.assertIn("leave_boat", env.names())
        self.assertIsNot(env.boat is not None and env.boat.aboard, True)


if __name__ == "__main__":
    unittest.main()
