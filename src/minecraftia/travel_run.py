"""Trajets d'un but (BUT-03, BUT-04, docs/eau-et-bateaux.md, tâche A4) : ``Crossing`` relie ``travel.plan_trip`` aux pas
proposés au moteur par un ``GoalRun``. Simulation seulement.

Le but demande son prochain pas à ``next`` au lieu de ``route.next_move``. À terre, un pas de marche lui est rendu ; un
regard ou une entrée dans l'eau est fait ici. Dès que le joueur est dans l'eau, ou peut-être, ``step`` mène seul, un pas
par tour et un choix revu après chacun, jusqu'à la berge.

**Ne jamais laisser couler** : un but qui s'arrête alors que le joueur n'est pas prouvé au sec n'est pas rendu tout de
suite. ``save`` passe le temps restant à ``leave_water`` puis ``stay_afloat``, par tranches (le serveur sert le suivi et
l'annulation entre deux), même après un refus. Seuls l'arrêt d'urgence et la perte du focus l'interdisent. ``wet`` vaut
``None`` quand on l'ignore : ce n'est jamais « au sec ».

Sans carte des fluides ou sans nage offerte, ``next`` est exactement ``route.next_move`` et rien d'autre n'agit.
"""

import math

from .navigation import bed_distance
from .route import next_move
from .state import Uncertain
from .swim import center, column_ahead, locate
from .travel import MODES, SWIM, WALK, OutOfTime, plan_trip

# Bornes, toutes **à qualifier**.
MAX_LOOKS = 8  # balayages de cases douteuses par but
MAX_SURFACE_LOOKS = 12  # observations depuis la surface par but
SURFACE_TRIES = 3  # regards d'un nageur vers une même case, de la même place, avant de l'écarter
SAME_PLACE = 2.0  # blocs : plus loin, une case restée douteuse peut être visée de nouveau
MAX_FAILURES = 3  # tronçons ou sorties manqués avant de renoncer à la traversée
MAX_CROSSINGS = 6  # entrées dans l'eau par but
LEAVE_SLICE = 120  # s : une demande de sortie (neuf essais au plus, puis maintien)
STAY_SLICE = 30  # s : un maintien à la surface
MIN_RESCUE = 60.0  # s accordées à la mise au sec, même si le temps du but est écoulé
MAX_LEAVES = 3  # demandes de sortie d'une mise au sec
MAX_REFUSED = 4  # refus de suite, seulement si l'environnement ne sait pas attendre
REST, MAX_REST = 0.5, 2.0  # s : attente après un refus, multipliée par leur nombre, et sa borne
MAX_LOST = 3  # regards au plus vers une eau que la carte ne montre pas autour du joueur

EMERGENCY = ("stopped", "focus_lost")
# Arrêts de sûreté de la nage -> motif de BUT-05. Les autres motifs font revoir le trajet.
SAFETY_REASONS = {"low_air": "low_air", "air_unknown": "low_air", "head_under": "low_air", "not_surfaced": "low_air",
                  "low_health": "low_health", "health_unknown": "low_health", "damage": "hazard",
                  "out_of_zone": "no_route", "unreadable": "observation_unavailable",
                  "stale": "observation_unavailable",
                  # Sorti de l'eau ailleurs que sur la berge visée : sol dangereux, ou jamais prouvé sec.
                  "lava_near": "hazard", "bank_hazard": "hazard", "bank_unproven": "observation_unavailable"}


def _stop(status, reason, **evidence):
    from .goals import _Stop  # import tardif : ``goals`` importe ce module

    return _Stop(status, reason, **evidence)


class Crossing:
    """État des trajets d'un but. ``wet`` : ``False`` (rien ne dit le joueur dans l'eau), ``True`` ou ``None``."""

    def __init__(self, run):
        self.run = run
        self.wet, self.landed_at = False, None
        self.modes, self.looks, self.entered, self.failures = [], 0, 0, 0
        self.request = None  # ``(bloc, options)`` du dernier trajet demandé
        self.closed, self.avoid = {}, set()  # case visée -> d'où ; colonnes d'eau où l'avance a manqué
        self.barred = set()  # cases des pieds de berges où la sortie a manqué
        self.surface_looks = 0  # observations depuis la surface
        self.aimed = {}  # case -> (d'où, regards d'un nageur vers elle)
        self.turned = self.searched = False  # demi-tour faute de temps ; plus rien à chercher à la nage
        self.exit = None  # berge prévue
        self.last = None  # dernier compte rendu ``swim``
        self.cut = False  # ``stopped`` ou ``focus_lost`` : plus aucune entrée permise
        self.pending = self.settled = False  # effet à réconcilier ; effet réconcilié depuis
        self.until, self.leaves, self.refused, self.lost = None, 0, 0, 0
        self.exit_failed, self.last_save = False, None

    # -- environnement -------------------------------------------------------------------------------------------------

    def offered(self):
        env = self.run.env
        offered = getattr(env, "swim_offered", None)
        return (getattr(env, "fluids", None) is not None and getattr(env, "terrain", None) is not None
                and callable(offered) and bool(offered()))

    def entries(self):
        return tuple(getattr(self.run.env, "entry_banks", ()))

    def locate(self, reading):
        """``in_water`` d'une lecture : ``True``, ``False`` (terre ferme prouvée) ou ``None``."""
        env = self.run.env
        if getattr(env, "fluids", None) is None or getattr(env, "terrain", None) is None or reading.position is None:
            return None
        if self.landed_at is not None and math.dist(self.landed_at, reading.position) <= 0.05:
            return False
        return locate(env.terrain, env.fluids, reading.position, getattr(reading, "stationary", None),
                      self.entries())[0]

    def note(self, mode):
        if mode not in self.modes:
            self.modes.append(mode)

    def report(self):
        """Champs de BUT-05. Aucun bateau avant A5 : ``in_boat`` faux, ``boat_left`` nul."""
        return {"in_water": self.wet, "in_boat": False, "modes": list(self.modes), "boat_left": None}

    @property
    def used(self):
        return self.entered > 0 or self.wet is not False

    # -- choix du pas --------------------------------------------------------------------------------------------------

    def next(self, position, block, *, search=False, **options):
        """Prochain pas de marche ``(nom, arrivée)`` vers ``block`` (options de ``route.next_move``), ou ``None`` si un
        regard ou un pas dans l'eau vient d'être fait : l'appelant relit alors au tour suivant. ``Uncertain`` sans
        trajet, comme ``next_move``."""
        env = self.run.env
        if not self.offered():
            move = next_move(env.terrain, position, block, **options)
            self.note(WALK)
            return move
        self.request = block, {**options, "search": search}
        reading = self._reading()
        if self.locate(reading) is True:  # le but commence dans l'eau
            self.wet = True
            self.step()
            return None
        try:
            trip = self._plan(position)
        except OutOfTime:  # chercher à la nage ne laisserait plus le temps de revenir
            self.turned = True
            trip = self._plan(position)
        if trip.action[0] == "enter_water" and self._night_refuses(reading, trip.exit):
            trip = self._plan(position, modes=(WALK,))
        name, to = trip.action
        if name == "scan_area":
            self._look(to, trip.aims, tuple(position))
            return None
        if name == "enter_water":
            self._enter(to, trip.exit)
            return None
        self.note(WALK)
        return name, to

    def _plan(self, position, **changes):
        block, options = self.request
        env = self.run.env
        closed = {cell for cell, place in self.closed.items() if math.dist(place, position) < SAME_PLACE}
        if not changes.get("wet") and (self.looks >= MAX_LOOKS or not self._scan_offered()):
            changes.setdefault("guess", False)
        walks = getattr(env, "can_walk", None)
        if callable(walks) and not walks():  # aucun trajet ne compte sur une marche que la session n'exécute pas
            changes["modes"] = tuple(mode for mode in changes.get("modes", MODES) if mode != WALK)
        return plan_trip(env.terrain, env.fluids, position, block, entries=self.entries(), closed=closed,
                         avoid=self.avoid, barred=self.barred, explore=self._explore(), **{**options, **changes})

    def _explore(self):
        """Secondes utilisables pour chercher une berge à la nage, ou ``None`` : observation non offerte, demi-tour
        déjà fait, recherche finie ou regards épuisés."""
        offered = getattr(self.run.env, "look_afloat_offered", None)
        if (self.turned or self.searched or self.surface_looks >= MAX_SURFACE_LOOKS
                or not callable(offered) or not offered()):
            return None
        return self.run.time_left()

    def _scan_offered(self):
        offered = getattr(self.run.env, "scan_offered", None)
        return bool(callable(offered) and offered())

    def _night_refuses(self, reading, leaving):
        """Même règle que la marche : de nuit, seul un trajet qui rapproche du lit est permis. Elle se juge avant
        d'entrer ; une traversée commencée se termine toujours."""
        config = self.run.env.config
        if getattr(reading, "phase", None) != "nuit" or getattr(config, "bed", None) is None:
            return False
        return leaving is None or bed_distance(config, (leaving[0] + 0.5, leaving[1], leaving[2] + 0.5)) >= \
            bed_distance(config, reading.position)

    def _look(self, targets, aims, position):
        """Vise les cases douteuses. Une case restée douteuse n'est pas visée deux fois de la même place."""
        from .goals import _Stop  # import tardif : ``goals`` importe ce module

        self.looks += 1
        self.closed.update(dict.fromkeys(aims, position))
        try:
            self.run.act("scan_area", {"targets": targets, "water": True})
        except _Stop as stop:
            if stop.status != "blocked" or stop.reason in (*EMERGENCY, "low_health", "low_food", "vitals_unknown"):
                raise

    # -- pas dans l'eau ------------------------------------------------------------------------------------------------

    def _seconds(self, most):
        return max(1, min(most, math.floor(self.run.time_left())))

    def _propose(self, name, args, *, guard=True):
        """Un pas de nage : ``(issue, compte rendu swim)``. ``guard`` faux (mise au sec) : aucun seuil de survie ne
        retient une sortie de l'eau."""
        run = self.run
        if guard:
            run._survival_guard(name)
        run.actions += 1
        before = self.wet
        if name == "enter_water":
            self.wet = None  # jusqu'à preuve du contraire
        outcome = run.env.propose(name, args)
        swim = outcome.data.get("swim") if isinstance(outcome.data, dict) else None
        swim = swim if isinstance(swim, dict) else None
        if swim is not None:
            self.last, self.wet = dict(swim), swim.get("in_water")
        elif outcome.status == "refused":
            self.wet = before
        if name == "enter_water" and outcome.status == "refused":
            self.wet = False  # aucune entrée n'est partie de la terre ferme
        elif name != "enter_water" and outcome.status == "refused" and self.wet is False:
            self.wet = None  # refus sans entrée dans l'eau : rien ne prouve la terre ferme
        reason = (swim or {}).get("reason")
        self.cut = outcome.code if outcome.code in EMERGENCY else reason if reason in EMERGENCY else False
        self.pending = outcome.status == "uncertain" and not self.cut
        step = {"n": run.actions, "name": name, "args": args, "status": outcome.status}
        if outcome.status != "confirmed":
            step["reason"] = outcome.reason
        if swim is not None:
            step["swim"] = {key: swim.get(key) for key in ("status", "reason", "in_water")}
        run.steps.append(step)
        if self.wet is True:
            self.note(SWIM)
        if self.wet is not False:
            self.landed_at = None
        elif outcome.status == "confirmed" and name == "leave_water":
            try:
                position = run.env.observe().reading.position
                self.landed_at = None if position is None else tuple(position)
            except Uncertain:  # la sortie est déjà prouvée ; la lecture suivante situera le joueur
                pass
        return outcome, swim or {}

    def _reading(self):
        """Lecture du but. En échec, le but s'arrête avec le motif commun, jamais pris pour une absence de trajet."""
        try:
            return self.run.read(self.run.env.observe).reading
        except Uncertain as error:
            code = "stopped" if type(error).__name__ == "Stopped" else getattr(error, "code", "")
            raise _stop("blocked", code if code in EMERGENCY else "observation_unavailable",
                        detail=str(error)) from error

    def _position(self):
        reading = self._reading()
        return None if reading.position is None else tuple(reading.position)

    def _raise(self, name, outcome, swim, reason):
        status = "uncertain" if outcome.status == "uncertain" else "blocked"
        if self.cut:
            code = outcome.code if outcome.code in EMERGENCY else swim.get("reason")
            raise _stop(status, "effect_unverified" if status == "uncertain" else code, step=name, code=code,
                        engine_reason=outcome.reason, swim=dict(swim))
        damage = outcome.data.get("damage") if isinstance(outcome.data, dict) else None
        damage = damage or getattr(self.run._engine(), "last_damage", None)
        if status == "uncertain":
            raise _stop(status, "damage_taken" if isinstance(damage, dict) else "effect_unverified", step=name,
                        code=outcome.code, engine_reason=outcome.reason, swim=dict(swim),
                        **({"damage": dict(damage)} if isinstance(damage, dict) else {}))
        raise _stop(status, reason, step=name, code=outcome.code, engine_reason=outcome.reason, swim=dict(swim))

    def _enter(self, to, leaving):
        if self.entered >= MAX_CROSSINGS:
            raise _stop("blocked", "no_route", detail="Trop de traversées pour ce but.")
        self.entered += 1
        self.exit = leaving
        outcome, swim = self._propose("enter_water", {"to": list(to)})
        if outcome.status == "confirmed":
            self.note(SWIM)
            return
        self._missed("enter_water", outcome, swim, tuple(to))

    def _missed(self, name, outcome, swim, column=None):
        """Pas manqué : effet incertain ou sûreté, le but s'arrête ; sinon la colonne est évitée et le trajet revu."""
        reason = swim.get("reason") or ""
        if outcome.status == "uncertain" or self.cut:
            self._raise(name, outcome, swim, reason)
        if reason in SAFETY_REASONS:
            self._raise(name, outcome, swim, SAFETY_REASONS[reason])
        self.failures += 1
        if column is not None and swim:  # refus du moteur seul (état changé…) : la colonne n'y est pour rien
            self.avoid.add(column)
        if self.failures >= MAX_FAILURES:
            self._raise(name, outcome, swim, "hazard" if reason == "hazard_on_path" else "drift")

    def step(self):
        """Un pas dans l'eau ; faux si le joueur n'y est pas (le but mène)."""
        if self.wet is False:
            return False
        if self.wet is True:
            self.note(SWIM)
        position = self._position()
        name, to = "leave_water", None
        if position is not None and self.request is not None and self.wet is True:
            try:
                trip = self._plan(position, wet=True)
                (name, to), self.exit = trip.action, trip.exit
            except OutOfTime:  # demi-tour : la berge connue la plus proche, tant que le temps y suffit
                self.turned, self.exit = True, None
            except Uncertain:
                # Plus de trajet d'ici : la berge connue la plus proche, puis un nouveau choix sans recherche à la nage.
                self.searched, self.exit = True, None
        if name == "look_afloat":
            self.surface_looks += 1
            for cell in trip.aims:  # les yeux d'un nageur montent et descendent : un regard peut manquer sa case
                place, count = self.aimed.get(cell, (position, 0))
                count = count + 1 if math.dist(place, position) < SAME_PLACE else 1
                self.aimed[cell] = position, count
                if count >= SURFACE_TRIES:
                    self.closed[cell] = position
            outcome, swim = self._propose(name, {"targets": to})
            if outcome.status != "confirmed":
                self._missed(name, outcome, swim)
            return True
        if name == "swim_segment":
            outcome, swim = self._propose(name, {"to": list(to)})
            if outcome.status != "confirmed":
                self._missed(name, outcome, swim, None if position is None else column_ahead(position, center(to)))
            return True
        args = {"seconds": self._seconds(LEAVE_SLICE), **({} if to is None else {"to": list(to)})}
        outcome, swim = self._propose("leave_water", args)
        if outcome.status == "confirmed":
            if self.exit is not None and swim.get("bank") not in (None, list(self.exit)):
                self.barred.add(tuple(self.exit))  # berge essayée en vain : un autre trajet
                self.failures += 1
                if self.failures >= MAX_FAILURES:
                    raise _stop("blocked", "drift", step="leave_water", swim=dict(swim),
                                detail="Sorties répétées sur une autre berge que celle du trajet.")
            return True
        if swim.get("status") == "exit_failed":
            self.exit_failed = True
            self._raise("leave_water", outcome, swim, "exit_failed")
        self._missed("leave_water", outcome, swim)
        return True

    # -- mise au sec ---------------------------------------------------------------------------------------------------

    def saving(self, stop):
        """Le but s'arrête : faut-il d'abord mettre le joueur au sec, ou le tenir à la surface ?"""
        if self.wet is False or self.cut:
            return False
        return stop.reason not in EMERGENCY and stop.evidence.get("code") not in EMERGENCY

    def _settle(self):
        """Effet incertain : une relecture sans aucune entrée. Vrai si plus rien n'est en attente."""
        reconcile = getattr(self.run.env, "reconcile", None)
        if not callable(reconcile):
            return False
        outcome = reconcile()
        swim = outcome.data.get("swim") if isinstance(outcome.data, dict) else None
        if isinstance(swim, dict):
            self.last, self.wet = dict(swim), swim.get("in_water")
        self.run.steps.append({"n": self.run.actions, "name": "reconcile", "status": outcome.status,
                               "in_water": self.wet})
        self.pending = outcome.status == "uncertain"
        self.settled = not self.pending
        return self.settled

    def _rest(self):
        """Courte attente sans entrée entre deux refus, de plus en plus longue. Faux si l'environnement ne sait pas
        attendre et que les refus se répètent."""
        self.refused += 1
        wait = getattr(self.run.env, "wait", None)
        if not callable(wait):
            return self.refused < MAX_REFUSED
        wait(min(MAX_REST, REST * self.refused))
        return True

    def _search_water(self):
        """Joueur hors d'une eau **vue**, sans être prouvé au sec : regarder autour de lui, ce qui alimente la carte
        des fluides. Le moteur refuse sans entrée tant que le joueur bouge."""
        self.lost += 1
        run = self.run
        run.actions += 1
        outcome = run.env.propose("scan_area", {"band": "ground"})
        run.steps.append({"n": run.actions, "name": "scan_area", "args": {"band": "ground"}, "status": outcome.status})
        self.cut = outcome.code if outcome.code in EMERGENCY else False
        self.pending = outcome.status == "uncertain" and not self.cut

    def save(self):
        """Une action de mise au sec ; faux quand c'est fini : au sec, temps écoulé, interruption, ou eau restée
        introuvable après ``MAX_LOST`` regards. Un refus, une sortie manquée ou une lecture perdue ne l'arrêtent
        pas."""
        env = self.run.env
        now = env.now()
        if self.until is None:
            self.until = now + max(self.run.time_left(), MIN_RESCUE)
        left = math.floor(self.until - now)
        if self.wet is False or self.cut or left < 1 or self.lost >= MAX_LOST:
            return False
        try:
            check = getattr(env, "check_stop", None)
            if callable(check):
                check()
            if self.pending and not self._settle():
                return self._rest()
            if self.wet is None:  # la terre ferme se prouve par une lecture, jamais par défaut
                self.wet = self.locate(env.observe().reading)
            if self.wet is False:
                return False
            leaving = self.leaves < MAX_LEAVES and not self.exit_failed and self.last_save != "leave_water"
            name = self.last_save = "leave_water" if leaving else "stay_afloat"
            outcome, swim = self._propose(name, {"seconds": min(left, LEAVE_SLICE if leaving else STAY_SLICE)},
                                          guard=False)
            if self.wet is False or self.cut:
                return False
            self.exit_failed = self.exit_failed or swim.get("status") == "exit_failed"
            if outcome.status != "refused":
                self.leaves += leaving  # un essai refusé sans entrée ne compte pas
                if leaving or outcome.status == "confirmed":
                    self.refused = 0
                    return True
            elif swim.get("reason") == "not_in_water":
                self._search_water()
            return not self.cut and self._rest()
        except Uncertain as error:
            code = "stopped" if type(error).__name__ == "Stopped" else getattr(error, "code", "")
            self.cut = code if code in EMERGENCY else False
        try:
            return not self.cut and self._rest()
        except Uncertain as error:
            self.cut = "focus_lost" if getattr(error, "code", "") == "focus_lost" else "stopped"
            return False

    def reach_shore(self):
        """Avant une annulation par la manageuse : mise au sec d'au plus ``LEAVE_SLICE`` s, puis le but rend la main."""
        if self.wet is not False and not self.cut:
            self.until = self.run.env.now() + min(LEAVE_SLICE, max(self.run.time_left(), MIN_RESCUE))
            while self.save():
                pass


__all__ = ["Crossing", "MAX_CROSSINGS", "MAX_FAILURES", "MAX_LOOKS"]
