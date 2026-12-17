# Audit de redondance des tests (2026-12-18)

Demande du joueur : la suite (≈ 37 800 lignes de tests pour ≈ 31 600 de code, 2 606 tests) paraît trop volumineuse. L’exécution a d’abord été accélérée (5 min → ≈ 40 s, commit `89b1355`). Cet audit cherche ce qu’on peut retirer **sans perdre de règle ni de garde-fou**.

Méthode : quatre audits en lecture seule, un par domaine, sur l’état du dépôt au 2026-12-18 (numéros de ligne de ce jour, à revérifier avant d’agir). Chaque candidat cite le test qui couvre déjà le même cas. Un échantillon a été revérifié par le chef de projet. Aucun fichier de test n’a été modifié.

> Suites (2026-12-18) : candidats à risque faible appliqués dans tous les domaines (2 692 → 2 582 tests), y compris `test_sub_missions.py` et `test_goal_choices.py` ; restent les candidats à risque moyen. Voir le journal.

## Conclusion

La suite n’est **pas gonflée de doublons**. Sur les 82 fichiers, l’audit retient environ **65 tests supprimables et 50 fusionnables**, soit **≈ 900 lignes (2 à 3 %)** :

| Domaine | Suppressions | Fusions | Lignes |
| --- | --- | --- | --- |
| Lecture de l’écran (pixels, texte, F3, menus, lecteur, profil client) | 20 | ≈ 10 | ≈ 190 |
| Identification des objets (icônes, gabarits, survol, apprentissage) | 16 | ≈ 20 | ≈ 230 |
| Exécution et déplacement (contrôle, clic, visée, marche, moteur) | ≈ 18 | ≈ 10 | ≈ 200 |
| Missions, manageuse, protocole (stables) | ≈ 12 | ≈ 7 | ≈ 170 |
| Missions, fichiers en cours de modification (`test_sub_missions`, `test_goal_choices`) | ≈ 12 | ≈ 8 | ≈ 145 |

Le volume vient de la densité des garde-fous (refus sans entrée, focus, arrêt, relâchement, réconciliation sans renvoi), des cas de non-régression des essais en jeu (sections 10.xx) et des fixtures qui dessinent des trames. Il est cohérent avec les invariants d’AGENTS.md.

Leviers plus rentables que la suppression :

1. **Factoriser les bancs d’essai recopiés** (≈ 200 à 250 lignes, aucun test retiré) : construction de `ScreenInputs` répétée dans 9 `build()` ; trois `FakeUser32` ; `follower()`, `Base`, `CHEST` dans trois fichiers de la manageuse ; `load_cli()` dans trois fichiers ; `learned_reader` copié trois fois ; helpers d’infobulle de `test_screen_hover.py` (`draw_multiline_tooltip` englobe `draw_tooltip`) ; table `reader_options` recopiée quatre fois ; dossiers temporaires par `self.enterContext`.
2. **Temps** : mettre en cache les lectures des rejeux réels de `test_screen_templates.py` (≈ 8 à 9 s de CPU) ; ne rejouer en MCP que 4 des 27 scénarios de `Scenarios` (`test_sub_missions.py`) ; remplacer les sous-processus `mc.py --help` par l’analyseur en mémoire ; charger `load_cli()` une fois par classe.

## Défauts trouvés (à corriger, indépendamment du volume)

- `test_sub_missions.py:458-460` (`test_the_stop_file_is_checked_before_every_step…`) : `assertEqual(len(rig.sim.executed), executed)` compare la valeur à elle-même ; le test ne prouve pas qu’aucune entrée ne part après l’arrêt. Fichier en cours de modification par une autre session.
- `if __name__ == "__main__":` au milieu de `test_manager.py:271`, `test_mission_learning.py:255` et `test_screen_templates.py:1075` : les classes suivantes ne tournent pas par `python tests/test_x.py` (elles tournent sous pytest et `unittest discover`).
- Assertions sans effet : `test_screen_menus.py:318-319` (`assertIsNotNone` sur un objet construit), `test_screen_menus.py:159` (`HIDDEN if … else HIDDEN`), `test_screen_reader.py:1288`.
- `test_screen_control.py:1810, 1818, 1846, 1944` et d’autres impriment des mesures (`[mesure] …`) dans la sortie des tests.
- `test_precise_wait.py:39` importe `test_screen_control` (2 090 lignes) pour la seule constante `TARGET`.

## Candidats à risque faible (suppressions)

Couverture citée : `fichier:ligne`. « ⇐ » se lit « couvert par ».

**Lecture de l’écran**
- `test_screen_gauges.py:79` ⇐ `:72` (même trame, même assertion) ; `:91` ⇐ `:98` (cas `(0,0)`).
- `test_screen_reader.py:1344`, `test_screen_menus.py:1430`, `test_screen_layout.py:316`, `test_screen_text.py:649` (budgets de temps en double) ⇐ `test_screen_reader.py:1389` et `test_screen_f3.py:876`.
- `test_screen_observer.py:386` ⇐ `test_screen_reader.py:290` (mot pour mot).
- `test_screen_reader.py:185` ⇐ `test_screen_contracts.py:408`.
- `test_screen_contracts.py:395` ⇐ `:318`.
- `test_screen_menus.py:1026` ⇐ `test_screen_contracts.py:283` et `test_screen_menus.py:171`.
- `test_screen_layout.py:146` ⇐ `:134` et `:144`.
- `test_screen_integration.py:417` ⇐ `test_manager_followup.py:120`.
- `test_client_paths.py:102` et `:168` ⇐ `:199`.

**Identification des objets**
- `test_screen_icons.py:64` (tautologie) ; `:261` ⇐ `:269`, `:329`.
- `test_stack_sizes.py:144` ⇐ `:127`, `:141`, `:91`.
- `test_mod_names.py:193` ⇐ `:68`, `:169`.
- `test_mission_learning.py:250` ⇐ `test_screen_identity.py:90`.
- `test_screen_identity.py:183` ⇐ `test_screen_templates.py:639`.
- `test_screen_templates.py:457` ⇐ `:465` ; `:492` ⇐ `:283`, `:298` ; `:808` ⇐ `:325` ; `:826` ⇐ `test_unidentified_stacks.py:262`, `:265` ; `:840` ⇐ `test_unidentified_stacks.py:203`.
- `test_unidentified_stacks.py:561` ⇐ `:157`, `:556`.
- `test_screen_hover.py:486` ⇐ `:475` (sous-ensemble strict, palettes vérifiées) ; `:637` ⇐ `:475` ; `:1008` ⇐ `:861` ; `:1364` ⇐ `:1099` (le refus `cursor_hidden` précède toute lecture d’infobulle).

**Exécution**
- `test_engine_screen.py:793` ⇐ `test_screen_control.py:1271` ; `:833` ⇐ `test_screen_control.py:1253` (vérifié) ; `:975` ⇐ `:967` ; `:430`, `:436`, `:441` ⇐ `test_screen_policy.py:304-328` et `test_screen_click.py:192-197`.
- `test_screen_control.py:1518` ⇐ `:1289` ; `:1433` ⇐ `:1253` ; `:1260` ⇐ `:1438` ; `:1131` ⇐ `:175` ; `:1937` ⇐ `:1619`.
- `test_screen_actions.py:197` ⇐ `:170` ; `:192` ⇐ `test_screen_input.py:412`.
- `test_screen_policy.py:119` ⇐ `:128`, `:155`, `:226`, `:231`.

**Missions (fichiers stables)**
- `test_goals.py:357` ⇐ `:690` ; `:363` ⇐ `:623` ; `:317` ⇐ `:631` (même règle ; but `GOAL` d’un côté, `CRAFT` de l’autre).
- `test_manager_followup.py:345` ⇐ `test_manager_summary.py:127` ; `:314` et `:330` ⇐ `test_manager_summary.py:69`, `:98`, `:117` (reporter une assertion) ; fin de `:275` ⇐ `test_manager_summary.py:35`.
- `test_manager.py:191` ⇐ `test_sub_missions.py:559`.

## Candidats à risque moyen et fusions

À traiter un par un, en lançant le test couvrant avant et après :

- **Exécution** : `test_screen_control.py:1099`, `:1114`, `:1122` (garder `:1106`) ; fusions F8 `:1317`/`:1502`, visée `:1656`/`:1676`/`:1696`/`:1727`, gain `:1849`/`:1924`/`:1812`/`:1931` ; `:1375` ; `test_engine_screen.py:805` ; refus de `craft` dans `test_engine_stations.py:372-390`.
- **Lecture** : `test_screen_menus.py:479`, `:1146`, `:585` (seule assertion de contiguïté des index : à reporter) ; fusions de `test_screen_gauges.py`, `test_screen_text.py:547`, `test_client_profile.py:237-250`.
- **Identification** : fusions de `test_screen_hover.py` (focus, arrêt d’urgence, cadres ambigus), `test_unidentified_stacks.py:365-382`, `test_mission_learning.py:169-193` et `:96` (gain ≈ 1,9 s), `test_screen_templates.py` (reflets, liquide teinté, pile portée).
- **Missions** : `test_protocol.py:100` et `:109` à fondre dans les parcours de `test_manager.py:198` et `:222` (un sous-processus de moins chacun) ; `test_mc_screen_serve.py:267` ; `test_mc_screen_session.py:330` et fusions `:136`/`:235`, `:304`/`:314` ; `test_sleep_sky.py:244-281` ; annulations `test_goals.py:736-757`.
- **Fichiers en cours de modification** (après la fin de l’autre session) : `test_sub_missions.py:357`, `:369-386`, `:409`, `:512`, `:768`, fusions `:727`/`:703`, `:239`/`:225`, `:945`/`:948` ; `test_goal_choices.py:262`, `:224`, `:433` et fusions des refus `NoChoice` (`:454-477`).

## À garder malgré l’apparence

Rejeux de trames réelles, tests cités par une section 10.xx, un parcours de bout en bout par entrée publique (`json`, `mcp`, `json --screen`, `screen-session`), les garde-fous propres à chaque couche (exécuteur : relâchement après `button_up` en échec, F8 pendant le clic, focus perdu après la garde ; Engine : ordre des stationnements, réconciliation sans renvoi), la compatibilité du protocole v1 et des anciennes bases de mémoire, et les tests d’équivalence de `test_screen_pixels.py` (oracle des optimisations numpy).
