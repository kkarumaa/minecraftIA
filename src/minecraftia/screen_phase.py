"""Indices visuels et estimation de l'heure depuis un cycle sommeil/réveil observé.

Les couleurs, durées et marges ci-dessous sont des hypothèses pour la simulation.
Le compteur mesure du temps monotone sur une suite de vues compatibles avec un jeu en cours.
Il n'établit ni le TPS réel ni l'absence de changement d'heure côté serveur.
"""

import math
from dataclasses import dataclass

import numpy as np

from .screen_contracts import CapturedFrame
from .screen_layout import pixels_of
from .screen_observation import (
    DAY_LENGTH,
    MAX_PHASE_FRAME_GAP,
    TICKS_PER_SECOND,
    Field,
    Interface,
    Quality,
    Source,
    phase_for_tick,
)

OVERWORLD = "minecraft:overworld"
MIN_BED_TIME = 4.5  # s d'observation continue au lit avant un réveil plausible
MAX_BED_TIME = 20.0  # s : un séjour prolongé au lit ne permet plus d'attribuer l'aurore au sommeil
PLAYING = frozenset({Interface.WORLD, Interface.BED, Interface.CHEST})


@dataclass(frozen=True)
class PhaseSample:
    capture: CapturedFrame
    interface: Interface | None
    dimension: str | None
    position: tuple | None
    bed: tuple | None = None  # bloc identifié par F3 dans la vue de jeu


@dataclass(frozen=True)
class SleepCandidate:
    bed: tuple
    entered_at: float


@dataclass(frozen=True)
class PhaseMemory:
    context: tuple | None = None  # session d'observation, profil et dimension
    last: PhaseSample | None = None
    visual: str | None = None  # indice commun aux deux trames de la dernière rafale
    sleeping: SleepCandidate | None = None
    wake_at: float | None = None
    changed_at: float | None = None


def visual_phase(sample):
    """Cherche un ciel bleu clair avec dégradé, ou bleu sombre avec points lumineux épars.

    Deux bandes dans le haut central limitent l'effet des colonnes F3 et des panneaux. Chaque
    moitié doit satisfaire les seuils. Une zone unie, une scène sombre au sol, un ciel gris
    et un ciel majoritairement recouvert ne suffisent pas. Seuils RGB et géométrie à qualifier.
    """
    if sample.interface not in {Interface.WORLD, Interface.CHEST} or sample.dimension != OVERWORLD:
        return None
    frame = sample.capture.frame
    height, width = frame.height, frame.width
    if min(height, width) < 160:
        return None
    pixels = pixels_of(frame)
    top = pixels[height * 6 // 100:height * 16 // 100, width * 36 // 100:width * 64 // 100].astype(np.int16)
    bottom = pixels[height * 17 // 100:height * 27 // 100, width * 36 // 100:width * 64 // 100].astype(np.int16)
    left_top, right_top = np.array_split(top, 2, axis=1)
    left_bottom, right_bottom = np.array_split(bottom, 2, axis=1)
    if _day_sky(left_top, left_bottom) and _day_sky(right_top, right_bottom):
        return "jour"
    if _night_sky(left_top, left_bottom) and _night_sky(right_top, right_bottom):
        return "nuit"
    return None


def _day_sky(top, bottom):
    medians = []
    for band in (top, bottom):
        red, green, blue = np.moveaxis(band, -1, 0)
        sky = (red >= 75) & (green >= 110) & (blue >= 175) & (green - red >= 14) & (blue - green >= 22)
        if sky.mean() < 0.9:
            return False
        medians.append(np.median(band[sky], axis=0))
    # Le bleu pâlit vers l'horizon. Un aplat bleu n'est pas une preuve de ciel.
    red_delta, green_delta, blue_delta = medians[1] - medians[0]
    return 3 <= red_delta <= 40 and 2 <= green_delta <= 32 and abs(blue_delta) <= 24


def _night_sky(top, bottom):
    bands = np.concatenate((top, bottom), axis=0)
    red, green, blue = np.moveaxis(bands, -1, 0)
    dark_sky = (red <= 22) & (green <= 32) & (blue <= 58) & (blue - red >= 9)
    bright = (red >= 110) & (np.ptp(bands, axis=-1) <= 35)
    # Des points clairs sur chaque moitié évitent de déduire la nuit d'une surface sombre.
    # Rejette aussi les rectangles clairs et les étoiles fusionnées dans cette région.
    if dark_sky.mean() < 0.94 or not 0.0005 <= bright.mean() <= 0.025:
        return False
    return np.count_nonzero(bright & np.roll(bright, 1, axis=1) & np.roll(bright, 2, axis=1)) <= bright.sum() / 4


def _consecutive(first, last):
    before, after = first.capture, last.capture
    return (after.seq == before.seq + 1 and 0 < after.captured_at - before.captured_at <= MAX_PHASE_FRAME_GAP
            and before.window == after.window and first.dimension == last.dimension == OVERWORLD
            and all(sample.position is not None and sample.interface in PLAYING
                    and sample.capture.window.foreground and not sample.capture.window.minimized
                    for sample in (first, last)))


def _near_bed(position, bed, reach):
    return math.dist(position, tuple(coord + 0.5 for coord in bed)) <= reach


def _sleep_cycle(memory, first, last, visual):
    sleeping = memory.sleeping
    previous = memory.last
    if last.interface is Interface.BED:
        if previous is not None and previous.interface is Interface.WORLD and memory.visual == "nuit":
            bed = previous.bed
            if bed is not None and _near_bed(previous.position, bed, 4.5):
                sleeping = SleepCandidate(bed, first.capture.captured_at)
        if (sleeping is not None and all(_near_bed(sample.position, sleeping.bed, 2.5) for sample in (first, last))
                and last.capture.captured_at - sleeping.entered_at <= MAX_BED_TIME):
            return sleeping, None
    if (sleeping is not None and last.interface is Interface.WORLD and visual == "jour"
            and previous.capture.captured_at - sleeping.entered_at >= MIN_BED_TIME
            and all(_near_bed(sample.position, sleeping.bed, 2.5) for sample in (first, last))):
        return None, last.capture.captured_at
    return None, None


def _unknown(at, detail, quality=Quality.MASKED):
    return Field.unknown(quality, at, detail, source=Source.DERIVED)


def read_phase(memory, first, last, *, context, valid=True):
    """Retourne (phase recoupée, compteur estimé, mémoire) pour une rafale.

    Une pause ou une absence de preuve de continuité abandonne le compteur : la capture ne
    distingue pas un monde solo réellement arrêté d'un serveur qui continue sous le menu.
    """
    at = last.capture.captured_at
    if not valid or first.interface != last.interface or not _consecutive(first, last):
        detail = "exécution du jeu ou continuité non établies dans la rafale"
        return _unknown(at, detail), _unknown(at, detail), PhaseMemory()

    if memory.context != context or memory.last is None or not _consecutive(memory.last, first):
        memory = PhaseMemory()
    changed_at = at
    if (memory.last is not None and memory.changed_at is not None
            and memory.last.capture.frame.rgb == first.capture.frame.rgb == last.capture.frame.rgb):
        changed_at = memory.changed_at
    if at - changed_at > MAX_PHASE_FRAME_GAP:
        detail = "trames identiques trop longtemps : exécution du jeu non établie"
        return _unknown(at, detail), _unknown(at, detail), PhaseMemory()

    before_sky, after_sky = visual_phase(first), visual_phase(last)
    visual = after_sky if before_sky == after_sky else None
    sleeping, wake = _sleep_cycle(memory, first, last, visual)
    wake_at = memory.wake_at if wake is None else wake
    # Entrer au lit peut remettre l'heure à zéro avant que la vue de jeu permette de vérifier le réveil.
    if last.interface is Interface.BED or memory.sleeping is not None and wake is None:
        wake_at = None
    if wake_at is not None and at - wake_at >= DAY_LENGTH / TICKS_PER_SECOND:
        wake_at = None  # pas de tour supplémentaire sans recalage
    if first.bed != last.bed:
        last = PhaseSample(last.capture, last.interface, last.dimension, last.position)
    memory = PhaseMemory(context, last, visual, sleeping, wake_at, changed_at)
    if wake_at is None:
        evidence = "aucun réveil vérifié dans la suite continue"
        visual_detail = f"indice visuel {visual}" if visual else "ciel indécidable"
        return _unknown(at, f"{visual_detail} ; {evidence}"), _unknown(at, evidence), memory
    if changed_at < at:
        detail = "trames identiques : progression non vérifiée sur cette rafale"
        return _unknown(at, detail), _unknown(at, detail), memory

    age = at - wake_at
    estimated_tick = int(age * TICKS_PER_SECOND)
    estimated = phase_for_tick(estimated_tick)
    if visual is not None and estimated is not None and visual != estimated:
        detail = f"ciel {visual} en désaccord avec l'estimation {estimated}"
        memory = PhaseMemory(context, last, visual, changed_at=changed_at)
        return _unknown(at, detail, Quality.INCONSISTENT), _unknown(at, detail, Quality.INCONSISTENT), memory
    confidence = 0.9 - 0.5 * age * TICKS_PER_SECOND / DAY_LENGTH
    tick = Field.valid(estimated_tick, Source.DERIVED, confidence, at,
                       "temps de jeu estimé à 20 TPS depuis le réveil observé")
    if visual is None or estimated is None:
        detail = "ciel indécidable" if visual is None else "compteur dans une zone de transition"
        return _unknown(at, detail), tick, memory
    phase = Field.valid(visual, Source.DERIVED, confidence, at, "ciel concordant avec l'estimation depuis le réveil")
    return phase, tick, memory
