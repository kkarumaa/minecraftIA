"""Réaction d'urgence au backend écran : ``escape_fire`` (LAV-03, tâche B2, docs/eau-et-bateaux.md). Les décisions sont
dans ``minecraftia.lava``.

Une demande enchaîne des tronçons bornés, chacun suivi d'une lecture distincte, touches relâchées : sortir vers le sol
sûr connu le plus proche, puis entrer dans l'eau connue la plus proche et ressortir la tête. Le trajet est recalculé
depuis la position lue avant chaque tronçon. Dans la lave, ``key.jump`` et ``key.forward`` sont tenues pendant que le
regard tourne : chaque instant compte et le joueur y avance lentement. Au sol, le regard tourne d'abord, sans touche.

- La réaction ne part que d'un contact **prouvé** avec de la lave ou du feu, lu ou retenu (``lava.FireMemory``).
- Réussie seulement si le joueur est relu dans une eau vue, puis la tête hors de l'eau. Sans sol sûr ou sans eau connue,
  l'issue porte son motif.
- Arrêt d'urgence, focus perdu, envoi en échec, exception : tout est relâché, **aucune** entrée ne suit.
"""

import math

from runtime.screen_swim import ScreenSwimmer, WaterReader
from runtime.screen_tracker import ScreenTracker

from minecraftia.engine import Stopped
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
from minecraftia.screen_input import InputRefused, plan_smooth_look
from minecraftia.screen_walk import heading
from minecraftia.state import FocusLost, Uncertain
from minecraftia.swim import HEAD_OUT, SwimRefused, center, column_ahead, flat
from minecraftia.water_map import LAVA, WATER

FIRE_CAPABILITIES = ("escape_fire",)
FIRE_STOPS = frozenset({"unreadable", "stale", "out_of_zone", "dead"})  # jamais suivis d'une nouvelle entrée
# Issues connues après lesquelles la réaction cède sa priorité, tant que les cartes n'ont rien appris de plus.
FIRE_GIVEN_UP = frozenset({"no_safe_ground", "no_known_water", "path_refused", "legs_spent"})
PROOF_DRIFT = 1.5  # blocs : écart admis entre la preuve de la réaction et la lecture suivante du moteur
MISSING = {
    "no_safe_ground": "aucun sol sûr connu à portée.",
    "no_known_water": "aucune eau connue à portée par des sols sûrs, au niveau du joueur.",
    "path_refused": "aucune ligne droite sûre vers la suite du trajet.",
}


class ScreenFire(ScreenSwimmer):
    """Une demande de réaction. Reprend de la nage les maintiens gardés, les lectures et la remontée bornée ; la santé
    qui baisse, qui arrête un nageur, n'arrête pas un joueur qui brûle. ``memory`` : ``FireMemory`` de la session."""

    def __init__(self, *args, memory, dimension=None, fire_limits=DEFAULT_FIRE_LIMITS, **options):
        super().__init__(*args, **options)
        self.memory, self.dimension, self.fire = memory, dimension, fire_limits
        self.cause = self.contact = self.first_health = self.last_health = None
        self.ashore = self.extinguished = False
        self.avoid = set()  # colonnes où l'avance a manqué pendant cette demande

    def report(self):
        """Compte rendu additif ``fire``. ``in_lava`` et ``in_water`` : ``None`` quand rien ne le prouve."""
        in_lava = True if self.contact == LAVA else False if self.ashore or self.extinguished else None
        return {"status": self.status, "reason": self.reason, "cause": self.cause, "in_lava": in_lava,
                "in_water": self.in_water, "head_out": self.head_out, "extinguished": self.extinguished,
                "on_safe_ground": self.ashore, "legs": self.legs, "readings": self.readings,
                "health": [self.first_health, self.last_health]}

    def escape(self):
        """Mène la réaction. ``SwimRefused`` : rien n'a été pressé."""
        try:
            return self._escape()
        except BaseException as error:
            if self.status != "interrupted":
                self.status = "interrupted" if self.emitted else "refused"
                self.reason = self.cut or getattr(error, "code", "error")
            raise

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
        for _ in range(self.fire.max_legs):
            if self.contact is None and self._wet():
                why = self._douse()
                if why is None:
                    return self._finish("extinguished", "in_known_water")
                if why != "not_wet":
                    return self._finish("stopped", why)
            else:
                view = FireMap(self.terrain, self.fluids, self.last.position, self.zone_ok, self.fire, self.avoid)
                self.ashore = view.standing_safe()
                spot_of = view.water_spot if self.ashore else view.escape_spot
                route = view.to_water() if self.ashore else view.to_ground()
                if route is None:
                    return self._give_up("no_known_water" if self.ashore else "no_safe_ground")
                spot = view.next_end(route, spot_of)
                if spot is None:
                    return self._give_up("path_refused")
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

    def _run(self, spot):
        """Un tronçon droit vers ``spot``, touches relâchées à la fin ; rend le motif de sa fin."""
        limits, target, lava = self.fire, center(spot.column), self.contact == LAVA
        self.legs += 1
        self.ashore = False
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
        """Dans la lave : cap corrigé touches tenues, un mouvement à la fois, chacun jugé par une lecture postérieure."""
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
        """Extinction : joueur relu dans l'eau vue pendant ``wet_seconds``, sans touche, puis tête hors de l'eau.
        ``None``, ``not_wet`` ou le motif de l'arrêt."""
        until, since = self.clock() + self.fire.wet_max, None
        while since is None or self.last.at - since < self.fire.wet_seconds:
            if self.clock() > until:
                return "not_wet"
            self._pause(self.fire.pause)
            why = self._seen()
            if why is not None:
                return why
            if self.contact is not None or not self._wet():
                since = None
            elif since is None:
                since = self.last.at
        self.level = top_cell(self.fluids, touching(self.fluids, self.last.position, WATER), WATER)
        self.memory.clear()
        self.extinguished = self.in_water = True
        surfaced = self.float_up(self.limits.settle)
        return None if surfaced == HEAD_OUT else surfaced

    # -- lectures et fin ---------------------------------------------------------------------------------------------

    def _note(self, reading):
        """Retient une lecture utilisable et ce qu'elle prouve : contact, eau, santé."""
        self.last = reading
        self.contact = burning_contact(self.terrain, self.fluids, reading.position)
        if self.contact is not None:
            self.memory.note(self.contact, reading.at, self.dimension)
        self.in_water = True if self._wet() else None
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
        return self._finish("burning" if self.ashore else "stopped", reason)

    def _finish(self, status, reason):
        """Clôt la demande sur une lecture postérieure au relâchement. Sans elle : ``uncertain``."""
        if self.final is None:
            reading = self._read()
            if reading.usable:
                self._note(reading)
                self.final = reading
        if self.ashore:
            self.in_water = False
        self.status, self.reason = "uncertain" if self.final is None else status, reason
        return self


# -- raccordement à ``ScreenControl`` ---------------------------------------------------------------------------------

def _known(control):
    return len(control.terrain), len(control.fluids)


def fire_alert(control, reading):
    """``lava`` ou ``fire`` si la réaction doit passer avant toute autre action, sinon ``None``. Elle cède sa priorité
    après une issue de ``FIRE_GIVEN_UP`` tant que les cartes n'ont rien appris : chercher un sol ou de l'eau reste
    possible."""
    if ("escape_fire" not in control.internal or control.zone is None or reading.screen != "jeu"
            or reading.position is None or control.fluids.dimension not in (None, reading.dimension)):
        return None
    now, memory = control.inputs.clock(), control.fire_memory
    cause = burning_contact(control.terrain, control.fluids, reading.position)
    if cause is not None:
        memory.note(cause, now, reading.dimension)
    elif touching(control.fluids, reading.position, WATER):
        memory.clear()
    cause = cause or memory.cause(now, reading.dimension)
    if cause is None:
        control.fire_given_up = None
    return None if control.fire_given_up == _known(control) else cause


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
    control.calibration()  # réglages de souris inconnus : ``InputRefused``, avant toute entrée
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
        memory=control.fire_memory, dimension=dimension)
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
        control.fire_given_up = _known(control) if runner.reason in FIRE_GIVEN_UP else None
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
