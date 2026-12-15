# Fabrication et cuisson (E8) : conception validée

Décisions prises avec le joueur le 2026-12-15, avant toute implémentation. Spécification de la mission : [collecte de la ferme à fer](../tasks/collect_iron_farm_materials.md). Capacités attendues : [control-windows.md](control-windows.md#capacités-de-collecte). Suivi : [etat.md](pilotage/etat.md).

## Existant au 2026-12-15

- L4 reconnaît l’établi, le four et la flèche de progression du four, en simulation seulement.
- Le circuit de clics vérifiés de `transfer_exact` est qualifié en jeu (piles entières).
- Le jar du client 1.20.6 contient 1 175 recettes et 147 tags d’objets ; aucune recette n’est lue aujourd’hui.

## Décisions

| # | Décision |
| --- | --- |
| D1 | **Recettes lues dans les jars** du client et des mods, en lecture seule, une fois par session. Sur un serveur, les recettes peuvent différer : avant de prendre un produit, le moteur lit la case résultat et refuse sans clic si l’objet n’est pas celui prévu. |
| D2 | **Fabrication rapide.** Pour N fabrications, le moteur remplit chaque case de la recette avec exactement N objets, puis prend le résultat par Maj + clic : la consommation est bornée par ce qu’il a posé. Entre deux clics, une garde légère (menu toujours ouvert, fenêtre au premier plan) ; lecture complète avant et après le lot, qui prouve consommation et produits. Une fabrication est une seule action bornée faite de plusieurs clics, dans une interface de fabrication confirmée (assouplissement de l’invariant 3 d’AGENTS.md limité à ce cas, accepté par le joueur). Objectif : au plus 1 s pour une fabrication, quasi instantané à partir de la deuxième d’une série. |
| D2 bis | **Prise partielle d’une pile** : saisir la pile, poser un objet par clic droit autant de fois que nécessaire, reposer le reste ; compte vérifié à la fin, réconciliation si un clic a été perdu. |
| D3 | **L’agent local reçoit des sous-missions d’objectif** (« prépare 5 entonnoirs dans mon inventaire », « cuis le fer brut du coffre A »). Il enchaîne lui-même les capacités, s’adapte à ce qu’il observe (coffre vide, autre essence de bois permise par la recette, refus) et rend un compte rendu (réussi, ou bloqué avec le motif et ce qui manque). Le code fournit **à l’agent local seulement** des outils de calcul sans entrée : nomenclature (descendue seulement pour ce qui manque), combustible (un charbon cuit 8 objets), durée de cuisson, place libre. La manageuse ne les voit pas. La taille des sous-missions suit `recommended_granularity` ; l’agent décide aux moments de choix, jamais à chaque clic. |
| D4 | **Clés de configuration facultatives `crafting_tables` et `furnaces`**, sur le modèle de `chests` (ajout au format). L’ouverture vérifie le bloc visé en F3 (`crafting_table`, `furnace`) à ces coordonnées. |
| D5 | **Sous-missions asynchrones.** `delegate` répond tout de suite (`in_progress`, délai annoncé par l’agent) ; l’agent poursuit dans le serveur MCP, attend sans entrée, relit le four, récupère à l’échéance. Pendant ce temps, seules les lectures sont acceptées ; premier plan, F8 et fichier d’arrêt restent surveillés. Le combustible est calculé et chargé à l’avance ; un écart (four vidé ou modifié de l’extérieur) est signalé, jamais récupéré à l’aveugle. L’agent anticipe la nuit et peut lancer lui-même l’action de dormir (dépend d’E8.4). Changement d’architecture accepté par le joueur. |
| D6 | **Monde de qualification inchangé** : l’opérateur pose l’établi et le four par commande avant chaque essai ; monde restauré avant et après. |

## Lots

| Lot | Contenu |
| --- | --- |
| E8.0 | Mesure en jeu de l’intervalle minimal fiable entre deux clics, sans autre modification. Conditionne D2 et D2 bis. |
| E8.1 | Lecture des recettes et des tags, outils de calcul, lecture de l’établi et du four qualifiée en jeu. |
| E8.2 | Prise partielle et fabrication rapide. |
| E8.3 | Cuisson au four : flèche et flamme lues par masque, démarrage, suivi et récupération de la session d'opérateur (simulation seulement, [section E8.3](#e83--cuisson-au-four-livré-en-simulation-seulement)). L'asynchronisme `delegate`/MCP reste à E8.5. |
| E8.4 | Lecture de l’heure (ciel et compteur depuis le réveil, dette L9) et action de dormir. |
| E8.5 | Mission complète pilotée par la manageuse, sous-missions confiées à l’agent local. |

Ensuite : Forge 1.20.1 (recettes de mods), puis serveur.

## E8.1 : recettes, outils de calcul, lecture de l'établi et du four (livré en simulation)

Aucune action en jeu nouvelle, aucune opération du protocole, aucun outil MCP : tout est Python interne, appelé plus tard par l'agent local (E8.2 et suivants). Niveau de preuve : simulation, plus lecture seule des vrais jars pour les mesures ci-dessous.

### Ce qui est livré

| Élément | Où | Contenu |
| --- | --- | --- |
| Modèle et analyse des recettes (D1) | `src/minecraftia/recipes.py` | `RecipeBook` (`add_member`, `resolve_tag`, `alternatives`, `recipes_for`, `smelting_for`, `smelting_of`, `summary`), `Recipe`, `Ingredient`, `parse_recipe`, `parse_tag`, `classify_member`. Types `minecraft:crafting_shaped`, `crafting_shapeless`, `smelting` (`cookingtime`, 200 ticks par défaut). Tags imbriqués (`#espace:tag`), cycles et profondeur bornés, `replace`, valeurs `{"id", "required"}`. Dossiers `recipes/` et `tags/items/` (1.20.x) ; `recipe/` et `tags/item/` (1.21) reconnus sans être qualifiés. Résultat `{"id","count"}` (1.20.6), `{"item","count"}` (1.20.1) ou texte (cuisson 1.20.1) ; ingrédient objet, tag, liste d'alternatives ou texte (1.21). |
| Lecture des jars | `runtime/recipe_files.py` | `read_recipe_files(client_jar, instance_dir)`, `cached(instance_dir, version, client_jar=...)`, `clear_cache`. Réutilise `client_files` (`detect_client_jar`, `locate_mods_dir`, bornes `MAX_RESOURCE_ENTRIES`, `MAX_MOD_JARS`). Jar du client d'abord, puis jars de mods par nom ; à identifiant égal, la première recette l'emporte. Bornes : 256 Mio décompressés au total, 1 Mio par document. Lecture seule, un jar illisible est signalé (nom de fichier seulement) et ignoré. Mémoire de session : relu seulement si un jar change (taille ou date). |
| Nomenclature, combustible, durée, place libre (D3) | `src/minecraftia/crafting_plan.py` | `bill_of_materials`, `fuel_needed`, `fuel_options`, `fuel_burn_ticks`, `FUEL_TICKS`, `cook_duration`, `split_over_furnaces`, `slots_needed`, `room_for`. Non exposés à la manageuse. |
| Configuration (D4) | `src/minecraftia/state.py` | Clés facultatives `crafting_tables` et `furnaces` de `Config`, mêmes validations que `chests`, plus l'absence de collision avec `chests`, `bed` et entre elles. |
| Rôles des cases et lecture | `src/minecraftia/menu_roles.py` | Constantes `CRAFTING_RESULT` (0), `CRAFTING_GRID` (1 à 9, rangées), `FURNACE_INPUT` (0), `FURNACE_FUEL` (1), `FURNACE_OUTPUT` (2), table `ROLES`, `slot_indices`, `role_of`, `read_crafting`, `read_furnace` (`SlotState` : vide, pile ou inconnu). `read_interface` n'a pas été modifié : il exposait déjà toutes les cases et la progression de la flèche. |

### Règles de la nomenclature

1. Le stock fourni par l'appelant (inventaire et contenus connus des coffres, réunis par lui) est consommé d'abord, puis le surplus des fabrications déjà prévues ; on ne descend que pour ce qui manque.
2. Recette retenue pour ce qui manque : celle qui laisse le moins d'objets bruts, puis le moins de fabrications, puis l'identifiant le plus petit.
3. Case à tag : variantes du stock d'abord (la mieux approvisionnée, puis l'identifiant) ; pour le reste, la variante la moins chère de la même façon, puis l'ordre de `prefer`, puis l'identifiant. Sans stock ni `prefer`, le choix est donc l'identifiant le plus petit (par exemple `acacia` en 1.20.6) : l'agent local passe `prefer` pour imposer une essence.
4. Cycle (lingots et blocs, pépites) : la recette qui reviendrait sur un objet déjà en cours est écartée ; si toutes le sont, l'objet est brut et figure dans `cycles`. `smeltable` indique alors les recettes de cuisson qui le produisent.
5. Fabrication entière : une quantité produite arrondie au-dessus, l'excédent est rendu (`surplus`) et réutilisé.
6. Exploration bornée (`MAX_PLAN_NODES`, `MAX_PLAN_DEPTH`) ; au-delà, `PlanTooLarge` : découper la sous-mission.

### Limites et hypothèses

- Les recettes planifient ; la case résultat lue à l'écran reste la preuve (D1). Un serveur peut avoir d'autres recettes.
- Ignorés et comptés par motif (`RecipeBook.skipped`, jamais devinés) : autres types (dont `blasting`, `smoking`, `campfire_cooking`, `stonecutting`, `smithing_*`, recettes spéciales `crafting_special_*`, types de mods), `conditions` (Forge, non évaluables : une recette conditionnelle peut donc manquer), ingrédient à type personnalisé (`forge:nbt`…), résultat à composants, document invalide, grille plus grande que 3 x 3, identifiant en double. Les jars imbriqués (`jarjar`), les datapacks du monde et les remplacements de recettes par `replace` d'un datapack ne sont pas lus.
- Les restes de fabrication (seau, bouteille…) ne sont pas modélisés.
- `FUEL_TICKS` est une table écrite à la main (charbon et charbon de bois 1 600 ticks, soit 8 objets ; bloc de charbon 80 ; seau de lave 100 ; planches, bûches, bois et leurs variantes écorcées 300 ticks, soit 1,5 objet ; bambou). Les bois du Nether ne brûlent pas et ne figurent pas. **À qualifier en jeu**, comme `stack_sizes.py` ; les autres combustibles (bâton, blaze rod…) ne sont pas couverts. Un four chargé du fuel pour N objets ne tient pas compte du reste de combustion qu'il a déjà.
- `cook_duration` est théorique (N x temps de la recette, par four) ; E8.3 mesurera l'écart réel.
- `slots_needed` n'utilise que les tailles de pile **qualifiées** (`stack_sizes.stack_limit`) ; une taille inconnue ou non qualifiée refuse prudemment (`StackSizeUnknown`, `RoomCheck.fits` faux).
- L'ajout de `crafting_tables` et `furnaces` à `Config` rend les reçus préparés avant la mise à jour incomparables avec ceux d'après (`asdict(config)` gagne deux champs), comme pour `require_day`.

### Mesures sur de vrais jars (lecture seule, 2026-12-15)

Commande ponctuelle (hors dépôt) appelant `read_recipe_files`. 1.20.6 vanilla : 0,09 s, 1 jar, 0,39 Mo lus. Voir le compte rendu de la délégation pour le détail des recettes retenues et ignorées ; en résumé 893 recettes retenues (591 façonnées, 232 sans forme, 70 de cuisson), 282 ignorées (201 `stonecutting`, 24 `blasting`, 9 `smoking`, 9 `campfire_cooking`, 25 `smithing_*`, 14 `crafting_special_*` et `crafting_decorated_pot`), 147 tags. Pack Forge 1.20.1 (327 jars de mods) : environ 1,6 s à chaud (7,6 s à froid, cache disque vide), 12 079 recettes retenues, 17 954 ignorées (types de mods en majorité, 837 `conditions`, 334 `ingredient_type`, 43 `result_data`, 8 `invalid`), 2 388 tags.

### Reste à qualifier en jeu

- Lecture de l'établi et du four sur de vrais écrans (échelles, packs, 1.20.1 Forge) : jusqu'ici, captures synthétiques seulement.
- Table de combustibles et durées de cuisson réelles (E8.3).
- Recettes d'un serveur et recettes de mods dans le monde moddé (E8.2 et suivants, puis Forge 1.20.1).
- Branchement de `crafting_tables` et `furnaces` : vérification du bloc visé en F3 à l'ouverture (E8.2).

## E8.2 : prise partielle et fabrication rapide (livré en simulation seulement)

Deux actions, exposées **uniquement** comme commandes de la session opérateur (`split` et `craft`, voir le [README](../README.md#session-dopérateur-par-écran-screen-session)) et comme fonctions Python pour l'agent local (`ScreenControl.split_slots`, `ScreenControl.craft_items`, `ScreenControl.reconcile_batch`). Aucune capacité du catalogue de la manageuse, aucun changement du protocole JSON/MCP, de `delegate`, de la mémoire ni de la configuration. Niveau de preuve : **simulation** (menu synthétique lu par le vrai lecteur, bureau et jeu simulés) ; rien n'a été qualifié dans Minecraft.

### Ce qui est livré

| Élément | Où | Contenu |
| --- | --- | --- |
| Logique pure | `src/minecraftia/crafting_actions.py` | `plan_split` (D2 bis), `plan_craft` (D2), `resolve_assignment` (objet retenu par ingrédient, tags résolus par le livre), `verify_split`, `verify_fill`, `verify_done`, `crafted_count`, `plan_visit`, `visits`, `apply_clicks` (modèle des règles de pose, qui contrôle chaque plan avant émission), `menu_view`, `BatchResult`. |
| Exécution | `runtime/screen_batch.py` | `run_split`, `run_craft`, `craft` (lots enchaînés), `reconcile_batch`. Branchés sur `ScreenControl` par `split_slots`, `craft_items`, `reconcile_batch`, `batch_pending`, `last_batch`. |
| Rôles des cases | `src/minecraftia/menu_roles.py` | Ajout (additif) de l'inventaire du joueur : `INVENTORY_GRID` (cases 1 à 4, grille 2 x 2), `ROLES[Interface.INVENTORY]`, `SLOT_COUNTS[Interface.INVENTORY]`. |
| Session opérateur | `runtime/screen_control.py`, `scripts/mc.py` | Commandes `split <source> <quantité> <case>…` et `craft <objet> <n>`, paramètre `recipes` de `screen_session` (livre de recettes lu à la première commande `craft`, par `session_recipe_book` : jars du client, lecture seule), `status` rapporte `batch_pending`. `reconcile` et `resume` couvrent aussi le lot en attente. |

### Prise partielle (D2 bis)

`split <source> <K> <destination>…` déplace exactement **K objets par case de destination** (une liste de cases répartit le même nombre dans chacune ; le total ne dépasse pas la pile). Séquence : clic gauche sur la source, K clics droits par case, clic gauche pour reposer le reste dans la source (inutile quand la pile est épuisée : le dernier dépôt est un clic gauche). Pile entière vers une case : saisie et pose. Destination vide, ou même objet avec place prouvée (taille qualifiée de `stack_sizes`, sinon la plus grande pile vue à l'écran : jamais une valeur devinée). Rôles permis : conteneur du coffre, grille, entrée et combustible du four, main secondaire, inventaire et barre du joueur. Refusés : case résultat, sortie du four, armure.

### Fabrication rapide (D2)

`craft <objet> <n>` (ou `craft_items(recette, n)`, `recette` pouvant être une liste de candidates : la première réalisable est retenue) :

1. lecture complète curseur garé ; refus sans clic si l'interface n'est pas confirmée (établi, ou inventaire du joueur pour la grille 2 x 2), curseur non vide, grille ou résultat non vides ou illisibles, ingrédients insuffisants (`ingredients_insufficient`) ou peut-être cachés par des piles non identifiées (`ingredient_unidentified`), recette trop grande pour la grille (`recipe_too_large`), `n` au-dessus de la pile d'un ingrédient (`batch_too_large`, avec la borne), place insuffisante pour les produits (`room_insufficient`) ;
2. remplissage : chaque case reçoit exactement `n` objets par prises partielles, une prise partielle répartie sur toutes les cases d'un même objet (entonnoir : 5 lingots d'un seul clic de saisie) ; une case peut être complétée par plusieurs piles ;
3. **lecture complète** : grille, stock et case résultat doivent être ceux prévus, la case résultat portant l'objet **et** la quantité de la recette (D1). Résultat autre, vide ou illisible : refus **avant la prise**, grille vidée par Maj + clic, inventaire d'avant relu (`restored`, motif `result_unexpected` ou `result_unreadable`) ;
4. prise par Maj + clic gauche sur la case résultat, au plus `n` clics ; après chaque clic, lecture complète : arrêt dès que la grille est vide ;
5. preuve : grille et résultat vides, curseur vide, cases étrangères inchangées, consommation exacte (`n` x ingrédients) et produits exacts (`n` x quantité du résultat) sur les cases du joueur (les produits peuvent atterrir dans n'importe quelle case).

`n` au-dessus de la pile d'un ingrédient : `craft` enchaîne des lots de la taille de la borne, chacun lu et prouvé ; il s'arrête au premier lot qui n'est pas `done`.

### Garde, preuve et échecs

- **Garde sans capture entre les visites** (assouplissement de l'invariant 3 d'AGENTS.md accepté par le joueur le 2026-12-15 pour D2, étendu à la prise partielle ; corrige l'essai 10.69 où chaque visite coûtait 125 à 250 ms de capture et de confirmation). La confirmation d'écran (capture, même fenêtre, même interface, même géométrie : `read_confirmation`) n'a lieu qu'**avant la première et avant la dernière visite** d'un remplissage, et avant la prise (Maj + clic, visite seule) ; elle est aussi imposée dès que `BATCH_MAX_BLIND` (0,6 s) s'est écoulée depuis la précédente. **Entre deux**, `ScreenInputs.run(..., capture=False)` ne prend aucune trame : seule la garde de l'exécuteur joue, avant **chaque étape** (arrêt d'urgence F8, fenêtre cible la même, au premier plan et non réduite, rectangle client inchangé, délai du plan) ; tout est relâché après un échec. Elle compense par une lecture complète avant et après chaque lot (et, pour une fabrication, avant la prise). **Risque résiduel** : un menu qui se fermerait au milieu d'un lot n'est vu qu'à la confirmation suivante (au plus la durée de `BATCH_MAX_BLIND` plus une visite) ; les clics émis entre-temps iraient dans le monde. La dernière visite de chaque rejeu gare le pointeur dans son **dernier déplacement** (après le relâchement des boutons et de Maj), sans plan de stationnement ni capture de plus : la lecture suivante est faite curseur garé.
- Aucune entrée n'est jamais renvoyée. Un lot dont la preuve manque reste en attente (`batch_pending`) : seul `reconcile` (lecture, un déplacement du pointeur au plus) ou `resume` le lève.
- Clic perdu ou mal placé : la lecture le détecte. Nettoyage **borné** seulement après un échec prouvé : pile portée reposée (dans la source, sinon la première case libre du joueur), puis Maj + clic sur chaque case de grille non vide ; relecture. Résultats : `restored` (état d'avant prouvé de nouveau), `done` (`done_after_cleanup` : l'état attendu est prouvé après la repose), `partial` (fabrication plus courte que demandée, cohérente et grille vidée : `data.crafted`), `absent` (état d'avant relu deux fois : rien n'a eu lieu, entretien suspendu), `suspended` (état autre : l'opérateur tranche), `unresolved` (preuve non concluante : `reconcile`).
- Arrêt d'urgence (F8) ou perte de focus au milieu d'un lot : tout est relâché, l'exception de la session est rapportée comme pour `transfer` (`InputStopped` ou `InputAborted`, `emitted`, `released`), **aucun nettoyage n'est tenté** (les entrées ne sont plus sûres) et le lot reste en attente ; `reconcile` relit sans cliquer et rapporte l'état (`grid_filled`, `cursor_not_empty`, `other_state`, ou `done` si l'effet a eu lieu avant l'interruption).

### Rythme (10.66 ; attentes des lots ramenées au plan en simulation, à requalifier en jeu)

Constantes de `crafting_actions` : `BATCH_MOVE_SETTLE` = 10 ms de stabilisation après chaque déplacement du pointeur, `BATCH_CLICK_GAP` = 5 ms entre deux clics sur une même case, `BATCH_HOLD` = **10 ms** d'appui (constante propre aux lots, **à requalifier en jeu** : 10.66 a mesuré des appuis fiables jusqu'à 0,5 ms sur une même case, mais pas encore de 10 ms après un déplacement ; `MIN_HOLD` global reste à 20 ms pour les autres actions), `CLICKS_PER_PLAN` = 8 clics au plus par visite. Mesure faite en solo à 120 images par seconde seulement : à requalifier avec une fréquence d'images plus basse, sur Forge et sur serveur.

**Coût d'une visite (simulation à horloge réelle, après 10.70).** L'essai 10.70 montrait des visites « sans capture » de 95 à 250 ms pour un plan de 30 à 80 ms. La mesure par composant (bureau simulé, vrais `Windows.point` et `Windows.guard` sur un `user32` simulé, vraies attentes) l'explique, et les gardes Win32 n'y sont pour rien (une garde complète coûte quelques microsecondes) :

| Composant d'une visite d'un clic | Avant | Après |
| --- | --- | --- |
| attente fixe après `SetCursorPos` (`time.sleep(0.05)` du contrôleur) | 50,3 ms | 10,0 ms (`BATCH_MOVE_SETTLE`, transmis par l'étape de déplacement) |
| attentes du plan (appui, écarts) | 43,4 ms pour 20 ms prévues | 10,0 ms pour 10 ms prévues |
| gardes (appels `guard`) | 15,7 par visite | 4,0 (une par étape) |
| **total** | **93,9 ms** | **20,3 ms** |

Visite de trois clics : 187,5 ms avant, **50,5 ms** après (plan : 10 + 3 x 10 + 2 x 5 = 50 ms).

Causes et corrections :

- **Attente de stabilisation fixe.** `Windows.point` attendait toujours 50 ms. Elle est paramétrable (`settle`, 50 ms par défaut, inchangé pour `pickup`, `place`, `transfer_exact`, `hover`, `learn` et le stationnement, dont le dernier déplacement d'une visite) ; l'étape `MOVE_TO` d'un plan porte sa propre stabilisation (`InputStep.seconds`) et `plan_visit` y met `BATCH_MOVE_SETTLE`.
- **Horloge à pas de 15,6 ms.** `ScreenInputs` mesurait ses attentes avec `time.monotonic`, dont le pas est de 15,6 ms en Python 3.12 sous Windows : une attente de 10 ou 20 ms se terminait au pas suivant, jusqu'à 15,6 ms trop tard, à chaque appui et à chaque écart. C'est la cause principale du surcoût (43 ms au lieu de 20 ms). Les attentes de 25 ms au plus sont maintenant faites d'un bloc par `minecraftia.precise_wait.PreciseWait` : horloge `perf_counter`, sommeil grossier jusqu'à 2 ms avant l'échéance, puis attente active bornée par cette marge. Sur une minuterie grossière (un sommeil qui dépasse son but), la marge passe à 16 ms, ce qui borne encore l'attente active. Aucune dépendance, aucun `timeBeginPeriod`. Mesure sur ce poste : `time.sleep` (Python 3.12, minuterie haute résolution) dure 5,3 ms pour 5 ms demandées, donc l'arrondi à 15,6 ms du sommeil n'y est pas observé ; la protection reste utile ailleurs (Windows plus ancien, Python plus ancien). Les attentes plus longues (Maj 30 ms, plans de survol) gardent leur garde tous les 10 ms.
- **Gardes redondantes.** Une visite faisait jusqu'à quatre gardes de suite sans entrée entre elles (boucle, début du déplacement, avant `SetCursorPos`, après l'attente) puis encore deux par attente. Une seule garde précède maintenant chaque étape : `Windows.point` ne garde plus avant ni juste avant `SetCursorPos` quand `ScreenInputs` vient de le faire (`guard_before=False`), et la garde de fin de déplacement ou d'attente n'est faite que pour la dernière étape du plan (`guard_after`), l'étape suivante gardant sinon aussitôt. Ce qui est vérifié entre deux entrées ne change pas : arrêt d'urgence F8, fenêtre cible, premier plan, rectangle client, délai du plan. Une attente courte n'est plus gardée en son milieu : F8 ou la perte de focus sont vus au plus 25 ms plus tard, avant la prochaine entrée.

Durée d'entrées d'un lot (somme des visites rejouées par le vrai exécuteur, captures et lectures exclues) :

| Lot | Visites | Avant | Après |
| --- | --- | --- | --- |
| entonnoir n=1 | 11 | 1 187 ms | 383 ms |
| entonnoir n=3 | 11 | 1 751 ms | 564 ms |
| coffre n=2 | 11 | 1 566 ms | 504 ms |
| planches n=2 | 4 | 580 ms | 257 ms |

La visite de prise (Maj + clic, avec stationnement) reste la plus longue (131 ms) : deux attentes de Maj de 30 ms (`modifier_settle`, borne de session non modifiée) et la stabilisation par défaut de 50 ms du stationnement, laissées telles quelles faute de qualification. Ce gain ne ramène pas à lui seul un lot à 1 s : il retire environ 0,8 à 1,2 s du remplissage, mais les confirmations (trois captures de 125 à 250 ms en jeu), les lectures complètes et leurs pauses restent à mesurer dans le jeu.

Mesures en simulation (stock suffisant, une seule passe) : clics émis, visites (plans d'entrées), lectures complètes, **captures de confirmation** (trames prises, hors les deux trames de chaque lecture complète) et durée d'entrées (somme des attentes des plans, hors captures, gardes et lectures, que seul le jeu mesure). Avant 10.69, chaque visite confirmait l'écran ; la durée d'entrées ne change pas, c'est le coût des captures (125 à 250 ms chacune en jeu) qui disparaît.

| Fabrication | `n` | Clics | Visites | Lectures | Captures de confirmation avant, après | Durée d'entrées |
| --- | --- | --- | --- | --- | --- | --- |
| entonnoir (5 lingots + 1 coffre, établi) | 1 | 11 | 11 | 3 | 13 puis 3 | 0,39 s |
| entonnoir | 3 | 23 | 11 | 3 | 13 puis 3 | 0,69 s |
| coffre (8 planches, établi) | 2 | 19 | 11 | 3 | 13 puis 3 | 0,59 s |
| planches (1 bûche, établi ou grille 2 x 2) | 2 | 5 | 4 | 3 | 6 puis 3 | 0,21 s |
| prise partielle `split 10 5 1` | | 7 | 3 | 2 | 4 puis 2 | |

Les captures de l'« après » sont la première et la dernière visite du remplissage, plus la prise ; les deux plans de stationnement d'avant (un par lecture garée) disparaissent aussi. Les clics comptent le remplissage et la prise (une seule suffit quand le jeu fabrique tout ce que la grille permet). L'objectif de D2 (au plus 1 s pour une fabrication, quasi instantané ensuite) ne se juge qu'en jeu, lectures et captures comprises.

### Curseur, décor du menu, silhouettes (correctifs de 10.69, simulation seulement)

- **Curseur hors du fond** : un pointeur hors du panneau rend `cursor_empty` illisible. La lecture du lot **gare désormais le pointeur** (un déplacement, aucun bouton, au `parking_point` du gabarit : sur le fond uni du panneau, vérifié sur les textures d'inventaire, d'établi, de four et de coffre 1.20.6) quand des cases sont cachées **ou** que le curseur n'est pas prouvé vide alors que le pointeur n'est pas au point de stationnement, puis relit une fois. Si le curseur reste illisible, `cursor_not_empty` et aucun clic. Portée : circuit des lots seulement ; `pickup`, `place`, `transfer_exact`, `hover` et `learn` ne changent pas.
- **Faux « curseur non vide »** : la preuve par masse (pixels hors palette alignés sur la grille d'interface) comptait le décor réel du fond (silhouette noire du joueur, bouton vert du livre de recettes, flèche et flamme, liseré du panneau). Ces zones connues et le liseré sont exclus de la masse (`MenuTemplate.decor`, positions vanilla 1.20.6 à qualifier en jeu) : le résultat est illisible, jamais « non vide » sans objet ; un objet reconnu ou compté sur le décor reste une pile portée.
- **Prise partielle vers une grille de fabrication** : la case résultat (et elle seule) change avec la grille ; `SplitPlan.ignored` l'exclut de `verify_split`, du plan et de la lecture `same_state`, et elle n'est jamais cliquée. Curseur vide et toutes les autres cases exactement comme prévu restent exigés.
- **Silhouettes de l'inventaire** : les cases vides d'armure et de seconde main (`empty_armor_slot_*`, `empty_armor_slot_shield`) sont reconnues vides par comparaison exacte aux textures du client lues depuis les sources de ressources configurées (aucun chemin de version en dur ; absentes, le comportement est celui d'avant, soit 5 cases non lues et un lot suspendu). Seule la case du bon rôle et du bon rang peut être reconnue vide par sa silhouette. Un objet illisible de quantité 1 reste « inconnu » dans le circuit des lots (aucune pile fantôme).

### Limites

- Les restes de fabrication (seau, bouteille…) ne sont pas modélisés : une grille qui garde un reste après la prise se lit `grid_not_empty`, nettoyage puis `partial` ou suspension.
- La recette est posée en haut à gauche ; une recette qui exigerait une autre position ou une symétrie particulière n'est pas gérée. Un ingrédient à tag prend **une seule variante** pour toutes les cases (la plus approvisionnée, sinon `prefer`).
- Places : sans taille de pile qualifiée pour l'objet produit, la place libre est bornée sûrement (une case par objet produit) ; elle refuse donc parfois une fabrication qui tiendrait. La qualification de `stack_sizes.QUALIFIED` pour les objets utiles la lève.
- Seuls l'établi et la grille 2 x 2 de l'inventaire fabriquent ; la taille de la grille 2 x 2 vient du gabarit `inventory` de `screen_layout`. Le four (cuisson), le tailleur de pierre, l'enclume, etc. restent hors périmètre (E8.3).
- Les recettes viennent des jars du client (D1) ; l'écran reste la preuve. `craft` choisit la recette avec le stock lu : plusieurs recettes d'un même objet sont essayées dans l'ordre de leur identifiant.
- Le moteur de décision de l'agent local (lots, choix de recette, essence de bois) n'est pas branché : E8.5.

### Reste à qualifier en jeu

Voir la séquence d'essai proposée dans le compte rendu de la délégation ; en résumé : rythme réel (`BATCH_*`) et durée par fabrication ; garde légère et délai de confirmation avec la lecture de l'établi ; clic droit répété et Maj + clic sur la case résultat dans le vrai client (pose du produit, fabrication multiple d'un seul clic) ; lecture de l'inventaire du joueur (grille 2 x 2) ; nettoyage après un clic perdu (à provoquer par une action extérieure) ; tailles de pile des objets utiles ; Forge 1.20.1 et serveur.

## E8.3 : cuisson au four (livré en simulation seulement)

Niveau de preuve : **simulation** (four simulé suivant l'horloge simulée, captures synthétiques reproduisant les textures 1.20.6 à l'échelle 4) et lecture seule du jar du client pour les textures. Aucune entrée réelle, rien n'a été essayé dans Minecraft.

### Ce qui est livré

- **Flèche et flamme lues par masque de forme** (`src/minecraftia/screen_gauges.py`). Les sprites `container/furnace/burn_progress` (24 x 16) et `lit_progress` (14 x 14) sont lus dans les sources de ressources configurées (`client_jar`, `resource_sources` ; aucun chemin de version en dur) par `build_gauges`, et transmis au lecteur par `CompositeIconReader(gauges=)`. Sans sprite, comportement d'avant : progression illisible. `read_arrow` : les pixels du masque (106 pixels, 22 colonnes) doivent être tous de la couleur vide ou de la couleur pleine, texels uniformes, colonnes pleines contiguës depuis la gauche ; au repos la lecture vaut 0 proprement ; toute autre couleur (infobulle, voile de survol, pile portée) rend la lecture illisible. `read_flame` (lecture additive, `MenuReading.flame`, `FurnaceView.flame`, propriété `burning`) : rangées allumées contiguës depuis le bas du masque (83 pixels), fraction de combustible restant dans le brûlage en cours.
- **Démarrage** : `smelt <objet> <n> [combustible]` (`ScreenControl.smelt_items`, `runtime.screen_furnace.run_smelt`), four ouvert. `<objet>` est d'abord lu comme l'ingrédient (`fer brut`), sinon comme le produit (`iron_ingot`). Le plan (`smelting.plan_smelt`) calcule le combustible (`fuel_needed`, combustible de l'inventaire à perte minimale, `lava_bucket` exclu de l'automatique, combustible imposable) et la durée annoncée (`cook_duration`, 10 s par objet pour 200 ticks). Refus avant tout clic : interface autre que le four, curseur non vide (`cursor_not_empty`), quantité invalide, plus de 64 objets (`batch_too_large` : plusieurs passes ou fours hors périmètre), four illisible, recette inconnue, entrée ou sortie du four d'un autre objet, ingrédient insuffisant ou non identifié, combustible non géré, inconnu, incompatible avec celui du four, insuffisant ou non identifié, case de combustible pleine, place insuffisante (`room_for`, une case libérée par le chargement compte). Le chargement passe par `run_split(..., furnace=True)` (combustible puis entrée) ; l'allumage consomme un combustible et la cuisson déplace des objets d'elle-même : `verify_furnace_split` tolère exactement ces changements et aucun autre. Preuve du départ (`verify_started`) : relecture exacte de l'entrée et du combustible, puis flèche ou flamme non nulle ou sortie en hausse ; sinon `start_unconfirmed` (suspension, tâche mémorisée mais non confirmée). Réponse immédiate `in_progress` / `smelt_started` : ce qui est chargé, la sortie attendue, `duration_seconds`, `deadline_in_seconds`, l'activité lue.
- **Suivi** : `smelt_status` (`ScreenControl.smelt_status`), lecture seule, sans clic ni plan : phases `cooking`, `complete`, `finished`, `late` (`slower`, `fuel_exhausted`), `modified` (`input_other_item`, `output_other_item`, `fuel_other_item`, `furnace_emptied`, `furnace_modified` par conservation `entrée + cuit + déjà pris = quantité`), `unreadable`. Marge `LATE_GRACE` = 2 s après l'échéance.
- **Récupération** : `collect` (`ScreenControl.collect_smelt`, `run_collect`) : un seul Maj + clic borné sur la sortie, seulement si tout est cuit ou l'échéance passée ; refus sans clic sinon (`not_ready`, `nothing_to_collect`, `output_empty`, `room_insufficient`, `cursor_not_empty`, four modifié ou vidé de l'extérieur). Preuve par relecture (`verify_collect` : objet et quantité, conservation `gain + sortie restante = quantité prise + cuit depuis`) : `done` (tâche effacée), `partial` avec l'anomalie (`slower`, `fuel_exhausted` ; tâche conservée), `absent`/`other_state` (suspension, jamais de renvoi). F8 et perte de focus : `reconcile` relit sans cliquer. Jamais de récupération à l'aveugle.
- **Mémoire de la tâche** : `ScreenControl.smelt_job` (`SmeltJob`), en mémoire de la session d'opérateur ; ni SQLite ni protocole. Une cuisson à la fois (`job_active` ; `smelt_forget` l'oublie). Horloge : `control.inputs.clock()`. `status` de la session ajoute `smelting`.
- Pendant l'attente, aucune entrée : seules `smelt_status`, `status`, `observe` lisent.

### Reconnaissance du sommeil réel (essai en jeu du 2026-12-15, corrigé en simulation et par rejeu)

Premier essai réel (1.20.6 vanilla, solo, 2752×1104, échelle 4, F3, nuit, clic droit sur le lit) : le réveil n'était **jamais reconnu**. Quatre causes, corrigées :

1. **Écran du lit illisible de nuit.** `chat_bar` écartait les pixels extérieurs de somme de canaux inférieure à 90 (`ChatStyle.min_brightness`) ; de nuit l'extérieur mesure de 60 à 90 (rapport intérieur/extérieur pourtant constant, ≈ 0,5). Choix : `ChatStyle.night_brightness` = 40 (nouveau champ, valeur par défaut) et `chat_bar(..., dark=True)`, utilisé **uniquement** pour l'écran du lit : bouton unique centré en bas **et** barre mesurée avec ce seuil abaissé. Les autres critères de la barre (rapport, accord de 3 bords sur 4, nombre d'échantillons) sont inchangés ; chat, mort, pause et écrans à boutons ne sont pas touchés (un chat de nuit reste inconnu, comme avant). Le libellé « Leave Bed » n'est pas lu (pas de police ni de langue dans cette lecture ; la structure suffit pour distinguer les écrans).
2. **Trames de fondu et de transition.** Une rafale dont les deux trames diffèrent d'interface remettait la mémoire à zéro. Désormais seules deux transitions sont tolérées : monde → lit (coucher au milieu d'une rafale) et lit → monde pendant un candidat de sommeil (sortie du lit). Les autres rafales mixtes réinitialisent comme avant.
3. **Aube non décidable.** La trame sombre du fondu et l'aube n'ont pas de ciel de jour lisible (avec F3 ouvert, le ciel de jour n'est décidable qu'à moitié des rafales). Le candidat reste donc **en attente** jusqu'à `WAKE_CONFIRM` = 20 s après la sortie du lit ; il est confirmé par un ciel de jour, abandonné par un ciel de nuit, une autre position, un autre contexte ou l'échéance. Le réveil est **ancré à la sortie du lit** (première rafale hors du lit), pas à la confirmation. Preuve « fondu puis aube » : écran du lit ≥ `MIN_BED_TIME` puis ciel de jour ; le fondu lui-même n'est pas mesuré.
4. **Durée minimale.** `MIN_BED_TIME` passe de 4,5 s à 3,0 s (écran du lit observé : 4,2 à 5 s ; vanilla : 100 ticks). Un « Leave Bed » cliqué tôt ne produit pas de réveil : durée insuffisante, puis ciel de nuit ou jamais de jour. Le coucher est accepté depuis une vue de jeu dont le ciel n'est pas « jour » (au crépuscule, `/time set 13000`, le ciel n'est pas décidable ; seul un ciel de jour contredit une nuit) ; le lit visé identifié par F3 et la position à 4,5 bloc restent exigés, puis la position à 2,5 bloc du lit (mesures : au lit ≈ 1 bloc, après le réveil ≈ 1,5 bloc).

Rejeu des 30 captures réelles (test `SleepReplayTests`, facultatif, sauté si `captures/qualification-e6/sommeil/` est absent) : interface lue trame par trame = vue de jeu pour `00.0-avant`, **écran du lit pour 00.5 à 04.7 (10 trames)**, vue de jeu de 05.2 à 13.6 (avant correction : « autre écran » de 00.5 à 04.7). Rafales de deux trames successives aux horodatages des noms de fichiers : **réveil reconnu** dans les deux alignements essayés, ancré à 5,2 s ; le premier compteur dérivé apparaît à la première rafale dont les deux trames montrent un ciel de jour (6,6 s ou 12,7 s selon l'alignement ; compteur 37 ou 150 ticks, cohérent avec 20 TPS). Ce n'est qu'un rejeu hors jeu : position et lit de F3 ont été relevés à la main, le curseur système (visible au lit, masqué en vue de jeu) est supposé.

À qualifier encore en jeu : la trame de fondu peut avoir le curseur visible (interface « inconnue », rafale abandonnée) ; la lecture de la position et du bloc visé dans la vue du lit et après le réveil ; l'effet de ces seuils sur d'autres clients, packs, échelles et sans F3.

### Limites (hors périmètre)

- `delegate` asynchrone et MCP (E8.5), attente non bloquante du serveur MCP, nuit et sommeil (E8.4), plusieurs fours ou plusieurs passes (au-delà de 64 objets), haut fourneau, fumoir, chargement de bouts de recette (seaux de lave exclus du combustible automatique).
- **Alignement vertical de la flèche** : le fond du client place la flèche vide à y = 35 du panneau, le sprite plein se dessine à y = 34 ou 35 selon la source ; `ARROW_OFFSETS = (0, 1)` essaie les deux, une lecture ambiguë est illisible. À qualifier en jeu.
- **Flèche en cours de cuisson (10.72, simulation et trois captures réelles)** : le fond du client porte la flèche vide (gris 139) une rangée plus bas que le sprite plein. Les texels du masque du sprite qui ne sont pas encore remplis montrent donc le gris 139 là où la flèche du fond les couvre, mais le **fond nu** (198) pour la pointe et le haut de la tige. `read_arrow` accepte désormais, en plus du gris vide, la couleur du fond (`panel=`, passée par `screen_menus` depuis `style.slot.panel`) comme texel « vide » ; le sprite plein, le gris et le fond nu restent les seules couleurs admises, tout autre pixel (survol, objet porté, recouvrement) rend toujours la flèche illisible, et l'ordre colonnes pleines puis vides reste exigé. Lues avec le lecteur corrigé, trois captures réelles pleine résolution (échelle 4, vanilla 1.20.6) donnent 16/22 (0,727), 22/22 (1,0) et 6/22 (0,273) colonnes ; elles étaient illisibles (`null`) avant, sauf la pleine. Les tests synthétiques reproduisent ce motif (`gauge_fixtures.draw_gauges`, `bg_dy=1`).
- Le délai annoncé suppose le combustible entièrement brûlé à vitesse vanilla ; un four modifié ou un combustible absent de la table se signale par `late`.
- La lecture de la flamme exige les gabarits d'icônes actifs (sources de ressources).
- Stacks : `raw_iron` n'est pas qualifié dans `stack_sizes` ; la place est alors bornée prudemment.

### Mesures en simulation (nominal : 8 fer brut, 1 charbon)

- Démarrage : 5 clics (4 gauches, 1 droit), 5 plans de saisie plus un stationnement, 6 lectures, durée d'entrées inférieure à 1 s de plans simulés ; réponse immédiate (horloge simulée avancée de moins de 2 s).
- Récupération : 1 Maj + clic, 1 plan, 2 lectures.
- Suivi : 0 clic, 1 lecture.

### Séquence d'essai en jeu proposée

Monde de qualification restauré, four posé par l'opérateur, vanilla 1.20.6, échelle 4, session d'opérateur armée : 8 fer brut et 1 charbon dans l'inventaire (four vide). (1) `smelt raw_iron 8` : relever la réponse (5 clics attendus) ; (2) `smelt_status` toutes les 10 s : confirmer la flèche (alignement y), la flamme, la sortie ; (3) mesurer la durée réelle jusqu'au huitième lingot et la comparer à 8 x 10 s ; (4) `collect` avant puis après l'échéance ; (5) F8 pendant le remplissage puis `reconcile` ; (6) vider le four à la main puis `smelt_status`/`collect` pour vérifier le refus.


## E8.4 : heure du jeu et action de dormir (livré en simulation seulement)

Niveau de preuve : **simulation** (lectures fictives du lecteur de phase, scènes synthétiques du lit, bureau simulé). Aucune entrée réelle, rien n'a été essayé dans Minecraft. Toutes les valeurs ci-dessous (seuils de nuit, dérive, écarts) sont des **hypothèses vanilla à qualifier** en jeu.

### Ce qui est livré

- **Heure du jeu estimée** (`src/minecraftia/day_clock.py`, `DayClock`, alimentée par `ScreenAdapter` à chaque lecture ; `ScreenAdapter.day_estimate()`, relayée par `ScreenControl`). Une **base** (intervalle de ticks `[low, high]`) vient du compteur que `read_phase` dérive d'un réveil observé (marge `tick_margin`, extraite de `phase_for_tick` sans changer son comportement). Entre deux lectures, l'intervalle est prolongé par du temps de jeu **borné** : le jeu ne dépasse jamais 20 ticks par seconde (borne haute), et la borne basse n'exige du temps de jeu que sur un intervalle observé en continu (deux vues de jeu à moins de `CONTINUOUS_GAP` = 2 s, moins 1 % de dérive nominale). Ce qui n'est pas observé en continu (écart long, lecture manquée, fenêtre sans premier plan, écran illisible ou périmé, refus de la garde) élargit l'intervalle de 0 à `20 x durée` au lieu d'être ignoré. Sans base : `known: false` avec le motif, jamais deviné.
  - Un ciel masqué en vue de coffre ne retire pas la base (le compteur continue) ; l'écran du lit l'abandonne (le sommeil fait sauter l'heure) jusqu'au prochain réveil recoupé par le lecteur ; un ciel observé en désaccord avec l'intervalle (nuit visible quand tout l'intervalle est avant 12000, jour visible quand tout l'intervalle est entre 12542 et 22500), une lecture `inconsistent`, un changement de session d'observation, une horloge qui recule ou une demi-largeur de plus de `MAX_HALF_WIDTH` = 1200 ticks l'abandonnent aussi. Le compteur passe l'aube (modulo 24000) tant que l'incertitude le permet.
  - **Pause et fenêtre perdue** : paramètre `pause_stops_time` de `ScreenAdapter` (et de `DayClock`) : `True` (monde solo : le jeu s'arrête sous le menu de pause) deux vues de pause consécutives ne comptent aucun tick ; `False` (serveur : le temps continue) elles comptent comme du jeu ; `None` (défaut, inconnu) elles élargissent l'intervalle (il contient alors le monde arrêté et le monde qui continue). Le lecteur de phase lui-même reste conservateur (il abandonne son compteur à la pause, au focus perdu ou à un écart de plus d'une seconde) ; `DayClock` conserve la base et élargit. **Sur serveur le temps continue et peut être modifié** (commande, sommeil d'autres joueurs, lag) : documenté, non résolu. La clé facultative **`pause_stops_time`** de la configuration (booléen ou absente, voir le README) fixe ce paramètre : `mc.py` la transmet à l'observateur écran (`json`, `mcp --screen`, `screen-session`, `observe`). Absente, il vaut `None` (inconnu, comportement d'avant).
  - **Temps restant** : `DayEstimate.seconds_to_night(raining=None)` et `seconds_to_day()` rendent `Span(min, mid, max)` en secondes ; seul `min` sert à planifier. Début de la nuit où le sommeil devient possible : **12542** par temps clair, **12010** sous la pluie (vanilla, à qualifier) ; fin de fenêtre 23459 clair, 23991 pluie. La météo n'est pas lue : sans elle (`raining=None`), « peut-être la nuit » dès 12010, « nuit certaine » dès 12542. Un orage de jour n'est pas modélisé (phase « jour » : `sleep` est refusé). `night()` vaut `True` (certaine), `False` ou `None` (peut-être, ou inconnue).
- **Planification pour l'agent local** (interne, comme `crafting_plan`, mêmes module et tests) : `finishes_before_night(estimate, seconds, margin=0, raining=None)` rend `TaskVerdict(fits, reason, spare_seconds)` : `True` seulement si la tâche finit avant la nuit **la plus tôt possible** (marge retranchée) ; `False` sinon (nuit établie, nuit peut-être commencée, débordement) ; `None` si l'heure est inconnue. `sleep_advice(...)` rend `SleepAdvice(action, reason, budget_seconds, wait)` avec `inconnu`, `poursuivre`, `observer_la_nuit`, `dormir_maintenant` ou `dormir_a_la_nuit` (`budget_seconds` : durée de travail avant la nuit la plus proche, marge déduite). Ce conseil ne remplace aucune précondition de l'action `sleep`, qui exige la nuit **observée**. Durée ou marge invalide (négative, non finie, non numérique) : `Uncertain`.
- **Action de dormir par le backend écran** : le moteur la connaissait déjà (`RULES["sleep"]`, `interactions.plan`/`verify`, masque `capability_mask` : nuit recoupée, `day_tick`, lit visé), le backend écran ne l'exécutait pas. Ajouts : `screen_actions.plan_sleep` (une impulsion `key.use`, étiquetée `sleep`, branchée dans `plan_for` et `make_planner`) ; `ScreenControl` suit la fin de l'entrée comme pour `open` (la rafale de preuve attend `open_settle`) ; `OPERATOR_QUALIFIED = SESSION_QUALIFIED + ("sleep",)`, utilisée par `mc.py screen-session` seulement (`prepare_screen_control(operator=True)`) : `json` et `mcp --screen` gardent `SESSION_QUALIFIED`, le catalogue de la manageuse et `EXECUTION_QUALIFICATION` sont inchangés (`sleep` y reste « non exécutable » pour elle).
- **Commandes de la session d'opérateur** :
  - `sleep` : (1) lecture ; refus lisible **avant toute entrée** par `interactions.sleep_blocker`, codes `no_bed`, `wrong_screen`, `phase_unknown`, `not_night` (« You can only sleep at night » : la phase lue est « jour »), `hands_not_empty`, `bed_not_targeted`, `bed_not_authorized`, `bed_too_far`, `bed_margin` ; (2) `Engine.propose("sleep")` : même circuit de validation, un seul clic droit, jamais renvoyé ; (3) preuve par l'écran du lit lu sur une observation distincte (`verify` : écran « lit », position à 2,5 bloc du lit) ; (4) attente du réveil par **lectures seules** (`await_wake`, `SLEEP_WAIT` = 30 s, une lecture toutes les `SLEEP_POLL` = 0,25 s, F8 et garde vérifiés à chaque tour) : `woke` quand la vue de jeu revient avec la phase « jour » recoupée et le compteur dérivé (le lecteur exige un écran du lit d'au moins 3 s, le même lit et un ciel de jour vu dans les 20 s qui suivent la sortie du lit ; voir « Reconnaissance du sommeil réel » ci-dessous), `asleep` (encore au lit à l'échéance : aucune entrée, l'opérateur décide), `unconfirmed`. La réponse porte aussi `day`. Un clic sans effet (monstres proches, lit occupé, trop loin) laisse `uncertain` / `effect_unverified` avec une indication des causes possibles ; `reconcile` relit sans renvoyer. Le message de la barre d'action n'est **pas reconnu** (lecture de texte non qualifiée, sans capture réelle) : ces causes ne se distinguent pas entre elles.
  - `time [<secondes>]` : lecture seule (aucune entrée), rend `day` (`tick`, `uncertainty_ticks`, `night`, `seconds_to_night`, `seconds_to_day`, seuils et météo supposée) ; avec une durée, `task` (`finishes_before_night`) et `advice`. `status` ajoute `day`. Aucune clé du protocole JSON/MCP v1 n'est ajoutée (voir « Décision proposée »).
- Perte de focus et F8 : la garde de `ScreenInputs` refuse avant le clic si le focus est perdu (`focus_lost`) ; F8 pendant le clic relâche tout et termine la session, F8 pendant l'attente du réveil l'interrompt sans entrée ; l'option `--focus` donne le premier plan avant la lecture, comme pour `open`.

### Limites (hors périmètre)

- L'heure n'est connue qu'après un **réveil observé** (le lecteur d'un cycle sommeil/réveil) ; une observation de transition ciel jour/nuit n'ancre pas l'heure : les seuils de couleur du ciel ne sont pas qualifiés, une borne fabriquée serait une supposition. Au démarrage d'une session en cours de partie, l'heure reste inconnue tant qu'aucun réveil n'a été vu (la phase « jour » ou « nuit » du lecteur sert seule).
- Météo non lue ; orage de jour non géré ; dérive (1 %) et écarts (`CONTINUOUS_GAP`, `MAX_HALF_WIDTH`) à mesurer sur un client réel ; pas de recalage par le TPS réel ; serveur : temps modifiable, aucune garantie.
- Sommeil : lit autorisé unique (`bed` de la configuration), pas de lit rapproché ni de respawn. Un monde multijoueur où le sommeil exige que tous dorment (`playersSleepingPercentage`) n'est pas qualifié.
- Le moteur de décision de l'agent local n'appelle pas encore ces fonctions : E8.5.
- **Exposée à la manageuse (additif v1, décision du joueur du 2026-12-15, simulation seulement)** : `context.observation.day_clock` reprend `DayEstimate.to_dict()` (`known`, `reason` : la base ou le motif d'ignorance, `tick`, `uncertainty_ticks`, `night`, `seconds_to_night` et `seconds_to_day` en `{min, mid, max}`, `night_start_ticks`, `weather`). Inconnue : `{"known": false, "reason": ...}`, jamais devinée. Présente avec le backend écran (aussi en `summary: true`, la forme reste compacte), absente avec la simulation et Forge, dont `context.observation` n'existe pas. Pas de champ d'âge propre : l'estimation est calculée à l'instant de l'appel et son intervalle s'élargit avec le temps écoulé depuis la dernière lecture. Seuils vanilla à qualifier. Voir [manager.md](manager.md).

### Séquence d'essai en jeu proposée

Monde de qualification restauré, vanilla 1.20.6, échelle 4, session d'opérateur armée, lit autorisé dans `bed`, joueur à moins de 4,5 blocs, mains vides, F3 affiché : (1) `time` de jour : `known: false` attendu (aucun réveil) ; (2) l'opérateur passe `/time set 13000` ; `observe` puis `sleep` : refus `phase_unknown` ou succès selon la phase recoupée (de nuit sans réveil observé, le lecteur laisse la phase inconnue : attendu, à documenter) ; (3) pour obtenir une phase recoupée, dormir une première fois à la main (ou `/time set 13000` puis viser le lit), laisser le réveil se produire, puis lancer `time` : base attendue proche de 0 ; (4) `/time set 13000` de nouveau : mesurer ce que `time` annonce (heure estimée, `seconds_to_night`) contre l'heure réelle de F3 si elle est visible ; (5) `sleep` : relever la durée jusqu'à l'écran du lit, la lecture `woke`, l'heure estimée au réveil (0 attendu) ; (6) provoquer un refus : `sleep` de jour (`not_night`), puis clic de nuit sans effet (lit occupé par un second joueur ou monstre proche : `effect_unverified`) ; (7) pause (Échap) 30 s, reprise, `time` : l'incertitude doit s'élargir de 600 ticks au plus ; (8) F8 pendant l'attente du réveil ; (9) pluie (`/weather rain`) : mesurer le premier tick où `sleep` est accepté et comparer à 12010. Relever aussi quel message de la barre d'action apparaît dans chaque refus pour décider d'une reconnaissance de texte.
