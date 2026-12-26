"""Passagers du bateau au backend écran : ``load_rider``, ``check_rider`` et ``unload_rider`` (tâche C5,
docs/eau-et-bateaux.md). Les décisions sont dans ``minecraftia.boat_rider`` ; le circuit est celui de ``ScreenBoater``.

- Montée : aucune touche. De mémoire, **à qualifier** : une créature monte d'elle-même dans un bateau sans joueur qui la
  touche. La demande regarde la place, pendant une durée bornée, jusqu'à y lire l'animal deux fois.
- Descente : **une** impulsion de ``key.use``, laisse en main, l'animal étant lu juste avant. De mémoire, **à
  qualifier** : attacher une laisse à un animal assis le fait descendre. Jamais ``key.attack``.
- Tout se fait depuis la terre, joueur immobile. Un effet non prouvé laisse le passager ``unverified`` : le bateau n'est
  alors ni frappé ni dit vide tant que ``check_rider`` ne l'a pas relu.
- Interruption : tout est relâché, rien ne suit ; la réconciliation ne fait que lire.
"""

import math
from dataclasses import replace

from runtime.screen_boat import ScreenBoater, run_boat

from minecraftia.boat import RAFT, BoatRefused, SeatWatch, boat_entities, eye_of, in_reach, one_used, seat_height
from minecraftia.boat_chest import may_hold
from minecraftia.boat_rider import (
    ABOARD,
    EMPTY,
    HIDDEN,
    HULL,
    LEAD,
    LOAD_SECONDS,
    OTHER,
    PROOF_ROUNDS,
    RIDER_CHECK,
    RIDER_LOAD,
    RIDER_UNLOAD,
    RIDERS,
    RiderSeen,
    find_place,
    hull_before,
    hull_top,
    seated_view,
    unverified,
)
from minecraftia.swim import flat, locate

RIDER_CAPABILITIES = (RIDER_LOAD, RIDER_CHECK, RIDER_UNLOAD)


class ScreenRider(ScreenBoater):
    """Une demande sur le passager. ``lost`` : passager constaté absent, et case où il a été lu à bord en dernier."""

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self.lost = None

    def report(self):
        return {**super().report(), "lost": self.lost}

    # -- demandes ----------------------------------------------------------------------------------------------------

    def load(self, entity, seconds=None):
        """Attend que ``entity`` monte dans le bateau libre de la session."""
        boat = self._ready()
        if entity not in RIDERS:
            raise BoatRefused("animal_not_supported", f"{entity} n'est pas un animal que la session transporte.")
        if may_hold(boat):
            raise BoatRefused("one_seat", "un bateau à coffre n'a qu'une place : le joueur n'y monterait plus.")
        if boat.kind == RAFT:
            raise BoatRefused("raft_unproven", "sur un radeau, un passager ne se distingue pas d'un animal debout.")
        if boat.rider is not None:
            raise BoatRefused("already_loaded", "la session a déjà un passager : check_rider.")
        start = self._reach(boat)
        show, eye = self._show(start), eye_of(start)
        found = find_place(show, boat, boat.near, self.limits)
        if found.creatures:
            raise BoatRefused("boat_occupied", "une créature inattendue est sur le bateau ou devant lui.")
        self.boat = boat = replace(boat, near=found.center)
        until = self.clock() + (LOAD_SECONDS if seconds is None else seconds)
        while self.clock() < until:
            state, _, center = self._occupant(show, eye, boat, entity)
            if state == ABOARD:
                self._aboard(entity, center)
                return self._done("loaded", "loaded")
            if state == OTHER:
                return self._done("stopped", "boat_occupied")
            self._wait(self.limits.read_interval)
        return self._done("stopped", "not_loaded")

    def check(self):
        """Relit la présence du passager de la session, sans aucune touche."""
        boat = self._ready(rider=True)
        start = self._reach(boat)
        state, _, center = self._occupant(self._show(start), eye_of(start), boat, boat.rider.entity)
        return self._told(state, center) or self._done("rider_aboard", "rider_aboard")

    def unload(self):
        """Fait descendre le passager de la session par la laisse tenue."""
        boat = self._ready(rider=True)
        self._use_plan(RIDER_UNLOAD)  # raccourci inconnu : refus avant le regard
        start = self._reach(boat)
        held, show, eye, entity = self._sight(start).held, self._show(start), eye_of(start), boat.rider.entity
        if held is None or held.count is None:
            raise BoatRefused("held_unknown", "objet tenu ou quantité non lus.")
        if held.item != LEAD or held.count < 1:
            raise BoatRefused("lead_not_held", "la descente exige une laisse en main : hold_item d'abord.")
        state, point, center = self._occupant(show, eye, boat, entity)
        if self._told(state, center) is not None:
            return self
        sight = self._show(start, named=True)(point)
        if sight.entity != entity:
            raise BoatRefused("other_entity", "l'animal n'est plus visé : aucun appui.")
        self._clickable(sight)  # bloc derrière l'animal
        if sight.held != held:
            raise BoatRefused("held_changed", "l'objet tenu a changé pendant le regard.")
        self.boat = unverified(self.boat)  # dès l'appui, sa présence est à relire
        self._press_use(RIDER_UNLOAD, lambda: self._prove_unload(start, center, entity, held))
        return self

    def _prove_unload(self, start, center, entity, held):
        """Joueur relu à terre, laisse consommée **et** place relue libre. Réconciliation : le regard ne peut plus
        bouger, donc la place du passager ne peut pas être relue ; l'issue est close sans réussite et il reste
        ``unverified``."""
        self.in_boat = self.in_water = None  # l'appui est parti : la place du joueur est à relire (BAT-07)
        self._wait(self.limits.settle)
        self._whereabouts(start, center)
        if self.in_boat is None:
            return self._done("uncertain", "place_unproven")
        if self.in_boat or self.in_water:
            return self._done("stopped", "boarded_instead" if self.in_boat else "in_water")
        sight = self._read_sight()
        used = one_used(held, sight.held) if sight.usable and sight.at > self.since else None
        self.counts = [held.count, None if sight.held is None else sight.held.count]
        if self.passive:
            return self._done("stopped", "unload_unproven")
        state = HIDDEN
        for _ in range(PROOF_ROUNDS):
            try:
                start = self._sight().position
                state, _, center = self._occupant(self._show(start), eye_of(start), self.boat, entity)
            except BoatRefused as refusal:
                if refusal.code != "moved":
                    raise
                continue  # l'animal descend sur la berge et pousse le joueur (vu en jeu) : examen repris d'ici
            if state != HIDDEN:
                break
        if state == EMPTY and used is True:
            self.boat = replace(self.boat, rider=None, near=center)
            return self._done("unloaded", "unloaded")
        if state == ABOARD:
            self._aboard(entity, center)
            return self._done("stopped", "still_aboard" if used else "not_unloaded")
        if state == HIDDEN:
            return self._done("stopped", "unload_unproven")
        return self._told(state, center)

    # -- lectures ----------------------------------------------------------------------------------------------------

    def _whereabouts(self, start, center):
        """Où est le joueur depuis l'appui, par des lectures seules et postérieures : assis (preuve de ``board_boat``),
        ou immobile, resté à ``start`` ou situé par ``locate``. Sinon ``in_boat`` reste ``None``."""
        limits, boat, kept = self.limits, self.boat, None
        watch = SeatWatch(start, center, boat.at[1], boat.kind, self.since, limits)
        until = self.clock() + limits.board_seconds
        while self.clock() < until:
            reading = self._read()
            if watch.step(reading):
                self.in_boat, self.in_water = True, False
                self.boat = replace(boat, aboard=True, near=flat(reading.position))
                return
            if not reading.usable or reading.at <= self.since:
                kept = None
            elif kept is None or math.dist(kept.position, reading.position) > limits.still_error:
                kept = reading
            elif (reading.at - kept.at >= limits.spacing
                  and not seat_height(reading.position[1], boat.at[1], boat.kind, limits)):
                wet = locate(self.terrain, self.fluids, reading.position, True, self.entries)[0]
                if wet is not None or math.dist(reading.position, start) <= limits.still_error:
                    self.in_boat, self.in_water = False, wet
                    return
            self._wait(limits.poll)

    def _ready(self, rider=False):
        """Bateau de la session, posé, vide de joueur, dans la zone ; avec un passager connu si ``rider``."""
        boat = self.boat
        if boat is None:
            raise BoatRefused("no_session_boat", "aucun bateau posé et prouvé par cette session.")
        if boat.broken:
            raise BoatRefused("boat_broken", "ce bateau a été cassé par la session.")
        if boat.aboard:
            raise BoatRefused("still_aboard", "le passager ne se lit que depuis la terre : leave_boat d'abord.")
        if boat.dimension != self.dimension:
            raise BoatRefused("other_dimension", "le bateau est dans une autre dimension.")
        if rider and boat.rider is None:
            raise BoatRefused("no_rider", "la session n'a fait monter aucun animal.")
        if not self.zone_ok((boat.near[0], hull_top(boat.at[1], self.limits), boat.near[1])):
            raise BoatRefused("out_of_zone", "le bateau est hors de la zone autorisée.")
        return boat

    def _reach(self, boat):
        start = self._sight().position
        if not in_reach(start, (boat.near[0], hull_top(boat.at[1], self.limits), boat.near[1]), self.limits):
            raise BoatRefused("out_of_reach", "le bateau est hors de portée.")
        return start

    def _occupant(self, show, eye, boat, entity):
        """``(état, point, centre)`` : ``aboard`` (``entity`` lu à bord), ``other`` (autre créature à bord), ``empty``
        ou ``hidden`` (rien d'établi). Deux lectures espacées doivent concorder."""
        found = find_place(show, boat, boat.near, self.limits)
        creatures = sorted(found.creatures, key=lambda seen: seen[1] == entity)  # une inattendue d'abord
        point, name = creatures[0] if creatures else found.cells[0]
        if creatures and hull_before(show, eye, boat, point) is None:
            return HIDDEN, None, found.center  # peut-être debout devant le bateau
        if name == entity and (found.cells[0][1] != entity
                               or show(seated_view(eye, boat, found.center, entity)).entity is not None):
            return HIDDEN, None, found.center  # debout sur la coque : il en descendrait quand il veut
        self._wait(self.limits.spacing)
        again = show(point).entity
        if (HULL if again in boat_entities(boat.item) else again) != name:
            return HIDDEN, None, found.center
        return (EMPTY if name == HULL else ABOARD if name == entity else OTHER), point, found.center

    def _aboard(self, entity, center):
        self.boat = replace(self.boat, near=center, rider=RiderSeen(entity, ABOARD, self.clock(), center))

    def _told(self, state, center):
        """Clôt la demande si le passager n'est pas lu à bord ; ``None`` s'il l'est."""
        if state == ABOARD:
            self._aboard(self.boat.rider.entity, center)
            return None
        if state == EMPTY:
            rider = self.boat.rider
            self.lost = {"entity": rider.entity,
                         "last_seen": [math.floor(rider.near[0]), self.boat.at[1], math.floor(rider.near[1])]}
            self.boat = replace(self.boat, rider=None, near=center)
            return self._done("stopped", "rider_lost")
        return self._done("stopped", "boat_occupied" if state == OTHER else "rider_hidden")


# -- raccordement à ``ScreenControl`` ---------------------------------------------------------------------------------

def run_rider(control, action, before):
    requests = {RIDER_LOAD: lambda rider: rider.load(action.item, action.quantity), RIDER_CHECK: ScreenRider.check,
                RIDER_UNLOAD: ScreenRider.unload}
    run_boat(control, action, before, make=ScreenRider, request=requests[action.label])


__all__ = ["RIDER_CAPABILITIES", "ScreenRider", "run_rider"]
