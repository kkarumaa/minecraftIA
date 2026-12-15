"""Read-only adapter for atomic MinecraftIA Forge snapshots."""

import json
import re
import time
from pathlib import Path
from uuid import UUID

from minecraftia.engine import Observation
from minecraftia.state import FocusLost, Reading, Uncertain, vector

_RESOURCE_ID = re.compile(r"[a-z0-9_.-]+:[a-z0-9/_.-]+")
_MAX_BYTES = 64 * 1024


def _integer(value, low=0, high=2**63 - 1):
    if type(value) is not int or not low <= value <= high:
        raise Uncertain("Entier hors limites dans la télémétrie Forge.")
    return value


def _boolean(value):
    if type(value) is not bool:
        raise Uncertain("Indicateur manquant ou invalide dans la télémétrie Forge.")
    return value


def _identifier(value):
    if not isinstance(value, str) or not _RESOURCE_ID.fullmatch(value):
        raise Uncertain("Identifiant de ressource invalide dans la télémétrie Forge.")
    return value


def _block(value):
    if value is None:
        return None
    return tuple(_integer(coord, -(2**31), 2**31 - 1) for coord in vector(value, 3))


def _slots(value, sizes):
    if not isinstance(value, list) or len(value) not in sizes:
        raise Uncertain("Emplacements incomplets dans la télémétrie Forge.")
    slots = []
    for slot in value:
        if slot is None:
            slots.append(None)
        else:
            if not isinstance(slot, list) or len(slot) != 2:
                raise Uncertain("Pile illisible dans la télémétrie Forge.")
            slots.append((_identifier(slot[0]), _integer(slot[1], 1, 2**31 - 1)))
    return tuple(slots)


def _partner(value, block):
    partner = _block(value)
    if partner is not None and (block is None or block[1] != partner[1]
                                or abs(block[0] - partner[0]) + abs(block[2] - partner[2]) != 1):
        raise Uncertain("Les moitiés du double coffre doivent être voisines sur le même niveau.")
    return partner


def _session(value):
    try:
        if isinstance(value, str) and str(UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise Uncertain("Identifiant de connexion Forge invalide.")


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise Uncertain("Clés dupliquées dans l’instantané Forge.")
    return fields


class ForgeObserver:
    """Pin one connection and reject stale, inconsistent, or reordered frames."""

    capabilities = ()

    def __init__(self, path, *, session_id=None, max_age=1.5, wall_clock=time.time,
                 monotonic=time.monotonic):
        if not 0 < max_age <= 2:
            raise ValueError("L’âge maximal d’une observation Forge doit être entre 0 et 2 secondes.")
        self.path = Path(path)
        self.session_id = _session(session_id) if session_id is not None else None
        self.max_age = max_age
        self.wall_clock = wall_clock
        self.monotonic = monotonic
        self.last = None

    def guard(self):
        if not self.observe().metadata["focused"]:
            raise FocusLost("La fenêtre Forge n’est plus au premier plan.")

    def observe(self):
        try:
            with self.path.open("rb") as source:
                payload = source.read(_MAX_BYTES + 1)
            if len(payload) > _MAX_BYTES:
                raise Uncertain("Instantané Forge trop volumineux.")
        except OSError as exc:
            raise Uncertain("Impossible de lire un instantané Forge complet.") from exc
        try:
            frame = json.loads(payload, object_pairs_hook=_unique_fields)
        except (ValueError, RecursionError) as exc:
            raise Uncertain("Instantané Forge mal formé.") from exc
        if not isinstance(frame, dict) or type(frame.get("version")) is not int or frame["version"] != 1:
            raise Uncertain("Version d’instantané Forge inconnue.")
        if not _boolean(frame.get("connected")):
            raise Uncertain("Aucun monde Forge connecté.")
        session_id = _session(frame.get("session_id"))
        if self.session_id is not None and session_id != self.session_id:
            raise Uncertain("La connexion Forge a changé. Ouvrir une nouvelle session de lecture.")
        stamp = _integer(frame.get("captured_unix_ms"))
        now = self.monotonic()
        age = self.wall_clock() - stamp / 1000
        if not 0 <= age <= self.max_age:
            raise Uncertain("Instantané Forge périmé ou horloge incohérente.")
        tick = _integer(frame.get("tick"))
        if self.last is not None:
            previous, last_payload = self.last
            if tick < previous.tick:
                raise Uncertain("Retour en arrière du tick Forge.")
            if tick == previous.tick:
                if payload != last_payload or now - previous.captured_at > self.max_age:
                    raise Uncertain("Instantané Forge réutilisé avec des données ou un âge incohérents.")
                return previous
        observation = self._decode(frame, session_id, tick, now - age)
        if self.last is not None:
            previous = self.last[0]
            if (previous.reading.dimension != observation.reading.dimension
                    or any(previous.metadata[k] != observation.metadata[k]
                           for k in ("window", "pid", "hwnd", "integrated"))
                    or observation.metadata["captured_unix_ms"] < previous.metadata["captured_unix_ms"]):
                raise Uncertain("Le contexte ou l’horodatage a changé dans la même connexion Forge.")
        self.session_id = session_id
        self.last = observation, payload
        return observation

    @staticmethod
    def _decode(frame, session_id, tick, captured_at):
        yaw, pitch = vector(frame.get("angles"), 2)
        if not -180 <= yaw <= 180 or not -90 <= pitch <= 90:
            raise Uncertain("Angles Forge hors limites.")
        screen = frame.get("screen")
        if screen not in ("jeu", "coffre", "lit", "autre"):
            raise Uncertain("Type d’écran Forge inconnu.")
        target = _block(frame.get("target"))
        target_type = frame.get("target_type")
        if (target_type not in (None, "chest", "bed", "furnace", "crafting_table")
                or (target is None and target_type is not None)
                or (screen != "jeu" and target is not None)):
            raise Uncertain("Cible Forge incohérente.")
        target_partner = _partner(frame.get("target_chest_partner"), target if target_type == "chest" else None)
        day_tick = _integer(frame.get("day_tick"), 0, 23999)
        phase = frame.get("phase")
        if phase not in ("jour", "nuit", "inconnue"):
            raise Uncertain("Phase Forge inconnue du protocole.")
        reading = Reading(vector(frame.get("position"), 3), yaw, pitch,
                          _identifier(frame.get("dimension")), phase, screen,
                          _boolean(frame.get("stationary")), _boolean(frame.get("empty_hands")),
                          target, day_tick)
        width, height = vector(frame.get("size"), 2)
        size = (_integer(width, 1, 32768), _integer(height, 1, 32768))
        integrated = _boolean(frame.get("integrated"))
        open_chest = _block(frame.get("open_chest"))
        open_partner = _partner(frame.get("open_chest_partner"), open_chest)
        if open_chest is not None and (not integrated or screen != "coffre"):
            raise Uncertain("Identité du coffre Forge incohérente.")
        chest_data = frame.get("chest_slots")
        menu_id = frame.get("menu_id")
        menu_revision = frame.get("menu_revision")
        if screen == "coffre":
            menu_id = _integer(menu_id, 1, 255)
            menu_revision = _integer(menu_revision, 0, 32767)
            chest_slots = None if chest_data is None else _slots(chest_data, (9, 18, 27, 36, 45, 54))
        else:
            if chest_data is not None or menu_id is not None or menu_revision is not None:
                raise Uncertain("Données de coffre Forge hors écran de coffre.")
            chest_slots = None
        window = frame.get("window")
        if not isinstance(window, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", window):
            raise Uncertain("Fenêtre Forge non identifiée.")
        hwnd, pid = frame.get("hwnd"), frame.get("pid")
        if hwnd is not None or pid is not None:
            if not isinstance(hwnd, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", hwnd):
                raise Uncertain("Handle Win32 invalide.")
            hwnd = _integer(int(hwnd), 1, 2**64 - 1)
            pid = _integer(pid, 1, 2**32 - 1)
        if open_chest is not None and (chest_slots is None or len(chest_slots) != (54 if open_partner else 27)):
            raise Uncertain("La taille du coffre identifié ne correspond pas au menu synchronisé.")
        centers = frame.get("menu_slot_centers")
        if centers is not None:
            if open_chest is None or not isinstance(centers, list) or len(centers) != len(chest_slots) + 36:
                raise Uncertain("Géométrie du menu incomplète.")
            centers = tuple((_integer(x, 3, width - 4), _integer(y, 3, height - 4))
                            for x, y in (vector(pair, 2) for pair in centers))
            if len(set(centers)) != len(centers):
                raise Uncertain("Plusieurs cases du menu ont le même centre.")
        metadata = {
            "focused": _boolean(frame.get("focused")),
            "integrated": integrated,
            "game_tick": _integer(frame.get("game_tick")),
            "window": window,
            "hwnd": hwnd, "pid": pid,
            "captured_unix_ms": frame["captured_unix_ms"],
            "target_chest_partner": target_partner,
            "open_chest_partner": open_partner,
            "menu_slot_centers": centers,
            "server_inventory_tick": None,
            "menu_id": menu_id,
            "menu_revision": menu_revision,
        }
        if "server_inventory_tick" in frame:
            if open_chest is None:
                raise Uncertain("La confirmation serveur exige un coffre identifié.")
            metadata["server_inventory_tick"] = _integer(frame["server_inventory_tick"])
        return Observation(session_id=session_id, tick=tick, reading=reading, captured_at=captured_at,
                           size=size, target_type=target_type, open_chest=open_chest,
                           chest_slots=chest_slots, player_slots=_slots(frame.get("player_slots"), (36,)),
                           cursor_empty=_boolean(frame.get("cursor_empty")), metadata=metadata)

    def execute(self, action, before):
        raise Uncertain("Le pont Forge fournit uniquement des observations.")
