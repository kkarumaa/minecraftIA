# État du projet (pilotage du développement)

Document vivant tenu par le chef de projet en poste (humain ou agent). Il décrit **où en est le développement** et **quoi faire ensuite**, pour qu’un successeur reprenne sans relire tout l’historique. Ne pas confondre avec la « manageuse » de [manager.md](../manager.md), qui pilote les missions en jeu.

Règles de tenue : [AGENTS.md, section Reprise et passation](../../AGENTS.md#reprise-et-passation-entre-chefs-de-projet).

Statuts : `livré` (implémenté, vérifié, documenté), `partiel`, `à faire`, `bloqué`, avec le niveau de preuve : simulation, poids locaux réels, Minecraft (version, chargeur, solo/serveur).

Dernière mise à jour : 2026-12-11.
Dernière vérification : 2026-12-11, code identique à celui du commit `0ea7226` (les commits suivants ne touchent que la documentation) ; `unittest` 72 tests, 1 erreur connue (voir Dette) ; `compileall` OK.

## Exigences et état de livraison

Exigences issues du mandat du joueur et de [AGENTS.md](../../AGENTS.md).

| # | Exigence | Statut | Preuve actuelle | Reste à faire |
| --- | --- | --- | --- | --- |
| E1 | Installation reproductible, détection des ressources, choix et mémorisation du modèle local | partiel | `setup-local` mesuré avec Ollama 0.40.21, profils `gpu-limite` et `gpu-standard` sur poids réels ([local-model.md](../local-model.md)) | Mesurer la cohabitation avec un client Minecraft lancé ; profils `cpu` et `gpu-plus` encore estimés. |
| E2 | Moteur d’inférence et modèle interchangeables, profil exploitable par la manageuse | partiel | Contrat `LocalAgent`, table de fabriques `engines`, `recommended_granularity` | Qualifier un second moteur ; granularité recommandée mesurée seulement en simulation. |
| E3 | Pilotage des missions par une manageuse externe (JSON/MCP v1), délégation, reprise sans duplication | livré en simulation | Tests `test_manager`, `test_protocol` ; parcours JSON documenté | Vérifier un parcours complet en jeu. |
| E4 | Mémoire du monde persistante, interrogeable hors jeu | livré en simulation | SQLite `reports/worlds.sqlite3`, commande `memory` | Alimenter depuis des observations réelles sans mod ; écarts mémoire/observation en jeu. |
| E5 | Observation sans mod sur tout client Java (vanilla, moddé, solo, serveur) | partiel | Capture GDI de la fenêtre ; lecture de l’état transcrite par un opérateur | **Chantier principal** : lecture automatique de l’écran (F3, interfaces, inventaires), gestion de `reducedDebugInfo`, qualification par variante. |
| E6 | Exécution d’actions sans mod, même circuit de validation pour toutes les origines | partiel | `SendInput` à codes physiques, arrêt d’urgence et relâchement testés en simulation | S’adapter aux raccourcis et réglages du client et garantir l’absence de clic gauche hors interface (voir Dette) ; brancher l’observation automatique, qualifier pas, visée, ouverture, transfert, sommeil sur l’instance vanilla. |
| E7 | Catalogue de capacités reflétant backend, qualification et autorisations | partiel | Catalogue simulation ; catalogue Forge vide | Catalogue du backend écran ; retrait motivé des capacités non observables sur serveur. |
| E8 | Fabrication et cuisson (mission ferme à fer) | à faire | Spécifiées dans [control-windows.md](../control-windows.md#capacités-de-collecte) | Implémenter après l’observation des interfaces. |
| E9 | Documentation d’installation, de connexion de la manageuse et d’exploitation | partiel | README, docs/ | À compléter au fil des chantiers E5–E8. |

## Prochaines étapes recommandées

1. Corriger le test en échec connu (voir Dette).
2. Rendre la détection de fenêtre indépendante du titre (voir Dette) et configurable.
3. Concevoir l’interface du backend d’observation par écran (`runtime/`) et ses observations de test (captures fictives dans `tests/`) avant tout code parallèle.
4. Qualifier la capture et la lecture F3 sur l’instance vanilla de l’application FTB, dans le [monde de qualification](../monde-qualification.md) restauré. Installer d’abord le décor de test (coffres, lit) et figer une nouvelle référence.
5. Brancher l’exécution sur ce backend et qualifier les actions une par une.

## Décisions structurantes

| Date | Décision | Justification |
| --- | --- | --- |
| 2026-12-11 | Le chemin principal est sans mod : capture d’écran et entrées Windows. Forge devient facultatif. | Exigence du joueur : tout client Java, vanilla ou moddé, solo ou serveur. |
| 2026-12-11 | Qualification en jeu sur l’instance vanilla FTB (Minecraft 1.20.6), monde figé `MinecraftIA-Qualification` : Survie, Paisible, superflat, graine `minecraftia`, commandes autorisées pour l’opérateur seulement. | Demande du joueur : un seul monde nommé, restauré avant chaque essai ; ne pas toucher aux autres mondes. |
| 2026-12-11 | L’outil s’adapte aux réglages du client (raccourcis, clavier, pause, entrée brute) sans les modifier. | Décision du joueur : il doit fonctionner sur n’importe quel client tel qu’il est configuré. |
| 2026-12-11 | Toute nouvelle dépendance et toute modification technique importante se discutent avec le joueur avant d’être engagées. | Le joueur est ingénieur de développement et veut valider ces choix. |
| 2026-12-11 | Ruff 0.17.7 (dépendance de développement, `requirements-dev.txt`) fait partie des vérifications ; règles `E`, `F`, `I`, `B`, `UP`, lignes de 120 caractères, sans `ruff format` pour l’instant. Tout sous-agent le lance avant son compte rendu. | Accord du joueur : détecter noms non définis, imports inutiles et pièges courants que `compileall` ne voit pas. |
| 2026-12-11 | Règles des agents centralisées dans AGENTS.md, importées par CLAUDE.md. | Une seule source pour Codex, Claude Code et les autres agents. |

## Dette et anomalies connues

- `tests/test_inference.py` : `test_checks_catalog_parameter_constraints_before_returning_action` échoue (`Engine(None, …)` → `AttributeError` sur `config.chests` dans `src/minecraftia/engine.py`). Présent avant le recentrage du projet.
- `runtime/minecraft_control.py` : la détection automatique de fenêtre ne reconnaît que les titres commençant par `Minecraft` ou le titre Direwolf20 codé en dur ; les autres clients exigent `--hwnd`.

- `runtime/minecraft_control.py` envoie des touches physiques fixes (table `KEYS`) en supposant les raccourcis par défaut, et la procédure du README demande au joueur de modifier ses réglages (Attaquer, entrée brute, pause à la perte de focus). Contraire à la règle du 2026-12-11 : lire les raccourcis effectifs, tenir compte de la disposition du clavier (AZERTY sur la machine de qualification) et tolérer `rawMouseInput` et `pauseOnLostFocus`, actifs dans l’instance vanilla.
- **Risque à traiter avec E6 — clic gauche hors interface.** Désaffecter « Attaquer » protégeait le monde : un Maj + clic gauche envoyé alors que le coffre n’est plus ouvert (fermeture, latence, observation périmée, vue déplacée) ne faisait rien. Sans ce réglage, le clic part dans le monde et peut casser un bloc fragile (torche, culture, rail), commencer à miner, casser si le bouton reste enfoncé, ou frapper une entité ou un autre joueur. L’outil doit donc : n’envoyer un clic gauche que dans une interface confirmée par une capture prise juste avant ; l’annuler si l’observation est trop ancienne ou ambiguë ; relâcher le bouton même après une erreur ; n’autoriser aucun clic gauche dans le monde tant qu’aucune mission n’exige de casser un bloc. Prévoir des tests dédiés (interface fermée entre l’observation et le clic, capture périmée, échec avant relâchement).

- Constats Ruff restants (15) dans les fichiers du chantier de détection de fenêtre, non commité au moment de l’ajout de Ruff et laissés intacts : `runtime/minecraft_control.py`, `scripts/mc.py`, `src/minecraftia/state.py`, `src/minecraftia/window_selection.py`, `tests/test_inference.py`, `tests/test_window_detection.py`. Les corriger en clôturant ce chantier (`ruff check --fix` pour les imports, puis les lignes longues, `UP031` et le `zip` sans `strict=`).
- Formatage automatique (`ruff format`) non activé : à décider avec le joueur, dans un commit dédié qui ne mélange pas d’autre changement.

## Blocages et décisions en attente du joueur

- Aucune pour l’instant.
