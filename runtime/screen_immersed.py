"""Combat tête sous l'eau au backend écran : ``fight_entity`` avec ``immersed`` (SUB-03, docs/eau-et-bateaux.md, tâche
D8). Les décisions sont dans ``minecraftia.immersed_combat`` et ``minecraftia.combat``.

``ImmersedFighter`` reprend de D2 la recherche du regard, le compte des coups et le compte rendu, mais ne tient pas le
saut : le joueur reste où il est, sans aucune touche entre deux coups.

- Avant toute entrée : air prouvé, dérive mesurée, repli garanti ; sinon refus.
- **Aucune lecture complète** ensuite : position, santé, air, icône d'effet et entité visée viennent de bandes. L'arme
  est donc celle déjà tenue.
- Un coup suit toujours deux lectures : celle qui montre la cible, puis une lecture jugée sans motif d'arrêt.
- Toute fin ordinaire est suivie du repli, victoire comprise : l'appelant reçoit un joueur qui respire.
- Arrêt d'urgence, focus perdu : tout est relâché, **aucune** entrée ne suit. Erreur imprévue : repli.
"""

import math
from functools import partial
from types import SimpleNamespace

from runtime.screen_cave import BandTracker
from runtime.screen_effects import breath_of
from runtime.screen_water_combat import ATTACK, LABEL, FightPort, ScreenWaterFighter, run_water_fight

from minecraftia.combat import AXE_INTERVAL, FightMachine, Sight
from minecraftia.dive import DEFAULT_DIVE_LIMITS
from minecraftia.engine import Stopped
from minecraftia.entity_band import entity_band, read_entity
from minecraftia.immersed_combat import (
    CALLER,
    DEFAULT_IMMERSED,
    SURFACE,
    ImmersedOffer,
    ImmersedWatch,
    caller_way,
    surface_way,
)
from minecraftia.screen_f3 import f3_reader, scan_f3
from minecraftia.screen_input import InputRefused
from minecraftia.state import FocusLost, Uncertain
from minecraftia.survival import ATTACK_PRESS_SECONDS
from minecraftia.swim import HEAD_OUT, NOT_SURFACED, SwimRefused, column_of, head_out, surface_level
from minecraftia.terrain import STANDING_EYE
from minecraftia.water_config import DEFAULT_WATER
from minecraftia.water_map import water_known

PRESS_BOUND = 1.0  # s : échéance du maintien d'un coup, dont l'appui dure ``ATTACK_PRESS_SECONDS``
# Joueur, fenêtre ou envoi des entrées en cause : aucune entrée ne suit. Toute autre erreur mène au repli.
NO_ENTRY = frozenset({"stopped", "focus_lost", "focus_failed", "send_failed", "release_failed", "monitor_down",
                      "busy"})


class EntityReader:
    """Entité visée, sur une bande de F3. ``prepare`` lit la seule trame entière, avant toute entrée."""

    def __init__(self, observer):
        self.observer, self.band, self.glyphs = observer, None, None

    def prepare(self):
        observer, config = self.observer, self.observer.config
        if not observer.profile.gui_scale.ok:
            raise Uncertain("Entité visée : échelle d'interface non validée.")
        scale, captured = observer.profile.gui_scale.value, observer.source.grab()
        self.glyphs = f3_reader(config.font, scale, style=config.f3_style)
        scan = scan_f3(captured.frame, self.glyphs, config.f3_geometry, captured.captured_at)
        self.band = entity_band(scan.texts, (captured.frame.width, captured.frame.height), scale, fmt=config.f3_format,
                                geometry=config.f3_geometry)

    def read(self):
        """``(lue ?, identifiant ou ``None``, heure de la capture)``."""
        captured = self.observer.source.grab_band(*self.band.track.band)
        known, entity = read_entity(captured.frame, self.band, self.glyphs, captured_at=captured.captured_at,
                                    fmt=self.observer.config.f3_format)
        return known, entity, captured.captured_at


class BandPort(FightPort):
    """Lectures du combat immergé : l'entité par bande, l'objet tenu d'après la lecture complète d'avant le combat."""

    def __init__(self, control, *, keep_weapon=True):
        super().__init__(control, keep_weapon=keep_weapon)
        self.source = control.sight_reader or EntityReader(control.observer)
        self.before = control.observer.last_read

    def read(self, not_before):
        try:
            known, entity, at = self.source.read()
        except (Stopped, FocusLost):
            raise
        except Uncertain:
            return None
        known = known and at >= not_before
        return SimpleNamespace(known=known, entity=entity if known else None,
                               observation=SimpleNamespace(captured_at=at))

    def sight(self, read):
        if read is None:
            return Sight(False, False, None)
        age = self.control.inputs.clock() - read.observation.captured_at
        return Sight(True, read.known, read.entity, None, 0 <= age <= self.control.break_limits.max_observation_age)

    def held(self, read):
        return super().held(self.before)

    def weapon(self, read):
        return {"status": "keep", "reason": "immersed", "held": self.held(read)[1], "item": None,
                "changed": False}, None

    def interval(self, held):
        """Objet tenu non lu : la recharge la plus lente."""
        known = self.held(None)[0] or self.control.fight_interval is not None
        return super().interval(held) if known else AXE_INTERVAL


class ImmersedFighter(ScreenWaterFighter):
    """Un combat immergé. ``offer`` : ``ImmersedOffer`` de l'appelant ; ``dive_seconds`` : limite d'air d'A3 ;
    ``breath`` : ``screen_effects.Breath``, relue à chaque lecture."""

    bob = 0.0  # aucun saut tenu : la hauteur lue est la vraie

    def __init__(self, *args, offer=None, dive_seconds=DEFAULT_WATER.max_dive_seconds, breath=None,
                 immersed=DEFAULT_IMMERSED, **options):
        super().__init__(*args, **options)
        self.offer, self.dive_seconds = offer or ImmersedOffer(), dive_seconds
        self.breath, self.immersed = breath, immersed
        self.band, self.ready_at, self.left = None, -math.inf, False
        if getattr(self.reader, "tracker", None) is not None:  # jamais de nouvel étalonnage sous l'eau (D3)
            self.band = self.reader.tracker = BandTracker(self.reader.tracker)
        if breath is not None:
            self.reader = breath.reader(self.reader)

    def fight(self, hint=None):
        try:
            self._enter()
            while self.machine.status is None:
                self._cycle()
        except Exception as error:
            self._cut_off(error)
            if self.emitted or isinstance(error, (InputRefused, SwimRefused, Stopped, FocusLost)):
                raise
            raise SwimRefused("error", f"erreur avant l'admission du combat ({error}).") from error
        self._withdraw(self.machine.status)
        self.status, self.reason = "uncertain" if self.final is None else "fought", self.machine.status
        return self

    # -- avant toute entrée ------------------------------------------------------------------------------------------

    def _enter(self):
        """Situe le joueur et prouve air, dérive et repli, sans rien presser ; ``SwimRefused`` sinon."""
        first = self._read()  # repère d'abord les lignes de F3 sur une trame entière
        if not first.usable:
            raise SwimRefused("unreadable", "position ou regard illisibles.")
        self.last, (x, z), y = first, column_of(first.position), first.position[1]
        # Eau déduite comprise (D10), comme pour y descendre et en remonter : vu en jeu, refus au pied du monument.
        if not any(water_known(self.fluids, (x, math.floor(height), z), True) for height in (y, y + STANDING_EYE)):
            raise SwimRefused("not_in_water", "le joueur n'est pas dans une eau vue.")
        try:
            prepare = getattr(self.port.source, "prepare", None)
            if prepare is not None:
                prepare()
        except (Stopped, FocusLost):
            raise
        except Uncertain as error:
            raise SwimRefused("target_unread", str(error)) from error
        if self.band is not None and not self.band.pin():
            raise SwimRefused("unreadable", "lignes de F3 non repérées.")
        self.level, self.in_water = surface_level(self.terrain, self.fluids, first.position), True
        self.safety, now = self._watch(), self.clock()
        self.machine = FightMachine(self.entity, now, self.bounds, self.survival)
        out_at = self.offer.out_at
        if type(out_at) not in (int, float) or not 0 <= now - out_at <= self.dive_seconds:
            out_at = None  # preuve absente, future ou trop vieille : l'immersion est sans limite connue
        self.watch = ImmersedWatch(zone_ok=self.zone_ok, min_health=self.min_health, max_dive=self.dive_seconds,
                                   ways=self._way, out_at=out_at,
                                   breath=None if self.breath is None else self.breath.deadline, swim=self.limits,
                                   limits=self.immersed, hurt_ok=self.hurt_ok)
        while self.watch.drift is None:
            verdict = self.watch.step(self._reading(), self.clock())
            if verdict != "fight":
                raise SwimRefused(verdict, "combat immergé refusé avant toute entrée.")
            if self.clock() - now > self.immersed.admit_seconds:
                raise SwimRefused("drift_unknown", "dérive non mesurée : la remontée n'est pas garantie.")
        # Admis : l'air compte et un repli est dû. ``emitted`` dit au moteur et à la nage que l'issue n'est plus un
        # refus « sans entrée », même si aucune touche n'est encore partie.
        self.emitted = True

    def _way(self, position, drift, now):
        """Repli garanti à cette lecture : remontée prouvée libre, sinon retraite de l'appelant, sinon ``None``."""
        return (surface_way(self.terrain, self.fluids, position, drift, swim=self.limits, limits=self.immersed)
                or caller_way(self.offer.retreat, position, now, swim=self.limits))

    # -- combat ------------------------------------------------------------------------------------------------------

    def _reading(self):
        """Lecture gardée (fenêtre, arrêt d'urgence), aucune touche tenue."""
        self.inputs.wait_guarded(self.immersed.pause, emitted=self.emitted)
        reading = self._read()
        if reading.usable:
            self.last = reading
        return reading

    def _cycle(self):
        reading = self._reading()
        self._judge(reading, self.clock())
        if self.machine.status is not None or self.clock() < self.ready_at:
            return
        lost = self.search
        if self._seek(reading) != ATTACK:
            if lost is None and self.search is not None:
                self._regain()
            return
        self._judge(self._reading(), self.clock())  # la lecture de la cible n'a gardé ni l'air, ni la santé
        if self.machine.status is None and self.clock() - self.sight_at <= self.water.sight_age:
            self._blow()

    def _regain(self):
        """Cible tout juste perdue de vue : l'appelant qui connaît sa place y ramène d'abord le joueur."""

    def _blow(self):
        """Un appui court ; chaque lecture pendant l'appui est jugée et un motif d'arrêt le coupe."""
        state = {"since": None}

        def step(reading, now):
            if state["since"] is None:
                state["since"] = now
                self.machine.hit()
            self._judge(reading, now)
            over = self.machine.status is not None or now - state["since"] >= ATTACK_PRESS_SECONDS
            return None if over else {ATTACK}

        self.ready_at = self.clock() + self.interval
        try:
            self._hold((ATTACK,), step, PRESS_BOUND, LABEL)
        except InputRefused as error:
            if state["since"] is None and getattr(error, "completed", 0) == 1:
                self.machine.hit()  # appui parti, maintien coupé avant la première lecture : coup compté
            raise
        self.floor = self.clock()

    def _turn_view(self, plan):
        """Regard tourné sans touche tenue : même garde avant chaque sous-pas, aucune capture."""
        try:
            self.inputs.run(plan, capture=False)
        except InputRefused as error:
            self.emitted = self.emitted or getattr(error, "emitted", False)
            raise
        self.emitted = True

    # -- repli -------------------------------------------------------------------------------------------------------

    def _withdraw(self, reason):
        """Repli : l'issue garantie à la dernière lecture d'abord, puis l'autre. Plus aucun coup. ``final`` et
        ``head_out`` ne disent la tête sortie que si une lecture la montre."""
        self.left, self.head_out, self.final = True, None, None
        known = [] if self.watch.way is None else [self.watch.way.kind]
        others = ([] if self.offer.retreat is None else [CALLER]) + [SURFACE]
        for kind in dict.fromkeys(known + others):
            outcome = self._leave_by(kind)
            self.escape = {"goal": kind, "status": outcome, "reason": reason, "bank": None}
            if outcome == HEAD_OUT:
                return
        self.head_out = False

    def _leave_by(self, kind):
        """Mène un repli ; rend ``head_out`` ou le motif de son échec. Une interruption remonte, rien ne la suit."""
        try:
            if kind == CALLER:
                outcome = self.offer.retreat.run(self)
                return self._breathes() if outcome == HEAD_OUT else str(outcome or "retreat_failed")
            level = surface_level(self.terrain, self.fluids, self.last.position)
            self.level = self.level if level is None else level
            return "no_surface" if self.level is None else self._rise()
        except Exception as error:
            code = self._code(error)
            if code not in NO_ENTRY:
                return code  # panne d'une issue : l'autre reste due
            if isinstance(error, InputRefused):
                error.emitted = True
            self.status, self.reason, self.head_out = "interrupted", code, None
            raise

    def _rise(self):
        """Remontée bornée. Maj, Ctrl, Alt ou Windows lue tenue la refuse : essais gardés pendant ``rise_seconds``,
        comme après une plongée (A3)."""
        until = self.clock() + self.limits.rise_seconds
        while True:
            try:
                return self.float_up(self.limits.settle)
            except InputRefused as error:
                if error.code != "modifiers_held" or self.clock() >= until:
                    raise
            self.inputs.wait_guarded(DEFAULT_DIVE_LIMITS.release_wait, emitted=True)

    def _code(self, error):
        """Motif d'une erreur, arrêt d'urgence et focus perdu d'abord."""
        if isinstance(error, (Stopped, FocusLost)):
            return "stopped" if isinstance(error, Stopped) else "focus_lost"
        return self.cut or getattr(error, "code", None) or "error"

    def _breathes(self):
        """La retraite de l'appelant se prouve comme la remontée : tête lue au-dessus d'une surface vue."""
        reading = self._reading()
        level = surface_level(self.terrain, self.fluids, reading.position) if reading.usable else None
        if level is None or not head_out(reading.position, level, self.limits.head_margin):
            return NOT_SURFACED
        self.level, self.final, self.head_out = level, reading, True
        return HEAD_OUT

    # -- interruptions -----------------------------------------------------------------------------------------------

    def _rise_after(self, cause):
        """Erreur imprévue, ni arrêt d'urgence ni focus : le repli, une seule fois."""
        if self.left:
            return
        try:
            self._withdraw(cause)
        except (InputRefused, Stopped, FocusLost):
            pass  # coupé à son tour : tout est déjà relâché, rien ne suit
        self.status = "interrupted"
        if self.reason not in ("stopped", "focus_lost"):
            self.reason = cause

    def _cut_off(self, error):
        """Classe une interruption. Avant l'admission : un refus, rien ne suit. Ensuite, tout ce qui n'est pas dans
        ``NO_ENTRY`` mène au repli, une seule fois : ``_hold`` a pu déjà le faire (``left``)."""
        code = self._code(error)
        if code in ("stopped", "focus_lost"):
            self.cut = code
        if not self.emitted:
            return
        if isinstance(error, InputRefused):
            error.emitted = True
        if self.left and self.cut is None:
            return
        self.status, self.reason, self.head_out = "interrupted", code, None
        if code not in NO_ENTRY:
            self._rise_after(code)


def run_immersed_fight(control, action, before):
    """Exécute ``fight_entity`` avec ``immersed`` par le circuit de D2 : mêmes refus sans entrée, même compte rendu.
    L'offre de l'appelant ne vaut que pour ce combat, refusé ou non."""
    offer, control.immersed_offer = control.immersed_offer, ImmersedOffer()
    run_water_fight(control, action, before, port_type=BandPort, fighter_type=partial(
        ImmersedFighter, offer=offer, dive_seconds=control.water_settings.max_dive_seconds,
        breath=breath_of(control, before.session_id)))


__all__ = ["BandPort", "EntityReader", "ImmersedFighter", "run_immersed_fight"]
