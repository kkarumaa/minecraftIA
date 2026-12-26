"""Eaux difficiles au backend écran (DIF-01 à DIF-03 ; docs/eau-et-bateaux.md, tâche B1) : ``cross_current``,
``follow_fall``, ``leave_pull``, ``ride_bubbles``, ``swim_under_ice``, ``leave_ice``. Les décisions sont dans
``minecraftia.rapids``, ``minecraftia.bubbles`` et ``minecraftia.ice``.

``ScreenRapids`` réutilise la nage (A2) et la plongée (A3) sans changer leurs gardes. Chaque refus de plan précède toute
entrée. Tout arrêt ordinaire finit par une remontée bornée, ou par la sortie connue la plus sûre (côté ouvert d'une
chute, trou dans la glace). Arrêt d'urgence, focus perdu, envoi en échec : tout est relâché, **aucune** entrée ne suit.

Pendant une nage ordinaire, chaque lecture sous l'eau passe aussi par ``PushMeter`` : une aspiration reconnue arrête la
demande et la colonne est quittée aussitôt.
"""

import inspect
import math
import time
from functools import partial

from runtime import screen_dive, screen_swim
from runtime.screen_dive import SNEAK, ScreenDiver
from runtime.screen_swim import JUMP, SWIM, ScreenSwimmer, run_swim, swim_proven

from minecraftia.air_watch import AirWatch
from minecraftia.block_break import permits
from minecraftia.bubbles import (
    CALM,
    LIFT,
    LIFTS,
    PULL,
    PushMeter,
    calm_column,
    column_kind,
    eyes_under,
    pulling_columns,
)
from minecraftia.dive import ascent_refusal, body_columns
from minecraftia.ice import (
    DEFAULT_ICE_LIMITS,
    ceiling,
    ice_exit,
    plan_under,
    under_time,
    underwater_break_time,
)
from minecraftia.rapids import DEFAULT_RAPIDS_LIMITS, REACHED, FallMonitor, choose_arrival, plan_crossing, plan_fall
from minecraftia.screen_input import InputRefused, plan_smooth_look
from minecraftia.screen_walk import angle_gap, heading
from minecraftia.state import Uncertain
from minecraftia.swim import (
    ARRIVED,
    HEAD_OUT,
    REROUTE,
    SAFETY,
    RiseMonitor,
    SwimReading,
    SwimRefused,
    center,
    column_ahead,
    column_of,
    compensate,
    flat,
    head_out,
    known_banks,
    swimmable,
)
from minecraftia.terrain import PLAYER_HEIGHT

RAPIDS_CAPABILITIES = ("cross_current", "follow_fall", "leave_pull", "ride_bubbles", "swim_under_ice", "leave_ice")
ICE_BREAKERS = frozenset({"swim_under_ice", "leave_ice"})  # peuvent casser de la glace : l'inventaire peut changer
BELOW = "below"  # arrêté sous la glace à casser
# Interruptions qui ne viennent ni du joueur, ni de la fenêtre, ni des entrées : définies par la nage ou la plongée.
RISE_AFTER = getattr(screen_swim, "RISE_AFTER", None) or screen_dive.RISE_AFTER
# Maintiens d'une étape de ``_submerged`` : une erreur y mène à la sortie de secours de l'étape, jamais à un saut.
OWN_RESCUE = frozenset({"follow_fall", "leave_fall", "swim_under_ice", "ice_aim", "leave_ice", "swim_aim", "swim_rise"})
# Constantes supposées, **à qualifier** en jeu.
TURN_TOLERANCE = 5.0  # degrés : cap d'un déplacement court sous l'eau
TURN_SECONDS = 2.0  # s au plus pour s'orienter sous l'eau
ESCAPE_SECONDS = 2.5  # s de poussée hors d'une colonne qui aspire
LIFT_PROOF = 1.2  # s, toutes touches relâchées, pour mesurer la poussée d'une colonne qui remonte
UNDER_DRIFT = 0.3  # blocs/s : dérive au-delà de laquelle on ne passe pas sous la glace
LOOK_UP = (60.0, 60.0, 60.0, 60.0)  # degrés vers le haut, en mouvements successifs : butée à la verticale


class PulledDown(Uncertain):
    """Aspiration reconnue pendant une nage ordinaire : touches relâchées, la colonne reste à quitter."""


class ScreenRapids(ScreenDiver):
    """``may_break(case, bloc)`` : ``None`` ou le motif du refus de cassage ; ``identify()`` : ``(bloc visé,
    identifiant)`` lus sans entrée, ou ``None`` ; ``pitch_gain()`` : degrés de tangage par count (positif vers le
    bas)."""

    def __init__(self, *args, rapids_limits=DEFAULT_RAPIDS_LIMITS, ice_limits=DEFAULT_ICE_LIMITS,
                 may_break=lambda cell, block: "breaking_not_permitted", break_time=lambda block: None,
                 identify=lambda: None, pitch_gain=None, **options):
        if "pitch_gain" in inspect.signature(ScreenSwimmer.__init__).parameters:
            options["pitch_gain"] = pitch_gain  # la nage s'en sert aussi, dès qu'elle l'accepte
        super().__init__(*args, **options)
        self.own_rescue, self.step_label = False, None
        self.rapids_limits, self.ice_limits = rapids_limits, ice_limits
        self.may_break, self.identify, self.pitch_gain = may_break, identify, pitch_gain
        self.break_time = break_time  # ``bloc`` -> durée de cassage sous l'eau (s), ou ``None`` : inconnue
        self.watching, self.push, self.arrival, self.prepared = True, None, None, False
        self.breaking = self.broken = None

    def report(self):
        """Compte rendu de la nage, plus : poussée reconnue, colonne d'arrivée, glace attaquée (``breaking``), glace
        prouvée cassée (``broken``)."""
        return {**super().report(), "push": self.push,
                "arrival": None if self.arrival is None else list(self.arrival),
                "breaking": None if self.breaking is None else list(self.breaking),
                "broken": None if self.broken is None else list(self.broken)}

    # -- aspiration reconnue pendant toute nage ordinaire --------------------------------------------------------------

    def _rise_after(self, cause):
        """Remontée que ``ScreenSwimmer._hold`` commande après une erreur imprévue. Sans effet dans une étape de
        ``_submerged``, qui a sa propre sortie de secours : sauter ferait remonter la chute ou plaquerait le joueur sous
        la glace. Sinon, celle du parent, s'il en a une."""
        if self.own_rescue and self.step_label in OWN_RESCUE:
            return
        self.watching = False  # la remontée ne doit pas remplacer l'erreur par une aspiration reconnue
        rise = getattr(super(), "_rise_after", None)
        if rise is not None:
            rise(cause)

    def _hold(self, names, step, seconds, label):
        self.step_label = label
        if not self.watching:
            return super()._hold(names, step, seconds, label)
        meter, state = PushMeter(), {"keys": frozenset(names), "pulled": False}

        def watched(reading, now):
            if meter.step(reading, state["keys"], reading.usable and eyes_under(self.fluids, reading.position)) == PULL:
                state["pulled"] = True
                return None
            keep = step(reading, now)
            state["keys"] = keep or frozenset()
            return keep

        super()._hold(names, watched, seconds, label)
        if state["pulled"]:
            self.push = PULL
            raise PulledDown("pulled_down : aspiration vers le fond reconnue.")

    def _prepare(self, aim, *, measure=True):
        if self.prepared:  # tête sortie, dérive et cap viennent d'être prouvés par ``_reach``
            self.prepared = False
            return None
        return super()._prepare(aim, measure=measure)

    def _guarded(self, request):
        """Mène ``request`` ; une aspiration reconnue y met fin et la colonne est quittée aussitôt."""
        try:
            return request()
        except PulledDown:
            self._escape()
            return self._done("stopped", PULL)

    # -- DIF-01 : courant ----------------------------------------------------------------------------------------------

    def cross(self, column, hint=None):
        """Traverse un courant jusqu'à ``column`` ou, en biais, une arrivée voisine de la même rive."""
        self._begin(hint)
        end = center(column)
        if not self.zone_ok((end[0], self.level + 0.9, end[1])):
            raise SwimRefused("out_of_zone", "l'arrivée sort de la zone autorisée.")
        columns = plan_crossing(self.terrain, self.fluids, self.last.position, column, self.level, self.entries,
                                self.rapids_limits)

        def request():
            avoid = set()
            reason = self._reach(self._inside(columns), avoid)
            if reason == ARRIVED:
                return self._done("crossed", ARRIVED)
            if reason not in SAFETY:  # autre rive hors d'atteinte : eau d'une berge connue
                shores = known_banks(self.terrain, self.fluids, self.last.position, self.level, self.entries, avoid)
                if shores and self._reach(self._inside(shore.water_column for shore in shores), avoid) == ARRIVED:
                    self.shore = next(shore for shore in shores if shore.water_column == self.arrival)
            return self._done("stopped", reason)
        return self._guarded(request)

    def _inside(self, columns):
        return tuple(column for column in columns
                     if self.zone_ok((center(column)[0], self.level + 0.9, center(column)[1])))

    def _reach(self, columns, avoid):
        """Mène à l'une de ``columns`` : dérive mesurée, arrivée choisie en biais, tronçon surveillé d'A2, et de même à
        chaque écart. ``arrived`` ou le motif du dernier arrêt."""
        limits, reason = self.limits, "current_too_strong"
        for _ in range(self.rapids_limits.tries):
            near = next((column for column in columns
                         if math.dist(flat(self.last.position), center(column)) <= limits.end_tolerance / 2), None)
            if near is not None:
                surfaced = self.float_up(limits.settle)
                if surfaced != HEAD_OUT:
                    return surfaced
                if math.dist(flat(self.final.position), center(near)) <= limits.end_tolerance:
                    self.arrival = near
                    return ARRIVED
            chosen = {"to": None}

            def aim(position, drift, chosen=chosen):
                to = chosen["to"] = choose_arrival(self.terrain, self.fluids, position, columns, self.level, drift,
                                                   avoid, chosen["to"])
                return None if to is None else compensate(flat(position), center(to), drift, limits)[0]

            reason = self._prepare(aim)
            if reason is not None:
                self.float_up()
                if reason == "drift":
                    return "current_too_strong"
                if reason == "look_unaligned":
                    continue
                return reason
            self.prepared = True
            reason = self._leg(chosen["to"], avoid)
            self.prepared = False
            if reason == ARRIVED:
                self.arrival = chosen["to"]
                return ARRIVED
            if reason in SAFETY:
                return reason
            if reason in REROUTE and reason != "drift":
                avoid.add(column_ahead(self.last.position, center(chosen["to"])))
        return reason

    # -- DIF-01 : chute ------------------------------------------------------------------------------------------------

    def fall(self, to, hint=None):
        """Remonte ou descend la chute d'eau de la case ``to`` ; réussie seulement à l'autre surface, tête sortie."""
        self._begin(hint)
        plan = plan_fall(self.terrain, self.fluids, self.last.position, to, self.level, self.water.max_dive_seconds,
                         self.entries, self.rapids_limits)
        x, z = center(plan.column)
        if not all(self.zone_ok((x, y, z)) for y in (plan.low, plan.high + 0.9)):
            raise SwimRefused("out_of_zone", "la chute sort de la zone autorisée.")
        self._sneak_ready()
        return self._guarded(lambda: self._fall(plan))

    def _fall(self, plan):
        first, ahead = (plan.side, plan.column) if plan.up else (plan.column, plan.side)
        reason = self._go(first, set())
        if reason != ARRIVED:
            return self._done("stopped", reason)
        reason = self._start(lambda position, drift: heading(flat(position), center(ahead)))
        if reason is not None:
            return self._done("stopped", reason)
        start, state = self.final, {"why": None, "rise": None, "done": None, "push": True}
        monitor = FallMonitor(plan, self.clock(), start.at + self.water.max_dive_seconds, self._under_watch(start),
                              AirWatch(start.at), self.rapids_limits)
        keys = SWIM if plan.up else SNEAK

        def step(reading, now):
            if state["rise"] is None:
                state["why"] = monitor.step(reading, now)
                if state["why"] is None:
                    return keys
                if state["why"] != REACHED or not plan.up:
                    return None
                state["rise"] = RiseMonitor(now, plan.high, self.limits, self.limits.settle)
                return SWIM
            state["done"] = state["rise"].step(reading, now)
            if state["done"] is not None:
                return None
            # En haut, le courant repousse vers le vide : l'avance reste tenue jusqu'au milieu de la chute. Une touche
            # relâchée ne se reprend pas dans le même maintien.
            state["push"] = state["push"] and (not reading.usable or nearer(reading.position))
            return SWIM if state["push"] else JUMP

        def nearer(position):
            (px, pz), (cx, cz), (sx, sz) = flat(position), center(plan.column), center(plan.side)
            return (px - cx) * (sx - cx) + (pz - cz) * (sz - cz) > 0

        def out():
            return self._leave_fall(plan)

        seconds = self.water.max_dive_seconds + self.limits.rise_seconds + 1.0
        self.watching = False  # une eau qui tombe pousse vers le bas : ``FallMonitor`` juge ici l'avance
        self._submerged(lambda: self._hold(("jump", "forward") if plan.up else ("sneak",), step, seconds,
                                           "follow_fall"), out)
        if plan.up and state["why"] == REACHED:
            self.level = plan.high
            self._rested(state["done"], state["rise"])
            if state["done"] == HEAD_OUT and swimmable(self.terrain, self.fluids,
                                                       column_of(self.final.position), plan.high):
                self.arrival = column_of(self.final.position)
                return self._done("climbed", REACHED)
            return self._done("stopped", "end_missed" if state["done"] == HEAD_OUT else state["done"])
        surfaced = self._submerged(out, out)
        if state["why"] != REACHED:
            return self._done("stopped", state["why"])
        if surfaced != HEAD_OUT or self.level != plan.low:
            return self._done("stopped", "end_missed")
        self.arrival = column_of(self.final.position)
        return self._done("descended", REACHED)

    def _leave_fall(self, plan):
        """Sort de la chute par son côté prouvé ouvert, à n'importe quelle hauteur, retombe dans le bassin et prouve la
        tête sortie. Côté finalement bloqué : remontée vers le haut de la chute."""
        limits, began = self.rapids_limits, self.clock()
        key = "back" if plan.up else "forward"
        state = {"out": column_of(self.last.position) == plan.side}

        def step(reading, now):
            if reading.usable:
                x, z = flat(reading.position)
                ahead = abs(x - center(plan.side)[0]) <= 0.6 and abs(z - center(plan.side)[1]) <= 0.6
                state["out"] = column_of(reading.position) == plan.side
                if state["out"] and ahead:
                    return None
            return None if now - began > limits.out_seconds else {key}

        if not state["out"]:
            self._released(lambda: self._hold((key,), step, limits.out_seconds + 1.0, "leave_fall"))
        inside = column_of(self.last.position) == plan.column and not state["out"]
        self.level = plan.high if inside else plan.low
        return self._released(lambda: self.float_up(0.0 if inside else limits.splash))

    # -- DIF-02 : bulles -----------------------------------------------------------------------------------------------

    def leave_pull(self, hint=None):
        """Quitte une colonne qui aspire, d'après son fond connu."""
        self._begin(hint)
        if not self._pulled_at(self.last.position):
            raise SwimRefused("no_pull", "aucune colonne connue pour aspirer ne touche le joueur.")
        why = self._escape()
        clear = why is None and self.final is not None and not self._pulled_at(self.final.position)
        return self._done("clear" if clear else "stopped", "clear" if clear else why or "still_in_pull")

    def _pulled_at(self, position):
        return pulling_columns(self.terrain, self.fluids, body_columns(position), self.level)

    def _escape(self):
        """Hors de la colonne qui aspire, saut tenu, vers l'eau calme connue la plus proche, puis remontée bornée. Sans
        elle, ou sans lecture : remontée seule. ``None`` si la tête est prouvée sortie."""
        self.watching = False
        self.head_out = None
        to = calm_column(self.terrain, self.fluids, self.last.position, self.level, self.zone_ok)
        why = "no_calm_water" if to is None else None
        if to is not None and self._turn(to):
            origin, began = body_columns(self.last.position), self.clock()

            def step(reading, now):
                if now - began > ESCAPE_SECONDS or now - self.last.at > self.limits.blind_max:
                    return None
                if reading.usable and not body_columns(reading.position) & (
                        self._pulled_at(self.last.position) or origin - {to}):
                    return None
                return SWIM
            self._hold(("jump", "forward"), step, ESCAPE_SECONDS + 1.0, "leave_pull")
        surfaced = self.float_up(self.limits.settle)
        return surfaced if surfaced != HEAD_OUT else why

    def ride(self, hint=None):
        """Remonte par une colonne de bulles : fond vu sous une eau vue, **et** poussée mesurée, touches relâchées. Sans
        cette mesure, le saut reprend aussitôt et l'issue n'est jamais ``lifted``."""
        self._begin(hint)
        column = column_of(self.last.position)
        if head_out(self.last.position, self.level):
            raise SwimRefused("already_out", "la tête est déjà hors de l'eau.")
        if self._pulled_at(self.last.position):
            raise SwimRefused("pull_on_path", "une colonne connue pour aspirer touche le joueur.")
        # Eau déduite admise, comme pour la plongée : seule la poussée mesurée prouve la colonne.
        kind = column_kind(self.terrain, self.fluids, column, self.level, True)
        if kind != LIFTS:
            raise SwimRefused("no_lift" if kind == CALM else "lift_unknown",
                              "la colonne du joueur n'est pas connue pour remonter.")
        low = min(math.floor(self.last.position[1]), self.level)
        code = ascent_refusal(self.terrain, self.fluids, body_columns(self.last.position), low, self.level, True)
        if code is not None:
            raise SwimRefused(code, "la remontée n'est pas entièrement vue et libre.")
        self.watching = False
        air, meter = AirWatch(), PushMeter()
        state = {"why": None, "lift": False, "rise": None, "began": None}

        def step(reading, now):
            if state["rise"] is None:
                state["began"], state["rise"] = now, RiseMonitor(now, self.level, self.limits)
            state["why"] = self._ride_stop(reading, now, air)
            if state["why"] is not None:
                return None
            found = meter.step(reading, frozenset(), eyes_under(self.fluids, reading.position))
            if found == LIFT:
                state["lift"], self.push = True, LIFT
            elif found == PULL:
                state["why"], self.push = PULL, PULL
                return None
            if state["rise"].step(reading, now) is not None:
                return None
            if not state["lift"] and now - state["began"] > LIFT_PROOF:
                state["why"] = "lift_unproven"
                return None
            return set()  # toutes les touches relâchées : seule la colonne porte le joueur

        if self.last.at is not None and self._ride_stop(self.last, self.last.at, air) is None:
            self._hold(("jump",), step, self.limits.rise_seconds + 1.0, "ride_bubbles")
        else:
            state["why"] = self._ride_stop(self.last, self.last.at, air)
        surfaced = self._escape() if state["why"] == PULL else self.float_up(self.limits.settle)
        why = state["why"] or (None if state["lift"] else "lift_unproven")
        if why is None and self.head_out:
            return self._done("lifted", "lifted")
        return self._done("stopped", why or surfaced)

    def _ride_stop(self, reading, now, air):
        """Sous l'eau, touches relâchées : aucune lecture douteuse n'est tolérée."""
        if not reading.usable:
            return "unreadable"
        air.step(reading.at, head_out(reading.position, self.level))
        seen = air.judge(reading.air, now)
        return self.safety.step(SwimReading(reading.at, reading.position, reading.yaw, reading.health, seen), now) or (
            "air_unknown" if seen is None else None)

    # -- DIF-03 : glace ------------------------------------------------------------------------------------------------

    def under(self, column, hint=None):
        """Passe sous la glace du trou où flotte le joueur au trou connu ``column``, ou sous une glace que la session
        permet de casser et dont la durée de cassage, connue, tient dans la plongée admise."""
        self._begin(hint)
        hole = column_of(self.last.position)
        cell = plan_under(self.terrain, self.fluids, self.last.position, column, self.level,
                          self.water.max_dive_seconds, self.ice_limits, may_break=self.may_break,
                          break_time=self.break_time)
        if cell is not None and self.pitch_gain is None:
            raise SwimRefused("unknown_mouse_settings", "tangage de la souris inconnu.")
        if not swimmable(self.terrain, self.fluids, hole, self.level):
            raise SwimRefused("not_in_hole", "le joueur ne flotte pas dans un trou vu.")
        x, z = center(column)
        if not self.zone_ok((x, self.level - 1.0, z)):
            raise SwimRefused("out_of_zone", "le trou de sortie sort de la zone autorisée.")
        self._sneak_ready()
        return self._guarded(lambda: self._under(column, hole, cell))

    def _under(self, column, hole, cell):
        """``cell`` : glace à casser à l'arrivée ; le trou de départ est alors la seule autre issue."""
        limits, end = self.ice_limits, center(column)
        holes = (hole, column) if cell is None else (hole,)
        reason = self._go(hole, set())
        if reason != ARRIVED:
            return self._done("stopped", reason)
        reason = self._start(lambda position, drift: heading(flat(position), end))
        if reason is None and self.drift is not None and math.hypot(*self.drift) > UNDER_DRIFT:
            reason = "drift"
        if reason is not None:
            return self._done("stopped", reason)
        self.watching = False  # sous la glace, un saut sans montée est normal
        start = self.final
        origin, began = flat(start.position), start.at
        deadline, air, safety = began + self.water.max_dive_seconds, AirWatch(start.at), self._under_watch(start)
        state = {"why": None}

        def check(reading, now):
            """Sous la glace, le trou le plus proche doit rester atteignable avant l'échéance."""
            if not reading.usable:
                return "unreadable"
            air.step(reading.at, head_out(reading.position, self.level))
            seen = air.judge(reading.air, now)
            why = safety.step(SwimReading(reading.at, reading.position, reading.yaw, reading.health, seen), now)
            if why is None and seen is None:
                why = "air_unknown"
            back = math.dist(flat(reading.position), origin)
            if cell is None:
                back = min(back, math.dist(flat(reading.position), end))
            if why is None and now + under_time(back / 2, limits) > deadline:
                why = "dive_timeout"
            return why

        def phase(key, done):
            """Un temps du passage sous le bord : ``key`` tenue jusqu'à ``done(position)``."""
            since = self.clock()

            def step(reading, now):
                state["why"] = check(reading, now)
                if state["why"] is None and now - since > self.rapids_limits.enter_seconds:
                    state["why"] = "path_blocked"
                return None if state["why"] is not None or done(reading.position) else {key}
            self._hold((key,), step, self.rapids_limits.enter_seconds + 1.0, "swim_under_ice")

        def deep(position):
            return position[1] + PLAYER_HEIGHT < self.level - limits.clearance

        def cross():
            phase("sneak", deep)  # sans avancer : contre le bord, le jeu hisserait le joueur sur la glace
            if state["why"] is None:
                self._released(lambda: phase("forward", lambda position: deep(position) and math.dist(
                    flat(position), origin) >= limits.entry))
            if state["why"] is None:
                state["why"] = self._released(lambda: self._slide(column, check, stop=cell is not None))
            if state["why"] == BELOW:
                state["why"] = self._break_ice(cell, check)

        def rescue():
            """Vers le trou connu le plus proche."""
            here = flat(self.last.position)
            return self._released(lambda: self._to_hole(min(holes, key=lambda to: math.dist(here, center(to)))))

        self._submerged(cross, rescue)
        why = state["why"]
        proven = why == HEAD_OUT and self.final is not None and column_of(self.final.position) == column
        if not proven:
            self._submerged(rescue, rescue)
        self.dive_seconds = (self.final.at if self.final is not None else self.clock()) - began
        self.overrun = self.dive_seconds > self.water.max_dive_seconds
        if proven and not self.overrun:
            self.arrival = column
            return self._done("emerged", "emerged")
        return self._done("stopped", "dive_overrun" if self.overrun else "end_missed" if why == HEAD_OUT else why)

    def leave_ice(self, hint=None):
        """Joueur sous la glace : trou connu le plus proche, sinon glace cassée au-dessus de lui si la session le
        permet. Aucune autre issue n'existe : ni l'air bas ni un dégât n'interrompent la sortie."""
        reading = self._read()
        position = reading.position if reading.usable else hint
        if position is None:
            raise SwimRefused("unreadable", "position illisible.")
        self.last = reading if reading.usable else SwimReading(self.clock(), tuple(position))
        self.level = ceiling(self.terrain, self.fluids, position)
        if self.level is None:
            raise SwimRefused("not_under_ice", "le joueur n'est pas dans une eau vue sous une glace connue.")
        self.in_water, self.safety, self.watching = True, self._watch(), False
        kind, to = ice_exit(self.terrain, self.fluids, position, self.level, self.may_break, self.ice_limits)
        x, z = center(to if kind == "hole" else (to[0], to[2]))
        if not self.zone_ok((x, position[1], z)):
            raise SwimRefused("out_of_zone", "la sortie de la glace est hors de la zone autorisée.")
        if kind == "break" and self.pitch_gain is None:
            raise SwimRefused("unknown_mouse_settings", "tangage de la souris inconnu.")
        # Secours après une erreur imprévue : le trou, sinon une remontée seule (jamais un second appui sur la glace).
        if kind == "hole":
            why = self._submerged(lambda: self._to_hole(to), lambda: self._to_hole(to))
            if why == "path_blocked" and column_of(self.last.position) == to:
                why = self._refrozen((*column_of(position), to), why)
        else:
            why = self._submerged(lambda: self._break_ice(to), lambda: self.float_up())
        if why == HEAD_OUT:
            self.arrival = column_of(self.final.position)
            return self._done("emerged", "emerged")
        return self._done("stopped", why)

    def _refrozen(self, columns, why):
        """Trou connu refermé (il a regelé, ou un joueur l'a bouché) : retour sous la glace connue d'où la sortie est
        partie, puis cassage si la session le permet. Sinon le motif ``why`` reste."""
        x, z, hole = columns
        cell = (x, self.level, z)
        known = self.terrain.get(cell)
        self.fluids.cells.pop((hole[0], self.level, hole[1]), None)  # ce n'est plus un trou connu
        if (known is None or self.pitch_gain is None or self.may_break(cell, known.block) is not None
                or self._submerged(lambda: self._slide((x, z), stop=True), lambda: None) != BELOW):
            return why
        return self._submerged(lambda: self._break_ice(cell), lambda: self.float_up())

    def _to_hole(self, column):
        """Au plus deux poussées vers ``column`` sous la glace, sans autre garde que les lectures et la durée."""
        why = None
        for _ in range(2):
            why = self._slide(column)
            if why == HEAD_OUT or why == "path_blocked" and column_of(self.last.position) == column:
                break  # arrivé dessous sans pouvoir sortir : une seconde poussée n'y changerait rien
        return why

    def _slide(self, column, check=None, *, stop=False):
        """Glisse sous la glace vers ``column``, saut tenu ; l'avance cesse avant le centre du trou, où le saut fait
        ressortir. ``check(lecture, heure)`` : gardes de la traversée. ``stop`` : s'arrêter sous la glace de ``column``
        (``below``). ``head_out`` ou le motif de la fin."""
        if not self._turn(column):
            return "look_unaligned"
        limits, end, origin = self.limits, center(column), flat(self.last.position)
        length, began = math.dist(origin, end), self.clock()
        travel = length / self.ice_limits.speed + 1.0
        glide = limits.glide_seconds * limits.speed
        state = {"why": None, "forward": True, "rise": None, "history": [], "dropped": math.inf}

        def step(reading, now):
            if state["rise"] is None:
                state["rise"] = RiseMonitor(began, self.level, limits, limits.settle)
            position = reading.position if reading.usable else self.last.position
            if reading.usable and head_out(position, self.level, limits.head_margin):
                state["forward"] = False  # dans le trou : ne plus avancer, prouver la tête sortie
            elif check is not None:
                state["why"] = check(reading, now)
                if state["why"] is not None:
                    return None
            if state["rise"].step(reading, now) == HEAD_OUT:
                state["why"] = HEAD_OUT
                return None
            if now - began > travel + limits.rise_seconds / 2:
                state["why"] = "path_blocked"
                return None
            gone = math.dist(flat(position), origin)
            if state["forward"]:
                state["history"].append((now, gone))
                first = next(entry for entry in state["history"] if entry[0] >= now - limits.block_window)
                if (now - began > limits.start_delay + limits.block_window
                        and gone - first[1] < limits.block_ratio * self.ice_limits.speed * limits.block_window):
                    state["why"] = "path_blocked"
                    return None
                if gone >= length - glide or now - began > travel:
                    state["forward"], state["dropped"] = False, now
            elif stop and now - state["dropped"] >= limits.settle:
                state["why"] = BELOW if column_of(position) == column else "end_missed"
                return None
            return SWIM if state["forward"] else JUMP

        self._hold(("jump", "forward"), step, travel + limits.rise_seconds + 1.0, "swim_under_ice")
        self._rested(state["why"], state["rise"])
        return state["why"]

    def _break_ice(self, cell, check=None):
        """Regard à la verticale, bloc visé relu égal à la glace attendue, puis **un** appui surveillé de « Attaquer »,
        saut tenu. La glace n'est dite cassée que si la tête passe dans sa case. ``check(lecture, heure)`` : gardes
        d'une traversée, qui rendent la main à temps pour revenir au trou de départ."""
        limits, block = self.ice_limits, self.terrain.get(cell).block
        moves, state = list(LOOK_UP), {"rise": None, "done": None, "turned": 0.0}

        def look(reading, now):
            state["done"] = None if check is None else check(reading, now)
            if state["done"] is not None:
                return None
            if not moves:
                return None if now - state["turned"] >= self.limits.look_settle else JUMP
            counts = round(-moves.pop() / self.pitch_gain())
            move = plan_smooth_look(0, counts, profile=self.profile, limits=self.look_limits)
            self.inputs.move_held(move, until=now + 1.0)
            state["turned"] = self.clock()
            return JUMP

        self._hold(("jump",), look, TURN_SECONDS + 3.0, "ice_aim")
        if state["done"] is not None:
            return state["done"]
        if self.identify() != (cell, block):
            return "ice_not_targeted"
        began, self.breaking = self.clock(), cell  # dès l'appui, seule une lecture dira si la glace a cédé

        def step(reading, now):
            if state["rise"] is not None:
                state["done"] = state["rise"].step(reading, now)
                return JUMP if state["done"] is None else None
            passed = reading.usable and reading.position[1] + PLAYER_HEIGHT > cell[1] + 0.05
            if not passed:
                state["done"] = None if check is None else check(reading, now)
                if state["done"] is not None:
                    return None
                if now - began > limits.break_seconds:
                    state["done"] = "no_progress"
                elif now - self.last.at > self.limits.blind_max:
                    state["done"] = "unreadable"
                elif reading.usable and column_of(reading.position) != (cell[0], cell[2]):
                    state["done"] = "left_column"
                else:
                    seen = self.identify()
                    if seen is None or seen == (cell, block):
                        return {"jump", "attack"}
                    state["rise"] = RiseMonitor(now, self.level, self.limits)  # autre bloc visé : jamais un second
                    return JUMP
                return None
            state["rise"] = RiseMonitor(now, self.level, self.limits)
            return JUMP

        self._hold(("jump", "attack"), step, limits.break_seconds + self.limits.rise_seconds + 1.0, "leave_ice")
        if state["rise"] is None:
            return state["done"]
        self._rested(state["done"], state["rise"])
        if state["done"] == HEAD_OUT:
            self.broken = cell
            open_cell(self.terrain, self.fluids, cell)
        return state["done"]

    # -- étapes communes -----------------------------------------------------------------------------------------------

    def _sneak_ready(self):
        """Refus d'A3 sur la touche de descente : bascule, réglage non lu, même touche que le saut."""
        x, _, z = self.last.position
        self._check_before((math.floor(x), self.level, math.floor(z)), column_of(self.last.position))

    def _under_watch(self, start):
        """Surveillance d'un passage sous l'eau : la tête doit y passer, la santé de départ fait référence."""
        safety = self._watch()
        safety.health = start.health
        return safety

    def _start(self, aim):
        """Tête prouvée sortie, cap prouvé, santé et air lus : ``None``, ou le motif qui interdit de s'engager."""
        reason = self._prepare(aim, measure=self.drift is None)
        if reason is not None:
            self.float_up()
            return reason
        surfaced = self.float_up()
        if surfaced != HEAD_OUT:
            return surfaced
        start = self.final
        if start.health is None:
            return "health_unknown"
        if start.air is None:
            return "air_unknown"
        return "low_air" if start.air <= self.limits.low_air else None

    def _submerged(self, request, rescue):
        """``request`` : maintiens sous l'eau. Erreur imprévue : tout est relâché, ``rescue`` ramène la tête à l'air,
        l'issue reste incertaine. Arrêt d'urgence, focus perdu, envoi en échec : rien ne suit."""
        self.head_out = self.final = None
        self.own_rescue = True
        try:
            return request()
        except InputRefused:
            cause = self.reason
            if cause in RISE_AFTER:
                self.watching = False
                rescue()
                self.status, self.reason = "interrupted", cause
            raise
        finally:
            self.own_rescue = False

    def _released(self, request):
        """``request`` après une descente : ``key.sneak`` juste relâchée peut se lire encore tenue. Mêmes essais gardés
        et bornés que ``ScreenDiver._surface``."""
        until = None
        while True:
            try:
                return request()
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

    def _turn(self, column):
        """Tourne vers ``column``, saut tenu, sans exiger la tête sortie. Vrai si une lecture prouve le cap."""
        began, state = self.clock(), {"ok": False, "turned": -math.inf}

        def step(reading, now):
            if now - began > TURN_SECONDS:
                return None
            if not reading.usable or reading.at < state["turned"] + self.limits.look_settle:
                return JUMP
            wanted = heading(flat(reading.position), center(column))
            if angle_gap(wanted, reading.yaw) <= TURN_TOLERANCE:
                state["ok"] = True
                return None
            gap = (wanted - reading.yaw + 180.0) % 360.0 - 180.0
            limit = self.limits.max_turn
            counts = round(max(-limit, min(limit, gap)) / self.gain())
            if counts:
                move = plan_smooth_look(counts, 0, profile=self.profile, limits=self.look_limits)
                self.inputs.move_held(move, until=now + 1.0)
            state["turned"] = self.clock()
            return JUMP

        self._hold(("jump",), step, TURN_SECONDS + 1.0, "swim_aim")
        return state["ok"]


# -- raccordement à ``ScreenControl`` ---------------------------------------------------------------------------------

def break_refusal(control, cell, block):
    """Permission de cassage **existante** de la session pour ``cell`` : ``None`` ou le motif du refus. La glace ne
    donne rien sans outil enchanté : ``require_drop`` l'interdit donc."""
    permission = control.breaking
    allowed, code = permits(permission, cell, block, control.block_tags)
    if not allowed:
        return code
    if tuple(cell) in control.reverted_blocks:
        return "reverted_known"
    return "no_drop" if permission.require_drop else None


def ice_break_time(control, before, block):
    """Durée estimée (s) pour casser ``block`` sous l'eau avec l'objet réellement tenu, d'après les temps appris ;
    ``None`` si l'objet n'est pas lu ou si rien n'est appris pour lui."""
    held = control.held_item(before)
    if held is None:
        return None
    version = control._client_version() or "unknown"
    return underwater_break_time(control.break_times.learned((version, block, held.item)))


def open_cell(terrain, fluids, cell):
    """Glace prouvée cassée : la tête du joueur est passée dans sa case, où il flotte. C'est donc de l'eau."""
    now = time.time()
    terrain.cleared(cell, now)
    fluids.observe(cell, "minecraft:water", now)


def rapids_proven(control, action, after):
    """Preuve sur la lecture distincte du moteur : celle de la nage et, si de la glace a été attaquée, une preuve propre
    au bloc. Il n'est cassé que si le corps du joueur occupe sa case. Une demande interrompue pendant l'appui se
    réconcilie de même : ``broken`` reste ``None`` tant que cette lecture ne le montre pas."""
    swim_proven(control, action, after)
    report = control.last_swim
    if report.get("breaking") is None:
        return
    cell, position = tuple(report["breaking"]), after.reading.position
    inside = (column_of(position) == (cell[0], cell[2])
              and cell[1] + 0.05 - PLAYER_HEIGHT < position[1] < cell[1] + 1.5)  # un nageur sautille à la surface
    if report["broken"] is not None and not inside:
        raise Uncertain("La glace n'est pas relue cassée : le joueur n'est pas dans sa case ; relire, aucun renvoi.")
    if inside and report["broken"] is None:
        open_cell(control.terrain, control.fluids, cell)
        control.last_swim = {**report, "broken": list(cell)}


def run_rapids(control, action, before):
    """Exécute une capacité de ``RAPIDS_CAPABILITIES`` par le circuit de la nage : refus, compte rendu et preuve
    communs."""
    hint, target = before.reading.position, action.target
    cell = None if target is None else tuple(math.floor(value) for value in target)
    requests = {
        "cross_current": lambda swimmer: swimmer.cross((cell[0], cell[2]), hint),
        "follow_fall": lambda swimmer: swimmer.fall(cell, hint),
        "leave_pull": lambda swimmer: swimmer.leave_pull(hint),
        "ride_bubbles": lambda swimmer: swimmer.ride(hint),
        "swim_under_ice": lambda swimmer: swimmer.under((cell[0], cell[2]), hint),
        "leave_ice": lambda swimmer: swimmer.leave_ice(hint)}
    make = partial(ScreenRapids, water=control.water_settings, identify=control.target_identity,
                   may_break=partial(break_refusal, control), break_time=partial(ice_break_time, control, before),
                   pitch_gain=lambda: control.calibration().pitch.degrees_per_count)
    run_swim(control, action, before, make=make, request=requests[action.label])


__all__ = ["RAPIDS_CAPABILITIES", "ScreenRapids", "break_refusal", "run_rapids"]
