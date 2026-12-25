"""Entité visée lue sur une **bande** de F3 (SUB-03, docs/eau-et-bateaux.md, tâche D8). Module pur : aucune capture.

Une lecture complète est trop longue pour un joueur tête sous l'eau : pendant elle, aucune garde ne joue. Cette lecture
ne regarde que la colonne de droite de F3, depuis la première ligne de cible jusqu'au bas de la fenêtre.

- ``entity_band`` déduit la bande d'une seule trame entière, avant toute entrée. Les lignes de cible (bloc, fluide,
  entité) se suivent et changent de place, mais la première commence toujours au même rang, sous une ligne fixe :
  l'**ancre**.
- ``read_entity`` rend l'entité si son en-tête et son identifiant sont lus. « Aucune entité » exige en plus : ancre
  relue identique à son rang, aucune ligne illisible, deux dernières rangées vides (rien n'est sorti de la fenêtre : une
  ligne vide précède l'en-tête), et aucun trait noir de bulle. Tout autre cas est **inconnu**.
"""

from dataclasses import dataclass

import numpy as np

from .screen_contracts import frame_ok
from .screen_f3 import DEFAULT_FORMAT, DEFAULT_GEOMETRY, TOAST_MIN_RUN, TOAST_WIDTH, F3State, _target_entity
from .screen_track import TrackLayout, _scan_cells
from .state import Uncertain


@dataclass(frozen=True)
class EntityBand:
    """``track`` : bande et cellules à lire ; ``anchor`` : texte de la ligne fixe, au premier rang de la bande."""

    track: TrackLayout
    side: str
    anchor: str


def entity_band(texts, size, scale, *, fmt=DEFAULT_FORMAT, geometry=DEFAULT_GEOMETRY):
    """``EntityBand`` d'après les lignes lues d'une trame entière (``scan_f3``) ; ``Uncertain`` sans ligne de cible ou
    sans ancre au-dessus d'elle."""
    side = "right" if fmt.target_side == "any" else fmt.target_side
    column = {slot: text for (where, slot), text in texts.items() if where == side}
    first = min((slot for slot, text in column.items()
                 if fmt.target.fullmatch(text) or fmt.fluid.fullmatch(text) or fmt.target_entity.fullmatch(text)),
                default=None)
    anchor = None if first is None else max((slot for slot in column if slot < first), default=None)
    if anchor is None:
        raise Uncertain("Entité visée : lignes de cible de F3 non repérées.")
    last = min(geometry.max_lines, (size[1] // scale - geometry.first_line_y) // geometry.pitch) - 1
    track = TrackLayout(tuple(size), scale, anchor, last, None, geometry,
                        tuple((side, slot) for slot in range(anchor, last + 1)))
    return EntityBand(track, side, column[anchor])


def read_entity(frame, band, reader, *, captured_at, fmt=DEFAULT_FORMAT):
    """``(lue ?, identifiant)`` ; ``(True, None)`` : aucune entité visée, prouvé ; ``(False, None)`` : inconnu."""
    track, side = band.track, band.side
    if not frame_ok(frame) or (frame.width, frame.height) != (track.size[0], track.band[1]):
        return False, None
    scan = _scan_cells(frame, reader, track, captured_at)
    found = _target_entity(scan, captured_at, fmt, F3State.OPEN)
    if found.ok and found.value is not None:
        return True, found.value
    if (any(fmt.target_entity.fullmatch(text) for text in scan.texts.values()) or scan.unreadable_on(side)
            or scan.texts.get((side, track.first_slot)) != band.anchor or (side, track.last_slot) in scan.texts
            or (side, track.last_slot - 1) in scan.texts or _covered(frame, track, side, scan)):
        return False, None
    return True, None


def _covered(frame, track, side, scan):
    """Une rangée vide porte-t-elle un trait noir de bulle (pourtour noir pur) ? Même règle que ``screen_track``."""
    geometry, scale = track.band_geometry(), track.scale
    pixels = np.frombuffer(frame.rgb, dtype=np.uint8).reshape(frame.height, frame.width, 3)
    left = max(0, frame.width - TOAST_WIDTH * scale)
    for slot in range(track.first_slot, track.last_slot + 1):
        if (side, slot) in scan.texts:
            continue
        top = (geometry.first_line_y + (slot - track.first_slot) * geometry.pitch) * scale
        black = ~pixels[top:top + geometry.pitch * scale, left:].any(axis=2)
        if not black.size or black.all(axis=0).any() or (black.sum(axis=1) >= TOAST_MIN_RUN * scale).any():
            return True
    return False


__all__ = ["EntityBand", "entity_band", "read_entity"]
