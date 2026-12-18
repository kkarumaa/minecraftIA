"""Ramasser les objets tombés (``collect_drops``, docs/monde-ramasser.md). Pur : aucune lecture, aucune entrée.

Interface partagée entre le but (``collect_run``) et les lecteurs d'inventaire des backends : ``PlayerReading`` et le
port ``PlayerInventoryReader``.
"""

import json
import math
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .engine import ITEM, WALK_ZONE_MARGIN
from .state import Uncertain

PLAYER_SLOTS = 36  # 0 à 8 : barre rapide ; 9 à 35 : inventaire principal (ordre de rangement vanilla)
HOTBAR = range(9)
SOURCES = ("hotbar", "full")
OFFHAND = -1  # index de la main secondaire dans les rangements prévus (``predict_slots``)

# Constantes vanilla (code du jeu, non mesurées : docs/monde-ramasser.md, à qualifier en jeu)
PICKUP_REACH_H = 1.3  # blocs : boîte de la joueuse (0,6 de large) élargie de 1 bloc horizontalement
PICKUP_REACH_V = 0.5  # blocs : élargie de 0,5 verticalement
DROP_SPREAD = 0.75  # blocs : dispersion d'un objet d'un bloc cassé (information de la preuve, jamais un critère)
ITEM_HEIGHT = 0.25  # blocs : hauteur d'un objet au sol
PLAYER_HEIGHT = 1.8
MAX_QUANTITY = 64
DEFAULT_PICKUP_DELAY = 1.0  # s : attente avant la première lecture d'après (10 ticks pour un bloc cassé)
DEFAULT_PICKUP_TIMEOUT = 2.5  # s : durée d'attente totale depuis l'arrivée
DEFAULT_MAX_DISTANCE = 12.0  # blocs entre le joueur et ``at`` au départ
DEFAULT_MAX_DROP_AGE = 240.0  # s : un objet disparaît après 300 s au sol (marge)
DEFAULT_SEARCH_MOVES = 8  # déplacements au plus de la recherche sans gain (à qualifier : essai 10.97)
DEFAULT_SEARCH_SECONDS = 20.0  # s : durée totale de la recherche sans gain (à qualifier)
MAX_SEARCH_MOVES = 16
GOAL_KEYS = {"kind", "at", "item", "quantity", "final"}
REFERENCE_MAX_AGE = 600.0  # s : âge maximal de la dernière lecture complète admise comme référence (à qualifier)


@dataclass(frozen=True)
class PlayerReading:
    """Inventaire du joueur lu par un backend.

    ``slots`` : 36 cases, index 0 à 8 la barre rapide, 9 à 35 l'inventaire principal. Une case vaut ``None`` (vide
    prouvée), ``(objet, quantité)`` ou ``False`` (non lue ou non identifiée : elle pourrait porter n'importe quoi).
    ``source`` : ``"hotbar"`` (vue de jeu, cases 9 à 35 à ``False``) ou ``"full"`` (menu du joueur ouvert puis
    refermé par le lecteur). ``selected`` : case choisie de la barre si lue. ``offhand`` : case de la main secondaire
    (``False`` si non lue). ``at`` : horloge monotone de la lecture. ``session_id`` : session de jeu de la lecture."""

    source: str
    slots: tuple
    selected: int | None = None
    offhand: object = False
    at: float = 0.0
    session_id: str = ""

    def __post_init__(self):
        if self.source not in SOURCES:
            raise ValueError(f"source : {SOURCES}")
        if len(self.slots) != PLAYER_SLOTS:
            raise ValueError(f"slots : {PLAYER_SLOTS} cases attendues")


class PlayerInventoryReader(Protocol):
    """Port d'un backend : ``read_player(source)`` rend une ``PlayerReading`` distincte (nouvelle capture) ou lève
    ``Uncertain`` (code ``hotbar_unavailable``, ``inventory_unreadable``…). ``"full"`` ouvre le menu du joueur et le
    referme, prouvés ; il part et revient en vue de jeu."""

    def read_player(self, source: str) -> PlayerReading: ...


# ---------------------------------------------------------------------------------------------------
# But
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class CollectDropsGoal:
    """But ``collect_drops`` : ``at`` (bloc d'origine des objets), ``item`` (objet attendu, ``None`` : tout gain compte)
    et ``quantity`` (quantité attendue, ``None`` : au moins 1). ``final`` : dernier ramassage de la série (défaut
    vrai) : seul lui prouve le gain par l'inventaire du joueur, une seule fois ; faux, le but approche, attend et ne lit
    que la barre rapide (indice, jamais preuve)."""

    at: tuple
    item: str | None = None
    quantity: int | None = None
    final: bool = True


def _item(value):
    if not isinstance(value, str) or not value:
        raise Uncertain("item : identifiant d'objet attendu.")
    name = value if ":" in value else f"minecraft:{value}"
    if not ITEM.fullmatch(name):
        raise Uncertain("item : identifiant d'objet invalide.")
    return name


def parse_collect_goal(goal, config):
    """``CollectDropsGoal`` d'après un dictionnaire de but et la configuration de la session ; ``Uncertain`` (motif
    lisible) si une clé est inconnue, un champ invalide ou le centre de ``at`` hors de la zone (avec la marge de la
    marche). Aucune lecture, aucune entrée."""
    if not isinstance(goal, dict) or goal.get("kind") != "collect_drops":
        raise Uncertain("But : « kind » vaut collect_drops.")
    if set(goal) - GOAL_KEYS:
        raise Uncertain("But : clés inconnues " + ", ".join(sorted(set(goal) - GOAL_KEYS)) + ".")
    at = goal.get("at")
    if not isinstance(at, (list, tuple)) or len(at) != 3 or any(type(part) is not int for part in at):
        raise Uncertain("at : bloc [x, y, z] entier attendu.")
    at = tuple(at)
    item = None if goal.get("item") is None else _item(goal["item"])
    quantity = goal.get("quantity")
    if quantity is not None and (type(quantity) is not int or not 1 <= quantity <= MAX_QUANTITY):
        raise Uncertain(f"quantity : entier de 1 à {MAX_QUANTITY} attendu.")
    final = goal.get("final", True)
    if type(final) is not bool:
        raise Uncertain("final : booléen attendu.")
    zone = getattr(config, "zone", None)
    if zone is not None and not zone.contains(tuple(value + 0.5 for value in at), WALK_ZONE_MARGIN):
        raise Uncertain("at : ce bloc est hors de la zone autorisée de la session (avec la marge de la marche).")
    return CollectDropsGoal(at, item, quantity, final)


def request_from_break(result):
    """Dictionnaire de but ``collect_drops`` d'après le champ ``break`` que ``break_block`` rend
    (``BreakResult.to_dict()`` : ``status``, ``position``, ``block``, ``expected_drop``, ``drop``…). Seul un cassage
    **prouvé** (``status`` ``broken``) donne un but, au bloc ``position``. L'objet obtenu dépend des tables de butin,
    que le moteur ne lit pas (``expected_drop`` est « probable », par exemple la pierre donne du pavé) : le but n'impose
    donc pas d'objet, tout gain confirme (note ``item_uncertain``). Un objet **inconnu** (``drop`` ``unknown``, essai
    10.96) n'empêche pas le ramassage : c'est la preuve par l'inventaire qui le dira (et l'apprendra). Seul un objet
    **connu comme « rien »** (``drop`` ``none``, par les tags ou appris) ne lance rien.
    ``Uncertain`` si le cassage n'est pas prouvé, si rien n'est attendu ou si la forme est invalide : rien n'est
    deviné. Un résultat sans champ ``drop`` (forme antérieure) garde l'ancienne règle : ``expected_drop`` ``None`` ne
    ramasse pas."""
    if not isinstance(result, dict) or result.get("status") != "broken":
        raise Uncertain("Résultat de casse : un cassage prouvé (status « broken ») est requis pour ramasser.")
    position = result.get("position")
    if (not isinstance(position, (list, tuple)) or len(position) != 3
            or any(type(part) is not int for part in position)):
        raise Uncertain("Résultat de casse : « position » [x, y, z] entière attendue.")
    drop = result.get("drop")
    if drop == "none" or (drop is None and result.get("expected_drop") is None):
        raise Uncertain("Résultat de casse : aucun objet n'est attendu, rien à ramasser.")
    return {"kind": "collect_drops", "at": list(position)}


# ---------------------------------------------------------------------------------------------------
# Rangement prévu et place
# ---------------------------------------------------------------------------------------------------

def predict_slots(reading, item, count, stack_limit):
    """Cases (index 0 à 35, ``OFFHAND`` pour la main secondaire) qui recevront ``count`` ``item`` (règle du jeu) :
    case choisie, main secondaire, piles partielles de 0 à 35, puis première case vide de 0 à 35. Rend la liste des
    index touchés, dans l'ordre, ou ``None`` si l'on ne peut pas la prédire : case inconnue (``False``) rencontrée
    avant que tout soit rangé, case choisie inconnue, ou taille de pile inconnue avec une pile de cet objet déjà
    présente. Taille de pile inconnue (``stack_limit`` ``None``) sans pile de l'objet : les premières cases vides
    (au plus ``count``), sur-ensemble prudent de ce que le jeu utilisera."""
    if type(count) is not int or count < 1:
        raise ValueError("count : entier positif attendu.")
    slots = reading.slots
    if reading.selected not in HOTBAR:
        # Case choisie non lue (lecture complète par le menu) : elle ne compte que si une pile de l'objet est dans la
        # barre. Sans cela, l'ordre du jeu est connu sans elle.
        if any(slots[i] is False or slots[i] is not None and slots[i][0] == item for i in HOTBAR):
            return None
        sequence = [OFFHAND, *range(PLAYER_SLOTS)]
    else:
        sequence = [reading.selected, OFFHAND, *range(PLAYER_SLOTS)]
    remaining, touched, seen = count, [], set()

    def cell_of(index):
        return reading.offhand if index == OFFHAND else slots[index]

    for index in sequence:  # cases pouvant déjà porter l'objet, dans l'ordre du jeu (la case choisie une seule fois)
        if remaining <= 0:
            return touched
        if index in seen:
            continue
        seen.add(index)
        cell = cell_of(index)
        if cell is False:
            return None
        if cell is None or cell[0] != item:
            continue
        if stack_limit is None:
            return None
        space = stack_limit - cell[1]
        if space > 0:
            if index not in touched:
                touched.append(index)
            remaining -= min(space, remaining)
    if remaining <= 0:
        return touched
    for index in range(PLAYER_SLOTS):
        if remaining <= 0:
            break
        cell = slots[index]
        if cell is False:
            return None
        if cell is None:
            touched.append(index)
            remaining -= stack_limit if stack_limit is not None else 1
    return touched


def room_for(reading, item, quantity, stack_limit):
    """La place est-elle **prouvée** pour ``quantity`` ``item`` (R4) ? Seules les cases lues comptent. ``item`` ``None``
    (objet attendu inconnu) : au moins une case vide. Taille de pile connue : place des piles partielles de l'objet
    plus cases vides. Taille inconnue : une case vide par objet attendu (comme E8.2)."""
    cells = reading.slots
    empty = sum(1 for cell in cells if cell is None)
    if item is None:
        return empty >= 1
    wanted = 1 if quantity is None else quantity
    if stack_limit is None:
        return empty >= wanted
    partial = sum(stack_limit - cell[1] for cell in cells if cell and cell[0] == item and cell[1] < stack_limit)
    return partial + empty * stack_limit >= wanted


# ---------------------------------------------------------------------------------------------------
# Boîte de ramassage
# ---------------------------------------------------------------------------------------------------

def in_pickup_box(feet, at):
    """Un objet au repos dans le bloc ``at`` (centre horizontal, posé sur le sol de la case) est-il dans la boîte de
    ramassage d'un joueur dont les pieds sont à ``feet`` ``(x, y, z)`` ? Boîte du joueur élargie de ``PICKUP_REACH_H``
    (de part et d'autre du centre) et de ``PICKUP_REACH_V`` verticalement."""
    horizontal = max(abs(feet[0] - (at[0] + 0.5)), abs(feet[2] - (at[2] + 0.5)))
    if horizontal > PICKUP_REACH_H + 1e-9:
        return False
    return at[1] + ITEM_HEIGHT >= feet[1] - PICKUP_REACH_V and at[1] <= feet[1] + PLAYER_HEIGHT + PICKUP_REACH_V


def in_column(feet, at):
    """Les pieds ``(x, y, z)`` sont-ils dans la colonne (blocs entiers) du bloc ``at`` ET dans sa boîte de ramassage ?
    Critère d'arrivée quand le bloc d'origine est une colonne sûre (essai 10.97 : l'objet roule hors de portée de la
    colonne voisine)."""
    return (math.floor(feet[0]) == at[0] and math.floor(feet[2]) == at[2]) and in_pickup_box(feet, at)


def search_columns(at):
    """Les 8 colonnes autour de ``at`` (``[x, z]``), dans un ordre fixe : côtés (nord, est, sud, ouest) puis angles."""
    return [[at[0] + dx, at[2] + dz] for dx, dz in
            ((0, -1), (1, 0), (0, 1), (-1, 0), (1, -1), (1, 1), (-1, 1), (-1, -1))]


def pickup_column(feet):
    """Colonne ``[x, z]`` (blocs entiers) où se tient le joueur : celle de la preuve du ramassage."""
    return [math.floor(feet[0]), math.floor(feet[2])]


# ---------------------------------------------------------------------------------------------------
# Jugement du gain
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Verdict:
    """Jugement d'un gain : ``status`` ``succeeded`` (complet ou **partiel**, décision du joueur 2026-12-18) ou
    ``blocked`` (gain nul) ; ``reason`` ``drops_collected``, ``drops_partial`` ou ``drops_missing`` ; ``gain`` :
    ``{objet: quantité}`` prouvé (cases lues des deux côtés) ; ``other_gains`` : gains d'objets autres que l'objet
    attendu ; ``notes`` : ``more_than_expected``, ``item_uncertain``, ``other_gains`` ; ``unread_cells`` : cases non
    comparables (non lues d'un côté au moins) ; ``missing`` : quantité attendue manquante (pour ``drops_partial``, le
    manque chiffré, ``succeeded`` quand même)."""

    status: str
    reason: str
    gain: dict
    other_gains: dict = field(default_factory=dict)
    notes: tuple = ()
    unread_cells: int = 0
    missing: int = 0

    def produced(self, goal):
        """``[{item, count}]`` du gain prouvé de l'objet attendu (tous les gains sans objet attendu)."""
        gain = self.gain if goal.item is None else {goal.item: self.gain.get(goal.item, 0)}
        return tuple({"item": item, "count": count} for item, count in sorted(gain.items()) if count > 0)


def _count(cells):
    total = Counter()
    for cell in cells:
        if cell:
            total[cell[0]] += cell[1]
    return total


def judge(before, after, goal):
    """``Verdict`` du gain entre deux lectures (``PlayerReading``) : gain net par objet sur les cases **lues des deux
    côtés** seulement (jamais une case ``False``) ; une main secondaire lue des deux côtés compte aussi. Un gain
    prouvé est un minimum : une case non comparable a pu en recevoir davantage."""
    comparable = [i for i in range(PLAYER_SLOTS) if before.slots[i] is not False and after.slots[i] is not False]
    old = _count([before.slots[i] for i in comparable])
    new = _count([after.slots[i] for i in comparable])
    if before.offhand is not False and after.offhand is not False:
        old += _count([before.offhand])
        new += _count([after.offhand])
    net = {item: new[item] - old[item] for item in new if new[item] - old[item] > 0}
    unread = PLAYER_SLOTS - len(comparable)
    notes = []
    if goal.item is None:
        got, other = sum(net.values()), {}
        if got > 0:
            notes.append("item_uncertain")
    else:
        got = net.get(goal.item, 0)
        other = {item: count for item, count in net.items() if item != goal.item}
    if other:
        notes.append("other_gains")
    wanted = 1 if goal.quantity is None else goal.quantity
    if got >= wanted:
        if goal.quantity is not None and got > goal.quantity:
            notes.append("more_than_expected")
        return Verdict("succeeded", "drops_collected", net, other, tuple(notes), unread)
    if got == 0:
        return Verdict("blocked", "drops_missing", net, other, tuple(notes), unread, wanted)
    return Verdict("succeeded", "drops_partial", net, other, tuple(notes), unread, wanted - got)


# ---------------------------------------------------------------------------------------------------
# Configuration facultative
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class CollectSettings:
    """Réglages de ``collect_drops`` (clé facultative de la configuration, tous à qualifier en jeu)."""

    pickup_delay: float = DEFAULT_PICKUP_DELAY
    pickup_timeout: float = DEFAULT_PICKUP_TIMEOUT
    max_distance: float = DEFAULT_MAX_DISTANCE
    max_drop_age: float = DEFAULT_MAX_DROP_AGE
    search_moves: int = DEFAULT_SEARCH_MOVES  # 0 : aucune recherche des colonnes voisines
    search_seconds: float = DEFAULT_SEARCH_SECONDS


SETTING_LIMITS = {"pickup_delay": 10.0, "pickup_timeout": 30.0, "max_distance": 32.0, "max_drop_age": 6000.0,
                  "search_seconds": 120.0}


def parse_collect_drops(data):
    """Valide la clé facultative ``collect_drops`` d'une configuration (dictionnaire déjà lu) : absente, les valeurs par
    défaut ; sinon un dictionnaire de nombres positifs bornés (``pickup_timeout`` au moins ``pickup_delay``). Valeur
    sans effet sur ``asdict(Config)``."""
    value = data.get("collect_drops")
    if value is None:
        return CollectSettings()
    if not isinstance(value, dict) or set(value) - set(SETTING_LIMITS) - {"search_moves"}:
        raise Uncertain("collect_drops : dictionnaire de " + ", ".join([*SETTING_LIMITS, "search_moves"]) + " attendu.")
    values = {}
    if "search_moves" in value:
        moves = value["search_moves"]
        if type(moves) is not int or not 0 <= moves <= MAX_SEARCH_MOVES:
            raise Uncertain(f"collect_drops.search_moves : entier de 0 à {MAX_SEARCH_MOVES} attendu.")
        values["search_moves"] = moves
    for key, limit in SETTING_LIMITS.items():
        if key not in value:
            continue
        number = value[key]
        if type(number) not in (int, float) or not math.isfinite(number) or not 0 < number <= limit:
            raise Uncertain(f"collect_drops.{key} : nombre de 0 (exclu) à {limit:g} attendu.")
        values[key] = float(number)
    settings = CollectSettings(**values)
    if settings.pickup_timeout < settings.pickup_delay:
        raise Uncertain("collect_drops : pickup_timeout au moins égal à pickup_delay.")
    return settings


def load_collect_drops(path):
    """Lit uniquement la clé ``collect_drops`` d'un fichier de configuration (défauts si fichier ou clé absent)."""
    if path is None or not Path(path).is_file():
        return CollectSettings()
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise Uncertain("Configuration JSON invalide.")
    return parse_collect_drops(data)
