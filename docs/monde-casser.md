# Casser un bloc (`break_block`) : conception

Chantier « agir sur le monde », lot 2 sur 4 (décision du joueur du 2026-12-18) : (1) barre rapide et objet tenu, (2) **casser un bloc**, (3) ramasser les objets tombés, (4) poser un bloc. Suivi : [etat.md](pilotage/etat.md). Modèle de chantier : [déplacement](deplacement.md).

**Statut : livré en simulation (2026-12-18), décisions du joueur appliquées le même jour (voir [Décisions du joueur](#décisions-du-joueur-2026-12-18)).** Aucune entrée n'a été envoyée à Minecraft pour ce lot ; toutes les constantes non mesurées sont configurables et marquées « à qualifier ». Les mesures à faire en jeu sont listées en [fin de document](#mesures-à-faire-en-jeu).

## Ce qui existe déjà

- Lecture réduite de F3 (`screen_track.TrackReading`, ≈ 11 ms, 10.86) : position, angles, **bloc visé** (coordonnées) et **son identifiant** brut (`minecraft:stone`…), recoupés avec le rayon du regard.
- Visée d'un bloc (`screen_target.aim_at_block`), maintien surveillé de touches (`ScreenInputs.hold_during`, marche N2) avec garde de fenêtre, de focus, F8 et fichier d'arrêt, échéance du moniteur de relâchement, et relâchement de tout ce qui est tenu sur tous les chemins.
- Raccourcis lus dans `options.txt` : `key.attack` est lu (souvent `key.mouse.left`, mais réaffectable).
- Tags d'objets lus dans les jars (`recipes.py`, `runtime/recipe_files.py`).
- Refus actuel de tout clic d'attaque dans le monde (`plan_keytap` : `world_click_forbidden`), lié à la dette « clic gauche hors interface ».

## Décisions (C1–C9)

| # | Décision |
| --- | --- |
| C1 | **Autorisation de session, défaut : rien.** Clé facultative `breaking` de la configuration : `blocks` (identifiants ou `#tags` de blocs autorisés, obligatoire et non vide), `deny` (identifiants ou tags interdits, prioritaires), `area` (`min`/`max`, boîte entière incluse dans la zone) ou `radius` (autour de l'origine, ≤ rayon de la zone), `require_drop` (défaut vrai : refuser un cassage qui ne donnerait rien). Clé absente : `break_block` n'est pas offert (absent du catalogue, refus `breaking_not_permitted`). Comme `pause_stops_time`, la clé est validée par `Config.load` mais **n'entre pas dans `Config`** : `asdict(config)` (contexte de la manageuse, reçus, réconciliation des requêtes en attente) reste inchangé. Les coffres, établis, fours et le lit déclarés ne sont **jamais** cassables, même autorisés par tag. |
| C2 | **Capacité du catalogue** `break_block {target, block}` (protocole v1, ajout seulement) : offerte à la manageuse et aux sous-missions de l'agent local par le même `Engine.propose`. `block` est l'identifiant attendu : le moteur refuse si F3 lit autre chose. Le catalogue rend aussi les autorisations (`limits`) pour informer la manageuse. Qualification affichée : `simulation`. |
| C3 | **Préconditions** (refus motivé, aucune entrée) : vue de jeu prouvée par une lecture complète récente (aucun menu ; c'est la garde de la dette « clic gauche hors interface ») ; `reducedDebugInfo` absent ; bloc visé lu égal à `target` et identifiant égal à `block` ; cible autorisée (C1) ; portée (œil → centre du bloc ≤ `reach`, 4,5 par défaut, à qualifier) ; objet tenu conforme (C5) (un bloc incassable, comme le bedrock, se reconnaît à l'absence de progrès, C6b : plus de refus `unbreakable` par table) ; touche « Attaquer » effective résolue depuis `options.txt` (clavier ou souris). |
| C4 | **Exécution surveillée** : appui maintenu de `key.attack` par `hold_during` (étendu aux boutons de souris), une lecture réduite par tour. Relâchement immédiat sur : bloc visé changé (coordonnées ou identifiant : **cassé**), visée dérivée (lacet/tangage au-delà de la tolérance), position déplacée, lecture illisible au-delà de `blind_max`, lecture trop vieille, délai maximal (C6), et par `hold_during` : perte de focus, F8, fichier d'arrêt, exception. Jamais de second appui dans la même action. |
| C5 | **Outil et objet obtenu** lus dans les **tags de blocs des jars** par l'interface de la session barre rapide ([monde-barre-rapide.md](monde-barre-rapide.md), `minecraftia.block_tools`) : `tool_for_block`, `drops_with(requirement, main_hand, tags)` ; objet tenu = `WorldReading.hotbar.main_hand`, relu juste avant l'appui. Par défaut `drops_with(tool_for_block(block, tags), main_hand, tags)` avec les tags du client (`runtime/tag_files.cached`) ; injectable (`drop_check`) pour les tests ; tags illisibles ou objet tenu illisible : inconnu (jamais pris pour une main vide). Objet obtenu inconnu ou objet tenu inconnu, avec `require_drop` : refus `held_item_unknown`. Mettre en main l'outil adapté relève de `hold_item {for_block}` (barre rapide), pas de `break_block`. |
| C6 | **Temps de cassage** (révisé le 2026-12-18 : plus de table de duretés ni de formule vanilla) : (a) **appris** : durée mesurée du premier appui jusqu'à la première lecture où le bloc visé a changé, mémorisée par (version, bloc, objet tenu) — médiane des mesures ; (b) **délai prudent fixe** (`default_seconds`, 6 s, constante « à qualifier ») tant que rien n'est appris pour la clé. Le délai maximal de l'appui vaut `appris × 1,5 + marge de latence` une fois appris, plafonné (`max_hold_seconds`, 20 s). Le temps borne ; seule l'observation prouve. Aucune autre table de données de jeu n'est écrite à la main. |
| C6b | **Aucun progrès** (coordination barre rapide) : `requires_tool` faux ne prouve pas qu'un bloc est cassable (bedrock, blocs incassables de mods). Un appui arrivé au délai maximal sans changement du bloc visé rend `not_broken` motif `no_progress`, mémorisé pour (version, bloc, objet tenu) ; une relance avec un délai inférieur ou égal est refusée (`no_progress_known`), jamais de boucle de réessais. |
| C7 | **Preuve** par une lecture **complète distincte** après un délai de stabilisation (`settle`, à qualifier ; plus long sur serveur) : vue de jeu, position et angles inchangés à la tolérance, et bloc visé ≠ (`target`, `block`). Statuts : `broken` (prouvé) ; `not_broken` (le bloc est toujours là, effet absent : relance sûre, la fissure vanilla repart de zéro) ; `uncertain` (illisible, vue perdue, bloc réapparu après une lecture « cassé » = protection de zone ou latence serveur ⇒ refus des relances sur ce bloc pendant la session). Jamais de réappui sur le bloc suivant : un changement de bloc visé relâche aussitôt. |
| C8 | **Résultat pour les lots suivants** : `position` du bloc cassé, `block`, `expected_drop` (l'identifiant du bloc lui-même ou rien selon C5 ; les tables de butin ne sont pas lues : « probable », à qualifier), `duration`, `timing_source` (`learned`/`formula`/`default`). `collect_drops` (lot ramasser) s'en sert. |
| C9 | **Serveur** : même règles ; `settle` allongé ; un bloc qui réapparaît ⇒ `uncertain` motif `reverted` (protection de zone probable). La manageuse en est informée par la description de la capacité. Un autre joueur dans le champ n'est pas détectable : limite documentée. |

## Réalisation (2026-12-18)

- `block_break.py` (autorisations, `check_break`, `BreakMonitor`, `prove_break`, `BreakResult`), `break_timing.py` (`BreakTimes`, délai prudent, aucun progrès), table mémoire `break_times`.
- `Engine` : `break_block` au catalogue **seulement** avec la clé `breaking` (`OPT_IN` ; `DEFAULT_NAMES` garde l'observation et les masques inchangés sans la clé) ; `limits.breaking` informe la manageuse ; aussi par `propose(..., internal=True)`.
- `ScreenControl._break` : `key.attack` effective (souris ou clavier ; `hold_during` accepte désormais les boutons), identifiant lu par la lecture réduite, budget appris ou délai prudent, relâchement sur tout motif, stabilisation, lecture complète distincte.
- Résultat : champ additif `break` des réponses (`BreakResult.to_dict()` : `status`, `reason`, `released`, `position`, `block`, `expected_drop`, `duration`, `measured_seconds`, `timing_source` (`learned` ou `default`), `readings`, `unusable`, `server`), recopié dans les pas de `delegate`. `not_broken` (bloc intact prouvé) répond **`failed`** (code `action_failed`, observation jointe, rien en attente), voir ci-dessous. `uncertain` : effet en attente, réconcilié par relecture, jamais de renvoi ; `reverted` ne se réconcilie jamais et bloque ce bloc pour la session (`reverted_known`) ; délai sans progrès ⇒ `no_progress_known` ensuite.
- Limite connue : pendant l'appui, un menu ouvert n'est vu que par une lecture réduite devenue illisible (F3 assombri) ; à qualifier en jeu (mesure 1).

## Décisions du joueur (2026-12-18)

Appliquées en simulation (lot A). Questions closes : QC1, QC2, QC3 (voir [fin de document](#questions-au-joueur)).

| # | Décision | Réalisation |
| --- | --- | --- |
| D1 | **Retirer la table des duretés** écrite à la main. | `HARDNESS`, `TIER_SPEED`, `vanilla_ticks` et `formula_seconds` supprimés, ainsi que `ScreenControl._tool_speed` et le refus `unbreakable`. Durée d'appui : délai prudent fixe (`default_seconds`) tant qu'aucun temps n'est appris pour (bloc, objet tenu), puis temps appris (`break_times`, inchangée) × 1,5 + marge. Le cassage reste prouvé par l'observation. |
| D2 | **`collect` (booléen, défaut faux) sur `break_block`** : le moteur enchaîne le ramassage, **étape distincte** vérifiée à part ; `collect_drops` reste un but `delegate` utilisable seul. | Paramètre facultatif de la capacité (`required` reste `target`, `block`). Après un cassage **confirmé** (`break.status` `broken`), `ManagedSession.chain_collect` lance le but `collect_drops` (sous-mission asynchrone `<requête>+collect`) au bloc `break.position` ; réponse additive `collect` (`in_progress` et suivi par `request_status`, ou `not_started` et son motif : cassage non confirmé, aucun objet attendu, `mission_required` hors mission, refus du but). Dans `delegate` à étapes, le plan s'arrête à l'étape qui a enchaîné un ramassage (réponse `in_progress`, la suite attend sa fin). `request_from_break` suit la vraie forme du champ `break` et n'impose **aucun objet** (les tables de butin ne sont pas lues : la pierre donne du pavé) : tout gain confirme. |
| D3 | **Bloc intact prouvé = échec**, rendu **d'abord à l'agent local**. | `break.status` `not_broken` répond `status: "failed"`, `code: "action_failed"` (ajout additif v1 ; l'observation reste jointe, rien n'est en attente). Dans `delegate` à étapes, `ManagedSession.delegate_steps` redonne la main à l'agent local (`MAX_LOCAL_ATTEMPTS` = 3 essais au total, requêtes durables `<étape>~<n>`, charge `attempt` et `previous_attempt` avec le champ `break`, mêmes actions candidates : il réessaie ou change d'approche). La manageuse ne voit qu'un blocage final : l'étape `failed` (avec `attempts` et `failed_attempts`) et la réponse `failed`. Le refus `no_progress_known` empêche de relancer à l'identique un appui qui a atteint le délai maximal. `uncertain` reste une attente d'observation (jamais de second appui, jamais requalifié en `failed`). Hors `delegate` à étapes (`execute`, `mission_execute`, `delegate` simple), la réponse `failed` est rendue telle quelle. |
| D4 | **`require_drop` vrai par défaut.** | Inchangé, couvert par les tests (`test_block_break`). |
| D5 | **Tags** dans `blocks` et `deny` de `breaking`. | Déjà le cas ; couvert par des tests de bout en bout. Une seule source de tags dans `ScreenControl` (`tag_source`, utilisée par le cassage et la barre rapide). |

## Interfaces

- Outils : `minecraftia.block_tools` et `runtime/tag_files.py` de la session barre rapide (non dupliqués ici).
- `src/minecraftia/break_timing.py` (pur) : `BreakTimes` (mesures par clé, médiane), `estimate(...)`, `hold_budget(...)` ; ni table de duretés ni formule.
- `src/minecraftia/block_break.py` (pur) : `BreakPermissions` (`parse_breaking`), `check_break(...)` (codes de refus), `BreakMonitor.step(reading, now)`, `prove_break(...)`, `BreakResult.to_dict()`.
- Mémoire : table additive `break_times` créée à la première écriture (comme `day_clock`), `user_version` inchangée.
- `ScreenControl.break_block` (runtime) et branche `break_block` d'`Engine` (propose, vérification).

## Mesures à faire en jeu

À faire plus tard, sur `main`, vanilla 1.20.6 solo, monde de qualification restauré (blocs cassables à prévoir dans la copie de référence avec l'accord du joueur) :

1. Ce que montre F3 pendant l'appui : la ligne `Targeted Block` reste-t-elle stable pendant la fissure ; délai entre la disparition visuelle et le changement de la ligne ; ce que vise F3 juste après (bloc derrière, rien).
2. Temps de cassage réel par (bloc, outil) : terre et sable à main nue, bûche à main nue et à la hache en bois, pierre à la pioche en bois et en pierre, minerai de fer à la pioche en pierre ; régler `default_seconds` et `learned_factor` d'après ces mesures (arrondi au tick, latence de capture).
3. Portée d'interaction réelle (`reach`) et comportement à la limite.
4. Effet d'un relâchement anticipé (la fissure repart-elle de zéro), et d'une petite dérive de la visée pendant l'appui.
5. Stabilisation après cassage (`settle`) : premières lectures complètes concordantes ; sur serveur, latence et bloc « fantôme » rétabli.
6. Touche « Attaquer » réaffectée à une touche clavier : appui maintenu et relâchement.
7. Objet tombé : apparition, position par rapport au bloc (pour le lot ramasser).

## Questions au joueur

Toutes closes le 2026-12-18 :

- **QC1** (tags) : tags et identifiants acceptés dans `blocks` et `deny` (**oui pour les deux**), `deny` prioritaire, stations jamais cassables.
- **QC2** (sans outil approprié) : **refusé par défaut** (`require_drop` vrai, ou objet tenu inconnu).
- **QC3** (ajouts) : clé de configuration `breaking`, capacité `break_block` au catalogue v1, table mémoire `break_times` : **validés**, ainsi que les ajouts de ce lot (paramètre `collect`, statut `failed`).
- **Table des duretés** : **retirée** (D1).
- **Bloc intact** : devient un échec, d'abord rendu à l'agent local (D3).
