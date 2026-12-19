"""Balayage de cases choisies (``scan_area`` avec ``targets``) : une rotation et une lecture réduite par case, sans
lecture complète entre elles. Aucun clic, aucune touche : seul le regard tourne. La lecture complète du moteur suit
la fin.

Chaque regard est prouvé par F3 (``ScreenControl.look_by(quick=...)``) et sert de sonde à la carte du terrain ; toutes
les cases traversées sont apprises, donc les cases déjà renseignées par un regard précédent ne sont pas visées. La
distance d'une feuille (``minecraftia.foliage``) écarte aussi les cases voisines où aucune bûche ne peut se cacher."""

import time

from runtime.screen_tracker import ScreenTracker

from minecraftia.foliage import LookPlan, leaf_distance, rules_out
from minecraftia.navigation import POSITION_ERROR
from minecraftia.screen_input import InputRefused
from minecraftia.screen_target import eye_position
from minecraftia.state import Uncertain
from minecraftia.terrain import SOLID, STANDING_EYE
from minecraftia.tree_run import is_soft

LEAVES_KEPT = 1024  # feuilles gardées au plus dans ``ScreenControl.leaf_distances``


def _read(control, tracker):
    """Lecture réduite ; étalonnée de nouveau une fois si la ligne du bloc visé n'est ni lue ni prouvée absente."""
    reading = tracker.read()
    if reading.usable and not reading.target_block.ok and not reading.nothing_targeted:
        tracker.layout = None
        reading = tracker.read()
    return reading


def _learn(control, reading, learned):
    """Inscrit la sonde sur la carte ; rend le bloc touché (``None`` : rien, ou illisible)."""
    now, terrain, (x, y, z) = time.time(), control.terrain, reading.position.value
    if reading.nothing_targeted:
        learned.update(terrain.clear_ray((x, y + STANDING_EYE, z), reading.yaw.value, reading.pitch.value, now))
        return None
    block, name = reading.target_block, reading.target_id
    if not (block.ok and block.value is not None and name.ok and name.value):
        return None
    hit = tuple(block.value)
    eye, yaw, pitch = (x, y + STANDING_EYE, z), reading.yaw.value, reading.pitch.value
    try:
        learned.update(terrain.probe(eye, yaw, pitch, hit, name.value, now))
    except Uncertain:
        near = terrain.near_ray(eye, yaw, pitch, hit, now)
        if not near:
            raise
        learned.update(near)
        return None
    distance = leaf_distance(reading.lead)
    if distance is not None:
        control.leaf_distances.pop(hit, None)
        control.leaf_distances[hit] = (distance, control.inputs.clock())
        while len(control.leaf_distances) > LEAVES_KEPT:
            del control.leaf_distances[next(iter(control.leaf_distances))]
    return hit


def survey(control, cells, before):
    """Regarde chaque case de ``cells`` encore inconnue de ce balayage (ordre : ``foliage.LookPlan``). Rend le bilan
    (``last_scan``). Une rotation non prouvée, un déplacement du joueur ou la borne de durée arrête le balayage."""
    from runtime.screen_control import SURVEY_SECONDS, InputAborted  # import tardif : ce module y est importé

    clock, terrain = control.inputs.clock, control.terrain
    if control._surveyor is None:
        control._surveyor = ScreenTracker(control.observer, lead=True)
    tracker, started = control._surveyor, clock()
    state = {"scan": control.scans, "status": "running", "band": "cells", "planned": len(cells), "looks": 0,
             "cells": 0, "reason": "done"}
    learned, distances = {}, {}

    def blocked(cell):
        known = terrain.get(cell)
        return known is not None and known.state == SOLID and known.contradictions == 0

    def no_leaf(cell):  # seule une feuille lue relie une bûche ; une case inconnue peut être vide
        known = terrain.get(cell)
        return known is None or known.state != SOLID or not is_soft(known.block, control.block_tags)

    try:
        reading = _read(control, tracker)
        if not reading.usable:
            raise InputRefused("unreadable", "unreadable : position ou orientation illisible avant le balayage.")
        start = tuple(reading.position.value)
        eye = eye_position(start)
        state["status"] = "done"
        plan = LookPlan(start, eye, cells, blocked)
        while True:
            control.guard()
            if clock() - started > SURVEY_SECONDS:
                state["status"], state["reason"] = "partial", "time_bound"
                break
            yaw, pitch = reading.yaw.value, reading.pitch.value
            chosen = plan.next(yaw, pitch, lambda cell: cell in learned or any(
                rules_out(distance, leaf, cell, no_leaf) for leaf, distance in distances.items()))
            if chosen is None:
                break
            angles = chosen[1]
            control._quick_reading = None
            look = control.look_by(to=angles, start=control._turn_start(reading), quick=tracker)
            if look.status != "aligned":
                state["status"], state["reason"] = "partial", f"look_{look.status} ({look.reason})"
                break
            state["looks"] += 1
            reading = control._quick_reading or reading
            if not reading.target_block.ok and not reading.nothing_targeted:
                reading = _read(control, tracker)
            if not reading.usable or any(abs(a - b) > POSITION_ERROR
                                         for a, b in zip(reading.position.value, start, strict=True)):
                state["status"], state["reason"] = "partial", "moved"
                break
            try:
                hit = _learn(control, reading, learned)
            except Uncertain:
                continue  # rayon et bloc discordants : la carte n'apprend rien
            if hit in control.leaf_distances:
                distances[hit] = control.leaf_distances[hit][0]
    except InputAborted as error:
        state["status"], state["reason"] = "interrupted", error.code
        raise
    except InputRefused:
        raise
    except Uncertain as error:
        state["status"], state["reason"] = "partial", str(error)
    else:
        control._adopt()  # lecture réduite postérieure au dernier regard : départ du pas suivant
    finally:
        state["cells"], state["seconds"] = len(learned), round(clock() - started, 3)
        control._journal("verification", "scan_area", state["reason"],
                         f"Cases regardées {state['status']} : {state['looks']} regards pour {state['planned']} cases, "
                         f"{state['cells']} apprises, en {state['seconds']:.2f} s.")
    return state
