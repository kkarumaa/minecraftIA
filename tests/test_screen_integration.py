"""Lot L8 : intégration du backend d'observation par écran (simulation, aucune fenêtre, aucune entrée).

Configuration ``screen``, titres de coffre dérivés de la langue, ``context.observation`` du protocole v1,
``metadata.provenance`` de la mémoire et commande ``observe`` de ``scripts/mc.py`` avec des dépendances simulées.
Toutes les données sont fictives ; aucun fichier d'une instance réelle n'est lu."""

import dataclasses
import hashlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from runtime.client_files import read_configured_lang
from runtime.minecraft_control import ControlError
from runtime.screen_observer import build_screen_observer

import screen_fixtures as fx
from minecraftia.engine import Engine
from minecraftia.manager import ManagedSession
from minecraftia.memory import WorldMemory
from minecraftia.protocol import serve
from minecraftia.screen_adapter import ScreenAdapter
from minecraftia.screen_contracts import CursorState
from minecraftia.screen_policy import (
    FALLBACK_STANDARD_TITLES,
    ClickMotif,
    ScreenPolicy,
    menu_acceptance,
    policy_from_language,
    standard_titles_from_lang,
)
from minecraftia.simulation import make_simulation
from minecraftia.state import (
    Config,
    ScreenConfig,
    Uncertain,
    load_pause_stops_time,
    load_require_day,
    load_screen_config,
    parse_screen_config,
)
from reader_fixtures import reader_options
from test_screen_observer import DATA, SPEC, FakeApi
from test_screen_policy import menu
from test_screen_policy import profile as policy_profile

PROFILE = fx.fictive_profile()
FRENCH = {"container.chest": "Coffre", "container.chestDouble": "Grand coffre", "item.minecraft.stick": "Bâton"}
ENGLISH = {"container.chest": "Chest", "container.chestDouble": "Large Chest"}
GERMAN = {"container.chest": "Truhe", "container.chestDouble": "Große Truhe"}
# Clés du résultat de ``context`` du protocole v1 avant l'ajout de ``observation`` (ne doivent jamais changer).
V1_CONTEXT_KEYS = {"world", "dimension", "backend", "permissions", "capabilities", "criteria_schema",
                   "local_profile", "pending"}


def load_cli():
    spec = importlib.util.spec_from_file_location("mc_cli", ROOT / "scripts" / "mc.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_config(folder, **extra):
    data = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
    data.update(extra)
    path = Path(folder) / "config.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class TempCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)


class TestScreenConfig(TempCase):
    def test_absent_key_gives_no_screen_configuration(self):
        self.assertIsNone(parse_screen_config(None))
        self.assertIsNone(load_screen_config(None))
        self.assertIsNone(load_screen_config(ROOT / "config.example.json"))

    def test_every_key_is_validated_and_defaults_are_empty(self):
        self.assertEqual(parse_screen_config({}), ScreenConfig())
        data = {"instance_dir": "C:/Fictif/instance", "plugin_titles": ["Boutique", "Boutique", "Banque"],
                "version": "0.0", "loader": "vanilla", "font_path": "C:/Fictif/client.jar", "font_member": "a.png",
                "lang_path": "C:/Fictif/fr_fr.json", "lang_member": None}
        screen = parse_screen_config(data)
        self.assertEqual(screen.plugin_titles, ("Boutique", "Banque"))
        self.assertEqual((screen.version, screen.loader, screen.font_member), ("0.0", "vanilla", "a.png"))

    def test_unknown_keys_and_bad_values_are_refused(self):
        for bad in ("texte", [], {"instance": "x"}, {"instance_dir": ""}, {"instance_dir": 3}, {"version": " 1 "},
                    {"loader": "a\nb"}, {"plugin_titles": "Boutique"}, {"plugin_titles": [""]},
                    {"plugin_titles": [3]}, {"plugin_titles": ["t"] * 65}, {"font_member": "a.png"},
                    {"lang_member": "x"}, {"assets_index": "17"}, {"lang_path": "a", "assets_dir": "b"},
                    {"instance_dir": "x" * 2000}):
            with self.assertRaises(Uncertain, msg=repr(bad)):
                parse_screen_config(bad)

    def test_pause_stops_time_is_optional_boolean_and_stays_out_of_the_config_fields(self):
        """E8.4 : clé facultative ; absente = inconnu (``None``) ; ni ``asdict(Config)`` ni les reçus ne changent."""
        before = Config.load(ROOT / "config.example.json")
        self.assertIsNone(load_pause_stops_time(ROOT / "config.example.json"))
        self.assertIsNone(load_pause_stops_time(None))
        self.assertIsNone(load_pause_stops_time(self.tmp / "absent.json"))
        for value in (True, False):
            path = write_config(self.tmp, pause_stops_time=value)
            self.assertIs(load_pause_stops_time(path), value)
            self.assertEqual(dataclasses.asdict(Config.load(path)), dataclasses.asdict(before))
        for bad in ("oui", 1, 0, [], {}):
            path = write_config(self.tmp, pause_stops_time=bad)
            with self.assertRaises(Uncertain, msg=repr(bad)):
                Config.load(path)
            with self.assertRaises(Uncertain, msg=repr(bad)):
                load_pause_stops_time(path)

    def test_config_load_validates_the_key_and_existing_files_stay_valid(self):
        before = Config.load(ROOT / "config.example.json")
        self.assertEqual(set(dataclasses.asdict(before)),
                         {"zone", "dimension", "bed", "chests", "window", "require_day", "crafting_tables",
                          "furnaces"})
        self.assertIs(before.require_day, True)
        screen = {"instance_dir": "C:/Fictif/instance", "plugin_titles": ["Boutique"]}
        path = write_config(self.tmp, screen=screen)
        loaded = Config.load(path)
        # La clé ``screen`` n'entre ni dans le contexte de la manageuse ni dans les reçus (``asdict``) : pas de chemins.
        self.assertEqual(dataclasses.asdict(loaded), dataclasses.asdict(before))
        self.assertEqual(load_screen_config(path).plugin_titles, ("Boutique",))
        for bad in ({"screen": {"inconnue": 1}}, {"screen": "texte"}, {"screen": {"plugin_titles": [1]}}):
            with self.assertRaises(Uncertain):
                Config.load(write_config(self.tmp, **bad))

    def test_require_day_key_is_optional_boolean_and_defaults_to_true(self):
        self.assertIs(Config.load(write_config(self.tmp)).require_day, True)
        self.assertIs(Config.load(write_config(self.tmp, require_day=True)).require_day, True)
        path = write_config(self.tmp, require_day=False)
        self.assertIs(Config.load(path).require_day, False)
        self.assertIs(load_require_day(path), False)
        self.assertIs(load_require_day(None), True)
        for bad in ("false", 0, 1, None, [], "jour"):
            with self.assertRaises(Uncertain, msg=repr(bad)):
                Config.load(write_config(self.tmp, require_day=bad))

    def test_screen_key_is_independent_of_window_key(self):
        path = write_config(self.tmp, window={"classes": ["GLFW30"]}, screen={"version": "0.0"})
        config = Config.load(path)
        self.assertTrue(config.window.configured)
        self.assertEqual(load_screen_config(path), ScreenConfig(version="0.0"))


class TestLanguageTitles(TempCase):
    def test_titles_come_from_the_client_language_file(self):
        self.assertEqual(standard_titles_from_lang(FRENCH), {"Coffre", "Grand coffre"})
        self.assertEqual(standard_titles_from_lang(GERMAN), {"Truhe", "Große Truhe"})
        boats = {"item.minecraft.oak_chest_boat": "Oak Boat with Chest", "item.minecraft.oak_boat": "Oak Boat",
                 "entity.minecraft.chest_boat": "Boat with Chest", "item.mod.fir_chest_raft": "Fir Raft with Chest",
                 "item.minecraft.cherry_chest_boat": 3, "item.minecraft.chest_minecart": "Minecart with Chest"}
        self.assertEqual(standard_titles_from_lang({**FRENCH, **boats}), {
            "Coffre", "Grand coffre", "Oak Boat with Chest", "Boat with Chest", "Fir Raft with Chest"})
        for bad in (None, [], {}, {"container.chest": "Coffre"}, {"container.chest": "", "container.chestDouble": "x"},
                    {"container.chest": "A %s", "container.chestDouble": "B"}, {"container.chest": 3,
                                                                                 "container.chestDouble": "x"}):
            with self.assertRaises(Uncertain):
                standard_titles_from_lang(bad)

    def test_policy_uses_the_language_and_the_allowlist_without_a_problem(self):
        policy, problems = policy_from_language(GERMAN, plugin_titles=("Boutique",))
        self.assertEqual((policy.standard_titles, policy.plugin_title_allowlist),
                         (frozenset({"Truhe", "Große Truhe"}), frozenset({"Boutique"})))
        self.assertEqual(problems, ())
        self.assertTrue(policy.require_parked_recheck)  # la garde du clic ne change pas
        self.assertNotIn("Chest", policy.standard_titles)  # le repli n'est pas ajouté à une langue lisible

    def test_acceptance_follows_the_derived_titles(self):
        policy, _ = policy_from_language(GERMAN)
        profile = policy_profile()
        self.assertEqual(menu_acceptance(menu(title="Truhe"), profile, policy), (True, ClickMotif.ALLOWED))
        self.assertEqual(menu_acceptance(menu(title="Chest"), profile, policy),
                         (False, ClickMotif.PLUGIN_MENU_UNKNOWN))
        listed, _ = policy_from_language(GERMAN, plugin_titles=("Chest",))
        self.assertEqual(menu_acceptance(menu(title="Chest"), profile, listed), (True, ClickMotif.ALLOWED))

    def test_fallback_is_explicit_and_only_without_a_readable_language(self):
        self.assertEqual(ScreenPolicy().standard_titles, FALLBACK_STANDARD_TITLES)
        policy, problems = policy_from_language(None)
        self.assertEqual(policy.standard_titles, FALLBACK_STANDARD_TITLES)
        self.assertEqual([(p.code, p.field) for p in problems], [("masked", "policy.standard_titles")])
        policy, problems = policy_from_language({"item.minecraft.stick": "Bâton"})
        self.assertEqual(policy.standard_titles, FALLBACK_STANDARD_TITLES)
        self.assertEqual([(p.code, p.field) for p in problems], [("unreadable", "policy.standard_titles")])
        self.assertIn("container.chest", problems[0].detail)

    def test_language_is_read_from_a_file_an_archive_or_the_assets_folder(self):
        lang = self.tmp / "fr_fr.json"
        lang.write_text(json.dumps(FRENCH), encoding="utf-8")
        before = lang.read_bytes()
        self.assertEqual(read_configured_lang("fr_fr", lang_path=lang), FRENCH)
        assets = self.tmp / "assets"
        data = json.dumps(GERMAN).encode()
        digest = hashlib.sha1(data).hexdigest()
        (assets / "indexes").mkdir(parents=True)
        (assets / "objects" / digest[:2]).mkdir(parents=True)
        (assets / "indexes" / "17.json").write_text(
            json.dumps({"objects": {"minecraft/lang/de_de.json": {"hash": digest}}}), encoding="utf-8")
        (assets / "objects" / digest[:2] / digest).write_bytes(data)
        self.assertEqual(read_configured_lang("de_de", assets_dir=assets), GERMAN)
        self.assertEqual(read_configured_lang("de_de", assets_dir=assets, assets_index="17"), GERMAN)
        with self.assertRaises(Uncertain):
            read_configured_lang("fr_fr", assets_dir=assets)  # langue absente de l'index
        with self.assertRaises(Uncertain):
            read_configured_lang("fr_fr")  # aucune source
        with self.assertRaises(Uncertain):
            read_configured_lang("fr_fr", lang_path=self.tmp / "absent.json")
        self.assertEqual(lang.read_bytes(), before)  # lecture seule


class ObserverCase(TempCase):
    """Observateur réel (``build_screen_observer``) sur une fenêtre et un dossier d'instance fictifs."""

    def setUp(self):
        super().setUp()
        self.instance = self.tmp / "instance"
        self.instance.mkdir()
        (self.instance / "options.txt").write_bytes((DATA / "options_default_qwerty.txt").read_bytes())  # lang:fr_fr
        self.options = (self.instance / "options.txt").read_bytes()
        self.api = FakeApi(fx.world_scene(SPEC))
        self.clock = fx.FakeClock(100.0)
        self.lang_file = self.tmp / "fr_fr.json"
        self.lang_file.write_text(json.dumps(FRENCH), encoding="utf-8")

    def screen(self, **changes):
        values = {"instance_dir": str(self.instance), "version": "0.0", "lang_path": str(self.lang_file)}
        return ScreenConfig(**{**values, **changes})

    def build(self, screen=None, **options):
        options.setdefault("api", self.api)
        options.setdefault("font", fx.fictive_font())
        options.setdefault("reader_options", reader_options(PROFILE))
        options.setdefault("clock", self.clock)
        options.setdefault("sleep", self.clock.advance)
        return build_screen_observer(1001, screen=self.screen() if screen is None else screen, **options)


class TestObserverLanguageWiring(ObserverCase):
    def test_titles_and_allowlist_come_from_the_screen_configuration(self):
        observer = self.build(self.screen(plugin_titles=("Boutique",)))
        policy = observer.config.policy
        self.assertEqual((policy.standard_titles, policy.plugin_title_allowlist),
                         (frozenset({"Coffre", "Grand coffre"}), frozenset({"Boutique"})))
        self.assertTrue(policy.require_parked_recheck)
        context = observer.context()
        self.assertEqual(context["menu_titles"], {"standard": ["Coffre", "Grand coffre"],
                                                  "plugin_allowlist": ["Boutique"], "source": "language"})
        self.assertEqual(context["resources"], [])
        json.dumps(context, allow_nan=False)

    def test_unreadable_language_gives_the_fallback_and_a_problem(self):
        observer = self.build(self.screen(lang_path=str(self.tmp / "absent.json")))
        self.assertEqual(observer.config.policy.standard_titles, FALLBACK_STANDARD_TITLES)
        context = observer.context()
        self.assertEqual(context["menu_titles"]["source"], "fallback")
        self.assertEqual([(p["code"], p["field"]) for p in context["resources"]],
                         [("unreadable", "language"), ("masked", "policy.standard_titles")])

    def test_no_language_source_gives_the_fallback_and_a_problem(self):
        observer = self.build(self.screen(lang_path=None))
        self.assertEqual(observer.config.policy.standard_titles, FALLBACK_STANDARD_TITLES)
        self.assertEqual([p["field"] for p in observer.context()["resources"]], ["policy.standard_titles"])

    def test_an_explicit_policy_is_kept_and_reported(self):
        policy = ScreenPolicy.strict(standard_titles=frozenset({"Kiste"}))
        observer = self.build(policy=policy)
        self.assertEqual(observer.config.policy.standard_titles, frozenset({"Kiste"}))
        self.assertEqual(observer.context()["menu_titles"]["source"], "explicit")
        with self.assertRaises(Uncertain):
            self.build(policy=ScreenPolicy(require_parked_recheck=False))

    def test_given_mapping_and_loader_are_used_and_the_loader_receives_the_options_language(self):
        seen = []

        def loader(language):
            seen.append(language)
            return GERMAN

        observer = self.build(self.screen(lang_path=None), lang_loader=loader)
        self.assertEqual(seen, ["fr_fr"])
        self.assertEqual(observer.config.policy.standard_titles, frozenset({"Truhe", "Große Truhe"}))
        mapping = self.build(self.screen(lang_path=None), lang=ENGLISH)
        self.assertEqual(mapping.config.policy.standard_titles, frozenset({"Chest", "Large Chest"}))
        with self.assertRaises(Uncertain):
            self.build("pas une configuration")

    def test_titles_are_derived_again_when_the_client_language_changes(self):
        seen = []

        def loader(language):
            seen.append(language)
            return FRENCH if language == "fr_fr" else GERMAN

        observer = self.build(self.screen(lang_path=None), lang_loader=loader)
        (self.instance / "options.txt").write_bytes(self.options.replace(b"lang:fr_fr", b"lang:de_de"))
        self.api.size = (1280, 800)
        self.api.fixture = fx.world_scene(SPEC, 2, 1280, 800)
        observer.source.accept_current_window()
        observer.observe_report()
        self.assertEqual(seen, ["fr_fr", "de_de"])
        self.assertEqual(observer.config.policy.standard_titles, frozenset({"Truhe", "Große Truhe"}))

    def test_nothing_is_written_to_the_instance(self):
        before = sorted(path.name for path in self.tmp.rglob("*"))
        observer = self.build()
        observer.observe_report()
        self.assertEqual((self.instance / "options.txt").read_bytes(), self.options)
        self.assertEqual(sorted(path.name for path in self.tmp.rglob("*")), before)


class TestContextObservation(TempCase):
    """Protocole v1 : ``context.observation`` est additive et propre au backend écran."""

    def setUp(self):
        super().setUp()
        self.config = Config.load(ROOT / "config.example.json")
        self.memory = WorldMemory(self.tmp / "worlds.sqlite3")

    def screen_session(self, scene=None):
        self.source = fx.LiveSource(scene or fx.world_scene(SPEC), CursorState(False, None))
        self.adapter = ScreenAdapter(self.source, PROFILE, fx.reader_config(PROFILE), burst_gap=0.002,
                                     session_prefix="scr-l8")
        self.engine = Engine(self.config, self.adapter)
        return ManagedSession(self.engine, self.memory, "l8", "screen")

    def simulation_session(self):
        self.engine = Engine(self.config, make_simulation(self.config, "normal"))
        return ManagedSession(self.engine, self.memory, "l8", "simulation")

    def test_simulation_keeps_exactly_the_previous_context(self):
        context = self.simulation_session().context()
        self.assertEqual(set(context), V1_CONTEXT_KEYS)
        self.assertNotIn("observation", context)
        json.dumps(context, allow_nan=False)

    def test_screen_backend_adds_only_the_observation_key(self):
        session = self.screen_session()
        # Depuis le 2026-12-15, ``context`` lit l'écran quand le moteur n'a rien vu : l'état « avant toute lecture »
        # s'observe en désactivant cette lecture (les tests de ``test_manager_followup`` couvrent le nouveau sens).
        with patch.object(ManagedSession, "ensure_reading", return_value=None):
            before = session.context()
        self.assertEqual(set(before), V1_CONTEXT_KEYS | {"observation"})
        # Avant toute lecture : aucune capacité n'est annoncée (jamais « actions » sans observation).
        self.assertEqual((before["observation"]["observed"], before["observation"]["mode"],
                          before["observation"]["available"]), (False, "observe_only", []))
        self.assertEqual(before["capabilities"], [])
        session.state()
        after = session.context()
        observation = after["observation"]
        self.assertEqual((observation["observed"], observation["mode"]), (True, "actions"))
        self.assertIn("open", observation["available"])
        self.assertEqual({entry["name"] for entry in observation["removed"]}, {"sleep"})
        # ``foreground`` : ajout additif du 2026-12-15, présent dès qu'une lecture dit le premier plan.
        self.assertEqual(set(after) - {"observation", "capabilities", "foreground"}, V1_CONTEXT_KEYS - {"capabilities"})
        self.assertTrue(after["foreground"]["ok"])
        self.assertNotIn("foreground", before)
        # Les autres clés ont la forme de la simulation.
        reference = self.simulation_session().context()
        for key in V1_CONTEXT_KEYS - {"capabilities", "world", "backend", "pending"}:
            self.assertEqual(type(after[key]), type(reference[key]), key)
        json.dumps(after, allow_nan=False)

    def test_removed_capabilities_carry_their_reason_and_what_restores_them(self):
        session = self.screen_session(fx.world_scene(SPEC, f3=False))
        with self.assertRaises(Uncertain):
            session.state()
        observation = session.context()["observation"]
        self.assertEqual(observation["mode"], "observe_only")
        removed = {entry["name"]: entry for entry in observation["removed"]}
        self.assertEqual(set(removed), set(self.adapter.names))
        self.assertEqual(removed["open"]["reason"], "f3_closed")
        self.assertTrue(removed["open"]["restores"])
        self.source.show(fx.world_scene(SPEC))  # la cause disparaît : les capacités reviennent sans redémarrage
        session.state()
        self.assertEqual(session.context()["observation"]["mode"], "actions")

    def test_json_protocol_end_to_end_keeps_old_requests_valid(self):
        for factory, expect_observation in ((self.simulation_session, False), (self.screen_session, True)):
            session = factory()
            requests = [{"version": 1, "id": 1, "op": "context"}, {"version": 1, "id": 2, "op": "state"},
                        {"version": 1, "id": 3, "op": "context"}, {"version": 1, "id": 4, "op": "capabilities"}]
            output = io.StringIO()
            serve(self.engine, io.StringIO("".join(json.dumps(r) + "\n" for r in requests)), output, None, session)
            responses = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual([r["id"] for r in responses], [1, 2, 3, 4])
            self.assertTrue(all("error" not in r for r in responses), responses)
            first, state, second, capabilities = (r["result"] for r in responses)
            # Le premier ``context`` lit l'écran (2026-12-15) : le backend écran publie déjà ``foreground`` ; pas la
            # simulation.
            self.assertEqual(set(first), V1_CONTEXT_KEYS | ({"observation", "foreground"} if expect_observation
                                                            else set()))
            self.assertEqual(set(second), set(first))
            self.assertEqual(set(state), {"observation", "suspended", "pending_request_id"})
            self.assertEqual(set(capabilities), {"capabilities"})
            if expect_observation:
                self.assertTrue(second["observation"]["observed"])
                self.assertIn("provenance", state["observation"]["metadata"])
            else:
                self.assertNotIn("provenance", state["observation"].get("metadata") or {})


class TestProvenanceInMemory(TempCase):
    def setUp(self):
        super().setUp()
        self.memory = WorldMemory(self.tmp / "worlds.sqlite3")
        self.source = fx.LiveSource(fx.world_scene(SPEC), CursorState(False, None))
        self.adapter = ScreenAdapter(self.source, PROFILE, fx.reader_config(PROFILE), burst_gap=0.002,
                                     session_prefix="scr-prov")

    def stored(self, **filters):
        facts = self.memory.query("screen.prov", "minecraft:overworld", kind="observation", **filters)
        return [fact["value"] for fact in facts]

    def test_provenance_is_stored_and_read_back_as_lists(self):
        observation = self.adapter.observe()
        provenance = observation.metadata["provenance"]
        self.assertTrue(provenance)
        self.assertTrue(all(0 <= confidence <= 1 for _, confidence in provenance.values()))
        self.memory.remember("screen.prov", observation, "screen")
        reread = WorldMemory(self.tmp / "worlds.sqlite3")  # nouvelle ouverture de la base
        facts = reread.query("screen.prov", "minecraft:overworld", kind="observation")
        stored = facts[0]["value"]["metadata"]["provenance"]
        self.assertEqual(stored, {name: [source, confidence] for name, (source, confidence) in provenance.items()})
        self.assertEqual(facts[0]["source"], "screen")

    def test_same_tick_registered_again_is_accepted_without_a_duplicate(self):
        observation = self.adapter.observe()
        self.memory.remember("screen.prov", observation, "screen")
        self.memory.remember("screen.prov", observation, "screen")
        self.assertEqual(len(self.stored(history=True)), 1)
        changed = dataclasses.replace(observation, metadata={
            **observation.metadata, "provenance": {**observation.metadata["provenance"], "yaw": ["config", 0.5]}})
        with self.assertRaises(Uncertain):
            self.memory.remember("screen.prov", changed, "screen")

    def test_tuples_and_lists_are_equivalent(self):
        observation = self.adapter.observe()
        as_lists = {name: list(entry) for name, entry in observation.metadata["provenance"].items()}
        again = dataclasses.replace(observation, metadata={**observation.metadata, "provenance": as_lists})
        self.memory.remember("screen.prov", observation, "screen")
        self.memory.remember("screen.prov", again, "screen")  # même contenu JSON : accepté
        self.assertEqual(len(self.stored(history=True)), 1)

    def test_malformed_or_non_finite_provenance_is_refused(self):
        observation = self.adapter.observe()
        for bad in ({"yaw": ["screen", float("nan")]}, {"yaw": ["screen", float("inf")]}, {"yaw": ["screen", 1.5]},
                    {"yaw": ["screen", -0.1]}, {"yaw": ["screen", True]}, {"yaw": ["screen"]}, {"yaw": "screen"},
                    {"yaw": [3, 0.5]}, {"": ["screen", 0.5]}, {3: ["screen", 0.5]}, [["yaw", ["screen", 0.5]]],
                    None, "screen"):
            record = dataclasses.replace(observation, metadata={**observation.metadata, "provenance": bad})
            with self.assertRaises(Uncertain, msg=repr(bad)):
                self.memory.remember("screen.prov", record, "screen")
        self.assertEqual(self.stored(history=True), [])

    def test_older_observations_without_provenance_are_still_read(self):
        observation = self.adapter.observe()
        metadata = {key: value for key, value in observation.metadata.items() if key != "provenance"}
        old = dataclasses.replace(observation, metadata=metadata)
        self.memory.remember("screen.prov", old, "screen")
        legacy = dataclasses.replace(observation, tick=observation.tick + 1, metadata=None)  # métadonnées absentes
        self.memory.remember("screen.prov", legacy, "screen")
        reopened = WorldMemory(self.tmp / "worlds.sqlite3")
        facts = reopened.query("screen.prov", "minecraft:overworld", kind="observation", history=True)
        self.assertEqual(len(facts), 2)
        self.assertTrue(all("provenance" not in (fact["value"]["metadata"] or {}) for fact in facts))
        # Un instantané ancien et un récent coexistent dans une même session sans erreur.
        self.memory.remember("screen.prov", dataclasses.replace(observation, tick=observation.tick + 2),
                             "screen")
        self.assertEqual(len(self.stored(history=True)), 3)


class TestObserveCommand(ObserverCase):
    """``scripts/mc.py observe`` : lecture seule, dépendances de plateforme simulées."""

    def setUp(self):
        super().setUp()
        self.cli = load_cli()
        self.args = Namespace(command="observe", config=self.tmp / "config.json", hwnd=None, wait=2.5)
        self.desktop = Mock(spec=[])  # tout accès (entrée, focus…) lèverait AttributeError
        self.target = {"hwnd": 1001, "pid": 4242, "title": "Fictif", "class_name": "GLFW30", "executable": "j.exe"}
        self.slept = []

    def run_observe(self, screen=None, *, reader_options=None, **options):
        screen = self.screen() if screen is None else screen
        options.setdefault("sleep", self.slept.append)
        options.setdefault("clock", self.clock)

        def build(hwnd, **kwargs):
            kwargs.pop("calibration_dir")
            if reader_options is not None:
                kwargs["reader_options"] = reader_options
            return self.build(kwargs.pop("screen"), **kwargs)

        return self.cli.observe_screen(self.args, screen, self.desktop, self.target, build=build,
                                       make_api=lambda desktop: self.api, make_layout=lambda hwnd: None, **options)

    def test_report_mask_and_context_are_printed_as_json_without_any_input(self):
        result = self.run_observe()
        text = json.dumps(result, indent=2, ensure_ascii=True, allow_nan=False)
        result = json.loads(text)
        self.assertEqual(self.slept, [2.5])
        self.assertEqual((result["version"], result["hwnd"], result["read_only"], result["inputs_sent"]),
                         (1, 1001, True, 0))
        self.assertEqual(result["report"]["interface"]["value"], "world")
        self.assertEqual(result["report"]["world"]["dimension"]["value"], "minecraft:overworld")
        self.assertEqual(result["engine"], {"accepted": True})
        self.assertEqual(result["capabilities"]["mode"], "actions")
        self.assertIn("open", result["capabilities"]["available"])
        self.assertEqual(result["context"]["menu_titles"]["standard"], ["Coffre", "Grand coffre"])
        self.assertEqual(result["context"]["profile"]["version"], "0.0")
        self.assertFalse(result["needs_parking"])
        self.assertGreaterEqual(self.api.captures, 2)
        self.assertEqual((self.instance / "options.txt").read_bytes(), self.options)

    def test_undeclared_version_and_closed_f3_are_reported_not_guessed(self):
        result = self.run_observe(self.screen(version=None))
        self.assertEqual(result["capabilities"]["mode"], "observe_only")
        self.assertEqual({entry["reason"] for entry in result["capabilities"]["removed"]}, {"unknown_format"})
        self.assertEqual(result["context"]["profile"]["reasons"], ["unknown_format"])
        self.api.fixture = fx.world_scene(SPEC, f3=False)
        closed = self.run_observe()
        self.assertEqual(closed["engine"]["accepted"], False)
        self.assertEqual(closed["engine"]["code"], "masked")
        self.assertEqual({entry["reason"] for entry in closed["capabilities"]["removed"]}, {"f3_closed"})

    def test_a_pause_menu_is_observed_but_refused_by_the_engine(self):
        self.api.fixture = fx.menu_scene(fx.pause_frame(), SPEC)
        self.api.cursor_value = (True, (640, 360))
        result = self.run_observe()
        self.assertEqual(result["report"]["interface"]["value"], "pause")
        self.assertEqual((result["engine"]["accepted"], result["engine"]["code"]), (False, "unsupported_interface"))
        self.assertEqual(result["capabilities"]["mode"], "observe_only")

    def test_one_shot_cli_does_not_invent_a_wake(self):
        self.api.fixture = fx.with_sky(self.api.fixture, "jour")
        result = self.run_observe(reader_options=reader_options(PROFILE, styles_only=True))
        self.assertEqual(result["engine"], {"accepted": True})
        for field in ("phase", "day_tick"):
            self.assertIsNone(result["report"]["world"][field]["value"])
        self.assertIn("indice visuel jour", result["report"]["world"]["phase"]["evidence"])
        self.assertIn("look", result["capabilities"]["available"])
        self.assertNotIn("sleep", result["capabilities"]["available"])
        self.assertEqual(result["inputs_sent"], 0)

    def test_game_not_in_the_foreground_or_emergency_stop_gives_an_error_and_no_capture(self):
        self.api.state["foreground"] = False
        with self.assertRaises((Uncertain, ControlError)):
            self.run_observe()
        self.api.state["foreground"] = True
        self.api.stop_message = "arrêt d'urgence"
        with self.assertRaises((Uncertain, ControlError)):
            self.run_observe()
        self.assertEqual(self.api.captures, 0)

    def test_screen_configuration_is_checked_before_any_window_access(self):
        path = write_config(self.tmp)
        self.args.config = path
        with self.assertRaises(ValueError):
            self.cli.observe_screen_config(self.args)  # pas de clé screen
        path = write_config(self.tmp, screen={"version": "0.0"})
        self.args.config = path
        with self.assertRaises(ValueError):
            self.cli.observe_screen_config(self.args)  # pas d'instance_dir
        path = write_config(self.tmp, screen={"instance_dir": str(self.instance)})
        self.args.config = path
        self.assertEqual(self.cli.observe_screen_config(self.args).instance_dir, str(self.instance))
        self.args.wait = 31
        with self.assertRaises(ValueError):
            self.cli.observe_screen_config(self.args)

    def test_cli_arguments_and_configuration_errors_do_not_touch_any_window(self):
        command = [sys.executable, str(ROOT / "scripts" / "mc.py"), "observe"]
        helped = subprocess.run([*command, "--help"], cwd=ROOT, capture_output=True, encoding="utf-8",
                                errors="replace", timeout=30)
        self.assertEqual(helped.returncode, 0)
        for option in ("--config", "--hwnd", "--wait"):
            self.assertIn(option, helped.stdout)
        missing = subprocess.run(command, cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace",
                                 timeout=30)
        self.assertEqual(missing.returncode, 2)  # --config est obligatoire
        config = write_config(self.tmp)  # sans clé screen : refus avant l'énumération des fenêtres
        refused = subprocess.run([*command, "--config", str(config)], cwd=ROOT, capture_output=True,
                                 encoding="utf-8", timeout=30)
        self.assertEqual((refused.returncode, refused.stdout), (1, ""))
        self.assertIn("screen", json.loads(refused.stderr)["error"])

    def test_existing_commands_keep_their_arguments(self):
        for command in ("status", "capture", "session", "json", "mcp", "memory", "demo"):
            helped = subprocess.run([sys.executable, str(ROOT / "scripts" / "mc.py"), command, "--help"], cwd=ROOT,
                                    capture_output=True, encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(helped.returncode, 0, command)


if __name__ == "__main__":
    unittest.main()
