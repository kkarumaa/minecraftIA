"""Survie : décisions pures des garde-fous, du repas et du combat minimal (docs/monde-survie.md, S5 à S10).

Le module décide sans capture ni entrée. Il lit les constantes vitales publiées par l'observation
(``Observation.metadata["vitals"]`` : ``health``, ``food``, ``air``, ``armor``, ``max_health`` en **points**, 2 par
cœur ou par cuisse ; ``states`` ; ``captured_at``), présentes seulement en vue de jeu quand une barre est lue. Une
valeur absente ou invalide est **inconnue** : elle ne bloque rien et ne prouve rien.

- Garde-fous (S5) : ``SurvivalLimits`` (clé facultative ``survival``), ``vitals_block`` ;
- dégât pendant une action (S6) : ``damage_between`` ;
- repas (S7) : ``FOODS``, ``prove_eat`` ;
- combat minimal (S8, S10) : ``FightPermissions`` (clé facultative ``fighting``), ``check_attack``, ``prove_attack``.

Toutes les constantes de durée sont « à qualifier » en jeu (docs/monde-survie.md, procédure d'essai).
"""

import math
import re
from dataclasses import dataclass

from .state import Uncertain

GAME_VIEW = "jeu"
SURVIVAL_KEYS = ("min_health", "min_food", "on_damage")
ON_DAMAGE = ("stop",)
FIGHTING_KEYS = ("entities", "deny")
MAX_POINTS = 40  # bornes des seuils : santé maximale vanilla sans effet (20) et marge pour un client moddé
_ENTITY_ID = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")

# Durées (à qualifier) : repas de 32 ticks (1,6 s) + marge ; appui court d'une attaque ; stabilisation avant la lecture
# de preuve (la faim et la quantité tenue changent au tick serveur qui suit la fin du repas).
EAT_SECONDS = 2.4
ATTACK_PRESS_SECONDS = 0.05
EAT_SETTLE = 0.25
ATTACK_SETTLE = 0.25
FULL_FOOD = 20

# Aliments vanilla prudents (S7) : effet sûr et objet qui disparaît en entier une fois mangé. Exclus : viande de zombie,
# œil d'araignée, poisson-globe, pomme de terre empoisonnée, poulet cru (Faim), fruit de chorus (téléportation), ragoûts
# et soupes, fiole de miel (un récipient reste dans la main, la quantité ne prouve plus le repas), pommes dorées
# (précieuses : décision du joueur).
FOODS = frozenset({
    "minecraft:apple", "minecraft:bread", "minecraft:baked_potato", "minecraft:potato", "minecraft:carrot",
    "minecraft:golden_carrot", "minecraft:beetroot", "minecraft:melon_slice", "minecraft:sweet_berries",
    "minecraft:glow_berries", "minecraft:cookie", "minecraft:pumpkin_pie", "minecraft:dried_kelp",
    "minecraft:cooked_beef", "minecraft:cooked_porkchop", "minecraft:cooked_chicken", "minecraft:cooked_mutton",
    "minecraft:cooked_rabbit", "minecraft:cooked_cod", "minecraft:cooked_salmon", "minecraft:beef",
    "minecraft:porkchop", "minecraft:mutton", "minecraft:rabbit", "minecraft:cod", "minecraft:salmon",
})

# Entités jamais attaquables (S8), quelle que soit la configuration : joueurs, villageois, golems, animaux
# apprivoisables (un animal apprivoisé appartient peut-être à un joueur ; l'écran ne dit pas lequel l'est).
NEVER_ATTACK = frozenset({
    "minecraft:player", "minecraft:villager", "minecraft:wandering_trader", "minecraft:iron_golem",
    "minecraft:snow_golem", "minecraft:wolf", "minecraft:cat", "minecraft:parrot", "minecraft:horse",
    "minecraft:donkey", "minecraft:mule", "minecraft:llama", "minecraft:trader_llama",
})


class SurvivalRefused(Uncertain):
    """Précondition non remplie : aucune entrée n'a été envoyée. ``code`` nomme le refus."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


# -- garde-fous (S5) ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class SurvivalLimits:
    """Seuils de la session, en points : sous ``min_health`` (défaut 12, six cœurs) ou ``min_food`` (défaut 6, seuil
    sous lequel le sprint est perdu), une sous-mission rend la main. ``on_damage`` : ``stop`` (seule valeur)."""

    min_health: int = 12
    min_food: int = 6
    on_damage: str = "stop"

    def to_dict(self):
        return {"min_health": self.min_health, "min_food": self.min_food, "on_damage": self.on_damage}


DEFAULT_SURVIVAL = SurvivalLimits()


def parse_survival(data):
    """Valide la clé facultative ``survival`` d'une configuration JSON ; absente : ``DEFAULT_SURVIVAL``. ``Uncertain``
    sur toute valeur invalide."""
    value = data.get("survival") if isinstance(data, dict) else None
    if value is None:
        return DEFAULT_SURVIVAL
    if not isinstance(value, dict):
        raise Uncertain("survival doit être un objet JSON.")
    unknown = sorted(set(value) - set(SURVIVAL_KEYS))
    if unknown:
        raise Uncertain(f"survival : clé inconnue {unknown[0]!r} (admises : {', '.join(SURVIVAL_KEYS)}).")
    found = {}
    for key in ("min_health", "min_food"):
        number = value.get(key, getattr(DEFAULT_SURVIVAL, key))
        if type(number) is not int or not 0 <= number <= MAX_POINTS:
            raise Uncertain(f"survival.{key} doit être un entier de 0 à {MAX_POINTS} (points : 2 par cœur ou cuisse).")
        found[key] = number
    on_damage = value.get("on_damage", DEFAULT_SURVIVAL.on_damage)
    if on_damage not in ON_DAMAGE:
        raise Uncertain("survival.on_damage : " + ", ".join(ON_DAMAGE) + ".")
    return SurvivalLimits(found["min_health"], found["min_food"], on_damage)


def vitals_of(source):
    """Constantes vitales (dictionnaire) d'une observation du moteur (``.metadata``), de ses métadonnées ou d'un
    dictionnaire de constantes ; ``None`` si absentes. Aucune valeur n'est complétée ni devinée."""
    if source is None:
        return None
    metadata = source if isinstance(source, dict) else getattr(source, "metadata", None)
    if not isinstance(metadata, dict):
        return None
    vitals = metadata.get("vitals")
    if isinstance(vitals, dict):
        return vitals
    return metadata if "vitals" not in metadata and ("health" in metadata or "food" in metadata) else None


def points(vitals, key):
    """Valeur en points d'une constante lue, ou ``None`` (absente, inconnue ou invalide)."""
    if not isinstance(vitals, dict):
        return None
    value = vitals.get(key)
    return value if type(value) is int and 0 <= value <= 1024 else None


def vitals_block(vitals, limits=DEFAULT_SURVIVAL):
    """Motif stable qui interdit le pas suivant d'une sous-mission : ``low_health`` (santé lue sous le seuil),
    ``low_food`` (faim lue sous le seuil), ou ``None`` (au-dessus des seuils, ou valeurs inconnues : comportement
    antérieur, QS2). ``vitals`` : dictionnaire de constantes ou observation."""
    vitals = vitals_of(vitals)
    limits = limits or DEFAULT_SURVIVAL
    health, food = points(vitals, "health"), points(vitals, "food")
    if health is not None and health < limits.min_health:
        return "low_health"
    if food is not None and food < limits.min_food:
        return "low_food"
    return None


def survival_stop(observation, limits=DEFAULT_SURVIVAL):
    """Preuve d'un arrêt de garde-fou sur ``observation`` : ``{"reason", "vitals", "limits"}`` ou ``None``."""
    vitals = vitals_of(observation)
    reason = vitals_block(vitals, limits)
    if reason is None:
        return None
    seen = {key: points(vitals, key) for key in ("health", "food", "max_health")}
    return {"reason": reason, "vitals": seen, "limits": (limits or DEFAULT_SURVIVAL).to_dict()}


def damage_between(before, after):
    """Baisse de santé lue entre deux lectures (constantes ou observations) : ``{"health_before", "health_after"}``,
    ou ``None`` (pas de baisse, ou santé inconnue d'un côté)."""
    first, last = points(vitals_of(before), "health"), points(vitals_of(after), "health")
    if first is None or last is None or last >= first:
        return None
    return {"health_before": first, "health_after": last}


# -- combat minimal (S8, S10) ------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class FightPermissions:
    """Entités que la session autorise à frapper : ``entities`` (liste exacte), ``deny`` prioritaire ; les entités de
    ``NEVER_ATTACK`` ne le sont jamais."""

    entities: tuple
    deny: tuple = ()

    def to_dict(self):
        return {"entities": list(self.entities), "deny": list(self.deny), "never": sorted(NEVER_ATTACK)}


def _entity_list(value, name, required):
    if value is None and not required:
        return ()
    if (not isinstance(value, list) or (required and not value) or len(value) > 64
            or not all(isinstance(v, str) and _ENTITY_ID.fullmatch(v) for v in value)):
        raise Uncertain(f"fighting.{name} doit être une liste{' non vide' if required else ''} d'au plus 64 "
                        "identifiants d'entité « espace:chemin ».")
    return tuple(dict.fromkeys(value))


def parse_fighting(data):
    """Valide la clé facultative ``fighting`` : ``None`` si absente (``attack_entity`` n'est pas offert), sinon
    ``FightPermissions``. Une entité jamais attaquable dans ``entities`` est refusée (erreur de configuration)."""
    value = data.get("fighting") if isinstance(data, dict) else None
    if value is None:
        return None
    if not isinstance(value, dict):
        raise Uncertain("fighting doit être un objet JSON.")
    unknown = sorted(set(value) - set(FIGHTING_KEYS))
    if unknown:
        raise Uncertain(f"fighting : clé inconnue {unknown[0]!r} (admises : {', '.join(FIGHTING_KEYS)}).")
    entities = _entity_list(value.get("entities"), "entities", True)
    deny = _entity_list(value.get("deny"), "deny", False)
    forbidden = sorted(set(entities) & NEVER_ATTACK)
    if forbidden:
        raise Uncertain(f"fighting.entities : {forbidden[0]} n'est jamais attaquable (joueur, villageois, golem, "
                        "animal apprivoisable).")
    return FightPermissions(entities, deny)


def attack_permitted(permissions, entity):
    """``(True, "allowed")`` ou ``(False, code)`` : ``fighting_not_permitted`` ou ``entity_forbidden``."""
    if permissions is None:
        return False, "fighting_not_permitted"
    if entity in NEVER_ATTACK or entity in permissions.deny or entity not in permissions.entities:
        return False, "entity_forbidden"
    return True, "allowed"


def check_attack(*, permissions, screen, reduced_debug, target_entity, target_known, entity):
    """Préconditions de ``attack_entity`` sur une lecture complète récente ; lève ``SurvivalRefused`` (aucune entrée).
    ``target_entity`` : identifiant lu sur la ligne « Targeted Entity » de F3 (``None`` : aucune entité visée) ;
    ``target_known`` faux : ligne illisible (jamais prise pour « rien »)."""
    if permissions is None:
        raise SurvivalRefused("fighting_not_permitted", "Aucune permission fighting dans la session : aucune attaque.")
    if screen != GAME_VIEW:
        raise SurvivalRefused("not_game_view", "Aucune vue de jeu prouvée : un menu ou un autre écran est ouvert.")
    if reduced_debug:
        raise SurvivalRefused("reduced_debug_info", "reducedDebugInfo : F3 ne montre pas l'entité visée.")
    allowed, code = attack_permitted(permissions, entity)
    if not allowed:
        raise SurvivalRefused(code, f"Attaque de {entity} refusée ({code}).")
    if not target_known or target_entity is None:
        raise SurvivalRefused("entity_not_targeted", "Aucune entité visée lue sur F3 : viser d'abord l'entité.")
    if target_entity != entity:
        raise SurvivalRefused("entity_mismatch", "L'entité visée n'est pas celle demandée.")


@dataclass(frozen=True)
class AttackResult:
    """Issue d'un clic d'attaque : ``gone`` (l'entité n'est plus visée : tuée ou déplacée), ``still_targeted``,
    ``uncertain`` (lecture illisible ou vue perdue). Ni les dégâts infligés ni la mort ne sont prouvables à l'écran."""

    status: str
    reason: str
    entity: str
    seen: str | None = None
    duration: float = 0.0

    def to_dict(self):
        return {"status": self.status, "reason": self.reason, "entity": self.entity, "seen": self.seen,
                "duration": round(self.duration, 3), "proves": "visée seulement (dégâts et mort non prouvables)"}


def prove_attack(entity, *, screen, target_known, target_entity, duration=0.0):
    """Preuve d'un clic sur une lecture complète distincte postérieure au relâchement."""
    if screen != GAME_VIEW:
        return AttackResult("uncertain", "view_lost", entity, None, duration)
    if not target_known:
        return AttackResult("uncertain", "unreadable", entity, None, duration)
    if target_entity == entity:
        return AttackResult("still_targeted", "same_entity", entity, target_entity, duration)
    return AttackResult("gone", "no_target" if target_entity is None else "other_target", entity, target_entity,
                        duration)


# -- repas (S7) --------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class EatResult:
    status: str  # confirmed | failed | uncertain
    reason: str
    item: str
    food_before: int | None = None
    food_after: int | None = None
    count_before: int | None = None
    count_after: int | None = None
    released: str = "done"
    duration: float = 0.0

    def to_dict(self):
        return {"status": self.status, "reason": self.reason, "item": self.item, "food_before": self.food_before,
                "food_after": self.food_after, "count_before": self.count_before, "count_after": self.count_after,
                "released": self.released, "duration": round(self.duration, 3)}


def _held(value):
    """``(objet ou None, quantité ou None)`` d'un objet tenu (``Held``, couple) ; ``None`` si inconnu."""
    if value is None:
        return None
    if isinstance(value, tuple) and len(value) == 2:
        return value
    if hasattr(value, "item"):
        return value.item, getattr(value, "count", None)
    return None


def eat_check(*, screen, vitals, held, item):
    """Préconditions de ``eat`` ; lève ``SurvivalRefused`` (aucune entrée)."""
    if screen != GAME_VIEW:
        raise SurvivalRefused("not_game_view", "Manger exige la vue de jeu prouvée (aucun menu).")
    if item not in FOODS:
        raise SurvivalRefused("food_not_allowed", f"{item} n'est pas dans la liste prudente des aliments.")
    food = points(vitals_of(vitals), "food")
    if food is None:
        raise SurvivalRefused("food_unknown", "Faim non lue : le repas ne pourrait pas être prouvé.")
    if food >= FULL_FOOD:
        raise SurvivalRefused("not_hungry", "Faim pleine : le jeu ne laisse pas manger.")
    seen = _held(held)
    if seen is None or seen[0] != item:
        raise SurvivalRefused("food_not_held", f"{item} n'est pas l'objet tenu prouvé : tenir d'abord l'aliment "
                                               "(hold_item).")


def prove_eat(before, after, *, item, held_before, held_after, released="done", duration=0.0):
    """Preuve du repas : faim lue en hausse **et** quantité tenue diminuée de un (ou main vide si c'était le dernier)
    ⇒ ``confirmed`` ; les deux prouvées inchangées ⇒ ``failed`` (effet absent) ; sinon ``uncertain``."""
    food_before, food_after = points(vitals_of(before), "food"), points(vitals_of(after), "food")
    first, last = _held(held_before), _held(held_after)
    count_before = first[1] if first is not None and first[0] == item and type(first[1]) is int else None
    count_after = None
    if last is not None:
        count_after = 0 if last[0] is None else last[1] if last[0] == item and type(last[1]) is int else None
    food_up = None if food_before is None or food_after is None else food_after > food_before
    if count_before is None or last is None:
        used = None
    elif last[0] is None:
        used = True if count_before == 1 else None
    elif last[0] != item or count_after is None:
        used = None
    else:
        used = True if count_after == count_before - 1 else False if count_after == count_before else None
    extra = {"food_before": food_before, "food_after": food_after, "count_before": count_before,
             "count_after": count_after, "released": released, "duration": duration}
    if food_up and used:
        return EatResult("confirmed", "food_up_and_item_used", item, **extra)
    if food_up is False and used is False:
        return EatResult("failed", "effect_absent", item, **extra)
    reason = ("food_unreadable" if food_up is None else "count_unreadable" if used is None else "partial_evidence")
    return EatResult("uncertain", reason, item, **extra)


def finite_seconds(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


__all__ = [
    "ATTACK_PRESS_SECONDS", "ATTACK_SETTLE", "DEFAULT_SURVIVAL", "EAT_SECONDS", "EAT_SETTLE", "FOODS", "NEVER_ATTACK",
    "AttackResult", "EatResult", "FightPermissions", "SurvivalLimits", "SurvivalRefused", "attack_permitted",
    "check_attack", "damage_between", "eat_check", "parse_fighting", "parse_survival", "points", "prove_attack",
    "prove_eat", "survival_stop", "vitals_block", "vitals_of",
]
