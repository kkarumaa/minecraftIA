"""Temps de cassage d'un bloc (docs/monde-casser.md C6). Pur, sans entrée-sortie.

Deux sources seulement, aucune donnée de jeu écrite à la main (décision du joueur, 2026-12-18) :

1. **appris** : durées mesurées en jeu (premier appui -> première lecture où le bloc visé a changé), mémorisées par
   ``(version, bloc, objet tenu)`` ; on garde la médiane (``BreakTimes``) ;
2. **délai prudent** fixe (``BreakTimingLimits.default_seconds``, constante **à qualifier**) tant qu'aucun temps n'est
   appris pour la clé.

Le temps borne la durée de l'appui maintenu ; seule l'observation prouve que le bloc est cassé. Le délai appris
absorbe efficacité, hâte, eau et vol puisqu'il est mesuré dans les conditions réelles.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

from .state import Uncertain

MAX_SAMPLES = 20  # mesures gardées par clé (les plus récentes)


def _number(value, label, *, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value) or (positive and value <= 0):
        raise Uncertain(f"{label} invalide pour le temps de cassage.")
    return float(value)


@dataclass(frozen=True)
class BreakTimingLimits:
    """Constantes du délai de maintien. Toutes **à qualifier** en jeu (docs/monde-casser.md, mesures 1 à 5)."""

    default_seconds: float = 6.0  # délai prudent fixe tant qu'aucun temps n'est appris pour (bloc, objet tenu)
    latency_margin: float = 0.5  # marge de capture et de latence ajoutée au délai
    max_hold: float = 20.0  # plafond absolu de l'appui maintenu
    learned_factor: float = 1.5  # multiple du temps appris

    def __post_init__(self):
        for name in ("default_seconds", "max_hold", "learned_factor"):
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

    def estimate(self, version, block_id, held_item_id):
        """``(secondes, source)`` : ``learned`` (médiane des mesures), sinon ``default`` (``default_seconds``)."""
        learned = self.learned((version, block_id, held_item_id))
        if learned is not None:
            return learned, "learned"
        return self.limits.default_seconds, "default"

    def hold_budget(self, version, block_id, held_item_id):
        """Durée maximale de l'appui maintenu : ``min(max_hold, appris x learned_factor + latency_margin)`` si un temps
        est appris, sinon ``min(max_hold, default_seconds)``."""
        limits = self.limits
        learned = self.learned((version, block_id, held_item_id))
        if learned is None:
            return min(limits.max_hold, limits.default_seconds)
        return min(limits.max_hold, learned * limits.learned_factor + limits.latency_margin)


# observations « rien obtenu » avant de s'y fier
# Fluidité du cassage (décision du joueur du 2026-12-18) : « rien » dès une observation nette (avant : 2). Un objet
# perdu peut fausser cette conclusion ; elle ne bloque jamais un cassage et tout gain ultérieur l'efface.
NOTHING_CONFIRMATIONS = 1


class DropKnowledge:
    """Objet obtenu appris par observation, par ``(version, bloc, objet tenu)`` (décision du joueur QB3b, 2026-12-18).

    Les tags des jars ne disent pas si un bloc sans palier (bûche, terre, pierre) donne son objet à main nue ou avec un
    objet donné : on l'apprend, comme le temps de cassage, d'une **preuve d'inventaire** (ramassage) qui suit un
    cassage confirmé. Deux issues mémorisées :

    - **obtenu** : un gain prouvé (``{objet: quantité}``), qui prime toujours ;
    - **rien** : gain nul prouvé sans ambiguïté (menu lu en entier des deux côtés, joueur arrivé dans la boîte de
      ramassage, attente écoulée). Un objet tombé dans un trou ou dans l'eau donne le même gain nul : on ne s'y fie qu'à
      partir de ``NOTHING_CONFIRMATIONS`` observations concordantes, et tout gain ultérieur l'efface.

    Planification seulement : la mémoire borne ce que ``check_break`` accepte, elle ne prouve aucun cassage.
    """

    def __init__(self):
        self._entries: dict = {}  # clé -> {"obtained": {objet: n} | None, "nothing": int}
        self._store = None

    def attach(self, store):
        """Branche un magasin (``DropStore``) : charge ses lignes, puis lui confie chaque mesure. Magasin illisible :
        objet vide, sans propager ``Uncertain``."""
        self._store = store
        try:
            loaded = store.load()
        except Uncertain:
            return 0
        for key, entry in loaded.items():
            obtained = entry.get("obtained")
            if isinstance(obtained, dict):
                obtained = {k: v for k, v in obtained.items() if isinstance(k, str) and type(v) is int and v > 0}
            else:
                obtained = None
            nothing = entry.get("nothing")
            self._entries[key] = {"obtained": obtained or None,
                                  "nothing": nothing if type(nothing) is int and nothing > 0 else 0}
        return len(loaded)

    def _persist(self, key):
        if self._store is not None:
            entry = self._entries[key]
            try:
                self._store.save(key, entry["obtained"], entry["nothing"])
            except Uncertain:
                pass  # la connaissance reste valable pour la session

    def record_obtained(self, key, gain):
        """Mémorise un gain prouvé ``{objet: quantité}`` (non vide, quantités entières positives)."""
        key = break_key(*key)
        if (not isinstance(gain, dict) or not gain
                or not all(isinstance(k, str) and k and type(v) is int and v > 0 for k, v in gain.items())):
            raise Uncertain("gain invalide pour l'objet obtenu appris.")
        self._entries[key] = {"obtained": dict(sorted(gain.items())), "nothing": 0}
        self._persist(key)

    def record_nothing(self, key):
        """Une observation « rien obtenu » sans ambiguïté ; sans effet si un gain a déjà été prouvé pour cette clé."""
        key = break_key(*key)
        entry = self._entries.setdefault(key, {"obtained": None, "nothing": 0})
        if entry["obtained"] is not None:
            return
        entry["nothing"] += 1
        self._persist(key)

    def obtained(self, key):
        """Gain appris ``{objet: quantité}``, ou ``None``."""
        entry = self._entries.get(break_key(*key))
        return None if entry is None or entry["obtained"] is None else dict(entry["obtained"])

    def drop(self, key):
        """``True`` (un objet a été obtenu), ``False`` (rien, confirmé), ``None`` (rien d'appris ou pas confirmé)."""
        entry = self._entries.get(break_key(*key))
        if entry is None:
            return None
        if entry["obtained"] is not None:
            return True
        return False if entry["nothing"] >= NOTHING_CONFIRMATIONS else None
