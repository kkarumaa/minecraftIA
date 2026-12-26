"""Combat tête sous l'eau : décisions pures (SUB-03, docs/eau-et-bateaux.md, tâche D8). Aucune capture, aucune entrée :
``runtime.screen_immersed`` lit et tient les touches ; coups et recherche restent jugés par ``combat.FightMachine``.

**Le repli d'abord.** Un coup n'est permis que si, à cette lecture, un repli est prouvé et tient dans l'air restant :

- **remontée** (``surface_way``) : toutes les colonnes que le corps toucherait, dérive et marge comprises, sont de l'eau
  vue et découverte ; durée de ``dive.return_time``, le calcul d'A3 ;
- sinon **retraite de l'appelant** (``ImmersedOffer.retreat``), dont il donne lui-même la durée.

**L'air.** Limite d'A3 depuis la dernière preuve de tête sortie, ou respiration aquatique prouvée. Une seule lecture
perdue, un air, une santé ou un effet devenus inconnus arrêtent le combat (``ImmersedWatch``).

Toutes les bornes sont **à qualifier** en jeu.
"""

import math
from dataclasses import dataclass

from .air_watch import AirWatch
from .dive import DEFAULT_DIVE_LIMITS, ascent_refusal, body_columns, climb_time, return_time
from .state import Uncertain
from .swim import DEFAULT_SWIM_LIMITS, DriftMeter, flat, head_out, surface_level
from .water_combat import FIGHT

SURFACE, CALLER = "surface", "caller"  # repli : remontée, ou retraite fournie par l'appelant
DRIFT_KEPT = 64  # lectures gardées pour mesurer la dérive


@dataclass(frozen=True)
class ImmersedLimits:
    margin: float = 0.25  # blocs d'eau libre exigés autour du corps, sur toute la remontée
    gap_seconds: float = 0.25  # s prévues entre deux lectures jugées : bande de l'entité visée, regard tourné
    admit_seconds: float = 1.5  # s au plus pour mesurer la dérive avant la première entrée
    recoil_seconds: float = 0.7  # s pendant lesquelles un coup reçu pousse encore le joueur (mesuré : 0,08 à 0,55 s)
    pause: float = 0.01  # s entre deux lectures, sans touche tenue

    def __post_init__(self):
        if not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in vars(self).values()):
            raise Uncertain("Bornes du combat immergé invalides.")


DEFAULT_IMMERSED = ImmersedLimits()


@dataclass(frozen=True)
class ImmersedOffer:
    """Ce que l'appelant fournit pour **un** combat.

    ``out_at`` : heure (horloge des entrées) de sa dernière preuve de tête à l'air ; ``None`` : aucune. ``retreat`` :
    ``seconds(position, heure)`` rend la durée, au pire, depuis l'ordre de repli jusqu'à l'air prouvé, ou ``None`` si la
    retraite n'est plus garantie ; ``run(nageur)`` l'exécute et rend ``head_out`` ou un motif."""

    out_at: float | None = None
    retreat: object = None


@dataclass(frozen=True)
class Way:
    kind: str
    seconds: float
    level: int | None = None


def surface_way(terrain, fluids, position, drift, *, dive=DEFAULT_DIVE_LIMITS, swim=DEFAULT_SWIM_LIMITS,
                limits=DEFAULT_IMMERSED):
    """``Way`` de la remontée droite si elle est prouvée libre et tient dans sa borne (``rise_seconds``), sinon
    ``None``. Sous la surface, vue, l'eau déduite (D10) suffit, comme pour la plongée qui y a mené : sans elle, aucun
    combat n'était admis au fond d'une eau de quatre blocs (vu en jeu)."""
    level = surface_level(terrain, fluids, position)
    if level is None:
        return None
    y, (x, z) = position[1], flat(position)
    climb = climb_time(y, level, dive, swim)
    if climb > swim.rise_seconds:
        return None
    steps, columns = max(1, math.ceil(math.hypot(*drift) * climb / 0.1)), set()
    for i in range(steps + 1):
        here = x + drift[0] * climb * i / steps, z + drift[1] * climb * i / steps
        for dx in (-limits.margin, limits.margin):
            for dz in (-limits.margin, limits.margin):
                columns |= body_columns((here[0] + dx, here[1] + dz))
    if ascent_refusal(terrain, fluids, columns, min(math.floor(y), level), level, deduced=True) is not None:
        return None
    return Way(SURFACE, return_time(y, level, dive, swim), level)


def caller_way(retreat, position, now, *, swim=DEFAULT_SWIM_LIMITS):
    """``Way`` de la retraite de l'appelant, une lecture de décision en plus ; ``None`` si elle n'est pas garantie."""
    seconds = None if retreat is None else retreat.seconds(position, now)
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
        return None
    return Way(CALLER, seconds + swim.max_age)


class ImmersedWatch:
    """Jugement de chaque lecture : ``fight``, ou le motif de l'arrêt. ``ways(position, dérive, heure)`` : ``Way`` du
    repli garanti à cette lecture, ou ``None`` ; ``breath(heure)`` : fin de la respiration aquatique prouvée, ou
    ``None``. ``aimed`` : la dernière lecture de la cible la montrait (tenu par l'appelant)."""

    breaths = 0  # champ du compte rendu de D2 : ici, le combat ne se suspend jamais pour respirer

    def __init__(self, *, zone_ok, min_health, max_dive, ways, out_at=None, breath=None, swim=DEFAULT_SWIM_LIMITS,
                 limits=DEFAULT_IMMERSED, hurt_ok=False):
        self.hurt_ok = hurt_ok  # coup d'une autre créature admis : seul le seuil de santé arrête
        self.zone_ok, self.min_health, self.max_dive, self.ways = zone_ok, min_health, max_dive, ways
        self.breath, self.swim = breath or (lambda now: None), swim
        self.air, self.aimed, self.health, self.breathing = AirWatch(out_at), True, None, False
        self.previous, self.gap, self.way = None, limits.gap_seconds, None
        self.meter, self.drift = DriftMeter(swim), None
        self.recoil_seconds, self.pushed_until = limits.recoil_seconds, -math.inf

    def step(self, reading, now):
        if self.previous is not None:
            self.gap = max(self.gap, now - self.previous)  # une étape plus lente que prévu : la réserve la suit
        self.previous = now
        if not reading.usable:
            return "unreadable"
        if now - reading.at > self.swim.max_age:
            return "stale"
        hurt = reading.health is not None and self.health is not None and reading.health < self.health
        self.health = reading.health if reading.health is not None else self.health
        self._drift(reading, hurt)
        self.way = self.ways(reading.position, self.drift or (0.0, 0.0), now)
        return self._air(reading, now) or self._body(reading, hurt) or FIGHT

    def _drift(self, reading, hurt):
        """Dérive de l'eau. Le recul d'un coup reçu n'en est pas une : la mesure repart une fois le recul fini,
        l'ancienne valeur reste. La santé baisse avant que le joueur bouge : repartir aussitôt lisait 3,6 blocs/s de
        courant et rompait chaque combat au premier coup reçu (vu en jeu)."""
        if hurt:
            self.pushed_until = reading.at + self.recoil_seconds
        if reading.at < self.pushed_until:
            self.meter = DriftMeter(self.swim)
            return
        self.meter.add(reading)
        del self.meter.seen[:-DRIFT_KEPT]
        found = self.meter.value()
        self.drift = self.drift if found is None else found

    def _air(self, reading, now):
        way, ends = self.way, self.breath(now)
        if way is not None and way.kind == SURFACE and head_out(reading.position, way.level, self.swim.head_margin):
            self.air.step(reading.at, True)
        if self.breathing and ends is None:
            return "breathing_lost"
        self.breathing = ends is not None
        air = self.air.judge(reading.air, now, breathing=self.breathing)
        proven = [] if self.air.out_at is None else [self.air.out_at + self.max_dive]
        proven += [] if ends is None else [ends]
        if air is None or not proven:
            return "air_unknown"
        if air <= self.swim.low_air:
            return "low_air"
        if way is None:
            return "no_retreat"
        return "dive_timeout" if now + self.gap + way.seconds > max(proven) else None

    def _body(self, reading, hurt):
        if not self.zone_ok(reading.position):
            return "out_of_zone"
        if reading.health is None:
            return "health_unknown"
        if reading.health < self.min_health:
            return "low_health"
        return "hurt_unseen" if hurt and not self.aimed and not self.hurt_ok else None


__all__ = ["CALLER", "DEFAULT_IMMERSED", "SURFACE", "ImmersedLimits", "ImmersedOffer", "ImmersedWatch", "Way",
           "caller_way", "surface_way"]
