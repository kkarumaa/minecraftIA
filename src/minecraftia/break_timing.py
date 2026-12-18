"""Temps de cassage d'un bloc (lot A du cassage, docs/monde-casser.md C6). Pur, sans entrée-sortie.

Trois sources, de la plus sûre à la moins sûre :

1. **appris** : durées mesurées en jeu (premier appui -> première lecture où le bloc visé a changé), mémorisées par
   ``(version, bloc, objet tenu)`` ; on garde la médiane (``BreakTimes``) ;
2. **formule vanilla** (``vanilla_ticks``) à partir de la dureté du bloc (``HARDNESS``, table écrite à la main, la
   dureté étant dans le code du jeu et non dans ses données) et de la vitesse de l'outil ;
3. **délai prudent** (``BreakTimingLimits.default_seconds``) quand rien n'est connu.

La formule **ignore** l'enchantement d'efficacité, la hâte et la fatigue, l'eau, l'absence de sol (en l'air) et les
potions : elle est un ordre de grandeur pour borner le maintien de l'appui ; le temps appris les absorbe puisqu'il est
mesuré dans les conditions réelles. Le temps borne et prévoit ; seule l'observation prouve que le bloc est cassé.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

from .state import Uncertain

# Vitesse de minage par palier d'outil (code du jeu, 1.20.6). À QUALIFIER en jeu.
TIERS = ("wooden", "stone", "iron", "diamond", "netherite")  # noms des paliers, comme block_tools.TIERS
TIER_SPEED = {"wooden": 2.0, "stone": 4.0, "iron": 6.0, "diamond": 8.0, "netherite": 9.0, "golden": 12.0}
TICKS_PER_SECOND = 20
MAX_SAMPLES = 20  # mesures gardées par clé (les plus récentes)


_WOODS = ("oak", "spruce", "birch", "jungle", "acacia", "dark_oak", "mangrove", "cherry")
_COLORS = ("white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray", "light_gray", "cyan",
           "purple", "blue", "brown", "green", "red", "black")

# Duretés vanilla (1.20.6) de blocs courants. À QUALIFIER : table écrite à la main d'après le code du jeu, non lue dans
# ses données ; un bloc absent n'a pas de formule (le temps appris ou le délai prudent s'appliquent).
HARDNESS: dict[str, float] = {
    "minecraft:air": 0.0, "minecraft:dirt": 0.5, "minecraft:grass_block": 0.6, "minecraft:coarse_dirt": 0.5,
    "minecraft:podzol": 0.5, "minecraft:mycelium": 0.6, "minecraft:sand": 0.5, "minecraft:red_sand": 0.5,
    "minecraft:gravel": 0.6, "minecraft:clay": 0.6, "minecraft:snow_block": 0.2, "minecraft:stone": 1.5,
    "minecraft:cobblestone": 2.0, "minecraft:mossy_cobblestone": 2.0, "minecraft:granite": 1.5,
    "minecraft:diorite": 1.5, "minecraft:andesite": 1.5, "minecraft:sandstone": 0.8, "minecraft:netherrack": 0.4,
    "minecraft:deepslate": 3.0, "minecraft:cobbled_deepslate": 3.5, "minecraft:obsidian": 50.0,
    "minecraft:bedrock": -1.0, "minecraft:barrier": -1.0,
    "minecraft:coal_ore": 3.0, "minecraft:iron_ore": 3.0, "minecraft:gold_ore": 3.0, "minecraft:copper_ore": 3.0,
    "minecraft:lapis_ore": 3.0, "minecraft:redstone_ore": 3.0, "minecraft:diamond_ore": 3.0,
    "minecraft:emerald_ore": 3.0,
    "minecraft:deepslate_coal_ore": 4.5, "minecraft:deepslate_iron_ore": 4.5, "minecraft:deepslate_gold_ore": 4.5,
    "minecraft:deepslate_copper_ore": 4.5, "minecraft:deepslate_lapis_ore": 4.5,
    "minecraft:deepslate_redstone_ore": 4.5, "minecraft:deepslate_diamond_ore": 4.5,
    "minecraft:deepslate_emerald_ore": 4.5,
    "minecraft:glass": 0.3, "minecraft:glass_pane": 0.3, "minecraft:torch": 0.0, "minecraft:crafting_table": 2.5,
    "minecraft:furnace": 3.5, "minecraft:chest": 2.5,
    **{f"minecraft:{w}_log": 2.0 for w in _WOODS}, **{f"minecraft:{w}_planks": 2.0 for w in _WOODS},
    **{f"minecraft:{w}_leaves": 0.2 for w in _WOODS}, **{f"minecraft:{c}_wool": 0.8 for c in _COLORS},
}


def _number(value, label, *, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value) or (positive and value <= 0):
        raise Uncertain(f"{label} invalide pour le temps de cassage.")
    return float(value)


def vanilla_ticks(hardness, *, correct_tool_speed, can_harvest):
    """Ticks pour casser un bloc de ``hardness`` selon la formule vanilla : dommage par tick = vitesse / dureté / 30
    (``can_harvest`` : l'objet tenu permet d'obtenir un objet) ou / 100 ; cassé en un tick si le dommage dépasse 1
    (``0`` tick rendu : instantané) ; sinon ``ceil(1 / dommage)``. Dureté ``0`` : ``0``. Dureté négative (bedrock) :
    ``None`` (incassable). ``correct_tool_speed`` : ``1`` à main nue ou avec un outil inadapté, sinon la vitesse du
    palier (``TIER_SPEED``). Ignore efficacité, hâte, eau et vol (voir l'entête du module). ``Uncertain`` si une valeur
    n'est pas un nombre fini (vitesse > 0)."""
    hardness = _number(hardness, "dureté")
    speed = _number(correct_tool_speed, "vitesse", positive=True)
    if hardness < 0:
        return None
    if hardness == 0:
        return 0
    damage = speed / hardness / (30 if can_harvest else 100)
    return 0 if damage > 1 else math.ceil(1 / damage)


def formula_seconds(block_id, *, correct_tool_speed=1.0, can_harvest=True):
    """Secondes d'après la formule pour ``block_id`` (dureté de ``HARDNESS``). ``None`` si la dureté est inconnue ou
    si le bloc est incassable. Vitesse et ``can_harvest`` viennent de l'appelant (``TIER_SPEED``, ``drops_with`` ;
    incertain : passer ``can_harvest=False``, le cas lent, pour ne pas couper l'appui trop tôt)."""
    hardness = HARDNESS.get(block_id)
    if hardness is None:
        return None
    ticks = vanilla_ticks(hardness, correct_tool_speed=correct_tool_speed, can_harvest=can_harvest)
    return None if ticks is None else ticks / TICKS_PER_SECOND


@dataclass(frozen=True)
class BreakTimingLimits:
    """Constantes du délai de maintien. Toutes **à qualifier** en jeu (docs/monde-casser.md, mesures 1 à 5)."""

    default_seconds: float = 6.0  # délai prudent sans aucune connaissance
    latency_margin: float = 0.5  # marge de capture et de latence ajoutée au délai
    max_hold: float = 20.0  # plafond absolu de l'appui maintenu
    learned_factor: float = 1.5  # multiple du temps appris
    formula_factor: float = 2.0  # multiple du temps de la formule

    def __post_init__(self):
        for name in ("default_seconds", "max_hold", "learned_factor", "formula_factor"):
            _number(getattr(self, name), name, positive=True)
        _number(self.latency_margin, "latency_margin")
        if self.latency_margin < 0:
            raise Uncertain("latency_margin invalide pour le temps de cassage.")


def break_key(version, block_id, held_item_id):
    """Clé de mesure ``(version, bloc, objet tenu)`` ; main vide : ``"empty"``."""
    for label, value in (("version", version), ("bloc", block_id)):
        if not isinstance(value, str) or not value:
            raise Uncertain(f"{label} invalide pour le temps de cassage.")
    held = "empty" if held_item_id in (None, "") else held_item_id
    if not isinstance(held, str):
        raise Uncertain("objet tenu invalide pour le temps de cassage.")
    return (version, block_id, held)


class BreakTimes:
    """Mesures de temps de cassage par ``(version, bloc, objet tenu)`` (les ``MAX_SAMPLES`` plus récentes)."""

    def __init__(self, limits=None):
        self.limits = limits if limits is not None else BreakTimingLimits()
        self._samples: dict = {}
        self._no_progress: dict = {}
        self._store = None

    def attach(self, store):
        """Branche un magasin (``BreakTimeStore``) : charge ses mesures, puis lui confie chaque ``record``. Un magasin
        illisible laisse l'objet vide (``Uncertain`` n'est pas propagé : la mémoire ne sert qu'à planifier)."""
        self._store = store
        try:
            loaded = store.load()
        except Uncertain:
            return 0
        for key, entry in loaded.items():
            clean = [float(s) for s in entry.get("samples", ())
                     if type(s) in (int, float) and math.isfinite(s) and s >= 0]
            if clean:
                self._samples[key] = clean[-MAX_SAMPLES:]
            stuck = entry.get("no_progress")
            if type(stuck) in (int, float) and math.isfinite(stuck) and stuck > 0:
                self._no_progress[key] = float(stuck)
        return len(loaded)

    def record(self, key, seconds):
        """Ajoute une mesure en secondes (``>= 0``, finie) ; ``Uncertain`` sinon. Écrit dans le magasin branché."""
        key = break_key(*key)
        seconds = _number(seconds, "durée")
        if seconds < 0:
            raise Uncertain("durée invalide pour le temps de cassage.")
        samples = self._samples.setdefault(key, [])
        samples.append(seconds)
        del samples[:-MAX_SAMPLES]
        self._no_progress.pop(key, None)  # un cassage réussi lève le refus
        self._persist(key)

    def _persist(self, key):
        if self._store is not None:
            try:
                self._store.save(key, list(self._samples.get(key, ())), self._no_progress.get(key))
            except Uncertain:
                pass  # la mesure reste valable pour la session

    def record_no_progress(self, key, seconds):
        """Mémorise qu'un appui de ``seconds`` n'a rien cassé (bloc incassable ou non cassé) : on garde le plus long.
        Valable pour la session et mémorisé avec la clé."""
        key = break_key(*key)
        seconds = _number(seconds, "durée", positive=True)
        self._no_progress[key] = max(seconds, self._no_progress.get(key, 0.0))
        self._persist(key)

    def known_unbreakable(self, key, budget):
        """Vrai si un appui d'au moins ``budget`` secondes a déjà échoué sur cette clé : refuser la relance avec un
        budget inférieur ou égal (pas de boucle de réessais). Une mesure réussie ultérieure lève ce refus."""
        key = break_key(*key)
        stuck = self._no_progress.get(key)
        return stuck is not None and key not in self._samples and _number(budget, "budget") <= stuck

    def learned(self, key):
        """Médiane des mesures de ``key``, ou ``None`` sans mesure."""
        samples = self._samples.get(break_key(*key))
        return statistics.median(samples) if samples else None

    def count(self, key):
        return len(self._samples.get(break_key(*key), ()))

    def estimate(self, version, block_id, held_item_id, *, formula=None):
        """``(secondes, source)`` : ``learned`` (médiane), sinon ``formula`` (``formula`` : secondes de
        ``formula_seconds``), sinon ``default`` (``default_seconds``)."""
        learned = self.learned((version, block_id, held_item_id))
        if learned is not None:
            return learned, "learned"
        if formula is not None:
            return _number(formula, "formule"), "formula"
        return self.limits.default_seconds, "default"

    def hold_budget(self, version, block_id, held_item_id, *, formula=None):
        """Durée maximale de l'appui maintenu : ``min(max_hold, max(appris x learned_factor, formule x formula_factor)
        + latency_margin)``, ou ``default_seconds`` (plafonné) si rien n'est connu."""
        limits = self.limits
        candidates = []
        learned = self.learned((version, block_id, held_item_id))
        if learned is not None:
            candidates.append(learned * limits.learned_factor)
        if formula is not None:
            candidates.append(_number(formula, "formule") * limits.formula_factor)
        if not candidates:
            return min(limits.max_hold, limits.default_seconds)
        return min(limits.max_hold, max(candidates) + limits.latency_margin)
