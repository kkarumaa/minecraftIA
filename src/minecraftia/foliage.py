"""Feuillage et regards d'une récolte d'arbre (docs/monde-recolter.md, « Arbres »). Pur : aucune lecture, aucune entrée.

Le jeu tient à jour, sur chaque feuille, la propriété ``distance`` : nombre de pas jusqu'à la bûche la plus proche en
passant par des feuilles, 7 quand il n'y en a aucune à moins de 7. F3 l'affiche sur le bloc visé. Une feuille lue dit
donc si une bûche peut se cacher derrière elle, sans la couper. Retirer une bûche ne peut qu'augmenter les distances :
une absence de bûche déjà lue reste vraie tant que personne n'en pose."""

from __future__ import annotations

import math
import re

from .screen_target import STEEP_LIMIT, reachable_angles
from .terrain import MIN_SEGMENT, _box_entry, direction, traversed

NO_LOG = 7  # ``distance`` maximale : aucune bûche reliée à moins de 7 pas
NO_LOG_RADIUS = 4  # pas autour d'une feuille à ``NO_LOG`` où aucune bûche n'est cherchée
NEAR_RADIUS = 2  # pas autour d'une autre feuille jusqu'où sa distance prouve une absence
FACE_INSET = 0.03  # bloc : point visé juste derrière la face, pour y entrer sans ambiguïté
_DISTANCE = re.compile(r"distance: ([1-7])")


def leaf_distance(text):
    """``distance`` d'une première ligne de propriété (``distance: 3``), ou ``None``."""
    found = _DISTANCE.fullmatch(text) if isinstance(text, str) else None
    return None if found is None else int(found.group(1))


def steps_between(a, b):
    return sum(abs(p - q) for p, q in zip(a, b, strict=True))


def rules_out(distance, leaf, cell, clear=lambda block: False, radius=NO_LOG_RADIUS):
    """Vrai si une feuille ``leaf`` de ``distance`` connue montre que ``cell`` n'est pas une bûche : une bûche à ``n``
    pas lui donnerait une distance d'au plus ``n``. Au-delà d'un pas, le chemin doit pouvoir passer par une feuille :
    rien n'est conclu si aucune des cases entre les deux ne peut en être une (``clear(case)`` : vide, autre bloc, ou
    case jamais lue, qui peut être vide). Seule la première case est regardée : au-delà de ``NEAR_RADIUS`` pas, le
    feuillage peut être troué plus loin ; ``radius`` borne les pas quand une erreur coûterait une bûche."""
    steps = steps_between(leaf, cell)
    if steps < 1 or steps >= distance:
        return False
    if steps > (radius if distance >= NO_LOG else NEAR_RADIUS):
        return False
    if steps == 1:
        return True
    between = [tuple(value + (step if axis == i else 0) for i, value in enumerate(leaf))
               for axis, step in ((axis, (cell[axis] > leaf[axis]) - (cell[axis] < leaf[axis])) for axis in range(3))
               if step]
    return not all(clear(block) for block in between)


def survey_angles(position, eye, cell, yaw, blocked):
    """``(lacet, tangage)`` d'un regard qui renseigne ``cell`` : son centre, sinon une de ses faces tournées vers
    l'œil quand le centre est masqué par un bloc plein connu (``blocked(case)``) ; ``None`` si tout est masqué."""
    if math.floor(eye[0]) == cell[0] and math.floor(eye[2]) == cell[2]:
        return reachable_angles(position, cell, yaw)
    points = [tuple(value + 0.5 for value in cell)]
    for axis in range(3):
        near = cell[axis] + FACE_INSET if eye[axis] < cell[axis] else (
            cell[axis] + 1 - FACE_INSET if eye[axis] > cell[axis] + 1 else None)
        if near is not None:
            points.append(tuple(near if i == axis else cell[i] + 0.5 for i in range(3)))
    for point in points:
        delta = [b - a for a, b in zip(eye, point, strict=True)]
        length = math.dist(eye, point)
        ray = tuple(value / length for value in delta)
        entry = _box_entry(eye, ray, cell)
        if entry is None or any(blocked(block) for block, inside in traversed(eye, ray, entry)
                                if block != tuple(cell) and inside >= MIN_SEGMENT / 2):
            continue
        pitch = -math.degrees(math.atan2(delta[1], math.hypot(delta[0], delta[2])))
        if abs(pitch) <= STEEP_LIMIT:
            return math.degrees(math.atan2(-delta[0], delta[2])), pitch
    return None


TURN_SPEED = 1440.0  # degrés/s d'un regard à l'entrée brute (estimation, pour comparer deux regards)
LOOK_COST = 0.05  # s : preuve d'un regard


class LookPlan:
    """Ordre des regards d'un balayage : à chaque tour, celui qui renseigne le plus de cases par seconde. Les angles et
    les cases traversées sont calculés une fois par case (l'œil ne bouge pas) ; un regard arrêté plus tôt que prévu
    apprend moins, rien n'est supposé."""

    def __init__(self, position, eye, cells, blocked):
        self.position, self.eye, self.blocked = position, eye, blocked
        self.waiting, self.cells, self.seen, self.tried = list(cells), frozenset(cells), {}, {}

    def _look(self, cell, yaw):
        angles, covered, path = self.seen.get(cell, (None, (), ()))
        if angles is not None and not any(self.blocked(block) for block in path):
            return angles, covered
        angles, covered, path = survey_angles(self.position, self.eye, cell, yaw, self.blocked), [cell], []
        if angles is not None:
            before = True
            for block, inside in traversed(self.eye, direction(*angles), 20.0):
                before = before and block != cell
                if self.blocked(block):
                    break
                if before:
                    path.append(block)
                if inside >= MIN_SEGMENT and block in self.cells:
                    covered.append(block)
        self.seen[cell] = angles, covered, path
        return angles, covered

    def next(self, yaw, pitch, done):
        """``(case, angles, rotation en degrés)`` du regard suivant, ou ``None``. ``done(case)`` : déjà renseignée."""
        self.waiting = [cell for cell in self.waiting if len(self.tried.get(cell, ())) < 2 and not done(cell)]
        left, best = set(self.waiting), None
        for cell in self.waiting:
            angles, covered = self._look(cell, yaw)
            if angles is None or angles in self.tried.get(cell, ()):
                continue
            turn = max(abs((angles[0] - yaw + 180.0) % 360.0 - 180.0), abs(angles[1] - pitch))
            key = (-len(left.intersection(covered)) / (turn / TURN_SPEED + LOOK_COST), turn, cell)
            if best is None or key < best[0]:
                best = key, cell, angles, turn
        if best is None:
            return None
        self.tried.setdefault(best[1], []).append(best[2])  # masquée par un bloc découvert : une autre face ensuite
        return best[1:]


__all__ = ["LookPlan", "NEAR_RADIUS", "NO_LOG", "NO_LOG_RADIUS",
           "leaf_distance", "rules_out", "steps_between", "survey_angles"]
