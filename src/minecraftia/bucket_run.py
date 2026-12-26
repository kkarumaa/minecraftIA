"""But ``bucket`` (SEA-01, docs/eau-et-bateaux.md, tâche C1) : remplir ou vider un seau à une case donnée, en simulation
seulement.

``{"kind": "bucket", "action": "fill" | "empty", "fluid": "water" | "lava", "at": [x, y, z], "pour_lava"?: true}``.
``at`` est la case exacte de la source à prendre ou à verser : le but n'en choisit jamais une autre. ``pour_lava`` est
exigé pour verser de la lave, et refusé ailleurs.

Déroulement : regarder les cases inconnues dont dépend la décision, refuser si la case est interdite, s'approcher par
le calcul de trajet commun (``Crossing``), tenir le seau (``hold_item``), relire l'objet tenu, puis une seule demande.
Fin ``succeeded`` (``filled``, ``emptied``), sinon ``blocked`` avec son motif, ou ``uncertain``. Un effet incertain est
relu aussitôt, sans aucune entrée ; il n'est jamais renvoyé. Le champ ``bucket`` dit quelle preuve a servi (``proof``)
et si le fluide est encore à la case (``fluid_present``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

from .block_place import Held
from .boat import eye_of
from .bucket import (
    ACTIONS,
    DEFAULT_BUCKET_LIMITS,
    EVAPORATES,
    FILL,
    FIRE_REACH,
    FLUIDS,
    MESSAGES,
    POUR,
    POUR_MARGIN,
    RETREAT_CLEAR,
    SUCCESS,
    BucketRequest,
    doubtful_sides,
    site_refusal,
    stand_refusal,
    unknown_cells,
)
from .engine import WALK_ZONE_MARGIN, Stopped
from .goals import ACTION_SECONDS, ANNOUNCE_OVERHEAD, GoalRun, _Stop
from .lava import body_cells, margin_refusal
from .route import visible
from .state import Uncertain
from .terrain import SOLID
from .travel import MAX_AIMS, SIGHT, aim_cells, sight
from .travel_run import OnFire, fire_first
from .water_map import LAVA, WATER

GOAL_KEYS = {"kind", "action", "fluid", "at", "pour_lava"}
# Bornes d'un but, toutes **à qualifier**.
MAX_BUCKET_ACTIONS = 60
EXPECTED_ACTIONS = 15  # pas comptés dans le délai annoncé
MAX_MOVES = 40  # pas d'approche
MAX_LOOKS = 8  # balayages
LOOK_TRIES = 2  # regards vers une même case avant d'y renoncer
MAX_STANDS = 3  # places d'où la demande a été refusée faute de voir la case
INTERRUPTIONS = ("stopped", "focus_lost")
# Refus sans entrée qui dépendent de la place : une autre peut convenir.
OTHER_STAND = ("support_unconfirmed", "source_unconfirmed", "target_hidden", "no_support", "out_of_reach")


@dataclass(frozen=True)
class BucketGoal:
    request: BucketRequest


def parse_bucket_goal(goal, config):
    """``BucketGoal`` d'après un dictionnaire de but ; ``Uncertain`` (motif lisible) sinon. Aucune lecture."""
    if not isinstance(goal, dict) or goal.get("kind") != "bucket":
        raise Uncertain("But : « kind » vaut bucket.")
    if set(goal) - GOAL_KEYS:
        raise Uncertain("But : clés inconnues " + ", ".join(sorted(set(goal) - GOAL_KEYS)) + ".")
    action, fluid, at = goal.get("action"), goal.get("fluid"), goal.get("at")
    if action not in ACTIONS:
        raise Uncertain("action : fill (remplir) ou empty (vider) attendu.")
    if fluid not in FLUIDS:
        raise Uncertain("fluid : water ou lava attendu.")
    if not isinstance(at, (list, tuple)) or len(at) != 3 or any(type(part) is not int for part in at):
        raise Uncertain("at : case [x, y, z] entière attendue.")
    pour = goal.get("pour_lava", False)
    if type(pour) is not bool:
        raise Uncertain("pour_lava : vrai ou faux attendu.")
    pouring = action == POUR and fluid == LAVA
    if pouring and not pour:
        raise Uncertain("lava_not_requested : " + MESSAGES["lava_not_requested"])
    if pour and not pouring:
        raise Uncertain("pour_lava : seulement avec action empty et fluid lava.")
    zone = getattr(config, "zone", None)
    if zone is not None and not zone.contains(tuple(part + 0.5 for part in at)):
        raise Uncertain("at : cette case est hors de la zone autorisée de la session.")
    return BucketGoal(BucketRequest(action, fluid, tuple(at), pour))


def announce_bucket(goal):
    """Délai annoncé à la manageuse, sans lecture du jeu ; même forme que ``goals.announce_goal``."""
    deadline = round(ANNOUNCE_OVERHEAD + ACTION_SECONDS * EXPECTED_ACTIONS, 1)
    return {"deadline_seconds": deadline, "next_poll_seconds": round(min(30.0, max(2.0, deadline / 8)), 1),
            "actions_bound": MAX_BUCKET_ACTIONS, "cook_seconds": 0.0}


def _column(point):
    return math.floor(point[0]), math.floor(point[2])


class BucketRun(GoalRun):
    """Machine à états d'un but ``bucket``. Phases : ``start``, ``reach`` (regarder, juger, s'approcher), ``grasp``
    (tenir le seau), ``pour`` (la demande, une seule fois)."""

    def __init__(self, goal, env, *, max_actions=MAX_BUCKET_ACTIONS, max_seconds=1800.0, poll=1.0, **_ignored):
        super().__init__(goal, env, max_actions=max_actions, max_seconds=max_seconds, poll=poll)
        self.request = goal.request
        self.looks = self.moves = 0
        self.tries, self.barred = {}, set()  # case -> regards ; colonnes d'où la demande a été refusée
        self.bucket, self.held = None, None  # dernier compte rendu ; dernier objet tenu lu

    def _close_on_block(self, stop, key="close_on_block", cancelled=False):
        """Aucun menu n'est laissé ouvert par ce but : ``hold_item`` ferme celui qu'il ouvre."""
        return stop

    def abort(self, reason, status="blocked", *, close_menu=False, **evidence):
        return super().abort(reason, status, close_menu=False, **evidence)

    def _finish(self, stop):
        request = self.request
        stop.evidence.update({"action": request.action, "fluid": request.fluid, "at": list(request.at),
                              "held": None if self.held is None else {"item": self.held.item,
                                                                      "count": self.held.count},
                              "bucket": self.bucket})
        return super()._finish(stop)

    def _burns(self, stop):
        """Clic déjà prouvé et joueur en feu : la réaction passe aussi avant de rendre la main."""
        return super()._burns(_Stop("blocked", stop.reason, **stop.evidence) if stop.status == "succeeded" else stop)

    def _flee(self, stop=None):
        """Réaction au feu. Un but déjà réussi le reste, quelle que soit l'issue de la fuite (``fire_reason``) : le clic
        n'est jamais refait."""
        if stop is None or stop.status != "succeeded":
            return super()._flee(stop)
        try:
            why = self.trip.escape()
        except _Stop as other:
            why = other.reason
        except Uncertain as error:
            code = "stopped" if isinstance(error, Stopped) else getattr(error, "code", "")
            self.trip.cut = code if code in INTERRUPTIONS else False
            why = self.trip.cut or "observation_unavailable"
        if why is not None:
            stop.evidence["fire_reason"] = why
        return self._retain(stop) if self.trip.saving(stop) else self._finish(stop)

    def _refuse(self, code, **evidence):
        raise _Stop("blocked", code, detail=MESSAGES.get(code, code), **evidence)

    # -- lectures --

    def _reading(self):
        observation = self.read(self.env.observe)
        reading = observation.reading
        if reading.screen != "jeu":
            raise _Stop("blocked", "unexpected_screen", screen=reading.screen,
                        menu=getattr(observation, "menu_kind", None))
        if reading.position is None:
            raise _Stop("blocked", "observation_unavailable", detail="Position illisible.")
        return observation

    def _held_ready(self):
        """Le seau voulu est-il lu en main ? Sans lecteur de l'objet tenu, le backend seul en juge."""
        reader = getattr(self.env, "bucket_held", None)
        self.held = reader(self._reading()) if callable(reader) else None
        return self.held is not None and self.held.item == self.request.item and (self.held.count or 0) >= 1

    # -- phases --

    def _start(self):
        self.steps.append({"n": 0, "name": "goal", "kind": type(self.goal).__name__})
        reading, env = self._reading().reading, self.env
        offered = getattr(env, "bucket_offered", None)
        if (getattr(env, "terrain", None) is None or getattr(env, "fluids", None) is None
                or not callable(offered) or not offered()):
            raise _Stop("blocked", "bucket_unavailable", detail="Ce backend ne lit pas les fluides ou n'offre pas le "
                                                               "seau.")
        self.request = replace(self.request, dimension=getattr(reading, "dimension", None))
        if self.request.action == POUR and self.request.fluid == WATER and self.request.dimension in EVAPORATES:
            self._refuse("evaporates")
        self.phase = "reach"

    def _aims(self, point, doubts):
        """``(cases à viser, cases couvertes)`` depuis ``point``."""
        terrain = self.env.terrain
        if self.request.action == FILL:  # un fluide se lit en perçant sa surface
            return aim_cells(terrain, point, doubts)
        eye = eye_of(point)
        seen = tuple(cell for cell in doubts if math.dist(eye, tuple(part + 0.5 for part in cell)) <= SIGHT
                     and visible(terrain, point, cell))[:MAX_AIMS]
        return seen, seen

    def _stands(self, point):
        env = self.env
        return _column(point) not in self.barred and stand_refusal(env.terrain, env.fluids, point, self.request,
                                                                   DEFAULT_BUCKET_LIMITS) is None

    def _reach(self):
        env, request = self.env, self.request
        position = tuple(self._reading().reading.position)
        doubts = tuple(cell for cell in unknown_cells(env.terrain, env.fluids, request)
                       if self.tries.get(cell, 0) < LOOK_TRIES)
        if doubts and self.looks < MAX_LOOKS:
            targets, covered = self._aims(position, doubts)
            if targets:
                self._scan(targets, covered)
                return

            def sees(point):
                return bool(self._aims(point, doubts)[0]) and margin_refusal(
                    env.terrain, env.fluids, body_cells(point)) is None
            if self._go(position, sees):
                return
        code = site_refusal(env.terrain, env.fluids, request)
        if code is not None:  # la case demandée, et elle seule : aucune autre n'est essayée
            self._refuse(code, look_at=[list(cell) for cell in unknown_cells(env.terrain, env.fluids, request)])
        if self._stands(position):
            # Voisines d'une eau, pour savoir si elle se renouvelle : regardées d'ici, sans rien interdire.
            sides = tuple(cell for cell in doubtful_sides(env.terrain, env.fluids, request)
                          if self.tries.get(cell, 0) < LOOK_TRIES)
            targets, covered = self._aims(position, sides) if sides and self.looks < MAX_LOOKS else ((), ())
            if not targets and self.looks < MAX_LOOKS:
                targets, covered = self._fire_sides(position)
            if targets:
                try:
                    self._scan(targets, covered)
                except _Stop as stop:  # regard refusé : le renouvellement reste douteux, la demande reste permise
                    if stop.status != "blocked" or stop.reason in INTERRUPTIONS or "vitals" in stop.evidence:
                        raise
            else:
                self.phase = "grasp"
        elif not self._go(position, self._stands) and not self._look_retreat(position):
            found = stand_refusal(env.terrain, env.fluids, position, request, DEFAULT_BUCKET_LIMITS)
            self._refuse("no_stand", here=found, here_detail=MESSAGES.get(found), refused=None if self.bucket is None
                         else self.bucket.get("reason"))

    def _fire_sides(self, position):
        """Cases jamais vues autour d'une lave à verser, regardées une fois : ``flammable_near`` ne juge que les blocs
        connus, et des planches à deux cases passaient inaperçues (vu en jeu)."""
        request, terrain = self.request, self.env.terrain
        if request.action != POUR or request.fluid != LAVA:
            return (), ()
        (x, y, z), reach, found = request.at, range(-FIRE_REACH, FIRE_REACH + 1), {}
        for dx, dz in sorted(((dx, dz) for dx in reach for dz in reach), key=lambda side: math.hypot(*side)):
            level = terrain.get((x + dx, y, z + dz))
            cell = x + dx, y if level is None or level.state == SOLID else y - 1, z + dz
            if terrain.get(cell) is None and cell not in self.tries and len(found) < MAX_AIMS:
                # de loin, le centre d'un bloc du sol est caché par ceux de devant : viser à travers son dessus
                aim = cell if visible(terrain, position, cell) else sight(position, cell, cell[1] + 1.0)
                if aim is not None:
                    found[cell] = aim
        return tuple(dict.fromkeys(found.values())), tuple(found)

    def _look_retreat(self, position):
        """Verser de la lave exige un retrait connu : les cases par où reculer, du côté du joueur, sont regardées avant
        de renoncer (jamais vues en jeu, elles rendaient toute place ``no_retreat``). Faux sans rien à regarder."""
        request = self.request
        if request.action != POUR or request.fluid != LAVA or self.looks >= MAX_LOOKS:
            return False
        (x, _, z), here = request.at, _column(position)
        side = here[0] - x, here[1] - z
        if side == (0, 0):
            return False
        dx, dz = (int(math.copysign(1, side[0])), 0) if abs(side[0]) >= abs(side[1]) else (
            0, int(math.copysign(1, side[1])))
        aims, covered = [], []
        for step in range(POUR_MARGIN + 1, RETREAT_CLEAR + 2):
            column = x + dx * step, z + dz * step
            key = "retreat", column
            if self.tries.get(key, 0) < LOOK_TRIES:
                found = self.trip._dry_aims(position, column, math.floor(position[1] + 0.1), floor=True)
                if found:
                    aims.extend(found)
                    covered.append(key)
        if not aims:
            return False
        self._scan(tuple(dict.fromkeys(aims))[:MAX_AIMS], covered)
        return True

    def _scan(self, targets, covered):
        self.looks += 1
        for cell in covered:
            self.tries[cell] = self.tries.get(cell, 0) + 1
        self.act("scan_area", {"targets": [list(cell) for cell in targets], "water": True})

    def _go(self, position, arrive):
        """Un pas vers une autre place qui convient, à pied ou à la nage ; faux sans trajet."""
        if self.moves >= MAX_MOVES:
            raise _Stop("blocked", "path_blocked", detail="Trop de pas d'approche.")
        here, env = _column(position), self.env
        zone, steps = getattr(env.config, "zone", None), getattr(env, "step_offered", None)
        try:
            move = self.trip.next(
                position, self.request.at, search=True, reach=DEFAULT_BUCKET_LIMITS.reach,
                steps=bool(callable(steps) and steps()),
                arrive=lambda point: _column(point) != here and arrive(point),
                contains=None if zone is None else (lambda point: zone.contains(point, WALK_ZONE_MARGIN)))
        except Uncertain as error:
            if getattr(error, "code", "") in INTERRUPTIONS or type(error).__name__ == "Stopped":
                raise
            return False
        self.moves += 1
        if move is not None:
            self.act(move[0], {"to": move[1]})
        return True

    def _grasp(self):
        if not self._held_ready():
            try:
                self.act("hold_item", {"item": self.request.item})
            except OnFire:  # la fuite déplace le joueur : la place est jugée de nouveau
                self.phase = "reach"
                raise
            if not self._held_ready() and callable(getattr(self.env, "bucket_held", None)):
                raise _Stop("blocked", "held_unknown" if self.held is None else "held_mismatch",
                            detail=f"L'objet relu après hold_item n'est pas {self.request.item}.")
        self.phase = "pour"

    def _pour(self):
        request, name = self.request, self.request.capability
        self._survival_guard(name)
        self.actions += 1
        args = {"at": list(request.at), "fluid": request.fluid, **({"explicit": True} if request.explicit else {})}
        outcome = self.env.propose(name, args)
        self._note(name, args, outcome)
        if fire_first(outcome):  # aucun clic n'est parti : réagir au feu, puis juger de nouveau la place
            self.phase = "reach"
            raise OnFire
        if outcome.status == "uncertain" and not self._cut(outcome):
            reconcile = getattr(self.env, "reconcile", None)
            if callable(reconcile):  # lectures seules : la demande n'est jamais renvoyée
                outcome = reconcile()
                self._note("reconcile", {}, outcome)
        reason = (self.bucket or {}).get("reason")
        if outcome.status == "confirmed":
            done = SUCCESS[request.action]
            raise _Stop("succeeded", done)
        if outcome.status == "uncertain":
            raise _Stop("uncertain", "effect_unverified", step=name, code=outcome.code, engine_reason=outcome.reason)
        if reason == "result_unnamed" and outcome.status == "failed":
            # Le fluide a changé ; ``hold_item`` ouvre l'inventaire, y apprend le dessin et prouve le seau obtenu.
            self.act("hold_item", {"item": request.result})
            raise _Stop("succeeded", SUCCESS[request.action], result_named=True)
        interrupted = outcome.code if outcome.code in INTERRUPTIONS else None
        if (outcome.status == "refused" and not interrupted and reason in OTHER_STAND
                and len(self.barred) < MAX_STANDS):
            self.barred.add(_column(self._reading().reading.position))
            self.phase = "reach"
            return
        raise _Stop("blocked", interrupted or reason or "engine_refused", step=name, code=outcome.code,
                    engine_reason=outcome.reason, detail=MESSAGES.get(reason, outcome.reason))

    def _note(self, name, args, outcome):
        found = outcome.data.get("bucket") if isinstance(outcome.data, dict) else None
        self.bucket = found if isinstance(found, dict) else None
        after = (self.bucket or {}).get("held") or (None, None)
        if isinstance(after[1], dict):  # objet tenu réellement relu
            self.held = Held(after[1].get("item"), after[1].get("count"))
        self.steps.append({"n": self.actions, "name": name, "args": args, "status": outcome.status,
                           **({} if outcome.status == "confirmed" else {"reason": outcome.reason})})

    def _cut(self, outcome):
        """Arrêt d'urgence ou focus perdu : rien ne suit, pas même une relecture par le but."""
        return outcome.code in INTERRUPTIONS or (self.bucket or {}).get("reason") in INTERRUPTIONS


__all__ = ["BucketGoal", "BucketRun", "announce_bucket", "parse_bucket_goal"]
