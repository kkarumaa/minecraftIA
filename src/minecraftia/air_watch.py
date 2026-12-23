"""Air douteux sous l'eau (EAU-06, docs/eau-et-bateaux.md, tâche A3). Module pur, sans capture ni entrée.

``screen_vitals`` conclut « air plein » (20) quand aucune bulle n'est dessinée. Le jeu n'en dessine pas non plus à 0
d'air : un joueur qui se noie se lit donc 20. Tête sous l'eau depuis plus de ``DOUBT_SECONDS``, des bulles devraient
déjà manquer : un air lu 20 n'y prouve plus rien et devient **inconnu**.

L'immersion se compte depuis la dernière **preuve** de tête hors de l'eau. Une lecture illisible ou une tête non située
n'en est pas une : le compteur continue. Sans aucune preuve, l'immersion est sans limite.
"""

import math

FULL_AIR = 20  # points : air plein, ou aucune bulle dessinée
DOUBT_SECONDS = 2.0  # s d'immersion (cahier) : délai réel d'apparition des bulles **à qualifier**


class AirWatch:
    """Compteur d'immersion et jugement de l'air lu. ``out_at`` : heure de la dernière preuve, ``None`` sans preuve."""

    def __init__(self, out_at=None, *, doubt_seconds=DOUBT_SECONDS):
        self.out_at, self.doubt_seconds = out_at, doubt_seconds

    def step(self, at, head_out):
        """``head_out`` : ``True`` (tête prouvée hors de l'eau à l'heure ``at``), ``False`` ou ``None`` (inconnu)."""
        if head_out is True and (self.out_at is None or at > self.out_at):
            self.out_at = at

    def immersed(self, now):
        """Secondes écoulées depuis la dernière preuve de tête hors de l'eau."""
        return math.inf if self.out_at is None else max(0.0, now - self.out_at)

    def judge(self, air, now, *, breathing=False):
        """Air en points, ou ``None`` s'il est inconnu : non lu, ou lu plein après une trop longue immersion.
        ``breathing`` : respiration aquatique prouvée à cet instant (D1) ; l'air reste alors plein et se croit."""
        if breathing is True:
            return air
        if air is not None and air >= FULL_AIR and self.immersed(now) > self.doubt_seconds:
            return None
        return air


__all__ = ["DOUBT_SECONDS", "FULL_AIR", "AirWatch"]
