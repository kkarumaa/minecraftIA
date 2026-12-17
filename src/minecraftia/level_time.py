"""Heure exacte du jeu lue dans ``level.dat`` d'un monde solo (lot E8.4, lecture seule, sans dépendance).

``level.dat`` est un fichier NBT compressé en gzip. Mesure 10.94 (vanilla 1.20.6 solo) : la mise en pause écrit le
fichier dans la seconde avec ``Data.DayTime`` exact, puis le temps reste figé sous le menu de pause. Ce module ne
fait que **lire** : un parcours NBT minimal et borné (pas de recherche d'octets), qui rend ``DayTime`` (et ``Time``
s'il existe) ou une ``LevelTimeError`` explicite. Une heure n'est jamais devinée : fichier absent, tronqué, non gzip,
sans ``Data.DayTime`` de type long ou au NBT incohérent, c'est une erreur.

``written_levels`` choisit, parmi les ``saves/<monde>/level.dat``, ceux dont l'écriture suit un instant donné (le
monde chargé est celui que la mise en pause vient d'écrire : aucun nom de monde n'est supposé).
"""

import os
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

from .state import Uncertain

MAX_COMPRESSED = 8 << 20  # octets : un level.dat réel fait quelques Ko
MAX_DECOMPRESSED = 32 << 20  # borne contre une bombe de décompression
MAX_DEPTH = 64
MAX_TAGS = 2_000_000  # étiquettes parcourues au plus
LEVEL_FILE = "level.dat"

_FIXED = {1: 1, 2: 2, 3: 4, 4: 8, 5: 4, 6: 8}  # octet, short, int, long, float, double
_END, _BYTE_ARRAY, _STRING, _LIST, _COMPOUND, _INT_ARRAY, _LONG_ARRAY, _LONG = 0, 7, 8, 9, 10, 11, 12, 4


class LevelTimeError(Uncertain):
    """``level.dat`` absent, illisible ou sans heure exploitable. ``code`` : ``missing``, ``unreadable``, ``truncated``,
    ``malformed``, ``no_time``."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class LevelTime:
    """``day_time`` : ``Data.DayTime`` (ticks, ne revient pas à zéro chaque jour) ; ``time`` : ``Data.Time`` (ticks
    écoulés depuis la création) ou ``None`` s'il manque ; ``mtime`` : date d'écriture du fichier (epoch) si lue."""

    day_time: int
    time: int | None = None
    mtime: float | None = None


class _Reader:
    def __init__(self, data):
        self.data, self.at, self.tags = data, 0, 0

    def take(self, count):
        if count < 0 or self.at + count > len(self.data):
            raise LevelTimeError("truncated", "level.dat tronqué : fin des données NBT atteinte trop tôt.")
        chunk = self.data[self.at:self.at + count]
        self.at += count
        return chunk

    def unpack(self, form):
        return struct.unpack(form, self.take(struct.calcsize(form)))[0]

    def name(self):
        return self.take(self.unpack(">H")).decode("utf-8", errors="replace")

    def skip_payload(self, kind, depth):
        self.tags += 1
        if self.tags > MAX_TAGS:
            raise LevelTimeError("malformed", "level.dat : trop d'étiquettes NBT.")
        if kind in _FIXED:
            self.take(_FIXED[kind])
        elif kind == _STRING:
            self.take(self.unpack(">H"))
        elif kind in (_BYTE_ARRAY, _INT_ARRAY, _LONG_ARRAY):
            size = {_BYTE_ARRAY: 1, _INT_ARRAY: 4, _LONG_ARRAY: 8}[kind]
            self.take(self._length() * size)
        elif kind == _LIST:
            inner, length = self.unpack(">B"), self._length()
            if inner == _END and length > 0:
                raise LevelTimeError("malformed", "level.dat : liste d'étiquettes de fin non vide.")
            if inner > _LONG_ARRAY:
                raise LevelTimeError("malformed", f"level.dat : type de liste inconnu ({inner}).")
            if inner in _FIXED:  # éléments de taille fixe : saut direct
                self.take(length * _FIXED[inner])
            else:
                for _ in range(length):
                    self.skip_payload(inner, depth + 1)
        elif kind == _COMPOUND:
            self.compound(depth + 1, None)
        else:
            raise LevelTimeError("malformed", f"level.dat : type d'étiquette inconnu ({kind}).")

    def _length(self):
        length = self.unpack(">i")
        if length < 0:
            raise LevelTimeError("malformed", "level.dat : longueur négative.")
        return length

    def compound(self, depth, wanted):
        """Parcourt un composé jusqu'à son étiquette de fin. ``wanted`` : ``{nom: long}`` (valeur rendue) ou
        ``{nom: {…}}`` (composé parcouru de même) ; tout le reste est sauté. Rend ``{nom: valeur}``."""
        if depth > MAX_DEPTH:
            raise LevelTimeError("malformed", "level.dat : imbrication NBT trop profonde.")
        found = {}
        while True:
            kind = self.unpack(">B")
            if kind == _END:
                return found
            name = self.name()
            want = None if wanted is None else wanted.get(name)
            if want is _LONG and kind == _LONG:
                self.tags += 1
                found[name] = self.unpack(">q")
            elif isinstance(want, dict) and kind == _COMPOUND:
                self.tags += 1
                found[name] = self.compound(depth + 1, want)
            else:  # entrée non demandée, ou de type inattendu (alors absente du résultat : « no_time »)
                self.skip_payload(kind, depth)


def _decompress(raw):
    if len(raw) > MAX_COMPRESSED:
        raise LevelTimeError("unreadable", "level.dat anormalement volumineux.")
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        data = inflater.decompress(raw, MAX_DECOMPRESSED + 1)
    except zlib.error as error:
        raise LevelTimeError("unreadable", f"level.dat n'est pas un fichier gzip valide ({error}).") from error
    if len(data) > MAX_DECOMPRESSED:
        raise LevelTimeError("unreadable", "level.dat décompressé anormalement volumineux.")
    if not inflater.eof:
        raise LevelTimeError("truncated", "level.dat tronqué : flux gzip incomplet.")
    return data


def parse_level_time(raw):
    """``LevelTime`` d'un contenu de ``level.dat`` (octets gzip). ``LevelTimeError`` pour toute irrégularité."""
    if not isinstance(raw, (bytes, bytearray)):
        raise LevelTimeError("unreadable", "level.dat : octets attendus.")
    reader = _Reader(_decompress(bytes(raw)))
    if reader.unpack(">B") != _COMPOUND:
        raise LevelTimeError("malformed", "level.dat : la racine NBT n'est pas un composé.")
    reader.name()
    root = reader.compound(1, {"Data": {"DayTime": _LONG, "Time": _LONG}})
    data = root.get("Data")
    if data is None:
        raise LevelTimeError("no_time", "level.dat : composé « Data » absent.")
    if "DayTime" not in data:
        raise LevelTimeError("no_time", "level.dat : « Data.DayTime » (long) absent.")
    return LevelTime(data["DayTime"], data.get("Time"))


def read_level_time(path):
    """Lit ``path`` (lecture seule) et rend ``LevelTime`` avec ``mtime`` ; ``LevelTimeError`` sinon."""
    path = Path(path)
    try:
        mtime = os.stat(path).st_mtime
        with open(path, "rb") as handle:
            raw = handle.read(MAX_COMPRESSED + 1)
    except FileNotFoundError as error:
        raise LevelTimeError("missing", "level.dat introuvable.") from error
    except OSError as error:
        raise LevelTimeError("unreadable", f"level.dat illisible ({type(error).__name__}).") from error
    reading = parse_level_time(raw)
    return LevelTime(reading.day_time, reading.time, mtime)


def written_levels(saves_dir, since):
    """Chemins des ``<saves_dir>/<monde>/level.dat`` dont la date d'écriture est ``>= since`` (epoch), triés. Lecture
    seule : aucun fichier n'est ouvert. Dossier absent ou illisible : liste vide."""
    found = []
    try:
        with os.scandir(saves_dir) as entries:
            for entry in entries:
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    candidate = Path(entry.path) / LEVEL_FILE
                    if candidate.is_file() and os.stat(candidate).st_mtime >= since:
                        found.append(candidate)
                except OSError:
                    continue
    except OSError:
        return []
    return sorted(found)


__all__ = ["LEVEL_FILE", "LevelTime", "LevelTimeError", "parse_level_time", "read_level_time", "written_levels"]
