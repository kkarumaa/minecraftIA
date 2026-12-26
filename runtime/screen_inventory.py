"""Lecture de l'inventaire complet du joueur par le backend écran (``PlayerInventoryReader``, monde-ramasser R2).

``read_player(control, "full")`` part de la **vue de jeu**, ouvre le menu du joueur par le raccourci effectif
``key.inventory`` du profil (jamais une touche codée en dur), prouve le menu ``inventory`` par une lecture distincte,
lit les 36 cases du joueur et la main secondaire (lecture complète curseur garé, ``Batch.read_parked``), le referme par
Échap (``plan_close``) et prouve le retour en vue de jeu. Une action à la fois, chacune précédée d'une observation
récente de la bonne fenêtre (premier plan, interface attendue, aucun effet en attente, arrêt d'urgence vérifié) et
suivie d'une lecture distincte (postérieure à l'entrée) qui prouve l'effet ; jamais de renvoi d'une touche dont l'effet
est inconnu. Toutes les entrées sont relâchées après tout échec (``ScreenInputs.run``).

``"hotbar"`` : lecture neuve sans entrée de la barre rapide en vue de jeu (``minecraftia.hotbar``, lot
``monde-barre-rapide``), cases 9 à 35 non lues ; ``hotbar_unavailable`` si elle est illisible.

Issues (``Uncertain``, ``code``) : ``hotbar_unavailable`` ; refus **sans entrée** (``not_in_world``, ``suspended``,
``pending``, ``read_failed``, ``focus_lost``, ``stale``, ``observation_blocked``, ``profile_blocking``,
``window_minimized``, ``unknown_binding``…) ; ``inventory_not_opened`` (une seule touche émise, menu non prouvé, rien
d'autre n'est envoyé) ; ``inventory_unreadable`` (menu ouvert puis **refermé et prouvé** mais illisible) ;
``inventory_left_open`` (la lecture a été tentée, la fermeture n'est pas prouvée : le menu du joueur peut être resté
ouvert). L'arrêt d'urgence lève ``Stopped`` sans aucune entrée de plus (le message dit si le menu peut être resté
ouvert) et suspend l'entretien. Niveau de preuve : simulation."""

from __future__ import annotations

from dataclasses import replace

from runtime.minecraft_control import ControlError
from runtime.screen_batch import Batch
from runtime.screen_control import NOT_BEFORE_MARGIN, InputAborted

from minecraftia.collect_drops import PlayerReading
from minecraftia.engine import MAX_AGE, Stopped
from minecraftia.menu_roles import slot_indices
from minecraftia.screen_actions import plan_close
from minecraftia.screen_input import InputRefused, plan_keytap
from minecraftia.screen_observation import BLOCKING_PROBLEMS, Interface
from minecraftia.screen_profile import ProfileReason
from minecraftia.state import FocusLost, Uncertain

LABEL = "read_player"
OPEN_BINDING = "key.inventory"
MAX_NAMED = 4  # cases nommées par survol au plus par lecture complète
CLOSE_TRIES = 2  # la seconde tentative n'existe que si la première n'a émis aucune entrée


class InventoryUncertain(Uncertain):
    """Lecture complète non menée à terme ; ``code`` est le motif stable (voir le module)."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def player_cells(contents):
    """Cases du joueur dans l'ordre de ``PlayerReading`` (0 à 8 : barre rapide ; 9 à 35 : inventaire principal) d'après
    le contenu du menu ``inventory`` (rôles ``player_hotbar`` puis ``player_main`` de ``menu_roles``). Chaque case vaut
    ``None`` (vide prouvée), ``(objet, quantité)`` ou ``False`` (non lue ou non identifiée : jamais devinée)."""
    indices = (*slot_indices(Interface.INVENTORY, "player_hotbar"), *slot_indices(Interface.INVENTORY, "player_main"))
    return tuple(_cell(contents[i]) for i in indices)


def menu_complete(view):
    """Vrai si ``view`` est le menu du joueur lu avec toutes ses cases."""
    return (view is not None and view.kind is Interface.INVENTORY
            and len(getattr(view, "contents", None) or ()) > max(slot_indices(Interface.INVENTORY, "player_main")))


def menu_reading(read, view):
    """``PlayerReading`` complète d'un menu ``inventory`` lu curseur garé."""
    offhand = slot_indices(Interface.INVENTORY, "offhand")[0]
    observation = read.observation
    return PlayerReading("full", player_cells(view.contents), None, _cell(view.contents[offhand]),
                         observation.captured_at, str(getattr(observation, "session_id", "") or ""))


def _cell(slot):
    if slot is None:
        return None
    if slot is False:
        return False
    try:
        item, count = slot
    except (TypeError, ValueError):
        return False
    return (item, count) if isinstance(item, str) and type(count) is int and count > 0 else False


def read_player(control, source, since=None):
    """``PlayerInventoryReader.read_player`` du backend écran : ``PlayerReading`` ou ``Uncertain`` (voir le module).
    ``since`` : lecture complète précédente ; les cases devenues illisibles depuis sont nommées par leur infobulle."""
    if source == "hotbar":
        return hotbar_reading(control)
    if source != "full":
        raise InventoryUncertain("unknown_source", f"Source d'inventaire inconnue : {source!r} (« full » attendu).")
    return _FullRead(control, since).run()


def hotbar_cells(hotbar):
    """Neuf cases de ``HotbarReading`` (lot ``monde-barre-rapide``) au format de ``PlayerReading`` : ``None`` (vide
    prouvée), ``(objet, quantité)`` si objet et quantité sont lus, sinon ``False`` (jamais devinée)."""
    cells = []
    for slot in hotbar.slots:
        if not slot.item.ok:
            cells.append(False)
        elif slot.item.value is None:
            cells.append(None)
        elif slot.count.ok and type(slot.count.value) is int and slot.count.value > 0:
            cells.append((slot.item.value, slot.count.value))
        else:
            cells.append(False)
    return tuple(cells)


def hotbar_reading(control):
    """``read_player("hotbar")`` : une lecture neuve **sans entrée** en vue de jeu, barre rapide lue par
    ``minecraftia.hotbar`` ; cases 9 à 35 et main secondaire ``False`` (non lues). ``hotbar_unavailable`` si la vue de
    jeu n'est pas lue ou si la barre ne l'est pas : l'appelant passe alors à la lecture complète."""
    read = _FullRead(control)._look()
    if read is None or _FullRead._interface(read) is not Interface.WORLD:
        raise InventoryUncertain("hotbar_unavailable", "Barre rapide illisible : vue de jeu non lue.")
    hotbar = getattr(read, "hotbar", None)
    if hotbar is None or len(hotbar.slots) != 9:
        raise InventoryUncertain("hotbar_unavailable", "Barre rapide non lue par l'observateur.")
    selected = hotbar.selected.value if hotbar.selected.ok and hotbar.selected.value in range(9) else None
    observation = read.observation
    return PlayerReading("hotbar", hotbar_cells(hotbar) + (False,) * 27, selected=selected, offhand=False,
                         at=observation.captured_at, session_id=str(getattr(observation, "session_id", "") or ""))


class _FullRead:
    def __init__(self, control, since=None):
        self.control, self.since = control, since
        self.touched = False  # une entrée a été émise : le menu peut être ouvert

    # -- journal, arrêt, lecture ----------------------------------------------------------------------

    def _journal(self, kind, code, detail="", **fields):
        self.control._journal(kind, LABEL, code, detail, **fields)

    def _stop(self):
        try:
            self.control.inputs.desktop.check_stop()
        except ControlError as error:
            raise Stopped(str(error)) from error

    def _look(self, floor=0.0):
        """Lecture sans stationnement ; ``None`` si illisible (journalisé par le contrôleur)."""
        self._stop()
        options = {"not_before": floor} if floor else {}
        return self.control._read_for_maintenance(**options)

    @staticmethod
    def _interface(read):
        field = read.observation.interface
        return field.value if field.ok and field.value is not Interface.UNKNOWN else None

    def _problem(self, read):
        """Motif qui interdit toute entrée sur cette lecture, ou ``None`` : profil, fenêtre, premier plan, lecture
        périmée ou incohérente."""
        control, observation = self.control, read.observation
        profile = control.observer.profile
        blocking = [r for r in profile.reasons if r is not ProfileReason.UNKNOWN_FORMAT]
        if blocking:
            return "profile_blocking", "Profil bloquant : " + ", ".join(r.value for r in blocking)
        if observation.window.minimized:
            return "window_minimized", "La fenêtre de jeu est réduite : aucune entrée."
        if not observation.window.foreground:
            return "focus_lost", "La fenêtre de jeu n'est pas au premier plan : aucune entrée."
        if any(p.code in BLOCKING_PROBLEMS for p in observation.problems):
            return "observation_blocked", "Observation périmée ou incohérente : aucune entrée."
        if control.observer.clock() - observation.captured_at > MAX_AGE:
            return "stale", "Observation périmée : aucune entrée."
        return None

    def _error(self, code, message):
        error = FocusLost(message) if code == "focus_lost" else InventoryUncertain(code, message)
        self._journal("decision", code, message, act=False)
        return error

    # -- entrées --------------------------------------------------------------------------------------

    def _press(self, plan, label):
        """Une impulsion gardée. ``InputAborted`` propagé (après relâchement) ; ``Stopped`` si arrêt d'urgence."""
        self._stop()
        try:
            report = self.control.inputs.run(plan)
        except InputAborted as error:
            if error.emitted:
                self.touched = True
            self._journal("aborted", error.code, f"{label} : entrée émise : {error.emitted} ; {error}")
            raise
        self.touched = True
        self.control.last_input = report
        self._journal("input", label, f"{label} émis.", at=report.ended_at)
        return report

    def _prove(self, expected, *, after_seq, ended_at, settle, label):
        """Lectures distinctes (au plus ``max_rereads``) jusqu'à voir ``expected`` ; rend la lecture ou ``None``.
        Aucune entrée : seule la latence se rattrape par la relecture."""
        control = self.control
        floor = ended_at + max(control.settle, settle) + NOT_BEFORE_MARGIN
        control._pause(floor - control.inputs.clock())
        for count in range(control.max_rereads):
            if count:
                control._pause(control.reread_delay)
            read = self._look(floor)
            if read is None:
                continue
            observation = read.observation
            if observation.seq <= after_seq or observation.captured_at < ended_at + control.settle:
                self._journal("verification", "not_distinct", f"{label} : lecture non postérieure à l'entrée.")
                continue
            if self._problem(read) is not None and self._interface(read) is expected:
                self._journal("verification", "unsound", f"{label} : lecture inexploitable.",
                              read_seq=observation.seq)
                continue
            seen = self._interface(read)
            self._journal("verification", f"{label}_{'proven' if seen is expected else 'absent'}",
                          f"Interface lue : {getattr(seen, 'value', None)}.", read_seq=observation.seq)
            if seen is expected:
                return read
        return None

    # -- séquence -------------------------------------------------------------------------------------

    def run(self):
        try:
            return self._run()
        except Stopped as error:
            self.control._suspend(LABEL, "stopped", str(error))
            if not self.touched:
                raise
            raise Stopped(f"{error} Le menu du joueur peut être resté ouvert.") from error

    def _start(self):
        control = self.control
        if control.suspended is not None:
            raise self._error("suspended", f"Entretien suspendu ({control.suspended}) : aucune entrée.")
        if control.stack_pending is not None or control.batch_pending is not None:
            raise self._error("pending", "Un effet reste sans preuve : réconcilier d'abord, aucune entrée.")
        self._stop()
        control.guard()
        read = self._look()
        if read is None:
            raise self._error("read_failed", "Lecture impossible : aucune entrée.")
        problem = self._problem(read)
        if problem is not None:
            raise self._error(*problem)
        if self._interface(read) is not Interface.WORLD:
            raise self._error("not_in_world", "Le départ doit être la vue de jeu : aucune entrée.")
        return read

    def _run(self):
        control = self.control
        start = self._start()
        try:
            plan = plan_keytap(control.observer.profile, OPEN_BINDING, limits=control.limits)
        except InputRefused as error:
            raise self._error(error.code, f"Raccourci {OPEN_BINDING} inutilisable : {error}") from error
        ended_at, after_seq = control.inputs.clock(), start.observation.seq
        try:
            report = self._press(plan, "open_inventory")
            ended_at, after_seq = report.ended_at, report.frame_seq
        except Stopped:
            raise
        except InputAborted as error:
            if not error.emitted:
                raise self._error(error.code, f"Ouverture refusée avant toute entrée : {error}") from error
            ended_at = error.ended_at  # entrée interrompue : l'effet est inconnu, il se prouve ou ne se prouve pas
        proof = self._prove(Interface.INVENTORY, after_seq=after_seq, ended_at=ended_at,
                            settle=control.open_settle, label="open")
        if proof is None:
            raise self._error("inventory_not_opened", "Le menu du joueur n'est pas prouvé ouvert après l'appui sur "
                              f"{OPEN_BINDING} : rien d'autre n'est envoyé (aucun renvoi), relire l'état.")
        reading, failure = self._read_menu(proof)
        closed = self._close()
        if not closed:
            raise self._error("inventory_left_open", "Le menu du joueur peut être resté ouvert : fermeture par Échap "
                              "non prouvée (vue de jeu non relue)" + (f" ; lecture : {failure}." if failure else "."))
        if reading is None:
            raise self._error("inventory_unreadable", f"Inventaire illisible ({failure}) ; menu refermé et prouvé.")
        self._journal("verification", "full_read", "Inventaire complet lu, menu refermé et vue de jeu prouvée.")
        return reading

    def _read_menu(self, opened):
        """Lecture complète curseur garé du menu ouvert ; ``(PlayerReading, None)`` ou ``(None, motif)``. L'arrêt
        d'urgence se propage ; tout autre échec laisse la fermeture à l'appelant."""
        batch = Batch(self.control, "inventory")
        # La lecture qui a prouvé l'ouverture dit déjà s'il faut garer le pointeur : une lecture de moins.
        hidden = opened.interface.layout is not None and opened.parking_point is not None \
            and batch._must_park(opened, opened.interface.layout)
        try:
            read, view = batch.read_parked(park_with=opened if hidden else None)
        except Stopped:
            raise
        except (Uncertain, ControlError) as error:
            self._journal("read_failed", getattr(error, "code", "unreadable"), str(error))
            return None, str(error)
        if not menu_complete(view):
            self._journal("read_failed", "not_inventory", "La lecture complète n'est pas celle du menu du joueur.")
            return None, "menu lu autre que le menu du joueur"
        if view.cursor_empty is not True:
            self._journal("verification", "cursor_not_proven_empty", "Curseur non prouvé vide (informatif).")
        return self._named(read, menu_reading(read, view)), None

    def _named(self, read, reading):
        """Cases occupées, non identifiées et qui ne l'étaient pas avant (``since``) : au plus ``MAX_NAMED`` survols,
        sans clic, lisent leur nom. Vu en jeu : la texture animée de la prismarine n'a pas de gabarit, et le gain d'un
        cassage restait sans preuve. Un nom illisible ou ambigu laisse la case inconnue."""
        if self.since is None:
            return reading
        indices = (*slot_indices(Interface.INVENTORY, "player_hotbar"),
                   *slot_indices(Interface.INVENTORY, "player_main"))
        cells = list(reading.slots)
        fresh = [n for n, cell in enumerate(cells) if cell is False and self.since.slots[n] is not False]
        for n in fresh[:MAX_NAMED]:
            count = read.observation.menu.slots[indices[n]].count
            if not count.ok or type(count.value) is not int or count.value <= 0:
                continue
            try:
                names = self.control._item_names()
            except Uncertain:
                break
            result = self.control.hover_slot(indices[n], read=read)
            if result.status != "done":
                break  # menu ou pointeur douteux : aucune autre case
            read = result.read
            again = read.observation.menu.slots[indices[n]].count
            if not again.ok or again.value != count.value:
                continue  # la case a changé pendant le survol
            ids = names.ids(result.tooltip.value) if result.tooltip.ok and result.tooltip.value else ()
            if len(ids) == 1:
                cells[n] = (ids[0], count.value)
        return replace(reading, slots=tuple(cells))

    def _close(self):
        """Une fermeture par Échap prouvée par une lecture distincte de la vue de jeu. Vrai si la vue de jeu est
        prouvée. Une seule touche est émise : la seconde tentative n'a lieu que si la première a été refusée avant
        toute entrée (jamais de renvoi, un Échap de trop ouvrirait le menu de pause)."""
        control = self.control
        for _ in range(CLOSE_TRIES):
            read = self._look()
            if read is None:
                return False
            seen = self._interface(read)
            if seen is Interface.WORLD and self._problem(read) is None:
                self._journal("verification", "close_proven", "Vue de jeu lue : menu déjà fermé.",
                              read_seq=read.observation.seq)
                return True
            problem = self._problem(read)
            if seen is not Interface.INVENTORY or problem is not None:
                self._journal("decision", "close_refused", problem[1] if problem else
                              "Menu du joueur non lu : aucun Échap.", act=False)
                return False
            try:
                plan = plan_close(control.observer.profile, control.fixed, via="escape", limits=control.limits)
                report = self._press(plan, "close_inventory")
            except Stopped:
                raise
            except InputAborted as error:
                if not error.emitted:
                    continue
                ended_at, after_seq = error.ended_at, read.observation.seq
            except InputRefused as error:
                self._journal("decision", error.code, str(error), act=False)
                return False
            else:
                ended_at, after_seq = report.ended_at, report.frame_seq
            return self._prove(Interface.WORLD, after_seq=after_seq, ended_at=ended_at, settle=0.0,
                               label="close") is not None
        return False


__all__ = ["InventoryUncertain", "player_cells", "read_player"]
