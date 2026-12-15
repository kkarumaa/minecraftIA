"""Recettes et tags d'objets (lot E8.1, docs/fabrication-cuisson.md D1) : modèle et analyse, sans entrée-sortie.

Ce module est indépendant du système : il reçoit des documents JSON déjà lus (octets) et en tire des recettes
façonnées, sans forme et de cuisson au four, plus les tags d'objets. La lecture des jars vit dans
``runtime/recipe_files.py``. Les recettes **planifient** ; la case résultat lue à l'écran reste la preuve (D1).

Formats couverts (réels, relevés dans les jars 1.20.6 et 1.20.1) :

- dossiers ``data/<espace>/recipes/`` (1.20.x) ou ``recipe/`` (1.21, prévu sans être qualifié) et
  ``tags/items/`` ou ``tags/item/`` ;
- résultat ``{"id", "count"}`` (1.20.5+), ``{"item", "count"}`` (1.20.1) ou texte seul (cuisson 1.20.1) ;
- ingrédient ``{"item"}``, ``{"tag"}``, liste d'alternatives, ou texte (``"ns:objet"``, ``"#ns:tag"``, 1.21) ;
- types ``minecraft:crafting_shaped``, ``minecraft:crafting_shapeless``, ``minecraft:smelting`` (``cookingtime``,
  200 ticks par défaut).

Tout le reste est **ignoré et compté** par motif dans ``RecipeBook.skipped`` (type de recette non géré, y compris
``blasting``, ``smoking``, ``campfire_cooking``, ``stonecutting``, ``smithing_*`` et les recettes spéciales
``crafting_special_*`` ; conditions de chargement non évaluables ; ingrédient à type personnalisé, par exemple
``forge:nbt`` ; document invalide ; grille trop grande ; identifiant en double) : rien n'est deviné.

Fusion des sources : les sources sont ajoutées dans l'ordre (jar du client, puis jars des mods) ; à identifiant égal,
**la première recette l'emporte** (motif ``duplicate_id``) ; les valeurs d'un tag s'ajoutent, sauf ``"replace": true``
qui repart d'une liste vide.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field

DEFAULT_COOKING_TIME = 200  # ticks, vanilla (``cookingtime`` absent)
MAX_DOCUMENT_BYTES = 1 << 20  # une recette ou un tag réel fait quelques centaines d'octets
MAX_RECIPES = 200_000
MAX_TAG_DEPTH = 32

MEMBER = re.compile(r"data/([a-z0-9_.\-]+)/(recipes?|tags/items?)/([a-z0-9_./\-]+)\.json")
RESOURCE_ID = re.compile(r"[a-z0-9_.\-]+:[a-z0-9_./\-]+")
RECIPE_KINDS = {"minecraft:crafting_shaped": "shaped", "minecraft:crafting_shapeless": "shapeless",
                "minecraft:smelting": "smelting"}
CONDITION_KEYS = ("conditions", "forge:conditions", "fabric:load_conditions", "neoforge:conditions")


class RecipeSkip(ValueError):
    """Un document est ignoré : ``reason`` est le motif compté dans ``RecipeBook.skipped``."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def classify_member(name):
    """``('recipe' | 'tag', identifiant)`` d'un nom d'entrée d'archive, ou ``None`` si ce n'est ni une recette ni un
    tag d'objets. L'identifiant est ``espace:chemin``."""
    found = MEMBER.fullmatch(name) if isinstance(name, str) else None
    if found is None:
        return None
    return ("recipe" if found.group(2).startswith("recipe") else "tag"), f"{found.group(1)}:{found.group(3)}"


@dataclass(frozen=True)
class Ingredient:
    """Une case de recette : ``items`` (alternatives directes) et ``tags`` (tags d'objets, résolus par le livre)."""

    items: tuple = ()
    tags: tuple = ()

    def __post_init__(self):
        if not self.items and not self.tags:
            raise ValueError("ingrédient vide")


@dataclass(frozen=True)
class Recipe:
    """``kind`` : ``shaped``, ``shapeless`` ou ``smelting``. ``cells`` : ingrédients de la grille (``shaped`` : en
    ordre de rangées, ``None`` pour une case vide, ``width`` x ``height`` cases ; ``shapeless`` : un par objet ;
    ``smelting`` : un seul). ``result_count`` : objets produits par fabrication (par cuisson : 1)."""

    id: str
    kind: str
    cells: tuple
    result: str
    result_count: int = 1
    width: int = 0
    height: int = 0
    cooking_time: int = 0

    def requirements(self):
        """Ingrédients distincts de la recette avec le nombre de cases qui les portent : ``((Ingredient, n), ...)``."""
        return tuple(Counter(cell for cell in self.cells if cell is not None).items())


def _identifier(value):
    """Identifiant ``espace:chemin`` ; sans espace de noms, ``minecraft:`` (comme le jeu : ``"#fishes"``)."""
    if isinstance(value, str) and ":" not in value:
        value = "minecraft:" + value
    if not isinstance(value, str) or not RESOURCE_ID.fullmatch(value):
        raise RecipeSkip("invalid")
    return value


def parse_ingredient(data):
    """``Ingredient`` d'un document, ou ``None`` pour une case vide (``{}`` n'en est pas une : invalide). Lève
    ``RecipeSkip`` (``ingredient_type`` pour un ingrédient à type personnalisé, sinon ``invalid``)."""
    if isinstance(data, str):
        return Ingredient(tags=(_identifier(data[1:]),)) if data.startswith("#") else Ingredient(
            items=(_identifier(data),))
    if isinstance(data, list):
        items, tags = [], []
        for alternative in data:
            single = parse_ingredient(alternative)
            if single is None:
                raise RecipeSkip("invalid")
            items.extend(single.items)
            tags.extend(single.tags)
        if not items and not tags:
            raise RecipeSkip("invalid")
        return Ingredient(tuple(dict.fromkeys(items)), tuple(dict.fromkeys(tags)))
    if not isinstance(data, dict):
        raise RecipeSkip("invalid")
    if "type" in data:
        raise RecipeSkip("ingredient_type")  # forge:nbt, forge:partial_nbt, … : non évaluable sans le code du mod
    if "nbt" in data or "components" in data or "count" in data:
        raise RecipeSkip("ingredient_type")
    if "item" in data and "tag" not in data:  # clés étrangères (``data: 0``…) ignorées, comme le jeu
        return Ingredient(items=(_identifier(data["item"]),))
    if "tag" in data and "item" not in data:
        return Ingredient(tags=(_identifier(data["tag"]),))
    raise RecipeSkip("invalid")


def _result(data, *, allow_text):
    """``(objet, quantité)`` du résultat : ``{"id"|"item", "count"}`` ou texte seul (cuisson 1.20.1)."""
    if isinstance(data, str) and allow_text:
        return _identifier(data), 1
    if not isinstance(data, dict):
        raise RecipeSkip("invalid")
    if "nbt" in data or "components" in data:
        raise RecipeSkip("result_data")  # résultat à composants : l'objet produit n'est pas qu'un identifiant
    name = data.get("id", data.get("item"))
    count = data.get("count", 1)
    if type(count) is not int or not 1 <= count <= 64:
        raise RecipeSkip("invalid")
    return _identifier(name), count


def parse_recipe(recipe_id, document):
    """``Recipe`` d'un document déjà décodé (``dict``). Lève ``RecipeSkip(motif)`` si la recette n'est pas retenue."""
    if not isinstance(document, dict):
        raise RecipeSkip("invalid")
    kind_name = document.get("type")
    if not isinstance(kind_name, str):
        raise RecipeSkip("invalid")
    kind = RECIPE_KINDS.get(kind_name)
    if kind is None:
        raise RecipeSkip(f"type:{kind_name[:80]}")
    if any(key in document for key in CONDITION_KEYS):
        raise RecipeSkip("conditions")
    if kind == "smelting":
        cells = (parse_ingredient(document.get("ingredient")),)
        if cells[0] is None:
            raise RecipeSkip("invalid")
        time = document.get("cookingtime", DEFAULT_COOKING_TIME)
        if type(time) is not int or not 1 <= time <= 1_000_000:
            raise RecipeSkip("invalid")
        item, count = _result(document.get("result"), allow_text=True)
        return Recipe(recipe_id, kind, cells, item, count, 1, 1, time)
    item, count = _result(document.get("result"), allow_text=False)
    if kind == "shapeless":
        supplied = document.get("ingredients")
        if not isinstance(supplied, list) or not 1 <= len(supplied) <= 9:
            raise RecipeSkip("invalid")
        cells = tuple(parse_ingredient(entry) for entry in supplied)
        if any(cell is None for cell in cells):
            raise RecipeSkip("invalid")
        return Recipe(recipe_id, kind, cells, item, count)
    pattern, keys = document.get("pattern"), document.get("key")
    if (not isinstance(pattern, list) or not pattern or not isinstance(keys, dict)
            or any(not isinstance(row, str) or not row for row in pattern)):
        raise RecipeSkip("invalid")
    width, height = len(pattern[0]), len(pattern)
    if any(len(row) != width for row in pattern):
        raise RecipeSkip("invalid")
    if width > 3 or height > 3:
        raise RecipeSkip("grid_too_large")
    if any(not isinstance(symbol, str) or len(symbol) != 1 or symbol == " " for symbol in keys):
        raise RecipeSkip("invalid")
    table = {symbol: parse_ingredient(value) for symbol, value in keys.items()}
    if any(ingredient is None for ingredient in table.values()):
        raise RecipeSkip("invalid")
    cells = []
    for row in pattern:
        for symbol in row:
            if symbol == " ":
                cells.append(None)
            elif symbol in table:
                cells.append(table[symbol])
            else:
                raise RecipeSkip("invalid")
    if all(cell is None for cell in cells):
        raise RecipeSkip("invalid")
    return Recipe(recipe_id, kind, tuple(cells), item, count, width, height)


def parse_tag(document):
    """``(valeurs, remplace)`` d'un tag : ``valeurs`` = objets (``ns:objet``) et références ``#ns:tag``. Une valeur
    facultative (``required: false``) est gardée : si elle manque, elle ne résout simplement rien. Lève
    ``RecipeSkip`` (``conditions`` ou ``invalid``)."""
    if not isinstance(document, dict) or not isinstance(document.get("values"), list):
        raise RecipeSkip("invalid")
    if any(key in document for key in CONDITION_KEYS):
        raise RecipeSkip("conditions")
    values = []
    for value in document["values"]:
        if isinstance(value, dict):
            value = value.get("id")
        if not isinstance(value, str):
            raise RecipeSkip("invalid")
        values.append("#" + _identifier(value[1:]) if value.startswith("#") else _identifier(value))
    replace = document.get("replace", False)
    if replace in ("true", "false"):  # lu ainsi par le jeu (Gson) : des mods réels l'écrivent en texte
        replace = replace == "true"
    if type(replace) is not bool:
        raise RecipeSkip("invalid")
    return tuple(values), replace


@dataclass
class RecipeBook:
    """Recettes retenues (``recipes``, par identifiant), tags (``tags`` : identifiant -> valeurs directes) et
    comptes (``skipped`` : recettes ignorées par motif ; ``tags_skipped`` : idem pour les tags). Se remplit par
    ``add_member`` puis se lit ; non modifié ensuite."""

    recipes: dict = field(default_factory=dict)
    tags: dict = field(default_factory=dict)
    skipped: Counter = field(default_factory=Counter)
    tags_skipped: Counter = field(default_factory=Counter)
    _by_result: dict = field(default_factory=dict, repr=False)
    _resolved: dict = field(default_factory=dict, repr=False)
    unresolved_tags: set = field(default_factory=set)

    def add_member(self, name, data):
        """Ajoute un fichier ``name`` (nom d'entrée d'archive) de contenu ``data`` (octets). Ignore sans bruit ce qui
        n'est ni recette ni tag ; compte tout document ignoré. Renvoie ``'recipe'``, ``'tag'`` ou ``None``."""
        classified = classify_member(name)
        if classified is None:
            return None
        what, identifier = classified
        try:
            if len(data) > MAX_DOCUMENT_BYTES:
                raise RecipeSkip("too_large")
            try:
                document = json.loads(data.decode("utf-8-sig"))
            except (ValueError, RecursionError) as error:
                raise RecipeSkip("invalid") from error
            if what == "tag":
                values, replace = parse_tag(document)
                known = [] if replace else list(self.tags.get(identifier, ()))
                self.tags[identifier] = tuple(dict.fromkeys([*known, *values]))
                self._resolved.clear()
            else:
                if len(self.recipes) >= MAX_RECIPES:
                    raise RecipeSkip("too_many")
                recipe = parse_recipe(identifier, document)
                if identifier in self.recipes:
                    raise RecipeSkip("duplicate_id")
                self.recipes[identifier] = recipe
                self._by_result.setdefault(recipe.result, []).append(recipe.id)
        except RecipeSkip as skip:
            (self.skipped if what == "recipe" else self.tags_skipped)[skip.reason] += 1
        return what

    def skip_member(self, name, reason):
        """Compte comme ignoré un fichier reconnu (recette ou tag) que l'appelant n'a pas lu (``too_large``)."""
        classified = classify_member(name)
        if classified is not None:
            (self.skipped if classified[0] == "recipe" else self.tags_skipped)[reason] += 1

    # --- lecture ---------------------------------------------------------------------------------------------

    def resolve_tag(self, tag):
        """Objets du tag ``ns:nom`` (références ``#`` suivies, cycles et profondeur bornés), triés. Un tag inconnu
        résout vide et figure dans ``unresolved_tags``."""
        if tag not in self._resolved:
            self._resolved[tag] = tuple(sorted(self._expand(tag, ())))
        return self._resolved[tag]

    def _expand(self, tag, path):
        if tag in path or len(path) >= MAX_TAG_DEPTH:
            return set()
        if tag not in self.tags:
            self.unresolved_tags.add(tag)
            return set()
        items = set()
        for value in self.tags[tag]:
            if value.startswith("#"):
                items |= self._expand(value[1:], (*path, tag))
            else:
                items.add(value)
        return items

    def alternatives(self, ingredient):
        """Objets acceptés par un ``Ingredient`` (items directs et tags résolus), triés, sans doublon."""
        items = set(ingredient.items)
        for tag in ingredient.tags:
            items.update(self.resolve_tag(tag))
        return tuple(sorted(items))

    def recipes_for(self, item, kinds=("shaped", "shapeless")):
        """Recettes produisant ``item``, triées par identifiant, limitées aux ``kinds`` demandés."""
        return tuple(self.recipes[rid] for rid in sorted(self._by_result.get(item, ()))
                     if self.recipes[rid].kind in kinds)

    def smelting_for(self, item):
        """Recettes de cuisson produisant ``item``."""
        return self.recipes_for(item, ("smelting",))

    def smelting_of(self, item):
        """Recettes de cuisson dont ``item`` est un ingrédient accepté, triées par identifiant."""
        return tuple(recipe for recipe in sorted(self.recipes.values(), key=lambda r: r.id)
                     if recipe.kind == "smelting" and item in self.alternatives(recipe.cells[0]))

    def summary(self):
        """Comptes pour le compte rendu : recettes retenues par type, ignorées par motif, tags."""
        kept = Counter(recipe.kind for recipe in self.recipes.values())
        return {"recipes": dict(sorted(kept.items())), "skipped": dict(sorted(self.skipped.items())),
                "tags": len(self.tags), "tags_skipped": dict(sorted(self.tags_skipped.items())),
                "unresolved_tags": len(self.unresolved_tags)}
