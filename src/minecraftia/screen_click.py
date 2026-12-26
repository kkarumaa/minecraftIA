"""Séquenceur du clic de menu gardé (lot E6.3, Q7 et 3.7 de docs/execution-ecran.md).

Logique pure, sans Windows : les trames, le déplacement du curseur et l'exécution du plan de clic sont **injectés**
(``runtime/screen_control.py`` les fournit). Le séquenceur enchaîne la garde exigée par ``click_permission`` en
**un seul passage du pointeur** (10.77 de docs/execution-ecran.md) :

    lecture complète curseur garé (``ScreenRead``, trame de référence) < **un** déplacement vers la case
    < trame survolée (surbrillance contre la référence, infobulle si exigée) < seconde trame survolée, sans déplacement
    < ``click_permission`` < plan de clic (appui tenu <= 80 ms, relâchement)

Garanties, testées en simulation :

- aucun clic n'est émis sans la référence garée (la lecture elle-même, curseur hors de la case) et au moins deux
  trames survolées concordantes, la dernière datant de 250 ms au plus au moment de l'appui, montrant le même menu
  ouvert, la même case et la même vignette ; chaque trame survolée montre l'intérieur de la case de la référence sous
  le voile mesuré (``hovered_slot_thumbnail``), donc la même pile, sans infobulle ni objet qui la recouvre ;
- **aucun déplacement du curseur après la garde** : le plan de clic ne contient ni ``MOVE_TO`` ni ``MOVE_REL`` ;
  la trame que l'exécuteur prend lui-même juste avant l'appui est contrôlée à son tour (``confirm``) ;
- l'infobulle, quand l'appelant l'exige (``tooltip``), est lue sur la première trame survolée du même passage ; absente,
  elle est attendue sur de nouvelles trames **sans déplacer** le pointeur, dans une borne de temps et de trames ;
- tout doute refuse sans entrée de clic (interface changée, trame trop ancienne, vignette modifiée, case
  différente, curseur hors de la case), avec un motif stable (``ClickMotif.value``) ;
- le relâchement après échec est celui de l'exécuteur (``ScreenInputs.run``) ;
- le séquenceur **ne conclut jamais** sur l'effet : il rend un ``ClickAttempt`` dont la preuve exige une lecture
  distincte (postérieure à la trame de garde et à la fin de l'entrée), et ne renvoie jamais de second clic.

Le module n'importe jamais ``runtime/``.
"""

import dataclasses
import math
import time
from dataclasses import dataclass

from .engine import MAX_AGE, Stopped
from .screen_actions import PARK_TOLERANCE, Expectation
from .screen_contracts import CapturedFrame
from .screen_icons import has_tooltip_frame
from .screen_input import (
    DEFAULT_FIXED_KEYS,
    DEFAULT_LIMITS,
    InputRefused,
    plan_click,
    plan_move_to,
    plan_shift_click,
)
from .screen_layout import DEFAULT_TEMPLATES
from .screen_menus import (
    CARRIED_TOLERANCE,
    carried_zone,
    hovered_slot_thumbnail,
    hovered_target,
    read_confirmation,
    )
from .screen_menus import DEFAULT_STYLE as DEFAULT_MENU_STYLE
from .screen_observation import Interface
from .screen_policy import ClickMotif, ScreenPolicy, click_permission, menu_acceptance
from .screen_profile import ClientProfile
from .screen_reader import ScreenRead, reference_confirmation
from .state import Uncertain

HOVER_SETTLE = 0.02  # s, entre la fin d'un déplacement et la trame qui doit montrer le survol (à qualifier)
TOOLTIP_WAIT = 0.5  # s au plus d'attente d'une infobulle pas encore affichée, pointeur immobile (à qualifier en jeu)
TOOLTIP_FRAMES = 6  # trames survolées supplémentaires au plus pendant cette attente


class TooltipPending(Exception):
    """Levée par le contrôle d'infobulle de ``ClickSequencer.click`` : aucune infobulle n'est encore visible sur la
    trame survolée. Le séquenceur attend alors sur de nouvelles trames, sans déplacer le pointeur."""


@dataclass(frozen=True)
class ClickAttempt:
    """Ce que le séquenceur a émis. La preuve de l'effet vient d'une lecture **distincte** de celle-ci : le
    séquenceur ne conclut pas. ``after_seq`` : trame de confirmation prise par l'exécuteur juste avant l'appui ;
    ``ended_at`` : fin réelle de l'entrée (même partielle)."""

    label: str
    slot: int
    point: tuple
    shift: bool
    fingerprint: str
    frames: int  # trames concordantes (lecture + trames survolées distinctes) au moment de la garde
    after_seq: int
    started_at: float
    ended_at: float
    frame_age: float  # s, âge de la trame de garde à la première entrée

    def expectation(self, settle=0.0):
        """``Expectation`` de ``screen_actions`` : lecture postérieure à la garde et à la fin de l'entrée."""
        if type(settle) not in (int, float) or not math.isfinite(settle) or settle < 0:
            raise InputRefused("invalid_check", "Stabilisation invalide.")
        return Expectation(self.label, self.after_seq, self.ended_at + settle, fingerprint=self.fingerprint,
                           point=self.point)


@dataclass(frozen=True)
class HoverFrame:
    """Résultat d'un survol (lot ID4) : la trame **distincte** prise après le déplacement, curseur prouvé sur la case
    (``frame.cursor``). Aucun bouton n'a été pressé. ``covered`` : le menu n'était plus établi sur cette trame à cause
    d'une infobulle (garde encadrée de ``ClickSequencer.hover``) ; ``tooltip`` est alors le nom déjà lu sur elle, que
    l'appelant ne doit retenir qu'après avoir revérifié le menu sur la trame garée qui suit le retour."""

    slot: int
    point: tuple
    frame: CapturedFrame
    tooltip: object = None
    covered: bool = False


@dataclass(frozen=True)
class ClickOutcome:
    attempt: ClickAttempt
    report: object  # compte rendu de l'exécuteur (``InputReport``)
    permission: tuple


def proof_is_distinct(attempt, observation, settle=0.0):
    """Une lecture n'est une preuve que si elle est strictement postérieure à la trame de garde et à la fin de
    l'entrée (+ stabilisation) : ``observation.seq`` et ``captured_at`` (trame la plus ancienne dont elle dépend)."""
    return (isinstance(attempt, ClickAttempt) and type(observation.seq) is int and observation.seq > attempt.after_seq
            and type(observation.captured_at) in (int, float)
            and observation.captured_at > attempt.ended_at + settle)


def _refuse(motif, message):
    code = motif.value if isinstance(motif, ClickMotif) else str(motif)
    return InputRefused(code, message)


def _require(permission, failures=()):
    allowed, motif = permission
    if allowed is not True or motif is not ClickMotif.ALLOWED:
        detail = f" ({'; '.join(failures)})" if failures else ""
        raise _refuse(motif, f"Clic refusé par la garde : {getattr(motif, 'value', motif)}{detail}.")


class ClickSequencer:
    """Garde et émission d'un clic de case.

    ``grab(not_before=...)`` rend un ``CapturedFrame`` ; ``move(plan)`` exécute un plan de déplacement absolu du
    curseur système (``plan_move_to``, pixels client) et rend quand il est terminé ;
    ``move(plan, confirm=...)`` vérifie aussi la trame d'avant l'entrée pour les déplacements d'identification
    et rend son numéro de trame dans le compte rendu (``frame_seq``) ;
    ``press(plan, frames=..., confirm=...)`` exécute le plan de clic et rend son compte rendu (``completed``,
    ``started_at``, ``ended_at``, ``frame_seq``, ``frame_age``) ou lève ``InputRefused``
    (avec ``emitted`` si une entrée a eu lieu). ``clock`` : ``time.monotonic``."""

    def __init__(self, profile, policy, *, grab, move, press, clock=time.monotonic, limits=DEFAULT_LIMITS,
                 fixed=DEFAULT_FIXED_KEYS, style=DEFAULT_MENU_STYLE, templates=DEFAULT_TEMPLATES,
                 hover_settle=HOVER_SETTLE, max_read_age=MAX_AGE, tooltip_wait=TOOLTIP_WAIT,
                 tooltip_frames=TOOLTIP_FRAMES):
        if (not isinstance(profile, ClientProfile) or not isinstance(policy, ScreenPolicy)
                or not all(callable(item) for item in (grab, move, press, clock))
                or type(hover_settle) not in (int, float) or not math.isfinite(hover_settle) or hover_settle < 0
                or type(max_read_age) not in (int, float) or not 0 < max_read_age <= MAX_AGE
                or type(tooltip_wait) not in (int, float) or not math.isfinite(tooltip_wait) or tooltip_wait < 0
                or type(tooltip_frames) is not int or tooltip_frames < 0):
            raise InputRefused("invalid_click", "Séquenceur : profil, politique, collaborateurs ou bornes invalides.")
        if not policy.require_parked_recheck:
            raise InputRefused("policy_not_strict", "Le clic exige la relecture curseur garé (ScreenPolicy.strict).")
        self.profile, self.policy, self.limits, self.fixed = profile, policy, limits, fixed
        self.grab, self.move, self.press, self.clock = grab, move, press, clock
        self.style, self.templates = style, templates
        self.hover_settle, self.max_read_age = hover_settle, max_read_age
        self.tooltip_wait, self.tooltip_frames = tooltip_wait, tooltip_frames
        self._proof_failures = []
        self._moved = False  # le pointeur a quitté sa position de départ pendant ``click``

    # -- API ---------------------------------------------------------------------------------------------

    def click(self, read, index, *, shift=False, label=None, verify_carried=False, tooltip=None):
        """Garde puis clic gauche (Maj + clic si ``shift``) sur la case ``index`` de la lecture ``read`` (lecture
        complète curseur garé). Rend un ``ClickOutcome`` ou lève ``InputRefused`` (``InputAborted`` après une entrée
        interrompue, avec l'attribut ``attempt``) ; jamais de seconde tentative.

        **Un seul passage du pointeur** : la trame de référence est celle de ``read`` (curseur hors de la case, déjà
        prouvée par ``_precheck``) ; le pointeur va sur la case une fois et y reste jusqu'à l'appui. L'âge maximal
        (``max_capture_age``) ne s'applique qu'aux trames de décision (la dernière trame survolée et la trame de
        l'exécuteur) ; l'âge de la référence est borné par ``max_read_age`` au départ, et son lien avec chaque trame
        survolée est la comparaison pixel à pixel de la case sous le voile mesuré (une case changée depuis la lecture
        refuse sans clic).

        ``tooltip(frame)`` (facultatif) contrôle l'infobulle de la case sur la première trame survolée : il rend s'il
        confirme, lève ``TooltipPending`` si aucune infobulle n'est encore visible (attente bornée sur de nouvelles
        trames, pointeur immobile) ou ``InputRefused`` pour refuser."""
        cell, center = self._precheck(read, index)
        self._moved = False
        try:
            return self._click_pass(read, index, cell, center, shift=shift, label=label, verify_carried=verify_carried,
                                    tooltip=tooltip)
        except InputRefused as error:
            # Un refus après le déplacement laisse le pointeur sur la case : l'appelant doit le regarer.
            if self._moved or getattr(error, "emitted", False):
                error.moved = True
            raise

    def _click_pass(self, read, index, cell, center, *, shift, label, verify_carried, tooltip):
        observation = read.observation
        self._proof_failures = []
        size = observation.window.size
        reference = read.reference
        parked = reference_confirmation(read, index)
        carried = read.cursor.client_xy if self._carries_a_stack(observation) else None
        hovered = self._look_at(center, cell, size)
        if verify_carried:
            self._verify_carried_reference(read, hovered)
        first_confirmation, _ = self._hovered(hovered, reference, cell, index, carried)
        if tooltip is not None:
            hovered, first_confirmation = self._read_tooltip(tooltip, hovered, first_confirmation, read, cell, index,
                                                             carried)
        # Tout le travail sur les trames antérieures précède la dernière capture : en direct, le faire après la
        # vieillissait au-delà de ``max_capture_age`` (312 ms mesurés) et la garde refusait toujours.
        last = self._cursor_frame(cell, after_seq=hovered.seq, settle=False)
        last_confirmation, hovered_reading = self._hovered(last, reference, cell, index, carried)
        confirmations = [parked, first_confirmation, last_confirmation]
        try:
            target = self._target(hovered_reading, read, index, last_confirmation.thumbnail)
        except Uncertain as error:
            motif = self._target_motif(observation, confirmations[-1])
            raise _refuse(motif, f"Case non vérifiable sur la dernière trame : {error}") from error
        hold = self.limits.tap_hold
        permission = click_permission(observation, last.cursor, self.clock(), self.policy, profile=self.profile,
                                      current_window=last.window, confirmations=tuple(confirmations), target=target,
                                      hold=hold)
        _require(permission, self._proof_failures)
        plan = (plan_shift_click(permission, self.fixed, hold, limits=self.limits) if shift
                else plan_click(permission, hold, limits=self.limits))
        name = label or plan.label
        frames = len(confirmations)  # la lecture + les trames distinctes (la référence est la lecture elle-même)

        def confirm(frame):
            """Dernier contrôle, sur la trame que l'exécuteur prend lui-même juste avant l'appui."""
            final, _ = self._hovered(frame, reference, cell, index, carried)
            _require(click_permission(observation, frame.cursor, self.clock(), self.policy, profile=self.profile,
                                      current_window=frame.window, confirmations=(*confirmations, final),
                                      target=target, hold=hold), self._proof_failures)

        def attempt(report=None, error=None):
            ended = report.ended_at if report is not None else error.ended_at
            return ClickAttempt(name, index, center, bool(shift), observation_fingerprint(read), frames,
                                report.frame_seq if report is not None else last.seq,
                                report.started_at if report is not None else ended, ended,
                                report.frame_age if report is not None else 0.0)
        try:
            report = self.press(plan, frames=frames, confirm=confirm)
        except InputRefused as error:
            if getattr(error, "emitted", False):  # entrée émise, même partielle : la tentative est consommée
                error.attempt = attempt(error=error)
            raise
        return ClickOutcome(attempt(report=report), report, permission)

    def _read_tooltip(self, tooltip, hovered, confirmation, read, cell, index, carried):
        """Contrôle d'infobulle sur la trame survolée ``hovered`` ; attend une infobulle absente sur de nouvelles
        trames, **sans déplacer le pointeur**, au plus ``tooltip_wait`` s et ``tooltip_frames`` trames. Rend la trame et
        la confirmation sur lesquelles l'infobulle est confirmée. Une trame survolée dont la case n'est pas prouvée
        n'est pas lue : la garde refusera plus loin (``confirmation.thumbnail`` vide)."""
        deadline = self.clock() + self.tooltip_wait
        waited = 0
        while True:
            if confirmation.thumbnail is None:
                return hovered, confirmation
            try:
                tooltip(hovered)
                return hovered, confirmation
            except TooltipPending as pending:
                if waited >= self.tooltip_frames or self.clock() >= deadline:
                    raise InputRefused("tooltip_unreadable",
                                       f"Infobulle absente après attente : {pending}") from pending
            waited += 1
            hovered = self._cursor_frame(cell, after_seq=hovered.seq, settle=False)
            confirmation, _ = self._hovered(hovered, read.reference, cell, index, carried)

    def hover(self, read, index, *, covered_name=None):
        """Survole la case ``index`` de ``read`` (lecture complète curseur garé) : **un seul** déplacement du pointeur,
        aucun bouton, puis une trame distincte où le curseur est prouvé sur la case (lot ID4, S3 : lecture de
        l'infobulle). Mêmes préconditions que le clic (menu accepté, case vérifiée et lue, lecture récente, curseur
        garé hors de la case, point de stationnement) plus un **curseur vide prouvé** : une pile portée suivrait le
        pointeur et masquerait la case. Un refus après un déplacement effectué ou incertain porte ``emitted`` :
        l'appelant doit tenter de regarer. Il lit l'infobulle sur la trame rendue puis regare le pointeur.

        ``covered_name(frame)`` (facultatif) rend le champ du nom d'infobulle lu sur une trame. Sans lui, ou s'il ne
        lit rien, une trame de survol où le menu n'est plus établi est refusée (``hover_menu_changed``). Avec lui,
        elle est acceptée seulement si le menu était établi sur la trame d'avant le déplacement (garde de
        ``_move_in_menu``, toujours stricte), si la fenêtre est la même, si le curseur est visible sur la case,
        si l'interface de la trame est lue comme le menu attendu (même géométrie) ou inconnue, et si un cadre
        d'infobulle unique, entièrement vérifié, donne le nom : ``HoverFrame.covered`` est alors vrai. L'appelant
        doit encore revérifier le menu inchangé après le retour (``leave`` puis lecture garée)."""
        cell, center = self._precheck(read, index, hovering=True)
        cursor_empty = read.observation.menu.cursor_empty
        if not cursor_empty.ok or cursor_empty.value is not True:
            raise InputRefused("cursor_not_empty", "Survol : curseur vide non prouvé (pile portée ou état inconnu).")
        move = self._move_in_menu(read, index, center)
        try:
            frame = self._cursor_frame(cell, after_seq=move.frame_seq)
            tooltip = self._confirm_hover_menu(frame, read, index, covered_name=covered_name)
            try:
                hovered_slot_thumbnail(frame.frame, read.reference, cell, read.interface.layout.scale,
                                       style=self.style)
            except Uncertain as error:
                # Menu du joueur, aucun clic à suivre : une icône animée (prismarine, vu en jeu) change toute seule.
                # Le curseur prouvé sur la case et le nom d'infobulle suffisent ; l'appelant recompte la case.
                if read.observation.interface.value is not Interface.INVENTORY:
                    raise InputRefused("hover_slot_changed", str(error)) from error
        except Stopped:
            raise
        except Uncertain as error:
            refused = InputRefused(getattr(error, "code", "observation_failed"), str(error))
            refused.emitted = True
            raise refused from error
        return HoverFrame(index, center, frame, tooltip, tooltip is not None)

    def leave(self, read, index):
        """Regare le pointeur après un survol de la case ``index`` : **un seul** déplacement vers le point de
        stationnement de ``read``, puis une trame distincte où le curseur est prouvé au point attendu (lot ID4).
        La garde avant déplacement s'appuie sur la géométrie du menu : l'infobulle peut cacher le titre et des cases.
        Si une grande infobulle recouvre assez du menu pour qu'il ne soit plus établi sur cette trame, le retour reste
        permis tant que la fenêtre est la même, que le curseur est visible sur la case survolée et qu'un cadre
        d'infobulle explique l'écart (``_tooltip_hides_menu``) : un pointeur laissé sur la case ferait refuser tous
        les survols suivants. Aucun bouton, aucune touche. Rend la trame."""
        layout = getattr(getattr(read, "interface", None), "layout", None)
        point = getattr(read, "parking_point", None)
        if (layout is None or type(index) is not int or not 0 <= index < len(layout.slots) or point is None
                or len(point) != 2):
            raise InputRefused("invalid_click", "Regarage : lecture, case ou point de stationnement invalides.")
        cell, size = layout.slots[index], read.observation.window.size
        if cell.contains(tuple(point)) or not (0 <= point[0] < size[0] and 0 <= point[1] < size[1]):
            raise _refuse(ClickMotif.PARKED_RECHECK_MISSING, "Point de stationnement absent ou sur la case.")
        # Aucun contrôle d'âge de ``read`` ici : le pointeur doit quitter la case même si le survol a pris du temps.
        move = self._move_in_menu(read, index, point, leaving=True)
        frame = self._cursor_frame(cell, parked=True, after_seq=move.frame_seq)
        if any(abs(actual - expected) > PARK_TOLERANCE
               for actual, expected in zip(frame.cursor.client_xy, point, strict=True)):
            raise _refuse(ClickMotif.PARKED_RECHECK_MISSING, "Le curseur n'a pas atteint le point de stationnement.")
        return frame

    # -- étapes ------------------------------------------------------------------------------------------

    def _precheck(self, read, index, *, hovering=False):
        """Refus sans aucun déplacement : lecture, case, menu et curseur garé de départ. ``hovering`` : survol sans
        bouton, admis aussi dans le menu du joueur (sans titre à accepter : ses cases vérifiées l'établissent)."""
        if not isinstance(read, ScreenRead) or type(index) is not int:
            raise InputRefused("invalid_click", "Lecture complète et indice de case entiers attendus.")
        observation = read.observation
        if self.clock() - observation.captured_at > self.max_read_age:
            raise InputRefused("stale_observation", "Lecture trop ancienne : relire avant de viser une case.")
        interface = observation.interface
        own = hovering and interface.ok and interface.value is Interface.INVENTORY
        if not interface.ok or interface.value is not self.policy.expected_interface and not own:
            raise _refuse(ClickMotif.INTERFACE_NOT_EXPECTED, "Le menu attendu n'est pas lu ouvert.")
        if observation.menu is None or observation.interface.value is Interface.WORLD:
            raise _refuse(ClickMotif.WORLD_CLICK_FORBIDDEN, "Aucun clic de case sans menu lu.")
        accepted, motif = (True, None) if own else menu_acceptance(observation.menu, self.profile, self.policy)
        if not accepted:
            raise _refuse(motif, "Menu non accepté : aucun clic.")
        layout = read.interface.layout
        if layout is None or not 0 <= index < len(layout.slots) or not layout.verified[index]:
            raise InputRefused("slot_unverified", "Case non vérifiée sur la lecture garée : aucun clic.")
        cell = layout.slots[index]
        if read.interface.thumbnails.get(index) is None:
            raise InputRefused("slot_unverified", "Vignette de la case non lue : aucun clic.")
        if read.reference is None:
            raise _refuse(ClickMotif.PARKED_RECHECK_MISSING, "Trame de référence garée absente de la lecture.")
        cursor = read.cursor
        if not cursor.showing or cursor.client_xy is None or cell.contains(cursor.client_xy):
            raise _refuse(ClickMotif.PARKED_RECHECK_MISSING,
                          "La lecture n'a pas été faite curseur garé hors de la case.")
        point = read.parking_point
        if (point is None or len(point) != 2 or cell.contains(tuple(point))
                or not (0 <= point[0] < observation.window.size[0] and 0 <= point[1] < observation.window.size[1])):
            raise _refuse(ClickMotif.PARKED_RECHECK_MISSING, "Point de stationnement absent ou sur la case.")
        return cell, cell.center

    @staticmethod
    def _carries_a_stack(observation):
        """Vrai si la lecture garée a **prouvé** une pile portée (``cursor_empty`` lu faux) : la preuve de la case
        survolée est alors celle de ``carried_slot_thumbnail``. Un état non prouvé garde la preuve sans pile portée,
        qu'une pile dessinée sur la case met en échec (refus)."""
        field = observation.menu.cursor_empty
        return bool(field.ok and field.value is False)

    def _verify_carried_reference(self, read, hovered):
        """Pile portée à poser : la référence est la lecture préparée elle-même ; le pointeur survolant la case ne doit
        pas recouvrir le fond de la pile garée sur cette référence (sinon le fond serait celui du survol)."""
        scale = read.interface.layout.scale
        expected = carried_zone(read.cursor.client_xy, scale)
        hover = carried_zone(hovered.cursor.client_xy, scale)
        margin = CARRIED_TOLERANCE * scale
        if (expected.x < hover.right + margin and hover.x - margin < expected.right
                and expected.y < hover.bottom + margin and hover.y - margin < expected.bottom):
            raise _refuse(ClickMotif.PARKED_RECHECK_MISSING, "Fond de la pile garée recouvert pendant le survol.")

    def _hovered(self, captured, reference, cell, index, carried=None):
        """Confirmation et géométrie d'une trame survolée. La vignette est celle de la case **vérifiée** sous le voile
        (lecture stricte de la seule case survolée) ; vignette ``None`` si la preuve échoue : la garde refuse alors.
        ``carried`` : position client du pointeur sur la référence garée quand une pile est portée (pose : case vide
        recouverte de la pile lue sur la référence, voir ``carried_slot_thumbnail``)."""
        item, reading = read_confirmation(captured, self.profile, index, style=self.style, templates=self.templates)
        try:
            thumbnail = hovered_slot_thumbnail(
                captured.frame, reference, cell, self.profile.gui_scale.value, style=self.style,
                carried=None if carried is None else (carried, captured.cursor.client_xy))
        except Uncertain as error:
            self._proof_failures.append(str(error))
            thumbnail = None
        return dataclasses.replace(item, cursor_xy=captured.cursor.client_xy, thumbnail=thumbnail), reading

    def _target(self, hovered_reading, read, index, thumbnail):
        """``ClickTarget`` : vignette survolée vérifiée et vignette de la même case sur la lecture garée de
        référence. ``Uncertain`` si le menu ou la géométrie diffèrent entre les deux lectures."""
        target = hovered_target(hovered_reading, index, thumbnail)
        parked = read.interface
        if (parked.menu is None or parked.layout is None or parked.menu.fingerprint != hovered_reading.menu.fingerprint
                or tuple(slot.center for slot in parked.menu.slots)
                != tuple(slot.center for slot in hovered_reading.menu.slots)):
            raise Uncertain("La lecture garée et la lecture survolée ne décrivent pas le même menu.")
        parked_thumbnail = parked.thumbnails.get(index)
        if parked_thumbnail is None or not parked.layout.verified[index]:
            raise Uncertain("Case non vérifiée sur la lecture garée : aucun clic ne peut la viser.")
        return dataclasses.replace(target, parked_thumbnail=parked_thumbnail)

    def _target_motif(self, observation, last):
        """Pourquoi la case n'a pu être visée : interface fermée, autre menu, ou case illisible (contenu changé)."""
        if last.interface is not self.policy.expected_interface:
            return ClickMotif.INTERFACE_CLOSED
        if last.menu_fingerprint != observation.menu.fingerprint:
            return ClickMotif.FRAMES_DISCORDANT
        return ClickMotif.CONTENT_CHANGED

    def _look_at(self, point, cell, size, *, parked=False):
        """Déplace le curseur au point demandé, puis prend une trame postérieure au déplacement ; refuse si le curseur
        n'est pas là où il doit être (sur la case, ou hors d'elle pour la relecture garée)."""
        self.move(plan_move_to(tuple(point), size, label="click_move", limits=self.limits))
        self._moved = True
        return self._cursor_frame(cell, parked=parked)

    def _move_in_menu(self, read, index, point, *, leaving=False):
        plan = plan_move_to(tuple(point), read.observation.window.size, label="click_move", limits=self.limits)
        return self.move(plan, confirm=lambda frame: self._confirm_hover_menu(frame, read, index, leaving=leaving))

    def _confirm_hover_menu(self, frame, read, index, *, leaving=False, covered_name=None):
        """Garde d'un déplacement du survol. ``leaving`` : retour au stationnement après un survol déjà émis, où le
        menu peut être caché par l'infobulle. ``covered_name`` : trame de survol (voir ``hover``) où une infobulle qui
        masque le menu est admise si son nom se lit. Rend ``None``, ou le champ du nom dans ce dernier cas. Le
        déplacement aller exige toujours le menu établi (ni ``leaving`` ni ``covered_name``)."""
        check, _ = read_confirmation(frame, self.profile, index, style=self.style, templates=self.templates)
        window, menu = read.observation.window, read.observation.menu
        if (not window.same_window(check.window) or check.window.dpi != window.dpi
                or not check.window.foreground or check.window.minimized):
            raise InputRefused("hover_window_changed", "La fenêtre a changé depuis la lecture garée.")
        if (check.interface is not read.observation.interface.value or check.menu_fingerprint != menu.fingerprint
                or check.slot_centers != tuple(slot.center for slot in menu.slots)):
            if leaving and self._tooltip_hides_menu(frame, read, index, check):
                return None
            if covered_name is not None:
                tooltip = self._covered_tooltip(frame, read, index, check, covered_name)
                if tooltip is not None:
                    return tooltip
            raise InputRefused("hover_menu_changed", "Le menu de départ n'est plus établi sur la trame de garde.")
        return None

    def _covered_tooltip(self, frame, read, index, check, covered_name):
        """Nom lu sur une trame de survol où une infobulle masque le menu, ou ``None`` (refus). Plus strict que le
        retour : en plus des preuves de ``_tooltip_hides_menu`` (curseur visible sur la case, interface attendue ou
        inconnue, cadre d'infobulle), une géométrie lue doit être celle du menu de départ, et le nom doit se lire sur
        un cadre unique entièrement vérifié (``covered_name``)."""
        menu = read.observation.menu
        if (check.menu_fingerprint not in ("", menu.fingerprint)
                or check.slot_centers not in ((), tuple(slot.center for slot in menu.slots))
                or not self._tooltip_hides_menu(frame, read, index, check)):
            return None
        try:
            tooltip = covered_name(frame)
        except Stopped:
            raise
        except Uncertain:
            return None
        if not getattr(tooltip, "ok", False) or not tooltip.value:
            return None
        return tooltip

    def _tooltip_hides_menu(self, frame, read, index, check):
        """Le menu n'est plus établi sur la trame de garde du retour **à cause d'une infobulle** : le curseur visible
        est encore sur la case survolée, l'interface n'est pas lue comme autre chose (monde, pause, autre écran) et
        un cadre d'infobulle se voit près du curseur. Sans ces trois preuves : refus, comme avant."""
        cursor = frame.cursor
        layout = read.interface.layout
        if (not cursor.showing or cursor.client_xy is None or layout is None
                or not layout.slots[index].contains(cursor.client_xy)
                or check.interface not in (read.observation.interface.value, Interface.UNKNOWN)):
            return False
        return has_tooltip_frame(frame.frame, tuple(cursor.client_xy), layout.scale)

    def _cursor_frame(self, cell, *, parked=False, after_seq=None, settle=True):
        """Trame distincte prise après un déplacement (``settle`` : délai de stabilisation du survol) ou, pointeur
        immobile (``settle=False``), une trame plus récente que ``after_seq`` prise à partir de maintenant."""
        not_before = self.clock() + (self.hover_settle if settle else 0.0)
        frame = self.grab(not_before=not_before)
        if not isinstance(frame, CapturedFrame):
            raise InputRefused("frames_insufficient", "Trame de confirmation invalide.")
        if after_seq is not None and (frame.seq <= after_seq or frame.captured_at < not_before):
            raise InputRefused("frames_insufficient", "Trame de confirmation antérieure au déplacement.")
        xy = frame.cursor.client_xy
        if not frame.cursor.showing or xy is None:
            raise _refuse(ClickMotif.CURSOR_HIDDEN, "Curseur non visible sur la trame de confirmation.")
        if parked == cell.contains(xy):
            raise _refuse(ClickMotif.CURSOR_OUTSIDE_CELL if not parked else ClickMotif.PARKED_RECHECK_MISSING,
                          "Le curseur n'est pas à l'endroit demandé sur la trame de confirmation.")
        return frame


def observation_fingerprint(read):
    menu = read.observation.menu
    return menu.fingerprint if menu is not None else ""


__all__ = ["HOVER_SETTLE", "TOOLTIP_FRAMES", "TOOLTIP_WAIT", "ClickAttempt", "ClickOutcome", "ClickSequencer",
           "HoverFrame", "TooltipPending", "proof_is_distinct"]
