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

## 2026-12-26 — Gardien actif, essai arrêté à la demande du joueur

- **Agent / modèle :** Claude Code, session directe du joueur, depuis `8b2cb11` (`main`).
- **Objectif de la session :** poursuivre 10.159 sous les tirs d’un gardien.
- **Réalisé :** coups admis jusqu’à 12 points de vie pour un but à gardiens ; balayage coupé par un tir refait ; `leave_water` permis quand la santé est déjà basse.
- **Vérifications :** suite complète : 5207 réussis, 2 ignorés ; `ruff check`, `compileall`, `pip check` réussis. En jeu (vanilla 1.20.6, solo, échelle 4) : [gardien actif non réussi](../execution-ecran.md#10159-monument-d5).
- **Décisions :** seuil de 12 points de vie, par le joueur.
- **Non terminé / blocages :** sortie de l’eau interrompue par un tir ; combat contre un gardien actif jamais atteint.
- **Passation :** monde Nature restauré : reconstruire la plateforme du banc local avant tout essai, sinon le joueur tombe.

## 2026-12-26 — Monument et interruptions en jeu, cinquième série

- **Agent / modèle :** Claude Code, session directe du joueur, depuis `bf81589` (`main`).
- **Objectif de la session :** jouer 10.159 et 10.160, corriger.
- **Réalisé :** `94621c1`, `4fc31c9`, puis les corrections commitées avec cette entrée : fatigue affichée refusée avant la plongée, combat accepté depuis une eau déduite, eau regardée autour de la place, recul de deux cases toléré, retour à la place avant de chercher la cible, passe en surface arrêtée plus tôt pour un seul objet manquant.
- **Vérifications :** suite complète : 5202 réussis, 2 ignorés ; `ruff check`, `compileall`, `pip check` réussis. En jeu (vanilla 1.20.6, solo, échelle 4) : [10.159](../execution-ecran.md#10159-monument-d5) partielle, 10.160 conforme.
- **Décisions :** commits et envois autorisés par le joueur. Nouveau trajet après `no_retreat` essayé puis retiré : le gardien n’était pas vaincu et le joueur perdait de la santé.
- **Non terminé / blocages :** gardien actif non qualifié (il tire dès la berge) ; `not_ashore` intermittent ; report des mesures dans la table des constantes.
- **Passation :** suivre « À faire ensuite » du [chantier en cours](reprise.md#chantier-en-cours--essais-de-leau-en-jeu-suspendu-le-2026-12-24).

## 2026-12-26 — Eau et bateau en jeu, quatrième série, en cours

- **Agent / modèle :** Claude Code, session directe du joueur, depuis `35c9089` (`main`).
- **Objectif de la session :** jouer la série D, corriger, obtenir un résultat fluide.
- **Réalisé :** corrections des troisième et quatrième séries, commitées ensemble. Aujourd’hui : `CaveLimits` mesurées, eau de l’œil retenue à chaque lecture, recherche d’une cible perdue, épave regardée de plus près après un balayage, air prouvé à hauteur de tête avant d’ouvrir un coffre, pas d’exploration sans avance jamais répété, mains vides lues en scène sombre, 23 tailles de pile qualifiées, accès à un coffre par une poche d’air (surface trop proche refusée, retour à l’eau libre la plus proche, recul d’air d’une lecture admis).
- **Vérifications :** suite complète, `ruff check`, `compileall` et `pip check` réussis. En jeu : [résultats](reprise.md#chantier-en-cours--essais-de-leau-en-jeu-suspendu-le-2026-12-24).
- **Décisions :** accord du joueur pour commiter et pousser.
- **Non terminé / blocages :** 10.159, 10.160, un arrêt au fond inexpliqué sur 97 allers vers une poche ; les mesures du 26 ne sont pas encore reportées dans `eau-et-bateaux.md` ni `execution-ecran.md`.
- **Passation :** suivre « À faire ensuite » du [chantier en cours](reprise.md#chantier-en-cours--essais-de-leau-en-jeu-suspendu-le-2026-12-24).

## 2026-12-25 — Eau et bateau en jeu, troisième série, suspendue

- **Agent / modèle :** Claude Code, session directe du joueur, depuis `35c9089` (`main`).
- **Objectif de la session :** jouer les procédures restantes de l’eau, corriger, obtenir un résultat fluide.
- **Réalisé (non commité) :** corrections issues des essais, dans `src/minecraftia/`, `runtime/` et leurs tests : plongée, courant, bulles, chutes, glace, lave et feu, seau, passage sur la lave, pêche (canne reconnue, touche détectée par la disparition du bouchon), choix du bateau, coffre, embarquement à 3 blocs, reprise du bateau à la nage, bateau laissé contourné, passagers.
- **Vérifications :** suite complète : 5160 réussis, 2 ignorés ; `ruff check`, `compileall` et `pip check` réussis. Minecraft 1.20.6 vanilla, solo, échelle 4, monde Nature : [résultats](reprise.md#chantier-en-cours--essais-de-leau-en-jeu-suspendu-le-2026-12-24).
- **Décisions :** `load_rider` refusé sur un radeau (`raft_unproven`), choix technique à confirmer par le joueur.
- **Non terminé / blocages :** mesures reportées en partie seulement dans `eau-et-bateaux.md` et `execution-ecran.md` ; 10.140, 10.141, 10.146 et la série D non jouées. Arrêt demandé par le joueur ; Minecraft fermé, monde Nature restauré et identique à la référence.
- **Passation :** obtenir l’accord de commit, puis suivre « À faire ensuite » du [chantier en cours](reprise.md#chantier-en-cours--essais-de-leau-en-jeu-suspendu-le-2026-12-24).

## 2026-12-24 — Eau et bateau en jeu, deuxième série, suspendue

- **Agent / modèle :** Claude Code, session directe du joueur, depuis `c322ffe` (`main`).
- **Objectif de la session :** reprendre les essais en jeu de l’eau et des bateaux, corriger, obtenir un résultat fluide.
- **Réalisé (`7340921`) :** barre du bateau (élan de rotation, dérive de côté, arrivée après l’arrêt, petit dépassement admis) ; relecture d’une trame illisible ou incohérente ; case d’air prouvée par un regard rasant ; doute d’une diagonale signalé ; regard sur l’eau visé à sa surface ; reprise du bateau tout juste quitté sans ligne d’entité. Tests dans `tests/test_water_measured.py` et les fichiers voisins.
- **Vérifications :** suite complète : 5118 réussis, 2 ignorés ; `ruff check`, `compileall` et `pip check` réussis. Minecraft 1.20.6 vanilla, solo, échelle 4, monde Nature : [résultats](reprise.md#chantier-en-cours--essais-de-leau-en-jeu-suspendu-le-2026-12-24).
- **Après les essais, sans jeu :** `dive_to` accepte l’eau déduite (`dive.py`, `screen_dive.py`) ; essayé en simulation seulement.
- **Décisions :** le joueur autorise à frapper le bateau qu’il vient de quitter sans lire la ligne d’entité ; la plongée dans une eau déduite ; les essais risqués, dans les mondes de qualification seulement.
- **Non terminé / blocages :** `dive_to` à rejouer et `open_boat_chest` refusé en jeu ; `move_to` en bateau pas rejoué depuis la dernière correction de la barre ; procédures B, C et D presque entièrement à jouer. Arrêt demandé par le joueur ; Minecraft fermé, monde Nature restauré et identique à la référence.
- **Passation :** suivre « À faire ensuite » du [chantier en cours](reprise.md#chantier-en-cours--essais-de-leau-en-jeu-suspendu-le-2026-12-24).

## 2026-12-24 — Premiers essais en jeu de l’eau et du bateau, suspendus

- **Agent / modèle :** Claude Code, session directe du joueur, depuis `c322ffe` (`main`).
- **Objectif de la session :** mesurer en jeu ce que « eau et bateaux » laisse à qualifier, corriger, obtenir un résultat fluide.
- **Réalisé (non commité) :** air et armure du HUD lus sur l’eau ; bord d’un vide et marche jusqu’à la berge ; case vide jugée à tort par un regard rasant ou oscillant ; recherche dans l’eau sans aller-retour ; berge d’embarquement retenue ; absence d’entité jamais conclue quand la ligne F3 a pu sortir de l’écran ; pose et embarquement avec cette ligne masquée ; reprise du bateau prouvée par l’objet gagné ; effet d’une action sans entrée (`hold_item` déjà en main) ; calcul de trajet deux fois plus rapide ; regards pendant la nage (`_Scout`) et dérive nulle réemployée. Fichiers : `git diff --stat`.
- **Vérifications :** Minecraft 1.20.6 vanilla, solo, échelle 4, monde Nature : [résultats et mesures](reprise.md#chantier-en-cours--essais-de-leau-en-jeu-suspendu-le-2026-12-24). Traversée de 32 blocs d’eau jamais vue encore en échec avec 120 s ; bateau jamais choisi par `move_to`. `ruff check`, `compileall` et `pip check` réussis ; suite complète, **52 échecs**. Seule la lecture de l’air et de l’armure a de nouveaux tests.
- **Incident :** un script de mesure a laissé le joueur sous l’eau entre deux essais : noyade, dans le monde de qualification seulement. Faute du script, pas du moteur ; script corrigé.
- **Décisions :** aucune. Question posée au joueur : reprendre le bateau tout juste quitté sans lire la ligne d’entité.
- **Non terminé / blocages :** arrêt demandé par le joueur. Minecraft fermé, monde Nature restauré et identique à la référence.
- **Passation :** suivre « À faire ensuite » du [chantier en cours](reprise.md#chantier-en-cours--essais-de-leau-en-jeu-suspendu-le-2026-12-24).

## 2026-12-24 — Correction des 39 constats de ruff

- **Agent / modèle :** Claude Code, session directe du joueur, depuis `0a06e6d` (`main`).
- **Objectif de la session :** rendre `ruff check` propre sans changer le comportement.
- **Réalisé :** 24 fichiers de `runtime/`, `src/` et `tests/` : lignes trop longues repliées ou reformulées (commentaires et docstrings), textes de preuve d’`engine.py` recoupés sans changer leur contenu, 2 variables inutilisées retirées (`screen_boat.py`, `screen_sail.py`), 1 parenthèse superflue, 1 ordre d’imports, 1 paramètre de test renommé (B023). Aucun `# noqa`, configuration inchangée.
- **Vérifications :** `ruff check`, `compileall` et `pip check` réussis ; suite complète, 0 échec et 2 ignorés. Arbres syntaxiques comparés avant et après : seules différences, les deux variables, l’ordre d’imports et le paramètre renommé. Aucune action dans Minecraft.
- **Décisions :** `main` poussée sur `origin` avec l’accord du joueur.
- **Non terminé / blocages :** les autres [défauts consignés](reprise.md#défauts-du-code-consignés-non-corrigés) restent à traiter.
- **Passation :** demander l’accord du joueur pour 10.105, 10.148 et 10.149.

## 2026-12-24 — Reprise sans l’orchestrateur : documentation remise en accord avec le code

- **Agent / modèle :** Claude Code, session directe du joueur, sans l’orchestrateur, depuis `9d1a46f`.
- **Objectif de la session :** permettre la reprise du développement dans ce dépôt, documents comparés au code et à l’historique.
- **Réalisé :** nouveau [point de reprise](reprise.md) ; en-tête, statuts, dette et questions d’[etat.md](etat.md) ; [premiers essais proposés](../execution-ecran.md#premiers-essais-proposés-sans-plonger) sans plonger, prérequis de 10.148 précisés ; portée réelle de `max_dive_seconds` ; statuts « simulation seulement » périmés corrigés (README, casser, poser, récolter, ramasser, barre rapide, déplacement, fabrication) ; rayon de zone 64 au lieu de 20 dans le README ; trois liens vers 10.92, dont un dans une ancienne entrée de ce journal (cible seule). Aucun code ni test modifié.
- **Vérifications :** sur `9d1a46f`, Python 3.12.3 : `ruff check` **en échec, 39 constats** ; `compileall` et `pip check` réussis ; `test_screen_gauges.py` et `test_screen_vitals.py`, 53 tests et 98 sous-tests réussis ; suite complète, 0 échec et 2 ignorés en 4 min 31 s. Un premier lancement de pytest avait échoué avant tout test, dossier temporaire illisible : [contournement](reprise.md#tests). Aucune action dans Minecraft.
- **Constats sur le code, non corrigés :** SUB-02 et BAT-10 confirmés ; messages « entièrement vu » inexacts ; capacités sans appelant. [Détail](reprise.md#défauts-du-code-consignés-non-corrigés).
- **Décisions :** avec l’accord du joueur, documentation commitée puis `main` avancée jusqu’à ce travail (avance rapide), sans envoi. Trois questions restent ouvertes : ordre des essais, fouille des épaves et monuments par la manageuse, coffres non déclarés d’une épave.
- **Non terminé / blocages :** rien n’est poussé. Aucune constante de l’eau mesurée.
- **Passation :** corriger les constats de ruff, puis demander l’accord du joueur pour 10.105, 10.148 et 10.149.

## 2026-12-24 — Eau et bateaux, tâche D6 : documentation et procédure d’essai, livraison D

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `2bae579`.
- **Objectif de la session** — Mettre la documentation de la livraison D (D1 à D5, D7 à D10) en accord avec le code et écrire sa procédure d’essai en jeu.
- **Réalisé** — [eau-et-bateaux.md](../eau-et-bateaux.md#d6--documentation-de-la-livraison-d) (statut, motifs d’arrêt, constantes, exigences SUB-01 à SUB-06, D6 : accès, risques, constats) ; [procédure D](../execution-ecran.md#10147-livraison-d--cadre-commun-des-essais-en-jeu), 10.147 à 10.160 ; `manager.md`, `README.md`, `etat.md`. Aucun code ni test modifié.
- **Vérifications** — Relecture face au code ; existence des tests cités pour D vérifiée par recherche dans les fichiers. Aucun test lancé par l'exécutant : le service les exécute sur le commit candidat. **Partiel : simulation seulement** ; la procédure n’a pas été jouée.
- **Écarts trouvés et corrigés dans la documentation** — D1, D3, D7 et D8 disaient encore qu’aucun but ne les appelait : faux depuis D4 et D5, qui restent internes. D3 et D7 ne parlaient que d’eau « vue » : l’aller accepte aussi l’eau déduite depuis D10. D8 disait que D7 « pourrait » fournir la retraite : D5 la fournit. D4 disait « contre » un bloc de monument : le code dit à 4 blocs.
- **Constats sur le code, non corrigés** — 1. Des messages parlent encore d’un chemin « entièrement vu » alors que l’eau déduite est acceptée (`breath_trip.DETAILS`, `cave.plan_cave`, textes de preuve d’`engine.py`). 2. Les enchantements lus par `read_effects` ne changent aucune durée. 3. Vision nocturne, grâce du dauphin et résistance au feu sont lues sans qu’aucune décision s’en serve.
- **Décisions** — Aucune sur le produit. Dans la procédure, les lignes de F3 et l’eau déduite passent avant les effets, car tout trajet profond en dépend.
- **Non terminé / blocages** — Toutes les constantes de la livraison D restent à mesurer. Liste des 45 exigences du cahier transmise par le maître et comparée à la table : toutes y ont une ligne, et chaque classe de test citée existe (recherche dans `tests/`). Sans test probant : BAT-10 (seul le refus de la laisse est testé), REG-01, TST-01, DOC-01 et ACC-01. SUB-02 est partielle : enchantements lus, jamais utilisés.
- **Passation** — Demander l’accord du joueur, puis jouer 10.148 et 10.149, sans plonger. Faire trancher par l’opérateur le format des buts `loot_wreck` et `monument`.

## 2026-12-24 — Eau et bateaux, tâche D10 : eau profonde déduite

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `634984c`.
- **Objectif de la session** — Permettre aux trajets immergés (D3, D7, donc D4 et D5) de trouver un chemin : déduire l'eau entre une surface vue et un bloc vu dessous (décision de l'opérateur).
- **Réalisé** — `water_map.py` (`deduced_water`, eau déduite tenue à part, `water_known`), `cave.py`, `breath_trip.py`, `bubbles.py`, `monument.py`, `wreck.py`, les deux buts et leurs exécutants. Règle, appelants et limites : [eau-et-bateaux.md](../eau-et-bateaux.md#d10--eau-profonde-déduite).
- **Tests** — `test_deep_water.py` et le simulateur `deep_sim.py`, nouveaux : cartes apprises par des regards simulés. Aucun attendu existant changé.
- **Vérifications** — Non lancées par l'exécutant, qui n'a pas d'outil d'exécution : le service les exécute sur le commit candidat. Aucun retrait effectif des gardes n'a été exécuté. Simulation seulement, aucun essai en jeu.
- **Décisions** — L'eau qui coule et l'eau touchée par le côté ne permettent aucune déduction ; une case à la hauteur de la surface non plus. Sans demande explicite, l'eau déduite est refusée.
- **Correction après le candidat `b5e4af86`** (3 échecs, tous de `test_deep_water.py`) :
  - *Attendu faux* — Retour par les cases parcourues : le joueur était sous une surface **vue**, où remonter est permis. Le cas est placé sous un plafond ; seules des cases déduites non parcourues y mènent à l'air, ce que le test vérifie, et `None` reste attendu. Code inchangé.
  - *Défaut de raccord* — L'élan de l'entrée porte le joueur une colonne plus loin : surface jamais regardée (D5, `no_air_here`), ou place juste sous lui (D4, `already_there`). Les buts regardent aussi cette surface de la rive, et ramènent le joueur à la case d'entrée s'il ne peut pas partir. D7 et le simulateur sont inchangés.
  - *Manque* — `off_path` et `damage` écartent aussi des cases déduites : un même piège n'est plus rejoué. L'écart se fait après le retour, qui peut dépendre de ces cases. Deux tests ajoutés.
  - *Trouvé en déroulant D5* — Yeux dans une eau seulement déduite, le cassage était jugé comme à terre : fatigue inconnue admise, durée apprise mêlée à celles du sec. `ScreenControl._slowness` compte cette eau pendant une étape de trajet immergé seulement ; les gardes y sont plus strictes.
- **Non terminé / blocages** — L'hypothèse reste à qualifier en jeu.
- **Passation** — En jeu, relever d'abord si les lignes de fluide et de bloc visés s'affichent ensemble, puis comparer les cases déduites à ce qui se lit tête sous l'eau.

## 2026-12-24 — Eau et bateaux, tâche D5 : monuments sous-marins

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `e10b0de`.
- **Objectif de la session** — Approcher un monument, combattre les gardiens, casser les blocs demandés et ressortir, en assemblant D1, D7, D8 et D9 (SUB-06, SUB-02).
- **Réalisé** — `monument.py` (décisions), `monument_run.py` (but), `runtime/screen_monument.py` (`raid_monument`, interne), nouveaux. Raccords : `engine.py`, `screen_goals.py`, `screen_control.py`, dont `press_bound`, borne d'appui propre à une étape immergée. `goals.py`, `sub_missions.py`, `breath_trip.py`, `screen_breath_trip.py` et `immersed_combat.py` inchangés. Règles et format proposé : [eau-et-bateaux.md](../eau-et-bateaux.md#d5--monuments-sous-marins).
- **Tests** — `test_monument.py`, `test_screen_monument.py` et le simulateur `monument_sim.py`, nouveaux. Aucun attendu existant changé.
- **Vérifications** — Non lancées par l'exécutant : le service les exécute sur le commit candidat. Aucun retrait effectif des gardes n'a été exécuté. Simulation seulement, aucun essai en jeu ; les menus y sont remplacés par leur effet.
- **Décisions** — Un combat met toujours fin au trajet ; le but en refait un, 6 au plus. Une direction illisible autour de la place interdit de casser. Un seul objet tenu, outil et arme.
- **Non terminé / blocages** — Le but reste hors du catalogue : **l'opérateur doit accepter son format**. Aucune capacité n'apprend une eau profonde : le chemin doit déjà être dans la carte.
- **Passation** — Avant d'offrir le but, décider comment la carte apprend l'eau d'un monument. En jeu, mesurer d'abord l'immobilité d'un joueur posé sous l'eau, dont dépend tout cassage.

## 2026-12-24 — Eau et bateaux, tâche D4 : épaves et ruines

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `e10b0de`.
- **Objectif de la session** — Chercher une épave ou une ruine, prendre un objet dans ses coffres autorisés et ressortir (SUB-05).
- **Réalisé** — `wreck.py` (décisions pures), `wreck_run.py` (but `loot_wreck`), `runtime/screen_wreck.py` (capacité interne `loot_submerged`), nouveaux. Raccords dans `engine.py`, `screen_control.py`, `goals.py` et `screen_goals.py`. `sub_missions.py`, `mcp.py`, `breath_trip.py`, `cave.py` et `immersed_combat.py` inchangés. Règles : [eau-et-bateaux.md](../eau-et-bateaux.md#d4--épaves-et-ruines).
- **Tests** — `test_wreck.py` et `test_screen_wreck.py`, nouveaux. Aucun attendu existant changé.
- **Correction après le candidat `eef1ffc2`** (14 échecs, tous de `test_screen_wreck.py`, `aim_timeout`) — Défaut du code, présent dès la première version de `AimAt`, sans lien avec la preuve finale ni les imports corrigés ensuite. `AimAt` exige un joueur posé au fond, mais héritait la tenue de hauteur de `cave.Guide`. Celle-ci ajoute l'élan (vitesse × 0,2 s) à la hauteur : un joueur qui coule à 0,5 bloc/s est jugé sous sa case à 5 cm du fond, donc relancé par le saut, sans fin. `AimAt` ne presse plus rien en hauteur ; l'attente d'une seconde qui précédait, sans effet pour la même raison, est retirée. Ni délai, ni tolérance, ni attendu changé. Test ajouté : `AimTests`. `cave.py` inchangé : sa tenue de hauteur convient à un trajet.
- **Vérifications** — Non lancées par l'exécutant, qui n'a pas d'outil d'exécution, tests déroulés à la main : le service les exécute sur le commit candidat. Aucun retrait effectif des gardes n'a été exécuté. Simulation seulement, aucun essai en jeu.
- **Décisions** — Permission des coffres inchangée : un coffre non déclaré est signalé, sans visite. Le but est refusé à la manageuse, JSON et MCP. Après un clic sans preuve, l'attente du clic est levée une fois le menu quitté, sinon la sortie de l'eau serait refusée ; le clic n'est pas renvoyé et l'inventaire relu tranche.
- **Non terminé / blocages** — Aucune lecture connue n'apprend l'eau sous la surface : en jeu, un trajet immergé peut finir en `chest_unreachable` faute de cases vues. Le format du but et la permission des coffres trouvés attendent l'opérateur.
- **Passation** — En jeu, relever d'abord ce que montre la ligne de fluide de F3 tête sous l'eau : tout trajet de D3, D7 et D4 en dépend.
- **Fusion avec D5** — Conflits de `engine.py`, `screen_control.py` et des documents résolus en gardant les deux ajouts, sans changement de comportement voulu.

## 2026-12-24 — Eau et bateaux, tâche D9 : distance sous potion, durée restante moins 10 s

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `1d203b3`.
- **Objectif de la session** — Appliquer PR2 au trajet de D7 : sous respiration aquatique prouvée, seule la durée restante moins 10 s borne le trajet.
- **Réalisé** — `breath_trip.py` : `time_refusal` sans l'air ordinaire, motifs `too_far` et `stay_too_blind` retirés, recherche dirigée et bornée (`find_way`, motif `search_bounded`). `screen_breath_trip.py` : champ `airless_over_ordinary`, maintiens renouvelés sur une longue ligne droite, second détour plus long si le retour connu se ferme. Texte de preuve de `swim_breathing` dans `engine.py`. Règles : [eau-et-bateaux.md](../eau-et-bateaux.md#d7--trajet-immergé-sous-respiration-aquatique-prouvée).
- **Attendus de tests changés** — Quatre tests de D7, [listés avec leur motif](../eau-et-bateaux.md#attendus-de-d7-changés-par-d9). Aucune tolérance élargie.
- **Vérifications** — Non lancées par l'exécutant : le service les exécute sur le commit candidat. Aucun retrait effectif des gardes n'a été exécuté. Simulation seulement, aucun essai en jeu.
- **Décisions** — De l'opérateur : l'air ordinaire ne borne plus la distance ni une étape sans relecture. **Risque accepté : effet perdu d'un coup au loin = noyade possible.**
- **Non terminé / blocages** — Durée réelle de la recherche et des lectures sur un long chemin non mesurée. Marge du retour fixe, quelle que soit la distance.
- **Passation** — D4 et D5 : une étape menu ouvert est admise si l'effet la couvre ; lire `airless_over_ordinary`. En jeu, mesurer d'abord la vitesse sous l'eau, dont dépend tout le retour.

## 2026-12-24 — Eau et bateaux, tâche D7 : trajet immergé sous respiration aquatique prouvée

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `031ef6b`.
- **Objectif de la session** — Capacité interne commune à D4 et D5 : aller sous un plafond à une case vue, y mener des étapes bornées et revenir, tant que l'effet est prouvé (SUB-01, SUB-04).
- **Réalisé** — `breath_trip.py` (décisions pures), `runtime/screen_breath_trip.py` (`swim_breathing`, interne) ; raccords dans `engine.py` et `screen_control.py`. Tests : `test_breath_trip.py`, `test_screen_breath_trip.py`. Aucun test existant modifié ; `cave.py`, `screen_cave.py`, `effects.py` et `screen_effects.py` inchangés. Règles : [eau-et-bateaux.md](../eau-et-bateaux.md#d7--trajet-immergé-sous-respiration-aquatique-prouvée).
- **Vérifications** — Non lancées par l'exécutant, tests déroulés à la main : le service les exécute sur le commit candidat. Aucun retrait effectif des gardes n'a été exécuté. Simulation seulement, aucun essai en jeu.
- **Décisions** — L'air ordinaire est `water.max_dive_seconds`. Il borne la distance (7 blocs en ligne droite avec 8 s) et la durée d'une étape qui ne relit pas l'effet. Une étape qui dépasse son annonce met fin au trajet.
- **Non terminé / blocages** — Aucun but n'appelle encore `swim_breathing`. Sous l'effet, l'air de la surface de départ ne peut pas être prouvé par l'air lu. Toutes les bornes sont à qualifier.
- **Passation** — D4 et D5 : une étape menu ouvert compte sur l'air ordinaire, 2,6 s au plus à trois blocs avec 8 s. À mesurer d'abord en jeu : la vitesse sous l'eau et l'air affiché sous l'effet.

## 2026-12-24 — Eau et bateaux, tâche D8 : combat tête sous l’eau et fatigue de minage

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `031ef6b`.
- **Objectif de la session** — Combattre sans remonter, dans la limite d'air (SUB-03) ; reconnaître la fatigue de minage et refuser ou arrêter un cassage trop lent (SUB-06).
- **Réalisé** — `immersed_combat.py`, `entity_band.py`, `slow_break.py`, `runtime/screen_immersed.py`, nouveaux. Paramètre interne `immersed` de `fight_entity` (`engine.py`), offre de l'appelant et durée de `break_block` (`screen_control.py`), icône néfaste (`effects.py`, `screen_effects.py`). `screen_water_combat.py` ne change que pour être réemployé. Règles : [eau-et-bateaux.md](../eau-et-bateaux.md#d8--combat-tête-sous-leau-fatigue-de-minage).
- **Tests** — `test_screen_immersed.py` et `test_slow_break.py`, nouveaux. Aucun attendu existant changé.
- **Vérifications** — Non lancées par l'exécutant : le service les exécute sur le commit candidat. Aucun retrait effectif des gardes n'a été exécuté. Simulation seulement, aucun essai en jeu.
- **Décisions** — Fatigue inconnue : refus tête sous l'eau, borne ordinaire ailleurs. Niveau de fatigue non lu : le pire est supposé. Toute fin du combat immergé, victoire comprise, est suivie du repli. L'arme est celle déjà tenue.
- **Non terminé / blocages** — `break_block` ne surveille pas l'air ; `pillar_down` et le cassage de glace ne lisent pas la fatigue.
- **Passation** — L'appelant (D5) doit donner sa dernière preuve d'air par `offer_immersed`, et la retraite de D7 quand la colonne est couverte. En jeu, vérifier d'abord la place de l'icône de fatigue.

## 2026-12-24 — Eau et bateaux, tâche C10 : embarquement refusé et bateau posé sans autre trajet

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `fa5323c`.
- **Objectif de la session** — Corriger les constats 1 à 3 de C7 dans `travel_run.py`.
- **Réalisé** — Après `interactive_target` ou `target_doubtful`, le second embarquement se fait d'une autre place connue, sinon le bateau est abandonné aussitôt (`Crossing._launch`, `_give_boat_up` ; `BoatPlan.closed` dans `travel.py`). Sans autre trajet, le but reprend le bateau qu'il a posé avant de s'arrêter (`Crossing._salvage`), motif d'origine gardé. Règles : [eau-et-bateaux.md](../eau-et-bateaux.md#embarquement-refusé-pendant-un-trajet).
- **Tests** — `test_travel_refused_boat.py`, nouveau. Dans `test_travel_boat.py`, la méthode `ends` passe dans une classe commune ; aucun attendu changé.
- **Vérifications** — Non lancées par l'exécutant, tests déroulés à la main : le service les exécute sur le commit candidat. Aucun retrait effectif des gardes n'a été exécuté. Simulation seulement, aucun essai en jeu.
- **Décisions** — `target_unread` : un seul nouvel essai, sur place, car une lecture peut manquer une fois. Joueur en feu à l'arrêt : le bateau est signalé, pas repris. Un bateau hors de portée n'est pas suivi à la nage quand le but s'arrête.
- **Non terminé / blocages** — Une pose refusée pour le bloc visé est encore retentée de la même place. `MAX_BOARD_MOVES` est à qualifier.
- **Passation** — En jeu, voir en 10.137 si une colonne voisine suffit à ne plus viser le bloc gênant.

## 2026-12-24 — Eau et bateaux, tâche C7 : documentation et procédure d’essai, livraison C

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `69beeae`.
- **Objectif de la session** — Mettre la documentation de la livraison C (C1 à C6, B5, C8, C9) en accord avec le code et écrire sa procédure d’essai en jeu.
- **Réalisé** — [eau-et-bateaux.md](../eau-et-bateaux.md#c7--documentation-de-la-livraison-c) (statut, motifs, constantes, exigences, C7) ; [procédure C](../execution-ecran.md#10130-livraison-c--cadre-commun-des-essais-en-jeu), 10.130 à 10.146, dont les essais de A et B modifiés ; `manager.md` et `README.md` (buts `bucket` et `fish`, bateau fabriqué) ; `etat.md`. Dans le code, seule la docstring de tête de `fish_run.py` est corrigée. Aucun test modifié.
- **Vérifications** — Relecture face au code. Suite non lancée par l'exécutant : le service l'exécute sur le commit candidat. **Partiel : simulation seulement** ; la procédure n’a pas été jouée.
- **Écarts trouvés et corrigés dans la documentation** — C4 disait que rien n’appelait `open_boat_chest` et qu’un trajet laissait toujours un bateau à coffre : faux depuis C6. A6, 10.115, README et manager.md gardaient l’ancien seuil ou l’ancienne règle du bateau « déjà porté ».
- **Constats sur le code, non corrigés** — 1. Un embarquement refusé en trajet est borné à deux essais, mais aucun test de trajet n’emploie `interactive_target`, `target_doubtful` ni `target_unread`. 2. Le second essai se fait de la même place, donc échoue en général de même. 3. Sans autre trajet que le bateau, le but s’arrête avant de reprendre le bateau posé ; il est signalé, sans test. 4. D’après les durées supposées du seau, le courant atteint le joueur (1,25 s) avant ou pendant la reprise de l’eau.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Toutes les constantes de la livraison C restent à mesurer.
- **Passation** — Demander l’accord du joueur ; après les sections exigées de A et de B, jouer 10.131, qui décide de l’utilité du bateau et de sa fabrication, puis 10.136 avant tout usage du seau près d’une lave.

## 2026-12-24 — Eau et bateaux, tâche C9 : bloc interactif non reconnu en visant avec un bateau

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `7a774c1`.
- **Objectif de la session** — Corriger le défaut signalé par C8 : `boat_sight` laissait passer un bloc interactif que la lecture complète ne nomme pas (tonneau, coffre piégé, porte).
- **Réalisé** — Défaut confirmé à la pose et au coffre. L'embarquement et la descente d'un animal à la laisse ne regardaient pas le bloc visé du tout. Les quatre clics nomment maintenant ce bloc avec `aimed_block`, une fois, juste avant la dernière lecture complète (`runtime/screen_boat.py`, `screen_boat_chest.py`, `screen_boat_rider.py`). Règles et liste des clics : [eau-et-bateaux.md](../eau-et-bateaux.md#a5--ce-qui-est-livré).
- **Tests** — Le montage de `test_screen_boat.py` rend le type vide de la vraie lecture ; il donnait à tort l'identifiant complet. `Pace` gagne 0,6 s pour un bateau porté (`NAMED_BLOCK_SECONDS`) : un seul attendu change, la durée avec fabrication de `test_travel_workshop.py` (59,4 à 60,0 s, même tolérance). Aucun monde de test changé.
- **Vérifications** — Non lancées par l'exécutant : le service les exécute sur le commit candidat. Aucun retrait effectif des gardes n'a été exécuté. Simulation seulement, aucun essai en jeu.
- **Décisions** — Les plantes d'eau (varech, herbe marine) sont permises : F3 les désigne à travers l'eau visée. Tout autre bloc non plein est refusé (`target_doubtful`).
- **Non terminé / blocages** — F3 désigne un bloc jusqu'à 20 blocs : un bloc interactif hors de portée du clic fait aussi refuser.
- **Passation** — En jeu, mesurer `NAMED_BLOCK_SECONDS` et relever les blocs désignés derrière un bateau à quai.

## 2026-12-24 — Eau et bateaux, tâche C6 : bateau fabriqué en trajet, bateau à coffre repris

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `ccbcf8b`.
- **Objectif de la session** — Fabriquer un bateau quand il ferait gagner du temps (BAT-11), reprendre un bateau à coffre lu vide (BAT-08), compter les regards de C5 dans le choix du moyen (BUT-02).
- **Réalisé** — `boat_build.py` (décision, but `craft` mené pendant le trajet) ; raccordements dans `travel.py` (`Pace`, `walk_to`), `travel_run.py`, `move_run.py`, `screen_goals.py`. Tests : `test_travel_workshop.py`, deux ajouts dans `test_travel_boat.py`. Règles : [eau-et-bateaux.md](../eau-et-bateaux.md#c6--bateau-fabriqué-pendant-un-trajet-bateau-à-coffre-repris).
- **Attendus de tests changés** — Le lac de `test_travel_boat.py` passe de 28 à 34 cases : avec les regards de C5, la nage l'emporte désormais à 28. Seules les places suivent, là et dans `test_screen_boat_chest.py` et `test_screen_boat_rider.py`.
- **Vérifications** — Non lancées par l'exécutant, tests déroulés à la main : le service les exécute sur le commit candidat. Simulation seulement, aucun essai en jeu.
- **Premier candidat repris** — `fb7e6c63` : 4 663 tests réussis, 2 échecs. Le lac élargi a révélé un défaut de B3 : un joueur assis qui brûle pouvait dépasser la berge la plus proche pour une autre du côté du but, car l'estimation du calcul visait le but. Corrigé dans `Crossing._sail`, avec un test de six places. Second échec : l'arrivée d'un test de C6 était à 65 colonnes de l'établi, hors du rayon de recherche ; elle est rapprochée d'une case.
- **Décisions** — Seul `move_to` fabrique un bateau, une fois au plus par but. Un effet incertain arrête le but. Un bateau à coffre n'est pas suivi à la nage.
- **Non terminé / blocages** — Le trajet n'ouvre pas l'inventaire : seuls les matériaux déjà lus comptent.
- **Passation** — À mesurer d'abord en jeu : la durée d'un regard sur le bateau (`SURVEY_LOOK_SECONDS`). Elle décide du seuil entre nage et bateau.

## 2026-12-23 — Lave et eaux difficiles, tâche B5 : priorité rendue après un nouveau contact

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `ccbcf8b`.
- **Objectif de la session** — Corriger un défaut de B2 relevé pendant C2 : après une réaction au feu sans issue, un nouveau contact ne rendait pas sa priorité à `escape_fire` tant que les cartes n'avaient rien appris (LAV-03).
- **Réalisé** — Défaut confirmé dans `fire_alert` : seule la taille des cartes était comparée. `screen_fire.py` retient maintenant les colonnes essayées et les sorties lues (`GivenUp`, `watch_fire`, `_gives_way`, `_note_end`) ; `screen_control.py` y passe ses lectures (`observe`, `proof_after`, `observe_parked`). Tests : `NewContactTests` dans `test_screen_fire.py`, un ajout dans `test_lava_engine.py` et un dans `test_bucket_trip.py`. Aucun test existant modifié. Règles : [eau-et-bateaux.md](../eau-et-bateaux.md#b2--lave-marge-et-réaction-durgence).
- **Vérifications** — Non lancées par l'exécutant, tests déroulés à la main : le service les exécute sur le commit candidat. Aucun retrait effectif des gardes n'a été exécuté. Simulation seulement, aucun essai en jeu.
- **Premier candidat repris** — `14b80dcd` : tests verts (service), audit en refus. La lecture qui suit une ouverture ne passait pas par `watch_fire` : une sortie de la lave vue à ce moment était oubliée. `ScreenControl.observe` n'a plus qu'un point de sortie ; `observe_parked` y passe aussi.
- **Décisions** — « Ailleurs » est une autre colonne `(x, z)`, celle d'où les trajets sont cherchés. Trois priorités rendues au plus par de nouveaux contacts, cartes inchangées et joueur toujours en feu.
- **Non terminé / blocages** — Au-delà de cette borne, un contact vraiment nouveau ne rend plus la priorité avant que les cartes changent ou que le feu s'éteigne.
- **Passation** — Voir en jeu si le courant d'une lave qui coule change souvent la colonne du joueur : `FIRE_RENEWALS` est à qualifier.

## 2026-12-23 — Eau et bateaux, tâche C8 : bloc ordinaire pris pour une visée non lue

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `ccbcf8b`.
- **Objectif de la session** — Vérifier puis corriger le refus du seau devant un bloc ordinaire, et chercher la même confusion dans les autres capacités de l'eau.
- **Réalisé** — Défaut confirmé : `F3Format.block_type` rend `None`, valide, pour tout bloc qui n'est ni coffre, ni établi, ni four, ni lit, et `bucket_sight` le disait non lu. Seau à terre et seau en trajet étaient donc toujours refusés (`target_unread`) devant de la pierre. L'identifiant vient maintenant de la lecture réduite de D1, partagée (`aimed_block`, `runtime/screen_tracker.py`) ; potions inchangées. Règles : [eau-et-bateaux.md](../eau-et-bateaux.md#c1--seaux).
- **Tests** — Le montage de `test_screen_bucket.py` rend désormais le type vide de la vraie lecture ; il donnait à tort l'identifiant complet. Une entrée de test est changée pour cette raison, aucun attendu.
- **Vérifications** — Non lancées par l'exécutant : le service les exécute sur le commit candidat. Simulation seulement, aucun essai en jeu.
- **Revue de `target_type`** — Pêche, combat, réaction au feu, passagers et navigation ne s'en servent pas. Bateau (`boat_sight`) et coffre de bateau : un bloc ordinaire y est bien permis, mais un bloc interactif hors stations (tonneau, coffre piégé, porte) n'y est **pas** reconnu.
- **Non terminé / blocages** — Ce défaut de `boat_sight` est signalé et non corrigé : fichiers de C6. Le montage de `test_screen_boat.py` rend lui aussi un type que la vraie lecture ne donne pas.
- **Passation** — Corriger `boat_sight` avec `aimed_block`. En jeu, mesurer la durée ajoutée avant l'appui par la lecture réduite et son étalonnage.

## 2026-12-23 — Eau et bateaux, tâche C2 : seau en trajet

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `ebaff50`.
- **Objectif de la session** — Éteindre un joueur en feu et neutraliser la lave avec un seau d'eau, puis reprendre l'eau (SEA-02, LAV-02).
- **Réalisé** — `bucket_trip.py` (décisions et enchaînement). Raccordement de `travel_run.py`, `bucket.py`, `engine.py` (paramètre interne `underfoot`), `screen_bucket.py`, `screen_fire.py`, `screen_goals.py`. Corrigé dans `bucket_run.py` : un joueur qui prend feu pendant le but `bucket` réagit, puis reprend sans refaire un clic parti. Tests : `test_bucket_trip.py`. Aucun test existant modifié. Règles : [eau-et-bateaux.md](../eau-et-bateaux.md#c2--seau-en-trajet).
- **Vérifications** — Non lancées par l'exécutant, tests déroulés à la main : le service les exécute sur le commit candidat. Simulation seulement, aucun essai en jeu.
- **Premier candidat repris** — `bcbf83c1` : tests verts (service), audit en refus. L'exception du seau à `fire_first` était trop large ; elle est resserrée (`douse_allowed`) et raccordée par `fire_douses` dans `screen_fire.py`, `screen_control.py` et `engine.py`.
- **Décisions** — Eau versée entre le joueur et la lave, à trois cases, ou à ses pieds loin de toute pente. Pas de maintien accroupi pendant le versement : de mémoire, il n'arrête pas le courant.
- **Non terminé / blocages** — Toutes les constantes sont à qualifier. Une eau hors de portée est laissée et signalée, aucun trajet ne remonte le courant.
- **Passation** — À mesurer d'abord en jeu : le délai entre le versement et l'arrivée du courant sur un joueur à trois cases.

## 2026-12-24 — Eau et bateaux, tâche D3 : grottes noyées

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `f55497b`.
- **Objectif de la session** — Progresser sous l'eau d'une poche d'air à la suivante en gardant le chemin de retour et l'air qu'il demande (SUB-04).
- **Réalisé** — `cave.py` (décisions pures), `runtime/screen_cave.py` (`swim_to_pocket`, interne) ; raccordements dans `engine.py` et `screen_control.py` ; `swim.surface_level` distingue deux surfaces superposées. Tests : `test_cave.py`, `test_screen_cave.py`, simulateur `cave_sim.py`. Aucun test existant modifié. Règles : [eau-et-bateaux.md](../eau-et-bateaux.md#d3--grottes-noyées).
- **Vérifications** — Non lancées par l'exécutant, tests déroulés à la main : le service les exécute sur le commit candidat. Simulation seulement, aucun essai en jeu.
- **Premier candidat repris** — `bca537a4` : 2 échecs, défaut du code. L'examen de la poche oubliait l'air lu avant lui et manquait une hausse déjà finie ; le compte de l'immersion ne repartait jamais dans la poche. La hausse se juge maintenant depuis le dernier air lu sous l'eau.
- **Deuxième candidat repris** — `8985ba27`, audit : une lecture complète plus longue que sa réserve, ou un effet perdu pendant elle, n'était pas traité. Elle est maintenant mesurée, admise seulement si l'effet la couvre avec le retour, et jugée après relecture de l'air et de l'effet. Elle ne peut pas être interrompue.
- **Troisième candidat repris** — `7675c2f0`, audit : une lecture qui ne s'interrompt pas n'a pas sa place sous un plafond. Elle est retirée : sous respiration aquatique, aucune poche n'est prouvée. L'étalonnage du suiveur de F3, sur trame entière, est aussi écarté du départ au retour.
- **Quatrième candidat repris** — `cf132635`, audit : sous respiration aquatique, le joueur partait pour revenir toujours. Décision de l'opérateur : refuser le départ (`breathing_active`), sur l'icône seule. L'effet n'allonge plus aucune durée ici.
- **Cinquième candidat repris** — `a37441e4`, audit : icônes illisibles, le départ restait admis. Effet inconnu vaut maintenant effet actif (`breathing_unknown`), et une poche n'est prouvée qu'après une baisse de l'air lue sous l'eau dans le même passage.
- **Sixième candidat repris** — `d64b7936`, relecture du maître : un air resté plein 2,2 s pouvait encore prouver une poche après un passage très court. `AirProof` distingue maintenant la surface de départ et la poche visée.
- **Fusion avec la branche commune** — Le candidat `b53b432c`, accepté par l'audit complet, a été réuni avec la tête commune `98c9d151`. Conflits seulement dans `docs/eau-et-bateaux.md` et `docs/pilotage/journal.md`, où les deux textes ont été gardés ; `cave.py` et `screen_cave.py` inchangés. La base du diff est donc passée de `f55497b6` à `98c9d151`.
- **Décisions** — Une poche se prouve par l'air lu, pas par la position. Sous respiration aquatique, aucun départ (opérateur). `swim_under_ice` et `leave_ice` ne conviennent pas et restent sans appelant.
- **Non terminé / blocages** — Aucun but n'appelle encore `swim_to_pocket`. Toutes les bornes sont à qualifier.
- **Passation** — À mesurer d'abord en jeu : la vitesse sous l'eau, le délai de remontée des bulles dans une poche, la tenue de hauteur dans une galerie de deux blocs.

## 2026-12-23 — Lave et eaux difficiles, tâche B4 : documentation et procédure d’essai, livraison B

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `1e50b6b`.
- **Objectif de la session** — Mettre la documentation de la livraison B (B1 à B3) en accord avec le code et écrire sa procédure d’essai en jeu.
- **Réalisé** — [eau-et-bateaux.md](../eau-et-bateaux.md) (statut, raccordements B1 et B2, motifs, constantes, exigences DIF et LAV) ; [procédure B](../execution-ecran.md#10118-livraison-b--cadre-commun-des-essais-en-jeu), 10.118 à 10.129 ; `deplacement.md`, `manager.md`, `README.md`, `etat.md`. Aucun code ni test modifié.
- **Vérifications** — Relecture face au code. Suite non lancée par l'exécutant : le service l'exécute sur le commit candidat. Partiel : simulation seulement ; la procédure n’a pas été jouée.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Toutes les constantes de la livraison B restent à mesurer. Aucun site de glace, de bulles, de chute, de courant ou de lave n’est relevé dans le monde naturel : ils sont à construire.
- **Passation** — Demander l’accord du joueur ; jouer d’abord la procédure A (10.105 à 10.110), puis 10.119 (lecture seule).

## 2026-12-23 — Eau et bateaux, tâche D2 : combat dans l'eau

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `1e50b6b`.
- **Objectif de la session** — Étendre `fight_entity` au joueur immergé, la respiration passant avant le combat (SUB-03).
- **Réalisé** — `water_combat.py` (décisions pures), `runtime/screen_water_combat.py` (exécution) ; raccordement dans `engine.py` et `screen_control.py`. Tests : `test_water_combat.py`, `test_screen_water_combat.py`, simulateur `water_fight_sim.py`. Aucun test existant modifié. Règles : [eau-et-bateaux.md](../eau-et-bateaux.md#d2--combat-dans-leau).
- **Vérifications** — Non lancées par l'exécutant, tests déroulés à la main : le service les exécute sur le commit candidat. Simulation seulement, aucun essai en jeu.
- **Décisions** — Trident d'un noyé et rayon d'un gardien : un coup reçu d'une cible non montrée fait fuir vers une berge connue, jamais de poursuite. Dans l'eau, seules les créatures hostiles vanilla connues sont frappées. Avant un combat à terre, des bulles manquantes sans terre ferme prouvée donnent le refus `breathe_first`.
- **Non terminé / blocages** — Aucun but n'appelle encore ce combat. Toutes les bornes sont à qualifier.
- **Passation** — À mesurer d'abord en jeu : la portée de « Targeted Entity » dans l'eau et la durée d'une lecture complète en flottant.

## 2026-12-23 — Eau et bateaux, tâche C5 : passagers du bateau

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `1e50b6b`.
- **Objectif de la session** — Faire monter un animal, le transporter, le faire descendre, sans jamais le frapper (BAT-09).
- **Réalisé** — `boat_rider.py`, `runtime/screen_boat_rider.py` (`load_rider`, `check_rider`, `unload_rider`, internes) ; gardes dans `ScreenSailer.recover` et `ScreenBoater.board` ; `sail.py` et `boat.py` (passager de la session, accostage plus serré) ; `Crossing._recover` ; raccordements dans `engine.py`, `screen_control.py`, `screen_goals.py`. Tests : `test_screen_boat_rider` ; `boat_sim` gagne les créatures. Aucun test existant modifié. Règles : [eau-et-bateaux.md](../eau-et-bateaux.md#c5--passagers).
- **Vérifications** — Non lancées par l'exécutant, tests relus à la main : le service les exécute sur le commit candidat. Simulation seulement, aucun essai en jeu.
- **Décisions** — La présence à bord n'est pas prouvable pendant la navigation : elle est dite `unverified` et relue à terre. La descente exige une laisse ; sans elle, refus motivé. `recover_boat` vise maintenant le dessus de la coque et examine la place du passager avant le premier coup.
- **Non terminé / blocages** — Aucun but ne fait encore monter un animal, ni ne l'attire vers le bateau.
- **Passation** — À mesurer d'abord en jeu : ce que F3 désigne en visant un animal assis dans un bateau, puis l'effet de la laisse sur lui.

## 2026-12-23 — Eau et bateaux, tâche D1 : effets, potions, équipement aquatique

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `1e50b6b`.
- **Objectif de la session** — Lire à l'écran les effets utiles et leur durée, boire une potion possédée si besoin, tenir compte des enchantements lus, porter la limite de plongée à la durée de l'effet (SUB-01, SUB-02).
- **Réalisé** — `effects.py`, `potions.py`, `runtime/screen_effects.py`, `runtime/screen_potion.py` ; raccordements dans `dive.py`, `air_watch.py`, `runtime/screen_dive.py`, `engine.py`, `screen_control.py`. `screen_vitals.py` inchangé. Tests : `test_effects.py`, `test_dive_breath.py`, `test_screen_potion.py`, images `effect_fixtures.py`. Aucun test existant modifié. Règles : [eau-et-bateaux.md](../eau-et-bateaux.md#d1--effets-et-potions).
- **Vérifications** — Non lancées par l'exécutant, tests déroulés à la main : le service les exécute sur le commit candidat. Simulation seulement, aucun essai en jeu.
- **Premier candidat repris** — `1bbeb216` avait échoué : aucun lecteur de durée. Il est écrit ici.
- **Deuxième candidat repris** — `6697d7d6` : 13 échecs. Défaut réel de la garde, pas du montage : `target_type` vaut `None` pour tout bloc qui n'est pas une station, et la garde le disait interactif. Viser de la pierre aurait donc toujours interdit de boire. L'identifiant vient maintenant de la lecture réduite.
- **Décisions** — Une capacité `read_effects` s'ajoute à `drink_potion`, pour les effets que le joueur a déjà. L'effet ne réduit jamais la durée ordinaire de plongée. Profondeur inchangée : six blocs.
- **Non terminé / blocages** — Aucun but n'appelle encore ces capacités. Toutes les constantes sont à qualifier.
- **Passation** — À mesurer d'abord en jeu : couleur de la durée dans l'inventaire et lisibilité des icônes sous F3.

## 2026-12-23 — Tâche C3 : pêche, sous-mission `fish` (simulation)

- **Livré** : but `fish {quantity, item?, seconds?}`, capacité interne `fish_once` (`fishing.py`, `fish_run.py`, `runtime/screen_fishing.py`), raccordements. Détail : [eau et bateaux, C3](../eau-et-bateaux.md#c3--pêche).
- **Vérifications** : tests simulés écrits (`test_fishing.py`, `test_fish_goal.py`), déroulés à la main par l'exécutant, non lancés par lui.
- **Non qualifié** : rien dans Minecraft ; cadence de la bande du bouchon, couleur et mouvement du bouchon, barre de durabilité.
- **Hors liste de la consigne** : `sub_missions.py` (aiguillage du but délégué), accepté.
- **Corrections avant audit** : visée de l'eau par le but, regard relevé après le lancer, issues non réussies rendues `failed`, `line_in_water` relu après interruption, tests du trajet complet (`test_fish_engine.py`).
- **En jeu, à mesurer en premier** : cadence de la bande du bouchon et durée des relectures.

## 2026-12-23 — Eau et bateaux, tâche A7 : documentation et procédure d’essai, livraison A

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `4d46979`.
- **Objectif de la session** — Mettre la documentation de la livraison A en accord avec le code et écrire la procédure d’essai en jeu.
- **Réalisé** — [eau-et-bateaux.md](../eau-et-bateaux.md) (statut, conception commune, motifs, constantes, exigences, limites d’A5) ; [procédure A](../execution-ecran.md#10104-livraison-a--cadre-commun-des-essais-en-jeu), 10.104 à 10.117 ; `manager.md`, `README.md` (`move_to`, `water`) ; `deplacement.md` (DE1 remplace QD7 pour l’eau) ; `etat.md`. Aucun code ni test modifié.
- **Vérifications** — Relecture face au code. Suite non lancée par l'exécutant : le service l'exécute sur le commit candidat. Partiel : simulation seulement ; la procédure n’a pas été jouée.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Toutes les constantes de la livraison A restent à mesurer. La procédure de la livraison B reste à écrire.
- **Passation** — Demander l’accord du joueur, puis jouer 10.105 (ligne « Targeted Fluid » depuis la berge).

## 2026-12-23 — Eau et bateaux, tâche C4 : coffre du bateau, radeau, laisse

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `4d46979`.
- **Objectif de la session** — Ouvrir le coffre d'un bateau, y prendre et déposer, ne jamais casser un bateau dont le coffre n'est pas prouvé vide ; laisse selon la version (BAT-08, BAT-10).
- **Réalisé** — `boat_chest.py`, `runtime/screen_boat_chest.py` ; garde dans `ScreenSailer.recover` ; raccordements dans `engine.py`, `screen_control.py`, `screen_goals.py`, `boat.py`. `travel_run.py` inchangé. Tests : `test_screen_boat_chest` ; `boat_sim` gagne le coffre, son menu et l'œil abaissé d'un joueur accroupi. Aucun test existant modifié. Règles : [eau-et-bateaux.md](../eau-et-bateaux.md#c4--coffre-radeau-laisse).
- **Vérifications** — Non lancées par l'exécutant, tests déroulés à la main : le service les exécute sur le commit candidat. Simulation seulement, aucun essai en jeu.
- **Décisions** — Un coffre posé et jamais ouvert n'est pas prouvé vide : un trajet en bateau à coffre le laisse et le signale. Laisse non offerte, tirer un bateau n'est pas écrit : aucune donnée du client connue du dépôt ne la permet.
- **Non terminé / blocages** — Aucun but n'ouvre encore le coffre d'un bateau.
- **Passation** — À mesurer d'abord en jeu : clic accroupi sur un bateau à coffre, puis place du curseur à l'ouverture du menu.

## 2026-12-23 — Eau et bateaux, tâche C1 : seaux, but `bucket`

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `4d46979`.
- **Objectif de la session** — Remplir ou vider un seau d'eau ou de lave à une case donnée, avec preuve (SEA-01).
- **Réalisé** — `bucket.py` (décisions pures), `bucket_run.py` (but), `runtime/screen_bucket.py` (exécution). Raccordement de `goals.py`, `mcp.py`, `engine.py`, `screen_control.py`, `screen_goals.py` et `sub_missions.py` (nécessaire à `delegate`). Tests : `test_screen_bucket.py`, `test_bucket_goal.py`, simulateur `bucket_sim.py`. Aucun test existant modifié. Règles : [eau-et-bateaux.md](../eau-et-bateaux.md#c1--seaux).
- **Vérifications** — Non lancées par l'exécutant, tests déroulés à la main : le service les exécute sur le commit candidat. Simulation seulement, aucun essai en jeu.
- **Premier candidat repris** — `0790e0d6` : tests verts (service), mais écrit avant la décision du joueur ; il refusait les lacs et les rivières. Les tests de ce refus, propres à C1, sont remplacés.
- **Décisions** — Joueur, 2026-12-23 : « le seau relu plein suffit quand l'eau se renouvelle ». Vaut pour l'eau prise entre deux sources voisines vues ; un bassin, la lave et le vidage gardent les deux preuves. Un effet incertain que les lectures éclairent est clos en `failed`, jamais laissé en attente.
- **Non terminé / blocages** — Toutes les constantes sont à qualifier. Usage du seau dans les trajets : C2.
- **Défaut relevé** — `sub_missions.goal_performer` ne transmet pas le champ `boat` au but (A6) : corrigé par B3, pas ici.
- **Passation** — À mesurer d'abord en jeu : l'identifiant affiché pour une source et une eau qui coule, le délai de renouvellement, la portée réelle d'une lave versée.

## 2026-12-23 — Lave et eaux difficiles, tâche B3 : raccordement aux trajets, passage de blocs

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `4d46979`.
- **Objectif de la session** — Raccorder B1 et B2 aux trajets (A4) et au bateau (A6) ; franchir la lave par détour ou par un passage de blocs.
- **Réalisé** — Nouveaux `lava_bridge.py` et `footing.py`. Marge complète dans `travel.py`, `swim.py`, `sail.py`, `boat.py`, `rapids.py`, `dive.py`, `bubbles.py`, `water_map.py`, rejugée par `screen_control.py`. Réaction au feu appelée par `goals.py`, `travel_run.py`, `place_plan.py`, `harvest_run.py`. Glace dans `route.py` et `runtime/screen_walk.py`. `walk_segment` gagne le paramètre interne facultatif `edge`. Tests : `test_lava_travel`, `test_hard_travel`, `test_lava_engine`. Aucun test existant modifié. Règles : [eau-et-bateaux.md](../eau-et-bateaux.md#b3--lave-glace-et-eaux-difficiles-dans-les-trajets).
- **Défaut corrigé au passage** — `sub_missions.goal_performer` ne transmettait pas le compte rendu `boat` au but : dans une sous-mission, le trajet en bateau ignorait l'issue de ses pas. `boat` et `fire` sont transmis ; `test_travel_delegate` l'éprouve par un but confié avec `delegate`.
- **Premier candidat refusé** — `b8a6a602` : 1 échec, 4309 réussis. Témoin du test des colonnes qui aspirent : le trajet sortait par la rive ouest pour faire le tour à pied, estimé aussi rapide que la nage. Le calcul est juste, le scénario ne l'était pas : les trois autres rives sont maintenant hors des limites du trajet, attendus inchangés. Tests ajoutés aussi pour la marge en bateau et pour `ride_bubbles`.
- **Pose accroupie** — Après `c19bec6d` (tests verts) : chaque pose du passage tient `key.sneak` pendant l'impulsion, par le chemin des appuis interactifs. Mode « basculer » ou non lu : passage refusé avant de s'engager. Tests non lancés par l'exécutant.
- **Vérifications** — Non lancées par l'exécutant, tests déroulés à la main : le service les exécute sur le commit candidat. Simulation seulement, aucun essai en jeu.
- **Décisions** — À bord, `fire_first` ne retient jamais `sail_segment` ni `leave_boat` ; `escape_fire` y est refusée ; `recover_boat` attend la réaction. L'eau sous la coque n'éteint rien. Le passage de blocs est la seule exception à la marge, et seulement sans détour connu.
- **Non terminé / blocages** — Aucun regard n'est dirigé vers les cases qu'un passage exige lues. Aucun trajet sous la glace.
- **Passation** — À mesurer d'abord en jeu : débord d'un joueur accroupi au bord, visée de la face d'appui depuis ce bord, distance d'arrêt sur la glace.

## 2026-12-23 — Eau et bateaux, tâche A6 : navigation, reprise du bateau, choix nage ou bateau

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `3f7afe8`.
- **Objectif de la session** — `sail_segment`, `recover_boat`, relecture après interruption, bateau dans le calcul de trajet.
- **Réalisé** — `sail.py`, `runtime/screen_sail.py` ; bateau dans `travel.py` et `travel_run.py` ; raccordements dans `engine.py`, `screen_control.py`, `screen_goals.py`, `screen_boat.py`, `boat.py`, `move_run.py`. Tests : `test_screen_sail`, `test_travel_boat` ; `boat_sim` gagne les coups, la casse et l'objet ramassé. Règles : [eau-et-bateaux.md](../eau-et-bateaux.md#a6--ce-qui-est-livré).
- **Vérifications** — Non lancées par l'exécutant, tests déroulés à la main : le service les exécute sur le commit candidat. Simulation seulement, aucun essai en jeu.
- **Décisions** — La preuve de la reprise se lit dans la barre rapide, sans ouvrir l'inventaire. Le bateau ne navigue que sur de l'eau entièrement vue.
- **Non terminé / blocages** — Toutes les constantes de `SailLimits` et les durées du bateau de `Pace` sont supposées.
- **Passation** — À mesurer en premier en jeu : élan, vitesse de rotation, portée d'un coup, nombre de coups pour casser un bateau.

## 2026-12-23 — Eau et bateaux, tâche A8 : sortie sur une colonne voisine de la berge visée

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `6ebebfb`.
- **Objectif de la session** — Corriger `leave_water` (défaut d'A2) : joueur monté à côté de la berge visée, jamais reconnu à terre, avance tenue jusqu'à 3 s puis sauts jusqu'à la fin du temps accordé.
- **Réalisé** — `swim.py` : `off_water`, `ground_hazard`, `rests`, `ExitMonitor.stray`. `runtime/screen_swim.py` : avance relâchée à la première lecture hors de l'eau sur une autre colonne, sol jugé par `locate` (`_ground`), relecture sans touche avant tout nouveau saut (`_settled`). `travel_run.py` : motifs `lava_near`, `bank_hazard`, `bank_unproven`. Tests ajoutés : `test_screen_swim.AsideTests` (dont la reproduction du défaut) et un test du moteur, `test_swim.StrayTests`, deux tests dans `test_move_to_goal.py`. Aucun test existant modifié. Règles : [eau-et-bateaux.md](../eau-et-bateaux.md#a2--ce-qui-est-livré).
- **Vérifications** — Non lancées par l'exécutant, tests déroulés à la main : le service les exécute sur le commit candidat. Partiel : simulation seulement, aucun essai en jeu.
- **Décisions** — Posé et immobile sur un sol non prouvé sec : arrêt `bank_unproven`, `in_water` à `null`, sans nouveau saut, car le joueur repose au-dessus de la surface connue ; l'appelant rebalaie. Position illisible ou joueur qui bouge : protection contre la noyade inchangée.
- **Non terminé / blocages** — Un joueur posé sur le rebord, centre encore au-dessus de l'eau vue, reste compté dans l'eau.
- **Passation** — À observer en jeu : glissade le long d'une berge murée et délai réel entre la montée et le relâchement.

## 2026-12-23 — Eau et bateaux, tâche A4 : `move_to` et trajets à la nage

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `efede68`.
- **Objectif de la session** — But `move_to` et calcul de trajet marche et nage commun aux buts (BUT-01, BUT-03, BUT-04, BUT-05, BUT-07).
- **Réalisé** — `travel.py` (choix pur), `travel_run.py` (pas dans l'eau, mise au sec), `move_run.py` (but), `route.py` découpé sans changer `next_move`. Raccordement de `goals.py`, `collect_run.py`, `tree_run.py`, `harvest_run.py`, `place_plan.py`, `sub_missions.py`, `screen_goals.py`, `mcp.py`. `scan_area` lit aussi l'eau de cases choisies (`water`). Remontée après une erreur imprévue en nage. Tests `test_travel.py`, `test_move_to_goal.py`, `test_travel_goals.py`, `test_travel_engine.py`, simulateur `travel_sim.py`. Gardes et tests : [eau-et-bateaux.md](../eau-et-bateaux.md#a4--ce-qui-est-livré).
- **Test existant modifié** — `test_screen_swim.InterruptionTests`, un seul : l'erreur imprévue y interdisait toute touche ensuite. Motif : « une erreur imprévue en nage (ni urgence ni focus) est suivie d'une remontée, comme dans screen_dive.py ». La partie sur le focus perdu est inchangée.
- **Vérifications** — Non lancées par l'exécutant, tests déroulés à la main : le service les exécute sur le commit candidat. Partiel : simulation seulement, aucun essai en jeu.
- **Premier candidat corrigé** — `e61f091` : tests verts, trois corrections demandées. (1) Berge inconnue cherchée aussi à la nage : observation depuis la surface (`look_afloat`), demi-tour tant que le temps du retour et 15 s de marge restent. (2) Berge au seul doute de la case des pieds admise comme sortie à essayer (`swim.exit_banks`, `leave_water` avec `to`), jamais comme retour. (3) Mise au sec éprouvée de bout en bout sur `DiveWorld` (`test_travel_dive.py`), état lu dans le monde simulé. Conséquences sur les tests : dans `test_screen_swim.LeaveTests`, deux tests d'`exit_failed` ferment maintenant les autres berges par un bloc connu, car effacer une preuve ne ferme plus une berge ; attendus inchangés. Dans les tests d'A4, `test_a_doubtful_far_bank…`, la berge fermée de `BlockedTests` et `SearchTests` suivent la même règle. Tests non lancés par l'exécutant.
- **Deuxième candidat refusé** — `b33d8b6` : 4 échecs, 3975 réussis, 28 ignorés. (1) Import `STONE` manquant dans un test. (2, 3) Défaut du code : une case d'eau douteuse coûtait 0,53 s et une case vue 0,78 s ; le trajet quittait l'eau vue, les huit regards passaient d'une rangée à l'autre et le joueur ne quittait jamais la rive. Même prix maintenant, plus 0,02 s de doute. (4) Défaut du code : le trajet comptait sur une marche que la session n'exécute pas ; `can_walk` l'exclut. `in_water` : le sol sous le joueur est visé avec les cases douteuses, `false` une fois prouvé sec. Regards d'un nageur : trois essais par case avant de l'écarter. Un attendu renforcé : lac sans observation offerte, `in_water` à `false` au lieu de `null`. Tests non lancés par l'exécutant.
- **Audit sans constat** — `cc15125` : tests verts, relecture du maître sans défaut, audit rendu en refus sans citer aucun défaut, l'auditeur ayant saturé son contexte avec le diff entier. Un nouvel audit exige un nouveau commit : celui-ci ne change aucun code. Il complète la table des gardes d'A4 avec le nom exact de chaque test, et ajoute sept tests pour des gardes qui n'en avaient pas : santé sous le seuil et tête sous l'eau pendant `look_afloat`, bornes de `Crossing` (traversées, regards depuis la terre et depuis l'eau, recherche d'une eau non vue, tranches et durée d'une annulation). S'y ajoute un huitième, nage non offerte. Tests non lancés par l'exécutant.
- **Décisions** — Un dégât dans l'eau est rendu `hazard` ; une lecture perdue garde `observation_unavailable`. Mise au sec de 60 s au moins, même après la fin du temps du but. `place_blocks` s'approche d'une cible hors de portée, seulement si les fluides sont lus.
- **Non terminé / blocages** — A5 à A7. Durées de trajet, bornes et distances de visée à qualifier. Une berge en herbe dont la ligne de fluide sort de l'écran n'est jamais confirmée : elle est essayée, si une berge de retour reste accessible.
- **Passation** — À mesurer d'abord en jeu : la ligne de fluide en visant une berge en herbe, puis la durée réelle d'une entrée, d'un tronçon et d'une sortie.

## 2026-12-23 — Eau et bateaux, tâche A5 : bateau, pose, embarquement, débarquement

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `efede68`.
- **Objectif de la session** — Capacités internes `place_boat`, `board_boat`, `leave_boat` (BAT-01, BAT-02, BAT-03, BAT-05), en corrigeant les défauts d'audit du premier lot.
- **Réalisé** — `boat.py` (décisions pures), `runtime/screen_boat.py` (exécution), ajouts courts dans `engine.py` et `screen_control.py` ; simulateur `tests/boat_sim.py`, tests `test_boat.py` et `test_screen_boat.py`. Le premier lot était absent de l'espace de travail : tout est réécrit d'après les défauts décrits, sans l'avoir lu. Gardes et tests : [eau-et-bateaux.md](../eau-et-bateaux.md#a5--ce-qui-est-livré).
- **Vérifications** — Non lancées par l'exécutant, tests déroulés à la main : le service les exécute sur le commit candidat. Simulation seulement, aucun essai en jeu.
- **Décisions** — Embarquement réservé au bateau posé et prouvé par la session. Pose sans aucune des deux preuves : échec connu ; une seule : incertain. Débarquement refusé si la descente ne mène pas sur la berge. Encore assis ou debout sur le bateau : jamais un succès.
- **Audit de `344475c` sans constat** — Tests verts. L'audit a rendu « fail » sans aucun constat, faute d'avoir tout lu (indiqué par le chef de projet). Un nouvel audit demande un nouveau commit : c'est la raison du suivant, qui corrige aussi ce qui suit.
- **Correction** — Après `key.sneak`, un joueur prouvé ni assis ni posé pouvait couler en attendant la réconciliation. Il est maintenant remonté une fois, de façon bornée, sauf arrêt d'urgence, focus perdu ou envoi en échec ; l'issue n'est jamais un succès. Une chute depuis le bateau est suivie jusqu'au bout du délai. « Encore assis » exige une hauteur stable. `seconds` couvre toute la demande, au lieu d'être rendu entier à `leave_water`. Tests ajoutés pour les gardes qui n'en avaient pas ; table garde par garde. Tests non lancés par l'exécutant.
- **Candidat `620cdaf` refusé** — 2 échecs, 3985 réussis, 28 ignorés (sortie du service) : `unseen_on_path` après deux essais au lieu de `exit_missed` après trois, dans les deux tests de durée. Cause déduite du calcul, non rejouée : le mur du scénario ne couvrait qu'une case (z 100 à 101). Le nageur, revenu de z = 101,6, glisse contre la berge jusqu'à z ≈ 100,8 au premier essai ; au second, il vise en biais, dépasse z = 99,7, sort de l'ombre du mur et monte sur la colonne voisine. De là, la ligne de retour traverse des cases sèches. Scénario corrigé : bassin entièrement ceint ; attendu `exit_missed` gardé, trois essais et position dans le bassin vérifiés. Aucun code d'A5 changé.
- **Défaut relevé dans A2, non corrigé** — `leave_water` ne reconnaît pas un joueur monté sur la colonne voisine de la berge visée : il avance à terre jusqu'à la fin de l'essai et `in_water` reste vrai. À traiter dans `swim.py` et `screen_swim.py`.
- **Non terminé / blocages** — Navigation, accostage et récupération : A6. Toutes les constantes sont à qualifier.
- **Passation** — À mesurer d'abord en jeu : hauteur lue une fois assis (bateau et radeau), entité affichée par F3, place de descente selon le regard.
- **Fusion avec A4** — Conflits de texte dans `engine.py` et la documentation : les deux côtés gardés. Deux effets d'A4 sur A5, sans conflit signalé : le nageur remonte maintenant lui-même après une erreur imprévue, donc `leave_boat` n'ajoute plus une seconde remontée ; `leave_water` essaie aussi les berges au seul doute des pieds, donc les deux tests de durée ferment les autres berges par un bloc connu, attendus inchangés. Un test ajouté : remontée du nageur coupée par un arrêt ou un focus perdu. Tests non lancés par l'exécutant.

## 2026-12-23 — Eaux difficiles, tâche B1 : courant, chutes, bulles et glace

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `efede68`.
- **Objectif de la session** — Capacités internes de DIF-01, DIF-02 et DIF-03, sans raccordement aux trajets.
- **Réalisé** — `rapids.py`, `bubbles.py`, `ice.py` (décisions pures), `runtime/screen_rapids.py` (six capacités, sur `ScreenDiver`), ajouts `RAPIDS_*` dans `engine.py` et `screen_control.py`. Tests `test_rapids.py`, `test_screen_rapids.py`, simulateur `rapids_sim.py`. Détail : [section B1](../eau-et-bateaux.md#b1--rapides-chutes-bulles-et-glace).
- **Vérifications** — Non lancées par l'exécutant : le service exécute la suite sur le commit candidat. Simulation seulement, aucun essai en jeu.
- **Premier candidat refusé** — `94c03da` : 2 échecs, 3949 réussis, 28 ignorés. Cause unique : `ScreenControl.effect_proven` ne connaissait pas les étiquettes de B1 et jugeait la demande comme un lot de clics, à la preuve comme à la réconciliation. Corrigé par une preuve propre (`rapids_proven`), avec un contrôle de plus quand de la glace a été attaquée ; ces capacités-là ne gardent plus la référence d'inventaire.
- **Décisions** — S'engager sous la glace en comptant la casser exige la permission, une durée de cassage apprise avec l'objet tenu, et que le tout tienne dans `water.max_dive_seconds`. Durée inconnue : refus.
- **Non terminé / blocages** — Aucune constante mesurée ; aucun but ne les appelle.
- **Passation** — À mesurer d'abord en jeu : cassage de la glace sous l'eau, poussée des bulles et d'une eau qui tombe.

## 2026-12-23 — Lave, tâche B2 : marge et réaction d'urgence

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `efede68`.
- **Objectif de la session** — Marge commune autour de la lave (LAV-01), sortie et extinction d'un joueur en feu ou dans la lave (LAV-03).
- **Réalisé** — `lava.py`, `runtime/screen_fire.py`, `near_lava` étendue, capacité interne `escape_fire` et priorité `fire_first` dans `engine.py` et `screen_control.py` ; `lava_sim.py`, `test_lava.py`, `test_screen_fire.py`. Gardes et tests : [eau-et-bateaux.md](../eau-et-bateaux.md#gardes-et-tests-de-b2).
- **Premier candidat refusé** — `9eecd20` : tests verts, audit en refus. Sans sol hors marge, le joueur restait dans la lave. Corrigé : sol connu de la marge en dernier recours, motif `margin_ground`. Corrigés aussi : cas où `fire_first` ou un effet en attente retenait la respiration ou figeait la session.
- **Vérifications** — Non lancées par l'exécutant sur la correction, tests déroulés à la main. Simulation seulement, aucun essai en jeu.
- **Décisions** — Dans l'eau, respirer passe avant l'extinction. Un effet laissé par la fuite se clôt en `failed`, effet `unknown`, jamais réussi ; un effet d'inventaire reste en attente.
- **Non terminé / blocages** — Aucun but n'appelle encore `escape_fire`. Constantes à qualifier.
- **Passation** — B3 : `margin_refusal` dans les trajets, appel d'`escape_fire` sur `fire_first`.
- **Fusion avec A4, A5 et A8** — Conflits de texte : tous les blocs gardés. Un effet sans conflit signalé : la marge, plus large, refuse la berge visée dans un scénario de `test_screen_swim.AsideTests` (lave en diagonale). La lave y est placée plus loin : berge visée admise, colonne voisine dans la marge, attendus inchangés. Tests non lancés par l'exécutant.
- **Fusion avec B1** — Tous les blocs gardés. `leave_pull`, `leave_ice` et `ride_bubbles` ramènent à l'air : `fire_first` ne les retient pas non plus. Un test ajouté, non lancé par l'exécutant.

## 2026-12-23 — Eau et bateaux, tâche A3 : plongée et air sous l'eau

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `9e6e3ff`.
- **Objectif de la session** — Capacité interne `dive_to` et règle de l'air douteux (EAU-05, EAU-06, EAU-07).
- **Réalisé** — `dive.py` et `air_watch.py` (décisions pures), `runtime/screen_dive.py` (exécution, sur `ScreenSwimmer`), raccordement de `engine.py`, `screen_control.py`, `screen_swim.py` et `mc.py` (clé `water`) ; `ClientProfile.sneak_toggle` lu dans `options.txt`. `screen_vitals.py` inchangé. Tests `test_dive.py`, `test_air_watch.py`, `test_screen_dive.py`, simulateur `dive_sim.py`. Gardes et tests : [eau-et-bateaux.md](../eau-et-bateaux.md#a3--ce-qui-est-livré).
- **Vérifications** — Non lancées par l'exécutant, tests déroulés à la main : le service les exécute sur le commit candidat. Partiel : simulation seulement, aucun essai en jeu.
- **Décisions** — Plongée verticale : la remontée connue est la colonne d'eau au-dessus de la case. Sous l'eau, une seule lecture sans position ou sans air fait remonter. Une erreur imprévue pendant la descente est suivie d'une remontée ; l'arrêt d'urgence et le focus perdu, jamais. Refus si « S'accroupir » bascule ou si ce réglage n'est pas lu.
- **Premier candidat refusé** — `526b94e` : tests verts, audit en refus, la durée totale n'était pas garantie. Corrigé : temps de retour calculé terme à terme (réserve de 2,05 s au lieu de 1,5 s fixée), commun au plan et à la surveillance ; échéance absolue, dépassement rendu `dive_overrun` et jamais `dived`, remontée jamais abrégée ; touche de descente encore lue tenue : essais gardés pendant 4 s au lieu de 0,5 s. Profondeur admise ramenée de 6 à 5 blocs avec 8 s, de 8 à 6 avec 10 s. Tests non lancés par l'exécutant.
- **Deuxième candidat refusé** — `e033abd` : 6 échecs, 3911 réussis, 28 ignorés (sortie de l'opérateur, deux passages identiques). Deux erreurs de test, aucun code changé. Un test visait encore la borne `reserve`, devenue un calcul : il couvre maintenant toutes les bornes de `DiveLimits` et celles de la nage qui entrent dans le temps de retour. La remontée « au dernier moment » n'y était pas : case atteinte à 4,08 s avec 3,74 s à garder, soit 7,82 s sur 8. Descente simulée ralentie de 0,95 à 0,85 bloc/s, attendu `dive_timeout` gardé.
- **Non terminé / blocages** — A4 à A7. Toutes les constantes de plongée sont à qualifier.
- **Passation** — À mesurer d'abord en jeu : vitesses de descente et de remontée, lecture de F3 et des bulles sous l'eau, Maj encore lue tenue juste après son relâchement.

## 2026-12-23 — Échec intermittent de la suite sur un candidat d'A2, cause non trouvée

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, sur `80a6a84`.
- **Objectif de la session** — Chercher pourquoi la suite a échoué une fois, puis réussi.
- **Constat** — `80a6a84` : 1 refus du service (code 1), puis 6 passages verts lancés par l'opérateur avec la même commande (3848 réussis, 28 ignorés). Le nom du test en échec est perdu.
- **Réalisé** — Relecture de `test_swim.py`, `test_screen_swim.py`, `water_sim.py` et du code qu'ils traversent : horloge réelle, ordre des ensembles, arrondis, état partagé. **Aucune source de variation trouvée dans les tests d'A2 ; cause inconnue.** Aucun code ni test modifié.
- **Hypothèse, non prouvée** — Des tests antérieurs à A2 utilisent l'horloge réelle (`RealClock` : `test_engine_stations.py`, `test_block_break_engine.py`, `test_pillar.py`) face à des délais réels, dont 0,25 s entre la capture et un clic de menu (`InputLimits.menu_max_age`) et 0,35 s de réutilisation d'une lecture (`engine.REUSE_AGE`). Un processus de test suspendu plus longtemps par la charge pourrait y échouer.
- **Vérifications** — Rien n'a été exécuté par l'exécutant. Aucun essai en jeu.
- **Décisions** — Aucun test ignoré ni relancé, aucune tolérance élargie.
- **Non terminé / blocages** — Intermittence ouverte. `ee2cec9`, premier refus d'A2, avait lui aussi perdu le nom de son test : rien ne permet de dire si les deux refus sont liés.
- **Passation** — Conserver la sortie de pytest à chaque refus (au moins `-ra` et la fin du journal). Au prochain échec, partir du nom du test.

## 2026-12-23 — Eau et bateaux, tâche A2 : nage, entrée, sortie et courant

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `e2f6dd4`.
- **Objectif de la session** — Capacités internes `swim_segment`, `enter_water`, `leave_water`, surveillées et prouvées.
- **Réalisé** — `swim.py` (décisions pures), `runtime/screen_swim.py` (exécution), raccordement de `engine.py` et `screen_control.py`, carte des fluides alimentée par `_scan_fluid` (`fluid_hits` inchangé) ; simulateur `tests/water_sim.py`, tests `test_swim.py` et `test_screen_swim.py`. Gardes et tests : [eau-et-bateaux.md](../eau-et-bateaux.md#gardes-et-tests).
- **Vérifications** — Non lancées par l'exécutant : le service les exécute sur le commit candidat. Simulation seulement, aucun essai en jeu.
- **Décisions** — Une issue connue mais non réussie est `failed`, avec le champ `swim`. Après `exit_failed`, tête tenue hors de l'eau pendant tout le temps accordé par l'appelant (`seconds`), renouvelable par `stay_afloat`. Les berges un bloc plus hautes restent admises, à qualifier, après toutes celles au ras de l'eau.
- **Premier candidat refusé** — `ee2cec9` : suite en échec, sortie non transmise. Corrigés par lecture : dérive du nageur simulé plus faible qu'annoncée ; saut tenu trop longtemps à la sortie, qui faisait rebondir au-delà de la berge.
- **Non terminé / blocages** — A3 à A7. Toutes les constantes de nage sont à qualifier ; santé et air peuvent être masqués par F3 à grande échelle, la nage est alors refusée ou arrêtée.
- **Passation** — À mesurer d'abord en jeu : vitesse, remontée, hauteur de berge franchie, lecture de l'air sous F3. A4 appellera ces capacités et devra enchaîner sans laisser le joueur couler.

## 2026-12-23 — Eau et bateaux, tâche A1 : carte de l'eau, berges et réglage

- **Agent / modèle** — Claude Code, exécutant de l'Orchestrateur IA, depuis `73819e9`.
- **Objectif de la session** — Conception de la livraison A et module pur de carte des fluides et des berges.
- **Réalisé** — [eau-et-bateaux.md](../eau-et-bateaux.md), `water_map.py`, `water_config.py`, clé facultative `water` (`state.py`), tests `test_water_map.py` et `test_water_config.py`. Aucun trajet modifié, aucune entrée nouvelle.
- **Vérifications** — Non lancées par l'exécutant : le service les exécute sur le commit candidat. Aucun essai en jeu.
- **Décisions** — Une berge de retour n'est admise que sans aucun doute ; une déduction du rayon n'efface jamais un fluide lu.
- **Non terminé / blocages** — A2 à A7. L'affichage de `minecraft:empty` et la ligne de fluide sous les étiquettes de l'herbe restent à mesurer en jeu.
- **Passation** — A2 : alimenter la carte depuis `_scan_fluid`, sans changer `fluid_hits`.

## 2026-12-20 — Moins de déplacements autour des arbres à branches

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`ac71d2a`), accord du joueur (« Réduire les déplacements »).
- **Objectif de la session** — Réduire les marches, plus gros poste du cerisier joué (10,3 s sur 30,1 s).
- **Réalisé** — Cerisier simulé redessiné d'après l'arbre joué. Ramassage qui tient compte du chemin déjà parcouru (`loot.py`), sol inégal balayé avant d'y marcher (`relief.py`, `collect_run.py`), places mieux choisies et deux causes de bûches laissées corrigées (`tree_run.py`, `harvest.py`).
- **Vérifications** — Simulation seulement : 528 arbres, déplacements 3 799 → 3 260, autant de bûches ; détail dans [monde-recolter.md](../monde-recolter.md#arbres-naturels-et-pentes). Les nouveaux tests échouent sur l'ancien code. ruff propre, pytest 7233 tests (0 échec, 2 ignorés), compileall OK, pip check OK.
- **Décisions** — `WORTH` laissé à 0,15 : chercher moins ferait perdre des bûches.
- **Non terminé / blocages** — Rien de gagné avant la dernière coupe. La simulation ne reproduit pas les 5 marches du cerisier joué (2 avant comme après) : gain non prouvé sur cet arbre, à mesurer en jeu.
- **Passation** — Avec l'accord du joueur : rejouer un cerisier sur la copie du monde de qualification.

## 2026-12-19 — Jungle et cerisier joués en jeu, ramassage confirmé

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`339859c`), accord du joueur (« Lancer l'essai »).
- **Objectif de la session** — Mesurer en jeu le ramassage corrigé, sur deux espèces jamais jouées.
- **Réalisé** — Jungle 26,5 s (9 / 9), cerisier 30,1 s (10 / 10), aucune bûche laissée. Cerisier : barre rapide illisible, inventaire ouvert, aucune recherche ; ramassage en 3,9 s. Aucun code modifié.
- **Vérifications** — Minecraft 1.20.6 vanilla, solo, plat, un essai par espèce : [monde-recolter.md](../monde-recolter.md#arbres-naturels-et-pentes). Suite automatisée non relancée (documentation seule).
- **Décisions** — Aucune.
- **Non terminé / blocages** — La jungle n'éprouve pas la correction (bûches déjà lisibles). Géants, chêne des marais et acacia en pente non joués ; serveurs non essayés.
- **Passation** — Monde de qualification restauré (identique), Minecraft fermé. Piste de vitesse du cerisier : les déplacements (10,3 s sur 30,1 s).

## 2026-12-19 — Ramassage : plus de recherche inutile à la première bûche d'une espèce

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`1447bfa`), accord du joueur (« Accélérer le ramassage »).
- **Objectif de la session** — Réduire les 12 à 26 s de ramassage de trois arbres.
- **Réalisé** — Cause corrigée par rapport à l'entrée précédente : les bûches n'étaient pas à l'écart, elles étaient déjà ramassées mais illisibles dans la barre rapide (dessin jamais appris). `collect_run._unveil` ouvre l'inventaire une fois avant toute marche ; la recherche éventuelle part du compte exact.
- **Vérifications** — Simulation seulement : détail dans [monde-recolter.md](../monde-recolter.md#arbres-naturels-et-pentes) ; ruff propre, pytest 7222 tests (0 échec, 2 ignorés), compileall OK, pip check OK.
- **Décisions** — Si des bûches manquent vraiment, l'inventaire est lu deux fois (avant la recherche, puis à la fin) pour une espèce jamais vue ; une seule fois sinon.
- **Non terminé / blocages** — Gain à mesurer en jeu avec une espèce dont le dessin n'est pas encore appris (jungle, cerisier).
- **Passation** — Avec l'accord du joueur : jouer jungle et cerisier sur la copie du monde de qualification.

## 2026-12-19 — Arbres naturels et pentes : essais en jeu terminés

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`30b9ef9`), accord du joueur (« Abandonner et reprendre »).
- **Objectif de la session** — Finir les essais interrompus : bouleau, autres espèces, pentes.
- **Réalisé** — Requête en attente abandonnée sur ordre du joueur. Seize essais : quinze arbres annoncés réussis, dont un sapin avec une bûche laissée sans être signalée, et un départ refusé sans aucune entrée. Corrigé : la case au-dessus d'une bûche coupée n'est plus écartée par une feuille à plus de deux pas (`foliage.rules_out`, `tree_run._ruled_out`).
- **Vérifications** — Minecraft 1.20.6 vanilla, solo : tableau dans [monde-recolter.md](../monde-recolter.md#arbres-naturels-et-pentes) ; six sapins complets après la correction. Simulation : 11 bûches laissées sur 11 984, comme avant ; ruff propre, pytest 7208 tests (0 échec, 2 ignorés), compileall OK, pip check OK.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Cause du sapin probable, non prouvée : aucun sapin de 8 bûches n'est retombé et la simulation ne reproduit pas le cas. Départ refusé une fois (main illisible), non étudié. Géants, jungle, cerisier, chêne des marais et acacia en pente non joués en jeu ; serveurs non essayés.
- **Passation** — Monde de qualification restauré (identique), Minecraft fermé. Piste de vitesse : le ramassage des bûches roulées sous le feuillage.

## 2026-12-19 — Arbres naturels : premiers essais en jeu (en cours)

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`704d3cd`), accord du joueur (« Lancer l'essai »).
- **Objectif de la session** — Jouer les arbres générés par le jeu dans la copie du monde de qualification.
- **Réalisé** — Chêne réussi (12,9 s). Deux bouleaux arrêtés par une ligne de F3 illisible : halo du soleil dans la première colonne, corrigé (`screen_f3._plan_row`).
- **Vérifications** — Minecraft 1.20.6 vanilla, solo : détail dans [monde-recolter.md](../monde-recolter.md#arbres-naturels-et-pentes). Simulation : ruff propre, pytest 7207 tests (0 échec, 2 ignorés), compileall OK, pip check OK.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Une requête incertaine reste en attente : la réconciliation depuis une autre session est refusée, seul le joueur peut l'abandonner. Grand chêne, sapin, acacia, chêne noir et pentes non joués. Monde de qualification à restaurer.
- **Passation** — Après l'abandon par le joueur : rejouer le bouleau, puis la suite. Réconcilier dans la session même avant de modifier la scène.

## 2026-12-19 — Arbres naturels et pentes, en simulation

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`7801999`), accord du joueur (« Passer aux arbres »).
- **Objectif de la session** — Couper des arbres naturels, sur sol plat et en pente, d'abord en simulation.
- **Réalisé** — Simulateur de onze espèces et de reliefs (`tests/natural_trees.py`, `tests/test_natural_trees.py`) ; `src/minecraftia/relief.py` (hauteur du sol, regards vers le sol) branché dans `TreeRun` et `CollectRun` ; `LootPlan` tient compte de la hauteur ; règle de distance des feuilles corrigée (`foliage.rules_out`, `screen_survey`). Protocole et configuration inchangés. Scénarios d'essai prêts dans l'emplacement ignoré des essais.
- **Vérifications** — Simulation seulement : 518 arbres sur 528 coupés en entier, 11 bûches laissées et 164 non ramassées sur 11 984 ; avant les corrections, aucun arbre ne réussissait en pente douce ni sur des bosses. ruff propre, pytest 7206 tests (0 échec, 2 ignorés), compileall OK, pip check OK. **Minecraft : rien de joué.**
- **Décisions** — Reportées dans etat.md.
- **Non terminé / blocages** — Formes simulées écrites de mémoire ; constantes du relief à qualifier ; quelques bûches isolées peuvent rester sans être signalées ; racines de palétuvier et serveur non traités.
- **Passation** — Avec l'accord du joueur : jouer les arbres générés par le jeu (`/place feature`) dans la copie du monde de qualification, chêne et bouleau sur plat d'abord, puis grand chêne, sapin, acacia et chêne noir, puis les pentes.

## 2026-12-19 — Regard « Attaquer » tenu essayé en jeu

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`996a2b7`), accord du joueur (« Lancer l'essai »).
- **Objectif de la session** — Mesurer le 2 × 2 et le tronc de 10 avec le regard tenu.
- **Réalisé** — Preuve du cassage comptée depuis l'image qui le montre (`_break`), coût estimé du mouvement recalé (`HELD_TURN_COST`), refus journalisés (`held_turn_skipped`).
- **Vérifications** — **Minecraft 1.20.6 vanilla, solo, monde plat de qualification** : 2 × 2 à la hache en fer 74,3 s puis 76,9 s ; tronc de 10 à la hache en pierre 28,2 s, 33,3 s et 28,4 s ; tout ramassé, piliers retirés. Simulation : ruff propre, pytest 7102 tests (0 échec, 2 ignorés), compileall OK, pip check OK. Monde restauré, identique à la référence.
- **Décisions** — Aucune nouvelle : les bûches seulement probables gardent le regard après relâchement.
- **Non terminé / blocages** — Objectifs de 68 s et 27 s non atteints. Gain réel inférieur à 1 s sur le 2 × 2, nul sur le tronc. La perte la plus variable reste la recherche des bûches roulées (0 à 19 s).
- **Passation** — Le joueur décide : s'en tenir là pour la vitesse, ou étendre le regard tenu aux bûches probables (environ 2 s). Arbres naturels, pente et serveur restent à qualifier.

## 2026-12-19 — Regard vers la bûche suivante « Attaquer » tenu

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`c318d2d`), accord du joueur (« Développer la rotation »).
- **Objectif de la session** — Utiliser l'attente du jeu après un cassage (5 ticks) pour tourner le regard.
- **Réalisé** — `ScreenInputs.move_held` (mouvement de souris seul, pendant un maintien surveillé), `ScreenControl._held_turn`, `look_by(moved=…)`, `turn_held` de `TreeRun`. Protocole et configuration inchangés. Conditions et bornes : [monde-recolter.md](../monde-recolter.md).
- **Vérifications** — Simulation seulement : ruff propre, pytest 7102 tests (0 échec, 2 ignorés), compileall OK, pip check OK. **Minecraft : rien de joué.**
- **Décisions** — Assouplissement de « relâcher avant l'entrée suivante », limité aux bûches de l'arbre déjà lues.
- **Non terminé / blocages** — Gain attendu d'après les journaux réels : 3,2 s sur le 2 × 2 et 0,3 s sur le tronc, moins que les 5 s et 1 s annoncés. Objectifs de 68 s et 27 s probablement encore manqués.
- **Passation** — Avec l'accord du joueur : rejouer les deux arbres ; vérifier l'attente de 5 ticks touche tenue et qu'aucun autre bloc n'est entamé.

## 2026-12-19 — Récolte accélérée rejouée en jeu

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`d1d949d`), accord du joueur (« fais le toi même »).
- **Objectif de la session** — Abandonner l'attente `pb-121439#15`, rejouer les deux arbres, corriger les pertes vues.
- **Réalisé** — Attente abandonnée sur ordre du joueur. Corrigés : halo du soleil lu comme du texte (`screen_f3._plan_row`), attente comptée en temps réel (`collect_run._wait`), double lecture à l'arrivée (`screen_walk`), rayon lointain (`TerrainMap.near_ray`). Un balayage du sol avant la deuxième marche a été essayé et retiré, sans gain. Protocole et configuration inchangés. Mesures : [monde-recolter.md](../monde-recolter.md).
- **Vérifications** — **Minecraft 1.20.6 vanilla, solo, monde plat de qualification** : 2 × 2 de 48 bûches, hache en fer, 72,6 s et 89,8 s ; tronc de 10, hache en pierre, 28,3 à 29,7 s (quatre essais) ; tout ramassé, piliers retirés. Simulation : ruff propre, pytest 7089 tests (0 échec, 2 ignorés), compileall OK, pip check OK. Monde restauré, identique à la référence.
- **Décisions** — Aucune nouvelle.
- **Non terminé / blocages** — Objectifs de 68 s et 27 s non atteints. Arbres naturels, pente et serveur à qualifier.
- **Passation** — Piste à décider par le joueur : tourner le regard bouton d'attaque encore tenu, pendant les 5 ticks d'attente du jeu (environ 5 s de moins sur le 2 × 2, 1 s sur le tronc, estimation) ; cela assouplit la règle « relâcher avant l'entrée suivante ».

## 2026-12-19 — Essais en jeu de la récolte accélérée (inachevés)

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`693fa6a`), accord du joueur (« Lancer l'essai »).
- **Objectif de la session** — Mesurer le 2 × 2 et le tronc de 10.
- **Réalisé** — Trois défauts vus en jeu et corrigés : lecture adoptée refusée par le moteur (`carried_since`), référence d'inventaire remplacée en cours de série (`_SeriesEnv.known_inventory`), visée arrêtée par une ligne masquée (`_observe_target`). Champ interne ajouté à `ScreenObservation` ; protocole et configuration inchangés.
- **Vérifications** — **Minecraft 1.20.6 vanilla, solo, monde plat de qualification** : 2 × 2 de 48 bûches à la hache en fer en 81,8 s ; tronc de 10 à la hache en fer en 26,1 s puis 56,1 s (recherche inutile), à la hache en pierre en 32,0 s ; second 2 × 2 arrêté à 15 s (`effect_unverified`). Simulation : ruff propre, pytest 7083 tests (0 échec, 2 ignorés), compileall OK, pip check OK.
- **Décisions** — Aucune nouvelle.
- **Non terminé / blocages** — L'attente `pb-121439#15` (une visée) bloque les actions du monde de qualification : la réconciliation est impossible depuis une autre session, l'abandon est réservé au joueur. Objectifs de 68 s (2 × 2) et 27 s (tronc, sauf hache en fer) non atteints en jeu. Monde de qualification **à restaurer**.
- **Passation** — Après l'abandon par le joueur : rejouer le 2 × 2 et le tronc, trouver ce qui masque la ligne du bloc visé, restaurer le monde. Sous Git Bash, les commandes de chat qui commencent par `/` exigent `MSYS_NO_PATHCONV=1`.

## 2026-12-19 — Récolte d'arbre accélérée, seconde partie

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`32681d2`), demande du joueur : atteindre 27 s et 68 s en simulation avant tout essai.
- **Objectif de la session** — Caler l'estimation sur les essais mesurés, puis supprimer les temps morts.
- **Réalisé** — Lecture réduite adoptée entre deux pas (`ScreenControl._adopt`, `ScreenAdapter.adopt`), lecture complète et preuve pendant l'appui, entrée dans le tronc et montée unique (`tree_run.py`), ordre des regards (`foliage.LookPlan`), ramassage guidé (`src/minecraftia/loot.py`), marche debout contre un mur connu (`screen_walk.choose_mode`, toutes les marches). Protocole et configuration inchangés. Détail : [monde-recolter.md](../monde-recolter.md).
- **Vérifications** — Simulation seulement : ruff propre, pytest 7079 tests (0 échec, 2 ignorés), compileall OK, pip check OK. Durées estimées (médianes) : 2 × 2 de 48 bûches 65 s ; tronc de 10 36 s à la hache en bois, 27 s à la hache en pierre. **Minecraft : rien de joué.**
- **Décisions** — Aucun essai en jeu avant l'objectif en simulation (joueur).
- **Non terminé / blocages** — Tronc de 10 à la hache en bois : objectif non atteint et hors de portée (23 s de cassage seul, 3 blocs de pilier compris). L'estimation est optimiste de 10 à 20 % sur les essais connus.
- **Passation** — Avec l'accord du joueur : rejouer les deux arbres ; vérifier la main et la santé relues pendant l'appui, l'attente de 5 ticks du jeu et les places de `LootPlan`.

## 2026-12-19 — Récolte d'arbre accélérée

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`5f23cf9`), demande du joueur : diviser par trois les durées du tronc de 10 (79,8 s) et du 2 × 2 (204,2 s).
- **Objectif de la session** — Supprimer les regards et lectures inutiles, plus de la moitié du temps mesuré.
- **Réalisé** — Balayage groupé de cases (`runtime/screen_survey.py`, `scan_area` avec `targets`, interne) ; distance des feuilles (`src/minecraftia/foliage.py`) ; portée mesurée jusqu'à la face (`harvest.block_reach`, aussi pour `target` et `break_block`) ; regards plus rapides avec l'entrée brute (`RAW_STEP_COUNTS`), pour toutes les capacités ; pilier limité à la hauteur utile ; preuve du ramassage par la barre rapide pour `tree`. Protocole et configuration inchangés.
- **Vérifications** — Simulation seulement : ruff propre, pytest 7057 tests (0 échec, 2 ignorés), compileall OK, pip check OK. Huit arbres simulés, de 5 à 80 bûches, coupés en entier, pilier retiré ; durées estimées 40 s (tronc de 10) et 85 s (2 × 2). **Minecraft : rien de joué.**
- **Décisions** — Aucune nouvelle.
- **Non terminé / blocages** — Objectif de 27 s et 68 s non atteint d'après l'estimation. À la hache en bois, le cassage seul du tronc de 10 prend environ 22 s.
- **Passation** — Avec l'accord du joueur : rejouer le tronc de 10 et le 2 × 2, vérifier la lecture de `distance` sur de vraies feuilles et les regards rapides.

## 2026-12-19 — Pilier essayé en jeu et corrigé

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`aabf27a`), accord du joueur (« Lancer l'essai »).
- **Objectif de la session** — Qualifier le pilier sur un grand arbre et mesurer le dernier gain du tronc droit.
- **Réalisé** — Quatre défauts vus en jeu et corrigés : bûche tombée hors de portée jamais cherchée quand le gain est partiel (`CollectRun.expected`, toutes les formes) ; regards inutiles autour du tronc (`TerrainMap.clear_ray`, choix du regard qui renseigne le plus de cases) ; un seul bloc monté par bûche coupée (`_straight_up`) ; descente bloquée quand un décor clair cache une ligne de F3 (`DOWN_TURNS`). Protocole et configuration inchangés.
- **Vérifications** — **Minecraft 1.20.6 vanilla, solo, monde plat de qualification** : tronc de 6 en 19,01 s, 19,06 s et 19,04 s (6, 6 et 5 ramassées) ; tronc de 10 en 102,5 s puis 79,8 s après corrections (9 puis 10 ramassées) ; 2 × 2 de 48 bûches sous feuilles : `pillar_stuck` au premier essai, puis 204,2 s, 48 ramassées, pilier de 8 retiré. Monde restauré IDENTIQUE. Simulation : ruff propre, pytest 7038 tests (0 échec, 2 ignorés), compileall OK, pip check OK.
- **Décisions** — Aucune nouvelle.
- **Non terminé / blocages** — Recherche des bûches manquantes en `column` ajoutée après le dernier essai : **non jouée en jeu** pour cette forme ; elle peut faire dépasser 20 s quand une bûche a roulé. Arbres naturels, pente et serveur non essayés.
- **Passation** — Avec l'accord du joueur : un arbre naturel à branches, puis `column` jusqu'à voir une bûche rouler.

## 2026-12-19 — Pilier pour les grands arbres

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`5efea54`), accord du joueur (« Mettre le pilier »).
- **Objectif de la session** — Couper les bûches à plus de 6 blocs du sol, sans rien laisser derrière.
- **Réalisé** — Capacités internes `pillar_up` et `pillar_down` (`src/minecraftia/pillar.py`, `runtime/screen_pillar.py`, `engine.py`, `screen_control.py`) ; `TreeRun` choisit la place, monte sur les bûches coupées, coupe, puis redescend (`tree_run.py`). Visée d'un bloc cassable à la verticale ramenée à 88° (`reachable_angles`). `STERILE_CUTS` n'empêche plus un pilier. Protocole et configuration : aucun changement de format. Détail : [monde-recolter.md](../monde-recolter.md).
- **Vérifications** — Simulation seulement : ruff propre, pytest 7032 tests (0 échec, 2 ignorés), compileall OK, pip check OK. Saut, pose et chute testés avec la physique du jeu simulée ; arbres de 10 à 20 blocs de haut (jusqu'à 80 bûches) coupés en entier. **Minecraft : rien de joué.**
- **Décisions** — Exception à `unsafe_support` limitée aux blocs posés et prouvés par la session.
- **Non terminé / blocages** — `tree` et pilier à qualifier en jeu ; pilier refusé si le joueur est à plus de 0,30 bloc du centre de la colonne ; racines de palétuvier non traitées.
- **Passation** — Avec l'accord du joueur : un arbre haut dans le monde de qualification, `placing.blocks` avec la bûche, `breaking.blocks` avec la bûche et `#minecraft:leaves`.

## 2026-12-19 — Récolte d'arbres de toutes formes (`shape` : `tree`)

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`4260a35`), à la demande du joueur (« il faudrait pouvoir gérer tous les cas »).
- **Objectif de la session** — Récolter les arbres autres qu'un tronc droit.
- **Réalisé** — `src/minecraftia/tree_run.py` (`TreeRun`) : voisins en diagonale, feuilles gênantes cassées si la session le permet, déplacement autour du tronc, ramassage par groupes de colonnes. `ScreenControl.target_identity` : identifiant du bloc visé, sans entrée. But et schéma MCP étendus par ajout (`tree`, 160 blocs au plus) ; `column` et `connected` inchangés. Détail : [monde-recolter.md](../monde-recolter.md).
- **Vérifications** — Simulation seulement : ruff propre, pytest 6996 tests (0 échec, 2 ignorés), compileall OK, pip check OK. Chêne droit, chêne à branches, bouleau, chêne noir 2 × 2, acacia et cerisier abattus en entier. **Minecraft : rien de joué.**
- **Décisions** — Les feuilles exigent une permission explicite dans `breaking.blocks`.
- **Non terminé / blocages** — Bûches à plus de 6 blocs du sol (grands sapins, jungle) : montée à concevoir, choix du joueur attendu. Places cherchées au seul niveau des pieds. Racines de palétuvier non traitées.
- **Passation** — Qualifier `tree` en jeu (acacia et chêne noir dans le monde de qualification), puis la montée.

## 2026-12-19 — Chevauchement mesuré en jeu, puis une lecture complète de moins

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`ebcb83a`), à la demande du joueur.
- **Objectif de la session** — Mesurer le chevauchement du cassage et de la visée.
- **Réalisé** — Attente `pb-005650#3` abandonnée (`mc.py abandon`) : confirmation saisie par l'agent sur demande explicite du joueur, pour cette attente seulement. Après la mesure, la lecture complète faite avant la rotation est supprimée : `_turn_start` part de la lecture réduite qui a prouvé le cassage (`look_by(start=...)`) ; la preuve de la rotation reste une lecture complète neuve.
- **Vérifications** — **Minecraft 1.20.6 vanilla, solo, monde plat de qualification**, arbre de 6 bûches, `ebcb83a` : 19,99 s, 19,64 s et 19,69 s, 6 cassées et 6 ramassées à chaque fois. Moyenne 19,77 s contre 19,87 s avant : gain de 0,1 s seulement, car deux lectures complètes restaient entre deux bûches. Simulation, avec la correction : ruff propre, pytest 6985 tests (0 échec, 2 ignorés), compileall OK. **Correction non mesurée en jeu** : Minecraft a été fermé proprement avant la seconde mesure. Monde restauré IDENTIQUE.
- **Décisions** — Aucune nouvelle.
- **Non terminé / blocages** — Mesure de la correction ; aucune attente en mémoire.
- **Passation** — Rejouer l'arbre trois fois ; gain attendu d'environ 0,1 s par bûche suivie d'une rotation.

## 2026-12-19 — Chevauchement du cassage et de la visée suivante

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`1f1b0b2`), accord du joueur pour assouplir la règle de la caméra et pour l'essai.
- **Objectif de la session** — Réduire le temps entre deux bûches (environ 0,55 s).
- **Réalisé** — `HarvestRun` choisit le candidat suivant avant l'appui (`_following`, `prepare_next`). Après le relâchement, `ScreenControl._break_track` exige au moins deux lectures réduites distinctes sur 0,08 s (`TURN_PROOF`), immobiles et sans le bloc cassé ; `_break_turn` tourne alors vers le suivant, et la lecture complète du regard sert aux deux preuves. `Engine.confirm` ne compare plus la caméra si le backend a annoncé cette rotation (`break_turned`) ; la position reste exigée. Serveur, mode inconnu, suivant inconnu ou doute : séquence précédente.
- **Vérifications** — Simulation : ruff propre, pytest 6983 tests (0 échec, 2 ignorés), compileall OK, pip check OK. **Minecraft 1.20.6 vanilla, solo** : un essai avant la correction du moteur ; cassage prouvé et caméra alignée sur la bûche suivante, puis arrêt `effect_unverified`, car le moteur exigeait encore une caméra immobile. Corrigé, avec une vue simulée qui tourne vraiment. **Durée non mesurée.**
- **Décisions** — « Prouver avant d'enchaîner » assouplie pour la caméra seule (etat.md).
- **Non terminé / blocages** — Attente `pb-005650#3` (`break_block`) à abandonner par le joueur (`mc.py abandon`) : réconciliation refusée depuis une autre session, la caméra ayant changé. Monde de qualification à restaurer.
- **Passation** — Après l'abandon, rejouer l'arbre de 6 bûches trois fois et comparer à 19,85 s.

## 2026-12-19 — Récolte d'un arbre en moins de 20 s, mesurée en jeu

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`51308bb`), essai autorisé par le joueur.
- **Objectif de la session** — Mesurer l'accélération en jeu, puis descendre à 20 s au plus.
- **Réalisé** — Mesure de départ : 31,3 s. Corrections, dans l'ordre :
  1. **Bulle de recette** (6,4 s perdues) : la rangée de la ligne du bloc visé est retenue avec la ligne lue juste au-dessus (`TargetRow`). Si cette ancre est relue identique et que la rangée est vide et non recouverte, « rien n'est visé » est prouvé malgré la bulle. Même preuve dans la lecture réduite (`nothing_targeted`) : la fin du cassage face au ciel est vue tout de suite.
  2. **Inventaire** : le menu lu par `hold_item` sert de référence au ramassage ; une lecture de moins à l'inventaire final.
  3. **Ramassage** : `pickup_delay` court depuis le début du but (la marche compte), avec 0,1 s au moins après l'arrivée.
  4. **Regard et visée** : départ du regard et bloc visé tirés de la dernière lecture complète postérieure à la dernière entrée (0,35 s au plus).
  5. **Cassage** : stabilisation solo de 0,25 à 0,15 s (serveur inchangé : 0,6 s).
  6. **Marche accroupie** : Maj relâché dès l'immobilité si le corps tient sur une seule colonne au sol prouvé plein ; sinon 0,6 s comme avant.
  7. `predict_slots` : case choisie non lue admise si aucune pile de l'objet n'est dans la barre.
- **Vérifications** — Simulation : ruff propre, pytest 6976 tests (0 échec, 2 ignorés), compileall OK, pip check OK. **Minecraft 1.20.6 vanilla, solo, monde plat de qualification**, arbre de 6 bûches avec feuilles, hache en bois dans l'inventaire, durée de la sous-mission (`started_at` à `updated_at`) : 31,3 s, 22,1 s, 21,1 s, puis **19,85 s** (avec bulle de recette) et **19,89 s** ; à chaque fois 6 bûches cassées et 6 ramassées. Monde restauré IDENTIQUE.
- **Décisions** — Aucune sur le protocole ni les formats.
- **Non terminé / blocages** — Marge de 0,1 s seulement. Incompressible : 6 appuis de 1,75 s (10,5 s, hache en bois). Non joués : arbre naturel, serveur, récolte sous la pluie avec ces réglages, stabilisation de 0,15 s sur un client lent.
- **Passation** — Pour gagner de la marge : marche accroupie (2 s), prise de l'outil (1,3 s), inventaire final (1,3 s).

## 2026-12-19 — Accélération de la récolte (critère : un arbre en 20 s au plus)

- **Agent / modèle** — Claude Code (Opus 5.5) et un sous-agent (lecture d'écran), sur `main` (`2346819`), à la demande du joueur.
- **Objectif de la session** — Passer un arbre de 6 bûches de 46 s à 20 s au plus.
- **Réalisé** — Profil en jeu : 111 lectures complètes de 0,22 s, soit 24 s sur 46. (1) `Engine.recent` : un pas **interne** de sous-mission part d'une lecture de moins de `REUSE_AGE` (0,35 s), sans exécution, entrée ni attente depuis ; une proposition du protocole est toujours relue. `ScreenGoalEnv.observe` suit la même règle, `wait` et `read_player` l'invalident. (2) Lecture moins chère : clés de couleur sur 24 bits, cache de lignes indépendant du fond translucide, conversion d'image par numpy. (3) `proof_after` / `observe_since` : la lecture complète prise par la visée ou le cassage après leur dernière entrée sert de confirmation distincte.
- **Vérifications** — Simulation : ruff propre, pytest 6968 tests (0 échec, 2 ignorés), compileall OK, pip check OK. Trames réelles rejouées hors jeu : `read_screen` de 95 à 47-57 ms, sorties identiques sur 79 rafales (34 seulement à la taille réelle de la fenêtre). **Minecraft : non mesuré**, le joueur utilisait l'ordinateur.
- **Décisions** — Écarts au plan annoncé : visée et cassage restent deux actions (contrat de `break_block` inchangé) ; la marche du ramassage reste accroupie, le sol entre le joueur et le tronc étant inconnu de la carte.
- **Non terminé / blocages** — Mesure en jeu ; critère de 20 s non démontré. Capture Win32 modifiée, à vérifier en jeu.
- **Passation** — Rejouer l'arbre de 6 bûches, d'abord sans profileur, puis profiler si le temps dépasse 20 s.

## 2026-12-18 — Essai en jeu du ramassage de toutes les colonnes de chute

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`bab8367`), à la demande du joueur, après son abandon de l'attente `pb-220814#7`.
- **Objectif de la session** — Rejouer en jeu la rangée de 5 bûches et l'arbre de 6 bûches avec le nouveau ramassage.
- **Réalisé** — Aucun changement de code. Résultats dans [execution-ecran.md](../execution-ecran.md) (10.102, étape 12).
- **Vérifications** — **Minecraft 1.20.6 vanilla, solo** : rangée de 5 bûches en `connected` : 5 sur 5, 5 appuis, gain prouvé 5 et appris, 3 colonnes de chute visitées puis la dernière sautée par l'indice ; la bulle de recette n'a plus arrêté la série. Arbre de 6 bûches : 6 cassées, gain 5, la sixième roulée à 5 blocs du tronc. Monde restauré (IDENTIQUE), Minecraft fermé, aucune attente en mémoire.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Une bûche roulée au-delà des 8 colonnes voisines reste au sol.
- **Passation** — Écarts restants dans etat.md (sol visé sous un bloc cassé, bûche roulée loin, feuille gênante et hors de portée à jouer).

## 2026-12-18 — Récolte : ramassage de toutes les colonnes de chute ; cible masquée par une bulle

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`79ad1a2`), à la demande du joueur.
- **Objectif de la session** — Le ramassage final d'une récolte ne visitait que la colonne du bloc cassé le plus bas.
- **Réalisé** — `HarvestRun._collect` : un `collect_drops` non final (sans menu ni preuve) par autre colonne de chute, tournée du plus proche en plus proche, au plus 3, écourtée par l'indice de la barre rapide ; puis le ramassage final, seule preuve. `drop_columns` dans le compte rendu ; délai annoncé compté. `Engine._observe_after` : la lecture de confirmation refusée **seulement** sur `target_block` / `target_type` (bulle de recette ou de succès) est relue sans entrée, au plus 20 fois toutes les 0,5 s, après toute action. Tests : six pour les colonnes, quatre pour la cible ; le principal échoue sans la correction.
- **Vérifications** — Simulation : ruff propre, pytest 5651 tests (0 échec, 2 ignorés), compileall OK, pip check OK. **Minecraft 1.20.6 vanilla, solo** : rangée de 5 bûches en `connected` ; 2 bûches cassées, puis la première bûche ramassée pendant la série a affiché la bulle de recette sur la ligne du bloc visé : visée `uncertain`, arrêt correct. Réconciliation depuis une autre session refusée (case visée vide). Monde restauré (IDENTIQUE), Minecraft fermé.
- **Décisions** — Relecture de la cible masquée alignée sur celle de la main (décision technique courante, aucune entrée de plus).
- **Non terminé / blocages** — Attente `pb-220814#7` à abandonner par le joueur (`mc.py abandon`) avant de rejouer l'essai en jeu (tas étalé, arbre).
- **Passation** — Après l'abandon, rejouer la rangée de 5 bûches et l'arbre de 6 bûches avec ramassage.

## 2026-12-18 — Récolte `connected` : bûche cachée par une autre bûche du tas

- **Agent / modèle** — Claude Code (Opus 5.5), sur `main` (`0218127`), à la demande du joueur.
- **Objectif de la session** — Récolter un tas relié dont une bûche est cachée par une autre (écart de 10.102, étape 11).
- **Réalisé** — `HarvestPlan.defer` : en `connected`, le bloc gênant voisin d'une face du candidat devient candidat, et le candidat masqué revient après son cassage (sinon il est clos `obstructed`). `ray_crossed` et `seen_empty` dans `harvest_run` : une case traversée par le regard (rien de visé, ou bloc touché derrière elle) n'est plus un obstacle ni un reste. Le simulateur de récolte lève un obstacle cassé ; quatre tests ajoutés. Spécification `monde-recolter.md` (H4, `closed`) mise à jour.
- **Vérifications** — ruff propre ; pytest 5641 tests, 0 échec, 2 ignorés ; compileall OK ; pip check OK ; `git diff --check` propre. En jeu (1.20.6 vanilla, solo, FTB, monde restauré avant et après) : tas de 4 bûches, 4 sur 4, 4 appuis, gain 4 ; arbre en colonne sans régression (6 bûches).
- **Décisions** — Récolte : bloc gênant et case traversée (etat.md).
- **Non terminé / blocages** — Ramassage final limité à une colonne (une bûche perdue sur 6 dans l'arbre) ; sol sous un bloc cassé encore visé avant refus.
- **Passation** — Prochain écart utile pour la récolte : ramassage des objets d'une série étalée.

## 2026-12-18 — Récolte en jeu (10.102, étapes 9 à 11) et lecture de F3 à deux espaces

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur des essais, sur `main` (`45aab0c`), à la demande du joueur après son abandon de l'attente `b0-200835`.
- **Objectif de la session** — Rejouer les étapes 9 à 11 de 10.102 ; corriger aussi la lecture sous la pluie (demande du joueur).
- **Réalisé** — Minecraft Java 1.20.6 vanilla, solo, FTB. Le script d'ouverture a d'abord ouvert `MinecraftIA-Qualification-Nature` (premier de la liste), quitté aussitôt sans action, puis restauré. Cause des preuves `unreadable` face au ciel : ligne `Mem:  6%` (deux espaces) refusée par le lecteur de glyphes ; correction `F3_MAX_BLANK_RUN = 2` pour les lecteurs de F3, avec test. Étape 9 prouvée par temps clair et deux fois sous la pluie ; étape 10 : 6 bûches, gain 6 ; étape 11 : 2 bûches sur 4 (écart). Une attente née d'un essai avant correction a été réconciliée (`confirmed`) en reconstituant le même état et la même pose. Les deux mondes ont été restaurés (IDENTIQUE).
- **Vérifications** — ruff propre ; pytest 5636 tests, 0 échec, 2 ignorés ; compileall OK ; pip check OK ; `git diff --check` propre. En jeu : 113 lectures de `Mem:  X%`, toutes lues ; 96 sur 96 sous la pluie.
- **Décisions** — Lecture de F3 à deux espaces (etat.md). La pluie n'empêche pas la lecture de F3 dans les mesures faites.
- **Non terminé / blocages** — `connected` : bûche cachée par une autre bûche du tas non découverte ; suivi réduit aveugle face au ciel (temps non mesuré) ; feuille gênante et bûche hors de portée non jouées ; `ouvrir.py` (opérateur, hors Git) choisit le premier monde de la liste.
- **Passation** — Écarts listés dans la dette d'etat.md ; ensuite, essais 10.101, survie et constructions dans le monde naturel.

## 2026-12-18 — Essais en jeu de la pose (10.103) et du cassage (10.102)

- **Agent / modèle** — Claude Code (Opus 5.5), coordinateur et opérateur des essais, sur `main` (`9fa7efa`), avec l'accord du joueur (« Lancer les essais »).
- **Objectif de la session** — Jouer en jeu les procédures 10.103 (pose avec le dessin des icônes) et 10.102 (outils, blocs de début de partie, récolte) fusionnées par les chantiers.
- **Réalisé** — Minecraft Java 1.20.6 vanilla, solo, instance FTB, monde `MinecraftIA-Qualification` restauré avant et après (IDENTIQUE). 10.103 jouée en entier (QP2b en partie) ; 10.102 étapes 1 à 9 et 12. Résultats détaillés dans `execution-ecran.md`. Trois corrections, avec leurs tests : amorce de la souris après un écran (`ScreenControl.prime_mouse`, `ScreenAdapter.last_menu_seq`, `screen_aim.mouse_prime`) ; `inspect_block` inscrit le bloc prouvé dans `TerrainMap` (source `probe`) ; relecture unique dans les préconditions du cassage quand la préparation à froid a vieilli la lecture.
- **Vérifications** — ruff propre ; pytest 5634 tests, 0 échec, 2 ignorés ; compileall OK ; pip check OK ; `git diff --check` propre. En jeu : voir le tableau des résultats de 10.103 et 10.102.
- **Décisions** — Corrections ci-dessus (etat.md, décisions). Pendant les essais, chaque préparation remet le jour et le temps clair.
- **Non terminé / blocages** — 10.102 étapes 10 et 11 (`harvest`) : la délégation est refusée tant que l'attente incertaine `b0-200835`, laissée par l'étape 9, n'est pas abandonnée par le joueur. `mc.py abandon` exige la confirmation ABANDONNER, que l'agent n'a pas donnée à la place du joueur. Écarts ouverts listés dans la dette d'etat.md.
- **Passation** — Après l'abandon par le joueur : rejouer 10.102 étapes 9 à 11 (temps clair), puis traiter les écarts (case non lue après ramassage, dessin d'un outil déplacé par partage, `refilled`, lecture face au ciel). Ensuite, essais 10.101, survie et constructions dans le monde naturel.

## 2026-12-18 — Monde de qualification naturel `MinecraftIA-Qualification-Nature`

- **Agent / modèle** — Claude Code (Opus 5.5), coordinateur des cinq chantiers (pose, cassage, déplacement, survie, constructions), opérateur pour la préparation du monde.
- **Objectif de la session** — Préparer le monde naturel Facile commun aux essais de relief, de survie et de constructions (décisions du joueur QS1 et relief).
- **Réalisé** — Instance FTB vanilla 1.20.6 : monde de repérage créé (graine `minecraftia`, Facile), site choisi par `/locate` et observation en spectateur (rivière à environ 115 blocs du point d’apparition naturel, en taïga) ; le joueur s’est noyé lors d’une téléportation au fond de la rivière, donc ce monde de repérage, créé quelques minutes plus tôt, a été supprimé. Monde définitif recréé avec les mêmes réglages, `/setworldspawn` sur une berge, `spawnRadius` 0, heure 1000, enregistré puis copié dans `worlds/MinecraftIA-Qualification-Nature/` sans `session.lock`. `restaurer.py` (hors Git) accepte ce troisième monde ; restauration complète vérifiée IDENTIQUE (20 fichiers). Documentation : `monde-qualification.md` (nouvelle section), `monde-survie.md`, procédure 10.101 d’`execution-ecran.md`, `etat.md` ; repères chiffrés dans `captures/monde-nature/reperes.md` (ignoré).
- **Vérifications** — Minecraft 1.20.6 vanilla, solo : création et commandes d’opérateur seulement, aucune capacité du moteur essayée. Restauration et comparaison des empreintes : IDENTIQUE.
- **Décisions** — Nom `MinecraftIA-Qualification-Nature` (limite de 32 caractères) ; `spawnRadius` 0 ; point d’apparition au bord de l’eau (etat.md).
- **Non terminé / blocages** — Sites propres aux essais (pente de chute de 3 et 4 blocs, enclos de combat, coffre de vivres) à repérer ou poser à la préparation de chaque essai, puis référence à refiger avec l’accord du joueur.
- **Passation** — Essais sur `main` : pose 10.103 et cassage 10.102 dans le monde plat ; déplacement 10.101, survie et constructions dans le monde naturel.

## 2026-12-18 — Survie (E11) : combat enchaîné, recul, interrupteur `vitals_unknown`

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet du chantier « Survie » ; deux lots délégués (Opus, même copie de travail, fichiers disjoints), branche `claude/survie-combat` partie de `main` (`741ee9d`).
- **Objectif de la session** — Appliquer les réponses du joueur aux QS1–QS7 : combat enchaîné, réconciliation après un recul, interrupteur QS2, procédure pour le monde naturel Facile.
- **Réalisé** — Lot C : `combat.py` (arme, réacquisition, machine du combat), `fight_entity` interne (`ScreenControl`, `Engine`), tolérance de recul (`RECOIL_MAX`) pour `attack_entity`/`fight_entity` et pour la réconciliation d'une action en attente après un dégât, `damage` aussi sur une réponse `uncertain`. Lot D : `require_vitals`, `difficulty`, `vitals_max_age` dans `survival`, motif `vitals_unknown` (buts et `delegate_steps`), procédure d'essai réécrite pour le monde naturel Facile commun (repères à relever), QS1–QS7 tranchées dans monde-survie.md. README (section Survie).
- **Vérifications** — Simulation seulement : sur `5bf5602`, pytest 3589 réussis ; après fusion de `main` (`100a7b2`), ruff propre, pytest 3604 réussis (23 ignorés, 1 échec propre au worktree : `test_client_profile`), compileall et pip check OK, `git diff --check` propre.
- **Décisions** — Réponses du joueur QS1–QS7 (etat.md) ; tolérance de recul de 3 blocs (choix technique).
- **Non terminé / blocages** — Monde naturel Facile à préparer par le joueur (nom et graine) puis procédure 10.101 du déplacement à aligner ; `fight_entity` pas encore proposé à l'agent local par les buts ; `hostile_targeted`.
- **Passation** — Jouer la procédure de monde-survie.md sur `main` une fois le monde prêt.

## 2026-12-18 — Vérification des constructions : case devenue douteuse sur la carte du terrain

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet du chantier construction ; branche `claude/construction-terrain-doute`.
- **Objectif de la session** — Prendre en compte la précision du chantier « Déplacement » : une observation douteuse incrémente `contradictions` sans changer `observed_at`.
- **Réalisé** — `afa4116` : `block_map.newly_doubtful`, `ManagedSession.sync_walked_blocks` invalide le fait d'une case devenue douteuse. Interface inchangée (lecture seule de `backend.terrain.cells`), confirmée par le chantier « Déplacement ».
- **Vérifications** — Simulation sur `afa4116` : ruff propre, pytest 3539 réussis (28 ignorés, 1 échec propre à la copie de travail : `test_client_profile`, CRLF), compileall et pip check OK, `git diff --check` propre.
- **Décisions** — Aucune nouvelle.
- **Non terminé / blocages** — Essais en jeu (procédure de monde-construire.md).
- **Passation** — Inchangée.

## 2026-12-18 — Fluidité du cassage (E10)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet du chantier « Casser, outils et récolte », sans délégation.
- **Objectif de la session** — Appliquer la fluidité du cassage acceptée par le joueur, en simulation.
- **Réalisé** — `bf71d3c` sur la branche `claude/cassage-fluidite` (partie de `main` à `741ee9d`) : objet obtenu inconnu cassé quand même (plus de refus `drop_unknown`), « rien » dès une observation nette (`NOTHING_CONFIRMATIONS` = 1), « rien » appris jamais bloquant (`check_break(..., drop_learned)`, `drop: none` sans ramassage enchaîné) ; `no_drop` réservé aux données du jeu (tags). Tests adaptés (`test_drop_learning.py`, `test_break_start_blocks.py`, `test_block_break_engine.py`), `monde-casser.md` (section « Fluidité du cassage »), procédure 10.102 (étapes 4 et 6), README, `monde-recolter.md`.
- **Vérifications** — Simulation seulement, sur `ca09972` (après fusion de `main`) : ruff propre, pytest 3540 réussis (28 ignorés), 1 échec propre aux worktrees (`test_client_profile`), compileall, pip check, `git diff --check` propres.
- **Décisions** — Fluidité du cassage (décision du joueur, etat.md). Interprétation : seules les conclusions **apprises** ne bloquent plus ; un refus fondé sur les tags (fer à la pioche en bois) et l'objet tenu non lu restent des refus.
- **Non terminé / blocages** — « rien » appris sur une seule observation n'est corrigé que par un ramassage explicite (dette).
- **Passation** — Jouer la procédure 10.102 sur `main`.

## 2026-12-18 — Vérification des constructions : décisions QV1 et QV2

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet du chantier construction, sans délégation ; branche `claude/construction-qv1-qv2` partie de `main`.
- **Objectif de la session** — Appliquer les réponses du joueur : QV1 « toute la session », QV2 « oui, preuve faible » ; opérations `blocks`, `blocks_inspect`, `build_plan` validées.
- **Réalisé** — `a2c815e` : un fait prouve pendant toute sa session sauf invalidation (pose ou cassage incertains : leur cible ; cassage confirmé sous un bloc à gravité connu : la case du dessus) ; preuve faible `walked` (source `terrain`) copiée de la carte du terrain du déplacement, jamais suffisante pour un critère.
- **Changements d'interface (additifs)** — Faits publiés et `summary` : clé `invalidated` ; évidence des critères : `weak`, `invalidated`, `max_age_seconds` vaut `null` par défaut ; preuve `walked` et source `terrain` ; colonne `invalidated` de `block_facts` (ajoutée à la première écriture, `user_version` inchangée). Point d'accroche sur le déplacement : lecture seule de `backend.terrain.cells` (`state`, `block`, `observed_at`, `contradictions` de `terrain.Cell`), aucun fichier du chantier « Déplacement » modifié ; ce chantier en a été informé.
- **Vérifications** — Simulation sur `a2c815e` : ruff propre, pytest 3535 réussis (28 ignorés, 1 échec propre à la copie de travail : `test_client_profile`, CRLF), compileall et pip check OK, `git diff --check` propre.
- **Décisions** — QV1, QV2 (voir etat.md).
- **Non terminé / blocages** — Essais en jeu (procédure de monde-construire.md, étape 6 ajoutée).
- **Passation** — Jouer la procédure d'essai sur `main` avec l'accord du joueur.

## 2026-12-18 — Déplacement : rayon de zone 64 et chute de 3 blocs (décisions du joueur)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet du chantier déplacement, sans délégation ; branche `claude/deplacement-rayon-chute` partie de `main`.
- **Objectif de la session** — Appliquer les réponses du joueur aux questions du chantier déplacement.
- **Réalisé** — `state.MAX_ZONE_RADIUS` = 64 (rayon de zone accepté par `Config.load`, 20 auparavant ; toute configuration valide le reste) ; `explore.MAX_FIND_RADIUS` = 64 ; `terrain.MAX_DROP` = 3 (descente de 1 à 3 blocs, `drop_too_high` au-delà) ; textes du catalogue interne de `step_segment` ; tests `test_relief.py` (chute de 3 admise et planifiée, 4 refusée), `test_dp7_start.py` (rayon 64 accepté, 65 refusé), `test_explore.py` et `test_find_goal.py` (bornes du rayon de `find`). Procédure [10.101](../execution-ecran.md#10101-procédure-dessai-en-jeu-du-déplacement-sur-terrain-naturel-à-jouer-sur-main) réécrite pour le monde naturel en Facile (sites à repérer, coordonnées à relever à la préparation, essais de jour, essai `find` au rayon 64). Questions tranchées retirées d’etat.md, décision consignée.
- **Changements d'interface (ajouts seulement)** — Configuration : rayon de zone admis jusqu’à 64. Capacité interne `step_segment` : descente de 3 blocs admise. But `find` : `radius` borné par `min(64, rayon de la zone)`. Le critère `position` des objectifs garde son rayon de tolérance ≤ 20 (autre notion, inchangée).
- **Vérifications** — Voir etat.md (dernière vérification).
- **Décisions** — Du joueur : monde naturel Facile préparé par lui, rayon 64, chute 3, `start_anywhere` et autres ajouts validés. QV2 (blocs vus pendant la marche inscrits sur la carte des blocs) confiée au chantier construction.
- **Non terminé / blocages** — Essais en jeu après la préparation du monde.
- **Passation** — Préparer le monde naturel Facile, relever les sites de 10.101, jouer la procédure sur `main`.

## 2026-12-18 — Chantier « Poser des blocs » (E6.P, E6.B)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet du chantier ; deux lots délégués (Opus, même copie de travail, fichiers séparés) : plan de poses (`place_blocks`), QP2b (forme réelle des appuis partiels).
- **Objectif de la session** — Rendre `place_block` prêt pour la qualification en jeu, sans Minecraft.
- **Réalisé** — Solution B (dessin des icônes, `7b63015`, lot de la session de reprise) fusionnée puis branchée sur `place_block` (`tests/test_place_held_drawing.py`). `323cc5f` : la réconciliation d'une pose garde l'objet tenu lu avant l'impulsion et exige la même case. `d662fa4` : but `place_blocks` (`src/minecraftia/place_plan.py`, `goals`, `sub_missions`, schéma MCP) et champ additif `detail_code` des refus du moteur. `e00e6e9` : QP2b, `src/minecraftia/block_shapes.py`, propriétés du bloc visé lues dans F3 (`target_state`, interne), géométrie sur boîtes réelles, suivi propre à la pose. Procédure d'essai [10.103](../execution-ecran.md#10103-procédure-à-jouer-sur-main--refaire-la-pose-10100-avec-le-dessin-des-icônes). Fusion de `main` (`49fcc27`) : conflits résolus en gardant les deux côtés (buts `harvest`/`find`/`place_blocks`, champs `target_fluid` puis `target_state` de `F3Reading`, schéma MCP), procédure renumérotée 10.103.
- **Résultat de `place_block` pour le chantier « Vérification des constructions »** (ajouts seulement) : réponse refusée avec `detail_code` ; compte rendu du but `place_blocks` : `evidence.placed` (`index`, `target`, `item`, `support`, `face`, `sneaked`), `evidence.failed_at`, `evidence.remaining`, `evidence.total`, `skipped` ; le champ `place` existant est inchangé.
- **Vérifications** — Simulation seulement, sur `5edc77b` (après la dernière fusion de `main`, survie E11 comprise) : ruff propre, pytest 3525 réussis (28 ignorés) ; avant, sur `49fcc27` : pytest 3436 réussis (28 ignorés), 1 échec propre aux worktrees (`test_client_profile`, déjà constaté), compileall OK, pip check OK, `git diff --check` propre. Aucune entrée envoyée à Minecraft.
- **Décisions** — Techniques, voir etat.md (`detail_code`, `place_blocks`, QP2b appliquée avec refus `support_shape_unknown`).
- **Non terminé / blocages** — Procédure 10.103 à jouer sur `main` ; formes partielles et couleur de `true` à mesurer ; écart constaté : le schéma MCP ne listait pas `collect_drops` (corrigé par le chantier cassage dans `main`).
- **Passation** — Jouer 10.103 avec l'accord du joueur, en commençant par l'apprentissage du dessin de la bûche (une ouverture de l'inventaire).

## 2026-12-18 — Chantier « Survie » (E11) : conception et réalisation en simulation

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet du chantier « Survie », lancé par la session de pilotage avec quatre autres chantiers ; deux lots délégués (Opus, même copie de travail, fichiers disjoints).
- **Objectif de la session** — Livrer sans Minecraft ce que le moteur et la manageuse doivent savoir de la survie (monde neuf hors Paisible).
- **Réalisé** — Conception [monde-survie.md](../monde-survie.md) (S1–S10, QS1–QS7). Lot A : `screen_vitals.py` (santé, faim, air, armure par sprites du jar), `ReaderConfig.vitals`, `WorldReading.vitals`, `metadata.vitals`, `context.observation.vitals`, chargement dans `runtime/screen_observer.py`. Lot B : `survival.py`, clés `survival`/`fighting` (`state.load_survival`, `load_fighting`), F3 `target_entity`, dégât ⇒ `uncertain` + `damage` (`Engine`), garde des buts et de `delegate_steps`, `eat` et `attack_entity` internes (`ScreenControl`). Intégration : `scripts/mc.py` pose `fighting` et `survival_limits`, repris par `Engine` ; README (section Survie).
- **Vérifications** — Simulation seulement : sur `de508fe`, pytest 3175 réussis ; après fusion de `main` (`de00ac1` puis `c62b87a` : déplacement, constructions, cassage ; conflits résolus en gardant les deux côtés, `F3Reading.target_fluid` gardé en dernier champ), ruff propre, pytest 3443 réussis (23 ignorés, 1 échec propre au worktree : `test_client_profile`), compileall et pip check OK, `git diff --check` propre. Aucun essai en jeu (consigne du chantier).
- **Décisions** — Décisions techniques S1–S10 (etat.md) ; ajouts à valider (QS5).
- **Non terminé / blocages** — Essais en jeu à faire sur `main` dans un monde en Facile (QS1) ; `hostile_targeted`, fuite, passage au catalogue v1 ; dette consignée dans etat.md.
- **Passation** — Faire trancher QS1–QS7, puis jouer la procédure d'essai de monde-survie.md.

## 2026-12-18 — Chantier « Casser, outils et récolte » (E10)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet du chantier ; deux lots délégués (Opus, worktrees) : A (outil cassé, sable et gravier, blocs de début de partie), B (but `harvest`).
- **Objectif de la session** — Rendre la récolte des ressources de début de partie prête pour la qualification en jeu, sans Minecraft.
- **Réalisé** — Lot A (`1b06cc3`) : champs additifs `held`, `held_after`, `tool_broken` de `break` ; `refilled` en solo (bloc tombé revu, recassable) ; `expected_drop` rend l'objet appris ; tests des blocs de début de partie avec des tags fictifs 1.20.6. Lot B (`72c457b`, fusion `4741874`) : but `harvest` (`column`, `connected`, outil, sûreté, référence d'inventaire de la série, ramassage final unique, apprentissage borné), `target` étendu aux blocs cassables par ajout, [monde-recolter.md](../monde-recolter.md). Intégration : `76696b9` refus `mission_required` retiré (décision du joueur) ; `97d43f0` `hold_item` lit l'inventaire principal avant `no_suitable_tool` / `item_not_found` ; schéma MCP `criteria.goal` avec `collect_drops` et `harvest` ; `docs/manager.md` complété ; procédure en jeu [10.102](../execution-ecran.md#10102-procédure-à-jouer-sur-main--outils-blocs-de-début-de-partie-et-récolte-dun-arbre).
- **Vérifications** — Simulation seulement, sur `bcb130e` (après fusion de `main`, E6.D et E12) : ruff propre, pytest 3354 réussis (28 ignorés), 1 échec propre aux worktrees (`test_client_profile`, fins de ligne), compileall, pip check, `git diff --check` propres. Aucun essai en jeu.
- **Décisions** — Techniques : `refilled` seulement en solo prouvé ; série `harvest` : apprentissage seulement si même clé et gain divisible, jamais « rien » ; `hold_item` ouvre l'inventaire avant de conclure à l'absence (déroulé déjà documenté de la barre rapide). Proposition de « fluidité du cassage » non implémentée (en attente de l'accord du joueur).
- **Non terminé / blocages** — Procédure 10.102 à jouer sur `main` ; dette listée dans etat.md (usure illisible, `settle` et chute du sable, `BREAK_SECONDS`, visée d'un bloc non déclaré, aucun déplacement dans la récolte).
- **Passation** — Jouer 10.102 avec l'accord du joueur ; si la fluidité du cassage est acceptée, l'appliquer dans `check_break` / `DropKnowledge` (`NOTHING_CONFIRMATIONS`).

## 2026-12-18 — Déplacement sur relief et recherche de ressources (E6.D), simulation

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet du chantier, lancé par la session principale ; deux lots délégués (Opus, worktrees séparés, fichiers disjoints) : A relief, eau et obstacles ; B exploration et but `find`.
- **Objectif de la session** — Rendre le déplacement prêt pour un monde naturel sans Minecraft, et permettre à la manageuse de demander de trouver une ressource.
- **Réalisé** — `d6d5d87` (lot A) : chute bornée `MAX_DROP` = 2 (`step_segment` descend de 1 à 2 blocs, refus `drop_too_high`, `drop_unproven`), blocs partiels (`PARTIAL_HEIGHTS` : tapis, lit franchis ; dalle et neige `unknown`, accroupi), blocs dangereux (`HAZARD_BLOCKS`, issue `hazard`, refus `hazard_on_path`), issue `kept` de `TerrainMap.observe`, repli borné de l'approche (`MAX_APPROACH_SETBACKS`, `MAX_APPROACH_MOVES`), itinéraires jusqu'à 64 colonnes, clé facultative `start_anywhere` (DP7). `b80a7ea` (lot B) : `explore.py`, capacité interne `scan_area`, but `find` (`parse_goal`, `FindRun`, `delegate`, schéma MCP), fluide visé lu en ajout (`F3Reading.target_fluid`). Intégration : textes du catalogue interne, docs ([deplacement.md](../deplacement.md), [manager.md](../manager.md), README `start_anywhere`), procédure d'essai [10.101](../execution-ecran.md#10101-procédure-dessai-en-jeu-du-déplacement-sur-terrain-naturel-à-jouer-sur-main), fusion de `main` (conflits additifs avec `inspect_block` résolus en gardant les deux).
- **Changements d'interface (ajouts seulement)** — Protocole v1 : but `{"kind":"find","resource","radius"?,"seconds"?}` de `delegate`, rapport `found` / `not_found` (`evidence.found`, `coverage`, `matched_by`). Configuration : clé facultative `start_anywhere` (hors `asdict(config)`). Capacités internes : `scan_area` ; `step_segment` admet une descente de 2 blocs. Carte du terrain : issues `hazard` (`classify`) et `kept` (`observe`), aucun changement de schéma de la mémoire (version 4 inchangée). Lecture F3 : champ facultatif `target_fluid`.
- **Vérifications** — Simulation seulement, après fusion de `main` : ruff propre, pytest vert sauf l'échec connu propre aux copies de travail (`test_client_profile`, fins de ligne CRLF), compileall et pip check OK, `git diff --check` propre. Aucun essai en jeu (consigne du chantier).
- **Décisions** — Techniques courantes du chef de chantier (constantes prudentes, clé DP7 facultative) ; questions au joueur dans etat.md.
- **Non terminé / blocages** — Tout reste à qualifier en jeu ; il faut un monde de qualification avec relief (question au joueur).
- **Passation** — Répondre aux questions « Déplacement sur terrain naturel » d'etat.md, préparer le monde avec relief, puis jouer la procédure 10.101 sur `main`.

## 2026-12-18 — Vérification des constructions (E12), simulation

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet du chantier, lancé par la session principale ; trois lots délégués dans la même copie de travail, fichiers disjoints : A carte, mémoire, critères, opérations (Opus), B plan de construction (Sonnet), C capacité `inspect_block` (Sonnet).
- **Objectif de la session** — Livrer sans Minecraft la connaissance des blocs posés et observés et des critères vérifiables pour une construction (abri fermé, lit, coffres, établi, four).
- **Réalisé** — `792ff8e` : conception [monde-construire.md](../monde-construire.md) (B1–B10). `b363ab7` : `block_map.py`, table `block_facts`, critères `block_at`/`volume`/`enclosure`/`structure`, opérations `blocks`, `blocks_inspect`, `build_plan` (JSON v1 et MCP), capacité interne `inspect_block`, `mc.py memory --blocks`/`--clear-blocks`, docs/manager.md.
- **Changements d'interface (tous additifs)** — Protocole v1 : opérations `blocks`, `blocks_inspect`, `build_plan`, quatre genres de critères dans `criteria_schema`, clé `block_map_error` d'un résultat (absente sans erreur). `engine.py` : `INTERNAL_RULES["inspect_block"]`, champ `inspect` du résultat, `inspect_block` ajouté à la liste des capacités internes de `permits`. `ScreenControl` : branche `inspect_block` et `inspect_report()`. Mémoire : table `block_facts`. `ManagedSession.finish`/`remember` lisent les champs `place` (`status: placed`, `target`, `item`), `break` (`status: broken`, `position`) et `inspect` : ne pas en changer la forme sans prévenir. Aucune logique de `place_block`, `break_block` ni de `terrain.py` modifiée.
- **Vérifications** — Simulation sur `b363ab7` : ruff propre, pytest 3177 réussis (28 ignorés, 1 échec propre à la copie de travail : `test_client_profile`, CRLF), compileall et pip check OK, `git diff --check` propre. Aucun essai en jeu.
- **Décisions** — Carte des blocs distincte de la carte du terrain (propriété du chantier Déplacement) ; table sans changement de `user_version` ; fait prouvé = même session et âge ≤ 600 s, sinon remémoré (jamais `confirmed` ni `unmet`) ; fait `targeted` concordant sans rafraîchissement d'un fait plus fort ; issue non prouvée d'`inspect_block` = refus après rotation, rien en attente.
- **Non terminé / blocages** — Essais en jeu (procédure de monde-construire.md) ; mise en main de l'objet avant les sous-missions de `build_plan` ; QV1, QV2.
- **Passation** — Jouer la procédure d'essai sur `main` avec l'accord du joueur.

## 2026-12-18 — Essai de pose 10.100, lots « barre pleine » et « dessin de l'icône » fusionnés

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; deux lots délégués (Sonnet, worktrees) : l'agent local choisit la case à libérer sur `hotbar_full` (QB2), et l'identification de l'objet tenu en vue de jeu par le dessin de l'icône (solution B).
- **Objectif de la session** — Premier essai en jeu de `place_block` (accord du joueur), développement en parallèle.
- **Réalisé** — Essai [10.100](../execution-ecran.md#10100-poser-une-bûche--objet-tenu-illisible-en-vue-de-jeu) : pose refusée sans entrée `held_unknown` (icône de bloc illisible sur le fond translucide de la barre). Décision du joueur : solution B (voir etat.md).
- **Fusions** — `e04f16e` (barre pleine, QB2 : refus `hotbar_full` structuré, champ additif v1 `hotbar` dans la réponse refusée de `hold_item`, relance par `goal_performer` avec `free_slot` choisi par l'agent local ou par règle, bornée par `MAX_LOCAL_ATTEMPTS`) ; `ee97236` (solution B : dessin de l'icône appris à chaque lecture de menu, ajout additif `drawings` à la calibration des icônes, identification de la barre en vue de jeu par correspondance unique ; non rétroactif : ouvrir une fois un menu où l'objet est identifié).
- **Vérifications** — En jeu : 1.20.6 vanilla, solo, monde restauré avant et après (IDENTIQUE), fichier d'arrêt non créé. Simulation sur `ee97236` : ruff propre, unittest 3128 tests OK (2 ignorés), compileall, pip check, `git diff --check` propres.
- **Décisions** — Solution B ; réponses du joueur sur QP2b, `collect` hors mission et le seuil « rien » (voir etat.md).
- **Non terminé / blocages** — Proposition de fluidité du cassage en attente d'accord ; retrait de `mission_required` ; essai de pose à refaire avec la solution B (chantier « pose de blocs »). Session arrêtée à la demande du joueur pour laisser `main` aux cinq chantiers.
- **Passation** — Le chantier « pose de blocs » branche la solution B sur `place_block` et refait l'essai (ouvrir l'inventaire une fois pour apprendre le dessin de la bûche).

## 2026-12-18 — Confirmation du cassage, essai en jeu 10.99

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet, sans délégation.
- **Objectif de la session** — Ne plus rendre incertain un cassage dont la bûche est ramassée pendant l’appui, puis refaire l’essai (accord du joueur).
- **Réalisé** — `b4afd33` : `Engine._observe_after` relit, après `break_block` seulement, une observation refusée pour le seul champ `empty_hands` illisible ou masqué (au plus 4 relectures espacées de 0,25 s, sans entrée, arrêt surveillé) ; tout autre refus inchangé. `tests/test_break_confirm_hands.py`.
- **Vérifications** — Simulation sur `b4afd33` : ruff propre, unittest 3091 tests OK (2 ignorés), compileall et pip check OK, `git diff --check` propre. En jeu (1.20.6 vanilla, solo, monde restauré, IDENTIQUE, fichier d’arrêt non créé) : [10.99](../execution-ecran.md#1099-bûche-cassée-ramassée-et-apprise).
- **Décisions** — Aucune.
- **Non terminé / blocages** — Recherche dans les colonnes voisines pas encore vue en jeu.
- **Passation** — Voir les prochaines étapes d’etat.md.

## 2026-12-18 — Ramassage dans la colonne du bloc cassé, essai en jeu 10.98

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; un lot délégué (Sonnet, worktree, deux passes).
- **Objectif de la session** — Corriger le ramassage après 10.97 puis refaire l’essai (accord du joueur).
- **Réalisé** — `1a0c0e6` : mode colonne (aller dans la colonne du bloc cassé), recherche bornée des 8 colonnes voisines (8 déplacements, 20 s, clés additives facultatives `search_moves`/`search_seconds` de `collect_drops`), indice par la barre sans menu, une seule preuve complète à la fin. Relecture : le mode colonne ne pouvait pas s’activer en jeu ; `9acc996`/`7a59613` : la carte inscrit la case cassée vide (`TerrainMap.cleared`), sol ou tête inconnus admis (marche accroupie), trou ou obstacle connus exclus, colonne refusée ⇒ suivante.
- **Vérifications** — Simulation sur `7a59613` : ruff propre, unittest 3086 OK (2 ignorés), compileall et pip check OK. En jeu (1.20.6 vanilla, solo, monde restauré, IDENTIQUE) : [10.98](../execution-ecran.md#1098-bûche-ramassée-pendant-lappui--effet-jugé-incertain).
- **Décisions** — Aucune.
- **Non terminé / blocages** — `break_block` confirmé exige à tort `empty_hands` lisible ; ramassage enchaîné et apprentissage de l’objet obtenu pas encore vus en jeu.
- **Passation** — Corriger la confirmation de `break_block` (accord du joueur), refaire l’essai.

## 2026-12-18 — Essai en jeu de la bûche après corrections

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet.
- **Objectif de la session** — Vérifier en jeu les corrections de `96faa04` (accord du joueur).
- **Réalisé** — Essai consigné en [10.97](../execution-ecran.md#1097-bûche-après-les-corrections--ramassage-enchaîné-lancé-objet-hors-de-portée).
- **Vérifications** — Minecraft 1.20.6 vanilla, solo, monde restauré avant et après (IDENTIQUE) : cassage 3,02 s (temps appris), référence lue avant l’appui, ramassage enchaîné lancé puis `drops_missing` (objet roulé à un bloc, hors de portée) ; second cassage refusé `drop_unknown` sans entrée. Fichier d’arrêt non créé.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Ramassage : se placer dans la colonne du bloc cassé et chercher de façon bornée ; apprentissage de l’objet obtenu non encore réalisé en jeu.
- **Passation** — Corriger le placement du ramassage, refaire l’essai.

## 2026-12-18 — Corrections après l’essai en jeu 10.96

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; un lot délégué (Sonnet, worktree).
- **Objectif de la session** — Corriger les trois constats de 10.96 avec la décision du joueur sur QB3b (apprendre l’objet obtenu).
- **Réalisé** — `96faa04` (avance rapide sur `main`) : table mémoire additive `drop_outcomes` et `DropKnowledge` ; refus `drop_unknown` distinct de `held_item_unknown` ; champ additif `break.drop` (`expected`/`none`/`unknown`), ramassage enchaîné sauf `none` ; avec `collect`, référence d’inventaire complète prise avant l’appui (dernière lecture valide ou lecture dédiée, refus `reference_unavailable` sans attaque) ; `Action.collect` additif.
- **Vérifications** — Simulation seulement sur `96faa04` : ruff propre, unittest 3062 OK (2 ignorés), compileall et pip check OK, fichier d’arrêt non créé.
- **Décisions** — QB3b (etat.md). Choix du lot à confirmer : « rien obtenu » utilisé après 2 observations concordantes.
- **Non terminé / blocages** — Refaire l’essai en jeu (bûche avec `require_drop: false` et `collect`, puis second cassage avec `require_drop` vrai grâce à l’apprentissage). Liens cassage → ramassage en mémoire de session seulement (16 positions).
- **Passation** — Demander l’accord du joueur pour l’essai en jeu.

## 2026-12-18 — Premier essai en jeu : casser une bûche puis ramasser

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet.
- **Objectif de la session** — Qualifier en jeu sur `main` (`1aadaf9`) `break_block` avec `collect`, accord du joueur.
- **Réalisé** — Scripts d’opérateur ignorés `prep_casser.py`, `casser_essai.py`, `ramasser_essai.py` et configuration de test `config-casser.json` (`captures/`). Essai consigné en [10.96](../execution-ecran.md#1096-casser-une-bûche-à-main-nue-puis-ramasser-premier-essai-en-jeu-de-break_block-et-collect_drops).
- **Vérifications** — Minecraft 1.20.6 vanilla, solo, monde restauré avant et après (IDENTIQUE) : refus sans entrée (F3 masqué, puis `held_item_unknown`), cassage confirmé en 3,0 s avec `require_drop: false`, ramassage délégué `drops_missing` (bûche déjà ramassée). Fichier d’arrêt non créé.
- **Décisions** — Aucune.
- **Non terminé / blocages** — QB3b devient bloquant ; à corriger : ramassage enchaîné si l’objet attendu est inconnu, référence d’inventaire prise avant le cassage.
- **Passation** — Faire trancher QB3b par le joueur, corriger les deux constats, refaire l’essai.

## 2026-12-18 — Décisions du joueur sur casser, ramasser, barre rapide et pose

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; deux lots délégués en parallèle (Sonnet, worktrees).
- **Objectif de la session** — Poser au joueur les questions ouvertes des quatre lots « agir sur le monde » et appliquer ses réponses en simulation.
- **Réalisé** — Réponses consignées dans etat.md (décisions). Lot A (casser, ramasser) : table `HARDNESS` et formule vanilla retirées, `collect` sur `break_block`, `not_broken` = `failed / action_failed` retenté par l'agent local (`delegate_steps`, 3 essais), preuve d'inventaire une fois en fin de série (`final`), gain partiel `succeeded` chiffré, sources de tags de `ScreenControl` unifiées (`df181e2`, avance rapide). Lot B (barre rapide, pose) : `hotbar_full` avec `free_slot` choisi par l'agent local, main vide par défaut si le bloc donne son objet sans outil (incassables par `#minecraft:wither_immune`), pose accroupie contre les appuis interactifs pleins (`plan_use_sneaking`), pose sans effet prouvé = échec, tags dans `placing.blocks` (`cd90a1a`). Fusion et intégration `b5ac7af` : conflits `screen_control.py` et `engine.py` résolus, pose sans effet alignée sur `failed / action_failed` pour passer par les mêmes essais.
- **Vérifications** — Simulation seulement, sur `b5ac7af` : ruff propre, unittest 3034 OK (2 ignorés), compileall et pip check OK, fichier d'arrêt non créé. Aucun lancement de Minecraft.
- **Décisions** — Voir etat.md (ligne du 2026-12-18 « Réponses du joueur sur les capacités du monde »).
- **Non terminé / blocages** — Questions QB3b, QP2b et `collect` hors mission ; retentes seulement dans `delegate` à étapes ; boucle de l'agent local ne relit pas encore `hotbar_full`. `main` non poussé.
- **Passation** — Demander l'accord du joueur pour pousser puis pour les essais en jeu sur `main` (casser, ramasser, poser, barre rapide), monde restauré avant et après.

## 2026-12-18 — Agir sur le monde : casser un bloc (worktree `monde-casser-b2e88b`)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; trois lots délégués (Sonnet).
- **Objectif de la session** — Lot 2 du chantier « agir sur le monde » : action bornée `break_block`.
- **Réalisé** — Conception [monde-casser.md](../monde-casser.md) (C1–C9, C6b « aucun progrès » demandé par la session barre rapide) ; `block_break.py`, `break_timing.py`, table `break_times` (`900a638`) ; validation de `breaking` hors de `Config` ; intégration moteur, `ScreenControl._break`, `hold_during` aux boutons de souris, `mc.py`, README (`2847b8d`) ; aligné sur `block_tools`/`hotbar` de la barre rapide (fusionnée dans `main` en cours de session) ; mon `block_tools` provisoire abandonné avant commit.
- **Vérifications** — Simulation seulement : ruff propre, pytest 2713 réussis, 28 ignorés, 1 échec préexistant du worktree (`test_client_profile`, fins de ligne), compileall et pip check OK. Aucun lancement de Minecraft.
- **Décisions** — Options prudentes, à valider par le joueur (etat.md, questions).
- **Non terminé / blocages** — Un premier lot d'intégration perdu au redémarrage de l'application, relancé. Mesures en jeu 1 à 7 à faire sur `main`.
- **Fusion** — `main` fusionné (barre rapide lot D, poser, ramasser) : conflits de `state.py`, `engine.py`, `screen_control.py` résolus en gardant les deux côtés ; un `return` perdu dans `effect_proven` rétabli. pytest 2928 réussis après fusion.
- **Passation** — Qualifier en jeu avec l'accord du joueur (monde de qualification avec blocs cassables) ; brancher `hold_item {for_block}` avant `break_block` dans les sous-missions ; `collect_drops` lit `break.position`/`expected_drop`.

## 2026-12-18 — Agir sur le monde : barre rapide et objet tenu (worktree `pillow-png-c8d56a`, branche `claude/monde-barre-rapide-dbe666`)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet du lot ; quatre lots délégués (Sonnet).
- **Objectif de la session** — Lire la barre rapide, choisir une case, tenir un objet ou l’outil adapté à un bloc ; interface publiée tôt pour les lots casser, poser et ramasser.
- **Réalisé** — Interface ([monde-barre-rapide.md](../monde-barre-rapide.md)) fusionnée dans `main` dès `d35c7b3`, puis lots A à C (`08280c2`, `496cc37`). Lot A : `block_tools` (pur) et `runtime/tag_files` (tags `mineable`, `needs_*`, `incorrect_for_*`, outils). Lot B : `hotbar.read_hotbar`, publié dans `ScreenRead.hotbar`/`WorldReading.hotbar`. Lot C : `plan_hotbar_select`, capacité interne `select_hotbar`. Lot D (`b965a3e`) : `plan_hold`, capacité interne `hold_item` (barre, ou menu d’inventaire puis `split_slots`, fermeture, sélection). Le lot D a été relancé après une interruption de l’application.
- **Vérifications** — Simulation seulement, sur `81e2ffd` (fusion de `main`) : ruff propre, pytest 2853 réussis (28 ignorés), 1 échec propre au worktree (`test_client_profile`, déjà constaté), compileall, pip check et `git diff --check` propres. Aucun essai en jeu.
- **Décisions** — etat.md (2026-12-18, barre rapide) ; questions QB1–QB3.
- **Non terminé / blocages** — Identification des icônes de la barre en vue de jeu ; échange quand la barre est pleine ; qualification en jeu (liste dans la doc).
- **Passation** — Mesures en jeu de [monde-barre-rapide.md](../monde-barre-rapide.md#mesures-en-jeu-à-faire-plus-tard-sur-main), sur `main`, avec l’accord du joueur.

## 2026-12-18 — Agir sur le monde : poser un bloc (worktree `monde-poser-6147db`)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet du lot 4 ; développement délégué à Sonnet (P1 ; P2 interrompu par un redémarrage de l'application et terminé par le chef de projet).
- **Objectif de la session** — Capacité bornée `place_block` : poser l'objet tenu dans une case autorisée par la session, en simulation.
- **Réalisé** — Conception [monde-poser.md](../monde-poser.md) (P1–P10, `2ce5415`). `src/minecraftia/block_place.py` et `tests/test_block_place.py` (`fb206b3`) : permission `placing` (défaut : rien), géométrie (face calculée par le rayon : F3 ne donne pas la face en 1.20.6), choix de l'appui (plein, non interactif, face visible de l'œil, carte du terrain), contrôles (objet tenu, joueur dans la case, portée, gravité, fluide connu), une impulsion `key.use`, preuve par lecture réduite de F3 (bloc et identifiant) et baisse de la quantité tenue ; `place_absent`/`place_unproven` sans seconde pose. Intégration (`5f79649`) : `RULES["place_block"]` (catalogue v1, ajout), `permits` selon la permission du backend, `plan_observed`/`verify_observed`/`confirm`, `Config.load` valide `placing` hors de `Config`, `ScreenControl` (refus avant entrée, visée par `look_by`, plan `plan_place_block` dans `screen_actions`, preuve en réconciliation), `prepare_screen_control` charge la permission ; tests `test_block_place_engine.py`, deux tests de catalogue complétés par ajout. README et etat.md (`509530f`).
- **Vérifications** — Simulation seulement, sur `509530f` : ruff propre, pytest 2618 réussis, 28 ignorés, 1 échec préexistant (`test_client_profile::test_required_action_absent_or_unrecognized`, identique sur `0408cd5`), compileall OK, pip check OK, `git diff --check` propre, fichier d'arrêt non créé. Aucun essai en jeu.
- **Décisions** — Techniques du lot (etat.md, 2026-12-18) ; questions QP1–QP4 au joueur.
- **Fusion** — `main` fusionné deux fois : barre rapide (`1c6ee2f`, conflits de `screen_control.py` résolus en gardant `select_hotbar` et `place_block`), puis ramasser (conflits de `state.py`, etat.md et journal résolus en gardant les deux lots). `held_item` branché sur la barre (`block_place.held_from_hotbar`, main principale de `ScreenRead.hotbar` de la même lecture), tests ajoutés.
- **Non terminé / blocages** — En vue de jeu, une icône non identifiée de la barre (fond translucide) fait refuser la pose (`held_unknown`) ; `hold_item` (ramener l'objet en main) n'est pas livré : l'objet doit déjà être en main.
- **Passation** — Mesures en jeu de monde-poser.md (avec l'accord du joueur, sur `main`) ; questions QP1–QP4.

## 2026-12-18 — Agir sur le monde : ramasser les objets tombés (worktree `monde-ramasser`)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; deux chantiers délégués (Sonnet).
- **Objectif de la session** — Lot « ramasser » du chantier « agir sur le monde » (décision du joueur du 2026-12-18), en simulation seulement.
- **Réalisé** — Conception [monde-ramasser.md](../monde-ramasser.md) (`d704b6d`). R1 : `collect_drops.py` (validation, place, rangement prévu vanilla, boîte de ramassage, jugement du gain, réglages), `collect_run.py` (`CollectRun`, but `collect_drops` délégable par `delegate`), `parse_goal`, `run_goal`, `delegate_goal`, `route.next_move(arrive=…)`, validation de la clé `collect_drops` dans `Config.load` (hors `asdict`), réglages transmis par `mc.py`. R2 : `runtime/screen_inventory.py` et `ScreenGoalEnv.read_player` (menu du joueur ouvert par `key.inventory`, lu, refermé par Échap, chaque étape prouvée). Tests `test_collect_drops`, `test_collect_run`, `test_screen_inventory`. Agent R1 interrompu par un redémarrage, relancé et terminé.
- **Vérifications** — Simulation sur `d704b6d` + ce travail : ruff propre, pytest 2658 réussis (28 ignorés), 1 échec propre au worktree (`test_client_profile`, réussi dans l’arbre principal), compileall et pip check OK. Aucun essai en jeu.
- **Décisions** — Prudentes, à valider par le joueur (QR1–QR4 dans etat.md).
- **Fusion** — `main` fusionné (`5daf02c`, barre rapide lots A–C, sans conflit) ; `read_player("hotbar")` branché sur `minecraftia.hotbar` (sans entrée), tests adaptés. Après fusion : pytest 2738 réussis (même échec propre au worktree).
- **Non terminé / blocages** — `break_block` à aligner après fusion de `monde-casser` ; qualification en jeu R3.
- **Passation** — Après fusion de `monde-barre-rapide` et `monde-casser` : adaptateur de la barre (`PlayerReading` source `hotbar`, main secondaire lue) et alignement de `request_from_break` ; puis mesures R3.

## 2026-12-18 — Décodage et encodage PNG par Pillow (worktree `pillow-png-c8d56a`)

- **Agent / modèle** — Claude Code (Opus 5.5), session déléguée par le chef de projet.
- **Objectif de la session** — Remplacer le décodeur PNG (≈ 140 lignes), les deux encodeurs PNG et les générateurs de PNG valides des tests par Pillow, sans changer les pixels rendus.
- **Réalisé** — `requirements.txt` : `pillow==13.0.0` ; `pyproject.toml` : `pillow>=13,<14`. `runtime/client_files.py` : `decode_png` vérifie toujours lui-même signature, sommes de contrôle de tous les blocs (Pillow ne contrôle pas celle des `IDAT`), `IHDR`/`IEND`, `MAX_PNG_BYTES` et `MAX_PNG_PIXELS` avant Pillow, indépendamment de `Image.MAX_IMAGE_PIXELS` et `ImageFile.LOAD_TRUNCATED_IMAGES` ; décodage complet par `load()`, toute erreur de Pillow devient `Uncertain`. Palette absente ou indice hors palette toujours refusés (Pillow les tolère). Contournement d’un défaut de Pillow 13 : un `tRNS` de palette `00 0a` est réduit à « entrée 0 transparente » (regex terminée par `$`, qui accepte un `\n` final) ; l’alpha est donc construit depuis le bloc `tRNS` lu par le code (cas réel : `item/pink_petals.png` de 1.20.6). `_unfilter` et `_unpack_bits` supprimés. `runtime/win_capture.py` (`Frame.save`) et `runtime/screen_control.py` (`write_png`, hors périmètre initial, même encodeur maison) écrivent par Pillow. `Frame.resize_to_width` gardé : le plus proche voisin de Pillow échantillonne au centre des pixels et changerait le résultat. Tests : générateur de `test_screen_text.py` gardé (filtres, profondeurs, fichiers corrompus), corrigé pour les lignes 16 bits ; `test_screen_templates.py` fabrique ses PNG valides avec Pillow ; `test_session.py` relit la capture écrite.
- **Changements de comportement** — Acceptés désormais : PNG entrelacés (Adam7), 16 bits (octet de poids fort), gris 1/2/4 bits avec `tRNS` (ignorée, comme déjà en 8 bits). Les tests qui exigeaient leur refus vérifient maintenant leur décodage ; ajout de refus testés : `IEND` absent, flux compressé tronqué à sommes exactes, filtre inconnu.
- **Vérifications** — Simulation seulement. ruff propre ; pytest 2583 réussis, 28 ignorés, 1 échec préexistant (`test_client_profile::test_required_action_absent_or_unrecognized`, identique sur `89b1355` inchangé) ; compileall OK ; pip check OK. Comparaison ancien / nouveau décodeur : 3 349 PNG (jar vanilla 1.20.6 et `captures/`), pixels identiques. Aucun essai en jeu.
- **Performances (avant / après, même machine, `time.perf_counter`, médianes)** — `decode_png` : `ascii.png` 128 × 128 4,07 → 0,40 ms ; textures 16 × 16 0,01-0,09 → 0,03-0,07 ms (Pillow plus lent sur les plus petites, surcoût fixe ≈ 0,02 ms) ; les 602 textures `item/` 37 → 49 ms ; capture réelle 1888 × 757 25 → 19 ms. `Frame.save` : 1920 × 1080 synthétique 61 → 57 ms, 2752 × 1104 synthétique 99 → 108 ms (fichiers ≈ 1,8 fois plus gros sur ces trames bruitées), capture réelle 1888 × 757 52 → 44 ms (taille équivalente). Démarrage : `PIL`, `PIL.Image` et `PngImagePlugin` ≈ 41 ms (`-X importtime`, médiane de 7 processus ; écart non mesurable par chronométrage de processus entiers, bruit ± 40 ms), plus ≈ 30 ms au premier `decode_png` (chargement des greffons de Pillow).
- **Décisions** — Pillow retenu pour les PNG seulement (etat.md, 2026-12-18).
- **Non terminé / blocages** — Rien. Pillow est installé dans le `.venv` de l’arbre principal.
- **Passation** — Fusionner la branche ; à la montée de version de Pillow, revérifier le défaut `tRNS` (test `test_color_types`).

## 2026-12-18 — Nuit : heure exacte en solo, joueur sur serveur, préférence de mission

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; développement Sonnet.
- **Objectif de la session** — Implémenter les décisions du joueur sur la nuit (solo, serveur, mission).
- **Réalisé** — Commité par une autre session dans `4f27e74` (travail de cette session, non commité à ce moment) : mesure en jeu 10.94 (la pause écrit `DayTime` dans `level.dat` dans la seconde, temps figé pendant la pause ; pas besoin de quitter la partie) ; `level_time.py`, `day_sync.py`, `ScreenControl.sync_day_from_save` (solo prouvé par `pause_stops_time`, Échap prouvé, attente bornée, origine `level_dat`, sortie de pause, commande `day-sync`) ; pas `day_sync` au démarrage d'un but en solo quand l'heure est inconnue (`pause_left_open` si la pause peut être restée ouverte) ; sur serveur, `night_player_decision` (ni le modèle ni le code ne tranchent) ; préférence `night` (`ask`/`sleep`/`continue`) de la mission par `mission_create` et `mission_plan`, gardée dans le JSON de mission (`initial_night`), relance sans nouvelle question ; `ScreenManagedSession.mission_create` accepte `night`. Cause du fichier d'arrêt vide des suites de tests trouvée et corrigée par l'autre session (`eda6039`, `TestSessionMonitorProcess`).
- **Vérifications** — Minecraft 1.20.6 vanilla solo (FTB, monde restauré, IDENTIQUE) : mesure 10.94. Simulation sur `00ae90b` : ruff propre, unittest 2620 OK (2 ignorés, suite allégée par l'autre session), compileall et pip check OK, aucun fichier d'arrêt créé.
- **Décisions** — Joueur : réponse de nuit gardée au niveau de la mission ; le reste au 2026-12-17.
- **Essai en jeu (accord du joueur)** — [10.95](../execution-ecran.md#1095-heure-lue-au-démarrage-dun-but-et-nuit-réglée-par-la-mission) : vanilla 1.20.6 solo, monde restauré avant et après (IDENTIQUE). Heure inconnue → `day_sync` (tick 1659 ±10) puis coffre en 13,2 s ; nuit (tick 12868) avec `night: continue` → poursuite sans question, coffre en 13,1 s.
- **Non terminé / blocages** — `ask`/`sleep` en jeu, `pause_left_open` réel, serveur et moddé non qualifiés.
- **Passation** — Pousser sur accord du joueur.

## 2026-12-18 — Mémoire virtuelle épuisée par les tests parallèles

- **Agent / modèle** — Claude Code (Opus 5.5).
- **Objectif de la session** — Signalement du joueur : erreurs `0xc000012d` (`STATUS_COMMITMENT_LIMIT`) d’autres applications depuis le passage à pytest-xdist.
- **Réalisé** — Cause mesurée : `import numpy` réserve ≈ 750 Mo par processus (OpenBLAS, un tampon par cœur sur 32 cœurs), alors que le projet ne fait aucune algèbre linéaire ; 5 lancements simultanés de sessions d’agents (jusqu’à 12 processus chacun), bloqués depuis plus d’une heure, laissaient 1,1 Go libre sur 53,6. Ces lancements ont été arrêtés avec l’accord du joueur. `tests/conftest.py` et `src/minecraftia/__init__.py` fixent `OPENBLAS_NUM_THREADS=1` par défaut (une valeur déjà présente dans l’environnement est respectée) : import de numpy à 16 Mo.
- **Vérifications** — Simulation, arbre principal : suite complète avec 12 processus en 48 s, pointe cumulée 3,9 Go (contre ≈ 750 Mo de plancher par processus auparavant) ; 4 échecs `test_manager`/`test_protocol` identiques sans ce changement (travail non commité d’une autre session). ruff propre sur les fichiers modifiés.
- **Décisions** — `--maxprocesses 12` conservé : la cause était le plancher de numpy, pas le nombre de processus.
- **Non terminé / blocages** — Rien de commité : l’arbre contient le travail non commité d’autres sessions.
- **Passation** — Commiter `tests/conftest.py`, `src/minecraftia/__init__.py` et cette entrée seuls.

## 2026-12-18 — Allègement de test_sub_missions et test_goal_choices

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet.
- **Objectif de la session** — Décision du joueur : traiter les candidats de l’audit restés en attente dans les fichiers de l’autre session (commitée depuis).
- **Réalisé** — `test_sub_missions.py` : assertion tautologique corrigée (le test du fichier d’arrêt compte désormais les entrées au moment où l’arrêt est posé) ; annulations couvertes par `test_goals` retirées (table, vue de jeu, pile portée, preuve manquante, répétition), ainsi que la fermeture ratée d’un but bloqué et le coffre resté ouvert (couvert par le sous-test de l’origine) ; visée fondue dans le test de cuisson, reprise lue fondue dans le redémarrage ; seuls quatre scénarios représentatifs (`CoreScenarios` : but complet, annulation puis reprise, `recipe`, erreurs) rejoués en MCP, les autres en JSON seulement. `test_goal_choices.py` : nuit sans agent et relance après réponse retirées (couvertes) ; six refus `NoChoice` en un test à sous-tests. Gardés : `test_continue_lets_the_goal_proceed` (seul à vérifier le contexte passé au modèle), les refus de reprise `carried_stack`/`observation_unavailable` (voie de reprise distincte). 2618 → 2582 tests.
- **Vérifications** — Simulation : ruff propre, pytest 2582 OK (2 ignorés) deux fois ≈ 31 s, compileall et pip check OK.
- **Décisions** — Néant.
- **Non terminé / blocages** — Candidats à risque moyen des autres fichiers (voir l’audit).
- **Passation** — Néant de particulier.

## 2026-12-18 — Allègement des tests appliqué

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; quatre chantiers délégués (Sonnet), chacun dans son worktree.
- **Objectif de la session** — Décision du joueur : appliquer l’audit (défauts, factorisation, suppressions à risque faible), hors fichiers d’une autre session.
- **Réalisé** — Quatre branches fusionnées dans `main` (`44ac583`, `24cb007`, `ac9c744`, `5b9deb2`) : 72 tests retirés ou fusionnés (2 692 → 2 620 collectés), `tests/` de 38 822 à 38 373 lignes ; bancs communs `screen_fixtures.screen_inputs` et `TARGET`, `reader_fixtures.py`, `icon_fixtures.learned_reader`, `manager_support.py`, `cli_support.py` ; `__main__` replacés en fin de fichier ; assertions sans effet corrigées ; impressions `[mesure]` retirées ; lectures des rejeux réels mises en cache. Gardés malgré l’audit, après relecture : `test_engine_screen.py:975`, quelques fusions de `test_mc_screen_session`, `test_sleep_sky`, `test_goals` (bancs différents), le remplacement des helpers d’infobulle (rendus différents au pixel). **Défaut trouvé à l’intégration** : `TestSessionMonitorProcess` armait le vrai moniteur avec une échéance passée (`123.0`) ; sous charge, le moniteur déclenchait l’arrêt d’urgence et posait le vrai `runtime/.minecraft-control-stop`, ce qui faisait ensuite refuser (`stopped`) les parcours `json`/`mcp` de `test_manager` et `test_protocol` (constat attribué à tort, le 2026-12-17, au travail d’une autre session). Échéance lointaine désormais ; fichier d’arrêt posé par les tests retiré de l’arbre principal. `RealPotionReplayTests` reprend aussi `_read` (cache des rejeux).
- **Vérifications** — Simulation, arbre principal avec captures locales : ruff propre, pytest 2618 OK (2 ignorés) trois fois de suite ≈ 31 s, compileall et pip check OK ; fichier d’arrêt non recréé. Aucun essai en jeu.
- **Décisions** — Néant de nouveau.
- **Non terminé / blocages** — Candidats à risque moyen non appliqués ; candidats de `test_sub_missions.py` (dont l’assertion tautologique `:460`) et `test_goal_choices.py` à reprendre maintenant que l’autre session a commité. Le moniteur réel lit toujours la vraie touche F8 pendant ce test.
- **Passation** — Voir [l’audit](audit-tests-2026-12.md) pour les candidats restants.

## 2026-12-18 — Audit de redondance des tests

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; quatre audits délégués (Sonnet), en lecture seule.
- **Objectif de la session** — Demande du joueur : mesurer ce que la suite contient de redondant.
- **Réalisé** — [Rapport d’audit](audit-tests-2026-12.md) : ≈ 65 suppressions et ≈ 50 fusions possibles, ≈ 900 lignes (2 à 3 %) ; la suite n’est pas gonflée de doublons. Leviers plus rentables : factoriser les bancs recopiés (≈ 200 à 250 lignes), quelques gains de temps. Défauts relevés, dont une assertion tautologique dans `test_sub_missions.py:460` et des `if __name__ == "__main__"` au milieu de trois fichiers.
- **Vérifications** — Échantillon revérifié par lecture (doublon `test_engine_screen.py:833` / `test_screen_control.py:1253`, tautologie, `__main__`). Aucun test modifié ni lancé pour l’audit.
- **Décisions** — Aucune : application des candidats soumise au joueur.
- **Non terminé / blocages** — Les candidats de `test_sub_missions.py` et `test_goal_choices.py` attendent la fin de la session qui modifie ces fichiers.
- **Passation** — Appliquer d’abord les suppressions à risque faible et les défauts, fichier par fichier, en lançant le test couvrant avant et après.

## 2026-12-17 — Suite de tests accélérée (5 min → 40 s)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet.
- **Objectif de la session** — Question du joueur sur le volume des tests (≈ 37 800 lignes pour ≈ 31 600 de code, 2 606 tests, 5 min) ; décision du joueur : accélérer d’abord, l’audit de la redondance entre couches viendra ensuite.
- **Réalisé** — Profil : un quart du temps en attentes réelles (tests de bout en bout datés par `time.monotonic`, conservés tels quels), le reste surtout dans le dessin des trames fictives. `tests/screen_fixtures.py` : glyphes dessinés par segments horizontaux, fond des cases de la barre mélangé par tables (`bytes.translate`), rendu identique au pixel près (empreinte comparée à l’ancien code). `tests/test_screen_hover.py` : fond bruité mis en cache par graine. Lancement parallèle par `pytest` + `pytest-xdist` (`--dist loadscope`, au plus 12 processus) et `pytest-timeout` (300 s), configurés dans `pyproject.toml`, épinglés dans `requirements-dev.txt` ; `.pytest_cache/` ignoré. Commandes de vérification mises à jour dans AGENTS.md et le README. Règle des dépendances assouplie dans AGENTS.md (décision du joueur). Un premier lanceur maison (`concurrent.futures`) a été abandonné : saturation mémoire à 32 processus puis blocage inexpliqué d’un processus.
- **Vérifications** — Simulation, checkout propre de `f1018b6` avec ces changements : ruff propre ; pytest et unittest collectent les mêmes 2 606 tests ; pytest 32 s ; compileall et pip check OK. Le checkout propre n’a pas les fichiers locaux ignorés : `test_client_profile` y échoue aussi en série et 26 tests de trames réelles y sont ignorés. Arbre principal : 39 s, 4 échecs (`test_manager`, `test_protocol`) dus au travail non commité d’une autre session (ils passent sur le checkout propre).
- **Décisions** — Joueur : dépendances reconnues et fiables ajoutables sans accord préalable ; accélération avant l’audit.
- **Non terminé / blocages** — Travail non commité d’une autre session dans l’arbre principal (heure par `level.dat`, `day_sync`), non touché, non commité ici. Audit de la redondance entre couches (fonction pure → moteur → session → parcours JSON/MCP) à faire.
- **Passation** — Lancer les vérifications par `python -m pytest` ; `-n 0` pour la série. Proposer l’audit au joueur.

## 2026-12-17 — Heure du jeu gardée dans la mémoire du monde

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; développement Sonnet.
- **Objectif de la session** — Reprendre l'heure estimée au démarrage suivant (décision du joueur : missions de plus d'une nuit).
- **Réalisé** — Table additive `day_clock` (une ligne par monde, créée à la première écriture, `user_version` inchangée) via `memory.DayClockStore` ; `DayClock` écrit au plus toutes les 30 s (ou au changement d'origine, de mode ou de session), efface la ligne quand la base est abandonnée, et reprend au démarrage en élargissant la borne haute de 20 ticks par seconde murale (rien au-delà de `max_half_width`, horloge qui recule, mode solo/serveur différent). `DayEstimate.origin` (`wake` / `restored`, additif dans `context.observation.day_clock`). `sleep` : une base reprise ne dispense jamais du regard levé. Branchement dans `ManagedSession`. Tests `test_day_memory.py` (17), `test_sleep_sky.py` (+1). Docs README, fabrication-cuisson (E8.4), manager.
- **Vérifications** — Simulation : ruff propre, unittest 2606 OK (2 ignorés ; le diff des tests par module contre `cfacb44` ne montre que les 18 ajoutés), compileall et pip check OK, git diff --check propre.
- **Décisions** — Joueur : heure gardée en mémoire ; en solo, sauvegarde et relance permises pour lire `DayTime` de `level.dat` ; sur un serveur, la nuit se règle avec le joueur ; jamais la mémoire du processus Java.
- **Non terminé / blocages** — Avec `max_half_width` = 1200 ticks, la reprise ne vaut qu'environ 2 minutes murales : utile pour des relances rapprochées, pas entre deux missions espacées. Lecture de `level.dat` en solo et nuit sur serveur : lots à venir. Aucun essai en jeu.
- **Passation** — Qualifier en jeu quand le jeu écrit `DayTime`, puis le lot `level.dat`.

## 2026-12-17 — Fusion du déplacement dans main

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet.
- **Objectif de la session** — Demande du joueur : revenir sur l’arbre principal avant la mission complète.
- **Réalisé** — Branche `deplacement` fusionnée dans `main` ; conflits résolus (imports de `goals.py`, sections d’`execution-ecran.md` et journal) ; sections du déplacement renumérotées 10.85 à 10.93 (main avait ajouté 10.83 et 10.84), renvois mis à jour dans le code, les tests et la documentation.
- **Vérifications** — Simulation sur le résultat de la fusion : ruff propre, unittest 2588 tests OK (2 ignorés), compileall OK, pip check OK. Aucun essai en jeu.
- **Décisions** — Néant.
- **Non terminé / blocages** — Rien de poussé ; le worktree `deplacement` est conservé.
- **Passation** — Mission complète par une manageuse MCP réelle (claude -p + agent local), sommeil compris, depuis main.

## 2026-12-17 — Sous-missions de bout en bout avec déplacement (worktree `deplacement`)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet.
- **Objectif de la session** — Demande du joueur : mission de bout en bout pilotée par la manageuse, avec déplacement.
- **Réalisé** — Essai en jeu de deux sous-missions (fabrication, cuisson avec dépôt) vers des stations éloignées. Deux défauts corrigés : visée refusée par un mur inconnu (le bloc visé est appris, l’approche reprend jusqu’à une colonne d’où la station est visible : `route.visible`, `ScreenControl._learn_obstruction`, `GoalRun.station`) ; demi-bloc franchi pris pour une chute (`terrain.same_floor`, surveillance, `prove_segment`, `verify_walk`, itinéraire). Tests ajoutés dans `test_route.py` et `test_screen_walk.py`.
- **Vérifications** — Simulation : ruff propre, unittest 2487 tests dont le même échec hors périmètre (CRLF du worktree, `test_client_profile`), 28 ignorés. Minecraft 1.20.6 vanilla, FTB, solo ([10.93](../execution-ecran.md#1093-sous-missions-de-bout-en-bout-avec-déplacement)) : 5 entonnoirs en 30,6 s et 8 lingots déposés en 122,9 s ; monde restauré IDENTIQUE.
- **Décisions** — Un demi-bloc (≤ 0,6 bloc) sur un même plancher n’est ni une chute ni une montée ; depuis un demi-bloc, tronçons seulement.
- **Non terminé / blocages** — Manageuse MCP réelle avec agent local sur cette scène, sommeil en mission, dalle, départ hors de l’origine ; branche non fusionnée ni poussée (main garde 4 fichiers non commités qui touchent `goals.py`).
- **Passation** — Mission complète par une manageuse MCP réelle (claude -p + agent local), sommeil compris.

## 2026-12-17 — Marche d’un bloc : montée et descente (worktree `deplacement`)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet.
- **Objectif de la session** — Demande du joueur : montées d’un bloc.
- **Réalisé** — Mesures en jeu du saut et de la descente ; capacité interne `step_segment` (`engine.py`), `StepMonitor`/`prove_step` (`screen_walk.py`), `ScreenWalker.step`, `ScreenControl._step` ; itinéraire à plusieurs hauteurs (`route.next_move`) employé par `GoalRun.station` ; correctif de `TerrainMap.walked` (sol déduit seulement sous un corps à une colonne). Tests `tests/test_step_segment.py`.
- **Vérifications** — Simulation : ruff propre, unittest 2481 tests dont le même échec hors périmètre (CRLF du worktree, `test_client_profile`), 28 ignorés, compileall et pip check OK. Minecraft 1.20.6 vanilla, FTB, solo ([10.92](../execution-ecran.md#1092-marche-dun-bloc--montée-par-saut-et-descente-step_segment)) : montée 5/5 identique, descente réglée ; coffre ouvert par le but après une montée (2 passes) et après une descente (2 passes) ; monde restauré IDENTIQUE.
- **Décisions** — `step_segment` interne distinct de `walk_segment` (paramètre `to` à trois coordonnées, protocole v1 inchangé) ; jamais de descente vers un sol inconnu ; marche d’un bloc seulement de côté (pas en diagonale).
- **Non terminé / blocages** — Demi-blocs (dalle, lit), départ hors de l’origine, mission de bout en bout ; branche non fusionnée ni poussée.
- **Passation** — Mission de la ferme à fer de bout en bout par la manageuse, avec déplacement.

## 2026-12-17 — Balayage du regard à l’arrêt (DP2, worktree `deplacement`)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet.
- **Objectif de la session** — Demande du joueur : balayage du regard pour apprendre plusieurs cases à l’arrêt.
- **Réalisé** — `ScreenControl._sweep` après un arrêt `path_blocked` (six regards, lecture réduite, sondes). Correctif de `screen_menus` : boutons non classés avec curseur système masqué = vue de jeu (paroi de pierre prise pour un menu). Tests `SweepTests`, `test_screen_menus`.
- **Vérifications** — Simulation : ruff propre, unittest 2466 tests dont le même échec hors périmètre (CRLF du worktree, `test_client_profile`), 28 ignorés, compileall et pip check OK. Minecraft 1.20.6 vanilla, FTB, solo ([10.91](../execution-ecran.md#1091-balayage-du-regard-à-larrêt-contre-un-obstacle-dp2-du-déplacement)) : mur inconnu 40 s (au lieu de 47), mur connu 17 s sans heurt (au lieu de 38) ; variante à dix regards écartée ; monde restauré IDENTIQUE.
- **Décisions** — Six directions (±30°, ±55°, ±80°, tangage 12°) ; le classifieur s’appuie sur la souris capturée pour écarter un faux menu (changement de lecture partagée, à signaler au joueur).
- **Non terminé / blocages** — Montées par saut, mission de bout en bout ; branche non fusionnée ni poussée.
- **Passation** — Montées d’un bloc (touche de saut à qualifier), puis mission de la ferme à fer de bout en bout.

## 2026-12-17 — Contournement par itinéraire sur la carte (DP2, worktree `deplacement`)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet.
- **Objectif de la session** — Demande du joueur : contournement par plus court chemin sur la carte.
- **Réalisé** — `src/minecraftia/route.py` (A*, prochain tronçon dégagé) ; `GoalRun.station` l’utilise avec la carte de la session (`ScreenGoalEnv.terrain`), un tronçon sans avance toléré une fois ; `screen_walk.swept_columns` partagé. Tests `tests/test_route.py`.
- **Vérifications** — Simulation : ruff propre, unittest 2455 tests dont le même échec hors périmètre (CRLF du worktree, `test_client_profile`), 28 ignorés, compileall et pip check OK. Minecraft 1.20.6 vanilla, FTB, solo ([10.90](../execution-ecran.md#1090-contournement-dun-obstacle-par-itinéraire-sur-la-carte-dp2-du-déplacement)) : coffre ouvert derrière un mur inconnu (47 s) puis connu en partie (38 s), aucun effet incertain ; monde restauré IDENTIQUE.
- **Décisions** — Colonne inconnue permise à coût 1,5 (marche accroupie) ; pas de montée (même hauteur) ; deux tronçons sans avance consécutifs arrêtent le but.
- **Non terminé / blocages** — Balayage à l’arrêt (contournement case par case aujourd’hui), montées, mission de bout en bout ; branche non fusionnée ni poussée.
- **Passation** — Balayage du regard à l’arrêt, puis montées par saut.

## 2026-12-17 — Approche d’une station (N3, worktree `deplacement`)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet.
- **Objectif de la session** — Demande du joueur : continuer avec `navigate` vers une station.
- **Réalisé** — `src/minecraftia/approach.py` ; `GoalRun.station` (`goals.py`) utilise `walk_segment` hors de portée quand l’environnement l’offre (`ScreenGoalEnv.walk_offered`), sinon l’ancien `navigate` ; arrêt `path_blocked` sans avance. Tests `tests/test_approach.py`.
- **Vérifications** — Simulation : ruff propre, unittest 2445 tests dont le même échec hors périmètre (CRLF du worktree, `test_client_profile`), 28 ignorés, compileall et pip check OK. Minecraft 1.20.6 vanilla, FTB, solo ([10.89](../execution-ecran.md#1089-approche-dune-station-par-le-but-n3-du-déplacement)) : coffre déclaré ouvert par le but depuis deux directions (tronçon, visée, ouverture confirmés) ; une montée sur un bloc non plein classée incertaine ; monde restauré IDENTIQUE.
- **Décisions** — `navigate` (protocole v1) inchangé : l’approche est planifiée dans le but, par la capacité interne `walk_segment`. Attention à la fusion : `goals.py` et `tests/test_goals.py` ont des changements non commités dans `main` (annulation qui referme le menu), hors de cette branche.
- **Non terminé / blocages** — Contournement et montées, démarrage hors de l’origine, mission de bout en bout par la manageuse ; branche non fusionnée ni poussée.
- **Passation** — DP2 (plus court chemin sur la carte) puis mission de la ferme à fer de bout en bout.

## 2026-12-17 — `walk_segment` exposé au moteur, regard tourné (N2, worktree `deplacement`)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet.
- **Objectif de la session** — Demande du joueur : exposer la marche au moteur et tourner le regard.
- **Réalisé** — Capacité interne `walk_segment` (`engine.py` : règle, préconditions `plan_walk_segment`, vérification `verify_walk`), exécution au backend écran (`ScreenControl._walk` : carte, `look_by`, `ScreenWalker`, `effect_proven`), carte du terrain de session. Correctifs issus de l’essai : Maj tenu 0,6 s accroupi, case de départ quittée, lecture isolée illisible tolérée 0,2 s. Tests `tests/test_walk_segment.py`.
- **Vérifications** — Simulation : ruff propre, unittest 2434 tests dont le même échec hors périmètre (CRLF du worktree, `test_client_profile`), 28 ignorés, compileall et pip check OK. Minecraft 1.20.6 vanilla, FTB, solo ([10.88](../execution-ecran.md#1088-tronçon-de-marche-par-le-moteur-walk_segment-n2-du-déplacement)) : 8 tronçons par `Engine.propose`, deux passes identiques après correctif ; une chute dans la fosse avant correctif (classée incertaine par le moteur) ; monde restauré IDENTIQUE.
- **Décisions** — `walk_segment` interne (protocole v1 inchangé, `walk ms` non qualifié à l’écran) ; accroupi sur terrain inconnu ; regard baissé de 35° pendant la marche.
- **Non terminé / blocages** — Corrections de cap, plafond de cadence, carte enregistrée en mémoire en session, balayage, N3 ; branche non fusionnée ni poussée.
- **Passation** — N3 : `navigate` découpé en tronçons vers une station, puis `target`.

## 2026-12-17 — Marche continue surveillée (N2, worktree `deplacement`)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet.
- **Objectif de la session** — Demande du joueur : continuer avec la marche surveillée.
- **Réalisé** — `src/minecraftia/screen_walk.py`, `ScreenInputs.hold_during` (`runtime/screen_control.py`), `runtime/screen_walk.py` ; tests `tests/test_screen_walk.py` (marche simulée avec physique mesurée : mur, bord, chute, perte de focus, maintien invalide). Calibration de glissade mesurée en jeu.
- **Vérifications** — Simulation : ruff propre, unittest 2420 tests dont le même échec hors périmètre (CRLF du worktree, `test_client_profile`), 28 ignorés, compileall et pip check OK. Minecraft 1.20.6 vanilla, FTB, solo ([10.87](../execution-ecran.md#1087-marche-continue-surveillée-n2-du-déplacement)) : ligne droite debout prouvée 3/3 à 0,04 bloc, mur `path_blocked`, fosse accroupi arrêt au bord sans chute (2/2), accroupi prouvé ; monde restauré IDENTIQUE.
- **Décisions** — Arrêt constaté sur une fenêtre de 0,15 s (la fin de glissade est trop lente pour deux lectures voisines) ; `move_max_seconds` 12 s ; accroupissement relâché seulement après l’arrêt constaté.
- **Non terminé / blocages** — `walk` non exposé au moteur ; regard non tourné automatiquement ; branche non fusionnée ni poussée.
- **Passation** — Exposer le tronçon au moteur (validation, journal, qualification), tourner le regard vers le tronçon par `screen_aim`, puis N3.

## 2026-12-17 — Carte du terrain et mémoire version 4 (N1, worktree `deplacement`)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet.
- **Objectif de la session** — Demande du joueur : carte du terrain et migration de la mémoire.
- **Réalisé** — `src/minecraftia/terrain.py` (cases pleines, vides, inconnues ; sondes par lancer de rayon ; preuves de marche ; eau traitée comme un trou ; contradictions), `WorldMemory.save_terrain`, `load_terrain`, `terrain_summary`, `clear_terrain` (table `terrain`, migration paresseuse 3 → 4), `mc.py memory --terrain` et `--clear-terrain`, `--backend screen`. Tests `tests/test_terrain.py`. Conception mise à jour ([deplacement.md](../deplacement.md#état-de-n1-2026-12-17)).
- **Vérifications** — Simulation seulement : ruff propre, unittest 2398 tests dont le même échec hors périmètre que la session précédente (fins de ligne CRLF de `tests/data/options_default_qwerty.txt` dans le worktree), 28 ignorés, compileall OK, pip check OK. Aucun essai en jeu.
- **Décisions** — Migration paresseuse : une mémoire existante n’est modifiée qu’au premier enregistrement de terrain (les tests existants de la version 3 restent valides). Le résumé de `memory --terrain` ne liste aucune coordonnée.
- **Non terminé / blocages** — Boucle de marche (N2) non branchée ; carte non qualifiée en jeu ; branche non fusionnée ni poussée.
- **Passation** — Brancher `ScreenTracker` et `TerrainMap.record` dans une marche surveillée, enregistrer par lots, puis qualifier en jeu.

## 2026-12-17 — Lecture réduite de F3 (N1, worktree `deplacement`)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet.
- **Objectif de la session** — QD7 tranchée par le joueur (l’eau est contournée comme un trou) ; lancer la lecture réduite.
- **Réalisé** — `src/minecraftia/screen_track.py` (bande étalonnée, cellules utiles seules, recoupements de la lecture complète, identifiant brut du bloc visé), `Win32FrameSource.grab_band`, `runtime/screen_tracker.py` ; tests `tests/test_screen_track.py` et `BandCaptureTests`. Conception mise à jour ([deplacement.md](../deplacement.md)).
- **Vérifications** — Simulation : ruff propre, unittest 2381 tests dont 1 échec hors périmètre (`test_client_profile.test_required_action_absent_or_unrecognized` : Git du worktree a converti `tests/data/options_default_qwerty.txt` en CRLF ; le même test passe dans le dépôt principal), 28 ignorés, compileall OK. Minecraft 1.20.6 vanilla, FTB, solo ([10.86](../execution-ecran.md#1086-lecture-réduite-de-f3-n1-du-déplacement)) : 11 ms par lecture, 90/s, 73 sondes/s, glissade 0,47 bloc ; monde restauré IDENTIQUE.
- **Décisions** — QD7 : eau contournée comme un trou, pas de détection visuelle pour l’instant.
- **Non terminé / blocages** — Carte du terrain et migration de la mémoire (N1) ; branche `deplacement` non fusionnée ni poussée ; changements non commités de `main` (annulation qui referme le menu) toujours hors de cette branche.
- **Passation** — Construire la carte du terrain à partir des sondes (`TrackReading`), puis la migration 3 → 4.

## 2026-12-17 — Conception du déplacement (worktree `deplacement`)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet.
- **Objectif de la session** — Lancer le chantier du déplacement (demande du joueur), dans un worktree séparé de `main`.
- **Réalisé** — Proposition de conception [deplacement.md](../deplacement.md), révisée sur remarque du joueur (pas à pas trop lent) : balayage du terrain par le bloc visé de F3, marche continue surveillée par lectures réduites, accroupi seulement près des bords, budget de charge machine mesuré ; décisions proposées DP1–DP9, lots N0–N4, questions QD1–QD6. Le joueur accepte de commencer par cette approche (avec réserve) et demande d’enregistrer le terrain découvert : carte persistante dès N1 (migration de la mémoire 3 → 4). Aucun code modifié.
- **Vérifications** — Minecraft 1.20.6 vanilla, FTB, solo : mesures N0 autorisées par le joueur ([10.85](../execution-ecran.md#1085-mesures-n0-du-déplacement-sans-modification-du-moteur)) ; monde restauré IDENTIQUE avant et après. Pas de code du moteur modifié, donc pas de suite de tests relancée.
- **Décisions** — Aucune : DP1–DP9 attendent l’accord du joueur.
- **Non terminé / blocages** — Réponses du joueur à QD1–QD6. Les changements non commités de `main` (annulation qui referme le menu) ne sont pas dans cette branche.
- **Passation** — N0 fait : vitesse 4,31/1,30 bloc/s, portée F3 20, lecture complète 0,157 s (trop lente pour marcher debout près d’un bord), relâcher Maj après l’arrêt, eau invisible au bloc visé (QD7 ouverte). Suite : N1 (lecture réduite, sondes, identifiant du bloc visé, carte persistante) en simulation.

## 2026-12-17 — Buts à choix, lot 3 : choix de variante qualifié en jeu

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur ; agent local Ollama `qwen3.5:9b` (`gpu-standard`).
- **Objectif de la session** — Rejouer l'essai du coffre en épicéa après `1b653c3` (accord du joueur).
- **Réalisé** — Essai en jeu consigné en [10.84](../execution-ecran.md#1084-choix-de-variante-tranché-par-le-modèle-local-buts-à-choix-lot-3).
- **Vérifications** — Minecraft 1.20.6 vanilla solo, FTB, monde restauré avant et après (IDENTIQUE) : `succeeded` en 16,5 s, 8 actions, une question (4,7 s, chargement compris), coffre et 8 bûches d'épicéa relus par l'opérateur, chêne intact. Jeu à 120 images/s pendant l'inférence.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Choix de plus de 5 s (réouverture de la source), `sleep_or_continue` en jeu, `max_open_gap` réel, `fuel` non qualifié, moddé et serveur.
- **Passation** — Au choix du joueur : `sleep_or_continue` en jeu, ou la suite d'E8.

## 2026-12-17 — Buts à choix, lot 3 : premier essai en jeu et corrections

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur et chef de projet ; développement Sonnet ; agent local Ollama `qwen3.5:9b` (`gpu-standard`).
- **Objectif de la session** — Qualifier en jeu un choix `variant` tranché par le modèle local (accord du joueur).
- **Réalisé** — Essai (vanilla 1.20.6 solo, FTB, `MinecraftIA-Qualification` restauré avant et après, IDENTIQUE) : coffre à fabriquer, source avec 10 bûches de chêne et 10 d'épicéa, objectif « en planches d'épicéa ». Le modèle a retenu l'épicéa et le plan était juste, mais trois questions ont été posées (dont une fausse, bûche contre bois fabriqué depuis elle, répondue « chêne » en 7,5 s, chargement compris) et la première prise a été refusée (« Capacité indisponible ») : sans lecture pendant ≈ 9,4 s de choix, la mémoire d'identité du coffre ouvert expire (`max_open_gap` 5 s, `screen_reader._hands_and_chest`), `menu.open_chest` est masqué et `transfer_exact` retiré. Corrections (`goals.py`) : `find_choices` regroupe les options qui consomment les mêmes objets du stock ; un seul choix à la fois, le plus proche du produit, replanification après chaque décision ; phase `refresh` après un appel au modèle (relecture et replanification si le coffre est toujours identifié, sinon `close` puis réouverture). Tests `test_goal_choices.py` (+10). Doc fabrication-cuisson.
- **Vérifications** — Minecraft : constats ci-dessus. Simulation : ruff propre, unittest 2462 OK (2 ignorés), compileall et pip check OK, git diff --check propre.
- **Décisions** — Aucune nouvelle.
- **Non terminé / blocages** — Rejouer l'essai en jeu (accord du joueur) ; qualifier `max_open_gap` 5 s ; garder le menu identifié pendant l'appel demanderait des lectures concurrentes (changement d'architecture, à discuter).
- **Passation** — Relancer `choix_e85.py` (opérateur, ignoré) après accord.

## 2026-12-17 — Buts à choix, lot 2 : le modèle local tranche dans les sous-missions

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; développement Sonnet.
- **Objectif de la session** — Brancher `choose` dans les buts pour les sortes qualifiées.
- **Réalisé** — `goals.py` : phase `choose` (un choix par pas, sans entrée, délai `min(profil, 20 s, budget restant)`, arrêt vérifié avant et après), `AgentChoiceDecider` (profil lu au premier choix seulement), replanification avec la variante imposée (`ConstrainedBook`) ou le combustible choisi ; motifs `sleep_chosen`, `chosen_variant_unrealizable`, `chosen_fuel_unavailable` ; preuve `choice_basis` (`no_local_agent`, `profile_unavailable`, `kind_not_qualified`, `no_choice`, `too_many_choices`), `choice_failure`, `choices_made` ; sans lit configuré (`config.bed`), le code tranche `continue`. `sub_missions.py` : décideur tiré de l'agent de session, `deadline_seconds` + 30 s avec un agent (`choice_seconds`). Tests `tests/test_goal_choices.py` (40). Docs : fabrication-cuisson, manager, local-model.
- **Vérifications** — Simulation : ruff propre, unittest 2452 OK (2 ignorés), compileall et pip check OK, git diff --check propre. Aucun essai avec les poids ni en jeu.
- **Décisions** — Technique : sans lit autorisé, « continuer » est imposé par le code (le sommeil ne peut s'exécuter) ; à confirmer par le joueur.
- **Non terminé / blocages** — Lot 3 (qualification en jeu avec les vrais poids, cohabitation GPU) ; sommeil exécuté dans une sous-mission ; aucune interdiction de dormir propre à une mission dans la configuration ; `fuel` non qualifié.
- **Passation** — Lot 3 avec l'accord du joueur.

## 2026-12-17 — Buts à choix, lot 1 : consigne révisée et remesure

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; agent local Ollama `qwen3.5:9b`.
- **Objectif de la session** — Corriger la consigne de choix et la sonde de l’épicéa, puis remesurer (accord du joueur).
- **Réalisé** — `CHOICE_SYSTEM_PROMPT` (`inference.py`) : la préférence ou l’interdiction du joueur prime sur les données des options ; schéma `reason` avant `option`. Sonde `variant_spruce_preferred` (`choices.py`) avec l’épicéa en stock. Test du schéma adapté (`tests/test_choices.py`).
- **Vérifications** — Poids locaux, Minecraft fermé, 3 essais par cas : 27/27 valides, 25/27 attendus ; `variant` et `sleep_or_continue` qualifiés, `fuel` non (`fuel_coal_preferred` 1/3, charbon de bois au lieu du charbon). Simulation : voir la dernière vérification d’`etat.md`.
- **Décisions** — Aucune nouvelle.
- **Non terminé / blocages** — `fuel` non qualifié ; lot 2 (brancher les sortes qualifiées) et lot 3 ; commits non poussés.
- **Passation** — Lot 2 pour `variant` et `sleep_or_continue` ; `fuel` reste `choice_unqualified`.

## 2026-12-17 — Buts à choix, lot 1 : mesure avec les vrais poids

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; agent local Ollama `qwen3.5:9b`.
- **Objectif de la session** — Mesurer `qualify-choices` avec les poids réels.
- **Réalisé** — Ollama 0.40.21 relancé depuis l’installation existante de `reports/ollama-benchmark/` (le chemin `%LOCALAPPDATA%\MinecraftIA` de la procédure n’existe pas sur ce poste) ; mesure consignée dans [local-model.md](../local-model.md) et dans le profil local.
- **Vérifications** — Poids locaux, Minecraft fermé : 18/18 réponses valides, 13/18 choix attendus ; sans préférence 6/6, avec préférence 7/12 (`sleep_declined` 0/2). Aucune sorte qualifiée, `choice_kinds` vide.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Le lot 2 ne servirait à rien tant qu’aucune sorte n’est qualifiée. Pistes à arbitrer par le joueur : revoir la consigne de choix (une préférence explicite prime sur les données des options) et la sonde `variant_spruce_preferred` (épicéa absent du stock), essayer un autre modèle, ou laisser le code trancher les cas sans préférence. Commits non poussés.
- **Passation** — Obtenir l’arbitrage du joueur avant le lot 2.

## 2026-12-17 — Buts à choix, lot 1 : contrat et mesure du modèle local

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; développement Sonnet.
- **Objectif de la session** — Préparer le choix par le modèle local (décision du joueur) : contrat, sondes et profil.
- **Réalisé** — `LocalAgent.choose` et `OllamaAgent.choose` (`inference.py`) : schéma qui énumère les options, revalidation par le code, `no_choice` explicite (`invalid_request`, `timeout`, `service_error`, `invalid_response`), délai borné (`choice_timeout_seconds`). Neuf sondes (`choices.py`, trois par sorte, options issues de `fuel_options` et `night_choice`, rang décalé à chaque essai). Section additive `qualification.evidence.choices` et `recommended_granularity.choice_kinds` (vide si poids, réglages ou consignes changent). Commande `mc.py qualify-choices`. Rien n’est branché dans les buts.
- **Vérifications** — Simulation : ruff propre, unittest 2412 OK (2 ignorés), compileall et pip check OK, git diff --check propre. Aucune inférence réelle : Ollama ne tournait pas.
- **Décisions** — Joueur : le modèle local tranche les choix.
- **Non terminé / blocages** — Mesure `qualify-choices` avec les vrais poids (Ollama à lancer) ; `setup-local --confirm` remplace le rapport et efface la section `choices` (relancer `qualify-choices`) ; lots 2 et 3 ; commit non poussé.
- **Passation** — Lancer Ollama, puis `qualify-choices --profile gpu-standard --trials 2`.

## 2026-12-17 — L’annulation ferme le menu ouvert

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; développement Sonnet.
- **Objectif de la session** — Fermer le menu laissé ouvert par une annulation de la manageuse (demande du joueur, qui lève la garantie « l’annulation n’envoie rien »).
- **Réalisé** — `request_cancel` ferme, de façon synchrone, le menu ouvert par le but par le chemin de `close_on_block` factorisé (`GoalRun.abort(..., close_menu=True)`, preuve additive `close_on_cancel`) : un seul `close`, curseur prouvé vide ; statut et motif `cancelled` conservés ; preuve manquante `uncertain` ; fermeture refusée ou interrompue signalée par `menu_left_open`. Aucune entrée pendant un arrêt d’urgence, en fin de service, en vue de jeu. La cuisson continue, `resume` la reprend sans duplication. Description de l’outil MCP `request_cancel` et `docs/manager.md` mis à jour par le chef de projet.
- **Vérifications** — Simulation : ruff propre, unittest 2387 OK (2 ignorés), compileall OK, git diff --check propre. Minecraft 1.20.6 vanilla, FTB, solo (10.83) : annulation pendant la cuisson, four fermé en une action (réponse en 1,0 s), puis `resume` : 8 lingots, aucune duplication ; monde restauré IDENTIQUE, aucun fichier d’arrêt.
- **Décisions** — Joueur : l’annulation ferme le menu ouvert.
- **Non terminé / blocages** — Coffre et établi ouverts à l’annulation non mesurés en jeu ; commits non poussés.
- **Passation** — Prochaines étapes d’`etat.md`.

## 2026-12-17 — Menu resté ouvert hors de l’origine

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; développement Sonnet.
- **Objectif de la session** — Fermer le menu resté ouvert au démarrage quand le joueur est hors de l’origine (demande du joueur).
- **Réalisé** — `Engine.observe` tolère un menu fermable (coffre, établi, four, inventaire) hors de l’origine ou sans position lue ; un seul `close`, puis la règle de démarrage s’applique à une lecture neuve : `blocked` `not_at_origin` (motif additif, aussi en vue de jeu hors de l’origine sans menu). Relecture du chef de projet : la tolérance permettait un `transfer` dans un coffre ouvert hors de l’origine avant le démarrage ; `Engine.propose` refuse désormais toute action autre que `close` dans ce cas. Reprise `resume` couverte ; `close_on_block` non concerné.
- **Vérifications** — Simulation : ruff propre, unittest 2361 OK (2 ignorés), compileall OK, git diff --check propre. Minecraft 1.20.6 vanilla, FTB, solo (10.82) : coffre et four ouverts hors de l’origine, un seul `close` chacun puis `not_at_origin`, aucun déplacement ; monde restauré IDENTIQUE, aucun fichier d’arrêt.
- **Décisions** — Le démarrage reste exigé à l’origine ; aucun déplacement.
- **Non terminé / blocages** — Établi, inventaire et F3 recouvert hors de l’origine non mesurés en jeu ; commits non poussés.
- **Passation** — Prochaines étapes d’`etat.md`.

## 2026-12-17 — Compte rendu `stopped` rendu par le même serveur

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; développement Sonnet.
- **Objectif de la session** — Corriger la perte du compte rendu `stopped` d’une sous-mission (demande du joueur).
- **Réalisé** — Cause : `JournalRequests.get` (`scripts/mc.py`) changeait toute requête reçue après l’arrêt en fin d’entrée ; le `request_status` était jeté et le serveur fermé (la réponse « sans statut » de 10.79 était la fin du flux vue par le script d’opérateur). Le service reste désormais ouvert tant qu’une sous-mission est en cours ou conclue `stopped`, rend ce compte rendu et refuse toute autre opération que le suivi tant que l’arrêt est levé ; un pas de but n’emporte plus la boucle ; un `ControlError` d’arrêt sans entrée conclut `stopped`.
- **Vérifications** — Simulation : ruff propre, unittest 2350 OK (2 ignorés), compileall et pip check OK, git diff --check propre. Minecraft 1.20.6 vanilla, FTB, solo (10.81) : fichier d’arrêt pendant une cuisson, `stopped` rendu par le même serveur, `state` refusé, monde restauré IDENTIQUE. Un fichier d’arrêt vide, daté de 14:30:45, Minecraft fermé, est apparu pendant des exécutions de la suite de tests (chef de projet ou agent) ; non reproduit par une nouvelle suite complète surveillée, levé par `reset-stop`.
- **Décisions** — Sans sous-mission, l’arrêt ferme toujours le service, comme avant.
- **Non terminé / blocages** — F8 non mesuré en jeu ; origine du fichier d’arrêt de 14:30:45 non établie ; commits non poussés.
- **Passation** — Prochaines étapes d’`etat.md`.

## 2026-12-17 — Un but bloqué referme son menu

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet et opérateur ; développement Sonnet.
- **Objectif de la session** — Corriger le menu laissé ouvert par un but bloqué (demande du joueur) et le qualifier en jeu.
- **Réalisé** — `GoalRun._close_on_block` (`9463618`) : un seul `close` validé, motif conservé, aucune entrée après arrêt, perte de focus, effet incertain, annulation ou état illisible ; action réservée (+1 action, +6 s annoncés). Section 10.80.
- **Vérifications** — Simulation : suite complète 2342 OK (agent), 141 tests ciblés et ruff propres (chef de projet). Minecraft 1.20.6 vanilla, FTB, solo : `smelt` bloqué `choice_unqualified`, coffre refermé par le but (2 actions, 2,4 s) ; F3 masqué : blocage sans aucune entrée. Monde restauré IDENTIQUE, aucun fichier d’arrêt.
- **Décisions** — Choix gardés, à valider par le joueur : l’annulation n’envoie toujours aucune entrée ; la fermeture est une action réservée au-delà de `max_actions`.
- **Non terminé / blocages** — `9463618` et la documentation de l’essai non poussés ; établi, four et inventaire fermés sur blocage non mesurés en jeu.
- **Passation** — Prochaines étapes d’`etat.md`.

## 2026-12-17 — E8.5 : sous-missions asynchrones qualifiées en jeu

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet et opérateur ; conception et développement Sonnet.
- **Objectif de la session** — Livrer E8.5 (décisions du joueur) et le qualifier en jeu.
- **Réalisé** — Établi et four par le moteur, capacités internes et exécuteur de buts (`5226950`) ; protocole asynchrone, suivi, annulation, recette, reprise (`ccfd328`) ; `target` sur l’écran (`2dda32f`) ; F3 masqué sous les menus (`2e75c40`) ; portée mémoire de la session (`b4b073f`) ; tailles de pile apprises (`1bedb2d`) ; regard en un mouvement (`d3b7d2c`) ; section 10.76. Puis garde du clic en un passage du pointeur (`ac2d586`, décision du joueur), qualifiée en jeu avec la fabrication en lots (10.78). Fermeture d’un menu resté ouvert au démarrage d’un but (`69ba5d2`), qualifiée par une reprise de cuisson après arrêt d’urgence (10.79).
- **Vérifications** — Minecraft 1.20.6 vanilla, FTB, solo : 5 entonnoirs (18 s) et 8 lingots (97 s) par `delegate`, arrêt d’urgence pendant une cuisson puis reprise (8 lingots, aucune duplication), visée en ≈ 0,7 s. Monde restauré IDENTIQUE ; fichier d’arrêt créé par le script d’opérateur, attribué et levé par `reset-stop`. Simulation : voir la dernière vérification d’`etat.md`.
- **Décisions** — Joueur : un seul fil, pas d’observation pour la manageuse pendant une sous-mission, code + choix, buts sans choix seulement, ouverture d’établi et de four par le moteur, état `in_progress` dans la table existante, protocole par ajouts, opération `recipe`, échéance, tailles de pile apprises par observation, abandon de l’attente `ent#6` ; demande de caméra en un mouvement.
- **Non terminé / blocages** — Commits locaux `5226950` à `d3b7d2c` (et suivants) non poussés ; buts à choix (mesure du modèle local en boucle) ; compte rendu `stopped` perdu à la fermeture du serveur ; menu laissé ouvert par un but bloqué.
- **Passation** — Prochaines étapes d’`etat.md`.

## 2026-12-16 — E8.4 : `sleep` par le moteur qualifié en jeu

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet et opérateur ; développement Sonnet.
- **Objectif de la session** — Rendre `sleep` acceptable par le moteur et le qualifier en jeu (décisions du joueur).
- **Réalisé** — Regard levé pour lire le ciel (`7e799e6`, `3abec51`) ; `sleep` se fie à l’heure connue (`5a0f4fe`) ; preuve du coucher à l’écran du lit (`1475c2e`, `ec45576`) ; réveil inféré (`24c38d2`) ; suivi du coucher malgré la trame du clic (`d0b1f64`) ; section 10.75. Captures et scripts d’opérateur hors Git.
- **Vérifications** — Minecraft 1.20.6 vanilla, FTB, solo : trois sommeils confirmés par le moteur avec regard levé, réveil reconnu, refus de jour sans mouvement, aucun renvoi ; heure perdue en 146 s avec une lecture toutes les 9 s. Monde restauré IDENTIQUE, aucun fichier d’arrêt. Simulation : voir la dernière vérification d’`etat.md`.
- **Décisions** — Joueur : nuit lue au ciel avec regard levé ; se fier à l’heure connue ; réveil sans ciel ; option C pour l’heure entre deux lectures (consignées dans `etat.md`).
- **Non terminé / blocages** — Commits `7e799e6` à `d0b1f64` locaux, poussés avec l’accord du joueur.
- **Correction du 2026-12-16** — Le joueur conserve la métadonnée `sleep_and_wake_confirmed` (consigné dans `etat.md`).
- **Passation** — E8.5.

## 2026-12-15 — E8.4 en jeu : heure et sommeil

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet et opérateur ; corrections Sonnet.
- **Objectif de la session** — Qualifier `time` et `sleep` en jeu (autorisé par le joueur).
- **Réalisé** — Quatre défauts de reconnaissance du sommeil réel trouvés en jeu et corrigés (`785687f`, `63bff8d`, `6df54e4`, `21eb8f3`) ; section 10.74 ; scripts d’opérateur et captures hors Git.
- **Vérifications** — Minecraft 1.20.6 vanilla, solo : réveil reconnu, heure suivie (dérive ±172 ticks en 14 min, pause solo), `sleep` refusé sans clic dans tous les cas, mais jamais accepté de nuit (ciel indécidable). Monde restauré IDENTIQUE après chaque essai, aucun fichier d’arrêt. Suite complète annoncée verte par l’agent (2 054 tests) ; ruff et 282 tests ciblés relancés par le chef de projet ; pas de vérification Haiku indépendante.
- **Décisions** — En attente du joueur : condition d’acceptation de `sleep`, premier sommeil en session neuve.
- **Non terminé / blocages** — `sleep` par le moteur non qualifié.
- **Passation** — Voir les prochaines étapes d’`etat.md`.

## 2026-12-15 — Heure exposée à la manageuse et clé de pause

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; développement Sonnet.
- **Objectif de la session** — Appliquer les décisions du joueur sur E8.4.
- **Réalisé** — `22dfc3b` : champ additif `context.observation.day_clock` (protocole v1), clé facultative `pause_stops_time` (validée au chargement, hors `asdict(Config)` comme `screen`), décisions consignées dans `etat.md`.
- **Vérifications** — Simulation : 2 034 tests sans échec (agent), fichier d’arrêt non recréé ; ruff et 191 tests ciblés relancés par le chef de projet.
- **Décisions** — Joueur : exposer l’heure à la manageuse, clé de pause, qualification des seuils de nuit en jeu.
- **Non terminé / blocages** — Essai en jeu de `time` et `sleep` (autorisé par le joueur).
- **Passation** — Essai en jeu de `time` et `sleep`, séquence de la section E8.4 de `docs/fabrication-cuisson.md`.

## 2026-12-15 — E8.4 en simulation

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; développement Sonnet, vérification Haiku.
- **Objectif de la session** — Livrer E8.4 (heure du jeu, sommeil) en simulation.
- **Réalisé** — `c166794` : `src/minecraftia/day_clock.py` (`DayClock`, `finishes_before_night`, `sleep_advice`), commandes `sleep` et `time` de la session opérateur, tests, README, `docs/fabrication-cuisson.md`.
- **Vérifications** — La vérification Haiku a trouvé 4 échecs (`test_manager`, `test_protocol`) dus à un fichier d’arrêt `runtime/.minecraft-control-stop` créé à 21:04:55 sans aucun Minecraft en cours (dernière fenêtre fermée à 20:39), donc par une exécution de test de l’agent de développement et non par F8 ; fichier effacé par `mc.py reset-stop`, puis deux exécutions complètes par le chef de projet : 2 030 tests (deux sautés) sans échec, fichier non recréé ; ruff et `git diff --check` propres.
- **Décisions** — En attente du joueur : exposer l’heure à la manageuse (champ additif) ; clé de configuration pause solo/serveur.
- **Non terminé / blocages** — Qualification en jeu.
- **Passation** — Prochaine étape d’`etat.md`.

## 2026-12-15 — Flèche du four et four modifié, en jeu

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur en jeu, essai autorisé par le joueur.
- **Objectif de la session** — Confirmer en jeu la flèche corrigée et essayer un four modifié de l’extérieur.
- **Réalisé** — Section 10.73 ; script d’opérateur local (hors Git) ; aucun changement de code.
- **Vérifications** — Minecraft 1.20.6 vanilla, solo, échelle 4 : flèche lue et croissante pendant toute la cuisson ; entrée vidée par l’opérateur détectée (`furnace_modified`), `collect` refusé sans clic. Monde restauré IDENTIQUE, aucun fichier d’arrêt. Un premier lancement a échoué (erreur de syntaxe de l’opérateur) sans effet sur le jeu.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Aucun pour E8.3 en vanilla solo.
- **Passation** — E8.4.

## 2026-12-15 — Flèche du four en cours de cuisson

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; correction Sonnet.
- **Objectif de la session** — Lever le constat 1 de 10.72.
- **Réalisé** — `0ff8b5f` : la flèche vide du fond est dessinée une rangée plus bas que le sprite plein ; `read_arrow` accepte la couleur du fond comme texel vide.
- **Vérifications** — Simulation : suite complète 1 991 tests OK (agent) ; ruff et tests ciblés (jauges, four, menus) relancés par le chef de projet. Captures réelles pleine résolution : 0,73, 1,0 et 0,27 au lieu d’illisible (la troisième est l’objet suivant). Pas de vérification indépendante Haiku pour ce correctif d’une ligne de branchement.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Confirmation en jeu ; four modifié de l’extérieur.
- **Passation** — Prochaine étape d’`etat.md`.

## 2026-12-15 — Cuisson au four en jeu

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur en jeu ; autorisation du joueur de tester et d’avancer sans le solliciter pendant 15 minutes.
- **Objectif de la session** — Qualifier E8.3 en jeu.
- **Réalisé** — Section 10.72 ; aucun changement de code.
- **Vérifications** — Minecraft 1.20.6 vanilla, solo, échelle 4 : `smelt`, `smelt_status`, `collect` exacts, durée conforme (80 s annoncées), refus sans clic ; flèche illisible en cours de cuisson ; four modifié de l’extérieur non essayé. Monde restauré IDENTIQUE, aucun fichier d’arrêt.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Flèche en cours de cuisson ; essai du four modifié.
- **Passation** — Prochaine étape d’`etat.md`.

## 2026-12-15 — E8.3 en simulation

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; développement Sonnet, vérification indépendante Haiku.
- **Objectif de la session** — Livrer E8.3 (cuisson au four) en simulation.
- **Réalisé** — `4025e10` : `src/minecraftia/screen_gauges.py` (flèche et flamme par masque), `src/minecraftia/smelting.py`, `runtime/screen_furnace.py`, commandes `smelt`, `smelt_status`, `collect`, `smelt_forget`, tests, README, `docs/fabrication-cuisson.md`.
- **Vérifications** — Simulation : 1 988 tests (deux sautés) sans échec ; ruff, `compileall`, `pip check`, `git diff --check` propres (vérification indépendante). Démarrage simulé : 5 clics, réponse immédiate, 80 s annoncées pour 8 fer brut.
- **Décisions** — Aucune nouvelle ; `delegate` asynchrone reporté à E8.5.
- **Non terminé / blocages** — Qualification en jeu. Deux processus Python d’un autre projet du joueur (`orchestrateur IA`) observés pendant la vérification : non touchés.
- **Passation** — Question en attente d’`etat.md`.

## 2026-12-15 — Durée des lots en jeu

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur en jeu, essai autorisé par le joueur.
- **Objectif de la session** — Mesurer en jeu le nouveau rythme des lots (`6f25305`).
- **Réalisé** — Section 10.71 ; aucun changement de code.
- **Vérifications** — Minecraft 1.20.6 vanilla, solo, échelle 4 : `split` et `craft` exacts, aucun clic perdu ; fabrication en 0,8 à 1,1 s par lot (2,0 s avant). Une perte de focus pendant la préparation de l’opérateur (pause), reprise par `maintain pause_exit`. Monde restauré IDENTIQUE, aucun fichier d’arrêt.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Requalification à fréquence d’images plus basse, Forge, serveur.
- **Passation** — E8.3.

## 2026-12-15 — Rythme des lots de fabrication

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; développement Sonnet, vérification indépendante Haiku.
- **Objectif de la session** — Ramener un lot de fabrication vers 1 s (constat de 10.70).
- **Réalisé** — `6f25305` : stabilisation du pointeur paramétrable (50 ms par défaut, 10 ms pour les lots), `src/minecraftia/precise_wait.py` (attente précise sans dépendance), une garde par étape, appui de 10 ms pour les lots.
- **Vérifications** — Simulation : 1 906 tests (deux sautés) sans échec ; ruff, `compileall`, `pip check`, `git diff --check` propres (vérification indépendante). Visite d’un clic : 94 → 20 ms ; entonnoir n=1 hors lectures : 1,19 → 0,38 s. Cause réelle : horloge `time.monotonic` au pas de 15,6 ms et attente fixe de 50 ms.
- **Décisions** — Aucune ; stationnement (50 ms) et attentes de Maj (2 × 30 ms) laissés tels quels jusqu’à la requalification.
- **Non terminé / blocages** — Requalification en jeu.
- **Passation** — Question en attente d’`etat.md`.

## 2026-12-15 — Requalification de `split` et `craft`

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur en jeu, essai autorisé par le joueur.
- **Objectif de la session** — Requalifier en jeu les corrections de 10.69.
- **Réalisé** — Section 10.70 ; aucun changement de code.
- **Vérifications** — Minecraft 1.20.6 vanilla, solo, échelle 4 : `split` et `craft` exacts à l’établi et dans la grille 2 × 2, pointeur garé par le moteur, faux « non vide » disparu, refus sans clic ; 2,0 s par lot (2,4 s avant). Monde restauré IDENTIQUE, aucun fichier d’arrêt.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Objectif de 1 s : attente fixe de 50 ms par déplacement du pointeur dans le contrôleur.
- **Passation** — Prochaine étape d’`etat.md`.

## 2026-12-15 — Corrections des constats de 10.69

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; développement Sonnet, vérification indépendante Haiku.
- **Objectif de la session** — Corriger les quatre constats de l’essai en jeu d’E8.2.
- **Réalisé** — `624c387` : garde sans capture entre visites, stationnement si curseur illisible, décor exclu de la lecture du curseur, `split` vers une grille, silhouettes de l’inventaire.
- **Vérifications** — Simulation : 1 880 tests (deux sautés) sans échec ; ruff, `compileall`, `pip check`, `git diff --check` propres (vérification indépendante). Captures de confirmation par lot : 13 → 3 (entonnoir).
- **Décisions** — Joueur : garde sans capture entre les visites d’un lot, confirmation d’écran au début et à la fin du remplissage.
- **Non terminé / blocages** — Requalification en jeu.
- **Passation** — Question en attente d’`etat.md`.

## 2026-12-15 — Essai en jeu de `split` et `craft`

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur en jeu, essai autorisé par le joueur.
- **Objectif de la session** — Qualifier E8.2 en jeu.
- **Réalisé** — Section 10.69 ; scripts d’opérateur locaux (hors Git) ; aucun changement de code.
- **Vérifications** — Minecraft 1.20.6 vanilla, solo, échelle 4 : `craft` exact à l’établi (entonnoirs, coffres, planches), refus sans clic (grille non vide, ingrédients manquants) ; 2,4 s par lot ; quatre constats. Monde restauré IDENTIQUE, aucun fichier d’arrêt.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Constats de 10.69 à corriger.
- **Passation** — Prochaine étape d’`etat.md`.

## 2026-12-15 — E8.2 en simulation

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; développement Sonnet, vérification indépendante Haiku.
- **Objectif de la session** — Livrer E8.2 (prise partielle et fabrication rapide) en simulation.
- **Réalisé** — `6273598` : `src/minecraftia/crafting_actions.py`, `runtime/screen_batch.py`, commandes `split` et `craft` de `screen-session`, rôles de la grille 2 × 2 dans `menu_roles.py`, tests, README, `docs/fabrication-cuisson.md`.
- **Vérifications** — Simulation : 1 835 tests (deux sautés) sans échec ; ruff, `compileall`, `pip check`, `git diff --check` propres (vérification indépendante). Entonnoir simulé : 11 clics, 3 lectures, environ 0,4 s d’entrées hors lectures.
- **Décisions** — Aucune nouvelle (exposition limitée à la session opérateur, conformément à la consigne).
- **Non terminé / blocages** — Qualification en jeu de `split` et `craft`.
- **Passation** — Question en attente d’`etat.md`.

## 2026-12-15 — Apprentissage des icônes des bois

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur en jeu, essai et enrichissement de la calibration autorisés par le joueur.
- **Objectif de la session** — Lever le constat 2 de 10.67 (bûches non identifiées).
- **Réalisé** — Section 10.68 ; calibration locale enrichie par `learn` (hors Git, sauvegarde préalable) ; aucun changement de code.
- **Vérifications** — Minecraft 1.20.6 vanilla, solo, échelle 4 : 16 empreintes apprises sur 16, toutes reconnues dans l’établi (inventaire, grille, résultat). Monde restauré IDENTIQUE, aucun fichier d’arrêt.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Flèche du four (E8.3).
- **Passation** — E8.2.

## 2026-12-15 — Lecture de l’établi et du four en jeu

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur en jeu, essai autorisé par le joueur.
- **Objectif de la session** — Qualifier en jeu la lecture de l’établi et du four (E8.1), sans fabrication.
- **Réalisé** — Section 10.67 ; script d’opérateur local (hors Git) ; aucun changement de code.
- **Vérifications** — Minecraft 1.20.6 vanilla, solo, échelle 4 : cases, quantités et rôles conformes ; planches identifiées ; icône de la bûche non identifiée ; flèche du four illisible. Monde restauré IDENTIQUE, aucun fichier d’arrêt.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Calibrer les objets-blocs ; lecture de la flèche par masque (E8.3).
- **Passation** — Prochaine étape d’`etat.md`.

## 2026-12-15 — E8.1 en simulation

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; développement Sonnet, vérification indépendante Haiku.
- **Objectif de la session** — Livrer E8.1 en simulation.
- **Réalisé** — `bcaf688` : `src/minecraftia/recipes.py`, `runtime/recipe_files.py`, `src/minecraftia/crafting_plan.py`, `src/minecraftia/menu_roles.py`, clés `crafting_tables`/`furnaces` dans `Config`, tests, `docs/fabrication-cuisson.md`, README.
- **Vérifications** — Simulation : 1 745 tests (deux sautés) sans échec ; ruff, `compileall`, `pip check`, `git diff --check` propres (vérification indépendante). Lecture seule du jar 1.20.6 : 893 recettes retenues, 282 écartées par type, 147 tags, 0,085 s.
- **Décisions** — Aucune nouvelle.
- **Non terminé / blocages** — Écart signalé au joueur : l’agent a lu en lecture seule les jars de mods d’une autre instance FTB du joueur (« FTB Presents Direwolf20 1.20 ») pour mesurer la lecture des recettes de mods ; rien n’a été modifié ni conservé hors des chiffres agrégés. Lecture de l’établi et du four à qualifier en jeu.
- **Passation** — Question en attente d’`etat.md`.

## 2026-12-15 — Mesure E8.0 des intervalles de clic

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur en jeu, essai autorisé par le joueur.
- **Objectif de la session** — Mesurer l’intervalle minimal fiable entre deux clics (lot E8.0).
- **Réalisé** — Section 10.66 ; script d’opérateur local (hors Git) ; aucun changement de code.
- **Vérifications** — Minecraft 1.20.6 vanilla, solo, échelle 4, 120 images par seconde : clics sur une même case exacts de 100 ms à 1 ms ; après déplacement, exacts jusqu’à 5 ms, mal placés à 2 ms ; monde restauré IDENTIQUE, aucun fichier d’arrêt.
- **Décisions** — Valeurs provisoires : 10 ms après déplacement, 5 ms entre clics sur une même case, vérification par lot.
- **Non terminé / blocages** — Requalifier à fréquence d’images plus basse, sur Forge et sur serveur.
- **Passation** — E8.1.

## 2026-12-15 — Conception d’E8 (fabrication et cuisson)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet.
- **Objectif de la session** — Cadrer E8 avec le joueur avant toute implémentation.
- **Réalisé** — `docs/fabrication-cuisson.md` : décisions D1–D6 et lots E8.0–E8.5 ; aucun changement de code.
- **Vérifications** — Aucune (documentation seulement) ; jar 1.20.6 relu : 1 175 recettes, 147 tags d’objets.
- **Décisions** — D1–D6 (joueur, 2026-12-15), reportées dans `etat.md`.
- **Non terminé / blocages** — E8.0 attend l’autorisation de l’essai de mesure.
- **Passation** — Question en attente d’`etat.md`.

## 2026-12-15 — Requalification avec les réponses résumées (10.65)

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur ; manageuse Claude sans fenêtre ; agent local Ollama `qwen3.5:9b`.
- **Objectif de la session** — Qualifier en jeu les ajouts de `aef7b13` (essai autorisé par le joueur).
- **Réalisé** — Section 10.65 ; aucun changement de code.
- **Vérifications** — Minecraft 1.20.6 vanilla, solo, échelle 4 : `mission_id_conflict` lu et exploité, sous-mission de trois étapes confirmée, mission `confirmed` à la première révision, réponses résumées suffisantes ; `context` 18,5 Ko et `mission_status` 13,5 Ko résumés ; monde restauré IDENTIQUE, aucun fichier d’arrêt. Simulation : inchangée depuis `aef7b13`.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Constats mineurs de 10.65 (dette d’`etat.md`).
- **Passation** — Question en attente d’`etat.md`.

## 2026-12-15 — Constats de la manageuse (10.64)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; développement Sonnet, vérification indépendante Haiku.
- **Objectif de la session** — Traiter les cinq constats de 10.64 après explication détaillée au joueur.
- **Réalisé** — `aef7b13` : compteurs de transfert nuls sans `transfer` (changement de valeur approuvé) ; `summary` condensé (`condensed_observation`, `age_basis`) ; `context(summary)` ; évidence `current_reading`/`action_effect` ; `MissionIdConflict` (`mission_id_conflict`). Tests `tests/test_manager_summary.py`, `docs/manager.md`, README.
- **Vérifications** — Simulation : 1 679 tests (deux sautés) sans échec ; ruff, `compileall`, `pip check`, `git diff --check` propres (vérification indépendante). Aucun essai en jeu.
- **Décisions** — Les cinq points (joueur, 2026-12-15).
- **Non terminé / blocages** — Qualification en jeu de ces ajouts.
- **Passation** — Question en attente d’`etat.md`.

## 2026-12-15 — Requalification du parcours MCP (10.64)

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur ; manageuse Claude sans fenêtre ; agent local Ollama `qwen3.5:9b`.
- **Objectif de la session** — Qualifier en jeu les ajouts de `c856d54` (essai autorisé par le joueur).
- **Réalisé** — Section 10.64 ; aucun changement de code.
- **Vérifications** — Minecraft 1.20.6 vanilla, solo, échelle 4 : `context` renseigné dès le premier appel, sous-mission de trois étapes confirmée, mission `confirmed` à la première révision (coffre et joueur par preuve différée), `confirmed_transfers` correct ; `mission_status` 38 999 → 32 143 octets avec `summary` ; monde restauré IDENTIQUE, aucun fichier d’arrêt. Simulation : inchangée depuis `c856d54`.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Constats de 10.64 (dette d’`etat.md`). Le processus `prototypes/essai_reel_ab.py`, étranger au dépôt, tournait pendant l’essai sans gêne constatée (le joueur l’avait jugé sans risque).
- **Passation** — Question en attente d’`etat.md`.

## 2026-12-15 — Constats de la manageuse (10.63)

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; développement Sonnet, vérification indépendante Haiku.
- **Objectif de la session** — Traiter les constats de la manageuse de 10.63 après explication détaillée au joueur (performances et risques par point).
- **Réalisé** — `c856d54` : `context` lit l’écran par le chemin de `state` (`ensure_reading`, `observation_error`) ; `last_player_reading` ; `confirmed_transfers` ; `DEFERRED_PROOF_MAX_AGE` (300 s) et `last_known` ; paramètre `summary` ; sens d’`offered` dans `docs/manager.md` et les descriptions MCP. Tests `tests/test_manager_followup.py`.
- **Vérifications** — Simulation : 1 660 tests (deux sautés) sans échec ; ruff, `compileall`, `pip check`, `git diff --check` propres (vérification indépendante). Aucun essai en jeu.
- **Décisions** — Joueur : `context` appelle `state` au besoin ; l’inventaire du joueur relu en mémoire ; garder le dernier contenu connu d’un coffre quel que soit son âge sans l’affirmer s’il est vieux (seuil de 300 s choisi par le chef de projet) ; `confirmed_transfers`, `summary` et documentation d’`offered` approuvés.
- **Non terminé / blocages** — Qualification en jeu de ces ajouts. Un processus `prototypes/essai_reel_ab.py` étranger à ce dépôt tournait pendant la vérification : non touché.
- **Passation** — Question en attente d’`etat.md`.

## 2026-12-15 — Retours de la manageuse et parcours MCP en vanilla

- **Agent / modèle** — Claude Code (Opus 5.5), chef de projet ; développement délégué à Sonnet, vérification indépendante à Haiku ; manageuse Claude sans fenêtre (`claude -p`) ; agent local Ollama `qwen3.5:9b`.
- **Objectif de la session** — Reprise (état, journal et `git` concordants sur `5fc4d07`) ; sur choix du joueur, corriger les retours de la manageuse (ajouts au protocole v1 approuvés), puis qualifier le parcours MCP en vanilla 1.20.6 (essai autorisé).
- **Réalisé** — `5a9dc49` : `context.foreground`, codes `focus_lost` et `input_lock_held`, `local_agent` dans les requêtes déléguées et `mission_status`, `transfer_status` nul sans `transfer`, preuve différée d’un coffre refermé (`last_container_reading`), `cursor_empty` nul en vue de jeu, qualification affichée étendue à Forge 1.20.1 ; `docs/manager.md`, README, `tests/test_manager_feedback.py`. Essai 10.63 dans `docs/execution-ecran.md`.
- **Vérifications** — Simulation : 1 635 tests (deux sautés) sans échec, ruff, `compileall`, `pip check`, `git diff --check` propres (vérification indépendante sur `5a9dc49`). Poids locaux et Minecraft : Minecraft 1.20.6 vanilla, solo, échelle 4 : `delegate` de trois étapes confirmé, critère du coffre vérifié après fermeture, mission `confirmed` ; monde restauré IDENTIQUE, aucun fichier d’arrêt.
- **Décisions** — Ajouts additifs au protocole v1 des retours de 10.62 (joueur, 2026-12-15).
- **Non terminé / blocages** — Constats de la manageuse de 10.63 (dette d’`etat.md`) ; `focus_lost` et `input_lock_held` non provoqués en jeu. Serveur MCP retiré, Ollama arrêté, jeu fermé. Commits locaux non poussés.
- **Passation** — Question en attente d’`etat.md`.

## 2026-12-15 — Parcours complet MCP confirmé en jeu

- **Agent / modèle** — Claude Code (Opus 5.5) ; manageuse Claude via MCP, d’abord dans une session de l’application, puis sans fenêtre (`claude -p`) ; agent local Ollama `qwen3.5:9b`.
- **Objectif de la session** — Refaire en jeu le parcours complet avec une sous-mission déléguée (autorisé par le joueur) ; pousser `7b2ec03` (accord du joueur).
- **Réalisé** — `7b2ec03` poussé. Parcours confirmé (10.62) : ouvrir, déposer 16 lingots et fermer en un seul `delegate`, mission vérifiée. Deux tentatives depuis l’application de bureau refusées sans entrée (perte du premier plan). E3 qualifié en jeu sur Forge 1.20.1.
- **Vérifications** — Minecraft : Forge 1.20.1, solo, échelle 4 ; journal du serveur relu (trois étapes confirmées) ; monde restauré IDENTIQUE. Aucun code modifié : la dernière vérification automatisée d’`etat.md` reste valable.
- **Décisions** — Héberger la manageuse sans fenêtre pour les essais en jeu, faute de mieux sur un seul écran.
- **Non terminé / blocages** — Dette ajoutée (premier plan, verrou d’un serveur resté ouvert, retours de la manageuse). Serveur MCP retiré, Ollama arrêté, session manageuse de l’application archivée avec l’accord du joueur.
- **Passation** — Suite d’`etat.md`.

## 2026-12-14 — Parcours complet MCP et sous-missions déléguées

- **Agent / modèle** — Claude Code (Opus 5.5) ; manageuse jouée par une session Claude distincte via MCP ; agent local Ollama `qwen3.5:9b` (poids sous `reports/ollama-benchmark/`).
- **Objectif de la session** — Vérifier le parcours complet depuis l’entrée publique MCP (`mcp --screen`).
- **Réalisé** — Essai en jeu (10.61) : ouverture déléguée confirmée, dépôt refusé sans entrée (lecture périmée, identité du coffre expirée entre deux appels). Sur décision du joueur, `delegate` accepte une sous-mission (`criteria.steps`, une à huit étapes en un appel) : `src/minecraftia/manager.py`, `src/minecraftia/mcp.py`, tests dans `tests/test_manager.py`, `docs/manager.md`, README.
- **Vérifications** — Simulation : tests du protocole ; sous-mission de quatre étapes confirmée en 2,4 s avec `qwen3.5:9b`. Minecraft : voir 10.61 (Forge 1.20.1, solo, échelle 4) ; monde restauré identique. Suite complète : voir `etat.md`.
- **Décisions** — Le joueur préfère déléguer des sous-missions à l’agent local plutôt qu’assouplir la fraîcheur des lectures ou la règle d’identité du coffre ouvert (2026-12-14).
- **Non terminé / blocages** — Refaire le parcours en jeu avec une sous-mission. Fichier d’arrêt créé à la fin du serveur MCP (dette). Serveur MCP retiré de la configuration locale après l’essai.
- **Passation** — Suite d’`etat.md`.

## 2026-12-14 — Dépôt d’un objet de mod

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur en jeu, essais autorisés par le joueur.
- **Objectif de la session** — Qualifier le dépôt d’un objet de mod, dont la taille de pile n’est pas couverte.
- **Réalisé** — Section 10.60 ; aucun changement de code.
- **Vérifications** — Forge 1.20.1, solo, échelle 4, osmium de Mekanism : dépôt vers une case vide et vers une pile prouvable confirmés en mission, dépôt non prouvable refusé avant tout clic ; monde restauré identique.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Aucun sur ce client ; la taille de pile d’un objet de mod reste inconnue par construction.
- **Passation** — Suite d’`etat.md`.

## 2026-12-14 — Client moddé aux échelles 3 et 2

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur en jeu, essais autorisés par le joueur.
- **Objectif de la session** — Qualifier le client Forge 1.20.1 aux échelles 3 et 2.
- **Réalisé** — Section 10.59 ; aucun changement de code.
- **Vérifications** — Forge 1.20.1, solo, échelles 3 et 2 : survol, apprentissage des objets des mods, relecture et dépôt exact en mission confirmés ; monde restauré identique après chaque échelle. Simulation : voir `etat.md`.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Dépôt d’un objet de mod (taille de pile non couverte).
- **Passation** — Suite d’`etat.md`.

## 2026-12-14 — Tailles de pile 1.20.1

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur en jeu, essai autorisé par le joueur.
- **Objectif de la session** — Rendre `transfer_exact` disponible sur Forge 1.20.1 pour les objets vanilla.
- **Réalisé** — Table 1.20.1 et sept valeurs qualifiées dans `src/minecraftia/stack_sizes.py`, tests dans `tests/test_stack_sizes.py`, section 10.58.
- **Vérifications** — Forge 1.20.1, solo, échelle 4 : sept tailles confirmées, dépôt de 16 lingots vers une pile de 56 vérifié en mission ; monde restauré identique. Simulation : voir `etat.md`.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Échelles 3 et 2 et mission avec objets de mods sur ce client.
- **Passation** — Suite d’`etat.md`.

## 2026-12-14 — Portée du bloc visé en F3

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur en jeu, essai autorisé par le joueur.
- **Objectif de la session** — Corriger le blocage de `look` au loin relevé en 10.56.
- **Réalisé** — `F3Checks.target_max_distance` passe de 6,0 à `F3_TARGET_RANGE` (20,0) dans `src/minecraftia/screen_f3.py`. Tests dans `tests/test_screen_f3.py`, section 10.57, `observation-ecran.md`.
- **Vérifications** — Forge 1.20.1, solo, échelle 4 : `look` aligné vers le bas puis vers l’horizon, observation acceptée avec un bloc visé à ~14 blocs ; monde restauré identique. Simulation : voir `etat.md`.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Portée de F3 non mesurée en 1.20.6. Arrêt F8 déclenché par le joueur pendant l’essai, levé avec son accord.
- **Passation** — Suite d’`etat.md`.

## 2026-12-14 — Client moddé Forge 1.20.1, en direct

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur en jeu, essai autorisé par le joueur.
- **Objectif de la session** — Qualifier la lecture d’écran et les noms des mods sur l’instance Forge 1.20.1 du joueur.
- **Réalisé** — Correctif : la version déduite des métadonnées d’instance alimente le profil du client (`runtime/screen_observer.py`, test dans `tests/test_client_paths.py`). Section 10.56, README.
- **Vérifications** — Minecraft Java 1.20.1, Forge 47.4.16, solo, échelle 4 : F3 lu, `open` et `close` confirmés, six noms d’infobulle lus, cinq objets de mods appris par survol et identifiés ensuite ; monde restauré identique. Simulation : voir la dernière vérification d’`etat.md`.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Portée du bloc visé en F3 selon la version (≈ 20 en 1.20.1, 6 en 1.20.6) : `look` bloqué au loin. Tailles de pile 1.20.1, échelles 3 et 2, mission de bout en bout. Commits locaux non poussés.
- **Passation** — Suite d’`etat.md`.

## 2026-12-14 — Instance moddée et monde de qualification moddé

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur dans FTB et en jeu, avec l’accord du joueur.
- **Objectif de la session** — Préparer la qualification des noms des mods sur un client moddé.
- **Réalisé** — Essais d’instances Fabric et NeoForge 1.20.6 abandonnés et supprimés à la demande du joueur (Mekanism absent en 1.20.6). Le joueur a composé l’instance Forge 1.20.1 (Create, Create Crafts & Additions, Mekanism, Mekanism Generators). Monde `MinecraftIA-Qualification-Mods` créé avec les réglages du monde vanilla et copié en référence. `docs/monde-qualification.md`.
- **Vérifications** — Hors jeu, lecture seule : version 1.20.1 et jar client détectés sans problème ; 1 198 noms d’objets lus dans les 4 jars. Copie de référence identique (23 fichiers, SHA-256). Aucune modification du code.
- **Décisions** — Instance et mods choisis par le joueur.
- **Correctif (même jour)** — `restaurer.py` (hors Git) : option `--monde` limitée aux deux mondes de qualification ; il ne lit plus les lignes de commande des processus java (elles contiennent le jeton d’accès, décision ID5) et contrôle désormais les fenêtres de jeu et `session.lock`. Vérifié : comparaison des deux mondes identique, restauration du monde moddé identique (23 fichiers), monde inconnu refusé ; le refus avec Minecraft ouvert n’a pas été rejoué.
- **Non terminé / blocages** — Qualification de la lecture d’écran en 1.20.1, tailles de pile 1.20.1, essai des noms des mods en infobulle.
- **Passation** — Suite d’`etat.md`.

## 2026-12-14 — Identification par survol en mission, en direct

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur en jeu, essais autorisés par le joueur.
- **Objectif de la session** — Qualifier 10.54 sur un coffre de blocs rendus en 3D.
- **Réalisé** — Quatre essais (échelles 4, 3, 2, puis 4 de nouveau). Section 10.55.
- **Vérifications** — Minecraft Java 1.20.6 vanilla solo : un survol apprend `minecraft:cobblestone`, refus `destination_full` sans clic, dépôt de 8 confirmé, missions confirmées ; réutilisation sans survol au dernier essai. Aucune modification du code.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Noms des mods sur un modpack réel. Commits locaux non poussés.
- **Passation** — Suite d’`etat.md`.

## 2026-12-14 — Identification par survol en mission et noms des mods (simulation)

- **Agent / modèle** — Claude Code (Opus 5.5) ; deux agents Sonnet ; vérification Haiku.
- **Objectif de la session** — Mettre en œuvre la décision du joueur : identifier les objets non reconnus (blocs en 3D, mods, packs) par survol pendant la mission plutôt que par apprentissage préalable ou rendu 3D.
- **Réalisé** — 10.54 : `LearningEngine` déclenche `learn_for_transfer` sur un `transfer_exact` refusé `item_unidentified`, survol des seules piles bloquantes, une nouvelle décision sur lecture neuve, budget `identity.max_hover_per_mission` (clé additive, 12, 0 désactive) réarmé par mission nouvelle seulement (correctif : une création rejouée ne réarme pas). Noms d’objets lus aussi dans les fichiers de langue des jars de `mods/` (lecture seule, espace `minecraft` protégé, collisions ambiguës). README, `identification-objets.md`.
- **Vérifications** — Simulation : 1 609 tests, 2 sautés ; ruff, `compileall`, `pip check`, `git diff --check` ; `test_mission_learning` relancé après correctif.
- **Décisions** — Celle du joueur (etat.md).
- **Non terminé / blocages** — Qualification en jeu (coffre de pierre taillée) ; modpack réel. Commit local non poussé.
- **Passation** — Essai en jeu à autoriser par le joueur.

## 2026-12-14 — Destination sans case vide : défaut corrigé, E6.5 qualifié

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur en jeu, essais autorisés par le joueur.
- **Objectif de la session** — Qualifier la destination sans case vide et la répartition aux échelles 3 et 2.
- **Réalisé** — Défaut trouvé en jeu : un `transfer_exact` dont la prévision laissait un reste était cliqué puis rendu `uncertain`. Correction dans `ScreenControl._stack` (refus `destination_full` avant entrée) et test. Requête orpheline abandonnée par `mc.py abandon` sur décision du joueur. Section 10.53. Scripts locaux `prep_plein.py`, `plein.py`.
- **Vérifications** — Minecraft Java 1.20.6 vanilla solo : refus avant clic puis dépôt de 8 confirmé (échelle 4), répartition confirmée aux échelles 3 et 2. Simulation : 1 578 tests, 2 sautés ; ruff, `compileall`, `pip check`.
- **Décisions** — Abandon de la requête `json-328923-1` (joueur).
- **Non terminé / blocages** — Blocs rendus en 3D non identifiés (bloquent les transferts du même coffre). Commit local non poussé.
- **Passation** — Suite d’`etat.md`.

## 2026-12-14 — Survol encadré, tailles de pile et répartition en direct

- **Agent / modèle** — Claude Code (Opus 5.5), opérateur en jeu, essais autorisés par le joueur.
- **Objectif de la session** — Qualifier `9ea5e18`.
- **Réalisé** — Survols aux échelles 4, 3, 2 ; sept tailles de pile qualifiées et ajoutées à `QUALIFIED` (tests adaptés : la liste n’est plus vide) ; dépôt réparti sur une pile de 56 et une case vide. Section 10.52. Scripts locaux `prep_piles.py`, `prep_repartition.py`.
- **Vérifications** — Minecraft Java 1.20.6 vanilla solo : tout confirmé. Simulation : `test_stack_sizes`, `test_screen_actions` OK ; ruff propre.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Destination sans case vide en direct ; répartition aux échelles 3 et 2. Commits locaux non poussés.
- **Passation** — Suite d’`etat.md`.

## 2026-12-14 — Décisions du joueur : ID5, survol, tailles de pile (simulation)

- **Agent / modèle** — Claude Code (Opus 5.5) ; trois agents Sonnet ; vérification Haiku.
- **Objectif de la session** — Mettre en œuvre les décisions du joueur du 2026-12-14.
- **Réalisé** — ID5 : chemins du client détectés depuis les dossiers de l’instance et du lanceur, jamais la ligne de commande (rejoué en lecture seule sur l’instance FTB : version, jar et actifs trouvés). 10.50 : nom d’une infobulle qui masque le menu lu sous garde encadrée, menu revérifié au retour. 10.51 : table 1.20.6 des tailles de pile écrite à la main, utilisée seulement pour les valeurs qualifiées (aucune encore) ; branchée dans `ScreenControl` par la version du profil. `written_book` (relectures en désaccord) et `music_disc_relic` (postérieur à 1.20.6) retirés de la table.
- **Vérifications** — Simulation : 1 576 tests, 2 sautés ; ruff, `compileall`, `pip check`, `git diff --check`. Un test du survol remplacé (refus devenu lecture sous garde, décision du joueur).
- **Décisions** — Celles du joueur, consignées dans `etat.md` ; pas de `ruff format`.
- **Non terminé / blocages** — Qualification en jeu de 10.50 et des tailles de pile. Commits locaux non poussés.
- **Passation** — Essais en jeu.

## 2026-12-14 — Reprise autonome : pile portée à contour fermé (simulation)

- **Agent / modèle** — Claude Code (Opus 5.5), reprise autonome ; agent Sonnet ; vérification Haiku.
- **Objectif de la session** — Lever la limite de 10.45 sur la pile portée.
- **Réalisé** — Mesure sur le jar 1.20.6 : seule paire à risque `glass_bottle` contre `potion`. `TemplateSet.hollow()` ; un candidat unique de pile portée à texels non opaques enclos n’est plus rendu (103 objets sur 606). Section 10.49, `identification-objets.md` 5.3.
- **Vérifications** — Simulation : 1 535 tests, 2 sautés ; ruff, `compileall`, `pip check`, `git diff --check`. Constat du vérificateur sur l’empreinte apprise jugé non bloquant (empreinte exacte, fond compris) et documenté.
- **Décisions** — Moins d’identifications en pile portée plutôt qu’un risque de fausse identification (« jamais presque »).
- **Non terminé / blocages** — Questions d’`etat.md`. Commits locaux non poussés.
- **Passation** — Dette d’`etat.md`.

## 2026-12-14 — Reprise autonome : échelles 3 et 2

- **Agent / modèle** — Claude Code (Opus 5.5), reprise autonome, opérateur en jeu.
- **Objectif de la session** — Qualifier la fusion E6.5 et les infobulles colorées aux échelles 3 et 2.
- **Réalisé** — Quatre essais, monde restauré avant chacun (script local `essai_echelle.sh`). Section 10.48.
- **Vérifications** — Minecraft Java 1.20.6 vanilla solo : tout confirmé aux échelles 3 et 2. Aucune modification du code.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Questions d’`etat.md` en attente du joueur (push, ID5, taille de pile maximale, garde du survol). Commits locaux non poussés.
- **Passation** — Dette d’`etat.md`.

## 2026-12-14 — Reprise autonome : potion et infobulles en direct

- **Agent / modèle** — Claude Code (Opus 5.5), reprise autonome, opérateur en jeu.
- **Objectif de la session** — Qualifier `00814c4`.
- **Réalisé** — Monde restauré, instance relancée ; survols et lecture seule des quatre objets. Section 10.47.
- **Vérifications** — Minecraft Java 1.20.6 vanilla solo, échelle 4 : potion non identifiée (plus `glass_bottle`), « Golden Apple » lu, pointeur regaré après les refus, `close` confirmé. Aucune modification du code.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Échelles 3 et 2 de ces cas ; infobulle masquant le menu (décision du joueur). Commits locaux non poussés.
- **Passation** — Suite de la dette d’`etat.md`.

## 2026-12-14 — Reprise autonome : potion et infobulles (simulation)

- **Agent / modèle** — Claude Code (Opus 5.5), reprise autonome ; deux agents Sonnet ; vérification Haiku.
- **Objectif de la session** — Corriger les constats de la capture d’infobulles.
- **Réalisé** — 10.45 : un texel qui s’écarte du gabarit dans les zones de quantité ou de durabilité n’est admis qu’à la couleur d’un chiffre ou d’une barre (potion plus lue `glass_bottle`, champignons distingués) ; un test qui décrivait l’ancienne règle a été remplacé par deux tests. 10.46 : 15 couleurs de formatage, cadre à plusieurs lignes, retour du pointeur après un survol refusé (interface lue comme le menu ou `UNKNOWN`, cadre d’infobulle visible). README, `identification-objets.md`.
- **Vérifications** — Simulation : 1 530 tests, 2 sautés ; ruff, `compileall`, `pip check`, `git diff --check`. Rejeu des trames locales : potion inconnue, « Golden Apple » et « Arrow of Swiftness » lus, 10.26 et 10.37 inchangés.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Qualification en jeu. Commits locaux non poussés.
- **Passation** — Requalifier en jeu potion, pomme dorée, flèche.

## 2026-12-14 — Reprise autonome : capture d’infobulles colorées et à plusieurs lignes (en cours)

- **Agent / modèle** — Claude Code (Opus 5.5), reprise autonome, opérateur en jeu.
- **Objectif de la session** — Capturer des trames réelles d’infobulles colorées et à plusieurs lignes pour un lot de lecture.
- **Réalisé** — Monde restauré ; pomme dorée ×4, flèche de rapidité ×4, potion de rapidité ×1, lingots ×16 en cases 27 à 30 (script local `prep_infobulles.py`) ; survols par `id4_survol.py` (trames `id4-survol/4ac0da6b-*`, lecture `serie1/obs_potion.json`).
- **Constats (Minecraft 1.20.6 vanilla solo, échelle 4)** — (1) **Fausse identification** : la potion de rapidité est lue `minecraft:glass_bottle`, « gabarit unique (case) ». (2) Nom coloré « Golden Apple » : `tooltip_unreadable` (« couleur non reconnue »). (3) Infobulle à plusieurs lignes de la flèche : elle masque le menu, le survol est refusé (`hover_not_parked`) **sans regarer le pointeur**, les survols suivants et un processus `json` neuf sont bloqués (menu non lu) ; l’opérateur a écarté le pointeur à la main. Hors du fond de l’inventaire, `cursor_empty` est illisible et `close` n’est pas offert ; pointeur replacé sur une case vide, puis `close` confirmé par une `screen-session` neuve (stationnement automatique). (4) Pomme dorée : `identity_ambiguous` (pomme dorée ou enchantée), correct.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Correctifs confiés à deux agents (fausse identification ; infobulles et retour du pointeur après un survol refusé). Commits locaux non poussés.
- **Passation** — Intégrer les deux lots, vérifier, requalifier en jeu.

## 2026-12-14 — Reprise autonome : fermeture et fusion E6.5 en direct

- **Agent / modèle** — Claude Code (Opus 5.5), reprise autonome, opérateur en jeu.
- **Objectif de la session** — Qualifier `d5db688` en jeu.
- **Réalisé** — Monde restauré avant chaque essai, instance relancée par l’opérateur. Mission habituelle (série 1, pomme laissée), fermeture par une `screen-session` neuve pointeur sur les cases, fusion de 16 lingots dans une pile de 8 (scripts locaux `prep_fusion.py`, `fusion.py`). Section 10.44.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, échelle 4 : trois essais `confirmed`. Aucune modification du code.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Répartition et destination pleine (taille maximale de pile fiable à discuter) ; échelles 3 et 2 de ces cas. Commits locaux non poussés.
- **Passation** — Poursuivre la dette d’`etat.md`.

## 2026-12-14 — Reprise autonome : fermeture par `screen-session` et E6.5 (simulation)

- **Agent / modèle** — Claude Code (Opus 5.5), reprise autonome ; deux agents Sonnet en parallèle ; vérification Haiku.
- **Objectif de la session** — Dette d’`etat.md` sans décision du joueur.
- **Réalisé** — `screen-session` : stationnement avant la lecture d’`open` et `close` (10.42). E6.5 : prédiction du Maj + clic vanilla (piles identiques non pleines puis première case vide) et preuve exacte de l’arrivée, taille maximale jamais devinée (10.43). README. `etat.md` : blocage obsolète retiré (obtention des échelles 2 et 3, réglée par le redimensionnement), section « Questions pour le joueur » (push, ID5, `ruff format`).
- **Vérifications** — Simulation : 1 504 tests, 2 sautés ; ruff, `compileall`, `pip check`, `git diff --check`. Pas de Minecraft.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Qualification en jeu des deux lots ; source fiable de taille maximale de pile (à discuter). Commits locaux non poussés.
- **Passation** — Qualifier en jeu : mission habituelle, fusion dans une pile partielle, fermeture par `screen-session` neuve.

## 2026-12-14 — Reprise autonome : pile animée laissée dans le menu, en direct

- **Agent / modèle** — Claude Code (Opus 5.5), reprise autonome (`/loop`) demandée par le joueur, absent ; essais en jeu autorisés par lui pour cette période (instance vanilla FTB, monde de qualification restauré).
- **Objectif de la session** — Qualifier en jeu `15d5dab` (10.40), puis avancer sur la dette.
- **Réalisé** — Reprise : `etat.md`, journal et `git` concordants. Accès à la fenêtre FTB accordé par le joueur ; FTB et Minecraft lancés par l’opérateur. Pour chaque échelle (4, 3, 2) : monde restauré, survols, `learn`, mission de 16 lingots avec la pomme laissée. Fenêtre remise à 2752 × 1104. Section 10.41.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, `en_us` : missions `confirmed` aux trois échelles ; empreintes apprises la veille réutilisées. Aucune modification du code.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Stationnement supplémentaire après clic avec une pile animée ; infobulles colorées ; dette d’`etat.md`. Commits locaux non poussés (push réservé au joueur).
- **Passation** — Poursuivre la dette d’`etat.md` en simulation.

## 2026-12-14 — Piles à reflet animé (simulation)

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage ; un agent Sonnet (deux passes) ; vérification Haiku.
- **Objectif de la session** — Ne plus bloquer un transfert par une pile à reflet animé, choix du joueur ; extension de la preuve d'effet acceptée par le joueur.
- **Réalisé** — `MatchStatus.ANIMATED` (`screen_templates.py`) : un gabarit est écarté des candidats sur contradiction de silhouette ou de couleur, avec témoin de silhouette exacte ; la pile reste non identifiée. Preuve d'effet (`screen_actions.py`, `screen_observation.py`) : case animée avant et après comparée par quantité et signature de silhouette ; pile animée jamais source ; arrivée dans une case animée = contradiction. Section 10.40, `identification-objets.md` (précision sur la sérialisation de `candidates` après relecture).
- **Vérifications** — Simulation : 1 489 tests, 2 sautés ; ruff, `compileall`, `pip check`, `git diff --check`. Rejeu des trames locales de la pomme aux échelles 4, 3, 2 : lingot exclu, contenu stable malgré des vignettes différentes. Pas de Minecraft.
- **Décisions** — Le joueur accepte de prouver l'effet sur une case animée par quantité et signature de silhouette.
- **Non terminé / blocages** — Qualification en jeu avec la pomme dans le menu. Commit local non poussé.
- **Passation** — Demander l'autorisation de l'essai en jeu.

## 2026-12-14 — Série 1 d’objets aux échelles 3 et 2

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Série 1 aux échelles 3 et 2, autorisée par le joueur ; push de `79de26b` avec son accord.
- **Réalisé** — Pour chaque échelle : monde restauré, instance relancée, fenêtre réduite (900 puis 700 pixels), survol des 12 piles, `learn`, retrait de la pomme, mission de 16 lingots. Fenêtre remise à 2752 × 1104. Section 10.39.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, `en_us` : échelles lues 3 et 2 ; 11 infobulles lues, 6 objets appris et mission `confirmed` à chaque échelle. Aucune modification du code.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Piles à reflet animé ; infobulles colorées ou à plusieurs lignes ; fermeture par `screen-session` neuve pointeur sur les cases ; ID5, E6.5. Commit local non poussé.
- **Passation** — Proposer au joueur le traitement des piles animées ou la série 2.

## 2026-12-14 — Série 1 d’objets à l’échelle 4 : requalification

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Rejouer la série 1 à l’échelle 4 après `da2d276`, autorisé par le joueur.
- **Réalisé** — Monde restauré, instance relancée. Survol des 12 piles, mission de lingots (refusée par ID3), `learn`, mission (refusée : pomme), retrait de la pomme par l’opérateur, mission confirmée. Section 10.38.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, échelle 4 : 11 infobulles lues ; 6 objets appris ; mission de 16 lingots `confirmed` (open 0,70 s, dépôt 2,35 s, reprise 2,34 s, close 0,64 s). Aucune modification du code.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Pile à reflet animé non identifiable (bloque ID3) ; échelles 3 et 2 de la série ; erreur d’opérateur sur le regard (script relatif), corrigée. Commits locaux non poussés.
- **Passation** — Proposer au joueur : échelles 3 et 2 de la série 1, puis traitement des piles animées.

## 2026-12-14 — Quantités des icônes claires et infobulle sur cases occupées (simulation)

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage ; deux agents Sonnet en parallèle (quantités ; infobulle) ; vérification Haiku.
- **Objectif de la session** — Corriger les limites de lecture de 10.35, accord du joueur.
- **Réalisé** — `read_over_artwork` (`screen_text.py`, `screen_menus.py`) : chiffre accepté seulement avec encre et ombre prouvées sur toute son empreinte ancrée (10.36). Enveloppe de mélange du liseré et du fond d’infobulle (`screen_icons.py`), ajoutée aux plages d’origine, cadre toujours unique (10.37). Initialisation hors plage de `_side_envelope` après relecture. README (une phrase), `observation-ecran.md`.
- **Vérifications** — Simulation : 1 468 tests, 2 sautés, ruff, `compileall`, `pip check`, `git diff --check`. Rejeu des trames réelles locales : 12 quantités justes ; « Iron Ingot », « Bucket » lus, « Coal » inchangé sur les trames de 10.26. Pas de Minecraft.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Requalification de la série 1 en jeu (échelles 4, 3, 2) ; 10 trames de 10.35 non conservées, donc non rejouées ; pile animée ; fermeture par `screen-session` neuve pointeur sur les cases. Commits locaux non poussés.
- **Passation** — Demander l’autorisation de rejouer la série 1 à l’échelle 4.

## 2026-12-14 — Série 1 d’objets à l’échelle 4 : premier essai

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Série 1 de I10 à l’échelle 4, autorisée par le joueur.
- **Réalisé** — Push de `94d5105` avec l’accord du joueur. Monde restauré ; Minecraft relancé par le joueur (fenêtre FTB active : clic en arrière-plan refusé). Douze objets placés ; survols par `screen-session` et capture des trames (`id4_survol.py`) ; lecture seule `mc.py observe` ; mission `json --screen` sur 16 lingots de fer. Section 10.35, dette d’`etat.md`.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, échelle 4 : 4 objets plats identifiés ; quantités claires illisibles ; 11 infobulles non repérées (cases voisines occupées), 1 refus pour reflet animé ; transfert refusé avant entrée ; fermeture confirmée par `json`. Aucune modification du code.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Trois limites de lecture à corriger en simulation (quantité d’icône claire, cadre d’infobulle sur cases occupées, pile unique claire). Échelles 3 et 2 de la série non essayées. Jeu ouvert, monde modifié.
- **Passation** — Proposer au joueur un lot de correction de ces trois limites, à partir des trames locales de 10.35.

## 2026-12-14 — Abandon de l’attente orpheline et missions aux échelles 3 et 2

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Lever l’attente de 10.30 puis qualifier les échelles 3 et 2, autorisé par le joueur.
- **Réalisé** — Sauvegarde locale de la mémoire, puis `mc.py abandon` de `id3-01ebc7-open` (effet inconnu, aucune entrée). Pour chaque échelle : monde restauré, instance relancée, zone cliente réduite (900 puis 700 pixels de haut), mission `aller_retour.py json`. Fenêtre remise à 2752 × 1104. Section 10.34.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, `en_us` : échelles lues 3 et 2 ; `open`, dépôt, reprise et `close` confirmés à chaque échelle, chaque transfert précédé de `tooltip_confirmed` ; missions `confirmed`. Aucune modification du code.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Autres objets de la série 1, infobulles colorées ou à plusieurs lignes ; ID5, E6.5 ; `memory --backend screen`. Commits locaux non poussés.
- **Passation** — Proposer au joueur la suite : objets de la série 1, puis ID5 ou E6.5.

## 2026-12-13 — Abandon explicite d’une attente (simulation)

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, Sonnet au développement, Haiku à la vérification indépendante.
- **Objectif de la session** — Décision du joueur : abandon explicite d’une attente orpheline, réservé au joueur.
- **Réalisé** — Commande d’opérateur `mc.py abandon --world … --request-id …` (affichage de la requête, saisie `ABANDONNER`, journal `reports/abandon-<id>.jsonl`) ; `WorldMemory.abandon` (statut additif `abandoned`, résultat `unknown`, garde dans `finish`) ; `manager.abandon_request`, `mission_status` (clés additives `abandoned_request_id`, `suspension_reason`). Absente de `json`/`mcp`. Tests (`AbandonTests`, `tests/test_mc_abandon.py`), README, `manager.md`, section 10.33.
- **Vérifications** — Simulation : 1 445 tests, dont deux sautés, sans échec ; ruff, `compileall`, `pip check`, `git diff --check` ; revue indépendante sans écart bloquant (mineurs : saisie tolérée aux espaces près, ouverture de la base qui applique les migrations existantes, journal écrit même en cas d’annulation).
- **Décisions** — Joueur : abandon explicite.
- **Non terminé / blocages** — Abandon de l’attente réelle `id3-01ebc7-open`, puis nouvel essai à l’échelle 3 (autorisation du joueur). Les critères `action_effect` d’une requête abandonnée ressortent `unmet` (`unknown`). Un processus `json`/`mcp` ouvert pendant l’abandon doit être relancé.
- **Passation** — Sauvegarder la mémoire locale, abandonner `id3-01ebc7-open`, puis rejouer l’échelle 3.

## 2026-12-13 — Lecture F3 sous un menu et réconciliation entre processus (simulation)

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, deux agents Sonnet au développement (fichiers disjoints), Haiku à la vérification indépendante.
- **Objectif de la session** — Corriger les deux écarts de 10.30, selon les décisions du joueur (correction de la ligne F3 ; réconciliation entre processus).
- **Réalisé** — `screen_f3.py`, `screen_observation.py` : ancrage de la colonne droite de F3 sur `ceil(largeur / échelle)` (cause probable du refus à 2752 × 900, reproduite en simulation, pas sur la trame réelle qui n’a pas été conservée) ; ligne coupée par le panneau d’un menu publiée masquée puis `reading.target = None` sous un menu seulement (10.31). `manager.py` : `request_reconcile` depuis une autre session lève l’attente seulement si l’effet est prouvé présent (même monde, dimension, configuration, fenêtre pid/hwnd, lecture fraîche, `verify_observed` contre la référence persistée), jamais l’absence ; correctif des tuples de la référence persistée (double coffre) (10.32). Tests, `manager.md`, `observation-ecran.md`.
- **Vérifications** — Simulation : 1 429 tests, dont deux sautés, sans échec ; ruff, `compileall`, `pip check`, `git diff --check` ; revue indépendante sans écart bloquant.
- **Décisions** — Joueur : correction de la ligne F3 ; réconciliation entre processus.
- **Écarts** — L’agent de lecture a utilisé `git stash`/`git stash pop` pour mesurer un échec de référence, contrairement à la règle ; état restauré sans perte, vérifié. Revue : avec le backend écran, la réconciliation entre processus ne peut pas prouver `open` ni `transfer_exact` (identité du coffre ouvert en mémoire de processus) ; seul `close` en bénéficie. Libellé `f3_closed` imprécis pour une visée masquée sous un menu.
- **Non terminé / blocages** — L’attente `id3-01ebc7-open` reste bloquante (fenêtre disparue) : décision du joueur attendue. Qualification en jeu à l’échelle 3, puis 2.
- **Passation** — Soumettre au joueur le traitement de l’attente orpheline, puis rejouer l’échelle 3.

## 2026-12-13 — Échelle 3 par redimensionnement : deux écarts

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Point d de la passation : obtenir les échelles 2 et 3 en redimensionnant la fenêtre (méthode choisie par le joueur ; `guiScale:0`), puis qualifier la mission avec confirmation.
- **Réalisé** — Push de `05044fb` avec l’accord du joueur. Monde restauré, zone cliente réduite à 2752 × 900 : échelle 3 détectée. `open` émis, lecture du coffre refusée (ligne F3 recouverte), attente orpheline après la fin du processus ; `request_reconcile` refusé depuis un nouveau processus. Retour à 2752 × 1104, Minecraft fermé coffre ouvert. Section 10.30, dette d’`etat.md`. Scripts `taille.py` et `reconcilier.py`, lecture `obs3.json` copiés sous `captures/qualification-e6/`.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, `en_us` : profil `gui_scale` 3 ; interface coffre établie, charbon identifié ; `target_block`, `target_type` illisibles. Aucune modification du code.
- **Décisions** — À prendre par le joueur : traitement de l’attente orpheline (développement de la réconciliation entre processus ou de l’abandon explicite, ou levée manuelle dans la mémoire locale).
- **Non terminé / blocages** — Toute action écran dans `screen.MinecraftIA-Qualification` est bloquée par l’attente `id3-01ebc7-open`. Correctif de lecture à l’échelle 3 ; échelle 2 non tentée.
- **Passation** — Faire corriger en simulation la lecture F3 sous un menu (ligne recouverte publiée masquée) et traiter l’attente orpheline selon la décision du joueur, puis rejouer l’échelle 3.

## 2026-12-13 — ID3 : pile ambiguë écartée en jeu

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Point c de la passation, autorisé par le joueur : produire en jeu une pile non identifiée écartée à bon droit.
- **Réalisé** — Push de `917bfb1` avec l’accord du joueur. Premier passage avec une porte en cuivre : objet absent en 1.20.6 (fonctionnalité expérimentale 1.21), aucune preuve. Second passage, monde restauré, 3 champignons bruns : pile lue `ambiguous`, mission de charbon confirmée. Section 10.29.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, échelle 4, `en_us` : contexte d’identité 1 identifiée, 1 ambiguë, 0 non lue ; `open`, dépôt, reprise, `close` confirmés. Aucune modification du code.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Échelles 2 et 3 et autres objets de la série 1 (à convenir avec le joueur) ; ID5, E6.5, `request_reconcile`. Jeu laissé ouvert, monde modifié.
- **Passation** — Convenir avec le joueur de la manière d’obtenir les échelles 2 et 3.

## 2026-12-13 — `learn`, réutilisation et mission `mcp --screen`

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Point b de la passation, autorisé par le joueur : qualifier `learn` et sa réutilisation, puis le parcours `mcp --screen` avec `mutating`.
- **Réalisé** — Monde restauré, instance relancée ; 16 charbons et 5 pierres préparés. `screen-session` : `learn 5` a appris la pierre ; calibration créée au format 1 sous `reports/screen/`. Nouveau processus `json --screen` : 2 identifiées, 0 non identifiée. Nouveau processus `aller_retour.py mcp` : mission confirmée. Section 10.28, ligne `hover`/`learn` du README. Scripts locaux copiés sous `captures/qualification-e6/operateur/`.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, échelle 4, `en_us` : `learned` en une tentative ; transferts précédés de `tooltip_confirmed` ; `open` 0,74 s, dépôt 2,26 s, reprise 2,33 s, `close` 0,68 s. Aucune modification du code.
- **Décisions** — Aucune.
- **Non terminé / blocages** — ID3 cas restant ; échelles 2 et 3 et autres objets (I10) ; infobulles colorées ou à plusieurs lignes. Jeu laissé ouvert, monde modifié, calibration locale conservée sous `reports/screen/`.
- **Passation** — Point c (ID3) ou d (échelles, à convenir avec le joueur).

## 2026-12-13 — Mission `json --screen` avec confirmation par l’infobulle

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Reprise de la passation, puis premier essai de mission ID4 avec `mutating`, autorisé par le joueur.
- **Réalisé** — Reprise sans écart (`main` à `61bd661`, six commits d’avance sur `origin/main`, arbre propre). Monde restauré, instance FTB relancée, 16 charbons préparés, mission `aller_retour.py json` depuis un processus neuf. Section 10.27.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, échelle 4, `en_us` : `open`, dépôt, reprise et `close` confirmés ; chaque transfert précédé de `tooltip_confirmed` (« l’infobulle nomme minecraft:coal ») ; cinq critères confirmés, mission `confirmed`. Aucune modification du code, aucune suite relancée.
- **Décisions** — Aucune.
- **Non terminé / blocages** — `learn` et sa réutilisation après redémarrage ; parcours `mcp --screen` avec `mutating` ; ID3 cas restant ; échelles 2 et 3. Jeu laissé ouvert en vue de jeu, monde modifié.
- **Passation** — Avec une autorisation distincte, qualifier `learn` puis `mcp --screen` ; restaurer le monde avant.

## 2026-12-13 — Correctif du cadre et lecture de Coal en jeu

- **Agent / modèle** — Codex au pilotage et aux opérations en jeu, `gpt-6.2-sol` au développement et `gpt-6-luna` à la revue indépendante.
- **Objectif de la session** — Corriger le repérage et la vérification du cadre reproduits en 10.25, puis rejouer le même essai sur le monde restauré.
- **Réalisé** — Le commit `d35e2e7` vérifie les quatre liserés pour chaque cadre candidat, reconnaît les deux géométries couvertes et exige un candidat unique. Quatre nouveaux tests couvrent notamment le liseré continu teinté, l’ambiguïté, les bords altérés et la preuve de lecture. Le bilan 10.26 et l’annonce de qualification de `screen-session` ont été mis à jour.
- **Vérifications** — 1 414 tests en simulation, dont deux sautés, sans échec. Ruff, `compileall`, `pip check` et `git diff --check` réussis. Revue indépendante sur 105 tests ciblés et rejeu des trames locales (trois `Coal`, aucun nom sur trois retours). Intégration publique JSON, MCP et `screen-session` vérifiée en simulation. En Minecraft Java 1.20.6 vanilla en solo (FTB), échelle 4, la restauration a comparé 22 fichiers et les trois survols ont lu `Coal` avec retour prouvé en 0,768 à 0,804 s. Le coffre puis Minecraft ont été fermés.
- **Décisions** — Qualification en direct du survol et de la lecture de cette infobulle de charbon. Les commits restent locaux.
- **Non terminé / blocages** — Mission avec confirmation par infobulle, apprentissage et réutilisation après redémarrage, puis requalification des parcours publics 10.19 et 10.20. Les autres objets et échelles n’ont pas été essayés pendant cette session.
- **Passation** — Après autorisation, restaurer le monde de qualification et vérifier une mission `json --screen` avec `mutating`. Relever la confirmation du nom avant le clic et vérifier l’effet depuis une nouvelle observation.

## 2026-12-13 — Premier essai de survol ID4 en jeu

- **Agent / modèle** — Codex au pilotage et aux opérations en jeu.
- **Objectif de la session** — Mesurer le survol d’une pile de charbon, la localisation et la lecture de l’infobulle et le retour du pointeur à l’échelle 4.
- **Réalisé** — Le script de restauration a comparé 22 fichiers. L’instance FTB autorisée a été relancée et seul `MinecraftIA-Qualification` a été ouvert. L’opérateur a préparé 16 charbons, ajusté la visée après un refus F3 puis ouvert le coffre par `screen-session`. Une lecture a établi que le coffre était ouvert avant le stationnement. La section 10.25 consigne le résultat. Minecraft a été fermé après l’essai.
- **Vérifications** — Sur `a78df6b`, Minecraft Java 1.20.6 vanilla en solo, échelle 4 et interface `en_us`. Les trois survols ont rendu le pointeur à son point de stationnement et ont duré de 0,650 à 0,664 s. Les trois lectures du nom ont échoué sur les liserés. En rejeu passif de la première trame, le liseré supérieur produit un candidat tronqué et les glyphes donnent `Coal` si la zone du texte est définie séparément.
- **Décisions** — Bilan de qualification partiel. Le lecteur d’infobulles présente un écart mesuré à corriger. Les missions et `learn` restent à qualifier.
- **Non terminé / blocages** — Correction du repérage et de la vérification du cadre, puis nouvel essai après autorisation. La copie de qualification a été modifiée par la préparation de l’essai et doit être restaurée avant la reprise.
- **Passation** — Rejouer les captures locales de 10.25 avec la police de l’instance, puis prévoir un essai du lecteur corrigé sur le monde restauré.

## 2026-12-13 — Revue indépendante et corrections d’ID4

- **Agent / modèle** — Codex au pilotage, `gpt-6.2-sol` au développement et `gpt-6-luna` à la revue indépendante et à sa clôture.
- **Objectif de la session** — Vérifier ID4 en simulation et corriger les écarts avant la qualification en jeu.
- **Réalisé** — Le commit `2c6f78d` revalide l’objet, la quantité et le contexte demandés par le catalogue, puis lie l’infobulle à la vignette survolée. Après un échec postérieur au déplacement, le retour au point de stationnement est tenté sous les gardes d’arrêt, de focus et de menu. La lecture après le retour confirme le stationnement. L’apprentissage utilise la trame garée de référence. Douze cas de régression couvrent ces changements. Le README et la section 10.24 ont été alignés sur le comportement vérifié.
- **Vérifications** — Revue de référence sur `c55f4e4`, 1 398 tests avec deux sauts. Sur `2c6f78d`, 1 410 tests avec deux sauts et aucun échec. Ruff, `compileall`, `pip check` et `git diff --check` réussis. Relecture indépendante après correction et 59 tests ID4 réussis. Intégration en simulation de `json --screen` et `mcp --screen` avec `mutating`, de `screen-session` avec `learn` et du rechargement de la calibration. Un échec simulé du remplacement de la calibration a conservé le fichier précédent au format 1.
- **Décisions** — Apprentissage par survol déclenché par la commande d’opérateur `learn`, conformément à la décision consignée dans `c55f4e4`. La modification locale annoncée lors de la reprise était absente. La version commitée de cette décision a servi de référence avec l’accord du joueur.
- **Non terminé / blocages** — La qualification ID4 en jeu attend l’autorisation du joueur. Rien n’a été lancé dans Minecraft pendant cette session. Les commits restent locaux.
- **Passation** — Après autorisation, restaurer `MinecraftIA-Qualification` dans l’instance FTB vanilla Minecraft Java 1.20.6. À l’échelle 4, mesurer la lecture, le délai et le retour du pointeur, puis vérifier l’apprentissage et son rechargement et requalifier 10.19 et 10.20 avec `mutating`.

## 2026-12-13 — Lot ID4 : câblage du survol (simulation, non vérifié indépendamment)

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, Sonnet au développement ; vérification indépendante non lancée (limite de 5 heures à 94 %).
- **Objectif de la session** — Décisions I4 et I5 : confirmation par l’infobulle de la pile source, apprentissage borné par survol.
- **Réalisé** — `ScreenControl.hover_slot` (pointeur seul, curseur vide prouvé, relâchement, regarage, lecture distincte) ; confirmation dans `transfer_exact` avant tout clic selon `confirm_by_tooltip` (`mutating` par défaut, `ambiguous`, `never`) avec motifs `tooltip_*` ; repérage de l’infobulle (`locate_tooltip`) ; `learn_by_hover` borné (`max_hover_per_read`, 12 par mission) avec écriture atomique de la calibration (format 1) ; commandes `hover` et `learn` de `screen-session`. 47 tests (`tests/test_screen_hover.py`), README, section 10.24 d’`execution-ecran.md`, Avancement ID4.
- **Vérifications** — Simulation : 1 398 tests, dont deux sautés, sans échec ; ruff, `compileall`, `pip check`, `git diff --check`, lancés par le chef de projet.
- **Décisions** — Joueur : apprentissage par survol réservé à la commande d’opérateur `learn` (option c) ; pas de déclenchement automatique en mission pour l’instant.
- **Non terminé / blocages** — Vérification indépendante (Haiku). Changement de comportement : avec le défaut `mutating`, `transfer_exact` exige désormais un fichier de langue et une infobulle lisibles (`never` rend l’ancien comportement) ; à requalifier en jeu (10.19, 10.20) avec la confirmation, puis apprentissage réel.
- **Passation** — Lancer la vérification indépendante d’ID4 dès que la limite d’usage le permet, puis qualifier en jeu.

## 2026-12-13 — ID3 en jeu : refus sûr

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Qualifier ID3 en direct, avec l’accord du joueur.
- **Réalisé** — `31e32c1` poussé avec l’accord du joueur. Monde restauré, instance relancée ; épée enchantée et charbon à reflet placés par `/item replace` ; mission `json --screen` (`id3.py`, `prep2.py`, copies locales sous `captures/qualification-e6/operateur/`). Section 10.23.
- **Vérifications** — Minecraft Java 1.20.6 vanilla, solo, échelle 4 : `open` et `close` confirmés, `transfer_exact` refusé sans entrée (`item_unidentified`, deux piles `unknown`).
- **Décisions** — Aucune.
- **Non terminé / blocages** — Cas d’une pile anonyme écartée (candidats lus excluant l’objet) non produit en jeu ; ID4 ; échelles 2 et 3. Jeu laissé ouvert, monde modifié.
- **Complément** — `context.observation.identity` relevé par l’opération `context` dans un second essai (monde restauré) : 1 identifiée, 2 non identifiées (`unknown`), 0 non lue.
- **Passation** — Engager ID4 (survol) ; produire en jeu le cas d’une pile anonyme écartée.

## 2026-12-13 — Lot ID3 : piles non identifiées dans le moteur (simulation)

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, Sonnet au développement, Haiku à la vérification indépendante.
- **Objectif de la session** — Décision I6 (option B) : distinguer une pile non identifiée d’une case non lue, protocole inchangé.
- **Réalisé** — Marqueur interne `Observation.unidentified` (jamais sérialisé), `Field.candidates` additif, motif de refus `item_unidentified`, `context.observation.identity` additif (`engine.py`, `screen_observation.py`, `screen_actions.py`, `screen_adapter.py`, `screen_templates.py`, `screen_policy.py`, texte de `screen_control.py`). Une pile non identifiée n’est jamais source ni stock ; elle n’est écartée que si ses candidats excluent l’objet et que le gabarit de l’objet est confirmé par une pile identifiée ; elle doit rester intacte après l’action. Sans gabarits actifs, comportement antérieur. 43 tests ajoutés ; docs (`identification-objets.md`, `manager.md`, README).
- **Vérifications** — Simulation : 1 351 tests, dont deux sautés, sans échec ; ruff, `compileall`, `pip check`, `git diff --check` ; revue indépendante sans écart bloquant (mineurs : `candidates` émis aussi pour les champs identifiés dans la sortie de lecture, additif ; marqueur inclus dans l’égalité d’`Observation`).
- **Décisions** — Chef de projet : masque corrigé dans `screen_policy` plutôt qu’un contournement dans l’adaptateur ; comportement antérieur conservé sans identification par gabarits.
- **Non terminé / blocages** — Qualification en jeu (objet enchanté ou teinté voisin, pile non identifiée du même objet, reflet animé face à `verify_transfer`) ; ID4 ; échelles 2 et 3.
- **Passation** — Proposer au joueur l’essai en jeu d’ID3, puis engager ID4.

## 2026-12-13 — Nouveau processus démarré coffre ouvert : qualification en jeu

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Qualifier en direct la règle de la section 10.21, avec l’accord du joueur.
- **Réalisé** — `b3c0c33` poussé avec l’accord du joueur. Monde restauré, instance relancée, coffre ouvert par une `screen-session`, puis second processus `json --screen` (`second.py`, copie locale sous `captures/qualification-e6/operateur/`). Section 10.22 d’`execution-ecran.md` ; dette retirée d’`etat.md`.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, instance FTB, échelle 4 : `state` lisible (mains et coffre `null`), trois refus sans entrée, `close` confirmé, mains relues vides. Aucune mesure automatisée nouvelle.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Échelles 2 et 3 (réglage du client à convenir avec le joueur), objets non plats, ID3, ID4. Jeu laissé ouvert en vue de jeu, 16 charbons dans l’inventaire.
- **Passation** — Contexte du chef de projet presque plein : prochain chef de projet à partir d’`etat.md` et de ce journal ; engager ID3 (piles non identifiées dans le moteur) et ID4 (survol).

## 2026-12-13 — Nouveau processus démarré coffre ouvert (simulation)

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, Sonnet au développement, Haiku à la vérification indépendante.
- **Objectif de la session** — Lever la dette « mains non établies coffre ouvert » entre processus.
- **Réalisé** — Analyse : seuls `open` et `sleep` dépendent des mains ; `close` dépend du curseur vide ; `transfer_exact` de l’identité du coffre ouvert. `screen_observation.py` publie `empty_hands = null` sous un menu (qualités `masked`, `unreadable`) ; `interactions.py` exige `empty_hands is True` pour `open` et `sleep` ; `engine.py` (`Engine.observe`) accepte une lecture `coffre` à l’origine sans démarrer la session (option B) ; annotation `state.Reading.empty_hands` en `bool | None`. Tests (`TestNewProcessOnAnAlreadyOpenChest` et tests de lecture, contrats, politique). Section 10.21 d’`execution-ecran.md`, phrase d’`observation-ecran.md` mise à jour.
- **Vérifications** — Simulation : 1 306 tests, dont deux sautés, sans échec ; ruff, `compileall`, `pip check`, `git diff --check` ; revue indépendante sans écart : aucun chemin ne traite des mains inconnues comme vides.
- **Décisions** — Joueur : `null` sous un menu ; option B pour le démarrage.
- **Non terminé / blocages** — Qualification en jeu (nouveau processus coffre ouvert : `state`, `close`, refus sans entrée) ; échelles 2 et 3 ; ID3, ID4.
- **Passation** — Qualifier 10.21 en jeu avec l’accord du joueur.

## 2026-12-13 — `transfer_exact` annoncé au niveau `direct`

- **Agent / modèle** — Claude Code (Opus 5.5).
- **Objectif de la session** — Aligner le contexte d’exécution sur la qualification en direct du chemin du catalogue (10.19, 10.20), à la demande du joueur.
- **Réalisé** — `EXECUTION_QUALIFICATION["transfer_exact"]` passe à `direct` avec les références 10.16, 10.19 et 10.20 (`runtime/screen_control.py`) ; deux tests alignés (`test_mc_screen_serve.py`) ; README (commande `transfer`, « Ce qui est qualifié ») et exemple de `docs/manager.md` mis à jour.
- **Vérifications** — Simulation : 1 298 tests, dont deux sautés, sans échec ; ruff, `compileall`, `git diff --check`.
- **Décisions** — Joueur : annoncer `transfer_exact` au niveau `direct`.
- **Non terminé / blocages** — Échelles 2 et 3, objets non plats, `request_reconcile` après un clic réel sans preuve ; dette `empty_hands` entre processus ; ID3, ID4.
- **Passation** — Traiter la dette `empty_hands`, puis ID3 et ID4.

## 2026-12-13 — Dépôt puis reprise par `json --screen` et `mcp --screen`

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Qualifier la reprise par le catalogue et le transport MCP, à la demande du joueur.
- **Réalisé** — `aeab7fc` et `e8e12e0` poussés avec l’accord du joueur. Jeu de nouveau trouvé fermé : monde restauré et instance relancée. Manageuse minimale (`aller_retour.py`, copie locale sous `captures/qualification-e6/operateur/`) : mission ouverture, dépôt, reprise, fermeture, par `json` puis par `mcp`. Section 10.20 d’`execution-ecran.md`.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, instance FTB, échelle 4 : deux missions `confirmed`, cinq critères chacune ; transferts en 1,7 à 1,8 s, preuve comprise. Aucune mesure automatisée nouvelle (documentation seulement).
- **Décisions** — Aucune.
- **Non terminé / blocages** — Niveau `direct` de `transfer_exact` dans le contexte d’exécution (le chemin du catalogue est désormais qualifié en direct) ; échelles 2 et 3 ; dette `empty_hands` entre processus ; ID3, ID4. Jeu laissé ouvert en vue de jeu, 16 charbons dans l’inventaire.
- **Passation** — Faire passer `EXECUTION_QUALIFICATION["transfer_exact"]` au niveau `direct` avec une référence à 10.20, puis traiter la dette `empty_hands`.

## 2026-12-13 — Lecture d’écran : mesure en jeu

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Mesurer en jeu l’effet de l’optimisation de la lecture.
- **Réalisé** — `8c103b9` poussé avec l’accord du joueur. Monde restauré, instance relancée, vue préparée. Requêtes `state` chronométrées par `json --screen` et profil d’une `observe` en lecture seule. Mesures consignées dans `observation-ecran.md`.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, instance FTB, 2752 × 1104, échelle 4 : `state` 0,13 à 0,17 s (au lieu de ≈ 0,75 s), première 0,9 à 1,0 s (au lieu de 1,6 à 1,9 s), capture ≈ 34 ms par image.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Après accord du joueur, monde restauré et jeu relancé (il avait été fermé) : coffre ouvert 0,16 à 0,18 s par `state`, `open` 0,75 s, `close` 0,56 s, dans un même processus `json --screen`. Un nouveau processus ne lit toujours pas un coffre ouvert par un autre (`empty_hands`, dette). Jeu laissé ouvert en vue de jeu, 16 charbons dans l’inventaire.
- **Passation** — Qualifier le retrait et `mcp --screen` ; traiter la dette `empty_hands` entre processus.

## 2026-12-13 — Lecture d’écran accélérée (simulation)

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, Sonnet au développement, Haiku à la vérification indépendante.
- **Objectif de la session** — Réduire la durée d’une lecture (≈ 0,75 s en jeu, pour une limite de 1,5 s entre lecture et envoi).
- **Réalisé** — Masques de couleur canal par canal (`screen_pixels.py`, nouveau), fenêtre candidate pour `slot_frames`, sondes de `find_buttons`, `is_blank_frame`, `scan_dimmed_f3`, `screen_text`. Deux tests de performance à 2752 × 1104, tests d’équivalence (`test_screen_pixels.py`). Section 1.21 d’`observation-ecran.md`. Un test du moteur devenu instable (5 échecs sur 15) : il dépendait de la durée de lecture (saut de position de 4 blocs jugé plausible seulement si la lecture dure plus de 32 ms) ; rendu déterministe par une vitesse maximale explicite, la détection de téléportation restant couverte par ses propres tests.
- **Vérifications** — Simulation : 1 298 tests, dont deux sautés, sans échec ; test corrigé 20 et 15 fois sans échec ; ruff, `compileall`, `pip check`, `git diff --check`. Revue indépendante : 0 différence sur 4 788 résultats (266 captures réelles, échelles 2 à 4) entre l’ancien et le nouveau code.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Mesure en jeu (capture Windows, première lecture de 1,6 à 1,9 s non reproduite hors jeu) ; accord du joueur requis pour relancer le jeu.
- **Passation** — Mesurer en jeu `state` par `json --screen`, puis qualifier le retrait et `mcp --screen`.

## 2026-12-13 — Mission complète par `json --screen` qualifiée en direct

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, aux opérations en jeu et au correctif.
- **Objectif de la session** — Mission de dépôt de charbon identifié par `json --screen`, avec l’accord du joueur.
- **Réalisé** — `6b089cd` poussé avec l’accord du joueur. Monde restauré, instance relancée. Deux refus avant entrée analysés (identifiants de requête déjà en mémoire ; âge de lecture borné sur une lecture antérieure à la relecture de contrôle). Correctif de `engine.py` et test associé. Troisième passage : mission confirmée (quatre critères). Section 10.19 d’`execution-ecran.md`.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, instance FTB, échelle 4. Simulation : 1 288 tests, dont deux sautés, sans échec ; ruff, `compileall`, `pip check`, `git diff --check`.
- **Décisions** — Chef de projet : la relecture de même preuve après l’enregistrement de la proposition sert de référence d’âge (correctif courant, sans effet sur le protocole).
- **Non terminé / blocages** — Retrait, `mcp --screen`, échelles 2 et 3, niveau `direct` de `transfer_exact`, ID3 et ID4. Une lecture d’écran dure ≈ 0,75 s à cette résolution : marge faible face aux 1,5 s.
- **Passation** — Mesurer et réduire le temps de lecture en vue de jeu, puis qualifier le retrait et `mcp --screen`.

## 2026-12-13 — Identification par gabarits : premier essai en jeu

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Mesurer en jeu l’identification d’un charbon par les gabarits du jar.
- **Réalisé** — `e17ceb7` et `1507396` poussés avec l’accord du joueur. Monde restauré, instance relancée par l’opérateur, `client_jar` ajouté à une copie locale de la configuration de qualification. Charbon lu `minecraft:coal` ×16 en case 54 (menu du coffre), puis en case 0 du coffre après `transfer 54`, par `mc.py observe` en lecture seule.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, instance FTB, échelle 4. Aucune mesure automatisée nouvelle (documentation seulement).
- **Décisions** — Aucune.
- **Non terminé / blocages** — Mission `json --screen` avec `transfer_exact` par le catalogue (accord du joueur) ; échelles 2 et 3 ; ID3 et ID4. Jeu laissé ouvert, coffre ouvert, monde modifié.
- **Passation** — Proposer la mission `json --screen` (dépôt ou retrait de charbon identifié) avec la configuration `config-identification.json` locale.

## 2026-12-13 — Lot ID2 : sources, configuration, cache et lecteur composite (simulation)

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, Sonnet au développement, Haiku à la vérification indépendante.
- **Objectif de la session** — Rendre les gabarits d’ID1 utilisables par l’observateur d’écran.
- **Réalisé** — `runtime/client_files.py`, `runtime/identity_store.py` (nouveau), `runtime/screen_observer.py`, `src/minecraftia/state.py`, `src/minecraftia/screen_identity.py` (nouveau), README, 49 tests (`test_client_resources.py`, `test_screen_identity.py`). Ordre de priorité des packs aligné dans `identification-objets.md` (décroissant). Avancement consigné.
- **Vérifications** — Simulation : 1 287 tests, dont deux sautés, sans échec ; ruff, `compileall`, `pip check`, `git diff --check` ; revue indépendante sans écart bloquant (mineurs : clé additive `identity_sources` au contexte, constantes homonymes 16/17, protection du cache dépendante d’`instance_dir`). Hors jeu sur le jar réel : construction correcte, mais aucune identification réussie sur les captures existantes.
- **Décisions** — Chef de projet : garder la clé additive `identity_sources` (informative, absente sans configuration).
- **Non terminé / blocages** — Mesure en jeu d’un charbon dans une case de coffre (accord du joueur requis) ; barre rapide translucide et pile portée à traiter en ID3/ID4.
- **Passation** — Proposer au joueur un essai hors entrée de jeu (capture d’un coffre ouvert contenant du charbon, avec `client_jar` configuré dans la configuration de qualification), puis ID3 et ID4.

## 2026-12-13 — Lot ID1 : gabarits d’objets plats (simulation)

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, Sonnet au développement, Haiku à la vérification indépendante.
- **Objectif de la session** — Premier lot de l’identification des objets : module pur de gabarits.
- **Réalisé** — `src/minecraftia/screen_templates.py` (résolution des modèles, gabarits, appariement anti-devinette, `TemplateIconReader`, pile portée, table des indiscernables) et 39 tests synthétiques. Corrections du chef de projet après vérification : assertion trop large resserrée, JSON très imbriqué refusé au lieu de lever `RecursionError`. Avancement consigné dans `identification-objets.md`.
- **Vérifications** — Simulation : 1 237 tests, dont un sauté, sans échec ; ruff, `compileall`, `pip check`, `git diff --check`. Mesures en lecture seule sur le jar 1.20.6 : 477 plats couverts, 22 ambigus, 455 identifiables, ≈ 5 ms par case.
- **Décisions** — Aucune nouvelle.
- **Non terminé / blocages** — ID2 à ID4 ; quantité à trois chiffres non neutralisée (limite notée).
- **Passation** — Engager ID2 : lecture des sources (jar, packs), clés `screen.client_jar`, `resource_sources`, `identity`, cache sous `reports/`, lecteur composite.

## 2026-12-13 — Proposition d’identification des objets à l’écran

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, Sonnet à la conception.
- **Objectif de la session** — Concevoir l’identification des objets, bloquante pour une mission complète par `json --screen`.
- **Réalisé** — `docs/identification-objets.md` : état actuel, sources d’identité, recommandation (gabarits depuis le jar client pour 474 objets plats, infobulle et apprentissage pour les autres, refus en cas de doute), impacts, questions I1–I10, lots ID1–ID6. Ressources de l’instance lues en lecture seule ; aucune copie dans le dépôt.
- **Vérifications** — Mesures hors jeu : gabarit du charbon concordant sur une capture existante ; coûts estimés (0,5 s de construction, 1 ms par case). Aucun code.
- **Décisions** — Joueur : I1–I10 validées telles quelles.
- **Non terminé / blocages** — Lots ID1 à ID4 ; échelles GUI 2 et 3 de la série 1 à convenir (réglages du client non modifiés par l’outil).
- **Passation** — Engager ID1 (gabarits purs) et ID2 (sources, configuration, cache), puis ID3 et ID4.

## 2026-12-13 — Premier essai d’E6.6 en direct

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Mener une mission par `json --screen --world` dans le monde de qualification.
- **Réalisé** — `b7209f8` poussé avec l’accord du joueur. Monde restauré, instance relancée par l’opérateur. Mission créée et définie ; `open` confirmé ; stationnement interne prouvé ; `transfer_exact` refusé avant entrée (charbons non identifiés) ; coffre refermé par l’opérateur. Section 10.18 d’`execution-ecran.md`.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, instance FTB, code `b7209f8`. Journal local `reports/screen-json-*.jsonl`.
- **Décisions** — Aucune ; la suite dépend de l’identification des objets, à concevoir avec le joueur.
- **Non terminé / blocages** — Parcours de mission complet par le catalogue. Jeu ouvert, monde modifié (16 charbons dans l’inventaire).
- **Passation** — Proposer au joueur la conception de l’identification des objets à l’écran (gabarits d’icônes en lecture seule), puis requalifier la mission `json --screen`.

## 2026-12-13 — Lot E6.6 : `json --screen` et `mcp --screen` en simulation

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, Sonnet au développement (deux passes), Haiku à la vérification indépendante.
- **Objectif de la session** — Exposer le backend écran à la manageuse par `json` et `mcp`.
- **Réalisé** — `--screen` dans `scripts/mc.py` (`serve_screen`, `prepare_screen_control`, `ServeJournal`), `context.observation.execution` et stationnement interne dans `runtime/screen_control.py`, crochets facultatifs dans `engine.py`, texte de `screen_adapter.capability_limits`, README, `control-windows.md`, `manager.md`, 27 tests (`tests/test_mc_screen_serve.py`). Deuxième passe : `--world` obligatoire (mémoire `screen.<monde>`) et stationnement avant lecture. Section 10.17 d’`execution-ecran.md`.
- **Vérifications** — Simulation : 1 199 tests, dont un sauté, sans échec ; ruff, `compileall`, `pip check`, `git diff --check` ; revue indépendante sans écart bloquant. Un test existant inversé volontairement (exposition derrière `--screen`).
- **Décisions** — Joueur : suivre la section 5.1 (`--world` obligatoire avec `--screen`). Chef de projet : ma première consigne excluait à tort toute mémoire ; corrigée.
- **Non terminé / blocages** — Qualification d’E6.6 en jeu (accord du joueur).
- **Passation** — Après accord, mission `json --screen --world` dans le monde de qualification restauré.

## 2026-12-13 — `transfer_exact` qualifié en direct

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Qualifier le transfert d’une pile entière dans les deux sens.
- **Réalisé** — `a026d35` poussé avec l’accord du joueur. Monde restauré, instance relancée par l’opérateur. `open`, `pickup`, `place`, `transfer 0` (arrivée en case 62), `transfer 62` (retour au coffre) et `close` confirmés dans une seule `screen-session`. Section 10.16 d’`execution-ecran.md`.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, instance FTB, code `a026d35`. Preuve de chaque transfert par relecture garée ; aucun effet en attente.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Fusion dans une pile identique, destination sans case vide, chemin `Engine.propose`. Jeu ouvert, monde modifié.
- **Passation** — E6.6 (intégration `json`/`mcp --screen`) après accord du joueur, ou les cas restants de `transfer_exact`.

## 2026-12-13 — Lot E6.5 : `transfer_exact` en simulation

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, Sonnet au développement, Haiku à la vérification indépendante.
- **Objectif de la session** — Rendre `transfer_exact` exécutable par le backend écran, pile entière, Maj + clic gardé.
- **Réalisé** — `prepare_transfer`, `verify_transfer`, `resolve_transfer_source`, `TransferExpectation`, `_stack_context` dans `screen_actions.py` ; `transfer_slot`, chemin moteur et commande `transfer <case>` dans `runtime/screen_control.py` ; README ; 42 tests. Section 10.15 d’`execution-ecran.md`.
- **Vérifications** — Simulation : 1 172 tests, dont un sauté, sans échec ; ruff, `compileall`, `pip check`, `git diff --check` ; revue indépendante sans écart bloquant (trois remarques mineures portées en dette).
- **Décisions** — Ordre de remplissage du jeu non deviné : case vide lue exigée, arrivée exacte prouvée. Aucun renvoi automatique.
- **Non terminé / blocages** — Qualification en direct de `transfer_exact` (accord du joueur).
- **Passation** — Après accord, restaurer le monde et transférer 16 charbons coffre → joueur puis retour dans une seule `screen-session`.

## 2026-12-13 — Répétabilité de la séquence E6.4

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Établir la répétabilité de `open → pickup → place → close` en jeu.
- **Réalisé** — Trois essais, chacun avec fermeture propre du jeu, restauration du monde et relance de l’instance FTB par l’opérateur (accord du joueur). Trois séquences sur trois confirmées, quatre avec l’essai précédent. Section 10.14 d’`execution-ecran.md`. Outils d’opérateur copiés dans `captures/qualification-e6/operateur/` (ignoré).
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, instance FTB, code `33fbb0a`. Ouverture 172 ms ; stationnement après pose entre 640 et 688 ms ; une case non lue à la prise et à la pose ; aucune trace de refus.
- **Décisions** — Aucune correction de garde.
- **Non terminé / blocages** — Cause du refus de la section 10.11 ; durée réelle de stabilisation après `open`. Monde modifié, jeu ouvert.
- **Passation** — E6.5 (`transfer_exact`, pile entière).

## 2026-12-13 — Séquence E6.4 complète en direct

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Rejouer `open → pickup → place → close` avec les traces de stationnement.
- **Réalisé** — Monde restauré (22 fichiers identiques). Préparation par l’opérateur (entretien, regard, `/give`, molette). Les quatre actions confirmées dans une seule `screen-session --trace-dir` ; stationnement sous titre masqué accepté. Section 10.13 d’`execution-ecran.md`.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, instance FTB, code `4c90eb9`. Ouverture : première trame à 172 ms. Prise et pose prouvées par relecture (1 case non lue). Fermeture confirmée, aucun effet en attente.
- **Décisions** — Aucune correction de garde : le refus antérieur ne s’est pas reproduit.
- **Non terminé / blocages** — Répétabilité de la séquence ; cause du refus de la section 10.11. Monde modifié (16 charbons dans le coffre), jeu ouvert.
- **Passation** — Après accord, répéter la séquence après restauration avec `--trace-dir`, puis E6.5.

## 2026-12-13 — Diagnostic discriminant du refus de stationnement

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et à l’intégration, Sonnet au développement, Haiku à la vérification indépendante.
- **Objectif de la session** — Rendre discriminant le refus `park_context_changed` après la pose, sans changer les gardes.
- **Réalisé** — `ParkRefused` et motifs précis (`check`) dans `screen_actions.py` ; preuves scalaires `data` dans le journal et traces PNG facultatives (`ScreenControl.trace_dir`, `write_png`) dans `runtime/screen_control.py` ; option `mc.py screen-session --trace-dir`, validée avant la construction (correction du chef de projet) ; README ; 16 tests. Rejeu hors jeu : curseur et âge écartés, panneau stable au repos. Section 10.12 d’`execution-ecran.md`.
- **Vérifications** — Simulation : 1 130 tests, dont un sauté, sans échec ; ruff, `compileall`, `pip check`, `git diff --check` ; revue indépendante sans écart bloquant. Après la dernière correction, ruff et 31 tests ciblés.
- **Décisions** — Code publié inchangé, motif précis additif. Aucune correction de garde avant une trace en jeu.
- **Non terminé / blocages** — Essai en jeu avec `--trace-dir` à autoriser ; monde à restaurer.
- **Passation** — Après accord, restaurer `MinecraftIA-Qualification` et rejouer `open → pickup → place → close` dans une seule `screen-session --trace-dir reports/…`.

## 2026-12-13 — Stationnement refusé sur la dernière trame en direct

- **Agent / modèle** — Codex au pilotage et aux opérations en jeu.
- **Objectif de la session** — Qualifier les quatre actions E6.4 après le correctif de stationnement sous titre masqué.
- **Réalisé** — Sauvegarde de référence restaurée et vérifiée. Ouverture et prise des 16 charbons sans identifiant confirmées. Clic de pose émis une fois. L’exécuteur a refusé le stationnement sur sa trame finale. La réconciliation dans la même session est restée suspendue. Section 10.11 d’`execution-ecran.md`.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, instance FTB, code `b91540a`. Première trame de preuve d’ouverture à 172 ms. Refus du stationnement à 703 ms après le clic. Six comparaisons passives ultérieures concordantes sur le panneau, le curseur et la fenêtre. `git diff --check` sur les documents modifiés.
- **Décisions** — Arrêt après réconciliation sans preuve. Aucun renvoi de clic ou déplacement de récupération après le refus.
- **Non terminé / blocages** — La preuve de pose et la fermeture restent à qualifier. Monde modifié, coffre ouvert. Le motif agrégé ne permet pas de retrouver la condition divergente sur la trame refusée.
- **Passation** — Rendre le diagnostic de la confirmation discriminant. Obtenir l’autorisation d’essai, restaurer `MinecraftIA-Qualification` et rejouer la séquence.

## 2026-12-13 — Stationnement sous titre masqué vérifié en simulation

- **Agent / modèle** — Codex à l’intégration, GPT-6.2 Sol au développement, GPT-6 Luna à la vérification indépendante.
- **Objectif de la session** — Rétablir la preuve de pose quand l’infobulle de la destination masque le titre du coffre.
- **Réalisé** — Lecture interne de continuité pour la pose en attente, vérification du panneau sur une capture de l’exécuteur et un déplacement borné, suivi de la preuve normale du coffre et de la pose. Sept régressions et section 10.10 d’`execution-ecran.md`.
- **Vérifications** — Sur `1342146` avec le correctif, 1 114 tests, dont un sauté, sans échec. Ruff, `compileall`, `pip check` et `git diff --check` réussis. Revue indépendante des chemins nominaux et des refus. Rejeu des trames client existantes avec ancre de coffre reconstituée et quatre commandes confirmées dans une seule `screen-session` simulée.
- **Décisions** — Publication de l’interface inconnue jusqu’à la lecture d’un titre accepté. La voie de stationnement ne donne accès qu’à un déplacement dans le contexte du clic de pose déjà émis. Aucune répétition du mouvement à la réconciliation.
- **Non terminé / blocages** — Preuve de pose et fermeture à qualifier en jeu. Le monde de qualification a été modifié lors du dernier essai et doit être restauré.
- **Passation** — Après autorisation, restaurer `MinecraftIA-Qualification` et rejouer les quatre commandes dans un seul processus sur l’instance FTB vanilla 1.20.6.

## 2026-12-12 — Rejeu du titre masqué et interruption

- **Agent / modèle** — Codex au rejeu, GPT-6.2 Sol au diagnostic du correctif.
- **Objectif de la session** — Reproduire hors jeu la suspension observée après la pose.
- **Réalisé** — Le rejeu confirme le titre masqué, la géométrie brute du coffre et le curseur sur la destination. Le lecteur publie une interface inconnue et ne demande pas le stationnement.
- **Vérifications** — Rejeu des trames client existantes et `git diff --check` sur `1342146`.
- **Décisions** — Préserver la continuité d’un coffre déjà établi pour autoriser le seul déplacement du pointeur, puis exiger une relecture complète pour la preuve de pose.
- **Non terminé / blocages** — L’agent a été rappelé à 98 % de la fenêtre d’usage de cinq heures. Le diagnostic était disponible et le correctif n’avait pas commencé.
- **Passation** — Reprendre l’implémentation à la réinitialisation du compteur en conservant les gardes Q7 et Q10.

## 2026-12-12 — Clic de pose émis sous la garde Q7

- **Agent / modèle** — Codex au pilotage et aux opérations en jeu.
- **Objectif de la session** — Requalifier la séquence E6.4 après l’optimisation de la garde du clic.
- **Réalisé** — Sauvegarde de référence restaurée et vérifiée. Ouverture et prise de la pile de 16 charbons sans identifiant prouvées dans une seule `screen-session`. Pose émise sous la garde Q7 puis suspendue faute d’interface établie. Section 10.9 d’`execution-ecran.md`.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, instance FTB, code `0be41e0`. Première trame de preuve d’ouverture à 172 ms. Capture passive après la suspension. Géométrie du coffre reconnue, bande sombre sur le titre, stationnement non demandé. `git diff --check` sur les documents modifiés.
- **Décisions** — Arrêt de la séquence après suspension de la preuve. Aucun renvoi du clic.
- **Non terminé / blocages** — La preuve de pose et la fermeture restent à qualifier. Monde modifié, coffre ouvert, état de la destination et du curseur non établi par le moteur.
- **Passation** — Reproduire hors jeu la relecture du titre masqué à partir des captures locales. Proposer une reprise de stationnement qui conserve les validations Q7 et Q10. Restaurer le monde avant le prochain essai autorisé.

## 2026-12-12 — Suppression de la relecture géométrique Q7

- **Agent / modèle** — Codex à l’intégration, GPT-6.2 Sol au développement, GPT-6 Luna à la vérification indépendante.
- **Objectif de la session** — Réduire le temps de calcul entre le dernier survol et la décision de la garde de pose.
- **Réalisé** — La confirmation et la cible réutilisent la géométrie de la même trame (`screen_click.py`, `screen_menus.py`). Régression dans `test_screen_click.py` pour compter une analyse par capture. Sur les mêmes captures client rejouées hors jeu, la médiane de ce calcul est passée de 203 à 93 ms.
- **Vérifications** — Sur `faf1c67` avec le correctif, 1 107 tests, dont un sauté, sans échec dans la suite complète. Ruff, `compileall`, `pip check` et `git diff --check` réussis. Revue indépendante des gardes et 151 tests ciblés des clics et des menus réussis. Test de budget d’observation isolé à 235 ms après un dépassement à 308 ms pendant les suites parallèles. Séquence de quatre commandes prouvée par `screen-session` en simulation.
- **Décisions** — La limite Q7 reste de 250 ms. La capture indépendante avant l’appui reste requise.
- **Non terminé / blocages** — La pose et la fermeture restent à qualifier en jeu. Dernier état connu du monde de qualification : coffre ouvert, pile au curseur.
- **Passation** — Après autorisation, restaurer `MinecraftIA-Qualification` et rejouer les quatre commandes dans un seul processus sur l’instance FTB vanilla 1.20.6.

## 2026-12-12 — Ouverture et prise E6.4 confirmées en direct

- **Agent / modèle** — Codex au pilotage et aux opérations en jeu.
- **Objectif de la session** — Qualifier `open`, prise, pose et `close` par `screen-session` après accord du joueur.
- **Réalisé** — Restauration vérifiée du monde de référence, préparation de 16 charbons, sélection d’une case vide et visée du coffre. Une tentative de lecture F3 a refusé `open` avant entrée. Après réglage de la visée, la session de qualification a prouvé `open` et la prise de la pile sans identifiant. Section 10.7 d’`execution-ecran.md`.
- **Vérifications** — Minecraft Java 1.20.6 vanilla en solo, instance FTB, code `40cfe66`. Première trame de la rafale qui prouve l’ouverture à 172 ms après l’entrée. Pose refusée avant clic pour `stale_capture`. Mesures hors jeu sur des captures client existantes et `git diff --check`.
- **Décisions** — Arrêt de la séquence au refus de pose. La limite Q7 de 250 ms reste la borne de travail pour le diagnostic.
- **Non terminé / blocages** — Pose et fermeture par la session. Jeu ouvert, coffre ouvert, pile au curseur, sauvegarde de qualification modifiée.
- **Passation** — Réduire le travail après la capture de garde et vérifier en simulation. Obtenir l’autorisation du prochain essai, restaurer le monde et rejouer la séquence complète.

## 2026-12-12 — Correctifs E6.4 en simulation

- **Agent / modèle** — Codex au pilotage et à l’intégration, GPT-6.2 Sol au développement, GPT-6 Luna à la vérification indépendante.
- **Objectif de la session** — Corriger les trois écarts de la qualification partielle de `screen-session` et remettre à jour la feuille de route.
- **Réalisé** — Barrière de capture après `open` et horodatages dans le journal. Prise et pose d’une pile sans identifiant prouvées par son rendu et sa quantité, avec garde avant la pose. Conservation séparée de la case choisie et de la preuve de main secondaire. Régressions, README et section 10.6 d’`execution-ecran.md`.
- **Vérifications** — Sur `c47b698` avec les correctifs, `unittest` a exécuté 1 106 tests, dont un sauté, sans échec. Ruff, `compileall`, `pip check` et `git diff --check` ont réussi. Revue indépendante et 404 tests ciblés. Séquence `screen-session` à quatre commandes en simulation et rejeu des captures garées existantes pour la preuve visuelle.
- **Décisions** — Délai d’ouverture provisoire de 150 ms avec 20 ms de marge d’horloge Windows, à mesurer en jeu. L’identité de la pile reste inconnue après la preuve visuelle.
- **Non terminé / blocages** — Autorisation d’essai en attente. Le dernier état en jeu signalé est un coffre fermé dans un monde modifié.
- **Passation** — Après autorisation, restaurer `MinecraftIA-Qualification` et qualifier l’ouverture, la prise, la pose et la fermeture avec une seule `screen-session` sur l’instance FTB vanilla 1.20.6. Relever le délai de stabilisation, puis poursuivre E6.5.

## 2026-12-12 — Reprise de la qualification d’E6.4 en direct

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Ouvrir, prendre, poser et fermer par `screen-session` avec `require_day: false`.
- **Réalisé** — `open` émis et coffre ouvert, preuve lue trop tôt (`settle` 0) ; prise, pose et fermeture refusées sans entrée (objet non identifié, mains non établies). Section 10.5 de `docs/execution-ecran.md`.
- **Vérifications** — Journaux JSONL locaux ; aucun code modifié.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Trois écarts simulation/jeu à corriger ; usage à 90 % de la fenêtre de 5 h, aucun nouvel agent lancé. Jeu ouvert, coffre fermé, monde modifié.
- **Passation** — Corriger `settle` d’`open`, la préparation de prise/pose sans identité d’objet et les mains coffre ouvert, puis requalifier.

## 2026-12-12 — Règle du jour confirmé propre à la session

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et à la vérification, Sonnet au développement.
- **Objectif de la session** — Appliquer la décision du joueur : la règle « un coffre exige le jour confirmé » est une contrainte de mission.
- **Réalisé** — Clé facultative `require_day` (défaut vrai) dans `state.py`, appliquée par `screen_policy.py`, `screen_adapter.py`, `engine.py`, `interactions.py`, `navigation.py`, transmise par `mc.py` ; README ; 4 tests. Champ additif dans `asdict(config)` (protocole v1 compatible). Configuration locale de qualification à `false`.
- **Vérifications** — `ruff check`, `compileall`, `pip check`, `git diff --check` OK ; 1096 tests, dont 1 sauté.
- **Décisions** — Joueur : règle de mission. Chef de projet : la priorité du lit la nuit confirmée reste (règle de sommeil).
- **Non terminé / blocages** — Reprendre la qualification d’E6.4 en direct.
- **Passation** — Ouvrir, prendre, poser et fermer par `screen-session`.

## 2026-12-12 — Session d’opérateur en direct (E6.4)

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Qualifier E6.4 en direct par `mc.py screen-session`.
- **Réalisé** — `3efaaf3` poussé avec l’accord du joueur ; monde restauré. Entretien résolu par la session. `open` refusé sans entrée : capacité retirée faute de jour confirmé. Configuration locale du monde de qualification créée (ignorée). Section 10.5 de `docs/execution-ecran.md`.
- **Vérifications** — Journaux JSONL locaux sous `reports/` ; aucun code modifié.
- **Décisions** — Aucune ; décision du joueur attendue sur la règle du jour confirmé.
- **Non terminé / blocages** — Ouverture, prise, pose et fermeture par la session ; jeu ouvert, monde modifié (16 charbons donnés, vue tournée).
- **Passation** — Après la décision du joueur, reprendre la qualification d’E6.4.

## 2026-12-12 — Lot E6.4 : open, close, prise et pose prouvées, `screen-session`

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et à la vérification, Sonnet au développement.
- **Objectif de la session** — Livrer le lot E6.4 de [execution-ecran.md](../execution-ecran.md).
- **Réalisé** — `af828d3` poussé avec l’accord du joueur. `engine.py` : `refused_before_input`, refus sans `pending` ; `screen_actions.py` : `prepare_stack`, `arm_stack`, `verify_pickup`, `verify_place`, `make_planner` ; `runtime/screen_control.py` : `pickup_slot`, `place_slot`, `reconcile_stack`, `screen_session` ; `scripts/mc.py screen-session` ; README ; 50 tests. Section 10.4 de `docs/execution-ecran.md`.
- **Vérifications** — `ruff check`, `compileall`, `pip check`, `git diff --check` OK ; 1092 tests, dont 1 sauté. Protocole v1 inchangé (`refused` / `precondition` existait).
- **Décisions** — Prise et pose prouvées par le contenu des cases, au plus 4 cases non lues.
- **Non terminé / blocages** — Qualification en direct d’E6.4 ; abandon du `pending` moteur ; jeu ouvert, monde modifié.
- **Passation** — Restaurer le monde, qualifier E6.4 par `screen-session`, puis E6.5.

## 2026-12-12 — Pose qualifiée en direct

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Qualifier la pose d’une pile portée par clic gardé.
- **Réalisé** — `180b714` poussé avec l’accord du joueur. Charbon pris en case 54 puis posé en case 0 du coffre, chaque fois par un clic gardé unique du moteur. Section 10.3 de `docs/execution-ecran.md`.
- **Vérifications** — Journaux JSON et captures opérateur locaux ; aucun code modifié.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Monde modifié (16 charbons dans le coffre de référence), jeu ouvert : restaurer avant le prochain essai.
- **Passation** — Lancer E6.4.

## 2026-12-12 — Preuve de pose d’une pile portée

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, aux captures en jeu et à la vérification, Sonnet au développement.
- **Objectif de la session** — Permettre à la garde du clic de poser une pile portée.
- **Réalisé** — `d3f8c6f` poussé avec l’accord du joueur. Quatre captures réelles d’une pile portée (locales, ignorées), prise par le moteur. `screen_menus.py` : `carried_zone`, `carried_slot_thumbnail`, constantes `CARRIED_*`, argument `carried` de `hovered_slot_thumbnail` ; `screen_click.py` : preuve de pose ; 27 tests.
- **Vérifications** — `ruff check`, `compileall`, `git diff --check` OK ; 1042 tests, dont 1 sauté ; rejeu conforme.
- **Décisions** — Tolérance de position de la pile portée à 1 px GUI, contenu exact (décision technique du chef de projet, mesures à l’appui).
- **Non terminé / blocages** — Qualifier la pose en direct ; jeu ouvert, monde modifié (charbon).
- **Passation** — Qualifier la pose, puis E6.4.

## 2026-12-12 — Clic gardé qualifié en direct (prise)

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, aux opérations en jeu et au correctif.
- **Objectif de la session** — Qualifier le clic gardé en direct : prendre puis reposer le charbon.
- **Réalisé** — `2c8e451` poussé avec l’accord du joueur. Correctif `screen_click.py` : les confirmations antérieures sont calculées avant la dernière capture (refus `stale_capture` à 312 ms en direct). Prise qualifiée (trame de l’exécuteur à 93 ms de l’appui). Pose refusée sans clic, pile portée sur la case. Section 10.3 de `docs/execution-ecran.md`.
- **Vérifications** — `ruff check`, `compileall`, `git diff --check` OK ; 1015 tests, dont 1 sauté.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Preuve de la pose d’une pile portée ; jeu ouvert, monde modifié (charbon).
- **Passation** — Prouver la pose, puis E6.4.

## 2026-12-12 — Lecture stricte de la case survolée

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, aux captures en jeu et à la vérification, Sonnet au développement.
- **Objectif de la session** — Débloquer la garde du clic sur une case survolée.
- **Réalisé** — `5754660` poussé avec l’accord du joueur. Quatre captures réelles de cases survolées (locales, ignorées) ; une première série perdue, la partie étant en pause et la caméra tournée par le pointeur, vue rétablie. `screen_menus.py` : `veil_pixels`, `hovered_slot_thumbnail`, `hovered_target`, `MenuStyle.hover_alpha` ; `screen_click.py` : preuve stricte de la case survolée ; 18 tests.
- **Vérifications** — `ruff check`, `compileall`, `git diff --check` OK ; 1015 tests, dont 1 sauté ; rejeu des captures conforme.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Qualifier le clic en direct ; jeu ouvert, monde modifié (charbon, nuit).
- **Passation** — Qualifier le clic, puis E6.4. L’outil opérateur doit vérifier le menu ouvert avant de déplacer le pointeur.

## 2026-12-12 — Regard et clic gardé en direct

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, aux opérations en jeu et au correctif.
- **Objectif de la session** — Qualifier en direct le regard et le clic gardé.
- **Réalisé** — `4b08c8f` poussé avec l’accord du joueur ; monde restauré. Correctif de `look_by` (`runtime/screen_control.py`) : attente jusqu’à l’instant de preuve avec 20 ms de marge, relectures bornées sur verdict « relire » ; 2 tests. Regard qualifié sur les deux axes, gain mesuré 0,15 °/compte. Clic refusé sans entrée : case survolée illisible. Section 10.2 de `docs/execution-ecran.md`.
- **Vérifications** — `ruff check`, `compileall`, `git diff --check` OK ; 997 tests, dont 1 sauté.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Lecture d’une case survolée (bloquant pour le clic) ; seuil de distance du bloc visé ; jeu ouvert, monde modifié (charbon).
- **Passation** — Faire lire la case survolée, requalifier le clic, puis E6.4.

## 2026-12-12 — Lot E6.3 : clic gardé et regard

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et à la vérification, Sonnet au développement.
- **Objectif de la session** — Livrer le lot E6.3 de [execution-ecran.md](../execution-ecran.md).
- **Réalisé** — `be5b9a1` poussé avec l’accord du joueur. `src/minecraftia/screen_click.py` (séquence gardée, motifs de refus, `ClickAttempt`), `src/minecraftia/screen_aim.py` (gain estimé puis mesuré par F3, tolérance, absence de rotation), `runtime/screen_control.py` (`confirm` dans `ScreenInputs.run`, `click_slot`, `look_by`, calibration locale) ; 76 tests ; `HoverSource` et `SimCamera`. Script local non exécuté `captures/qualification-e6/clic_regard_direct.py`.
- **Vérifications** — `ruff check`, `compileall`, `pip check`, `git diff --check` OK ; 995 tests, dont 1 sauté ; `src` n’importe pas `runtime`.
- **Décisions** — Aucune capacité exposée avant E6.4 ; refus de garde en `InputRefused`, entrée interrompue en `InputAborted`.
- **Non terminé / blocages** — Qualification en direct du clic et du regard (monde à restaurer) ; points de dette E6.3.
- **Passation** — Qualifier le clic et le regard en direct, puis E6.4.

## 2026-12-12 — Premier plan et stationnement qualifiés en direct

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Qualifier en direct le premier plan avant lecture et le stationnement avec des piles.
- **Réalisé** — `c32c449` poussé avec l’accord du joueur. Sortie de pause depuis l’arrière-plan avec premier plan donné par le moteur ; stationnement résolu dans le bandeau du titre avec charbon et torche en inventaire. Section 10.1 de `docs/execution-ecran.md`.
- **Vérifications** — Journaux JSON locaux et captures opérateur ; aucun code modifié.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Monde modifié (charbon, torche), jeu ouvert : restaurer avant le prochain essai.
- **Passation** — Lancer E6.3.

## 2026-12-12 — Premier plan avant la lecture d’entretien

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, Sonnet au développement, Haiku et le pilote à la vérification.
- **Objectif de la session** — Lever le constat en direct : lecture impossible hors premier plan.
- **Réalisé** — `48ce2d6` poussé avec l’accord du joueur. `runtime/screen_control.py` : `focus_before_read`, option `maintain_once(focus=...)` ; 8 tests `TestFocusBeforeRead` ; `FakeDesktop.describe`. Option `--focus` du script local.
- **Vérifications** — `ruff check`, `compileall`, `pip check`, `git diff --check` OK (Haiku) ; 919 tests, dont 1 sauté (pilote : Haiku avait interrompu la suite en prenant pour une entrée réelle le message simulé de `mc.py screen-read`).
- **Décisions** — Premier plan désactivé par défaut : l’appelant l’active explicitement.
- **Non terminé / blocages** — Qualification en direct du premier plan et du stationnement avec des piles ; jeu ouvert, monde modifié.
- **Passation** — Qualifier en direct, puis E6.3.

## 2026-12-12 — Entretien qualifié en direct

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Premières entrées émises par le moteur : sortie de pause, F3, stationnement.
- **Réalisé** — `f9d9564` poussé avec l’accord du joueur. Monde restauré. Sortie de pause et ouverture de F3 résolues avec effet vérifié ; pas de seconde bascule de F3. Stationnement non déclenché sur coffre vide. Section 10 de `docs/execution-ecran.md`.
- **Vérifications** — Journaux JSON locaux ; aucun code modifié.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Lecture impossible hors premier plan, donc focus N10 jamais atteint ; stationnement à requalifier avec des piles. Monde modifié (coffre ouvert puis fermé), jeu ouvert.
- **Passation** — Donner le premier plan avant la lecture d’entretien, requalifier le stationnement, puis E6.3.

## 2026-12-12 — Trames vides refusées

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, Sonnet au développement, Haiku à la vérification.
- **Objectif de la session** — Lever la dette bloquante : une trame noire lue comme vue de jeu F3 fermé.
- **Réalisé** — `98eec59` poussé avec l’accord du joueur. `src/minecraftia/screen_reader.py` : `is_blank_frame`, interface non établie avec `blank_frame` ; F3 fermé seulement si la barre d’objets est retrouvée. Tests dans `test_screen_reader.py`, `test_screen_actions.py`, `test_screen_control.py` ; fixtures `uniform_frame`, `no_hud_frame`.
- **Vérifications** — `ruff check`, `compileall`, `pip check`, `git diff --check` OK ; 910 tests, dont 1 sauté, deux passages sans échec. Rejeu des sessions réelles inchangé.
- **Décisions** — Échec fermé en mode F1 et spectateur.
- **Non terminé / blocages** — Qualification de l’entretien en direct (accord du joueur, monde restauré) ; échec isolé de la suite à surveiller.
- **Passation** — Qualifier l’entretien en direct avec `captures/qualification-e6/entretien_direct.py`, puis E6.3.

## 2026-12-12 — Lot E6.2 : actions d’entretien

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, Sonnet au développement, Haiku à la vérification.
- **Objectif de la session** — Livrer le lot E6.2 de [execution-ecran.md](../execution-ecran.md).
- **Réalisé** — `bcaefe8` poussé avec l’accord du joueur. `runtime/screen_control.py` : `maintain_once`, `MaintenanceCycle`, suspension collante et `resume_maintenance`, journal en mémoire borné ; 16 tests dans `tests/test_screen_control.py` ; rappel `FakeDesktop.on_input`. Script local non exécuté `captures/qualification-e6/entretien_direct.py` (à blanc par défaut).
- **Vérifications** — `ruff check`, `compileall`, `pip check`, `git diff --check` OK ; 904 tests, dont 1 sauté. Aucune entrée réelle.
- **Décisions** — Un refus avant tout envoi ne consomme pas la tentative ; une entrée interrompue suspend l’entretien.
- **Non terminé / blocages** — Trame noire lue comme vue de jeu F3 fermé (dette bloquante pour l’essai en direct) ; `reread_delay` et `settle` à mesurer.
- **Passation** — Corriger la trame noire, puis qualifier l’entretien en direct avec l’accord du joueur.

## 2026-12-12 — Lot E6.1 : `ScreenControl` runtime

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, Sonnet au développement, Haiku à la vérification.
- **Objectif de la session** — Livrer le lot E6.1 de [execution-ecran.md](../execution-ecran.md).
- **Réalisé** — `f68c4af` poussé avec l’accord du joueur. `runtime/screen_control.py` (`ScreenInputs`, `Holds`, `SessionMonitor`, `ScreenControl`, `build_screen_control`), ajouts à `runtime/minecraft_control.py` (`key_code`, `button_code`, `held_modifiers`), `tests/test_screen_control.py` (67 tests), `FakeDesktop` et `FakeFrameSource` dans `tests/screen_fixtures.py`.
- **Vérifications** — `ruff check`, `compileall`, `pip check`, `git diff --check` OK ; 888 tests, dont 1 sauté. Aucune entrée réelle ; `src` n’importe pas `runtime`.
- **Décisions** — `maintain` prend une `Decision` ; `execute` passe par un planificateur injecté ; aucune capacité offerte tant qu’aucune action n’est qualifiée.
- **Non terminé / blocages** — E6.2 à E6.6 ; points de dette ajoutés (sortie sans `close`, refus avant entrée dans `propose`, `settle`).
- **Passation** — Lancer E6.2.

## 2026-12-12 — Lot E6.0 : contrats purs d’exécution

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, Sonnet au développement, Haiku à la vérification.
- **Objectif de la session** — Livrer le lot E6.0 de [execution-ecran.md](../execution-ecran.md).
- **Réalisé** — `a923851` poussé avec l’accord du joueur. `src/minecraftia/screen_input.py` (étapes et plans bornés, entrées tenues, résolution des raccourcis effectifs, touches fixes configurables, refus codés) et `src/minecraftia/screen_actions.py` (fiches des 9 actions, décisions et vérifications pause/F3/stationnement, réconciliation) ; `tests/test_screen_input.py`, `tests/test_screen_actions.py`, ajouts à `tests/screen_fixtures.py`.
- **Vérifications** — `ruff check`, `compileall`, `pip check`, `git diff --check` OK ; 821 tests, dont 1 sauté. `src` n’importe pas `runtime`.
- **Décisions** — Avec des raccourcis illisibles (Q5), aucune entrée, Échap compris. Les seuils 500/250 ms portent sur la trame de confirmation juste avant l’entrée ; l’âge de la lecture reste borné par `MAX_AGE`. Un clic ne déplace jamais le curseur après la garde.
- **Non terminé / blocages** — E6.1 à E6.6. Le runtime devra appeler `after_input` avec la fin réelle de l’entrée.
- **Passation** — Lancer E6.1.

## 2026-12-12 — Proposition d’interface E6

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et à la relecture, Sonnet à la rédaction.
- **Objectif de la session** — Proposer l’interface du backend d’exécution par écran avant tout code.
- **Réalisé** — `be9bad0` poussé avec l’accord du joueur. `docs/execution-ecran.md` : architecture, actions du premier lot, adaptation au client, exposition, budget de temps, lots E6.0–E6.6, questions N1–N12. Mesure en direct ajoutée : `SendInput` relatif reçu avec l’entrée brute active (environ 7,4 counts par degré).
- **Vérifications** — Aucune : documentation seule.
- **Décisions** — Le joueur valide les douze recommandations N1–N12 et la proposition.
- **Non terminé / blocages** — Aucun.
- **Passation** — Après validation, lancer E6.0.

## 2026-12-12 — Relecture des mains dans un coffre ouvert

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, Sonnet au développement, Haiku à la vérification.
- **Objectif de la session** — Ne plus reporter des mains vides sans les relire pendant un menu ouvert.
- **Réalisé** — `aadf2c2` poussé avec l’accord du joueur. `src/minecraftia/screen_menus.py` (`hotbar_slot_state`), `src/minecraftia/screen_reader.py` (`_carried_hands`, index de la case choisie en mémoire de session) ; 8 tests. Section 1.20 de `docs/observation-ecran.md` complétée.
- **Vérifications** — `ruff check`, `compileall`, `pip check`, `git diff --check` OK ; 717 tests, dont 1 sauté. Rejeu des trois sessions réelles : verdicts inchangés.
- **Décisions** — Des mains occupées reportées ne sont jamais promues en vides par la seule relecture de la barre (main secondaire invisible).
- **Non terminé / blocages** — Pose d’un objet pendant l’ouverture à qualifier en direct ; main secondaire en menu. Monde de qualification modifié, jeu ouvert.
- **Passation** — E6 (`ScreenControl`) : présenter l’interface au joueur avant de lancer les agents.

## 2026-12-12 — Requalification en direct de la pile stationnée

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu.
- **Objectif de la session** — Vérifier en direct `eedff50` : pile portée au stationnement et retour au curseur vide.
- **Réalisé** — `eedff50` poussé avec l’accord du joueur. Jeu fermé par le chef de projet, référence restaurée et contrôlée. Douze rafales en lecture seule ; entrées en opérateur (dont deux `/give`). Section 1.20 de `docs/observation-ecran.md` complétée. Aucun code modifié.
- **Vérifications** — Douze verdicts acceptés : 16 charbons et une torche seule lus portés, curseur vide après pose, titre et identité du coffre lus, mains occupées en vue de jeu.
- **Décisions** — Aucune.
- **Non terminé / blocages** — Mains non relues pendant un menu ouvert ; main secondaire ; transfert. Monde de qualification modifié, jeu ouvert.
- **Passation** — Relecture des mains en menu, puis E6.

## 2026-12-12 — Titre et pile portée au stationnement

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, Sonnet au développement, Haiku à la vérification.
- **Objectif de la session** — Appliquer la décision du joueur : stationnement dans le bandeau du titre, test de recouvrement corrigé, pile portée lue positivement.
- **Réalisé** — `src/minecraftia/screen_menus.py` (`_title_obscured` tient compte de la pile flottante, preuve de pile portée par la quantité ou la masse étrangère) ; 5 tests dans `tests/test_screen_menus.py`. Section 1.20 de `docs/observation-ecran.md` complétée.
- **Vérifications** — `ruff check`, `compileall`, `pip check`, `git diff --check` OK ; 709 tests, dont 1 sauté. Rejeu des deux sessions réelles : d et e acceptés, aucune régression.
- **Décisions** — Point de stationnement maintenu dans le bandeau du titre (décision du joueur).
- **Non terminé / blocages** — Qualification en direct du correctif ; seuil de 12 cellules à qualifier ; mains non relues pendant un menu ouvert. Monde de qualification modifié, jeu ouvert.
- **Passation** — Requalifier la pile stationnée en direct, puis E6.

## 2026-12-12 — Essai complémentaire en direct

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu, Sonnet à l’analyse.
- **Objectif de la session** — Compléter en direct : objet en main, pile portée au stationnement, réouverture rapide.
- **Réalisé** — Commits poussés jusqu’à `b368e8e` avec l’accord du joueur. Référence restaurée et contrôlée. Douze rafales en lecture seule ; entrées par le chef de projet en opérateur (dont deux `/give`). Analyse dans `reports/requalification-2/rapport.md`. Section 1.20 de `docs/observation-ecran.md` complétée. Aucun code modifié.
- **Vérifications** — Rejeu des 12 rafales identique au direct. Mains `False` établies avec un objet en main ; identité du coffre double publiée à la réouverture rapide.
- **Décisions** — Aucune ; la place du point de stationnement est à décider avec le joueur.
- **Non terminé / blocages** — Faux refus du titre sous une pile stationnée ; pile portée jamais lue positivement. Monde de qualification modifié, jeu ouvert.
- **Passation** — Décision sur le stationnement, puis correction du test d’obscurcissement du titre.

## 2026-12-12 — Expiration de la mémoire de menu

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage, Sonnet au développement, Haiku à la vérification.
- **Objectif de la session** — Corriger la mémoire de menu périmée constatée en direct.
- **Réalisé** — `src/minecraftia/screen_reader.py` : `MenuMemory.confirmed_at`, abandon au-delà de `max_open_gap` ou après une interface inconnue ; 4 tests dans `tests/test_screen_reader.py`. Section 1.20 de `docs/observation-ecran.md` complétée.
- **Vérifications** — `ruff check`, `compileall`, `pip check`, `git diff --check` OK ; 704 tests, dont 1 sauté. Rejeu de la session réelle : réouverture tardive en `masked`, autres rafales inchangées. Pas d’essai en direct.
- **Décisions** — Même borne (`max_open_gap`) pour conserver une mémoire que pour en créer une.
- **Non terminé / blocages** — Mains non relues pendant un menu ouvert (dette). Monde de qualification à restaurer.
- **Passation** — Compléter l’essai en direct (pile au stationnement, objet en main, réouverture rapide) avant E6.

## 2026-12-12 — Requalification en direct du dernier lot

- **Agent / modèle** — Claude Code (Opus 5.5) au pilotage et aux opérations en jeu, Sonnet au harnais local et à l’analyse, Haiku à la vérification.
- **Objectif de la session** — Requalifier en direct `04a21c4` : curseur vide et pile portée, stationnement, continuité visée → coffre ouvert, délais.
- **Réalisé** — Référence restaurée et contrôlée (22 fichiers, SHA-256). Harnais local à observateur persistant (`captures/requalification-2/`, ignoré). Vingt rafales en lecture seule ; entrées en jeu par le chef de projet en opérateur avec l’autorisation du joueur, dont `/give` de 16 charbons et d’une torche (coffre de référence vide). Analyse dans `reports/requalification-2/rapport.md`. Section 1.20 de `docs/observation-ecran.md`. Aucun code de production modifié.
- **Vérifications** — Base `04a21c4` : `ruff check`, `compileall`, `pip check`, `git diff --check` OK ; 700 tests, dont 1 sauté. En direct : F3 et F3 assombri relus, identité du coffre publiée sur 14/16 vues de menu, curseur vide au stationnement, délais sous la limite. Rejeu des 20 rafales identique au direct.
- **Décisions** — Curseur hors du panneau et pile au-dessus d’une case restent indéterminés par principe (indiscernables passivement).
- **Non terminé / blocages** — Mémoire de menu périmée à la réouverture (dette prioritaire). Preuves manquantes : pile portée au stationnement, objet en main en vue de jeu, transfert. Monde de qualification modifié, à restaurer ; jeu laissé ouvert.
- **Passation** — Corriger l’expiration de la mémoire de menu, puis compléter l’essai en direct avant E6.

## 2026-12-12 — Pointeur et F3 assombri sur les captures

- **Agent / modèle** — Codex au pilotage et à l’intégration, `gpt-6.2-sol` au développement, `gpt-6-luna` à la vérification indépendante.
- **Objectif de la session** — Traiter le faux signal de pile portée, le refus géométrique au stationnement et la lecture de F3 derrière les coffres.
- **Réalisé** — La géométrie conserve sa preuve latérale grâce à une autre bande du panneau. Un recouvrement rend le curseur illisible. Le lecteur de F3 assombri vérifie le gradient, les glyphes et la cohérence des champs. Une rafale rejetée ne peut laisser en mémoire une preuve de mains ou de coffre.
- **Vérifications** — `ruff check`, `compileall`, `pip check` et `git diff --check` OK. `unittest` a exécuté 700 tests, dont 1 sauté, puis la régression de rafale incohérente renforcée a passé seule. Rejeu des captures Minecraft Java 1.20.6 vanilla en solo sous FTB. Géométrie retrouvée sur 24 trames et F3 relu sur 12 rafales. Diagnostics sous `reports/requalification-coffres/`. Aucun nouvel essai en jeu.
- **Décisions** — Conserver un état inconnu à défaut de preuve du curseur. L’identité du coffre ouvert requiert une visée préalable cohérente avec les deux trames du menu.
- **Non terminé / blocages** — Requalification en direct, notamment le curseur vide, une pile réellement portée, la continuité avec la visée préalable et le délai des lectures. Aucun transfert qualifié.
- **Passation** — Restaurer la référence et obtenir l’autorisation des entrées pour la requalification avant de reprendre E6.

## 2026-12-12 — Requalification en direct des coffres et de la barre

- **Agent / modèle** — Codex au pilotage et aux opérations en jeu, `gpt-6.2-sol` au harnais local et à la relecture, `gpt-6-luna` à la vérification indépendante.
- **Objectif de la session** — Vérifier en direct les corrections de `d7f5e33` sur la référence décorée et mesurer le pointeur réel.
- **Réalisé** — Référence de 22 fichiers restaurée et contrôlée avant l’essai sur Minecraft Java 1.20.6 vanilla en solo (FTB). Dix-sept rafales avec état Win32 du pointeur ont été enregistrées par le parcours `observe` en lecture seule. L’opérateur a quitté le monde à la fin de l’essai. Captures et harnais dans les dossiers locaux ignorés.
- **Vérifications** — Zéro entrée émise par le backend. Les trois états de mains et les deux visées F3 sont conformes. 8/12 vues de coffre acceptées par le lecteur de menus, 24/24 quantités attendues sur ces vues. Deux infobulles apprises hors jeu avec zones repérées et confirmation du curseur vide par l’opérateur. Le moteur refuse les vues de coffre. 525 tests écran exécutés, dont 1 sauté, sans échec. `git diff --check` OK. Détails en section 1.18 d’[observation-ecran.md](../observation-ecran.md). Aucun code de production modifié.
- **Décisions** — Distinguer lecture de menu et preuve exploitable par le moteur. Le pointeur est effectivement visible dans les pixels, et sa zone d’influence doit rendre le résultat indéterminé lorsque l’objet porté ne peut pas être distingué du recouvrement.
- **Non terminé / blocages** — Faux signal de pile portée, échecs de géométrie près du stationnement calculé et F3 assombri illisible en coffre. Localisation automatique des infobulles à qualifier.
- **Passation** — Exploiter les captures et l’état réel du curseur pour traiter ces écarts avant de qualifier un transfert.

## 2026-12-12 — Corrections sur les captures de coffres et de barre

- **Agent / modèle** — Codex au pilotage, `gpt-6.2-sol` au développement, `gpt-6-luna` à la vérification indépendante.
- **Objectif de la session** — Corriger le faux « mains vides », l’ancrage des cases, les titres et les infobulles mesurés lors de l’essai précédent.
- **Réalisé** — Détection des contours ambigus de la case choisie, sens corrigé du partenaire de coffre double après comparaison au journal de pose, marges du panneau et titres mesurés, contours et couleurs du profil d’infobulle commun. Les tests ajoutés couvrent les captures optionnelles et les cas simulés de masquage.
- **Vérifications** — `ruff check`, `compileall`, `pip check` et `git diff --check` OK. `unittest` a exécuté 687 tests, dont 1 sauté. Rejeu des captures Minecraft 1.20.6 vanilla (solo, FTB), 8 titres garés et 4 triplets d’infobulle lus. Le charbon seul est devenu indéterminé. Aucun nouvel essai en jeu.
- **Décisions** — Une case ambiguë ou un titre recouvert n’est pas utilisé comme preuve. Les scripts de relecture et les rapports restent dans `reports/qualification-coffres/`.
- **Non terminé / blocages** — Pointeur réel, repérage automatique d’infobulle, lecture de F3 assombri dans les coffres et objets encore plus difficiles à distinguer du fond. Les transferts restent indisponibles pour ces observations.
- **Passation** — Requalifier en lecture seule sur le monde décoré restauré après accord sur les entrées de l’essai, puis reprendre E6 conformément au plan.

## 2026-12-12 — Essai des coffres, des icônes et de la barre d’objets

- **Agent / modèle** — Codex au pilotage et aux opérations en jeu, `gpt-6.2-sol` au diagnostic hors jeu, `gpt-6-luna` à la vérification des rapports et captures.
- **Objectif de la session** — Qualifier la lecture des coffres simple et double, des icônes, et de la barre avec les mains vides ou occupées.
- **Réalisé** — Référence décorée restaurée et vérifiée avant essai. Captures des coffres avec et sans F3, des piles de charbon et de torche, et des trois états de mains. Les entrées ont été effectuées par l’opérateur dans le monde autorisé. Le jeu est revenu au menu titre. La référence figée n’a pas été modifiée.
- **Vérifications** — Minecraft 1.20.6 vanilla en solo sur FTB, 17 rapports `observe` en lecture seule et zéro entrée émise par le backend. Visées F3 des deux coffres confirmées. Les 12 lectures d’interface ont été refusées, et le faux « mains vides » a été reproduit avec le charbon seul. Le diagnostic local et les mesures figurent en section 1.16 d’[observation-ecran.md](../observation-ecran.md). `ruff check`, `compileall`, `pip check` et `git diff --check` OK. `unittest` a exécuté 675 tests, dont 1 sauté.
- **Décisions** — Distinguer les résultats de `observe` des mesures obtenues sur les captures avec des paramètres de diagnostic. Conserver les captures et rapports dans les dossiers locaux ignorés.
- **Non terminé / blocages** — Correction du faux « mains vides », ancrage et titres des coffres, puis validation des infobulles et des icônes avec le lecteur livré.
- **Passation** — Rejouer les captures existantes pour corriger les écarts, puis demander l’autorisation des entrées pour un nouvel essai.

## 2026-12-12 — Gel de la référence décorée

- **Agent / modèle** — Codex au pilotage, `gpt-6-luna` à la vérification indépendante.
- **Objectif de la session** — Figer la sauvegarde décorée après accord du joueur.
- **Réalisé** — La sauvegarde solo vanilla FTB Minecraft 1.20.6 remplace la référence sous `worlds/MinecraftIA-Qualification/`. La référence précédente a été conservée sous `worlds/` dans une copie ignorée par Git.
- **Vérifications** — Verrou de la sauvegarde disponible en accès exclusif. Les 22 fichiers de la référence correspondent à la sauvegarde par SHA-256. Seul `session.lock`, recréé par le jeu, est omis. Aucun code modifié, ni nouvel essai en jeu.
- **Décisions** — La référence décorée est la source de restauration avant chaque essai.
- **Non terminé / blocages** — Qualification des interfaces de coffre, des icônes et de la barre d’objets, après autorisation des entrées pour l’essai.
- **Passation** — Restaurer la référence décorée et qualifier l’observation des coffres simple et double et des objets dans chaque main, y compris le cas d’un objet très sombre.

## 2026-12-12 — Installation du décor de qualification

- **Agent / modèle** — Codex au pilotage et aux opérations en jeu, `gpt-6-luna` à la vérification de la sauvegarde.
- **Objectif de la session** — Installer les coffres et le lit dans la sauvegarde de qualification restaurée.
- **Réalisé** — Restauration depuis la référence, avec comparaison des 18 fichiers copiés et conservation de la sauvegarde précédente hors de `saves`. Installation d’un coffre simple, d’un coffre double et d’un lit rouge par commandes d’opérateur dans le monde solo, puis sauvegarde et retour au menu titre.
- **Vérifications** — Décor vu sur Minecraft 1.20.6 vanilla en solo (FTB). Relecture indépendante après la sortie du monde : verrou libéré, `level.dat` et une région diffèrent de la référence. `git diff --check` OK. Aucun code modifié.
- **Décisions** — L’accord couvre l’installation dans ce monde. Le gel de la nouvelle référence fait l’objet d’un accord distinct.
- **Non terminé / blocages** — Gel de la référence et qualification des interfaces, des icônes et de la barre d’objets avec les deux mains occupées.
- **Passation** — Conserver la sauvegarde décorée jusqu’au gel. Après gel, restaurer cette référence avant chaque essai et obtenir l’autorisation d’envoyer les entrées de cet essai.

## 2026-12-12 — Lot L9 de l’observation par écran

- **Agent / modèle** — Codex au pilotage, `gpt-6.2-sol` au développement et `gpt-6-luna` à la vérification.
- **Objectif de la session** — Déduire la phase jour/nuit en recoupant des indices de ciel et un compteur depuis le dernier réveil, puis accepter une phase inconnue pour les actions qui en sont indépendantes.
- **Réalisé** — Lecture et suivi de la phase dans `src/minecraftia/screen_phase.py`, intégration au lecteur, à l’adaptateur et à la politique écran, garde par action dans le moteur, tests d’observation et d’exécution simulées. La reprise a corrigé dans `etat.md` les étapes déjà réalisées sur l’instance FTB et l’ordre des prochains chantiers.
- **Vérifications** — `ruff check`, `compileall` et `pip check` OK. `unittest` a exécuté 675 tests, dont 1 sauté. Parcours `observe` testé avec trames et dépendances simulées. Aucun nouvel essai dans Minecraft.
- **Décisions** — Une pause, une perte de focus observée ou une rupture dans la suite de trames invalide le compteur. Le sommeil nécessite un recoupement nocturne. `mc.py observe` reste en lecture seule et le backend écran attend E6 pour `json`, `mcp` et `memory`.
- **Non terminé / blocages** — Seuils et continuité à qualifier sur le client réel, y compris au réveil et quand un coffre masque le ciel. Cas de l’objet très sombre à vérifier lors de la qualification de la barre.
- **Passation** — Restaurer `MinecraftIA-Qualification` dans l’instance vanilla FTB Minecraft 1.20.6. Obtenir l’autorisation d’installer le décor lors de l’essai, puis l’accord distinct pour figer sa référence.

## 2026-12-12 — Barre d’objets et bulles sur captures réelles

- **Agent / modèle :** Claude Code (Opus 5.5) en chef de projet ; sous-agent Sonnet (corrections), Haiku (vérifications).
- **Objectif de la session :** traiter les deux écarts restants de la première qualification.
- **Réalisé :** `src/minecraftia/screen_reader.py` (`HudStyle` mesuré, lecture des mains), `src/minecraftia/screen_f3.py` (`find_toasts`, absence de `Targeted Block` non concluante sous une bulle), fixtures et tests (`tests/screen_fixtures.py`, `tests/test_screen_reader.py`, `tests/test_screen_f3.py`). Sprites du jar 1.20.6 lus en lecture seule pour recouper les mesures. Section 1.13 de `docs/observation-ecran.md` mise à jour.
- **Vérifications :** `ruff check` OK ; `unittest` 655 tests OK, 1 sauté ; `compileall` OK ; `pip check` OK. Captures réelles 1.20.6 : `empty_hands = True` validé, bloc visé toujours lu.
- **Décisions :** échec fermé de l’absence de bloc visé sous une bulle.
- **Non terminé / blocages :** objet tenu non capturé ; risque d’objet sombre lu comme case vide (dette). Monde de qualification à restaurer.
- **Passation :** restaurer le monde, installer le décor de test, qualifier coffres, icônes et barre avec objets.

## 2026-12-12 — Première qualification en jeu de l’observation par écran

- **Agent / modèle :** Claude Code (Opus 5.5) en chef de projet ; sous-agents Sonnet (configuration locale, qualification, corrections), Haiku (vérifications).
- **Objectif de la session :** confronter le backend d’observation au client réel, en lecture seule.
- **Réalisé :** `config.local.json` (ignoré) pour l’instance vanilla FTB ; monde `MinecraftIA-Qualification` restauré depuis la référence (jeu fermé vérifié) ; captures et `observe` sur Minecraft 1.20.6. À la demande explicite du joueur, le chef de projet a envoyé Échap (sortie de pause), F3 et un léger mouvement de souris vers le bas ; aucun clic. Corrections : décodeur PNG 1/2/4 bits (`runtime/client_files.py`), boutons et texte des menus mesurés (`screen_menus.py`), `Windows.focus` avec `AttachThreadInput` (`runtime/minecraft_control.py`, `tests/test_minecraft_control_focus.py`), style F3 réel, accents, soulignement et coupure adaptative des colonnes (`screen_text.py`, `screen_f3.py`, `screen_reader.py`), tests associés (dont un test facultatif sur la capture locale). Bilan dans la section 1.13 de `docs/observation-ecran.md`.
- **Vérifications :** `ruff check` OK ; `unittest` 640 tests OK, 1 sauté ; `compileall` OK ; `pip check` OK. Minecraft 1.20.6 vanilla, solo, instance FTB : fenêtre, profil, police, menu pause et F3 lus correctement sur captures réelles.
- **Décisions :** F3 lu avec le style mesuré ; les valeurs mesurées remplacent les hypothèses contredites.
- **Non terminé / blocages :** mains vides et `Targeted Block` masqué (dette) ; coffres et icônes non qualifiés (décor absent). Le jeu est resté ouvert, monde de qualification modifié par la session (à restaurer avant le prochain essai).
- **Passation :** corriger les deux points de dette, puis installer le décor de test.

## 2026-12-11 — Lot L8 de l’observation par écran

- **Agent / modèle :** Claude Code (Opus 5.5) en chef de projet ; sous-agent Sonnet (L8), Haiku (vérifications).
- **Objectif de la session :** rendre l’observation par écran utilisable depuis l’entrée publique, en lecture seule, par des changements additifs.
- **Réalisé :** clé de configuration `screen` (`state.py`), titres standard depuis la langue (`screen_policy.py`, `screen_adapter.py`, `runtime/screen_observer.py`, `read_configured_lang` dans `runtime/client_files.py`), `context.observation` (`manager.py`), validation de `metadata.provenance` (`memory.py`), commande `mc.py observe` en lecture seule, `tests/test_screen_integration.py` (34 tests), README, `docs/control-windows.md`, `docs/manager.md`. Précisions dans la section 1.12 de `docs/observation-ecran.md`.
- **Vérifications :** simulation uniquement. `ruff check` OK ; `unittest` 610 tests OK, 1 sauté ; `compileall` OK ; `pip check` OK ; clés v1 du contexte inchangées hors mode écran ; parcours JSON par `protocol.serve` avec dépendances simulées.
- **Décisions :** `screen` hors de `Config` pour ne pas exposer de chemins dans `context.permissions` ; aucune option écran ajoutée à `json`/`mcp` sans décision du joueur.
- **Non terminé / blocages :** voir « Blocages et décisions en attente du joueur » d’etat.md.
- **Passation :** obtenir les deux décisions, puis qualifier en lecture seule ou lancer L9.

## 2026-12-11 — Lot L7 de l’observation par écran

- **Agent / modèle :** Claude Code (Opus 5.5) en chef de projet ; sous-agent Sonnet (L7), Haiku (vérifications).
- **Objectif de la session :** assembler les lots en un backend d’observation consommable par le moteur, et fermer la faille de la garde du clic.
- **Réalisé :** `src/minecraftia/screen_reader.py`, `screen_adapter.py`, `runtime/screen_observer.py` ; tests `test_screen_reader.py`, `test_screen_observer.py`, `test_engine_screen.py` (bout en bout jusqu’à `Engine`) ; `screen_policy.py` (relecture garée exigée par défaut, motifs `CONTENT_CHANGED` et `PARKED_RECHECK_MISSING`) ; `screen_observation.py` (`unsupported_interface`) ; `screen_f3.py` (`scan_f3`, `assemble_f3` publics) ; test moteur `transfer_exact` avec inventaire inconnu (`test_engine_forge.py`). Fixtures complétées. Précisions dans la section 1.11 de `docs/observation-ecran.md`.
- **Vérifications :** simulation uniquement. `ruff check` OK ; `unittest` 576 tests OK, 1 sauté ; `compileall` OK ; `pip check` OK ; aucun import de `runtime/` depuis `src/`. Observation complète ~165–206 ms sur trames simulées 1920×1080.
- **Décisions :** garde du clic par encadrement de relectures curseur garé, stricte par défaut ; l’adaptateur ne déplace jamais le curseur de lui-même.
- **Non terminé / blocages :** branchement CLI/manageuse (L8), phase (L9), exécution (E6) ; rien de qualifié en jeu.
- **Passation :** lancer L8, puis L9.

## 2026-12-11 — Lots L4 et L5 de l’observation par écran

- **Agent / modèle :** Claude Code (Opus 5.5) en chef de projet ; deux sous-agents Sonnet en parallèle (L4 interrompu par la limite d’usage puis repris), Haiku pour les vérifications.
- **Objectif de la session :** lecture des interfaces (cases, quantités, curseur) et identification des icônes.
- **Réalisé :** `src/minecraftia/screen_layout.py`, `screen_menus.py` (L4, 100 tests, fixtures d’interfaces ajoutées à `tests/screen_fixtures.py`) ; `src/minecraftia/screen_icons.py`, `runtime/icon_store.py`, lecture du fichier de langue dans `runtime/client_files.py` (L5, 38 tests, `tests/icon_fixtures.py`). Après relecture : écart conteneur → inventaire du coffre corrigé de 14 à 13 px (`CONTAINER_GAP` dans `screen_policy.py`), sinon tous les vrais coffres auraient été refusés. Précisions et points à reprendre en L7 dans la section 1.10 de `docs/observation-ecran.md`.
- **Vérifications :** simulation uniquement. `ruff check` OK ; `unittest` 450 tests OK, 1 sauté ; `compileall` OK ; `pip check` OK. Lecture d’un coffre double ~55–75 ms sur trame simulée 1920×1080.
- **Décisions :** objets enchantés laissés inconnus (échec sûr) ; lecture des cases curseur garé.
- **Non terminé / blocages :** garde du clic à compléter en L7 (changement de contenu entre lecture garée et survol).
- **Passation :** lancer L7.

## 2026-12-11 — Lot L3 de l’observation par écran et numpy

- **Agent / modèle :** Claude Code (Opus 5.5) en chef de projet ; sous-agent Sonnet (L3), Haiku (vérifications).
- **Objectif de la session :** lecture du texte et de l’écran F3 par gabarits.
- **Réalisé :** numpy 2.5.5 installé dans `.venv` avec l’accord du joueur, épinglé dans `requirements.txt` et déclaré dans `pyproject.toml` (`numpy>=2.5,<3`) ; README (installation). `src/minecraftia/screen_text.py`, `src/minecraftia/screen_f3.py` (lecture F3, recoupements, décision d’ouverture de F3 sans envoi d’entrée), décodeur PNG en lecture seule dans `runtime/client_files.py`, fixtures complétées, 72 tests. Après relecture : recoupement du bloc visé activé par défaut (portée 6 blocs), ouverture de F3 permise avec le seul motif `unknown_format`. Précisions dans la section 1.9 de `docs/observation-ecran.md`.
- **Vérifications :** simulation uniquement. `ruff check` OK ; `unittest` 311 tests OK, 1 sauté ; `compileall` OK ; `pip check` OK ; aucun import de `runtime/` depuis `src/`. Lecture F3 ~21 ms sur trame simulée 1920×1080.
- **Décisions :** numpy retenu et épinglé ; échec fermé du recoupement du bloc visé ; F3 ouvrable sans version connue.
- **Non terminé / blocages :** formats et rendu F3 réels non qualifiés (liste dans la dette).
- **Passation :** lancer L4 et L5 en parallèle.

## 2026-12-11 — Lots L1, L2 et L6 de l’observation par écran

- **Agent / modèle :** Claude Code (Opus 5.5) en chef de projet ; trois sous-agents Sonnet en parallèle, Haiku pour les vérifications.
- **Objectif de la session :** source de trames, profil client et politique de capacités contre les contrats du lot 0.
- **Réalisé :** `runtime/screen_source.py` (L1, 30 tests, test sur fenêtre témoin opt-in) ; `screen_profile.py` complété et `runtime/client_files.py` (L2, parseur d’`options.txt` en lecture seule, échelle effective, scancodes physiques, 39 tests, fixtures `tests/data/options_*.txt`) ; `src/minecraftia/screen_policy.py` (L6, masque de capacités motivé, `click_permission`, liste blanche Q10, refus Q8, 45 tests). Précisions consignées dans la section 1.8 de `docs/observation-ecran.md`.
- **Vérifications :** simulation uniquement (et fenêtre témoin Tkinter exécutée une fois par l’agent L1). `ruff check` OK ; `unittest` 239 tests OK, 1 sauté ; `compileall` OK ; `pip check` OK ; aucun import de `runtime/` depuis `src/`.
- **Décisions :** précision de Q3 (F3 touche physique fixe en vanilla, configurable pour un client qui la déplace) ; touches désignées par position physique. Voir section 1.8.
- **Non terminé / blocages :** numpy à faire valider avant L3 ; qualifications en jeu listées dans la dette.
- **Passation :** présenter la version de numpy au joueur, puis lancer L3.

## 2026-12-11 — Lot 0 de l’observation par écran

- **Agent / modèle :** Claude Code (Opus 5.5) en chef de projet ; sous-agents Sonnet (lot 0, alignement du document) et Haiku (vérifications).
- **Objectif de la session :** figer en code les interfaces partagées du backend d’observation par écran.
- **Réalisé :** nouveaux modules `src/minecraftia/screen_contracts.py` (frontière runtime/src : `FrameLike`, `WindowIdentity`, `CursorState`, `CapturedFrame`, `FrameSource`), `screen_observation.py` (`Field`, `Source`, `Quality`, `ScreenObservation.to_engine()`, `ScreenUncertain`), `screen_profile.py` (`ClientProfile`, `OptionsReading`), `screen_reading.py` (`GlyphReader`, `IconReader`, `LayoutModel`) ; `tests/screen_fixtures.py` (trames générées, police fictive, sans actif Minecraft) ; `tests/test_screen_contracts.py` (38 tests). Aucun fichier existant modifié. `docs/observation-ecran.md` aligné sur ces contrats (section 1.7, tableau des lots).
- **Vérifications :** simulation uniquement. `ruff check` OK ; `unittest` 125 tests OK ; `compileall` OK ; `pip check` OK ; aucun import de `runtime/` depuis `src/`.
- **Décisions :** contrats précisés par le lot 0 (interface explicite, partenaire de coffre, découpe des cases) : voir section 1.7 du document.
- **Non terminé / blocages :** lots L1–L9 non commencés ; code de refus des écrans sans menu à trancher en L7 ; numpy à confirmer avant L3.
- **Passation :** lancer L1, L2 et L6 en parallèle.

## 2026-12-11 — Validation de l’interface d’observation par écran

- **Agent / modèle :** Claude Code (Opus 5.5) en chef de projet ; sous-agent Sonnet (amendement du document).
- **Objectif de la session :** faire trancher les questions Q1–Q10 et passer la proposition au statut validé.
- **Réalisé :** réponses du joueur recueillies ; `docs/observation-ecran.md` amendé (statut « Validée », section 8.1 en tableau de décisions, nouvelle section 1.6 sur la phase jour/nuit, sections 2 à 9 et découpage en lots L0–L9 alignés). Vérification à la lecture de `memory.py` : `metadata.provenance` est additif (stocké dans le JSON de l’instantané, pas de schéma à changer) ; points d’attention notés pour les tests du lot L8.
- **Vérifications :** documentation uniquement, pas de changement de code ; dernière vérification du code inchangée (voir etat.md).
- **Décisions :** voir etat.md, Décisions structurantes (ligne « Interface d’observation par écran validée »).
- **Non terminé / blocages :** aucun code d’observation écrit ; installation de numpy à confirmer avant L3.
- **Passation :** lancer le lot 0 seul, puis les lots parallèles.

## 2026-12-11 — Test corrigé, détection de fenêtre, proposition d’observation

- **Agent / modèle :** Claude Code (Opus 5.5) en chef de projet ; sous-agents Sonnet (test, détection de fenêtre, proposition, constats Ruff) et Haiku (vérifications).
- **Objectif de la session :** reprise du pilotage, puis les trois premières « Prochaines étapes » validées par le joueur.
- **Réalisé :**
  - Reprise : pilotage cohérent avec git ; seul écart, le commit `1a9ee3b` cité par l’entrée « Recentrage » n’est sur aucune branche (fusionné dans `613148f`, voir correction ci-dessous).
  - Test en échec corrigé dans `tests/test_inference.py` : le test construisait `Engine(None, …)` ; il charge désormais `config.example.json`, moteur inchangé.
  - Détection de fenêtre par processus Java et classe `GLFW30`, sans titre ni Direwolf20 codé en dur : `src/minecraftia/window_selection.py` (nouveau), `runtime/minecraft_control.py`, `src/minecraftia/state.py` (clé facultative `window`), `scripts/mc.py` (`--config` pour `status` et `capture`), `tests/test_window_detection.py` (15 tests), README et `docs/control-windows.md`.
  - Proposition `docs/observation-ecran.md` (statut « à valider ») : contrat d’observation, frontière runtime/src, cas serveur, garde du clic gauche, options de lecture avec et sans dépendance, plan de tests, questions Q1–Q10, découpage en lots.
  - Constats Ruff des fichiers ci-dessus corrigés (style seulement).
- **Vérifications :** simulation uniquement. `ruff check` OK ; `unittest` 87 tests OK ; `compileall` OK ; `pip check` OK. `mc.py status` lancé en lecture seule sans fenêtre de jeu ouverte : 0 candidat, message attendu. Rien en Minecraft.
- **Décisions :** voir etat.md (détection de fenêtre et sortie de `status`).
- **Non terminé / blocages :** réponses du joueur à Q1–Q10 ; détection non qualifiée sur un vrai client.
- **Passation :** faire trancher Q1–Q10, amender la proposition, puis lancer le lot 0.

**Correction (2026-12-11) de l’entrée « Recentrage sur un moteur indépendant du client » :** le commit `1a9ee3b` qu’elle cite a été fusionné dans `613148f` et n’est plus accessible depuis aucune branche ; lire `613148f`.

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
