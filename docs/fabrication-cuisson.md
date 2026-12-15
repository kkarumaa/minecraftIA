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
