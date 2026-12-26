"""Réaction d'urgence au backend écran : ``escape_fire`` (LAV-03, tâche B2, docs/eau-et-bateaux.md). Les décisions sont
dans ``minecraftia.lava``.

Une demande enchaîne des tronçons bornés, chacun suivi d'une lecture distincte, touches relâchées : sortir vers le sol
sûr connu le plus proche, puis entrer dans l'eau connue la plus proche et ressortir la tête. Le trajet est recalculé
depuis la position lue avant chaque tronçon. Dans la lave, ``key.jump`` et ``key.forward`` sont tenues pendant que le
regard tourne : chaque instant compte et le joueur y avance lentement. Au sol, le regard tourne d'abord, sans touche.

- La réaction ne part que d'un contact **prouvé** avec de la lave ou du feu, lu ou retenu (``lava.FireMemory``).
- Réussie seulement si le joueur est relu dans une eau vue, puis la tête hors de l'eau. Sans sol sûr ou sans eau connue,
  l'issue porte son motif. Dans la lave, un sol connu de la marge vaut mieux que rester : ``margin_ground``.
- Arrêt d'urgence, focus perdu, envoi en échec : tout est relâché, **aucune** entrée ne suit. Erreur imprévue : de même,
  sauf dans l'eau vue, où la tête ressort d'abord.
"""

import math
from dataclasses import dataclass

from runtime.screen_swim import ScreenSwimmer, WaterReader
from runtime.screen_tracker import ScreenTracker

from minecraftia.boat import seat_height
from minecraftia.bucket_trip import douse_allowed
from minecraftia.engine import FIRE_BREATHES, Stopped
from minecraftia.lava import (
    DEFAULT_FIRE_LIMITS,
    GROUND,
    FireMap,
    FireWatch,
    RunMonitor,
    burning_contact,
    top_cell,
    touching,
)
from minecraftia.sail import DEFAULT_SAIL_LIMITS
from minecraftia.screen_input import InputRefused, plan_smooth_look
from minecraftia.screen_walk import heading
from minecraftia.state import FocusLost, Uncertain
from minecraftia.swim import HEAD_OUT, SwimRefused, center, column_ahead, column_of, flat
from minecraftia.terrain import PLAYER_HALF_WIDTH
from minecraftia.water_map import LAVA, WATER

FIRE_CAPABILITIES = ("escape_fire",)
FROM_BOAT = frozenset({"sail_segment", "leave_boat"})  # jamais retenus par ``fire_first`` pour un joueur assis (B3)
BREATHE = "breathe_first"
FIRE_STOPS = frozenset({"unreadable", "stale", "out_of_zone", "dead", BREATHE})  # jamais suivis d'une nouvelle entrée
# Interruptions qui ne viennent ni du joueur, ni de la fenêtre, ni des entrées : dans l'eau vue, la remontée reste due.
RISE_AFTER = frozenset({"error", "observation_failed", "plan_timeout"})
# Issues connues après lesquelles la réaction cède sa priorité, tant que les cartes n'ont rien appris de plus : la
# redemander aussitôt donnerait la même issue, et bloquerait la session.
FIRE_GIVEN_UP = frozenset({"no_safe_ground", "margin_ground", "no_known_water", "path_refused", "legs_spent",
                           "out_of_zone", "unknown_binding"})
FIRE_RENEWALS = 3  # priorités rendues au plus par de nouveaux contacts, cartes inchangées et joueur toujours en feu
PROOF_DRIFT = 1.5  # blocs : écart admis entre la preuve de la réaction et la lecture suivante du moteur
MISSING = {
    "margin_ground": "sorti de la lave sur un sol de la marge ; ni sol sûr ni eau connue à portée.",
    "no_safe_ground": "aucun sol sûr connu à portée.",
    "no_known_water": "aucune eau connue à portée par des sols sûrs, au niveau du joueur.",
    "path_refused": "aucune ligne droite sûre vers la suite du trajet.",
}


class ScreenFire(ScreenSwimmer):
    """Une demande de réaction. Reprend de la nage les maintiens gardés, les lectures et la remontée bornée ; la santé
    qui baisse, qui arrête un nageur, n'arrête pas un joueur qui brûle. ``memory`` : ``FireMemory`` de la session."""

    def __init__(self, *args, memory, dimension=None, fire_limits=DEFAULT_FIRE_LIMITS, taken=(),
                 **options):
        super().__init__(*args, **options)
        self.memory, self.dimension, self.fire = memory, dimension, fire_limits
        self.cause = self.contact = self.first_health = self.last_health = None
        self.ashore = self.margin = self.extinguished = False  # sol sûr ; sol de la marge, au sortir de la lave
        self.been_in_lava = self.been_wet = False  # lus pendant cette demande
        self.wet_since = None
        self.avoid = set(taken)  # colonnes prises par le bateau de la session, ou où l'avance a manqué

    def report(self):
        """Compte rendu additif ``fire``. ``in_lava`` et ``in_water`` : ``None`` quand rien ne le prouve."""
        out = self.ashore or self.margin or self.extinguished
        return {"status": self.status, "reason": self.reason, "cause": self.cause,
                "in_lava": True if self.contact == LAVA else False if out else None,
                "in_water": self.in_water, "head_out": self.head_out, "extinguished": self.extinguished,
                "on_safe_ground": self.ashore, "on_margin_ground": self.margin, "legs": self.legs,
                "readings": self.readings, "health": [self.first_health, self.last_health]}

    def escape(self):
        """Mène la réaction. ``SwimRefused`` : rien n'a été pressé."""
        try:
            return self._escape()
        except BaseException as error:
            if self.status != "interrupted":
                self.status = "interrupted" if self.emitted else "refused"
                self.reason = self.cut or getattr(error, "code", "error")
            if self.status == "interrupted" and self.reason in RISE_AFTER and isinstance(error, Exception):
                self._rise_in_water()
            raise

    def _rise_in_water(self):
        """Après une erreur imprévue, touches relâchées : remontée bornée si la dernière lecture est dans l'eau vue.
        Ailleurs (lave, sol), rien n'est pressé. L'issue garde le motif de l'erreur."""
        cells = () if self.last is None else touching(self.fluids, self.last.position, WATER)
        if not cells or burning_contact(self.terrain, self.fluids, self.last.position) is not None:
            return
        reason, self.level = self.reason, top_cell(self.fluids, cells, WATER)
        self.float_up()
        self.status, self.reason = "interrupted", reason

    def _rise_after(self, code):
        """Remontée que la nage déclenche depuis ``_hold`` après une erreur imprévue (A4) : sans objet ici, dans la lave
        elle tiendrait le saut sans surface connue. ``_rise_in_water`` la remplace."""

    def _escape(self):
        self.safety = FireWatch(self.clock(), zone_ok=self.zone_ok, limits=self.fire)
        reading = self._read()
        if not reading.usable:
            raise SwimRefused("unreadable", "position ou lacet illisible.")
        self._note(reading)
        why = self.safety.step(reading, self.clock())
        if why is not None:
            raise SwimRefused(why, "la réaction ne peut pas partir de cette lecture.")
        if self.contact is None and self._wet():
            self.memory.clear()
        self.cause = self.contact or self.memory.cause(self.clock(), self.dimension)
        if self.cause is None:
            raise SwimRefused("not_burning", "aucun contact prouvé avec de la lave ou du feu.")
        if self._submerged():
            raise SwimRefused(BREATHE, "l'air baisse dans une eau non vue : respirer d'abord.")
        for _ in range(self.fire.max_legs):
            if self.contact is None and self._wet():
                why = self._douse()
                if why is None:
                    return self._finish("extinguished", "in_known_water")
                if why != "not_wet":
                    return self._finish("stopped", why)
            else:
                spot, reason = self._next()
                if spot is None:
                    return self._give_up(reason)
                why = self._run(spot)
                if why in FIRE_STOPS:
                    return self._finish("stopped", why)
                if why in ("path_blocked", "timeout"):
                    self.avoid.add(column_ahead(self.last.position, center(spot.column)))
            why = self._place()
            if why is not None:
                return self._finish("stopped", why)
        return self._finish("stopped", "legs_spent")

    # -- étapes ------------------------------------------------------------------------------------------------------

    def _next(self):
        """``(colonne à atteindre, None)``, ou ``(None, motif)``. Le sol sûr est toujours préféré. **Dans la lave**
        seulement, à défaut, le sol connu le plus proche, même dans la marge : rester dans la lave serait pire. De là,
        un sol sûr, puis l'eau connue, sinon ``margin_ground``."""
        view = FireMap(self.terrain, self.fluids, self.last.position, self.zone_ok, self.fire, self.avoid)
        self.ashore = view.standing_safe()
        self.margin = not self.ashore and self.been_in_lava and view.posed()
        ways = [(view.to_water, view.water_spot)] if self.ashore else [(view.to_ground, view.escape_spot)]
        missing = "no_known_water" if self.ashore else "margin_ground" if self.margin else "no_safe_ground"
        if self.contact == LAVA:
            ways.append((view.to_margin, view.escape_spot))
        elif self.margin:
            ways.append((view.to_water_by_margin, view.margin_water_spot))
        reason = missing
        for find, spot_of in ways:
            route = find()
            spot = None if route is None else view.next_end(route, spot_of)
            if spot is not None:
                return spot, None
            if route is not None and not self.margin:
                reason = "path_refused"
        return None, reason

    def _run(self, spot):
        """Un tronçon droit vers ``spot``, touches relâchées à la fin ; rend le motif de sa fin."""
        limits, target, lava = self.fire, center(spot.column), self.contact == LAVA
        self.legs += 1
        self.ashore = self.margin = False
        if not lava:
            why = self._turn(target)
            if why is not None:
                return why
        start = self.last.position
        state = {"monitor": None, "why": None, "turned": -math.inf, "jump": lava}

        def step(reading, now):
            if state["monitor"] is None:
                state["monitor"] = RunMonitor(start, spot, lava, now, limits)
            if reading.usable:
                self._note(reading)
            why = self.safety.step(reading, now)
            if why is None and reading.usable and self.contact is None and self._wet():
                why = "wet"
            if why is None and reading.usable and self.contact == LAVA and not lava:
                why = "in_lava"
            if why is None and self._submerged():
                why = BREATHE
            if why is None:
                why = state["monitor"].step(reading, now)
            state["why"] = why
            if why is not None:
                return None
            if lava and reading.usable:
                if spot.kind == GROUND and self.contact != LAVA and reading.position[1] >= spot.feet:
                    state["jump"] = False  # au-dessus du bord : garder le saut ferait rebondir plus loin
                self._steer(reading, target, state)
            return {"jump", "forward"} if state["jump"] else {"forward"}

        names = ("jump", "forward") if lava else ("forward",)
        self._hold(names, step, RunMonitor.bound(start, spot, lava, limits) + 1.0, "escape_fire")
        return state["why"]

    def _steer(self, reading, target, state):
        """Dans la lave : cap corrigé touches tenues, un mouvement à la fois, jugé par une lecture postérieure."""
        if (reading.at < state["turned"] + self.limits.look_settle
                or math.dist(flat(reading.position), target) < self.fire.steer_until):
            return
        gap = (heading(flat(reading.position), target) - reading.yaw + 180.0) % 360.0 - 180.0
        if abs(gap) <= self.fire.aim_tolerance:
            return
        counts = round(max(-self.limits.max_turn, min(self.limits.max_turn, gap)) / self.gain())
        if counts:
            self.inputs.move_held(plan_smooth_look(counts, 0, profile=self.profile, limits=self.look_limits),
                                  until=self.clock() + 1.0)
        state["turned"] = self.clock()

    def _turn(self, target):
        """Au sol : regard tourné vers ``target`` sans aucune touche, prouvé par une lecture postérieure. ``None``, ou
        le motif qui interdit d'avancer."""
        for turn in range(self.fire.max_turns + 1):
            gap = (heading(flat(self.last.position), target) - self.last.yaw + 180.0) % 360.0 - 180.0
            if abs(gap) <= self.fire.aim_tolerance:
                return None
            counts = round(gap / self.gain())
            if turn == self.fire.max_turns or not counts:
                break
            plan = plan_smooth_look(counts, 0, profile=self.profile, limits=self.look_limits)
            self._guarded(lambda plan=plan: self.inputs.run(plan))
            self.emitted = True
            self._pause(self.limits.look_settle)
            why = self._seen()
            if why is not None:
                return why
        return "look_unaligned"

    def _place(self):
        """Lecture distincte après un tronçon, touches relâchées : joueur posé, ou aussitôt s'il touche la lave ou l'eau
        vue. ``None``, ou un motif d'arrêt."""
        until, seen = self.clock() + self.fire.rest_max, []
        while True:
            self._pause(self.fire.pause)
            why = self._seen()
            if why is not None or self.contact == LAVA or self._wet():
                return why
            here = self.last
            seen = [entry for entry in seen if math.dist(entry.position, here.position) <= 0.02] + [here]
            if here.at - seen[0].at >= self.fire.still or self.clock() > until:
                return None

    def _douse(self):
        """Dans l'eau vue : la remontée part **aussitôt**, respirer passe avant l'extinction, que ``_read`` prouve
        pendant ce temps. ``None``, ``not_wet`` ou le motif d'une remontée manquée."""
        self.level = top_cell(self.fluids, touching(self.fluids, self.last.position, WATER), WATER)
        surfaced = self.float_up(self.limits.settle)
        self.in_water = True
        if surfaced != HEAD_OUT:
            return surfaced
        if not self.extinguished:
            self.final = None
            return "not_wet"
        return None

    # -- lectures et fin ---------------------------------------------------------------------------------------------

    def _read(self):
        """Lecture de la nage. Chacune compte pour l'extinction : joueur lu dans l'eau vue, sans contact avec la lave ni
        le feu, pendant ``wet_seconds`` d'affilée."""
        reading = super()._read()
        if reading.usable:
            contact = burning_contact(self.terrain, self.fluids, reading.position)
            if contact is not None:
                self.extinguished = False
            if contact is not None or not touching(self.fluids, reading.position, WATER):
                self.wet_since = None
            elif self.wet_since is None:
                self.wet_since = reading.at
            elif reading.at - self.wet_since >= self.fire.wet_seconds and not self.extinguished:
                self.extinguished = True
                self.memory.clear()
        return reading

    def _submerged(self):
        """Des bulles sont lues alors qu'aucune eau vue ne touche le joueur : il est sous une eau non vue ou en sort."""
        return (self.contact is None and not self.been_wet and self.last.air is not None
                and self.last.air < self.fire.full_air)

    def _note(self, reading):
        """Retient une lecture utilisable et ce qu'elle prouve : contact, eau, santé."""
        self.last = reading
        self.contact = burning_contact(self.terrain, self.fluids, reading.position)
        if self.contact is not None:
            self.memory.note(self.contact, reading.at, self.dimension)
        self.been_in_lava = self.been_in_lava or self.contact == LAVA
        self.in_water = True if self._wet() else None
        self.been_wet = self.been_wet or self.in_water is True
        if reading.health is not None:
            self.first_health = reading.health if self.first_health is None else self.first_health
            self.last_health = reading.health

    def _wet(self):
        return bool(touching(self.fluids, self.last.position, WATER))

    def _seen(self):
        """Une lecture utilisable, retenue ; ``None``, ou le motif d'arrêt (les lectures inutilisables sont bornées)."""
        while True:
            reading = self._read()
            if reading.usable:
                self._note(reading)
            why = self.safety.step(reading, self.clock())
            if why is None and reading.usable and self._submerged():
                why = BREATHE
            if why is not None or reading.usable:
                return why
            self._pause(self.fire.pause)

    def _pause(self, seconds):
        self._guarded(lambda: self.inputs.wait_guarded(seconds, emitted=self.emitted))

    def _guarded(self, call):
        """Entrée ou attente gardée hors d'un maintien : une interruption est définitive, comme dans ``_hold``."""
        try:
            return call()
        except InputRefused as error:
            if self.emitted:
                error.emitted = True
            self.emitted = getattr(error, "emitted", False)
            self.status, self.reason, self.head_out = "interrupted", self.cut or error.code, None
            raise

    def _give_up(self, reason):
        """Rien de connu pour continuer : refus si aucune entrée n'est partie, sinon issue connue et non réussie."""
        if not self.emitted:
            raise SwimRefused(reason, MISSING[reason])
        return self._finish("burning" if self.ashore or self.margin else "stopped", reason)

    def _finish(self, status, reason):
        """Clôt la demande sur une lecture postérieure au relâchement. Sans elle : ``uncertain``."""
        if self.final is None:
            reading = self._read()
            if reading.usable:
                self._note(reading)
                self.final = reading
        if self.ashore or self.margin:
            self.in_water = False
        self.status, self.reason = "uncertain" if self.final is None else status, reason
        return self


# -- raccordement à ``ScreenControl`` ---------------------------------------------------------------------------------

def _known(control):
    return len(control.terrain), len(control.fluids)


def aboard(control, position):
    """Le joueur est-il lu à la hauteur assise du bateau où la session le croit ? Il n'est alors pas dans l'eau :
    celle qui est vue sous la coque n'éteint rien."""
    boat = getattr(control, "boat", None)
    return bool(boat is not None and boat.aboard and seat_height(position[1], boat.at[1], boat.kind))


def boat_columns(boat):
    """Colonnes au centre desquelles le joueur toucherait le bateau de la session, laissé sur l'eau : il monterait
    dessus au lieu d'y entrer, et brûlerait toujours (vu en jeu)."""
    if boat is None or boat.aboard or boat.broken:
        return frozenset()
    x, z = boat.near
    reach = DEFAULT_SAIL_LIMITS.half_width + PLAYER_HALF_WIDTH
    return frozenset((cx, cz) for cx in range(math.floor(x) - 1, math.floor(x) + 2)
                     for cz in range(math.floor(z) - 1, math.floor(z) + 2)
                     if max(abs(cx + 0.5 - x), abs(cz + 0.5 - z)) < reach)


@dataclass
class GivenUp:
    """Réaction restée sans issue (B5) : elle cède sa priorité tant que rien de nouveau n'est lu.

    ``known`` : état des cartes. ``columns`` : colonnes ``(x, z)`` où elle a déjà échoué avec ces cartes ; « ailleurs »
    est une autre colonne. C'est d'une colonne que ``FireMap`` cherche ses trajets : dans la même, la réponse serait la
    même, et un joueur qui s'enfonce dans la lave n'a pas changé de place. ``outside`` : une lecture sans contact a
    suivi. ``renewed`` : priorités rendues avec ces cartes. ``open`` : priorité rendue, jusqu'à la réaction suivante."""

    known: tuple
    columns: frozenset
    outside: bool = False
    renewed: int = 0
    open: bool = False


def _situated(control, reading):
    """La lecture dit-elle si le joueur touche la lave ou le feu ? Sinon elle est manquée : ni contact ni absence."""
    return (reading.screen == "jeu" and reading.position is not None
            and control.fluids.dimension in (None, reading.dimension))


def watch_fire(control, state):
    """Rend ``state``, lecture du backend, après y avoir relevé que le joueur ne touche plus ni lave ni feu : même une
    lecture qu'aucune demande ne suit compte comme une sortie."""
    given = getattr(control, "fire_given_up", None)
    if (given is not None and state is not None and _situated(control, state.reading)
            and burning_contact(control.terrain, control.fluids, state.reading.position) is None):
        given.outside = True
    return state


def _gives_way(control, position, contact, seated):
    """La réaction cède-t-elle sa priorité ? Un contact relu dans une autre colonne, ou après une lecture sans contact,
    la lui rend, ``FIRE_RENEWALS`` fois au plus avec les mêmes cartes. Pas à bord : elle y est impossible (B3)."""
    given = control.fire_given_up
    if given is None or given.known != _known(control):
        return False
    if contact is None:
        given.outside = True
    elif (not given.open and not seated and given.renewed < FIRE_RENEWALS
            and (given.outside or column_of(position) not in given.columns)):
        given.open, given.renewed = True, given.renewed + 1
    return not given.open


def _note_end(control, given_up, start, last, extinguished=False):
    """Retient la fin d'une réaction, de la position ``start`` à ``last``. Sans issue : colonnes et nombre de priorités
    rendues s'ajoutent à ceux des réactions précédentes, tant que les cartes n'ont pas changé. Une autre fin garde la
    priorité, sans effacer ce compte ; l'extinction l'efface."""
    given, known = control.fire_given_up, _known(control)
    if given is not None and (given.known != known or extinguished):
        given = None
    if given_up:
        columns = {column_of(position) for position in (start, last) if position is not None}
        outside = last is not None and burning_contact(control.terrain, control.fluids, last) is None
        given = GivenUp(known, frozenset(columns | (given.columns if given else set())), outside,
                        given.renewed if given else 0)
    elif given is not None:
        given.open = True
    control.fire_given_up = given


def fire_alert(control, reading, name=None):
    """``lava`` ou ``fire`` si la réaction doit passer avant l'action ``name``, sinon ``None``. Elle cède sa priorité
    après une issue de ``FIRE_GIVEN_UP`` tant que les cartes n'ont rien appris et qu'aucun nouveau contact n'est lu
    (``_gives_way``) : chercher un sol ou de l'eau reste possible. Un contact seulement **retenu** ne retient jamais une
    action de ``FIRE_BREATHES`` : l'eau où le joueur se trouve peut n'avoir pas été vue. Dans une eau vue, rien ne les
    retient, pas même la lave touchée à côté.

    À bord du bateau de la session (B3), la réaction ne peut pas marcher : ``FROM_BOAT`` n'est jamais retenu, car
    naviguer puis descendre est la seule issue. ``recover_boat``, à terre, attend l'extinction."""
    if "escape_fire" not in control.internal or control.zone is None or not _situated(control, reading):
        return None
    now, memory = control.inputs.clock(), control.fire_memory
    cause = burning_contact(control.terrain, control.fluids, reading.position)
    seated = aboard(control, reading.position)
    wet = not seated and bool(touching(control.fluids, reading.position, WATER))
    if seated and name in FROM_BOAT:
        if cause is not None:
            memory.note(cause, now, reading.dimension)
        return None
    if cause is not None:
        memory.note(cause, now, reading.dimension)
    elif wet:
        memory.clear()
    held = cause or memory.cause(now, reading.dimension)
    if held is None:  # éteint : le prochain contact repart sans rien des réactions passées
        control.fire_given_up = None
    yields = _gives_way(control, reading.position, cause, seated)
    if name in FIRE_BREATHES and (wet or cause is None):
        return None
    return None if yields else held


def fire_douses(control, reading, name, args):
    """Seule exception à ``fire_alert`` (C2) : le seau d'eau, tenu puis versé aux pieds, quand la dernière réaction a
    fini sans eau connue (``bucket_trip.douse_allowed``). Jugée sur la lecture courante, dans la même zone qu'elle."""
    margin = control.swim_limits.zone_margin
    view = FireMap(control.terrain, control.fluids, reading.position,
                   lambda position: control.zone.contains(position, margin))
    return douse_allowed(control.last_fire, view, name, args)


def run_fire(control, before):
    """Exécute ``escape_fire``. ``control.last_fire`` garde le compte rendu, même après une interruption. Refus sans
    entrée : ``InputRefused``."""
    control.last_fire = control.fire_final = None
    if "escape_fire" not in control.internal:
        raise InputRefused("not_qualified", "Aucune exécution qualifiée pour escape_fire (ScreenControl).")
    if control.zone is None:
        raise InputRefused("zone_unknown", "zone_unknown : la zone de la session n'est pas connue du backend.")
    dimension = before.reading.dimension
    if control.fluids.dimension not in (None, dimension):
        raise InputRefused("other_dimension", "other_dimension : la lave et l'eau vues sont dans une autre dimension.")
    if before.reading.position is not None and aboard(control, before.reading.position):
        raise InputRefused("aboard", "aboard : joueur assis dans le bateau ; naviguer et descendre d'abord "
                                     "(sail_segment, leave_boat).")
    try:
        control.calibration()
    except InputRefused:  # réglages de souris inconnus, avant toute entrée : la réaction est impossible, elle cède
        _note_end(control, True, before.reading.position, before.reading.position)
        raise
    reader = control.swim_reader
    if reader is None:
        if control._tracker is None:
            control._tracker = ScreenTracker(control.observer)
        control._tracker.layout = None
        reader = WaterReader(control._tracker, control.observer, control.inputs.clock)
    limits = control.swim_limits
    runner = ScreenFire(
        control.inputs, reader, control.observer.profile, control.terrain, control.fluids,
        zone_ok=lambda position: control.zone.contains(position, limits.zone_margin),
        gain=lambda: control.calibration().yaw.degrees_per_count, look_limits=control._look_limits(), limits=limits,
        memory=control.fire_memory, dimension=dimension, taken=boat_columns(control.boat))
    try:
        runner.escape()
    except InputRefused:
        raise
    except Uncertain as error:
        if runner.emitted or not isinstance(error, (SwimRefused, FocusLost, Stopped)):
            raise
        raise InputRefused(runner.reason, str(error)) from error
    finally:
        control.last_fire = runner.report()
        control.fire_final = None if runner.final is None else runner.final.position
        start = before.reading.position
        _note_end(control, runner.reason in FIRE_GIVEN_UP, start,
                  start if runner.last is None else runner.last.position, runner.extinguished)
        control._journal("verification", "escape_fire", runner.reason or runner.status,
                         f"escape_fire : {runner.status}, cause : {runner.cause}, {runner.legs} tronçons, "
                         f"{runner.readings} lectures.")
    if runner.status == "uncertain":
        raise Uncertain(f"escape_fire non prouvé ({runner.reason}) : relire sans renvoyer.")


def reopen_fire(control):
    """Avant une réconciliation : seule la nouvelle lecture situe le joueur."""
    if control.last_fire is not None:
        control.last_fire = {**control.last_fire, "status": "interrupted"}


def fire_proven(control, after):
    """Preuve sur la lecture distincte du moteur. Une demande interrompue ou incertaine se réconcilie par cette seule
    lecture : éteinte seulement si le joueur est dans une eau vue ; rien n'est renvoyé."""
    report, reading = control.last_fire, after.reading
    if report is None:
        raise Uncertain("La réaction au feu n'a pas été menée par cette session.")
    contact = burning_contact(control.terrain, control.fluids, reading.position)
    if report["status"] in ("interrupted", "uncertain", "refused"):
        wet = contact is None and bool(touching(control.fluids, reading.position, WATER))
        if wet:
            control.fire_memory.clear()
        control.last_fire = {**report, "status": "extinguished" if wet else "stopped", "extinguished": wet,
                             "in_water": True if wet else None, "head_out": None, "on_safe_ground": False,
                             "in_lava": True if contact == LAVA else False if wet else None}
        return
    final = control.fire_final
    if final is None or math.dist(flat(final), flat(reading.position)) > PROOF_DRIFT:
        raise Uncertain("La position relue ne correspond pas à la preuve de la réaction ; relire, aucun renvoi.")
    if report["status"] == "extinguished" and contact is not None:
        raise Uncertain("Le joueur est relu au contact de la lave ou du feu ; relire, aucun renvoi.")


__all__ = ["FIRE_CAPABILITIES", "ScreenFire", "fire_alert", "fire_proven", "reopen_fire", "run_fire"]
