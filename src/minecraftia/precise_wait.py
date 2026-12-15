"""Attentes courtes précises (lots de clics E8.2), sans dépendance ni réglage global du système.

Deux pièges sous Windows expliquent qu'une attente de 10 ou 20 ms dure bien plus :

- ``time.monotonic`` a un pas de 15,6 ms (``GetTickCount64`` en Python 3.12) : un délai calculé avec elle se termine
  au prochain pas de l'horloge, donc jusqu'à 15,6 ms trop tard. ``time.perf_counter`` a une résolution de l'ordre de
  100 ns ;
- ``time.sleep`` peut être arrondi à environ 15,6 ms (minuterie système grossière). Python 3.12 utilise une minuterie
  à haute résolution quand Windows la fournit (mesuré sur le poste de développement : ``sleep(5 ms)`` dure 5,3 ms en
  moyenne), mais rien ne le garantit ailleurs.

``PreciseWait`` attend donc sur une horloge fine : sommeil grossier jusqu'à ``margin`` avant l'échéance, puis attente
active. Si un sommeil dépasse son but (minuterie grossière), la marge passe à ``MAX_SPIN`` (un pas de minuterie) : les
sommeils suivants finissent avant l'échéance et l'attente active reste **bornée** : elle ne monopolise un cœur que
sur les systèmes qui l'exigent. Aucun ``timeBeginPeriod`` : la minuterie de tout le système n'est pas modifiée pour
d'autres processus.

La fonction n'appelle ni garde ni arrêt d'urgence : l'appelant les contrôle avant et après chaque attente (au plus
``SHORT_WAIT`` s sans contrôle).
"""

from __future__ import annotations

import math
import time

SHORT_WAIT = 0.025  # s : en dessous (ou à égalité), l'attente est faite d'un bloc, sans garde intermédiaire
SPIN_MARGIN = 0.002  # s, attente active de départ avant l'échéance
MAX_SPIN = 0.016  # s, marge adoptée et borne de l'attente active sur une minuterie grossière (pas de 15,6 ms)


class PreciseWait:
    """Attente précise avec horloge et sommeil injectables (``clock`` : secondes flottantes monotones).

    ``active=False`` : aucune attente active ; on dort jusqu'à l'échéance (simulations dont l'horloge n'avance que par
    ``sleep``)."""

    def __init__(self, clock=time.perf_counter, sleep=time.sleep, *, margin=SPIN_MARGIN, max_spin=MAX_SPIN,
                 active=True):
        if not (type(margin) in (int, float) and type(max_spin) in (int, float)
                and 0 <= margin <= max_spin and math.isfinite(max_spin)):
            raise ValueError("Marge d'attente active : 0 <= marge <= maximum.")
        self.clock, self.sleep, self.margin, self.max_spin, self.active = clock, sleep, float(margin), max_spin, active
        self.spun = 0.0  # s d'attente active cumulées (observation, tests)

    def __call__(self, seconds):
        """Attend ``seconds`` (au moins) sur ``clock``. Rend le dépassement de l'échéance, en s. Une durée nulle,
        négative ou non finie ne fait rien."""
        if not (type(seconds) in (int, float) and math.isfinite(seconds)) or seconds <= 0:
            return 0.0
        deadline = self.clock() + seconds
        while True:
            remaining = deadline - self.clock()
            if remaining <= 0:
                return -remaining
            spin = self.margin if self.active else 0.0
            if remaining > spin:
                asked = remaining - spin
                before = self.clock()
                self.sleep(asked)
                overshoot = (self.clock() - before) - asked
                if self.active and overshoot > self.margin:
                    # Minuterie grossière : un sommeil peut durer un pas de plus (15,6 ms). Dormir jusqu'à ``max_spin``
                    # avant l'échéance (un pas ou plus) garantit alors de ne plus la dépasser ; le reste est actif.
                    self.margin = self.max_spin
            else:  # attente active, bornée par la marge (``0 < remaining <= spin``)
                start = self.clock()
                while self.clock() < deadline:
                    pass
                self.spun += self.clock() - start


__all__ = ["MAX_SPIN", "SHORT_WAIT", "SPIN_MARGIN", "PreciseWait"]
