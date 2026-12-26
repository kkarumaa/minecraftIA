"""Marche sur la glace : décisions pures (DIF-03, docs/eau-et-bateaux.md, tâche B3). Aucune capture, aucune entrée.

Seule une glace **connue** (``ice.is_ice``) change la marche ; un sol inconnu garde la marche accroupie d'avant.

- ``ice_under`` : glace la plus glissante sous le corps le long d'un tronçon ;
- ``slide_refusal`` : la distance d'arrêt au-delà de l'arrivée touche-t-elle un danger que l'accroupissement ne retient
  pas (marge d'une lave, bloc dangereux) ? Au bord d'un vide ou de l'eau, le jeu retient un joueur accroupi ;
- ``landing_refusal`` : une marche se franchit debout ; l'arrivée sur la glace exige toute la distance d'arrêt libre ;
- ``IceMonitor`` : l'avance est relâchée d'après la vitesse **lue**, assez tôt pour s'arrêter avant l'arrivée.
"""

import math
from dataclasses import replace

from .ice import REACTION, SLIPPERINESS, STOP_MARGIN, is_ice, stopping_distance
from .screen_walk import DEFAULT_CALIBRATION, WalkMonitor, beyond_columns, swept_columns
from .terrain import SOLID, floor_level

SPEED_WINDOW = 0.25  # s de lectures qui donnent la vitesse
ICE_STOP_SECONDS = 5.0  # s pour constater l'arrêt : une glissade s'éteint lentement (à qualifier)


def _ice(terrain, column, feet):
    cell = terrain.get((column[0], feet - 1, column[1]))
    return cell.block if (cell is not None and cell.state == SOLID and not cell.contradictions
                          and is_ice(cell.block)) else None


def ice_under(terrain, start, end):
    """Bloc de glace connu le plus glissant sous le tronçon de ``start`` ``(x, y, z)`` à ``end`` ``(x, z)``, ou
    ``None``."""
    feet = floor_level(start[1])
    found = [block for column in swept_columns(start, end) if (block := _ice(terrain, column, feet)) is not None]
    return max(found, key=lambda block: (SLIPPERINESS[block], block), default=None)


def slide_refusal(terrain, start, end, calibration=DEFAULT_CALIBRATION):
    """``ice_slide_hazard`` si une glissade accroupie au-delà de ``end`` mènerait à un danger connu ; sinon ``None``.
    ``terrain`` : carte vue par un marcheur (``travel.DryTerrain``), où la marge d'une lave est un danger."""
    block = ice_under(terrain, start, end)
    if block is None:
        return None
    feet = floor_level(start[1])
    slide = beyond_columns(start, end, stopping_distance(calibration.sneak_speed, block))
    return "ice_slide_hazard" if any(terrain.classify((x, feet, z)) == "hazard" for x, z in slide) else None


def landing_refusal(terrain, node, other, calibration=DEFAULT_CALIBRATION):
    """``ice_landing`` si la marche de ``node`` à ``other`` (cases des pieds voisines) finit sur une glace connue sans
    toute la distance d'arrêt, debout, praticable ou fermée par un mur dans la même direction ; sinon ``None``."""
    x, feet, z = other
    block = _ice(terrain, (x, z), feet)
    if block is None:
        return None
    dx, dz = x - node[0], z - node[2]
    reach = math.ceil(stopping_distance(calibration.speed, block))
    for ahead in range(1, reach + 1):
        state = terrain.classify((x + dx * ahead, feet, z + dz * ahead))
        if state == "blocked":
            return None
        if state != "walkable":
            return "ice_landing"
    return None


def ice_limits(limits, calibration=DEFAULT_CALIBRATION):
    """Bornes d'un tronçon sur la glace : arrêt plus long à constater, et arrivée plus courte admise, car la distance
    d'arrêt est surestimée (``ice.REACTION``, ``ice.STOP_MARGIN``)."""
    short = calibration.sneak_speed * (REACTION + 0.2) + STOP_MARGIN + 0.03
    return replace(limits, end_tolerance=max(limits.end_tolerance, short),
                   stop_timeout=max(limits.stop_timeout, ICE_STOP_SECONDS))


class IceMonitor(WalkMonitor):
    """``WalkMonitor`` dont la glissade est ``ice.stopping_distance`` de la vitesse lue sur les dernières lectures."""

    def __init__(self, segment, started_at, block, **options):
        super().__init__(segment, started_at, **options)
        self.block, self.glide = block, 0.0

    def step(self, reading, now):
        if reading.usable and reading.captured_at is not None:
            at, progress = reading.captured_at, self.segment.along(reading.position.value)[0]
            first = next((entry for entry in self.history if at - SPEED_WINDOW <= entry[0] < at), None)
            speed = 0.0 if first is None else max(0.0, (progress - first[1]) / (at - first[0]))
            self.glide = stopping_distance(float(speed), self.block)
        return super().step(reading, now)


__all__ = ["IceMonitor", "ice_limits", "ice_under", "landing_refusal", "slide_refusal"]
