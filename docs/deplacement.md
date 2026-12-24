# Déplacement (marche et navigation) : conception proposée

**Statut : livré.** Marche jouée en jeu sur monde plat ([10.87](execution-ecran.md#1087-marche-continue-surveillée-n2-du-déplacement) à [10.93](execution-ecran.md#1093-sous-missions-de-bout-en-bout-avec-déplacement)) ; terrain naturel, but `find` et eau : simulation seulement. Les tableaux de conception plus bas datent d’avant le code : en cas d’écart, le code fait foi. Spécification de mission concernée : [collecte de la ferme à fer](../tasks/collect_iron_farm_materials.md). Suivi : [etat.md](pilotage/etat.md) (exigences E6 et E6.D).

Révision du 2026-12-17 : la première proposition (pas d’un bloc, arrêt et lecture après chaque pas, accroupi partout, trajets déclarés obligatoires) était trop lente (≈ 25 s pour 20 blocs). Sur remarque du joueur, elle est remplacée par un **balayage du terrain par F3** suivi d’une **marche continue surveillée**, l’accroupissement n’étant décidé que près des bords. Le joueur accepte de commencer par cette approche, avec une réserve, et demande d’**enregistrer le monde au fur et à mesure de sa découverte** pour gagner du temps : la carte du terrain devient persistante dès le premier lot (DP9).

## Mesures N0 (2026-12-17)

Mesures en jeu, vanilla 1.20.6 solo, détail en [10.85](execution-ecran.md#1085-mesures-n0-du-déplacement-sans-modification-du-moteur) :

- **Confirmé** : portée du bloc visé 20 blocs ; balayage cohérent (chaque trame donne angles et bloc concordants) ; 4,31 blocs/s debout, 1,30 accroupi, sans dérive ; montée automatique d’une dalle ; l’accroupissement retient au bord.
- **Coût** : lecture complète 0,157 s (≈ 6/s), dont 2 × 0,031 s de capture ; 81 % d’un cœur pendant la boucle ; FPS inchangés sur la machine de mesure (haut de gamme ; PC modeste non mesuré).
- **Corrigé dans la conception** :
  - surveillance de la marche debout impossible avec la lecture complète (1,3 bloc parcouru entre la dernière trame lue et l’arrêt) : la lecture réduite (N1) est un **préalable** à la marche debout ; avant elle, marche accroupie seulement ;
  - **ordre de relâchement** : avance d’abord, arrêt prouvé (deux lectures identiques, ≥ 0,6 s mesurées), Maj ensuite ; relâcher Maj avec de l’élan fait tomber ; exception depuis le 2026-12-19 : si le corps, élargi de 0,1 bloc, tient sur une seule colonne au sol prouvé plein, l’immobilité lue suffit ;
  - un arrêt alors que l’avance est tenue en étant accroupi signale un **bord atteint** ;
  - **l’eau n’est pas vue** par le bloc visé (le rayon la traverse) et la ligne de fluide sort de l’écran sous une longue liste d’étiquettes : une case traversée sans bloc est traitée comme un trou (échec fermé), l’eau au-dessus du sol reste non détectée (QD7) ;
  - la carte exige l’**identifiant du bloc visé** (dalle, tapis, herbe haute), que le lecteur ne rend aujourd’hui que pour les stations.

## État de N1 (2026-12-17)

- **Lecture réduite livrée et qualifiée en jeu** ([10.86](execution-ecran.md#1086-lecture-réduite-de-f3-n1-du-déplacement)) : 11 ms au lieu de 151 ms, ≈ 90 lectures/s, 73 sondes par seconde de balayage, glissade debout mesurée à 0,47 bloc.
- **Carte du terrain livrée (simulation)** : `minecraftia/terrain.py`. Une sonde marque le bloc visé `solid` (avec son identifiant) et les cases que le rayon traverse sur au moins 0,1 bloc `empty` ; une marche prouvée marque vides les cases du corps et pleines celles sous les pieds (hauteur entière seulement ; sur une dalle, rien n’est déduit). Une case absente est inconnue ; rien n’est déduit d’une voisine. Un vide traversé ne remplace jamais un bloc connu (dalle, barrière) : la case devient douteuse, donc `unknown`, jusqu’à une nouvelle sonde positive ; un bloc visé remplace un vide en gardant la contradiction. `classify` rend `walkable`, `hole` (rien sous les pieds, **eau comprise**, QD7), `blocked` ou `unknown`. `record` intègre directement une `TrackReading`.
- **Mémoire version 4** : table `terrain` (une ligne par case, monde et dimension), migration **paresseuse** : une mémoire en version 3 reste inchangée tant qu’aucune case n’est enregistrée ; le premier `save_terrain` crée la table et passe en 4. Plafond de 200 000 cases par monde et dimension. `load_terrain` filtre par cube et par âge (validité plus courte sur un serveur, choisie par l’appelant). Consultation : `mc.py memory --backend screen --world <monde> --terrain` (résumé : comptes, étendue, dates ; aucune coordonnée listée) ; effacement : `--clear-terrain`. `--backend` accepte désormais `screen`.
- **N2 : tronçon continu surveillé livré et essayé en jeu** ([10.87](execution-ecran.md#1087-marche-continue-surveillée-n2-du-déplacement)) : `screen_walk.py` (mode DP3 par la carte, surveillance DP5, arrêt constaté sur 0,15 s, preuve DP6), `ScreenInputs.hold_during`, `runtime/screen_walk.py`. Debout : arrivée à 0,04 bloc ; mur : `path_blocked` ; fosse accroupi : arrêt au bord sans chute.
- **`walk_segment` exposé au moteur** ([10.88](execution-ecran.md#1088-tronçon-de-marche-par-le-moteur-walk_segment-n2-du-déplacement)) : capacité **interne** (décision : la manageuse ne pilote pas les touches, principe 5 ; protocole v1 inchangé ; `walk ms` du catalogue reste non qualifié à l’écran). Regard tourné vers l’arrivée et baissé de 35° par `look_by` ; accroupi sur terrain inconnu ; refus sans entrée devant un trou ou un obstacle connu. Essayé en jeu par `Engine.propose` : coffre, mur, fosse, retours sur sol connu debout.
- **N3, approche d’une station** ([10.89](execution-ecran.md#1089-approche-dune-station-par-le-but-n3-du-déplacement)) : le but `station` des sous-missions enchaîne tronçons `walk_segment` (ligne droite vers une colonne à portée), `target` et `open` ; `navigate` du protocole est inchangé et reste le repli des autres backends. Essayé en jeu : coffre ouvert depuis deux directions ; une montée sur un bloc non plein arrête en incertain.
- **DP2, contournement** ([10.90](execution-ecran.md#1090-contournement-dun-obstacle-par-itinéraire-sur-la-carte-dp2-du-déplacement)) : A* sur la carte (`route.next_column`), replanifié après chaque tronçon ; un mur inconnu est appris en marchant puis contourné. Essayé en jeu : coffre ouvert derrière un mur, deux passes.
- **Balayage à l’arrêt** ([10.91](execution-ecran.md#1091-balayage-du-regard-à-larrêt-contre-un-obstacle-dp2-du-déplacement)) : six regards de part et d’autre après un heurt ; en jeu, heurts divisés par deux sur mur inconnu, aucun heurt avec la carte de la passe précédente. Correctif du classifieur : une paroi qui remplit la vue n’est plus prise pour un menu.
- **Marche d’un bloc** ([10.92](execution-ecran.md#1092-marche-dun-bloc--montée-par-saut-et-descente-step_segment)) : capacité interne `step_segment` (montée par saut, descente relâchée avant le point de chute), itinéraire à plusieurs hauteurs ; descente seulement vers un sol connu. Essayé en jeu : montée et descente vers le coffre, deux passes chacune.
- **Fait** : sous-missions de bout en bout avec déplacement ([10.93](execution-ecran.md)) ; demi-blocs franchis sur un même plancher (lit qualifié en jeu) ; obstacle appris par une visée refusée.
- **Reste** : dalle à qualifier en jeu, corrections de cap, plafond de cadence, carte enregistrée en mémoire pendant une session, balayage avant un tronçon inconnu, démarrage hors de l’origine (DP7), mission de la ferme à fer complète par une manageuse MCP réelle (sommeil compris).

## Terrain naturel : relief, obstacles et dangers (2026-12-18, simulation)

Chantier « Déplacement sur relief et recherche de ressources ». Tout ce qui suit est prouvé **en simulation seulement** (`tests/test_relief.py`, `tests/test_dp7_start.py`) ; la procédure d’essai en jeu est en [10.101](execution-ecran.md#10101-procédure-dessai-en-jeu-du-déplacement-sur-terrain-naturel-à-jouer-sur-main).

- **Montées et descentes enchaînées** : l’itinéraire (`route.next_move`) enchaîne marches d’un bloc et tronçons sur un escalier naturel ; la route est recalculée après chaque pas depuis la position lue.
- **Chute bornée** : `step_segment` descend de 1 à `MAX_DROP` = 3 blocs (`terrain.py`, décision du joueur : plus haute chute sans dégâts en vanilla ; **à qualifier**), seulement vers une colonne connue praticable dont les cases de chute sont **connues vides** (`route.drop_clear`). Au-delà : refus `drop_too_high` sans entrée (moteur et backend) ; cases de chute non prouvées : `drop_unproven` (backend). La montée reste d’un bloc au plus. L’argument de `step_segment` admet donc une descente de 2 ou 3 blocs naguère refusée (ajout).
- **Blocs partiels** (`PARTIAL_HEIGHTS`, par suffixe d’identifiant, sans espace de noms codé) : tapis, plaques de pression, lit (hauteur connue, franchis sans saut, marche debout) ; dalles et couches de neige : hauteur **inconnue** (F3 ne rend pas `type=bottom|top|double` au lecteur), la case est `unknown` : marche accroupie sous surveillance de `y`, jamais un pari. Un rayon passé au-dessus d’un bloc partiel connu n’est plus une contradiction (issue `kept`).
- **Dangers** (`HAZARD_BLOCKS`, liste extensible) : bloc de magma, feu, feu de camp, cactus, buisson de baies, neige poudreuse, stalactite, rose du Wither, toile d’araignée… Nouvelle issue `hazard` de `classify` : jamais pris comme sol, au corps ni à la tête ; refus `hazard_on_path` d’un tronçon qui en traverse un. La lave et l’eau ne sont pas vues par le bloc visé : elles restent des trous (QD7). Feuillages : blocs pleins (obstacle au corps, sol acceptable dessus).
- **Repli borné** : l’approche d’une station compte ses écarts (pas sans avance, position finale à plus de `APPROACH_DEVIATION` = 0,5 bloc de l’arrivée prévue) et ses pas ; au-delà de `MAX_APPROACH_SETBACKS` = 4 écarts ou `MAX_APPROACH_MOVES` = 40 pas, arrêt `path_blocked` avec la dernière position, `approach_moves` et `approach_setbacks` dans l’évidence.
- **Itinéraires plus longs** : `ROUTE_RADIUS` = 64 colonnes, `ROUTE_MAX_NODES` = 30 000 ; trajet de 47 blocs en relief calculé en ≈ 0,1 s (échec `no_route` dans un terrain très inconnu : ≈ 0,7 s). Le rayon de zone est plafonné à 64 par `Config.load` (`MAX_ZONE_RADIUS`, relevé de 20 par décision du joueur).
- **Départ hors de l’origine (DP7)** : clé facultative `start_anywhere` (booléen, défaut faux = comportement historique, `not_at_origin`). Vraie : le démarrage accepte toute position lue dans la zone (avec la marge de déplacement) ; l’origine reste le centre du rayon. Portée hors des champs de `Config` : `asdict(config)` inchangé (dette E8.1) ; une copie par `dataclasses.replace` la perd (retour au comportement strict).

**Glace et passage de blocs sur la lave (2026-12-23, simulation seulement).** Sur une glace connue, la marche est accroupie et relâche l’avance d’après la distance d’arrêt ([eau et bateaux, B3, glace](eau-et-bateaux.md#b3--lave-glace-et-eaux-difficiles-dans-les-trajets)). La marche garde une marge autour d’une lave connue ; quand aucun détour n’existe, `move_to` et les buts qui s’en servent peuvent poser un passage de blocs, avec la permission `placing` (même section). Essai en jeu : [10.120, 10.125 et 10.126](execution-ecran.md#10118-livraison-b--cadre-commun-des-essais-en-jeu), non joués.

## Recherche d’une ressource : but `find` (2026-12-18, simulation)

La manageuse peut demander de **trouver** une ressource sur un terrain inconnu, par `delegate` avec `criteria: {"goal": {"kind": "find", "resource", "radius"?, "seconds"?}}` (ajout au protocole v1 ; `tests/test_find_goal.py`, `tests/test_explore.py`, simulation seulement).

- **`resource`** : un nom (`tree`, `stone`, `water` et leurs alias français `arbre`, `pierre`, `eau`), un tag `#ns:chemin` ou un identifiant (`minecraft:` par défaut). Les noms se traduisent en **tags de blocs lus dans les jars** du client (`minecraft:logs`, `minecraft:base_stone_overworld`) ; tags illisibles : repli sur des identifiants vanilla (`FALLBACK_IDS`, consigné dans `matched_by`) ; un `#tag` sans tags lisibles est refusé (`tag_unavailable`). Aucun modpack codé.
- **Bornes** : `radius` borné par `min(64, rayon de la zone)` (réduction signalée par `radius_clamped`) ; `seconds` de 60 à 600 (défaut 180) ; délai annoncé `30 + seconds` ; au plus 24 pas d’exploration, 4 vers une même colonne de frontière.
- **Déroulement** ([explore.py](../src/minecraftia/explore.py), `FindRun` dans [goals.py](../src/minecraftia/goals.py)) : balayage sur place par la capacité **interne** `scan_area` (`step` 15 à 90°, bande `level`, `ground` ou `all`, au plus 72 regards ; une sonde F3 par regard inscrite sur la carte du terrain ; aucune touche de marche ; permise de nuit, le joueur ne bouge pas ; preuve : vue de jeu et position inchangée) ; si rien n’est vu, un pas vers la **frontière** de la carte (colonne praticable voisine de colonnes jamais vues, par `route.next_move`), nouveau balayage, et ainsi de suite. Seuls les blocs sondés **pendant** la recherche prouvent un résultat ; la mémoire sert à planifier.
- **Eau** : le bloc visé de F3 traverse l’eau ; la ligne « Targeted Fluid » est désormais lue en ajout (`F3Reading.target_fluid`, inconnue si la ligne n’est pas unique, du bon côté, suivie d’un identifiant lisible et sur le rayon du regard). L’eau n’est trouvée que par une lecture positive ; son absence n’est jamais prouvée (`fluid_absence_proven: false`). Les fluides vus restent dans la session (aucune table nouvelle).
- **Compte rendu** : `succeeded` / `found` avec `evidence.found = {block, id, distance, accessible, fluid}` et jusqu’à 5 `candidates` ; sinon `blocked` / `not_found` avec `evidence.not_found.stop` (`radius_exhausted`, `budget_exhausted`, `no_route`). Toujours : `coverage` (`columns_seen`, `columns_in_radius`, `fraction`, `radius_covered`), `scans`, `looks`, `moves`, `matched_by`. Refus avant toute entrée : `tag_unavailable`, `fluid_unreadable`, `scan_unavailable`, `terrain_unavailable`.
- **Constantes à qualifier** : `LOOK_SECONDS` 0,8, `SCAN_OVERHEAD` 2, `BANDS`, `DEFAULT_YAW_STEP` 30, `COVERAGE_DONE` 0,9, `FRONTIER_GAIN_RADIUS` 4, `DISTANCE_WEIGHT` 0,5, `MIN_EXPLORE_DISTANCE` 2, `MAX_FIND_MOVES` 24, `MAX_LEG_MOVES` 4 ; `SCAN_MAX_SECONDS` 90 (`runtime/screen_control.py`).

## Pourquoi maintenant

Les stations (coffres, établi, four, lit) ne sont utilisables que si le joueur est déjà à portée, et le démarrage exige l’origine configurée (`not_at_origin`). La mission de référence (rayon de 20 blocs, coffres dispersés, dépôt près des lits, sommeil dès la nuit) ne peut donc pas aller de bout en bout. Le déplacement est le principal manque du produit.

## Existant au 2026-12-17

| Élément | Où | État |
| --- | --- | --- |
| `walk ms` (50 à 120 ms, touche `w` codée en dur, preuve : avance dans le lacet, caméra stable, `y` inchangé, marge de zone ; de nuit, rapprochement du lit) | `RULES`, [navigation.py](../src/minecraftia/navigation.py) `plan_move`, `verify_motion` | simulation et Forge ; **non qualifié** au backend écran (`SESSION_QUALIFIED` ne le contient pas) |
| `navigate target` (un pas d’au plus un bloc vers un bloc déclaré) | [engine.py](../src/minecraftia/engine.py) `propose`, `verify_observed` | simulation seulement ; **aucune exécution à l’écran** |
| `target` (visée d’un bloc déclaré, rotation absolue par `look_by`, preuve F3) | [screen_target.py](../src/minecraftia/screen_target.py) | qualifié en jeu (vanilla 1.20.6 solo) |
| Regard continu calibré (gain estimé puis **mesuré**) | [screen_aim.py](../src/minecraftia/screen_aim.py) | qualifié en jeu |
| Touches lues dans `options.txt` (`key.forward`, `key.sneak`, `key.sprint`…) par position physique | [screen_profile.py](../src/minecraftia/screen_profile.py) | lu ; jamais émis pour marcher |
| Zone : origine, boîte `base_min`/`base_max`, `radius`, `max_travel` | [state.py](../src/minecraftia/state.py) `Zone` | appliquée à toute lecture (`check_state`) |
| Maintien d’une entrée borné à **80 ms** (`InputLimits.max_hold`) | [screen_input.py](../src/minecraftia/screen_input.py) | pensé pour les clics ; la marche demande une borne dédiée |
| Capture : fenêtre entière par GDI `BitBlt`, deux trames par lecture ; lecture complète 0,13 à 0,17 s en vue de jeu (échelle 4, 2752×1104) | [win_capture.py](../runtime/win_capture.py), [observation-ecran.md](observation-ecran.md) | qualifié ; jamais utilisé en boucle continue |
| Buts : `station()` propose `target` à portée, `navigate` sinon ; hors portée ⇒ `not_in_position` | [goals.py](../src/minecraftia/goals.py) | fonctionnera dès que `navigate` sera offert |

## Ce qu’une image apprend du terrain

Sans mod, une image donne exactement, **sur la même trame** : la position (3 décimales), le lacet et le tangage, le **bloc visé** (coordonnées et type) et, s’il y en a un, le **fluide visé**. Le bloc visé de F3 est cherché bien au-delà de la portée d’interaction (20 blocs en vanilla, à vérifier en N0 sur la version utilisée). Chaque trame est donc une **sonde** : un rayon de direction connue et le bloc qu’il touche.

En tournant la caméra d’un mouvement continu, chaque trame capturée pendant la rotation est une sonde supplémentaire, sans arrêt entre elles. Viser le sol le long d’un trajet donne la hauteur de chaque case touchée ; viser à hauteur des yeux révèle les murs ; un fluide visé révèle l’eau ou la lave. Le reste de l’image (bords des blocs, profondeur) n’est pas exploité : cela demanderait de la vision par ordinateur, sans doute une nouvelle dépendance et une qualification par pack de ressources (piste ultérieure, hors de ce chantier).

## Principes

1. **Balayer, planifier, marcher, vérifier.** Le trajet vers un but est préparé par un balayage du sol, découpé en tronçons, puis chaque tronçon est parcouru en **une action bornée continue** (touche tenue) surveillée trame par trame, et prouvé par une lecture finale distincte.
2. **Le trajet n’est jamais supposé.** Une case n’est franchie que si elle a été sondée dans la session (ou déclarée par le joueur) et que la surveillance de la marche concorde. La mémoire peut proposer un trajet ; elle ne remplace ni le balayage d’une case inconnue ni la surveillance.
3. **Accroupi seulement là où il le faut.** Le jeu empêche un joueur accroupi de tomber d’un rebord. Le moteur s’accroupit à l’approche d’un bord ou d’une case non sondée, et marche debout sur un sol vérifié plat.
4. **Vitesse et distance d’arrêt mesurées, jamais codées en dur.** Estimées depuis les valeurs vanilla, puis mesurées dans la session (médiane). Un écart (effet de potion, glace, sable des âmes, mod) retire la marche avec son motif.
5. **Même circuit pour toutes les origines.** `navigate` garde sa signature du protocole v1 (`target` : un bloc déclaré). Le moteur planifie en interne ; la manageuse et l’agent local ne pilotent pas les touches.
6. **Indépendant du client et du serveur.** Touches, disposition et champ de vision lus dans `options.txt` ; aucune commande ni mod. `reducedDebugInfo` ⇒ aucune marche (règle Q6 existante). Sur serveur, la latence entre dans la distance d’arrêt mesurée.
7. **Coût machine borné et mesuré** (section [Charge pour le PC](#charge-pour-le-pc)).

## Décisions proposées

| # | Proposition |
| --- | --- |
| DP1 | **Balayage par F3.** Avant un tronçon inconnu, rotation continue de la caméra sur le sol du trajet (et à hauteur des yeux pour les murs) ; chaque trame capturée pendant la rotation donne une sonde (rayon, bloc ou fluide touché). Résultat : une **carte locale des hauteurs** du corridor (largeur d’un bloc de chaque côté), avec les cases inconnues explicitement marquées. Aucune case n’est déduite d’une autre. |
| DP2 | **Planification sur la carte.** Plus court chemin sur les cases sondées praticables (sol plein, au plus 0,6 bloc de montée, aucune descente au-delà de la marche automatique, deux blocs d’air au-dessus, pas de fluide), dans la zone et le rayon de la session. Une case inconnue sur le chemin déclenche un nouveau balayage, jamais un pari. Trajets déclarés par le joueur (`waypoints`, `links`) : **facultatifs**, en complément pour les passages que le balayage ne peut pas voir. |
| DP3 | **Mode de marche par tronçon** (N0 : debout seulement après la lecture réduite ; Maj relâché après l’arrêt prouvé). Debout sur un sol vérifié plat sans vide dans le corridor ; **accroupi** à moins de la distance d’arrêt mesurée (plus une marge) d’une descente de plus d’un bloc ou d’une case inconnue ; **refus** devant un saut, une échelle, une porte, de l’eau ou de la lave (`route_unsupported`). Le sprint reste hors de ce chantier jusqu’à sa qualification. |
| DP4 | **Marche continue surveillée.** Un tronçon = une action : orientation par `look_by`, touche d’avance (et d’accroupissement) tenue, **lectures réduites à la zone de F3 utile** pendant la marche, petites corrections de cap à la souris, relâchement dès que la position atteint la fin du tronçon moins la distance d’arrêt. Borne de durée dédiée (`move_max_seconds`), distincte de `max_hold` des clics. |
| DP5 | **Conditions d’arrêt immédiat** (relâchement de toutes les entrées) : `y` hors de la marge prévue, sortie du corridor, avance nettement inférieure à la vitesse mesurée (obstacle : `path_blocked`), position hors de la zone avec marge, bloc visé ou fluide inattendu, trame illisible ou trop vieille, perte de focus, arrêt d’urgence, menu ouvert. Puis réconciliation par une lecture complète. |
| DP6 | **Preuve d’un tronçon** : lecture complète distincte après l’arrêt (deux trames concordantes ⇒ joueur immobile), position à la tolérance de la fin prévue, `y` attendu, dans la zone ; sinon le tronçon est incertain et aucun nouveau tronçon ne part. |
| DP7 | **Démarrage hors de l’origine** : position lue dans la zone ; l’origine reste le centre du rayon et un but possible de `navigate`. |
| DP8 | **Nuit** : règle existante conservée (de nuit, seul un trajet qui rapproche du lit est permis). |
| DP9 | **Carte du terrain persistante dès N1** (demande du joueur) : voir [Carte du terrain](#carte-du-terrain-enregistrée-au-fil-de-la-découverte). |

## Carte du terrain enregistrée au fil de la découverte

Le terrain d’une base change peu : le payer une fois par monde plutôt qu’à chaque trajet est le principal gain de temps.

- **Ce qui est enregistré.** Chaque case dont l’état est prouvé : **sondée** (bloc ou fluide visé par F3 : coordonnées, type, plein, fluide ; air prouvé quand un rayon la traverse avant de toucher plus loin) ou **parcourue** (sol sous les pieds et deux cases d’air au-dessus, prouvés par une marche surveillée réussie, plus forte qu’une sonde). Pour chaque case : dernier état, date, session, nombre de confirmations, source.
- **Où.** Nouvelle table de la mémoire SQLite existante (`reports/worlds.sqlite3`, ignorée par Git), associée au monde et à la dimension comme le reste de la mémoire ; migration additive `user_version` 3 → 4, vérifiée par test sur une base de version 3. Le protocole v1 et le format de configuration ne changent pas.
- **Usage.** Le planificateur part de la carte : un trajet dont toutes les cases sont connues et récentes ne déclenche **aucun balayage**, seulement la marche surveillée. Seules les cases inconnues ou périmées sont sondées. La carte grandit à chaque mission.
- **Jamais une preuve seule** (règle d’AGENTS.md). La marche reste surveillée trame par trame ; une contradiction (hauteur, obstacle, avance freinée) arrête le tronçon, marque les cases concernées comme contredites et déclenche un nouveau balayage avant tout nouveau passage.
- **Péremption.** En solo, une case reste valable jusqu’à contradiction. Sur serveur (autres joueurs), durée de validité configurable et plus courte, et revérification à chaque passage ; la manageuse est informée que la carte peut être fausse.
- **Hors jeu.** La commande `memory` permet de consulter la carte (étendue, cases connues, contradictions) et de l’effacer pour un monde, par exemple après une transformation de la base.

## Charge pour le PC

La lecture en boucle ne tourne **que pendant un tronçon** (quelques secondes), jamais en attente. Le budget est fixé et vérifié en N0 :

- **Lecture réduite.** Pendant la marche, seules les lignes utiles de F3 sont capturées et lues (position, orientation, bloc et fluide visés), et non la fenêtre entière comme aujourd’hui (deux copies de 2752×1104 par lecture). La surface copiée et décodée est divisée environ par 10.
- **Fréquence bornée.** Cadence plafonnée (par exemple 10 lectures/s) et adaptée à la vitesse : le moteur ne lit que ce qu’exige la distance d’arrêt. Accroupi, une cadence plus faible suffit.
- **Un seul cœur.** La boucle est séquentielle (un fil) ; elle n’occupe au plus qu’un cœur pendant le tronçon, puis revient au repos.
- **Impact mesuré sur le jeu.** F3 affiche les images par seconde du jeu : N0 compare les FPS sans boucle, avec boucle complète et avec boucle réduite, et mesure l’occupation processeur du processus. Si l’impact dépasse un seuil configurable (par exemple 10 % de FPS), la cadence baisse ; en dessous de la cadence minimale exigée par la distance d’arrêt, la marche debout est retirée au profit de la marche accroupie (plus lente, donc moins exigeante).
- **PC modestes.** Le profil machine (E1) reçoit la cadence de lecture mesurée ; la manageuse voit la vitesse de déplacement réelle dans le catalogue (`capability_limits`).

## Ordre de grandeur (estimé, à mesurer en N0)

| Approche | 20 blocs |
| --- | --- |
| Pas d’un bloc avec arrêt, accroupi partout (première proposition) | ≈ 25 s |
| Balayage puis marche continue, debout sur sol vérifié | ≈ 8 à 10 s |
| Trajet déjà connu (carte enregistrée, même lors d’une session ultérieure) | ≈ 5 s |

Hypothèses : marche 4,3 blocs/s, accroupi 1,3 bloc/s (valeurs vanilla) ; balayage ≈ 1 s pour une dizaine de sondes ; une lecture réduite de quelques dizaines de ms. À 4,3 blocs/s, chaque lecture de retard ajoute environ 0,4 à 0,65 bloc à la distance d’arrêt : c’est elle qui fixe la marge avant un bord, donc où s’accroupir.

## Lots proposés

| Lot | Contenu | Preuve attendue |
| --- | --- | --- |
| N0 | **Mesures en jeu**, sans modification du moteur (script d’opérateur, comme E8.0) : portée du bloc et du fluide visés de F3 ; sondes par trame pendant une rotation continue (nombre, cohérence trame/angle) ; vitesse debout et accroupi ; délai avant mouvement ; distance d’arrêt après relâchement ; marche automatique sur une dalle ; accroupi au bord ; durée et coût processeur d’une lecture réduite de F3 ; FPS du jeu avec et sans boucle. | Minecraft 1.20.6 vanilla solo, monde de qualification restauré ; tableau de mesures dans [execution-ecran.md](execution-ecran.md). |
| N1 | **Lecture réduite, sondes et carte persistante** : capture limitée aux lignes utiles de F3, sonde par trame pendant un mouvement de regard, carte des hauteurs avec cases inconnues, enregistrée dans la mémoire (migration 3 → 4), consultable par `memory`. | Simulation (caméra simulée par lancer de rayon, comme `target_fixtures`), puis jeu : balayage d’un sol plat, d’un trou, d’un mur, d’une flaque. |
| N2 | **Tronçon continu surveillé** : touches lues, borne `move_max_seconds`, calibration de la vitesse et de la distance d’arrêt, conditions d’arrêt DP5, preuve DP6, relâchement après échec, arrêt d’urgence et perte de focus pendant le maintien, accroupissement par tronçon. `walk` qualifié au backend écran. | Simulation, puis jeu : ligne droite debout, contre un mur (`path_blocked`), le long d’un bord accroupi. |
| N3 | **`navigate` vers une station** : balayage, planification, tronçons, arrêt à portée, puis `target` existant ; démarrage hors de l’origine ; trajet de nuit vers le lit. Mission de la ferme à fer par la manageuse de bout en bout. | Simulation (buts bout en bout), puis jeu : parcours complet par une manageuse MCP en vanilla solo. |
| N4 | Trajets déclarés facultatifs, sprint, variantes moddé (Forge 1.20.1) et serveur (latence, autres joueurs, `reducedDebugInfo`). | Par variante, avec l’accord du joueur. |

Chaque lot commence par la simulation ; chaque série d’entrées en jeu reste soumise à l’accord du joueur (N12).

## Risques et limites connus

- **Ce que F3 ne voit pas** : un bloc non plein (herbe haute, tapis, dalle supérieure) peut fausser la hauteur sondée ; un trou caché sous un bloc non plein n’est pas vu. L’accroupissement près de toute case douteuse et la surveillance de `y` en limitent l’effet.
- **Entités et autres joueurs** : invisibles pour la sonde ; une poussée fausse la surveillance ⇒ arrêt et réconciliation, sans reprise automatique.
- **Glissade** : sur glace ou avec un effet de vitesse, la vitesse mesurée s’écarte ⇒ marche retirée avec motif.
- **Focus** : une perte de focus pendant un maintien met le jeu en pause ; le relâchement est garanti par le moniteur existant ; l’effet est réconcilié par une lecture neuve.
- **Capture GDI** : son coût réel en jeu (lecture du tampon composé par Windows) n’a jamais été mesuré en boucle ; N0 le mesure avant tout choix de cadence.

## Questions pour le joueur

- **QD1 — Approche** : valider le balayage par F3 et la marche continue surveillée (DP1–DP6), avec trajets déclarés seulement facultatifs ?
- **QD2 — Accroupissement** : valider l’accroupi décidé par tronçon (DP3), sprint reporté ?
- **QD3 — Démarrage hors de l’origine** : validé le 2026-12-18 sous la forme de la clé facultative `start_anywhere`.
- **QD4 — Charge machine** : valider le principe d’un plafond configurable (cadence de lecture, perte de FPS tolérée, par défaut 10 %) ?
- **QD5 — Essais N0** : autorisés et réalisés le 2026-12-17 (10.85).
- **QD6 — Carte du terrain** : décidé le 2026-12-17, enregistrée dès N1 (demande du joueur).
- **QD7 — Eau et fluides** : décidé le 2026-12-17 : l’eau est contournée comme un trou (toute case traversée par un rayon sans bloc est une case à éviter) ; pas de détection visuelle pour l’instant. **Remplacée pour l’eau par DE1.**
- **DE1 — Eau vue** ([eau et bateaux](eau-et-bateaux.md), partiel : simulation seulement) : **l’eau vue peut être traversée**, à la nage ou en bateau, par les trajets des buts. La marche ne change pas : elle ne passe jamais par l’eau, et une case vide non reconnue comme eau reste un trou. Sans lecture des fluides ou sans nage offerte, la règle de QD7 s’applique telle quelle. La lave reste évitée.
