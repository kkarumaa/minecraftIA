# Eau et bateaux : conception, gardes et limites (livraisons A à D)

**Statut : partiel. Nage et actions du bateau essayées en partie en jeu le 2026-12-24 ([résultats et mesures](pilotage/reprise.md#chantier-en-cours--essais-de-leau-en-jeu-suspendu-le-2026-12-24)) ; tout le reste en simulation seulement. Livraison A écrite : A1 (carte des fluides, berges, réglage `water`), A2 (nage, entrée, sortie, courant), A3 (plongée, air), A4 (`move_to`, trajets à la nage), A5 (bateau : pose, embarquement, débarquement), A6 (navigation, reprise du bateau, choix du moyen), A8 (sortie sur une colonne voisine) et A7 (documentation). Livraison B écrite : B1 (rapides, chutes, bulles, glace), B2 (lave, marge, réaction au feu), B3 (raccordement aux trajets, passage de blocs), B4 (documentation) et B5 (priorité rendue à la réaction au feu). Livraison C écrite : C1 (seaux), C2 (seau en trajet), C3 (pêche), C4 (coffre, radeau, laisse), C5 (passagers), C6 (bateau fabriqué, bateau à coffre repris), C8 (bloc visé avec un seau), C9 (bloc visé avec un bateau), C10 (embarquement refusé en trajet) et [C7](#c7--documentation-de-la-livraison-c) (documentation). Livraison D écrite : D1 (effets, potions), D2 (combat dans l’eau), D3 (grottes noyées), D7 (trajet sous respiration aquatique), D9 (sa distance), D8 (combat immergé, fatigue de minage), D4 (épaves), D5 (monuments), D10 (eau profonde déduite) et [D6](#d6--documentation-de-la-livraison-d) (documentation, risques). Tout D est interne : la manageuse ne peut rien en demander.** Rien de ce chantier n’a été essayé dans Minecraft : tous ses tests sont des simulations. Les procédures d’essai en jeu, [livraison A](execution-ecran.md#10104-livraison-a--cadre-commun-des-essais-en-jeu) (10.104 à 10.117), [livraison B](execution-ecran.md#10118-livraison-b--cadre-commun-des-essais-en-jeu) (10.118 à 10.129), [livraison C](execution-ecran.md#10130-livraison-c--cadre-commun-des-essais-en-jeu) (10.130 à 10.146) et [livraison D](execution-ecran.md#10147-livraison-d--cadre-commun-des-essais-en-jeu) (10.147 à 10.160), sont écrites et n’ont pas été jouées.

Point de départ : [déplacement](deplacement.md), décision QD7 (« l’eau est contournée comme un trou »). Pour l’eau, DE1 la remplace : **l’eau vue peut être traversée**, à la nage ou en bateau. QD7 reste la règle de la marche, et celle de tout trajet tant qu’une case n’est pas **reconnue** comme eau ou que la nage n’est pas offerte.

Pour reprendre ce chantier : [point de reprise](pilotage/reprise.md). « Le cahier » désigne le cahier des charges « Eau et bateaux », version 2, resté dans le dépôt de l’orchestrateur ; « l’opérateur » et « le maître » viennent aussi de cette organisation, qui n’est plus employée.

| Moyen | Ce qui existe dans le code | Employé par un but |
| --- | --- | --- |
| Nage | Entrer, nager par tronçons, tenir la surface, sortir | Oui, par les trajets, `move_to` compris |
| Plongée | `dive_to`, remontée prouvée d’avance | **Non** |
| Bateau | Poser, monter, naviguer, descendre, reprendre, fabriquer | Oui, par les trajets |
| Coffre du bateau, passagers | Transférer, faire monter, faire descendre | **Non** |
| Laisse sur un bateau | Rien : toujours refusée | **Non** |
| Trajet immergé sous potion | Aller, étapes, retour | Seulement `loot_wreck` et `monument`, internes |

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

`{"water": {"max_dive_seconds": 8}}` : nombre de 1 à 10, 8 par défaut. Clé inconnue, booléen, autre type ou valeur hors bornes : configuration refusée avec le nom de la clé. Validée par `Config.load`, lue à part par `state.load_water`, hors de `asdict(config)`. Elle borne `dive_to`, mais aussi une chute d’eau empruntée par un trajet (B1, B3), le passage sous la glace, les poches d’air (D3) et le combat immergé (D8).

## A2 : ce qui est livré

Décisions pures dans `src/minecraftia/swim.py`, exécution dans `runtime/screen_swim.py`, déclaration et preuve dans `engine.py`. Les quatre capacités sont **internes** : absentes du catalogue de la manageuse.

| Capacité | Départ | Issue réussie |
| --- | --- | --- |
| `swim_segment {to: [x, z]}` | Dans une eau vue ; chaque case de la ligne est de l’eau de surface vue ; 12 blocs au plus | `arrived` : près du centre visé, tête hors de l’eau |
| `enter_water {to: [x, z]}` | Pieds posés, case d’eau contre un côté, au plus un bloc plus bas ; santé et air lus | `entered` : dans la case, tête hors de l’eau |
| `leave_water {seconds?, to?}` | Dans une eau vue ; `seconds` : temps restant de la session ; `to` (A4) : berge à essayer d’abord | `landed` : posé à la hauteur de la berge, touches relâchées |
| `stay_afloat {seconds}` | Dans une eau vue | `afloat` : tête hors de l’eau à la fin du temps donné |

**Déroulement d’un tronçon.** Saut tenu jusqu’à la tête sortie, dérive mesurée sans touche de déplacement, regard tourné vers le cap compensé, nage, puis avance relâchée. Le saut reste tenu : la lecture de preuve, distincte, se fait tête hors de l’eau. Ni hauteur entière ni immobilité ne sont exigées.

**À chaque lecture** : lisibilité et âge, zone, santé, air, tête, avance, écart à la ligne, cap ; la garde de la fenêtre et de l’arrêt d’urgence précède chaque lecture. Santé et air viennent d’une bande du bas de l’écran ; non lus pendant 1 s, ils arrêtent la nage.

**Courant et obstacle.** L’écart à la ligne ou le cap perdu fait remesurer la dérive. Une avance insuffisante écarte la colonne devant le joueur et cherche un autre trajet par l’eau vue ; sinon le joueur rejoint l’eau de la berge connue la plus proche et la demande est rendue non réussie. Six tronçons au plus par trajet.

**Sortie.** Trois essais par berge, trois berges au plus : d’abord celles sans aucun doute et les cases d’entrée, au ras de l’eau ; une berge un bloc plus haute est refusée (mesuré : le joueur ne s’y hisse pas). Ensuite `exit_failed`.

**Sortie sur une autre colonne (A8, simulation seulement).** Le long d’une berge murée, le joueur peut glisser et monter à côté. Dès qu’une lecture le montre hors de l’eau sur une autre colonne que la berge visée, toutes les touches sont relâchées, puis il est relu jusqu’à être immobile :

| Où il est posé | Issue | `in_water` |
| --- | --- | --- |
| Berge connue, ou sol plein prouvé sec | `landed`, `bank` : case réelle des pieds | `false` |
| Sol non prouvé sec | `stopped`, `bank_unproven` | `null` |
| Lave au contact, bloc dangereux, hors zone, dégât ou santé basse | `stopped` : `lava_near`, `bank_hazard`, `out_of_zone`, `damage`, `low_health` | `false` si la terre ferme est prouvée, sinon `null` |
| Retombé dans l’eau, ou jamais lu immobile en 1,5 s | essai manqué : remontée, essais et maintien à la surface continuent | `true` si l’eau est vue, sinon `null` |

Aucun saut ne suit les trois premières lignes : la tête y est lue hors de l’eau et le joueur repose sur un bloc. Après tout essai ou trajet manqué, un joueur lu hors de l’eau est d’abord relu sans aucune touche, avec la garde d’urgence et de focus, avant un nouveau saut. Avec `bank_unproven`, l’appelant doit rebalayer ; `move_to` s’arrête avec `observation_unavailable` après sa mise au sec, et avec `hazard` près de la lave ou sur un bloc dangereux. Une sortie réussie sur une autre berge que `to` reste comptée comme telle par `Crossing.step`.

**Tête hors de l’eau aussi longtemps que la session le permet.** Le backend ne connaît pas l’échéance de la session : l’appelant la lui donne. `seconds` est le temps qui reste ; après les essais, tout ce qui en reste se passe tête hors de l’eau. `stay_afloat` renouvelle ce maintien, 600 s au plus par action. Il se découpe en maintiens d’au plus 30 s, chacun avec sa propre échéance de relâchement, et chaque lecture est surveillée : lecture perdue, zone, dégât ou tête restée sous l’eau y mettent fin avec leur motif. Sans `seconds`, `leave_water` tient 20 s, le temps pour l’appelant de renouveler. A4 passe le temps restant du but et enchaîne.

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
| Monté sur une autre colonne : avance relâchée, sol jugé, danger et zone jamais réussis (A8) | `swim.ExitMonitor.stray`, `swim.ground_hazard`, `ScreenSwimmer._ground` | `test_swim` : `StrayTests` ; `test_screen_swim` : `AsideTests` |
| Joueur à terre : relu sans touche avant tout nouveau saut (A8) | `ScreenSwimmer._settled` | `AsideTests` |
| Tête tenue hors de l’eau pendant tout le temps accordé, maintien borné et surveillé | `ScreenSwimmer._keep_afloat` | `LeaveTests` (120 s), `StayTests` |
| Case d’entrée encore ouverte | `swim.entry_open` | `BankTests`, `EnterTests` |
| Urgence, focus, exception : rien ne suit | `ScreenSwimmer._hold`, `_read` | `InterruptionTests` |
| Coupure entre deux maintiens jamais prise pour un refus sans entrée | `ScreenSwimmer._hold` | `InterruptionTests` |

`tests/water_sim.py` simule flottaison, coulée, courant, collisions, air et noyade sur horloge simulée. Ses constantes, écrites **de mémoire** d’après le jeu vanilla, sont toutes **à qualifier** : il éprouve les règles, il ne mesure rien. Un bateau s’y ajoute par un corps dont le cap diffère du regard.

## A3 : ce qui est livré

Partiel : simulation seulement. Décisions pures dans `src/minecraftia/dive.py` et `src/minecraftia/air_watch.py`, exécution dans `runtime/screen_dive.py` (`ScreenDiver`, qui réutilise la nage d’A2 sans en changer les gardes). `dive_to {to: [x, y, z]}` est **interne**, absente du catalogue. Issue réussie : `dived`, la case visée puis la tête hors de l’eau étant lues toutes les deux, dans la durée admise.

**Déroulement.** La plongée est verticale. Nage en surface jusqu’au-dessus de la case, tête prouvée sortie, dérive mesurée, `key.sneak` tenue jusqu’à la case, relâchement, puis `key.jump` jusqu’à la tête sortie. Le chemin de remontée est la colonne d’eau au-dessus de la case : surface **vue**, eau vue ou [déduite](#d10--eau-profonde-déduite) dessous. Une descente bloquée ou un dégât écarte pour la session les cases déduites en cause. Un fond connu qui aspire interdit toute la colonne. Une case sous un surplomb est donc refusée, même si un détour existe.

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
| Eau déduite sous une surface vue, cases fautives écartées | `dive.plan_dive`, `ScreenDiver._reject` | `PlanTests` ; `test_screen_dive` : `DeducedTests` |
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

## A4 : ce qui est livré

Partiel : simulation seulement. Choix du trajet dans `src/minecraftia/travel.py` (pur), pas dans l'eau et mise au sec dans `src/minecraftia/travel_run.py` (`Crossing`), but `move_to` dans `src/minecraftia/move_run.py`.

**But.** `{"kind": "move_to", "at": [x, y, z], "seconds"?}` : `at` est la case des **pieds** à l'arrivée, dans la zone avec la marge de la marche ; `seconds` de 60 à 600, 180 par défaut. Toute autre clé est refusée, dont un moyen de déplacement.

**Choix du trajet.** Un seul graphe réunit les cases où marcher (`route.Ground`) et les cases d'eau de surface vues ; le trajet le plus court en **secondes estimées** gagne, sans modèle. À pied : 0,23 s par bloc connu, 0,77 s par bloc inconnu. À la nage : 0,53 s par bloc et 3 s par tronçon de 12 blocs (environ 0,78 s par bloc), plus 12 s d'entrée et de sortie et un premier tronçon de 3 s. Un détour à pied plus rapide l'emporte donc. Le trajet est recalculé après chaque pas. Le bateau (A6) s'y ajoute par ses arêtes et sa vitesse.

**Berge visée.** Une traversée n'est retenue que si `leave_water` finirait sur cette berge : le calcul reprend sa préférence (au ras de l'eau d'abord, puis la plus proche).

**Cases douteuses.** Une eau peut-être ou une berge non prouvée n'est jamais empruntée. Si elle raccourcit assez le trajet, elle est d'abord visée depuis la terre : `scan_area` avec `targets` et `water`, une lecture complète par regard, qui alimente la carte des fluides (le balayage de cases choisies ne lisait que le terrain). La case visée n'est pas toujours la case douteuse : de loin, un regard vers son centre toucherait une eau plus proche (`travel.sight`). Une colonne où l'eau voisine monte peut-être au corps est visée, puis évitée si elle reste douteuse. À durée égale, l'eau vue passe devant l'eau douteuse. Le même balayage vise aussi le sol sous le joueur, quand il n'est pas prouvé sec : `in_water` vaut alors `false`. Sans aucun balayage ni lecture de ce sol, il reste `null`, même si le joueur n'a pas quitté la terre : la position seule ne distingue pas un joueur posé au fond d'une eau non vue.

**Marche non exécutée par la session.** Aucun trajet ne compte alors sur elle (`ScreenGoalEnv.can_walk`) : une berge latérale d'où il faudrait marcher n'est pas une sortie. `walk_offered` ne le dit pas : il est faux dès que le joueur bouge, donc toujours dans l'eau.

**Sortie inconnue.** Un lac peut être plus large que la portée utile du regard, 7 à 8 blocs au ras de l'eau. Le nageur avance alors dans l'eau **vue**, regarde les cases douteuses depuis la surface, et le trajet est recalculé, 12 observations au plus par but. Il ne cherche ainsi que si une berge de retour, sans aucun doute ou case d'entrée, reste reliée par l'eau vue. Avant chaque pas, le temps restant doit couvrir ce pas, le retour estimé (`travel.return_seconds`) et 15 s de marge ; sinon il fait demi-tour vers cette berge et le but finit `budget_exhausted`. À terre, sans trajet complet, `move_to` va aussi regarder depuis la place connue la plus proche du but.

**Observation depuis la surface.** `look_afloat {targets}`, interne : saut tenu, regard tourné par pas, aucune touche de déplacement, 16 cases et 40 s au plus. Santé, air, tête, zone, urgence et focus sont gardés à chaque lecture, comme pour la nage. Chaque regard fait une lecture complète, pour la ligne de fluide, puis une lecture réduite, pour le bloc visé : elles alimentent la carte des fluides et le terrain. Pendant la lecture complète, aucune garde ne joue : sa durée est à qualifier. `scan_area` exige toujours un joueur immobile.

**Berge au seul doute de la case des pieds.** C'est le cas d'une berge en herbe dont les étiquettes repoussent la ligne de fluide hors de l'écran. Elle est d'abord visée, puis admise comme sortie **à essayer** : 10 s de plus dans le calcul, après les berges sûres de même hauteur, et seulement si une berge sûre ou une case d'entrée reste accessible (`swim.exit_banks`). Elle ne vaut jamais berge de retour. La sortie se prouve par le joueur posé. `leave_water` reçoit la berge du trajet (`to`) et l'essaie d'abord ; une berge manquée n'est plus visée par le but.

**Nuit.** La marche garde la règle du moteur. Une entrée dans l'eau est refusée de nuit si la berge visée ne rapproche pas du lit ; une traversée commencée se termine toujours.

**Autres buts.** `find`, `harvest` (forme `tree`), `collect_drops` et l'approche d'une station (`craft`, `smelt`) demandent leur pas à `Crossing.next` au lieu de `route.next_move`. `place_blocks`, qui ne se déplaçait jamais, s'approche d'une cible hors de portée, seulement si les fluides sont lus et la nage offerte. Après un passage dans l'eau, leur compte rendu gagne le champ `travel`.

**Compatibilité.** Sans carte des fluides ou sans les quatre capacités de nage, `Crossing.next` rend exactement `route.next_move`. Aucune eau vue ni case douteuse utile : même pas aussi. Les capacités de l'eau restent hors du catalogue.

### Jamais laisser couler

Un but qui s'arrête alors que le joueur n'est pas prouvé au sec n'est pas rendu tout de suite. `Crossing.save` passe le temps restant du but, 60 s au moins, à `leave_water` puis `stay_afloat`, par tranches de 120 s et 30 s : suivi et annulation sont servis entre deux.

- Refus, `modifiers_held`, lecture perdue, sortie manquée : attente gardée de 0,5 à 2 s, puis nouvel essai jusqu'à la fin du temps. Après `exit_failed`, maintien à la surface seulement.
- Effet incertain (dégât, erreur) : réconcilié par une relecture, puis mise au sec.
- `in_water` à `null` : terre ferme prouvée par une lecture, sinon essais, sinon balayage autour du joueur, trois fois au plus. Le compte rendu garde `null`.
- Annulation par la manageuse : mise au sec d'au plus 120 s, puis la main est rendue.
- Arrêt d'urgence et focus perdu : **aucune** entrée, `in_water` le signale. Fin du service : aucune entrée non plus.

Une erreur imprévue pendant la nage, ni urgence ni focus, est suivie d'une remontée bornée (`ScreenSwimmer._rise_after`), comme en plongée ; l'issue reste incertaine.

### Gardes et tests d'A4

Le test cité échoue sans la garde. Fichiers de code dans `src/minecraftia/`, sauf `screen_swim.py`, `screen_control.py` et `screen_goals.py` dans `runtime/`. Fichiers de test dans `tests/`.

| Garde | Fichier : fonction | Fichier de test : test |
| --- | --- | --- |
| Mise au sec reprise après chaque refus | `travel_run.py` : `Crossing.save`, `_rest` | `test_move_to_goal.py` : `test_refusals_never_end_the_rescue` ; de bout en bout, `test_travel_dive.py` : `test_refused_exits_are_asked_again_until_the_player_stands_ashore` |
| `exit_failed` : tête hors de l'eau jusqu'à la fin du temps | `travel_run.py` : `Crossing.save` | `test_move_to_goal.py` : `test_exit_failed_keeps_the_head_out_for_the_rest_of_the_goal` ; `test_travel_dive.py` : `test_a_failed_exit_keeps_the_head_out_until_the_time_is_spent` |
| Lecture perdue, puis `in_water` à `null` : jamais pris pour « au sec » | `travel_run.py` : `Crossing.save`, `_settle` | `test_travel_dive.py` : `test_a_lost_reading_then_an_unknown_state_still_ends_ashore` ; `test_move_to_goal.py` : `test_an_unknown_state_is_never_taken_for_dry_land` |
| Temps du but écoulé dans l'eau : 60 s pour sortir | `travel_run.py` : `Crossing.save` (`MIN_RESCUE`) | `test_move_to_goal.py` : `test_budget_exhausted_in_the_water` |
| Dégât : effet réconcilié, puis sortie | `travel_run.py` : `Crossing._settle` | `test_move_to_goal.py` : `test_damage_is_reconciled_once_then_the_player_is_brought_ashore` |
| Panne d'un pas : sortie d'abord | `goals.py` : `GoalRun.step` | `test_move_to_goal.py` : `test_an_unexpected_failure_of_a_step_still_leads_ashore` |
| Annulation : au sec avant de rendre la main | `travel_run.py` : `Crossing.reach_shore` | `test_travel_dive.py` : `test_a_cancelled_goal_takes_the_player_ashore_first` ; `test_move_to_goal.py` : `test_a_cancelled_goal_leaves_the_water_first` |
| Urgence et focus perdu : aucune entrée ensuite, côté but | `travel_run.py` : `Crossing.saving`, `save` | `test_move_to_goal.py` : `test_an_emergency_stop_sends_nothing_more`, `test_an_emergency_stop_ends_the_rescue` |
| Urgence et focus perdu : aucune entrée ensuite, côté nage | `screen_swim.py` : `ScreenSwimmer._hold`, `_read` | `test_screen_swim.py` : `test_an_emergency_stop`, `test_a_lost_focus`, `test_a_focus_lost_seen_by_the_reader` |
| Erreur imprévue en nage : remontée bornée | `screen_swim.py` : `ScreenSwimmer._rise_after` | `test_screen_swim.py` : `test_an_unexpected_error_is_followed_by_a_bounded_rise` |
| Demi-tour : pas suivant, retour et marge couverts | `travel.py` : `plan_trip` (`OutOfTime`), `return_seconds` | `test_travel.py` : `test_a_swimmer_advances_then_looks_then_turns_back_in_time` ; `test_move_to_goal.py` : `test_a_search_turns_back_in_time_to_land` |
| Recherche à la nage : seulement avec une berge de retour | `travel.py` : `plan_trip` | `test_travel.py` : `test_without_a_return_bank_nothing_is_searched_from_the_water` |
| Recherche depuis la terre : traversée seulement vers une berge avec retour | `travel.py` : `plan_trip` ; `water_map.py` : `exit_search` | `test_travel.py` : `test_a_search_goes_through_the_water_only_to_a_bank_with_a_return` |
| Berge en herbe : essayée seulement avec un retour | `travel.py` : `_Water.exits` ; `swim.py` : `exit_banks` | `test_travel.py` : `test_a_doubtful_bank_needs_a_return_bank` ; `test_move_to_goal.py` : `test_grass_without_a_return_bank_is_never_tried` ; `test_travel_dive.py` : `test_grass_alone_is_never_tried` |
| Berge en herbe : après les berges sûres de même hauteur | `swim.py` : `exit_banks` | `test_travel.py` : `test_confirmed_banks_come_before_doubtful_ones_of_the_same_height` |
| Berge manquée jamais visée de nouveau | `travel.py` : `_Water` (`barred`) | `test_travel.py` : `test_a_missed_bank_is_not_tried_again` |
| Case douteuse visée avant d'être empruntée | `travel.py` : `plan_trip`, `aim_cells` | `test_move_to_goal.py` : `test_unread_water_is_aimed_at_before_it_is_used` ; `test_travel.py` : `test_a_doubtful_far_bank_is_aimed_at_first_then_only_tried` |
| Colonne peut-être inondée : visée, puis évitée | `travel.py` : `DryTerrain.classify`, `_wades` | `test_travel.py` : `test_a_column_the_seen_water_may_flood_is_aimed_at_then_avoided` |
| Regard qui prouve bien la case voulue | `travel.py` : `sight` | `test_travel.py` : `test_a_look_chosen_by_sight_proves_the_water_and_its_surface` |
| Lecture complète à chaque case d'eau visée | `screen_control.py` : `ScreenControl._scan_area` | `test_travel_engine.py` : `test_each_cell_gets_a_complete_reading_of_the_fluid_line` |
| `scan_area` : joueur immobile exigé | `navigation.py` : `check_state` | `test_travel_dive.py` : `test_the_engine_feeds_both_maps_and_a_scan_still_needs_a_still_player` |
| `look_afloat` : dégât, air, zone | `screen_swim.py` : `ScreenSwimmer.look` ; `swim.py` : `SafetyWatch.step` | `test_travel_dive.py` : `test_health_air_and_zone_stop_it` |
| `look_afloat` : santé sous le seuil | mêmes fonctions | `test_travel_dive.py` : `test_a_low_health_allows_no_look` |
| `look_afloat` : tête restée sous l'eau | mêmes fonctions | `test_travel_dive.py` : `test_a_head_kept_under_stops_it_then_rises` |
| `look_afloat` : urgence, focus | `screen_swim.py` : `ScreenSwimmer._hold` | `test_travel_dive.py` : `test_an_emergency_stop_or_a_lost_focus_releases_everything` |
| `look_afloat` : aucune avance, tête hors de l'eau | `screen_swim.py` : `ScreenSwimmer.look` | `test_travel_dive.py` : `test_every_cell_is_looked_at_with_the_head_out_and_no_move` |
| Bornes de `Crossing` : traversées | `travel_run.py` : `Crossing._enter` | `test_move_to_goal.py` : `test_no_crossing_beyond_the_bound` |
| Bornes : regards depuis la terre | `travel_run.py` : `Crossing._plan` | `test_move_to_goal.py` : `test_no_look_from_the_ground_beyond_the_bound` |
| Bornes : regards depuis l'eau | `travel_run.py` : `Crossing._explore` | `test_move_to_goal.py` : `test_no_look_from_the_water_beyond_the_bound` |
| Bornes : tronçons manqués | `travel_run.py` : `Crossing._missed` | `test_move_to_goal.py` : `test_drift` |
| Bornes : recherche d'une eau non vue | `travel_run.py` : `Crossing.save` (`MAX_LOST`) | `test_move_to_goal.py` : `test_an_unseen_water_is_searched_a_bounded_number_of_times` |
| Bornes : tranches et durée d'une annulation | `travel_run.py` : `Crossing.save`, `reach_shore` | `test_move_to_goal.py` : `test_a_rescue_is_cut_in_slices_and_a_cancellation_is_bounded` |
| Sans lecture des fluides, ou nage non offerte : `next_move` | `travel_run.py` : `Crossing.offered`, `next` | `test_move_to_goal.py` : `test_a_backend_without_fluids_only_walks`, `test_swimming_not_offered_leaves_the_water_a_hole` ; `test_travel_goals.py` : `test_a_tree_across_the_water_stays_out_of_reach`, `test_place_blocks_never_moves` |
| Aucune eau vue : même pas que `next_move` | `travel.py` : `plan_trip` | `test_travel.py` : `test_without_any_seen_water_the_step_is_the_one_of_next_move` |
| Capacités hors catalogue, aucun moyen dans le but | `engine.py` : `INTERNAL_RULES`, `Engine.permits` ; `mcp.py` : `GOAL` | `test_screen_swim.py` : `test_internal_only` ; `test_move_to_goal.py` : `test_the_mcp_schema_offers_the_goal_without_any_means` |
| Clé inconnue, moyen imposé, cible hors zone, durée | `move_run.py` : `parse_move_goal` | `test_move_to_goal.py` : `test_at_and_optional_seconds_only` |
| Nuit : traversée seulement vers le lit | `travel_run.py` : `Crossing._night_refuses` | `test_move_to_goal.py` : `test_at_night_a_crossing_must_bring_closer_to_the_bed` |
| Marche non exécutée par la session : jamais supposée | `travel.py` : `_Graph.neighbours` ; `screen_goals.py` : `can_walk` | `test_travel.py` : `test_without_walking_no_trip_counts_on_a_side_bank` ; `test_travel_dive.py` : `test_an_unseen_bank_is_found_from_the_surface` |
| Durée la plus courte, réponse déterministe | `travel.py` : `_Graph.search` | `test_travel.py` : `test_the_estimated_time_decides_and_is_deterministic` |
| Eau vue jamais marchée | `travel.py` : `DryTerrain.classify` | `test_move_to_goal.py` : `test_a_short_crossing` (le simulateur refuse toute marche dans l'eau) |

## A5 : ce qui est livré

Partiel : simulation seulement. Décisions pures dans `src/minecraftia/boat.py`, exécution dans `runtime/screen_boat.py`. Les trois capacités sont **internes** ; A6 les raccorde aux trajets.

| Capacité | Départ | Issue réussie |
| --- | --- | --- |
| `place_boat {at: [x, y, z]}` | À terre, immobile, bateau tenu (`hold_item`) ; `at` et ses huit voisines : eau de surface vue | `placed` : bateau visé **et** quantité tenue réduite de un, sur la même lecture |
| `board_boat` | À terre, immobile ; bateau posé et prouvé par la session, visé, à portée | `boarded` : deux lectures concordantes, joueur assis |
| `leave_boat {seconds?}` | Assis dans ce bateau, contre une berge connue au ras de l’eau | `landed` : posé à la hauteur de la berge, au besoin après `leave_water` |

**Objets.** `*_boat` et `*_raft`, avec ou sans coffre, tout espace de noms. L’entité attendue est `boat` ou `chest_boat` (jusqu’à 1.21.1), ou celle de l’objet (ensuite).

**Pose.** Une seule impulsion de `key.use`. Juste avant, une lecture complète montre l’eau de la case visée, aucune entité, un bloc visé qui permet le clic (ci-dessous), et l’objet tenu inchangé. Après trois lectures au plus :

- les deux preuves : bateau retenu pour la session ;
- aucune des deux, regard toujours sur l’eau de la case : `place_absent`, échec connu, rien en attente ;
- une seule, ou une lecture manquante : incertain, rien de retenu, jamais de second appui.

**Bloc visé (corrigé en C9).** La lecture complète ne nomme que coffre, établi, four et lit. Tout autre bloc, tonneau ou porte compris, passait donc pour ordinaire. Une lecture réduite (`aimed_block`, partagée avec le seau) le nomme maintenant **une fois**, juste avant la dernière lecture complète qui précède l’appui. Son identifiant n’est retenu que si les deux lectures désignent la même case. Après l’appui, elle n’est plus faite. F3 désigne le bloc à travers l’eau et les entités : c’est le fond, ou ce qui est derrière le bateau.

| Bloc visé | Suite |
| --- | --- |
| Rien, bloc plein ordinaire, varech ou herbe marine | clic permis ; l’entité attendue (bateau, animal) ne gêne pas |
| Bloc interactif | `interactive_target` |
| Autre bloc : pupitre, chaudron, clôture, bloc de mod | `target_doubtful` |
| Visée ou identifiant non lus | `target_unread` |

Tous les clics « utiliser » du bateau :

| Clic | Avant C9 | Preuve |
| --- | --- | --- |
| Pose, `ScreenBoater.place` | bloc hors stations non reconnu : corrigé | E `EngineTests.test_a_block_that_forbids_a_click_presses_nothing` |
| Embarquement, avec ou sans passager, `ScreenBoater.board` | bloc jamais regardé : corrigé, par une lecture complète de plus qui remontre la coque | le même, et E `GuardTests.test_the_hull_must_still_be_aimed_at_by_the_last_full_reading` |
| Coffre, `ScreenChestBoater.open_chest` | bloc hors stations non reconnu : corrigé | `test_screen_boat_chest.py`, `EngineTests.test_a_block_behind_the_boat_that_forbids_a_click_presses_nothing` |
| Laisse sur un passager, `ScreenRider.unload` | bloc jamais regardé : corrigé | `test_screen_boat_rider.py`, `EngineTests.test_a_block_behind_the_animal_that_forbids_a_click_presses_nothing` |
| Montée et relecture d’un passager, `load_rider`, `check_rider` | sain : aucune touche | `test_screen_boat_rider.py`, `LoadTests`, `CheckTests` (`keys` vide) |
| Reprise, `recover_boat` | sain : `key.attack`, jamais « utiliser » ; aucune lecture ajoutée | S `EngineTests.test_sail_leave_and_recover_are_confirmed_by_the_engine` (`test_screen_sail.py`) |
| Laisse attachée au bateau (BAT-10) | sans objet : geste non écrit | [C4](#c4--coffre-radeau-laisse) |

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
| Bloc interactif, douteux ou non lu ; urgence ou focus perdu pendant qu’il est nommé : aucune entrée (C9) | `screen_boat.py`, `_click_refusal`, `_clickable` ; `screen_tracker.py`, `aimed_block` | E `EngineTests.test_a_block_that_forbids_a_click_presses_nothing`, `test_a_full_reading_is_never_completed_by_a_guess`, `RealReaderTests` |
| Bloc ordinaire, plante d’eau ou rien : permis ; nommé une seule fois, jamais après l’appui (C9) | `screen_boat.py`, `_click_refusal`, `_sight`, `run_boat` | E `EngineTests.test_an_ordinary_block_a_water_plant_or_nothing_lets_the_boat_be_used` |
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
| Dernière lecture complète : coque encore visée, bloc derrière elle permis (C9) | `screen_boat.py`, `board`, `_clickable` | E `GuardTests.test_the_hull_must_still_be_aimed_at_by_the_last_full_reading`, `EngineTests.test_a_block_that_forbids_a_click_presses_nothing` |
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
| Remontée déjà tentée par `leave_water` : pas de seconde ; coupée, rien ne suit | `screen_boat.py`, `_leave_water` | E `RiseTests.test_an_unexpected_error_after_the_press_is_followed_by_a_rise`, `test_a_rise_of_the_swimmer_cut_short_is_never_started_again` |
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

- **Un bateau posé ne permet pas de redescendre aussitôt** : au centre de l’eau libre la plus proche, il est à 1,5 bloc de la berge. Il faut d’abord l’accoster (`sail_segment`, A6).
- Un autre bateau de la même entité, venu exactement à la place du bateau de la session, ne s’en distingue pas.
- Embarquer depuis l’eau n’est pas offert : la visée exige un joueur immobile.
- En créatif, la quantité ne baisse pas : la pose reste incertaine.
- La ligne de fluide doit être à l’écran au moment de la pose, sinon `water_unconfirmed`.
- La clé `placing` ne régit pas la pose d’un bateau : elle ne porte que sur des blocs.
- F3 désigne un bloc jusqu’à 20 blocs, plus loin que la portée d’un clic : un tonneau au fond d’une eau profonde fait refuser aussi. De même une dalle, une clôture ou une plante de berge derrière le bateau (`target_doubtful`). Se placer autrement suffit.
- L’absence d’effet d’un clic sur le varech et l’herbe marine (`WATER_PLANTS`) est écrite de mémoire, à qualifier.
- **Défaut de `leave_water` (A2) relevé par A5, traité par A8** (simulation seulement) : un nageur monté sur la colonne voisine de la berge visée est désormais reconnu (voir [A2](#a2--ce-qui-est-livré), « Sortie sur une autre colonne »).

## B1 : rapides, chutes, bulles et glace

**Partiel : simulation seulement, rien n’a été essayé dans Minecraft.** Décisions pures dans `rapids.py`, `bubbles.py` et `ice.py`, exécution dans `runtime/screen_rapids.py` (`ScreenRapids`, sous-classe de `ScreenDiver`). Six capacités **internes**, hors catalogue. Les trajets (B3) appellent `cross_current`, `follow_fall`, `leave_pull` et `ride_bubbles` ; `swim_under_ice` et `leave_ice` restent sans appelant. Elles suivent le circuit de la nage : champ `swim`, preuve par une lecture distincte, réconciliation sans entrée.

| Capacité | Admise si | Issue réussie |
| --- | --- | --- |
| `cross_current {to: [x, z]}` | Ligne vue ; tout ce que l’eau atteint à 3 cases de la ligne est vu, sans bord de chute, lave ni fond qui aspire ; berge connue près de l’arrivée | `crossed`, à `to` ou en biais à une colonne voisine de la même rive (`arrival`) |
| `follow_fall {to: [x, y, z]}` | Colonne d’eau entièrement vue, 4 blocs de dénivelé au plus, un côté prouvé ouvert à l’air, berge connue à l’arrivée | `climbed` ou `descended` |
| `leave_pull` | Le corps touche une colonne connue pour aspirer | `clear` : tête sortie, hors de la colonne |
| `ride_bubbles` | Sable des âmes vu sous une eau entièrement vue, remontée libre | `lifted`, seulement si la poussée a aussi été mesurée |
| `swim_under_ice {to: [x, z]}` | Trou de sortie connu, passage vu, aller **et** retour dans `max_dive_seconds` (environ 4 blocs avec 8 s) | `emerged` |
| `leave_ice` | Joueur sous une glace connue ; trou connu à 6 blocs au plus, sinon permission `breaking` | `emerged` (`broken` : glace cassée) |

- **Courant.** La carte ne le montre pas : la force n’est connue qu’une fois mesurée, tête sortie. Trop fort (`current_too_strong`), le joueur rejoint si possible l’eau d’une berge connue. C’est donc un arrêt après mesure, pas un refus avant entrée.
- **Chute.** Tout arrêt sort par le côté ouvert, retombe dans le bassin, puis prouve la tête sortie.
- **Poussée inattendue.** Pendant une nage ordinaire de ces capacités, une vitesse verticale que les touches n’expliquent pas arrête tout (`pulled_down`) et la colonne est quittée. `swim_segment` et `dive_to` n’ont pas cette surveillance. Un plafond non vu peut être pris pour une aspiration : l’effet est le même, sûr.
- **S’engager sous la glace.** Un trou de sortie connu est exigé. Seule exception : une glace connue à l’arrivée, que la permission `breaking` couvre et dont la durée de cassage est **connue** avec l’objet tenu. Cette durée est le temps appris à terre, multiplié par 25 (`UNDERWATER_SLOWDOWN`, de mémoire). Passage du bord, aller, visée, cassage, retour au trou de départ et marge de remontée doivent tenir ensemble dans `max_dive_seconds`. Durée inconnue : refus `break_time_unknown`, jamais de délai par défaut. Pendant l’appui, le temps du retour reste gardé (`dive_timeout`).
- **Preuve du cassage.** `breaking` nomme la glace attaquée, `broken` celle prouvée cassée : le corps du joueur est relu dans sa case, par la lecture distincte du moteur (`rapids_proven`), y compris après une interruption.
- **Déjà pris sous la glace.** `leave_ice` ne casse que la glace au-dessus du joueur, après relecture de son identifiant. `require_drop` (vrai par défaut) l’interdit : la glace ne donne rien. Pendant ce cassage, air bas et dégât n’arrêtent pas l’appui, car il n’existe pas d’autre sortie connue. À main nue sous l’eau, le cassage réel peut dépasser l’air disponible : **à mesurer avant tout usage**.
- **Distance d’arrêt.** `ice.stopping_distance(vitesse, bloc)` est pure ; B3 l’applique à la marche sur une glace connue (`footing.py`).
- **Air.** Seuils d’A3 : air à 10 ou moins, inconnu ou lu plein après 2 s d’immersion, une seule lecture perdue, dégât ou échéance mettent fin au passage dans une chute ou sous la glace.

### Gardes et tests de B1

Les tests sont dans `tests/test_screen_rapids.py`, sauf ceux marqués ◆, dans `tests/test_rapids.py`.

| Garde | Fichier, fonction | Test |
| --- | --- | --- |
| Eau non vue, bord de chute ou lave près de la ligne ; sortie inconnue ; hors zone | `rapids.py`, `belt_refusal` et `plan_crossing` ; `screen_rapids.py`, `ScreenRapids.cross` | `CurrentTests.test_refusals_press_nothing` |
| Arrivée en biais selon la dérive mesurée | `rapids.py`, `choose_arrival` | ◆ `ArrivalTests.test_a_current_that_forbids_the_straight_line_is_crossed_downstream` |
| Courant trop fort : jamais une arrivée inventée | `rapids.py`, `choose_arrival` ; `screen_rapids.py`, `ScreenRapids._reach` | ◆ `ArrivalTests.test_no_arrival_is_invented_against_a_stronger_current` ; `CurrentTests.test_a_current_too_strong_is_never_a_crossing` |
| Chute trop haute, non vue, sans côté ouvert ou sans sortie connue | `rapids.py`, `plan_fall` | `FallTests.test_refusals_press_nothing` |
| Air bas ou inconnu, dégât, lecture perdue dans la chute | `rapids.py`, `FallMonitor.step` | `FallTests.test_low_air_in_the_fall_leaves_it_by_the_open_side`, `FallTests.test_every_alarm_in_the_fall_leaves_it_by_the_open_side` |
| Avance insuffisante dans la chute | `rapids.py`, `FallMonitor.step` | `FallTests.test_an_obstacle_that_was_not_seen_ends_the_climb` |
| Touche de descente qui bascule | `screen_rapids.py`, `ScreenRapids._sneak_ready` | `FallTests.test_a_sneak_key_that_toggles_is_refused`, `IceTests.test_a_sneak_key_that_toggles_is_refused` |
| Touche de descente encore lue tenue : essais bornés | `screen_rapids.py`, `ScreenRapids._released` | `FallTests.test_sneak_still_read_as_held_only_delays_the_way_out`, `FallTests.test_a_sneak_key_that_never_lets_go_is_reported` |
| Colonne qui aspire connue : évitée | `bubbles.py`, `column_kind` ; `rapids.py`, `belt_refusal` | `BubbleTests.test_a_known_pulling_column_is_avoided` ; ◆ `BubbleTests.test_the_floor_seen_under_seen_water_names_the_column` |
| Poussée inattendue reconnue, colonne quittée | `bubbles.py`, `PushMeter.step` ; `screen_rapids.py`, `ScreenRapids._hold` et `_escape` | ◆ `BubbleTests.test_only_a_speed_the_keys_do_not_explain_is_a_push` ; `BubbleTests.test_an_unexpected_pull_is_recognised_and_left_at_once` |
| Sans eau calme connue : remontée seule | `bubbles.py`, `calm_column` ; `screen_rapids.py`, `ScreenRapids._escape` | `BubbleTests.test_without_calm_water_the_player_only_rises` |
| Colonne qui remonte : fond vu et poussée mesurée | `screen_rapids.py`, `ScreenRapids.ride` | `BubbleTests.test_refusals_press_nothing`, `BubbleTests.test_a_push_that_is_not_measured_ends_with_an_ordinary_rise` |
| Air bas : jamais d’attente dans les bulles | `screen_rapids.py`, `ScreenRapids._ride_stop` | `BubbleTests.test_low_air_never_waits_for_the_bubbles` |
| Trou de sortie connu, passage vu, retour compté | `ice.py`, `plan_under` et `under_time` | `IceTests.test_refusals_press_nothing` ; ◆ `StoppingTests.test_the_way_back_is_counted` |
| Sortie par cassage : durée connue, qui tient dans la plongée | `ice.py`, `plan_under` ; `screen_rapids.py`, `ice_break_time` | `IceTests.test_an_exit_by_breaking_of_unknown_or_too_long_time_is_refused`, `IceTests.test_the_breaking_time_comes_from_the_tool_in_hand` |
| Glace qui ne cède pas : temps du retour gardé | `screen_rapids.py`, `ScreenRapids._under` (`check`) et `_break_ice` | `IceTests.test_ice_that_does_not_break_leaves_time_to_come_back` |
| Air bas ou inconnu, dégât, lecture perdue sous la glace | `screen_rapids.py`, `ScreenRapids._under` (`check`) | `IceTests.test_low_air_under_the_ice_goes_to_the_nearest_hole`, `IceTests.test_every_alarm_under_the_ice_goes_to_a_hole` |
| Permission de cassage existante | `ice.py`, `ice_exit` ; `screen_rapids.py`, `break_refusal` | `IceTests.test_the_ice_is_broken_only_with_the_permission`, `IceTests.test_the_permission_is_the_one_of_the_session` |
| Trou connu préféré au cassage | `ice.py`, `ice_exit` | `IceTests.test_a_known_hole_is_preferred_to_breaking` |
| Seule la glace attendue est attaquée | `screen_rapids.py`, `ScreenRapids._break_ice` | `IceTests.test_another_block_in_sight_is_never_attacked` |
| Distance d’arrêt jamais sous-estimée | `ice.py`, `stopping_distance` | ◆ `StoppingTests.test_the_distance_covers_a_simulated_slide`, `StoppingTests.test_ice_needs_more_room_than_ground_and_an_unknown_block_the_most` |
| Preuve propre à ces capacités, jamais celle des lots de clics | `screen_control.py`, `ScreenControl.effect_proven` | `EngineTests.test_every_label_reaches_its_own_proof` |
| Glace cassée prouvée par la place du joueur, même après une coupure | `screen_rapids.py`, `rapids_proven` | `EngineTests.test_broken_ice_has_its_own_proof`, `EngineTests.test_a_cut_while_breaking_is_reconciled_by_the_place_of_the_player` |
| Internes, hors catalogue | `engine.py`, `Engine.permits` | `EngineTests.test_they_are_internal_only` |

**Coupures.** Arrêt d’urgence et focus perdu (un même test couvre les deux) : tout est relâché, plus aucune touche. Erreur imprévue : tout est relâché et l’issue reste `interrupted`. `follow_fall`, `swim_under_ice` et `leave_ice` ont leur propre sortie de secours, jouée une seule fois (`ScreenRapids._submerged`) : côté ouvert de la chute, trou connu, ou remontée seule si aucun trou n’existe. Les autres capacités s’en remettent à la remontée de `ScreenSwimmer._hold` (A4).

| Garde de l’accord avec A4 | Fichier, fonction | Test |
| --- | --- | --- |
| Aucune remontée du parent avant la sortie de secours d’une chute | `screen_rapids.py`, `ScreenRapids._rise_after` et `_submerged` | `FallTests.test_the_swimmers_own_rise_never_precedes_the_way_out_of_the_fall` |
| De même sous la glace | `screen_rapids.py`, `ScreenRapids._rise_after` et `leave_ice` | `IceTests.test_the_swimmers_own_rise_never_precedes_the_way_out_of_the_ice` |
| Ailleurs, la remontée du parent a lieu | `screen_rapids.py`, `ScreenRapids._rise_after` | `BubbleTests.test_elsewhere_the_swimmers_own_rise_takes_place` |
| Urgence ou focus perdu pendant la sortie d’une chute : rien ne suit | `screen_rapids.py`, `ScreenRapids._submerged` | `FallTests.test_an_interruption_on_the_way_out_of_the_fall` |
| Sans cette remontée dans le parent : aucun effet, aucune erreur | `screen_rapids.py`, `ScreenRapids._rise_after` | `MergeTests.test_without_a_rise_in_the_parent_the_override_does_nothing` |
| Options inconnues et `pitch_gain` transmis au parent | `screen_rapids.py`, `ScreenRapids.__init__` | `MergeTests.test_the_constructor_hands_unknown_options_and_the_pitch_to_the_swimmer` |

| Capacité | Urgence et focus | Erreur imprévue |
| --- | --- | --- |
| `cross_current` | `CurrentTests.test_an_interruption_in_the_current` | `CurrentTests.test_an_error_in_the_current_releases_everything` |
| `follow_fall` | `FallTests.test_an_interruption_in_the_fall` | `FallTests.test_an_error_in_the_fall_still_leaves_it` |
| `leave_pull` | `BubbleTests.test_an_interruption_while_leaving_the_column` | `BubbleTests.test_an_error_while_leaving_the_column_releases_everything` |
| `ride_bubbles` | `BubbleTests.test_an_interruption_while_riding` | `BubbleTests.test_an_error_while_riding_releases_everything` |
| `swim_under_ice` | `IceTests.test_an_interruption_under_the_ice` | `IceTests.test_an_error_under_the_ice_still_goes_to_a_hole` |
| `leave_ice` | `IceTests.test_an_interruption_while_breaking` | `IceTests.test_an_error_while_breaking_releases_everything` |

**À qualifier**, aucune valeur mesurée : `RapidsLimits`, `IceLimits`, `SLIPPERINESS`, `REACTION`, les bornes de `bubbles.py` (`SETTLE`, `WINDOW`, `EXPECTED`) et celles en tête de `screen_rapids.py`. Les poussées de `tests/rapids_sim.py` sont écrites de mémoire.

## B2 : lave, marge et réaction d’urgence

**Simulation seulement** : rien n’a été essayé dans Minecraft. Décisions pures dans `src/minecraftia/lava.py`, exécution dans `runtime/screen_fire.py`. B3 fait appeler la réaction par les buts et les trajets, et applique la marge à la marche.

### Marge (LAV-01)

`lava.lava_refusal` est la seule règle, commune à la marche, à la nage et au bateau. `water_map.near_lava` l’applique : la nage et la plongée l’ont donc sans changement de leur code.

| Motif | Case refusée |
| --- | --- |
| `lava_near` | Lave connue dans la case ou une voisine, diagonales comprises (`LAVA_MARGIN` = 1). |
| `lava_doubt` | Fluide inconnu à deux cases au plus d’une lave connue (`DOUBT_MARGIN` = 2), ou case voisine d’une case douteuse qui touche la lave. |

Un bloc plein connu n’est pas douteux, à condition de fournir la carte du terrain. `near_lava` ne l’a pas : il refuse alors aussi un sol proche de la lave, et ne voit pas le doute d’une voisine **jamais vue**. Les trajets (B3) appellent `margin_refusal(terrain, fluides, cases)`, qui juge les deux.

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

**Respiration.** `leave_water`, `stay_afloat`, `look_afloat` et les sorties de B1 (`leave_pull`, `leave_ice`, `ride_bubbles`) ne sont refusées par `fire_first` que si le joueur est lu dans la lave ou le feu et dans aucune eau vue. Un contact seulement retenu ne les retient jamais, même si `in_water` est inconnu. Elles passent aussi devant l’effet en attente d’`escape_fire` et devant ceux que la fuite a laissés.

**La session ne se fige pas :**

- `no_safe_ground`, `margin_ground`, `no_known_water`, `path_refused`, `legs_spent`, `out_of_zone`, raccourci ou réglages de souris inconnus : la réaction cède sa priorité **tant que rien de nouveau n’est lu**. L’appelant peut alors chercher un sol ou de l’eau. Est nouveau (B5) :
  - une case apprise par les cartes ;
  - un contact relu **ailleurs**, dans une colonne `(x, z)` où la réaction n’a pas encore échoué avec ces cartes. Les trajets se cherchent depuis la colonne du joueur : dans la même, la réponse serait la même. S’enfoncer dans la lave ne change donc pas de place ;
  - un contact relu **après une lecture sans contact**, même au même endroit.
- La priorité rendue le reste jusqu’à la réaction suivante. Les nouveaux contacts la rendent trois fois au plus (`FIRE_RENEWALS`) tant que les cartes ne changent pas et que le joueur est tenu pour en feu ; ensuite elle reste cédée. Entre deux colonnes déjà essayées, elle n’est pas rendue. L’extinction ou l’expiration du contact efface ce compte.
- Une lecture manquée (position illisible, menu, autre dimension) n’est ni un contact ni une sortie. À bord d’un bateau, un nouveau contact ne rend rien : la réaction y est impossible (B3).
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
| Sorties vers l’air, celles de B1 comprises : jamais retenues par un contact seulement retenu | `screen_fire.py`, `fire_alert` | F `BreathingTests.test_no_way_back_to_the_air_is_held_by_a_contact_that_is_only_kept` |
| Eau vue à côté de lave vue | `screen_fire.py`, `fire_alert` | F `BreathingTests.test_seen_lava_beside_seen_water_does_not_hold_the_breathing` |
| Contact expiré | `screen_fire.py`, `fire_alert` | F `BreathingTests.test_an_expired_contact_holds_nothing` |
| Réaction impossible : priorité cédée | `screen_fire.py`, `run_fire` | F `BreathingTests.test_a_reaction_that_cannot_run_gives_way` |
| Sans issue : priorité cédée, cartes inchangées | `screen_fire.py`, `fire_alert` | F `EngineTests.test_it_gives_way_only_while_the_maps_offer_nothing_more` |
| Contact relu dans une autre colonne : priorité rendue, jusqu’à la réaction | `screen_fire.py`, `_gives_way` | F `NewContactTests.test_a_contact_read_in_another_column_gives_the_priority_back` |
| Contact relu après une lecture sans contact : priorité rendue | `screen_fire.py`, `_gives_way`, `watch_fire` ; `screen_control.py`, `ScreenControl.observe`, `proof_after`, `observe_parked` | F `NewContactTests.test_a_contact_read_after_a_reading_without_contact_gives_the_priority_back`, `test_a_way_out_read_without_any_request_counts` |
| Sortie vue par la lecture qui suit une ouverture : comptée, lecture inchangée, aucune entrée | `screen_control.py`, `ScreenControl.observe` ; `screen_fire.py`, `watch_fire` | F `NewContactTests.test_a_way_out_read_right_after_an_opening_counts` |
| Même contact, même colonne : priorité toujours cédée | `screen_fire.py`, `_gives_way` | F `NewContactTests.test_the_same_contact_never_gives_it_back` |
| Lecture manquée, menu encore ouvert compris : ni contact ni sortie | `screen_fire.py`, `_situated` | F `NewContactTests.test_a_missed_reading_is_neither_a_contact_nor_a_way_out`, `test_a_menu_still_open_after_an_opening_is_a_missed_reading` |
| Va-et-vient entre deux colonnes : une réaction dans chacune | `screen_fire.py`, `_note_end` | F `NewContactTests.test_a_player_going_back_and_forth_between_two_columns_reacts_once_in_each` |
| Entrées et sorties, colonnes toujours nouvelles : bornées | `screen_fire.py`, `_gives_way` (`FIRE_RENEWALS`) | F `NewContactTests.test_a_player_going_in_and_out_reacts_a_bounded_number_of_times`, `test_ever_new_columns_are_bounded_too` |
| Priorité rendue : réaction impossible, elle cède encore | `screen_fire.py`, `run_fire` | F `NewContactTests.test_a_reaction_that_cannot_run_gives_way_again_after_each_new_contact` |
| Priorité rendue : respirer d’abord | `screen_fire.py`, `fire_alert` | F `NewContactTests.test_breathing_in_seen_water_still_comes_first` |
| Priorité rendue : urgence et focus, rien ne suit | `screen_swim.py`, `ScreenSwimmer._hold` | F `NewContactTests.test_a_stop_or_a_lost_focus_during_the_reaction_given_back_sends_nothing_more` |
| Nouveau contact à bord : rien n’est rendu | `screen_fire.py`, `_gives_way` | `test_lava_engine.py`, `SeatedFireTests.test_a_new_contact_aboard_never_gives_the_priority_back_to_a_reaction_that_cannot_run` |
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

## B3 : lave, glace et eaux difficiles dans les trajets

**Simulation seulement** : rien n’a été essayé dans Minecraft. Décisions pures dans `lava_bridge.py` (passage de blocs), `footing.py` (glace) et `travel.py` ; enchaînement dans `travel_run.py` (`Crossing`) et `goals.py`. Aucun format de but ne change. Sans lecture des fluides, ou sans lave connue, la carte suivie par la marche est exactement celle du terrain.

### Marge à pied, à la nage et en bateau (LAV-01)

`lava.margin_refusal` juge les pieds et la tête de chaque colonne à pied (`DryTerrain`), la case d’eau et celle du dessus à la nage et en bateau (`in_lava_margin`). Une voisine jamais vue qui touche une lave connue suffit à refuser. Le backend rejuge la marge avant les touches de `walk_segment` et `step_segment`. Seules les colonnes que le corps occupe déjà en sont dispensées : on sort de la marge, on n’y entre pas.

### Passage de blocs (LAV-02)

1. Un détour connu l’emporte toujours. Le passage n’est cherché que si aucun trajet n’existe.
2. Il est droit, à la hauteur des pieds, d’un sol hors de la marge à un autre : 6 blocs posés et 12 colonnes au plus. C’est la seule exception à la marge. Corps, tête et voisines à hauteur du corps doivent être prouvés sans lave ni doute.
3. L’objet est mis en main hors de la marge. Puis, pour chaque case : marche accroupie jusqu’au bord (`walk_segment` avec `edge`), une pose par `place_block`, sa preuve, et seulement ensuite un pas sur ce bloc.
4. Bloc non posé ou bord non atteint : retour accroupi sur les blocs prouvés, aucun second passage pour ce but. Pose incertaine : le but s’arrête, joueur immobile, sans autre entrée.

La permission `placing` est demandée pour l’objet et pour chaque case, puis revérifiée à chaque pose. Un bloc inflammable, qui tombe, ou qui n’est pas un appui plein est écarté. Le motif d’un refus est dans `detail` : `placing_not_permitted`, `placing_not_offered`, `no_blocks`, `no_proven_passage`, `night`, `budget`, ou celui de la pose. La case demandée par le but (lave à puiser, par exemple) n’est jamais couverte. Le compte rendu gagne `lava_passages` : départ, arrivée, objet, cases posées, issue. Les blocs restent en place.

**Accroupi pendant la pose.** Chaque pose du passage suit le chemin des appuis interactifs, même contre un bloc plein : `key.sneak` est pressée avant `key.use`, tenue pendant l’impulsion, puis relâchée, échec compris. La visée vaut pour l’œil debout, que F3 prouve, et pour l’œil abaissé. Entre la marche et cette impulsion, pendant que le regard tourne, aucune touche n’est tenue : le joueur, immobile, est porté par le bord.

« S’accroupir » qui bascule (`sneak_toggled`), réglage non lu (`sneak_mode_unknown`) ou touche non liée (`sneak_unavailable`) : le passage est refusé avant son premier pas. Les poses de `place_blocks` et du pilier ne changent pas, ni le catalogue de la manageuse : le paramètre `sneak` n’est admis que pour un pas interne.

### Urgence (LAV-03)

Un pas refusé par `fire_first` n’a rien pressé : le but mène `escape_fire`, situe le joueur, puis reprend la même phase, trajet recalculé. Si un pas s’arrête alors qu’un contact est prouvé, la réaction passe aussi d’abord. Le but continue ensuite pour un déplacement ; pour une action qui change le monde, il s’arrête avec son motif, sans la refaire. Trois réactions au plus par but, puis `hazard`. Arrêt d’urgence et focus perdu : aucune réaction. La mise au sec, elle, n’est jamais détournée.

**Joueur assis dans le bateau.** Règle retenue :

| Capacité | Joueur en feu |
| --- | --- |
| `sail_segment`, `leave_boat` | Jamais retenues à bord : naviguer puis descendre est la seule issue. |
| `escape_fire` | Refusée à bord (`aboard`), sans entrée : ses touches dirigeraient le bateau. |
| `recover_boat` | Attend à terre que la réaction soit menée. |

Le trajet vise alors la berge la plus proche, avant le but. L’eau vue sous la coque n’éteint rien : le contact reste retenu. Huit pas interrompus par le feu au plus. Sans aucune berge accessible, le but s’arrête avec le joueur assis et `in_boat` à `true`.

### Glace (DIF-03)

Sur une glace **connue**, la marche est accroupie. L’avance est relâchée quand la distance d’arrêt de la vitesse **lue** (`ice.stopping_distance`) atteint l’arrivée, et Maj reste tenue jusqu’à l’arrêt constaté. Au bord d’un vide ou de l’eau, le jeu retient un joueur accroupi. Il ne le retient pas devant la marge d’une lave ou un bloc dangereux : le tronçon est alors raccourci, sinon refusé (`ice_slide_hazard`). Une marche d’un bloc se franchit debout : elle n’arrive sur la glace que si toute la distance d’arrêt est libre (`ice_landing`).

### Rapides, chutes et bulles (DIF-01, DIF-02)

- **Chute** : arête du trajet seulement si `follow_fall` est offerte et si `plan_fall` l’admet. Manquée une fois, aucune autre pour ce but.
- **Courant** : un tronçon arrêté par la dérive est retenté une fois par `cross_current`, si `plan_crossing` l’admet. Sinon la colonne est évitée.
- **Bulles** : une colonne connue pour aspirer est évitée, à la nage et en bateau. Le joueur qui s’y trouve la quitte d’abord (`leave_pull`), sans jamais traverser la marge d’une lave. `ride_bubbles` ne sert qu’à un joueur dont la tête est sous l’eau.

### Gardes et tests de B3

Tests : **L** = `tests/test_lava_travel.py`, **H** = `tests/test_hard_travel.py`, **M** = `tests/test_lava_engine.py`, **D** = `tests/test_travel_delegate.py` (but confié par `delegate`). Écrits pour échouer si la garde disparaît ; aucun retrait effectif n’a été exécuté.

| Garde | Fichier, fonction | Test |
| --- | --- | --- |
| Marge à pied, détour | `travel.py`, `DryTerrain._margin` | L `MarginTests.test_no_walk_enters_the_margin_even_when_the_way_is_longer` |
| Case douteuse près de la lave | `travel.py`, `DryTerrain._margin` | L `MarginTests.test_a_doubtful_cell_near_known_lava_is_never_walked` |
| Sortir de la marge reste possible | `travel.py`, `walker_view` | L `MarginTests.test_the_columns_of_the_body_may_be_left` |
| Voisine jamais vue, à la nage | `swim.py`, `line_refusal` | L `MarginTests.test_a_swimmer_keeps_away_from_a_neighbour_never_seen_beside_lava` |
| Marge sans nage offerte | `travel_run.py`, `Crossing.next` | L `MarginTests.test_the_backend_without_swimming_keeps_the_margin_too` |
| Marge rejugée avant les touches | `screen_control.py`, `ScreenControl._walk` | M `BackendWalkTests.test_a_walk_into_the_margin_is_refused_before_any_key` |
| Détour préféré au passage | `travel_run.py`, `Crossing.next` | L `PassageTests.test_a_way_round_is_preferred_and_nothing_is_placed` |
| Chaque bloc prouvé avant d’y marcher | `travel_run.py`, `Crossing._cross_lava` | L `PassageTests.test_two_blocks_are_placed_from_the_edge_each_before_it_is_walked` |
| Permission, blocs, pile suffisante | `screen_goals.py`, `passage_blocks` ; `lava_bridge.py`, `Bridge` | M `PassageBlockTests` ; L `PassageTests.test_a_refusal_carries_its_reason`, `test_the_permission_of_each_cell_is_asked` |
| Temps suffisant avant de s’engager | `travel_run.py`, `Crossing._bridge` | L `PassageTests.test_too_little_time_left_starts_no_passage` |
| Bloc absent : retour | `travel_run.py`, `Crossing._turn_back` | L `PassageTests.test_a_block_that_is_not_proven_sends_the_player_back` |
| Pose incertaine, urgence, focus : rien ne suit | `travel_run.py`, `Crossing._passage_act` | L `PassageTests.test_an_uncertain_placement_ends_the_goal_without_another_input`, `test_an_emergency_stop_on_the_passage_sends_nothing_more` |
| Colonnes et voisines prouvées | `lava_bridge.py`, `column_kind`, `carries` | L `PassageRuleTests` |
| Accroupi à chaque pose du passage, et à elles seules | `travel_run.py`, `Crossing._cross_lava` ; `block_place.py`, `place_block` (`sneaking`) ; `engine.py`, `INTERNAL_PARAMETERS` | L `PassageTests.test_two_blocks_are_placed_from_the_edge_each_before_it_is_walked` ; M `EdgePlaceTests.test_sneak_is_down_when_the_block_is_placed_from_the_edge`, `test_only_an_internal_step_may_ask_for_it` |
| « S’accroupir » qui bascule ou non lu : refus avant de s’engager | `screen_control.py`, `ScreenControl.sneak_refusal` ; `screen_goals.py`, `passage_blocks` | M `EdgePlaceTests.test_a_sneak_key_that_toggles_or_is_unread_is_refused`, `PassageBlockTests` ; L `PassageTests.test_a_refusal_carries_its_reason` |
| Urgence ou focus perdu pendant la pose : tout relâché, rien ne suit | `screen_control.py`, `ScreenInputs.run` | M `EdgePlaceTests.test_a_stop_or_a_lost_focus_during_the_pulse_releases_everything` |
| Marche du passage accroupie, rejugée | `lava_bridge.py`, `edge_refusal` ; `ScreenControl._walk` | M `BackendWalkTests.test_the_edge_of_a_passage_is_reached_crouched_and_only_on_proven_columns` |
| Réaction puis même but | `goals.py`, `GoalRun._flee` ; `travel_run.py`, `Crossing.escape` | L `EscapeTests` |
| Réactions bornées | `travel_run.py`, `Crossing.escape` | L `EscapeTests.test_the_reactions_are_bounded` |
| À bord : descendre permis, réaction refusée, contact gardé | `screen_fire.py`, `fire_alert`, `run_fire` | M `SeatedFireTests` |
| À bord : berge la plus proche d’abord | `travel_run.py`, `Crossing._sail` | L `SeatedTests` |
| Distance d’arrêt sur la glace | `footing.py`, `IceMonitor` ; `screen_walk.py`, `ScreenWalker.walk` | H `IceWalkTests` ; M `BackendWalkTests.test_known_ice_is_walked_crouched_with_its_stopping_distance` |
| Glissade vers un danger | `footing.py`, `slide_refusal` | H `IceWalkTests.test_no_walk_ends_where_the_slide_would_reach_the_margin_of_lava` ; M `BackendWalkTests.test_a_slide_towards_the_margin_is_refused` |
| Arrivée sur la glace | `footing.py`, `landing_refusal` | H `IceWalkTests.test_a_step_onto_ice_needs_the_whole_stopping_distance` |
| Chute admise seulement | `travel.py`, `_Graph._fall` | H `FallTripTests` |
| Colonne qui aspire évitée, quittée hors de la marge | `bubbles.py`, `known_pulls`, `calm_column` | H `BubbleTripTests`, `HardWaterTests.test_a_known_pull_under_the_player_is_left_first` |
| Courant : un essai admis | `travel_run.py`, `Crossing._through_current` | H `HardWaterTests` |
| Voisine jamais vue, en bateau | `sail.py`, `lane_refusal` | L `MarginTests.test_a_boat_keeps_away_from_a_neighbour_never_seen_beside_lava` |
| Remontée par les bulles : seulement offerte, tête sous l’eau, hors de la marge | `travel_run.py`, `Crossing._hard_water` ; `dive.py`, `ascent_refusal` | H `HardWaterTests.test_a_head_under_water_rides_known_lifting_bubbles_only_if_offered`, `BubbleTripTests.test_no_rise_by_the_bubbles_in_the_margin_of_lava` |
| Comptes rendus `boat` et `fire` rendus au but d’une sous-mission | `sub_missions.py`, `SubMissionMixin.goal_performer` | D `DelegatedTravelTests` |
| Pas resté incertain, clos après la fuite | `screen_goals.py`, `ScreenGoalEnv.propose`, `reconcile` | D `DelegatedTravelTests.test_a_walk_cut_by_the_lava_is_closed_after_the_escape` |

### Limites de B3

- Le passage exige que les cases du corps soient **lues** sans fluide, sur ses côtés aussi. Aucun regard n’est encore dirigé vers elles : en jeu, un passage peut être refusé faute de lectures.
- Un but qui s’arrête ou qu’on annule au milieu d’un passage laisse le joueur debout sur le dernier bloc prouvé.
- Une colonne entière du trajet peut être refusée parce qu’une voisine de la lave n’a jamais été vue. Le joueur n’est pas mené la regarder.
- Aucun trajet ne passe **sous** la glace : `swim_under_ice` et `leave_ice` restent sans appelant.
- Une glace inconnue de la carte n’est pas reconnue : le sol inconnu garde la marche accroupie ordinaire.
- Le seau d’eau relève de la livraison C.

**À qualifier** : bornes de `lava_bridge.py`, dont le débord au bord (`OVERHANG`), `ICE_STOP_SECONDS`, `SPEED_WINDOW`, `MAX_ESCAPES`, `MAX_SEAT_BURNS`, `PASSAGE_MARGIN`.

## A6 : ce qui est livré

Partiel : simulation seulement. Décisions pures dans `src/minecraftia/sail.py`, exécution dans `runtime/screen_sail.py` (`ScreenSailer`, sur le circuit de `ScreenBoater`), choix du moyen dans `travel.py`, enchaînement dans `travel_run.py`. Les deux capacités sont **internes**.

| Capacité | Départ | Issue réussie |
| --- | --- | --- |
| `sail_segment {to: [x, z]}` | Assis dans le bateau de la session ; 16 blocs au plus ; eau de surface vue sous le bateau et à 0,35 bloc de chaque côté | `arrived` : relu assis, à un bloc du centre visé, ou contre la berge connue au ras de l’eau que touche la case |
| `recover_boat` | À terre ou dans l’eau, à 3 blocs du bateau posé et prouvé par la session ; barre rapide lue | `recovered` : un bateau de plus dans la barre rapide |

**Navigation.** F3 ne donne que le regard : le cap est celui du **déplacement** des 0,3 dernières secondes. Une courte impulsion de `key.forward` le révèle, `key.left` ou `key.right` le corrige, puis il est mesuré de nouveau. Au-delà de 35° d’écart, le bateau s’arrête d’abord. L’avance est relâchée assez tôt pour que l’élan finisse au but. Contre une berge, l’arrêt vise 0,95 bloc du bord : `leave_boat` y mène.

**Arrêts.** Touches relâchées, joueur assis : `no_progress` (avance ou approche perdue), `heading_lost`, `height_changed`, `off_lane`, `out_of_zone`, `damage`, `low_health`, `unreadable`, `timeout`. Le joueur est ensuite relu : tombé à l’eau, le motif est `fell_in_water` et `in_water` vaut `true`.

**Reprise.** Chaque clic de `key.attack` suit une lecture qui montre l’entité attendue, visée à sa dernière place connue ou à un bloc de là ; 20 clics au plus. Deux places possibles : `ambiguous_boat`, aucun coup. Bateau disparu sans objet revenu : `item_missing` ; la demande suivante ne fait que relire la barre. L’appelant suit un bateau qui a dérivé : entrée dans l’eau, nage, nouvelle demande, 6 au plus et à 8 blocs au plus. En échec, le bateau est laissé, `boat_left` donne `{item, at}` et le trajet continue.

**Après une interruption.** La réconciliation relit bateau, eau ou sol par deux lectures concordantes, sans entrée. `in_boat` et `in_water` restent `null` si rien ne se prouve. Le bateau de la session ne vit qu’en mémoire : après un redémarrage il n’y en a plus, donc `no_session_boat` et aucun coup. Une issue de descente incertaine (`leave_unproven`) est réconciliée aussitôt, puis suivie de `leave_water` ou `stay_afloat`.

**Choix du moyen.** Le même graphe reçoit des nœuds « à bord ». Le bateau coûte 22 s fixes (tenir et poser 6, monter 3, accoster et descendre 5, reprendre 8), puis environ 0,44 s par bloc, contre 15 s puis 0,78 s par bloc à la nage. Il l’emportait donc au-delà d’une vingtaine de blocs. **Depuis C5, C6 et C9, le coût fixe est de 27,1 s et le seuil d’une trentaine de cases** ([C6](#c6--bateau-fabriqué-pendant-un-trajet-bateau-à-coffre-repris)). Il ne sert que sur de l’eau entièrement vue, s’il est lu dans la barre rapide ou dans le dernier inventaire complet, ou si `move_to` vient de le fabriquer. Le trajet est recalculé après chaque pas, bateau perdu compris.

### Embarquement refusé pendant un trajet

Corrigé par C10, simulation seulement. `board_boat` peut être refusé sans appui à cause du bloc derrière la coque (C9). La suite dépend du motif :

| Motif | Second essai |
| --- | --- |
| `interactive_target`, `target_doubtful` | Jamais de la même colonne : le regard y retrouve le même bloc. Le trajet monte d’une autre colonne **connue** praticable, hors danger et à portée du bateau. S’il n’y en a pas, ou si un trajet sans bateau est plus rapide, le bateau est abandonné aussitôt. |
| `target_unread` | **Un seul, sur place.** Une lecture peut manquer une fois (image en cours de changement, ligne cachée un instant), rien n’a été pressé, et changer de place ne la rendrait pas plus lisible. |
| Autre motif connu (`not_boarded`…) | Un seul, sur place, comme avant C10. |

**Bornes.** Deux embarquements non réussis au plus par but (`MAX_BOAT_FAILURES`), un seul si une pose ou un tronçon a déjà manqué. Deux pas demandés au plus pour gagner l’autre place (`MAX_BOARD_MOVES`), refusés ou non. Même état, même choix.

**Bateau abandonné.** Il n’est plus employé par ce but. S’il a été posé par ce but, il est repris par `recover_boat` avant que le trajet reparte ; sinon `boat_left` donne sa place.

**Plus aucun trajet.** Avant l’arrêt, `Crossing._salvage` tente de reprendre le bateau que ce but a posé, avec les conditions habituelles : portée, 30 s restantes, coffre lu vide, aucun passager. Sinon `boat_left` donne sa place. Le motif d’arrêt d’origine reste rendu, quelle que soit la durée de la reprise.

- **Rien n’est tenté** si le joueur brûle ou n’est pas prouvé hors de l’eau, si un effet est incertain, ou après un arrêt d’urgence, une perte de focus ou une annulation. Santé sous le seuil : aucun coup.
- **Joueur en feu** : la réaction au feu est menée, puis le but s’arrête ; le bateau est signalé, sans nouvelle tentative.
- **Pas de poursuite** : un bateau hors de portée n’est pas rejoint à la nage, contrairement à une reprise en cours de trajet.
- **Reprise devenue incertaine** : relue, jamais redemandée.
- **Exceptions au motif d’origine** : arrêt d’urgence, focus perdu, effet resté incertain ou menu du coffre resté ouvert pendant la reprise. Ce motif plus grave est rendu, et `no_trip` garde l’absence de trajet.

**Limites.**

- Une **pose** refusée pour le bloc visé est toujours retentée de la même place, une fois : C10 ne traite que l’embarquement.
- Une place voisine peut montrer le même bloc : le second refus fait alors abandonner le bateau.
- Un bateau de la session que ce but n’a pas posé est signalé, pas repris.
- Les autres arrêts (temps écoulé, marches refusées à répétition) ne tentent pas la reprise : le bateau est signalé.

Tests dans `tests/test_travel_refused_boat.py`. Écrits pour échouer si la garde disparaît ; aucun retrait effectif n’a été exécuté.

| Garde | Où | Test |
| --- | --- | --- |
| Second essai d’une autre place | `Crossing._launch`, `_fleet` ; `travel._Graph._launch` | `RefusedBoardingTests.test_the_second_try_is_made_from_another_known_place`, `test_a_second_refusal_gives_the_boat_up` |
| Autre place bouchée ou inconnue : abandon immédiat | `travel._Graph._launch` ; `Crossing._give_boat_up` | `test_without_another_proven_place_the_boat_is_given_up_at_once` |
| `target_unread` : un seul essai de plus, sur place | `Crossing._launch` (`SAME_AIM`) | `test_an_unread_aim_is_tried_once_more_from_the_same_place` |
| Pas vers l’autre place bornés, ou impossibles | `Crossing._give_boat_up`, `next` | `test_the_way_to_another_place_is_bounded`, `test_no_clear_way_to_another_place_gives_the_boat_up` |
| Reprise avant l’arrêt, pour chaque motif et de nuit | `Crossing.next`, `_salvage` | `NoOtherTripTests.test_the_boat_is_taken_back_before_the_goal_stops`, `test_a_night_that_closes_the_crossing_does_not_leave_the_boat` |
| Motif d’origine, temps restant | `Crossing._salvage`, `_recover` | `test_the_first_reason_is_kept_however_long_the_recovery_takes`, `test_too_little_time_left_leaves_the_boat` |
| Hors de portée : signalé, jamais suivi | `Crossing._recover` (`follow`) | `test_a_boat_out_of_reach_is_told_and_never_followed` |
| Coffre non prouvé vide, passager : aucun coup | `Crossing._recover` | `test_a_chest_not_proven_empty_is_never_struck`, `test_a_boat_with_a_rider_is_never_struck` |
| Feu, eau, santé : le joueur d’abord | `Crossing._salvage` | `test_a_burning_player_is_made_safe_first`, `test_a_player_fallen_in_the_water_is_led_ashore`, `test_a_low_health_leaves_the_boat_and_keeps_the_reason`, `test_nothing_is_tried_for_a_player_not_proven_safe_or_after_a_stop` |
| Urgence, focus, effet incertain, annulation | `Crossing.next`, `_salvage` | `test_an_emergency_stop_or_a_lost_focus_sends_nothing_more`, `test_an_uncertain_recovery_is_never_asked_again`, `test_a_cancelled_goal_sends_nothing_for_the_boat` |

### Gardes et tests d’A6

Tests : **S** = `tests/test_screen_sail.py`, **T** = `tests/test_travel_boat.py`. Écrits pour échouer si la garde disparaît ; aucun retrait effectif n’a été exécuté.

| Garde | Où | Test |
| --- | --- | --- |
| Eau vue et marge de chaque côté, lave, bloc, longueur | `sail.lane_refusal` | S `LaneTests`, `SailTests.test_refusals_press_nothing` |
| Cap du déplacement, jamais du regard | `sail.Helm` | S `HelmTests`, `SailTests.test_the_gaze_does_not_steer` |
| Arrêt d’où `leave_boat` mène à la berge | `sail.dock_point`, `Helm.reached` | S `LaneTests`, `SailTests.test_a_boat_stops_against_the_far_bank_and_the_player_lands` |
| Avance perdue, cap perdu | `ScreenSailer._steer` | S `SailTests.test_a_hidden_obstacle_stops_the_boat`, `test_a_boat_that_does_not_answer_the_helm_is_stopped` |
| Hauteur, zone, dégât, lecture perdue | `ScreenSailer._see` | S `SailTests.test_a_player_thrown_out_is_read_again_in_the_water`, `test_leaving_the_zone_a_damage_or_a_blind_reader_stop_everything` |
| Seul le bateau de la session, à sa place, à portée | `ScreenSailer.recover`, `_spot` | S `RecoverTests.test_refusals_strike_nothing`, `test_two_boats_beside_the_known_place_are_not_told_apart` |
| Une lecture avant chaque coup, coups bornés | `ScreenSailer._break` | S `RecoverTests.test_every_strike_follows_a_reading_that_still_shows_it`, `test_strikes_are_bounded` |
| Un bateau de plus en inventaire | `sail.gained` | S `HelmTests.test_one_more_boat_in_slots_read_twice`, `RecoverTests` |
| Urgence, focus : rien ne suit ; relecture seule | `ScreenSailer._reread`, `_collected` ; `Crossing._boat_act` | S `SailTests`, `RecoverTests` ; T `test_an_emergency_stop_or_a_lost_focus_aboard_sends_nothing_more` |
| Bateau d’un processus précédent jamais frappé | `ScreenSailer.recover` | S `EngineTests.test_a_boat_of_a_previous_process_is_never_struck` |
| Durées comparées, réponse déterministe | `travel._Graph` | T `ChoiceTests` |
| Bateau perdu, laissé, suivi, embarquement manqué | `Crossing._sail`, `_recover`, `_follow` | T `FerryTests` |
| Descente non prouvée : réconciliée, puis sortie | `Crossing._boat_act`, `save` | T `test_an_unproven_exit_is_reconciled_at_once_then_the_player_leaves_the_water`, `test_an_exit_never_settled_still_leads_ashore` |

### Limites d’A6

- Un autre bateau de la même entité, venu à moins d’un bloc de la dernière place connue après le départ du nôtre, ne s’en distingue pas.
- Un objet rangé hors de la barre rapide n’est pas vu : la reprise est alors `item_missing`.
- Un bateau que le jeu tourne avec le regard du joueur n’est pas simulé.
- Après trois échecs à bord, le but s’arrête (`drift`) avec le joueur assis : `in_boat` vaut `true`.
- Un joueur assis au démarrage dans un bateau inconnu de la session n’est pas reconnu comme tel : aucun trajet, aucune entrée.

## Conception commune de la livraison A

| Tâche | Modules | Capacités ou but | Règles principales |
| --- | --- | --- | --- |
| A1 carte | `water_map.py`, `water_config.py` | aucune ; clé `water` | L’eau n’est crue que lue. Berge de retour sans aucun doute. |
| A2 nage, A8 sortie | `swim.py`, `runtime/screen_swim.py` | `swim_segment`, `enter_water`, `leave_water`, `stay_afloat` | Ligne droite entre cases d’eau vues, tête hors de l’eau. Sortie : 3 essais, 3 berges au plus, puis `exit_failed`. |
| A3 plongée | `dive.py`, `air_watch.py`, `runtime/screen_dive.py` | `dive_to {to: [x, y, z]}` | Remontée connue avant de plonger ; aller et remontée ≤ `max_dive_seconds`. |
| A4 but et trajets | `travel.py`, `travel_run.py`, `move_run.py` | but `move_to {at, seconds?}` ; `look_afloat` | Le but ne nomme aucun moyen. Choix revu après chaque pas. Même calcul pour `find`, `harvest`, `collect_drops`, `place_blocks`, `craft`, `smelt`. |
| A5 bateau | `boat.py`, `runtime/screen_boat.py` | `place_boat {at}`, `board_boat`, `leave_boat` | Objets `*_boat` et `*_raft`. Un seul `key.use` par pose. |
| A6 navigation | `sail.py`, `runtime/screen_sail.py` | `sail_segment {to: [x, z]}`, `recover_boat` | Cap déduit du déplacement. Seul le bateau posé par la session est repris. |
| A7 | documentation | aucune | Documentation et procédure d’essai. |

La plongée (`dive_to`) n’est appelée par aucun but ni trajet.

**Arrêt dans l’eau (EAU-07).** Tout arrêt ordinaire déclenche une remontée **bornée**. Arrêt d’urgence ou perte de focus : toutes les touches sont relâchées, aucune entrée de remontée n’est envoyée, et `in_water` est signalé.

**Air (EAU-06).** `screen_vitals` conclut « air plein » quand aucune bulle n’est dessinée, ce qui est aussi l’affichage à 0 d’air. Après 2 s d’immersion, un air lu à 20 vaut donc **inconnu** ; `air_watch.py` porte cette règle sans modifier `screen_vitals`.

### Raccordements

La carte des fluides de la session (`ScreenControl.fluids`) est alimentée par les lectures complètes de `scan_area` et de `look_afloat`. `engine.py` déclare et prouve les capacités, toutes **internes** ; `mcp.py` ne publie que le schéma du but `move_to`. `mc.py json --screen` et `mcp --screen` les rendent exécutables par les buts, et lisent la clé `water`.

Un backend sans lecture des fluides garde l’ancien comportement : `Crossing.next` rend alors exactement le pas de `route.next_move`. Les capacités restent hors du catalogue de la manageuse.

## Motifs d’arrêt de `move_to`

Fin `succeeded`, ou `blocked` avec l’un de ces motifs :

| Motif | Sens |
| --- | --- |
| `no_route` | Aucun trajet permis sur ce qui est connu. |
| `drift` | Dérive non compensée, sans autre trajet ni berge proche. |
| `exit_failed` | Sortie de l’eau manquée après les essais et les autres berges. |
| `low_air` | Air au seuil ou inconnu en plongée. |
| `low_health` | Santé sous le seuil de `survival`. |
| `hazard` | Lave ou autre danger sur le trajet : joueur près de la lave après la mise au sec, réactions au feu épuisées, passage de blocs quitté, empêché ou refusé au retour. |
| `budget_exhausted` | Temps accordé écoulé. |

Un passage de blocs refusé avant le premier pas laisse le but sans trajet ; le motif du refus est dans `detail` ([B3](#b3--lave-glace-et-eaux-difficiles-dans-les-trajets)). Les passages tentés sont dans `lava_passages`.

Le compte rendu ajoute `in_water`, `in_boat`, les modes utilisés et le bateau laissé sur place.

S’y ajoutent les arrêts communs à tous les buts (`stopped`, `focus_lost`, `observation_unavailable`, `unexpected_screen`, `low_food`, `vitals_unknown`). Un effet resté non réconcilié rend `uncertain`.

Motifs des capacités internes, dans le champ `swim` ou `boat` :

| Famille | Motifs d’arrêt ou de refus principaux |
| --- | --- |
| Nage | `unreadable`, `stale`, `out_of_zone`, `damage`, `low_health`, `health_unknown`, `low_air`, `air_unknown`, `head_under`, `not_surfaced` (sûreté) ; `off_course`, `heading_lost`, `end_missed`, `look_unaligned`, `path_blocked`, `drift`, `timeout` ; `exit_failed`, `lava_near`, `bank_hazard`, `bank_unproven` |
| Plongée | refus de [A3](#a3--ce-qui-est-livré) ; `dive_timeout`, `dive_overrun`, `target_missed`, `off_column`, `modifiers_held` |
| Bateau | `target_unread`, `interactive_target`, `target_doubtful`, `place_absent`, `place_unproven`, `water_unconfirmed`, `not_boarded`, `board_unproven`, `bank_too_far`, `no_known_bank`, `still_seated`, `on_boat`, `leave_unproven` |
| Navigation et reprise | `no_progress`, `heading_lost`, `height_changed`, `off_lane`, `fell_in_water`, `not_broken`, `item_missing`, `ambiguous_boat`, `boat_not_found`, `out_of_reach` |
| Courant et chute (B1) | `current_too_strong`, `belt_unknown`, `fall_on_belt`, `hazard_on_path`, `pull_on_path`, `no_known_exit`, `not_a_fall`, `fall_too_high`, `ascent_unknown`, `no_side_exit`, `unseen_on_path`, `dive_too_long`, `left_column`, `path_blocked` |
| Bulles (B1) | `pulled_down`, `no_pull`, `still_in_pull`, `no_calm_water`, `already_out`, `no_lift`, `lift_unknown`, `lift_unproven` |
| Glace (B1) | `no_exit_hole`, `break_time_unknown`, `too_close`, `not_in_hole`, `drift`, `not_under_ice`, `ice_not_targeted`, `no_progress`, `dive_timeout`, `dive_overrun`, `end_missed` ; refus de la permission `breaking`, dont `breaking_not_permitted` et `no_drop` |
| Marche sur la glace et passage (B3) | `ice_slide_hazard`, `ice_landing` ; `placing_not_permitted`, `placing_not_offered`, `no_blocks`, `no_proven_passage`, `night`, `budget`, `sneak_toggled`, `sneak_mode_unknown`, `sneak_unavailable` |
| Feu (B2), champ `fire` | `not_burning`, `aboard`, puis les issues de [B2](#b2--lave-marge-et-réaction-durgence) ; `fire_first` refuse les autres actions |
| Seau (C1, C8), champ `bucket` | case : `unseen_source`, `not_a_source`, `target_unknown`, `target_occupied`, `fluid_target`, `evaporates` ; place : `out_of_reach`, `target_hidden`, `no_support`, `no_stand` ; seau : `held_unknown`, `bucket_not_held`, `stacked_buckets`, `hotbar_unread`, `no_free_slot`, `held_changed` ; visée : `target_unread`, `interactive_target`, `support_refused`, `entity_in_the_way`, `fluid_unread`, `source_unconfirmed`, `support_unconfirmed`, `target_not_empty` ; effet : `no_effect`, `renewal_unproven`, `fluid_unchanged`, `held_unchanged`, `effect_unknown` ; lave : `lava_not_requested`, `surroundings_unknown`, `flammable_near`, `player_too_close`, `no_retreat` |
| Seau en trajet (C2), champ `bucket_uses` | voir [C2](#c2--seau-en-trajet), plus `water_renewed` (une source reste là après la reprise) ; `water_left` arrête le but si l’eau est aux pieds du joueur |
| Pêche (C3), champ `fish` | voir [C3](#c3--pêche) et `REASONS` de `fish_run.py` |
| Coffre du bateau (C4, C6) | `no_chest`, `hands_not_empty`, `not_opened`, `other_menu`, `boarded_instead`, `open_unproven` ; reprise : `chest_unproven`, `chest_not_empty`, `chest_stale`, `chest_moved` |
| Effets et potions (D1), champ `potion` | `effects_unread`, `effect_unknown`, `potion_not_needed`, `potion_unread`, `not_a_potion`, `potion_mismatch`, `target_unread`, `target_interactive`, `target_doubtful`, `slot_changed` ; après le maintien : `effect_absent`, `held_unread`, `held_unchanged`, `effect_not_read` |
| Combat dans l’eau (D2, D8), champ `fight` | refus : `not_hostile`, `breathe_first`, `attack_is_jump`, `entity_not_targeted`, `air_unknown`, `no_retreat`, `drift_unknown`, `target_unread`, `not_in_water` ; fins : `gone`, `lost_target`, `max_hits`, `max_seconds`, `weapon_unproven`, `low_health`, `hurt_unseen`, `health_unknown`, `low_air`, `not_surfaced`, `out_of_zone`, `unreadable`, `stale` ; en immersion seulement : `dive_timeout`, `breathing_lost` |
| Grotte noyée (D3) | refus et demi-tours de [D3](#d3--grottes-noyées), dont `breathing_active`, `breathing_unknown`, `air_not_full`, `false_pocket`, `pocket_unproven`, `return_closed` |
| Trajet sous respiration aquatique (D7, D9) | refus et demi-tours de [D7](#d7--trajet-immergé-sous-respiration-aquatique-prouvée), dont `effect_absent`, `effect_too_short`, `duration_too_old`, `search_bounded`, `air_dropping` ; fins : `stay_overrun`, `other_exit`, `effect_overrun`, `step_error` |
| Cassage ralenti (D8), champ `break` | `mining_fatigue`, `break_too_long`, `fatigue_unknown` |
| Épave (D4), but interne | voir [D4](#d4--épaves-et-ruines) ; de plus `water_unavailable`, `hands_not_empty`, `submerged_needs_breathing`, `return_blocked`, `click_unproven`, `gain_unproven` |
| Monument (D5), but interne | `monument_unavailable`, `fighting_not_permitted`, `monument_unrecognized`, `no_floor`, `block_unseen`, `block_mismatch`, `no_entry_water`, `not_ashore`, `night`, `guardians_unknown`, `retreated`, `look_unaligned`, `not_still`, `break_unproven`, `gain_unproven`, `too_many_trips` |
| Passagers (C5) | `animal_not_supported`, `one_seat`, `raft_unproven`, `already_loaded`, `boat_occupied`, `not_loaded`, `no_rider`, `rider_hidden`, `rider_lost`, `lead_not_held`, `not_unloaded`, `still_aboard`, `unload_unproven`, `place_unproven` ; reprise : `rider_aboard`, `rider_unverified`, `boat_ambiguous` |

## Constantes à qualifier

Tableau écrit avant les premiers essais en jeu et **pas encore mis à jour** : les [mesures du 2026-12-24](pilotage/reprise.md#chantier-en-cours--essais-de-leau-en-jeu-suspendu-le-2026-12-24) priment, et le code fait foi pour les valeurs. Les autres constantes sont supposées (les vitesses de marche de `Pace` viennent des mesures du déplacement). Les constantes d’A1 sont regroupées en tête de `water_map.py`. La [procédure A](execution-ecran.md#10104-livraison-a--cadre-commun-des-essais-en-jeu) dit à quelle étape chacune se mesure ; la [procédure B](execution-ecran.md#10118-livraison-b--cadre-commun-des-essais-en-jeu) le dit pour B1 à B3, la [procédure C](execution-ecran.md#10130-livraison-c--cadre-commun-des-essais-en-jeu) pour C1 à C9 et B5, la [procédure D](execution-ecran.md#10147-livraison-d--cadre-commun-des-essais-en-jeu) pour D1 à D10.

| Constante | Valeur | À mesurer | Tâche |
| --- | --- | --- | --- |
| `RapidsLimits` : ceinture 3 cases, arrivée en biais 8 blocs, sortie à 4 cases, 6 essais, chute 4 blocs, montée 1,2 et descente 2 blocs/s, sortie 1,5 s, retombée 1,2 s, entrée 2 s, fenêtre d’avance 0,8 s et 0,35 | supposées, `rapids.py` | Dérive réelle, vitesses et sorties dans une chute | B1 |
| `SETTLE`, `WINDOW`, `EXPECTED`, `MAX_DEPTH` | 0,5 s, 0,25 s, saut 0,7 à 5, repos −1,5 à 1, Maj −6 à 0,3 bloc/s, 64 cases, `bubbles.py` | Vitesses verticales ordinaires et poussées des bulles et d’une chute | B1 |
| `TURN_TOLERANCE`, `TURN_SECONDS`, `ESCAPE_SECONDS`, `LIFT_PROOF`, `UNDER_DRIFT`, `LOOK_UP` | 5°, 2 s, 2,5 s, 1,2 s, 0,3 bloc/s, quatre mouvements de 60°, `runtime/screen_rapids.py` | Orientation sous l’eau, sortie d’une colonne, regard à la verticale | B1 |
| `IceLimits` : vitesse 1,5 bloc/s, réserve 2,4 s, entrée 0,35 bloc, garde 0,3 bloc, bord 1,5 s, visée 1,5 s, appui 12 s, trou à 6 blocs | supposées, `ice.py` | Passage réel sous la glace | B1 |
| `SLIPPERINESS`, `NORMAL_SLIP`, `AIR_DRAG`, `TICK`, `REACTION`, `STOP_MARGIN` | 0,98 (bleue 0,989), 0,6, 0,91, 0,05 s, 0,25 s, 0,1 bloc, `ice.py` | Distance d’arrêt et vitesse sur chaque glace | B1 |
| `UNDERWATER_SLOWDOWN` | 25, `ice.py` | Durée de cassage de la glace à terre et sous l’eau | B1 |
| `LAVA_MARGIN`, `DOUBT_MARGIN`, `SOURCE_HEIGHT`, `FLOWING_HEIGHT`, `FIRE_BLOCKS` | 1 et 2 cases, 8/9, 1/9, feu et feu des âmes, `lava.py` | Portée utile de la marge, hauteurs lues | B2 |
| `BURN_SECONDS` | lave 15 s, feu 8 s, `lava.py` | Durée de brûlure après le dernier contact | B2 |
| `FireLimits` : lave 0,7 bloc/s, sol 4,3, glissades 0,3 et 0,1, portée 24 colonnes, 12 tronçons, fenêtres, caps et délais | supposées, `lava.py` | Vitesse dans la lave, glissade, sortie, entrée dans l’eau | B2 |
| `FIRE_SPAN`, `PROOF_DRIFT` | 48 blocs, `engine.py` ; 1,5 bloc, `runtime/screen_fire.py` | Distance parcourue pendant une fuite, écart à la relecture | B2 |
| `FIRE_RENEWALS` | 3, `runtime/screen_fire.py` | Nouveaux contacts réels d’un joueur poussé par une lave qui coule | B5 |
| `MAX_GAPS`, `MAX_COLUMNS`, `ROW_TOLERANCE`, `OVERHANG`, `WALK_SECONDS`, `PLACE_SECONDS`, `HOLD_SECONDS`, `FLAMMABLE` | 6, 12, 0,35 et 0,1 bloc, 2, 10 et 6 s, liste, `lava_bridge.py` | Pose accroupie au bord, durées | B3 |
| `SPEED_WINDOW`, `ICE_STOP_SECONDS` | 0,25 s et 5 s, `footing.py` | Arrêt constaté sur la glace | B3 |
| `MAX_ESCAPES`, `MAX_SEAT_BURNS`, `MAX_PASSAGES`, `PASSAGE_MARGIN` | 3, 8, 3, 30 s, `travel_run.py` | Réactions et passages réels | B3 |
| `EMPTY_FLUID` | `minecraft:empty` | Ce que F3 affiche quand le regard s’arrête sur une case sans fluide | A1 |
| `RAY_EDGE` | 0,05 bloc | Écart réel entre rayon calculé et case lue à 20 blocs | A1 |
| `MAX_BANK_RISE` | 0 bloc, **mesuré** | Au ras de l’eau : sortie réussie. Un bloc plus haut : infranchissable, 0,07 bloc manque après 10 s de sauts | A1 |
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
| `Pace` : entrée 6 s, sortie 6 s, tronçon 3 s, marche d'un bloc 1,5 s, chute 0,3 s par bloc | supposées, `travel.py` | Durées réelles, lectures comprises ; la marche à plat est mesurée | A4 |
| `SIGHT`, `EDGE`, `MAX_AIMS`, `SEARCH_GAIN` | 15 blocs, 0,06 bloc, 16 cases, 3 blocs, `travel.py` | Distance où un regard prouve encore une eau et une berge | A4 |
| Bornes de `Crossing` : 8 regards, 3 échecs, 6 traversées, tranches de 120 s et 30 s, 60 s au moins, attentes de 0,5 à 2 s | supposées, `travel_run.py` | Durée d'une sortie difficile, coulée entre deux maintiens | A4 |
| `RETURN_MARGIN`, `FLOAT_HEIGHT`, `NEAR_EDGE`, `Pace.doubt` | 15 s, 1,0 bloc, 3 cases, 10 s, `travel.py` | Retour réel, hauteur des yeux saut tenu, réussite d'une sortie sur l'herbe | A4 |
| Observation depuis la surface : 1,5°, 4 mouvements par case, 40 s, 12 par but | `SwimLimits`, `MAX_SURFACE_LOOKS` | Durée d'une lecture complète en flottant, lecture de F3 en mouvement | A4 |
| `MAX_PLACE_MOVES`, `move_run.MAX_REFUSALS` | 40 et 3 | Approches réelles | A4 |
| Hauteurs assises : bateau 0,111, radeau 0,423 ; flottaison 0,523 | supposées, `boat.py` | Position lue par F3 une fois assis | A5 |
| `dismount` | 1,272 bloc, `boat.py` | Place de descente selon le regard et la berge | A5 |
| `BoatLimits` : portée, rayon, délais, espacements, tolérances | supposées, `boat.py` | Chacune en eau calme, puis avec courant et sur serveur | A5 |
| `SailLimits` : avance 7,2 blocs par seconde tenue, élan 0,45 s, rotation 200°/s, tolérances, marge 0,35 bloc | supposées, `sail.py` | Chacune en eau calme, puis avec courant et sur serveur | A6 |
| Reprise : portée d’un coup 3 blocs, 20 coups, attente 0,05 s, ramassage 2 s | supposées, `sail.py` | Coups nécessaires à la main et avec un outil, distance de ramassage | A6 |
| `NAMED_BLOCK_SECONDS` | 0,2 s, `travel.py` ; comptée une fois à la pose et au coffre, deux fois à l’embarquement | Étalonnage et lecture réduite qui nomment le bloc visé avant un clic | C9 |
| `Pace` : pose 6 s, embarquement 3 s (hors C9), 0,25 s par bloc, tronçon 3 s, descente 5 s, reprise 8 s ; `BOAT_REACH` 3,2 blocs | supposées, `travel.py` | Durées réelles, lectures comprises | A6 |
| Bornes du bateau dans `Crossing` : 3 poses, 2 échecs, 6 reprises, 8 blocs de poursuite, 30 s de marge | supposées, `travel_run.py` | Dérive réelle d’un bateau quitté | A6 |
| `MAX_BOARD_MOVES` | 2 pas, `travel_run.py` | Autre colonne d’où le bloc visé derrière la coque change (10.137) | C10 |
| Autres `SwimLimits` : tronçon 12 blocs, avance restante 0,2 s, mesure de dérive 1 s, poussée de sortie 3 s, pose 1,5 s, 6 tronçons, maintien renouvelé par 30 s, marge de zone 0,3 | supposées, `swim.py` | Dérive après relâchement, durée d’une sortie réussie | A2 |
| `DOUBT_SECONDS` ; `center_tolerance`, `swim_tries`, `miss_margin` | 2 s, `air_watch.py` ; 0,4 bloc, 3, 0,05 bloc, `dive.py` | Apparition des bulles, placement avant la descente | A3 |
| `VITALS_BAND` | 64 px d’interface, `runtime/screen_swim.py` | Santé et air lus à l’échelle d’interface du joueur, F3 affiché | A2 |
| `WALK_PITCH`, `ENTRY_KEPT`, `PROOF_DRIFT`, `ENTER_REACH` | 35°, 4, 1,5 bloc, 1,2 bloc, `runtime/screen_swim.py` | Regard avant l’entrée, écart entre la preuve et la relecture | A2 |
| `DOUBT_COST`, `SURFACE_TRIES`, `SAME_PLACE`, `MAX_AFLOAT_CELLS` | 0,02 s, `travel.py` ; 3 et 2 blocs, `travel_run.py` ; 16, `engine.py` | Cases restées douteuses après un regard de nageur | A4 |
| `MAX_REFUSED`, `MAX_LEAVES`, `MAX_LOST` | 4, 3, 3, `travel_run.py` | Refus répétés pendant une mise au sec | A4 |
| Autres `BoatLimits` : portée 4,5 blocs, largeur 1,375, hauteur 0,5625 | supposées, `boat.py` | Portée de pose et d’embarquement | A5 |
| `SURVEY_LOOK_SECONDS` | 0,25 s, `travel.py` ; dix-huit regards par trajet en bateau | Un regard sur la coque, lecture comprise. **À mesurer en premier** : seuil nage ou bateau, utilité de la fabrication (10.131) | C5, C6 |
| `SOURCES`, `AIM_HEIGHT`, `MIN_CHORD`, `GRAZE`, `WATERLOGGED`, `EVAPORATES` | identifiants de F3, 0,8, 0,1 et 0,05 bloc, listes, `bucket.py` | Identifiants d’une source et d’une eau qui coule, renouvellement de l’eau (10.132) | C1 |
| `BucketLimits` : portée 4,5 blocs et marge 0,25, arête 0,1, délais 0,15 s, 4 lectures | supposées, `bucket.py` | Preuve d’un seau rempli ou vidé (10.135) | C1 |
| `LAVA_SPREAD`, `NETHER_SPREAD`, `MAX_FALL`, `POUR_MARGIN`, `RETREAT_CLEAR`, `RETREAT_SEARCH`, `FIRE_REACH`, `FLAMMABLE_TOKENS`, `FLAMMABLE_EXACT`, `NOT_FLAMMABLE` | 4, 8, 12, 2, 5, 16 et 3 cases, listes, `bucket.py` | Étalement et feu d’une lave versée (10.145) ; Nether non mesurable | C1 |
| `MAX_BUCKET_ACTIONS`, `EXPECTED_ACTIONS`, `MAX_MOVES`, `MAX_LOOKS`, `LOOK_TRIES`, `MAX_STANDS` | 60, 15, 40, 8, 2, 3, `bucket_run.py` | Pas réels d’un but `bucket` (10.135) | C1 |
| `STAND`, `PUSH_ROOM`, `SLOPE`, `CALM`, `FLOW_REACH`, `WASH_REACH`, `FLOW_START`, `FLOW_STEP`, `DRAIN_SECONDS`, `POUR_SECONDS`, `TAKE_SECONDS`, `TAKE_TRIES`, `TAKE_PAUSE`, `FRAGILE` | 3, 4, 4, 5, 7 et 6 cases ; 0,5, 0,25, 4, 4 et 4 s ; 4 essais, 0,5 s ; liste, `bucket_trip.py` | Dérive du joueur pendant le versement, eau reprise ou laissée (10.136) | C2 |
| `MAX_CHECKS` ; `MAX_DOUSE_MOVES`, `DOUSE_SECONDS`, `DOUSE_RADIUS` | 4 ; 3 pas, 10 s, 12 cases, `bucket_trip.py` | Lave relue (10.144) ; extinction (10.142) | C2 |
| `SAMPLE_SECONDS`, `MAX_GAP`, `CHECK_SECONDS` | 0,08, 0,35 et 1 s, `fishing.py` | Cadence de la bande du bouchon et des relectures, avant tout autre essai de pêche (10.134) | C3 |
| Autres constantes de `fishing.py` : visée, couleur et taille du bouchon, touche, usure de la canne | supposées | Lecture réelle du bouchon (liste complète en 10.134) | C3 |
| `PICKUP_SECONDS`, `MAX_EMPTY_CASTS`, `MAX_NO_GAIN`, `MAX_AIMS`, `MAX_FISH_ACTIONS` | 1,5 s, 3, 2, 3 et 100, `fish_run.py` | Vol de la prise, lancers réels (10.134) | C3 |
| `CHEST_SLOTS`, `PROOF_SECONDS`, `PROOF_PLACE`, `CONTAINER_WORDS`, `LEASH_VERSION` | 27 cases, 20 s, 0,05 bloc, liste, 1.21, `boat_chest.py` | Menu du coffre, âge de la preuve (10.138) ; laisse non mesurable en 1.20.6 | C4 |
| `RIDERS`, `STEP`, `GRID`, `MAX_CENTERS`, `RIMS`, `CLEAR_SECONDS`, `CLEAR_PLACE`, `LOAD_SECONDS`, `PROOF_ROUNDS`, `SEAT_SHIFT`, `DOCK_CLOSER`, `SURVEY_TOLERANCE` | liste, 0,3 bloc, neuf points, 4, cinq distances, 15 s, 0,05 bloc, 30 s, 3, 0,2 et 0,1 bloc, 2°, `boat_rider.py` | Montée, place et lecture d’un passager (10.139) ; examen de la place (10.131, 10.137) | C5 |
| `Pace.chest`, `Pace.bench`, `Pace.craft` | 8,2, 4 et 3 s, `travel.py` | Durées réelles du coffre et de l’établi (10.138, 10.140) | C6 |
| `CRAFT_MARGIN`, `CRAFT_ACTIONS`, `CLOSE_RESERVE` ; `MAX_OPENINGS`, `CHEST_SECONDS`, `MAX_CLOSES` | 30 s, 12 et 3 pas, `boat_build.py` ; 2, 15 s et 2, `travel_run.py` | Fabrication et coffre pendant un trajet (10.138, 10.140) | C6 |
| `WATER_PLANTS` | varech et herbe marine, `runtime/screen_boat.py` | Effet d’un clic, blocs désignés derrière un bateau à quai (10.133) | C9 |
| Règle de l’eau déduite ; `SOURCE_TOP`, `MAX_WATER_LOOKS`, `MAX_SIGHTS` | hypothèse ; 8/9, 4 balayages, 16 cases, `water_map.py` et `breath_trip.py` | **À mesurer en premier de D** : lignes de fluide et de bloc ensemble (10.148), cases déduites face à la réalité (10.149) | D10 |
| Place des icônes et du panneau : `HUD_*`, `HARMFUL_BAND`, `PANEL_*`, `DURATION_STYLE`, `VEIL_COLOR`, `VEIL_ALPHA` ; tolérances `TOLERANCE`, `MIN_OPAQUE`, `MIN_VISIBLE`, `FIT_*` | de mémoire, `effects.py` | Icônes et durées réelles, sous F3 et sous une bulle (10.150) | D1, D8 |
| `ICON_MAX_AGE`, `DURATION_MAX_AGE` ; `DIVE_MARGIN` | 0,5 s et 120 s ; 10 s (cahier), `effects.py` | Coût de la bande d’icônes, retard à voir une perte (10.150, 10.154) | D1 |
| `DRINK_SECONDS`, `DRINK_SETTLE`, `MIN_GAIN` ; `ICON_AFTER`, `WATCH_STEP`, `FRAME_WAIT` | 2, 0,25 et 1 s, `potions.py` ; 1, 0,05 et 0,05 s, `runtime/screen_potion.py` | Durée d’une prise, lecture d’une infobulle (10.151) | D1 |
| `WaterFightLimits` : air 16, respiration 10 s, fuite 30 s et 3 essais, lecture de la cible 0,5 s, 3 lectures d’arme ; `HOLD_MARGIN` 5 s ; `HOSTILE` | supposées, `water_combat.py`, `runtime/screen_water_combat.py` | Combat en flottant, portée de « Targeted Entity » dans l’eau (10.157) | D2 |
| `CaveLimits` : 1,5 bloc/s à plat, 2 à la verticale, virage 0,4 s, marge 0,5 s, détour 12 s et les autres | supposées, `cave.py` | Vitesses réelles sous l’eau, dont dépend **tout** retour (10.152, 10.153, 10.155) | D3, D7 |
| `AirProof` : `STEP`, `LAG`, `FLOOR`, `STEADY`, `AGREE` | 2 points, 0,3 s, 4 points, 2,2 et 0,1 s, `cave.py` | Baisse et remontée des bulles, dans une poche et sous l’eau (10.152, 10.155) | D3 |
| `TripLimits` : marge 2 s, préparatifs 6 s, écart 1 bloc, dérive 0,25 bloc, maintien 20 s, 24 000 états, détour 120 s | supposées, `breath_trip.py` | Durée des préparatifs et de la recherche, dérive sur place (10.153, 10.154) | D7, D9 |
| `ImmersedLimits` : marge 0,25 bloc, écart 0,25 s, admission 1,5 s, pause 0,01 s ; `PRESS_BOUND` 1 s ; `DRIFT_KEPT` 64 | supposées, `immersed_combat.py`, `runtime/screen_immersed.py` | Durée de la bande de l’entité visée, recul sous l’eau (10.156) | D8 |
| `FATIGUE_SLOWDOWN`, `OFF_GROUND`, `FATIGUE_EVERY` | 1/0,0027 (environ 370), 5, 0,25 s, `slow_break.py`, `runtime/screen_control.py` | Durées de cassage sous fatigue et sous l’eau (10.156) | D8 |
| `WreckLimits` ; `WOODS`, `SHIP_PARTS`, `RUIN_IDS`, `MONUMENT_IDS` | 6 blocs, 2 sortes, 3 sous l’eau, écart 4 ; listes de mémoire, `wreck.py` | Reconnaissance d’une vraie structure : **impossible dans le monde de qualification** | D4 |
| `COSTS`, `READS`, `MAX_TRANSFERS` ; `AIM_TRIES`, `OPEN_READS`, `CLOSE_READS`, `MAX_ESCAPES`, `PAUSE` | visée 6, ouverture 4, lecture 3, pile 4, fermeture 3 s ; 3 piles, `wreck.py` ; 2, 3, 6, 2, 0,15 s, `runtime/screen_wreck.py` | Temps réel menu ouvert sous l’eau (10.158) | D4 |
| `MAX_WRECK_ACTIONS`, `MAX_CHESTS`, `MAX_WALKS`, `MAX_STATION`, `INSIDE_STATION`, `RETURN_TRIES`, `HAND_TRIES`, `DRY_LOOKS`, `POCKET_SECONDS`, `TRIP_MARGIN`, `BANK_SECONDS`, `MAX_DRINK` | 160, 4, 40, 30, 6, 2, 3, 2, 120 s, 60 s, 60 s, 470 s, `wreck_run.py` | Pas et durées réels du but (10.158) | D4 |
| Étapes du monument : `AIM_SECONDS`, `PRESS_SECONDS`, `PRESS_SLACK`, `PROOF_SECONDS`, `GATHER_SECONDS`, `SWEEP_SECONDS`, `SWEEP_STEP`, `SWEEP_PITCHES`, `ADMIT_SECONDS`, `FIGHT_SECONDS`, `FIGHT_HITS`, `FIGHT_SLACK`, `ENTER_SECONDS`, `LONGEST_EFFECT` | 4, 8, 1, 2,5, 1,5, 12 s, 30°, 0 et ± 25°, 3, 15 s, 20 coups, 2, 15 et 480 s, `monument.py` | Durée réelle de chaque étape face à l’annonce (10.159) | D5 |
| `NEAR`, `MIN_SEEN`, `MIN_KINDS`, `FAMILY` | 8, 6 et 2 blocs, liste de mémoire, `monument.py` | Reconnaissance d’un vrai monument : **impossible dans le monde de qualification** | D5 |
| `MAX_MONUMENT_ACTIONS`, `MAX_MOVES`, `MAX_LOOKS`, `MAX_TRIPS`, `SAFE_MARGIN` ; `MAX_TURNS`, `PAUSE` | 120, 60, 2, 6, 60 s, `monument_run.py` ; 6, 0,01 s, `runtime/screen_monument.py` | Pas réels du but (10.159) | D5 |

## Exigences, modules, tâches et tests

Les 45 exigences du cahier ont chacune une ligne au moins. Toutes les classes de test citées existent, dans `tests/` ; ce sont des simulations. **Sans test probant : BAT-10, REG-01, TST-01, DOC-01 et ACC-01**, dit à leur ligne.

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
| BUT-01 but `move_to` | `move_run.py`, `goals.py`, `mcp.py` | A4 | `test_move_to_goal.py` : `ParseTests`, `DelegateMoveTests` |
| BUT-03 choix revu | `travel.py`, `travel_run.py` | A4 | `test_travel.py` : `DoubtTests`, `SearchTests` ; `test_move_to_goal.py` : `TripTests` |
| BUT-04 calcul commun | `travel.py`, `travel_run.py` | A4 | `test_travel_goals.py` : `CrossingGoalTests` |
| BUT-05 comptes rendus | `travel_run.py`, `move_run.py` | A4 | `test_move_to_goal.py` : `TripTests`, `BlockedTests` |
| BUT-07 compatibilité | `travel_run.py` | A4 | `test_travel_goals.py` : `NoFluidGoalTests` ; `test_move_to_goal.py` : `NoFluidTests`, `ParseTests` |
| BAT-01 objets | `boat.py` | A5 | `test_boat.py` : `ItemTests` |
| BAT-02 pose | `boat.py`, `runtime/screen_boat.py` | A5 | `test_boat.py` : `PlaceTests` ; `test_screen_boat.py` : `PlaceTests`, `InterruptionTests`, `EngineTests` |
| BAT-03 embarquement | `boat.py`, `runtime/screen_boat.py` | A5 | `test_boat.py` : `SeatTests` ; `test_screen_boat.py` : `BoardTests`, `InterruptionTests`, `EngineTests` |
| BAT-05 descente | `boat.py`, `runtime/screen_boat.py` | A5 | `test_boat.py` : `LeaveTests` ; `test_screen_boat.py` : `LeaveTests`, `InterruptionTests`, `EngineTests` |
| BAT-04 navigation | `sail.py`, `runtime/screen_sail.py` | A6 | `test_screen_sail.py` : `LaneTests`, `HelmTests`, `SailTests`, `EngineTests` |
| BAT-06 reprise du bateau | `sail.py`, `runtime/screen_sail.py`, `travel_run.py` | A6 | `test_screen_sail.py` : `RecoverTests`, `EngineTests` ; `test_travel_boat.py` : `FerryTests` |
| BAT-07 interruption | `runtime/screen_sail.py`, `travel_run.py` | A6 | `test_screen_sail.py` : `SailTests`, `RecoverTests`, `EngineTests` ; `test_travel_boat.py` : `FerryTests` |
| BUT-02 choix du moyen | `travel.py` | A6 | `test_travel_boat.py` : `ChoiceTests` |
| BAT-08, BUT-02 embarquement refusé, bateau posé sans autre trajet | `travel.py`, `travel_run.py` | C10 | `test_travel_refused_boat.py` : `RefusedBoardingTests`, `NoOtherTripTests` |
| EAU-04 sortie à côté de la berge visée | `swim.py`, `runtime/screen_swim.py`, `travel_run.py` | A8 | `test_swim.py` : `StrayTests` ; `test_screen_swim.py` : `AsideTests` |
| DOC-01, ACC-01 | documentation et recette | A7 | Aucun test : relecture face au code ; [procédure A](execution-ecran.md#10104-livraison-a--cadre-commun-des-essais-en-jeu), non jouée |
| DIF-01 courant et chute | `rapids.py`, `runtime/screen_rapids.py`, `travel.py`, `travel_run.py` | B1, B3 | `test_rapids.py` : `ArrivalTests` ; `test_screen_rapids.py` : `CurrentTests`, `FallTests`, `EngineTests` ; `test_hard_travel.py` : `FallTripTests`, `HardWaterTests` |
| DIF-02 colonnes de bulles | `bubbles.py`, `runtime/screen_rapids.py`, `travel.py`, `travel_run.py` | B1, B3 | `test_rapids.py` : `BubbleTests` ; `test_screen_rapids.py` : `BubbleTests` ; `test_hard_travel.py` : `BubbleTripTests`, `HardWaterTests` |
| DIF-03 glace | `ice.py`, `footing.py`, `runtime/screen_rapids.py`, `runtime/screen_walk.py` | B1, B3 | `test_rapids.py` : `StoppingTests` ; `test_screen_rapids.py` : `IceTests`, `EngineTests` ; `test_hard_travel.py` : `IceWalkTests` ; `test_lava_engine.py` : `BackendWalkTests` |
| LAV-01 marge | `lava.py`, `water_map.py`, `travel.py`, `sail.py` | B2, B3 | `test_lava.py` : `MarginTests` ; `test_lava_travel.py` : `MarginTests` ; `test_lava_engine.py` : `BackendWalkTests` |
| LAV-02 franchir par un passage (la neutralisation au seau relève de C2) | `lava_bridge.py`, `travel.py`, `travel_run.py`, `block_place.py` | B3 | `test_lava_travel.py` : `PassageTests`, `PassageRuleTests` ; `test_lava_engine.py` : `PassageBlockTests`, `EdgePlaceTests` |
| LAV-03 réaction au feu | `lava.py`, `runtime/screen_fire.py`, `engine.py`, `goals.py`, `travel_run.py` | B2, B3, B5 | `test_lava.py` : `ContactTests`, `RouteTests`, `MonitorTests` ; `test_screen_fire.py` : `EscapeTests`, `KnownFailureTests`, `MarginGroundTests`, `StopTests`, `InterruptionTests`, `BreathingTests`, `EngineTests`, `NewContactTests` ; `test_lava_travel.py` : `EscapeTests`, `SeatedTests` ; `test_lava_engine.py` : `SeatedFireTests` ; `test_travel_delegate.py` : `DelegatedTravelTests` |
| DOC-01, ACC-01 (livraison B) | documentation et recette | B4 | Aucun test : relecture face au code ; [procédure B](execution-ecran.md#10118-livraison-b--cadre-commun-des-essais-en-jeu), non jouée |
| SEA-01 remplir et vider un seau | `bucket.py`, `bucket_run.py`, `runtime/screen_bucket.py`, `mcp.py` | C1, C8 | `test_screen_bucket.py` : `JudgeTests`, `ZoneTests`, `FillTests`, `RenewingTests`, `EmptyTests`, `LavaTests`, `EffectTests`, `EngineTests`, `AimedBlockTests` ; `test_bucket_goal.py` : `ParseTests`, `BucketGoalTests`, `DelegateBucketTests` |
| SEA-02 usages internes du seau, LAV-02 neutraliser la lave, LAV-03 éteindre le joueur | `bucket_trip.py`, `travel_run.py`, `runtime/screen_fire.py` | C2 | `test_bucket_trip.py` : `WashTests`, `TakeBackTests`, `DouseTests`, `RuleTests`, `BucketGoalFireTests`, `UnderfootTests`, `FirePriorityTests`, `DelegatedBucketTests` |
| PEC-01 pêche | `fishing.py`, `fish_run.py`, `runtime/screen_fishing.py` | C3 | `test_fishing.py` : `BobberTests`, `CastTests`, `RodWearTests`, `ScreenRunTests` ; `test_fish_goal.py` : `ParseTests`, `CatchTests`, `RunTests`, `AimTests` ; `test_fish_engine.py` : `OfferedTests`, `PortsTests`, `JourneyTests` |
| BAT-10 laisse : **non offerte**, geste non écrit ; seul le refus est testé | `boat_chest.py` (`leash_offer`) | C4 | **Pas de test probant.** Refus : `test_screen_boat_chest.py` : `RuleTests.test_the_leash_is_never_offered_without_a_proof_in_the_game_data`, `EngineTests.test_internal_only_and_the_leash_is_not_offered` |
| BAT-08 bateau à coffre | `boat_chest.py`, `runtime/screen_boat_chest.py`, `runtime/screen_sail.py`, `travel_run.py` | C4, C6, C9 | `test_screen_boat_chest.py` : `RuleTests`, `OpenTests`, `StrikeTests`, `EngineTests`, `TripTests` ; `test_travel_workshop.py` : `ChestTripTests` |
| BAT-09 passagers | `boat_rider.py`, `runtime/screen_boat_rider.py`, `runtime/screen_sail.py`, `travel_run.py` | C5, C9 | `test_screen_boat_rider.py` : `RuleTests`, `StrikeTests`, `BoardTests`, `LoadTests`, `CheckTests`, `UnloadTests`, `EngineTests`, `TripTests` |
| BAT-11 bateau fabriqué, BUT-02 regards comptés | `boat_build.py`, `travel.py`, `travel_run.py`, `runtime/screen_goals.py` | C6, C9 | `test_travel_workshop.py` : `MaterialTests`, `CraftTripTests`, `ScreenEnvTests` ; `test_travel_boat.py` : `ChoiceTests` |
| BAT-02, BAT-03 bloc visé avant un clic | `runtime/screen_boat.py`, `runtime/screen_tracker.py` | C9 | `test_screen_boat.py` : `GuardTests`, `EngineTests`, `RealReaderTests` |
| DOC-01, ACC-01 (livraison C) | documentation et recette | C7 | Aucun test : relecture face au code ; [procédure C](execution-ecran.md#10130-livraison-c--cadre-commun-des-essais-en-jeu), non jouée |
| SUB-01 effets lus, durée admise sous l’eau. Vision nocturne, grâce du dauphin et résistance au feu sont lues sans usage, ce que le texte n’exige pas | `effects.py`, `runtime/screen_effects.py`, `dive.py`, `breath_trip.py`, `runtime/screen_breath_trip.py` | D1, D7, D9 | `test_effects.py` : `IconTests`, `PanelTests`, `BookTests`, `BreathTests` ; `test_dive_breath.py` : `AirTests`, `MonitorTests`, `BreathingDiveTests` ; `test_breath_trip.py` : `EffectTests`, `TimeTests`, `PlanTests` ; `test_screen_breath_trip.py` : `VisitTests`, `FarTests`, `DepartureTests`, `TurnBackTests` |
| SUB-02 potion possédée, équipement. **Partielle** : les enchantements du casque et des bottes sont lus dans l’infobulle, mais aucune décision n’en tient compte (prudent : aucune durée n’est allongée) | `potions.py`, `runtime/screen_potion.py`, `monument_run.py`, `wreck_run.py` | D1, D4, D5 | `test_screen_potion.py` : `NameTests`, `TooltipTests`, `DecisionTests`, `AimTests`, `DrinkTests`, `InterruptionTests`, `ReadTests` ; `test_screen_monument.py` : `SuccessTests` ; `test_wreck.py` : `BreathGoalTests` |
| SUB-03 combat dans l’eau | `water_combat.py`, `immersed_combat.py`, `entity_band.py`, `runtime/screen_water_combat.py`, `runtime/screen_immersed.py` | D2, D8 | `test_water_combat.py` : `EntityTests`, `WatchTests`, `FlightTests` ; `test_screen_water_combat.py` : `VictoryTests`, `RefusalTests`, `LandTests`, `BreathTests`, `FlightTests`, `StopTests`, `InterruptionTests` ; `test_screen_immersed.py` : `VictoryTests`, `RefusalTests`, `StopTests`, `RetreatTests`, `BreathingTests`, `InterruptionTests`, `WayTests`, `EntityBandTests` |
| SUB-04 grottes noyées, trajet immergé, eau profonde | `cave.py`, `breath_trip.py`, `water_map.py`, `runtime/screen_cave.py`, `runtime/screen_breath_trip.py` | D3, D7, D9, D10 | `test_cave.py` : `PlanTests`, `WayTests`, `AirProofTests`, `StackedSurfaceTests` ; `test_screen_cave.py` : `PocketTests`, `ReturnTests`, `BreathTests`, `ShortReadingTests`, `RefusalTests`, `InterruptionTests`, `EngineTests` ; `test_screen_breath_trip.py` : `RefusalTests`, `StepTests`, `InterruptionTests`, `EngineTests` ; `test_deep_water.py` : `RuleTests`, `MapTests`, `CallerTests`, `DeepTripTests` |
| SUB-05 épaves et ruines | `wreck.py`, `wreck_run.py`, `runtime/screen_wreck.py` | D4, D10 | `test_wreck.py` : `RecogniseTests`, `AccessTests`, `AimTests`, `MenuClockTests`, `PocketGoalTests`, `LandGoalTests`, `BreathGoalTests`, `SearchTests`, `ManagerTests` ; `test_screen_wreck.py` : `StepTests`, `GoalTests` ; `test_deep_water.py` : `DeepWreckTests` |
| SUB-06 monuments, fatigue de minage | `monument.py`, `monument_run.py`, `slow_break.py`, `runtime/screen_monument.py`, `runtime/screen_control.py` | D5, D8, D10 | `test_monument.py` : `SiteTests`, `TimeTests`, `FormatTests` ; `test_screen_monument.py` : `SuccessTests`, `RefusalTests`, `GuardianTests`, `BreakTests`, `InterruptionTests`, `EngineTests` ; `test_slow_break.py` : `IconTests`, `DurationTests`, `BreakTests` ; `test_deep_water.py` : `DeepMonumentTests` |
| DOC-01, ACC-01 (livraison D) | documentation et recette | D6 | Aucun test : relecture face au code ; [procédure D](execution-ecran.md#10147-livraison-d--cadre-commun-des-essais-en-jeu), non jouée |
| REG-01, TST-01 | tout le chantier | A1 à A8, B1 à B5, C1 à C10, D1 à D10 | **Pas de test propre** : ce sont des règles de travail, jugées par la suite complète et la relecture de chaque tâche. Témoins partiels de non-régression : `test_travel_goals.py` : `NoFluidGoalTests` ; `test_move_to_goal.py` : `NoFluidTests` |

REG-01 : règles d’[AGENTS.md](../AGENTS.md). TST-01 : tests simulés, avec refus et gardes.

## Limites connues

- **La ligne de fluide peut sortir de l’écran.** Mesure N0 : à l’échelle 4 en 1104 px de haut, les étiquettes de `grass_block` la repoussent sous le bas. Une berge en herbe peut donc rester `return_bank_unconfirmed`. C’est le premier point à mesurer en jeu. A2 y répond pour la seule case d’où le joueur est entré (berge d’entrée).
- **Berge un bloc plus haute** : refusée (`bank_too_high`) ; mesuré en jeu, le joueur ne s’y hisse pas.
- **Santé et air sous F3** : à grande échelle, le texte de F3 peut masquer la barre d’air. La nage est alors refusée ou arrêtée, jamais supposée sûre.
- **Entre deux actions, les touches sont relâchées** : le joueur coule lentement. Chaque demande commence donc par une remontée.
- **Une seule carte de l’eau suffit à nager** : elle n’est alimentée que par le balayage `scan_area`, et une eau couverte ou modifiée depuis n’est pas revue avant le départ.
- La forme exacte de la ligne et l’affichage de `minecraft:empty` viennent du code de 1.20.6, jamais d’un écran observé.
- Une dalle ou une couche de neige ne fait jamais une berge : F3 n’en donne pas la hauteur.
- Le courant n’est pas lu : la carte ne distingue pas une source d’une eau qui coule.
- Les fluides de mods restent inconnus.

## C4 : coffre, radeau, laisse

**Partiel : simulation seulement.** Décisions pures dans `src/minecraftia/boat_chest.py`, exécution dans `runtime/screen_boat_chest.py`, garde de la reprise dans `ScreenSailer.recover`. Deux capacités **internes**, hors catalogue. Depuis [C6](#c6--bateau-fabriqué-pendant-un-trajet-bateau-à-coffre-repris), les trajets appellent `open_boat_chest` avant la reprise ; `transfer_boat_chest` reste sans appelant.

| Capacité | Départ | Issue réussie |
| --- | --- | --- |
| `open_boat_chest` | À terre, immobile, mains vides, de jour ; bateau à coffre posé et prouvé par la session, visé et à portée | `opened` : menu de 27 cases lu, joueur resté à sa place ; `chest` donne `{state, used}` |
| `transfer_boat_chest {direction, item, quantity}` | Ce menu ouvert par la session, curseur vide, de jour, pile entière | Variations opposées exactes des deux inventaires |

La fermeture est la capacité `close` des coffres. Le transfert est le clic gardé de `transfer_exact`, avec la même preuve. `transfer_exact` reste refusé sur ce menu, qui n’est pas un coffre déclaré.

**Bateaux et radeaux.** Pose, embarquement, navigation, descente et reprise sont celles d’A5 et A6, avec l’objet, l’entité et la hauteur assise de chaque variante. Seule la reprise d’un bateau à coffre a une condition de plus.

**Ouverture.** Un clic de `key.use` **accroupi**, depuis la terre. Debout, le même clic fait monter le joueur : ce cas est reconnu (`boarded_instead`). Si la ligne d’entité est masquée (échelle 4), le clic reste permis, main vide, à la place connue du bateau : le menu de 27 cases, qui n’est celui d’aucun bloc, fait preuve. L’ouverture à bord, par `key.inventory`, n’est pas offerte.

**Bloc derrière le bateau (corrigé en C9).** Avant ce clic, le bloc visé est nommé comme pour la pose, avec les mêmes refus : `target_unread`, `interactive_target`, `target_doubtful` ([A5](#a5--ce-qui-est-livré), « Bloc visé »). Un tonneau ou une porte n’étaient pas reconnus auparavant.

**Preuve du coffre vide.** Casser un bateau répand son contenu. Il n’est frappé que si les 27 cases ont été lues vides :

- il y a 20 s au plus (`PROOF_SECONDS`), âge contrôlé avant **chaque** coup ;
- à la place même où le coup est visé ;
- sans autre action depuis que le transfert, la fermeture ou la reprise.

Sinon : `chest_unproven` (jamais lu, lu en partie ou oublié), `chest_not_empty`, `chest_stale` ou `chest_moved`. Le bateau est laissé et `left` donne `{item, at}`. Pendant un trajet, `boat_left` le signale.

**Un coffre posé par la session et jamais ouvert n’est pas prouvé vide.** L’objet peut porter un contenu, et un entonnoir ou un autre joueur peut remplir le coffre ensuite. Un trajet ouvre donc le coffre et le lit avant la reprise ([C6](#c6--bateau-fabriqué-pendant-un-trajet-bateau-à-coffre-repris)) ; s’il n’est pas lu vide, ou si l’ouverture n’est pas offerte, le bateau est laissé sur place. Pour éviter ce coût, un bateau sans coffre est choisi d’abord quand les deux sont portés.

**Interruption.** Tout est relâché, rien ne suit. La réconciliation relit l’écran et la place du joueur, sans entrée. Un transfert non prouvé rend le contenu inconnu jusqu’à la relecture des deux inventaires.

**Laisse (BAT-10) : non offerte, tirer un bateau n’est pas écrit.** Aucune donnée du client lue par le dépôt ne dit qu’un bateau s’attache. Le champ `boat.leash` donne `{offered: false, reason}` : `version_without_boat_leash` (avant 1.21, seuil de mémoire), `leash_not_in_game_data` ou `version_unknown`. Une version récente ne suffit pas à l’offrir.

### Gardes et tests de C4

Tests dans `tests/test_screen_boat_chest.py`. Écrits pour échouer si la garde disparaît ; aucun retrait effectif n’a été exécuté.

| Garde | Fichier, fonction | Test |
| --- | --- | --- |
| Coffre jamais ouvert, lu en partie, occupé, périmé ou lu ailleurs : aucun coup, place signalée | `boat_chest.py`, `strike_refusal` ; `screen_sail.py`, `_chest_guard` | `StrikeTests.test_any_other_content_leaves_the_boat_and_tells_where` |
| Preuve jugée avant chaque coup | `screen_sail.py`, `_break` | `StrikeTests.test_a_proof_that_expires_between_two_strikes_stops_them` |
| Vide : 27 cases toutes lues | `boat_chest.py`, `chest_state` | `RuleTests.test_only_a_whole_reading_proves_an_empty_chest`, `OpenTests.test_a_slot_not_read_leaves_the_content_unknown` |
| Bateau posé, jamais ouvert | `boat_chest.py`, `strike_refusal` | `EngineTests.test_a_boat_placed_but_never_opened_is_not_proven_empty` |
| Contenu annoncé par l’objet ou l’entité | `boat_chest.py`, `may_hold` | `RuleTests.test_a_container_is_named_by_the_item_or_by_the_entity` |
| Dépôt : preuve retirée | `screen_boat_chest.py`, `chest_proven` | `EngineTests.test_a_deposit_takes_the_proof_away` |
| Transfert non prouvé : contenu inconnu, aucun renvoi | `screen_boat_chest.py`, `_transfer` | `EngineTests.test_an_unproven_transfer_leaves_the_content_unknown_until_it_is_read_again` |
| Autre action entre-temps : preuve oubliée | `screen_boat_chest.py`, `note_action` | `EngineTests.test_another_action_in_between_makes_the_proof_worthless` |
| Ouverture sans effet : preuve oubliée | `screen_boat_chest.py`, `open_chest` | `OpenTests.test_a_press_without_effect_forgets_what_was_known` |
| Bateau de la session, visé, mains vides, accroupissement maintenu, bloc visé sans menu | `screen_boat_chest.py`, `open_chest` | `OpenTests.test_refusals_press_nothing` (un cas par motif) |
| Bloc derrière le bateau interactif, douteux ou non lu ; urgence ou focus pendant qu’il est nommé (C9) | `screen_boat_chest.py`, `open_chest` ; `screen_boat.py`, `_clickable` | `EngineTests.test_a_block_behind_the_boat_that_forbids_a_click_presses_nothing` |
| Menu d’un autre coffre | `screen_boat_chest.py`, `_prove_open` | `OpenTests.test_the_menu_of_a_block_is_not_the_chest_of_the_boat` |
| Joueur monté à bord reconnu | `screen_boat_chest.py`, `_prove_open` | `OpenTests.test_a_player_seated_instead_is_reported_aboard` |
| Jour, mains vides | `boat_chest.py`, `plan_chest` | `EngineTests.test_the_chest_opens_by_day_with_empty_hands_only` |
| Menu du bateau seulement, stock, pile entière | `boat_chest.py`, `plan_chest` ; `screen_boat_chest.py`, `_transfer` | `EngineTests.test_transfers_keep_the_rules_of_the_chests` |
| Urgence, focus : rien ne suit, relecture seule | `screen_boat_chest.py`, `_prove_open` | `OpenTests.test_an_interruption_sends_nothing_more_then_the_menu_is_read_again`, `EngineTests.test_a_cut_opening_is_settled_by_readings_alone` |
| Trajet : bateau laissé et signalé, une seule demande | `travel_run.py`, `Crossing._recover` | `TripTests.test_a_trip_leaves_the_boat_whose_chest_is_not_proven_empty_and_tells_where` |
| Laisse jamais offerte | `boat_chest.py`, `leash_offer` | `RuleTests.test_the_leash_is_never_offered_without_a_proof_in_the_game_data` |

Dans ces tests, le clic de transfert est remplacé par un déplacement simulé ; il est éprouvé par les tests des coffres.

### Limites de C4

- Entre la dernière lecture et le coup, un autre joueur ou un entonnoir peut remplir le coffre : le délai borne ce risque, il ne l’annule pas.
- Un bateau de mod dont ni l’objet ni l’entité n’annonce un contenu (`CONTAINER_WORDS`) est tenu pour un bateau simple.
- Un curseur resté sur une case du coffre à l’ouverture laisse le contenu inconnu : le bateau n’est alors pas repris.
- Si une infobulle cache le titre après un transfert, celui-ci reste incertain jusqu’à la réconciliation.
- Dans un bateau à coffre, le joueur est peut-être assis un peu en avant du centre : la place de descente est à mesurer.

**À qualifier** : clic accroupi, menu de 27 cases, `PROOF_SECONDS`, `PROOF_PLACE`, `CONTAINER_WORDS`, `LEASH_VERSION`, hauteur des yeux accroupi de `tests/boat_sim.py`.

## C3 : pêche

**Simulation seulement : rien n'a été essayé dans Minecraft.** But `{"kind": "fish", "quantity": n, "item"?: id, "seconds"?: s}` (PEC-01) : `quantity` 1 à 64, `seconds` 60 à 600 (300 par défaut). Sans `item`, seuls `cod`, `salmon`, `tropical_fish` et `pufferfish` comptent ; les autres gains sont rendus dans `other`.

**À mesurer en premier en jeu : la cadence de capture de la bande du bouchon, et la durée des relectures de santé et de visée.** Si elles dépassent 0,35 s, chaque lancer s'arrête en `frames_too_sparse`, sans ferrer.

La manageuse demande seulement `fish`. Le but tient la canne (`hold_item`), lit l'inventaire, **vise l'eau**, puis enchaîne la capacité interne `fish_once` (`fishing.py`, `runtime/screen_fishing.py`) : une impulsion de `key.use`, suivi du bouchon, une seconde impulsion, puis relecture de l'inventaire. Un succès n'est compté que sur un gain relu après un ferrage.

**Visée.** Si F3 ne montre pas déjà de l'eau, le but choisit une case d'eau vue (`control.fluids`) entre 3 et 8 blocs, au plus 5 blocs sous les pieds, dans la zone, la plus proche de 5 blocs d'abord. Sans case connue, un seul `scan_area` sur la bande du sol. Il regarde la case (`scan_area` avec `targets`) et relit F3 ; au plus 3 cases. Sinon `no_water_in_range` ou `water_not_targeted`, sans lancer. **Aucun déplacement** : le joueur doit être placé près de l'eau.

**Regard relevé.** Le bouchon part dans l'axe du regard, donc près du viseur, qui n'est pas lu. Après le lancer, le regard est relevé de 10° (`look_by`) pour que le bouchon apparaisse dessous, puis rendu après la traction. Après un arrêt motivé, il reste relevé. Le décalage réel à l'écran est à qualifier (il dépend du champ de vision et de la distance) ; si le bouchon reste sous le viseur : `bobber_unreadable` ou `bobber_ambiguous`.

**Issues.** Seuls un ferrage et un retrait sans prise sont confirmés ; toute autre issue connue est rendue `failed` avec son motif (champ `fish`). Après une interruption, `line_in_water` vaut `true` seulement si la réconciliation relit le bouchon, sinon inconnu ; aucune entrée.

**Touche.** La tête rouge du bouchon est cherchée devant le joueur, hors du carré du viseur (les axes de F3 y dessinent un trait rouge). Après 2,5 s et 6 images stables, une touche est une descente sur 2 images consécutives. Au-delà de 0,35 s entre deux images, aucune conclusion.

**Cadence.** Seule la bande du bouchon est capturée. La lecture réduite de F3, comparable, a été mesurée à 11 ms en jeu : la cadence est jugée suffisante pour une touche de 1 à 2 s, mais celle de la bande du bouchon n'a pas été mesurée.

La capacité n'est offerte qu'avec la vue de jeu, l'échelle d'interface connue, la capture par bande et les sprites de santé. La lisibilité du bouchon ne se sait qu'à l'eau : sinon arrêt motivé, sans ferrage.

### Gardes et tests de C3

Après un arrêt motivé, aucune entrée : la ligne restée à l'eau est signalée (`line_in_water`).

| Garde | Motif | Tests |
| --- | --- | --- |
| Canne tenue et eau visée avant de lancer | `rod_not_held`, `water_not_targeted` | `test_fishing.py` : `CastTests.test_refusals_send_nothing` |
| Santé basse ou illisible, dégât | `low_health`, `health_unknown`, `damage_taken` | `test_refusals_send_nothing`, `test_health_and_water_watched_while_waiting`, `test_damage_just_before_the_strike` |
| Canne presque usée (barre sous 3 px sur 13) | `rod_worn`, `rod_wear_unreadable` | `test_refusals_send_nothing`, `RodWearTests` |
| Bouchon déjà visible avant le lancer | `line_already_out` | `test_refusals_send_nothing` |
| Bouchon absent, ambigu, perdu, scène sombre | `bobber_unreadable`, `bobber_ambiguous`, `too_dark` | `test_stops_without_striking`, `BobberTests` |
| Images trop espacées, vue déplacée | `frames_too_sparse`, `view_moved` | `test_stops_without_striking` |
| Une image isolée n'est pas une touche | (aucune prise) | `test_single_dipped_frame_is_not_a_bite`, `test_idle_bobbing_is_not_a_bite` |
| Visée perdue pendant l'attente | `water_lost` | `test_health_and_water_watched_while_waiting` |
| Arrêt d'urgence, perte de focus | `stopped`, `focus_lost` | `test_emergency_and_focus_send_nothing_more`, `ScreenRunTests` |
| Bouchon encore là après la traction | `line_not_reeled` | `test_line_not_reeled` |
| Inventaire plein | `inventory_full` | `test_fish_goal.py` : `test_full_inventory_never_casts` |
| Gain relu, objet demandé | `no_gain`, `quantity_reached` | `test_fish_goal.py` : `RunTests`, `CatchTests` |
| Durée, lancers sans touche | `budget_exhausted`, `no_bite` | `test_duration_reached_stops_casting`, `test_no_bite_and_duration` |
| Eau visée choisie, aucune eau à portée | `no_water_in_range`, `water_not_targeted` | `test_fish_goal.py` : `AimTests` ; `test_fishing.py` : `test_cast_cells_are_deterministic_and_in_range` ; `test_fish_engine.py` : `test_water_known_but_not_aimed_is_aimed_first` |
| Regard relevé, sinon arrêt | `look_failed` | `test_view_raised_after_the_cast_and_given_back` |
| Relectures de santé ou de visée trop lentes | `frames_too_sparse` | `test_slow_checks_stop_without_striking` |
| Capacité offerte seulement si tout est lisible | `fishing_unavailable` | `test_fish_engine.py` : `OfferedTests` |
| Lecture de l'écran : zone, viseur, échelle, usure, santé | | `test_fish_engine.py` : `PortsTests` |
| F8 et perte de focus, pendant l'attente et avant le ferrage, puis réconciliation | `failed`, aucune entrée | `test_fish_engine.py` : `JourneyTests` |

### À qualifier et limites

- Constantes en tête de `fishing.py` et `fish_run.py` : couleur et taille du bouchon, descente d'une touche, délais, zone lue, barre de durabilité.
- Une touche se reconnaît au bouchon disparu sous l'eau pendant trois images de suite (mesuré en jeu ; la houle ne le cache jamais plus de deux). Un bouchon qui tombe dans le carré du viseur n'est pas ferré : arrêt `bobber_unreadable` ou `bobber_ambiguous`.
- Pas de déplacement vers l'eau (`travel*.py` non modifiés).
- Une ligne déjà à l'eau dont le bouchon est sous le viseur n'est pas vue avant le lancer : l'impulsion la ramène, puis arrêt `bobber_unreadable` avec `line_in_water` annoncé vrai à tort.
- La nuit, sous la pluie ou avec un décor rouge, la lecture peut être refusée.
- Une canne rangée dont l'icône n'est pas identifiée donne `rod_not_held`.
- La santé et la visée sont relues chaque seconde, pas à chaque image.
- Les prises de mods ne comptent qu'avec `item`.

## C1 : seaux

**Partiel : simulation seulement, rien n’a été essayé dans Minecraft.** Décisions pures dans `src/minecraftia/bucket.py`, but dans `src/minecraftia/bucket_run.py`, exécution dans `runtime/screen_bucket.py` (sur le circuit de `ScreenBoater`). L’usage du seau dans les trajets relève de C2.

**But.** `{"kind": "bucket", "action": "fill" | "empty", "fluid": "water" | "lava", "at": [x, y, z], "pour_lava"?: true}`. `at` est la case exacte de la source à prendre ou à verser : le but n’en choisit jamais une autre. `pour_lava` est exigé pour verser de la lave, et refusé ailleurs. Les capacités `fill_bucket {at, fluid}` et `empty_bucket {at, fluid, explicit?}` sont **internes**.

**Déroulement.** Le but regarde les cases inconnues dont dépend la décision (`scan_area`), refuse si la case est interdite, s’approche par le calcul de trajet commun, tient le seau (`hold_item`), relit l’objet tenu, puis fait une seule demande. Avant l’unique impulsion de `key.use`, une lecture complète montre encore la source, ou la face d’appui et la case sans fluide.

**Bloc visé (corrigé en C8).** La lecture complète ne nomme que coffre, établi, four et lit : pour tout autre bloc, `target_type` est valide mais vide (`F3Format.block_type`). Le seau prenait ce vide pour une visée non lue et aurait toujours refusé devant de la pierre. L’identifiant vient maintenant d’une lecture réduite (`aimed_block`, partagée avec les potions), faite juste avant chaque lecture complète qui précède l’appui, et retenu seulement si les deux désignent la même case. Bloc plein ordinaire, ou rien de visé : permis. Visée ou identifiant non lus : `target_unread`. Bloc interactif : `interactive_target`. Tout autre bloc (pupitre, chaudron, bloc de mod) : `support_refused`. Après l’appui, cette lecture n’est plus faite : la preuve n’en dépend pas.

**Preuve.** Objet tenu changé **et** source disparue ou apparue, sur une même lecture. La règle tient dans une seule fonction, `bucket.judge`. F3 distingue une source (`minecraft:water`) d’une eau qui coule (`minecraft:flowing_water`) : c’est la source qui est jugée. Avec une pile de seaux vides, la quantité tenue baisse de un et un seau plein de plus apparaît dans une case libre de la barre rapide ; sans case libre lue, la demande est refusée.

| Lectures après l’appui | Issue |
| --- | --- |
| Les deux preuves | `filled` ou `emptied` |
| Ni l’une ni l’autre, prouvé des deux côtés | `failed`, `no_effect` |
| Eau qui se renouvelle : seau relu plein | `filled` |
| Autrement une seule, ou lecture manquante | incertain ; jamais renvoyé |

**Eau qui se renouvelle (décision du joueur, 2026-12-23).** « Le seau relu plein suffit quand l’eau se renouvelle. » Remplir dans un lac ou une rivière est donc admis.

- **Au moins deux sources voisines vues** à l’horizontale : il suffit d’un seau vide de moins et d’un seau d’eau de plus à la relecture.
- **Voisine inconnue** : le but la regarde s’il le peut, sans rien interdire. Eau disparue : preuve ordinaire. Seau relu plein et eau toujours là : les voisines sont relues, par le regard seul. Deux sources vues : `filled` ; sinon `failed`, motif `renewal_unproven`, rien en attente.
- **Bassin sans renouvellement connu, lave, seau à vider** : les deux preuves restent exigées. Un seau resté vide n’est jamais une réussite.

Dans le champ `bucket`, `proof` vaut `held_and_fluid` ou `held_renewing` (`null` sans réussite) et `fluid_present` dit si le fluide est à la case après l’appui (`null` : non lu).

Un effet incertain est relu sans aucune entrée. Des lectures concordantes, objet tenu lu, closent alors la demande en `failed` : `fluid_unchanged`, `held_unchanged` ou `effect_unknown`, avec l’objet tenu réellement lu. Rien ne reste en attente sans fin tant que l’écran se lit.

**Lave versée.** `bucket.pour_zone` calcule au pire où elle peut couler : chute, puis 4 cases à plat (8 dans le Nether). Refus si une case de ce trajet ou de son bord est inconnue ou n’est pas un bloc plein ordinaire, si un bloc inflammable connu est à 3 cases, si le joueur est à 2 cases ou moins, ou si aucun chemin connu, à plat, ne l’en éloigne à 5 cases. En pratique, elle se verse dans un trou à trois blocs du joueur, pas sur un sol plat.

### Gardes et tests de C1

**S** = `tests/test_screen_bucket.py`, **G** = `tests/test_bucket_goal.py`. Écrits pour échouer si la garde disparaît ; aucun retrait effectif n’a été exécuté.

| Garde | Fichier, fonction | Test |
| --- | --- | --- |
| Les deux preuves ensemble | `bucket.py`, `judge` | S `JudgeTests.test_only_the_two_proofs_together_are_a_success`, `EffectTests.test_a_single_proof_is_uncertain_then_closed_by_readings_alone` |
| Seau plein retrouvé hors de la pile | `bucket.py`, `held_effect` | S `FillTests.test_a_full_bucket_that_is_not_found_is_no_success` |
| Pile ou barre non lue, aucune case libre | `bucket.py`, `held_refusal` | S `FillTests.test_refusals_press_nothing` (`held_unknown`, `hotbar_unread`, `no_free_slot`) |
| Source vue, qui ne coule pas ; case exacte demandée | `bucket.py`, `site_refusal` | S `FillTests.test_refusals_press_nothing` ; G `test_a_lake_is_filled_from_the_very_cell_asked_for` |
| Eau qui se renouvelle : seau relu plein suffisant | `bucket.py`, `judge`, `renewal` | S `RenewingTests.test_a_full_bucket_is_enough_in_a_river_or_a_lake`, `test_from_a_stack_both_items_are_counted`, `EngineTests.test_a_lake_is_confirmed_by_the_bucket_and_an_unproven_doubt_leaves_nothing_pending` |
| Seau resté vide dans un lac : jamais une réussite | `bucket.py`, `judge` | S `RenewingTests.test_a_bucket_still_empty_is_never_a_success_in_a_lake`, `JudgeTests.test_with_a_known_renewal_only_a_full_bucket_counts` |
| Voisine inconnue levée après l’appui | `screen_bucket.py`, `_look_beside` | S `RenewingTests.test_doubtful_neighbours_are_read_after_the_press` ; avant l’appui : G `test_a_doubtful_neighbour_is_looked_at_and_never_forbids` |
| Voisine inconnue non levée : `failed`, rien en attente ni renvoyé | `screen_bucket.py`, `_prove` | S `RenewingTests.test_a_doubt_that_stays_is_a_known_failure_never_sent_again`, `test_after_an_interruption_a_doubt_is_settled_by_readings_alone` ; G `test_a_doubt_that_stays_after_the_press_is_told_with_the_bucket_read` |
| Bassin sans renouvellement connu : deux preuves | `bucket.py`, `renewal` | S `RenewingTests.test_the_ordinary_proof_is_kept_without_a_known_renewal` |
| Lave et vidage : jamais l’exception | `bucket.py`, `renewal` | S `RenewingTests.test_lava_and_pouring_always_need_both_proofs` |
| Source relue juste avant l’appui, entité, bloc interactif, objet tenu | `bucket.py`, `sight_refusal` | S `FillTests.test_refusals_press_nothing` (un cas par motif) |
| Bloc plein ordinaire nommé par la lecture réduite : permis (C8) | `screen_bucket.py`, `bucket_sight` ; `screen_tracker.py`, `aimed_block` | S `EngineTests.test_filling_and_emptying_are_confirmed_by_the_engine`, `AimedBlockTests.test_the_real_readers_name_an_ordinary_block_together` |
| Identifiant non lu, ou lu sur une autre case : `target_unread` (C8) | `screen_bucket.py`, `bucket_sight` | S `EngineTests.test_an_aim_that_is_unread_interactive_doubtful_or_an_entity_presses_nothing`, `test_a_full_reading_is_never_completed_by_a_guess` |
| Bloc interactif ou douteux que la lecture complète ne nomme pas (C8) | `bucket.py`, `sight_refusal` ; `screen_bucket.py`, `bucket_sight` | S `EngineTests.test_an_aim_that_is_unread_interactive_doubtful_or_an_entity_presses_nothing` |
| Urgence ou focus perdu pendant la lecture réduite : aucune entrée (C8) | `screen_tracker.py`, `aimed_block` | S `EngineTests.test_a_stop_or_a_lost_focus_while_the_block_is_named_presses_nothing` |
| Case où verser libre, face d’appui prouvée | `bucket.py`, `sight_refusal` | S `EmptyTests.test_refusals_press_nothing` |
| Eau dans le Nether | `bucket.py`, `site_refusal` ; `engine.py`, `plan_bucket` ; `bucket_run.py`, `BucketRun._start` | S `EmptyTests.test_water_is_never_poured_in_the_nether`, `EngineTests.test_the_engine_refuses_lava_without_a_request_the_nether_and_the_zone` ; G `test_water_in_the_nether_is_refused_before_any_input` |
| Lave : demande explicite | `bucket_run.py`, `parse_bucket_goal` ; `engine.py`, `plan_bucket` ; `bucket.py`, `site_refusal` | G `ParseTests.test_everything_else_is_refused_with_its_reason` ; S `EngineTests` (même test), `LavaTests.test_only_on_an_explicit_request` |
| Lave : près du joueur | `bucket.py`, `stand_refusal` | S `LavaTests.test_never_near_the_player` |
| Lave : chemin de retrait | `bucket.py`, `retreat` | S `LavaTests.test_never_without_a_known_way_back` |
| Lave : bloc inflammable connu | `bucket.py`, `site_refusal` | S `LavaTests.test_never_near_a_known_flammable_block` |
| Lave : case ou bord inconnu, chute trop longue | `bucket.py`, `pour_zone` | S `LavaTests.test_never_beside_an_unknown_cell`, `ZoneTests` |
| Marge d’une lave connue autour du joueur | `bucket.py`, `stand_refusal` | S `FillTests.test_refusals_press_nothing` (`lava_near`) |
| Une seule impulsion ; lecture postérieure à l’appui | `screen_bucket.py`, `_prove` | S `BucketCase.ended`, `EffectTests.test_a_reading_older_than_the_press_proves_nothing` |
| Urgence, focus, erreur : rien ne suit, puis relecture seule | `screen_bucket.py`, circuit de `ScreenBoater` | S `EffectTests.test_stop_focus_or_error_send_nothing_more_then_readings_settle`, `EngineTests.test_an_emergency_stop_is_settled_by_readings_alone` ; G `test_an_emergency_stop_or_a_lost_focus_is_followed_by_nothing` |
| Bassin rempli, eau toujours là : clos en `failed`, jamais renvoyé | `screen_bucket.py`, `_prove` | S `EngineTests.test_a_basin_still_full_is_closed_as_a_failure_and_never_pressed_again` ; G `test_an_uncertain_effect_is_read_again_and_never_sent_again` |
| Lecture du moteur contraire à la preuve | `screen_bucket.py`, `bucket_proven` | S `EngineTests.test_a_reading_that_contradicts_the_proof_is_not_confirmed` |
| Hors catalogue | `engine.py`, `Engine.permits` | S `EngineTests.test_internal_only` |
| Seau relu en main avant la demande | `bucket_run.py`, `BucketRun._grasp` | G `test_the_bucket_must_be_read_in_hand` |
| Regards et places bornés | `bucket_run.py`, `BucketRun._reach`, `_pour` | G `test_a_cell_that_stays_unknown_is_a_refusal_that_names_it`, `test_a_view_that_fails_is_tried_from_a_few_other_places` |

### Limites de C1

- Le renouvellement se juge sur deux sources voisines à l’horizontale, sans regarder le bloc du dessous. Son délai, environ 0,25 s, est une valeur supposée, à qualifier.
- Une pile de seaux exige une case libre dans la barre rapide : un seau plein rangé ailleurs ne serait pas vu.
- Une source peut laisser place à une eau qui coule : la source est alors comptée disparue.
- En créatif, l’objet tenu ne change pas : jamais une réussite.
- La ligne de fluide doit être à l’écran au moment de l’appui. Contre un bloc aux nombreuses étiquettes (herbe), elle peut en sortir : `fluid_unread`.
- Seuls des blocs `minecraft:` pleins servent d’appui. Une dimension de mod où l’eau s’évapore n’est pas reconnue d’avance.
- Dans la carte, une lave ramassée reste de la lave tant qu’une lecture ne désigne pas sa case.
- La clé `placing` ne régit pas le seau : elle ne porte que sur des blocs.
- Chaque lecture complète qui précède l’appui est elle-même précédée d’une lecture réduite, étalonnage compris : durée ajoutée non mesurée en jeu. Un bloc remplacé sur la même case entre les deux lectures ne serait pas vu.

**À qualifier**, aucune valeur mesurée : les constantes en tête de `bucket.py`, `BucketLimits` et les bornes en tête de `bucket_run.py`. `tests/bucket_sim.py` suit le jeu **de mémoire**.

## D2 : combat dans l'eau

**Partiel : simulation seulement, rien n'a été essayé dans Minecraft.** `fight_entity` accepte un joueur lu dans une eau **vue** (SUB-03), avec la permission `fighting` existante et elle seule. Décisions pures dans `src/minecraftia/water_combat.py`, exécution dans `runtime/screen_water_combat.py` (`ScreenWaterFighter`, sous-classe de `ScreenSwimmer`). Le combat à terre garde son propre code ; seul ajout avant lui, le refus `breathe_first` ci-dessous. Aucun but n'appelle ce combat en surface ; le but interne des monuments ([D5](#d5--monuments-sous-marins)) emploie celui de [D8](#d8--combat-tête-sous-leau-fatigue-de-minage).

**Déroulement.** Le saut est tenu pendant tout le combat : le joueur remonte, puis garde la tête hors de l'eau. Il tourne le regard, mais n'avance **jamais** vers la cible. Avant chaque coup, une lecture complète montre la cible ; au-delà de 0,5 s, elle est refaite. L'arme est choisie dans la barre rapide comme à terre, puis lue en main avant le premier coup (`weapon_unproven` sinon). Coups, durée et recherche du regard gardent les bornes de `combat.py` : 20 coups et 30 s au plus.

**Créatures.** Dans l'eau, l'entité doit être autorisée par `fighting` **et** figurer dans `HOSTILE` (créatures hostiles vanilla, noyé et gardiens compris). Animaux, neutres et entités de mods : refus `not_hostile`, sans entrée.

**Respirer d'abord.** Air à 10 ou moins, non lu, ou lu plein sous l'eau sans tête prouvée sortie depuis 2 s : aucun coup. Le combat reprend quand une lecture montre la tête sortie et l'air à 16 ou plus. Au bout de 4 s sans tête sortie (`not_surfaced`) ou de 10 s sans air suffisant (`low_air`, `air_unknown`), il est abandonné. Le temps passé à respirer compte dans la durée du combat.

**Fuite.** La tête ressort toujours d'abord.

| Arrêt | Issue gagnée |
| --- | --- |
| `low_health` : santé sous le seuil `survival` | Berge connue, dans l'ordre de `leave_water` (au ras de l'eau, puis la plus proche), 30 s au plus ; sans berge connue, la surface |
| `hurt_unseen` : santé en baisse alors que la dernière lecture ne montre pas la cible | De même |
| `low_air`, `air_unknown`, `health_unknown`, `not_surfaced` | La surface |

Une baisse de santé face à une cible montrée n'arrête pas le combat tant que le seuil est respecté : ce sont les coups échangés, rendus dans `damage_taken`. Pendant la fuite, coups reçus et santé basse n'arrêtent plus le joueur ; air, tête, zone et lisibilité restent gardés.

**Trident d'un noyé, rayon d'un gardien : fuite, jamais de poursuite.** F3 ne montre une entité qu'à portée de coup (de mémoire, à qualifier). Une créature à distance n'est donc pas visée : au départ, refus `entity_not_targeted` ; en combat, recherche bornée du regard, puis `gone` ou `lost_target`. Si elle blesse le joueur pendant ce temps : `hurt_unseen` et fuite.

**Compte rendu.** Le champ `fight` garde sa forme et gagne `in_water` (`null` : non prouvé), `head_out`, `breaths` et `escape` (`{goal, status, reason, bank}`). Comme à terre, un combat fini ou abandonné est `confirmed`, son issue étant dans `fight.status`, et rien n'est en attente. Une fin non prouvée est `uncertain`. À la fin, les touches sont relâchées : si `in_water` n'est pas `false`, l'appelant doit enchaîner `leave_water` ou `stay_afloat`.

**Interruption.** Arrêt d'urgence et focus perdu : tout est relâché, rien ne suit, `in_water` le signale ; une relecture sans entrée réconcilie. Erreur imprévue : une remontée bornée, comme pour la nage.

**Où se mène le combat.** Dans l'eau si `swim.locate` y lit le joueur. À terre s'il est assis dans le bateau de la session, ou posé au-dessus de la surface. Si des bulles manquent alors que ni l'eau ni la terre ferme ne sont prouvées, le combat est refusé (`breathe_first`).

### Gardes et tests de D2

**W** = `tests/test_water_combat.py`, **S** = `tests/test_screen_water_combat.py`. Écrits pour échouer si la garde disparaît ; aucun retrait effectif n'a été exécuté.

| Garde | Fichier, fonction | Test |
| --- | --- | --- |
| Permission `fighting`, entité autorisée et visée | `screen_water_combat.py`, `run_water_fight` | S `RefusalTests.test_without_the_permission_nothing_is_pressed`, `test_other_entities_are_refused_without_input` |
| Créature hostile connue | `water_combat.py`, `entity_refusal` | W `EntityTests` ; S `RefusalTests.test_other_entities_are_refused_without_input` |
| Cible montrée avant chaque coup | `screen_water_combat.py`, `_seek` | S `StopTests.test_a_lost_target_is_never_struck` |
| Lecture encore récente à l'appui | `screen_water_combat.py`, `_round` | S `StopTests.test_a_reading_grown_old_before_the_press_is_taken_again` |
| Air bas ou inconnu : aucun coup avant tête sortie et air prouvé | `water_combat.py`, `FightWatch._judge_air` | W `WatchTests.test_air_must_be_proven_and_the_head_out_before_fighting_again`, `test_a_full_air_is_doubted_after_two_seconds_under_water` ; S `BreathTests` |
| Remontée et attente de l'air bornées | `water_combat.py`, `FightWatch._judge_air` | S `BreathTests.test_an_air_that_does_not_come_back_ends_the_fight_at_the_surface`, `test_a_head_that_never_comes_out_is_uncertain_and_never_strikes` |
| Santé basse : fuite vers une berge connue | `water_combat.py`, `FightWatch._judge_health`, `escape_goal` | S `FlightTests.test_low_health_leads_to_a_known_bank_despite_new_wounds`, `test_a_low_health_at_the_start_allows_no_blow` |
| La fuite continue malgré les coups, bornée en durée | `water_combat.py`, `FleeWatch` | W `FlightTests.test_wounds_do_not_stop_a_flight_but_air_and_time_do` ; S `FlightTests` |
| Sans berge connue : surface | `water_combat.py`, `escape_goal` | S `FlightTests.test_without_a_known_bank_the_surface_is_the_way_out` |
| Blessé par une cible non montrée : fuite | `water_combat.py`, `FightWatch._judge_health` | S `FlightTests.test_a_wound_from_a_target_that_is_not_shown_makes_the_player_flee` |
| Aucune avance vers la cible | `screen_water_combat.py`, `_round` | S `VictoryTests.test_hostile_creatures_are_struck_until_gone_with_the_head_out` |
| Arme prouvée en main avant le premier coup | `screen_water_combat.py`, `_strike` | S `VictoryTests.test_a_weapon_that_is_not_proven_allows_no_blow` |
| Coups et durée bornés | `combat.py`, `FightMachine` ; `screen_water_combat.py`, `_judge` | S `StopTests.test_blows_and_time_are_bounded` |
| Zone, santé non lue, lectures perdues ou vieilles | `water_combat.py`, `FightWatch.step` | W `WatchTests` ; S `StopTests.test_the_zone_and_an_unknown_health_stop_it` |
| Urgence, focus : rien ne suit, puis relecture seule | `screen_swim.py`, `_hold` ; `screen_water_combat.py`, `_full`, `water_fight_proven` | S `InterruptionTests` (coup, respiration, recherche, fuite) |
| Erreur imprévue : remontée seule | `screen_swim.py`, `_rise_after` | S `InterruptionTests.test_an_unexpected_error_is_followed_by_a_bounded_rise_only` |
| Eau non vue et bulles manquantes : refus | `screen_water_combat.py`, `refuse_unseen_water` | S `RefusalTests.test_bubbles_missing_in_unseen_water_mean_breathing_first` |
| Combat à terre inchangé, joueur en mouvement refusé | `screen_water_combat.py`, `fights_in_water` ; `engine.py`, `plan_observed` | S `LandTests` ; `tests/test_screen_fight.py` inchangé |

### Limites de D2

- Pendant une lecture complète (environ 0,16 s mesurés à terre), aucune autre garde ne joue.
- Un joueur qui tombe à l'eau pendant un combat commencé à terre n'est pas repris par ce combat.
- Dans une eau non vue et l'air encore plein, rien ne distingue un joueur posé au fond d'un joueur à terre : le combat à terre s'y mène.
- Sous une eau couverte ou un plafond, la remontée échoue : `not_surfaced`, puis l'appelant décide.
- La fatigue infligée par un grand gardien et les épines d'un gardien ne sont pas lues : seule la santé compte.
- `gone` ne prouve pas la mort de la créature.

**À qualifier**, aucune valeur mesurée : `WaterFightLimits`, `HOSTILE`, la portée de « Targeted Entity » dans l'eau et la visée d'une cible par un nageur qui monte et descend.

## C5 : passagers

**Partiel : simulation seulement, rien n’a été essayé dans Minecraft** (BAT-09).

**Ce que C5 ne fait pas :**

- **Attirer l’animal** : la session attend qu’il touche le bateau, elle ne le mène pas jusque-là.
- **Voir le passager pendant la navigation** : l’écran ne le montre pas. Une perte n’est constatée qu’à terre.
- **Le faire descendre sans laisse** : refus `lead_not_held`.
- **Répondre à un but** : aucun but ne demande de transporter un animal. Seule `check_rider` est appelée, par les trajets, quand le bateau de la session a déjà un passager.

Décisions pures dans `src/minecraftia/boat_rider.py`, exécution dans `runtime/screen_boat_rider.py`, gardes dans `ScreenSailer.recover` et `ScreenBoater.board`. Les trois capacités sont **internes**.

| Capacité | Départ | Issue réussie |
| --- | --- | --- |
| `load_rider {entity, seconds?}` | À terre, immobile, à portée du bateau de la session, sans coffre et lu libre ; `entity` : poule, vache, chèvre, champimeuh, cochon ou mouton ; attente de 5 à 60 s, 30 par défaut | `loaded` : animal lu à bord deux fois |
| `check_rider` | À terre, animal déjà monté par `load_rider` | `rider_aboard`. Absent : `rider_lost`, rendu `failed`, avec `lost` (animal, dernière place où il a été lu à bord) |
| `unload_rider` | De même, une laisse en main (`hold_item`) | `unloaded` : laisse consommée **et** place relue libre |

**Montée : aucune touche.** De mémoire, une créature monte d’elle-même dans un bateau **sans joueur** qui la touche : contre la berge, le bateau touche un animal qui la longe. La session attend et regarde ; elle ne pousse pas l’animal et n’écrit pas comment l’attirer. S’il ne vient pas : `not_loaded`.

**Transport.** `board_boat`, `sail_segment` et `leave_boat`, comme sans passager. Pour monter, la touche vise un point de la coque devant l’animal, jamais lui. Le joueur est alors assis 0,2 bloc en avant du centre : l’accostage est plus serré et la portée de descente réduite d’autant.

**Descente.** Une impulsion de `key.use`, laisse en main, sur l’animal lu juste avant. De mémoire, attacher une laisse à un animal assis le fait descendre. L’animal reste attaché au joueur. Sans laisse, refus `lead_not_held` : il n’existe pas d’autre geste offert, et le bateau n’est jamais cassé pour le libérer.

### Ce qui se prouve, et ce qui ne se prouve pas

F3 nomme la première entité sur le rayon du regard.

- **Place libre** : neuf points du dessus de la coque, tous lus « bateau ». Bateau décalé : examen recentré, quatre examens au plus, sinon `boat_ambiguous`.
- **À bord** : l’animal est lu au-dessus de la coque, et un point de la coque **plus proche du joueur**, dans le même plan, est lu aussi. Une créature debout devant le bateau cacherait ce point : elle donne `rider_hidden`, jamais « à bord ».
- **Pendant la navigation, la présence n’est pas prouvable** : de mémoire, le jeu ne désigne pas les entités du véhicule où l’on est assis. Le passager est `unverified` dès que le joueur monte. Une perte en route n’est donc constatée qu’à terre, par `check_rider`, et la place rendue est la dernière où l’animal a été lu, pas celle de la perte.

### Bateau jamais frappé s’il est peut-être occupé

`recover_boat` refuse avant le regard si la session a un passager (`rider_aboard`, `rider_unverified`). Sinon elle examine la place entière avant le premier coup, puis vise le **dessus** de la coque en son centre : le rayon du coup traverse la place du passager, et chaque lecture qui montre le bateau la montre libre. Créature lue : `boat_occupied` ou `other_entity`. Dans tous ces cas, aucun coup de plus, bateau laissé, `left` donne `{item, at}`.

Un bateau occupé par une créature inattendue n’est pas non plus utilisé : `board_boat` et `load_rider` refusent sans appui, avec leur motif.

**Trajets.** Après la descente, `Crossing._recover` demande `check_rider`. Passager à bord ou non relu : bateau laissé et signalé, le trajet continue. Passager perdu : signalé, le trajet est choisi de nouveau, et le bateau est repris. Le compte rendu gagne `rider {entity, state, last_seen?}`.

**Interruption.** Arrêt d’urgence, focus perdu : tout est relâché, aucune entrée ne suit. La réconciliation ne tourne pas le regard, donc ne peut pas relire la place : elle clôt en `failed` (`unload_unproven`), passager `unverified`. `check_rider` tranche ensuite.

**Place du joueur après l’appui d’`unload_rider`.** L’appui a pu le faire monter. `in_boat` et `in_water` valent donc `null` dès qu’il part, jusqu’à des lectures postérieures concordantes : joueur assis, `boarded_instead` ; immobile à terre, `in_boat` à `false` ; dans l’eau, `in_water`. Rien d’établi : issue incertaine, `place_unproven`, que la réconciliation relit sans aucune entrée. `load_rider` et `check_rider` n’appuient sur aucune touche : elles ne déplacent pas le joueur.

### Gardes et tests de C5

Tests dans `tests/test_screen_boat_rider.py`. Écrits pour échouer si la garde disparaît ; aucun retrait effectif n’a été exécuté.

| Garde | Fichier, fonction | Test |
| --- | --- | --- |
| Passager connu de la session : refus avant le regard | `boat_rider.py`, `rider_refusal` ; `screen_sail.py`, `recover` | `StrikeTests.test_a_rider_the_session_knows_is_guarded_before_the_gaze`, `RuleTests.test_a_known_rider_forbids_every_strike` |
| Créature à bord : aucun coup, place signalée | `screen_sail.py`, `_spot` | `StrikeTests.test_any_creature_aboard_leaves_the_boat_and_tells_where` |
| Place examinée en entier avant le premier coup | `screen_sail.py`, `_unridden` | `StrikeTests.test_small_creatures_away_from_the_middle_are_found_before_the_first_strike` |
| Créature montée, ou passée devant, entre deux coups | `screen_sail.py`, `_break` | `StrikeTests.test_a_creature_that_boards_between_two_strikes_stops_them`, `test_an_animal_before_the_boat_at_the_moment_of_the_strike_is_not_struck` |
| Examen trop vieux ou fait ailleurs : refait | `boat_rider.py`, `clear_refusal` | `StrikeTests.test_an_old_proof_is_made_again_before_the_next_strike`, `RuleTests.test_the_proof_of_a_free_place_ages_and_belongs_to_one_place` |
| Entité non lue : aucun coup | `screen_sail.py`, `_aimed` | `StrikeTests.test_an_entity_not_read_after_a_strike_stops_them` |
| Place non lue en entier : jamais dite libre | `boat_rider.py`, `find_place` | `RuleTests.test_a_place_not_read_whole_is_never_free`, `test_a_boat_a_little_aside_is_centred_again` |
| Créature inattendue : bateau non utilisé | `boat_rider.py`, `board_point` ; `screen_boat.py`, `_find` | `BoardTests.test_a_boat_with_an_unexpected_creature_is_not_used` |
| Appui sur la coque, jamais sur le passager ; passager absent ou remplacé | `boat_rider.py`, `board_point`, `hull_before` | `BoardTests.test_the_player_boards_beside_the_rider_by_pressing_on_the_hull`, `test_a_rider_absent_or_replaced_is_told_before_any_press` |
| Animal devant le bateau : jamais « à bord » | `boat_rider.py`, `hull_before` ; `screen_boat_rider.py`, `_occupant` | `LoadTests.test_an_animal_standing_before_the_boat_is_not_aboard`, `CheckTests.test_what_is_not_read_stays_unverified` |
| Autre créature montée ; attente bornée | `screen_boat_rider.py`, `load` | `LoadTests.test_another_creature_makes_the_boat_unusable`, `test_the_wait_is_bounded` |
| Refus sans appui, un cas par motif | `screen_boat_rider.py`, `_ready`, `load`, `unload` | `LoadTests.test_refusals_press_nothing`, `UnloadTests.test_refusals_press_nothing` |
| Animal relu juste avant l’appui | `screen_boat_rider.py`, `unload` | `UnloadTests.test_the_animal_must_be_read_just_before_the_press` |
| Laisse consommée et place libre, ensemble | `screen_boat_rider.py`, `_prove_unload` | `UnloadTests.test_an_animal_still_aboard_is_never_said_down`, `test_an_empty_boat_without_the_lead_used_is_a_lost_rider`, `test_a_lead_without_effect_is_a_known_failure`, `test_an_animal_that_hides_the_boat_proves_nothing` |
| Place du joueur inconnue dès l’appui, puis relue ; joueur monté à bord reconnu | `screen_boat_rider.py`, `_prove_unload`, `_whereabouts` | `UnloadTests.test_a_cut_press_sends_nothing_more_and_the_rider_stays_unverified`, `test_a_player_seated_instead_is_reported_aboard`, `test_a_player_seated_during_a_cut_is_found_aboard_by_readings_alone`, `test_the_place_of_the_player_comes_from_readings_made_after_the_press` |
| Présence inconnue dès que le joueur est assis | `screen_boat.py`, `_prove_board` | `EngineTests.test_an_animal_is_loaded_carried_and_unloaded_then_the_boat_is_taken_back` |
| Passager perdu : signalé, dernière place | `screen_boat_rider.py`, `_told` | `CheckTests.test_a_rider_lost_on_the_way_is_told_with_its_last_place`, `EngineTests.test_a_rider_lost_on_the_way_is_a_failure_then_the_boat_is_free_again` |
| Trajet : bateau occupé laissé ; perte signalée, trajet revu | `travel_run.py`, `Crossing._recover`, `_rider_gone` | `TripTests.test_a_trip_leaves_the_boat_with_its_rider`, `test_a_rider_lost_on_the_way_is_told_and_the_trip_goes_on` |
| Urgence, focus : rien ne suit, relecture seule | `screen_boat_rider.py`, `load`, `_prove_unload` | `LoadTests.test_an_emergency_stop_or_a_lost_focus_ends_the_wait`, `UnloadTests.test_a_cut_press_sends_nothing_more_and_the_rider_stays_unverified`, `EngineTests.test_a_cut_press_is_closed_without_any_input` |
| Hors catalogue, durée bornée | `engine.py`, `Engine.permits`, `INTERNAL_RULES` | `EngineTests.test_internal_only_and_bounded` |

### Limites de C5

- Entre la lecture et le coup, une créature peut encore monter ou passer : le risque est réduit à cet intervalle, pas annulé.
- Une créature plus basse que le bord de la coque n’est pas vue. Pendant la série de coups, seul le centre est relu.
- Un second animal de la même espèce n’est pas toujours distingué du premier : le bateau est alors plein et l’embarquement échoue (`not_boarded`).
- De mémoire, un animal descendu peut remonter après environ 3 s s’il touche encore le bateau. Il faut l’éloigner, ou reprendre le bateau aussitôt.
- Un bateau à coffre n’a qu’une place : `one_seat`.
- Un animal debout sur la coque n’est pas un passager. Mesuré en jeu : assis dans un bateau, ses pattes sont 0,375 bloc plus bas ; un regard juste au-dessus du dos d’un passager assis tranche. Sur un radeau, l’écart n’est que de 0,06 bloc : `load_rider` y est refusé, `raft_unproven`. Un jeune debout échappe à cette preuve.
- Dessus de la coque hors de portée (bateau posé à 3 blocs) : l’examen n’a pas lieu, la coque lue sur le regard suffit, pour monter comme pour frapper.
- Chaque embarquement et chaque reprise ajoutent au moins neuf regards, dont la durée réelle est à mesurer. `Pace` les compte depuis [C6](#c6--bateau-fabriqué-pendant-un-trajet-bateau-à-coffre-repris).

**Mesuré en jeu le 2026-12-25** (vanilla 1.20.6) : hauteur des six animaux assis, désignation par F3 d’un animal assis, place du joueur devant un passager (0,197 bloc), descente du cochon par la laisse. **À qualifier** : conditions de la montée spontanée, laisse pour les autres animaux, les autres bornes en tête de `boat_rider.py`, créatures de `tests/boat_sim.py`.

## D1 : effets et potions

**Partiel : simulation seulement, rien n’a été essayé dans Minecraft.** Décisions pures dans `src/minecraftia/effects.py` et `src/minecraftia/potions.py`, exécution dans `runtime/screen_effects.py` et `runtime/screen_potion.py`. Deux capacités **internes** : `read_effects {}` et `drink_potion {effect, seconds}`. Seuls les buts internes de [D4](#d4--épaves-et-ruines) et de [D5](#d5--monuments-sous-marins) les appellent. Aucune potion n’est préparée.

**Lire un effet (SUB-01).** Deux lectures se complètent, avec les icônes des ressources du client :

- **inventaire ouvert** : icône et durée de chaque effet, à droite du fond. C’est la seule source d’une durée ;
- **vue de jeu** : l’icône en haut à droite, relue même sous les lignes de F3. Elle dit seulement que l’effet est encore là.

Effets reconnus : respiration aquatique, vision nocturne, grâce du dauphin, force de conduit, résistance au feu. La durée lue vieillit avec l’horloge. L’effet devient absent dès que l’icône manque, n’a pas été revue depuis 0,5 s, ou que la durée a été lue il y a plus de 120 s. Il ne revient que par une nouvelle lecture de l’inventaire.

**Plongée.** La durée admise devient la durée restante moins 10 s, sans jamais descendre sous `water.max_dive_seconds`, que l’air du joueur suffit à couvrir. L’icône est relue à **chaque** lecture du nageur. Effet perdu ou plus lu : l’échéance ordinaire et le doute sur l’air plein reprennent à cette lecture, donc le plus souvent la remontée. La durée se lit avant d’entrer dans l’eau : `dive_to` n’ouvre jamais l’inventaire. La borne de 4 s de la remontée est inchangée : **six blocs au plus**, même avec l’effet. Le champ `swim` ajoute `breathing`.

**Boire (SUB-02).** `drink_potion` part de la potion **tenue** (`hold_item` ne distingue pas les potions entre elles). Il ouvre l’inventaire, lit les effets, lit le titre de l’infobulle, referme, tient `key.use` 2 s au plus, relâche dès que l’icône apparaît, puis relit l’inventaire. `seconds` est la durée dont la sous-mission a besoin.

**Visée.** Avant toute entrée, puis juste avant de boire : rien de visé, ou un bloc plein ordinaire, est permis. L’identifiant du bloc vient d’une lecture réduite, car la lecture complète ne nomme que coffre, établi, four et lit. Visée ou identifiant non lus : `target_unread`. Bloc interactif ou entité lus : `target_interactive`. Tout autre bloc (pupitre, pancarte, plante, bloc de mod) : `target_doubtful`.

Une demande refusée par le backend porte aussi le champ `potion` : `status` `refused`, `reason` égal au motif, `pressed` faux. Un refus du moteur lui-même (paramètre invalide, menu ouvert, capacité non offerte) ne le porte pas.

| Lectures après le maintien | Issue |
| --- | --- |
| Durée de l’effet augmentée **et** objet tenu changé | `drunk` |
| Ni l’une ni l’autre | `failed`, `effect_absent` |
| Une seule, ou lecture manquante | incertain ; à la relecture, `failed`, état `unknown` ; jamais renvoyé |

**Équipement.** `read_effects` survole le casque et les bottes. Respiration, Affinité aquatique et Agilité aquatique ne figurent dans `gear` que si leur ligne d’infobulle est lue exactement. Elles sont rendues à l’appelant et n’allongent pas la plongée.

### Gardes et tests de D1

**E** = `tests/test_effects.py`, **B** = `tests/test_dive_breath.py`, **P** = `tests/test_screen_potion.py`. Écrits pour échouer si la garde disparaît ; aucun retrait effectif n’a été exécuté.

| Garde | Où | Test |
| --- | --- | --- |
| Icône cachée, altérée, clignotante ou vue deux fois : absente | `effects.py`, `read_icons` | E `IconTests` |
| Durée ou icône douteuse dans l’inventaire : absente | `effects.py`, `read_panel` | E `PanelTests` |
| Durée qui vieillit, marge de 10 s, icône à revoir, oubli sans retour | `effects.py`, `EffectBook` | E `BookTests` |
| Bande illisible ou autre session : oubli | `screen_effects.py`, `Breath`, `breath_of` | E `BreathTests` |
| Air plein cru seulement avec l’effet prouvé | `air_watch.py`, `AirWatch.judge` | B `AirTests`, `MonitorTests` |
| Limite ordinaire dès que l’effet manque, même sous l’eau | `dive.py`, `DiveMonitor.step` | B `MonitorTests`, `BreathingDiveTests` (effet perdu, illisible) |
| Effet absent, trop court ou entamé avant la descente | `screen_dive.py`, `_admitted` | B `BreathingDiveTests` |
| Potion inutile, autre effet, à lancer, non lue, case vide | `potions.py`, `drink_refusal` | P `DecisionTests`, `DrinkTests` |
| Effets illisibles : rien n’est bu | `potions.py`, `drink_refusal` | P `test_effects_that_cannot_be_read_forbid_drinking` |
| Bloc interactif ou entité lus : `target_interactive` ; effet du clic inconnu : `target_doubtful` | `screen_potion.py`, `_aim_refusal` | P `test_a_block_that_would_react_to_the_click_is_refused_before_any_input`, `AimTests` |
| Visée ou identifiant non lus : `target_unread` | `screen_potion.py`, `_aim_refusal`, `_aimed_id` | P `test_a_target_that_is_not_read_is_refused_with_its_own_reason`, `AimTests` |
| Rien de visé, ou bloc plein ordinaire : permis | `screen_potion.py`, `_aim_refusal` | P `test_nothing_aimed_at_is_allowed`, `DrinkTests`, `AimTests` |
| Maintien borné, un seul, relâché dès l’icône vue | `screen_potion.py`, `_hold` | P `DrinkTests` |
| Les deux preuves ensemble | `potions.py`, `prove_drink` | P `DecisionTests`, `DrinkTests` |
| Enchantement exact, de la bonne pièce | `potions.py`, `enchantments` | P `NameTests`, `ReadTests` |
| Urgence et focus : rien ne suit, avant, pendant et après le maintien | `screen_potion.py`, `screen_effects.py` | P `InterruptionTests` ; B `test_a_stop_or_a_lost_focus_while_the_icon_is_read_sends_nothing_more` |
| Hors catalogue | `engine.py`, `Engine.permits` | P `test_it_is_internal_only` |

### Limites de D1

- Fenêtre trop étroite pour le grand panneau : le client n’écrit pas les durées, donc `effects_unread` et rien n’est bu.
- Une durée infinie (`∞`) n’est pas lue : effet absent.
- Un pack aux icônes d’une autre taille que 18 x 18 : effets absents.
- F3 affiché au-dessus des icônes peut en cacher trop : effet absent, jamais supposé.
- Un nom de potion ou d’enchantement hors des glyphes que lit déjà le lecteur d’infobulles (accents) reste illisible.
- Avec `dive_to`, une vraie perte d’effet laisse le temps de remonter de six blocs, profondeur la plus grande admise. Les trajets de [D7](#d7--trajet-immergé-sous-respiration-aquatique-prouvée) vont plus loin et n’ont **pas** cette garantie.
- Les enchantements lus ne changent aucune durée. Vision nocturne, grâce du dauphin et résistance au feu sont lues, mais aucune décision ne s’en sert.
- Plusieurs sortes de potions portées : `hold_item` peut prendre la mauvaise. Elle n’est pas bue (`potion_mismatch`), et le but de D4 ou de D5 n’en essaie pas d’autre.

**À qualifier**, aucune valeur mesurée : position et couleurs du panneau et des icônes (écrites de mémoire d’après 1.20.6), voile de F3, `ICON_MAX_AGE`, `DURATION_MAX_AGE`, `DRINK_SECONDS`, `DRINK_SETTLE`, coût de la bande relue à chaque lecture.

## C2 : seau en trajet

**Partiel : simulation seulement, rien n’a été essayé dans Minecraft.** Décisions et enchaînement dans `src/minecraftia/bucket_trip.py` (`BucketUse`), porté par `Crossing`. Aucune capacité nouvelle : chaque pas est un `hold_item`, `empty_bucket`, `fill_bucket`, `scan_area` ou `walk_segment` existant, avec sa preuve. `empty_bucket` et `fill_bucket` gagnent le paramètre interne `underfoot` : de l’eau seulement, dans la case du joueur. L’agent local ne verse jamais de lave de lui-même.

### Neutraliser la lave (LAV-02)

1. Un détour connu l’emporte toujours. Sinon, pour une même arrivée, le passage le moins long **en durée estimée** est choisi : blocs posés ou seau ; à égalité, les blocs. Le calcul est déterministe. Avec les durées supposées, les blocs l’emportent pour une ou deux cases de lave, le seau à partir de trois.
2. Le seau d’eau est pris en main hors de la marge, puis le joueur recule à trois cases du dernier bloc de sol avant la lave.
3. L’eau est versée sur ce bloc de sol. Le joueur attend qu’elle ait couvert la lave du passage (0,5 s et 0,25 s par case), puis la reprend, dans le même tour.
4. Quatre secondes plus tard, les cases mouillées redeviennent **inconnues**, puis sont relues avec la lave. Une case de lave n’est un sol qu’après deux lectures concordantes du bloc qui l’a remplacée ; quatre balayages au plus.
5. Le joueur revient au départ et suit les colonnes accroupi, comme sur un passage de blocs.

Si le seau échoue, il est écarté pour la suite du but et les blocs restent possibles. Refus dans `detail`, à la suite de celui des blocs : `evaporates` (Nether), `dimension_unknown`, `no_water_bucket`, `bucket_unavailable`, `water_left`, `lava_not_neutralised`, `passage_unproven`, `passage_unseen`, `stand_missed`, ou le motif de C1. Une lave que le but demande (à puiser) n’est jamais à portée de l’eau versée.

### Éteindre le joueur (LAV-03)

Seulement quand `escape_fire` finit par `no_known_water` sur un sol **sûr** : c’est la preuve qu’aucune eau connue n’est accessible. Le joueur gagne au besoin une place calme (trois pas et 10 s au plus), verse l’eau dans la case de ses pieds, est relu dans cette eau, puis la reprend.

**Exception à `fire_first`.** Elle ne vaut que pour deux demandes : tenir le seau d’eau, puis verser l’eau dans la case des pieds. Toutes ces conditions sont exigées :

- la dernière réaction a fini par `no_known_water` sur un sol sûr ;
- sur la lecture courante, le joueur est posé sur un sol sûr : ni contact avec la lave ou le feu, ni marge d’une lave connue ;
- aucune eau connue n’est accessible depuis cette place.

Tout autre `hold_item` ou `empty_bucket` suit la règle de B2. **Eau apprise entre-temps** : si elle est accessible, l’exception tombe, la demande est refusée sans entrée et la réaction y mène le joueur, car une eau connue éteint sans rien verser ni reprendre. Une eau vue mais inaccessible ne change rien.

La règle de [B2](#b2--lave-marge-et-réaction-durgence) reste entière : tant que rien de nouveau n’est lu depuis l’abandon, `fire_first` cède sa priorité à **toute** action. Un contact relu ailleurs, ou après une lecture sans contact, la lui rend même si les cartes n’ont pas changé (B5) : le seau est alors retenu tant que le joueur n’est pas relu sur un sol sûr.

Un refus (Nether, pas de seau) laisse le but continuer comme avant C2.

### Place, distance et position accroupie

Une eau qui coule pousse le joueur dans le sens du courant.

- **Devant la lave**, la source est toujours entre le joueur et la lave : le courant l’en éloigne. À trois cases, la source reste à portée (4,25 blocs) et l’eau atteint la lave avant lui. Derrière lui, quatre cases sur trois de large sont connues, praticables et hors de la marge ; aucune lave, eau ni trou connus à quatre cases ne détourne le courant.
- **Aux pieds**, les quatre côtés sont libres et aucun trou, eau ni lave n’est connu à cinq cases : l’eau s’étale pareillement de chaque côté, la poussée est nulle.
- **Pas de maintien accroupi pendant le versement.** De mémoire, s’accroupir retient au bord d’un vide mais n’empêche pas le courant de pousser. Cela abaisserait aussi l’œil, dont F3 ne donne pas la hauteur, et fausserait la visée. La place et la distance protègent donc seules le joueur. La traversée, elle, reste accroupie.

### Eau reprise ou signalée

L’eau est comptée comme restée en place dès la demande de versement, jusqu’à preuve de sa reprise (preuve de C1 : seau tenu et case). Une reprise refusée **sans entrée** est redemandée, quatre fois au plus ; un clic parti ne l’est jamais. Sinon, `water_left` donne `{at, proven}` (`proven` faux : versement non prouvé) et rien autour n’est plus tenu pour sec. Le but s’arrête (`water_left`) si l’eau est aux pieds du joueur. `bucket_uses` donne chaque usage et son issue.

### Joueur qui prend feu pendant le but `bucket`

Une demande refusée par `fire_first` n’a rien pressé : la réaction est menée, puis le but reprend à l’approche. Un clic déjà parti n’est jamais refait : si son effet est prouvé, le joueur réagit au feu, puis le but finit réussi (`fire_reason` : la réaction n’a pas abouti).

### Gardes et tests de C2

Tests dans `tests/test_bucket_trip.py`. Écrits pour échouer si la garde disparaît ; aucun retrait effectif n’a été exécuté. Sans autre mention, le code est dans `bucket_trip.py`.

| Garde | Fonction | Test |
| --- | --- | --- |
| Lave relue neutralisée avant tout pas | `BucketUse._check`, `to_reread` | `WashTests.test_the_lava_is_neutralised_read_again_and_only_then_crossed`, `test_lava_still_there_is_never_walked` |
| Lave revenue : retour, aucun bloc posé avec le seau | `travel_run.py`, `Crossing._cross_lava` | `WashTests.test_lava_known_again_on_the_way_turns_the_player_back` |
| Attente de l’écoulement avant de reprendre | `BucketUse._splash`, `flow_seconds` | `WashTests.test_the_lava_is_neutralised_read_again_and_only_then_crossed` |
| Case mouillée jamais dite sèche sans relecture | `forget_flow`, `doubt_flow` | `RuleTests.test_a_cell_wetted_by_the_water_is_never_said_dry_without_a_new_reading` |
| Détour préféré ; choix par durée, déterministe | `Crossing.next` ; `Ways.passages` | `WashTests.test_a_way_round_is_preferred`, `test_the_estimated_time_decides_between_the_blocks_and_the_bucket` |
| Blocs quand le seau échoue | `Crossing._close_passage` | `WashTests.test_blocks_take_over_when_the_bucket_did_not_do` |
| Nether, dimension inconnue, pas de seau | `BucketUse.refusal` | `WashTests.test_a_refusal_carries_both_reasons`, `test_in_the_nether_the_blocks_serve` ; `DouseTests.test_known_water_nether_or_no_bucket_pour_nothing` |
| Temps suffisant | `Crossing._bridge` | `WashTests.test_too_little_time_left_pours_nothing` |
| Courant qui éloigne de la lave, terrain connu derrière | `push_refusal` | `RuleTests.test_the_current_must_find_known_ground_behind_the_player` |
| Lave demandée, eau voisine, bloc fragile, portée | `wash_refusal` | `RuleTests.test_a_wash_keeps_the_lava_asked_for_and_what_water_breaks` |
| Aux pieds : ni pente ni lave proche | `calm_refusal` | `RuleTests.test_pouring_underfoot_needs_free_sides_and_no_slope` ; `DouseTests.test_near_lava_the_player_first_goes_where_the_water_cannot_push_him_into_it` |
| Seulement sans eau connue | `Crossing.escape` | `DouseTests.test_known_water_nether_or_no_bucket_pour_nothing` |
| Extinction prouvée par la place relue | `BucketUse._put_out` | `DouseTests.test_a_player_not_read_in_the_water_is_not_said_put_out` |
| Eau non reprise : signalée avec sa place | `BucketUse._pour`, `_take` | `TakeBackTests.test_water_that_cannot_be_taken_back_is_told_with_its_place` ; `DouseTests.test_water_left_underfoot_ends_the_goal_with_its_place` |
| Reprise redemandée seulement sans entrée | `BucketUse._take` | `TakeBackTests.test_a_request_refused_without_any_input_is_made_again`, `test_a_press_without_the_effect_is_never_sent_again` |
| Versement incertain : relu, jamais renvoyé | `BucketUse._act` | `TakeBackTests.test_an_uncertain_pour_is_read_again_never_sent_again` |
| Urgence, focus : aucune entrée ensuite | `BucketUse._act` ; `wait` | `TakeBackTests.test_a_stop_or_a_lost_focus_during_a_request_sends_nothing_more`, `test_a_stop_or_a_lost_focus_while_the_water_flows_sends_nothing_more` ; `DouseTests.test_a_stop_or_a_lost_focus_sends_nothing_more` |
| Case du joueur : eau seulement, et sur demande | `bucket.py`, `stand_refusal` ; `engine.py`, `plan_bucket` | `UnderfootTests.test_only_water_and_only_when_asked` |
| Regard avant la butée verticale | `screen_bucket.py`, `ScreenBucketer._aim` | `UnderfootTests.test_one_press_each_with_the_gaze_short_of_the_vertical` |
| Exception à `fire_first` : seulement après `no_known_water` sur un sol sûr | `douse_allowed` ; `screen_fire.py`, `fire_douses` ; `engine.py`, `Engine._propose` | `FirePriorityTests.test_the_bucket_passes_after_a_reaction_without_known_water`, `test_without_an_abandoned_reaction_nothing_passes`, `test_a_reaction_ended_without_safe_ground_does_not_open_the_way` |
| Contact relu (lave, feu), marge d’une lave : exception levée | `douse_allowed` (`FireMap.standing_safe`) | `FirePriorityTests.test_a_contact_read_again_holds_the_bucket`, `test_the_margin_of_lava_holds_the_bucket` |
| Nouveau contact, cartes inchangées (B5) : seau retenu, puis permis sur un sol sûr | `screen_fire.py`, `_gives_way`, `fire_douses` | `FirePriorityTests.test_a_new_contact_with_unchanged_maps_holds_the_bucket_until_the_player_is_safe_again` |
| Seau d’eau tenu, puis eau versée aux pieds, et rien d’autre | `douse_allowed` | `FirePriorityTests.test_any_other_item_or_pour_is_held` |
| Eau accessible apprise depuis : la réaction d’abord | `douse_allowed` (`FireMap.to_water`) | `FirePriorityTests.test_accessible_water_learnt_since_comes_before_the_bucket` |
| But `bucket` : réagir, reprendre, aucun second clic | `bucket_run.py`, `BucketRun._pour`, `_grasp`, `_flee` | `BucketGoalFireTests` |
| De `delegate` au monde simulé | `sub_missions.py`, `screen_goals.py` | `DelegatedBucketTests` |

### Limites de C2

- **Reprise à temps, à mesurer en premier.** Si le courant atteint le joueur avant la reprise, il peut le pousser hors de portée. L’eau est alors laissée et signalée : aucun trajet ne remonte le courant.
- **Les durées supposées annoncent déjà ce cas.** `flow_seconds` donne 1,25 s pour que l’eau atteigne le joueur, à trois cases (`STAND`). La reprise n’est demandée qu’après 0,75 s (une case de lave) à 2 s (six cases), plus le regard et ses lectures. À partir de trois cases de lave, l’attente seule atteint 1,25 s. Le joueur doit donc rester à portée tout en étant poussé : seul l’[essai 10.136](execution-ecran.md#10136-seau-en-trajet--dérive-due-au-courant-sans-lave) le dira.
- Le passage au seau exige une ligne droite, comme celui de blocs, et huit cases connues avant la lave.
- Une lave qui coule n’est pas neutralisée, seulement des sources vues. Un joueur en feu dans la marge d’une lave n’emploie pas le seau.
- L’extinction est déduite de la place du joueur, comme en B2.
- L’eau peut durcir d’autres laves voisines et arracher des plantes. Seuls les blocs connus de la liste `FRAGILE` la font refuser.
- Un joueur assis dans un bateau n’emploie pas le seau.

**À qualifier**, aucune valeur mesurée : toutes les constantes en tête de `bucket_trip.py`.

## C6 : bateau fabriqué pendant un trajet, bateau à coffre repris

**Partiel : simulation seulement, rien n’a été essayé dans Minecraft** (BAT-11, BAT-08, BUT-02). Décision et enchaînement de la fabrication dans `src/minecraftia/boat_build.py`, porté par `Crossing` ; coffre du bateau dans `Crossing._recover`. Aucune capacité nouvelle, aucun format de but changé, manageuse jamais sollicitée.

### Fabriquer le bateau

Le but `move_to` fabrique un bateau quand il n’en a aucun et que l’ensemble est estimé **strictement** plus court que le trajet sans bateau : marche vers l’établi, fabrication, puis trajet en bateau depuis l’établi. Même état, même réponse.

- **Matériaux** : piles lues dans le dernier inventaire complet encore valable, sinon dans la barre rapide. Rien de lu, case non identifiée ou quantité insuffisante : pas de fabrication. Aucun menu n’est ouvert pour le savoir, rien n’est récolté ni pris dans un coffre.
- **Établi** : déclaré dans la configuration, atteint à pied par des colonnes connues. Jamais posé, jamais rejoint à la nage.
- **Bateau** : sans coffre ; le moins de recettes d’abord, puis l’ordre des noms.
- **Conditions** : pas de nuit, mains non lues pleines, temps restant au moins égal à la durée estimée plus 30 s.

La fabrication est le but `craft` existant, avec ses preuves, un pas par tour. Ses pas comptent dans le but.

| Issue | Suite |
| --- | --- |
| Réussie | Trajet choisi de nouveau, avec le bateau |
| Échec connu, ou temps restant sous 30 s | Établi refermé, trajet choisi sans bateau. **Aucun second essai pour ce but** |
| Effet incertain | Le but s’arrête `uncertain`, rien n’est renvoyé |
| Arrêt d’urgence, focus perdu | Aucune entrée ensuite |
| Annulation par la manageuse | Établi refermé, puis la main est rendue |

Seul `move_to` fabrique : les autres buts ont besoin des matériaux ou de la place d’inventaire.

### Reprendre un bateau à coffre

Après la descente, et dans un même tour : `open_boat_chest`, lecture, `close`, puis `recover_boat` si les 27 cases sont lues vides. Deux ouvertures au plus par but, pour une case non lue, un refus sans entrée ou une preuve périmée. Ce comportement remplace celui décrit en [C4](#c4--coffre-radeau-laisse), où ce bateau était toujours laissé.

Occupé, non lu, joueur dans l’eau, ouverture non offerte ou refusée : le bateau est laissé, `boat_left` donne sa place et le trajet réussit. Un tel bateau n’est pas suivi à la nage : son coffre ne se lit que de la terre.

**Menu.** Il est refermé quelle que soit l’issue de l’ouverture, sur une lecture qui le montre encore, par deux demandes de fermeture au plus. Toujours ouvert : le but s’arrête (`unexpected_screen`). Après un arrêt d’urgence ou une perte de focus, aucune entrée ne part.

### Compte rendu

| Champ additif | Contenu |
| --- | --- |
| `boat_built` | `{item, table, status, reason}` ; `status` : `built`, `failed`, `uncertain` ou `abandoned` |
| `boat_chest` | `{state, reason}` ; `state` : `empty`, `occupied`, `unread` ou `null` ; `reason` : `chest_not_empty`, `chest_unread`, `chest_not_offered`, `not_ashore`, `budget`, ou le motif de l’ouverture |
| `menu_left_open` | `{menu, reason}` : menu non refermé ; `proven` faux : l’appui a pu l’ouvrir, rien ne l’a relu |

### Regards de C5 dans le choix du moyen

`Pace.survey` compte les neuf regards de l’examen du bateau, à l’embarquement et à la reprise : 4,5 s en tout, avec `SURVEY_LOOK_SECONDS` = 0,25 s par regard. Le bateau coûte donc 26,5 s fixes au lieu des 22 s données en [A6](#a6--ce-qui-est-livré), et 27,1 s depuis C9, qui nomme le bloc visé avant la pose et l’embarquement (`NAMED_BLOCK_SECONDS`, environ deux cases de plus au seuil). Sur un lac droit, il l’emporte à partir d’une trentaine de cases de large, au lieu d’une vingtaine. Une fabrication d’une recette ajoute 7 s : le seuil passe à une cinquantaine de cases.

**À mesurer en premier en jeu : `SURVEY_LOOK_SECONDS`.** 0,25 s est une estimation basse (lecture complète mesurée à 0,16 s, plus une petite rotation). À 0,8 s, estimation d’un regard de balayage, le seuil monterait à une soixantaine de cases et la fabrication ne servirait presque jamais.

**Attendus de tests changés pour cette raison.** Le lac de `tests/test_travel_boat.py` passe de 28 à 34 cases, car à 28 la nage est devenue la plus rapide. Seules les places du bateau et des berges suivent, là et dans `test_screen_boat_chest.py` et `test_screen_boat_rider.py`. Issues, motifs et ordre des pas sont inchangés, aucune tolérance n’est élargie.

### Gardes et tests de C6

Tests dans `tests/test_travel_workshop.py`, sauf le dernier. Écrits pour échouer si la garde disparaît ; aucun retrait effectif n’a été exécuté.

| Garde | Fichier, fonction | Test |
| --- | --- | --- |
| Matériaux lus, en quantité suffisante | `boat_build.py`, `craftable` ; `screen_goals.py`, `boat_materials` | `MaterialTests`, `ScreenEnvTests.test_materials_come_only_from_what_was_read` |
| Établi déclaré, présent, atteint à pied ; mains, nuit, durée | `boat_build.py`, `BoatBuilder.consider` ; `travel.py`, `walk_to` | `CraftTripTests.test_without_a_reason_to_build_the_trip_is_the_same_as_before` (un cas par motif) |
| Échec : établi refermé, un seul essai | `boat_build.py`, `BoatBuilder._end` | `CraftTripTests.test_a_known_failure_closes_the_table_and_the_trip_goes_on_without_a_boat`, `test_a_boat_that_cannot_be_held_is_not_built_again` |
| Effet incertain jamais renvoyé | `boat_build.py`, `BoatBuilder._end` | `CraftTripTests.test_an_uncertain_craft_ends_the_goal_and_is_never_sent_again` |
| Temps épuisé, annulation : établi refermé | `boat_build.py`, `BoatBuilder.step`, `abort` | `CraftTripTests.test_too_little_time_left_gives_the_boat_up_and_closes_the_table`, `test_a_cancelled_goal_closes_the_table` |
| Urgence, focus, fin du service : aucune entrée, établi signalé | `boat_build.py`, `BoatBuilder._left_open` | `CraftTripTests.test_an_emergency_stop_or_a_lost_focus_sends_nothing_more_and_tells_the_open_table`, `test_the_end_of_the_service_sends_nothing_and_tells_the_open_table` |
| Coffre repris seulement s’il est lu vide | `travel_run.py`, `Crossing._chest_ready` | `ChestTripTests.test_an_empty_chest_is_opened_read_closed_then_the_boat_is_taken_back`, `test_an_occupied_or_unread_chest_leaves_the_boat` |
| Conditions non réunies : bateau laissé, essais bornés | `travel_run.py`, `Crossing._chest_ready` | `ChestTripTests.test_conditions_that_are_not_met_leave_the_boat`, `test_a_player_in_the_water_never_opens_the_chest` |
| Menu refermé après toute ouverture, sinon signalé | `travel_run.py`, `Crossing._leave_menu` | `ChestTripTests.test_a_menu_that_is_not_the_chest_is_closed_too`, `test_a_close_that_fails_is_tried_again_then_told` |
| Ouverture incertaine : relue, jamais renvoyée | `travel_run.py`, `Crossing._open_chest` | `ChestTripTests.test_an_uncertain_opening_is_read_again_never_sent_again` |
| Urgence, focus : aucune entrée, menu signalé | `travel_run.py`, `Crossing._open_chest`, `_leave_menu` | `ChestTripTests.test_an_emergency_stop_or_a_lost_focus_sends_nothing_more_and_tells_the_menu` |
| Rien ne s’ouvre qui ne puisse être refermé | `screen_goals.py`, `_qualified` | `ScreenEnvTests.test_nothing_is_opened_that_the_session_cannot_close` |
| Regards de C5 comptés | `travel.py`, `Pace.survey` | `test_travel_boat.py` : `ChoiceTests.test_the_looks_at_the_seat_are_counted_when_boarding_and_when_recovering` |

**Défaut de B3 corrigé.** Le lac élargi l’a révélé. Pour un joueur assis qui brûle, le calcul de la berge la plus proche gardait une estimation tournée vers le but : une berge plus lointaine, mais du côté du but, pouvait passer devant. `Crossing._sail` annule maintenant cette estimation. Test : `test_lava_travel.py`, `SeatedTests.test_the_bank_reached_is_the_nearest_wherever_the_goal_is` (six places, but toujours à l’est).

### Limites de C6

- Le trajet n’ouvre pas l’inventaire. Des matériaux rangés hors de la barre rapide et jamais lus par la session ne servent pas.
- L’établi ne s’ouvre que mains vides, règle existante. Tenir un objet empêche donc la fabrication.
- Deux essences possibles pour un même ingrédient demanderaient un choix : la fabrication est alors écartée ou échoue, et le trajet reprend sans bateau.
- Un trajet se cherche à 64 colonnes au plus de son départ (`route.ROUTE_RADIUS`). Si l’établi est plus loin que cela de l’arrivée, rien n’est fabriqué, même si le joueur, lui, est assez près. Avec le seuil d’une cinquantaine de cases, la fabrication ne sert donc qu’entre ces deux bornes.
- Sans aucun trajet connu à pied ou à la nage, un bateau n’est pas fabriqué pour en ouvrir un.
- La comparaison ne sait pas si l’établi est réellement là avant de le viser : un établi disparu mais jamais revu coûte le détour.

**À qualifier**, aucune valeur mesurée : `SURVEY_LOOK_SECONDS`, `Pace.chest`, `Pace.bench`, `Pace.craft`, `CRAFT_MARGIN`, `CRAFT_ACTIONS`, `CLOSE_RESERVE`, `MAX_OPENINGS`, `CHEST_SECONDS`, `MAX_CLOSES`.

## C7 : documentation de la livraison C

**Partiel : simulation seulement.** Aucune simulation citée dans ce document n’est un essai en jeu. La [procédure C](execution-ecran.md#10130-livraison-c--cadre-commun-des-essais-en-jeu) (10.130 à 10.146) est écrite, pas jouée.

### Ce que la manageuse peut demander

| Capacité de la livraison C | Accès |
| --- | --- |
| Remplir ou vider un seau à une case donnée | but `bucket` ([C1](#c1--seaux)) |
| Pêcher | but `fish` ([C3](#c3--pêche)) |
| Seau en trajet, bateau fabriqué, coffre lu avant la reprise | aucun but propre : le code en décide pendant un trajet ([C2](#c2--seau-en-trajet), [C6](#c6--bateau-fabriqué-pendant-un-trajet-bateau-à-coffre-repris)) |

### Capacités sans sous-mission

Écrites et testées en simulation, mais qu’aucun but ne permet de demander :

- **Coffre d’un bateau.** `transfer_boat_chest` n’a aucun appelant : rien ne range ni ne prend un objet. `open_boat_chest` ne sert qu’à prouver un coffre vide avant la reprise.
- **Passagers.** `load_rider` et `unload_rider` n’ont aucun appelant. `check_rider` n’est appelée que si la session a déjà un passager, ce qu’aucun but ne produit.
- **Combat dans l’eau.** `fight_entity` accepte un joueur dans l’eau ([D2](#d2--combat-dans-leau)), sans qu’aucun but offert à la manageuse l’appelle.

### Constats de la relecture

- **Embarquement refusé en trajet** : corrigé par C10. Le second essai se fait d’une autre place connue, sinon le bateau est abandonné ; chaque motif de C9 a son test de trajet ([détail](#embarquement-refusé-pendant-un-trajet)).
- **Bateau posé, puis plus aucun trajet** : corrigé par C10. Le but tente de le reprendre avant de s’arrêter, sinon il le signale (même section).
- **Seau en trajet** : les durées supposées annoncent que le courant atteint le joueur avant ou pendant la reprise ([limites de C2](#limites-de-c2)).
- **Corrigé dans la documentation** : l’accès à `open_boat_chest` et la reprise d’un bateau à coffre (C4), le seuil entre nage et bateau (A6), et la docstring de tête de `fish_run.py`, qui disait que le but ne tourne pas le regard.

## D3 : grottes noyées

**Partiel : simulation seulement, rien n’a été essayé dans Minecraft** (SUB-04). Décisions pures dans `src/minecraftia/cave.py`, exécution dans `runtime/screen_cave.py` (`ScreenCaver`, sous-classe de `ScreenRapids`). Une capacité **interne**, `swim_to_pocket {to: [x, y, z]}` : `to` est la case d’eau de surface d’une poche. Seul le but interne de [D4](#d4--épaves-et-ruines) l’appelle. Issue réussie : `pocket`, tête sortie dans la poche et air relu plein.

**Sous un plafond, remonter ne sauve pas.** Le salut est le chemin de retour vers le dernier air prouvé. La remontée bornée d’A3 ne sert donc qu’à ses deux bouts.

**Plan, avant toute entrée.** Le joueur nage debout : chaque case du chemin et celle du dessus doivent être de l’eau **vue ou [déduite](#d10--eau-profonde-déduite)** (D10 ; les deux surfaces, elles, sont vues), sans bloc, hors de la marge de la lave et des colonnes de bulles connues. Aller, examen de la poche et retour entier tiennent ensemble dans `water.max_dive_seconds`. Si la poche est trop loin, le trajet passe par d’autres poches connues, quatre passages au plus. En ligne droite, un passage fait **3 blocs avec 8 s, 4 blocs avec 10 s**. Refus : `no_air_here`, `pocket_unknown`, `no_pocket`, `pocket_too_close` (moins de deux blocs du départ : l’air n’y baisse pas assez pour prouver la poche), `no_known_way`, `dive_too_long`, `out_of_zone`, `already_there`, danger de la case, et ceux d’A3 sur la touche de descente.

**Départ.** Air prouvé et lu plein à la surface de départ, y compris après chaque poche ; sinon `air_not_full` et le joueur ne part pas.

**À chaque lecture de l’aller.** L’immersion se compte depuis la dernière preuve d’air. Le retour restant (`back_time`, calcul commun au plan) doit encore tenir avant l’échéance. Demi-tour immédiat sinon, et pour tout autre motif :

| Motif | Cause |
| --- | --- |
| `dive_timeout` | L’air ne couvre plus que le retour et sa marge |
| `air_unknown`, `low_air` | Air non lu, lu plein après 2 s d’immersion, ou à 10 et moins |
| `unreadable`, `stale` | Une seule lecture perdue ou vieille |
| `damage`, `low_health`, `health_unknown`, `out_of_zone` | Gardes de la nage |
| `path_blocked`, `off_path` | Avance manquée ; courant qui écarte de la ligne |
| `path_closed`, `unseen_on_path`, `unseen_cell`, `hazard_on_path`, `pull_on_path` | Case devant devenue fermée, douteuse ou dangereuse ; corps qui déborde sur une case inconnue |
| `return_closed` | Chemin de retour connu fermé |
| `breathing_active` | Effet de respiration aquatique apparu en route |
| `breathing_unknown` | Icônes d’effet devenues illisibles en route |
| `false_pocket`, `pocket_unproven`, `not_surfaced` | Poche démentie ou non prouvée |

**Poche prouvée par lecture.** La position ne suffit pas : dans une poche noyée, le joueur monte aussi haut. L’air lu doit y **remonter** jusqu’à 20. La hausse se juge depuis le dernier air lu sous l’eau, car après une courte immersion l’air peut être plein dès les premières lectures. Un saut de plus de 2 points entre deux lectures n’est pas une hausse. Dès la hausse lue, tête sortie à la poche, le compte de l’immersion repart. Sans hausse, un air lu plein après 2 s d’immersion reste inconnu : demi-tour. À la surface de départ, sans immersion à comparer, l’air doit rester à 20 pendant 2,2 s. Une baisse dément la poche. Dès qu’une hausse est lue, le joueur respire : si l’air ne redevient pas plein en 10 s, il reste là (`air_not_full`) au lieu de repartir l’air entamé.

**Retour.** Le chemin de l’aller à l’envers. S’il est fermé, ou si l’avance y manque : un autre chemin connu vers le même air, puis la poche visée ou un autre air connu. Quatre essais au plus. Fini ailleurs qu’au départ : `exit` donne la surface atteinte et `air` vaut `null`, car cet air n’est pas prouvé. Aucune autre garde que la fenêtre, l’arrêt d’urgence et ces bornes ne l’interrompt.

**Respiration aquatique : pas de départ** (`breathing_active`). Sous cet effet, l’air reste plein : une poche ne peut pas être prouvée. La lecture réduite de F3 ne donne pas non plus la ligne de fluide (`screen_track.TRACK_FIELDS`), et une lecture complète bloquerait les gardes sous un plafond. La durée admise est donc toujours l’ordinaire.

- **Avant toute entrée** : refus. Le champ `detail` l’explique.
- **Avant chaque passage suivant** : le joueur reste à la poche prouvée, `air` la donne.
- **Effet apparu en route** : demi-tour immédiat, même motif. Une hausse d’air déjà lue dans la poche garde le joueur sur place.

C’est l’**icône** de la vue de jeu qui compte, relue à chaque lecture, que sa durée soit connue ou non : respiration aquatique, ou force de conduit, qui a le même effet sur l’air (de mémoire). `breathing` dit ce que montre la dernière lecture : `true`, `false`, ou `null` si les icônes ne sont pas lisibles.

**Effet inconnu = effet actif** (`breathing_unknown`). Bande illisible, icônes d’effet absentes du pack ou d’une autre taille, session sans lecteur d’icônes : aucun départ, ni au début ni après une poche. En route : demi-tour, comme pour une lecture perdue. Une hausse déjà lue garde le joueur sur place.

**Icône présente mais non reconnue** (clignotement des dix dernières secondes, icône cachée par F3) : `breathing` vaut `false` alors que l’effet agit. Un invariant protège : le départ se fait à l’air lu plein, et sous l’effet l’air ne baisse pas. Une poche n’est donc prouvée que si une **baisse** de l’air a été lue sous l’eau pendant ce passage, **puis** une hausse à la poche. `AirProof` porte cette règle elle-même (`pocket=True`), sans dépendre d’aucun délai : un air resté plein, si longtemps que ce soit, n’y prouve rien. Le joueur revient dès que l’air plein devient inconnu (`air_unknown`), au plus tard quand il ne reste que le temps du retour (`pocket_unproven`). Une vraie poche est alors refusée aussi. La voie « 20 pendant 2,2 s » ne vaut qu’à la surface de départ (`pocket=False`).

Une poche n’est tenue pour de l’air qu’à trois endroits, tous après cette hausse lue : `proven`, le compte de l’immersion qui repart, et le joueur gardé sur place. `air` ne donne une surface qu’une fois prouvée, départ compris.

**Aucune lecture longue entre le départ et le retour.** Chaque lecture du nageur ne capture que des bandes : lignes utiles de F3, santé et air, icônes d’effet. `ScreenTracker` s’étalonne de nouveau sur une trame entière après une lecture inutilisable : `BandTracker` l’en empêche en gardant la bande repérée au départ. La bande est libérée à un air prouvé. Les lectures longues héritées (`look`, `_learn`, `WaterReader.probe`, `identify` et `look_by`) ne sont appelées par aucune étape d’un passage.

**Pire temps sans air.** La tête est ressortie au plus tard à `max_dive_seconds`, soit **8 s** (10 s au réglage maximal), si les vitesses supposées tiennent.

**Interruption.** Arrêt d’urgence, focus perdu : tout est relâché, rien ne suit, `in_water` vaut `true` et `head_out` `null` ; une relecture sans entrée réconcilie. Erreur imprévue : retour par le chemin connu, issue `interrupted`.

**Compte rendu.** `swim` ajoute `pockets` (poches prouvées), `air` (dernier air prouvé), `turned_back` (motif du demi-tour) et `exit`.

**Pourquoi pas `swim_under_ice` ni `leave_ice`.** La première glisse droit sous une surface plate, d’un trou à un autre **au même niveau**, saut tenu contre la glace : elle ne suit ni coude ni dénivelé, et croit l’air du trou sur la seule position. La seconde casse de la glace. Elles restent sans appelant. D3 réutilise leurs étapes : mise à la surface, refus de la touche de descente, attente de son relâchement, sortie de secours unique.

**Surfaces superposées.** `swim.surface_level` rendait la plus haute surface à cinq blocs : un lac au-dessus d’une poche. Il préfère maintenant celle qu’aucun bloc connu ni aucune case sans eau ne sépare du joueur. Sans deuxième surface, sa réponse est inchangée. `leave_water` et `stay_afloat` valent ainsi dans une poche.

### Gardes et tests de D3

**C** = `tests/test_cave.py`, **S** = `tests/test_screen_cave.py`, simulateur `tests/cave_sim.py`. Écrits pour échouer si la garde disparaît ; aucun retrait effectif n’a été exécuté.

| Garde | Où | Test |
| --- | --- | --- |
| Case vue, ouverte, sûre ; zone | `cave.py`, `cell_refusal`, `plan_cave` | C `PlanTests` ; S `RefusalTests` |
| Aller, examen et retour dans la durée | `cave.py`, `plan_cave`, `back_time` | C `PlanTests.test_out_check_and_back_fit_in_the_time_admitted`, `WayTests` |
| Demi-tour quand il ne reste que le retour et sa marge | `screen_cave.py`, `_late`, `_check` | S `ReturnTests.test_a_slow_way_out_turns_back_while_the_return_still_fits`, `test_the_turn_happens_exactly_when_only_the_return_is_left` |
| Air inconnu ou bas, dégât, lecture perdue | `screen_cave.py`, `_check` | S `ReturnTests` |
| Avance bloquée, courant, case fermée ou douteuse | `cave.py`, `Guide`, `way_refusal`, `body_refusal` | S `ReturnTests` ; C `WayTests` |
| Retour fermé : autre issue, jamais dite prouvée | `cave.py`, `way_back` ; `screen_cave.py`, `_return` | S `ReturnTests.test_a_return_that_closes_leads_to_the_other_air_and_says_it_is_not_proven` ; C `WayTests` |
| Poche fausse | `cave.py`, `AirProof` | C `AirProofTests` ; S `PocketTests` |
| Air relu plein avant de repartir | `screen_cave.py`, `_passage`, `_prove_air` | S `PocketTests` |
| Effet montré : refus avant toute entrée | `screen_cave.py`, `explore`, `IconReader` | S `BreathTests.test_the_departure_is_refused_without_any_input`, `EngineTests.test_a_refusal_under_the_effect_is_explained_and_presses_nothing` |
| Effet montré à une poche prouvée : pas de passage suivant | `screen_cave.py`, `_prove_air` | S `BreathTests.test_the_next_passage_is_refused_at_the_proven_pocket` |
| Effet apparu en route : demi-tour | `screen_cave.py`, `_check` | S `BreathTests.test_an_effect_that_appears_on_the_way_turns_the_player_back` |
| Icônes non lues ou sans lecteur : aucun départ, demi-tour en route | `screen_cave.py`, `_effect`, `look_breathing` | S `BreathTests.test_unread_icons_or_no_reader_of_icons_forbid_the_departure`, `test_icons_unread_at_a_proven_pocket_forbid_the_next_passage`, `test_icons_unread_on_the_way_turn_the_player_back`, `EngineTests.test_a_session_without_effect_icons_refuses_every_departure` |
| Hausse déjà lue : le joueur reste | `screen_cave.py`, `_passage`, `breathed` | S `BreathTests.test_a_rise_already_read_keeps_the_player_in_the_pocket` |
| Air resté plein à une poche : aucune preuve, quelle que soit la durée | `cave.py`, `AirProof` (`pocket`) | C `AirProofTests.test_a_pocket_is_never_proven_by_air_that_stays_full` ; S `BreathTests.test_the_shortest_passage_with_full_air_proves_no_pocket`, `test_air_that_stays_full_proves_no_pocket_when_the_icon_is_not_recognised` |
| Attente bornée à la poche | `air_watch.py`, `AirWatch.judge` ; `screen_cave.py`, `_late` | S `BreathTests.test_the_shortest_passage_with_full_air_proves_no_pocket` |
| Surface non prouvée jamais rendue dans `air` | `screen_cave.py`, `_passage` | S `BreathTests.test_a_surface_not_proven_yet_is_not_reported_as_air` |
| Baisse lue sous l’eau exigée avant la hausse | `screen_cave.py`, `_immersion` ; `cave.py`, `AirProof` | S `BreathTests.test_a_rise_without_a_drop_read_under_water_proves_no_pocket` ; C `AirProofTests.test_a_rise_without_a_drop_read_under_water_proves_nothing` |
| Urgence, focus vus par la lecture des icônes | `screen_cave.py`, `IconReader` | S `BreathTests.test_a_stop_or_a_lost_focus_seen_by_the_icons_sends_nothing_more` |
| Aucune trame entière du départ au retour | `screen_cave.py`, `BandTracker`, `_passage` | S `EngineTests.test_no_whole_frame_is_read_while_immersed`, `ShortReadingTests` |
| Urgence, focus : rien ne suit ; erreur : retour | `screen_swim.py`, `_hold` ; `screen_cave.py`, `_rise_after` | S `InterruptionTests`, `EngineTests` |
| Hors catalogue | `engine.py`, `Engine.permits` | S `EngineTests.test_it_is_internal_only` |

### Limites de D3

- Galeries d’au moins deux blocs de haut : la nage allongée n’est pas offerte.
- La carte n’apprend rien pendant un passage : une fermeture non vue ne se découvre que par l’avance qui manque. Un retour fermé sans autre issue connue finit par une remontée bornée, `in_water` à `true` et `head_out` à `false`.
- Le retour n’est prouvé à temps que si les vitesses réelles ne sont pas pires que celles supposées.
- « Maj » encore lue tenue plus de 4 s après une descente arrête tout sous l’eau (`modifiers_held`), comme en A3.
- Sous respiration aquatique, `swim_to_pocket` n’est pas utilisable : attendre la fin de l’effet.
- Sans icônes d’effet lisibles, `swim_to_pocket` n’est jamais utilisable dans la session.
- Un effet déjà actif au départ mais non reconnu fait partir puis revenir le joueur sans rien prouver ; une surface de départ devenue noyée ne se verrait pas.
- Seul cas où une poche noyée serait encore crue, trois conditions réunies : l’effet **commence** en route après une baisse lue, son icône n’est reconnue à aucune lecture, et l’air **remonte** sous l’eau. De mémoire, le jeu ne fait pas remonter l’air sous l’eau : à qualifier.
- Les lignes de F3 qui changent de place pendant un passage ne sont pas repérées de nouveau : la position reste perdue, le retour est coupé par ses bornes, `head_out` à `false`.
- L’appelant doit enchaîner `stay_afloat` ou un autre passage : à la fin, les touches sont relâchées.

**À qualifier**, aucune valeur mesurée : `CaveLimits`, les bornes d’`AirProof` et la tenue de hauteur par brefs appuis de saut à la cadence réelle des lectures.

## D7 : trajet immergé sous respiration aquatique prouvée

**Partiel : simulation seulement, rien n’a été essayé dans Minecraft** (SUB-01, SUB-04). Décisions pures dans `src/minecraftia/breath_trip.py`, exécution dans `runtime/screen_breath_trip.py` (`ScreenBreather`, sous-classe de `ScreenCaver`). Une capacité **interne**, `swim_breathing {to: [x, y, z], seconds?}` : `to` est la case des **pieds**, `seconds` un séjour sur place de 1 à 100 s. Le chemin emprunte l’eau vue ou [déduite](#d10--eau-profonde-déduite) (D10) ; la surface de départ est vue. Aucun but n’appelle `swim_breathing` ; `loot_submerged` ([D4](#d4--épaves-et-ruines)) et `raid_monument` ([D5](#d5--monuments-sous-marins)) mènent le même trajet avec leurs étapes. Issue réussie : `visited`, case atteinte, étapes tenues, tête ressortie au départ. A3, D1 et D3 sont inchangés : `swim_to_pocket` refuse toujours sous cet effet.

**Le temps se compte sur l’effet.** Une seule règle, `time_refusal`, sert au plan, au départ, à chaque lecture et avant chaque étape :

- trajet restant + étapes + retour + marge (2 s) ≤ durée restante − 10 s ;
- la durée lue dans l’inventaire reste récente (120 s) jusqu’à la fin des étapes.

En route, le trajet d’aller restant n’est pas recompté : à chaque lecture, étapes à faire + retour depuis la place du joueur + marge doivent tenir. Un aller plus lent que prévu finit donc par un demi-tour, jamais par un retour entamé. Le retour du plan (`far_back`) n’est jamais plus court que celui de cette garde.

**Distance (D9, remplace celle de D7).** La première version de D7 bornait la distance par l’air ordinaire ; cette règle n’existe plus. Décision de l’opérateur, qui applique PR2 du cahier : sous respiration aquatique prouvée, la limite est la durée restante moins 10 s. L’air ordinaire (`water.max_dive_seconds`) ne borne plus ni la distance, ni une étape sans relecture. En ligne droite, avec les vitesses supposées et sans étape : 50 blocs pour un effet de 1 min 30, 118 pour 3 min, 169 au plus car la durée lue vieillit.

**Risque accepté par l’opérateur : effet perdu d’un coup au loin = noyade possible.** Le joueur fait demi-tour dès que l’icône n’est plus vue, mais son seul air est celui du départ. `airless_max` donne le pire temps sans air prévu (retour + plus longue durée sans relire l’effet) ; `airless_over_ordinary` dit s’il dépasse `water.max_dive_seconds`. Ces champs informent, ils ne refusent rien.

**Recherche du chemin (D9).** Une seule recherche, dirigée vers la case (`find_way`), bornée par la durée de l’effet, l’âge de la durée lue, la zone et 24 000 états. Pire coût : 24 000 états, six voisines chacun, chaque case jugée une fois ; D7 pouvait en faire deux de cette taille. Durée réelle non mesurée ; elle est décomptée avant la descente. Issues sans chemin :

- `no_known_way` : tout ce qui s’atteint a été examiné ;
- `effect_too_short` ou `duration_too_old` : des chemins ont été abandonnés car trop longs, sans savoir s’ils mènent à la case ;
- `search_bounded` : nombre d’états atteint, rien n’est conclu.

**Avant toute entrée.** Refus : `effect_absent` (icône non vue ou illisible, durée jamais lue), `effect_ending`, `duration_too_old`, `effect_too_short`, `stay_too_long`, `no_air_here`, `no_known_way`, `search_bounded`, `already_there`, `out_of_zone`, danger ou doute de la case, et ceux d’A3 sur la touche de descente. Les préparatifs sont comptés pour 6 s, puis le temps est jugé de nouveau avant la descente, avec leur durée réelle.

**À chaque lecture**, à l’aller comme sur place, l’icône est relue. Demi-tour immédiat, motif dans `turned_back` :

| Motif | Cause |
| --- | --- |
| `effect_absent`, `effect_unseen`, `effect_ending`, `duration_too_old` | Effet perdu, non lu, finissant, ou durée trop ancienne |
| `air_dropping`, `low_air`, `air_unknown` | Air qui n’est plus plein, ou non lu |
| `effect_too_short` | Il ne reste que le retour et sa marge |
| `stay_too_long` | Les étapes encore à faire ne tiennent plus : continuer serait inutile |
| `path_blocked`, `off_path`, `path_closed`, `unseen_on_path`, `unseen_cell`, `hazard_on_path`, `pull_on_path`, `return_closed` | Comme en D3 ; `off_path` aussi si le joueur a quitté sa case pendant une étape |
| `damage`, `low_health`, `health_unknown`, `out_of_zone`, `unreadable`, `stale` | Gardes de la nage |

**Retour.** Celui de D3 : chemin de l’aller à l’envers, sinon un autre chemin connu, sinon un autre air connu, quatre essais au plus. Le détour de D3 se borne à 12 s ; s’il ne donne rien, un second passage cherche jusqu’à 120 s et 24 000 états, quatre essais au plus (D9). Fini ailleurs, `exit` donne la surface et l’issue n’est jamais `visited` (`other_exit`). Fini après la durée qui compte : `effect_overrun`. Une longue ligne droite se fait par maintiens de 20 s, renouvelés.

### Réserve pour l’appelant

`run_breath_trip(control, action, before, steps)` reçoit des étapes `(Stay(nom, seconds, blind), run)`.

- `seconds` : durée **maximale**. `blind` : plus longue durée sans relire l’effet ; par défaut, toute l’étape.
- L’étape n’est admise que si sa durée maximale tient dans l’effet avec le retour et la marge, qu’elle relise l’effet ou non. Le trajet entier est refusé au départ si une étape ne tient pas.
- `run(trip, judge)` rend `None` ou le motif de son échec. `judge(lecture, heure)` applique toutes les gardes ; `trip.hover(seconds, judge)` tient la place.
- La durée réelle est mesurée et rendue dans `stays`. L’effet et l’air sont relus avant toute autre décision. Durée ou intervalle sans relecture dépassés de plus de 0,75 s (une lecture et un relâchement) : `stay_overrun`, aucune étape ne suit.
- Un motif rendu par `judge` met fin au trajet, même si l’étape l’ignore.
- Refus sans aucune entrée : retour, motif de l’étape. Erreur imprévue : retour, puis `step_error`, effet de l’étape incertain.

**Conséquence pour D4 et D5.** Une étape qui cache l’icône (coffre ouvert) est admise tant que l’effet la couvre. Un effet perdu pendant qu’elle dure n’est vu qu’à sa fin : sa durée s’ajoute à `airless_max`. Une étape courte, ou qui relit l’effet, réduit ce risque.

**Interruption.** Arrêt d’urgence, focus perdu, envoi en échec : tout est relâché, rien ne suit, `in_water` vaut `true` et `head_out` `null`, même si l’interruption vient d’une étape.

### Gardes et tests de D7

**P** = `tests/test_breath_trip.py`, **S** = `tests/test_screen_breath_trip.py`. Écrits pour échouer si la garde disparaît ; aucun retrait effectif n’a été exécuté.

| Garde | Où | Test |
| --- | --- | --- |
| Effet prouvé, motif précis sinon | `breath_trip.py`, `judge_effect` | P `EffectTests` ; S `RefusalTests.test_without_a_proven_effect` |
| Retour et marge gardés sur l’effet | `breath_trip.py`, `time_refusal` | P `TimeTests` ; S `TurnBackTests.test_only_the_return_and_its_margin_are_left` |
| Distance bornée par l’effet et l’âge de la durée lue | `breath_trip.py`, `time_refusal`, `way_seconds` | P `PlanTests.test_the_distance_is_bounded_by_the_effect_and_not_by_the_ordinary_air` ; S `RefusalTests.test_a_place_too_far_unknown_or_out_of_the_zone` |
| Effet perdu au loin : demi-tour immédiat, temps sans air rapporté | `screen_breath_trip.py`, `_judge`, `_close` | S `FarTests.test_an_effect_lost_far_away_turns_back_at_once` |
| Dépassement de l’air ordinaire annoncé | `screen_breath_trip.py`, `report` | S `FarTests.test_a_far_place_is_visited_and_the_accepted_risk_is_told` |
| Recherche bornée, motif distinct | `breath_trip.py`, `find_way` | P `PlanTests.test_a_search_stopped_by_its_bound_never_says_there_is_no_way`, `test_the_search_is_bounded_by_the_duration_of_the_effect`, `test_the_search_goes_straight_to_the_place_in_open_water` |
| Longue ligne droite : maintien renouvelé | `screen_breath_trip.py`, `_hold` | S `FarTests.test_a_long_straight_way_renews_its_holds` |
| Retour fermé au loin : détour plus long que celui de D3 | `screen_breath_trip.py`, `_return` | S `FarTests.test_a_far_return_that_closes_takes_a_detour_longer_than_the_one_of_the_caves` |
| Plan jamais plus court que la surveillance | `breath_trip.py`, `far_back` | P `PlanTests.test_the_return_planned_is_never_shorter_than_the_one_watched`, `test_on_a_far_winding_way_the_plan_is_never_more_optimistic_than_the_watch` |
| Chemin vu, zone | `breath_trip.py`, `plan_trip` | P `PlanTests` ; S `RefusalTests` |
| Effet perdu ou usé pendant les préparatifs, air non plein | `screen_breath_trip.py`, `_depart` | S `DepartureTests` |
| Effet ou air perdu à chaque étape | `screen_breath_trip.py`, `_judge` | S `TurnBackTests.test_the_effect_or_the_air_no_longer_proven_at_every_stage` |
| Étape trop longue refusée, avec ou sans relecture | `breath_trip.py`, `time_refusal` | P `TimeTests` ; S `RefusalTests.test_a_stay_that_does_not_fit`, `FarTests.test_a_long_stay_without_a_look_is_led_when_the_effect_covers_it` |
| Étape qui ne tient plus : demi-tour | `screen_breath_trip.py`, `_judge` | S `TurnBackTests.test_a_stay_that_no_longer_fits_is_not_reached` |
| Durée réelle mesurée, effet et air relus d’abord | `screen_breath_trip.py`, `_there`, `_stay` | S `StepTests` |
| Avance, courant, dégât, lecture, chemin fermé | `screen_breath_trip.py`, `_judge` | S `TurnBackTests` |
| Joueur hors de sa case | `breath_trip.py`, `strayed` | P `PlanTests.test_a_player_away_from_the_place_is_told` |
| Retour fermé : autre issue signalée | `cave.py`, `way_back` | S `TurnBackTests.test_a_return_that_closes_leads_to_the_other_known_air` |
| Urgence, focus : rien ne suit ; erreur : retour | `screen_breath_trip.py`, `_failed` ; `screen_swim.py`, `_hold` | S `InterruptionTests`, `StepTests` |
| Aucune trame entière du départ au retour | `screen_breath_trip.py`, `run_breath_trip` | S `EngineTests.test_no_whole_frame_is_read_from_the_departure_to_the_return` |
| Hors catalogue | `engine.py`, `Engine.permits` | S `EngineTests.test_it_is_internal_only` |

### Attendus de D7 changés par D9

Tous viennent de la décision de l’opérateur (PR2 : durée restante moins 10 s, l’air ordinaire ne borne plus rien). Aucune tolérance n’est élargie.

| Test de D7 | Avant | Maintenant |
| --- | --- | --- |
| P `TimeTests.test_the_ordinary_air_covers_the_return_and_the_longest_time_without_a_look` | `too_far`, `stay_too_blind` au-delà de 8 s | remplacé par `test_a_far_return_and_a_stay_without_a_look_are_bounded_by_the_effect_alone` |
| P `PlanTests.test_the_distance_is_bounded_by_the_ordinary_air` | 8 blocs refusés avec 8 s, 11 avec 10 s | remplacé par `test_the_distance_is_bounded_by_the_effect_and_not_by_the_ordinary_air` : 8, 11 et 25 blocs admis |
| S `RefusalTests.test_a_stay_that_does_not_fit` | étape de 4 s sans relecture : `stay_too_blind` | étape de 20 s sans relecture, effet de 40 s : `stay_too_long` |
| S `RefusalTests.test_a_place_too_far_unknown_or_out_of_the_zone` | 8 blocs, effet de 90 s : `too_far` | 8 blocs, effet de 30 s : `effect_too_short` |

Les appels de P perdent aussi l’argument de l’air ordinaire, sans autre effet sur leurs attendus.

### Limites de D7

- **Effet perdu d’un coup au loin : noyade possible**, risque accepté (D9). Rien ne le détecte avant la perte de l’icône.
- **Marge fixe.** 2 s, plus les 10 s retirées à l’effet, quelle que soit la distance : plus le retour est long, plus un écart de vitesse compte.
- Le chemin choisi est le plus rapide sans compter les relâchements de descente (0,5 s chacun) : un trajet tout juste possible par un autre chemin peut être refusé.
- Chaque lecture de l’aller rejuge toutes les cases du chemin : son coût croît avec la distance, non mesuré. Une lecture trop lente finit en `stale`, donc en demi-tour.
- Pendant la recherche d’un détour, aucune touche n’est tenue ; sa durée, non mesurée, s’ajoute au retour.
- **Air du départ non prouvé.** Sous l’effet, l’air lu ne distingue pas une vraie surface d’une surface noyée. Celle du départ vient de la carte, et de la tête lue au-dessus.
- Une étape ne peut pas être interrompue de l’extérieur. Si elle dépasse son annonce alors que l’effet vient de se perdre, le temps sans air dépasse `airless_max`.
- Le retour n’est tenu à temps que si les vitesses réelles ne sont pas pires que celles supposées.
- Une étape finit en vue de jeu, touches relâchées. Sans touche, le joueur coule lentement : au-dessus d’un vide, elle doit tenir sa place.
- La durée se lit avant de partir (`read_effects`). Le trajet n’ouvre jamais l’inventaire et ne boit pas de potion.
- La force de conduit n’est pas admise. Galeries d’au moins deux blocs de haut, comme en D3.
- Comme en D3, « Maj » encore lue tenue plus de 4 s arrête tout sous l’eau (`modifiers_held`).

**À qualifier**, aucune valeur mesurée : `TripLimits`, `CaveLimits`, le coût de l’icône relue à chaque lecture, et l’air qui reste plein sous l’effet (de mémoire).

## D8 : combat tête sous l’eau, fatigue de minage

**Partiel : simulation seulement, rien n’a été essayé dans Minecraft** (SUB-03, SUB-06). Deux briques internes. Le combat immergé n’est appelé que par le but interne de [D5](#d5--monuments-sous-marins) ; la fatigue est lue par tout `break_block`.

### Combat immergé

`fight_entity {…, immersed: true}` : le joueur reste tête sous l’eau. Sans `immersed`, le combat de D2 est inchangé. Mêmes créatures, même permission `fighting`, mêmes bornes de coups et de durée. Décisions dans `src/minecraftia/immersed_combat.py`, exécution dans `runtime/screen_immersed.py` (`ImmersedFighter`, sous-classe du combattant de D2).

**Ce que l’appelant fournit**, pour un seul combat, par `ScreenControl.offer_immersed(out_at, retreat)` :

- `out_at` : heure (horloge des entrées) de sa dernière preuve de tête à l’air. Sans elle, ni respiration aquatique prouvée, ni tête lue sortie au départ : refus `air_unknown` ;
- `retreat` : objet facultatif. `seconds(position, heure)` rend la durée au pire jusqu’à l’air prouvé, ou `None` si la retraite n’est plus garantie. `run(nageur)` l’exécute et rend `head_out` ou un motif. D5 fournit le retour connu de D7 (`KnownReturn`).

**Repli garanti à chaque lecture.** La remontée d’abord, si toutes les colonnes que le corps toucherait sont de l’eau vue et découverte, avec 0,25 bloc de marge et la dérive mesurée ; sa durée est celle d’A3 (`dive.return_time`). Sinon la retraite de l’appelant. Sans aucune des deux : `no_retreat`, avant toute entrée ou en combat. La réserve ajoute l’écart prévu entre deux lectures, ou le plus long constaté s’il est pire.

**Air.** Limite d’A3 (`water.max_dive_seconds`) depuis la dernière preuve de tête sortie, ou respiration aquatique prouvée moins 10 s. Un effet qui comptait et ne se lit plus arrête le combat (`breathing_lost`), même si l’air ordinaire suffisait encore.

**Arrêts**, à la première lecture en cause : `low_air`, `air_unknown`, `dive_timeout`, `breathing_lost`, `no_retreat`, `low_health`, `health_unknown`, `hurt_unseen`, `out_of_zone`, `unreadable`, `stale`, et les fins de D2. **Toute** fin ordinaire, victoire comprise, est suivie du repli. Si l’issue garantie échoue, l’autre est essayée.

**Aucune lecture longue après la première entrée.** L’entité visée se lit sur une bande de la colonne de droite de F3 (`src/minecraftia/entity_band.py`), repérée sur une trame entière avant toute entrée. « Aucune entité » exige une ligne fixe relue à sa place, aucune ligne illisible, une dernière rangée vide et aucune bulle : sinon inconnu, donc `lost_target` et jamais `gone`. La barre rapide n’est pas relue : **l’objet déjà tenu sert d’arme**, à choisir avant l’immersion.

**Coup.** Une lecture montre la cible, une seconde est jugée sans motif d’arrêt, puis un appui court. Aucune touche n’est tenue entre deux coups : le joueur peut couler, et le temps du repli est recalculé.

**Interruption.** Avant l’admission (air, dérive et repli prouvés), toute erreur est un refus sans entrée. Dès l’admission, même si aucune touche n’est encore partie, l’issue n’est plus un refus mais `uncertain` :

- arrêt d’urgence, focus perdu, envoi en échec : tout est relâché, rien ne suit ;
- toute autre erreur : repli. « Maj » ou une autre touche de modification lue tenue refuse la remontée ; les essais gardés continuent 4 s, comme en A3.

### Fatigue de minage

**Icône** (`effects.read_fatigue`), cherchée sur les deux rangées de la vue de jeu ; les effets néfastes seraient sur la seconde (de mémoire). `True` si elle est reconnue une fois ; `False` seulement si aucune place ne peut la porter ; `None` si elle est cachée, altérée, en double, clignotante, sous une bulle, ou si les ressources ne la donnent pas.

**Durée prévue** (`src/minecraftia/slow_break.py`), recalculée avant l’appui de `break_block` et à chaque relecture de l’icône. La borne de l’appui est fixée avant lui et ne change plus.

| Condition | Durée prévue | Borne |
| --- | --- | --- |
| Ordinaire | inchangée | inchangée |
| Tête dans une eau vue | mesurée sous l’eau dans la session ; sinon durée apprise à terre × 5, × 25 sans appui au sol ; sinon délai prudent | celle des durées mesurées sous l’eau, sinon le délai prudent (6 s) |
| Fatigue vue | la précédente × 370 | inchangée |

Au-delà de la borne : refus `mining_fatigue` ou `break_too_long` avant l’appui, ou relâchement avec ce motif (`released`, issue `not_broken`). L’icône ne donne pas le niveau : le pire est supposé, si bien qu’une fatigue vue refuse presque tout cassage.

**Fatigue inconnue, deux règles.** Tête sous l’eau : refus ou arrêt (`fatigue_unknown`), car l’air y est compté et les grands gardiens y vivent. Ailleurs : l’appui garde sa borne ordinaire et le compte rendu dit `fatigue: null`. Refuser aussi à terre retirerait tout cassage aux clients dont les icônes ne se lisent pas, pour n’éviter qu’un appui déjà borné.

**Apprentissage.** Une durée ou un échec obtenus sous fatigue ne sont pas retenus. Une durée mesurée sous l’eau reste à part, pour la session. Le champ `break` gagne `fatigue` et `immersed`.

### Gardes et tests de D8

**I** = `tests/test_screen_immersed.py`, **B** = `tests/test_slow_break.py`. Écrits pour échouer si la garde disparaît ; aucun retrait effectif n’a été exécuté.

| Garde | Où | Test |
| --- | --- | --- |
| Permission `fighting`, joueur dans une eau vue | `screen_water_combat.py`, `run_water_fight` ; `engine.py`, `plan_observed` | I `RefusalTests` |
| Preuve d’air exigée, ni vieille ni future | `screen_immersed.py`, `_enter` | I `RefusalTests.test_no_proof_of_air_no_fight` |
| Repli prouvé, marge et dérive | `immersed_combat.py`, `surface_way`, `caller_way` | I `WayTests`, `RefusalTests`, `RetreatTests` |
| Temps du repli gardé, étapes lentes comprises | `immersed_combat.py`, `ImmersedWatch` | I `StopTests.test_the_head_is_out_before_the_air_limit`, `WayTests.test_the_reserve_follows_the_slowest_step` |
| Air, santé, zone, lecture perdue | `immersed_combat.py`, `ImmersedWatch` | I `StopTests`, `RefusalTests` |
| Effet perdu, dix dernières secondes | `immersed_combat.py`, `_air` | I `BreathingTests` |
| Aucun coup après un motif d’arrêt | `screen_immersed.py`, `_cycle` | I `StopTests.test_a_reason_that_appears_while_the_target_is_read_forbids_the_blow` |
| Coups et durée bornés | `combat.py`, `FightMachine` | I `StopTests.test_blows_and_time_are_bounded` |
| Air annoncé par l’appelant jamais cru | `screen_immersed.py`, `_breathes` | I `RetreatTests.test_a_retreat_that_claims_the_air_is_not_believed` |
| Aucune lecture complète ni nouvel étalonnage | `screen_immersed.py`, `BandPort`, `BandTracker` | I `ImmersedCase.begin`, `EntityBandTests` |
| Absence d’entité prouvée ou inconnue | `entity_band.py`, `read_entity` | I `EntityBandTests` |
| Urgence, focus : rien ne suit, même admis sans aucune touche | `screen_immersed.py`, `_cut_off`, `NO_ENTRY` | I `InterruptionTests.test_nothing_is_pressed_after_a_stop_or_a_lost_focus`, `test_a_stop_or_a_lost_focus_once_admitted_presses_nothing` |
| Erreur après l’admission : repli, jamais un refus | `screen_immersed.py`, `_enter`, `_cut_off`, `_rise_after` | I `InterruptionTests.test_an_unexpected_error_is_followed_by_the_retreat_only`, `test_an_error_once_admitted_leads_to_the_retreat_even_before_any_input` |
| Erreur avant l’admission : refus sans entrée | `screen_immersed.py`, `fight` | I `InterruptionTests.test_an_error_before_the_admission_is_a_refusal_without_input` |
| Touche de modification tenue : repli retardé, pas annulé | `screen_immersed.py`, `_rise` | I `InterruptionTests.test_a_modifier_held_by_the_player_delays_the_retreat_without_cancelling_it`, `test_a_blow_refused_by_a_modifier_leads_to_the_retreat` |
| Icône douteuse : inconnue | `effects.py`, `read_fatigue` | B `IconTests` |
| Durée recalculée, refus et arrêt | `slow_break.py` ; `screen_control.py`, `_slowed` | B `DurationTests`, `BreakTests` |
| Borne jamais prolongée | `screen_control.py`, `_break` | B `BreakTests` |

### Limites de D8

- `break_block` ne surveille ni l’air ni la santé : tête sous l’eau, l’appelant doit garder le temps de l’appui (6 s sans mesure, 20 s au plus) et du retour.
- Un premier cassage sous l’eau d’un bloc jamais mesuré est tenté dans le délai prudent. Un outil adapté à l’eau peut être refusé à tort, sa durée étant surestimée.
- `pillar_down`, `leave_ice` et `swim_under_ice` ne lisent pas la fatigue ; leurs appuis gardent leurs propres bornes.
- La santé illisible, par exemple pendant le clignotement des cœurs après un coup, arrête le combat aussitôt. Une bulle sur les icônes rend la fatigue inconnue pendant quelques secondes.
- Une icône presque éteinte, dans les toutes dernières secondes de l’effet, ou qui clignote sous une ligne de F3 couvrant une partie de ses colonnes, peut être lue absente.
- Une surface vue est crue sur la position, comme en A3 : une poche d’air noyée depuis son observation ne se verrait pas.
- Un recul peut pousser le joueur sous un plafond entre deux lectures : le combat s’arrête, mais la remontée n’est alors plus garantie.
- Après le repli, les touches sont relâchées : l’appelant enchaîne `stay_afloat` ou `leave_water`.

**À qualifier**, aucune valeur mesurée : `ImmersedLimits`, les facteurs de ralentissement (× 5, × 25, × 370), la place et le clignotement de l’icône, `FATIGUE_EVERY`, la durée réelle de la bande de l’entité visée et la portée de « Targeted Entity » sous l’eau.

## D5 : monuments sous-marins

**Partiel : essayé en jeu le 2026-12-26 ([10.159](execution-ecran.md#10159-monument-d5)), gardien immobile vaincu, gardien actif non qualifié** (SUB-06, SUB-02). Décisions pures dans `src/minecraftia/monument.py`, but dans `src/minecraftia/monument_run.py` (`MonumentRun`), exécution dans `runtime/screen_monument.py`. Une capacité **interne** nouvelle, `raid_monument`. `breath_trip.py`, `screen_breath_trip.py` et `immersed_combat.py` sont inchangés.

### Format proposé, à accepter par l’opérateur

**La manageuse ne peut pas encore le demander** : `monument` n’est ni dans `GOAL_KINDS`, ni dans le schéma MCP ; `delegate` le refuse (`invalid_goal`). Seul `run_monument_goal` le mène.

```json
{"kind": "monument", "entry": [99, 65, 100], "stand": [103, 63, 100],
 "blocks": [{"at": [104, 64, 100], "block": "minecraft:prismarine"}],
 "guardians": true, "tool": "minecraft:diamond_pickaxe", "seconds": 900}
```

| Clé | Sens |
| --- | --- |
| `entry` | Case des pieds, **à terre**, contre une eau vue d’au moins deux blocs de fond |
| `stand` | Case des pieds dans le monument, sur un sol plein **lu** : le cassage exige un joueur posé |
| `blocks` | 1 à 8 blocs dans une colonne voisine de `stand`, à la hauteur des pieds ou de la tête (portée de ramassage). `item` : objet attendu en inventaire si ce n’est pas le bloc, par exemple `minecraft:prismarine_crystals` pour une lanterne |
| `guardians` | Vrai par défaut : tour du regard et combat avant de casser ; exige la permission `fighting`. Faux : aucun coup, aucun tour |
| `tool` | Objet tenu tout le trajet : il casse **et** sert d’arme. Sans lui, le meilleur outil pour le premier bloc |
| `seconds` | 180 à 1800, 900 par défaut |

Pour l’offrir : l’ajouter à `GOAL_KINDS`, à `parse_goal`, `run_goal`, `delegate_goal` et au schéma MCP, et laisser passer le champ `potion` d’un pas dans `goal_performer`.

### Déroulement

1. **À terre.** S’approcher de `entry` par le trajet commun, regarder les blocs demandés jamais lus, reconnaître le monument.
2. **Temps.** `plan_raid` calcule le trajet par la règle de D7 et D9 : aller, étapes, retour et marge. Il prend autant de blocs qu’un trajet peut en tenir, 3 avec le tour des gardiens et 5 sans, sur un trajet court ; la durée lue, qui vieillit en 120 s, est la borne.
3. **Effet.** L’inventaire est ouvert (`read_effects`). Effet absent ou trop court : `minecraft:potion` est tenue, puis `drink_potion`. Toujours trop court : refus (`effect_absent`, `effect_too_short`), sans entrer dans l’eau. Rien de tout cela n’est fait tant que le joueur n’est pas **prouvé** au sec (`not_ashore`).
4. **Trajet.** Outil en main, entrée dans l’eau, puis **un** `raid_monument`, qui rejuge effet, chemin et temps avant de descendre.
5. **Retour à terre**, inventaire relu, puis un autre trajet s’il reste des blocs et si le motif le permet : 6 au plus.
6. **Passe en surface**, une par but : si tout est cassé et qu’un gain manque, la surface est regardée depuis la berge, puis nagée au-dessus des blocs cassés et à 2 cases autour (`SKIM`), jusqu’à ce que la barre rapide montre un objet de plus. L’inventaire est ensuite relu à terre.

L’inventaire complet nomme par survol, sans clic, au plus 4 cases devenues illisibles depuis la lecture précédente : la prismarine, à texture animée, n’a pas de gabarit.

`collected` exige chaque bloc prouvé cassé **et** le gain lu en inventaire depuis le premier trajet. Sinon `gain_unproven`.

**Reconnaissance, critères à qualifier.** À 8 blocs de `stand`, au moins 6 blocs lus parmi prismarine, briques de prismarine, prismarine sombre et lanterne aquatique, de deux sortes au moins. Un bloc lu puis vu vide ne compte pas. Une construction de joueur passerait : les permissions `breaking` restent la protection.

### Étapes et durées annoncées

| Étape | Durée maximale | Sans relire l’effet | Contenu |
| --- | --- | --- | --- |
| Gardiens | 32 s | 20 s | Tour de 36 regards (12 s), admission, combat de 15 s et 20 coups |
| Un cassage | 17 s | 11,5 s | Regard et immobilité (4 s), appui (8 s au plus), preuve, ramassage (1,5 s) |

D7 garde le retour et sa marge avant chaque étape, puis relit l’effet, l’air et la santé. Les durées « sans relire l’effet » sont vues de D7 : pendant un combat, D8 relit lui-même l’effet, l’air et la santé à chaque lecture. Pendant un cassage, rien ne les relit : 11,5 s au plus, dont 8 s d’appui.

**L’appui est borné par l’étape.** `break_block` ne surveille ni l’air ni la santé. `ScreenControl.press_bound` refuse (`break_too_long`), avant l’appui, un cassage dont le délai admis dépasse 8 s, même si `break_block` l’accepterait seul.

**Fatigue.** Vue ou inconnue, D8 refuse l’appui, ou le relâche si elle apparaît pendant : `mining_fatigue`, `fatigue_unknown`. Le joueur revient, le but s’arrête avec ce motif.

### Combat

Chaque direction doit être lue **sans** gardien avant de casser. Une seule direction illisible : `guardians_unknown`, aucun cassage et retour.

La retraite donnée à D8 (`KnownReturn`) est le retour du plan de D7 plus sa marge de 2 s, jamais plus court que celui que D7 surveille. Elle vaut `None`, donc combat refusé ou arrêté (`no_retreat`), dès que le joueur est à plus de deux cases de sa place (`PUSH_REACH`, recul mesuré : 2 blocs ; `PUSHED_SECONDS`, 1 s par case, contre 1,2 s mesurée pour 1,6 bloc) ou qu’une case du retour n’est plus connue et libre. Elle passe avant la remontée droite, qui laisserait le joueur loin de son départ ; celle-ci reste essayée si le retour échoue.

**Coups reçus** (`guardians: true`, décision du joueur du 2026-12-26). Le but, le trajet immergé et le combat continuent tant que la santé lue tient 12 points (`HURT_HEALTH`), ou le seuil de la session s’il est plus haut ; 12 coups au plus hors du trajet (`MAX_HURT`). Chaque effet incertain est relu avant de continuer. La santé reste non lue pendant un appui de cassage. Pour toute nage, `leave_water` n’est plus refusé quand la santé est déjà basse : le joueur était tenu à flot.

Avant le trajet, un balayage de plus (`push_doubts`, 5 s environ) fait connaître l’eau autour de la place. Cible perdue après un recul : le joueur revient d’abord à sa place (`_regain`), écart de côté compris.

**Après un combat, le trajet s’arrête toujours**, victoire comprise : le repli a ramené le joueur à son départ (`retreated`). Le but le met au sec, puis repart pour un trajet entier, effet relu. Il ne repart pas si le combat a fini par un danger : santé basse, effet perdu, retraite perdue.

### Interruptions et doutes

- Arrêt d’urgence, focus perdu : tout est relâché, aucune entrée ne suit, le but finit `uncertain`.
- Cassage sans preuve : noté `unproven`, jamais renvoyé ; le joueur revient et le but finit `break_unproven`.
- Annulation : mise au sec par le trajet commun, comme pour les autres buts.

Le champ additif `work` de `swim` donne `sweep`, `fights` et `blocks` (`broken`, `not_broken`, `refused`, `uncertain`, `not_tried`). Le compte rendu du but ajoute `monument`, `trips`, `potions`, `broken`, `unproven`, `left`, `fights`, `trip_end` et `gain`.

### Gardes et tests de D5

**M** = `tests/test_monument.py`, **S** = `tests/test_screen_monument.py`, simulateur `tests/monument_sim.py`. S va du but aux touches ; la lecture des effets, la potion, l’objet tenu et l’inventaire y sont remplacés par leur effet. Écrits pour échouer si la garde disparaît ; aucun retrait effectif n’a été exécuté.

| Garde | Où | Test |
| --- | --- | --- |
| Effet suffisant avant l’entrée, potion à terre | `monument_run.py`, `_breathe`, `_prepare` | S `RefusalTests.test_without_enough_water_breathing`, `SuccessTests.test_an_owned_potion_is_drunk_ashore_when_the_effect_is_missing_or_too_short` |
| Joueur prouvé au sec avant tout menu | `monument_run.py`, `_survey` | S `RefusalTests.test_a_player_who_is_not_proven_ashore_opens_nothing` |
| Durée demandée jamais inférieure à la règle de D7 | `monument.py`, `plan_raid` | M `TimeTests` |
| Monument, sol et blocs lus | `monument.py`, `recognize`, `site_refusal` | M `SiteTests` ; S `RefusalTests.test_a_place_that_is_not_read_as_a_monument` |
| Permissions `fighting` et `breaking` non élargies | `monument_run.py`, `_start` ; `engine.py`, `plan_monument` | S `RefusalTests.test_without_the_permissions_of_the_session`, `GuardianTests.test_a_guardian_that_the_session_does_not_permit_ends_the_trip_without_a_blow`, `EngineTests` |
| Tour des gardiens complet avant de casser | `screen_monument.py`, `Raid.guard` | S `GuardianTests.test_a_sweep_that_cannot_be_read_allows_no_break` |
| Retraite jamais plus optimiste que D7 | `screen_monument.py`, `KnownReturn` | S `GuardianTests.test_the_retreat_is_never_more_optimistic_than_the_known_return` |
| Repli par le retour connu, puis nouveau trajet | `screen_monument.py`, `ReturnFighter`, `Raid._fight` | S `GuardianTests.test_a_guardian_is_beaten_then_another_trip_breaks_the_blocks` |
| Santé basse : fuite, plus aucun coup | `monument_run.py`, `_judge_end` | S `GuardianTests.test_low_health_flees_by_the_known_return_and_ends_the_goal` |
| Fatigue vue, inconnue ou apparue | `slow_break.py`, par `Raid.dig` | S `BreakTests.test_a_fatigue_seen_or_unknown_refuses_the_break_and_leads_back`, `test_a_fatigue_that_appears_during_the_press_releases_it` |
| Appui borné par l’étape | `screen_control.py`, `press_bound` | S `BreakTests.test_a_press_longer_than_the_announced_stay_is_refused` |
| Effet et santé relus après un cassage | `Raid._gather`, D7 | S `BreakTests.test_an_effect_lost_during_a_break_is_seen_right_after_it`, `test_health_lost_during_a_break_leads_back_before_the_next_one` |
| Cassage incertain jamais renvoyé | `Raid.dig` ; `monument_run.py`, `_note` | S `BreakTests.test_a_break_without_a_proof_is_never_sent_again` |
| Gain prouvé en inventaire | `monument_run.py`, `_count` | S `BreakTests.test_broken_blocks_that_are_not_in_the_inventory_are_not_a_success` |
| Urgence, focus : rien ne suit | D7, D8, par `Raid` | S `InterruptionTests` |
| Hors catalogue | `goals.py`, `GOAL_KINDS` ; `engine.py` | M `FormatTests.test_the_manager_can_neither_see_nor_ask_for_it` ; S `EngineTests` |

### Limites de D5

- **Le chemin doit être connu.** Chaque case d’eau jusqu’à `stand` doit être vue ou [déduite](#d10--eau-profonde-déduite) (D10). Le but regarde d’abord l’eau du trajet depuis `entry` ; sans chemin ensuite, il s’arrête `no_known_way`.
- **Un monument est loin des côtes.** L’entrée se fait à pied depuis une berge ; partir d’un bateau n’est pas prévu, car la potion se boit à terre.
- **Un appui ne surveille pas la santé**, 8 s au plus. Le tour des gardiens réduit ce risque sans l’annuler : F3 ne montre qu’une entité à portée de coup, alors qu’un gardien tire de plus loin.
- Un grand gardien donne la fatigue : tant qu’il vit, le but ne casse en pratique rien, et ne va pas le chercher ailleurs que devant `stand`.
- La durée réelle rendue pour l’étape des gardiens comprend le repli ; il est couvert par le retour gardé, pas par l’annonce.
- **L’objet remonte.** Mesuré (1.20.6, solo) : environ une fois sur deux, il part vers le haut avant d’être ramassable et flotte à moins de 3 blocs. La passe en surface l’a repris 4 fois sur 4 avec des objets posés à la surface ; elle ajoute 30 à 45 s. Sous un toit, elle ne trouve pas d’eau libre et le but finit `gain_unproven`, bloc cassé.
- Une seule place par but. Un effet perdu d’un coup au loin peut noyer le joueur : risque accepté en D9.

**À qualifier**, aucune valeur mesurée : toutes les constantes en tête de `monument.py` et de `monument_run.py`, et l’immobilité d’un joueur posé sous l’eau.

## D4 : épaves et ruines

**Partiel : essayé en jeu le 2026-12-26 ([résultats](pilotage/reprise.md#chantier-en-cours--essais-de-leau-en-jeu-suspendu-le-2026-12-24)), sur des décors bâtis, jamais sur une vraie épave** (SUB-05). Décisions pures dans `src/minecraftia/wreck.py`, but dans `src/minecraftia/wreck_run.py`, coffre immergé dans `runtime/screen_wreck.py`.

### But `loot_wreck`, hors du catalogue

`{"kind": "loot_wreck", "item", "quantity", "structure"?, "radius"?, "seconds"?}`. `structure` : `any` (défaut), `shipwreck` ou `ocean_ruin`. `radius` et `seconds` : mêmes règles que `find`, 300 s par défaut. Les clés `item`, `quantity`, `radius` et `seconds` existent déjà dans le schéma MCP ; seule `structure` serait nouvelle.

**Refusé à la manageuse** tant que l’opérateur n’a pas accepté ce format : `goals.run_goal` seul l’accepte. Absent de `GOAL_KINDS` et du schéma MCP, il est refusé par `parse_goal`, donc par `delegate`, en JSON comme en MCP.

### Recherche et reconnaissance

La recherche est celle de `find` : balayages, pas bornés, trajets communs, dans le rayon et la zone. Une structure n’est reconnue que par des blocs **lus pendant la recherche** (`WreckLimits`), tous ces critères étant réunis :

- au moins 6 blocs, sans écart de plus de 4 blocs entre voisins ;
- au moins 2 sortes de blocs ;
- au moins 3 de ces blocs sous une eau vue, à 2 colonnes au plus ;
- aucun bloc de monument à 4 blocs ou moins du groupe.

Épave : planches, escaliers, dalles, trappes, barrières, bûches et portes de bois. Ruine : briques de pierre et variantes, granite et diorite polis, grès taillé, ciselé ou lisse, sable et gravier suspects. Listes écrites de mémoire, identifiants vanilla seulement.

| Issue | Sens |
| --- | --- |
| `not_found` | aucune structure reconnue ; couverture rendue |
| `no_chest_seen` | structure reconnue, aucun coffre lu en elle |
| `chest_not_authorized`, `chest_partner_not_authorized` | coffre lu, non déclaré, ou collé à un coffre non déclaré ; places dans `chests_refused`, aucune visite |

**Permission inchangée** : seul un coffre déclaré dans `chests` s’ouvre. Une épave découverte par hasard n’a donc aucun coffre à ouvrir.

### Accès au coffre

Le premier accès admis est pris ; un refus connu passe au suivant.

1. **`ashore`** : place sèche connue, d’où le coffre se voit. Trajets et gestes communs. `open` n’est demandé que sur une terre ferme prouvée, case de la tête prouvée sans fluide (`air_unproven` sinon).
2. **`pocket`** (D3) : berge connue dans une poche d’air. `plan_cave` doit admettre l’aller **et** le retour avant l’entrée. Le coffre s’ouvre de la berge, jamais en flottant : un menu ouvert relâche le saut et la tête coulerait. Retour refusé deux fois : le joueur reste au sec dans la poche (`return_blocked`, `return_by`).
3. **`breath`** (D7) : `read_effects`, une potion bue au besoin (D1), mains vidées, puis `loot_submerged`. Effet trop court et pas de potion : `submerged_needs_breathing`, **avant l’entrée dans l’eau**.

Aucun accès : `chest_unreachable`. Le temps du but doit couvrir le trajet et 60 s de marge avant l’entrée ; ensuite, un budget épuisé n’interrompt plus le retour.

### Coffre immergé : `loot_submerged`

Capacité **interne** : `{to, chest, item, quantity}`, `to` étant la case des pieds. Étape unique de `run_breath_trip`. Chaque geste passe par `plan_observed`, `ScreenControl.execute` et `verify_observed`, donc par les règles des coffres.

| Geste | Durée maximale comptée |
| --- | --- |
| Se poser, viser | 6 s, chaque lecture jugée par D7 |
| Ouvrir | 4 s |
| Lire | 3 s |
| Prendre une pile, trois au plus | 4 s chacune |
| Fermer | 3 s |
| **Annoncé à D7** | **28 s, dont 22 s sans relire l’effet** |

- **Temps réel** (`MenuClock`) : décompté après chaque lecture. Un geste ne commence que si sa durée et celle de la fermeture tiennent encore. Une lecture lente allonge tous les gestes à venir. Sinon `menu_time`, et le menu est fermé.
- **Fermeture** : Échap seulement si une lecture montre un menu de coffre, deux fois au plus. `menu` vaut `closed` seulement si la vue de jeu a été relue, sinon `open` ou `maybe_open`. Le retour est tenté dans tous les cas.
- **Clic sans preuve** : jamais renvoyé (`click: unproven`). L’attente du clic est levée après la tentative de fermeture : elle ferait refuser la sortie de l’eau.
- **Compte rendu** : `swim.chest` donne piles prouvées, stock lu, menu, clic et motif.

Autres motifs : `item_absent`, `quantity_not_reached`, `transfers_bounded`, `inventory_full`, `content_unreadable`, `chest_not_aimed`, `aim_timeout`, `not_opened`, `open_unproven`, `menu_left_open`.

**Gain.** L’inventaire est lu avant de partir et après le retour. Seule la différence prouve le gain : `looted`, sinon le motif du coffre, ou `gain_unproven` (incertain).

**Interruption.** Arrêt d’urgence, focus perdu : aucune entrée ne suit, pas même la fermeture. `in_water`, `menu_left_open` et `sheltered` disent où en est le joueur.

### Gardes et tests de D4

**W** = `tests/test_wreck.py`, **S** = `tests/test_screen_wreck.py`. Écrits pour échouer si la garde disparaît ; aucun retrait effectif n’a été exécuté.

| Garde | Où | Test |
| --- | --- | --- |
| Critères de reconnaissance | `wreck.py`, `recognise` | W `RecogniseTests` |
| Coffre non déclaré : signalé, jamais visité | `wreck.py`, `chest_refusal`, `plan_loot` ; `wreck_run.py`, `_check_found` | W `SearchTests.test_an_unauthorised_chest_is_told_and_never_visited` ; S `StepTests.test_refusals_press_nothing`, `GoalTests.test_an_unauthorised_chest_presses_no_key` |
| Chemin, vue et fond connus | `wreck.py`, `breath_ways`, `pocket_ways` | W `AccessTests` |
| Tête à un air prouvé avant `open` | `wreck_run.py`, `_head_in_air` | W `LandGoalTests.test_air_that_is_not_proven_forbids_the_opening` |
| Air ordinaire seul : refus avant l’entrée | `wreck_run.py`, `_ready`, `_drink` ; `breath_trip.py` | W `BreathGoalTests.test_with_the_ordinary_air_alone_the_water_is_never_entered` ; S `GoalTests.test_without_the_effect_no_key_is_pressed` |
| Réserve trop courte | `breath_trip.py`, `time_refusal` ; `wreck_run.py`, `_ready` | S `StepTests.test_refusals_press_nothing` ; W `BreathGoalTests.test_without_the_time_to_come_back_the_water_is_never_entered` |
| Joueur posé au fond avant d’ouvrir, jamais relancé par le saut | `wreck.py`, `AimAt` | W `AimTests` |
| Menu fermé avant la limite | `wreck.py`, `MenuClock` | W `MenuClockTests` ; S `StepTests.test_a_reading_longer_than_expected_closes_the_menu_before_the_limit` |
| Effet perdu sous le menu | `screen_breath_trip.py`, `_reread` | S `StepTests.test_an_effect_lost_under_the_menu_is_seen_right_after_the_closing` |
| Clic jamais renvoyé, sortie libérée | `screen_wreck.py`, `_transfer`, `_leave` ; `wreck_run.py`, `_loot` | S `StepTests.test_a_click_without_proof_is_never_sent_again_and_frees_the_exit` ; W `PocketGoalTests.test_an_unproven_click_is_never_sent_again` |
| Échec connu : fermer, puis revenir | `screen_wreck.py`, `run` ; `wreck_run.py`, `_shut`, `_back` | S `StepTests.test_known_failures_close_the_menu_and_lead_back` ; W `PocketGoalTests` |
| Menu resté ouvert signalé, Échap borné | `screen_wreck.py`, `_leave` | S `StepTests.test_a_menu_that_stays_open_is_told` |
| Urgence, focus : rien ne suit | `screen_wreck.py`, `cuts` ; `wreck_run.py`, `_final` | S `StepTests`, `GoalTests` ; W `PocketGoalTests.test_an_emergency_stop_near_the_chest_sends_nothing_more` |
| Gain prouvé par l’inventaire | `wreck_run.py`, `_prove` | W `LandGoalTests.test_a_gain_that_the_inventory_does_not_show_is_uncertain` |
| Refusé à la manageuse | `goals.py`, `GOAL_KINDS`, `run_goal` | W `ManagerTests` ; S `StepTests.test_it_is_internal_only` |

### Limites de D4

- **Eau sous la surface.** D3, D7 et D4 n’empruntent que des cases d’eau vues ou [déduites](#d10--eau-profonde-déduite) (D10). Le but regarde d’abord l’eau du trajet depuis la terre ferme ; sans chemin ensuite : `chest_unreachable`. Les tests W et S donnent ces cases aux cartes, ceux de D10 les apprennent.
- **Seul un coffre lu compte.** De l’extérieur, un coffre au fond d’une cale ne se voit pas : `no_chest_seen`.
- Un ponton à demi immergé ou une construction de joueur peut répondre aux critères ; la permission des coffres reste la seule protection.
- Menu ouvert, ni la santé ni l’air ne se lisent. Un coup reçu n’est vu qu’à la fermeture.
- Les 22 s sans relecture de l’effet s’ajoutent au pire temps sans air de D7 (`airless_max`).
- Une lecture complète ne s’interrompt pas : une seule lecture très lente peut dépasser la limite. `stay_overrun` le dit, et le menu est fermé aussitôt après.
- Menu réellement resté ouvert : les touches du retour n’agissent pas, et le joueur reste sous l’eau.
- Fond d’une hauteur non entière (dalle, boue) : le joueur n’est jamais lu posé, donc pas d’ouverture.
- Une annulation pendant une visite de poche ne mène pas le retour. À traiter avant d’offrir le but à la manageuse.

**À qualifier**, aucune valeur mesurée : listes de blocs, `WreckLimits`, `COSTS`, `READS`, les bornes de `wreck_run.py` et `screen_wreck.py`, l’ouverture d’un coffre sous l’eau et la visée après la fermeture d’un menu.

## D10 : eau profonde déduite

**Partiel : simulation seulement.** F3 ne nomme que la première case de fluide du regard : l’eau sous la surface n’était jamais dans la carte. Décision de l’opérateur : la **déduire** entre une surface d’eau vue et un bloc vu dessous. **C’est une hypothèse, à confirmer en jeu.**

### Règle

`water_map.deduced_water` (fonction pure) reçoit l’œil, le regard, le fluide visé et le bloc visé d’**une même** lecture complète. Elle rend les cases traversées à plus de 0,05 bloc de leurs faces, après l’eau, avant le bloc, et **plus basses** que la case d’eau vue. Elle ne rend rien si :

- le bloc, le fluide, la position ou un angle est illisible, ou si l’eau ou le bloc n’est pas sur le rayon calculé ;
- le fluide n’est pas une source (`minecraft:water`) : derrière une eau qui coule, il y a souvent de l’air ;
- l’eau est touchée par le côté, sous sa surface : l’air peut reprendre derrière.

**Œil dans l’eau** : le jeu nomme la case de l’œil (de mémoire). Elle tient lieu de surface vue et seules les cases sous elle sont déduites. **Algues et plantes** sont des blocs visés : la règle s’arrête à elles, et leur case reste fermée.

### Vu et déduit

- L’eau déduite est dans `FluidMap.deduced`, avec ses dates. `state` et `get` la rendent inconnue.
- Une lecture directe de la case l’emporte toujours, eau comprise. Un bloc lu, ou un regard qui passe à travers elle pour désigner plus loin, l’efface.
- **Lave** : rien n’est déduit à 2 cases ou moins d’une lave connue, doutes de LAV-01 compris ; une lave vue ensuite efface ces cases. LAV-01 est inchangée, et une case déduite y reste un doute.
- **Aller interrompu** : des cases qui n’étaient que déduites sont écartées pour la session, une fois le joueur revenu, car le retour peut en dépendre. Seule une lecture directe d’eau les rétablit. Aucun trajet suivant ne reprend donc le même chemin.

| Fin de l’aller | Cases écartées |
| --- | --- |
| `path_blocked` | La case devant |
| `off_path` (poche d’air, courant) | Celle où est le joueur, sauf au départ, et la prochaine qui n’est que déduite |
| `damage` (lave cachée, mais aussi tout autre coup) | Celle où est le joueur, sauf au départ, et tout le reste du trajet |

### Qui accepte l’eau déduite

`water_known(fluids, case, deduced=…)` est la seule porte, et refuse par défaut.

| Appelant | Accepte |
| --- | --- |
| `cave.plan_cave`, `ScreenCaver._way_refusal` (D3, aller) | Toute case déduite |
| `breath_trip.plan_trip`, `ScreenBreather._judge` (D7, aller) | Toute case déduite |
| `dive.plan_dive`, `ScreenDiver` (plongée, aller et remontée ; décision du joueur, 2026-12-24) | Toute case déduite sous une surface **vue** |
| `cave.way_back` (retour de D3 et D7) | Les seules cases déduites **déjà parcourues** |
| `screen_monument.KnownReturn` (D5) | Le chemin de l’aller, déjà parcouru |
| `monument.entry_water` (D5) ; `wreck._banks`, `_inner`, `breath_ways` (D4) | La case des pieds sous une surface **vue**, et le chemin |
| `bubbles.column_kind`, appelé par ces chemins | Pour **refuser** une colonne qui aspire |
| `breath_trip.hoped_refusal`, `way_doubts` | Pour choisir où regarder, jamais pour nager |
| `breath_trip.must_recentre` (D4, D5) | La case des pieds sous une surface **vue** |
| `ScreenControl._slowness`, pendant une étape de trajet immergé seulement (D5) | Les yeux, pour les gardes **plus strictes** du cassage sous l’eau : fatigue inconnue refusée, durées à part |

Tous les autres appelants de `FluidMap.state` ou de `WATER` gardent l’eau vue : `surface`, `judge_bank`, `find_banks`, `exit_search`, `column_state` et `doubtful_cells` ; `swim`, `ice`, `rapids`, `travel`, `lava` (feu compris), `lava_bridge`, `bucket`, `bucket_trip`, `fishing` ; `wreck._under_water`, `view_doubts` et `dry_stand` ; `wreck_run._head_in_air` ; la remontée du combat immergé ; `screen_control`. Une case déduite ne prouve donc ni surface, ni berge, ni poche d’air, ni case sèche.

### Regards des buts

Avant `no_known_way`, `unseen_on_path`, `no_entry_water` (D5) ou `chest_unreachable` (D4), le but demande `scan_area` avec `water` vers les cases qui manquent au trajet le plus court possible. Joueur prouvé au sec, 4 balayages de 16 cases au plus par but, jamais deux fois la même case. Aucune entrée dans l’eau. Après un accès connu puis manqué, D4 ne regarde plus.

**Élan de l’entrée.** Le joueur finit souvent une colonne plus loin que la case d’entrée, et D7 part de la surface où il flotte, qui doit être vue. Deux raccords dans les buts, D7 inchangé :

- **À terre** (`landing_doubt`, `surface_sight`) : la surface de la colonne suivante, tout droit depuis la berge, est regardée aussi, dans la même borne de 4 balayages. Le regard est choisi pour sortir par le bas de la case d’air et toucher l’eau : une lecture prouve la surface.
- **Dans l’eau** (`Crossing.recentre`) : si le trajet ne peut pas partir de la colonne du joueur, ou si la place est juste sous lui, un tronçon de `swim_segment` le ramène à la case d’entrée. Un seul essai ; ensuite D7 juge.

### Cas où la règle se trompe

- **Poche d’air cachée**, sous un surplomb ou dans une épave : le regard la traverse sans que F3 la montre. Le joueur y tombe ou y perd sa ligne : demi-tour (`off_path`, `path_blocked`). La règle ne la donne jamais pour de l’air.
- **Lave cachée derrière l’eau** : invisible, et non détectée avant le contact. La santé qui baisse déclenche le demi-tour.
- **Courant ou bulles** : `off_path`, ou `pull_on_path` si le fond a été lu.
- Une autre source plus bas, séparée par de l’air, passe pour la même eau.

### Limites

- Une case à la hauteur de la surface n’est jamais déduite. Dans une eau de deux blocs, où la tête reste à cette hauteur, seuls les premiers blocs depuis la rive s’apprennent.
- Le bloc visé doit être à 20 blocs au plus de l’œil : un fond plus loin n’apprend rien.
- La rive cache l’eau à son pied et tout ce qui est sous un toit.
- D4 regarde de la place où il a trouvé le coffre, sans se déplacer, et il lui faut déjà une berge prouvée.
- La carte n’apprend toujours rien pendant un trajet immergé.
- L’élan n’est prévu que d’une colonne, tout droit. Un courant qui porte le joueur ailleurs, au-dessus d’une eau jamais vue, finit en refus de D7 et retour à terre.
- Un coup sans rapport avec le chemin (`damage`) condamne aussi le reste du trajet : prudence voulue, le but peut s’arrêter alors que la voie était bonne.
- Une poche d’air qui fait seulement tomber le joueur, sans l’écarter de sa ligne, peut finir autrement (`unseen_cell`, `path_blocked`).

### Mesure en jeu qui tranche

Dans le monde de qualification, au bord d’une eau profonde sans surplomb : relever `Targeted Fluid` et `Targeted Block` d’un même regard vers le fond, noter les cases déduites, puis vérifier le contenu réel de chacune, sans plonger, par une commande d’opérateur ([10.148 et 10.149](execution-ecran.md#10148-lecture-seule--lignes--targeted-fluid--et--targeted-block--ensemble)). L’hypothèse est **confirmée** si toutes sont de l’eau ; **infirmée** dès qu’une seule ne l’est pas hors des cas ci-dessus, ou si les deux lignes ne s’affichent pas ensemble. Vérifier aussi ce que nomme la ligne de fluide quand l’œil est dans l’eau.

### Gardes et tests de D10

**T** = `tests/test_deep_water.py`, simulateur `tests/deep_sim.py`. Les cartes y sont apprises par des regards simulés. Aucun retrait effectif des gardes n’a été exécuté.

| Garde | Où | Test |
| --- | --- | --- |
| Sous la surface, avant le bloc, franchement | `water_map.py`, `deduced_water` | T `RuleTests` |
| Bloc illisible : rien | `water_map.py`, `record` | T `MapTests.test_without_a_readable_block_nothing_is_deduced` ; refus de D7, D5 et D4 |
| Lecture directe, bloc, regard au travers : effacée | `observe`, `drop_blocks`, `record` | T `MapTests` |
| Marge de la lave | `_deduce`, `_leave_lava` | T `MapTests.test_lava_seen_later_clears_its_margin_and_forbids_any_deduction_there`, `DeepTripTests.test_lava_seen_near_the_place_refuses_the_trip` |
| Refusée par défaut, jamais une surface ni une berge | `water_known` | T `CallerTests.test_every_other_use_keeps_the_water_seen` |
| Retour par les cases parcourues ou vues | `cave.py`, `way_back` | T `CallerTests.test_the_way_back_takes_only_the_deduced_cells_already_travelled` |
| Cases fautives écartées, même chemin jamais repris | `screen_cave.py`, `_reject` | T `DeepTripTests.test_an_obstacle_leads_back_and_its_cell_is_never_tried_again`, `DeepMonumentTests.test_a_place_that_carries_the_player_away_is_not_tried_again`, `test_a_place_that_hurts_condemns_the_rest_of_its_way` |
| Surface où porte l’élan regardée de la rive | `breath_trip.py`, `landing_doubt`, `surface_sight` | T `DeepMonumentTests.test_the_goal_looks_at_the_water_then_brings_the_block_ashore` |
| Retour à la case d’entrée | `travel_run.py`, `recentre` | T `DeepWreckTests.test_the_goal_looks_at_the_water_then_brings_the_gold_ashore` |
| Cassage sous eau déduite jugé immergé | `screen_control.py`, `_slowness` | T `DeepMonumentTests.test_the_goal_looks_at_the_water_then_brings_the_block_ashore` |
| Urgence, focus : rien ne suit | `screen_swim.py`, `_hold` | T `DeepTripTests.test_an_emergency_stop_or_a_lost_focus_sends_nothing_more` |
| Regards bornés, de la terre ferme | `monument_run.py`, `wreck_run.py`, `_look_at_water` | T `DeepMonumentTests`, `DeepWreckTests` |

**À qualifier** : la règle elle-même, `SOURCE_TOP`, `RAY_EDGE`, `MAX_WATER_LOOKS` et `MAX_SIGHTS`.

## D6 : documentation de la livraison D

**Partiel : simulation seulement.** Aucune simulation citée dans ce document n’est un essai en jeu. La [procédure D](execution-ecran.md#10147-livraison-d--cadre-commun-des-essais-en-jeu) (10.147 à 10.160) est écrite, pas jouée.

### Ce que la manageuse peut demander

**Rien.** Aucun format de la livraison D n’est accepté par l’opérateur, donc aucun n’est annoncé comme disponible.

| Brique | Qui l’appelle |
| --- | --- |
| Effets et potions (D1), passage vers une poche (D3), trajet sous potion (D7, D9), combat immergé (D8), eau déduite (D10) | les seuls buts internes ci-dessous |
| Combat en surface (D2), `swim_breathing` seul | personne |
| Fatigue de minage (D8) | tout `break_block`, y compris hors de l’eau |
| But `loot_wreck` (D4) | `goals.run_goal`, depuis un script ; refusé par `parse_goal`, donc par `delegate` |
| But `monument` (D5) | `run_monument_goal`, depuis un script ; refusé de même |

### Risques

- **Noyade si l’effet s’arrête d’un coup au loin.** Accepté par l’opérateur (D9). Le demi-tour part dès que l’icône manque, mais le joueur n’a que son air ordinaire : au-delà, il peut se noyer. `airless_max` donne le pire temps prévu, `airless_over_ordinary` dit s’il dépasse cet air. Ni l’un ni l’autre ne refuse le trajet.
- **Poche d’air ou lave cachée derrière l’eau déduite** (D10). Invisible pour F3. La poche fait tomber ou dévier le joueur ; la lave n’est connue qu’au contact, par la santé qui baisse. Le demi-tour suit, il ne prévient pas.
- **Coffre ouvert sous l’eau** (D4) : jusqu’à 22 s sans relire l’effet, l’air ni la santé. Ce temps s’ajoute au pire temps sans air.
- **Appui de cassage sous l’eau** (D5) : santé, effet et air non lus, 8 s d’appui et 11,5 s avec les preuves. Un gardien tire de plus loin que ce que F3 montre.
- **Arrêt d’urgence ou focus perdu** : aucune entrée ne suit, même sous un plafond ou menu ouvert. Le joueur doit ressortir seul.
- **Vitesses supposées.** Tout retour est calculé avec des vitesses jamais mesurées. Plus lentes en réalité, elles rendent le retour trop tardif.

### Constats de la relecture

- **Corrigé dans la documentation** : D1, D3, D7 et D8 disaient qu’aucun but ne les appelait, D3 et D7 que le chemin devait être entièrement vu, D8 que la retraite de D7 restait à fournir, D4 qu’un bloc de monument devait toucher le groupe.
- **Non corrigé dans le code** : plusieurs messages parlent encore d’un chemin « entièrement vu » (`breath_trip.DETAILS`, `cave.plan_cave`, textes de preuve d’`engine.py`), alors que l’eau déduite y est acceptée depuis D10.
- **Lu sans usage** : enchantements du casque et des bottes, vision nocturne, grâce du dauphin, résistance au feu.

### Ce que les tests ne prouvent pas

- **DOC-01 et ACC-01** n’ont aucun test : relecture et essais en jeu seulement.
- **SUB-01 à SUB-06** : tests simulés seulement. Les simulateurs suivent le jeu de mémoire ; ils éprouvent les règles, pas le jeu.
- **SUB-02 dans les buts** : les tests de D4 et D5 remplacent la lecture des effets et la potion par leur effet. La prise réelle n’est éprouvée que seule, sur des images construites.
- **SUB-05 et SUB-06, reconnaissance** : listes de blocs écrites de mémoire, jamais confrontées à une structure générée.
- **BAT-10** : seul le refus de la laisse est testé, le geste n’est pas écrit.
- **REG-01 et TST-01** n’ont pas de test propre : suite complète et relecture.
- **SUB-02, enchantements** : leur lecture est testée, leur prise en compte n’est pas écrite.

**Comparaison au cahier.** Liste des 45 exigences transmise par le maître et comparée à la [table](#exigences-modules-tâches-et-tests) : aucune ne manque, et chaque classe de test citée a été retrouvée dans `tests/`. Restent sans test probant BAT-10, REG-01, TST-01, DOC-01 et ACC-01 ; SUB-02 est partielle.
