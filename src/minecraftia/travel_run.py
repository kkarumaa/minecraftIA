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

from .boat import seat_height
from .boat_chest import EMPTY, UNREAD, item_may_hold, may_hold
from .bubbles import LIFTS, column_kind, eyes_under, pulling_columns
from .bucket_trip import BucketUse, Wash, Ways
from .dive import body_columns
from .lava_bridge import Bridge, carries, overhangs
from .navigation import bed_distance
from .rapids import plan_crossing
from .route import next_move
from .state import Uncertain
from .swim import center, column_ahead, column_of, ledge, line_refusal, locate, surface_level, swimmable
from .travel import BOAT, MODES, SWIM, WALK, BoatPlan, OutOfTime, plan_bridge, plan_trip, walker_view
from .water_map import LAVA, WATER

# Bornes, toutes **à qualifier**.
MAX_LOOKS = 8  # balayages de cases douteuses par but
MAX_SURFACE_LOOKS = 12  # observations depuis la surface par but
SURFACE_TRIES = 2  # regards d'un nageur vers une même case, de la même place, avant de l'écarter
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
# Bateau (A6).
MAX_LAUNCHES = 3  # poses par but
MAX_BOAT_FAILURES = 2  # poses ou embarquements manqués avant de renoncer au bateau
# Embarquement refusé, sans appui, pour le bloc derrière la coque (C9, C10) : de la même place, le regard le retrouve.
# ``target_unread`` n'y est pas : une lecture peut manquer une fois. Le second essai se fait donc sur place, et
# ``MAX_BOAT_FAILURES`` en fait le dernier.
SAME_AIM = ("interactive_target", "target_doubtful")
MAX_BOARD_MOVES = 2  # pas demandés pour gagner une autre place d'embarquement avant de renoncer au bateau
MAX_RECOVERIES = 6  # demandes de reprise du bateau par but
MAX_FOLLOW = 8.0  # blocs : plus loin, un bateau qui dérive est laissé
RECOVER_MARGIN = 30.0  # s de but restantes sous lesquelles le bateau est laissé
BOAT_DONE = ("placed", "boarded", "arrived", "landed", "recovered", "opened")
MAX_OPENINGS = 2  # ouvertures du coffre d'un bateau par but (C6)
CHEST_SECONDS = 15.0  # s de but gardées en plus pour ouvrir, lire et refermer ce coffre
MAX_CLOSES = 2  # demandes de fermeture d'un menu ouvert par le trajet
ADRIFT = ("drift", "bank_too_far")  # le bateau a glissé de la berge : il accoste de nouveau
SAILED = 2.0  # blocs parcourus par un tronçon arrêté en route sans compter comme un échec
FOLLOWED = ("out_of_reach", "boat_not_found", "item_missing", "not_in_water")

# Lave et eaux difficiles (B3).
MAX_ESCAPES = 3  # réactions au feu par but
MAX_SEAT_BURNS = 8  # pas en bateau interrompus par le feu, joueur assis, avant de renoncer à rejoindre une berge
MAX_PASSAGES = 3  # passages de blocs par but
EDGE_TRIES = 2  # marches vers un même bord avant de renoncer au passage
EDGE_LEG = 6  # colonnes au plus par marche accroupie d'un passage
PASSAGE_MARGIN = 30.0  # s de but gardées en plus de la durée estimée d'un passage
# Pas sans effet sur le monde : interrompus par le feu, le but les refait après la réaction.
MOVES = frozenset({"walk_segment", "step_segment", "scan_area", "enter_water", "swim_segment", "leave_water",
                   "look_afloat", "cross_current", "follow_fall", "sail_segment", "leave_boat", "escape_fire"})
FIRE_ENDS = frozenset({"dead", "out_of_zone", "unreadable", "stale"})  # réaction arrêtée : le but s'arrête aussi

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


class OnFire(Exception):
    """Un pas a été refusé par ``fire_first`` : rien n'a été pressé. ``GoalRun.step`` mène la réaction (LAV-03), puis la
    même phase du but est réévaluée. Ce n'est ni un ``_Stop`` ni un ``Uncertain`` : aucun but ne l'intercepte."""


def _interrupted(error):
    """Arrêt d'urgence ou perte de focus : jamais pris pour une absence de trajet."""
    return type(error).__name__ == "Stopped" or getattr(error, "code", "") in EMERGENCY


def fire_first(outcome):
    return outcome.status == "refused" and str(outcome.reason).startswith("fire_first")


class Crossing:
    """État des trajets d'un but. ``wet`` : ``False`` (rien ne dit le joueur dans l'eau), ``True`` ou ``None``."""

    def __init__(self, run):
        from .boat_build import BoatBuilder  # import tardif : il emploie le but ``craft`` de ``goals``

        self.run = run
        self.walk_only = False  # trajet d'une fabrication (C6) : à pied seulement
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
        # Bateau (A6). ``aboard`` : assis dans celui de la session ; ``None`` : à relire.
        self.aboard, self.last_boat = False, None
        self.boat_off = self.recovering = False  # bateau abandonné pour ce but ; reprise en cours
        self.launches = self.sail_failures = self.recoveries = 0
        self.boat_left = None  # bateau laissé sur place
        self.no_board, self.board_moves = set(), 0  # colonnes d'où monter a été refusé ; pas vers une autre place (C10)
        self.rider = None  # C5 : passager du bateau à la fin d'une traversée (``aboard``, ``lost``, ``unverified``)
        # Bateau fabriqué, coffre lu avant la reprise (C6).
        self.builder = BoatBuilder(self)
        self.openings, self.chest = 0, None  # ouvertures du coffre ; ce qui en est su, ``{state, reason}``
        self.menu_left_open = None  # menu que le trajet n'a pas pu refermer, ou peut-être resté ouvert
        # Lave et eaux difficiles (B3).
        self.escapes = self.seat_burns = 0  # réactions au feu menées ; pas interrompus par le feu, joueur assis
        self.passage, self.passages = None, []  # passage de blocs en cours ; comptes rendus des passages
        self.passage_code = None  # motif du passage abandonné : aucun autre n'est tenté
        self.edge = (None, 0)  # case de lave devant le joueur, marches vers son bord
        self.falls_off = False  # chute manquée : plus aucune pour ce but
        self.currents = set()  # arrivées déjà tentées par ``cross_current``
        self.bucket = BucketUse(self)  # seau d'eau : éteindre le joueur, neutraliser la lave (C2)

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
        if self._seated(reading):  # hauteur assise au-dessus de l'eau vue : bateau ou nageur, rien ne le dit ici
            return None
        return locate(env.terrain, env.fluids, reading.position, getattr(reading, "stationary", None),
                      self.entries())[0]

    def note(self, mode):
        if mode not in self.modes:
            self.modes.append(mode)

    def report(self):
        """Champs de BUT-05. ``in_boat`` : ``None`` si on ne le sait pas ; ``boat_left`` : objet et case du bateau de
        la session resté sur place."""
        unknown = self.wet is None and (self.last_boat or {}).get("in_boat", False) is None
        return {"in_water": False if self.aboard else self.wet, "in_boat": None if unknown else self.aboard,
                "modes": list(self.modes), "boat_left": self.boat_left or self._moored(),
                **({"lava_passages": [dict(entry) for entry in self.passages]} if self.passages else {}),
                **({"fire_escapes": self.escapes} if self.escapes else {}),
                **({"rider": dict(self.rider)} if self.rider else {}),
                **({"boat_built": dict(self.builder.entry)} if self.builder.entry else {}),
                **({"boat_chest": dict(self.chest)} if self.chest else {}),
                **({"menu_left_open": dict(self.menu_left_open)} if self.menu_left_open else {}),
                **self.bucket.report()}

    @property
    def used(self):
        return (self.entered > 0 or self.wet is not False or self.launches > 0 or self.aboard
                or bool(self.passages) or self.escapes > 0 or bool(self.bucket.uses))

    # -- feu et lave (LAV-03) ------------------------------------------------------------------------------------------

    def burning(self):
        """Un contact prouvé avec la lave ou le feu donne-t-il la priorité à la réaction ? Lecture seule."""
        ask = getattr(self.run.env, "on_fire", None)
        return bool(callable(ask) and ask())

    def escape(self, settle=False):
        """Mène ``escape_fire``, une demande bornée, puis situe le joueur : le trajet est réévalué depuis là. Rend
        ``None``, ou le motif qui arrête le but. ``settle`` : le pas d'avant est resté incertain, à réconcilier."""
        run = self.run
        if self.aboard:  # assis, la réaction ne peut pas marcher : ``_sail`` rejoint la berge la plus proche
            self.seat_burns += 1
            if self.pending or settle:
                self._settle()
            return "hazard" if self.seat_burns > MAX_SEAT_BURNS else None
        if self.escapes >= MAX_ESCAPES:
            return "hazard"
        self.escapes += 1
        run.actions += 1
        outcome = run.env.propose("escape_fire", {})
        fire = outcome.data.get("fire") if isinstance(outcome.data, dict) else None
        fire = fire if isinstance(fire, dict) else {}
        reason = fire.get("reason")
        run.steps.append({"n": run.actions, "name": "escape_fire", "args": {}, "status": outcome.status,
                          **({} if outcome.status == "confirmed" else {"reason": outcome.reason}),
                          "fire": {key: fire.get(key) for key in ("status", "reason", "in_lava", "in_water")}})
        self._close_passage("on_fire")
        self.cut = outcome.code if outcome.code in EMERGENCY else reason if reason in EMERGENCY else False
        if self.cut:
            self.wet, self.landed_at = fire.get("in_water"), None
            return self.cut
        self.pending = outcome.status == "uncertain"
        if (self.pending or settle) and not self._settle():
            return "hazard"
        if self.aboard:  # assis : ni sol ni eau à situer, le bateau rejoint une berge (``_sail``)
            return None
        dry = fire.get("on_safe_ground") or fire.get("on_margin_ground")
        if outcome.status != "refused" or dry:
            self.landed_at = None
            self.wet = False if dry else fire.get("in_water")
            if self.wet is None:
                self.wet = self.locate(self._reading())
        if reason == "no_known_water" and fire.get("on_safe_ground") is True:
            self.bucket.douse()  # aucune eau connue accessible : le seau, si la session et la dimension le permettent
        return "hazard" if fire.get("in_lava") is True or reason in FIRE_ENDS else None

    # -- passage de blocs sur la lave (LAV-02) -------------------------------------------------------------------------

    def _lava_known(self):
        fluids = getattr(self.run.env, "fluids", None)
        return fluids is not None and any(seen.kind == LAVA for seen in fluids.cells.values())

    def _bridge(self, position, reading, error):
        """Aucun détour : pas vers un passage, ou premier pas de ce passage (``None``). Blocs posés, ou lave
        neutralisée au seau (C2), selon la durée estimée. ``Uncertain`` avec les motifs si la session ne permet ni
        l'un ni l'autre."""
        env = self.run.env
        if self.walk_only or not self._lava_known():
            raise error
        ask = getattr(env, "passage_blocks", None)
        found = ask() if callable(ask) else "placing_not_permitted"
        limit = None
        if self.passage_code is not None or len(self.passages) >= MAX_PASSAGES:
            limit = self.passage_code or "too_many_passages"
        found, bucket = limit or found, limit or self.bucket.refusal(reading)
        if isinstance(found, str) and bucket is not None:
            raise Uncertain(f"{error} Passage sur la lave refusé : {found} ; seau : {bucket}.") from error
        block, options = self.request
        options = {key: value for key, value in options.items() if key != "search"}
        blocks, blocked = None, f"{found} ; seau : " if isinstance(found, str) else ""
        if not blocked:
            item, count, refusal = found

            def allows(cell):  # la case que le but demande (lave à puiser, pose) n'est jamais couverte par un passage
                return "goal_cell" if cell == tuple(block) else refusal(cell)
            blocks = Bridge(item, count, allows)
        bridge = blocks if bucket is not None else Ways(blocks, tuple(block))
        try:
            name, to = plan_bridge(env.terrain, env.fluids, position, block, bridge, **options)
        except Uncertain as other:
            raise Uncertain(f"{error} Passage sur la lave refusé : {blocked}no_proven_passage.") from other
        if name != "lava_passage":
            self.note(WALK)
            return name, to
        run = self.run
        if self._night_refuses(reading, to.end):
            raise Uncertain(f"{error} Passage sur la lave refusé : night.") from error
        if (run.time_left() < to.seconds + PASSAGE_MARGIN
                or run.max_actions - run.actions < 4 * len(to.gaps) + len(to.columns) + 4):
            raise Uncertain(f"{error} Passage sur la lave refusé : budget.") from error
        self.passage, self.edge = to, (None, 0)
        self.passages.append({"from": list(to.start), "to": list(to.end), "item": to.item, "placed": [],
                              "status": "started"})
        if to.gaps and self._passage_act("hold_item", {"item": to.item}) is not None:
            # encore hors de la marge : rien à défaire
            self._close_passage("bucket_not_held" if isinstance(to, Wash) else "block_not_held")
        return None

    def _close_passage(self, code=None):
        if self.passage is not None:
            wash = isinstance(self.passage, Wash)
            self.passages[-1]["status"] = "crossed" if code is None else code
            self.passage, self.passage_code = None, code
            if code == "on_fire" or wash:  # joueur déplacé par la réaction, ou seau écarté : un autre passage, borné
                self.passage_code = None
            if wash:
                self.bucket.closed(code)

    def _passage_act(self, name, args):
        """Un pas du passage : ``None``, ou le motif d'un refus ou d'un échec **connu**. Interruption, effet incertain
        et garde-fou de survie arrêtent le but, joueur immobile et porté."""
        from .goals import _Stop  # import tardif : ``goals`` importe ce module

        try:
            self.run.act(name, args)
        except _Stop as stop:
            if stop.status != "blocked" or stop.reason in EMERGENCY or "vitals" in stop.evidence:
                raise
            return str(stop.evidence.get("engine_reason") or stop.reason).split(" :")[0]
        return None

    def _cross_lava(self):
        """Un pas du passage, d'après une lecture neuve : marcher accroupi jusqu'au bord, poser **un** bloc devant soi,
        puis seulement s'y engager. Bloc non posé ou bord non atteint : retour accroupi au départ, sans autre essai."""
        passage, reading = self.passage, self._reading()
        env, feet, position = self.run.env, passage.feet, reading.position
        columns = [(passage.start[0], passage.start[2]), *passage.columns]
        here = None if position is None else column_of(position)
        if here not in columns or abs(position[1] - feet) > 0.05:
            self._close_passage("left_passage")
            raise _stop("blocked", "hazard", detail="Le joueur n'est plus sur le passage de blocs.")
        at = columns.index(here)
        missing = next((index for index, (x, z) in enumerate(columns)
                        if not carries(env.terrain, env.fluids, (x, feet - 1, z))), None)
        if self.passages[-1]["status"] == "going_back":
            if at == 0:
                self._close_passage(self.passages[-1].pop("reason"))
                return
            missing, goal = None, 0
        elif missing is not None and isinstance(passage, Wash):  # lave qui n'est plus neutralisée : aucun bloc à poser
            self._turn_back("lava_not_neutralised")
            return
        else:
            goal = len(columns) - 1 if missing is None else missing
        if missing is not None and at == missing:
            gap = columns[missing][0], feet - 1, columns[missing][1]
            if overhangs(position, gap):
                code = self._passage_act("place_block", {"target": list(gap), "item": passage.item, "sneak": True})
                if code is not None:
                    self._turn_back(code)
                    return
                self.passages[-1]["placed"].append(list(gap))
                if not carries(env.terrain, env.fluids, gap):  # pose confirmée, mais les cartes ne la montrent pas
                    self._turn_back("block_unproven")
                return
            self._turn_back("edge_missed")
            return
        if at == goal:
            self._close_passage()
            return
        if missing is None:
            goal = min(goal, at + EDGE_LEG) if goal > at else max(goal, at - EDGE_LEG)
        elif goal - at > EDGE_LEG:
            goal = at + EDGE_LEG
        self.edge = goal, self.edge[1] + 1 if self.edge[0] == goal else 1
        if self.edge[1] > EDGE_TRIES:
            if self.passages[-1]["status"] == "going_back":
                self._close_passage("path_blocked")
                raise _stop("blocked", "hazard", detail="Retour empêché sur le passage de blocs.")
            self._turn_back("edge_not_reached")
            return
        code = self._passage_act("walk_segment", {"to": list(columns[goal]), "edge": True})
        if code is not None:
            if self.passages[-1]["status"] == "going_back":
                self._close_passage(code)
                raise _stop("blocked", "hazard", detail=f"Retour refusé sur le passage de blocs ({code}).")
            self._turn_back(code)

    def _turn_back(self, code):
        """Le passage est abandonné : retour sur les blocs déjà prouvés, puis le but reçoit ``code``."""
        self.passages[-1].update(status="going_back", reason=code)
        self.edge = None, 0

    # -- bateau (A6) ---------------------------------------------------------------------------------------------------

    def _boat(self):
        return getattr(self.run.env, "boat", None)

    def _moored(self):
        """Bateau de la session où le joueur n'est pas, ou ``None``."""
        boat = self._boat()
        if boat is None or boat.aboard or self.aboard:
            return None
        return {"item": boat.item, "at": [math.floor(boat.near[0]), boat.at[1], math.floor(boat.near[1])]}

    def _seated(self, reading):
        """La lecture montre-t-elle le joueur à la hauteur assise du bateau où la session le croit ?"""
        boat = self._boat()
        return (boat is not None and boat.aboard and reading.position is not None
                and seat_height(reading.position[1], boat.at[1], boat.kind))

    def on_land(self, reading):
        """Ni dans une eau vue, ni dans le bateau de la session : seule la marche fait alors avancer le but."""
        return not self._seated(reading) and self.locate(reading) is not True

    def _still_seated(self, reading):
        """Deux lectures espacées à la même hauteur assise : un joueur qui coule ne fait que la traverser."""
        wait = getattr(self.run.env, "wait", None)
        if not self._seated(reading) or not callable(wait):
            return False
        wait(0.4)
        again = self.run.env.observe().reading
        return self._seated(again) and abs(again.position[1] - reading.position[1]) <= 0.06

    def _fleet(self):
        """``BoatPlan`` du bateau utilisable depuis la terre : celui de la session, resté là, sinon un bateau porté."""
        env, boat = self.run.env, self._boat()
        offered = getattr(env, "boat_offered", None)
        if self.boat_off or self.recovering or not callable(offered) or not offered():
            return None
        closed = frozenset(self.no_board)
        if boat is not None:
            return None if boat.broken or boat.aboard else BoatPlan(
                tuple(self._moored()["at"]), chest=may_hold(boat), closed=closed)
        item = self._carried() if self.launches < MAX_LAUNCHES else None
        return None if item is None else BoatPlan(chest=item_may_hold(item), closed=closed)

    def _carried(self):
        """Bateau lu en inventaire, ou celui que ce but vient de fabriquer et de prouver."""
        return self.run.env.boat_carried() or self.builder.built

    def _boat_seen(self, name, outcome):
        """Où est le joueur d'après le compte rendu ``boat`` : bateau, eau ou sol, ou ``None`` : à relire."""
        found = outcome.data.get("boat") if isinstance(outcome.data, dict) else None
        if not isinstance(found, dict):
            return
        self.last_boat = found
        if found.get("in_boat") is True:
            self.aboard, self.wet = True, False
            self.note(BOAT)
        elif self.aboard or name == "board_boat" and found.get("in_boat") is None:
            self.aboard, self.wet = False, found.get("in_water")
        elif found.get("in_water") is True or self.wet is None:
            self.wet = found.get("in_water")
        if self.wet is not False:
            self.landed_at = None

    def _boat_act(self, name, args):
        """Un pas du bateau : ``(réussi, compte rendu)``. Un effet incertain est réconcilié aussitôt, sans entrée : le
        joueur est peut-être à l'eau. Arrêt d'urgence, focus, dégât, effet resté inconnu : le but s'arrête."""
        run = self.run
        run._survival_guard(name)
        run.actions += 1
        self.last_boat = None
        outcome = run.env.propose(name, args)
        self._boat_seen(name, outcome)
        found = self.last_boat or {}
        reason = found.get("reason")
        self.cut = outcome.code if outcome.code in EMERGENCY else reason if reason in EMERGENCY else False
        self.pending = outcome.status == "uncertain" and not self.cut
        run.steps.append({"n": run.actions, "name": name, "args": args, "status": outcome.status,
                          **({} if outcome.status == "confirmed" else {"reason": outcome.reason}),
                          "boat": {key: found.get(key) for key in ("status", "reason", "in_boat", "in_water")}})
        if fire_first(outcome):
            raise OnFire
        if self.cut:
            raise _stop("uncertain" if outcome.status == "uncertain" else "blocked",
                        "effect_unverified" if outcome.status == "uncertain" else self.cut, step=name, code=self.cut,
                        engine_reason=outcome.reason, boat=dict(found))
        if self.pending:
            damage = outcome.data.get("damage") if isinstance(outcome.data, dict) else None
            settled = self._settle()
            found = self.last_boat or {}
            if settled and self.wet is None:  # eau ou sol : relus, jamais supposés
                self.wet = self.locate(self._reading())
            if not settled or isinstance(damage, dict):
                raise _stop("uncertain", "damage_taken" if isinstance(damage, dict) else "effect_unverified", step=name,
                            code=outcome.code, engine_reason=outcome.reason, boat=dict(found))
        return outcome.status == "confirmed" or found.get("status") in BOAT_DONE, found

    def _launch(self, name, at, leaving, position):
        """Tient et pose le bateau porté, ou monte dans celui de la session, depuis ``position``."""
        from .goals import _Stop  # import tardif : ``goals`` importe ce module

        self.exit = leaving
        if name == "place_boat":
            self.launches += 1
            try:
                self.run.act("hold_item", {"item": self._carried()})
            except _Stop as stop:
                if stop.status != "blocked" or stop.reason in EMERGENCY or "vitals" in stop.evidence:
                    raise
                self.boat_off = True
                return
        done, found = self._boat_act(name, {} if at is None else {"at": list(at)})
        if done and name == "place_boat":
            self.builder.built = None  # posé : la session le connaît, et la reprise le rend à l'inventaire
        elif done:
            self.no_board, self.board_moves = set(), 0
        if not done:
            self.sail_failures += 1
            self.boat_off = self.sail_failures >= MAX_BOAT_FAILURES  # un autre moyen ; le bateau posé est repris
            if name == "board_boat" and found.get("reason") in SAME_AIM:
                self.no_board.add(column_of(position))

    def _give_boat_up(self, trip):
        """Après un embarquement refusé pour le bloc visé (``SAME_AIM``), ``trip`` monte d'une autre place connue,
        ``MAX_BOARD_MOVES`` pas au plus pour la gagner ; sinon le bateau est abandonné aussitôt (C10). Vrai si ``trip``
        comptait encore sur lui : à choisir de nouveau."""
        if not self.no_board or self.boat_off:
            return False
        if BOAT in trip.modes:
            self.board_moves += trip.action[0] != "board_boat"
            if self.board_moves <= MAX_BOARD_MOVES:
                return False
        self.boat_off = True
        return BOAT in trip.modes

    def _salvage(self, error):
        """Plus aucun trajet (``error``) : avant l'arrêt du but, reprend d'ici le bateau qu'il a posé (C10). Tout se
        fait dans le même tour, puis l'appelant rend ``error`` : le motif d'origine ne dépend pas du temps passé. Vrai
        seulement si l'ouverture du coffre a fait monter le joueur : ``_sail`` mène alors.

        Rien n'est tenté si le joueur brûle ou n'est pas prouvé hors de l'eau, si un effet reste incertain ou après un
        arrêt. Le bateau n'est pas suivi à la nage. Urgence, focus perdu, effet resté incertain ou menu resté ouvert
        pendant la reprise l'emportent sur ``error``, gardé dans ``no_trip``."""
        from .goals import _Stop  # import tardif : ``goals`` importe ce module

        run = self.run
        if (not self.launches or self.boat_left is not None or self._moored() is None or self.wet is not False
                or self.pending or self.cut or self.burning()):
            return False
        self.recovering, first = True, len(run.steps)
        try:
            for _ in range(MAX_RECOVERIES):
                if run.actions >= run.max_actions or not self._recover(follow=False):
                    break
                if self.aboard:
                    return True
                if (not self.recovering or self.wet is not False  # repris, ou joueur tombé à l'eau
                        or any(step["name"] == "reconcile" for step in run.steps[first:])):  # jamais redemandé
                    break
        except OnFire:  # refusé sans entrée : le but s'arrête, et ``GoalRun`` mène d'abord la réaction au feu
            pass
        except _Stop as stop:
            if stop.status == "uncertain" or self.cut or stop.reason in EMERGENCY or self.menu_left_open:
                stop.evidence["no_trip"] = str(error)
                raise
            # Refus connu, dont le seuil de santé : bateau laissé, le motif d'origine reste rendu.
        self.boat_left, self.recovering, self.boat_off = self.boat_left or self._moored(), False, True
        return False

    def _sail(self):
        """Un pas à bord, d'après une lecture neuve. Sans trajet vers le but, ou si le joueur assis brûle, la berge la
        plus proche : descendre passe avant tout, puis la réaction au feu prend la main à terre."""
        reading = self._reading()
        if not self._seated(reading):  # plus à bord : eau ou sol relus, puis un nouveau choix
            self.aboard, self.recovering, self.wet = False, True, self.locate(reading)
            return
        position, trip = tuple(reading.position), None
        # Portée infinie : l'estimation du calcul (``Ground.estimate``) est nulle. Sinon elle vise le but, et une berge
        # plus lointaine mais de son côté passerait avant la plus proche.
        nearest = {"reach": math.inf, "arrive": lambda point: True}
        for ashore in (nearest,) if self.burning() else ({}, nearest):
            try:
                trip = self._plan(position, boat=BoatPlan(aboard=True), modes=(*MODES, BOAT), **ashore)
                break
            except Uncertain:
                continue
        if trip is None:
            raise _stop("blocked", "no_route", detail="Aucune berge connue n'est accessible en bateau.")
        (name, to), self.exit = trip.action, trip.exit
        done, found = self._boat_act(name, {"to": list(to)} if name == "sail_segment"
                                     else {"seconds": self._seconds(LEAVE_SLICE)})
        if not self.aboard:  # descendu, ou bateau perdu en route
            self.recovering = True
        if done:
            return
        here = self._reading().position if self.aboard else None
        if here is None or math.dist(here, position) < SAILED:  # arrêt en route après une vraie avance : rien de perdu
            self.sail_failures += 1
        if not self.aboard:
            return
        if name == "leave_boat" and self.exit is not None and found.get("reason") not in ADRIFT:
            self.barred.add(tuple(self.exit))
        elif found.get("reason") in ("no_progress", "path_blocked"):
            self.avoid.add(column_ahead(position, center(to)))
        if self.sail_failures >= MAX_FAILURES:
            raise _stop("blocked", "drift", step=name, boat=dict(found),
                        detail="Le bateau n'avance pas ou ne peut pas accoster ; le joueur y est resté assis.")

    def _recover(self, follow=True):
        """Un pas de la reprise du bateau ; faux quand elle est finie. En échec, il est laissé et signalé : le trajet
        continue. ``follow`` faux : un bateau hors de portée n'est pas rejoint à la nage."""
        boat = self._boat()
        if boat is None:
            self.recovering = False
            return False
        if getattr(boat, "rider", None) is not None:  # C5 : jamais repris tant que le passager y est peut-être
            if self._rider_gone(boat.rider):
                return True  # perdu en route : signalé, et le trajet est choisi de nouveau
            self.boat_left, self.recovering, self.boat_off = self._moored(), False, True
            return False
        holds = may_hold(boat) and not boat.broken  # C6 : repris seulement si son coffre vient d'être lu vide
        ready = self.recoveries < MAX_RECOVERIES and self.run.time_left() >= RECOVER_MARGIN
        if ready and holds:
            ready = self._chest_ready()
            if self.aboard:  # l'ouverture a fait monter le joueur : il descend d'abord (``_sail``)
                return True
        if ready:
            self.recoveries += 1
            done, found = self._boat_act("recover_boat", {})
            if done:
                self.recovering = False
                return True
            reason = found.get("reason")
            if reason is None and self._rest():  # refusé par le moteur seul : état changé, joueur qui bouge
                return True
            if holds and str(reason).startswith("chest_") and self.openings < MAX_OPENINGS:
                return True  # preuve périmée, ou bateau déplacé : le coffre est relu une fois
            boat = self._boat()
            # Un coffre ne se relit que de la terre : un tel bateau n'est suivi à la nage qu'une fois cassé.
            apart = boat is None or boat.broken or not may_hold(boat)
            if follow and reason in FOLLOWED and apart and self._follow(boat):
                return True
        self.boat_left, self.recovering, self.boat_off = self._moored(), False, True
        return False

    def _chest_ready(self):
        """Ouvre, lit et referme le coffre du bateau, dans le même tour. Vrai seulement s'il est lu vide en entier.
        Sinon ``self.chest`` garde l'état lu et le motif : le bateau est laissé, le trajet continue."""
        offered, state = getattr(self.run.env, "boat_chest_offered", None), None
        code = "chest_not_offered" if not callable(offered) or not offered() else \
            None if self.wet is False else "not_ashore"
        while code is None:
            if self.openings >= MAX_OPENINGS:
                code = "chest_unread"
            elif self.run.time_left() < RECOVER_MARGIN + CHEST_SECONDS:
                code = "budget"
            else:
                self.openings += 1
                state, code = self._open_chest()
                if state == EMPTY or self.aboard:
                    break
        self.chest = {"state": state, "reason": code}
        return state == EMPTY and code is None and not self.aboard

    def _open_chest(self):
        """Une ouverture, puis la fermeture : ``(état lu, motif)``. Motif ``None`` : coffre vide, ou nouvel essai
        possible (case non lue, refus du moteur sans entrée). Le menu est refermé quelle que soit l'issue, sauf après un
        arrêt d'urgence ou une perte de focus : il est alors signalé, sans aucune entrée."""
        from .goals import _Stop  # import tardif : ``goals`` importe ce module

        try:
            done, found = self._boat_act("open_boat_chest", {})
        except (_Stop, Uncertain) as error:
            code = "stopped" if type(error).__name__ == "Stopped" else \
                getattr(error, "code", "") or getattr(error, "reason", "")
            self.cut = self.cut or (code if code in EMERGENCY else False)
            if self.cut:
                if self.pending or getattr(error, "status", "") == "uncertain":  # la touche est peut-être partie
                    self.menu_left_open = {"menu": "boat_chest", "reason": self.cut, "proven": False}
                raise
            try:
                self._leave_menu("boat_chest")
            except _Stop:
                if self.cut:
                    raise
                raise error from None  # le menu reste signalé (``menu_left_open``), le premier motif est gardé
            raise
        self._leave_menu("boat_chest")
        if not done:
            if found.get("reason") is None:
                self._rest()
            return None, found.get("reason")
        chest = found.get("chest")
        state = (chest.get("state") if isinstance(chest, dict) else None) or UNREAD
        return state, None if state in (EMPTY, UNREAD) else "chest_not_empty"

    def _leave_menu(self, menu):
        """Retour **prouvé** à la vue de jeu : ``close`` seulement si une lecture montre encore un menu, ``MAX_CLOSES``
        fois au plus, et jamais tant qu'un effet reste incertain. Sinon le but s'arrête et signale ce menu."""
        env, run, rest = self.run.env, self.run, False
        for attempt in range(MAX_CLOSES + 1):
            status = "blocked"
            try:
                wait = getattr(env, "wait", None)
                if rest and callable(wait):
                    wait(REST)
                rest = True
                if self.pending and not self._settle():
                    continue
                if run.read(env.observe).reading.screen == "jeu":
                    self.menu_left_open = None
                    return
                if attempt < MAX_CLOSES:
                    run.actions += 1
                    outcome = env.propose("close", {})
                    run.steps.append({"n": run.actions, "name": "close", "args": {}, "status": outcome.status,
                                      **({} if outcome.status == "confirmed" else {"reason": outcome.reason})})
                    self.cut = outcome.code if outcome.code in EMERGENCY else False
                    self.pending = outcome.status == "uncertain" and not self.cut
                    status = "uncertain" if outcome.status == "uncertain" else "blocked"
                    rest = outcome.status != "confirmed"
            except Uncertain as error:  # lecture perdue : nouvel essai ; arrêt ou focus perdu : plus aucune entrée
                code = "stopped" if type(error).__name__ == "Stopped" else getattr(error, "code", "")
                self.cut = code if code in EMERGENCY else False
            if self.cut:
                self.menu_left_open = {"menu": menu, "reason": self.cut}
                raise _stop(status, "effect_unverified" if status == "uncertain" else self.cut, step="close",
                            code=self.cut)
        self.menu_left_open = {"menu": menu, "reason": "close_unproven"}
        status, reason = ("uncertain", "effect_unverified") if self.pending else ("blocked", "unexpected_screen")
        raise _stop(status, reason, step="close", detail="Le menu ouvert par le trajet n'a pas pu être refermé.")

    def _rider_gone(self, rider):
        """Relit le passager depuis la terre (``check_rider``, aucune touche). Vrai seulement s'il est constaté absent ;
        ``self.rider`` garde ce qui en est su pour le compte rendu."""
        offered, state, lost = getattr(self.run.env, "rider_offered", None), "unverified", None
        if callable(offered) and offered():
            done, found = self._boat_act("check_rider", {})
            lost = found.get("lost")
            state = "aboard" if done else "lost" if lost else "unverified"
        self.rider = {"entity": rider.entity, "state": state, **({"last_seen": lost["last_seen"]} if lost else {})}
        return state == "lost"

    def _follow(self, boat):
        """Se rapproche du bateau qui a dérivé, ou de l'objet tombé à l'eau : entrer dans l'eau, puis nager."""
        reading = self._reading()
        if boat is None or reading.position is None:
            return False
        env, level, position = self.run.env, boat.at[1], tuple(reading.position)
        here = position[0], position[2]
        if math.dist(here, boat.near) > MAX_FOLLOW:
            return False
        if self.wet is False:
            x, z = math.floor(here[0]), math.floor(here[1])
            sides = [side for side in ((x + 1, z), (x - 1, z), (x, z + 1), (x, z - 1))
                     if swimmable(env.terrain, env.fluids, side, level)]
            if not sides or self.entered >= MAX_CROSSINGS:
                return False
            name, to = "enter_water", min(sides, key=lambda side: (math.dist(center(side), boat.near), side))
            self.entered += 1
        else:
            near = (0.0, 0.9) if boat.broken else (1.2, 2.4)  # à portée d'un coup, sans heurter la coque
            x, z = math.floor(boat.near[0]), math.floor(boat.near[1])
            cells = [(x + dx, z + dz) for dx in range(-3, 4) for dz in range(-3, 4)]
            cells = [cell for cell in cells if near[0] <= math.dist(center(cell), boat.near) <= near[1]
                     and math.dist(center(cell), here) > 0.9
                     and line_refusal(env.terrain, env.fluids, position, cell, level) is None]
            if not cells:
                return False
            name, to = "swim_segment", min(cells, key=lambda cell: (math.dist(center(cell), here), cell))
        outcome, swim = self._propose(name, {"to": list(to)})
        if outcome.status == "confirmed":
            return True
        if outcome.status == "uncertain" or self.cut or swim.get("reason") in SAFETY_REASONS:
            self._raise(name, outcome, swim, SAFETY_REASONS.get(swim.get("reason"), "drift"))
        return False

    # -- choix du pas --------------------------------------------------------------------------------------------------

    def next(self, position, block, *, search=False, **options):
        """Prochain pas de marche ``(nom, arrivée)`` vers ``block`` (options de ``route.next_move``), ou ``None`` si un
        regard ou un pas dans l'eau vient d'être fait : l'appelant relit alors au tour suivant. ``Uncertain`` sans
        trajet, comme ``next_move``."""
        env = self.run.env
        self.request = block, {**options, "search": search}
        fluids = getattr(env, "fluids", None)  # sans eau vue, le trajet reste celui de la marche seule
        near = (not self.wet and fluids is not None and getattr(env, "terrain", None) is not None
                and any(cell.kind == WATER for cell in fluids.cells.values()))
        held = ledge(env.terrain, fluids, position) if near else None
        if held is not None:  # retenu au bord : revenir au centre du bloc qui porte
            self.note(WALK)
            return "walk_segment", list(held)
        if not self.offered():
            try:
                move = next_move(walker_view(env.terrain, getattr(env, "fluids", None)), position, block, **options)
            except Uncertain as error:
                if not self._lava_known():
                    raise
                move = self._bridge(position, self._reading(), error)
            if move is not None:
                self.note(WALK)
            return move
        reading = self._reading()
        if self._seated(reading):  # le but commence dans le bateau de la session
            self.aboard, self.wet = True, False
            self.step()
            return None
        if self.locate(reading) is True:  # le but commence dans l'eau
            self.wet = True
            self.step()
            return None
        try:
            try:
                trip = self._plan(position)
            except OutOfTime:  # chercher à la nage ne laisserait plus le temps de revenir
                self.turned = True
                trip = self._plan(position)
            except Uncertain as error:  # aucun détour connu : passage de blocs sur la lave, s'il y en a une (LAV-02)
                return self._bridge(position, reading, error)
            if (trip.action[0] in ("enter_water", "place_boat", "board_boat")
                    and self._night_refuses(reading, trip.exit)):
                trip = self._plan(position, modes=(WALK,), boat=None)
        except Uncertain as error:
            if _interrupted(error):
                raise
            if self.no_board and not self.boat_off:  # autre place d'embarquement sans tronçon dégagé : sans le bateau
                self.boat_off = True
                return None
            if self._salvage(error):  # plus aucun trajet : le bateau posé est repris avant l'arrêt (C10)
                return None
            raise
        if self._give_boat_up(trip):  # C10 : autre place d'embarquement hors d'atteinte
            return None
        if self.builder.consider(trip, reading):  # C6 : fabriquer un bateau d'abord est estimé plus court
            return None
        name, to = trip.action
        if name in ("place_boat", "board_boat"):
            self._launch(name, to, trip.exit, position)
            return None
        if self.launches and self.boat_left is None and self._moored() is not None and BOAT not in trip.modes:
            self.recovering = True  # posé pour ce trajet, qui ne s'en sert plus : repris d'abord
            return None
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
        if self.walk_only:
            changes = {**changes, "modes": (WALK,), "boat": None, "guess": False}
        closed = {cell for cell, place in self.closed.items() if math.dist(place, position) < SAME_PLACE}
        if not changes.get("wet") and (self.looks >= MAX_LOOKS or not self._scan_offered()):
            changes.setdefault("guess", False)
        if "boat" not in changes and not changes.get("wet") and (fleet := self._fleet()) is not None:
            changes["boat"], changes["modes"] = fleet, (*changes.get("modes", MODES), BOAT)
        walks = getattr(env, "can_walk", None)
        if callable(walks) and not walks():  # aucun trajet ne compte sur une marche que la session n'exécute pas
            changes["modes"] = tuple(mode for mode in changes.get("modes", MODES) if mode != WALK)
        return plan_trip(env.terrain, env.fluids, position, block, entries=self.entries(), closed=closed,
                         avoid=self.avoid, barred=self.barred, explore=self._explore(), falls=self._fall_seconds(),
                         **{**options, **changes})

    def _fall_seconds(self):
        """Durée admise dans une chute d'eau, ou ``None`` : non offerte, ou déjà manquée par ce but."""
        ask = getattr(self.run.env, "fall_seconds", None)
        return None if self.falls_off or not callable(ask) else ask()

    def _rapids(self, name):
        offered = getattr(self.run.env, "rapids_offered", None)
        return bool(callable(offered) and offered(name))

    def _hard_water(self, reading):
        """Colonne de bulles autour du nageur : ``leave_pull`` d'une colonne connue pour aspirer, ``ride_bubbles`` d'une
        colonne connue pour remonter quand la tête est sous l'eau, ou ``None``. Seulement si le moteur l'offre."""
        env, position = self.run.env, reading.position
        if position is None or getattr(env, "fluids", None) is None:
            return None
        level = surface_level(env.terrain, env.fluids, position)
        if level is None:
            return None
        if self._rapids("leave_pull") and pulling_columns(env.terrain, env.fluids, body_columns(position), level):
            return "leave_pull"
        if (self._rapids("ride_bubbles") and eyes_under(env.fluids, position)
                and column_kind(env.terrain, env.fluids, column_of(position), level) == LIFTS):
            return "ride_bubbles"
        return None

    def _through_current(self, position, to):
        """Tronçon manqué par la dérive : ``cross_current`` vers la même arrivée, une fois, si ``rapids.plan_crossing``
        l'admet d'ici ; sinon la colonne est évitée et un autre passage est cherché."""
        env, to = self.run.env, tuple(to)
        level = None if position is None else surface_level(env.terrain, env.fluids, position)
        if level is None or to in self.currents or not self._rapids("cross_current"):
            return False
        self.currents.add(to)
        try:
            plan_crossing(env.terrain, env.fluids, position, to, level, self.entries())
        except Uncertain:
            return False
        outcome, swim = self._propose("cross_current", {"to": list(to)})
        if outcome.status != "confirmed":
            self._missed("cross_current", outcome, swim, to)
        return True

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
        if guard and fire_first(outcome):  # la mise au sec, elle, respire d'abord : jamais détournée
            raise OnFire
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

    def recentre(self, water, to):
        """Avant un trajet immergé vers ``to`` (D4, D5) : si l'élan de l'entrée a porté le joueur dans une colonne d'où
        il ne peut pas partir (``must_recentre``), un seul tronçon de nage le ramène en ``water``. Manqué sans danger,
        rien n'est supposé : le trajet jugera de sa place. Effet incertain, interruption ou sûreté : le but s'arrête."""
        from .breath_trip import must_recentre  # import tardif : seuls ces deux buts s'en servent

        env, position = self.run.env, self._position()
        if position is None or not must_recentre(env.terrain, env.fluids, water, to, position):
            return
        outcome, swim = self._propose("swim_segment", {"to": [water[0], water[2]]})
        if outcome.status == "uncertain" or self.cut or swim.get("reason") in SAFETY_REASONS:
            self._raise("swim_segment", outcome, swim, SAFETY_REASONS.get(swim.get("reason"), "drift"))

    def step(self):
        """Un pas dans l'eau ou en bateau ; faux si le joueur est à terre (le but mène)."""
        if self.builder.run is not None:  # fabrication en cours (C6) : le but ``craft`` mène jusqu'à sa fin
            self.builder.step()
            return True
        if self.aboard:
            self._sail()
            return True
        if self.passage is not None:
            if not self.bucket.wash(self.passage):  # seau : lave neutralisée et relue avant tout pas (C2)
                self._cross_lava()
            return True
        if self.recovering and self.wet is not None and self._recover():
            return True
        if self.wet is False:
            return False
        if self.wet is True:
            self.note(SWIM)
        reading = self._reading()
        position = None if reading.position is None else tuple(reading.position)
        name, to = "leave_water", None
        bubbles = self._hard_water(reading) if self.wet is True else None
        if bubbles is not None:
            outcome, swim = self._propose(bubbles, {})
            if outcome.status != "confirmed":
                self._missed(bubbles, outcome, swim)
            return True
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
            if (outcome.status != "confirmed" and outcome.status != "uncertain" and not self.cut
                    and swim.get("reason") in ("drift", "off_course") and self._rapids("cross_current")
                    and self._through_current(self._position(), to)):
                return True
            if outcome.status != "confirmed":
                self._missed(name, outcome, swim, None if position is None else column_ahead(position, center(to)))
            return True
        if name == "follow_fall":
            outcome, swim = self._propose(name, {"to": list(to)})
            if outcome.status != "confirmed":
                self.falls_off = True  # un autre passage : aucune seconde chute pour ce but
                self._missed(name, outcome, swim)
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
        self._boat_seen("reconcile", outcome)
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
                reading = env.observe().reading
                if self._still_seated(reading):  # toujours dans le bateau : il ne coule pas
                    self.aboard, self.wet = True, False
                    return False
                self.wet = self.locate(reading)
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
        if self.builder.run is not None:
            self.builder.run.reach_shore()
            return
        if self.wet is not False and not self.cut:
            self.until = self.run.env.now() + min(LEAVE_SLICE, max(self.run.time_left(), MIN_RESCUE))
            while self.save():
                pass


__all__ = ["Crossing", "MAX_CROSSINGS", "MAX_FAILURES", "MAX_LOOKS"]
