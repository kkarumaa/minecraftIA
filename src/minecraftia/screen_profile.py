"""Profil du client et sortie du parseur d'options (lot 0, section 3 de docs/observation-ecran.md).

Types seulement : le parseur d'``options.txt`` et le calcul de l'échelle effective sont le lot L2
(qui pourra réexporter ces types depuis ``client_profile.py``). ``options.txt`` n'est jamais écrit.
"""

import hashlib
import json
from dataclasses import dataclass
from enum import StrEnum

from .screen_observation import NOT_READ, Field, Problem, jsonable


class ProfileReason(StrEnum):
    """Motifs transmis à la manageuse quand une capacité est retirée à cause du profil."""

    UNKNOWN_KEYS = "unknown_keys"  # options.txt absent ou illisible : aucune entrée de jeu (Q5)
    UNREADABLE_SCALE = "unreadable_scale"  # échelle calculée et mesurée en désaccord
    UNKNOWN_FORMAT = "unknown_format"  # version de F3 inconnue : pas de lecture F3


@dataclass(frozen=True)
class OptionsReading:
    """Sortie brute du parseur d'options (immuable ; paires ordonnées plutôt que dictionnaires)."""

    found: bool  # fichier localisé et lu
    options: tuple[tuple[str, str], ...] = ()  # ("guiScale", "2"), ("key_key.forward", "key.keyboard.w")…
    duplicates: tuple[str, ...] = ()  # clés présentes plusieurs fois (la dernière l'emporte, à qualifier)
    truncated: bool = False  # fin de fichier anormale
    problems: tuple[Problem, ...] = ()

    def get(self, key, default=None):
        for name, value in reversed(self.options):
            if name == key:
                return value
        return default


@dataclass(frozen=True)
class ClientProfile:
    """Profil calculé au début de session et à chaque changement de fichier ou de fenêtre."""

    resolution: tuple[int, int]
    version: Field[str] = NOT_READ
    loader: Field[str] = NOT_READ
    language: Field[str] = NOT_READ
    gui_scale_option: Field[int | None] = NOT_READ  # réglage guiScale (0 = auto)
    gui_scale: Field[int] = NOT_READ  # échelle effective, vérifiée par mesure
    resource_packs: Field[tuple[str, ...]] = NOT_READ
    key_codes: Field[tuple[tuple[str, int], ...]] = NOT_READ  # (action, code physique) ; défauts jamais supposés
    raw_mouse_input: Field[bool] = NOT_READ
    pause_on_lost_focus: Field[bool] = NOT_READ
    mouse_sensitivity: Field[float] = NOT_READ
    invert_y: Field[bool] = NOT_READ
    fov: Field[float] = NOT_READ
    reduced_debug_info: Field[bool] = NOT_READ  # réglage joueur ; l'indicateur serveur n'est visible que par F3

    @property
    def reasons(self):
        """Motifs de profil bloquant les actions ; vide si le profil n'en impose aucun."""
        reasons = []
        if not self.key_codes.ok:
            reasons.append(ProfileReason.UNKNOWN_KEYS)
        if not self.gui_scale.ok:
            reasons.append(ProfileReason.UNREADABLE_SCALE)
        if not self.version.ok:
            reasons.append(ProfileReason.UNKNOWN_FORMAT)
        return tuple(reasons)

    @property
    def fingerprint(self):
        """Hash(version, chargeur, langue, échelle effective, résolution, packs), clé des calibrations.

        Une valeur inconnue entre dans l'empreinte comme telle : inconnu et valeur ne se confondent jamais.
        """
        parts = [self.version, self.loader, self.language, self.gui_scale, self.resource_packs]
        payload = {"resolution": list(self.resolution),
                   "parts": [[p.quality.value, jsonable(p.value)] for p in parts]}
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
