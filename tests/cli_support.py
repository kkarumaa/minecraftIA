"""Chargement de ``scripts/mc.py`` comme module, commun aux suites de la ligne de commande."""

import importlib.util
from functools import lru_cache
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "mc.py"


def load_cli(name="mc_cli"):
    """Charge une copie neuve du module : à utiliser quand un test remplace des fonctions du module."""
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@lru_cache(maxsize=1)
def shared_cli():
    """Une seule copie par processus, pour les tests qui ne modifient pas le module (aucun effet de bord)."""
    return load_cli("mc_cli_shared")
