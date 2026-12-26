"""Bateau au backend écran : ``place_boat``, ``board_boat``, ``leave_boat`` (tâche A5, docs/eau-et-bateaux.md). Les
décisions sont dans ``minecraftia.boat``.

- ``key.use`` : **une** impulsion par demande, après une lecture neuve de tout ce qu'elle suppose. Un effet non prouvé
  reste en attente ; la réconciliation reprend la même preuve par des lectures seules, jamais l'appui.
- ``key.sneak`` : maintien surveillé, relâché dès que le joueur a quitté sa place. L'issue se juge ensuite, touches
  relâchées. Tombé à l'eau, le joueur en sort par ``leave_water`` (``ScreenSwimmer``, inchangé).
- Arrêt d'urgence, focus perdu, envoi en échec : tout est relâché, **aucune** entrée ne suit. Une autre erreur aussi,
  sauf après ``key.sneak`` : la remontée bornée reste due au joueur qui n'est prouvé ni assis ni posé (EAU-07).
"""

import math
from dataclasses import replace

from runtime.screen_dive import RISE_AFTER, ScreenDiver
from runtime.screen_swim import ENTRY_KEPT, ScreenSwimmer, WaterReader
from runtime.screen_tracker import ScreenTracker, aimed_block

from minecraftia.block_place import angles_to, held_from_hotbar
from minecraftia.boat import (
    ABSENT,
    DEFAULT_BOAT_LIMITS,
    IN_WATER,
    LANDED,
    ON_BOAT,
    PLACED,
    SEATED,
    BoatRefused,
    BoatSight,
    LeaveWatch,
    SeatWatch,
    SessionBoat,
    boat_entities,
    boat_kind,
    dock,
    eye_of,
    hull_aim,
    in_reach,
    lands_on,
    place_effect,
    place_point,
    place_refusal,
    seat_height,
)
from minecraftia.boat_rider import board_point, dock_limits, surveyable, unverified
from minecraftia.bucket import interactive, plain
from minecraftia.engine import Stopped
from minecraftia.navigation import POSITION_ERROR
from minecraftia.screen_f3 import ENTITY_CUT
from minecraftia.screen_input import InputRefused, plan_keytap, plan_smooth_look, resolve_binding
from minecraftia.screen_observation import Quality
from minecraftia.screen_walk import angle_gap
from minecraftia.state import FocusLost, Uncertain
from minecraftia.survival import DEFAULT_SURVIVAL, SurvivalLimits
from minecraftia.swim import (
    DEFAULT_SWIM_LIMITS,
    Shore,
    SwimReading,
    center,
    entry_open,
    flat,
    known_banks,
    surface_level,
    swimmable,
)
from minecraftia.water_map import SIDES, WATER, fluid_kind

BOAT_CAPABILITIES = ("place_boat", "board_boat", "leave_boat")
# Plantes d'une eau ordinaire que F3 désigne à travers elle : ni la main nue, ni un bateau, ni une laisse n'y agissent
# (de mémoire, à qualifier). Tout autre bloc non plein est douteux.
WATER_PLANTS = frozenset(f"minecraft:{name}" for name in ("kelp", "kelp_plant", "seagrass", "tall_seagrass"))
CLICK_REFUSALS = {"target_unread": "bloc visé ou son identifiant non lus : le clic pourrait l'actionner.",
                  "interactive_target": "le bloc visé s'ouvrirait ou réagirait au clic.",
                  "target_doubtful": "l'effet d'un clic sur le bloc visé n'est pas connu."}
OPEN = frozenset({"interrupted", "uncertain"})  # issues que seule une relecture peut clore
# Interruptions du débarquement suivies d'une remontée : ni le joueur, ni la fenêtre, ni les entrées n'en sont la
# cause ; ou bien ``key.sneak``, à peine relâchée, se lit encore tenue.
RISE_CAUSES = RISE_AFTER | {"modifiers_held"}


class BoatRiser(ScreenDiver):
    """Remontée seule, par ``ScreenDiver._surface`` (essais bornés et gardés si la touche de descente se lit encore
    tenue). ``sighted`` : positions lues pendant le saut."""

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self.sighted = []

    def _read(self):
        reading = super()._read()
        if reading.usable:
            self.sighted.append(reading.position)
        return reading

    def rise(self, level):
        self.level, self.safety = level, self._watch()
        return self._surface()


class ScreenBoater:
    """Une demande. ``reader.read()`` : ``SwimReading`` ; ``scan(après)`` : ``BoatSight`` d'une lecture complète prise
    après cet instant ; ``look(lacet, tangage)`` : regard prouvé, à terre ; ``boat`` : bateau de la session."""

    def __init__(self, inputs, reader, scan, look, profile, terrain, fluids, *, zone_ok, gain, look_limits, boat=None,
                 dimension=None, entries=(), min_health=DEFAULT_SURVIVAL.min_health, limits=DEFAULT_BOAT_LIMITS,
                 swim_limits=DEFAULT_SWIM_LIMITS):
        self.inputs, self.reader, self.scan, self.look, self.profile = inputs, reader, scan, look, profile
        self.terrain, self.fluids, self.zone_ok = terrain, fluids, zone_ok
        self.gain, self.look_limits, self.boat, self.dimension = gain, look_limits, boat, dimension
        self.entries, self.min_health = tuple(entries), min_health
        self.limits, self.swim_limits, self.clock = limits, swim_limits, inputs.clock
        self.status, self.reason, self.cut, self.swim = "refused", "", None, None
        self.pressed = self.passive = False  # touche d'effet pressée ; relecture seule (réconciliation)
        self.in_boat = boat is not None and boat.aboard
        self.in_water = self.head_out = self.shore = self.proof = self.rise = self.counts = None
        self.risen = False  # remontée déjà tentée : une seule par demande
        self.since, self.readings = -math.inf, 0
        self.naming = False  # C9 : la lecture complète en cours est la dernière avant un clic, ``scan`` nomme le bloc

    def report(self):
        """Compte rendu additif ``boat``. ``in_boat`` et ``in_water`` : ``None`` si on ne le sait pas. ``session`` :
        bateau posé et prouvé que la session retient ; ``leave_water`` : compte rendu de la sortie de l'eau."""
        return {"status": self.status, "reason": self.reason, "pressed": self.pressed, "in_boat": self.in_boat,
                "in_water": self.in_water, "head_out": self.head_out, "readings": self.readings, "count": self.counts,
                "bank": None if self.shore is None else list(self.shore.feet), "leave_water": self.swim,
                "session": None if self.boat is None else self.boat.public(),
                "rider": None if self.boat is None or self.boat.rider is None else self.boat.rider.public()}

    def perform(self, request):
        """Mène ``request(self)`` et classe toute interruption. Refus avant l'appui : ``InputRefused``."""
        try:
            request(self)
        except InputRefused as error:
            if self.pressed:
                error.emitted = True  # l'effet est possible : jamais un refus « sans entrée »
            self.status = "interrupted" if getattr(error, "emitted", False) else "refused"
            self.reason = self.cut or error.code
            raise
        except Exception as error:
            self.status, self.reason = "interrupted", self.cut or getattr(error, "code", "error")
            if self.pressed or not isinstance(error, (BoatRefused, FocusLost, Stopped)):
                raise
            self.status = "refused"
            raise InputRefused(self.reason, str(error)) from error
        return self

    # -- pose --------------------------------------------------------------------------------------------------------

    def place(self, at):
        """Pose le bateau tenu au centre de la case d'eau ``at``."""
        at = tuple(at)
        if self.in_boat:
            raise BoatRefused("already_aboard", "le joueur est dans un bateau.")
        sight = self._sight()
        start, held = sight.position, sight.held
        if held is None or held.count is None:
            raise BoatRefused("held_unknown", "objet tenu ou quantité non lus.")
        if boat_kind(held.item) is None or held.count < 1:
            raise BoatRefused("boat_not_held", "l'objet tenu n'est pas un bateau : hold_item d'abord.")
        code = place_refusal(self.terrain, self.fluids, start, at, self.limits)
        point = place_point(at)
        if code is None and not self.zone_ok(point):
            code = "out_of_zone"
        if code is not None:
            raise BoatRefused(code, "la case d'eau ne peut pas recevoir le bateau.")
        self._use_plan("place_boat")  # raccourci inconnu : refus avant le regard
        self.look(*angles_to(eye_of(start), point))
        sight = self._sight(start, named=True)
        if not sight.entity_known and not sight.entity_hidden:
            raise BoatRefused("entity_unreadable", "ligne de l'entité visée non lue : la pose ne serait pas prouvable.")
        if sight.entity is not None or sight.entity_unnamed:
            raise BoatRefused("entity_in_the_way", f"{sight.entity or 'entité'} visée : le clic agirait sur elle.")
        self._clickable(sight)  # bloc sous l'eau visée
        if sight.water != at:
            raise BoatRefused("water_unconfirmed", "la lecture ne montre pas l'eau de la case visée.")
        if sight.held != held:
            raise BoatRefused("held_changed", "l'objet tenu a changé pendant le regard.")
        self._press_use("place_boat", lambda: self._prove_place(at, held))

    def _prove_place(self, at, held):
        limits, states = self.limits, []
        for index in range(limits.place_reads):
            self._wait(limits.read_interval if index else limits.settle)
            sight = self._read_sight()
            states.append(place_effect(held, sight, at) if sight.at > self.since else None)
            self.counts = [held.count, None if sight.held is None else sight.held.count]
            if states[-1] == PLACED:
                facing = self._read()  # le jeu donne au bateau posé le lacet du joueur
                self.boat = SessionBoat(held.item, sight.entity, at, center((at[0], at[2])), self.dimension,
                                        bow=facing.yaw if facing.usable else None)
                return self._done("placed", "placed")
        if set(states) == {ABSENT}:
            return self._done("stopped", "place_absent")
        return self._done("uncertain", "place_unproven")

    # -- embarquement ------------------------------------------------------------------------------------------------

    def board(self):
        """Monte dans le bateau de la session, au plus près de sa dernière place connue."""
        boat, limits = self.boat, self.limits
        if boat is None:
            raise BoatRefused("no_session_boat", "aucun bateau posé et prouvé par cette session.")
        if boat.aboard:
            raise BoatRefused("already_aboard", "le joueur est déjà dans le bateau.")
        if boat.dimension != self.dimension:
            raise BoatRefused("other_dimension", "le bateau est dans une autre dimension.")
        level = boat.at[1]
        middle = level + limits.float_height + limits.height / 2
        if not self.zone_ok((boat.near[0], middle, boat.near[1])):
            raise BoatRefused("out_of_zone", "le bateau est hors de la zone autorisée.")
        self._use_plan("board_boat")
        start = self._sight().position
        if boat.rider is None and self._masked(start, (boat.near[0], middle, boat.near[1])):
            self._press_use("board_boat", lambda: self._prove_board(boat, start, boat.near, level))
            return
        if boat.rider is None:
            aimed = self._find(boat, start, middle)
        elif in_reach(start, (boat.near[0], middle, boat.near[1]), limits):
            aimed = boat.near
        else:
            raise BoatRefused("out_of_reach", "le bateau est hors de portée.")
        # C5 : place du passager lue avant l'appui ; la dernière lecture montre la coque, jamais une créature. Bateau
        # posé à 3 blocs (vu en jeu) : le dessus de la coque est hors de portée, son examen ne verrait rien. La coque,
        # première entité sur le regard de ``_find``, est alors seule touchée par l'appui.
        if boat.rider is not None or surveyable(eye_of(start), boat, aimed, limits):
            aimed = board_point(self._show(start), eye_of(start), boat, aimed, middle, limits)
        sight = self._sight(start, named=True)  # même regard : la coque encore visée, et le bloc derrière elle nommé
        if not sight.entity_known:
            raise BoatRefused("entity_unreadable", "ligne de l'entité visée non lue.")
        if sight.entity not in boat_entities(boat.item):
            code = "boat_not_found" if sight.entity is None else "other_entity"
            raise BoatRefused(code, "la coque du bateau n'est plus visée.")
        self._clickable(sight)
        reference = self._read()
        if not reference.usable:
            raise BoatRefused("unreadable", "lecture de référence impossible.")
        if math.dist(reference.position, start) > POSITION_ERROR:
            raise BoatRefused("moved", "la position a changé avant l'appui.")
        self._press_use("board_boat", lambda: self._prove_board(boat, reference.position, aimed, level))

    def _masked(self, start, point):
        """Vrai si la ligne d'entité est masquée quand le regard est sur ``point``, place du bateau : l'appui est alors
        permis **main vide** seulement (il ne pose ni n'emploie rien), et la hauteur assise prouve l'embarquement."""
        if not in_reach(start, point, self.limits):
            return False
        aim = hull_aim(eye_of(start), (point[0], point[2]), self.boat.at[1], self.limits)
        self.look(*angles_to(eye_of(start), aim or point))
        sight = self._sight(start, named=True)
        if not sight.entity_hidden:
            return False
        if aim is None:  # aucun regard ne touche la coque : l'appui serait perdu
            raise BoatRefused("out_of_reach", "le bateau est hors de portée.")
        if sight.held is None or sight.held.item is not None:
            raise BoatRefused("entity_unreadable", "entité visée masquée : ce clic exige la main vide.")
        self._clickable(sight)
        return True

    def _find(self, boat, start, middle):
        """Point visé ``(x, z)`` où la lecture montre le bateau : sa place connue, puis un bloc de chaque côté."""
        entities, step, tried, other = boat_entities(boat.item), self.limits.search, 0, None
        for dx, dz in ((0.0, 0.0), (step, 0.0), (-step, 0.0), (0.0, step), (0.0, -step)):
            point = boat.near[0] + dx, middle, boat.near[1] + dz
            if not in_reach(start, point, self.limits):
                continue
            tried += 1
            self.look(*angles_to(eye_of(start), point))
            sight = self._sight(start)
            if not sight.entity_known:
                raise BoatRefused("entity_unreadable", "ligne de l'entité visée non lue.")
            if sight.entity in entities:
                if other is not None:  # C5 : une créature cachait le bateau là où il devait être
                    raise BoatRefused("boat_occupied", f"{other} est sur le bateau ou devant lui.")
                return point[0], point[2]
            other = other or sight.entity
        if not tried:
            raise BoatRefused("out_of_reach", "le bateau est hors de portée.")
        if other is not None:
            raise BoatRefused("other_entity", f"{other} est visé, pas le bateau de la session.")
        raise BoatRefused("boat_not_found", "le bateau n'est plus à sa place : dérive possible.")

    def _prove_board(self, boat, reference, aimed, level):
        limits = self.limits
        watch = SeatWatch(reference, aimed, level, boat.kind, self.since, limits)
        self.in_boat, until = None, self.clock() + limits.board_seconds
        self._wait(limits.settle)
        while self.clock() < until:
            reading = self._read()
            if watch.step(reading):
                self.in_boat = True
                # Assis, le joueur ne peut plus viser son passager : sa présence est à relire à terre (C5).
                self.boat = replace(unverified(boat), aboard=True, near=flat(reading.position))
                return self._done("boarded", "boarded")
            self._wait(limits.poll)
        if watch.unmoved:
            self.in_boat = False
            return self._done("stopped", "not_boarded")
        return self._done("uncertain", "board_unproven")

    # -- débarquement ------------------------------------------------------------------------------------------------

    def leave(self, seconds=None):
        """Descend vers une berge connue au ras de l'eau. ``seconds`` : temps accordé à toute la demande ; ce qu'il en
        reste va à ``leave_water`` si le joueur tombe à l'eau. Après l'appui, un arrêt qui ne le prouve ni assis ni posé
        est suivi d'une remontée bornée, sauf arrêt d'urgence, focus perdu ou envoi en échec."""
        ends = None if seconds is None else self.clock() + seconds
        boat = self.boat
        if boat is None or not boat.aboard:
            raise BoatRefused("not_aboard", "le joueur n'est pas dans le bateau de la session.")
        mode = self.profile.sneak_toggle
        if not mode.ok:
            raise BoatRefused("sneak_mode_unknown", "réglage « S'accroupir » (maintenir ou basculer) non lu.")
        if mode.value:
            raise BoatRefused("sneak_toggled", "« S'accroupir » bascule : le joueur resterait accroupi.")
        code = resolve_binding(self.profile, "key.sneak")
        seat = self._seated(boat)
        level = surface_level(self.terrain, self.fluids, seat)
        shores = known_banks(self.terrain, self.fluids, seat, level, self.entries)
        reach = dock_limits(boat, self.limits)
        found = dock(shores, seat, level, reach)
        if found is None:
            raise BoatRefused("bank_too_far" if shores else "no_known_bank", "aucune berge où descendre d'ici.")
        shore, yaw = found
        x, z = center(shore.column)
        if not self.zone_ok((x, shore.feet[1], z)):
            raise BoatRefused("out_of_zone", "la berge sort de la zone autorisée.")

        def aligned():
            """Regard vers la berge, ou assez proche pour y descendre : le cap du bateau le borne (vu en jeu)."""
            try:
                self._turn(yaw)
            except BoatRefused as refusal:
                got = self._read()
                if refusal.code != "look_unaligned" or not got.usable:
                    raise
                return lands_on(shore, got.position, got.yaw, reach)
            return True

        def wet(column):
            return swimmable(self.terrain, self.fluids, column, level)

        def watching():
            return LeaveWatch(seat, level, boat.kind, shores, wet, self.since, self.limits)

        self.proof = lambda: self._prove_leave(boat, seat, shores, watching(), ends)
        self.rise = lambda: self._rise(boat, seat, level, watching().where)
        if not aligned():
            self._swing(yaw)  # le bateau tourne le dos à la berge
            if not aligned():
                self._done("stopped", "look_unaligned")
                return
        seat = self._seated(boat)
        if dock((shore,), seat, level, reach) is None:
            if self.pressed:
                self._done("stopped", "drift")
                return
            raise BoatRefused("drift", "le bateau s'est éloigné de la berge pendant le regard.")
        try:
            self._sneak(code, seat)
            self.proof()
        except Exception as error:
            cause = error.code if isinstance(error, InputRefused) else "error"
            if self.pressed and self.cut is None and not self.risen and cause in RISE_CAUSES:
                self.rise()  # interrompue à son tour, son propre motif l'emporte
            raise

    def _rise(self, boat, seat, level, where):
        """Remontée bornée (EAU-07) d'un joueur qui n'est prouvé ni assis, ni posé, ni debout sur le bateau. Le saut
        fausse la hauteur : ces lectures ne prouvent jamais qu'il est assis ou posé, seulement qu'il est dans l'eau."""
        self.risen = True
        riser = self._swimmer(BoatRiser)
        try:
            riser.rise(level)
        finally:
            self.cut, self.head_out = self.cut or riser.cut, riser.head_out
            if any(where(position) == IN_WATER for position in riser.sighted):
                self.in_boat, self.in_water = False, True
                self.boat = replace(boat, aboard=False, near=flat(seat))

    def _seated(self, boat):
        """Position lue du joueur, à la hauteur assise au-dessus d'une eau vue."""
        reading = self._read()
        if not reading.usable:
            raise BoatRefused("unreadable", "position illisible.")
        level = surface_level(self.terrain, self.fluids, reading.position)
        if level is None or not seat_height(reading.position[1], level, boat.kind, self.limits):
            raise BoatRefused("seat_unproven", "la hauteur lue n'est pas celle d'un joueur assis sur une eau vue.")
        return reading.position

    def _turn(self, yaw):
        """Tourne le regard sans exiger l'immobilité, qu'un bateau n'offre pas ; prouvé par une lecture postérieure. Le
        jeu borne l'angle entre le regard d'un passager et le cap du bateau : bloqué d'un côté, on passe par l'autre."""
        limits, before, turn, way, stuck = self.limits, None, 0.0, 0.0, 0
        for _ in range(limits.max_turns + 1):
            reading = self._read()
            if not reading.usable:
                raise BoatRefused("unreadable", "lacet illisible.")
            gap = (yaw - reading.yaw + 180.0) % 360.0 - 180.0
            if abs(gap) <= limits.aim_tolerance:
                return
            if before is not None and angle_gap(reading.yaw, before) < abs(turn) / 2:
                way, stuck = -math.copysign(1.0, turn), stuck + 1
                if stuck > 1 and abs(gap) <= 90.0:
                    break  # butée des deux essais, et pas d'autre côté par où passer
            else:
                stuck = 0
            if abs(gap) > 90.0 and gap * way < 0:
                gap += 360.0 * way
            before, turn = reading.yaw, max(-limits.max_turn, min(limits.max_turn, gap))
            counts = round(turn / self.gain())
            if counts:
                self.inputs.run(plan_smooth_look(counts, 0, profile=self.profile, limits=self.look_limits))
            self._wait(self.swim_limits.look_settle)
        raise BoatRefused("look_unaligned", "regard vers la berge non obtenu.")

    def _swing(self, yaw):
        """Pivote le bateau d'un seul appui borné, assez pour que le regard atteigne ``yaw``."""
        limits, reading = self.limits, self._read()
        if not reading.usable:
            raise BoatRefused("unreadable", "lacet illisible.")
        gap = (yaw - reading.yaw + 180.0) % 360.0 - 180.0
        code = resolve_binding(self.profile, "key.right" if gap > 0 else "key.left")
        self.boat = replace(self.boat, bow=None)
        until = self.clock() + min(180.0, abs(gap) + limits.swing_margin) / limits.swing_rate

        def step():
            self._wait(min(limits.read_interval, max(0.0, until - self.clock())))
            return {code} if self.clock() < until else None
        self._emit(lambda: self.inputs.hold_during((code,), step, max_seconds=2.0, label="leave_boat"))
        self._wait(limits.swing_wait)

    def _sneak(self, code, seat):
        limits, state = self.limits, {"began": None, "seen": None}

        def step():
            reading, now = self._read(), self.clock()
            if state["began"] is None:
                state["began"] = state["seen"] = now
            if reading.usable:
                state["seen"] = now
                if math.dist(reading.position, seat) >= limits.min_shift:
                    return None
            if now - state["seen"] > limits.blind_max or now - state["began"] > limits.leave_hold:
                return None
            return {code}

        self._emit(lambda: self.inputs.hold_during((code,), step, max_seconds=limits.leave_hold + 1.0,
                                                   label="leave_boat"))

    def _prove_leave(self, boat, seat, shores, watch, ends):
        """``ends`` : heure de fin du temps accordé, ou ``None``. Debout sur le bateau n'est pas une fin : le joueur
        peut en tomber, les lectures continuent jusqu'au bout du délai."""
        limits = self.limits
        state, last, until = None, None, self.clock() + limits.leave_seconds
        self.in_boat = self.in_water = self.head_out = None
        while state not in (LANDED, IN_WATER) and self.clock() < until:
            self._wait(limits.poll)
            last = self._read()
            state = watch.step(last)
        if state is None and watch.run and self.clock() - watch.run[-1][0] <= limits.blind_max:
            state = watch.last()  # lectures perdues depuis : le joueur a pu tomber, rien n'est prouvé
        if state == SEATED:
            self.in_boat = True
            return self._done("stopped", "still_seated")
        if state is None:
            if not self.passive:
                self.rise()
            return self._done("stopped" if self.in_water else "uncertain", "leave_unproven")
        self.in_boat, self.in_water = False, False
        self.boat = replace(boat, aboard=False, near=flat(seat), left_at=self.clock())
        if state == LANDED:
            self.shore = next(shore for shore in shores
                              if shore.column == (math.floor(last.position[0]), math.floor(last.position[2])))
            return self._done("landed", "landed")
        if state == ON_BOAT:
            return self._done("stopped", "on_boat")
        self.in_water = True
        if self.passive:
            return self._done("stopped", "in_water")
        return self._leave_water(last.position, None if ends is None else max(0.0, ends - self.clock()))

    def _swimmer(self, make):
        return make(self.inputs, self.reader, self.profile, self.terrain, self.fluids, zone_ok=self.zone_ok,
                    gain=self.gain, look_limits=self.look_limits, entries=self.entries, min_health=self.min_health,
                    limits=self.swim_limits)

    def _leave_water(self, position, seconds):
        """Sans ``seconds``, ``leave_water`` mène tous ses essais, puis tient la tête hors de l'eau pendant
        ``SwimLimits.afloat_seconds`` (20 s)."""
        swimmer = self._swimmer(ScreenSwimmer)
        try:
            swimmer.leave(position, seconds)
        except InputRefused as error:
            if getattr(error, "emitted", False) and error.code in RISE_AFTER:
                self.risen = True  # le nageur a déjà tenté cette remontée (``ScreenSwimmer._rise_after``)
                if swimmer.reason in ("stopped", "focus_lost"):  # coupée à son tour : ce motif l'emporte
                    self.cut = swimmer.reason
            raise
        finally:
            self.cut, self.head_out = self.cut or swimmer.cut, swimmer.head_out
            self.swim, self.in_water = swimmer.report(), swimmer.in_water
        self.shore = swimmer.shore
        if swimmer.status in ("landed", "uncertain"):
            return self._done(swimmer.status, swimmer.reason)
        return self._done("stopped", swimmer.reason)

    # -- réconciliation ----------------------------------------------------------------------------------------------

    def reconcile(self):
        """Reprend la preuve par des lectures seules, postérieures à cet instant. Rien n'a été pressé : issue connue."""
        self.passive, self.cut, self.since = True, None, self.clock()
        if not self.pressed or self.proof is None:
            return self._done("stopped", self.reason)
        return self.proof()

    # -- entrées et lectures -----------------------------------------------------------------------------------------

    def _done(self, status, reason):
        self.status, self.reason = status, reason
        return self

    def _use_plan(self, label):
        return replace(plan_keytap(self.profile, "key.use"), label=label)

    def _press_use(self, label, proof):
        """L'unique impulsion de ``key.use``, puis sa preuve, gardée pour la réconciliation."""
        plan, self.proof = self._use_plan(label), proof
        self._emit(lambda: self.inputs.run(plan))
        proof()

    def _emit(self, send):
        try:
            self.since = send().ended_at
        except InputRefused as error:
            self.pressed = getattr(error, "emitted", False)
            if self.pressed:
                self.in_boat = None
            raise
        self.pressed = True

    def _wait(self, seconds):
        self.inputs.wait_guarded(seconds, emitted=True)

    def _guarded(self, read, blank):
        """Lecture ; illisible : ``blank``. Arrêt d'urgence et focus perdu remontent toujours."""
        self.readings += 1
        try:
            return read()
        except (Stopped, FocusLost) as error:
            self.cut = "focus_lost" if isinstance(error, FocusLost) else "stopped"
            raise
        except Uncertain:
            return blank(self.clock())

    def _read(self):
        return self._guarded(self.reader.read, SwimReading)

    def _read_sight(self):
        return self._guarded(lambda: self.scan(self.since), BoatSight)

    def _sight(self, start=None, named=False):
        """Lecture complète exigée avant l'appui ; ``start`` : position dont le joueur ne doit pas avoir bougé.
        ``named`` : dernière avant un clic « utiliser », le bloc visé est nommé juste avant elle (C9)."""
        self.naming = named
        try:
            sight = self._read_sight()
        finally:
            self.naming = False
        if not sight.usable:
            raise BoatRefused("unreadable", "vue de jeu ou position non lues.")
        if start is not None and math.dist(sight.position, start) > POSITION_ERROR:
            raise BoatRefused("moved", "la position a changé pendant le regard.")
        return sight

    @staticmethod
    def _clickable(sight):
        """Dernière garde avant un clic « utiliser » (C9) : le bloc visé est lu, et ne réagirait pas."""
        if sight.interactive:
            code = sight.aim or "interactive_target"
            raise BoatRefused(code, CLICK_REFUSALS[code])

    def _show(self, start, named=False):
        """``show(point)`` de ``boat_rider`` (C5) : regard prouvé vers ``point``, puis lecture complète, joueur resté à
        ``start``. Entité non lue : refus, jamais « rien ». ``named`` : voir ``_sight``."""
        def show(point):
            self.look(*angles_to(eye_of(start), point))
            sight = self._sight(start, named)
            if not sight.entity_known:
                raise BoatRefused("entity_unreadable", "ligne de l'entité visée non lue.")
            return sight
        return show


# -- raccordement à ``ScreenControl`` ---------------------------------------------------------------------------------

def _click_refusal(block, kind, aimed):
    """Motif qui interdit un clic d'après le bloc visé, ou ``None`` : rien de visé, bloc plein ordinaire ou plante
    d'eau. ``block``, ``kind`` : ``(lu, valeur)`` de la lecture complète, qui ne nomme que les stations ; ``aimed`` :
    ``(bloc, identifiant)`` de la lecture réduite, retenu seulement si les deux désignent la même case."""
    (block_read, cell), (kind_read, name) = block, kind
    if not (block_read and kind_read):
        return "target_unread"
    if cell is None:
        return None if name is None else "target_unread"
    if name is None and aimed is not None and aimed[0] == tuple(cell):
        name = aimed[1]
    if name is None:
        return "target_unread"
    if interactive(name):
        return "interactive_target"
    return None if plain(name) or name in WATER_PLANTS else "target_doubtful"


def boat_sight(control, read, aimed=None):
    """``BoatSight`` d'une lecture complète (``ScreenRead``). ``aimed`` : ce que nomme la lecture réduite qui la précède
    (``aimed_block``) ; sans elle, tout bloc qui n'est pas une station reste non lu."""
    f3 = getattr(read, "f3", None)

    def value(name):
        field = getattr(f3, name, None)
        return (True, field.value) if field is not None and field.ok else (False, None)

    known, position = value("position")
    entity_known, entity = value("target_entity")
    fluid_known, fluid = value("target_fluid")
    why = _click_refusal(value("target_block"), value("target_type"), aimed)
    water = tuple(fluid[0]) if fluid_known and fluid is not None and fluid_kind(fluid[1]) == WATER else None
    line = getattr(f3, "target_entity", None)
    masked = getattr(line, "quality", None) is Quality.MASKED
    return BoatSight(read.observation.captured_at, control._game_view(read), tuple(position) if known else None,
                     entity_known, entity, water, why is not None,
                     held_from_hotbar(getattr(read, "hotbar", None)), _slots(getattr(read, "hotbar", None)),
                     masked, masked and line.evidence == ENTITY_CUT, why)


def _slots(hotbar):
    """Barre rapide lue : ``(objet, quantité)`` par case, ``None`` si l'un des deux n'est pas lu."""
    out = []
    for slot in () if hotbar is None else hotbar.slots:
        if slot.item.ok and slot.item.value is None:
            out.append((None, 0))
        else:
            whole = slot.item.ok and slot.count.ok and type(slot.count.value) is int
            out.append((slot.item.value, slot.count.value) if whole else None)
    return tuple(out)


def run_boat(control, action, before, *, make=ScreenBoater, request=None, **options):
    """Exécute une capacité du bateau. ``control.last_boat`` garde le compte rendu, même après une interruption ;
    ``control.boat`` : bateau posé et prouvé par la session. ``make``, ``request(bateau)`` et ``options`` : autre
    demande menée par le même circuit (``screen_sail``)."""
    control.last_boat = control.boater = None
    if control.zone is None:
        raise InputRefused("zone_unknown", "zone_unknown : la zone de la session n'est pas connue du backend.")
    if control.fluids.dimension not in (None, before.reading.dimension):
        raise InputRefused("other_dimension", "other_dimension : l'eau vue est dans une autre dimension.")
    reader = control.swim_reader
    if reader is None:
        if control._tracker is None:
            control._tracker = ScreenTracker(control.observer)
        control._tracker.layout = None
        reader = WaterReader(control._tracker, control.observer, control.inputs.clock)

    def look(yaw, pitch):
        found = control.look_by(to=(yaw, pitch))
        if found.status != "aligned":  # une rotation, même non prouvée, ne change pas le monde
            raise BoatRefused(f"look_{found.status}", f"regard vers le bateau ou l'eau : {found.reason}.")
        if control._tracker is not None:
            control._tracker.layout = None

    def scan(since):
        # Bloc visé nommé d'abord : la lecture complète reste la dernière avant l'appui. Jamais après lui (C9).
        aimed = aimed_block(control) if control.boater.naming else None
        return boat_sight(control, control.observer.observe_report(not_before=max(0.0, since)), aimed)

    survival = control.__dict__.get("survival_limits")
    control.boater = make(
        control.inputs, reader, scan, look, control.observer.profile, control.terrain, control.fluids,
        zone_ok=lambda position: control.zone.contains(position, control.swim_limits.zone_margin),
        gain=lambda: control.calibration().yaw.degrees_per_count, look_limits=control._look_limits(),
        boat=control.boat, dimension=before.reading.dimension, entries=control.entry_banks,
        min_health=(survival if isinstance(survival, SurvivalLimits) else DEFAULT_SURVIVAL).min_health,
        limits=control.boat_limits, swim_limits=control.swim_limits, **options)
    requests = {"place_boat": lambda found: found.place(action.target), "board_boat": ScreenBoater.board,
                "leave_boat": lambda found: found.leave(action.quantity)}
    _follow(control, action, request or requests[action.label])
    if action.label == "board_boat" and control.boat is not None and control.boat.aboard:
        shore = boarding_shore(control.terrain, control.fluids, before.reading, control.boat)
        if shore is not None:
            kept = [known for known in control.entry_banks if known.feet != shore.feet]
            control.entry_banks = (shore, *kept)[:ENTRY_KEPT]


def boarding_shore(terrain, fluids, reading, boat):
    """Berge d'où le joueur vient d'embarquer, retenue comme une case d'entrée à la nage : il y était posé, son sol n'a
    pas à être vu. ``None`` : il n'était pas posé contre une eau de surface vue."""
    position, level = reading.position, boat.at[1]
    if reading.stationary is not True or position is None or abs(position[1] - round(position[1])) > 0.05:
        return None
    feet = math.floor(position[0]), round(position[1]), math.floor(position[2])
    waters = [(feet[0] + dx, level, feet[2] + dz) for dx, dz in SIDES]
    found = [Shore(water, feet, "entry") for water in waters if swimmable(terrain, fluids, water[::2], level)]
    return min((shore for shore in found if entry_open(terrain, fluids, shore)), default=None,
               key=lambda shore: math.dist(center(shore.water_column), boat.near))


def _follow(control, action, request):
    boater = control.boater
    try:
        boater.perform(request)
    finally:
        control.last_boat, control.boat = boater.report(), boater.boat
        control._journal("verification", action.label, boater.reason or boater.status,
                         f"{action.label} : {boater.status}, à bord : {boater.in_boat}, {boater.readings} lectures.")
    if boater.status == "uncertain":
        raise Uncertain(f"{action.label} non prouvé ({boater.reason}) : relire sans renvoyer.")


def reopen_boat(control):
    """Avant une réconciliation : le joueur a pu bouger depuis la preuve. Une pose prouvée le reste, de même qu'un
    passager lu à bord ou descendu (C5) : sa place ne se relit pas sans tourner le regard."""
    if control.boater is not None and control.boater.status not in ("placed", "loaded", "rider_aboard", "unloaded"):
        control.boater.status = "interrupted"


def boat_proven(control, action, after):
    """Preuve pour ``Engine.confirm`` : la lecture distincte du moteur ne contredit pas l'issue. Demande interrompue ou
    rouverte : même preuve, reprise par des lectures seules."""
    boater, reading = control.boater, after.reading
    if boater is None:
        raise Uncertain("La demande de bateau n'a pas été menée par cette session.")
    if boater.status in OPEN:
        _follow(control, action, ScreenBoater.reconcile)
        return
    if boater.status == "boarded" and not seat_height(reading.position[1], boater.boat.at[1], boater.boat.kind,
                                                      boater.limits):
        raise Uncertain("Le joueur n'est pas relu assis dans le bateau ; relire, aucun renvoi.")
    if boater.status == "landed" and (reading.stationary is not True
                                      or abs(reading.position[1] - boater.shore.feet[1]) > 0.05):
        raise Uncertain("Le joueur n'est pas relu posé à la hauteur de la berge ; relire, aucun renvoi.")


__all__ = ["BOAT_CAPABILITIES", "ScreenBoater", "boat_proven", "boat_sight", "reopen_boat", "run_boat"]
