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
| E8.3 | Cuisson asynchrone. |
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
