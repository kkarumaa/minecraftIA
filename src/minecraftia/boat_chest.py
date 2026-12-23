"""Coffre d'un bateau ou d'un radeau, et laisse : décisions pures (BAT-08, BAT-10 ; docs/eau-et-bateaux.md, tâche C4).

Aucune capture, aucune entrée : ``runtime.screen_boat_chest`` lit et presse. Le module dit :

- quels bateaux portent peut-être un contenu (``may_hold``) ;
- ce qu'une lecture du menu prouve de ce contenu (``chest_state``, ``ChestSeen``) ;
- si le bateau peut être frappé (``strike_refusal``) : casser un bateau répand ce qu'il contient ;
- les préconditions visibles du moteur (``plan_chest``), celles des coffres ;
- si la laisse est offerte (``leash_offer``).

**Un coffre posé par la session et jamais ouvert n'est pas prouvé vide.** L'objet posé peut garder un contenu (données
d'entité), et un entonnoir ou un autre joueur peut remplir le coffre ensuite. Seule une lecture complète des 27 cases,
récente et faite à la place où l'on va frapper, le prouve.
"""

import math
import re
from dataclasses import dataclass

from .navigation import Action
from .state import Uncertain

CHEST_OPEN, CHEST_TRANSFER = "open_boat_chest", "transfer_boat_chest"
CHEST_SLOTS = 27  # de mémoire, **à qualifier** : même menu qu'un coffre simple
EMPTY, OCCUPIED, UNREAD = "empty", "occupied", "unread"
PROOF_SECONDS = 20.0  # âge maximal de la lecture qui prouve le coffre vide, à chaque coup ; **à qualifier**
PROOF_PLACE = 0.05  # bloc entre le point visé à l'ouverture et celui du coup
# Mots d'un identifiant de bateau qui annoncent un contenu. ``chest`` : jeu vanilla ; les autres : bateaux de mods.
CONTAINER_WORDS = frozenset({"chest", "barrel", "shulker", "hopper", "storage", "crate", "furnace"})
# Demandes qui laissent valoir la preuve « vide » entre l'ouverture et les coups ; toute autre l'efface.
KEEPS_PROOF = frozenset({CHEST_OPEN, CHEST_TRANSFER, "close", "recover_boat"})
LEASH_VERSION = (1, 21)  # de mémoire, **à qualifier** : première version où un bateau s'attache


@dataclass(frozen=True)
class ChestSeen:
    """Dernière lecture du coffre : ``at`` : son instant ; ``near`` : point ``(x, z)`` où le bateau était visé ;
    ``used`` : cases occupées, ``None`` si l'état est ``unread``."""

    state: str
    at: float
    near: tuple
    used: int | None = None

    def public(self):
        return {"state": self.state, "used": self.used}


def may_hold(boat):
    """Le bateau de la session porte-t-il peut-être un contenu ? D'après son objet **et** son entité."""
    return any(CONTAINER_WORDS & set(re.split(r"[^a-z0-9]+", name)) for name in (boat.item, boat.entity) if name)


def item_may_hold(item):
    return bool(CONTAINER_WORDS & set(re.split(r"[^a-z0-9]+", item)))


def chest_state(cells):
    """``(état, cases occupées)`` d'une lecture : ``None`` case vide, ``False`` non lue, autre valeur : occupée. Une
    seule case non lue ou un autre nombre de cases interdit ``empty``."""
    if cells is None or len(cells) != CHEST_SLOTS:
        return UNREAD, None
    used = sum(cell is not None and cell is not False for cell in cells)
    if used:
        return OCCUPIED, used
    return (UNREAD, None) if any(cell is False for cell in cells) else (EMPTY, 0)


def strike_refusal(boat, now, point=None):
    """Motif qui interdit de frapper le bateau de la session à l'instant ``now``, ou ``None``. ``point`` ``(x, z)`` :
    place visée du coup."""
    if not may_hold(boat):
        return None
    seen = boat.chest
    if seen is None or seen.state not in (EMPTY, OCCUPIED):
        return "chest_unproven"
    if seen.state == OCCUPIED:
        return "chest_not_empty"
    if not 0 <= now - seen.at <= PROOF_SECONDS:
        return "chest_stale"
    if point is not None and math.dist(point, seen.near) > PROOF_PLACE:
        return "chest_moved"  # rien ne dit que ce bateau est celui dont le coffre a été lu
    return None


def left_behind(boat):
    """Bateau laissé sur place : objet et case de sa dernière place connue."""
    return {"item": boat.item, "at": [math.floor(boat.near[0]), boat.at[1], math.floor(boat.near[1])]}


def plan_chest(config, state, name, args):
    """Préconditions visibles du moteur : celles d'``open`` et de ``transfer_exact``, sauf la déclaration du coffre
    dans la configuration, que remplace le bateau posé et prouvé par la session (jugé par le backend)."""
    from .engine import ItemUnidentified, anonymous_blockers, inventory_view, known_counts, unidentified_message

    reading = state.reading
    if config.require_day and reading.phase != "jour":
        raise Uncertain("Le coffre d'un bateau ne s'utilise que de jour, comme tout coffre.")
    if name == CHEST_OPEN:
        if (reading.screen != "jeu" or reading.position is None or reading.yaw is None or reading.pitch is None
                or reading.empty_hands is not True):
            raise Uncertain("Ouvrir le coffre du bateau exige la vue de jeu et les mains vides.")
        return Action(name, seconds=0.0)
    if (reading.screen != "coffre" or reading.position is None or not state.cursor_empty
            or state.open_chest is not None):
        raise Uncertain("Le transfert exige le coffre du bateau ouvert et un curseur vide.")
    chest, player = inventory_view(state, "chest"), inventory_view(state, "player")
    if len(chest) != CHEST_SLOTS:
        raise Uncertain("Le menu ouvert n'a pas la taille du coffre d'un bateau.")
    blockers = anonymous_blockers(state, args["item"])
    if blockers:
        raise ItemUnidentified(unidentified_message(args["item"], blockers))
    source = known_counts(chest if args["direction"] == "take" else player)
    if source.get(args["item"], 0) < args["quantity"]:
        raise Uncertain("Stock source insuffisant.")
    return Action(name, **args)


def leash_offer(version):
    """``{"offered", "reason"}`` pour tirer un bateau en laisse (BAT-10). Aucune donnée du client connue du dépôt ne
    dit qu'un bateau s'attache : un numéro de version, même assez grand, ne le prouve pas. La laisse n'est donc jamais
    offerte ; ``reason`` dit pourquoi."""
    found = re.match(r"(\d+)\.(\d+)", version) if isinstance(version, str) else None
    if found is None:
        reason = "version_unknown"
    elif tuple(map(int, found.groups())) < LEASH_VERSION:
        reason = "version_without_boat_leash"
    else:
        reason = "leash_not_in_game_data"
    return {"offered": False, "reason": reason}


__all__ = ["CHEST_OPEN", "CHEST_SLOTS", "CHEST_TRANSFER", "EMPTY", "KEEPS_PROOF", "OCCUPIED", "PROOF_SECONDS",
           "UNREAD", "ChestSeen", "chest_state", "item_may_hold", "leash_offer", "left_behind", "may_hold",
           "plan_chest", "strike_refusal"]
