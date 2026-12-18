# Casser un bloc (`break_block`) : conception

Chantier « agir sur le monde », lot 2 sur 4 (décision du joueur du 2026-12-18) : (1) barre rapide et objet tenu, (2) **casser un bloc**, (3) ramasser les objets tombés, (4) poser un bloc. Suivi : [etat.md](pilotage/etat.md). Modèle de chantier : [déplacement](deplacement.md).

**Statut : livré en simulation (2026-12-18).** Aucune entrée n'a été envoyée à Minecraft pour ce lot ; toutes les constantes non mesurées sont configurables et marquées « à qualifier ». Les mesures à faire en jeu sont listées en [fin de document](#mesures-à-faire-en-jeu).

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
| C3 | **Préconditions** (refus motivé, aucune entrée) : vue de jeu prouvée par une lecture complète récente (aucun menu ; c'est la garde de la dette « clic gauche hors interface ») ; `reducedDebugInfo` absent ; bloc visé lu égal à `target` et identifiant égal à `block` ; cible autorisée (C1) ; portée (œil → centre du bloc ≤ `reach`, 4,5 par défaut, à qualifier) ; objet tenu conforme (C5) ; bloc non incassable (`hardness < 0`, ex. bedrock) ; touche « Attaquer » effective résolue depuis `options.txt` (clavier ou souris). |
| C4 | **Exécution surveillée** : appui maintenu de `key.attack` par `hold_during` (étendu aux boutons de souris), une lecture réduite par tour. Relâchement immédiat sur : bloc visé changé (coordonnées ou identifiant : **cassé**), visée dérivée (lacet/tangage au-delà de la tolérance), position déplacée, lecture illisible au-delà de `blind_max`, lecture trop vieille, délai maximal (C6), et par `hold_during` : perte de focus, F8, fichier d'arrêt, exception. Jamais de second appui dans la même action. |
| C5 | **Outil et objet obtenu** lus dans les **tags de blocs des jars** par l'interface de la session barre rapide ([monde-barre-rapide.md](monde-barre-rapide.md), `minecraftia.block_tools`) : `tool_for_block`, `drops_with(requirement, main_hand, tags)` ; objet tenu = `WorldReading.hotbar.main_hand`, relu juste avant l'appui. Par défaut `drops_with(tool_for_block(block, tags), main_hand, tags)` avec les tags du client (`runtime/tag_files.cached`) ; injectable (`drop_check`) pour les tests ; tags illisibles ou objet tenu illisible : inconnu (jamais pris pour une main vide). Objet obtenu inconnu ou objet tenu inconnu, avec `require_drop` : refus `held_item_unknown`. Mettre en main l'outil adapté relève de `hold_item {for_block}` (barre rapide), pas de `break_block`. |
| C6 | **Temps de cassage** : (a) **appris** : durée mesurée du premier appui jusqu'à la première lecture où le bloc visé a changé, mémorisée par (version, bloc, objet tenu) — médiane des mesures ; (b) **formule vanilla** (dureté × 1,5 ou × 5 / vitesse de l'outil, en ticks arrondis) pour extrapoler et borner, avec une table de duretés écrite à la main (la dureté est dans le code du jeu, pas dans ses données), « à qualifier » ; (c) **délai prudent** configurable sinon. Le délai maximal de l'appui vaut `max(appris × 1,5, formule × 2) + marge de latence`, plafonné (`max_hold_seconds`, 20 s). Le temps borne et prévoit ; seule l'observation prouve. |
| C6b | **Aucun progrès** (coordination barre rapide) : `requires_tool` faux ne prouve pas qu'un bloc est cassable (bedrock, blocs incassables de mods). Un appui arrivé au délai maximal sans changement du bloc visé rend `not_broken` motif `no_progress`, mémorisé pour (version, bloc, objet tenu) ; une relance avec un délai inférieur ou égal est refusée (`no_progress_known`), jamais de boucle de réessais. |
| C7 | **Preuve** par une lecture **complète distincte** après un délai de stabilisation (`settle`, à qualifier ; plus long sur serveur) : vue de jeu, position et angles inchangés à la tolérance, et bloc visé ≠ (`target`, `block`). Statuts : `broken` (prouvé) ; `not_broken` (le bloc est toujours là, effet absent : relance sûre, la fissure vanilla repart de zéro) ; `uncertain` (illisible, vue perdue, bloc réapparu après une lecture « cassé » = protection de zone ou latence serveur ⇒ refus des relances sur ce bloc pendant la session). Jamais de réappui sur le bloc suivant : un changement de bloc visé relâche aussitôt. |
| C8 | **Résultat pour les lots suivants** : `position` du bloc cassé, `block`, `expected_drop` (l'identifiant du bloc lui-même ou rien selon C5 ; les tables de butin ne sont pas lues : « probable », à qualifier), `duration`, `timing_source` (`learned`/`formula`/`default`). `collect_drops` (lot ramasser) s'en sert. |
| C9 | **Serveur** : même règles ; `settle` allongé ; un bloc qui réapparaît ⇒ `uncertain` motif `reverted` (protection de zone probable). La manageuse en est informée par la description de la capacité. Un autre joueur dans le champ n'est pas détectable : limite documentée. |

## Réalisation (2026-12-18)

- `block_break.py` (autorisations, `check_break`, `BreakMonitor`, `prove_break`, `BreakResult`), `break_timing.py` (duretés, formule, `BreakTimes`, aucun progrès), table mémoire `break_times`.
- `Engine` : `break_block` au catalogue **seulement** avec la clé `breaking` (`OPT_IN` ; `DEFAULT_NAMES` garde l'observation et les masques inchangés sans la clé) ; `limits.breaking` informe la manageuse ; aussi par `propose(..., internal=True)`.
- `ScreenControl._break` : `key.attack` effective (souris ou clavier ; `hold_during` accepte désormais les boutons), identifiant lu par la lecture réduite, budget appris/formule/défaut, relâchement sur tout motif, stabilisation, lecture complète distincte.
- Résultat : champ additif `break` des réponses (`BreakResult.to_dict()` : `status`, `reason`, `released`, `position`, `block`, `expected_drop`, `duration`, `measured_seconds`, `timing_source`, `readings`, `unusable`, `server`), recopié dans les pas de `delegate`. `not_broken` répond `confirmed` (effet connu, rien en attente) : **lire `break.status`**. `uncertain` : effet en attente, réconcilié par relecture, jamais de renvoi ; `reverted` ne se réconcilie jamais et bloque ce bloc pour la session (`reverted_known`) ; délai sans progrès ⇒ `no_progress_known` ensuite.
- Limite connue : pendant l'appui, un menu ouvert n'est vu que par une lecture réduite devenue illisible (F3 assombri) ; à qualifier en jeu (mesure 1).

## Interfaces

- Outils : `minecraftia.block_tools` et `runtime/tag_files.py` de la session barre rapide (non dupliqués ici).
- `src/minecraftia/break_timing.py` (pur) : `HARDNESS` (table), `vanilla_ticks(...)`, `BreakTimes` (mesures par clé, médiane), `hold_budget(...)`.
- `src/minecraftia/block_break.py` (pur) : `BreakPermissions` (`parse_breaking`), `check_break(...)` (codes de refus), `BreakMonitor.step(reading, now)`, `prove_break(...)`, `BreakResult.to_dict()`.
- Mémoire : table additive `break_times` créée à la première écriture (comme `day_clock`), `user_version` inchangée.
- `ScreenControl.break_block` (runtime) et branche `break_block` d'`Engine` (propose, vérification).

## Mesures à faire en jeu

À faire plus tard, sur `main`, vanilla 1.20.6 solo, monde de qualification restauré (blocs cassables à prévoir dans la copie de référence avec l'accord du joueur) :

1. Ce que montre F3 pendant l'appui : la ligne `Targeted Block` reste-t-elle stable pendant la fissure ; délai entre la disparition visuelle et le changement de la ligne ; ce que vise F3 juste après (bloc derrière, rien).
2. Temps de cassage réel par (bloc, outil) : terre et sable à main nue, bûche à main nue et à la hache en bois, pierre à la pioche en bois et en pierre, minerai de fer à la pioche en pierre ; comparer à la formule (écart, arrondi au tick, latence de capture).
3. Portée d'interaction réelle (`reach`) et comportement à la limite.
4. Effet d'un relâchement anticipé (la fissure repart-elle de zéro), et d'une petite dérive de la visée pendant l'appui.
5. Stabilisation après cassage (`settle`) : premières lectures complètes concordantes ; sur serveur, latence et bloc « fantôme » rétabli.
6. Touche « Attaquer » réaffectée à une touche clavier : appui maintenu et relâchement.
7. Objet tombé : apparition, position par rapport au bloc (pour le lot ramasser).

## Questions au joueur (option prudente retenue en attendant)

- **QC1** : un bloc autorisé par tag (`#minecraft:logs`) suffit-il, ou faut-il des identifiants explicites ? Retenu : tags et identifiants acceptés, `deny` prioritaire, stations jamais cassables.
- **QC2** : casser sans outil approprié quand l'objet ne serait pas obtenu ? Retenu : refusé par défaut (`require_drop` vrai).
- **QC3** : ajouts à valider : clé de configuration `breaking`, capacité `break_block` au catalogue v1, table mémoire `break_times`.
