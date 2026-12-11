"""Persistance de la calibration d'icônes (lot L5, section 6.A3 de docs/observation-ecran.md).

La calibration est un fichier JSON local, dans un emplacement ignoré par git (par exemple ``reports/``) que
l'appelant fournit : aucun chemin n'est codé en dur. L'écriture est atomique (fichier temporaire du même dossier,
``fsync``, puis ``os.replace``). Une calibration illisible, d'un autre format, d'un autre profil client, d'une
autre échelle ou d'une autre géométrie est **rejetée** (calibration vide + ``Problem``), jamais réparée ni utilisée.
"""

import contextlib
import json
import os
import tempfile
from pathlib import Path

from minecraftia.screen_icons import CalibrationMismatch, IconCalibration
from minecraftia.screen_observation import Problem
from minecraftia.state import Uncertain

MAX_CALIBRATION_BYTES = 32 << 20


def calibration_path(directory, calibration):
    """Nom de fichier propre à un profil, une échelle et une géométrie : la calibration d'un autre profil
    n'est jamais écrasée."""
    return Path(directory) / f"icons-{calibration.profile}-s{calibration.scale}-{calibration.geometry_key}.json"


def load_calibration(path, profile, geometry):
    """``(calibration, problems)`` : la calibration du fichier si elle correspond au profil et à la géométrie ;
    sinon une calibration vide et un ``Problem`` explicite. Un fichier absent est normal (vide, sans problème).
    Lève ``Uncertain`` seulement si le profil ne permet aucune calibration (échelle ou packs inconnus)."""
    empty = IconCalibration.empty(profile, geometry)
    try:
        with open(path, "rb") as handle:
            data = handle.read(MAX_CALIBRATION_BYTES + 1)
    except FileNotFoundError:
        return empty, ()
    except OSError as error:
        return empty, (Problem("unreadable", "icons.calibration", type(error).__name__),)
    try:
        if len(data) > MAX_CALIBRATION_BYTES:
            raise Uncertain("calibration anormalement volumineuse")
        calibration = IconCalibration.from_dict(json.loads(data.decode("utf-8")))
        calibration.require_compatible(profile, geometry)
    except (ValueError, RecursionError, Uncertain) as error:
        code = "inconsistent" if isinstance(error, CalibrationMismatch) else "unreadable"
        return empty, (Problem(code, "icons.calibration", str(error) or type(error).__name__),)
    return calibration, ()


def save_calibration(path, calibration):
    """Écrit la calibration de façon atomique ; l'ancien fichier reste intact si l'écriture échoue."""
    if not isinstance(calibration, IconCalibration):
        raise Uncertain("Calibration invalide.")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(calibration.to_dict(), sort_keys=True, indent=1, ensure_ascii=True, allow_nan=False)
    descriptor, temporary = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise
    return target

