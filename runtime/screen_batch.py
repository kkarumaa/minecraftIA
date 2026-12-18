"""Exécution des lots de clics du lot E8.2 : prise partielle d'une pile et fabrication rapide.

Couche de plateforme de ``minecraftia.crafting_actions`` (qui décide et prouve, sans entrée). Chaque lot :

1. lit le menu **curseur garé** (un déplacement du pointeur, aucun bouton, si des cases sont sous lui, ou si le
   pointeur n'est pas au point de stationnement et que le curseur n'est pas prouvé vide : un « curseur hors du fond »
   est illisible, jamais « non vide » ; seule une lecture faite au point de stationnement prouve un curseur non vide) ;
2. décide et prépare la liste de clics (refus sans entrée au moindre doute) ;
3. rejoue les clics par **visites** (``crafting_actions.plan_visit`` : déplacement, ``BATCH_MOVE_SETTLE``, puis un
   ou plusieurs clics de la même sorte) sous la garde de l'exécuteur (premier plan, arrêt d'urgence avant chaque étape,
   relâchement après tout échec). **Confirmation d'écran** (capture, même interface, même géométrie :
   ``read_confirmation``) seulement avant la **première** et la **dernière** visite d'un remplissage (et avant la
   prise par Maj + clic, qui est une visite seule), ou quand ``BATCH_MAX_BLIND`` s se sont écoulées depuis la
   précédente ; **entre** deux, aucune capture : la garde de l'exécuteur (fenêtre cible la même et au premier plan,
   rectangle client, arrêt d'urgence, délai du plan) joue avant chaque étape. C'est l'assouplissement de l'invariant 3
   d'AGENTS.md accepté par le joueur pour D2 (2026-12-15), compensé par la lecture complète qui suit chaque lot. La
   dernière visite gare le pointeur dans son dernier déplacement (aucun plan de stationnement en plus) ;
4. prouve l'effet par des lectures complètes distinctes, curseur garé (``verify_split``, ``verify_fill``,
   ``verify_done``) et ne renvoie **jamais** un clic déjà émis. Seul un échec prouvé déclenche un nettoyage borné
   (pile portée reposée, grille vidée par Maj + clic), puis une nouvelle lecture ; un état ambigu suspend.

Une entrée interrompue (arrêt d'urgence, perte de focus) relâche tout puis laisse le lot en attente
(``ScreenControl.batch_pending``) : ``reconcile_batch`` relit sans aucune entrée de clic.
"""

from __future__ import annotations

from runtime.screen_control import NOT_BEFORE_MARGIN

from minecraftia.crafting_actions import (
    BATCH_MAX_BLIND,
    LEFT,
    BatchResult,
    Click,
    CraftPlan,
    SplitPlan,
    compare,
    crafted_count,
    menu_view,
    plan_craft,
    plan_split,
    plan_visit,
    player_slots,
    verify_done,
    verify_fill,
    verify_split,
    visits,
)
from minecraftia.engine import Stopped
from minecraftia.screen_actions import Effect, EffectCheck, Next, reconcile
from minecraftia.screen_input import InputRefused, StepKind, plan_move_to
from minecraftia.screen_menus import read_confirmation
from minecraftia.screen_observation import Interface
from minecraftia.screen_reader import needs_parking
from minecraftia.smelting import CollectPlan, furnace_same_state, verify_collect, verify_furnace_split


class BatchPending:
    """Lot dont des entrées ont été émises et dont l'effet n'est pas encore prouvé : ``plan`` (``SplitPlan`` ou
    ``CraftPlan``), ``stage`` (``fill`` puis ``take``), clics déjà joués."""

    def __init__(self, action, plan):
        self.action, self.plan, self.stage, self.clicks = action, plan, "fill", 0


def same_state(target, actual, cursor_empty, code, ignored=()):
    """``EffectCheck`` : ``actual`` égale ``target`` case par case (sauf ``ignored``) et le curseur est vide."""
    diffs, unread = compare(target, actual, ignored)
    if unread and len(unread) > 4:
        return EffectCheck(Effect.AMBIGUOUS, "unreadable_slot", "Trop de cases non lues : relire.", Next.REREAD)
    if cursor_empty is None:
        return EffectCheck(Effect.AMBIGUOUS, "cursor_unreadable", "Curseur illisible : relire.", Next.REREAD)
    if not diffs and cursor_empty is True:
        return EffectCheck(Effect.EXPECTED, code, "État attendu relu.", Next.CONTINUE)
    return EffectCheck(Effect.AMBIGUOUS, "other_state", f"Cases différentes : {diffs}.", Next.SUSPEND)


class Batch:
    """Un lot en cours : compteurs (clics émis, plans, lectures) et accès au ``ScreenControl``."""

    def __init__(self, control, action):
        self.control, self.action = control, action
        self.clicks = self.plans = self.reads = 0
        self.emitted = False
        self.hint = None  # dernière lecture garée de ce lot (point de stationnement des lectures suivantes)
        self.parked = False  # le pointeur est au point de stationnement (dernier déplacement du dernier plan)
        self.confirmed_at = None  # instant de la dernière confirmation d'écran

    # -- résultats ---------------------------------------------------------------------------------------

    def result(self, status, reason, *, effect=None, detail="", **data):
        value = BatchResult(status, reason, self.action, effect, self.clicks, self.plans, self.reads, detail, data)
        self.control.last_batch = value
        return value

    def refused(self, error):
        self.control.last_refusal_detail = str(error)
        self.control._journal("decision", self.action, error.code, str(error), act=False)
        data = {name: value for name in ("cap", "room_cap") if (value := getattr(error, name, None)) is not None}
        return self.result("refused", error.code, detail=str(error), **data)

    # -- lecture -----------------------------------------------------------------------------------------

    def _read(self, not_before=0.0):
        options = {"not_before": not_before} if not_before else {}
        read = self.control._read_for_maintenance(**options)
        self.reads += 1
        return read

    def _park(self, read):
        """Un déplacement du pointeur vers le point de stationnement de ``read`` (aucun bouton), gardé comme une visite.
        Rend l'instant avant lequel aucune lecture ne vaut preuve."""
        control = self.control
        point = read.parking_point
        if point is None:
            raise InputRefused("not_parked", "Pas de point de stationnement : aucun clic.")
        plan = plan_move_to(tuple(point), read.observation.window.size, label="batch_park", limits=control.limits)
        self.parked = False
        report = control.inputs.run(plan, confirm=self._confirm(read, 0))
        self.parked = True
        control.last_input = report
        control._journal("input", "park", "batch_parked", "Pointeur garé avant la lecture du lot.", at=report.ended_at)
        until = report.ended_at + NOT_BEFORE_MARGIN
        control._pause(until - control.inputs.clock())
        return until

    @staticmethod
    def _at_park(read, scale):
        """Vrai si le curseur système lu est au point de stationnement (à un pixel d'interface près)."""
        cursor, point = read.cursor, read.parking_point
        xy = getattr(cursor, "client_xy", None)
        return (point is not None and cursor is not None and getattr(cursor, "showing", False) and xy is not None
                and abs(xy[0] - point[0]) <= scale and abs(xy[1] - point[1]) <= scale)

    def _must_park(self, read, layout):
        """Faut-il garer le pointeur et relire ? Oui si des cases sont cachées par le pointeur (``needs_parking``) ou si
        le curseur n'est pas **prouvé vide** alors que le pointeur n'est pas au point de stationnement : hors du fond
        du menu il est illisible, et sur le décor du fond (silhouette, bouton du livre) un « non vide » ne prouverait
        aucun objet. Seule une lecture au point de stationnement décide."""
        if needs_parking(read.interface, read.cursor, layout.scale):
            return True
        menu = read.observation.menu
        proven = menu is not None and menu.cursor_empty.ok and menu.cursor_empty.value is True
        return not proven and read.parking_point is not None and not self._at_park(read, layout.scale)

    def read_parked(self, *, not_before=0.0, park_with=None):
        """Lecture complète curseur garé et sa ``MenuView`` ; ``InputRefused`` sinon. ``park_with`` : lecture précédente
        du même menu dont le point de stationnement sert à garer le pointeur **avant** de lire (une lecture de moins,
        un seul déplacement, aucun bouton). Sans elle, la lecture décide (``_must_park``) : un déplacement et une
        relecture si le pointeur cache des cases ou si le curseur n'est pas prouvé vide ailleurs qu'au point de
        stationnement. Un curseur encore illisible après le stationnement n'est pas une erreur de lecture : la
        ``MenuView`` le dit (``cursor_empty`` ``None``) et le plan refuse."""
        control = self.control
        parked = park_with is not None
        if parked:
            not_before = max(not_before, self._park(park_with))
        read = self._read(not_before)
        if read is None:
            raise InputRefused("read_failed", "Lecture impossible : aucun clic.")
        layout = read.interface.layout
        if layout is not None and self._must_park(read, layout):
            if not parked:
                if read.parking_point is None:
                    raise InputRefused("not_parked", "Pas de point de stationnement : aucun clic.")
                read = self._read(self._park(read))
                if read is None:
                    raise InputRefused("read_failed", "Lecture impossible après le stationnement.")
                layout = read.interface.layout
            if layout is None or needs_parking(read.interface, read.cursor, layout.scale):
                raise InputRefused("not_parked", "Le pointeur n'est pas garé : aucun clic.")
        self.hint = read
        view = menu_view(read, control._client_version())
        control.stacks.observe(view.version, view.contents)  # borne basse des tailles de pile (E8.5)
        return read, view

    # -- garde légère d'une visite -----------------------------------------------------------------------

    def _confirm(self, read, index):
        control = self.control
        observer = control.observer
        observation = read.observation
        kind, menu, window = observation.interface.value, observation.menu, observation.window
        centers = tuple(slot.center for slot in menu.slots)

        def confirm(frame):
            check, _ = read_confirmation(frame, observer.profile, index, style=observer.config.menu_style,
                                         templates=observer.config.templates)
            if (not window.same_window(check.window) or check.window.dpi != window.dpi
                    or not check.window.foreground or check.window.minimized):
                raise InputRefused("batch_window_changed", "La fenêtre a changé depuis la lecture du lot.")
            if check.interface is not kind or check.menu_fingerprint != menu.fingerprint \
                    or check.slot_centers != centers:
                raise InputRefused("batch_menu_changed", "Le menu n'est plus celui de la lecture du lot.")
        return confirm

    # -- émission ----------------------------------------------------------------------------------------

    def play(self, read, clicks):
        """Rejoue ``clicks`` par visites. Rend ``None`` si tout est émis, sinon l'``InputRefused`` d'une visite refusée
        **avant toute entrée** après des visites déjà émises (le lot est alors à prouver). Une interruption en cours de
        visite (arrêt d'urgence, perte de focus, échec d'envoi) relâche tout puis se propage ; si aucune entrée n'a été
        émise du tout, le refus se propage aussi (``InputRefused``).

        Seules la première et la dernière visite (et toute visite qui suit une confirmation vieille de plus de
        ``BATCH_MAX_BLIND`` s) prennent une capture et confirment l'écran ; les autres n'ont que la garde de
        l'exécuteur. La dernière visite gare le pointeur dans son dernier déplacement."""
        control = self.control
        layout, size = read.interface.layout, read.observation.window.size
        shift_code = control.fixed.code("shift")
        steps = visits(clicks)
        for position, (slot, button, shift, count) in enumerate(steps):
            last = position == len(steps) - 1
            confirm_now = (position == 0 or last or self.confirmed_at is None
                           or control.inputs.clock() - self.confirmed_at > BATCH_MAX_BLIND)
            plan = plan_visit(layout.slots[slot].center, size, button, count,
                              shift_code=shift_code if shift else None, limits=control.limits,
                              park=tuple(read.parking_point) if last and read.parking_point is not None else None)
            self.parked = False
            try:
                if confirm_now:
                    report = control.inputs.run(plan, frames=2, confirm=self._confirm(read, slot))
                    self.confirmed_at = report.started_at
                else:
                    report = control.inputs.run(plan, frames=2, capture=False)
            except InputRefused as error:
                if getattr(error, "emitted", False) or isinstance(error, Stopped):
                    control._journal("aborted", self.action, error.code, f"entrée émise : "
                                     f"{getattr(error, 'emitted', False)} ; {error}")
                    if control.batch_pending is not None:
                        control.batch_pending.clicks = self.clicks
                    raise
                if not self.emitted:
                    raise
                control._journal("aborted", self.action, error.code, f"visite refusée avant toute entrée ; {error}")
                return error
            self.emitted = True
            self.parked = plan.steps[-1].kind is StepKind.MOVE_TO and last
            self.clicks += count
            self.plans += 1
            control.last_input = report
            control._journal("input", self.action, "batch_visit",
                             f"case {slot} {button}{' + Maj' if shift else ''} x{count}"
                             f"{'' if confirm_now else ' (sans capture)'}", at=report.ended_at)
            control._settle()
        return None

    # -- preuve ------------------------------------------------------------------------------------------

    def prove(self, verify):
        """Lectures complètes distinctes (au plus ``max_rereads``) jusqu'à un verdict qui n'est pas « relire ».
        Rend ``(verdict, read, view)`` ; ``read`` et ``view`` sont ``None`` si rien n'a pu être lu."""
        control = self.control
        report = control.last_input
        floor = report.ended_at + NOT_BEFORE_MARGIN if report is not None else 0.0
        checks, last = [], (None, None)
        verdict = None
        control._pause(floor - control.inputs.clock())  # la preuve ne vaut que pour des trames postérieures
        for count in range(1, control.max_rereads + 1):
            control._pause((control.reread_delay if count > 1 else 0.0) or 0.0)
            try:
                read, view = self.read_parked(not_before=floor, park_with=None if self.parked else self.hint)
            except Stopped:
                raise
            except InputRefused as error:
                control._journal("read_failed", self.action, error.code, str(error))
                continue
            if report is not None and (read.observation.seq <= report.frame_seq
                                       or read.observation.captured_at <= report.ended_at):
                control._journal("verification", self.action, "not_distinct", "Lecture non postérieure aux entrées.")
                continue
            check = verify(view)
            control._journal("verification", self.action, check.code, check.detail,
                             read_seq=read.observation.seq, effect=check.effect.value, next=check.next.value)
            checks.append(check)
            verdict, last = reconcile(checks), (read, view)
            if verdict.next is not Next.REREAD:
                break
        if verdict is None:
            return EffectCheck(Effect.AMBIGUOUS, "no_proof", "Aucune lecture distincte après les entrées.",
                               Next.REREAD), None, None
        return verdict, last[0], last[1]

    # -- nettoyage borné après un échec prouvé -----------------------------------------------------------

    def clean(self, read, view, plan, *, grid):
        """Après un échec prouvé (jamais après une interruption) : pile portée reposée dans la case libre prévue
        (la source, sinon la première case libre du joueur), puis, pour une fabrication, Maj + clic sur chaque case de
        grille non vide. Rend vrai si des clics ont été émis ; ``InputRefused`` si le curseur porte une pile et qu'il
        n'y a aucune case libre ou si l'état du curseur est illisible."""
        clicks = []
        contents = list(view.contents)
        if view.cursor_empty is None:
            raise InputRefused("cursor_unreadable", "Curseur illisible : aucun nettoyage.")
        if view.cursor_empty is False:
            home = plan.source if isinstance(plan, SplitPlan) else (plan.fills[-1].source if plan.fills else None)
            free = [i for i in player_slots(view.kind, len(contents)) if contents[i] is None]
            target = home if home is not None and contents[home] is None else (free[0] if free else None)
            if target is None:
                raise InputRefused("no_free_slot", "La pile portée ne peut être reposée : aucune case libre.")
            clicks.append(Click(target))
        if grid:
            clicks.extend(Click(slot, LEFT, True) for slot in plan.grid if contents[slot] not in (None, False))
        if not clicks:
            return False
        error = self.play(read, tuple(clicks))
        if error is not None:
            raise error
        return True

    # -- conclusion d'un état ambigu ---------------------------------------------------------------------

    def settle_restored(self, plan, read, view, *, grid, probe):
        """À partir de la lecture ``view`` d'un échec prouvé : l'état d'avant (ou, pour une prise partielle, l'état
        attendu) est-il déjà là ? ``probe(view)`` rend ``(nom ou None, EffectCheck)``. Sinon nettoie (pile portée
        reposée, grille vidée) puis relit. Rend ``(statut, motif, verdict)`` : ``restored`` (état d'avant prouvé de
        nouveau), ``done`` (état attendu prouvé après le nettoyage) ou ``suspended``."""
        control = self.control
        name, verdict = probe(view)
        if name is not None:
            return name, name, verdict
        try:
            moved = self.clean(read, view, plan, grid=grid)
        except InputRefused as error:
            if getattr(error, "emitted", False) or isinstance(error, Stopped):
                raise
            control._suspend(self.action, error.code, str(error))
            return "suspended", error.code, verdict
        if not moved:
            control._suspend(self.action, verdict.code, verdict.detail)
            return "suspended", verdict.code, verdict
        verdict, read, view = self.prove(lambda v: probe(v)[1])
        name = probe(view)[0] if view is not None else None
        if name is not None:
            return name, name, verdict
        control._suspend(self.action, verdict.code, verdict.detail)
        return "suspended", verdict.code, verdict


def probe_split(plan, furnace=False):
    """Un état de prise partielle est « restauré » (avant) ou « fait » (attendu), curseur vide. Vers un four
    (``furnace``) : à ce que le jeu change seul près (allumage, cuisson)."""
    same = furnace_same_state if furnace else same_state

    def probe(view):
        check = None
        for name, target in (("restored", plan.before), ("done", plan.expected)):
            check = same(target, view.contents, view.cursor_empty, name, plan.ignored)
            if check.effect is Effect.EXPECTED:
                return name, check
        return None, check
    return probe


def probe_craft(plan):
    """Un état de fabrication est « restauré » si la grille et le résultat sont vides, le curseur vide et les totaux du
    joueur ceux d'avant (aucune fabrication : ``crafted_count`` vaut 0)."""
    def probe(view):
        check = verify_done(plan, view.contents, view.cursor_empty)
        if check.code == "craft_absent":
            return "restored", EffectCheck(Effect.EXPECTED, "restored", "Inventaire d'avant retrouvé.", Next.CONTINUE)
        return None, check
    return probe


# ---------------------------------------------------------------------------------------------------
# Points d'entrée
# ---------------------------------------------------------------------------------------------------

def _gate(control, batch):
    if control.suspended is not None:
        return batch.result("suspended", control.suspended, detail="Entretien suspendu : aucune entrée.")
    if control.stack_pending is not None or control.batch_pending is not None:
        return batch.result("refused", "pending", detail="Un effet reste sans preuve : reconcile d'abord.")
    return None


def run_split(control, source, quantity, destinations, *, furnace=False):
    """Prise partielle : ``quantity`` objets par case de ``destinations`` depuis ``source`` (voir ``plan_split``).
    ``furnace`` (E8.3) : la preuve tolère ce que le jeu change seul dans le four (``smelting.verify_furnace_split``)."""
    batch = Batch(control, "split")
    gate = _gate(control, batch)
    if gate is not None:
        return gate
    try:
        read, view = batch.read_parked()
        plan = plan_split(view, source, quantity, destinations)
    except Stopped:
        raise
    except InputRefused as error:
        return batch.refused(error)
    control._journal("decision", "split", "batch_planned",
                     f"{plan.total} x {plan.item} de la case {source} vers {list(plan.destinations)}, "
                     f"{len(plan.clicks)} clics", act=True, read_seq=read.observation.seq)
    control.batch_pending = BatchPending("split", plan)
    try:
        error = batch.play(read, plan.clicks)
    except Stopped:
        raise
    except InputRefused as refused:
        if getattr(refused, "emitted", False):
            raise
        control.batch_pending = None
        return batch.refused(refused)
    verify = verify_furnace_split if furnace else verify_split
    verdict, read, view = batch.prove(lambda v: verify(plan, v.contents, v.cursor_empty))
    if verdict.effect is Effect.EXPECTED:
        control.batch_pending = None
        control.carried = None
        control.proven_menu = (read, view)  # lecture complète postérieure aux clics
        return batch.result("done", verdict.code, effect=verdict.effect.value, detail=verdict.detail,
                            moved=plan.total, interrupted=error.code if error is not None else None)
    if read is None:
        return batch.result("unresolved", verdict.code, detail=verdict.detail)
    if verdict.effect is Effect.ABSENT:
        control._suspend("split", verdict.code, verdict.detail)
        return batch.result("absent", verdict.code, effect=verdict.effect.value, detail=verdict.detail)
    status, reason, verdict = batch.settle_restored(plan, read, view, grid=False,
                                                     probe=probe_split(plan, furnace))
    if status in ("restored", "done"):
        control.batch_pending = None
        if status == "done":
            reason, control.carried = "done_after_cleanup", None
    return batch.result(status, reason, effect=verdict.effect.value, detail=verdict.detail)


def learn_overflow(control, kind, before, after, *, vacated=()):
    """Maximum de pile prouvé par un débordement entre deux lectures exactes des cases du joueur (voir
    ``stack_sizes.StackKnowledge.observe_change``) ; rien n'est conclu sans preuve."""
    mine = player_slots(kind, len(after))
    return control.stacks.observe_change(control._client_version(), [before[i] for i in mine],
                                         [after[i] for i in mine], vacated=vacated)


def run_craft(control, recipe, quantity, *, book=None, prefer=(), assignment=None):
    """Un lot de ``quantity`` fabrications de ``recipe`` : remplissage par prises partielles, vérification de la case
    résultat lue (objet et quantité de la recette : refus avant prise sinon), prise par Maj + clic gauche (au plus
    ``quantity`` clics), lecture complète qui prouve consommation et produits exacts."""
    batch = Batch(control, "craft")
    gate = _gate(control, batch)
    if gate is not None:
        return gate
    candidates = tuple(recipe) if isinstance(recipe, (list, tuple)) else (recipe,)
    try:
        read, view = batch.read_parked()
        plan, first = None, None
        for candidate in candidates:  # la première recette réalisable avec le stock lu
            try:
                plan = plan_craft(view, candidate, quantity, book=book, prefer=prefer, assignment=assignment,
                                  stacks=control.stacks)
                break
            except InputRefused as error:
                first = first or error
        if plan is None:
            raise first or InputRefused("unknown_recipe", "Aucune recette à fabriquer.")
    except Stopped:
        raise
    except InputRefused as error:
        return batch.refused(error)
    control._journal("decision", "craft", "batch_planned",
                     f"{quantity} x {plan.produced[0]} : {len(plan.clicks)} clics de remplissage, "
                     f"consommation {plan.consumed}", act=True, read_seq=read.observation.seq)
    control.batch_pending = BatchPending("craft", plan)
    try:
        error = batch.play(read, plan.clicks)
    except Stopped:
        raise
    except InputRefused as refused:
        if getattr(refused, "emitted", False):
            raise
        control.batch_pending = None
        return batch.refused(refused)
    verdict, read, view = batch.prove(lambda v: verify_fill(plan, v.contents, v.cursor_empty))
    if verdict.effect is not Effect.EXPECTED:
        return _fill_failed(control, batch, plan, verdict, read, view)
    control.batch_pending.stage = "take"
    interrupted = error.code if error is not None else None
    taken = 0
    while True:
        try:
            error = batch.play(read, (plan.take,))
        except Stopped:
            raise
        except InputRefused as refused:
            if getattr(refused, "emitted", False):
                raise
            error = refused
        taken += 1
        verdict, read, view = batch.prove(lambda v: verify_done(plan, v.contents, v.cursor_empty))
        if verdict.effect is Effect.EXPECTED or read is None or verdict.code != "grid_not_empty" \
                or taken >= plan.quantity:
            break
    if verdict.effect is Effect.EXPECTED:
        control.batch_pending = None
        learn_overflow(control, plan.kind, plan.before, view.contents, vacated=plan.consumed)
        return batch.result("done", verdict.code, effect=verdict.effect.value, detail=verdict.detail,
                            crafted=plan.quantity, produced=plan.produced[1], item=plan.produced[0],
                            consumed=plan.consumed, takes=taken, interrupted=interrupted)
    return _take_failed(control, batch, plan, verdict, read, view, taken)


def _fill_failed(control, batch, plan, verdict, read, view):
    if read is None:
        return batch.result("unresolved", verdict.code, detail=verdict.detail)
    if verdict.effect is Effect.ABSENT:
        control._suspend("craft", verdict.code, verdict.detail)
        return batch.result("absent", verdict.code, effect=verdict.effect.value, detail=verdict.detail)
    reason = verdict.code if verdict.code in ("result_unexpected", "result_unreadable") else "fill_mismatch"
    status, why, after = batch.settle_restored(plan, read, view, grid=True, probe=probe_craft(plan))
    if status == "restored":
        control.batch_pending = None
        return batch.result("restored", reason, effect=verdict.effect.value, detail=verdict.detail)
    return batch.result(status, why, effect=after.effect.value, detail=after.detail)


def _take_failed(control, batch, plan, verdict, read, view, taken):
    if read is None:
        return batch.result("unresolved", verdict.code, detail=verdict.detail, takes=taken)
    if verdict.code == "craft_partial":
        done = crafted_count(plan, view.contents)
        control.batch_pending = None
        return batch.result("partial", verdict.code, effect=verdict.effect.value, detail=verdict.detail,
                            crafted=done, requested=plan.quantity, takes=taken)
    if verdict.code == "grid_not_empty":  # le lot de prises borné est épuisé : vider la grille, puis relire
        try:
            batch.clean(read, view, plan, grid=True)
        except Stopped:
            raise
        except InputRefused as error:
            if getattr(error, "emitted", False):
                raise
            control._suspend("craft", error.code, str(error))
            return batch.result("suspended", error.code, detail=str(error), takes=taken)
        verdict, read, view = batch.prove(lambda v: verify_done(plan, v.contents, v.cursor_empty))
        done = crafted_count(plan, view.contents) if view is not None else None
        if verdict.effect is Effect.EXPECTED or (verdict.code in ("craft_partial", "craft_absent")
                                                 and done is not None):
            control.batch_pending = None
            status = "done" if verdict.effect is Effect.EXPECTED else "partial" if done else "restored"
            return batch.result(status, verdict.code, effect=verdict.effect.value, detail=verdict.detail,
                                crafted=done, requested=plan.quantity, takes=taken)
    if verdict.effect is Effect.ABSENT:
        control._suspend("craft", verdict.code, verdict.detail)
        return batch.result("absent", verdict.code, effect=verdict.effect.value, detail=verdict.detail, takes=taken)
    control._suspend("craft", verdict.code, verdict.detail)
    return batch.result("suspended", verdict.code, effect=verdict.effect.value, detail=verdict.detail, takes=taken)


def chain_lots(total, run_lot):
    """Enchaîne les lots d'une fabrication de ``total`` : ``run_lot(taille)`` rend le ``BatchResult`` d'un lot (une
    lecture, au plus un lot joué et prouvé). Deux refus **sans entrée** redimensionnent le lot :

    - ``batch_too_large`` (``cap``) : la pile d'un ingrédient ne tient pas ; les lots suivants ne la dépassent plus ;
    - ``room_insufficient`` (``room_cap``) : les produits ne tiennent pas avec l'hypothèse prudente des tailles de pile
      (``stack_sizes.StackKnowledge.assumed``) ; un premier lot dont les produits tiennent de toute façon est joué,
      puis la lecture qui le prouve met à jour les bornes apprises et les lots suivants repartent de ce qui reste.
      Sans ``room_cap`` (``0`` : même une seule fabrication ne tient pas), le refus est final.

    S'arrête au premier lot qui n'est pas ``done``. Rend ``(dernier résultat, lots, fabriqués, [clics, plans, lectures],
    reste)``."""
    lots, crafted, sums = [], 0, [0, 0, 0]
    remaining, limit, size, last = total, total, total, None  # ``limit`` : lot maximal selon la pile d'un ingrédient
    while remaining > 0:
        size = min(size, limit, remaining)
        last = run_lot(size)
        cap, fit = last.data.get("cap"), last.data.get("room_cap")
        refused = last.status == "refused"
        resized = None
        if refused and last.reason == "batch_too_large" and cap and cap < size:
            resized = limit = cap  # aucune entrée n'a eu lieu : enchaîner des lots de cette taille
        elif refused and last.reason == "room_insufficient" and fit and fit < size:
            resized = fit
        if resized is not None:
            for index, value in enumerate((last.clicks, last.plans, last.reads)):
                sums[index] += value
            size = resized
            continue
        lots.append({"quantity": size, "status": last.status, "reason": last.reason, "clicks": last.clicks})
        for index, value in enumerate((last.clicks, last.plans, last.reads)):
            sums[index] += value
        if last.status != "done":
            crafted += last.data.get("crafted") or 0
            break
        crafted += size
        remaining -= size
        size = remaining  # les tailles apprises par la lecture peuvent permettre un lot plus grand
    return last, lots, crafted, sums, remaining


def craft(control, recipe, total, *, book=None, prefer=(), assignment=None):
    """``total`` fabrications en un ou plusieurs lots enchaînés (``chain_lots``), chacun prouvé : un lot ne dépasse ni
    la taille de pile d'un ingrédient ni ce dont les produits peuvent tenir dans l'inventaire (tailles de pile connues
    ou hypothèse prudente de la session, ``control.stacks``). S'arrête au premier lot qui n'est pas ``done``. Le compte
    rendu cumule clics, plans et lectures ; ``data['lots']`` liste les lots. ``recipe`` : une recette ou plusieurs
    candidates (la première réalisable)."""
    if type(total) is not int or total < 1:
        return BatchResult("refused", "invalid_quantity", "craft", detail="Quantité entière positive attendue.")
    last, lots, crafted, sums, remaining = chain_lots(
        total, lambda size: run_craft(control, recipe, size, book=book, prefer=prefer, assignment=assignment))
    status = "done" if remaining == 0 else last.status
    result = BatchResult(status, last.reason, "craft", last.effect, sums[0], sums[1], sums[2], last.detail,
                         {**last.data, "lots": lots, "crafted": crafted, "requested": total})
    control.last_batch = result
    return result


def reconcile_batch(control):
    """Relit sans clic l'effet d'un lot resté sans preuve (après une interruption ou une preuve non concluante) :
    un déplacement du pointeur (aucun bouton) si nécessaire. Prouvé : ``done`` ; état d'avant : ``absent`` ;
    grille remplie sans fabrication : ``suspended`` ``grid_filled`` ; autre : ``suspended``."""
    pending = control.batch_pending
    batch = Batch(control, pending.action if pending is not None else "batch")
    if pending is None:
        return batch.result("none", "nothing_pending")
    plan = pending.plan
    try:
        read, view = batch.read_parked()
    except Stopped:
        raise
    except InputRefused as error:
        return batch.result("unresolved", error.code, detail=str(error))
    if isinstance(plan, CollectPlan):
        from runtime.screen_furnace import apply_collect
        verdict = verify_collect(plan, view.contents, view.cursor_empty)
        names = {Effect.EXPECTED: "done", Effect.ABSENT: "absent"}
        if verdict.effect is Effect.EXPECTED:
            apply_collect(control, plan, view)
    elif isinstance(plan, SplitPlan):
        verify = verify_furnace_split if plan.kind is Interface.FURNACE else verify_split
        verdict = verify(plan, view.contents, view.cursor_empty)
        names = {Effect.EXPECTED: "done", Effect.ABSENT: "absent"}
    else:
        verdict = verify_done(plan, view.contents, view.cursor_empty)
        names = {Effect.EXPECTED: "done", Effect.ABSENT: "absent"}
        if verdict.effect is Effect.AMBIGUOUS and isinstance(plan, CraftPlan):
            filled = verify_fill(plan, view.contents, view.cursor_empty)
            if filled.effect is Effect.EXPECTED:
                control._suspend("craft", "grid_filled", "La grille est remplie, aucune fabrication prise.")
                return batch.result("suspended", "grid_filled", effect=verdict.effect.value,
                                    detail="La grille est remplie et le résultat lu : rien n'a été pris.")
    control._journal("verification", batch.action, verdict.code, verdict.detail, read_seq=read.observation.seq,
                     effect=verdict.effect.value, next=verdict.next.value)
    status = names.get(verdict.effect)
    if status is not None:
        control.batch_pending = None
        extra = {"crafted": plan.quantity} if isinstance(plan, CraftPlan) and status == "done" else {}
        return batch.result(status, verdict.code, effect=verdict.effect.value, detail=verdict.detail, **extra)
    control._suspend(batch.action, verdict.code, verdict.detail)
    return batch.result("suspended", verdict.code, effect=verdict.effect.value, detail=verdict.detail)


__all__ = ["Batch", "BatchPending", "chain_lots", "craft", "learn_overflow", "reconcile_batch", "run_craft",
           "run_split"]
