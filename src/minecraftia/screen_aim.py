"""Regard par impulsions relatives et calibration du gain (lot E6.3, 3.4 et 4.3 de docs/execution-ecran.md).

Logique pure, sans Windows ni entrée réelle. Une rotation de caméra se fait en **un seul mouvement continu** de souris
relative (``decide_move``, ``plan_smooth_look`` : quelques sous-pas rapprochés sans lecture entre eux), calculé par le
gain de la calibration, **puis vérifié** par une seule relecture de l'orientation de F3 ; au plus
``AimLimits.max_corrections`` corrections courtes suivent si l'écart dépasse la tolérance, chacune relue. Si le gain
n'est encore qu'estimé et la rotation grande, un premier mouvement de mesure borné (``measure_degrees``) le remplace par
un gain mesuré. L'impulsion de 12 counts (``decide_look``, ``plan_pulse_look``) reste la capacité ``look`` du catalogue.

- le gain (degrés par count) est d'abord **estimé** depuis le fichier d'options (sensibilité, entrée brute, inversion
  verticale) par la formule du client ``(0,6 s + 0,2)^3 * 8 * 0,15`` (a qualifier), puis **mesuré** : variation F3
  divisée par les counts émis, médiane des derniers échantillons, rejet des valeurs aberrantes. La calibration
  distingue toujours la mesure de l'estimation (``GainSource``) et se sérialise (profil local ignoré, ``runtime``) ;
- F3 doit être lisible (ouvert, lacet et tangage valides, joueur immobile) avant **et** après : sinon le regard est
  refusé, jamais supposé ;
- la tolérance est explicite (``AimLimits.tolerance``) ; une rotation déjà dans la tolérance n'émet aucune entrée ;
- une rotation observée nulle après une entrée (entrée brute non reçue) rend l'effet ``ABSENT`` sans renvoi ; après
  ``undelivered_limit`` absences consécutives le regard est retiré pour ce profil (``raw_input_not_delivered``).

Le module n'importe jamais ``runtime/``.
"""

import hashlib
import math
import statistics
from dataclasses import dataclass, replace
from enum import StrEnum

from .engine import MAX_AGE
from .navigation import ANGLE_ERROR, POSITION_ERROR, angle_difference
from .screen_actions import Effect, EffectCheck, Next
from .screen_f3 import F3State
from .screen_input import DEFAULT_LIMITS, InputPlan, InputRefused, plan_pulse_look, plan_smooth_look
from .screen_observation import BLOCKING_PROBLEMS, Interface
from .screen_profile import ClientProfile, ProfileReason

SENSITIVITY_BASE = 0.6  # formule du client : (0,6 s + 0,2)^3 * 8 * 0,15 degrés par count
SENSITIVITY_OFFSET = 0.2
SENSITIVITY_SCALE = 8.0
DEGREES_PER_UNIT = 0.15
FORMAT_VERSION = 1


class GainSource(StrEnum):
    ESTIMATED = "estimated"  # formule du client, jamais crue
    MEASURED = "measured"  # médiane d'échantillons mesurés par F3


@dataclass(frozen=True)
class AimLimits:
    """Bornes réglables du regard ; toutes explicites."""

    tolerance: float = 0.5  # degrés : erreur finale admise par axe (F3 affiche 0,1 degré)
    max_impulses: int = 12  # impulsions au plus par demande
    max_turn: float = 35.0  # degrés : rotation excessive d'une seule impulsion (navigation.verify_motion)
    pitch_limit: float = 89.0  # degrés : butée verticale
    min_measure: float = 1.0  # degrés : rotation minimale pour mesurer un gain (quantification de F3)
    estimated_ratio: float = 2.5  # rapport admis entre rotation observée et prédite avec un gain estimé
    measured_ratio: float = 1.5  # id. avec un gain mesuré, et pour rejeter un échantillon
    max_samples: int = 8  # échantillons conservés par axe
    undelivered_limit: int = 2  # absences de rotation consécutives avant de retirer le regard
    max_age: float = MAX_AGE  # s : âge maximal de la lecture qui motive une impulsion
    max_corrections: int = 2  # corrections au plus après le mouvement unique (chacune relue par F3)
    max_move_degrees: float = 180.0  # degrés par axe d'un seul mouvement (chemin court du lacet, butée du tangage)
    measure_degrees: float = 10.0  # degrés : mouvement de mesure quand le gain n'est qu'estimé
    measure_above: float = 20.0  # degrés : rotation restante au-delà de laquelle le gain estimé est d'abord mesuré

    def __post_init__(self):
        numbers = (self.tolerance, self.max_turn, self.pitch_limit, self.min_measure, self.estimated_ratio,
                   self.measured_ratio, self.max_age, self.max_move_degrees, self.measure_degrees,
                   self.measure_above)
        if (not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in numbers)
                or type(self.max_impulses) is not int or self.max_impulses < 1
                or type(self.max_samples) is not int or self.max_samples < 1
                or type(self.undelivered_limit) is not int or self.undelivered_limit < 1
                or type(self.max_corrections) is not int or self.max_corrections < 0):
            raise InputRefused("invalid_limits", "Bornes du regard invalides.")
        if (self.tolerance < ANGLE_ERROR or self.pitch_limit > 90 or self.estimated_ratio < 1
                or self.measured_ratio < 1 or self.max_age > MAX_AGE or self.max_move_degrees > 360
                or self.measure_degrees > self.max_move_degrees):
            raise InputRefused("invalid_limits", "Bornes du regard incohérentes (tolérance, butée, rapports, âge).")


DEFAULT_AIM_LIMITS = AimLimits()


# ---------------------------------------------------------------------------------------------------
# Calibration
# ---------------------------------------------------------------------------------------------------

def _gain_number(value):
    return type(value) in (int, float) and math.isfinite(value) and value != 0


@dataclass(frozen=True)
class AxisGain:
    """Gain d'un axe, en degrés par count **signés** (droite = lacet croissant ; bas = tangage croissant, sauf
    inversion verticale). ``samples`` : derniers échantillons mesurés ; ``degrees_per_count`` en est la médiane."""

    degrees_per_count: float
    source: GainSource
    samples: tuple = ()

    def __post_init__(self):
        object.__setattr__(self, "samples", tuple(self.samples))
        if (not _gain_number(self.degrees_per_count) or not isinstance(self.source, GainSource)
                or not all(_gain_number(v) for v in self.samples)
                or (self.source is GainSource.MEASURED) != bool(self.samples)):
            raise InputRefused("invalid_calibration", "Gain d'axe invalide (mesure sans échantillon, ou l'inverse).")

    @property
    def counts_per_degree(self):
        return 1.0 / abs(self.degrees_per_count)

    def with_sample(self, sample, limits=DEFAULT_AIM_LIMITS):
        """``(gain, retenu)`` : échantillon mesuré (degrés par count signé) ajouté s'il est de même signe que le gain
        courant et dans le rapport admis ; sinon rejeté et gain inchangé (valeur aberrante)."""
        if not _gain_number(sample):
            return self, False
        ratio = sample / self.degrees_per_count
        bound = limits.estimated_ratio if self.source is GainSource.ESTIMATED else limits.measured_ratio
        if ratio <= 0 or not 1.0 / bound <= ratio <= bound:
            return self, False
        samples = (*self.samples, float(sample))[-limits.max_samples:]
        return AxisGain(float(statistics.median(samples)), GainSource.MEASURED, samples), True

    def to_dict(self):
        return {"degrees_per_count": self.degrees_per_count, "source": self.source.value,
                "samples": list(self.samples)}

    @classmethod
    def from_dict(cls, data):
        try:
            return cls(float(data["degrees_per_count"]), GainSource(data["source"]),
                       tuple(float(v) for v in data.get("samples", ())))
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise InputRefused("invalid_calibration", f"Gain d'axe illisible : {error}") from error


@dataclass(frozen=True)
class AimCalibration:
    """Calibration du regard pour un profil client (``key`` : sensibilité, entrée brute, inversion, version)."""

    key: str
    yaw: AxisGain
    pitch: AxisGain
    undelivered: int = 0  # impulsions consécutives sans aucune rotation observée

    def __post_init__(self):
        if (not isinstance(self.key, str) or not self.key or not isinstance(self.yaw, AxisGain)
                or not isinstance(self.pitch, AxisGain) or type(self.undelivered) is not int
                or self.undelivered < 0):
            raise InputRefused("invalid_calibration", "Calibration du regard invalide.")

    @property
    def source(self):
        """``measured`` seulement si les deux axes le sont, sinon ``estimated`` (un axe estimé reste une estimation)."""
        both = self.yaw.source is GainSource.MEASURED and self.pitch.source is GainSource.MEASURED
        return GainSource.MEASURED if both else GainSource.ESTIMATED

    def to_dict(self):
        return {"format": FORMAT_VERSION, "key": self.key, "yaw": self.yaw.to_dict(), "pitch": self.pitch.to_dict(),
                "undelivered": self.undelivered}

    @classmethod
    def from_dict(cls, data):
        try:
            if data["format"] != FORMAT_VERSION:
                raise InputRefused("invalid_calibration", "Format de calibration inconnu.")
            return cls(str(data["key"]), AxisGain.from_dict(data["yaw"]), AxisGain.from_dict(data["pitch"]),
                       int(data.get("undelivered", 0)))
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise InputRefused("invalid_calibration", f"Calibration illisible : {error}") from error


def _mouse_settings(profile):
    if (not isinstance(profile, ClientProfile) or not profile.mouse_sensitivity.ok or not profile.raw_mouse_input.ok
            or not profile.invert_y.ok):
        raise InputRefused("unknown_mouse_settings",
                           "Sensibilité, entrée brute ou inversion verticale inconnue : regard retiré (Q5).")
    return profile.mouse_sensitivity.value, profile.raw_mouse_input.value, profile.invert_y.value


def calibration_key(profile):
    """Empreinte des réglages dont dépend le gain : une autre valeur invalide toute calibration enregistrée."""
    sensitivity, raw, invert = _mouse_settings(profile)
    version = profile.version.value if profile.version.ok else "?"
    text = f"{sensitivity:.4f}|{bool(raw)}|{bool(invert)}|{version}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def estimated_degrees_per_count(sensitivity):
    """Degrés par count (valeur absolue) selon la formule du client pour ``mouseSensitivity`` normalisée 0..1."""
    if type(sensitivity) not in (int, float) or not math.isfinite(sensitivity) or not 0 <= sensitivity <= 1:
        raise InputRefused("unknown_mouse_settings", "Sensibilité hors de 0..1.")
    return (SENSITIVITY_BASE * sensitivity + SENSITIVITY_OFFSET) ** 3 * SENSITIVITY_SCALE * DEGREES_PER_UNIT


def estimate_calibration(profile):
    """Calibration **estimée** du profil (refuse si les réglages de souris sont inconnus)."""
    sensitivity, _, invert = _mouse_settings(profile)
    gain = estimated_degrees_per_count(sensitivity)
    return AimCalibration(calibration_key(profile), AxisGain(gain, GainSource.ESTIMATED),
                          AxisGain(-gain if invert else gain, GainSource.ESTIMATED))


def usable_calibration(profile, stored=None):
    """``stored`` si elle correspond au profil, sinon l'estimation (jamais une mesure d'un autre réglage)."""
    if isinstance(stored, AimCalibration) and stored.key == calibration_key(profile):
        return stored
    return estimate_calibration(profile)


# ---------------------------------------------------------------------------------------------------
# Lecture de l'orientation et décision
# ---------------------------------------------------------------------------------------------------

def _interface(observation):
    field = observation.interface
    return field.value if field.ok and field.value is not Interface.UNKNOWN else None


def f3_orientation(report):
    """``(lacet, tangage, position)`` lus par F3 sur ``report`` s'ils sont **tous** lisibles et le joueur immobile,
    sinon ``(None, motif)``. F3 doit être ouvert : jamais d'orientation tirée de la mémoire."""
    if report.f3.state is not F3State.OPEN:
        return None, "f3_closed" if report.f3.state is F3State.CLOSED else "f3_unreadable"
    world = report.observation.world
    if not (world.yaw.ok and world.pitch.ok and world.position.ok):
        return None, "f3_unreadable"
    if not (world.stationary.ok and world.stationary.value is True):
        return None, "not_stationary"
    return (float(world.yaw.value), float(world.pitch.value), tuple(float(v) for v in world.position.value)), None


@dataclass(frozen=True)
class LookExpectation:
    """Preuve attendue d'une impulsion : lecture postérieure à ``after_seq`` et à ``not_before``."""

    after_seq: int
    not_before: float  # monotonic : décision, puis fin de l'entrée (``after_look_input``)
    yaw: float
    pitch: float
    position: tuple
    dx: int
    dy: int
    yaw_gain: float  # degrés par count utilisés pour prédire la rotation
    pitch_gain: float
    yaw_source: GainSource
    pitch_source: GainSource
    max_turn: float | None = None  # degrés : rotation jugée excessive (``AimLimits.max_turn`` si absente)


@dataclass(frozen=True)
class LookDecision:
    act: bool
    reason: str
    detail: str
    plan: InputPlan | None = None
    expectation: LookExpectation | None = None
    dx: int = 0
    dy: int = 0
    remaining: tuple | None = None  # (lacet, tangage) restants avant l'impulsion, degrés


def _no(reason, detail, **extra):
    return LookDecision(False, str(reason), detail, **extra)


def wrap_yaw(yaw):
    return (yaw + 180.0) % 360.0 - 180.0


def _prepare(report, profile, calibration, target, now, limits):
    """Préambule commun aux décisions : ``(None, refus)`` sans entrée, ou ``((lacet, tangage, position, restant),
    None)`` si la rotation vers ``target`` reste à faire (``restant`` : degrés par axe, dont un hors tolérance)."""
    if (not hasattr(report, "observation") or not isinstance(profile, ClientProfile)
            or type(now) not in (int, float) or not math.isfinite(now) or not isinstance(calibration, AimCalibration)
            or not isinstance(target, tuple) or len(target) != 2
            or not all(type(v) in (int, float) and math.isfinite(v) for v in target)):
        return None, _no("invalid", "Lecture, profil, calibration ou cible invalide.")
    observation = report.observation
    reasons = [r for r in profile.reasons if r is not ProfileReason.UNKNOWN_FORMAT]
    if reasons:
        return None, _no("profile_blocking", "Profil bloquant : " + ", ".join(r.value for r in reasons))
    try:
        key = calibration_key(profile)
    except InputRefused as error:
        return None, _no(error.code, str(error))
    if profile.reduced_debug_info.ok and profile.reduced_debug_info.value is True:
        return None, _no("reduced_debug_info", "reducedDebugInfo : F3 ne donne pas l'orientation, regard refusé.")
    if calibration.key != key:
        return None, _no("calibration_mismatch", "Calibration d'un autre réglage de souris : la réestimer.")
    if calibration.undelivered >= limits.undelivered_limit:
        return None, _no("raw_input_not_delivered" if profile.raw_mouse_input.value else "input_not_delivered",
                         "Aucune rotation n'a suivi les dernières impulsions : regard retiré pour ce profil.")
    if observation.window.minimized:
        return None, _no("window_minimized", "La fenêtre de jeu est réduite : aucune entrée.")
    if any(p.code in BLOCKING_PROBLEMS for p in observation.problems):
        return None, _no("observation_blocked", "Observation périmée ou incohérente : aucune entrée.")
    if now - observation.captured_at > limits.max_age:
        return None, _no("stale", "Observation périmée : aucune entrée.")
    if _interface(observation) is not Interface.WORLD:
        return None, _no("interface_not_world", "La vue de jeu n'est pas lue avec certitude : aucun regard.")
    orientation, why = f3_orientation(report)
    if orientation is None:
        return None, _no(why, "F3 n'est pas lisible : la rotation ne pourrait pas être prouvée, aucun regard.")
    yaw, pitch, position = orientation
    want_yaw, want_pitch = wrap_yaw(float(target[0])), float(target[1])
    if abs(want_pitch) > limits.pitch_limit:
        return None, _no("pitch_limit", f"Tangage visé au-delà de {limits.pitch_limit:g} degrés.")
    if abs(pitch) > 90 or abs(yaw) > 180:
        return None, _no("f3_unreadable", "Orientation hors de ses bornes.")
    remaining = (angle_difference(want_yaw, yaw), want_pitch - pitch)
    if all(abs(delta) <= limits.tolerance for delta in remaining):
        return None, _no("within_tolerance", "Orientation déjà dans la tolérance : aucune entrée.", remaining=remaining)
    return (yaw, pitch, position, remaining), None


def decide_look(report, profile, calibration, target, *, now, limits=DEFAULT_AIM_LIMITS, input_limits=DEFAULT_LIMITS):
    """Une impulsion vers l'orientation absolue ``target = (lacet, tangage)`` en degrés, ou aucune entrée.

    Refus sans entrée : profil bloquant ou réglages de souris inconnus, F3 illisible (la preuve serait impossible),
    vue autre que le jeu, joueur en mouvement, calibration d'un autre profil, regard retiré pour entrée brute non
    reçue, butée verticale. Rotation déjà dans la tolérance : ``act`` faux, ``within_tolerance``, aucune entrée."""
    prepared, refusal = _prepare(report, profile, calibration, target, now, limits)
    if refusal is not None:
        return refusal
    yaw, pitch, position, remaining = prepared
    near = tuple(abs(delta) <= limits.tolerance for delta in remaining)
    cap = input_limits.look_max_counts
    dx = 0 if near[0] else max(-cap, min(cap, round(remaining[0] / calibration.yaw.degrees_per_count)))
    dy = 0 if near[1] else max(-cap, min(cap, round(remaining[1] / calibration.pitch.degrees_per_count)))
    if dx == 0 and dy == 0:
        return _no("below_resolution", "Rotation inférieure à un count de souris : aucune entrée.", remaining=remaining)
    plan = plan_pulse_look(dx, dy, profile=profile, limits=input_limits)
    expectation = LookExpectation(report.observation.seq, now, yaw, pitch, position, dx, dy,
                                  calibration.yaw.degrees_per_count, calibration.pitch.degrees_per_count,
                                  calibration.yaw.source, calibration.pitch.source)
    return LookDecision(True, "turn", f"Impulsion de {dx} et {dy} counts.", plan, expectation, dx, dy, remaining)


def decide_move(report, profile, calibration, target, *, now, limits=DEFAULT_AIM_LIMITS, input_limits=DEFAULT_LIMITS,
                measure=False):
    """**Un seul mouvement** continu vers l'orientation absolue ``target = (lacet, tangage)`` (« Regard en un
    mouvement »), calculé par le gain de la calibration ; mêmes refus sans entrée que ``decide_look``.

    ``measure`` vrai (premier mouvement seulement) : si le gain d'un axe n'est qu'estimé et sa rotation restante dépasse
    ``limits.measure_above``, cet axe ne tourne que de ``limits.measure_degrees`` (motif ``measure``) pour que le
    mouvement suivant se règle sur un gain mesuré. Amplitude au-delà de ``limits.max_move_degrees`` ou de
    ``input_limits.move_max_counts`` : refus ``move_too_large`` avant toute entrée. Le lacet prend le chemin court."""
    prepared, refusal = _prepare(report, profile, calibration, target, now, limits)
    if refusal is not None:
        return refusal
    yaw, pitch, position, remaining = prepared
    gains = (calibration.yaw, calibration.pitch)
    measuring, wanted = False, []
    for delta, gain in zip(remaining, gains, strict=True):
        if abs(delta) <= limits.tolerance:
            wanted.append(0.0)
        elif measure and gain.source is GainSource.ESTIMATED and abs(delta) > limits.measure_above:
            wanted.append(math.copysign(limits.measure_degrees, delta))
            measuring = True
        else:
            wanted.append(delta)
    if any(abs(delta) > limits.max_move_degrees for delta in wanted):
        return _no("move_too_large", f"Rotation au-delà de {limits.max_move_degrees:g} degrés en un mouvement.",
                   remaining=remaining)
    dx, dy = (round(delta / gain.degrees_per_count) if delta else 0 for delta, gain in zip(wanted, gains, strict=True))
    if dx == 0 and dy == 0:
        return _no("below_resolution", "Rotation inférieure à un count de souris : aucune entrée.", remaining=remaining)
    try:
        plan = plan_smooth_look(dx, dy, profile=profile, limits=input_limits)
    except InputRefused as error:
        return _no("move_too_large" if error.code == "look_too_large" else error.code, str(error), remaining=remaining)
    predicted = max(abs(dx * calibration.yaw.degrees_per_count), abs(dy * calibration.pitch.degrees_per_count))
    expectation = LookExpectation(report.observation.seq, now, yaw, pitch, position, dx, dy,
                                  calibration.yaw.degrees_per_count, calibration.pitch.degrees_per_count,
                                  calibration.yaw.source, calibration.pitch.source,
                                  max(limits.max_turn, predicted * limits.estimated_ratio))
    reason = "measure" if measuring else "turn"
    return LookDecision(True, reason, f"Mouvement de {dx} et {dy} counts ({len(plan.steps)} sous-pas).", plan,
                        expectation, dx, dy, remaining)


def mouse_prime(profile, *, input_limits=DEFAULT_LIMITS):
    """Plan d'amorce de la souris : un mouvement d'un count en lacet, sans preuve attendue. Après la fermeture d'un
    écran (inventaire, chat) ou au début d'une session, le client Minecraft peut ignorer ou fausser le premier
    mouvement relatif (constaté en direct, 10.103) ; l'amorce l'absorbe avant un regard prouvé."""
    return plan_smooth_look(1, 0, profile=profile, limits=input_limits)


def after_look_input(expectation, *, ended_at, settle=0.0):
    """Impulsion émise (même partiellement) : la preuve ne vaut que pour des trames postérieures à la fin."""
    if (not isinstance(expectation, LookExpectation) or type(ended_at) not in (int, float)
            or not math.isfinite(ended_at) or type(settle) not in (int, float) or settle < 0):
        raise InputRefused("invalid_check", "Impulsion : preuve ou instant invalide.")
    return replace(expectation, not_before=max(expectation.not_before, ended_at + settle))


# ---------------------------------------------------------------------------------------------------
# Vérification et mesure
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class LookCheck:
    """Verdict d'une impulsion sur une lecture distincte ; ``calibration`` est la calibration à retenir (mise à jour
    seulement si l'effet est attendu ; ``undelivered`` augmenté si aucune rotation n'a suivi)."""

    effect: Effect
    code: str
    detail: str
    next: Next
    calibration: AimCalibration
    yaw: float | None = None  # rotation observée (degrés)
    pitch: float | None = None
    measured: tuple = ()  # axes dont un échantillon de gain a été retenu : ("yaw",), ("pitch",) ou les deux

    def __post_init__(self):
        if not isinstance(self.effect, Effect) or not isinstance(self.next, Next) or not self.code:
            raise InputRefused("invalid_check", "Verdict de regard invalide.")

    @property
    def check(self):
        return EffectCheck(self.effect, self.code, self.detail, self.next)


def _axis_within(actual, counts, gain, source, limits):
    predicted = counts * gain
    if abs(actual - predicted) <= limits.tolerance:
        return True
    bound = limits.estimated_ratio if source is GainSource.ESTIMATED else limits.measured_ratio
    ratio = actual / predicted
    return ratio > 0 and 1.0 / bound <= ratio <= bound


def verify_look(expectation, report, calibration, profile, *, limits=DEFAULT_AIM_LIMITS):
    """Classe l'effet d'une impulsion sur une lecture **distincte** (postérieure à la décision et à la fin de
    l'entrée) : rotation dans le sens et l'ordre de grandeur prédits (attendu, gain mesuré), nulle (absent : jamais
    de renvoi, regard retiré après ``undelivered_limit`` absences), autre (ambigu, suspension). F3 illisible, vue
    autre que le jeu ou lecture non distincte : ambigu, relire."""
    observation = report.observation

    def verdict(effect, code, detail, nxt, cal=calibration, **extra):
        return LookCheck(effect, code, detail, nxt, cal, **extra)
    if not isinstance(expectation, LookExpectation) or not isinstance(calibration, AimCalibration):
        return verdict(Effect.AMBIGUOUS, "invalid", "Preuve ou calibration invalide.", Next.SUSPEND)
    if observation.seq <= expectation.after_seq or observation.captured_at <= expectation.not_before:
        return verdict(Effect.AMBIGUOUS, "not_distinct", "Aucune observation distincte de celle qui a motivé "
                       "l'impulsion.", Next.REREAD)
    if observation.window.minimized or any(p.code in BLOCKING_PROBLEMS for p in observation.problems):
        return verdict(Effect.AMBIGUOUS, "unreadable", "Lecture périmée, incohérente ou fenêtre réduite.", Next.REREAD)
    if _interface(observation) is not Interface.WORLD:
        return verdict(Effect.AMBIGUOUS, "interface_changed", "La vue de jeu n'est plus lue après l'impulsion.",
                       Next.REREAD)
    orientation, why = f3_orientation(report)
    if orientation is None:
        return verdict(Effect.AMBIGUOUS, why, "F3 n'est pas lisible : la rotation n'est pas prouvée, relire.",
                       Next.REREAD)
    yaw, pitch, position = orientation
    if math.dist(position, expectation.position) > POSITION_ERROR:
        return verdict(Effect.AMBIGUOUS, "moved", "La position a changé pendant le regard.", Next.SUSPEND)
    turned = (angle_difference(yaw, expectation.yaw), pitch - expectation.pitch)
    if expectation.dx:  # grand mouvement : le lacet lu est replié dans ±180, retenir le tour le plus proche du prédit
        predicted = expectation.dx * expectation.yaw_gain
        turned = (min((turned[0], turned[0] + 360.0, turned[0] - 360.0), key=lambda v: abs(v - predicted)), turned[1])
    kwargs = {"yaw": turned[0], "pitch": turned[1]}
    axes = (("yaw", expectation.dx, expectation.yaw_gain, expectation.yaw_source, turned[0]),
            ("pitch", expectation.dy, expectation.pitch_gain, expectation.pitch_source, turned[1]))
    moved = [axis for axis in axes if axis[1]]
    max_turn = limits.max_turn if expectation.max_turn is None else expectation.max_turn
    if any(abs(actual) > max_turn for *_, actual in axes):
        return verdict(Effect.AMBIGUOUS, "excessive_rotation", "Rotation excessive pour une seule impulsion.",
                       Next.SUSPEND, **kwargs)
    if all(abs(actual) <= ANGLE_ERROR for *_, actual in moved):
        raw = profile.raw_mouse_input.ok and profile.raw_mouse_input.value is True
        code = "raw_input_not_delivered" if raw else "no_rotation"
        failed = replace(calibration, undelivered=calibration.undelivered + 1)
        return verdict(Effect.ABSENT, code, "Aucune rotation après l'impulsion : ne pas renvoyer, relire.",
                       Next.REREAD, failed, **kwargs)
    for name, counts, gain, source, actual in axes:
        if not counts:
            if abs(actual) > ANGLE_ERROR:
                return verdict(Effect.AMBIGUOUS, "rotation_unexpected", f"Rotation sur l'axe {name} non demandé.",
                               Next.SUSPEND, **kwargs)
        elif not _axis_within(actual, counts, gain, source, limits):
            return verdict(Effect.AMBIGUOUS, "rotation_unexpected", f"Rotation de l'axe {name} hors du sens ou de "
                           "l'ordre de grandeur prédits.", Next.SUSPEND, **kwargs)
    updated, measured = replace(calibration, undelivered=0), []
    for name, counts, _gain, _source, actual in moved:
        if abs(actual) < limits.min_measure:
            continue
        gain, kept = getattr(updated, name).with_sample(actual / counts, limits)
        if kept:
            updated = replace(updated, **{name: gain})
            measured.append(name)
    return verdict(Effect.EXPECTED, "rotated", "Rotation observée dans le sens et l'ordre de grandeur prédits.",
                   Next.CONTINUE, updated, measured=tuple(measured), **kwargs)


__all__ = [
    "DEFAULT_AIM_LIMITS", "AimCalibration", "AimLimits", "AxisGain", "GainSource", "LookCheck", "LookDecision",
    "LookExpectation", "after_look_input", "calibration_key", "decide_look", "decide_move", "estimate_calibration",
    "estimated_degrees_per_count", "f3_orientation", "usable_calibration", "verify_look", "wrap_yaw",
]
