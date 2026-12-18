# Poser un bloc (`place_block`) : conception

Chantier « agir sur le monde », lot 4 sur 4 (décision du joueur du 2026-12-18) : (1) barre rapide et objet tenu, (2) casser un bloc ([monde-casser.md](monde-casser.md)), (3) ramasser les objets tombés, (4) **poser un bloc**. Suivi : [etat.md](pilotage/etat.md). Modèle de chantier : [déplacement](deplacement.md).

**Statut : simulation seulement.** Aucune entrée n'a été envoyée à Minecraft pour ce lot. Toutes les constantes non mesurées sont configurables et marquées « à qualifier » ; les mesures en jeu sont listées en [fin de document](#mesures-à-faire-en-jeu).

## Ce qui existe déjà

- Lecture complète (F3, vue de jeu, menus) et **lecture réduite** de F3 (`screen_track.TrackReading`, ≈ 11 ms, 10.86) qui rend le bloc visé **et son identifiant brut** (`minecraft:stone`…), recoupés avec le rayon du regard.
- Regard continu calibré (`ScreenControl.look_by(to=…)`, qualifié en jeu) et visée d'un bloc (`screen_target`).
- Raccourcis lus dans `options.txt` : `key.use` (même impulsion que `open` et `sleep`, jamais le bouton gauche), `key.sneak`.
- Garde des entrées (fenêtre, focus, F8, fichier d'arrêt, relâchement garanti) de `ScreenInputs.run`.
- Carte du terrain de la session (`terrain.py`) : cases sondées pleines (avec identifiant) ou vides.

**F3 ne donne pas la face visée** en 1.20.6 vanilla (seulement `Targeted Block: x, y, z` et l'identifiant). La face est donc **calculée** : le moteur vise lui-même le centre de la face voulue, puis vérifie par géométrie que le rayon relu (position et angles de F3) entre dans le bloc d'appui par cette face, avec une marge aux arêtes.

## Décisions (P1–P10)

| # | Décision |
| --- | --- |
| P1 | **Autorisation de session, défaut : rien.** Clé facultative `placing` de la configuration : `blocks` (identifiants de blocs posables, obligatoire, non vide ; pas de tags dans ce lot), `area` (`min`/`max`, boîte entière dans la zone) ou `radius` (autour de l'origine, ≤ rayon de la zone ; défaut : toute la zone), `supports` (identifiants d'appui admis en plus des blocs vanilla pleins, pour les mods ; défaut vide). Absente : `place_block` n'est pas offert (absent du catalogue, refus `placing_not_permitted`). Comme `pause_stops_time` et `breaking`, la clé est validée par `Config.load` mais **n'entre pas dans `Config`** (`asdict(config)` inchangé). Jamais de pose dans la case d'un coffre, d'un établi, d'un four ou du lit déclarés. |
| P2 | **Capacité du catalogue** `place_block {target, item}` (protocole v1, ajout seulement), offerte à la manageuse, à l'agent local et au mode assisté par le même `Engine.propose`. `target` : case où le bloc doit apparaître ; `item` : identifiant de l'objet tenu, qui doit être celui du bloc posé (`minecraft:stone` → `minecraft:stone`). Sont refusés (`item_block_mismatch`) les objets dont le bloc posé a un autre identifiant (graines, redstone, ficelle, seaux, œufs, bateaux, panneaux…) et les objets vanilla de familles non pleines, interactives ou doubles (dalles, escaliers, torches, portes, lits, grandes plantes) ; un objet de mod déclaré dans `blocks` est admis, son identifiant étant prouvé par la lecture (P8). L'appui est choisi par le moteur (P4), pas par l'appelant. |
| P3 | **Préconditions** (refus motivé, aucune entrée) : vue de jeu prouvée par une lecture complète récente (aucun menu) ; `reducedDebugInfo` absent ; cible autorisée (P1) et dans la zone ; **objet tenu** = `item`, quantité ≥ 1 lue (P7) ; le joueur n'occupe pas la case cible (boîte du joueur 0,6 × 1,8 contre la case) ; un **appui** admissible existe (P4) ; **portée** : distance de l'œil au point visé ≤ `reach` (4,5, à qualifier) ; **gravité** : un bloc qui tombe (sable, gravier, poudre de béton, enclume…) n'est posé que sur la face du dessus de son appui (`gravity_unsupported` sinon) ; case cible connue comme fluide sur la carte : refus (`fluid_target`). |
| P4 | **Appui et face.** Candidats : les six voisins de la cible, du dessous (face `up`) aux côtés (du plus proche de l'œil au plus loin) puis au-dessus (face `down`) ; un voisin connu vide sur la carte est écarté, ainsi qu'un voisin dont la face tournée vers la cible regarde à l'opposé de l'œil (le rayon traverserait l'appui avant d'atteindre cette face). L'appui doit être un bloc **plein et non interactif** : vanilla `minecraft:*` hors des familles non pleines (dalles, escaliers, barrières, murs, vitres, portes, trappes, tapis, neige, torches, plantes, rails, panneaux…) et interactives (coffres, tonneaux, établi, fours, lit, boutons, leviers, enclumes, tables de toute sorte, boîtes de Shulker…), plus `supports` de la session. Un bloc de mod non listé est refusé (`support_unsupported`). Jamais d'appui interactif : l'accroupissement qui permettrait d'y poser est **écarté** de ce lot (option prudente, question QP2). |
| P5 | **Visée et preuve de la face.** Le moteur vise le centre de la face d'appui (`aim_inset` = 0 : c'est là que la marge aux arêtes est maximale) ; tolérance `aim_tolerance` 0,5°, au plus deux corrections. Après la rotation, une lecture distincte doit donner : bloc visé = appui, identifiant admis, et une **face calculée** par le rayon (œil = position F3 + 1,62, angles F3) égale à la face voulue, le point d'entrée à au moins `face_margin` (0,1 bloc, à qualifier) de toute arête. Comme le rayon traverse la case cible juste avant d'atteindre la face, **« bloc visé = appui » prouve que la case cible ne contient aucun bloc visable** (air ou fluide). Un autre bloc visé : la case cible (`target_occupied`), autre chose (`support_obstructed`, candidat suivant). Une face ambiguë ou différente, ou un tangage hors butée : `face_ambiguous`, candidat suivant. Cible occupée, portée réelle dépassée et position changée sont des refus définitifs (aucun autre candidat). |
| P6 | **Exécution** : **une** impulsion de `key.use` (raccourci effectif d'`options.txt`, jamais le bouton gauche), garde de fenêtre et de focus, F8 et fichier d'arrêt, relâchement garanti, jamais avec un menu ouvert ; la lecture utilisée pour décider a au plus `MAX_AGE` et suit la rotation. Jamais de seconde pose dans la même action ni avant une relecture. |
| P7 | **Objet tenu** : interface locale `Held(item, count, slot)` rendue par un fournisseur injecté (`held_item(observation)` du backend ; `None` = inconnu ⇒ refus `held_unknown`). Branché sur la barre rapide ([monde-barre-rapide.md](monde-barre-rapide.md)) : `block_place.held_from_hotbar` lit la main principale de `ScreenRead.hotbar` (case choisie, objet, quantité) de la lecture dont le numéro est le `tick` de l'observation ; l'objet tenu d'une observation plus ancienne est repris de ce qui a été lu pour elle. L'objet doit déjà être en main : `place_block` ne change pas de case (`select_hotbar`, interne, le fait ; `hold_item` n'est pas encore livré). En vue de jeu, le fond translucide rend beaucoup d'icônes non identifiées : la pose est alors refusée (`held_unknown`), à qualifier en jeu. |
| P8 | **Preuve** par des lectures distinctes après `settle` (0,15 s, à qualifier ; plus long sur serveur), au plus `proof_reads` : **posé** si le bloc visé est la case cible avec l'identifiant attendu (le nouveau bloc se trouve sur le rayon, devant la face visée : aucune rotation n'est nécessaire) **et** la quantité tenue a diminué de 1 (case vide si elle valait 1). **Absent** si l'appui est toujours visé avec le même identifiant et la quantité inchangée (refus du jeu : entité dans la case, protection de zone, protection du point d'apparition). Tout le reste est **incertain** (bloc posé sans baisse de quantité, autre bloc visé, lecture illisible, position changée). |
| P9 | **Réconciliation** : effet absent ou incertain ⇒ l'action reste en attente (`effect_unverified`), aucune nouvelle pose ; `reconcile` relit sans entrée et confirme si le bloc est apparu entre-temps (latence) ; sinon l'attente demeure (abandon par `mc.py abandon`, réservé au joueur). Libérer une attente dont l'absence est prouvée est une question au joueur (QP3). |
| P10 | **Limites documentées** : orientation non choisie (bûches, escaliers, fours… prennent l'orientation du jeu, déduite du regard et de la face ; non vérifiée car F3 n'en affiche les propriétés qu'en dessous de l'identifiant, non lues) ; fluide non détecté sauf par la carte (QD7) : une pose dans l'eau ou la lave la remplace ; entités invisibles (effet absent) ; mode créatif (quantité inchangée ⇒ incertain) ; blocs doubles (portes, lits, grandes plantes) refusés par `item_block_mismatch` ou par la liste des non pleins. |

## Interfaces

- `src/minecraftia/block_place.py` (pur, sans `runtime/`) :
  - `PlacePermission`, `parse_placing(data, zone)` (refus `Uncertain`), `load_placing(path)`, `permission.allows(target, block)` ;
  - géométrie : `FACES`, `neighbor(block, face)`, `face_toward(support, target)`, `face_aim_point(support, face, inset)`, `ray_entry(eye, yaw, pitch, block)` → `(face, point, edge_distance)` ;
  - `Held`, `support_admissible(block_id, permission)`, `is_gravity_block(id)`, `support_candidates(target, eye, terrain=None)` ;
  - `check_place(...)` → `PlaceRefused(code, message)` (sous-classe d'`InputRefused`, rien d'émis) ;
  - `place_block(request, before, *, observe, track, look_to, press_use, held, terrain, settings, journal)` : choix de l'appui, visée, contrôles, une impulsion, preuve ; rend `PlaceResult` (`placed`, `support`, `face`, `attempts`, `reads`) ou lève `PlaceRefused` / `Uncertain` (`PlaceUncertain.code` : `place_absent`, `place_unproven`).
- `Engine` : `RULES["place_block"]`, `ACTION_EVIDENCE`, `permits` (permission du backend), branche de `plan_observed` (vue de jeu, cible dans la zone), `verify_observed` (bloc visé = cible, vue de jeu, position stable) et preuve du backend (`effect_proven`) pour l'identifiant et la quantité.
- `ScreenControl` : `placing` (permission), `held_item`, branches de `validate`/`execute`, qualification `simulation`.

## Codes de refus et d'incertitude

`placing_not_permitted`, `target_not_permitted`, `target_station`, `item_not_permitted`, `item_block_mismatch`, `held_unknown`, `held_mismatch`, `not_in_world`, `reduced_debug_info`, `player_in_target`, `out_of_reach`, `no_support`, `support_unsupported`, `support_obstructed`, `target_occupied`, `face_ambiguous`, `gravity_unsupported`, `fluid_target`, `moved`, `look_<motif>`, `unreadable` (lecture réduite inutilisable avant la pose) ; incertains : `place_absent`, `place_unproven`, `look_unverified` (rotation non prouvée, aucune pose émise).

## Mesures à faire en jeu

Plus tard, sur `main`, vanilla 1.20.6 solo, monde de qualification restauré, avec l'accord du joueur (blocs posables à prévoir dans l'inventaire de la copie de référence) :

1. Hauteur des yeux (1,62) et précision du calcul de face : poser sur chacune des six faces d'un bloc, à 1, 3 et 4,4 blocs ; marge `face_margin`.
2. Portée réelle `reach` (4,5 attendu) et comportement à la limite.
3. Délai d'apparition du bloc dans F3 après l'impulsion (`settle`) ; baisse de quantité lue dans la barre ; sur serveur, latence et bloc refusé (protection).
4. Pose refusée par une entité dans la case (effet absent prouvé).
5. Sable et gravier sur la face du dessus ; pose dans une case d'eau.
6. Orientation obtenue pour une bûche et un escalier (constat seulement).
7. `key.use` réaffecté à une touche clavier.

## Questions au joueur (option prudente retenue en attendant)

- **QP1** : ajouts à valider : clé de configuration `placing`, capacité `place_block {target, item}` au catalogue v1.
- **QP2** : poser contre un bloc interactif en s'accroupissant (touche `key.sneak` effective) ? Retenu : refusé (appuis interactifs écartés).
- **QP3** : une pose dont l'absence est prouvée (bloc non apparu, quantité inchangée) peut-elle libérer l'attente avec un statut additif (`absent`) au lieu de rester `effect_unverified` ? Retenu : l'attente demeure.
- **QP4** : tags de blocs (`#minecraft:planks`) dans `placing.blocks` ? Retenu : identifiants seulement.
