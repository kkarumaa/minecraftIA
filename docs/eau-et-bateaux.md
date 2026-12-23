# Eau et bateaux : conception de la livraison A

**Statut : partiel, simulation seulement. A1 (carte des fluides, berges, réglage `water`), A2 (nage, entrée, sortie, courant), A3 (plongée, air) et A5 (bateau : pose, embarquement, débarquement) écrites ; A4, A6 et A7 à faire.** Rien de ce chantier n’a été essayé dans Minecraft : tous ses tests sont des simulations. Aucun trajet existant ne change : aucun but n’appelle encore la nage.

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

## A5 : ce qui est livré

Partiel : simulation seulement. Décisions pures dans `src/minecraftia/boat.py`, exécution dans `runtime/screen_boat.py`. Les trois capacités sont **internes**, sans raccordement à un but ni à un trajet (A6).

| Capacité | Départ | Issue réussie |
| --- | --- | --- |
| `place_boat {at: [x, y, z]}` | À terre, immobile, bateau tenu (`hold_item`) ; `at` et ses huit voisines : eau de surface vue | `placed` : bateau visé **et** quantité tenue réduite de un, sur la même lecture |
| `board_boat` | À terre, immobile ; bateau posé et prouvé par la session, visé, à portée | `boarded` : deux lectures concordantes, joueur assis |
| `leave_boat {seconds?}` | Assis dans ce bateau, contre une berge connue au ras de l’eau | `landed` : posé à la hauteur de la berge, au besoin après `leave_water` |

**Objets.** `*_boat` et `*_raft`, avec ou sans coffre, tout espace de noms. L’entité attendue est `boat` ou `chest_boat` (jusqu’à 1.21.1), ou celle de l’objet (ensuite).

**Pose.** Une seule impulsion de `key.use`. Juste avant, une lecture complète montre l’eau de la case visée, aucune entité, aucun bloc qu’un clic ouvrirait, et l’objet tenu inchangé. Après trois lectures au plus :

- les deux preuves : bateau retenu pour la session ;
- aucune des deux, regard toujours sur l’eau de la case : `place_absent`, échec connu, rien en attente ;
- une seule, ou une lecture manquante : incertain, rien de retenu, jamais de second appui.

**Embarquement.** F3 ne dit pas « à bord ». La preuve compare une lecture de référence, prise juste avant l’appui, à deux lectures postérieures espacées de 0,4 s : joueur déplacé d’au moins 0,5 bloc, à 1,25 bloc au plus du point visé, à la hauteur assise. Un joueur resté à terre donne `not_boarded` ; tout autre cas est incertain. Si le bateau n’est plus à sa place, quatre visées à un bloc le cherchent, puis `boat_not_found`.

**Débarquement.** Le jeu dépose le joueur à environ 1,27 bloc, **dans le sens du regard**. Le regard est donc tourné vers la berge d’abord, et la descente est refusée si elle n’y mène pas (`bank_too_far`). `key.sneak` est relâchée dès que le joueur a quitté sa place, 0,8 s au plus. Les lectures suivantes distinguent : posé, dans l’eau (suivi de `leave_water`), debout sur le bateau (`on_boat`), encore assis (`still_seated`). Seul un joueur posé est un succès. Debout sur le bateau, il peut en tomber : les lectures continuent jusqu’au bout des 2 s.

**Remontée (EAU-07).** Après l’appui sur `key.sneak`, un joueur prouvé ni assis, ni posé, ni debout sur le bateau est remonté **une fois**, par la remontée bornée de la nage (4 s), que l’eau soit vue ou que son état reste inconnu. Il en va de même après une erreur imprévue, y compris pendant `leave_water`. Rien ne suit un arrêt d’urgence, un focus perdu ou un envoi en échec. L’issue n’est jamais un succès : `leave_unproven`, rendu `failed` si le joueur est lu dans l’eau, incertain sinon. Les lectures faites pendant le saut ne servent jamais à dire « assis » ou « posé ». La remontée finie, le saut est relâché : l’appelant doit enchaîner `leave_water` ou `stay_afloat`, ou réconcilier d’abord si l’issue est incertaine. Une chute survenue après la réponse n’est plus surveillée.

**Temps accordé à la sortie de l’eau.** `seconds` couvre toute la demande ; `leave_water` reçoit ce qu’il en reste. Sans `seconds`, `leave_water` n’a pas d’échéance pour ses essais (trois par berge, trois berges au plus), puis tient la tête hors de l’eau **20 s** (`SwimLimits.afloat_seconds`), le temps pour l’appelant de renouveler.

**Interruption.** Arrêt d’urgence, focus perdu : tout est relâché, rien ne suit. Exception : tout est relâché, et seule la remontée ci-dessus peut suivre. La réconciliation reprend la même preuve par des lectures seules ; un joueur retrouvé dans l’eau est signalé (`in_water`), sans entrée.

**Compte rendu.** Le champ additif `boat` porte `status`, `reason`, `pressed`, `in_boat`, `in_water` et `head_out` (`null` : inconnu), `count`, `bank`, `leave_water` et `session` (bateau retenu).

### Gardes et tests d’A5

Fichiers : `boat.py` = `src/minecraftia/boat.py`, `screen_boat.py` = `runtime/screen_boat.py`. Tests : **B** = `tests/test_boat.py`, **E** = `tests/test_screen_boat.py`. Chaque test cité est écrit pour échouer si sa garde disparaît ; aucun essai par retrait effectif des gardes n’a été exécuté.

**Pose**

| Garde | Fichier et fonction | Test |
| --- | --- | --- |
| Objets voisins refusés ; entité propre à l’objet | `boat.py`, `boat_kind`, `boat_entities` | B `ItemTests.test_neighbours_are_not_boats`, `test_an_item_places_the_common_entity_or_its_own` |
| Eau vue, dessus libre, lave, huit voisines, portée | `boat.py`, `place_refusal` | E `PlaceTests.test_refusals_press_nothing` (`unseen_water`, `not_surface`, `hazard_near`, `no_room`, `out_of_reach`) |
| Joueur hors de la place du bateau | `boat.py`, `place_refusal` | B `PlaceTests.test_the_player_must_not_stand_where_the_boat_goes` |
| Zone, objet tenu lu et inchangé, aucune entité visée, bloc non interactif, eau relue, joueur immobile, pas déjà à bord | `screen_boat.py`, `ScreenBoater.place`, `_sight` | E `PlaceTests.test_refusals_press_nothing` (un cas par motif) |
| Entité **et** quantité | `boat.py`, `place_effect` | B `PlaceTests.test_only_the_boat_and_the_quantity_together_prove_a_placement`, `test_a_stack_loses_exactly_one` ; E `PlaceTests.test_a_single_proof_is_uncertain_and_nothing_is_remembered` |
| Lecture postérieure à l’appui | `screen_boat.py`, `_prove_place` | E `GuardTests.test_a_reading_older_than_the_press_proves_no_placement` |
| Un seul appui ; absence prouvée distincte du doute | `screen_boat.py`, `_prove_place` | E `PlaceTests.test_a_press_without_any_effect_is_a_known_failure_never_repeated` |

**Embarquement**

| Garde | Fichier et fonction | Test |
| --- | --- | --- |
| Deux lectures espacées | `boat.py`, `SeatWatch.step` | B `SeatTests.test_a_single_reading_or_readings_too_close_do_not` |
| Hauteur assise | `boat.py`, `seat_height` | B `SeatTests.test_a_player_on_the_bank_is_not_aboard` |
| Changement depuis la référence | `boat.py`, `SeatWatch.step` | B `SeatTests.test_a_player_already_at_that_place_and_height_proves_nothing` |
| Rayon autour du point visé | `boat.py`, `SeatWatch.step` | B `SeatTests.test_the_seat_must_be_where_the_boat_was_aimed` |
| Hauteur stable : nageur à côté | `boat.py`, `SeatWatch.step` | B `SeatTests.test_a_swimmer_next_to_the_boat_is_not_aboard` |
| Lecture postérieure à l’appui ; lecture perdue | `boat.py`, `SeatWatch.step` | B `SeatTests.test_readings_before_the_end_of_the_press_or_lost_do_not_count` |
| Lecture de référence présente et inchangée | `screen_boat.py`, `board` | E `GuardTests.test_the_reference_reading_must_be_there_and_unmoved` |
| Bateau de la session, dimension, zone, portée, autre entité | `screen_boat.py`, `board`, `_find` | E `BoardTests.test_refusals_press_nothing` (un cas par motif) |
| Bateau qui a dérivé cherché à un bloc | `screen_boat.py`, `_find` | E `BoardTests.test_a_boat_that_drifted_nearby_is_found_again` |
| « Resté à sa place » exige de n’avoir jamais bougé | `boat.py`, `SeatWatch.unmoved` | E `BoardTests.test_a_player_pushed_elsewhere_is_uncertain` |

**Débarquement**

| Garde | Fichier et fonction | Test |
| --- | --- | --- |
| Assis, `S’accroupir` maintenu, berge connue, zone | `screen_boat.py`, `leave`, `_seated` | E `LeaveTests.test_refusals_never_press_sneak` (un cas par motif) |
| La descente mène sur une berge au ras de l’eau | `boat.py`, `dock` | B `LeaveTests.test_the_way_out_must_lead_onto_a_bank_level_with_the_water` |
| Berge revérifiée après le regard | `screen_boat.py`, `leave` | E `LeaveTests.test_a_boat_that_drifts_away_while_turning_is_refused` |
| Demi-tour par le côté libre | `screen_boat.py`, `_turn` | E `EngineTests.test_place_board_and_leave_are_confirmed_by_the_engine` |
| Encore assis, même en dérive | `boat.py`, `LeaveWatch.where` | B `LeaveTests.test_a_player_still_seated_is_never_out_even_when_the_boat_drifts` ; E `LeaveTests.test_a_player_still_seated_has_not_left` |
| Hauteur assise stable : un joueur qui coule n’est pas assis | `boat.py`, `LeaveWatch.step` | B `LeaveTests.test_a_player_sinking_through_the_seat_height_is_not_seated` |
| Posé : immobile, bonne colonne, bonne hauteur | `boat.py`, `LeaveWatch.where`, `step` | B `LeaveTests.test_a_player_passing_by_or_at_another_height_has_not_landed` |
| Deux lectures espacées, après le relâchement | `boat.py`, `LeaveWatch.step`, `last` | B `LeaveTests.test_each_place_is_told_apart` |
| Debout sur le bateau n’est pas un succès | `screen_boat.py`, `_prove_leave` | E `LeaveTests.test_a_player_standing_on_the_boat_is_neither_ashore_nor_in_the_water` |
| Chute depuis le bateau suivie jusqu’au bout du délai | `screen_boat.py`, `_prove_leave` | E `RiseTests.test_a_player_who_falls_off_the_boat_is_taken_out_of_the_water` |
| « Assis » ou « debout » : lectures récentes à la fin du délai | `screen_boat.py`, `_prove_leave` | E `RiseTests.test_a_fall_hidden_by_lost_readings_is_not_a_player_standing_on_the_boat` |
| Dans l’eau : `leave_water` | `screen_boat.py`, `_leave_water` | E `LeaveTests.test_a_player_in_the_water_then_leaves_it` |
| Temps accordé compté depuis le début de la demande | `screen_boat.py`, `leave`, `_prove_leave` | E `RiseTests.test_the_time_given_covers_the_whole_request` |

**Remontée (EAU-07)**

| Garde | Fichier et fonction | Test |
| --- | --- | --- |
| Issue non prouvée : remontée, jamais un succès | `screen_boat.py`, `_prove_leave`, `_rise` | E `RiseTests.test_a_player_in_the_water_whose_exit_is_unproven_is_brought_up` |
| État inconnu : remontée bornée ; relecture sans entrée | `screen_boat.py`, `_rise`, `reconcile` | E `RiseTests.test_readings_lost_for_good_still_bring_a_bounded_rise` |
| Le saut ne prouve ni « assis », ni « dans l’eau » pour un joueur assis | `screen_boat.py`, `_rise` | E `RiseTests.test_the_jump_never_proves_nor_denies_that_the_player_is_seated` |
| Erreur imprévue : remontée | `screen_boat.py`, `leave` | E `RiseTests.test_an_unexpected_error_after_the_press_is_followed_by_a_rise` |
| Une seule remontée par demande | `screen_boat.py`, `leave` | E `RiseTests.test_an_error_that_lasts_releases_everything_after_one_try` |
| Touche encore lue tenue : essais bornés | `screen_boat.py`, `BoatRiser.rise` | E `RiseTests.test_sneak_still_read_as_held_only_delays_the_rise` |
| Un refus après l’appui n’est jamais « sans entrée » | `screen_boat.py`, `perform` | E `RiseTests.test_a_sneak_key_that_never_lets_go_is_never_a_refusal_without_input` |
| Urgence ou focus pendant la remontée : rien ne suit | `screen_boat.py`, `leave` | E `RiseTests.test_an_emergency_stop_or_a_lost_focus_during_the_rise_sends_nothing_more` |

**Interruptions et moteur, pour chacune des trois capacités**

| Garde | Fichier et fonction | Test |
| --- | --- | --- |
| Arrêt d’urgence : tout relâché, rien ne suit | `screen_boat.py`, `_wait`, `_emit` | E `InterruptionTests.test_an_emergency_stop` |
| Focus perdu, vu par la garde ou par le lecteur | `screen_boat.py`, `_guarded` | E `InterruptionTests.test_a_lost_focus`, `test_a_focus_lost_seen_by_the_reader_or_an_unexpected_error` |
| Exception | `screen_boat.py`, `perform` | E `InterruptionTests.test_a_focus_lost_seen_by_the_reader_or_an_unexpected_error` (pose, embarquement) ; `RiseTests` (débarquement) |
| Raccourci inconnu : refus avant le regard | `screen_boat.py`, `_use_plan`, `leave` | E `GuardTests.test_an_unknown_binding_is_refused_before_the_gaze_moves` |
| Hors catalogue | `engine.py`, `Engine.permits` | E `EngineTests.test_internal_only` |
| Échec connu : `failed`, rien en attente | `engine.py`, `with_boat` | E `EngineTests.test_known_failures_leave_nothing_pending`, `test_an_unproven_exit_into_the_water_is_a_failure_with_the_head_out` |
| Preuve partielle : en attente, aucun renvoi | `screen_boat.py`, `_follow` | E `EngineTests.test_a_partial_proof_stays_pending_and_is_never_pressed_again` |
| Urgence, puis réconciliation sans entrée | `screen_boat.py`, `boat_proven`, `reconcile` | E `EngineTests.test_an_interrupted_press_is_settled_by_readings_alone`, `test_a_player_found_in_the_water_is_reported_without_any_input` |
| Focus ou exception, puis réconciliation sans entrée | `screen_boat.py`, `boat_proven`, `reconcile` | E `EngineTests.test_a_lost_focus_or_an_error_is_settled_by_readings_alone` |
| Lecture du moteur contraire à la preuve | `screen_boat.py`, `boat_proven` | E `EngineTests.test_a_reading_that_contradicts_the_proof_is_not_confirmed`, `test_a_landing_is_confirmed_only_by_a_still_player_at_the_bank_height` |
| Pose prouvée jamais rouverte | `screen_boat.py`, `reopen_boat` | E `EngineTests.test_a_proven_placement_stays_proven_and_another_issue_is_read_again` |
| Zone connue, dimension de l’eau, regard aligné | `screen_boat.py`, `run_boat` | E `EngineTests.test_the_context_of_the_session_is_checked_without_any_input` |
| Champ de F3 non lu : jamais deviné | `screen_boat.py`, `boat_sight` | E `EngineTests.test_a_full_reading_is_never_completed_by_a_guess` |

`tests/boat_sim.py` ajoute au simulateur d’eau un bateau qui flotte, garde son élan, dérive et a son propre cap.

### Limites d’A5

- **Un bateau posé ne permet pas de redescendre aussitôt** : au centre de l’eau libre la plus proche, il est à 1,5 bloc de la berge. `leave_boat` attend l’accostage d’A6.
- Un autre bateau de la même entité, venu exactement à la place du bateau de la session, ne s’en distingue pas.
- Embarquer depuis l’eau n’est pas offert : la visée exige un joueur immobile.
- En créatif, la quantité ne baisse pas : la pose reste incertaine.
- La ligne de fluide doit être à l’écran au moment de la pose, sinon `water_unconfirmed`.
- La clé `placing` ne régit pas la pose d’un bateau : elle ne porte que sur des blocs.
- **Défaut de `leave_water` (A2), non corrigé ici.** Un essai de sortie gêné par un obstacle non vu laisse le nageur glisser le long de la berge. S’il monte sur la colonne voisine, `ExitMonitor.push` ne le reconnaît pas : l’avance reste tenue jusqu’à la fin des 3 s, à terre, puis le compte rendu garde `in_water` à `true` et saute jusqu’à la fin du temps accordé. `leave_boat` rend alors ce compte rendu tel quel : un échec, jamais un succès, mais `in_water` peut être faux.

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
| Hauteurs assises : bateau 0,111, radeau 0,423 ; flottaison 0,523 | supposées, `boat.py` | Position lue par F3 une fois assis | A5 |
| `dismount` | 1,272 bloc, `boat.py` | Place de descente selon le regard et la berge | A5 |
| `BoatLimits` : portée, rayon, délais, espacements, tolérances | supposées, `boat.py` | Chacune en eau calme, puis avec courant et sur serveur | A5 |
| Vitesse de bateau, glissades, comparaison des durées | non fixées | Mesures avant tout choix par durée | A2, A6 |

## Exigences, modules, tâches et tests

Les tests d’A1, d’A2, d’A3 et d’A5 existent. Ceux des autres tâches sont **prévus** (noms de fichiers indicatifs).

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
| BAT-01 objets | `boat.py` | A5 | `test_boat.py` : `ItemTests` |
| BAT-02 pose | `boat.py`, `runtime/screen_boat.py` | A5 | `test_boat.py` : `PlaceTests` ; `test_screen_boat.py` : `PlaceTests`, `InterruptionTests`, `EngineTests` |
| BAT-03 embarquement | `boat.py`, `runtime/screen_boat.py` | A5 | `test_boat.py` : `SeatTests` ; `test_screen_boat.py` : `BoardTests`, `InterruptionTests`, `EngineTests` |
| BAT-05 descente | `boat.py`, `runtime/screen_boat.py` | A5 | `test_boat.py` : `LeaveTests` ; `test_screen_boat.py` : `LeaveTests`, `InterruptionTests`, `EngineTests` |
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
