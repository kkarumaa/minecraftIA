"""Combat dans l'eau : décisions pures (SUB-03 ; docs/eau-et-bateaux.md, tâche D2). Aucune capture, aucune entrée :
``runtime.screen_water_combat`` lit et tient les touches. Les coups, leur nombre, la durée et la recherche de la cible
restent jugés par ``combat.FightMachine``, comme à terre. Ce module ajoute ce que l'eau impose :

- **créatures** : seules les créatures hostiles connues (``HOSTILE``) sont frappées depuis l'eau, en plus de la
  permission ``fighting`` ;
- **respirer d'abord** (``FightWatch``) : air bas, non lu, ou lu plein après une trop longue immersion : aucun coup
  avant une lecture montrant la tête sortie et l'air remonté ;
- **attaque à distance** (trident d'un noyé, rayon d'un gardien) : F3 ne montre une entité qu'à portée de coup. Un coup
  reçu alors que la dernière lecture ne montre pas la cible (``hurt_unseen``) fait fuir ; rien n'est jamais poursuivi ;
- **fuite** (``escape_goal``, ``FleeWatch``) : surface d'abord, puis berge connue si le danger est la santé.

Toutes les bornes sont **à qualifier** en jeu.
"""

from dataclasses import dataclass

from .air_watch import AirWatch
from .combat import FightResult
from .swim import DEFAULT_SWIM_LIMITS, NOT_SURFACED, SafetyWatch, head_out

FIGHT, HOLD, BREATHE = "fight", "hold", "breathe"  # frapper permis ; lecture insuffisante ; respirer d'abord

# Créatures hostiles vanilla. Les neutres (enderman, piglin, dauphin…) et les entités de mods n'y sont pas : refusées.
HOSTILE = frozenset(f"minecraft:{name}" for name in (
    "drowned", "guardian", "elder_guardian", "zombie", "husk", "zombie_villager", "skeleton", "stray", "bogged",
    "wither_skeleton", "creeper", "spider", "cave_spider", "witch", "slime", "magma_cube", "phantom", "pillager",
    "vindicator", "evoker", "illusioner", "ravager", "vex", "silverfish", "endermite", "blaze", "breeze", "ghast",
    "hoglin", "zoglin", "piglin_brute", "shulker", "warden"))

LOST = frozenset({"unreadable", "stale", "out_of_zone"})
BANK_REASONS = frozenset({"low_health", "hurt_unseen"})  # la surface ne protège pas : gagner une berge
SURFACE_REASONS = frozenset({"low_air", "air_unknown", "health_unknown", NOT_SURFACED})
FLEE_AGAIN = frozenset({"low_air", "head_under"})  # fuite coupée pour respirer : reprise, dans la même durée


@dataclass(frozen=True)
class WaterFightLimits:
    """Bornes propres à l'eau, toutes **à qualifier** : aucune n'a été mesurée."""

    resume_air: int = 16  # points d'air lus, tête sortie, avant de reprendre le combat
    breath_seconds: float = 10.0  # s au plus pour retrouver cet air, tête sortie
    flee_seconds: float = 30.0  # durée totale d'une fuite vers une berge
    flee_tries: int = 3
    sight_age: float = 0.5  # s : âge de la lecture montrant la cible, juste avant l'appui
    weapon_reads: int = 3  # lectures au plus pour prouver l'arme en main


DEFAULT_WATER_FIGHT = WaterFightLimits()


def entity_refusal(entity):
    """``not_hostile`` si ``entity`` n'est pas une créature hostile connue, sinon ``None``."""
    return None if entity in HOSTILE else "not_hostile"


class FightWatch:
    """Jugement de chaque lecture pendant le combat : ``fight``, ``hold``, ``breathe``, ou un motif d'arrêt. ``aimed`` :
    la dernière lecture complète montrait la cible (tenu par l'appelant)."""

    def __init__(self, now, level, *, zone_ok, min_health, limits=DEFAULT_SWIM_LIMITS, water=DEFAULT_WATER_FIGHT):
        self.safety = SafetyWatch(now, zone_ok=zone_ok, min_health=0, limits=limits)
        self.level, self.min_health, self.limits, self.water = level, min_health, limits, water
        self.air = AirWatch()  # aucune preuve encore de tête sortie : un air lu plein sous l'eau est inconnu
        self.health, self.health_at, self.aimed = None, now, True
        self.breathing_since, self.surfaced, self.breaths = None, False, 0

    def step(self, reading, now):
        self.safety.health, self.safety.health_at = None, now  # santé et air sont jugés ici, pas par la nage
        why = self.safety.step(reading, now)
        if why in LOST:
            return why
        if not reading.usable:
            return HOLD
        out = head_out(reading.position, self.level)
        self.air.step(reading.at, out)
        health = self._judge_health(reading, now)
        if health not in (None, HOLD):
            return health
        return self._judge_air(reading, now, out) or health or FIGHT

    def _judge_health(self, reading, now):
        if reading.health is None:
            return "health_unknown" if now - self.health_at > self.limits.vitals_blind else HOLD
        hurt = self.health is not None and reading.health < self.health
        self.health, self.health_at = reading.health, reading.at
        if reading.health < self.min_health:
            return "low_health"
        return "hurt_unseen" if hurt and not self.aimed else None

    def _judge_air(self, reading, now, out):
        air = self.air.judge(reading.air, now)
        if self.breathing_since is None:
            if air is not None and air > self.limits.low_air:
                return None
            self.breathing_since, self.surfaced = now, False
            self.breaths += 1
        self.surfaced = self.surfaced or out
        if out and air is not None and air >= self.water.resume_air:
            self.breathing_since = None
            return None
        waited = now - self.breathing_since
        if not self.surfaced and waited > self.limits.rise_seconds:
            return NOT_SURFACED
        if waited > self.water.breath_seconds:
            return "air_unknown" if air is None else "low_air"
        return BREATHE


class FleeWatch(SafetyWatch):
    """Surveillance d'une fuite : les coups reçus et la santé basse, qui arrêtent un nageur, n'arrêtent pas un joueur
    qui fuit. Air, tête, zone et lisibilité restent gardés. ``until`` : ``time_spent`` après cette heure."""

    def __init__(self, now, *, zone_ok, until, limits=DEFAULT_SWIM_LIMITS):
        super().__init__(now, zone_ok=zone_ok, min_health=0, limits=limits)
        self.until = until

    def step(self, reading, now):
        self.health, self.health_at = None, now
        return super().step(reading, now) or ("time_spent" if now > self.until else None)


def escape_goal(status, banks):
    """Issue à gagner après l'arrêt ``status``, la tête ressortant toujours d'abord : ``bank`` si le danger est la santé
    et qu'une berge connue est accessible, ``surface`` sinon ; ``None`` si le combat n'est pas abandonné."""
    if status in BANK_REASONS:
        return "bank" if banks else "surface"
    return "surface" if status in SURFACE_REASONS else None


@dataclass(frozen=True)
class WaterFightResult(FightResult):
    """Compte rendu ``fight`` d'un combat dans l'eau. ``in_water`` : ``None`` si rien ne le prouve ; ``breaths`` :
    combats suspendus pour respirer ; ``escape`` : ``{goal, status, reason, bank}`` d'un combat abandonné."""

    in_water: bool | None = None
    head_out: bool | None = None
    breaths: int = 0
    escape: dict | None = None

    def to_dict(self):
        return {**super().to_dict(), "in_water": self.in_water, "head_out": self.head_out, "breaths": self.breaths,
                "escape": self.escape}


__all__ = ["BANK_REASONS", "BREATHE", "DEFAULT_WATER_FIGHT", "FIGHT", "FLEE_AGAIN", "HOLD", "HOSTILE",
           "SURFACE_REASONS", "FightWatch", "FleeWatch", "WaterFightLimits", "WaterFightResult", "entity_refusal",
           "escape_goal"]
