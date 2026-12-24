# Agir sur le monde : ramasser les objets tombés (`collect_drops`)

**Statut au 2026-12-18 : R1 et R2 livrés en simulation, décisions du joueur du jour appliquées (section [Décisions du joueur](#décisions-du-joueur-2026-12-18))** (but `collect_drops` délégable sur le backend écran, lecteur d’inventaire complet). Joué en jeu depuis ([10.99](execution-ecran.md#1099-bûche-cassée-ramassée-et-apprise), 10.102). Chantier « agir sur le monde », lot 3 sur 4 (barre rapide, casser, **ramasser**, poser), mené en parallèle des autres lots. Suivi : [etat.md](pilotage/etat.md). Les ajouts au protocole, à la configuration et au catalogue sont facultatifs et **validés par le joueur** (section [Questions](#questions-pour-le-joueur)).

## Objectif

Ramasser les objets au sol près d’une position (bloc que `break_block` vient de casser, ou position donnée par la manageuse), dans la zone autorisée par la session, et **prouver le gain par l’inventaire**. Sans mod : F3 ne liste pas les objets au sol, aucun indice visuel ni sonore n’est exigé.

## Ce que fait le jeu (vanilla, à qualifier)

| Fait | Valeur vanilla (code du jeu, non mesurée ici) | Constante |
| --- | --- | --- |
| Ramassage | boîte du joueur (0,6 × 1,8) élargie de 1 bloc horizontalement et 0,5 verticalement | `PICKUP_REACH_H` = 1,3, `PICKUP_REACH_V` = 0,5 |
| Délai avant ramassage | 10 ticks (0,5 s) pour un bloc cassé ; 40 ticks (2 s) pour un objet jeté | `pickup_delay` = 1,0 s |
| Dispersion | apparition au centre du bloc ± 0,25, petite vitesse aléatoire, chute jusqu’au sol | `DROP_SPREAD` = 0,75 bloc |
| Disparition | 6000 ticks (5 min) au sol | `max_drop_age` = 240 s |
| Rangement | case choisie, main secondaire, puis piles partielles de 0 à 35 (barre d’abord), puis première case vide de 0 à 35 | `predict_slots` |
| Inventaire plein | l’objet reste au sol | refus `inventory_full` avant tout pas |

## Décisions initiales (R1 à R10, validées le 2026-12-18)

| # | Décision |
| --- | --- |
| R1 | **Forme : but de sous-mission** `{"kind": "collect_drops", "at": [x, y, z], "item"?, "quantity"?}` passé par `delegate` (`criteria.goal`), comme `craft` et `smelt`. Le but enchaîne des pas bornés déjà validés par `Engine.propose(internal=True)` (`walk_segment`, `step_segment`), des attentes sans entrée et des lectures : même circuit pour la manageuse, l’agent local et le mode assisté. Aucune opération nouvelle ; la manageuse ne pilote pas les touches. |
| R2 | **Preuve = inventaire du joueur**, lu avant et après par une **lecture distincte**. Le gain se calcule sur les cases lues des deux côtés ; une case non lue ou non identifiée n’est jamais comptée. Le gain attendu est confirmé s’il est entièrement visible ; sinon le résultat dit ce qui est prouvé. |
| R3 | **Deux lectures possibles** (port `PlayerInventoryReader`) : la **barre rapide** en vue de jeu (9 cases, lot de la session `monde-barre-rapide`) ou l’**inventaire complet** par le menu du joueur (36 cases, ouverture par `key.inventory`, fermeture par Échap). Avant : complet si aucune lecture complète récente n’existe. Après : la barre suffit si la règle de rangement prévoit que tout l’attendu y va **et** qu’elle montre le gain entier ; sinon lecture complète. |
| R4 | **Place prévue avant de partir** : cases vides et piles partielles de l’objet attendu (taille de pile connue par `stack_sizes`, sinon une case par objet, comme E8.2). Objet attendu inconnu : au moins une case vide. Sinon `blocked` / `inventory_full`, aucune entrée. |
| R5 | **Zone** : le centre de `at` et chaque arrivée de pas dans la zone de la session avec la marge de la marche (`WALK_ZONE_MARGIN`) ; `at` à au plus `max_distance` (12 blocs par défaut) du joueur ; de nuit, la règle de la marche s’applique (seul un trajet qui rapproche du lit). |
| R6 | **Déplacement** : colonne de ramassage = colonne de `at` si elle est praticable à la même hauteur (ou une marche d’un bloc), sinon la colonne voisine la plus proche d’où `at` est dans la boîte de ramassage ; itinéraire par la carte du terrain (`route`) comme l’approche des stations ; un objet sous les pieds d’un trou d’un bloc n’est ramassé qu’en y descendant (descente seulement vers un sol connu). |
| R7 | **Attente bornée sans entrée** à l’arrivée : `pickup_delay`, puis lectures espacées jusqu’à `pickup_timeout` (2,5 s) ; aucune nouvelle marche. |
| R8 | **Pas de boucle** : un seul passage. Gain nul : `blocked` / `drops_missing` ; gain **partiel** : `succeeded` / `drops_partial` avec le manque chiffré (décision du 2026-12-18, `missing` et `evidence.missing_count`). Quantité prouvée, `drop_fate: "unknown"` et causes possibles (trou, eau, disparition, ramassé par un autre joueur, inventaire plein entre-temps) dans les deux cas. La manageuse décide. |
| R9 | **Résultat incertain** (`uncertain`) seulement si l’effet n’est pas prouvé : lecture d’après impossible, pas de marche incertain, menu du joueur resté ouvert. Réconciliation : relire l’inventaire, jamais de nouveau pas. |
| R10 | **Interface avec `break_block`** : `request_from_break(break)` adapte le **vrai** champ `break` du lot « casser » (`BreakResult.to_dict()` : `status` `broken`, `position`, `expected_drop`) ; voir [Décisions du joueur](#décisions-du-joueur-2026-12-18). |

## Décisions du joueur (2026-12-18)

| # | Décision | Réalisation |
| --- | --- | --- |
| R11 | **Preuve par l'inventaire une seule fois, à la fin de la série** de ramassages (la fluidité prime : pas d'ouverture du menu à chaque bloc). | Référence = **inventaire connu au départ** : dernière lecture complète valide (`env.known_inventory()`, source `full`, au plus `REFERENCE_MAX_AGE` = 600 s, à qualifier, et aucune action qui change les quantités depuis : `ScreenControl.execute` l'oublie hors `INVENTORY_NEUTRAL`) ; sinon **une seule** lecture complète au début de la série. Clé `final` du but (défaut vrai) : `final: false` n'ouvre aucun menu, approche, attend et lit la barre rapide comme **indice** seulement (`evidence.hotbar_hint`, `succeeded` / `drops_pending_proof`, jamais une preuve) ; le dernier ramassage (`final` vrai) compare l'inventaire de fin à la référence de la série (le gain de toute la série, `quantity` = total attendu). Une preuve par la barre rend la référence caduque (`env.forget_inventory()`). Un `break_block` avec `collect` lance un ramassage `final` vrai (preuve immédiate) ; pour une série fluide, casser sans `collect` puis un but `collect_drops` par bloc, `final: false` sauf le dernier. |
| R12 | **Gain partiel = `succeeded` avec le manque chiffré** ; gain nul reste un échec. | `judge` : `succeeded` / `drops_partial`, `missing` (par objet attendu) et `evidence.missing_count`. Le but attend toujours `pickup_timeout` avant de conclure partiel. |
| R13 | **`collect_drops` reste un but `delegate`** et le cassage peut l'enchaîner (`collect` sur `break_block`). | Voir [monde-casser.md](monde-casser.md#décisions-du-joueur-2026-12-18) (D2). |

## Corrections après l'essai en jeu 10.96 (2026-12-18)

Simulation seulement (voir [monde-casser.md](monde-casser.md#corrections-après-lessai-en-jeu-1096-2026-12-18) pour le détail côté cassage).

| # | Constat de l'essai | Réalisation |
| --- | --- | --- |
| R14 (10.96 b) | Ramassage enchaîné **non lancé** parce que `expected_drop` était vide. | `request_from_break` lance le but dès que le cassage est prouvé, sauf si l'objet est connu comme « rien » (`break.drop` `none`, tags ou appris). Objet inconnu : preuve par tout gain. |
| R15 (10.96 c) | Objet ramassé **pendant l'appui** : le but le voyait déjà présent et concluait `drops_missing`. | La référence d'inventaire du but enchaîné est la lecture complète **antérieure au premier appui** (`break_block` avec `collect` la prend avant toute attaque et ne l'oublie pas) ; `CollectRun` compare à elle. Série `final: false` : la référence est celle d'avant le premier cassage. |
| R16 (QB3b) | L'objet obtenu à main nue n'est pas déductible des tags. | La preuve d'inventaire finale **apprend** l'objet obtenu pour (bloc, objet tenu) : `CollectRun` appelle `env.learn_drop` (gain prouvé ; « rien » seulement sans ambiguïté : inventaire lu en entier des deux côtés, joueur dans la boîte, attente écoulée, aucun autre gain). Un but non final, une preuve par la barre ou une lecture illisible n'apprennent rien. |

## Corrections après l'essai en jeu 10.97 (2026-12-18)

Simulation seulement.

| # | Constat de l'essai | Réalisation |
| --- | --- | --- |
| R17 (10.97 a) | Après un cassage confirmé, le but a marché jusqu'à la colonne **voisine**, jugée « dans la boîte » (`in_pickup_box` suppose l'objet au repos au centre du bloc). L'objet avait roulé d'environ un bloc, hors de portée. | **Mode colonne** : si la carte du terrain prouve le **bloc d'origine vide** (cassage confirmé : `ScreenControl._break` inscrit la case vide par `TerrainMap.cleared`, qui remplace un bloc plein connu ; ou lecture) et que `terrain.classify(at)` n'est ni « blocked » (tête obstruée) ni « hole » (sol connu vide : trou, eau), dans la zone. Un sol ou une tête **non observés** (« unknown », cas courant : le rayon de F3 ne les touche presque jamais) sont admis : `walk_segment` choisit alors seul le mode accroupi (retenue au bord, jamais de pari debout) et refuse un trou ou un obstacle connus ; les `step_segment` de `next_move` ne s'appuient que sur des cases connues, le critère d'arrivée est `in_column` (pieds dans la colonne du bloc **et** dans la boîte) ; un joueur déjà dans la boîte mais pas dans la colonne y marche encore. Colonne non sûre (bloc plein ou inconnu, trou, eau, sol absent) ou pas de carte : comportement d'avant (`evidence.column_mode` faux). Si la colonne est inaccessible alors que le joueur est déjà dans la boîte, l'attente commence comme avant. |
| R18 (10.97 b) | Quatre lectures complètes sans gain, puis `drops_missing` : rien trouvé, rien appris. | **Recherche bornée** (but `final` seulement, mode colonne, aucun gain ; un gain partiel garde l'attente d'avant ; un but non final ne cherche pas, il ne prouve rien) : la première attente (`pickup_delay` puis `pickup_timeout`) se passe **sans relecture complète** après la première lecture sans gain ; le but visite ensuite les colonnes voisines (les 8 autour du bloc, la plus proche du joueur d'abord, à égalité l'ordre fixe nord, est, sud, ouest, puis angles ; seulement celles ni « blocked » ni « hole » à la hauteur du bloc, donc « walkable » ou « unknown » parcourues accroupies, et dans la zone avec la marge de la marche), chaque déplacement étant un `walk_segment` ou `step_segment` du même circuit (observation relue après chaque pas, arrêt d'urgence vérifié à chaque pas). **Pas de menu pendant la recherche** : au plus un indice par la barre rapide (seulement si le rangement prévu y met l'objet), un gain complet confirme comme une preuve par la barre, un gain partiel arrête la recherche ; **une seule** lecture complète de preuve à la fin. Un déplacement refusé par le moteur ou un obstacle rencontré termine **cette colonne** seulement (`searched_columns` : `reached` faux, `refused` : motif) et la recherche passe à la suivante (le déplacement compte dans `search_moves`) ; `stopped`, `focus_lost` et `effect_unverified` s'arrêtent comme partout. |
| R19 | Bornes. | `collect_drops.search_moves` (0 à 16, défaut **8** déplacements, 0 : pas de recherche) et `collect_drops.search_seconds` (défaut **20 s**), toutes deux **à qualifier en jeu** ; au plus 3 déplacements vers une même colonne. `announce_collect` ajoute `search_moves` à `actions_bound`, une lecture finale et `search_seconds` au délai. Tout reste dans `max_actions`. |
| R20 | Compte rendu. | `evidence.column_mode`, `evidence.searched_columns` (`[{column: [x, z], reached}]`, dans l'ordre visité), `evidence.search` (`moves`, `max_moves`, `max_seconds`, `ended` : `found`, `gain_hint`, `moves_exhausted`, `time_exhausted`, `no_safe_column`, `walk_unavailable`) ; cause possible `item_rolled_beyond_search` en tête de `possible_causes`. |
| R21 | Apprentissage. | « Rien obtenu » (QB3b) n'est appris qu'à une preuve non ambiguë **et** sans recherche, ou après la visite réussie des 8 colonnes : une recherche partielle laisse la possibilité d'un objet roulé plus loin. |

Limites connues (à qualifier en jeu) : la portée de la recherche est le voisinage immédiat (un objet roulé de plus d'un bloc et demi du bord de la colonne voisine reste hors de portée) ; sans carte du terrain ni colonne prouvée, rien ne change ; un gain partiel ne lance la recherche que pour une récolte (nombre attendu connu) ; un but non final ne cherche pas (la fluidité d'une série prime, la recherche se fait au dernier ramassage).

## Interface du but

Entrée (`criteria.goal`) :

```json
{"kind": "collect_drops", "at": [10, 64, -3], "item": "minecraft:cobblestone", "quantity": 1}
```

- `at` : bloc d’origine des objets (entiers). `item` : facultatif, identifiant (`minecraft:` ajouté si absent). `quantity` : facultatif, 1 à 64, quantité attendue.
- Tolérance : sans `quantity`, tout gain ≥ 1 de `item` confirme ; sans `item`, tout gain confirme (`item_uncertain`). Un gain supérieur confirme avec la note `more_than_expected`. Les gains d’autres objets sont rapportés dans `evidence.other_gains`.

Clé facultative `final` (booléen, défaut vrai) : voir R11. Compte rendu (`GoalReport`) : `succeeded` / `drops_collected` (`produced` : gain prouvé) | `drops_partial` (gain partiel, `missing` chiffré) | `drops_pending_proof` (`final` faux, rien de prouvé), `blocked` / `drops_missing` | `inventory_full` | `out_of_zone` | `too_far` | `not_in_position` | `path_blocked`, `uncertain` / `inventory_unproven`. `evidence` : `before` et `after` (source `hotbar` ou `full`, cases lues), `gain`, `pickup_column`, `waited_seconds`, `drop_fate`, `possible_causes`.

Forme de `break_block` (alignée) : `break` = `{"status": "broken", "position": [x, y, z], "block": "...", "expected_drop": "...", ...}` ⇒ `{"kind": "collect_drops", "at": position}` (aucun objet imposé : l'objet obtenu dépend des tables de butin, non lues ; tout gain confirme, note `item_uncertain`).

## Configuration (ajout facultatif, validé)

Clé `collect_drops` de la configuration de session, absente par défaut : `pickup_delay`, `pickup_timeout`, `max_distance`, `max_drop_age`, et (essai 10.97) `search_moves`, `search_seconds`. Valeurs par défaut ci-dessus, toutes **à qualifier**.

## Lots

| Lot | Contenu | Preuve |
| --- | --- | --- |
| R1 | Module pur `collect_drops.py` (validation, place, colonne de ramassage, rangement prévu, jugement du gain) ; but `collect_drops` (machine à états à pas bornés) branché sur `parse_goal` et `delegate` ; port `PlayerInventoryReader` simulé ; tests. | Simulation |
| R2 | Lecteur d’inventaire complet du backend écran (menu du joueur ouvert et refermé, prouvés) ; barre rapide branchée après fusion de `monde-barre-rapide` ; enchaînement après `break_block` (paramètre `collect`, R13). | Simulation, puis jeu |
| R3 | Qualification en jeu (liste ci-dessous), puis moddé et serveur. | Minecraft |

**R2 : lecteur d’inventaire complet** (`runtime/screen_inventory.py`, `ScreenGoalEnv.read_player`). Séquence bornée, une entrée à la fois, chacune précédée d’une lecture récente de la bonne fenêtre (premier plan, vue de jeu ou menu attendu, aucun effet en attente, arrêt d’urgence) et suivie d’une lecture **distincte** (postérieure à l’entrée) : (1) départ en vue de jeu, sinon refus `not_in_world` sans aucune entrée ; (2) une impulsion du raccourci effectif `key.inventory` du profil (jamais une touche codée en dur), puis preuve du menu `inventory` ; non prouvé : `inventory_not_opened`, aucun renvoi ni Échap ; (3) lecture complète curseur garé : 36 cases du joueur (index du menu 37 à 45 vers 0 à 8, 10 à 36 vers 9 à 35) et main secondaire ; case non identifiée ou masquée : `False`, jamais devinée ; (4) Échap (`plan_close`) puis preuve du retour en vue de jeu. Si le menu a été ouvert et que la lecture échoue, il est refermé (une seule touche) et le résultat est `inventory_unreadable` ; si la fermeture n’est pas prouvée, `inventory_left_open` (le menu peut être resté ouvert ; un but qui démarre le referme comme `LEFTOVER_MENUS`). L’arrêt d’urgence lève `Stopped` sans entrée de plus et suspend l’entretien. `"hotbar"` : lecture neuve **sans entrée** de la barre en vue de jeu par `minecraftia.hotbar` (lot `monde-barre-rapide`, fusionné) ; une case dont l’objet ou la quantité n’est pas lu vaut `False` ; cases 9 à 35 et main secondaire non lues ; vue de jeu ou barre illisible : `hotbar_unavailable` (le but passe à la lecture complète). En vue de jeu, le fond translucide laisse beaucoup d’icônes non identifiées : le chemin « barre » ne servira souvent qu’après qualification. Niveau de preuve : simulation seulement. **À qualifier en jeu** : latence de l’ouverture et de la fermeture (délais de preuve), lecture des 36 cases et de la main secondaire sur vanilla puis moddé, comportement sur serveur (menu du joueur sans pause), raccourci `key.inventory` remappé (AZERTY et autres).

**R1 : état livré** (`collect_drops.py`, `collect_run.py`). `CollectRun` hérite de `GoalRun` (pas, budgets, `abort`, suivi) ; phases `start`, `read_before`, `approach`, `wait`, `read_after`. `route.next_move` accepte un critère d’arrivée facultatif (`arrive`, rétrocompatible) : la boîte de ramassage. Lectures d’après : `pickup_delay`, puis tranches de 0,5 s jusqu’à `pickup_timeout`, 6 au plus ; un gain incomplet par la barre déclenche une lecture complète. La prédiction du rangement exige une lecture d’avant complète et la main secondaire lue ; sinon, lecture complète après. Un gain nul avec des cases non lues reste `drops_missing` (cause `unread_cells`). Sans lecteur d’inventaire : `blocked` / `inventory_reader_unavailable`, aucune entrée. Les réglages de la clé `collect_drops` passent par `mc.py` (`json`/`mcp --screen`) ; `goals.run_goal` accepte aussi ce but. `max_drop_age` est validé mais inutilisé tant que `break_block` ne donne pas d’âge.

## Mesures en jeu à faire (R3, sur `main`, accord du joueur)

Vanilla 1.20.6 solo, monde de qualification restauré :

1. Délai réel entre la casse d’un bloc et le ramassage possible (debout sur la case) ; idem objet jeté.
2. Dispersion : position d’arrêt des objets d’un bloc cassé à hauteur des pieds, de la tête, sous les pieds (trou), contre un mur.
3. Portée effective de ramassage horizontale et verticale (approche pas à pas).
4. Ramassage pendant la marche surveillée (tronçon qui traverse la case sans s’arrêter).
5. Rangement : barre vide, barre pleine avec pile partielle dans l’inventaire, main secondaire occupée par le même objet.
6. Durée de l’ouverture, de la lecture et de la fermeture du menu du joueur ; lecture de la barre en vue de jeu juste après un ramassage (animation de la case qui grossit).
7. Inventaire plein : objet resté au sol, aucun gain.
8. Objet dans l’eau ou tombé dans un trou de deux blocs : `drops_missing` sans boucle.
9. Variantes : Forge 1.20.1 (objets de mod), serveur (latence, autre joueur qui ramasse).

## Risques

- Un objet ramassé pendant la marche par une autre source (objet voisin) peut fausser un gain sans `item` : d’où `item_uncertain`.
- La barre rapide anime la case qui reçoit un objet (la pile « saute ») : la lecture d’après peut être refusée un instant ; l’attente bornée la reprend.
- Sur serveur, un autre joueur peut ramasser l’objet : jamais distingué d’une disparition, cause listée.
- Sans lecture complète récente, une pile partielle cachée dans l’inventaire peut recevoir l’objet : la règle R3 exige alors la lecture complète.

## Questions pour le joueur

Toutes closes le 2026-12-18 :

- **QR1** : le ramassage reste un **but de sous-mission** (R1), **et** le cassage peut l'enchaîner par le paramètre `collect` de `break_block` (étape distincte, vérifiée à part).
- **QR2** : ouverture du menu du joueur (`key.inventory`) pour la preuve : **seulement à la fin des opérations de collecte**, jamais à chaque bloc (R11).
- **QR3** : clé de configuration facultative `collect_drops` et valeurs par défaut : **validées**.
- **QR4** : gain partiel : **`succeeded` avec le manque** (R12).
