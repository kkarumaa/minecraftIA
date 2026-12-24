# Récolter une série de blocs (`harvest`) : conception

Chantier « Casser, outils et récolte », lot B. Suivi : [etat.md](pilotage/etat.md). S'appuie sur [casser un bloc](monde-casser.md), [ramasser](monde-ramasser.md) et [la barre rapide](monde-barre-rapide.md).

**Statut : livré et joué en jeu (1.20.6 vanilla, solo, monde plat, [10.102](execution-ecran.md#10102-procédure-à-jouer-sur-main--outils-blocs-de-début-de-partie-et-récolte-dun-arbre)).** Arbres de génération naturelle non essayés. Les constantes non mesurées sont marquées « à qualifier » ; les mesures à faire en jeu sont listées en [fin de document](#mesures-à-faire-en-jeu).

## Objectif

Récolter **un tronc d'arbre** puis, plus généralement, **plusieurs blocs voisins du même identifiant** par une **séquence bornée de cassages vérifiés un par un**, sans autre déplacement que celui du ramassage final, et prouver le gain de toute la série par **une seule** lecture d'inventaire.

## Interface du but

Entrée (`criteria.goal` de `delegate`, ajout additif au protocole v1, comme `collect_drops`) :

```json
{"kind": "harvest", "at": [10, 64, -3], "block": "minecraft:oak_log", "shape": "column",
 "max_blocks": 8, "collect": true, "tool": true}
```

| Clé | Valeur |
| --- | --- |
| `at` | premier bloc (entiers), centre dans la zone de la session |
| `block` | identifiant attendu de **chaque** bloc de la série (`minecraft:` ajouté si absent) |
| `shape` | `column` (défaut) : `at`, puis le bloc au-dessus, tant que c'est le même identifiant ; `connected` : voisins à 6 faces du même identifiant, du plus proche de l'œil au plus loin (à égalité, le plus bas, puis l'ordre de découverte) ; `tree` : [arbre de forme quelconque](#arbres-de-forme-quelconque-shape--tree) |
| `max_blocks` | 1 à **32** (borne dure), défaut 8 ; en `tree`, 1 à 160, défaut 64 |
| `collect` | défaut vrai : ramassage final et preuve unique par l'inventaire |
| `tool` | défaut vrai : `hold_item {for_block}` avant le premier cassage et après un outil cassé |

Analyse : `minecraftia.harvest.parse_harvest_goal` (via `goals.parse_goal`) ; clé inconnue ou champ invalide : `invalid_goal`, sans ligne ni entrée. Sans la clé de session `breaking`, `delegate` refuse aussitôt (`breaking_not_permitted`, sans ligne ni entrée) ; `run_goal` rend `blocked` / `breaking_not_permitted` sans entrée. Un `block` non permis par `breaking` (liste, tags, `deny`) ou un `at` hors de la permission : `blocked` / `not_permitted` (code de `block_break.permits` dans `evidence.code`), sans entrée.

Réponse immédiate de `delegate` : la même que pour les autres buts (`in_progress`, `deadline_seconds`, `next_poll_seconds`, `actions_bound`, `cook_seconds` à 0), calculée par `harvest_run.announce_harvest` sans lecture du jeu.

## Décisions (H1–H10)

| # | Décision |
| --- | --- |
| H1 | **But de sous-mission** (`HarvestRun`, sous-classe de `GoalRun`) : un pas borné par `advance()` (une capacité, une lecture), suivi asynchrone, budgets, `abort`, `progress` comme les autres buts. Chaque entrée passe par `env.propose` (`Engine.propose(..., internal=True)`, ou `ManagedSession.goal_performer` : requête durable `<sous-mission>#<n>`) : même circuit de validation que la manageuse et l'agent local. Le code décide tout ce qui est déterministe (ordre, sûreté, portée, bornes, apprentissage) ; aucun jugement n'est délégué au modèle local dans ce lot. |
| H2 | **Un candidat se découvre en le visant puis en le cassant.** `target` (étendue, H3) puis `break_block {target, block, collect}` ; `break_block` exige l'identifiant attendu et refuse **sans entrée** si F3 lit autre chose (`block_mismatch` -> candidat clos `not_same_block`). Une visée ou un cassage refusés sans entrée **closent le candidat**, pas le but. Jamais de second appui sur un même bloc dans une même action ; un bloc prouvé intact (`failed`) est clos `not_broken` et n'est pas réessayé dans la série. |
| H3 | **Visée d'un bloc cassable** : la capacité `target` (catalogue v1) est étendue **par ajout**. Avec la clé `breaking`, un bloc **non déclaré**, permis par la partie spatiale des permissions (zone, `area` ou `radius`, jamais une station : `harvest.place_permitted`) et dont la face visée est à au plus la portée du cassage de l'œil (`break_limits.reach`, 4,5 par défaut ; `harvest.block_reach`, avec 0,1 bloc de réserve), devient visable (`Action.kind` = `breakable`). Le **type n'est pas vérifié** à la visée (`break_block` vérifie l'identifiant ensuite) : la preuve est le bloc visé relu par F3 aux bonnes coordonnées, position inchangée. Refus sans entrée : `not_permitted : …`, `out_of_reach : …`. Pour ce cas seulement, le motif stable du refus de visée est placé en tête du message (`target_obstructed : …`). Sans clé `breaking` : comportement strictement inchangé (stations, lit, catalogue). |
| H4 | **Contrôles sans entrée avant chaque sonde** (`harvest.screen_candidate`) : case connue vide sur la carte (`known_empty`) ou bloc connu d'un autre identifiant (`not_same_block`, source `terrain`) ; sûreté (H5) ; permission (`not_permitted`, code de `permits`) ; portée (`out_of_reach`). En colonne, un candidat clos termine la série. **Après une visée refusée** (ajout du 2026-12-18, essai 10.102) : regard sur le centre du candidat et aucun bloc visé, ou bloc touché **derrière** le candidat (le rayon entre d'abord dans sa case) : la case est traversée, close `seen_empty` (ni bloc restant, ni nouveau candidat). Bloc touché **devant** : `obstructed` ; en `connected`, si ce bloc gênant est voisin d'une face du candidat et jamais candidat, il devient candidat (mêmes contrôles, identifiant vérifié par `break_block` avant tout appui) et le candidat masqué attend : il revient dans la frontière si le bloc gênant est cassé, sinon il est clos `obstructed` (`HarvestPlan.defer`). |
| H5 | **Sûreté** (`harvest.unsafe`) : jamais un bloc qui porte le joueur (`unsafe_support` : sous la boîte de 0,6 bloc, appui partiel et demi-dalle compris), jamais un bloc de ses colonnes à hauteur du corps ou au-dessus (`unsafe_overhead` : sable ou gravier qui tomberait sur la tête). Arrêt surveillé : `env.check_stop` (F8, fichier d'arrêt) avant chaque visée, prise d'outil et cassage ; la perte du focus arrête comme ailleurs (`focus_lost`). Exception : le pilier de `tree` (« Grands arbres »). |
| H6 | **Outil** (`tool` vrai) : `hold_item {for_block}` avant le premier cassage, puis après un cassage dont le champ `break` signale `tool_broken` (champ additif d'un autre lot, lu par `.get`, sans en dépendre) ; au plus `MAX_HOLDS` = 4 prises par série. Un refus de `hold_item` (aucun outil adapté) **n'arrête pas** le but : on casse avec l'objet tenu si `break_block` l'accepte (`no_drop`, `drop_unknown`, `held_item_unknown` restent les refus du moteur). |
| H7 | **Refus qui valent pour toute la série** (même bloc, même objet tenu : `drop_unknown` (plus émis depuis la fluidité du cassage), `no_drop` (données du jeu seulement), `held_item_unknown`, `no_progress_known`, `reference_unavailable`, `not_qualified`…) : le candidat est clos et la série s'arrête (`series_ended` = le code), sans sonder les autres. Refus propres au candidat (`block_mismatch`, `target_mismatch`, `out_of_reach`, `outside_area`, `station_protected`, `reverted_known`, lecture du bloc visé perdue) : seul le candidat est clos. Effet incertain (`uncertain`) : arrêt `uncertain` / `effect_unverified`, jamais de renvoi. |
| H8 | **Référence d'inventaire de la série** : chaque `break_block` de la série (avec `collect` vrai) est proposé avec `collect: true` au niveau de l'action interne. `ScreenControl._break_reference` lit alors l'inventaire complet **avant le premier appui** s'il ne connaît pas de lecture valide, puis la conserve : les appuis suivants la trouvent valide et ne rouvrent pas le menu, et `_break` ne l'oublie pas (`collect`). Les capacités de la série (`target`, `hold_item`, `break_block`, puis `walk_segment`, `step_segment` du ramassage) sont `INVENTORY_NEUTRAL` : la référence survit à toute la série. Le pas interne d'un but ne passe pas par `ManagedSession.chain_collect` : **aucun ramassage asynchrone** n'est enchaîné par cassage. Aucune modification de `_break` ni de `_break_reference` n'a été nécessaire. |
| H9 | **Ramassage final** (`collect` vrai, au moins un bloc cassé) : le but `collect_drops` est réutilisé tel quel (`CollectRun`, `final` vrai, aucun objet imposé, recherche bornée comprise) au **bloc cassé le plus bas** (où tombent les objets d'un tronc), pas à pas dans la même sous-mission. Il compare l'inventaire de fin à la référence d'avant le premier appui : le gain de toute la série, objets ramassés pendant les appuis compris. **Autres colonnes de chute** (essai 10.102, 2026-12-18 : un tas étalé laissait au sol les objets des autres colonnes) : avant ce ramassage final, un `collect_drops` **non final** (`final` faux : approche, attente, indice par la barre rapide, aucun menu, aucune preuve) est fait au bloc cassé le plus bas de chaque autre colonne (x, z) de la série, en tournée du plus proche en plus proche depuis le joueur, au plus `MAX_DROP_COLUMNS - 1` (3) ; les colonnes au-delà sont rendues (`drop_columns.skipped`). La tournée s'écourte quand l'indice de la barre compte déjà au moins un objet par bloc cassé (seulement si chaque cassage prouvé annonçait un objet, `drop` `expected`) : c'est un indice, la preuve reste la lecture finale. Une colonne non atteinte (refus, trop loin) n'arrête pas la série ; `uncertain`, `stopped` et `focus_lost` l'arrêtent. Un tronc (une seule colonne) n'ajoute aucune visite. Le délai annoncé d'une série `connected` compte ces visites. |
| H10 | **Apprentissage de l'objet obtenu** (`harvest.series_learning`) : le ramassage final appelle `learn_drop` sur un environnement de série qui le retient ; la série décide. Un seul bloc cassé : la règle du ramassage seul (gain prouvé, ou « rien » jugé sans ambiguïté). Plusieurs blocs : **jamais « rien »** ; un gain seulement si tous les blocs cassés partagent la même clé (version, bloc, objet tenu : `ScreenGoalEnv.break_key`, d'après `ScreenControl.break_contexts`) **et** si chaque quantité se divise exactement par leur nombre ; le gain par bloc est appris au bloc le plus bas. Sinon rien n'est appris ; le motif est toujours rendu (`evidence.learning` : `divided`, `single`, `keys_differ`, `keys_unknown`, `gain_not_divisible`, `series_nothing`, `no_proof`…). |

## Compte rendu (`GoalReport`)

- `succeeded` / `harvested` : au moins un bloc cassé et, avec `collect`, un gain prouvé (`produced`, `evidence.collect_reason` : `drops_collected` ou `drops_partial`).
- `blocked` / `nothing_broken` (`evidence.first_refusal`), `breaking_not_permitted`, `not_permitted`, `inventory_reader_unavailable`, `stopped`, `focus_lost`, `unexpected_screen`, `actions_budget_exhausted`… ; avec `collect`, un ramassage sans gain rend son motif (`drops_missing`, `inventory_full`, `path_blocked`…).
- `uncertain` / `effect_unverified` (visée, prise d'outil ou cassage non prouvés ; champ `break` joint) ou `inventory_unproven` (preuve finale illisible).

`evidence` : `broken` (positions, dans l'ordre), `broken_count`, `closed` (`[{block, reason, …}]` : `not_same_block`, `out_of_reach`, `obstructed` avec `by` = le bloc qui gêne, `unsafe_support`, `unsafe_overhead`, `not_permitted` avec `code`, `known_empty`, `seen_empty` (avec `by` : le bloc touché derrière, ou `null`), `not_broken`, `aim_refused`, `target_lost`, ou le code d'un refus qui vaut pour la série), `remaining` (blocs connus non cassés : candidats jamais sondés et candidats clos sans vérification de leur type), `probes` / `max_probes`, `series_ended` (`max_blocks`, `probes_exhausted`, `no_candidate`, ou le motif qui a clos la colonne), `tool` (`holds`, `tool_broken`), `breaks` (résumé des champs `break`), `drop_columns` (`visited` : `[{column, status, reason, hint_gain?}]`, `skipped` : colonnes au-delà de la borne ou écartées par l'indice), `collect` (compte rendu du ramassage final), `learning`, et les pas comme les autres buts.

## Bornes et délai annoncé

- `max_blocks` cassages (32 au plus), `3 × max_blocks` sondes (visées tentées ; un candidat clos sans entrée ne compte pas), `MAX_HOLDS` = 4 prises d'outil.
- **Chevauchement** (solo prouvé) : le candidat suivant est choisi avant l'appui. Dès que deux lectures réduites au moins, sur 0,08 s après le relâchement, montrent la case cassée sans mouvement, la caméra tourne vers lui ; la lecture complète qui suit prouve la vue, la main et la visée. Seule la caméra est anticipée : aucun appui ne part avant cette lecture. Sinon : stabilisation et lecture complète avant de tourner. La rotation part de la dernière lecture réduite, sans lecture complète. En jeu, avant cette dernière économie : 19,64 à 19,99 s pour 6 bûches.
- `announce_harvest` : `actions_bound` = 2 × sondes + prises d'outil + borne du ramassage (`announce_collect`) ; délai = marge + `ACTION_SECONDS` (6 s) par visée et prise d'outil + `BREAK_SECONDS` (12 s, **à qualifier** : délai prudent de 6 s, référence, stabilisation) par cassage + délai du ramassage. `max_actions` du but = au moins cette borne ; `max_seconds` = `goal_budget(délai)`.

## Arbres de forme quelconque (`shape` : `tree`)

`column` reste la voie rapide d'un tronc droit. `tree` (`tree_run.TreeRun`, ajout additif ; en jeu : troncs droits et 2 × 2 sous feuilles, le reste en simulation) coupe acacias, branches, troncs 2 × 2 et cimes sous les feuilles, sans coder aucune espèce :

- **Voisins** : côtés, arêtes et coins au même niveau et au-dessus, plus le bloc juste en dessous. `max_blocks` : 64 par défaut, 160 au plus.
- **Feuilles et lianes** (tag `minecraft:leaves`, sinon suffixe `_leaves` ; `minecraft:vine`) : cassées seulement si elles cachent un candidat, s'il ne reste aucun candidat dégagé **et** si `breaking.blocks` les permet (par exemple `#minecraft:leaves`). Tout autre obstacle reste intact. Après 12 obstacles cassés de suite sans nouvelle bûche (`STERILE_CUTS`, à qualifier), la série s'arrête (`no_more_seen`). Ces cassages usent l'outil tenu ; rien n'est appris sur l'objet obtenu (`obstacles_cut`).
- **Carte** : chaque visée donne l'identifiant du bloc touché (lecture réduite, sans entrée). Un candidat derrière un bloc plein connu n'est pas visé pour rien.
- **Déplacement** : s'il ne reste que des candidats hors de portée, cachés ou non sûrs d'ici, marche vers la place au sol, à la hauteur connue du sol, qui en rend le plus visables ; 12 places au plus, jamais deux fois la même.
- **Ramassage** : colonnes de chute ramenées au niveau du sol, une visite par groupe de colonnes voisines, 9 au plus.
- **Bûches manquantes** (toutes les formes) : quand le bloc se rend lui-même et qu'il en manque, le dernier ramassage cherche dans les 8 colonnes voisines (même recherche bornée que pour un gain nul). S'il en manque encore : `succeeded` avec `evidence.missing_count`.
- **Cases vides** : un regard prouvé sans bloc visé marque vides toutes les cases traversées (20 blocs) ; la visée suivante est celle qui renseigne le plus de cases.
- **Balayage** (`scan_area` avec `targets`, interne) : quand aucune bûche connue n'est à couper d'ici, jusqu'à 16 cases inconnues sont regardées à la suite, une rotation et une lecture réduite par case, sans clic. Une lecture complète suit la fin. Un regard non prouvé ou un joueur déplacé arrête le balayage ; sans cette capacité, les cases sont visées une par une comme avant.
- **Distance des feuilles** : F3 affiche sur une feuille le nombre de pas jusqu'à la bûche la plus proche (7 : aucune). Les cases où aucune bûche ne peut se cacher sont closes (`no_log_near`), et une feuille n'est coupée que si sa distance annonce une bûche inconnue. Valeur absente ou illisible : feuille coupée comme avant.
- **Preuve du ramassage** : si la barre rapide montre déjà tout le compte attendu, elle conclut sans ouvrir l'inventaire (`tree` seulement). Les autres objets gagnés ne sont alors pas comptés.
- **Bûches trop hautes** : un pilier (section suivante) si la session permet de poser ce type de bûche, sinon elles restent en place (`evidence.tree.too_high`). `evidence.tree` rend aussi `obstacles_cut`, `stands`, `logs_left`, `pillars` et `pillar_left`.

Simulation par lancer de rayon (bûches restantes / visées / feuilles cassées) : chêne droit 0 / 50 / 19, bouleau 0 / 40 / 11, chêne noir 2 × 2 de 6 de haut 0 / 70 / 0, acacia 0 / 65 / 4, cerisier 0 / 81 / 11, sapin 2 × 2 de 11 de haut, sans pilier, 20 / 70 / 0. Plus lent que `column` (mesures ci-dessous).

### Grands arbres : le pilier

Accord du joueur du 2026-12-19, **qualifié en 1.20.6 vanilla, solo** (plat, piliers de 4 et 8 blocs). Le joueur monte sur les bûches qu'il vient de couper, puis redescend en les recassant : aucun bloc à prévoir, rien ne reste en place.

- **Conditions** : `placing.blocks` contient la bûche récoltée, `breaking` est présent, et une bûche trop haute est lue (au plus 8 regards de vérification par série sans nouvelle bûche). Sinon, pas de pilier.
- **Place** : de préférence celle du tronc coupé. Rien n'y gêne la montée et les bûches coupées au-dessus tombent sur le joueur, qui les repose.
- **Monter** (`pillar_up`, interne) : regard à 88° vers le bas, « sauter » et « utiliser » tenus ensemble, saut relâché dès le décollage. Le jeu réessaie la pose tous les 4 ticks et les pieds restent au moins 5 ticks assez haut : un bloc est posé, jamais deux. Preuve par lecture distincte : pieds un bloc plus haut, même colonne, bloc attendu sous eux. Retour au départ sans bloc : `place_absent`, rien en attente, un seul nouvel essai.
- **Monter encore avant de couper** : tant qu'une bûche connue est plus haut dans la colonne et que la case à franchir est vide ; l'outil n'est repris qu'une fois.
- **Fond illisible** : si une ligne de F3 se perd dans un décor clair vers le bas, le pas tourne de 90° puis 180° avant de renoncer.
- **Couper** : bûches et feuilles au-dessus de la tête comprises (`unsafe_overhead` levé pendant le pilier, à partir de la case au-dessus de la tête).
- **Descendre** (`pillar_down`, interne) : casse le bloc sous les pieds et prouve la chute d'un bloc. **Seule exception à `unsafe_support`**, limitée aux blocs que `pillar_up` a posés et prouvés dans cette session (`ScreenControl.pillar`) et dont l'identifiant est relu ; tout autre bloc est refusé (`not_own_pillar`).
- **Bornes** : 48 blocs de haut, 6 piliers par arbre, zone de la session. `max_blocks` atteint, plafond ou plus de bûches : le joueur redescend d'abord.
- **Arrêt, perte de focus ou effet incertain** : tout est relâché et le but s'arrête en haut ; les blocs restants sont dans `evidence.tree.pillar_left`. `reconcile` relit le pas interrompu.

Simulation (bûches / hauteur du pilier) : tronc de 10 (10 / 3), sapin de 12 sous feuilles (12 / 5), jungle de 18 avec branches (22 / 11), sapin 2 × 2 de 20 (80 / 14), tous coupés en entier et pilier retiré.

Mesures en jeu du 2026-12-19 (1.20.6 vanilla, solo, monde plat de qualification, ramassage compris) :

| Arbre construit | Forme | Outil | Durée | Coupées / ramassées | Pilier |
| --- | --- | --- | --- | --- | --- |
| Tronc de 6 | `column` | bois | 19,01 s, 19,06 s, 19,04 s | 6/6, 6/6, 6/5 | aucun |
| Tronc de 10, avant corrections | `tree` | bois | 102,5 s | 10 / 9 | 4, retiré |
| Tronc de 10, après corrections | `tree` | bois | 79,8 s | 10 / 10 | 4, retiré |
| 2 × 2 de 12 sous feuilles | `tree` | fer | 204,2 s | 48 / 48 | 8, retiré |

Essais en jeu du 2026-12-19 (1.20.6 vanilla, solo, monde plat de qualification) :

| Arbre | Outil | Durée | Résultat |
| --- | --- | --- | --- |
| 2 × 2 de 48 bûches sous feuilles | hache en fer | 81,8 s (204,2 s avant) | 48 ramassées, pilier retiré |
| Tronc de 10 | hache en fer | 26,1 s | 10 ramassées, pilier retiré |
| Tronc de 10 | hache en fer | 56,1 s | 10 ramassées mais 5 comptées : 26 s de recherche inutile |
| Tronc de 10, lecture adoptée corrigée | hache en pierre | 32,0 s | 10 ramassées, dont une cherchée (3,7 s) |
| 2 × 2, lecture adoptée corrigée | hache en fer | arrêt à 15 s | ligne du bloc visé illisible environ 2 s : `effect_unverified` |
| 2 × 2, avant les corrections du soleil et de l'attente | hache en fer | 82,7 s | 48 ramassées, 3 marches de recherche |
| Tronc de 10, même version | hache en pierre | 40,6 s | 10 ramassées, 4 marches de recherche (11 s) |
| 2 × 2, version corrigée | hache en fer | 72,6 s et 89,8 s | 48 ramassées ; 1 et 6 marches de recherche (2,7 s et 18,9 s) |
| Tronc de 10, version corrigée | hache en pierre | 29,7 s, 29,3 s, 28,3 s et 28,5 s | 10 ramassées, aucune recherche |

Corrections de la dernière version, rejouées en jeu : la dernière colonne de l'écran, que le fond de F3 ne couvre pas, est ignorée (le halo du soleil y a la couleur du texte et rendait la ligne du bloc visé illisible : c'était la cause du masquage) ; l'attente avant de lire la barre compte le temps réel depuis la dernière chute ; l'arrivée d'une marche n'est plus lue deux fois ; un bloc visé lointain que l'arrondi des angles place à côté du rayon prouve quand même que les 8 premiers blocs sont vides (`TerrainMap.near_ray`, balayages seulement).

**Objectifs non atteints** : 68 s pour le 2 × 2 (72,6 s au mieux) et 27 s pour le tronc (28,3 s au mieux, hache en pierre). Le cassage du 2 × 2 prend 45 s à lui seul. La durée varie surtout avec les bûches qui roulent : chaque marche de recherche coûte 2 à 4 s. Un balayage du sol avant la deuxième marche, pour marcher debout, a été essayé trois fois (75,5 s, 87,4 s et 35,6 s) puis retiré : il coûtait 1,5 à 2,8 s et seules 3 marches sur 7 se faisaient ensuite debout.

**Regard « Attaquer » tenu** (accord du joueur et essais en jeu, 2026-12-19) : le jeu n'entame aucun bloc pendant les 5 ticks qui suivent un cassage, et ne les compte que touche tenue (règle citée de mémoire, à qualifier). Le mouvement vers la bûche suivante est donc émis avant le relâchement (`ScreenControl._held_turn`, `ScreenInputs.move_held`), si toutes ces conditions sont réunies : récolte `tree`, solo prouvé, cassage prouvé par lectures réduites, case suivante inscrite sur la carte comme une bûche du même identifiant, mouvement estimé fini 0,2 s au plus après le cassage vu (`HELD_TURN`). Sinon le regard part après le relâchement, comme avant. Le maintien s'arrête aussitôt le mouvement fini, la rotation est prouvée et corrigée touche relâchée, et l'appui suivant repasse par tous les contrôles. Focus, F8 et fenêtre sont gardés avant chaque sous-pas. Un refus est journalisé (`held_turn_skipped`).

| Essai en jeu (1.20.6 vanilla, solo) | Durée | Regards tenus | Recherche de bûches roulées |
| --- | --- | --- | --- |
| 2 × 2, hache en fer | 74,3 s | 11 | 2 marches, 4,8 s |
| 2 × 2, délai compté depuis l'image du cassage | 76,9 s | 15 | 3 marches, 8,4 s |
| Tronc de 10, hache en pierre | 28,2 s, 33,3 s, 28,4 s | 0 | 2 marches (5,2 s) dans le deuxième essai |

Chaque regard tenu gagne 0,06 s (0,84 s entre deux bûches au lieu de 0,91 s), soit moins de 1 s sur le 2 × 2 et rien sur le tronc. Au second essai du 2 × 2, les 31 regards non tenus visaient une bûche **jamais lue** (case au-dessus d'une bûche coupée, seulement probable) : l'accord du joueur ne les couvre pas. Les tenir aussi gagnerait environ 2 s de plus. Toutes les rotations tenues ont été prouvées, aucune n'a été interrompue, et toutes les bûches ont été coupées et ramassées. Sans les recherches de bûches roulées, le 2 × 2 prend encore 68,5 à 69,5 s : l'objectif de 68 s reste manqué.

Trois défauts corrigés avant cela : la lecture adoptée était refusée par le moteur à chaque pas (champs repris antérieurs à l'observation ; `ScreenObservation.carried_since`) ; le gain se compare à l'inventaire d'avant le premier cassage, même si un menu a été lu depuis ; une ligne de bloc visé masquée pendant une visée est relue sans entrée (`_observe_target`). Tous trois ont été rejoués en jeu ensuite.

Seconde accélération du 2026-12-19, essayée en partie (tableau ci-dessus) :

- **Entrée dans le tronc** : dès les deux bûches du bas coupées, si le pilier est permis, le joueur se place dans la colonne du tronc. Les bûches suivantes tombent sur lui et le pilier part de là, en une seule montée quand le sommet a été vu.
- **Lecture adoptée** (solo prouvé) : entre deux pas, la position, le regard et le bloc visé viennent d'une lecture réduite distincte, prise après l'entrée. La barre rapide et la santé datent alors de la dernière lecture complète, 2,5 s au plus (`COMPOSED_AGE`), refaite pendant chaque appui de plus de 0,45 s : une baisse de santé ou un outil cassé peut être vu un pas plus tard. Pendant cette lecture (environ 0,2 s), le focus et l'arrêt d'urgence ne sont pas relus.
- **Preuve avant le relâchement** : après un long appui, les lectures qui prouvent le cassage sont faites bouton tenu (0,08 s ; 0,15 s pendant la descente du pilier). Le jeu attend 5 ticks avant d'entamer un autre bloc (règle du jeu citée de mémoire, à qualifier).
- **Balayage** : chaque regard est choisi pour renseigner le plus de cases par seconde (`foliage.LookPlan`).
- **Ramassage d'un arbre** : la barre rapide est lue avant tout déplacement ; s'il manque des bûches, `loot.LootPlan` choisit les places où elles ont le plus de chances d'être tombées et arrête la recherche quand elle n'en vaut plus la peine. Le menu n'est ouvert qu'à la fin, s'il en manque encore.
- **Marche debout contre un mur** : admise pour toutes les marches quand un bloc plein connu suit l'arrivée (`choose_mode`).

Durées estimées (médianes ; coûts et dispersion des objets calés sur les essais du 2026-12-19) : 2 × 2 de 48 bûches, hache en fer, 65 s (objectif 68) ; tronc de 10, 36 s à la hache en bois (objectif 27), 27 s à la hache en pierre. Le modèle rend 185 s pour l'essai 2 × 2 mesuré à 203 s et 64 s pour le tronc mesuré à 79 s : le temps réel sera sans doute plus long. Plancher du tronc à la hache en bois : 13 cassages de 1,75 s, soit environ 23 s sans aucun autre geste.

Première accélération du 2026-12-19, **en simulation seulement** (durées estimées à partir des temps mesurés en jeu) : balayage groupé, distance des feuilles, portée jusqu'à la face, regard en sous-pas de 96 counts quand l'entrée brute de la souris est active, preuve par la barre rapide. Estimation : tronc de 10 environ 40 s, 2 × 2 de 12 environ 85 s. Objectif du joueur : diviser par trois (environ 27 s et 68 s), non atteint. Sur le tronc de 10 à la hache en bois, le seul temps de cassage imposé par le jeu (10 bûches et 3 blocs de pilier) est d'environ 22 s.

À qualifier : arbres naturels et terrain en pente (simulation seulement, ci-dessous), serveur (latence du saut et de la pose), recherche des bûches manquantes en `column`.

### Arbres naturels et pentes

**En simulation seulement (2026-12-19).** Formes de onze espèces écrites de mémoire d'après les générateurs du jeu (`tests/natural_trees.py`), donc à confronter au jeu. La carte du terrain part vide, sauf sous le joueur.

- **Places et piliers** (`relief.standing_place`) : cherchés à la hauteur connue du sol de chaque colonne, jusqu'à 3 blocs au-dessus ou au-dessous des pieds ; jamais sur une feuille ou une bûche. L'entrée dans le tronc accepte le même écart.
- **Regard vers le sol** (`relief.GroundLooks`) : quand un trajet est refusé, les cases inconnues autour du trajet sont balayées (`scan_area`, 24 cases au plus, 12 balayages par but), puis le trajet est retenté. Sur sol plat, aucun regard de plus.
- **Trajets courts** (`relief.close_by`) : jamais plus loin de la place qu'au départ, à 4 blocs près.
- **Ramassage** : un objet posé plus bas que les pieds n'est plus cru ramassé ; les marches vers une même place ne comptent que pour un déplacement de recherche (20 s au plus au total, inchangé).
- **Distance des feuilles** : une absence de bûche à plus d'un pas n'est conclue que si une feuille lue relie les deux cases. Avant, une case inconnue suffisait et de vraies branches étaient écartées.

| Simulation : 11 espèces, 12 arbres chacune | Bûches laissées | Coupées mais non ramassées |
| --- | --- | --- |
| Plat | 3 / 2996 | 11 |
| Pente douce (1 bloc tous les 2) | 2 / 2996 | 21 |
| Pente raide (1 bloc par bloc) | 2 / 2996 | 61 |
| Bosses et creux d'un bloc | 4 / 2996 | 71 |

518 arbres sur 528 coupés en entier ; aucun pilier laissé, aucun bloc porteur cassé. (Tableau avant le cerisier redessiné et les déplacements réduits, voir plus bas.) Coût estimé sur les arbres déjà mesurés : 0 à 0,7 s, jusqu'à 3,6 s pour un sapin de 12.

**Essais en jeu (2026-12-19, 1.20.6 vanilla, solo, arbres générés par `/place feature`, hache en fer)**. Bûches restantes et ramassées comptées par le jeu après chaque essai.

| Arbre | Sol | Durée | Coupées / ramassées | Laissées |
| --- | --- | --- | --- | --- |
| Chêne | plat | 12,9 s | 5 / 5 | 0 |
| Bouleau | plat | 24,3 s | 5 / 5 | 0 |
| Grand chêne | plat | 15,9 s | 4 / 4 | 0 |
| Sapin de 8 (avant correction) | plat | 41,2 s | 7 / 7 | **1** |
| Sapins de 6 et 7 (six, après correction) | plat | 14,3 à 18,2 s | 40 / 40 | 0 |
| Acacia | plat | 27,4 s | 8 / 8 | 0 |
| Chêne noir | plat | 72,9 s | 34 / 34 | 0 |
| Chêne | montant, travers | 20,9 s, 18,1 s | 6 / 6 chacun | 0 |
| Bouleau | montant | 20,6 s | 6 / 6 | 0 |
| Sapin | travers | 24,0 s | 6 / 6 | 0 |
| Jungle (après correction du ramassage, pilier de 2) | plat | 26,5 s | 9 / 9 | 0 |
| Cerisier (après correction du ramassage) | plat | 30,1 s | 10 / 10 | 0 |

Défauts trouvés :

- **Halo du soleil dans la première colonne de l'écran** (deux bouleaux arrêtés) : le fond de F3 ne la couvre pas et la ligne d'orientation devenait illisible. Colonne ignorée, comme la dernière.
- **Sommet d'un sapin de 8 laissé en place sans être signalé** : la case a été écartée par la distance d'une feuille. Cause probable, non prouvée : une feuille à distance 7 écartait tout à 4 pas, alors que le feuillage d'un sapin est troué entre ses étages. La case au-dessus d'une bûche coupée n'est plus écartée au-delà de 2 pas. Le cas d'un sapin de 8 n'est pas retombé depuis, et la simulation ne le reproduit pas.
- **Non corrigé** : un départ refusé une fois sur dix-neuf (`observation_unavailable`, main illisible, aucune entrée envoyée) ; il a suffi de rejouer.

**Temps perdu au ramassage** (12 s pour le bouleau sur plat, 23 s pour le sapin de 8, 26 s pour le chêne noir) : aucune bûche ne manquait. La barre rapide ne reconnaît un objet que si son dessin a été appris dans l'inventaire ouvert ; la première bûche d'une espèce y est donc illisible, et le moteur cherchait des bûches déjà ramassées. Désormais, quand une case vide au départ est occupée mais illisible, l'inventaire est ouvert **avant toute marche**, une seule fois par récolte : il tranche, et le dessin est appris pour la suite. S'il manque vraiment des bûches, la recherche part du compte exact. Simulation (528 arbres, espèce jamais vue) : déplacements après la dernière coupe de 7 396 à 2 246 (2 206 quand l'espèce est connue), autant de bûches ramassées. En jeu, sur `339859c` : le cerisier est arrivé au ramassage avec une case illisible ; un déplacement (2,1 s), puis l'inventaire ouvert (1,8 s), 10 bûches comptées, aucune recherche, soit 3,9 s. Les bûches de la jungle étaient déjà lisibles à la fin de la coupe : aucune attente, mais cet arbre n'éprouve pas la correction.

**Déplacements réduits (2026-12-20, en simulation seulement).** Le cerisier simulé a d'abord été redessiné d'après l'arbre joué : le tronc s'arrête à la branche, longue et tombante. Puis :

- **Ramassage** (`loot.LootPlan`) : le chemin parcouru pendant la coupe compte (`trail`), donc aucun retour où tout est déjà pris, ni au pied du tronc par principe ; un objet retenu par une feuille connue n'est pas cherché au sol.
- **Terrain inégal** (`relief.GroundLooks.around`) : le sol sous les chutes est balayé (2 balayages au plus) avant d'y marcher. Sur sol plat, rien de plus.
- **Choix de la place** (`tree_run._choose_stand`) : les bûches lues, puis la suite probable du bois, depuis une place d'où la carte ne montre pas d'obstacle ; après 2 places sans nouvelle bûche, plus de marche pour une case quelconque.
- **Bûches laissées** : une bûche écartée par la distance d'une feuille, puis lue, redevient visable (`HarvestPlan.reopen`) ; le bout d'une branche au-dessus d'une bûche coupée, resté caché, demande un pilier.

| Simulation | Avant | Après |
| --- | --- | --- |
| Déplacements, 528 arbres | 3 799 | 3 260 |
| dont après la dernière coupe | 2 260 | 1 714 |
| Distance, 528 arbres | 5 992 blocs | 5 326 blocs |
| Bûches ramassées / laissées debout, sur 12 092 | 11 807 / 16 | 11 832 / 15 |
| Balayages, 528 arbres | 4 769 | 4 878 |

Avant la dernière coupe, rien de gagné (1 539 puis 1 546 déplacements). Les bûches du cerisier joué, avec 40 feuillages au hasard : 2 déplacements dans 39 cas, avant comme après ; le dernier cas passe de 20 à 9, sans bûche laissée. L'essai en jeu en comptait 5 : la simulation ne reproduit pas ces 3 marches de plus, et rien ne prouve encore un gain sur cet arbre. `WORTH` à 0,25 retirerait encore environ un cinquième des déplacements de ramassage, pour 46 bûches de moins sur 7 332 : non retenu.

Limites connues : une bûche isolée derrière une feuille qui n'annonce aucune bûche (distance 7), ou une branche haute cachée par une feuille qu'une autre bûche explique, peut rester sans être signalée ; racines de palétuvier non gérées.

## Interfaces

- `src/minecraftia/harvest.py` (pur) : `HarvestGoal`, `parse_harvest_goal`, `HarvestPlan` (frontière, ordre, bilan), `neighbours`, `unsafe`, `player_columns`, `place_permitted`, `screen_candidate`, `series_learning`, `refusal_code`, `BLOCK_KIND`.
- `src/minecraftia/harvest_run.py` : `HarvestRun`, `announce_harvest`.
- `goals.parse_goal` / `goals.run_goal` : `kind` `harvest` ajouté. `sub_missions.delegate_goal` : branche `HarvestGoal` (réglages `collect_drops` de la session pour le ramassage final) ; `goal_performer` rend en plus le champ `break` du résultat quand il existe (ajout).
- `engine.py` : `plan_target_breakable` ; `plan_observed(..., reach=None)` (paramètre facultatif ajouté) ; `verify_observed` ne vérifie pas le type pour `kind` `breakable` ; `Engine.permits("target")` vrai aussi avec la clé `breaking` ; descriptions de `target` complétées (ajout de texte).
- `runtime/screen_control.py` : `_aim_block` seulement (copie de l'observation portant le type `breakable` pour `aim_at_block`, motif du refus en tête du message pour ce cas).
- `runtime/screen_goals.py` (`ScreenGoalEnv`) : champ `break` recopié dans `Outcome.data`, propriétés `breaking`, `block_tags`, `break_reach`, méthode `break_key`.
- Protocole : ajouts seulement (but `harvest`, code de refus `breaking_not_permitted` pour `delegate`). Configuration et mémoire : inchangées (le ramassage et l'apprentissage réutilisent `collect_drops` et `drop_outcomes`).
- Limite : le schéma MCP de `criteria.goal` (`mcp.py`, `GOAL`) n'énumère toujours que `craft` et `smelt` (comme pour `collect_drops`) ; hors du périmètre de ce lot.

## Mesures à faire en jeu

Sur `main`, vanilla 1.20.6 solo, monde de qualification restauré, avec l'accord du joueur (un arbre ou un tas de bûches à prévoir dans la copie de référence) :

1. Visée d'une bûche non déclarée : convergence et preuve par F3 ; tronc vu de près (tangage fort) ; feuille devant une bûche (`target_obstructed`, bloc gênant rendu).
2. Tronc de 5 à 6 bûches : portée réelle de la plus haute (`reach`), ordre et temps de la série ; durée réelle par cassage pour régler `BREAK_SECONDS`.
3. Ramassage pendant l'appui depuis une position proche du tronc : la référence prise avant le premier appui compte bien ces objets ; une seule ouverture du menu avant, une seule après.
4. Chute des objets d'un tronc cassé de bas en haut : où ils s'arrêtent par rapport au bloc le plus bas (portée de la recherche bornée du ramassage).
5. Outil : hache prise par `hold_item {for_block}`, usure, outil cassé pendant la série (champ `tool_broken` du lot parallèle), série continuée à main nue.
6. `connected` sur un tas de bûches : ordre des cassages, bloc d'appui et bloc au-dessus de la tête jamais visés.
7. Apprentissage : série de même clé (gain divisible) et série mixte (rien d'appris).
8. Variantes : Forge 1.20.1 (bûches de mod), serveur (latence, bloc rétabli : `reverted_known`).
