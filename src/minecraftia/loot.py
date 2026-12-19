"""Où chercher les objets d'une récolte (docs/monde-recolter.md, « Ramassage d'un arbre »). Pur : aucune lecture, aucune
entrée.

Un bloc cassé lâche son objet au centre de sa case avec une petite vitesse au hasard ; plus il tombe de haut, plus il
s'écarte. ``LootPlan`` en tire une carte des chutes possibles et choisit la prochaine colonne qui a le plus de chances
d'en rendre. C'est une aide au choix du trajet, jamais une preuve : seul l'inventaire dit ce qui est ramassé."""

from __future__ import annotations

import math

from .collect_drops import ITEM_HEIGHT, PICKUP_REACH_H, PICKUP_REACH_V

SPAWN_SPREAD = 0.25  # bloc : écart de l'apparition au centre de la case (règle du jeu, à qualifier)
SPEED = 0.1  # bloc par tick : vitesse horizontale de départ au plus, sur chaque axe
DRAG, GRAVITY, JUMP = 0.98, 0.04, 0.2
CELL = 0.25  # bloc : pas de la carte des chutes
STATION_RADIUS = 3  # blocs autour des colonnes coupées où se tenir
ELSEWHERE = 0.15  # part des objets perdus qu'aucune place ne rend (feuillage, trou) ; à qualifier
WORTH = 0.15  # objet espéré en dessous duquel un déplacement n'est plus tenté ; à qualifier


def spread(height):
    """Écart horizontal possible, sur chaque axe, d'un objet tombé de ``height`` blocs."""
    y, vy, vx, x = height + 0.5, JUMP, SPEED, 0.0
    for _ in range(400):
        vy -= GRAVITY
        y, x = y + vy, x + vx
        vy, vx = vy * DRAG, vx * DRAG
        if y <= 0:
            break
    return x + SPAWN_SPREAD


class LootPlan:
    """``blocks`` : blocs cassés ; ``level`` : hauteur des pieds. ``visit`` retire ce qu'une place a pu ramasser.
    ``floor((x, z))`` (pente) : hauteur du sol d'une colonne ; un objet posé plus bas que les pieds n'est pas pris."""

    def __init__(self, blocks, level, floor=None):
        self.elsewhere, self.level, self.floor = None, level, floor
        self.weights, self.columns = {}, sorted({(x, z) for x, _, z in blocks})
        for x, y, z in blocks:
            reach = spread(max(0, y - level))
            count = max(1, math.ceil(2 * reach / CELL))
            step = 2 * reach / count
            for i in range(count):
                for j in range(count):
                    key = (math.floor((x + 0.5 - reach + (i + 0.5) * step) / CELL),
                           math.floor((z + 0.5 - reach + (j + 0.5) * step) / CELL))
                    self.weights[key] = self.weights.get(key, 0.0) + 1.0 / count ** 2

    def _levels(self):
        """Hauteur du sol sous chaque case de la carte ; lue à chaque appel, la carte du terrain progresse."""
        if self.floor is None:
            return {}
        columns = {(math.floor(i * CELL), math.floor(j * CELL)) for i, j in self.weights}
        return {column: self.floor(column) for column in columns}

    def _near(self, point, key, feet=None, levels=None):
        if (abs((key[0] + 0.5) * CELL - point[0]) > PICKUP_REACH_H
                or abs((key[1] + 0.5) * CELL - point[1]) > PICKUP_REACH_H):
            return False
        return not levels or levels[(math.floor(key[0] * CELL), math.floor(key[1] * CELL))] + ITEM_HEIGHT \
            >= feet - PICKUP_REACH_V

    def visit(self, point, feet=None):
        levels = {} if feet is None else self._levels()
        self.weights = {key: weight for key, weight in self.weights.items()
                        if not self._near(point, key, feet, levels)}

    def next(self, feet, missing, allowed):
        """Colonne ``[x, z]`` où se tenir, ou ``None`` si aucun déplacement ne vaut la peine. ``missing`` : objets qui
        manquent encore ; ``allowed((x, z))`` : colonne praticable et permise."""
        total = sum(self.weights.values())
        if total <= 0 or missing <= 0:
            return None
        if self.elsewhere is None:
            self.elsewhere = ELSEWHERE * total
        total += self.elsewhere  # plus les places probables sont visitées, moins un objet manquant est trouvable
        best, levels = None, self._levels()
        for x, z in sorted({(cx + dx, cz + dz) for cx, cz in self.columns
                            for dx in range(-STATION_RADIUS, STATION_RADIUS + 1)
                            for dz in range(-STATION_RADIUS, STATION_RADIUS + 1)}):
            point, stand = (x + 0.5, z + 0.5), self.floor((x, z)) if levels else None
            hoped = missing * sum(w for key, w in self.weights.items() if self._near(point, key, stand, levels)) / total
            if hoped < WORTH or not allowed((x, z)):
                continue
            key = -hoped / (0.8 + 0.5 * math.hypot(point[0] - feet[0], point[1] - feet[2]))
            if best is None or key < best[0]:
                best = key, [x, z]
        return None if best is None else best[1]


__all__ = ["LootPlan", "spread"]
