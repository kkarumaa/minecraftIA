"""Itinéraire vers une station sur la carte du terrain (DP2 du déplacement, docs/deplacement.md). Pur : aucune lecture,
aucune entrée.

A* sur les cases des pieds ``(x, y, z)`` : une colonne connue comme trou, obstacle ou danger est évitée, une colonne
inconnue est permise (le tronçon y passera accroupi) mais coûte plus ; une marche relie deux hauteurs voisines quand la
carte la prouve : montée d'un bloc (saut), descente de 1 à ``MAX_DROP`` blocs (chute bornée, cases de chute connues
vides, arrivée connue praticable). Les escaliers naturels s'enchaînent marche après marche. Seul le **prochain pas**
est rendu : le but relit la position et la carte après chaque pas et replanifie.

``Ground`` (cases permises et pas possibles) sert aussi à ``travel``, qui y ajoute la nage.
"""

import heapq
import math

from .approach import APPROACH_REACH, SEGMENT_MAX, SEGMENT_MIN
from .footing import landing_refusal, slide_refusal
from .interactions import near
from .screen_walk import SNEAKING, STANDING, choose_mode, longest, swept_columns
from .state import Uncertain
from .terrain import EMPTY, MAX_DROP, SOLID, STANDING_EYE, floor_level, same_floor, traversed

STEP_COST = 2.0  # une marche d'un bloc : une action de plus, plus lente qu'un pas à plat
DROP_COST = 1.0  # par bloc de chute au-delà du premier (préférer une descente douce à une chute)
UNKNOWN_COST = 1.5  # une colonne inconnue coûte plus qu'une colonne connue praticable (marche accroupie, découverte)
# Rayon de recherche autour du départ (colonnes) et plafond de nœuds : 64 colonnes couvrent le diamètre d'une zone de
# 32 blocs de rayon, ou le rayon d'une zone de 64 depuis son origine (``Config.load`` borne aujourd'hui le rayon à 20) ;
# 30 000 nœuds couvrent les 16 641 colonnes d'un tel carré sur plusieurs hauteurs. Mesuré en simulation : trajet de
# 47 blocs avec relief ≈ 0,1 s ; échec (aucun itinéraire, terrain inconnu autour) ≈ 0,7 s.
ROUTE_RADIUS = 64
ROUTE_MAX_NODES = 30_000
NEIGHBOURS = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))


class _At:
    def __init__(self, position):
        self.position = position


def _centre(node):
    return (node[0] + 0.5, node[1], node[2] + 0.5)


def visible(terrain, position, block, *, eye=STANDING_EYE, graze=0.05):
    """Vrai si aucune case connue pleine ne coupe la ligne de l'œil (pieds ``position`` + ``eye``) au centre de
    ``block`` (la visée vise ce centre). Une case inconnue ne cache rien (la visée relira le bloc visé) ; une case
    seulement effleurée (moins de ``graze`` bloc de rayon) est ignorée."""
    origin = (position[0], position[1] + eye, position[2])
    centre = tuple(value + 0.5 for value in block)
    distance = math.dist(origin, centre)
    if distance < 1e-6:
        return True
    ray = tuple((c - o) / distance for o, c in zip(origin, centre, strict=True))
    for cell, length in traversed(origin, ray, distance):
        if cell == tuple(block):
            return True
        if length >= graze and _solid(terrain, cell):
            return False
    return True


def next_column(terrain, position, block, **options):
    """Colonne ``(x, z)`` d'arrivée du prochain tronçon en ligne droite (même hauteur) : ``next_move`` sans marche d'un
    bloc."""
    return tuple(next_move(terrain, position, block, steps=False, **options)[1])


def _solid(terrain, key):
    cell = terrain.get(key)
    return cell is not None and cell.state == SOLID and cell.contradictions == 0


def drop_clear(terrain, start, to):
    """Motif de refus d'une descente de ``start`` (case des pieds ``(x, y, z)``) vers ``to`` (case des pieds à
    l'arrivée, colonne voisine), ou ``None`` si la carte la prouve : chute d'au plus ``MAX_DROP`` blocs, colonne
    d'arrivée connue praticable, cases que le corps traverse en tombant connues vides (pas seulement « non pleines »),
    case au-dessus de la tête à la hauteur de départ non connue pleine. Motifs : ``drop_too_high``, ``unknown_ground``,
    ``hazard_on_path``, ``blocked_on_path``."""
    drop = start[1] - to[1]
    if drop < 1:
        return None
    if drop > MAX_DROP:
        return "drop_too_high"
    state = terrain.classify(to)
    if state == "hazard":
        return "hazard_on_path"
    if state != "walkable":
        return "unknown_ground"
    x, z = to[0], to[2]
    if _solid(terrain, (x, start[1] + 1, z)):
        return "blocked_on_path"
    for level in range(to[1] + 2, start[1] + 1):  # du dessus de la tête à l'arrivée jusqu'aux pieds au départ
        cell = terrain.get((x, level, z))
        if cell is None or cell.state != EMPTY or cell.contradictions:
            return "unknown_ground"
    return None


class Ground:
    """Cases des pieds permises et pas possibles autour de ``origin`` vers ``block``. ``stand`` faux : le joueur n'est
    pas posé en ``origin`` (dans l'eau), qui n'est alors permise que si la carte l'admet."""

    def __init__(self, terrain, origin, block, *, contains=None, reach=APPROACH_REACH, radius=ROUTE_RADIUS, steps=True,
                 arrive=None, stand=True):
        self.terrain, self.origin, self.block = terrain, origin, block
        self.contains, self.reach, self.radius = contains, reach, radius
        self.steps, self.arrive, self.stand = steps, arrive, stand
        self.station = (block[0], block[2])
        self.states = {}

    def state(self, node):
        if node not in self.states:
            self.states[node] = self.terrain.classify(node)
        return self.states[node]

    def inside(self, node):
        """Dans le rayon de recherche et dans les limites de l'appelant (zone)."""
        if abs(node[0] - self.origin[0]) > self.radius or abs(node[2] - self.origin[2]) > self.radius:
            return False
        return self.contains is None or self.contains(_centre(node))

    def allowed(self, node):
        return not (self.arrive is None and (node[0], node[2]) == self.station) and self.inside(node)

    def passable(self, node):
        return self.stand and node == self.origin or (
            self.state(node) in ("walkable", "unknown") and self.allowed(node))

    def neighbours(self, node):
        cx, level, cz = node
        terrain = self.terrain
        for dx, dz in NEIGHBOURS:
            other = (cx + dx, level, cz + dz)
            if not self.passable(other):
                continue
            if dx and dz and not (self.passable((cx + dx, level, cz)) and self.passable((cx, level, cz + dz))):
                continue  # pas de coin coupé entre deux obstacles
            yield other, math.hypot(dx, dz) * (UNKNOWN_COST if self.state(other) == "unknown" else 1.0)
        if not self.steps:
            return
        for dx, dz in NEIGHBOURS[:4]:
            nx, nz = cx + dx, cz + dz
            up = (nx, level + 1, nz)
            if (_solid(terrain, (nx, level, nz)) and self.state(up) in ("walkable", "unknown") and self.allowed(up)
                    and not _solid(terrain, (cx, level + 2, cz)) and landing_refusal(terrain, node, up) is None):
                yield up, STEP_COST
            for drop in range(1, MAX_DROP + 1):
                down = (nx, level - drop, nz)
                if self.allowed(down) and self.state(down) == "walkable" and drop_clear(terrain, node, down) is None:
                    if landing_refusal(terrain, node, down) is None:  # une glace connue exige sa distance d'arrêt
                        yield down, STEP_COST + DROP_COST * (drop - 1)
                    break  # la première hauteur praticable porte le joueur : il ne tombe pas plus bas

    def goal(self, node):
        if self.arrive is not None:
            return bool(self.arrive(_centre(node)))
        block = self.block
        horizontal = math.dist((node[0] + 0.5, node[2] + 0.5), (block[0] + 0.5, block[2] + 0.5))
        return ((node[0], node[2]) != self.station and horizontal <= self.reach and near(_At(_centre(node)), block)
                and visible(self.terrain, _centre(node), block))

    def estimate(self, node):
        return max(0.0, math.hypot(node[0] - self.station[0], node[2] - self.station[1]) - self.reach)

    def first_move(self, position, path, max_length=SEGMENT_MAX):
        """Premier pas de ``path`` (cases des pieds, départ compris) : ``next_move`` en décrit les formes."""
        x, _, z = position
        feet = path[0][1]
        if len(path) > 1 and path[1][1] != feet:
            return "step_segment", list(path[1])
        level_run = []
        for node in path[1:]:
            if node[1] != feet:
                break
            level_run.append(node)
        for node in reversed(level_run):  # le point le plus lointain qu'un tronçon droit atteint sans obstacle
            end = (node[0] + 0.5, node[2] + 0.5)
            length = math.dist((x, z), end)
            if not SEGMENT_MIN <= length <= max_length:
                continue
            if (all(self.passable((cx, feet, cz)) for cx, cz in swept_columns(position, end))
                    and slide_refusal(self.terrain, position, end) is None and self._in_time(position, end, length)):
                return "walk_segment", [node[0], node[2]]
        raise Uncertain("no_clear_segment: aucun tronçon dégagé vers le premier point de l'itinéraire.")

    def _in_time(self, position, end, length):
        """Le marcheur accepte-t-il cette longueur ? Accroupi (sol inconnu sous le tronçon ou juste après), il est trois
        fois plus lent : un tronçon admis debout dépasserait sa borne de durée et serait toujours refusé."""
        if length <= longest(SNEAKING):
            return True
        try:
            return choose_mode(self.terrain, position, end) == STANDING and length <= longest(STANDING)
        except Uncertain:  # sol inconnu : la marche se fera accroupie
            return False


def standing_origin(position, steps=True):
    """``(case des pieds, marches permises)`` d'un joueur posé ; ``Uncertain`` hors d'un plancher."""
    x, y, z = position
    feet = floor_level(y)
    if not same_floor(y, feet):
        raise Uncertain("unknown_ground: départ hors d'un plancher (saut, chute).")
    if y - feet > 1e-3:
        steps = False  # sur un demi-bloc (lit, dalle) : marche d'un bloc impossible d'ici, tronçons seulement
    return (math.floor(x), feet, math.floor(z)), steps


def next_move(terrain, position, block, *, contains=None, reach=APPROACH_REACH, max_length=SEGMENT_MAX,
              radius=ROUTE_RADIUS, max_nodes=ROUTE_MAX_NODES, steps=True, arrive=None):
    """Prochain pas vers une colonne d'où ``block`` est à portée : ``("walk_segment", [x, z])`` (ligne droite à la même
    hauteur, le point dégagé le plus lointain) ou ``("step_segment", [x, y, z])`` (colonne voisine de côté, un bloc plus
    haut, ou de 1 à ``MAX_DROP`` blocs plus bas ; ``steps`` les permet).

    Montée : le bloc de la marche est connu plein, le corps passe au-dessus (cases non connues pleines), la case
    au-dessus de la tête au départ n'est pas connue pleine. Descente : ``drop_clear`` (colonne d'arrivée connue
    praticable, cases de chute connues vides ; jamais une chute dans l'inconnu). ``terrain`` : ``TerrainMap`` ;
    ``contains`` : ``(x, y, z) -> bool``, arrivées permises (zone de la session). ``Uncertain`` : départ hors d'une
    hauteur entière, aucun itinéraire sur la carte (``no_route``), ou aucun tronçon dégagé vers le premier point.

    ``arrive`` (facultatif) : ``(x, y, z) -> bool`` sur le centre d'une colonne d'arrivée (``y`` : hauteur des pieds) ;
    remplace le critère « ``block`` à portée et visible » et permet de se tenir dans la colonne de ``block`` (objets
    tombés d'un bloc cassé). Absent : comportement inchangé."""
    origin, steps = standing_origin(position, steps)
    ground = Ground(terrain, origin, block, contains=contains, reach=reach, radius=radius, steps=steps, arrive=arrive)
    path = _astar(origin, ground.neighbours, ground.goal, ground.estimate, max_nodes)
    if path is None:
        raise Uncertain("no_route: aucun itinéraire praticable connu vers la station.")
    return ground.first_move(position, path, max_length)


def _astar(origin, neighbours, goal, estimate, max_nodes):
    if goal(origin):
        return [origin]
    best = {origin: 0.0}
    parent = {}
    queue = [(estimate(origin), 0.0, origin)]
    seen = 0
    while queue:
        _, spent, node = heapq.heappop(queue)
        if spent > best.get(node, math.inf):
            continue
        if goal(node):
            path = [node]
            while path[-1] in parent:
                path.append(parent[path[-1]])
            return path[::-1]
        seen += 1
        if seen > max_nodes:
            return None
        for other, step in neighbours(node):
            total = spent + step
            if total < best.get(other, math.inf):
                best[other], parent[other] = total, node
                heapq.heappush(queue, (total + estimate(other), total, other))
    return None


__all__ = ["Ground", "drop_clear", "next_column", "next_move", "standing_origin", "visible"]
