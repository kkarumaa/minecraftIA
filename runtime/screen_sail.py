"""Bateau au backend écran : ``sail_segment`` et ``recover_boat`` (tâche A6, docs/eau-et-bateaux.md). Les décisions sont
dans ``minecraftia.sail`` ; le circuit (compte rendu, réconciliation, classement des interruptions) est celui de
``ScreenBoater``.

- Navigation : maintiens courts et surveillés de ``key.forward``, ``key.left``, ``key.right``, entre lesquels tout est
  relâché. Le cap vient du déplacement lu, jamais du regard. Tout arrêt laisse le joueur assis, touches relâchées.
- Reprise : seul le bateau que la session a posé et prouvé est frappé. **Chaque** coup suit une lecture qui le montre
  à la place attendue. Exception (décision du joueur, 2026-12-24) : celui que le joueur vient de quitter, quand la
  ligne d'entité est masquée ou sortie de l'écran (``_break_unseen``).
  Bateau disparu : succès seulement si la barre rapide en montre un de plus.
- Arrêt d'urgence, focus perdu, envoi en échec : tout est relâché, **aucune** entrée ne suit. La réconciliation relit
  où est le joueur (bateau, eau ou sol) et ce que contient la barre, sans rien presser.
"""

import math
from dataclasses import replace

from runtime.screen_boat import OPEN, ScreenBoater, boat_proven, run_boat
from runtime.screen_swim import ScreenSwimmer

from minecraftia.block_place import angles_to
from minecraftia.boat import (
    IN_WATER,
    LANDED,
    ON_BOAT,
    RAFT,
    SEATED,
    BoatRefused,
    LeaveWatch,
    boat_entities,
    eye_of,
    seat_height,
)
from minecraftia.boat_chest import left_behind, strike_refusal
from minecraftia.boat_rider import (
    SURVEY_TOLERANCE,
    clear_refusal,
    dock_limits,
    docking,
    find_place,
    hull_before,
    hull_top,
    rider_refusal,
    surveyable,
)
from minecraftia.sail import DEFAULT_SAIL_LIMITS, Helm, beside, dock_point, dock_shore, gained, lane_refusal, worn
from minecraftia.screen_input import plan_smooth_look, resolve_binding
from minecraftia.state import Uncertain
from minecraftia.swim import (
    ARRIVED,
    HEAD_OUT,
    SURFACE,
    SwimRefused,
    center,
    column_of,
    flat,
    head_out,
    known_banks,
    locate,
    surface_level,
    swimmable,
)

SAIL_CAPABILITIES = ("sail_segment", "recover_boat")
NOWHERE = 1e6  # coordonnée qu'aucune lecture n'atteint


class ScreenSailer(ScreenBoater):
    """Une demande de navigation ou de reprise. ``pitch_gain()`` : degrés de tangage par count de souris."""

    def __init__(self, *args, pitch_gain=None, sail_limits=DEFAULT_SAIL_LIMITS, **options):
        super().__init__(*args, **options)
        self.pitch_gain, self.sail_limits = pitch_gain or self.gain, sail_limits
        self.why = self.last = self.health = self.swimmer = None
        self.level, self.seen_at, self.hits, self.strokes = None, -math.inf, 0, 0
        self.helm = None
        self.left = None  # bateau laissé (coffre non prouvé vide, place non prouvée libre) : objet et place
        self.clear = None  # C5 : ``(instant, place)`` du dernier examen qui montre le bateau sans passager

    def report(self):
        return {**super().report(), "hits": self.hits, "strokes": self.strokes, "left": self.left}

    def _press(self, codes, step, seconds, label):
        """Maintien surveillé ; un refus après un premier appui n'est jamais « sans entrée »."""
        before = self.pressed
        try:
            self._emit(lambda: self.inputs.hold_during(codes, step, max_seconds=seconds, label=label))
        finally:
            self.pressed = self.pressed or before

    # -- navigation (BAT-04) -----------------------------------------------------------------------------------------

    def sail(self, column):
        """Mène le bateau droit au centre de la case d'eau ``column`` ; si elle touche une berge connue au ras de
        l'eau, jusque contre cette berge."""
        boat, limits, column = self.boat, self.sail_limits, tuple(column)
        if boat is None or not boat.aboard:
            raise BoatRefused("not_aboard", "le joueur n'est pas dans le bateau de la session.")
        if boat.dimension != self.dimension:
            raise BoatRefused("other_dimension", "le bateau est dans une autre dimension.")
        keys = {name: resolve_binding(self.profile, f"key.{name}") for name in ("forward", "left", "right")}
        seat = self._seated(boat)
        level = self.level = surface_level(self.terrain, self.fluids, seat)
        shores = known_banks(self.terrain, self.fluids, seat, level, self.entries)
        shore = dock_shore(shores, column, level, seat)
        limits = docking(boat, limits)
        end = center(column) if shore is None else dock_point(shore, limits)
        if not self.zone_ok((end[0], seat[1], end[1])):
            raise BoatRefused("out_of_zone", "l'arrivée sort de la zone autorisée.")
        code = lane_refusal(self.terrain, self.fluids, seat, end, level, shore=shore, limits=limits)
        if code is not None:
            raise BoatRefused(code, "le trajet n'est pas de l'eau vue avec sa marge de chaque côté.")
        self.last, self.seen_at = seat, self.clock()
        self.proof = lambda: self._reread(self.boat, level)
        helm = self.helm = Helm(end, level, shore=shore, banks=() if shore is None else beside(shores, shore),
                                bow=boat.bow, limits=limits, boat_limits=dock_limits(boat, self.limits))
        self._see(helm)
        reason = self._steer(helm, keys)
        self._settle_seat(boat, level, "arrived" if reason == ARRIVED else "stopped", reason)

    def _steer(self, helm, keys):
        limits, turns, stalls = self.sail_limits, 0, 0
        deadline = self.clock() + limits.seconds
        while self.why is None:
            if helm.position is None:
                self._coast(helm, limits.poll)
                continue
            if helm.reached:
                self._coast(helm, limits.glide_seconds, slow=True)
                if self.why is None and helm.reached:
                    return ARRIVED
                continue
            if self.clock() > deadline or self.strokes >= limits.max_strokes:
                return "timeout"
            if helm.lost(self.clock()):
                return "no_progress"
            if lane_refusal(self.terrain, self.fluids, helm.position, helm.end, self.level, shore=helm.shore,
                            started=True, limits=limits) is not None:
                return "off_lane"
            order = helm.order()
            if not order.forward and not order.turn:
                self._coast(helm, limits.window)
                continue
            if order.turn:
                turns += 1
                if turns > limits.max_turns:
                    return "heading_lost"
            elif helm.heading is not None:
                turns = 0
            # Cap inconnu : partir de l'arrêt aussi, sinon l'impulsion montre l'ancien élan et non le cap.
            if (order.wide or helm.heading is None) and helm.speed > limits.slow:
                self._coast(helm, limits.glide_seconds, slow=True)
                if self.why is not None:
                    break
            before = flat(helm.position)
            self._stroke(helm, order, keys)
            if helm.tracked:  # le cap se lit : inutile d'attendre un déplacement
                until = self.clock() + limits.damp
                while order.wide and self.why is None and self.clock() < until \
                        and abs(helm.pending(self.clock())) > limits.tolerance:
                    self._coast(helm, limits.poll)
            elif order.turn:
                helm.forget()
                self._coast(helm, limits.damp if order.wide else limits.settle)
                if order.wide:
                    helm.forget()  # l'élan restant suit encore l'ancien cap : une impulsion montrera le nouveau
            elif order.forward < limits.settle:
                self._coast(helm, limits.window)
            if order.forward:
                stalls = stalls + 1 if math.dist(before, flat(helm.position)) < limits.stall_move else 0
                if stalls >= limits.max_stalls and not helm.reached:
                    return "no_progress"
        return self.why

    def _stroke(self, helm, order, keys):
        """Un maintien : avance et rotation relâchées chacune à son heure, ou toutes au premier motif d'arrêt."""
        side = keys["right" if order.turn > 0 else "left"]
        spans = {keys["forward"]: order.forward, side: abs(order.turn)}
        codes, began = tuple(code for code, seconds in spans.items() if seconds), self.clock()

        def step():
            self._see(helm)
            if self.why is not None:
                return None
            return {code for code in codes if self.clock() - began < spans[code]} or None

        self.strokes += 1
        self._press(codes, step, max(spans.values()) + 1.0, "sail_segment")
        if order.turn:
            helm.spin(self.clock(), order.turn)
            self._see(helm)
        self.in_boat = None  # à relire à la fin (``_settle_seat``), même après une coupure entre deux maintiens

    def _coast(self, helm, seconds, slow=False):
        """Lectures sans aucune touche ; ``slow`` : jusqu'à l'arrêt du bateau."""
        until = self.clock() + seconds
        while self.why is None and self.clock() < until:
            self._wait(self.sail_limits.poll)
            self._see(helm)
            if slow and helm.position is not None and len(helm.seen) > 2 \
                    and max(helm.speed, helm.pace) < self.sail_limits.slow:
                return

    def _see(self, helm):
        """Une lecture et ses gardes : lisible, dans la zone, sans dégât, à la hauteur assise sur l'eau de départ."""
        reading, now = self._read(), self.clock()
        if not reading.usable:
            self.why = self.why or ("unreadable" if now - self.seen_at > self.sail_limits.blind_max else None)
            return
        self.seen_at, self.last = reading.at, reading.position
        helm.add(reading.at, reading.position, reading.yaw)
        hurt = reading.health is not None and self.health is not None and reading.health < self.health
        self.health = self.health if reading.health is None else reading.health
        if not self.zone_ok(reading.position):
            self.why = "out_of_zone"
        elif hurt:
            self.why = "damage"
        elif reading.health is not None and reading.health < self.min_health:
            self.why = "low_health"
        elif not seat_height(reading.position[1], self.level, self.boat.kind, self.limits):
            self.why = "height_changed"

    # -- où est le joueur (BAT-07) -----------------------------------------------------------------------------------

    def _where(self, boat, level):
        """Bateau, eau ou sol, par deux lectures concordantes espacées et sans entrée ; ``None`` : non établi."""
        # Hauteur assise seulement : ni la dernière position lue, ni le déplacement ne disent où est le joueur.
        height = level + (self.limits.seat_raft if boat.kind == RAFT else self.limits.seat_boat)
        seat = NOWHERE, height, NOWHERE
        shores = known_banks(self.terrain, self.fluids, self.last, level, self.entries)
        watch = LeaveWatch(seat, level, boat.kind, shores,
                           lambda column: swimmable(self.terrain, self.fluids, column, level), -math.inf, self.limits)
        until = self.clock() + self.limits.leave_seconds
        while self.clock() < until:
            reading = self._read()
            watch.step(reading)
            if reading.usable:
                self.last = reading.position
                if watch.last() is not None:
                    return watch.last()
            self._wait(self.limits.poll)
        return None

    def _settle_seat(self, boat, level, status, reason):
        """Clôt une navigation d'après le joueur **relu** : assis, tombé à l'eau, à terre, ou non établi."""
        self.in_boat = self.in_water = None
        state = self._where(boat, level)
        if state is None:
            return self._done("uncertain", "seat_unproven")
        self.in_boat, self.in_water = state == SEATED, state == IN_WATER
        helm = self.helm
        tracked = helm is not None and helm.tracked and status != "interrupted" and reason != "interrupted"
        bow = helm.heading + helm.pending(helm.seen[-1][0]) if tracked else None
        boat = replace(boat, bow=bow)
        if state == SEATED:
            self.boat = replace(boat, aboard=True, near=flat(self.last))
            return self._done(status, reason)
        self.boat = replace(boat, aboard=False, near=flat(self.last))
        return self._done("stopped", {IN_WATER: "fell_in_water", LANDED: "left_boat", ON_BOAT: "on_boat"}[state])

    def _reread(self, boat, level):
        return self._settle_seat(boat, level, "stopped", "interrupted")

    # -- reprise (BAT-06) --------------------------------------------------------------------------------------------

    def recover(self):
        """Casse le bateau de la session et le prouve revenu en inventaire. À portée seulement, à terre ou dans l'eau :
        l'appelant s'en rapproche. Bateau déjà cassé par la session : lectures seules."""
        boat = self.boat
        if boat is None:
            raise BoatRefused("no_session_boat", "aucun bateau posé et prouvé par cette session.")
        if boat.dimension != self.dimension:
            raise BoatRefused("other_dimension", "le bateau est dans une autre dimension.")
        code = resolve_binding(self.profile, "key.attack")
        reading = self._read()
        if not reading.usable:
            raise BoatRefused("unreadable", "position illisible.")
        if boat.aboard:
            if seat_height(reading.position[1], boat.at[1], boat.kind, self.limits):
                raise BoatRefused("still_aboard", "le joueur est dans le bateau.")
            self.boat = boat = replace(boat, aboard=False)
        self.in_boat = False
        if not boat.broken:  # avant le regard, et de nouveau avant chaque coup (``_break``)
            self._rider_guard(rider_refusal(boat))
            self._chest_guard(boat)
        # Debout sur la coque (reprise après une coupure) : l'eau est dessous. Pris pour un nageur, le joueur sautait
        # entre deux coups et le bateau se réparait (vu en jeu).
        perched = self._perched(reading.position)
        self.in_water = (False if perched
                         else locate(self.terrain, self.fluids, reading.position, None, self.entries)[0])
        try:
            if self.in_water is True:
                self._start_afloat(reading.position)
            if not boat.broken and not self._break(boat, code):
                return self
            if perched:
                self._fallen()
            self._collected()
        except BoatRefused as refusal:
            if not self.pressed:
                raise
            self._done("stopped", refusal.code)
        finally:
            self.in_boat = False
            if self.swimmer is not None:
                self.cut, self.head_out = self.cut or self.swimmer.cut, self.swimmer.head_out
        return self

    def _perched(self, position):
        """Joueur debout sur la coque du bateau de la session, au-dessus de l'eau."""
        boat, limits = self.boat, self.limits
        top = boat.at[1] + limits.float_height + limits.height
        if boat.broken or abs(position[1] - top) > limits.top_tolerance or math.dist(flat(position), boat.near) > 1.2:
            return False
        shores = known_banks(self.terrain, self.fluids, position, boat.at[1], self.entries)
        return column_of(position) not in {shore.column for shore in shores}

    def _fallen(self):
        """Le bateau cassé ne porte plus le joueur : resté au bord de la berge, ou tombé à l'eau et maintenu à flot."""
        until, last = self.clock() + self.sail_limits.settle, None
        while self.clock() < until:
            reading = self._read()
            if reading.usable:
                last = reading.position
                if last[1] < self.boat.at[1] + SURFACE:
                    self.in_water = True
                    return self._start_afloat(last)
            self._wait(self.sail_limits.poll)
        if last is None:
            self.in_water = None

    def _start_afloat(self, position):
        self.swimmer = self._swimmer(ScreenSwimmer)
        try:
            self.swimmer._begin(position)
        except SwimRefused as error:
            raise BoatRefused(error.code, str(error)) from error

    def _float(self):
        """Tête hors de l'eau avant chaque visée d'un nageur (EAU-07). Déjà lue nettement hors de l'eau : aucun appui.
        Le saut systématique prenait 0,14 s, pendant lesquelles le bateau se réparait autant que le coup l'usait (vu en
        jeu : 20 coups sans le casser)."""
        if self.swimmer is None or self.passive:
            return
        reading = self.swimmer._read()
        if (reading.usable and self.swimmer.level is not None
                and head_out(reading.position, self.swimmer.level, self.sail_limits.float_margin)):
            self.swimmer.last, surfaced = reading, HEAD_OUT
        else:
            self.pressed = True
            surfaced = self.swimmer.float_up()
        why = self.swimmer.safety.step(self.swimmer.last, self.clock())
        if surfaced != HEAD_OUT or why is not None:
            raise BoatRefused(why or surfaced, "nage arrêtée pendant la reprise du bateau.")

    def _break(self, boat, code):
        """Vrai une fois le bateau disparu, là où il vient d'être frappé."""
        try:
            return self._break_seen(boat, code)
        except BoatRefused as refusal:
            if refusal.code != "entity_unreadable" or not self._just_left(self.boat):
                raise
            self.left = None
            return self._break_unseen(code)

    def _just_left(self, boat):
        """Le joueur vient-il d'en descendre ? Jamais vrai d'un bateau qui a reçu un animal de la session."""
        return (boat.left_at is not None and boat.rider is None
                and 0 <= self.clock() - boat.left_at <= self.sail_limits.just_left)

    def _break_unseen(self, code):
        """Coups sur le bateau tout juste quitté, ligne d'entité masquée. Dès qu'elle se lit, elle fait foi : une
        créature arrête tout. Le coffre reste exigé vide. Le bateau cassé ne se voit pas non plus :
        il est tenu pour cassé un coup après l'usure qui le casse (``sail.worn``), et le succès reste à prouver par la
        barre rapide."""
        boat, limits = self.boat, self.sail_limits
        point = boat.near[0], hull_top(boat.at[1], self.limits), boat.near[1]
        struck, spent, leaned = [], False, False
        while self.hits < limits.max_hits and not spent:
            self._float()
            reading = self._read()
            if not reading.usable or math.dist(eye_of(reading.position), point) > limits.hit_reach:
                raise BoatRefused("out_of_reach" if reading.usable else "unreadable", "bateau hors de portée.")
            sight = self._aimed(point, masked=True)
            if not boat.slots:
                if not any(slot is not None for slot in sight.slots):
                    raise BoatRefused("hotbar_unreadable", "barre rapide non lue : la reprise ne serait pas prouvable.")
                self.boat = boat = replace(boat, slots=sight.slots)
                self.proof = self._collected
            if self.hits and gained(boat.slots, sight.slots, boat.item):
                self.boat = replace(boat, broken=True)
                return True
            if sight.entity_known and sight.entity is None:
                if not self.hits:
                    raise BoatRefused("boat_not_found", "le bateau n'est plus à sa place : dérive possible.")
                self.boat = replace(boat, broken=True)
                return True
            if sight.entity_known and sight.entity not in boat_entities(boat.item):
                self._rider_guard("boat_occupied")
            if not self._just_left(boat):
                raise BoatRefused("entity_unreadable", "entité visée non lue, bateau quitté depuis trop longtemps.")
            self._chest_guard(boat, (point[0], point[2]))
            if not leaned:
                leaned = True
                self._lean(boat.near)
                continue  # la vue a changé : le bateau est visé de nouveau
            spent = worn(struck) > limits.strength
            self._hit(code)
            struck.append(self.clock())
        if not spent:
            self._done("stopped", "not_broken")
            return False
        self.boat = replace(boat, broken=True)
        return True

    def _break_seen(self, boat, code):
        """Coups bornés, chacun après une lecture qui montre le bateau."""
        limits, entities = self.sail_limits, boat_entities(boat.item)
        point, sight = self._spot(boat)
        if not any(slot is not None for slot in sight.slots):
            raise BoatRefused("hotbar_unreadable", "barre rapide non lue : la reprise ne serait pas prouvable.")
        self.boat = boat = replace(boat, near=(point[0], point[2]), slots=sight.slots)
        self.proof, leaned = self._collected, False
        for _ in range(2 * limits.max_hits):  # une dérive suivie coûte une visée, pas un coup
            if self.hits >= limits.max_hits:
                break
            self._float()
            sight = self._aimed(point)
            if sight.entity not in entities:
                if self.hits and gained(boat.slots, sight.slots, boat.item):
                    self.boat = replace(boat, broken=True)
                    return True
                if sight.entity is not None:
                    self._rider_guard("other_entity")  # passager ou créature sur le rayon du coup
                try:
                    point, _ = self._spot(boat)  # il a pu dériver entre deux coups
                except BoatRefused as refusal:
                    if refusal.code != "boat_not_found" or not self.hits:
                        raise
                    self.boat = replace(boat, broken=True)
                    return True
                self.boat = boat = replace(boat, near=(point[0], point[2]))
                continue
            if clear_refusal(self.clear, self.clock(), (point[0], point[2])) is not None:
                boat, point = self._unridden(boat, point)  # ce regard a bougé : le bateau est visé de nouveau
                continue
            self._chest_guard(boat, (point[0], point[2]))
            self._rider_guard(rider_refusal(boat))
            if not leaned:
                leaned = True
                self._lean(boat.near)
                continue  # la vue a changé : le bateau est visé de nouveau
            self._hit(code)
        self._done("stopped", "not_broken")
        return False

    def _unridden(self, boat, point):
        """Place du passager lue libre en entier (C5), ou refus : bateau laissé et signalé."""
        def show(aim):
            self._float()
            return self._aimed(aim, SURVEY_TOLERANCE)
        place, reading = (point[0], point[2]), self._read()
        if boat.rider is None and reading.usable and not surveyable(eye_of(reading.position), boat, place, self.limits):
            # Dessus de la coque hors de portée (vu en jeu) : l'examen n'y verrait rien. La coque vient d'être lue,
            # première entité sur ce regard : seule elle recevra le coup.
            self.clear = self.clock(), place
            return boat, point
        try:
            found = find_place(show, boat, place, self.limits)
        except BoatRefused:
            self.left = left_behind(boat)
            raise
        if found.creatures:
            self._rider_guard("boat_occupied")
        self.clear = self.clock(), found.center
        self.boat = boat = replace(boat, near=found.center)
        return boat, (found.center[0], point[1], found.center[1])

    def _rider_guard(self, code):
        """Un bateau occupé, ambigu ou non lu n'est jamais frappé (C5) : il est laissé et signalé."""
        if code is not None:
            self.left = left_behind(self.boat)
            raise BoatRefused(code, "la place du passager n'est pas prouvée libre : aucun coup, bateau laissé.")

    def _chest_guard(self, boat, point=None):
        """Un bateau dont le coffre n'est pas prouvé vide n'est jamais frappé (C4) : il est laissé et signalé."""
        code = strike_refusal(boat, self.clock(), point)
        if code is not None:
            self.left = left_behind(boat)
            raise BoatRefused(code, "le coffre du bateau n'est pas prouvé vide : aucun coup, bateau laissé.")

    def _hit(self, code):
        """Un seul clic court, juste après la lecture qui montre le bateau."""
        until, keys = self.clock() + self.sail_limits.min_tap, {code}
        if self.swimmer is not None:  # saut tenu pendant le coup : la tête reste sortie sans temps de plus
            keys.add(resolve_binding(self.profile, "key.jump"))

        def step():
            left = until - self.clock()
            if left <= 0:
                return None
            self.inputs.sleep(min(0.01, left))
            return keys
        self.hits += 1
        self._press(tuple(keys), step, 1.0, "recover_boat")
        self._wait(self.sail_limits.hit_wait)

    def _spot(self, boat):
        """``(point visé, lecture)`` : le bateau à sa dernière place connue, sinon à un bloc de là. Vu de deux côtés
        opposés ou voisins sans l'être au milieu, il ne se distingue pas d'un autre : aucun coup."""
        entities, step = boat_entities(boat.item), self.limits.search
        middle = boat.at[1] + self.limits.float_height + self.limits.height / 2
        if not self.zone_ok((boat.near[0], middle, boat.near[1])):
            raise BoatRefused("out_of_zone", "le bateau est hors de la zone autorisée.")
        # C5 : dessus de la coque visé en son centre. Le rayon traverse d'abord la place du passager : lire le bateau
        # prouve qu'aucune créature n'y est.
        found, tried, top, creature, unread = [], 0, hull_top(boat.at[1], self.limits), None, None
        for dx, dz in ((0.0, 0.0), (step, 0.0), (-step, 0.0), (0.0, step), (0.0, -step)):
            point = boat.near[0] + dx, top, boat.near[1] + dz
            self._float()
            reading = self._read()
            if not reading.usable or math.dist(eye_of(reading.position), point) > self.sail_limits.hit_reach:
                if (dx, dz) == (0.0, 0.0):
                    raise BoatRefused("out_of_reach" if reading.usable else "unreadable", "bateau hors de portée.")
                continue
            tried += 1
            try:
                sight = self._aimed(point)
            except BoatRefused as refusal:
                if tried == 1 or refusal.code != "entity_unreadable":
                    raise
                unread = refusal  # à côté seulement : la berge, dont les étiquettes poussent la ligne hors de l'écran
                continue
            if sight.entity in entities:
                if tried == 1:
                    return point, sight
                found.append((point, sight))
            elif sight.entity is not None:
                creature = sight.entity
        if creature is not None and (found or self._hull_seen(boat, (boat.near[0], top, boat.near[1]))):
            self._rider_guard("boat_occupied")
        # Après un coup, sa place relue vide suffit : un bateau ne dérive pas d'un bloc entre deux lectures.
        if unread is not None and (found or not self.hits):
            raise unread
        if len(found) > 1:
            raise BoatRefused("ambiguous_boat", "plusieurs places montrent un bateau.")
        if not found:
            raise BoatRefused("boat_not_found", "le bateau n'est plus à sa place : dérive possible.")
        return found[0]

    def _hull_seen(self, boat, point):
        """La coque se voit-elle devant la créature lue à la place du bateau ?"""
        reading = self._read()
        if not reading.usable:
            raise BoatRefused("unreadable", "position illisible.")
        return hull_before(self._aimed, eye_of(reading.position), boat, point) is not None

    def _aimed(self, point, tolerance=None, *, masked=False):
        """Regard prouvé vers ``point`` (un nageur ne s'immobilise pas), puis lecture complète neuve."""
        limits = self.sail_limits
        floor, slack = tolerance, limits.survey_slack
        if tolerance is None:
            floor, slack = limits.aim_tolerance, limits.aim_slack
        for _ in range(self.limits.max_turns + 1):
            reading = self._read()
            if not reading.usable or reading.pitch is None:
                raise BoatRefused("unreadable", "regard illisible.")
            # Nageur contre la coque : il oscille, mais elle remplit la vue (vu en jeu) ; la lecture la nomme.
            gap = max(0.5, math.dist(eye_of(reading.position), point))
            tolerance = max(floor, math.degrees(math.atan2(slack, gap)))
            yaw, pitch = angles_to(eye_of(reading.position), point)[:2]
            gaps = (yaw - reading.yaw + 180.0) % 360.0 - 180.0, pitch - reading.pitch
            if max(map(abs, gaps)) <= tolerance:
                break
            top = self.limits.max_turn
            counts = [round(max(-top, min(top, gap)) / gain())
                      for gap, gain in zip(gaps, (self.gain, self.pitch_gain), strict=True)]
            if any(counts):
                self.inputs.run(plan_smooth_look(*counts, profile=self.profile, limits=self.look_limits))
            self._wait(self.swim_limits.look_settle)
        else:
            raise BoatRefused("look_unaligned", "regard vers le bateau non obtenu.")
        self.since = self.clock()
        sight = self._read_sight()
        named = sight.entity_known or masked and sight.entity_hidden
        if not sight.usable or not named or sight.at < self.since:
            raise BoatRefused("entity_unreadable", "entité visée non lue : aucun coup.")
        return sight

    def _lean(self, spot):
        """Avant le premier coup, avance accroupi jusqu'au bord de la berge, contre le bateau. L'objet jaillit puis
        coule : il n'est à portée qu'un quart de seconde environ, et du milieu du bloc il échappait une fois sur deux
        (vu en jeu). Les pieds dépassent d'``overhang`` au plus : la berge porte encore le joueur une fois le bateau
        disparu. Sans effet ailleurs que debout sur un sol, ou si « s'accroupir » bascule."""
        mode, limits, start = self.profile.sneak_toggle, self.sail_limits, self._read()
        if not mode.ok or mode.value or not start.usable or start.yaw is None or self._perched(start.position) \
                or start.position[1] < self.boat.at[1] + 0.99:
            return
        yaw = angles_to(eye_of(start.position), (spot[0], start.position[1], spot[1]))[0]
        if abs((yaw - start.yaw + 180.0) % 360.0 - 180.0) > 20.0:
            return  # avancer mènerait ailleurs
        column = column_of(start.position)
        sneak, forward = (resolve_binding(self.profile, f"key.{name}") for name in ("sneak", "forward"))
        begun, ending = self.clock(), []

        def over(position):
            return max(max(low - at, at - low - 1.0) for at, low in zip(flat(position), column, strict=True))

        def step():
            now, reading = self.clock(), self._read()
            if not ending and (not reading.usable or now - begun >= limits.lean
                               or over(reading.position) >= limits.overhang
                               or math.dist(flat(reading.position), spot) <= limits.lean_near):
                ending.append(now)
            if ending:  # l'élan s'éteint avant de se relever
                return {sneak} if now - ending[0] < 0.15 else None
            return {sneak, forward}
        if over(start.position) < limits.overhang and math.dist(flat(start.position), spot) > limits.lean_near:
            self._press((sneak, forward), step, limits.lean + 1.0, "recover_boat")

    def _collected(self):
        """Un bateau de plus dans la barre rapide, par des lectures seules (et la remontée, dans l'eau)."""
        boat, limits = self.boat, self.sail_limits
        if boat is None:  # déjà prouvé revenu
            return self._done("recovered", "recovered")
        until = self.clock() + limits.collect_seconds
        while True:
            sight = self._read_sight()
            if sight.usable and boat.slots and gained(boat.slots, sight.slots, boat.item):
                self.boat = None
                return self._done("recovered", "recovered")
            if self.clock() >= until:
                return self._done("stopped", "item_missing" if boat.broken else "interrupted")
            self._float()
            self._wait(limits.poll)


# -- raccordement à ``ScreenControl`` ---------------------------------------------------------------------------------

def run_sail(control, action, before):
    def request(sailer):
        return sailer.sail(column_of(action.target)) if action.label == "sail_segment" else sailer.recover()

    def pitch():
        calibration = control.calibration()
        return getattr(calibration, "pitch", calibration.yaw).degrees_per_count
    run_boat(control, action, before, make=ScreenSailer, request=request, pitch_gain=pitch,
             sail_limits=control.sail_limits)


def sail_proven(control, action, after):
    """Même preuve que les autres capacités du bateau ; arrivé, le joueur doit être relu assis."""
    boater = control.boater
    rechecked = boater is not None and boater.status not in OPEN
    boat_proven(control, action, after)
    if rechecked and boater.in_boat and not seat_height(after.reading.position[1], boater.boat.at[1],
                                                        boater.boat.kind, boater.limits):
        raise Uncertain("Le joueur n'est pas relu assis dans le bateau ; relire, aucun renvoi.")


__all__ = ["SAIL_CAPABILITIES", "ScreenSailer", "run_sail", "sail_proven"]
