"""But ``move_to`` (BUT-01, BUT-05, docs/eau-et-bateaux.md, tâche A4) : mener le joueur à une case, en simulation
seulement.

``{"kind": "move_to", "at": [x, y, z], "seconds"?}`` : ``at`` est la case des **pieds** à l'arrivée. Le but ne nomme
aucun moyen : ``travel`` choisit par durée estimée et le trajet est revu après chaque pas. Fin ``succeeded``
(``arrived``) avec la position finale lue, sinon ``blocked`` avec un motif de ``REASONS`` ou un arrêt commun à tous les
buts (``stopped``, ``focus_lost``, ``observation_unavailable``, ``unexpected_screen``, ``low_food``,
``vitals_unknown``). Un effet resté non réconcilié est ``uncertain``, comme pour les autres buts.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .engine import WALK_ZONE_MARGIN
from .goals import ANNOUNCE_OVERHEAD, APPROACH_DEVIATION, MAX_APPROACH_SETBACKS, GoalRun, _Stop
from .state import Uncertain
from .travel import blocked_by_hazard

GOAL_KEYS = {"kind", "at", "seconds"}
DEFAULT_SECONDS = 180
MIN_SECONDS, MAX_SECONDS = 60, 600  # mêmes bornes que ``find`` (schéma commun de ``seconds``)
MAX_MOVE_ACTIONS = 200
MAX_PASSAGE_SETBACKS = 2  # pas sans avance avant de chercher un passage sur la lave, quand la session le permet
MAX_REFUSALS = 3  # pas de marche refusés de suite avant l'arrêt
REASONS = ("no_route", "drift", "exit_failed", "low_air", "low_health", "hazard", "budget_exhausted")
BUDGETS = ("actions_budget_exhausted", "wall_budget_exhausted")


@dataclass(frozen=True)
class MoveGoal:
    """But ``move_to`` : ``at`` (case des pieds) et ``seconds`` (temps accordé au trajet)."""

    at: tuple
    seconds: int = DEFAULT_SECONDS


def parse_move_goal(goal, config):
    """``MoveGoal`` d'après un dictionnaire de but ; ``Uncertain`` (motif lisible) pour une clé inconnue, dont tout
    moyen imposé, un champ invalide ou une cible hors de la zone (avec la marge de la marche)."""
    if not isinstance(goal, dict) or goal.get("kind") != "move_to":
        raise Uncertain("But : « kind » vaut move_to.")
    if set(goal) - GOAL_KEYS:
        raise Uncertain("But : clés inconnues " + ", ".join(sorted(set(goal) - GOAL_KEYS)) + ".")
    at = goal.get("at")
    if not isinstance(at, (list, tuple)) or len(at) != 3 or any(type(part) is not int for part in at):
        raise Uncertain("at : case des pieds [x, y, z] entière attendue.")
    at = tuple(at)
    seconds = goal.get("seconds", DEFAULT_SECONDS)
    if type(seconds) is not int or not MIN_SECONDS <= seconds <= MAX_SECONDS:
        raise Uncertain(f"seconds : entier de {MIN_SECONDS} à {MAX_SECONDS} attendu.")
    zone = getattr(config, "zone", None)
    if zone is not None and not zone.contains((at[0] + 0.5, float(at[1]), at[2] + 0.5), WALK_ZONE_MARGIN):
        raise Uncertain("at : cette case est hors de la zone autorisée de la session (avec la marge de la marche).")
    return MoveGoal(at, seconds)


def announce_move(goal):
    """Délai annoncé à la manageuse, sans lecture du jeu ; même forme que ``goals.announce_goal``."""
    deadline = round(ANNOUNCE_OVERHEAD + goal.seconds, 1)
    return {"deadline_seconds": deadline, "next_poll_seconds": round(min(30.0, max(2.0, deadline / 8)), 1),
            "actions_bound": MAX_MOVE_ACTIONS, "cook_seconds": 0.0}


class MoveRun(GoalRun):
    """Machine à états d'un but ``move_to``. Phases : ``start``, ``move`` (un pas de marche, un regard ou un pas de nage
    par tour ; dans l'eau, ``Crossing.step`` mène)."""

    # C6 : ce but peut fabriquer un bateau. Les autres non : ils ont besoin des matériaux ou de la place d'inventaire.
    builds_boat = True

    def __init__(self, goal, env, *, max_actions=MAX_MOVE_ACTIONS, max_seconds=1800.0, poll=1.0, **_ignored):
        super().__init__(goal, env, max_actions=max_actions, max_seconds=max_seconds, poll=poll)
        self.setbacks = self.refusals = 0
        self.position = None  # dernière position lue par le but

    def time_left(self):
        return min(super().time_left(), self.goal.seconds - (self.env.now() - self.started))

    def _budget(self):
        super()._budget()
        if self.time_left() <= 0:
            raise _Stop("blocked", "budget_exhausted", seconds_budget=self.goal.seconds)

    def _close_on_block(self, stop, key="close_on_block", cancelled=False):
        """Rien à fermer ici : le trajet referme lui-même les menus qu'il ouvre (C6)."""
        return stop

    def abort(self, reason, status="blocked", *, close_menu=False, **evidence):
        if self.report is None:
            self.trip.builder.abort(reason, close_menu)  # fabrication en cours : son établi est refermé, ou signalé
        return super().abort(reason, status, close_menu=False, **evidence)

    def _finish(self, stop):
        """Motif de BUT-05, position finale relue, et toujours ``in_water``, ``in_boat``, moyens et bateau laissé."""
        crossing, position = self.trip, self.position
        crossing.builder.abort(stop.reason, stop.reason not in ("stopped", "focus_lost"))  # sans effet sinon
        if stop.reason in BUDGETS:
            stop.evidence.setdefault("budget", stop.reason)
            stop.reason = "budget_exhausted"
        elif stop.status == "uncertain" and crossing.settled and not crossing.pending and not crossing.cut:
            # Pas de nage réconcilié : le joueur est situé, l'effet n'est plus incertain. L'arrêt d'origine reste rendu.
            stop.evidence["cause"], stop.status = stop.reason, "blocked"
            stop.reason = "hazard" if stop.reason == "damage_taken" else \
                "exit_failed" if stop.evidence.get("step") == "leave_water" else "drift"
        if stop.reason not in ("stopped", "focus_lost"):
            try:
                reading = self.env.observe().reading
                if reading.position is not None:
                    position = tuple(reading.position)
                    wet = crossing.locate(reading)
                    if wet is not None or crossing.wet is False:
                        crossing.wet = wet
            except Uncertain:  # la dernière position lue reste rendue
                pass
        elif crossing.wet is False:
            crossing.wet = None  # aucune relecture après un arrêt : rien n'est prouvé
        stop.evidence.update({"at": list(self.goal.at), "position": None if position is None else list(position),
                              "seconds_budget": self.goal.seconds, **crossing.report()})
        return super()._finish(stop)

    # -- phases --------------------------------------------------------------------------------------------------------

    def _reading(self):
        observation = self.read(self.env.observe)
        reading = observation.reading
        if reading.screen != "jeu":
            raise _Stop("blocked", "unexpected_screen", screen=reading.screen,
                        menu=getattr(observation, "menu_kind", None))
        if reading.position is None:
            raise _Stop("blocked", "observation_unavailable", detail="Position illisible.")
        self.position = tuple(reading.position)
        return reading

    def _start(self):
        self.steps.append({"n": 0, "name": "goal", "kind": type(self.goal).__name__})
        self._reading()
        if getattr(self.env, "terrain", None) is None:
            raise _Stop("blocked", "no_route", detail="Ce backend ne tient pas de carte du terrain.")
        self.phase = "move"

    def _arrived(self, point):
        x, y, z = self.goal.at
        return (math.floor(point[0]), math.floor(point[2])) == (x, z) and abs(point[1] - y) <= 0.05

    def _options(self):
        zone = getattr(self.env.config, "zone", None)
        steps = getattr(self.env, "step_offered", None)
        return {"contains": None if zone is None else (lambda point: zone.contains(point, WALK_ZONE_MARGIN)),
                "reach": 0.0, "steps": bool(callable(steps) and steps()), "arrive": self._arrived}

    def _hazard(self, position, options):
        """Le trajet n'est-il fermé que par un danger connu ? Calcul seul, sur les cartes."""
        fluids = getattr(self.env, "fluids", None)
        return fluids is not None and blocked_by_hazard(self.env.terrain, fluids, position, self.goal.at,
                                                        entries=self.trip.entries(), **options)

    def _move(self):
        start = self._reading().position
        if self._arrived(start):
            raise _Stop("succeeded", "arrived")
        offered = getattr(self.env, "walk_offered", None)
        if not (callable(offered) and offered()) and self.trip.on_land(self._reading()):
            raise _Stop("blocked", "no_route", detail="walk_segment n'est pas offert par le moteur.")
        options = self._options()
        try:
            move = self.trip.next(start, self.goal.at, search=True, **options) if self.trip.offered() \
                else self.trip.next(start, self.goal.at, **options)
        except Uncertain as error:
            if getattr(error, "code", "") in ("stopped", "focus_lost") or type(error).__name__ == "Stopped":
                raise
            raise _Stop("blocked", "budget_exhausted" if self.trip.turned else  # demi-tour faute de temps
                        "hazard" if self._hazard(start, options) else "no_route",
                        detail=str(error)) from error
        if move is None:
            return
        name, to = move
        try:
            self.act(name, {"to": to})
        except _Stop as stop:
            if stop.status != "blocked" or stop.reason in ("stopped", "focus_lost") or "vitals" in stop.evidence:
                raise
            self.refusals += 1  # nuit, zone, obstacle appris : la carte a pu changer, le trajet est recalculé
            if self.refusals >= MAX_REFUSALS:
                raise _Stop("blocked", "no_route", refused=stop.reason, **stop.evidence) from stop
            return
        self.refusals = 0
        after = self._reading().position
        planned = (to[0] + 0.5, to[-1] + 0.5)
        if math.dist((after[0], after[2]), planned) > APPROACH_DEVIATION:
            self.setbacks += 1  # sans avance ou écarté : au plus ``MAX_APPROACH_SETBACKS`` par but
            tired = self.setbacks > MAX_PASSAGE_SETBACKS and self.trip.give_up_detours()
            if self.setbacks > MAX_APPROACH_SETBACKS and not tired:
                raise _Stop("blocked", "no_route", detail="Trop de pas sans avance ou écartés du trajet.")


__all__ = ["MoveGoal", "MoveRun", "REASONS", "announce_move", "parse_move_goal"]
