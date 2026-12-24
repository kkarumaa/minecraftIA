# Reprendre le développement

Point d’entrée d’une nouvelle session, écrit le 2026-12-24 d’après le code de la branche au commit `9d1a46f`. Le développement continue directement dans ce dépôt, **sans l’orchestrateur** qui a produit le chantier « eau et bateaux ». En cas d’écart entre un document et le code, le code fait foi.

Ensuite : [état du projet](etat.md) (exigences, décisions, dette), [journal](journal.md) (historique), [AGENTS.md](../../AGENTS.md) (règles).

## Branche

- Travail à jour : **`main`**, qui contient l’eau, les bateaux et la lave depuis le 2026-12-24 (avance rapide depuis `73819e9`, accord du joueur).
- `orchestrateur/minecraftia-eau-et-bateaux` est la branche d’origine de ce travail, conservée ; ne plus y développer.
- Rien n’est poussé : au 2026-12-24, `origin/main` est encore à `2bb727a`. Envoi : accord du joueur.
- Les branches `orchestrator/…` non fusionnées contiennent deux ébauches anciennes (`effects.py`, `boat.py`), remplacées par les modules actuels. Ne pas les fusionner.
- Des worktrees de l’orchestrateur et d’anciens agents existent encore (`git worktree list`). Leur nettoyage demande l’accord du joueur.

```powershell
git switch main
```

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

Résultats du 2026-12-24, sur `9d1a46f`, Python 3.12.3, sans jeu :

| Commande | Résultat |
| --- | --- |
| `ruff check` | **Échec : 39 constats**, absents de `main` ([détail](#défauts-du-code-consignés-non-corrigés)) |
| `compileall` | Réussi |
| `pip check` | Réussi (`No broken requirements found.`) |
| `pytest tests/test_screen_gauges.py tests/test_screen_vitals.py` | 53 tests et 98 sous-tests réussis, aucun ignoré |
| `pytest`, suite complète (5080 tests collectés) | 0 échec, 2 ignorés (liens symboliques indisponibles ; fenêtre témoin, qui demande `MINECRAFTIA_WINDOW_TESTS=1`), 4 min 31 s |

**Piège rencontré.** Le premier lancement de pytest a échoué avant tout test : `PermissionError` sur `%TEMP%\pytest-of-<utilisateur>`, dossier ancien illisible par la session. Les deux résultats pytest ci-dessus ont été obtenus en plaçant les fichiers temporaires dans un dossier existant et accessible :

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

**Écrit, validé en simulation seulement, jamais essayé en jeu**

| Domaine | Accès de la manageuse | Procédure écrite |
| --- | --- | --- |
| Terrain naturel, but `find` | `find` | 10.101 |
| Survie : santé, faim, manger, combat à terre | Lectures et garde-fous | [monde-survie.md](../monde-survie.md#procédure-dessai-en-jeu-à-jouer-sur-main) |
| Vérification des constructions | Opérations de blocs | [monde-construire.md](../monde-construire.md#procédure-dessai-en-jeu-sur-main) |
| Nage, plongée, bateau, `move_to` (livraison A) | `move_to` | 10.104 à 10.117 |
| Courant, chutes, bulles, glace, lave (B) | Par les trajets | 10.118 à 10.129 |
| Seau, pêche, coffre de bateau, passagers, bateau fabriqué (C) | `bucket`, `fish`, trajets | 10.130 à 10.146 |
| Potions, combat dans l’eau, grottes, épaves, monuments, eau déduite (D) | **Aucun** : `loot_wreck` et `monument` sont refusés | 10.147 à 10.160 |

Aucune constante de l’eau (vitesses, délais, distances) n’est mesurée. Aucun serveur n’a été essayé, pour aucune capacité.

**Manquant dans le code**

- **SUB-02, partiel.** `runtime/screen_potion.py` lit les enchantements du casque et des bottes (Respiration, Affinité aquatique, Agilité aquatique) et les rend dans `gear`. Aucune décision ne s’en sert : ni durée d’air, ni vitesse, ni durée de cassage.
- **BAT-10, non écrit.** `boat_chest.leash_offer` répond toujours `offered: false`, avec un motif. Aucun geste n’attache une laisse à un bateau. La laisse de `unload_rider` sert à autre chose : faire descendre un animal.
- Vision nocturne, grâce du dauphin et résistance au feu : lues, sans effet sur les décisions.
- Capacités écrites qu’aucun but ni trajet n’appelle : `dive_to`, `transfer_boat_chest`, `load_rider`, `unload_rider`, `swim_under_ice`, `leave_ice`, combat à la surface.

## Nage, plongée et bateau en bref

Détail, gardes et tests : [eau-et-bateaux.md](../eau-et-bateaux.md). Les valeurs sont celles du code, toutes supposées.

- **Nage** (`swim_segment`) : tronçons de 12 blocs au plus sur de l’eau de surface vue, tête hors de l’eau. Les trajets l’emploient.
- **Plongée** (`dive_to`) : la remontée est prouvée avant de descendre, aller et retour en 8 s au plus (`water.max_dive_seconds`, de 1 à 10). Interne, sans appelant : `move_to` ne plonge jamais.
- **Bateau** : poser, monter, naviguer par tronçons de 16 blocs, accoster, descendre, reprendre. Un trajet le choisit s’il est estimé plus rapide que la nage, à partir d’une trentaine de blocs d’eau, et peut en fabriquer un. Le bateau de la session n’est connu qu’en mémoire : après un redémarrage, il n’est plus repris.
- **Eau déduite** (D10) : sous une surface vue, l’eau est supposée continue jusqu’au bloc visé. Hypothèse non vérifiée en jeu, réservée aux trajets immergés internes.

## Prochaines étapes

1. Corriger les 39 constats de ruff, sans changer le comportement.
2. Avec l’accord du joueur, commencer les essais de l’eau **sans plonger**. Départ proposé : [10.105](../execution-ecran.md#10105-lecture-seule--la-ligne--targeted-fluid-), [10.148](../execution-ecran.md#10148-lecture-seule--lignes--targeted-fluid--et--targeted-block--ensemble), [10.149](../execution-ecran.md#10149-eau-déduite-comparée-à-la-réalité). Conditions et arrêts : [premiers essais](../execution-ecran.md#premiers-essais-proposés-sans-plonger).
3. Reporter les mesures dans les constantes et dans les simulateurs `tests/*_sim.py`, puis seulement passer aux essais où le joueur entre dans l’eau.
4. Hors de l’eau : procédures 10.101 (terrain naturel) et survie, toujours à jouer.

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

- **Ruff, 39 constats** : 33 lignes trop longues (E501) ; 2 variables inutilisées (F841, `runtime/screen_boat.py:596`, `runtime/screen_sail.py:418`) ; 2 captures de variable de boucle (B023, `tests/test_lava_engine.py:246` et `247`) ; 1 parenthèse superflue (UP034, `src/minecraftia/travel.py:512`) ; 1 ordre d’imports (I001, `tests/test_fishing.py:3`).
- **Messages inexacts** : `breath_trip.py:11` et `68`, `cave.py:289`, `engine.py:479` et `493` parlent d’un chemin « entièrement vu », alors que l’eau déduite y est acceptée.
- **SUB-02 et BAT-10** : voir « Manquant dans le code ».
