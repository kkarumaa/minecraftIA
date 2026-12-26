"""Exécuteur de buts de l'agent local (E8.5 lot 1, docs/fabrication-cuisson.md) : machine à états déterministe, en
simulation seulement.

Un **but** est un objectif borné confié à une sous-mission :

- ``{"kind": "craft", "item", "quantity", "source"?, "table"?}`` : posséder ``quantity`` de ``item`` dans l'inventaire
  (le stock déjà présent compte), en fabriquant ce qui manque dans un établi déclaré, avec la nomenclature descendue
  seulement pour ce qui manque ; ``source`` : coffre déclaré où prendre les matériaux ;
- ``{"kind": "smelt", "item", "quantity"?, "source", "destination", "furnace"?}`` : cuire ``item`` (objet à cuire, ou
  produit) pris dans le coffre ``source``, dans un four déclaré, puis déposer le produit dans le coffre
  ``destination`` ou le laisser dans l'inventaire (``"player"``) ;
- ``{"kind": "collect_drops", ...}`` (``collect_run``) et ``{"kind": "place_blocks", "placements", "resume"?}``
  (``place_plan``, plan de poses ordonnées) : exécuteurs dérivés de ``GoalRun``.

L'exécuteur calcule lui-même (nomenclature, combustible, durée, place, ``finishes_before_night``) et décide tout ce qui
est déterministe. Il produit des **pas bornés, une capacité à la fois**, que le moteur valide (``Engine.propose(...,
internal=True)``) : jamais d'entrée émise ici. **Il expose les moments de choix** (essence de bois ou variante d'un
ingrédient, combustible, dormir ou continuer). Sans décideur de choix (``GoalRun(chooser=...)``), ou pour une sorte que
le profil du modèle local n'a pas qualifiée, un but qui en exige un est refusé ``choice_unqualified`` (avec
``choice_basis``) : aucune option n'est choisie en silence. Avec un décideur et une sorte qualifiée (E8.5, buts à choix,
décision du joueur du 2026-12-16 : le modèle local tranche), le choix est un **pas borné sans entrée** (phase
``choose``) : une question au modèle, l'option rendue revalidée par le code, puis le but est replanifié avec elle.

Garanties :

- tout refus du moteur, tout effet incertain, toute observation illisible **arrête** le but, avec un compte rendu
  ``GoalReport`` (``succeeded``, ``blocked`` ou ``uncertain``) ; **jamais de renvoi** d'un pas, jamais de relance ;
- budgets en paramètres : ``max_actions`` (pas qui peuvent émettre une entrée) et ``max_seconds`` (délai mural) ;
- l'attente d'une cuisson est un pas « attendre puis relire » **sans entrée** (``GoalEnv.wait`` puis ``query``) ; un
  four modifié de l'extérieur arrête le but (``furnace_modified``), jamais de récupération à l'aveugle ;
- le module n'importe aucune plateforme : l'environnement (``GoalEnv``) est injecté.

Limites (lot 1) : une pile entière à la fois entre un coffre et l'inventaire (``transfer_exact`` de l'écran), donc une
pile entière du matériau peut être déplacée au lieu de la seule quantité utile ; un seul four et une seule passe
(64 objets au plus).

Lot 2 (asynchronisme) : ``GoalRun.step()`` fait un pas et rend le compte rendu à la fin (la boucle à un seul fil du
serveur alterne requêtes et pas) ; ``abort()`` arrête à la frontière de pas sans rien envoyer ; un but ``smelt`` peut
**reprendre** une cuisson mémorisée (``resume``) d'une sous-mission interrompue ou annulée, en relisant le four ;
``announce_goal`` calcule le délai annoncé à la manageuse.
"""

from __future__ import annotations

import inspect
import math
from collections import Counter, namedtuple
from dataclasses import dataclass, field

from .approach import approach_column
from .collect_drops import CollectDropsGoal, parse_collect_goal
from .crafting_plan import (
    FUEL_TICKS,
    PlanTooLarge,
    StackSizeUnknown,
    bill_of_materials,
    cook_duration,
    fuel_needed,
    fuel_options,
    room_for,
    slots_needed,
)
from .day_clock import finishes_before_night, sleep_advice
from .engine import ITEM, WALK_ZONE_MARGIN, Stopped
from .explore import (
    COVERAGE_DONE,
    DEFAULT_YAW_STEP,
    MAX_FIND_MOVES,
    MAX_LEG_MOVES,
    MAX_MOVE_REFUSALS,
    MAX_REPORTED_CANDIDATES,
    MOVE_SECONDS,
    FindGoal,
    Matcher,
    candidates,
    changed_keys,
    column_of,
    coverage,
    frontier_targets,
    parse_find_goal,
    scan_plan,
    scan_seconds,
)
from .harvest import HarvestGoal, parse_harvest_goal
from .interactions import near
from .recipes import DEFAULT_COOKING_TIME
from .route import visible
from .smelting import NOT_AUTOMATIC, SMELT_MAX
from .state import Uncertain
from .survival import DEFAULT_SURVIVAL, survival_stop, vitals_memory
from .travel_run import MOVES, Crossing, OnFire, fire_first

MIN_APPROACH_PROGRESS = 0.3  # blocs : un tronçon confirmé qui avance moins est sans avance (obstacle)
MAX_STALLED_SEGMENTS = 2  # tronçons sans avance consécutifs avant l'arrêt ``path_blocked`` (avec carte)
# Repli borné d'une approche (lot A du déplacement) : au plus ``MAX_APPROACH_SETBACKS`` pas sans avance ou écartés de
# l'arrivée prévue (chacun suivi d'une replanification depuis la position lue), et au plus ``MAX_APPROACH_MOVES`` pas
# en tout, par approche d'une même station ; au-delà, ``path_blocked`` avec la dernière position lue.
MAX_APPROACH_SETBACKS = 4
MAX_APPROACH_MOVES = 40
APPROACH_STEPS = ("target", "walk_segment", "step_segment")  # pas d'une même approche (visée refusée comprise)
APPROACH_DEVIATION = 0.5  # blocs horizontaux entre la position lue et l'arrivée prévue : au-delà, pas écarté

DEFAULT_MAX_ACTIONS = 80
DEFAULT_MAX_SECONDS = 1800.0
DEFAULT_POLL = 10.0  # s entre deux lectures de la cuisson (aucune entrée)
ASYNC_POLL = 1.0  # s entre deux lectures de la cuisson en sous-mission asynchrone (heure : ``CONTINUOUS_GAP`` = 2 s)
ACTION_SECONDS = 6.0  # borne prudente d'un pas qui émet des entrées, lectures comprises (lots mesurés : 1 à 2,4 s)
ANNOUNCE_OVERHEAD = 30.0  # s de marge ajoutées au délai annoncé
MAX_QUANTITY = 2304
STATUS_RETRIES = 3  # lectures illisibles consécutives de l'état du four avant d'arrêter
EVIDENCE_STEPS = 60  # pas conservés au plus dans le compte rendu
PREFERRED_FUEL = "minecraft:coal"
# Choix tranchés par le modèle local : délai d'un appel (le serveur à un seul fil ne sert aucune requête pendant ce
# délai ; le premier appel charge les poids, 3 à 6 s mesurés, les suivants moins), choix au plus par but, éléments du
# stock transmis au modèle.
CHOICE_TIMEOUT_CAP = 20.0
MAX_CHOICES = 8
# Préférence de nuit d'une mission (réponse du joueur gardée au niveau de la mission).
NIGHT_PREFERENCES = ("ask", "sleep", "continue")
CHOICE_CONTEXT_ITEMS = 40
CHOICE_ALLOWANCE = 30.0  # s ajoutées au délai annoncé quand un décideur est branché
MAX_CHOICE_OBJECTIVE = 2000
LEFTOVER_MENUS = ("chest", "crafting", "furnace", "inventory")  # menus qu'un démarrage ferme lui-même
READ_AGAIN = 2  # nouvelles lectures après une trame illisible
READ_WAIT = 0.2  # s entre deux
HANDS_AGAIN = 8  # id., main seule illisible : les gerbes d'eau passent derrière la case vide pendant plus d'une seconde
# Fins de but sans fermeture au blocage : arrêt, focus, délai mural (aucune entrée) ou état illisible.
# Garde-fous de survie (docs/monde-survie.md S5) : en vue de jeu (seule source des constantes vitales), aucun menu à
# fermer ; le but rend la main aussitôt. ``vitals_unknown`` (QS2, interrupteur ``require_vitals``) : même chemin, aucune
# entrée de fermeture (la manageuse décide ; ``close`` lui-même n'est jamais retenu par la garde).
NO_CLOSE_REASONS = ("stopped", "focus_lost", "wall_budget_exhausted", "observation_unavailable", "not_at_origin",
                    "low_health", "low_food", "vitals_unknown")
CLOSED_PHASES = ("close_source_end", "close_table", "close_furnace_end", "close_destination")  # menu déjà fermé
MENU_OF = {"chest": "chest", "crafting_table": "crafting", "furnace": "furnace"}
# Valeurs de « kind » d'un but de sous-mission.
GOAL_KINDS = ("craft", "smelt", "collect_drops", "harvest", "find", "place_blocks", "move_to", "fish", "bucket")


# ---------------------------------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Outcome:
    """Issue d'un pas rendue par l'environnement : ``status`` ``confirmed``, ``refused``, ``uncertain`` ou ``info``
    (lecture) ; ``code`` et ``reason`` du moteur ; ``data`` : détail du backend (``batch`` : ``BatchResult.to_dict()``
    d'un lot ; pour une lecture, le dictionnaire de la lecture)."""

    status: str
    reason: str = ""
    code: str = ""
    data: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Inventory:
    """Contenu lu du menu ouvert : ``container`` (cases du conteneur : coffre, ou cases propres de l'établi ou du four)
    et ``player`` (36 cases). Une case vaut ``None`` (vide), ``(objet, quantité)`` ou ``False`` (non lue ou non
    identifiée : elle pourrait porter n'importe quoi)."""

    kind: str
    container: tuple
    player: tuple

    def group(self, name):
        return self.container if name == "container" else self.player

    def counts(self, name="player"):
        total = Counter()
        for cell in self.group(name):
            if cell:
                total[cell[0]] += cell[1]
        return total

    def unknown(self, name="player"):
        return sum(1 for cell in self.group(name) if cell is False)

    def stacks(self, name, item):
        return [cell[1] for cell in self.group(name) if cell and cell[0] == item]

    def free_slots(self, name="player"):
        return sum(1 for cell in self.group(name) if cell is None)

    def partial(self, name="player"):
        held = {}
        for cell in self.group(name):
            if cell:
                held.setdefault(cell[0], []).append(cell[1])
        return held


@dataclass(frozen=True)
class GoalReport:
    """Compte rendu d'un but : ``status`` ``succeeded``, ``blocked`` (refus, manque, choix, budget : rien d'incertain)
    ou ``uncertain`` (effet non prouvé : réconcilier, jamais de renvoi) ; ``missing`` et ``produced`` :
    ``[{item, count}]`` ; ``actions_used`` : pas qui peuvent émettre une entrée ; ``evidence`` : preuves et pas."""

    status: str
    reason: str
    missing: tuple = ()
    produced: tuple = ()
    actions_used: int = 0
    evidence: dict = field(default_factory=dict)

    def to_dict(self):
        return {"status": self.status, "reason": self.reason, "missing": [dict(item) for item in self.missing],
                "produced": [dict(item) for item in self.produced], "actions_used": self.actions_used,
                "evidence": self.evidence}


class _Stop(Exception):
    """Fin du but (interne) : porte le ``GoalReport``."""

    def __init__(self, status, reason, *, missing=(), produced=(), **evidence):
        super().__init__(reason)
        self.status, self.reason, self.evidence = status, reason, evidence
        self.missing, self.produced = missing, produced


def read_again(what, wait):
    """``what()``, relu sans aucune entrée tant que la trame est illisible ou incohérente : ``READ_AGAIN`` fois au plus,
    ``HANDS_AGAIN`` si seule la main manque. Sert aux lectures d'un but et à celle qui précède chacun de ses pas."""
    tries = 0
    while True:
        try:
            return what()
        except Uncertain as error:
            limit = HANDS_AGAIN if set(getattr(error, "names", None) or ()) == {"empty_hands"} else READ_AGAIN
            if tries >= limit or getattr(error, "code", None) not in ("unreadable", "inconsistent"):
                raise
        tries += 1
        wait(READ_WAIT)


def _items(counter):
    return tuple({"item": item, "count": count} for item, count in sorted(counter.items()) if count > 0)


# ---------------------------------------------------------------------------------------------------
# Buts
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class CraftGoal:
    item: str
    quantity: int
    source: tuple | None
    table: tuple


@dataclass(frozen=True)
class SmeltGoal:
    item: str | None
    quantity: int | None
    source: tuple | None
    destination: object  # bloc du coffre de dépôt, ou ``"player"``
    furnace: tuple
    # identifiant d'une sous-mission dont on reprend la cuisson (``item`` et ``source`` absents)
    resume: str | None = None


def _item(value, key):
    if not isinstance(value, str) or not value:
        raise Uncertain(f"{key} : identifiant d'objet attendu.")
    name = value if ":" in value else f"minecraft:{value}"
    if not ITEM.fullmatch(name):
        raise Uncertain(f"{key} : identifiant d'objet invalide.")
    return name


def _block(value, key, declared, label):
    if not isinstance(value, (list, tuple)) or len(value) != 3 or any(type(part) is not int for part in value):
        raise Uncertain(f"{key} : bloc [x, y, z] entier attendu.")
    block = tuple(value)
    if block not in declared:
        raise Uncertain(f"{key} : ce bloc n'est pas {label} déclaré dans la configuration de la session.")
    return block


def _only(declared, key, label):
    if len(declared) != 1:
        raise Uncertain(f"{key} : {len(declared)} {label} déclarés, en indiquer un.")
    return tuple(declared[0])


def parse_goal(goal, config):
    """``CraftGoal``, ``SmeltGoal``, ``CollectDropsGoal``, ``HarvestGoal``, ``FindGoal`` ou
    ``place_plan.PlaceBlocksGoal`` d'après un dictionnaire de but et la configuration de la session ; ``Uncertain``
    (motif lisible) si un champ manque, est inconnu ou désigne un bloc non déclaré. Rien n'est jamais ouvert hors de la
    configuration."""
    if not isinstance(goal, dict) or goal.get("kind") not in GOAL_KINDS:
        raise Uncertain("But : « kind » vaut craft, smelt, collect_drops, harvest, find, place_blocks, move_to, "
                        "fish ou bucket.")
    kind = goal["kind"]
    if kind == "fish":  # pêche (docs/eau-et-bateaux.md, C3) : import tardif, sans cycle
        from .fish_run import parse_fish_goal

        return parse_fish_goal(goal, config)
    if kind == "bucket":  # seau (docs/eau-et-bateaux.md, C1) : import tardif, sans cycle
        from .bucket_run import parse_bucket_goal

        return parse_bucket_goal(goal, config)
    if kind == "move_to":  # trajet vers une case (docs/eau-et-bateaux.md, A4) : import tardif, sans cycle
        from .move_run import parse_move_goal

        return parse_move_goal(goal, config)
    if kind == "collect_drops":
        return parse_collect_goal(goal, config)
    if kind == "harvest":  # récolte d'une série de blocs (docs/monde-recolter.md)
        return parse_harvest_goal(goal, config)
    if kind == "find":  # recherche d'une ressource (lot B du déplacement, ``explore``)
        return parse_find_goal(goal, config)
    if kind == "place_blocks":  # plan de poses (docs/monde-poser.md) : import tardif, sans cycle
        from .place_plan import parse_place_goal

        return parse_place_goal(goal, config)
    resuming = kind == "smelt" and "resume" in goal
    allowed = ({"kind", "item", "quantity", "source", "table"} if kind == "craft"
               else {"kind", "resume", "destination", "furnace"} if resuming
               else {"kind", "item", "quantity", "source", "destination", "furnace"})
    if set(goal) - allowed:
        raise Uncertain("But : clés inconnues " + ", ".join(sorted(set(goal) - allowed)) + ".")
    if resuming:
        resume = goal["resume"]
        if not isinstance(resume, str) or not 1 <= len(resume) <= 118:
            raise Uncertain("resume : identifiant de sous-mission attendu.")
        return SmeltGoal(None, None, None, _destination(goal, config), _furnace(goal, config), resume)
    item = _item(goal.get("item"), "item")
    quantity = goal.get("quantity")
    if kind == "craft":
        if type(quantity) is not int or not 1 <= quantity <= MAX_QUANTITY:
            raise Uncertain(f"quantity : entier de 1 à {MAX_QUANTITY} attendu.")
        source = None if goal.get("source") is None else _block(goal["source"], "source", config.chests, "un coffre")
        table = (_block(goal["table"], "table", config.crafting_tables, "un établi") if goal.get("table") is not None
                 else _only(config.crafting_tables, "table", "établis"))
        return CraftGoal(item, quantity, source, table)
    if quantity is not None and (type(quantity) is not int or not 1 <= quantity <= SMELT_MAX):
        raise Uncertain(f"quantity : entier de 1 à {SMELT_MAX} attendu (un four, une passe).")
    if goal.get("source") is None:
        raise Uncertain("source : coffre déclaré exigé.")
    source = _block(goal["source"], "source", config.chests, "un coffre")
    return SmeltGoal(item, quantity, source, _destination(goal, config), _furnace(goal, config))


def _destination(goal, config):
    destination = goal.get("destination")
    if destination != "player":
        if destination is None:
            raise Uncertain('destination : un coffre déclaré ou "player".')
        destination = _block(destination, "destination", config.chests, "un coffre")
    return destination


def _furnace(goal, config):
    return (_block(goal["furnace"], "furnace", config.furnaces, "un four") if goal.get("furnace") is not None
            else _only(config.furnaces, "furnace", "fours"))


# ---------------------------------------------------------------------------------------------------
# Calculs déterministes (purs)
# ---------------------------------------------------------------------------------------------------

def pick_stacks(stacks, need):
    """Piles **entières** (quantités) à déplacer pour couvrir ``need`` : la plus petite pile qui suffit seule, sinon les
    plus grandes d'abord. ``None`` si l'ensemble ne suffit pas."""
    if need <= 0:
        return ()
    enough = sorted(count for count in stacks if count >= need)
    if enough:
        return (enough[0],)
    chosen, total = [], 0
    for count in sorted(stacks, reverse=True):
        chosen.append(count)
        total += count
        if total >= need:
            return tuple(chosen)
    return None


def subset_sum(stacks, target):
    """Sous-ensemble de ``stacks`` (quantités) de somme exactement ``target`` : tuple trié, ou ``None``."""
    reachable = {0: ()}
    for count in sorted(stacks, reverse=True):
        for total, picked in list(reachable.items()):
            new = total + count
            if new <= target and new not in reachable:
                reachable[new] = (*picked, count)
    return reachable.get(target)


def find_choices(book, bom, stock):
    """Moments de choix de la nomenclature ``bom`` : un ingrédient (tag) qui accepte plusieurs variantes dont **au moins
    deux** suffiraient chacune à elles seules, en stock ou fabricables depuis ``stock`` (essence de bois, par exemple),
    **et qui consomment des objets du stock différents** : deux options qui consomment exactement les mêmes objets
    (bûche ou bois fabriqué depuis cette bûche) ne sont qu'une seule option, la variante en stock d'abord. Liste de
    ``{"kind": "variant", "recipe", "item", "options"}`` dans l'ordre de la nomenclature (composants d'abord) ; vide si
    le stock force la variante."""
    choices = []
    for step in bom.steps:
        recipe = book.recipes[step.recipe_id]
        for ingredient, per in recipe.requirements():
            options = book.alternatives(ingredient)
            if len(options) < 2:
                continue
            need = per * step.times
            usable = {}  # option -> (objets du stock consommés, fabrications, option) ; clé de classement
            for option in options:
                if stock.get(option, 0) >= need:
                    usable[option] = (frozenset((option,)), 0, option)
                    continue
                try:
                    made = bill_of_materials(book, option, need, dict(stock))
                except (Uncertain, PlanTooLarge):
                    continue
                if made.complete:
                    usable[option] = (frozenset(item for item, _ in made.from_stock), len(made.steps), option)
            distinct = {}
            for option, (consumed, crafts, _) in usable.items():
                kept = distinct.get(consumed)
                if kept is None or (crafts, option) < (usable[kept][1], kept):
                    distinct[consumed] = option
            if len(distinct) >= 2:
                choices.append({"kind": "variant", "recipe": step.recipe_id, "item": step.item,
                                "options": sorted(distinct.values())})
    return choices


_Pinned = namedtuple("_Pinned", "cell option")


class _PinnedRecipe:
    """Recette dont les ingrédients à tag désignés par ``pins`` (``{cellule: option}``) n'acceptent qu'une variante."""

    def __init__(self, recipe, pins):
        self._recipe, self._pins = recipe, pins

    def __getattr__(self, name):
        return getattr(self._recipe, name)

    def requirements(self):
        for ingredient, per in self._recipe.requirements():
            option = self._pins.get(ingredient)
            yield (ingredient if option is None else _Pinned(ingredient, option)), per


class ConstrainedBook:
    """``RecipeBook`` vu par la nomenclature avec des variantes **imposées** : ``variants`` associe un choix décidé
    (``(recette, objet, options)``) à l'option choisie ; dans la recette concernée, l'ingrédient à tag qui l'accepte
    ne propose plus que cette variante. Le reste du livre est inchangé (délégation)."""

    def __init__(self, book, variants):
        self._book = book
        self._pinned = {}
        for (recipe_id, _item, options), option in variants.items():
            recipe = book.recipes[recipe_id]
            for ingredient, _per in recipe.requirements():
                alternatives = book.alternatives(ingredient)
                if option in alternatives and set(options) <= set(alternatives):
                    self._pinned.setdefault(recipe_id, {})[ingredient] = option

    def __getattr__(self, name):
        return getattr(self._book, name)

    def alternatives(self, ingredient):
        if isinstance(ingredient, _Pinned):
            return (ingredient.option,)
        return self._book.alternatives(ingredient)

    def recipes_for(self, item, kinds=("shaped", "shapeless")):
        return tuple(_PinnedRecipe(recipe, self._pinned[recipe.id]) if recipe.id in self._pinned else recipe
                     for recipe in self._book.recipes_for(item, kinds))


def _decided(choice, variants):
    """Le choix de variante ``choice`` (``find_choices``) est-il déjà tranché ? Même recette, même objet, et l'option
    décidée figure parmi ses options."""
    return any(recipe == choice["recipe"] and item == choice["item"] and option in choice["options"]
               for (recipe, item, _options), option in variants.items())


def _room(takes, inventory, version, stacks=None):
    """Les piles ``takes`` (``((objet, quantité), ...)``) tiennent-elles dans l'inventaire du joueur ? Taille de pile
    inconnue : sans ``stacks``, une case libre par pile déplacée (borne sûre) ; avec ``stacks`` (``StackKnowledge`` de
    la session), l'hypothèse prudente de la borne basse apprise (au moins la plus grande pile à prendre)."""
    counts = Counter()
    for item, count in takes:
        counts[item] += count
    free = inventory.free_slots("player")
    if stacks is not None:
        stacks.observe(version, takes)  # chaque pile à prendre a été lue : elle minore la taille de pile
    try:
        return slots_needed(counts, version, partial=inventory.partial("player"), stacks=stacks) <= free
    except StackSizeUnknown:
        return len(takes) <= free


def _takes(source_counts_stacks, shortfall):
    """Piles à prendre pour ``shortfall`` (``{objet: manque}``) ; ``source_counts_stacks`` : ``item -> [quantités]``.
    Rend ``(takes, missing)``."""
    takes, missing = [], Counter()
    for item, need in sorted(shortfall.items()):
        picked = pick_stacks(source_counts_stacks.get(item, ()), need)
        if picked is None:
            missing[item] = need - sum(source_counts_stacks.get(item, ()))
        else:
            takes.extend((item, count) for count in picked)
    return tuple(takes), missing


@dataclass(frozen=True)
class CraftPlan:
    """Plan déterministe d'un but ``craft`` : ``takes`` (piles entières à prendre dans la source), ``crafts``
    (``(objet, fabrications, recette, variantes)`` dans l'ordre), ``seconds`` (durée estimée pour l'anticipation de la
    nuit), ``bom`` (nomenclature)."""

    takes: tuple
    crafts: tuple
    seconds: float
    bom: object


def plan_craft(book, goal, player, source, version, stacks=None, variants=None):
    """``CraftPlan`` d'un but ``craft`` d'après les inventaires lus (``player`` : ``Inventory`` du joueur ; ``source`` :
    ``Inventory`` du coffre ou ``None``), ou ``_Stop`` ``blocked`` : recette inconnue, matériaux manquants, case non
    lue qui pourrait les porter, choix de variante (``choice_unqualified``), place insuffisante. ``variants`` : choix
    de variante déjà tranchés (``{(recette, objet, options): option}``) : la nomenclature n'utilise que l'option
    choisie ; si elle ne suffit plus, ``chosen_variant_unrealizable``."""
    if not book.recipes_for(goal.item) and goal.item not in player.counts() and (
            source is None or goal.item not in source.counts("container")):
        raise _Stop("blocked", "no_recipe", item=goal.item)
    stock = Counter(player.counts("player"))
    chest = Counter() if source is None else source.counts("container")
    stock.update(chest)
    try:
        bom = bill_of_materials(ConstrainedBook(book, variants) if variants else book, goal.item, goal.quantity,
                                stock)
    except PlanTooLarge as error:
        raise _Stop("blocked", "plan_too_large", detail=str(error)) from error
    unread = player.unknown("player") + (0 if source is None else source.unknown("container"))
    if bom.raw:
        reason = "inventory_unreadable" if unread else "chosen_variant_unrealizable" if variants \
            else "missing_materials"
        extra = {"variants": [{"recipe": r, "item": i, "option": o} for (r, i, _), o in variants.items()]} \
            if variants and not unread else {}
        raise _Stop("blocked", reason, missing=_items(Counter(dict(bom.raw))), unread_cells=unread,
                    smeltable={item: list(ids) for item, ids in bom.smeltable}, **extra)
    choices = [choice for choice in find_choices(book, bom, stock) if not _decided(choice, variants or {})]
    if choices:
        raise _Stop("blocked", "choice_unqualified", choices=choices)
    required = Counter(dict(bom.from_stock))
    shortfall = Counter({item: need - player.counts("player")[item] for item, need in required.items()
                         if need > player.counts("player")[item]})
    takes, missing = (), Counter()
    if shortfall:
        if source is None:
            raise _Stop("blocked", "missing_materials", missing=_items(shortfall))
        held = {item: source.stacks("container", item) for item in shortfall}
        takes, missing = _takes(held, shortfall)
        if missing:
            raise _Stop("blocked", "missing_materials", missing=_items(missing))
        if not _room(takes, player, version, stacks):
            raise _Stop("blocked", "room_insufficient", moving=[{"item": i, "count": n} for i, n in takes],
                        free_slots=player.free_slots("player"))
    crafts = tuple((step.item, step.times, step.recipe_id, tuple(item for item, _ in step.inputs))
                   for step in bom.steps)
    seconds = 10.0 + 3.0 * len(crafts) + 2.0 * len(takes)
    return CraftPlan(takes, crafts, seconds, bom)


@dataclass(frozen=True)
class SmeltPlan:
    """Plan déterministe d'un but ``smelt`` : objet à cuire, produit, ``count``, combustible choisi et sa quantité,
    piles à prendre dans la source, durée de cuisson annoncée."""

    item: str
    product: str
    count: int
    fuel: str
    fuel_count: int
    takes: tuple
    cooking_ticks: int
    duration: float
    note: str | None = None


def _smelting_recipe(book, item, quantity, stock):
    """``(recette, objet à cuire)`` : ``item`` d'abord comme ingrédient, sinon comme produit (l'ingrédient le mieux
    approvisionné)."""
    recipes = book.smelting_of(item)
    if recipes:
        return recipes[0], item
    produced = book.smelting_for(item)
    best = None
    for recipe in produced:
        for candidate in book.alternatives(recipe.cells[0]):
            key = (-stock[candidate], recipe.id, candidate)
            if best is None or key < best[0]:
                best = (key, recipe, candidate)
    if best is None:
        raise _Stop("blocked", "no_recipe", item=item)
    return best[1], best[2]


def plan_smelt(book, goal, player, source, version, stacks=None, fuel=None):
    """``SmeltPlan`` d'un but ``smelt`` d'après les inventaires lus (le coffre ``source`` et le joueur), ou ``_Stop``
    ``blocked`` : recette inconnue, rien ou trop peu à cuire, combustible manquant (``missing_fuel``), plusieurs
    combustibles possibles (``choice_unqualified``), place insuffisante. ``fuel`` : combustible déjà tranché (objet) ;
    s'il ne fait plus partie des options couvertes, ``chosen_fuel_unavailable``."""
    stock = Counter(player.counts("player"))
    stock.update(source.counts("container"))
    unread = player.unknown("player") + source.unknown("container")
    recipe, raw = _smelting_recipe(book, goal.item, goal.quantity, stock)
    product = recipe.result
    if goal.item == raw:
        wanted = goal.quantity
    else:  # le produit est demandé : autant de produits que de cuissons (``result_count`` 1 en vanilla)
        wanted = None if goal.quantity is None else -(-goal.quantity // recipe.result_count)
    note = None
    if wanted is None:
        wanted = min(stock[raw], SMELT_MAX)
        if stock[raw] > SMELT_MAX:
            note = f"{stock[raw]} {raw} disponibles : une passe de {SMELT_MAX} seulement."
    if wanted < 1 or stock[raw] < wanted:
        need = max(1, wanted)
        raise _Stop("blocked", "inventory_unreadable" if unread else "missing_materials",
                    missing=_items(Counter({raw: need - stock[raw]})), unread_cells=unread)
    cooking = recipe.cooking_time or DEFAULT_COOKING_TIME
    candidates = [item for item in stock if item in FUEL_TICKS and item not in NOT_AUTOMATIC and stock[item] > 0]
    options = fuel_options(wanted, stock, cooking, candidates)
    covered = [option for option in options if option.covered]
    if len(covered) > 1 and fuel is not None:
        covered = [option for option in covered if option.item == fuel]
        if not covered:
            raise _Stop("blocked", "chosen_fuel_unavailable", fuel=fuel)
    if len(covered) > 1:
        raise _Stop("blocked", "choice_unqualified", context={"a_cuire": {raw: wanted}}, choices=[{
            "kind": "fuel", "options": [{"item": o.item, "count": o.count, "wasted_ticks": o.wasted_ticks}
                                        for o in covered]}])
    if not covered:
        raise _Stop("blocked", "inventory_unreadable" if unread else "missing_fuel",
                    missing=_items(Counter({PREFERRED_FUEL: fuel_needed(wanted, PREFERRED_FUEL, cooking)
                                            - stock[PREFERRED_FUEL]})),
                    alternatives=["minecraft:charcoal"], unread_cells=unread)
    fuel = covered[0]
    shortfall = Counter()
    for item, need in ((raw, wanted), (fuel.item, fuel.count)):
        have = player.counts("player")[item]
        if need > have:
            shortfall[item] += need - have
    takes, missing = _takes({item: source.stacks("container", item) for item in shortfall}, shortfall)
    if missing:
        raise _Stop("blocked", "missing_materials", missing=_items(missing))
    if takes and not _room(takes, player, version, stacks):
        raise _Stop("blocked", "room_insufficient", moving=[{"item": i, "count": n} for i, n in takes],
                    free_slots=player.free_slots("player"))
    room = room_for(Counter({product: wanted * recipe.result_count}), version, player.free_slots("player"),
                    partial=player.partial("player"), stacks=stacks)
    if not room.fits and room.slots_needed is not None and not room.assumed:  # une taille hypothétique ne refuse pas
        raise _Stop("blocked", "room_insufficient", detail=room.reason)
    duration = cook_duration(wanted, 1, cooking).seconds
    return SmeltPlan(raw, product, wanted, fuel.item, fuel.count, takes, cooking, duration, note)


def night_choice(day, seconds):
    """Choix « dormir ou continuer » : ``None`` si la tâche de ``seconds`` finit avant la nuit ou si l'heure est
    inconnue (rien n'est deviné) ; sinon la description du choix (options, verdict, conseil)."""
    if day is None:
        return None
    verdict = finishes_before_night(day, seconds)
    if verdict.fits is not False:
        return None
    return {"kind": "sleep_or_continue", "options": ["sleep", "continue"], "verdict": verdict.to_dict(),
            "advice": sleep_advice(day, seconds).to_dict()}


def option_ids(choice):
    """Identifiants des options d'un choix de ``goals.py`` (``fuel`` : l'objet ; autres sortes : l'option elle-même)."""
    options = choice.get("options") or []
    return [option.get("item") if isinstance(option, dict) else option for option in options]


class AgentChoiceDecider:
    """Décideur de choix adossé à un agent local (``choose`` et ``profile_report``, voir ``inference.LocalAgent``) :
    sait quelles sortes le profil courant qualifie et pose la question avec un délai borné. Ne dépend d'aucun moteur :
    ``goals.py`` n'importe pas ``inference``. Rien n'est lu ni appelé à la construction (le ``delegate`` répond tout de
    suite) : le profil n'est lu qu'au premier moment de choix, par un pas borné (``profile_report`` relit l'identité du
    modèle : 5 s au plus)."""

    def __init__(self, agent, *, cap=CHOICE_TIMEOUT_CAP):
        self.agent, self.cap = agent, cap
        self._qualified = None
        try:
            self._timeout_kw = "timeout_seconds" in inspect.signature(agent.choose).parameters
        except (TypeError, ValueError):
            self._timeout_kw = False

    def qualified(self):
        """``(sortes qualifiées, motif)`` ; le motif vaut ``profile_unavailable`` quand le profil n'a pas pu être lu."""
        if self._qualified is None:
            try:
                kinds = self.agent.profile_report()["recommended_granularity"].get("choice_kinds")
                self._qualified = (tuple(kind for kind in kinds if isinstance(kind, str))
                                   if isinstance(kinds, list) else (), None)
            except Exception:  # noqa: BLE001 - un profil illisible ne qualifie rien, jamais une exception de pas
                self._qualified = ((), "profile_unavailable")
        return self._qualified

    def timeout(self):
        """Délai d'un choix : celui du profil (``choice_timeout_seconds``, sinon ``timeout_seconds``), plafonné à
        ``cap`` (20 s : plus de trois fois le premier appel mesuré, sans bloquer le serveur davantage)."""
        for name in ("choice_timeout_seconds", "timeout_seconds"):
            value = getattr(self.agent, name, None)
            if type(value) in (int, float) and math.isfinite(value) and value > 0:
                return min(float(value), self.cap)
        return self.cap

    def choose(self, choice, objective, context, timeout):
        """``{"kind": "choice", "option", "reason"}`` ou ``{"kind": "no_choice", "code", "reason"}`` ; une exception de
        l'agent est un ``service_error``, jamais une option par défaut."""
        text = objective if isinstance(objective, str) else ""
        try:
            kwargs = {"timeout_seconds": timeout} if self._timeout_kw else {}
            return self.agent.choose(choice, text[:MAX_CHOICE_OBJECTIVE], context, **kwargs)
        except Exception as error:  # noqa: BLE001 - voir ci-dessus
            return {"kind": "no_choice", "code": "service_error", "reason": f"{type(error).__name__}: {error}"}


def agent_choice_decider(agent):
    """``AgentChoiceDecider`` de ``agent``, ou ``None`` s'il ne sait pas trancher un choix (aucun agent, moteur sans
    ``choose`` ou sans ``profile_report``) : les choix restent alors ``choice_unqualified``."""
    if agent is None or not callable(getattr(agent, "choose", None)) or not callable(
            getattr(agent, "profile_report", None)):
        return None
    return AgentChoiceDecider(agent)


# ---------------------------------------------------------------------------------------------------
# Exécution
# ---------------------------------------------------------------------------------------------------

class GoalRun:
    """Machine à états d'un but. ``run()`` rend un ``GoalReport`` ; ``phase`` nomme l'état courant, chaque appel de
    ``advance()`` effectue **un seul pas borné** (une capacité, une lecture, une attente sans entrée ou une
    décision)."""

    def __init__(self, goal, env, *, max_actions=DEFAULT_MAX_ACTIONS, max_seconds=DEFAULT_MAX_SECONDS,
                 poll=DEFAULT_POLL, resume=None, chooser=None, objective="", night=None):
        for name, value in (("max_actions", max_actions), ("max_seconds", max_seconds), ("poll", poll)):
            if type(value) not in (int, float) or value <= 0:
                raise Uncertain(f"{name} : nombre positif attendu.")
        self.goal, self.env = goal, env
        self.max_actions, self.max_seconds, self.poll = max_actions, max_seconds, poll
        # Préférence de nuit portée par la mission (``ask`` | ``sleep`` | ``continue`` | ``None`` : absente).
        self.night = night if night in NIGHT_PREFERENCES else None
        self.chooser, self.objective = chooser, objective  # décideur de choix (``AgentChoiceDecider``) et objectif
        self.resume = resume  # instantané de ``smelting.job_snapshot`` d'une cuisson à reprendre (``SmeltGoal.resume``)
        self.actions = 0
        self.stalled = 0  # tronçons d'approche consécutifs sans avance
        self.reads = 0
        self.waits = 0
        self.steps = []
        self.started = env.now()
        self.phase = "start"
        self.report = None
        self.player_before = None  # inventaire du joueur à la première lecture
        self.source_inv = None
        self.plan = None
        self.queue = []
        self.furnace_reads = 0
        self.remaining = 0.0
        self.collected = 0
        self.final_count = None  # ``craft`` : quantité de l'objet dans l'inventaire à la dernière lecture
        self.smelt_anomaly = None
        self.deposited = None
        self.notes = []
        self.after_leftover = None  # phase qui suit la fermeture d'un menu resté ouvert au démarrage
        self.after_sync = None  # phase qui suit la lecture de l'heure au démarrage
        self.day_unknown = None  # heure restée inconnue après un ``day_sync`` sans effet : ``{code, reason, status}``
        # Choix : décisions prises (``variants`` : ``{(recette, objet, options): option}``), choix en attente d'une
        # réponse, planification à refaire une fois tranchés, contexte transmis au modèle, journal des choix.
        self.decisions = {"variants": {}, "fuel": None, "sleep": None}
        self.pending, self.replan, self.choice_context = [], None, {}
        # Un appel au modèle dure sans lecture du jeu : ``refresh`` demande une lecture neuve avant la première entrée
        # qui suit (phase ``refresh``, qui reprend ensuite à la phase ``refresh_to``).
        self.refresh, self.refresh_to = False, None
        self.stock_seen = Counter()
        self.choice_log = []
        self.trip = Crossing(self)  # trajets à pied et à la nage (docs/eau-et-bateaux.md, A4)
        self.ending = None  # fin du but retenue le temps de mettre le joueur au sec

    # -- mécanique commune -------------------------------------------------------------------------

    def run(self):
        while True:
            report = self.step()
            if report is not None:
                return report

    def step(self):
        """Un seul pas borné (budgets vérifiés avant). Rend le ``GoalReport`` quand le but est terminé, ``None`` sinon.
        Appelable seulement entre deux pas : jamais en cours de pas (le serveur à un seul fil l'alterne avec les
        requêtes)."""
        if self.report is not None:
            return self.report
        if self.ending is not None:  # le but est fini, mais le joueur n'est pas prouvé au sec
            crossing = self._crossing()
            if crossing.save():
                return None
            stop = self.ending
            if crossing.cut and stop.reason not in ("stopped", "focus_lost"):  # interrompu pendant la mise au sec
                stop.evidence["blocked_reason"], stop.reason = stop.reason, crossing.cut
            return self._finish(stop)
        try:
            self._budget()
            if not self.trip.step():  # dans l'eau, le trajet mène seul jusqu'à la berge
                self.advance()
        except OnFire:  # pas refusé par ``fire_first``, sans entrée : fuir, puis reprendre la même phase
            return self._flee()
        except _Stop as stop:
            if self._burns(stop):
                return self._flee(stop)
            if self._bears(stop):
                return None
            if self._crossing().saving(stop):
                return self._retain(stop)
            return self._finish(self._close_on_block(stop))
        except Uncertain as error:  # lecture impossible ou arrêt d'urgence : aucun pas n'est repris
            code = "stopped" if isinstance(error, Stopped) else getattr(error, "code", "")
            reason = code if code in ("stopped", "focus_lost") else getattr(error, "goal_reason", "") or \
                "observation_unavailable"  # ``not_at_origin`` : vue de jeu hors de l'origine, aucun déplacement tenté
            stop = _Stop("blocked", reason, detail=str(error))
            return self._retain(stop) if self._crossing().saving(stop) else self._finish(stop)
        except Exception as error:
            # Panne d'un pas : la session conclut ``step_failed`` ; joueur dans l'eau, il est mis au sec d'abord.
            stop = _Stop("uncertain", "step_failed", detail=f"{type(error).__name__}: {error}")
            if not self._crossing().saving(stop):
                raise
            return self._retain(stop)
        return None

    def _bears(self, stop):
        """Vrai si le but continue malgré ``stop``, sa phase déjà remise à jour. Aucun, sauf le monument."""
        return False

    def _burns(self, stop):
        """Le but s'arrête alors qu'un contact avec la lave ou le feu est prouvé : la réaction passe d'abord (LAV-03),
        sauf arrêt d'urgence et perte de focus."""
        crossing = self._crossing()
        if (stop.status == "succeeded" or crossing.cut or stop.reason in ("stopped", "focus_lost")
                or stop.evidence.get("code") in ("stopped", "focus_lost")):
            return False
        try:
            return crossing.burning()
        except Uncertain:  # lecture refusée ou arrêt : l'arrêt du but suit son cours
            return False

    def _flee(self, stop=None):
        """Mène la réaction au feu. Le but continue, trajet réévalué, si le pas interrompu n'avait aucun effet sur le
        monde (``MOVES``) ou n'est pas parti ; sinon il s'arrête avec son motif, joueur sorti du feu."""
        crossing, held = self._crossing(), stop
        try:
            why = crossing.escape(settle=stop is not None and stop.status == "uncertain")
        except _Stop as other:
            why, held = other.reason, held or other
        except Uncertain as error:
            code = "stopped" if isinstance(error, Stopped) else getattr(error, "code", "")
            crossing.cut = code if code in ("stopped", "focus_lost") else False
            why = crossing.cut or "observation_unavailable"
            held = held or _Stop("blocked", why, detail=str(error))
        if why is None and (stop is None or stop.evidence.get("step") in MOVES and (
                stop.status == "uncertain" or stop.reason in ("hazard", "damage_taken"))):
            return None
        held = held or _Stop("blocked", why, step="escape_fire", detail="Le joueur a touché la lave ou le feu.")
        if crossing.cut and held.reason != crossing.cut:
            held.evidence["blocked_reason"], held.reason = held.reason, crossing.cut
        return self._retain(held) if crossing.saving(held) else self._finish(self._close_on_block(held))

    def _retain(self, stop):
        """Retient la fin du but : les tours suivants mettent le joueur au sec (``Crossing.save``)."""
        self.ending = stop
        return None

    def _crossing(self):
        """Trajet qui a la charge du joueur (celui du ramassage en cours, pour une récolte)."""
        return self.trip

    def time_left(self):
        """Secondes que le but accorde encore."""
        return self.max_seconds - (self.env.now() - self.started)

    def reach_shore(self):
        """Annulation par la manageuse, joueur dans l'eau : une demande de sortie avant de rendre la main."""
        if self.report is None:
            self._crossing().reach_shore()

    def _close_on_block(self, stop, key="close_on_block", cancelled=False):
        """Un but ``blocked`` qui laisse un menu connu ouvert (coffre, établi, four, inventaire) le ferme lui-même par
        **un seul** ``close`` (même circuit de validation), sur une lecture neuve, curseur prouvé vide. Jamais après
        un arrêt, une perte de focus, un délai mural épuisé ou un état illisible ; jamais après ``uncertain``. Un
        ``close`` qui a lui-même échoué n'est pas retenté. La fermeture dépasse ``max_actions`` d'une action au
        plus (action réservée, comptée par ``announce_goal``). Le motif d'origine est conservé ; le compte rendu porte
        ``close_on_block`` (issue) et, si le menu reste ouvert, ``menu_left_open``.

        Le même chemin sert l'annulation par la manageuse (``abort(..., close_menu=True)``) : ``key`` vaut alors
        ``close_on_cancel`` et ``cancelled`` garde le statut et le motif d'annulation quand la fermeture est
        interrompue (arrêt, perte de focus) ; seule une preuve manquante la rend ``uncertain``."""
        if (stop.status != "blocked" or stop.reason in NO_CLOSE_REASONS or self.phase in CLOSED_PHASES
                or stop.evidence.get("step") == "close"):
            return stop
        try:
            observation = self.read(self.env.observe)
        except Uncertain as error:
            code = "stopped" if isinstance(error, Stopped) else "observation_unavailable"
            stop.evidence[key] = {"status": "skipped", "reason": code}
            return stop
        if observation.reading.screen == "jeu":
            return stop
        menu = observation.menu_kind

        def left(reason):
            stop.evidence[key] = {"status": "skipped", "reason": reason}
            stop.evidence["menu_left_open"] = {"menu": menu, "reason": reason}
            return stop

        if menu not in LEFTOVER_MENUS:
            return left("unclosable_menu")
        if getattr(observation, "cursor_empty", False) is not True:
            return left("carried_stack")
        self.steps.append({"n": self.actions, "name": key, "menu": menu, "blocked": stop.reason})

        def interrupted(why, **outcome):
            if cancelled:  # l'annulation reste une annulation : le menu est signalé, rien n'est retenté
                stop.evidence[key] = {"status": "interrupted", "menu": menu, **outcome}
                stop.evidence["menu_left_open"] = {"menu": menu, "reason": "close_interrupted"}
                return stop
            return _Stop("blocked", why, missing=stop.missing, produced=stop.produced,
                         **{**stop.evidence, "blocked_reason": stop.reason,
                            key: {"status": "interrupted", "menu": menu, **outcome}})

        try:
            self.act("close", {})
        except _Stop as failed:
            outcome = {"menu": menu, "engine_reason": failed.evidence.get("engine_reason"),
                       "code": failed.evidence.get("code")}
            if failed.status == "uncertain":  # preuve manquante : effet en attente, jamais de seconde tentative
                return _Stop("uncertain", "effect_unverified", missing=stop.missing, produced=stop.produced,
                             **{**stop.evidence, "blocked_reason": stop.reason,
                                key: {"status": "unverified", **outcome}})
            if failed.reason in ("stopped", "focus_lost"):
                return interrupted(failed.reason, engine_reason=outcome["engine_reason"], code=outcome["code"])
            stop.evidence[key] = {"status": "refused", **outcome}
            stop.evidence["menu_left_open"] = {"menu": menu, "reason": "close_refused"}
            return stop
        except Uncertain as error:  # refus avant toute entrée (arrêt, attente à réconcilier…)
            code = "stopped" if isinstance(error, Stopped) else getattr(error, "code", "") or "refused"
            if code == "stopped":
                return interrupted("stopped")
            stop.evidence[key] = {"status": "refused", "menu": menu, "code": code}
            stop.evidence["menu_left_open"] = {"menu": menu, "reason": "close_refused"}
            return stop
        stop.evidence[key] = {"status": "closed", "menu": menu}
        return stop

    def abort(self, reason, status="blocked", *, close_menu=False, **evidence):
        """Arrête le but à la frontière de pas. Par défaut **aucune entrée n'est envoyée** : compte rendu partiel
        (produits déjà récupérés, pas faits, station restée ouverte). Avec ``close_menu`` (annulation par la manageuse),
        le menu connu encore ouvert est fermé par le chemin de ``close_on_block`` (un seul ``close``), puis
        ``open_station`` n'est plus rendu ; rien n'est lu ni envoyé avant la première lecture du but. Sans effet si le
        but est déjà terminé."""
        if self.report is not None:
            return self.report
        goal, produced = self.goal, ()
        if isinstance(goal, SmeltGoal) and self.collected and self.plan is not None:
            produced = _items(Counter({self.plan.product: self.collected}))
        opened = getattr(self.env, "opened", None)
        if opened is not None:
            evidence.setdefault("open_station", [opened[0], list(opened[1])])
        stop = _Stop(status, reason, produced=produced, **evidence)
        if close_menu and self.phase != "start":
            stop = self._close_on_block(stop, key="close_on_cancel", cancelled=True)
            if stop.evidence.get("close_on_cancel", {}).get("status") == "closed":
                stop.evidence.pop("open_station", None)
        return self._finish(stop)

    def journal(self):
        """Pas faits, sans le bruit des attentes : les derniers pas (``EVIDENCE_STEPS``) et la dernière lecture du
        four."""
        steps = [step for step in self.steps if step["name"] not in ("wait", "smelt_status")]
        reads = [step for step in self.steps if step["name"] == "smelt_status"]
        return [*steps[-EVIDENCE_STEPS:], *reads[-1:]]

    def progress(self):
        """Avancement lisible sans aucune lecture du jeu : phase, pas, budgets consommés."""
        progress = {"phase": self.phase, "actions_used": self.actions, "reads": self.reads, "waits": self.waits,
                    "seconds": round(self.env.now() - self.started, 3), "steps": self.journal()}
        if self.choice_log:
            progress["choices_made"] = list(self.choice_log)
        return progress

    def _finish(self, stop):
        evidence = {"steps": self.steps[-EVIDENCE_STEPS:], "reads": self.reads, "waits": self.waits,
                    "seconds": round(self.env.now() - self.started, 3), "phase": self.phase, **stop.evidence}
        if self.choice_log:
            evidence["choices_made"] = list(self.choice_log)  # les pas gardés sont les derniers : le choix y survit
        if self.day_unknown is not None:
            evidence["day_unknown"] = dict(self.day_unknown)  # la nuit n'a pas pu être évaluée avec une heure connue
        if self.trip.used:  # champ additif, seulement après un passage dans l'eau
            evidence["travel"] = self.trip.report()
        self.report = GoalReport(stop.status, stop.reason, tuple(stop.missing), tuple(stop.produced), self.actions,
                                 evidence)
        return self.report

    def _budget(self):
        if self.actions >= self.max_actions:
            raise _Stop("blocked", "actions_budget_exhausted", max_actions=self.max_actions)
        if self.env.now() - self.started > self.max_seconds:
            raise _Stop("blocked", "wall_budget_exhausted", max_seconds=self.max_seconds)

    def advance(self):
        getattr(self, f"_{self.phase}")()

    def act(self, name, args):
        """Un pas qui peut émettre une entrée : proposé au moteur, **jamais renvoyé**. Tout autre résultat que
        ``confirmed`` arrête le but. Garde-fous de survie (S5, S6) : santé ou faim lues sous les seuils de la session
        sur la dernière observation ⇒ arrêt ``blocked`` (``low_health``, ``low_food``) avant toute entrée ; pas
        incertain avec une baisse de santé ⇒ arrêt ``uncertain`` motif ``damage_taken``."""
        self._survival_guard(name)
        self.actions += 1
        outcome = self.env.propose(name, args)
        self.steps.append({"n": self.actions, "name": name, "args": args, "status": outcome.status,
                           **({"reason": outcome.reason} if outcome.status != "confirmed" else {})})
        if outcome.status == "confirmed":
            return outcome
        if fire_first(outcome):
            raise OnFire
        batch = outcome.data.get("batch") or {}
        if outcome.status == "uncertain":
            damage = outcome.data.get("damage") or getattr(self._engine(), "last_damage", None)
            if isinstance(damage, dict):
                raise _Stop("uncertain", "damage_taken", step=name, engine_reason=outcome.reason, batch=batch,
                            code=outcome.code, damage=dict(damage))
            raise _Stop("uncertain", "effect_unverified", step=name, engine_reason=outcome.reason, batch=batch,
                        code=outcome.code)
        code = outcome.code if outcome.code in ("stopped", "focus_lost") else None
        reason = code or batch.get("reason") or "engine_refused"
        raise _Stop("blocked", reason, step=name, engine_reason=outcome.reason, code=outcome.code, batch=batch)

    def read(self, what):
        """Une lecture. Une trame illisible ou incohérente (fond sombre, F3 en retard) ne prouve rien : elle est
        refaite sans aucune entrée, ``READ_AGAIN`` fois au plus (``HANDS_AGAIN`` si seule la main
        manque). Vu en jeu : une seule trame arrêtait une traversée."""
        def counted():
            self.reads += 1
            return what()
        return read_again(counted, lambda seconds: self.env.wait(seconds))  # tous les environnements n'attendent pas

    def _engine(self):
        return getattr(self.env, "engine", None)

    def _survival_guard(self, name):
        """S5 : seuils de la session (``env.survival`` ou ``engine.survival`` ; défauts sinon) appliqués à la dernière
        observation du moteur. Valeurs inconnues ou absentes : aucun blocage, sauf interrupteur QS2 actif
        (``require_vitals`` hors Paisible) : arrêt ``blocked`` motif ``vitals_unknown``, sous un menu après la
        dernière lecture en vue de jeu récente. ``close`` n'est jamais retenu (rendre la vue de jeu reste permis)."""
        if name == "close":
            return
        engine = self._engine()
        limits = getattr(self.env, "survival", None) or getattr(engine, "survival", None) or DEFAULT_SURVIVAL
        # QS2 : mémoire de la dernière lecture en vue de jeu, partagée par la session (attachée au moteur).
        required = getattr(limits, "requires_vitals", False)
        memory = vitals_memory(engine if engine is not None else self) if required else None
        stop = survival_stop(getattr(engine, "latest", None), limits, memory)
        if stop is not None:
            extra = {key: stop[key] for key in ("source", "age_seconds", "unknown") if key in stop}
            raise _Stop("blocked", stop["reason"], step=name, vitals=stop["vitals"], survival=stop["limits"], **extra)

    # -- choix : le modèle local tranche les sortes qualifiées (pas borné, sans entrée) ----------------------------

    def _night(self, seconds):
        """Moment de choix « dormir ou continuer » pour une tâche de ``seconds`` s, sauf s'il est déjà tranché."""
        if self.decisions["sleep"] is not None:
            return
        day = self.env.day()
        choice = night_choice(day, seconds)
        if choice is not None:
            mode = getattr(self.env, "day_mode", None)
            known = mode() if callable(mode) else "inconnu"
            server = known == "serveur"
            if self.night in ("sleep", "continue"):
                # Réponse du joueur gardée par la mission : prime sur le code et le modèle, aucun appel au modèle.
                self._apply(choice, self.night, "Préférence de nuit de la mission.",
                            "player" if self.night == "sleep" else "mission_preference", 0.0)
                return
            if server or self.night == "ask":
                # Serveur : le sommeil dépend des autres joueurs, la nuit se règle avec le joueur. Ni le code ni le
                # modèle local ne tranchent ; arrêt avant toute entrée, la manageuse demande au joueur.
                raise _Stop("blocked", "night_player_decision", choices=[choice], mode=known,
                            day=day.to_dict(), day_origin=day.origin,
                            context={"duree_tache_secondes": round(seconds)},
                            detail=("Serveur : dormir ou continuer se décide avec le joueur (les autres joueurs "
                                    "comptent)." if server else "Le joueur a demandé à être consulté pour la nuit.")
                            + " Demander au joueur, poser sa réponse par mission_plan (night: sleep ou continue), "
                              "puis relancer le but : la relance ne repose pas la question.")
            raise _Stop("blocked", "choice_unqualified", choices=[choice],
                        context={"duree_tache_secondes": round(seconds)})

    def _planning(self, build):
        """Planifie par ``build`` ; un moment de choix devient la phase ``choose`` si le décideur sait le trancher,
        sinon le but est refusé ``choice_unqualified`` avec la raison (``choice_basis``)."""
        try:
            build()
        except _Stop as stop:
            if stop.reason != "choice_unqualified":
                raise
            self.choice_context = stop.evidence.pop("context", {})
            choices = stop.evidence["choices"]
            basis = self._undecidable(choices)
            if basis is None and len(self.choice_log) + 1 > MAX_CHOICES:
                basis = {"choice_basis": "too_many_choices", "max_choices": MAX_CHOICES}
            if basis is not None:
                stop.evidence.update(basis)
                raise stop from None
            # Un seul choix à la fois : le dernier de la nomenclature, le plus proche du produit final ; sa décision
            # peut rendre les autres sans objet (étape qui disparaît), la replanification les repose ou les écarte.
            self.pending, self.replan, self.phase = [choices[-1]], build, "choose"

    def _forced(self, choice):
        """Option que le code impose sans interroger le modèle, ``(option, motif)``, ou ``None``. Sommeil : la session
        n'autorise aucun lit (``config.bed`` absent) : ``sleep`` ne pourrait jamais s'exécuter, on continue."""
        if choice["kind"] == "sleep_or_continue" and getattr(self.env.config, "bed", None) is None:
            return "continue", "Aucun lit autorisé dans la configuration de la session : le sommeil est exclu."
        options = option_ids(choice)
        if len(options) == 1:
            return options[0], "Une seule option distincte : aucun choix à faire."
        return None

    def _undecidable(self, choices):
        """``None`` si tous les choix peuvent être tranchés (par le code ou par le modèle), sinon la preuve du refus."""
        if self.chooser is None:
            return {"choice_basis": "no_local_agent"}
        needed = {choice["kind"] for choice in choices if self._forced(choice) is None}
        if not needed:
            return None
        kinds, why = self.chooser.qualified()
        if why is not None:
            return {"choice_basis": why, "qualified_kinds": []}
        missing = sorted(needed - set(kinds))
        if missing:
            return {"choice_basis": "kind_not_qualified", "unqualified_kinds": missing, "qualified_kinds": list(kinds)}
        return None

    def _choose(self):
        """Un choix par pas : la décision, puis (le dernier tranché) la planification refaite avec les options."""
        self._resolve(self.pending[0])
        self.pending.pop(0)
        if not self.pending:
            build, self.replan = self.replan, None
            self._planning(build)
            if self.phase != "choose" and self.refresh:
                self.refresh_to, self.phase = self.phase, "refresh"  # le plan est prêt : lecture neuve d'abord

    def _refresh(self):
        """Après un appel au modèle (sans lecture du jeu pendant plusieurs secondes), repart d'une **lecture neuve**
        avant la première entrée (invariant 1 d'AGENTS.md). Coffre source ouvert : s'il est toujours identifié à
        l'écran, l'inventaire est relu et le but replanifié sur cette lecture ; sinon la mémoire du menu a expiré
        (``max_open_gap`` : le coffre ouvert n'est plus identifié, donc ``transfer_exact`` n'est plus offert) et le
        coffre est fermé puis rouvert (nouvelle visée), jamais deviné. Établi ou four ouvert : lecture seule."""
        self.refresh, target = False, self.refresh_to
        observation = self.read(self.env.observe)
        if target != "take":
            self.phase = target
            return
        screen = observation.reading.screen
        if screen != "jeu" and observation.menu_kind == "chest" and observation.open_chest == self.goal.source:
            inventory = self.read(self.env.inventory)
            self.source_inv = inventory
            if isinstance(self.goal, CraftGoal):
                self._plan_craft(inventory)
            else:
                self._plan_smelt(inventory)
            return
        if screen != "jeu":
            if observation.menu_kind != "chest" or getattr(observation, "cursor_empty", False) is not True:
                raise _Stop("blocked", "unexpected_screen", screen=screen, menu=observation.menu_kind)
            self.steps.append({"n": self.actions, "name": "reopen_source", "reason": "open_chest_unidentified"})
            self.act("close", {})
        self.phase = "open_source"

    def _check_stop(self):
        check = getattr(self.env, "check_stop", None)
        if check is not None:
            check()  # ``Stopped`` : le pas est interrompu, rien n'est appliqué

    def _context(self, choice):
        if choice["kind"] == "sleep_or_continue":
            return dict(self.choice_context)
        stock = sorted(self.stock_seen.items(), key=lambda entry: (-entry[1], entry[0]))[:CHOICE_CONTEXT_ITEMS]
        return {"stock": dict(sorted(stock)), **self.choice_context}

    def _resolve(self, choice):
        kind, forced = choice["kind"], self._forced(choice)
        if forced is not None:
            option, reason = forced
            self._apply(choice, option, reason, "code", 0.0)
            return
        self._check_stop()
        left = self.max_seconds - (self.env.now() - self.started)
        if left <= 0:
            raise _Stop("blocked", "wall_budget_exhausted", max_seconds=self.max_seconds)
        timeout = min(self.chooser.timeout(), left)
        began = self.env.now()
        outcome = self.chooser.choose(choice, self.objective, self._context(choice), timeout)
        self.refresh = True
        seconds = round(self.env.now() - began, 3)
        outcome = outcome if isinstance(outcome, dict) else {}
        option = outcome.get("option")
        if outcome.get("kind") == "choice" and isinstance(option, str) and option in option_ids(choice):
            self._check_stop()
            self._apply(choice, option, str(outcome.get("reason", "")), "local_model", seconds)
            return
        failure = {"kind": kind, "code": outcome.get("code") if outcome.get("kind") == "no_choice"
                   else "invalid_response", "reason": str(outcome.get("reason") or "Résultat de choix illisible."),
                   "seconds": seconds}
        self.steps.append({"n": self.actions, "name": "choice", "kind": kind, "option": None, "by": "local_model",
                           "code": failure["code"], "seconds": seconds})
        self._check_stop()
        raise _Stop("blocked", "choice_unqualified", choices=list(self.pending), choice_basis="no_choice",
                    choice_failure=failure)

    def _apply(self, choice, option, reason, by, seconds):
        """Applique l'option (déjà revalidée) : la décision contraint la replanification ; ``sleep`` arrête le but."""
        kind = choice["kind"]
        entry = {"kind": kind, "option": option, "reason": reason, "by": by, "seconds": seconds}
        self.steps.append({"n": self.actions, "name": "choice", **entry})
        self.choice_log.append(entry)
        if kind == "variant":
            self.decisions["variants"][(choice["recipe"], choice["item"], tuple(choice["options"]))] = option
        elif kind == "fuel":
            self.decisions["fuel"] = option
        else:
            self.decisions["sleep"] = option
            if option == "sleep":
                raise _Stop("blocked", "sleep_chosen", choices=[choice], choice=entry,
                            detail="Le sommeil n'est pas encore livré dans une sous-mission : la manageuse fait dormir "
                                   "puis relance le but.")

    # -- ouverture d'une station -------------------------------------------------------------------

    def station(self, block, kind):
        """Un pas vers l'ouverture de ``block`` (``kind`` : ``chest``, ``crafting_table`` ou ``furnace``) : rend
        ``True`` quand le menu attendu est ouvert (preuve du moteur), sinon ``False`` après un pas (navigation, visée
        ou ouverture). Un menu autre ou un bloc hors de portée sans capacité pour s'en approcher arrête le but."""
        env, observation = self.env, self.read(self.env.observe)
        menu = MENU_OF[kind]
        if observation.reading.screen != "jeu":
            opened = (observation.open_chest == block) if kind == "chest" else (env.opened == (kind, tuple(block)))
            if observation.menu_kind == menu and opened:
                return True
            raise _Stop("blocked", "unexpected_screen", screen=observation.reading.screen,
                        menu=observation.menu_kind, expected=kind)
        reading = observation.reading
        aimed = observation.target_type == kind and reading.target is not None and tuple(reading.target) == tuple(block)
        if aimed and near(reading, block):
            self.act("open", {})
            return True
        terrain = getattr(env, "terrain", None)
        hidden = terrain is not None and not visible(terrain, reading.position, block)
        if (not near(reading, block) or hidden) and self._walk_offered():
            # Hors de portée, ou à portée mais la carte montre un bloc plein entre l'œil et la station : approcher.
            self._approach(reading, block, kind)
            return False
        name = "target" if near(reading, block) else "navigate"
        try:
            self.act(name, {"target": list(block)})
        except _Stop as stop:
            if (name == "target" and stop.status == "blocked" and terrain is not None and self._walk_offered()
                    and not visible(terrain, reading.position, block)):
                # Visée refusée et la carte, complétée par ce refus, montre un bloc plein devant la station.
                self._approach(reading, block, kind)
                return False
            if stop.status == "blocked" and stop.reason not in ("stopped", "focus_lost"):
                raise _Stop("blocked", "not_in_position", station=kind, needed=name, **stop.evidence) from stop
            raise
        return False

    def _walk_offered(self):
        offered = getattr(self.env, "walk_offered", None)
        return bool(offered is not None and offered())

    def _approach(self, reading, block, kind):
        """Hors de portée, sur un backend qui offre ``walk_segment`` (N3 du déplacement) : un pas vers une colonne à
        portée de la station. Avec la carte du terrain : itinéraire (``route.next_move``), tronçon en ligne droite ou
        marche (montée d'un bloc, descente bornée) si le backend offre ``step_segment`` ; sans carte : ligne droite
        (``approach_column``). Deux pas confirmés de suite sans avance (un seul sans carte) arrêtent le but
        ``path_blocked``.

        Repli borné (lot A) : chaque pas sans avance ou écarté de l'arrivée prévue (position lue à plus de
        ``APPROACH_DEVIATION`` bloc du centre de la colonne visée) est un écart ; l'itinéraire suivant repart toujours
        de la position lue, sur la carte complétée. Au-delà de ``MAX_APPROACH_SETBACKS`` écarts ou de
        ``MAX_APPROACH_MOVES`` pas pour la même station, ``path_blocked`` avec la dernière position lue. Le compte
        repart à zéro pour une autre station, ou quand une autre action qu'une visée ou un pas (ouverture, transfert…)
        a eu lieu depuis le dernier pas."""
        start = reading.position
        terrain = getattr(self.env, "terrain", None)
        tally = getattr(self, "_approach_tally", None)
        if tally is None or tally["block"] != tuple(block) or any(
                step.get("n", 0) > tally["actions"] and step.get("name") not in APPROACH_STEPS for step in self.steps):
            tally = {"block": tuple(block), "moves": 0, "setbacks": 0, "actions": self.actions}
        self._approach_tally = tally
        if tally["moves"] >= MAX_APPROACH_MOVES:
            raise _Stop("blocked", "path_blocked", station=kind, position_reached=list(start),
                        approach_moves=tally["moves"], approach_setbacks=tally["setbacks"])
        name = "walk_segment"
        try:
            if terrain is None:
                args = {"to": list(approach_column(start, block))}
            else:  # carte du terrain : itinéraire qui évite trous, obstacles et dangers connus (DP2), marches
                zone = getattr(self.env.config, "zone", None)
                contains = None if zone is None else (lambda point: zone.contains(point, WALK_ZONE_MARGIN))
                steps = getattr(self.env, "step_offered", None)
                move = self.trip.next(start, block, contains=contains, steps=bool(steps is not None and steps()))
                if move is None:  # regard ou pas dans l'eau : la position est relue au tour suivant
                    return
                name, to = move
                args = {"to": to}
        except Uncertain as error:
            raise _Stop("blocked", "not_in_position", station=kind, needed=name, detail=str(error)) from error
        tally["moves"] += 1
        try:
            self.act(name, args)
        except _Stop as stop:
            if stop.status == "blocked" and stop.reason not in ("stopped", "focus_lost"):
                raise _Stop("blocked", "not_in_position", station=kind, needed=name, **stop.evidence) from stop
            raise
        tally["actions"] = self.actions
        after = self.read(self.env.observe).reading.position
        planned = args["to"]
        goal_x, goal_z = (planned[0], planned[1]) if len(planned) == 2 else (planned[0], planned[2])
        deviated = math.hypot(after[0] - (goal_x + 0.5), after[2] - (goal_z + 0.5)) > APPROACH_DEVIATION
        progressed = math.hypot(after[0] - start[0], after[2] - start[2]) >= MIN_APPROACH_PROGRESS
        if not progressed or deviated:
            tally["setbacks"] += 1
            if terrain is not None and tally["setbacks"] > MAX_APPROACH_SETBACKS:
                raise _Stop("blocked", "path_blocked", station=kind, position_reached=list(after),
                            approach_moves=tally["moves"], approach_setbacks=tally["setbacks"])
        if progressed:
            self.stalled = 0
            return
        # Sans avance : un obstacle appris par la carte peut ouvrir un autre itinéraire ; deux fois de suite, arrêt.
        self.stalled += 1
        if terrain is None or self.stalled >= MAX_STALLED_SEGMENTS:
            raise _Stop("blocked", "path_blocked", station=kind, position_reached=list(after))

    # -- phases : ``craft`` ------------------------------------------------------------------------

    def _start(self):
        goal = self.goal
        self.steps.append({"n": 0, "name": "goal", "kind": type(goal).__name__})
        if isinstance(goal, SmeltGoal) and goal.resume is not None:
            self._resume_plan()
            first = "open_furnace"
        elif isinstance(goal, CraftGoal):
            first = "open_source" if goal.source is not None else "open_table"
        else:
            first = "open_source"
        self.phase = first
        observation = self.read(self.env.observe)
        if observation.reading.screen == "jeu":
            self.phase = self._after_start(first)
            return
        # Menu resté ouvert (arrêt d'urgence, essai précédent) : fermé par le moteur, jamais deviné.
        menu = observation.menu_kind
        if menu not in LEFTOVER_MENUS:
            raise _Stop("blocked", "unexpected_screen", screen=observation.reading.screen, menu=menu)
        if getattr(observation, "cursor_empty", False) is not True:
            raise _Stop("blocked", "carried_stack", menu=menu)
        self.steps.append({"n": self.actions, "name": "leftover_menu", "menu": menu})
        self.after_leftover, self.phase = first, "close_leftover_menu"

    def _close_leftover_menu(self):
        """Un seul ``close`` (même circuit de validation) ; sa preuve est le retour à la vue de jeu. Un échec de preuve
        arrête le but (``uncertain``), sans seconde tentative."""
        self.act("close", {})
        self.phase = self._after_start(self.after_leftover)

    def _needs_day_sync(self):
        """Lecture de l'heure au démarrage : seulement en solo (pause qui arrête le temps), heure inconnue, et si l'env
        sait la lire (``sync_day``). Jamais si l'heure est déjà connue (``wake``, ``level_dat``, ``restored``)."""
        if not callable(getattr(self.env, "sync_day", None)):
            return False
        mode = getattr(self.env, "day_mode", None)
        if not callable(mode) or mode() != "solo":
            return False
        day = self.env.day()
        return day is None or not getattr(day, "known", False)

    def _after_start(self, first):
        """Phase après la vue de jeu atteinte au démarrage : ``day_sync`` si l'heure doit être lue, sinon ``first``."""
        if self._needs_day_sync():
            self.after_sync = first
            return "day_sync"
        return first

    def _day_sync(self):
        """Un pas borné, vue de jeu (jamais menu ouvert) : Échap, lecture de ``level.dat`` écrit par la pause, sortie de
        pause (``ScreenGoalEnv.sync_day``). ``synced`` : la nuit est évaluée avec l'heure exacte ; ``refused`` ou
        ``failed`` sans pause ouverte : le but continue sans heure (``day_unknown`` dans la preuve) ; pause peut-être
        restée ouverte (``paused`` vrai ou ``None``) : arrêt ``pause_left_open``, aucune autre entrée."""
        self._check_stop()
        self.actions += 1
        result = self.env.sync_day()
        status, code = getattr(result, "status", ""), getattr(result, "code", "")
        paused = getattr(result, "paused", False)
        estimate = getattr(result, "estimate", None)
        entry = {"n": self.actions, "name": "day_sync", "status": status, "code": code, "paused": paused,
                 "day": estimate.to_dict() if hasattr(estimate, "to_dict") else None}
        self.steps.append(entry)
        if paused is not False:
            raise _Stop("blocked", "pause_left_open", step="day_sync", sync_status=status, sync_code=code,
                        paused=paused, reason_detail=str(getattr(result, "reason", "")))
        if status != "synced":
            self.day_unknown = {"status": status, "code": code, "reason": str(getattr(result, "reason", ""))}
            self.notes.append(f"day_unknown:{code}")
        self.phase = self.after_sync

    def _resume_plan(self):
        """Reprise d'une cuisson mémorisée : le four est relu ouvert (``smelt_status``), jamais récupéré à l'aveugle."""
        snapshot = self.resume
        if not isinstance(snapshot, dict):
            raise _Stop("blocked", "no_job_to_resume", resume=self.goal.resume)
        try:
            count, collected = int(snapshot["count"]), int(snapshot.get("collected", 0))
            self.plan = SmeltPlan(str(snapshot["item"]), str(snapshot["product"]), count, str(snapshot["fuel"]),
                                  int(snapshot["fuel_loaded"]), (), int(snapshot["cooking_ticks"]),
                                  float(snapshot["duration"]), f"reprise de {self.goal.resume}")
        except (KeyError, TypeError, ValueError) as error:
            raise _Stop("blocked", "no_job_to_resume", resume=self.goal.resume, detail=str(error)) from error
        if collected >= count:
            raise _Stop("blocked", "nothing_to_resume", resume=self.goal.resume, collected=collected)
        try:
            self.env.restore_job(snapshot)
        except Uncertain as error:
            raise _Stop("blocked", "job_not_restorable", resume=self.goal.resume, detail=str(error)) from error
        self.steps.append({"n": self.actions, "name": "resume", "resume": self.goal.resume, "count": count,
                           "product": self.plan.product})

    def _open_source(self):
        if self.station(self.goal.source, "chest"):
            self.phase = "inspect_source"

    def _inspect_source(self):
        inventory = self.read(self.env.inventory)
        self.source_inv = inventory
        if self.player_before is None:
            self.player_before = inventory.counts("player")
        if isinstance(self.goal, CraftGoal):
            self._plan_craft(inventory)
        else:
            self._plan_smelt(inventory)

    def _plan_craft(self, inventory):
        self.stock_seen = Counter(inventory.counts("player")) + inventory.counts("container")
        self._planning(lambda: self._build_craft(inventory))

    def _build_craft(self, inventory):
        goal = self.goal
        self.plan = plan_craft(self.env.book, goal, inventory, inventory, self.env.version,
                              getattr(self.env, "stacks", None), self.decisions["variants"])
        self._night(self.plan.seconds)
        self.queue = list(self.plan.takes)
        self.steps.append({"n": self.actions, "name": "plan", "takes": [list(t) for t in self.plan.takes],
                           "crafts": [list(c[:3]) for c in self.plan.crafts]})
        self.phase = "take"

    def _take(self):
        if not self.queue:
            nothing_to_craft = isinstance(self.goal, CraftGoal) and not self.plan.crafts
            self.phase = "verify_source" if nothing_to_craft else "close_source"
            return
        item, count = self.queue.pop(0)
        self.act("transfer_exact", {"direction": "take", "item": item, "quantity": count})

    def _verify_source(self):
        """Rien à fabriquer : le but se vérifie sur l'inventaire lu après les prises (menu de la source)."""
        inventory = self.read(self.env.inventory)
        self._conclude_craft(inventory, "close_source_end")

    def _close_source(self):
        self.act("close", {})
        self.phase = "open_table" if isinstance(self.goal, CraftGoal) else "open_furnace"

    def _close_source_end(self):
        self.act("close", {})
        raise self._success()

    def _open_table(self):
        if self.station(self.goal.table, "crafting_table"):
            self.phase = "inspect_table"

    def _inspect_table(self):
        inventory = self.read(self.env.inventory)
        if self.player_before is None:  # sans source : le stock se lit dans le menu de l'établi
            self.player_before = inventory.counts("player")
            self._plan_craft_without_source(inventory)
            return
        self.queue = list(self.plan.crafts)
        self.phase = "craft"

    def _plan_craft_without_source(self, inventory):
        self.stock_seen = Counter(inventory.counts("player"))
        self._planning(lambda: self._build_craft_without_source(inventory))

    def _build_craft_without_source(self, inventory):
        self.plan = plan_craft(self.env.book, self.goal, inventory, None, self.env.version,
                              getattr(self.env, "stacks", None), self.decisions["variants"])
        self._night(self.plan.seconds)
        self.queue = list(self.plan.crafts)
        self.steps.append({"n": self.actions, "name": "plan", "takes": [],
                           "crafts": [list(c[:3]) for c in self.plan.crafts]})
        self.phase = "craft"

    def _craft(self):
        if not self.queue:
            self.phase = "verify_table"
            return
        item, times, recipe, prefer = self.queue.pop(0)
        self.act("craft", {"item": item, "times": times, "recipe": recipe, "prefer": list(prefer)})

    def _verify_table(self):
        inventory = self.read(self.env.inventory)
        self._conclude_craft(inventory, "close_table")

    def _conclude_craft(self, inventory, close):
        self.final_count = inventory.counts("player")[self.goal.item]
        self.phase = close

    def _close_table(self):
        self.act("close", {})
        raise self._success()

    def _success(self):
        goal = self.goal
        if isinstance(goal, CraftGoal):
            after = self.final_count
            gained = Counter({goal.item: max(0, after - self.player_before[goal.item])})
            if after < goal.quantity:
                return _Stop("blocked", "quantity_not_reached", produced=_items(gained), have=after,
                             wanted=goal.quantity)
            return _Stop("succeeded", "goal_reached", produced=_items(gained), have=after)
        produced = Counter({self.plan.product: self.collected}) if self.collected else Counter()
        if self.smelt_anomaly is not None:
            return _Stop("blocked", f"smelt_incomplete:{self.smelt_anomaly}", produced=_items(produced))
        return _Stop("succeeded", "goal_reached", produced=_items(produced), deposited=self.deposited)

    # -- phases : ``smelt`` ------------------------------------------------------------------------

    def _plan_smelt(self, inventory):
        self.stock_seen = Counter(inventory.counts("player")) + inventory.counts("container")
        self._planning(lambda: self._build_smelt(inventory))

    def _build_smelt(self, inventory):
        self.plan = plan_smelt(self.env.book, self.goal, inventory, inventory, self.env.version,
                              getattr(self.env, "stacks", None), self.decisions["fuel"])
        if self.plan.note and self.plan.note not in self.notes:
            self.notes.append(self.plan.note)
        self._night(self.plan.duration + 60.0)
        self.queue = list(self.plan.takes)
        self.steps.append({"n": self.actions, "name": "plan", "item": self.plan.item, "count": self.plan.count,
                           "fuel": self.plan.fuel, "fuel_count": self.plan.fuel_count, "duration": self.plan.duration,
                           "takes": [list(t) for t in self.plan.takes]})
        self.phase = "take"

    def _open_furnace(self):
        if self.station(self.goal.furnace, "furnace"):
            self.phase = "smelt_read" if self.goal.resume is not None else "start_smelt"

    def _start_smelt(self):
        plan = self.plan
        outcome = self.act("smelt", {"item": plan.item, "quantity": plan.count, "fuel": plan.fuel})
        data = (outcome.data.get("batch") or {}).get("data") or {}
        self.remaining = float(data.get("deadline_in_seconds") or plan.duration)
        self.phase = "smelt_wait"

    def _smelt_wait(self):
        seconds = min(self.poll, max(1.0, self.remaining + 0.5))
        self.waits += 1
        self.steps.append({"n": self.actions, "name": "wait", "seconds": round(seconds, 3)})
        self.env.wait(seconds)
        self.phase = "smelt_read"

    def _smelt_read(self):
        outcome = self.read(lambda: self.env.query("smelt_status"))
        batch = outcome.data
        phase = batch.get("status")
        state = (batch.get("data") or {}).get("state") or {}
        self.steps.append({"n": self.actions, "name": "smelt_status", "phase": phase,
                           "reason": batch.get("reason") or outcome.reason})
        if outcome.status != "info":
            raise _Stop("blocked", "status_refused", engine_reason=outcome.reason)
        if phase == "refused":
            raise _Stop("blocked", batch.get("reason") or "no_job", state=state)
        if phase in (None, "unreadable", "unresolved"):
            self.furnace_reads += 1
            if self.furnace_reads >= STATUS_RETRIES:
                raise _Stop("uncertain", "furnace_unreadable", detail=outcome.reason or batch.get("reason"),
                            state=state)
            self.phase = "smelt_wait"
            self.remaining = 1.0
            return
        self.furnace_reads = 0
        if phase == "cooking":
            self.remaining = float(state.get("remaining_seconds") or 0.0)
            self.phase = "smelt_wait"
        elif phase in ("complete", "late"):
            if phase == "late":
                self.smelt_anomaly = state.get("reason") or "late"
            self.phase = "collect"
        elif phase == "modified":
            raise _Stop("blocked", "furnace_modified", state=state)
        else:
            raise _Stop("blocked", f"smelt_unexpected:{phase}", state=state)

    def _collect(self):
        outcome = self.act("collect", {})
        batch = outcome.data.get("batch") or {}
        data = batch.get("data") or {}
        self.collected = int(data.get("collected") or 0)
        self.smelt_anomaly = (data.get("anomaly") or batch.get("reason") or "partial") \
            if batch.get("status") == "partial" else None
        if self.goal.destination == "player":
            self.phase = "close_furnace_end"
        else:
            self.phase = "close_furnace"

    def _close_furnace_end(self):
        self.act("close", {})
        raise self._success()

    def _close_furnace(self):
        self.act("close", {})
        self.phase = "open_destination"

    def _open_destination(self):
        if self.station(self.goal.destination, "chest"):
            self.phase = "inspect_destination"

    def _inspect_destination(self):
        inventory = self.read(self.env.inventory)
        product = self.plan.product
        stacks = inventory.stacks("player", product)
        target = self.collected
        picked = subset_sum(stacks, target) if target else ()
        if picked is None:
            self.deposited = {"item": product, "moved": 0, "reason": "destination_not_exact"}
            self.queue = []
            self.phase = "close_destination"
            self.smelt_anomaly = self.smelt_anomaly or "deposit_not_exact"
            return
        if len(picked) > inventory.free_slots("container") and not inventory.stacks("container", product):
            raise _Stop("blocked", "room_insufficient", destination=True, produced=_items(Counter({product: target})))
        self.queue = [(product, count) for count in picked]
        self.deposited = {"item": product, "moved": sum(picked)}
        self.phase = "deposit"

    def _deposit(self):
        if not self.queue:
            self.phase = "close_destination"
            return
        item, count = self.queue.pop(0)
        self.act("transfer_exact", {"direction": "deposit", "item": item, "quantity": count})

    def _close_destination(self):
        self.act("close", {})
        raise self._success()


class FindRun(GoalRun):
    """Machine à états d'un but ``find`` (lot B du déplacement, ``explore``) : chercher une ressource sur un terrain
    inconnu. Phases : ``start``, ``scan`` (un balayage du regard sur place, capacité interne ``scan_area``) et
    ``explore`` (un pas ``walk_segment`` ou ``step_segment`` vers une colonne de frontière, ``route.next_move`` avec
    ``arrive``). Chaque ``advance()`` fait **un seul pas borné** ; tous les pas passent par ``env.propose`` (moteur,
    mêmes gardes que les autres buts : zone, nuit, arrêt, focus) ; jamais de renvoi.

    Seules les cases sondées **pendant la recherche** prouvent un candidat (la carte d'avant sert seulement à
    planifier). Compte rendu : ``succeeded`` / ``found`` (``evidence.found`` : ``block``, ``id``, ``distance``,
    ``accessible``, ``fluid`` ; ``evidence.candidates``) ou ``blocked`` / ``not_found`` (``evidence.not_found.stop`` :
    ``radius_exhausted``, ``budget_exhausted`` ou ``no_route``) ; la couverture (``evidence.coverage``) est toujours
    rendue. Aucun menu n'est ouvert ni fermé ; le monde n'est pas modifié."""

    def __init__(self, goal, env, *, max_actions=DEFAULT_MAX_ACTIONS, max_seconds=DEFAULT_MAX_SECONDS, poll=ASYNC_POLL,
                 **_ignored):
        super().__init__(goal, env, max_actions=max_actions, max_seconds=max_seconds, poll=poll)
        self.budget = min(float(goal.seconds), float(max_seconds))  # budget de la recherche (s)
        self.center = None  # (x, z) des pieds au départ : centre du rayon
        self.position = None
        self.matcher = None
        self.fresh = set()  # cases observées pendant la recherche
        self.fresh_fluids = {}  # fluides visés lus pendant la recherche : {case: identifiant}
        self.seen = set()  # colonnes traversées ou touchées par un rayon (ou parcourues) pendant la recherche
        self.scans = self.looks = self.moves = 0
        self.tried = set()  # colonnes de frontière abandonnées (sans route, refusées, sans avance)
        self.target = None  # ((x, z), pieds) : colonne de frontière visée
        self.stuck = set()  # (colonne de départ, pas) sans avance : la carte n'apprend pas toujours ce qui arrête
        self.leg_moves = 0
        self.refusals = []

    # -- environnement --------------------------------------------------------------------------------------------

    def _backend(self, name):
        """Attribut de l'environnement, sinon de son backend (``ScreenGoalEnv.control``) : ``block_tags``,
        ``fluid_hits``, ``last_scan``. ``None`` s'il n'existe pas."""
        value = getattr(self.env, name, None)
        if value is None:
            value = getattr(getattr(self.env, "control", None), name, None)
        return value

    def _scan_offered(self):
        offered = getattr(self.env, "scan_offered", None)
        if callable(offered):
            return bool(offered())
        engine = getattr(self.env, "engine", None)
        if engine is not None and callable(getattr(engine, "permits", None)):
            return bool(engine.permits("scan_area", internal=True))
        return True  # sans moyen de le savoir : le moteur refusera lui-même, sans entrée

    def _offered(self, name):
        offered = getattr(self.env, name, None)
        return bool(offered is not None and offered())

    def _zone(self):
        return getattr(self.env.config, "zone", None)

    def _left(self):
        return self.budget - (self.env.now() - self.started)

    def time_left(self):
        return min(super().time_left(), self._left())

    def _snapshot(self):
        terrain = self.env.terrain
        fluids = self._backend("fluid_hits")
        return dict(terrain.cells), dict(fluids) if isinstance(fluids, dict) else {}

    def _absorb(self, snapshot):
        """Cases et fluides observés depuis ``snapshot`` : ils deviennent preuves de la recherche et colonnes vues."""
        cells, fluids = snapshot
        keys = changed_keys(cells, self.env.terrain.cells)
        self.fresh |= keys
        self.seen |= {(key[0], key[2]) for key in keys}
        now = self._backend("fluid_hits")
        if isinstance(now, dict):
            for key, entry in now.items():
                if fluids.get(key) is not entry and isinstance(entry, dict):
                    self.fresh_fluids[tuple(key)] = entry.get("id")
                    self.seen.add((key[0], key[2]))

    def _game_position(self):
        observation = self.read(self.env.observe)
        reading = observation.reading
        if reading.screen != "jeu":
            raise _Stop("blocked", "unexpected_screen", screen=reading.screen,
                        menu=getattr(observation, "menu_kind", None))
        if reading.position is None:
            raise _Stop("blocked", "observation_unavailable", detail="Position illisible.")
        self.position = tuple(reading.position)
        return self.position

    # -- compte rendu ----------------------------------------------------------------------------------------------

    def _not_found(self, stop, **detail):
        raise _Stop("blocked", "not_found", not_found={"stop": stop, **detail})

    def _check_found(self, position):
        found = candidates(self.env.terrain, self.fresh, self.matcher, self.center, self.goal.radius, position,
                           zone=self._zone(), fluids=self.fresh_fluids)
        if found:
            raise _Stop("succeeded", "found", found=dict(found[0]), candidates=found[:MAX_REPORTED_CANDIDATES])

    def _coverage(self):
        return coverage(self.seen, self.center, self.goal.radius, self._zone())

    def _evidence(self):
        goal = self.goal
        evidence = {"resource": goal.resource.to_dict(), "radius": goal.radius,
                    "radius_requested": goal.requested_radius, "radius_clamped": goal.radius_clamped,
                    "seconds_budget": self.budget, "scans": self.scans, "looks": self.looks, "moves": self.moves}
        if self.center is not None:
            evidence["center"] = [round(self.center[0], 3), round(self.center[1], 3)]
            evidence["coverage"] = self._coverage()
        if self.matcher is not None:
            evidence["matched_by"] = sorted(self.matcher.sources) or (
                ["identifier"] if goal.resource.kind == "block" else [])
        if goal.resource.fluids:
            # La ligne « Targeted Fluid » n'est lue que lorsqu'elle est à l'écran : son absence ne prouve rien.
            evidence["fluid_absence_proven"] = False
        if self.refusals:
            evidence["move_refusals"] = list(self.refusals)
        return evidence

    def _finish(self, stop):
        for name, value in self._evidence().items():
            stop.evidence.setdefault(name, value)
        return super()._finish(stop)

    def _close_on_block(self, stop, key="close_on_block", cancelled=False):
        """Aucun menu n'est ouvert par ce but : rien à fermer."""
        return stop

    def abort(self, reason, status="blocked", *, close_menu=False, **evidence):
        return super().abort(reason, status, close_menu=False, **evidence)

    def _budget(self):
        if self.actions >= self.max_actions:
            self._not_found("budget_exhausted", budget="actions", max_actions=self.max_actions)
        if self.env.now() - self.started > self.max_seconds:
            self._not_found("budget_exhausted", budget="wall", max_seconds=self.max_seconds)

    # -- phases -----------------------------------------------------------------------------------------------------

    def _start(self):
        goal, env = self.goal, self.env
        self.steps.append({"n": 0, "name": "goal", "kind": type(goal).__name__, "resource": goal.resource.name})
        if getattr(env, "terrain", None) is None:
            raise _Stop("blocked", "terrain_unavailable", detail="Ce backend ne tient pas de carte du terrain.")
        x, _, z = self._game_position()
        self.center = (x, z)
        spec = goal.resource
        self.matcher = Matcher(spec, self._backend("block_tags"))
        if spec.kind == "tag" and not self.matcher.tags_available():
            raise _Stop("blocked", "tag_unavailable", tag=spec.name,
                        detail="Tags de blocs du client illisibles ou tag inconnu : aucun appariement deviné.")
        if spec.fluids and self._backend("fluid_hits") is None:
            raise _Stop("blocked", "fluid_unreadable",
                        detail="Ce backend ne lit pas le fluide visé de F3 : l'eau ne peut pas être reconnue.")
        if not self._scan_offered():
            raise _Stop("blocked", "scan_unavailable", detail="scan_area n'est pas offert par le moteur.")
        self.phase = "scan"

    def _scan(self):
        """Un balayage du regard sur place (``scan_area``), puis les candidats sondés pendant la recherche."""
        band = self.goal.resource.band
        planned = len(scan_plan(0.0, DEFAULT_YAW_STEP, band))
        if self._left() < scan_seconds(planned):
            self._not_found("budget_exhausted", budget="seconds", detail="Plus assez de temps pour un balayage.")
        snapshot = self._snapshot()
        try:
            self.act("scan_area", {"step": DEFAULT_YAW_STEP, "band": band})
        finally:
            self._absorb(snapshot)
        self.scans += 1
        last = self._backend("last_scan")
        looks = last.get("looks") if isinstance(last, dict) else None
        self.looks += looks if type(looks) is int else planned
        self.steps[-1].update(looks=looks, cells=len(self.fresh), columns_seen=len(self.seen))
        self._check_found(self.position)
        self.phase = "explore"

    def _explore(self):
        """Un pas d'exploration vers la meilleure colonne de frontière (calcul sans entrée, puis un seul tronçon)."""
        env = self.env
        if self.moves >= MAX_FIND_MOVES:
            self._not_found("budget_exhausted", budget="moves", max_moves=MAX_FIND_MOVES)
        if self._left() < MOVE_SECONDS:
            self._not_found("budget_exhausted", budget="seconds")
        position = self._game_position()
        if self.target is not None and column_of(position) == self.target[0]:
            self.target = None
            self.phase = "scan"
            return
        if self.target is not None and self.leg_moves >= MAX_LEG_MOVES:
            self.tried.add(self.target[0])
            self.target = None
        if not self._offered("walk_offered"):
            self._not_found("no_route", detail="walk_segment n'est pas offert par le moteur.")
        covered = self._coverage()
        if covered["fraction"] >= COVERAGE_DONE:
            self._not_found("radius_exhausted")
        terrain, zone = env.terrain, self._zone()
        contains = None if zone is None else (lambda point: zone.contains(point, WALK_ZONE_MARGIN))
        options = ([(self.target[0], self.target[1], None)] if self.target is not None else
                   frontier_targets(terrain, position, self.center, self.goal.radius, self.seen, zone=zone,
                                    tried=self.tried))
        if not options:
            self._not_found("no_route" if covered["fraction"] < 1.0 else "radius_exhausted",
                            detail="Aucune colonne praticable connue au bord de l'inconnu dans le rayon.")
        move, failures, before = None, [], self._snapshot()
        for column, feet, _gain in options:
            try:
                move = self.trip.next(position, (column[0], feet, column[1]), contains=contains, reach=0.0,
                                      steps=self._offered("step_offered"),
                                      arrive=lambda point, c=column: column_of(point) == c)
                if move is None:  # regard ou entrée dans l'eau vers cette colonne : ce que le regard a vu compte
                    self.target, self.leg_moves = (column, feet), 0
                    self._absorb(before)
                    self._check_found(position)
                    return
            except Uncertain as error:
                self.tried.add(column)
                failures.append(str(error).split(":")[0])
                continue
            if (column_of(position), move[0], tuple(move[1])) in self.stuck:  # même pas, même arrêt : autre colonne
                self.tried.add(column)
                failures.append("no_progress")
                move = None
                continue
            if self.target is None or self.target[0] != column:
                self.target, self.leg_moves = (column, feet), 0
            break
        if move is None:
            if self.target is not None:  # la colonne visée n'a plus de route : une autre au pas suivant, sans entrée
                self.target = None
                return
            self._not_found("no_route", detail="Aucun itinéraire connu vers la frontière.", route_errors=failures)
        name, to = move
        column = self.target[0]
        snapshot = self._snapshot()
        self.moves += 1
        self.leg_moves += 1
        try:
            self.act(name, {"to": to})
        except _Stop as stop:
            self._absorb(snapshot)
            if stop.status == "blocked" and stop.reason not in ("stopped", "focus_lost"):
                # Pas refusé (nuit, zone, obstacle connu…) : cette colonne est abandonnée, sans entrée de plus.
                self.refusals.append({"column": list(column), "step": name, "reason": stop.reason,
                                      "engine_reason": stop.evidence.get("engine_reason")})
                self.tried.add(column)
                self.target = None
                if len(self.refusals) >= MAX_MOVE_REFUSALS:
                    self._not_found("no_route", detail="Pas d'exploration refusés par le moteur.")
                return
            raise
        self._absorb(snapshot)
        after = self._game_position()
        self._check_found(after)
        if column_of(after) == column:
            self.target, self.stalled = None, 0
            self.phase = "scan"
            return
        if math.hypot(after[0] - position[0], after[2] - position[2]) >= MIN_APPROACH_PROGRESS:
            self.stalled = 0
            return
        self.stuck.add((column_of(position), name, tuple(to)))
        self.stalled += 1
        if self.stalled >= MAX_STALLED_SEGMENTS:  # sans avance : la colonne est abandonnée, une autre sera choisie
            self.tried.add(column)
            self.target, self.stalled = None, 0


def announce_goal(goal, book, *, remaining_cook=None, choice_seconds=0.0):
    """Délai annoncé à la manageuse pour un but (calculé par le code, **sans aucune lecture du jeu**) : durée de
    cuisson de ``cook_duration`` (pire cas : 64 objets si la quantité n'est pas donnée) et borne du nombre de pas qui
    émettent des entrées, ``ACTION_SECONDS`` chacun, plus ``ANNOUNCE_OVERHEAD``. ``remaining_cook`` : cuisson qui reste
    (reprise). ``choice_seconds`` : marge pour les choix tranchés par le modèle local (0 sans décideur). Rend
    ``{"deadline_seconds", "next_poll_seconds", "actions_bound", "cook_seconds"}``, et ``choice_seconds``."""
    cook, actions = 0.0, 8
    if isinstance(goal, CraftGoal):
        try:
            bom = bill_of_materials(book, goal.item, goal.quantity, {})
            actions = 8 + len(bom.steps) + 2 * max(1, len(bom.raw))
        except (Uncertain, PlanTooLarge):
            actions = 8
    elif goal.resume is not None:
        cook, actions = max(0.0, float(remaining_cook or 0.0)), 10 + (0 if goal.destination == "player" else 6)
    else:
        recipes = book.smelting_of(goal.item) or book.smelting_for(goal.item)
        cooking = (recipes[0].cooking_time or DEFAULT_COOKING_TIME) if recipes else DEFAULT_COOKING_TIME
        per = recipes[0].result_count if recipes and book.smelting_for(goal.item) and not book.smelting_of(
            goal.item) else 1
        wanted = SMELT_MAX if goal.quantity is None else max(1, -(-goal.quantity // per))
        try:
            cook = cook_duration(min(wanted, SMELT_MAX), 1, cooking).seconds
        except (Uncertain, ValueError):
            cook = SMELT_MAX * cooking / 20
        actions = 18 + (0 if goal.destination == "player" else 6)
    actions += 1  # action réservée : fermeture du menu resté ouvert par un but bloqué (``close_on_block``)
    deadline = round(ANNOUNCE_OVERHEAD + ACTION_SECONDS * actions + cook + choice_seconds, 1)
    announce = {"deadline_seconds": deadline, "next_poll_seconds": round(min(30.0, max(2.0, deadline / 8)), 1),
                "actions_bound": actions, "cook_seconds": round(cook, 1)}
    if choice_seconds:
        announce["choice_seconds"] = round(choice_seconds, 1)
    return announce


def goal_budget(deadline_seconds):
    """Délai mural maximal du but (``max_seconds``) : deux fois le délai annoncé plus une minute, 2 h au plus."""
    return min(7200.0, 2 * float(deadline_seconds) + 60.0)


def run_goal(env, goal, *, max_actions=DEFAULT_MAX_ACTIONS, max_seconds=DEFAULT_MAX_SECONDS, poll=DEFAULT_POLL,
             chooser=None, objective="", night=None):
    """Déroule ``goal`` (dictionnaire de but) dans ``env`` (``GoalEnv`` : ``config``, ``book``, ``version``, ``opened``,
    ``observe``, ``propose``, ``query``, ``inventory``, ``day``, ``now``, ``wait``) et rend un ``GoalReport``. Un but
    invalide, ou des paramètres invalides, donnent un compte rendu ``blocked`` ``invalid_goal`` sans aucune lecture.

    ``loot_wreck`` (docs/eau-et-bateaux.md, D4) n'est accepté qu'ici : absent de ``GOAL_KINDS``, donc refusé par
    ``parse_goal`` à toute demande de la manageuse, tant que l'opérateur n'a pas accepté son format."""
    if isinstance(goal, dict) and goal.get("kind") == "loot_wreck":  # import tardif, sans cycle
        from .wreck_run import run_wreck_goal

        return run_wreck_goal(env, goal, max_seconds=max_seconds, poll=poll)
    try:
        parsed = parse_goal(goal, env.config)
        if isinstance(parsed, CollectDropsGoal):  # ramassage (docs/monde-ramasser.md) : import tardif, sans cycle
            from .collect_run import CollectRun

            run = CollectRun(parsed, env, max_actions=max_actions, max_seconds=max_seconds, poll=poll)
        elif isinstance(parsed, HarvestGoal):  # récolte (docs/monde-recolter.md) : import tardif, sans cycle
            from .harvest_run import runner

            run = runner(parsed)(parsed, env, max_seconds=max_seconds, poll=poll)
        elif isinstance(parsed, FindGoal):
            run = FindRun(parsed, env, max_actions=max_actions, max_seconds=max_seconds, poll=poll)
        elif type(parsed).__name__ == "PlaceBlocksGoal":  # plan de poses (docs/monde-poser.md)
            from .place_plan import PlacePlanRun

            run = PlacePlanRun(parsed, env, max_actions=max_actions, max_seconds=max_seconds, poll=poll)
        elif type(parsed).__name__ == "FishGoal":  # pêche (docs/eau-et-bateaux.md, C3)
            from .fish_run import MAX_FISH_ACTIONS, FishRun

            run = FishRun(parsed, env, max_actions=MAX_FISH_ACTIONS, max_seconds=max_seconds, poll=poll)
        elif type(parsed).__name__ == "MoveGoal":  # trajet (docs/eau-et-bateaux.md, A4)
            from .move_run import MAX_MOVE_ACTIONS, MoveRun

            run = MoveRun(parsed, env, max_actions=max(max_actions, MAX_MOVE_ACTIONS), max_seconds=max_seconds,
                          poll=poll)
        elif type(parsed).__name__ == "BucketGoal":  # seau (docs/eau-et-bateaux.md, C1)
            from .bucket_run import BucketRun

            run = BucketRun(parsed, env, max_actions=max_actions, max_seconds=max_seconds, poll=poll)
        else:
            run = GoalRun(parsed, env, max_actions=max_actions, max_seconds=max_seconds, poll=poll, chooser=chooser,
                          objective=objective, night=night)
    except Uncertain as error:
        return GoalReport("blocked", "invalid_goal", evidence={"detail": str(error)})
    return run.run()


__all__ = ["ACTION_SECONDS", "ASYNC_POLL", "AgentChoiceDecider", "CHOICE_ALLOWANCE", "CHOICE_TIMEOUT_CAP",
           "ConstrainedBook", "CraftGoal", "CraftPlan", "FindRun", "GOAL_KINDS", "GoalReport", "GoalRun", "Inventory",
           "Outcome",
           "SmeltGoal", "SmeltPlan", "agent_choice_decider", "announce_goal", "find_choices", "goal_budget",
           "NIGHT_PREFERENCES", "night_choice", "option_ids", "parse_goal", "pick_stacks", "plan_craft", "plan_smelt",
           "run_goal", "subset_sum"]
