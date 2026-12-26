"""Fiches d'actions du backend d'exécution par écran (lot E6.0, sections 3 et 8 de docs/execution-ecran.md).

Logique pure, sans Windows ni entrée réelle. Pour chaque action du premier lot, une fiche (``ActionSheet``) décrit
paramètres, préconditions observables, entrées, bornes, effet attendu, observation qui le prouve et réconciliation.
Les actions d'entretien de session (catégorie B : sortie de pause, ouverture de F3, stationnement du pointeur) sont
**internes** (N1) : elles n'entrent pas dans ``RULES``. Pour chacune, ``decide_*`` décide à partir d'une lecture
(``ScreenRead``) et produit le plan d'entrées et la preuve attendue, ``verify_*`` classe l'effet sur une lecture
distincte postérieure : attendu, absent ou ambigu, sans jamais proposer de renvoi automatique.

Règles de la section 8, appliquées ici :
- N2 : une seule tentative de sortie de pause par apparition (``MaintenanceState.pause``) ; une deuxième lecture de
  la pause n'ouvre pas de deuxième Échap ;
- N6 : F3 n'est jamais refermé (aucune fonction ne le fait) ; une tentative d'ouverture non résolue bloque toute
  autre touche F3 tant que F3 n'a pas été lu ouvert ;
- N1/N3/N7 : prise et pose de piles sont des primitives de qualification ; ni marche ni navigation dans ce lot.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from dataclasses import fields as dataclass_fields
from enum import StrEnum

import numpy as np

from .engine import (
    INTERNAL_RULES,
    MAX_AGE,
    RULES,
    UnidentifiedStack,
    anonymous_blockers,
    inventory_view,
    unidentified_message,
)
from .screen_f3 import F3Expectation, F3State, F3Verdict, verify_f3_opened
from .screen_f3 import decide_f3_open as f3_open_decision
from .screen_input import (
    DEFAULT_FIXED_KEYS,
    DEFAULT_LIMITS,
    FixedKeys,
    InputPlan,
    InputRefused,
    PlanScope,
    plan_click,
    plan_fixed_keytap,
    plan_hotbar_select,
    plan_keytap,
    plan_move_to,
    plan_pulse_look,
    plan_shift_click,
    plan_use_sneaking,
)
from .screen_layout import pixels_of
from .screen_menus import carried_zone, region_thumbnail, same_stack_rendering
from .screen_observation import (
    ANIMATED_PREFIX,
    BLOCKING_PROBLEMS,
    PLAYER_SLOTS,
    Interface,
    animated_token,
    unidentified_reason,
)
from .screen_policy import ScreenPolicy, menu_acceptance
from .screen_profile import ClientProfile, ProfileReason
from .screen_reader import ScreenRead
from .stack_sizes import stack_limit as qualified_stack_limit
from .state import Uncertain

PARK_TOLERANCE = 2  # px : écart admis entre le point de stationnement demandé et le curseur relu


class Effect(StrEnum):
    EXPECTED = "expected"  # l'effet attendu est prouvé par une observation distincte
    ABSENT = "absent"  # l'observation distincte montre l'état d'avant
    AMBIGUOUS = "ambiguous"  # ni l'un ni l'autre : illisible, non distincte, autre état


class Next(StrEnum):
    """Suite permise ; il n'existe volontairement aucune valeur « renvoyer » : jamais de répétition automatique."""

    CONTINUE = "continue"
    REREAD = "reread"  # relire sans rien envoyer (au-delà de la latence)
    SUSPEND = "suspend"  # suspendre les actions d'entretien et informer la manageuse


@dataclass(frozen=True)
class EffectCheck:
    effect: Effect
    code: str
    detail: str
    next: Next

    def __post_init__(self):
        if not isinstance(self.effect, Effect) or not isinstance(self.next, Next) or not self.code:
            raise InputRefused("invalid_check", "Verdict d'effet invalide.")


@dataclass(frozen=True)
class Expectation:
    """Preuve attendue d'une entrée d'entretien : lecture postérieure à ``after_seq`` et à ``not_before``."""

    action: str
    after_seq: int
    not_before: float  # monotonic : décision, puis fin de l'entrée (``after_input``)
    fingerprint: str | None = None  # stationnement : menu qui doit rester ouvert
    point: tuple | None = None  # stationnement : point visé (pixels client)
    before_xy: tuple | None = None  # stationnement : curseur avant l'entrée


@dataclass(frozen=True)
class MaintenanceState:
    """Tentatives d'entretien non résolues ; chaque nouvelle lecture les efface si le but est atteint ou quitté."""

    pause: Expectation | None = None  # tentative de sortie de pause de l'apparition en cours
    f3: Expectation | None = None  # tentative d'ouverture de F3 non confirmée


@dataclass(frozen=True)
class Decision:
    act: bool
    reason: str
    detail: str
    plan: InputPlan | None = None
    expectation: Expectation | None = None
    focus_first: bool = False  # N10 : donner le premier plan (aucune touche) avant la première entrée du plan
    state: MaintenanceState = MaintenanceState()  # état après lecture ; ``after_input`` y inscrit la tentative


def _interface(observation):
    field = observation.interface
    return field.value if field.ok and field.value is not Interface.UNKNOWN else None


def observe_state(state, report):
    """État d'entretien après une lecture : la sortie de pause est résolue dès qu'une autre interface est lue avec
    certitude ; l'ouverture de F3 dès qu'il est lu ouvert (ou réduit)."""
    observation = report.observation
    interface = _interface(observation)
    pause = state.pause if interface is None or interface is Interface.PAUSE else None
    f3 = None if report.f3.state in (F3State.OPEN, F3State.REDUCED) else state.f3
    return MaintenanceState(pause, f3)


def after_input(state, expectation, *, ended_at, settle=0.0):
    """État après une entrée d'entretien émise (même partiellement) : la tentative est consommée et la preuve ne
    vaut que pour des trames postérieures à ``ended_at + settle``."""
    if (not isinstance(expectation, Expectation) or type(ended_at) not in (int, float) or not math.isfinite(ended_at)
            or type(settle) not in (int, float) or settle < 0):
        raise InputRefused("invalid_check", "Tentative d'entretien : preuve ou instant invalide.")
    attempt = replace(expectation, not_before=max(expectation.not_before, ended_at + settle))
    if expectation.action == "pause_exit":
        return replace(state, pause=attempt)
    if expectation.action == "f3_open":
        return replace(state, f3=attempt)
    return state


def _refuse(reason, detail, state, **extra):
    return Decision(False, str(reason), detail, state=state, **extra)


def _gate(report, profile, now, max_age, state):
    """Préconditions communes aux actions d'entretien ; ``(état, refus ou None)``."""
    if (not hasattr(report, "observation") or not isinstance(profile, ClientProfile)
            or type(now) not in (int, float) or not math.isfinite(now)):
        return state, _refuse("invalid", "Lecture, profil ou instant invalide.", state)
    state = observe_state(state, report)
    observation = report.observation
    reasons = [r for r in profile.reasons if r is not ProfileReason.UNKNOWN_FORMAT]
    if reasons:
        return state, _refuse("profile_blocking", "Profil bloquant : " + ", ".join(r.value for r in reasons), state)
    if observation.window.minimized:
        return state, _refuse("window_minimized", "La fenêtre de jeu est réduite : aucune entrée.", state)
    if any(p.code in BLOCKING_PROBLEMS for p in observation.problems):
        return state, _refuse("observation_blocked", "Observation périmée ou incohérente : aucune entrée.", state)
    if now - observation.captured_at > max_age:
        return state, _refuse("stale", "Observation périmée : aucune entrée.", state)
    return state, None


# ---------------------------------------------------------------------------------------------------
# Plans des actions
# ---------------------------------------------------------------------------------------------------

def plan_pause_exit(fixed=DEFAULT_FIXED_KEYS, *, limits=DEFAULT_LIMITS):
    """Échap, une seule impulsion (touche fixe, jamais un raccourci d'``options.txt``)."""
    return plan_fixed_keytap(fixed.code("escape"), label="pause_exit", limits=limits)


def plan_f3_open(fixed=DEFAULT_FIXED_KEYS, *, limits=DEFAULT_LIMITS):
    """F3, une seule impulsion. Il n'existe pas de plan de fermeture : F3 reste ouvert (N6)."""
    return plan_fixed_keytap(fixed.code("debug"), label="f3_open", limits=limits)


def plan_park(point, size, *, limits=DEFAULT_LIMITS):
    """Un déplacement absolu du curseur vers le point de stationnement, sans touche ni bouton."""
    return plan_move_to(point, size, label="park", limits=limits)


def plan_open(profile, *, limits=DEFAULT_LIMITS):
    """Impulsion du raccourci « utiliser » du profil (``key.use``), jamais le bouton gauche."""
    return replace(plan_keytap(profile, "key.use", limits=limits), label="open")


def plan_sleep(profile, *, limits=DEFAULT_LIMITS):
    """Même impulsion que ``open`` : le raccourci « utiliser » (``key.use``) du profil, une fois, sur le lit visé."""
    return replace(plan_keytap(profile, "key.use", limits=limits), label="sleep")


def plan_place_block(profile, *, sneak=False, limits=DEFAULT_LIMITS):
    """Pose d'un bloc (docs/monde-poser.md) : une impulsion du raccourci « utiliser » (``key.use``) du profil, jamais le
    bouton gauche ; la face visée est préparée et prouvée par ``block_place.place_block`` avant cette impulsion.
    ``sneak`` (appui interactif, QP2) : la touche ``key.sneak`` du profil est maintenue pendant l'impulsion."""
    if sneak:
        return plan_use_sneaking(profile, label="place_block", limits=limits)
    return replace(plan_keytap(profile, "key.use", limits=limits), label="place_block")


def plan_close(profile=None, fixed=DEFAULT_FIXED_KEYS, *, via="escape", limits=DEFAULT_LIMITS):
    """Fermeture d'une interface : Échap (par défaut, sans dépendance au clavier) ou ``key.inventory`` du profil."""
    if via == "escape":
        return plan_fixed_keytap(fixed.code("escape"), label="close", limits=limits)
    if via == "inventory":
        return replace(plan_keytap(profile, "key.inventory", limits=limits), label="close")
    raise InputRefused("invalid_plan", "Fermeture : « escape » ou « inventory » attendu.")


def plan_open_inventory(profile, *, limits=DEFAULT_LIMITS):
    """Impulsion du raccourci d'inventaire (``key.inventory``) du profil : ouverture du menu d'inventaire du joueur par
    la capacité interne ``hold_item`` (jamais une touche supposée)."""
    return replace(plan_keytap(profile, "key.inventory", limits=limits), label="open_inventory")


def plan_pickup_stack(permission, *, limits=DEFAULT_LIMITS):
    return replace(plan_click(permission, limits=limits), label="pickup_stack")


def plan_place_stack(permission, *, limits=DEFAULT_LIMITS):
    return replace(plan_click(permission, limits=limits), label="place_stack")


def plan_transfer(permission, fixed=DEFAULT_FIXED_KEYS, *, limits=DEFAULT_LIMITS):
    return replace(plan_shift_click(permission, fixed, limits=limits), label="transfer_exact")


def plan_for(name, *, profile=None, fixed=DEFAULT_FIXED_KEYS, limits=DEFAULT_LIMITS, **params):
    """Plan d'entrées d'une action du premier lot, par son nom. Paramètres : ``dx``/``dy`` (look), ``point`` et
    ``size`` (park), ``permission`` (prises, poses, transfert), ``via`` (close). Refuse les actions hors lot."""
    if name == "pause_exit":
        return plan_pause_exit(fixed, limits=limits)
    if name == "f3_open":
        return plan_f3_open(fixed, limits=limits)
    if name == "park":
        return plan_park(params.get("point"), params.get("size"), limits=limits)
    if name == "look":
        return plan_pulse_look(params.get("dx"), params.get("dy"), profile=profile, limits=limits)
    if name == "open":
        return plan_open(profile, limits=limits)
    if name == "sleep":
        return plan_sleep(profile, limits=limits)
    if name == "place_block":
        return plan_place_block(profile, sneak=params.get("sneak", False), limits=limits)
    if name == "close":
        return plan_close(profile, fixed, via=params.get("via", "escape"), limits=limits)
    if name == "pickup_stack":
        return plan_pickup_stack(params.get("permission"), limits=limits)
    if name == "place_stack":
        return plan_place_stack(params.get("permission"), limits=limits)
    if name == "transfer_exact":
        return plan_transfer(params.get("permission"), fixed, limits=limits)
    if name == "select_hotbar":
        return plan_hotbar_select(profile, params.get("slot"), limits=limits)
    if name == "open_inventory":
        return plan_open_inventory(profile, limits=limits)
    raise InputRefused("unknown_action", f"Action hors du premier lot : {name}.")


def make_planner(profile, *, fixed=DEFAULT_FIXED_KEYS, limits=DEFAULT_LIMITS, close_via="escape"):
    """Planificateur de ``ScreenControl`` (``(action, observation) -> InputPlan``) pour les actions du moteur dont le
    plan d'entrées est fixé par le profil du client : ``open`` et ``sleep`` (``key.use``), ``close`` (Échap par défaut,
    ou ``key.inventory``) et ``look`` (impulsion). ``profile`` est le profil lui-même ou un appel qui le rend (le
    profil change si la fenêtre est redimensionnée). Toute autre action est refusée avant toute entrée : prise et
    pose de piles passent par ``ScreenControl.click_slot`` (garde du clic), jamais par ``Engine.propose`` (N3)."""
    def planner(action, _before=None):
        name = getattr(action, "label", None)
        current = profile() if callable(profile) else profile
        if name == "look":
            dx, dy = action.delta
            return plan_for("look", profile=current, fixed=fixed, limits=limits, dx=dx, dy=dy)
        if name == "place_block":  # ``keys`` : touches à maintenir pendant l'impulsion (Sneak : appui interactif)
            return plan_for(name, profile=current, fixed=fixed, limits=limits, sneak="key.sneak" in action.keys)
        if name in ("open", "close", "sleep"):
            return plan_for(name, profile=current, fixed=fixed, limits=limits, via=close_via)
        if name == "select_hotbar":
            return plan_for(name, profile=current, fixed=fixed, limits=limits, slot=action.quantity)
        if name == "open_inventory":
            return plan_for(name, profile=current, fixed=fixed, limits=limits)
        raise InputRefused("unknown_action", f"Aucun plan d'entrées du planificateur pour {name}.")
    return planner


# ---------------------------------------------------------------------------------------------------
# Sortie de l'écran de pause (3.1)
# ---------------------------------------------------------------------------------------------------

def decide_pause_exit(report, profile, state=MaintenanceState(), *, now, fixed=DEFAULT_FIXED_KEYS,
                      limits=DEFAULT_LIMITS, max_age=MAX_AGE):
    """Échap seulement si l'écran de pause est lu avec certitude, profil non bloquant, fenêtre non réduite, et si
    aucune tentative n'a déjà été faite pour cette apparition (N2) : une deuxième trame de pause ne rouvre pas de
    deuxième Échap. Une fenêtre qui n'est pas au premier plan demande ``focus_first`` (N10)."""
    state, refusal = _gate(report, profile, now, max_age, state)
    if refusal is not None:
        return refusal
    observation = report.observation
    interface = _interface(observation)
    if interface is not Interface.PAUSE:
        reason = "interface_not_pause" if interface is not None else "interface_uncertain"
        return _refuse(reason, "L'écran de pause n'est pas lu avec certitude : aucune touche.", state)
    if state.pause is not None:
        return _refuse("already_attempted", "Une sortie de pause a déjà été tentée pour cette apparition : relire.",
                       state)
    try:
        plan = plan_pause_exit(fixed, limits=limits)
    except InputRefused as error:
        return _refuse(error.code, str(error), state)
    expectation = Expectation("pause_exit", observation.seq, now)
    return Decision(True, "pause_visible", "Écran de pause lu : une tentative d'Échap.", plan, expectation,
                    focus_first=not observation.window.foreground, state=state)


def verify_pause_exit(expectation, report):
    """Effet de l'Échap sur une lecture distincte : la vue de jeu est revenue (attendu), la pause persiste (absent,
    sans renvoi : attendre la latence puis relire), autre chose (ambigu)."""
    observation = report.observation
    distinct = _distinct(expectation, observation)
    if distinct is not None:
        return distinct
    if observation.window.minimized:
        return EffectCheck(Effect.AMBIGUOUS, "window_minimized", "Fenêtre réduite : effet illisible.", Next.REREAD)
    if any(p.code in BLOCKING_PROBLEMS for p in observation.problems):
        return EffectCheck(Effect.AMBIGUOUS, "unreadable", "Lecture périmée ou incohérente.", Next.REREAD)
    interface = _interface(observation)
    if interface is Interface.WORLD:
        captured = not report.cursor.showing
        return EffectCheck(Effect.EXPECTED, "world_view",
                           "Vue de jeu sur une trame postérieure" + ("" if captured else " (curseur encore visible)"),
                           Next.CONTINUE)
    if interface is Interface.PAUSE:
        return EffectCheck(Effect.ABSENT, "pause_persists",
                           "La pause est toujours lue : ne pas renvoyer Échap, relire au-delà de la latence.",
                           Next.REREAD)
    if interface is None:
        return EffectCheck(Effect.AMBIGUOUS, "interface_uncertain", "Interface non établie après la touche.",
                           Next.REREAD)
    return EffectCheck(Effect.AMBIGUOUS, "unexpected_interface", "Une autre interface que la vue de jeu est lue.",
                       Next.SUSPEND)


# ---------------------------------------------------------------------------------------------------
# Ouverture de F3 (3.2) : jamais de fermeture
# ---------------------------------------------------------------------------------------------------

def decide_f3_open(report, profile, state=MaintenanceState(), *, now, fixed=DEFAULT_FIXED_KEYS,
                   limits=DEFAULT_LIMITS, max_age=MAX_AGE):
    """Une touche F3 seulement si F3 est fermé de façon certaine (``screen_f3.decide_f3_open``) et si aucune
    tentative précédente n'est restée sans confirmation : F3 est une bascule, un second appui pourrait le refermer."""
    state, refusal = _gate(report, profile, now, max_age, state)
    if refusal is not None:
        return refusal
    observation = report.observation
    if state.f3 is not None:
        return _refuse("already_attempted", "Une ouverture de F3 est déjà tentée et non confirmée : relire.", state)
    try:
        code = fixed.code("debug")
        plan = plan_f3_open(fixed, limits=limits)
    except InputRefused as error:
        return _refuse("unknown_key", str(error), state)
    decision = f3_open_decision(report.f3, profile, seq=observation.seq, captured_at=observation.captured_at,
                              now=now, max_age=max_age, interface=observation.interface, key_code=code)
    if not decision.press:
        return _refuse(decision.reason.value, decision.detail, state)
    return Decision(True, decision.reason.value, decision.detail, plan, Expectation("f3_open", observation.seq, now),
                    focus_first=not observation.window.foreground, state=state)


def verify_f3_open(expectation, report):
    """Effet de la touche F3 sur une lecture distincte. Absent : F3 est toujours fermé, ne pas réappuyer."""
    observation = report.observation
    check = verify_f3_opened(F3Expectation(expectation.after_seq, expectation.not_before), report.f3,
                             seq=observation.seq, captured_at=observation.captured_at)
    if check.verdict is F3Verdict.NOT_DISTINCT:
        return EffectCheck(Effect.AMBIGUOUS, "not_distinct", check.detail, Next.REREAD)
    if observation.window.minimized or _interface(observation) is not Interface.WORLD:
        return EffectCheck(Effect.AMBIGUOUS, "interface_changed",
                           "La vue de jeu n'est plus établie après la touche : ne pas retoucher F3.", Next.REREAD)
    if check.verdict is F3Verdict.CONFIRMED:
        return EffectCheck(Effect.EXPECTED, "f3_open", check.detail, Next.CONTINUE)
    if check.verdict is F3Verdict.NOT_VISIBLE:
        return EffectCheck(Effect.ABSENT, "f3_still_closed", check.detail + " : ne pas réappuyer, relire.",
                           Next.REREAD)
    return EffectCheck(Effect.AMBIGUOUS, "f3_state_uncertain", check.detail + " : ne pas retoucher F3.", Next.REREAD)


# ---------------------------------------------------------------------------------------------------
# Stationnement du pointeur (3.3)
# ---------------------------------------------------------------------------------------------------

def decide_park(report, profile, policy, state=MaintenanceState(), *, now, during_click=False,
                limits=DEFAULT_LIMITS, max_age=MAX_AGE):
    """Un déplacement du curseur vers ``report.parking_point`` si des cases dépendent du curseur, dans un menu de
    coffre accepté. Jamais pendant un clic (``auto_park``), jamais de bouton : une pile portée reste attachée."""
    state, refusal = _gate(report, profile, now, max_age, state)
    if refusal is not None:
        return refusal
    if not isinstance(policy, ScreenPolicy):
        return _refuse("invalid", "Politique d'écran invalide.", state)
    if during_click:
        return _refuse("during_click", "Aucun stationnement pendant un clic : le curseur doit rester sur la case.",
                       state)
    observation = report.observation
    menu = observation.menu
    if _interface(observation) is not Interface.CHEST or menu is None:
        return _refuse("interface_not_menu", "Aucun menu de coffre lu : rien à garer.", state)
    accepted, motif = menu_acceptance(menu, profile, policy)
    if not accepted:
        return _refuse("menu_not_accepted", f"Menu non accepté ({motif}) : aucune entrée.", state)
    if not report.needs_parking or report.parking_point is None:
        return _refuse("not_needed", "Aucune case ne dépend du curseur : pas de stationnement.", state)
    point = tuple(report.parking_point)
    try:
        plan = plan_park(point, observation.window.size, limits=limits)
    except InputRefused as error:
        return _refuse(error.code, str(error), state)
    cursor = report.cursor.client_xy
    expectation = Expectation("park", observation.seq, now, fingerprint=menu.fingerprint, point=point,
                              before_xy=None if cursor is None else tuple(cursor))
    return Decision(True, "cursor_over_cells", "Cases inconnues sous le curseur : un déplacement vers le point "
                                              "de stationnement.", plan, expectation,
                    focus_first=not observation.window.foreground, state=state)


def _near(first, second):
    return (first is not None and second is not None
            and max(abs(first[0] - second[0]), abs(first[1] - second[1])) <= PARK_TOLERANCE)


def verify_parked(expectation, report, interface=Interface.CHEST):
    """Effet du stationnement : cases lisibles (``cursor_not_parked`` absent), curseur lu sur le point visé, même
    menu. Aucun effet sur le monde : toute issue non attendue conduit à relire."""
    observation = report.observation
    distinct = _distinct(expectation, observation)
    if distinct is not None:
        return distinct
    if any(p.code in BLOCKING_PROBLEMS for p in observation.problems) or observation.window.minimized:
        return EffectCheck(Effect.AMBIGUOUS, "unreadable", "Lecture périmée, incohérente ou fenêtre réduite.",
                           Next.REREAD)
    menu = observation.menu
    if _interface(observation) is not interface or menu is None or menu.fingerprint != expectation.fingerprint:
        return EffectCheck(Effect.AMBIGUOUS, "menu_changed", "Le menu lu avant le déplacement n'est plus celui-ci.",
                           Next.REREAD)
    cursor = report.cursor
    if not cursor.showing or cursor.client_xy is None:
        return EffectCheck(Effect.AMBIGUOUS, "cursor_unreadable", "Curseur système illisible après le déplacement.",
                           Next.REREAD)
    parked = not report.needs_parking and not any(p.code == "cursor_not_parked" for p in observation.problems)
    if parked and _near(cursor.client_xy, expectation.point):
        return EffectCheck(Effect.EXPECTED, "parked", "Curseur sur le point de stationnement, cases lisibles.",
                           Next.CONTINUE)
    if not parked and _near(cursor.client_xy, expectation.before_xy):
        return EffectCheck(Effect.ABSENT, "cursor_unmoved", "Le curseur n'a pas bougé et des cases restent inconnues.",
                           Next.REREAD)
    return EffectCheck(Effect.AMBIGUOUS, "cursor_elsewhere",
                       "Le curseur n'est ni sur le point visé ni à sa place d'origine : relire.", Next.REREAD)


def _distinct(expectation, observation):
    """``None`` si la lecture est strictement postérieure à la décision et à l'entrée, sinon un verdict ambigu."""
    if (not isinstance(expectation, Expectation) or type(observation.seq) is not int
            or type(observation.captured_at) not in (int, float) or not math.isfinite(observation.captured_at)):
        return EffectCheck(Effect.AMBIGUOUS, "invalid", "Preuve ou identité de lecture invalide.", Next.SUSPEND)
    if observation.seq <= expectation.after_seq or observation.captured_at <= expectation.not_before:
        return EffectCheck(Effect.AMBIGUOUS, "not_distinct",
                           "Aucune observation distincte de celle qui a motivé l'entrée.", Next.REREAD)
    return None


def reconcile(checks: Sequence[EffectCheck]):
    """Verdict de plusieurs lectures distinctes successives après une même entrée (jamais de renvoi).

    Absent puis attendu : effet tardif, attendu. Attendu puis autre chose, ou lectures qui divergent : ambigu,
    suspension. Deux absences consécutives : l'effet est absent pour de bon (la manageuse en est informée).
    Une seule lecture non concluante : relire."""
    if not checks:
        return EffectCheck(Effect.AMBIGUOUS, "no_reading", "Aucune lecture distincte après l'entrée.", Next.REREAD)
    last = checks[-1]
    earlier = checks[:-1]
    if last.effect is Effect.EXPECTED:
        if any(c.effect is Effect.EXPECTED for c in earlier) and not all(c.effect is Effect.EXPECTED for c in earlier):
            return EffectCheck(Effect.AMBIGUOUS, "diverging", "Lectures divergentes.", Next.SUSPEND)
        return last
    if any(c.effect is Effect.EXPECTED for c in earlier):
        return EffectCheck(Effect.AMBIGUOUS, "diverging", "L'effet attendu a été lu puis a disparu.", Next.SUSPEND)
    if last.effect is Effect.ABSENT:
        if earlier and earlier[-1].effect is Effect.ABSENT:
            return EffectCheck(Effect.ABSENT, last.code, last.detail + " (confirmé par deux lectures)", Next.SUSPEND)
        return last
    if earlier and earlier[-1].effect is Effect.AMBIGUOUS:
        return EffectCheck(Effect.AMBIGUOUS, last.code, last.detail, Next.SUSPEND)
    return last


# ---------------------------------------------------------------------------------------------------
# Prise et pose d'une pile (3.7) : préconditions et preuve d'effet après un clic gardé
# ---------------------------------------------------------------------------------------------------

MAX_UNREAD_SLOTS = 4  # cases non lues (avant ou après) tolérées : la pile portée stationnée en recouvre le cadre


@dataclass(frozen=True)
class StackExpectation(Expectation):
    """Preuve attendue d'un clic de case. ``slot`` : case cliquée ; ``item`` et ``count`` : pile prise ou posée ;
    ``before`` : contenu de chaque case du menu à la lecture garée qui motive le clic (``None`` : vide,
    ``(objet, quantité)`` ou ``(None, quantité, vignette)`` : pile, ``False`` : non lue).
    Une pile anonyme exige aussi la trame d'avant le clic pour la preuve visuelle."""

    slot: int = -1
    item: str | None = None
    count: int = 0
    before: tuple = ()
    visual_before: ScreenRead | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class TransferExpectation(StackExpectation):
    """Preuve attendue d'un transfert Maj + clic d'une pile entière (E6.5). ``slot`` : case source ; ``targets`` : cases
    du conteneur de destination (l'autre inventaire), seules autorisées à changer avec la case source."""

    targets: tuple = ()
    predicted: tuple = ()  # ((case, (objet, quantité après)), ...) : arrivées prédites (objet identifié)
    remainder: int = 0  # quantité qui reste dans la source (0 : source vidée)
    limit: int | None = None  # taille maximale de pile utilisée par la prédiction (``None`` : inconnue)


def _content(slot, thumbnail):
    if not slot.count.ok:
        return False
    item, count = slot.item.value, slot.count.value
    occupied = type(count) is int and count > 0
    if not slot.item.ok:
        # Pile à reflet animé : sa vignette change à chaque lecture ; la silhouette tient lieu de vignette.
        return (None, count, animated_token(slot.item) or thumbnail) if occupied and thumbnail else False
    if item is None:
        return None if not count else False
    return (item, count) if occupied else False


def is_animated_content(content):
    """Vrai si ``content`` (``slot_contents``) est une pile à reflet animé, comparée par sa silhouette."""
    return (isinstance(content, tuple) and len(content) == 3 and isinstance(content[2], str)
            and content[2].startswith(ANIMATED_PREFIX))


def slot_contents(menu, thumbnails=None):
    """Contenu de chaque case du menu (voir ``StackExpectation.before``)."""
    thumbnails = {} if thumbnails is None else thumbnails
    return tuple(_content(slot, thumbnails.get(slot.index)) for slot in menu.slots)


def prepare_stack(name, read, index, *, carried=None, fallback=None):
    """Préconditions d'un clic de case sur la lecture complète curseur garé ``read`` ; rend la ``StackExpectation``
    **non armée** (``after_seq`` et ``not_before`` sont fixés par ``arm_stack`` après le clic). Refus sans entrée
    (``InputRefused``, code ``stack_precondition``) si le menu, la case, le curseur ou les quantités ne sont pas lus
    avec certitude.

    Prise : case source occupée, curseur vide. Pose : pile portée et case de destination vide. En l'absence
    d'identifiant d'objet, la quantité doit être lue et la pile prouvée visuellement après le clic."""
    if name not in ("pickup_stack", "place_stack") or type(index) is not int:
        raise InputRefused("stack_precondition", "Prise ou pose d'une case : action et indice entiers attendus.")
    observation = read.observation
    menu = observation.menu
    if _interface(observation) is not Interface.CHEST or menu is None or not 0 <= index < len(menu.slots):
        raise InputRefused("stack_precondition", "Aucun menu de coffre lu, ou case hors du menu.")
    before = slot_contents(menu, read.interface.thumbnails)
    if before[index] is False or not menu.cursor_empty.ok or before.count(False) > MAX_UNREAD_SLOTS:
        raise InputRefused("stack_precondition", "Case, quantités ou curseur non lus avec certitude : aucun clic.")
    content, cursor_empty = before[index], menu.cursor_empty.value
    if name == "pickup_stack":
        if content is None or cursor_empty is not True:
            raise InputRefused("stack_precondition", "Prise : case source occupée et curseur vide exigés.")
        if is_animated_content(content):
            raise InputRefused("stack_precondition", "Pile à reflet animé : jamais prise, sa vignette n'est pas "
                                                     "une preuve.")
        item, count = content[:2]
    else:
        if cursor_empty is not False or content is not None:
            raise InputRefused("stack_precondition", "Pose : pile portée et case de destination vide exigées.")
        held = read.interface.held
        if carried is None and held is not None and held.item.ok and held.count.ok and held.item.value is not None:
            carried = (held.item.value, held.count.value)
        if carried is None and fallback is not None and not (
                isinstance(fallback, tuple) and len(fallback) == 2 and fallback[0] is None):
            carried = fallback
        if carried is None:
            item, count = None, held.count.value if held is not None and held.count.ok else None
        else:
            if not isinstance(carried, tuple) or len(carried) != 2 or not isinstance(carried[0], str):
                raise InputRefused("stack_precondition", "Pose : objet et quantité attendus pour la pile fournie.")
            item, count = carried
    if type(count) is not int or count <= 0:
        raise InputRefused("stack_precondition", "La quantité de la pile n'est pas connue.")
    if item is None and not _anonymous_context(read):
        raise InputRefused("stack_precondition", "Pile anonyme : confirmer le contexte et lire la trame garée.")
    return StackExpectation(name, -1, 0.0, fingerprint=menu.fingerprint, slot=index, item=item, count=count,
                            before=before, visual_before=read if item is None else None)


def _anonymous_context(read):
    observation = read.observation
    return (_has_stack_picture(read) and observation.field_is_current(observation.world.position)
            and observation.field_is_current(observation.world.dimension)
            and not any(problem.code in BLOCKING_PROBLEMS for problem in observation.problems))


def fill_order(size, source):
    """Cases de destination d'un Maj + clic de la case ``source`` dans l'ordre où Minecraft les parcourt
    (``quickMoveStack`` du coffre) : l'inventaire du joueur en ordre **inversé** (dernière case de la barre d'abord)
    pour une source du conteneur, le conteneur en ordre croissant pour une source du joueur."""
    container = size - PLAYER_SLOTS
    return tuple(range(size - 1, container - 1, -1)) if source < container else tuple(range(container))


def _may_receive(menu, source, item, slot):
    """Vrai si la pile non identifiée ``slot`` du menu pourrait être ``item`` (règle ID3 de
    ``engine.anonymous_blockers``) : écartée seulement si le gabarit de l'objet est confirmé par la source et si les
    candidats complets de la pile l'excluent."""
    proven = menu.slots[source].item.candidates is not None and item in menu.slots[source].item.candidates
    candidates = menu.slots[slot].item.candidates
    return not (proven and candidates is not None and item not in candidates)


def _predict_transfer(menu, before, source, item, count, order, limit, floor=0):
    """Effet prédit d'un Maj + clic de la pile identifiée ``(item, count)`` : ``({case: (objet, quantité)}, reste)``.
    Règle vanilla : la pile remplit d'abord, dans l'ordre ``order``, les piles identiques non pleines (jusqu'à la taille
    maximale), puis va **tout entière** dans la première case vide ; sans case vide le reste demeure dans la source.

    La taille maximale n'est jamais devinée : sans ``limit``, une pile identique n'est prédite que si la pile entière y
    tient avec certitude (quantité vue d'une pile du même objet, qui minore la taille maximale). Refus sans entrée
    (``InputRefused``) quand la prédiction n'est pas sûre : case non lue ou pile non identifiée qui pourrait recevoir
    l'objet avant que la pile soit absorbée, capacité inconnue, rien ne peut arriver."""
    seen = max((c[1] for c in before if isinstance(c, tuple) and c[0] == item and type(c[1]) is int), default=count)
    if limit is not None and seen > limit:
        raise InputRefused("stack_precondition", "Taille de pile fournie inférieure à une pile lue du même objet.")
    seen = max(seen, floor)  # ``floor`` : plus grande pile vue plus tôt dans la session (borne basse apprise)
    changes, remaining = {}, count
    for target in order:  # première passe : piles identiques de toute la destination
        if remaining == 0:
            break
        content = before[target]
        if content is False:
            raise InputRefused("stack_precondition",
                               "Case de destination non lue : l'arrivée ne peut pas être prédite, aucun clic.")
        if content is None:
            continue
        if content[0] is None:  # pile non identifiée (ou animée) : peut-être l'objet, donc une pile à remplir
            if _may_receive(menu, source, item, target):
                blocker = UnidentifiedStack(content[1], unidentified_reason(menu.slots[target].item),
                                            menu.slots[target].item.candidates)
                raise InputRefused("item_unidentified", unidentified_message(item, ((None, target, blocker),)))
            continue
        if content[0] != item:
            continue
        held = content[1]
        if limit is not None:
            take = min(remaining, limit - held)
        elif held + remaining <= seen:  # la pile entière tient avec certitude (``seen`` minore la taille maximale)
            take = remaining
        else:
            raise InputRefused("stack_precondition",
                               "Pile identique dans la destination et taille maximale de pile inconnue : "
                               "la répartition n'est pas prouvable, aucun clic.")
        if take > 0:
            changes[target] = (item, held + take)
            remaining -= take
    if remaining:  # deuxième passe : la première case vide reçoit tout le reste
        empty = next((target for target in order if before[target] is None), None)
        if empty is not None:
            changes[empty] = (item, remaining)
            remaining = 0
    if not changes:
        raise InputRefused("destination_full", "Aucune case vide lue ni pile identique à remplir dans l'inventaire "
                                               "de destination : aucun clic.")
    return changes, remaining


def prepare_transfer(read, index, *, stack_limit=None, version=None, stacks=None):
    """Préconditions d'un transfert Maj + clic de la pile entière de la case ``index`` (lecture complète curseur
    garé). Rend la ``TransferExpectation`` **non armée** (``arm_stack``). Refus sans entrée (``InputRefused``) :

    - ``stack_precondition`` : menu de coffre non lu, case hors du menu, case source vide ou non lue, curseur non
      prouvé vide (une pile portée, ou un état inconnu, interdit tout Maj + clic), quantités non lues au-delà de
      ``MAX_UNREAD_SLOTS``, contexte d'une pile anonyme non confirmé, case de destination non lue ou taille maximale
      de pile inconnue quand elle décide de la répartition ;
    - ``destination_full`` : aucune case vide lue ni pile identique à remplir dans l'autre inventaire ;
    - ``item_unidentified`` : une pile non identifiée de la destination pourrait être l'objet déplacé (règle ID3).

    Pile source identifiée : l'effet est **prédit** (``_predict_transfer``, règle vanilla de ``quickMoveStack``) et
    prouvé tel quel par ``verify_transfer`` : arrivées exactes dans les cases prédites, source vidée ou réduite du reste
    prédit. ``stack_limit`` : taille maximale de pile de l'objet, à ne fournir que si elle est connue de façon fiable
    (sans elle, seules les arrivées indépendantes de cette taille sont acceptées). ``version`` : version du client ;
    si ``stack_limit`` est omis, la taille vient de la table vanilla de ``stack_sizes`` quand l'objet y est couvert
    **et** la valeur qualifiée en jeu, sinon elle reste inconnue (règle ci-dessus). ``stacks`` (``StackKnowledge`` de
    la session) : la taille vient d'abord du maximum prouvé en jeu, puis de la valeur qualifiée ; sa borne basse (plus
    grande pile vue dans la session) étend ``seen`` pour les fusions.
    Pile source anonyme (sans identifiant) : une case vide lue est exigée, l'arrivée exacte dans une case vide est
    prouvée visuellement, toute fusion reste non prouvable."""
    observation = read.observation
    menu = observation.menu
    if (_interface(observation) is not Interface.CHEST or menu is None or type(index) is not int
            or not 0 <= index < len(menu.slots)):
        raise InputRefused("stack_precondition", "Aucun menu de coffre lu, ou case hors du menu.")
    if stack_limit is not None and (type(stack_limit) is not int or stack_limit < 1):
        raise InputRefused("stack_precondition", "Taille maximale de pile invalide.")
    before = slot_contents(menu, read.interface.thumbnails)
    if before[index] is False or not menu.cursor_empty.ok or before.count(False) > MAX_UNREAD_SLOTS:
        raise InputRefused("stack_precondition", "Case, quantités ou curseur non lus avec certitude : aucun clic.")
    if before[index] is None or menu.cursor_empty.value is not True:
        raise InputRefused("stack_precondition", "Transfert : case source occupée et curseur vide exigés.")
    container = len(menu.slots) - PLAYER_SLOTS
    targets = tuple(range(container, len(menu.slots))) if index < container else tuple(range(container))
    item = before[index][0]
    if item is None and not any(before[target] is None for target in targets):
        raise InputRefused("destination_full", "Aucune case vide lue dans l'inventaire de destination : aucun clic.")
    if is_animated_content(before[index]):
        raise InputRefused("stack_precondition", "Pile à reflet animé : jamais source d'un transfert, sa vignette "
                                                 "n'est pas une preuve.")
    count = before[index][1]
    if type(count) is not int or count <= 0:
        raise InputRefused("stack_precondition", "La quantité de la pile n'est pas connue.")
    if item is None and not _anonymous_context(read):
        raise InputRefused("stack_precondition", "Pile anonyme : confirmer le contexte et lire la trame garée.")
    predicted, remainder = (), 0
    if item is not None:
        if stack_limit is None and version is not None:
            stack_limit = stacks.proven(item, version) if stacks is not None else None
            if stack_limit is None and not (stacks is not None and stacks.doubted(item, version)):
                stack_limit = qualified_stack_limit(item, version)
        if stack_limit is not None and count > stack_limit:
            raise InputRefused("stack_precondition", "La pile source dépasse la taille maximale fournie.")
        changes, remainder = _predict_transfer(menu, before, index, item, count,
                                               fill_order(len(menu.slots), index), stack_limit,
                                               0 if stacks is None else stacks.lower(item, version))
        predicted = tuple(sorted(changes.items()))
    return TransferExpectation("transfer_exact", -1, 0.0, fingerprint=menu.fingerprint, slot=index, item=item,
                               count=count, before=before, visual_before=read if item is None else None,
                               targets=targets, predicted=predicted, remainder=remainder, limit=stack_limit)


def resolve_transfer_source(observation, action):
    """Case source d'un ``transfer_exact`` du catalogue (``direction``, ``item``, ``quantity``) dans l'observation du
    moteur : la première pile identifiée du conteneur source qui porte **exactement** cet objet et cette quantité (pile
    entière, limite de la capacité écran). Refus sans entrée (``InputRefused``) sinon.

    Piles non identifiées (lot ID3) : elles ne sont jamais choisies comme source, et une pile non identifiée qui
    pourrait être l'objet demandé, dans l'un ou l'autre inventaire, refuse l'action (``item_unidentified``) : le stock
    et la fusion avec la pile déplacée ne sont alors pas établis (règle de ``engine.anonymous_blockers``, la pile source
    devant être confirmée par un gabarit pour écarter une pile non identifiée)."""
    try:
        chest, player = inventory_view(observation, "chest"), inventory_view(observation, "player")
    except Uncertain:
        raise InputRefused("stack_precondition",
                           "Les deux inventaires doivent être lus pour choisir la case source.") from None
    take = getattr(action, "direction", None) == "take"
    group, offset = (chest, 0) if take else (player, len(chest))
    name = "chest" if take else "player"
    item, quantity = getattr(action, "item", None), getattr(action, "quantity", None)
    for position, stack in enumerate(group):
        if stack is not None and not isinstance(stack, UnidentifiedStack) and tuple(stack) == (item, quantity):
            blockers = anonymous_blockers(observation, item, (name, position))
            if blockers:
                raise InputRefused("item_unidentified", unidentified_message(item, blockers))
            return offset + position
    blockers = anonymous_blockers(observation, item)
    if blockers:
        raise InputRefused("item_unidentified", unidentified_message(item, blockers))
    raise InputRefused("transfer_not_whole_stack",
                       "Le transfert écran déplace une pile entière : aucune pile source de cette quantité exacte.")


def _place_context_failure(before, now):
    """Premier contrôle nommé en échec du contexte de pose, ou ``None``. Mêmes conditions que l'ancienne conjonction."""
    if not before.window.same_window(now.window):
        return "park_window_changed"
    if not now.window.foreground or now.window.minimized or now.window.dpi != before.window.dpi:
        return "park_window_state"
    if now.session_id != before.session_id or now.profile_fingerprint != before.profile_fingerprint:
        return "park_session_changed"
    if (not before.world.position.ok or not now.field_is_current(now.world.position)
            or now.world.position.value != before.world.position.value
            or not before.world.dimension.ok or not now.field_is_current(now.world.dimension)
            or now.world.dimension.value != before.world.dimension.value):
        return "park_world_changed"
    return None


def _same_place_context(before, now):
    return _place_context_failure(before, now) is None


class ParkRefused(InputRefused):
    """Refus de stationnement après une pose. ``code`` reste ``park_context_changed`` (motif publié, inchangé) ;
    ``check`` nomme le contrôle en échec, ``evidence`` ne porte que des valeurs scalaires et ``frames`` les trames
    utiles au diagnostic (écrites seulement si un dossier de traces est configuré)."""

    def __init__(self, check, message, evidence=None, frames=None):
        super().__init__("park_context_changed", message)
        self.check = check
        self.evidence = {"check": check, **(evidence or {})}
        self.frames = dict(frames or {})


def _scalar(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (tuple, list)) and all(v is None or isinstance(v, (bool, int, float, str)) for v in value):
        return ",".join(str(v) for v in value)
    return str(type(value).__name__)


def _cursor_differences(before, after):
    """Champs différents de deux ``CursorState`` : ``{nom: [avant, après]}`` en valeurs scalaires."""
    return {f.name: [_scalar(getattr(before, f.name)), _scalar(getattr(after, f.name))]
            for f in dataclass_fields(before) if getattr(before, f.name) != getattr(after, f.name)}


def _panel_differences(reference, frame, panel):
    """Pixels différents du panneau entre deux trames : nombre, boîte englobante (coordonnées du panneau), écart
    maximal par canal. Diagnostic seulement."""
    try:
        a = pixels_of(reference)[panel.y:panel.bottom, panel.x:panel.right].astype(np.int16)
        b = pixels_of(frame)[panel.y:panel.bottom, panel.x:panel.right].astype(np.int16)
    except (Uncertain, ValueError):
        return {"panel_diff": "trame_illisible"}
    if a.shape != b.shape:
        return {"panel_diff": "dimensions_differentes"}
    delta = np.abs(a - b)
    mask = delta.any(axis=2)
    count = int(mask.sum())
    evidence = {"panel_diff_pixels": count, "panel_size": f"{a.shape[1]}x{a.shape[0]}"}
    if count:
        rows, cols = np.nonzero(mask)
        evidence["panel_diff_bbox"] = f"{int(cols.min())},{int(rows.min())},{int(cols.max()) + 1},{int(rows.max()) + 1}"
        evidence["panel_diff_max_channel"] = int(delta.max())
    return evidence


def masked_place_parking(attempt, before, read, *, clock, limits=DEFAULT_LIMITS):
    """Décision interne à une pose consommée. Rend le déplacement et sa confirmation d'exécution.

    Un refus lève ``ParkRefused`` (code publié ``park_context_changed``, contrôle précis dans ``check``)."""
    now = read.observation
    layout, cursor = read.interface.layout, read.cursor
    frames = {"decision": read.reference}
    # Chaque groupe est évalué paresseusement et dans l'ordre de l'ancienne condition unique.
    checks = (
        ("park_interface_state", lambda: (not now.interface.ok or now.interface.value is not Interface.UNKNOWN
                                          or now.menu is not None)),
        ("park_context", lambda: not _same_place_context(before, now)),
        ("park_read_order", lambda: now.seq <= attempt.after_seq),
        ("park_read_stale", lambda: not 0 <= clock() - now.captured_at <= MAX_AGE),
        ("park_problems", lambda: any(p.code in BLOCKING_PROBLEMS for p in now.problems)),
        ("park_menu_identity", lambda: (read.interface.menu.fingerprint != attempt.fingerprint
                                        or not before.menu.open_chest.ok
                                        or before.menu.open_chest.value != read.memory.menu.open_chest)),
        ("park_geometry", lambda: (layout.slots[attempt.slot].center != attempt.point
                                   or read.parking_point is None)),
    )
    for name, failed in checks:
        if failed():
            detail = _place_context_failure(before, now) if name == "park_context" else None
            raise ParkRefused(detail or name, "Le contexte de pose ne permet pas de garer le pointeur.",
                              {"stage": "decision", "group": name, "decision_seq": now.seq,
                               "decision_age_ms": round((clock() - now.captured_at) * 1000)}, frames)
    panel = layout.region("gui")
    thumbnail = region_thumbnail(read.reference, panel)

    def confirm(frame):
        check = None
        if not now.window.same_window(frame.window):
            check = "park_window_changed"
        elif not frame.window.foreground or frame.window.minimized or now.window.dpi != frame.window.dpi:
            check = "park_window_state"
        elif frame.cursor != cursor:
            check = "park_cursor_changed"
        elif frame.seq <= now.seq or frame.captured_at <= now.captured_at:
            check = "park_frame_order"
        elif not 0 <= clock() - now.captured_at <= MAX_AGE:
            check = "park_read_stale"
        elif region_thumbnail(frame.frame, panel) != thumbnail:
            check = "park_panel_changed"
        if check is None:
            return
        at = clock()
        evidence = {"stage": "confirm", "decision_seq": now.seq, "frame_seq": frame.seq,
                    "decision_age_ms": round((at - now.captured_at) * 1000),
                    "frame_age_ms": round((at - frame.captured_at) * 1000)}
        if check == "park_cursor_changed":
            evidence["cursor_differences"] = _cursor_differences(cursor, frame.cursor)
        elif check == "park_panel_changed":
            evidence.update(_panel_differences(read.reference, frame.frame, panel))
        elif check == "park_window_state":
            evidence.update(foreground=bool(frame.window.foreground), minimized=bool(frame.window.minimized),
                            dpi_before=_scalar(now.window.dpi), dpi_now=_scalar(frame.window.dpi))
        raise ParkRefused(check, "Le coffre ou le curseur a changé avant le stationnement.", evidence,
                          {"decision": read.reference, "refused": frame.frame})

    return plan_park(read.parking_point, now.window.size, limits=limits), confirm


def verify_place_parking(expectation, before, report):
    """Après déplacement exceptionnel, recoupe le stationnement et l'identité ordinaire du coffre."""
    check = verify_parked(expectation, report)
    if check.effect is Effect.EXPECTED:
        now = report.observation
        if (not _same_place_context(before, now) or not now.menu.open_chest.ok
                or now.menu.open_chest.value != before.menu.open_chest.value):
            return EffectCheck(Effect.AMBIGUOUS, "menu_changed",
                               "L'identité du coffre n'est plus confirmée après stationnement.", Next.SUSPEND)
    return check


def _has_stack_picture(read):
    return (read.reference is not None and read.interface.layout is not None and not read.needs_parking
            and read.cursor.showing and read.cursor.client_xy is not None)


def _anonymous_stack_matches(expectation, report):
    before = expectation.visual_before
    if not _has_stack_picture(report):
        return False
    pickup = expectation.action == "pickup_stack"
    occupied, empty = (before, report) if pickup else (report, before)
    layout = occupied.interface.layout
    slot = layout.slots[expectation.slot]
    carried = carried_zone(empty.cursor.client_xy, layout.scale)
    if slot.x < carried.right and carried.x < slot.right and slot.y < carried.bottom and carried.y < slot.bottom:
        return False
    return same_stack_rendering((occupied.reference, empty.reference, slot),
                                (empty.reference, occupied.reference, carried), layout.scale)


def arm_stack(prepared, expectation):
    """Arme la preuve préparée avec l'``Expectation`` du clic émis (``ClickAttempt.expectation()``) : lecture
    postérieure à la trame de garde et à la fin de l'entrée."""
    if not isinstance(prepared, StackExpectation) or not isinstance(expectation, Expectation):
        raise InputRefused("invalid_check", "Preuve de clic de case invalide.")
    return replace(prepared, after_seq=expectation.after_seq, not_before=expectation.not_before,
                   point=expectation.point)


def _stack_context(expectation, report):
    """Contrôles communs à la preuve d'un clic de case : lecture distincte, lisible, même menu et même contexte, curseur
    garé, case cliquée lue. Rend un ``EffectCheck`` (verdict non concluant) ou ``(menu, contenu après)``."""
    observation = report.observation
    distinct = _distinct(expectation, observation)
    if distinct is not None:
        return distinct
    if observation.window.minimized or any(p.code in BLOCKING_PROBLEMS for p in observation.problems):
        return EffectCheck(Effect.AMBIGUOUS, "unreadable", "Lecture périmée, incohérente ou fenêtre réduite.",
                           Next.REREAD)
    interface, menu = _interface(observation), observation.menu
    if interface is None:
        return EffectCheck(Effect.AMBIGUOUS, "interface_uncertain", "Interface non établie après le clic.",
                           Next.REREAD)
    if interface is not Interface.CHEST or menu is None or menu.fingerprint != expectation.fingerprint:
        return EffectCheck(Effect.AMBIGUOUS, "menu_changed", "Le menu cliqué n'est plus le menu lu : aucun renvoi.",
                           Next.SUSPEND)
    if expectation.visual_before is not None:
        initial = expectation.visual_before.observation
        if (initial.session_id != observation.session_id or not initial.window.same_window(observation.window)
                or initial.profile_fingerprint != observation.profile_fingerprint
                or not initial.world.dimension.ok or not observation.world.dimension.ok
                or initial.world.dimension.value != observation.world.dimension.value
                or not initial.world.position.ok or not observation.world.position.ok
                or initial.world.position.value != observation.world.position.value
                or initial.menu.open_chest.ok and (not menu.open_chest.ok or
                                                   initial.menu.open_chest.value != menu.open_chest.value)):
            return EffectCheck(Effect.AMBIGUOUS, "menu_changed", "Le contexte du clic a changé : aucun renvoi.",
                               Next.SUSPEND)
    if report.needs_parking or any(p.code == "cursor_not_parked" for p in observation.problems):
        return EffectCheck(Effect.AMBIGUOUS, "not_parked", "Curseur sur des cases : garer le pointeur avant de relire.",
                           Next.REREAD)
    after = slot_contents(menu, report.interface.thumbnails)
    if (len(after) != len(expectation.before) or after[expectation.slot] is False or not menu.cursor_empty.ok):
        return EffectCheck(Effect.AMBIGUOUS, "unreadable_slot", "Case cliquée, quantités ou curseur non lus : relire.",
                           Next.REREAD)
    return menu, after


def _verify_stack(expectation, report):
    context = _stack_context(expectation, report)
    if isinstance(context, EffectCheck):
        return context
    menu, after = context
    # Les autres cases doivent être celles d'avant le clic ; une case non lue d'un côté ou de l'autre (cadre recouvert
    # par la pile portée stationnée) ne prouve rien et reste un résiduel borné.
    unread = [i for i, (old, new) in enumerate(zip(expectation.before, after, strict=True))
              if i != expectation.slot and (old is False or new is False)]
    if len(unread) > MAX_UNREAD_SLOTS:
        return EffectCheck(Effect.AMBIGUOUS, "unreadable_slot", f"{len(unread)} cases non lues : relire.", Next.REREAD)
    others = all(old == new for i, (old, new) in enumerate(zip(expectation.before, after, strict=True))
                 if i != expectation.slot and i not in unread)
    content, empty = after[expectation.slot], menu.cursor_empty.value
    stack = expectation.before[expectation.slot] if expectation.action == "pickup_stack" else (
        expectation.item, expectation.count)
    held = report.interface.held
    if expectation.action == "pickup_stack":
        done = content is None and empty is False and others
        absent = content == stack and empty is True and others
    else:
        placed = content == stack if expectation.item is not None else (
            content is not None and content[1] == expectation.count)
        done = placed and empty is True and others
        absent = content is None and empty is False and others
    if done:
        if (expectation.action == "pickup_stack" and held is not None and held.count.ok
                and held.count.value is not None and held.count.value != expectation.count):
            return EffectCheck(Effect.AMBIGUOUS, "carried_mismatch",
                               "La quantité portée lue diffère de la pile prise : suspendre.", Next.SUSPEND)
        if expectation.visual_before is not None:
            missing_count = expectation.action == "pickup_stack" and (
                held is None or not held.count.ok or held.count.value is None)
            if missing_count or not _has_stack_picture(report):
                return EffectCheck(Effect.AMBIGUOUS, "unreadable_stack", "Vignette ou quantité non lue : relire.",
                                   Next.REREAD)
            if not _anonymous_stack_matches(expectation, report):
                return EffectCheck(Effect.AMBIGUOUS, "stack_visual_mismatch",
                                   "Vignette différente entre la case et la pile portée : suspendre.", Next.SUSPEND)
        detail = ("Case source vide, pile portée prouvée, autres cases inchangées."
                  if expectation.action == "pickup_stack" else
                  "Pile dans la case de destination, curseur vide, autres cases inchangées.")
        if unread:
            detail += f" {len(unread)} case(s) non lue(s) avant ou après (résiduel)."
        return EffectCheck(Effect.EXPECTED, expectation.action.removesuffix("_stack") + "_done", detail,
                           Next.CONTINUE)
    if absent and expectation.visual_before is not None and expectation.action == "place_stack":
        initial = expectation.visual_before
        if (held is None or not held.count.ok or held.count.value != expectation.count or not _has_stack_picture(report)
                or initial.cursor.client_xy != report.cursor.client_xy):
            absent = False
        else:
            scale = report.interface.layout.scale
            crop = carried_zone(report.cursor.client_xy, scale)
            absent = (crop.within(report.reference.width, report.reference.height)
                      and region_thumbnail(initial.reference, crop) == region_thumbnail(report.reference, crop))
    if absent:
        return EffectCheck(Effect.ABSENT, expectation.action.removesuffix("_stack") + "_absent",
                           "L'état d'avant le clic est relu : ne pas recliquer, relire au-delà de la latence.",
                           Next.REREAD)
    return EffectCheck(Effect.AMBIGUOUS, "other_state",
                       "Ni l'état d'avant ni l'effet attendu : aucun second clic, suspendre.", Next.SUSPEND)


def verify_pickup(expectation, report):
    """Prise : case source vide, pile portée prouvée (``cursor_empty`` faux, quantité lue concordante si lisible),
    toutes les autres cases lues inchangées. Sans identifiant, la vignette et la quantité doivent correspondre."""
    if not isinstance(expectation, StackExpectation) or expectation.action != "pickup_stack":
        return EffectCheck(Effect.AMBIGUOUS, "invalid", "Preuve de prise invalide.", Next.SUSPEND)
    return _verify_stack(expectation, report)


def verify_place(expectation, report):
    """Pose : pile dans la case de destination (par identité ou vignette, et quantité), curseur vide."""
    if not isinstance(expectation, StackExpectation) or expectation.action != "place_stack":
        return EffectCheck(Effect.AMBIGUOUS, "invalid", "Preuve de pose invalide.", Next.SUSPEND)
    return _verify_stack(expectation, report)


def _arrival(expectation, after):
    """Arrivée dans la destination : ``(verdict ou None, cases remplies, cases fusionnées, total arrivé)``."""
    item, fills, merges, gained = expectation.item, [], [], 0
    for target in expectation.targets:
        old, new = expectation.before[target], after[target]
        if old is False or new is False or old == new:
            continue
        if old is None and new is not None and new[0] == item:
            fills.append(target)
            gained += new[1]
        elif (old is not None and new is not None and old[0] == item and new[0] == item
              and type(old[1]) is int and type(new[1]) is int and new[1] > old[1]):
            merges.append(target)
            gained += new[1] - old[1]
        else:
            return (EffectCheck(Effect.AMBIGUOUS, "other_state",
                                "Une case de destination a changé autrement que par l'arrivée de la pile : suspendre.",
                                Next.SUSPEND), fills, merges, gained)
    return None, fills, merges, gained


def verify_transfer(expectation, report):
    """Transfert Maj + clic d'une pile entière, sur une lecture distincte curseur garé.

    Objet identifié : attendu = exactement l'effet prédit à la préparation (``_predict_transfer``) : source vidée ou
    réduite du reste prédit, curseur vide, la quantité arrivée égale à la pile moins ce reste, **seules** les cases
    prédites changent (pile identique remplie jusqu'à sa taille, puis première case vide), toutes les autres cases
    lues inchangées (au plus ``MAX_UNREAD_SLOTS`` non lues, résiduel borné). Somme différente : ``transfer_mismatch`` ;
    somme exacte mais autre répartition, autre objet ou case étrangère : ``other_state``, suspension.
    Sans identifiant d'objet, la vignette et la quantité de la case remplie doivent égaler celles de la source avant le
    clic ; une fusion dans une pile anonyme ne se prouve pas (suspendre). Absent : rien n'a changé (ne pas renvoyer,
    relire). Partiel ou autre état : ambigu, suspension, jamais de renvoi."""
    if not isinstance(expectation, TransferExpectation) or expectation.action != "transfer_exact":
        return EffectCheck(Effect.AMBIGUOUS, "invalid", "Preuve de transfert invalide.", Next.SUSPEND)
    context = _stack_context(expectation, report)
    if isinstance(context, EffectCheck):
        return context
    menu, after = context
    before, source, count, targets = expectation.before, expectation.slot, expectation.count, expectation.targets
    unread = [i for i, (old, new) in enumerate(zip(before, after, strict=True))
              if i != source and (old is False or new is False)]
    if len(unread) > MAX_UNREAD_SLOTS:
        return EffectCheck(Effect.AMBIGUOUS, "unreadable_slot", f"{len(unread)} cases non lues : relire.", Next.REREAD)
    if menu.cursor_empty.value is not True:
        return EffectCheck(Effect.AMBIGUOUS, "cursor_not_empty",
                           "Une pile est portée après le Maj + clic : état autre, suspendre.", Next.SUSPEND)
    inside = {source, *targets}
    if any(i not in inside and old is not False and new is not False and old != new
           for i, (old, new) in enumerate(zip(before, after, strict=True))):
        return EffectCheck(Effect.AMBIGUOUS, "other_state",
                           "Une case étrangère au transfert a changé : suspendre, aucun second clic.", Next.SUSPEND)
    changed = [t for t in targets if before[t] is not False and after[t] is not False and before[t] != after[t]]
    if after[source] == before[source]:
        if not changed:
            return EffectCheck(Effect.ABSENT, "transfer_absent",
                               "L'état d'avant le clic est relu : ne pas recliquer, relire au-delà de la latence.",
                               Next.REREAD)
        return EffectCheck(Effect.AMBIGUOUS, "other_state",
                           "La destination a changé sans que la source change : suspendre.", Next.SUSPEND)
    expected_source = (expectation.item, expectation.remainder) if expectation.remainder else None
    if after[source] != expected_source:
        if after[source] is not None:
            return EffectCheck(Effect.AMBIGUOUS, "transfer_partial",
                               "La source n'est que partiellement vidée : transfert partiel, suspendre, aucun renvoi.",
                               Next.SUSPEND)
    verdict, fills, merges, gained = _arrival(expectation, after)
    if verdict is not None:
        return verdict
    if gained != count - expectation.remainder or (expectation.item is None and len(fills) > 1):
        if any(i in targets for i in unread):
            return EffectCheck(Effect.AMBIGUOUS, "destination_unread",
                               "La source est vidée mais l'arrivée n'est pas lue dans la destination : relire.",
                               Next.REREAD)
        return EffectCheck(Effect.AMBIGUOUS, "transfer_mismatch",
                           f"Quantité arrivée {gained} pour {count - expectation.remainder} prédits : suspendre, "
                           "aucun renvoi.", Next.SUSPEND)
    if expectation.item is not None:
        arrivals = {t: after[t] for t in changed}
        if after[source] != expected_source or arrivals != dict(expectation.predicted):
            return EffectCheck(Effect.AMBIGUOUS, "other_state",
                               "L'arrivée ne suit pas la répartition prédite (piles identiques puis première case "
                               "vide, dans l'ordre du conteneur) : suspendre, aucun second clic.", Next.SUSPEND)
    if expectation.item is None:
        if merges:
            return EffectCheck(Effect.AMBIGUOUS, "merge_unproven",
                               "Fusion dans une pile sans identifiant : l'identité ne se prouve pas, suspendre.",
                               Next.SUSPEND)
        before_read = expectation.visual_before
        if not _has_stack_picture(report) or before_read is None or not _has_stack_picture(before_read):
            return EffectCheck(Effect.AMBIGUOUS, "unreadable_stack", "Vignette ou quantité non lue : relire.",
                               Next.REREAD)
        layout = report.interface.layout
        if not same_stack_rendering(
                (before_read.reference, report.reference, layout.slots[source]),
                (report.reference, before_read.reference, layout.slots[fills[0]]), layout.scale):
            return EffectCheck(Effect.AMBIGUOUS, "stack_visual_mismatch",
                               "Vignette différente entre la source et la destination : suspendre.", Next.SUSPEND)
    where = " et ".join(part for part in (("case vide" if fills else ""), ("pile identique" if merges else "")) if part)
    detail = (("Source vidée" if not expectation.remainder else f"Source réduite à {expectation.remainder}")
              + f", curseur vide, arrivée exactement celle prédite dans la destination ({where}), autres cases "
              "inchangées.")
    if unread:
        detail += f" {len(unread)} case(s) non lue(s) avant ou après (résiduel)."
    return EffectCheck(Effect.EXPECTED, "transfer_done", detail, Next.CONTINUE)


# ---------------------------------------------------------------------------------------------------
# Fiches d'actions
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class ActionSheet:
    name: str
    category: str  # "maintenance" (interne, N1), "catalogue" (dans RULES), "qualification" (primitive, N3) ou
    # "internal" (capacité interne de sous-mission, ``INTERNAL_RULES`` : jamais au catalogue de la manageuse)
    order: int  # ordre de qualification de la section 3.0
    parameters: dict  # schéma des paramètres (celui de RULES pour une capacité du catalogue)
    preconditions: tuple
    inputs: str
    bounds: tuple
    effect: str
    proof: str
    reconcile: str
    scope: PlanScope
    limits: dict

    def to_dict(self):
        return {"name": self.name, "category": self.category, "order": self.order,
                "parameters": dict(self.parameters), "preconditions": list(self.preconditions),
                "inputs": self.inputs, "bounds": list(self.bounds), "effect": self.effect, "proof": self.proof,
                "reconcile": self.reconcile, "scope": self.scope.value, "limits": dict(self.limits)}


def _sheet(name, category, order, preconditions, inputs, bounds, effect, proof, reconcile_text, scope=PlanScope.WORLD,
           parameters=None, limits=None):
    if parameters is None:
        parameters = dict(RULES[name][1]) if name in RULES else {}
    return ActionSheet(name, category, order, parameters, tuple(preconditions), inputs, tuple(bounds), effect, proof,
                       reconcile_text, scope, limits or {})


SHEETS = {sheet.name: sheet for sheet in (
    _sheet("pause_exit", "maintenance", 1,
           ("Écran de pause lu avec certitude (rafale concordante).",
            "Profil sans motif bloquant, fenêtre non réduite.",
            "Aucune tentative déjà faite pour cette apparition de la pause."),
           "Échap (touche fixe) : un appui, un relâchement.", ("appui ≤ 80 ms", "une seule tentative par apparition"),
           "L'écran de pause est quitté.",
           "Lecture distincte postérieure montrant la vue de jeu.",
           "Si la pause persiste : ne pas renvoyer ; relire au-delà de la latence ; lectures divergentes : suspendre."),
    _sheet("f3_open", "maintenance", 2,
           ("Vue de jeu lue, F3 fermé de façon certaine, reducedDebugInfo inactif.", "Profil sans motif bloquant.",
            "Aucune tentative d'ouverture non confirmée."),
           "Touche F3 (touche fixe) : un appui, un relâchement.", ("appui ≤ 80 ms", "une seule tentative"),
           "F3 est ouvert (et le reste : il n'est jamais refermé).",
           "Lecture distincte postérieure montrant F3 ouvert ou réduit.",
           "F3 est une bascule : sans confirmation, ne jamais retoucher la touche ; relire."),
    _sheet("park", "maintenance", 3,
           ("Menu de coffre accepté (titre standard, géométrie standard).", "Des cases dépendent du curseur.",
            "Aucun clic en cours."),
           "Un déplacement absolu du curseur vers le point de stationnement ; aucune touche ni bouton.",
           ("un seul déplacement", "point dans la zone cliente"),
           "Les cases du menu sont lisibles ; une pile portée reste attachée au pointeur.",
           "Lecture distincte : curseur sur le point visé, cases lisibles, même menu.",
           "Aucun effet sur le monde ; en cas d'échec, relire."),
    _sheet("look", "catalogue", 4,
           ("Vue de jeu, F3 ouvert et lisible, joueur immobile, hors butée.",
            "Sensibilité et entrée brute connues du profil."),
           "Mouvement relatif de souris, découpé en pas de 10 ms.",
           ("|dx|, |dy| ≤ 12 counts", "≤ 120 ms"), "Lacet ou tangage modifié dans le sens demandé.",
           "Variation F3 du lacet ou du tangage, position inchangée.",
           "Rotation nulle ou excessive : incertain ; relire F3, ne pas supposer le regard."),
    _sheet("close", "catalogue", 5,
           ("Menu de coffre accepté, curseur vide prouvé (jamais avec une pile portée).",),
           "Échap (par défaut) ou key.inventory du profil.", ("appui ≤ 80 ms",),
           "Retour à la vue de jeu.", "Trame distincte en vue de jeu, position et caméra stables.",
           "Menu apparemment ouvert : relire ; ne pas renvoyer Échap sans trame concluante."),
    _sheet("open", "catalogue", 6,
           ("Jour, vue de jeu, mains vides, coffre autorisé visé à portée, F3 ouvert.",
            "Confirmation légère juste avant l'appui (trame ≤ 500 ms)."),
           "key.use du profil (bouton droit par défaut) : un appui, un relâchement ; jamais le bouton gauche.",
           ("appui ≤ 80 ms", "aucun déplacement du curseur"), "Le menu du coffre visé s'ouvre.",
           "Rafale distincte après stabilisation : menu du coffre visé, partenaire du double coffre recoupé.",
           "Ouverture ambiguë : incertain ; vérifier si un menu est ouvert avant toute fermeture."),
    _sheet("pickup_stack", "qualification", 7,
           ("Garde du clic favorable (lecture garée, survol, relecture garée, survol).",
            "Curseur vide, case source lue. Sans identifiant, vignette garée et quantité lisibles."),
           "Clic gauche physique de menu : un appui, un relâchement.",
           ("appui ≤ 80 ms", "capture → appui ≤ 250 ms", "2 trames"),
           "La pile de la case source est portée.",
           "Case source vide et pile portée. Sans identifiant, vignette et quantité recoupées entre case et curseur.",
           "État inconnu : incertain, aucun second clic ; trois issues : rien, fait, autre (suspend).",
           scope=PlanScope.MENU),
    _sheet("place_stack", "qualification", 7,
           ("Garde du clic favorable.",
            "Pile portée, case vide lue. Sans identifiant, vignette garée et quantité lisibles."),
           "Clic gauche physique de menu : un appui, un relâchement.",
           ("appui ≤ 80 ms", "capture → appui ≤ 250 ms", "2 trames"),
           "La pile portée est posée dans la case vide.",
           "Case de destination : identité ou vignette, quantité concordante, curseur vide.",
           "État inconnu : incertain, aucun second clic ; une pile portée est laissée au joueur.",
           scope=PlanScope.MENU),
    _sheet("transfer_exact", "catalogue", 8,
           ("Jour (sauf `require_day: false`), coffre autorisé identifié, curseur vide prouvé, quantités lisibles.",
            "Pile source entière présente dans la case choisie ; dans l'autre inventaire, une case vide lue ou "
            "une pile identique à remplir, toutes les cases lues avant l'arrivée prédite, aucune pile non identifiée "
            "qui pourrait être l'objet.",
            "Garde du clic favorable."),
           "Maj (touche fixe) tenue, clic gauche de menu, relâchement du clic puis de Maj ; aucune touche numérique.",
           ("clic ≤ 80 ms", "Maj ≤ 300 ms, entourant le clic", "capture → appui ≤ 250 ms", "2 trames"),
           "La pile source entière passe dans l'autre inventaire.",
           "Lecture garée distincte : source vidée (ou réduite du reste prédit), curseur vide, arrivée exactement "
           "celle prédite (somme exacte, seules les cases prédites changent), autres cases inchangées ; sans "
           "identifiant, vignette et quantité recoupées.",
           "Variation partielle ou autre état : suspension ; rien de changé : absent, relire ; aucun renvoi.",
           scope=PlanScope.MENU,
           limits={"stack": "pile source entière (quantité = taille de la pile)",
                   "destination": ("une case vide lue, ou des piles identiques à remplir ; toutes les cases de "
                                   "destination lues avant l'arrivée ; une pile non identifiée qui pourrait être "
                                   "l'objet refuse l'action (item_unidentified)"),
                   "fill_rule": ("règle de Minecraft modélisée : fusion dans les piles identiques non pleines, dans "
                                 "l'ordre des cases (inversé vers l'inventaire du joueur), puis tout le reste dans la "
                                 "première case vide ; sans case vide le reste demeure dans la source"),
                   "stack_size": ("la taille maximale de pile n'est jamais supposée : sans valeur fiable, une pile "
                                  "identique n'est acceptée que si la pile entière y tient avec certitude (quantité "
                                  "vue d'une pile du même objet) ; sinon refus avant entrée (stack_precondition)"),
                   "proof": ("arrivée comparée à la prédiction : somme exacte, seules les cases prédites changent, "
                             "source vidée ou réduite du reste prédit ; toute autre différence : contradiction "
                             "(other_state), suspension, aucun renvoi"),
                   "container": "coffre standard accepté (titre et géométrie)",
                   "numeric_keys": "refusées (Q8)"}),
    _sheet("select_hotbar", "internal", 9,
           ("Vue de jeu prouvée, aucun menu (dans un menu, la touche numérique transférerait la pile survolée).",
            "Lecture récente (âge maximal), case choisie de la barre lue.",
            "Raccourci key.hotbar.N résolu dans le profil (jamais supposé), non lié au bouton gauche.",
            "Si la case demandée est déjà la case choisie : aucune entrée, effet déjà présent."),
           "key.hotbar.N du profil : un appui, un relâchement ; jamais la molette.",
           ("appui ≤ 80 ms", "une seule tentative"),
           "La case demandée de la barre rapide devient la case choisie.",
           "Lecture distincte postérieure : repère de sélection sur la case demandée.",
           "Case attendue = fait ; ancienne case = absent (on peut proposer à nouveau) ; autre case ou illisible = "
           "incertain, suspension, aucun renvoi automatique.",
           parameters=dict(INTERNAL_RULES["select_hotbar"][1]),
           limits={"numeric_keys": "seulement en vue de jeu ; refusées dans tout menu (Q8)",
                   "wheel": "jamais la molette"}),
    _sheet("hold_item", "internal", 10,
           ("Vue de jeu prouvée, aucun menu ; lecture récente, case choisie de la barre lue ; exactement un de item et "
            "for_block.",
            "Objet ou outil (classé par block_tools d'après les tags des jars) trouvé dans la barre, ou dans "
            "l'inventaire principal si le menu d'inventaire est ouvert et lu.",
            "Pour une pile de l'inventaire : key.inventory du profil résolu, curseur prouvé vide, case vide dans la "
            "barre ; sinon refus (hotbar_full : le refus donne le contenu des cases et l'agent local relance avec "
            "free_slot = la case à libérer, rangée dans l'inventaire principal ; item_not_found, no_suitable_tool "
            "(main vide : seulement si le bloc donne son objet à main nue d'après les tags et n'est pas incassable), "
            "tool_unknown, hotbar_unreadable, inventory_full, "
            "inventory_unreadable)."),
           "Au plus : key.inventory (ouverture), prise puis pose de la pile entière par clics gauches gardés "
           "(menu d'inventaire), Échap (fermeture), key.hotbar.N (choix de la case) ; chaque étape prouvée par une "
           "lecture distincte avant la suivante.",
           ("une seule tentative par étape", "aucun Maj + clic", "aucune touche numérique sous un menu (Q8)",
            "jamais la molette"),
           "L'objet voulu (ou le meilleur outil pour le bloc) est en main principale, l'inventaire est refermé.",
           "Lecture distincte postérieure : case choisie = case prévue, objet tenu concordant s'il est identifiable "
           "(sinon la lecture du menu juste avant la fermeture) ; vue de jeu retrouvée.",
           "Case attendue = fait ; toute entrée émise sans preuve = incertain, suspension, aucun renvoi ; une pile "
           "portée n'est jamais lâchée (laissée au joueur).",
           parameters=dict(INTERNAL_RULES["hold_item"][1]),
           limits={"numeric_keys": "seulement en vue de jeu ; refusées dans tout menu (Q8)",
                   "wheel": "jamais la molette", "shift_click": "jamais (équiperait une armure ou un bouclier)"}),
)}


def action_limits(name):
    """Limites déclarables dans ``capability_limits`` pour une action de la fiche (vide sinon)."""
    sheet = SHEETS.get(name)
    return dict(sheet.limits) if sheet is not None else {}


__all__ = [
    "PARK_TOLERANCE", "SHEETS", "ActionSheet", "Decision", "Effect", "EffectCheck", "Expectation", "FixedKeys",
    "MAX_UNREAD_SLOTS", "MaintenanceState", "Next", "ParkRefused", "StackExpectation", "TransferExpectation",
    "action_limits",
    "after_input", "arm_stack",
    "decide_f3_open", "decide_park", "decide_pause_exit", "make_planner", "observe_state", "plan_close",
    "plan_f3_open", "plan_for", "plan_open", "plan_park", "plan_pause_exit", "plan_pickup_stack", "plan_place_stack",
    "plan_sleep",
    "plan_transfer", "prepare_stack", "prepare_transfer", "reconcile", "resolve_transfer_source", "slot_contents",
    "verify_f3_open", "verify_parked", "verify_pause_exit", "verify_pickup", "verify_place", "verify_transfer",
]
