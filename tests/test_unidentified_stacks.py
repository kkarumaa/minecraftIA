"""Lot ID3 : piles non identifiées dans l'observation du moteur (I6, option B de docs/identification-objets.md).

Résultats **en simulation** : trames fictives, lecteur d'icônes fictif (``Icons``) qui rend les avis des gabarits
(``Field.candidates``), aucune fenêtre Minecraft, aucune entrée envoyée au système. Les horloges sont réelles, car
``Engine.observe`` compare ``captured_at`` à ``time.monotonic()``."""

import dataclasses
import json
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.screen_control import ScreenControl, ScreenInputs

import screen_fixtures as fx
from minecraftia.engine import (
    Engine,
    ItemUnidentified,
    Observation,
    Unidentified,
    UnidentifiedStack,
    anonymous_blockers,
    plan_observed,
    same_evidence,
    verify_observed,
)
from minecraftia.navigation import Action
from minecraftia.screen_actions import resolve_transfer_source
from minecraftia.screen_adapter import ScreenAdapter
from minecraftia.screen_contracts import CursorState
from minecraftia.screen_input import LEFT_BUTTON, InputRefused
from minecraftia.screen_menus import NullIconReader
from minecraftia.screen_observation import (
    Field,
    Quality,
    Source,
    jsonable,
    slot_census,
    unidentified_reason,
)
from minecraftia.state import Config, Uncertain

PROFILE = fx.fictive_profile()
SPEC = fx.F3Spec(position=(100.5, 65.0, 100.5), yaw=-90.0, pitch=30.0, target=(102, 65, 100),
                 target_props=("facing: east", "type: single"))
HIDDEN = CursorState(False, None)
COBBLE, IRON, DIAMOND, STICK = ("minecraft:cobblestone", "minecraft:iron_ingot", "minecraft:diamond",
                                "minecraft:stick")
PUBLIC_KEYS = {"session_id", "tick", "reading", "size", "target_type", "open_chest", "chest_slots", "player_slots",
               "cursor_empty", "known_stocks", "metadata"}


def take(item=COBBLE, quantity=64):
    return {"direction": "take", "item": item, "quantity": quantity}


def deposit(item=IRON, quantity=12):
    return {"direction": "deposit", "item": item, "quantity": quantity}


def layout(chest=None, player=None):
    """63 cases d'un coffre simple : ``chest`` (0..26) et ``player`` (0..35) donnent ``{indice: pile}``."""
    out = [None] * 63
    for index, stack in (chest or {}).items():
        out[index] = stack
    for index, stack in (player or {}).items():
        out[27 + index] = stack
    return out


class Icons:
    """Lecteur d'icônes de test : le lecteur d'empreintes fictif, avec l'avis des gabarits en plus.

    ``unknown`` : ``Field.candidates`` des cases que le lecteur d'empreintes ne reconnaît pas (``None`` : aucun avis ;
    ``()`` : lues, aucun gabarit ne correspond). ``confirm`` : les piles identifiées portent leur propre gabarit en
    candidat (``True``) ou aucun avis (``False``). ``evidence`` : preuve des cases inconnues."""

    def __init__(self, *, unknown=None, confirm=True, evidence="", sources=("templates",)):
        self.base = fx.fictive_icon_reader(PROFILE)
        self.unknown, self.confirm, self.evidence = unknown, confirm, evidence
        if sources is not None:  # ``None`` : lecteur sans identification par gabarits (comportement antérieur)
            self.sources = sources

    def identify(self, frame, rect, *, captured_at):
        field = self.base.identify(frame, rect, captured_at=captured_at)
        if field.ok:
            if field.value is not None and self.confirm:
                return Field.valid(field.value, field.source, field.confidence, field.captured_at, field.evidence,
                                   (field.value,))
            return field
        return Field.unknown(field.quality, captured_at, self.evidence or field.evidence, candidates=self.unknown)


class Case(unittest.TestCase):
    """``ScreenAdapter`` + ``Engine`` sur une source de trames fictive, avec un lecteur d'icônes réglable."""

    def setUp(self):
        self.config = Config.load(ROOT / "config.example.json")
        self.source = fx.LiveSource(fx.world_scene(SPEC), HIDDEN)

    def engine(self, icons):
        adapter = ScreenAdapter(self.source, PROFILE, fx.reader_config(PROFILE, icons=icons), burst_gap=0.002,
                                session_prefix="scr-id3")
        self.adapter = adapter
        return Engine(self.config, adapter)

    def scene(self, slots, **options):
        return fx.menu_scene(fx.menu_frame("chest27", slots=slots, **options), SPEC)

    def read(self, engine, slots):
        """Observation moteur d'un coffre ouvert curseur garé avec ``slots``."""
        if engine.latest is None:
            self.source.show(fx.world_scene(SPEC), HIDDEN)
            engine.observe()
        scene = self.scene(slots)
        self.source.show(scene, CursorState(True, scene.truth["park"]))
        return engine.observe()


NEIGHBOUR = layout(chest={1: (COBBLE, 64), 2: (DIAMOND, 5)}, player={0: (IRON, 12)})


# ---------------------------------------------------------------------------------------------------
# Marqueur interne de l'observation
# ---------------------------------------------------------------------------------------------------

class MarkerTests(Case):
    def test_an_unidentified_neighbour_keeps_the_group_readable_internally_and_the_public_fields_unchanged(self):
        state = self.read(self.engine(Icons(unknown=())), NEIGHBOUR)
        self.assertIsNone(state.chest_slots)  # champ public : même sens qu'avant (groupe inconnu)
        self.assertEqual(len(state.player_slots), 36)
        marker = state.unidentified
        self.assertIsInstance(marker, Unidentified)
        self.assertEqual(marker.chest[1], (COBBLE, 64))
        self.assertEqual(marker.chest[2], UnidentifiedStack(5, "unmatched", ()))
        self.assertIsNone(marker.chest[0])
        self.assertIsNone(marker.player)  # le groupe du joueur est entièrement identifié : champ public
        self.assertEqual(marker.chest_confirmed, frozenset({1}))
        self.assertEqual(marker.player_confirmed, frozenset({0}))

    def test_the_marker_never_reaches_the_public_state(self):
        engine = self.engine(Icons(unknown=()))
        state = self.read(engine, NEIGHBOUR)
        public = state.public()
        self.assertEqual(set(public), PUBLIC_KEYS)
        self.assertIsNone(public["chest_slots"])
        self.assertNotIn("unidentified", json.dumps(engine.state()))
        clean = self.read(self.engine(Icons()), layout(chest={1: (COBBLE, 64)}, player={0: (IRON, 12)}))
        self.assertEqual(set(clean.public()), PUBLIC_KEYS)
        self.assertIsNone(clean.unidentified)  # aucun marqueur sans pile non identifiée

    def test_an_unread_slot_still_makes_the_group_unknown(self):
        engine = self.engine(Icons(unknown=()))
        engine.observe()
        scene = self.scene(NEIGHBOUR)
        self.source.show(scene, CursorState(True, scene.truth["centers"][1]))  # curseur sur la case 1 : non lue
        state = engine.observe()
        self.assertIsNone(state.chest_slots)
        self.assertIsNone(state.unidentified)  # ni vue ni marqueur : la case non lue prime
        self.assertNotIn("transfer_exact", {c["name"] for c in engine.capabilities()})
        with self.assertRaises(Uncertain):
            plan_observed(self.config, state, "transfer_exact", take())

    def test_without_thumbnails_to_engine_keeps_the_previous_behaviour(self):
        engine = self.engine(Icons(unknown=()))
        self.read(engine, NEIGHBOUR)
        observation = self.adapter.last_read.observation
        old = observation.to_engine(now=self.adapter.clock())
        self.assertIsNone(old.chest_slots)
        self.assertIsNone(old.unidentified)
        new = observation.to_engine(now=self.adapter.clock(), thumbnails=self.adapter.last_read.interface.thumbnails)
        self.assertIsNotNone(new.unidentified)

    def test_without_active_identification_the_previous_behaviour_is_kept(self):
        for icons in (NullIconReader(), Icons(unknown=(), sources=None), Icons(unknown=(), sources=("learned",))):
            with self.subTest(icons=type(icons).__name__):
                engine = self.engine(icons)
                state = self.read(engine, NEIGHBOUR)
                self.assertIsNone(state.chest_slots)
                self.assertIsNone(state.unidentified)  # aucun marqueur : le groupe est inconnu
                removal = {r.name: r for r in self.adapter._removals}["transfer_exact"]
                self.assertEqual((removal.reason, "menu.slots" in removal.missing), ("unreadable", True))
                self.assertNotIn("transfer_exact", {c["name"] for c in engine.capabilities()})
                with self.assertRaises(Uncertain) as caught:
                    plan_observed(self.config, state, "transfer_exact", take())
                self.assertNotIsInstance(caught.exception, ItemUnidentified)

    def test_with_active_templates_the_null_candidates_pile_is_offered_then_refused_case_by_case(self):
        engine = self.engine(Icons(unknown=None))
        state = self.read(engine, NEIGHBOUR)
        self.assertEqual(state.unidentified.chest[2], UnidentifiedStack(5, "unknown", None))
        self.assertIn("transfer_exact", {c["name"] for c in engine.capabilities()})
        with self.assertRaises(ItemUnidentified):
            plan_observed(self.config, state, "transfer_exact", take())

    def test_reasons_follow_the_evidence_of_the_icon_reader(self):
        cases = (("identity_ambiguous : a, b", (STICK, DIAMOND), "ambiguous"),
                 ("identity_conflict : gabarit a, empreinte apprise b", (STICK,), "conflict"),
                 ("identity_insufficient : pile portée", None, "insufficient"),
                 ("aucun gabarit ne correspond", (), "unmatched"),
                 ("icône jamais apprise", None, "unknown"))
        for evidence, candidates, reason in cases:
            with self.subTest(reason=reason):
                field = Field.unknown(Quality.UNREADABLE, 1.0, evidence, candidates=candidates)
                self.assertEqual(unidentified_reason(field), reason)

    def test_the_marker_is_additive_and_hidden_from_equality_of_fields(self):
        plain = Field.unknown(Quality.UNREADABLE, 1.0, "x")
        with_candidates = Field.unknown(Quality.UNREADABLE, 1.0, "x", candidates=())
        self.assertEqual(plain, with_candidates)  # ``candidates`` ne change pas l'égalité des champs existants
        self.assertNotIn("candidates", jsonable(plain))  # ni la forme sérialisée des lectures existantes
        self.assertEqual(jsonable(with_candidates)["candidates"], [])
        self.assertEqual(set(jsonable(Field.valid("a:b", Source.SCREEN, 0.9, 1.0, "e"))),
                         {"value", "quality", "source", "confidence", "captured_at", "evidence"})
        with self.assertRaises(Uncertain):
            Field.unknown(Quality.UNREADABLE, 1.0, "x", candidates=["a"])
        with self.assertRaises(Uncertain):
            Field.unknown(Quality.UNREADABLE, 1.0, "x", candidates=(1,))

    def test_the_census_counts_occupied_slots_only_and_names_the_reasons(self):
        engine = self.engine(Icons(unknown=()))
        self.read(engine, layout(chest={1: (COBBLE, 64), 2: (DIAMOND, 5), 3: (DIAMOND, 7)}, player={0: (IRON, 12)}))
        read = self.adapter.last_read
        census = slot_census(read.observation.menu, read.interface.thumbnails)
        self.assertEqual(census, {"identified": 2, "unidentified": 2, "unread": 0, "by_reason": {"unmatched": 2}})


# ---------------------------------------------------------------------------------------------------
# Règle d'écartement des piles non identifiées
# ---------------------------------------------------------------------------------------------------

class PlanTests(Case):
    def plan(self, icons, slots=NEIGHBOUR, **args):
        engine = self.engine(icons)
        state = self.read(engine, slots)
        return state, plan_observed(self.config, state, "transfer_exact", args or take())

    def refused(self, icons, slots=NEIGHBOUR, **args):
        state = self.read(self.engine(icons), slots)
        with self.assertRaises(ItemUnidentified) as caught:
            plan_observed(self.config, state, "transfer_exact", args or take())
        self.assertTrue(str(caught.exception).startswith("item_unidentified"))
        return state, caught.exception

    def test_a_pile_the_templates_read_without_a_match_is_ruled_out_next_to_a_confirmed_pile(self):
        _, action = self.plan(Icons(unknown=()))
        self.assertEqual((action.label, action.item, action.quantity), ("transfer_exact", COBBLE, 64))

    def test_a_totally_unknown_pile_could_be_the_requested_item(self):
        _, error = self.refused(Icons(unknown=None))
        self.assertEqual(error.code, "item_unidentified")
        self.assertIn("unknown × 1", str(error))
        self.assertNotIn("(", str(error).split("ne peuvent")[1][:3])  # aucun indice de case dans le motif

    def test_an_ambiguous_pile_whose_candidates_include_the_item_is_refused(self):
        self.refused(Icons(unknown=(COBBLE, STICK), evidence="identity_ambiguous : a, b"))

    def test_an_ambiguous_pile_whose_candidates_exclude_the_item_is_ruled_out(self):
        self.plan(Icons(unknown=(STICK, DIAMOND), evidence="identity_ambiguous : a, b"))

    def test_a_conflicting_pile_is_ruled_out_only_if_neither_reading_is_the_item(self):
        self.refused(Icons(unknown=(DIAMOND, COBBLE), evidence="identity_conflict : x"))
        self.plan(Icons(unknown=(DIAMOND, STICK), evidence="identity_conflict : x"))

    def test_without_a_template_agreeing_on_the_requested_item_nothing_is_ruled_out(self):
        self.refused(Icons(unknown=(), confirm=False))  # le gabarit de l'objet n'est confirmé par aucune pile

    def test_a_pile_in_the_other_inventory_counts_too(self):
        slots = layout(chest={1: (COBBLE, 64)}, player={0: (DIAMOND, 5), 1: (IRON, 12)})
        state, error = self.refused(Icons(unknown=None), slots)
        self.assertIsNone(state.player_slots)  # le groupe du joueur porte la pile non identifiée
        self.plan(Icons(unknown=()), slots)

    def test_an_item_never_confirmed_is_refused_even_with_empty_candidates(self):
        # Le diamant n'est confirmé par aucune pile identifiée : une pile inconnue peut être du diamant.
        self.refused(Icons(unknown=()), NEIGHBOUR, **take(DIAMOND, 5))

    def test_deposit_with_a_neighbour_in_the_chest_follows_the_same_rule(self):
        self.plan(Icons(unknown=()), **deposit())
        self.refused(Icons(unknown=None), **deposit())

    def test_the_stock_is_counted_on_identified_piles_only(self):
        state = self.read(self.engine(Icons(unknown=())), NEIGHBOUR)
        with self.assertRaises(Uncertain) as caught:
            plan_observed(self.config, state, "transfer_exact", take(COBBLE, 65))
        self.assertNotIsInstance(caught.exception, ItemUnidentified)  # stock insuffisant, pas item_unidentified

    def test_a_group_without_a_marker_is_planned_exactly_as_before(self):
        state = self.read(self.engine(Icons()), layout(chest={1: (COBBLE, 64)}, player={0: (IRON, 12)}))
        self.assertEqual(anonymous_blockers(state, COBBLE), ())
        self.assertEqual(plan_observed(self.config, state, "transfer_exact", take()).quantity, 64)
        with self.assertRaises(Uncertain):
            plan_observed(self.config, state, "transfer_exact", take(COBBLE, 65))


class ResolveTests(Case):
    def state(self, icons, slots):
        return self.read(self.engine(icons), slots)

    def test_the_source_index_skips_the_unidentified_pile_even_when_its_quantity_matches(self):
        slots = layout(chest={0: (DIAMOND, 64), 1: (COBBLE, 64)}, player={0: (IRON, 12)})
        state = self.state(Icons(unknown=()), slots)
        action = Action("transfer_exact", direction="take", item=COBBLE, quantity=64)
        self.assertEqual(resolve_transfer_source(state, action), 1)
        deposit_action = Action("transfer_exact", direction="deposit", item=IRON, quantity=12)
        self.assertEqual(resolve_transfer_source(state, deposit_action), 27)

    def test_an_unidentified_pile_is_refused_with_the_item_unidentified_motif_before_any_input(self):
        slots = layout(chest={0: (DIAMOND, 64), 1: (COBBLE, 64)}, player={0: (IRON, 12)})
        state = self.state(Icons(unknown=None), slots)
        action = Action("transfer_exact", direction="take", item=COBBLE, quantity=64)
        with self.assertRaises(InputRefused) as caught:
            resolve_transfer_source(state, action)
        self.assertEqual(caught.exception.code, "item_unidentified")
        # La pile anonyme n'est pas la source demandée : sans identifiant, aucune source ne se désigne par elle.
        wanted = Action("transfer_exact", direction="take", item=DIAMOND, quantity=64)
        with self.assertRaises(InputRefused) as caught:
            resolve_transfer_source(state, wanted)
        self.assertEqual(caught.exception.code, "item_unidentified")

    def test_the_source_pile_must_be_confirmed_to_rule_a_neighbour_out(self):
        slots = layout(chest={1: (COBBLE, 64), 2: (DIAMOND, 5)}, player={0: (COBBLE, 3)})
        state = self.state(Icons(unknown=()), slots)
        action = Action("transfer_exact", direction="take", item=COBBLE, quantity=64)
        self.assertEqual(resolve_transfer_source(state, action), 1)
        # Même observation, mais la pile source n'est plus confirmée par un gabarit : refus.
        marker = dataclasses.replace(state.unidentified, chest_confirmed=frozenset())
        with self.assertRaises(InputRefused) as caught:
            resolve_transfer_source(dataclasses.replace(state, unidentified=marker), action)
        self.assertEqual(caught.exception.code, "item_unidentified")

    def test_an_unknown_group_is_still_a_stack_precondition_refusal(self):
        state = SimpleNamespace(chest_slots=None, player_slots=tuple([None] * 36))
        action = Action("transfer_exact", direction="take", item=COBBLE, quantity=64)
        with self.assertRaises(InputRefused) as caught:
            resolve_transfer_source(state, action)
        self.assertEqual(caught.exception.code, "stack_precondition")


# ---------------------------------------------------------------------------------------------------
# Preuve du résultat
# ---------------------------------------------------------------------------------------------------

class VerifyTests(Case):
    BEFORE = layout(chest={1: (COBBLE, 64), 2: (DIAMOND, 5)}, player={0: (IRON, 12)})
    DONE = layout(chest={2: (DIAMOND, 5)}, player={0: (IRON, 12), 1: (COBBLE, 64)})

    def verify(self, after_slots, icons=None):
        engine = self.engine(icons or Icons(unknown=()))
        before = self.read(engine, self.BEFORE)
        action = plan_observed(self.config, before, "transfer_exact", take())
        after = self.read(engine, after_slots)
        verify_observed(self.config, before, after, action)

    def test_the_transfer_is_confirmed_when_the_unidentified_pile_is_unchanged(self):
        self.verify(self.DONE)

    def test_an_unidentified_pile_that_received_the_items_is_not_a_proof(self):
        merged = layout(chest={2: (DIAMOND, 69)}, player={0: (IRON, 12)})
        with self.assertRaises(Uncertain):
            self.verify(merged)

    def test_an_unidentified_pile_that_changed_quantity_or_vanished_refuses(self):
        for after in (layout(chest={2: (DIAMOND, 4)}, player={0: (IRON, 12), 1: (COBBLE, 64)}),
                      layout(chest={}, player={0: (IRON, 12), 1: (COBBLE, 64)}),
                      layout(chest={2: (DIAMOND, 5), 3: (DIAMOND, 1)}, player={0: (IRON, 12), 1: (COBBLE, 64)})):
            with self.subTest(after=after[:5]), self.assertRaises(Uncertain):
                self.verify(after)

    def test_the_identified_counts_are_still_required_to_be_exact(self):
        short = layout(chest={2: (DIAMOND, 5)}, player={0: (IRON, 12), 1: (COBBLE, 60)})
        with self.assertRaises(Uncertain):
            self.verify(short)

    def test_a_pile_that_becomes_unidentified_or_identified_changes_the_proof(self):
        # Une pile identifiée qui disparaît de la lecture n'est pas un transfert confirmé.
        with self.assertRaises(Uncertain):
            self.verify(layout(chest={2: (DIAMOND, 5)}, player={0: (IRON, 12), 1: (DIAMOND, 64)}))

    def test_a_persisted_proof_stays_closed_with_an_unidentified_or_animated_pile(self):
        # Reprise après redémarrage : l'observation stockée est publique, donc sans marqueur ; le groupe est inconnu
        # et l'effet n'est jamais conclu (échec fermé), que la pile soit animée (silhouette) ou non.
        for evidence in ("", "animated:0123456789ab reflet probable"):
            with self.subTest(evidence=evidence):
                engine = self.engine(Icons(unknown=("minecraft:golden_apple",), evidence=evidence))
                before = self.read(engine, self.BEFORE)
                action = plan_observed(self.config, before, "transfer_exact", take())
                stored = dataclasses.replace(before, unidentified=None)
                self.assertIsNone(stored.chest_slots)
                after = self.read(engine, self.DONE)
                with self.assertRaises(Uncertain):
                    verify_observed(self.config, stored, after, action)

    def test_evidence_is_the_same_while_only_the_diagnostic_of_a_pile_changes(self):
        engine = self.engine(Icons(unknown=()))
        first = self.read(engine, self.BEFORE)
        second = dataclasses.replace(first, unidentified=dataclasses.replace(
            first.unidentified, chest=tuple(
                dataclasses.replace(s, reason="conflict", candidates=None) if isinstance(s, UnidentifiedStack) else s
                for s in first.unidentified.chest)))
        self.assertTrue(same_evidence(first, second))
        changed = dataclasses.replace(first, unidentified=dataclasses.replace(
            first.unidentified, chest=tuple(
                dataclasses.replace(s, count=6) if isinstance(s, UnidentifiedStack) else s
                for s in first.unidentified.chest)))
        self.assertFalse(same_evidence(first, changed))
        moved = dataclasses.replace(first, unidentified=dataclasses.replace(
            first.unidentified, chest=(None, (COBBLE, 63)) + first.unidentified.chest[2:]))
        self.assertFalse(same_evidence(first, moved))


# ---------------------------------------------------------------------------------------------------
# Contexte, catalogue et masque de capacités
# ---------------------------------------------------------------------------------------------------

class ContextTests(Case):
    def test_the_identity_context_is_absent_without_a_composite_reader(self):
        engine = self.engine(Icons(unknown=(), sources=None))
        self.read(engine, NEIGHBOUR)
        self.assertNotIn("identity", self.adapter.context())

    def test_the_identity_context_counts_slots_by_reason_without_coordinates(self):
        engine = self.engine(Icons(unknown=(), sources=("learned", "templates")))
        self.assertEqual(self.engine_context(engine)["identity"], {"sources": ["learned", "templates"],
                                                                   "menu": False})
        self.read(engine, NEIGHBOUR)
        identity = self.adapter.context()["identity"]
        self.assertEqual(identity, {"sources": ["learned", "templates"], "menu": True, "identified": 2,
                                    "unidentified": 1, "unidentified_by_reason": {"unmatched": 1}, "unread": 0})
        text = json.dumps(self.adapter.context(), allow_nan=False)
        self.assertNotIn("diamond", json.dumps(identity))
        self.assertIn("identity", text)

    def engine_context(self, engine):
        engine.observe()
        return self.adapter.context()

    def test_unread_slots_are_counted_apart(self):
        engine = self.engine(Icons(unknown=(), sources=("templates",)))
        engine.observe()
        scene = self.scene(NEIGHBOUR)
        self.source.show(scene, CursorState(True, scene.truth["centers"][1]))
        engine.observe()
        identity = self.adapter.context()["identity"]
        self.assertGreaterEqual(identity["unread"], 1)

    def test_transfer_exact_stays_offered_with_an_unidentified_pile_and_declares_the_rule(self):
        engine = self.engine(Icons(unknown=None))
        self.read(engine, NEIGHBOUR)
        offered = {c["name"]: c for c in engine.capabilities()}
        self.assertIn("transfer_exact", offered)
        self.assertIn("item_unidentified", offered["transfer_exact"]["limits"]["unidentified"])

    def test_the_capability_mask_still_removes_actions_for_other_problems(self):
        engine = self.engine(Icons(unknown=()))
        self.read(engine, NEIGHBOUR)
        self.assertNotIn("transfer_exact", {removal.name for removal in self.adapter._removals})
        scene = self.scene(NEIGHBOUR)
        self.source.show(scene, CursorState(True, scene.truth["centers"][1]))  # case non lue : retrait motivé
        engine.observe()
        removal = {r.name: r for r in self.adapter._removals}["transfer_exact"]
        self.assertIn("menu.slots", removal.missing)
        self.assertEqual(removal.reason, "unreadable")


# ---------------------------------------------------------------------------------------------------
# Bout en bout sur ScreenControl (simulation) et compatibilité
# ---------------------------------------------------------------------------------------------------

TARGET = {"hwnd": 1001, "pid": 4242, "minimized": False}


class EndToEndTests(unittest.TestCase):
    """``Engine.propose`` sur un coffre simulé (``ChestGame``) dont une case voisine est une pile non identifiée."""

    def setUp(self):
        self.config = Config.load(ROOT / "config.example.json")
        self.profile = fx.options_profile("options_default_qwerty.txt")
        self.log = []
        self.source = fx.LiveHoverSource(fx.RealClock(), SPEC, log=self.log)
        self.game = fx.ChestGame(self.source, world=True)
        self.desktop = fx.FakeDesktop(time.monotonic, log=self.log)
        self.desktop.on_input = self.game
        self.source.slots[2] = (DIAMOND, 5)  # voisine inconnue du lecteur
        self.make(Icons(unknown=()))

    def make(self, icons):
        adapter = ScreenAdapter(self.source, self.profile, fx.reader_config(self.profile, icons=icons),
                                burst_gap=0.002, session_prefix="scr-id3-exec")
        inputs = ScreenInputs(self.desktop, TARGET, self.source, trip_stop=lambda: None)
        self.control = ScreenControl(adapter, inputs, qualified={"open", "close", "transfer_exact"},
                                     reread_delay=0.01)
        self.engine = Engine(self.config, self.control)

    def clicks(self):
        return [event for event in self.log if event[0] == "button" and event[1:] == (LEFT_BUTTON, True)]

    def open_parked(self):
        self.engine.observe()
        self.assertEqual(self.engine.propose("open", {}, self.engine.observe())["status"], "confirmed")
        self.control.maintain_once(only="park")
        return self.engine.observe()

    def test_a_whole_stack_is_transferred_next_to_an_unidentified_pile_which_stays_unchanged(self):
        state = self.open_parked()
        self.assertIsNone(state.chest_slots)
        outcome = self.engine.propose("transfer_exact", take(), state)
        self.assertEqual(outcome["status"], "confirmed", outcome)
        self.assertEqual(self.game.effects[-1], ("shift", 1, (COBBLE, 64), 64))
        self.assertEqual(self.source.slots[2], (DIAMOND, 5))
        self.assertEqual(len(self.clicks()), 1)
        self.assertIsNone(self.engine.pending)
        after = self.engine.observe()
        self.assertEqual(after.unidentified.chest[2].count, 5)
        self.assertEqual(sum(s[1] for s in after.player_slots if s and s[0] == COBBLE), 64)

    def test_a_pile_that_could_be_the_item_is_refused_before_any_input(self):
        self.make(Icons(unknown=None))
        state = self.open_parked()
        outcome = self.engine.propose("transfer_exact", take(), state)
        self.assertEqual((outcome["status"], outcome["code"]), ("refused", "precondition"), outcome)
        self.assertTrue(outcome["reason"].startswith("item_unidentified"), outcome)
        self.assertEqual(self.clicks(), [])
        self.assertIsNone(self.engine.pending)
        self.assertEqual(self.desktop.down, set())

    def test_the_item_is_refused_when_the_catalogue_cannot_prove_the_source_pile(self):
        self.make(Icons(unknown=(), confirm=False))
        state = self.open_parked()
        outcome = self.engine.propose("transfer_exact", take(), state)
        self.assertEqual(outcome["status"], "refused", outcome)
        self.assertIn("item_unidentified", outcome["reason"])
        self.assertEqual(self.clicks(), [])

    def test_the_execution_context_declares_the_rule(self):
        detail = self.control.observation_context()["execution"]["capabilities"]["transfer_exact"]["detail"]
        self.assertIn("item_unidentified", detail)


class CompatibilityTests(unittest.TestCase):
    def test_public_state_of_observations_without_the_marker_is_unchanged(self):
        from minecraftia.state import Reading

        reading = Reading((0.0, 0.0, 0.0), 0.0, 0.0, "minecraft:overworld", "jour", "coffre", True, True, None, None)
        observation = Observation("s", 1, reading, 0.0, chest_slots=((COBBLE, 3), None), player_slots=(None,))
        public = observation.public()
        self.assertEqual(set(public), PUBLIC_KEYS)
        self.assertEqual(public["chest_slots"], ((COBBLE, 3), None))
        marked = dataclasses.replace(observation, chest_slots=None, unidentified=Unidentified(
            (UnidentifiedStack(3, "unknown"), None)))
        self.assertEqual(set(marked.public()), PUBLIC_KEYS)
        self.assertIsNone(marked.public()["chest_slots"])

    def test_old_clients_and_other_backends_never_see_the_marker(self):
        from minecraftia.simulation import Simulation

        self.assertTrue(hasattr(Simulation, "capabilities"))
        observation = Observation("s", 1, None, 0.0)  # type: ignore[arg-type]
        self.assertIsNone(observation.unidentified)


if __name__ == "__main__":
    unittest.main()
