"""Glace : décisions pures (DIF-03, docs/eau-et-bateaux.md, tâche B1). Aucune capture, aucune entrée.

- ``stopping_distance`` : distance d'arrêt d'un marcheur selon le bloc du sol ; les trajets à pied l'appelleront en B3.
- ``plan_under`` : sous la glace, un trou de sortie **connu** est exigé avant de s'engager ; la durée admise couvre
  l'aller **et** le retour au trou de départ, si la voie se révèle fermée juste avant la sortie.
- ``ice_exit`` : joueur déjà sous la glace. Trou connu le plus proche, sinon la glace au-dessus de lui, seulement si la
  permission de cassage de la session l'accorde.
"""

import math
from dataclasses import dataclass

from .bubbles import PULLS, column_kind
from .screen_walk import swept_columns
from .state import Uncertain
from .swim import SwimRefused, center, column_of, flat, swimmable
from .terrain import SOLID
from .water_map import near_lava, water_known

# Constantes supposées, toutes **à qualifier** en jeu. Glissance d'un bloc (vanilla, de mémoire) : la vitesse au sol est
# multipliée par ``glissance * 0,91`` à chaque pas de 1/20 s.
SLIPPERINESS = {"minecraft:ice": 0.98, "minecraft:packed_ice": 0.98, "minecraft:frosted_ice": 0.98,
                "minecraft:blue_ice": 0.989}
NORMAL_SLIP, AIR_DRAG, TICK = 0.6, 0.91, 0.05
# s : âge admis d'une lecture avant le relâchement (30 lectures par seconde, un pas du jeu). Mesuré (1.20.6) : arrêt en
# 0,55 bloc à 1,36 bloc/s sur la glace, 0,62 à 1,02 sur la bleue. À 0,25 s, le joueur s'arrêtait 0,64 bloc avant le but.
REACTION = 0.1
STOP_MARGIN = 0.1  # blocs
# Cassage appris à terre, puis fait sous l'eau et sans appui au sol. Mesuré (1.20.6, pioche en fer) : 0,11 puis 3,4 s.
# Un outil enchanté pour l'eau irait plus vite : la durée est surestimée, jamais l'inverse.
UNDERWATER_SLOWDOWN = 32.0


@dataclass(frozen=True)
class IceLimits:
    speed: float = 1.8  # blocs/s sous la glace. Mesuré (1.20.6) : 1,95 établie, 1,8 sur 4 blocs depuis l'arrêt
    reserve: float = 2.4  # s : passage sous le bord, relâchement, remontée dans le trou et preuve de tête sortie
    entry: float = 0.35  # blocs hors du centre du trou avant de remonter sous la glace
    clearance: float = 0.3  # blocs entre la tête et la glace pour passer le bord
    under_edge: float = 1.5  # s : descente et passage du bord, avant une glace à casser
    aim_seconds: float = 1.5  # s : arrêt sous la glace, regard à la verticale et relecture du bloc visé
    break_seconds: float = 12.0  # appui maximal pour casser la glace au-dessus de la tête
    reach: float = 6.0  # blocs : trou connu cherché autour du joueur

    def __post_init__(self):
        if not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in vars(self).values()):
            raise Uncertain("Bornes sous la glace invalides.")


DEFAULT_ICE_LIMITS = IceLimits()


def is_ice(block):
    return isinstance(block, str) and block in SLIPPERINESS


def stopping_distance(speed, block):
    """Blocs parcourus entre la dernière lecture à ``speed`` blocs/s et l'arrêt, toutes touches relâchées, sur
    ``block``. Bloc non identifié : le plus glissant connu. Surestimée : réaction et marge comprises."""
    if type(speed) not in (int, float) or not math.isfinite(speed) or speed < 0:
        raise Uncertain("Distance d'arrêt : vitesse invalide.")
    if speed == 0:
        return 0.0
    slip = max(SLIPPERINESS.values()) if not block else SLIPPERINESS.get(block, NORMAL_SLIP)
    return speed * (REACTION + TICK / (1 - slip * AIR_DRAG)) + STOP_MARGIN


def ceiling(terrain, fluids, position):
    """Hauteur de la glace connue au-dessus d'un joueur dont les pieds sont dans une eau vue ou déduite, comme toute
    l'eau jusqu'à elle ; ``None`` sinon."""
    x, z = column_of(position)
    y = math.floor(position[1])
    if not water_known(fluids, (x, y, z), True):
        return None
    while water_known(fluids, (x, y, z), True):
        y += 1
    cell = terrain.get((x, y, z))
    return y if cell is not None and cell.state == SOLID and not cell.contradictions and is_ice(cell.block) else None


def under_refusal(terrain, fluids, position, column, level):
    """Motif qui interdit de glisser droit sous la glace de ``level`` jusqu'à ``column``, ou ``None`` : les deux cases
    que le corps occupe sous la glace doivent être de l'eau vue ou déduite par un regard passé dans un trou (sous la
    glace, F3 n'en nomme jamais d'autre), sans lave ni fond qui aspire."""
    start, end = flat(position), center(column)
    if math.dist(start, end) < 1e-6:
        return None
    for x, z in sorted(swept_columns((start[0], position[1], start[1]), end)):
        cells = [(x, level - 1, z), (x, level - 2, z)]
        if any(near_lava(fluids, (x, y, z)) for y in range(level - 4, level)):  # l'élan peut porter plus bas
            return "hazard_on_path"
        known = [terrain.get(cell) for cell in cells]
        if any(cell is not None and cell.state == SOLID for cell in known):
            return "path_blocked"
        if not all(water_known(fluids, cell, True) for cell in cells):
            return "unseen_on_path"
        if column_kind(terrain, fluids, (x, z), level - 1, True) == PULLS:
            return "pull_on_path"
    return None


def under_time(length, limits=DEFAULT_ICE_LIMITS):
    """Durée au pire : aller jusqu'au bout, voie fermée, retour au trou de départ, remontée."""
    return 2 * length / limits.speed + limits.reserve


def underwater_break_time(learned):
    """Durée estimée pour casser sous l'eau, sans appui au sol, ce qui a pris ``learned`` s à terre avec l'outil en
    main ; ``None`` si rien n'est appris : jamais de délai par défaut, il ferait compter sur une sortie inconnue."""
    if type(learned) not in (int, float) or not math.isfinite(learned) or learned <= 0:
        return None
    return learned * UNDERWATER_SLOWDOWN


def plan_under(terrain, fluids, position, column, level, max_seconds, limits=DEFAULT_ICE_LIMITS, *,
               may_break=lambda cell, block: "breaking_not_permitted", break_time=lambda block: None):
    """Glace à casser à l'arrivée, ou ``None`` si un trou y est connu ; ``SwimRefused`` avant toute entrée sinon.

    Sortie par cassage : seulement avec la permission de la session et une durée **connue** (``break_time(bloc)``, outil
    en main). Elle s'ajoute alors à l'aller, au retour au trou de départ, à la visée et à la marge de remontée : le tout
    doit tenir dans ``max_seconds``."""
    cell, extra = None, 0.0
    if not swimmable(terrain, fluids, column, level):
        cell = column[0], level, column[1]
        known = terrain.get(cell)
        ice = known is not None and known.state == SOLID and not known.contradictions and is_ice(known.block)
        code = may_break(cell, known.block) if ice else "no_ice"
        if code is not None:
            raise SwimRefused("no_exit_hole", f"aucun trou de sortie connu à l'arrivée, ni glace cassable ({code}).")
        seconds = break_time(known.block)
        if seconds is None:
            raise SwimRefused("break_time_unknown", "durée de cassage de la glace inconnue avec l'objet tenu : on ne "
                                                    "s'engage pas en comptant dessus.")
        extra = limits.under_edge + limits.aim_seconds + seconds
    length = math.dist(flat(position), center(column))
    if length < 1.2:
        raise SwimRefused("too_close", "le trou de sortie touche la place du joueur : la nage suffit.")
    code = under_refusal(terrain, fluids, position, column, level)
    if code is not None:
        raise SwimRefused(code, "le passage sous la glace n'est pas libre et entièrement vu.")
    seconds = under_time(length, limits) + extra
    if seconds > max_seconds:
        raise SwimRefused("dive_too_long", f"passage estimé à {seconds:.1f} s, retour et cassage éventuel compris, "
                                           f"pour {max_seconds:g} s admises (water.max_dive_seconds).")
    return cell


def nearest_hole(terrain, fluids, position, level, limits=DEFAULT_ICE_LIMITS):
    """Trou connu le plus proche atteignable en ligne droite sous la glace, ou ``None``."""
    found = []
    for x, y, z in fluids.cells:
        if y != level or not swimmable(terrain, fluids, (x, z), level):
            continue
        length = math.dist(flat(position), center((x, z)))
        if length <= limits.reach and under_refusal(terrain, fluids, position, (x, z), level) is None:
            found.append((length, (x, z)))
    return min(found)[1] if found else None


def ice_exit(terrain, fluids, position, level, may_break, limits=DEFAULT_ICE_LIMITS):
    """``("hole", colonne)``, ou ``("break", case)`` si ``may_break(case, bloc)`` rend ``None`` ; sinon ``SwimRefused``
    avec le motif de la permission."""
    hole = nearest_hole(terrain, fluids, position, level, limits)
    if hole is not None:
        return "hole", hole
    x, z = column_of(position)
    cell = (x, level, z)
    code = may_break(cell, terrain.get(cell).block)
    if code is not None:
        raise SwimRefused(code, "aucun trou de sortie connu, et la session ne permet pas de casser cette glace.")
    return "break", cell


__all__ = ["DEFAULT_ICE_LIMITS", "IceLimits", "ceiling", "ice_exit", "is_ice", "nearest_hole", "plan_under",
           "stopping_distance", "under_refusal", "under_time", "underwater_break_time"]
