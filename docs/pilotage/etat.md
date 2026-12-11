# État du projet (pilotage du développement)

Document vivant tenu par le chef de projet en poste (humain ou agent). Il décrit **où en est le développement** et **quoi faire ensuite**, pour qu’un successeur reprenne sans relire tout l’historique. Ne pas confondre avec la « manageuse » de [manager.md](../manager.md), qui pilote les missions en jeu.

Règles de tenue : [AGENTS.md, section Reprise et passation](../../AGENTS.md#reprise-et-passation-entre-chefs-de-projet).

Statuts : `livré` (implémenté, vérifié, documenté), `partiel`, `à faire`, `bloqué`, avec le niveau de preuve : simulation, poids locaux réels, Minecraft (version, chargeur, solo/serveur).

Dernière mise à jour : 2026-12-11.
Dernière vérification : 2026-12-12, sur `5d19d4f` augmenté des corrections de la première qualification (commitées avec cette mise à jour) : `ruff check` OK ; `unittest` 640 tests OK, 1 sauté ; `compileall` OK ; `pip check` OK. Simulation, plus lecture de captures réelles de Minecraft 1.20.6 vanilla (solo, instance FTB).

## Exigences et état de livraison

Exigences issues du mandat du joueur et de [AGENTS.md](../../AGENTS.md).

| # | Exigence | Statut | Preuve actuelle | Reste à faire |
| --- | --- | --- | --- | --- |
| E1 | Installation reproductible, détection des ressources, choix et mémorisation du modèle local | partiel | `setup-local` mesuré avec Ollama 0.40.21, profils `gpu-limite` et `gpu-standard` sur poids réels ([local-model.md](../local-model.md)) | Mesurer la cohabitation avec un client Minecraft lancé ; profils `cpu` et `gpu-plus` encore estimés. |
| E2 | Moteur d’inférence et modèle interchangeables, profil exploitable par la manageuse | partiel | Contrat `LocalAgent`, table de fabriques `engines`, `recommended_granularity` | Qualifier un second moteur ; granularité recommandée mesurée seulement en simulation. |
| E3 | Pilotage des missions par une manageuse externe (JSON/MCP v1), délégation, reprise sans duplication | livré en simulation | Tests `test_manager`, `test_protocol` ; parcours JSON documenté | Vérifier un parcours complet en jeu. |
| E4 | Mémoire du monde persistante, interrogeable hors jeu | livré en simulation | SQLite `reports/worlds.sqlite3`, commande `memory` | Alimenter depuis des observations réelles sans mod ; écarts mémoire/observation en jeu. |
| E5 | Observation sans mod sur tout client Java (vanilla, moddé, solo, serveur) | partiel | Capture GDI de la fenêtre ; détection de fenêtre indépendante du titre (simulation) ; lecture de l’état transcrite par un opérateur ; [interface validée](../observation-ecran.md) ; lots 0, L1 (trames Win32), L2 (profil client), L3 (glyphes, lecture F3), L4 (interfaces, cases, quantités), L5 (icônes), L6 (politique, garde du clic) et L7 (assemblage, adaptateur moteur, test de bout en bout) codés et testés en simulation  ; L8 : commande `mc.py observe` en lecture seule, clé de configuration `screen`, `context.observation` dans le protocole v1 (non exposé par les commandes `json`/`mcp`) | **Chantier principal** : lecture automatique de l’écran (F3, interfaces, inventaires), gestion de `reducedDebugInfo`, qualification par variante. |
| E6 | Exécution d’actions sans mod, même circuit de validation pour toutes les origines | partiel | `SendInput` à codes physiques, arrêt d’urgence et relâchement testés en simulation | S’adapter aux raccourcis et réglages du client et garantir l’absence de clic gauche hors interface (voir Dette) ; brancher l’observation automatique, qualifier pas, visée, ouverture, transfert, sommeil sur l’instance vanilla. |
| E7 | Catalogue de capacités reflétant backend, qualification et autorisations | partiel | Catalogue simulation ; catalogue Forge vide | Catalogue du backend écran ; retrait motivé des capacités non observables sur serveur. |
| E8 | Fabrication et cuisson (mission ferme à fer) | à faire | Spécifiées dans [control-windows.md](../control-windows.md#capacités-de-collecte) | Implémenter après l’observation des interfaces. |
| E9 | Documentation d’installation, de connexion de la manageuse et d’exploitation | partiel | README, docs/ | À compléter au fil des chantiers E5–E8. |

## Prochaines étapes recommandées

1. Corriger la lecture des mains vides sur la vraie barre d’objets et rendre « illisible » un `Targeted Block` entièrement masqué, à partir des captures de la première qualification ; puis relancer `mc.py observe` en jeu (voir la section 1.13 d’[observation-ecran.md](../observation-ecran.md)).
2. Installer le décor de test (coffres, lit) dans le monde de qualification, figer une nouvelle référence, puis qualifier les interfaces de coffre et les icônes.
3. Lot L9 (phase jour/nuit et assouplissement de `check_state`), puis E6 (`ScreenControl` : exécution des entrées sur ce backend, séquence de la garde du clic, stationnement du curseur).
3. Dès qu’une session en jeu est possible, qualifier en priorité la lecture F3 (ombre du texte, couleurs, formats des lignes, géométrie) : toutes les valeurs par défaut de L3 sont des hypothèses. Trancher en L7 le code de refus des écrans sans menu (pause, mort, chat : `inconsistent` aujourd’hui, `masked` ou code dédié proposé). Avant L3 : faire valider au joueur l’installation de numpy (version épinglée dans `requirements.txt`).
3. Qualifier la détection de fenêtre (processus Java, classe `GLFW30`, lecture de l’exécutable) sur l’instance vanilla FTB, sans envoyer d’entrée.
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
| 2026-12-11 | Fenêtre du jeu détectée par processus Java et classe de fenêtre, jamais par le titre ; priorité `--hwnd` > clé facultative `window` de la configuration > défauts ; ambiguïté = échec listant les candidats. La sortie de `status` remplace `verified_java`/`requires_hwnd` par `games`, `unverifiable`, `rejected`, `criteria`. | Accord du joueur sur une clé de configuration purement additive ; aucun client ni titre codé en dur. |
| 2026-12-11 | Interface d’observation par écran validée ([décisions Q1–Q10](../observation-ecran.md)) : lecture par gabarits de police et empreintes avec numpy (pas d’OCR) ; ressources du client lues en lecture seule ; F3 ouvert par l’outil après vérification ; phase jour/nuit par déduction visuelle recoupée avec un compteur depuis le dernier réveil ; `options.txt` illisible ou `reducedDebugInfo` = observation seule ; garde du clic gauche (≤ 250 ms, 2 trames) ; pas de transfert par touche numérique ; ajouts additifs `context.observation` et `metadata.provenance` sans migration ; liste blanche configurable de titres de menus de plugin. | Réponses du joueur aux questions de la proposition. |
| 2026-12-11 | Backend écran non exposé aux commandes `json`/`mcp`/`memory` avant E6 ; première qualification en lecture seule (`mc.py observe`) sur l’instance vanilla FTB autorisée. | Décisions du joueur après L8. |
| 2026-12-11 | Règles des agents centralisées dans AGENTS.md, importées par CLAUDE.md. | Une seule source pour Codex, Claude Code et les autres agents. |

## Dette et anomalies connues

- Détection de fenêtre (`src/minecraftia/window_selection.py`) vérifiée seulement avec des fenêtres simulées : la classe `GLFW30` et la lecture de l’exécutable du processus de l’instance FTB restent à qualifier ; les clients d’une autre bibliothèque de fenêtrage exigent la clé `window`.
- Chemins de la police (`ascii.png`) et du fichier de langue à configurer à la main dans la clé `screen` : détection automatique depuis l’instance (jar, index d’actifs, lanceur) à faire et à qualifier.
- Solo avec `pauseOnLostFocus` : le jeu se met en pause dès qu’il perd le premier plan ; E6 devra quitter l’écran de pause par une action bornée et vérifiée.
- Lecture F3 : une ligne `Targeted Block` entièrement recouverte est lue comme « rien n’est visé » (confiance 0,8) au lieu d’illisible ; mains vides illisibles sur la vraie barre d’objets.
- Assemblage (L7) : géométrie de la barre rapide, lignes F3 `facing`/`type` du coffre, rendu de la surbrillance au survol, `PARK_OFFSET`, seuils `burst_gap`, `max_open_gap`, `max_speed` et latence réelle de capture à qualifier ; garde du clic : résiduel d’un contenu qui change puis revient entre deux trames.
- Interfaces (L4) et icônes (L5) : couleurs du biseau et du fond, positions des cases, écart de 13 px, écrans sans cases, curseur système en jeu, zones de quantité et de durabilité, stabilité des icônes 3D et du reflet, infobulles, noms ambigus du fichier de langue : à qualifier sur 1.20.6. Objets enchantés non identifiables.
- Lecture F3 (L3) : couleurs, présence de l’ombre, formats des lignes, géométrie, lignes masquées par `reducedDebugInfo` et portée de 6 blocs à qualifier sur 1.20.6 ; `target_chest_partner` non produit (coffre visé refusé).
- Profil client : format réel d’`options.txt`, règle d’échelle automatique, scancodes physiques sur AZERTY et absence de raccourci F3 à qualifier sur l’instance vanilla 1.20.6 ; version et chargeur non détectés.
- La session assistée (`mc.py session`) demande encore de confirmer « l’attaque désaffectée » : à reprendre avec la dette des raccourcis ci-dessous.

- `runtime/minecraft_control.py` envoie des touches physiques fixes (table `KEYS`) en supposant les raccourcis par défaut, et la procédure du README demande au joueur de modifier ses réglages (Attaquer, entrée brute, pause à la perte de focus). Contraire à la règle du 2026-12-11 : lire les raccourcis effectifs, tenir compte de la disposition du clavier (AZERTY sur la machine de qualification) et tolérer `rawMouseInput` et `pauseOnLostFocus`, actifs dans l’instance vanilla.
- **Risque à traiter avec E6 — clic gauche hors interface.** Désaffecter « Attaquer » protégeait le monde : un Maj + clic gauche envoyé alors que le coffre n’est plus ouvert (fermeture, latence, observation périmée, vue déplacée) ne faisait rien. Sans ce réglage, le clic part dans le monde et peut casser un bloc fragile (torche, culture, rail), commencer à miner, casser si le bouton reste enfoncé, ou frapper une entité ou un autre joueur. L’outil doit donc : n’envoyer un clic gauche que dans une interface confirmée par une capture prise juste avant ; l’annuler si l’observation est trop ancienne ou ambiguë ; relâcher le bouton même après une erreur ; n’autoriser aucun clic gauche dans le monde tant qu’aucune mission n’exige de casser un bloc. Prévoir des tests dédiés (interface fermée entre l’observation et le clic, capture périmée, échec avant relâchement).

- Formatage automatique (`ruff format`) non activé : à décider avec le joueur, dans un commit dédié qui ne mélange pas d’autre changement.

## Blocages et décisions en attente du joueur

- Aucune pour l’instant.
