"""Lave, glace et bateau au backend écran et au moteur (B3) **en simulation** : marge rejugée avant les touches, marche
accroupie d'un passage, joueur en feu à bord. Entrées simulées, aucune fenêtre."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import runtime.screen_control as screen_control
from runtime.screen_boat import BOAT_CAPABILITIES
from runtime.screen_control import LookResult
from runtime.screen_fire import GivenUp
from runtime.screen_goals import ScreenGoalEnv
from runtime.screen_sail import SAIL_CAPABILITIES

import screen_fixtures as fx
import test_block_place as places
import test_hold_item as holds
import test_screen_boat as boats
from minecraftia.block_place import PlacePermission, PlaceSettings, angles_to, place_block
from minecraftia.engine import RULES, parameters, plan_observed
from minecraftia.lava import body_cells, burning_contact
from minecraftia.navigation import Action
from minecraftia.screen_input import InputRefused
from minecraftia.screen_walk import SNEAKING, STANDING, SegmentResult
from minecraftia.state import Uncertain
from minecraftia.water_map import EMPTY_FLUID
from test_engine_stations import StationCase
from test_screen_swim import CONFIG

LAVA, ICE, STONE = "minecraft:lava", "minecraft:ice", "minecraft:stone"
SNEAK, USE = (dict(holds.QWERTY.key_codes.value)[f"key.{name}"] for name in ("sneak", "use"))


class FakeWalker:
    calls = []

    def __init__(self, inputs, tracker, *, calibration, terrain):
        pass

    def walk(self, end, mode, ice=None):
        FakeWalker.calls.append((mode, ice))
        return SegmentResult("proven", "arrived", (0.0, 0.0, 0.0), end, (end[0], 0.0, end[1]), mode)


class BackendWalkTests(StationCase):
    """Le backend juge lui-même la marge et la glace, sur ses propres cartes."""

    def setUp(self):
        self.build(tables=())
        self.control.internal = frozenset({"walk_segment"})
        self.control.look_by = lambda to, **_: LookResult("aligned", "", 1, to)
        self.control.calibration = lambda: None
        FakeWalker.calls = []
        self.addCleanup(setattr, screen_control, "ScreenWalker", screen_control.ScreenWalker)
        screen_control.ScreenWalker = FakeWalker
        self.before = self.engine.observe()
        x, y, z = self.before.reading.position
        self.x, self.feet, self.z = int(x // 1), round(y), int(z // 1)
        for dx in range(-4, 5):
            for dz in range(-9, 5):
                cell = self.x + dx, self.feet, self.z + dz
                self.control.terrain.placed((cell[0], self.feet - 1, cell[2]), STONE, 1.0)
                for up in range(4):
                    above = cell[0], self.feet + up, cell[2]
                    self.control.terrain.cleared(above, 1.0)
                    self.control.fluids.observe(above, EMPTY_FLUID, 1.0)

    def lava(self, dz):
        cell = self.x, self.feet - 1, self.z + dz
        self.control.terrain.cleared(cell, 2.0)
        self.control.fluids.observe(cell, LAVA, 2.0)

    def walk(self, dz=-4, kind=None):
        target = self.x + 0.5, self.before.reading.position[1], self.z + dz + 0.5
        self.control.execute(Action("walk_segment", target=target, kind=kind), self.before)

    def refused(self, text, **options):
        with self.assertRaises(InputRefused) as caught:
            self.walk(**options)
        self.assertIn(text, str(caught.exception))
        self.assertEqual(FakeWalker.calls, [])

    def test_a_walk_into_the_margin_is_refused_before_any_key(self):
        self.walk()
        self.assertEqual(FakeWalker.calls, [(STANDING, None)])
        FakeWalker.calls = []
        self.lava(-5)
        self.refused("hazard_on_path")

    def test_known_ice_is_walked_crouched_with_its_stopping_distance(self):
        self.control.terrain.placed((self.x, self.feet - 1, self.z - 3), ICE, 2.0)
        self.walk()
        self.assertEqual(FakeWalker.calls, [(SNEAKING, ICE)])

    def test_a_slide_towards_the_margin_is_refused(self):
        self.control.terrain.placed((self.x, self.feet - 1, self.z - 3), ICE, 2.0)
        self.lava(-6)  # marge à partir de la colonne qui suit l'arrivée
        self.refused("ice_slide_hazard")

    def test_the_edge_of_a_passage_is_reached_crouched_and_only_on_proven_columns(self):
        self.lava(-4)
        self.walk(kind="edge")
        self.assertEqual(FakeWalker.calls, [(SNEAKING, None)])
        FakeWalker.calls = []
        del self.control.fluids.cells[(self.x, self.feet, self.z - 3)]
        self.refused("passage_unproven", kind="edge")

    def test_the_parameter_reaches_the_backend(self):
        state = self.before
        column = [self.x, self.z - 1]
        for args, kind in (({"to": column}, None), ({"to": column, "edge": True}, "edge")):
            with self.subTest(kind):
                self.assertEqual(plan_observed(self.engine.config, state, "walk_segment", args).kind, kind)


class SeatedFireTests(boats.BoatCase):
    """Règle entre ``leave_boat``, ``recover_boat`` et ``escape_fire``."""

    start, settle, propose = (getattr(boats.EngineTests, name) for name in ("start", "settle", "propose"))

    def burn(self):
        self.start(lambda case: case.docked())
        self.control.internal = frozenset((*BOAT_CAPABILITIES, *SAIL_CAPABILITIES, "escape_fire"))
        self.control.fire_memory.note("lava", self.clock(), CONFIG.dimension)

    def test_a_burning_player_aboard_may_leave_at_once_then_flees_before_anything_else(self):
        self.burn()
        result = self.propose("leave_boat", seconds=30)
        self.assertEqual((result["status"], result["boat"]["status"]), ("confirmed", "landed"), result)
        self.assertIn("fire_first", self.propose("recover_boat")["reason"])

    def test_the_reaction_is_refused_aboard_without_any_key(self):
        self.burn()
        result = self.propose("escape_fire")
        self.assertEqual((result["status"], result["detail_code"]), ("refused", "aboard"), result)
        self.assertEqual(self.keys, [])

    def test_the_water_under_the_boat_puts_nothing_out(self):
        self.burn()
        state = self.engine.observe()
        self.assertEqual(self.control.fire_alert(state, "walk_segment"), "lava")
        self.assertIsNone(self.control.fire_alert(state, "sail_segment"))
        self.assertEqual(self.control.fire_memory.cause(self.clock(), CONFIG.dimension), "lava")

    def test_a_new_contact_aboard_never_gives_the_priority_back_to_a_reaction_that_cannot_run(self):
        self.burn()
        control, state = self.control, self.engine.observe()
        position = state.reading.position
        control.terrain.placed(body_cells(position)[-1], "minecraft:fire", 2.0)
        self.assertEqual(burning_contact(control.terrain, control.fluids, position), "fire")
        control.fire_given_up = GivenUp((len(control.terrain), len(control.fluids)), frozenset(), outside=True)
        self.assertIsNone(control.fire_alert(state, "walk_segment"))
        self.assertIsNone(control.fire_alert(state, "leave_boat"))
        control.boat = None  # à la même place mais hors du bateau, ce contact est nouveau
        self.assertEqual(control.fire_alert(state, "walk_segment"), "fire")


class PassageBlockTests(unittest.TestCase):
    """Blocs qu'une session accorde à un passage : permission ``placing`` d'abord."""

    def env(self, placing, *stacks, offered=True, sneak=None):
        def field(value):
            return SimpleNamespace(ok=True, value=value)
        slots = [SimpleNamespace(item=field(item), count=field(count)) for item, count in stacks]
        control = SimpleNamespace(
            placing=placing, internal=frozenset({"walk_segment", "hold_item"}), block_tags=None, last_inventory=None,
            sneak_refusal=lambda: sneak,
            observer=SimpleNamespace(last_read=SimpleNamespace(hotbar=SimpleNamespace(slots=slots))))
        engine = SimpleNamespace(config=None, permits=lambda name, internal=False: offered)
        return ScreenGoalEnv(engine, control)

    def test_without_permission_offer_or_blocks_a_reason_is_given(self):
        allowed = PlacePermission(frozenset({"minecraft:cobblestone", "minecraft:oak_planks"}), None, None, frozenset())
        cobble = "minecraft:cobblestone", 12
        self.assertEqual(self.env(None, cobble).passage_blocks(), "placing_not_permitted")
        self.assertEqual(self.env(allowed, cobble, offered=False).passage_blocks(), "placing_not_offered")
        for stack in ((STONE, 64), ("minecraft:oak_planks", 64)):  # non permis ; inflammable
            with self.subTest(stack):
                self.assertEqual(self.env(allowed, stack).passage_blocks(), "no_blocks")
        item, count, refusal = self.env(allowed, (STONE, 64), cobble).passage_blocks()
        self.assertEqual((item, count, refusal((1, 2, 3))), (*cobble, None))
        for code in ("sneak_toggled", "sneak_mode_unknown"):
            self.assertEqual(self.env(allowed, cobble, sneak=code).passage_blocks(), code)


class EdgePlaceTests(holds.HoldCase):
    """Pose au bord de la lave : vrai ``place_block``, vrai plan d'entrées, vraie garde ; monde de ``test_block_place``.
    Le joueur déborde de 0,25 bloc ; l'appui est le bloc plein derrière lui."""

    TARGET = (0, 63, 1)

    def start(self, crouched=True, before_press=lambda: None):
        self.build(bar=[None] * 9)
        self.control.qualified = frozenset(self.control.qualified) | {"place_block"}
        self.control._place_request = lambda action, before: None  # permission et objet tenu : jugés ailleurs
        self.edge = edge = places.World({(x, 63, z): STONE for x in range(-2, 3) for z in range(-3, 1)},
                                        position=(0.5, 64.0, 1.25))
        edge.place_cell, edge.place_id = self.TARGET, STONE

        def place(request, before, *, press_use, sneak_available, sneaking=False, **_):
            def press(sneak=False):
                before_press()
                press_use(sneak=sneak)  # entrées réelles de la session, sur le bureau simulé
                edge.press_use(sneak=sneak)
            return place_block(request, edge.observe(), observe=edge.observe, track=edge.track, look_to=edge.look_to,
                               press_use=press, held=edge.held, permission=places.permission(),
                               sleep=lambda seconds: None, sneak_available=sneak_available, sneaking=sneaking)
        self.addCleanup(setattr, screen_control, "place_block", place_block)
        screen_control.place_block = place
        self.control._place_block(Action("place_block", target=self.TARGET, item=STONE,
                                         keys=("key.sneak",) if crouched else ()), None)

    def events(self):
        return [tuple(event[:3]) for event in self.log if event[0] in ("key", "button")]

    def tearDown(self):
        self.assertEqual((self.desktop.down, self.control.inputs.holds.owned()), (set(), ()))

    def test_sneak_is_down_when_the_block_is_placed_from_the_edge(self):
        self.start()
        self.assertEqual(self.events(), [("key", SNEAK, True), ("button", USE, True), ("button", USE, False),
                                         ("key", SNEAK, False)])
        self.assertEqual(self.edge.blocks[self.TARGET], STONE)
        self.assertTrue(self.control.place_report()["sneaked"])
        settings = PlaceSettings()
        middle = 64.0 + (settings.eye_height + settings.sneak_eye_height) / 2  # l'œil abaissé compte dans la visée
        self.assertAlmostEqual(self.edge.look_calls[-1][1], angles_to((0.5, middle, 1.25), (0.5, 63.5, 1.0))[1])

    def test_another_placement_on_a_plain_block_stays_standing(self):
        self.start(crouched=False)
        self.assertEqual(self.events(), [("button", USE, True), ("button", USE, False)])

    def test_a_stop_or_a_lost_focus_during_the_pulse_releases_everything(self):
        for moment in (("key", SNEAK, True), ("button", USE, True)):  # Maj tenue, puis « utiliser » aussi
            for attribute in ("stop_at", "lost_focus_at"):
                def arm(name=attribute, moment=moment):
                    react = self.desktop.on_input

                    def cut(event):
                        react(event)
                        if event == moment:
                            setattr(self.desktop, name, self.clock())
                    self.desktop.on_input = cut
                with self.subTest(moment=moment, attribute=attribute):
                    with self.assertRaises(InputRefused):
                        self.start(before_press=arm)
                    events = self.events()
                    cut_at = events.index(moment) + 1
                    self.assertEqual([event for event in events[cut_at:] if event[2]], [])  # plus aucun appui
                    self.assertEqual({event[1] for event in events[cut_at:]}, {event[1] for event in events[:cut_at]})
                    self.assertIsNone(self.control.last_place)
                    self.tearDown()

    def test_a_sneak_key_that_toggles_or_is_unread_is_refused(self):
        text = (ROOT / "tests" / "data" / "options_default_qwerty.txt").read_text(encoding="utf-8")
        action = Action("place_block", target=self.TARGET, item=STONE, keys=("key.sneak",))
        for extra, code in (("toggleCrouch:true\n", "sneak_toggled"), ("", "sneak_mode_unknown"),
                            ("toggleCrouch:false\n", None)):
            with self.subTest(code):
                self.build(bar=[None] * 9, profile=fx.options_profile(None, text=text + extra))
                self.control.qualified = frozenset(self.control.qualified) | {"place_block"}
                self.assertEqual(self.control.sneak_refusal(), code)
                for keys, expected in ((action.keys, code or "placing_not_permitted"), ((), "placing_not_permitted")):
                    with self.assertRaises(InputRefused) as caught:
                        self.control._place_request(Action("place_block", target=self.TARGET, item=STONE, keys=keys),
                                                    None)
                    self.assertEqual(caught.exception.code, expected)
                self.assertEqual(self.events(), [])

    def test_only_an_internal_step_may_ask_for_it(self):
        self.build(bar=[None] * 9)
        args = {"target": [102, 65, 101], "item": STONE}
        crouched = {**args, "sneak": True}
        state = self.engine.observe()
        for given, keys in ((args, ()), (crouched, ("key.sneak",))):
            planned = plan_observed(self.engine.config, state, "place_block", parameters("place_block", given, True))
            self.assertEqual(planned.keys, keys)
        with self.assertRaises(Uncertain):
            parameters("place_block", crouched)
        self.assertNotIn("sneak", RULES["place_block"][1])


if __name__ == "__main__":
    unittest.main()
