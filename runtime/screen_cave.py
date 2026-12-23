"""Grottes noyées au backend écran : ``swim_to_pocket`` (SUB-04, docs/eau-et-bateaux.md, tâche D3). Les décisions sont
dans ``minecraftia.cave``.

``ScreenCaver`` va d'un air prouvé à une poche d'air visée, au besoin par des poches intermédiaires. Il reprend de la
nage, de la plongée et des eaux difficiles la mise à la surface, les refus et les maintiens surveillés.

- L'immersion se compte depuis la dernière preuve d'air. À **chaque** lecture, le temps du retour entier doit encore
  tenir avant l'échéance ; sinon, et pour tout motif d'arrêt, demi-tour immédiat vers cet air.
- Une poche ne devient le nouvel air de départ que prouvée sur place (``AirProof``), air relu plein.
- Le retour n'a d'autre garde que la fenêtre, l'arrêt d'urgence et ses propres bornes : aucune autre issue n'existe.
- Arrêt d'urgence, focus perdu, envoi en échec : tout est relâché, **aucune** entrée ne suit, ``in_water`` le signale.
"""

import math
from dataclasses import replace
from functools import partial

from runtime.screen_effects import breath_of
from runtime.screen_rapids import UNDER_DRIFT, ScreenRapids
from runtime.screen_swim import JUMP, learn_afloat, run_swim

from minecraftia.air_watch import FULL_AIR, AirWatch
from minecraftia.cave import (
    DEFAULT_CAVE_LIMITS,
    FALSE_POCKET,
    PROVEN,
    AirProof,
    Guide,
    admitted,
    body_refusal,
    plan_cave,
    way_back,
    way_refusal,
)
from minecraftia.screen_input import plan_smooth_look
from minecraftia.screen_target import aim_angles
from minecraftia.screen_walk import heading
from minecraftia.swim import HEAD_OUT, center, column_of, flat, head_out
from minecraftia.water_map import DRY, WATER

CAVE_CAPABILITIES = ("swim_to_pocket",)
LABEL = "swim_to_pocket"
HOLD_SECONDS = 55.0  # s : borne d'un maintien ; ``Guide.deadline`` finit bien avant
SIGHT_TOLERANCE, SIGHT_TURNS = 6.0, 6  # degrés et mouvements du regard vers l'eau de la poche (à qualifier)
SIGHT_OVERRUN = "sight_overrun"  # lecture complète plus longue que ``CaveLimits.sight_seconds``


class ScreenCaver(ScreenRapids):
    """Une demande de passage. ``learn()`` : lecture complète du regard courant, qui alimente la carte des fluides ;
    elle ne sert que sous respiration aquatique, quand l'air lu ne prouve rien."""

    def __init__(self, *args, cave_limits=DEFAULT_CAVE_LIMITS, learn=None, **options):
        super().__init__(*args, **options)
        self.cave_limits, self.learn = cave_limits, learn
        self.home = self.leg = self.turned_back = self.air = self.exit = None
        self.passed, self.barred, self.breathed = [], set(), False
        self.proof = self.below = self.found = None  # poche visée : examen, dernier air lu avant, verdict
        self.sight_seconds = None  # durée réelle de la plus longue lecture complète

    def report(self):
        """Compte rendu de la nage, plus : poches prouvées, dernier air prouvé (``None`` si le retour a dû finir à une
        autre surface, ``exit``), motif du demi-tour."""
        return {**super().report(), "pockets": [list(water) for water in self.passed],
                "air": None if self.home is None else list(self.home), "turned_back": self.turned_back,
                "exit": None if self.exit is None else list(self.exit),
                "sight_seconds": None if self.sight_seconds is None else round(self.sight_seconds, 2)}

    def _rise_after(self, cause):
        """Pendant un passage, la sortie de secours est le chemin de retour, jamais un saut sous le plafond."""
        if not self.own_rescue:
            super()._rise_after(cause)

    # -- demande -------------------------------------------------------------------------------------------------------

    def explore(self, to, hint=None):
        """Nage jusqu'à la poche ``to`` (case d'eau de surface). ``pocket`` seulement si son air est prouvé et relu
        plein ; sinon retour au dernier air prouvé, motif rendu."""
        self._begin(hint)
        x, z = column_of(self.last.position)
        self.home = x, self.level, z
        most = self.water.max_dive_seconds
        route = plan_cave(self.terrain, self.fluids, self.home, to, most, self.cave_limits, self.limits,
                          breath_left=self._breath_left(), allowed=self._allowed)
        self._sneak_ready()
        self.watching = False  # sous un plafond, un saut sans montée est normal : ``Guide`` juge l'avance
        for leg in route:
            why = self._passage(leg)
            if why != PROVEN:
                return self._done("stopped", why)
            self.passed.append(leg.goal)
        return self._done("pocket", PROVEN)

    def _allowed(self, cell):
        x, z = center((cell[0], cell[2]))
        return self.zone_ok((x, cell[1] + 0.1, z))

    def _breathing(self):
        """Heure jusqu'à laquelle la respiration aquatique est prouvée, ou ``None``."""
        return None if self.breath is None else self.breath.deadline(self.clock())

    def _breath_left(self):
        end = self._breathing()
        return 0.0 if end is None else end - self.clock()

    # -- un passage ----------------------------------------------------------------------------------------------------

    def _passage(self, leg):
        """D'un air prouvé à la poche suivante. ``proven``, ou le motif : le joueur est alors revenu, ou n'est pas
        parti."""
        self.leg, self.drift, self.safety = leg, None, self._watch()
        ahead = next((cell for cell in leg.cells if column_of(cell) != column_of(leg.home)), None)
        why = self._start(lambda position, drift: self.last.yaw if ahead is None
                          else heading(flat(position), center(column_of(ahead))))
        if why is None and math.hypot(*self.drift) > UNDER_DRIFT:
            why = "drift"
        if why is None:
            why = self._prove_air(leg.home)
            why = None if why == PROVEN else why
        if why is None and not admitted(leg, self.water.max_dive_seconds, self._breath_left()):
            why = "dive_too_long"  # effet perdu ou trop entamé depuis le plan
        if why is not None:
            return why
        began = self.last.at
        self.air, self.barred = AirWatch(began), set()
        self.proof = self.below = self.found = None
        try:
            why = self._submerged(partial(self._cross, leg), self._return)
            if why != PROVEN and self.breathed:
                self.home = leg.goal  # le joueur y respire : repartir l'air entamé serait pire que d'y rester
            elif why != PROVEN:
                self.turned_back = why
                self._submerged(self._return, self._return)
        finally:
            seconds = self.clock() - began
            self.dive_seconds = seconds if self.dive_seconds is None else max(self.dive_seconds, seconds)
        if why == PROVEN:
            self.home, self.level = leg.goal, leg.goal[1]
        return why

    def _cross(self, leg):
        """Aller surveillé, puis preuve de la poche."""
        safety = self._under_watch(self.last)
        guide = Guide(leg.cells, leg.goal, self.terrain, self.clock(), self.cave_limits, self.limits, afloat=True)
        why = self._drive(guide, partial(self._check, guide, safety))
        if why != HEAD_OUT:
            return why
        self.level = leg.goal[1]
        return self._prove_air(leg.goal, guide)

    def _immersion(self, reading, now):
        """Met à jour le compte de l'immersion ; rend la lecture, air douteux retiré. Seuls comptent la surface de l'air
        de départ, un air lu plein sous respiration aquatique prouvée (l'air du joueur est alors entier), et la poche
        visée, tête sortie, **après** une hausse de l'air lu : jamais la seule position dans une poche non prouvée."""
        breathing = self._breathing() is not None
        self.found = None
        if not breathing:
            goal = self.leg.goal
            if column_of(reading.position) == goal[::2] and head_out(reading.position, goal[1]):
                if self.proof is None:
                    self.proof = AirProof(reading.at, self.below)
                self.found = self.proof.step(reading)
                if self.proof.breathed:
                    self.air.step(reading.at, True)
            elif self.proof is None:
                self.below = reading.air
        if self.leg.home[::2] == column_of(reading.position):
            self.air.step(reading.at, head_out(reading.position, self.leg.home[1]))
        if breathing and reading.air is not None and reading.air >= FULL_AIR:
            self.air.step(reading.at, True)
        return replace(reading, air=self.air.judge(reading.air, now, breathing=breathing))

    def _late(self, guide, position, now, extra=0.0):
        """L'air restant ne couvre-t-il plus que le retour et sa marge ?"""
        return now + extra + guide.back(position) > self.air.out_at + self.water.max_dive_seconds

    def _check(self, guide, safety, reading, now):
        """Gardes de l'aller : ``None``, ou le motif du demi-tour. Sous un plafond, aucune lecture douteuse n'est
        tolérée."""
        if not reading.usable:
            return "unreadable"
        judged = self._immersion(reading, now)
        why = safety.step(judged, now)
        if why is None and judged.air is None:
            why = "air_unknown"
        if why is None and self.found == FALSE_POCKET:
            why = FALSE_POCKET
        if why is None and self._late(guide, reading.position, now):
            why = "dive_timeout"
        if why is None and way_refusal(self.terrain, self.fluids, guide.behind(reading.position)) is not None:
            why = "return_closed"
        if why is None:
            why = way_refusal(self.terrain, self.fluids, guide.cells)
        if why is None and not guide.centering:
            why = ("off_path" if guide.offset(reading.position) > self.cave_limits.corridor
                   else body_refusal(self.terrain, self.fluids, reading.position))
        return why

    # -- retour --------------------------------------------------------------------------------------------------------

    def _return(self):
        """Ramène au dernier air prouvé par le chemin de l'aller, sinon par un autre chemin connu. Une avance manquée
        écarte la case en cause. Essais bornés ; ``head_out`` ou le motif du dernier."""
        why = "no_way_back"
        for _ in range(self.cave_limits.return_tries):
            way = way_back(self.terrain, self.fluids, self.leg, self.last.position, self.cave_limits,
                           barred=self.barred)
            if way is None:
                break
            cells, air = way
            guide = Guide(cells, air, self.terrain, self.clock(), self.cave_limits, self.limits)
            why = self._drive(guide, lambda reading, now: None)
            if why == HEAD_OUT:
                self.level, self.final, self.head_out = air[1], guide.monitor.final, True
                if air != self.leg.home:  # autre issue : sa surface est atteinte, son air n'est pas prouvé
                    self.home, self.exit = None, air
                return why
            self.barred.add(guide.ahead(self.last.position))
        return why

    # -- maintiens -----------------------------------------------------------------------------------------------------

    def _drive(self, guide, guard):
        """Suit ``guide`` ; ``guard(lecture, heure)`` rend ``None`` ou le motif de l'arrêt. Un maintien ne peut pas
        presser de nouvelle touche : dès qu'il en faut une, il finit et le suivant la prend."""
        state = {"why": None, "held": JUMP, "next": JUMP}

        def step(reading, now):
            state["why"] = guard(reading, now)
            if state["why"] is not None:
                return None
            keys = guide.step(reading, now)
            if keys is None:
                state["why"] = guide.done
                return None
            if guide.turn is not None:
                self._turn_by(guide.turn, 0.0)
                guide.turned = self.clock()
            state["next"] = keys
            if keys <= state["held"]:
                state["held"] = keys
                return keys
            return None

        while state["why"] is None:
            state["held"] = state["next"]
            names = tuple(sorted(state["held"]))
            self._released(partial(self._hold, names, step, HOLD_SECONDS, LABEL))
        return state["why"]

    def _turn_by(self, yaw, pitch):
        """Un mouvement du regard, pendant un maintien."""
        counts = round(yaw / self.gain()), round(pitch / (self.pitch_gain or self.gain)())
        if any(counts):
            move = plan_smooth_look(*counts, profile=self.profile, limits=self.look_limits)
            self.inputs.move_held(move, until=self.clock() + 1.0)

    def _prove_air(self, water, guide=None):
        """Saut tenu à la surface de ``water`` : ``proven`` une fois l'air prouvé et relu plein, sinon le motif.
        ``guide`` : trajet de l'aller, dont le retour reste gardé tant que le joueur n'est pas prouvé respirer."""
        limits, began = self.cave_limits, self.clock()
        safety, own = self._under_watch(self.last), AirProof(began) if guide is None else None
        state = {"why": None, "turns": 0, "turned": -math.inf, "under": None, "verdict": None,
                 "sight": self._breathing() is not None}
        self.breathed = False

        def judge(reading, now):
            if not reading.usable:
                return "unreadable"
            seen = reading if guide is None else self._immersion(reading, now)
            breathes = guide is not None and self.proof is not None and self.proof.breathed
            why = safety.step(seen, now)
            if why is not None and not (why == "low_air" and breathes):
                return why
            if column_of(reading.position) != column_of(water) or not head_out(reading.position, water[1]):
                state["under"] = reading.at if state["under"] is None else state["under"]
                if reading.at - state["under"] > self.limits.head_under:
                    return "head_under"
            else:
                state["under"] = None
            sight = self._breathing() is not None
            if sight and not state["sight"]:
                return "pocket_unproven"
            if not sight:
                if state["sight"]:  # effet perdu pendant l'examen : l'air plein lu avant ne prouve rien
                    return "air_unknown"
                found = self.found if own is None else own.step(reading)
                if found is not None:
                    return found
            if state["verdict"] is not None:  # lecture complète finie : effet et air viennent d'être relus
                full = reading.air is not None and reading.air >= FULL_AIR
                return "pocket_unproven" if state["verdict"] == PROVEN and not full else state["verdict"]
            if guide is not None and not breathes and self._late(guide, reading.position, now):
                return "pocket_unproven"
            if now - began > limits.fill_seconds:
                return "air_not_full"
            return self._sight(water, reading, now, guide, state) if sight else None

        def step(reading, now):
            state["why"] = judge(reading, now)
            return JUMP if state["why"] is None else None

        self._released(partial(self._hold, ("jump",), step, limits.fill_seconds + 2.0, LABEL))
        self.breathed = guide is not None and self.proof is not None and self.proof.breathed
        if state["why"] == PROVEN:
            self.final, self.head_out = self.last, True
        return state["why"]

    def _sight(self, water, reading, now, guide, state):
        """Respiration aquatique : l'air lu ne prouve rien. Le regard est baissé vers l'eau de la poche, puis une
        lecture complète doit **de nouveau** montrer cette eau et, au-dessus d'elle, la case des yeux sans fluide."""
        if self.learn is None or reading.pitch is None:
            return "pocket_unproven"
        if reading.air is None or reading.air < FULL_AIR:
            return None  # l'air se relit plein d'abord
        if reading.at < state["turned"] + self.limits.look_settle:
            return None
        yaw, pitch = aim_angles(reading.position, water, reading.yaw)
        gaps = (yaw - reading.yaw + 180.0) % 360.0 - 180.0, pitch - reading.pitch
        if abs(gaps[1]) > SIGHT_TOLERANCE:  # presque à la verticale, le lacet ne compte plus
            if state["turns"] >= SIGHT_TURNS:
                return "pocket_unproven"
            state["turns"] += 1
            self._turn_by(*(max(-self.limits.max_turn, min(self.limits.max_turn, gap)) for gap in gaps))
            state["turned"] = self.clock()
            return None
        if self._sight_refused(guide, reading.position, now):
            return "pocket_unproven"
        above = water[0], water[1] + 1, water[2]
        before = self.fluids.get(above), self.fluids.get(water)
        began = self.clock()
        try:
            self._learn(self.learn)
        finally:
            spent = self.clock() - began
            self.sight_seconds = max(spent, self.sight_seconds or 0.0)
        after = self.fluids.get(above), self.fluids.get(water)
        fresh = after[0] is not before[0] and after[1] is not before[1]
        dry = self.fluids.state(above) == DRY and self.fluids.state(water) == WATER
        state["verdict"] = (SIGHT_OVERRUN if spent > self.cave_limits.sight_seconds else FALSE_POCKET if not dry
                            else PROVEN if fresh else "pocket_unproven")
        return None  # jugé par ``judge`` sur la lecture suivante : effet et air relus d'abord

    def _sight_refused(self, guide, position, now):
        """La lecture complète ne s'interrompt pas. Elle ne part que si l'effet prouvé (déjà réduit de sa marge) couvre
        la réserve de lecture **et** le retour, et si ce total tient aussi sans l'effet, perdu dès le départ."""
        end, reserve = self._breathing(), self.cave_limits.sight_seconds
        back = 0.0 if guide is None else guide.back(position)
        return (end is None or now + reserve + back > end
                or guide is not None and self._late(guide, position, now, reserve))


# -- raccordement à ``ScreenControl`` ---------------------------------------------------------------------------------

def run_cave(control, action, before):
    """Exécute ``swim_to_pocket`` par le circuit de la nage : refus, compte rendu et preuve communs."""
    to = tuple(math.floor(value) for value in action.target)

    def request(caver):
        caver.learn = partial(learn_afloat, control, getattr(caver.reader, "inner", caver.reader))
        caver.explore(to, before.reading.position)

    run_swim(control, action, before,
             make=partial(ScreenCaver, water=control.water_settings, breath=breath_of(control, before.session_id)),
             request=request)


__all__ = ["CAVE_CAPABILITIES", "ScreenCaver", "run_cave"]
