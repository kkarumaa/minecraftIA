"""Prise partielle d'une pile (D2 bis) et fabrication rapide (D2) : logique pure du lot E8.2.

Aucune entrée, aucune lecture d'écran : ce module décide à partir du **contenu lu** des cases (``MenuView``) et prépare
des listes de clics (``Click``) que ``runtime/screen_batch.py`` rejoue sous garde. Il offre :

- ``plan_split`` : déplacer exactement K objets d'une case source vers une ou plusieurs cases de destination
  (saisir la pile, un clic droit par objet, reposer le reste ; pile entière : saisie et pose) ;
- ``plan_craft`` : remplir la grille d'une recette avec exactement N objets par case (prises partielles depuis
  l'inventaire du joueur), puis la prise du résultat par Maj + clic gauche ;
- ``verify_split``, ``verify_fill`` et ``verify_done`` : preuves d'effet sur des lectures complètes curseur garé ;
- ``plan_visit`` : plan d'entrées d'une « visite » (déplacement du pointeur sur une case puis un ou plusieurs clics de
  la même sorte), aux délais nommés ci-dessous.

Rythme (docs/execution-ecran.md 10.66, mesuré en solo à 120 images par seconde) : les valeurs sont provisoires, **à
requalifier** (fréquence d'images plus basse, Forge, serveur).

Aucun renvoi : une entrée émise n'est jamais rejouée, et la lecture qui suit un lot dit ce qui s'est produit.
Le module n'importe jamais ``runtime/``.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field

from .crafting_plan import room_for
from .menu_roles import ROLES, SLOT_COUNTS, slot_state
from .screen_actions import Effect, EffectCheck, Next
from .screen_input import (
    DEFAULT_LIMITS,
    LEFT_BUTTON,
    RIGHT_BUTTON,
    InputPlan,
    InputRefused,
    InputStep,
    PlanScope,
    StepKind,
    button_down,
    button_up,
    key_down,
    key_up,
    validate_plan,
    wait,
)
from .screen_observation import BLOCKING_PROBLEMS, Interface
from .stack_sizes import known_limit

BATCH_MOVE_SETTLE = 0.010  # s, attente après le déplacement du pointeur avant le premier appui (10.66 : 5 ms fiable)
BATCH_CLICK_GAP = 0.005  # s, entre deux clics sur une même case (10.66 : aucun clic perdu jusqu'à 1 ms)
# s, appui court propre aux lots (``MIN_HOLD`` global inchangé : 20 ms). 10.66 : appuis fiables jusqu'à 0,5 ms sur une
# même case ; 10 ms est à requalifier en jeu pour les clics qui suivent un déplacement.
BATCH_HOLD = 0.010
BATCH_MAX_BLIND = 0.6  # s au plus entre deux confirmations d'écran d'un lot : au-delà, la visite suivante en exige une
CLICKS_PER_PLAN = 8  # clics au plus par visite : une garde de menu entre deux visites, Maj tenue moins de 0,3 s
MAX_PLAN_CLICKS = 700  # clics au plus pour un lot (borne dure : jamais un lot sans fin)
MAX_UNREAD_SLOTS = 4  # cases non lues tolérées (les mêmes avant et après) : jamais utilisées par une action

LEFT, RIGHT = "left", "right"
CHEST_CONTAINERS = (27, 54)
SPLIT_ROLES = frozenset({"container", "craft", "input", "fuel", "offhand", "player_main", "player_hotbar"})
SUPPORTED = (Interface.CHEST, Interface.CRAFTING, Interface.INVENTORY, Interface.FURNACE)
CRAFT_INTERFACES = {Interface.CRAFTING: 3, Interface.INVENTORY: 2}  # largeur de la grille


@dataclass(frozen=True)
class Click:
    """Un clic de case : ``button`` ``left`` ou ``right`` ; ``shift`` : Maj tenue (transfert rapide)."""

    slot: int
    button: str = LEFT
    shift: bool = False


@dataclass(frozen=True)
class BatchResult:
    """Issue d'un lot : ``done`` (effet prouvé par une lecture complète distincte), ``refused`` (aucune entrée),
    ``restored`` (entrées émises, effet non obtenu, état d'avant prouvé de nouveau), ``partial`` (fabrication partielle
    cohérente, grille vidée), ``absent`` (état d'avant relu deux fois : rien n'a été produit, jamais renvoyé),
    ``suspended`` (état autre ou ambigu : l'opérateur tranche) ou ``unresolved`` (preuve non concluante : relire).
    ``clicks`` : clics émis ; ``reads`` : lectures complètes ; ``data`` : détails (quantités, cases)."""

    status: str
    reason: str
    action: str = ""
    effect: str | None = None
    clicks: int = 0
    plans: int = 0
    reads: int = 0
    detail: str = ""
    data: dict = field(default_factory=dict)

    def to_dict(self):
        return {"status": self.status, "reason": self.reason, "action": self.action, "effect": self.effect,
                "clicks": self.clicks, "plans": self.plans, "reads": self.reads, "detail": self.detail,
                **({"data": self.data} if self.data else {})}


def refuse(code, message):
    return InputRefused(code, message)


# ---------------------------------------------------------------------------------------------------
# Lecture : contenu des cases
# ---------------------------------------------------------------------------------------------------

def contents_of(states):
    """Contenu par case : ``None`` (vide), ``(objet, quantité)`` ou ``False`` (non lue)."""
    return tuple(None if s.state == "empty" else (s.item, s.count) if s.state == "stack" else False for s in states)


@dataclass(frozen=True)
class MenuView:
    """Ce qu'une lecture complète garée dit du menu : ``contents`` (une entrée par case), ``cursor_empty`` (``True``,
    ``False`` ou ``None`` si illisible), ``version`` du client (tailles de pile), ``seq`` et ``captured_at``."""

    kind: Interface
    contents: tuple
    cursor_empty: bool | None
    version: str | None = None
    seq: int = -1
    captured_at: float = 0.0
    window: object = None
    fingerprint: str = ""
    centers: tuple = ()
    progress: float | None = None  # four : flèche de progression (0 à 1), ``None`` si illisible ou autre interface
    flame: float | None = None  # four : flamme du combustible (0 à 1), ``None`` si illisible ou non lue


def slot_count_ok(kind, size):
    if kind is Interface.CHEST:
        return size - 36 in CHEST_CONTAINERS
    return SLOT_COUNTS.get(kind) == size


def menu_view(read, version=None):
    """``MenuView`` d'une ``ScreenRead`` ; ``InputRefused`` si l'interface n'est pas une de ``SUPPORTED``, si son
    identification n'est pas établie ou si le nombre de cases est inattendu."""
    observation = read.observation
    menu = observation.menu
    field_ = observation.interface
    if (any(problem.code in BLOCKING_PROBLEMS for problem in observation.problems) or observation.window.minimized
            or not observation.window.foreground):
        raise refuse("observation_blocked", "Observation incohérente ou périmée, ou fenêtre non au premier plan : "
                                            "aucun clic.")
    if menu is None or not field_.ok or field_.value not in SUPPORTED or not menu.kind.ok \
            or menu.kind.value is not field_.value:
        raise refuse("interface_unconfirmed", "Interface de fabrication ou de conteneur non confirmée : aucun clic.")
    kind = field_.value
    if not slot_count_ok(kind, len(menu.slots)):
        raise refuse("slot_count", f"Nombre de cases inattendu pour {kind.value} : {len(menu.slots)}.")
    cursor = menu.cursor_empty.value if menu.cursor_empty.ok else None
    progress = menu.progress.value if kind is Interface.FURNACE and menu.progress.ok else None
    flame = menu.flame.value if kind is Interface.FURNACE and menu.flame.ok else None
    return MenuView(kind, contents_of(tuple(slot_state(slot) for slot in menu.slots)), cursor, version,
                    observation.seq, observation.captured_at, observation.window, menu.fingerprint,
                    tuple(slot.center for slot in menu.slots), progress, flame)


def slot_role(kind, size, index):
    """Rôle de la case ``index`` pour ``kind`` à ``size`` cases (le coffre n'a que ``container`` et le joueur)."""
    if type(index) is not int or not 0 <= index < size:
        return None
    if kind is Interface.CHEST:
        container = size - 36
        return "container" if index < container else "player_main" if index < container + 27 else "player_hotbar"
    for role, indices in ROLES.get(kind, {}).items():
        if index in indices:
            return role
    return None


def player_slots(kind, size):
    return tuple(i for i in range(size) if slot_role(kind, size, i) in ("player_main", "player_hotbar"))


def stack_cap(item, contents, version, stacks=None):
    """Taille de pile connue de ``item`` : maximum prouvé ou valeur qualifiée (``stack_sizes``) sinon la plus grande
    pile vue à l'écran (preuve qu'elle admet au moins cette quantité ; avec ``stacks``, la plus grande vue depuis le
    début de la session) ; ``None`` si aucune."""
    known = known_limit(stacks, item, version)
    if known is not None:
        return known
    seen = max((c[1] for c in contents if c and c[0] == item), default=0)
    if stacks is not None:
        seen = max(seen, stacks.lower(item, version))
    return seen or None


# ---------------------------------------------------------------------------------------------------
# Modèle du clic (règles du jeu), pour contrôler un plan avant de l'émettre
# ---------------------------------------------------------------------------------------------------

def apply_clicks(contents, clicks, cap_of):
    """Applique ``clicks`` à ``contents`` selon les règles de pose du jeu (clic gauche : saisie, pose de toute la pile,
    fusion, échange ; clic droit : moitié, un objet) ; rend ``(contenu, pile portée)``. Maj + clic n'est pas modélisé
    (refusé). ``cap_of(objet)`` : taille de pile."""
    slots, carried = list(contents), None
    for click in clicks:
        if click.shift or click.button not in (LEFT, RIGHT) or slots[click.slot] is False:
            raise refuse("click_unmodeled", "Clic non modélisé.")
        cell = slots[click.slot]
        if click.button == LEFT:
            if carried is None:
                slots[click.slot], carried = None, cell
            elif cell is None:
                slots[click.slot], carried = carried, None
            elif cell[0] == carried[0]:
                moved = min(carried[1], max(0, cap_of(cell[0]) - cell[1]))
                slots[click.slot] = (cell[0], cell[1] + moved)
                carried = (carried[0], carried[1] - moved) if carried[1] - moved else None
            else:
                slots[click.slot], carried = carried, cell
        else:
            if carried is None:
                if cell is not None:
                    half = (cell[1] + 1) // 2
                    slots[click.slot] = (cell[0], cell[1] - half) if cell[1] - half else None
                    carried = (cell[0], half)
            elif cell is None:
                slots[click.slot] = (carried[0], 1)
                carried = (carried[0], carried[1] - 1) if carried[1] > 1 else None
            elif cell[0] == carried[0] and cell[1] < cap_of(cell[0]):
                slots[click.slot] = (cell[0], cell[1] + 1)
                carried = (carried[0], carried[1] - 1) if carried[1] > 1 else None
            else:
                slots[click.slot], carried = carried, cell
    return tuple(slots), carried


# ---------------------------------------------------------------------------------------------------
# Prise partielle (D2 bis)
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class SplitPlan:
    """``clicks`` à émettre ; ``before`` et ``expected`` : contenu de chaque case avant et après ; ``source``,
    ``quantity`` (par destination) et ``destinations`` ; ``total`` : objets déplacés."""

    kind: Interface
    source: int
    quantity: int
    destinations: tuple
    clicks: tuple
    before: tuple
    expected: tuple
    item: str
    total: int
    ignored: tuple = ()  # cases que le plan ne contrôle pas : le résultat, quand une case de grille est touchée


def plan_split(view_or_contents, source, quantity, destinations, *, kind=None, version=None, stacks=None):
    """Déplacer ``quantity`` objets **par destination** de la case ``source`` vers chaque case de ``destinations``
    (au moins une, distinctes, différentes de la source). Accepte une ``MenuView`` ou ``(contenu, kind)``.

    Refus sans entrée (``InputRefused``) : curseur non vide ou illisible, case non permise (résultat, sortie, armure),
    source vide ou illisible, quantité supérieure à la pile, destination illisible, d'un autre objet, ou sans place
    (taille de pile inconnue : refus prudent sauf pour une case vide)."""
    if isinstance(view_or_contents, MenuView):
        view = view_or_contents
        kind, contents, cursor, version = view.kind, view.contents, view.cursor_empty, view.version
    else:
        contents, cursor = tuple(view_or_contents), True
    if kind not in SUPPORTED or not slot_count_ok(kind, len(contents)):
        raise refuse("interface_unsupported", "Interface non prise en charge pour une prise partielle.")
    size = len(contents)
    if cursor is not True:
        raise refuse("cursor_not_empty", "Curseur non vide ou non prouvé vide : aucun clic.")
    if type(quantity) is not int or quantity < 1:
        raise refuse("invalid_quantity", "Quantité entière positive attendue.")
    dests = tuple(destinations) if isinstance(destinations, (list, tuple)) else (destinations,)
    if (not dests or any(type(d) is not int for d in dests) or len(set(dests)) != len(dests)
            or type(source) is not int or source in dests):
        raise refuse("invalid_slots", "Source et destinations : entiers distincts, au moins une destination.")
    for index in (source, *dests):
        if slot_role(kind, size, index) not in SPLIT_ROLES:
            raise refuse("slot_not_allowed", f"Case {index} : hors du menu ou de rôle non permis (résultat, sortie, "
                                             "armure).")
    pile = contents[source]
    if pile is False:
        raise refuse("source_unreadable", "Case source non lue : aucun clic.")
    if pile is None:
        raise refuse("source_empty", "Case source vide : rien à prendre.")
    item, count = pile
    total = quantity * len(dests)
    if total > count:
        raise refuse("quantity_too_large", f"{total} objets demandés pour une pile de {count}.")
    expected = list(contents)
    expected[source] = (item, count - total) if count > total else None
    for d in dests:
        cell = contents[d]
        if cell is False:
            raise refuse("destination_unreadable", f"Case de destination {d} non lue : aucun clic.")
        if cell is None:
            expected[d] = (item, quantity)
            continue
        if cell[0] != item:
            raise refuse("destination_other_item", f"La case {d} contient un autre objet : aucun échange.")
        cap = stack_cap(item, contents, version, stacks)
        if cap is None or cell[1] + quantity > cap:
            raise refuse("destination_full" if cap is not None else "stack_size_unknown",
                         f"La case {d} ne peut pas recevoir {quantity} objets de plus.")
        expected[d] = (item, cell[1] + quantity)
    clicks, carried = [Click(source)], count
    for d in dests:
        if carried == quantity:  # la dernière : poser toute la pile portée
            clicks.append(Click(d))
        else:
            clicks.extend(Click(d, RIGHT) for _ in range(quantity))
        carried -= quantity
    if carried:
        clicks.append(Click(source))  # la case source est vide : le reste y est reposé
    if len(clicks) > MAX_PLAN_CLICKS:
        raise refuse("too_many_clicks", f"{len(clicks)} clics : au-delà de la borne {MAX_PLAN_CLICKS}.")
    model, left = apply_clicks(contents, clicks, lambda it: stack_cap(it, contents, version, stacks) or 64)
    if left is not None or model != tuple(expected):
        raise refuse("plan_inconsistent", "Le plan de clics ne produit pas l'état attendu : refusé.")
    # La case résultat d'une grille de fabrication change avec le contenu de la grille : elle n'est jamais cliquée ni
    # comparée quand la source ou une destination est une case de grille (aucune autre case n'est exemptée).
    touched = kind in CRAFT_INTERFACES and any(slot_role(kind, size, i) == "craft" for i in (source, *dests))
    ignored = (ROLES[kind]["result"][0],) if touched else ()
    return SplitPlan(kind, source, quantity, dests, tuple(clicks), contents, tuple(expected), item, total, ignored)


def _unread(a, b):
    return [i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x is False or y is False]


def compare(expected, actual, ignored=()):
    """``(différences, non lues)`` entre deux contenus : cases lues des deux côtés et différentes ; cases illisibles.
    ``ignored`` : cases exclues des deux listes (la case résultat d'une grille que la prise partielle a modifiée)."""
    unread = [i for i in _unread(expected, actual) if i not in ignored]
    diffs = [i for i, (x, y) in enumerate(zip(expected, actual, strict=True))
             if i not in ignored and x is not False and y is not False and x != y]
    return diffs, unread


def verify_split(plan, actual, cursor_empty):
    """Preuve d'une prise partielle sur une lecture distincte curseur garé : toutes les cases égales à ``plan.expected``
    et curseur vide (attendu) ; toutes égales à ``plan.before`` (absent : ne rien renvoyer, relire) ; sinon ambigu.
    Plus de ``MAX_UNREAD_SLOTS`` cases non lues : relire."""
    if len(actual) != len(plan.before):
        return EffectCheck(Effect.AMBIGUOUS, "invalid", "Lecture de taille inattendue.", Next.SUSPEND)
    diffs, unread = compare(plan.expected, actual, plan.ignored)
    if len(unread) > MAX_UNREAD_SLOTS:
        return EffectCheck(Effect.AMBIGUOUS, "unreadable_slot", f"{len(unread)} cases non lues : relire.", Next.REREAD)
    if cursor_empty is None:
        return EffectCheck(Effect.AMBIGUOUS, "cursor_unreadable", "Curseur illisible : relire.", Next.REREAD)
    if not diffs and cursor_empty is True:
        return EffectCheck(Effect.EXPECTED, "split_done", f"{plan.total} x {plan.item} déplacés comme prévu.",
                           Next.CONTINUE)
    before_diffs, _ = compare(plan.before, actual, plan.ignored)
    if not before_diffs and cursor_empty is True:
        return EffectCheck(Effect.ABSENT, "split_absent", "L'état d'avant le lot est relu : rien n'a été déplacé.",
                           Next.REREAD)
    if cursor_empty is not True:
        return EffectCheck(Effect.AMBIGUOUS, "cursor_not_empty", "Une pile reste portée : état autre.", Next.CONTINUE)
    return EffectCheck(Effect.AMBIGUOUS, "other_state",
                       f"Cases différentes de l'attendu : {diffs}. Aucun renvoi : suspendre.", Next.SUSPEND)


# ---------------------------------------------------------------------------------------------------
# Fabrication rapide (D2)
# ---------------------------------------------------------------------------------------------------

def grid_slots(kind):
    return ROLES[kind]["craft"]


def placement(recipe, kind):
    """Cases de la grille de ``kind`` portant chaque ingrédient de ``recipe`` : ``((case, Ingredient), ...)``, posée en
    haut à gauche. ``InputRefused`` si la recette n'est ni façonnée ni sans forme, ou ne tient pas dans la grille."""
    if kind not in CRAFT_INTERFACES:
        raise refuse("interface_not_crafting", "Ni établi ni grille 2 x 2 de l'inventaire.")
    width = CRAFT_INTERFACES[kind]
    grid = grid_slots(kind)
    if recipe.kind == "shaped":
        if recipe.width > width or recipe.height > width or recipe.width * recipe.height != len(recipe.cells):
            raise refuse("recipe_too_large", f"Recette {recipe.width}x{recipe.height} : grille {width}x{width}.")
        return tuple((grid[row * width + col], recipe.cells[row * recipe.width + col])
                     for row in range(recipe.height) for col in range(recipe.width)
                     if recipe.cells[row * recipe.width + col] is not None)
    if recipe.kind == "shapeless":
        if not 0 < len(recipe.cells) <= len(grid):
            raise refuse("recipe_too_large", "Recette sans forme : trop d'ingrédients pour la grille.")
        return tuple(zip(grid, recipe.cells, strict=False))
    raise refuse("recipe_kind_unsupported", f"Type de recette non fabricable à la main : {recipe.kind}.")


def stock_of(contents, kind):
    """``(Counter objet -> quantité sur les cases du joueur, nombre de cases du joueur non lues)``."""
    totals, unknown = Counter(), 0
    for index in player_slots(kind, len(contents)):
        cell = contents[index]
        if cell is False:
            unknown += 1
        elif cell is not None:
            totals[cell[0]] += cell[1]
    return totals, unknown


def resolve_assignment(recipe, kind, contents, quantity, *, book=None, prefer=()):
    """Objet retenu pour chaque ``Ingredient`` de la recette, depuis le **stock lu** : parmi les alternatives (objets
    directs, tags du livre ``book``), celles qui suffisent encore (stock restant), dans l'ordre de ``prefer`` puis le
    plus approvisionné puis l'identifiant. ``InputRefused`` : ``ingredients_insufficient`` ou
    ``ingredient_unidentified`` (cases du joueur non lues, qui pourraient les porter) ; ``recipes_unavailable`` si un
    tag est à résoudre sans livre."""
    cells = Counter(ingredient for _, ingredient in placement(recipe, kind))
    stock, unknown = stock_of(contents, kind)
    remaining, chosen, missing = Counter(stock), {}, []
    for ingredient, count in sorted(cells.items(), key=lambda pair: (pair[0].items, pair[0].tags)):
        if ingredient.tags and book is None:
            raise refuse("recipes_unavailable", "Un ingrédient est un tag : le livre de recettes est requis.")
        options = book.alternatives(ingredient) if book is not None else tuple(sorted(ingredient.items))
        need = count * quantity
        ranked = sorted((item for item in options if remaining[item] >= need),
                        key=lambda item: (prefer.index(item) if item in prefer else len(prefer), -remaining[item],
                                          item))
        if not ranked:
            missing.append(f"{need} de {' | '.join(options[:3])}")
            continue
        chosen[ingredient] = ranked[0]
        remaining[ranked[0]] -= need
    if missing:
        code = "ingredient_unidentified" if unknown else "ingredients_insufficient"
        extra = f" ({unknown} case(s) du joueur non lue(s) : objet non identifié ?)" if unknown else ""
        raise refuse(code, "Ingrédients manquants : " + "; ".join(missing) + extra + ".")
    return chosen


@dataclass(frozen=True)
class CraftPlan:
    """Lot de ``quantity`` fabrications. ``fills`` : prises partielles (``SplitPlan``) qui remplissent la grille ;
    ``clicks`` : leurs clics ; ``before`` : contenu avant ; ``after_fill`` : contenu attendu après (case résultat
    comprise) ; ``consumed`` : ``{objet: quantité}`` ; ``produced`` : ``(objet, quantité)`` ; ``take`` : clic de
    prise du résultat (Maj + clic gauche), à émettre au plus ``quantity`` fois."""

    kind: Interface
    recipe: object
    quantity: int
    assignment: dict
    fills: tuple
    clicks: tuple
    before: tuple
    after_fill: tuple
    grid: tuple
    consumed: dict
    produced: tuple
    take: Click
    result_slot: int = 0


def plan_craft(view, recipe, quantity, *, book=None, prefer=(), assignment=None, stacks=None, _fit=True):
    """Préparer ``quantity`` fabrications de ``recipe`` (``recipes.Recipe`` façonnée ou sans forme) dans l'établi ou la
    grille 2 x 2 de l'inventaire. Refus sans entrée : interface non confirmée ou autre, curseur non vide, grille ou
    résultat non vides ou illisibles, ingrédients insuffisants ou non identifiés, quantité au-dessus de la taille de
    pile d'un ingrédient, place insuffisante pour les produits (``crafting_plan.room_for``).

    ``stacks`` (``StackKnowledge`` de la session) : les tailles de pile viennent du maximum prouvé, de ``QUALIFIED``,
    sinon de la borne basse observée (hypothèse prudente). Si les produits ne tiennent pas, le refus
    ``room_insufficient`` porte ``room_cap`` : le plus grand nombre de fabrications ``< quantity`` dont les produits
    tiennent avec cette hypothèse (``0`` : même une seule fabrication ne tient pas). """
    kind, contents = view.kind, view.contents
    if kind not in CRAFT_INTERFACES:
        raise refuse("interface_not_crafting", "La fabrication exige l'établi ou la grille 2 x 2 de l'inventaire.")
    if view.cursor_empty is not True:
        raise refuse("cursor_not_empty", "Curseur non vide ou non prouvé vide : aucun clic.")
    if type(quantity) is not int or quantity < 1:
        raise refuse("invalid_quantity", "Quantité entière positive attendue.")
    cells = placement(recipe, kind)
    grid, result = grid_slots(kind), ROLES[kind]["result"][0]
    for index in grid:
        if contents[index] is False:
            raise refuse("grid_unreadable", f"Case de grille {index} non lue : aucun clic.")
        if contents[index] is not None:
            raise refuse("grid_not_empty", f"La grille n'est pas vide (case {index}) : aucun clic.")
    if contents[result] is False:
        raise refuse("result_unreadable", "Case résultat non lue : aucun clic.")
    if contents[result] is not None:
        raise refuse("result_not_empty", "La case résultat n'est pas vide : aucun clic.")
    items = dict(assignment) if assignment is not None else resolve_assignment(
        recipe, kind, contents, quantity, book=book, prefer=tuple(prefer))
    need = Counter()
    for _, ingredient in cells:
        if ingredient not in items:
            raise refuse("ingredient_unassigned", "Un ingrédient de la recette n'a pas d'objet retenu.")
        need[items[ingredient]] += quantity
    stock, unknown = stock_of(contents, kind)
    short = [f"{need[i] - stock[i]} de {i}" for i in need if stock[i] < need[i]]
    if short:
        raise refuse("ingredient_unidentified" if unknown else "ingredients_insufficient",
                     "Ingrédients insuffisants : " + "; ".join(short) + ".")
    for item in need:
        cap = stack_cap(item, contents, view.version, stacks)
        if cap is None or quantity > cap:
            error = refuse("batch_too_large", f"{quantity} fabrications : {item} ne tient pas par pile "
                                              f"(taille {cap if cap is not None else 'inconnue'}) : fractionner en "
                                              "lots.")
            error.cap = cap
            raise error
    # Cases de la grille par objet, puis prises partielles : les sources les plus fournies d'abord.
    slots_by_item = {}
    for slot, ingredient in cells:
        slots_by_item.setdefault(items[ingredient], []).append(slot)
    state, fills = contents, []
    for item in sorted(slots_by_item):
        remaining = dict.fromkeys(slots_by_item[item], quantity)
        sources = sorted((i for i in player_slots(kind, len(contents)) if contents[i] and contents[i][0] == item),
                         key=lambda i: (-contents[i][1], i))
        for source in sources:
            available = state[source][1] if state[source] else 0
            while available > 0 and any(remaining.values()):
                full = [c for c, left in remaining.items() if left == quantity]
                groups = min(len(full), available // quantity)
                if groups:
                    targets, amount = full[:groups], quantity
                else:
                    targets = [next(c for c, left in remaining.items() if left)]
                    amount = min(available, remaining[targets[0]])
                step = plan_split(state, source, amount, targets, kind=kind, version=view.version, stacks=stacks)
                fills.append(step)
                state = step.expected
                for target in targets:
                    remaining[target] -= amount
                available -= amount * len(targets)
        if any(remaining.values()):
            raise refuse("ingredients_insufficient", f"Stock insuffisant pour {item} (piles trop morcelées).")
    clicks = tuple(click for step in fills for click in step.clicks)
    if len(clicks) > MAX_PLAN_CLICKS:
        raise refuse("too_many_clicks", f"{len(clicks)} clics : au-delà de la borne {MAX_PLAN_CLICKS}.")
    produced = (recipe.result, quantity * recipe.result_count)
    free = sum(1 for i in player_slots(kind, len(state)) if state[i] is None)
    partial = {}
    for i in player_slots(kind, len(state)):
        if state[i]:
            partial.setdefault(state[i][0], []).append(state[i][1])
    room = room_for({produced[0]: produced[1]}, view.version, free, partial=partial, stacks=stacks)
    if stacks is None and not room.fits and room.slots_needed is None:
        # Taille de pile non qualifiée : borne sûre (une case par objet produit, comme une pile de 1).
        room = type(room)(produced[1] <= free, produced[1], free,
                          "" if produced[1] <= free else f"{produced[1]} cases au plus nécessaires (taille de pile "
                                                         f"inconnue), {free} libres")
    if not room.fits:
        error = refuse("room_insufficient", "Place insuffisante pour les produits : " + room.reason + ".")
        if stacks is not None and _fit:
            error.room_cap = _fitting_quantity(view, recipe, quantity, book, prefer, assignment, stacks)
        raise error
    after = list(state)
    for slot in grid:
        after[slot] = None
    for slot, ingredient in cells:
        after[slot] = (items[ingredient], quantity)
    after[result] = (recipe.result, recipe.result_count)
    return CraftPlan(kind, recipe, quantity, items, tuple(fills), clicks, contents, tuple(after),
                     tuple(slot for slot, _ in cells), dict(need), produced, Click(result, LEFT, True), result)


def _fitting_quantity(view, recipe, quantity, book, prefer, assignment, stacks):
    """Plus grand nombre de fabrications ``< quantity`` dont les produits tiennent (hypothèse prudente de ``stacks``),
    ``0`` si aucun : un lot dont les produits tiennent de toute façon, quelle que soit la taille réelle de pile."""
    for size in range(quantity - 1, 0, -1):
        try:
            plan_craft(view, recipe, size, book=book, prefer=prefer, assignment=assignment, stacks=stacks, _fit=False)
        except InputRefused:
            continue
        return size
    return 0


def verify_fill(plan, actual, cursor_empty):
    """Preuve du remplissage **avant** toute prise : cases égales à ``plan.after_fill`` (grille remplie, stock réduit,
    case résultat = objet et quantité de la recette) et curseur vide. Résultat différent ou vide :
    ``result_unexpected`` (refus avant prise, D1) ; résultat illisible : relire."""
    expected = plan.after_fill
    if len(actual) != len(expected):
        return EffectCheck(Effect.AMBIGUOUS, "invalid", "Lecture de taille inattendue.", Next.SUSPEND)
    diffs, unread = compare(expected, actual)
    if len(unread) > MAX_UNREAD_SLOTS:
        return EffectCheck(Effect.AMBIGUOUS, "unreadable_slot", f"{len(unread)} cases non lues : relire.", Next.REREAD)
    if cursor_empty is None:
        return EffectCheck(Effect.AMBIGUOUS, "cursor_unreadable", "Curseur illisible : relire.", Next.REREAD)
    result = plan.result_slot
    if result in unread:
        return EffectCheck(Effect.AMBIGUOUS, "result_unreadable", "Case résultat non lue : relire.", Next.REREAD)
    if cursor_empty is not True:
        return EffectCheck(Effect.AMBIGUOUS, "cursor_not_empty", "Une pile reste portée : état autre.", Next.CONTINUE)
    if not diffs:
        return EffectCheck(Effect.EXPECTED, "fill_done", "Grille remplie et résultat lu comme prévu.", Next.CONTINUE)
    if diffs == [result]:
        return EffectCheck(Effect.AMBIGUOUS, "result_unexpected",
                           f"Case résultat lue {actual[result]}, attendue {expected[result]} : refus avant prise.",
                           Next.CONTINUE)
    before_diffs, _ = compare(plan.before, actual)
    if not before_diffs:
        return EffectCheck(Effect.ABSENT, "fill_absent", "L'état d'avant le remplissage est relu.", Next.REREAD)
    return EffectCheck(Effect.AMBIGUOUS, "fill_mismatch", f"Cases différentes de l'attendu : {diffs}.", Next.CONTINUE)


def crafted_count(plan, actual):
    """Nombre de fabrications ``k`` (0 à ``quantity``) qui explique **exactement** ``actual`` (grille et résultat vides,
    totaux par objet des cases du joueur = avant - k x ingrédients + k x résultat), sinon ``None``."""
    before_total, _ = stock_of(plan.before, plan.kind)
    after_total, _ = stock_of(actual, plan.kind)
    per_set = {item: count // plan.quantity for item, count in plan.consumed.items()}
    product, per_result = plan.produced[0], plan.recipe.result_count
    for k in range(plan.quantity + 1):
        expected = Counter(before_total)
        for item, count in per_set.items():
            expected[item] -= k * count
        expected[product] += k * per_result
        if +expected == +after_total:
            return k
    return None


def verify_done(plan, actual, cursor_empty):
    """Preuve de la fabrication sur une lecture distincte curseur garé : grille et résultat vides, curseur vide, cases
    étrangères inchangées, consommation exacte (N x ingrédients) et produits exacts (N x quantité du résultat) sur
    les cases du joueur. Grille non vide : ``grid_not_empty`` (continuer à prendre, borné par l'appelant). Fabrication
    cohérente mais plus courte que prévu : ``craft_partial``."""
    if len(actual) != len(plan.before):
        return EffectCheck(Effect.AMBIGUOUS, "invalid", "Lecture de taille inattendue.", Next.SUSPEND)
    _, unread = compare(plan.before, actual)
    if len(unread) > MAX_UNREAD_SLOTS:
        return EffectCheck(Effect.AMBIGUOUS, "unreadable_slot", f"{len(unread)} cases non lues : relire.", Next.REREAD)
    if cursor_empty is None or any(i in unread for i in (plan.result_slot, *plan.grid)):
        return EffectCheck(Effect.AMBIGUOUS, "unreadable_slot", "Grille, résultat ou curseur illisible : relire.",
                           Next.REREAD)
    if cursor_empty is not True:
        return EffectCheck(Effect.AMBIGUOUS, "cursor_not_empty", "Une pile reste portée : état autre.", Next.CONTINUE)
    if any(actual[i] is not None for i in plan.grid):
        return EffectCheck(Effect.AMBIGUOUS, "grid_not_empty", "La grille n'est pas vide : fabrication inachevée.",
                           Next.CONTINUE)
    if actual[plan.result_slot] is not None:
        return EffectCheck(Effect.AMBIGUOUS, "result_not_empty", "La case résultat n'est pas vide.", Next.SUSPEND)
    player = set(player_slots(plan.kind, len(actual)))
    foreign = [i for i in range(len(actual)) if i not in player and i not in plan.grid and i != plan.result_slot
               and plan.before[i] is not False and actual[i] is not False and plan.before[i] != actual[i]]
    if foreign:
        return EffectCheck(Effect.AMBIGUOUS, "other_state", f"Cases étrangères modifiées : {foreign}.", Next.SUSPEND)
    before_unknown = {i for i in player if plan.before[i] is False}
    if before_unknown != {i for i in player if actual[i] is False}:
        return EffectCheck(Effect.AMBIGUOUS, "unreadable_slot", "Des cases du joueur ont changé de lisibilité.",
                           Next.REREAD)
    k = crafted_count(plan, actual)
    if k == plan.quantity:
        return EffectCheck(Effect.EXPECTED, "craft_done",
                           f"{k} x {plan.produced[0]} fabriqués : consommation et produits exacts.", Next.CONTINUE)
    if k == 0:
        return EffectCheck(Effect.ABSENT, "craft_absent", "Rien n'a été fabriqué : l'état d'avant est relu.",
                           Next.REREAD)
    if k is not None:
        return EffectCheck(Effect.AMBIGUOUS, "craft_partial", f"{k} fabrication(s) sur {plan.quantity}.", Next.CONTINUE)
    return EffectCheck(Effect.AMBIGUOUS, "other_state", "Consommation ou produits différents de l'attendu.",
                       Next.SUSPEND)


# ---------------------------------------------------------------------------------------------------
# Plans d'entrées d'une visite
# ---------------------------------------------------------------------------------------------------

def visits(clicks, per_plan=CLICKS_PER_PLAN):
    """Groupe les clics consécutifs de même case, bouton et Maj, par visites d'au plus ``per_plan`` clics :
    ``((slot, button, shift, count), ...)``."""
    result = []
    for click in clicks:
        if result and result[-1][:3] == (click.slot, click.button, click.shift) and result[-1][3] < per_plan:
            result[-1] = (*result[-1][:3], result[-1][3] + 1)
        else:
            result.append((click.slot, click.button, click.shift, 1))
    return tuple(result)


def plan_visit(point, size, button, count, *, shift_code=None, limits=DEFAULT_LIMITS, label="batch_click",
               park=None):
    """Une visite : déplacement du pointeur au centre de la case (``point``, pixels client) avec stabilisation
    ``BATCH_MOVE_SETTLE`` (``seconds`` de l'étape ``MOVE_TO``), puis ``count`` clics (appui ``BATCH_HOLD``,
    ``BATCH_CLICK_GAP`` entre deux). Avec ``shift_code``, Maj entoure les clics. ``park`` (pixels
    client, facultatif) : dernier déplacement du plan (stabilisation par défaut du contrôleur, 50 ms), **après** le
    relâchement de tous les boutons et de Maj, qui gare le pointeur sur le fond du menu pour la lecture complète qui
    suit (aucun plan ni
    capture de stationnement en plus). Portée ``MENU`` : l'exécuteur exige 2 trames concordantes (la lecture complète
    et la trame qui précède la visite, vérifiée par ``confirm``) ; sans capture (``capture=False``), seule sa garde
    joue."""
    if (not isinstance(point, (tuple, list)) or len(point) != 2 or not all(type(v) is int for v in point)
            or not isinstance(size, (tuple, list)) or len(size) != 2 or button not in (LEFT, RIGHT)
            or type(count) is not int or not 1 <= count <= CLICKS_PER_PLAN):
        raise refuse("invalid_visit", "Visite : point, taille, bouton ou nombre de clics invalides.")
    if not (0 <= point[0] < size[0] and 0 <= point[1] < size[1]):
        raise refuse("point_outside", "Le point visé est hors de la zone cliente.")
    if park is not None and (not isinstance(park, (tuple, list)) or len(park) != 2
                             or not all(type(v) is int for v in park)
                             or not (0 <= park[0] < size[0] and 0 <= park[1] < size[1])):
        raise refuse("invalid_visit", "Point de stationnement invalide ou hors de la zone cliente.")
    code = LEFT_BUTTON if button == LEFT else RIGHT_BUTTON
    # La stabilisation du pointeur est portée par le déplacement lui-même (attente précise dans le contrôleur, une seule
    # garde avant la suivante) : 10 ms ici, 50 ms (défaut du contrôleur) pour toute autre action.
    steps = [InputStep(StepKind.MOVE_TO, point=(point[0], point[1]), seconds=BATCH_MOVE_SETTLE)]
    seconds = BATCH_MOVE_SETTLE
    if shift_code is not None:
        steps += [key_down(shift_code), wait(limits.modifier_settle)]
        seconds += limits.modifier_settle
    for i in range(count):
        steps += [button_down(code), wait(BATCH_HOLD), button_up(code)]
        seconds += BATCH_HOLD
        if i < count - 1:
            steps.append(wait(BATCH_CLICK_GAP))
            seconds += BATCH_CLICK_GAP
    if shift_code is not None:
        steps += [wait(limits.modifier_settle), key_up(shift_code)]
        seconds += limits.modifier_settle
    if park is not None:
        steps.append(InputStep(StepKind.MOVE_TO, point=(park[0], park[1])))
    plan = InputPlan(tuple(steps), min(limits.max_plan_seconds, math.ceil((2 * seconds + 0.2) * 100) / 100), label,
                     PlanScope.MENU, modifiers=frozenset({shift_code}) if shift_code is not None else frozenset())
    return validate_plan(plan, limits)


__all__ = [
    "BATCH_CLICK_GAP", "BATCH_HOLD", "BATCH_MAX_BLIND", "BATCH_MOVE_SETTLE", "CLICKS_PER_PLAN", "LEFT",
    "MAX_PLAN_CLICKS",
    "MAX_UNREAD_SLOTS", "RIGHT", "BatchResult", "Click", "CraftPlan", "MenuView", "SplitPlan", "apply_clicks",
    "compare", "contents_of", "crafted_count", "menu_view", "placement", "plan_craft", "plan_split", "plan_visit",
    "player_slots", "resolve_assignment", "slot_role", "stack_cap", "stock_of", "verify_done", "verify_fill",
    "verify_split", "visits",
]
