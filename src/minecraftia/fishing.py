"""Pêche (PEC-01, docs/eau-et-bateaux.md « C3 : pêche ») : lecture du bouchon et de l'usure de la canne sur des pixels,
détection de la touche et déroulé d'un lancer. Module pur : images, horloge et entrées passent par des ports.

Simulation seulement. La touche n'est conclue que sur un bouchon **vu**, stable puis descendu sur ``BITE_FRAMES``
images rapprochées ; tout doute (bouchon absent, ambigu, image sombre ou trop espacée, vue déplacée) arrête sans
ferrer. Toutes les constantes sont « à qualifier » en jeu.
"""

import math
from dataclasses import dataclass

import numpy as np

from .state import Uncertain
from .water_map import LAVA, WATER, fluid_kind

FISHING_ROD = "minecraft:fishing_rod"
FISH_SUCCESS = ("struck", "no_bite")  # seules issues d'un lancer qui se confirment

# -- visée (à qualifier) ---------------------------------------------------------------------------------------------
CAST_MIN, CAST_MAX = 3.0, 8.0  # blocs horizontaux entre le joueur et la case d'eau visée
CAST_IDEAL = 5.0
CAST_DEPTH = 5  # la case d'eau au plus ce nombre de blocs sous les pieds
# Regard relevé après le lancer : le bouchon sort du carré masqué du viseur. Mesuré en jeu : lancé à 25° sous
# l'horizon, il flotte à 17° ; relevé de 10° seulement, il restait sous le viseur.
# Le bouchon tombe à 16° pour un lancer à 18°, 18° pour 25°, 21° pour 32° : d'où un relevé qui suit le tangage.
LOOK_UP_DEGREES = 15.0  # pour un lancer à LOOK_UP_PITCH
LOOK_UP_PITCH, LOOK_UP_RATIO = 25.0, 0.6
LOOK_UP_MIN, LOOK_UP_MAX = 8.0, 24.0
LOOK_MORE_DEGREES = 6.0  # relevé de plus tant que le bouchon posé n'est pas lu
MAX_LOOK_MORE = 2
HIDDEN_SECONDS = 1.0  # s sans bouchon stable, une fois posé ou après un relevé, avant de relever encore

# -- lecture du bouchon (à qualifier) --------------------------------------------------------------------------------
RED_MIN = 80  # rouge minimal d'un texel de la tête du bouchon
RED_OTHER_RATIO = 0.5  # vert et bleu au plus cette part du rouge (écarte bois, peau, sable)
DARK_LEVEL = 35  # luminance moyenne sous laquelle la scène est jugée trop sombre
CELL = 4  # px : côté des cellules de regroupement des texels rouges
MIN_PIXELS = 8  # amas plus petit : bruit ignoré
MIN_HEIGHT = 3  # px : tache plus basse, aucun mouvement vertical mesurable
MAX_PIXELS = 8000  # au-delà : décor rouge, jamais un bouchon
MAX_HEIGHT_RATIO = 0.15  # hauteur maximale de la tache, en part de la zone lue
STRIPE_RATIO = 5.0  # largeur maximale de la bande rouge, en hauteurs (3,5 mesuré en jeu)
CROSSHAIR_RADIUS = 12  # px d'interface autour du centre : repère d'axes de F3 (dont un trait rouge), jamais lu
# Zone lue, en parts de la trame : devant le joueur, hors barre d'objets et textes de F3
REGION = (0.30, 0.25, 0.70, 0.75)

# -- détection de la touche (à qualifier) ----------------------------------------------------------------------------
SAMPLE_SECONDS = 0.08  # pause entre deux images
MAX_GAP = 0.35  # s : au-delà, une touche (1 à 2 s en vanilla) n'est plus suivie de façon sûre
SETTLE_SECONDS = 2.5  # vol et amortissement du bouchon après le lancer
ARM_SECONDS = 4.0  # s après SETTLE_SECONDS pour obtenir un bouchon stable
BASELINE_FRAMES = 6  # images stables avant d'armer la détection
STEADY_PX = 2.0  # écart admis à l'armement (au moins), sinon STEADY_RATIO x hauteur
STEADY_RATIO = 1.2  # la houle seule déplace le bouchon d'une hauteur de tache (mesuré en jeu : 8 à 12 px pour 9)
DIP_MIN_PX = 8.0  # descente **visible** minimale d'une touche, et au moins DIP_RATIO x hauteur : au-delà de la houle
DIP_RATIO = 2.5
MAX_DIP_RATIO = 6.0  # plus bas : ce n'est plus le bouchon ou la vue a bougé
SIDE_RATIO = 1.0  # écart horizontal admis, en hauteurs de la tache (plus 2 px)
BITE_FRAMES = 2  # images consécutives descendues
BAD_FRAMES = 3  # images ambiguës ou déplacées consécutives avant l'arrêt
# Touche mesurée en jeu : le bouchon est tiré sous l'eau et disparaît d'une image à l'autre, pendant 5 à 11 images
# (0,3 à 0,8 s) ; la houle et les particules ne le cachent jamais plus de 2 images de suite.
SUNK_FRAMES = 3
DEFAULT_WAIT = 45  # s d'attente d'une touche par lancer
MIN_WAIT, MAX_WAIT = 10, 60
CHECK_SECONDS = 1.0  # relecture de la santé et de la visée pendant l'attente
AIM_DEGREES = 1.0  # rotation tolérée
AIM_BLOCKS = 0.3  # déplacement toléré
REEL_READS = 5  # relectures au plus, espacées de REEL_SETTLE
REEL_SETTLE = 0.5  # s après la traction avant de vérifier que le bouchon a disparu

# -- usure de la canne (barre de durabilité vanilla : 13 x 2 px d'interface en (2, 13) de l'icône, à qualifier) ------
BAR_WIDTH = 13
MIN_ROD_FILL = 3  # px : sous ce remplissage (environ 15 usages sur 64), la canne est « presque usée »


class FishRefused(Uncertain):
    """Précondition non remplie : aucune entrée n'a été envoyée."""

    def __init__(self, code, message=None):
        super().__init__(message or f"{code} : pêche refusée avant toute entrée.")
        self.code = code


@dataclass(frozen=True)
class Bobber:
    status: str  # found, absent, ambiguous, dark
    x: float = 0.0
    y: float = 0.0
    height: int = 0


def red_mask(rgb):
    values = rgb.astype(np.int16)
    red, green, blue = values[..., 0], values[..., 1], values[..., 2]
    limit = red * RED_OTHER_RATIO
    return (red >= RED_MIN) & (green <= limit) & (blue <= limit)


def _clusters(mask):
    """Amas de texels vrais, regroupés par cellules voisines : liste de ``(ys, xs)``."""
    ys, xs = np.nonzero(mask)
    cells = {}
    for y, x in zip(ys.tolist(), xs.tolist(), strict=True):
        cells.setdefault((y // CELL, x // CELL), []).append((y, x))
    found = []
    while cells:
        key, points = cells.popitem()
        queue = [key]
        while queue:
            cy, cx = queue.pop()
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    other = cells.pop((cy + dy, cx + dx), None)
                    if other is not None:
                        points.extend(other)
                        queue.append((cy + dy, cx + dx))
        if len(points) >= MIN_PIXELS:
            found.append(([p[0] for p in points], [p[1] for p in points]))
    return found


def _one_bobber(parts):
    """Morceaux d'une même bande rouge, coupée par les particules du poisson qui approche (vu en jeu) : tous à la même
    hauteur, dans une boîte de la forme du bouchon."""
    y0, y1 = min(min(ys) for ys, _ in parts), max(max(ys) for ys, _ in parts)
    x0, x1 = min(min(xs) for _, xs in parts), max(max(xs) for _, xs in parts)
    level = max(min(ys) for ys, _ in parts) <= min(max(ys) for ys, _ in parts) + 1
    return level and x1 - x0 + 1 <= STRIPE_RATIO * (y1 - y0 + 1)


def read_bobber(rgb, center, radius):
    """``Bobber`` lu sur ``rgb`` (h, w, 3). ``center`` (x, y) et ``radius`` : carré du viseur, jamais lu."""
    luminance = rgb[::4, ::4].astype(np.float32).mean()
    if luminance < DARK_LEVEL:
        return Bobber("dark")
    mask = red_mask(rgb)
    height, width = mask.shape
    cx, cy = center
    left, right = max(int(cx - radius), 0), max(int(cx + radius), 0)
    top, bottom = max(int(cy - radius), 0), max(int(cy + radius), 0)
    mask[top:bottom, left:right] = False
    if int(mask.sum()) > MAX_PIXELS:
        return Bobber("ambiguous")
    found = _clusters(mask)
    if not found:
        return Bobber("absent")
    if len(found) > 1 and not _one_bobber(found):
        return Bobber("ambiguous")
    ys, xs = ([value for part in found for value in part[axis]] for axis in (0, 1))
    y0, y1, x0, x1 = min(ys), max(ys), min(xs), max(xs)
    size = y1 - y0 + 1
    if size < MIN_HEIGHT:
        return Bobber("absent")
    cut = x0 <= 0 or y0 <= 0 or x1 >= width - 1 or y1 >= height - 1
    # Tache qui touche le carré masqué du viseur : elle est peut-être tronquée, son centre ne veut rien dire.
    cut = cut or (x1 >= left - 1 and x0 <= right and y1 >= top - 1 and y0 <= bottom)
    if cut or size > MAX_HEIGHT_RATIO * height:
        return Bobber("ambiguous")
    return Bobber("found", sum(xs) / len(xs), sum(ys) / len(ys), size)


class BiteWatcher:
    """Décision image par image : ``None`` (attendre), ``bite``, ``no_bite`` ou un motif d'arrêt."""

    def __init__(self, cast_at, wait_seconds):
        self.cast_at, self.wait_seconds = cast_at, wait_seconds
        self.last = None
        self.base = None  # (x, y, hauteur) du bouchon au repos
        self.steady = []
        self.dipped = self.missing = self.ambiguous = self.moved = 0
        self.max_gap = 0.0

    def feed(self, bobber, at):
        if self.last is not None:
            gap = at - self.last
            self.max_gap = max(self.max_gap, gap)
            if gap > MAX_GAP or gap <= 0:
                return "frames_too_sparse"
        self.last = at
        age = at - self.cast_at
        if age < SETTLE_SECONDS:
            return None
        if bobber.status == "dark":
            return "too_dark"
        if self.base is None and age > SETTLE_SECONDS + ARM_SECONDS:
            return "bobber_unreadable"
        if age > self.wait_seconds + 2.0:
            return "bobber_unreadable"
        if bobber.status == "ambiguous":
            self.dipped, self.steady = 0, []
            self.ambiguous += 1  # avant l'armement, il peut encore toucher le carré du viseur
            return "bobber_ambiguous" if self.base is not None and self.ambiguous >= BAD_FRAMES else None
        self.ambiguous = 0
        if bobber.status == "absent":
            self.dipped = 0
            self.missing += 1
            if self.missing < SUNK_FRAMES:
                return None
            self.steady = []
            return "bite" if self.base is not None else None
        self.missing = 0
        if self.base is None:
            self._arm(bobber)
            return None
        return self._judge(bobber, age)

    def _arm(self, bobber):
        near = max(STEADY_PX, STEADY_RATIO * bobber.height)
        if self.steady and max(abs(bobber.x - self.steady[0].x), abs(bobber.y - self.steady[0].y)) > near:
            self.steady = []
        self.steady.append(bobber)
        if len(self.steady) >= BASELINE_FRAMES:
            self.base = tuple(float(np.median([getattr(seen, key) for seen in self.steady]))
                              for key in ("x", "y", "height"))

    def _judge(self, bobber, age):
        x, y, height = self.base
        side, drop = abs(bobber.x - x), bobber.y - y
        dip = max(DIP_MIN_PX, DIP_RATIO * height)
        if side > SIDE_RATIO * height + 2 or drop > MAX_DIP_RATIO * height or drop < -dip:
            self.dipped = 0
            self.moved += 1
            return "view_moved" if self.moved >= BAD_FRAMES else None
        self.moved = 0
        if drop >= dip:
            self.dipped += 1
            return "bite" if self.dipped >= BITE_FRAMES else None
        self.dipped = 0
        return "no_bite" if age >= self.wait_seconds else None


def read_rod_wear(icon, scale):
    """Remplissage de la barre de durabilité (0 à 13) sur l'icône 16 x 16 px d'interface de la case choisie ; 13 sans
    barre (canne neuve) ; ``None`` si la lecture est douteuse."""
    if icon.shape[:2] != (16 * scale, 16 * scale):
        return None
    half = scale // 2
    xs = [(2 + i) * scale + half for i in range(BAR_WIDTH)]
    top = [tuple(int(v) for v in icon[13 * scale + half, x]) for x in xs]
    bottom = [tuple(int(v) for v in icon[14 * scale + half, x]) for x in xs]
    black = [max(pixel) <= 8 for pixel in bottom]
    if not all(black):
        return None if sum(black) >= 8 else BAR_WIDTH
    fill = 0
    while fill < BAR_WIDTH and max(top[fill]) >= 150 and min(top[fill]) <= 80:
        fill += 1
    if any(max(pixel) > 8 for pixel in top[fill:]):
        return None
    return fill


@dataclass(frozen=True)
class Setup:
    """Lecture complète avant un lancer ; ``None`` ou faux : non prouvé."""

    game_view: bool
    held: str | None
    health: int | None
    fluid: str | None  # identifiant lu sur « Targeted Fluid »
    wear: int | None


def check_setup(setup, min_health):
    """Refus avant toute entrée."""
    if not setup.game_view:
        raise FishRefused("not_game_view")
    if setup.held != FISHING_ROD:
        raise FishRefused("rod_not_held")
    if setup.health is None:
        raise FishRefused("health_unknown")
    if setup.health < min_health:
        raise FishRefused("low_health")
    if setup.wear is None:
        raise FishRefused("rod_wear_unreadable")
    if setup.wear < MIN_ROD_FILL:
        raise FishRefused("rod_worn")
    if not setup.fluid or fluid_kind(setup.fluid) != WATER:
        raise FishRefused("water_not_targeted")


def _same_aim(first, now):
    position, yaw, pitch = first
    other, turned, tilted = now
    return (max(abs(a - b) for a, b in zip(position, other, strict=True)) <= AIM_BLOCKS
            and abs((turned - yaw + 180) % 360 - 180) <= AIM_DEGREES and abs(tilted - pitch) <= AIM_DEGREES)


def _see(ports):
    rgb, at, center, scale = ports.view()
    return read_bobber(rgb, center, CROSSHAIR_RADIUS * scale), at


def look_up(pitch):
    """Relevé du regard après un lancer au tangage ``pitch`` : le bouchon doit se lire sous le carré du viseur."""
    return min(LOOK_UP_MAX, max(LOOK_UP_MIN, LOOK_UP_DEGREES + LOOK_UP_RATIO * (pitch - LOOK_UP_PITCH)))


def fish_once(ports, report, *, wait_seconds, min_health):
    """Un lancer : préconditions, une impulsion « utiliser », attente, une impulsion (touche ou retrait sans prise).

    ``ports`` : ``now``, ``check`` (arrêt d'urgence et focus, lève), ``pause``, ``setup() -> Setup``,
    ``view() -> (rgb, instant, centre, échelle)``, ``health()``, ``aim() -> (position, lacet, tangage) | None``,
    ``press_use()``. ``report`` est complété au fil de l'eau, pour rester lisible après une interruption.
    ``outcome`` : ``struck``, ``no_bite`` ou ``stopped`` (motif dans ``reason``, aucune entrée après lui).
    ``line_in_water`` : vrai, faux, ou ``None`` (inconnu)."""
    report.update(outcome="stopped", reason="interrupted", line_in_water=False, samples=0, max_gap=0.0)
    ports.check()
    setup = ports.setup()
    check_setup(setup, min_health)
    aim = ports.aim()
    if aim is None:
        raise FishRefused("aim_unreadable")
    before, _ = _see(ports)
    if before.status == "found":
        report["line_in_water"] = True
        raise FishRefused("line_already_out", "line_already_out : un bouchon est déjà visible ; aucune entrée.")
    if before.status != "absent":
        raise FishRefused("too_dark" if before.status == "dark" else "bobber_ambiguous")
    ports.check()
    report["line_in_water"] = None
    ports.press_use()
    report.update(line_in_water=True, cast=True)
    watcher = BiteWatcher(ports.now(), wait_seconds)
    # Le bouchon part dans l'axe du regard, sous le viseur masqué : regard relevé une fois, puis visée de référence.
    lifted = look_up(aim[2])
    if not ports.tilt(-lifted):
        report["reason"] = "look_failed"
        return report
    aim = ports.aim()
    if aim is None:
        report["reason"] = "aim_unreadable"
        return report
    next_check, blind = ports.now() + CHECK_SECONDS, 0
    more, hidden_at = 0, watcher.cast_at + SETTLE_SECONDS + HIDDEN_SECONDS
    while True:
        ports.check()
        if (not watcher.steady and watcher.base is None and ports.now() >= hidden_at
                and more < MAX_LOOK_MORE):
            aim = ports.aim() if ports.tilt(-LOOK_MORE_DEGREES) else None
            if aim is None:
                report["reason"] = "look_failed"
                return report
            more, lifted = more + 1, lifted + LOOK_MORE_DEGREES
            watcher.last, hidden_at = None, ports.now() + HIDDEN_SECONDS  # la pause du regard n'est pas un trou
        ports.pause(SAMPLE_SECONDS)
        bobber, at = _see(ports)
        verdict = watcher.feed(bobber, at)
        report["samples"] += 1
        report["max_gap"] = round(watcher.max_gap, 3)
        if verdict is None and ports.now() < next_check:
            continue
        if verdict not in (None, "bite", "no_bite"):
            report["reason"] = verdict
            return report
        health = ports.health()
        if health is None or health < min_health or health < setup.health:
            report["reason"] = ("health_unknown" if health is None else
                                "low_health" if health < min_health else "damage_taken")
            return report
        seen = ports.aim()
        if verdict is not None and (seen is None or _same_aim(aim, seen)):
            break  # un bouchon disparu parce que la vue a tourné n'est pas une touche
        blind = blind + 1 if seen is None else 0
        if blind >= 2 or seen is not None and not _same_aim(aim, seen):
            report["reason"] = "water_lost"
            return report
        next_check = ports.now() + CHECK_SECONDS
    ports.check()
    report["line_in_water"] = None
    ports.press_use()
    for _ in range(REEL_READS):  # la prise vole vers le joueur : un saumon, rouge, a été pris pour le bouchon en jeu
        ports.pause(REEL_SETTLE)
        after, _ = _see(ports)
        if after.status == "absent":
            break
    if after.status != "absent":
        report["reason"], report["line_in_water"] = "line_not_reeled", None if after.status != "found" else True
        return report
    report.update(outcome="struck" if verdict == "bite" else "no_bite", reason=verdict, line_in_water=False)
    ports.tilt(lifted)  # regard rendu à l'eau ; s'il échoue, le but revise avant le prochain lancer
    return report


def cast_cells(fluids, position, contains=None):
    """Cases d'eau vues à portée de lancer, de la mieux placée à la moins bonne (ordre déterministe) : surface non
    couverte par un fluide connu, sous les pieds, entre ``CAST_MIN`` et ``CAST_MAX`` blocs."""
    x, y, z = position
    found = []
    for cell in fluids.cells:
        cx, cy, cz = cell
        if fluids.state(cell) != WATER or fluids.state((cx, cy + 1, cz)) in (WATER, LAVA):
            continue
        distance = math.hypot(cx + 0.5 - x, cz + 0.5 - z)
        if not CAST_MIN <= distance <= CAST_MAX or not 0 <= y - cy <= CAST_DEPTH:
            continue
        if contains is not None and not contains((cx + 0.5, cy + 1.0, cz + 0.5)):
            continue
        found.append((abs(distance - CAST_IDEAL), cell))
    return tuple(cell for _, cell in sorted(found))
