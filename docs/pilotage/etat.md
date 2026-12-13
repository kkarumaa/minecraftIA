# État du projet (pilotage du développement)

Document vivant tenu par le chef de projet en poste (humain ou agent). Il décrit **où en est le développement** et **quoi faire ensuite**, pour qu’un successeur reprenne sans relire tout l’historique. Ne pas confondre avec la « manageuse » de [manager.md](../manager.md), qui pilote les missions en jeu.

Règles de tenue : [AGENTS.md, section Reprise et passation](../../AGENTS.md#reprise-et-passation-entre-chefs-de-projet).

Statuts : `livré` (implémenté, vérifié, documenté), `partiel`, `à faire`, `bloqué`, avec le niveau de preuve : simulation, poids locaux réels, Minecraft (version, chargeur, solo/serveur).

Dernière mise à jour : 2026-12-13.
Dernière vérification automatisée le 2026-12-13 sur `dbfbfcc` augmenté du lot E6.5 (commité avec cette mise à jour). `unittest` a exécuté 1 172 tests, dont un sauté, sans échec (vérification indépendante). Ruff, `compileall`, `pip check` et `git diff --check` ont réussi ; aucun import de `runtime` dans `src`. Derniers essais en jeu le 2026-12-13 : quatre séquences E6.4 consécutives sur `33fbb0a`, puis `transfer_exact` aller-retour confirmé sur `a026d35`. [Transfert](../execution-ecran.md#1016-transfer_exact-qualifié-en-direct)

## Exigences et état de livraison

Exigences issues du mandat du joueur et de [AGENTS.md](../../AGENTS.md).

| # | Exigence | Statut | Preuve actuelle | Reste à faire |
| --- | --- | --- | --- | --- |
| E1 | Installation reproductible, détection des ressources, choix et mémorisation du modèle local | partiel | `setup-local` mesuré avec Ollama 0.40.21, profils `gpu-limite` et `gpu-standard` sur poids réels ([local-model.md](../local-model.md)) | Mesurer la cohabitation avec un client Minecraft lancé ; profils `cpu` et `gpu-plus` encore estimés. |
| E2 | Moteur d’inférence et modèle interchangeables, profil exploitable par la manageuse | partiel | Contrat `LocalAgent`, table de fabriques `engines`, `recommended_granularity` | Qualifier un second moteur ; granularité recommandée mesurée seulement en simulation. |
| E3 | Pilotage des missions par une manageuse externe (JSON/MCP v1), délégation, reprise sans duplication | livré en simulation | Tests `test_manager`, `test_protocol` ; parcours JSON documenté | Vérifier un parcours complet en jeu. |
| E4 | Mémoire du monde persistante, interrogeable hors jeu | livré en simulation | SQLite `reports/worlds.sqlite3`, commande `memory` | Alimenter depuis des observations réelles sans mod ; écarts mémoire/observation en jeu. |
| E5 | Observation sans mod sur tout client Java (vanilla, moddé, solo, serveur) | partiel | Lots 0 à L9 testés en simulation, dont `mc.py observe` en lecture seule et le recoupement de la phase. Première qualification sur Minecraft 1.20.6 vanilla en solo (FTB) : détection de fenêtre, profil client, pause, F3 et barre avec les mains vides (sections 1.13 et 1.14 d’[observation-ecran.md](../observation-ecran.md)). | **Chantier principal** : interfaces et inventaires, qualification du ciel et du réveil, `reducedDebugInfo` et qualification par variante. |
| E6 | Exécution d’actions sans mod, même circuit de validation pour toutes les origines | partiel | E6.0 à E6.5 vérifiés en simulation. Entretien, regard, clic gardé, ouverture, prise, pose, fermeture et transfert d’une pile anonyme via `screen-session` prouvés sur Minecraft 1.20.6 vanilla en solo. Séquence `open → pickup → place → close` confirmée quatre fois de suite via `screen-session` ; un refus de stationnement antérieur, non reproduit, reste inexpliqué. | Qualifier la fusion et le chemin moteur de `transfer_exact` ; mesurer la stabilisation réelle après `open`. E6.6, marche et sommeil restent à faire. |
| E7 | Catalogue de capacités reflétant backend, qualification et autorisations | partiel | Catalogue simulation ; catalogue Forge vide | Catalogue du backend écran ; retrait motivé des capacités non observables sur serveur. |
| E8 | Fabrication et cuisson (mission ferme à fer) | à faire | Spécifiées dans [control-windows.md](../control-windows.md#capacités-de-collecte) | Implémenter après l’observation des interfaces. |
| E9 | Documentation d’installation, de connexion de la manageuse et d’exploitation | partiel | README, docs/ | À compléter au fil des chantiers E5–E8. |

## Prochaines étapes recommandées

1. E6.4 (`ScreenControl`). La session a confirmé l’ouverture et la prise sans identifiant, puis émis le clic de pose sous la garde Q7. Séquence complète confirmée quatre fois de suite en direct, chacune sur un monde restauré (sections 10.13 et 10.14). Le refus de stationnement de la section 10.11 ne s’est pas reproduit ; `--trace-dir` reste à utiliser lors des essais suivants. [Dernier essai](../execution-ecran.md#1011-refus-du-stationnement-sur-la-dernière-trame-en-jeu)
2. E6.5 (`transfer_exact`) qualifié en direct pour une pile anonyme dans les deux sens (section 10.16) ; restent la fusion, la destination sans case vide et le chemin `Engine.propose`. Puis E6.6 (`json`/`mcp --screen`, et `memory --backend screen` après le parcours manageuse et l’accord du joueur) selon N11.
3. Reprendre la dette, notamment le seuil de distance F3, l’abandon d’un `pending`, les cases non lues près du stationnement et la détection automatique des chemins de police et de langue.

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
| 2026-12-12 | Règle « un coffre exige le jour confirmé » propre à la mission : clé de session `require_day` (défaut vrai). | Joueur |

## Dette et anomalies connues

- Pose : tolérance de 1 px GUI sur la position de la pile portée confirmée en direct sur une case ; pose sur une case occupée refusée, même objet compris. L’outil opérateur local doit vérifier le menu ouvert avant de déplacer le pointeur.
- Case survolée : placement de l’info-bulle mesuré à l’échelle GUI 4 seulement. Cohérence F3 : un bloc visé à ≈ 18 blocs est jugé incompatible et bloque la lecture (seuil à revoir). Note 4.3 : gain mesuré 0,15 °/compte, pas ≈ 7,4 comptes par degré. Lecture d’interface dans `confirm` (limite 250 ms) et `hover_settle` à mesurer ; 
- « F3 fermé » exige désormais la barre d’objets retrouvée : en mode F1 (HUD masqué), en spectateur ou barre recouverte, F3 est non établi et l’entretien n’agit pas (échec fermé, non qualifié). Un échec isolé de la suite, non reproduit, reste à surveiller.
- `ScreenControl`. Une sortie du processus sans `close()` (ou `with`) tue le moniteur sans relâcher les entrées. Le délai provisoire de stabilisation après `open` reste à mesurer et la confirmation légère par pixels avant `open` reste à qualifier. Aucune commande n’abandonne le `pending` du moteur après une entrée partielle. La preuve de prise et de pose tolère jusqu’à 4 cases non lues autour du stationnement (`MAX_UNREAD_SLOTS`), à mesurer en direct.
- Pile portée : prouvée au stationnement par la quantité ou par une masse d’au moins 12 cellules GUI étrangères ; ce seuil, choisi par conception, a été confirmé en direct sur une torche seule ; d’autres objets restent à qualifier. La pile stationnée touche le cadre haut de la rangée de cases (`PARK_OFFSET`).
- Tests du refus de stationnement : `park_geometry` (centre de la case), `park_menu_identity` (`open_chest`) et les sous-cas DPI, minimisé et dimension de la décision ne sont pas testés isolément.
- `transfer_exact` : une destination sans case vide lue est refusée même si des piles identiques partielles pourraient recevoir la pile ; une arrivée répartie sur plusieurs cases n’est pas prouvée. `screen_adapter.capability_limits` affiche encore « non branchée » hors `ScreenControl`. Le stationnement après le clic sur titre masqué sert aussi au transfert.
- Première lecture à froid plus lente (~0,7 s de construction et d’imports) : réchauffer l’observateur au démarrage de session pour E6.
- Mains dans un coffre ouvert. La case de la barre est relue à partir de la dernière sélection observée en vue de jeu. La main secondaire est reportée de cette même vue. Un échange par la touche de main secondaire sur une case survolée reste invisible. La pose d’un objet dans la case choisie pendant l’ouverture reste à qualifier en direct.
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

- Chaque série d’entrées en jeu reste soumise à l’accord du joueur (N12).
