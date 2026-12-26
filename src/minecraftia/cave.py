"""Grottes noyées : décisions pures (SUB-04, docs/eau-et-bateaux.md, tâche D3). Aucune capture, aucune entrée :
``runtime.screen_cave`` lit et tient les touches.

Sous un plafond, remonter ne sauve pas : le salut est le chemin de retour vers le dernier air **prouvé**.

- ``plan_cave`` : passages d'une poche d'air connue à la suivante. Chaque case est de l'eau **vue** ; l'aller, l'examen
  de la poche et le retour entier tiennent ensemble dans la durée admise ;
- ``back_time`` : seul calcul du temps à garder pour revenir, commun au plan et à la surveillance ;
- ``way_refusal`` et ``body_refusal`` : le chemin, devant et derrière, reste connu et praticable à chaque lecture ;
- ``AirProof`` : une poche n'est crue que si l'air **lu** y remonte ou y reste plein ;
- ``Guide`` : touches et lacet pour suivre un chemin de cases, lecture par lecture.

Une « case » de chemin est celle des pieds ; le joueur nage debout et occupe aussi la case du dessus.
"""

import heapq
import math
from dataclasses import dataclass

from .air_watch import DOUBT_SECONDS, FULL_AIR
from .bubbles import LIFTS, PULLS, column_kind
from .screen_walk import heading
from .state import Uncertain
from .swim import (
    DEFAULT_SWIM_LIMITS,
    HEAD_OUT,
    HEAD_PROOF,
    NOT_SURFACED,
    RiseMonitor,
    SwimRefused,
    center,
    column_of,
    flat,
)
from .terrain import SOLID
from .water_map import DRY, REFUSED, UNKNOWN, USABLE, in_lava_margin, surface, water_known

CENTER, LEVEL, SHAFT, SURFACING = "center", "level", "shaft", "surfacing"
PROVEN, FALSE_POCKET = "proven", "false_pocket"
MOVES = ((1, 0, 0), (-1, 0, 0), (0, 0, 1), (0, 0, -1), (0, 1, 0), (0, -1, 0))


@dataclass(frozen=True)
class CaveLimits:
    """Bornes d'un passage. Vitesses et délais **mesurés en jeu** (10.152, 10.155 ; vanilla 1.20.6, solo) puis retenus
    plus lents : 1,9 bloc/s à plat, 3,4 en montant et 4,4 en descendant une fois lancé, 2 à 2,6 sur le premier bloc ;
    air vu remonter 0,35 s après la sortie de la tête. Les tolérances de conduite restent à qualifier."""

    speed: float = 1.8  # blocs/s à l'horizontale
    climb: float = 2.4  # blocs/s à la verticale, ``key.jump`` ou ``key.sneak`` tenue
    turn_seconds: float = 0.3  # s : s'orienter et prendre de la vitesse
    corner_seconds: float = 0.2  # s de plus par changement de direction
    dip: float = 1.0  # blocs à descendre depuis la surface avant de passer sous le bord
    rise: float = 0.4  # blocs à remonter pour sortir la tête, au bout du chemin
    check_seconds: float = 0.5  # s pour voir l'air remonter dans une poche
    release_seconds: float = 0.2  # pire relâchement de ``key.sneak`` avant la touche suivante
    reverse_seconds: float = 0.3  # s de plus pour perdre l'élan et finir un demi-tour
    margin_seconds: float = 0.5  # s : marge propre du retour
    glide_seconds: float = 0.2  # élan restant après un relâchement, en secondes à la vitesse lue
    speed_window: float = 0.12  # s de lectures pour mesurer la vitesse
    arrive: float = 0.15  # blocs du centre d'un coin
    arrive_speed: float = 0.6  # blocs/s au plus en y arrivant
    corridor: float = 0.45  # écart à la ligne avant demi-tour
    aim_tolerance: float = 3.0  # degrés
    push_tolerance: float = 12.0  # degrés : cap assez bon pour avancer
    block_window: float = 0.8  # s d'avance jugée
    block_min: float = 0.3  # blocs gagnés au moins pendant cette fenêtre
    fill_seconds: float = 10.0  # s au plus pour relire l'air plein
    min_hop: int = 2  # cases d'un passage trop court pour que l'air baisse : rien n'y prouverait l'air (vu en jeu)
    max_passages: int = 4  # passages au plus par demande
    max_bases: int = 40  # poches examinées au plus par plan
    max_nodes: int = 6000  # états examinés au plus par recherche
    return_tries: int = 4  # chemins de retour essayés au plus
    detour_seconds: float = 12.0  # s de trajet au plus d'un autre chemin de retour

    def __post_init__(self):
        if not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in vars(self).values()):
            raise Uncertain("Bornes de grotte noyée invalides.")


DEFAULT_CAVE_LIMITS = CaveLimits()


# -- cases ------------------------------------------------------------------------------------------------------------

def body_of(cells):
    """Cases que le joueur occupe en passant par ``cells`` (pieds) : pieds et tête, sans doublon."""
    return tuple(dict.fromkeys(part for x, y, z in cells for part in ((x, y, z), (x, y + 1, z))))


def cell_refusal(terrain, fluids, cell, deduced=()):
    """Motif qui interdit au joueur de nager debout dans ``cell`` (pieds), ou ``None``. Une case jamais vue ou douteuse
    n'est jamais empruntée. ``deduced`` (ici et dans tout ce module, D10) : eau déduite acceptée, comme
    ``water_map.water_known`` ; aucune par défaut."""
    x, y, z = cell
    body = (cell, (x, y + 1, z))
    known = [terrain.get(part) for part in body]
    if any(found is not None and found.state == SOLID for found in known):
        return "path_closed"
    if not all(water_known(fluids, part, deduced) for part in body):
        return "unseen_on_path"
    if in_lava_margin(terrain, fluids, body):
        return "hazard_on_path"
    if column_kind(terrain, fluids, (x, z), y + 1, bool(deduced)) in (PULLS, LIFTS):
        return "pull_on_path"
    return None


def way_refusal(terrain, fluids, cells, deduced=()):
    """Premier motif de ``cell_refusal`` le long de ``cells``, ou ``None``."""
    return next((code for cell in cells if (code := cell_refusal(terrain, fluids, cell, deduced)) is not None), None)


def body_refusal(terrain, fluids, position, deduced=()):
    """``unseen_cell`` si le corps déborde franchement sur une case dont on ne sait rien : 0,1 bloc sur les côtés,
    0,3 vers le haut. La tenue de hauteur monte jusqu'à 0,40 bloc en jeu, donc la tête de 0,20 dans la case du dessus ;
    au-dessus d'une eau connue sans bulles, cette case est de l'eau, de l'air, ou un plafond qui arrête le joueur."""
    x, y, z = position
    reach = 0.2
    for cx in {math.floor(x - reach), math.floor(x + reach)}:
        for cz in {math.floor(z - reach), math.floor(z + reach)}:
            for cy in range(math.floor(y + 0.1), math.floor(y + 1.5) + 1):
                cell = cx, cy, cz
                state, known = fluids.state(cell), terrain.get(cell)
                if state == DRY:
                    break  # hors de l'eau : rien n'est à nager au-dessus
                if (state == UNKNOWN and (known is None or known.state != SOLID)
                        and not water_known(fluids, cell, deduced)):
                    return "unseen_cell"
    return None


def under(water):
    """Case des pieds d'un joueur dont la tête sort à la surface de la case d'eau ``water``."""
    return water[0], water[1] - 1, water[2]


def pocket_refusal(terrain, fluids, water, deduced=()):
    """Motif qui empêche de viser la case d'eau ``water`` comme poche d'air, ou ``None``. La carte sert à choisir la
    poche ; seul ``AirProof``, sur place, la prouve. La surface est toujours une eau **vue**, sous une case prouvée
    sans fluide : ``deduced`` ne vaut que pour la case des pieds."""
    state = surface(terrain, fluids, water)[0]
    if state != USABLE:
        return "no_pocket" if state == REFUSED else "pocket_unknown"
    return cell_refusal(terrain, fluids, under(water), deduced)


# -- durées -----------------------------------------------------------------------------------------------------------

def runs(cells):
    """Tronçons droits ``(départ, arrivée)`` d'une suite de cases voisines."""
    out = []
    for a, b in zip(cells, cells[1:], strict=False):
        step = tuple(end - start for start, end in zip(a, b, strict=True))
        if out and out[-1][2] == step:
            out[-1] = out[-1][0], b, step
        else:
            out.append((a, b, step))
    return tuple((a, b) for a, b, _ in out)


def travel_time(cells, limits=DEFAULT_CAVE_LIMITS, *, worst=False):
    """Durée estimée le long de ``cells``. ``worst`` : pire relâchement compté après chaque descente."""
    total = 0.0
    for index, (a, b) in enumerate(runs(cells)):
        total += limits.corner_seconds if index else 0.0
        if a[1] == b[1]:
            total += limits.turn_seconds + math.dist(a, b) / limits.speed
        else:
            total += math.dist(a, b) / limits.climb + (limits.release_seconds if worst and b[1] < a[1] else 0.0)
    return total


def back_time(cells, limits=DEFAULT_CAVE_LIMITS, swim=DEFAULT_SWIM_LIMITS):
    """Temps à garder pour revenir par ``cells`` (de la place du joueur à la case sous l'air) jusqu'à la **preuve** de
    tête sortie : une lecture avant la décision suivante, l'élan à perdre, le trajet, la sortie, sa preuve, la marge."""
    return (swim.max_age + limits.reverse_seconds + travel_time(cells, limits, worst=True) + limits.rise / limits.climb
            + swim.max_age + max(HEAD_PROOF, swim.max_age) + limits.margin_seconds)


@dataclass(frozen=True)
class Passage:
    """D'un air ``home`` à la poche visée ``goal`` (cases d'eau de surface) par ``cells`` (cases des pieds)."""

    home: tuple
    goal: tuple
    cells: tuple
    out: float
    back: float

    @property
    def seconds(self):
        return self.out + self.back


def make_passage(home, goal, cells, limits=DEFAULT_CAVE_LIMITS, swim=DEFAULT_SWIM_LIMITS):
    out = (limits.dip + limits.rise) / limits.climb + travel_time(cells, limits) + limits.check_seconds
    return Passage(home, goal, tuple(cells), out, back_time(cells[::-1], limits, swim))


# -- recherche --------------------------------------------------------------------------------------------------------

def search(terrain, fluids, start, max_seconds, limits=DEFAULT_CAVE_LIMITS, *, barred=(),
           allowed=lambda cell: True, deduced=()):
    """Chemins les plus rapides depuis ``start`` par les cases d'eau vues : ``{case: chemin}``, en au plus
    ``max_seconds``. ``barred`` : cases où l'avance a manqué."""
    judged = {start: True}

    def free(cell):
        if cell not in judged:
            judged[cell] = (cell not in barred and allowed(cell)
                            and cell_refusal(terrain, fluids, cell, deduced) is None)
        return judged[cell]

    origin = start, None
    best, parent, done, found = {origin: 0.0}, {origin: None}, set(), {}
    queue = [(0.0, 0, origin)]
    pushed = 0
    while queue and len(done) < limits.max_nodes:
        cost, _, state = heapq.heappop(queue)
        if state in done:
            continue
        done.add(state)
        cell, came = state
        if cell not in found:
            path, node = [], state
            while node is not None:
                path.append(node[0])
                node = parent[node]
            found[cell] = tuple(reversed(path))
        for move in MOVES:
            other = cell[0] + move[0], cell[1] + move[1], cell[2] + move[2]
            step = 1 / limits.climb if move[1] else 1 / limits.speed
            if move != came:
                step += (0.0 if came is None else limits.corner_seconds) + (0.0 if move[1] else limits.turn_seconds)
            total, node = cost + step, (other, move)
            if total <= max_seconds and total < best.get(node, math.inf) and free(other):
                best[node], parent[node] = total, state
                pushed += 1
                heapq.heappush(queue, (total, pushed, node))
    return found


def pockets_near(terrain, fluids, paths, deduced=()):
    """Parmi les cases de ``paths``, celles qui sont sous une poche visée : ``{case d'eau de surface: chemin}``."""
    out = {}
    for cell, path in paths.items():
        water = cell[0], cell[1] + 1, cell[2]
        if len(path) > 1 and pocket_refusal(terrain, fluids, water, deduced) is None:
            out[water] = path
    return out


def plan_cave(terrain, fluids, home, to, max_seconds, limits=DEFAULT_CAVE_LIMITS, swim=DEFAULT_SWIM_LIMITS, *,
              allowed=lambda cell: True):
    """Passages de l'air ``home`` à la poche ``to``, au besoin par d'autres poches connues, le moins possible ;
    ``SwimRefused`` avant toute entrée sinon. L'aller emprunte aussi l'eau déduite (D10), jamais les surfaces."""
    home, to = tuple(home), tuple(to)
    code = pocket_refusal(terrain, fluids, home, deduced=True)
    if code is not None:
        raise SwimRefused("no_air_here", f"l'air de départ n'est pas une surface vue et praticable ({code}).")
    if home == to:
        raise SwimRefused("already_there", "le joueur est déjà à cette surface.")
    code = pocket_refusal(terrain, fluids, to, deduced=True)
    if code is not None:
        raise SwimRefused(code, "la case visée n'est pas une surface d'eau vue, sous une case vue sans eau ni bloc.")
    if not allowed(under(to)):
        raise SwimRefused("out_of_zone", "la poche visée sort de la zone autorisée.")
    routes, level, seen = {home: ()}, [home], 0
    for _ in range(limits.max_passages):
        following = {}
        for base in level:
            seen += 1
            if seen > limits.max_bases:
                break
            paths = search(terrain, fluids, under(base), max_seconds, limits, allowed=allowed, deduced=True)
            for water, cells in pockets_near(terrain, fluids, paths, deduced=True).items():
                if water in routes or len(cells) <= limits.min_hop:
                    continue
                passage = make_passage(base, water, cells, limits, swim)
                if passage.seconds > max_seconds:
                    continue
                route = (*routes[base], passage)
                if water not in following or _cost(route) < _cost(following[water]):
                    following[water] = route
        routes.update(following)
        if to in routes:
            return routes[to]
        level = sorted(following, key=lambda water: (math.dist(water, to), water))
    if math.dist(home, to) < limits.min_hop:
        raise SwimRefused("pocket_too_close", "la surface visée touche celle du départ : le trajet est trop court pour "
                                              "que l'air baisse, donc pour le prouver.")
    if under(to) in search(terrain, fluids, under(home), math.inf, limits, allowed=allowed, deduced=True):
        raise SwimRefused("dive_too_long", f"aucune suite de poches connues ne garde l'aller et le retour dans "
                                           f"{max_seconds:g} s.")
    raise SwimRefused("no_known_way", "aucun chemin d'eau entièrement vu et praticable ne mène à la poche.")


def _cost(route):
    return sum(passage.seconds for passage in route)


def nearest_index(cells, position):
    """Indice de la case de ``cells`` la plus proche du joueur ; la plus avancée à distance égale."""
    x, y, z = position
    return min(range(len(cells)), key=lambda i: (round(math.dist(
        (x, y - 0.1, z), (cells[i][0] + 0.5, cells[i][1], cells[i][2] + 0.5)), 6), -i))


def way_back(terrain, fluids, passage, position, limits=DEFAULT_CAVE_LIMITS, *, barred=(), reached=0):
    """``(cases, air)`` pour revenir : le chemin de l'aller à l'envers s'il reste connu et ouvert, sinon un autre vers
    le même air, sinon vers la poche visée ou un autre air connu. ``None`` sans aucun chemin.

    Une case déduite (D10) n'y sert que si le joueur l'a **parcourue** : celles de l'aller jusqu'à l'indice
    ``reached``, le plus loin atteint, ou jusqu'à sa place."""
    index = nearest_index(passage.cells, position)
    walked = frozenset(body_of(passage.cells[:max(index, reached) + 1]))
    behind = passage.cells[index::-1]
    if not set(behind[1:]) & set(barred) and way_refusal(terrain, fluids, behind[1:], walked) is None:
        return behind, passage.home
    x, y, z = position
    feet = math.floor(x), math.floor(y), math.floor(z)
    for start in dict.fromkeys((passage.cells[index], feet)):
        paths = search(terrain, fluids, start, limits.detour_seconds, limits, barred=barred, deduced=walked)
        if under(passage.home) in paths:
            return paths[under(passage.home)], passage.home
        airs = {water: paths[under(water)] for water in
                [(cell[0], cell[1] + 1, cell[2]) for cell in paths]
                if pocket_refusal(terrain, fluids, water, walked) is None}
        if airs:
            water = min(airs, key=lambda air: (air != passage.goal, travel_time(airs[air], limits), air))
            return airs[water], water
    return None


# -- preuve de l'air --------------------------------------------------------------------------------------------------

class AirProof:
    """Air prouvé par l'air **lu**, tête sortie d'après la position. Sous l'eau et sans effet, l'air baisse : il ne
    remonte jamais et ne reste pas plein. ``step`` rend ``proven`` (air plein), ``false_pocket`` ou ``None``.
    ``breathed`` : une hausse a été lue, le joueur respire. Sous respiration aquatique, l'air ne prouve rien :
    l'appelant n'y prouve aucune poche.

    ``before`` : dernier air lu tête encore sous l'eau. La hausse se juge depuis lui : après une courte immersion, l'air
    peut être déjà plein quand l'examen commence, et la hausse aurait été manquée. Un saut de plus de ``STEP`` points
    entre deux lectures n'est pas une hausse : l'air ne revient que peu à peu.

    Pendant la remontée, l'air lu peut reculer d'un point le temps d'une lecture (vu en jeu : 19, 20, 19, 20). Après une
    hausse lue, un recul d'un point ne dément donc la poche que s'il dure ``DIP`` s ; sous l'eau, il dure."""

    STEP = 2  # points : une bulle entière, à qualifier
    LAG = 0.3  # s : baisse encore due à l'immersion
    FLOOR = 4  # points : à 0, le jeu ne dessine plus de bulle et l'écran se lit plein
    STEADY = DOUBT_SECONDS + 0.2  # s d'air plein qui excluent une immersion, à la surface de départ seulement
    DIP = 0.25  # s : recul d'un point admis pendant la remontée
    AGREE = 0.1  # s d'air plein concordant après une hausse

    def __init__(self, started_at, *, pocket, before=None, dropped=False, steady=None):
        """``pocket`` : faux à la surface de départ, où un air resté plein ``STEADY`` s suffit ; vrai à une poche visée,
        jamais prouvée sans une baisse **puis** une hausse lues pendant ce passage. ``dropped`` : cette baisse a été lue
        sous l'eau. Sans elle, l'air du joueur ne s'use peut-être pas (respiration aquatique non reconnue)."""
        self.pocket, self.dropped, self.steady = pocket, dropped, self.STEADY if steady is None else steady
        self.started_at, self.last, self.full_since, self.breathed = started_at, before, None, False
        self.dip = None  # (air avant le recul, heure du recul)

    def step(self, reading):
        air, before = reading.air, self.last
        if air is None:
            self.full_since = None
            return None
        self.last = air
        if self.dip is not None and air >= self.dip[0]:
            self.dip = None
        if before is not None and air < before or self.dip is not None:
            self.full_since = None
            if self.breathed:
                self.dip = self.dip or (before, reading.at)
                if air >= self.dip[0] - 1 and reading.at - self.dip[1] < self.DIP:
                    return None
            if reading.at - self.started_at > self.LAG:
                self.breathed = False
                return FALSE_POCKET
        if before is not None and before >= self.FLOOR and before < air <= before + self.STEP:
            self.breathed = self.breathed or self.dropped or not self.pocket
        if air < FULL_AIR:
            self.full_since = None
            return None
        self.full_since = reading.at if self.full_since is None else self.full_since
        if self.pocket and not self.breathed:
            return None  # l'air plein seul ne prouve jamais une poche, si longtemps qu'il dure
        wait = self.AGREE if self.breathed else self.steady
        return PROVEN if reading.at - self.full_since >= wait else None


# -- conduite ---------------------------------------------------------------------------------------------------------

class Guide:
    """Suit ``cells`` puis sort la tête à la surface de la case d'eau ``air``. ``step(lecture, heure)`` rend les touches
    à tenir (``jump``, ``sneak``, ``forward``), ou ``None`` : ``done`` dit alors ``head_out`` ou le motif de l'arrêt.
    ``turn`` : degrés de lacet à tourner maintenant ; l'appelant note ``turned`` après le mouvement.

    Sans touche, un nageur coule lentement : à l'horizontale, de brefs appuis de saut le tiennent juste au-dessus du
    bas de ses cases. ``afloat`` : départ à la surface, à centrer avant de descendre."""

    def __init__(self, cells, air, terrain, now, limits=DEFAULT_CAVE_LIMITS, swim=DEFAULT_SWIM_LIMITS, *, afloat=False):
        self.cells, self.air, self.terrain, self.limits, self.swim = tuple(cells), tuple(air), terrain, limits, swim
        self.stages = [(CENTER, cells[0], cells[0])] if afloat else []
        self.stages += [(LEVEL if a[1] == b[1] else SHAFT, a, b) for a, b in runs(cells)]
        self.stages.append((SURFACING, cells[-1], cells[-1]))
        self.index, self.since, self.seen_at, self.turned = 0, now, now, -math.inf
        self.deadline = now + 2 * travel_time(cells, limits, worst=True) + swim.rise_seconds + 2.0
        self.keys, self.turn, self.done, self.monitor = frozenset({"jump"}), None, None, None
        self.seen, self.track = [], []
        self.facing = self.rising = self.sinking = False

    @property
    def centering(self):
        return self.stages[self.index][0] == CENTER

    def behind(self, position):
        """Cases du retour depuis la place du joueur."""
        return self.cells[0:1] if self.centering else self.cells[nearest_index(self.cells, position)::-1]

    def back(self, position):
        """Temps à garder maintenant pour revenir au départ (``back_time``), joueur à ``position``."""
        way = self.behind(position)
        gap = math.dist((position[0], position[1] - 0.1, position[2]), (way[0][0] + 0.5, way[0][1], way[0][2] + 0.5))
        extra = self.limits.release_seconds if "sneak" in self.keys else 0.0
        return back_time(way, self.limits, self.swim) + min(gap, 1.0) / self.limits.speed + extra

    def ahead(self, position):
        """Case suivante du chemin : celle qu'un arrêt sans avance rend douteuse."""
        return self.cells[min(nearest_index(self.cells, position) + 1, len(self.cells) - 1)]

    def offset(self, position):
        """Écart horizontal à la ligne du tronçon courant."""
        kind, a, b = self.stages[self.index]
        end = center(column_of(b))
        dx, dz = position[0] - end[0], position[2] - end[1]
        if kind != LEVEL:
            return math.hypot(dx, dz)
        return abs(dz) if a[0] != b[0] else abs(dx)

    def step(self, reading, now):
        self.turn = None
        if now > self.deadline:
            return self._end("path_blocked")
        if not reading.usable:
            self.keys = self.keys if now - self.seen_at <= self.swim.blind_max else frozenset()
            return self.keys
        self.seen_at = now
        position, speed = reading.position, self._speed(reading)
        while self._arrived(position, speed):
            self.index, self.since, self.track = self.index + 1, reading.at, []
            self.rising = self.sinking = False
        kind, a, b = self.stages[self.index]
        if kind == SURFACING:
            return self._surfacing(reading, now, speed)
        if kind == CENTER:
            keys = {"jump"} | self._toward(reading, speed, center(column_of(b)))
        elif kind == LEVEL:
            keys = self._along(reading, speed, a, b)
        else:
            keys = self._shaft(reading, speed, a, b)
        if self._stuck(reading, keys, kind, b):
            return self._end("path_blocked")
        self.keys = frozenset(keys)
        return self.keys

    # -- étapes --------------------------------------------------------------------------------------------------------

    def _end(self, why):
        self.done = why
        return None

    def _speed(self, reading):
        self.seen = [entry for entry in self.seen if entry[0] >= reading.at - self.limits.speed_window]
        self.seen.append((reading.at, reading.position))
        first = self.seen[0]
        seconds = reading.at - first[0]
        if seconds < 0.03:
            return 0.0, 0.0, 0.0
        return tuple((end - start) / seconds for start, end in zip(first[1], reading.position, strict=True))

    def _arrived(self, position, speed):
        kind, a, b = self.stages[self.index]
        limits, (x, y, z), end = self.limits, position, center(column_of(b))
        if kind == SURFACING:
            return False
        if kind == CENTER:
            return math.dist((x, z), end) <= limits.arrive and math.hypot(speed[0], speed[2]) <= limits.arrive_speed
        if kind == LEVEL:
            axis = 0 if a[0] != b[0] else 2
            left = (x - end[0]) if axis == 0 else (z - end[1])
            return abs(left) <= limits.arrive and abs(speed[axis]) <= limits.arrive_speed
        if b[1] > a[1] and self.stages[self.index + 1][0] == SURFACING:
            return y >= b[1] - 0.1
        return -0.1 <= y - b[1] <= 0.3 and abs(speed[1]) <= 2.0

    def _surfacing(self, reading, now, speed):
        if self.monitor is None:
            self.monitor = RiseMonitor(now, self.air[1], self.swim)
        end = center(column_of(self.air))
        done = self.monitor.step(reading, now)
        if done == HEAD_OUT and column_of(reading.position) == column_of(self.air):
            return self._end(HEAD_OUT)
        if done is not None and done != HEAD_OUT:
            return self._end(NOT_SURFACED)
        far = math.dist(flat(reading.position), end) > 0.3
        self.keys = frozenset({"jump"} | (self._toward(reading, speed, end) if far else set()))
        return self.keys

    def _along(self, reading, speed, a, b):
        limits, (x, y, z), end = self.limits, reading.position, center(column_of(b))
        ux, uz = (math.copysign(1, b[0] - a[0]), 0.0) if a[0] != b[0] else (0.0, math.copysign(1, b[2] - a[2]))
        left = (end[0] - x) * ux + (end[1] - z) * uz
        if left < -limits.arrive:  # dépassé : revenir
            ux, uz, left = -ux, -uz, -left
        aim = end[0] - ux * (left - 1.0), end[1] - uz * (left - 1.0)  # un bloc plus loin, sur la ligne
        # En route, la tenue de hauteur monte jusqu'à 0,26 bloc : s'y arrêter perdait un quart de la vitesse (en jeu).
        level = -0.1 <= y - b[1] <= (0.3 if "forward" in self.keys else 0.2)
        left -= (speed[0] * ux + speed[2] * uz) * limits.glide_seconds
        keys = self._height(y, speed[1], b[1], (math.floor(x), b[1] - 1, math.floor(z)))
        if self._face(reading, aim) and level and left > 0.05:
            keys.add("forward")
        return keys

    def _shaft(self, reading, speed, a, b):
        _, y, _ = reading.position
        end, up = center(column_of(b)), b[1] > a[1]
        if math.dist(flat(reading.position), end) > 0.25:  # à centrer avant de descendre
            return ({"jump"} if up else set()) | self._toward(reading, speed, end)
        return self._height(y, speed[1], b[1], (b[0], b[1] - 1, b[2]))

    def _height(self, y, speed, wanted, floor):
        """Touches pour gagner puis tenir le bas de la case ``wanted`` ; posé sur un fond connu : aucune."""
        coast = y + speed * self.limits.glide_seconds - wanted
        known = self.terrain.get(floor)
        low = -0.05 if known is not None and known.state == SOLID else 0.0
        self.rising = coast < (0.12 if self.rising else low)
        self.sinking = coast > (0.2 if self.sinking else 0.45)
        return {"jump"} if self.rising else {"sneak"} if self.sinking else set()

    def _toward(self, reading, speed, end):
        x, z = flat(reading.position)
        left = math.dist((x, z), end)
        if left <= 0.05:
            return set()
        ux, uz = (end[0] - x) / left, (end[1] - z) / left
        coast = left - (speed[0] * ux + speed[2] * uz) * self.limits.glide_seconds
        return {"forward"} if self._face(reading, end) and coast > 0.05 else set()

    def _face(self, reading, end):
        """Cap assez bon pour avancer ? Demande sinon, ou en route, un mouvement du regard (``turn``)."""
        if reading.at < self.turned + self.swim.look_settle:
            return self.facing
        gap = (heading(flat(reading.position), end) - reading.yaw + 180.0) % 360.0 - 180.0
        self.facing = abs(gap) <= self.limits.push_tolerance
        if abs(gap) > self.limits.aim_tolerance:
            self.turn = max(-self.swim.max_turn, min(self.swim.max_turn, gap))
        return self.facing

    def _stuck(self, reading, keys, kind, b):
        limits, (x, y, z) = self.limits, reading.position
        a = self.stages[self.index][1]
        if reading.at - self.since > 2 * travel_time((a, b) if kind == CENTER else self._cells(a, b), limits,
                                                     worst=True) + 3.0:
            return True
        if not keys or kind != SHAFT and "forward" not in keys:
            self.track = []
            return False
        left = abs(y - b[1]) if kind == SHAFT else math.dist((x, z), center(column_of(b)))
        self.track.append((reading.at, left))
        if reading.at - self.track[0][0] < limits.block_window + limits.turn_seconds:
            return False
        first = next(entry for entry in self.track if entry[0] >= reading.at - limits.block_window)
        return first[1] - left < limits.block_min

    def _cells(self, a, b):
        steps = max(abs(end - start) for start, end in zip(a, b, strict=True))
        return tuple(tuple(start + (end - start) * i // steps for start, end in zip(a, b, strict=True))
                     for i in range(steps + 1))


__all__ = ["DEFAULT_CAVE_LIMITS", "FALSE_POCKET", "PROVEN", "AirProof", "CaveLimits", "Guide", "Passage",
           "back_time", "body_refusal", "cell_refusal", "make_passage", "plan_cave", "pocket_refusal", "runs",
           "search", "travel_time", "under", "way_back", "way_refusal"]
