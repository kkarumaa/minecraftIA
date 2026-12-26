"""Nage de surface au backend écran : ``swim_segment``, ``enter_water``, ``leave_water``, ``stay_afloat`` (tâche A2,
docs/eau-et-bateaux.md). Les décisions sont dans ``minecraftia.swim``.

Une demande enchaîne des maintiens surveillés (``ScreenInputs.hold_during`` : garde de la fenêtre et de l'arrêt
d'urgence avant chaque lecture, relâchement garanti même après une exception). Dans l'eau, ``key.jump`` est tenue du
début à la fin : seule ``key.forward`` est relâchée à l'arrivée, si bien que la lecture de preuve se fait tête hors de
l'eau. Le regard tourne **pendant** ce maintien (``move_held``) : ``look_by`` exige un joueur immobile, ce qu'un nageur
n'est jamais.

- Arrêt ordinaire (avance, dérive, air, santé, lecture illisible…) : remontée bornée, puis la main est rendue.
- Arrêt d'urgence, focus perdu, envoi en échec : tout est relâché, **aucune** entrée ne suit, ``in_water`` le signale.
"""

import math
import time
from functools import partial

from runtime.screen_tracker import ScreenTracker

from minecraftia.block_place import angles_to
from minecraftia.engine import Stopped
from minecraftia.screen_input import InputRefused, plan_smooth_look, resolve_binding
from minecraftia.screen_target import eye_position
from minecraftia.screen_vitals import read_vitals
from minecraftia.screen_walk import heading
from minecraftia.state import FocusLost, Uncertain
from minecraftia.survival import DEFAULT_SURVIVAL, SurvivalLimits
from minecraftia.swim import (
    ARRIVED,
    DEFAULT_SWIM_LIMITS,
    HEAD_OUT,
    REROUTE,
    RETRY,
    SAFETY,
    SURFACE,
    DriftMeter,
    ExitMonitor,
    RiseMonitor,
    SafetyWatch,
    Shore,
    SwimMonitor,
    SwimReading,
    SwimRefused,
    center,
    column_ahead,
    column_of,
    compensate,
    entry_open,
    exit_banks,
    flat,
    ground_hazard,
    head_out,
    known_banks,
    line_refusal,
    locate,
    nearest_water,
    off_water,
    rests,
    surface_level,
    swimmable,
    water_route,
)
from minecraftia.terrain import SOLID, STANDING_EYE
from minecraftia.travel import FLOAT_HEIGHT
from minecraftia.water_map import SIDES, UNKNOWN, USABLE, FluidMap, near_lava, surface

# ``dive_to`` (A3) suit le même circuit ; son exécution est dans ``runtime.screen_dive``.
SWIM_CAPABILITIES = ("swim_segment", "enter_water", "leave_water", "stay_afloat", "look_afloat", "dive_to")
JUMP, FORWARD, SWIM = frozenset({"jump"}), frozenset({"forward"}), frozenset({"jump", "forward"})
# À la surface, seuls ces motifs abrègent le maintien : relâcher le saut n'aiderait ni l'air, ni la santé à remonter.
AFLOAT_STOPS = SAFETY - {"low_air", "air_unknown", "low_health", "health_unknown"}
# Interruptions qui ne viennent ni du joueur, ni de la fenêtre, ni des entrées : la remontée reste due. ``OWN_RISE`` :
# maintiens dont l'appelant remonte lui-même (plongée), ou qui sont déjà cette remontée.
RISE_AFTER = frozenset({"error", "observation_failed", "plan_timeout"})
OWN_RISE = ("swim_rise", "dive_to")
# Joueur monté ailleurs que sur la berge visée : motifs qui arrêtent la sortie. ``bank_unproven`` : posé et immobile,
# sol non prouvé sec. ``ASIDE_STOPS`` : arrêts de sûreté qui interdisent la réussite même au sec.
GROUND_STOPS = frozenset({"lava_near", "bank_hazard", "bank_unproven"})
ASIDE_STOPS = frozenset({"out_of_zone", "damage", "low_health"})
WALK_PITCH = 35.0
VITALS_BAND = 64  # px d'interface au bas de la fenêtre : santé, faim, air et marge de lecture
# Écart vertical admis entre la position lue et le rayon du regard d'un nageur, qui monte et descend sans cesse : sans
# lui, un regard rasant a fait passer un sol pour vide (vu en jeu).
BOB = 0.12
LOOK_AGAIN = 1  # regards de plus vers une case que le premier n'a pas apprise
# Regards pendant la nage (``_Scout``), en blocs devant le nageur et en degrés.
SCOUT_NEAR, SCOUT_FAR, SCOUT_STOP = 2.0, 14.0, 1.5
SCOUT_TOLERANCE, SCOUT_TRIES = 1.0, 2
CALM_DRIFT, CALM_SECONDS, CALM_REACH = 0.1, 20.0, 16.0  # blocs/s, s, blocs : dérive nulle réemployée
ENTRY_KEPT = 4  # cases d'entrée retenues, la plus récente d'abord
PROOF_DRIFT = 1.5  # blocs : écart admis entre la preuve de la nage et la lecture suivante du moteur
ENTER_REACH = 1.2  # blocs entre le centre de la case d'eau visée et le joueur entré


class WaterReader:
    """Lecture réduite de F3, complétée par une bande du bas de la fenêtre pour la santé et l'air."""

    def __init__(self, tracker, observer, clock):
        self.tracker, self.observer, self.clock = tracker, observer, clock

    def read(self):
        track = self.tracker.read()
        if not track.usable or track.captured_at is None:
            return SwimReading(self.clock())
        at, health, air = self._vitals(track.captured_at)
        pitch = getattr(track, "pitch", None)
        return SwimReading(at, tuple(track.position.value), track.yaw.value, health, air,
                           pitch.value if pitch is not None and pitch.ok else None)

    def probe(self):
        """Lecture réduite neuve du regard courant, bloc visé et identifiant compris ; les lignes de F3 sont repérées
        de nouveau, car le bloc visé a changé."""
        self.tracker.layout = None
        return self.tracker.read()

    def _vitals(self, at):
        profile, config = self.observer.profile, self.observer.config
        if config.vitals is None or not profile.gui_scale.ok:
            return at, None, None
        scale, height = profile.gui_scale.value, profile.resolution[1]
        top = max(0, height - VITALS_BAND * scale) // scale * scale  # multiple de l'échelle : mêmes repères du bas
        captured = self.observer.source.grab_band(top, height - top)
        seen = read_vitals(captured.frame, scale, captured_at=captured.captured_at, sprites=config.vitals,
                           ink=(config.f3_style.color,))
        return (min(at, captured.captured_at), seen.health.value if seen.health.ok else None,
                seen.air.value if seen.air.ok else None)


class ScreenSwimmer:
    """Une demande de nage. ``reader.read()`` rend un ``SwimReading`` ; ``gain()`` : degrés de lacet par count de
    souris ; ``face(lacet)`` : regard prouvé à terre ; ``entries`` : cases d'entrée de la session."""

    hurt_ok = False  # un coup reçu arrête la demande

    def __init__(self, inputs, reader, profile, terrain, fluids, *, zone_ok, gain, look_limits, face=None, entries=(),
                 min_health=DEFAULT_SURVIVAL.min_health, limits=DEFAULT_SWIM_LIMITS, pitch_gain=None):
        self.pitch_gain, self.looks = pitch_gain or gain, 0  # degrés de tangage par count ; regards lus
        self.inputs, self.reader, self.profile = inputs, reader, profile
        self.terrain, self.fluids, self.zone_ok = terrain, fluids, zone_ok
        self.gain, self.look_limits, self.face, self.entries = gain, look_limits, face, tuple(entries)
        self.min_health, self.limits, self.clock = min_health, limits, inputs.clock
        self.level = self.last = self.final = self.drift = self.safety = self.entry = self.shore = self.cut = None
        self.in_water = self.head_out = None
        self.emitted, self.legs, self.tries, self.readings = False, 0, 0, 0
        self.calm = None  # ``(instant, place)`` de la dernière dérive mesurée nulle, gardée par la session
        self.learn = None  # ``learn_afloat`` lié à la session : apprend l'eau devant soi pendant un tronçon
        self.status, self.reason, self.afloat = "refused", "", 0.0

    def report(self):
        """Compte rendu additif ``swim``. ``in_water`` : ``None`` si une interruption empêche de le savoir."""
        return {"status": self.status, "reason": self.reason, "in_water": self.in_water, "head_out": self.head_out,
                "legs": self.legs, "exit_tries": self.tries, "readings": self.readings,
                "afloat_seconds": round(self.afloat, 1), "looks": self.looks,
                "drift": None if self.drift is None else [round(value, 3) for value in self.drift],
                "bank": None if self.shore is None else list(self.shore.feet)}

    # -- demandes ----------------------------------------------------------------------------------------------------

    def swim(self, column, hint=None):
        """Nage droit jusqu'au centre de ``column``. Avance insuffisante : autre trajet par l'eau vue, sinon case d'eau
        de la berge connue la plus proche."""
        self._begin(hint)
        code = self._refusal(column, started=False)
        if code is not None:
            return self._done("stopped", code)
        avoid = set()
        reason = self._go(column, avoid)
        if reason == ARRIVED:
            return self._done("arrived", ARRIVED)
        if reason not in SAFETY:
            shores = known_banks(self.terrain, self.fluids, self.last.position, self.level, self.entries, avoid)
            for shore in shores[:self.limits.max_banks]:
                why = self._go(shore.water_column, avoid)
                if why == ARRIVED:
                    self.shore = shore
                    break
                if why in SAFETY:
                    reason = why
                    break
        return self._done("stopped", reason)

    def enter(self, column):
        """Entre dans la case d'eau voisine ``column``. La case où le joueur est posé, position lue ici, devient une
        berge de retour (``entry``)."""
        limits = self.limits
        reading = self._read()
        if not reading.usable:
            raise SwimRefused("unreadable", "position ou lacet illisible.")
        x, y, z = reading.position
        here, feet = column_of(reading.position), round(y)
        if abs(y - feet) > 0.05:
            raise SwimRefused("not_on_block", "l'entrée part de pieds posés à une hauteur entière.")
        if (column[0] - here[0], column[1] - here[1]) not in SIDES:
            raise SwimRefused("not_adjacent", "la case d'eau doit toucher un côté de celle du joueur.")
        level = next((w for w in (feet - 1, feet - 2) if surface(
            self.terrain, self.fluids, (column[0], w, column[1]))[0] == USABLE), None)
        if level is None:
            raise SwimRefused("unseen_water", "aucune eau de surface vue à au plus un bloc sous les pieds.")
        water, end = (column[0], level, column[1]), center(column)
        if near_lava(self.fluids, water):
            raise SwimRefused("hazard_on_path", "lave au contact de la case d'eau.")
        passage = [self.terrain.get((column[0], w, column[1])) for w in range(level + 1, feet + 2)]
        if any(cell is not None and cell.state == SOLID and not cell.contradictions for cell in passage):
            raise SwimRefused("path_blocked", "un bloc connu gêne l'entrée.")
        if not self.zone_ok((end[0], level + SURFACE, end[1])):
            raise SwimRefused("out_of_zone", "la case d'eau sort de la zone autorisée.")
        if reading.health is None or reading.air is None:
            raise SwimRefused("vitals_unreadable", "santé ou air non lus : la nage ne pourrait pas être surveillée.")
        if reading.health < self.min_health:
            raise SwimRefused("low_health", "santé sous le seuil de la session.")
        if reading.air <= limits.low_air:
            raise SwimRefused("low_air", "air au seuil.")
        entry = Shore(water, (here[0], feet, here[1]), "entry")
        if not entry_open(self.terrain, self.fluids, entry):
            raise SwimRefused("no_return_bank", "la case du joueur ne peut pas servir de berge de retour.")
        self.in_water = False
        self.face(heading((x, z), end))
        reading = self._read()
        if (not reading.usable or column_of(reading.position) != here
                or abs(reading.position[1] - feet) > 0.05):
            raise SwimRefused("moved", "position changée ou illisible pendant le regard.")
        self.level, self.safety = level, self._watch()
        self.in_water = None  # dès l'appui, une interruption ne permet plus de le savoir
        state = {"started": None, "stopped": None, "why": None}

        def step(reading, now):
            state["started"] = now if state["started"] is None else state["started"]
            wet = reading.usable and reading.position[1] < feet - limits.enter_depth
            if wet:
                self.in_water, self.entry = True, entry
            if state["stopped"] is None:
                state["why"] = self.safety.step(reading, now)
                if state["why"] is None and wet:
                    return None
                if state["why"] is None and now - state["started"] > limits.enter_seconds:
                    state["why"] = "not_entered"
                if state["why"] is None:
                    return {"forward"}
                state["stopped"] = now
                return set()
            if wet or now - state["stopped"] > limits.land_seconds:
                return None
            if reading.usable and now - state["stopped"] >= limits.settle:
                self.in_water, self.final = False, reading
                return None
            return set()

        self._hold(("forward",), step, limits.enter_seconds + limits.land_seconds + 1.0, "enter_water")
        if self.in_water is not True:
            return self._done("stopped" if self.in_water is False else "uncertain", state["why"] or "unreadable")
        surfaced = self.float_up(limits.settle)
        if state["why"] is not None or surfaced != HEAD_OUT:
            return self._done("stopped", state["why"] or surfaced)
        near = math.dist(flat(self.final.position), end) <= ENTER_REACH
        return self._done("entered" if near else "stopped", "entered" if near else "entered_elsewhere")

    def leave(self, hint=None, seconds=None, first=None):
        """Sort par une berge connue : ``exit_tries`` essais, puis une autre berge, puis ``exit_failed``. ``seconds`` :
        temps que la session accorde encore ; ce qu'il en reste après les essais se passe tête hors de l'eau. Sans lui,
        ``afloat_seconds`` : l'appelant renouvelle par ``stay``. ``first`` : colonne de la berge à essayer d'abord
        (``swim.exit_banks`` : une berge au seul doute des pieds est essayée, jamais supposée). Joueur monté sur une
        autre colonne : ``landed`` avec la berge réelle si le sol est prouvé, sinon arrêt (``_ground``)."""
        began = self.clock()
        self._begin(hint)
        if self.last.health is not None and self.last.health < self.min_health:
            # Santé déjà basse : sortir reste le plus sûr. Sans cela, le joueur était tenu à flot, sous les coups.
            self.safety.min_health, self.safety.hurt_ok = 0, True
        limits, reason = self.limits, "no_known_bank"
        shores = exit_banks(self.terrain, self.fluids, self.last.position, self.level, self.entries, first)
        for shore in shores[:limits.max_banks]:
            for _ in range(limits.exit_tries):
                if seconds is not None and self.clock() - began >= seconds:
                    return self._done("exit_failed", "time_spent")
                if math.dist(flat(self.last.position), center(shore.water_column)) > 0.7:
                    reason = self._go(shore.water_column, set())
                    if reason != ARRIVED:
                        reason = self._settled(reason, shore)
                        if self._ends(reason):
                            return self
                        break  # berge inaccessible : la suivante
                self.tries += 1
                reason = self._settled(self._exit(shore), shore)
                if self._ends(reason):
                    return self
        left = limits.afloat_seconds if seconds is None else seconds - (self.clock() - began)
        self._keep_afloat(max(0.0, left))
        return self._done("exit_failed", reason)

    def stay(self, seconds, hint=None):
        """Tient la tête hors de l'eau pendant ``seconds`` : renouvelable tant que la session dure."""
        self._begin(hint)
        why = self._keep_afloat(seconds)
        return self._done("afloat" if why is None else "stopped", why or "afloat")

    def look(self, cells, learn, hint=None):
        """Regarde ``cells`` depuis la surface : saut tenu du début à la fin, regard tourné par pas, aucune touche de
        déplacement. Mêmes gardes à chaque lecture que ``stay``, santé et air compris. ``learn()`` fait la lecture
        complète du regard courant et alimente les cartes ; faux s'il n'a rien appris. ``looked`` : au moins un regard
        lu, tête hors de l'eau ; les cases non atteintes dans ``look_seconds`` restent inconnues."""
        self._begin(hint)
        limits, todo, began = self.limits, list(cells), self.clock()
        rise = RiseMonitor(began, self.level, limits)
        state = {"out": False, "why": None, "turned": -math.inf, "turns": 0, "again": 0}

        def step(reading, now):
            if not state["out"]:
                done = rise.step(reading, now)
                if done == HEAD_OUT:
                    self.safety.surfaced(self.level)
                    state["out"] = True
                    return JUMP
                state["why"] = done
                return JUMP if done is None else None
            state["why"] = self.safety.step(reading, now)
            if state["why"] is not None or not todo or now - began > limits.look_seconds:
                return None
            if not reading.usable or reading.pitch is None or reading.at < state["turned"] + limits.look_settle:
                return JUMP
            point, pierced = self._pierce(reading.position, todo[0])
            yaw, pitch = angles_to(eye_position(reading.position), point, reading.yaw)
            gaps = (yaw - reading.yaw + 180.0) % 360.0 - 180.0, pitch - reading.pitch
            if max(map(abs, gaps)) <= limits.look_tolerance or state["turns"] >= limits.look_turns:
                state["turns"] = 0
                self.looks += self._learn(learn)
                # Vu de plus haut ou de plus bas qu'à la visée, le regard tombe à côté : la case encore inconnue est
                # visée de nouveau aussitôt, à un autre moment de l'oscillation.
                if state["again"] >= LOOK_AGAIN or self._known(pierced):
                    todo.pop(0)
                    state["again"] = 0
                else:
                    state["again"] += 1
                return JUMP
            state["turns"] += 1
            counts = [round(max(-limits.max_turn, min(limits.max_turn, gap)) / gain())
                      for gap, gain in zip(gaps, (self.gain, self.pitch_gain), strict=True)]
            if any(counts):
                move = plan_smooth_look(*counts, profile=self.profile, limits=self.look_limits)
                self.inputs.move_held(move, until=now + 1.0)
            state["turned"] = self.clock()
            return JUMP

        self._hold(("jump",), step, limits.look_seconds + limits.rise_seconds + 2.0, "look_afloat")
        self.final = self.last
        self.head_out = state["why"] is None and head_out(self.last.position, self.level)
        done = state["why"] is None and self.looks > 0
        return self._done("looked" if done else "stopped", "looked" if done else state["why"] or "unreadable")

    def _pierce(self, position, cell):
        """``(point à viser, case à apprendre)``. Une cible sous la surface est choisie, pour un œil à la hauteur
        moyenne d'un nageur, afin que le regard perce la surface dans une colonne précise. Viser ce point de la surface,
        et non le centre de la cible, garde la bonne colonne quand l'œil monte ou descend (0,9 bloc d'écart)."""
        middle, top = tuple(value + 0.5 for value in cell), self.level + SURFACE
        eye = position[0], self.level + FLOAT_HEIGHT + STANDING_EYE, position[2]
        if middle[1] >= top or position[1] + STANDING_EYE <= top:
            return middle, tuple(cell)
        share = (eye[1] - top) / (eye[1] - middle[1])
        point = eye[0] + (middle[0] - eye[0]) * share, top, eye[2] + (middle[2] - eye[2]) * share
        return point, (math.floor(point[0]), self.level, math.floor(point[2]))

    def _known(self, cell):
        return self.terrain.get(cell) is not None or self.fluids.state(cell) != UNKNOWN

    def _learn(self, learn):
        try:
            return 1 if learn() else 0
        except (Stopped, FocusLost) as error:
            self.cut = "focus_lost" if isinstance(error, FocusLost) else "stopped"
            raise
        except Uncertain:
            return 0  # regard illisible : rien n'est appris

    # -- étapes ------------------------------------------------------------------------------------------------------

    def _begin(self, hint):
        """Situe le joueur dans l'eau vue. ``hint`` : position de la lecture du moteur, si celle-ci est illisible."""
        reading = self._read()
        position = reading.position if reading.usable else hint
        if position is None:
            raise SwimRefused("unreadable", "position illisible.")
        self.last = reading if reading.usable else SwimReading(self.clock(), tuple(position))
        self.level, above = surface_level(self.terrain, self.fluids, position), 0.6
        if self.level is None:  # case du joueur non vue (dérive) : eau vue la plus proche, s'il n'est pas à terre
            feet, above = math.floor(position[1]), 0.1
            self.level = next((y for y in range(feet + 4, feet - 2, -1)
                               if nearest_water(self.terrain, self.fluids, position, y) is not None), None)
        if self.level is None or position[1] > self.level + SURFACE + above:
            raise SwimRefused("not_in_water", "le joueur n'est pas dans une eau vue.")
        self.in_water, self.safety = True, self._watch()

    def _watch(self):
        return SafetyWatch(self.clock(), zone_ok=self.zone_ok, min_health=self.min_health, limits=self.limits,
                           hurt_ok=self.hurt_ok)

    def _refusal(self, column, *, started=True, avoid=()):
        end = center(column)
        if not self.zone_ok((end[0], self.level + SURFACE, end[1])):
            return "out_of_zone"
        return line_refusal(self.terrain, self.fluids, self.last.position, column, self.level, avoid=avoid,
                            started=started, limits=self.limits)

    def _route(self, goal, avoid):
        return water_route(self.terrain, self.fluids, self.last.position, goal, self.level, avoid, self.limits)

    def _go(self, goal, avoid):
        """Mène le joueur au centre de ``goal`` en au plus ``max_legs`` tronçons droits ; rend ``arrived`` ou le motif
        du dernier arrêt. Les colonnes où l'avance a manqué s'ajoutent à ``avoid``."""
        points, why = [goal], None
        for _ in range(self.limits.max_legs):
            code = self._refusal(points[0], avoid=avoid)
            if code == "out_of_zone":
                return code
            if code is not None:
                points = self._route(goal, avoid)
                if points is None or self._refusal(points[0], avoid=avoid) is not None:
                    return why or code
            position = self.last.position
            reason = self._leg(points[0], avoid)
            if reason == ARRIVED:
                points.pop(0)
                if not points:
                    return ARRIVED
                continue
            why = reason
            if reason in REROUTE:
                position = position if reason == "drift" else self.last.position
                avoid.add(column_ahead(position, center(points[0])))
                points = self._route(goal, avoid)
                if points is None:
                    return why
            elif reason not in RETRY:
                return why
        return why or "timeout"

    def _leg(self, column, avoid):
        """Un tronçon droit : tête sortie, dérive mesurée, cap compensé, nage, puis arrêt des touches de déplacement et
        lecture de preuve. Rend ``arrived`` ou le motif de l'arrêt, tête ressortie dans tous les cas possibles."""
        limits, end = self.limits, center(column)
        self.legs += 1

        def aim(position, drift):
            course = compensate(flat(position), end, drift, limits)
            return None if course is None else course[0]

        if math.dist(flat(self.last.position), end) <= 0.4:
            surfaced = self.float_up(limits.settle)
            return ARRIVED if surfaced == HEAD_OUT else surfaced
        calm = self._calm()
        if calm:
            self.drift = 0.0, 0.0
        reason = self._prepare(aim, measure=not calm)
        if reason is not None:
            self.float_up()
            return reason
        if not calm:
            still = math.hypot(*self.drift) <= CALM_DRIFT
            self.calm = (self.clock(), flat(self.last.position)) if still else None
        start = flat(self.last.position)
        course = compensate(start, end, self.drift, limits)
        if course is None:  # déjà sur le point visé, ou dérive devenue trop forte pour cette direction
            self.float_up(limits.settle)
            return ARRIVED if math.dist(start, end) <= 0.4 else "drift"
        if self._refusal(column, avoid=avoid) is not None:  # dérive pendant la mesure : la ligne a changé
            self.float_up()
            return "off_course"
        state = {"monitor": None, "rise": None, "why": None, "done": None}
        scout = _Scout(self, start, end) if self.learn is not None else None

        def step(reading, now):
            if state["monitor"] is None:
                state["monitor"] = SwimMonitor(start, end, course[0], course[1], now, limits)
            if state["rise"] is None:
                state["why"] = self.safety.step(reading, now) or state["monitor"].step(reading, now)
                if state["why"] is None:
                    if scout is not None:
                        scout.step(reading)
                    return SWIM
                state["rise"] = RiseMonitor(now, self.level, limits, limits.settle)
                return JUMP
            state["done"] = state["rise"].step(reading, now)
            return JUMP if state["done"] is None else None

        budget = SwimMonitor(start, end, course[0], course[1], 0.0, limits).budget
        calm, self.calm = self.calm, None  # rendue à l'arrivée seulement : un tronçon manqué cache peut-être un courant
        self._hold(("jump", "forward"), step, budget + limits.rise_seconds + 1.0, "swim_segment")
        self._rested(state["done"], state["rise"])
        if state["why"] != ARRIVED:
            return state["why"]
        if self.final is None:
            return state["done"]
        if math.dist(flat(self.final.position), end) > limits.end_tolerance:
            return "end_missed"
        self.calm = calm
        return ARRIVED

    def _calm(self):
        """Une dérive nulle vient-elle d'être mesurée tout près ? Elle n'est alors pas remesurée (1 s par tronçon). Un
        courant rencontré ensuite reste vu par ``SwimMonitor`` (écart à la ligne, cap ou avance), et fait remesurer."""
        return (self.calm is not None and 0 <= self.clock() - self.calm[0] <= CALM_SECONDS
                and math.dist(self.calm[1], flat(self.last.position)) <= CALM_REACH)

    def _prepare(self, aim, *, measure=True):
        """Sans touche de déplacement : tête sortie, dérive mesurée (``measure``), lacet ``aim(position, dérive)``
        prouvé par une lecture postérieure au mouvement. ``None``, ou le motif de l'arrêt."""
        limits, began = self.limits, self.clock()
        rise, meter = RiseMonitor(began, self.level, limits), DriftMeter(limits)
        state = {"phase": "rise", "why": None, "since": began, "turned": -math.inf, "turns": 0}
        bound = limits.rise_seconds + 2 * limits.drift_seconds + 4.0

        def step(reading, now):
            state["why"] = plan(reading, now)
            return None if state["why"] is not None else JUMP

        def plan(reading, now):
            if state["phase"] == "rise":
                done = rise.step(reading, now)
                if done == HEAD_OUT:
                    self.safety.surfaced(self.level)
                    state["phase"], state["since"] = "drift" if measure else "turn", now
                    return None
                return done
            why = self.safety.step(reading, now)
            if why is not None or not reading.usable:
                return why
            if state["phase"] == "drift":
                meter.add(reading)
                if now - state["since"] >= limits.drift_seconds:
                    drift = meter.value()
                    if drift is not None:
                        self.drift, state["phase"] = drift, "turn"
                return "look_unaligned" if now - began > bound else None
            if reading.at < state["turned"] + limits.look_settle:
                return None
            wanted = aim(reading.position, self.drift or (0.0, 0.0))
            if wanted is None:
                return "drift"
            gap = (wanted - reading.yaw + 180.0) % 360.0 - 180.0
            if abs(gap) <= limits.aim_tolerance:
                return "aligned"
            if state["turns"] >= limits.max_turns or now - began > bound:
                return "look_unaligned"
            state["turns"] += 1
            counts = round(max(-limits.max_turn, min(limits.max_turn, gap)) / self.gain())
            if counts:
                move = plan_smooth_look(counts, 0, profile=self.profile, limits=self.look_limits)
                self.inputs.move_held(move, until=now + 1.0)
            state["turned"] = self.clock()
            return None

        self._hold(("jump",), step, bound + 2.0, "swim_aim")
        return None if state["why"] == "aligned" else state["why"]

    def _exit(self, shore):
        """Un essai de sortie. ``landed`` (``self.shore`` : berge réelle), un motif de sûreté ou de ``GROUND_STOPS``, ou
        ``exit_missed`` (tête ressortie). Hors de l'eau sur une autre colonne : tout est relâché à cette lecture."""
        limits, end = self.limits, center(shore.column)

        def aim(position, drift):
            course = compensate(flat(position), end, drift, limits)
            return heading(flat(position), end) if course is None else course[0]

        reason = self._prepare(aim, measure=self.drift is None)
        if reason is not None:
            self.float_up()
            return reason
        state = {"monitor": None, "phase": "push", "rise": None, "why": None, "done": None, "at": None, "stop": None}

        def step(reading, now):
            if state["monitor"] is None:
                state["monitor"] = ExitMonitor(shore, now, limits, self.fluids)
            if state["phase"] != "rise" and state["monitor"].stray(reading, now):
                state["phase"], self.in_water = "land", None  # ni la berge visée, ni une eau vue : à prouver
            if state["monitor"].aside:
                why = self.safety.step(reading, now)
                state["stop"] = state["stop"] or (why if why in ASIDE_STOPS else None)
            if state["phase"] == "push":
                why = self.safety.step(reading, now) or state["monitor"].push(reading, now)
                if why is None:
                    return FORWARD if state["monitor"].over else SWIM
                if state["monitor"].over and why != "up":
                    state["why"] = why
                    return None  # saut déjà relâché : la remontée demande un nouveau maintien (``float_up``)
                if why == "up":
                    state["phase"] = "land"
                    return set()  # tout est relâché : la pose se prouve sans aucune touche
                state["why"], state["phase"] = why, "rise"
                state["rise"] = RiseMonitor(now, self.level, limits)
                return JUMP
            if state["phase"] == "land":
                state["why"] = state["monitor"].land(reading, now)
                if state["why"] == "landed":
                    self.in_water, self.head_out, self.final = False, True, reading
                    self.shore = shore
                state["at"] = reading
                return set() if state["why"] is None else None
            state["done"] = state["rise"].step(reading, now)
            return JUMP if state["done"] is None else None

        self._hold(("jump", "forward"), step,
                   limits.exit_seconds + limits.land_seconds + limits.rise_seconds + 1.0, "leave_water")
        if state["why"] == "aside":
            return self._ground(state["at"], shore, state["stop"])
        if state["why"] != "landed":
            if state["rise"] is None:
                self.float_up()  # retombé après avoir tout relâché
            else:
                self._rested(state["done"], state["rise"])
        return state["stop"] or state["why"]

    def _out(self, position):
        """La lecture montre-t-elle le joueur hors de l'eau ? Au-dessus d'une eau vue, plus haut qu'un nageur."""
        return (off_water(self.fluids, self.level, position)
                or position[1] > self.level + SURFACE + 0.6)

    def _ground(self, reading, shore, stop=None):
        """Joueur immobile hors de l'eau, touches relâchées : ``landed`` seulement sur une berge connue, un sol prouvé
        sec, ou la berge visée elle-même. ``stop``, danger ou zone : jamais une réussite. ``in_water`` vient de
        ``locate`` : ``False`` si la terre ferme est prouvée, ``None`` sinon."""
        position = reading.position
        wet, known = locate(self.terrain, self.fluids, position, True, self.entries)
        self.in_water = wet
        if wet is True:
            self.head_out = None
            return "exit_missed"
        self.final, self.head_out = reading, head_out(position, self.level)
        if not self.zone_ok(position):
            stop = stop or "out_of_zone"
        stop = stop or ground_hazard(self.terrain, self.fluids, position)
        if stop is not None:
            return stop
        x, z = column_of(position)
        if (x, z) == shore.column and abs(position[1] - shore.feet[1]) <= 0.05:
            self.in_water, self.shore = False, shore  # même preuve que ``ExitMonitor.land``
            return "landed"
        if wet is not False:
            return "bank_unproven"
        self.shore = known or Shore(shore.water, (x, round(position[1]), z), "ground")
        return "landed"

    def _settled(self, reason, shore):
        """Après un essai ou un trajet manqué : le joueur est-il en fait à terre ? Lu hors de l'eau, il est relu sans
        aucune touche, au plus ``land_seconds``, avant tout nouveau saut. Rend le motif de ``_ground``, ou ``reason``
        s'il est dans l'eau ou si rien ne se prouve : essais et maintien à la surface continuent alors."""
        if reason == "landed" or reason in SAFETY or reason in GROUND_STOPS:
            return reason
        began, seen = self.clock(), []
        try:
            while self._out(self.last.position):
                if self.clock() - began > self.limits.land_seconds:
                    self.in_water = None
                    return reason
                self.inputs.wait_guarded(self.limits.look_settle, emitted=True)
                reading = self._read()
                if reading.usable:
                    self.last = reading
                    if rests(seen, reading, self.limits) and self._out(reading.position):
                        return self._ground(reading, shore)
        except Exception as error:
            code = self.cut or getattr(error, "code", "error")
            self.status, self.reason, self.head_out = "interrupted", code, None
            if self.cut is None and (not isinstance(error, InputRefused) or code in RISE_AFTER):
                self._rise_after(code)  # ni arrêt d'urgence, ni focus : remontée bornée, comme dans ``_hold``
            raise
        if locate(self.terrain, self.fluids, self.last.position, False)[0] is True:
            self.in_water = True
        return reason

    def _ends(self, reason):
        """Clôt la demande si ``reason`` la termine : sortie obtenue, arrêt de sûreté ou sol à ne pas quitter."""
        if reason == "landed":
            self._done("landed", "landed")
        elif reason in SAFETY or reason in GROUND_STOPS:
            if self.in_water and off_water(self.fluids, self.level, self.last.position):
                self.in_water = None  # hors de l'eau vue, sans preuve de terre ferme
            self._done("stopped", reason)
        else:
            return False
        return True

    def float_up(self, settle=0.0):
        """Remontée bornée (EAU-07) : saut seul, jusqu'à une lecture montrant la tête sortie."""
        monitor, state = RiseMonitor(self.clock(), self.level, self.limits, settle), {"done": None}

        def step(reading, now):
            state["done"] = monitor.step(reading, now)
            return JUMP if state["done"] is None else None

        self._hold(("jump",), step, self.limits.rise_seconds + 1.0, "swim_rise")
        self._rested(state["done"], monitor)
        return state["done"]

    def _keep_afloat(self, seconds):
        """Tête tenue hors de l'eau pendant ``seconds``, par maintiens successifs d'au plus ``hold_seconds`` : chacun
        réarme l'échéance du moniteur et garde le focus et l'arrêt d'urgence. ``None``, ou le motif de la fin."""
        surfaced = self.float_up()
        if surfaced != HEAD_OUT:
            return surfaced
        began, state = self.clock(), {"why": None, "end": 0.0}
        until = began + seconds

        def step(reading, now):
            why = self.safety.step(reading, now)
            if why in AFLOAT_STOPS:
                state["why"] = why
                return None
            return None if now >= state["end"] else JUMP

        while state["why"] is None and self.clock() < until:
            state["end"] = min(until, self.clock() + self.limits.hold_seconds)
            self._hold(("jump",), step, self.limits.hold_seconds + 1.0, "swim_afloat")
            self.afloat = self.clock() - began
        self.final = self.last
        self.head_out = state["why"] is None and head_out(self.last.position, self.level)
        return state["why"]

    # -- entrées et lectures -----------------------------------------------------------------------------------------

    def _rested(self, done, monitor):
        self.head_out, self.final = done == HEAD_OUT, monitor.final
        if done == HEAD_OUT:
            self.safety.surfaced(self.level)

    def _done(self, status, reason):
        """Clôt la demande. Encore dans l'eau (ou peut-être) sans tête prouvée sortie : dernière remontée bornée."""
        if self.in_water is not False and self.head_out is not True:
            self.float_up()
        self.status, self.reason = status, reason
        if self.final is None:
            self.status = "uncertain"
        return self

    def _read(self):
        """Lecture ; illisible : ``SwimReading`` inutilisable. Arrêt d'urgence et focus perdu remontent toujours."""
        try:
            reading = self.reader.read()
        except (Stopped, FocusLost) as error:
            self.cut = "focus_lost" if isinstance(error, FocusLost) else "stopped"
            raise
        except Uncertain:
            reading = SwimReading(self.clock())
        self.readings += 1
        return reading

    def _hold(self, names, step, seconds, label):
        """Maintien surveillé des touches ``names`` du profil ; ``step(lecture, heure)`` rend celles à garder. Une
        interruption est définitive : tout est relâché et aucune entrée de remontée ne suit."""
        codes = {name: resolve_binding(self.profile, f"key.{name}") for name in names}

        def guarded():
            reading = self._read()
            if reading.usable:
                self.last = reading
            keep = step(reading, self.clock())
            return None if keep is None else {codes[name] for name in keep}

        try:
            self.inputs.hold_during(tuple(codes.values()), guarded, max_seconds=seconds, label=label)
        except InputRefused as error:
            if self.emitted:
                error.emitted = True  # un maintien précédent a agi : jamais un refus « sans entrée »
            self.emitted = getattr(error, "emitted", False)
            self.status, self.reason, self.head_out = "interrupted", self.cut or error.code, None
            if self.emitted and self.cut is None and error.code in RISE_AFTER and label not in OWN_RISE:
                self._rise_after(error.code)
            raise
        self.emitted = True

    def _rise_after(self, cause):
        """Erreur imprévue, ni arrêt d'urgence ni focus : une remontée bornée, puis l'erreur est rendue comme avant."""
        try:
            self.float_up()
        except InputRefused:
            pass  # la remontée a été coupée à son tour : ``_hold`` a déjà tout relâché
        self.status = "interrupted"
        if self.reason not in ("stopped", "focus_lost"):
            self.reason = cause


class _Scout:
    """Regards pendant un tronçon droit : le tangage seul suit la prochaine colonne d'eau non prouvée dans l'axe, puis
    une lecture l'apprend. Le cap ne change pas. Sans cela, le nageur s'arrêtait tous les 3 à 8 blocs pour regarder
    (mesuré : 25 s d'arrêts sur 32 blocs). N'autorise rien : le tronçon reste sur l'eau déjà vue."""

    def __init__(self, swimmer, start, end):
        self.swimmer, self.start, self.end = swimmer, start, end
        self.length = math.dist(start, end)
        self.tries, self.turned = {}, -math.inf

    def _next(self, position):
        """``(colonne, distance)`` la plus proche à prouver, au-delà de ``SCOUT_NEAR`` ; ``None`` s'il n'y en a pas."""
        swimmer = self.swimmer
        ux, uz = (self.end[0] - self.start[0]) / self.length, (self.end[1] - self.start[1]) / self.length
        x, z = flat(position)
        for step in range(math.ceil(SCOUT_NEAR), math.floor(SCOUT_FAR) + 1):
            column = math.floor(x + ux * step), math.floor(z + uz * step)
            cell = column[0], swimmer.level, column[1]
            known = swimmer.terrain.get(cell)
            if known is not None and known.state == SOLID and not known.contradictions:
                return None  # berge ou obstacle : rien à voir derrière en rasant
            if self.tries.get(column, 0) < SCOUT_TRIES and not swimmable(swimmer.terrain, swimmer.fluids, column,
                                                                         swimmer.level):
                return column, math.dist(center(column), (x, z))
        return None

    def step(self, reading):
        swimmer, limits = self.swimmer, self.swimmer.limits
        if (not reading.usable or reading.pitch is None or reading.at < self.turned + limits.look_settle
                or math.dist(flat(reading.position), self.end) < SCOUT_STOP):
            return
        found = self._next(reading.position)
        if found is None:
            return
        column, away = found
        height = reading.position[1] + STANDING_EYE - (swimmer.level + SURFACE)
        if height <= 0.3:
            return  # creux de l'oscillation : le regard raserait l'eau
        gap = math.degrees(math.atan2(height, away)) - reading.pitch
        if abs(gap) > SCOUT_TOLERANCE:
            counts = round(max(-limits.max_turn, min(limits.max_turn, gap)) / swimmer.pitch_gain())
            if counts:
                move = plan_smooth_look(0, counts, profile=swimmer.profile, limits=swimmer.look_limits)
                swimmer.inputs.move_held(move, until=swimmer.clock() + 1.0)
                self.turned = swimmer.clock()
                return
        self.tries[column] = self.tries.get(column, 0) + 1
        swimmer.looks += swimmer._learn(swimmer.learn)


# -- raccordement à ``ScreenControl`` ---------------------------------------------------------------------------------

def feed_fluids(control, f3, at):
    """Alimente la carte des fluides de la session (EAU-01) avec une lecture complète. Autre dimension : nouvelle
    carte, sans les berges d'entrée. Une lecture incomplète n'apprend rien."""
    fields = [getattr(f3, name, None) for name in ("target_fluid", "dimension", "position", "yaw", "pitch")]
    if any(field is None for field in fields):
        return
    dimension = fields[1]
    if dimension.ok and control.fluids.dimension not in (None, dimension.value):
        control.fluids, control.entry_banks = FluidMap(), ()
    try:
        control.fluids.record(f3, at, eye_height=STANDING_EYE)
    except Uncertain:
        pass
    control.fluids.drop_blocks(control.terrain)


def note_eye_fluid(control):
    """Retient le fluide de la case de l'œil : l'œil dans l'eau, le jeu nomme toujours cette case, où que porte le
    regard. Vu en jeu : au fond d'une eau seulement déduite, le combat immergé se disait hors de l'eau et le cassage
    recevait sa borne à terre. Un autre fluide visé n'est appris que par un regard demandé."""
    f3 = getattr(control.observer.last_read, "f3", None)
    fluid, position = getattr(f3, "target_fluid", None), getattr(f3, "position", None)
    if fluid is None or not fluid.ok or fluid.value is None or position is None or not position.ok:
        return
    x, y, z = position.value
    if tuple(fluid.value[0]) == (math.floor(x), math.floor(y + STANDING_EYE), math.floor(z)):
        feed_fluids(control, f3, time.time())


def learn_afloat(control, reader):
    """Un regard depuis la surface : lecture complète pour la ligne de fluide, puis lecture réduite pour le bloc visé.
    Chacune est cohérente en elle-même (position, angles et cible de la même trame). La position d'un nageur ne prouve
    aucun sol : ``TerrainMap.record`` ne sert pas ici. Faux si rien n'est appris."""
    previous, learned = control.observer.last_read, False
    try:
        control.observer.observe()
    except (Stopped, FocusLost):
        raise
    except Uncertain:
        pass  # refusée au moteur, une lecture publiée garde ses champs validés
    read = control.observer.last_read
    f3 = None if read is previous else getattr(read, "f3", None)
    if f3 is not None:
        feed_fluids(control, f3, time.time())
        learned = bool(getattr(getattr(f3, "target_fluid", None), "ok", False))
    track = reader.probe()
    if not track.usable:
        return learned
    x, y, z = track.position.value
    eye, yaw, pitch = (x, y + STANDING_EYE, z), track.yaw.value, track.pitch.value
    block, name = track.target_block, track.target_id
    if track.nothing_targeted:
        control.terrain.clear_ray(eye, yaw, pitch, time.time(), bob=BOB)
        return True
    if block.ok and block.value is not None and name.ok and name.value:
        try:
            control.terrain.probe(eye, yaw, pitch, tuple(block.value), name.value, time.time(), bob=BOB)
            return True
        except Uncertain:
            pass  # rayon et bloc discordants : le terrain n'apprend rien
    return learned


def run_swim(control, action, before, *, make=ScreenSwimmer, request=None):
    """Exécute ``swim_segment``, ``enter_water`` ou ``leave_water``. ``control.last_swim`` garde le compte rendu, même
    après une interruption. Refus sans entrée : ``InputRefused``. ``make`` et ``request(nageur)`` : autre demande menée
    par le même circuit (``screen_dive``)."""
    control.last_swim = control.swim_final = None
    if control.zone is None:
        raise InputRefused("zone_unknown", "zone_unknown : la zone de la session n'est pas connue du backend.")
    if control.fluids.dimension not in (None, before.reading.dimension):
        raise InputRefused("other_dimension", "other_dimension : l'eau vue est dans une autre dimension.")
    control.fluids.drop_blocks(control.terrain)  # blocs appris depuis par une lecture sans ligne de fluide
    reader = control.swim_reader
    if reader is None:
        if control._tracker is None:
            control._tracker = ScreenTracker(control.observer)
        control._tracker.layout = None
        reader = WaterReader(control._tracker, control.observer, control.inputs.clock)

    def face(yaw):
        look = control.look_by(to=(yaw, WALK_PITCH), **control._quick_options())
        if look.status != "aligned":
            if look.impulses == 0:
                raise InputRefused(f"look_{look.status}", f"Regard vers l'eau : {look.reason}.")
            raise Uncertain(f"Regard vers l'eau non prouvé ({look.status} : {look.reason}) : relire.")
        if control._tracker is not None:
            control._tracker.layout = None

    survival = control.__dict__.get("survival_limits")
    limits = control.swim_limits
    swimmer = make(
        control.inputs, reader, control.observer.profile, control.terrain, control.fluids,
        zone_ok=lambda position: control.zone.contains(position, limits.zone_margin),
        gain=lambda: control.calibration().yaw.degrees_per_count,
        pitch_gain=lambda: control.calibration().pitch.degrees_per_count, look_limits=control._look_limits(), face=face,
        entries=control.entry_banks, limits=limits,
        min_health=(survival if isinstance(survival, SurvivalLimits) else DEFAULT_SURVIVAL).min_health)
    try:
        if request is not None:
            request(swimmer)
        elif action.label == "leave_water":
            swimmer.leave(before.reading.position, action.quantity,
                          None if action.target is None else column_of(action.target))
        elif action.label == "look_afloat":
            swimmer.look(action.target, partial(learn_afloat, control, reader), before.reading.position)
        elif action.label == "stay_afloat":
            swimmer.stay(action.quantity, before.reading.position)
        else:
            column = column_of(action.target)
            if action.label == "swim_segment":
                swimmer.learn, swimmer.calm = partial(learn_afloat, control, reader), control.__dict__.get("swim_calm")
                swimmer.swim(column, before.reading.position)
            else:
                swimmer.enter(column)
    except InputRefused:
        raise
    except Uncertain as error:
        swimmer.reason = swimmer.cut or getattr(error, "code", "uncertain")
        if swimmer.emitted or not isinstance(error, (SwimRefused, FocusLost, Stopped)):
            raise
        raise InputRefused(swimmer.reason, str(error)) from error
    finally:
        if swimmer.entry is not None:
            kept = [shore for shore in control.entry_banks if shore.feet != swimmer.entry.feet]
            control.entry_banks = (swimmer.entry, *kept)[:ENTRY_KEPT]
        if action.label == "swim_segment" and request is None:
            control.swim_calm = swimmer.calm
        control.last_swim = swimmer.report()
        control.swim_final = None if swimmer.final is None else swimmer.final.position
        control._journal("verification", action.label, swimmer.reason or swimmer.status,
                         f"{action.label} : {swimmer.status}, dans l'eau : {swimmer.in_water}, {swimmer.legs} "
                         f"tronçons, {swimmer.tries} essais de sortie, {swimmer.readings} lectures.")
    if swimmer.status == "uncertain":
        raise Uncertain(f"{action.label} non prouvé ({swimmer.reason}) : relire sans renvoyer.")


def reopen_swim(control):
    """Avant une réconciliation : le joueur a pu dériver depuis la preuve, seule la nouvelle lecture le situe."""
    if control.last_swim is not None:
        control.last_swim = {**control.last_swim, "status": "interrupted"}


def swim_proven(control, action, after):
    """Preuve sur la lecture distincte du moteur, postérieure au relâchement de toutes les touches. Une demande
    interrompue ou incertaine se réconcilie par cette seule lecture : elle dit où est le joueur, rien n'est renvoyé."""
    report, reading = control.last_swim, after.reading
    if report is None:
        raise Uncertain("La nage n'a pas été menée par cette session.")
    if report["status"] in ("interrupted", "uncertain", "refused"):
        wet, shore = locate(control.terrain, control.fluids, reading.position, reading.stationary, control.entry_banks)
        landed = shore is not None and action.label == "leave_water"  # posé sur une berge connue : sortie obtenue
        control.last_swim = {**report, "status": "landed" if landed else "stopped", "head_out": None, "in_water": wet,
                             "bank": list(shore.feet) if landed else report["bank"]}
        return
    final = control.swim_final
    if final is None or math.dist(flat(final), flat(reading.position)) > PROOF_DRIFT:
        raise Uncertain("La position relue ne correspond pas à la preuve de la nage ; relire, aucun renvoi.")
    if report["status"] == "landed" and (reading.stationary is not True
                                         or abs(reading.position[1] - report["bank"][1]) > 0.05):
        raise Uncertain("Le joueur n'est pas relu posé à la hauteur de la berge ; relire, aucun renvoi.")


__all__ = ["SWIM_CAPABILITIES", "ScreenSwimmer", "WaterReader", "feed_fluids", "reopen_swim", "run_swim",
           "swim_proven"]
