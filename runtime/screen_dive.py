"""Plongée au backend écran : ``dive_to`` (EAU-05, EAU-06, EAU-07 ; docs/eau-et-bateaux.md, tâche A3). Les décisions
sont dans ``minecraftia.dive`` et ``minecraftia.air_watch``.

``ScreenDiver`` ajoute à ``ScreenSwimmer`` une descente entre deux passages à la surface : nage jusqu'au-dessus de la
case, tête prouvée sortie, ``key.sneak`` tenue et surveillée, puis remontée bornée (``float_up``). Les gardes de surface
de la nage sont inchangées ; la descente a les siennes.

- L'échéance est absolue, fixée à la dernière preuve de tête sortie avant la descente. Elle décide quand remonter et
  juge l'issue ; elle n'interrompt **jamais** la remontée, qui garde sa propre borne.
- Tout arrêt ordinaire, et une erreur imprévue pendant la descente : ``key.sneak`` relâchée, puis remontée bornée.
- Arrêt d'urgence, focus perdu, envoi en échec : tout est relâché, **aucune** entrée ne suit, ``in_water`` le signale.
"""

import math
from functools import partial

from runtime.screen_effects import breath_of
from runtime.screen_swim import RISE_AFTER, ScreenSwimmer, run_swim

from minecraftia.air_watch import AirWatch
from minecraftia.dive import (
    DEFAULT_DIVE_LIMITS,
    REACHED,
    DiveMonitor,
    ascent_refusal,
    body_columns,
    plan_dive,
    swept_refusal,
)
from minecraftia.screen_input import InputRefused, resolve_binding
from minecraftia.swim import ARRIVED, HEAD_OUT, SwimRefused, center, column_of, flat
from minecraftia.water_config import DEFAULT_WATER

SNEAK = frozenset({"sneak"})
OVERRUN = "dive_overrun"
DESCENT_MAX = 50.0  # s : un maintien surveillé dure 60 s au plus ; l'avance minimale exigée finit bien avant


class ScreenDiver(ScreenSwimmer):
    """Une demande de plongée. ``water`` : ``WaterSettings`` de la session (``max_dive_seconds``). ``breath`` (D1) :
    ``screen_effects.Breath``, respiration aquatique relue à chaque lecture. Prouvée, elle porte la durée admise à la
    durée restante moins 10 s, jamais moins que la durée ordinaire ; perdue, la durée ordinaire reprend aussitôt."""

    def __init__(self, *args, water=DEFAULT_WATER, dive_limits=DEFAULT_DIVE_LIMITS, breath=None, **options):
        super().__init__(*args, **options)
        self.water, self.dive_limits, self.breath, self.breathing = water, dive_limits, breath, False
        if breath is not None:
            self.reader = breath.reader(self.reader)
        self.dive_seconds = self.deepest = self.descent_end = self.overrun = None

    def report(self):
        """Compte rendu de la nage, plus : durée réelle depuis la dernière tête sortie avant la descente (jusqu'à la
        preuve suivante, sinon jusqu'à la fin de la demande), dépassement, motif de fin de la descente, hauteur la plus
        basse lue pendant celle-ci."""
        return {**super().report(),
                "dive_seconds": None if self.dive_seconds is None else round(self.dive_seconds, 2),
                "dive_overrun": self.overrun, "descent_end": self.descent_end, "breathing": self.breathing,
                "deepest": None if self.deepest is None else round(self.deepest, 2)}

    def dive(self, to, hint=None):
        """Descend dans la case ``to`` puis ressort la tête. ``dived`` seulement si les deux sont lus, dans la durée."""
        limits, column = self.dive_limits, (to[0], to[2])
        self._begin(hint)
        plan = plan_dive(self.terrain, self.fluids, to, self.level, self._admitted(self.clock()), limits, self.limits)
        self._check_before(to, column)
        for _ in range(limits.swim_tries):
            if not self._away(column):
                break
            reason = self._go(column, set())
            if reason != ARRIVED:
                return self._done("stopped", reason)
        reason = self._ready(plan)
        if reason is not None:
            return self._done("stopped", reason)
        began = self.final.at
        admitted = self._admitted(began)
        if plan.seconds > admitted:  # effet perdu ou trop entamé pendant la nage jusqu'à la colonne
            return self._done("stopped", "dive_too_long")
        self.breathing = admitted > self.water.max_dive_seconds
        try:
            why = self._descend(plan, began + self.water.max_dive_seconds)
            surfaced = self._surface(self.limits.settle)
            self._reject(plan, why)
            if why == REACHED and surfaced != HEAD_OUT:
                why = surfaced
            self._done("dived" if why == REACHED else "stopped", why)
        finally:
            self._judge_time(began)
        return self

    def _reject(self, plan, why):
        """Descente manquée là où l'eau n'était que déduite (D10), une fois remonté : la case devant (``path_blocked``),
        ou celle du joueur et tout le reste (``damage``), ne le seront plus de la session."""
        if why not in ("path_blocked", "damage") or self.deepest is None:
            return
        here = math.floor(self.deepest + 0.1)
        x, bottom, z = plan.to
        rows = (here - 1,) if why == "path_blocked" else range(bottom, here + 1)
        self.fluids.reject([(x, y, z) for y in rows])

    def _admitted(self, began):
        """Durée admise, en secondes, d'une plongée commencée à ``began``, jugée sur la dernière lecture de l'effet."""
        end = None if self.breath is None else self.breath.deadline(self.clock())
        return self.water.max_dive_seconds if end is None else max(self.water.max_dive_seconds, end - began)

    def _judge_time(self, began):
        """Compare la fin réelle à l'échéance. Dépassée : jamais ``dived``, motif ``dive_overrun``, que la tête soit
        ressortie ou non. Une interruption garde son propre motif : ``dive_overrun`` le dit alors à part."""
        proven = self.head_out is True and self.final is not None
        end = self.final.at if proven else self.clock()
        self.dive_seconds, self.overrun = end - began, end > began + self._admitted(began)
        if self.overrun and self.status != "interrupted":
            self.reason = OVERRUN
            if self.status == "dived":
                self.status = "stopped"

    def _away(self, column):
        return math.dist(flat(self.last.position), center(column)) > self.dive_limits.center_tolerance

    def _check_before(self, to, column):
        """Derniers refus avant toute entrée : zone, touche de descente, ligne de nage jusqu'à la colonne."""
        x, z = center(column)
        if not self.zone_ok((x, to[1] + 0.5, z)):
            raise SwimRefused("out_of_zone", "la case visée sort de la zone autorisée.")
        mode = self.profile.sneak_toggle
        if not mode.ok:
            raise SwimRefused("sneak_mode_unknown", "réglage « S'accroupir » (maintenir ou basculer) non lu.")
        if mode.value:
            raise SwimRefused("sneak_toggled", "« S'accroupir » bascule : relâcher la touche ne ferait pas remonter.")
        if resolve_binding(self.profile, "key.sneak") == resolve_binding(self.profile, "key.jump"):
            raise SwimRefused("sneak_is_jump", "une même touche descend et remonte.")
        if self._away(column):
            code = self._refusal(column, started=False)
            if code is not None:
                raise SwimRefused(code, "la nage jusqu'au-dessus de la case est refusée.")

    def _ready(self, plan):
        """Tête prouvée sortie, dérive connue, remontée libre depuis la place réelle du joueur, santé et air lus :
        ``None``, ou le motif qui interdit de descendre."""
        reason = self._prepare(lambda position, drift: self.last.yaw, measure=self.drift is None)
        if reason is not None:
            self.float_up()
            return reason
        surfaced = self.float_up()
        if surfaced != HEAD_OUT:
            return surfaced
        start, low = self.final, plan.to[1]
        here = body_columns(start.position)
        if (column_of(start.position) != plan.column
                or ascent_refusal(self.terrain, self.fluids, here, low, self.level, deduced=True) is not None):
            return "off_column"
        if swept_refusal(self.terrain, self.fluids, start.position, self.drift, plan.seconds, low, self.level,
                         deduced=True):
            return "drift"
        if start.health is None:
            return "health_unknown"
        if start.air is None:
            return "air_unknown"
        return "low_air" if start.air <= self.limits.low_air else None

    def _descend(self, plan, deadline):
        """Descente surveillée, ``key.sneak`` seule ; rend le motif de sa fin, touches relâchées."""
        start, state = self.final, {"why": None}
        air = AirWatch(start.at)  # preuve de tête sortie dont part le compte de l'immersion
        self.safety = self._watch()  # sans surface à tenir : la tête doit passer sous l'eau
        self.safety.health = start.health

        def clear(position, low):
            return ascent_refusal(self.terrain, self.fluids, body_columns(position), low, self.level,
                                  deduced=True)

        monitor = DiveMonitor(plan, deadline, self.safety, air, clear, self.dive_limits, self.limits,
                              None if self.breath is None else self.breath.deadline)
        self.head_out = self.final = None

        def step(reading, now):
            if reading.usable:
                y = reading.position[1]
                self.deepest = y if self.deepest is None else min(self.deepest, y)
            state["why"] = monitor.step(reading, now)
            return SNEAK if state["why"] is None else None

        try:
            self._hold(("sneak",), step, min(plan.max_seconds, DESCENT_MAX) + 1.0, "dive_to")
        except InputRefused:
            self.descent_end = cause = self.reason
            if cause in RISE_AFTER:
                self._surface()
                self.status, self.reason = "interrupted", cause
            raise
        self.descent_end = state["why"]
        return state["why"]

    def _surface(self, settle=0.0):
        """``float_up`` après la descente. ``key.sneak`` est souvent Maj : juste relâchée, Windows peut la dire encore
        tenue et refuser la remontée. Les essais continuent alors aussi longtemps qu'une remontée peut durer
        (``rise_seconds``), au-delà du délai prévu au budget (``release_seconds``) s'il le faut : renoncer laisserait le
        joueur sous l'eau. Chaque attente est gardée. Ensuite seulement : ``interrupted``, ``modifiers_held``."""
        until = None
        while True:
            try:
                return self.float_up(settle)
            except InputRefused as error:
                if error.code != "modifiers_held":
                    raise
                until = self.clock() + self.limits.rise_seconds if until is None else until
                if self.clock() >= until:
                    raise
            try:
                self.inputs.wait_guarded(self.dive_limits.release_wait, emitted=True)
            except InputRefused as error:
                self.status, self.reason, self.head_out = "interrupted", error.code, None
                raise


def run_dive(control, action, before):
    """Exécute ``dive_to`` par le même circuit que la nage (``run_swim``) : refus, compte rendu et preuve communs."""
    to = tuple(math.floor(value) for value in action.target)
    run_swim(control, action, before,
             make=partial(ScreenDiver, water=control.water_settings, breath=breath_of(control, before.session_id)),
             request=lambda diver: diver.dive(to, before.reading.position))


__all__ = ["ScreenDiver", "run_dive"]
