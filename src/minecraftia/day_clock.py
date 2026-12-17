"""Heure du jeu estimée et planification autour de la nuit (lot E8.4, simulation seulement).

``DayClock`` prolonge le compteur que le lecteur de phase (``screen_phase.read_phase``) dérive d'un réveil observé :
il garde une **base** (intervalle de ticks du jour) tant que les lectures suivantes la rendent plausible, et l'étend
par du temps de jeu **borné**. Principes :

- le jeu ne tourne jamais plus vite que 20 ticks par seconde : la borne haute d'un intervalle écoulé est toujours
  ``20 x durée`` ; la borne basse n'exige du temps de jeu que sur un intervalle **observé en continu** (deux vues de jeu
  à moins de ``CONTINUOUS_GAP`` s l'une de l'autre, moins 1 % de dérive nominale) ;
- une pause, une fenêtre sans premier plan, une lecture manquée ou un écart long élargissent l'intervalle au lieu de
  l'ignorer : de 0 à ``20 x durée`` ticks. Deux vues de pause consécutives ne comptent aucun tick **seulement** si
  ``pause_stops_time`` est vrai (monde solo : le jeu s'arrête sous le menu de pause) ; faux (serveur : le temps
  continue) elles comptent comme du jeu ; inconnu (par défaut), elles élargissent l'intervalle ;
- l'écran du lit abandonne la base (le sommeil fait sauter l'heure) ; un ciel observé en désaccord avec l'intervalle, ou
  un intervalle plus large que ``MAX_HALF_WIDTH`` ticks, l'abandonnent aussi. Sans base : **inconnu**, jamais deviné ;
- la météo n'est pas lue : sans elle, le début de la nuit est encadré par 12010 (pluie) et 12542 (temps clair), valeurs
  vanilla **à qualifier** en jeu. Un orage de jour n'est pas modélisé (la phase reste « jour »).

- la base peut être **gardée dans la mémoire du monde** (``attach``, ``store`` de ``memory.DayClockStore``) et reprise
  au démarrage suivant d'un processus : borne basse inchangée, borne haute augmentée de ``20 x`` le temps **mural**
  écoulé (le jeu a pu tourner, être en pause ou fermé) ; trop large, horloge murale reculée, autre mode ou
  enregistrement illisible : rien n'est repris et le motif le dit. Une base reprise (``origin`` ``restored``) est
  recoupée par le ciel comme les autres et remplacée par tout réveil observé ; elle ne dispense d'aucune observation
  exigée par une action.

- en **solo** (``pause_stops_time`` vrai), ``adopt_exact`` prend pour base l'heure exacte de ``level.dat`` lue pendant
  une pause (``origin`` ``level_dat``, marge de quelques ticks : voir ``ScreenControl.sync_day_from_save``). Elle est
  recoupée par le ciel et mémorisée comme les autres, et décide comme un réveil observé.

Sur serveur, le temps de jeu peut être modifié (commande, sommeil d'autres joueurs, lag) : aucune garantie, c'est
documenté dans ``docs/fabrication-cuisson.md``. Toutes les durées et marges sont des hypothèses de simulation.
"""

import math
import time
from dataclasses import dataclass

from .screen_observation import (
    DAY_END,
    DAY_LENGTH,
    SLEEP_END,
    SLEEP_START,
    TICKS_PER_SECOND,
    Interface,
    Quality,
    tick_margin,
)
from .state import Uncertain

SLEEP_START_CLEAR = SLEEP_START  # 12542 : début de la nuit où l'on peut dormir par temps clair (vanilla, à qualifier)
SLEEP_START_RAIN = 12010  # sous la pluie ou l'orage (vanilla, à qualifier)
SLEEP_LAST_CLEAR = 23459  # dernier tick où le lit est utilisable par temps clair (vanilla, à qualifier)
SLEEP_LAST_RAIN = 23991  # sous la pluie ou l'orage (vanilla, à qualifier)
DAY_START = 0  # le tick 0 (24000) est l'aube : le jour recommence
CONTINUOUS_GAP = 2.0  # s : au-delà, l'intervalle entre deux lectures n'est plus considéré comme observé en continu
MAX_HALF_WIDTH = 1200  # ticks (une minute) : au-delà, l'estimation est abandonnée
DRIFT = 0.01  # dérive nominale du jeu sous 20 TPS (hypothèse de simulation)
SAVE_INTERVAL = 30.0  # s (horloge murale) : au plus une écriture dans la mémoire par intervalle, sauf changement d'état
RUNNING = frozenset({Interface.WORLD, Interface.INVENTORY, Interface.CHEST, Interface.FURNACE, Interface.CRAFTING,
                     Interface.CHAT})


@dataclass(frozen=True)
class Span:
    """Durée en secondes avec bornes : ``min`` (cas le plus tôt, seule valeur sûre pour planifier), ``mid``, ``max``."""

    min: float
    mid: float
    max: float

    def to_dict(self):
        return {"min": round(self.min, 1), "mid": round(self.mid, 1), "max": round(self.max, 1)}


def _until(target, low, high):
    """(min, max) ticks avant que le tick du jour ``target`` soit atteint, le vrai tick étant dans [low, high]."""
    first = target + math.ceil((low - target) / DAY_LENGTH) * DAY_LENGTH
    if first <= high:
        return 0, first - low
    return first - high, first - low


def _inside(low, high, start, end):
    """Vrai si tout l'intervalle [low, high] (ticks absolus) tient dans [start, end] du jour."""
    base = math.floor(low / DAY_LENGTH) * DAY_LENGTH
    return start <= low - base and high - base <= end


def _intersects(low, high, start, end):
    base = math.floor(low / DAY_LENGTH) * DAY_LENGTH
    return any(base + shift + start <= high and low <= base + shift + end for shift in (-DAY_LENGTH, 0, DAY_LENGTH))


@dataclass(frozen=True)
class DayEstimate:
    """Heure estimée à l'instant ``at`` : intervalle ``[low, high]`` de ticks (absolus depuis le jour de la base, donc
    éventuellement au-delà de 24000), ou inconnue avec le motif."""

    known: bool
    reason: str
    at: float | None = None
    low: float | None = None
    high: float | None = None
    # ``wake`` : compteur d'un réveil observé ; ``restored`` : reprise de la mémoire du monde ; ``level_dat`` : heure
    # exacte lue dans ``level.dat`` pendant une pause en solo (``DayClock.adopt_exact``)
    origin: str = "wake"

    @property
    def tick(self):
        """Tick du jour estimé (0..23999), milieu de l'intervalle ; ``None`` si inconnu."""
        return int(((self.low + self.high) / 2) % DAY_LENGTH) if self.known else None

    @property
    def uncertainty_ticks(self):
        """Demi-largeur de l'intervalle, en ticks ; ``None`` si inconnu."""
        return int(math.ceil((self.high - self.low) / 2)) if self.known else None

    @staticmethod
    def _window(raining):
        """(début possible, début certain, fin possible, fin certaine) de la fenêtre de sommeil. Sans météo lue,
        « peut-être » englobe pluie et temps clair, « certain » ne retient que ce qui vaut dans les deux cas."""
        start_possible = SLEEP_START_RAIN if raining is not False else SLEEP_START_CLEAR
        start_certain = SLEEP_START_CLEAR if raining is not True else SLEEP_START_RAIN
        end_possible = SLEEP_LAST_RAIN if raining is not False else SLEEP_LAST_CLEAR
        end_certain = SLEEP_LAST_CLEAR if raining is not True else SLEEP_LAST_RAIN
        return start_possible, start_certain, end_possible, end_certain

    def night(self, raining=None):
        """``True`` : nuit certaine (sommeil possible) ; ``False`` : certainement pas la nuit ; ``None`` : peut-être, ou
        inconnu."""
        if not self.known:
            return None
        start_possible, start_certain, end_possible, end_certain = self._window(raining)
        if _inside(self.low, self.high, start_certain, end_certain):
            return True
        return None if _intersects(self.low, self.high, start_possible, end_possible) else False

    def seconds_to_night(self, raining=None):
        """Durée avant que le sommeil devienne possible (0 si peut-être déjà), ``None`` si inconnu. Le ``min`` sert à
        planifier."""
        if not self.known:
            return None
        start_possible, start_certain, end_possible, _ = self._window(raining)
        if self.night(raining) is True:
            return Span(0.0, 0.0, 0.0)
        nearest = 0 if _intersects(self.low, self.high, start_possible, end_possible) else _until(
            start_possible, self.low, self.high)[0]
        latest = _until(start_certain, self.low, self.high)[1]
        return Span(*(value / TICKS_PER_SECOND for value in (nearest, (nearest + latest) / 2, latest)))

    def seconds_to_day(self):
        """Durée avant l'aube (tick 24000), ``None`` si inconnu."""
        if not self.known:
            return None
        nearest, latest = _until(DAY_START, self.low, self.high)
        return Span(*(value / TICKS_PER_SECOND for value in (nearest, (nearest + latest) / 2, latest)))

    def to_dict(self, raining=None):
        if not self.known:
            return {"known": False, "reason": self.reason}
        night = self.night(raining)
        return {"known": True, "reason": self.reason, "origin": self.origin, "tick": self.tick,
                "uncertainty_ticks": self.uncertainty_ticks,
                "night": night, "seconds_to_night": self.seconds_to_night(raining).to_dict(),
                "seconds_to_day": self.seconds_to_day().to_dict(),
                "night_start_ticks": {"clear": SLEEP_START_CLEAR, "rain": SLEEP_START_RAIN},
                "weather": "inconnue" if raining is None else "pluie" if raining else "clair"}


@dataclass(frozen=True)
class TaskVerdict:
    """``fits`` : ``True`` seulement si la tâche finit avant la nuit **la plus tôt possible** ; ``False`` sinon ;
    ``None`` : heure inconnue, rien n'est deviné. ``spare_seconds`` : marge au début de nuit le plus tôt."""

    fits: bool | None
    reason: str
    spare_seconds: float | None = None

    def to_dict(self):
        return {"fits": self.fits, "reason": self.reason,
                "spare_seconds": None if self.spare_seconds is None else round(self.spare_seconds, 1)}


@dataclass(frozen=True)
class SleepAdvice:
    """``action`` : ``inconnu``, ``poursuivre``, ``observer_la_nuit``, ``dormir_maintenant`` ou ``dormir_a_la_nuit`` ;
    ``budget_seconds`` : durée de travail disponible avant la nuit la plus proche (marge déduite)."""

    action: str
    reason: str
    budget_seconds: float | None = None
    wait: Span | None = None

    def to_dict(self):
        return {"action": self.action, "reason": self.reason,
                "budget_seconds": None if self.budget_seconds is None else round(self.budget_seconds, 1),
                "wait_seconds": None if self.wait is None else self.wait.to_dict()}


def _check(seconds, margin):
    for value in (seconds, margin):
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise Uncertain("Durée et marge : nombres finis positifs ou nuls attendus (secondes).")


def finishes_before_night(estimate, seconds, *, margin=0.0, raining=None):
    """« Cette tâche de ``seconds`` secondes finira-t-elle avant la nuit ? » Conservateur : la nuit la plus tôt possible
    (pluie si la météo est inconnue) et la marge ``margin`` (s) sont retranchées ; l'incertitude de l'heure ne joue
    qu'en défaveur de la tâche."""
    _check(seconds, margin)
    if not estimate.known:
        return TaskVerdict(None, f"heure du jeu inconnue : {estimate.reason}")
    to_night = estimate.seconds_to_night(raining)
    spare = to_night.min - seconds - margin
    if estimate.night(raining) is True:
        return TaskVerdict(False, "la nuit est établie", spare)
    if to_night.min == 0:
        return TaskVerdict(False, "la nuit a peut-être commencé", spare)
    if spare < 0:
        return TaskVerdict(False, "la tâche déborderait sur la nuit la plus proche", spare)
    return TaskVerdict(True, "la tâche finit avant la nuit la plus proche", spare)


def sleep_advice(estimate, seconds, *, margin=0.0, raining=None):
    """« Faut-il dormir avant ? » : conseil pour une tâche de ``seconds`` secondes. Le sommeil lui-même exige la nuit
    **observée** (phase du lecteur) : ce conseil ne remplace aucune précondition de l'action ``sleep``."""
    verdict = finishes_before_night(estimate, seconds, margin=margin, raining=raining)
    if verdict.fits is None:
        return SleepAdvice("inconnu", verdict.reason)
    to_night = estimate.seconds_to_night(raining)
    budget = max(0.0, to_night.min - margin)
    if verdict.fits:
        return SleepAdvice("poursuivre", verdict.reason, budget)
    if estimate.night(raining) is True:
        return SleepAdvice("dormir_maintenant", "nuit établie : le sommeil est possible", 0.0)
    if to_night.min == 0:
        return SleepAdvice("observer_la_nuit", verdict.reason, 0.0, to_night)
    return SleepAdvice("dormir_a_la_nuit", verdict.reason, budget, to_night)


class DayClock:
    """Base de l'heure du jeu alimentée par les lectures de ``ScreenAdapter`` (``update``) ; ``estimate`` extrapole.

    ``pause_stops_time`` : ``True`` monde solo (le jeu s'arrête sous le menu de pause), ``False`` serveur (le temps
    continue), ``None`` inconnu (par défaut : la pause élargit l'intervalle)."""

    def __init__(self, *, pause_stops_time=None, max_half_width=MAX_HALF_WIDTH, continuous_gap=CONTINUOUS_GAP,
                 drift=DRIFT, store=None, wall=time.time, mono=None, save_interval=SAVE_INTERVAL):
        if (pause_stops_time not in (None, True, False) or type(max_half_width) not in (int, float)
                or max_half_width <= 0 or type(continuous_gap) not in (int, float) or continuous_gap <= 0
                or type(drift) not in (int, float) or not 0 <= drift < 0.5 or not callable(wall)
                or (mono is not None and not callable(mono))
                or type(save_interval) not in (int, float) or save_interval < 0
                or (store is not None and not all(hasattr(store, name) for name in ("load", "save", "clear")))):
            raise Uncertain("DayClock : paramètres invalides.")
        self.pause_stops_time, self.max_half_width = pause_stops_time, max_half_width
        self.continuous_gap, self.drift = continuous_gap, drift
        self.store, self.wall, self.mono, self.save_interval = store, wall, mono, save_interval
        self.store_error = None  # dernier échec d'écriture ou de lecture de la mémoire (la lecture de l'heure continue)
        self._restore_tried = store is None
        self._saved_key = self._saved_wall = None
        self.reset("aucun réveil observé")
        self._generic = True  # motif encore générique : le premier motif précis de la lecture le remplace

    @property
    def mode(self):
        return {True: "solo", False: "serveur", None: "inconnu"}[self.pause_stops_time]

    def attach(self, store):
        """Branche la mémoire du monde ; la reprise est tentée une fois, à la première lecture ou estimation."""
        if not all(hasattr(store, name) for name in ("load", "save", "clear")):
            raise Uncertain("DayClock : mémoire de l'heure invalide.")
        self.store, self._restore_tried = store, False
        self._saved_key = self._saved_wall = None

    def reset(self, reason):
        if getattr(self, "_low", None) is not None and self.store is not None:
            self._store_call(self.store.clear)  # la base est abandonnée : ne jamais la reprendre plus tard
        self._saved_key = self._saved_wall = None
        self._low = self._high = self._at = None
        self._state, self._session, self._reason = None, None, reason
        self._reset_now, self._generic = True, False
        self._origin = "wake"

    def _store_call(self, call, *args):
        try:
            result = call(*args)
        except Uncertain as error:
            self.store_error = str(error)
            return None
        self.store_error = None
        return result

    def _restore(self, now):
        """Reprise unique de la dernière estimation du même monde (``store``), élargie du temps mural écoulé. Sans
        enregistrement, rien ne change ; sinon la base est reprise ou le motif du refus devient celui de l'inconnu."""
        self._restore_tried = True
        record = self._store_call(self.store.load)
        if record is None:
            return

        def refuse(reason):
            self._reason, self._generic = reason, False

        try:
            low, high, seen = float(record["low"]), float(record["high"]), float(record["observed_unix"])
            mode = record.get("mode")
            if not all(math.isfinite(value) for value in (low, high, seen)) or high < low:
                raise ValueError
        except (KeyError, TypeError, ValueError, AttributeError):
            return refuse("heure de la mémoire du monde illisible : recaler sur un réveil")
        elapsed = self.wall() - seen
        if not math.isfinite(elapsed) or elapsed < 0:
            return refuse("horloge murale reculée depuis l'heure gardée en mémoire : recaler sur un réveil")
        if mode in ("solo", "serveur") and self.mode in ("solo", "serveur") and mode != self.mode:
            return refuse(f"heure de la mémoire gardée en mode {mode}, session en mode {self.mode} : recaler sur un "
                          "réveil")
        high += elapsed * TICKS_PER_SECOND
        if (high - low) / 2 > self.max_half_width:
            return refuse(f"heure de la mémoire trop ancienne ({int(elapsed)} s écoulées) : recaler sur un réveil")
        self._low, self._high, self._at = low, high, now
        self._state, self._origin = "unobserved", "restored"
        self._reason = f"heure reprise de la mémoire du monde, {int(elapsed)} s écoulées"
        self._generic = False

    def _persist(self, at):
        """Écrit l'estimation courante : au changement d'état (origine, mode, session) ou toutes les ``save_interval`` s
        murales. Un échec n'arrête pas la lecture (``store_error``)."""
        if self.store is None or not self.based:
            return
        wall = self.wall()
        key = (self._origin, self.mode, self._session)
        if (self._saved_key == key and self._saved_wall is not None
                and 0 <= wall - self._saved_wall < self.save_interval):
            return
        stamp = wall - (max(0.0, self.mono() - at) if self.mono is not None else 0.0)
        self._saved_key, self._saved_wall = key, wall
        self._store_call(self.store.save, {
            "low": self._low, "high": self._high, "observed_unix": stamp, "mode": self.mode,
            "origin": self._origin, "session_id": self._session})

    @property
    def based(self):
        return self._low is not None

    def interrupt(self):
        """Une lecture a échoué ou la garde a refusé (focus perdu, trame illisible) : l'état n'est plus observé."""
        self._state = "unobserved"

    @staticmethod
    def _reading_time(read):
        tick_field = read.observation.world.day_tick
        return tick_field.captured_at if tick_field.captured_at is not None else read.observation.captured_at

    reading_time = _reading_time  # instant que ``update`` retient pour une lecture (``adopt_exact(at=...)``)

    def update(self, read):
        """Intègre une lecture complète (``ScreenRead``). Ne lève rien et n'émet aucune entrée."""
        self._reset_now = False
        observation = read.observation
        if not self._restore_tried and not self.based:
            self._restore(self._reading_time(read))
        world = observation.world
        tick_field = world.day_tick
        at = self._reading_time(read)
        if self._session is not None and observation.session_id != self._session:
            self.reset("session d'observation différente")
        self._session = observation.session_id
        interface = observation.interface.value if observation.interface.ok else None
        window = observation.window
        blocked = any(problem.code in ("stale", "inconsistent") for problem in observation.problems)
        state = ("paused" if interface is Interface.PAUSE else
                 "running" if interface in RUNNING and window.foreground and not window.minimized and not blocked
                 else "bed" if interface is Interface.BED and not blocked else "unobserved")
        if self.based:
            if self._at is not None and at < self._at:
                self.reset("horloge des lectures non monotone")
            elif state == "bed":
                self.reset("écran du lit : le sommeil fait sauter l'heure du jeu")
            else:
                self._advance(at, state)
                if self._origin == "wake":
                    self._reason = "compteur extrapolé depuis le dernier réveil observé"
        if tick_field.ok and type(tick_field.value) is int:
            margin = tick_margin(tick_field.value)
            self._low, self._high = tick_field.value - margin, tick_field.value + margin
            self._reason, self._origin = "compteur depuis le dernier réveil observé", "wake"
        elif tick_field.quality is Quality.INCONSISTENT:
            self.reset(f"lecture incohérente : {tick_field.evidence}")
        elif not self.based and self._generic:
            self._reason = tick_field.evidence or "aucun réveil observé"
        if self.based:
            self._cross_check(read.memory.phase.visual if read.memory is not None else None)
        if self.based and (self._high - self._low) / 2 > self.max_half_width:
            self.reset("incertitude de l'heure trop grande : recaler sur un réveil")
        self._at, self._state = at, state
        self._persist(at)

    def adopt_exact(self, day_time, *, at, session_id, below, above,
                    reason="heure lue dans level.dat pendant une pause"):
        """Base **exacte** lue dans ``level.dat`` d'un monde solo pendant la pause (mesure 10.94), origine
        ``level_dat``. Exige ``pause_stops_time`` vrai (solo prouvé par la configuration) : le temps étant figé sous le
        menu de pause, la valeur vaut pour l'instant ``at`` (horloge des lectures, vue de pause **lue après** le
        fichier) avec les marges ``below`` et ``above`` (ticks) de l'imprécision d'instant de l'écriture. Rend la base
        adoptée ; ``Uncertain`` si le mode n'est pas solo ou si les valeurs sont invalides. La base repart de l'état
        « pause » : la sortie de pause élargit l'intervalle de ``0`` à ``20 x durée`` comme pour toute base."""
        if self.pause_stops_time is not True:
            raise Uncertain(f"Heure exacte refusée : le mode « {self.mode} » n'établit pas que la pause fige le temps "
                            "(solo prouvé exigé).")
        for value in (at, below, above):
            if type(value) not in (int, float) or not math.isfinite(value):
                raise Uncertain("Heure exacte : instant et marges numériques finis attendus.")
        if type(day_time) is not int or day_time < 0 or below < 0 or above < 0 or not session_id:
            raise Uncertain("Heure exacte : DayTime entier positif, marges positives et session attendus.")
        tick = day_time % DAY_LENGTH
        if (below + above) / 2 > self.max_half_width:
            raise Uncertain("Heure exacte : marge d'instant trop large, base refusée.")
        self._low, self._high = tick - below, tick + above
        self._at, self._state, self._session = at, "paused", session_id
        self._reason, self._origin = reason, "level_dat"
        self._generic = self._reset_now = False
        self._persist(at)
        return self.estimate(at)

    def _advance(self, at, state):
        dt = at - self._at
        if dt <= 0:
            return
        low, high = self._elapsed(dt, self._state, state)
        self._low, self._high = self._low + low, self._high + high

    def _elapsed(self, dt, before, after):
        """Ticks de jeu écoulés (min, max) sur un intervalle ``dt`` entre deux états lus."""
        top = dt * TICKS_PER_SECOND
        continuous = dt <= self.continuous_gap
        if before == after == "running" and continuous:
            return top * (1 - self.drift), top
        if before == after == "paused" and self.pause_stops_time is True:
            return 0.0, 0.0
        if before == after == "paused" and self.pause_stops_time is False and continuous:
            return top * (1 - self.drift), top
        return 0.0, top

    def _cross_check(self, visual):
        """Le ciel observé ne doit pas contredire l'intervalle : nuit visible en plein jour certain, ou jour visible en
        pleine nuit certaine. Contradiction : base abandonnée."""
        if visual == "nuit" and _inside(self._low, self._high, 0, DAY_END):
            self.reset("ciel de nuit en désaccord avec l'heure estimée")
        elif visual == "jour" and _inside(self._low, self._high, SLEEP_START, SLEEP_END):
            self.reset("ciel de jour en désaccord avec l'heure estimée")

    def estimate(self, now):
        """``DayEstimate`` à l'instant ``now`` (horloge des lectures). Passé la dernière lecture, le temps écoulé est
        compté comme non observé sauf s'il tient dans ``continuous_gap`` après une vue de jeu."""
        if not self._restore_tried and not self.based:
            self._restore(now)
        if not self.based:
            return DayEstimate(False, self._reason)
        dt = max(0.0, now - self._at)
        low, high = self._elapsed(dt, self._state, "running" if self._state == "running" else "unobserved")
        low, high = self._low + low, self._high + high
        if (high - low) / 2 > self.max_half_width:
            return DayEstimate(False, "incertitude de l'heure trop grande : recaler sur un réveil")
        return DayEstimate(True, self._reason, now, low, high, self._origin)


__all__ = ["CONTINUOUS_GAP", "DRIFT", "MAX_HALF_WIDTH", "SAVE_INTERVAL", "SLEEP_LAST_CLEAR", "SLEEP_LAST_RAIN",
           "SLEEP_START_CLEAR", "SLEEP_START_RAIN",
           "DayClock", "DayEstimate", "SleepAdvice", "Span", "TaskVerdict", "finishes_before_night", "sleep_advice"]
