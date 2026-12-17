"""Heure du jeu gardée dans la mémoire du monde (E8.4) : écriture bornée, reprise élargie, refus honnêtes, migration.

Résultats **en simulation** : lectures fictives, mémoire SQLite temporaire, horloge murale simulée. Aucune fenêtre."""

import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from minecraftia import memory as memory_module
from minecraftia.day_clock import SAVE_INTERVAL, DayClock
from minecraftia.manager import ManagedSession
from minecraftia.memory import WorldMemory
from minecraftia.screen_observation import Interface
from minecraftia.state import Uncertain
from test_day_clock import read

WORLD = "screen.alpha"


class Wall:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


class Setup(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "worlds.sqlite3"
        self.wall = Wall()
        self.memory = WorldMemory(self.path)

    def clock(self, world=WORLD, **options):
        options.setdefault("pause_stops_time", True)
        clock = DayClock(wall=self.wall, **options)
        clock.attach(self.memory.day_clock_store(world))
        return clock

    def anchored(self, tick=3000, seconds=2.0, **options):
        """Un processus qui a observé un réveil puis joué ``seconds`` s ; rend l'horloge."""
        clock = self.clock(**options)
        clock.update(read(0.0, tick=tick))
        for step in range(1, int(seconds * 2) + 1):
            self.wall.now += 0.5
            clock.update(read(step * 0.5, tick=None))
        return clock

    def later(self, seconds, **options):
        """Un nouveau processus ``seconds`` s plus tard (horloge des lectures repartie de zéro)."""
        self.wall.now += seconds
        return self.clock(**options)


class TestWrites(Setup):
    def test_the_estimate_is_written_when_known_and_at_most_once_per_interval(self):
        clock = self.anchored(seconds=2.0)
        record = self.memory.load_day_clock(WORLD)
        self.assertEqual((record["mode"], record["origin"]), ("solo", "wake"))
        self.assertLessEqual(record["low"], record["high"])
        first = record["observed_unix"]
        for step in range(5, 20):  # 7 s de lectures de plus : aucune nouvelle écriture
            self.wall.now += 0.5
            clock.update(read(step * 0.5, tick=None))
        self.assertEqual(self.memory.load_day_clock(WORLD)["observed_unix"], first)
        self.wall.now += SAVE_INTERVAL
        clock.update(read(30.0, tick=None))
        self.assertGreater(self.memory.load_day_clock(WORLD)["observed_unix"], first)

    def test_nothing_is_written_without_a_base_and_a_change_of_state_writes_at_once(self):
        clock = self.clock()
        clock.update(read(0.0, tick=None))
        self.assertIsNone(self.memory.load_day_clock(WORLD))
        clock.update(read(0.5, tick=3000))
        self.assertEqual(self.memory.load_day_clock(WORLD)["origin"], "wake")
        self.wall.now += 1
        clock.update(read(1.0, tick=None, session="s"))
        before = self.memory.load_day_clock(WORLD)["observed_unix"]
        clock.pause_stops_time = False  # le mode change : écriture immédiate
        self.wall.now += 1
        clock.update(read(1.5, tick=None))
        self.assertEqual(self.memory.load_day_clock(WORLD)["mode"], "serveur")
        self.assertGreater(self.memory.load_day_clock(WORLD)["observed_unix"], before)

    def test_a_failing_memory_never_breaks_the_reading(self):
        class Broken:
            def load(self, *args):
                raise Uncertain("indisponible")

            save = clear = load

        clock = DayClock(wall=self.wall, store=Broken())
        clock.update(read(0.0, tick=3000))
        self.assertTrue(clock.estimate(0.0).known)
        self.assertIn("indisponible", clock.store_error)

    def test_the_stored_base_is_forgotten_when_the_clock_abandons_it(self):
        clock = self.anchored(tick=3000)
        self.assertIsNotNone(self.memory.load_day_clock(WORLD))
        clock.update(read(2.0, Interface.BED))
        self.assertIsNone(self.memory.load_day_clock(WORLD))


class TestRestore(Setup):
    def test_a_new_process_restores_the_interval_widened_by_the_wall_time(self):
        self.anchored(tick=3000, seconds=2.0)
        saved = self.memory.load_day_clock(WORLD)
        clock = self.later(10)
        estimate = clock.estimate(0.0)
        self.assertTrue(estimate.known)
        self.assertEqual(estimate.origin, "restored")
        self.assertEqual(estimate.low, saved["low"])
        self.assertAlmostEqual(estimate.high, saved["high"] + 12 * 20, delta=1)  # écoulé depuis l'écriture
        self.assertIn("reprise de la mémoire du monde", estimate.reason)
        self.assertIn("s écoulées", estimate.reason)
        self.assertEqual(estimate.to_dict()["origin"], "restored")

    def test_the_first_read_restores_and_keeps_the_origin_until_a_wake_replaces_it(self):
        self.anchored(tick=3000)
        clock = self.later(5)
        clock.update(read(0.0, tick=None))
        self.assertEqual(clock.estimate(0.0).origin, "restored")
        clock.update(read(0.5, tick=200))  # un réveil observé : base plus sûre
        estimate = clock.estimate(0.5)
        self.assertEqual(estimate.origin, "wake")
        self.assertEqual(estimate.tick, 200)
        self.assertEqual(self.memory.load_day_clock(WORLD)["origin"], "wake")

    def test_too_old_means_unknown_with_the_reason(self):
        self.anchored(tick=3000)
        clock = self.later(600)
        estimate = clock.estimate(0.0)
        self.assertFalse(estimate.known)
        self.assertIn("trop ancienne", estimate.reason)
        self.assertIn("recaler", estimate.reason)

    def test_a_wall_clock_going_back_restores_nothing(self):
        self.anchored(tick=3000)
        clock = self.later(-30)
        estimate = clock.estimate(0.0)
        self.assertFalse(estimate.known)
        self.assertIn("reculée", estimate.reason)

    def test_another_world_restores_nothing_and_keeps_the_generic_reason(self):
        self.anchored(tick=3000)
        clock = self.later(2, world="screen.beta")
        estimate = clock.estimate(0.0)
        self.assertFalse(estimate.known)
        self.assertIn("aucun réveil", estimate.reason)

    def test_a_contradicting_sky_drops_the_restored_base_and_the_stored_line(self):
        self.anchored(tick=3000)  # plein jour
        clock = self.later(2)
        clock.update(read(0.0, tick=None, visual="nuit"))
        estimate = clock.estimate(0.0)
        self.assertFalse(estimate.known)
        self.assertIn("désaccord", estimate.reason)
        self.assertIsNone(self.memory.load_day_clock(WORLD))

    def test_the_bed_screen_drops_a_restored_base(self):
        self.anchored(tick=13500)
        clock = self.later(2)
        clock.update(read(0.0, Interface.BED))
        self.assertFalse(clock.estimate(0.0).known)

    def test_solo_and_server_do_not_mix_while_unknown_mode_accepts_both(self):
        self.anchored(tick=3000, pause_stops_time=True)
        self.assertFalse(self.later(2, pause_stops_time=False).estimate(0.0).known)
        self.assertTrue(self.later(0, pause_stops_time=None).estimate(0.0).known)
        self.assertTrue(self.later(0, pause_stops_time=True).estimate(0.0).known)

    def test_an_unreadable_record_is_refused_with_a_reason(self):
        self.anchored(tick=3000)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE day_clock SET low = 9000, high = 100")
        estimate = self.later(1).estimate(0.0)
        self.assertFalse(estimate.known)
        self.assertIn("illisible", estimate.reason)

    def test_the_restored_time_follows_the_night_planning_without_claiming_more(self):
        self.anchored(tick=12000, seconds=1.0)
        estimate = self.later(5).estimate(0.0)
        self.assertTrue(estimate.known)
        self.assertIsNone(estimate.night())  # intervalle à cheval : « peut-être », jamais « certain »


class TestMigration(unittest.TestCase):
    def test_an_older_memory_without_the_table_opens_reads_and_upgrades_additively(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "old.sqlite3"
            with closing(sqlite3.connect(path)) as db, db:  # schéma antérieur (version 4), sans day_clock
                for statement in memory_module._SCHEMA:
                    db.execute(statement)
                db.execute(memory_module._CRITERIA_SCHEMA)
                db.execute(memory_module._TERRAIN_SCHEMA)
                db.execute("INSERT INTO missions VALUES ('w', 'overworld', 'm1', '{}', 1.0)")
                db.execute("PRAGMA user_version = 4")
            with closing(sqlite3.connect(path)) as db:
                self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name = 'day_clock'").fetchone())
            memory = WorldMemory(path)
            self.assertIsNone(memory.load_day_clock("w"))  # lisible sans la table
            self.assertEqual(memory.clear_day_clock("w"), 0)
            memory.save_day_clock("w", {"low": 1, "high": 5, "observed_unix": 10.0, "mode": "solo", "origin": "wake"})
            self.assertEqual(memory.load_day_clock("w")["high"], 5.0)
            memory.save_day_clock("w", {"low": 2, "high": 6, "observed_unix": 11.0, "mode": "solo", "origin": "wake"})
            self.assertEqual(memory.load_day_clock("w")["low"], 2.0)
            with closing(sqlite3.connect(path)) as raw:
                self.assertEqual(raw.execute("PRAGMA user_version").fetchone()[0], 4)  # version inchangée
                self.assertEqual(raw.execute("SELECT mission_id FROM missions").fetchone()[0], "m1")
            WorldMemory(path)  # rouvrir une base déjà mise à niveau

    def test_invalid_records_are_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            memory = WorldMemory(Path(folder) / "m.sqlite3")
            for record in ({}, {"low": 5, "high": 1, "observed_unix": 1, "mode": "solo", "origin": "wake"},
                           {"low": float("nan"), "high": 1, "observed_unix": 1, "mode": "solo", "origin": "wake"}):
                with self.assertRaises(Uncertain):
                    memory.save_day_clock("w", record)


class TestWiring(unittest.TestCase):
    def test_a_managed_session_attaches_the_world_memory_to_a_backend_with_a_clock(self):
        attached = []
        backend = SimpleNamespace(attach_day_memory=attached.append)
        engine = SimpleNamespace(backend=backend, config=SimpleNamespace(dimension="overworld"))
        with tempfile.TemporaryDirectory() as folder:
            memory = WorldMemory(Path(folder) / "m.sqlite3")
            try:
                ManagedSession(engine, memory, "alpha", "screen")
            except Exception:  # noqa: BLE001 - seul le branchement compte ici ; le reste de la session est testé ailleurs
                pass
            self.assertEqual(len(attached), 1)
            self.assertEqual(attached[0].world_id, "screen.alpha")


if __name__ == "__main__":
    unittest.main()
