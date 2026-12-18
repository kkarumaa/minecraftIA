"""Carte du terrain découverte au fil des sondes et des marches (lot N1 du déplacement, docs/deplacement.md).

Une case (bloc entier de coordonnées ``x, y, z``) est :

- ``solid`` : un bloc y a été **visé** par F3 (sonde), avec son identifiant (``minecraft:grass_block``…), ou porte les
  pieds du joueur (preuve de marche, identifiant inconnu) ;
- ``empty`` : un rayon de sonde l'a **traversée** avant de toucher plus loin (aucun bloc visable), ou le corps du
  joueur l'a occupée pendant une marche prouvée. Le bloc visé de F3 traverse l'eau (mesure N0, 10.85) : une case
  d'eau est donc ``empty``. Décision du joueur (QD7) : une case vide sous les pieds est un trou, eau comprise ;
- absente de la carte : inconnue. Rien n'est déduit d'une case voisine.

Une observation qui contredit l'état connu est comptée (``contradictions``). Un bloc visé l'emporte sur un vide
(un bloc a été posé) ; un vide traversé ne remplace jamais un bloc connu (un bloc non plein, une dalle ou une
barrière, peut laisser passer un rayon), la case devient seulement douteuse et se classe ``unknown`` jusqu'à une
nouvelle sonde positive. La carte sert à **planifier** : elle ne remplace jamais la surveillance d'une marche.

Le module est pur : aucune capture, aucune entrée, aucune base de données.
"""

import math
from dataclasses import dataclass, replace

from .state import Uncertain

SOLID, EMPTY = "solid", "empty"
STATES = (SOLID, EMPTY)
SOURCES = ("probe", "walk")
STANDING_EYE = 1.62  # hauteur des yeux debout (accroupi : 1,27), comme ``screen_target``
PLAYER_HEIGHT = 1.8
PLAYER_HALF_WIDTH = 0.3
PROBE_RANGE = 20.0  # portée du bloc visé de F3, confirmée en jeu (10.85)
MIN_SEGMENT = 0.1  # longueur minimale du rayon dans une case pour la dire vide (arrondi des angles de F3 : 0,1°)
ON_GROUND = 1e-3  # pieds à une hauteur entière : le joueur repose sur la case du dessous
PARTIAL_STEP = 0.6  # hauteur franchie sans saut (constante vanilla) : lit 9/16, dalle 1/2, tapis 1/16
FLOOR_TOLERANCE = 0.05


def floor_level(y):
    """Plancher (hauteur entière) d'un joueur dont les pieds sont à ``y`` : sur le plancher lui-même ou sur un
    demi-bloc posé dessus (lit, dalle), franchi sans saut."""
    return math.floor(y + FLOOR_TOLERANCE)


def same_floor(y, level, *, tolerance=FLOOR_TOLERANCE):
    """Vrai si des pieds à ``y`` reposent sur le plancher ``level`` ou sur un demi-bloc posé dessus (au plus
    ``PARTIAL_STEP``) : ni chute, ni montée d'un bloc."""
    return level - tolerance <= y <= level + PARTIAL_STEP + tolerance
MAX_COORD = 30_000_000


@dataclass(frozen=True)
class Cell:
    state: str
    block: str | None
    observed_at: float  # heure murale (s)
    source: str
    confirmations: int = 1
    contradictions: int = 0

    def __post_init__(self):
        if (self.state not in STATES or self.source not in SOURCES
                or self.block is not None and (self.state != SOLID or not isinstance(self.block, str) or not self.block)
                or type(self.confirmations) is not int or self.confirmations < 1
                or type(self.contradictions) is not int or self.contradictions < 0
                or type(self.observed_at) not in (int, float) or not math.isfinite(self.observed_at)):
            raise Uncertain("Case de terrain invalide.")


def _key(cell):
    if (not isinstance(cell, (tuple, list)) or len(cell) != 3 or not all(type(c) is int for c in cell)
            or any(abs(c) > MAX_COORD for c in cell)):
        raise Uncertain("Coordonnées de case invalides.")
    return tuple(cell)


def direction(yaw, pitch):
    """Vecteur unitaire du regard (convention du jeu : lacet 0 vers +Z, 90 vers -X ; tangage positif vers le bas)."""
    yaw_r, pitch_r = math.radians(yaw), math.radians(pitch)
    return (-math.sin(yaw_r) * math.cos(pitch_r), -math.sin(pitch_r), math.cos(yaw_r) * math.cos(pitch_r))


def _box_entry(origin, ray, cell):
    """Distance d'entrée du rayon dans la case ``cell`` (``None`` s'il ne la traverse pas)."""
    t_min, t_max = 0.0, math.inf
    for axis in range(3):
        low, high = cell[axis], cell[axis] + 1
        if abs(ray[axis]) < 1e-12:
            if not low <= origin[axis] <= high:
                return None
            continue
        t1, t2 = (low - origin[axis]) / ray[axis], (high - origin[axis]) / ray[axis]
        t_min, t_max = max(t_min, min(t1, t2)), min(t_max, max(t1, t2))
    return t_min if t_min <= t_max else None


def traversed(origin, ray, end):
    """Cases traversées par le rayon de ``origin`` sur la longueur ``end`` : ``[(case, longueur dans la case)]``,
    dans l'ordre (parcours de grille d'Amanatides et Woo)."""
    cell = [math.floor(c) for c in origin]
    step, t_next, t_delta = [], [], []
    for axis in range(3):
        if ray[axis] > 0:
            step.append(1)
            t_next.append((cell[axis] + 1 - origin[axis]) / ray[axis])
            t_delta.append(1 / ray[axis])
        elif ray[axis] < 0:
            step.append(-1)
            t_next.append((origin[axis] - cell[axis]) / -ray[axis])
            t_delta.append(-1 / ray[axis])
        else:
            step.append(0)
            t_next.append(math.inf)
            t_delta.append(math.inf)
    out, t = [], 0.0
    while t < end:
        axis = min(range(3), key=lambda a: t_next[a])
        leave = min(t_next[axis], end)
        out.append((tuple(cell), leave - t))
        t = leave
        if t >= end:
            break
        cell[axis] += step[axis]
        t_next[axis] += t_delta[axis]
    return out


class TerrainMap:
    """Cases connues d'un monde et d'une dimension ; ``changes`` liste les cases modifiées depuis le dernier
    ``take_changes`` (pour l'enregistrement)."""

    def __init__(self, cells=None):
        self.cells = {}
        self._changed = set()
        for key, cell in (cells or {}).items():
            if not isinstance(cell, Cell):
                raise Uncertain("Case de terrain invalide.")
            self.cells[_key(key)] = cell

    def __len__(self):
        return len(self.cells)

    def get(self, key):
        return self.cells.get(_key(key))

    def take_changes(self):
        changed = {key: self.cells[key] for key in self._changed}
        self._changed = set()
        return changed

    def observe(self, key, state, block, at, source):
        """Intègre une observation d'une case ; rend ``new``, ``confirmed``, ``replaced`` ou ``doubtful``."""
        key = _key(key)
        new = Cell(state, block, at, source)
        old = self.cells.get(key)
        if old is None:
            outcome, cell = "new", new
        elif old.state == state and (state == EMPTY or block is None or old.block in (None, block)):
            outcome = "confirmed"
            cell = replace(old, observed_at=max(old.observed_at, at), confirmations=old.confirmations + 1,
                           block=old.block or block, source=source if source == "probe" else old.source,
                           contradictions=0 if state == SOLID and source == "probe" else old.contradictions)
        elif state == SOLID:
            outcome, cell = "replaced", replace(new, contradictions=old.contradictions + 1)
        else:  # vide traversé contre bloc connu : jamais remplacé, seulement douteux
            outcome = "doubtful"
            cell = replace(old, contradictions=old.contradictions + 1)
        self.cells[key] = cell
        self._changed.add(key)
        return outcome

    def cleared(self, key, at):
        """Case **prouvée vide** par un cassage confirmé : remplace toute connaissance antérieure (bloc plein connu,
        doute) par « vide » ; ``observe`` ne le permettrait pas (un vide contre un bloc connu reste douteux)."""
        key = _key(key)
        self.cells[key] = Cell(EMPTY, None, at, "probe")
        self._changed.add(key)

    def probe(self, eye, yaw, pitch, hit, block_id, at):
        """Une sonde : l'œil ``eye`` (position F3 + hauteur des yeux), le regard, le bloc visé ``hit`` et son
        identifiant. Le bloc visé doit être sur le rayon et dans la portée de F3 ; les cases traversées avant lui
        (sur au moins ``MIN_SEGMENT``) sont vides. Rend ``{case: issue}``."""
        hit = _key(hit)
        if not isinstance(block_id, str) or not block_id:
            raise Uncertain("Sonde sans identifiant de bloc visé.")
        ray = direction(yaw, pitch)
        entry = _box_entry(eye, ray, hit)
        if entry is None or entry > PROBE_RANGE + 1e-9:
            raise Uncertain("Le bloc visé n'est pas sur le rayon du regard dans la portée de F3.")
        outcomes = {}
        for cell, length in traversed(eye, ray, entry):
            if cell != hit and length >= MIN_SEGMENT:
                outcomes[cell] = self.observe(cell, EMPTY, None, at, "probe")
        outcomes[hit] = self.observe(hit, SOLID, block_id, at, "probe")
        return outcomes

    def record(self, reading, at, *, eye_height=STANDING_EYE):
        """Intègre une lecture (``TrackReading`` de la lecture réduite, ou tout objet aux mêmes champs) : la position
        prouve la marche, le bloc visé validé fait une sonde. Une lecture inutilisable n'apprend rien (``{}``) ; un
        bloc visé inconnu ou incohérent n'apprend que la marche. ``eye_height`` : 1,62 debout, 1,27 accroupi."""
        if not reading.usable:
            return {}
        outcomes = dict(self.walked(reading.position.value, at))
        target, block = reading.target_block, reading.target_id
        if target.ok and target.value is not None and block.ok and block.value:
            x, y, z = reading.position.value
            outcomes.update(self.probe((x, y + eye_height, z), reading.yaw.value, reading.pitch.value,
                                       tuple(target.value), block.value, at))
        return outcomes

    def walked(self, position, at):
        """Preuve d'une marche surveillée : les cases occupées par le corps du joueur sont vides ; s'il repose sur
        une hauteur entière et que son corps ne couvre qu'une colonne, la case sous ses pieds est pleine (identifiant
        inconnu). ``{case: issue}``."""
        x, y, z = position
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in position):
            raise Uncertain("Position de marche invalide.")
        columns = {(math.floor(cx), math.floor(cz))
                   for cx in (x - PLAYER_HALF_WIDTH + 1e-6, x + PLAYER_HALF_WIDTH - 1e-6)
                   for cz in (z - PLAYER_HALF_WIDTH + 1e-6, z + PLAYER_HALF_WIDTH - 1e-6)}
        grounded = y - math.floor(y) < ON_GROUND or math.ceil(y) - y < ON_GROUND
        base = round(y) if grounded else math.floor(y) + 1  # une dalle sous les pieds : case des pieds non vide
        top = math.floor(y + PLAYER_HEIGHT - 1e-6)
        outcomes = {}
        for cx, cz in sorted(columns):
            for cy in range(base, top + 1):
                outcomes[(cx, cy, cz)] = self.observe((cx, cy, cz), EMPTY, None, at, "walk")
            # Sol prouvé seulement si le corps ne couvre qu'une colonne : au bord d'un trou (accroupi), le corps
            # chevauche deux colonnes et une seule le porte (essai des marches, 10.92).
            if grounded and len(columns) == 1:
                outcomes[(cx, base - 1, cz)] = self.observe((cx, base - 1, cz), SOLID, None, at, "walk")
        return outcomes

    def classify(self, feet):
        """État d'une case où poser les pieds : ``blocked`` (bloc dans le corps), ``hole`` (rien sous les pieds :
        trou ou eau), ``walkable`` (sol plein et deux cases vides au-dessus), sinon ``unknown`` (case absente ou
        douteuse)."""
        x, y, z = _key(feet)
        floor, body, head = self.cells.get((x, y - 1, z)), self.cells.get((x, y, z)), self.cells.get((x, y + 1, z))
        for cell in (body, head):
            if cell is not None and cell.state == SOLID and cell.contradictions == 0:
                return "blocked"
        if floor is not None and floor.state == EMPTY:
            return "hole"
        if any(cell is None or cell.contradictions for cell in (floor, body, head)):
            return "unknown"
        return "walkable" if floor.state == SOLID and body.state == EMPTY and head.state == EMPTY else "unknown"

    def summary(self):
        """Comptes et étendue (sans coordonnées individuelles)."""
        states = {state: 0 for state in STATES}
        doubtful = 0
        for cell in self.cells.values():
            states[cell.state] += 1
            doubtful += cell.contradictions > 0
        bounds = None
        if self.cells:
            keys = list(self.cells)
            bounds = [[min(k[a] for k in keys) for a in range(3)], [max(k[a] for k in keys) for a in range(3)]]
        return {"cells": len(self.cells), **states, "doubtful": doubtful, "bounds": bounds}
