"""Coffre immergé au backend écran : ``loot_submerged`` (SUB-05, docs/eau-et-bateaux.md, tâche D4). Les décisions sont
dans ``minecraftia.wreck`` et ``minecraftia.breath_trip``.

``ChestStep`` est une étape de ``run_breath_trip`` : le joueur est au fond, devant le coffre, sous respiration aquatique
prouvée. Elle vise, ouvre, lit, prend des piles entières, ferme. Chaque geste passe par les règles des coffres du moteur
(``plan_observed``, ``verify_observed``) et par leur exécution (``ScreenControl.execute``) : rien n'y est assoupli.

- Pendant la visée, chaque lecture est jugée par le trajet. Menu ouvert, l'icône de l'effet est cachée : la durée
  annoncée couvre tout, le temps réel est décompté après chaque lecture et le menu fermé avant la limite.
- Un clic resté sans preuve n'est jamais renvoyé. L'inventaire relu à terre dira ce qui a été pris.
- Tout échec : fermer, puis revenir. Fermeture non prouvée : ``menu`` le signale, et le retour est tenté.
- Arrêt d'urgence, focus perdu, envoi en échec : relevé aussitôt, **aucune** entrée ne suit, pas même la fermeture.
"""

from runtime.minecraft_control import ControlError
from runtime.screen_breath_trip import CUTS, run_breath_trip

from minecraftia.engine import Stopped, UnidentifiedStack, inventory_view, plan_observed, verify_observed
from minecraftia.navigation import Action
from minecraftia.screen_input import InputRefused, plan_smooth_look
from minecraftia.state import FocusLost, Uncertain
from minecraftia.wreck import (
    AIM,
    AIM_TIMEOUT,
    AIMED,
    CLOSE,
    COSTS,
    DEFAULT_WRECK_LIMITS,
    MAX_TRANSFERS,
    OPEN,
    READ,
    TRANSFER,
    AimAt,
    MenuClock,
    chest_stay,
    choose,
)

WRECK_CAPABILITIES = ("loot_submerged",)
GESTURES = ("open", "transfer_exact", "close")  # gestes des coffres que la session doit déjà exécuter
CLOSED, SHOWN, MAYBE = "closed", "open", "maybe_open"
UNPROVEN = "unproven"
# Bornes, toutes **à qualifier**.
AIM_TRIES = 2
OPEN_READS = 3
CLOSE_READS = 6
MAX_ESCAPES = 2  # la seconde seulement si une lecture montre encore le menu du coffre
PAUSE = 0.15  # s entre deux relectures


def cuts(error):
    """L'erreur interdit-elle toute entrée ? « Maj » encore lue tenue avant un appui ne l'interdit pas : l'appui n'est
    pas parti, et la fermeture reste due."""
    return isinstance(error, (Stopped, FocusLost, ControlError)) or (
        isinstance(error, InputRefused) and error.code in CUTS - {"modifiers_held"})


class ChestStep:
    """Une ouverture immergée. ``run`` a la forme des étapes de D7 : ``None`` si la quantité est prise, sinon le
    motif."""

    def __init__(self, control, action):
        self.control, self.config = control, control.session_config
        self.chest, self.item, self.need = tuple(action.point), action.item, action.quantity
        self.menu, self.reason, self.detail, self.click = CLOSED, "not_reached", None, None
        self.taken, self.stock, self.escapes = [], None, 0
        self.clock, self.time, self.before = control.inputs.clock, None, None

    def report(self):
        """``taken`` : piles dont la prise est prouvée par les deux inventaires ; ``click`` : ``unproven`` si un clic
        est resté sans preuve ; ``menu`` : ``closed`` seulement si la vue de jeu a été relue."""
        return {"at": list(self.chest), "item": self.item, "menu": self.menu, "reason": self.reason,
                "detail": self.detail, "taken": list(self.taken), "count": sum(self.taken), "stock": self.stock,
                "click": self.click}

    def run(self, trip, judge):
        self.time, self.reason = MenuClock(self.clock()), "interrupted"
        why = self._aim(trip, judge)
        if why is None:
            try:
                why = self._take()
            except Exception as error:
                if not cuts(error):
                    self._leave()
                raise
            why = self._leave() or why
        self.reason = why
        return why

    # -- lectures et règles ----------------------------------------------------------------------------------

    def _see(self):
        """Lecture complète, dont la durée réelle compte aussitôt ; ``None`` si elle est illisible."""
        began = self.clock()
        try:
            return self.control.observe()
        except Uncertain as error:
            if cuts(error):
                raise
            return None
        finally:
            self.time.note(READ, self.clock() - began)

    def _plan(self, state, name, args):
        """Action admise par les règles des coffres du moteur, ou ``None`` : ``detail`` dit pourquoi."""
        try:
            return plan_observed(self.config, state, name, args)
        except Uncertain as error:
            if cuts(error):
                raise
            self.detail = str(error)
            return None

    # -- visée -----------------------------------------------------------------------------------------------

    def _aim(self, trip, judge):
        """Joueur posé, regard sur le coffre, coffre relu visé par une lecture complète. Les maintiens et leurs erreurs
        appartiennent au trajet, qui sait revenir."""
        why = trip.hover(DEFAULT_WRECK_LIMITS.settle_seconds, judge)
        if why is not None:
            return why

        def turn(yaw, pitch):
            counts = round(yaw / trip.gain()), round(pitch / trip.pitch_gain())
            if any(counts):
                move = plan_smooth_look(*counts, profile=trip.profile, limits=trip.look_limits)
                trip.inputs.move_held(move, until=self.clock() + 1.0)
            return self.clock()

        until = self.time.began + COSTS[AIM]
        for _ in range(AIM_TRIES):
            now = self.clock()
            if now >= until:
                return AIM_TIMEOUT
            why = trip._drive(AimAt(trip.plan.to, trip.plan.home, trip.terrain, now, until - now, self.chest, turn,
                                    trip.cave_limits, trip.limits, drift=trip.trip_limits.drift), judge)
            if why != AIMED:
                return why
            state = self._see()
            if not self.time.fits(self.clock(), OPEN, READ):
                return "menu_time"
            if (state is not None and state.target_type == "chest" and state.reading.target is not None
                    and tuple(state.reading.target) == self.chest):
                self.before = state
                return None
        return "chest_not_aimed"

    # -- ouverture et prises ---------------------------------------------------------------------------------

    def _take(self):
        control, before, began = self.control, self.before, self.clock()
        action = self._plan(before, "open", {})
        if action is None:
            return "open_refused"
        self.menu = MAYBE  # dès l'appui, seule une lecture dira si le menu s'est ouvert
        try:
            control.validate(action, before)
            control.execute(action, before)
        except InputRefused as error:
            if not getattr(error, "emitted", False):
                self.menu = CLOSED
            if cuts(error):
                raise
            if self.menu == CLOSED:
                return error.code
        state = self._opened(before, action)
        self.time.note(OPEN, self.clock() - began)
        if state is None:
            return "not_opened" if self.menu == CLOSED else "open_unproven"
        return self._empty(state)

    def _opened(self, before, action):
        """Menu prouvé celui du coffre visé, ou ``None`` ; ``menu`` ne redevient ``closed`` que si toutes les lectures
        montrent encore la vue de jeu."""
        worlds = 0
        for count in range(OPEN_READS):
            if count:
                self.control._pause(PAUSE)
            state = self._see()
            if state is None or state.tick <= before.tick:
                continue
            if state.reading.screen == "jeu":
                worlds += 1
                continue
            try:
                verify_observed(self.config, before, state, action)
            except Uncertain as error:
                if cuts(error):
                    raise
                self.detail = str(error)
                continue
            self.menu = SHOWN
            return state
        if worlds == OPEN_READS:
            self.menu = CLOSED
        return None

    def _empty(self, state):
        """Prend des piles entières jusqu'à la quantité demandée. Avant chaque geste, sa durée et celle de la fermeture
        doivent encore tenir."""
        if getattr(self.control.observer.last_read, "needs_parking", False):  # pointeur sur une case : la garer
            if not self.time.fits(self.clock(), READ):
                return "menu_time"
            try:
                self.control.maintain_once(only="park")
            except InputRefused as error:
                if cuts(error):
                    raise
                return "content_unreadable"
            state = self._see()
        while True:
            left = self.need - sum(self.taken)
            if left <= 0:
                return None
            try:
                cells = () if state is None else inventory_view(state, "chest")
            except Uncertain:
                cells = ()
            if not cells:
                return "content_unreadable"
            stacks = [cell[1] for cell in cells
                      if cell is not None and not isinstance(cell, UnidentifiedStack) and cell[0] == self.item]
            self.stock = sum(stacks) if self.stock is None else self.stock
            if not stacks:
                if any(isinstance(cell, UnidentifiedStack) for cell in cells):
                    return "content_unreadable"  # une pile non identifiée est peut-être l'objet demandé
                return "quantity_not_reached" if self.taken else "item_absent"
            if len(self.taken) >= MAX_TRANSFERS:
                return "transfers_bounded"
            if not self.time.fits(self.clock(), TRANSFER):
                return "menu_time"
            state, why = self._transfer(state, choose(stacks, left)[0])
            if why is not None:
                return why

    def _transfer(self, before, count):
        """Une pile entière : ``(lecture suivante, None)``, ou ``(None, motif)``."""
        control, began = self.control, self.clock()
        action = self._plan(before, "transfer_exact", {"direction": "take", "item": self.item, "quantity": count})
        if action is None:
            return None, "transfer_refused"
        try:
            control.validate(action, before)
            control.execute(action, before)
        except Exception as error:
            pressed = getattr(error, "emitted", False) or control.stack_pending is not None
            if pressed or not isinstance(error, InputRefused):
                self.click = UNPROVEN
            if cuts(error) or not isinstance(error, Uncertain):
                raise
            self.detail = str(error)
            if self.click == UNPROVEN:
                return None, "click_unproven"
            return None, "inventory_full" if error.code == "destination_full" else error.code
        self.click = UNPROVEN  # jusqu'à la lecture qui montre les deux inventaires
        for _ in range(2):
            after = self._see()
            if after is None:
                continue
            try:
                verify_observed(self.config, before, after, action)
            except Uncertain as error:
                if cuts(error):
                    raise
                self.detail = str(error)
                continue
            self.time.note(TRANSFER, self.clock() - began)
            self.taken.append(count)
            self.click = None
            return after, None
        return None, "click_unproven"

    # -- fermeture -------------------------------------------------------------------------------------------

    def _leave(self):
        """Ferme et prouve la vue de jeu : ``None``, ou ``menu_left_open``. Échap n'est pressée que sur une lecture qui
        montre un menu de coffre ; ni l'immobilité ni le curseur ne la retiennent, car aucun geste d'ici ne porte de
        pile et rester sous un menu, tête sous l'eau, serait pire."""
        control, worlds, began = self.control, 0, self.clock()
        for count in range(CLOSE_READS):
            if self.menu == CLOSED:
                break
            if count:
                control._pause(PAUSE)
            state = self._see()
            if state is None:
                continue
            if state.reading.screen == "jeu":
                worlds += 1
                if self.menu == SHOWN or self.escapes or worlds > 1:  # ouverture douteuse : deux lectures
                    self.menu = CLOSED
                continue
            if state.reading.screen != "coffre":
                continue
            self.menu = SHOWN
            if self.escapes >= MAX_ESCAPES:
                break
            try:
                control.execute(Action("close", keys=("esc",)), state)
                self.escapes += 1
            except InputRefused as error:
                self.escapes += bool(getattr(error, "emitted", False))
                if cuts(error):
                    raise
        self.time.note(CLOSE, self.clock() - began)
        if control.suspended is not None or control.stack_pending is not None:
            # Le but s'arrête sur ce clic et ne le refait pas. Garder l'attente refuserait la sortie de l'eau.
            control.resume_maintenance()
        return None if self.menu == CLOSED else "menu_left_open"


# -- raccordement à ``ScreenControl`` -----------------------------------------------------------------------

def run_loot(control, action, before):
    """Exécute ``loot_submerged``. Refus sans entrée si la session n'exécute pas déjà les gestes des coffres. Le compte
    rendu ``swim`` gagne ``chest``, même après un refus ou une interruption."""
    missing = [name for name in GESTURES if name not in control.qualified]
    if missing or control.session_config is None:
        raise InputRefused("not_qualified", "Coffre immergé : " + (", ".join(missing) or "configuration")
                           + " non disponible dans cette session.")
    step = ChestStep(control, action)
    try:
        run_breath_trip(control, action, before, ((chest_stay(), step.run),))
    finally:
        if control.last_swim is not None:
            control.last_swim = {**control.last_swim, "chest": step.report()}


__all__ = ["WRECK_CAPABILITIES", "ChestStep", "run_loot"]
