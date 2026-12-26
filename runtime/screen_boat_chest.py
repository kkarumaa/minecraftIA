"""Coffre du bateau au backend écran : ``open_boat_chest`` et ``transfer_boat_chest`` (tâche C4,
docs/eau-et-bateaux.md). Les décisions sont dans ``minecraftia.boat_chest``.

- Ouverture : à terre, mains vides, une impulsion de ``key.use`` **accroupi**, bateau de la session visé. Debout, le
  même clic ferait monter le joueur. Ce geste est écrit de mémoire : **à qualifier**.
- Transfert : le Maj + clic gardé et prouvé des coffres (``ScreenControl._stack``), rien d'autre.
- Fermeture : la capacité ``close`` des coffres, inchangée.
- Le contenu lu n'est retenu qu'après une lecture complète. Il est oublié avant tout ce qui peut le changer.
- Interruption : tout est relâché, rien ne suit ; la réconciliation relit l'écran et le joueur sans aucune entrée.
"""

import math
from dataclasses import dataclass, replace

from runtime.screen_boat import ScreenBoater, boat_proven, run_boat

from minecraftia.boat import BoatRefused, SeatWatch, boat_entities
from minecraftia.boat_chest import (
    CHEST_OPEN,
    CHEST_SLOTS,
    CHEST_TRANSFER,
    KEEPS_PROOF,
    ChestSeen,
    chest_state,
    leash_offer,
    may_hold,
)
from minecraftia.engine import inventory_view
from minecraftia.navigation import POSITION_ERROR
from minecraftia.screen_actions import slot_contents
from minecraftia.screen_input import InputRefused, plan_use_sneaking
from minecraftia.screen_observation import Interface
from minecraftia.state import Uncertain
from minecraftia.swim import flat

CHEST_CAPABILITIES = (CHEST_OPEN, CHEST_TRANSFER)
PLAYER_SLOTS = 36


@dataclass(frozen=True)
class ChestSight:
    """Une lecture complète après l'appui : vue de jeu (``world``) ou menu de coffre (``menu``) et ses cases.
    ``block`` : bloc coffre dont le lecteur a reconnu le menu, jamais celui d'un bateau."""

    at: float
    world: bool = False
    position: tuple | None = None
    menu: bool = False
    cells: tuple | None = None
    block: tuple | None = None

    @property
    def usable(self):
        return self.world and self.position is not None


class ScreenChestBoater(ScreenBoater):
    """Une demande d'ouverture. ``menu(après)`` : ``ChestSight`` prise après cet instant."""

    def __init__(self, *args, menu, **options):
        super().__init__(*args, **options)
        self.read_menu, self.opened_at = menu, None

    def report(self):
        seen = None if self.boat is None else self.boat.chest
        return {**super().report(), "chest": None if seen is None else seen.public()}

    def open_chest(self):
        """Ouvre le coffre du bateau de la session, au plus près de sa dernière place connue, et en lit les cases."""
        boat, limits = self.boat, self.limits
        if boat is None:
            raise BoatRefused("no_session_boat", "aucun bateau posé et prouvé par cette session.")
        if boat.broken:
            raise BoatRefused("boat_broken", "ce bateau a été cassé par la session.")
        if not may_hold(boat):
            raise BoatRefused("no_chest", "ce bateau n'a pas de coffre.")
        if boat.aboard:
            raise BoatRefused("still_aboard", "le coffre s'ouvre depuis la terre : leave_boat d'abord.")
        if boat.dimension != self.dimension:
            raise BoatRefused("other_dimension", "le bateau est dans une autre dimension.")
        mode = self.profile.sneak_toggle
        if not mode.ok:
            raise BoatRefused("sneak_mode_unknown", "réglage « S'accroupir » (maintenir ou basculer) non lu.")
        if mode.value:
            raise BoatRefused("sneak_toggled", "« S'accroupir » bascule : le joueur resterait accroupi.")
        level = boat.at[1]
        middle = level + limits.float_height + limits.height / 2
        if not self.zone_ok((boat.near[0], middle, boat.near[1])):
            raise BoatRefused("out_of_zone", "le bateau est hors de la zone autorisée.")
        self._use_plan(CHEST_OPEN)  # raccourci inconnu : refus avant le regard
        start = self._sight().position
        if boat.rider is None and self._masked(start, (boat.near[0], middle, boat.near[1])):
            # Ligne d'entité masquée (vu en jeu, échelle 4) : comme pour monter, main vide ; le menu de 27 cases, qui
            # n'est celui d'aucun bloc, prouve l'ouverture. Rien d'autre à cette place n'en ouvre un.
            self.boat = replace(boat, chest=None)
            self._press_use(CHEST_OPEN, lambda: self._prove_open(start, boat.near))
            return
        aimed = self._find(boat, start, middle)
        sight = self._sight(start, named=True)
        if not sight.entity_known or sight.entity not in boat_entities(boat.item):
            raise BoatRefused("boat_not_found", "le bateau n'est plus visé.")
        self._clickable(sight)  # bloc derrière le bateau
        if sight.held is None or sight.held.item is not None:
            raise BoatRefused("hands_not_empty", "mains vides non prouvées : le clic agirait avec l'objet tenu.")
        self.boat = replace(boat, near=aimed, chest=None)  # ce qui était connu ne vaut plus
        self._press_use(CHEST_OPEN, lambda: self._prove_open(sight.position, aimed))

    def _use_plan(self, label):
        return plan_use_sneaking(self.profile, label=label)

    def _prove_open(self, reference, aimed):
        """Menu de coffre lu, joueur resté à sa place. Un joueur monté à bord est reconnu et rendu comme tel."""
        limits, boat = self.limits, self.boat
        watch = SeatWatch(reference, aimed, boat.at[1], boat.kind, self.since, limits)
        self.in_boat, until = None, self.clock() + limits.board_seconds
        self._wait(limits.settle)
        while self.clock() < until:
            sight = self._guarded(lambda: self.read_menu(self.since), ChestSight)
            if sight.menu and sight.at > self.since:
                self.in_boat = False
                if (sight.block is not None or len(sight.cells) != CHEST_SLOTS or sight.position is None
                        or math.dist(sight.position, reference) > POSITION_ERROR):
                    return self._done("stopped", "other_menu")
                state, used = chest_state(sight.cells)
                self.boat = replace(boat, chest=ChestSeen(state, sight.at, aimed, used))
                self.opened_at = sight.position
                return self._done("opened", "opened")
            if watch.step(sight):
                self.in_boat = True
                self.boat = replace(boat, aboard=True, near=flat(sight.position))
                return self._done("stopped", "boarded_instead")
            self._wait(limits.poll)
        if watch.unmoved:
            self.in_boat = False
            return self._done("stopped", "not_opened")
        return self._done("uncertain", "open_unproven")


# -- raccordement à ``ScreenControl`` ---------------------------------------------------------------------------------

def chest_sight(control, read):
    """``ChestSight`` d'une lecture complète (``ScreenRead``)."""
    observation = read.observation
    position = getattr(getattr(read, "f3", None), "position", None)
    position = tuple(position.value) if position is not None and position.ok else None
    interface, menu = observation.interface, getattr(observation, "menu", None)
    if not interface.ok or interface.value is not Interface.CHEST or menu is None:
        return ChestSight(observation.captured_at, control._game_view(read), position)
    thumbnails = getattr(getattr(read, "interface", None), "thumbnails", None)
    cells = slot_contents(menu, thumbnails)[:-PLAYER_SLOTS]
    block = menu.open_chest.value if menu.open_chest.ok else None
    return ChestSight(observation.captured_at, False, position, True, cells, block)


def note_action(control, label):
    """Avant chaque exécution : une demande qui n'est ni du coffre ni de la reprise fait oublier ce qui en était connu,
    et toute autre que le transfert, que le menu ouvert est le sien."""
    if label not in KEEPS_PROOF and control.boat is not None and control.boat.chest is not None:
        control.boat = replace(control.boat, chest=None)
    if label != CHEST_TRANSFER:
        control.boat_menu = None


def boat_report(control):
    """Champ additif ``boat`` ; ``leash`` : laisse offerte ou non, et pourquoi (BAT-10)."""
    if control.last_boat is None:
        return None
    return {**control.last_boat, "leash": leash_offer(control._client_version())}


def run_chest(control, action, before):
    if action.label == CHEST_TRANSFER:
        _transfer(control, action, before)
        return

    def menu(since):
        return chest_sight(control, control.observer.observe_report(not_before=max(0.0, since)))
    try:
        run_boat(control, action, before, make=ScreenChestBoater, request=ScreenChestBoater.open_chest, menu=menu)
    finally:
        _remember(control)


def _remember(control):
    """``control.boat_menu`` : place du joueur quand le menu du bateau s'est ouvert, ``None`` s'il ne l'est pas."""
    boater = control.boater
    control.boat_menu = boater.opened_at if boater is not None and boater.status == "opened" else None


def _transfer(control, action, before):
    """Pile entière, par le même clic gardé et la même preuve que ``transfer_exact``."""
    boat, place = control.boat, control.boat_menu
    if boat is None or place is None or before.open_chest is not None:
        raise InputRefused("boat_chest_not_open", "boat_chest_not_open : ce menu n'est pas prouvé celui du bateau.")
    if math.dist(place, before.reading.position) > POSITION_ERROR:
        raise InputRefused("moved", "moved : le joueur a bougé depuis l'ouverture du coffre.")
    source = control._transfer_source(action, before)
    control.boat = replace(boat, chest=None)  # inconnu tant que le contenu n'est pas relu
    result = control._stack("transfer_exact", source, catalogue=(action, before))
    if result.status == "done":
        return
    if result.status == "refused":  # aucun clic : ce qui était lu vaut encore
        control.boat = boat
        raise InputRefused(result.reason, f"Transfert refusé avant tout clic : {result.reason}.")
    raise Uncertain(f"Transfert non prouvé ({result.status} : {result.reason}) : relire sans renvoyer.")


def chest_proven(control, action, after):
    """Preuve pour ``Engine.confirm``, qui a déjà vérifié l'écran ou les deux inventaires."""
    if action.label == CHEST_TRANSFER:
        boat = control.boat
        if boat is None:
            raise Uncertain("Aucun bateau de la session : contenu du coffre non attribué.")
        state, used = chest_state(inventory_view(after, "chest"))
        control.boat = replace(boat, chest=ChestSeen(state, after.captured_at, boat.near, used))
        return
    try:
        boat_proven(control, action, after)
    finally:
        _remember(control)
    if control.boater.status == "opened" and (after.reading.screen != "coffre" or after.open_chest is not None):
        raise Uncertain("Le coffre du bateau n'est pas relu ouvert ; relire, aucun renvoi.")


__all__ = ["CHEST_CAPABILITIES", "ChestSight", "ScreenChestBoater", "boat_report", "chest_proven", "chest_sight",
           "note_action", "run_chest"]
