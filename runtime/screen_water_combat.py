"""Combat dans l'eau au backend écran : ``fight_entity`` pour un joueur lu dans une eau vue (SUB-03, tâche D2,
docs/eau-et-bateaux.md). Les décisions sont dans ``minecraftia.combat`` et ``minecraftia.water_combat``.

``ScreenWaterFighter`` reprend de la nage les maintiens gardés, la remontée bornée et la sortie par une berge. Le saut
est tenu pendant tout le combat : le joueur remonte, puis garde la tête hors de l'eau. Il n'avance jamais vers la cible.

- Un coup est un maintien ``key.jump`` + ``key.attack``, commencé seulement si la lecture complète qui le précède,
  encore récente, montre la cible. ``key.attack`` est relâchée aussitôt, le saut reste tenu pendant la recharge.
- Toute fin ordinaire ressort la tête ; santé basse ou coup reçu d'une cible non montrée : fuite vers une berge connue.
- Arrêt d'urgence, focus perdu : tout est relâché, **aucune** entrée ne suit, ``in_water`` le signale. Erreur imprévue :
  remontée bornée, comme pour la nage.
"""

import math
from dataclasses import replace

from runtime.screen_fire import aboard
from runtime.screen_swim import JUMP, ScreenSwimmer, run_swim

from minecraftia.air_watch import FULL_AIR
from minecraftia.combat import (
    CHASE_LOOKS,
    FightMachine,
    chase_centre,
    chase_look,
    choose_weapon,
    fight_limits,
    hit_interval,
    reacquire_plan,
)
from minecraftia.engine import Stopped
from minecraftia.screen_input import InputRefused, plan_hotbar_select, plan_smooth_look, resolve_binding
from minecraftia.state import FocusLost, Uncertain
from minecraftia.survival import (
    ATTACK_PRESS_SECONDS,
    DEFAULT_SURVIVAL,
    GAME_VIEW,
    SurvivalLimits,
    SurvivalRefused,
    check_attack,
    points,
    vitals_of,
)
from minecraftia.swim import HEAD_OUT, SURFACE, SwimRefused, exit_banks, head_out, locate, surface_level
from minecraftia.water_combat import (
    BREATHE,
    DEFAULT_WATER_FIGHT,
    FIGHT,
    FLEE_AGAIN,
    HOLD,
    FightWatch,
    FleeWatch,
    WaterFightResult,
    entity_refusal,
    escape_goal,
)

ATTACK, LABEL = "attack", "fight_entity"
HOLD_MARGIN = 5.0  # s ajoutées à la durée du combat pour l'échéance d'un maintien : ``FightMachine`` finit avant


class FightPort:
    """Lectures complètes du combat, faites par ``ScreenControl`` comme à terre."""

    def __init__(self, control, *, keep_weapon=False):
        self.control, self.keep_weapon = control, keep_weapon

    def read(self, not_before):
        """Lecture complète neuve, ou ``None`` si elle est illisible. Arrêt d'urgence et focus perdu remontent."""
        try:
            return self.control.observer.observe_report(not_before=not_before)
        except (Stopped, FocusLost):
            raise
        except Uncertain:
            return None

    def sight(self, read):
        return self.control._fight_sight(read)

    def held(self, read):
        """``(objet tenu lu ?, objet)``."""
        hand = getattr(getattr(read, "hotbar", None), "main_hand", None)
        known = hand is not None and hand.ok
        return known, hand.value if known else None

    def weapon(self, read):
        """``(compte rendu, case)`` : meilleure arme de la barre rapide et sa case (0 à 8), ``None`` si l'objet tenu est
        gardé. Le raccourci de la case est vérifié ici, avant toute touche."""
        known, held = self.held(read)
        cells = getattr(getattr(read, "hotbar", None), "slots", ())
        slots = [(slot.index, slot.item.value) for slot in cells if slot.item.ok and slot.item.value is not None]
        choice = choose_weapon(held_known=known, held=held, items=[item for _, item in slots] if cells else None,
                               tags=self.control._tags(), enabled=not self.keep_weapon)
        report = {**choice.to_dict(), "changed": False}
        if choice.status != "change":
            return report, None
        slot = next(index for index, item in slots if item == choice.item)
        try:
            plan_hotbar_select(self.control.observer.profile, slot)
        except InputRefused as refusal:
            return {**report, "status": "keep", "reason": f"hold_refused:{refusal.code}"}, None
        return report, slot

    def interval(self, held):
        imposed = self.control.fight_interval
        return hit_interval(held, self.control._tags()) if imposed is None else imposed


class ScreenWaterFighter(ScreenSwimmer):
    """Un combat. ``port`` : ``FightPort`` ; ``bounds`` : ``combat.FightLimits`` ; ``survival`` : seuils de session."""

    bob = 0.9  # blocs : balancement d'un nageur, saut tenu (mesuré : 0,7 à 0,8)

    def __init__(self, *args, port, entity, bounds, survival=DEFAULT_SURVIVAL, water=DEFAULT_WATER_FIGHT, **options):
        super().__init__(*args, **options)
        self.port, self.entity, self.bounds, self.survival, self.water = port, entity, bounds, survival, water
        self.machine = self.watch = self.search = self.weapon = self.expected = self.escape = None
        self.proofs, self.floor, self.sight_at, self.interval = 0, 0.0, -math.inf, 0.0
        self.flee_until = self.marked = None  # ``marked`` : place et regard de la dernière lecture montrant la cible

    def result(self):
        """``WaterFightResult``. Combat interrompu ou fin non prouvée : ``uncertain``, avec son motif."""
        status, reason = self.machine.status, self.machine.reason
        if self.status != "fought":
            status, reason = "uncertain", self.reason or status
        found = self.machine.result(seconds=self.clock() - self.machine.started_at, weapon=self.weapon, status=status,
                                    reason=reason)
        return WaterFightResult(**vars(found), in_water=self.in_water, head_out=self.head_out,
                                breaths=self.watch.breaths, escape=self.escape)

    def fight(self, hint=None):
        """Mène le combat jusqu'à son arrêt, puis ressort la tête et, s'il est abandonné, gagne l'issue connue."""
        self._begin(hint)
        now = self.clock()
        self.machine = FightMachine(self.entity, now, self.bounds, self.survival)
        self.watch = FightWatch(now, self.level, zone_ok=self.zone_ok, min_health=self.min_health, limits=self.limits,
                                water=self.water)
        press = None
        while self.machine.status is None:
            press = self._round(press)
        self._retreat(self.machine.status)
        self.status, self.reason = "uncertain" if self.final is None else "fought", self.machine.status
        return self

    # -- combat ------------------------------------------------------------------------------------------------------

    def _round(self, press):
        """Un maintien du saut, commencé par l'appui court ``press`` (``attack``, ``hotbar.N`` ou rien) ; rend l'appui
        qui ouvre le suivant. Un coup dont la lecture a vieilli n'est pas porté."""
        if press == ATTACK and self.clock() - self.sight_at > self.water.sight_age:
            press = None
        held = JUMP if press is None else JUMP | {press}
        state = {"since": None, "next": None}

        def step(reading, now):
            if state["since"] is None:
                state["since"] = now
                if press == ATTACK:
                    self.machine.hit()
            verdict = self._judge(reading, now)
            if self.machine.status is not None:
                return None
            since = now - state["since"]
            if press is not None and since < ATTACK_PRESS_SECONDS:
                self.floor = now
                return held
            if press == ATTACK and since < self.interval:
                return JUMP
            if verdict != FIGHT:
                if verdict == BREATHE:
                    self.search = None  # le regard repart de la direction lue après la remontée
                return JUMP
            state["next"] = self._seek(reading)
            return JUMP if self.machine.status is None and state["next"] is None else None

        try:
            self._hold(("jump",) if press is None else ("jump", press), step, self.bounds.max_seconds + HOLD_MARGIN,
                       LABEL)
        except InputRefused as error:
            if press == ATTACK and state["since"] is None and getattr(error, "completed", 0) == 2:
                self.machine.hit()  # appui parti, maintien coupé avant la première lecture : coup compté
            raise
        return state["next"]

    def _judge(self, reading, now):
        """Gardes de la lecture ; un motif d'arrêt, ou la durée épuisée, arrête la machine."""
        machine, verdict = self.machine, self.watch.step(reading, now)
        if reading.health is not None:
            machine.health_before = reading.health if machine.health_before is None else machine.health_before
            machine.health_after = reading.health
        if verdict not in (FIGHT, HOLD, BREATHE):
            machine.stop(verdict)
        elif now - machine.started_at >= self.bounds.max_seconds:
            machine.stop("max_seconds")
        return verdict

    def _seek(self, reading):
        """Lecture complète, puis décision. Rend l'appui à faire : ``attack`` seulement si cette lecture montre la
        cible ; ``None`` : relire, chercher du regard, ou arrêt."""
        machine, search = self.machine, self.search
        if search is not None and not self._look(reading, search):
            return None
        read = self._full()
        sight, now = self.port.sight(read), self.clock()
        self.watch.aimed = sight.target_known and sight.target_entity == machine.entity
        if self.watch.aimed and reading.pitch is not None:
            self.marked = reading.position, reading.yaw, reading.pitch
        if search is not None:
            verdict = machine.seen(sight, now, aligned=search["aligned"])
            if verdict == "stop":
                return None
            if verdict != "found":
                search["verdicts"].append(verdict)
                search["plan"].pop(0)
                search["turns"] = 0
                if not search["plan"]:
                    machine.search_end(search["verdicts"])
                return None
            self.search = None
        decision = machine.decide(sight, now)
        if decision == "reacquire":
            if reading.pitch is None:
                machine.search_end(["unknown"])
            else:
                chased = self.marked is not None
                plan = CHASE_LOOKS if chased else reacquire_plan(reading.yaw, reading.pitch)
                self.search = {"plan": list(plan), "chased": chased, "verdicts": [], "turns": 0, "turned": -math.inf,
                               "aligned": False}
        return self._strike(read) if decision == "hit" else None

    def _strike(self, read):
        """La cible est montrée : arme d'abord (une fois, prouvée en main par une lecture), puis le coup."""
        known, held = self.port.held(read)
        if self.weapon is None:
            self.weapon, slot = self.port.weapon(read)
            if slot is not None:
                self.expected = self.weapon["item"]
                return f"hotbar.{slot + 1}"
        if self.expected is not None and not self.weapon["changed"]:
            if not known or held != self.expected:
                self.proofs += 1
                if self.proofs >= self.water.weapon_reads:
                    self.machine.stop("weapon_unproven")
                return None
            self.weapon["changed"] = True
        self.interval = self.port.interval(held)
        self.sight_at = read.observation.captured_at
        return ATTACK

    def _look(self, reading, search):
        """Tourne le regard vers la direction cherchée, saut tenu ; vrai quand elle est jugée (``aligned`` ou non)."""
        limits = self.limits
        if reading.at < search["turned"] + limits.look_settle:
            return False
        search["aligned"] = False
        if reading.pitch is None:
            return True
        yaw, pitch = search["plan"][0] if not search["chased"] else self._chase(reading, search)
        gaps = (yaw - reading.yaw + 180.0) % 360.0 - 180.0, pitch - reading.pitch
        search["aligned"] = max(map(abs, gaps)) <= limits.look_tolerance
        if search["aligned"] or search["turns"] >= limits.look_turns:
            return True
        search["turns"] += 1
        counts = [round(max(-limits.max_turn, min(limits.max_turn, gap)) / gain())
                  for gap, gain in zip(gaps, (self.gain, self.pitch_gain), strict=True)]
        if any(counts):
            self._turn_view(plan_smooth_look(*counts, profile=self.profile, limits=self.look_limits))
        search["turned"] = self.floor = self.clock()
        return False

    def _chase(self, reading, search):
        """Regard vers la cible perdue de vue : visé d'où le joueur est au début de chaque regard."""
        if search["turns"] == 0:
            centre = chase_centre(self.marked, reading.position, reading.yaw, self.bob)
            search["goal"] = chase_look(centre, search["plan"][0])
        return search["goal"]

    def _turn_view(self, plan):
        """Émet un mouvement du regard, pendant le maintien du saut."""
        self.inputs.move_held(plan, until=self.clock() + 1.0)

    def _full(self):
        try:
            return self.port.read(self.floor)
        except (Stopped, FocusLost) as error:
            self.cut = "focus_lost" if isinstance(error, FocusLost) else "stopped"
            raise

    # -- fuite -------------------------------------------------------------------------------------------------------

    def _watch(self):
        if self.flee_until is None:
            return super()._watch()
        return FleeWatch(self.clock(), zone_ok=self.zone_ok, until=self.flee_until, limits=self.limits)

    def _retreat(self, status):
        """Tête ressortie, puis berge connue si ``escape_goal`` la demande. Plus aucun coup."""
        surfaced = self.float_up(self.limits.settle)
        banks = exit_banks(self.terrain, self.fluids, self.last.position, self.level, self.entries)
        goal = escape_goal(status, banks)
        if goal is None:
            return
        self.escape = {"goal": "surface", "status": surfaced, "reason": status, "bank": None}
        if goal == "bank" and surfaced == HEAD_OUT:
            self._flee()

    def _flee(self):
        """Fuite par ``leave``, dans ``flee_seconds`` en tout. Coupée pour respirer, elle reprend ; coups reçus et santé
        basse ne l'arrêtent pas."""
        self.flee_until = self.clock() + self.water.flee_seconds
        for _ in range(self.water.flee_tries):
            left = self.flee_until - self.clock()
            if left <= 0 or not self._breathe():
                break
            try:
                self.leave(self.last.position, left)
            except SwimRefused as refusal:  # plus dans une eau vue (poussé à terre ou ailleurs) : rien n'est pressé
                self.final, self.head_out = self.last, None
                self.in_water = locate(self.terrain, self.fluids, self.last.position, False, self.entries)[0]
                self.status, self.reason = "stopped", refusal.code
            self.escape = {"goal": "bank", "status": self.status, "reason": self.reason,
                           "bank": list(self.shore.feet) if self.status == "landed" else None}
            if self.reason not in FLEE_AGAIN:
                break

    def _breathe(self):
        """Tête tenue hors de l'eau jusqu'à un air lu au-dessus du seuil ; faux après ``breath_seconds``."""
        began, state = self.clock(), {"ok": False}

        def step(reading, now):
            state["ok"] = (reading.usable and head_out(reading.position, self.level) and reading.air is not None
                           and reading.air > self.limits.low_air)
            return None if state["ok"] or now - began > self.water.breath_seconds else JUMP

        self._hold(("jump",), step, self.water.breath_seconds + 1.0, LABEL)
        return state["ok"]


# -- raccordement à ``ScreenControl`` ---------------------------------------------------------------------------------

def _where(control, reading):
    """``in_water`` d'une lecture du moteur (``swim.locate``) ; ``None`` si la carte est d'une autre dimension."""
    if reading.position is None or control.fluids.dimension not in (None, reading.dimension):
        return None
    return locate(control.terrain, control.fluids, reading.position, reading.stationary, control.entry_banks)[0]


def fights_in_water(control, reading):
    """Le combat demandé se mène-t-il dans l'eau ? Oui seulement pour un joueur lu dans une eau **vue**. Assis dans le
    bateau de la session, ou posé au-dessus de la surface (bord d'une berge) : combat à terre, inchangé."""
    if reading.screen != "jeu" or _where(control, reading) is not True or aboard(control, reading.position):
        return False
    level = surface_level(control.terrain, control.fluids, reading.position)
    return not (reading.stationary is True and level is not None and reading.position[1] >= level + SURFACE)


def refuse_unseen_water(control, before):
    """Avant un combat à terre : des bulles manquent et rien ne prouve la terre ferme, le joueur est donc sous une eau
    non vue ou en sort. Refus sans entrée, respirer d'abord."""
    air = points(vitals_of(before), "air")
    if air is not None and air < FULL_AIR and _where(control, before.reading) is None:
        raise InputRefused("breathe_first", "breathe_first : l'air baisse dans une eau non vue ; respirer et regarder "
                                            "l'eau (scan_area) avant tout combat.")


def run_water_fight(control, action, before, *, port_type=FightPort, fighter_type=ScreenWaterFighter):
    """Exécute ``fight_entity`` dans l'eau : mêmes refus sans entrée qu'à terre, plus ``not_hostile``. Le compte rendu
    est ``control.last_fight``, même après une interruption. ``port_type`` et ``fighter_type`` : combat immergé (D8,
    ``runtime.screen_immersed``), mené par ce même circuit."""
    control.last_fight = None
    control._internal_request(action)
    try:
        bounds = fight_limits(action.quantity, action.seconds)
    except Uncertain as error:
        raise InputRefused("invalid_plan", str(error)) from error
    read = control._break_read(before)
    seen = getattr(getattr(read, "f3", None), "target_entity", None)
    known = seen is not None and seen.ok
    try:
        check_attack(permissions=control.fighting, screen=GAME_VIEW if control._game_view(read) else "autre",
                     reduced_debug=control._reduced_debug(read), target_entity=seen.value if known else None,
                     target_known=known, entity=action.item)
    except SurvivalRefused as refusal:
        raise InputRefused(refusal.code, f"{refusal.code} : {refusal}") from refusal
    code = entity_refusal(action.item)
    if code is not None:
        raise InputRefused(code, f"{code} : {action.item} n'est pas une créature hostile connue ; dans l'eau, seules "
                                 "celles-ci sont frappées.")
    control.calibration()  # réglages de souris inconnus : refus avant toute entrée
    if resolve_binding(control.observer.profile, "key.jump") == resolve_binding(control.observer.profile, "key.attack"):
        raise InputRefused("attack_is_jump", "attack_is_jump : une même touche remonte et frappe.")
    survival = control.__dict__.get("survival_limits")
    port, fighters = port_type(control, keep_weapon=action.kind == "water_keep_weapon"), []

    def make(*args, **options):
        fighters.append(fighter_type(
            *args, port=port, entity=action.item, bounds=bounds,
            survival=survival if isinstance(survival, SurvivalLimits) else DEFAULT_SURVIVAL, **options))
        return fighters[0]

    try:
        run_swim(control, action, before, make=make, request=lambda fighter: fighter.fight(before.reading.position))
    finally:
        if fighters and fighters[0].emitted:
            control.last_fight = fighters[0].result()


def water_fight_proven(control, action, after):
    """Le combat est un compte rendu, jamais relancé. La lecture distincte du moteur dit seule où est le joueur, y
    compris après une interruption, et sans rien presser."""
    result, wet = control.last_fight, _where(control, after.reading)
    if not isinstance(result, WaterFightResult) or result.entity != action.item:
        control.last_fight = WaterFightResult("uncertain", "reconciled", action.item, in_water=wet)
        return
    changes = {"in_water": wet}
    if result.status == "uncertain" and not result.reason.endswith("_reconciled"):
        changes.update(reason=f"{result.reason}_reconciled", head_out=None)
    if result.escape is not None and result.escape["status"] == "landed" and wet is not False:
        changes["escape"] = {**result.escape, "status": "bank_unproven"}
    control.last_fight = replace(result, **changes)


__all__ = ["FightPort", "ScreenWaterFighter", "fights_in_water", "refuse_unseen_water", "run_water_fight",
           "water_fight_proven"]
