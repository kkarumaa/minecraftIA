"""Combat enchaîné (docs/monde-survie.md, lot C) : décisions pures de ``fight_entity``.

Le module décide sans capture ni entrée ; ``runtime/screen_control.py`` lit, clique et regarde. Il fournit :

- le choix de l'arme (``choose_weapon``) parmi les objets **lus** de la barre rapide : épées puis haches (tags d'objets
  ``#minecraft:swords`` et ``#minecraft:axes`` des jars, par ``block_tools.tool_kind``), puis palier du matériau
  (``WEAPON_TIERS``, déduit de l'identifiant vanilla ``minecraft:<palier>_<famille>`` : **hypothèse**, les tags vanilla
  ne portent pas le palier d'un objet). Objet tenu inconnu, arme de palier inconnu ou barre illisible : l'objet tenu est
  gardé (jamais de clic d'inventaire aveugle) ;
- le plan de réacquisition d'une cible qui bouge (``reacquire_plan``) : petits regards absolus en spirale autour de la
  dernière direction, bornés en nombre et en amplitude ;
- la machine d'état du combat (``FightMachine``), testable sans entrée : chaque coup exige une lecture récente en vue de
  jeu où l'entité visée est l'entité demandée ; arrêts ``gone``, ``lost_target``, ``max_hits``, ``max_seconds``,
  ``low_health``, ``view_lost`` ; résultat ``FightResult``.

Toutes les durées et amplitudes sont « à qualifier » en jeu.
"""

from dataclasses import dataclass, field

from .block_place import angles_to, direction
from .block_tools import BlockTags, tool_kind
from .state import Uncertain
from .survival import DEFAULT_SURVIVAL, points, vitals_block, vitals_of
from .terrain import STANDING_EYE

# Recharge entre deux coups (à qualifier) : épée vanilla 1,6 coup/s (0,625 s) ; hache 0,8 à 1,0 coup/s (1,25 s retenu,
# valeur la plus lente). Un coup avant la fin de la recharge inflige moins de dégâts, sans autre risque.
HIT_INTERVAL = 0.65
AXE_INTERVAL = 1.25
MAX_HITS, MAX_HITS_CAP = 8, 20
MAX_SECONDS, MAX_SECONDS_CAP = 15, 30
# Réacquisition (à qualifier) : au plus ``REACQUIRE_LOOKS`` regards, pas de ``REACQUIRE_STEP`` degrés, dans
# ±``REACQUIRE_YAW`` en lacet et ±``REACQUIRE_PITCH`` en tangage autour de la dernière direction.
REACQUIRE_LOOKS = 8
REACQUIRE_STEP = 10.0
REACQUIRE_YAW = 30.0
REACQUIRE_PITCH = 20.0
CHASE_REACH = 2.0  # blocs supposés entre l'œil et la cible à la dernière lecture qui la montrait (portée : 3)
# Pas de ``REACQUIRE_STEP`` autour de ce point : la cible repoussée revient en 1 à 3 s, le regard y repasse donc.
CHASE_LOOKS = ((0, 0), (0, 1), (0, 2), (1, 1), (-1, 1), (0, 0), (0, 1), (2, 0), (-2, 0), (0, 1), (0, 0))
PITCH_BOUND = 80.0  # le regard de réacquisition ne s'approche pas des butées verticales
# Ordre de spirale en multiples du pas : d'abord le lacet (une cible au sol se déplace surtout à l'horizontale).
_SPIRAL = ((1, 0), (-1, 0), (0, 1), (0, -1), (2, 0), (-2, 0), (3, 0), (-3, 0), (0, 2), (0, -2), (1, 1), (-1, 1),
           (1, -1), (-1, -1), (2, 1), (-2, 1), (2, -1), (-2, -1), (3, 1), (-3, 1), (3, -1), (-3, -1))
# Paliers d'arme, du plus faible au plus fort (décision du joueur, 2026-12-18) : l'or entre la pierre et le bois.
WEAPON_TIERS = ("wooden", "golden", "stone", "iron", "diamond", "netherite")
WEAPON_KINDS = ("axe", "sword")  # préférence croissante : épée d'abord, puis hache
STOP_STATUSES = ("gone", "lost_target", "max_hits", "max_seconds", "low_health", "view_lost", "uncertain")
_NO_TAGS = BlockTags({}, {})


# -- bornes -----------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class FightLimits:
    max_hits: int = MAX_HITS
    max_seconds: float = MAX_SECONDS

    def to_dict(self):
        return {"max_hits": self.max_hits, "max_seconds": self.max_seconds}


def fight_limits(max_hits=None, max_seconds=None):
    """Bornes d'un combat : défauts 8 coups et 15 s, plafonds 20 coups et 30 s ; ``Uncertain`` hors bornes."""
    hits = MAX_HITS if max_hits is None else max_hits
    seconds = MAX_SECONDS if max_seconds is None else max_seconds
    if type(hits) is not int or not 1 <= hits <= MAX_HITS_CAP:
        raise Uncertain(f"max_hits doit être un entier de 1 à {MAX_HITS_CAP}.")
    if type(seconds) not in (int, float) or seconds != seconds or not 0 < seconds <= MAX_SECONDS_CAP:
        raise Uncertain(f"max_seconds doit être un nombre de secondes dans ]0, {MAX_SECONDS_CAP}].")
    return FightLimits(hits, float(seconds))


# -- arme -------------------------------------------------------------------------------------------------------------

def weapon_kind(item, tags=None):
    """``sword``, ``axe`` ou ``None`` (autre objet, main vide ou inconnu) : tags d'objets des jars, sinon identifiant
    vanilla (``block_tools.tool_kind``)."""
    if not isinstance(item, str):
        return None
    kind = tool_kind(item, tags if tags is not None else _NO_TAGS)
    return kind if kind in WEAPON_KINDS else None


def weapon_tier(item):
    """Palier d'une arme d'après ``minecraft:<palier>_<famille>`` (hypothèse vanilla) ; ``None`` sinon (arme de mod :
    palier inconnu, jamais inventé)."""
    if not isinstance(item, str) or not item.startswith("minecraft:"):
        return None
    name = item.split(":", 1)[1]
    for kind in WEAPON_KINDS:
        if name.endswith("_" + kind):
            tier = name[: -len(kind) - 1]
            return tier if tier in WEAPON_TIERS else None
    return None


def weapon_score(item, tags=None):
    """Rang d'un objet comme arme : ``(famille, palier)`` croissants ; ``(0, 0)`` pour la main vide ou un objet qui
    n'est pas une arme ; ``None`` pour une arme dont le palier est inconnu (jamais comparée)."""
    kind = weapon_kind(item, tags)
    if kind is None:
        return (0, 0)
    tier = weapon_tier(item)
    if tier is None:
        return None
    return (WEAPON_KINDS.index(kind) + 1, WEAPON_TIERS.index(tier) + 1)


def hit_interval(item, tags=None):
    """Recharge à attendre après un coup porté avec ``item`` (hache plus lente ; sinon ``HIT_INTERVAL``)."""
    return AXE_INTERVAL if weapon_kind(item, tags) == "axe" else HIT_INTERVAL


@dataclass(frozen=True)
class WeaponChoice:
    """``status`` : ``keep`` (garder l'objet tenu) ou ``change`` (tenir ``item`` par ``hold_item``) ; ``reason`` :
    ``held_unknown``, ``hotbar_unreadable``, ``held_weapon_unknown_tier``, ``held_best``, ``no_weapon``, ``better``,
    ``disabled``."""

    status: str
    reason: str
    held: str | None
    item: str | None = None

    def to_dict(self):
        return {"status": self.status, "reason": self.reason, "held": self.held, "item": self.item}


def choose_weapon(*, held_known, held, items, tags=None, enabled=True):
    """Meilleure arme lue parmi ``items`` (objets **identifiés** de la barre rapide ; ``None`` : barre illisible),
    comparée à l'objet tenu ``held`` (``None`` : main vide ; ``held_known`` faux : inconnu). Changement seulement vers
    une arme strictement meilleure et de palier connu ; ordre stable (première case d'abord)."""
    if not enabled:
        return WeaponChoice("keep", "disabled", held)
    if not held_known:
        return WeaponChoice("keep", "held_unknown", None)
    if items is None:
        return WeaponChoice("keep", "hotbar_unreadable", held)
    current = weapon_score(held, tags)
    if current is None:
        return WeaponChoice("keep", "held_weapon_unknown_tier", held)
    best, best_score = None, None
    for item in items:
        score = weapon_score(item, tags) if isinstance(item, str) else None
        if score is None or score[0] == 0:
            continue
        if best_score is None or score > best_score:
            best, best_score = item, score
    if best is None:
        return WeaponChoice("keep", "held_best" if current[0] else "no_weapon", held)
    if best_score <= current:
        return WeaponChoice("keep", "held_best", held)
    return WeaponChoice("change", "better", held, best)


# -- réacquisition ----------------------------------------------------------------------------------------------------

def _wrap(yaw):
    return (yaw + 180.0) % 360.0 - 180.0


def reacquire_plan(yaw, pitch, *, looks=REACQUIRE_LOOKS, step=REACQUIRE_STEP, max_yaw=REACQUIRE_YAW,
                   max_pitch=REACQUIRE_PITCH):
    """Orientations absolues ``(lacet, tangage)`` à essayer, en spirale autour de ``(yaw, pitch)`` : au plus ``looks``,
    écarts multiples de ``step`` (5 à 10°) dans ±``max_yaw`` et ±``max_pitch`` ; tangage borné à ±``PITCH_BOUND``,
    orientations en double écartées."""
    if any(type(v) not in (int, float) or v != v for v in (yaw, pitch, step)) or not 5.0 <= step <= 10.0:
        raise Uncertain("Réacquisition : orientation finie et pas de 5 à 10° attendus.")
    if type(looks) is not int or looks < 0:
        raise Uncertain("Réacquisition : nombre de regards entier attendu.")
    plan, seen = [], {(round(_wrap(yaw), 3), round(max(-PITCH_BOUND, min(PITCH_BOUND, pitch)), 3))}
    for dyaw, dpitch in _SPIRAL:
        if len(plan) >= looks:
            break
        offset_yaw, offset_pitch = dyaw * step, dpitch * step
        if abs(offset_yaw) > max_yaw or abs(offset_pitch) > max_pitch:
            continue
        bounded = max(-PITCH_BOUND, min(PITCH_BOUND, pitch + offset_pitch))
        target = (round(_wrap(yaw + offset_yaw), 3), round(bounded, 3))
        if target in seen:
            continue
        seen.add(target)
        plan.append(target)
    return tuple(plan)


def chase_centre(seen, position, yaw, bob=0.0):
    """Direction ``(lacet, tangage)`` où chercher la cible perdue de vue depuis ``seen``, dernière lecture qui la
    montrait : ``(position, lacet, tangage)``. Elle y est supposée à ``CHASE_REACH`` blocs, et le regard vise ce point
    depuis la place lue. Vu en jeu, sous l'eau : un coup reçu porte le joueur 1,5 bloc en arrière et 1,3 plus haut ; la
    cible reste 25 à 35° sous l'ancien regard. Un coup porté la repousse elle-même hors de portée. ``bob`` : écart de
    hauteur, en blocs, qui n'est que le balancement d'un nageur à la surface ; il aura changé avant la lecture."""
    height = seen[0][1] if abs(position[1] - seen[0][1]) <= bob else position[1]
    eye = seen[0][0], seen[0][1] + STANDING_EYE, seen[0][2]
    point = tuple(a + CHASE_REACH * b for a, b in zip(eye, direction(seen[1], seen[2]), strict=True))
    return angles_to((position[0], height + STANDING_EYE, position[2]), point, yaw)


def chase_look(centre, offset):
    """Orientation absolue d'un pas ``offset`` de ``CHASE_LOOKS`` autour de ``centre``."""
    pitch = max(-PITCH_BOUND, min(PITCH_BOUND, centre[1] + offset[1] * REACQUIRE_STEP))
    return round(_wrap(centre[0] + offset[0] * REACQUIRE_STEP), 3), round(pitch, 3)


# -- machine d'état ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Sight:
    """Ce que le combat retient d'une lecture complète : vue de jeu, entité visée (``target_known`` faux : ligne
    illisible, jamais prise pour « rien »), constantes vitales, fraîcheur (âge sous la borne au moment de décider)."""

    game_view: bool
    target_known: bool
    target_entity: str | None
    vitals: dict | None = None
    fresh: bool = True


@dataclass(frozen=True)
class FightResult:
    status: str
    reason: str
    entity: str
    hits: int = 0
    missed: int = 0
    seconds: float = 0.0
    looks: int = 0
    reacquired: int = 0
    weapon: dict | None = None
    damage_taken: dict | None = None
    limits: dict | None = None

    def to_dict(self):
        return {"status": self.status, "reason": self.reason, "entity": self.entity, "hits": self.hits,
                "missed": self.missed, "seconds": round(self.seconds, 3), "looks": self.looks,
                "reacquired": self.reacquired, "weapon": self.weapon, "damage_taken": self.damage_taken,
                "limits": self.limits, "proves": "visée seulement (dégâts infligés et mort non prouvables)"}


@dataclass
class FightMachine:
    """Décisions d'un combat ; l'appelant lit, clique et regarde. ``decide`` : ``hit`` (lecture récente, vue de jeu,
    entité visée = ``entity``), ``reread`` (lecture trop ancienne), ``reacquire`` (entité non visée : recherche bornée)
    ou ``stop`` (``status`` posé). Pendant une recherche, ``seen`` juge chaque lecture et ``search_end`` conclut."""

    entity: str
    started_at: float
    limits: FightLimits = field(default_factory=FightLimits)
    survival: object = DEFAULT_SURVIVAL
    health_before: int | None = None
    hits: int = 0
    missed: int = 0
    looks: int = 0
    reacquired: int = 0
    status: str | None = None
    reason: str | None = None
    health_after: int | None = None

    def stop(self, status, reason=None):
        if self.status is None:
            self.status, self.reason = status, reason or status
        return "stop"

    def _guards(self, sight, now):
        """Arrêt commun à toute lecture : vue perdue, santé sous le seuil, durée épuisée ; ``None`` sinon."""
        vitals = vitals_of(sight.vitals) if sight.vitals is not None else None
        health = points(vitals, "health")
        if health is not None:
            self.health_after = health
        if not sight.game_view:
            return self.stop("view_lost")
        if vitals_block(vitals, self.survival) == "low_health":
            return self.stop("low_health")
        if now - self.started_at >= self.limits.max_seconds:
            return self.stop("max_seconds")
        return None

    def decide(self, sight, now):
        if self.status is not None:
            return "stop"
        if self._guards(sight, now) is not None:
            return "stop"
        if self.hits >= self.limits.max_hits:
            return self.stop("max_hits")
        if not sight.fresh:
            return "reread"
        if sight.target_known and sight.target_entity == self.entity:
            return "hit"
        self.missed += 1  # un coup dû n'est pas tiré faute de cible
        return "reacquire"

    def hit(self):
        self.hits += 1

    def seen(self, sight, now, *, aligned=True):
        """Lecture après un regard de recherche : ``found`` (entité visée), ``stop`` (garde), ``absent`` (lecture
        lisible sans l'entité, regard prouvé), ``unknown`` (regard non prouvé ou ligne illisible)."""
        self.looks += 1
        if self._guards(sight, now) is not None:
            return "stop"
        if sight.target_known and sight.target_entity == self.entity:  # F3 le montre : visée prouvée par la lecture
            self.reacquired += 1
            return "found"
        return "absent" if aligned and sight.target_known else "unknown"

    def search_end(self, verdicts):
        """Fin d'une recherche sans réacquisition : ``gone`` si chaque regard prévu a été prouvé et sa lecture lisible
        sans l'entité ; sinon ``lost_target`` (non prouvée disparue : rendre la main)."""
        if verdicts and all(verdict == "absent" for verdict in verdicts):
            return self.stop("gone", "not_reacquired")
        return self.stop("lost_target", "search_inconclusive")

    def result(self, *, seconds, weapon=None, status=None, reason=None):
        damage = None
        if self.health_before is not None and self.health_after is not None:
            damage = {"health_before": self.health_before, "health_after": self.health_after,
                      "lost": max(0, self.health_before - self.health_after)}
        return FightResult(status or self.status or "uncertain", reason or self.reason or "interrupted", self.entity,
                           self.hits, self.missed, seconds, self.looks, self.reacquired, weapon, damage,
                           self.limits.to_dict())


__all__ = [
    "AXE_INTERVAL", "HIT_INTERVAL", "MAX_HITS", "MAX_HITS_CAP", "MAX_SECONDS", "MAX_SECONDS_CAP", "REACQUIRE_LOOKS",
    "REACQUIRE_PITCH", "REACQUIRE_STEP", "REACQUIRE_YAW", "STOP_STATUSES", "WEAPON_KINDS", "WEAPON_TIERS",
    "FightLimits", "FightMachine", "FightResult", "Sight", "WeaponChoice", "choose_weapon", "fight_limits",
    "hit_interval", "chase_centre", "chase_look", "reacquire_plan", "weapon_kind", "weapon_score", "weapon_tier",
]
