"""Trajet immergé sous respiration aquatique prouvée, au backend écran : ``swim_breathing`` (SUB-01, SUB-04,
docs/eau-et-bateaux.md, tâche D7). Les décisions sont dans ``minecraftia.breath_trip``.

``ScreenBreather`` part d'une surface, va à une case d'eau vue, y mène les étapes demandées, puis revient par le même
chemin. Il reprend de ``ScreenCaver`` la mise à la surface, la conduite, le retour et les lectures réduites.

- Durée et icône prouvées, sinon aucun départ. L'icône est relue à **chaque** lecture (``screen_effects.Breath``) :
  effet non vu, illisible, périmé ou finissant, air qui n'est plus plein : retour immédiat.
- Une étape est ``(Stay, run)`` ; ``run(nageur, juge)`` rend ``None`` ou le motif de son échec. ``juge(lecture,
  heure)`` : toutes les gardes, à appeler à chaque lecture. Un motif qu'il a rendu met fin au trajet, même si l'étape
  l'ignore. Une étape finit en vue de jeu, touches relâchées, joueur dans sa case. L'effet et l'air sont relus avant
  l'étape suivante.
- Le retour n'a d'autre garde que la fenêtre, l'arrêt d'urgence et ses propres bornes : aucune autre issue n'existe.
- Arrêt d'urgence, focus perdu, envoi en échec : tout est relâché, **aucune** entrée ne suit, ``in_water`` le signale.
"""

import math
from dataclasses import replace
from functools import partial

from runtime.minecraft_control import ControlError
from runtime.screen_cave import HOLD_SECONDS, BandTracker, ScreenCaver
from runtime.screen_effects import breath_of
from runtime.screen_rapids import RISE_AFTER, UNDER_DRIFT
from runtime.screen_swim import run_swim

from minecraftia.air_watch import FULL_AIR
from minecraftia.breath_trip import (
    ABSENT,
    DEFAULT_TRIP_LIMITS,
    DETAILS,
    STAY_OVERRUN,
    STAYED,
    VISITED,
    Hover,
    PlaceGuide,
    Stay,
    judge_effect,
    plan_trip,
    strayed,
    time_refusal,
)
from minecraftia.cave import PROVEN, AirProof, Passage
from minecraftia.engine import Stopped
from minecraftia.screen_input import InputRefused
from minecraftia.screen_walk import heading
from minecraftia.state import FocusLost, Uncertain
from minecraftia.survival import HURT_HEALTH
from minecraftia.swim import ARRIVED, HEAD_OUT, SwimRefused, center, column_of, flat

BREATH_CAPABILITIES = ("swim_breathing",)
AIR_DROPS, OTHER_EXIT, OVERRUN = "air_dropping", "other_exit", "effect_overrun"
# Après ces interruptions, aucune entrée ne suit, pas même le retour.
CUTS = frozenset({"stopped", "focus_lost", "focus_failed", "send_failed", "release_failed", "monitor_down",
                  "modifiers_held"})


class StepFailed(Uncertain):
    """Erreur imprévue d'une étape : le joueur est revenu, l'effet de l'étape reste incertain."""

    code = "step_error"


def linger(seconds):
    """Étape qui tient la place ``seconds`` s, l'effet étant relu à chaque lecture."""
    return Stay("linger", seconds, blind=0.0), lambda trip, judge: trip.hover(seconds, judge)


class ScreenBreather(ScreenCaver):
    """Une demande de trajet. ``breath`` : ``screen_effects.Breath`` de la session."""

    steady = AirProof.AGREE  # effet déjà prouvé : attendre l'air plein n'apprend rien de plus (2 s gagnées en jeu)

    def __init__(self, *args, trip_limits=DEFAULT_TRIP_LIMITS, **options):
        super().__init__(*args, **options)
        self.trip_limits, self.plan, self.steps, self.stays = trip_limits, None, (), []
        self.effect = self.lost_at = self.airless = None  # dernier effet prouvé ; perdu depuis ; s sans lui
        self.caught, self.judged, self.gap = None, 0.0, 0.0  # étape : motif du juge, relecture, écart

    def report(self):
        """Compte rendu de la nage, plus : ``breathing`` (effet prouvé à la dernière lecture), étapes menées avec durée
        annoncée et réelle, motif du demi-tour, autre issue, pire temps sans air prévu si l'effet se perdait
        (``airless_max``), s'il dépasse l'air ordinaire (``airless_over_ordinary`` : noyade possible) et temps réel
        sans l'effet."""
        found = super().report()
        del found["pockets"], found["air"]  # sous cet effet, aucun air n'est prouvé
        return {**found, "detail": DETAILS.get(self.reason), "breathing": self.breathing,
                "stays": [dict(stay) for stay in self.stays],
                "airless_max": None if self.plan is None else round(self.plan.airless, 2),
                "airless_over_ordinary": (None if self.plan is None
                                          else self.plan.airless > self.water.max_dive_seconds),
                "airless_seconds": None if self.airless is None else round(self.airless, 2)}

    def _effect(self):
        """Motif qui interdit de partir ou de continuer, ou ``None`` : effet prouvé à cet instant. Remplace la règle de
        D3, qui refuse au contraire tout départ sous cet effet."""
        effect, why = (None, ABSENT) if self.breath is None else judge_effect(self.breath.book, self.clock())
        self.breathing = effect is not None
        if effect is not None:
            self.effect = effect
        elif self.lost_at is None and self.effect is not None:
            self.lost_at = self.effect.seen_at
        return why

    # -- demande -------------------------------------------------------------------------------------------------------

    def visit(self, to, steps=(), hint=None):
        """Va à la case des pieds ``to``, y mène ``steps`` dans l'ordre et revient. ``visited`` seulement si toutes ont
        réussi dans leur durée et si la tête est ressortie au départ, avant la fin de l'effet."""
        self._begin(hint)
        if not self.last.usable:
            raise SwimRefused("unreadable", "position ou lacet illisible.")
        why = self._effect()
        if why is not None:
            raise SwimRefused(why, DETAILS[why])
        x, z = column_of(self.last.position)
        self.steps = tuple(steps)
        self.plan = plan_trip(self.terrain, self.fluids, (x, self.level, z), to, self.effect, self.clock(),
                              [stay for stay, _ in self.steps], self.trip_limits, self.cave_limits, self.limits,
                              allowed=self._allowed)
        self._sneak_ready()
        self.watching = False  # sous un plafond, un saut sans montée est normal : ``Guide`` juge l'avance
        why = self._depart()
        if why is not None:
            return self._done("stopped", why)
        began = self.last.at
        try:
            why = self._submerged(self._there, self._return)
            self.turned_back = None if why == VISITED else why
            back = self._submerged(self._return, self._return)
        finally:
            self.fluids.reject(self.condemned)
            self._close(began)
        if why == VISITED:
            why = (back if back != HEAD_OUT else OTHER_EXIT if self.exit is not None
                   else OVERRUN if self.overrun else VISITED)
        return self._done(VISITED if why == VISITED else "stopped", why)

    def _depart(self):
        """Tête sortie, dérive, cap, air relu plein et bande repérée, puis le temps compté de nouveau avec ce que ces
        préparatifs ont pris : ``None``, ou le motif qui interdit de descendre."""
        plan = self.plan
        self.leg = Passage(plan.home, plan.home, plan.cells, plan.out, plan.back)
        self.drift, self.safety, self.barred, self.reached = None, self._watch(), set(), 0
        ahead = next((cell for cell in plan.cells if column_of(cell) != column_of(plan.home)), None)
        why = self._start(lambda position, drift: self.last.yaw if ahead is None
                          else heading(flat(position), center(column_of(ahead))))
        if why is None and math.hypot(*self.drift) > UNDER_DRIFT:
            why = "drift"
        if why is None:
            why = self._prove_air(plan.home)  # ``_effect`` y est jugé à chaque lecture
            why = None if why == PROVEN else why
        if why is None and self.band is not None and not self.band.pin():
            why = "unreadable"  # sans bande repérée, une lecture immergée demanderait un étalonnage
        if why is None:
            why = self._effect() or self._time(plan.out, plan.stays, plan.back, self.clock())
        if why is None:
            self.home = plan.home
        return why

    def _time(self, ahead, stays, back, now):
        return time_refusal(self.effect, now, ahead, stays, back, self.trip_limits)

    def _close(self, began):
        """Durées réelles, jugées sur la preuve de tête sortie, sinon sur l'heure présente."""
        out = self.head_out is True and self.final is not None
        end = self.final.at if out else self.clock()
        self.dive_seconds, self.overrun = end - began, end > self.effect.end
        self.airless = None if self.lost_at is None else end - self.lost_at
        if out and self.band is not None:
            self.band.release()

    # -- trajets longs -------------------------------------------------------------------------------------------------

    def _hold(self, names, step, seconds, label):
        """Un maintien de ``_drive`` est renouvelé après ``slice_seconds`` : une longue ligne droite, mêmes touches
        tenues, dépasserait sinon sa durée, et l'erreur couperait le trajet ou le retour."""
        if seconds != HOLD_SECONDS:
            return super()._hold(names, step, seconds, label)
        until = self.clock() + self.trip_limits.slice_seconds

        def renewed(reading, now):
            keep = step(reading, now)
            return None if keep and now >= until else keep

        return super()._hold(names, renewed, seconds, label)

    def _return(self):
        """Retour de D3. Sans issue dans la borne de détour de D3, faite pour des passages courts : un second passage,
        borné par ``TripLimits``. Le détour court passe d'abord : l'effet est peut-être perdu."""
        why, near = super()._return(), self.cave_limits
        if why == HEAD_OUT:
            return why
        self.cave_limits = replace(near, detour_seconds=max(near.detour_seconds, self.trip_limits.detour_seconds),
                                   max_nodes=max(near.max_nodes, self.trip_limits.max_nodes))
        try:
            return super()._return()
        finally:
            self.cave_limits = near

    # -- aller et étapes -----------------------------------------------------------------------------------------------

    def _there(self):
        """Aller, puis étapes. ``visited``, ou le motif du demi-tour."""
        plan, left = self.plan, list(self.steps)
        safety, self.lost_at = self._under_watch(self.last), None
        guide = PlaceGuide(plan.cells, plan.home, self.terrain, self.clock(), self.cave_limits, self.limits,
                           afloat=True)
        why = self._drive(guide, partial(self._judge, guide, safety, plan.stays))
        if why != ARRIVED:
            self._reject(guide, why)
            return why
        while True:
            # Effet, air et temps relus avant de décider de la suite, durée réelle de l'étape précédente comprise.
            seen = self._reread(guide, safety, [stay for stay, _ in left])
            if seen is not None:
                return seen
            if not left:
                return VISITED
            stay, run = left.pop(0)
            why = self._stay(stay, run, partial(self._judge_here, guide, safety, ()))
            if why is not None:
                return self.caught or self._reread(guide, safety, ()) or why

    def _reread(self, guide, safety, stays):
        """Une lecture, sur place : ``None``, ou le motif qui impose de repartir."""
        why = self._drive(self._hover_until(-math.inf), partial(self._judge_here, guide, safety, stays))
        return None if why == STAYED else why

    def _hover_until(self, until):
        return Hover(self.plan.to, self.plan.home, self.terrain, self.clock(), until, self.cave_limits, self.limits,
                     drift=self.trip_limits.drift)

    def hover(self, seconds, judge):
        """Tient la place ``seconds`` s, ``judge`` à chaque lecture : ``None``, ou son motif. Pour les étapes."""
        until = self.clock() + seconds
        while self.clock() < until:
            why = self._drive(self._hover_until(min(until, self.clock() + self.trip_limits.slice_seconds)), judge)
            if why != STAYED:
                return why
        return None

    def _judge(self, guide, safety, stays, reading, now):
        """Gardes de chaque lecture hors du retour : ``None``, ou le motif du demi-tour. Aucune lecture douteuse n'est
        tolérée. ``stays`` : étapes encore à faire ; dès qu'elles ne tiennent plus, continuer ne servirait à rien."""
        if not reading.usable:
            return "unreadable"
        why = self._effect() or safety.step(reading, now)
        if why is None and reading.air is None:
            why = "air_unknown"
        if why is None and reading.air < FULL_AIR:  # parti l'air plein : il ne baisse que si l'effet n'agit plus
            why = AIR_DROPS
        if why is None:
            why = self._time(0.0, stays, guide.back(reading.position), now)
        return why or self._way_refusal(guide, reading.position)

    def _judge_here(self, guide, safety, stays, reading, now):
        why = self._judge(guide, safety, stays, reading, now)
        if why is None and strayed(self.plan.to, reading.position, self.trip_limits):
            why = "off_path"
        return why

    def _stay(self, stay, run, judge):
        """Mène une étape et mesure sa durée réelle. ``None``, ou le motif de son échec : celui du juge, le sien, ou
        ``stay_overrun`` si sa durée, ou un intervalle sans relecture, a dépassé l'annonce."""
        slack = self.limits.max_age + self.cave_limits.release_seconds  # une lecture et un relâchement, déjà comptés
        began = self.judged = self.clock()
        self.caught, self.gap = None, 0.0

        def watch(reading, now):
            self.gap, self.judged = max(self.gap, now - self.judged), now
            found = judge(reading, now)
            if found is None and now - began > stay.seconds + slack:
                found = STAY_OVERRUN
            self.caught = self.caught or found
            return self.caught

        why = failure = None
        try:
            why = run(self, watch)
        except Exception as error:
            failure = error
        seconds, self.gap = self.clock() - began, max(self.gap, self.clock() - self.judged)
        self.stays.append({"name": stay.name, "announced": stay.seconds, "seconds": round(seconds, 2)})
        if failure is not None:
            why = self._failed(stay, failure)
        if self.caught is None and why is None and (seconds > stay.seconds + slack or self.gap > stay.blind + slack):
            return STAY_OVERRUN
        return self.caught or why

    def _failed(self, stay, error):
        """Étape finie par une erreur. Refus sans aucune entrée : son motif est rendu, le trajet revient. Arrêt
        d'urgence, focus perdu, envoi en échec : relevée aussitôt, rien ne suit. Sinon le joueur est ramené, puis
        l'erreur relevée : l'effet de l'étape reste incertain."""
        if isinstance(error, (Stopped, FocusLost, ControlError)):  # ``ControlError`` : garde ou envoi du bureau
            self.cut = self.cut or ("stopped" if isinstance(error, Stopped) or str(error).startswith("Stopped")
                                    else "focus_lost" if isinstance(error, FocusLost) else "send_failed")
            self._interrupted(error, self.cut)
            raise error
        if isinstance(error, InputRefused):
            code = self.cut or error.code
            if not getattr(error, "emitted", False) and code not in CUTS:
                return code
            if code not in CUTS and code not in RISE_AFTER:  # pour ``RISE_AFTER``, ``_submerged`` ramène le joueur
                self._return()
            self._interrupted(error, code)
            raise error
        self._return()
        self._interrupted(error, StepFailed.code)
        raise StepFailed(f"{stay.name} : erreur imprévue pendant l'étape ({error}) ; relire, aucun renvoi.") from error

    def _interrupted(self, error, code):
        """Issue d'une étape coupée. Le trajet a déjà agi : jamais un refus « sans entrée »."""
        self.status, self.reason = "interrupted", code
        if code in CUTS:
            self.head_out = None
        if isinstance(error, InputRefused):
            error.emitted = True


# -- raccordement à ``ScreenControl`` ---------------------------------------------------------------------------------

def run_breath_trip(control, action, before, steps=None, *, hurt_ok=False):
    """Exécute ``swim_breathing`` par le circuit de la nage : refus, compte rendu et preuve communs. ``steps`` : étapes
    d'une autre capacité du backend ; sinon ``action.quantity`` secondes sur place, s'il est donné. ``hurt_ok`` : un
    coup reçu n'arrête pas le trajet tant que la santé tient le seuil (``HURT_HEALTH`` au moins)."""
    to = tuple(math.floor(value) for value in action.target)
    if steps is None:
        steps = () if action.quantity is None else (linger(action.quantity),)

    def request(trip):
        if hurt_ok:
            trip.hurt_ok, trip.min_health = True, max(trip.min_health, HURT_HEALTH)
        reader = trip.icons.inner.inner  # sous les relectures de l'icône (``IconReader``, ``Breath``)
        if getattr(reader, "tracker", None) is not None:
            trip.band = reader.tracker = BandTracker(reader.tracker)
        trip.visit(to, steps, before.reading.position)

    run_swim(control, action, before,
             make=partial(ScreenBreather, water=control.water_settings, breath=breath_of(control, before.session_id)),
             request=request)


__all__ = ["BREATH_CAPABILITIES", "ScreenBreather", "StepFailed", "linger", "run_breath_trip"]
