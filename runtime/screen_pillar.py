"""Exécution du pilier (``minecraftia.pillar``) par ``ScreenControl`` : ``pillar_up`` et ``pillar_down``.

Chaque pas : regard vers le bas prouvé, **un** maintien surveillé (``hold_during`` : focus, arrêt d'urgence, délai,
relâchement garanti), puis une lecture complète distincte. ``pillar_down`` ne casse que le bloc du dessus du pilier
posé **et prouvé par cette session** (``control.pillar``) : seule exception à « ne jamais casser le bloc qui porte le
joueur » (accord du joueur, 2026-12-19).
"""

import math
import time

from runtime.screen_tracker import ScreenTracker

from minecraftia.block_break import permits
from minecraftia.block_place import PlaceAbsent, support_use
from minecraftia.navigation import POSITION_ERROR
from minecraftia.pillar import (
    BLIND_MAX,
    FALL_SECONDS,
    LOOK_DOWN,
    UP_SECONDS,
    RestWatch,
    UpMonitor,
    column,
    item_refusal,
    stance_refusal,
)
from minecraftia.screen_input import InputRefused, resolve_binding
from minecraftia.screen_observation import Interface
from minecraftia.state import Uncertain
from minecraftia.terrain import SOLID

FALL_HOLD = 0.15  # s : appui gardé pendant la chute, sous les 5 ticks d'attente du jeu ; à qualifier
LONG_HOLD = 0.45  # s : appui assez long pour cela et pour une lecture complète pendant l'appui
DOWN_TURNS = (0.0, 90.0, 180.0)  # lacets essayés, en degrés, quand F3 est illisible vers le bas


def _refuse(found):
    if found is not None:
        raise InputRefused(found[0], f"{found[0]} : {found[1]}.")


def _prepare(control, before):
    """Regard vers le bas, puis lecture réduite : ``(pieds, bloc sous les pieds, identifiant lu)``."""
    position = tuple(before.reading.position)
    _refuse(stance_refusal(position))
    for turn in DOWN_TURNS:  # un décor clair peut cacher une ligne de F3 sous ce lacet : le suivant change le fond
        look = control.look_by(to=((before.reading.yaw + turn + 180.0) % 360.0 - 180.0, LOOK_DOWN),
                               **control._quick_options())
        if look.status == "unverified":
            raise Uncertain(f"Regard vers le bas non prouvé ({look.reason}) : relire.")
        if look.status != "aligned":
            raise InputRefused(f"look_{look.status}",
                               f"look_{look.status} : regard vers le bas refusé ({look.reason}).")
        if control._tracker is None:
            control._tracker = ScreenTracker(control.observer)
        try:
            reading = control._tracker.read() if control._quick_tracker() is not None else None
            if reading is None or not reading.usable or not reading.target_id.ok:
                control._tracker.layout = None
                reading = control._tracker.read()
            break
        except Uncertain as error:
            if turn == DOWN_TURNS[-1]:
                raise InputRefused("unreadable", f"unreadable : {error}") from error
    if not reading.usable or math.dist(reading.position.value, position) > POSITION_ERROR:
        raise InputRefused("moved", "moved : position illisible ou changée pendant le regard.")
    x, z = column(position)
    under = (x, round(position[1]) - 1, z)
    block, name = reading.target_block, reading.target_id
    if not (block.ok and block.value is not None and tuple(block.value) == under and name.ok and name.value):
        raise InputRefused("floor_unreadable", "floor_unreadable : le bloc sous les pieds n'est pas lu.")
    return position, under, name.value


def _final(control, quick=True):
    """``(position, bloc visé, identifiant)`` après le pas : lecture complète distincte en vue de jeu, puis lecture
    réduite pour l'identifiant. Enchaînement rapide (``ScreenControl._adopt``) : une lecture réduite distincte."""
    reading = control._adopt() if quick else None
    if reading is not None and reading.target_block.ok and reading.target_id.ok:
        return tuple(reading.position.value), tuple(reading.target_block.value), reading.target_id.value
    read = control.observer.observe_report()
    interface, position = read.observation.interface, read.f3.position
    if not (interface.ok and interface.value is Interface.WORLD and position.ok):
        raise Uncertain("Pilier : vue de jeu ou position non relue ; relire sans renvoyer.")
    seen = control.target_identity()
    return tuple(position.value), *(seen if seen is not None else (None, None))


def _at(position, start, rise):
    return (abs(position[1] - start[1] - rise) <= POSITION_ERROR and column(position) == column(start))


def pillar_up(control, action, before):
    """Saute et pose ``action.item`` sous soi. Preuve : pieds un bloc plus haut dans la même colonne et bloc posé lu
    sous eux. Retour au départ sur le même sol : ``PlaceAbsent`` (aucun effet, rien en attente)."""
    control.last_pillar = None
    item = action.item
    x, z = column(before.reading.position)
    cell = (x, round(before.reading.position[1]), z)
    _refuse(item_refusal(item, cell, control.placing, control.block_tags))
    held = control.held_item(before)
    if held is None or held.item != item or not held.count:
        raise InputRefused("item_not_held", "item_not_held : l'objet du pilier n'est pas tenu.")
    for above in (cell[1] + 1, cell[1] + 2):
        known = control.terrain.get((x, above, z))
        if known is not None and known.state == SOLID and known.contradictions == 0:
            raise InputRefused("overhead_blocked", "overhead_blocked : un bloc connu gêne le saut.")
    start, under, floor = _prepare(control, before)
    control.terrain.placed(under, floor, time.time())  # lu directement sous les pieds
    if support_use(floor, control.placing) != "plain":
        raise InputRefused("support_unsupported", f"support_unsupported : {floor} ne porte pas un pilier.")
    profile, clock = control.observer.profile, control.inputs.clock
    codes = {name: resolve_binding(profile, f"key.{name}") for name in ("jump", "use")}
    state = {"monitor": None}

    def step():
        reading, now = control._tracker.read(), clock()
        if state["monitor"] is None:
            state["monitor"] = UpMonitor(start, now)
        keep = state["monitor"].step(reading, now)
        return None if keep is None else {codes[name] for name in keep}
    control.last_input = control.inputs.hold_during(tuple(codes.values()), step, max_seconds=UP_SECONDS + 0.5,
                                                    label="pillar_up")
    reason = state["monitor"].reason
    position, seen, name = _final(control, quick=held.count > 1)  # pile épuisée : la barre doit être relue
    control._journal("input", "pillar_up", reason, f"Saut et pose relâchés ({reason}).",
                     at=control.last_input.ended_at)
    if _at(position, start, 0) and seen == under and name == floor:
        raise PlaceAbsent("place_absent", "place_absent : aucun bloc posé sous le joueur, retour au départ.", under,
                          "up")
    if not (_at(position, start, 1) and seen == cell and name == item):
        raise Uncertain("Pilier : montée d'un bloc non prouvée ; relire sans renvoyer.")
    control.terrain.placed(cell, item, time.time())
    control.pillar[cell] = item
    control.last_pillar = ("pillar_up", cell)
    control._journal("verification", "pillar_up", "placed", f"Bloc posé sous le joueur, hauteur {len(control.pillar)}.")


def pillar_down(control, action, before):
    """Casse le bloc du pilier qui porte le joueur et prouve la chute d'un bloc. Tout autre bloc est refusé."""
    control.last_pillar = None
    x, z = column(before.reading.position)
    under = (x, round(before.reading.position[1]) - 1, z)
    item = control.pillar.get(under)
    if item is None:
        raise InputRefused("not_own_pillar", "not_own_pillar : ce bloc n'a pas été posé par le pilier de la session.")
    allowed, code = permits(control.breaking, under, item, control.block_tags)
    if not allowed and code != "block_not_allowed":  # zone, station ou interdiction explicite : respectées
        raise InputRefused("not_permitted", f"not_permitted : {code}.")
    below = control.terrain.get((x, under[1] - 1, z))
    if below is None or below.state != SOLID:
        raise InputRefused("drop_unproven", "drop_unproven : le bloc sous le pilier n'est pas connu plein.")
    start, seen, floor = _prepare(control, before)
    if floor != item:
        raise InputRefused("not_own_pillar", "not_own_pillar : le bloc sous les pieds a changé depuis sa pose.")
    version = control._client_version() or "unknown"
    held = control.held_item(before)
    budget = control.break_times.hold_budget(version, item, "unknown" if held is None else held.item)
    attack, clock = resolve_binding(control.observer.profile, "key.attack"), control.inputs.clock
    state = {"good": None, "reason": "timeout", "read": control._quick_tracker() is None, "gone": None}
    learned = control.break_times.learned((version, item, "unknown" if held is None else held.item))
    long = not state["read"] and learned is not None and learned >= LONG_HOLD
    began = clock()

    def step():
        reading, now = control._tracker.read(), clock()
        if state["good"] is None:
            state["good"] = now
        if state["gone"] is not None:  # chute : le jeu attend 5 ticks avant d'entamer un autre bloc
            return None if now - state["gone"] >= FALL_HOLD else {attack}
        if long and not state["read"] and now - began >= 0.05:
            state["read"] = True
            control._read_for_maintenance()  # lecture complète pendant l'appui : barre et santé à jour
            state["good"] = clock()
            return {attack}
        if reading.usable:
            state["good"] = now
            block = reading.target_block
            gone = reading.nothing_targeted or (block.ok and (block.value is None or tuple(block.value) != seen))
            if gone or reading.position.value[1] < start[1] - 0.05:
                state["reason"], state["gone"] = "broken", now
                return {attack} if long and now - began >= LONG_HOLD else None
        elif now - state["good"] > BLIND_MAX:
            state["reason"] = "unreadable"
            return None
        return None if now - began > budget else {attack}
    control.last_input = control.inputs.hold_during((attack,), step, max_seconds=budget + BLIND_MAX + 0.5,
                                                    label="pillar_down")
    control._journal("input", "pillar_down", state["reason"], f"Appui relâché ({state['reason']}).",
                     at=control.last_input.ended_at)
    rest, until = RestWatch(start[1] - 1), clock() + (FALL_SECONDS if state["reason"] == "broken" else 0.2)
    while clock() < until:  # chute : lectures seules
        control.guard()
        try:
            reading = control._tracker.read()
            if reading.usable and rest.step(reading):
                break
        except Uncertain:
            pass
        control._pause(0.01)
    position, target, name = _final(control)
    if _at(position, start, 0) and target == seen and name == item:
        raise PlaceAbsent("not_broken", "not_broken : le bloc du pilier est intact, le joueur n'a pas bougé.", seen)
    if not _at(position, start, -1):
        raise Uncertain("Pilier : descente d'un bloc non prouvée ; relire sans renvoyer.")
    del control.pillar[under]
    control.terrain.cleared(under, time.time())
    control.last_pillar = ("pillar_down", under)
    control._journal("verification", "pillar_down", "descended", f"Descendu d'un bloc, reste {len(control.pillar)}.")


def pillar_proven(control, action, after):
    """Preuve pour ``Engine.confirm`` et ``reconcile`` (la position a déjà été comparée à l'arrivée) : pas prouvé à
    l'exécution, ou, après une interruption, bloc posé relu sous les pieds (montée) ou bloc du pilier quitté
    (descente)."""
    x, z = column(action.target)
    feet = round(action.target[1])
    cell = (x, feet - 1, z) if action.label == "pillar_up" else (x, feet, z)
    if control.last_pillar == (action.label, cell):
        return
    if abs(tuple(after.reading.position)[1] - feet) <= POSITION_ERROR:
        if action.label == "pillar_up" and control.target_identity() == (cell, action.item):
            control.terrain.placed(cell, action.item, time.time())
            control.pillar[cell] = action.item
            return
        if action.label == "pillar_down" and control.pillar.pop(cell, None) is not None:
            control.terrain.cleared(cell, time.time())
            return
    raise Uncertain("Le pas du pilier n'est pas prouvé ; relire, aucun renvoi.")
