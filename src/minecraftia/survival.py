"""Survie : décisions pures des garde-fous, du repas et du combat minimal (docs/monde-survie.md, S5 à S10).

Le module décide sans capture ni entrée. Il lit les constantes vitales publiées par l'observation
(``Observation.metadata["vitals"]`` : ``health``, ``food``, ``air``, ``armor``, ``max_health`` en **points**, 2 par
cœur ou par cuisse ; ``states`` ; ``captured_at``), présentes seulement en vue de jeu quand une barre est lue. Une
valeur absente ou invalide est **inconnue** : elle ne prouve rien et ne bloque rien, sauf si l'interrupteur QS2
(``survival.require_vitals``, désactivé par défaut) est actif hors Paisible : motif ``vitals_unknown``.

- Garde-fous (S5, QS2) : ``SurvivalLimits`` (clé facultative ``survival``), ``vitals_block``, ``survival_stop``,
  ``VitalsMemory`` ;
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
# Points de vie sous lesquels un but qui affronte des gardiens s'arrête (décision du joueur, 2026-12-26). Le seuil de la
# session l'emporte s'il est plus haut.
HURT_HEALTH = 12
SURVIVAL_KEYS = ("min_health", "min_food", "on_damage", "require_vitals", "difficulty", "vitals_max_age")
ON_DAMAGE = ("stop",)
DIFFICULTIES = ("peaceful", "easy", "normal", "hard")
VITALS_MAX_AGE = 10.0  # s : âge maximal de la dernière lecture en vue de jeu reprise sous un menu (QS2)
MAX_VITALS_AGE = 60.0  # borne de ``vitals_max_age`` acceptée par la configuration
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
    sous lequel le sprint est perdu), une sous-mission rend la main. ``on_damage`` : ``stop`` (seule valeur).

    Interrupteur QS2 (ajouts, désactivé par défaut) : ``require_vitals`` vrai et ``difficulty`` autre que
    ``peaceful`` (absente : inconnue) ⇒ une santé ou une faim **inconnue** arrête le pas (``vitals_unknown``) ; sous
    un menu, la dernière lecture en vue de jeu de moins de ``vitals_max_age`` s tient lieu de lecture."""

    min_health: int = 12
    min_food: int = 6
    on_damage: str = "stop"
    require_vitals: bool = False
    difficulty: str | None = None
    vitals_max_age: float = VITALS_MAX_AGE

    @property
    def requires_vitals(self):
        """Interrupteur QS2 effectif : demandé et monde qui n'est pas prouvé Paisible."""
        return self.require_vitals and self.difficulty != "peaceful"

    def to_dict(self):
        found = {"min_health": self.min_health, "min_food": self.min_food, "on_damage": self.on_damage}
        if self.require_vitals or self.difficulty is not None or self.vitals_max_age != VITALS_MAX_AGE:
            found.update(require_vitals=self.require_vitals, difficulty=self.difficulty,
                         vitals_max_age=self.vitals_max_age)  # ajouts présents seulement s'ils sont configurés
        return found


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
    require = value.get("require_vitals", False)
    if type(require) is not bool:
        raise Uncertain("survival.require_vitals doit être un booléen (défaut faux).")
    difficulty = value.get("difficulty")
    if "difficulty" in value and difficulty not in DIFFICULTIES:
        raise Uncertain("survival.difficulty : " + ", ".join(DIFFICULTIES) + " (absente : inconnue).")
    age = value.get("vitals_max_age", VITALS_MAX_AGE)
    if type(age) not in (int, float) or not math.isfinite(age) or not 0 < age <= MAX_VITALS_AGE:
        raise Uncertain(f"survival.vitals_max_age doit être un nombre de secondes, > 0 et ≤ {MAX_VITALS_AGE:g}.")
    return SurvivalLimits(found["min_health"], found["min_food"], on_damage, require, difficulty, float(age))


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


def _screen_of(source):
    """Écran lu d'une observation (``reading.screen``) ou d'un dictionnaire (``screen``) ; ``None`` si inconnu."""
    if isinstance(source, dict):
        return source.get("screen")
    return getattr(getattr(source, "reading", None), "screen", None)


def _captured_at(source):
    """Instant de capture d'une observation (horloge du moteur) ; ``None`` s'il n'est pas un nombre fini."""
    value = source.get("captured_at") if isinstance(source, dict) else getattr(source, "captured_at", None)
    return value if type(value) in (int, float) and math.isfinite(value) else None


class VitalsMemory:
    """Dernière lecture des constantes en vue de jeu (QS2), reprise sous un menu où le HUD est caché. Chaque
    observation en vue de jeu remplace la précédente, même illisible : jamais une valeur plus ancienne qu'une lecture
    illisible plus récente. Rien n'est deviné ni complété."""

    def __init__(self):
        self.vitals = None
        self.at = None

    def note(self, observation):
        """Retient ``observation`` si elle est en vue de jeu (ou porte des constantes) et plus récente."""
        vitals = vitals_of(observation)
        if vitals is None and _screen_of(observation) != GAME_VIEW:
            return
        at = _captured_at(observation)
        if at is None or self.at is not None and at < self.at:
            return
        self.vitals = {key: points(vitals, key) for key in ("health", "food", "max_health")}
        self.at = at

    def recall(self, observation, max_age):
        """``(constantes, âge)`` de la dernière lecture si elle a au plus ``max_age`` s à l'instant de
        ``observation`` ; sinon ``(None, None)``."""
        now = _captured_at(observation)
        if self.vitals is None or now is None or not 0 <= now - self.at <= max_age:
            return None, None
        return dict(self.vitals), now - self.at


def vitals_memory(holder):
    """Mémoire des constantes attachée à ``holder`` (le moteur de la session, partagé par les buts et les étapes
    déléguées), créée au premier appel ; locale si l'objet refuse l'attribut."""
    memory = getattr(holder, "_vitals_memory", None)
    if not isinstance(memory, VitalsMemory):
        memory = VitalsMemory()
        try:
            holder._vitals_memory = memory
        except (AttributeError, TypeError):
            pass
    return memory


def survival_stop(observation, limits=DEFAULT_SURVIVAL, memory=None):
    """Preuve d'un arrêt de garde-fou sur ``observation`` : ``{"reason", "vitals", "limits"}`` ou ``None``.

    Interrupteur QS2 inactif (défaut, ou ``difficulty`` ``peaceful``) : comportement antérieur, ``memory`` ignorée.
    Actif : ``memory`` (``VitalsMemory``) retient la lecture ; sous un menu sans constantes, la dernière lecture en vue
    de jeu de moins de ``vitals_max_age`` s est appliquée (``source`` ``memory``, ``age_seconds``) ; santé ou faim
    encore inconnue ⇒ motif ``vitals_unknown`` (``unknown`` : clés inconnues). Preuve marquée ``require_vitals``."""
    limits = limits or DEFAULT_SURVIVAL
    vitals = vitals_of(observation)
    if not getattr(limits, "requires_vitals", False):
        reason = vitals_block(vitals, limits)
        if reason is None:
            return None
        seen = {key: points(vitals, key) for key in ("health", "food", "max_health")}
        return {"reason": reason, "vitals": seen, "limits": limits.to_dict()}
    memory = memory if isinstance(memory, VitalsMemory) else VitalsMemory()
    memory.note(observation)
    source, age = "observation", None
    if vitals is None and _screen_of(observation) not in (GAME_VIEW, None):
        vitals, age = memory.recall(observation, limits.vitals_max_age)
        source = "memory" if vitals is not None else "none"
    seen = {key: points(vitals, key) for key in ("health", "food", "max_health")}
    reason = vitals_block(seen, limits)
    unknown = [key for key in ("health", "food") if seen[key] is None]
    if reason is None and unknown:
        reason = "vitals_unknown"
    if reason is None:
        return None
    stop = {"reason": reason, "vitals": seen, "limits": limits.to_dict(), "require_vitals": True, "source": source}
    if age is not None:
        stop["age_seconds"] = round(age, 3)
    if unknown:
        stop["unknown"] = unknown
    return stop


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
    "ATTACK_PRESS_SECONDS", "ATTACK_SETTLE", "DEFAULT_SURVIVAL", "DIFFICULTIES", "EAT_SECONDS", "EAT_SETTLE", "FOODS",
    "NEVER_ATTACK", "VITALS_MAX_AGE", "AttackResult", "EatResult", "FightPermissions", "SurvivalLimits",
    "SurvivalRefused", "VitalsMemory", "attack_permitted", "check_attack", "damage_between", "eat_check",
    "parse_fighting", "parse_survival", "points", "prove_attack", "prove_eat", "survival_stop", "vitals_block",
    "vitals_memory", "vitals_of",
]
