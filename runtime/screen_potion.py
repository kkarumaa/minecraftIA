"""Boire une potion tenue, lire effets et équipement au backend écran : ``drink_potion`` et ``read_effects`` (SUB-01,
SUB-02, docs/eau-et-bateaux.md, tâche D1). Les décisions sont dans ``minecraftia.potions`` et ``minecraftia.effects``.
**Simulation seulement.**

Une **visite** de l'inventaire (``Visit``) reprend la lecture complète de ``screen_inventory`` : ouverture par le
raccourci du profil, lecture, fermeture prouvée. Menu ouvert, elle lit en plus le panneau des effets, puis l'infobulle
de quelques cases : un déplacement du pointeur par case, aucun bouton.

``drink_potion`` : visite (type de la potion tenue, effets présents), refus motivé, maintien borné de ``key.use`` en vue
de jeu, seconde visite. Jamais de second maintien. Arrêt d'urgence, focus perdu, envoi en échec : tout est relâché et
**aucune** entrée ne suit, pas même la seconde visite.
"""

import math

from runtime.minecraft_control import ControlError
from runtime.screen_batch import Batch
from runtime.screen_control import EatAbsent, InputAborted, InputStopped
from runtime.screen_effects import effect_sprites, look_icons
from runtime.screen_inventory import InventoryUncertain, _FullRead
from runtime.screen_tracker import ScreenTracker

from minecraftia.bucket import interactive, plain
from minecraftia.effects import DURATION_STYLE, read_panel
from minecraftia.engine import Stopped
from minecraftia.menu_roles import slot_indices
from minecraftia.potions import (
    DRINK_SECONDS,
    DRINK_SETTLE,
    EMPTY,
    GEAR,
    REFUSALS,
    drink_refusal,
    enchantments,
    potion_kinds,
    prove_drink,
    read_tooltip_lines,
)
from minecraftia.screen_click import HOVER_SETTLE, TOOLTIP_FRAMES
from minecraftia.screen_input import InputRefused, plan_move_to, resolve_binding
from minecraftia.screen_observation import Interface
from minecraftia.screen_text import TemplateGlyphReader
from minecraftia.state import FocusLost, Uncertain

FRAME_WAIT = 0.05  # s entre deux trames d'une infobulle attendue
WATCH_STEP = 0.05  # s au plus entre deux lectures pendant le maintien
ICON_AFTER = 1.0  # s de maintien avant de chercher l'icône du nouvel effet


class Visit(_FullRead):
    """Lecture complète de l'inventaire, plus ``effects`` (``{effet: secondes}``, ``None`` : non lisibles), lus à
    ``read_at``, et ``lines`` : infobulle de chaque case de ``slots`` (``None`` : illisible ; ``("",)`` : case vide)."""

    def __init__(self, control, slots):
        super().__init__(control)
        self.slots, self.lines, self.effects, self.read_at = slots, {}, None, None

    def _read_menu(self, opened):
        reading, why = super()._read_menu(opened)
        read = self.control.observer.last_read
        if reading is None or read is None:
            return reading, why
        try:
            self._read_effects(read)
            for slot in self.slots:
                self.lines[slot] = self._hover(read, slot)
        except (Stopped, FocusLost):
            raise
        except (Uncertain, ControlError) as error:
            if isinstance(error, InputAborted) and (error.emitted or error.code == "focus_lost"):
                raise  # envoi en échec ou focus perdu : aucune entrée ne suit, pas même la fermeture
            self._journal("read_failed", getattr(error, "code", "unreadable"), str(error))
        return reading, None

    def _read_effects(self, read):
        """Panneau des effets sur une trame neuve qui montre encore ce même menu."""
        config, scale = self.control.observer.config, read.interface.layout.scale
        captured = self.control.inputs.source.grab()
        Batch(self.control, "inventory")._confirm(read, 0)(captured)
        reader = TemplateGlyphReader(config.font, scale, style=DURATION_STYLE)
        self.effects = read_panel(captured.frame, read.interface.layout.region("gui"), scale,
                                  effect_sprites(self.control), reader, captured_at=captured.captured_at)
        self.read_at = captured.captured_at

    def _move(self, read, point, confirm=None):
        plan = plan_move_to(tuple(point), read.observation.window.size, label="effect_hover",
                            limits=self.control.limits)
        self.control.last_input = self.control.inputs.run(plan, confirm=confirm)

    def _hover(self, read, slot):
        """Infobulle de la case ``slot`` : un déplacement gardé par le menu, des trames où le curseur est sur la case,
        puis retour au point de stationnement, qui rend le menu lisible pour sa fermeture."""
        menu, layout = read.observation.menu, read.interface.layout
        content, cell = menu.slots[slot].item, layout.slots[slot]
        if content.ok and content.value is None:
            return (EMPTY,)
        if (menu.cursor_empty.value is not True or not layout.verified[slot] or read.parking_point is None
                or cell.contains(tuple(read.parking_point))):
            return None
        self._stop()
        self._move(read, cell.center, Batch(self.control, "inventory")._confirm(read, slot))
        try:
            lines = self._tooltip(cell)
        except (Stopped, FocusLost):
            raise  # aucune entrée ensuite : le pointeur reste où il est
        except Uncertain:
            lines = None
        self._stop()
        self._move(read, read.parking_point)
        return lines

    def _tooltip(self, cell):
        control = self.control
        reader = control._tooltip_readers()[0]
        for _ in range(TOOLTIP_FRAMES):
            frame = control.inputs.source.grab(not_before=control.inputs.clock() + HOVER_SETTLE)
            cursor = frame.cursor.client_xy
            if not frame.cursor.showing or cursor is None or not cell.contains(cursor):
                return None
            lines = read_tooltip_lines(frame.frame, tuple(cursor), reader, captured_at=frame.captured_at)
            if lines is not None:
                return lines
            control._pause(FRAME_WAIT)
        return None


def _visit(control, slots, *, drunk=False):
    """Mène une ``Visit`` et inscrit ses effets dans la session. Rien n'a changé dans le monde : un échec dont la vue de
    jeu est prouvée retrouvée, ou qui n'a rien émis, est un refus simple, sauf après avoir bu (``drunk``)."""
    visit = Visit(control, slots)
    control.effects.forget()
    try:
        reading = visit.run()
    except InputAborted as error:
        error.emitted = error.emitted or visit.touched or drunk  # jamais « sans entrée » après une touche émise
        raise
    except Stopped as error:
        if visit.touched or drunk:
            raise
        raise InputStopped("stopped", str(error), emitted=False, completed=0,
                           ended_at=control.inputs.clock()) from error
    except (Uncertain, ControlError) as error:
        code = "focus_lost" if isinstance(error, FocusLost) else getattr(error, "code", "read_failed")
        closed = isinstance(error, InventoryUncertain) and code == "inventory_unreadable"
        if drunk or visit.touched and not closed:
            raise
        raise InputRefused(code, f"{code} : {error}") from error
    control.effects.note_panel(visit.effects, visit.read_at, reading.session_id)
    return visit


def _names(control):
    """Fichier de langue du client, ou ``{}``."""
    loader = getattr(control.observer, "names_loader", None)
    language = control.observer.profile.language
    try:
        return (loader(language.value if language.ok else None) or {}) if loader is not None else {}
    except Stopped:
        raise
    except Uncertain:
        return {}


def _refuse(report, code, message=""):
    report["reason"] = code
    raise InputRefused(code, f"{code} : {message or REFUSALS.get(code, code)}")


def run_potion(control, action, before):
    """Exécute ``drink_potion`` ou ``read_effects`` ; compte rendu dans ``control.last_potion``, même interrompu."""
    control.last_potion = None  # un refus d'emblée ne rend jamais le compte rendu d'une demande précédente
    control._internal_request(action)
    if control.stack_pending is not None:
        raise InputRefused("pending", "Un effet reste sans preuve : aucune entrée.")
    control.last_potion = report = {"status": "refused", "reason": "", "effect": action.item, "pressed": False,
                                    "duration": 0.0, "effects": None, "gear": None}
    try:
        (_read_effects if action.label == "read_effects" else _drink)(control, action, before, report)
    except (Uncertain, ControlError) as error:
        cut = "stopped" if isinstance(error, Stopped) else "focus_lost" if isinstance(error, FocusLost) else None
        report["reason"] = cut or report["reason"] or getattr(error, "code", "uncertain")
        # Sans refus simple (``InputRefused`` qui n'a rien émis), l'effet reste à relire par le moteur.
        if report["status"] == "refused" and not (isinstance(error, InputRefused)
                                                  and not getattr(error, "emitted", False)):
            report["status"] = "interrupted"
        raise
    finally:
        control._journal("verification", action.label, report["reason"] or report["status"],
                         f"{report['status']} ; effets lus : {report['effects']}.")


def _read_effects(control, action, before, report):
    visit = _visit(control, tuple(GEAR))
    lang = _names(control)
    report["gear"] = {piece: enchantments(visit.lines.get(slot), slot, lang) for slot, (piece, _) in GEAR.items()}
    report["effects"] = visit.effects
    if visit.effects is None:
        _refuse(report, "effects_unread")
    report.update(status="read", reason="read")


def _view(control):
    """Vue de jeu de la dernière lecture : ``(lecture, case choisie)`` ; ``InputRefused`` sinon."""
    read = control.observer.last_read
    hud = getattr(read, "hud", None)
    if not control._game_view(read) or hud is None or not hud.selected.ok:
        raise InputRefused("not_game_view", "not_game_view : vue de jeu ou case choisie non lue.")
    return read, hud.selected.value


def _aimed_id(control, block):
    """Identifiant du bloc visé ``block``, par une lecture réduite neuve, ou ``None`` s'il n'est pas lu. La lecture
    complète ne le donne pas : ``target_type`` ne nomme que coffre, établi, four et lit, et vaut ``None`` ailleurs."""
    if control._tracker is None:
        control._tracker = ScreenTracker(control.observer)
    control._tracker.layout = None
    try:
        track = control._tracker.read()
    except Stopped as error:  # aucune entrée en cours : refus simple, avec le vrai motif
        raise InputStopped("stopped", str(error), emitted=False, completed=0,
                           ended_at=control.inputs.clock()) from error
    except FocusLost as error:
        raise InputRefused("focus_lost", f"focus_lost : {error}") from error
    except Uncertain:
        return None
    seen, name = track.target_block, track.target_id
    same = track.usable and seen.ok and seen.value is not None and tuple(seen.value) == tuple(block)
    return name.value if same and name.ok and name.value else None


def _aim_refusal(control, f3):
    """Un clic sur un bloc ou une entité pourrait l'actionner au lieu de faire boire. ``None`` : rien n'est visé, ou un
    bloc plein ordinaire. ``target_unread`` : visée non lue ; ``target_interactive`` : bloc interactif ou entité lus ;
    ``target_doubtful`` : bloc lu dont l'effet d'un clic n'est pas connu (pupitre, pancarte, plante, mod…)."""
    block, entity = getattr(f3, "target_block", None), getattr(f3, "target_entity", None)
    if block is None or not block.ok or entity is None or not entity.ok:
        return "target_unread"
    if entity.value is not None:
        return "target_interactive"
    if block.value is None:
        return None
    kind = getattr(f3, "target_type", None)
    if kind is not None and kind.ok and kind.value is not None:
        return "target_interactive"  # coffre, établi, four ou lit
    name = _aimed_id(control, block.value)
    if name is None:
        return "target_unread"
    if interactive(name):
        return "target_interactive"
    return None if plain(name) else "target_doubtful"


def _drink(control, action, before, report):
    effect, seconds = action.item, action.quantity
    use = resolve_binding(control.observer.profile, "key.use")
    control._break_read(before)
    read, selected = _view(control)
    why = _aim_refusal(control, read.f3)
    if why is not None:
        _refuse(report, why, "viser un bloc ordinaire, ou rien, avant de boire.")
    slot = slot_indices(Interface.INVENTORY, "player_hotbar")[selected]
    first = _visit(control, (slot,))
    lines = first.lines.get(slot)
    report["effects"] = first.effects
    why = drink_refusal(effect, seconds, effects=first.effects, title=lines[0] if lines else None,
                        kinds=potion_kinds(_names(control)))
    if why is not None:
        _refuse(report, why)
    read, now_selected = _view(control)  # lecture qui a prouvé la fermeture
    why = "slot_changed" if now_selected != selected else _aim_refusal(control, read.f3)
    if why is not None:
        _refuse(report, why, "la main ou la visée a changé pendant la lecture de l'inventaire.")
    _hold(control, use, effect, effect in first.effects, read, report)
    control._pause(DRINK_SETTLE)
    second = _visit(control, (slot,), drunk=True)
    after = second.lines.get(slot)
    report["effects"] = second.effects
    elapsed = 0.0 if second.read_at is None else second.read_at - first.read_at
    status, reason = prove_drink(effect, before=first.effects, after=second.effects, elapsed=elapsed,
                                 title_before=lines[0], title_after=after[0] if after else None)
    report.update(status=status, reason=reason)
    if status == "failed":
        raise EatAbsent("effect_absent : ni effet ni objet tenu changés ; rien n'a été bu, rien n'est en attente.")
    if status != "drunk":
        raise Uncertain(f"Potion non prouvée bue ({reason}) : relire sans renvoyer.")


def _hold(control, use, effect, had, read, report):
    """Maintien borné de ``key.use``, gardé comme un repas (``ScreenControl._eat``). Relâché dès que l'icône du nouvel
    effet apparaît : tenue plus longtemps, la touche servirait la fiole vide."""
    clock, limits = control.inputs.clock, control.break_limits
    start = read.f3.position.value if read.f3.position.ok else None
    if control._tracker is None:
        control._tracker = ScreenTracker(control.observer)
    control._tracker.layout = None
    began = clock()
    deadline = began + DRINK_SECONDS
    state = {"blind": None, "released": "done"}

    def seen():
        if had or clock() - began < ICON_AFTER:
            return False
        try:
            return effect in look_icons(control)[0]
        except (Stopped, FocusLost):
            raise
        except Uncertain:
            return False

    def step():
        now = clock()
        if now >= deadline or seen():
            return None
        try:
            track = control._tracker.read()
        except (Stopped, FocusLost):
            raise
        except Uncertain:
            track = None
        if track is None or not track.usable:
            state["blind"] = now if state["blind"] is None else state["blind"]
            if now - state["blind"] > limits.blind_max:
                state["released"] = "view_lost"
                return None
        else:
            state["blind"] = None
            if start is not None and math.dist(track.position.value, start) > limits.position_tolerance:
                state["released"] = "moved"
                return None
        control.inputs.sleep(max(0.0, min(WATCH_STEP, deadline - clock())))
        return {use}

    try:
        done = control.inputs.hold_during((use,), step, max_seconds=DRINK_SECONDS + 1.0, label="drink_potion")
    except InputAborted as error:
        report["pressed"] = error.emitted
        control._journal("aborted", "drink_potion", error.code, f"entrée émise : {error.emitted} ; {error}")
        raise
    report.update(pressed=True, duration=round(done.ended_at - began, 2))
    control.last_input = done
    control._journal("input", "drink_potion", state["released"], "key.use relâchée.", at=done.ended_at)


def potion_proven(control):
    """Preuve pour le moteur. Une demande interrompue ou douteuse est close par sa lecture distincte en vue de jeu, sans
    aucune entrée et sans rien supposer : ``unknown``, jamais une réussite, jamais renvoyée. Les effets sont oubliés :
    la demande suivante relit l'inventaire avant de boire."""
    report = control.last_potion
    if report is None:
        raise Uncertain("Aucune potion bue ni effet lu par cette session.")
    if report["status"] in ("interrupted", "uncertain"):
        control.effects.forget()
        report["status"] = "unknown" if report["pressed"] else "stopped"


__all__ = ["Visit", "potion_proven", "run_potion"]
