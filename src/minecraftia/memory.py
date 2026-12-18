"""Local planning evidence and a durable journal for mutation requests."""

import json
import math
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .engine import Observation, counts
from .state import MissionIdConflict, Uncertain

_SCHEMA = (
    """CREATE TABLE sessions (
        session_id TEXT PRIMARY KEY, world_id TEXT NOT NULL, dimension TEXT NOT NULL,
        source TEXT NOT NULL
    )""",
    """CREATE TABLE snapshots (
        snapshot_id INTEGER PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(session_id), tick INTEGER NOT NULL,
        captured_unix REAL NOT NULL, observation TEXT NOT NULL,
        UNIQUE (session_id, tick)
    )""",
    """CREATE TABLE facts (
        snapshot_id INTEGER NOT NULL REFERENCES snapshots(snapshot_id),
        kind TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
        PRIMARY KEY (snapshot_id, kind, key)
    )""",
    "CREATE INDEX session_scope ON sessions(world_id, dimension)",
    """CREATE TABLE requests (
        sequence INTEGER PRIMARY KEY,
        world_id TEXT NOT NULL, dimension TEXT NOT NULL,
        request_id TEXT NOT NULL, session_id TEXT NOT NULL, mission_id TEXT,
        request TEXT NOT NULL, status TEXT NOT NULL, result TEXT, prepared TEXT,
        started_at REAL NOT NULL, updated_at REAL NOT NULL,
        UNIQUE (world_id, dimension, request_id)
    )""",
    """CREATE INDEX mission_requests ON requests(world_id, dimension, mission_id, sequence)""",
    """CREATE UNIQUE INDEX one_unresolved_per_scope ON requests(world_id, dimension)
         WHERE status IN ('pending', 'uncertain')""",
    """CREATE TABLE missions (
        world_id TEXT NOT NULL, dimension TEXT NOT NULL, mission_id TEXT NOT NULL,
        mission TEXT NOT NULL, created_at REAL NOT NULL,
        PRIMARY KEY (world_id, dimension, mission_id)
    )""",
)

_UNSET = object()
# Sous-missions asynchrones (E8.5 lot 2) : lignes de la table ``requests`` existante, sans changement de schéma ni de
# ``user_version``. ``in_progress`` n'entre pas dans l'index des requêtes non résolues (``pending``, ``uncertain``) :
# les
# pas de la sous-mission (``<request_id>#<n>``) y restent seuls. Un but non prouvé s'enregistre ``unverified`` (et non
# ``uncertain``) pour ne pas occuper l'index une seconde fois.
SUB_MISSION_FINAL = ("succeeded", "blocked", "cancelled", "unverified", "interrupted")
SUB_MISSION_STATES = ("in_progress", *SUB_MISSION_FINAL)
_CRITERIA_SCHEMA = """CREATE TABLE mission_criteria (
    world_id TEXT NOT NULL, dimension TEXT NOT NULL, mission_id TEXT NOT NULL,
    revision INTEGER NOT NULL, criteria TEXT NOT NULL, verification TEXT,
    PRIMARY KEY (world_id, dimension, mission_id, revision),
    FOREIGN KEY (world_id, dimension, mission_id) REFERENCES missions(world_id,dimension,mission_id)
)"""


# Carte du terrain (docs/deplacement.md, N1) : version 4. Migration **paresseuse** : une mémoire en version 3 reste
# inchangée tant qu'aucune case de terrain n'est enregistrée ; le premier enregistrement crée la table et passe en 4.
_TERRAIN_SCHEMA = """CREATE TABLE terrain (
    world_id TEXT NOT NULL, dimension TEXT NOT NULL,
    x INTEGER NOT NULL, y INTEGER NOT NULL, z INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('solid', 'empty')), block TEXT,
    observed_unix REAL NOT NULL, source TEXT NOT NULL,
    confirmations INTEGER NOT NULL, contradictions INTEGER NOT NULL,
    PRIMARY KEY (world_id, dimension, x, y, z)
)"""
MAX_TERRAIN_CELLS = 200_000

# Heure du jeu gardée par monde (docs/fabrication-cuisson.md, E8.4) : une seule ligne par monde, table créée au premier
# enregistrement (``IF NOT EXISTS``), **sans changement de ``user_version``** : une mémoire existante s'ouvre telle
# quelle, l'ancien code ignore la table. Planification seulement : jamais une preuve pour une action.
_DAY_CLOCK_SCHEMA = """CREATE TABLE IF NOT EXISTS day_clock (
    world_id TEXT PRIMARY KEY,
    low REAL NOT NULL, high REAL NOT NULL, observed_unix REAL NOT NULL,
    mode TEXT NOT NULL, origin TEXT NOT NULL, session_id TEXT
)"""

# Temps de cassage mesurés (docs/monde-casser.md C6) : une ligne par (monde, version, bloc, objet tenu), mesures
# récentes bornées en JSON. Même régime que ``day_clock`` : table créée à la première écriture, ``user_version``
# inchangée. Planification seulement : le temps borne et prévoit, il ne prouve rien.
_BREAK_TIMES_SCHEMA = """CREATE TABLE IF NOT EXISTS break_times (
    world_id TEXT NOT NULL, version TEXT NOT NULL, block_id TEXT NOT NULL, held_item_id TEXT NOT NULL,
    samples TEXT NOT NULL, median REAL NOT NULL, updated_unix REAL NOT NULL, no_progress REAL,
    PRIMARY KEY (world_id, version, block_id, held_item_id)
)"""
MAX_BREAK_SAMPLES = 20

# Objet obtenu appris (docs/monde-casser.md, QB3b) : une ligne par (monde, version, bloc, objet tenu). Table à part de
# ``break_times`` (autre nature : un gain prouvé ou un compteur de « rien », pas des durées) ; créée à la première
# écriture, ``user_version`` inchangée, données existantes intactes. Planification seulement.
_DROP_OUTCOMES_SCHEMA = """CREATE TABLE IF NOT EXISTS drop_outcomes (
    world_id TEXT NOT NULL, version TEXT NOT NULL, block_id TEXT NOT NULL, held_item_id TEXT NOT NULL,
    obtained TEXT, nothing_count INTEGER NOT NULL, updated_unix REAL NOT NULL,
    PRIMARY KEY (world_id, version, block_id, held_item_id)
)"""

# Carte des blocs prouvés (docs/monde-construire.md, B1–B4) : un fait par case, distinct de la carte du terrain. Même
# régime que ``day_clock`` : table créée à la première écriture, ``user_version`` inchangée, données existantes
# intactes. Les faits d'une autre session ne prouvent rien (B5) : ils servent à planifier.
_BLOCK_FACTS_SCHEMA = """CREATE TABLE IF NOT EXISTS block_facts (
    world_id TEXT NOT NULL, dimension TEXT NOT NULL,
    x INTEGER NOT NULL, y INTEGER NOT NULL, z INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('solid', 'empty')), block TEXT,
    proof TEXT NOT NULL, source TEXT NOT NULL, session_id TEXT NOT NULL, request_id TEXT,
    observed_unix REAL NOT NULL, confirmations INTEGER NOT NULL, contradictions INTEGER NOT NULL,
    invalidated INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (world_id, dimension, x, y, z)
)"""
# QV1 (2026-12-18) : colonne ``invalidated`` ajoutée à une table créée avant elle, à la première écriture (ajout
# seulement, ``user_version`` inchangée ; une ligne d'avant se lit non invalidée).
_BLOCK_FACTS_INVALIDATED = "ALTER TABLE block_facts ADD COLUMN invalidated INTEGER NOT NULL DEFAULT 0"
MAX_BLOCK_FACTS = 200_000


def _identifier(value, label):
    if (not isinstance(value, str) or not 1 <= len(value) <= 128 or value.strip() != value
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise Uncertain(f"Identifiant de mémoire invalide : {label}.")
    return value


def _scope(world_id, dimension):
    return _identifier(world_id, "monde"), _identifier(dimension, "dimension")


def _json(value):
    try:
        return json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False)
    except (ValueError, TypeError, RecursionError) as exc:
        raise Uncertain("Données de mémoire non sérialisables en JSON.") from exc


def _required_object(value):
    if not isinstance(value, dict):
        raise Uncertain("Un objet JSON est nécessaire dans le journal.")
    return _json(value)


def _block_key(block):
    if (not isinstance(block, (tuple, list)) or len(block) != 3
            or not all(type(coord) is int for coord in block)):
        raise Uncertain("Coordonnées de bloc invalides pour la mémoire.")
    return ",".join(str(coord) for coord in block)


def _inventory(owner, slots, block=None):
    return {"owner": owner, "block": block, "status": "observed",
            "items": counts(slots), "slots": slots}


def _check_provenance(metadata):
    """``metadata.provenance`` (ajout additif, absent des anciens instantanés) : ``{champ: [source, confiance]}``,
    confiances finies entre 0 et 1. Une provenance mal formée est refusée plutôt que stockée."""
    if not isinstance(metadata, dict) or "provenance" not in metadata:
        return
    provenance = metadata["provenance"]
    if not isinstance(provenance, dict) or len(provenance) > 256:
        raise Uncertain("Provenance de l’observation invalide pour la mémoire.")
    for name, entry in provenance.items():
        if (not isinstance(name, str) or not name or not isinstance(entry, (list, tuple)) or len(entry) != 2
                or not isinstance(entry[0], str) or not entry[0]
                or type(entry[1]) not in (int, float) or not math.isfinite(entry[1]) or not 0 <= entry[1] <= 1):
            raise Uncertain("Provenance de l’observation invalide pour la mémoire.")


def _facts(observation, payload):
    reading = observation.reading
    records = {("observation", observation.session_id): payload}
    if reading.target is not None and observation.target_type is not None:
        position = _block_key(reading.target)
        records["place", position] = _json({
            "block": reading.target, "type": observation.target_type, "evidence": "target",
        })
        if observation.target_type != "chest":
            records["inventory", f"chest:{position}"] = _json({
                "owner": "chest", "block": reading.target, "status": "invalidated",
                "observed_block_type": observation.target_type,
            })
    if observation.open_chest is not None:
        if reading.screen != "coffre":
            raise Uncertain("Le coffre observé ne correspond pas à l’écran.")
        position = _block_key(observation.open_chest)
        records["place", position] = _json({
            "block": observation.open_chest, "type": "chest", "evidence": "opened",
        })
        if observation.chest_slots is not None:
            records["inventory", f"chest:{position}"] = _json(
                _inventory("chest", observation.chest_slots, observation.open_chest)
            )
    if observation.player_slots is not None:
        records["inventory", f"player:{observation.session_id}"] = _json(
            _inventory("player", observation.player_slots)
        )
    return [(kind, key, value) for (kind, key), value in records.items()]


def _request_record(row):
    if row is None:
        return None
    fields = ("request_id", "session_id", "status", "started_at", "updated_at")
    return {**{field: row[field] for field in fields},
            "request": json.loads(row["request"]),
            "prepared": None if row["prepared"] is None else json.loads(row["prepared"]),
            "result": None if row["result"] is None else json.loads(row["result"])}


ABSENT = object()  # argument omis (``set_transfer`` : ne pas toucher au champ)


def _initial_mission(stored):
    """Mission telle qu'elle a été créée : ``initial_transfer`` et ``initial_night`` (gardés lors d'un changement de
    plan ; ``initial_night`` nul = pas de préférence à la création) reprennent leur place."""
    initial = dict(stored)
    if "initial_transfer" in initial:
        initial["transfer"] = initial.pop("initial_transfer")
    if "initial_night" in initial:
        night = initial.pop("initial_night")
        if night is None:
            initial.pop("night", None)
        else:
            initial["night"] = night
    return initial


def _mission_record(row):
    if row is None:
        return None
    mission = json.loads(row["mission"])
    mission.pop("initial_transfer", None)
    mission.pop("initial_night", None)  # ``night`` absent des missions d'avant : la clé reste absente
    return {"mission_id": row["mission_id"], "mission": mission, "created_at": row["created_at"]}


def _mission_conflict(mission_id, existing, requested, created_at):
    """Erreur ``mission_id_conflict`` : nomme les champs qui diffèrent, la date de création et l'objectif existant."""
    fields = [field for field in ("objective", "transfer", "night") if existing.get(field) != requested.get(field)]
    objective = existing.get("objective")
    objective = objective if isinstance(objective, str) else ""
    shortened = objective if len(objective) <= 80 else objective[:79] + "…"
    created = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(created_at))
    return MissionIdConflict(
        f"Identifiant de mission « {mission_id} » déjà utilisé avec un contenu différent "
        f"(champs différents : {', '.join(fields) or 'inconnus'}). Mission existante créée le {created}, "
        f"objectif : « {shortened} ». Choisir un autre mission_id, ou relire la mission existante.")


def _request(db, scope, request_id):
    return db.execute(
        "SELECT * FROM requests WHERE world_id = ? AND dimension = ? AND request_id = ?",
        (*scope, request_id),
    ).fetchone()


def _mission(db, scope, mission_id):
    return db.execute(
        "SELECT * FROM missions WHERE world_id = ? AND dimension = ? AND mission_id = ?",
        (*scope, mission_id),
    ).fetchone()


def _pending(db, scope):
    return db.execute(
        """SELECT * FROM requests WHERE world_id = ? AND dimension = ?
           AND status IN ('pending', 'uncertain')""",
        scope,
    ).fetchone()


def _criteria(db, scope, mission_id):
    row = db.execute(
        """SELECT revision, criteria, verification FROM mission_criteria
           WHERE world_id = ? AND dimension = ? AND mission_id = ?
           ORDER BY revision DESC LIMIT 1""", (*scope, mission_id),
    ).fetchone()
    if row is None:
        return {"revision": 0, "criteria": [], "verification": None}
    return {"revision": row["revision"], "criteria": json.loads(row["criteria"]),
            "verification": json.loads(row["verification"]) if row["verification"] else None}


def _limit(value):
    if type(value) is not int or not 1 <= value <= 1000:
        raise Uncertain("La limite de mémoire doit être comprise entre 1 et 1000.")
    return value


class DayClockStore:
    """Heure du jeu d'un monde dans la mémoire (contrat de ``DayClock.attach``)."""

    def __init__(self, memory, world_id):
        self.memory, self.world_id = memory, world_id

    def load(self):
        return self.memory.load_day_clock(self.world_id)

    def save(self, record):
        self.memory.save_day_clock(self.world_id, record)

    def clear(self):
        self.memory.clear_day_clock(self.world_id)


class BreakTimeStore:
    """Temps de cassage d'un monde dans la mémoire (contrat de ``BreakTimes.attach``) : ``load()`` rend
    ``{(version, bloc, objet tenu): {"samples": [...], "no_progress": secondes | None}}``, ``save(clé, mesures,
    no_progress)`` remplace la ligne de la clé."""

    def __init__(self, memory, world_id):
        self.memory, self.world_id = memory, world_id

    def load(self):
        return {(row["version"], row["block_id"], row["held_item_id"]):
                {"samples": row["samples"], "no_progress": row["no_progress"]}
                for row in self.memory.load_break_times(self.world_id)}

    def save(self, key, samples, no_progress=None):
        self.memory.save_break_time(self.world_id, *key, samples, no_progress=no_progress)


class DropStore:
    """Objet obtenu appris d'un monde dans la mémoire (contrat de ``DropKnowledge.attach``) : ``load()`` rend
    ``{(version, bloc, objet tenu): {"obtained": {objet: n} | None, "nothing": n}}``."""

    def __init__(self, memory, world_id):
        self.memory, self.world_id = memory, world_id

    def load(self):
        return {(row["version"], row["block_id"], row["held_item_id"]):
                {"obtained": row["obtained"], "nothing": row["nothing_count"]}
                for row in self.memory.load_drop_outcomes(self.world_id)}

    def save(self, key, obtained, nothing):
        self.memory.save_drop_outcome(self.world_id, *key, obtained, nothing)


class WorldMemory:
    """Persist observations for planning only, with explicit world and dimension scope."""

    def __init__(self, path, *, wall_clock=time.time, monotonic=time.monotonic):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.wall_clock = wall_clock
        self.monotonic = monotonic
        self.capture_epoch = wall_clock() - monotonic()
        with self._connect(write=True) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in _SCHEMA:
                    db.execute(statement)
            elif version == 1:
                db.execute("ALTER TABLE requests ADD COLUMN prepared TEXT")
                db.execute("UPDATE requests SET prepared = '{}' WHERE status IN ('pending', 'uncertain')")
            elif version not in (2, 3, 4):
                raise Uncertain("Version de mémoire SQLite inconnue.")
            if version < 3:
                db.execute(_CRITERIA_SCHEMA)
                db.execute("PRAGMA user_version = 3")

    @contextmanager
    def exclusive_effect(self):
        """Serialize sending and recovery across processes, with release on process exit."""
        with self.path.with_name(self.path.name + ".lock").open("a+b") as lock:
            lock.seek(0)
            if os.name == "nt":
                import msvcrt

                def set_lock(acquire):
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK if acquire else msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                def set_lock(acquire):
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB if acquire else fcntl.LOCK_UN)
            try:
                set_lock(True)
            except OSError as exc:
                raise Uncertain("Une action ou une réconciliation est en cours dans cette mémoire.") from exc
            try:
                yield
            finally:
                set_lock(False)

    @contextmanager
    def _connect(self, *, write=False):
        try:
            db = sqlite3.connect(self.path, timeout=5)
            try:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys = ON")
                with db:
                    if write:
                        db.execute("BEGIN IMMEDIATE")
                    yield db
            finally:
                db.close()
        except sqlite3.Error as exc:
            raise Uncertain(f"Mémoire SQLite indisponible : {exc}") from exc

    def remember(self, world_id, observation: Observation, source: str, *, dimension=None):
        """Record one observation and its available facts without refreshing a replay. ``dimension`` : portée de la
        session, utilisée **seulement** quand l'observation ne la porte pas (menu d'établi ou de four, écran du lit :
        F3 recouvert, champ inconnu) ; une dimension lue reste celle de l'observation, comme avant."""
        if not isinstance(observation, Observation):
            raise Uncertain("Une observation du moteur est nécessaire pour la mémoire.")
        known = observation.reading.dimension
        world_id, dimension = _scope(world_id, known if known is not None else dimension)
        source = _identifier(source, "source")
        session_id = _identifier(observation.session_id, "session")
        tick = observation.tick
        if type(tick) is not int or not 0 <= tick < 2**63:
            raise Uncertain("Tick invalide pour la mémoire.")
        if type(observation.captured_at) not in (int, float):
            raise Uncertain("Heure de capture invalide pour la mémoire.")
        age = self.monotonic() - observation.captured_at
        captured_unix = self.capture_epoch + observation.captured_at
        if not math.isfinite(captured_unix) or not 0 <= age or not 0 <= captured_unix:
            raise Uncertain("Heure de capture invalide pour la mémoire.")
        _check_provenance(observation.metadata)
        payload = _json(observation.public())
        facts = _facts(observation, payload)

        with self._connect(write=True) as db:
            context = db.execute(
                "SELECT world_id, dimension, source FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            if context is None:
                db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)",
                           (session_id, world_id, dimension, source))
            elif tuple(context) != (world_id, dimension, source):
                raise Uncertain("Cette session d’observation appartient déjà à un autre contexte.")
            previous = db.execute(
                """SELECT tick, captured_unix, observation FROM snapshots
                   WHERE session_id = ? ORDER BY tick DESC LIMIT 1""", (session_id,),
            ).fetchone()
            if previous is not None:
                if tick < previous["tick"]:
                    raise Uncertain("Retour en arrière du tick dans la mémoire.")
                if tick == previous["tick"]:
                    if previous["observation"] != payload:
                        raise Uncertain("Observation modifiée pour le même tick de mémoire.")
                    return
                if captured_unix < previous["captured_unix"]:
                    # Windows wall-clock resolution can shift the epoch slightly on restart.
                    if previous["captured_unix"] - captured_unix > 0.032:
                        raise Uncertain("Horloge incohérente pour les observations de cette session.")
                    captured_unix = previous["captured_unix"]
            insert = db.execute(
                "INSERT INTO snapshots(session_id, tick, captured_unix, observation) VALUES (?, ?, ?, ?)",
                (session_id, tick, captured_unix, payload),
            )
            db.executemany("INSERT INTO facts VALUES (?, ?, ?, ?)",
                           [(insert.lastrowid, *fact) for fact in facts])

    def save_terrain(self, world_id, dimension, cells):
        """Enregistre des cases de terrain (``{(x, y, z): terrain.Cell}``, par exemple ``TerrainMap.take_changes()``),
        en remplaçant l'état connu de chacune. Crée la table au premier appel (version 3 -> 4). Rend le nombre de
        cases écrites. Planification seulement : jamais une preuve pour une action."""
        from .terrain import Cell, _key
        scope = _scope(world_id, dimension)
        rows = []
        for key, cell in cells.items():
            if not isinstance(cell, Cell):
                raise Uncertain("Case de terrain invalide pour la mémoire.")
            rows.append((*scope, *_key(key), cell.state, cell.block, cell.observed_at, cell.source,
                         cell.confirmations, cell.contradictions))
        with self._connect(write=True) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] == 3:
                db.execute(_TERRAIN_SCHEMA)
                db.execute("PRAGMA user_version = 4")
            known = db.execute("SELECT COUNT(*) FROM terrain WHERE world_id = ? AND dimension = ?", scope).fetchone()[0]
            if known + len(rows) > MAX_TERRAIN_CELLS:
                raise Uncertain("Carte du terrain pleine pour ce monde : effacer ou réduire avant d'enregistrer.")
            db.executemany("INSERT OR REPLACE INTO terrain VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        return len(rows)

    def _terrain_rows(self, scope, where="", args=()):
        with self._connect() as db:
            if db.execute("PRAGMA user_version").fetchone()[0] < 4:
                return []
            return db.execute(f"SELECT * FROM terrain WHERE world_id = ? AND dimension = ? {where}",
                              (*scope, *args)).fetchall()

    def load_terrain(self, world_id, dimension, *, center=None, radius=None, max_age=None):
        """``TerrainMap`` des cases enregistrées, éventuellement limitée à un cube (``center``, ``radius``) et aux
        cases observées depuis moins de ``max_age`` secondes (validité plus courte sur un serveur)."""
        from .terrain import Cell, TerrainMap, _key
        scope = _scope(world_id, dimension)
        where, args = [], []
        if (center is None) != (radius is None):
            raise Uncertain("Le centre et le rayon de la carte vont ensemble.")
        if center is not None:
            center = _key(center)
            if type(radius) is not int or not 0 <= radius <= 1024:
                raise Uncertain("Rayon de carte invalide.")
            for axis, value in zip("xyz", center, strict=True):
                where.append(f"AND {axis} BETWEEN ? AND ?")
                args += [value - radius, value + radius]
        if max_age is not None:
            if type(max_age) not in (int, float) or not 0 <= max_age < math.inf:
                raise Uncertain("L’âge maximal du terrain doit être positif ou nul et fini.")
            where.append("AND observed_unix >= ?")
            args.append(self.wall_clock() - max_age)
        cells = {}
        for row in self._terrain_rows(scope, " ".join(where), args):
            cells[(row["x"], row["y"], row["z"])] = Cell(row["state"], row["block"], row["observed_unix"],
                                                         row["source"], row["confirmations"], row["contradictions"])
        return TerrainMap(cells)

    def terrain_summary(self, world_id, dimension):
        """Comptes, étendue et dates de la carte enregistrée (consultation ``mc.py memory --terrain``)."""
        scope = _scope(world_id, dimension)
        terrain = self.load_terrain(*scope)
        summary = terrain.summary()
        times = [cell.observed_at for cell in terrain.cells.values()]
        summary["oldest_unix"], summary["newest_unix"] = (min(times), max(times)) if times else (None, None)
        return summary

    def clear_terrain(self, world_id, dimension):
        """Efface la carte d'un monde et d'une dimension ; rend le nombre de cases effacées."""
        scope = _scope(world_id, dimension)
        with self._connect(write=True) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] < 4:
                return 0
            return db.execute("DELETE FROM terrain WHERE world_id = ? AND dimension = ?", scope).rowcount

    def save_day_clock(self, world_id, record):
        """Garde la dernière estimation de l'heure du jeu du monde (``DayClock``) : bornes ``low``/``high`` du compteur,
        horloge murale ``observed_unix``, ``mode``, ``origin`` et ``session_id``. Remplace la ligne du monde."""
        world_id = _identifier(world_id, "monde")
        try:
            values = (world_id, float(record["low"]), float(record["high"]), float(record["observed_unix"]),
                      str(record["mode"]), str(record["origin"]), record.get("session_id"))
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise Uncertain("Estimation de l'heure du jeu invalide pour la mémoire.") from exc
        if not all(math.isfinite(value) for value in values[1:4]) or values[2] < values[1]:
            raise Uncertain("Estimation de l'heure du jeu invalide pour la mémoire.")
        with self._connect(write=True) as db:
            db.execute(_DAY_CLOCK_SCHEMA)
            db.execute("INSERT OR REPLACE INTO day_clock VALUES (?, ?, ?, ?, ?, ?, ?)", values)

    def load_day_clock(self, world_id):
        """Dernière estimation gardée pour ce monde (dictionnaire), ou ``None`` : monde sans heure ou table absente."""
        world_id = _identifier(world_id, "monde")
        with self._connect() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'day_clock'").fetchone() is None:
                return None
            row = db.execute("SELECT * FROM day_clock WHERE world_id = ?", (world_id,)).fetchone()
        return None if row is None else {key: row[key] for key in row.keys() if key != "world_id"}

    def clear_day_clock(self, world_id):
        """Oublie l'heure gardée du monde (base abandonnée) ; rend le nombre de lignes effacées."""
        world_id = _identifier(world_id, "monde")
        with self._connect(write=True) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'day_clock'").fetchone() is None:
                return 0
            return db.execute("DELETE FROM day_clock WHERE world_id = ?", (world_id,)).rowcount

    def day_clock_store(self, world_id):
        """Magasin de l'heure du jeu d'un monde, au contrat de ``DayClock`` (``load``, ``save``, ``clear``)."""
        return DayClockStore(self, _identifier(world_id, "monde"))

    def save_break_time(self, world_id, version, block_id, held_item_id, samples, *, no_progress=None):
        """Garde les mesures récentes (secondes, au plus ``MAX_BREAK_SAMPLES``, les plus récentes) du temps de cassage
        de ``block_id`` tenu avec ``held_item_id`` (``"empty"`` : main vide). ``no_progress`` : plus long appui
        (secondes) qui n'a rien cassé, ou ``None``. ``samples`` vide permis avec ``no_progress``."""
        world_id = _identifier(world_id, "monde")
        for label, value in (("version", version), ("bloc", block_id), ("objet tenu", held_item_id)):
            _identifier(value, label)
        if no_progress is not None and (type(no_progress) not in (int, float) or not math.isfinite(no_progress)
                                        or no_progress <= 0):
            raise Uncertain("Mesures de temps de cassage invalides pour la mémoire.")
        if (not isinstance(samples, (list, tuple)) or (not samples and no_progress is None)
                or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in samples)):
            raise Uncertain("Mesures de temps de cassage invalides pour la mémoire.")
        kept = [float(v) for v in samples][-MAX_BREAK_SAMPLES:]
        ordered = sorted(kept)
        middle = len(ordered) // 2
        median = (0.0 if not ordered else ordered[middle] if len(ordered) % 2
                  else (ordered[middle - 1] + ordered[middle]) / 2)
        with self._connect(write=True) as db:
            db.execute(_BREAK_TIMES_SCHEMA)
            db.execute("INSERT OR REPLACE INTO break_times VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (world_id, version, block_id, held_item_id, _json(kept), median, self.wall_clock(),
                        None if no_progress is None else float(no_progress)))

    def load_break_times(self, world_id):
        """Mesures gardées pour ce monde : liste de ``{version, block_id, held_item_id, samples, median,
        updated_unix, no_progress}`` ; vide si la table est absente."""
        world_id = _identifier(world_id, "monde")
        with self._connect() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'break_times'"
                          ).fetchone() is None:
                return []
            rows = db.execute("SELECT * FROM break_times WHERE world_id = ? ORDER BY version, block_id, held_item_id",
                              (world_id,)).fetchall()
        out = []
        for row in rows:
            try:
                samples = [float(v) for v in json.loads(row["samples"])]
            except (ValueError, TypeError):
                continue  # ligne illisible : ignorée, la mémoire ne sert qu'à planifier
            out.append({"version": row["version"], "block_id": row["block_id"], "held_item_id": row["held_item_id"],
                        "samples": samples, "median": row["median"], "updated_unix": row["updated_unix"],
                        "no_progress": row["no_progress"]})
        return out

    def save_drop_outcome(self, world_id, version, block_id, held_item_id, obtained, nothing):
        """Remplace la ligne ``(monde, version, bloc, objet tenu)`` : ``obtained`` ``{objet: n}`` ou ``None``,
        ``nothing`` nombre d'observations « rien obtenu » (``>= 0``)."""
        world_id = _identifier(world_id, "monde")
        for label, value in (("version", version), ("bloc", block_id), ("objet tenu", held_item_id)):
            _identifier(value, label)
        if obtained is not None and (not isinstance(obtained, dict) or not obtained or not all(
                isinstance(k, str) and type(v) is int and v > 0 for k, v in obtained.items())):
            raise Uncertain("Objet obtenu invalide pour la mémoire.")
        if type(nothing) is not int or nothing < 0 or (obtained is None and nothing == 0):
            raise Uncertain("Compteur d'objet obtenu invalide pour la mémoire.")
        with self._connect(write=True) as db:
            db.execute(_DROP_OUTCOMES_SCHEMA)
            db.execute("INSERT OR REPLACE INTO drop_outcomes VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (world_id, version, block_id, held_item_id, None if obtained is None else _json(obtained),
                        nothing, self.wall_clock()))

    def load_drop_outcomes(self, world_id):
        """Lignes de ce monde : ``{version, block_id, held_item_id, obtained, nothing_count, updated_unix}`` ; vide si
        la table est absente ; ligne illisible ignorée."""
        world_id = _identifier(world_id, "monde")
        with self._connect() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'drop_outcomes'"
                          ).fetchone() is None:
                return []
            rows = db.execute("SELECT * FROM drop_outcomes WHERE world_id = ? ORDER BY version, block_id, "
                              "held_item_id", (world_id,)).fetchall()
        out = []
        for row in rows:
            try:
                obtained = None if row["obtained"] is None else json.loads(row["obtained"])
            except (ValueError, TypeError):
                continue
            out.append({"version": row["version"], "block_id": row["block_id"], "held_item_id": row["held_item_id"],
                        "obtained": obtained, "nothing_count": row["nothing_count"],
                        "updated_unix": row["updated_unix"]})
        return out

    def drop_store(self, world_id):
        """Magasin de l'objet obtenu appris d'un monde, au contrat de ``DropKnowledge.attach``."""
        return DropStore(self, _identifier(world_id, "monde"))

    def break_time_store(self, world_id):
        """Magasin des temps de cassage d'un monde, au contrat de ``BreakTimes.attach``."""
        return BreakTimeStore(self, _identifier(world_id, "monde"))

    # -- carte des blocs prouvés (E12, docs/monde-construire.md B4) -------------------------------------------------

    @staticmethod
    def _has_block_facts(db):
        return db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'block_facts'"
                          ).fetchone() is not None

    def save_block_facts(self, world_id, dimension, facts):
        """Enregistre des faits de blocs (``{(x, y, z): block_map.BlockFact}``, par exemple
        ``BlockMap.take_changes()``), en remplaçant le fait connu de chaque case. Crée la table au premier appel, sans
        changer ``user_version``. Refus au-delà de ``MAX_BLOCK_FACTS`` cases par monde et dimension. Rend le nombre de
        cases écrites."""
        from .block_map import BlockFact, cell_key
        scope = _scope(world_id, dimension)
        rows = []
        for cell, fact in facts.items():
            if not isinstance(fact, BlockFact):
                raise Uncertain("Fait de bloc invalide pour la mémoire.")
            rows.append((*scope, *cell_key(cell), fact.state, fact.block, fact.proof, fact.source, fact.session_id,
                         fact.request_id, fact.observed_unix, fact.confirmations, fact.contradictions,
                         int(fact.invalidated)))
        if not rows:
            return 0
        with self._connect(write=True) as db:
            db.execute(_BLOCK_FACTS_SCHEMA)
            if "invalidated" not in {row[1] for row in db.execute("PRAGMA table_info(block_facts)")}:
                db.execute(_BLOCK_FACTS_INVALIDATED)
            known = db.execute("SELECT COUNT(*) FROM block_facts WHERE world_id = ? AND dimension = ?",
                               scope).fetchone()[0]
            fresh = sum(db.execute("SELECT 1 FROM block_facts WHERE world_id = ? AND dimension = ? AND x = ? AND y = ? "
                                   "AND z = ?", row[:5]).fetchone() is None for row in rows)
            if known + fresh > MAX_BLOCK_FACTS:
                raise Uncertain("Carte des blocs pleine pour ce monde : effacer avant d'enregistrer.")
            db.executemany("INSERT OR REPLACE INTO block_facts (world_id, dimension, x, y, z, state, block, proof, "
                           "source, session_id, request_id, observed_unix, confirmations, contradictions, invalidated) "
                           "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        return len(rows)

    def load_block_map(self, world_id, dimension, *, box=None):
        """``BlockMap`` des faits enregistrés, éventuellement limitée à une boîte (``{"min", "max"}`` ou couple)."""
        from .block_map import BlockFact, BlockMap, box_bounds
        scope = _scope(world_id, dimension)
        where, args = "", []
        if box is not None:
            low, high = box_bounds(box)
            where = " AND x BETWEEN ? AND ? AND y BETWEEN ? AND ? AND z BETWEEN ? AND ?"
            args = [value for axis in range(3) for value in (low[axis], high[axis])]
        with self._connect() as db:
            if not self._has_block_facts(db):
                return BlockMap()
            rows = db.execute(f"SELECT * FROM block_facts WHERE world_id = ? AND dimension = ?{where}",
                              (*scope, *args)).fetchall()
        return BlockMap({(row["x"], row["y"], row["z"]): BlockFact(
            row["state"], row["block"], row["proof"], row["source"], row["session_id"], row["observed_unix"],
            row["request_id"], row["confirmations"], row["contradictions"],
            bool(row["invalidated"]) if "invalidated" in row.keys() else False) for row in rows})

    def block_map_summary(self, world_id, dimension):
        """Comptes, étendue et dates de la carte des blocs (consultation ``mc.py memory --blocks``)."""
        return self.load_block_map(world_id, dimension).summary()

    def clear_block_map(self, world_id, dimension):
        """Efface la carte des blocs d'un monde et d'une dimension ; rend le nombre de cases effacées."""
        scope = _scope(world_id, dimension)
        with self._connect(write=True) as db:
            if not self._has_block_facts(db):
                return 0
            return db.execute("DELETE FROM block_facts WHERE world_id = ? AND dimension = ?", scope).rowcount

    def query(self, world_id, dimension, *, kind=None, session_id=None,
              max_age=None, limit=100, history=False):
        """Return recent facts and their source. Ages use seconds and Unix wall time."""
        args = list(_scope(world_id, dimension))
        where = ["world_id = ?", "dimension = ?"]
        if kind is not None:
            if kind not in ("observation", "place", "inventory"):
                raise Uncertain("Type de fait inconnu dans la mémoire.")
            where.append("kind = ?")
            args.append(kind)
        if session_id is not None:
            where.append("session_id = ?")
            args.append(_identifier(session_id, "session"))
        now = self.capture_epoch + self.monotonic()
        if max_age is not None:
            if type(max_age) not in (int, float) or not 0 <= max_age < math.inf:
                raise Uncertain("L’âge maximal des faits doit être positif ou nul et fini.")
            where.append("captured_unix BETWEEN ? AND ?")
            args.extend((now - max_age, now))
        if type(history) is not bool:
            raise Uncertain("Le filtre d’historique doit être booléen.")
        fields = "kind, key, value, session_id, tick, captured_unix, source"
        # Filters run before ranking so a requested session has its own planning view.
        statement = f"""WITH candidates AS (
             SELECT {fields}, snapshot_id, ROW_NUMBER() OVER (
                  PARTITION BY kind, key ORDER BY captured_unix DESC, snapshot_id DESC
             ) AS rank
             FROM facts JOIN snapshots USING(snapshot_id) JOIN sessions USING(session_id)
             WHERE {' AND '.join(where)}
        )
        SELECT {fields} FROM candidates {'WHERE rank = 1' if not history else ''}
        ORDER BY captured_unix DESC, snapshot_id DESC, kind, key LIMIT ?"""
        with self._connect() as db:
            facts = []
            for row in db.execute(statement, (*args, _limit(limit))):
                fact = dict(row)
                fact["value"] = json.loads(fact["value"])
                age = now - fact["captured_unix"]
                fact["age_seconds"] = age if age >= 0 else None
                facts.append(fact)
            return facts

    def begin(self, world_id, dimension, request_id, request, *, session_id,
              expected_mission_request=_UNSET):
        """Reserve a mutation before execution. A committed reservation survives a crash."""
        scope = _scope(world_id, dimension)
        request_id = _identifier(request_id, "requête")
        session_id = _identifier(session_id, "session")
        payload = _required_object(request)
        mission_id = request.get("mission_id")
        if mission_id is not None:
            mission_id = _identifier(mission_id, "mission")
        with self._connect(write=True) as db:
            existing = _request(db, scope, request_id)
            if existing is not None:
                if existing["request"] != payload:
                    raise Uncertain("Identifiant de requête déjà utilisé avec un contenu différent.")
                return False, _request_record(existing)
            pending = _pending(db, scope)
            if pending is not None:
                raise Uncertain(f"Réconcilier la requête {pending['request_id']} avant toute autre action.")
            if mission_id is not None and _mission(db, scope, mission_id) is None:
                raise Uncertain("La mission doit être enregistrée avant toute action associée.")
            if expected_mission_request is not _UNSET:
                if mission_id is None:
                    raise Uncertain("Le contrôle de progression exige une mission.")
                last = db.execute(
                    """SELECT request_id FROM requests
                       WHERE world_id = ? AND dimension = ? AND mission_id = ?
                       ORDER BY sequence DESC LIMIT 1""",
                    (*scope, mission_id),
                ).fetchone()
                if (last["request_id"] if last else None) != expected_mission_request:
                    raise Uncertain("Le journal de la mission a progressé. Relire le suivi avant d’agir.")
            now = self.wall_clock()
            db.execute(
                """INSERT INTO requests(world_id, dimension, request_id, session_id, mission_id,
                                        request, status, started_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)""",
                (*scope, request_id, session_id, mission_id, payload, now, now),
            )
            return True, _request_record(_request(db, scope, request_id))

    def get(self, world_id, dimension, request_id):
        with self._connect() as db:
            return _request_record(_request(db, _scope(world_id, dimension),
                                            _identifier(request_id, "requête")))

    def pending(self, world_id, dimension):
        with self._connect() as db:
            return _request_record(_pending(db, _scope(world_id, dimension)))

    def prepare(self, world_id, dimension, request_id, evidence):
        scope = _scope(world_id, dimension)
        request_id = _identifier(request_id, "requête")
        payload = _required_object(evidence)
        with self._connect(write=True) as db:
            updated = db.execute(
                """UPDATE requests SET prepared = ? WHERE world_id = ? AND dimension = ?
                   AND request_id = ? AND status = 'pending' AND prepared IS NULL""",
                (payload, *scope, request_id),
            )
            if updated.rowcount != 1:
                raise Uncertain("La requête ne peut plus être préparée.")

    def finish(self, world_id, dimension, request_id, result, *, status="finished", reconcile=False):
        """Store a result. An uncertain effect requires explicit reconciliation."""
        scope = _scope(world_id, dimension)
        request_id = _identifier(request_id, "requête")
        payload = _required_object(result)
        if status not in ("finished", "uncertain") or type(reconcile) is not bool:
            raise Uncertain("État final de requête invalide.")
        with self._connect(write=True) as db:
            existing = _request(db, scope, request_id)
            if existing is None:
                raise Uncertain("Requête à terminer introuvable.")
            if existing["status"] == status and existing["result"] == payload:
                return _request_record(existing)
            if (existing["status"] in ("finished", "abandoned")
                    or existing["status"] == "uncertain" and not (reconcile and status == "finished")):
                raise Uncertain("Ce résultat est déjà enregistré ou exige une réconciliation.")
            db.execute(
                """UPDATE requests SET result = ?, status = ?, updated_at = ?
                   WHERE world_id = ? AND dimension = ? AND request_id = ?""",
                (payload, status, self.wall_clock(), *scope, request_id),
            )
            return _request_record(_request(db, scope, request_id))

    def abandon(self, world_id, dimension, request_id, *, reason):
        """Abandon explicite d'une attente (statut additif ``abandoned``, effet **inconnu**, jamais confirmé ni absent).

        Réservé à la commande d'opérateur : aucune opération JSON/MCP n'y mène. Seule une requête ``pending`` ou
        ``uncertain`` du monde et de la dimension désignés est touchée ; une requête terminée est refusée ; un second
        abandon rend l'enregistrement tel quel. Le statut ``abandoned`` sort de l'index des requêtes non résolues : les
        actions suivantes redeviennent possibles. Aucune entrée n'est émise (cette couche n'en connaît aucune)."""
        scope = _scope(world_id, dimension)
        request_id = _identifier(request_id, "requête")
        if not isinstance(reason, str) or not 1 <= len(reason) <= 500:
            raise Uncertain("Un motif d’abandon de 1 à 500 caractères est requis.")
        with self._connect(write=True) as db:
            existing = _request(db, scope, request_id)
            if existing is None:
                raise Uncertain("Requête inconnue dans ce monde et cette dimension.")
            if existing["status"] == "abandoned":
                return _request_record(existing)
            if existing["status"] not in ("pending", "uncertain"):
                raise Uncertain("Seule une requête en attente ou incertaine peut être abandonnée.")
            previous = None if existing["result"] is None else json.loads(existing["result"])
            prepared = None if existing["prepared"] is None else json.loads(existing["prepared"])
            source = previous or prepared or {}
            now = self.wall_clock()
            result = {
                "status": "unknown", "reason": reason, "action": source.get("action"), "role": source.get("role"),
                "stage": source.get("stage", 0),
                "abandoned": {"previous_status": existing["status"], "abandoned_at": now, "by": "operator"},
                "previous_result": previous,
            }
            db.execute(
                """UPDATE requests SET result = ?, status = 'abandoned', updated_at = ?
                   WHERE world_id = ? AND dimension = ? AND request_id = ?""",
                (_json(result), now, *scope, request_id),
            )
            return _request_record(_request(db, scope, request_id))

    # -- sous-missions asynchrones (E8.5 lot 2) -----------------------------------------------------------------

    def begin_sub_mission(self, world_id, dimension, request_id, request, *, session_id, progress):
        """Réserve la ligne d'une sous-mission (``in_progress``, ``result`` = progression). Rend ``(créée, ligne)`` ;
        une requête identique déjà enregistrée est rendue telle quelle (rejeu). Refuse si un effet attend sa
        réconciliation ou si une autre sous-mission est en cours dans ce monde."""
        scope = _scope(world_id, dimension)
        request_id = _identifier(request_id, "requête")
        session_id = _identifier(session_id, "session")
        payload = _required_object(request)
        mission_id = request.get("mission_id")
        if mission_id is not None:
            mission_id = _identifier(mission_id, "mission")
        with self._connect(write=True) as db:
            existing = _request(db, scope, request_id)
            if existing is not None:
                if existing["request"] != payload:
                    raise Uncertain("Identifiant de requête déjà utilisé avec un contenu différent.")
                return False, _request_record(existing)
            pending = _pending(db, scope)
            if pending is not None:
                raise Uncertain(f"Réconcilier la requête {pending['request_id']} avant toute autre action.")
            if db.execute("SELECT 1 FROM requests WHERE world_id = ? AND dimension = ? AND status = 'in_progress'",
                          scope).fetchone() is not None:
                raise Uncertain("Une sous-mission est déjà en cours dans ce monde.")
            if mission_id is not None and _mission(db, scope, mission_id) is None:
                raise Uncertain("La mission doit être enregistrée avant toute action associée.")
            now = self.wall_clock()
            db.execute(
                """INSERT INTO requests(world_id, dimension, request_id, session_id, mission_id,
                                        request, status, result, started_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'in_progress', ?, ?, ?)""",
                (*scope, request_id, session_id, mission_id, payload, _required_object(progress), now, now),
            )
            return True, _request_record(_request(db, scope, request_id))

    def update_sub_mission(self, world_id, dimension, request_id, progress):
        """Enregistre la progression d'une sous-mission encore ``in_progress`` (sans effet sinon : rend ``False``)."""
        scope = _scope(world_id, dimension)
        request_id = _identifier(request_id, "requête")
        payload = _required_object(progress)
        with self._connect(write=True) as db:
            done = db.execute(
                """UPDATE requests SET result = ?, updated_at = ? WHERE world_id = ? AND dimension = ?
                   AND request_id = ? AND status = 'in_progress'""",
                (payload, self.wall_clock(), *scope, request_id))
            return done.rowcount == 1

    def end_sub_mission(self, world_id, dimension, request_id, status, result):
        """Termine une sous-mission ``in_progress`` : ``status`` parmi ``SUB_MISSION_FINAL``. Une seule fois."""
        scope = _scope(world_id, dimension)
        request_id = _identifier(request_id, "requête")
        if status not in SUB_MISSION_FINAL:
            raise Uncertain("État final de sous-mission invalide.")
        payload = _required_object(result)
        with self._connect(write=True) as db:
            existing = _request(db, scope, request_id)
            if existing is None:
                raise Uncertain("Sous-mission introuvable.")
            if existing["status"] != "in_progress":
                if existing["status"] == status and existing["result"] == payload:
                    return _request_record(existing)
                raise Uncertain("Cette sous-mission est déjà terminée.")
            db.execute(
                """UPDATE requests SET result = ?, status = ?, updated_at = ?
                   WHERE world_id = ? AND dimension = ? AND request_id = ?""",
                (payload, status, self.wall_clock(), *scope, request_id))
            return _request_record(_request(db, scope, request_id))

    def interrupt_in_progress(self, world_id, dimension, *, reason):
        """Au démarrage d'un serveur : toute sous-mission restée ``in_progress`` dans ce monde passe à ``interrupted``
        (le processus qui la menait n'existe plus). **Aucune entrée n'est rejouée** : cette couche n'en connaît aucune ;
        le but, le journal des pas et la cuisson mémorisée sont conservés pour une reprise par une nouvelle
        sous-mission qui relit le jeu. Rend les identifiants touchés."""
        scope = _scope(world_id, dimension)
        touched = []
        with self._connect(write=True) as db:
            rows = db.execute(
                "SELECT * FROM requests WHERE world_id = ? AND dimension = ? AND status = 'in_progress'", scope
            ).fetchall()
            now = self.wall_clock()
            for row in rows:
                previous = json.loads(row["result"]) if row["result"] else {}
                result = {**previous, "status": "interrupted", "reason": reason, "interrupted_at": now}
                db.execute(
                    """UPDATE requests SET result = ?, status = 'interrupted', updated_at = ?
                       WHERE world_id = ? AND dimension = ? AND request_id = ?""",
                    (_json(result), now, *scope, row["request_id"]))
                touched.append(row["request_id"])
        return touched

    def progress(self, world_id, dimension, *, session_id=None, limit=100):
        args = _scope(world_id, dimension)
        where = "world_id = ? AND dimension = ?"
        if session_id is not None:
            where += " AND session_id = ?"
            args += (_identifier(session_id, "session"),)
        with self._connect() as db:
            return [_request_record(row) for row in db.execute(
                f"SELECT * FROM requests WHERE {where} ORDER BY sequence DESC LIMIT ?",
                (*args, _limit(limit)),
            )]

    def list_requests(self, world_id, dimension, mission_id):
        with self._connect() as db:
            return [_request_record(row) for row in db.execute(
                """SELECT * FROM requests WHERE world_id = ? AND dimension = ? AND mission_id = ?
                   ORDER BY sequence""",
                (*_scope(world_id, dimension), _identifier(mission_id, "mission")),
            )]

    def save_mission(self, world_id, dimension, mission_id, mission):
        scope = _scope(world_id, dimension)
        mission_id = _identifier(mission_id, "mission")
        payload = _required_object(mission)
        with self._connect(write=True) as db:
            existing = _mission(db, scope, mission_id)
            if existing is not None:
                initial = _initial_mission(json.loads(existing["mission"]))
                if _json(initial) != payload:
                    raise _mission_conflict(mission_id, initial, json.loads(payload), existing["created_at"])
                return _mission_record(existing)
            db.execute("INSERT INTO missions VALUES (?, ?, ?, ?, ?)",
                       (*scope, mission_id, payload, self.wall_clock()))
            return _mission_record(_mission(db, scope, mission_id))

    def get_mission(self, world_id, dimension, mission_id):
        with self._connect() as db:
            return _mission_record(_mission(db, _scope(world_id, dimension),
                                            _identifier(mission_id, "mission")))

    def set_transfer(self, world_id, dimension, mission_id, transfer=ABSENT, night=ABSENT):
        """Fixe le transfert (une seule fois, ou à l'identique) et/ou la préférence de nuit (modifiable ; la valeur de
        création reste gardée pour le rejeu de ``mission_create``). Un argument omis laisse son champ intact."""
        scope = _scope(world_id, dimension)
        mission_id = _identifier(mission_id, "mission")
        with self._connect(write=True) as db:
            row = _mission(db, scope, mission_id)
            if row is None:
                raise Uncertain("Mission inconnue dans ce monde et cette dimension.")
            mission = json.loads(row["mission"])
            if transfer is not ABSENT:
                if mission["transfer"] is not None and mission["transfer"] != transfer:
                    raise Uncertain(
                        "Le transfert est déjà fixé. Consulter les effets confirmés avant de traiter un reliquat."
                    )
                mission.setdefault("initial_transfer", mission["transfer"])
                mission["transfer"] = transfer
            if night is not ABSENT and mission.get("night") != night:
                mission.setdefault("initial_night", mission.get("night"))
                mission["night"] = night
            db.execute(
                "UPDATE missions SET mission = ? WHERE world_id = ? AND dimension = ? AND mission_id = ?",
                (_json(mission), *scope, mission_id),
            )
            return _mission_record(_mission(db, scope, mission_id))

    def criteria(self, world_id, dimension, mission_id):
        scope, mission_id = _scope(world_id, dimension), _identifier(mission_id, "mission")
        with self._connect() as db:
            return _criteria(db, scope, mission_id)

    def define_criteria(self, world_id, dimension, mission_id, revision, criteria):
        scope, mission_id = _scope(world_id, dimension), _identifier(mission_id, "mission")
        if type(revision) is not int or not 1 <= revision < 2**63:
            raise Uncertain("Numéro de révision invalide.")
        payload = _json(criteria)
        with self._connect(write=True) as db:
            if _mission(db, scope, mission_id) is None:
                raise Uncertain("Mission inconnue dans ce monde et cette dimension.")
            latest = _criteria(db, scope, mission_id)
            if revision == latest["revision"] and criteria == latest["criteria"]:
                return latest
            if revision != latest["revision"] + 1:
                raise Uncertain("La définition doit suivre la dernière révision de la mission.")
            db.execute("INSERT INTO mission_criteria VALUES (?, ?, ?, ?, ?, NULL)",
                       (*scope, mission_id, revision, payload))
            return _criteria(db, scope, mission_id)

    def verify_criteria(self, world_id, dimension, mission_id, revision, verification):
        scope, mission_id = _scope(world_id, dimension), _identifier(mission_id, "mission")
        with self._connect(write=True) as db:
            if _criteria(db, scope, mission_id)["revision"] != revision:
                raise Uncertain("Les critères ont changé pendant leur vérification.")
            db.execute(
                """UPDATE mission_criteria SET verification = ? WHERE world_id = ?
                   AND dimension = ? AND mission_id = ? AND revision = ?""",
                (_required_object(verification), *scope, mission_id, revision),
            )
            return _criteria(db, scope, mission_id)
