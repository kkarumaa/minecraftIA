"""Plans d'entrées du backend d'exécution par écran (lot E6.0, sections 2.1, 4 et 6.2 de docs/execution-ecran.md).

Logique pure, sans Windows ni entrée réelle : une action se traduit en un ``InputPlan`` (données immuables,
comparables aux étapes attendues) que ``runtime/screen_control.py`` (lot E6.1) rejouera sous garde. Ce module

- borne la durée du plan, le maintien de chaque entrée et la latence admise entre l'observation et l'entrée
  (décisions N1 à N12 : 500 ms pour les entrées de monde, 250 ms, 2 trames et 80 ms pour les clics de menu) ;
- analyse les entrées tenues : un plan sans appui non apparié, sans entrée restée enfoncée, et la liste de ce
  qu'il faut relâcher si l'exécution s'arrête après un nombre quelconque d'étapes ;
- résout les touches par raccourci effectif du profil client (``ClientProfile.key_codes``, codes physiques) ;
  une liaison inconnue refuse le plan (``InputRefused``), jamais de touche par défaut. Les touches fixes du jeu
  (Échap, F3, Maj de menu) sont déclarées une fois dans ``FixedKeys`` et surchargeables par configuration.

Le module ne contient aucune règle de décision d'action (voir ``screen_actions``) et n'importe jamais ``runtime/``.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

from .engine import MAX_AGE
from .screen_f3 import F3_KEY
from .screen_policy import ClickMotif, ScreenPolicy
from .screen_profile import (
    MOUSE_CODE_BASE,
    ClientProfile,
    ProfileReason,
    is_mouse_code,
    physical_key_code,
    split_key_code,
)
from .state import Uncertain

HARD_MAX_PLAN_SECONDS = 5.0  # miroir de MAX_SECONDS de runtime/minecraft_control.py (src n'importe pas runtime)
MIN_HOLD = 0.02  # s, durée minimale de maintien (miroir de la durée minimale du contrôleur)
LEFT_BUTTON = MOUSE_CODE_BASE  # bouton gauche : codes de souris du profil (MOUSE_CODE_BASE + indice)
RIGHT_BUTTON = MOUSE_CODE_BASE + 1

# Raccourcis jamais émis par un plan de touche : le clic gauche dans le monde (« Attaquer ») et les touches
# numériques (Q8 : aucun transfert par touche numérique).
WORLD_ATTACK_BINDING = "key.attack"
HOTBAR_PREFIX = "key.hotbar."


class InputRefused(Uncertain):
    """Plan refusé avant toute entrée ; ``code`` est le motif stable (``unknown_binding``, ``hold_too_long``…)."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class StepKind(StrEnum):
    KEY_DOWN = "key_down"
    KEY_UP = "key_up"
    BUTTON_DOWN = "button_down"
    BUTTON_UP = "button_up"
    MOVE_REL = "move_rel"  # déplacement relatif (counts de souris) étalé sur ``seconds``
    MOVE_TO = "move_to"  # déplacement absolu du curseur système, en pixels client
    WAIT = "wait"


class PlanScope(StrEnum):
    """Famille de seuil de fraîcheur de l'observation qui précède l'entrée (6.2 et N8)."""

    WORLD = "world"  # touches, regard, clic droit en monde, déplacement du curseur : 500 ms
    MENU = "menu"  # clics de menu : 250 ms, 2 trames, maintien de 80 ms


_DOWN = {StepKind.KEY_DOWN, StepKind.BUTTON_DOWN}
_UP = {StepKind.KEY_UP, StepKind.BUTTON_UP}


def _int(value):
    return type(value) is int


def _seconds(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


@dataclass(frozen=True)
class InputStep:
    """Une étape élémentaire. Seuls les champs de son ``kind`` sont renseignés (les autres restent nuls)."""

    kind: StepKind
    code: int | None = None  # touche (scancode | EXTENDED_FLAG) ou bouton (MOUSE_CODE_BASE + indice)
    dx: int = 0
    dy: int = 0
    point: tuple[int, int] | None = None
    seconds: float = 0.0  # WAIT : attente ; MOVE_REL : durée ; MOVE_TO : stabilisation (0 : défaut)

    def __post_init__(self):
        kind = self.kind
        if not isinstance(kind, StepKind):
            raise InputRefused("invalid_step", "Étape : type inconnu.")
        extras = {"code": self.code is not None, "move": bool(self.dx or self.dy),
                  "point": self.point is not None, "seconds": bool(self.seconds)}
        allowed = {StepKind.KEY_DOWN: {"code"}, StepKind.KEY_UP: {"code"}, StepKind.BUTTON_DOWN: {"code"},
                   StepKind.BUTTON_UP: {"code"}, StepKind.MOVE_REL: {"move", "seconds"},
                   StepKind.MOVE_TO: {"point", "seconds"}, StepKind.WAIT: {"seconds"}}[kind]
        if any(used and name not in allowed for name, used in extras.items()):
            raise InputRefused("invalid_step", f"Étape {kind.value} : champ étranger renseigné.")
        if kind in (StepKind.KEY_DOWN, StepKind.KEY_UP):
            if not _int(self.code) or self.code <= 0 or is_mouse_code(self.code):
                raise InputRefused("invalid_step", "Étape de touche : code de touche clavier attendu.")
            split_key_code(self.code)
        elif kind in (StepKind.BUTTON_DOWN, StepKind.BUTTON_UP):
            if not _int(self.code) or not is_mouse_code(self.code):
                raise InputRefused("invalid_step", "Étape de bouton : code de bouton de souris attendu.")
        elif kind is StepKind.MOVE_REL:
            if not (_int(self.dx) and _int(self.dy)) or (self.dx == 0 and self.dy == 0) or not _seconds(self.seconds):
                raise InputRefused("invalid_step", "Déplacement relatif : entiers non nuls et durée positive.")
        elif kind is StepKind.MOVE_TO:
            point = self.point
            if (not isinstance(point, tuple) or len(point) != 2 or not all(_int(v) and v >= 0 for v in point)):
                raise InputRefused("invalid_step", "Déplacement absolu : point client entier positif attendu.")
            if self.seconds and not _seconds(self.seconds):
                raise InputRefused("invalid_step", "Déplacement absolu : stabilisation positive attendue.")
        elif not _seconds(self.seconds):
            raise InputRefused("invalid_step", "Attente : durée positive attendue.")

    @property
    def duration(self):
        """Durée **propre** de l'étape : attente, déplacement relatif, ou stabilisation d'un déplacement absolu
        (la stabilisation par défaut de 50 ms du contrôleur n'est pas comptée : elle n'est pas déclarée par le plan)."""
        return float(self.seconds) if self.kind in (StepKind.WAIT, StepKind.MOVE_REL, StepKind.MOVE_TO) else 0.0


def key_down(code):
    return InputStep(StepKind.KEY_DOWN, code=code)


def key_up(code):
    return InputStep(StepKind.KEY_UP, code=code)


def button_down(code):
    return InputStep(StepKind.BUTTON_DOWN, code=code)


def button_up(code):
    return InputStep(StepKind.BUTTON_UP, code=code)


def wait(seconds):
    return InputStep(StepKind.WAIT, seconds=seconds)


def press(code):
    """Étape d'appui (touche ou bouton selon le code)."""
    return button_down(code) if is_mouse_code(code) else key_down(code)


def release(code):
    return button_up(code) if is_mouse_code(code) else key_up(code)


# ---------------------------------------------------------------------------------------------------
# Analyse des entrées tenues
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class HoldAnalysis:
    """Ce qu'un enchaînement d'étapes acquiert, tient et relâche ; ``errors`` vide si le plan est équilibré."""

    acquired: frozenset  # codes pressés au moins une fois
    still_held: frozenset  # codes encore tenus après la dernière étape
    max_hold: tuple  # (code, plus longue durée de maintien en s), triés par code
    duration: float  # s, somme des attentes et des déplacements
    held_after: tuple  # held_after[i] : codes tenus une fois l'étape i exécutée
    errors: tuple  # motifs : double_press, release_without_press, unreleased


def analyze_holds(steps):
    """Analyse pure d'une suite d'étapes : appuis appariés, durées de maintien, entrées restées tenues."""
    held, longest, errors = {}, {}, []
    acquired, after = set(), []
    clock = 0.0
    for step in steps:
        if step.kind in _DOWN:
            if step.code in held:
                errors.append("double_press")
            else:
                held[step.code] = clock
                acquired.add(step.code)
        elif step.kind in _UP:
            if step.code not in held:
                errors.append("release_without_press")
            else:
                longest[step.code] = max(longest.get(step.code, 0.0), clock - held.pop(step.code))
        clock += step.duration
        after.append(frozenset(held))
    if held:
        errors.append("unreleased")
    return HoldAnalysis(frozenset(acquired), frozenset(held), tuple(sorted(longest.items())), clock, tuple(after),
                        tuple(dict.fromkeys(errors)))


def held_after(steps, executed):
    """Codes à relâcher si l'exécution s'arrête après ``executed`` étapes (0 : rien n'est encore tenu)."""
    if type(executed) is not int or not 0 <= executed <= len(steps):
        raise InputRefused("invalid_step", "Nombre d'étapes exécutées hors du plan.")
    analysis = analyze_holds(steps)
    return frozenset() if executed == 0 else analysis.held_after[executed - 1]


def release_steps(codes):
    """Étapes de relâchement d'urgence : boutons de souris d'abord, puis touches (Maj après le clic)."""
    ordered = sorted(codes, key=lambda code: (not is_mouse_code(code), code))
    return tuple(release(code) for code in ordered)


# ---------------------------------------------------------------------------------------------------
# Bornes réglables
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class InputLimits:
    """Bornes de départ des décisions N1 à N12, à qualifier en jeu ; jamais au-dessus de ``MAX_AGE``."""

    world_max_age: float = 0.5  # N8 : âge de la trame de confirmation avant une entrée de monde
    menu_max_age: float = 0.25  # Q7 : capture -> appui d'un clic de menu
    menu_min_frames: int = 2  # Q7 : trames concordantes (lecture + confirmation)
    max_hold: float = 0.08  # s, maintien d'une touche ou d'un bouton
    tap_hold: float = 0.05  # s, maintien d'une impulsion par défaut
    max_modifier_hold: float = 0.3  # s, maintien d'un modificateur (Maj) qui entoure un clic
    modifier_settle: float = 0.03  # s, entre Maj et le clic, puis entre le clic et le relâchement de Maj
    max_plan_seconds: float = 2.0  # s, durée de tout plan (jamais plus de HARD_MAX_PLAN_SECONDS)
    look_max_counts: int = 12  # counts de souris par axe (RULES["look"])
    look_step_seconds: float = 0.01  # s par pas de déplacement relatif
    look_max_seconds: float = 0.12  # s, durée totale d'une impulsion de regard
    move_step_counts: int = 24  # counts de souris au plus par axe et par événement d'un mouvement de regard continu
    move_max_counts: int = 3600  # counts de souris par axe d'un mouvement continu (150 pas de 24 counts = 1,5 s)

    def __post_init__(self):
        times = (self.world_max_age, self.menu_max_age, self.max_hold, self.tap_hold, self.max_modifier_hold,
                 self.modifier_settle, self.max_plan_seconds, self.look_step_seconds, self.look_max_seconds)
        if (not all(_seconds(value) for value in times) or not _int(self.menu_min_frames)
                or self.menu_min_frames < 2 or not _int(self.look_max_counts) or self.look_max_counts < 1):
            raise InputRefused("invalid_limits", "Bornes d'entrée invalides : durées positives, au moins 2 trames.")
        if (not _int(self.move_step_counts) or self.move_step_counts < 1 or not _int(self.move_max_counts)
                or self.move_max_counts < self.move_step_counts
                or math.ceil(self.move_max_counts / self.move_step_counts) * self.look_step_seconds
                > self.max_plan_seconds + 1e-9):
            raise InputRefused("invalid_limits", "Bornes du mouvement de regard invalides (pas, amplitude, durée).")
        if (self.world_max_age > MAX_AGE or self.menu_max_age > self.world_max_age
                or not MIN_HOLD <= self.tap_hold <= self.max_hold <= self.max_modifier_hold
                or self.max_modifier_hold > self.max_plan_seconds or self.max_plan_seconds > HARD_MAX_PLAN_SECONDS
                or self.look_max_seconds > self.max_plan_seconds
                or self.look_step_seconds * self.look_max_counts > self.look_max_seconds + 1e-9):
            raise InputRefused("invalid_limits", "Bornes d'entrée incohérentes (âge au-dessus de MAX_AGE, maintien "
                                                 "plus long que le plan, regard plus long que sa borne…).")

    @classmethod
    def from_policy(cls, policy, **changes):
        """Bornes du clic de menu alignées sur la ``ScreenPolicy`` de la garde (même source de vérité)."""
        if not isinstance(policy, ScreenPolicy):
            raise InputRefused("invalid_limits", "Politique d'écran attendue.")
        base = {"menu_max_age": policy.max_capture_age, "menu_min_frames": policy.min_frames,
                "max_hold": policy.max_hold}
        base["tap_hold"] = min(cls.tap_hold, policy.max_hold)
        return cls(**{**base, **changes})


DEFAULT_LIMITS = InputLimits()


def require_fresh(scope, age, limits=DEFAULT_LIMITS, *, frames=None):
    """Refuse (``InputRefused('stale_input')``) si la trame de confirmation est trop vieille pour ``scope``.

    ``age`` : ``time.monotonic()`` de l'entrée moins ``captured_at`` de la trame de confirmation. Pour ``MENU``,
    ``frames`` (trames concordantes) est exigé et doit atteindre ``menu_min_frames``.
    """
    if not isinstance(scope, PlanScope) or not (type(age) in (int, float) and math.isfinite(age)):
        raise InputRefused("stale_input", "Fraîcheur : portée ou âge invalide.")
    limit = limits.menu_max_age if scope is PlanScope.MENU else limits.world_max_age
    if age < 0 or age > limit:
        raise InputRefused("stale_input", f"Trame de confirmation trop ancienne ou postdatée ({scope.value}).")
    if scope is PlanScope.MENU and (not _int(frames) or frames < limits.menu_min_frames):
        raise InputRefused("frames_insufficient", "Clic de menu : trames concordantes insuffisantes.")


# ---------------------------------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class InputPlan:
    """Suite bornée d'étapes d'entrée. Structurellement valide dès la construction : appuis appariés, tout relâché
    à la fin, durée ≤ ``max_seconds`` ≤ 5 s, modificateurs enveloppant les autres entrées. Les bornes réglables
    (maintien, durée) se vérifient par ``validate_plan``."""

    steps: tuple
    max_seconds: float
    label: str = ""
    scope: PlanScope = PlanScope.WORLD
    holds: frozenset | None = None  # codes acquis (calculé ; s'il est fourni, il doit lui être égal)
    modifiers: frozenset = frozenset()  # codes tenus plus longtemps que les autres, qui les entourent (Maj)

    def __post_init__(self):
        steps = tuple(self.steps)
        object.__setattr__(self, "steps", steps)
        if (not steps or not all(isinstance(step, InputStep) for step in steps) or not _seconds(self.max_seconds)
                or self.max_seconds > HARD_MAX_PLAN_SECONDS or not isinstance(self.scope, PlanScope)):
            raise InputRefused("invalid_plan", "Plan : étapes, durée maximale ou portée invalides.")
        analysis = analyze_holds(steps)
        if analysis.errors:
            raise InputRefused(analysis.errors[0], "Plan : entrées mal appariées (" + ", ".join(analysis.errors) + ").")
        if analysis.duration > self.max_seconds + 1e-9:
            raise InputRefused("plan_too_long", "Plan plus long que sa durée maximale.")
        if self.holds is not None and frozenset(self.holds) != analysis.acquired:
            raise InputRefused("invalid_plan", "Plan : entrées acquises déclarées différentes de celles des étapes.")
        object.__setattr__(self, "holds", analysis.acquired)
        object.__setattr__(self, "modifiers", frozenset(self.modifiers))
        if not self.modifiers <= analysis.acquired:
            raise InputRefused("invalid_plan", "Plan : modificateur absent des étapes.")
        if self.modifiers:
            self._check_modifiers()

    def _check_modifiers(self):
        """Un modificateur est pressé avant et relâché après toute autre entrée (Maj enveloppe le clic)."""
        first_other = last_other = None
        first_mod = last_mod = None
        for index, step in enumerate(self.steps):
            if step.kind in _DOWN | _UP:
                if step.code in self.modifiers:
                    first_mod = index if first_mod is None else first_mod
                    last_mod = index
                else:
                    first_other = index if first_other is None else first_other
                    last_other = index
        if first_other is not None and not (first_mod < first_other and last_other < last_mod):
            raise InputRefused("modifier_not_enclosing", "Le modificateur doit entourer les autres entrées.")

    @property
    def analysis(self):
        return analyze_holds(self.steps)

    @property
    def duration(self):
        return self.analysis.duration

    def held_after(self, executed):
        """Codes à relâcher si l'exécution s'arrête après ``executed`` étapes."""
        return held_after(self.steps, executed)

    def freshness_limit(self, limits=DEFAULT_LIMITS):
        return limits.menu_max_age if self.scope is PlanScope.MENU else limits.world_max_age


def validate_plan(plan, limits=DEFAULT_LIMITS):
    """Bornes réglables : durée ≤ ``max_plan_seconds`` et maintien ≤ ``max_hold`` (ou ``max_modifier_hold`` pour un
    modificateur). Renvoie le plan s'il les respecte, sinon ``InputRefused``."""
    if not isinstance(plan, InputPlan):
        raise InputRefused("invalid_plan", "Plan d'entrées attendu.")
    analysis = plan.analysis
    if plan.max_seconds > limits.max_plan_seconds or analysis.duration > limits.max_plan_seconds + 1e-9:
        raise InputRefused("plan_too_long", "Plan plus long que la borne de session.")
    for code, hold in analysis.max_hold:
        limit = limits.max_modifier_hold if code in plan.modifiers else limits.max_hold
        if hold > limit + 1e-9:
            raise InputRefused("hold_too_long", "Entrée tenue plus longtemps que la borne de maintien.")
    return plan


# ---------------------------------------------------------------------------------------------------
# Résolution des touches
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class FixedKeys:
    """Touches fixes du jeu, qui ne sont pas des raccourcis d'``options.txt`` : Échap, F3 et Maj de menu.

    Déclarées une fois ici, par nom de touche Minecraft, surchargeables par configuration (comme ``F3_KEY``) ;
    **à qualifier** sur 1.20.6 (docs/execution-ecran.md, section 9). Un nom non reconnu refuse l'entrée."""

    escape: str = "key.keyboard.escape"
    debug: str = F3_KEY
    shift: str = "key.keyboard.left.shift"
    resolver: Callable = field(default=physical_key_code, compare=False, repr=False)

    def code(self, which):
        names = {"escape": self.escape, "debug": self.debug, "shift": self.shift}
        if which not in names:
            raise InputRefused("unknown_binding", f"Touche fixe inconnue : {which}.")
        code = self.resolver(names[which]) if callable(self.resolver) else None
        if not _int(code) or code <= 0 or is_mouse_code(code):
            raise InputRefused("unknown_binding", f"Touche fixe {which} : nom de touche clavier non reconnu.")
        return code


DEFAULT_FIXED_KEYS = FixedKeys()


def resolve_binding(profile, action):
    """Code physique du raccourci effectif ``action`` (ex. ``key.use``) d'après ``options.txt``, ou refus.

    Jamais de défaut supposé : profil absent, raccourcis illisibles (``unknown_keys``) ou action absente de la
    table refusent l'entrée (``unknown_binding``)."""
    if not isinstance(profile, ClientProfile) or not isinstance(action, str):
        raise InputRefused("unknown_binding", "Profil client ou raccourci invalide.")
    if ProfileReason.UNKNOWN_KEYS in profile.reasons or not profile.key_codes.ok:
        raise InputRefused("unknown_binding", "Raccourcis du client inconnus (unknown_keys) : aucune entrée de jeu.")
    code = dict(profile.key_codes.value).get(action)
    if not _int(code) or code <= 0:
        raise InputRefused("unknown_binding", f"Raccourci {action} inconnu ou non lié : aucune entrée.")
    return code


# ---------------------------------------------------------------------------------------------------
# Constructeurs de plans
# ---------------------------------------------------------------------------------------------------

def _hold(hold, limits):
    hold = limits.tap_hold if hold is None else hold
    if not _seconds(hold) or hold < MIN_HOLD:
        raise InputRefused("hold_too_short", "Maintien trop court ou invalide.")
    if hold > limits.max_hold:
        raise InputRefused("hold_too_long", "Maintien plus long que la borne de maintien.")
    return hold


def plan_fixed_keytap(code, hold=None, *, label="", scope=PlanScope.WORLD, limits=DEFAULT_LIMITS):
    """Impulsion (appui, maintien, relâchement) d'une touche ou d'un bouton dont le code est déjà résolu."""
    if not _int(code) or code <= 0:
        raise InputRefused("unknown_binding", "Code de touche invalide.")
    hold = _hold(hold, limits)
    plan = InputPlan((press(code), wait(hold), release(code)), hold + limits.tap_hold, label, scope)
    return validate_plan(plan, limits)


def plan_keytap(profile, binding, hold=None, *, limits=DEFAULT_LIMITS):
    """Impulsion du raccourci effectif ``binding`` (ex. ``key.use``, ``key.inventory``) lu dans le profil.

    Refus explicite : liaison inconnue ; « Attaquer » et tout raccourci lié au bouton gauche (un clic gauche en
    monde est interdit) ; touches numériques (Q8). Le choix d'une case de la barre rapide passe par
    ``plan_hotbar_select`` (capacité interne ``select_hotbar``), jamais par ici."""
    if isinstance(binding, str) and binding.startswith(HOTBAR_PREFIX):
        raise InputRefused("number_key_refused", "Aucun transfert ni sélection par touche numérique (Q8).")
    if binding == WORLD_ATTACK_BINDING:
        raise InputRefused("world_click_forbidden", "Aucun clic d'attaque dans le monde.")
    code = resolve_binding(profile, binding)
    if code == LEFT_BUTTON:
        raise InputRefused("world_click_forbidden", "Le raccourci est lié au bouton gauche : refusé en monde.")
    return plan_fixed_keytap(code, hold, label=binding, limits=limits)


def plan_hotbar_select(profile, slot, *, limits=DEFAULT_LIMITS):
    """Impulsion de ``key.hotbar.<slot+1>`` (case ``slot`` de la barre rapide, 0..8) résolue dans le profil : jamais de
    défaut supposé (disposition AZERTY comprise : le code vient du profil), jamais la molette. Refus : ``slot`` non
    entier ou hors de 0..8 (``invalid_slot``), liaison inconnue, raccourci lié au bouton gauche. Portée « monde » :
    en menu, la touche numérique transférerait la pile survolée, d'où la précondition de vue de jeu côté moteur."""
    if not _int(slot) or not 0 <= slot <= 8:
        raise InputRefused("invalid_slot", "Case de la barre rapide : entier de 0 à 8 attendu.")
    code = resolve_binding(profile, f"{HOTBAR_PREFIX}{slot + 1}")
    if code == LEFT_BUTTON:
        raise InputRefused("world_click_forbidden", "Le raccourci est lié au bouton gauche : refusé en monde.")
    return plan_fixed_keytap(code, label="select_hotbar", scope=PlanScope.WORLD, limits=limits)


def motion_steps(dx, dy, count):
    """Deltas entiers dont les sommes sont exactes (même découpage que le contrôleur actuel)."""
    last_x = last_y = 0
    for i in range(1, count + 1):
        x, y = round(dx * i / count), round(dy * i / count)
        yield x - last_x, y - last_y
        last_x, last_y = x, y


def plan_pulse_look(dx, dy, *, profile=None, limits=DEFAULT_LIMITS):
    """Impulsion de regard : ``dx`` vers la droite, ``dy`` vers le bas, en counts de souris (|d| ≤ 12).

    Découpée en pas d'un count dominant par 10 ms (≤ 120 ms au total). Si ``profile`` est fourni, la sensibilité
    et l'entrée brute doivent être connues (Q5 : sinon le regard est retiré). Le sens obtenu dépend de
    ``invertYMouse`` : l'effet est toujours vérifié par F3, jamais supposé."""
    if not (_int(dx) and _int(dy)) or (dx == 0 and dy == 0):
        raise InputRefused("invalid_look", "Regard : deltas entiers non tous nuls attendus.")
    if abs(dx) > limits.look_max_counts or abs(dy) > limits.look_max_counts:
        raise InputRefused("look_too_large", f"Regard : |dx| et |dy| ≤ {limits.look_max_counts}.")
    if profile is not None:
        if not isinstance(profile, ClientProfile) or not (profile.mouse_sensitivity.ok and profile.raw_mouse_input.ok):
            raise InputRefused("unknown_mouse_settings", "Sensibilité ou entrée brute inconnue : regard retiré.")
    count = max(abs(dx), abs(dy))
    steps = tuple(InputStep(StepKind.MOVE_REL, dx=sx, dy=sy, seconds=limits.look_step_seconds)
                  for sx, sy in motion_steps(dx, dy, count))
    plan = InputPlan(steps, limits.look_max_seconds, "look", PlanScope.WORLD)
    return validate_plan(plan, limits)


def plan_smooth_look(dx, dy, *, profile=None, limits=DEFAULT_LIMITS):
    """Mouvement de regard **continu** (« Regard en un mouvement ») : ``dx`` vers la droite, ``dy`` vers le bas, en
    counts de souris, émis en quelques sous-pas rapprochés d'au plus ``limits.move_step_counts`` counts dominants,
    **sans lecture entre eux**. Le plan reste une seule action bornée : |d| ≤ ``limits.move_max_counts`` (refus
    ``look_too_large`` avant toute entrée), durée ``sous-pas * look_step_seconds`` ≤ ``max_plan_seconds`` ; la garde
    de l'exécuteur (focus, fichier d'arrêt, F8) joue avant et après **chaque** sous-pas. Mêmes exigences sur le
    profil que ``plan_pulse_look`` (sensibilité et entrée brute connues)."""
    if not (_int(dx) and _int(dy)) or (dx == 0 and dy == 0):
        raise InputRefused("invalid_look", "Regard : deltas entiers non tous nuls attendus.")
    if abs(dx) > limits.move_max_counts or abs(dy) > limits.move_max_counts:
        raise InputRefused("look_too_large", f"Regard : |dx| et |dy| ≤ {limits.move_max_counts}.")
    if profile is not None:
        if not isinstance(profile, ClientProfile) or not (profile.mouse_sensitivity.ok and profile.raw_mouse_input.ok):
            raise InputRefused("unknown_mouse_settings", "Sensibilité ou entrée brute inconnue : regard retiré.")
    count = math.ceil(max(abs(dx), abs(dy)) / limits.move_step_counts)
    steps = tuple(InputStep(StepKind.MOVE_REL, dx=sx, dy=sy, seconds=limits.look_step_seconds)
                  for sx, sy in motion_steps(dx, dy, count))
    plan = InputPlan(steps, count * limits.look_step_seconds, "look", PlanScope.WORLD)
    return validate_plan(plan, limits)


SNEAK_SETTLE = 0.1  # s : Sneak -> impulsion « utiliser », puis impulsion -> relâchement de Sneak ; à qualifier


def plan_use_sneaking(profile, hold=None, *, label="", limits=DEFAULT_LIMITS):
    """Impulsion de ``key.use`` **accroupi** (QP2 de docs/monde-poser.md : poser contre un bloc interactif) : la touche
    Sneak effective du profil (``key.sneak``, jamais codée en dur) est pressée, maintenue pendant l'impulsion
    « utiliser » (``key.use``, jamais le bouton gauche), puis relâchée **après** elle ; Sneak est un modificateur qui
    enveloppe
    l'impulsion, donc relâché par la garde des entrées même en cas d'échec ou de perte de focus. Refus : liaison
    inconnue, Sneak et « utiliser » sur la même touche, l'une des deux liée au bouton gauche."""
    use, sneak = resolve_binding(profile, "key.use"), resolve_binding(profile, "key.sneak")
    if LEFT_BUTTON in (use, sneak):
        raise InputRefused("world_click_forbidden", "Un raccourci est lié au bouton gauche : refusé en monde.")
    if use == sneak:
        raise InputRefused("invalid_plan", "Sneak et « utiliser » sont sur la même touche : impossible accroupi.")
    hold = _hold(hold, limits)
    settle = max(limits.modifier_settle, min(SNEAK_SETTLE, (limits.max_modifier_hold - hold) / 2))
    steps = (key_down(sneak), wait(settle), press(use), wait(hold), release(use), wait(settle), key_up(sneak))
    plan = InputPlan(steps, 2 * settle + hold + limits.tap_hold, label, PlanScope.WORLD, modifiers=frozenset({sneak}))
    return validate_plan(plan, limits)


def plan_move_to(point, size, *, label="move_to", limits=DEFAULT_LIMITS):
    """Déplacement absolu du curseur système vers ``point`` (pixels client), sans touche ni bouton."""
    if (not isinstance(point, (tuple, list)) or len(point) != 2 or not all(_int(v) for v in point)
            or not isinstance(size, (tuple, list)) or len(size) != 2 or not all(_int(v) and v > 0 for v in size)):
        raise InputRefused("point_outside", "Point ou taille de fenêtre invalide.")
    if not (0 <= point[0] < size[0] and 0 <= point[1] < size[1]):
        raise InputRefused("point_outside", "Le point visé est hors de la zone cliente.")
    plan = InputPlan((InputStep(StepKind.MOVE_TO, point=(point[0], point[1])),), limits.tap_hold, label,
                     PlanScope.WORLD)
    return validate_plan(plan, limits)


def _require_permission(permission):
    """``permission`` : résultat de ``click_permission`` ; seul ``(True, ClickMotif.ALLOWED)`` ouvre un plan de clic."""
    if (not isinstance(permission, tuple) or len(permission) != 2 or permission[0] is not True
            or permission[1] is not ClickMotif.ALLOWED):
        motif = permission[1] if isinstance(permission, tuple) and len(permission) == 2 else None
        known = isinstance(motif, ClickMotif) and motif is not ClickMotif.ALLOWED
        raise InputRefused(motif.value if known else "click_not_permitted",
                           "Un plan de clic n'existe que sous une garde du clic favorable.")


def plan_click(permission, hold=None, *, limits=DEFAULT_LIMITS):
    """Clic gauche de menu (bouton physique, indépendant de ``key.attack``) ; n'existe que sous garde du clic.

    Le curseur est déjà sur la case : ce plan ne déplace rien, car un déplacement après la garde l'invaliderait.
    L'appelant l'exécute dans la foulée de ``click_permission`` (≤ 250 ms de la trame de confirmation)."""
    _require_permission(permission)
    hold = _hold(hold, limits)
    plan = InputPlan((button_down(LEFT_BUTTON), wait(hold), button_up(LEFT_BUTTON)), hold + limits.tap_hold,
                     "click", PlanScope.MENU)
    return validate_plan(plan, limits)


def plan_shift_click(permission, fixed=DEFAULT_FIXED_KEYS, hold=None, *, limits=DEFAULT_LIMITS):
    """Maj maintenue, clic gauche, relâchement du clic **puis** de Maj (transfert simple, sans touche numérique)."""
    _require_permission(permission)
    shift = fixed.code("shift")
    hold = _hold(hold, limits)
    steps = (key_down(shift), wait(limits.modifier_settle), button_down(LEFT_BUTTON), wait(hold),
             button_up(LEFT_BUTTON), wait(limits.modifier_settle), key_up(shift))
    plan = InputPlan(steps, 2 * limits.modifier_settle + hold + limits.tap_hold, "shift_click", PlanScope.MENU,
                     modifiers=frozenset({shift}))
    return validate_plan(plan, limits)


__all__ = [
    "DEFAULT_FIXED_KEYS", "DEFAULT_LIMITS", "HARD_MAX_PLAN_SECONDS", "LEFT_BUTTON", "MIN_HOLD", "RIGHT_BUTTON",
    "FixedKeys", "HoldAnalysis", "InputLimits", "InputPlan", "InputRefused", "InputStep", "PlanScope",
    "StepKind", "analyze_holds", "button_down", "button_up", "held_after", "key_down", "key_up", "motion_steps",
    "plan_click", "plan_fixed_keytap", "plan_hotbar_select", "plan_keytap", "plan_move_to", "plan_pulse_look",
    "plan_shift_click", "plan_smooth_look", "plan_use_sneaking", "press", "release", "release_steps", "require_fresh",
    "resolve_binding", "SNEAK_SETTLE", "validate_plan", "wait",
]
