"""Récolter un tronc puis des blocs voisins (but ``harvest``, docs/monde-recolter.md). Pur : aucune lecture, aucune
entrée.

Le but ``{"kind": "harvest", "at": [x, y, z], "block": "minecraft:oak_log", "shape": "column" | "connected",
"max_blocks": n, "collect": bool, "tool": bool}`` casse une **série bornée** de blocs du même identifiant, un par un,
chacun visé (``target``) puis cassé (``break_block``) par le circuit du moteur ; l'exécuteur (``harvest_run``) s'appuie
sur ce module pour tout ce qui est déterministe : analyse du but, ordre et sûreté des candidats, motifs de clôture,
apprentissage de l'objet obtenu d'une série.

Un candidat n'est jamais supposé du bon type : ``break_block`` vérifie l'identifiant lu par F3 et refuse sans entrée
s'il diffère (``block_mismatch`` -> candidat clos ``not_same_block``).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .engine import ITEM
from .screen_target import eye_position
from .state import Uncertain
from .terrain import _box_entry

SHAPES = ("column", "connected", "tree")
DEFAULT_MAX_BLOCKS = 8
MAX_BLOCKS = 32  # borne dure de la série
DEFAULT_TREE_BLOCKS, MAX_TREE_BLOCKS = 64, 160  # ``tree`` : défaut et borne dure (grand jungle 2 × 2)
TREE_PROBES = 32  # ``tree`` : sondes en plus (cases voisines d'une cime vide ou en feuilles)
PROBES_PER_BLOCK = 3  # sondes (visées tentées) au plus par bloc demandé
MAX_HOLDS = 4  # ``hold_item`` au plus par série (premier outil, puis outil cassé en cours de série)
DEFAULT_REACH = 4.5  # blocs, œil -> face touchée (``block_break.BreakLimits.reach``)
REACH_MARGIN = 0.1  # bloc gardé en réserve (visée à 0,5 degré près)
GOAL_KEYS = {"kind", "at", "block", "shape", "max_blocks", "collect", "tool"}
# Côtés d'un bloc (``connected`` : voisins à 6 faces).
FACES = ((0, 1, 0), (1, 0, 0), (-1, 0, 0), (0, 0, 1), (0, 0, -1), (0, -1, 0))
# ``tree`` : les 26 voisins sauf ceux du dessous, dont seul le bloc juste en dessous compte (branche qui retombe).
AROUND = tuple((dx, dy, dz) for dy in (1, 0) for dx in (0, -1, 1) for dz in (0, -1, 1) if (dx, dy, dz) != (0, 0, 0))
PLAYER_HALF_WIDTH = 0.3  # demi-largeur de la boîte du joueur (0,6 bloc)
# Motifs de clôture d'un candidat dont le type n'a pas été vérifié : il reste « connu, non cassé ».
UNVERIFIED = ("out_of_reach", "obstructed", "unsafe_support", "unsafe_overhead", "not_permitted", "aim_refused",
              "target_lost", "not_broken")
# Refus de ``break_block`` propres au candidat (les autres valent pour toute la série : même bloc, même objet tenu).
CANDIDATE_REFUSALS = {"block_mismatch": "not_same_block", "target_mismatch": "target_lost",
                      "out_of_reach": "out_of_reach", "station_protected": "not_permitted",
                      "outside_area": "not_permitted", "reverted_known": "not_permitted",
                      "target_unreadable": "target_lost", "moved": "target_lost", "observation_stale": "target_lost"}
BLOCK_KIND = "breakable"  # ``Action.kind`` d'une visée de bloc cassable (capacité ``target``, ajout)
_CODE = re.compile(r"([a-z][a-z0-9_]*) :")


# ---------------------------------------------------------------------------------------------------
# But
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class HarvestGoal:
    """But ``harvest`` : ``at`` (premier bloc), ``block`` (identifiant attendu de chaque bloc de la série), ``shape``
    (``column`` : ``at`` puis au-dessus ; ``connected`` : voisins à 6 faces ; ``tree`` :
    arbre de forme quelconque, ``tree_run``), ``max_blocks`` (1 à ``MAX_BLOCKS``, ``MAX_TREE_BLOCKS`` en ``tree``),
    ``collect`` (ramassage final et preuve d'inventaire unique), ``tool`` (meilleur outil tenu avant le premier
    cassage et après un outil cassé)."""

    at: tuple
    block: str
    shape: str = "column"
    max_blocks: int = DEFAULT_MAX_BLOCKS
    collect: bool = True
    tool: bool = True

    @property
    def max_probes(self):
        return PROBES_PER_BLOCK * self.max_blocks + (TREE_PROBES if self.shape == "tree" else 0)


def _block_id(value):
    if not isinstance(value, str) or not value:
        raise Uncertain("block : identifiant de bloc attendu.")
    name = value if ":" in value else f"minecraft:{value}"
    if not ITEM.fullmatch(name):
        raise Uncertain("block : identifiant de bloc invalide.")
    return name


def parse_harvest_goal(goal, config):
    """``HarvestGoal`` d'après un dictionnaire de but et la configuration de la session ; ``Uncertain`` (motif lisible)
    si une clé est inconnue, un champ invalide ou le centre de ``at`` hors de la zone. Aucune lecture, aucune entrée.
    La permission de casser (clé ``breaking``) n'est pas dans ``Config`` : l'exécuteur la vérifie au départ."""
    if not isinstance(goal, dict) or goal.get("kind") != "harvest":
        raise Uncertain("But : « kind » vaut harvest.")
    if set(goal) - GOAL_KEYS:
        raise Uncertain("But : clés inconnues " + ", ".join(sorted(set(goal) - GOAL_KEYS)) + ".")
    at = goal.get("at")
    if not isinstance(at, (list, tuple)) or len(at) != 3 or any(type(part) is not int for part in at):
        raise Uncertain("at : bloc [x, y, z] entier attendu.")
    at = tuple(at)
    block = _block_id(goal.get("block"))
    shape = goal.get("shape", "column")
    if shape not in SHAPES:
        raise Uncertain("shape : column, connected ou tree attendu.")
    default, bound = (DEFAULT_TREE_BLOCKS, MAX_TREE_BLOCKS) if shape == "tree" else (DEFAULT_MAX_BLOCKS, MAX_BLOCKS)
    max_blocks = goal.get("max_blocks", default)
    if type(max_blocks) is not int or not 1 <= max_blocks <= bound:
        raise Uncertain(f"max_blocks : entier de 1 à {bound} attendu.")
    flags = {}
    for key in ("collect", "tool"):
        value = goal.get(key, True)
        if type(value) is not bool:
            raise Uncertain(f"{key} : booléen attendu.")
        flags[key] = value
    zone = getattr(config, "zone", None)
    if zone is not None and not zone.contains(tuple(value + 0.5 for value in at)):
        raise Uncertain("at : ce bloc est hors de la zone autorisée de la session.")
    return HarvestGoal(at, block, shape, max_blocks, flags["collect"], flags["tool"])


# ---------------------------------------------------------------------------------------------------
# Candidats : ordre, sûreté, permission
# ---------------------------------------------------------------------------------------------------

def neighbours(block, shape):
    """Candidats découverts par le cassage de ``block`` : le bloc au-dessus (``column``), les 6 voisins (``connected``)
    ou les voisins par côtés, arêtes et coins, sans ceux du dessous sauf le bloc juste en dessous (``tree``)."""
    x, y, z = block
    if shape == "column":
        return [(x, y + 1, z)]
    if shape == "tree":
        return [(x + dx, y + dy, z + dz) for dx, dy, dz in (*AROUND, (0, -1, 0))]
    return [(x + dx, y + dy, z + dz) for dx, dy, dz in FACES]


def eye_distance(feet, block):
    """Distance de l'œil (pieds + hauteur des yeux) au centre de ``block``."""
    return math.dist(eye_position(feet), tuple(value + 0.5 for value in block))


def block_reach(feet, block):
    """Portée à comparer à celle du jeu : de l'œil au point où le regard vers le centre **entre** dans ``block`` (le jeu
    mesure jusqu'à la face touchée, pas jusqu'au centre), plus ``REACH_MARGIN``."""
    eye = eye_position(feet)
    length = eye_distance(feet, block)
    if not length:
        return REACH_MARGIN
    ray = tuple((value + 0.5 - origin) / length for value, origin in zip(block, eye, strict=True))
    return (_box_entry(eye, ray, tuple(block)) or 0.0) + REACH_MARGIN


def player_columns(feet):
    """Colonnes ``(x, z)`` que la boîte du joueur (0,6 de large) touche."""
    xs = {math.floor(feet[0] - PLAYER_HALF_WIDTH), math.floor(feet[0] + PLAYER_HALF_WIDTH)}
    zs = {math.floor(feet[2] - PLAYER_HALF_WIDTH), math.floor(feet[2] + PLAYER_HALF_WIDTH)}
    return {(x, z) for x in xs for z in zs}


def unsafe(block, feet):
    """Motif de refus de sûreté, ou ``None`` : ``unsafe_support`` pour un bloc qui porte le joueur (sous la boîte du
    joueur, y compris un appui partiel ou une demi-dalle) ; ``unsafe_overhead`` pour un bloc de ses colonnes à hauteur
    du corps ou au-dessus (sable ou gravier qui tomberait sur la tête, bloc dans lequel on se tient)."""
    x, y, z = block
    if (x, z) not in player_columns(feet):
        return None
    supports = {math.floor(feet[1] - 0.01), math.floor(feet[1]) - 1}
    if y in supports:
        return "unsafe_support"
    if y >= math.floor(feet[1]):
        return "unsafe_overhead"
    return None


def place_permitted(permissions, block):
    """Partie spatiale des permissions de cassage (``block_break.permits``) : ``(True, "allowed")`` ou ``(False,
    code)`` (``breaking_not_permitted``, ``station_protected``, ``outside_area``), sans l'identifiant du bloc. Sert à
    viser un bloc cassable avant que F3 ne dise ce qu'il est."""
    if permissions is None:
        return False, "breaking_not_permitted"
    pos = tuple(block)
    if pos in permissions.stations:
        return False, "station_protected"
    center = tuple(value + 0.5 for value in pos)
    inside = permissions.zone.contains(center)
    if inside and permissions.area is not None:
        low, high = permissions.area
        inside = all(a <= p <= b for a, p, b in zip(low, pos, high, strict=True))
    if inside and permissions.radius is not None:
        inside = math.dist(center, permissions.zone.origin) <= permissions.radius
    return (True, "allowed") if inside else (False, "outside_area")


def refusal_code(reason):
    """Code en tête d'un motif de refus (``"block_mismatch : ..."`` -> ``block_mismatch``), sinon ``""``."""
    if not isinstance(reason, str):
        return ""
    found = _CODE.match(reason.strip())
    return found.group(1) if found else ""


@dataclass
class HarvestPlan:
    """Frontière et bilan d'une série (déterministe). ``frontier`` : candidats à sonder ; ``seen`` : blocs déjà
    candidats (jamais deux fois) ; ``broken`` : blocs cassés prouvés, dans l'ordre ; ``closed`` : candidats clos
    ``{"block", "reason", ...}`` ; ``probes`` : visées tentées ; ``waiting`` : bloc gênant -> ``(candidat masqué,
    détails)`` (``connected`` seulement, voir ``defer``)."""

    goal: HarvestGoal
    frontier: list = field(default_factory=list)
    seen: set = field(default_factory=set)
    broken: list = field(default_factory=list)
    closed: list = field(default_factory=list)
    probes: int = 0
    waiting: dict = field(default_factory=dict)
    ended: str | None = None  # motif de fin de la série (``max_blocks``, ``probes_exhausted``, ``no_candidate``…)

    def __post_init__(self):
        self.add(self.goal.at)

    def add(self, block):
        block = tuple(block)
        if block not in self.seen:
            self.seen.add(block)
            self.frontier.append(block)

    def next(self, feet):
        """Prochain candidat (retiré de la frontière) : le plus proche de l'œil, à égalité le plus bas puis l'ordre de
        découverte ; ``None`` si la série est finie (``ended`` dit pourquoi)."""
        if self.ended is not None:
            return None
        if len(self.broken) >= self.goal.max_blocks:
            self.ended = "max_blocks"
            return None
        if not self.frontier:
            self.ended = "no_candidate"
            return None
        if self.probes >= self.goal.max_probes:
            self.ended = "probes_exhausted"
            return None
        order = sorted(range(len(self.frontier)),
                       key=lambda i: (round(eye_distance(feet, self.frontier[i]), 6), self.frontier[i][1], i))
        return self.frontier.pop(order[0])

    def defer(self, candidate, hit, **extra):
        """``connected`` : le regard vers ``candidate`` est arrêté par ``hit``, voisin d'une face du candidat et jamais
        candidat. Ce bloc gênant peut appartenir au même tas (une bûche cachée par une autre, essai 10.102 du
        2026-12-18) : il devient candidat, avec les mêmes contrôles (sûreté, permission, portée, puis identifiant
        vérifié par ``break_block`` avant tout appui). Le candidat masqué attend : il revient dans la frontière si le
        bloc gênant est cassé, sinon il est clos ``obstructed`` (``extra``). ``False`` (rien changé) hors de ce cas."""
        candidate, hit = tuple(candidate), tuple(hit)
        if (self.goal.shape != "connected" or hit in self.seen or hit not in neighbours(candidate, "connected")
                or any(waiting == candidate for waiting, _ in self.waiting.values())):
            return False
        self.add(hit)
        self.waiting[hit] = (candidate, dict(extra))
        return True

    def close(self, block, reason, **extra):
        self.closed.append({"block": list(block), "reason": reason, **extra})
        hidden = self.waiting.pop(tuple(block), None)
        if hidden is not None:  # le bloc gênant n'est pas cassé : le candidat masqué le reste
            self.closed.append({"block": list(hidden[0]), "reason": "obstructed", **hidden[1]})

    def record_broken(self, block):
        self.broken.append(tuple(block))
        for candidate in neighbours(block, self.goal.shape):
            self.add(candidate)
        hidden = self.waiting.pop(tuple(block), None)
        if hidden is not None:  # le bloc gênant est cassé : le candidat masqué redevient visable
            self.frontier.append(hidden[0])

    def reopen(self, reason, keep):
        """Candidats clos par ``reason`` (une déduction) que ``keep(bloc)`` dément : ils redeviennent visables."""
        wrong = [entry for entry in self.closed if entry["reason"] == reason and keep(tuple(entry["block"]))]
        for entry in wrong:
            self.closed.remove(entry)
            self.frontier.append(tuple(entry["block"]))

    def end(self, reason):
        if self.ended is None:
            self.ended = reason

    def remaining(self):
        """Blocs connus mais non cassés : candidats jamais sondés et candidats clos sans vérification de leur type
        (hors de portée, masqués, non sûrs, non permis, intacts)."""
        left = [list(block) for block in self.frontier]
        left += [entry["block"] for entry in self.closed if entry["reason"] in UNVERIFIED]
        left += [list(candidate) for candidate, _ in self.waiting.values()]  # derrière un bloc gênant jamais sondé
        return left

    def lowest(self):
        """Bloc cassé le plus bas (à égalité, le premier cassé) : où les objets de la série tombent."""
        return min(self.broken, key=lambda block: (block[1], self.broken.index(block)))


def screen_candidate(block, feet, *, permissions, block_tags=None, block_id, terrain=None, reach=DEFAULT_REACH,
                     overhead=False):
    """Contrôles **sans entrée** d'un candidat : ``None`` s'il peut être sondé, sinon ``(motif, détails)``. Ordre :
    carte du terrain (case connue vide, ou bloc connu d'un autre identifiant), sûreté, permission, portée.
    ``overhead`` (pilier) : un bloc au-dessus de la tête est admis, celui qui porte le joueur jamais."""
    if terrain is not None:
        try:
            cell = terrain.get(block)
        except (Uncertain, AttributeError, TypeError):
            cell = None
        if cell is not None and getattr(cell, "contradictions", 0) == 0:
            if cell.state == "empty":
                return "known_empty", {"source": "terrain"}
            if cell.state == "solid" and cell.block not in (None, block_id):
                return "not_same_block", {"source": "terrain", "seen": cell.block}
    danger = unsafe(block, feet)
    if danger is not None and not (overhead and danger == "unsafe_overhead" and block[1] >= math.floor(feet[1]) + 2):
        return danger, {}
    from .block_break import permits

    allowed, code = permits(permissions, block, block_id, block_tags)
    if not allowed:
        return "not_permitted", {"code": code}
    distance = block_reach(feet, block)
    if distance > reach:
        return "out_of_reach", {"distance": round(distance, 2), "reach": reach}
    return None


# ---------------------------------------------------------------------------------------------------
# Apprentissage de l'objet obtenu d'une série
# ---------------------------------------------------------------------------------------------------

def series_learning(broken_count, keys, gain, nothing=False):
    """Objet obtenu **par bloc** à apprendre d'une série, ``(gain_par_bloc | None, motif)``.

    Un seul bloc : la règle du ramassage seul s'applique (le gain, ou « rien » si le ramassage l'a jugé sans
    ambiguïté : motif ``single``). Plusieurs blocs : jamais « rien » (``series_nothing``) ; un gain seulement si tous
    les blocs ont la même clé (version, bloc, objet tenu : ``keys_differ``, ``keys_unknown`` sinon) et si chaque
    quantité se divise exactement par leur nombre (``gain_not_divisible`` sinon)."""
    if broken_count < 1:
        return None, "nothing_broken"
    if broken_count == 1:
        if gain:
            return dict(gain), "single"
        return ({} if nothing else None), ("single_nothing" if nothing else "no_gain")
    if not gain:
        return None, "series_nothing" if nothing else "no_gain"
    if len(keys) != broken_count or any(key is None for key in keys):
        return None, "keys_unknown"
    if len({tuple(key) if isinstance(key, (list, tuple)) else key for key in keys}) != 1:
        return None, "keys_differ"
    if any(count % broken_count for count in gain.values()):
        return None, "gain_not_divisible"
    return {item: count // broken_count for item, count in gain.items()}, "divided"


__all__ = ["BLOCK_KIND", "CANDIDATE_REFUSALS", "DEFAULT_MAX_BLOCKS", "HarvestGoal", "HarvestPlan", "MAX_BLOCKS",
           "MAX_HOLDS", "PROBES_PER_BLOCK", "SHAPES", "UNVERIFIED", "block_reach", "eye_distance", "neighbours",
           "parse_harvest_goal", "place_permitted", "player_columns", "refusal_code", "screen_candidate",
           "series_learning", "unsafe"]
