# Déplacement (marche et navigation) : conception proposée

**Statut : proposition à valider avec le joueur**, aucune implémentation. Les décisions marquées « proposé » attendent son accord (section [Questions pour le joueur](#questions-pour-le-joueur)). Spécification de mission concernée : [collecte de la ferme à fer](../tasks/collect_iron_farm_materials.md). Suivi : [etat.md](pilotage/etat.md) (exigence E6, « Marche et sommeil restent à faire »).

## Pourquoi maintenant

Les stations (coffres, établi, four, lit) ne sont utilisables que si le joueur est déjà à portée, et le démarrage exige l’origine configurée (`not_at_origin`). La mission de référence (rayon de 20 blocs, coffres dispersés, dépôt près des lits, sommeil dès la nuit) ne peut donc pas aller de bout en bout. Le déplacement est le principal manque du produit.

## Existant au 2026-12-17

| Élément | Où | État |
| --- | --- | --- |
| `walk ms` (50 à 120 ms, touche `w` codée en dur, preuve : avance dans le lacet, caméra stable, `y` inchangé, marge de zone ; de nuit, rapprochement du lit) | `RULES`, [navigation.py](../src/minecraftia/navigation.py) `plan_move`, `verify_motion` | simulation et Forge ; **non qualifié** au backend écran (`SESSION_QUALIFIED` ne le contient pas) |
| `navigate target` (un pas d’au plus un bloc vers un bloc déclaré, preuve : direction à 0,95, `y` inchangé) | [engine.py](../src/minecraftia/engine.py) `propose`, `verify_observed` | simulation seulement (« trajet dégagé du backend ») ; **aucune exécution à l’écran** |
| `target` (visée d’un bloc déclaré, rotation absolue par `look_by`, preuve F3) | [screen_target.py](../src/minecraftia/screen_target.py) | qualifié en jeu (vanilla 1.20.6 solo) |
| Regard continu calibré (gain estimé puis **mesuré**, distingué) | [screen_aim.py](../src/minecraftia/screen_aim.py) | qualifié en jeu |
| Touches lues dans `options.txt` (`key.forward`, `key.left`, `key.back`, `key.right`, `key.jump`, `key.sneak`) par position physique | [screen_profile.py](../src/minecraftia/screen_profile.py) | lu ; jamais émis pour marcher |
| Zone : origine, boîte `base_min`/`base_max`, `radius`, `max_travel` | [state.py](../src/minecraftia/state.py) `Zone` | appliquée à toute lecture (`check_state`) |
| Maintien d’une entrée borné à **80 ms** (`InputLimits.max_hold`) | [screen_input.py](../src/minecraftia/screen_input.py) | trop court pour un pas d’un bloc (≈ 230 ms en marche, ≈ 770 ms accroupi) |
| Buts : `station()` propose `target` à portée, `navigate` sinon ; hors portée ⇒ `not_in_position` | [goals.py](../src/minecraftia/goals.py) | fonctionne dès que `navigate` sera offert |

Ce qui ne se lit **pas** à l’écran sans mod : le relief et les obstacles du trajet. F3 donne la position (3 décimales), le lacet, le tangage et le bloc visé ; rien d’autre sur le terrain. Toute la conception en découle.

## Principes

1. **Un pas = une action bornée vérifiée.** Orientation prouvée par F3, une touche de marche tenue une durée bornée, relâchement, attente de l’arrêt, nouvelle lecture distincte. Les invariants d’AGENTS.md s’appliquent tels quels.
2. **Le trajet n’est jamais supposé dégagé par la seule mémoire.** Il est soit déclaré par le joueur (configuration de session), soit déjà parcouru avec succès ; chaque pas reste prouvé par sa propre observation. Un pas qui avance moins que prévu est un obstacle : arrêt, pas de contournement improvisé.
3. **Vitesse mesurée, jamais codée en dur.** Comme le gain du regard : vitesse estimée (valeurs vanilla), puis mesurée sur les premiers pas de la session (médiane). Un écart (effet de potion, glace, sable des âmes, mod) retire la marche avec son motif, au lieu de calculer faux.
4. **Même circuit pour toutes les origines.** `navigate` garde sa signature du protocole v1 (`target` : un bloc déclaré). Le moteur planifie le trajet en interne ; la manageuse et l’agent local ne pilotent pas les touches.
5. **Indépendant du client et du serveur.** Touches et disposition lues dans `options.txt` ; aucune commande ni mod. `reducedDebugInfo` ⇒ aucune marche (règle Q6 existante). Sur serveur, latence absorbée par l’attente d’immobilité (deux lectures concordantes).

## Décisions proposées

| # | Proposition | Alternative écartée |
| --- | --- | --- |
| DP1 | **Trajets déclarés** : clé de session facultative `waypoints` (points nommés, coordonnées de pieds) et `links` (paires de points reliés en ligne droite, déclarées planes et dégagées par le joueur). Chaque station est rejointe depuis le point de passage d’où elle est à portée. Sans `waypoints`, `navigate` n’est offert que vers une station en **ligne droite depuis la position courante**, dans une boîte `walkable` déclarée. Ajout additif au format, sans migration. | Exploration du relief par visées successives (lente, fragile, beaucoup d’entrées) ; carte apprise sans déclaration (rien ne prouve un trajet jamais parcouru). |
| DP2 | **Marche accroupie par défaut** (`movement.sneak`, vrai par défaut) : en vanilla, l’accroupissement empêche de tomber d’un rebord, ce qui rend une erreur de trajet sans conséquence. Environ 1,3 bloc/s : 20 blocs en ≈ 16 s. Marche debout possible par configuration une fois qualifiée. | Marche debout seule (3,3 fois plus rapide, mais une erreur peut faire tomber le joueur). |
| DP3 | **Pas sans saut** : variation de hauteur admise jusqu’à la marche automatique du jeu (dalle, 0,6 bloc), jamais de saut, d’échelle, d’eau, de porte ni de portillon dans ce chantier. Un trajet qui en exige un est refusé (`route_unsupported`). | Saut géré (risque de chute, preuve plus difficile). |
| DP4 | **Pas d’au plus 1 bloc**, maintien calculé par la vitesse mesurée (borne dédiée `move_max_hold`, par exemple 0,9 s accroupi, distincte de `max_hold` à 80 ms des clics). Orientation corrigée avant chaque pas par `look_by` si l’écart au cap dépasse la tolérance. | Maintien continu sur tout le segment (pas de vérification intermédiaire). |
| DP5 | **Preuve d’un pas** : avance dans le cap ≥ 50 % de l’attendu, dérive latérale ≤ 0,2 bloc, `y` dans la marge de marche, caméra stable, joueur immobile sur deux lectures, position dans la zone avec marge. Avance < 50 % ⇒ `path_blocked` (aucun nouveau pas sur ce segment). | — |
| DP6 | **Démarrage hors de l’origine** (à partir de N3) : la session accepte une position lue dans la zone et dans le graphe déclaré (sur un point ou un segment) ; l’origine reste le centre du rayon. Retour à l’origine par `navigate` vers un point déclaré. | Garder `not_at_origin` (le joueur doit replacer le personnage à la main). |
| DP7 | **Nuit** : règle existante conservée (de nuit, seul un pas qui rapproche du lit est permis) ; le trajet vers le lit passe par le graphe. | — |
| DP8 | **Mémoire** (lot N4, à discuter) : segments parcourus et segments bloqués, associés au monde, à la dimension et à la session, servent à planifier ; jamais à se passer de la preuve d’un pas. Nouvelle table SQLite ⇒ migration vérifiée. | — |

## Lots proposés

| Lot | Contenu | Preuve attendue |
| --- | --- | --- |
| N0 | **Mesures en jeu**, sans modification du moteur (script d’opérateur, comme E8.0) : vitesse debout et accroupi par durée de maintien (100 à 900 ms), glissade après relâchement, délai avant mouvement, temps d’arrêt, effet de la marche automatique sur une dalle, comportement accroupi au bord. | Minecraft 1.20.6 vanilla solo, monde de qualification restauré ; tableau de mesures dans [execution-ecran.md](execution-ecran.md). |
| N1 | **Pas vérifié au backend écran** : touches lues (`key.forward`, `key.sneak`), plan d’entrée de marche borné (nouvelle borne `move_max_hold`), calibration de la vitesse (estimée puis mesurée), preuve DP5, `path_blocked`, relâchement après échec, arrêt d’urgence et perte de focus pendant le maintien, masque de capacité (F3, `reducedDebugInfo`, phase). `walk` qualifié au backend écran. | Simulation (caméra et marche simulées, comme `target_fixtures`), puis jeu : pas en ligne droite, contre un mur (obstacle), au bord d’un vide accroupi. |
| N2 | **`navigate` en ligne droite vers une station** (boîte `walkable`) : cap par `look_by`, pas successifs, arrêt dès la portée (`near`), puis `target` existant. Les buts `craft`/`smelt` avec stations éloignées deviennent exécutables. | Simulation (buts bout en bout), puis jeu : coffre à 6 blocs, four derrière le joueur, obstacle sur la ligne. |
| N3 | **Graphe déclaré** (`waypoints`, `links`) : plus court chemin dans le graphe, démarrage hors de l’origine (DP6), retour à l’origine, trajet de nuit vers le lit. Mission de la ferme à fer par la manageuse de bout en bout. | Simulation, puis jeu : parcours complet par une manageuse MCP en vanilla solo. |
| N4 | Mémoire des trajets (DP8), variantes moddé (Forge 1.20.1) et serveur (latence, autres joueurs, `reducedDebugInfo`). | Par variante, avec l’accord du joueur. |

Chaque lot commence par la simulation ; chaque série d’entrées en jeu reste soumise à l’accord du joueur (N12).

## Risques et limites connus

- **Relief non observable** : la sûreté repose sur la déclaration du joueur (DP1), l’accroupissement (DP2) et la preuve de chaque pas (DP5). Un trou recouvert, un bloc posé par un autre joueur ou une entité sur le trajet donnent au mieux `path_blocked` ; une chute reste possible en marche debout.
- **Entités** : le monde de qualification est en Paisible ; sur un monde normal, une créature qui pousse le joueur fausse la preuve (refus, pas de reprise automatique).
- **Glissade** : sur glace ou avec un effet de vitesse, la vitesse mesurée s’écarte de l’attendue ⇒ marche retirée avec motif.
- **Focus** : une perte de focus pendant un maintien met le jeu en pause ; le relâchement est garanti par le moniteur existant, l’effet du pas reste à réconcilier par une lecture neuve.
- **Durées** : un pas accroupi complet (≈ 0,8 s de maintien + arrêt + lecture) dure environ 1,2 s ; 20 blocs ≈ 25 s.

## Questions pour le joueur

- **QD1 — Connaissance du trajet** : valider DP1 (points de passage et liaisons déclarés dans la configuration, ligne droite dans une boîte `walkable` sinon) ?
- **QD2 — Accroupi par défaut** : valider DP2 (sûr mais ≈ 3 fois plus lent), ou marche debout d’emblée ?
- **QD3 — Démarrage hors de l’origine** : valider DP6 à partir de N3 ?
- **QD4 — Essais N0** : autoriser une série de mesures en jeu (monde `MinecraftIA-Qualification` restauré avant et après, quelques blocs posés par commande puis effacés par la restauration) ?
- **QD5 — Mémoire des trajets** (DP8) : à reporter après N3, ou à intégrer dès N3 ?
