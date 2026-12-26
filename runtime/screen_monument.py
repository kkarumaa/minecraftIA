"""Monument sous-marin au backend écran : ``raid_monument`` (SUB-06, docs/eau-et-bateaux.md, tâche D5). Les décisions
sont dans ``minecraftia.monument``.

Un trajet de D7 (``run_breath_trip``) vers une place posée, dont les étapes réemploient D8 :

- **gardiens** : tour du regard, puis ``fight_entity`` immergé contre le premier gardien montré. Le repli est
  ``KnownReturn``, le retour connu de D7. Le combat se replie toujours : le trajet finit là (``retreated``), l'appelant
  en refait un autre s'il le veut ;
- **cassage** : regard, joueur immobile, puis ``break_block`` avec toutes ses gardes et une borne d'appui propre.

Chaque étape annonce sa durée maximale ; D7 relit ensuite l'effet, l'air et la santé, et ramène le joueur au premier
doute. Un appui sans preuve n'est jamais renvoyé. Arrêt d'urgence, focus perdu : tout est relâché, rien ne suit.
"""

import math
from functools import partial
from itertools import product

from runtime.screen_breath_trip import run_breath_trip
from runtime.screen_effects import breath_of, look_fatigue
from runtime.screen_immersed import BandPort, EntityReader, ImmersedFighter
from runtime.screen_water_combat import run_water_fight

from minecraftia.breath_trip import strayed
from minecraftia.cave import cell_refusal, way_refusal
from minecraftia.engine import WATER_FIGHT, Stopped
from minecraftia.immersed_combat import ImmersedOffer, caller_way
from minecraftia.monument import (
    AIM_SECONDS,
    FIGHT_HITS,
    FIGHT_SECONDS,
    GATHER_SECONDS,
    GUARD_UNKNOWN,
    GUARDIANS,
    MESSAGES,
    PRESS_SECONDS,
    PUSH_REACH,
    RETREATED,
    SWEEP_SECONDS,
    UNPROVEN,
    break_stay,
    floor_refusal,
    guard_stay,
    ordered,
    sweep,
)
from minecraftia.navigation import Action, angle_difference
from minecraftia.screen_input import InputRefused, plan_smooth_look
from minecraftia.screen_target import reachable_angles
from minecraftia.screen_walk import heading
from minecraftia.slow_break import TIRED
from minecraftia.state import FocusLost, Uncertain
from minecraftia.survival import HURT_HEALTH
from minecraftia.swim import flat, rests

MONUMENT_CAPABILITIES = ("raid_monument",)
PUSHED_SECONDS = 1.0  # par case, pour revenir à la place après un recul, élan contraire compris
# Retour après un recul : écart au centre de la place à corriger, écart admis à l'arrivée, avec l'élan, et de côté
# (blocs), durée au plus (s).
PUSHED, REGAINED, OFF_LINE, REGAIN_SECONDS = 0.6, 0.35, 0.1, 2.5
PAUSE = 0.01  # s entre deux lectures, sans touche tenue
MAX_TURNS = 6  # mouvements du regard par direction
LEAN, LEAN_SECONDS = 0.14, 0.8  # blocs du centre de la place vers le bloc à casser (contact à 0,2) ; s d'appui au plus
UNALIGNED = "look_unaligned"
# Refus d'un combat sans entrée parce que le gardien n'est plus sous le regard : le tour continue.
MOVED = frozenset({"entity_not_targeted", "entity_mismatch"})


class KnownReturn:
    """Retraite donnée au combat immergé (D8) : le retour connu du trajet (D7)."""

    def __init__(self, trip):
        self.trip = trip

    def seconds(self, position, now):
        """Durée au pire : celle que le plan de D7 garde pour revenir de la place (``far_back``, jamais plus courte que
        celle de sa surveillance), plus sa marge. ``None`` dès que le joueur est à plus de ``PUSH_REACH`` cases de sa
        place ou qu'une case du retour n'est plus connue et libre. Joueur à sa place : tout le chemin de l'aller est
        parcouru, cases déduites (D10) comprises. Poussé dans une eau connue (épines d'un gardien, vu en jeu au premier
        coup), il y revient d'abord : ce temps s'ajoute."""
        trip, extra = self.trip, 0.0
        if strayed(trip.plan.to, position, trip.trip_limits):
            here = tuple(math.floor(value) for value in (position[0], position[1] + 0.1, position[2]))
            steps = [abs(a - b) for a, b in zip(here, trip.plan.to, strict=True)]
            between = product(*(range(min(pair), max(pair) + 1) for pair in zip(here, trip.plan.to, strict=True)))
            if max(steps) > PUSH_REACH or any(
                    cell_refusal(trip.terrain, trip.fluids, cell, deduced=True) is not None for cell in between):
                return None
            extra = PUSHED_SECONDS * sum(steps)
        if way_refusal(trip.terrain, trip.fluids, trip.plan.cells, deduced=True) is not None:
            return None
        return trip.plan.back + trip.trip_limits.margin_seconds + extra

    def run(self, fighter):
        """Mène le retour de D7 depuis la dernière place lue par le combattant."""
        if fighter.last is not None and fighter.last.usable:
            self.trip.last = fighter.last
        return self.trip._return()


class ReturnFighter(ImmersedFighter):
    """Combat immergé dont le seul repli **garanti** est la retraite du trajet : une remontée droite au-dessus du
    monument laisserait le joueur loin de son départ. Elle reste essayée si cette retraite échoue."""

    hurt_ok = True  # un autre gardien peut tirer pendant la recherche de la cible

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self.min_health = max(self.min_health, HURT_HEALTH)

    def _way(self, position, drift, now):
        return caller_way(self.offer.retreat, position, now, swim=self.limits)

    def _regain(self):
        """Repoussé par les épines, le joueur est hors de portée de la cible (vu en jeu : 2 blocs) : il revient vers sa
        place, sans tourner le regard. L'écart de côté se corrige en même temps, sinon il bute sur le coin du bloc à
        casser (vu en jeu). Chaque lecture est jugée ; l'eau entre les deux est connue, sans quoi la retraite ne serait
        plus chiffrée et le combat finirait."""
        home, began = self.offer.retreat.trip.plan.to, self.clock()
        home = home[0] + 0.5, home[2] + 0.5

        def gaps(reading):
            """Chemin restant ``(devant, à droite)`` par rapport au regard, en blocs."""
            here = flat(reading.position)
            turn = math.radians(angle_difference(heading(here, home), reading.yaw))
            return math.dist(here, home) * math.cos(turn), math.dist(here, home) * math.sin(turn)

        if self.last is None or not self.last.usable or math.dist(flat(self.last.position), home) <= PUSHED:
            return
        held = {}
        for left, (ahead, behind) in zip(gaps(self.last), (("forward", "back"), ("right", "left")), strict=True):
            if abs(left) > OFF_LINE:
                held[ahead if left > 0 else behind] = REGAINED if abs(left) > PUSHED else OFF_LINE

        def step(reading, now):
            self._judge(reading, now)
            if self.machine.status is not None or not reading.usable or now - began >= REGAIN_SECONDS:
                return None
            ahead, right = gaps(reading)
            left = {"forward": ahead, "back": -ahead, "right": right, "left": -right}
            for name in [name for name, admitted in held.items() if left[name] <= admitted]:
                del held[name]
            return set(held) or None

        self._hold(tuple(held), step, REGAIN_SECONDS + 0.5, "regain")
        self.floor = self.clock()


class Raid:
    """Étapes d'un trajet et leur compte rendu (champ ``work`` de ``swim``)."""

    def __init__(self, control, before, blocks, guarded):
        self.control, self.before = control, before
        self.targets, self.guarded = ordered(blocks), guarded
        self.report = {"sweep": None, "fights": [], "blocks": []}

    def steps(self):
        found = [(guard_stay(), self.guard)] if self.guarded else []
        return (*found, *((break_stay(), partial(self.dig, block)) for block in self.targets))

    # -- regard et immobilité ------------------------------------------------------------------------------------------

    def _reading(self, trip):
        """Lecture gardée (fenêtre, arrêt d'urgence), aucune touche tenue : le joueur repose sur le sol."""
        trip.inputs.wait_guarded(PAUSE, emitted=True)
        reading = trip._read()
        if reading.usable:
            trip.last = reading
        return reading

    def _look(self, trip, judge, wanted, until):
        """Tourne vers ``wanted(lecture)`` (lacet, tangage) ; ``None`` une fois aligné, sinon le motif."""
        limits, turned, turns = trip.limits, -math.inf, 0
        while True:
            reading = self._reading(trip)
            now = trip.clock()
            why = judge(reading, now)
            if why is not None:
                return why
            if now >= until:
                return UNALIGNED
            if reading.at < turned + limits.look_settle:
                continue
            if reading.pitch is None:
                return "unreadable"
            yaw, pitch = wanted(reading)
            gaps = (yaw - reading.yaw + 180.0) % 360.0 - 180.0, pitch - reading.pitch
            if max(map(abs, gaps)) <= limits.look_tolerance:
                return None
            if turns >= MAX_TURNS:
                return UNALIGNED
            turns += 1
            counts = [round(max(-limits.max_turn, min(limits.max_turn, gap)) / gain())
                      for gap, gain in zip(gaps, (trip.gain, trip.pitch_gain), strict=True)]
            if any(counts):
                plan = plan_smooth_look(*counts, profile=trip.profile, limits=trip.look_limits)
                # « Maj » de la descente peut se lire encore tenue : mêmes essais bornés que le trajet.
                trip._released(partial(trip.inputs.run, plan, capture=False))
            turned = trip.clock()

    def _still(self, trip, judge, until):
        """Joueur lu immobile, sans aucune touche ; ``None``, ou le motif."""
        seen = []
        while True:
            reading = self._reading(trip)
            now = trip.clock()
            why = judge(reading, now)
            if why is not None:
                return why
            if rests(seen, reading, trip.limits):
                return None
            if now >= until:
                return "not_still"

    # -- gardiens ------------------------------------------------------------------------------------------------------

    def guard(self, trip, judge):
        """Tour du regard, un combat au plus. ``None`` seulement si chaque direction a été lue sans gardien : sinon le
        trajet revient, car un cassage ne surveille pas la santé."""
        source = self.control.sight_reader or EntityReader(self.control.observer)
        until, known_all = trip.clock() + SWEEP_SECONDS, True
        seen = self.report["sweep"] = {"looks": 0, "complete": False}
        try:
            prepare = getattr(source, "prepare", None)
            if prepare is not None:
                prepare()
        except (Stopped, FocusLost):
            raise
        except Uncertain:
            return GUARD_UNKNOWN
        for direction in sweep(trip.last.yaw):
            why = self._look(trip, judge, lambda reading, to=direction: to, until)
            if why == UNALIGNED:
                known_all = False
                if trip.clock() >= until:
                    break
                continue
            if why is not None:
                return why
            known, entity = self._entity(source)
            seen["looks"] += 1
            if entity in GUARDIANS:
                if self._fight(trip, entity):
                    return RETREATED
                known = False  # il a bougé : il est encore là
            known_all = known_all and known
        seen["complete"] = known_all
        return None if known_all else GUARD_UNKNOWN

    @staticmethod
    def _entity(source):
        try:
            known, entity, _ = source.read()
        except (Stopped, FocusLost):
            raise
        except Uncertain:
            return False, None
        return known, entity if known else None

    def _fight(self, trip, entity):
        """Un combat de D8, objet tenu gardé. Vrai s'il a eu lieu, repli compris ; faux si le gardien n'était plus sous
        le regard, sans aucune entrée. Tout autre refus remonte à D7, qui en rend le motif et revient."""
        control, entry = self.control, {"entity": entity, "status": "refused", "reason": None}
        action = Action("fight_entity", item=entity, quantity=FIGHT_HITS, seconds=float(FIGHT_SECONDS),
                        kind=WATER_FIGHT["immersed"])
        fighter = partial(ReturnFighter, offer=ImmersedOffer(None, KnownReturn(trip)),
                          dive_seconds=control.water_settings.max_dive_seconds,
                          breath=breath_of(control, self.before.session_id))
        self.report["fights"].append(entry)
        try:
            run_water_fight(control, action, self.before, port_type=BandPort, fighter_type=fighter)
        except InputRefused as error:
            emitted = bool(getattr(error, "emitted", False))
            entry.update(status="uncertain" if emitted else "refused", reason=error.code)
            if emitted or error.code not in MOVED:
                raise
            return False
        except Exception as error:
            entry.update(status="uncertain", reason=getattr(error, "code", None) or type(error).__name__)
            raise
        found = control.last_fight.to_dict()
        entry.update({key: found[key] for key in ("status", "reason", "hits", "damage_taken", "escape", "head_out")})
        self._reading(trip)  # le trajet repart de la place où le repli a laissé le joueur
        # Le repli a quitté la place : c'est la fin du trajet, pas un écart de route.
        trip.caught = trip.caught or RETREATED
        return True

    # -- cassage -------------------------------------------------------------------------------------------------------

    def dig(self, block, trip, judge):
        """Un cassage. ``None`` seulement si ``break_block`` le prouve et si rien n'a changé pendant le ramassage."""
        (at, name), control = block, self.control
        entry = {"at": list(at), "block": name, "status": "not_tried", "reason": None}
        self.report["blocks"].append(entry)
        until = trip.clock() + AIM_SECONDS

        def aim():
            return self._look(trip, judge, lambda reading: reachable_angles(reading.position, at, reading.yaw), until)
        why = aim() or self._lean(trip, judge, at) or aim() or self._still(trip, judge, until)
        if why is not None:
            entry["reason"] = why
            return why
        control.press_bound = PRESS_SECONDS
        try:
            control.execute(Action("break_block", target=at, item=name, seconds=0.0), self.before)
        except InputRefused as error:
            pressed = bool(getattr(error, "emitted", False))
            entry.update(status="uncertain" if pressed else "refused", reason=error.code)
            raise
        except Exception as error:
            entry.update(status="uncertain", reason=getattr(error, "code", None) or type(error).__name__)
            raise
        finally:
            control.press_bound = None
        result = control.last_break
        if result.status == "broken":
            entry.update(status="broken", reason=result.reason)
            return self._gather(trip, judge)
        if result.status == "not_broken":
            entry.update(status="not_broken", reason=result.released)
            return result.released
        entry.update(status="uncertain", reason=result.reason)
        return UNPROVEN

    def _lean(self, trip, judge, at):
        """S'approche du bloc à casser, sans quitter la case : ``None``, ou le motif. Vu en jeu : sous l'eau, l'objet
        dérive au bord de sa case et remonte d'un bloc par seconde ; du centre de la place, il restait hors de portée
        et montait à la surface."""
        x, _, z = trip.plan.to
        way, began, found = ((at[0] - x, 0), (at[2] - z, 2)), trip.clock(), []

        def near(position):
            return max((position[axis] - (x, 0, z)[axis] - 0.5) * side for side, axis in way if side) >= LEAN

        def step(reading, now):
            why = judge(reading, now)
            if why is not None:
                found.append(why)
            if why is not None or now - began >= LEAN_SECONDS or not reading.usable or near(reading.position):
                return None
            return {"forward"}
        if not near(self._reading(trip).position):
            trip._released(partial(trip._hold, ("forward",), step, LEAN_SECONDS + 0.5, "lean"))
        return found[0] if found else None

    def _gather(self, trip, judge):
        """Reste sur place le temps du ramassage, chaque lecture jugée. Le gain se prouve à terre, en inventaire."""
        until = trip.clock() + GATHER_SECONDS
        while trip.clock() < until:
            why = judge(self._reading(trip), trip.clock())
            if why is not None:
                return why
        return None


def run_monument(control, action, before):
    """Exécute ``raid_monument`` par le trajet de D7. ``control.last_swim`` gagne ``work``, même après une
    interruption."""
    to = tuple(math.floor(value) for value in action.target)
    guarded = action.kind == "guarded"
    # Fatigue déjà affichée : le premier cassage la refuserait au fond (vu en jeu, 10 s de plongée pour rien). Avec le
    # tour des gardiens, le trajet garde un sens : vaincre celui qui la donne.
    code = floor_refusal(control.terrain, to) or (TIRED if not guarded and look_fatigue(control) is True else None)
    if code is not None:
        control.last_swim = control.swim_final = None
        raise InputRefused(code, f"{code} : {MESSAGES[code]}")
    raid = Raid(control, before, action.prefer, guarded)
    try:
        run_breath_trip(control, action, before, raid.steps(), hurt_ok=guarded)
    finally:
        if control.last_swim is not None:
            control.last_swim = {**control.last_swim, "work": raid.report}


__all__ = ["MONUMENT_CAPABILITIES", "KnownReturn", "Raid", "ReturnFighter", "run_monument"]
