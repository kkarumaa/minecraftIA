# Modèles de délégation

Le chef de projet confie un chantier à un sous-agent avec la **consigne** ci-dessous ; le sous-agent rend le **compte rendu**. Les règles qui s’appliquent restent celles d’[AGENTS.md](../../AGENTS.md) : la consigne les complète, elle ne les remplace pas.

## Consigne

```markdown
### Consigne — titre court

- **Objectif :** ce qui doit être vrai à la fin, en une ou deux phrases.
- **Livrable :** code, tests, documentation attendus.
- **À lire d’abord :** fichiers, docs, exigences de etat.md concernées.
- **Fichiers autorisés en écriture :** liste exhaustive ; tout autre fichier est en lecture seule.
- **Interfaces à respecter :** signatures, formats, protocole v1 à ne pas modifier.
- **Limites :** ce qui est interdit (Minecraft, installation de dépendance, réseau, commit…).
- **Vérifications attendues :** au minimum celles d’AGENTS.md (`ruff check`, `unittest`, `compileall`, `pip check`), plus les commandes propres au chantier et le niveau de preuve visé (simulation, poids locaux, Minecraft).
- **Modèle et effort :** choix retenu pour ce chantier.
```

## Compte rendu

```markdown
### Compte rendu — titre de la consigne

- **Résultat :** fait / partiel / bloqué, en une phrase.
- **Fichiers modifiés :** chemins.
- **Décisions touchant d’autres composants :** …
- **Commandes et résultats :** avant et après les changements, pour distinguer une régression d’un échec déjà présent ; `ruff check` lancé juste avant de rendre le compte rendu, constats restants listés avec leur justification.
- **Niveau de preuve :** simulation / poids locaux / Minecraft (version, chargeur, solo ou serveur).
- **Écarts à la consigne :** fichiers hors liste, limites non tenues, avec la raison.
- **Reste à vérifier :** cas non couverts, vérifications impossibles et pourquoi.
```
