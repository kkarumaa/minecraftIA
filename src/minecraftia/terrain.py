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

Blocs reconnus par leur identifiant (lot A du déplacement, listes minimales et extensibles, aucun modpack codé) :

- **blocs partiels** (``PARTIAL_HEIGHTS``, suffixe ou nom du chemin de l'identifiant, quel que soit l'espace de noms) :
  tapis, plaques de pression, lits (hauteur connue, au plus ``PARTIAL_STEP`` : franchis sans saut), dalles et couches
  de neige (hauteur **inconnue** : F3 ne rend pas l'état ``type=bottom|top|double`` au lecteur ; une dalle peut être
  basse, haute ou double). Une hauteur inconnue n'est jamais un pari : la case se classe ``unknown`` (marche accroupie,
  surveillance de ``y``) ;
- **blocs dangereux** (``HAZARD_BLOCKS``, identifiants complets) : jamais pris comme sol ni traversés (``hazard``) ;
- tout autre identifiant, ou un bloc plein sans identifiant (preuve de marche), reste un **bloc plein**. Les feuillages
  (``*_leaves``) sont des blocs pleins : obstacle au niveau du corps, sol acceptable dessus.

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
# Visés seulement par leur base, d'un seizième de bloc : un regard qui passe au-dessus dit la case vide (1.20.6).
FLAT_BLOCKS = frozenset({"minecraft:fire", "minecraft:soul_fire"})
EDGE = 0.01  # blocs : arrondi de F3 au bord d'une colonne
PROBE_RANGE = 20.0  # portée du bloc visé de F3, confirmée en jeu (10.85)
FAR_MARGIN = 0.1  # bloc : écart admis entre le rayon et un bloc visé lointain (arrondi des angles, ``near_ray``)
NEAR_RANGE = 8.0  # blocs : début d'un tel rayon, où l'arrondi ne déplace pas le regard de plus de 1 cm
MIN_SEGMENT = 0.1  # longueur minimale du rayon dans une case pour la dire vide (arrondi des angles de F3 : 0,1°)
ON_GROUND = 1e-3  # pieds à une hauteur entière : le joueur repose sur la case du dessous
PARTIAL_STEP = 0.6  # hauteur franchie sans saut (constante vanilla) : lit 9/16, dalle 1/2, tapis 1/16
FLOOR_TOLERANCE = 0.05


# Chute bornée d'une marche (``step_segment``) : au plus ``MAX_DROP`` blocs, vers une colonne connue praticable dont
# les cases de chute sont connues vides. Vanilla : dégâts de chute au-delà de 3 blocs (``ceil(chute - 3)``) ; 3, la
# plus haute chute sans dégâts, est retenu par décision du joueur (2026-12-18). **À qualifier en jeu.**
MAX_DROP = 3

# Blocs partiels : chemin de l'identifiant (sans espace de noms) -> (hauteur minimale, hauteur maximale) possibles de la
# surface sur laquelle le joueur se tient. Clés commençant par « _ » : suffixes ; sinon nom exact.
PARTIAL_HEIGHTS = {
    "_carpet": (1 / 16, 1 / 16),
    "_pressure_plate": (0.0, 1 / 16),  # aucune collision ; au plus son épaisseur
    "_bed": (9 / 16, 9 / 16),  # qualifié en jeu (10.93)
    "_slab": (0.5, 1.0),  # basse, haute ou double : état non lu par F3
    "snow": (0.0, 7 / 8),  # couches de neige (1 à 8) : hauteur de collision (couches - 1) / 8
}
# Blocs dangereux (dégâts au contact ou piège) : identifiants complets, liste extensible.
HAZARD_BLOCKS = frozenset({
    "minecraft:magma_block", "minecraft:fire", "minecraft:soul_fire", "minecraft:campfire", "minecraft:soul_campfire",
    "minecraft:cactus", "minecraft:sweet_berry_bush", "minecraft:powder_snow", "minecraft:pointed_dripstone",
    "minecraft:wither_rose", "minecraft:lava", "minecraft:lava_cauldron", "minecraft:cobweb",
})


def partial_height(block_id):
    """``(min, max)`` des hauteurs possibles d'un bloc partiel connu par son identifiant, ``None`` pour un bloc plein
    (identifiant inconnu ou absent : toujours plein, échec fermé)."""
    if not isinstance(block_id, str) or not block_id:
        return None
    path = block_id.rpartition(":")[2]
    if path in PARTIAL_HEIGHTS and not path.startswith("_"):
        return PARTIAL_HEIGHTS[path]
    for suffix, heights in PARTIAL_HEIGHTS.items():
        if suffix.startswith("_") and path.endswith(suffix):
            return heights
    return None


def is_hazard(block_id):
    """Vrai pour un bloc dangereux connu (``HAZARD_BLOCKS``)."""
    return isinstance(block_id, str) and block_id in HAZARD_BLOCKS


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
    if isinstance(cell, (tuple, list)) and len(cell) == 3:
        x, y, z = cell  # sans générateur : appelée des centaines de milliers de fois par choix de trajet
        if (type(x) is int and type(y) is int and type(z) is int and -MAX_COORD <= x <= MAX_COORD
                and -MAX_COORD <= y <= MAX_COORD and -MAX_COORD <= z <= MAX_COORD):
            return tuple(cell)
    raise Uncertain("Coordonnées de case invalides.")


def direction(yaw, pitch):
    """Vecteur unitaire du regard (convention du jeu : lacet 0 vers +Z, 90 vers -X ; tangage positif vers le bas)."""
    yaw_r, pitch_r = math.radians(yaw), math.radians(pitch)
    return (-math.sin(yaw_r) * math.cos(pitch_r), -math.sin(pitch_r), math.cos(yaw_r) * math.cos(pitch_r))


def _box_entry(origin, ray, cell, margin=0.0):
    """Distance d'entrée du rayon dans la case ``cell``, élargie de ``margin`` (``None`` s'il ne la traverse pas)."""
    t_min, t_max = 0.0, math.inf
    for axis in range(3):
        low, high = cell[axis] - margin, cell[axis] + 1 + margin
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


def _empties(eye, ray, end, bob):
    """Cases traversées sur au moins ``MIN_SEGMENT``. ``bob`` : écart possible entre la hauteur lue et celle du rayon
    (nageur qui oscille) ; seules restent alors les cases traversées aussi de plus haut et de plus bas d'autant."""
    out = [cell for cell, length in traversed(eye, ray, end) if length >= MIN_SEGMENT]
    for shift in (bob, -bob) if bob else ():
        kept = {cell for cell, length in traversed((eye[0], eye[1] + shift, eye[2]), ray, end) if length >= MIN_SEGMENT}
        out = [cell for cell in out if cell in kept]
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
        """Intègre une observation d'une case ; rend ``new``, ``confirmed``, ``replaced``, ``doubtful`` ou ``kept``
        (rayon passé au-dessus d'un bloc partiel connu)."""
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
            outcome = "replaced"
            cell = new if block in FLAT_BLOCKS and old.state == EMPTY else replace(
                new, contradictions=old.contradictions + 1)
        elif (partial_height(old.block) is not None or old.block in FLAT_BLOCKS) and source == "probe":
            # Un rayon passe au-dessus d'un bloc partiel connu (tapis, dalle basse) sans le toucher : attendu, aucune
            # contradiction ; la case garde son bloc (une nouvelle sonde positive ou un cassage la change).
            outcome, cell = "kept", old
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

    def placed(self, key, block, at):
        """Case **prouvée pleine** par une pose ou lue sous les pieds : remplace ce qui en était connu."""
        key = _key(key)
        self.cells[key] = Cell(SOLID, block, at, "probe")
        self._changed.add(key)

    def probe(self, eye, yaw, pitch, hit, block_id, at, *, bob=0.0):
        """Une sonde : l'œil ``eye`` (position F3 + hauteur des yeux), le regard, le bloc visé ``hit`` et son
        identifiant. Le bloc visé doit être sur le rayon et dans la portée de F3 ; les cases traversées avant lui
        (sur au moins ``MIN_SEGMENT``) sont vides. ``bob`` : voir ``_empties``. Rend ``{case: issue}``."""
        hit = _key(hit)
        if not isinstance(block_id, str) or not block_id:
            raise Uncertain("Sonde sans identifiant de bloc visé.")
        ray = direction(yaw, pitch)
        entry = _box_entry(eye, ray, hit)
        if entry is None or entry > PROBE_RANGE + 1e-9:
            raise Uncertain("Le bloc visé n'est pas sur le rayon du regard dans la portée de F3.")
        outcomes = {}
        for cell in _empties(eye, ray, entry, bob):
            if cell != hit:
                outcomes[cell] = self.observe(cell, EMPTY, None, at, "probe")
        above = hit[0], hit[1] + 1, hit[2]
        if above in outcomes and getattr(self.cells.get(above), "block", None) in FLAT_BLOCKS and (
                eye[1] + ray[1] * entry >= above[1] - 1e-6):
            self.cleared(above, at)  # le dessus du bloc visé est vu : le feu qui y brûlait est éteint
        outcomes[hit] = self.observe(hit, SOLID, block_id, at, "probe")
        return outcomes

    def clear_ray(self, eye, yaw, pitch, at, *, bob=0.0):
        """Regard **prouvé sans bloc visé** : les cases traversées jusqu'à la portée de F3 sont vides."""
        return {cell: self.observe(cell, EMPTY, None, at, "probe")
                for cell in _empties(eye, direction(yaw, pitch), PROBE_RANGE, bob)}

    def near_ray(self, eye, yaw, pitch, hit, at):
        """Bloc visé **lointain** que ``probe`` refuse parce que l'arrondi des angles fait passer le rayon à côté (sol
        rasant) : le début du rayon, jusqu'à ``NEAR_RANGE`` et un bloc au moins avant lui, est tout de même vide. Le
        bloc visé n'est pas appris. ``{}`` s'il est proche ou à plus de ``FAR_MARGIN`` du rayon."""
        ray = direction(yaw, pitch)
        entry = _box_entry(eye, ray, _key(hit), FAR_MARGIN)
        if entry is None or entry < NEAR_RANGE + 1:
            return {}
        return {cell: self.observe(cell, EMPTY, None, at, "probe")
                for cell, length in traversed(eye, ray, NEAR_RANGE) if length >= MIN_SEGMENT}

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
            # chevauche deux colonnes et une seule le porte (essai des marches, 10.92). Tout au bout, F3 arrondit la
            # position et le corps semble n'en couvrir qu'une, celle du vide ou de la lave (vu en jeu) : marge.
            if grounded and len(columns) == 1 and all(
                    PLAYER_HALF_WIDTH + EDGE <= value - math.floor(value) <= 1 - PLAYER_HALF_WIDTH - EDGE
                    for value in (x, z)):
                outcomes[(cx, base - 1, cz)] = self.observe((cx, base - 1, cz), SOLID, None, at, "walk")
        return outcomes

    def classify(self, feet):
        """État d'une case où poser les pieds : ``hazard`` (bloc dangereux connu au sol, au corps ou à la tête),
        ``blocked`` (bloc dans le corps), ``hole`` (rien sous les pieds : trou ou eau), ``walkable`` (sol plein et deux
        cases vides au-dessus), sinon ``unknown`` (case absente ou douteuse).

        Bloc partiel connu par son identifiant (``partial_height``) : dans la case du corps, il **est** le sol (joueur
        à moins de ``PARTIAL_STEP`` au-dessus du plancher, franchi sans saut) ; la tête dépasse alors dans la case
        ``y + 2``, qui doit être vide. Hauteur inconnue (dalle, neige) : ``unknown``. Comme sol (case ``y - 1``), un
        bloc partiel ne porte pas les pieds à la hauteur ``y`` (sauf dalle haute, non lue) : ``unknown``. Limite : la
        hauteur réelle d'une dalle (basse, haute, double) n'est pas lue par F3 ; elle est donc toujours traitée comme
        inconnue (marche accroupie, surveillance de ``y``), jamais comme un pari."""
        x, y, z = _key(feet)
        floor, body, head = self.cells.get((x, y - 1, z)), self.cells.get((x, y, z)), self.cells.get((x, y + 1, z))
        if any(cell is not None and cell.state == SOLID and is_hazard(cell.block) for cell in (floor, body, head)):
            return "hazard"  # même douteux : jamais un pari sur un bloc dangereux
        if head is not None and head.state == SOLID and head.contradictions == 0:
            return "blocked"
        if body is not None and body.state == SOLID and body.contradictions == 0:
            heights = partial_height(body.block)
            if heights is None or heights[0] > PARTIAL_STEP:
                return "blocked"
            above = self.cells.get((x, y + 2, z))
            if above is not None and above.state == SOLID and above.contradictions == 0:
                return "blocked" if heights[0] > 0 else "unknown"
            if is_hazard(getattr(above, "block", None)):
                return "hazard"
            if heights[1] > PARTIAL_STEP or head is None or head.contradictions or (
                    heights[1] > 0 and (above is None or above.state != EMPTY or above.contradictions)):
                return "unknown"
            return "walkable" if head.state == EMPTY else "unknown"
        if floor is not None and floor.state == EMPTY:
            return "hole"
        if any(cell is None or cell.contradictions for cell in (floor, body, head)):
            return "unknown"
        if partial_height(floor.block) is not None:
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
