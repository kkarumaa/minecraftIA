"""Ramasser les objets tombés (``collect_drops``, docs/monde-ramasser.md). Pur : aucune lecture, aucune entrée.

Interface partagée entre le but (``collect_run``) et les lecteurs d'inventaire des backends : ``PlayerReading`` et le
port ``PlayerInventoryReader``.
"""

from dataclasses import dataclass
from typing import Protocol

PLAYER_SLOTS = 36  # 0 à 8 : barre rapide ; 9 à 35 : inventaire principal (ordre de rangement vanilla)
HOTBAR = range(9)
SOURCES = ("hotbar", "full")


@dataclass(frozen=True)
class PlayerReading:
    """Inventaire du joueur lu par un backend.

    ``slots`` : 36 cases, index 0 à 8 la barre rapide, 9 à 35 l'inventaire principal. Une case vaut ``None`` (vide
    prouvée), ``(objet, quantité)`` ou ``False`` (non lue ou non identifiée : elle pourrait porter n'importe quoi).
    ``source`` : ``"hotbar"`` (vue de jeu, cases 9 à 35 à ``False``) ou ``"full"`` (menu du joueur ouvert puis
    refermé par le lecteur). ``selected`` : case choisie de la barre si lue. ``offhand`` : case de la main secondaire
    (``False`` si non lue). ``at`` : horloge monotone de la lecture. ``session_id`` : session de jeu de la lecture."""

    source: str
    slots: tuple
    selected: int | None = None
    offhand: object = False
    at: float = 0.0
    session_id: str = ""

    def __post_init__(self):
        if self.source not in SOURCES:
            raise ValueError(f"source : {SOURCES}")
        if len(self.slots) != PLAYER_SLOTS:
            raise ValueError(f"slots : {PLAYER_SLOTS} cases attendues")


class PlayerInventoryReader(Protocol):
    """Port d'un backend : ``read_player(source)`` rend une ``PlayerReading`` distincte (nouvelle capture) ou lève
    ``Uncertain`` (code ``hotbar_unavailable``, ``inventory_unreadable``…). ``"full"`` ouvre le menu du joueur et le
    referme, prouvés ; il part et revient en vue de jeu."""

    def read_player(self, source: str) -> PlayerReading: ...
