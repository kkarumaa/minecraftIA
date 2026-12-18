"""Exécuteur du but ``collect_drops`` (docs/monde-ramasser.md, lot R1) : machine à états déterministe, en simulation
seulement.

Un but ``{"kind": "collect_drops", "at": [x, y, z], "item"?, "quantity"?}`` s'approche de la position, **attend sans
entrée** que le jeu ramasse les objets, puis **prouve le gain par l'inventaire du joueur** lu avant et après par deux
lectures distinctes (``env.read_player``, port ``collect_drops.PlayerInventoryReader``). Même interface publique que
``GoalRun`` (``step``, ``run``, ``abort``, ``progress``, ``journal``, ``phase``, ``actions``, ``report``) : la
sous-mission asynchrone ne distingue pas les deux.

Garanties :

- une approche par ``route.next_move`` (critère d'arrivée : l'objet dans la boîte de ramassage) en pas bornés
  ``walk_segment`` et ``step_segment`` validés par le moteur (``env.propose``) ; **aucun** pas après l'arrivée, **jamais
  de renvoi** : un seul passage (R8) ;
- l'attente est ``env.wait`` (sans entrée) ; les lectures d'après sont espacées jusqu'à ``pickup_timeout`` ;
- **la preuve par l'inventaire se fait une seule fois, à la fin de la série** (décision du joueur, 2026-12-18) : la
  référence est l'inventaire connu au départ (``env.known_inventory()``, dernière lecture complète valide), sinon une
  seule lecture complète au début ; un but non final (``final`` faux) n'ouvre aucun menu et ne lit que la barre
  rapide (indice, jamais preuve) ; un gain partiel est ``succeeded`` avec le manque chiffré, un gain nul ``blocked`` ;
- un menu resté ouvert au départ n'est jamais fermé ici (``unexpected_screen``) ; un but bloqué ne ferme rien non plus.
"""

from __future__ import annotations

import math

from .approach import approach_column
from .collect_drops import (
    DROP_SPREAD,
    HOTBAR,
    OFFHAND,
    PICKUP_REACH_H,
    REFERENCE_MAX_AGE,
    CollectSettings,
    in_pickup_box,
    judge,
    pickup_column,
    predict_slots,
    room_for,
)
from .engine import WALK_ZONE_MARGIN, Stopped
from .goals import (
    ACTION_SECONDS,
    ANNOUNCE_OVERHEAD,
    MAX_STALLED_SEGMENTS,
    MIN_APPROACH_PROGRESS,
    GoalRun,
    _Stop,
)
from .route import next_move
from .stack_sizes import known_limit
from .state import Uncertain

MAX_APPROACH_STEPS = 8  # pas d'approche au plus (``walk_segment`` ou ``step_segment``)
MAX_AFTER_READS = 6  # lectures d'après au plus (barre, puis inventaire complet, puis reprises)
POLL_SLICE = 0.5  # s entre deux lectures d'après après la première attente
CAUSES = ("hole_or_water", "despawned", "picked_up_by_another_player", "inventory_full_meanwhile",
          "item_out_of_reach")


def _cells(reading):
    return {"source": reading.source, "read_cells": sum(1 for cell in reading.slots if cell is not False),
            "unread_cells": sum(1 for cell in reading.slots if cell is False), "selected": reading.selected}


def _counts(reading):
    total = {}
    for cell in reading.slots:
        if cell:
            total[cell[0]] = total.get(cell[0], 0) + cell[1]
    return dict(sorted(total.items()))


def _summary(reading):
    return {**_cells(reading), "counts": _counts(reading)}


def announce_collect(goal, settings=None):
    """Délai annoncé à la manageuse pour un but ``collect_drops`` (calculé par le code, **sans lecture du jeu**) :
    bornes des pas d'approche et des lectures d'inventaire (``ACTION_SECONDS`` chacun), attentes, plus
    ``ANNOUNCE_OVERHEAD``. Même forme que ``goals.announce_goal``."""
    settings = settings or CollectSettings()
    actions = MAX_APPROACH_STEPS + 1 + MAX_AFTER_READS  # approche, lecture d'avant, lectures d'après
    deadline = round(ANNOUNCE_OVERHEAD + ACTION_SECONDS * actions + settings.pickup_timeout, 1)
    return {"deadline_seconds": deadline, "next_poll_seconds": round(min(30.0, max(2.0, deadline / 8)), 1),
            "actions_bound": MAX_APPROACH_STEPS, "cook_seconds": 0.0}


class CollectRun(GoalRun):
    """Machine à états d'un but ``collect_drops``. Phases : ``start``, ``read_before``, ``approach``, ``wait``,
    ``read_after``. Chaque ``advance()`` fait **un seul pas borné** (une capacité, une lecture ou une attente sans
    entrée)."""

    def __init__(self, goal, env, *, settings=None, max_actions=80, max_seconds=1800.0, poll=1.0, **_ignored):
        super().__init__(goal, env, max_actions=max_actions, max_seconds=max_seconds, poll=poll)
        self.settings = settings or CollectSettings()
        self.before = None
        self.reference = False  # la lecture d'avant est la référence connue (aucun menu ouvert pour elle)
        self.hint = None
        self.after = None
        self.limit = None  # taille de pile connue de l'objet attendu
        self.approach_steps = 0
        self.waited = 0.0
        self.after_reads = 0
        self.after_source = None
        self.arrival = None  # position des pieds à l'arrivée
        self.verdict = None

    # -- compte rendu -----------------------------------------------------------------------------------

    def _evidence(self, **extra):
        evidence = {"before": None if self.before is None else _summary(self.before),
                    "after": None if self.after is None else _summary(self.after),
                    "reference": self.reference, "final": self.goal.final, "hotbar_hint": self.hint,
                    "waited_seconds": round(self.waited, 3), "drop_fate": "unknown", "possible_causes": [],
                    "gain": {}, "pickup_column": self.arrival, "drop_spread": DROP_SPREAD}
        if self.verdict is not None:
            evidence["gain"] = dict(self.verdict.gain)
            if self.verdict.other_gains:
                evidence["other_gains"] = dict(self.verdict.other_gains)
            if self.verdict.notes:
                evidence["notes"] = list(self.verdict.notes)
            evidence["unread_cells"] = self.verdict.unread_cells
        evidence.update(extra)
        return evidence

    def _learn_drop(self, stop):
        """Objet obtenu appris (QB3b) d'une preuve d'inventaire **finale et complète** : un gain prouvé apprend
        « obtenu » ; un gain nul n'apprend « rien » que sans ambiguïté (inventaire lu en entier avant et après, joueur
        arrivé dans la boîte de ramassage, attente de ``pickup_timeout`` écoulée, aucun autre gain) ; tout le reste
        (gain nul ambigu, preuve par la barre, but non final, lecture illisible) n'apprend rien. Le backend relie la
        position au (bloc, objet tenu) du cassage ; sans lui, rien n'est appris. Erreur de mémoire : ignorée."""
        learn = getattr(self.env, "learn_drop", None)
        verdict, before, after = self.verdict, self.before, self.after
        if not callable(learn) or verdict is None or before is None or after is None or not self.goal.final:
            return
        if before.source != "full" or after.source != "full" or stop.status not in ("succeeded", "blocked"):
            return
        gain = {item: count for item, count in verdict.gain.items() if count > 0}
        try:
            if gain:
                learn(self.goal.at, gain)
            elif (stop.reason == "drops_missing" and verdict.unread_cells == 0 and not verdict.other_gains
                    and before.offhand is not False and after.offhand is not False and self.arrival is not None
                    and self.waited >= self.settings.pickup_timeout - 1e-9):
                learn(self.goal.at, {}, nothing=True)
        except Uncertain:
            return

    def _close_on_block(self, stop, key="close_on_block", cancelled=False):
        """Aucune fermeture automatique de menu dans ce lot (R1) : le but ne l'a jamais ouvert lui-même."""
        return stop

    def abort(self, reason, status="blocked", *, close_menu=False, **evidence):
        return super().abort(reason, status, close_menu=False, **evidence)

    def _finish(self, stop):
        self._learn_drop(stop)
        for name, value in self._evidence().items():
            stop.evidence.setdefault(name, value)
        return super()._finish(stop)

    # -- phases -------------------------------------------------------------------------------------------

    def _start(self):
        goal, env = self.goal, self.env
        self.steps.append({"n": 0, "name": "goal", "kind": type(goal).__name__})
        if not callable(getattr(env, "read_player", None)):
            raise _Stop("blocked", "inventory_reader_unavailable",
                        detail="Ce backend ne lit pas l'inventaire du joueur (port PlayerInventoryReader).")
        observation = self.read(env.observe)
        reading = observation.reading
        if reading.screen != "jeu":
            raise _Stop("blocked", "unexpected_screen", screen=reading.screen, menu=getattr(observation, "menu_kind",
                                                                                           None))
        zone = getattr(self.env.config, "zone", None)
        if zone is not None and not zone.contains(tuple(value + 0.5 for value in self.goal.at), WALK_ZONE_MARGIN):
            raise _Stop("blocked", "out_of_zone", at=list(self.goal.at))
        self.phase = "read_before"

    def _reference(self):
        """Dernière lecture complète valide de l'inventaire (``env.known_inventory()``) : source ``full``, récente.
        ``None`` : aucune, la lecture complète de départ est alors faite (une seule pour la série)."""
        known = getattr(self.env, "known_inventory", None)
        reading = known() if callable(known) else None
        if reading is None or getattr(reading, "source", None) != "full":
            return None
        now = getattr(self.env, "now", None)
        if callable(now) and reading.at and not 0 <= now() - reading.at <= REFERENCE_MAX_AGE:
            return None
        return reading

    def _forget(self):
        """Une preuve par la barre (cases 9 à 35 non lues) rend la référence caduque : la prochaine série relira."""
        forget = getattr(self.env, "forget_inventory", None)
        if callable(forget):
            forget()

    def _read_before(self):
        goal, env = self.goal, self.env
        reference = self._reference()
        if reference is not None:
            self.before, self.reference = reference, True
        else:
            self.before = self.read(lambda: env.read_player("full"))
        self.steps.append({"n": self.actions, "name": "read_before", "source": self.before.source,
                           "reference": self.reference})
        if goal.item is not None:
            self.limit = self._stack_limit(goal.item)
        if not room_for(self.before, goal.item, goal.quantity, self.limit):
            raise _Stop("blocked", "inventory_full", free_slots=sum(1 for c in self.before.slots if c is None),
                        unread_cells=sum(1 for c in self.before.slots if c is False))
        observation = self.read(env.observe)
        reading = observation.reading
        if reading.screen != "jeu":
            raise _Stop("blocked", "unexpected_screen", screen=reading.screen,
                        menu=getattr(observation, "menu_kind", None))
        if reading.position is None:
            raise _Stop("blocked", "observation_unavailable", detail="Position illisible.")
        distance = math.hypot(reading.position[0] - (goal.at[0] + 0.5), reading.position[2] - (goal.at[2] + 0.5))
        if distance > self.settings.max_distance:
            raise _Stop("blocked", "too_far", distance=round(distance, 2), max_distance=self.settings.max_distance)
        self.phase = "approach"

    def _stack_limit(self, item):
        try:
            return known_limit(getattr(self.env, "stacks", None), item, self.env.version)
        except (Uncertain, AttributeError):
            return None

    def _approach(self):
        env, goal = self.env, self.goal
        observation = self.read(env.observe)
        reading = observation.reading
        if reading.screen != "jeu":
            raise _Stop("blocked", "unexpected_screen", screen=reading.screen,
                        menu=getattr(observation, "menu_kind", None))
        start = reading.position
        if start is None:
            raise _Stop("blocked", "observation_unavailable", detail="Position illisible.")
        if in_pickup_box(start, goal.at):
            self.arrival = pickup_column(start)
            self.phase = "wait"
            return
        if self.approach_steps >= MAX_APPROACH_STEPS:
            raise _Stop("blocked", "path_blocked", position_reached=list(start), approach_steps=self.approach_steps)
        if not _offered(env, "walk_offered"):
            raise _Stop("blocked", "not_in_position", needed="walk_segment",
                        detail="walk_segment n'est pas offert par le moteur.")
        terrain = getattr(env, "terrain", None)
        name = "walk_segment"
        try:
            if terrain is None:
                args = {"to": list(approach_column(start, goal.at, reach=PICKUP_REACH_H - 0.4))}
            else:
                zone = getattr(env.config, "zone", None)
                contains = None if zone is None else (lambda point: zone.contains(point, WALK_ZONE_MARGIN))
                name, to = next_move(terrain, start, goal.at, contains=contains, reach=PICKUP_REACH_H,
                                     steps=_offered(env, "step_offered"),
                                     arrive=lambda feet: in_pickup_box(feet, goal.at))
                args = {"to": to}
        except Uncertain as error:
            raise _Stop("blocked", "not_in_position", needed=name, detail=str(error)) from error
        self.approach_steps += 1
        try:
            self.act(name, args)
        except _Stop as stop:
            if stop.status == "blocked" and stop.reason not in ("stopped", "focus_lost"):
                raise _Stop("blocked", "not_in_position", needed=name, **stop.evidence) from stop
            raise
        after = self.read(env.observe).reading
        if after.screen != "jeu" or after.position is None:
            raise _Stop("blocked", "unexpected_screen", screen=after.screen)
        if in_pickup_box(after.position, goal.at):
            self.arrival = pickup_column(after.position)
            self.stalled = 0
            self.phase = "wait"
            return
        if math.hypot(after.position[0] - start[0], after.position[2] - start[2]) >= MIN_APPROACH_PROGRESS:
            self.stalled = 0
            return
        self.stalled += 1
        if terrain is None or self.stalled >= MAX_STALLED_SEGMENTS:
            raise _Stop("blocked", "path_blocked", position_reached=list(after.position))

    def _wait(self):
        """Attente **sans entrée** : ``pickup_delay`` avant la première lecture, ensuite des tranches courtes."""
        left = self.settings.pickup_timeout - self.waited
        seconds = self.settings.pickup_delay if self.after_reads == 0 else min(POLL_SLICE, left)
        seconds = max(0.0, seconds)
        self.waits += 1
        self.steps.append({"n": self.actions, "name": "wait", "seconds": round(seconds, 3)})
        self.env.wait(seconds)
        self.waited += seconds
        self.phase = "read_after"

    def _planned_source(self):
        """``hotbar`` si le rangement prévu met tout l'attendu dans la barre, sinon ``full``."""
        goal = self.goal
        if goal.item is None:
            return "full"
        slots = predict_slots(self.before, goal.item, goal.quantity or 1, self.limit)
        if slots is None or OFFHAND in slots or any(slot not in HOTBAR for slot in slots):
            return "full"
        return "hotbar"

    def _read_hint(self):
        """But non final : la barre rapide se lit sans menu et sans entrée, comme **indice** ; aucune preuve."""
        reading = None
        try:
            reading = self.read(lambda: self.env.read_player("hotbar"))
        except Uncertain as error:
            if isinstance(error, Stopped) or getattr(error, "code", "") in ("stopped", "focus_lost"):
                raise
        gain = {}
        if reading is not None:
            gain = judge(self.before, reading, self.goal).gain
            self.hint = {**_cells(reading), "gain": dict(gain)}
        raise _Stop("succeeded", "drops_pending_proof", proof="deferred", produced=(), hint_gain=dict(gain),
                    detail="Série en cours : le gain est prouvé par l'inventaire au dernier ramassage (final).")

    def _read_after(self):
        env = self.env
        if not self.goal.final:
            self._read_hint()
        if self.after_source is None:
            self.after_source = self._planned_source()
        source = self.after_source
        self.after_reads += 1
        try:
            self.after = self.read(lambda: env.read_player(source))
        except Uncertain as error:
            if isinstance(error, Stopped) or getattr(error, "code", "") in ("stopped", "focus_lost"):
                raise
            self.steps.append({"n": self.actions, "name": "read_after", "source": source, "code": getattr(
                error, "code", "") or "unreadable"})
            if source == "hotbar":
                self.after_source = "full"  # la barre est illisible : lecture complète à la prochaine reprise
                if self.after_reads < MAX_AFTER_READS:
                    return
            raise _Stop("uncertain", "inventory_unproven", source=source, detail=str(error),
                        code=getattr(error, "code", "")) from error
        self.steps.append({"n": self.actions, "name": "read_after", "source": self.after.source})
        verdict = self.verdict = judge(self.before, self.after, self.goal)
        if self.after.source != "full":
            self._forget()
        if verdict.status == "succeeded" and verdict.reason == "drops_collected":
            raise _Stop("succeeded", "drops_collected", produced=verdict.produced(self.goal), drop_fate="collected")
        if source == "hotbar":  # gain incomplet sur la barre : l'inventaire complet tranche, sans attendre
            self.after_source = "full"
            if self.after_reads < MAX_AFTER_READS:
                return
        if self.waited < self.settings.pickup_timeout - 1e-9 and self.after_reads < MAX_AFTER_READS:
            self.phase = "wait"
            return
        missing = () if self.goal.item is None else ({"item": self.goal.item, "count": verdict.missing},)
        causes = list(CAUSES) + (["unread_cells"] if verdict.unread_cells else [])
        # Gain partiel : ``succeeded`` avec le manque chiffré (décision du joueur, 2026-12-18) ; gain nul : ``blocked``.
        raise _Stop(verdict.status, verdict.reason, missing=missing, produced=verdict.produced(self.goal),
                    missing_count=verdict.missing, possible_causes=causes)


def _offered(env, name):
    offered = getattr(env, name, None)
    return bool(offered is not None and offered())


__all__ = ["CollectRun", "announce_collect"]
