# Reprendre le développement

Point d’entrée d’une nouvelle session, mis à jour le 2026-12-24 à la suspension des premiers essais de l’eau en jeu. Le développement continue directement dans ce dépôt, **sans l’orchestrateur** qui a produit le chantier « eau et bateaux ». En cas d’écart entre un document et le code, le code fait foi.

Ensuite : [état du projet](etat.md) (exigences, décisions, dette), [journal](journal.md) (historique), [AGENTS.md](../../AGENTS.md) (règles).

## Branche

- Travail à jour : **`main`**, qui contient l’eau, les bateaux et la lave depuis le 2026-12-24 (avance rapide depuis `73819e9`, accord du joueur).
- `orchestrateur/minecraftia-eau-et-bateaux` est la branche d’origine de ce travail, conservée ; ne plus y développer.
- `main` est poussée sur `origin/main` depuis le 2026-12-24. Tout nouvel envoi : accord du joueur.
- Les branches `orchestrator/…` non fusionnées contiennent deux ébauches anciennes (`effects.py`, `boat.py`), remplacées par les modules actuels. Ne pas les fusionner.
- Des worktrees de l’orchestrateur et d’anciens agents existent encore (`git worktree list`). Leur nettoyage demande l’accord du joueur.

```powershell
git switch main
```

## Chantier en cours : essais de l’eau en jeu (suspendu le 2026-12-24)

Demande du joueur : mesurer en jeu tout ce que « eau et bateaux » laisse à qualifier, corriger, et obtenir un résultat fluide. Corrections commitées sur `main` (`7340921`). Suite complète réussie. Minecraft est fermé et le monde Nature restauré (identique à la référence).

**Joué** (vanilla 1.20.6, solo, échelle 4, monde Nature, bassin de sources à berges au ras de l’eau)

| Sujet | Résultat |
| --- | --- |
| 10.105, 10.148 | Réussies pour la pierre et l’eau. Herbe, plante d’eau et eau qui coule : non essayées |
| Entrer, nager, regarder, sortir, se maintenir (10.109, 10.110, 10.112, en partie) | Fonctionnent |
| 10.111 | Glissade et sortie au ras : 3 sur 3. Berge un bloc plus haute, seule : non jouée |
| `move_to`, 32 blocs, eau jamais vue, budget 120 s | **6 sur 6**, 53 à 68 s, 16 à 21 actes |
| `move_to`, 32 blocs, eau déjà vue, à la nage | Réussi : 25 à 28 s |
| `move_to` en bateau, aller et retour, eau déjà vue | **4 sur 4**, 20 à 21 s, 9 actes, bateau repris à chaque fois. Joué **avant** la dernière correction de la barre |
| 10.113, 10.114 : demi-tour, accostage, descente | Après la dernière correction de la barre : 6 sur 6 (radeau de bambou et bateau à coffre). Radeau repris 2 fois sur 2 |
| 10.138, coffre d’un bateau | **Échec** : `open_boat_chest` refusé `entity_unreadable`, 2 fois sur 2 |
| 10.116, plongée | **Échec** : `dive_to` refusé `unseen_water`, 2 fois sur 2 ; troisième essai arrêté par un balayage « incertain ». Aucune plongée jouée. Corrigé depuis (eau déduite acceptée), **en simulation seulement** |
| 10.149, bassin seul | 195 cases déduites, aucune hors de l’eau posée. Site avec surplomb, plante, eau qui coule et lave : non joué |

Tout le reste de 10.107 à 10.160 n’est pas joué.

**Mesures** : nage 2,34 blocs/s ; élan 0,5 bloc ; descente avec Maj 4 à 4,5 blocs/s (2 supposés) ; remontée 2,3 blocs/s ; entrée 1,3 s ; sortie 2,3 à 4,1 s ; flottaison 0,523, conforme ; bateau : pose 1,1 à 1,3 s, embarquement 1,7 s, 15 blocs en 3,8 s, demi-tour et retour 6 à 7,5 s, descente 1,1 à 1,7 s, reprise 5,3 s et 10 coups. Un appui bref tourne le bateau d’environ 10° ; il glisse encore d’un demi-bloc de côté après un virage. Les vitesses de plongée et la table des [constantes à qualifier](../eau-et-bateaux.md#constantes-à-qualifier) restent à mettre à jour.

**Défauts connus, non corrigés**

- `open_boat_chest` exige la ligne « Targeted Entity », poussée hors de l’écran à l’échelle 4 par les étiquettes du bloc vu sous l’eau. Le bateau à coffre n’est donc pas repris non plus (`chest_unproven`).
- Après un tronçon en pleine eau, le bateau glisse encore : l’action suivante peut être refusée (« immobilité »).
- Un regard non prouvé avant une marche laisse un « incertain » que `reconcile` ne lève pas.

**À faire ensuite, dans l’ordre**

1. Rejouer l’aller et retour de `move_to` en bateau avec la barre corrigée, puis les largeurs de 10.115.
2. Jouer la plongée (10.116), depuis une colonne balayée avec ses voisines ; traiter le coffre du bateau (ci-dessus), puis le rejouer.
3. Finir A (10.107, 10.108, berge haute de 10.111, 10.117), 10.149, puis B, C et D, essais risqués compris (accord ci-dessous).
4. Écrire les tests manquants : regard rasant de `sight`, `_shore_unseen`, `entity_hidden`, `boarding_shore`, `WET_SIGHT`, `LOOK_AGAIN`, `_lean`.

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
