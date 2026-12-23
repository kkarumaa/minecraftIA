# Eau et bateaux : conception de la livraison A

**Statut : A1 écrite (carte des fluides, berges, réglage `water`) ; A2 à A7 à faire.** Rien de ce chantier n’a été essayé dans Minecraft. Les tests d’A1 sont des simulations. Aucun trajet existant ne change : la carte des fluides n’est encore appelée par aucune action.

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

## Conception des tâches suivantes

Les noms de modules d’A2 à A6 sont des propositions ; les noms de capacités, de motifs et les bornes citées viennent du cahier.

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
| Vitesses de nage et de bateau, glissades, dérive | non fixées | Mesures avant tout choix par durée | A2, A6 |

## Exigences, modules, tâches et tests

Les tests d’A1 existent. Ceux des autres tâches sont **prévus** (noms de fichiers indicatifs).

| Exigence | Module | Tâche | Tests |
| --- | --- | --- | --- |
| EAU-01 carte de l’eau | `water_map.py` | A1 | `test_water_map.py` : `FluidStateTests`, `RayTests`, `RecordTests`, `DoubtTests`, `SimulatedPondTests` |
| EAU-02 berges | `water_map.py` | A1 | `test_water_map.py` : `BankTests`, `ExitSearchTests`, `SimulatedPondTests` |
| BUT-06 réglage `water` | `water_config.py`, `state.py` | A1 | `test_water_config.py` : `WaterConfigTests` |
| EAU-03 tronçon de nage | `swim.py` | A2 | `test_swim.py` : case non vue refusée, tête sous l’eau, preuve après l’arrêt des touches |
| EAU-04 entrée et sortie | `swim.py` | A2 | `test_swim.py` : 3 essais, autre berge, `exit_failed` |
| EAU-07 arrêt dans l’eau | `swim.py`, `runtime/screen_swim.py` | A2 | `test_screen_swim.py` : remontée bornée, urgence et focus perdu sans touche tenue, `in_water` |
| EAU-08 dérive | `swim.py` | A2 | `test_swim.py` : cap corrigé, autre trajet, berge proche |
| EAU-05 plongée | `dive.py` | A3 | `test_dive.py` : remontée inconnue refusée, budget aller et remontée, chaque cause de remontée |
| EAU-06 air douteux | `air_watch.py` | A3 | `test_air_watch.py` : 20 lu avant et après 2 s d’immersion |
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

REG-01 et TST-01 sont cités par le plan d’A1 sans énoncé : ils sont lus ici comme « aucune régression » et « tests automatisés avec cas de refus ».

## Limites connues

- **La ligne de fluide peut sortir de l’écran.** Mesure N0 : à l’échelle 4 en 1104 px de haut, les étiquettes de `grass_block` la repoussent sous le bas. Une berge en herbe peut donc rester `return_bank_unconfirmed`. C’est le premier point à mesurer en jeu ; s’il se confirme, A2 aura besoin d’une autre preuve, à décider avec le joueur.
- La forme exacte de la ligne et l’affichage de `minecraft:empty` viennent du code de 1.20.6, jamais d’un écran observé.
- Une dalle ou une couche de neige ne fait jamais une berge : F3 n’en donne pas la hauteur.
- Le courant n’est pas lu : la carte ne distingue pas une source d’une eau qui coule.
- Les fluides de mods restent inconnus.
