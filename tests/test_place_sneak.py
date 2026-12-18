"""Poser contre un bloc interactif (QP2 de docs/monde-poser.md), pose sans effet prouvé (QP3) et tags dans
``placing.blocks`` (QP4), **en simulation** : plan d'entrées accroupi, garde des entrées sur un bureau simulé (échec,
perte de focus, arrêt d'urgence : tout est relâché, Sneak comprise), choix de l'appui par ``place_block``, réponse du
moteur à un échec prouvé. Aucune entrée réelle."""

import sys
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import screen_fixtures as fx
import test_block_place as tbp
import test_block_place_engine as tbe
import test_hold_item as thi
from minecraftia import block_place as bp
from minecraftia.engine import Engine
from minecraftia.navigation import Action
from minecraftia.screen_actions import make_planner, plan_place_block
from minecraftia.screen_input import (
    DEFAULT_LIMITS,
    LEFT_BUTTON,
    InputLimits,
    InputRefused,
    PlanScope,
    key_down,
    key_up,
    plan_use_sneaking,
    resolve_binding,
)
from minecraftia.state import Config, Uncertain

QWERTY = fx.options_profile("options_default_qwerty.txt")
AZERTY = fx.options_profile("options_azerty_remapped.txt")
TRUNCATED = fx.options_profile("options_truncated.txt")
CODES = dict(QWERTY.key_codes.value)
SNEAK, USE = CODES["key.sneak"], CODES["key.use"]
CHEST, TABLE, DOOR = "minecraft:chest", "minecraft:crafting_table", "minecraft:oak_door"


class SneakPlanTests(unittest.TestCase):
    def test_sneak_is_pressed_first_held_through_the_use_pulse_and_released_last(self):
        plan = plan_use_sneaking(QWERTY, label="place_block")
        kinds = [(step.kind.value, step.code) for step in plan.steps if step.code is not None]
        self.assertEqual(kinds, [("key_down", SNEAK), ("button_down", USE), ("button_up", USE), ("key_up", SNEAK)])
        self.assertEqual(plan.modifiers, frozenset({SNEAK}))
        self.assertEqual((plan.scope, plan.label), (PlanScope.WORLD, "place_block"))
        self.assertEqual(plan.analysis.errors, ())
        self.assertEqual(plan.analysis.still_held, frozenset())
        held = dict(plan.analysis.max_hold)
        self.assertLessEqual(held[SNEAK], DEFAULT_LIMITS.max_modifier_hold)
        self.assertGreater(held[SNEAK], held[USE])  # Sneak enveloppe l'impulsion
        self.assertNotEqual(USE, LEFT_BUTTON)

    def test_the_effective_shortcuts_come_from_the_profile_never_a_default(self):
        azerty = dict(AZERTY.key_codes.value)
        plan = plan_use_sneaking(AZERTY)
        self.assertEqual(plan.steps[0], key_down(azerty["key.sneak"]))
        self.assertEqual(plan.steps[-1], key_up(azerty["key.sneak"]))
        for profile, name in ((TRUNCATED, "unknown_binding"), (None, "unknown_binding")):
            with self.subTest(profile=name), self.assertRaises(InputRefused) as caught:
                plan_use_sneaking(profile)
            self.assertEqual(caught.exception.code, "unknown_binding")

    def test_a_use_key_on_the_left_button_or_shared_with_sneak_is_refused(self):
        def rebound(**bindings):
            codes = tuple({**CODES, **bindings}.items())
            return replace(QWERTY, key_codes=replace(QWERTY.key_codes, value=codes))

        for bindings, code in (({"key.use": LEFT_BUTTON}, "world_click_forbidden"),
                               ({"key.sneak": LEFT_BUTTON}, "world_click_forbidden"),
                               ({"key.use": SNEAK}, "invalid_plan")):
            with self.subTest(bindings=bindings), self.assertRaises(InputRefused) as caught:
                plan_use_sneaking(rebound(**bindings))
            self.assertEqual(caught.exception.code, code)

    def test_the_plan_stays_inside_the_limits_of_the_session(self):
        tight = InputLimits(max_modifier_hold=0.1, modifier_settle=0.06)
        with self.assertRaises(InputRefused) as caught:
            plan_use_sneaking(QWERTY, limits=tight)
        self.assertEqual(caught.exception.code, "hold_too_long")
        short = InputLimits(max_modifier_hold=0.2, modifier_settle=0.02)
        self.assertLessEqual(dict(plan_use_sneaking(QWERTY, limits=short).analysis.max_hold)[SNEAK], 0.2)

    def test_the_planner_adds_sneak_only_when_the_action_asks_for_it(self):
        planner = make_planner(QWERTY)
        plain = planner(Action("place_block", target=(0, 64, 3), item="minecraft:stone"))
        sneaking = planner(Action("place_block", target=(0, 64, 3), item="minecraft:stone", keys=("key.sneak",)))
        self.assertEqual(plain.holds, frozenset({USE}))
        self.assertEqual(sneaking.holds, frozenset({USE, SNEAK}))
        self.assertEqual(plan_place_block(QWERTY, sneak=True).holds, sneaking.holds)
        self.assertEqual(plan_place_block(QWERTY).holds, plain.holds)


class SneakGuardTests(thi.HoldCase):
    """La garde des entrées exécute le plan sur le bureau simulé : tout est relâché après échec, focus perdu, arrêt."""

    def setUp(self):
        self.build(bar=[None] * 9)
        self.action = Action("place_block", target=(0, 64, 3), item="minecraft:stone", keys=("key.sneak",))
        self.control.qualified = frozenset(self.control.qualified) | {"place_block"}
        self.plan = self.control._plan(self.action, None)

    def run_plan(self):
        return self.control.inputs.run(self.plan)

    def assertAllReleased(self):
        self.assertEqual(self.desktop.down, set())
        self.assertEqual(self.control.inputs.holds.owned(), ())

    def test_the_sequence_reaches_the_desktop_in_order_and_ends_released(self):
        self.run_plan()
        events = [(event[0], event[1], event[2]) for event in self.log if event[0] in ("key", "button")]
        self.assertEqual([(kind, code, pressed) for kind, code, pressed in events],
                         [("key", SNEAK, True), ("button", USE, True), ("button", USE, False), ("key", SNEAK, False)])
        self.assertAllReleased()

    def test_a_failure_at_every_step_releases_everything_including_sneak(self):
        for rank in range(4):
            for mode in ("before", "after"):
                with self.subTest(step=rank, mode=mode):
                    self.build(bar=[None] * 9)
                    self.control.qualified = frozenset(self.control.qualified) | {"place_block"}
                    plan = self.control._plan(self.action, None)
                    self.desktop.fail_on, self.desktop.fail_mode = rank, mode
                    with self.assertRaises(Exception):  # noqa: B017 (toute erreur d'entrée remonte, dont InputAborted)
                        self.control.inputs.run(plan)
                    self.assertAllReleased()

    def test_a_failed_release_of_the_use_button_still_releases_sneak(self):
        self.desktop.fail_on, self.desktop.fail_mode = 2, "before"  # le relâchement de « utiliser » échoue
        with self.assertRaises(Exception):  # noqa: B017
            self.run_plan()
        self.assertEqual(self.desktop.down & {SNEAK}, set())
        self.assertAllReleased()

    def test_a_lost_focus_while_sneaking_releases_it(self):
        self.desktop.lost_focus_at = self.clock() + 0.12  # après l'appui de Sneak, avant la fin
        with self.assertRaises(Exception):  # noqa: B017
            self.run_plan()
        self.assertAllReleased()

    def test_the_emergency_stop_while_sneaking_releases_it(self):
        self.desktop.stop_at = self.clock() + 0.12
        with self.assertRaises(Exception):  # noqa: B017
            self.run_plan()
        self.assertAllReleased()


def only_below(support):
    """Carte où le seul appui possible de la cible (0, 64, 3) est le bloc ``support`` sous elle."""
    empty = {cell: tbp.FakeCell("empty") for cell in ((-1, 64, 3), (1, 64, 3), (0, 64, 2), (0, 64, 4), (0, 65, 3))}
    return tbp.FakeTerrain({**empty, (0, 63, 3): tbp.FakeCell("solid", support)})


class InteractiveSupportTests(unittest.TestCase):
    def world(self, support=CHEST, **kwargs):
        world = tbp.floor_world(**kwargs)
        world.blocks[(0, 63, 3)] = support
        return world

    def test_the_interactive_list(self):
        for ident in (CHEST, "minecraft:trapped_chest", "minecraft:ender_chest", "minecraft:barrel", TABLE,
                      "minecraft:furnace", "minecraft:blast_furnace", "minecraft:smoker", "minecraft:shulker_box",
                      "minecraft:red_shulker_box", "minecraft:jukebox"):
            self.assertTrue(bp.interactive_support(ident), ident)
            self.assertEqual(bp.support_use(ident), "sneak", ident)
            self.assertFalse(bp.support_admissible(ident), ident)  # jamais un appui « plein » sans s'accroupir
        for ident in (tbp.STONE, "minecraft:dirt"):
            self.assertEqual(bp.support_use(ident), "plain")
        # forme partielle ou mince : la face calculée contre le cube unité ne vaudrait rien, refus maintenu
        for ident in (DOOR, "minecraft:oak_trapdoor", "minecraft:oak_fence_gate", "minecraft:stone_button",
                      "minecraft:lever", "minecraft:oak_sign", "minecraft:white_bed", "minecraft:anvil",
                      "minecraft:enchanting_table", "minecraft:grindstone", "minecraft:oak_slab", "minecraft:water",
                      "mod:custom_block", None, "stone"):
            self.assertIsNone(bp.support_use(ident), ident)
        self.assertEqual(bp.support_use("mod:custom_block", tbp.permission(supports=["mod:custom_block"])), "plain")

    def test_a_chest_support_is_used_sneaking(self):
        world = self.world(CHEST)
        result = tbp.run(world, (0, 64, 3))
        self.assertTrue(result.placed)
        self.assertTrue(result.sneaked)
        self.assertTrue(result.to_dict()["sneaked"])
        self.assertEqual(world.sneaks, [True])
        self.assertEqual(world.uses, 1)

    def test_a_plain_support_is_never_used_sneaking(self):
        world = tbp.floor_world()
        result = tbp.run(world, (0, 64, 3))
        self.assertFalse(result.sneaked)
        self.assertEqual(world.sneaks, [False])

    def test_without_a_sneak_key_the_interactive_support_is_refused_before_any_use(self):
        world = self.world(TABLE)
        with self.assertRaises(bp.PlaceRefused) as caught:
            tbp.run(world, (0, 64, 3), terrain=only_below(TABLE), sneak_available=False)
        self.assertEqual(caught.exception.code, "sneak_unavailable")
        self.assertEqual(world.uses, 0)

    def test_a_door_support_without_its_state_is_refused_with_or_without_sneak(self):
        # QP2b : une porte n'est plus refusée par principe, mais sa forme exige ses propriétés lues dans F3 ; la lecture
        # simulée ici n'en donne aucune (cas accepté : tests/test_place_partial_support.py)
        world = self.world(DOOR)
        with self.assertRaises(bp.PlaceRefused) as caught:
            tbp.run(world, (0, 64, 3), terrain=only_below(DOOR))
        self.assertEqual(caught.exception.code, "support_shape_unknown")
        self.assertEqual(world.uses, 0)

    def test_a_gaze_that_cannot_serve_standing_and_sneaking_is_refused_not_guessed(self):
        # à plat (tangage ~13 degrés), accroupi, le point d'entrée se déplace de plus d'un bloc sur la face du dessus
        world = tbp.floor_world()
        world.blocks[(0, 63, 4)] = CHEST
        empty = {cell: tbp.FakeCell("empty") for cell in ((-1, 64, 4), (1, 64, 4), (0, 64, 3), (0, 64, 5), (0, 65, 4))}
        terrain = tbp.FakeTerrain({**empty, (0, 63, 4): tbp.FakeCell("solid", CHEST)})
        with self.assertRaises(bp.PlaceRefused) as caught:
            tbp.run(world, (0, 64, 4), terrain=terrain)
        self.assertIn(caught.exception.code, ("face_ambiguous", "support_obstructed"))
        self.assertEqual(world.uses, 0)

    def test_a_known_interactive_support_is_aimed_between_the_two_eye_heights_from_the_start(self):
        world = self.world(CHEST)
        tbp.run(world, (0, 64, 3), terrain=only_below(CHEST))
        mid = (bp.PlaceSettings().eye_height + bp.PlaceSettings().sneak_eye_height) / 2
        expected = bp.angles_to((0.5, 64.0 + mid, 0.5), bp.face_aim_point((0, 63, 3), "up"))
        self.assertAlmostEqual(world.look_calls[0][1], expected[1], places=6)

    def test_the_use_of_a_sneak_pulse_that_fails_propagates_and_places_nothing(self):
        world = self.world(CHEST)
        world.use_error = tbp.InputAborted("focus_lost", "focus perdu")
        with self.assertRaises(tbp.InputAborted):
            tbp.run(world, (0, 64, 3))
        self.assertEqual(world.uses, 0)

    def test_a_stale_hold_is_still_refused_before_the_sneak_pulse(self):
        world = self.world(CHEST)
        calls = []
        base = world.held

        def changing(observation):
            calls.append(1)
            if len(calls) > 1:
                world.count = 5
            return base(observation)
        world.held = changing
        with self.assertRaises(bp.PlaceRefused) as caught:
            tbp.run(world, (0, 64, 3))
        self.assertEqual(caught.exception.code, "held_mismatch")
        self.assertEqual(world.sneaks, [])


class TagsInPlacingTests(unittest.TestCase):
    PLANKS = {"minecraft:oak_planks", "minecraft:spruce_planks"}

    def tags(self, block, tag):
        return block in self.PLANKS if tag == "minecraft:planks" else None

    def test_a_tag_in_blocks_is_validated_and_resolved_by_the_jar_tags(self):
        permission = tbp.permission(blocks=["#minecraft:planks", tbp.STONE])
        self.assertTrue(permission.permits_item("minecraft:oak_planks", self.tags))
        self.assertFalse(permission.permits_item("minecraft:dirt", self.tags))
        self.assertTrue(permission.permits_item(tbp.STONE))  # identifiant exact : sans tags
        self.assertFalse(permission.permits_item("minecraft:oak_planks"))  # sans source de tags : jamais deviné
        self.assertFalse(permission.permits_item("minecraft:oak_planks", lambda block, tag: None))  # inconnu

    def test_supports_do_not_take_tags_and_a_bad_tag_is_refused(self):
        for bad in ({"blocks": ["#planks"]}, {"blocks": [tbp.STONE], "supports": ["#minecraft:planks"]},
                    {"blocks": ["##minecraft:planks"]}, {"blocks": ["# minecraft:planks"]}):
            with self.subTest(bad=bad), self.assertRaises(Uncertain):
                tbp.permission(**bad)

    def test_a_placement_by_tag_goes_through_check_place_and_place_block(self):
        world = tbp.floor_world(item="minecraft:oak_planks")
        permission = tbp.permission(blocks=["#minecraft:planks"])
        with self.assertRaises(bp.PlaceRefused) as caught:  # sans source de tags : refus
            tbp.run(world, (0, 64, 3), item="minecraft:oak_planks", perm=permission)
        self.assertEqual(caught.exception.code, "item_not_permitted")
        result = tbp.run(world, (0, 64, 3), item="minecraft:oak_planks", perm=permission, block_tags=self.tags)
        self.assertTrue(result.placed)

    def test_the_engine_catalogue_lists_the_tag_entries(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            config = tbe.write_config(folder, placing={"blocks": ["#minecraft:planks"], "radius": 6})
            loaded = Config.load(config)
            permission = bp.load_placing(config, loaded.zone, tuple(loaded.chests))
            self.assertEqual(permission.blocks, frozenset({"#minecraft:planks"}))
            self.assertEqual(json.loads(config.read_text(encoding="utf-8"))["placing"]["blocks"],
                             ["#minecraft:planks"])


class AbsentPlacementEngineTests(unittest.TestCase):
    """QP3 : une pose prouvée sans effet est un échec rendu à l'agent local ; un effet incertain reste en attente."""

    def setUp(self):
        import tempfile
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = tbe.write_config(folder.name, placing=tbe.PLACING)
        self.config = Config.load(path)
        self.permission = bp.load_placing(path, self.config.zone, tuple(self.config.chests))

    def engine(self, **options):
        backend = tbe.FakeBackend(self.permission, **options)
        backend.place_report = lambda: backend.report
        backend.report = None
        return Engine(self.config, backend), backend

    def propose(self, engine):
        return engine.propose("place_block", {"target": tbe.TARGET, "item": "minecraft:cobblestone"}, engine.observe())

    def test_a_proven_absence_is_returned_as_a_failure_with_nothing_pending(self):
        engine, backend = self.engine(outcome="proven_absent")
        backend.report = {"status": "not_placed", "code": "place_absent"}
        result = self.propose(engine)
        self.assertEqual((result["status"], result["code"]), ("failed", "action_failed"))
        self.assertEqual(result["place"], {"status": "not_placed", "code": "place_absent"})
        self.assertIn("réessayer", result["reason"])
        self.assertIsNone(engine.pending)
        # l'agent local peut réessayer : une nouvelle proposition repart d'une nouvelle lecture et réussit
        backend.outcome = "place"
        backend.report = {"status": "placed"}
        again = self.propose(engine)
        self.assertEqual(again["status"], "confirmed")
        self.assertEqual(again["place"], {"status": "placed"})
        self.assertEqual(len(backend.executed), 2)

    def test_an_uncertain_effect_still_waits_and_is_never_resent(self):
        engine, backend = self.engine(outcome="absent")  # PlaceUncertain simple : effet non prouvé
        result = self.propose(engine)
        self.assertEqual((result["status"], result["code"]), ("uncertain", "effect_unverified"))
        self.assertNotIn("place", result)
        self.assertIsNotNone(engine.pending)
        self.assertNotEqual(self.propose(engine)["status"], "confirmed")
        self.assertEqual(len(backend.executed), 1)

    def test_a_stale_observation_is_refused_before_any_placement(self):
        engine, backend = self.engine()
        observation = engine.observe()
        stale = replace(observation, captured_at=observation.captured_at - 60.0)
        result = engine.propose("place_block", {"target": tbe.TARGET, "item": "minecraft:cobblestone"}, stale)
        self.assertEqual(result["status"], "refused")
        self.assertEqual(backend.executed, [])


class PlaceControlReportTests(thi.HoldCase):
    """``ScreenControl`` : compte rendu ``place`` d'une pose prouvée sans effet, et touche Sneak non liée."""

    def test_the_report_of_a_proven_absence_names_the_support_and_the_face(self):
        self.build(bar=[None] * 9)
        absent = bp.PlaceAbsent("place_absent", "rien", (0, 63, 3), "up")
        original = bp.place_block

        def fail(*_args, **_kwargs):
            raise absent
        import runtime.screen_control as sc
        sc.place_block = fail
        self.addCleanup(setattr, sc, "place_block", original)
        self.control._place_request = lambda action, before: None
        action = Action("place_block", target=(0, 64, 3), item="minecraft:stone")
        with self.assertRaises(bp.PlaceAbsent):
            self.control._place_block(action, None)
        self.assertEqual(self.control.place_report(),
                         {"status": "not_placed", "code": "place_absent", "support": [0, 63, 3], "face": "up",
                          "target": [0, 64, 3], "item": "minecraft:stone"})
        self.assertIsNone(self.control.last_place)  # rien n'est tenu pour posé

    def test_the_sneak_key_must_be_bound_and_distinct_from_use(self):
        self.build(bar=[None] * 9)
        self.assertTrue(self.control._sneak_available())
        self.world.profile = TRUNCATED
        self.assertFalse(self.control._sneak_available())
        self.assertEqual(resolve_binding(QWERTY, "key.sneak"), SNEAK)


if __name__ == "__main__":
    unittest.main()
