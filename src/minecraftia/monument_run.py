"""But ``monument`` (SUB-06, docs/eau-et-bateaux.md, tâche D5) : récupérer des blocs d'un monument sous-marin.
Essayé en jeu (10.159) ; gardien actif non qualifié.

**Hors du catalogue de la manageuse** : ``goals.parse_goal`` ne le connaît pas, donc ``delegate`` le refuse, tant que
l'opérateur n'a pas accepté son format. ``run_monument_goal`` le mène directement.

``{"kind": "monument", "entry": [x, y, z], "stand": [x, y, z], "blocks": [{"at", "block", "item"?}], "guardians"?,
"tool"?, "seconds"?}``. ``entry`` : case des pieds, à terre, contre l'eau ; ``stand`` : case des pieds dans le monument,
posée ; ``blocks`` : blocs contre cette place ; ``item`` : objet attendu en inventaire, le bloc lui-même par défaut.

Déroulement, tout ce qui peut l'être à terre : s'approcher (``Crossing``), reconnaître le monument, calculer le trajet
et la durée d'effet nécessaire, lire l'inventaire et les effets, boire si l'effet est trop court, tenir l'outil ; puis
entrer dans l'eau et mener **un** trajet ``raid_monument``. Le joueur est ensuite mis au sec, l'inventaire relu, et un
autre trajet part s'il reste des blocs et si le motif de l'arrêt le permet.

Fin ``succeeded`` (``collected``) seulement si chaque bloc est prouvé cassé et le gain prouvé en inventaire.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass

from .block_break import permits
from .breath_trip import MAX_SIGHTS, MAX_WATER_LOOKS, NO_WAY, landing_doubt, sights, surface_sight
from .collect_drops import CollectDropsGoal, judge
from .effects import DIVE_MARGIN, WATER_BREATHING
from .engine import WALK_ZONE_MARGIN, block_center
from .goals import ANNOUNCE_OVERHEAD, GoalReport, GoalRun, _item, _Stop
from .monument import (
    GUARD_UNKNOWN,
    MAX_TARGETS,
    MESSAGES,
    RETREATED,
    UNPROVEN,
    ZONE_MARGIN,
    adjacent,
    closer_looks,
    entry_doubts,
    entry_water,
    ordered,
    plan_raid,
    push_doubts,
    recognize,
    site_refusal,
)
from .potions import sky_cell
from .screen_target import eye_position
from .state import Uncertain
from .survival import DEFAULT_SURVIVAL, HURT_HEALTH, points, vitals_of
from .swim import SwimRefused, swimmable, water_route
from .travel_run import SAFETY_REASONS

GOAL_KEYS = {"kind", "entry", "stand", "blocks", "guardians", "tool", "seconds"}
BLOCK_KEYS = {"at", "block", "item"}
POTION = "minecraft:potion"
DEFAULT_SECONDS, MIN_SECONDS, MAX_SECONDS = 900, 180, 1800
MAX_MONUMENT_ACTIONS = 120
MAX_MOVES = 60  # pas d'approche
MAX_LOOKS = 2  # regards vers les blocs demandés
MAX_NEAR_LOOKS = 4  # balayages de 12 regards au plus pour reconnaître le monument
MAX_TRIPS = 6
LOOK_RANGE = 20.0  # blocs : portée de F3
SKIM = ((0, -2), (2, -2), (2, 2), (-2, 2), (-2, -2))  # tour en surface autour des blocs cassés
MAX_SPOTS = 12  # regards au plus par balayage
SAFE_MARGIN = 60.0  # s de but gardées en plus du trajet, pour la mise au sec
MAX_HURT = 12  # coups reçus hors du trajet immergé avant d'arrêter le but
SETTLE_TRIES, SETTLE_WAIT = 4, 0.3  # relectures après un coup, et s entre deux
INTERRUPTIONS = ("stopped", "focus_lost")
UNSEEN_WAY = (NO_WAY, "unseen_on_path")  # refus du trajet qu'un regard vers l'eau peut lever (D10)
# Combats finis dont le repli ne dit aucun danger propre au joueur : un autre trajet peut partir.
FOUGHT = ("gone", "lost_target", "max_hits", "max_seconds")
# Fins de trajet après lesquelles un autre trajet a un sens. Toute autre arrête le but : fatigue, permission, effet
# refusé, danger, chemin fermé, santé basse.
AGAIN = frozenset({"visited", RETREATED, GUARD_UNKNOWN, "damage", "off_path", "unreadable", "stale", "stay_too_long",
                   "look_unaligned", "not_still", "effect_too_short", "drift"})


@dataclass(frozen=True)
class MonumentGoal:
    """``blocks`` : ``((case, bloc, objet attendu), ...)``."""

    entry: tuple
    stand: tuple
    blocks: tuple
    guardians: bool = True
    tool: str | None = None
    seconds: int = DEFAULT_SECONDS


def _cell(value, key):
    if not isinstance(value, (list, tuple)) or len(value) != 3 or any(type(part) is not int for part in value):
        raise Uncertain(f"{key} : case [x, y, z] entière attendue.")
    return tuple(value)


def parse_monument_goal(goal, config):
    """``MonumentGoal`` d'après un dictionnaire de but ; ``Uncertain`` (motif lisible) sinon. Aucune lecture."""
    if not isinstance(goal, dict) or goal.get("kind") != "monument":
        raise Uncertain("But : « kind » vaut monument.")
    if set(goal) - GOAL_KEYS:
        raise Uncertain("But : clés inconnues " + ", ".join(sorted(set(goal) - GOAL_KEYS)) + ".")
    entry, stand = _cell(goal.get("entry"), "entry"), _cell(goal.get("stand"), "stand")
    raw = goal.get("blocks")
    if not isinstance(raw, (list, tuple)) or not 1 <= len(raw) <= MAX_TARGETS:
        raise Uncertain(f"blocks : 1 à {MAX_TARGETS} blocs attendus.")
    blocks = []
    for one in raw:
        if not isinstance(one, dict) or set(one) - BLOCK_KEYS:
            raise Uncertain("blocks : chaque bloc est {at, block, item?}.")
        at, block = _cell(one.get("at"), "blocks.at"), _item(one.get("block"), "blocks.block")
        if not adjacent(stand, at):
            raise Uncertain("blocks.at : colonne voisine de la place, à la hauteur des pieds ou de la tête.")
        blocks.append((at, block, block if one.get("item") is None else _item(one["item"], "blocks.item")))
    if len({at for at, _, _ in blocks}) != len(blocks):
        raise Uncertain("blocks : une même case est demandée deux fois.")
    guardians = goal.get("guardians", True)
    if type(guardians) is not bool:
        raise Uncertain("guardians : vrai ou faux attendu.")
    seconds = goal.get("seconds", DEFAULT_SECONDS)
    if type(seconds) is not int or not MIN_SECONDS <= seconds <= MAX_SECONDS:
        raise Uncertain(f"seconds : entier de {MIN_SECONDS} à {MAX_SECONDS} attendu.")
    zone = getattr(config, "zone", None)
    for key, cell in (("entry", entry), ("stand", stand)):
        if zone is not None and not zone.contains(block_center(cell), WALK_ZONE_MARGIN):
            raise Uncertain(f"{key} : cette case est hors de la zone autorisée de la session (avec la marge).")
    tool = None if goal.get("tool") is None else _item(goal["tool"], "tool")
    return MonumentGoal(entry, stand, tuple(blocks), guardians, tool, seconds)


def announce_monument(goal):
    """Délai annoncé, sans lecture du jeu ; même forme que ``goals.announce_goal``. Servira quand le but sera offert."""
    deadline = round(ANNOUNCE_OVERHEAD + goal.seconds, 1)
    return {"deadline_seconds": deadline, "next_poll_seconds": round(min(30.0, max(2.0, deadline / 8)), 1),
            "actions_bound": MAX_MONUMENT_ACTIONS, "cook_seconds": 0.0}


class MonumentRun(GoalRun):
    """Machine à états d'un but ``monument``. Phases : ``start``, ``approach``, ``survey`` (joueur au sec, monument
    reconnu), ``prepare`` (temps, potion, outil, puis entrée et trajet dans le même tour), ``count`` (à terre)."""

    def __init__(self, goal, env, *, max_actions=MAX_MONUMENT_ACTIONS, max_seconds=3600.0, poll=1.0, **_ignored):
        super().__init__(goal, env, max_actions=max_actions, max_seconds=max_seconds, poll=poll)
        self.moves = self.looks = self.trips = self.water_looks = 0
        self.aimed = set()  # cases d'eau du trajet déjà visées de la terre ferme (D10)
        self.near_looks, self.near_aimed = 0, set()  # regards autour des blocs du monument déjà lus
        self.landings = set()  # doutes déjà regardés sur la surface où l'élan de l'entrée peut porter le joueur
        self.grounded = 0  # regards déjà faits pour prouver le joueur au sec : son sol, puis tout le tour
        self.known = self.stock = None  # reconnaissance ; inventaire d'avant le premier trajet
        self.broken, self.doubt = set(), set()  # cases prouvées cassées ; cassages restés sans preuve
        self.fights, self.ended, self.drunk, self.last_plan = [], None, 0, None
        self.hurt = 0  # coups reçus malgré lesquels le but a continué
        self.around = False  # eau où un gardien peut pousser le joueur, regardée une fois
        self.gain, self.skimmed, self.lost = {}, False, 0  # une seule passe en surface par but ; objets manquants

    # -- fin -----------------------------------------------------------------------------------------------------------

    def time_left(self):
        return min(super().time_left(), self.goal.seconds - (self.env.now() - self.started))

    def _budget(self):
        super()._budget()
        if self.time_left() <= 0:
            raise _Stop("blocked", "budget_exhausted", seconds_budget=self.goal.seconds)

    def _close_on_block(self, stop, key="close_on_block", cancelled=False):
        """Aucun menu n'est laissé ouvert par ce but : chaque capacité ferme celui qu'elle ouvre."""
        return stop

    def abort(self, reason, status="blocked", *, close_menu=False, **evidence):
        return super().abort(reason, status, close_menu=False, **evidence)

    def _finish(self, stop):
        goal = self.goal
        stop.evidence.update({
            "stand": list(goal.stand), "monument": self.known, "trips": self.trips, "potions": self.drunk,
            "broken": [list(at) for at in sorted(self.broken)], "unproven": [list(at) for at in sorted(self.doubt)],
            "left": [list(at) for at, _, _ in goal.blocks if at not in self.broken | self.doubt],
            "fights": list(self.fights), "trip_end": self.ended, "hurt": self.hurt, "gain": dict(self.gain)})
        return super()._finish(stop)

    def _bears(self, stop):
        """Coup reçu près d'un monument à gardiens : le but continue, ``MAX_HURT`` fois au plus, tant que la santé lue
        tient ``HURT_HEALTH`` (décision du joueur). L'effet incertain est d'abord prouvé par une relecture, sans
        entrée ; dans l'eau, le trajet ramène d'abord à la berge."""
        swim = stop.evidence.get("swim")
        hurt = stop.reason == "damage_taken" or isinstance(swim, dict) and swim.get("reason") == "damage"
        if not self.goal.guardians or not hurt or self.trip.cut or self.hurt >= MAX_HURT:
            return False
        engine = self._engine()
        for tries in range(SETTLE_TRIES):  # encore en mouvement après le recul (vu en jeu) : attendre, sans entrée
            if not self.trip.pending and getattr(engine, "pending", None) is None or self.trip._settle():
                break
            if tries == SETTLE_TRIES - 1 or not callable(getattr(self.env, "wait", None)):
                return False
            self.env.wait(SETTLE_WAIT)
        try:
            health = points(vitals_of(self.read(lambda: self.env.observe(-1))), "health")  # jamais réutilisée
        except Uncertain:
            return False
        session = getattr(engine, "survival", None) or DEFAULT_SURVIVAL
        if health is None or health < max(HURT_HEALTH, session.min_health):
            return False
        self.hurt += 1
        self.steps.append({"n": self.actions, "name": "hurt", "health": health})
        if stop.evidence.get("step") == "scan_area":  # balayage coupé (vu en jeu) : ses cases restent à regarder
            self.aimed.clear()
            self.landings.clear()
            self.water_looks, self.around = max(0, self.water_looks - 1), False
        if self.phase in ("survey", "prepare"):
            self.phase = "approach"
        return True

    def _refuse(self, code, **evidence):
        raise _Stop("blocked", code, **{"detail": MESSAGES.get(code, code), **evidence})

    # -- lectures ------------------------------------------------------------------------------------------------------

    def _reading(self):
        observation = self.read(self.env.observe)
        reading = observation.reading
        if reading.screen != "jeu":
            raise _Stop("blocked", "unexpected_screen", screen=reading.screen,
                        menu=getattr(observation, "menu_kind", None))
        if reading.position is None:
            raise _Stop("blocked", "observation_unavailable", detail="Position illisible.")
        return reading

    def _remaining(self):
        return tuple((at, name) for at, name, _ in self.goal.blocks if at not in self.broken | self.doubt)

    def _arrived(self, point):
        x, y, z = self.goal.entry
        return (math.floor(point[0]), math.floor(point[2])) == (x, z) and abs(point[1] - y) <= 0.05

    def _options(self):
        zone, steps = getattr(self.env.config, "zone", None), getattr(self.env, "step_offered", None)
        return {"contains": None if zone is None else (lambda point: zone.contains(point, WALK_ZONE_MARGIN)),
                "reach": 0.0, "steps": bool(callable(steps) and steps()), "arrive": self._arrived}

    # -- phases --------------------------------------------------------------------------------------------------------

    def _start(self):
        self.steps.append({"n": 0, "name": "goal", "kind": type(self.goal).__name__})
        self._reading()
        env, offered = self.env, getattr(self.env, "monument_offered", None)
        if (getattr(env, "terrain", None) is None or getattr(env, "fluids", None) is None
                or not callable(offered) or not offered()):
            self._refuse("monument_unavailable")
        if self.goal.guardians and getattr(env, "fighting", None) is None:
            self._refuse("fighting_not_permitted")
        for at, name, _ in self.goal.blocks:
            allowed, code = permits(getattr(env, "breaking", None), at, name, getattr(env, "block_tags", None))
            if not allowed:
                self._refuse(code, block=list(at))
        self.phase = "approach"

    def _approach(self):
        position = tuple(self._reading().position)
        if self._arrived(position):
            self.phase = "count" if self.skimmed else "survey"
            return
        if self.moves >= MAX_MOVES:
            raise _Stop("blocked", "path_blocked", detail="Trop de pas d'approche.")
        try:
            move = self.trip.next(position, self.goal.entry, search=True, **self._options())
        except Uncertain as error:
            if getattr(error, "code", "") in INTERRUPTIONS or type(error).__name__ == "Stopped":
                raise
            raise _Stop("blocked", "no_route", detail=str(error)) from error
        self.moves += 1
        if move is not None:
            self.act(move[0], {"to": move[1]})

    def _survey(self):
        env, goal = self.env, self.goal
        reading = self._reading()
        dry = self.trip.locate(reading) is False
        if not self.grounded and not (dry and self._ground_named(reading.position)):
            # Un regard droit au sol lit la ligne de fluide jusqu'à ses pieds et nomme le bloc qui le porte, sans quoi
            # sa berge ne serait pas admise au retour. Le tour du sol, vu en jeu, ne prouvait ni l'un ni l'autre.
            self.grounded = 1
            x, y, z = reading.position
            self.act("scan_area", {"targets": [[math.floor(x), round(y) - 1, math.floor(z)]], "water": True})
            return
        if not dry:  # ni potion, ni inventaire, tant que rien ne prouve la terre ferme
            if self.grounded > 1:
                self._refuse("not_ashore")
            self.grounded = 2
            self.act("scan_area", {"band": "ground"})
            return
        x, y, z = goal.stand
        wanted = [at for at, _ in self._remaining()] + [(x, y - 1, z)]
        eye = eye_position(reading.position)
        unseen = [cell for cell in wanted if env.terrain.get(cell) is None
                  and math.dist(eye, block_center(cell)) <= LOOK_RANGE]
        offered = getattr(env, "scan_offered", None)
        if unseen and self.looks < MAX_LOOKS and callable(offered) and offered():
            self.looks += 1
            self.act("scan_area", {"targets": [list(cell) for cell in unseen], "water": True})
            return
        if self.known is None or not self.known["ok"]:  # les blocs cassés ensuite ne la remettent pas en cause
            self.known = recognize(env.terrain, goal.stand)
        if not self.known["ok"]:
            # Les seuls blocs demandés ne suffisent jamais à le reconnaître : regarder autour de ceux qui sont lus.
            cells = closer_looks(env.terrain, goal.stand, reading.position, self.near_aimed)
            if cells and self.near_looks < MAX_NEAR_LOOKS and callable(offered) and offered():
                self.near_looks += 1
                self.near_aimed.update(cells)
                self.act("scan_area", {"targets": [list(cell) for cell in cells], "water": True})
                return
            self._refuse("monument_unrecognized")
        code = site_refusal(env.terrain, goal.stand, self._remaining())
        if code is not None:
            self._refuse(code)
        self.phase = "prepare"

    def _ground_named(self, position):
        ground = self.env.terrain.get((math.floor(position[0]), round(position[1]) - 1, math.floor(position[2])))
        return ground is not None and ground.block is not None

    def _allowed(self, cell):
        zone = getattr(self.env.config, "zone", None)
        return zone is None or zone.contains((cell[0] + 0.5, cell[1] + 0.1, cell[2] + 0.5), ZONE_MARGIN)

    def _plan(self, position):
        """Trajet admis, ou ``None`` : un balayage vers l'eau vient d'être fait, tout est à rejuger."""
        env, goal = self.env, self.goal
        water = entry_water(env.terrain, env.fluids, goal.entry, goal.stand)
        if water is None:
            if self._look_at_water(position):
                return None
            self._refuse("no_entry_water")
        try:
            plan = plan_raid(env.terrain, env.fluids, water, goal.stand, len(self._remaining()), goal.guardians,
                             allowed=self._allowed)
        except SwimRefused as error:
            if error.code in UNSEEN_WAY and self._look_at_water(position):
                return None
            self._refuse(error.code, detail=str(error))
        return None if self._look_at_landing(position, water) else plan

    def _look_at_water(self, position):
        """Aucun chemin connu : regarder l'eau du trajet, joueur prouvé au sec (``_prepare``), ``MAX_WATER_LOOKS`` fois
        au plus par but et jamais deux fois la même case (D10). Faux si aucun regard n'y peut plus rien."""
        env, goal = self.env, self.goal
        cells = sights(position, entry_doubts(env.terrain, env.fluids, goal.entry, goal.stand, self.aimed,
                                              allowed=self._allowed))
        self.aimed.update(cells)
        return self._look(cells)

    def _look_at_landing(self, position, water):
        """Surface où l'élan de l'entrée peut porter le joueur (D10) : la regarder aussi, dans la même borne. Restée
        inconnue, rien n'est supposé : le trajet la jugera après l'entrée."""
        doubt = landing_doubt(self.env.terrain, self.env.fluids, self.goal.entry, water)
        if doubt is None or doubt in self.landings:
            return False
        self.landings.add(doubt)
        return self._look((surface_sight(position, doubt, water[1]),))

    def _look(self, cells):
        offered = getattr(self.env, "scan_offered", None)
        if not cells or self.water_looks >= MAX_WATER_LOOKS or not callable(offered) or not offered():
            return False
        self.water_looks += 1
        self.act("scan_area", {"targets": [list(cell) for cell in cells], "water": True})
        return True

    def _prepare(self):
        """À terre, dans l'ordre : temps, inventaire, effets, potion au besoin, outil. Puis l'eau, sans attendre : la
        durée lue vieillit."""
        reading = self._reading()
        if not self._arrived(reading.position):  # poussé depuis la dernière lecture
            self.phase = "approach"
            return
        if self.trip.locate(reading) is not False:
            self._refuse("not_ashore")
        if self.trip._night_refuses(reading, self.goal.entry):
            raise _Stop("blocked", "night", detail="De nuit, seul un trajet qui rapproche du lit est permis.")
        plan = self._plan(reading.position)
        if plan is None:
            return
        self.last_plan = plan
        if self.goal.guardians and not self.around:
            self.around = True
            cells = push_doubts(self.env.terrain, self.env.fluids, self.goal.stand, reading.position, MAX_SIGHTS)
            offered = getattr(self.env, "scan_offered", None)
            if cells and callable(offered) and offered():
                self.act("scan_area", {"targets": [list(cell) for cell in cells], "water": True})
                return
        if self.time_left() < plan.seconds + SAFE_MARGIN:
            raise _Stop("blocked", "budget_exhausted", seconds_budget=self.goal.seconds, needed=plan.seconds)
        if self.stock is None:
            self.stock = self.read(lambda: self.env.read_player("full"))
        self._breathe(plan.seconds)
        tool, targets = self.goal.tool, ordered(self._remaining())[:plan.count]
        self.act("hold_item", {"for_block": targets[0][1]} if tool is None else {"item": tool})
        self._raid(plan, targets)

    def _breathe(self, seconds):
        """Respiration aquatique lue assez longue, sinon une potion possédée est bue, une fois. Toujours insuffisante :
        le but s'arrête, joueur à terre."""
        left = self._left(self.act("read_effects", {}))
        if left - DIVE_MARGIN >= seconds:
            return
        missing = "effect_too_short" if left > 0 else "effect_absent"
        for name, args in (("hold_item", {"item": POTION}),
                           ("scan_area", {"targets": [sky_cell(self._reading().position)], "water": True}),
                           ("drink_potion", {"effect": WATER_BREATHING, "seconds": seconds})):
            try:
                outcome = self.act(name, args)
            except _Stop as stop:
                if stop.status != "blocked" or stop.reason in INTERRUPTIONS or "vitals" in stop.evidence:
                    raise
                if name == "scan_area":  # regard refusé : ``drink_potion`` juge seul ce qui est visé
                    continue
                raise _Stop("blocked", missing, needed=seconds, left=left, refused=name,
                            engine_reason=stop.evidence.get("engine_reason"),
                            detail="Aucune potion de respiration aquatique n'a pu être bue.") from stop
        self.drunk += 1
        left = self._left(outcome)
        if left - DIVE_MARGIN < seconds:
            raise _Stop("blocked", "effect_too_short", needed=seconds, left=left,
                        detail="La potion bue ne couvre pas le trajet, le travail, le retour et la marge.")

    @staticmethod
    def _left(outcome):
        """Secondes de respiration aquatique lues dans l'inventaire ; 0 si rien n'a été lu."""
        potion = outcome.data.get("potion") if isinstance(outcome.data, dict) else None
        effects = potion.get("effects") if isinstance(potion, dict) else None
        found = effects.get(WATER_BREATHING) if isinstance(effects, dict) else None
        return found if type(found) in (int, float) and math.isfinite(found) else 0

    def _raid(self, plan, targets):
        trip = self.trip
        trip.request = self.goal.entry, {**self._options(), "search": False}  # la sortie ramène à l'entrée
        column = plan.water[0], plan.water[2]
        outcome, swim = trip._propose("enter_water", {"to": list(column)})
        if outcome.status != "confirmed":
            self.phase = "approach"  # au sec d'abord (``Crossing.step``), puis tout est rejugé
            trip._missed("enter_water", outcome, swim)
            return
        trip.recentre(plan.water, self.goal.stand)
        outcome, swim = trip._propose("raid_monument", {
            "to": list(self.goal.stand), "targets": [list(at) for at, _ in targets],
            "blocks": [name for _, name in targets], "guardians": self.goal.guardians})
        self.trips += 1
        self._note(swim)
        if trip.cut:
            status = "uncertain" if outcome.status == "uncertain" else "blocked"
            raise _Stop(status, "effect_unverified" if status == "uncertain" else trip.cut, step="raid_monument",
                        code=trip.cut, engine_reason=outcome.reason)
        if trip.pending and not trip._settle():  # une relecture, sans aucune entrée ; rien n'est renvoyé
            raise _Stop("uncertain", "effect_unverified", step="raid_monument", code=outcome.code,
                        engine_reason=outcome.reason)
        said = str(outcome.reason or "").split(" : ")[0]  # refus avant le trajet : le motif précis est dans le texte
        self.ended = self._judge_end(swim.get("reason") or (said if said in MESSAGES else outcome.code)
                                     or "engine_refused")
        self.phase = "count"

    def _note(self, swim):
        """Ce que le compte rendu du trajet prouve, bloc par bloc et combat par combat."""
        work = swim.get("work") if isinstance(swim.get("work"), dict) else {}
        for entry in work.get("blocks", ()):
            if entry.get("status") == "broken":
                self.broken.add(tuple(entry["at"]))
            elif entry.get("status") == "uncertain":
                self.doubt.add(tuple(entry["at"]))
        self.fights += [dict(entry) for entry in work.get("fights", ())]

    def _judge_end(self, reason):
        """Fin du trajet ; après un combat, celle du combat si elle dit un danger."""
        if reason == RETREATED and self.fights and self.fights[-1].get("status") not in FOUGHT:
            return self.fights[-1].get("status")
        return reason

    def _count(self):
        """À terre : gain relu en inventaire, puis la suite."""
        self._reading()
        after = self.read(lambda: self.env.read_player("full"))
        self.gain = judge(self.stock, after, CollectDropsGoal(self.goal.stand)).gain
        wanted = Counter(item for at, _, item in self.goal.blocks if at in self.broken)
        produced = tuple({"item": item, "count": self.gain[item]} for item in sorted(wanted) if self.gain.get(item))
        missing = tuple({"item": item, "count": count - self.gain.get(item, 0)}
                        for item, count in sorted(wanted.items()) if self.gain.get(item, 0) < count)
        if self.doubt:
            raise _Stop("uncertain", UNPROVEN, produced=produced, missing=missing, detail=MESSAGES[UNPROVEN])
        if not self._remaining():
            if missing and self.ended == "visited" and not self.skimmed:
                self.phase, self.skimmed, self.lost = "skim", True, sum(one["count"] for one in missing)
                return
            if missing:
                raise _Stop("blocked", "gain_unproven", produced=produced, missing=missing,
                            detail=MESSAGES["gain_unproven"])
            raise _Stop("succeeded", "collected", produced=produced)
        if self.ended not in AGAIN or self.trips >= MAX_TRIPS:
            raise _Stop("blocked", self.ended if self.ended not in AGAIN else "too_many_trips", produced=produced,
                        missing=missing, detail=MESSAGES.get(self.ended, self.ended))
        self.phase = "approach"

    def _surface_seen(self, spot, level):
        """Colonne déjà jugée : rien à y regarder."""
        x, z = spot
        return (swimmable(self.env.terrain, self.env.fluids, spot, level)
                or any((cell := self.env.terrain.get((x, y, z))) is not None and cell.block is not None
                       for y in (level, level + 1)))

    def _bar(self):
        try:
            return self.read(lambda: self.env.read_player("hotbar"))
        except Uncertain as error:
            if getattr(error, "code", "") in INTERRUPTIONS or type(error).__name__ == "Stopped":
                raise
            return None

    def _caught(self, before):
        """La barre rapide montre un objet de plus qu'à terre, même non identifié : la passe a servi. L'inventaire en
        décide. Une pile non identifiée qui grossit ne se voit pas : la passe va alors à son terme."""
        bar = None if before is None else self._bar()
        return bar is not None and (
            any(old is None and new is not None for old, new in zip(before.slots[:9], bar.slots[:9], strict=True))
            or bool(judge(before, bar, CollectDropsGoal(self.goal.stand)).gain))

    def _skim(self):
        """Passe en surface au-dessus des blocs cassés, puis autour. Mesuré en jeu : un objet cassé sous l'eau sur deux
        environ part vers le haut avant d'être ramassable et flotte à moins de 3 blocs. L'eau refusée (toit, mur) est
        sautée ; un danger arrête le but ; ``_approach`` remet au sec et l'inventaire tranche."""
        self.phase = "approach"
        trip, goal = self.trip, self.goal
        trip.request = goal.entry, {**self._options(), "search": False}
        water = entry_water(self.env.terrain, self.env.fluids, goal.entry, goal.stand)
        if water is None:
            return
        columns = sorted({(at[0], at[2]) for at in self.broken})
        x, z = columns[len(columns) // 2]
        columns += [(x + dx, z + dz) for dx, dz in SKIM]
        # De la terre ferme, la surface du chantier : le trajet immergé ne l'a pas lue, et la nage refuse l'inconnu.
        position = self._reading().position
        spots = {(x + dx, z + dz) for dx in range(-2, 3) for dz in range(-2, 3) if 2 in (abs(dx), abs(dz))}
        spots |= {(x, z - 1)} | {(water[0] + round((x - water[0]) * n / 8), water[2] + round((z - water[2]) * n / 8))
                                 for n in range(9)}
        for aim in (lambda x, z: surface_sight(position, (x, 0, z), water[1]), lambda x, z: (x, water[1], z)):
            unseen = sorted((spot for spot in spots if not self._surface_seen(spot, water[1])),
                            key=lambda spot: math.atan2(spot[1] + 0.5 - position[2], spot[0] + 0.5 - position[0]))
            for start in range(0, len(unseen), MAX_SPOTS):
                self.act("scan_area", {"water": True, "targets": [
                    list(aim(*spot)) for spot in unseen[start:start + MAX_SPOTS]]})
        before = self._bar() if self.lost == 1 else None  # plusieurs objets : le tour entier
        outcome, swim = trip._propose("enter_water", {"to": [water[0], water[2]]})
        if outcome.status != "confirmed":
            trip._missed("enter_water", outcome, swim)
            return
        for column in columns:
            route = water_route(self.env.terrain, self.env.fluids, self._reading().position, column, water[1])
            for leg in route or ():
                outcome, swim = trip._propose("swim_segment", {"to": list(leg)})
                if outcome.status == "uncertain" or trip.cut or swim.get("reason") in SAFETY_REASONS:
                    trip._missed("swim_segment", outcome, swim)
                    return
                if self._caught(before):
                    return
                if outcome.status != "confirmed":
                    break


def run_monument_goal(env, goal, **options):
    """Déroule un but ``monument`` et rend son ``GoalReport`` : seule entrée tant qu'il n'est pas au catalogue."""
    try:
        run = MonumentRun(parse_monument_goal(goal, env.config), env, **options)
    except Uncertain as error:
        return GoalReport("blocked", "invalid_goal", evidence={"detail": str(error)})
    return run.run()


__all__ = ["MonumentGoal", "MonumentRun", "announce_monument", "parse_monument_goal", "run_monument_goal"]
