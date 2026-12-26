"""Monument sous-marin : décisions pures (SUB-06, docs/eau-et-bateaux.md, tâche D5). Aucune capture, aucune entrée :
``runtime.screen_monument`` lit et presse, ``monument_run`` mène le but.

- ``recognize`` : le monument n'est cru que par des blocs **lus** ;
- ``site_refusal`` : place posée et blocs demandés contre elle, tous lus ;
- ``stays`` : étapes d'un trajet, avec leur durée **maximale** annoncée à D7 ;
- ``plan_raid`` : trajet, nombre de blocs et durée d'effet nécessaires, calculés avant toute entrée par la règle de
  temps de D7 et D9 (``breath_trip.time_refusal``).

Toutes les bornes sont **à qualifier** en jeu.
"""

import math
from dataclasses import dataclass

from .breath_trip import (
    DEFAULT_TRIP_LIMITS,
    DETAILS,
    Effect,
    Stay,
    plan_trip,
    time_refusal,
    way_doubts,
    way_seconds,
)
from .cave import pocket_refusal, under
from .closer import around
from .effects import DIVE_MARGIN, DURATION_MAX_AGE
from .screen_target import aim_angles, eye_position
from .swim import SwimRefused
from .terrain import PROBE_RANGE, SOLID
from .water_map import SIDES, USABLE, crossed_to, is_ground, surface, water_known

GUARDIANS = ("minecraft:guardian", "minecraft:elder_guardian")
# Reconnaissance : blocs que le jeu ne pose que dans un monument (de mémoire). Une construction de joueur l'imite.
FAMILY = frozenset({"minecraft:prismarine", "minecraft:prismarine_bricks", "minecraft:dark_prismarine",
                    "minecraft:sea_lantern"})
NEAR = 8  # blocs, sur chaque axe, autour de la place de travail
MIN_SEEN, MIN_KINDS = 6, 2  # blocs de la famille lus, et sortes différentes

MAX_TARGETS = 8  # blocs par demande
# Cassage d'un bloc : regard et immobilité, appui, preuve, ramassage.
AIM_SECONDS = 4.0
PRESS_SECONDS = 8.0  # borne imposée à l'appui de ``break_block`` (``ScreenControl.press_bound``)
PRESS_SLACK = 1.0  # tolérance propre de l'appui : lecture perdue, relâchement
PROOF_SECONDS = 2.5  # lectures complètes avant et après l'appui, stabilisation d'un serveur comprise
GATHER_SECONDS = 1.5  # sur place après un cassage : l'objet se ramasse après un court délai
# Gardiens : tour du regard, puis un combat au plus.
SWEEP_SECONDS = 12.0
ADMIT_SECONDS = 3.0  # lecture complète, repérage de l'entité et mesure de la dérive avant le premier coup
FIGHT_SECONDS = 15
FIGHT_HITS = 20
FIGHT_SLACK = 2.0  # dernier coup et dernier regard après la durée du combat
SWEEP_STEP = 30.0  # degrés
SWEEP_PITCHES = (0.0, -25.0, 25.0)

ENTER_SECONDS = 15.0  # de la lecture des effets à terre au début du trajet : objet pris en main, entrée dans l'eau
LONGEST_EFFECT = 480.0  # s : potion allongée ; au-delà, rien n'est demandé
ZONE_MARGIN = 0.3  # comme la nage (``SwimLimits.zone_margin``)

RETREATED, GUARD_UNKNOWN, UNPROVEN = "retreated", "guardians_unknown", "break_unproven"
MESSAGES = {
    "monument_unrecognized": "trop peu de blocs de monument lus autour de la place : regarder le monument d'abord.",
    "no_floor": "aucun sol plein et lu sous la place : le cassage exige un joueur posé.",
    "block_unseen": "un bloc demandé n'a jamais été lu.",
    "block_mismatch": "un bloc demandé n'est pas celui qui est lu à cette case.",
    "no_entry_water": "aucune eau de surface vue, profonde de deux blocs, contre la case d'entrée.",
    "not_ashore": "le joueur n'est pas prouvé au sec : aucune potion n'est bue, aucune entrée.",
    "monument_unavailable": "la session n'offre pas la nage, les potions, le cassage ou le trajet au monument.",
    "fighting_not_permitted": "la session ne permet aucun combat (clé fighting) : demander guardians faux, ou l'y "
                              "ajouter.",
    "mining_fatigue": "fatigue de minage : le cassage dépasserait sa borne ; il faut d'abord vaincre le grand gardien.",
    "fatigue_unknown": "fatigue de minage non lisible : aucun cassage sous l'eau.",
    GUARD_UNKNOWN: "le tour du regard n'a pas pu exclure un gardien à portée : aucun cassage.",
    UNPROVEN: "un cassage est resté sans preuve : il n'est jamais renvoyé.",
    "gain_unproven": "blocs cassés, mais l'inventaire ne prouve pas le gain attendu.",
}


def recognize(terrain, near):
    """``{"ok", "count", "kinds"}`` : au moins ``MIN_SEEN`` blocs de ``FAMILY`` lus sans contradiction à ``NEAR`` blocs
    de ``near``, de ``MIN_KINDS`` sortes au moins."""
    kinds, count = set(), 0
    for key, cell in terrain.cells.items():
        if (cell.state == SOLID and not cell.contradictions and cell.block in FAMILY
                and max(abs(a - b) for a, b in zip(key, near, strict=True)) <= NEAR):
            kinds.add(cell.block)
            count += 1
    return {"ok": count >= MIN_SEEN and len(kinds) >= MIN_KINDS, "count": count, "kinds": sorted(kinds)}


def closer_looks(terrain, near, position, aimed=()):
    """Cases inconnues à regarder autour des blocs de monument déjà lus près de ``near``, pour le reconnaître."""
    marks = [key for key, cell in terrain.cells.items() if cell.state == SOLID and cell.block in FAMILY
             and max(abs(a - b) for a, b in zip(key, near, strict=True)) <= NEAR]
    return around(terrain, position, marks, 2, aimed=aimed)


def adjacent(stand, at):
    """Le bloc touche-t-il la colonne de la place, à la hauteur des pieds ou de la tête ? C'est la portée de
    ramassage : plus loin, l'objet tombé ne serait pas pris sans quitter la place."""
    dx, dy, dz = (b - a for a, b in zip(stand, at, strict=True))
    return max(abs(dx), abs(dz)) == 1 and dy in (0, 1)


def ordered(blocks):
    """Du plus haut au plus bas : un bloc à hauteur de tête cache celui qui est dessous."""
    return tuple(sorted(blocks, key=lambda block: (-block[0][1], block[0])))


def floor_refusal(terrain, stand):
    """``no_floor`` sans sol plein, lu et sans contradiction sous ``stand``."""
    floor = terrain.get((stand[0], stand[1] - 1, stand[2]))
    known = floor is not None and floor.state == SOLID and not floor.contradictions and is_ground(floor.block)
    return None if known else "no_floor"


def site_refusal(terrain, stand, blocks):
    """Motif qui interdit de travailler à ``stand`` sur ``blocks`` (``((case, identifiant), ...)``), ou ``None``."""
    code = floor_refusal(terrain, stand)
    if code is not None:
        return code
    for at, name in blocks:
        cell = terrain.get(at)
        if cell is None or cell.state != SOLID or cell.contradictions or not cell.block:
            return "block_unseen"
        if cell.block != name:
            return "block_mismatch"
    return None


def entry_water(terrain, fluids, entry, stand):
    """Case d'eau de surface où entrer depuis ``entry`` (case des pieds), la plus proche de ``stand`` ; ``None`` sans
    eau vue assez profonde pour y descendre."""
    found = [water for water in _beside(entry) if pocket_refusal(terrain, fluids, water, deduced=True) is None]
    return min(found, key=lambda water: (math.dist(water, stand), water)) if found else None


def _beside(entry):
    """Cases où l'eau de l'entrée peut affleurer, contre la case des pieds ``entry``."""
    x, y, z = entry
    return [(x + dx, level, z + dz) for dx, dz in SIDES for level in (y - 1, y - 2)]


def entry_doubts(terrain, fluids, entry, stand, tried=(), *, allowed=lambda cell: True, limits=DEFAULT_TRIP_LIMITS):
    """Cases à regarder depuis ``entry``, à terre, pour connaître une eau d'entrée puis un chemin jusqu'à ``stand``
    (D10) ; ``()`` si aucun regard n'y peut plus rien. ``tried`` : cases déjà visées. Une surface prouvée d'abord."""
    def order(water):
        return surface(terrain, fluids, water)[0] != USABLE, -water[1], math.dist(water, stand), water
    for water in sorted(_beside(entry), key=order):
        state, doubt = surface(terrain, fluids, water)
        if doubt in tried:
            continue
        seconds, _ = way_seconds(_longest(), 0.0, under(water), limits=limits)
        cells = way_doubts(terrain, fluids, water, stand, tried, seconds, limits.max_nodes, allowed=allowed)
        found = (*(() if state == USABLE or doubt is None else (doubt,)), *(cells or ()))
        if cells is not None and found:
            return tuple(dict.fromkeys(found))
    return ()


PUSH_REACH = 2  # cases : recul du joueur au premier coup donné à un gardien, dont les épines le repoussent (en jeu)


def push_doubts(terrain, fluids, stand, position, most):
    """Cases à viser de ``position``, ``most`` au plus, pour connaître l'eau où un gardien peut pousser le joueur autour
    de ``stand``, tête comprise et une case plus haut. Chaque regard retenu en traverse le plus d'encore inconnues, les
    proches comptant davantage ; un bloc connu sur le trajet l'écarte."""
    (x, y, z), reach, eye = stand, range(-PUSH_REACH, PUSH_REACH + 1), eye_position(position)
    left = {(x + dx, y + dy, z + dz) for dx in reach for dy in range(3) for dz in reach
            if not water_known(fluids, (x + dx, y + dy, z + dz), True)}

    def solid(cell):
        return (known := terrain.get(cell)) is not None and known.state == SOLID
    left = {cell for cell in left if not solid(cell)}
    seen = {}
    for cell in left:
        way = crossed_to(eye, *aim_angles(position, cell, 0.0), cell)
        if not any(map(solid, way)) and math.dist(eye, [value + 0.5 for value in cell]) <= PROBE_RANGE:
            seen[cell] = left.intersection(way)
    out = []
    while seen and len(out) < most:
        best = max(seen, key=lambda cell: (
            sum(1 / (1 + math.dist(part, stand)) for part in seen[cell] & left), cell))
        if not seen[best] & left:
            break
        out.append(best)
        left -= seen.pop(best)
    return tuple(out)


def sweep(yaw):
    """Directions ``(lacet, tangage)`` du tour du regard, depuis le lacet courant."""
    turns = round(360 / SWEEP_STEP)
    return tuple(((yaw + SWEEP_STEP * turn + 180.0) % 360.0 - 180.0, pitch)
                 for pitch in SWEEP_PITCHES for turn in range(turns))


# -- étapes et temps --------------------------------------------------------------------------------------------------

def guard_stay():
    blind = ADMIT_SECONDS + FIGHT_SECONDS + FIGHT_SLACK
    return Stay("guardians", SWEEP_SECONDS + blind, blind=blind)


def break_stay():
    blind = PRESS_SECONDS + PRESS_SLACK + PROOF_SECONDS
    return Stay("break", AIM_SECONDS + blind + GATHER_SECONDS, blind=blind)


def stays(count, guarded):
    """Étapes d'un trajet : tour des gardiens d'abord, puis ``count`` cassages."""
    return ((guard_stay(),) if guarded else ()) + (break_stay(),) * count


@dataclass(frozen=True)
class RaidPlan:
    """``water`` : case d'eau de l'entrée ; ``count`` : blocs du trajet ; ``seconds`` : durée d'effet nécessaire à la
    lecture faite à terre, marge de 10 s non comprise ; ``trip`` : ``breath_trip.TripPlan``."""

    water: tuple
    count: int
    seconds: int
    trip: object


def _longest():
    """Effet le plus long que le but puisse demander, à l'heure 0 du trajet."""
    return Effect(LONGEST_EFFECT - DIVE_MARGIN - ENTER_SECONDS, DURATION_MAX_AGE - ENTER_SECONDS, 0.0)


def plan_raid(terrain, fluids, water, stand, count, guarded, *, allowed=lambda cell: True, limits=DEFAULT_TRIP_LIMITS):
    """Plus grand nombre de blocs, ``count`` au plus, qu'un seul trajet peut casser. ``SwimRefused`` avec le motif de
    D7 si même un seul ne tient pas. La durée d'effet supposée est la plus longue possible : ``seconds`` dit ce qu'il en
    faut vraiment, que l'appelant compare à la durée lue."""
    effect = _longest()
    trip = plan_trip(terrain, fluids, water, stand, effect, 0.0, (), limits, allowed=allowed)
    code = None
    for number in range(count, 0, -1):
        steps = stays(number, guarded)
        found = time_refusal(effect, 0.0, limits.ready_seconds + trip.out, steps, trip.back, limits)
        if found is None:
            needed = (ENTER_SECONDS + limits.ready_seconds + trip.out + sum(stay.seconds for stay in steps) + trip.back
                      + limits.margin_seconds)
            return RaidPlan(water, number, math.ceil(needed), trip)
        code = found
    raise SwimRefused(code or "stay_too_long", DETAILS.get(code, "aucun cassage demandé."))


__all__ = ["FAMILY", "GUARDIANS", "MAX_TARGETS", "MESSAGES", "RaidPlan", "adjacent", "break_stay",
           "closer_looks", "entry_doubts", "entry_water",
           "floor_refusal", "guard_stay", "ordered", "plan_raid", "recognize", "site_refusal", "stays", "sweep"]
