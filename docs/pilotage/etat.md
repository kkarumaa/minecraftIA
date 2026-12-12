# État du projet (pilotage du développement)

Document vivant tenu par le chef de projet en poste (humain ou agent). Il décrit **où en est le développement** et **quoi faire ensuite**, pour qu’un successeur reprenne sans relire tout l’historique. Ne pas confondre avec la « manageuse » de [manager.md](../manager.md), qui pilote les missions en jeu.

Règles de tenue : [AGENTS.md, section Reprise et passation](../../AGENTS.md#reprise-et-passation-entre-chefs-de-projet).

Statuts : `livré` (implémenté, vérifié, documenté), `partiel`, `à faire`, `bloqué`, avec le niveau de preuve : simulation, poids locaux réels, Minecraft (version, chargeur, solo/serveur).

Dernière mise à jour : 2026-12-12.
Dernière vérification du code le 2026-12-12 sur `be5b9a1` augmenté du lot E6.3 (commité avec cette mise à jour) : `ruff check`, `compileall`, `pip check` et `git diff --check` OK ; `unittest` a exécuté 995 tests, dont 1 sauté. Simulation pour E6.3 ; essais en direct en section 1.20 d’[observation-ecran.md](../observation-ecran.md) et sections 10 et 10.1 d’[execution-ecran.md](../execution-ecran.md).

## Exigences et état de livraison

Exigences issues du mandat du joueur et de [AGENTS.md](../../AGENTS.md).

| # | Exigence | Statut | Preuve actuelle | Reste à faire |
| --- | --- | --- | --- | --- |
| E1 | Installation reproductible, détection des ressources, choix et mémorisation du modèle local | partiel | `setup-local` mesuré avec Ollama 0.40.21, profils `gpu-limite` et `gpu-standard` sur poids réels ([local-model.md](../local-model.md)) | Mesurer la cohabitation avec un client Minecraft lancé ; profils `cpu` et `gpu-plus` encore estimés. |
| E2 | Moteur d’inférence et modèle interchangeables, profil exploitable par la manageuse | partiel | Contrat `LocalAgent`, table de fabriques `engines`, `recommended_granularity` | Qualifier un second moteur ; granularité recommandée mesurée seulement en simulation. |
| E3 | Pilotage des missions par une manageuse externe (JSON/MCP v1), délégation, reprise sans duplication | livré en simulation | Tests `test_manager`, `test_protocol` ; parcours JSON documenté | Vérifier un parcours complet en jeu. |
| E4 | Mémoire du monde persistante, interrogeable hors jeu | livré en simulation | SQLite `reports/worlds.sqlite3`, commande `memory` | Alimenter depuis des observations réelles sans mod ; écarts mémoire/observation en jeu. |
| E5 | Observation sans mod sur tout client Java (vanilla, moddé, solo, serveur) | partiel | Lots 0 à L9 testés en simulation, dont `mc.py observe` en lecture seule et le recoupement de la phase. Première qualification sur Minecraft 1.20.6 vanilla en solo (FTB) : détection de fenêtre, profil client, pause, F3 et barre avec les mains vides (sections 1.13 et 1.14 d’[observation-ecran.md](../observation-ecran.md)). | **Chantier principal** : interfaces et inventaires, qualification du ciel et du réveil, `reducedDebugInfo` et qualification par variante. |
| E6 | Exécution d’actions sans mod, même circuit de validation pour toutes les origines | partiel | `SendInput` à codes physiques, arrêt d’urgence et relâchement testés en simulation | S’adapter aux raccourcis et réglages du client et garantir l’absence de clic gauche hors interface (voir Dette) ; brancher l’observation automatique, qualifier pas, visée, ouverture, transfert, sommeil sur l’instance vanilla. |
| E7 | Catalogue de capacités reflétant backend, qualification et autorisations | partiel | Catalogue simulation ; catalogue Forge vide | Catalogue du backend écran ; retrait motivé des capacités non observables sur serveur. |
| E8 | Fabrication et cuisson (mission ferme à fer) | à faire | Spécifiées dans [control-windows.md](../control-windows.md#capacités-de-collecte) | Implémenter après l’observation des interfaces. |
| E9 | Documentation d’installation, de connexion de la manageuse et d’exploitation | partiel | README, docs/ | À compléter au fil des chantiers E5–E8. |

## Prochaines étapes recommandées

1. E6 (`ScreenControl`) : interface validée ([execution-ecran.md](../execution-ecran.md)) ; E6.0 (contrats purs) et E6.1 (`runtime/screen_control.py` : exécution gardée des plans, relâchement, moniteur par session, squelette `ScreenControl`) et E6.2 (boucle d’entretien bornée `maintain_once` : pause, F3, stationnement, journal) livrés en simulation ; trames vides refusées ; sortie de pause et ouverture de F3 qualifiées en direct (section 10 d’[execution-ecran.md](../execution-ecran.md)) ; premier plan avant lecture et stationnement qualifiés en direct (section 10.1) ; E6.3 livré en simulation (`screen_click.py` : clic gardé Q7 ; `screen_aim.py` : regard calibré par F3, profil local `reports/screen/aim.json`) ; suite : qualification en direct du clic et du regard (script local `clic_regard_direct.py`), puis E6.4, puis qualification en direct de l’entretien (script local `captures/qualification-e6/entretien_direct.py`, accord du joueur), puis E6.3 à E6.6 ; sortie de pause par une action bornée et vérifiée, séquence de la garde du clic, stationnement du curseur et qualification des actions une par une avec les réglages effectifs du client.
2. Détecter automatiquement les chemins de la police et du fichier de langue depuis l’instance.

## Décisions structurantes

| Date | Décision | Justification |
| --- | --- | --- |
| 2026-12-12 | Interface E6 validée ([execution-ecran.md](../execution-ecran.md)) avec les recommandations N1–N12 : actions d’entretien internes, sortie de pause automatique bornée, prise/pose en qualification, `transfer_exact` par pile entière, âge vérifié sur la dernière lecture, F3 jamais refermé, marche en E6.7, 500 ms pour les entrées de monde, moniteur par session, focus avant le premier appui, exposition progressive, accord du joueur par série d’essais | Décision du joueur |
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

- E6.3 : gain du regard estimé à environ 6,7 comptes par degré contre 7,4 mesurés (note 4.3) ; lecture d’interface dans le crochet `confirm` à mesurer contre la limite de 250 ms ; `hover_settle` et `look_settle` à qualifier ; E6.4 doit traiter `InputRefused` (refus de garde) et `InputAborted` (entrée interrompue) de `click_slot`.
- « F3 fermé » exige désormais la barre d’objets retrouvée : en mode F1 (HUD masqué), en spectateur ou barre recouverte, F3 est non établi et l’entretien n’agit pas (échec fermé, non qualifié). Un échec isolé de la suite, non reproduit, reste à surveiller.
- `ScreenControl` : une sortie du processus sans `close()` (ou `with`) tue le moniteur sans relâcher les entrées ; un refus avant toute entrée (`InputAborted.emitted` vide) met encore l’action en incertitude dans `Engine.propose` (à traiter en E6.4) ; délai de stabilisation `settle` et confirmation légère par pixels à qualifier.
- Pile portée : prouvée au stationnement par la quantité ou par une masse d’au moins 12 cellules GUI étrangères ; ce seuil, choisi par conception, a été confirmé en direct sur une torche seule ; d’autres objets restent à qualifier. La pile stationnée touche le cadre haut de la rangée de cases (`PARK_OFFSET`).
- Première lecture à froid plus lente (~0,7 s de construction et d’imports) : réchauffer l’observateur au démarrage de session pour E6.
- Mains dans un coffre ouvert : la case choisie de la barre est relue, mais la main secondaire reste celle de la dernière vue de jeu, et un échange par la touche de main secondaire sur une case survolée n’est pas vu. Pose d’un objet dans la case choisie pendant l’ouverture à qualifier en direct.
- `engine.propose` vérifie l’âge sur la première lecture alors qu’il en enchaîne plusieurs (marge actuelle d’environ 2×) : budget d’âge à prévoir pour E6.
- Détection de fenêtre (`src/minecraftia/window_selection.py`) confirmée sur l’instance vanilla FTB Minecraft 1.20.6 (`javaw.exe`, classe `GLFW30`, exécutable lisible) ; les clients d’une autre bibliothèque de fenêtrage exigent la clé `window`. Les variantes moddé et serveur restent à qualifier.
- Chemins de la police (`ascii.png`) et du fichier de langue à configurer à la main dans la clé `screen` : détection automatique depuis l’instance (jar, index d’actifs, lanceur) à faire et à qualifier.
- Solo avec `pauseOnLostFocus` : le jeu se met en pause dès qu’il perd le premier plan ; E6 devra quitter l’écran de pause par une action bornée et vérifiée.
- Phase jour/nuit (L9) : couleurs du ciel, reconnaissance du réveil, interruptions et dérive du compteur à qualifier en jeu. Un ciel masqué (notamment en vue de coffre) maintient la phase inconnue. Le sommeil par le backend écran attend E6 et cette qualification.
- Barre d’objets : le charbon seul est indéterminé en direct sur le profil qualifié. Les objets dont le rendu se confond avec le fond restent à traiter avant toute qualification d’une action qui exige des mains vides. À l’échelle 1, l’absence d’indice d’occupation laisse la main principale inconnue.
- Assemblage (L7) : le sens du partenaire a été corrigé et vérifié sur la moitié droite orientée nord observée. Surbrillance au survol, stationnement du pointeur, seuils `burst_gap`, `max_open_gap`, `max_speed` et latence réelle de capture à qualifier. La garde du clic conserve le résiduel d’un contenu qui change puis revient entre deux trames.
- Interfaces (L4) et icônes (L5) : en rejeu des captures, la géométrie des deux coffres résiste au recouvrement mesuré près du stationnement. Le pointeur et son halo rendent désormais la zone de pile portée illisible. La preuve du curseur vide ou d’une pile réellement portée en présence de ce recouvrement reste à qualifier. Les deux icônes ont été relues hors jeu avec zones d’infobulle et vérité terrain opérateur. La localisation automatique, les autres variantes et les objets enchantés restent à qualifier.
- Lecture F3 (L3) : position, vue, dimension et bloc visé sont relus derrière les coffres sur les captures de l’essai. La lecture en direct du F3 assombri, les lignes masquées par `reducedDebugInfo`, la portée de 6 blocs et les autres variantes restent à qualifier.
- Profil client : lecture d’`options.txt` (échelle 4, touches physiques ZQSD sur AZERTY) confirmée sur l’instance vanilla 1.20.6. Échelle automatique et raccourci F3 atypique à qualifier ; version et chargeur non détectés lors du chargement du profil.
- La session assistée (`mc.py session`) demande encore de confirmer « l’attaque désaffectée » : à reprendre avec la dette des raccourcis ci-dessous.

- `runtime/minecraft_control.py` envoie des touches physiques fixes (table `KEYS`) en supposant les raccourcis par défaut, et la procédure du README demande au joueur de modifier ses réglages (Attaquer, entrée brute, pause à la perte de focus). Contraire à la règle du 2026-12-11 : lire les raccourcis effectifs, tenir compte de la disposition du clavier (AZERTY sur la machine de qualification) et tolérer `rawMouseInput` et `pauseOnLostFocus`, actifs dans l’instance vanilla.
- **Risque à traiter avec E6 — clic gauche hors interface.** Désaffecter « Attaquer » protégeait le monde : un Maj + clic gauche envoyé alors que le coffre n’est plus ouvert (fermeture, latence, observation périmée, vue déplacée) ne faisait rien. Sans ce réglage, le clic part dans le monde et peut casser un bloc fragile (torche, culture, rail), commencer à miner, casser si le bouton reste enfoncé, ou frapper une entité ou un autre joueur. L’outil doit donc : n’envoyer un clic gauche que dans une interface confirmée par une capture prise juste avant ; l’annuler si l’observation est trop ancienne ou ambiguë ; relâcher le bouton même après une erreur ; n’autoriser aucun clic gauche dans le monde tant qu’aucune mission n’exige de casser un bloc. Prévoir des tests dédiés (interface fermée entre l’observation et le clic, capture périmée, échec avant relâchement).

- Formatage automatique (`ruff format`) non activé : à décider avec le joueur, dans un commit dédié qui ne mélange pas d’autre changement.

## Blocages et décisions en attente du joueur

- Autorisation pour les entrées d’un essai de requalification du pointeur et de F3 assombri dans les coffres.
