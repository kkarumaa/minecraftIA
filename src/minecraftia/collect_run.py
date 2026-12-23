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
    in_column,
    in_pickup_box,
    judge,
    pickup_column,
    predict_slots,
    room_for,
    search_columns,
)
from .engine import MAX_SCAN_CELLS, WALK_ZONE_MARGIN, Stopped
from .goals import (
    ACTION_SECONDS,
    ANNOUNCE_OVERHEAD,
    MAX_STALLED_SEGMENTS,
    MIN_APPROACH_PROGRESS,
    GoalRun,
    _Stop,
)
from .relief import close_by, standing_place
from .stack_sizes import known_limit
from .state import Uncertain

MAX_APPROACH_STEPS = 8  # pas d'approche au plus (``walk_segment`` ou ``step_segment``)
MAX_AFTER_READS = 6  # lectures d'après au plus (barre, puis inventaire complet, puis reprises)
MAX_AREA_LOOKS = 2  # balayages du sol au plus sous les chutes d'un arbre, terrain inégal
MAX_SEARCH_TARGET_MOVES = 3  # déplacements au plus vers une même colonne voisine avant de l'abandonner
QUICK_DELAY = 0.6  # s après la dernière chute : 10 ticks avant qu'un objet soit ramassable, et un peu de marge
HOTBAR_SLICE = 0.15  # s entre deux lectures de la barre rapide quand elle peut conclure seule
MIN_PICKUP_SETTLE = 0.10  # s (2 ticks) d'attente au moins après l'arrivée, même si ``pickup_delay`` est déjà écoulé
POLL_SLICE = 0.5  # s entre deux lectures d'après après la première attente
CAUSES = ("hole_or_water", "despawned", "picked_up_by_another_player", "inventory_full_meanwhile",
          "item_out_of_reach")
SEARCH_CAUSE = "item_rolled_beyond_search"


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
    search = settings.search_moves
    if search:
        actions += 1  # la lecture complète finale de preuve après la recherche
    deadline = round(ANNOUNCE_OVERHEAD + ACTION_SECONDS * actions + settings.pickup_timeout
                     + (settings.search_seconds if search else 0.0), 1)
    return {"deadline_seconds": deadline, "next_poll_seconds": round(min(30.0, max(2.0, deadline / 8)), 1),
            "actions_bound": MAX_APPROACH_STEPS + search, "cook_seconds": 0.0}


class CollectRun(GoalRun):
    """Machine à états d'un but ``collect_drops``. Phases : ``start``, ``read_before``, ``approach``, ``wait``,
    ``read_after``. Chaque ``advance()`` fait **un seul pas borné** (une capacité, une lecture ou une attente sans
    entrée).

    Essai 10.97 : quand la colonne du bloc d'origine est prouvée sûre par la carte (``terrain.classify`` « walkable »,
    donc bloc cassé lu vide, sol plein dessous), l'arrivée est **dans cette colonne** (``column``). Un but final sans
    gain après la première attente cherche ensuite, de façon bornée (``search_moves`` déplacements,
    ``search_seconds``), dans les colonnes voisines sûres, avec au plus un indice par la barre rapide entre deux pas
    (jamais de menu) ; la lecture complète de preuve n'a lieu qu'à la fin. Phases en plus : ``search``."""

    def __init__(self, goal, env, *, settings=None, max_actions=80, max_seconds=1800.0, poll=1.0, **_ignored):
        super().__init__(goal, env, max_actions=max_actions, max_seconds=max_seconds, poll=poll)
        self.settings = settings or CollectSettings()
        self.expected = None  # ``(objet, nombre)`` attendu d'une série : un gain moindre lance la recherche
        self.loot, self.since = None, None  # arbre : carte des chutes (``LootPlan``) ; heure de la dernière chute
        self.ground = None  # arbre : ``GroundLooks``, regards vers le sol quand un trajet est refusé (pente)
        self.area_looks = 0  # balayages du sol sous les chutes
        self.hotbar_proof = False  # arbre : la barre seule conclut si elle montre tout le compte attendu
        self.veiled = False  # la barre montre une case remplie depuis le départ, mais illisible
        self.unveiled = False  # l'inventaire a été ouvert pour elle : une seule fois par but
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
        self.column = None  # None : pas encore évalué ; vrai : arrivée dans la colonne du bloc d'origine
        self.search_done = False  # la recherche est finie : la prochaine lecture est la preuve finale
        self.search_started = None  # horloge au début de la recherche
        self.search_moves = 0
        self.searched = []  # colonnes visitées : {"column": [x, z], "reached": bool}
        self.search_state = None  # raison de fin de recherche
        self._target = None
        self._target_moves = 0
        self.started_clock = None  # horloge au début du but

    # -- compte rendu -----------------------------------------------------------------------------------

    def _evidence(self, **extra):
        evidence = {"before": None if self.before is None else _summary(self.before),
                    "after": None if self.after is None else _summary(self.after),
                    "reference": self.reference, "final": self.goal.final, "hotbar_hint": self.hint,
                    "waited_seconds": round(self.waited, 3), "drop_fate": "unknown", "possible_causes": [],
                    "gain": {}, "pickup_column": self.arrival, "drop_spread": DROP_SPREAD,
                    "column_mode": bool(self.column)}
        if self.searched or self.search_state is not None:
            evidence["searched_columns"] = [dict(entry) for entry in self.searched]
            evidence["search"] = {"moves": self.search_moves, "max_moves": self.settings.search_moves,
                                  "max_seconds": self.settings.search_seconds, "ended": self.search_state}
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
                    and self._search_complete() and self.waited >= self.settings.pickup_timeout - 1e-9):
                learn(self.goal.at, {}, nothing=True)
        except Uncertain:
            return

    def _search_complete(self):
        """Rien n'a été cherché hors de la colonne, ou les 8 colonnes voisines ont toutes été visitées : sinon un objet
        roulé plus loin rendrait « rien obtenu » faux."""
        if self.search_state is None and not self.searched:
            return True
        return len(self.searched) == 8 and all(entry["reached"] for entry in self.searched)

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
        self.started_clock = self._clock()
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
        self._gain_in_hotbar()  # tout est peut-être déjà ramassé : aucun déplacement
        self.phase = "approach"

    def _stack_limit(self, item):
        try:
            return known_limit(getattr(self.env, "stacks", None), item, self.env.version)
        except (Uncertain, AttributeError):
            return None

    def _column_safe(self):
        """Le bloc d'origine est-il **prouvé vide** (cassage confirmé ou lecture) et sa colonne ni obstruée ni sans sol
        connu (``classify`` ni « blocked » ni « hole »), dans la zone ? Un sol ou une tête non observés (``unknown``)
        sont admis : la marche se fait alors accroupie (``walk_segment``, retenue au bord) et refuse un trou ou un
        obstacle connus. Bloc inconnu ou plein, trou, eau : non, et le comportement d'avant reste."""
        terrain = getattr(self.env, "terrain", None)
        if terrain is None:
            return False
        try:
            cell = terrain.get(self.goal.at)
            return (cell is not None and cell.state == "empty" and cell.contradictions == 0
                    and terrain.classify(self.goal.at) not in ("blocked", "hole") and self._in_zone(self.goal.at))
        except (Uncertain, AttributeError, TypeError):
            return False

    def _in_zone(self, block):
        zone = getattr(self.env.config, "zone", None)
        return zone is None or zone.contains(tuple(value + 0.5 for value in block), WALK_ZONE_MARGIN)

    def _arrived(self, feet):
        return in_column(feet, self.goal.at) if self.column else in_pickup_box(feet, self.goal.at)

    def _approach(self):
        env, goal = self.env, self.goal
        if self.column is None:
            self.column = self._column_safe()
        observation = self.read(env.observe)
        reading = observation.reading
        if reading.screen != "jeu":
            raise _Stop("blocked", "unexpected_screen", screen=reading.screen,
                        menu=getattr(observation, "menu_kind", None))
        start = reading.position
        if start is None:
            raise _Stop("blocked", "observation_unavailable", detail="Position illisible.")
        mapped = self.loot is not None and self.settings.search_moves > 0
        if mapped:  # arbre : la carte des chutes choisit où aller, sans repasser par le pied du tronc
            self.column = True
        if mapped or self._arrived(start):
            self.arrival = pickup_column(start)
            self.phase = "wait"
            return
        if self.approach_steps >= MAX_APPROACH_STEPS:
            if self.column and in_pickup_box(start, goal.at):  # colonne non atteinte mais dans la boîte : comme avant
                self.arrival = pickup_column(start)
                self.phase = "wait"
                return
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
                move = self.trip.next(start, goal.at, contains=contains, reach=PICKUP_REACH_H,
                                      steps=_offered(env, "step_offered"), arrive=self._arrived)
                if move is None:  # regard ou pas dans l'eau : la position est relue au tour suivant
                    return
                name, to = move
                args = {"to": to}
        except Uncertain as error:
            if self._look_down(start, goal.at):
                return
            if self.column and in_pickup_box(start, goal.at):  # déjà dans la boîte : la colonne n'est qu'un mieux
                self.arrival = pickup_column(start)
                self.phase = "wait"
                return
            raise _Stop("blocked", "not_in_position", needed=name, detail=str(error)) from error
        self.approach_steps += 1
        try:
            self.act(name, args)
        except _Stop as stop:
            if stop.status == "blocked" and stop.reason not in ("stopped", "focus_lost"):
                if self.ground is not None and self._look_down(self.read(env.observe).reading.position, goal.at):
                    return
                raise _Stop("blocked", "not_in_position", needed=name, **stop.evidence) from stop
            raise
        after = self.read(env.observe).reading
        if after.screen != "jeu" or after.position is None:
            raise _Stop("blocked", "unexpected_screen", screen=after.screen)
        if self._arrived(after.position):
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
        left, again = self.settings.pickup_timeout - self.waited, False
        if self.after_reads == 0:
            self._gain_in_hotbar()
            # Le délai de ramassage court depuis la chute des objets, tombés avant le début du but : la marche compte.
            # Une lecture trop tôt ne conclut rien (gain incomplet : on attend et on relit jusqu'à ``pickup_timeout``).
            delay = self.settings.pickup_delay
            since = self.started_clock if self.since is None else self.since
            spent = 0.0 if since is None else max(0.0, self._clock() - since)
            if self._quick_series():
                delay = min(delay, QUICK_DELAY)  # la barre se relit : seul le délai de ramassage du jeu compte
            seconds = max(min(MIN_PICKUP_SETTLE, delay), delay - spent)
            if self._quick_series() and self.waited < delay and spent < delay:
                # La barre se relit sans menu : tranches courtes, jusqu'au délai du jeu **depuis la dernière chute** (le
                # temps des lectures compte).
                seconds = min(seconds, HOTBAR_SLICE)
                again = True
        else:
            seconds = min(POLL_SLICE, left)
        seconds = max(0.0, seconds)
        self.waits += 1
        self.steps.append({"n": self.actions, "name": "wait", "seconds": round(seconds, 3)})
        self.env.wait(seconds)
        self.waited += seconds
        self.phase = "wait" if again else "read_after"
        if self._quick_series() and not again and self.column and self.arrival is not None \
                and self.hint is not None and self.settings.search_moves > 0 and self.after_reads == 0:
            # La barre montre ce qui manque : le chercher, le menu ne tranche qu'à la fin.
            self.phase = "read_after" if self._unveil() else "search"

    def _gain_in_hotbar(self):
        """Butin attendu connu (arbre, ``expected`` et ``hotbar_proof``) : la barre rapide, lue sans menu ni
        attente, conclut seulement si elle montre **tout** le compte ; sinon rien n'est conclu et le
        parcours habituel suit."""
        if self._quick_series() and not self.search_done:
            self._hint(complete=True)

    def _unveil(self):
        """Vrai, une seule fois, si les objets sont peut-être déjà là : une case vide au départ (ou qui portait l'objet
        attendu) est occupée mais illisible. Cas d'un objet jamais vu, dont le dessin s'apprend dans l'inventaire ouvert
        (essai du 2026-12-19 : 10 à 24 s à chercher des bûches déjà ramassées). L'inventaire complet tranche alors
        avant toute marche."""
        if not self.veiled or self.unveiled or not self._quick_series():
            return False
        self.unveiled, self.after_source = True, "full"
        return True

    def _quick_series(self):
        """Butin attendu connu et prouvable par la barre rapide (arbre) : ni attente fixe ni menu entre deux pas."""
        return self.hotbar_proof and self.expected is not None and self.goal.final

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
        if source == "full" and self.after_reads == 0 and not self.unveiled:
            self._gain_in_hotbar()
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
        short = self._short(verdict)
        if short and (self.search_done or source != "hotbar" and not self._search_possible(verdict)):
            raise _Stop("succeeded", "drops_partial", produced=verdict.produced(self.goal), drop_fate="collected",
                        missing_count=short)
        if not short and verdict.status == "succeeded" and verdict.reason == "drops_collected":
            raise _Stop("succeeded", "drops_collected", produced=verdict.produced(self.goal), drop_fate="collected")
        if self.search_done:  # preuve finale après la recherche : la dernière lecture tranche, sans autre attente
            self._missing(verdict, searched=True)
        if source == "hotbar":  # gain incomplet sur la barre : l'inventaire complet tranche, sans attendre
            self.after_source = "full"
            if self.after_reads < MAX_AFTER_READS:
                return
        if self._search_possible(verdict):
            self.phase = "search"
            return
        if self.waited < self.settings.pickup_timeout - 1e-9 and self.after_reads < MAX_AFTER_READS:
            self.phase = "wait"
            return
        self._missing(verdict)

    def _missing(self, verdict, searched=False):
        missing = () if self.goal.item is None else ({"item": self.goal.item, "count": verdict.missing},)
        causes = list(CAUSES) + (["unread_cells"] if verdict.unread_cells else [])
        if searched and self.searched:
            causes.insert(0, SEARCH_CAUSE)
        # Gain partiel : ``succeeded`` avec le manque chiffré (décision du joueur, 2026-12-18) ; gain nul : ``blocked``.
        raise _Stop(verdict.status, verdict.reason, missing=missing, produced=verdict.produced(self.goal),
                    missing_count=verdict.missing, possible_causes=causes)

    # -- recherche bornée (essai 10.97) -----------------------------------------------------------------------

    def _short(self, verdict):
        """Nombre d'objets manquants d'après ``expected`` quand le gain est prouvé mais incomplet, sinon 0."""
        item, count = self.expected or (None, 0)
        got = verdict.gain.get(item, 0)
        return max(0, count - got) if got else 0

    def _search_possible(self, verdict):
        """Recherche des colonnes voisines : but final, colonne d'origine sûre, **aucun gain** (un gain partiel garde
        l'attente d'avant), réglage non nul."""
        return bool(self.column and self.goal.final and self.settings.search_moves > 0 and not self.search_done
                    and self.arrival is not None and (self._short(verdict) or verdict.reason == "drops_missing"
                                                      and not any(verdict.gain.values())))

    def _clock(self):
        now = getattr(self.env, "now", None)
        return now() if callable(now) else 0.0

    def _candidates(self, feet):
        """Colonnes voisines non visitées ni « blocked » ni « hole » sur la carte (donc « walkable » ou « unknown » : la
        marche s'y fait accroupie), à la hauteur du bloc et dans la zone de la session, la plus proche d'abord,
        à égalité l'ordre fixe de ``search_columns``."""
        at, terrain = self.goal.at, self.env.terrain
        seen = {tuple(entry["column"]) for entry in self.searched}
        if self.loot is not None:
            got = max(0 if found is None else found.get(self.expected[0], 0) for found in (
                None if self.hint is None else self.hint["gain"], None if self.verdict is None else self.verdict.gain))
            found = self.loot.next(feet, self.expected[1] - got, lambda column: (
                column not in seen
                and terrain.classify(self._block_of(column)) not in ("blocked", "hole", "hazard")
                and self._in_zone((column[0], at[1], column[1]))))
            return [] if found is None else [found]
        ordered = []
        for rank, (x, z) in enumerate(search_columns(at)):
            if (x, z) in seen:
                continue
            block = (x, at[1], z)
            if terrain.classify(block) in ("blocked", "hole") or not self._in_zone(block):
                continue
            ordered.append((math.hypot(feet[0] - (x + 0.5), feet[2] - (z + 0.5)), rank, [x, z]))
        return [column for _, _, column in sorted(ordered)]

    def _end_search(self, why):
        self.search_state = why
        self.search_done = True
        self.after_source = "full"  # la preuve de fin : l'inventaire complet, une seule fois
        self.phase = "read_after"

    def _search(self):
        """Un pas de recherche : attente restante à la première entrée, puis un déplacement borné vers la colonne
        voisine la plus proche, relu, avec au plus l'indice de la barre rapide (jamais de menu)."""
        env = self.env
        self._check_stop()
        if self.search_started is None:
            self.search_started = self._clock()
            self.search_state = "running"
            left = 0.0 if self._quick_series() else self.settings.pickup_timeout - self.waited
            if left > 1e-9:  # fin de la première attente, sans lecture
                self.steps.append({"n": self.actions, "name": "wait", "seconds": round(left, 3)})
                self.waits += 1
                env.wait(left)
                self.waited += left
        observation = self.read(env.observe)
        reading = observation.reading
        if reading.screen != "jeu":
            raise _Stop("blocked", "unexpected_screen", screen=reading.screen,
                        menu=getattr(observation, "menu_kind", None))
        if reading.position is None:
            raise _Stop("blocked", "observation_unavailable", detail="Position illisible.")
        feet = reading.position
        if self._look_around(feet):
            return
        if self.loot is not None:
            self.loot.visit((feet[0], feet[2]), feet[1])
        if self._target is not None and in_column(feet, self._block_of(self._target)):
            self.searched.append({"column": list(self._target), "reached": True})
            self._target, self._target_moves = None, 0
            if self._hint():
                return self._end_search("gain_hint")
            if self._unveil():
                self.phase = "read_after"
                return
        if self.search_moves >= self.settings.search_moves:
            return self._end_search("moves_exhausted")
        if self._clock() - self.search_started >= self.settings.search_seconds:
            return self._end_search("time_exhausted")
        if self._target is None:
            candidates = self._candidates(feet)
            if not candidates:
                return self._end_search("no_safe_column")
            self._target, self._target_moves = candidates[0], 0
        if not _offered(env, "walk_offered"):
            return self._end_search("walk_unavailable")
        target = self._target
        if self._target_moves >= MAX_SEARCH_TARGET_MOVES:
            self.searched.append({"column": list(target), "reached": False})
            self._target, self._target_moves = None, 0
            return
        goal_block = self._block_of(target)
        zone = getattr(env.config, "zone", None)
        contains = None if zone is None else (lambda point: zone.contains(point, WALK_ZONE_MARGIN))
        if self.ground is not None:
            contains = close_by(feet, goal_block, contains)
        try:
            move = self.trip.next(feet, goal_block, contains=contains, reach=0.0,
                                  steps=_offered(env, "step_offered"),
                                  arrive=lambda point: in_column(point, goal_block))
            if move is None:  # regard ou entrée dans l'eau : la recherche reprend au tour suivant
                return
            name, to = move
        except Uncertain:  # aucun itinéraire sûr vers cette colonne : la suivante
            if self._look_down(feet, goal_block):
                return
            self.searched.append({"column": list(target), "reached": False})
            self._target, self._target_moves = None, 0
            return
        if self.ground is None or self._target_moves == 0:  # pente : les marches vers une place ne comptent qu'une fois
            self.search_moves += 1
        self._target_moves += 1
        try:
            self.act(name, {"to": to})
        except _Stop as stop:
            if stop.status == "blocked" and stop.reason not in ("stopped", "focus_lost"):
                if self.ground is not None and self._look_down(self.read(env.observe).reading.position, goal_block):
                    return
                # Déplacement refusé ou obstacle : cette colonne est finie, la recherche passe à la suivante.
                self.searched.append({"column": list(target), "reached": False, "refused": stop.reason})
                self._target, self._target_moves = None, 0
                return
            raise

    def _block_of(self, column):
        """Case où se tenir dans la colonne ; arbre : à la hauteur connue du sol (pente), sinon celle du but."""
        block = (column[0], self.goal.at[1], column[1])
        return block if self.ground is None else standing_place(self.env.terrain, *column, block[1]) or block

    def _look_around(self, feet):
        """Arbre, terrain inégal : connaître le sol sous les chutes avant d'y marcher. Un objet au fond d'un creux ne se
        prend pas du bord ; sans cela la place serait crue visitée. Rien sur un sol plat."""
        if (self.loot is None or self.ground is None or self.area_looks >= MAX_AREA_LOOKS
                or not _offered(self.env, "scan_offered")):
            return False
        places = self.loot.places()
        if not self.ground.uneven(self.env.terrain, places, self.goal.at[1]):
            return False
        cells = self.ground.around(self.env.terrain, feet, places)
        if not cells:
            return False
        self.area_looks += 1
        try:
            self.act("scan_area", {"targets": [list(cell) for cell in cells]})
        except _Stop as stop:
            if stop.status == "blocked" and stop.reason not in ("stopped", "focus_lost"):
                return False
            raise
        return True

    def _look_down(self, feet, place):
        """Arbre, trajet refusé : regarde le sol inconnu jusqu'à ``place`` ; vrai si le trajet est à réessayer."""
        if self.ground is None or feet is None or not _offered(self.env, "scan_offered"):
            return False
        cells = self.ground.cells(self.env.terrain, feet, place)
        if cells and self.loot is not None:  # tout l'endroit des chutes dans le même balayage
            around = self.ground.around(self.env.terrain, feet, self.loot.places())
            cells = list(dict.fromkeys([*cells, *around]))[:MAX_SCAN_CELLS]
        if not cells:
            return False
        try:
            self.act("scan_area", {"targets": [list(cell) for cell in cells]})
        except _Stop as stop:
            if stop.status == "blocked" and stop.reason not in ("stopped", "focus_lost"):
                return False
            raise
        return True

    def _hint(self, complete=False):
        """Indice bon marché entre deux pas : la barre rapide, **seulement** si le rangement prévu y met l'objet ; sans
        menu. Un gain complet est une preuve comme les lectures d'après (arrêt ``drops_collected``) ; un gain partiel
        arrête la recherche (la lecture complète finale tranche). Rien (``False``) sinon. ``complete`` : ne conclure que
        si le compte attendu y est en entier."""
        if self.expected is None and self._planned_source() != "hotbar":
            return False
        try:
            reading = self.read(lambda: self.env.read_player("hotbar"))
        except Uncertain as error:
            if isinstance(error, Stopped) or getattr(error, "code", "") in ("stopped", "focus_lost"):
                raise
            return False
        verdict = judge(self.before, reading, self.goal)
        self.hint = {**_cells(reading), "gain": dict(verdict.gain)}
        self.veiled = any(new is False and (old is None or old and self.expected and old[0] == self.expected[0])
                          for old, new in zip(self.before.slots, reading.slots[:len(HOTBAR)], strict=False))
        if complete and verdict.gain.get(self.expected[0], 0) < self.expected[1]:
            return False
        if self._short(verdict):
            return False  # il en manque encore : la recherche continue
        if verdict.reason == "drops_collected":
            self.after, self.verdict = reading, verdict
            self._forget()
            self.search_state = "found"
            raise _Stop("succeeded", "drops_collected", produced=verdict.produced(self.goal), drop_fate="collected")
        return any(verdict.gain.values())


def _offered(env, name):
    offered = getattr(env, name, None)
    return bool(offered is not None and offered())


__all__ = ["CollectRun", "announce_collect"]
