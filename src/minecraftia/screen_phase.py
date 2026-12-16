"""Indices visuels et estimation de l'heure depuis un cycle sommeil/réveil observé.

Les couleurs, durées et marges ci-dessous sont des hypothèses pour la simulation.
Le compteur mesure du temps monotone sur une suite de vues compatibles avec un jeu en cours.
Il n'établit ni le TPS réel ni l'absence de changement d'heure côté serveur.
"""

import math
from dataclasses import dataclass, replace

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
MIN_BED_TIME = 3.0  # s d'écran du lit observé avant un réveil plausible (observé en jeu : 4,2 à 5 s, 1.20.6 vanilla)
MAX_BED_TIME = 20.0  # s : un séjour prolongé au lit ne permet plus d'attribuer l'aurore au sommeil
WAKE_CONFIRM = 20.0  # s après la sortie du lit pendant lesquelles un ciel de jour peut encore confirmer l'aube
PLAYING = frozenset({Interface.WORLD, Interface.BED, Interface.CHEST})
RAISED_PITCH = -15.0  # ° (négatif : vers le haut) : tangage visé pour lire le ciel (E8.4), bandes à ~33-47° d'élévation
MIN_RAISED_PITCH = -8.0  # ° : la lecture du ciel exige au moins ce regard levé (F3) : bandes à ≥ 25° d'élévation


@dataclass(frozen=True)
class PhaseSample:
    capture: CapturedFrame
    interface: Interface | None
    dimension: str | None
    position: tuple | None
    bed: tuple | None = None  # bloc identifié par F3 dans la vue de jeu
    note: str | None = None  # motif de la lecture d'interface, pour le diagnostic seulement


@dataclass(frozen=True)
class SleepCandidate:
    bed: tuple
    entered_at: float
    last_bed_at: float | None = None  # dernière trame de l'écran du lit
    left_at: float | None = None  # première trame hors du lit : date d'ancrage du réveil, en attente de l'aube


@dataclass(frozen=True)
class PhaseMemory:
    context: tuple | None = None  # session d'observation, profil et dimension
    last: PhaseSample | None = None
    visual: str | None = None  # indice commun aux deux trames de la dernière rafale
    sleeping: SleepCandidate | None = None
    wake_at: float | None = None
    changed_at: float | None = None
    wake_inferred: bool = False  # réveil établi par la sortie du lit seule, ciel de jour encore non lu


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


def raised_sky(frame):
    """Ciel lu **regard levé** (E8.4) : ``"jour"``, ``"nuit"`` ou ``None`` (indécidable).

    Géométrie : lignes 6 à 27 % de la hauteur (comme ``visual_phase``) mais **colonnes 42 à 58 %** seulement : les
    colonnes de F3 recouvrent le centre au-delà de 36 % sur les lignes du haut (texte jusqu'à ~41 % à gauche, dès ~58 %
    à droite sur 1.20.6 vanilla, échelle 4) et le texte gris de F3 serait pris pour des étoiles ou rendrait le ciel
    « non bleu ». Chaque moitié de cette bande doit satisfaire le seuil.

    Mesures sur les captures réelles du ciel levé à -15° (1.20.6 vanilla, 2752 x 1104, F3 affiché) :

    - jour (tick 1000) : médiane (126, 171, 255) ;
    - crépuscule (tick 13000) : médiane (42, 57, 85), soit ~33 % du ciel de jour à teinte égale (g/b 0,67 ; r/b 0,49) ;
    - nuit (tick 18000) : médiane (1, 1, 2), nuages gris sombres jusqu'à ~16, étoiles isolées jusqu'à ~65 ;
    - sol de nuit vu à 27° vers le bas : (24, 31, 23), le vert domine : jamais « nuit ».

    Le jour : au moins 90 % de pixels de ciel bleu clair. La nuit : au moins 97 % de pixels où le bleu domine, canal
    maximal médian d'au plus ``NIGHT_LEVEL`` (≈ 40 % du ciel de jour, soit à partir du tick ~12 900 ; un crépuscule plus
    clair reste indécidable), fond uni (nuages sombres et étoiles seulement), et teinte du ciel dès que la médiane
    dépasse 24 (bleu au-dessus du rouge d'au moins 30 % : un ciel couvert gris ou une surface neutre ne passe pas). Un
    ciel presque noir exige en plus des points isolés plus clairs que le fond (étoiles) : un toit ou une grotte sans
    étoile ne suffit pas. Seuils à qualifier sur d'autres ciels (pluie, orage, lune, biomes)."""
    height, width = frame.height, frame.width
    if min(height, width) < 160:
        return None
    band = pixels_of(frame)[height * 6 // 100:height * 27 // 100, width * 42 // 100:width * 58 // 100].astype(np.int16)
    halves = np.array_split(band, 2, axis=1)
    if all(_raised_day(half) for half in halves):
        return "jour"
    if all(_raised_night(half) for half in halves) and _stars_if_black(band):
        return "nuit"
    return None


NIGHT_LEVEL = 100  # canal maximal médian d'un ciel de nuit (jour : 255 ; crépuscule 13000 : 85 ; minuit : 2)
STAR_RISE = 20  # écart au fond qui fait d'un pixel une étoile (nuages sombres de nuit : ~14)


def _raised_day(band):
    red, green, blue = np.moveaxis(band, -1, 0)
    sky = (red >= 75) & (green >= 110) & (blue >= 175) & (green - red >= 14) & (blue - green >= 22)
    return sky.mean() >= 0.9


def _raised_night(band):
    red, green, blue = np.moveaxis(band, -1, 0)
    if ((blue >= red) & (blue >= green)).mean() < 0.97:
        return False
    peak = band.max(axis=-1)
    level = float(np.median(peak))
    if level > NIGHT_LEVEL:
        return False
    if level > 24:
        med_red, med_green, med_blue = (float(np.median(channel)) for channel in (red, green, blue))
        if med_blue - med_red < 0.3 * med_blue or med_blue <= med_green:
            return False
    return float(np.percentile(peak, 90)) <= level + 25  # fond uni : nuages sombres et étoiles seulement


def _stars_if_black(band):
    """Un ciel presque noir (médiane ≤ 24) ne se distingue pas d'un toit ou d'une grotte sans étoiles isolées sur la
    bande (une moitié peut en être dépourvue). Un ciel bleu plus clair (crépuscule) est reconnu à sa teinte seule."""
    peak = band.max(axis=-1)
    level = float(np.median(peak))
    if level > 24:
        return True
    stars = peak >= level + STAR_RISE
    if not 0.0001 <= stars.mean() <= 0.03:
        return False
    return np.count_nonzero(stars & np.roll(stars, 1, axis=1) & np.roll(stars, 2, axis=1)) <= stars.sum() / 2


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


def _masked(sample):
    """Écran du lit dont F3 (colonne gauche : position, dimension) est recouvert par l'historique du chat."""
    return sample.interface is Interface.BED and sample.position is None


def _readable(sample):
    """Position et dimension d'une trame : exigées en vue de jeu et en coffre ; au lit, F3 peut être masqué par le
    chat (position et dimension illisibles), mais une dimension lue doit être l'Overworld."""
    if sample.interface is Interface.BED:
        return sample.dimension in (None, OVERWORLD) and (sample.position is None or sample.dimension == OVERWORLD)
    return sample.position is not None and sample.dimension == OVERWORLD


def _entering_bed(before, first):
    """Passage de la vue de jeu à l'écran du lit entre deux rafales : le clic qui couche prend lui-même une trame
    (garde de la fenêtre) entre la dernière rafale de jeu et la première du lit."""
    return before.interface is Interface.WORLD and first.interface is Interface.BED


def _consecutive(first, last, *, between_bursts=False):
    """Deux trames successives. Pour l'entrée au lit seulement (``between_bursts``), une trame prise par le moteur
    entre les deux n'interrompt pas la suite : seule la borne de temps ``MAX_PHASE_FRAME_GAP`` compte, l'ordre des
    numéros restant exigé. Partout ailleurs, dans une rafale comme entre deux rafales, les numéros se suivent : un
    écart de numéros reste une rupture de continuité de l'heure."""
    before, after = first.capture, last.capture
    ordered = after.seq > before.seq if between_bursts else after.seq == before.seq + 1
    return (ordered and 0 < after.captured_at - before.captured_at <= MAX_PHASE_FRAME_GAP
            and before.window == after.window
            and first.dimension in (None, OVERWORLD) and last.dimension in (None, OVERWORLD)
            and _readable(first) and _readable(last)
            and all(sample.interface in PLAYING
                    and sample.capture.window.foreground and not sample.capture.window.minimized
                    for sample in (first, last)))


def _burst_defect(first, last, valid, mixed):
    """Motif précis d'une rafale inutilisable pour la phase, pour le diagnostic en jeu (sans coordonnée)."""
    if not valid:
        return "lecture avec problème bloquant (incohérente ou périmée)"
    if mixed:
        return f"interface différente entre les deux trames ({first.interface}, {last.interface})"
    before, after = first.capture, last.capture
    if after.seq != before.seq + 1 or not 0 < after.captured_at - before.captured_at <= MAX_PHASE_FRAME_GAP:
        return "trames non successives ou trop espacées"
    if before.window != after.window:
        return "fenêtre modifiée entre les deux trames"
    if not (_readable(first) and _readable(last)):
        return "dimension non lue ou autre que l'Overworld"
    for sample in (first, last):
        if sample.position is None and sample.interface is not Interface.BED:
            return "position non lue par F3"
        if sample.interface not in PLAYING:
            name = sample.interface.value if sample.interface is not None else "illisible"
            return f"interface hors vue de jeu ({name}" + (f" : {sample.note}" if sample.note else "") + ")"
        if not sample.capture.window.foreground or sample.capture.window.minimized:
            return "fenêtre sans premier plan ou réduite"
    return "continuité non établie"


def _near_bed(position, bed, reach):
    return math.dist(position, tuple(coord + 0.5 for coord in bed)) <= reach


def _sleep_cycle(memory, first, last, first_visual, visual):
    """Suit un coucher puis le réveil : retourne (candidat, date de réveil).

    Le coucher est reconnu depuis une vue de jeu au bord d'un lit identifié, de ciel non diurne (au crépuscule, le ciel
    n'est pas décidable : seul un ciel de jour contredit une nuit). Au retour en vue de jeu, la sortie du lit date
    le réveil ; le candidat reste en attente jusqu'à ``WAKE_CONFIRM`` s, y compris sur les trames sombres du fondu
    ou à l'aube sans ciel décidable, et n'est confirmé que par un ciel de jour. Un ciel de nuit, un autre lit ou une
    autre position, ou un séjour trop court l'abandonnent."""
    sleeping = memory.sleeping

    def near(candidate):  # position masquée au lit : sans objet, l'entrée et la sortie la bornent
        return all(_near_bed(sample.position, candidate.bed, 2.5) for sample in (first, last)
                   if not _masked(sample))

    if last.interface is Interface.BED:
        before, before_visual = ((first, first_visual) if first.interface is Interface.WORLD
                                 else (memory.last, memory.visual))
        if before is not None and before.interface is Interface.WORLD:
            sleeping = None
            if before_visual != "jour" and before.bed is not None and _near_bed(before.position, before.bed, 4.5):
                entered = first.capture.captured_at if first.interface is Interface.BED else last.capture.captured_at
                sleeping = SleepCandidate(before.bed, entered)
        if sleeping is not None and near(sleeping) and last.capture.captured_at - sleeping.entered_at <= MAX_BED_TIME:
            return replace(sleeping, last_bed_at=last.capture.captured_at, left_at=None), None
        return None, None
    if sleeping is None or not near(sleeping):
        return None, None
    if sleeping.left_at is None:
        bed_end = first.capture.captured_at if first.interface is Interface.BED else sleeping.last_bed_at
        if bed_end is None or bed_end - sleeping.entered_at < MIN_BED_TIME:
            return None, None
        sleeping = replace(sleeping, left_at=last.capture.captured_at)
    if visual == "nuit" or last.capture.captured_at - sleeping.left_at > WAKE_CONFIRM:
        return None, None
    if last.interface is Interface.WORLD and visual == "jour":
        return None, sleeping.left_at
    return sleeping, None


def _inferred_wake(sleeping, first, last, visual):
    """Réveil inféré de la seule sortie du lit : séjour au lit d'au moins ``MIN_BED_TIME`` s (vérifié par
    ``_sleep_cycle``), retour en vue de jeu au bord du même lit, position lue par F3, aucun ciel de nuit. La vue de
    jeu au réveil est horizontale (F3 en haut) : le ciel n'y est pas décidable de façon fiable, il ne peut donc pas
    être exigé. Retourne la date d'ancrage du réveil, ou ``None``."""
    if (sleeping is None or sleeping.left_at is None or visual == "nuit" or last.interface is not Interface.WORLD
            or _masked(first) or _masked(last) or first.position is None or last.position is None):
        return None
    return sleeping.left_at


def _unknown(at, detail, quality=Quality.MASKED):
    return Field.unknown(quality, at, detail, source=Source.DERIVED)


def read_phase(memory, first, last, *, context, valid=True):
    """Retourne (phase recoupée, compteur estimé, mémoire) pour une rafale.

    Une pause ou une absence de preuve de continuité abandonne le compteur : la capture ne
    distingue pas un monde solo réellement arrêté d'un serveur qui continue sous le menu.
    """
    at = last.capture.captured_at
    mixed = first.interface != last.interface
    transition = mixed and (first.interface is Interface.WORLD and last.interface is Interface.BED
                            or first.interface is Interface.BED and last.interface is Interface.WORLD
                            and memory.sleeping is not None)  # entrée ou sortie du lit au milieu d'une rafale
    if not valid or mixed and not transition or not _consecutive(first, last):
        detail = ("exécution du jeu ou continuité non établies dans la rafale : "
                  + _burst_defect(first, last, valid, mixed and not transition))
        return _unknown(at, detail), _unknown(at, detail), PhaseMemory()

    blind = _masked(last) and context[2] is None and memory.context is not None and memory.context[:2] == context[:2]
    if blind:
        context = memory.context  # dimension masquée avec F3 : celle lue avant l'entrée au lit reste la référence
    if memory.context != context or memory.last is None or not _consecutive(
            memory.last, first, between_bursts=_entering_bed(memory.last, first)):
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
    sleeping, wake = _sleep_cycle(memory, first, last, before_sky, visual)
    inferred = memory.wake_inferred and wake is None
    if wake is None and memory.wake_at is None:
        wake = _inferred_wake(sleeping, first, last, visual)
        inferred = wake is not None
        if inferred:
            sleeping = None  # le candidat est consommé : le réveil est établi
    wake_at = memory.wake_at if wake is None else wake
    # Entrer au lit peut remettre l'heure à zéro avant que la vue de jeu permette de vérifier le réveil.
    if last.interface is Interface.BED or memory.sleeping is not None and wake is None:
        wake_at = None
    if wake_at is not None and at - wake_at >= DAY_LENGTH / TICKS_PER_SECOND:
        wake_at = None  # pas de tour supplémentaire sans recalage
    if first.bed != last.bed:
        last = PhaseSample(last.capture, last.interface, last.dimension, last.position)
    if visual == "jour" and wake_at is not None:
        inferred = False  # un ciel de jour lu dans la suite confirme le réveil inféré
    memory = PhaseMemory(context, last, visual, sleeping, wake_at, changed_at, inferred and wake_at is not None)
    if wake_at is None:
        evidence = ("sommeil observé, aube non encore vue" if sleeping is not None and sleeping.left_at is not None
                    else "aucun réveil vérifié dans la suite continue")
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
    if visual is None and inferred and estimated is not None:
        phase = Field.valid(estimated, Source.DERIVED, min(confidence, 0.5), at,
                            "réveil inféré de la sortie du lit ; ciel non lu à l'horizontale")
        return phase, tick, memory
    if visual is None or estimated is None:
        detail = "ciel indécidable" if visual is None else "compteur dans une zone de transition"
        return _unknown(at, detail), tick, memory
    phase = Field.valid(visual, Source.DERIVED, confidence, at, "ciel concordant avec l'estimation depuis le réveil")
    return phase, tick, memory
