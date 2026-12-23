"""Marche continue surveillée au backend écran (lot N2 du déplacement, docs/deplacement.md DP4 à DP6).

``ScreenWalker.walk`` parcourt **un** tronçon : lecture réduite de départ (regard déjà aligné), maintien de la touche
d'avance (et d'accroupissement, pressée d'abord) par ``ScreenInputs.hold_during``, une lecture réduite par tour de
boucle jugée par ``WalkMonitor``, relâchement de l'avance au motif rendu, puis attente de l'arrêt constaté
(``StopWatch``) **avant** de relâcher l'accroupissement (un relâchement avec de l'élan fait tomber d'un bord, N0).
La preuve finale vient d'une lecture complète distincte (``prove_segment``). Chaque lecture enrichit la carte du
terrain si elle est fournie.

Les touches viennent d'``options.txt`` (``key.forward``, ``key.sneak``) ; rien n'est codé en dur.
"""

import math
import time
from functools import partial

from minecraftia.footing import IceMonitor, ice_limits
from minecraftia.screen_input import resolve_binding
from minecraftia.screen_walk import (
    DEFAULT_CALIBRATION,
    DEFAULT_STEP_LIMITS,
    DEFAULT_WALK_LIMITS,
    SNEAK_EYE,
    SNEAKING,
    STANDING,
    UP,
    Segment,
    StepMonitor,
    StopWatch,
    WalkMonitor,
    angle_gap,
    make_segment,
    max_seconds,
    prove_segment,
    prove_step,
)
from minecraftia.state import Uncertain
from minecraftia.terrain import PLAYER_HALF_WIDTH, SOLID, STANDING_EYE

SOLID_MARGIN = 0.1  # blocs autour du corps : au-delà de la glissade accroupie (0,08, mesurée)


class ScreenWalker:
    def __init__(self, inputs, tracker, *, calibration=DEFAULT_CALIBRATION, limits=DEFAULT_WALK_LIMITS,
                 terrain=None, zone_ok=None, clock=time.monotonic, wall=time.time, final=None, pace=0.0):
        self.inputs, self.tracker = inputs, tracker
        self.calibration, self.limits = calibration, limits
        self.terrain, self.zone_ok = terrain, zone_ok
        self.clock, self.wall = clock, wall
        self.final = final or self._final_position
        self.pace = pace  # s minimal entre deux lectures (plafond de cadence) ; 0 : aussi vite que possible

    def _final_position(self):
        # trame prise après le relâchement : la même lecture confirme ensuite le pas au moteur (``proof_after``)
        read = self.tracker.observer.observe_report(not_before=getattr(self.inputs, "last_input_end", None) or 0.0)
        position = read.f3.position
        return tuple(position.value) if position.ok else None

    def _on_solid(self, reading):
        """Vrai si le corps, élargi de ``SOLID_MARGIN``, tient sur une seule colonne dont le sol est **prouvé plein** :
        aucun bord à portée de la glissade, Maj n'a pas à rester tenu ``sneak_settle`` (l'immobilité reste lue)."""
        if self.terrain is None or not reading.usable:
            return False
        x, y, z = reading.position.value
        half = PLAYER_HALF_WIDTH + SOLID_MARGIN
        if abs(y - round(y)) > 1e-3 or math.floor(x - half) != math.floor(x + half) \
                or math.floor(z - half) != math.floor(z + half):
            return False
        floor = self.terrain.get((math.floor(x), round(y) - 1, math.floor(z)))
        return floor is not None and floor.state == SOLID and floor.contradictions == 0

    def _record(self, reading, mode):
        if self.terrain is not None and reading.usable:
            eye = SNEAK_EYE if mode == SNEAKING else STANDING_EYE
            try:
                self.terrain.record(reading, self.wall(), eye_height=eye)
            except Uncertain:
                pass  # une sonde incohérente n'apprend rien ; la marche reste jugée sur la position

    def walk(self, end, mode, ice=None):
        """Parcourt le tronçon vers ``end`` (``(x, z)``) en mode ``standing`` ou ``sneaking`` ; rend un
        ``SegmentResult``. ``Uncertain`` (avant toute entrée) si le départ ne permet pas la marche ;
        ``InputAborted`` si le maintien est interrompu (focus, arrêt d'urgence, lecture inutilisable à l'arrêt).
        ``ice`` : glace connue sous le tronçon ; l'avance est relâchée à la distance d'arrêt de la vitesse lue
        (``footing.IceMonitor``), Maj restant tenue jusqu'à l'arrêt constaté."""
        if mode not in (STANDING, SNEAKING):
            raise Uncertain("Mode de marche inconnu.")
        limits = self.limits if ice is None else ice_limits(self.limits, self.calibration)
        profile = self.tracker.observer.profile
        forward = resolve_binding(profile, "key.forward")
        codes = (forward,)
        if mode == SNEAKING:
            sneak = resolve_binding(profile, "key.sneak")
            codes = (sneak, forward)
        start = self.tracker.read()
        segment = make_segment(start, end, mode, self.calibration, limits)
        budget = max_seconds(segment, self.calibration, limits)
        monitor = WalkMonitor if ice is None else partial(IceMonitor, block=ice)
        self._record(start, mode)
        kept = set(codes) - {forward}
        state = {"monitor": None, "watch": None, "released": "", "readings": 0, "last": 0.0, "release_progress": None}

        def step():
            wait = self.pace - (self.clock() - state["last"])
            if wait > 0:
                time.sleep(wait)
            state["last"] = self.clock()
            reading = self.tracker.read()
            now = self.clock()
            state["readings"] += 1
            self._record(reading, mode)
            if state["watch"] is None:
                if state["monitor"] is None:
                    state["monitor"] = monitor(segment, now, calibration=self.calibration, limits=limits,
                                               zone_ok=self.zone_ok)
                reason = state["monitor"].step(reading, now)
                if reason is None:
                    return set(codes)
                settle = limits.sneak_settle if mode == SNEAKING and not self._on_solid(reading) else 0.0
                state["released"], state["watch"] = reason, StopWatch(now, limits, settle)
                last = state["monitor"].last
                state["release_progress"] = None if last is None else segment.along(last.position.value)[0]
                return kept
            if state["watch"].step(reading, now):
                return None
            return kept

        started = self.clock()
        self.inputs.hold_during(codes, step, max_seconds=budget + limits.stop_timeout + 0.5, label=f"walk_{mode}")
        duration = self.clock() - started
        final = self.final()
        glide = None
        if final is not None and state["release_progress"] is not None:
            glide = segment.along(final)[0] - state["release_progress"]
        return prove_segment(segment, state["released"], final, limits=limits, zone_ok=self.zone_ok,
                             readings=state["readings"], duration=duration, glide=glide,
                             unusable=state["monitor"].unusable if state["monitor"] is not None else 0)

    def step(self, end, rise, *, limits=DEFAULT_STEP_LIMITS):
        """Marche d'un bloc vers ``end`` (``(x, z)``, colonne voisine de côté) : ``rise`` ``+1`` (avance et saut, le
        saut relâché dès la moitié du bloc) ou ``-1`` (avance seule, relâchée avant le point de chute). Debout. Rend un
        ``SegmentResult`` (``prove_step``) ; ``Uncertain`` avant toute entrée si le départ ne le permet pas."""
        profile = self.tracker.observer.profile
        forward = resolve_binding(profile, "key.forward")
        names = {"forward": forward}
        if rise == UP:
            names["jump"] = resolve_binding(profile, "key.jump")
        start = self.tracker.read()
        if not start.usable:
            raise Uncertain("unreadable: lecture de départ inutilisable.")
        segment = Segment(tuple(start.position.value), tuple(end), STANDING)
        if angle_gap(start.yaw.value, segment.yaw) > limits.heading_tolerance:
            raise Uncertain("heading_mismatch: regard non aligné sur la marche.")
        self._record(start, STANDING)
        codes = tuple(names.values())
        state = {"monitor": None, "watch": None, "readings": 0}

        def step():
            reading = self.tracker.read()
            now = self.clock()
            state["readings"] += 1
            self._record(reading, STANDING)
            if state["watch"] is None:
                if state["monitor"] is None:
                    state["monitor"] = StepMonitor(segment, rise, now, limits=limits, zone_ok=self.zone_ok)
                keep = state["monitor"].step(reading, now)
                if state["monitor"].reason is not None:
                    state["watch"] = StopWatch(now, self.limits)
                return {names[name] for name in keep}
            return None if state["watch"].step(reading, now) else set()

        started = self.clock()
        self.inputs.hold_during(codes, step, max_seconds=limits.max_seconds + self.limits.stop_timeout + 0.5,
                                label="step_up" if rise == UP else "step_down")
        monitor = state["monitor"]
        return prove_step(segment, rise, monitor.reason if monitor is not None else "", self.final(),
                          limits=self.limits, zone_ok=self.zone_ok, readings=state["readings"],
                          duration=self.clock() - started, unusable=monitor.unusable if monitor is not None else 0)
