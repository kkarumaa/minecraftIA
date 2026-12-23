"""Trajets confiés par la manageuse (``delegate``) **en simulation** (B3) : vrais serveurs, vraie session, vrai moteur et
vrai ``ScreenGoalEnv`` ; monde et durées de ``travel_sim``. Les comptes rendus ``boat`` et ``fire`` du moteur doivent
traverser la requête durable de chaque pas jusqu'au but (``SubMissionMixin.goal_performer``)."""

import dataclasses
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
from minecraftia.engine import BOAT_ACTIONS
from minecraftia.goals import Outcome
from minecraftia.screen_input import InputRefused
from minecraftia.state import Uncertain
from test_sub_missions import Fixture, delegate, statuses
from test_travel_boat import EAST, LAKE, OAK, WEST, FerryEnv
from travel_sim import ZONE, RiverEnv, river

POND = river(104, 106, range(104, 107))
AT = (112, 65, 100)


class WorldSimulation(FindSimulation):
    """Backend du moteur au-dessus d'un monde de ``travel_sim`` (``world``) : il en joue les capacités et en rend les
    comptes rendus additifs, comme ``ScreenControl``. ``burning`` : contact prouvé avec la lave."""

    MOVES = ("walk_segment", "hold_item", "enter_water", "swim_segment", "leave_water", "stay_afloat",
             *sorted(BOAT_ACTIONS), "escape_fire")
    internal_capabilities = FindSimulation.internal_capabilities + MOVES
    internal = frozenset(internal_capabilities)

    def __init__(self, config, clock, world):
        super().__init__(config, clock)
        self.world, self.reports, self.burning = world, {}, False
        self.terrain, self.fluids = world.terrain, world.fluids

    boat = property(lambda self: getattr(self.world, "boat", None))
    entry_banks = property(lambda self: self.world.entry_banks)

    @property
    def observer(self):
        def field(value):
            return SimpleNamespace(ok=True, value=value)
        item = getattr(self.world, "carried", None)
        slot = SimpleNamespace(item=field(item), count=field(0 if item is None else 1))
        return SimpleNamespace(last_read=SimpleNamespace(hotbar=SimpleNamespace(slots=[slot])))

    def fire_alert(self, state, name=None):
        return "lava" if self.burning else None

    def boat_report(self):
        return self.reports.get("boat")

    def swim_report(self):
        return self.reports.get("swim")

    def fire_report(self):
        return self.reports.get("fire")

    def observe(self):
        self.reading = dataclasses.replace(self.reading, position=tuple(self.world.position),
                                           stationary=not self.world.afloat)
        return super().observe()

    def execute(self, action, before):
        if action.label not in self.MOVES:
            super().execute(action, before)
            return
        self.guard()
        args = {}
        if action.label == "hold_item":
            args["item"] = action.item
        elif action.label == "place_boat":
            args["at"] = list(action.target)
        elif action.target is not None:
            args["to"] = [math.floor(action.target[0]), math.floor(action.target[2])]
        if action.quantity is not None:
            args["seconds"] = action.quantity
        began = self.world.clock
        outcome = self.world.propose(action.label, args)
        self.clock.advance(self.world.clock - began)
        self.reports = outcome.data
        self.burning = getattr(self.world, "burning", False)
        if outcome.status == "refused":
            raise InputRefused("refused", outcome.reason)
        if outcome.status == "uncertain":
            raise Uncertain(outcome.reason)

    def effect_proven(self, action, before, after):
        if action.label not in self.MOVES:
            super().effect_proven(action, before, after)


class BurntEnv(RiverEnv):
    """Plaine et mare. ``escape`` : compte rendu de la réaction ; éteint, le joueur flotte dans la mare. ``cut`` : la
    première marche est interrompue par la lave, son effet reste incertain."""

    def __init__(self, *, cut=False, **escape):
        super().__init__(POND)
        self.cut, self.burning, self.escape = cut, not cut, escape

    def propose(self, name, args):
        if name == "walk_segment" and self.cut:
            self.log.append((name, args))
            self.cut, self.burning = False, True
            self.position = (102.5, 65.0, 100.5)
            return Outcome("uncertain", "marche interrompue")
        if name != "escape_fire":
            return super().propose(name, args)
        self.log.append((name, args))
        self.clock += 5.0
        report = {"status": "extinguished", "reason": "in_known_water", "cause": "lava", "in_lava": False,
                  "in_water": True, **self.escape}
        if report["status"] == "extinguished":
            self.burning, self.afloat, self.position = False, True, (104.5, 64.2, 104.5)
        return Outcome("confirmed", data={"fire": report})


class DelegatedTravelTests(Fixture, unittest.TestCase):
    KIND = "json"

    def travel(self, world, at, seconds=400):
        config = dataclasses.replace(find_config(), zone=ZONE)
        sim = WorldSimulation(config, self.clock, world)
        sim.burning = getattr(world, "burning", False)
        rig = self.rig(sim=sim, config=config)
        rig.engine.started = True  # l'origine de départ est vérifiée ailleurs
        goal = {"kind": "move_to", "at": list(at), "seconds": seconds}
        replies = self.serve(rig, [delegate(goal=goal), *statuses(120)])
        self.assertEqual(replies[0].value["status"], "in_progress", replies[0].error)
        report = replies[-1].value["result"]["report"]
        self.assertIsNone(rig.engine.pending)
        self.assertIsNone(rig.memory.pending(*rig.session.scope))  # aucune requête durable laissée incertaine
        return report, report["evidence"]

    @staticmethod
    def told(evidence, name, field):
        """Comptes rendus ``field`` que le but a retenus pour ses pas ``name``."""
        return [step.get(field) for step in evidence["steps"] if step["name"] == name]

    def test_a_whole_ferry_crossing_knows_where_the_player_is_after_each_step(self):
        world = FerryEnv(LAKE, position=WEST)
        report, evidence = self.travel(world, EAST)
        self.assertEqual((report["status"], report["reason"]), ("succeeded", "arrived"), report)
        names = [name for name in world.names() if name not in ("walk_segment", "sail_segment")]
        self.assertEqual(names, ["hold_item", "place_boat", "board_boat", "leave_boat", "recover_boat"])
        self.assertEqual((evidence["modes"], evidence["in_boat"], evidence["in_water"], evidence["boat_left"]),
                         (["walk", "boat"], False, False, None))
        for name, status, aboard in (("place_boat", "placed", False), ("board_boat", "boarded", True),
                                     ("sail_segment", "arrived", True), ("leave_boat", "landed", False),
                                     ("recover_boat", "recovered", False)):
            with self.subTest(name):
                found = self.told(evidence, name, "boat")
                self.assertTrue(found)
                self.assertEqual({(entry["status"], entry["in_boat"]) for entry in found}, {(status, aboard)})
        self.assertEqual(world.carried, OAK)

    def test_a_player_on_fire_is_put_out_then_the_trip_goes_on(self):
        world = BurntEnv()
        report, evidence = self.travel(world, AT)
        self.assertEqual((report["status"], evidence["in_water"]), ("succeeded", False), report)
        self.assertEqual(world.names()[:2], ["escape_fire", "leave_water"])  # marche refusée : jamais exécutée
        found, = self.told(evidence, "escape_fire", "fire")
        self.assertEqual((found["status"], found["in_water"]), ("extinguished", True))

    def test_a_walk_cut_by_the_lava_is_closed_after_the_escape(self):
        world = BurntEnv(cut=True)
        report, evidence = self.travel(world, AT)
        self.assertEqual(report["status"], "succeeded", report)
        self.assertEqual(world.names()[:3], ["walk_segment", "escape_fire", "leave_water"])
        self.assertEqual(self.told(evidence, "escape_fire", "fire")[0]["status"], "extinguished")

    def test_a_player_still_in_the_lava_ends_the_goal_at_the_first_reaction(self):
        world = BurntEnv(status="stopped", reason="legs_spent", in_lava=True, in_water=None)
        report, _evidence = self.travel(world, AT)
        self.assertEqual((report["status"], report["reason"]), ("blocked", "hazard"), report)
        self.assertEqual(world.names(), ["escape_fire"])  # sans le compte rendu, le but recommencerait


if __name__ == "__main__":
    unittest.main()
