"""Exploration et recherche d'une ressource (lot B du déplacement). Module pur : aucune capture, aucune entrée.

Un but ``{"kind": "find", "resource", "radius"?, "seconds"?}`` cherche, sur un terrain inconnu, un bloc qui répond à
la ressource demandée : balayage du regard sur place (capacité interne ``scan_area`` : une sonde F3 par regard, inscrite
sur la carte du terrain), puis, si rien n'est vu, pas d'exploration bornés vers la frontière de la carte, nouveau
balayage, jusqu'à trouver ou épuiser le rayon ou le budget. Ce module fournit les calculs déterministes :

- **plan de balayage** (``scan_plan``) : directions lacet × tangage qui couvrent le tour, en serpentin (rotation courte
  d'un regard au suivant), par bande de tangage selon la ressource ; nombre de regards et durée estimée
  (``LOOK_SECONDS``, à qualifier) ;
- **ressource demandée** (``parse_resource``, ``Matcher``) : ressources nommées (``tree``, ``stone``, ``water`` et leurs
  alias français) traduites en **tags de blocs** lus dans les jars du client (``minecraft:logs``,
  ``minecraft:base_stone_overworld``) ; quand les tags sont illisibles ou absents, **repli documenté** sur les
  identifiants vanilla (``FALLBACK_IDS``) ; demande directe par identifiant (``minecraft:oak_log``) ou par tag
  (``#minecraft:logs``, tags exigés). L'eau n'est jamais un bloc visé (le rayon du bloc visé de F3 la traverse,
  mesure N0) : elle n'est reconnue que par la ligne « Targeted Fluid » de F3 (``screen_f3``), lue seulement quand elle
  est à l'écran ; son absence n'est jamais prouvée (``fluid_absence_proven`` faux). Aucun modpack n'est codé en dur ;
- **candidats** (``candidates``) : cases sondées **pendant la recherche** (la mémoire seule ne prouve rien) qui
  répondent, dans le rayon et la zone, la plus proche d'abord, accessible (colonne praticable voisine) si possible ;
- **frontière** (``frontier_targets``) : colonnes praticables connues, voisines de colonnes jamais vues, dans le rayon
  et la zone, classées par gain (colonnes non vues autour) moins la distance ; la route vers elles est celle de
  ``route.next_move`` avec ``arrive`` ;
- **couverture** (``coverage``) : colonnes vues (traversées ou touchées par un rayon pendant la recherche), rayon
  couvert sans trou, fraction du disque ; **budget** et délai annoncé (``announce_find``).

Rien n'est déduit d'une case voisine : une colonne non traversée par un rayon reste « non vue ».
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from .state import Uncertain
from .terrain import SOLID

ITEM = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")  # même forme que ``engine.ITEM`` (pas d'import : engine l'importe)
ZONE_MARGIN = 0.5  # même marge que ``engine.WALK_ZONE_MARGIN`` pour une colonne d'arrivée

# -- balayage ---------------------------------------------------------------------------------------------------
DEFAULT_YAW_STEP = 30  # degrés entre deux regards d'une rangée (12 regards pour le tour)
MIN_YAW_STEP, MAX_YAW_STEP = 15, 90
# Bandes de tangage (degrés, positif vers le bas). Un rayon depuis l'œil (1,62) touche un sol plat à 1,62 / tan(p) :
# 10° -> 9,2 blocs, 25° -> 3,5, 45° -> 1,6. ``level`` : troncs et parois à hauteur des yeux (-10° pour un sol qui
# monte) ; ``ground`` : sol proche et parois ; ``all`` : les deux.
BANDS = {"level": (-10, 0, 10), "ground": (0, 12, 25, 45), "all": (-10, 0, 12, 30, 55)}
MAX_SCAN_LOOKS = 72  # regards au plus par balayage (borne de l'action)
LOOK_SECONDS = 0.8  # s par regard, lecture comprise : estimé de 10.91 (6 regards en 4,7 s), à qualifier
SCAN_OVERHEAD = 2.0  # s de marge par balayage (lecture d'avant, preuve d'après)
MOVE_SECONDS = 6.0  # s : borne prudente d'un tronçon (``goals.ACTION_SECONDS``)

# -- but ---------------------------------------------------------------------------------------------------------
DEFAULT_FIND_RADIUS = 16
MAX_FIND_RADIUS = 64  # colonnes : rayon de recherche de l'itinéraire (``route.ROUTE_RADIUS``) et de la zone
DEFAULT_FIND_SECONDS = 180
MIN_FIND_SECONDS, MAX_FIND_SECONDS = 60, 600
MAX_FIND_MOVES = 24  # pas d'exploration au plus (``walk_segment`` ou ``step_segment``)
MAX_LEG_MOVES = 4  # pas au plus vers une même colonne de frontière avant de l'abandonner
MAX_ROUTE_TRIES = 8  # colonnes de frontière essayées au plus par pas (calcul sans entrée)
MAX_MOVE_REFUSALS = 3  # pas refusés par le moteur (nuit, zone…) avant l'arrêt ``no_route``
COVERAGE_DONE = 0.9  # fraction du disque vue au-delà de laquelle le rayon est épuisé
FRONTIER_GAIN_RADIUS = 4  # colonnes non vues comptées autour d'une colonne de frontière
DISTANCE_WEIGHT = 0.5  # poids de la distance au joueur dans le classement de la frontière
MIN_EXPLORE_DISTANCE = 2.0  # blocs : une colonne de frontière plus proche n'apprend presque rien
MAX_REPORTED_CANDIDATES = 5
GOAL_KEYS = {"kind", "resource", "radius", "seconds"}
STOP_REASONS = ("radius_exhausted", "budget_exhausted", "no_route")


def scan_plan(yaw, step=DEFAULT_YAW_STEP, band="all"):
    """Directions ``((lacet, tangage), ...)`` d'un balayage depuis le lacet courant ``yaw`` : une rangée par tangage de
    la bande, le tour complet par pas de ``step`` degrés, en serpentin (une rangée sur deux à rebours). ``Uncertain``
    pour un pas ou une bande invalides."""
    if type(step) is not int or not MIN_YAW_STEP <= step <= MAX_YAW_STEP or band not in BANDS:
        raise Uncertain(f"Balayage : pas de {MIN_YAW_STEP} à {MAX_YAW_STEP} degrés et bande parmi {sorted(BANDS)}.")
    if type(yaw) not in (int, float) or not math.isfinite(yaw):
        raise Uncertain("Balayage : lacet courant inconnu.")
    count = math.ceil(360 / step)
    yaws = [_wrap(yaw + index * step) for index in range(count)]
    plan = []
    for row, pitch in enumerate(BANDS[band]):
        plan.extend((value, float(pitch)) for value in (yaws if row % 2 == 0 else reversed(yaws)))
    return tuple(plan)


def scan_seconds(looks):
    """Durée estimée d'un balayage de ``looks`` regards (``LOOK_SECONDS``, à qualifier)."""
    return round(looks * LOOK_SECONDS + SCAN_OVERHEAD, 1)


def _wrap(yaw):
    return round((yaw + 180.0) % 360.0 - 180.0, 1)


# -- ressource ---------------------------------------------------------------------------------------------------

# Repli documenté quand les tags sont illisibles ou absents : identifiants **vanilla** (1.20). Un client moddé n'est
# couvert que par ses tags (lus dans ses jars).
FALLBACK_IDS = {
    "tree": frozenset(f"minecraft:{wood}_log" for wood in (
        "oak", "spruce", "birch", "jungle", "acacia", "dark_oak", "mangrove", "cherry")),
    "stone": frozenset(f"minecraft:{name}" for name in (
        "stone", "granite", "diorite", "andesite", "tuff", "deepslate")),
    "water": frozenset(),
}
NAMED_TAGS = {"tree": ("minecraft:logs",), "stone": ("minecraft:base_stone_overworld",), "water": ()}
# Fluides : identifiants vanilla (les tags de fluides ne sont pas lus par ``tag_files``).
FLUID_IDS = {"water": frozenset({"minecraft:water", "minecraft:flowing_water"}),
             "lava": frozenset({"minecraft:lava", "minecraft:flowing_lava"})}
NAMED_BANDS = {"tree": "level", "stone": "ground", "water": "ground"}
ALIASES = {"tree": "tree", "trees": "tree", "log": "tree", "logs": "tree", "wood": "tree", "arbre": "tree",
           "arbres": "tree", "bois": "tree", "stone": "stone", "rock": "stone", "pierre": "stone", "roche": "stone",
           "water": "water", "eau": "water"}


@dataclass(frozen=True)
class ResourceSpec:
    """Ressource demandée : ``name`` (forme canonique rendue dans le compte rendu), ``kind`` (``named``, ``block`` ou
    ``tag``), ``tags`` (tags de blocs), ``ids`` (identifiants admis : demande directe, ou repli d'une ressource
    nommée), ``fluids`` (identifiants de fluides admis), ``band`` (bande de tangage du balayage)."""

    name: str
    kind: str
    tags: tuple = ()
    ids: frozenset = frozenset()
    fluids: frozenset = frozenset()
    band: str = "all"

    @property
    def fluid_only(self):
        return bool(self.fluids) and not self.tags and not self.ids

    def to_dict(self):
        return {"name": self.name, "kind": self.kind, "tags": list(self.tags), "fluids": sorted(self.fluids)}


def _identifier(value, label):
    name = value if ":" in value else f"minecraft:{value}"
    if not ITEM.fullmatch(name):
        raise Uncertain(f"resource : {label} invalide.")
    return name


def parse_resource(value):
    """``ResourceSpec`` d'une ressource demandée : nom (``tree``, ``stone``, ``water`` ou alias), identifiant de bloc
    (``minecraft:oak_log``, espace ``minecraft`` par défaut) ou tag (``#minecraft:logs``). ``Uncertain`` si la valeur
    est vide, trop longue ou mal formée."""
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 128:
        raise Uncertain("resource : nom de ressource, identifiant de bloc ou #tag attendu.")
    text = value.strip()
    named = ALIASES.get(text.lower())
    if named is not None:
        return ResourceSpec(named, "named", NAMED_TAGS[named], FALLBACK_IDS[named],
                            FLUID_IDS.get(named, frozenset()), NAMED_BANDS[named])
    if text.startswith("#"):
        return ResourceSpec("#" + _identifier(text[1:], "tag de blocs"), "tag", (_identifier(text[1:], "tag"),))
    if text.lower() != text or " " in text:
        raise Uncertain("resource : ressource inconnue (tree, stone, water, un identifiant de bloc ou un #tag).")
    name = _identifier(text, "identifiant de bloc")
    fluids = frozenset(name for ids in FLUID_IDS.values() if name in ids)
    if fluids:
        return ResourceSpec(name, "block", (), frozenset(), fluids, "ground")
    return ResourceSpec(name, "block", (), frozenset({name}), frozenset(), "all")


class Matcher:
    """Appariement d'un identifiant de bloc visé à la ressource. ``tags`` : ``(bloc, tag) -> bool | None`` (``None`` :
    tag inconnu ou tags illisibles, ``ScreenControl.block_tags``). Ressource nommée : les tags quand au moins un est
    connu, sinon le repli des identifiants vanilla (``source`` le dit). Tag demandé : seulement par les tags. Résultats
    mis en cache par identifiant."""

    def __init__(self, spec, tags=None):
        self.spec, self.tags = spec, tags
        self._cache = {}
        self.sources = set()  # « tags » et/ou « fallback_ids » : ce qui a servi à décider

    def tags_available(self):
        """Vrai si au moins un tag de la ressource est connu des tags du client (ou si elle n'en demande aucun)."""
        if not self.spec.tags:
            return True
        if self.tags is None:
            return False
        return any(self._tag("minecraft:air", tag) is not None for tag in self.spec.tags)

    def _tag(self, block, tag):
        try:
            return self.tags(block, tag)
        except (Uncertain, OSError, ValueError, TypeError):
            return None

    def block(self, block_id):
        if not isinstance(block_id, str) or not block_id:
            return False
        if block_id not in self._cache:
            self._cache[block_id] = self._decide(block_id)
        return self._cache[block_id]

    def _decide(self, block_id):
        spec = self.spec
        if spec.kind == "block":
            return block_id in spec.ids
        answers = [] if self.tags is None else [self._tag(block_id, tag) for tag in spec.tags]
        if any(answer is not None for answer in answers):
            self.sources.add("tags")
            return any(answer is True for answer in answers)
        if spec.kind == "tag":
            return False  # tag illisible : jamais d'appariement deviné
        if spec.ids:
            self.sources.add("fallback_ids")
        return block_id in spec.ids

    def fluid(self, fluid_id):
        return isinstance(fluid_id, str) and fluid_id in self.spec.fluids


# -- but -----------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class FindGoal:
    """But ``find`` : ``resource`` (``ResourceSpec``), ``radius`` (colonnes, borné par la zone et ``MAX_FIND_RADIUS``),
    ``seconds`` (budget mural de la recherche, borné par ``MAX_FIND_SECONDS`` et par celui de la sous-mission),
    ``requested_radius`` (rayon demandé, avant bornage)."""

    resource: ResourceSpec
    radius: int = DEFAULT_FIND_RADIUS
    seconds: int = DEFAULT_FIND_SECONDS
    requested_radius: int | None = None

    @property
    def radius_clamped(self):
        return self.requested_radius is not None and self.requested_radius != self.radius


def parse_find_goal(goal, config):
    """``FindGoal`` d'après un dictionnaire de but et la configuration de la session ; ``Uncertain`` (motif lisible)
    si une clé est inconnue ou un champ invalide. Le rayon est borné par celui de la zone de la session (et par
    ``MAX_FIND_RADIUS``) ; le compte rendu dit s'il l'a été. Aucune lecture, aucune entrée."""
    if not isinstance(goal, dict) or goal.get("kind") != "find":
        raise Uncertain("But : « kind » vaut find.")
    if set(goal) - GOAL_KEYS:
        raise Uncertain("But : clés inconnues " + ", ".join(sorted(set(goal) - GOAL_KEYS)) + ".")
    resource = parse_resource(goal.get("resource"))
    requested = goal.get("radius")
    if requested is not None and (type(requested) is not int or not 1 <= requested <= 1000):
        raise Uncertain("radius : entier positif attendu (colonnes).")
    seconds = goal.get("seconds", DEFAULT_FIND_SECONDS)
    if type(seconds) is not int or not MIN_FIND_SECONDS <= seconds <= MAX_FIND_SECONDS:
        raise Uncertain(f"seconds : entier de {MIN_FIND_SECONDS} à {MAX_FIND_SECONDS} attendu.")
    zone = getattr(config, "zone", None)
    limit = MAX_FIND_RADIUS if zone is None else min(MAX_FIND_RADIUS, int(math.floor(zone.radius)))
    if limit < 1:
        raise Uncertain("radius : la zone de la session ne laisse aucun rayon de recherche.")
    radius = min(DEFAULT_FIND_RADIUS if requested is None else requested, limit)
    return FindGoal(resource, radius, seconds, requested)


def announce_find(goal):
    """Délai annoncé à la manageuse pour un but ``find`` (calculé par le code, sans lecture du jeu) : le budget de la
    recherche plus ``ANNOUNCE_OVERHEAD`` (30 s, comme ``goals``) ; même forme que ``goals.announce_goal``."""
    deadline = round(30.0 + goal.seconds, 1)
    looks = len(scan_plan(0.0, DEFAULT_YAW_STEP, goal.resource.band))
    return {"deadline_seconds": deadline, "next_poll_seconds": round(min(30.0, max(2.0, deadline / 8)), 1),
            "actions_bound": MAX_FIND_MOVES + max_scans(goal), "cook_seconds": 0.0,
            "scan_looks": looks, "scan_seconds": scan_seconds(looks)}


def max_scans(goal):
    """Balayages au plus d'une recherche : un au départ, un par colonne de frontière atteinte, dans le budget."""
    looks = len(scan_plan(0.0, DEFAULT_YAW_STEP, goal.resource.band))
    return max(1, min(1 + MAX_FIND_MOVES, int(goal.seconds // scan_seconds(looks))))


# -- carte : candidats, frontière, couverture -------------------------------------------------------------------------

def column_of(position):
    return math.floor(position[0]), math.floor(position[2])


def in_radius(column, center, radius):
    """La colonne ``(x, z)`` (son centre) est-elle à au plus ``radius`` du centre ``(x, z)`` de la recherche ?"""
    return math.hypot(column[0] + 0.5 - center[0], column[1] + 0.5 - center[1]) <= radius


def accessible(terrain, cell):
    """Une colonne praticable (``classify`` « walkable ») touche-t-elle le bloc ``cell`` : au-dessus (le bloc est un
    sol) ou à côté, pieds à sa hauteur ou un bloc plus bas (tronc, paroi) ?"""
    x, y, z = cell
    feet = [(x, y + 1, z)] + [(x + dx, y + dy, z + dz) for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1))
                              for dy in (0, -1)]
    for spot in feet:
        try:
            if terrain.classify(spot) == "walkable":
                return True
        except Uncertain:
            continue
    return False


def candidates(terrain, keys, matcher, center, radius, position, *, zone=None, fluids=None):
    """Cases de ``keys`` (sondées pendant la recherche) dont le bloc répond à ``matcher``, et fluides ``fluids``
    (``{case: identifiant}``) qui y répondent, dans le rayon et la zone. Liste de ``{"block", "id", "distance",
    "accessible", "fluid"}``, accessibles d'abord, puis la plus proche (distance des pieds au centre de la case)."""
    found = []
    for key in keys:
        cell = terrain.get(key)
        if cell is None or cell.state != SOLID or cell.contradictions or not matcher.block(cell.block):
            continue
        found.append((key, cell.block, False))
    for key, fluid in (fluids or {}).items():
        if matcher.fluid(fluid):
            found.append((tuple(key), fluid, True))
    out = []
    for key, identifier, fluid in found:
        centre = tuple(value + 0.5 for value in key)
        if not in_radius((key[0], key[2]), center, radius) or zone is not None and not zone.contains(centre):
            continue
        distance = math.dist(position, centre)
        out.append({"block": list(key), "id": identifier, "distance": round(distance, 2),
                    "accessible": fluid or accessible(terrain, key), "fluid": fluid})
    out.sort(key=lambda entry: (not entry["accessible"], entry["distance"], entry["block"]))
    return out


def disc(center, radius, zone=None):
    """Colonnes ``(x, z)`` du disque de recherche (centre dans le rayon et, avec ``zone``, dans la zone avec marge à
    la hauteur ``y`` ignorée)."""
    cx, cz = center
    out = []
    for x in range(math.floor(cx - radius) - 1, math.floor(cx + radius) + 2):
        for z in range(math.floor(cz - radius) - 1, math.floor(cz + radius) + 2):
            if in_radius((x, z), center, radius) and (zone is None or _zone_xz(zone, (x, z))):
                out.append((x, z))
    return out


def _zone_xz(zone, column):
    """Colonne dans la zone, horizontalement (la hauteur est jugée à l'arrivée par le moteur)."""
    point = (column[0] + 0.5, zone.origin[1], column[1] + 0.5)
    return zone.contains(point)


def coverage(seen, center, radius, zone=None):
    """Couverture d'une recherche : ``seen`` (colonnes traversées ou touchées par un rayon pendant la recherche).
    ``{"columns_seen", "columns_in_radius", "fraction", "radius_covered"}`` ; ``radius_covered`` : distance du
    centre jusqu'à laquelle toutes les colonnes du disque ont été vues."""
    columns = disc(center, radius, zone)
    seen_in = [column for column in columns if column in seen]
    unseen = [column for column in columns if column not in seen]
    covered = radius if not unseen else max(0.0, min(
        math.hypot(x + 0.5 - center[0], z + 0.5 - center[1]) for x, z in unseen) - 0.5)
    return {"columns_seen": len(seen_in), "columns_in_radius": len(columns),
            "fraction": round(len(seen_in) / len(columns), 3) if columns else 1.0,
            "radius_covered": round(min(covered, radius), 1)}


def walkable_level(terrain, column, level):
    """Hauteur des pieds visée dans la colonne près de ``level`` : praticable connue (même plancher, puis un bloc plus
    haut ou plus bas), sinon le même plancher s'il est inconnu (``route.next_move`` permet une colonne inconnue, au
    prix ``UNKNOWN_COST`` : le tronçon la découvre) ; ``None`` pour un trou ou un obstacle connu."""
    states = {}
    for feet in (level, level + 1, level - 1):
        try:
            states[feet] = terrain.classify((column[0], feet, column[1]))
        except Uncertain:
            states[feet] = "unknown"
        if states[feet] == "walkable":
            return feet
    return level if states[level] == "unknown" else None


def frontier_targets(terrain, position, center, radius, seen, *, zone=None, tried=(), limit=MAX_ROUTE_TRIES):
    """Colonnes de frontière, meilleures d'abord : praticables ou inconnues (``walkable_level``) près du plancher du
    joueur, dans le rayon et la zone (avec marge), voisines d'au moins une colonne du disque jamais vue, à au moins
    ``MIN_EXPLORE_DISTANCE`` du joueur, hors de ``tried``. Classement : colonnes non vues dans
    ``FRONTIER_GAIN_RADIUS`` moins ``DISTANCE_WEIGHT`` fois la distance. ``[((x, z), pieds, gain)]``."""
    columns = disc(center, radius, zone)
    inside = set(columns)
    unseen = {column for column in columns if column not in seen}
    if not unseen:
        return []
    level = math.floor(position[1] + 0.05)
    here = column_of(position)
    ranked = []
    for column in columns:
        if column in tried or column == here:
            continue
        distance = math.hypot(column[0] + 0.5 - position[0], column[1] + 0.5 - position[2])
        if distance < MIN_EXPLORE_DISTANCE:
            continue
        if not any((column[0] + dx, column[1] + dz) in unseen for dx in (-1, 0, 1) for dz in (-1, 0, 1)):
            continue
        feet = walkable_level(terrain, column, level)
        if feet is None:
            continue
        if zone is not None and not zone.contains((column[0] + 0.5, feet, column[1] + 0.5), ZONE_MARGIN):
            continue
        gain = sum(1 for dx in range(-FRONTIER_GAIN_RADIUS, FRONTIER_GAIN_RADIUS + 1)
                   for dz in range(-FRONTIER_GAIN_RADIUS, FRONTIER_GAIN_RADIUS + 1)
                   if (column[0] + dx, column[1] + dz) in unseen and (column[0] + dx, column[1] + dz) in inside)
        ranked.append((gain - DISTANCE_WEIGHT * distance, -distance, column, feet, gain))
    ranked.sort(key=lambda entry: (-entry[0], entry[1], entry[2]))
    return [(column, feet, gain) for _, _, column, feet, gain in ranked[:limit]]


def changed_keys(before, after):
    """Cases nouvelles ou modifiées entre deux instantanés ``{case: Cell}`` (les cases sont immuables : toute
    observation les remplace)."""
    return {key for key, cell in after.items() if before.get(key) is not cell}


__all__ = ["BANDS", "DEFAULT_FIND_RADIUS", "DEFAULT_FIND_SECONDS", "DEFAULT_YAW_STEP", "FALLBACK_IDS", "FLUID_IDS",
           "FindGoal", "LOOK_SECONDS", "MAX_FIND_MOVES", "MAX_FIND_RADIUS", "MAX_FIND_SECONDS", "MAX_SCAN_LOOKS",
           "Matcher", "ResourceSpec", "STOP_REASONS", "accessible", "announce_find", "candidates", "changed_keys",
           "column_of", "coverage", "disc", "frontier_targets", "in_radius", "max_scans", "parse_find_goal",
           "parse_resource", "scan_plan", "scan_seconds", "walkable_level"]
