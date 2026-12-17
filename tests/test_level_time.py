"""Lecteur de ``level.dat`` (``minecraftia.level_time``) et base ``level_dat`` de ``DayClock.adopt_exact`` : fichiers
NBT fabriqués dans le test (valide, tronqué, sans ``DayTime``, non gzip), choix du fichier écrit depuis un instant,
marges de la base. Simulation seulement : aucun monde réel n'est lu."""

import gzip
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.day_clock import DayClock
from minecraftia.level_time import (
    MAX_DEPTH,
    LevelTimeError,
    parse_level_time,
    read_level_time,
    written_levels,
)
from minecraftia.state import Uncertain


def _name(text):
    raw = text.encode("utf-8")
    return struct.pack(">H", len(raw)) + raw


def tag_long(name, value):
    return b"\x04" + _name(name) + struct.pack(">q", value)


def tag_int(name, value):
    return b"\x03" + _name(name) + struct.pack(">i", value)


def tag_string(name, value):
    return b"\x08" + _name(name) + _name(value)


def tag_compound(name, *children):
    return b"\x0a" + _name(name) + b"".join(children) + b"\x00"


def tag_long_list(name, values):
    return b"\x09" + _name(name) + b"\x04" + struct.pack(">i", len(values)) + b"".join(
        struct.pack(">q", value) for value in values)


def tag_compound_list(name, count):
    return b"\x09" + _name(name) + b"\x0a" + struct.pack(">i", count) + b"".join(
        tag_int("x", index) + b"\x00" for index in range(count))


def tag_byte_array(name, size):
    return b"\x07" + _name(name) + struct.pack(">i", size) + bytes(size)


def level_bytes(day_time=5079, time_=123456, *, extra=()):
    """Contenu gzip d'un ``level.dat`` : racine anonyme, ``Data`` avec bruit avant et après les deux compteurs."""
    data = tag_compound("Data", tag_string("LevelName", "Monde"), tag_byte_array("Blob", 100),
                        tag_long("Time", time_), tag_compound_list("Players", 2), tag_long("DayTime", day_time),
                        tag_long_list("Seeds", [1, 2, 3]), *extra)
    return gzip.compress(b"\x0a" + _name("") + data + b"\x00")


def write_level(folder, world, raw, *, mtime=None):
    path = Path(folder) / "saves" / world / "level.dat"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


class TestParse(unittest.TestCase):
    def test_a_valid_file_gives_day_time_and_time(self):
        reading = parse_level_time(level_bytes(5079, 123456))
        self.assertEqual((reading.day_time, reading.time), (5079, 123456))

    def test_day_time_beyond_32_bits_and_a_missing_time(self):
        data = tag_compound("Data", tag_long("DayTime", 2 ** 40 + 7))
        reading = parse_level_time(gzip.compress(b"\x0a" + _name("") + data + b"\x00"))
        self.assertEqual((reading.day_time, reading.time), (2 ** 40 + 7, None))

    def test_a_truncated_file_is_an_explicit_error(self):
        raw = level_bytes()
        for cut in (len(raw) - 1, len(raw) // 2, 12):
            with self.assertRaises(LevelTimeError) as caught:
                parse_level_time(raw[:cut])
            self.assertIn(caught.exception.code, ("truncated", "unreadable"))

    def test_truncated_nbt_inside_a_valid_gzip_is_an_error(self):
        whole = b"\x0a" + _name("") + tag_compound("Data", tag_long("DayTime", 9)) + b"\x00"
        with self.assertRaises(LevelTimeError) as caught:
            parse_level_time(gzip.compress(whole[:-4]))
        self.assertEqual(caught.exception.code, "truncated")

    def test_a_file_without_day_time_is_an_error_never_a_guess(self):
        data = tag_compound("Data", tag_long("Time", 5))
        with self.assertRaises(LevelTimeError) as caught:
            parse_level_time(gzip.compress(b"\x0a" + _name("") + data + b"\x00"))
        self.assertEqual(caught.exception.code, "no_time")
        with self.assertRaises(LevelTimeError) as caught:  # DayTime d'un autre type : absent
            parse_level_time(gzip.compress(b"\x0a" + _name("") + tag_compound("Data", tag_int("DayTime", 5)) + b"\x00"))
        self.assertEqual(caught.exception.code, "no_time")
        with self.assertRaises(LevelTimeError):  # pas de composé Data
            parse_level_time(gzip.compress(b"\x0a" + _name("") + tag_long("DayTime", 5) + b"\x00"))

    def test_a_decoy_day_time_outside_data_is_ignored(self):
        data = tag_compound("Other", tag_long("DayTime", 77)) + tag_compound("Data", tag_long("DayTime", 8))
        reading = parse_level_time(gzip.compress(b"\x0a" + _name("") + data + b"\x00"))
        self.assertEqual(reading.day_time, 8)

    def test_not_gzip_is_an_error(self):
        for raw in (b"", b"not gzip at all", b"\x0a\x00\x00" + b"\x00" * 20):
            with self.assertRaises(LevelTimeError) as caught:
                parse_level_time(raw)
            self.assertIn(caught.exception.code, ("unreadable", "truncated"))

    def test_a_non_compound_root_and_unknown_tags_are_errors(self):
        with self.assertRaises(LevelTimeError):
            parse_level_time(gzip.compress(b"\x04" + _name("") + struct.pack(">q", 1)))
        bad = b"\x0a" + _name("") + tag_compound("Data", b"\x63" + _name("x")) + b"\x00"
        with self.assertRaises(LevelTimeError):
            parse_level_time(gzip.compress(bad))

    def test_nesting_is_bounded(self):
        body = tag_long("DayTime", 1)
        for _ in range(MAX_DEPTH + 5):
            body = tag_compound("n", body)
        with self.assertRaises(LevelTimeError) as caught:
            parse_level_time(gzip.compress(b"\x0a" + _name("") + tag_compound("Data", body) + b"\x00"))
        self.assertEqual(caught.exception.code, "malformed")

    def test_it_is_an_uncertain_error(self):
        with self.assertRaises(Uncertain):
            parse_level_time(b"x")


class TestFiles(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)

    def test_read_level_time_reports_the_modification_time(self):
        path = write_level(self.root, "A", level_bytes(9368), mtime=1234.5)
        reading = read_level_time(path)
        self.assertEqual((reading.day_time, reading.mtime), (9368, 1234.5))

    def test_a_missing_or_unreadable_file_is_an_explicit_error(self):
        with self.assertRaises(LevelTimeError) as caught:
            read_level_time(self.root / "saves" / "none" / "level.dat")
        self.assertEqual(caught.exception.code, "missing")
        path = write_level(self.root, "A", b"junk")
        with self.assertRaises(LevelTimeError):
            read_level_time(path)

    def test_the_reader_never_writes(self):
        path = write_level(self.root, "A", level_bytes(), mtime=1000.0)
        before = (path.read_bytes(), os.stat(path).st_mtime)
        read_level_time(path)
        self.assertEqual((path.read_bytes(), os.stat(path).st_mtime), before)

    def test_only_levels_written_since_the_instant_are_candidates(self):
        saves = self.root / "saves"
        a = write_level(self.root, "A", level_bytes(), mtime=1000.0)
        write_level(self.root, "B", level_bytes(), mtime=900.0)
        self.assertEqual(written_levels(saves, 950.0), [a])  # un seul
        self.assertEqual(written_levels(saves, 1000.0), [a])  # égalité : écrit à l'instant même
        self.assertEqual(written_levels(saves, 1000.1), [])  # aucun
        self.assertEqual(len(written_levels(saves, 0.0)), 2)  # plusieurs

    def test_a_missing_saves_folder_or_stray_files_give_no_candidate(self):
        self.assertEqual(written_levels(self.root / "absent", 0.0), [])
        (self.root / "saves").mkdir()
        (self.root / "saves" / "level.dat").write_bytes(b"x")  # fichier à la racine : pas un monde
        (self.root / "saves" / "Vide").mkdir()
        self.assertEqual(written_levels(self.root / "saves", 0.0), [])


class TestAdoptExact(unittest.TestCase):
    def clock(self, mode=True):
        return DayClock(pause_stops_time=mode)

    def test_it_requires_a_proven_solo(self):
        for mode in (None, False):
            with self.assertRaises(Uncertain):
                self.clock(mode).adopt_exact(5000, at=10.0, session_id="s", below=2, above=8)

    def test_the_base_is_exact_with_its_margin_and_origin(self):
        clock = self.clock()
        estimate = clock.adopt_exact(1_632_000 + 5079, at=10.0, session_id="s", below=2, above=8)
        self.assertTrue(estimate.known)
        self.assertEqual(estimate.origin, "level_dat")
        self.assertEqual((estimate.low, estimate.high), (5077, 5087))
        self.assertEqual(estimate.tick, 5082)
        self.assertEqual(estimate.night(), False)

    def test_time_is_frozen_while_the_pause_stays_read_then_widens(self):
        clock = self.clock()
        clock.adopt_exact(5000, at=10.0, session_id="s", below=2, above=2)
        later = clock.estimate(15.0)  # lecture suivante non observée : de 0 à 20 x 5 s
        self.assertEqual((later.low, later.high), (4998, 5002 + 100))

    def test_invalid_values_are_refused(self):
        clock = self.clock()
        for kwargs in ({"day_time": -1}, {"day_time": 5.0}, {"below": -1}, {"above": float("nan")},
                       {"session_id": ""}, {"below": 5000, "above": 5000}):
            values = {"day_time": 5000, "at": 1.0, "session_id": "s", "below": 1, "above": 1, **kwargs}
            with self.assertRaises(Uncertain):
                clock.adopt_exact(values.pop("day_time"), **values)
        self.assertFalse(clock.estimate(1.0).known)

    def test_the_base_is_kept_in_the_world_memory(self):
        saved = []

        class Store:
            def load(self):
                return None

            def save(self, record):
                saved.append(record)

            def clear(self):
                pass

        clock = DayClock(pause_stops_time=True, store=Store(), wall=lambda: 1000.0)
        clock.adopt_exact(5000, at=10.0, session_id="s", below=2, above=6)
        self.assertEqual([(record["origin"], record["low"], record["high"], record["mode"]) for record in saved],
                         [("level_dat", 4998, 5006, "solo")])


if __name__ == "__main__":
    unittest.main()
