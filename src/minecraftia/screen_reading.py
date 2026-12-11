"""Protocoles de lecture et modèle de régions (lot 0, sections 2.2 et 6 de docs/observation-ecran.md).

Interfaces seulement, sans dépendance : les implémentations (gabarits de glyphes, empreintes d'icônes,
géométrie des menus) sont les lots L3 à L5.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Protocol

from .screen_contracts import FrameLike, Rect
from .screen_observation import Field, Interface


class GlyphReader(Protocol):
    """Lecture de texte bitmap sur une région. Un glyphe ambigu rend la ligne entière illisible."""

    def read_text(self, frame: FrameLike, rect: Rect, *, captured_at: float,
                  alphabet: str | None = None) -> Field[str]: ...


class IconReader(Protocol):
    """Identification d'une icône de case. ``None`` valide = case vide ; icône jamais apprise = inconnue."""

    def identify(self, frame: FrameLike, rect: Rect, *, captured_at: float) -> Field[str | None]: ...


class LayoutModel(Protocol):
    """Régions d'intérêt calculées pour une échelle et une taille de fenêtre, jamais codées en dur."""

    @property
    def scale(self) -> int: ...

    @property
    def size(self) -> tuple[int, int]: ...

    def region(self, name: str) -> Rect | None:
        """Région nommée (ligne F3, barre rapide, titre…), ``None`` si elle n'existe pas à cette échelle."""
        ...

    def slot_rects(self, kind: Interface) -> tuple[Rect, ...]:
        """Cases du type d'interface, conteneur d'abord puis cases du joueur, dans l'ordre des indices."""
        ...


@dataclass(frozen=True)
class FixedLayout:
    """``LayoutModel`` de données pures, pour les tests et les lots qui calculent déjà leurs régions."""

    scale: int
    size: tuple[int, int]
    regions: Mapping[str, Rect]
    slots: Mapping[Interface, tuple[Rect, ...]]

    def __post_init__(self):
        object.__setattr__(self, "regions", MappingProxyType(dict(self.regions)))
        object.__setattr__(self, "slots", MappingProxyType(dict(self.slots)))

    def region(self, name):
        return self.regions.get(name)

    def slot_rects(self, kind):
        return self.slots.get(kind, ())
