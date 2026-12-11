# Journal de pilotage

Historique des sessions de développement, **la plus récente en haut**. Une entrée par session de chef de projet ; ne jamais réécrire les entrées passées, ajouter une correction datée si besoin. L’état courant et les prochaines étapes sont dans [etat.md](etat.md).

Ne consigner ni coordonnées réelles, ni captures, ni données personnelles : elles restent dans `captures/` et `reports/`.

## Modèle d’entrée

```markdown
## AAAA-MM-JJ — titre court

- **Agent / modèle :** …
- **Objectif de la session :** …
- **Réalisé :** changements, avec chemins et commits.
- **Vérifications :** commandes lancées et résultats (simulation / poids locaux / Minecraft : version, chargeur, solo ou serveur).
- **Décisions :** reportées aussi dans etat.md.
- **Non terminé / blocages :** …
- **Passation :** ce que le successeur doit faire en premier.
```

## 2026-12-11 — Ajout de Ruff aux vérifications

- **Agent / modèle :** Claude Code (Opus 5.5).
- **Objectif de la session :** intégrer le linter Ruff, accepté par le joueur, au développement et aux comptes rendus des sous-agents.
- **Réalisé :** Ruff 0.17.7 installé dans `.venv` et figé dans `requirements-dev.txt` ; configuration `[tool.ruff]` dans `pyproject.toml` (E402 ignoré dans `scripts/` et `tests/`, qui ajoutent `src/` au chemin) ; constats corrigés dans les fichiers propres (imports triés, `zip(strict=True)`, `itertools.pairwise`, lignes longues, `noqa: B023` commenté dans `runtime/forge_control.py`, faux positif d’un rappel synchrone). AGENTS.md, README, `delegation.md` et etat.md mis à jour. Non commité.
- **Vérifications :** simulation uniquement. `ruff check` : 15 constats restants, tous dans les fichiers du chantier de détection de fenêtre en cours (voir etat.md, Dette) ; `unittest` 87 tests OK sur l’arbre de travail incluant ce chantier, et 72 tests dont 1 erreur connue (voir etat.md, Dette) sur le contenu seul du commit Ruff ; `compileall` OK ; `pip check` OK.
- **Décisions :** voir etat.md, Décisions structurantes.
- **Non terminé / blocages :** fichiers du chantier de détection de fenêtre non touchés pour ne pas interférer avec le travail en cours ; README partagé avec ce chantier.
- **Passation :** commiter Ruff séparément du chantier de détection de fenêtre, puis traiter les 15 constats restants à sa clôture.

## 2026-12-11 — Risque du clic gauche hors interface

- **Agent / modèle :** Claude Code (Opus 5.5).
- **Objectif de la session :** consigner un risque identifié avec le joueur pour le prochain chef de projet.
- **Réalisé :** etat.md : risque du clic gauche hors interface ajouté à la dette, avec les garde-fous et tests attendus ; E6 y renvoie.
- **Vérifications :** documentation uniquement, pas de changement de code.
- **Décisions :** aucune nouvelle.
- **Non terminé / blocages :** aucun.
- **Passation :** traiter ce risque avant de qualifier le transfert en coffre sans désaffecter « Attaquer ».

## 2026-12-11 — Réglages du client et décisions à discuter

- **Agent / modèle :** Claude Code (Opus 5.5).
- **Objectif de la session :** inscrire deux décisions du joueur dans les règles.
- **Réalisé :** AGENTS.md : l’outil s’adapte aux réglages du client sans les modifier ; nouvelles dépendances et modifications techniques importantes discutées avec le joueur. README (limite actuelle signalée), `docs/monde-qualification.md` (réglages qualifiés tels quels) et etat.md (dette, E6, décisions) alignés.
- **Vérifications :** documentation uniquement, pas de changement de code.
- **Décisions :** voir etat.md, Décisions structurantes.
- **Non terminé / blocages :** le contrôleur suppose encore les raccourcis par défaut (dette).
- **Passation :** traiter l’adaptation aux raccourcis avec le chantier E6.

## 2026-12-11 — Règles de pilotage et de délégation

- **Agent / modèle :** Claude Code (Opus 5.5).
- **Objectif de la session :** corriger les règles de pilotage relues avec le joueur.
- **Réalisé :** le « commit de référence » d’etat.md devient la « dernière vérification » (un fichier ne peut pas citer le commit qui l’enregistre) ; modèles de consigne et de compte rendu dans `docs/pilotage/delegation.md`, référencés par AGENTS.md ; en-tête d’etat.md réduit à un lien vers AGENTS.md.
- **Vérifications :** documentation uniquement, pas de changement de code.
- **Décisions :** le joueur ne veut pas que le chef de projet (modèle coûteux) refasse lui-même les vérifications qu’un modèle moins coûteux peut faire. Pas d’archivage du journal pour l’instant.
- **Non terminé / blocages :** aucun.
- **Passation :** inchangée, voir « Prochaines étapes recommandées » d’etat.md.

## 2026-12-11 — Création du monde de qualification figé

- **Agent / modèle :** Claude Code (Opus 5.5).
- **Objectif de la session :** créer une fois pour toutes un monde de test nommé et le figer.
- **Réalisé :** instance FTB « Minecraft 1.20.6 » lancée pour la première fois ; monde `MinecraftIA-Qualification` créé (Survie, Paisible, superflat, graine `minecraftia`, structures désactivées, commandes autorisées), sauvegardé puis copié vers `worlds/` (ignoré par git) ; procédure de restauration dans `docs/monde-qualification.md` ; AGENTS.md, README et control-windows.md pointent vers ce monde.
- **Vérifications :** dossier du monde présent dans `saves`, copie de référence de même taille hors `session.lock`. Aucune action MinecraftIA exécutée en jeu.
- **Non terminé / blocages :** décor de test (coffres, lit) pas encore installé ; réglages client (`rawMouseInput`, `pauseOnLostFocus`, Attaquer) non modifiés.
- **Passation :** installer le décor, recopier la référence, puis qualifier la capture.

## 2026-12-11 — Mise en place du journal de pilotage

- **Agent / modèle :** Claude Code (Opus 5.5).
- **Objectif de la session :** permettre à des chefs de projet successifs de reprendre le développement.
- **Réalisé :** création de `docs/pilotage/etat.md` et de ce journal ; règle de reprise et de passation ajoutée à AGENTS.md ; lien depuis le README.
- **Vérifications :** documentation uniquement, pas de changement de code.
- **Non terminé / blocages :** aucun.
- **Passation :** commencer par les « Prochaines étapes recommandées » de etat.md.

## 2026-12-11 — Recentrage sur un moteur indépendant du client (`1a9ee3b`)

- **Agent / modèle :** Claude Code (Opus 5.5).
- **Objectif de la session :** adapter les consignes au nouveau mandat : tout client Java, vanilla ou moddé, solo ou serveur, sans mod.
- **Réalisé :** AGENTS.md réécrit (finalité, indépendance client/serveur, Forge facultatif, qualification vanilla en Paisible, délégation autorisée) ; CLAUDE.md importe AGENTS.md ; README et docs/ rendus génériques avec un tableau d’état de livraison ; garde-fous de la ferme à fer déplacés dans `tasks/`.
- **Vérifications :** `unittest` : 72 tests, 1 erreur déjà présente avant la modification ; `compileall` OK.
- **Décisions :** voir etat.md, section Décisions structurantes.
- **Non terminé / blocages :** le code n’est pas encore aligné (détection de fenêtre codée en dur, lecture de l’état par opérateur).
- **Passation :** le chantier principal est l’observation automatique par écran (E5).
