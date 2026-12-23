# Eau et bateaux : conception de la livraison A

**Statut : partiel, simulation seulement. A1 (carte des fluides, berges, réglage `water`) A2 (nage, entrée, sortie, courant) et A3 (plongée, air) écrites ; A4 à A7 à faire.** Rien de ce chantier n’a été essayé dans Minecraft : tous ses tests sont des simulations. Aucun trajet existant ne change : aucun but n’appelle encore la nage.

Point de départ : [déplacement](deplacement.md), décision QD7 (« l’eau est contournée comme un trou »). Elle reste la règle tant qu’une case n’est pas **reconnue** comme eau.

## Principes

1. **L’eau n’est crue que lue.** Le bloc visé de F3 traverse l’eau ; seule la ligne « Targeted Fluid » (`F3Reading.target_fluid`) la révèle. Une ligne absente ou illisible n’apprend rien.
2. **En cas de doute, l’état est inconnu**, et la case à viser est nommée.
3. **Même circuit que la marche** : capacités internes proposées au moteur, une action bornée, relâchement garanti, preuve sur une lecture distincte. La manageuse ne pilote pas les touches.
4. **La carte planifie, elle ne prouve pas** : chaque action en jeu reste surveillée.
5. **Rien ne persiste** : la carte des fluides vit le temps de la session, dans une dimension. Aucune table nouvelle, formats de mémoire inchangés.

## A1 : ce qui est livré

### Carte des fluides (`src/minecraftia/water_map.py`)

`FluidMap.record(lecture, date)` intègre une lecture complète de F3. États rendus par `state` :

| État | Preuve |
| --- | --- |
| `water`, `lava` | Identifiant lu pour la case (identifiants de `explore.FLUID_IDS`). |
| `dry` (non-fluide prouvé) | `minecraft:empty` lu pour la case, **ou** case traversée jusqu’à sa face du bas avant le point désigné par la ligne de fluide : un fluide occupe toujours le bas de sa case, le rayon l’aurait touché. |
| `unknown` | Tout le reste : jamais vue, douteuse, fluide de mod non reconnu. |

- **Dates** : première et dernière observation ; une observation plus ancienne est ignorée ; `recent(maintenant, âge)` rend inconnues les cases trop vieilles, sauf la lave.
- **Contradiction** : une nouvelle lecture remplace l’ancienne. Une simple déduction du rayon n’efface jamais un fluide lu : l’eau devient inconnue, la lave reste de la lave.
- **Trous et doutes** : `column_state` complète `TerrainMap.classify` ; une case vide non reconnue comme eau reste `hole`. `doubtful_cells` rend, dans l’ordre du trajet, les cases à viser avant de partir. Un fond immergé dont l’eau n’a pas été lue se classe encore `walkable` par le terrain : l’appelant doit viser les cases douteuses.

### Berges

`judge_bank` juge une colonne au contact d’une case d’eau et rend `usable`, `refused` ou `unknown` avec son motif.

- **Praticable** : eau vue dont le dessus est prouvé sans fluide, sol connu et identifié, corps et tête libres, passage libre au-dessus de l’eau, sol au plus un bloc au-dessus du haut de la case d’eau.
- **Refusée** : `not_surface`, `bank_too_high`, `no_ground`, `bank_submerged`, `bank_hazard`, `bank_blocked`, `exit_blocked`, `lava_near`.
- **Inconnue** : `surface_unproven`, `unknown_ground`, `exit_unproven`, `maybe_submerged`.
- Une berge praticable dont la case des pieds n’est pas prouvée sèche garde cette case dans `doubts` : à viser avant de l’utiliser.

`exit_search` n’autorise la recherche d’une sortie inconnue que si une berge **sans aucun doute** est reliée au départ par des cases d’eau de surface vues, sans lave au contact. Refus : `start_not_surface`, `lava_near`, `return_bank_unconfirmed`, `no_return_bank`.

### Réglage `water`

`{"water": {"max_dive_seconds": 8}}` : nombre de 1 à 10, 8 par défaut. Clé inconnue, booléen, autre type ou valeur hors bornes : configuration refusée avec le nom de la clé. Validée par `Config.load`, lue à part par `state.load_water`, hors de `asdict(config)`.

## A2 : ce qui est livré

Décisions pures dans `src/minecraftia/swim.py`, exécution dans `runtime/screen_swim.py`, déclaration et preuve dans `engine.py`. Les quatre capacités sont **internes** : absentes du catalogue de la manageuse.

| Capacité | Départ | Issue réussie |
| --- | --- | --- |
| `swim_segment {to: [x, z]}` | Dans une eau vue ; chaque case de la ligne est de l’eau de surface vue ; 12 blocs au plus | `arrived` : près du centre visé, tête hors de l’eau |
| `enter_water {to: [x, z]}` | Pieds posés, case d’eau contre un côté, au plus un bloc plus bas ; santé et air lus | `entered` : dans la case, tête hors de l’eau |
| `leave_water {seconds?}` | Dans une eau vue ; `seconds` : temps restant de la session | `landed` : posé à la hauteur de la berge, touches relâchées |
| `stay_afloat {seconds}` | Dans une eau vue | `afloat` : tête hors de l’eau à la fin du temps donné |

**Déroulement d’un tronçon.** Saut tenu jusqu’à la tête sortie, dérive mesurée sans touche de déplacement, regard tourné vers le cap compensé, nage, puis avance relâchée. Le saut reste tenu : la lecture de preuve, distincte, se fait tête hors de l’eau. Ni hauteur entière ni immobilité ne sont exigées.

**À chaque lecture** : lisibilité et âge, zone, santé, air, tête, avance, écart à la ligne, cap ; la garde de la fenêtre et de l’arrêt d’urgence précède chaque lecture. Santé et air viennent d’une bande du bas de l’écran ; non lus pendant 1 s, ils arrêtent la nage.

**Courant et obstacle.** L’écart à la ligne ou le cap perdu fait remesurer la dérive. Une avance insuffisante écarte la colonne devant le joueur et cherche un autre trajet par l’eau vue ; sinon le joueur rejoint l’eau de la berge connue la plus proche et la demande est rendue non réussie. Six tronçons au plus par trajet.

**Sortie.** Trois essais par berge, trois berges au plus : d’abord celles sans aucun doute et les cases d’entrée, au ras de l’eau ; celles un bloc plus hautes viennent toujours après (hauteur franchissable **à qualifier**). Ensuite `exit_failed`.

**Tête hors de l’eau aussi longtemps que la session le permet.** Le backend ne connaît pas l’échéance de la session : l’appelant la lui donne. `seconds` est le temps qui reste ; après les essais, tout ce qui en reste se passe tête hors de l’eau. `stay_afloat` renouvelle ce maintien, 600 s au plus par action. Il se découpe en maintiens d’au plus 30 s, chacun avec sa propre échéance de relâchement, et chaque lecture est surveillée : lecture perdue, zone, dégât ou tête restée sous l’eau y mettent fin avec leur motif. Sans `seconds`, `leave_water` tient 20 s, le temps pour l’appelant de renouveler. A4 devra passer le temps restant du but et enchaîner.

**Berge d’entrée.** La case où le joueur était posé, position lue juste avant d’entrer, est retenue pour la session (quatre au plus). Elle vaut berge de retour même en herbe, sauf si la carte la refuse depuis (bloc, danger, lave) ou si l’eau vue n’y mène plus.

**Compte rendu.** Le champ additif `swim` porte `status`, `reason`, `in_water` (`null` si une coupure pendant l’entrée empêche de le savoir), `head_out`, tronçons, essais, dérive et berge. Une issue connue mais non réussie est `failed` (`action_failed`), sans rien en attente. Après un arrêt d’urgence ou une perte de focus, l’issue est incertaine et se réconcilie par une simple relecture, sans aucune entrée.

**Réconciliation.** Seule la nouvelle lecture situe le joueur (`swim.locate`). `landed` exige un joueur immobile, à la hauteur des pieds et dans la colonne d’une berge confirmée ou d’une case d’entrée encore ouverte ; tout autre cas est `stopped`. `in_water` vaut `true` si l’eau est vue à sa position, `false` seulement sur une terre ferme prouvée (une telle berge, ou un bloc plein connu dont le dessus est prouvé sec), `null` sinon : une eau non vue n’est pas une absence d’eau. Avec `null`, rien ne reste en attente : `leave_water` et `stay_afloat` restent possibles si une eau vue est assez proche, et sont sinon refusées sans entrée (`not_in_water` : pas dans une eau **vue**, ce qui ne dit pas que le joueur est au sec). L’appelant doit alors rebalayer (`scan_area`), jamais conclure à la terre ferme.

**Moteur.** L’immobilité n’est plus exigée pour ces trois capacités seulement. La zone est transmise au backend, qui la surveille à chaque lecture.

### Gardes et tests

| Garde | Où | Test |
| --- | --- | --- |
| Case non vue, lave, bloc connu | `swim.line_refusal` | `test_swim` : `PathTests` ; `test_screen_swim` : `SegmentTests` |
| Lecture illisible ou vieille, zone, santé, air, tête sous l’eau | `swim.SafetyWatch.step` | `SafetyTests` ; `StopTests` |
| Avance, écart, cap, durée | `swim.SwimMonitor.step` | `SwimTests`, `DriftTests` |
| Dérive impossible à compenser | `swim.compensate` | `DriftTests` |
| Remontée bornée | `swim.RiseMonitor`, `ScreenSwimmer.float_up` | `RiseTests` ; `StopTests` (joueur coulé au moment de l’arrêt) |
| Joueur posé à la hauteur attendue | `swim.ExitMonitor.land`, `screen_swim.swim_proven` | `ExitTests` ; `EngineTests` |
| Après une coupure : sortie jamais supposée, eau non vue jamais prise pour la terre ferme | `swim.locate`, `screen_swim.swim_proven` | `LocateTests` ; `EngineTests` (`reconciled_exit` : berge connue, eau non vue, mauvaise hauteur, case d’entrée) |
| Trois essais, autre berge, `exit_failed` | `ScreenSwimmer.leave` | `LeaveTests` |
| Tête tenue hors de l’eau pendant tout le temps accordé, maintien borné et surveillé | `ScreenSwimmer._keep_afloat` | `LeaveTests` (120 s), `StayTests` |
| Case d’entrée encore ouverte | `swim.entry_open` | `BankTests`, `EnterTests` |
| Urgence, focus, exception : rien ne suit | `ScreenSwimmer._hold`, `_read` | `InterruptionTests` |
| Coupure entre deux maintiens jamais prise pour un refus sans entrée | `ScreenSwimmer._hold` | `InterruptionTests` |

`tests/water_sim.py` simule flottaison, coulée, courant, collisions, air et noyade sur horloge simulée. Ses constantes, écrites **de mémoire** d’après le jeu vanilla, sont toutes **à qualifier** : il éprouve les règles, il ne mesure rien. Un bateau s’y ajoute par un corps dont le cap diffère du regard.

## A3 : ce qui est livré

Partiel : simulation seulement. Décisions pures dans `src/minecraftia/dive.py` et `src/minecraftia/air_watch.py`, exécution dans `runtime/screen_dive.py` (`ScreenDiver`, qui réutilise la nage d’A2 sans en changer les gardes). `dive_to {to: [x, y, z]}` est **interne**, absente du catalogue. Issue réussie : `dived`, la case visée puis la tête hors de l’eau étant lues toutes les deux, dans la durée admise.

**Déroulement.** La plongée est verticale. Nage en surface jusqu’au-dessus de la case, tête prouvée sortie, dérive mesurée, `key.sneak` tenue jusqu’à la case, relâchement, puis `key.jump` jusqu’à la tête sortie. Le chemin de remontée est la colonne d’eau au-dessus de la case. Une case sous un surplomb est donc refusée, même si un détour existe.

**Refus avant toute entrée.** `unseen_water`, `target_at_surface`, `ascent_unknown`, `ascent_covered`, `hazard_on_path`, `dive_too_long`, `out_of_zone`, `not_in_water`, ligne de nage refusée, `sneak_toggled` ou `sneak_mode_unknown` (« S’accroupir » bascule, ou `toggleCrouch` n’est pas lu dans `options.txt`), `sneak_is_jump`. Un refus ne presse rien : un joueur déjà dans l’eau y coule lentement, à l’appelant d’enchaîner `stay_afloat`.

**Budget.** `dive.return_time` est le seul calcul du temps à garder pour ressortir la tête depuis une hauteur. `plan_dive` et `DiveMonitor` s’en servent tous deux. Il additionne :

| Terme | Calcul | Valeur |
| --- | --- | --- |
| Lecture avant la décision suivante | `max_age` | 0,25 s |
| Pire relâchement prévu de `key.sneak` | `release_seconds` | 0,5 s |
| Descente pendant cette lecture, puis inversion de l’élan | (`sink_speed` × `max_age` + `turn_depth`) / `rise_speed` | (0,5 + 1,1) / 2 = 0,8 s |
| Preuve de tête sortie | `max_age` + max(`HEAD_PROOF`, `max_age`) | 0,5 s |
| **Réserve** | somme | **2,05 s** |
| Remontée elle-même | hauteur / `rise_speed` | selon la profondeur |

La preuve n’est jamais comptée plus tôt que le `settle` imposé à la remontée. La réserve n’est pas un réglage : changer un terme la change partout. Un délai entre deux essais supérieur ou égal à `release_seconds` est refusé. De plus, la remontée estimée, inversion et preuve comprises, doit tenir dans sa propre borne (`rise_seconds`, 4 s).

Profondeur admise : **5 blocs** sous la surface avec 8 s (7,2 s prévues), **6 blocs** avec 10 s (8,2 s prévues ; la borne de 4 s de la remontée interdit le septième). Sous 3,2 s, aucune plongée n’est admise.

**Échéance.** Heure absolue, fixée à la dernière preuve de tête sortie avant la descente. La remontée part dès que `return_time` ne tient plus avant elle. Elle n’abrège **jamais** la remontée. Dépassée, l’issue n’est jamais `dived` et le motif est `dive_overrun`, que la tête soit ressortie ou non ; une interruption garde son propre motif. La garantie de durée vaut tant que les vitesses et délais réels ne sont pas pires que ceux supposés, tous à qualifier.

**Touche encore lue tenue.** Maj relâchée peut se lire encore tenue et faire refuser la remontée. Les essais continuent pendant 4 s, chacun avec la garde d’urgence et de focus. Ensuite l’issue est `interrupted`, motif `modifiers_held`, `in_water` à `true` : le joueur est encore sous l’eau et l’appelant doit relire puis enchaîner `stay_afloat`.

**Air.** L’immersion se compte depuis la dernière preuve de tête hors de l’eau. Au-delà de 2 s, un air lu 20 est inconnu. Sous l’eau, rien n’est toléré : une seule lecture sans position ou sans air fait remonter.

**Arrêts.** Tout arrêt ordinaire relâche `key.sneak`, puis remonte dans la borne d’A2. Une erreur imprévue pendant la descente aussi : tout est relâché, une remontée est tentée, l’issue reste incertaine. Arrêt d’urgence, focus perdu, envoi en échec : tout est relâché, rien ne suit, `in_water` le signale. Le compte rendu `swim` ajoute `dive_seconds` (durée réelle), `dive_overrun`, `descent_end` (motif de fin de la descente) et `deepest`.

### Gardes et tests d’A3

| Garde | Où | Test |
| --- | --- | --- |
| Case non vue, remontée inconnue ou couverte, lave, budget | `dive.plan_dive`, `dive.ascent_refusal` | `test_dive` : `PlanTests` ; `test_screen_dive` : `RefusalTests` |
| Colonnes que le corps touche, dérive pendant la plongée | `dive.ascent_refusal`, `dive.swept_refusal` | `AscentTests` ; `StartTests`, `RiseTests` |
| Durée atteinte, air ≤ 10, air inconnu, dégât, avance insuffisante, zone, lecture perdue | `dive.DiveMonitor.step` | `MonitorTests` ; `RiseTests` |
| Air lu 20 douteux, compteur d’immersion | `air_watch.AirWatch` | `test_air_watch` ; `RiseTests` (noyade, 20 affiché en continu) |
| Remontée non prouvée jamais réussie | `ScreenDiver.dive` | `RiseTests` |
| Urgence et focus : rien ne suit ; erreur : remontée | `ScreenDiver._descend` | `InterruptionTests` |
| Temps de retour commun au plan et à la surveillance, chaque terme compté | `dive.return_time`, `dive.climb_time` | `ReserveTests`, `PlanTests` |
| Durée totale tenue dans le pire cas prévu, à la profondeur maximale et au dernier moment | `plan_dive`, `DiveMonitor` | `DeadlineTests` |
| Échéance absolue ; dépassement jamais `dived`, remontée jamais abrégée | `ScreenDiver._judge_time` | `DeadlineTests`, `RiseTests` ; `MonitorTests` |
| Touche de descente encore lue tenue : essais bornés, urgence et focus gardés | `ScreenDiver._surface`, `ScreenInputs.wait_guarded` | `ReleaseTests`, `DiveTests` |
| Interne, réglage `water` appliqué, réconciliation sans entrée | `engine.py`, `screen_control.py` | `EngineTests` |

`tests/dive_sim.py` ajoute la descente au simulateur d’eau, avec une poussée elle aussi écrite de mémoire. La lecture de la clé `water` par `scripts/mc.py` n’a pas de test propre.

## B2 : lave, marge et réaction d’urgence

**Simulation seulement** : rien n’a été essayé dans Minecraft. Décisions pures dans `src/minecraftia/lava.py`, exécution dans `runtime/screen_fire.py`. Aucun but ni trajet n’appelle encore la réaction, et la marche n’applique pas encore la marge : ce raccordement est la tâche B3.

### Marge (LAV-01)

`lava.lava_refusal` est la seule règle, commune à la marche, à la nage et au bateau. `water_map.near_lava` l’applique : la nage et la plongée l’ont donc sans changement de leur code.

| Motif | Case refusée |
| --- | --- |
| `lava_near` | Lave connue dans la case ou une voisine, diagonales comprises (`LAVA_MARGIN` = 1). |
| `lava_doubt` | Fluide inconnu à deux cases au plus d’une lave connue (`DOUBT_MARGIN` = 2), ou case voisine d’une case douteuse qui touche la lave. |

Un bloc plein connu n’est pas douteux, à condition de fournir la carte du terrain. `near_lava` ne l’a pas : il refuse alors aussi un sol proche de la lave, et ne voit pas le doute d’une voisine **jamais vue**. B3 doit appeler `margin_refusal(terrain, fluides, cases)`, qui juge les deux.

### Réaction (LAV-03)

`escape_fire {}` est **interne**, absente du catalogue. Issue réussie : `extinguished`, le joueur étant relu dans une eau vue pendant 0,1 s, puis tête hors de l’eau.

1. **Preuve.** Le corps, à la position lue, touche une case où de la lave ou un bloc de feu a été lu. Le contact est retenu 15 s (lave) ou 8 s (feu), dans la même dimension, jusqu’à l’eau. Sinon : `not_burning`, sans entrée.
2. **Sortie** vers le sol sûr connu le plus proche, hors de la marge. Le trajet passe par la lave vue et par les bords connus, même dans la marge.
   **Dans la lave, sans sol sûr atteignable** : le sol connu le plus proche, même dans la marge. De là, un sol sûr, puis l’eau connue, au besoin par d’autres sols de la marge. Sinon la réaction s’arrête : `margin_ground`. Hors de la lave, un sol de la marge n’est jamais un but, et les trajets ordinaires gardent la marge stricte.
3. **Extinction** dans l’eau de surface connue la plus proche, hors de la marge. Respirer passe d’abord : la remontée bornée d’A2 part dès que le joueur est dans l’eau, et l’extinction se prouve pendant ce temps.

Chaque tronçon est borné, puis relu touches relâchées ; le trajet est recalculé depuis cette lecture. Douze tronçons au plus. Une colonne où l’avance manque est écartée pour la suite de la demande. La baisse de santé n’arrête pas la fuite.

| Issue connue, non réussie | Sens |
| --- | --- |
| `no_safe_ground` | Aucun sol sûr connu atteignable. Refus sans entrée si rien n’a été pressé. |
| `margin_ground` | Sorti de la lave sur un sol de la marge, sans sol sûr ni eau atteignables : état `burning`. |
| `no_known_water` | Aucune eau connue atteignable. Joueur sorti de la lave : état `burning`. |
| `path_refused`, `legs_spent` | Pas de ligne droite sûre, ou tronçons épuisés. |
| `unreadable`, `stale`, `out_of_zone`, `dead` | Arrêt : tout est relâché, aucune entrée ensuite. |
| `breathe_first` | Des bulles sont lues hors de toute eau vue : le joueur est sous une eau non vue, ou en sort. La réaction ne marche pas au fond. |
| `not_surfaced` | Remontée manquée dans l’eau vue. |

**Priorité.** Tant que le contact est prouvé ou retenu, le moteur refuse toute autre action en vue de jeu (`fire_first`). Arrêt d’urgence et focus perdu passent avant tout : relâchement immédiat, aucune entrée ensuite, réconciliation par simple relecture.

**Respiration.** `leave_water`, `stay_afloat` et `look_afloat` ne sont refusées par `fire_first` que si le joueur est lu dans la lave ou le feu et dans aucune eau vue. Un contact seulement retenu ne les retient jamais, même si `in_water` est inconnu. Elles passent aussi devant l’effet en attente d’`escape_fire` et devant ceux que la fuite a laissés.

**La session ne se fige pas :**

- `no_safe_ground`, `margin_ground`, `no_known_water`, `path_refused`, `legs_spent`, `out_of_zone`, raccourci ou réglages de souris inconnus : la réaction cède sa priorité **tant que les cartes n’ont rien appris**. L’appelant peut alors chercher un sol ou de l’eau.
- Un effet incertain d’une autre action ne retient pas la fuite : il attend de côté, puis redevient l’effet en attente. Si le contact était prouvé et que sa preuve ordinaire échoue, `reconcile` le clôt sur une lecture distincte : `failed`, `effect: "unknown"`, motif `left_by_fire`. Il faut relire la cible avant toute reprise.
- Exception : un effet d’inventaire (`transfer_exact`, `craft`, `smelt`, `collect`) n’est jamais clos ainsi, pour ne rien dupliquer. Il laisse passer la fuite et la respiration, pas le reste.

**Erreur imprévue.** Hors de l’eau vue, rien ne suit. Dans l’eau vue, la tête ressort par une remontée bornée, et l’issue reste `interrupted`.

Le champ additif `fire` porte `status`, `reason`, `cause`, `in_lava`, `in_water` (`null` : non prouvé), `head_out`, `extinguished`, `on_safe_ground`, `on_margin_ground`, tronçons, lectures et santé au début et à la fin.

**Lien avec la nage.** `ScreenFire` hérite de `ScreenSwimmer` et en appelle `__init__`, `_read`, `_hold` et `float_up` (qui appelle `_rested`). Il remplace `report` et `_rise_after`. Depuis A4, `_hold` déclenche `_rise_after` après une erreur imprévue : dans la lave, cette remontée tiendrait le saut sans surface connue. Elle est donc neutralisée ici, et `_rise_in_water` la remplace dans l’eau vue seulement.

### Gardes et tests de B2

Fichiers : `lava.py`, `water_map.py` et `engine.py` dans `src/minecraftia/`, `screen_fire.py` et `screen_swim.py` dans `runtime/`. Tests de `tests/test_lava.py` (L) et `tests/test_screen_fire.py` (F).

| Garde | Fichier, fonction | Test |
| --- | --- | --- |
| Marge, diagonales comprises | `lava.py`, `lava_refusal` | L `MarginTests.test_a_known_cell_is_refused_up_to_the_margin_diagonals_included` |
| Case douteuse près de la lave | `lava.py`, `lava_refusal` | L `MarginTests.test_a_doubtful_cell_near_known_lava_is_refused_and_a_far_one_is_not` |
| Voisine douteuse qui touche la lave | `lava.py`, `lava_refusal` | L `MarginTests.test_a_doubtful_neighbour_that_touches_lava_refuses_a_known_cell` |
| Marge appliquée à la nage | `water_map.py`, `near_lava` | L `MarginTests.test_swimming_applies_the_margin_to_a_diagonal_lava` |
| Marge des pieds et de la tête à la marche | `lava.py`, `margin_refusal` | L `MarginTests.test_walking_judges_the_feet_and_the_head` |
| Contact prouvé par la position seulement | `lava.py`, `burning_contact` | L `ContactTests.test_lava_is_proven_only_where_the_body_overlaps_it` |
| Contact retenu, durée bornée | `lava.py`, `FireMemory.cause` | L `ContactTests.test_a_contact_is_kept_for_a_bounded_time_in_its_dimension` |
| Rien ne part sans cause prouvée | `screen_fire.py`, `ScreenFire._escape` | F `KnownFailureTests.test_a_cause_that_is_not_proven_starts_nothing` |
| Sol sûr hors de la marge | `lava.py`, `FireMap.safe` | L `RouteTests.test_the_nearest_safe_ground_is_beyond_the_margin` |
| Sol sûr préféré à un sol de la marge plus proche | `screen_fire.py`, `ScreenFire._next` | F `MarginGroundTests.test_safe_ground_is_preferred_to_a_nearer_margin_ground` |
| Dans la lave, sol de la marge en dernier recours | `screen_fire.py`, `ScreenFire._next` | F `MarginGroundTests.test_the_player_leaves_the_lava_for_margin_ground_and_says_so` |
| De ce sol, suite vers l’eau connue | `lava.py`, `FireMap.to_water_by_margin` | F `MarginGroundTests.test_from_margin_ground_the_player_goes_on_to_the_known_water` |
| Hors de la lave, marge stricte | `screen_fire.py`, `ScreenFire._next` | F `MarginGroundTests.test_burning_out_of_the_lava_margin_ground_is_no_goal` |
| Vers l’eau, sols sûrs seulement | `lava.py`, `FireMap.water_spot` | L `RouteTests.test_the_way_to_the_water_uses_safe_ground_only` |
| Danger, mur et zone | `lava.py`, `FireMap.ground` | L `RouteTests.test_a_hazard_a_wall_or_the_zone_moves_or_ends_the_route` |
| Corps jamais au-dessus d’une colonne refusée | `lava.py`, `FireMap.next_end` | L `RouteTests.test_a_straight_line_never_sweeps_a_refused_column` |
| Lecture perdue ou vieille, zone, mort | `lava.py`, `FireWatch.step` | L `MonitorTests.test_a_loss_of_health_does_not_stop_but_the_other_guards_do` |
| Lecture perdue en route : arrêt | `screen_fire.py`, `ScreenFire._run` | F `StopTests.test_lost_readings` |
| Tronçon borné, tenu sur sa ligne | `lava.py`, `RunMonitor.step` | L `MonitorTests.test_a_run_on_the_ground_is_bounded_and_kept_on_its_line` |
| Passage empêché : autre côté | `screen_fire.py`, `ScreenFire._escape` | F `StopTests.test_an_unseen_wall_sends_the_player_to_another_side` |
| Fuite bornée dans le temps | `screen_fire.py`, `ScreenFire._escape` | F `StopTests.test_a_player_who_cannot_leave_the_lava_is_given_up_in_a_bounded_time` |
| Sans sol : motif, aucune entrée | `screen_fire.py`, `ScreenFire._give_up` | F `KnownFailureTests.test_without_any_safe_ground_nothing_is_pressed` |
| Sans eau : jamais réussi | `engine.py`, `with_fire` | F `EngineTests.test_without_known_water_the_result_is_a_failure` |
| Dans l’eau, remontée avant la preuve d’extinction | `screen_fire.py`, `ScreenFire._douse` | F `StopTests.test_in_the_water_the_rise_starts_before_the_fire_is_proven_out` |
| Tête non ressortie : jamais réussi | `screen_fire.py`, `ScreenFire._douse` | F `StopTests.test_a_head_that_never_comes_out_is_not_a_success` |
| Urgence et focus : sortie de la lave | `screen_swim.py`, `ScreenSwimmer._hold` | F `InterruptionTests.test_stop_or_lost_focus_while_leaving_the_lava` |
| Urgence et focus : trajet vers l’eau | `screen_swim.py`, `ScreenSwimmer._hold` | F `InterruptionTests.test_stop_or_lost_focus_on_the_way_to_the_water` |
| Urgence et focus : entrée dans l’eau | `screen_swim.py`, `ScreenSwimmer._hold` | F `InterruptionTests.test_stop_or_lost_focus_while_entering_the_water` |
| Urgence et focus : remontée | `screen_swim.py`, `ScreenSwimmer._hold` | F `InterruptionTests.test_stop_or_lost_focus_while_rising_in_the_water` |
| Urgence sans touche tenue | `screen_fire.py`, `ScreenFire._guarded` | F `InterruptionTests.test_a_stop_between_two_runs` |
| Erreur imprévue hors de l’eau : rien ne suit | `screen_fire.py`, `ScreenFire._rise_in_water` | F `InterruptionTests.test_an_unexpected_error_out_of_the_water_presses_nothing_more` |
| Erreur imprévue dans l’eau : tête ressortie | `screen_fire.py`, `ScreenFire._rise_in_water` | F `InterruptionTests.test_an_unexpected_error_in_the_water_still_ends_with_the_head_out` |
| Remontée de la nage neutralisée dans la lave | `screen_fire.py`, `ScreenFire._rise_after` | F `InterruptionTests.test_the_rise_of_a_swimmer_is_never_started_in_the_lava` |
| Priorité sur toute autre action | `engine.py`, `Engine._propose` | F `EngineTests.test_it_comes_before_any_other_action` |
| Tête sous une eau vue : respiration permise | `screen_fire.py`, `fire_alert` | F `BreathingTests.test_a_head_under_seen_water_is_never_held_back` |
| Eau non vue : respiration jamais refusée par le feu, fuite refusée | `screen_fire.py`, `fire_alert`, `ScreenFire._submerged` | F `BreathingTests.test_in_unseen_water_only_the_water_itself_is_refused_never_the_breathing` |
| Eau vue à côté de lave vue | `screen_fire.py`, `fire_alert` | F `BreathingTests.test_seen_lava_beside_seen_water_does_not_hold_the_breathing` |
| Contact expiré | `screen_fire.py`, `fire_alert` | F `BreathingTests.test_an_expired_contact_holds_nothing` |
| Réaction impossible : priorité cédée | `screen_fire.py`, `run_fire` | F `BreathingTests.test_a_reaction_that_cannot_run_gives_way` |
| Sans issue : priorité cédée, cartes inchangées | `screen_fire.py`, `fire_alert` | F `EngineTests.test_it_gives_way_only_while_the_maps_offer_nothing_more` |
| Lecture perdue : la session continue | `screen_fire.py`, `fire_proven` | F `BreathingTests.test_lost_readings_leave_a_session_that_goes_on` |
| Fuite interrompue : respiration permise | `engine.py`, `Engine._sets_aside` | F `BreathingTests.test_an_interrupted_reaction_does_not_hold_the_breathing` |
| Effet en attente : ne retient pas la fuite, jamais oublié | `engine.py`, `Engine.propose` | F `EngineTests.test_an_uncertain_effect_does_not_hold_the_reaction_and_is_not_forgotten` |
| Effet laissé par la fuite : clos sans réussite | `engine.py`, `Engine._settle_passed` | F `BreathingTests.test_a_walk_left_by_the_escape_is_closed_as_unknown` |
| Effet d’inventaire : jamais clos | `engine.py`, `Engine._settle_passed` | F `BreathingTests.test_an_inventory_effect_is_never_closed_but_does_not_hold_the_breathing` |
| Sans contact prouvé, rien n’est assoupli | `engine.py`, `Engine._passed` | F `BreathingTests.test_without_a_proven_contact_an_uncertain_effect_stays_as_it_was` |

### Limites de B2

- **Les flammes à l’écran ne sont pas lues**, ni l’icône d’un effet. F3 ne dit pas que le joueur brûle. Un joueur en feu sans contact lu (flèche enflammée, éclair, lave jamais vue) n’est donc pas reconnu ; une baisse de santé seule ne prouve rien.
- L’extinction est **déduite** : joueur relu dans une eau vue. La pluie, un chaudron ou la résistance au feu ne sont pas reconnus. Dans le Nether, sans eau, l’issue est `no_known_water`.
- La hauteur d’une lave qui coule n’est pas lue : seul le bas de sa case compte comme contact prouvé.
- Le sol visé est à la hauteur de la surface de la lave ou juste au-dessus ; l’eau, au niveau du joueur ou un bloc plus bas. Aucune marche n’est montée ou descendue pendant la fuite.
- Une lave ou une eau couverte ou modifiée depuis la dernière lecture n’est pas revue avant le départ.
- `tests/lava_sim.py` suit le jeu vanilla **de mémoire** : il éprouve les règles, il ne mesure rien.

**À qualifier** : `LAVA_MARGIN`, `DOUBT_MARGIN`, hauteurs des fluides, `BURN_SECONDS`, toutes les bornes de `FireLimits` (vitesses, glissades, délais) et `FIRE_SPAN`.

## Conception des tâches suivantes

Les noms de modules d’A3 à A6 sont des propositions ; les noms de capacités, de motifs et les bornes citées viennent du cahier.

| Tâche | Module pur proposé | Capacités internes | Règles principales |
| --- | --- | --- | --- |
| A2 nage | `swim.py` | `swim_segment {to: [x, z]}`, `enter_water`, `leave_water` | Ligne droite entre cases d’eau vues, tête hors de l’eau. Dérive compensée par le cap, sinon autre trajet ou berge proche. Sortie : 3 essais, puis autre berge, puis `exit_failed`. |
| A3 plongée | `dive.py`, `air_watch.py` | `dive_to {to: [x, y, z]}` | Remontée connue avant de plonger ; aller et remontée ≤ `max_dive_seconds`. Remontée immédiate si durée atteinte, air ≤ 10 ou inconnu, dégât, avance faible. |
| A4 but et trajets | `travel.py` | but `move_to {at, seconds?}` | Le but ne nomme pas de moyen. Choix revu à chaque tronçon. Même calcul pour `find`, `harvest`, `collect_drops`, `place_blocks`, `craft`, `smelt`. |
| A5 bateau | `boat.py` | `place_boat {at}`, `board_boat`, `leave_boat` | Objets `*_boat` et `*_raft`. Pose : un seul `key.use`, preuve par l’entité et la quantité −1. Embarquement : position et hauteur sur 2 lectures. Descente : `key.sneak`. |
| A6 navigation | `sail.py`, puis `travel.py` | `sail_segment {to: [x, z]}`, `recover_boat` | Cap déduit du déplacement. Seul le bateau posé par la session est repris. État relu après interruption. Choix déterministe par durée estimée marche, nage, bateau. |
| A7 | documentation | aucune | Documentation et recette. |

**Arrêt dans l’eau (EAU-07).** Tout arrêt ordinaire déclenche une remontée **bornée**. Arrêt d’urgence ou perte de focus : toutes les touches sont relâchées, aucune entrée de remontée n’est envoyée, et `in_water` est signalé.

**Air (EAU-06).** `screen_vitals` conclut « air plein » quand aucune bulle n’est dessinée, ce qui est aussi l’affichage à 0 d’air. Après 2 s d’immersion, un air lu à 20 vaut donc **inconnu** ; `air_watch.py` porte cette règle sans modifier `screen_vitals`.

### Raccordements

| Où | Quoi | Tâche |
| --- | --- | --- |
| `runtime/screen_control.py`, `_scan_fluid` | Alimenter une `FluidMap` de session avec la lecture complète déjà faite, à côté de `fluid_hits` inchangé | A2 |
| `runtime/` : nouveaux modules `screen_swim.py`, `screen_boat.py` | Exécution, sur le modèle de `screen_walk.py` | A2, A3, A5, A6 |
| `engine.py` | Déclaration et preuve des capacités internes | A2, A3, A5, A6 |
| `goals.py`, `collect_run.py` | Remplacer l’appel direct à `route.next_move` par le calcul commun de `travel.py` | A4 |
| `mcp.py` | Schéma du but `move_to` seulement | A4 |

Un backend sans lecture des fluides garde l’ancien comportement : `travel.py` rend alors exactement le pas de `route.next_move`. Les capacités restent hors du catalogue de la manageuse.

## Motifs d’arrêt de `move_to`

Fin `succeeded`, ou `blocked` avec l’un de ces motifs :

| Motif | Sens |
| --- | --- |
| `no_route` | Aucun trajet permis sur ce qui est connu. |
| `drift` | Dérive non compensée, sans autre trajet ni berge proche. |
| `exit_failed` | Sortie de l’eau manquée après les essais et les autres berges. |
| `low_air` | Air au seuil ou inconnu en plongée. |
| `low_health` | Santé sous le seuil de `survival`. |
| `hazard` | Lave ou autre danger sur le trajet. |
| `budget_exhausted` | Temps accordé écoulé. |

Le compte rendu ajoute `in_water`, `in_boat`, les modes utilisés et le bateau laissé sur place.

## Constantes à qualifier

Aucune n’a été mesurée en jeu. Les constantes d’A1 sont regroupées en tête de `water_map.py`.

| Constante | Valeur | À mesurer | Tâche |
| --- | --- | --- | --- |
| `EMPTY_FLUID` | `minecraft:empty` | Ce que F3 affiche quand le regard s’arrête sur une case sans fluide | A1 |
| `RAY_EDGE` | 0,05 bloc | Écart réel entre rayon calculé et case lue à 20 blocs | A1 |
| `MAX_BANK_RISE` | 1 bloc | Sortie réelle au ras de l’eau et un bloc plus haut | A1 |
| `NOT_GROUND` | liste | Autres blocs visés qui ne portent pas le joueur | A1 |
| `max_dive_seconds` | 8 s, réglable | Marge d’air réelle à la remontée | A3 |
| Essais de sortie | 3 (cahier) | Taux de réussite par hauteur de berge | A2 |
| Seuil d’air | 10 (cahier) | Durée de remontée depuis ce seuil | A3 |
| Délai d’air douteux | 2 s (cahier) | Délai d’apparition des bulles | A3 |
| `DiveLimits` : descente et remontée 2 blocs/s, avance et tolérances | supposées, `dive.py` | Vitesses réelles avec `key.sneak` et `key.jump` | A3 |
| `turn_depth` | 1,1 bloc, `dive.py` | Hauteur perdue entre le relâchement de `key.sneak` et la remontée établie | A3 |
| `release_seconds`, `release_wait` | 0,5 s et 0,05 s, `dive.py` | Temps pendant lequel Maj relâchée se lit encore tenue | A3 |
| `HEAD_PROOF` | 0,1 s, `swim.py` | Lectures concordantes, tête sortie | A2, A3 |
| `toggleCrouch` | nom de l’option | Présence et sens dans le fichier du client | A3 |
| `SwimLimits` : vitesse 1,9 bloc/s, écart 0,6 bloc, remontée 4 s, maintien 20 s, tolérances | supposées, `swim.py` | Chacune en eau calme, puis avec courant | A2 |
| Hauteur de surface d’une source | 8/9 de la case | Position lue en flottant | A2 |
| Vitesse de bateau, glissades, comparaison des durées | non fixées | Mesures avant tout choix par durée | A2, A6 |

## Exigences, modules, tâches et tests

Les tests d’A1, d’A2 et d’A3 existent. Ceux des autres tâches sont **prévus** (noms de fichiers indicatifs).

| Exigence | Module | Tâche | Tests |
| --- | --- | --- | --- |
| EAU-01 carte de l’eau | `water_map.py` | A1 | `test_water_map.py` : `FluidStateTests`, `RayTests`, `RecordTests`, `DoubtTests`, `SimulatedPondTests` |
| EAU-02 berges | `water_map.py` | A1 | `test_water_map.py` : `BankTests`, `ExitSearchTests`, `SimulatedPondTests` |
| BUT-06 réglage `water` | `water_config.py`, `state.py` | A1 | `test_water_config.py` : `WaterConfigTests` |
| EAU-03 tronçon de nage | `swim.py`, `runtime/screen_swim.py` | A2 | `test_swim.py` : `PathTests`, `SwimTests`, `SafetyTests` ; `test_screen_swim.py` : `SegmentTests`, `WaterReaderTests`, `EngineTests` |
| EAU-04 entrée et sortie | `swim.py`, `runtime/screen_swim.py` | A2 | `test_swim.py` : `BankTests`, `ExitTests` ; `test_screen_swim.py` : `EnterTests`, `LeaveTests`, `EngineTests` |
| EAU-07 arrêt dans l’eau | `swim.py`, `runtime/screen_swim.py` | A2 | `test_swim.py` : `RiseTests` ; `test_screen_swim.py` : `StopTests`, `InterruptionTests` |
| EAU-08 dérive | `swim.py`, `runtime/screen_swim.py` | A2 | `test_swim.py` : `DriftTests`, `PathTests` ; `test_screen_swim.py` : `CurrentTests` |
| EAU-05 plongée | `dive.py`, `runtime/screen_dive.py` | A3 | `test_dive.py` : `PlanTests`, `AscentTests`, `MonitorTests` ; `test_screen_dive.py` : `DiveTests`, `RefusalTests`, `StartTests`, `RiseTests`, `EngineTests` |
| EAU-06 air douteux | `air_watch.py`, `dive.py` | A3 | `test_air_watch.py` : `AirWatchTests` ; `test_dive.py` : `MonitorTests` ; `test_screen_dive.py` : `RiseTests` |
| EAU-07 arrêt en plongée | `runtime/screen_dive.py` | A3 | `test_screen_dive.py` : `RiseTests`, `InterruptionTests`, `EngineTests` |
| BUT-01 but `move_to` | `travel.py`, `goals.py` | A4 | `test_move_to_goal.py` : paramètres, refus d’un moyen imposé |
| BUT-03 choix revu | `travel.py` | A4 | `test_travel.py` : terrain découvert en route |
| BUT-04 calcul commun | `travel.py` | A4 | `test_travel_goals.py` : les six buts cités |
| BUT-05 comptes rendus | `travel.py`, `goals.py` | A4 | `test_move_to_goal.py` : chaque motif et champ ajouté |
| BUT-07 compatibilité | `travel.py`, `engine.py` | A4 | `test_travel_goals.py` : catalogue et formats inchangés, backend sans fluides identique |
| BAT-01 objets | `boat.py` | A5 | `test_boat.py` : bateaux, radeaux, objets voisins refusés |
| BAT-02 pose | `boat.py`, `runtime/screen_boat.py` | A5 | `test_boat.py` : un seul appui, preuve partielle incertaine |
| BAT-03 embarquement | `boat.py` | A5 | `test_boat.py` : deux lectures concordantes exigées |
| BAT-05 descente | `boat.py` | A5 | `test_boat.py` : touche relâchée, position prouvée |
| BAT-04 navigation | `sail.py` | A6 | `test_sail.py` : cap déduit, échouage |
| BAT-06 reprise du bateau | `sail.py` | A6 | `test_sail.py` : bateau d’un autre refusé |
| BAT-07 interruption | `sail.py` | A6 | `test_sail.py` : état relu avant toute reprise |
| BUT-02 choix du moyen | `travel.py` | A6 | `test_travel.py` : durées comparées, résultat déterministe |
| DOC-01, ACC-01 | documentation et recette | A7 | Définis en A7 |
| REG-01, TST-01 | tout le chantier | A1 à A6 | Suite complète du projet à chaque tâche ; tests nouveaux dans des fichiers nouveaux |

REG-01 : règles d’[AGENTS.md](../AGENTS.md). TST-01 : tests simulés, avec refus et gardes.

## Limites connues

- **La ligne de fluide peut sortir de l’écran.** Mesure N0 : à l’échelle 4 en 1104 px de haut, les étiquettes de `grass_block` la repoussent sous le bas. Une berge en herbe peut donc rester `return_bank_unconfirmed`. C’est le premier point à mesurer en jeu. A2 y répond pour la seule case d’où le joueur est entré (berge d’entrée).
- **Berge un bloc plus haute** : le nageur simulé ne s’y hisse pas. Elle reste admise, en dernier, jusqu’à une mesure en jeu.
- **Santé et air sous F3** : à grande échelle, le texte de F3 peut masquer la barre d’air. La nage est alors refusée ou arrêtée, jamais supposée sûre.
- **Entre deux actions, les touches sont relâchées** : le joueur coule lentement. Chaque demande commence donc par une remontée.
- **Une seule carte de l’eau suffit à nager** : elle n’est alimentée que par le balayage `scan_area`, et une eau couverte ou modifiée depuis n’est pas revue avant le départ.
- La forme exacte de la ligne et l’affichage de `minecraft:empty` viennent du code de 1.20.6, jamais d’un écran observé.
- Une dalle ou une couche de neige ne fait jamais une berge : F3 n’en donne pas la hauteur.
- Le courant n’est pas lu : la carte ne distingue pas une source d’une eau qui coule.
- Les fluides de mods restent inconnus.
