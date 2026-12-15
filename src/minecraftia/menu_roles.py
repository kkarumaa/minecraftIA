"""Rôles des cases de l'établi et du four (lot E8.1, docs/fabrication-cuisson.md D2 et D4).

``screen_menus.read_interface`` rend, pour toute interface à cases, ``MenuReading.slots`` : le conteneur d'abord,
puis les 36 cases du joueur (27 de l'inventaire en rangées, puis la barre rapide). Ce module fixe les **indices** de
ces cases par interface et offre une lecture exploitable de leur contenu. Les indices reprennent l'ordre des
gabarits de ``screen_layout`` (un test les compare) :

- établi (``Interface.CRAFTING``, 46 cases) : 0 = résultat ; 1 à 9 = grille 3 x 3 en rangées (haut-gauche = 1) ;
  10 à 36 = inventaire principal ; 37 à 45 = barre rapide ;
- inventaire du joueur (``Interface.INVENTORY``, 46 cases, E8.2) : 0 = résultat ; 1 à 4 = grille 2 x 2 en rangées ;
  5 à 8 = armure ; 9 = main secondaire ; 10 à 36 = inventaire principal ; 37 à 45 = barre rapide ;
- four (``Interface.FURNACE``, 39 cases) : 0 = entrée ; 1 = combustible ; 2 = sortie ; 3 à 29 = inventaire principal ;
  30 à 38 = barre rapide ; ``MenuReading.progress`` = flèche de progression (0 à 1), ``MenuReading.flame`` = flamme du
  combustible (0 à 1), toutes deux lues par masque de forme (``screen_gauges``, E8.3).

Une case est **vide** (``state == "empty"``), **occupée** (``"stack"``, objet et quantité lus) ou **inconnue**
(``"unknown"`` : illisible, couverte, ou sous le curseur ; jamais confondue avec vide). Les cases du joueur ne se
lisent qu'avec un curseur garé (``InterfaceReading.parking_point``).
"""

from __future__ import annotations

from dataclasses import dataclass

from .screen_observation import Interface
from .state import Uncertain

PLAYER_SLOTS = 36

# Rôles de l'établi (3 x 3).
CRAFTING_RESULT = 0
CRAFTING_GRID = tuple(range(1, 10))
CRAFTING_CONTAINER = 10

# Rôles du four.
FURNACE_INPUT = 0
FURNACE_FUEL = 1
FURNACE_OUTPUT = 2
FURNACE_CONTAINER = 3

# Rôles de l'inventaire du joueur (grille de fabrication 2 x 2, E8.2) : même ordre que le gabarit ``inventory``.
INVENTORY_GRID = (1, 2, 3, 4)
INVENTORY_CONTAINER = 10

# Table des rôles : interface -> rôle -> indices. ``player_main`` et ``player_hotbar`` suivent le conteneur.
ROLES = {
    Interface.CRAFTING: {"result": (CRAFTING_RESULT,), "craft": CRAFTING_GRID,
                         "player_main": tuple(range(CRAFTING_CONTAINER, CRAFTING_CONTAINER + 27)),
                         "player_hotbar": tuple(range(CRAFTING_CONTAINER + 27, CRAFTING_CONTAINER + 36))},
    Interface.INVENTORY: {"result": (CRAFTING_RESULT,), "craft": INVENTORY_GRID, "armor": (5, 6, 7, 8),
                          "offhand": (9,),
                          "player_main": tuple(range(INVENTORY_CONTAINER, INVENTORY_CONTAINER + 27)),
                          "player_hotbar": tuple(range(INVENTORY_CONTAINER + 27, INVENTORY_CONTAINER + 36))},
    Interface.FURNACE: {"input": (FURNACE_INPUT,), "fuel": (FURNACE_FUEL,), "output": (FURNACE_OUTPUT,),
                        "player_main": tuple(range(FURNACE_CONTAINER, FURNACE_CONTAINER + 27)),
                        "player_hotbar": tuple(range(FURNACE_CONTAINER + 27, FURNACE_CONTAINER + 36))},
}
SLOT_COUNTS = {Interface.CRAFTING: CRAFTING_CONTAINER + PLAYER_SLOTS,
               Interface.INVENTORY: INVENTORY_CONTAINER + PLAYER_SLOTS,
               Interface.FURNACE: FURNACE_CONTAINER + PLAYER_SLOTS}


def slot_indices(kind, role):
    """Indices de cases de ``role`` dans l'interface ``kind``. ``Uncertain`` si l'interface ou le rôle est inconnu."""
    try:
        return ROLES[kind][role]
    except (KeyError, TypeError):
        raise Uncertain("Rôle de case inconnu pour cette interface.") from None


def role_of(kind, index):
    """Rôle de la case ``index`` de l'interface ``kind``, ou ``None``."""
    for role, indices in ROLES.get(kind, {}).items():
        if index in indices:
            return role
    return None


@dataclass(frozen=True)
class SlotState:
    """Contenu lu d'une case : ``state`` ``empty``, ``stack`` (``item``, ``count``) ou ``unknown``."""

    index: int
    state: str
    item: str | None = None
    count: int = 0

    @property
    def known(self):
        return self.state != "unknown"


def slot_state(slot):
    """``SlotState`` d'un ``SlotReading``. Une pile n'est connue que si l'objet **et** la quantité le sont."""
    item, count = slot.item, slot.count
    if item.ok and item.value is None and count.ok and count.value in (None, 0):
        return SlotState(slot.index, "empty")
    if item.ok and item.value is not None and count.ok and type(count.value) is int and count.value > 0:
        return SlotState(slot.index, "stack", item.value, count.value)
    return SlotState(slot.index, "unknown")


@dataclass(frozen=True)
class CraftingView:
    """Établi : ``grid`` (9 ``SlotState`` en rangées), ``result``, ``player`` (36 : inventaire puis barre rapide)."""

    grid: tuple
    result: SlotState
    player: tuple


@dataclass(frozen=True)
class FurnaceView:
    """Four : ``input``, ``fuel``, ``output``, ``player`` (36), ``progress`` (flèche de 0 à 1 ; ``None`` illisible),
    ``flame`` (flamme du combustible, 0 à 1, E8.3 ; ``None`` illisible ou non lue)."""

    input: SlotState
    fuel: SlotState
    output: SlotState
    player: tuple
    progress: float | None
    flame: float | None = None

    @property
    def burning(self):
        """Combustible en cours de combustion : ``True``/``False`` d'après la flamme, ``None`` si elle n'est pas lue."""
        return None if self.flame is None else self.flame > 0


def _slots(reading, kind):
    """Cases d'un ``InterfaceReading`` ou d'un ``MenuReading`` de l'interface ``kind``, sinon ``Uncertain``."""
    menu = getattr(reading, "menu", reading)
    interface = getattr(menu, "kind", None)
    if interface is None or not interface.ok or interface.value is not kind:
        raise Uncertain(f"L'interface lue n'est pas {kind.value}.")
    if len(menu.slots) != SLOT_COUNTS[kind]:
        raise Uncertain(f"Nombre de cases inattendu pour {kind.value} : {len(menu.slots)}.")
    return menu, tuple(slot_state(slot) for slot in menu.slots)


def read_crafting(reading):
    """``CraftingView`` d'une lecture d'établi ; ``Uncertain`` si ce n'est pas un établi."""
    _, states = _slots(reading, Interface.CRAFTING)
    return CraftingView(tuple(states[i] for i in CRAFTING_GRID), states[CRAFTING_RESULT],
                        states[CRAFTING_CONTAINER:])


def read_furnace(reading):
    """``FurnaceView`` d'une lecture de four ; ``Uncertain`` si ce n'est pas un four."""
    menu, states = _slots(reading, Interface.FURNACE)
    progress = menu.progress.value if menu.progress.ok and menu.progress.value is not None else None
    flame = menu.flame.value if menu.flame.ok and menu.flame.value is not None else None
    return FurnaceView(states[FURNACE_INPUT], states[FURNACE_FUEL], states[FURNACE_OUTPUT],
                       states[FURNACE_CONTAINER:], progress, flame)
