"""Bancs d'essai communs aux suites de la manageuse (``test_manager*.py``) : simulation, base temporaire, agent local
qui suit la consigne. Aucune règle propre à un test ici."""

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minecraftia.engine import Engine
from minecraftia.manager import ManagedSession
from minecraftia.memory import WorldMemory
from minecraftia.simulation import ITEM
from minecraftia.state import Config

CHEST = [102, 65, 100]
# Sous-mission type : viser le coffre, l'ouvrir, y prendre 12 lingots, le refermer.
SUB_MISSION = [{"name": "target", "args": {"target": CHEST}}, {"name": "open", "args": {}},
               {"name": "transfer_exact", "args": {"direction": "take", "item": ITEM, "quantity": 12}},
               {"name": "close", "args": {}}]
TAKE = SUB_MISSION


def follower():
    """Agent local qui choisit la première action permise de l'étape."""
    agent = Mock()
    agent.decide.side_effect = lambda objective, state, caps: {"kind": "action",
                                                                 **objective["permitted_actions"][0]}
    return agent


def reference(session):
    """Référence d'observation (session, tick) à joindre à une action directe."""
    observation = session.state()["observation"]
    return {key: observation[key] for key in ("session_id", "tick")}


def with_focus(backend, focused):
    """Simulation dont les observations publient ``metadata.focused`` (comme les backends écran et Forge)."""
    original = backend.observe
    backend.observe = lambda: replace(original(), metadata={"focused": focused[0]})


class ManagerCase(unittest.TestCase):
    """Base SQLite temporaire et configuration d'exemple ; ``new_session`` branche un backend sur un ``Engine``."""

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.database = Path(folder.name) / "worlds.sqlite3"
        self.config = Config.load(ROOT / "config.example.json")

    def new_session(self, backend, agent=None, world="test", config=None):
        self.engine = Engine(config or self.config, backend)
        return ManagedSession(self.engine, WorldMemory(self.database), world, "simulation", agent)

    reference = staticmethod(reference)
    with_focus = staticmethod(with_focus)
