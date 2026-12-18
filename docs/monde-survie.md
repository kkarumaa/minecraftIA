# Survie (santé, faim, air, armure, manger, combat ou fuite) : conception

Chantier « Survie » (exigence E11, lancé le 2026-12-18 à la demande du joueur) : un monde neuf n'est pas en Paisible. Avant de confier à la manageuse « construis une base pour bien commencer », le moteur doit voir la santé et la faim, rendre la main avant le danger, savoir manger et, au minimum, frapper une cible prouvée ou rendre la main. Suivi : [etat.md](pilotage/etat.md). Modèles : [casser](monde-casser.md), [barre rapide](monde-barre-rapide.md).

**Statut : conception et réalisation en simulation (2026-12-18).** Aucune entrée n'a été envoyée à Minecraft pour ce chantier. Les constantes non mesurées sont marquées « à qualifier ». Les essais à jouer sur `main` sont en [fin de document](#procédure-dessai-en-jeu-à-jouer-sur-main).

## Ce qui existe déjà

- Barre d'objets lue en vue de jeu (`screen_reader.read_hud`, `hotbar.read_hotbar`), géométrie vanilla mesurée (`HudStyle` : barre de 182 × 22 px d'interface centrée en bas).
- Gabarits tirés des ressources du client en lecture seule (police, icônes, jauges du four : `screen_gauges.build_gauges`, sprites `textures/gui/sprites/...` de 1.20.6) ; sans ressource, lecture inconnue et comportement antérieur.
- `hold_item {item}` (barre rapide) ; maintien surveillé `ScreenInputs.hold_during` (garde de fenêtre, focus, F8, fichier d'arrêt, échéance, relâchement sur tous les chemins) ; touche « Attaquer » effective résolue depuis `options.txt` (`break_block`).
- Lecture de F3 : colonne droite lue pour « Targeted Block » ; « Targeted Entity » non lu.

## Rendu vanilla 1.20.6 du HUD de survie (source : `Gui.renderPlayerHealth`, à qualifier en jeu)

Repères en px d'interface : `gauche = largeur // 2 - 91`, `droite = largeur // 2 + 91`, `haut = hauteur - 39` ; icônes de 9 × 9, pas de 8.

| Barre | Position | Sprites (`textures/gui/sprites/hud/…`) | Particularités |
| --- | --- | --- | --- |
| Santé | `x = gauche + 8 i`, `y = haut` (rangées supplémentaires au-dessus au-delà de 20 points) | `heart/container`, `heart/full`, `heart/half` ; variantes `*_blinking`, `poisoned_*`, `withered_*`, `frozen_*`, `absorbing_*`, `hardcore_*` | Tremblement de ±1 px quand la santé est ≤ 4 ; un cœur saute de 2 px pendant la régénération ; clignotement après un dégât. |
| Faim | `x = droite - 9 - 8 i`, `y = haut` (de droite à gauche) | `food_empty`, `food_half`, `food_full` ; `*_hunger` (effet Faim) | Tremblement de ±1 px quand la saturation est nulle. Remplacée par la santé de la monture à cheval. |
| Armure | `x = gauche + 8 i`, `y = haut - 10` (au-dessus des cœurs) | `armor_empty`, `armor_half`, `armor_full` | **Absente** quand l'armure vaut 0. |
| Air | `x = droite - 9 - 8 i`, `y = haut - 10` | `air`, `air_bursting` | **Absente** hors de l'eau, air plein. |

Valeurs en **points** comme le jeu : un cœur, une cuisse, une bulle ou un plastron entiers valent 2, une moitié 1.

## Décisions (S1–S10)

| # | Décision |
| --- | --- |
| S1 | **Lecture du HUD par gabarits du jar client**, comme les jauges du four : composites `container + full`, `container + half`, `container` rendus à l'échelle d'interface, comparés sur les seuls texels opaques (le monde visible sous les texels transparents est ignoré). Chaque icône doit être uniforme par bloc d'échelle et correspondre exactement à un seul état (tolérance de couleur faible, à qualifier). Décalages verticaux candidats −2 à +1 px d'interface par icône (tremblement, saut de régénération). Ordre imposé : pleins, au plus une moitié, puis vides (cœurs et armure de gauche à droite, faim et air de droite à gauche). Toute icône non reconnue, ambiguë ou dans le désordre : **barre illisible, jamais un nombre**. Pas d'OCR, aucun binaire ajouté. |
| S2 | **Variantes reconnues sans en déduire plus** : cœurs clignotants, empoisonnés, flétris, gelés et hardcore donnent la même valeur ; l'état (`poisoned`, `withered`, `frozen`, `hardcore`, `blinking`) est publié à part. Cœurs d'absorption (dorés) ou plus d'une rangée de cœurs : santé **illisible** (étape ultérieure). Faim avec l'effet Faim : valeur lue, état `hunger_effect`. |
| S3 | **Absence d'une barre** : l'armure absente vaut 0 et l'air absent vaut « plein » (`20`) **seulement** si les cœurs et la faim sont lus sur la même trame (HUD prouvé visible) et qu'aucun texte de F3 ne recouvre la zone ; sinon inconnu. Faim absente avec un HUD visible : `mounted` (monture), faim inconnue. |
| S4 | **Exposition additive** : `WorldReading.vitals` (interne) ; métadonnée additive `metadata.vitals` de l'observation publique (`health`, `food`, `air`, `armor`, `max_health`, `states`, `captured_at`), présente seulement en vue de jeu quand au moins une barre est lue ; `context.observation.vitals` (dernière lecture et son âge). Sous un menu, le HUD est caché : seule la dernière valeur vue est rendue, avec son âge, jamais une valeur actuelle. Protocole v1 inchangé autrement. |
| S5 | **Garde-fous** : clé facultative `survival` de la configuration, validée par `Config.load` **hors de `Config`** (comme `breaking`) : `min_health` (défaut 12 points, six cœurs), `min_food` (défaut 6, seuil sous lequel le sprint est perdu), `on_damage` (`stop` par défaut). Avant chaque pas d'une sous-mission (but ou étapes déléguées) : santé lue sous le seuil ⇒ fin `blocked`, motif stable **`low_health`** ; faim ⇒ **`low_food`**. Valeurs inconnues : aucun blocage (comportement antérieur), l'inconnu est rendu dans l'évidence (QS2). Paisible : santé et faim constantes, aucun effet. |
| S6 | **Dégât pendant une action** : santé lue avant et après une action en baisse (lectures connues des deux côtés) ⇒ résultat `uncertain`, code `effect_unverified` inchangé, champ additif `damage` (`health_before`, `health_after`) ; l'effet reste **en attente** comme tout effet incertain. `reconcile` prouve l'effet par relecture seule (sans regarder la santé) ; une sous-mission s'arrête avec le motif **`damage_taken`**. Jamais de renvoi. |
| S7 | **Manger** : capacité interne `eat {item}` (comme `hold_item`, hors catalogue public tant qu'elle n'est pas qualifiée) : vue de jeu prouvée ; `hold_item` d'abord si l'aliment n'est pas tenu ; faim lue et < 20 (sinon refus `not_hungry`, aucune entrée) ; aliment dans une liste prudente (`foods`, aliments vanilla sûrs ; viande crue de zombie, œil d'araignée, poisson-globe exclus) ; maintien de `key.use` par `hold_during` borné à `eat_seconds` (1,6 s du jeu + marge, 2,4 s, à qualifier), relâché sur perte de vue de jeu, focus, F8. **Preuve** par une lecture complète distincte : faim lue en hausse **et** quantité tenue diminuée de un (ou case vide si c'était le dernier). Les deux ⇒ `confirmed` ; une seule ou aucune lisible ⇒ `uncertain` (attente) ; les deux inchangées prouvées ⇒ `failed` effet absent. |
| S8 | **Combat minimal** : F3 « Targeted Entity » lu (identifiant d'entité) quand il est affiché ; absent avec `reducedDebugInfo` ⇒ aucune attaque possible. Clé facultative **`fighting`** (défaut : absente, `attack_entity` non offert, refus `fighting_not_permitted`), avec `entities` (liste obligatoire d'identifiants autorisés) et `deny` prioritaire ; `minecraft:player`, villageois, golems, animaux domestiques **jamais** attaquables. Capacité interne `attack_entity {entity}` : vue de jeu prouvée, entité visée lue égale à `entity`, **un seul clic** de `key.attack` (appui court borné, relâché sur tous les chemins), puis lecture distincte : `gone` (plus visée : tuée ou déplacée), `still_targeted`, `uncertain`. Ni les dégâts infligés ni la mort ne sont prouvables à l'écran : le résultat le dit, rien n'est en attente (un second clic n'est pas un doublon dangereux, mais c'est l'appelant qui décide, jamais une relance automatique). |
| S9 | **Fuite** : pas de fuite automatique dans ce chantier (la direction du danger n'est pas observable sans la visée). La règle est **rendre la main** : motifs `low_health`, `damage_taken`, `hostile_targeted` (entité visée hors liste `fighting` mais dans la liste des hostiles connue). Fuir vers l'origine ou le lit relève du chantier « déplacement » (QS4). |
| S10 | **Serveur et `reducedDebugInfo`** : le HUD reste lisible ; « Targeted Entity » absent ⇒ `attack_entity` retiré avec le motif. Autres joueurs jamais ciblés. |

## Interfaces

- `src/minecraftia/screen_vitals.py` (pur) : `VitalsSprites` (`build_vitals(read, decode)`), `VitalsReading` (`health`, `food`, `air`, `armor` : `Field` en points ; `max_health` ; `states`), `read_vitals(frame, scale, *, captured_at, sprites, ink=())`, `vitals_dict(reading)`.
- `src/minecraftia/survival.py` (pur) : `SurvivalLimits` (`parse_survival`), `vitals_block(vitals, limits)` ⇒ motif ou `None`, `damage_between(before, after)`, `FightPermissions` (`parse_fighting`), `check_attack(...)`, `prove_eat(...)`, `prove_attack(...)`.
- `screen_f3` : champ additif `target_entity` de `F3Reading`.
- `runtime/screen_control.py` : `eat` et `attack_entity` internes ; `runtime/screen_observer.py` : chargement des sprites.
- `Engine` : contrôle du dégât au confirmé (S6) ; sous-missions (`goals`, étapes déléguées) : garde S5.

## Procédure d'essai en jeu (à jouer sur `main`)

Le monde de qualification `MinecraftIA-Qualification` est en **Paisible** : la faim ne baisse pas, aucun monstre n'apparaît et la santé remonte seule. Il faut donc, avec l'accord du joueur (QS1) : une **copie de référence en difficulté Facile** (`MinecraftIA-Qualification-Survie`, même graine, restaurée avant chaque essai), ou le passage temporaire du monde de qualification en Facile par commande d'opérateur puis restauration.

1. **Lecture** (vanilla 1.20.6, solo, échelles 4, 3 et 2) : `mc.py observe` en vue de jeu avec santé et faim pleines, puis après une chute de 4 à 5 blocs (santé baissée), avec une armure partielle, sous l'eau (bulles qui diminuent), avec l'effet Faim et Poison (`/effect`, opérateur). Relever `metadata.vitals` et comparer à l'écran ; F3 ouvert et fermé.
2. **Garde-fous** : santé sous `min_health` ⇒ un but s'arrête `low_health` avant tout pas ; un dégât pendant un tronçon de marche ⇒ `uncertain` avec `damage`, puis `reconcile`.
3. **Manger** : faim à 14 environ (sprint, saut), un pain en barre puis dans l'inventaire : `eat`, faim lue en hausse, pain décompté ; faim pleine ⇒ `not_hungry` sans entrée.
4. **Combat** (Facile, de jour, zombie invoqué par l'opérateur dans un enclos, `fighting.entities = ["minecraft:zombie"]`) : `attack_entity` sur le zombie visé ; refus sans entrée sur un cochon hors liste, sur un joueur, avec `reducedDebugInfo`.
5. Mesurer : tolérances et décalages des icônes, `eat_seconds`, délai de stabilisation après un clic, ce qu'affiche F3 « Targeted Entity » (portée, texte exact).

## Questions au joueur

- **QS1** — Monde d'essai : créer `MinecraftIA-Qualification-Survie` (Facile, même graine, copie de référence) ou passer temporairement le monde de qualification en Facile ? **Recommandation** : un monde à part, restauré comme l'autre.
- **QS2** — Santé ou faim **illisibles** : continuer (comportement actuel, recommandé tant que la lecture n'est pas qualifiée) ou bloquer les sous-missions (`vitals_unknown`) une fois la lecture qualifiée ? **Recommandation** : bloquer seulement hors Paisible, après qualification.
- **QS3** — Seuils par défaut `min_health` 12 et `min_food` 6 : à confirmer.
- **QS4** — Fuite : rendre la main suffit-il pour l'instant, ou faut-il une fuite vers l'origine ou le lit (chantier déplacement) ? **Recommandation** : rendre la main.
- **QS5** — Ajouts additifs : clés `survival` et `fighting`, métadonnée `vitals`, `context.observation.vitals`, champ `damage`, capacités internes `eat` et `attack_entity` (au catalogue v1 après qualification). **Recommandation** : les valider.
- **QS6** — Combat au-delà du clic unique (enchaîner jusqu'à `gone`, viser une entité qui bouge, choisir l'arme) : étape ultérieure ?
