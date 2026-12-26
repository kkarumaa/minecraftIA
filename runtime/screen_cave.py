"""Grottes noyées au backend écran : ``swim_to_pocket`` (SUB-04, docs/eau-et-bateaux.md, tâche D3). Les décisions sont
dans ``minecraftia.cave``.

``ScreenCaver`` va d'un air prouvé à une poche d'air visée, au besoin par des poches intermédiaires. Il reprend de la
nage, de la plongée et des eaux difficiles la mise à la surface, les refus et les maintiens surveillés.

- L'immersion se compte depuis la dernière preuve d'air. À **chaque** lecture, le temps du retour entier doit encore
  tenir avant l'échéance ; sinon, et pour tout motif d'arrêt, demi-tour immédiat vers cet air.
- Une poche ne devient le nouvel air de départ que prouvée sur place (``AirProof``), air relu plein. Sous respiration
  aquatique, l'air lu ne prouve rien et la lecture réduite ne donne pas le fluide : le joueur ne part pas, et un effet
  apparu en route le fait revenir (``breathing_active``).
- Du départ au retour, chaque lecture est réduite à des bandes (``BandTracker``) : ni trame entière, ni étalonnage.
- Le retour n'a d'autre garde que la fenêtre, l'arrêt d'urgence et ses propres bornes : aucune autre issue n'existe.
- Arrêt d'urgence, focus perdu, envoi en échec : tout est relâché, **aucune** entrée ne suit, ``in_water`` le signale.
"""

import math
from dataclasses import replace
from functools import partial

from runtime.screen_effects import effect_sprites, look_icons
from runtime.screen_rapids import UNDER_DRIFT, ScreenRapids
from runtime.screen_swim import JUMP, run_swim

from minecraftia.air_watch import FULL_AIR, AirWatch
from minecraftia.cave import (
    DEFAULT_CAVE_LIMITS,
    FALSE_POCKET,
    PROVEN,
    AirProof,
    Guide,
    body_of,
    body_refusal,
    nearest_index,
    plan_cave,
    way_back,
    way_refusal,
)
from minecraftia.effects import CONDUIT_POWER, WATER_BREATHING
from minecraftia.engine import Stopped
from minecraftia.screen_input import plan_smooth_look
from minecraftia.screen_walk import heading
from minecraftia.state import FocusLost, Uncertain
from minecraftia.swim import HEAD_OUT, SwimRefused, center, column_of, flat, head_out

CAVE_CAPABILITIES = ("swim_to_pocket",)
LABEL = "swim_to_pocket"
HEAD_CLEAR = 0.1  # blocs au-dessus de l'affleurement pour que l'air lu dise quelque chose de la poche
HOLD_SECONDS = 55.0  # s : borne d'un maintien ; ``Guide.deadline`` finit bien avant
BREATHES = frozenset({WATER_BREATHING, CONDUIT_POWER})  # effets sous lesquels l'air ne baisse pas
BREATHING, UNREAD = "breathing_active", "breathing_unknown"
DETAILS = {
    BREATHING: "respiration aquatique active : l'air reste plein, une poche d'air ne peut pas être prouvée.",
    UNREAD: "icônes d'effet non lisibles : une respiration aquatique est peut-être active, et une poche d'air ne "
            "pourrait alors pas être prouvée."}


class IconReader:
    """Lecteur du nageur, suivi à chaque lecture des icônes d'effet de la vue de jeu (une bande). ``seen`` : l'un des
    effets ``BREATHES`` est montré, sa durée connue ou non ; ``None`` : icônes non lisibles ou sans lecteur (``look`` à
    ``None``), rien n'est su et l'effet est traité comme actif."""

    def __init__(self, inner, look):
        self.inner, self.look, self.seen = inner, look, None

    def read(self):
        self.seen = None
        reading = self.inner.read()
        if self.look is not None:
            try:
                self.seen = bool(self.look()[0] & BREATHES)
            except (Stopped, FocusLost):
                raise
            except Uncertain:
                self.seen = None
        return reading


class ScreenCaver(ScreenRapids):
    """Une demande de passage. ``band`` : ``BandTracker`` du lecteur, s'il en a un ; aucune trame entière n'est lue
    entre le départ d'un air prouvé et le retour à un air prouvé. ``look()`` : ``(effets vus, heure)``, comme
    ``screen_effects.look_icons``."""

    steady = None  # s d'air plein avant de descendre ; ``None`` : ``AirProof.STEADY``

    def __init__(self, *args, cave_limits=DEFAULT_CAVE_LIMITS, look=None, **options):
        super().__init__(*args, **options)
        self.reader = self.icons = IconReader(self.reader, look)
        self.cave_limits, self.band = cave_limits, None
        self.home = self.leg = self.turned_back = self.air = self.exit = None
        self.passed, self.barred = [], set()
        self.condemned = []  # cases déduites que cet aller met en cause (``_reject``)
        self.reached = 0  # indice de la case la plus loin atteinte à l'aller : le retour admet l'eau déduite jusque-là
        self.proof = self.below = self.found = None  # poche visée : examen, dernier air lu avant, verdict
        self.dropped = False  # baisse de l'air lue sous l'eau pendant ce passage

    @property
    def breathed(self):
        """Une hausse de l'air a été lue à la poche visée : le joueur y respire."""
        return self.proof is not None and self.proof.breathed

    def _effect(self):
        """Motif qui interdit de partir ou de continuer d'après les icônes, ou ``None`` : effet montré, ou inconnu."""
        return BREATHING if self.icons.seen else UNREAD if self.icons.seen is None else None

    def report(self):
        """Compte rendu de la nage, plus : poches prouvées, dernier air prouvé (``None`` si le retour a dû finir à une
        autre surface, ``exit``), motif du demi-tour, effet vu à la dernière lecture (``breathing``) et explication
        d'un motif de ``DETAILS`` (``detail``)."""
        return {**super().report(), "breathing": self.icons.seen, "detail": DETAILS.get(self.reason),
                "pockets": [list(water) for water in self.passed],
                "air": None if self.home is None else list(self.home), "turned_back": self.turned_back,
                "exit": None if self.exit is None else list(self.exit)}

    def _rise_after(self, cause):
        """Pendant un passage, la sortie de secours est le chemin de retour, jamais un saut sous le plafond."""
        if not self.own_rescue:
            super()._rise_after(cause)

    # -- demande -------------------------------------------------------------------------------------------------------

    def explore(self, to, hint=None):
        """Nage jusqu'à la poche ``to`` (case d'eau de surface). ``pocket`` seulement si son air est prouvé et relu
        plein ; sinon retour au dernier air prouvé, motif rendu."""
        self._begin(hint)
        x, z = column_of(self.last.position)
        here = x, self.level, z
        code = self._effect()
        if code is not None:
            raise SwimRefused(code, DETAILS[code])
        route = plan_cave(self.terrain, self.fluids, here, to, self.water.max_dive_seconds, self.cave_limits,
                          self.limits, allowed=self._allowed)
        self._sneak_ready()
        self.watching = False  # sous un plafond, un saut sans montée est normal : ``Guide`` juge l'avance
        for leg in route:
            why = self._passage(leg)
            if why != PROVEN:
                return self._done("stopped", why)
            self.passed.append(leg.goal)
        return self._done("pocket", PROVEN)

    def _allowed(self, cell):
        x, z = center((cell[0], cell[2]))
        return self.zone_ok((x, cell[1] + 0.1, z))

    # -- un passage ----------------------------------------------------------------------------------------------------

    def _passage(self, leg):
        """D'un air prouvé à la poche suivante. ``proven``, ou le motif : le joueur est alors revenu, ou n'est pas
        parti."""
        self.leg, self.drift, self.safety = leg, None, self._watch()
        ahead = next((cell for cell in leg.cells if column_of(cell) != column_of(leg.home)), None)
        why = self._start(lambda position, drift: self.last.yaw if ahead is None
                          else heading(flat(position), center(column_of(ahead))))
        if why is None and math.hypot(*self.drift) > UNDER_DRIFT:
            why = "drift"
        if why is None:
            why = self._prove_air(leg.home)
            if why == PROVEN:
                why, self.home = None, leg.home
        if why is None and self.band is not None and not self.band.pin():
            why = "unreadable"  # sans bande repérée, une lecture immergée demanderait un étalonnage
        if why is not None:
            return why
        began = self.last.at
        self.air, self.barred, self.reached, self.condemned = AirWatch(began), set(), 0, []
        self.proof = self.below = self.found = None
        self.dropped = False
        try:
            why = self._submerged(partial(self._cross, leg), self._return)
            if why != PROVEN and self.breathed:  # repartir l'air entamé serait pire que de rester là où il respire
                self.home, self.level = leg.goal, leg.goal[1]
            elif why != PROVEN:
                self.turned_back = why
                self._submerged(self._return, self._return)
        finally:
            self.fluids.reject(self.condemned)
            seconds = self.clock() - began
            self.dive_seconds = seconds if self.dive_seconds is None else max(self.dive_seconds, seconds)
            if self.band is not None and (why == PROVEN or self.breathed
                                          or self.head_out is True and self.home is not None):
                self.band.release()
        if why == PROVEN:
            self.home, self.level = leg.goal, leg.goal[1]
        return why

    def _cross(self, leg):
        """Aller surveillé, puis preuve de la poche."""
        safety = self._under_watch(self.last)
        guide = Guide(leg.cells, leg.goal, self.terrain, self.clock(), self.cave_limits, self.limits, afloat=True)
        why = self._drive(guide, partial(self._check, guide, safety))
        if why != HEAD_OUT:
            self._reject(guide, why)
            return why
        self.level = leg.goal[1]
        return self._prove_air(leg.goal, guide)

    def _reject(self, guide, why):
        """Aller interrompu là où l'eau n'était que déduite (D10) : les cases en cause ne le seront plus de la session,
        aucun autre trajet ne les réessaie. Les cases derrière le joueur, dont dépend le retour, ne sont pas touchées.

        - ``path_blocked`` : la case devant ;
        - ``off_path`` (poche d'air, courant) : celle où il est, et la prochaine qui n'est que déduite ;
        - ``damage`` (lave cachée) : celle où il est, et tout le reste du trajet."""
        if why not in ("path_blocked", "off_path", "damage"):
            return
        cells, index = guide.cells, nearest_index(guide.cells, self.last.position)
        first = index + 1 if why == "path_blocked" else max(index, 1)
        behind = body_of(cells[:first])
        parts = [[part for part in body_of((cell,)) if part in self.fluids.deduced and part not in behind]
                 for cell in cells[first:]]
        if why == "path_blocked":
            parts = parts[:1]
        elif why == "off_path":
            here = index + 1 - first  # 1 si le joueur est dans une case après le départ
            parts = parts[:here] + [found for found in parts[here:] if found][:1]
        self.condemned = [part for found in parts for part in found]  # écartées après le retour, qui peut en dépendre

    def _immersion(self, reading, now):
        """Met à jour le compte de l'immersion ; rend la lecture, air douteux retiré. Seuls comptent la surface de l'air
        de départ et la poche visée, tête sortie, **après** une hausse de l'air lu : jamais la seule position dans une
        poche non prouvée. Tant que l'œil ne fait qu'affleurer (``HEAD_CLEAR``), il replonge : l'air remonte puis
        rebaisse sans rien prouver, et l'examen recommence (vu en jeu, une vraie poche jugée fausse)."""
        self.found, goal = None, self.leg.goal
        clear = column_of(reading.position) == goal[::2] and head_out(reading.position, goal[1], HEAD_CLEAR)
        if not clear and self.proof is not None and not self.proof.breathed:
            self.proof = None
        if clear:
            if self.proof is None:
                self.proof = AirProof(reading.at, pocket=True, before=self.below, dropped=self.dropped)
            self.found = self.proof.step(reading)
            if self.proof.breathed:
                self.air.step(reading.at, True)
        elif self.leg.home[::2] == column_of(reading.position) and head_out(reading.position, self.leg.home[1]):
            self.air.step(reading.at, True)
        elif self.proof is None and reading.air is not None:  # sous l'eau ; le départ s'est fait à l'air lu plein
            self.dropped = self.dropped or reading.air < (FULL_AIR if self.below is None else self.below)
            self.below = reading.air
        return replace(reading, air=self.air.judge(reading.air, now))

    def _late(self, guide, position, now):
        """L'air restant ne couvre-t-il plus que le retour et sa marge ?"""
        return now + guide.back(position) > self.air.out_at + self.water.max_dive_seconds

    def _check(self, guide, safety, reading, now):
        """Gardes de l'aller : ``None``, ou le motif du demi-tour. Sous un plafond, aucune lecture douteuse n'est
        tolérée."""
        if not reading.usable:
            return "unreadable"
        why = self._effect()
        if why is not None:
            return why
        judged = self._immersion(reading, now)
        why = safety.step(judged, now)
        if why is None and judged.air is None:
            why = "air_unknown"
        if why is None and self.found == FALSE_POCKET:
            why = FALSE_POCKET
        if why is None and self._late(guide, reading.position, now):
            why = "dive_timeout"
        return why or self._way_refusal(guide, reading.position)

    def _way_refusal(self, guide, position):
        """Chemin de l'aller encore connu et praticable, joueur sur sa ligne : ``None``, ou le motif du demi-tour.
        L'eau déduite (D10) y vaut l'eau vue ; derrière le joueur, elle est parcourue."""
        if way_refusal(self.terrain, self.fluids, guide.behind(position), deduced=True) is not None:
            return "return_closed"
        why = way_refusal(self.terrain, self.fluids, guide.cells, deduced=True)
        if why is None and not guide.centering:
            why = ("off_path" if guide.offset(position) > self.cave_limits.corridor
                   else body_refusal(self.terrain, self.fluids, position, deduced=True))
        return why

    # -- retour --------------------------------------------------------------------------------------------------------

    def _return(self):
        """Ramène au dernier air prouvé par le chemin de l'aller, sinon par un autre chemin connu. Une avance manquée
        écarte la case en cause. Essais bornés ; ``head_out`` ou le motif du dernier."""
        why = "no_way_back"
        self.reached = max(self.reached, nearest_index(self.leg.cells, self.last.position))
        for _ in range(self.cave_limits.return_tries):
            way = way_back(self.terrain, self.fluids, self.leg, self.last.position, self.cave_limits,
                           barred=self.barred, reached=self.reached)
            if way is None:
                break
            cells, air = way
            guide = Guide(cells, air, self.terrain, self.clock(), self.cave_limits, self.limits)
            why = self._drive(guide, lambda reading, now: None)
            if why == HEAD_OUT:
                self.level, self.final, self.head_out = air[1], guide.monitor.final, True
                if air != self.leg.home:  # autre issue : sa surface est atteinte, son air n'est pas prouvé
                    self.home, self.exit = None, air
                return why
            self.barred.add(guide.ahead(self.last.position))
        return why

    # -- maintiens -----------------------------------------------------------------------------------------------------

    def _drive(self, guide, guard):
        """Suit ``guide`` ; ``guard(lecture, heure)`` rend ``None`` ou le motif de l'arrêt. Un maintien ne peut pas
        presser de nouvelle touche : dès qu'il en faut une, il finit et le suivant la prend."""
        state = {"why": None, "held": JUMP, "next": JUMP}

        def step(reading, now):
            state["why"] = guard(reading, now)
            if state["why"] is not None:
                return None
            keys = guide.step(reading, now)
            if keys is None:
                state["why"] = guide.done
                return None
            if guide.turn is not None:
                self._turn_by(guide.turn)
                guide.turned = self.clock()
            state["next"] = keys
            if keys <= state["held"]:
                state["held"] = keys
                return keys
            return None

        while state["why"] is None:
            state["held"] = state["next"]
            names = tuple(sorted(state["held"]))
            self._released(partial(self._hold, names, step, HOLD_SECONDS, LABEL))
        return state["why"]

    def _turn_by(self, yaw):
        """Un mouvement du regard, pendant un maintien."""
        counts = round(yaw / self.gain())
        if counts:
            move = plan_smooth_look(counts, 0, profile=self.profile, limits=self.look_limits)
            self.inputs.move_held(move, until=self.clock() + 1.0)

    def _prove_air(self, water, guide=None):
        """Saut tenu à la surface de ``water`` : ``proven`` une fois l'air prouvé et relu plein, sinon le motif.
        ``guide`` : trajet de l'aller, dont le retour reste gardé tant que le joueur n'est pas prouvé respirer."""
        limits, began = self.cave_limits, self.clock()
        safety = self._under_watch(self.last)
        own = AirProof(began, pocket=False, steady=self.steady) if guide is None else None
        state = {"why": None, "under": None}

        def judge(reading, now):
            if not reading.usable:
                return "unreadable"
            effect = self._effect()
            if effect is not None:  # avant l'air : sous cet effet, il ne prouve rien
                return effect
            seen = reading if guide is None else self._immersion(reading, now)
            breathes = guide is not None and self.proof is not None and self.proof.breathed
            why = safety.step(seen, now)
            if why is not None and not (why == "low_air" and breathes):
                return why
            if column_of(reading.position) != column_of(water) or not head_out(reading.position, water[1]):
                state["under"] = reading.at if state["under"] is None else state["under"]
                if reading.at - state["under"] > self.limits.head_under:
                    return "head_under"
            else:
                state["under"] = None
            found = self.found if own is None else own.step(reading)
            if found is not None:
                return found
            if guide is not None and not breathes and self._late(guide, reading.position, now):
                return "pocket_unproven"
            return "air_not_full" if now - began > limits.fill_seconds else None

        def step(reading, now):
            state["why"] = judge(reading, now)
            return JUMP if state["why"] is None else None

        self._released(partial(self._hold, ("jump",), step, limits.fill_seconds + 2.0, LABEL))
        if state["why"] == PROVEN:
            self.final, self.head_out = self.last, True
        return state["why"]


class BandTracker:
    """Suiveur de F3 d'un passage immergé : lectures **réduites** seulement. ``ScreenTracker`` oublie sa bande après une
    lecture inutilisable et s'étalonne de nouveau sur une trame entière. ``pin`` garde la bande repérée au départ : la
    lecture suivante la reprend, sans étalonnage. ``release`` : tête de nouveau à un air prouvé."""

    def __init__(self, tracker):
        self.tracker, self.pinned = tracker, None

    def pin(self):
        """Faux si aucune bande n'est repérée : il ne faut pas partir."""
        self.pinned = self.tracker.layout
        return self.pinned is not None

    def release(self):
        self.pinned = None

    def read(self):
        if self.pinned is not None:
            self.tracker.layout = self.pinned
        return self.tracker.read()


# -- raccordement à ``ScreenControl`` ---------------------------------------------------------------------------------

def look_breathing(control):
    """``look_icons``, ``Uncertain`` si l'une des icônes de ``BREATHES`` manque aux ressources : ne pas la voir ne
    dirait alors rien."""
    seen = look_icons(control)
    if not BREATHES <= effect_sprites(control).icons.keys():
        raise Uncertain("Icône d'un effet de respiration absente des ressources.")
    return seen


def run_cave(control, action, before):
    """Exécute ``swim_to_pocket`` par le circuit de la nage : refus, compte rendu et preuve communs."""
    to = tuple(math.floor(value) for value in action.target)

    def request(caver):
        reader = caver.icons.inner  # sous la relecture des icônes d'effet
        if getattr(reader, "tracker", None) is not None:
            caver.band = reader.tracker = BandTracker(reader.tracker)
        caver.explore(to, before.reading.position)

    run_swim(control, action, before,
             make=partial(ScreenCaver, water=control.water_settings, look=partial(look_breathing, control)),
             request=request)


__all__ = ["CAVE_CAPABILITIES", "BandTracker", "ScreenCaver", "run_cave"]
