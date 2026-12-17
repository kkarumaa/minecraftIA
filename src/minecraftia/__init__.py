"""Helpers for controlled, screenshot-verified Minecraft desktop actions."""

import os

# numpy sert aux comparaisons de pixels, jamais à l'algèbre linéaire : sans cette limite, OpenBLAS réserve à
# l'import un tampon par cœur (~750 Mo sur 32 cœurs). Effectif si ce paquet est importé avant numpy ; une
# valeur déjà fixée dans l'environnement est respectée.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

__version__ = "0.1.0"
