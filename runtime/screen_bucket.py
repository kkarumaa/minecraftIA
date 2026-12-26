"""Seau au backend écran : ``fill_bucket`` et ``empty_bucket`` (tâche C1, docs/eau-et-bateaux.md). Les décisions sont
dans ``minecraftia.bucket`` ; le circuit (une impulsion, preuve, réconciliation) est celui de ``screen_boat``.

- ``key.use`` : **une** impulsion par demande, juste après une lecture qui montre encore ce qu'elle suppose.
- Effet non prouvé : incertain, jamais renvoyé. Un regard vers la case remplie peut suivre, pour la lire.
- Arrêt d'urgence, focus perdu, erreur : tout est relâché, **aucune** entrée ne suit. La réconciliation ne fait que
  lire ; dès que les lectures disent ce que sont le seau et la case, elle clôt la demande, réussie ou non.
"""

import time
from dataclasses import replace

from runtime.screen_boat import OPEN, ScreenBoater
from runtime.screen_swim import feed_fluids
from runtime.screen_tracker import ScreenTracker, aimed_block

from minecraftia.block_place import angles_to, held_from_hotbar
from minecraftia.boat import BoatRefused, eye_of
from minecraftia.bucket import (
    ABSENT,
    AIM_HEIGHT,
    CAPABILITY,
    DEFAULT_BUCKET_LIMITS,
    DOUBTFUL,
    FILL,
    FLUID_ONLY,
    HELD_ONLY,
    PARTIAL,
    POUR,
    PROOFS,
    RENEWED,
    RENEWING,
    SUCCESS,
    BucketRefused,
    BucketRequest,
    BucketSight,
    aims,
    effect,
    fluid_present,
    held_effect,
    held_refusal,
    renewal,
    sight_refusal,
    site_refusal,
    source_absent,
    springs_beside,
    stand_refusal,
    unknown_cells,
)
from minecraftia.screen_aim import angle_difference
from minecraftia.screen_f3 import ENTITY_CUT
from minecraftia.screen_input import InputRefused, plan_smooth_look
from minecraftia.screen_observation import Quality
from minecraftia.screen_target import STEEP_LIMIT
from minecraftia.state import Uncertain
from minecraftia.water_map import WATER

BUCKET_CAPABILITIES = tuple(CAPABILITY.values())
ACTION_OF = {name: action for action, name in CAPABILITY.items()}
# Issue connue d'une demande sans réussite. ``held_only`` : le seau a changé, pas la source ; ``fluid_only`` :
# l'inverse ; ``partial`` : l'une des deux preuves reste illisible, l'objet tenu étant lu.
CHASE_TURNS = 2  # rotations au plus vers une source pendant la dérive
REASONS = {ABSENT: "no_effect", HELD_ONLY: "fluid_unchanged", FLUID_ONLY: "held_unchanged", PARTIAL: "effect_unknown"}


class ScreenBucketer(ScreenBoater):
    """Une demande. ``scan(après)`` : ``BucketSight`` d'une lecture complète prise après cet instant ; ``look(lacet,
    tangage)`` : regard prouvé."""

    def __init__(self, inputs, scan, look, profile, terrain, fluids, *, zone_ok, limits=DEFAULT_BUCKET_LIMITS,
                 chase=None):
        super().__init__(inputs, None, scan, look, profile, terrain, fluids, zone_ok=zone_ok, gain=None,
                         look_limits=None, limits=limits)
        self.chase = chase  # ``chase(point)`` : regard tenu sur un point pendant que le courant pousse le joueur
        self.request = self.held = self.after = self.fluid = None
        self.doubts = ()
        self.beside = {}  # voisines relues depuis l'appui : ``{case: source d'eau ou non}``
        self.proven_by = self.present = None

    def report(self):
        """Compte rendu additif ``bucket``. ``held`` : seau tenu avant et à la dernière lecture ; ``seen`` : dernier
        fluide lu (case, identifiant) ; ``doubts`` : cases à regarder avant de redemander ; ``proof`` : preuve qui a
        servi (``held_and_fluid``, ``held_renewing``), ``None`` sans réussite ; ``fluid_present`` : le fluide est-il
        encore, ou déjà, à la case après l'appui ? ``None`` : non lu."""
        def held(value):
            return None if value is None else {"item": value.item, "count": value.count}
        request = self.request
        return {"status": self.status, "reason": self.reason, "pressed": self.pressed,
                "action": None if request is None else request.action,
                "fluid": None if request is None else request.fluid,
                "at": None if request is None else list(request.at), "readings": self.readings,
                "held": [held(self.held), held(self.after)],
                "seen": None if self.fluid is None else [list(self.fluid[0]), self.fluid[1]],
                "doubts": [list(cell) for cell in self.doubts], "proof": self.proven_by,
                "fluid_present": self.present}

    def transfer(self, request):
        """Remplit ou vide le seau tenu à la case demandée, et à elle seule."""
        self.request, limits = request, self.limits
        code = site_refusal(self.terrain, self.fluids, request)
        if code is not None:
            self.doubts = unknown_cells(self.terrain, self.fluids, request)
            raise BucketRefused(code)
        x, y, z = request.at
        if not self.zone_ok((x + 0.5, y + 0.5, z + 0.5)):
            raise BucketRefused("out_of_zone", "la case est hors de la zone autorisée.")
        self._use_plan(request.capability)  # raccourci inconnu : refus avant le regard
        sight = self._sight()
        start, self.held = sight.position, sight.held
        refused = held_refusal(request, sight)
        if refused is not None:
            raise BucketRefused(*refused)
        code = stand_refusal(self.terrain, self.fluids, start, request, limits)
        if code is not None:
            raise BucketRefused(code)
        # Une eau se reprend en dérivant : elle pousse le joueur avant que le seau ne soit prêt (vu en jeu). La source
        # est alors relue visée, à portée de la place **relue**, juste avant l'appui.
        adrift = self.chase is not None and request.action == FILL and request.fluid == WATER
        for aim in aims(self.terrain, start, request, limits):
            if adrift:
                self.chase(aim[2])
            else:
                self._aim(start, aim[2])
            sight = self._sight(None if adrift else start)
            code = stand_refusal(self.terrain, self.fluids, sight.position, request, limits) if adrift else None
            code = code or sight_refusal(request, sight, aim, self.held, limits)
            if code is None:
                break
        if code is not None:
            raise BucketRefused(code)
        slots = sight.slots
        self._press_use(request.capability, lambda: self._prove(slots))

    def _aim(self, position, point):
        """Regard vers ``point``. Dans la case même du joueur (C2) il serait vertical : il s'arrête à ``STEEP_LIMIT``,
        avant la butée du jeu, à moins de 0,06 bloc du point visé."""
        yaw, pitch = angles_to(eye_of(position), point)
        self.look(yaw, max(-STEEP_LIMIT, min(STEEP_LIMIT, pitch)))

    def _renewal(self):
        return renewal(self.terrain, self.fluids, self.request, self.beside)

    def _succeed(self, state):
        self.proven_by = PROOFS[state]
        return self._done(SUCCESS[self.request.action], SUCCESS[self.request.action])

    def _look_beside(self, position):
        """Relit les voisines d'une eau toujours là, seau déjà rempli : seul le regard bouge. Vrai si deux sources sont
        vues et que l'objet tenu relu n'a pas changé entre-temps."""
        request, kept = self.request, self.after
        for x, y, z in (cell for cells in springs_beside(self.terrain, self.fluids, request) for cell in cells):
            try:
                self.look(*angles_to(eye_of(position), (x + 0.5, y + AIM_HEIGHT, z + 0.5)))
            except BoatRefused:
                continue
            sight = self._read_sight()
            absent = source_absent(sight, replace(request, at=(x, y, z))) if sight.at > self.since else None
            if absent is not None:
                self.beside[(x, y, z)] = not absent
        return self._renewal() == RENEWING and self.after == kept

    def _prove(self, slots):
        request, limits, states, turned = self.request, self.limits, [], self.passive
        unnamed = self.held is not None and self.held.count == 1  # à toutes les lectures
        for index in range(limits.reads):
            self._wait(limits.read_interval if index else limits.settle)
            sight = self._read_sight()
            fresh = sight.at > self.since and sight.usable
            states.append(effect(request, self.held, slots, sight, self._renewal()) if fresh else None)
            present = fluid_present(sight, request) if fresh else None
            unnamed = unnamed and fresh and sight.held_unnamed
            self.present = self.present if present is None else present
            if states[-1] in PROOFS:
                return self._succeed(states[-1])
            if (fresh and not turned and request.action == POUR
                    and held_effect(request, self.held, slots, sight) is True):
                # Seau vidé, source pas encore vue : de biais, l'eau qui s'étale devant la cache. Viser sous sa surface.
                turned = True
                x, y, z = request.at
                try:
                    self._aim(sight.position, (x + 0.5, y + AIM_HEIGHT, z + 0.5))
                except BoatRefused:
                    pass  # les lectures restantes gardent le regard de l'appui
        if (fresh and self._renewal() == DOUBTFUL and states[-1] in (HELD_ONLY, PARTIAL)
                and held_effect(request, self.held, slots, sight) is True):
            # Seau relu plein, eau encore là ou non lue : les voisines disent si elle se renouvelle.
            if not self.passive and self._look_beside(sight.position):
                return self._succeed(RENEWED)
            if states[-1] == HELD_ONLY:
                self.doubts = tuple(springs_beside(self.terrain, self.fluids, request, self.beside)[1])
                return self._done("stopped", "renewal_unproven")
        if unnamed and self.present is (request.action == POUR):
            # Dessin du nouveau seau jamais appris (seau de lave, vu en jeu) : aucune relecture ne le nommerait, et
            # l'incertitude bloquait la session. Issue connue, sans réussite : le nommer est l'affaire de ``hold_item``.
            return self._done("stopped", "result_unnamed")
        # Relecture seule : des lectures concordantes, objet tenu lu, closent la demande sans réussite. Rien ne reste en
        # attente sans fin, et l'appui n'est jamais renvoyé.
        settled = self.passive and None not in states and sight.held is not None and sight.held.count is not None
        if len(set(states)) == 1 and (settled or states[-1] == ABSENT):
            return self._done("stopped", REASONS[states[-1]])
        return self._done("uncertain", "effect_unproven")

    def _read_sight(self):
        sight = self._guarded(lambda: self.scan(self.since), BucketSight)
        self.after, self.fluid = sight.held or self.after, sight.fluid or self.fluid
        return sight


# -- raccordement à ``ScreenControl`` -------------------------------------------------------------------------

def bucket_sight(control, read, aimed=None):
    """``BucketSight`` d'une lecture complète (``ScreenRead``). ``aimed`` : ``(bloc, identifiant)`` de la lecture
    réduite qui la précède (``aimed_block``). La lecture complète ne nomme que les stations : tout autre bloc visé sans
    cet identifiant, ou lu ailleurs, reste non lu (``block_known`` faux)."""
    f3, hotbar = getattr(read, "f3", None), getattr(read, "hotbar", None)

    def value(name):
        field = getattr(f3, name, None)
        return (True, field.value) if field is not None and field.ok else (False, None)

    def slot(found):
        if found.item.ok and found.item.value is None:
            return None, 0
        whole = found.item.ok and found.count.ok and type(found.count.value) is int
        return (found.item.value, found.count.value) if whole else None

    position, fluid = value("position")[1], value("target_fluid")[1]
    block_read, block = value("target_block")
    type_read, block_id = value("target_type")
    entity_known, entity = value("target_entity")
    if block is not None and type_read and block_id is None and aimed is not None and aimed[0] == tuple(block):
        block_id = aimed[1]
    known = block_read and type_read and (block is None) == (block_id is None)
    chosen = hotbar.slots[hotbar.selected.value] if hotbar is not None and hotbar.selected.ok else None
    unnamed = (chosen is not None and not chosen.item.ok and chosen.count is not None and chosen.count.ok
               and chosen.count.value == 1)
    line = getattr(f3, "target_entity", None)
    masked = getattr(line, "quality", None) is Quality.MASKED
    return BucketSight(
        read.observation.captured_at, control._game_view(read), None if position is None else tuple(position),
        value("yaw")[1], value("pitch")[1], None if fluid is None else (tuple(fluid[0]), fluid[1]), known,
        None if block is None else tuple(block), block_id, entity_known, entity, held_from_hotbar(hotbar),
        () if hotbar is None else tuple(slot(found) for found in hotbar.slots),
        masked, masked and line.evidence == ENTITY_CUT, unnamed)


def run_bucket(control, action, before):
    """Exécute ``fill_bucket`` ou ``empty_bucket``. ``control.last_bucket`` garde le compte rendu, même après une
    interruption."""
    control.last_bucket = control.bucketer = None
    if control.zone is None:
        raise InputRefused("zone_unknown", "zone_unknown : la zone de la session n'est pas connue du backend.")
    dimension = before.reading.dimension
    if control.fluids.dimension not in (None, dimension):
        raise InputRefused("other_dimension", "other_dimension : les fluides vus sont dans une autre dimension.")

    def look(yaw, pitch):
        found = control.look_by(to=(yaw, pitch))
        if control._tracker is not None:
            control._tracker.layout = None
        if found.status != "aligned":  # une rotation, même non prouvée, ne change pas le monde
            raise BucketRefused(f"look_{found.status}", f"regard vers la case : {found.reason}.")

    def scan(since):
        # Identifiant lu d'abord : la lecture complète reste la dernière avant l'appui. Après lui, il ne sert plus.
        aimed = None if control.bucketer.pressed else aimed_block(control)
        read = control.observer.observe_report(not_before=max(0.0, since))
        if getattr(read, "f3", None) is not None:
            feed_fluids(control, read.f3, time.time())
        return bucket_sight(control, read, aimed)

    def chase(point):
        """Regard vers ``point`` sans exiger l'immobilité : lectures réduites, au plus ``CHASE_TURNS`` rotations. Rien
        n'en est conclu : la lecture complète qui suit dit ce qui est visé."""
        profile, tracker = control.observer.profile, control._tracker or ScreenTracker(control.observer)
        gain, tolerance = control.calibration(), control.aim_limits.tolerance
        tracker.layout = None
        for turn in range(CHASE_TURNS + 1):
            reading = tracker.read()
            if not reading.usable:
                raise BucketRefused("unreadable", "position ou regard non lus pendant la dérive.")
            yaw, pitch = angles_to(eye_of(reading.position.value), point)
            gaps = (angle_difference(yaw, reading.yaw.value),
                    max(-STEEP_LIMIT, min(STEEP_LIMIT, pitch)) - reading.pitch.value)
            if max(map(abs, gaps)) <= tolerance or turn == CHASE_TURNS:
                break
            counts = round(gaps[0] / gain.yaw.degrees_per_count), round(gaps[1] / gain.pitch.degrees_per_count)
            if counts == (0, 0):
                break
            control.last_input = control.inputs.run(
                plan_smooth_look(*counts, profile=profile, limits=control._look_limits()))
            control._pause(control.look_settle)
        tracker.layout = None

    control.bucketer = ScreenBucketer(control.inputs, scan, look, control.observer.profile, control.terrain,
                                      control.fluids, zone_ok=control.zone.contains, limits=control.bucket_limits,
                                      chase=None if control._mouse_primed_seq is None else chase)
    request = BucketRequest(ACTION_OF[action.label], action.item, tuple(action.target), action.kind == "explicit",
                            dimension, action.kind == "underfoot")
    _follow(control, action, lambda bucketer: bucketer.transfer(request))


def _follow(control, action, request):
    bucketer = control.bucketer
    try:
        bucketer.perform(request)
    finally:
        control.last_bucket = bucketer.report()
        control._journal("verification", action.label, bucketer.reason or bucketer.status,
                         f"{action.label} : {bucketer.status}, {bucketer.readings} lectures.")
    if bucketer.status == "uncertain":
        raise Uncertain(f"{action.label} non prouvé ({bucketer.reason}) : relire sans renvoyer.")


def bucket_proven(control, action, after):
    """Preuve pour ``Engine.confirm``. Demande interrompue ou incertaine : même preuve, reprise par des lectures seules.
    Demande réussie : la lecture distincte du moteur ne doit pas montrer un autre objet tenu."""
    bucketer = control.bucketer
    if bucketer is None:
        raise Uncertain("La demande de seau n'a pas été menée par cette session.")
    if bucketer.status in OPEN:
        _follow(control, action, ScreenBoater.reconcile)
        return
    held = control.held_item(after)
    if bucketer.status in SUCCESS.values() and held is not None and held != bucketer.after:
        raise Uncertain("L'objet tenu relu n'est pas celui de la preuve ; relire, aucun renvoi.")


__all__ = ["BUCKET_CAPABILITIES", "ScreenBucketer", "bucket_proven", "bucket_sight", "run_bucket"]
