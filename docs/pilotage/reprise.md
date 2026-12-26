# Reprendre le développement

Point d’entrée d’une nouvelle session, mis à jour le 2026-12-26 pendant la quatrième série d’essais de l’eau en jeu. Le développement continue directement dans ce dépôt, **sans l’orchestrateur** qui a produit le chantier « eau et bateaux ». En cas d’écart entre un document et le code, le code fait foi.

Ensuite : [état du projet](etat.md) (exigences, décisions, dette), [journal](journal.md) (historique), [AGENTS.md](../../AGENTS.md) (règles).

## Branche

- Travail à jour : **`main`**, qui contient l’eau, les bateaux et la lave depuis le 2026-12-24 (avance rapide depuis `73819e9`, accord du joueur).
- `orchestrateur/minecraftia-eau-et-bateaux` est la branche d’origine de ce travail, conservée ; ne plus y développer.
- `main` est poussée sur `origin/main` depuis le 2026-12-24. Commits et envois autorisés par le joueur le 2026-12-26 pour ce chantier.
- Les branches `orchestrator/…` non fusionnées contiennent deux ébauches anciennes (`effects.py`, `boat.py`), remplacées par les modules actuels. Ne pas les fusionner.
- Des worktrees de l’orchestrateur et d’anciens agents existent encore (`git worktree list`). Leur nettoyage demande l’accord du joueur.

```powershell
git switch main
```

<a id="chantier-en-cours--essais-de-leau-en-jeu-suspendu-le-2026-12-24"></a>

## Chantier en cours : essais de l’eau en jeu (en cours au 2026-12-26)

Demande du joueur : mesurer en jeu tout ce que « eau et bateaux » laisse à qualifier, corriger, et obtenir un résultat fluide. Les corrections sont commitées sur `main`. Avant toute reprise, restaurer le monde Nature depuis sa référence.

**Joué** (vanilla 1.20.6, solo, échelle 4, monde Nature). « Conforme » : après les corrections de cette série.

| Procédure | Résultat |
| --- | --- |
| 10.105, 10.109 à 10.115, 10.148 | Conformes. Une berge un bloc plus haute que l’eau est infranchissable à la nage : elle est refusée |
| 10.116 | Plongée 3 sur 3. Restent 5 blocs, `dive_too_long`, `sneak_toggled` |
| 10.117, 10.119 à 10.124 | Conformes : interruptions, blocs lus, glace, courant, bulles, chutes, sous la glace |
| 10.125 à 10.129 | Conformes. Lave **sans protection** : sortie réussie, vie de 20 à 4, une seule fois ; ne pas rejouer. Restent la berge et la nage près de la lave, `sneak_toggled`, la pose et la glace de 10.129 |
| 10.131 | Cycle du bateau 4 sur 4 |
| 10.132, 10.133 | Conformes. Clics sur les plantes non joués |
| 10.134 | Pêche : 1 prise en 35 s, 4 en 116 s, 6 en 187 s. `no_bite` non joué |
| 10.135, 10.136, 10.142 | Seau conforme ; lave de 1, 3 et 5 cases changée en obsidienne, eau reprise |
| 10.137 | Conforme. Eau connue : bateau et nage à égalité vers 24 cases ; 45 cases en 34,7 s contre 40,1. Un tonneau derrière la coque n’est jamais ouvert |
| 10.138 | Coffre du bateau conforme. Restent `chest_stale` et un trajet avec ce seul bateau |
| 10.139 | Conforme : cochon chargé, transporté, déchargé, bateau repris ; loup à bord, aucun coup ; poule disparue, `rider_lost` |
| 10.143, 10.145 | Une case de lave conforme. Restent la coulée longue et l’étalement |
| 10.144 | Passage de 1 case en 79 s, de 3 en 72 s ; 5 refusé sans rien verser. Restent le choix blocs ou seau, la torche, la lave qui coule, le détour |
| 10.140, 10.141, 10.146, 10.149 à 10.154 | Conformes après corrections |
| 10.155 | Poche d’air à 3 blocs : aller 8,7 s, retour 8,5 s (borne d’essai 10 s) ; refus et demi-tours conformes |
| 10.156 | Casse et combat immergés conformes ; `gone` ne prouve pas la mort (gardien reparti vivant) |
| 10.157 | Combat en surface conforme : aucun coup tête sous l’eau, santé basse et trident ramènent à la berge |
| 10.158 | Épave : coffre immergé vidé en 44 s, avec potion en 50 s, coffre à terre en 42 s ; par une poche d’air en 62 s ; refus, objet absent, F8 et focus conformes. Aller vers la poche : 96 réussis sur 97 après correction, un arrêt au fond (`path_blocked`) inexpliqué, joueur laissé sous l’eau |
| 10.159 | **Partielle** : blocs, passe en surface, potion, fatigue et gardien immobile conformes ; gardien actif non qualifié ([détail](../execution-ecran.md#10159-monument-d5)) |
| 10.160 | Conforme. Un menu resté ouvert doit être fermé par le joueur avant `reconcile` |

**Non joué** : 10.107, 10.108, et les restes cités dans la table.

**À faire ensuite, dans l’ordre**

1. Reporter les mesures dans la table des [constantes à qualifier](../eau-et-bateaux.md#constantes-à-qualifier) et dans les procédures de [execution-ecran.md](../execution-ecran.md) : ces deux documents ne sont que partiellement à jour. Le relevé détaillé est local (`captures/eau/notes25.md`, ignoré par Git).
2. Gardien actif de 10.159. Le but continue désormais sous les tirs jusqu’à 12 points de vie (décision du joueur). Reste à corriger : un tir pendant `leave_water` laisse le joueur à terre sans que le trajet le reconnaisse (`not_in_water` répété, puis `drift`).
3. Jouer les restes de la table.
4. Écrire les tests manquants : regard rasant de `sight`, `_shore_unseen`, `entity_hidden`, `boarding_shore`, `WET_SIGHT`, `LOOK_AGAIN`, `_lean`, `chase`, `give_up_detours`, `result_unnamed` au backend, `read_again`, `moved` pendant `unload_rider`.

**Changements de comportement à connaître**

- L’eau déduite est aussi admise pour les colonnes de bulles et sous la glace.
- `lava` : une tête vue vide au-dessus de pieds lus secs suffit à dire la case sèche ; fuir le feu admet un sol dont la tête n’est pas vue.
- Seau : la ligne d’entité masquée est tolérée, comme pour le bateau ; l’eau versée se reprend même si le joueur dérive.
- `board_boat` et les coups : si le dessus de la coque est hors de portée, la coque lue sur le regard suffit. La recherche d’un passager n’a alors pas lieu.
- Passagers : un animal debout sur la coque n’est plus dit à bord. Sur un **radeau**, rien ne distingue les deux cas : `load_rider` y est refusé, `raft_unproven`. Un jeune debout échappe encore à cette preuve.
- Un bateau laissé à flot est contourné par le nageur.
- `leave_water` n’est plus refusé quand la santé est déjà sous le seuil.
- Monument : passe en surface après un objet manquant ; fatigue affichée refusée avant la plongée ; combat accepté depuis une eau déduite ; recul de deux cases toléré, puis retour à la place avant de chercher la cible.
- Une case devenue illisible dans le menu du joueur est nommée par survol, sans clic.
- Barre rapide : un objet jamais appris est aussi cherché parmi les gabarits ; main secondaire dite vide dans une scène très sombre.

**Défauts connus, non corrigés**

- Bateau jamais choisi sur une eau inconnue : elle doit d’abord être vue sur trois cases de large.
- L’action suivante peut être refusée (« immobilité ») quand le bateau glisse encore.
- À la nage, l’objet du bateau cassé tombe souvent hors de portée (`item_missing`) ; le trajet va le chercher.
- Arrêt pendant la pêche : la ligne reste à l’eau et la canne lancée n’est plus reconnue (`rod_not_held`).
- Barre pleine de pierre : `hotbar_unread`.

**Accords du joueur, 2026-12-24**

- Le bateau qu’il vient de quitter peut être frappé sans lire la ligne d’entité, souvent hors de l’écran à l’échelle 4.
- `dive_to` accepte l’eau déduite (D10) sous une surface vue.
- Essais risqués permis **dans les mondes de qualification seulement** : lave ou feu sans protection, trajets sous potion de 6 puis 9 blocs (10.153, étape 7), grand gardien (10.159, étape 6).

## Lancement

Installation et configuration : [README](../../README.md#installation-et-observation-passive). `config.local.json` est propre au poste et ignoré par Git.

| But | Commande, depuis la racine |
| --- | --- |
| Démonstration simulée, sans jeu | `.\.venv\Scripts\python.exe .\scripts\mc.py demo` |
| Lire l’écran, sans aucune entrée | `.\.venv\Scripts\python.exe .\scripts\mc.py observe --config .\config.local.json --hwnd $hwnd --wait 5` |
| Manageuse, JSON ou MCP (envoie des entrées) | `.\.venv\Scripts\python.exe .\scripts\mc.py json --screen --world <nom> --config .\config.local.json --hwnd $hwnd` (ou `mcp`) |
| Session d’opérateur (envoie des entrées) | `.\.venv\Scripts\python.exe .\scripts\mc.py screen-session --config .\config.local.json --hwnd $hwnd --focus` |

`$hwnd` vient de `mc.py status`. F8 ou `mc.py stop` arrête tout ; `mc.py reset-stop` réarme.

## Tests

```powershell
& .\.venv\Scripts\python.exe -m ruff check runtime scripts src tests
& .\.venv\Scripts\python.exe -m pytest
& .\.venv\Scripts\python.exe -m compileall -q runtime scripts src tests
& .\.venv\Scripts\python.exe -m pip check
```

**Sur `8b2cb11` plus les corrections commitées avec cette page** (2026-12-26) : `ruff check`, `compileall` et `pip check` réussis ; suite complète : 5207 réussis, 2 ignorés, aucun échec.

**Sur `35c9089` plus les corrections commitées le 2026-12-26** : `ruff check`, `compileall` et `pip check` réussis ; suite complète réussie, aucun échec.

**Sur `7340921`** (2026-12-24) : `ruff check`, `compileall` et `pip check` réussis ; suite complète : 5118 réussis, 2 ignorés, aucun échec, environ 2 min 30 s avec `pytest -n 20 --dist worksteal`.

Ne pas adapter un test sans avoir vérifié qu’il ne révèle pas un vrai défaut.

Référence avant ces corrections : résultats du 2026-12-24, sur `0a06e6d` plus la correction des constats de ruff, Python 3.12.3, sans jeu :

| Commande | Résultat |
| --- | --- |
| `ruff check` | Réussi (39 constats corrigés le 2026-12-24, sans changement de comportement) |
| `compileall` | Réussi |
| `pip check` | Réussi (`No broken requirements found.`) |
| `pytest tests/test_screen_gauges.py tests/test_screen_vitals.py` | 53 tests et 98 sous-tests réussis, aucun ignoré |
| `pytest`, suite complète (5080 tests collectés) | 0 échec, 2 ignorés (liens symboliques indisponibles ; fenêtre témoin, qui demande `MINECRAFTIA_WINDOW_TESTS=1`) |

**Piège rencontré.** Le premier lancement de pytest a échoué avant tout test : `PermissionError` sur `%TEMP%\pytest-of-<utilisateur>`, dossier ancien illisible par la session. Les résultats pytest ci-dessus ont été obtenus en plaçant les fichiers temporaires dans un dossier existant et accessible :

```powershell
$env:PYTEST_DEBUG_TEMPROOT = (New-Item -ItemType Directory -Force "$env:TEMP\minecraftia-pytest").FullName
```

## Organisation du code

| Dossier | Rôle |
| --- | --- |
| `src/minecraftia/` | Règles sans dépendance au système : moteur (`engine.py`), buts (`goals.py`), protocole (`manager.py`, `mcp.py`), carte, trajets, preuves |
| `runtime/` | Windows : capture, lecture de l’écran (`screen_*.py`), entrées, exécutants |
| `scripts/mc.py` | Seul point d’entrée en ligne de commande |
| `tests/` | Tests ; les fichiers `*_sim.py` simulent le jeu, de mémoire |
| `forge/` | Adaptateur facultatif, jamais requis |

Toute action passe par `Engine.propose`. Les capacités **internes** (`internal=True`) sont absentes du catalogue de la manageuse, qui les emploie seulement par un but de `delegate` : `craft`, `smelt`, `collect_drops`, `harvest`, `find`, `place_blocks`, `move_to`, `fish`, `bucket` (`GOAL_KINDS`, `goals.py`).

| Eau | Règles (`src/minecraftia/`) | Exécution (`runtime/`) |
| --- | --- | --- |
| Carte, réglage | `water_map.py`, `water_config.py` | `screen_tracker.py` |
| Nage, plongée, air | `swim.py`, `dive.py`, `air_watch.py` | `screen_swim.py`, `screen_dive.py` |
| Bateau | `boat.py`, `sail.py`, `boat_chest.py`, `boat_rider.py`, `boat_build.py` | `screen_boat.py`, `screen_sail.py`, `screen_boat_chest.py`, `screen_boat_rider.py` |
| Trajets, but `move_to` | `travel.py`, `travel_run.py`, `move_run.py` | `screen_goals.py` |
| Eaux difficiles, lave | `rapids.py`, `bubbles.py`, `ice.py`, `lava.py`, `lava_bridge.py`, `footing.py` | `screen_rapids.py`, `screen_fire.py` |
| Seau, pêche | `bucket*.py`, `fishing.py`, `fish_run.py` | `screen_bucket.py`, `screen_fishing.py` |
| Sous l’eau (interne) | `effects.py`, `potions.py`, `cave.py`, `breath_trip.py`, `water_combat.py`, `immersed_combat.py`, `slow_break.py`, `wreck*.py`, `monument*.py` | `screen_effects.py`, `screen_potion.py`, `screen_cave.py`, `screen_breath_trip.py`, `screen_water_combat.py`, `screen_immersed.py`, `screen_wreck.py`, `screen_monument.py` |

## État exact

**Essayé en jeu** (solo ; sections d’[execution-ecran.md](../execution-ecran.md))

| Domaine | Variante | Sections |
| --- | --- | --- |
| Lecture de l’écran, coffres, dépôts exacts, parcours par une manageuse MCP | vanilla 1.20.6 et Forge 1.20.1 | 10.13 à 10.65 |
| Fabrication, cuisson, sommeil, heure | vanilla 1.20.6 | 10.66 à 10.84, 10.95 |
| Marche, contournement, montée et descente d’un bloc, sur monde plat | vanilla 1.20.6 | 10.85 à 10.93 |
| Casser, ramasser, récolter un arbre, poser | vanilla 1.20.6 | 10.96 à 10.100, 10.102, 10.103 |

**Écrit, validé en simulation seulement** (nage et bateau : essais commencés, voir le [chantier en cours](#chantier-en-cours--essais-de-leau-en-jeu-suspendu-le-2026-12-24))

| Domaine | Accès de la manageuse | Procédure écrite |
| --- | --- | --- |
| Terrain naturel, but `find` | `find` | 10.101 |
| Survie : santé, faim, manger, combat à terre | Lectures et garde-fous | [monde-survie.md](../monde-survie.md#procédure-dessai-en-jeu-à-jouer-sur-main) |
| Vérification des constructions | Opérations de blocs | [monde-construire.md](../monde-construire.md#procédure-dessai-en-jeu-sur-main) |
| Nage, plongée, bateau, `move_to` (livraison A) | `move_to` | 10.104 à 10.117 |
| Courant, chutes, bulles, glace, lave (B) | Par les trajets | 10.118 à 10.129 |
| Seau, pêche, coffre de bateau, passagers, bateau fabriqué (C) | `bucket`, `fish`, trajets | 10.130 à 10.146 |
| Potions, combat dans l’eau, grottes, épaves, monuments, eau déduite (D) | **Aucun** : `loot_wreck` et `monument` sont refusés | 10.147 à 10.160 |

Pour l’eau, seules les mesures du [chantier en cours](#chantier-en-cours--essais-de-leau-en-jeu-suspendu-le-2026-12-24) existent ; les autres constantes sont supposées. Aucun serveur n’a été essayé, pour aucune capacité.

**Manquant dans le code**

- **SUB-02, partiel.** `runtime/screen_potion.py` lit les enchantements du casque et des bottes (Respiration, Affinité aquatique, Agilité aquatique) et les rend dans `gear`. Aucune décision ne s’en sert : ni durée d’air, ni vitesse, ni durée de cassage.
- **BAT-10, non écrit.** `boat_chest.leash_offer` répond toujours `offered: false`, avec un motif. Aucun geste n’attache une laisse à un bateau. La laisse de `unload_rider` sert à autre chose : faire descendre un animal.
- Vision nocturne, grâce du dauphin et résistance au feu : lues, sans effet sur les décisions.
- Capacités écrites qu’aucun but ni trajet n’appelle : `dive_to`, `transfer_boat_chest`, `load_rider`, `unload_rider`, `swim_under_ice`, `leave_ice`, combat à la surface.

## Nage, plongée et bateau en bref

Détail, gardes et tests : [eau-et-bateaux.md](../eau-et-bateaux.md). Les valeurs sont celles du code, supposées sauf mention d’une mesure.

- **Nage** (`swim_segment`) : tronçons de 12 blocs au plus sur de l’eau de surface vue, tête hors de l’eau. Les trajets l’emploient.
- **Plongée** (`dive_to`) : la remontée est prouvée avant de descendre, aller et retour en 8 s au plus (`water.max_dive_seconds`, de 1 à 10). Interne, sans appelant : `move_to` ne plonge jamais.
- **Bateau** : poser, monter, naviguer par tronçons de 16 blocs, accoster, descendre, reprendre. Un trajet le choisit s’il est estimé plus rapide que la nage, dès une vingtaine de blocs d’eau en simulation (seuil non mesuré en jeu), et peut en fabriquer un. Le bateau de la session n’est connu qu’en mémoire : après un redémarrage, il n’est plus repris.
- **Eau déduite** (D10) : sous une surface vue, l’eau est supposée continue jusqu’au bloc visé. Hypothèse non vérifiée en jeu, réservée aux trajets immergés internes.

## Prochaines étapes

1. Reprendre le [chantier en cours](#chantier-en-cours--essais-de-leau-en-jeu-suspendu-le-2026-12-24). Ordre proposé des premiers essais : [10.105](../execution-ecran.md#10105-lecture-seule--la-ligne--targeted-fluid-), [10.148](../execution-ecran.md#10148-lecture-seule--lignes--targeted-fluid--et--targeted-block--ensemble), [10.149](../execution-ecran.md#10149-eau-déduite-comparée-à-la-réalité). Conditions et arrêts : [premiers essais](../execution-ecran.md#premiers-essais-proposés-sans-plonger).
2. Reporter les mesures dans les constantes et dans les simulateurs `tests/*_sim.py`, puis seulement passer aux essais où le joueur entre dans l’eau.
3. Hors de l’eau : procédures 10.101 (terrain naturel) et survie, toujours à jouer.

## Questions ouvertes, non décidées

- **Ordre des essais en jeu.** L’ordre ci-dessus est une proposition.
- **Épaves et monuments** : la manageuse pourra-t-elle demander leur fouille (`loot_wreck`, `monument`) ? Aujourd’hui, non.
- **Coffres non déclarés d’une épave** : pourra-t-on les ouvrir ? Aujourd’hui, seul un coffre de la liste `chests` s’ouvre ; une épave découverte n’en a donc aucun.

## Règles à ne pas oublier

- Accord du joueur avant chaque série d’entrées en jeu, et avant tout push. Monde de qualification restauré avant et après.
- Coordonnées réelles, captures, journaux et mémoire restent dans `captures/`, `reports/` et `config.local.json`, ignorés par Git.
- Toujours dire le niveau de preuve : simulation, poids locaux ou Minecraft (version, chargeur, solo ou serveur).
- Réponses et documents en français.

Décisions du joueur sur l’eau : l’eau vue peut être traversée (DE1, remplace QD7 pour les trajets) ; sous respiration aquatique prouvée, la distance n’est bornée que par la durée restante moins 10 s, **risque de noyade accepté** (D9) ; l’eau profonde peut être déduite pour les trajets immergés (D10). Les autres : [décisions structurantes](etat.md#décisions-structurantes).

Le cahier des charges « Eau et bateaux » (version 2, 23 décembre 2026) n’est **pas dans ce dépôt** : il est resté dans celui de l’orchestrateur, sous `specifications/MinecraftIA_Eau_et_bateaux.md`. Ses 45 exigences sont reprises dans la [table des exigences](../eau-et-bateaux.md#exigences-modules-tâches-et-tests). Sa section 13, propre à l’orchestrateur (moteurs, audits, quotas), ne s’applique plus.

## Défauts du code consignés, non corrigés

- **Session bloquée** : un regard non prouvé juste avant une marche laisse un effet « incertain » que `reconcile` ne lève jamais (`last_walk` vide). Vu en jeu une fois.
- **`leave_water` refusé `not_in_water`** au contact de la berge, puis réussi au second appel. Vu en jeu une fois.

- **Messages inexacts** : `breath_trip.py:11` et `68`, `cave.py:289`, `engine.py:480` et `494` parlent d’un chemin « entièrement vu », alors que l’eau déduite y est acceptée.
- **SUB-02 et BAT-10** : voir « Manquant dans le code ».
