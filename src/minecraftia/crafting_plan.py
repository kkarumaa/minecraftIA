"""Outils de calcul de l'agent local pour la fabrication et la cuisson (lot E8.1, docs/fabrication-cuisson.md D3).

Fonctions pures, sans entrée ni lecture de fichier, appelées par l'agent local (lots E8.2 et suivants). Elles ne sont
**pas** exposées à la manageuse ni au protocole MCP. Elles planifient : rien ici ne prouve un résultat, la case
résultat lue à l'écran reste la preuve (D1).

- ``bill_of_materials`` : nomenclature d'un objet cible, descendue seulement pour ce qui manque ;
- ``fuel_options`` / ``fuel_needed`` : combustible d'une série de cuissons ;
- ``cook_duration`` / ``split_over_furnaces`` : durée de cuisson, par four et répartie ;
- ``room_for`` / ``slots_needed`` : cases libres nécessaires pour recevoir des produits.

Hypothèses connues : les recettes ne laissent aucun reste (le seau d'un gâteau, la bouteille d'un miel… ne sont pas
rendus) ; une fabrication produit ``result_count`` objets quelle que soit la disposition ; la table de combustibles
est écrite à la main (vanilla 1.20.x) et à qualifier en jeu, comme ``stack_sizes``.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from .recipes import DEFAULT_COOKING_TIME
from .stack_sizes import stack_limit
from .state import Uncertain

MAX_PLAN_NODES = 20_000  # nœuds d'exploration au plus ; au-delà ``PlanTooLarge``
MAX_PLAN_DEPTH = 24


class PlanTooLarge(Uncertain):
    """La nomenclature dépasse les bornes d'exploration : à découper en sous-missions plus petites."""


class _Unplannable(Exception):
    """Exploration interne : une case de la recette n'a aucune variante (tag vide ou inconnu)."""


class _Cycle(Exception):
    """Exploration interne : ``item`` est déjà en cours de fabrication plus haut dans l'arbre."""

    def __init__(self, item):
        super().__init__(item)
        self.item = item


# --------------------------------------------------------------------------------------------------
# Nomenclature
# --------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class CraftStep:
    """``times`` fabrications de la recette ``recipe_id`` (``produced`` = ``times`` x quantité par fabrication).
    ``inputs`` : objets consommés au total, ``((objet, quantité), ...)``, variantes de tag déjà choisies."""

    recipe_id: str
    item: str
    times: int
    produced: int
    inputs: tuple


@dataclass(frozen=True)
class BillOfMaterials:
    """``steps`` : fabrications dans l'ordre d'exécution (les composants avant ce qui les consomme) ; ``raw`` :
    objets à réunir (aucune recette de fabrication, ou cycle), après usage du stock ; ``from_stock`` : consommé du
    stock fourni ; ``surplus`` : produits en trop par les fabrications (arrondi à la fabrication entière) ;
    ``cycles`` : objets dont toutes les recettes forment un cycle (ils sont traités comme bruts) ; ``smeltable`` :
    pour chaque objet brut, les recettes de cuisson qui le produisent (à la place d'un ramassage)."""

    target: str
    quantity: int
    steps: tuple = ()
    raw: tuple = ()
    from_stock: tuple = ()
    surplus: tuple = ()
    cycles: tuple = ()
    smeltable: tuple = ()

    @property
    def complete(self):
        """Vrai si rien n'est à réunir : le stock suffit, directement ou par fabrication."""
        return not self.raw

    def raw_counts(self):
        return dict(self.raw)

    def public(self):
        return {"target": self.target, "quantity": self.quantity, "complete": self.complete,
                "steps": [{"recipe": s.recipe_id, "item": s.item, "times": s.times, "produced": s.produced,
                           "inputs": dict(s.inputs)} for s in self.steps],
                "raw": dict(self.raw), "from_stock": dict(self.from_stock), "surplus": dict(self.surplus),
                "cycles": list(self.cycles), "smeltable": {item: list(ids) for item, ids in self.smeltable}}


class _State:
    __slots__ = ("stock", "surplus", "raw", "used", "steps", "cycles")

    def __init__(self, stock):
        self.stock, self.surplus, self.raw, self.used = Counter(stock), Counter(), Counter(), Counter()
        self.steps, self.cycles = [], set()

    def copy(self):
        other = _State(self.stock)
        other.surplus, other.raw, other.used = Counter(self.surplus), Counter(self.raw), Counter(self.used)
        other.steps, other.cycles = list(self.steps), set(self.cycles)
        return other

    def available(self, item):
        return self.stock[item] + self.surplus[item]

    def take(self, item, count):
        """Retire jusqu'à ``count`` objets du stock puis du surplus de fabrication ; rend le nombre pris."""
        from_stock = min(self.stock[item], count)
        self.stock[item] -= from_stock
        self.used[item] += from_stock
        from_surplus = min(self.surplus[item], count - from_stock)
        self.surplus[item] -= from_surplus
        return from_stock + from_surplus

    def cost(self):
        return sum(self.raw.values()), len(self.steps)


class _Planner:
    def __init__(self, book, stock, prefer):
        self.book, self.prefer, self.nodes = book, {item: i for i, item in enumerate(prefer)}, 0
        self.state = _State(stock)

    def tick(self):
        self.nodes += 1
        if self.nodes > MAX_PLAN_NODES:
            raise PlanTooLarge("Nomenclature trop grande : découper la demande.")

    def need(self, state, item, count, path):
        """Réunit ``count`` de ``item`` dans ``state`` : stock, puis fabrication, puis objet brut. Rend les
        objets réellement obtenus par ce chemin comme une liste ``[(objet, quantité)]`` (un seul objet ici)."""
        self.tick()
        count -= state.take(item, count)
        if count <= 0:
            return
        if item in path:
            raise _Cycle(item)
        recipes = self.book.recipes_for(item) if len(path) < MAX_PLAN_DEPTH else ()
        best, cyclic, foreign = None, False, None
        for recipe in recipes:
            trial = state.copy()
            try:
                self.craft(trial, recipe, count, (*path, item))
            except _Unplannable:
                continue
            except _Cycle as cycle:
                if cycle.item != item:
                    foreign = cycle  # le cycle revient sur un ancêtre : cette descente entière est écartée plus haut
                    continue
                cyclic = True
                continue
            key = (*trial.cost(), recipe.id)
            if best is None or key < best[0]:
                best = (key, trial)
        if best is None:
            if foreign is not None and not cyclic and foreign.item in path:
                raise foreign
            state.raw[item] += count
            if cyclic:
                state.cycles.add(item)
            return
        chosen = best[1]
        state.surplus, state.raw, state.used = chosen.surplus, chosen.raw, chosen.used
        state.steps, state.cycles, state.stock = chosen.steps, chosen.cycles | state.cycles, chosen.stock

    def craft(self, state, recipe, count, path):
        times = -(-count // recipe.result_count)
        inputs = Counter()
        for ingredient, per_craft in recipe.requirements():
            alternatives = self.book.alternatives(ingredient)
            remaining = per_craft * times
            for item in sorted(alternatives, key=lambda i: (-state.available(i), i)):
                if remaining <= 0 or state.available(item) <= 0:
                    break
                taken = state.take(item, remaining)
                inputs[item] += taken
                remaining -= taken
            if remaining > 0:
                choice = self.cheapest(state, alternatives, remaining, path)
                inputs[choice] += remaining
        produced = times * recipe.result_count
        state.surplus[recipe.result] += produced - count
        state.steps.append(CraftStep(recipe.id, recipe.result, times, produced, tuple(sorted(inputs.items()))))

    def cheapest(self, state, alternatives, count, path):
        """Choisit la variante la moins chère à réunir (objets bruts puis fabrications), à égalité celle que
        ``prefer`` place d'abord, puis l'identifiant le plus petit ; applique le choix à ``state``."""
        best, last_cycle = None, None
        for item in alternatives:
            trial = state.copy()
            try:
                self.need(trial, item, count, path)
            except _Cycle as cycle:
                last_cycle = cycle
                continue
            key = (*trial.cost(), self.prefer.get(item, len(self.prefer)), item)
            if best is None or key < best[0]:
                best = (key, item, trial)
        if best is None:
            if last_cycle is None:
                raise _Unplannable  # tag vide ou inconnu : la recette ne peut pas être planifiée
            raise last_cycle
        _, item, chosen = best
        state.stock, state.surplus, state.raw, state.used = chosen.stock, chosen.surplus, chosen.raw, chosen.used
        state.steps, state.cycles = chosen.steps, chosen.cycles
        return item


def bill_of_materials(book, target, quantity, stock=None, *, prefer=()):
    """Nomenclature de ``quantity`` x ``target`` d'après les recettes de fabrication de ``book`` (``RecipeBook``).

    ``stock`` : ``{objet: quantité}`` déjà disponible (inventaire du joueur et contenus connus des coffres, réunis
    par l'appelant). On ne descend dans l'arbre que pour ce qui manque. Règles déterministes :

    1. le stock (puis le surplus des fabrications déjà prévues) est consommé d'abord, variante de tag la mieux
       approvisionnée d'abord, à égalité l'identifiant le plus petit ;
    2. pour ce qui manque, la recette retenue est celle qui laisse le moins d'objets bruts à réunir, puis le moins de
       fabrications, puis l'identifiant le plus petit ;
    3. pour une case à tag, la variante retenue est la moins chère de la même façon, puis celle que ``prefer``
       (liste d'objets) place d'abord, puis l'identifiant le plus petit ;
    4. une recette dont la descente revient sur un objet déjà en cours de fabrication (cycle, par exemple lingots et
       blocs) est écartée ; si toutes les recettes d'un objet sont écartées, il est brut et figure dans ``cycles``.

    Lève ``Uncertain`` pour des paramètres invalides et ``PlanTooLarge`` au-delà de ``MAX_PLAN_NODES``."""
    if not isinstance(target, str) or type(quantity) is not int or quantity < 1 or quantity > 1_000_000:
        raise Uncertain("Nomenclature : objet cible et quantité entière positive attendus.")
    stock = {} if stock is None else stock
    if (not hasattr(stock, "items") or any(not isinstance(i, str) or type(n) is not int or n < 0
                                           for i, n in stock.items())):
        raise Uncertain("Nomenclature : le stock doit associer un objet à une quantité entière positive ou nulle.")
    if any(not isinstance(item, str) for item in prefer):
        raise Uncertain("Nomenclature : prefer doit lister des identifiants d'objets.")
    planner = _Planner(book, {item: n for item, n in stock.items() if n > 0}, tuple(prefer))
    state = planner.state
    try:
        planner.need(state, target, quantity, ())
    except _Cycle:  # inatteignable : la racine n'a pas d'ancêtre
        raise Uncertain("Nomenclature : cycle inattendu à la racine.") from None
    smeltable = tuple((item, tuple(r.id for r in book.smelting_for(item))) for item in sorted(state.raw)
                      if book.smelting_for(item))
    return BillOfMaterials(
        target, quantity, tuple(state.steps), tuple(sorted(state.raw.items())),
        tuple(sorted((i, n) for i, n in state.used.items() if n > 0)),
        tuple(sorted((i, n) for i, n in state.surplus.items() if n > 0)),
        tuple(sorted(state.cycles)), smeltable)


# --------------------------------------------------------------------------------------------------
# Combustible
# --------------------------------------------------------------------------------------------------

FUEL_TABLE_VERSION = "1.20.6"  # version de référence de la relecture ; valeurs stables en 1.20.1

_WOODS = ("oak", "spruce", "birch", "jungle", "acacia", "dark_oak", "mangrove", "cherry")


def _build_fuels():
    fuels = {"minecraft:coal": 1600, "minecraft:charcoal": 1600, "minecraft:coal_block": 16000,
             "minecraft:lava_bucket": 20000}
    for wood in _WOODS:
        for name in (f"{wood}_planks", f"{wood}_log", f"{wood}_wood", f"stripped_{wood}_log",
                     f"stripped_{wood}_wood"):
            fuels[f"minecraft:{name}"] = 300
    fuels["minecraft:bamboo_planks"] = 300
    fuels["minecraft:bamboo_block"] = 300
    fuels["minecraft:stripped_bamboo_block"] = 300
    return fuels


# Ticks de combustion par objet (un four cuit un objet en 200 ticks : un charbon, 1 600 ticks, en cuit 8 ; une
# planche ou une bûche, 300 ticks, 1,5). Table écrite à la main d'après le comportement vanilla, versionnée ici ;
# **source à qualifier en jeu** (un objet absent n'est pas un combustible pour ce moteur). Les bois du Nether ne
# brûlent pas ; les autres combustibles (bâton, blaze rod, outils en bois…) ne sont pas couverts.
FUEL_TICKS: dict[str, int] = _build_fuels()


def fuel_burn_ticks(item):
    """Ticks de combustion de ``item``, ou ``None`` s'il n'est pas dans la table."""
    return FUEL_TICKS.get(item) if isinstance(item, str) else None


def fuel_needed(objects, fuel, cooking_time=DEFAULT_COOKING_TIME):
    """Combustibles ``fuel`` nécessaires pour cuire ``objects`` objets en ``cooking_time`` ticks chacun (entier,
    arrondi au-dessus) ; ``None`` si ``fuel`` n'est pas dans la table."""
    _check_count(objects, cooking_time)
    burn = fuel_burn_ticks(fuel)
    return None if burn is None else -(-objects * cooking_time // burn)


@dataclass(frozen=True)
class FuelOption:
    item: str
    count: int
    wasted_ticks: int  # combustion perdue en fin de série (combustible non consommé en entier)
    in_stock: int
    covered: bool  # le stock couvre ``count``


def fuel_options(objects, stock=None, cooking_time=DEFAULT_COOKING_TIME, candidates=None):
    """Combustibles possibles pour cuire ``objects`` objets, un seul combustible à la fois, triés : d'abord ceux que
    le stock couvre, puis la perte de combustion la plus petite, puis la plus grande densité, puis l'identifiant.
    ``candidates`` limite les combustibles considérés (par défaut toute la table) ; ``stock`` : ``{objet: nombre}``."""
    _check_count(objects, cooking_time)
    stock = stock or {}
    options = []
    for item in sorted(FUEL_TICKS if candidates is None else {c for c in candidates if c in FUEL_TICKS}):
        count = fuel_needed(objects, item, cooking_time)
        held = stock.get(item, 0)
        options.append(FuelOption(item, count, count * FUEL_TICKS[item] - objects * cooking_time, held,
                                  held >= count))
    options.sort(key=lambda o: (not o.covered, o.wasted_ticks, -FUEL_TICKS[o.item], o.item))
    return tuple(options)


# --------------------------------------------------------------------------------------------------
# Durée de cuisson
# --------------------------------------------------------------------------------------------------

TICKS_PER_SECOND = 20


def _check_count(objects, cooking_time):
    if type(objects) is not int or objects < 0 or objects > 1_000_000:
        raise Uncertain("Nombre d'objets invalide.")
    if type(cooking_time) is not int or cooking_time < 1:
        raise Uncertain("Temps de cuisson invalide.")


def split_over_furnaces(objects, furnaces):
    """Répartit ``objects`` objets sur ``furnaces`` fours le plus également possible (les premiers fours reçoivent
    l'objet en trop) ; ``furnaces`` fours, ``objects`` objets, somme égale à ``objects``."""
    _check_count(objects, 1)
    if type(furnaces) is not int or not 1 <= furnaces <= 1024:
        raise Uncertain("Nombre de fours invalide.")
    base, extra = divmod(objects, furnaces)
    return tuple(base + (1 if index < extra else 0) for index in range(furnaces))


@dataclass(frozen=True)
class CookDuration:
    ticks: int  # durée jusqu'à la dernière sortie (le four le plus chargé)
    per_furnace: tuple  # ((objets, ticks), ...) par four

    @property
    def seconds(self):
        return self.ticks / TICKS_PER_SECOND


def cook_duration(objects, furnaces=1, cooking_time=DEFAULT_COOKING_TIME):
    """Durée de cuisson de ``objects`` objets sur ``furnaces`` fours (répartition de ``split_over_furnaces``) :
    chaque four cuit ses objets l'un après l'autre, ``cooking_time`` ticks chacun, tous en parallèle. Théorique : la
    qualification en jeu (E8.3) mesure l'écart réel."""
    _check_count(objects, cooking_time)
    shares = split_over_furnaces(objects, furnaces)
    per_furnace = tuple((share, share * cooking_time) for share in shares)
    return CookDuration(max(ticks for _, ticks in per_furnace), per_furnace)


# --------------------------------------------------------------------------------------------------
# Place libre
# --------------------------------------------------------------------------------------------------

class StackSizeUnknown(Uncertain):
    """Taille de pile non qualifiée pour un objet : refus prudent, jamais une valeur par défaut. ``items`` : les
    objets concernés."""

    def __init__(self, items):
        super().__init__("Taille de pile inconnue ou non qualifiée : " + ", ".join(sorted(items)))
        self.items = tuple(sorted(items))


def slots_needed(counts, version, *, partial=None, stacks=None):
    """Cases à occuper pour recevoir ``counts`` (``{objet: quantité}``) ; ``partial`` : ``{objet: [quantités des
    piles déjà présentes dans la destination]}`` dont la place restante est d'abord remplie (même objet).

    Sans ``stacks``, lève ``StackSizeUnknown`` si une taille n'est pas connue pour ``version`` (``stack_sizes.
    stack_limit`` : qualifiée en jeu). Avec ``stacks`` (``StackKnowledge`` de la session), la taille vient du maximum
    prouvé, de ``QUALIFIED``, sinon de la borne basse observée (``1`` sans observation) : une hypothèse prudente, qui
    ne peut que surestimer les cases nécessaires, jamais une exception."""
    if not hasattr(counts, "items") or any(not isinstance(i, str) or type(n) is not int or n < 0
                                           for i, n in counts.items()):
        raise Uncertain("Place libre : quantités entières positives ou nulles attendues.")
    partial = partial or {}
    if stacks is None:
        limits = {item: stack_limit(item, version) for item, n in counts.items() if n > 0}
        unknown = [item for item, limit in limits.items() if limit is None]
        if unknown:
            raise StackSizeUnknown(unknown)
    else:
        limits = {item: stacks.assumed(item, version) for item, n in counts.items() if n > 0}
    total = 0
    for item, count in counts.items():
        if count <= 0:
            continue
        limit = limits[item]
        room = sum(max(0, limit - held) for held in partial.get(item, ()) if type(held) is int and held >= 0)
        total += -(-max(0, count - room) // limit)
    return total


@dataclass(frozen=True)
class RoomCheck:
    """``fits`` : tient ; ``slots_needed`` : cases nécessaires (``None`` : taille inconnue, refus prudent) ;
    ``assumed`` : objets dont la taille de pile est une hypothèse prudente (borne basse), pas une valeur prouvée."""

    fits: bool
    slots_needed: int | None
    free_slots: int
    reason: str = ""
    assumed: tuple = ()


def room_for(counts, version, free_slots, *, partial=None, stacks=None):
    """``RoomCheck`` : les ``counts`` tiennent-ils dans ``free_slots`` cases vides (et les piles partielles de
    ``partial``) ? Sans ``stacks`` : refus prudent (``fits`` faux, ``slots_needed`` ``None``) si une taille de pile est
    inconnue. Avec ``stacks`` : hypothèse prudente pour les tailles inconnues (``RoomCheck.assumed`` les nomme)."""
    if type(free_slots) is not int or free_slots < 0:
        raise Uncertain("Place libre : nombre de cases vides invalide.")
    try:
        needed = slots_needed(counts, version, partial=partial, stacks=stacks)
    except StackSizeUnknown as unknown:
        return RoomCheck(False, None, free_slots, str(unknown))
    assumed = () if stacks is None else tuple(sorted(
        item for item, n in counts.items() if n > 0 and stacks.limit(item, version) is None))
    return RoomCheck(needed <= free_slots, needed, free_slots,
                     "" if needed <= free_slots else f"{needed} cases nécessaires, {free_slots} libres", assumed)
