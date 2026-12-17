"""Réglages communs à tous les processus de test, appliqués avant l'import des modules de test."""

import os

# OpenBLAS réserve à l'import de numpy un tampon par cœur (~750 Mo sur 32 cœurs) alors que les tests ne font
# aucune algèbre linéaire ; multiplié par les processus de pytest-xdist, cela épuisait la mémoire virtuelle
# de Windows. Un seul fil suffit ; une valeur déjà fixée dans l'environnement est respectée.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
