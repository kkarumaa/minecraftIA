"""Passagers d'un bateau : décisions pures (BAT-09 ; docs/eau-et-bateaux.md, tâche C5).

Aucune capture, aucune entrée : l'appelant donne ``show(point)``, qui tourne le regard vers ``point``, le prouve et rend
la lecture complète (``BoatSight``) faite ensuite. Le module dit :

- quels animaux peuvent être transportés (``RIDERS``) ;
- si la place du passager est libre ou occupée (``survey``, ``find_place``, ``hull_before``) ;
- où viser pour monter sans toucher le passager (``board_point``) ;
- si le bateau peut être frappé (``rider_refusal``, ``clear_refusal``).

**Ce que prouve F3.** La ligne « Targeted Entity » nomme la première entité sur le rayon du regard. Le rayon vise le
dessus de la coque : un passager, qui dépasse, est touché avant elle. Une créature lue là n'est dite **à bord** que si
un point de la coque plus proche du joueur, dans le même plan vertical, est lu lui aussi : aucune créature ne se tient
alors devant le bateau. Assis dans le bateau, le joueur ne peut pas viser son passager (de mémoire, le jeu ignore les
entités du même véhicule) : pendant la navigation, la présence est ``unverified``, jamais supposée.
"""

import math
from dataclasses import dataclass, replace

from .boat import DEFAULT_BOAT_LIMITS, BoatRefused, boat_entities

RIDER_LOAD, RIDER_CHECK, RIDER_UNLOAD = "load_rider", "check_rider", "unload_rider"
LEAD = "minecraft:lead"
ABOARD, UNVERIFIED = "aboard", "unverified"
EMPTY, OTHER, HIDDEN = "empty", "other", "hidden"
HULL = "hull"
# Animaux transportés, largeur et hauteur de l'adulte : plus étroits qu'un bateau, plus hauts que sa coque, et une
# laisse s'y attache. Tout autre animal est refusé.
SIZES = {f"minecraft:{name}": size for name, size in (
    ("chicken", (0.4, 0.7)), ("cow", (0.9, 1.4)), ("goat", (0.9, 1.3)), ("mooshroom", (0.9, 1.4)), ("pig", (0.9, 0.9)),
    ("sheep", (0.9, 1.3)))}
RIDERS = frozenset(SIZES)
# Mesuré en jeu. Le dessus de la coque affleure la berge : un animal y marche sans être passager. Assis dans un bateau,
# ses pattes sont 0,375 bloc plus bas que debout sur la coque ; dans un radeau, 0,06 seulement, que rien ne distingue.
SEATED_FEET = 0.711  # au-dessus de la case d'eau
ABOVE_BACK = 0.15  # au-dessus de l'arrière du dos d'un passager : un animal debout y serait encore touché

# Bornes, toutes **à qualifier**.
STEP = 0.3  # bloc entre deux visées du dessus de la coque
GRID = ((0.0, 0.0), *((dx, dz) for dx in (0.0, STEP, -STEP) for dz in (0.0, STEP, -STEP) if (dx, dz) != (0.0, 0.0)))
MAX_CENTERS = 4  # recentrages d'un bateau qui a un peu dérivé
RIMS = (0.57, 0.7, 0.4, 0.85, 0.25)  # blocs vers le joueur où chercher la coque devant le passager
CLEAR_SECONDS = 15.0  # âge maximal de la lecture qui prouve la place libre, à chaque coup
CLEAR_PLACE = 0.05  # bloc entre la place lue libre et celle du coup
LOAD_SECONDS = 30  # attente d'un animal, si l'appelant n'en donne pas
PROOF_ROUNDS = 3  # examens de la place après l'usage de la laisse
SEAT_SHIFT = 0.2  # bloc : joueur assis en avant du centre quand un passager est derrière lui (mesuré : 0,197)
DOCK_CLOSER = 0.1  # bloc : accostage plus serré pour la même raison
SURVEY_TOLERANCE = 2.0  # degrés d'écart admis pour ces visées pendant la reprise


@dataclass(frozen=True)
class RiderSeen:
    """Animal que la session a vu monter dans son bateau. ``state`` : ``aboard`` (lu à bord depuis la terre) ou
    ``unverified`` (le joueur a navigué, ou une laisse a été utilisée, depuis) ; ``near`` : place du bateau lors de
    la dernière lecture qui le montre à bord."""

    entity: str
    state: str
    at: float
    near: tuple

    def public(self):
        return {"entity": self.entity, "state": self.state}


@dataclass(frozen=True)
class Survey:
    """Examen du dessus de la coque autour de ``center`` ``(x, z)``. ``cells`` : ``(point, HULL, créature ou None)``."""

    center: tuple
    cells: tuple

    @property
    def creatures(self):
        return tuple((point, name) for point, name in self.cells if name not in (None, HULL))

    @property
    def whole(self):
        """La coque a été lue à chaque point : bateau bien centré et aucune créature dessus."""
        return all(name == HULL for _, name in self.cells)


def hull_top(level, limits=DEFAULT_BOAT_LIMITS):
    return level + limits.float_height + limits.height


def surveyable(eye, boat, center, limits=DEFAULT_BOAT_LIMITS):
    """Tous les points de ``survey`` sont-ils à portée ? Plus loin, F3 ne nomme aucune entité."""
    height = hull_top(boat.at[1], limits)
    return all(math.dist(eye, (center[0] + dx, height, center[1] + dz)) <= limits.entity_reach for dx, dz in GRID)


def survey(show, boat, center, limits=DEFAULT_BOAT_LIMITS):
    entities, height, cells = boat_entities(boat.item), hull_top(boat.at[1], limits), []
    for dx, dz in GRID:
        point = center[0] + dx, height, center[1] + dz
        sight = show(point)
        if sight.entity is None:  # regard au bord de la coque : une seconde lecture
            sight = show(point)
        cells.append((point, HULL if sight.entity in entities else sight.entity))
    return Survey(tuple(center), tuple(cells))


def find_place(show, boat, center, limits=DEFAULT_BOAT_LIMITS):
    """``Survey`` concluant : au moins une créature vue, ou coque lue partout. Bateau décalé : l'examen est recentré,
    ``MAX_CENTERS`` fois au plus. Sinon ``BoatRefused`` : jamais « libre » par défaut."""
    for _ in range(MAX_CENTERS):
        found = survey(show, boat, center, limits)
        if found.creatures or found.whole:
            return found
        hits = [point for point, name in found.cells if name == HULL]
        if not hits:
            raise BoatRefused("boat_not_found", "le bateau n'est plus à sa place : dérive possible.")
        gaps = (sum(point[0] for point in hits) / len(hits) - center[0],
                sum(point[2] for point in hits) / len(hits) - center[1])
        center = tuple(c + (math.copysign(STEP, gap) if abs(gap) > 0.01 else 0.0)
                       for c, gap in zip(center, gaps, strict=True))
    raise BoatRefused("boat_ambiguous", "la place du passager n'a pas pu être lue en entier.")


def hull_before(show, eye, boat, point):
    """Point de la coque lu entre l'œil et ``point``, dans le même plan vertical, ou ``None``. Le rayon vers lui passe
    plus bas que celui vers ``point`` : une créature debout devant le bateau l'arrêterait aussi."""
    dx, dz = eye[0] - point[0], eye[2] - point[2]
    span, entities = max(abs(dx), abs(dz)), boat_entities(boat.item)
    for back in RIMS:
        if back >= span:
            continue
        rim = point[0] + dx / span * back, point[1], point[2] + dz / span * back
        try:
            seen = show(rim).entity
        except BoatRefused as refusal:
            if refusal.code != "entity_unreadable":
                raise
            continue  # accosté, le regard tombe sur la berge, dont les étiquettes masquent la ligne : rien d'établi ici
        if seen in entities:
            return rim
    return None


def seated_view(eye, boat, center, entity):
    """Point juste au-dessus du dos de ``entity`` assis dans le bateau, à son bord le plus loin de l'œil : le
    regard, qui descend, passe au-dessus de tout le dos. S'il montre encore une créature, elle est debout sur la
    coque. Un jeune, plus petit, échappe à cette preuve."""
    width, height = SIZES[entity]
    dx, dz = center[0] - eye[0], center[1] - eye[2]
    back = width / 2 / max(abs(dx), abs(dz), 1e-6)
    return center[0] + dx * back, boat.at[1] + SEATED_FEET + height + ABOVE_BACK, center[1] + dz * back


def board_point(show, eye, boat, center, height, limits=DEFAULT_BOAT_LIMITS):
    """Place ``(x, z)`` du bateau où monter. La dernière lecture faite montre la coque : l'appui n'agira pas sur une
    créature. ``height`` : hauteur visée sans passager. ``BoatRefused`` : créature inattendue, passager absent, coque
    cachée."""
    found = find_place(show, boat, center, limits)
    names = {name for _, name in found.creatures}
    expected = None if boat.rider is None else boat.rider.entity
    if names - {expected}:
        raise BoatRefused("boat_occupied", f"{', '.join(sorted(names - {expected}))} : créature inattendue sur le "
                                           "bateau ou devant lui.")
    if expected is None:
        if show((found.center[0], height, found.center[1])).entity not in boat_entities(boat.item):
            raise BoatRefused("boat_not_found", "le bateau n'est plus visé.")
        return found.center
    if not names:
        raise BoatRefused("rider_lost", f"{expected} n'est plus dans le bateau : check_rider.")
    if hull_before(show, eye, boat, found.creatures[0][0]) is None:
        raise BoatRefused("boat_not_visible", "aucun point de la coque n'est visible devant le passager.")
    return found.center


def rider_refusal(boat):
    """Motif qui interdit de frapper le bateau d'après ce que la session sait de son passager, ou ``None``."""
    if boat.rider is None:
        return None
    return "rider_aboard" if boat.rider.state == ABOARD else "rider_unverified"


def clear_refusal(clear, now, place):
    """Motif qui interdit de frapper à ``place`` ``(x, z)``. ``clear`` : ``(instant, place)`` du dernier examen qui a
    montré le bateau libre, ou ``None``."""
    if clear is None:
        return "seat_unread"
    if not 0 <= now - clear[0] <= CLEAR_SECONDS:
        return "seat_stale"
    return "seat_moved" if math.dist(clear[1], place) > CLEAR_PLACE else None


def unverified(boat):
    """Bateau dont le passager n'est plus observable : sa présence est à relire."""
    return boat if boat.rider is None else replace(boat, rider=replace(boat.rider, state=UNVERIFIED))


def dock_limits(boat, limits):
    """Bornes de descente. Avec un passager, le joueur est assis en avant du centre d'où le jeu mesure la descente : la
    portée est réduite d'autant, au pire cas."""
    return limits if boat is None or boat.rider is None else replace(limits, dismount=limits.dismount - SEAT_SHIFT)


def docking(boat, limits):
    """Bornes de navigation : accostage plus serré avec un passager."""
    return limits if boat.rider is None else replace(limits, edge=limits.edge - DOCK_CLOSER)


__all__ = ["ABOARD", "CLEAR_SECONDS", "EMPTY", "HIDDEN", "HULL", "LEAD", "LOAD_SECONDS", "OTHER", "PROOF_ROUNDS",
           "RIDERS", "RIDER_CHECK", "RIDER_LOAD", "RIDER_UNLOAD", "SURVEY_TOLERANCE", "UNVERIFIED", "RiderSeen",
           "Survey", "board_point", "clear_refusal", "dock_limits", "docking", "find_place", "hull_before", "hull_top",
           "rider_refusal", "seated_view", "survey", "surveyable", "unverified"]
